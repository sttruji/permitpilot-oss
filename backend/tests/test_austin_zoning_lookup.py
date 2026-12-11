"""
Austin's zoning lookup — the second city, and the one that proves the first
city's assumptions do not travel.

Three layers on the City of Austin's own ArcGIS org, all verified live:

    LOCATION_address_points    465,719 rows — address → a point ON the parcel
    Current_Zoning_gdb          21,915 rows — ZONING_ZTYPE, BASE_ZONE, ZONE_NAME
    BOUNDARIES_jurisdictions       388 rows — FULL PURPOSE / LIMITED / ETJ

Two things went wrong while writing it, and both are guarded here.

**The geocoder lands in the street.** The Census geocoder interpolates along
street CENTERLINES; Austin's zoning polygons cover parcels, not rights-of-way.
Geocoding two residential addresses and querying zoning at the result returned
zero features both times, while the same query at a polygon's own centroid
worked — the points were in the road. It fails by finding nothing, which is
the failure mode that looks like data.

**A direction word before a street type is a street NAME.** Austin has a West
Avenue. The layer stores "3508 WEST AVE" with `STREET_NAME = 'WEST'`, so
abbreviating it to "3508 W AVE" matches zero of its 193 addresses.

And the thing that does NOT transfer from San José: these are hosted feature
services and they reproject, so they are queried in WGS84. San José's older
MapServer does not and must be queried in EPSG:2227 throughout. Assuming
either behaviour in the other city returns zero features and no error.

Offline. `requests.get` is stubbed, because a test that needs the network
tells you about the network.
"""

from __future__ import annotations

import json

import pytest

from app.agents import zoning
from app.agents.tools import austin_gis
from app.agents.tools.gis_result import LookupStatus
from app.agents.workflows import get_workflow


class _Resp:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


def _stub(monkeypatch, payload, capture=None, status_code=200):
    def fake_get(url, params=None, timeout=None):
        if capture is not None:
            capture.append({"url": url, "params": params})
        return _Resp(payload, status_code)

    # `austin_gis` has no `requests` of its own — every call goes through
    # `arcgis_query` in the shared module, which is the only place to patch.
    from app.agents.tools import gis_result

    monkeypatch.setattr(gis_result.requests, "get", fake_get)


ARCGIS_DEAD_SERVICE = {"error": {"code": 400, "message": "Invalid URL"}}


def _address_rows(points):
    return {
        "features": [
            {
                "attributes": {"FULL_STREET_NAME": "1306 E 52ND ST", "ADDRESS": 1306},
                "geometry": {"x": lon, "y": lat},
            }
            for lon, lat in points
        ]
    }


# ── address normalisation ────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "written,expected",
    [
        ("1306 East 52nd Street, Austin, TX 78723", "1306 E 52ND ST"),
        ("205 E 52ND ST", "205 E 52ND ST"),
        ("1100 Congress Avenue, Austin, TX", "1100 CONGRESS AVE"),
        ("900 South Lamar Boulevard", "900 S LAMAR BLVD"),
    ],
)
def test_an_applicants_spelling_becomes_the_layers_spelling(written, expected):
    assert austin_gis.normalise_address(written) == expected


def test_a_direction_before_a_street_type_is_a_street_name():
    """
    Austin has a West Avenue.

    The layer stores "3508 WEST AVE" with STREET_NAME='WEST'. Abbreviating it
    to "W AVE" matched zero of its 193 addresses — the rule cannot be "expand
    every direction word".
    """
    assert austin_gis.normalise_address("3508 West Ave") == "3508 WEST AVE"


def test_both_spellings_are_offered_because_the_string_cannot_decide():
    """
    "W AVE" and "WEST AVE" are both things a person writes.

    Which one is in the data depends on whether the word is a direction or the
    street's name, and that is not decidable from the address alone — so both
    go into one query rather than guessing.
    """
    for written in ("3508 West Ave", "3508 W Ave"):
        assert set(austin_gis.address_candidates(written)) == {
            "3508 W AVE",
            "3508 WEST AVE",
        }


# ── failure modes ────────────────────────────────────────────────────────────


def test_an_arcgis_error_body_is_unavailable(monkeypatch):
    """HTTP 200 with an error where features go — the San José shape."""
    _stub(monkeypatch, ARCGIS_DEAD_SERVICE)
    result = austin_gis.lookup_address("1306 E 52ND ST")
    assert result.status is LookupStatus.UNAVAILABLE
    assert "Austin GIS" in result.detail


def test_an_empty_result_is_not_found(monkeypatch):
    _stub(monkeypatch, {"features": []})
    assert austin_gis.lookup_address("99999 Nowhere Blvd").status is (
        LookupStatus.NOT_FOUND
    )


def test_rows_at_one_location_are_a_single_answer(monkeypatch):
    """
    Several rows for one structure is normal, not a conflict.

    Austin's layer often carries more than one row at the same coordinates;
    refusing to answer there would refuse a question it can answer.
    """
    _stub(monkeypatch, _address_rows([(-97.70504, 30.30847)] * 3))
    assert austin_gis.lookup_address("1306 E 52ND ST").status is LookupStatus.OK


def test_rows_at_different_locations_are_ambiguous(monkeypatch):
    """Same address string, two real places — picking one invents an answer."""
    _stub(
        monkeypatch,
        _address_rows([(-97.70504, 30.30847), (-97.72157, 30.31634)]),
    )
    result = austin_gis.lookup_address("1306 E 52ND ST")
    assert result.status is LookupStatus.AMBIGUOUS
    assert len(result.data["candidates"]) == 2


# ── the spatial reference, which is the opposite of San José's ───────────────


def test_austin_is_queried_in_wgs84(monkeypatch):
    """
    Austin's hosted feature services reproject; San José's MapServer does not.

    Verified live before relying on it. Sending State Plane here, or WGS84
    there, returns zero features and no error — the failure that looks like
    an answer.
    """
    captured: list[dict] = []
    _stub(monkeypatch, {"features": []}, capture=captured)
    austin_gis.lookup_zoning(30.30847, -97.70504)

    geometry = json.loads(captured[0]["params"]["geometry"])
    assert geometry["spatialReference"]["wkid"] == 4326
    assert -180 <= geometry["x"] <= 180, "x must be a longitude here"
    assert -90 <= geometry["y"] <= 90, "y must be a latitude here"


def test_the_two_cities_do_not_share_a_spatial_reference(monkeypatch):
    """Stated on its own, because assuming they do is the whole trap."""
    from app.agents.tools import zoning_tools

    austin_calls: list[dict] = []
    _stub(monkeypatch, {"features": []}, capture=austin_calls)
    austin_gis.lookup_zoning(30.30847, -97.70504)

    sj_calls: list[dict] = []

    def fake_get(url, params=None, timeout=None):
        sj_calls.append({"params": params})
        return _Resp({"features": []})

    monkeypatch.setattr(zoning_tools.requests, "get", fake_get)
    from app.agents.tools import gis_result

    monkeypatch.setattr(gis_result.requests, "get", fake_get)
    zoning_tools.lookup_zoning((6158760.42, 1948389.79))

    austin_sr = json.loads(austin_calls[0]["params"]["geometry"])["spatialReference"]
    sj_sr = json.loads(sj_calls[0]["params"]["geometry"])["spatialReference"]
    assert austin_sr["wkid"] == 4326
    assert sj_sr["wkid"] == 2227


# ── zone classification ──────────────────────────────────────────────────────


@pytest.mark.parametrize("base", ["SF-3", "SF-6", "MF-2", "RR"])
def test_residential_base_zones_classify(base):
    assert austin_gis.classify_zone(base) == "residential"


@pytest.mark.parametrize("base", ["CS", "GR", "LI", "IP"])
def test_commercial_and_industrial_classify(base):
    assert austin_gis.classify_zone(base) == "non_residential"


@pytest.mark.parametrize("base", ["", "UNZ", "PUD", "TOD", None])
def test_anything_unrecognised_stays_unknown(base):
    """
    "unknown" covers most of the map and is a real answer.

    Planned developments, unzoned land and the Capitol complex all land here,
    and guessing would put a confident zoning claim in front of an applicant.
    """
    assert austin_gis.classify_zone(base) == "unknown"


# ── what the agent reports ───────────────────────────────────────────────────


def _run(monkeypatch, payload, permit_type="addition"):
    _stub(monkeypatch, payload)
    return zoning.run(
        {
            "jurisdiction": "austin",
            "classified_permit_type": permit_type,
            "address": "1306 E 52nd St, Austin, TX",
        }
    )


def _titles(result):
    return [
        f["title"] if isinstance(f, dict) else f.title for f in result["findings"]
    ]


def _field(finding, key):
    return finding[key] if isinstance(finding, dict) else getattr(finding, key)


def test_a_dead_service_is_never_a_finding_about_the_property(monkeypatch):
    result = _run(monkeypatch, ARCGIS_DEAD_SERVICE)
    assert "Zoning lookup unavailable" in _titles(result)
    assert "Zoning context" not in _titles(result)
    assert result["zoning_district"] is None
    assert result["errors"]
    unavailable = next(
        f for f in result["findings"]
        if _field(f, "title") == "Zoning lookup unavailable"
    )
    assert "not a finding about the property" in _field(unavailable, "description")


def test_an_unknown_address_reads_differently_from_an_outage(monkeypatch):
    outage = _titles(_run(monkeypatch, ARCGIS_DEAD_SERVICE))
    missing = _titles(_run(monkeypatch, {"features": []}))
    assert outage != missing
    assert any("not found in Austin records" in t for t in missing)


# ── the two gates ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "permit_type,should_run",
    [
        ("addition", True),
        ("adu", True),
        ("garage_conversion", True),
        ("decks", True),
        ("kitchen_remodel", False),
        ("bathroom_remodel", False),
        ("electrical_panel_upgrade", False),
        ("solar_storage", False),
    ],
)
def test_zoning_runs_only_where_the_footprint_changes(permit_type, should_run):
    """
    The same split San José uses.

    An interior remodel, a panel upgrade and a rooftop array change nothing
    about what sits on the lot, so the district does not bear on them.
    """
    spec = get_workflow("austin", permit_type)
    skipped = "zoning" in (spec.skip_pipeline_nodes or ())
    assert skipped is not should_run


def test_the_skip_gate_actually_stops_the_lookup(monkeypatch):
    """Both gates are real: the workflow skip and supports_zoning_lookup."""
    calls: list[dict] = []
    _stub(monkeypatch, {"features": []}, capture=calls)
    result = zoning.run(
        {
            "jurisdiction": "austin",
            "classified_permit_type": "kitchen_remodel",
            "address": "1306 E 52nd St, Austin, TX",
        }
    )
    assert result["findings"] == []
    assert calls == []


def test_no_city_is_left_without_an_integration():
    """
    This test used to be a parametrised list of cities with no GIS wired up.

    It named NYC and San Francisco, then just San Francisco, and now names
    nobody — all four have a lookup. Kept as the positive assertion rather
    than deleted, because it is the thing that would notice a jurisdiction
    being added without one.
    """
    from app.agents.jurisdictions import all_slugs, supports_zoning_lookup

    missing = [s for s in all_slugs() if not supports_zoning_lookup(s)]
    assert missing == [], f"no zoning integration for: {missing}"
