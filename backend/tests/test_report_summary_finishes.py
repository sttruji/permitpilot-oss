"""
The executive summary never ends mid-word.

A tester read an NYC summary that ended "Befo" — the first four letters of
"Before resubmitting". It is the first thing an applicant sees on a report they
paid for, and it reads as broken software rather than as a shorter summary.

The trim existed. It ran only when `stop_reason == "max_tokens"`, read through
`getattr(msg, "stop_reason", None)` — which is exactly the shape that silently
disabled the builder intake bridge for months. A missing attribute and a
finished response are indistinguishable through that default, and the cost of
being wrong is a fragment on the page.

So the question asked is the one that can be CHECKED against the text itself:
does this end in a finished sentence? A label about the response is not
evidence about the response.
"""

import pytest

from app.agents.report_generation import _trim_to_last_finished_sentence as trim


@pytest.mark.parametrize(
    "text",
    [
        "The packet is incomplete. Fix the flagged items before filing.",
        "One sentence only.",
        "Ends in a question? Yes.",
        "Bold tail. **Engage a Registered Design Professional.**",
        'Quoted tail. He said "file it."',
        "Parenthetical tail (see the checklist).",
    ],
)
def test_a_finished_summary_is_left_alone(text):
    assert trim(text) == text


def test_the_reported_fragment_is_trimmed():
    """The real one, shortened: a sentence that stops four letters in."""
    text = (
        "This packet scored 22/100. Ten required documents are missing. Befo"
    )
    assert trim(text) == (
        "This packet scored 22/100. Ten required documents are missing."
    )


def test_a_fragment_mid_clause_is_trimmed():
    text = (
        "The packet is incomplete. The applicant should immediately engage a "
        "Registered Design Professional to prepare and"
    )
    assert trim(text) == "The packet is incomplete."


def test_a_single_unfinished_sentence_is_kept():
    """
    Nothing in it finished, and an empty summary is worse than a partial one —
    the fallback summary is only reachable when the call itself failed.
    """
    text = "The applicant should immediately eng"
    assert trim(text) == text


def test_an_empty_summary_passes_through():
    assert trim("") == ""
    assert trim("   ") == "   "


def test_the_trim_does_not_depend_on_stop_reason():
    """
    The point of the change. Nothing about the provider's label may decide
    whether a fragment ships — the text is the evidence.
    """
    import ast
    import inspect

    from app.agents import report_generation

    fn = report_generation._trim_to_last_finished_sentence
    source = inspect.getsource(fn)
    # The docstring explains the old behaviour on purpose; the CODE must not
    # mention it.
    function = ast.parse(source).body[0]
    code = "\n".join(ast.unparse(statement) for statement in function.body[1:])
    assert "stop_reason" not in code
