"""
Austin's kitchen and bathroom remodels, and the `else` that kept them out.

Austin's scope-dependent review wording used to be

    if permit_type == "garage_conversion": ...
    elif permit_type == "adu":             ...
    else:                                  <the ADDITION's wording>

which is correct for exactly the three scopes it was written for. Register a
fourth and it inherits the addition's voice: an interior remodel would have
introduced itself as a project that "changes gross floor area", and Zoning
would have demanded a site plot plan and FAR tabulations to move a sink. That
is why the two remodel types sat in the UNOFFERED list with the comment
"Austin's review prose is written in the voice of an addition" — the prose was
the blocker, and an `else` was why.

The wording is a keyed lookup now and an unrecognised scope raises. These tests
hold that: every offered Austin type must have its own wording, no type may
silently borrow another's, and the reviews that genuinely do not apply to work
inside the existing walls must not fire.
"""

from __future__ import annotations

import pytest

from app.builder import drafts
from app.builder.facts import Provenance
from app.builder.jurisdictions import builder_permit_types
from app.builder.project import PermitProject
from app.builder.rules.austin import (
    INTERIOR_REMODEL_TYPES,
    evaluate_austin_triggers,
)

#: Written out rather than derived from `INTERIOR_REMODEL_TYPES`.
#:
#: Deriving it looks tidier and is worthless: emptying the constant made every
#: parametrised guard below collect ZERO cases and report as skipped, which is
#: green. A test whose cases come from the thing under test measures the thing
#: under test's opinion of itself. `test_the_remodel_set_is_what_these_tests_
#: assume` is what ties the two together, and it fails instead of vanishing.
REMODELS = ["bathroom_remodel", "kitchen_remodel"]


def test_the_remodel_set_is_what_these_tests_assume():
    assert sorted(INTERIOR_REMODEL_TYPES) == REMODELS
    offered = builder_permit_types("austin")
    for permit_type in REMODELS:
        assert permit_type in offered, f"{permit_type} is no longer offered"


def _project(permit_type: str, **facts) -> PermitProject:
    project = PermitProject.create(jurisdiction="austin", permit_type=permit_type)
    for key, value in facts.items():
        project.facts.set(key, value, Provenance.USER)
    project.refresh()
    return project


def _trigger(triggers, key: str):
    return next(t for t in triggers if t.key == key)


# ── the wording contract ─────────────────────────────────────────────────────


@pytest.mark.parametrize("permit_type", builder_permit_types("austin"))
def test_austin_scope_wording(permit_type):
    """
    Every offered Austin scope has its own wording in every scope-keyed map.

    This is the test the comment in `rules/austin.py` names. It is a real
    sweep, not a claim: `_scope` raises KeyError on a missing entry, so
    evaluating each offered type is what proves the maps are complete.
    """
    triggers = evaluate_austin_triggers({}, permit_type=permit_type)
    assert triggers, f"{permit_type} produced no triggers at all"


def test_an_unregistered_scope_raises_rather_than_reading_as_an_addition():
    """The property the `else` branch did not have."""
    with pytest.raises(KeyError) as excinfo:
        evaluate_austin_triggers({}, permit_type="treehouse")
    message = str(excinfo.value)
    assert "treehouse" in message
    assert "rules/austin.py" in message


def test_permit_type_none_still_means_a_general_project():
    """
    Normalising None must not have become a way to silently accept anything.

    Every caller that omits `permit_type` means a general Austin project, and
    that has always been the addition case. Keeping it working is the reason
    the normalisation exists; keeping it SEPARATE from the unknown-string path
    is the reason it is a normalisation and not a `.get(..., default)`.
    """
    without = evaluate_austin_triggers({})
    as_addition = evaluate_austin_triggers({}, permit_type="addition")
    assert [t.reason for t in without] == [t.reason for t in as_addition]


@pytest.mark.parametrize("permit_type", REMODELS)
def test_a_remodel_never_describes_itself_as_an_addition(permit_type):
    """The specific sentence that would have leaked."""
    triggers = evaluate_austin_triggers({}, permit_type=permit_type)
    prose = " ".join(t.reason for t in triggers).lower()
    assert "the addition" not in prose
    assert "gross floor area" not in prose


# ── which reviews apply to work inside the existing walls ────────────────────


@pytest.mark.parametrize("permit_type", REMODELS)
def test_zoning_does_not_fire_when_the_work_stays_inside(permit_type):
    triggers = evaluate_austin_triggers(
        {"exterior_envelope_change": False}, permit_type=permit_type
    )
    assert not _trigger(triggers, "zoning").is_triggered


@pytest.mark.parametrize("permit_type", REMODELS)
def test_zoning_fires_once_the_work_reaches_the_envelope(permit_type):
    triggers = evaluate_austin_triggers(
        {"exterior_envelope_change": True}, permit_type=permit_type
    )
    assert _trigger(triggers, "zoning").is_triggered


@pytest.mark.parametrize("permit_type", REMODELS)
def test_zoning_is_unknown_before_anybody_answers(permit_type):
    """Not NO. Nobody has said whether the work touches an exterior wall."""
    triggers = evaluate_austin_triggers({}, permit_type=permit_type)
    assert _trigger(triggers, "zoning").is_unknown


@pytest.mark.parametrize("permit_type", REMODELS)
def test_austin_energy_does_not_fire_on_a_remodel(permit_type):
    """No added conditioned area and no new meter means no service planning."""
    triggers = evaluate_austin_triggers({}, permit_type=permit_type)
    assert _trigger(triggers, "austin_energy").status == "not_triggered"


@pytest.mark.parametrize("permit_type", REMODELS)
def test_the_code_review_does_not_ask_for_sheets_this_scope_has_no_slot_for(
    permit_type,
):
    """
    A required document that is not on the checklist can never be satisfied.

    The addition's code review requires a foundation plan and wind bracing.
    Neither is in `interior_remodel_checklist.yaml`, so naming them here would
    put two permanently open requirements into the handoff.
    """
    triggers = evaluate_austin_triggers({}, permit_type=permit_type)
    required = set(_trigger(triggers, "building_code").requires_documents)
    slot_ids = {s.id for s in _project(permit_type).slots}
    assert required <= slot_ids, f"not on the checklist: {sorted(required - slot_ids)}"


# ── the checklist resolves, and what it drafts ───────────────────────────────


@pytest.mark.parametrize("permit_type", REMODELS)
def test_every_condition_on_the_checklist_has_a_resolver(permit_type):
    """
    Five of the six had none, so every conditional sheet read "treat as open".

    An unknown condition degrades safely — it stays UNRESOLVED rather than
    being dropped — which is why this never failed anything. It also meant the
    applicant's answers could not move a single conditional sheet.
    """
    project = _project(permit_type)
    stuck = [
        s.id for s in project.slots if s.rationale and "no resolver" in s.rationale
    ]
    assert not stuck, f"conditions with no resolver: {stuck}"


@pytest.mark.parametrize("permit_type", REMODELS)
def test_the_questions_that_resolve_those_conditions_get_asked(permit_type):
    """
    A resolver nobody can answer is a resolver that never resolves.

    The condition map and the question map are separate, so adding the first
    without the second leaves every conditional sheet open forever while the
    chat asks about creeks.
    """
    project = _project(permit_type)
    asked = set(project.next_question_keys(limit=40))
    for fact in ("removes_load_bearing_wall", "does_gas_work",
                 "changes_windows_or_doors", "relocates_plumbing_fixtures"):
        assert fact in asked, f"{fact} resolves a condition but is never asked"


@pytest.mark.parametrize("permit_type", REMODELS)
def test_the_two_builder_sheets_draft(permit_type):
    project = _project(
        permit_type,
        adds_electrical_work=True,
        relocates_plumbing_fixtures=True,
        does_gas_work=False,
    )
    for slot_id in ("trade_permit_declaration", "scope_of_work"):
        draft = drafts.draft_slot(project, slot_id)
        assert draft.blocks, f"{slot_id} drafted nothing"


def test_an_undeclared_trade_is_not_declared_as_not_required():
    """
    The whole point of the sheet.

    Austin issues trade permits alongside the building permit only when the
    application declares them, so a trade nobody was asked about must print as
    UNKNOWN. Printing "Not required" because a fact is missing is how a packet
    gets held at intake with a sheet that says everything is fine.
    """
    project = _project("kitchen_remodel")  # nothing stated at all
    draft = drafts.draft_slot(project, "trade_permit_declaration")
    table = next(b for b in draft.blocks if b["type"] == "table")
    declarations = [row[1] for row in table["rows"]]
    assert all("UNKNOWN" in d for d in declarations), declarations
    assert not any("Not required" in d for d in declarations)


def test_the_scope_of_work_states_only_what_was_said():
    """A scope of work that invents an item is worse than a short one."""
    project = _project("kitchen_remodel", adds_kitchen=True)
    draft = drafts.draft_slot(project, "scope_of_work")
    lines = " ".join(
        line for block in draft.blocks for line in block.get("lines", [])
    ).lower()
    assert "kitchen remodel." in lines
    # Nothing was said about gas, electrical or walls.
    assert "gas work is in scope" not in lines
    assert "electrical work is in scope" not in lines
    assert "load-bearing wall is being removed" not in lines
