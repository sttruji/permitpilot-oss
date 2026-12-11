"""
San Francisco parcel and zoning lookup.

The simplest of the four, because one dataset answers the whole question.
DataSF's parcel table (`acdm-wktn`) carries the block-lot, the zoning code,
the zoning district's name, the centroid and the address RANGE on a single
row — so there is no address service to chain through and no point-in-polygon
query to make.

    data.sfgov.org/resource/acdm-wktn   Parcels — active and retired

Matching is by address RANGE, a third strategy again
----------------------------------------------------
San José matches an address string exactly, Austin matches a normalised full
string, New York validates a fuzzy search's output. San Francisco stores a
parcel as the span it covers — `from_address_num` .. `to_address_num` on a
named street — so the question is containment, not equality. 3976 19th Street
is found by asking which parcel's range contains 3976.

One wrinkle, and a diagnosis that took two wrong turns
------------------------------------------------------
**The range columns are TEXT**, so `from_address_num <= 3976` is a SoQL type
mismatch and errors. The fix is the `::number` cast.

Getting there was instructive. The cast plus a `$select` returned an HTML
**403**, and both of the obvious readings were wrong: it is not the cast (the
cast alone works), and it is not rate limiting (plain queries kept returning
200 throughout). **Socrata's gateway rejects `$select` on this dataset in any
form** — one field, two fields, with or without spaces. So no `$select` is
sent and the full row comes back, which costs a few hundred bytes and no
correctness.

Worth writing down because a 403 with an HTML body carries no information
about which of those it is, and the first two explanations that came to mind
were both confident and both wrong. Isolating one variable at a time is what
settled it.

What is NOT here
----------------
Lot area. The dataset carries a `shape` polygon but no area column, and
deriving an "official" lot area from a display geometry is the kind of
invented fact this codebase keeps paying for. Austin has the same gap for the
same reason; New York is the only one of the four that publishes it.
"""

from __future__ import annotations

import re
from typing import Any

from .gis_result import (
    LookupResult,
    LookupStatus,
    escape_sql,
    fetch_json,
    socrata_headers,
)

_PARCELS_URL = "https://data.sfgov.org/resource/acdm-wktn.json"
_CITY = "San Francisco"

#: DataSF stores the street type abbreviated and separate from the name:
#: street_name "19TH", street_type "ST". Same direction as Austin, opposite
#: to New York, which spells them out.
_STREET_TYPES = {
    "STREET": "ST", "AVENUE": "AVE", "BOULEVARD": "BLVD", "ROAD": "RD",
    "DRIVE": "DR", "LANE": "LN", "COURT": "CT", "CIRCLE": "CIR",
    "PLACE": "PL", "TERRACE": "TER", "WAY": "WAY", "ALLEY": "ALY",
    "HIGHWAY": "HWY", "PARKWAY": "PKWY", "PLAZA": "PLZ", "STEPS": "STPS",
}
_STREET_TYPE_TOKENS = frozenset(_STREET_TYPES) | frozenset(_STREET_TYPES.values())

#: DataSF KEEPS the ordinal suffix: street_name is "19TH", not "19".
#:
#: New York's GeoSearch drops it — "5 AVENUE" — and the first draft of this
#: module reused that rule, turning "19th Street" into street_name "19" and
#: matching nothing. Three cities, three different answers to the same
#: question, which is why the normalisation is per-city and not shared.
#: Uppercasing is the whole transform here.

#: A ceiling, not a working limit. The range filter runs server-side, so a
#: normal address returns one row; this only bounds the pathological case.
_STREET_ROW_CAP = 50


def parse_address(address: str) -> dict[str, str]:
    """
    "3976 19th Street, San Francisco" → number 3976, name 19TH, type ST.

    The street type is split off rather than left on the name, because DataSF
    stores them in separate columns and a name of "19TH ST" matches nothing.
    """
    street_part = (address or "").split(",")[0].strip().upper().replace(".", "")
    match = re.match(r"^\s*(\d+)\s+(.*)$", street_part)
    if not match:
        return {"number": "", "name": "", "type": ""}

    number = match.group(1)
    rest = match.group(2).strip()
    words = [w for w in re.split(r"\s+", rest) if w]

    street_type = ""
    if words and words[-1] in _STREET_TYPE_TOKENS:
        street_type = _STREET_TYPES.get(words[-1], words[-1])
        words = words[:-1]

    return {"number": number, "name": " ".join(words), "type": street_type}


def lookup_parcel(address: str) -> LookupResult:
    """
    An address → its parcel, or an honest refusal.

    The whole match runs server-side: street, type, active, and the numeric
    range containment via `::number`. No `$select` — the gateway rejects it
    on this dataset, so the full row comes back instead.
    """
    wanted = parse_address(address)
    if not wanted["number"] or not wanted["name"]:
        return LookupResult(
            LookupStatus.NOT_FOUND,
            detail="address has no house number and street to match on",
        )

    number = int(wanted["number"])
    clauses = [
        f"street_name='{escape_sql(wanted['name'])}'",
        "active=true",
        f"from_address_num::number<={number}",
        f"to_address_num::number>={number}",
    ]
    if wanted["type"]:
        clauses.append(f"street_type='{escape_sql(wanted['type'])}'")

    status, body, detail = fetch_json(
        _PARCELS_URL,
        {
            "$where": " AND ".join(clauses),
            "$limit": _STREET_ROW_CAP,
        },
        city=_CITY,
        headers=socrata_headers(),
    )
    if status is not LookupStatus.OK:
        return LookupResult(status, detail=detail)

    matches = body if isinstance(body, list) else []
    if not matches:
        return LookupResult(
            LookupStatus.NOT_FOUND,
            detail=(
                f"no active parcel on {wanted['name']} {wanted['type']}".strip()
                + f" covers number {number}"
            ),
        )

    # Several parcels covering one number is normal in San Francisco: every
    # unit of a condo building holds its own block-lot. 301 Mission Street —
    # Millennium Tower — resolves to fifty of them.
    #
    # Refusing outright would be over-strict, because the question asked is
    # which ZONING DISTRICT governs, and all fifty of those lots are
    # C-3-O(SD). So the zoning is answered when every candidate agrees on it,
    # and only the lot-level identity is withheld. It is AMBIGUOUS only when
    # the candidates disagree about the zoning itself, which is the case where
    # no answer exists without knowing the unit.
    distinct_lots = {row.get("blklot") for row in matches if row.get("blklot")}
    distinct_zones = {
        (row.get("zoning_code") or "").strip()
        for row in matches
        if (row.get("zoning_code") or "").strip()
    }

    if len(distinct_zones) > 1:
        return LookupResult(
            LookupStatus.AMBIGUOUS,
            detail=(
                f"{number} {wanted['name']} {wanted['type']}".strip()
                + f" falls on {len(distinct_lots)} block-lots in "
                f"{len(distinct_zones)} different zoning districts "
                f"({', '.join(sorted(distinct_zones))}). The unit number "
                "decides which one governs."
            ),
            data={
                "candidates": sorted(str(b) for b in distinct_lots),
                "zoning_districts": sorted(distinct_zones),
            },
        )

    row = matches[0]
    shared_lot = len(distinct_lots) == 1

    def _float(key: str):
        try:
            return float(row[key])
        except (KeyError, TypeError, ValueError):
            return None

    return LookupResult(
        LookupStatus.OK,
        data={
            "blklot": (row.get("blklot") or "").strip(),
            "mapblklot": (row.get("mapblklot") or "").strip(),
            "block": (row.get("block_num") or "").strip(),
            "lot": (row.get("lot_num") or "").strip(),
            "zone_code": (row.get("zoning_code") or "").strip(),
            "zone_name": (row.get("zoning_district") or "").strip(),
            "matched_address": (
                f"{row.get('from_address_num')}-{row.get('to_address_num')} "
                f"{row.get('street_name')} {row.get('street_type') or ''}".strip()
            ),
            "lat": _float("centroid_latitude"),
            "lon": _float("centroid_longitude"),
            "neighborhood": (row.get("analysis_neighborhood") or "").strip(),
            "supervisor_district": (row.get("supervisor_district") or "").strip(),
            # True when one address covers several block-lots that agree on
            # the zoning — a condo building. The district is settled; which
            # lot the work sits on is not, so anything lot-level from this
            # row (block, lot, blklot) describes one unit of many.
            "shared_address": not shared_lot,
            "block_lot_count": len(distinct_lots),
        },
    )


def lookup_for_address(address: str) -> dict[str, Any]:
    """
    One step, kept in the same shape as the other cities.

    San Francisco needs no chain — the parcel row has the zoning on it — but
    the caller handles all four the same way, and a dict of one is cheaper
    than a special case in `zoning.py`.
    """
    return {"parcel": lookup_parcel(address)}


#: San Francisco residential district prefixes. RH (house), RM (mixed), RTO
#: (transit-oriented), RC (residential-commercial).
_RESIDENTIAL_PREFIXES = ("RH", "RM", "RTO", "RC", "RED", "SPD")
#: Production, Distribution and Repair, plus the industrial districts. A
#: dwelling in one of these is a conditional-use question at best.
_INDUSTRIAL_PREFIXES = ("PDR", "M-", "M1", "M2", "SALI")


def classify_zone(zone_code: str) -> str:
    """
    residential / industrial / mixed_use / unknown.

    San Francisco's NCT and NC districts are genuinely mixed — housing above
    ground-floor commercial is the intended form, not an exception — so they
    are named as such rather than being forced into a residential/not binary.
    Austin's classifier answers a different question and its categories do not
    carry over.
    """
    code = (zone_code or "").strip().upper()
    if not code:
        return "unknown"
    if code.startswith(_RESIDENTIAL_PREFIXES):
        return "residential"
    if code.startswith(_INDUSTRIAL_PREFIXES):
        return "industrial"
    if code.startswith(("NCT", "NC", "C-", "C3", "C2", "DTR", "MUG", "MUR", "MUO")):
        return "mixed_use"
    return "unknown"
