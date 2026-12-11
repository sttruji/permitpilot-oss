from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from .jurisdictions import display_name_for, supports_zoning_lookup
from .state import Finding, PermitReviewState
from .tools import austin_gis, nyc_gis, sf_gis
from .tools.zoning_tools import (
    LookupStatus,
    evaluate_adu_constraints,
    lookup_parcel_for_address,
)
from .workflows import should_skip


def run(state: PermitReviewState) -> dict[str, Any]:
    log: list[str] = []
    errors: list[str] = []
    findings: list[Finding] = []

    # Workflow-level opt-out — e.g. rooftop solar doesn't change zoning
    # compliance, so the lookup adds no signal and risks an irrelevant
    # "could not geocode" finding when the cover sheet omits the address.
    permit_type = state.get("classified_permit_type")
    jurisdiction = state.get("jurisdiction")
    if should_skip("zoning", jurisdiction, permit_type):
        log.append(f"[zoning] skipped — not applicable to {permit_type}")
        return {"findings": [], "agent_log": log}

    # Every tool below talks to San José's parcel/zoning GIS. Running it for a
    # jurisdiction with no integration would geocode a Texas address against a
    # Santa Clara County service and emit a bogus "parcel not found" finding.
    # Austin's zoning envelope (LDC Ch. 25-2, Subchapter F FAR + impervious
    # cover) is handled declaratively by austin_review instead.
    if not supports_zoning_lookup(jurisdiction):
        log.append(
            f"[zoning] skipped — no parcel/GIS integration for "
            f"{display_name_for(jurisdiction)}"
        )
        return {"findings": [], "agent_log": log}

    log.append("[zoning] starting")

    # ── Resolve address ───────────────────────────────────────────────────────
    address: str | None = state.get("address")
    if not address:
        extracted = state.get("extracted_fields") or {}
        addr_field = extracted.get("address", {})
        unique_vals = addr_field.get("unique_values", [None]) if addr_field else [None]
        address = unique_vals[0] if unique_vals else None

    if not address:
        log.append("[zoning] no address available — skipping GIS lookup")
        findings.append(Finding(
            agent="zoning",
            checklist_id=None,
            title="Zoning lookup: no address available",
            description=(
                "No property address could be resolved from the packet or submission. "
                "Zoning and parcel checks were skipped."
            ),
            severity="medium",
            status="missing",
            evidence=None,
            confidence=0.9,
        ))
        return {
            "zoning_district": None,
            "parcel_info": None,
            "findings": findings,
            "agent_log": log,
            "errors": errors,
        }

    log.append(f"[zoning] looking up address: {address!r}")

    # ── Per-city dispatch ─────────────────────────────────────────────────────
    #
    # Each city's GIS is its own integration: its own service, its own spatial
    # reference, its own schema. San José's MapServer does not reproject and
    # has to be queried in EPSG:2227 throughout; Austin's hosted feature
    # services do, and are queried in WGS84. Assuming either behaviour in the
    # other city produces zero features and no error.
    if jurisdiction == "austin":
        return _run_austin(state, address, log, errors, findings)
    if jurisdiction == "nyc":
        return _run_nyc(state, address, log, errors, findings)
    if jurisdiction == "san_francisco":
        return _run_sf(state, address, log, errors, findings)

    # ── Address → APN → parcel → zoning ───────────────────────────────────────
    #
    # Three attribute queries against San José's own open-data service, chained
    # so no coordinate transformation is ever needed. The previous version
    # geocoded to WGS84 and queried State Plane layers with degrees, which
    # matches nothing — and pointed at two services that no longer exist, which
    # ArcGIS answers with HTTP 200 and an error body. Both failures produced
    # None, and None read as "nothing here".
    chain = lookup_parcel_for_address(address)
    address_result = chain["address"]
    parcel_result = chain["parcel"]
    zoning_result = chain["zoning"]

    for step in ("address", "parcel", "zoning"):
        outcome = chain[step]
        log.append(
            f"[zoning] {step}: {outcome.status.value}"
            + (f" — {outcome.detail}" if outcome.detail else "")
        )

    unavailable = [
        step for step in ("address", "parcel", "zoning") if chain[step].unavailable
    ]
    if unavailable:
        errors.append(
            "San José GIS unavailable at: " + ", ".join(unavailable)
        )

    zoning_data = zoning_result.data if zoning_result.ok else None
    parcel_data = parcel_result.data if parcel_result.ok else None
    matched_address = (
        address_result.data.get("matched_address")
        if address_result.ok
        else address
    )
    lat = address_result.data.get("lat") if address_result.ok else None
    lon = address_result.data.get("lon") if address_result.ok else None

    # The service could not be reached. That is OUR problem, not a fact about
    # the applicant's property, and it must not be reported as one.
    if unavailable:
        findings.append(Finding(
            agent="zoning",
            checklist_id=None,
            title="Zoning lookup unavailable",
            description=(
                "San José's parcel and zoning service could not be reached, so "
                "the zone, lot area and APN for this property are unknown. This "
                "is a failure of the lookup, not a finding about the property — "
                "nothing here says the parcel is non-compliant. "
                + "; ".join(
                    chain[step].detail for step in unavailable if chain[step].detail
                )
            ),
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.9,
        ))
        return {
            "zoning_district": None,
            "parcel_info": None,
            "findings": findings,
            "agent_log": log,
            "errors": errors,
        }

    # A multi-unit address with no unit number. Picking one of the APNs would
    # attach a lot area and a zoning district belonging to a different unit.
    if address_result.status is LookupStatus.AMBIGUOUS:
        findings.append(Finding(
            agent="zoning",
            checklist_id=None,
            title="Zoning lookup: address matches several parcels",
            description=(
                f"{address_result.detail} Add the unit number so the parcel can "
                "be identified."
            ),
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.9,
        ))
        return {
            "zoning_district": None,
            "parcel_info": None,
            "findings": findings,
            "agent_log": log,
            "errors": errors,
        }

    if not address_result.ok:
        findings.append(Finding(
            agent="zoning",
            checklist_id=None,
            title="Zoning lookup: address not found in San José records",
            description=(
                f"'{address}' did not match an address in San José's address "
                "layer. Confirm the property is inside city limits and that the "
                "street address is written as the city records it."
            ),
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.8,
        ))
        return {
            "zoning_district": None,
            "parcel_info": None,
            "findings": findings,
            "agent_log": log,
            "errors": errors,
        }


    # ── Evaluate ADU constraints ──────────────────────────────────────────────
    zone_code: str | None = None
    if zoning_data:
        zone_code = zoning_data.get("zone_code") or None

    adu_subtype: str | None = state.get("adu_subtype")
    constraint_result = evaluate_adu_constraints(zone_code or "", adu_subtype)
    permitted = constraint_result["permitted"]
    constraints = constraint_result["constraints"]
    notes = constraint_result["notes"]

    # ── Build findings ────────────────────────────────────────────────────────

    # Context summary. Only the parts that were actually retrieved are stated.
    #
    # This used to print "Zone: unknown. Lot area: unknown. APN: unknown." with
    # status="present" and confidence=0.9, evidenced as "San José ArcGIS REST
    # queried" — which was true and useless: the query happened and returned
    # nothing, and the finding reported the query rather than the result. For
    # the whole period the endpoints were dead, every San José scan carried
    # that line as a confident piece of context.
    known: list[str] = []
    if zone_code:
        known.append(f"Zone: {zone_code}")
    if parcel_data and parcel_data.get("lot_area_sqft") is not None:
        known.append(f"Lot area: {int(parcel_data['lot_area_sqft']):,} sqft")
    if parcel_data and parcel_data.get("apn"):
        known.append(f"APN: {parcel_data['apn']}")

    if known:
        findings.append(Finding(
            agent="zoning",
            checklist_id=None,
            title="Zoning context",
            description=(
                f"Property resolved to {matched_address}. " + ". ".join(known) + "."
            ),
            severity="low",
            status="present",
            evidence=(
                "San José open-data address, parcel and zoning layers; "
                f"APN {parcel_data.get('apn') if parcel_data else 'n/a'}"
            ),
            confidence=0.9,
        ))
    else:
        # The address resolved but nothing downstream did. Say that, rather
        # than printing three unknowns as though they were context.
        findings.append(Finding(
            agent="zoning",
            checklist_id=None,
            title="Zoning context could not be established",
            description=(
                f"'{matched_address}' matched San José's address layer, but no "
                "parcel or zoning record could be resolved from it. Zone, lot "
                "area and APN are unknown — which is a gap in the lookup, not a "
                "statement about the property."
            ),
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.8,
        ))

    if zone_code:
        if permitted is True:
            findings.append(Finding(
                agent="zoning",
                checklist_id=None,
                title=f"Zone {zone_code}: ADU permitted",
                description=(
                    f"Zone {zone_code} is a residential zone where ADUs are permitted by right "
                    "under California state ADU law and San José zoning."
                ),
                severity="low",
                status="present",
                evidence=f"zone_code={zone_code}",
                confidence=0.85,
            ))
        elif permitted == "conditional":
            findings.append(Finding(
                agent="zoning",
                checklist_id=None,
                title=f"Zone {zone_code}: ADU allowance requires verification",
                description=(
                    f"Zone {zone_code} is a Planned Development district. "
                    "ADU allowance depends on the specific PD conditions of record. "
                    "Verify with the San José Planning Division before submitting."
                ),
                severity="medium",
                status="ambiguous",
                evidence=f"zone_code={zone_code}",
                confidence=0.85,
            ))
        elif permitted == "unknown":
            findings.append(Finding(
                agent="zoning",
                checklist_id=None,
                title=f"Zone {zone_code}: ADU eligibility unclear",
                description=(
                    f"Zone code '{zone_code}' is not recognized in the standard San José "
                    "residential zone list. Confirm zoning designation and ADU allowance "
                    "with the Planning Division."
                ),
                severity="medium",
                status="ambiguous",
                evidence=f"zone_code={zone_code}",
                confidence=0.7,
            ))
        elif permitted is False:
            findings.append(Finding(
                agent="zoning",
                checklist_id=None,
                title=f"Zone {zone_code}: ADU not permitted",
                description=(
                    f"Zone {zone_code} is a commercial or industrial zone where ADUs are "
                    "generally not permitted. Review the permit type and property zoning "
                    "before proceeding."
                ),
                severity="critical",
                status="missing",
                evidence=f"zone_code={zone_code}",
                confidence=0.9,
            ))

    for constraint in constraints:
        findings.append(Finding(
            agent="zoning",
            checklist_id=None,
            title="Zoning constraint",
            description=constraint,
            severity="high",
            status="ambiguous",
            evidence=f"zone_code={zone_code}",
            confidence=0.85,
        ))

    # The old "GIS lookup unavailable" finding lived here, at severity="low"
    # and confidence=0.6, and was emitted ALONGSIDE the confident context line
    # rather than instead of it. Unavailability is now handled at the top, on
    # the real signal — `LookupResult.unavailable` — and returns early, so a
    # reachability failure can no longer arrive dressed as a low-priority note
    # beside a finding that claims to know the answer.

    # ── Assemble parcel_info ──────────────────────────────────────────────────
    parcel_info: dict[str, Any] = {
        "geocode_lat": lat,
        "geocode_lon": lon,
        "matched_address": matched_address,
        "source_timestamp": datetime.now(timezone.utc).isoformat(),
    }
    if zoning_data:
        parcel_info.update(zoning_data)
    if parcel_data:
        parcel_info.update(parcel_data)
    parcel_info["adu_permitted"] = permitted
    if notes:
        parcel_info["notes"] = notes

    log.append(
        f"[zoning] complete — {len(findings)} findings, permitted={permitted}"
    )

    return {
        "zoning_district": zone_code,
        "parcel_info": parcel_info,
        "findings": findings,
        "agent_log": log,
        "errors": errors,
    }


def _run_austin(
    state: PermitReviewState,
    address: str,
    log: list[str],
    errors: list[str],
    findings: list[Finding],
) -> dict[str, Any]:
    """
    Austin: address point → zoning district → jurisdiction.

    No parcel step, and therefore no lot area. Austin's city parcel layer is
    3,993 rows of CITY-OWNED property, not the parcel fabric — that belongs to
    three county appraisal districts. `envelope.py` keeps taking lot area from
    the applicant, which is correct; sourcing it from a layer of city-owned
    land would not be.
    """
    chain = austin_gis.lookup_for_address(address)
    for step in ("address", "zoning", "jurisdiction"):
        outcome = chain[step]
        log.append(
            f"[zoning] austin {step}: {outcome.status.value}"
            + (f" — {outcome.detail}" if outcome.detail else "")
        )

    unavailable = [s for s in chain if chain[s].unavailable]
    if unavailable:
        errors.append("Austin GIS unavailable at: " + ", ".join(unavailable))
        findings.append(Finding(
            agent="zoning",
            checklist_id=None,
            title="Zoning lookup unavailable",
            description=(
                "Austin's zoning service could not be reached, so the zoning "
                "district for this property is unknown. This is a failure of "
                "the lookup, not a finding about the property — nothing here "
                "says the parcel is non-compliant. "
                + "; ".join(chain[s].detail for s in unavailable if chain[s].detail)
            ),
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.9,
        ))
        return {"zoning_district": None, "parcel_info": None,
                "findings": findings, "agent_log": log, "errors": errors}

    address_result = chain["address"]
    if address_result.status is LookupStatus.AMBIGUOUS:
        findings.append(Finding(
            agent="zoning",
            checklist_id=None,
            title="Zoning lookup: address matches several locations",
            description=f"{address_result.detail}",
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.9,
        ))
        return {"zoning_district": None, "parcel_info": None,
                "findings": findings, "agent_log": log, "errors": errors}

    if not address_result.ok:
        findings.append(Finding(
            agent="zoning",
            checklist_id=None,
            title="Zoning lookup: address not found in Austin records",
            description=(
                f"'{address}' did not match Austin's address layer. Confirm "
                "the property is inside the city or its ETJ and that the "
                "street address is written as the city records it."
            ),
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.8,
        ))
        return {"zoning_district": None, "parcel_info": None,
                "findings": findings, "agent_log": log, "errors": errors}

    matched = address_result.data["matched_address"]
    zoning = chain["zoning"].data if chain["zoning"].ok else {}
    jurisdiction_data = chain["jurisdiction"].data if chain["jurisdiction"].ok else {}
    zone_code = zoning.get("zone_code") or None
    base_zone = zoning.get("base_zone") or ""

    if zone_code:
        parts = [f"Zone: {zone_code}"]
        if zoning.get("zone_name"):
            parts.append(zoning["zone_name"])
        if jurisdiction_data.get("jurisdiction_label"):
            parts.append(jurisdiction_data["jurisdiction_label"])
        findings.append(Finding(
            agent="zoning",
            checklist_id=None,
            title="Zoning context",
            description=(
                f"Property resolved to {matched}. " + ". ".join(parts) + ". "
                "Lot area is not published by the city and still has to be "
                "supplied."
            ),
            severity="low",
            status="present",
            evidence="City of Austin address, zoning and jurisdiction layers",
            confidence=0.9,
        ))
    else:
        findings.append(Finding(
            agent="zoning",
            checklist_id=None,
            title="Zoning context could not be established",
            description=(
                f"'{matched}' matched Austin's address layer, but no zoning "
                "district could be resolved from it. That is a gap in the "
                "lookup, not a statement about the property."
            ),
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.8,
        ))

    # The ETJ is a real answer, not an error: a ground-mount solar array in the
    # ETJ takes the Auxiliary Power EP route rather than a full Residential
    # Plan Review, and a project there is not subject to the same city review.
    if jurisdiction_data and not jurisdiction_data.get("inside_city_limits"):
        findings.append(Finding(
            agent="zoning",
            checklist_id=None,
            title="Property is outside Austin's full-purpose jurisdiction",
            description=(
                f"This address sits in "
                f"{jurisdiction_data.get('jurisdiction_label') or 'a limited or extraterritorial jurisdiction'}. "
                "Which reviews apply, and which permits the city issues at "
                "all, differ from a full-purpose address."
            ),
            severity="high",
            status="ambiguous",
            evidence=f"JURISDICTION_TYPE={jurisdiction_data.get('jurisdiction_type')}",
            confidence=0.9,
        ))

    if austin_gis.classify_zone(base_zone) == "non_residential":
        findings.append(Finding(
            agent="zoning",
            checklist_id=None,
            title=f"Zone {zone_code}: not a residential district",
            description=(
                f"{zone_code} is a commercial or industrial base district. "
                "Residential work here is not a matter of course — confirm the "
                "use is allowed before drawing anything."
            ),
            severity="critical",
            status="missing",
            evidence=f"base_zone={base_zone}",
            confidence=0.85,
        ))

    log.append(f"[zoning] austin complete — {len(findings)} findings")
    return {
        "zoning_district": zone_code,
        "parcel_info": {
            "matched_address": matched,
            "lat": address_result.data.get("lat"),
            "lon": address_result.data.get("lon"),
            **zoning,
            **jurisdiction_data,
            "source_timestamp": datetime.now(timezone.utc).isoformat(),
        },
        "findings": findings,
        "agent_log": log,
        "errors": errors,
    }


def _run_nyc(
    state: PermitReviewState,
    address: str,
    log: list[str],
    errors: list[str],
    findings: list[Finding],
) -> dict[str, Any]:
    """
    New York: address → BBL → PLUTO.

    The richest of the three. PLUTO carries the zoning districts, the lot
    area, the year built and the residential unit count on one row — the year
    built being the fact that decides whether an ACP-5 asbestos investigation
    is required, which the builder currently has to ask for.
    """
    chain = nyc_gis.lookup_for_address(address)
    for step in ("address", "lot"):
        outcome = chain[step]
        log.append(
            f"[zoning] nyc {step}: {outcome.status.value}"
            + (f" — {outcome.detail}" if outcome.detail else "")
        )

    unavailable = [s for s in chain if chain[s].unavailable]
    if unavailable:
        errors.append("NYC GIS unavailable at: " + ", ".join(unavailable))
        findings.append(Finding(
            agent="zoning",
            checklist_id=None,
            title="Zoning lookup unavailable",
            description=(
                "New York's address and tax-lot services could not be reached, "
                "so the zoning district and lot area for this property are "
                "unknown. This is a failure of the lookup, not a finding about "
                "the property — nothing here says the lot is non-compliant. "
                + "; ".join(chain[s].detail for s in unavailable if chain[s].detail)
            ),
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.9,
        ))
        return {"zoning_district": None, "parcel_info": None,
                "findings": findings, "agent_log": log, "errors": errors}

    address_result = chain["address"]
    if address_result.status is LookupStatus.AMBIGUOUS:
        findings.append(Finding(
            agent="zoning",
            checklist_id=None,
            title="Zoning lookup: address exists on several tax lots",
            description=(
                f"{address_result.detail} Add the borough so the lot can be "
                "identified."
            ),
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.9,
        ))
        return {"zoning_district": None, "parcel_info": None,
                "findings": findings, "agent_log": log, "errors": errors}

    if not address_result.ok:
        findings.append(Finding(
            agent="zoning",
            checklist_id=None,
            title="Zoning lookup: address not found in New York records",
            description=(
                f"'{address}' did not match New York's address index. "
                f"{address_result.detail}"
            ),
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.8,
        ))
        return {"zoning_district": None, "parcel_info": None,
                "findings": findings, "agent_log": log, "errors": errors}

    lot = chain["lot"].data if chain["lot"].ok else {}
    bbl = address_result.data["bbl"]
    zone_code = lot.get("zone_code") or None

    if zone_code:
        parts = [f"Zone: {'/'.join(lot['zoning_districts'])}"]
        if lot.get("commercial_overlays"):
            parts.append("Overlay: " + "/".join(lot["commercial_overlays"]))
        if lot.get("special_districts"):
            parts.append("Special district: " + "/".join(lot["special_districts"]))
        if lot.get("lot_area_sqft") is not None:
            parts.append(f"Lot area: {int(lot['lot_area_sqft']):,} sqft")
        if lot.get("year_built"):
            parts.append(f"Built: {lot['year_built']}")
        findings.append(Finding(
            agent="zoning",
            checklist_id=None,
            title="Zoning context",
            description=(
                f"BBL {bbl} — {address_result.data.get('label') or address}. "
                + ". ".join(parts) + "."
            ),
            severity="low",
            status="present",
            evidence=f"NYC GeoSearch and PLUTO, BBL {bbl}",
            confidence=0.9,
        ))
    else:
        findings.append(Finding(
            agent="zoning",
            checklist_id=None,
            title="Zoning context could not be established",
            description=(
                f"The address resolved to BBL {bbl}, but no tax-lot record "
                "came back for it. Zoning district and lot area are unknown — "
                "a gap in the lookup, not a statement about the property."
            ),
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.8,
        ))

    # A split-zoned lot is about one in forty-three in New York, and on one of
    # them WHICH district governs depends on where on the lot the work sits.
    # Reporting only the first would answer a question nobody asked.
    if lot.get("split_zoned"):
        findings.append(Finding(
            agent="zoning",
            checklist_id=None,
            title="Lot is split between zoning districts",
            description=(
                f"BBL {bbl} carries {' and '.join(lot['zoning_districts'])}. "
                "Which district governs depends on where on the lot the work "
                "is, and the zoning analysis has to say which one it used."
            ),
            severity="high",
            status="ambiguous",
            evidence=f"zoning_districts={lot['zoning_districts']}",
            confidence=0.9,
        ))

    if nyc_gis.classify_zone(zone_code or "") == "manufacturing":
        findings.append(Finding(
            agent="zoning",
            checklist_id=None,
            title=f"Zone {zone_code}: manufacturing district",
            description=(
                f"{zone_code} is a manufacturing district. Residential use is "
                "generally not permitted as of right — confirm the existing "
                "use is legal and that the work does not extend it."
            ),
            severity="critical",
            status="missing",
            evidence=f"zone_code={zone_code}",
            confidence=0.85,
        ))

    log.append(f"[zoning] nyc complete — {len(findings)} findings")
    return {
        "zoning_district": zone_code,
        "parcel_info": {
            "bbl": bbl,
            "bin": address_result.data.get("bin"),
            "matched_address": address_result.data.get("label"),
            "lat": address_result.data.get("lat"),
            "lon": address_result.data.get("lon"),
            **lot,
            "source_timestamp": datetime.now(timezone.utc).isoformat(),
        },
        "findings": findings,
        "agent_log": log,
        "errors": errors,
    }

def _run_sf(
    state: PermitReviewState,
    address: str,
    log: list[str],
    errors: list[str],
    findings: list[Finding],
) -> dict[str, Any]:
    """
    San Francisco: one dataset, one query.

    DataSF's parcel table carries the block-lot, the zoning code and the
    district's name on the same row, so there is no chain to walk. No lot area
    — the dataset has a polygon but no area column, and deriving one from a
    display geometry would be an invented fact.
    """
    result = sf_gis.lookup_for_address(address)["parcel"]
    log.append(
        f"[zoning] sf parcel: {result.status.value}"
        + (f" — {result.detail}" if result.detail else "")
    )

    if result.unavailable:
        errors.append(f"San Francisco GIS unavailable: {result.detail}")
        findings.append(Finding(
            agent="zoning",
            checklist_id=None,
            title="Zoning lookup unavailable",
            description=(
                "San Francisco's parcel dataset could not be reached, so the "
                "zoning district for this property is unknown. This is a "
                "failure of the lookup, not a finding about the property — "
                f"nothing here says the lot is non-compliant. {result.detail}"
            ),
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.9,
        ))
        return {"zoning_district": None, "parcel_info": None,
                "findings": findings, "agent_log": log, "errors": errors}

    if result.status is LookupStatus.AMBIGUOUS:
        findings.append(Finding(
            agent="zoning",
            checklist_id=None,
            title="Zoning lookup: address spans different zoning districts",
            description=result.detail,
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.9,
        ))
        return {"zoning_district": None, "parcel_info": None,
                "findings": findings, "agent_log": log, "errors": errors}

    if not result.ok:
        findings.append(Finding(
            agent="zoning",
            checklist_id=None,
            title="Zoning lookup: address not found in San Francisco records",
            description=(
                f"'{address}' did not match an active parcel. {result.detail}. "
                "Confirm the street type — Dolores Street and Dolores Terrace "
                "are different streets with overlapping numbers."
            ),
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.8,
        ))
        return {"zoning_district": None, "parcel_info": None,
                "findings": findings, "agent_log": log, "errors": errors}

    data = result.data
    zone_code = data.get("zone_code") or None
    parts = []
    if zone_code:
        parts.append(f"Zone: {zone_code}")
    if data.get("zone_name"):
        parts.append(data["zone_name"].title())
    if data.get("neighborhood"):
        parts.append(data["neighborhood"])
    findings.append(Finding(
        agent="zoning",
        checklist_id=None,
        title="Zoning context",
        description=(
            f"Block/lot {data.get('blklot')} — {data.get('matched_address')}. "
            + ". ".join(parts) + ". Lot area is not published in this dataset "
            "and still has to be supplied."
        ),
        severity="low",
        status="present",
        evidence=f"DataSF parcels, block/lot {data.get('blklot')}",
        confidence=0.9,
    ))

    # A condo building: every unit holds its own block-lot. The DISTRICT is
    # settled — that is why this is not ambiguous — but anything lot-level
    # describes one unit of many, and a set drawn against the wrong unit's
    # block and lot gets returned at intake.
    if data.get("shared_address"):
        findings.append(Finding(
            agent="zoning",
            checklist_id=None,
            title="Address covers several block-lots",
            description=(
                f"{data.get('block_lot_count')} block-lots share this address, "
                f"all in {zone_code}. The zoning is settled; which lot the work "
                "sits on is not. Confirm the block and lot for the specific "
                "unit before filing."
            ),
            severity="medium",
            status="ambiguous",
            evidence=f"block_lot_count={data.get('block_lot_count')}",
            confidence=0.9,
        ))

    if sf_gis.classify_zone(zone_code or "") == "industrial":
        findings.append(Finding(
            agent="zoning",
            checklist_id=None,
            title=f"Zone {zone_code}: industrial / PDR district",
            description=(
                f"{zone_code} is a Production, Distribution and Repair or "
                "industrial district. A dwelling here is a conditional-use "
                "question at best — confirm the existing use is legal before "
                "the work extends it."
            ),
            severity="critical",
            status="missing",
            evidence=f"zone_code={zone_code}",
            confidence=0.85,
        ))

    log.append(f"[zoning] sf complete — {len(findings)} findings")
    return {
        "zoning_district": zone_code,
        "parcel_info": {**data, "source_timestamp": datetime.now(timezone.utc).isoformat()},
        "findings": findings,
        "agent_log": log,
        "errors": errors,
    }
