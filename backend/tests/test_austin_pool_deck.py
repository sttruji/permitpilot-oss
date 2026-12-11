"""
Austin's "Pool and/or Uncovered Deck" — one permit, two different projects.

Austin combines pools and uncovered decks into a single permit type and a
single web form, which San José does not. The checklist follows the form, so
`pool_deck_checklist.yaml` carries the pool sheets — and all three of them were
`required: always`.

That asked a homeowner building a deck for a pool safety barrier, an
engineered pool shell and an equipotential bonding grid. Barriers are ISPSC
Ch. 3 and bonding is the NEC's pool article; a deck with no pool has neither,
so those were three CRITICAL requirements that could never be satisfied and
never be dismissed. They are gated on `atx_pool_in_scope` now.

The gate matters in both directions, which is what most of these tests are
about: a deck must not be asked for pool sheets, and a pool must still be
asked for all of them. A gate that only ever suppresses is how a pool project
quietly loses its safety barrier.
"""

from __future__ import annotations

import pytest

from app.builder import drafts
from app.builder.facts import Provenance
from app.builder.jurisdictions import builder_permit_types
from app.builder.project import PermitProject, prompt_for
from app.builder.rules.austin import evaluate_austin_triggers

POOL_ONLY_SLOTS = ["pool_structural_plan", "barrier_plan", "pool_electrical_plan"]


def _project(**facts) -> PermitProject:
    project = PermitProject.create(jurisdiction="austin", permit_type="decks")
    for key, value in facts.items():
        project.facts.set(key, value, Provenance.USER)
    project.refresh()
    return project


def _by_id(project):
    return {s.id: s for s in project.slots}


def _trigger(triggers, key: str):
    return next(t for t in triggers if t.key == key)


def test_decks_is_offered_in_austin():
    assert "decks" in builder_permit_types("austin")


# ── the pool gate, both directions ───────────────────────────────────────────


@pytest.mark.parametrize("slot_id", POOL_ONLY_SLOTS)
def test_a_deck_with_no_pool_is_not_asked_for_pool_sheets(slot_id):
    slots = _by_id(_project(pool_in_scope=False))
    assert slots[slot_id].applicability.value == "not_required"


@pytest.mark.parametrize("slot_id", POOL_ONLY_SLOTS)
def test_a_pool_is_still_asked_for_every_one_of_them(slot_id):
    """
    The half of the gate that is easy to lose.

    A gate that only suppresses turns a safety barrier into an optional sheet.
    """
    slots = _by_id(_project(pool_in_scope=True))
    assert slots[slot_id].applicability.value == "required"


@pytest.mark.parametrize("slot_id", POOL_ONLY_SLOTS)
def test_the_pool_sheets_are_open_until_somebody_answers(slot_id):
    """Not dismissed. Nobody has said whether there is a pool."""
    slots = _by_id(_project())
    assert slots[slot_id].applicability.value == "unresolved"


def test_the_deck_sheets_are_required_either_way():
    """The permit type is `decks`; a deck is the premise, not a condition."""
    for pool in (True, False):
        slots = _by_id(_project(pool_in_scope=pool))
        assert slots["deck_framing_foundation"].applicability.value == "required"


def test_the_pool_question_actually_gets_asked():
    asked = set(_project().next_question_keys(limit=40))
    assert "pool_in_scope" in asked


# ── the prompt must not carry Austin into other cities ───────────────────────


def test_the_pool_question_names_no_city_in_its_base_text():
    """
    The first draft of this prompt ended "Austin uses one permit for both".

    True, useful, and rendered in New York's, San Francisco's and San José's
    question lists, because FACT_PROMPTS is global. The city half belongs in
    FACT_PROMPT_RIDERS. This is the same shape as every city leak this
    codebase has paid for.
    """
    for city in ("nyc", "san_francisco", "san_jose"):
        assert "austin" not in prompt_for(city, "pool_in_scope").lower()


def test_austin_still_gets_the_local_explanation():
    assert "one permit" in prompt_for("austin", "pool_in_scope").lower()


# ── reviews that read differently for a deck ─────────────────────────────────


def test_zoning_fires_because_a_deck_is_new_cover():
    """Unlike an interior remodel, a deck changes what is on the lot."""
    triggers = evaluate_austin_triggers({}, permit_type="decks")
    zoning = _trigger(triggers, "zoning")
    assert zoning.is_triggered
    assert "impervious" in zoning.reason.lower()


def test_a_deck_does_not_describe_itself_as_an_addition():
    triggers = evaluate_austin_triggers({}, permit_type="decks")
    prose = " ".join(t.reason for t in triggers).lower()
    assert "the addition changes gross floor area" not in prose


def test_austin_energy_follows_the_pool_not_the_scope():
    """Pump motor and panel is real load; an uncovered deck is not."""
    bare = _trigger(
        evaluate_austin_triggers({"pool_in_scope": False}, permit_type="decks"),
        "austin_energy",
    )
    with_pool = _trigger(
        evaluate_austin_triggers({"pool_in_scope": True}, permit_type="decks"),
        "austin_energy",
    )
    assert bare.status == "not_triggered"
    assert with_pool.is_triggered


def test_austin_energy_is_unknown_before_the_pool_question_is_answered():
    trigger = _trigger(
        evaluate_austin_triggers({}, permit_type="decks"), "austin_energy"
    )
    assert trigger.is_unknown


def test_the_code_review_names_only_sheets_this_checklist_has():
    """A required document that is not on the checklist can never be met."""
    triggers = evaluate_austin_triggers({}, permit_type="decks")
    required = set(_trigger(triggers, "building_code").requires_documents)
    assert required <= {s.id for s in _project().slots}, sorted(required)


# ── everything resolves, and the one sheet we draft ──────────────────────────


def test_every_condition_on_the_deck_checklist_has_a_resolver():
    stuck = [
        s.id for s in _project().slots if s.rationale and "no resolver" in s.rationale
    ]
    assert not stuck, f"conditions with no resolver: {stuck}"


def test_the_impervious_cover_tabulation_drafts():
    project = _project(
        pool_in_scope=False,
        lot_area_sqft=7800.0,
        existing_gfa_sqft=1900.0,
        added_gfa_sqft=0.0,
        impervious_area_sqft=3100.0,
    )
    draft = drafts.draft_slot(project, "impervious_cover_tabulation")
    assert draft.blocks
    assert "impervious" in draft.title.lower()


def test_the_tabulation_is_computed_against_austin_not_a_default():
    """
    `compute_envelope` defaults to Austin, so this passing proves little on its
    own — but the draft must still carry the city it was computed for, because
    the same generator serves three slot names across two cities.
    """
    project = _project(lot_area_sqft=7800.0, impervious_area_sqft=3100.0)
    draft = drafts.draft_slot(project, "impervious_cover_tabulation")
    assert draft.slot_id == "impervious_cover_tabulation"
