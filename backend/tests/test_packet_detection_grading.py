"""
A mention of a document is not the document.

Every case here comes from grading one San José garage-conversion packet whose
contents were known in advance: nine of fifteen required documents present,
six absent, and a cover sheet whose drawing index named all fifteen. Grading
in BOTH directions is what made these visible — a single accuracy number hides
the difference between a document wrongly called missing (costs the applicant
a look) and one wrongly called present (costs them the trip to intake).

As found, the scan scored 11/15 with three false alarms and one requirement
dropped silently. The same packet now scores 15/15.

Four distinct defects, all reading a REFERENCE as the thing referenced:

  1. The drawing index. Sets ship with sheets the index still lists, and the
     alias scan read those lines as the sheets.
  2. Aliases naming the subject, not the document. "calgreen" is the name of
     the CODE every California plan set cites in its governing-codes block;
     "mini-split" and "heat pump" are equipment named on the Title 24 and
     electrical sheets; "door opening infill" matched prose describing the
     work ("former overhead door opening infilled").
  3. The cover page satisfying the sheet-type tier, because the classifier
     read the index and reported the page as carrying several drawings.
  4. Flag agents reading 400 characters per page — see
     test_the_flag_agents_read_the_whole_page.
"""

import re
from pathlib import Path

import pytest
import yaml

from app.agents.tools.checklist_tools import (
    CORPUS_CHARS_PER_PAGE,
    _index_regions,
    _is_index_page,
    match_by_aliases,
    match_by_sheet_type,
)

CHECKLISTS = Path("data/checklists")


# ── the drawing index ────────────────────────────────────────────────────────

INDEXED_PACKET = """cover sheet and drawing index
project: conversion of an existing 400 sq ft attached garage to a
one-bedroom accessory dwelling unit.
drawing index
a-100
site / plot plan
a-401
garage door opening infill detail
m-100
mechanical / heating plan
s-100
structural details and calculations
moreno adu — garage conversion
1500 blossom hill rd, san jose, ca 95118
g-001
sheet 2 of 10
building permit application
city of san jose — building permit application
submitted via sjpermits.org
work class: garage conversion to accessory dwelling unit
"""


def test_a_sheet_named_only_in_the_index_is_not_present():
    result = match_by_aliases.invoke({
        "aliases": ["infill detail", "garage door infill detail"],
        "corpus": INDEXED_PACKET,
    })
    assert not result["matched"], (
        f"the drawing index was read as the sheet: {result}"
    )


def test_the_index_run_stops_at_the_next_page():
    """
    The first version bounded the run by "short line that does not end in
    punctuation", which is also a title block — it swallowed the next two
    pages, and the permit application on page 2 stopped matching its own
    aliases. Nothing surfaced that, because another tier caught the document.
    """
    regions = _index_regions(INDEXED_PACKET)
    assert regions, "no index detected at all"
    application_at = INDEXED_PACKET.index("city of san jose — building permit")
    assert not any(a <= application_at < b for a, b in regions), (
        "the index run ran past the cover into a real sheet"
    )


def test_the_application_on_page_two_still_matches():
    """The other direction of the same bug, asserted on the outcome."""
    result = match_by_aliases.invoke({
        "aliases": ["building permit application", "permit application"],
        "corpus": INDEXED_PACKET,
    })
    assert result["matched"], "a real sheet was suppressed as an index entry"


# ── the cover page at the sheet-type tier ────────────────────────────────────

def test_a_cover_page_does_not_satisfy_a_plan_sheet_requirement():
    pages = [{
        "filename": "packet.pdf", "page_number": 1,
        "sheet_title": "COVER SHEET AND DRAWING INDEX",
        "sheet_types": ["structural", "mechanical", "site_plan"],
        "text": INDEXED_PACKET,
    }]
    result = match_by_sheet_type.invoke({
        "checklist_id": "structural_calcs", "all_pages": pages,
    })
    assert not result["matched"], (
        f"the cover sheet was credited for a sheet it only lists: {result}"
    )


def test_a_cover_sheet_that_really_carries_the_site_plan_still_counts():
    """
    The guard must not trade a false alarm for a missed detection. Small
    residential sets genuinely put the site plan on the cover, which is why
    `_is_index_page` requires an index LISTING and not just an index title.
    """
    pages = [{
        "filename": "packet.pdf", "page_number": 1,
        "sheet_title": "COVER SHEET AND SITE PLAN",
        "sheet_types": ["site_plan"],
        "text": (
            "cover sheet and site plan\n"
            "lot area 6,000 sq ft   zoning r-1-8\n"
            "front setback 24'-6\"   rear setback 31'-4\"\n"
            "north arrow and property lines per recorded tract map\n"
        ),
    }]
    assert not _is_index_page(pages[0])
    result = match_by_sheet_type.invoke({
        "checklist_id": "site_plot_plan", "all_pages": pages,
    })
    assert result["matched"], "a real cover-borne site plan was skipped"


# ── aliases that name the subject rather than the document ───────────────────

def test_citing_the_code_is_not_filing_the_checklist():
    """
    Every compliant California plan set carries "CBC, CPC, CEC, CMC and
    CALGreen" in its governing-codes block, and `calgreen` was an alias for
    the CALGreen CHECKLIST. The false positive therefore fired on essentially
    every well-prepared San José packet — the better the plan set, the more
    reliably it was told it had a form it did not have.
    """
    corpus = (
        "governing codes: 2022 crc, cbc, cpc, cec, cmc and calgreen as\n"
        "amended by the city of san jose. plan review via sjeplans.\n"
    )
    for name in ("addition", "adu", "garage_conversion"):
        path = CHECKLISTS / "san_jose" / f"{name}_checklist.yaml"
        doc = next(
            d for d in yaml.safe_load(path.read_text())["documents"]
            if d["id"] == "calgreen_checklist"
        )
        result = match_by_aliases.invoke({
            "aliases": doc["aliases"], "corpus": corpus,
        })
        assert not result["matched"], f"{name}: {result}"


def test_a_real_calgreen_sheet_is_still_found():
    path = CHECKLISTS / "san_jose" / "garage_conversion_checklist.yaml"
    doc = next(
        d for d in yaml.safe_load(path.read_text())["documents"]
        if d["id"] == "calgreen_checklist"
    )
    for title in (
        "calgreen residential checklist",
        "calgreen mandatory measures",
        "green building checklist",
    ):
        result = match_by_aliases.invoke({
            "aliases": doc["aliases"], "corpus": f"g-002\n{title}\nmeasure 4.106.4\n",
        })
        assert result["matched"], title


def test_naming_the_equipment_is_not_the_mechanical_plan():
    """
    "mini-split" and "heat pump" were aliases for the mechanical plan, and
    both appear on the Title 24 sheet and in an electrical circuit schedule
    of any packet that has neither.
    """
    corpus = (
        "hvac  ductless mini-split heat pump, 14.5 seer2 / 8.1 hspf2\n"
        "1 no. 20a mini-split condenser\n"
    )
    path = CHECKLISTS / "san_jose" / "garage_conversion_checklist.yaml"
    doc = next(
        d for d in yaml.safe_load(path.read_text())["documents"]
        if d["id"] == "mechanical_heating_plan"
    )
    result = match_by_aliases.invoke({"aliases": doc["aliases"], "corpus": corpus})
    assert not result["matched"], result


def test_describing_the_work_is_not_the_detail_drawing_of_it():
    """
    The elevations sheet reads "former overhead door opening infilled", which
    describes the construction. The garage-door infill DETAIL is a separate,
    engineer-sealed sheet, and the alias "door opening infill" matched the
    prose.
    """
    corpus = (
        "south elevation (front)\n"
        "  former overhead door opening infilled. new horizontal fibre-cement\n"
        "  lap siding, 7\" exposure, to match existing.\n"
    )
    path = CHECKLISTS / "san_jose" / "garage_conversion_checklist.yaml"
    doc = next(
        d for d in yaml.safe_load(path.read_text())["documents"]
        if d["id"] == "garage_door_infill_detail"
    )
    result = match_by_aliases.invoke({"aliases": doc["aliases"], "corpus": corpus})
    assert not result["matched"], result


# ── the flag agents' reading window ──────────────────────────────────────────

FLAG_AGENTS = [
    "addition_agent", "adu_agent", "decks_agent", "electrical_panel_agent",
    "garage_conversion_agent", "kitchen_bath_agent", "solar_agent",
]


@pytest.mark.parametrize("module_name", FLAG_AGENTS)
def test_the_flag_agents_read_the_whole_page(module_name):
    """
    These seven agents derive the flags `evaluate_condition` treats as
    AUTHORITATIVE — they deliberately outrank the corpus keyword scan. All
    seven read 400 characters per page against that corpus's 6,000, so the
    source that wins was fifteen times blinder than the one it overrules, and
    a title block alone spends 135 of those characters.

    The packet said "raised sleeper floor over existing slab" — the trigger
    for structural details — past the 400th character of its page. The flag
    came back False, the condition resolved to does_not_apply, and
    `structural_calcs` vanished from the report entirely: not present, not
    missing, absent. Nothing on the page invited a second look.
    """
    import importlib

    module = importlib.import_module(f"app.agents.{module_name}")
    assert getattr(module, "_PAGE_TEXT_CHARS", None) == CORPUS_CHARS_PER_PAGE, (
        f"{module_name} does not read the shared page window"
    )

    source = Path(f"app/agents/{module_name}.py").read_text()
    assert not re.search(r'text"\s*\)?\s*or\s*""\)\[:\d', source), (
        f"{module_name} still truncates page text to a literal"
    )


# ── San Francisco: naming an obligation is not meeting it ────────────────────
#
# A second graded packet, this time San Francisco ADU: nine of sixteen
# documents present, seven absent. As found it scored 9/16 with FIVE false
# alarms and a readiness of 81/100 — on a packet missing seven documents, five
# of them critical or high. It now scores 14/16 with none, and the two it
# reports on neither side are correctly not applicable.
#
# Two of the five were a shape the San José pass never produced, and it is the
# worse one: the packet's own ADU PROGRAM DECLARATION correctly lists the
# consequences of electing the Local program — a Costa-Hawkins agreement, §311
# notification, a Notice of Addition. The alias scan read each of those as the
# document itself. The better an applicant documents what they still owe, the
# more credit they got for not having done it.


SF_DECLARATION = (
    "adu program declaration\n"
    "this project is filed under the san francisco local adu program,\n"
    "planning code section 207.1.\n"
    "the applicant acknowledges the consequences of that election:\n"
    "  - the unit is subject to san francisco rent control through a\n"
    "    costa-hawkins regulatory agreement recorded against the property.\n"
    "  - planning code section 311 neighbourhood notification applies,\n"
    "    with a 30-day public review period.\n"
    "  - a notice of addition of adu(s) must be provided to residents.\n"
)


@pytest.mark.parametrize(
    "aliases,label",
    [
        (["costa-hawkins", "costa hawkins", "regulatory agreement"], "rent board"),
        (["section 311", "311 notification"], "§311 notification"),
        (["notice of addition", "notice of addition of adu"], "notice of addition"),
    ],
)
def test_stating_an_obligation_is_not_satisfying_it(aliases, label):
    result = match_by_aliases.invoke({
        "aliases": aliases, "corpus": SF_DECLARATION,
    })
    assert not result["matched"], (
        f"{label}: the declaration SAYS this is owed, and that was read as "
        f"having it — {result}"
    )


def test_the_declaration_itself_is_still_found():
    """The other direction: the sheet that carries those statements is real."""
    result = match_by_aliases.invoke({
        "aliases": ["adu program declaration", "adu program"],
        "corpus": SF_DECLARATION,
    })
    assert result["matched"]


def test_a_title_is_not_suppressed_by_its_own_body():
    """
    The forward boundary is a newline and the backward one is not, which is
    what lets a sheet title survive body text that states an obligation.
    Prose wraps backward across lines; a title never carries the obligation
    wording itself.
    """
    corpus = (
        "green building compliance checklist\n"
        "the measures listed below are required for this scope of work.\n"
    )
    result = match_by_aliases.invoke({
        "aliases": ["green building compliance checklist"], "corpus": corpus,
    })
    assert result["matched"], result


# ── San Francisco aliases that named the code or the subject ────────────────


SF_GOVERNING_CODES = (
    "governing codes: 2025 crc as amended by the 2025 san francisco\n"
    "building code, title 24 part 6 energy, and calgreen as amended by\n"
    "the san francisco green building code.\n"
)


@pytest.mark.parametrize(
    "doc_id", ["title24_energy_compliance", "green_building_compliance"]
)
def test_the_governing_codes_block_credits_nothing(doc_id):
    """
    Every compliant California plan set carries this block, and `title 24`
    and `calgreen` were aliases for the CF1R and the CALGreen checklist. The
    false positive therefore fired on the best-prepared packets.
    """
    path = CHECKLISTS / "san_francisco" / "adu_checklist.yaml"
    doc = next(
        d for d in yaml.safe_load(path.read_text())["documents"]
        if d["id"] == doc_id
    )
    result = match_by_aliases.invoke({
        "aliases": doc["aliases"], "corpus": SF_GOVERNING_CODES,
    })
    assert not result["matched"], f"{doc_id}: {result}"


def test_adu_is_not_an_alias_for_the_habitability_sheet():
    """
    `adu` and `accessory dwelling unit` were aliases for `adu_unit_standards`
    on the ADU checklist — so every ADU packet ever graded said them, on every
    sheet, and was credited with a dimensioned habitability drawing it did not
    contain.
    """
    path = CHECKLISTS / "san_francisco" / "adu_checklist.yaml"
    doc = next(
        d for d in yaml.safe_load(path.read_text())["documents"]
        if d["id"] == "adu_unit_standards"
    )
    corpus = (
        "construct a detached one-bedroom accessory dwelling unit of 480 sq\n"
        "ft at the rear of the lot. the adu has its own kitchen and bath.\n"
    )
    result = match_by_aliases.invoke({"aliases": doc["aliases"], "corpus": corpus})
    assert not result["matched"], result

    found = match_by_aliases.invoke({
        "aliases": doc["aliases"],
        "corpus": "a-201\nadu unit standards and habitability\n",
    })
    assert found["matched"], "the real sheet stopped being found"
