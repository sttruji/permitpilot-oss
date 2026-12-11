"""
The final targeted pass, 2026-09-02 evening. Worksheet isolation held; the
false area findings did not.

The shape underneath every failure here is the same one the blocker had, one
step further out: **the product reading its own output back as evidence.** The
worksheets were kept out of the scan, and the SATISFYING drafts that legitimately
belong in the packet — Austin's application and its zoning tabulation — then
fed their own numbers into field extraction, where the tabulation's column
header made a nonsense of them and the reconciliation gate reported a correct
packet as self-contradictory.
"""

import pytest

from app.agents.tools.extraction_tools import extract_sqft
from app.builder.conversation import extract_facts
from app.builder.extract_llm import _quote_names_the_quantity


def kept(text: str) -> list[str]:
    return [
        o["value"]
        for o in extract_sqft.invoke(
            {"text": text, "filename": "f.pdf", "page_number": 1}
        )
    ]


# ── d / f  a number is not self-labelling ─────────────────────────────────────

@pytest.mark.parametrize(
    "key,quote,expected",
    [
        # The reported one: real digits, real span, wrong field.
        ("building_footprint_sqft", "making 2,300 square feet total", False),
        ("total_gfa_sqft", "making 2,300 square feet total", True),
        ("building_footprint_sqft", "the footprint after the addition is 1,893", True),
        ("building_footprint_sqft", "2,100 sq ft of building coverage", True),
        ("added_gfa_sqft", "a rear addition of 620 square feet", True),
        ("added_gfa_sqft", "adding 620 square feet", True),
        ("added_gfa_sqft", "converted 240 square feet", True),
        ("existing_gfa_sqft", "the existing house is 1,680 square feet", True),
        ("existing_gfa_sqft", "a rear addition of 620 square feet", False),
        ("lot_area_sqft", "the lot is 7,000 square feet", True),
        ("lot_area_sqft", "making 2,300 square feet total", False),
        ("estimated_cost_usd", "the contract is $42,000", True),
        ("year_built", "built in 1954", True),
        ("unit_count", "two dwelling units", True),
    ],
)
def test_a_measurement_span_must_name_its_quantity(key, quote, expected):
    """
    Span grounding proves the digits are in the text and says nothing about
    which quantity they are. Numbers used to be exempt from the vocabulary
    check on the reasoning that "a measurement's evidence is the digits" —
    true of the digits, false of the field.
    """
    assert _quote_names_the_quantity(key, quote) is expected


# ── an allowance is not a measurement of anything built ───────────────────────

@pytest.mark.parametrize(
    "text,expected",
    [
        ("Floor-to-area ratio  Proposed 2,300 sq ft  Allowed 2,800 sq ft", ["2300"]),
        ("Building coverage 1,200 sq ft  maximum 2,800 sq ft", ["1200"]),
        ("Gross floor area 1,746 sq ft, not to exceed 2,840 sq ft", ["1746"]),
    ],
)
def test_a_limit_is_not_a_project_area(text, expected):
    assert kept(text) == expected


# ── h  the model may not answer what the patterns refused ─────────────────────

def test_an_inconclusive_measurement_is_reported_as_refused():
    """
    "More than 50 feet away" leaves proximity to a 100-foot line genuinely
    open. The regex layer knows that; `extract_with_model` fills anything
    absent from its result, and absent-because-refused looked exactly like
    absent-because-unconsidered — so Haiku answered "no creek within 100 ft".
    """
    refused: set[str] = set()
    facts = extract_facts("The creek is more than 50 feet away.", refused=refused)
    assert "within_100ft_of_creek" not in facts
    assert "within_100ft_of_creek" in refused


@pytest.mark.parametrize(
    "text",
    [
        "The property is more than 100 feet from a creek.",
        "There is a creek about 40 feet away.",
    ],
)
def test_a_conclusive_measurement_is_not_refused(text):
    refused: set[str] = set()
    extract_facts(text, refused=refused)
    assert not refused


def test_the_chat_drops_model_answers_to_refused_questions():
    """Pin the wiring, not just the signal."""
    import inspect

    from app.builder import conversation

    source = inspect.getsource(conversation.respond)
    assert "refused=refused" in source
    assert "from_model.pop(key" in source


# ── the tree: a denial and the evidence for it, in one sentence ───────────────

@pytest.mark.parametrize(
    "text,expected",
    [
        # The reported one. The second clause is evidence FOR the first, and
        # last-clause-wins flipped the answer to "may be protected".
        ("No protected or heritage tree is in the work area; the nearest "
         "18-inch tree is 35 feet away.", False),
        ("There are no trees on or near the lot.", False),
        # Assertions must still assert — this fact is fail-closed on purpose.
        ("There is a 24-inch pecan on the lot.", True),
        ("There is a protected live oak; it is 26 inches across.", True),
    ],
)
def test_tree_denial_is_not_undone_by_its_own_evidence(text, expected):
    assert extract_facts(text).get("trees_on_or_adjacent_site") is expected


# ── our own sheets are not evidence about the applicant's drawings ────────────

def test_field_validation_ignores_pages_the_builder_generated():
    """
    Austin's accepted application and tabulation legitimately belong in the
    packet, and their numbers then flowed into field extraction — where the
    tabulation's "Item / Proposed / Allowed / Status" column header made
    "Allowed" label the first figure after it. A correct packet was told its
    addition area was "620 vs 2300 vs 2800".
    """
    import inspect

    from app.agents import field_validator

    source = inspect.getsource(field_validator.run)
    assert 'state.get("builder_generated_files")' in source
    assert "p.get(\"filename\") not in generated" in source


def test_the_generated_filename_has_one_definition():
    from app.builder.sheets import drafts_filename

    assert drafts_filename("abc123") == "drafts_abc123.pdf"


def test_the_worker_seeds_the_generated_filenames():
    import inspect

    from app.workers import tasks

    source = inspect.getsource(tasks._builder_generated_files)
    assert "drafts_filename" in source


def test_the_trade_register_is_in_the_numeric_vocabulary():
    """
    A vocabulary check is only as good as its vocabulary, and half of what
    people type here is trade shorthand. The first version of this omitted
    "hardscape" — how a contractor says impervious cover — which dropped the
    figure from a matrix conversation written in exactly that voice, left the
    envelope unable to evaluate impervious cover, and stopped the project
    clearing. The suite caught it; a user would have seen a project that no
    longer fits with no explanation of what changed.
    """
    for key, quote in (
        ("impervious_area_sqft", "hardscape 3724 with the new apron"),
        ("impervious_area_sqft", "driveway, patio and walks total 3,724"),
        ("added_gfa_sqft", "bumping out the back 26 by 38"),
        ("existing_gfa_sqft", "house is 2807 as it sits"),
        ("lot_area_sqft", "lot's 8436 on the survey"),
        ("building_footprint_sqft", "footprint ends up 2514"),
    ):
        assert _quote_names_the_quantity(key, quote), (
            f"{key} rejects {quote!r} — a real phrasing from the matrix"
        )
