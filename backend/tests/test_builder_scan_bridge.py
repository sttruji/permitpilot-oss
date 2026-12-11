"""
What the applicant told the builder has to reach the scan they paid for.

The defect
----------
`_builder_conditions` opened with:

    project_id = getattr(review, "builder_project_id", None)
    if not project_id:
        return {}

The default was written to mean "this review did not come from a project". But
the pipeline is handed a `ReviewRecord` — a hand-written property mirror of the
`Review` row — and `builder_project_id` was added to the table and never added
to the mirror. So the default meant "wrong object type", on EVERY builder scan,
silently, for as long as the bridge has existed.

Review a40857d8 is the receipt. The applicant stated, in the chat, and the
project row still holds all four as `False` with `source: user`:

    in_historic_district              False
    in_or_near_floodplain             False
    does_cellar_work                  False
    changes_certificate_of_occupancy  False

and the 22/100 report they were charged for raised Landmarks Preservation
approval, Flood-Resistant Construction documentation and Certificate of
Occupancy documentation as missing critical documents. The scanner had fallen
back to reading the drawings, where the sheet note "NO HISTORIC DISTRICT OR
INDIVIDUAL LANDMARK PER OWNER" contains every word it looks for.

A mention is not a presence; a name inside a denial is not the thing named; and
`getattr` with a default is how a type error puts on the costume of an absent
value.

The second half
---------------
The same bridge now carries document associations. A person attached their
drawing set to the Structural Plans requirement and confirmed it; the report
said Structural Plans were missing. Testimony settles PRESENCE. It does not
settle adequacy, which is why tier 0 returns "present" and touches nothing the
drawing-reading agents do.
"""

import pytest
import sqlalchemy as sa

from app.agents.missing_document import _condition, _deterministic_check
from app.models.review import Review
from app.services.review_store import ReviewRecord


# ── the root cause ────────────────────────────────────────────────────────────

def test_review_record_mirrors_every_column():
    """
    A hand-maintained mirror stays a mirror only while somebody remembers.

    This is the assertion that turns "we forgot a property" from a silent wrong
    answer into a failing test. Every column on the table must be readable off
    the record, because the pipeline reads the record and the pipeline cannot
    tell the difference between a column that is NULL and one that does not
    exist here.
    """
    columns = {c.key for c in sa.inspect(Review).columns}
    missing = [
        name for name in sorted(columns)
        if not hasattr(ReviewRecord, name)
    ]
    assert not missing, (
        f"ReviewRecord does not expose {missing}. Every reader of these "
        f"columns goes through the record, and a missing property reads as a "
        f"missing VALUE — which is how builder_project_id disabled the entire "
        f"intake bridge without a single error."
    )


def test_builder_project_id_is_readable_off_the_record():
    """The specific column, named, so the failure says what broke."""
    assert hasattr(ReviewRecord, "builder_project_id")


def test_the_worker_reads_the_attribute_rather_than_getattr_defaulting_it():
    """
    Pin the shape, not just the symptom.

    Re-adding `getattr(review, "builder_project_id", None)` would pass every
    other test in this file — the property exists now, so getattr finds it —
    and would silently restore the failure the day somebody renames the column
    or hands this a different object.
    """
    import inspect

    from app.workers import tasks

    source = inspect.getsource(tasks._builder_conditions)
    assert 'getattr(review, "builder_project_id"' not in source, (
        "read review.builder_project_id directly — a getattr default turns a "
        "wrong object type into an absent value"
    )


# ── conditions: stated beats derived ──────────────────────────────────────────

NYC_NEGATIONS = (
    "nyc_landmark_or_historic",
    "nyc_flood_zone",
    "nyc_cellar_conflict",
    "nyc_co_change",
)


@pytest.mark.parametrize("key", NYC_NEGATIONS)
def test_a_stated_no_survives_a_drawing_that_says_the_word(key):
    """
    The exact collision from review a40857d8: the intake says no, the sheet
    note contains the word, and the corpus reader had the last say.
    """
    state = {
        "builder_conditions": {key: False},
        key: True,  # what nyc_review derived from "…PER OWNER" sheet notes
    }
    assert _condition(state, key) is False


@pytest.mark.parametrize("key", NYC_NEGATIONS)
def test_an_unanswered_condition_still_falls_through_to_the_packet(key):
    """
    Absent is not False. A homeowner who was never asked must not have their
    silence recorded as a denial — the scanner's own reading is the right
    answer there, and it is the only answer for an uploaded packet.
    """
    state = {"builder_conditions": {}, key: True}
    assert _condition(state, key) is True


def test_a_stated_yes_also_wins():
    """The precedence is about who said it, not about which way the answer went."""
    state = {"builder_conditions": {"nyc_flood_zone": True}, "nyc_flood_zone": False}
    assert _condition(state, "nyc_flood_zone") is True


# ── documents: testimony settles presence ─────────────────────────────────────

ITEM = {
    "id": "structural_plans_details",
    "aliases": ["structural plans", "foundation plan"],
    "plan_sheet": True,
}


def test_a_confirmed_association_marks_the_document_present():
    result = _deterministic_check(
        ITEM, detected_forms=[], all_pages=[], corpus="",
        stated_documents={"structural_plans_details": ["rear_addition.pdf"]},
    )
    assert result["status"] == "present"
    assert result["tier"] == "stated_by_applicant"
    assert "rear_addition.pdf" in result["evidence"]


def test_the_evidence_says_who_said_it():
    """
    A reader has to be able to tell a person's word from the classifier's
    guess. "Applicant identified X as this document" is auditable; "present"
    with no attribution is not.
    """
    result = _deterministic_check(
        ITEM, detected_forms=[], all_pages=[], corpus="",
        stated_documents={"structural_plans_details": ["a.pdf"]},
    )
    assert "Applicant identified" in result["evidence"]


def test_an_association_for_another_slot_does_not_leak():
    """One sheet covering the site plan says nothing about the structural set."""
    result = _deterministic_check(
        ITEM, detected_forms=[], all_pages=[], corpus="",
        stated_documents={"site_survey": ["survey.pdf"]},
    )
    assert result["status"] != "present" or result["tier"] != "stated_by_applicant"


def test_no_stated_documents_leaves_the_old_behaviour_exactly():
    """
    An uploaded packet has no intake. Tier 0 has to be invisible there, or this
    change would have altered every scan that never went near the builder.
    """
    without = _deterministic_check(ITEM, [], [], "", stated_documents=None)
    empty = _deterministic_check(ITEM, [], [], "", stated_documents={})
    assert without == empty
    assert without["tier"] != "stated_by_applicant"


def test_tier_zero_outranks_the_classifier_disagreeing():
    """
    The whole point. The pages classify as something else entirely and the
    corpus has none of the aliases — and the person still gets to be right
    about what they attached.
    """
    pages = [{"sheet_type": "cover_page", "sheet_types": ["cover_page"],
              "filename": "set.pdf", "page_number": 1}]
    result = _deterministic_check(
        ITEM, detected_forms=[], all_pages=pages, corpus="nothing relevant here",
        stated_documents={"structural_plans_details": ["set.pdf"]},
    )
    assert result["status"] == "present"


# ── the report has to say what was found ──────────────────────────────────────

def test_the_packet_summary_lists_every_type_on_a_shared_sheet():
    """
    The matching read `sheet_types`; the line reporting what was found read
    `sheet_type`. So an Austin sheet the builder had correctly read as floor
    plan + site plan + elevations was summarised to the applicant as
    "site_plan, cover_page" — the two halves of one report disagreeing, with
    the wrong half the one on screen.
    """
    from app.agents.report_generation import _unique_sheet_types

    pages = [
        {"sheet_type": "site_plan",
         "sheet_types": ["site_plan", "floor_plan", "elevation"]},
        {"sheet_type": "cover_page", "sheet_types": ["cover_page"]},
    ]
    found = _unique_sheet_types(pages)
    assert set(found) == {"site_plan", "floor_plan", "elevation", "cover_page"}


def test_an_unreadable_page_is_still_reported_as_unknown():
    from app.agents.report_generation import _unique_sheet_types

    assert _unique_sheet_types([{"sheet_type": "unknown", "sheet_types": []}]) == [
        "unknown"
    ]


def test_unknown_is_dropped_when_the_page_also_carries_real_types():
    """A page with a readable drawing on it is not an unknown page."""
    from app.agents.report_generation import _unique_sheet_types

    found = _unique_sheet_types(
        [{"sheet_type": "unknown", "sheet_types": ["floor_plan"]}]
    )
    assert found == ["floor_plan"]
