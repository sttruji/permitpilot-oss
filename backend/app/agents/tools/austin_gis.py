"""
Austin parcel, zoning and jurisdiction lookup.

Three layers on the City of Austin's own ArcGIS Online org
(`0L95CJ0VTaxqcmED`, published by CTM), all verified live while this was
written:

    LOCATION_address_points    465,719 rows — address → a point ON the parcel
    Current_Zoning_gdb          21,915 rows — ZONING_ZTYPE, BASE_ZONE, ZONE_NAME
    BOUNDARIES_jurisdictions       388 rows — FULL PURPOSE / LIMITED / ETJ

Why the address layer rather than a geocoder
--------------------------------------------
The Census geocoder interpolates along street CENTERLINES, and Austin's zoning
polygons cover parcels, not rights-of-way. Geocoding two residential addresses
and querying zoning at the result returned zero features both times, while the
same query at a polygon's own centroid worked — the points had landed in the
street. A geocoder is the wrong instrument for a point-in-polygon question
about a parcel, and it fails by finding nothing rather than by erroring.

Austin's address layer puts the point on the property, so the zoning answer is
about the property.

What is different from San José
-------------------------------
These are ArcGIS Online HOSTED feature services and they DO reproject: a WGS84
point is accepted and transformed server-side, verified against a point whose
answer was known. San José's is an older ArcGIS Server MapServer that does
not, which is why that integration has to stay in EPSG:2227 throughout. Same
shape of problem, opposite answer, and assuming either one would be wrong in
the other city.

What is NOT here
----------------
Lot area. Austin's `BOUNDARIES_city_of_austin_parcel` is 3,993 rows of
CITY-OWNED property, not the parcel fabric — the assessor data belongs to
Travis, Williamson and Hays counties, which are three more integrations with
three more schemas. `evaluate_envelope` needs a lot area, so it keeps taking
it from the applicant until that exists. Reporting an unknown lot area is
correct; sourcing it from a layer of city-owned land would not be.
"""

from __future__ import annotations

import json
import re
from typing import Any, Optional

from .gis_result import LookupResult, LookupStatus, arcgis_query, escape_sql

_ORG = "https://services.arcgis.com/0L95CJ0VTaxqcmED/arcgis/rest/services"
_ADDRESS_URL = f"{_ORG}/LOCATION_address_points/FeatureServer/0/query"
_ZONING_URL = f"{_ORG}/Current_Zoning_gdb/FeatureServer/0/query"
_JURISDICTION_URL = f"{_ORG}/BOUNDARIES_jurisdictions/FeatureServer/0/query"

_CITY = "Austin"

#: `FULL_STREET_NAME` holds the WHOLE address — "1306 E 52ND ST" — despite its
#: name, uppercase, with the direction as a single letter and the street type
#: abbreviated. Matching against it means normalising the applicant's spelling
#: to the same shape.
_STREET_TYPES = {
    "STREET": "ST", "AVENUE": "AVE", "ROAD": "RD", "DRIVE": "DR",
    "BOULEVARD": "BLVD", "LANE": "LN", "COURT": "CT", "CIRCLE": "CIR",
    "TRAIL": "TRL", "PARKWAY": "PKWY", "PLACE": "PL", "TERRACE": "TER",
    "HIGHWAY": "HWY", "COVE": "CV", "PASS": "PASS", "PATH": "PATH",
    "RIDGE": "RDG", "BEND": "BND", "LOOP": "LOOP", "RUN": "RUN",
}
_DIRECTIONS = {
    "NORTH": "N", "SOUTH": "S", "EAST": "E", "WEST": "W",
    "NORTHEAST": "NE", "NORTHWEST": "NW", "SOUTHEAST": "SE", "SOUTHWEST": "SW",
}

#: Both spellings of every street type, because the "is this word a direction
#: or a street name" test has to recognise "AVE" as readily as "AVENUE".
#: Checking membership of `_STREET_TYPES` alone tests only the long forms —
#: the keys — so "3508 WEST AVE" read AVE as an ordinary word, decided WEST
#: was a direction, and abbreviated a street name that 193 Austin addresses
#: spell out.
_STREET_TYPE_TOKENS = frozenset(_STREET_TYPES) | frozenset(_STREET_TYPES.values())


def normalise_address(address: str) -> str:
    """
    An applicant's spelling → the layer's spelling.

    "1306 East 52nd Street, Austin, TX 78723" → "1306 E 52ND ST". The city and
    state are dropped because the layer stores neither, and a full postal
    address matches nothing — a failure indistinguishable from "this address is
    not in Austin" unless it is handled here.

    A direction word immediately before a street TYPE is a street NAME, not a
    direction. Austin has a West Avenue: the layer stores "3508 WEST AVE" with
    `STREET_NAME = 'WEST'`, and abbreviating it to "3508 W AVE" matches zero of
    its 193 addresses. `address_candidates` covers the case where the
    applicant writes the other one.
    """
    street = (address or "").split(",")[0].strip().upper()
    street = street.replace(".", "")
    words = [w for w in re.split(r"\s+", street) if w]
    out: list[str] = []
    for index, word in enumerate(words):
        following = words[index + 1] if index + 1 < len(words) else ""
        is_direction_slot = (
            word in _DIRECTIONS
            and 0 < index < len(words) - 1
            and following not in _STREET_TYPE_TOKENS
        )
        if is_direction_slot:
            out.append(_DIRECTIONS[word])
        elif word in _STREET_TYPES:
            out.append(_STREET_TYPES[word])
        else:
            out.append(word)
    return " ".join(out)


#: Reverse of `_DIRECTIONS`, for rebuilding the spelled-out form.
_DIRECTION_WORDS = {short: long for long, short in _DIRECTIONS.items()}


def address_candidates(address: str) -> list[str]:
    """
    Every spelling of this address the layer might be using.

    One query with an IN clause rather than several round trips. The variants
    that matter are the direction ones, because "W AVE" and "WEST AVE" are
    both things a person writes and only one of them is in the data — which
    one depends on whether the word is a direction or the street's name, and
    that is not decidable from the string alone.
    """
    primary = normalise_address(address)
    if not primary:
        return []

    candidates = {primary}
    words = primary.split()
    for index, word in enumerate(words):
        if 0 < index < len(words) - 1:
            if word in _DIRECTION_WORDS:
                swapped = list(words)
                swapped[index] = _DIRECTION_WORDS[word]
                candidates.add(" ".join(swapped))
            elif word in _DIRECTIONS:
                swapped = list(words)
                swapped[index] = _DIRECTIONS[word]
                candidates.add(" ".join(swapped))
    return sorted(candidates)


def lookup_address(address: str) -> LookupResult:
    """
    An address string → a point on the parcel, in WGS84.

    Several rows for one address is the normal case for a duplex or a unit
    building. They are only ambiguous if they sit at meaningfully different
    points; Austin's layer often carries several rows for one structure at the
    same coordinates, and calling that ambiguous would refuse to answer a
    question it can answer.
    """
    normalised = normalise_address(address)
    candidates = address_candidates(address)
    if not candidates:
        return LookupResult(LookupStatus.NOT_FOUND, detail="empty address")

    in_clause = ", ".join(f"'{escape_sql(c)}'" for c in candidates)
    result = arcgis_query(
        _ADDRESS_URL,
        {
            "where": f"UPPER(FULL_STREET_NAME) IN ({in_clause})",
            "outFields": "FULL_STREET_NAME,ADDRESS,STREET_NAME,ADDRESS_TYPE",
            "returnGeometry": "true",
            "outSR": "4326",
            "resultRecordCount": 25,
        },
        city=_CITY,
    )
    if not result.ok:
        return result

    features = result.data["features"]
    points = []
    for feature in features:
        geometry = feature.get("geometry") or {}
        if geometry.get("x") is not None and geometry.get("y") is not None:
            points.append((round(geometry["x"], 5), round(geometry["y"], 5)))

    if not points:
        return LookupResult(
            LookupStatus.NOT_FOUND, detail="address row carries no location"
        )

    # Rounded to 5 decimal places — about a metre. Rows further apart than that
    # are different places wearing the same address.
    if len(set(points)) > 1:
        return LookupResult(
            LookupStatus.AMBIGUOUS,
            detail=(
                f"{normalised} matches {len(set(points))} separate locations in "
                f"Austin's address layer. A unit or building number would "
                f"resolve it."
            ),
            data={"candidates": sorted(set(points))},
        )

    attrs = features[0].get("attributes", {})
    lon, lat = points[0]
    return LookupResult(
        LookupStatus.OK,
        data={
            "matched_address": attrs.get("FULL_STREET_NAME") or normalised,
            "lat": lat,
            "lon": lon,
        },
    )


def _point_query(url: str, lat: float, lon: float, out_fields: str) -> LookupResult:
    """
    A point-in-polygon query in WGS84.

    Safe here and NOT safe in San José: these are hosted feature services and
    they reproject. Verified rather than assumed — a point whose zoning was
    known returned the same answer declared as 4326 and as the layer's own
    EPSG:2277.
    """
    return arcgis_query(
        url,
        {
            "geometry": json.dumps(
                {"x": lon, "y": lat, "spatialReference": {"wkid": 4326}}
            ),
            "geometryType": "esriGeometryPoint",
            "inSR": "4326",
            "spatialRel": "esriSpatialRelIntersects",
            "outFields": out_fields,
            "returnGeometry": "false",
            "resultRecordCount": 1,
        },
        city=_CITY,
    )


def lookup_zoning(lat: float, lon: float) -> LookupResult:
    result = _point_query(_ZONING_URL, lat, lon, "ZONING_ZTYPE,BASE_ZONE,ZONE_NAME")
    if not result.ok:
        return result
    attrs = result.data["features"][0].get("attributes", {})
    return LookupResult(
        LookupStatus.OK,
        data={
            # The full code carries overlays: SF-3-NP is base SF-3 under a
            # neighbourhood plan, SF-6-CO-NP adds a conditional overlay. The
            # base is what a use question is answered against; the overlays
            # are why the answer may still need checking.
            "zone_code": (attrs.get("ZONING_ZTYPE") or "").strip(),
            "base_zone": (attrs.get("BASE_ZONE") or "").strip(),
            "zone_name": (attrs.get("ZONE_NAME") or "").strip(),
        },
    )


def lookup_jurisdiction(lat: float, lon: float) -> LookupResult:
    """
    Full purpose, limited purpose, or extraterritorial jurisdiction.

    Not a curiosity: it is the fact `inside_city_limits` asks for, and in the
    builder it decides whether a ground-mount solar array takes a full
    Residential Plan Review or stays on the Auxiliary Power EP route.
    """
    result = _point_query(
        _JURISDICTION_URL, lat, lon, "JURISDICTION_TYPE,JURISDICTION_LABEL,CITY_NAME"
    )
    if not result.ok:
        return result
    attrs = result.data["features"][0].get("attributes", {})
    jurisdiction_type = (attrs.get("JURISDICTION_TYPE") or "").strip().upper()
    return LookupResult(
        LookupStatus.OK,
        data={
            "jurisdiction_type": jurisdiction_type,
            "jurisdiction_label": (attrs.get("JURISDICTION_LABEL") or "").strip(),
            "city_name": (attrs.get("CITY_NAME") or "").strip(),
            "inside_city_limits": jurisdiction_type == "FULL",
        },
    )


def lookup_for_address(address: str) -> dict[str, Any]:
    """
    The whole chain, with each step's outcome preserved.

    Returned separately rather than merged, because the caller has to be able
    to say WHICH step failed. "We could not reach Austin's GIS" and "that
    address is not in Austin's records" are different sentences and only one
    of them is the applicant's problem.
    """
    address_result = lookup_address(address)
    zoning_result = LookupResult(
        LookupStatus.NOT_FOUND, detail="no location to look up"
    )
    jurisdiction_result = LookupResult(
        LookupStatus.NOT_FOUND, detail="no location to look up"
    )

    if address_result.ok:
        lat = address_result.data["lat"]
        lon = address_result.data["lon"]
        zoning_result = lookup_zoning(lat, lon)
        jurisdiction_result = lookup_jurisdiction(lat, lon)

    return {
        "address": address_result,
        "zoning": zoning_result,
        "jurisdiction": jurisdiction_result,
    }


#: Austin base zones where a residential use is the point of the district.
#:
#: Deliberately narrow, and deliberately not a yes/no on ADUs. Austin's HOME
#: amendments changed what is allowed on SF-1/SF-2/SF-3 and the answer now
#: depends on unit count, lot size and which HOME phase applies — questions
#: `envelope.py` already answers from stated facts. What the GIS adds is the
#: DISTRICT, and a district that is plainly non-residential is worth saying
#: out loud before somebody draws an ADU on it.
_RESIDENTIAL_BASE_ZONES = frozenset({
    "SF-1", "SF-2", "SF-3", "SF-4A", "SF-4B", "SF-5", "SF-6",
    "MF-1", "MF-2", "MF-3", "MF-4", "MF-5", "MF-6",
    "RR", "LA", "R&D",
})

_NON_RESIDENTIAL_PREFIXES = ("CS", "CR", "GR", "LR", "LI", "IP", "MI", "W/LO", "DMU")


def classify_zone(base_zone: str) -> str:
    """
    residential / non_residential / unknown, and nothing stronger.

    "unknown" is a real answer here and covers most of the map: planned
    developments, unzoned land, overlays and the Capitol complex all resolve to
    codes this does not recognise, and guessing at them would put a confident
    zoning claim in front of an applicant.
    """
    code = (base_zone or "").strip().upper()
    if not code:
        return "unknown"
    if code in _RESIDENTIAL_BASE_ZONES:
        return "residential"
    if code.startswith(_NON_RESIDENTIAL_PREFIXES):
        return "non_residential"
    return "unknown"
