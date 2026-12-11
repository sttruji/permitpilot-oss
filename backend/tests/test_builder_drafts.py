"""
Tests for gated drafting and the handoff document.

The feature's value is speed; its danger is that a generated sheet which *looks*
finished will get submitted. So the tests that matter most here are the ones
that prove the builder refuses — not the ones that prove it produces.

Three properties are load-bearing and every one of them is pinned below:

  1. A sheet requiring a professional seal is never drafted, at all.
  2. A draft never counts toward completeness until a **named** human accepts it.
  3. A refusal names who *can* produce the sheet and what they need, because a
     limitation that does not route the work is just an apology.
"""

from __future__ import annotations

import pytest

from app.builder.drafts import (
    CAPABILITIES,
    DraftStatus,
    NotDraftable,
    Producer,
    accept_draft,
    capability_for,
    draft_slot,
    handoff_items,
    reject_draft,
)
from app.builder.facts import Provenance
from app.builder.handoff import render_handoff
from app.builder.project import PermitProject
from app.builder.slots import DRAFTABLE_SLOT_IDS, Applicability, SlotState


def _project(**overrides) -> PermitProject:
    p = PermitProject.create("austin", "addition")
    facts = {
        "address": "1802 W 39th St",
        "lot_area_sqft": 7405.0,
        "existing_gfa_sqft": 1680.0,
        "added_gfa_sqft": 620.0,
        "year_built": 1954,
        "adds_bedroom": True,
        "adds_plumbing": True,
        "trees_on_or_adjacent_site": True,
        "in_historic_district": False,
    }
    facts.update(overrides)
    for k, v in facts.items():
        p.facts.set(k, v, Provenance.USER)
    p.refresh()
    return p


# ── The refusals ─────────────────────────────────────────────────────────────


SEALED_SLOTS = [
    "foundation_plan",
    "framing_wind_bracing",
    "structural_calculations",
]


@pytest.mark.parametrize("slot_id", SEALED_SLOTS)
def test_a_sealed_sheet_is_never_drafted(slot_id):
    """
    The line that keeps this feature shippable. A foundation plan not sealed by
    an engineer is not a foundation plan, it is a liability with linework.
    """
    with pytest.raises(NotDraftable):
        draft_slot(_project(), slot_id)


@pytest.mark.parametrize("slot_id", SEALED_SLOTS)
def test_sealed_sheets_are_marked_as_requiring_a_seal(slot_id):
    assert capability_for(slot_id).requires_seal is True


@pytest.mark.parametrize(
    "slot_id,producer",
    [
        ("foundation_plan", Producer.ENGINEER),
        ("tree_survey_protection", Producer.ARBORIST),
        ("floor_plan_proposed", Producer.DESIGNER),
        ("floor_plan_existing_conditions", Producer.DESIGNER),
        ("mep_plans", Producer.TRADE),
        ("austin_energy_service_application", Producer.APPLICANT),
        ("floodplain_erosion_documentation", Producer.AUTHORITY),
    ],
)
def test_a_refusal_names_who_produces_it(slot_id, producer):
    with pytest.raises(NotDraftable) as exc:
        draft_slot(_project(), slot_id)
    assert exc.value.capability.producer is producer


def test_every_refusal_says_what_the_outside_party_needs():
    """
    "We can't draw your foundation plan" routes nobody. A designer who receives
    "measured as-builts with ceiling heights and window sizes" can quote it.
    """
    for capability in CAPABILITIES.values():
        if capability.draftable:
            continue
        assert capability.needs_from_you, f"{capability.slot_id} routes nowhere"
        assert capability.rationale


def test_an_unknown_slot_raises_rather_than_silently_refusing():
    """
    A slot missing from CAPABILITIES is an oversight, not a decision. Returning
    "not draftable" for it would make forgetting to declare a capability look
    exactly like deciding against one.
    """
    with pytest.raises(KeyError):
        draft_slot(_project(), "a_slot_nobody_declared")


def test_every_addition_slot_has_a_declared_capability():
    import yaml
    from app.agents.tools.checklist_tools import checklist_path_for

    path = checklist_path_for("austin", "addition")
    ids = {d["id"] for d in yaml.safe_load(path.read_text())["documents"]}
    missing = ids - set(CAPABILITIES)
    assert not missing, f"slots with no declared capability: {sorted(missing)}"


def test_the_two_draftable_lists_agree():
    """
    `slots.py` is a leaf module so it cannot import `drafts.py`, which leaves
    two places that must say the same thing. This is what holds them together.
    """
    from_capabilities = {c.slot_id for c in CAPABILITIES.values() if c.draftable}
    assert from_capabilities == set(DRAFTABLE_SLOT_IDS)


# ── The drafts ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize("slot_id", sorted(DRAFTABLE_SLOT_IDS))
def test_draftable_slots_actually_draft(slot_id):
    draft = draft_slot(_project(), slot_id)
    assert draft.title
    assert draft.blocks
    assert draft.status is DraftStatus.PROPOSED


@pytest.mark.parametrize("slot_id", sorted(DRAFTABLE_SLOT_IDS))
def test_every_draft_says_what_to_verify(slot_id):
    assert draft_slot(_project(), slot_id).verify_before_submitting


def test_a_draft_records_the_values_nobody_stated():
    """
    A draft built on an assumed lot area is a different object from one built
    on a survey, and the whole failure mode of this feature is a number that
    looks authoritative because it was typeset.
    """
    bare = PermitProject.create("austin", "addition")
    bare.refresh()
    draft = draft_slot(bare, "zoning_tabulations")
    assumed = {k for k, _ in draft.assumptions}
    assert "lot_area_sqft" in assumed
    assert draft.rests_on_assumptions


def test_a_fully_stated_project_drafts_without_assumptions():
    p = _project(building_footprint_sqft=2100.0, impervious_area_sqft=3000.0,
                 unit_count=1)
    draft = draft_slot(p, "zoning_tabulations")
    assumed = {k for k, _ in draft.assumptions}
    assert "lot_area_sqft" not in assumed


def test_the_site_plan_is_marked_schematic_only():
    """
    Austin requires a to-scale plot plan and boundary positions come from a
    survey. A schematic that does not say so is the most likely thing here to
    end up in a submittal.
    """
    draft = draft_slot(_project(), "site_plot_plan")
    assert draft.schematic_only is True
    notes = " ".join(
        line for b in draft.blocks for line in b.get("lines", [])
    ).lower()
    assert "schematic only" in notes
    assert "not surveyed" in notes or "survey" in notes


def test_the_egress_schedule_does_not_invent_window_dimensions():
    """
    Inventing a net clear opening is the single easiest way for this feature to
    put a wrong number in front of a reviewer. With no windows stated, the
    proposed row must be blanks, not plausible values.
    """
    draft = draft_slot(_project(), "egress_window_schedule")
    rows = draft.blocks[0]["rows"]
    proposed = rows[-1]
    assert "TO BE SUPPLIED" in proposed
    # The code minimums are still stated — that half IS knowable.
    assert any("5.7 sq ft" in str(c) for c in rows[0])


def test_the_energy_draft_cites_the_iecc_and_not_title_24():
    draft = draft_slot(_project(), "energy_compliance_iecc")
    text = (draft.title + " " + " ".join(
        line for b in draft.blocks for line in b.get("lines", [])
    )).lower()
    assert "iecc" in text
    assert "title 24" not in text or "no title 24" in text


def _draft_rows(project):
    return {row[0]: row[1] for row in draft_slot(project, "permit_application").blocks[0]["rows"]}


def test_austin_garage_conversion_application_is_not_labelled_as_an_addition():
    p = PermitProject.create("austin", "garage_conversion")
    for key, value in {
        "address": "2407 Sample Bend",
        "existing_gfa_sqft": 1540,
        "added_gfa_sqft": 264,
        "year_built": 1966,
        "adds_bathroom": True,
    }.items():
        p.facts.set(key, value, Provenance.USER)
    p.refresh()

    rows = _draft_rows(p)
    assert "Garage Conversion" in rows["Permit / application route"]
    assert "garage conversion" in rows["Work class"].lower()
    assert "Plumbing" in rows["Trade permits required"]
    assert "R- 434" not in " ".join(rows.values())


def test_nyc_bathroom_application_has_nyc_route_and_no_austin_classification():
    p = PermitProject.create("nyc", "bathroom_remodel")
    for key, value in {
        "address": "88 Sample Avenue",
        "existing_gfa_sqft": 1920,
        "year_built": 1947,
        "adds_bathroom": True,
    }.items():
        p.facts.set(key, value, Provenance.USER)
    p.refresh()

    rows = _draft_rows(p)
    assert "DOB NOW" in rows["Permit / application route"]
    assert "bathroom" in rows["Work class"].lower()
    assert "Plumbing" in rows["Trade permits required"]
    assert "Austin" not in " ".join(rows.values())


def test_partial_austin_conversion_does_not_require_garage_door_infill():
    from app.agents.tools.checklist_tools import evaluate_condition

    common = ("gc_garage_door_infill_required", "garage_conversion", "")
    assert evaluate_condition(*common, jurisdiction="austin", gc_partial_garage_remains=True) == "does_not_apply"
    assert evaluate_condition(*common, jurisdiction="austin", gc_partial_garage_remains=False) == "applies"


def test_austin_garage_conversion_reviews_do_not_describe_an_addition():
    p = PermitProject.create("austin", "garage_conversion")
    for key, value in {
        "adds_plumbing": True,
        "adds_bathroom": True,
        "on_septic_system": False,
    }.items():
        p.facts.set(key, value, Provenance.USER)
    p.refresh()

    reasons = " ".join(trigger.reason for trigger in p.triggers()).lower()
    assert "every addition" not in reasons
    assert "an addition" not in reasons
    assert "tap review runs on every addition" not in reasons
    water = next(trigger for trigger in p.triggers() if trigger.key == "austin_water")
    assert water.status == "triggered"
    assert "plumbing fixtures" in water.reason


# ── The gate ─────────────────────────────────────────────────────────────────


def test_a_draft_does_not_count_toward_completeness():
    p = _project()
    before = p.completeness()
    for slot_id in DRAFTABLE_SLOT_IDS:
        draft_slot(p, slot_id)
    assert p.completeness() == before, (
        "drafting moved the completeness bar — a generated sheet nobody has "
        "reviewed is not a finished one"
    )


def test_drafting_puts_the_slot_in_the_drafted_state():
    p = _project()
    draft_slot(p, "zoning_tabulations")
    slot = next(s for s in p.slots if s.id == "zoning_tabulations")
    assert slot.state is SlotState.DRAFTED


def test_accepting_requires_a_name():
    p = _project()
    draft = draft_slot(p, "zoning_tabulations")
    for empty in ("", "   "):
        with pytest.raises(ValueError):
            accept_draft(p, draft, empty)
    assert draft.status is DraftStatus.PROPOSED


def test_a_named_acceptance_confirms_the_slot_and_records_who():
    p = _project()
    draft = draft_slot(p, "zoning_tabulations")
    before = p.completeness()
    accept_draft(p, draft, "Steven Trujillo")

    slot = next(s for s in p.slots if s.id == "zoning_tabulations")
    assert slot.state is SlotState.CONFIRMED
    assert draft.status is DraftStatus.ACCEPTED
    assert draft.accepted_by == "Steven Trujillo"
    assert draft.accepted_at is not None
    assert p.completeness() > before


def test_rejecting_a_draft_empties_the_slot():
    p = _project()
    draft = draft_slot(p, "zoning_tabulations")
    reject_draft(p, draft, "lot area was wrong")
    slot = next(s for s in p.slots if s.id == "zoning_tabulations")
    assert slot.state is SlotState.EMPTY
    assert slot.content is None
    assert draft.status is DraftStatus.REJECTED


# ── The handoff document ─────────────────────────────────────────────────────


def test_handoff_lists_only_what_the_builder_will_not_draft():
    """
    Sharpened 2026-08-26: "we draft it" is not the same as "our draft is the
    deliverable".

    The schematic site plan is drafted from stated dimensions and is explicitly
    a base to redline — its own capability rationale says boundary positions
    come from a survey or plat, "never from us". Accepting it used to mark the
    requirement complete and drop it off this list, telling an applicant the
    to-scale plot plan Austin requires was handled. A draftable slot whose
    draft does not satisfy the requirement stays on the handoff.
    """
    from app.builder.drafts import CAPABILITIES

    p = _project()
    ids = {i.slot_id for i in handoff_items(p)}
    substantive = {
        slot_id for slot_id in DRAFTABLE_SLOT_IDS
        if CAPABILITIES[slot_id].satisfies_requirement
    }
    assert not (ids & substantive)
    assert "foundation_plan" in ids
    assert "tree_survey_protection" in ids
    # The exception, named rather than implied.
    assert "site_plot_plan" in ids
    assert not CAPABILITIES["site_plot_plan"].satisfies_requirement


def test_handoff_puts_sealed_work_first():
    """Longest lead time, and other sheets depend on it."""
    items = handoff_items(_project())
    sealed = [i for i, it in enumerate(items) if it.requires_seal]
    unsealed = [i for i, it in enumerate(items) if not it.requires_seal]
    assert sealed and unsealed
    assert max(sealed) < min(unsealed)


def test_an_accepted_slot_drops_off_the_handoff_list():
    p = _project()
    before = {i.slot_id for i in handoff_items(p)}
    slot = next(s for s in p.slots if s.id == "tree_survey_protection")
    slot.state = SlotState.PROVIDED          # the arborist delivered it
    assert "tree_survey_protection" not in {i.slot_id for i in handoff_items(p)}
    assert "tree_survey_protection" in before


def test_a_slot_ruled_out_is_not_somebody_elses_problem():
    p = _project(adds_bedroom=False)
    slot = next(s for s in p.slots if s.id == "egress_window_schedule")
    assert slot.applicability is Applicability.NOT_REQUIRED
    assert "egress_window_schedule" not in {i.slot_id for i in handoff_items(p)}


def test_the_handoff_is_letter_portrait_not_a_plan_sheet(tmp_path):
    """
    Shape is the cheapest guard against a document being filed as something it
    is not. Every other PDF this package emits is 24x36 landscape; this one must
    be unmistakable at a glance and in a folder listing.
    """
    import fitz

    p = _project()
    path = render_handoff(p, [draft_slot(p, "zoning_tabulations")],
                          out_dir=tmp_path, name="h")
    doc = fitz.open(path)
    assert round(doc[0].rect.width) == 612
    assert round(doc[0].rect.height) == 792


def test_the_handoff_says_it_is_not_a_permit_set(tmp_path):
    import fitz

    p = _project()
    path = render_handoff(p, [], out_dir=tmp_path, name="h2")
    text = " ".join(pg.get_text() for pg in fitz.open(path)).lower()
    assert "not a permit set" in text
    assert "may be submitted" in text


def test_the_handoff_carries_no_building_geometry(tmp_path):
    """
    A handoff with suggestive linework invites a designer to trace it, which
    carries the builder's assumptions into a sheet that will be sealed.

    Two checks, and it is worth being precise about what each proves. No images
    is exact. The geometry check is structural: `handoff.py` must not reach for
    the plan-drawing primitives in `render.py`. That is stronger than inspecting
    the output, because the page legitimately contains vector chrome — a header
    band, heading rules — and any output-side assertion would either fight the
    layout or be so loose it proved nothing.
    """
    import fitz

    from app.builder import handoff as handoff_module

    p = _project()
    path = render_handoff(p, [draft_slot(p, "site_plot_plan")],
                          out_dir=tmp_path, name="h3")
    for page in fitz.open(path):
        assert not page.get_images(), "handoff must contain no images"

    source = (
        __import__("pathlib").Path(handoff_module.__file__).read_text()
    )
    for primitive in ("_draw_plan_grid", "sheet_site_plan", "sheet_floor_plan",
                      "sheet_elevations", "from .render import"):
        assert primitive not in source, (
            f"handoff.py reaches for {primitive!r} — it renders text and layout "
            f"chrome only, never plan geometry"
        )


def test_the_handoff_flags_a_schematic_draft_as_untraceable(tmp_path):
    import fitz

    p = _project()
    path = render_handoff(p, [draft_slot(p, "site_plot_plan")],
                          out_dir=tmp_path, name="h4")
    text = " ".join(pg.get_text() for pg in fitz.open(path)).lower()
    assert "schematic only" in text
    assert "do not" in text and "trace" in text
