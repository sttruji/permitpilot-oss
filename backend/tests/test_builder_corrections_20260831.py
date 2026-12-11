"""
The 2026-08-31 tester pass: a garage conversion in each launch city.

Three defects, each a different way of reading a word out of the phrase that
governs it — the same family as the 08-28 pass, one clause-shape further out.

  1. "That correction does not change the attached garage or the
     264-square-foot conversion."
     -> "a detached, free-standing structure"

     The negator governs "change". "Attached" is a property of the object being
     left alone, and the speaker is CONFIRMING it. Read as a denial it inverts,
     so an attached partial garage conversion became detached — in the sentence
     where the applicant said the opposite, and had already said it once.

  2. "…no change of use, occupancy, egress, story count, or cellar work."
     -> the builder then asked whether this was a second-storey addition.

     List-negation carry already produced the clause "no story count"; nothing
     in the signal table matched it. The first attempt at this added "story
     count" as a bare negative, which was worse: negation is symmetric, so "no
     story count" read as a NEGATED negative — an assertion — and the sentence
     denying a storey change recorded one. The denial has to be inside the
     phrase.

  3. The NYC summary opened "Five critical items are currently missing:" and
     then named four, on a report whose header said seven. Three numbers for
     one fact. The model was shown a list capped at five and read the cap as
     the total.
"""

import pytest

from app.agents.report_generation import _counts_findings
from app.builder.conversation import extract_facts
from app.builder.hedging import is_negated

# ── 1. a denied CHANGE preserves the property ─────────────────────────────────

ATX_CORRECTION = (
    "No. The city flood map puts the whole lot outside the floodplain and more "
    "than 100 feet from its boundary; the nearest creek is about 900 feet away. "
    "Also, I need to correct one number: the existing house is 1,438 square "
    "feet, not 1,450. That correction does not change the attached garage or "
    "the 264-square-foot conversion."
)


def test_correcting_an_area_does_not_detach_an_attached_garage():
    facts = extract_facts(ATX_CORRECTION)
    assert facts["is_detached"] is False
    assert facts["existing_gfa_sqft"] == 1438.0


def test_the_rest_of_that_message_still_lands():
    """The correction is one clause of five. The others must be unaffected."""
    facts = extract_facts(ATX_CORRECTION)
    assert facts["in_or_near_floodplain"] is False
    assert facts["within_100ft_of_creek"] is False


def test_a_denied_change_preserves_a_detached_structure_too():
    """
    The rule is about the verb, not about which answer it protects. Whatever
    the property was, "does not change it" leaves it there.
    """
    assert extract_facts(
        "The correction does not change the detached cottage."
    )["is_detached"] is True


@pytest.mark.parametrize(
    "text,key,expected",
    [
        # Creation and scope verbs must still carry the denial — these are the
        # denials the negation rule exists for, and they put their verb between
        # the negator and the phrase exactly like "change" does.
        ("We are not adding any new plumbing.", "adds_plumbing", False),
        ("We are not moving the kitchen.", "adds_kitchen", False),
        ("We are not adding a bathroom.", "adds_bathroom", False),
        ("We are not removing a load-bearing wall.", "removes_load_bearing_wall", False),
    ],
)
def test_denials_of_creation_verbs_still_deny(text, key, expected):
    assert extract_facts(text).get(key) is expected


@pytest.mark.parametrize(
    "clause,phrase",
    [
        ("that correction does not change the attached garage", "attached"),
        ("this does not alter the detached cottage", "detached"),
        ("it will not affect the attached garage", "attached"),
        ("that does not modify the second story", "second story"),
    ],
)
def test_a_preserving_verb_blocks_the_negator(clause, phrase):
    assert not is_negated(clause, clause.index(phrase))


@pytest.mark.parametrize(
    "clause,phrase",
    [
        ("we are not adding a second story", "second story"),
        ("there is no second story", "second story"),
        ("we are not building a detached cottage", "detached"),
    ],
)
def test_an_ordinary_negator_still_governs(clause, phrase):
    assert is_negated(clause, clause.index(phrase))


# ── 2. denying a storey change ────────────────────────────────────────────────

NYC_OPENING_TAIL = (
    "This is not a bedroom, not a kitchen, not a second dwelling unit, not a "
    "rental, and there is no change of use, occupancy, egress, story count, or "
    "cellar work."
)


def test_no_change_to_story_count_answers_the_second_storey_question():
    assert extract_facts(NYC_OPENING_TAIL)["adds_second_story"] is False


def test_the_neighbours_in_that_list_still_land():
    facts = extract_facts(NYC_OPENING_TAIL)
    assert facts["changes_certificate_of_occupancy"] is False
    assert facts["does_cellar_work"] is False


@pytest.mark.parametrize(
    "text,expected",
    [
        ("There is no second-story addition and no story-count change.", False),
        ("It keeps the same number of stories.", False),
        ("It will be single story.", False),
        # The positives must survive: this is the phrasing somebody actually
        # uses to describe a storey they ARE adding.
        ("We are adding a second story over the garage.", True),
        ("A vertical addition over the existing footprint.", True),
        # A description of the existing house is not a claim about the scope.
        ("It is a detached two-story one-family house built in 1952.", None),
    ],
)
def test_storey_phrasings(text, expected):
    assert extract_facts(text).get("adds_second_story") is expected


# ── 3. the summary must not count what it cannot count ────────────────────────

@pytest.mark.parametrize(
    "text",
    [
        "Five critical items are currently missing: a Registered Design "
        "Professional must be identified.",
        "Three blockers remain.",
        "There are 7 missing documents.",
        "Two of the deficiencies are structural.",
        "The packet has four critical issues.",
    ],
)
def test_a_stated_count_is_caught(text):
    assert _counts_findings(text)


@pytest.mark.parametrize(
    "text",
    [
        # The score is a number and belongs there.
        "Your packet is at Low Readiness (42/100) and requires revisions.",
        # So are areas.
        "The conversion adds 240 sq ft on a 3,000 sq ft lot.",
        # So are code sections and review counts.
        "Section 25-8-621 governs tree removal.",
        "Austin runs up to 11 parallel reviews on one application.",
        # And naming the issues, which is what it is supposed to do instead.
        "Engage a Registered Design Professional to prepare sealed drawings "
        "and file the DOB NOW job filing.",
    ],
)
def test_legitimate_numbers_are_not_caught(text):
    """
    Narrow on purpose. A rule that fired on every number would fire on every
    summary — the score is in the first sentence by instruction.
    """
    assert _counts_findings(text) is None
