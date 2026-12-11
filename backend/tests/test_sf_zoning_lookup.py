"""
San Francisco's parcel lookup — the fourth city, and the simplest.

DataSF's parcel table (`acdm-wktn`) carries the block-lot, the zoning code,
the district's name, the centroid and the address RANGE on one row, so there
is no address service to chain through and no point-in-polygon query.

Matching is by RANGE containment, which is a third strategy again: San José
matches an address string exactly, Austin matches a normalised full string,
New York validates a fuzzy search's output.

Three things this city taught, all of them about not transferring assumptions:

**DataSF keeps the ordinal suffix.** `street_name` is "19TH". New York's
GeoSearch drops it — "5 AVENUE" — and the first draft reused that rule,
turning "19th Street" into street_name "19" and matching nothing.

**A 403 with an HTML body says nothing about why.** The first diagnosis was
rate limiting, the second was that Socrata's WAF rejects the `::number` cast.
Both were confident and both were wrong: `$select` is what it rejects, and the
cast beside it works. Isolating one variable at a time settled it.

**A condo address is not ambiguous about zoning.** 301 Mission Street —
Millennium Tower — resolves to fifty block-lots, and all fifty are C-3-O(SD).
Refusing to answer would withhold the thing that was asked; the district is
reported and only the lot-level identity is flagged as undetermined.

Offline. `requests.get` is stubbed.
"""

from __future__ import annotations

import json

import pytest

from app.agents import zoning
from app.agents.tools import gis_result, sf_gis
from app.agents.tools.gis_result import LookupStatus
from app.agents.workflows import get_workflow, supported_permit_types


class _Resp:
    def __init__(self, payload, status_code=200, content_type="application/json"):
        self._payload = payload
        self.status_code = status_code
        self.headers = {"content-type": content_type}
        self.text = json.dumps(payload) if payload is not None else "<html>nope</html>"

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


def _stub(monkeypatch, payload, status_code=200, content_type="application/json",
          capture=None):
    def fake_get(url, params=None, timeout=None, headers=None):
        if capture is not None:
            capture.append({"url": url, "params": params, "headers": headers})
        return _Resp(payload, status_code, content_type)

    monkeypatch.setattr(gis_result.requests, "get", fake_get)


def _row(blklot="3584032", zone="RH-2", low="3976", high="3976",
         name="19TH", stype="ST", nbhd="Castro/Upper Market"):
    return {
        "blklot": blklot, "mapblklot": blklot,
        "block_num": blklot[:4], "lot_num": blklot[4:],
        "zoning_code": zone, "zoning_district": "RESIDENTIAL- HOUSE, TWO FAMILY",
        "from_address_num": low, "to_address_num": high,
        "street_name": name, "street_type": stype, "odd_even": "E",
        "centroid_latitude": "37.7597", "centroid_longitude": "-122.4320",
        "analysis_neighborhood": nbhd, "supervisor_district": "8",
    }


# ── parsing, which is this city's own ────────────────────────────────────────


@pytest.mark.parametrize(
    "written,expected",
    [
        ("3976 19th Street, San Francisco", {"number": "3976", "name": "19TH", "type": "ST"}),
        ("2 Dolores St", {"number": "2", "name": "DOLORES", "type": "ST"}),
        ("1 Dr Carlton B Goodlett Pl", {"number": "1", "name": "DR CARLTON B GOODLETT", "type": "PL"}),
        ("450 Sutter", {"number": "450", "name": "SUTTER", "type": ""}),
    ],
)
def test_the_address_splits_into_number_name_and_type(written, expected):
    assert sf_gis.parse_address(written) == expected


def test_the_ordinal_suffix_is_kept():
    """
    DataSF stores "19TH". New York's GeoSearch stores "5 AVENUE".

    The first draft of this module reused New York's rule and stripped the
    suffix, producing street_name "19" and matching nothing. Three cities,
    three answers to the same question.
    """
    assert sf_gis.parse_address("3976 19th Street")["name"] == "19TH"
    assert sf_gis.parse_address("3866 21st St")["name"] == "21ST"


def test_the_street_type_is_split_off_not_left_on_the_name():
    """DataSF stores them in separate columns; "19TH ST" as a name matches nothing."""
    parsed = sf_gis.parse_address("3976 19th Street")
    assert parsed["name"] == "19TH"
    assert parsed["type"] == "ST"


# ── the query ────────────────────────────────────────────────────────────────


def test_no_select_is_sent(monkeypatch):
    """
    Socrata's gateway rejects `$select` on this dataset with an HTML 403.

    Measured in every form — one field, two fields, with and without spaces —
    while the `::number` cast alongside it works. So the full row comes back
    instead, which costs bandwidth and no correctness.
    """
    captured: list[dict] = []
    _stub(monkeypatch, [_row()], capture=captured)
    sf_gis.lookup_parcel("3976 19th Street")
    assert "$select" not in captured[0]["params"]


def test_the_range_containment_runs_server_side(monkeypatch):
    captured: list[dict] = []
    _stub(monkeypatch, [_row()], capture=captured)
    sf_gis.lookup_parcel("3976 19th Street")
    where = captured[0]["params"]["$where"]
    assert "from_address_num::number<=3976" in where
    assert "to_address_num::number>=3976" in where
    assert "active=true" in where


def test_the_street_type_is_filtered(monkeypatch):
    """
    Dolores Street and Dolores Terrace both have a number 2.

    Without the type in the where-clause, "2 Dolores St" returns the Terrace
    parcel — a confident answer about a different street.
    """
    captured: list[dict] = []
    _stub(monkeypatch, [_row()], capture=captured)
    sf_gis.lookup_parcel("2 Dolores St")
    assert "street_type='ST'" in captured[0]["params"]["$where"]


# ── failure modes ────────────────────────────────────────────────────────────


def test_an_html_403_is_unavailable_and_does_not_guess_why(monkeypatch):
    """
    Both obvious diagnoses were wrong, so the message names neither as fact.

    A 403 with an HTML body is the gateway refusing before the dataset sees
    the request, and the body carries no reason.
    """
    _stub(monkeypatch, None, status_code=403, content_type="text/html")
    result = sf_gis.lookup_parcel("3976 19th Street")
    assert result.status is LookupStatus.UNAVAILABLE
    assert "gateway" in result.detail
    assert "SOCRATA_APP_TOKEN" in result.detail
    assert "does not distinguish" in result.detail


def test_a_socrata_error_object_is_unavailable(monkeypatch):
    _stub(monkeypatch, {"error": True, "message": "type mismatch"})
    result = sf_gis.lookup_parcel("3976 19th Street")
    assert result.status is LookupStatus.UNAVAILABLE
    assert "type mismatch" in result.detail


def test_no_covering_parcel_is_not_found(monkeypatch):
    _stub(monkeypatch, [])
    result = sf_gis.lookup_parcel("99999 Nowhere Blvd")
    assert result.status is LookupStatus.NOT_FOUND
    assert "99999" in result.detail


# ── condo buildings ──────────────────────────────────────────────────────────


def test_a_condo_address_still_answers_the_zoning(monkeypatch):
    """
    301 Mission Street is fifty block-lots, all C-3-O(SD).

    The question asked is which district governs. Refusing because the lot is
    undetermined would withhold an answer the data supports.
    """
    rows = [
        _row(blklot=f"37192{i:02d}", zone="C-3-O(SD)", low="301", high="301",
             name="MISSION")
        for i in range(50)
    ]
    _stub(monkeypatch, rows)
    result = sf_gis.lookup_parcel("301 Mission St")
    assert result.status is LookupStatus.OK
    assert result.data["zone_code"] == "C-3-O(SD)"
    assert result.data["shared_address"] is True
    assert result.data["block_lot_count"] == 50


def test_a_single_parcel_is_not_flagged_as_shared(monkeypatch):
    _stub(monkeypatch, [_row()])
    data = sf_gis.lookup_parcel("3976 19th Street").data
    assert data["shared_address"] is False
    assert data["block_lot_count"] == 1


def test_lots_that_disagree_on_zoning_are_ambiguous(monkeypatch):
    """
    This is the case where no answer exists without the unit.

    Two block-lots at one number in two different districts: which one governs
    depends on which unit the work is in.
    """
    _stub(monkeypatch, [
        _row(blklot="3603118", zone="RH-2", low="3866", high="3866", name="21ST"),
        _row(blklot="3603119", zone="RTO-1", low="3866", high="3866", name="21ST"),
    ])
    result = sf_gis.lookup_parcel("3866 21st St")
    assert result.status is LookupStatus.AMBIGUOUS
    assert set(result.data["zoning_districts"]) == {"RH-2", "RTO-1"}


# ── classification ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("code", ["RH-2", "RH-1(D)", "RM-1", "RTO-1"])
def test_residential_districts(code):
    assert sf_gis.classify_zone(code) == "residential"


@pytest.mark.parametrize("code", ["PDR-1-G", "M-1", "SALI"])
def test_industrial_districts(code):
    assert sf_gis.classify_zone(code) == "industrial"


@pytest.mark.parametrize("code", ["NCT-3", "C-3-O(SD)", "MUG"])
def test_mixed_use_is_its_own_answer(code):
    """
    San Francisco's NCT and NC districts are housing above commercial by
    design, so folding them into "not residential" — as Austin's classifier
    does for its own question — would be wrong here.
    """
    assert sf_gis.classify_zone(code) == "mixed_use"


def test_an_unrecognised_code_is_unknown():
    assert sf_gis.classify_zone("P") == "unknown"
    assert sf_gis.classify_zone("") == "unknown"


# ── the agent ────────────────────────────────────────────────────────────────


def _titles(result):
    return [f["title"] if isinstance(f, dict) else f.title for f in result["findings"]]


def _field(finding, key):
    return finding[key] if isinstance(finding, dict) else getattr(finding, key)


def _run(monkeypatch, payload, status_code=200, content_type="application/json"):
    _stub(monkeypatch, payload, status_code, content_type)
    return zoning.run({
        "jurisdiction": "san_francisco",
        "classified_permit_type": "addition",
        "address": "3976 19th Street, San Francisco",
    })


def test_a_good_lookup_reports_the_block_lot(monkeypatch):
    result = _run(monkeypatch, [_row()])
    assert result["zoning_district"] == "RH-2"
    context = next(f for f in result["findings"] if _field(f, "title") == "Zoning context")
    assert "3584032" in _field(context, "description")
    assert "not published" in _field(context, "description")


def test_an_outage_is_not_a_finding_about_the_property(monkeypatch):
    result = _run(monkeypatch, None, status_code=403, content_type="text/html")
    assert "Zoning lookup unavailable" in _titles(result)
    assert result["errors"]
    unavailable = next(
        f for f in result["findings"] if _field(f, "title") == "Zoning lookup unavailable"
    )
    assert "not a finding about the property" in _field(unavailable, "description")


def test_a_condo_gets_both_the_zoning_and_the_caveat(monkeypatch):
    rows = [_row(blklot=f"37192{i:02d}", zone="C-3-O(SD)", low="3976", high="3976")
            for i in range(50)]
    result = _run(monkeypatch, rows)
    assert result["zoning_district"] == "C-3-O(SD)"
    assert "Address covers several block-lots" in _titles(result)


# ── every city is on now ─────────────────────────────────────────────────────


def test_all_four_cities_have_a_zoning_integration():
    """
    San Francisco was the last one. This is the test that stops being a
    parametrised "cities with no integration" list, because the list is empty.
    """
    from app.agents.jurisdictions import all_slugs, supports_zoning_lookup

    missing = [slug for slug in all_slugs() if not supports_zoning_lookup(slug)]
    assert missing == [], f"still without a lookup: {missing}"


@pytest.mark.parametrize("permit_type", sorted(supported_permit_types("san_francisco")))
def test_zoning_runs_on_every_sf_type(permit_type):
    """
    All five of San Francisco's scanner types change what sits on the lot.

    It has no interior remodel, panel upgrade or solar type, which is why
    there is nothing here to skip — unlike the other three cities.
    """
    spec = get_workflow("san_francisco", permit_type)
    assert "zoning" not in (spec.skip_pipeline_nodes or ()), permit_type
