"""
San José's checklist conditions, and the three shapes they come in.

Every other city names a condition after a fact and resolves it with one
lookup. San José does not, and its checklists were written against what the
SCANNER can evaluate rather than against a single convention:

    a fact          `mep_scope_required`, `new_address_needed`
    an expression   `permit_type == 'jadu'`,
                    `attached_adu or garage_conversion`
    a review        `add_sfhp_required`, `add_sprinklers_triggered`

The middle group looks like a language and is not one. `checklist_tools.
evaluate_condition` handles each string as an explicit special case with
hand-written logic, so they are condition KEYS that happen to contain
punctuation — and matching them literally is what keeps the scanner and the
builder reading one checklist the same way.

All twelve were unresolved in the builder before this. Unknown conditions
degrade safely to UNRESOLVED, so nothing ever failed; it also meant nothing
an applicant said could move a single conditional sheet on four permit types.

Why three mechanisms rather than one
------------------------------------
The expression group needs the PERMIT TYPE, which a facts-only resolver never
receives. Changing thirty resolver signatures for four conditions would have
been the larger edit, so those take `(facts, permit_type)` and are consulted
first.

The review group needs the answer to a review that `rules/san_jose.py` already
computes. The Single-Family House Permit is a five-prong discretionary test —
any prong at YES makes it YES, a NO requires every prong closed — and
re-deriving that in a resolver would be the same rule maintained in two
places, which is the shape that produced three spellings of Title 24.
"""

from __future__ import annotations

import pytest

from app.builder.facts import Provenance
from app.builder.project import (
    CONDITION_RESOLVERS,
    SCOPE_CONDITION_RESOLVERS,
    TRIGGER_CONDITION_RESOLVERS,
    PermitProject,
)

#: Written out rather than read from `builder_permit_types`, for the reason
#: the Austin remodel tests record: a list derived from the thing under test
#: collects zero cases when the registration is removed, and reports green.
SJ_TYPES = (
    "addition", "adu", "bathroom_remodel", "decks", "electrical_panel_upgrade",
    "garage_conversion", "jadu", "kitchen_remodel", "solar_storage",
)


def test_san_jose_offers_every_type_its_scanner_supports():
    from app.agents.workflows import supported_permit_types
    from app.builder.jurisdictions import builder_permit_types

    assert set(builder_permit_types("san_jose")) == set(
        supported_permit_types("san_jose")
    )
    assert set(SJ_TYPES) == set(builder_permit_types("san_jose"))


def _project(permit_type: str, **facts) -> PermitProject:
    project = PermitProject.create(jurisdiction="san_jose", permit_type=permit_type)
    for key, value in facts.items():
        project.facts.set(key, value, Provenance.USER)
    project.refresh()
    return project


def _slots(project):
    return {slot.id: slot for slot in project.slots}


@pytest.mark.parametrize("permit_type", SJ_TYPES)
def test_every_condition_resolves(permit_type):
    """
    The measurement that started this: twelve conditions, none of them wired.

    An unknown condition stays UNRESOLVED rather than being dropped, which is
    why this never failed anything — and why every conditional sheet on these
    four types sat open no matter what the applicant said.
    """
    stuck = [
        slot.id for slot in _project(permit_type).slots
        if slot.rationale and "no resolver" in slot.rationale
    ]
    assert not stuck, stuck


# ── the expression group ─────────────────────────────────────────────────────


def test_a_jadu_condition_reads_the_permit_type():
    resolve = SCOPE_CONDITION_RESOLVERS["permit_type == 'jadu'"]
    assert resolve({}, "jadu") is True
    assert resolve({}, "adu") is False


def test_the_jadu_only_sheet_applies_only_to_jadu():
    """Through the project, not the lambda — the wiring has to hold too."""
    jadu = _slots(_project("jadu"))
    adu = _slots(_project("adu"))
    deed = "jadu_deed_restriction"
    assert jadu[deed].applicability.value == "required"
    assert adu[deed].applicability.value == "not_required"


def test_a_garage_conversion_always_attaches():
    """It is part of the house by definition — no fact needed."""
    resolve = SCOPE_CONDITION_RESOLVERS["attached_adu or garage_conversion"]
    assert resolve({}, "garage_conversion") is True


def test_an_adu_attaches_only_when_it_does():
    """
    Reads `is_detached`, inverted — NOT a fact of its own.

    The first version added `adu_is_attached` and asked for it. That was a
    duplicate of a fact that already existed, already parsed "attached" as a
    negative, and was already being filled from the opening message. The new
    one had a prompt and no extraction, so the chat could never populate it —
    a correct resolver reading a fact nothing writes.

    The tests did not catch it because they set facts directly. Using the
    product did, on the first message.
    """
    resolve = SCOPE_CONDITION_RESOLVERS["attached_adu or garage_conversion"]
    assert resolve({"is_detached": False}, "adu") is True
    assert resolve({"is_detached": True}, "adu") is False


def test_an_unanswered_attachment_stays_open():
    """Not False. Nobody has said whether the unit shares a wall."""
    resolve = SCOPE_CONDITION_RESOLVERS["attached_adu or garage_conversion"]
    assert resolve({}, "adu") is None


def test_detached_new_construction_needs_both_answers():
    resolve = SCOPE_CONDITION_RESOLVERS["detached_new_construction"]
    assert resolve({"is_detached": True, "is_new_construction": True}, "adu") is True
    assert resolve({"is_detached": False, "is_new_construction": True}, "adu") is False
    assert resolve({"is_detached": True}, "adu") is None
    assert resolve({"is_new_construction": True}, "adu") is None


def test_the_garage_fork_is_mutually_exclusive():
    """
    `gc_is_adu` and `gc_non_adu` are two halves of one answer.

    Resolving both to the same value would put a project on both sides of a
    fork at once, or neither.
    """
    is_adu = SCOPE_CONDITION_RESOLVERS["gc_is_adu"]
    non_adu = SCOPE_CONDITION_RESOLVERS["gc_non_adu"]
    for value in (True, False):
        facts = {"gc_becomes_adu": value}
        assert is_adu(facts, "garage_conversion") is not non_adu(
            facts, "garage_conversion"
        )
    assert is_adu({}, "garage_conversion") is None
    assert non_adu({}, "garage_conversion") is None


# ── the fact group ───────────────────────────────────────────────────────────


def test_mep_scope_is_derived_not_asked_again():
    """
    The builder already collects each trade separately.

    Asking "is there MEP scope" after asking about electrical, plumbing and
    mechanical would be a fourth question carrying no new information.
    """
    resolve = CONDITION_RESOLVERS["mep_scope_required"]
    assert resolve({"adds_electrical_work": True}) is True
    assert resolve({"adds_plumbing": True}) is True
    assert resolve({"adds_mechanical_work": True}) is True
    assert resolve({
        "adds_electrical_work": False,
        "adds_plumbing": False,
        "adds_mechanical_work": False,
    }) is False


def test_one_unanswered_trade_leaves_mep_open():
    """One yes settles it; it takes a COMPLETE set of noes to say no."""
    assert CONDITION_RESOLVERS["mep_scope_required"]({
        "adds_electrical_work": False,
        "adds_plumbing": False,
    }) is None


# ── the review group ─────────────────────────────────────────────────────────


def test_the_sfhp_condition_mirrors_the_review():
    """
    Five prongs, evaluated once.

    The rules module owns the test; the checklist item follows its answer
    rather than re-deriving it.
    """
    assert TRIGGER_CONDITION_RESOLVERS["add_sfhp_required"] == "sfhp"


def test_an_unsettled_sfhp_leaves_the_sheet_open():
    """
    With nothing stated, the five-prong test cannot close, and neither can
    the planning-approval sheet that follows it.
    """
    slot = _slots(_project("addition"))["sfhp_planning_approval"]
    assert slot.applicability.value == "unresolved"
    assert "sfhp" in (slot.rationale or "")


def test_a_triggered_review_requires_its_sheet():
    """A prong at YES makes the review YES, and the sheet required with it."""
    project = _project(
        "addition",
        lot_area_sqft=5000.0,
        existing_gfa_sqft=2400.0,
        added_gfa_sqft=1200.0,
        adds_second_story=False,
    )
    sfhp = next(t for t in project.triggers() if t.key == "sfhp")
    slot = _slots(project)["sfhp_planning_approval"]
    if sfhp.is_triggered:
        assert slot.applicability.value == "required"
    else:
        assert slot.applicability.value in ("unresolved", "not_required")


def test_the_sprinkler_condition_follows_the_fire_review():
    """
    The 3,600 sq ft whole-house retrofit threshold is stated once, in
    `rules/san_jose.py`, beside the note explaining why it is NOT imported
    from Austin despite being the same number.
    """
    assert TRIGGER_CONDITION_RESOLVERS["add_sprinklers_triggered"] == "fire"


# ── the three mechanisms do not overlap ──────────────────────────────────────


def test_no_condition_is_claimed_by_two_mechanisms():
    """
    Three maps are consulted in order, so an overlap would mean the later one
    silently never runs — a correct resolver nobody reaches.
    """
    trigger_keys = set(TRIGGER_CONDITION_RESOLVERS)
    scope_keys = set(SCOPE_CONDITION_RESOLVERS)
    fact_keys = set(CONDITION_RESOLVERS)
    assert not (trigger_keys & scope_keys)
    assert not (trigger_keys & fact_keys)
    assert not (scope_keys & fact_keys)


# ── capability coverage ──────────────────────────────────────────────────────


@pytest.mark.parametrize("permit_type", SJ_TYPES)
def test_every_slot_is_classified(permit_type):
    """
    47 slots across these four types had no capability entry at all.

    "Undraftable by omission" and "nobody but a licensed engineer can produce
    this" look identical in the packet, and only one of them is a decision.
    """
    from app.builder import drafts

    unlisted = [
        slot.id for slot in _project(permit_type).slots
        if slot.id not in drafts.CAPABILITIES
    ]
    assert not unlisted, unlisted


def test_the_two_smoke_alarm_ids_share_one_answer():
    """
    One requirement, two ids — CRC R314/R315 under different display names,
    which is why the same-name guard does not catch them.

    Writing the rationale twice would be the duplication this codebase keeps
    paying for, so both ids point at one object.
    """
    from app.builder import drafts

    assert (
        drafts.CAPABILITIES["smoke_co_note"]
        is drafts.CAPABILITIES["smoke_co_alarm_notes"]
    )


def test_every_san_jose_checklist_asks_for_a_permit_application():
    """
    San José's ADU checklist was the only checklist in the product — across
    four cities and thirty checklists — with no application item, and the gap
    survived two reviews because it looked like a decision.

    It read as one: ADU and JADU drafted nothing, every remaining item
    genuinely belongs to a designer, an engineer, an owner or the city, and a
    test here asserted that zero was the honest answer. What that test
    actually locked in was missing source data. You cannot get an ADU
    permitted in San José without filing a building permit application, so a
    scan of an ADU packet was silently not checking for the one document the
    city will refuse the submittal without.

    Asserted across every type rather than for the ADU alone: the reason this
    was invisible is that nobody was comparing the checklists to each other.
    """
    import yaml
    from pathlib import Path

    checklists = sorted(Path("data/checklists/san_jose").glob("*_checklist.yaml"))
    assert len(checklists) >= 7, "sweep found nothing — did the path move?"

    for path in checklists:
        loaded = yaml.safe_load(path.read_text()) or {}
        ids = [i["id"] for i in (loaded.get("documents") or loaded.get("items") or [])]
        assert "permit_application" in ids, (
            f"{path.name} never asks for a building permit application. Every "
            f"San José permit type is applied for at SJPermits.org; a "
            f"checklist that omits the application grades a packet complete "
            f"without the form the city needs first."
        )


def test_adu_drafts_the_application_and_nothing_it_should_not():
    """
    The corrected version of the assertion above: ADU and JADU now draft
    exactly one thing, and it is the application.

    Keeping the second half of the old test matters — the remaining items
    really are a designer's drawings, an engineer's sealed sheets, an owner's
    sworn forms and city-issued documents, and the fix must not become an
    excuse to invent drafts for those.
    """
    from app.builder import drafts
    from app.builder.slots import DRAFTABLE_SLOT_IDS

    for permit_type in ("adu", "jadu"):
        slots = _project(permit_type).slots
        draftable = [s.id for s in slots if s.id in DRAFTABLE_SLOT_IDS]
        assert draftable == ["permit_application"], (permit_type, draftable)
        builder_slots = sorted(
            s.id for s in slots if drafts.CAPABILITIES[s.id].producer.name == "BUILDER"
        )
        assert builder_slots == ["permit_application"], (permit_type, builder_slots)


# ── the five types added last ────────────────────────────────────────────────


def test_a_deck_at_grade_with_a_hot_tub_still_needs_the_stamp():
    """
    Two independent conditions off one height, and the interesting case.

    Guards turn on the 30-inch walking-surface height. The engineer's stamp
    turns on that OR a pool or spa OR a retaining wall — so a deck six inches
    off the ground with a hot tub on it needs the calculation and does not
    need guards. Collapsing the two would get one of them wrong.
    """
    project = _project(
        "decks", deck_height_above_grade_in=6.0, pool_in_scope=True,
        deck_is_attached=True,
    )
    slots = _slots(project)
    assert slots["structural_calcs_pe_stamp"].applicability.value == "required"
    assert slots["guardrail_handrail_detail"].applicability.value == "not_required"


def test_californias_guard_height_is_not_the_trigger_height():
    """
    42 inches is the guard; 30 inches is when you need one.

    Both read as "the deck rail number" and they are different numbers — the
    42 is a California amendment stricter than the IRC's 36. Only the 30 is a
    threshold in code here.
    """
    from app.builder.project import DECK_GUARD_THRESHOLD_IN
    from app.builder import drafts

    assert DECK_GUARD_THRESHOLD_IN == 30.0
    rationale = drafts.CAPABILITIES["guardrail_handrail_detail"].rationale
    assert "42" in rationale
    assert "STRICTER" in rationale


def test_a_200_amp_relocation_still_goes_to_plan_review():
    """
    The case people expect to be instant and is not.

    San José issues a service change up to 400 A immediately online — unless
    the panel moves, the exterior finish changes, or the service goes
    underground. Any one of those sends it to SJePlans.
    """
    resolve = CONDITION_RESOLVERS["ep_plan_review_required"]
    assert resolve({"proposed_service_amps": 200, "relocates_panel": True}) is True
    assert resolve({
        "proposed_service_amps": 200,
        "relocates_panel": False,
        "changes_exterior_finish": False,
        "utility_side_work": False,
    }) is False


def test_an_unanswered_mount_type_does_not_become_a_roof_retrofit():
    """
    `not None` is True in Python, which would turn "nobody has said" into a
    confident answer — and a roof-retrofit finding demands a stamped letter
    about framing nobody has looked at.
    """
    assert CONDITION_RESOLVERS["retrofit_existing_roof"]({}) is None
    assert CONDITION_RESOLVERS["retrofit_existing_roof"](
        {"is_ground_mount_or_bipv": False}
    ) is True


def test_california_storage_is_not_new_yorks_approval_path():
    """
    Same battery, different approval. NY needs an FDNY Certificate of
    Approval before site plan review; California reads storage through the
    CRC and CFC. Neither city's paperwork substitutes for the other's.
    """
    from app.builder import drafts

    sj = drafts.CAPABILITIES["battery_spec_sheet"].rationale
    assert "UL 9540" in sj
    assert "FDNY" in sj, "the difference should be named, not just avoided"


def test_the_investor_owned_utility_sits_beside_the_permit():
    """
    PG&E and Con Edison are the same shape; Austin Energy is the exception.
    Putting a municipal utility's application inside the permit path and an
    investor-owned one outside it is the distinction that matters for
    sequencing.
    """
    from app.builder import drafts

    rationale = drafts.CAPABILITIES["pge_coordination"].rationale
    assert "investor-owned" in rationale
    assert "Austin Energy" in rationale


# ── every fact must be reachable from the chat ───────────────────────────────


def test_every_prompted_san_jose_fact_can_be_extracted():
    """
    A fact with a prompt and no extraction can be ASKED and never HEARD.

    Fourteen San José facts shipped that way. The builder would put each one
    as a question, but a user who volunteered it in prose got nothing
    recorded — four were stated in a single message during QA and none
    landed. Unit tests could not see it because they set facts directly.

    `is_detached` is the shape to copy: signals and a readback, so it works
    whether the user answers the question or says it first.
    """
    from app.builder.conversation import _BOOLEAN_SIGNALS, _NUMERIC_PATTERNS

    extractable = {key for key, _, _ in _BOOLEAN_SIGNALS}
    extractable |= {key for key, _ in _NUMERIC_PATTERNS}

    san_jose_facts = [
        "is_new_construction", "needs_new_address", "utility_capacity_upgrade",
        "on_hillside_lot", "adds_mechanical_work", "gc_becomes_adu",
        "relocates_panel", "concurrent_reroof", "is_grid_tied",
        "deck_is_attached", "deck_has_stairs",
    ]
    missing = [f for f in san_jose_facts if f not in extractable]
    assert not missing, f"prompted but unextractable: {missing}"


def test_the_qa_sentences_actually_land():
    """
    The exact messages a homeowner typed during the San José QA pass.

    Regression-locked against the wording that failed, not a paraphrase of
    it — the wording is the thing that was wrong.
    """
    from app.builder.conversation import extract_facts

    first = extract_facts(
        "We want to convert the attached 400 sq ft garage into an ADU with "
        "its own kitchen and bathroom."
    )
    assert first.get("gc_becomes_adu") is True
    assert first.get("is_detached") is False

    second = extract_facts(
        "The ADU needs its own address. New plumbing and electrical for the "
        "kitchen and bathroom, and a mini-split for heating. Water and "
        "electrical service should be fine as-is, no upgrade needed."
    )
    assert second.get("needs_new_address") is True
    assert second.get("adds_mechanical_work") is True
    assert second.get("utility_capacity_upgrade") is False
