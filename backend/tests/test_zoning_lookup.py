"""
The zoning lookup was dead, and reported that as a finding about the property.

Both San José endpoints pointed at services that no longer exist. ArcGIS
answers an unknown service with **HTTP 200 and an error body**, so
`raise_for_status()` passed, `features` was absent, and `except Exception:
return None` turned it into the same value as "no parcel at this point".

What a San José applicant saw, on every ADU, addition, deck, garage-conversion
and JADU scan:

    [low/present] Zoning context  (confidence 0.9)
    Property resolved to <address>. Zone: unknown. Lot area: unknown.
    APN: unknown.
    evidence: Census geocoder matched address; San José ArcGIS REST queried

Every word of that is true and the whole of it is wrong. The query did happen.
It returned nothing, because the service was gone, and the finding reported
the query rather than the result — at `status="present"` and 0.9 confidence.

Two failure modes had to become distinguishable for this to be fixable at all:
a service we cannot reach is OUR problem, and a parcel that genuinely is not
in the city's data is a fact about the property. They now return different
`LookupStatus` values and produce different findings.

Everything here is offline. `requests.get` is stubbed, because a test that
needs the network tells you about the network.
"""

from __future__ import annotations

import json

import pytest
import requests

from app.agents import zoning
from app.agents.tools import zoning_tools
from app.agents.tools.zoning_tools import (
    LookupStatus,
    lookup_address,
    lookup_parcel,
    lookup_zoning,
)


class _Resp:
    def __init__(self, payload, status_code=200, text=None):
        self._payload = payload
        self.status_code = status_code
        if text is not None:
            self.text = text
        elif payload is _UNPARSEABLE:
            self.text = "<html>gateway error</html>"
        else:
            self.text = json.dumps(payload)

    def json(self):
        if self._payload is _UNPARSEABLE:
            raise ValueError("not json")
        return self._payload


_UNPARSEABLE = object()


def _stub(monkeypatch, payload, status_code=200, exc=None, capture=None):
    def fake_get(url, params=None, timeout=None, headers=None):
        if capture is not None:
            capture.append({"url": url, "params": params})
        if exc is not None:
            raise exc
        return _Resp(payload, status_code)

    monkeypatch.setattr(zoning_tools.requests, "get", fake_get)
    from app.agents.tools import gis_result

    monkeypatch.setattr(gis_result.requests, "get", fake_get)


# ── the bug: HTTP 200 with an error body ─────────────────────────────────────


ARCGIS_DEAD_SERVICE = {
    "error": {"code": 400, "message": "Invalid URL", "details": ["Invalid URL"]}
}


def test_an_arcgis_error_body_is_unavailable_not_empty(monkeypatch):
    """
    The exact shape that shipped: 200 OK, and an error where features go.

    `raise_for_status()` cannot see this. Only reading the body can.
    """
    _stub(monkeypatch, ARCGIS_DEAD_SERVICE)
    result = lookup_address("200 E Santa Clara St")
    assert result.status is LookupStatus.UNAVAILABLE
    assert "Invalid URL" in result.detail


def test_an_empty_feature_list_is_not_found(monkeypatch):
    """The service answered. There is genuinely nothing there."""
    _stub(monkeypatch, {"features": []})
    assert lookup_address("999999 Nowhere Blvd").status is LookupStatus.NOT_FOUND


def test_a_network_failure_is_unavailable(monkeypatch):
    _stub(monkeypatch, None, exc=requests.ConnectionError("boom"))
    result = lookup_address("200 E Santa Clara St")
    assert result.status is LookupStatus.UNAVAILABLE
    assert "could not reach" in result.detail


def test_a_non_200_is_unavailable(monkeypatch):
    _stub(monkeypatch, {"features": []}, status_code=503)
    result = lookup_address("200 E Santa Clara St")
    assert result.status is LookupStatus.UNAVAILABLE
    assert "503" in result.detail


def test_a_non_json_body_is_unavailable(monkeypatch):
    _stub(monkeypatch, _UNPARSEABLE)
    assert lookup_address("x").status is LookupStatus.UNAVAILABLE


def test_unavailable_and_not_found_are_different_values(monkeypatch):
    """
    Stated on its own, because collapsing them is the whole defect.

    They were both None for as long as the endpoints were dead.
    """
    _stub(monkeypatch, ARCGIS_DEAD_SERVICE)
    dead = lookup_address("200 E Santa Clara St").status
    _stub(monkeypatch, {"features": []})
    empty = lookup_address("200 E Santa Clara St").status
    assert dead is not empty


# ── the spatial reference bug ────────────────────────────────────────────────


def test_a_zoning_query_declares_state_plane(monkeypatch):
    """
    The layers are EPSG:2227 and the service does NOT reproject.

    A lon/lat point lands outside the layer extent and matches nothing, with
    no error — which is the second way this integration returned None while
    looking healthy. Verified against the live service: the same point
    declared as 2227 returns features and as 4326 returns zero.
    """
    captured: list[dict] = []
    _stub(monkeypatch, {"features": []}, capture=captured)
    lookup_zoning((6158760.42, 1948389.79))

    geometry = json.loads(captured[0]["params"]["geometry"])
    assert geometry["spatialReference"]["wkid"] == 2227
    # A latitude would be ~37 and a longitude ~-121. Neither belongs here.
    assert abs(geometry["x"]) > 1000, "looks like a longitude, not State Plane"
    assert abs(geometry["y"]) > 1000, "looks like a latitude, not State Plane"


def test_the_chain_never_geocodes(monkeypatch):
    """
    No step may reach the Census geocoder.

    Staying inside the city's own coordinate system is what removes the
    reprojection problem rather than solving it; a geocode reintroduces it.
    """
    calls: list[str] = []
    _stub(monkeypatch, {"features": []}, capture=None)
    monkeypatch.setattr(
        zoning_tools,
        "geocode_address",
        lambda address: calls.append(address),
    )
    zoning_tools.lookup_parcel_for_address("200 E Santa Clara St")
    assert calls == []


# ── multi-unit addresses ─────────────────────────────────────────────────────


def test_a_multi_unit_address_is_ambiguous_not_the_first_row(monkeypatch):
    """
    "1898 Meridian Ave" is stored per unit, each with its own APN.

    Taking the first would report a lot area and a zoning district for
    somebody else's unit — a complete answer about the wrong property, which
    is worse than no answer.
    """
    rows = {
        "features": [
            {"attributes": {"FullAddress": f"1898 Meridian Ave {i}", "APN": 42961000 + i}}
            for i in range(1, 5)
        ]
    }

    calls = {"n": 0}

    def fake_get(url, params=None, timeout=None, headers=None):
        calls["n"] += 1
        # First call is the exact match and finds nothing; second is the LIKE.
        return _Resp({"features": []} if calls["n"] == 1 else rows)

    monkeypatch.setattr(zoning_tools.requests, "get", fake_get)

    result = lookup_address("1898 Meridian Ave")
    assert result.status is LookupStatus.AMBIGUOUS
    assert len(result.data["candidates"]) == 4


def test_one_apn_across_several_rows_is_not_ambiguous(monkeypatch):
    """Several rows for one parcel is a single answer, not a conflict."""
    rows = {
        "features": [
            {"attributes": {"FullAddress": "12 Oak St", "APN": 111}},
            {"attributes": {"FullAddress": "12 Oak St Rear", "APN": 111}},
        ]
    }
    calls = {"n": 0}

    def fake_get(url, params=None, timeout=None, headers=None):
        calls["n"] += 1
        return _Resp({"features": []} if calls["n"] == 1 else rows)

    monkeypatch.setattr(zoning_tools.requests, "get", fake_get)
    assert lookup_address("12 Oak St").status is LookupStatus.OK


def test_an_int_apn_survives_the_layer_type_mismatch(monkeypatch):
    """
    The Address layer types APN as a number, Parcels types it as text.

    Unhandled this raised AttributeError on `.strip()`. The quieter version of
    the same mismatch is a where-clause of `APN = '46724117.0'`.
    """
    _stub(monkeypatch, {"features": [{"attributes": {"APN": 46724117}}]})
    result = lookup_address("200 E Santa Clara St")
    assert result.data["apn"] == "46724117"


# ── what the agent reports ───────────────────────────────────────────────────


def _run(monkeypatch, payload, exc=None):
    _stub(monkeypatch, payload, exc=exc)
    return zoning.run(
        {
            "jurisdiction": "san_jose",
            "classified_permit_type": "adu",
            "address": "200 E Santa Clara St, San Jose, CA 95113",
        }
    )


def _titles(result):
    out = []
    for finding in result["findings"]:
        out.append(
            finding["title"] if isinstance(finding, dict) else finding.title
        )
    return out


def _field(finding, key):
    return finding[key] if isinstance(finding, dict) else getattr(finding, key)


def test_a_dead_service_never_produces_a_confident_context_finding(monkeypatch):
    """
    The regression that matters.

    Before: "Zone: unknown. Lot area: unknown. APN: unknown." at
    status="present", confidence 0.9, evidenced as a successful query.
    """
    result = _run(monkeypatch, ARCGIS_DEAD_SERVICE)

    assert "Zoning context" not in _titles(result)
    assert "Zoning lookup unavailable" in _titles(result)

    for finding in result["findings"]:
        assert _field(finding, "status") != "present"
        assert "unknown. Lot area: unknown" not in _field(finding, "description")


def test_a_dead_service_says_it_is_not_a_finding_about_the_property(monkeypatch):
    """An outage is ours. It must not read as a defect in the applicant's lot."""
    result = _run(monkeypatch, ARCGIS_DEAD_SERVICE)
    unavailable = next(
        f for f in result["findings"]
        if _field(f, "title") == "Zoning lookup unavailable"
    )
    assert "not a finding about the property" in _field(unavailable, "description")
    assert result["errors"], "an outage must surface as an error, not just prose"


def test_a_dead_service_reports_no_zoning_district(monkeypatch):
    assert _run(monkeypatch, ARCGIS_DEAD_SERVICE)["zoning_district"] is None


def test_an_address_outside_the_city_reads_differently_from_an_outage(monkeypatch):
    """The two sentences an applicant needs told apart."""
    outage = _titles(_run(monkeypatch, ARCGIS_DEAD_SERVICE))
    missing = _titles(_run(monkeypatch, {"features": []}))
    assert outage != missing
    assert any("not found in San José records" in t for t in missing)


def test_the_skip_path_is_untouched(monkeypatch):
    """Solar still opts out; this change must not make it start looking things up."""
    calls: list = []
    _stub(monkeypatch, {"features": []}, capture=calls)
    result = zoning.run(
        {
            "jurisdiction": "san_jose",
            "classified_permit_type": "solar_storage",
            "address": "200 E Santa Clara St",
        }
    )
    assert result["findings"] == []
    assert calls == []


def test_another_citys_address_never_reaches_san_jose(monkeypatch):
    """
    The endpoints in this module are San José's alone.

    This used to assert that a city with NO integration self-skips, and the
    example moved from Austin to Brooklyn to San Francisco as each went live.
    There is no such city left, so the property is stated directly instead:
    the San José path is reached only for San José.
    """
    calls: list = []
    _stub(monkeypatch, {"features": []}, capture=calls)
    for jurisdiction in ("austin", "nyc", "san_francisco"):
        zoning_tools_calls_before = len(calls)
        zoning.run(
            {
                "jurisdiction": jurisdiction,
                "classified_permit_type": "addition",
                "address": "123 Main St",
            }
        )
        # Other cities have their own modules and their own stubs; what must
        # not happen is a query through THIS module's endpoints.
        for call in calls[zoning_tools_calls_before:]:
            assert "sanjoseca.gov" not in call["url"], jurisdiction
