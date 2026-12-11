"""
Acceptance is a fact, and prose is not an interface.

An accepted SCHEMATIC stays in the DRAFTED state on purpose: it is a base to
redline and it is not the sheet that gets filed, so it must not count toward
completeness and must stay on the handoff. That leaves two different situations
wearing one state:

    drafted, nobody has looked at it       -> "needs your review"
    drafted, accepted, still not the sheet -> "the filed sheet comes from a
                                              survey"

The only thing separating them was a sentence — `rationale` starting with
"Schematic accepted by". The document row learned to read that sentence. The
next-action card never did, so after Jordan Ellis accepted the Austin plot plan
the card went on saying it was "drafted and waiting for you to accept it", with
the row directly beside it saying it had been accepted. Two panels, one
project, opposite answers.

Worse, the same card offered a "Draft it" button on that slot, and `save_draft`
refuses to replace an accepted draft — so the one action on offer could only
return 409.

`accepted_by` is now a field on the slot and in the payload. Both surfaces read
it, and this file pins the fact that they can.
"""

import pytest

from app.builder.drafts import CAPABILITIES, accept_draft, reject_draft
from app.builder.project import PermitProject
from app.builder.repository import _accepted_by_in, _apply_slot_states
from app.builder.slots import SlotState


#: A draftable slot lives in some checklists and not others, so each test opens
#: whichever offered project actually carries it rather than assuming one.
_PAIRS = (("austin", "adu"), ("austin", "addition"), ("nyc", "addition"))


def _project_carrying(slot_id: str) -> PermitProject:
    for jurisdiction, permit_type in _PAIRS:
        project = PermitProject.create(jurisdiction, permit_type)
        if any(s.id == slot_id for s in project.slots):
            return project
    raise AssertionError(f"no offered project carries {slot_id}")


def _project_with_draft(slot_id: str) -> tuple[PermitProject, object]:
    from app.builder.drafts import draft_slot

    project = _project_carrying(slot_id)
    return project, draft_slot(project, slot_id)


def _slot(project: PermitProject, slot_id: str):
    return next(s for s in project.slots if s.id == slot_id)


def _carried(slot_id: str) -> bool:
    return any(
        any(s.id == slot_id for s in PermitProject.create(j, p).slots)
        for j, p in _PAIRS
    )


UNSATISFYING = [
    slot_id
    for slot_id, cap in CAPABILITIES.items()
    if cap.draftable
    and not cap.requires_seal
    and not cap.satisfies_requirement
    and _carried(slot_id)
]

SATISFYING = [
    slot_id
    for slot_id, cap in CAPABILITIES.items()
    if cap.draftable
    and not cap.requires_seal
    and cap.satisfies_requirement
    and _carried(slot_id)
]


def test_there_is_at_least_one_of_each_kind():
    """A guard on the guards — both lists below run vacuously if empty."""
    assert UNSATISFYING, "no draftable-but-insufficient slot to test"
    assert SATISFYING, "no draftable-and-sufficient slot to test"


@pytest.mark.parametrize("slot_id", UNSATISFYING)
def test_an_accepted_schematic_records_who_accepted_it(slot_id):
    project, draft = _project_with_draft(slot_id)
    accept_draft(project, draft, "Jordan Ellis")
    slot = _slot(project, slot_id)

    assert slot.accepted_by == "Jordan Ellis"
    # Still outstanding — that part was always right and must not change.
    assert slot.state is SlotState.DRAFTED
    assert not slot.state.counts_toward_completeness


@pytest.mark.parametrize("slot_id", UNSATISFYING)
def test_the_payload_says_accepted_and_still_outstanding(slot_id):
    """The exact pair the next-action card could not tell apart."""
    project, draft = _project_with_draft(slot_id)
    accept_draft(project, draft, "Jordan Ellis")
    payload = _slot(project, slot_id).to_payload()

    assert payload["accepted_by"] == "Jordan Ellis"
    assert payload["accepted_but_unsatisfying"] is True
    assert payload["state"] == "drafted"


@pytest.mark.parametrize("slot_id", SATISFYING)
def test_an_accepted_sufficient_draft_is_not_flagged_as_outstanding(slot_id):
    project, draft = _project_with_draft(slot_id)
    accept_draft(project, draft, "Jordan Ellis")
    payload = _slot(project, slot_id).to_payload()

    assert payload["accepted_by"] == "Jordan Ellis"
    assert payload["accepted_but_unsatisfying"] is False
    assert payload["state"] == "confirmed"


@pytest.mark.parametrize("slot_id", UNSATISFYING + SATISFYING)
def test_an_unaccepted_draft_names_nobody(slot_id):
    project, _ = _project_with_draft(slot_id)
    payload = _slot(project, slot_id).to_payload()

    assert payload["accepted_by"] is None
    assert payload["accepted_but_unsatisfying"] is False


@pytest.mark.parametrize("slot_id", UNSATISFYING)
def test_rejecting_after_accepting_clears_the_acceptance(slot_id):
    """
    Somebody may look again and change their mind. Leaving the name behind
    would make the panels silent about a slot that is now empty.
    """
    project, draft = _project_with_draft(slot_id)
    accept_draft(project, draft, "Jordan Ellis")
    reject_draft(project, draft, reason="wrong setback")

    slot = _slot(project, slot_id)
    assert slot.accepted_by is None
    assert slot.state is SlotState.EMPTY


# ── the back-fill ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "rationale,expected",
    [
        (
            "Schematic accepted by Jordan Ellis — a base to redline. The filed "
            "sheet still has to come from a survey or a designer.",
            "Jordan Ellis",
        ),
        ("Draft accepted by Jordan Ellis.", "Jordan Ellis"),
        ("Draft rejected. wrong setback", None),
        ("Condition 'atx_ess_present' does not apply.", None),
        ("", None),
    ],
)
def test_an_old_acceptance_is_recovered_from_its_sentence(rationale, expected):
    """
    Projects saved before the field existed carry the fact only in prose.
    Reading it back is what stops a reload from resurrecting the stale card on
    every project accepted before today — without anybody re-accepting.
    """
    assert _accepted_by_in(rationale) == expected


def test_a_stored_project_without_the_field_still_loads_accepted():
    project = PermitProject.create("austin", "adu")
    _apply_slot_states(
        project,
        {
            "site_plot_plan": {
                "state": "drafted",
                "content": "…",
                "rationale": "Schematic accepted by Jordan Ellis — a base to redline.",
            }
        },
    )
    slot = _slot(project, "site_plot_plan")
    assert slot.accepted_by == "Jordan Ellis"
    assert slot.to_payload()["accepted_but_unsatisfying"] is True


def test_a_stored_project_with_the_field_prefers_it():
    """The field is the answer; the prose is only a fallback."""
    project = PermitProject.create("austin", "adu")
    _apply_slot_states(
        project,
        {
            "site_plot_plan": {
                "state": "drafted",
                "content": "…",
                "rationale": "anything at all",
                "accepted_by": "Sam Rivera",
            }
        },
    )
    assert _slot(project, "site_plot_plan").accepted_by == "Sam Rivera"


def test_the_round_trip_keeps_the_acceptance():
    from app.builder.repository import _slot_states_to_json

    project, draft = _project_with_draft("site_plot_plan")
    accept_draft(project, draft, "Jordan Ellis")
    blob = _slot_states_to_json(project)

    fresh = PermitProject.create("austin", "adu")
    _apply_slot_states(fresh, blob)
    assert _slot(fresh, "site_plot_plan").accepted_by == "Jordan Ellis"
