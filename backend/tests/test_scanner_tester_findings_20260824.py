"""
Scanner misreadings found by an outside tester, 2026-08-24.

The packet was a single raster sheet — no extractable text at all, so every
word reached the pipeline through OCR. It visibly contained existing and
proposed floor plans, a scaled site plan with setbacks, a foundation detail,
and an unchanged Bedroom 2. The scan reported the site plan MISSING, the permit
application PRESENT, and an egress violation against the bedroom nobody is
touching.

Three different mechanisms, one shared shape: **a word is not a claim, and a
mention is not a presence.** Same family as the extraction inversions in the
builder, in a different subsystem.
"""

import pytest

from app.agents.addition_agent import _BEDROOM_SIGNALS, _mentions_new_room
from app.agents.tools.checklist_tools import match_by_aliases, match_by_sheet_type

#: The threshold `missing_document` uses to turn a tier-3 hit into "present".
PRESENT_AT = 0.60

APPLICATION_ALIASES = [
    "permit application",
    "building permit application",
    "residential permit application",
    "new construction or addition",
    "ab+c application",
]


# ── Tier 3: a mention is not a presence ──────────────────────────────────────


def test_a_drawing_that_names_the_application_is_not_the_application():
    """
    The tester's finding: "Marked a Residential Permit Application present
    based on an alias match, although the uploaded file was only a drawing
    sheet."

    Two mechanisms combined. Confidence rose with the NUMBER of matching
    aliases, but a document's aliases are near-synonyms and several are
    substring-extensions of each other — "permit application" and "building
    permit application" match the same characters, so one mention scored as two
    independent pieces of evidence. And a title block naming the application is
    pointing AT it, not being it.

    Marking a required document present is the expensive direction: missing
    costs the applicant a look, present costs them an intake rejection.
    """
    corpus = (
        "sheet a-101 ... submitted with permit application ... "
        "building permit application no. ____"
    ).lower()
    result = match_by_aliases.invoke(
        {"aliases": APPLICATION_ALIASES, "corpus": corpus}
    )
    assert result["confidence"] < PRESENT_AT, result


def test_a_real_application_still_reads_as_present():
    corpus = (
        "city of austin residential permit application\n"
        "applicant name: jane smith\n"
        "this building permit application covers new construction or addition\n"
        "ab+c application submitted"
    )
    result = match_by_aliases.invoke(
        {"aliases": APPLICATION_ALIASES, "corpus": corpus}
    )
    assert result["matched"] is True
    assert result["confidence"] >= PRESENT_AT, result


@pytest.mark.parametrize(
    "corpus",
    [
        "see permit application for details",
        "refer to permit application for owner details",
        "drawings submitted with permit application",
        "building permit application no. ________",
    ],
)
def test_pointers_to_a_document_do_not_count_as_the_document(corpus):
    result = match_by_aliases.invoke(
        {"aliases": APPLICATION_ALIASES, "corpus": corpus}
    )
    assert result["confidence"] < PRESENT_AT, result


def test_repeating_a_synonym_does_not_manufacture_corroboration():
    """
    The sharper half. More aliases made a false positive MORE likely, because
    each near-synonym matching the same words added 0.10 — so the richer a
    checklist entry's vocabulary, the easier it was to falsely find.
    """
    one_place = "residential permit application"
    result = match_by_aliases.invoke(
        {"aliases": APPLICATION_ALIASES, "corpus": one_place}
    )
    # Three aliases match those characters; it is still one mention.
    assert result["distinct_mentions"] == 1, result


# ── Tier 2: one page can hold several drawings ───────────────────────────────


COMBINED_SHEET = [
    {
        "filename": "A-101.pdf",
        "page_number": 1,
        "sheet_type": "floor_plan",
        "sheet_types": ["floor_plan", "site_plan", "structural"],
        "sheet_title": "A-101 PLANS",
    }
]


@pytest.mark.parametrize(
    "checklist_id",
    ["site_plot_plan", "floor_plan_proposed", "foundation_plan"],
)
def test_every_drawing_on_a_combined_sheet_is_found(checklist_id):
    """
    The tester's finding: "Marked the Plot/Site Plan missing" on a sheet that
    visibly contained one.

    `sheet_type` was a single string, so a page was one document type. A small
    residential set routinely puts the site plan, the floor plans and a
    foundation detail on ONE sheet, and the classifier — forced to choose —
    called it a floor plan. Tier 2 then looked for a page typed `site_plan`,
    found none, and reported the site plan missing.

    That packet shape is not an edge case. It is what this product is for.
    """
    result = match_by_sheet_type.invoke(
        {"checklist_id": checklist_id, "all_pages": COMBINED_SHEET}
    )
    assert result["matched"] is True, result


def test_a_drawing_that_is_not_on_the_sheet_is_still_missing():
    """The fix must not make everything present."""
    result = match_by_sheet_type.invoke(
        {"checklist_id": "exterior_elevations", "all_pages": COMBINED_SHEET}
    )
    assert result["matched"] is False


def test_a_page_classified_before_sheet_types_existed_still_matches():
    """Back-compat: stored pages carry only `sheet_type`."""
    legacy = [
        {
            "filename": "old.pdf",
            "page_number": 1,
            "sheet_type": "site_plan",
            "sheet_title": "SITE",
        }
    ]
    result = match_by_sheet_type.invoke(
        {"checklist_id": "site_plot_plan", "all_pages": legacy}
    )
    assert result["matched"] is True


# ── A room label is not a scope statement ────────────────────────────────────


def test_an_unchanged_bedroom_does_not_demand_an_egress_window():
    """
    The tester's finding: "Reported 'New bedroom without egress-window
    language', using the unchanged existing Bedroom 2 as evidence."

    `_BEDROOM_SIGNALS` was a bare `\\bbedroom\\b` over the whole packet, so
    every floor plan with a bedroom drawn on it asserted a NEW bedroom and
    demanded a CRC R310 emergency escape opening. An invented requirement costs
    the applicant a window schedule, or a designer's hour arguing it away.
    """
    corpus = (
        "existing floor plan  bedroom 2  unchanged   "
        "proposed floor plan  family room addition"
    )
    assert _mentions_new_room(corpus, _BEDROOM_SIGNALS) is not True


def test_a_bedroom_marked_new_still_demands_one():
    assert _mentions_new_room(
        "the addition includes a new bedroom and bath", _BEDROOM_SIGNALS
    ) is True


def test_the_nearest_marker_decides_which_bedroom_is_new():
    """
    A plan lists rooms one after another: "(N) BEDROOM 3  (E) BEDROOM 2 TO
    REMAIN". A fixed window around either room contains BOTH markers, so
    "existing wins" read the new bedroom as existing and "new wins" would read
    the existing one as new. Distance is what attaches a marker to its label.
    """
    both = "proposed floor plan\n(n) bedroom 3\n(e) bedroom 2 to remain"
    assert _mentions_new_room(both, _BEDROOM_SIGNALS) is True

    only_existing = "floor plan\n(e) bedroom 2  to remain\n(e) bedroom 1"
    assert _mentions_new_room(only_existing, _BEDROOM_SIGNALS) is not True


def test_a_bedroom_with_no_marker_at_all_is_unknown_not_new():
    """
    Tri-state. A plan that simply labels rooms says nothing about which are
    being added, and "unknown" is the honest answer — the same rule the
    builder's triggers follow.
    """
    assert _mentions_new_room(
        "floor plan\nbedroom 2\nbedroom 1\nkitchen", _BEDROOM_SIGNALS
    ) is None


def test_no_bedroom_anywhere_is_a_definite_no():
    assert _mentions_new_room(
        "site plan\nsetbacks and lot coverage", _BEDROOM_SIGNALS
    ) is False
