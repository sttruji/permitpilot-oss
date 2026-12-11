"""
New York City lot lookup: address → BBL → PLUTO.

Two public services, neither of them ArcGIS and neither needing a key:

    geosearch.planninglabs.nyc   address → BBL, BIN, coordinates, borough
    data.cityofnewyork.us 64uk-42ks   PLUTO — one row per tax lot

The BBL (Borough-Block-Lot) is New York's parcel identifier and the join
between them. PLUTO is the richest of the three city datasets this codebase
talks to: it carries the zoning districts, the lot area, the year built and
the residential unit count on one row, which answers questions the builder
currently has to ask the applicant.

The hazard: GeoSearch is a SEARCH, not a lookup
-----------------------------------------------
It ranks fuzzy matches and always returns something plausible. Measured:

    "350 5 Avenue, Manhattan"    6 rows, 4 distinct BBLs — including a
                                 Brooklyn lot at 350 5 AVENUE
    "1 Bay Ridge Parkway"        6 rows, 6 distinct BBLs — 1071, 1063 and
                                 1017 Bay Ridge Parkway among them
    "120 Broadway"               rows for EAST BROADWAY and WEST B'WAY

Every one of those is `match_type: "fallback"` with `confidence: 0.8`,
including the correct top row — so the service's own quality fields cannot
separate them. Taking `features[0]` would hand back a complete, confident
answer about a different building in a different borough, which is the
failure this codebase has paid for before under other names.

So the returned house number and street are checked against what was asked,
the borough too when the caller supplied one, and rows that disagree on BBL
after that make the answer AMBIGUOUS rather than the first row.

What does not transfer from the other cities
--------------------------------------------
Austin ABBREVIATES — its layer stores "1306 E 52ND ST". GeoSearch EXPANDS:
"350 5 AVENUE", "1 BAY RIDGE PARKWAY". The normalisation here runs the other
way, and reusing Austin's would miss every match.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from .gis_result import (
    LookupResult,
    LookupStatus,
    fetch_json,
    socrata_headers,
)

_GEOSEARCH_URL = "https://geosearch.planninglabs.nyc/v2/search"
_PLUTO_URL = "https://data.cityofnewyork.us/resource/64uk-42ks.json"

_CITY = "New York City"

#: GeoSearch stores street types SPELLED OUT. Austin's layer abbreviates them;
#: running Austin's normalisation here would turn "5 AVENUE" into "5 AVE" and
#: match nothing.
_STREET_EXPANSIONS = {
    "ST": "STREET", "AVE": "AVENUE", "AV": "AVENUE", "BLVD": "BOULEVARD",
    "PKWY": "PARKWAY", "PKY": "PARKWAY", "RD": "ROAD", "DR": "DRIVE",
    "PL": "PLACE", "CT": "COURT", "LN": "LANE", "TER": "TERRACE",
    "TPKE": "TURNPIKE", "EXPY": "EXPRESSWAY", "PLZ": "PLAZA",
    "SQ": "SQUARE", "CIR": "CIRCLE", "HWY": "HIGHWAY",
}
_DIRECTION_EXPANSIONS = {
    "E": "EAST", "W": "WEST", "N": "NORTH", "S": "SOUTH",
}

_BOROUGHS = {
    "MANHATTAN": "Manhattan", "NEW YORK": "Manhattan", "NY": "Manhattan",
    "BROOKLYN": "Brooklyn", "KINGS": "Brooklyn",
    "QUEENS": "Queens",
    "BRONX": "Bronx", "THE BRONX": "Bronx",
    "STATEN ISLAND": "Staten Island", "RICHMOND": "Staten Island",
}

#: Ordinal suffixes are noise: GeoSearch stores "5 AVENUE", people write
#: "5th Ave". Stripped from both sides rather than expanded on one.
_ORDINAL = re.compile(r"\b(\d+)(ST|ND|RD|TH)\b")


def normalise_street(value: str) -> str:
    """
    A street as GeoSearch spells it: uppercase, expanded, no ordinal suffix.

    "5th Ave" → "5 AVENUE". "E 52nd St" → "EAST 52 STREET".
    """
    text = (value or "").upper().replace(".", "").replace(",", " ")
    text = _ORDINAL.sub(r"\1", text)
    words = [w for w in re.split(r"\s+", text) if w]
    out = []
    for index, word in enumerate(words):
        if word in _STREET_EXPANSIONS:
            out.append(_STREET_EXPANSIONS[word])
        elif word in _DIRECTION_EXPANSIONS and index == 0 and len(words) > 1:
            # Only a LEADING single letter is a direction. "E 52 ST" yes;
            # a trailing one would be a suffix direction, which New York
            # barely uses and which is not worth guessing at.
            out.append(_DIRECTION_EXPANSIONS[word])
        else:
            out.append(word)
    return " ".join(out)


def parse_address(address: str) -> dict[str, str]:
    """
    Split an address into the parts the match is checked against.

    The borough is taken only when the applicant actually wrote one. Assuming
    Manhattan because a New York address did not say otherwise is how
    "350 5 Avenue" quietly becomes the wrong building.
    """
    raw = (address or "").strip()
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    street_part = parts[0] if parts else ""

    borough = ""
    for part in parts[1:]:
        candidate = part.upper().strip()
        candidate = re.sub(r"\s+\d{5}(-\d{4})?$", "", candidate).strip()
        if candidate in _BOROUGHS:
            borough = _BOROUGHS[candidate]
            break

    match = re.match(r"^\s*([0-9]+[A-Z]?(?:-[0-9]+)?)\s+(.*)$", street_part.upper())
    housenumber = match.group(1) if match else ""
    street = normalise_street(match.group(2) if match else street_part)
    return {"housenumber": housenumber, "street": street, "borough": borough}


def lookup_address(address: str) -> LookupResult:
    """
    An address → BBL, BIN and coordinates, or an honest refusal.

    Rows are kept only when the house number and street come back the same as
    they went in. GeoSearch's own `confidence` and `match_type` are not usable
    for this — every row of every query measured, right and wrong alike, came
    back `fallback` at 0.8.
    """
    wanted = parse_address(address)
    if not wanted["housenumber"] or not wanted["street"]:
        return LookupResult(
            LookupStatus.NOT_FOUND,
            detail="address has no house number and street to match on",
        )

    status, body, detail = fetch_json(
        _GEOSEARCH_URL, {"text": address, "size": 10}, city=_CITY
    )
    if status is not LookupStatus.OK:
        return LookupResult(status, detail=detail)

    features = (body or {}).get("features") or []
    if not features:
        return LookupResult(LookupStatus.NOT_FOUND, detail="no matching address")

    matches: list[dict] = []
    for feature in features:
        props = feature.get("properties") or {}
        if (props.get("housenumber") or "").upper() != wanted["housenumber"]:
            continue
        if normalise_street(props.get("street") or "") != wanted["street"]:
            continue
        if wanted["borough"] and props.get("borough") != wanted["borough"]:
            continue
        bbl = ((props.get("addendum") or {}).get("pad") or {}).get("bbl")
        if not bbl:
            continue
        coords = (feature.get("geometry") or {}).get("coordinates") or [None, None]
        matches.append({
            "bbl": str(bbl).split(".")[0],
            "bin": ((props.get("addendum") or {}).get("pad") or {}).get("bin"),
            "label": props.get("label"),
            "borough": props.get("borough"),
            "postal_code": props.get("postalcode"),
            "lon": coords[0],
            "lat": coords[1],
        })

    if not matches:
        return LookupResult(
            LookupStatus.NOT_FOUND,
            detail=(
                f"nothing in New York's address index matches "
                f"{wanted['housenumber']} {wanted['street']}"
                + (f" in {wanted['borough']}" if wanted["borough"] else "")
            ),
        )

    distinct = {m["bbl"] for m in matches}
    if len(distinct) > 1:
        boroughs = sorted({m["borough"] for m in matches if m["borough"]})
        return LookupResult(
            LookupStatus.AMBIGUOUS,
            detail=(
                f"{wanted['housenumber']} {wanted['street']} exists on "
                f"{len(distinct)} different tax lots"
                + (f" ({', '.join(boroughs)})" if len(boroughs) > 1 else "")
                + ". The borough decides which one."
            ),
            data={"candidates": sorted(distinct)},
        )

    return LookupResult(LookupStatus.OK, data=matches[0])


def lookup_lot(bbl: str) -> LookupResult:
    """
    A BBL → its PLUTO row.

    PLUTO types everything as a string, including the numbers, and BBL comes
    back as "1000477501.00000000". Both are normalised here so a caller is not
    handed a float-shaped identifier or a lot area it has to parse.
    """
    if not bbl:
        return LookupResult(LookupStatus.NOT_FOUND, detail="no BBL supplied")

    status, body, detail = fetch_json(
        _PLUTO_URL,
        {"bbl": str(bbl).split(".")[0]},
        city=_CITY,
        # PLUTO is Socrata, the same as San Francisco's parcel table, so it is
        # subject to the same unauthenticated rate limit and reads the same
        # app token. GeoSearch is not Socrata and needs none.
        headers=socrata_headers(),
    )
    if status is not LookupStatus.OK:
        return LookupResult(status, detail=detail)

    rows = body if isinstance(body, list) else []
    if not rows:
        return LookupResult(
            LookupStatus.NOT_FOUND, detail=f"no PLUTO row for BBL {bbl}"
        )

    row = rows[0]

    def _number(key: str) -> Optional[float]:
        raw = row.get(key)
        if raw in (None, ""):
            return None
        try:
            return float(raw)
        except (TypeError, ValueError):
            return None

    def _int(key: str) -> Optional[int]:
        value = _number(key)
        return int(value) if value is not None else None

    # Every zoning district on the lot, in order. About 19,600 of New York's
    # 858,000 lots carry a second one — roughly one in forty-three — and on a
    # split lot WHICH district governs depends on where on the lot the work
    # is. Reporting only the first would answer a question nobody asked.
    districts = [
        (row.get(key) or "").strip()
        for key in ("zonedist1", "zonedist2", "zonedist3", "zonedist4")
        if (row.get(key) or "").strip()
    ]
    overlays = [
        (row.get(key) or "").strip()
        for key in ("overlay1", "overlay2")
        if (row.get(key) or "").strip()
    ]
    special = [
        (row.get(key) or "").strip()
        for key in ("spdist1", "spdist2", "spdist3")
        if (row.get(key) or "").strip()
    ]

    return LookupResult(
        LookupStatus.OK,
        data={
            "bbl": str(row.get("bbl") or bbl).split(".")[0],
            "address": (row.get("address") or "").strip(),
            "borough": (row.get("borough") or "").strip(),
            "zoning_districts": districts,
            "zone_code": districts[0] if districts else "",
            "split_zoned": len(districts) > 1,
            "commercial_overlays": overlays,
            "special_districts": special,
            "lot_area_sqft": _number("lotarea"),
            "building_area_sqft": _number("bldgarea"),
            "year_built": _int("yearbuilt"),
            "residential_units": _int("unitsres"),
            "num_floors": _number("numfloors"),
            "building_class": (row.get("bldgclass") or "").strip(),
        },
    )


def lookup_for_address(address: str) -> dict[str, Any]:
    """
    The whole chain, with each step's outcome preserved.

    Returned separately rather than merged, because the caller has to be able
    to say WHICH step failed. "We could not reach the city" and "that address
    is on four different tax lots" are different sentences and only one of
    them is the applicant's to resolve.
    """
    address_result = lookup_address(address)
    lot_result = LookupResult(LookupStatus.NOT_FOUND, detail="no BBL to look up")
    if address_result.ok:
        lot_result = lookup_lot(address_result.data["bbl"])
    return {"address": address_result, "lot": lot_result}


#: New York residential district prefixes. R1–R10 with their letter suffixes.
_RESIDENTIAL = re.compile(r"^R\d")
#: Manufacturing districts. A residential conversion in one is a special
#: permit question, not a by-right one.
_MANUFACTURING = re.compile(r"^M\d")
_COMMERCIAL = re.compile(r"^C\d")


def classify_zone(zone_code: str) -> str:
    """
    residential / commercial / manufacturing / unknown.

    Commercial is kept apart from manufacturing rather than lumped into
    "non-residential" as Austin's does, because in New York they are not the
    same answer: most C districts carry an equivalent residential district and
    housing is allowed by right, while an M district generally is not. Saying
    "not residential" of a C1-9 would be wrong.
    """
    code = (zone_code or "").strip().upper()
    if not code:
        return "unknown"
    if _RESIDENTIAL.match(code):
        return "residential"
    if _COMMERCIAL.match(code):
        return "commercial"
    if _MANUFACTURING.match(code):
        return "manufacturing"
    return "unknown"
