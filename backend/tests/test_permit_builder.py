"""
Tests for the AI-assisted permit builder (experimental).

Weighted toward the places where being wrong is expensive rather than toward
line coverage. Three themes:

  * **Fail-closed.** Unknown must never read as fine. An envelope check that
    could not be evaluated does not pass; a review whose trigger facts are
    missing is UNKNOWN, not "not triggered".
  * **The post-HOME Subchapter F correction.** A real Austin reviewer had to
    tell an applicant to stop filling in Subchapter F on a multi-unit project.
    That correction is pinned here so it cannot be re-broadened by someone who
    remembers Subchapter F as "the residential envelope rule".
  * **The answer key stays honest.** `grade_the_grader` has to distinguish a
    grader that finds real defects from one that flags everything.
"""

from __future__ import annotations

from datetime import date

import pytest

from app.builder.conversation import (
    apply_answer_to_pending,
    extract_facts,
    opening_message,
    respond,
)
from app.builder.defects import (
    CONTROLS_BY_ID,
    DEFECTS_BY_ID,
    DefectManifest,
    GradedFinding,
    grade_the_grader,
)
from app.builder.envelope import (
    SUBCHAPTER_F_MIN_GFA_ALLOWANCE,
    compute_envelope,
    far_limit_for,
    subchapter_f_applies,
)
from app.builder.facts import FactSheet, Provenance
from app.builder.project import DERIVED_FACT_KEYS, PermitProject
from app.builder.slots import Applicability, SlotState, build_slots
from app.builder.triggers import evaluate_triggers


# ── Provenance ───────────────────────────────────────────────────────────────


def test_a_stated_fact_is_not_overwritten_by_a_later_assumption():
    facts = FactSheet()
    facts.set("lot_area_sqft", 7405.0, Provenance.USER)
    facts.set("lot_area_sqft", 5000.0, Provenance.ASSUMED)
    assert facts.get("lot_area_sqft") == 7405.0
    assert facts.source_of("lot_area_sqft") == Provenance.USER


def test_a_stated_fact_does_overwrite_an_assumption():
    facts = FactSheet()
    facts.set("unit_count", 1, Provenance.ASSUMED)
    facts.set("unit_count", 2, Provenance.USER)
    assert facts.get("unit_count") == 2


def test_assumed_and_derived_facts_are_reported_as_needing_confirmation():
    facts = FactSheet()
    facts.set("unit_count", 1, Provenance.ASSUMED)
    facts.set("total_gfa_sqft", 2300.0, Provenance.DERIVED)
    facts.set("lot_area_sqft", 7405.0, Provenance.USER)

    untrusted = {f.key for f in facts.untrusted()}
    assert untrusted == {"unit_count", "total_gfa_sqft"}


def test_total_gfa_calculated_from_two_stated_inputs_needs_no_fake_confirmation():
    project = PermitProject.create("nyc", "bathroom_remodel")
    project.facts.set("existing_gfa_sqft", 1920.0, Provenance.USER)
    project.facts.set("added_gfa_sqft", 0.0, Provenance.USER)
    project.refresh()

    assert project.facts.get("total_gfa_sqft") == 1920.0
    assert project.facts.source_of("total_gfa_sqft") == Provenance.CALCULATED
    assert "total_gfa_sqft" not in {f.key for f in project.facts.untrusted()}


def test_total_gfa_inherits_an_assumed_inputs_need_for_confirmation():
    project = PermitProject.create("austin", "addition")
    project.facts.set("existing_gfa_sqft", 1680.0, Provenance.USER)
    project.facts.set("added_gfa_sqft", 620.0, Provenance.ASSUMED)
    project.refresh()

    assert project.facts.source_of("total_gfa_sqft") == Provenance.DERIVED
    assert "total_gfa_sqft" in {f.key for f in project.facts.untrusted()}


# ── Subchapter F / HOME — the reviewer correction ────────────────────────────


def test_subchapter_f_applies_to_a_single_unit_lot():
    assert subchapter_f_applies(1) is True


@pytest.mark.parametrize("units", [2, 3])
def test_subchapter_f_does_not_apply_to_a_multi_unit_home_project(units):
    """
    Post-HOME, Subchapter F is single-unit-only.

    Source: Plan Review Comments Report, BOA case C15-2026-0005 — "After the
    passage of the Home ordinance, it is only used for single-family use (one
    dwelling unit on a lot)." Demanding the tent envelope of a two-unit project
    is a confidently wrong finding.
    """
    assert subchapter_f_applies(units) is False


def test_home_raises_far_with_unit_count():
    assert far_limit_for(1) == pytest.approx(0.40)
    assert far_limit_for(2) == pytest.approx(0.55)
    assert far_limit_for(3) == pytest.approx(0.65)


def test_the_2300_sqft_minimum_allowance_is_subchapter_f_only():
    """A small single-unit lot gets the floor; a two-unit HOME project does not."""
    single = compute_envelope(
        lot_area_sqft=4000.0, existing_gfa_sqft=1000.0, added_gfa_sqft=500.0,
        unit_count=1,
    )
    # 4000 * 0.40 = 1600, floored up to 2300.
    assert single.gfa_allowance_sqft == pytest.approx(SUBCHAPTER_F_MIN_GFA_ALLOWANCE)

    two_unit = compute_envelope(
        lot_area_sqft=4000.0, existing_gfa_sqft=1000.0, added_gfa_sqft=500.0,
        unit_count=2,
    )
    # 4000 * 0.55 = 2200, and no floor applies.
    assert two_unit.gfa_allowance_sqft == pytest.approx(2200.0)


def test_multi_unit_project_is_told_to_leave_subchapter_f_blank():
    result = compute_envelope(
        lot_area_sqft=7405.0, existing_gfa_sqft=1680.0, added_gfa_sqft=620.0,
        unit_count=2,
    )
    joined = " ".join(result.warnings).lower()
    assert "subchapter f does not apply" in joined
    assert "blank" in joined


def test_far_is_reported_as_a_percentage():
    """
    The reviewer's other correction: FAR goes on the application as a
    percentage, not as an absolute gross-floor-area number.
    """
    result = compute_envelope(
        lot_area_sqft=7405.0, existing_gfa_sqft=1680.0, added_gfa_sqft=620.0,
        unit_count=1,
    )
    assert result.far_percent == pytest.approx(31.06, abs=0.05)
    assert result.far_percent_per_unit == pytest.approx((31.06,), abs=0.05)


def test_an_evenly_split_per_unit_far_says_it_was_assumed():
    result = compute_envelope(
        lot_area_sqft=10000.0, existing_gfa_sqft=2000.0, added_gfa_sqft=1000.0,
        unit_count=2,
    )
    assert len(result.far_percent_per_unit) == 2
    assert any("split evenly" in w for w in result.warnings)


# ── Fail-closed ──────────────────────────────────────────────────────────────


def test_missing_inputs_block_the_envelope_rather_than_defaulting_to_zero():
    result = compute_envelope(
        lot_area_sqft=None, existing_gfa_sqft=1680.0, added_gfa_sqft=620.0,
    )
    assert result.blocked
    assert "lot_area_sqft" in result.missing_inputs
    assert result.clears is False


def test_an_unevaluated_check_does_not_count_as_passing():
    """
    A gate that waves things through when it cannot see is the bug it was built
    to prevent. Footprint and impervious area are unknown here, so the project
    must not report as clearing the envelope.
    """
    result = compute_envelope(
        lot_area_sqft=7405.0, existing_gfa_sqft=1680.0, added_gfa_sqft=620.0,
        unit_count=1,
    )
    unevaluated = [c for c in result.checks if c.passes is None]
    assert unevaluated, "expected footprint and impervious to be unevaluated"
    assert result.clears is False


def test_a_fully_specified_passing_project_does_clear():
    result = compute_envelope(
        lot_area_sqft=7405.0, existing_gfa_sqft=1680.0, added_gfa_sqft=620.0,
        unit_count=1, building_footprint_sqft=2100.0, impervious_area_sqft=3000.0,
    )
    assert result.clears is True
    assert not result.failing


def test_impervious_cover_over_the_limit_fails_the_check():
    result = compute_envelope(
        lot_area_sqft=7405.0, existing_gfa_sqft=1680.0, added_gfa_sqft=620.0,
        unit_count=1, building_footprint_sqft=2100.0, impervious_area_sqft=3600.0,
    )
    failing = {c.name for c in result.failing}
    assert "Impervious cover" in failing
    assert result.clears is False


# ── Review triggers ──────────────────────────────────────────────────────────


def _trigger(facts: FactSheet, key: str, *, today=None):
    return next(t for t in evaluate_triggers(facts, today=today) if t.key == key)


def test_historic_review_fires_at_45_years():
    facts = FactSheet()
    facts.set("year_built", 1981, Provenance.USER)
    t = _trigger(facts, "historic", today=date(2026, 8, 17))
    assert t.is_triggered


def test_historic_review_does_not_fire_below_45_years_when_district_is_known():
    facts = FactSheet()
    facts.set("year_built", 1990, Provenance.USER)
    facts.set("in_historic_district", False, Provenance.USER)
    t = _trigger(facts, "historic", today=date(2026, 8, 17))
    assert t.status == "not_triggered"


def test_historic_review_is_unknown_when_district_status_is_unconfirmed():
    """
    Under the threshold is not the same as clear. Until historic-district
    status is answered, this stays a question — reporting it as clear is how a
    builder produces a confident wrong answer about the single highest-frequency
    Austin surprise.
    """
    facts = FactSheet()
    facts.set("year_built", 1990, Provenance.USER)
    t = _trigger(facts, "historic", today=date(2026, 8, 17))
    assert t.is_unknown


def test_an_unknown_trigger_is_not_reported_as_not_triggered():
    facts = FactSheet()  # nothing known at all
    statuses = {t.key: t.status for t in evaluate_triggers(facts)}
    assert statuses["floodplain"] == "unknown"
    assert statuses["tree"] == "unknown"
    assert statuses["erosion_hazard"] == "unknown"


def test_zoning_and_austin_energy_always_fire_on_an_addition():
    facts = FactSheet()
    statuses = {t.key: t.status for t in evaluate_triggers(facts)}
    assert statuses["zoning"] == "triggered"
    assert statuses["austin_energy"] == "triggered"
    assert statuses["building_code"] == "triggered"


def test_fire_review_fires_over_3600_sqft():
    facts = FactSheet()
    facts.set("total_gfa_sqft", 4200.0, Provenance.DERIVED)
    assert _trigger(facts, "fire").is_triggered


# ── Slots ────────────────────────────────────────────────────────────────────


def test_slots_come_from_the_austin_addition_checklist():
    slots = build_slots("austin", "addition")
    ids = {s.id for s in slots}
    # A sample of items that must be present, including the two Austin-specific
    # ones that have no San José analog.
    assert {"site_plot_plan", "zoning_tabulations", "tree_survey_protection",
            "austin_energy_service_application", "framing_wind_bracing"} <= ids


def test_conditional_items_start_unresolved_not_dropped():
    slots = build_slots("austin", "addition")
    egress = next(s for s in slots if s.id == "egress_window_schedule")
    assert egress.applicability is Applicability.UNRESOLVED
    assert egress.condition == "add_new_bedroom"


def test_a_draft_does_not_count_as_a_filled_slot():
    """
    Austin rejects partial submittals at intake rather than correcting them in
    review. A draft nobody has reviewed is an unreviewed assertion, and counting
    it as done is how the builder would ship its own output into a submittal.
    """
    assert SlotState.DRAFTED.counts_toward_completeness is False
    assert SlotState.CONFIRMED.counts_toward_completeness is True
    assert SlotState.PROVIDED.counts_toward_completeness is True


def test_an_unknown_condition_key_leaves_the_slot_open():
    project = PermitProject.create("austin", "addition")
    slot = project.slots[0]
    slot.condition = "some_condition_nobody_wrote_a_resolver_for"
    slot.applicability = Applicability.UNRESOLVED
    project.refresh()
    assert slot.applicability is Applicability.UNRESOLVED
    assert "no resolver" in slot.rationale


def test_a_triggered_review_promotes_its_documents_to_required():
    project = PermitProject.create("austin", "addition")
    project.facts.set("year_built", 1954, Provenance.USER)
    project.refresh()

    historic = next(
        s for s in project.slots if s.id == "historic_review_documentation"
    )
    assert historic.applicability is Applicability.REQUIRED


# ── Conversation ─────────────────────────────────────────────────────────────


def test_extractor_reads_lot_area_year_and_addition_size():
    facts = extract_facts(
        "1802 W 39th St, the lot is 7,405 sq ft, built in 1954, adding 620 sq ft"
    )
    assert facts["lot_area_sqft"] == 7405.0
    assert facts["year_built"] == 1954
    assert facts["added_gfa_sqft"] == 620.0
    assert "39th" in facts["address"]


def test_a_four_digit_square_footage_is_not_read_as_a_year():
    facts = extract_facts("the lot is 7405 sq ft")
    assert "year_built" not in facts


def test_a_bare_yes_answers_the_pending_question():
    assert apply_answer_to_pending("yes", "adds_bedroom") == {"adds_bedroom": True}
    assert apply_answer_to_pending("no", "adds_bedroom") == {"adds_bedroom": False}


def test_a_sentence_starting_with_no_is_not_a_bare_no():
    """
    Regression. An earlier `_DENY` matched a leading "no", so
    "no creek, not in the floodplain" was recorded as a "no" to whatever had
    last been asked — in testing it silently set "no trees on the lot" from a
    sentence that never mentioned trees. A yes/no reply only counts when the
    whole message is that reply.
    """
    assert apply_answer_to_pending(
        "no creek, not in the floodplain", "trees_on_or_adjacent_site"
    ) == {}


def test_the_builder_never_asks_for_a_fact_it_computes():
    """
    `total_gfa_sqft` settles the Fire trigger, so it appears in that trigger's
    `resolves_with`. It is still derived from existing + added, and asking for
    it invites a third number that disagrees with the two we have.
    """
    project = PermitProject.create("austin", "addition")
    project.refresh()
    questions = project.next_questions(limit=25)
    for key in DERIVED_FACT_KEYS:
        assert not any(key.replace("_", " ") in q.lower() for q in questions)


def test_a_conversation_moves_the_project_forward():
    project = PermitProject.create("austin", "addition")
    project.refresh()
    opening_message(project)

    respond(project, "1802 W 39th St, the lot is 7405 sq ft")
    respond(project, "built in 1954, existing is 1680 sq ft")
    reply = respond(project, "adding 620 sq ft with a new primary bedroom")

    assert project.facts.get("lot_area_sqft") == 7405.0
    assert project.facts.get("year_built") == 1954
    assert project.facts.get("adds_bedroom") is True
    # Derived total made it in.
    assert project.facts.get("total_gfa_sqft") == pytest.approx(2300.0)
    # The egress schedule became required once a bedroom entered the scope.
    egress = next(s for s in project.slots if s.id == "egress_window_schedule")
    assert egress.applicability is Applicability.REQUIRED
    assert "FAR" in reply


def test_the_builder_does_not_repeat_its_last_question_verbatim():
    project = PermitProject.create("austin", "addition")
    project.refresh()
    opening_message(project)

    first = respond(project, "the lot is 7405 sq ft")
    second = respond(project, "the lot is 7405 sq ft")  # same info, nothing new
    first_q = first.strip().split("\n")[-1]
    second_q = second.strip().split("\n")[-1]
    assert first_q != second_q


# ── Grading the grader ───────────────────────────────────────────────────────


def test_a_caught_defect_is_scored_as_caught():
    manifest = DefectManifest(
        packet_id="p1", jurisdiction="austin", permit_type="addition",
        defect_ids=("omit_tree_survey",),
    )
    findings = [GradedFinding(text="Tree survey and protection plan is missing.")]
    score = grade_the_grader(manifest, findings)
    assert score.caught == ("omit_tree_survey",)
    assert score.missed == ()
    assert score.recall == pytest.approx(1.0)


def test_a_missed_defect_is_scored_as_a_false_negative():
    manifest = DefectManifest(
        packet_id="p2", jurisdiction="austin", permit_type="addition",
        defect_ids=("omit_tree_survey", "omit_austin_energy_application"),
    )
    findings = [GradedFinding(text="Tree survey is missing.")]
    score = grade_the_grader(manifest, findings)
    assert score.caught == ("omit_tree_survey",)
    assert score.missed == ("omit_austin_energy_application",)
    assert score.recall == pytest.approx(0.5)


def test_a_defect_can_be_caught_by_slot_id_alone():
    """The grader reports missing documents by checklist id, not always in prose."""
    manifest = DefectManifest(
        packet_id="p3", jurisdiction="austin", permit_type="addition",
        defect_ids=("omit_austin_energy_application",),
    )
    findings = [
        GradedFinding(text="Required document not found.",
                      slot_id="austin_energy_service_application")
    ]
    score = grade_the_grader(manifest, findings)
    assert score.caught == ("omit_austin_energy_application",)


def test_flagging_a_control_is_scored_as_a_false_alarm():
    """
    The half that is usually skipped. Without controls the loop rewards a
    grader that flags everything, which scores perfect recall and is useless.
    """
    manifest = DefectManifest(
        packet_id="p4", jurisdiction="austin", permit_type="addition",
        control_ids=("subchapter_f_correctly_blank_multi_unit",),
    )
    findings = [
        GradedFinding(
            text="The Subchapter F tabulation is missing from the application."
        )
    ]
    score = grade_the_grader(manifest, findings)
    assert score.false_alarms == ("subchapter_f_correctly_blank_multi_unit",)
    assert score.control_pass_rate == pytest.approx(0.0)


def test_a_clean_run_against_controls_scores_no_false_alarms():
    manifest = DefectManifest(
        packet_id="p5", jurisdiction="austin", permit_type="addition",
        control_ids=(
            "subchapter_f_correctly_blank_multi_unit",
            "no_california_forms_demanded",
        ),
    )
    findings = [GradedFinding(text="Wind bracing design is not shown on S-2.")]
    score = grade_the_grader(manifest, findings)
    assert score.false_alarms == ()
    assert score.control_pass_rate == pytest.approx(1.0)


def test_a_jurisdiction_leak_trips_the_california_forms_control():
    manifest = DefectManifest(
        packet_id="p6", jurisdiction="austin", permit_type="addition",
        control_ids=("no_california_forms_demanded",),
    )
    findings = [
        GradedFinding(text="Form 312 Property Owner Declaration is missing."),
    ]
    score = grade_the_grader(manifest, findings)
    assert score.false_alarms == ("no_california_forms_demanded",)


def test_recall_is_none_when_no_defects_were_injected():
    """A control-only packet has no recall to report — not a recall of zero."""
    manifest = DefectManifest(
        packet_id="p7", jurisdiction="austin", permit_type="addition",
        control_ids=("no_california_forms_demanded",),
    )
    score = grade_the_grader(manifest, [])
    assert score.recall is None


def test_unmatched_findings_are_reported_but_not_penalised():
    """
    On a packet with real content the grader will legitimately find things the
    manifest never mentioned. Only a control violation counts against it.
    """
    manifest = DefectManifest(
        packet_id="p8", jurisdiction="austin", permit_type="addition",
        defect_ids=("omit_tree_survey",),
    )
    findings = [
        GradedFinding(text="Tree survey is missing."),
        GradedFinding(text="Sheet index does not match the sheets provided."),
    ]
    score = grade_the_grader(manifest, findings)
    assert score.recall == pytest.approx(1.0)
    assert len(score.unmatched_findings) == 1


def test_every_catalog_entry_cites_a_source():
    """
    Nothing in the catalog is invented for symmetry. Each defect and control
    traces to the checklist, the dossier, or a real reviewer comment — because
    an answer key that includes made-up answers is not an answer key.
    """
    for defect in DEFECTS_BY_ID.values():
        assert defect.source, f"{defect.id} has no source"
    for control in CONTROLS_BY_ID.values():
        assert control.source, f"{control.id} has no source"
