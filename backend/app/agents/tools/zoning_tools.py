"""
San José parcel and zoning lookup.

What was wrong
--------------
Both endpoints were dead. They pointed at `services2.arcgis.com/BaQSnHzW5lZ1z3nL`
at service names that no longer exist there, and ArcGIS answers an unknown
service with **HTTP 200** and an error body — so `raise_for_status()` passed,
`features` was absent, and every lookup returned None. Every caller read that
as "no parcel here".

The visible result, on every San José ADU, addition, deck, garage-conversion
and JADU scan: a finding titled "Zoning context" reading *"Zone: unknown. Lot
area: unknown. APN: unknown."* with `status="present"` and `confidence=0.9`,
evidenced as "San José ArcGIS REST queried". A dead integration reported as a
successful lookup that happened to find nothing.

`except Exception: return None` is what made that indistinguishable. A dead
service, a schema change, a timeout, a network outage and a genuine "this
point is outside San José" all produced the same value. So the functions here
return a `LookupResult` that says which of those happened, and the agent can
tell the applicant the difference between "your parcel is not in our data" and
"we could not reach the county".

How it works now
----------------
Three attribute queries against San José's own open-data service, chained so
that NO coordinate transformation is ever needed:

    address string -> Address layer      -> APN
    APN            -> Parcels layer      -> lot area + geometry (native SR)
    parcel centroid-> Zoning layer       -> zone code

The old path geocoded through the Census API and then queried with WGS84
degrees. That cannot work here whatever the endpoint: these layers are in
EPSG:2227 (California State Plane Zone 3, US survey feet) and the service does
NOT reproject query geometry — a lon/lat point lands far outside the layer
extent and matches nothing, silently. Verified directly: the same point
declared as 2227 returns features, declared as 4326 returns zero.

Staying in the service's own coordinate system removes the problem rather than
solving it. The only coordinates that cross a boundary are the ones the city
itself publishes on the Address layer, which are already WGS84 and are used
for display, never for a spatial query.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Optional

import requests

from .gis_result import LookupResult, LookupStatus, escape_sql

#: San José's public open-data map service. One service, many layers.
_SJ_BASE = (
    "https://geo.sanjoseca.gov/server/rest/services/OPN/OPN_OpenDataService"
    "/MapServer"
)
_LAYER_ADDRESS = 36
_LAYER_PARCELS = 270
_LAYER_ZONING = 401

#: The spatial reference those layers are published in — California State
#: Plane Zone 3, US survey feet. Every spatial query below is made in it.
_SJ_WKID = 2227

_TIMEOUT = 10

#: Kept for the display half of a finding. The city publishes its own lat/long
#: on the Address layer, so this is no longer on the path to a zoning answer.
_CENSUS_GEOCODE_URL = (
    "https://geocoding.geo.census.gov/geocoder/locations/onelineaddress"
)


# The status vocabulary and the ArcGIS query live in `gis_result` now, shared
# with Austin and New York. They were defined here first, and keeping a second
# copy cost a real bug: `zoning.py` imported THIS `LookupStatus`, so
# `nyc_gis`'s AMBIGUOUS — a different enum class with the same name — never
# matched, and an address that exists on two tax lots in two boroughs was
# reported as "not found". Two enums with one name compare False and say
# nothing about it.


def _query(layer: int, params: dict) -> LookupResult:
    """
    One ArcGIS query, with the failure modes kept apart.

    ArcGIS returns HTTP 200 with an `error` object for a bad service name, a
    bad layer, a malformed where-clause and a rejected query alike. Checking
    the status code alone is what let a dead endpoint look like an empty one
    for as long as it did, so the body is checked too.
    """
    url = f"{_SJ_BASE}/{layer}/query"
    try:
        resp = requests.get(url, params={"f": "json", **params}, timeout=_TIMEOUT)
    except requests.RequestException as exc:
        return LookupResult(
            LookupStatus.UNAVAILABLE,
            detail=f"could not reach San José GIS ({type(exc).__name__})",
        )

    if resp.status_code != 200:
        return LookupResult(
            LookupStatus.UNAVAILABLE,
            detail=f"San José GIS returned HTTP {resp.status_code}",
        )

    try:
        body = resp.json()
    except ValueError:
        return LookupResult(
            LookupStatus.UNAVAILABLE,
            detail="San José GIS returned a non-JSON body",
        )

    if isinstance(body, dict) and "error" in body:
        message = (body["error"] or {}).get("message", "unknown error")
        return LookupResult(
            LookupStatus.UNAVAILABLE,
            detail=f"San José GIS error: {message}",
        )

    features = body.get("features") or []
    if not features:
        return LookupResult(LookupStatus.NOT_FOUND, detail="no matching feature")

    return LookupResult(LookupStatus.OK, data={"features": features})


def _escape(value: str) -> str:
    """Single quotes are the only metacharacter an ArcGIS where-clause needs."""
    return value.replace("'", "''")


def lookup_address(address: str) -> LookupResult:
    """
    An address string → the city's own record for it, including the APN.

    Matched on the street portion only. The Address layer stores
    `FullAddress` without city or state ("200 E Santa Clara St"), so passing a
    full postal address matches nothing — a failure that would look exactly
    like "this address is not in San José" without this note.
    """
    street = address.split(",")[0].strip()
    if not street:
        return LookupResult(LookupStatus.NOT_FOUND, detail="empty address")

    fields = "FullAddress,FullMailing,APN,Post_Code,Lat,Long"
    result = _query(
        _LAYER_ADDRESS,
        {
            "where": f"UPPER(FullAddress) = '{_escape(street.upper())}'",
            "outFields": fields,
            "returnGeometry": "false",
            "resultRecordCount": 1,
        },
    )

    if result.status is LookupStatus.NOT_FOUND:
        # No exact row. Either the street is spelled differently, or this is a
        # multi-unit building — the layer stores those per unit, so
        # "1898 Meridian Ave" exists only as "1898 Meridian Ave 1" and up.
        prefix = _query(
            _LAYER_ADDRESS,
            {
                "where": f"UPPER(FullAddress) LIKE '{_escape(street.upper())}%'",
                "outFields": fields,
                "returnGeometry": "false",
                "resultRecordCount": 25,
            },
        )
        if not prefix.ok:
            return prefix
        apns = {
            str((f.get("attributes") or {}).get("APN") or "").strip()
            for f in prefix.data["features"]
        }
        apns.discard("")
        if len(apns) > 1:
            return LookupResult(
                LookupStatus.AMBIGUOUS,
                detail=(
                    f"{street} matches {len(apns)} parcels with different APNs — "
                    f"a multi-unit address. The unit number decides which parcel "
                    f"the work is on."
                ),
                data={"candidates": sorted(apns)},
            )
        result = prefix

    if not result.ok:
        return result

    attrs = result.data["features"][0].get("attributes", {})
    # The Address layer types APN as a number and the Parcels layer types it
    # as text, so the value that comes out of one cannot be fed to the other
    # without this. An int here raised AttributeError on `.strip()`, which at
    # least failed loudly; the quieter version of the same mismatch is a
    # where-clause of `APN = '46724117.0'` matching nothing.
    apn = str(attrs.get("APN") or "").strip()
    if not apn:
        return LookupResult(
            LookupStatus.NOT_FOUND,
            detail="address found but carries no APN",
        )
    return LookupResult(
        LookupStatus.OK,
        data={
            "apn": apn,
            "matched_address": attrs.get("FullMailing") or attrs.get("FullAddress"),
            "postal_code": attrs.get("Post_Code"),
            # The city's own WGS84 coordinates. Display only — never used for a
            # spatial query, because the layers are not in WGS84.
            "lat": attrs.get("Lat"),
            "lon": attrs.get("Long"),
        },
    )


def lookup_parcel(apn: str) -> LookupResult:
    """
    An APN → lot area and a point inside the parcel, in the service's own SR.

    `SHAPE_Area` is the authoritative lot area and comes back in square feet
    because the layer's units are US survey feet. The centroid is computed
    from the ring rather than requested, so no second round trip is needed and
    no coordinate ever leaves EPSG:2227.
    """
    if not apn:
        return LookupResult(LookupStatus.NOT_FOUND, detail="no APN supplied")

    result = _query(
        _LAYER_PARCELS,
        {
            "where": f"APN = '{_escape(apn)}'",
            "outFields": "APN,SHAPE_Area,PARCELTYPE",
            "returnGeometry": "true",
            "resultRecordCount": 1,
        },
    )
    if not result.ok:
        return result

    feature = result.data["features"][0]
    attrs = feature.get("attributes", {})
    rings = (feature.get("geometry") or {}).get("rings") or []
    centroid = None
    if rings and rings[0]:
        ring = rings[0]
        centroid = (
            sum(p[0] for p in ring) / len(ring),
            sum(p[1] for p in ring) / len(ring),
        )

    return LookupResult(
        LookupStatus.OK,
        data={
            "apn": str(attrs.get("APN") or "").strip(),
            "lot_area_sqft": attrs.get("SHAPE_Area"),
            "parcel_type": attrs.get("PARCELTYPE"),
            "centroid_state_plane": centroid,
        },
    )


def lookup_zoning(point_state_plane: tuple[float, float]) -> LookupResult:
    """
    A point in EPSG:2227 → the zoning district containing it.

    The point must already be in the service's spatial reference. Passing
    lon/lat here returns nothing at all, with no error — which is exactly how
    this integration failed silently before.
    """
    if not point_state_plane:
        return LookupResult(LookupStatus.NOT_FOUND, detail="no point supplied")

    x, y = point_state_plane
    result = _query(
        _LAYER_ZONING,
        {
            "geometry": f'{{"x":{x},"y":{y},"spatialReference":{{"wkid":{_SJ_WKID}}}}}',
            "geometryType": "esriGeometryPoint",
            "spatialRel": "esriSpatialRelIntersects",
            "outFields": "ZONING,ZONINGABBREV,PDUSE",
            "returnGeometry": "false",
            "resultRecordCount": 1,
        },
    )
    if not result.ok:
        return result

    attrs = result.data["features"][0].get("attributes", {})
    return LookupResult(
        LookupStatus.OK,
        data={
            "zone_code": (attrs.get("ZONINGABBREV") or attrs.get("ZONING") or "").strip(),
            "zone_name": (attrs.get("ZONING") or "").strip(),
            "planned_development_use": attrs.get("PDUSE"),
        },
    )


def lookup_parcel_for_address(address: str) -> dict[str, Any]:
    """
    The whole chain, with each step's outcome preserved.

    Returns the three results rather than a merged blob, because the caller
    has to be able to say WHICH step failed. "We could not reach the city's
    GIS" and "that address is not in San José" are different sentences and
    only one of them is the applicant's problem.
    """
    address_result = lookup_address(address)
    parcel_result = LookupResult(LookupStatus.NOT_FOUND, detail="no APN to look up")
    zoning_result = LookupResult(LookupStatus.NOT_FOUND, detail="no parcel to locate")

    if address_result.ok:
        parcel_result = lookup_parcel(address_result.data["apn"])
        if parcel_result.ok and parcel_result.data.get("centroid_state_plane"):
            zoning_result = lookup_zoning(
                parcel_result.data["centroid_state_plane"]
            )

    return {
        "address": address_result,
        "parcel": parcel_result,
        "zoning": zoning_result,
        "queried_at": datetime.now(timezone.utc).isoformat(),
    }


def geocode_address(address: str) -> Optional[dict]:
    """
    Census geocoder. Retained for display and for jurisdictions with no GIS.

    Deliberately NOT on the path to a San José zoning answer any more: its
    output is WGS84, the layers are State Plane, and the service does not
    reproject. Chaining through the city's own Address layer avoids the
    conversion entirely.
    """
    try:
        resp = requests.get(
            _CENSUS_GEOCODE_URL,
            params={"address": address, "benchmark": "Public_AR_Current", "format": "json"},
            timeout=_TIMEOUT,
        )
        resp.raise_for_status()
        matches = resp.json().get("result", {}).get("addressMatches", [])
        if not matches:
            return None
        best = matches[0]
        coords = best.get("coordinates", {})
        return {
            "lat": coords.get("y"),
            "lon": coords.get("x"),
            "matched_address": best.get("matchedAddress", address),
            "confidence": 1.0,
        }
    except Exception:
        return None


def evaluate_adu_constraints(
    zone_code: str, adu_subtype: Optional[str] = None
) -> dict:
    constraints: list[str] = []
    notes: list[str] = []

    if not zone_code:
        return {"permitted": "unknown", "constraints": constraints, "notes": notes}

    prefix = zone_code.upper().split("-")[0].strip()

    if prefix in ("R1", "R2", "R3", "RM", "RD", "A"):
        permitted: bool | str = True
    elif prefix == "RH":
        permitted = True
        constraints.append("Hillside zone: geotechnical report likely required")
    elif prefix == "PD":
        permitted = "conditional"
        notes.append(
            "Planned Development — verify ADU allowance in specific PD conditions"
        )
    elif prefix in ("C", "I", "IP", "IG", "IL"):
        permitted = False
    else:
        if zone_code.upper().startswith(("C", "I")):
            permitted = False
        else:
            permitted = "unknown"

    return {"permitted": permitted, "constraints": constraints, "notes": notes}
