"""
Every slot the builder can show has somebody named against it.

`CAPABILITIES` carries this rule in its own header:

    an unlisted slot is an oversight, and `test_every_addition_slot_has_a_
    capability` fails on it rather than letting it silently become
    undraftable-by-omission.

That test did not exist. Nobody had written it, and the comment asserting it
did had been true of somebody's intention and never of the suite. Measured
2026-08-31, on the two launch cities:

    nyc      addition           0 draftable of 16, 7 slots unlisted
    nyc      adu                0 of 16
    nyc      bathroom_remodel   0 of 14
    nyc      garage_conversion  0 of 16
    nyc      kitchen_remodel    0 of 14
    austin   adu                3 of 15, 3 slots unlisted

New York drafted NOTHING, on any permit type, while AGENTS.md recorded it as
the city with the best draft coverage of the four. A tester read the result
exactly as it behaves: "NYC feels more like a checklist than a builder."

The cause was one shape, twice. `CAPABILITIES` is keyed by SLOT ID and slot ids
come from each city's own checklist, so a generator written and correct for a
city is unreachable if that city's checklist calls the slot something else.
`_permit_application_profile` had carried a DOB NOW: Build entry for all five
NYC permit types the whole time; NYC's slot is `dob_now_job_filing`, so it was
never once called.

This file is the sweep that comment described, over every offered pair rather
than over one checklist.
"""

import pytest

from app.builder.drafts import CAPABILITIES, Producer, draft_slot
from app.builder.jurisdictions import builder_permit_types, offered_jurisdictions
from app.builder.project import PermitProject


def offered_pairs() -> list[tuple[str, str]]:
    return [
        (slug, pt)
        for slug in sorted(offered_jurisdictions())
        for pt in builder_permit_types(slug)
    ]


def test_there_are_pairs_to_sweep():
    """A guard on the guards: every test below passes vacuously on an empty list."""
    assert offered_pairs()


@pytest.mark.parametrize("jurisdiction,permit_type", offered_pairs())
def test_every_offered_slot_has_a_capability(jurisdiction, permit_type):
    """
    The rule the registry's header states, actually enforced.

    Unlisted is not a decision. `draft_slot` raises KeyError on an unlisted
    slot, so the difference between "we decided not to draft this" and "nobody
    thought about it" is invisible to the applicant and identical in behaviour.
    """
    project = PermitProject.create(jurisdiction, permit_type)
    missing = sorted(s.id for s in project.slots if s.id not in CAPABILITIES)
    assert not missing, (
        f"{jurisdiction}/{permit_type} has slots nobody has classified: "
        f"{missing}. Add a DraftCapability naming who produces each — a slot "
        f"that is undraftable by omission is an oversight, not a decision."
    )


@pytest.mark.parametrize("jurisdiction,permit_type", offered_pairs())
def test_every_launch_pair_can_draft_something(jurisdiction, permit_type):
    """
    A city that drafts nothing is a checklist wearing a builder's name.

    Deliberately asserted per PAIR rather than per city: NYC's five types all
    passed a per-city check the moment one of them worked, and four of the five
    would have stayed empty.
    """
    project = PermitProject.create(jurisdiction, permit_type)
    draftable = [
        s.id for s in project.slots
        if s.applicability.value != "not_required"
        and CAPABILITIES.get(s.id)
        and CAPABILITIES[s.id].draftable
    ]
    assert draftable, (
        f"{jurisdiction}/{permit_type} drafts nothing at all. The builder has "
        f"no homeowner-side artifact to offer and reads as a checklist."
    )


@pytest.mark.parametrize("jurisdiction,permit_type", offered_pairs())
def test_every_draftable_slot_actually_drafts(jurisdiction, permit_type):
    """
    Declared draftable and having a generator are two different facts, and the
    registry that holds one does not hold the other.
    """
    project = PermitProject.create(jurisdiction, permit_type)
    for slot in project.slots:
        capability = CAPABILITIES.get(slot.id)
        if capability is None or not capability.draftable:
            continue
        draft = draft_slot(project, slot.id)
        assert draft.slot_id == slot.id, (
            f"{slot.id} produced a draft for {draft.slot_id} — a generator "
            f"shared between cities must emit the slot it was asked for"
        )
        assert draft.title
        assert draft.blocks


def test_a_shared_generator_names_the_right_city():
    """
    The reason `compute_envelope` now takes a jurisdiction.

    It defaulted to Austin, which was right for every caller that predated the
    NYC wiring and wrong for every caller after it — a New York worksheet
    computed against Subchapter F is the leak this codebase has already paid
    for four times.
    """
    nyc = PermitProject.create("nyc", "garage_conversion")
    nyc.facts.set("address", "41-27 Sample Crescent", None)
    draft = draft_slot(nyc, "dob_now_job_filing")
    blob = f"{draft.title} {draft.blocks} {draft.verify_before_submitting}"
    assert "DOB NOW" in blob
    assert "Austin" not in blob
    assert "R-434" not in blob


def test_the_nyc_filing_worksheet_does_not_close_the_requirement():
    """
    Only the Applicant of Record can file in DOB NOW. Accepting our worksheet
    must leave the job filing outstanding — the `site_plot_plan` rule, which
    exists because a draft that marks a requirement complete because it exists
    is the whole failure mode of this feature.
    """
    capability = CAPABILITIES["dob_now_job_filing"]
    assert capability.draftable
    assert capability.satisfies_requirement is False


def test_the_nyc_zoning_analysis_is_refused_with_a_reason():
    """
    Not drafted, on purpose. NYC's FAR is district-specific and
    `NYC_ENVELOPE.far_by_units` is empty deliberately — a worksheet that says
    "cannot compute" is a hollow sheet answering a real gap, and picking a
    ratio would be a fabrication with a percent sign on it.
    """
    capability = CAPABILITIES["zoning_analysis"]
    assert not capability.draftable
    assert capability.needs_from_you, "a refusal has to say what it needs"


@pytest.mark.parametrize("slot_id,capability", sorted(CAPABILITIES.items()))
def test_a_refusal_names_who_can_produce_it(slot_id, capability):
    """
    "We can't draw your foundation plan" is useless; naming the professional
    and what they need is the handoff. UNKNOWN is allowed as an honest answer
    but must not be reached by forgetting.
    """
    if capability.draftable:
        return
    assert capability.rationale, f"{slot_id} refuses without saying why"
    if capability.producer is Producer.UNKNOWN:
        pytest.fail(
            f"{slot_id} has producer UNKNOWN — say who makes this sheet"
        )
