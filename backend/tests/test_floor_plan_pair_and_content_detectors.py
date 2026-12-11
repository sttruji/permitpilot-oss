"""
The existing/proposed floor plan split, and the two content detectors.

All three fixes share a shape: **the item was present, so nothing fired.** The
pipeline was good at "is this document here" and blind to "is it the right
document, expressed the right way."

  * One checklist slot covered a document *pair*, so dropping the
    existing-conditions plan still matched "floor plan" off the proposed sheet.
  * The FAR check fired when the tabulation was absent and said nothing when it
    was present and written the way the city's own form invites.
  * Nothing checked whether a revised plot plan still carried a stale Austin
    Water stamp.

The alias sets below were chosen against real plan sets rather than invented,
and the tests that matter most here are the negative ones — a detector that
flags a correct packet sends a customer to redraw a sheet that was already
right, which is the more expensive failure.
"""

from __future__ import annotations

import pytest
import yaml

from app.agents import austin_review
from app.agents.tools.checklist_tools import PLAN_SHEET_TYPE_MAP, checklist_path_for

SPLIT_CHECKLISTS = [
    ("austin", "addition"),
    ("austin", "garage_conversion"),
    ("austin", "kitchen_remodel"),
    ("san_jose", "addition"),
    ("san_jose", "garage_conversion"),
    ("san_jose", "kitchen_remodel"),
]


def _docs(jurisdiction: str, permit_type: str) -> list[dict]:
    path = checklist_path_for(jurisdiction, permit_type)
    return yaml.safe_load(path.read_text())["documents"]


def _state(text: str, permit_type: str = "addition") -> dict:
    return {
        "all_pages": [{
            "filename": "p.pdf", "page_number": 1, "sheet_type": "unknown",
            "text": text, "sheet_title": "", "form_number": None,
        }],
        "jurisdiction": "austin",
        "classified_permit_type": permit_type,
        "sheet_index": [],
    }


def _titles(text: str, permit_type: str = "addition") -> list[str]:
    return [f["title"] for f in austin_review.run(_state(text, permit_type))["findings"]]


# ── The split ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("jurisdiction,permit_type", SPLIT_CHECKLISTS)
def test_existing_and_proposed_are_separate_checklist_items(jurisdiction, permit_type):
    """
    One slot covering two deliverables can only ever answer "at least one of
    these is here". Dropping the existing-conditions plan scored as complete
    until these were split on 2026-08-17.
    """
    ids = {d["id"] for d in _docs(jurisdiction, permit_type)}
    assert "floor_plan_proposed" in ids
    assert "floor_plan_existing_conditions" in ids


@pytest.mark.parametrize("jurisdiction,permit_type", SPLIT_CHECKLISTS)
def test_the_combined_slot_is_gone(jurisdiction, permit_type):
    ids = {d["id"] for d in _docs(jurisdiction, permit_type)}
    assert not any("existing_proposed" in i for i in ids)


@pytest.mark.parametrize("jurisdiction,permit_type", SPLIT_CHECKLISTS)
def test_both_halves_are_required_and_critical(jurisdiction, permit_type):
    """
    Every checklist carrying this pair is for a permit type that modifies an
    existing structure — addition, garage conversion, remodel. The permit type
    IS the condition, so neither half needs a conditional. ADU and new-build
    checklists use a different slot id entirely and are untouched.
    """
    docs = {d["id"]: d for d in _docs(jurisdiction, permit_type)}
    for slot in ("floor_plan_proposed", "floor_plan_existing_conditions"):
        assert docs[slot]["required"] == "always"
        assert docs[slot]["severity"] == "critical"


@pytest.mark.parametrize("jurisdiction,permit_type", SPLIT_CHECKLISTS)
def test_existing_aliases_match_how_real_drawings_mark_existing_work(
    jurisdiction, permit_type
):
    """
    Real plan sets almost never title a sheet "Floor Plan — Existing". They
    carry the distinction in a demolition sheet or a wall legend. Verified
    against austin_addition_garage_apartment_plan_set ("demolition floor
    plans", "existing wall", "to be demolished"), garage_conv_southgate
    ("(E) WALL"), and austin_renovation_tree_ae_packet ("demo plan").
    """
    docs = {d["id"]: d for d in _docs(jurisdiction, permit_type)}
    aliases = {a.lower() for a in docs["floor_plan_existing_conditions"]["aliases"]}
    assert {"demolition plan", "demo plan", "existing wall"} <= aliases


@pytest.mark.parametrize("jurisdiction,permit_type", SPLIT_CHECKLISTS)
def test_existing_and_proposed_is_not_an_alias(jurisdiction, permit_type):
    """
    Regression on an alias that was tempting and wrong. The phrase "existing
    and proposed" appears in the general notes of new-construction ADU sets
    that have no existing-conditions plan at all — both Riverside ADU fixtures
    match it — so it identifies nothing.
    """
    docs = {d["id"]: d for d in _docs(jurisdiction, permit_type)}
    aliases = {a.lower() for a in docs["floor_plan_existing_conditions"]["aliases"]}
    assert "existing and proposed" not in aliases


def test_adu_checklists_were_not_given_an_existing_conditions_slot():
    """
    A detached new ADU has nothing existing to draw. Demanding an
    existing-conditions plan there would be a requirement invented out of a
    refactor.
    """
    for jurisdiction in ("austin", "san_jose"):
        ids = {d["id"] for d in _docs(jurisdiction, "adu")}
        assert "floor_plan_existing_conditions" not in ids


def test_both_halves_map_to_a_sheet_type_for_tier_two():
    assert PLAN_SHEET_TYPE_MAP["floor_plan_proposed"] == ["floor_plan"]
    assert PLAN_SHEET_TYPE_MAP["floor_plan_existing_conditions"] == ["floor_plan"]


# ── FAR present but expressed wrong ──────────────────────────────────────────

_FAR_TITLE = "FAR tabulation is present but expressed the wrong way"


def test_far_reported_per_building_is_flagged():
    titles = _titles(
        "Zoning tabulations. Floor to area ratio: 3,140 sq ft, reported per "
        "building. Building coverage 2,100 sq ft. Impervious cover 3,000 sq ft."
    )
    assert _FAR_TITLE in titles


def test_a_multi_unit_far_without_a_percentage_is_flagged():
    """
    The verbatim correction from BOA case C15-2026-0005: on a HOME project the
    FAR goes in as a percentage, per unit.
    """
    titles = _titles(
        "Two-unit HOME project. Gross floor area 3,140 sq ft. "
        "Building coverage and impervious cover shown."
    )
    assert _FAR_TITLE in titles


def test_a_correct_single_unit_tabulation_is_not_flagged():
    titles = _titles(
        "Zoning tabulations. Floor to area ratio (per unit): 31.1% of lot area. "
        "Building coverage 28.4%. Impervious cover 40.5%. Subchapter F applies."
    )
    assert _FAR_TITLE not in titles


def test_a_correct_multi_unit_home_tabulation_is_not_flagged():
    titles = _titles(
        "Two-unit HOME project. Floor to area ratio per dwelling unit: 27.5% "
        "of lot size. FAR limit 55% of lot area under the HOME ordinance."
    )
    assert _FAR_TITLE not in titles


def test_total_building_area_on_a_city_form_is_not_flagged():
    """
    Regression. "TOTAL BUILDING AREA (total a through i)" is a field label on
    the City of Austin application for summing floor areas, not a declaration
    that FAR was reported per building. The first draft of the signal list
    included it and tripped on the city's own blank form.
    """
    titles = _titles(
        "Total building area (total a through i). Total building coverage "
        "(sq ft): % of lot size: impervious cover information."
    )
    assert _FAR_TITLE not in titles


def test_the_far_expression_check_needs_a_tabulation_to_examine():
    """When no tabulation exists at all, the ABSENT finding is the right one."""
    titles = _titles("Site plan and elevations only. No zoning math shown.")
    assert _FAR_TITLE not in titles
    assert "No FAR / impervious cover tabulation" in titles


# ── Stale Austin Water stamp ─────────────────────────────────────────────────

_STAMP_TITLE = "Plot plan may have been revised after the Austin Water stamp"


def test_a_revised_plot_plan_with_a_water_stamp_is_flagged():
    titles = _titles(
        "Austin Water plot plan review stamp: 2026-01-19. "
        "Plan revised 2026-08-05 — addition footprint enlarged."
    )
    assert _STAMP_TITLE in titles


def test_a_stamped_plan_with_no_revision_is_not_flagged():
    titles = _titles(
        "Austin Water plot plan review stamp: 2026-08-03. "
        "Plot plan as stamped. No revisions since review."
    )
    assert _STAMP_TITLE not in titles


def test_a_revision_block_with_no_water_stamp_is_not_flagged():
    """
    A revision block is normal on any drawing. It is the pair — a stamp AND a
    later revision — that is the problem, so neither signal fires alone.
    """
    titles = _titles("Revision 1: window schedule updated. Rev. date 2026-07-02.")
    assert _STAMP_TITLE not in titles
