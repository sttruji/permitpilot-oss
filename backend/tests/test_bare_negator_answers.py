"""
"No, city sewer." recorded septic. A denial that inverted into an assertion.

Found 2026-09-24 while adding Austin's solar and electrical types, by sweeping
every negative phrase of every boolean fact through the sentence a person
actually types when answering a yes/no question: a bare "No", a comma, and
then what IS the case.

Sixty-nine phrases across fourteen facts inverted. Six of them had shipped:

    "No, city sewer."        -> on_septic_system    = True
    "No, single story."      -> adds_second_story   = True
    "No, non-structural."    -> removes_load_bearing_wall = True
    "No, sink stays."        -> adds_plumbing       = True
    "No, garage door stays." -> closes_garage_door_opening = True
    "No, vacant during construction." -> occupied_during_construction = True

The mechanism
-------------
`carry_list_negation` re-attaches a list's leading negator to its items, so
"no driveway, sidewalk or curb work" denies the sidewalk too. It rebuilds the
tail item as "no sidewalk", which is how the literal negative phrase gets
matched — and that is load-bearing: the NYC opening tail denies a storey change
only because "story count" is rebuilt into "no story count".

Applied to "No, deck only." the same carry produced "no deck only". A negated
NEGATIVE is an assertion — correctly, for "not on city sewer" — so the sentence
denying a pool asserted one.

The fix is not in the join or in the negation window. It is that a clause
consisting of NOTHING BUT a denial is a person answering a question, not the
head of a list. A real list head carries content of its own.

This file is the sweep, kept as a test so the class cannot come back one
phrase at a time.
"""

from __future__ import annotations

import pytest

from app.builder.conversation import _BOOLEAN_SIGNALS, extract_facts
from app.builder.hedging import asserting_clauses


def _negative_phrases():
    for key, _positives, negatives in _BOOLEAN_SIGNALS:
        for phrase in negatives:
            yield key, phrase


ALL_NEGATIVES = sorted(set(_negative_phrases()))


def test_there_are_negatives_to_sweep():
    """A guard on the guard: the sweep below passes vacuously on an empty list."""
    assert len(ALL_NEGATIVES) > 100


@pytest.mark.parametrize("key,phrase", ALL_NEGATIVES)
def test_a_bare_no_before_a_negative_never_asserts_the_fact(key, phrase):
    """
    The sweep. Every negative phrase of every fact, after a bare "No,".

    The assertion is `is not True` rather than `is False`: some phrases are
    proximity or measurement signals that legitimately stay open. What none of
    them may do is come back TRUE, because the sentence denies the fact twice.
    """
    assert extract_facts(f"No, {phrase}.").get(key) is not True


@pytest.mark.parametrize(
    "text,key",
    [
        ("No, city sewer.", "on_septic_system"),
        ("No, single story.", "adds_second_story"),
        ("No, non-structural.", "removes_load_bearing_wall"),
        ("No, deck only.", "pool_in_scope"),
        ("No, customer side.", "utility_side_work"),
        ("No, roof mount.", "is_ground_mount_or_bipv"),
    ],
)
def test_the_answer_lands_as_a_denial_not_as_silence(text, key):
    """
    Not merely "not True" — these have to actually answer the question.

    Leaving them unresolved would be safe and useless: the builder would ask
    again, having been told.
    """
    assert extract_facts(text).get(key) is False


def test_a_bare_negator_is_not_a_list_head():
    """The mechanism, stated on its own so a rename cannot quietly drop it."""
    assert "no deck only" not in asserting_clauses("no, deck only.")


# ── what must keep working ───────────────────────────────────────────────────


NYC_OPENING_TAIL = (
    "This is not a bedroom, not a kitchen, not a second dwelling unit, not a "
    "rental, and there is no change of use, occupancy, egress, story count, or "
    "cellar work."
)


def test_a_real_list_head_still_carries():
    """
    The carry is load-bearing and must survive the fix.

    "story count" is a bare list item. It denies a storey change only because
    the head is rebuilt onto it as "no story count" — so a fix that stopped
    carrying altogether would trade this bug for the one it was written for.
    """
    assert "no story count" in asserting_clauses(NYC_OPENING_TAIL.lower())
    assert extract_facts(NYC_OPENING_TAIL)["adds_second_story"] is False


def test_the_neighbours_in_that_list_still_land():
    facts = extract_facts(NYC_OPENING_TAIL)
    assert facts["changes_certificate_of_occupancy"] is False
    assert facts["does_cellar_work"] is False


def test_a_negator_adjacent_to_a_negative_still_inverts_it():
    """
    The behaviour that makes this subtle: a negated negative IS an assertion.

    "not on city sewer" means they are on septic, and that has to keep
    working — it is the reason the carry could not simply be switched off.
    """
    assert extract_facts(
        "We're on septic out here, not on city sewer."
    )["on_septic_system"] is True


def test_the_list_denial_that_started_the_carry_still_works():
    assert extract_facts(
        "No driveway, sidewalk or curb work."
    )["driveway_or_rowwork"] is False
