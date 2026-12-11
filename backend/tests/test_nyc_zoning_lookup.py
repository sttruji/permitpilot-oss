"""
New York's lot lookup, and the search that will always answer you.

Two public services, neither ArcGIS, neither needing a key:

    geosearch.planninglabs.nyc    address → BBL, BIN, coordinates, borough
    data.cityofnewyork.us 64uk-42ks    PLUTO — one row per tax lot

PLUTO is the richest dataset of the three cities: zoning districts, lot area,
year built and residential unit count on one row. The year built is what
decides the pre-April-1987 asbestos gate, and the residential unit count is
what decides the one-or-two-family ceiling-height threshold — both facts the
builder otherwise has to ask for.

**GeoSearch is a SEARCH, not a lookup.** It ranks fuzzy matches and always
returns something plausible. Measured against the live service:

    "350 5 Avenue, Manhattan"   6 rows, 4 distinct BBLs, including a
                                Brooklyn lot at 350 5 AVENUE
    "1 Bay Ridge Parkway"       6 rows, 6 distinct BBLs — 1071, 1063 and
                                1017 Bay Ridge Parkway among them
    "120 Broadway"              rows for EAST BROADWAY and WEST B'WAY

Every one of those, right and wrong alike, comes back `match_type:
"fallback"` at `confidence: 0.8`, so the service's own quality fields cannot
separate them. Taking `features[0]` hands back a complete, confident answer
about a different building in a different borough.

Offline. `requests.get` is stubbed.
"""

from __future__ import annotations

import json

import pytest

from app.agents import zoning
from app.agents.tools import gis_result, nyc_gis
from app.agents.tools.gis_result import LookupStatus
from app.agents.workflows import get_workflow


class _Resp:
    def __init__(self, payload, status_code=200):
        self._payload = payload
        self.status_code = status_code
        self.text = json.dumps(payload)

    def json(self):
        return self._payload


def _stub(monkeypatch, by_url, capture=None):
    """`by_url` maps a URL substring to its payload."""

    def fake_get(url, params=None, timeout=None, headers=None):
        if capture is not None:
            capture.append({"url": url, "params": params})
        for fragment, payload in by_url.items():
            if fragment in url:
                return _Resp(payload)
        return _Resp({"features": []})

    monkeypatch.setattr(gis_result.requests, "get", fake_get)


def _feature(housenumber, street, bbl, borough="Brooklyn", lon=-74.03, lat=40.63):
    return {
        "geometry": {"coordinates": [lon, lat]},
        "properties": {
            "housenumber": housenumber,
            "street": street,
            "borough": borough,
            "label": f"{housenumber} {street}, {borough}, NY, USA",
            "postalcode": "11209",
            "match_type": "fallback",
            "confidence": 0.8,
            "addendum": {"pad": {"bbl": bbl, "bin": "3000001"}},
        },
    }


PLUTO_ROW = [{
    "bbl": "3059250050.00000000",
    "address": "1 BAY RIDGE PARKWAY",
    "borough": "BK",
    "zonedist1": "R4A",
    "spdist1": "BR",
    "lotarea": "2474",
    "bldgarea": "2400",
    "yearbuilt": "1970",
    "unitsres": "2",
    "numfloors": "2.0000000",
    "bldgclass": "S2",
}]


# ── normalisation runs the OTHER way from Austin's ───────────────────────────


@pytest.mark.parametrize(
    "written,expected",
    [
        ("5th Ave", "5 AVENUE"),
        ("E 52nd St", "EAST 52 STREET"),
        ("Bay Ridge Pkwy", "BAY RIDGE PARKWAY"),
        ("Ditmars Blvd", "DITMARS BOULEVARD"),
    ],
)
def test_nyc_expands_where_austin_abbreviates(written, expected):
    """
    GeoSearch stores "350 5 AVENUE"; Austin's layer stores "1306 E 52ND ST".

    Reusing Austin's normalisation here would turn 5 AVENUE into 5 AVE and
    match nothing — the two cities need opposite transforms, which is the
    whole reason each city has its own module.
    """
    assert nyc_gis.normalise_street(written) == expected


def test_the_borough_is_only_taken_when_it_was_written():
    """
    Assuming Manhattan is how "350 5 Avenue" becomes the wrong building.

    It exists in Manhattan AND Brooklyn, so an unstated borough is a real
    ambiguity rather than a default.
    """
    assert nyc_gis.parse_address("350 5th Ave")["borough"] == ""
    assert nyc_gis.parse_address("350 5th Ave, Manhattan")["borough"] == "Manhattan"
    assert nyc_gis.parse_address("45-02 Ditmars Blvd, Queens, NY 11105")["borough"] == (
        "Queens"
    )


def test_a_hyphenated_queens_house_number_survives():
    """Queens addresses are "45-02", and a naive split would lose the 02."""
    assert nyc_gis.parse_address("45-02 Ditmars Blvd, Queens")["housenumber"] == "45-02"


# ── the fuzzy-search guard ───────────────────────────────────────────────────


def test_a_row_for_a_different_street_is_rejected(monkeypatch):
    """"120 Broadway" returns EAST BROADWAY and WEST B'WAY rows too."""
    _stub(monkeypatch, {"geosearch": {"features": [
        _feature("120", "EAST BROADWAY", "1002830050", borough="Manhattan"),
        _feature("120", "WEST B'WAY", "1001440001", borough="Manhattan"),
    ]}})
    assert nyc_gis.lookup_address("120 Broadway, Manhattan").status is (
        LookupStatus.NOT_FOUND
    )


def test_a_row_for_a_different_house_number_is_rejected(monkeypatch):
    """"1 Bay Ridge Parkway" returns 1071, 1063 and 1017 as well."""
    _stub(monkeypatch, {"geosearch": {"features": [
        _feature("1071", "BAY RIDGE PARKWAY", "3059350049"),
        _feature("1063", "BAY RIDGE PARKWAY", "3059350053"),
    ]}})
    assert nyc_gis.lookup_address("1 Bay Ridge Parkway, Brooklyn").status is (
        LookupStatus.NOT_FOUND
    )


def test_the_same_address_in_two_boroughs_is_ambiguous(monkeypatch):
    """
    The one that matters most.

    350 5 AVENUE is a real address in Manhattan and a real address in
    Brooklyn. With no borough stated, answering with either is a coin flip
    presented as a fact.
    """
    _stub(monkeypatch, {"geosearch": {"features": [
        _feature("350", "5 AVENUE", "1008350041", borough="Manhattan"),
        _feature("350", "5 AVENUE", "3009810111", borough="Brooklyn"),
    ]}})
    result = nyc_gis.lookup_address("350 5th Ave")
    assert result.status is LookupStatus.AMBIGUOUS
    assert len(result.data["candidates"]) == 2


def test_stating_the_borough_resolves_it(monkeypatch):
    _stub(monkeypatch, {"geosearch": {"features": [
        _feature("350", "5 AVENUE", "1008350041", borough="Manhattan"),
        _feature("350", "5 AVENUE", "3009810111", borough="Brooklyn"),
    ]}})
    result = nyc_gis.lookup_address("350 5th Ave, Manhattan")
    assert result.status is LookupStatus.OK
    assert result.data["bbl"] == "1008350041"


def test_alias_rows_for_one_lot_are_a_single_answer(monkeypatch):
    """"120 BROADWAY" and "120 B'WAY" are one building with two names."""
    _stub(monkeypatch, {"geosearch": {"features": [
        _feature("120", "BROADWAY", "1000477501", borough="Manhattan"),
        _feature("120", "BROADWAY", "1000477501", borough="Manhattan"),
    ]}})
    assert nyc_gis.lookup_address("120 Broadway, Manhattan").status is LookupStatus.OK


# ── PLUTO ────────────────────────────────────────────────────────────────────


def test_pluto_numbers_come_back_as_numbers(monkeypatch):
    """PLUTO types everything as a string, BBL as "3059250050.00000000"."""
    _stub(monkeypatch, {"cityofnewyork": PLUTO_ROW})
    data = nyc_gis.lookup_lot("3059250050").data
    assert data["bbl"] == "3059250050"
    assert data["lot_area_sqft"] == 2474.0
    assert data["year_built"] == 1970
    assert data["residential_units"] == 2


def test_a_socrata_error_object_is_unavailable(monkeypatch):
    """
    A rejected Socrata query is a JSON OBJECT; a good one is a LIST.

    Checking the shape is what stops a malformed filter reading as "no such
    lot" — the same class of mistake as ArcGIS's HTTP 200 error body.
    """
    _stub(monkeypatch, {"cityofnewyork": {"error": True, "message": "bad query"}})
    result = nyc_gis.lookup_lot("3059250050")
    assert result.status is LookupStatus.UNAVAILABLE
    assert "bad query" in result.detail


def test_a_split_zoned_lot_reports_every_district(monkeypatch):
    """
    About 19,600 of New York's 858,000 lots carry a second district.

    On one of them, which district governs depends on where on the lot the
    work sits — so reporting only zonedist1 answers a question nobody asked.
    """
    row = dict(PLUTO_ROW[0], zonedist1="C5-3", zonedist2="C6-4.5")
    _stub(monkeypatch, {"cityofnewyork": [row]})
    data = nyc_gis.lookup_lot("1008350041").data
    assert data["zoning_districts"] == ["C5-3", "C6-4.5"]
    assert data["split_zoned"] is True


@pytest.mark.parametrize(
    "code,expected",
    [
        ("R4A", "residential"),
        ("R6", "residential"),
        ("C5-3", "commercial"),
        ("M1-1", "manufacturing"),
        ("", "unknown"),
        ("PARK", "unknown"),
    ],
)
def test_zone_classification(code, expected):
    assert nyc_gis.classify_zone(code) == expected


def test_commercial_is_not_folded_into_non_residential():
    """
    Austin's classifier says non_residential; New York's must not.

    Most C districts carry an equivalent residential district and housing is
    allowed by right, so calling a C1-9 "not residential" would be wrong.
    """
    assert nyc_gis.classify_zone("C1-9") != nyc_gis.classify_zone("M1-1")


# ── the duplicate-enum bug ───────────────────────────────────────────────────


def test_every_city_shares_one_lookup_status():
    """
    Two enums with the same name compare False and say nothing about it.

    `zoning_tools` defined its own `LookupStatus` and `zoning.py` imported
    THAT one, so `nyc_gis`'s AMBIGUOUS never matched — an address on two tax
    lots in two boroughs was reported as "not found". Austin had the same
    latent bug and only escaped notice because no ambiguous address was tried.
    """
    from app.agents.tools import austin_gis, zoning_tools

    assert zoning_tools.LookupStatus is gis_result.LookupStatus
    assert austin_gis.LookupStatus is gis_result.LookupStatus
    assert nyc_gis.LookupStatus is gis_result.LookupStatus


# ── what the agent reports ───────────────────────────────────────────────────


def _run(monkeypatch, by_url, permit_type="addition", address="1 Bay Ridge Parkway, Brooklyn"):
    _stub(monkeypatch, by_url)
    return zoning.run(
        {
            "jurisdiction": "nyc",
            "classified_permit_type": permit_type,
            "address": address,
        }
    )


def _titles(result):
    return [f["title"] if isinstance(f, dict) else f.title for f in result["findings"]]


def _field(finding, key):
    return finding[key] if isinstance(finding, dict) else getattr(finding, key)


def test_a_good_lookup_reports_the_lot(monkeypatch):
    result = _run(monkeypatch, {
        "geosearch": {"features": [_feature("1", "BAY RIDGE PARKWAY", "3059250050")]},
        "cityofnewyork": PLUTO_ROW,
    })
    assert result["zoning_district"] == "R4A"
    context = next(
        f for f in result["findings"] if _field(f, "title") == "Zoning context"
    )
    description = _field(context, "description")
    assert "BBL 3059250050" in description
    assert "2,474 sqft" in description
    assert "1970" in description


def test_an_ambiguous_address_is_reported_as_ambiguous_not_missing(monkeypatch):
    """The bug the shared enum fixed, held at the agent boundary."""
    result = _run(monkeypatch, {"geosearch": {"features": [
        _feature("350", "5 AVENUE", "1008350041", borough="Manhattan"),
        _feature("350", "5 AVENUE", "3009810111", borough="Brooklyn"),
    ]}}, address="350 5th Ave")
    assert "Zoning lookup: address exists on several tax lots" in _titles(result)
    assert not any("not found" in t for t in _titles(result))


def test_an_outage_is_not_a_finding_about_the_property(monkeypatch):
    def fake_get(url, params=None, timeout=None, headers=None):
        return _Resp({"features": []}, status_code=503)

    monkeypatch.setattr(gis_result.requests, "get", fake_get)
    result = zoning.run({
        "jurisdiction": "nyc",
        "classified_permit_type": "addition",
        "address": "1 Bay Ridge Parkway, Brooklyn",
    })
    assert "Zoning lookup unavailable" in _titles(result)
    assert result["errors"]
    unavailable = next(
        f for f in result["findings"]
        if _field(f, "title") == "Zoning lookup unavailable"
    )
    assert "not a finding about the property" in _field(unavailable, "description")


# ── the two gates ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "permit_type,should_run",
    [
        ("addition", True), ("adu", True), ("garage_conversion", True),
        ("decks", True), ("kitchen_remodel", False), ("bathroom_remodel", False),
        ("electrical_panel_upgrade", False), ("solar_storage", False),
    ],
)
def test_zoning_runs_only_where_the_footprint_changes(permit_type, should_run):
    spec = get_workflow("nyc", permit_type)
    assert ("zoning" in (spec.skip_pipeline_nodes or ())) is not should_run


def test_enabling_one_city_does_not_touch_another():
    """
    Enabling NYC's four types edited the shared WorkflowSpec list, and San
    Francisco's specs sit immediately after New York's in it — four SF skips
    were removed as collateral and had to be put back.

    San Francisco has since gone live on purpose, so the assertion is no
    longer "SF skips"; it is that each city's zoning scope is what its own
    module intends. NYC skips four types, San Francisco skips none, and
    neither number is an accident of list order.
    """
    from app.agents.workflows import supported_permit_types

    nyc_skipped = {
        t for t in supported_permit_types("nyc")
        if "zoning" in (get_workflow("nyc", t).skip_pipeline_nodes or ())
    }
    assert nyc_skipped == {
        "bathroom_remodel", "kitchen_remodel",
        "electrical_panel_upgrade", "solar_storage",
    }

    sf_skipped = {
        t for t in supported_permit_types("san_francisco")
        if "zoning" in (get_workflow("san_francisco", t).skip_pipeline_nodes or ())
    }
    assert sf_skipped == set(), "San Francisco has no interior-only types to skip"
