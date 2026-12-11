"""
The 2026-09-01 Safari pass, one test per finding.

The through-line, again: the builder's intake was wired to SUPPRESS findings
and to SATISFY documents, and nowhere to CONTRADICT. So a packet could be
internally perfect and belong to a different building, and the one party who
could have noticed was the intake nobody asked.
"""

import pytest

from app.agents.field_validator import _reconcile_with_intake
from app.agents.missing_document import _deterministic_check, _disclaimed_quality
from app.builder.conversation import extract_facts
from app.builder.drafts import accept_draft, draft_slot
from app.builder.project import PermitProject
from app.builder.repository import _accepted_by_in

# ── #5  declining to assert is not asserting the opposite ─────────────────────

def test_refusing_to_claim_is_not_a_denial():
    assert extract_facts(
        "I do not know. I am not saying that a load-bearing wall will be "
        "removed. The licensed structural engineer must determine that."
    ).get("removes_load_bearing_wall") is None


def test_a_real_denial_still_denies():
    assert extract_facts(
        "We are not removing a load-bearing wall."
    )["removes_load_bearing_wall"] is False


# ── #6  an area a sentence proves ─────────────────────────────────────────────

@pytest.mark.parametrize(
    "text,key,expected",
    [
        ("The addition is exactly 14 feet by 22 feet, which is 308 square feet.",
         "added_gfa_sqft", 308.0),
        ("We want to convert the attached garage, exactly 12 feet by 20 feet "
         "(240 square feet), into a home office.", "added_gfa_sqft", 240.0),
        # The dimensions say which quantity it is.
        ("The lot is 60 by 120, which is 7,200 square feet.",
         "lot_area_sqft", 7200.0),
        ("The lot is 60 by 120, which is 7,200 square feet.",
         "added_gfa_sqft", None),
        # Arithmetic that does not check out proves nothing.
        ("It is 10 by 10, which is 900 square feet.", "added_gfa_sqft", None),
        # The house might be either quantity; a wrong existing area silently
        # moves the FAR, so it is left alone.
        ("The house is 30 by 40, which is 1,200 square feet.",
         "added_gfa_sqft", None),
    ],
)
def test_dimension_derived_area(text, key, expected):
    got = extract_facts(text).get(key)
    assert got == expected if expected is not None else got is None


# ── #8  a street name that ends in a suffix word ──────────────────────────────

@pytest.mark.parametrize(
    "text,expected",
    [
        ("The full project address is 2814 Sample Ridge Drive, Austin, TX 78704.",
         "2814 Sample Ridge Drive"),
        ("We own 1712 Mockingbird Bend.", "1712 Mockingbird Bend"),
        ("Our house at 2604 Example Hollow Road.", "2604 Example Hollow Road"),
        ("We own 72-18 Example Terrace in Queens.", "72-18 Example Terrace"),
    ],
)
def test_the_whole_street_name_is_kept(text, expected):
    """
    "Ridge" is itself a suffix, so the match stopped there and the project,
    every draft and the report all carried "2814 Sample Ridge" — on a message
    that said "do not shorten it".
    """
    assert extract_facts(text)["address"] == expected


# ── #9  a clause about the answers is not a claim about the site ──────────────

def test_scoping_a_correction_does_not_change_the_things_it_scopes_out():
    facts = extract_facts(
        "Actually, the existing house is 1,438 square feet, not 1,450. That "
        "correction does not change any flood, tree, utility, or occupancy "
        "answer."
    )
    assert facts["existing_gfa_sqft"] == 1438.0
    for key in ("trees_on_or_adjacent_site", "in_or_near_floodplain",
                "on_septic_system", "occupied_during_construction"):
        assert facts.get(key) is None, f"{key} leaked out of a meta clause"


def test_a_denied_change_to_a_real_thing_still_describes_it():
    """
    The discriminator is the meta-noun, not the verb. "does not change the
    attached garage" is a description and must keep working.
    """
    assert extract_facts(
        "That correction does not change the attached garage."
    )["is_detached"] is False


# ── #12  fixtures are how a homeowner describes electrical scope ──────────────

def test_outlets_and_lighting_are_electrical_work():
    assert extract_facts(
        "We are adding new outlets, lighting, and washer/dryer connections."
    )["adds_electrical_work"] is True


def test_natural_light_is_not_electrical_work():
    assert extract_facts(
        "The room has natural light and ventilation."
    ).get("adds_electrical_work") is None


# ── #4  presence is not adequacy ──────────────────────────────────────────────

SITE_PLAN_ITEM = {
    "id": "site_plot_plan",
    "name": "Plot / Site Plan (to scale)",
    "description": "A to-scale plot plan with dimensioned setbacks.",
    "aliases": ["site plan"],
    "plan_sheet": True,
}


def test_a_sheet_that_says_not_to_scale_does_not_satisfy_to_scale():
    result = _deterministic_check(
        SITE_PLAN_ITEM, [], [], "SITE PLAN (NOT TO SCALE)  SHEET A1",
        stated_documents={"site_plot_plan": ["mock.pdf"]},
    )
    assert result["status"] == "ambiguous"
    assert "not to scale" in result["evidence"]


def test_a_scaled_sheet_still_satisfies():
    result = _deterministic_check(
        SITE_PLAN_ITEM, [], [], 'SITE PLAN  SCALE: 1/4" = 1 FT',
        stated_documents={"site_plot_plan": ["mock.pdf"]},
    )
    assert result["status"] == "present"


def test_the_disclaimer_only_applies_to_a_requirement_that_asks_for_it():
    """A structural set is not disqualified by a site plan's NTS note."""
    item = {"id": "structural_plans_details", "name": "Structural Plans",
            "description": "Foundation and framing.", "aliases": []}
    assert _disclaimed_quality(item, "SITE PLAN (NOT TO SCALE)") is None


# ── #2  the drawings against the intake ───────────────────────────────────────

INTAKE = {
    "address": "2814 Sample Ridge Drive",
    "existing_gfa_sqft": 1438.0,
    "added_gfa_sqft": 308.0,
    "lot_area_sqft": 7100.0,
}


def test_a_different_address_on_the_drawings_is_critical():
    findings = _reconcile_with_intake(
        INTAKE, {"address": [{"value": "1712 Mockingbird Bend"}]}, [],
    )
    assert findings and findings[0]["severity"] == "critical"
    assert "2814 Sample Ridge Drive" in findings[0]["description"]
    assert "1712 Mockingbird Bend" in findings[0]["description"]


def test_areas_are_compared_per_quantity_not_as_two_pools():
    """
    On the reported packet the lot happened to match while the existing area
    and the addition both did not. A rule needing every drawn figure to be
    unmatched said nothing at all.
    """
    findings = _reconcile_with_intake(
        INTAKE,
        {"sqft": [{"value": "1520"}, {"value": "384"}, {"value": "7200"}]},
        [],
    )
    assert len(findings) == 1
    evidence = findings[0]["evidence"]
    assert "1,438" in evidence and "1,520" in evidence
    assert "308" in evidence and "384" in evidence
    assert "7,100" not in evidence, "the lot matched and must not be reported"


def test_a_matching_packet_is_silent():
    assert not _reconcile_with_intake(
        INTAKE,
        {"address": [{"value": "2814 Sample Ridge Dr"}],
         "sqft": [{"value": "1438"}, {"value": "308"}, {"value": "7100"}]},
        [],
    )


def test_a_drawing_that_omits_an_area_is_not_a_contradiction():
    """Absence is not disagreement — plenty of sheets never print the lot."""
    assert not _reconcile_with_intake(
        INTAKE, {"sqft": [{"value": "1438"}, {"value": "308"}]}, [],
    )


def test_an_uploaded_packet_with_no_intake_is_silent():
    """Nobody stated anything, so there is nothing to contradict."""
    assert not _reconcile_with_intake(
        {}, {"address": [{"value": "1712 Mockingbird Bend"}]}, [],
    )


def test_rounding_between_a_tax_record_and_a_title_block_is_not_a_conflict():
    assert not _reconcile_with_intake(
        INTAKE, {"sqft": [{"value": "1440"}, {"value": "308"}]}, [],
    )


# ── #11  the reason a draft leaves its requirement open is per slot ───────────

@pytest.mark.parametrize(
    "jurisdiction,permit_type,slot_id,expected",
    [
        ("austin", "addition", "site_plot_plan", "survey"),
        ("nyc", "garage_conversion", "cost_affidavit", "PW3"),
        ("nyc", "garage_conversion", "tenant_protection_plan", "signed by both"),
        ("nyc", "garage_conversion", "dob_now_job_filing", "DOB NOW"),
    ],
)
def test_the_acceptance_reason_matches_the_document(
    jurisdiction, permit_type, slot_id, expected
):
    """
    One sentence was hardcoded for the schematic site plan and shown verbatim
    on a New York PW3, where there is no survey and no designer involved.
    """
    project = PermitProject.create(jurisdiction, permit_type)
    draft = draft_slot(project, slot_id)
    accept_draft(project, draft, "Morgan Lee")
    slot = next(s for s in project.slots if s.id == slot_id)
    assert expected in slot.rationale
    if slot_id != "site_plot_plan":
        assert "survey" not in slot.rationale


@pytest.mark.parametrize(
    "rationale",
    [
        "Accepted by Morgan Lee — the PW3 is filed with the job.",
        "Schematic accepted by Jordan Ellis — a base to redline.",
        "Draft accepted by Jordan Ellis.",
    ],
)
def test_the_acceptance_backfill_reads_every_wording(rationale):
    """The wording changed; projects saved under the old one must still load."""
    assert _accepted_by_in(rationale) in ("Morgan Lee", "Jordan Ellis")


# ── #10  an assumption is a sentence, not a field dump ────────────────────────

def test_assumptions_carry_a_readable_sentence():
    """
    The panel printed "building footprint sqft = null". handoff.py had already
    fixed the identical rendering on its own surface.
    """
    project = PermitProject.create("austin", "addition")
    project.facts.set("lot_area_sqft", 7100.0, None)
    project.facts.set("existing_gfa_sqft", 1438.0, None)
    project.facts.set("added_gfa_sqft", 308.0, None)
    payload = draft_slot(project, "zoning_tabulations").to_payload()

    assert payload["assumptions"]
    for entry in payload["assumptions"]:
        assert entry["reading"], f"{entry['key']} has no reading"
        assert "null" not in entry["reading"].lower()
        assert "None" not in entry["reading"]
        assert "_" not in entry["reading"], "a raw field name reached the panel"


# ── the score has to agree with the finding above it ──────────────────────────

def test_a_wrong_building_caps_the_score_into_the_low_band():
    """
    The reconciliation gate produced a report whose first line read "if these
    are the drawings for a different property, nothing else in this report
    applies to your project", printed above a score of 84.

    84 was arithmetically correct — the sheets were complete — and completeness
    of the wrong drawings measures nothing. A number and a label that disagree
    inside one document is the failure this subsystem exists to avoid.
    """
    from app.agents import risk_scoring
    from app.agents.risk_scoring import (
        _INVALIDATED_CEILING,
        _MEDIUM_READINESS,
        readiness_label,
    )

    findings = [{
        "agent": "field_validator",
        "title": "Drawings are for a different address than the project",
        "severity": "critical",
        "status": "inconsistent",
        "checklist_id": None,
    }]
    state = {"findings": findings, "all_pages": [{"sheet_type": "site_plan"}],
             "permit_type": "addition", "jurisdiction": "austin"}
    result = risk_scoring.run(state)

    assert result["readiness_score"] <= _INVALIDATED_CEILING
    assert _INVALIDATED_CEILING < _MEDIUM_READINESS
    assert readiness_label(
        result["readiness_score"], result["correction_risk"]
    ) == "Low Readiness"


def test_an_ordinary_critical_finding_does_not_cap_the_score():
    """
    Most critical findings are missing documents, and a packet missing one is
    still a true description of the applicant's project. Flattening every
    serious packet to the same number would make the score useless.
    """
    from app.agents import risk_scoring
    from app.agents.risk_scoring import _INVALIDATED_CEILING

    # Deliberately NOT a missing-document finding: those engage the document
    # budget and score in the twenties whatever the cap does, so they cannot
    # tell the two behaviours apart. This is a critical finding that leaves the
    # document list untouched — the same shape as the invalidating one, minus
    # the invalidating title.
    findings = [{
        "agent": "site_plan",
        "title": "Setback dimension missing from the site plan",
        "severity": "critical",
        "status": "missing",
        "checklist_id": None,
    }]
    state = {"findings": findings, "all_pages": [{"sheet_type": "site_plan"}],
             "permit_type": "addition", "jurisdiction": "austin"}
    result = risk_scoring.run(state)
    assert result["readiness_score"] > _INVALIDATED_CEILING


def test_every_invalidating_title_is_one_something_actually_emits():
    """
    Matched by title, so a rename silently disarms the cap. This fails the
    moment the two drift.
    """
    import inspect

    from app.agents import field_validator
    from app.agents.risk_scoring import _PREMISE_INVALIDATING

    source = inspect.getsource(field_validator)
    for title in _PREMISE_INVALIDATING:
        assert title in source, (
            f"{title!r} caps the score but nothing emits it — a renamed "
            f"finding leaves the cap silently unreachable"
        )
