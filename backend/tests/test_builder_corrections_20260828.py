"""
A correction must not make the answer worse than the mistake it corrects.

From the 2026-08-28 tester pass. Every case here is a real message from a real
transcript, and in every one the user was being MORE careful than the product
required — naming the trade, naming the pipes, restating what had been
misheard — and was punished for it.

    NYC  "Yes. A licensed master plumber will extend the existing hot, cold,
          and waste lines to the sink's new location within the enlarged
          kitchen. No new bathroom and no fuel-gas work."
         -> "no new plumbing"

    NYC  "…only the new bathroom and fuel-gas answers are no."
         -> "adding a bathroom"

    ATX  "…the existing house is 1,296 square feet, not 1,310. The detached
          cottage itself adds exactly 640 square feet."
         -> "attached to the existing house", followed by a question about
            removing load-bearing walls

Four separate mechanisms, one shape: a word was read out of the phrase that
governs it.

  1. `\\bwaste line\\b` does not match "waste lines". Nobody lists pipes in the
     singular, so the careful answer matched nothing at all.
  2. "New bathroom" is the fact for adds_bathroom and only EVIDENCE for
     adds_plumbing. Read symmetrically, denying the evidence denied the
     conclusion.
  3. Negation was only ever read backwards. "X answers are no" puts it last.
  4. "1,310. The" was not a sentence boundary, because the splitter refused to
     break after a digit — so a "not" correcting a number reached into the
     next sentence and negated "detached".
"""

import pytest

from app.builder.conversation import _BOOLEAN_SIGNALS, _IMPLIES_ONLY, extract_facts
from app.builder.hedging import asserting_clauses, is_denied_by_tail

# ── the transcripts ───────────────────────────────────────────────────────────

NYC_PLUMBING = (
    "Yes. A licensed master plumber will extend the existing hot, cold, and "
    "waste lines to the sink's new location within the enlarged kitchen. "
    "No new bathroom and no fuel-gas work."
)

NYC_CLARIFICATION = (
    "No battery storage, no solar, no standpipe work, and no sprinkler work. "
    "For clarity, yes, new plumbing is being run for the relocated existing "
    "kitchen sink; only the new bathroom and fuel-gas answers are no."
)

ATX_AREA_CORRECTION = (
    "I still do not know about the beam or span limits; the engineer will "
    "determine whether anything falls outside the prescriptive tables. Also, "
    "I checked the appraisal sketch: the existing house is 1,296 square feet, "
    "not 1,310. The detached cottage itself adds exactly 640 square feet."
)


def test_naming_the_pipes_records_plumbing():
    """The whole message is about a plumber running pipe. It read "no plumbing"."""
    assert extract_facts(NYC_PLUMBING)["adds_plumbing"] is True


def test_the_bathroom_denial_in_the_same_message_still_lands():
    assert extract_facts(NYC_PLUMBING)["adds_bathroom"] is False


def test_enlarging_a_kitchen_is_not_adding_one():
    """
    "the sink's NEW location within the enlarged KITCHEN" — "new" governs
    "location". The kitchen is where the location is, and the user had already
    said in as many words that they are not adding or moving one.
    """
    assert "adds_kitchen" not in extract_facts(NYC_PLUMBING)


def test_a_trailing_denial_denies():
    """"only the new bathroom and fuel-gas answers are no"."""
    assert extract_facts(NYC_CLARIFICATION)["adds_bathroom"] is False


def test_the_clarification_keeps_the_thing_it_was_clarifying():
    """It said yes to plumbing. That must survive the same sentence's denial."""
    assert extract_facts(NYC_CLARIFICATION)["adds_plumbing"] is True


def test_correcting_an_area_does_not_reattach_a_detached_cottage():
    facts = extract_facts(ATX_AREA_CORRECTION)
    assert facts["is_detached"] is True
    assert facts["existing_gfa_sqft"] == 1296.0


def test_the_correction_does_not_invent_a_span_answer():
    """The same message opens with "I still do not know" and must stay unknown."""
    assert extract_facts(ATX_AREA_CORRECTION).get("exceeds_prescriptive_spans") is None


# ── the mechanisms, each on its own ───────────────────────────────────────────

def test_a_sentence_may_end_in_a_number():
    """
    The splitter refused to break after a digit, which conflated "1.5" with
    "1,310. The". A decimal point is never followed by a space.
    """
    clauses = asserting_clauses("the house is 1,296 sq ft, not 1,310. the cottage is detached")
    assert any("detached" in c and "not" not in c for c in clauses), clauses


def test_a_decimal_point_is_still_not_a_sentence_boundary():
    clauses = asserting_clauses("the setback is 5.5 feet from the line")
    assert len(clauses) == 1, clauses


@pytest.mark.parametrize(
    "clause",
    [
        "only the new bathroom and fuel-gas answers are no",
        "the bathroom question is no",
        "second story: no",
        "the answer on the cellar is no",
    ],
)
def test_trailing_denials_are_recognised(clause):
    assert is_denied_by_tail(clause)


@pytest.mark.parametrize(
    "clause",
    [
        "there is no bathroom on that floor",
        "we are adding a bathroom",
        "no new plumbing is being run",
    ],
)
def test_an_ordinary_clause_is_not_a_trailing_denial(clause):
    """
    Narrow on purpose. A mid-clause "no" is already handled by the backward
    scan, and treating every clause containing "no" as tail-denied would flip
    assertions that the existing rules read correctly.
    """
    assert not is_denied_by_tail(clause)


def test_plural_signal_phrases_match():
    """`\\bwaste line\\b` did not match "waste lines"."""
    facts = extract_facts("We are running new waste lines and vent lines.")
    assert facts["adds_plumbing"] is True


def test_a_singular_phrase_still_matches():
    assert extract_facts("We are running a new waste line.")["adds_plumbing"] is True


# ── the invariant behind the proxy rule ───────────────────────────────────────

def test_shared_positives_are_implication_only():
    """
    A phrase that is a positive for two facts IS the fact for at most one of
    them. Everywhere else it is testimony about a neighbour, and testimony does
    not run backwards — "no new bathroom" denies the bathroom and says nothing
    about whether a kitchen sink is being moved.

    This is the general rule; `adds_plumbing`/`adds_bathroom` is the instance
    that shipped. Any future pair inherits the check.
    """
    owners: dict[str, list[str]] = {}
    for key, positives, _ in _BOOLEAN_SIGNALS:
        for phrase in positives:
            owners.setdefault(phrase, []).append(key)

    problems = []
    for phrase, keys in sorted(owners.items()):
        if len(keys) < 2:
            continue
        direct = [k for k in keys if phrase not in _IMPLIES_ONLY.get(k, ())]
        if len(direct) > 1:
            problems.append(f"{phrase!r} is a direct positive for {direct}")
    assert not problems, (
        "shared positives must be implication-only for all but one fact:\n  "
        + "\n  ".join(problems)
    )


def test_a_negated_proxy_does_not_deny_the_fact_it_implies():
    """The mechanism, stated on its own so a rename cannot quietly drop it."""
    assert extract_facts("No new bathroom.").get("adds_plumbing") is None
    assert extract_facts("No new bathroom.")["adds_bathroom"] is False


def test_a_negated_direct_positive_still_denies():
    """The proxy rule must not have disarmed real denials."""
    assert extract_facts("We are not adding any new plumbing.")["adds_plumbing"] is False
    assert extract_facts(
        "We are not adding or relocating water, drain, waste, vent, or gas piping."
    )["adds_plumbing"] is False


def test_an_asserted_proxy_still_asserts():
    """A new bathroom does need plumbing. That direction was never wrong."""
    assert extract_facts("We're adding a new bathroom.")["adds_plumbing"] is True


# ── the added area, said plainly, twice rejected ───────────────────────────────
#
# Both testers opened by describing the thing they are building and its size,
# in one sentence, with a comma between them. Both were told the number "did
# not land". Both had to restate it in a short sentence of its own before it
# was accepted. "Exactly 140 square feet" is not an ambiguous statement.

NYC_OPENING = (
    "Hi. We own 72-18 Example Terrace in Queens, New York 11375. It is a "
    "detached two-story one-family house built in 1948 on a 2,500 square-foot "
    "lot. The tax record says the house is about 1,650 square feet. We want a "
    "one-story 10-by-14-foot rear bump-out, exactly 140 square feet, to "
    "enlarge the existing kitchen and family room."
)

ATX_OPENING = (
    "Hi, my wife and I own 2604 Example Hollow in Austin, 78745. The tax card "
    "says the lot is about 7,800 square feet and the house is around 1,310 "
    "square feet, built in '72. We want a detached backyard cottage for my "
    "mother, roughly 20 by 32 feet, about 640 square feet, with one bedroom, "
    "one accessible full bathroom, a kitchenette, laundry, and living room."
)


def test_the_nyc_opening_states_its_added_area():
    assert extract_facts(NYC_OPENING)["added_gfa_sqft"] == 140.0


def test_the_austin_opening_states_its_added_area():
    assert extract_facts(ATX_OPENING)["added_gfa_sqft"] == 640.0


def test_a_hyphenated_unit_is_a_unit():
    """"a 2,500 square-foot lot" read as no unit at all."""
    assert extract_facts(NYC_OPENING)["lot_area_sqft"] == 2500.0


def test_exactly_is_allowed_where_about_is():
    """
    The hedge list tolerated every word for uncertainty and none for
    certainty, so the more precise phrasing was the one that failed.
    """
    assert extract_facts("The addition adds exactly 140 square feet.")[
        "added_gfa_sqft"
    ] == 140.0
    assert extract_facts("The addition adds about 140 square feet.")[
        "added_gfa_sqft"
    ] == 140.0


def test_an_appositive_size_does_not_reach_past_another_areas_noun():
    """
    The gap between a structure and its size may hold dimensions and asides.
    It may not step over the lot — that number belongs to the lot.
    """
    facts = extract_facts("The cottage sits on a lot, about 7,800 square feet.")
    assert facts.get("added_gfa_sqft") is None


def test_an_appositive_does_not_cross_a_sentence():
    """
    "…a new cottage. 7,800 square feet." is two sentences and the second one
    is not an apposition on the first.
    """
    facts = extract_facts("We are adding a cottage. The lot is 7,800 square feet.")
    assert facts.get("added_gfa_sqft") is None
    assert facts["lot_area_sqft"] == 7800.0
