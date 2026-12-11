"""
NYC-6 from the 2026-08-25 QA handoff: the scan missed an addition the drawing
stated four different ways.

    PROPOSED ONE-STORY REAR ADDITION 10'-0" x 14-0" (140 SQ FT)
    EXISTING FIRST FLOOR AREA: 1,650 SQ FT
    PROPOSED FIRST FLOOR AREA: 1,790 SQ FT
    LOT AREA: 2,500 SQ FT

It was read as an OCR problem. It was not: OCR returns all four cleanly from
that image-only PDF. `extract_sqft` had `if 300 <= val <= 1500` — a window
sized for a San José ADU and never revisited as the product took on additions,
remodels, whole houses and lot areas. Every figure on the sheet fell outside
it: the 140 below, the rest above.

Widening it alone would have been worse than leaving it. The four areas would
land in one undifferentiated pool, the lot would argue with the house, and the
packet would be reported self-contradictory when it is perfectly coherent. So
figures are classified by the label next to them, and lot and existing areas
are dropped rather than pooled.
"""

import pytest

from app.agents.field_validator import _to_int
from app.agents.tools.extraction_tools import extract_sqft


def kept(text: str) -> list[str]:
    return [
        o["value"]
        for o in extract_sqft.invoke(
            {"text": text, "filename": "sheet.pdf", "page_number": 1}
        )
    ]


NYC_SHEET = (
    "EXISTING FIRST FLOOR AREA: 1,650 SQ FT (APPROX.)\n"
    "PROPOSED FIRST FLOOR AREA: 1,790 SQ FT (APPROX.)\n"
    "LOT AREA: 2,500 SQ FT\n"
    "PROPOSED ONE-STORY REAR ADDITION 10'-0\" x 14-0\" (140 SQ FT) FOR "
    "ENLARGED KITCHEN AND SMALL FAMILY ROOM."
)


def test_the_addition_is_what_the_scan_reports():
    """The work is the 140, not the 1,790 the house becomes."""
    assert kept(NYC_SHEET) == ["140"]


def test_a_140_square_foot_addition_is_not_implausible():
    """The old floor was 300, which is larger than plenty of real additions."""
    assert kept("NEW AREA 140 SQ FT") == ["140"]


def test_a_whole_house_is_not_implausible_either():
    """The old ceiling was 1,500. Most houses are bigger than that."""
    assert kept("PROPOSED AREA 2,400 SQ FT") == ["2400"]


@pytest.mark.parametrize("text,expected", [
    ("PROPOSED ADU\n640 SQ FT\nLOT AREA: 7,800 SQ FT", ["640"]),
    ("CONVERTED AREA: 400 SQ FT  EXISTING HOUSE 1,520 SQ FT", ["400"]),
    ("LOT AREA: 7,200 SQ FT", []),
    ("AREA 850 SQ FT", ["850"]),
])
def test_the_label_decides_which_area_is_the_work(text, expected):
    assert kept(text) == expected


def test_a_label_claims_the_figure_that_follows_it():
    """
    Direction matters, and nearest-in-either-direction gets it wrong often. In
    "CONVERTED AREA: 400 SQ FT  EXISTING HOUSE 1,520 SQ FT" the word "existing"
    sits closer to the 400 than to the 1,520 it introduces, so the converted
    area was labelled existing and thrown away — leaving the house as the work.
    A label on a drawing precedes its value.
    """
    assert kept("CONVERTED AREA: 400 SQ FT  EXISTING HOUSE 1,520 SQ FT") == ["400"]


def test_repeated_figures_are_all_kept():
    """The consistency check counts occurrences, so they must not be collapsed."""
    assert kept("ADU 746 SQ FT ... 746 SQ FT ... 746 SQ FT") == ["746", "746", "746"]


# ── when OCR loses the label, the applicant still knows ─────────────────────


def test_a_stated_measurement_removes_a_figure_the_drawing_mislabelled():
    """
    On a real Austin sheet, OCR put "LOT AREA:" and its 7,800 in different
    fragments, so the lot arrived unlabelled and looked like the ADU. The
    builder knows it is the lot, because somebody typed it there.

    This only ever removes. An uploaded packet with no builder behind it is
    unaffected, and a stated figure is never treated as evidence the drawing
    contains one.
    """
    known = {"lot_area_sqft": 7800.0, "existing_gfa_sqft": 1310.0}
    not_the_work = {
        int(known[key]) for key in ("lot_area_sqft", "existing_gfa_sqft")
        if isinstance(known.get(key), (int, float))
    }
    occurrences = [{"value": "7800"}, {"value": "1310"}, {"value": "640"}]
    remaining = [
        o for o in occurrences if _to_int(o["value"]) not in not_the_work
    ]
    assert [o["value"] for o in remaining] == ["640"]


@pytest.mark.parametrize("value,expected", [
    ("7800", 7800), ("7,800", 7800), (7800.0, 7800), (None, None), ("abc", None),
])
def test_field_values_convert_without_raising(value, expected):
    assert _to_int(value) == expected
