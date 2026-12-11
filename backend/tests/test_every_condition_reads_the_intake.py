"""
Every condition flag reaches `evaluate_condition` through the intake, or none
of them mean anything.

`_condition()` exists so that what an applicant STATED outranks what a keyword
scan inferred from their drawings. It was applied to the `atx_*` and `nyc_*`
families and to nothing else — so the shared families were still read straight
off the flat state, and the builder's answer never arrived.

What that cost, from the 2026-09-01 pass: an Austin applicant typed "the
addition does not create a new bedroom". The builder struck the Egress Window
Schedule off the packet, correctly. Both the light and the deep scan then
scored it as a missing HIGH-risk document, because `add_new_bedroom` was read
with `state.get` and the review agent's corpus guess won.

`CONDITION_RESOLVERS` already resolved `add_new_bedroom` and seeded it. The
plumbing was there; one family of reads was not wired to it.
"""

import inspect
import re

import pytest

from app.agents import missing_document
from app.agents.tools.checklist_tools import evaluate_condition

SOURCE = inspect.getsource(missing_document.run)

#: Every keyword `evaluate_condition` accepts, minus the ones that are not
#: applicant-answerable facts.
NOT_A_CONDITION = {"condition", "classified_permit_type", "corpus", "jurisdiction"}
CONDITION_KWARGS = sorted(
    name for name in inspect.signature(evaluate_condition).parameters
    if name not in NOT_A_CONDITION
)


def test_there_are_condition_kwargs_to_check():
    assert len(CONDITION_KWARGS) > 30


@pytest.mark.parametrize("name", CONDITION_KWARGS)
def test_no_condition_flag_is_read_straight_off_the_state(name):
    """
    `state.get("<flag>")` bypasses the intake. The whole point of
    `builder_conditions` is that it is consulted first, and a read that skips
    it is indistinguishable from one that does not — until an applicant is
    charged for a report that contradicts the answers they gave.
    """
    assert f'state.get("{name}")' not in SOURCE, (
        f"{name} is read with state.get, so what the applicant stated about it "
        f"cannot reach evaluate_condition. Use _condition(state, ...)."
    )


@pytest.mark.parametrize("name", CONDITION_KWARGS)
def test_every_condition_flag_is_read_through_the_intake(name):
    assert f'_condition(state, "{name}")' in SOURCE, (
        f"{name} is passed to evaluate_condition but never read through "
        f"_condition — add it, or stop passing it."
    )


def test_the_intake_wins_over_the_corpus_guess():
    """The mechanism, on the flag that shipped broken."""
    state = {
        "builder_conditions": {"add_new_bedroom": False},
        "add_new_bedroom": True,          # what a corpus scan inferred
    }
    assert missing_document._condition(state, "add_new_bedroom") is False


def test_an_unanswered_flag_still_falls_through():
    """Absent is not False — an uploaded packet has no intake at all."""
    state = {"builder_conditions": {}, "add_new_bedroom": True}
    assert missing_document._condition(state, "add_new_bedroom") is True


def test_a_stated_no_bedroom_makes_the_egress_schedule_inapplicable():
    """End to end through the real evaluator, on the reported case."""
    assert evaluate_condition(
        "add_new_bedroom", "addition", "corpus mentioning bedroom everywhere",
        jurisdiction="austin", add_new_bedroom=False,
    ) == "does_not_apply"
