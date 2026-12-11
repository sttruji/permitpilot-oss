"""
The chat turn engine.

Deliberately deterministic in this first cut. Every fact this module extracts
comes from a regex or a keyword table, and every reply is assembled from the
project's own computed state. No model call.

That is a choice, not a shortcut. Three reasons:

  1. The interesting question about this feature is whether the *state machine*
     is right — whether triggers fire correctly, whether conditionals resolve,
     whether the envelope math matches Austin. A model in the loop makes those
     failures indistinguishable from prompt failures.
  2. It runs offline, instantly, with no key and no spend, which is what makes
     it usable as the packet generator in the tuning loop. Generating a hundred
     labelled packets should not cost a hundred model calls.
  3. Everything here is a floor, not a ceiling. `extract_facts` is the seam: an
     LLM extractor that returns the same `{key: (value, provenance)}` shape
     drops in without touching the rest of the package.

What the deterministic version genuinely cannot do is understand an unanticipated
sentence. It will miss "we're bumping out the back of the house by about twelve
by twenty" — and it says so rather than guessing, because a builder that
silently mis-parses a dimension is worse than one that asks again.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Optional

from .facts import Provenance
from .extract_llm import extract_with_model
from ..agents.tools.extraction_tools import (
    HOUSE_NUMBER as _HOUSE_NUMBER,
    STREET_SUFFIXES as _STREET_SUFFIXES,
    looks_like_a_street_name,
)
from .hedging import (
    admits_ignorance,
    asserting_clauses,
    contains_question,
    is_bare_admission,
    is_denied_by_tail,
    is_negated,
    statement_sentences,
)
from .project import (
    FACT_PROMPTS,
    FACT_READBACK,
    ChatMessage,
    PermitProject,
    describe_fact,
    prompt_for,
)
from .slots import Applicability

log = logging.getLogger(__name__)

# ── Extraction ───────────────────────────────────────────────────────────────

_NUM = r"([\d,]+(?:\.\d+)?)"

#: Hedge words, allowed before ANY measurement.
#:
#: Homeowners do not know their square footages to the foot, so they hedge:
#: "the lot is about 7405", "roughly 1680". Exactly one pattern —
#: `added_gfa_sqft` — used to spell `(?:about\s+)?` inline, so "adding about
#: 620 sq ft" worked and "the lot is about 7405 sq ft" silently extracted
#: nothing. That is protection that exists only where somebody remembered to
#: put it; naming it once and using it everywhere is what stops the next field
#: from being added without it.
#: "exactly" and "right at" are here for the same reason as "about". They are
#: the words somebody reaches for when they are being MORE precise, not less,
#: and a tester writing "exactly 140 square feet" had the figure rejected as
#: ambiguous twice in a row while "about 140" would have been read. A pattern
#: that only tolerates uncertainty punishes certainty.
_HEDGE = (
    r"(?:about|around|roughly|approx\.?|approximately|~|nearly|"
    r"just\s+under|just\s+over|exactly|precisely|right\s+at|a\s+full)?\s*"
)

#: Ordered most-specific-first. `added_gfa_sqft` patterns must be tried before
#: the generic "N square feet" fallback or an addition size gets recorded as
#: existing floor area.
#: Every way a square-footage unit gets written on a sheet or in a sentence.
#:
#: The patterns below spelled this three different ways — some accepted "sf",
#: some only "sq", some wanted "square feet" in full — so whether a stated area
#: was read came down to which pattern happened to reach it first. A tester had
#: to restate perfectly clear figures in terse language to get them recorded.
#: Three of them still spelled it inline; they now use this, so there is one
#: place to add the next spelling.
#:
#: The hyphen is one of those spellings: "a 2,500 square-foot lot" is how
#: people write it attributively, and it read as no unit at all.
_SQ_UNIT = r"(?:sq\.?[\s-]*ft\.?|sq\.?|sf\b|s\.f\.|square[\s-]*(?:feet|foot|ft))"

#: Words people use for the building itself instead of "house".
#:
#: San Francisco's housing stock is overwhelmingly pre-war and the style name
#: IS the noun: "a 1906 Victorian", "our 1920s Edwardian", "the Marina-style
#: flat". Every pattern in this file expected the literal word house or home,
#: so an opening message reading "It's a 1906 Victorian, about 1,800 sq ft"
#: landed neither the year nor the floor area — and the year is what the
#: historic-resource review screens on, at fifty years.
_DWELLING_NOUN = (
    r"(?:house|home|victorian|edwardian|bungalow|cottage|craftsman|"
    r"colonial|ranch|duplex|triplex|flat|row\s*house|townhouse|"
    r"brownstone|tudor|farmhouse|cape|split[-\s]level)"
)


#: Nouns that mean "the thing being built", so a size next to one is the ADDED
#: area rather than the lot or the existing house.
_NEW_STRUCTURE_NOUN = (
    r"(?:detached\s+)?(?:adu|cottage|casita|guest\s*house|granny\s*flat|"
    r"accessory\s+dwelling(?:\s+unit)?|addition|bump-?\s?out|extension)"
)

#: One character of filler that does not cross into another area's territory.
#:
#: The gap between "the cottage" and its square footage is allowed to contain
#: dimensions, hedges and asides. It is not allowed to contain the lot, the
#: house or the garage — each of those owns a square footage of its own, and a
#: gap that steps over one records that number as the addition.
_NOT_ANOTHER_AREA = (
    r"(?:(?!\b(?:lot|house|home|existing|garage|basement|cellar|parcel)\b)[^.;])"
)

_NUMERIC_PATTERNS: tuple[tuple[str, str], ...] = (
    # Combined AC output, which decides Austin Energy's transformer capacity
    # review at 25 kW-ac. The unit is REQUIRED and must be kW: a bare "25" in
    # a solar conversation is as likely to be panel count, roof pitch or
    # amperage, and reading one of those as system capacity would fire or
    # suppress a utility review on a number about something else.
    #
    # kWh is excluded by the negative lookahead — that is battery ENERGY, not
    # output. A 13.5 kWh Powerwall is 5 kW-ac, and treating the first number
    # as capacity would overstate every battery project by roughly triple.
    (
        "total_der_capacity_kw_ac",
        rf"{_HEDGE}{_NUM}\s*kw(?!h)(?:[\s-]*ac)?\b",
    ),
    (
        "lot_area_sqft",
        rf"lot\s+(?:is|area|size)?\s*(?:of\s+)?{_HEDGE}{_NUM}\s*(?:sq|square)",
    ),
    ("lot_area_sqft", rf"{_NUM}\s*{_SQ_UNIT}\s+lot"),
    (
        "existing_gfa_sqft",
        rf"existing\s+(?:house|home|structure|gfa|floor\s+area)?\s*(?:is|of)?\s*"
        rf"{_HEDGE}{_NUM}",
    ),
    # "the house is 1680 square feet" — the way somebody who does not know the
    # phrase "gross floor area" states the same fact.
    #
    # Two guards, both load-bearing. The unit is required, so "the house is 2
    # stories" cannot become a floor area. And house/home must open a clause —
    # start of string, after punctuation, or after "and" — because otherwise
    # "the addition to the house is 620 sq ft" matches on "house is 620" and
    # records the ADDITION as the existing area, which is worse than extracting
    # nothing: it is a wrong number the user was told was understood.
    (
        "existing_gfa_sqft",
        rf"(?:^|[.,;]\s*|\band\s+)(?:the\s+)?(?:house|home)\s+"
        rf"(?:is|was|measures)\s+{_HEDGE}{_NUM}\s*"
        rf"{_SQ_UNIT}",
    ),
    ("existing_gfa_sqft", rf"{_NUM}\s*(?:sq|square)[\w\s.]*existing"),
    # "It's a 1906 Victorian, about 1,800 sq ft" — the size given as an
    # apposition to the building rather than as a sentence about it.
    #
    # The unit is required for the same reason as the clause above: without
    # it "a Victorian, about 2 storeys" becomes a floor area. And the number
    # must FOLLOW the dwelling noun, so "the 480 sq ft ADU behind the
    # Victorian" cannot record the new unit as the existing house — the
    # opening message in the walkthrough contained exactly that shape.
    (
        "existing_gfa_sqft",
        rf"(?:^|[.,;]\s*|\band\s+)(?:it'?s\s+|its\s+)?"
        rf"(?:an?\s+|the\s+|our\s+|my\s+|their\s+)?"
        rf"(?:\d{{4}}s?\s+)?{_DWELLING_NOUN}\s*[,–—-]?\s*"
        rf"(?:at\s+|is\s+|was\s+|measur\w+\s+)?{_HEDGE}{_NUM}\s*{_SQ_UNIT}",
    ),
    (
        # "adds" was missing from this alternation, so "the rear addition
        # itself adds exactly 140 square feet" — a sentence written expressly
        # to settle the question the builder had just asked — matched nothing.
        "added_gfa_sqft",
        rf"add(?:s|ing|ition)?\s+(?:of\s+)?{_HEDGE}{_NUM}\s*(?:sq|square)",
    ),
    (
        "added_gfa_sqft",
        # "gross" is optional and so is the unit — once the phrase has named
        # the quantity ("added gross floor area is 0"), a trailing "sq ft" is
        # decoration. Requiring it meant a garage conversion stating its added
        # area as zero went unread, the builder kept asking for it, and it
        # eventually asked whether a garage conversion was a second-storey
        # addition. Only the unnatural "adding 0 sq ft" got through.
        rf"(?:added|new|additional)\s+(?:gross\s+)?floor\s+area\s*"
        rf"(?:is|of|=|:|will\s+be)?\s*{_HEDGE}{_NUM}\s*(?:sq|square)?",
    ),
    ("added_gfa_sqft", rf"{_NUM}\s*{_SQ_UNIT}\s+addition"),
    (
        # "a 576 square foot detached ADU", "It's a 576 sf cottage" — the size
        # in front of the thing being built. Nothing read this, so an applicant
        # who described their cottage the way anybody would got no area at all.
        "added_gfa_sqft",
        rf"{_NUM}\s*{_SQ_UNIT}\s+{_NEW_STRUCTURE_NOUN}",
    ),
    (
        # "the cottage would be roughly 576 sq ft", "the ADU is 576 sf".
        "added_gfa_sqft",
        # 40 rather than 24: "the cottage would be roughly 24 by 24, so 576 sq
        # ft" puts the dimensions between the noun and the figure, and the
        # figure after them is the one the applicant means.
        #
        # A bare comma joins the noun to its size as often as a verb does —
        # "a one-story 10-by-14-foot rear bump-out, exactly 140 square feet"
        # and "a detached backyard cottage for my mother, roughly 20 by 32
        # feet, about 640 square feet" are how both testers opened, and
        # neither was read. The gap is what makes that safe to allow: it may
        # not cross a noun that owns an area of its own, so "the cottage sits
        # on a lot, about 7,800 square feet" cannot record the lot as the
        # addition.
        # 60 rather than 40: "cottage for my mother, roughly 20 by 32 feet,
        # about 640 square feet" is 44 characters of perfectly ordinary
        # description between the noun and its size. The guard on WHAT the gap
        # may contain is what makes the length safe to raise.
        rf"{_NEW_STRUCTURE_NOUN}{_NOT_ANOTHER_AREA}{{0,60}}?"
        rf"(?:is|of|at|would\s+be|will\s+be|comes\s+to|so|adds?|,)\s*"
        rf"{_HEDGE}{_NUM}\s*{_SQ_UNIT}",
    ),
    (
        # "existing conditioned area 1,650 sf" — a labelled existing area with
        # words between the label and the number.
        "existing_gfa_sqft",
        rf"existing[^.;]{{0,30}}?area\s*(?:is|of|=|:)?\s*{_HEDGE}{_NUM}\s*{_SQ_UNIT}",
    ),
    (
        # "The addition is 384 sq ft" — subject-verb-number, which is how the
        # figure gets stated when the user leads with the thing rather than the
        # act. The tester's 384 was ignored here and only picked up later, from
        # the separate "16 by 24" dimensions.
        "added_gfa_sqft",
        rf"\baddition\s+(?:is|will\s+be|measures|comes\s+to)\s*"
        rf"{_HEDGE}{_NUM}\s*(?:sq|square)",
    ),
    (
        "building_footprint_sqft",
        # Words are allowed between "footprint" and the number, because the
        # PROMPT asks "What's the total building footprint after the
        # addition?" — so "footprint after the addition is 1,893" is the single
        # most likely thing a user will type, and the tight pattern could not
        # read back the phrasing its own question invited. Bounded to one
        # clause's worth of characters and required to land on is/of/= so it
        # cannot reach across a sentence and grab an unrelated number.
        rf"footprint\b[^.;]{{0,40}}?(?:will\s+be|comes\s+to|ends\s+up\s+at|is|of|=|:)"
        rf"\s*{_HEDGE}{_NUM}",
    ),
    # Bare fallback: "footprint 1893", no verb.
    ("building_footprint_sqft", rf"footprint\s+{_HEDGE}{_NUM}"),
    (
        "impervious_area_sqft",
        rf"impervious\s+(?:cover|area)?\s*(?:is|of)?\s*{_HEDGE}{_NUM}",
    ),
    # Money. Kept LAST so no square-footage pattern can lose a match to it,
    # and required to carry either a currency symbol or a scale word — a bare
    # "40,000" in a sentence about a house is far more likely to be an area,
    # and guessing wrong here puts a fabricated figure on a sworn affidavit.
    (
        "estimated_cost_usd",
        rf"\$\s*{_HEDGE}{_NUM}\s*(?:k\b|thousand\b)?",
    ),
    (
        "estimated_cost_usd",
        rf"(?:cost|budget|contract|estimate|quote|price)[^.;]{{0,24}}?"
        rf"{_HEDGE}{_NUM}\s*(?:k\b|thousand\b|dollars?\b)",
    ),
    # ── NYC habitability: per-room areas ─────────────────────────────────────
    #
    # BC 1205.2.1 and 1203.5.1.2.1 are ratios against "the floor area of the
    # ROOM served" — per habitable room, not per unit. So these are scoped to
    # room and window vocabulary, which also keeps them clear of the three
    # other sq-ft facts: lot_area needs "lot", existing_gfa needs
    # "existing/house/home", added_gfa needs "add". None of them say "room",
    # "window" or "glaz".
    #
    # GLAZED and OPENABLE are collected separately and never derived from each
    # other. A fixed window has glazed area and no openable area at all, and a
    # double-hung opens roughly half its glass — so inferring one from the
    # other would invent the number that decides the ventilation test.
    # "180 sq ft room" first, because it is unambiguous, and because the other
    # ordering produced a wrong number that looked understood: with a free gap,
    # "180 sq ft room with 20 sq ft of glass" matched "room with 20 sq ft" and
    # recorded the ROOM as 20 sq ft. First pattern per key wins, so the
    # specific one has to be first.
    (
        "habitable_room_floor_area_sqft",
        rf"{_HEDGE}{_NUM}\s*{_SQ_UNIT}\s+(?:habitable\s+)?(?:room|space)\b",
    ),
    (
        # Connectors enumerated rather than a free gap. "with" is deliberately
        # absent: "the room with 20 sq ft of glass" describes the WINDOW, and
        # allowing it is what produced the bug above.
        "habitable_room_floor_area_sqft",
        rf"(?:habitable\s+)?(?:room|space)\s+"
        rf"(?:is|measures|comes\s+to|totals|at|of|area\s+is)\s+"
        rf"(?:about\s+|roughly\s+|around\s+)?{_HEDGE}{_NUM}\s*{_SQ_UNIT}",
    ),
    (
        "habitable_room_glazed_area_sqft",
        rf"(?:window|glazing|glazed|glass)[^.;?!\d]{{0,24}}{_HEDGE}{_NUM}\s*{_SQ_UNIT}",
    ),
    (
        "habitable_room_glazed_area_sqft",
        rf"{_HEDGE}{_NUM}\s*{_SQ_UNIT}\s+of\s+(?:window|glazing|glass)",
    ),
    (
        "habitable_room_openable_area_sqft",
        rf"(?:openable|opens|opening)[^.;?!\d]{{0,24}}{_HEDGE}{_NUM}\s*{_SQ_UNIT}",
    ),
    (
        "habitable_room_openable_area_sqft",
        rf"{_HEDGE}{_NUM}\s*{_SQ_UNIT}\s+(?:that\s+)?(?:opens|openable)",
    ),
    # ── NYC below-grade geometry ─────────────────────────────────────────────
    #
    # Two numbers that together decide basement vs cellar, and therefore
    # whether a below-grade dwelling unit is legal at all.
    #
    # Both REQUIRE a foot unit. "the ceiling is 8" could be eight feet or
    # eight-foot-something or a count of something else entirely, and a wrong
    # height here does not produce a vague answer — it produces a confident
    # "this is a basement" about a cellar, which is the most expensive wrong
    # answer the NYC builder can give.
    (
        # The gap matters. Written tight — "ceiling height (is)? N feet" — this
        # matched every sentence I invented and failed on the first one a
        # persona actually typed: "the ceiling height DOWN THERE is 8 feet".
        # Natural speech puts words between the label and the number.
        #
        # `[^.;?!\d]{0,24}` allows them while refusing to cross a sentence
        # boundary or skip over another digit, so "the ceiling height is fine,
        # the lot is 8 feet wide" cannot become a ceiling height.
        "below_grade_ceiling_height_ft",
        rf"(?:floor[- ]to[- ]ceiling|ceiling\s+height|ceilings?)"
        rf"[^.;?!\d]{{0,24}}{_HEDGE}{_NUM}\s*(?:'|ft\b|feet\b|foot\b)",
    ),
    (
        "below_grade_ceiling_height_ft",
        rf"{_HEDGE}{_NUM}\s*(?:'|ft\b|feet\b|foot\b)\s+"
        rf"(?:floor[- ]to[- ]ceiling|ceilings?)",
    ),
    # "4 feet above curb", "3 ft above the curb level", "sits 5 feet above grade"
    (
        # Same widening, same reason: "about 3 feet OF IT IS above curb level".
        "below_grade_height_above_curb_ft",
        rf"{_HEDGE}{_NUM}\s*(?:'|ft\b|feet\b|foot\b)"
        rf"[^.;?!\d]{{0,20}}above\s+(?:the\s+)?(?:curb|grade|street)",
    ),
    (
        "below_grade_height_above_curb_ft",
        rf"above\s+(?:the\s+)?(?:curb|grade|street)\s*(?:level)?\s*"
        rf"(?:by|is|of)?\s*{_HEDGE}{_NUM}\s*(?:'|ft\b|feet\b|foot\b)",
    ),
)

#: "14 feet by 22 feet, which is 308 square feet" — dimensions and the area
#: they come to, in one clause.
#:
#: This one can CHECK ITSELF, which nothing else in this module can. If the
#: stated area equals the product of the stated dimensions, the figure is not a
#: guess about which quantity was meant — the sentence contains its own proof.
#: That is what makes it safe to read an area with no labelling noun attached,
#: where every other pattern has to see the word "addition" or "lot" first.
_DIMENSIONS_TO_AREA = re.compile(
    r"([\d,]+(?:\.\d+)?)\s*(?:'|ft\b|feet\b|foot\b)?\s*(?:x|by|×)\s*"
    r"([\d,]+(?:\.\d+)?)\s*(?:'|ft\b|feet\b|foot\b)?"
    r"[^.;]{0,30}?"
    rf"{_HEDGE}([\d,]+(?:\.\d+)?)\s*{_SQ_UNIT}",
    re.IGNORECASE,
)

#: Nouns that own an area of their own. A clause naming one of these is not
#: safe to read a bare dimension product from — "the lot is 60 by 120, which is
#: 7,200 square feet" is the lot, and recording it as the addition would be a
#: seven-thousand-square-foot error on the fact that decides FAR.
_COMPETING_AREA_NOUN = re.compile(
    r"\b(?:lot|parcel|house|home|existing|property|site)\b", re.IGNORECASE
)


#: The nouns that mean the dimensions being proved are the LOT's.
_LOT_NOUN = re.compile(r"\b(?:lot|parcel)\b", re.IGNORECASE)



#: "7 feet 6 inches", "7'6\"", "7 ft 6 in" — a height stated the way people
#: actually say one.
#:
#: Needed because the plain feet pattern reads "7 feet 6 inches" as 7 and
#: silently drops the inches. Half a foot is not a rounding error here: the
#: habitable basement minimum for a one- or two-family dwelling is exactly
#: 7 ft (BC 1208.2), so 7'6" understated as 7'0" sits on the boundary the
#: check turns on, and the applicant is told a figure they did not give.
#:
#: Found by a persona saying "the ceiling height down there is 7 feet 6
#: inches" and being read back "7 ft".
_FEET_INCHES = re.compile(
    r"([\d]+)\s*(?:'|\bft\b|\bfeet\b|\bfoot\b)\s*"
    r"([\d]{1,2})\s*(?:\"|\bin\b|\binch(?:es)?\b)?",
    re.IGNORECASE,
)


def _feet_inches(clause: str, near: str) -> Optional[float]:
    """
    Decimal feet from a feet-and-inches phrase near a label, or None.

    `near` scopes it: a bare "7 6" anywhere in a sentence is not a height, and
    only a phrase following the label we are reading counts.
    """
    idx = clause.find(near)
    if idx < 0:
        return None
    m = _FEET_INCHES.search(clause, idx)
    if not m:
        return None
    feet = _to_float(m.group(1))
    inches = _to_float(m.group(2))
    if feet is None or inches is None or inches >= 12:
        return None
    return feet + inches / 12.0


def _proved_area(clause: str) -> Optional[float]:
    """The area this clause states AND proves from its own dimensions."""
    for m in _DIMENSIONS_TO_AREA.finditer(clause):
        a = _to_float(m.group(1))
        b = _to_float(m.group(2))
        stated = _to_float(m.group(3))
        if not a or not b or not stated:
            continue
        product = a * b
        # 1% tolerance: people round "11.5 by 20.5" to 236 rather than 235.75.
        if abs(product - stated) <= max(1.0, stated * 0.01):
            return stated
    return None


#: Scale words that multiply a stated figure. "$40k" and "about 40 thousand"
#: are the two ways somebody says this out loud, and reading either as 40 would
#: understate a construction cost by three orders of magnitude — on the number
#: that sets the filing fee and, in the floodplain, decides whether the whole
#: building has to be brought into compliance.
#:
#: No leading `\b` on the k: it sits directly against a digit in "$40k", and
#: there is no word boundary between "0" and "k". Requiring one made the
#: multiplier silently never fire on the shorter of the two spellings — which
#: is the one people actually type.
_THOUSANDS = re.compile(r"(?:k\b|\bthousand\b)", re.IGNORECASE)

_YEAR_PATTERNS: tuple[str, ...] = (
    r"built\s+in\s+(\d{4})",
    r"built\s+(\d{4})",
    r"(\d{4})\s+build",
    r"from\s+(\d{4})",
    r"year\s+built[:\s]+(\d{4})",
    # "a 1906 Victorian" — the year as an adjective on the building. Anchored
    # to a dwelling noun so a street number cannot supply it: "1906 Sanchez
    # St" must not become a construction year, and in this city it very
    # nearly is one.
    rf"(\d{{4}})\s+{_DWELLING_NOUN}\b",
    rf"(\d{{4}})s\s+{_DWELLING_NOUN}\b",
)

_UNIT_PATTERNS: tuple[str, ...] = (
    r"(\d+)\s+(?:dwelling\s+)?units?",
    r"(one|two|three)\s+(?:dwelling\s+)?units?",
    # "the ONLY dwelling unit" / "a SINGLE dwelling unit" states the count
    # without writing a number. "The owners will keep living in the only
    # dwelling unit during construction" answers both this and the occupancy
    # question, and answered neither.
    r"(only|single|sole|lone)\s+(?:dwelling\s+)?units?",
    r"(one|a\s+single|the\s+only)[-\s]family\s+(?:house|home|dwelling)",
)

#: The count AFTER the work, stated without the word "unit".
#:
#: `unit_count` means the count when the work is DONE. People state it as a
#: contrast — "one unit now, two after", "3 units before, 2 after the merger"
#: — and the second half almost never repeats the noun, so none of the
#: patterns above could see it. The first half always could, so the BEFORE
#: count won every time: six of ten phrasings recorded the wrong number.
#:
#: The merger case is the one with teeth. "3 units before, 2 after the merger"
#: recorded 3, so the count never went down, so Planning Code §317's
#: dwelling-unit-loss test could not fire — on the one project type §317
#: exists for.
#:
#: These run BEFORE `_UNIT_PATTERNS` and only when the message is talking
#: about units at all (`_MENTIONS_UNITS`), because a bare number followed by
#: "after" is otherwise a very loose thing to read as a dwelling count.
_UNIT_AFTER_PATTERNS: tuple[str, ...] = (
    r"(\d+|one|two|three)\s+(?:dwelling\s+)?units?\s+(?:after|when|once)",
    r"(?:there\s+will\s+be|will\s+be|we'?ll\s+have|we\s+will\s+have|"
    r"ends?\s+up\s+with|end\s+up\s+with|leaves?\s+(?:us\s+)?with|"
    r"finish(?:es|ing)?\s+with)\s+(?:a\s+|at\s+)?"
    r"(\d+|one|two|three)\b",
    r"(\d+|one|two|three)\s+(?:after|afterwards|when\b)",
)

#: Is this message about dwelling units at all?
_MENTIONS_UNITS = re.compile(r"\b(?:dwelling|units?|adus?|jadus?)\b", re.I)

#: Clause markers for the count BEFORE the work, and the count after it.
#:
#: Used to decide which of two stated counts is the one that means
#: `unit_count`, and — when nothing marks either — to refuse rather than let
#: clause order pick.
_BEFORE_MARKER = re.compile(
    r"\b(?:now|today|currently|at\s+present|presently|existing|exists?|"
    r"before|right\s+now|at\s+the\s+moment|as\s+it\s+stands|as-is|"
    r"as\s+is|have|has|had|there\s+is|there\s+are)\b",
    re.I,
)
_AFTER_MARKER = re.compile(
    r"\b(?:after|afterwards|once|when\s+done|when\s+finished|"
    r"when\s+complete|when\s+the\s+work|will\s+be|we'?ll|proposed|"
    r"resulting|finished|complete[ds]?|end\s+up|ends\s+up|total)\b",
    re.I,
)

_WORD_NUMBERS = {
    "one": 1, "two": 2, "three": 3,
    "only": 1, "single": 1, "sole": 1, "lone": 1,
    "a single": 1, "the only": 1,
}

#: Boolean facts and the phrases that assert them. Each entry is
#: (fact_key, positive phrases, negative phrases).
_BOOLEAN_SIGNALS: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
    (
        "adds_bedroom",
        ("new bedroom", "adding a bedroom", "add a bedroom", "extra bedroom",
         "bedroom addition", "primary bedroom", "master bedroom"),
        ("no new bedroom", "no bedroom", "not adding a bedroom"),
    ),
    (
        "adds_bathroom",
        ("new bathroom", "adding a bathroom", "add a bath", "full bath",
         "half bath", "bathroom addition", "new bath",
         # "full bath" is word-bounded, so it does not reach "full BATHROOM" —
         # the phrasing everybody actually writes. The report saw the
         # asymmetry from the other side: a bathroom-and-kitchenette sentence
         # set plumbing and left the kitchen null.
         "full bathroom", "half bathroom", "three-quarter bath",
         "3/4 bath", "powder room", "ensuite", "en-suite"),
        ("no new bathroom", "no bathroom"),
    ),
    (
        "adds_kitchen",
                # A kitchenette IS the kitchen in an ADU, and "bathroom and a
        # kitchenette" left adds_kitchen unknown while adds_plumbing went true
        # off the bathroom — the same sentence answering one question and not
        # the other.
        ("new kitchen", "kitchen remodel", "moving the kitchen",
         "relocate the kitchen", "kitchen addition", "kitchenette",
         "kitchen unit", "second kitchen", "wet bar"),
        ("no kitchen work", "kitchen untouched"),
    ),
    (
        "adds_plumbing",
        ("new plumbing", "running plumbing", "plumbing work", "add plumbing",
         # Every one of these is a fixture, and every fixture needs pipe. The
         # list carried "half bath" and not "full bathroom", so a NYC garage
         # conversion described as "a home office and one full bathroom" left
         # adds_plumbing unknown — and the Tenant Protection Plan worksheet
         # then reported "possible water interruption: not yet stated" on a job
         # that plainly has one. Kept in step with `adds_bathroom`'s list,
         # which already knew all of them.
         "half bath", "new bathroom", "adding a bathroom", "add a bath",
         "full bath", "full bathroom", "half bathroom", "new bath",
         "bathroom addition", "three-quarter bath", "3/4 bath", "powder room",
         "ensuite", "en-suite",
         "new shower", "move the lavatory", "moving the lavatory",
         "relocate the lavatory", "fixture relocation",
         # A careful answer names the piping rather than the word "plumbing":
         # "not adding or relocating water, drain, waste, vent, or gas piping".
         # These are the TOPIC, so an explicit denial negates them the same way
         # it negates any other positive.
         "piping", "water line", "waste line", "drain line", "vent line",
         "gas line", "supply line", "dwv"),
        # A careful answer names the piping instead of the word "plumbing":
        # "We are not adding or relocating water, drain, waste, vent, or gas
        # piping." None of that matched, so the builder said it caught no fact
        # and the terse retry "No new plumbing" was the only thing accepted.
        # Better permit evidence should not be harder to give.
        # "sink stays" / "fixtures remain" genuinely MEAN no plumbing work.
        # The piping words do not — they are the topic, and belong with the
        # positives so an explicit denial can negate them. Putting them here
        # made "running new waste and vent piping" read as a denial.
        ("no plumbing", "no new plumbing", "sink stays", "sink remains",
         "fixtures stay", "fixtures remain", "no piping"),
    ),
    (
        "adds_electrical_work",
        # A homeowner describes the fixtures, not the trade: "new outlets,
        # lighting, and washer/dryer connections" set nothing, so the Tenant
        # Protection Plan reported the possible power interruption as "not yet
        # stated" on a job that had just described one.
        #
        # "lighting" is deliberately NOT bare — "natural light and ventilation"
        # is a habitability phrase that appears in these conversations and is
        # not a claim about electrical scope.
        ("electrical work", "new circuit", "dedicated circuit", "new wiring",
         "rewire", "rewiring", "gfci", "afci",
         "new exhaust fan", "move an outlet", "moving an outlet",
         "new outlet", "outlets", "new receptacle", "receptacle",
         "new lighting", "recessed lighting", "light fixture",
         "panel upgrade", "sub-panel", "subpanel",
         "220v", "240v", "dryer connection", "dryer hookup"),
        ("no electrical work", "electrical untouched", "no new wiring"),
    ),
    (
        "adds_second_story",
        ("second story", "second-story", "2nd story", "second floor addition",
         "adding a floor", "vertical addition"),
        # "story count" is how somebody enumerates what their project does NOT
        # change: "no change of use, occupancy, egress, story count, or cellar
        # work". List-negation carry already turns that into the clause "no
        # story count"; nothing here matched it, so the builder went on to ask
        # whether this was a second-storey addition — a question the applicant
        # had answered in their opening paragraph, which reads as not listening.
        #
        # Each phrase carries its own "no", rather than "story count" bare.
        # A bare negative inverts here: negation is symmetric, so "no story
        # count" reads as a NEGATED negative, which is an assertion — and the
        # sentence denying a storey change would have recorded one. The denial
        # has to be inside the phrase for the phrase to mean the denial.
        ("single story", "one story", "no second story",
         "no story count", "no story-count", "no story change",
         "no change of story", "no change to story", "no change in story",
         "no additional story", "no added story", "same number of stories"),
    ),
    (
        "removes_load_bearing_wall",
        ("load bearing", "load-bearing", "removing a wall", "remove walls",
         "open concept", "opening up the"),
        ("no walls removed", "non-structural", "no structural work"),
    ),
    (
        # Moving a fixture, not adding one. Kept apart from `adds_plumbing`
        # because a like-for-like swap adds no plumbing and moves nothing,
        # while a relocation can add no fixtures at all — Austin triggers the
        # plumbing trade permit on the move, not on the count.
        "relocates_plumbing_fixtures",
        ("moving the sink", "move the sink", "relocate the sink",
         "relocating the sink", "moving the toilet", "move the toilet",
         "relocate the toilet", "moving the tub", "move the tub",
         "moving the shower", "move the shower", "relocating fixtures",
         "relocate fixtures", "moving fixtures", "move the fixtures",
         "moving plumbing", "move the plumbing", "new location for the sink"),
        ("fixtures stay", "same location", "like for like", "like-for-like",
         "not moving the sink", "no fixtures moving", "nothing is moving"),
    ),
    (
        "does_gas_work",
        # "gas line" is deliberately absent: it is already a direct positive
        # for `adds_plumbing`, and a phrase that is the fact for two facts is
        # the fact for at most one. Running a gas line does imply gas work,
        # but that is an implication, not a second direct claim on the phrase.
        ("gas piping", "gas range", "gas cooktop", "gas stove",
         "gas dryer", "gas water heater", "moving the gas", "new gas"),
        ("no gas", "all electric", "electric range", "electric cooktop",
         "electric stove"),
    ),
    (
        "changes_windows_or_doors",
        ("new window", "new windows", "bigger window", "larger window",
         "adding a window", "add a window", "moving a window",
         "new exterior door", "new door opening", "widening the opening",
         "enlarging the window", "replacing the window with"),
        ("no window", "no windows", "no new windows", "windows stay",
         "no door changes", "same windows"),
    ),
    (
        "exterior_envelope_change",
        ("exterior wall", "outside wall", "moving an exterior",
         "bumping out", "bump out", "bump-out", "opening up the exterior"),
        ("all interior", "interior only", "inside the existing walls",
         "no exterior work", "nothing exterior", "not touching the exterior",
         "stays inside"),
    ),
    (
        # No bare "pool": it substring-matches "pooled", and "pool deck" is a
        # deck term that turns up in deck-only projects. Same class as the
        # "ess" in "address" incident.
        "pool_in_scope",
        ("swimming pool", "a pool", "the pool", "pool and deck",
         "hot tub", "spa", "plunge pool", "lap pool", "in-ground pool",
         "inground pool", "above-ground pool"),
        ("no pool", "not a pool", "deck only", "just a deck",
         "deck on its own", "no hot tub", "no spa", "without a pool"),
    ),
    (
        "utility_side_work",
        ("utility side", "service drop", "service lateral", "weatherhead",
         "meter can", "meter socket", "overhead to underground",
         "service upgrade", "upgrading the service", "new service"),
        ("customer side", "just the panel", "panel only",
         "inside the house", "breaker panel only", "same service"),
    ),
    (
        "has_ev_charger",
        ("ev charger", "evse", "electric vehicle charger", "car charger",
         "tesla charger", "level 2 charger", "wiring for a car"),
        ("no ev", "no car charger", "no charger"),
    ),
    (
        "has_solar_interplay",
        ("existing solar", "solar already", "backfeed", "backfed",
         "solar feeding", "already have solar", "solar on the roof"),
        ("no solar", "not adding solar", "no panels"),
    ),
    (
        "changes_exterior_finish",
        ("stucco", "surface mount", "semi-flush", "semi flush",
         "patch the siding", "exterior finish", "new equipment on the wall"),
        ("no finish change", "same finish", "no exterior change"),
    ),
    (
        # No bare "battery" — a smoke-alarm battery is not an ESS.
        "has_energy_storage",
        ("energy storage", "battery storage", "battery backup", "powerwall",
         "home battery", "storage system", "battery system"),
        # Every negative carries its own denial, for the reason the story-count
        # signal above spells out: negation is symmetric, so a BARE negative
        # after a "no" reads as a negated negative, which is an assertion.
        #
        # "No battery, panels only." recorded has_energy_storage=True, because
        # the leading "No" negated the bare "panels only" while "no battery"
        # was denying the fact three words earlier. The sentence denying a
        # battery asserted one.
        ("no battery", "no storage", "no ess", "no energy storage",
         "without a battery", "no backup", "no powerwall"),
    ),
    (
        "is_ground_mount_or_bipv",
        ("ground mount", "ground-mount", "solar shingle", "solar shingles",
         "building integrated", "bipv", "in the yard", "on the ground"),
        ("roof mount", "roof-mount", "on the roof", "rooftop",
         "standard rack", "existing roof"),
    ),
    (
        "inside_city_limits",
        ("inside city limits", "in the city limits", "within city limits",
         "full purpose", "city of austin limits"),
        ("etj", "extraterritorial", "outside city limits",
         "outside the city", "unincorporated"),
    ),
    (
        "has_spinning_generator",
        ("spinning generator", "grid parallel", "grid-parallel",
         "parallel with the grid", "cogeneration"),
        ("transfer switch", "no generator", "standby generator only"),
    ),
    (
        "on_downtown_network",
        ("downtown network", "network secondary", "downtown grid"),
        ("not downtown", "not on the network", "residential feeder"),
    ),
    (
        # No bare "roof" — "roof deck", "new roof", "roofing" all contain it
        # and none of them answers whether THIS deck is covered.
        "deck_has_roof",
        ("covered deck", "roof over the deck", "roofed deck", "pergola with a roof",
         "permanent canopy", "covered porch", "screened porch", "under a roof"),
        ("uncovered deck", "open to the sky", "no roof", "not covered",
         "open deck", "no cover"),
    ),
    (
        # ── San José ─────────────────────────────────────────────────────
        #
        # These were added with prompts and readbacks and NO extraction, so
        # the builder could ask each one and could not hear a user who
        # volunteered it. Found by using the product: four of them were
        # stated in a single message and none landed.
        "gc_becomes_adu",
        # "an adu" also matches "the adu" — `_find` treats the article slot as
        # interchangeable. Both forms of the verb are still needed, because
        # the optional plural there is a suffix on the PHRASE, not on a word
        # inside it: "becomes an adu" does not reach "become an adu".
        ("into an adu", "to an adu", "become an adu", "becomes an adu",
         "convert it to an adu", "garage into an adu",
         "adu with its own kitchen", "separate dwelling unit",
         "its own kitchen and bathroom", "rental unit", "junior adu", "jadu"),
        ("not an adu", "no separate unit", "not a separate dwelling",
         "just extra space", "bonus room", "home office", "not a rental"),
    ),
    (
        "is_new_construction",
        ("new construction", "from the ground up", "building new",
         "new detached structure", "ground-up"),
        ("converting existing", "existing space", "conversion of",
         "already there", "existing structure", "converting what's there"),
    ),
    (
        "needs_new_address",
        ("own address", "its own street address", "separate address",
         "new address", "address assignment"),
        ("no new address", "same address", "no separate address"),
    ),
    (
        "utility_capacity_upgrade",
        ("upgrade the water", "upgrade the service", "larger water service",
         "service upgrade needed", "capacity upgrade", "bigger meter"),
        ("no upgrade needed", "fine as-is", "fine as is", "existing service is enough",
         "no service upgrade", "capacity is fine"),
    ),
    (
        "on_hillside_lot",
        ("hillside", "on a slope", "sloping lot", "steep lot", "hilly"),
        ("flat lot", "no hillside", "level lot", "flat ground", "not a hillside"),
    ),
    (
        # No bare "hvac" — it appears in boilerplate. And not "heating" alone,
        # which shows up in "water heating" and in the energy discussion.
        "adds_mechanical_work",
        ("mini-split", "minisplit", "mini split", "new furnace", "heat pump",
         "ductwork", "new ducts", "hvac work", "air conditioning",
         "ventilation fan", "exhaust fan"),
        ("no mechanical", "no hvac", "no heating work", "existing heating stays"),
    ),
    (
        "deck_is_attached",
        ("attached to the house", "ledger", "attached deck", "off the back of the house"),
        ("freestanding deck", "free-standing deck", "detached deck",
         "not attached to the house", "stands on its own posts"),
    ),
    (
        "deck_has_stairs",
        ("with stairs", "stairs down", "steps down to", "a stair", "staircase"),
        ("no stairs", "no steps", "without stairs"),
    ),
    (
        "concurrent_reroof",
        ("reroof", "re-roof", "new roof at the same time", "replacing the roof"),
        ("no reroof", "roof stays", "existing roof stays", "not replacing the roof"),
    ),
    (
        "is_grid_tied",
        ("grid-tied", "grid tied", "net metering", "nem", "stay on the grid",
         "connected to the grid"),
        ("off-grid", "off the grid", "no utility connection"),
    ),
    (
        "relocates_panel",
        ("moving the panel", "relocate the panel", "relocating the panel",
         "move the meter", "relocating the meter", "panel to a different"),
        ("panel stays", "same location", "not moving the panel",
         "meter stays where"),
    ),
    (
        "trees_on_or_adjacent_site",
        ("tree", "trees", "oak", "pecan", "live oak"),
        ("no trees", "no tree"),
    ),
    (
        "in_historic_district",
        ("historic district", "historic zone", "landmark", "national register"),
        ("not historic", "no historic", "not in a historic"),
    ),
    (
        "in_or_near_floodplain",
        # "special flood hazard area" is FEMA's own name for it and the phrase
        # a diligent applicant reaches for. Without it, "outside the special
        # flood hazard area and more than 100 feet from the boundary" matched
        # nothing at all — a precise answer read as no answer, and the bare
        # word "No." was the only thing that worked.
        ("floodplain", "flood plain", "flood zone", "100-year flood",
         "special flood hazard area", "flood hazard area", "sfha",
         "base flood elevation"),
        ("not in the floodplain", "no floodplain", "outside the floodplain",
         "outside the special flood hazard area", "outside the flood zone"),
    ),
    (
        "within_100ft_of_creek",
        ("creek", "stream", "waterway", "erosion hazard"),
        ("no creek", "not near a creek"),
    ),
    (
        "on_septic_system",
        ("septic", "ossf", "on-site sewage"),
        ("city sewer", "on sewer", "not on septic"),
    ),
    (
        "driveway_or_rowwork",
        # "driveway" and "sidewalk" are NOUN_ONLY — see _NOUN_ONLY_SIGNALS.
        # They name a thing that is already there; the rest of this tuple
        # names work.
        ("driveway", "sidewalk", "curb cut", "curb and gutter",
         "driveway approach", "encroachment", "right of way", "right-of-way"),
        ("no driveway work", "no sidewalk work"),
    ),
    (
        "in_wildland_urban_interface",
        ("wildland", "wui", "wildland-urban"),
        ("not in the wui", "no wui", "ordinary interior city lot",
         "interior city lot", "no greenbelt", "no undeveloped brush"),
    ),
    (
        "near_hazardous_pipeline",
        ("pipeline",),
        ("no pipeline", "not near a pipeline"),
    ),
    (
        "keeps_part_of_garage",
        ("part of the garage remains", "part of garage remains",
         "remaining garage", "stays garage", "stay garage",
         "partial garage conversion", "front half remains garage"),
        ("entire garage conversion", "whole garage conversion",
         "no garage remains"),
    ),
    (
        "deck_over_conditioned_space",
        ("roof deck", "rooftop deck", "deck on the roof",
         "over the living room", "over conditioned space",
         "over the kitchen", "over heated space", "occupied roof",
         "on top of the garage", "over the garage"),
        ("on posts", "over open ground", "at grade", "ground level deck",
         "not a roof deck", "over a crawl space", "over the crawlspace"),
    ),
    (
        "deck_has_permanent_lighting",
        ("permanently wired", "hardwired light", "hard-wired light",
         "step lights", "stair lights", "wall sconce", "deck lighting",
         "wired lighting", "lighting on a switch"),
        ("no lighting", "no permanent lighting", "plug-in lights",
         "solar lights", "string lights", "no wiring"),
    ),
    # ── San Francisco ───────────────────────────────────────────────────────
    #
    # Written WITH extraction, not after it. The San José facts added last
    # week shipped with prompts and readbacks and no signals, so the builder
    # could ask each question and could not hear a user who answered it in
    # the same breath as something else — four were stated in one message and
    # none landed. These five are the same shape of fact and would have failed
    # the same way.
    (
        "sf_adu_program_is_local",
        ("local program", "local adu program", "sf local program",
         "207.1", "section 207.1", "costa-hawkins", "costa hawkins",
         "rent board"),
        ("state program", "state adu program", "state adu law", "66323",
         "gov code 66323", "not the local program"),
    ),
    (
        "filed_by_agent",
        # Anchored on phrases that mean SOMEBODY ELSE, not on role+verb pairs.
        #
        # The first version enumerated "architect is filing", "contractor is
        # filing", "my architect will file" — and a homeowner who wrote "our
        # architect will be filing the application for us" matched none of
        # them. Tense and aspect multiply against every role name, so the
        # honest anchors are the prepositional phrases ("on our behalf", "for
        # us") and the role words that can only be a third party, which do not
        # multiply at all.
        #
        # A bare "is filing" is deliberately NOT here: it matches "the owner
        # is filing" too, and when a positive and a negative both fire in one
        # clause the assertion wins — so that phrasing would record the exact
        # opposite of what the owner said.
        ("expediter", "expeditor", "permit expediter",
         "filing on my behalf", "filing on our behalf",
         "file on my behalf", "file on our behalf",
         "filing for us", "filing for me", "file for us", "file for me",
         "filing it for us", "filing it for me",
         "architect is filing", "architect will be filing",
         "architect will file", "architect is submitting",
         "contractor is filing", "contractor will be filing",
         "contractor will file", "agent is filing",
         "designer is filing", "designer will be filing"),
        ("i am filing", "i'm filing", "we are filing", "we're filing",
         "filing it myself", "filing them myself", "owner is filing",
         "i will file", "we will file", "filing as the owner",
         "owner-builder", "owner builder"),
    ),
    (
        "increases_exterior_dimensions",
        ("push out", "pushing out", "bump out", "bumping out",
         "raise the roof", "raising the roof", "extend the footprint",
         "outside the existing footprint", "beyond the existing walls",
         "expand the envelope", "new exterior wall"),
        ("inside the existing walls", "within the existing walls",
         "within the existing footprint", "inside the existing footprint",
         "no change to the footprint", "no exterior change",
         "nothing changes outside", "entirely interior"),
    ),
    (
        "sf_uses_site_permit",
        ("site permit", "two-stage", "two stage", "addenda", "addendum"),
        ("full building permit", "full permit", "one go", "single permit",
         "not a site permit"),
    ),
    (
        "sf_removes_or_merges_unit",
        # A count between the verb and the noun is the normal way to say this
        # — "merging the two units", not "merging the units" — and the
        # article relaxation in `_find` does not reach across it, because
        # "two" is a word, not an article.
        ("remove a unit", "removing a unit", "merge the units",
         "merging the units", "merge two units", "merging two units",
         "merging the two units", "merge the two units",
         "combine the units", "combine two units", "combining two units",
         "combining units", "unit merger", "losing a unit",
         "into one unit", "into a single unit",
         "convert a unit", "taking out a unit"),
        ("no units removed", "no unit is removed", "not removing a unit",
         "no merger", "not merging", "unit count is unchanged",
         "same number of units"),
    ),
    (
        "raises_floor",
        ("raise the converted floor", "raise the floor", "raised floor",
         "raising the floor", "build up the floor"),
        ("no raised floor", "floor stays at garage slab", "not raising the floor"),
    ),
    (
        "closes_garage_door_opening",
        ("frame in the garage door", "framing in the garage door",
         "infill the garage door", "fill the garage door opening",
         "remove the garage door"),
        ("garage door stays", "keeping the garage door",
         "keep the garage door", "not infilling the garage door"),
    ),
    (
        "occupied_during_construction",
        # "The owners will keep living in the only dwelling unit during
        # construction" answers this plainly and matched none of the phrases,
        # so the builder asked the same question again a few turns later.
        ("occupied during construction", "remain occupied", "stay in the house",
         "staying in the house", "live in the house during construction",
         "tenants will remain", "keep living", "continue living",
         "still living", "living in it during", "living there during",
         "remain in the house", "remaining in the house", "we will stay",
         "we'll stay", "occupied throughout"),
        ("vacant during construction", "unoccupied during construction",
         "move out during construction", "no one will live there during construction"),
    ),
    (
        "is_coop_or_condo",
        ("co-op", "coop", "condo", "condominium"),
        ("not a co-op", "not a coop", "not a condo", "not a condominium",
         "fee-simple detached", "fee simple detached"),
    ),
    (
        # Read by `_resolve_structural_calcs`, and until now set by nothing —
        # the resolver asked for a fact no extractor could produce, so
        # "nothing over a 12-foot header or 20-foot unsupported span" landed
        # nowhere and the bare word "No." was the only answer that worked.
        #
        # Positives are deliberately narrow: language that means the framing is
        # OUTSIDE the prescriptive tables, not any mention of a header. A
        # 12-foot header is not by itself a claim that the tables do not cover
        # it, and over-requiring structural calculations is the same failure as
        # a false Fire Prevention review.
        "exceeds_prescriptive_spans",
        ("exceeds the span", "exceed the span", "beyond the prescriptive",
         "outside the span table", "outside the prescriptive", "long span",
         "engineered beam", "engineered header", "steel beam", "lvl beam",
         "glulam", "flitch beam", "moment frame"),
        ("within the span table", "within the prescriptive", "nothing over",
         "no long span", "standard header", "conventional framing",
         "prescriptive spans", "no engineered beam"),
    ),
    (
        # Whether the new building stands on its own.
        #
        # A detached ADU has no existing walls, so asking "are you removing any
        # load-bearing walls?" is an interior-remodel question the flow
        # inherited, and it reads as the product not having listened.
        "is_detached",
        ("detached", "free-standing", "freestanding", "stand-alone",
         "standalone", "separate structure", "separate building",
         "backyard cottage", "back yard cottage", "garden suite"),
        ("attached", "attached to the house", "connected to the house",
         "shares a wall", "interior conversion", "within the existing",
         "inside the existing"),
    ),
    (
        # `nyc_co_change` decides whether Certificate of Occupancy documentation
        # is required, and came only from corpus keywords — so an applicant
        # writing "There is no change to occupancy, use, egress classification,
        # dwelling-unit count, or number of stories. This should be
        # Alteration-No CO and end with a Letter of Completion" had nowhere to
        # put any of it. Only the area correction in that message was
        # acknowledged; the filing decision stayed unresolved and the scan added
        # the CO requirement back.
        #
        # A Letter of Completion IS the no-CO-change path, so it reads as a
        # denial rather than as an unrelated term.
        "changes_certificate_of_occupancy",
        ("change of use", "change in use", "change of occupancy",
         "change in occupancy", "new certificate of occupancy",
         "amended certificate of occupancy", "occupancy group change",
         "use group change", "alteration-co", "alteration co", "alt-1"),
        ("no change to occupancy", "no change of use", "no change in use",
         "no change to the certificate of occupancy", "no co change",
         "alteration-no co", "alteration no co", "letter of completion",
         "no change of occupancy", "no change in occupancy"),
    ),
    (
        # `nyc_cellar_conflict` is computed by nyc_review from a corpus
        # fallback of literally ["cellar"], so a plan sheet reading "NO ...
        # CELLAR WORK" switched the cellar determination ON. Giving the
        # applicant a way to answer it directly means the stated fact wins.
        # "two-family", "a rowhouse", "my house" all mean the 7 ft basement
        # ceiling limit rather than 8 ft. Phrase-scoped: "family" alone is a
        # word people use about who lives there, not about occupancy class.
        "is_one_or_two_family",
        ("one-family", "one family house", "two-family", "two family house",
         "single family", "single-family", "1-2 family", "1 or 2 family",
         "private house", "rowhouse", "row house", "brownstone", "townhouse"),
        ("multiple dwelling", "apartment building", "multi-family",
         "multifamily", "co-op building", "condo building", "six-story",
         "walk-up", "walkup"),
    ),
    (
        "does_cellar_work",
        # BASEMENT vocabulary belongs here too, and its absence was the whole
        # gap. The negative list already knew the word — "no basement work"
        # turned this OFF — while the positive list knew only "cellar", so
        # "I want to turn the basement into a rental apartment" set nothing and
        # the determination never ran.
        #
        # That asymmetry is exactly backwards for this fact. Almost nobody
        # calls it a cellar: the checklist's own note is "the drawing governs,
        # not the label", and an applicant who says "basement" is precisely the
        # one who needs the arithmetic done, because they may be wrong.
        #
        # Phrase-scoped, like the cellar entries. A bare "basement" is not
        # below-grade WORK — "the basement stairs are steep" is a description,
        # not a scope — so each phrase names an action or a dwelling.
        ("cellar work", "cellar conversion", "convert the cellar",
         "converting the cellar", "finish the cellar", "finishing the cellar",
         "cellar apartment", "in the cellar", "cellar unit",
         "basement work", "basement conversion", "convert the basement",
         "converting the basement", "finish the basement",
         "finishing the basement", "basement apartment", "basement unit",
         "basement into a", "basement into an"),
        ("no cellar work", "not touching the cellar", "no cellar",
         "nothing in the cellar", "cellar is untouched", "no basement work",
         "not touching the basement", "nothing in the basement",
         "basement is untouched"),
    ),
    (
        "has_fdny_scope",
        ("fdny scope", "battery storage", "energy storage", "rooftop solar",
         "standpipe work", "sprinkler work"),
        ("no fdny scope",),
    ),
)

#: Facts where an explicit denial in a message is not undone by a later
#: mention of the topic in the SAME message.
#:
#: Last-clause-wins is right for a correction across turns and wrong for an
#: elaboration inside one sentence. "No protected or heritage tree is in the
#: work area; the nearest 18-inch tree is 35 feet away" is a denial followed by
#: the evidence FOR it — and the second clause, containing the bare word
#: "tree", flipped the answer to "a tree that may be protected", contradicting
#: the applicant in the same breath they answered.
#:
#: Scoped to the fail-closed facts, where the positive is a bare topic noun
#: that appears in any sentence about the subject and the denial is the
#: considered statement. A genuine correction still lands, because it arrives
#: as its own message.
_DENIAL_STICKS_WITHIN_A_MESSAGE = frozenset({
    "trees_on_or_adjacent_site",
})


#: Positives that may only ever ASSERT a fact, never deny it.
#:
#: Some positives ARE the fact and some are only evidence FOR it. "New
#: bathroom" is the fact for `adds_bathroom` and evidence for `adds_plumbing` —
#: a new bathroom needs plumbing. Read symmetrically, the evidence direction
#: inverts into nonsense: denying the evidence denies the conclusion.
#:
#: What that cost, from the 2026-08-28 pass. The applicant wrote:
#:
#:     "Yes. A licensed master plumber will extend the existing hot, cold, and
#:      waste lines to the sink's new location within the enlarged kitchen.
#:      No new bathroom and no fuel-gas work."
#:
#: and the builder read back "no new plumbing" — in the same message where a
#: master plumber was named, on a sentence whose subject was the bathroom. The
#: user then had to correct it, and the correction made things worse.
#:
#: The rule generalises past this table: a phrase that is a positive for two
#: different facts is the fact for at most one of them. Everywhere else it is
#: testimony about a neighbour, and testimony does not run backwards.
#: `test_shared_positives_are_implication_only` pins that.
_IMPLIES_ONLY: dict[str, frozenset[str]] = {
    "adds_plumbing": frozenset({
        # Fixtures. Each needs plumbing; none of them is plumbing, so "no new
        # bathroom" leaves a relocated kitchen sink entirely untouched.
        "half bath", "new bathroom", "adding a bathroom", "add a bath",
        "full bath", "full bathroom", "half bathroom", "new bath",
        "bathroom addition", "three-quarter bath", "3/4 bath", "powder room",
        "ensuite", "en-suite",
        "new shower", "move the lavatory", "moving the lavatory",
        "relocate the lavatory", "fixture relocation",
    }),
    "has_fdny_scope": frozenset({
        # FDNY scope is an OR of three unrelated things — battery storage,
        # rooftop solar, standpipe or sprinkler work — so a battery IMPLIES it
        # without being it. `has_energy_storage` is the fact these phrases
        # actually name, and it owns them directly.
        #
        # The distinction matters in the denying direction, which is where
        # this class of bug lands: "no battery" denies the ESS and says
        # nothing about whether there is a standpipe.
        "energy storage", "battery storage",
    }),
    "exterior_envelope_change": frozenset({
        # A bump-out is a statement about DIMENSIONS, and San Francisco's
        # §311 exposure turns on exactly that — so `increases_exterior_
        # dimensions` owns these phrases and this fact only inherits them.
        #
        # The asymmetry is in the denying direction, as it always is here.
        # "We're not bumping out" rules out growing the footprint; it says
        # nothing about whether the envelope changes, because re-siding,
        # new windows and a re-roof all change the envelope without moving
        # a wall an inch.
        "bumping out", "bump out", "bump-out",
    }),
}


#: Facts whose question is "is it CLOSE", not "does it exist".
#:
#: For these, the signal word names the thing being measured from, so the word
#: appearing is not the answer. Every one has a distance in its own name or its
#: prompt: 100 ft to a creek, 10 ft to a storm inlet, "near" a pipeline.
_PROXIMITY_FACTS = frozenset({
    "within_100ft_of_creek",
    "storm_inlet_within_10ft",
    "near_hazardous_pipeline",
})

#: Facts that ARE the work, rather than a property of the building.
#:
#: `is_negated` exempts a negator whose verb is a no-change verb, because
#: "does not change the attached garage" keeps the garage attached — the
#: negator denies the CHANGE, not the property. That is right for a property
#: and backwards for a scope: when the fact is the work itself, denying the
#: change is precisely denying the fact.
#:
#: Three were inverting before this existed, each recorded under
#: `Provenance.USER` as the opposite of what was typed:
#:
#:     "nothing touches the right-of-way"      -> driveway_or_rowwork = True
#:     "nothing affects the exterior walls"    -> envelope change     = True
#:     "not disturbing any load-bearing walls" -> removes wall        = True
#:
#: The membership test is "would a builder quote this line", not "is it a
#: verb". `in_historic_district`, `on_septic_system` and `is_detached`
#: describe what the property IS and keep the exemption; everything here
#: describes what somebody is going to do to it.
_SCOPE_FACTS: frozenset[str] = frozenset({
    "driveway_or_rowwork",
    "exterior_envelope_change",
    "increases_exterior_dimensions",
    "removes_load_bearing_wall",
    "changes_windows_or_doors",
    "adds_plumbing",
    "adds_electrical_work",
    "adds_mechanical_work",
    "adds_kitchen",
    "adds_bathroom",
    "adds_bedroom",
    "adds_second_story",
    "raises_floor",
    "closes_garage_door_opening",
    "concurrent_reroof",
    "relocates_panel",
    "is_new_construction",
    "does_cellar_work",
    "sf_removes_or_merges_unit",
})

#: Positives that name a THING rather than work on it.
#:
#: Every house has a driveway. Saying so is not a scope of work, and the
#: builder read it as one: asked "how much of the lot is hard surface? Add up
#: the roof footprint, DRIVEWAY, walkways, patios", a homeowner who answered
#: the question as written — "the house footprint, the driveway, a front
#: walkway and a small back patio. Nothing is changing outside" — was told
#: "Got it — driveway or right-of-way work in scope" and handed a Public
#: Works right-of-way permit on its own schedule, with a denial of exactly
#: that sitting in the same sentence.
#:
#: Three prompts in this file instruct the user to say "driveway": the
#: impervious-area question, its help text, and the storm-inlet hint ("stand
#: at the end of your driveway"). A noun the system asks for cannot also be
#: the trigger — the question manufactures its own false positive, and the
#: user who answers most carefully hits it most reliably.
#:
#: So these tokens need a verb in the same clause to count. The rest of the
#: fact's positives ("curb cut", "encroachment", "driveway approach") name
#: work on their own and are unaffected.
_NOUN_ONLY_SIGNALS: dict[str, frozenset[str]] = {
    "driveway_or_rowwork": frozenset({"driveway", "sidewalk"}),
}

#: What turns one of the nouns above into a scope of work.
_WORK_VERB = re.compile(
    r"\b(?:new|replac\w+|repav\w+|repour\w+|widen\w+|extend\w+|lengthen\w+|"
    r"pour\w*|remov\w+|tear\w*|rip\w*|cut(?:ting)?|regrad\w+|redo\w*|"
    r"redoing|install\w*|rebuild\w*|resurfac\w+|demo\w*|add\w*|"
    r"work|permit|approach|curb)\b",
    re.IGNORECASE,
)

#: Feet per unit, for reading a stated distance.
_DISTANCE_UNITS_FT = {
    "ft": 1.0, "foot": 1.0, "feet": 1.0, "'": 1.0,
    "yd": 3.0, "yard": 3.0, "yards": 3.0,
    "m": 3.28084, "meter": 3.28084, "meters": 3.28084, "metre": 3.28084,
    "mi": 5280.0, "mile": 5280.0, "miles": 5280.0,
}
_MEASURED_DISTANCE = re.compile(
    r"(\d{1,3}(?:,\d{3})*(?:\.\d+)?)\s*"
    r"(ft\b|foot\b|feet\b|yd\b|yards?\b|m\b|met(?:er|re)s?\b|mi\b|miles?\b)",
    re.IGNORECASE,
)

#: The threshold each proximity fact is actually asking about.
#:
#: A stated measurement should settle these outright. "The nearest mapped creek
#: is about 1,100 feet away" recorded within_100ft_of_creek = TRUE, because the
#: word "creek" matched and 1,100 feet is not one of the phrases `_FAR_DISTANCE`
#: knows — it reads blocks, miles and "nowhere near", so the single most precise
#: answer a homeowner can give was the one form that could not be read. Repeated
#: direct corrections could not clear it either, because nothing recomputed the
#: boolean from the number.
#:
#: `near_hazardous_pipeline` is absent deliberately: "near" there is not a
#: mapped distance, it is a transmission-easement question, so a number in the
#: sentence should not decide it.
_PROXIMITY_THRESHOLD_FT: dict[str, float] = {
    "within_100ft_of_creek": 100.0,
    "storm_inlet_within_10ft": 10.0,
}


#: Comparators that turn a stated figure into a BOUND rather than a measurement.
#:
#: "more than 100 feet from a creek" states the threshold itself, and reading
#: the number alone gives 100, which then satisfies `measured <= 100` and
#: records the creek as being WITHIN 100 feet — the exact opposite of the
#: sentence, on the fact that adds an Erosion Hazard Zone review. The applicant
#: had to write a second, explicit correction to undo it.
#:
#: `+1` means the real distance is greater than the figure, `-1` less than.
_DISTANCE_BOUND: tuple[tuple[str, int], ...] = (
    # Negated forms first — the loop returns on the first match, and "not
    # within 100 feet" ends in "within 100 feet".
    (r"\bnot\s+(?:with)?in\s*$", +1),
    (r"\bnot\s+(?:less|closer|nearer)\s+than\s*$", +1),
    (r"\bnot\s+(?:more|greater|farther|further)\s+than\s*$", -1),
    (r"\bnot\s+(?:over|beyond|past)\s*$", -1),
    (r"(?:more|greater|farther|further)\s+than\s*$", +1),
    (r"(?:over|beyond|past|outside(?:\s+of)?)\s*$", +1),
    (r"at\s+least\s*$", +1),
    (r"(?:less|closer|nearer)\s+than\s*$", -1),
    (r"(?:under|within|inside(?:\s+of)?)\s*$", -1),
    (r"(?:no\s+more\s+than|at\s+most|up\s+to)\s*$", -1),
)


def _distance_bound(clause: str, at: int) -> int:
    """Whether the figure at `at` is a floor (+1), a ceiling (-1) or exact (0)."""
    before = clause[max(0, at - 26):at].lower()
    for pattern, direction in _DISTANCE_BOUND:
        if re.search(pattern, before):
            return direction
    return 0


def _stated_distance_ft(clause: str, near: int) -> "tuple[float, int] | None":
    """
    The measured distance closest to `near`, as `(feet, bound)`.

    Nearest wins because a correction states both numbers at once — "1,100 feet
    away, not within 100 feet" — and the threshold being denied is not the
    measurement. The one adjacent to the topic word is the answer.

    `bound` says whether the figure is the distance or a limit on it. A bare
    number is the distance; "more than 100 feet" is a floor under it, and the
    caller has to know the difference or it reads a denial as a confirmation.
    """
    best: tuple[int, float, int] | None = None
    for m in _MEASURED_DISTANCE.finditer(clause):
        try:
            value = float(m.group(1).replace(",", ""))
        except ValueError:
            continue
        feet = value * _DISTANCE_UNITS_FT[m.group(2).lower().rstrip(".")]
        distance = 0 if m.start() <= near <= m.end() else min(
            abs(m.start() - near), abs(m.end() - near)
        )
        if best is None or distance < best[0]:
            best = (distance, feet, _distance_bound(clause, m.start()))
    return None if best is None else (best[1], best[2])


#: Distances that clear any of those thresholds.
#:
#: Deliberately only the unambiguous ones. "a few hundred feet" is past 100 but
#: not past nothing, and guessing at the boundary is how a hedge becomes a
#: measurement — so anything vaguer than this is left for the user to resolve.
_FAR_DISTANCE = re.compile(
    r"\b(?:"
    r"\d+\s*(?:\+|or\s+more\s+)?blocks?\s+(?:away|down|over|from)|"
    r"(?:a|one|two|three|several|few)\s+blocks?\s+(?:away|down|over|from)|"
    r"\d+(?:\.\d+)?\s*(?:mi|miles?|km)\b|"
    r"(?:a|half\s+a|quarter\s+of\s+a)\s+mile|"
    r"across\s+(?:town|the\s+street|the\s+road)|"
    r"other\s+side\s+of\s+(?:town|the\s+street|the\s+road)|"
    r"nowhere\s+near|not\s+anywhere\s+near|miles\s+away"
    r")\b"
)

_ADDRESS_RE = re.compile(
    # Suffix list and house-number shape are SHARED with the scanner's reader
    # in agents/tools/extraction_tools.py. They used to be two separate lists:
    # this one knew "Bend", that one did not, so a drafted application printed
    # an address the scan of the same packet then reported as not found.
    # Group 3 is the street NAME on its own, so it can be checked — a number
    # followed by unit words and a street type is a sentence, not an address.
    # The suffix may be TWO words, because plenty of street names end in a word
    # that is itself a suffix. "2814 Sample Ridge Drive" matched at "Ridge" and
    # stopped, so the project, every draft and the report all carried "2814
    # Sample Ridge" — on a message that said "do not shorten it". Austin alone
    # has Ridge, Hollow, Bend, Creek, Cove and Point in the list, and any of
    # them can be followed by a real suffix.
    rf"\b(({_HOUSE_NUMBER})\s+(?:[NSEW]\.?\s+)?([A-Za-z0-9][A-Za-z0-9.'\- ]{{2,40}}?)"
    rf"\s(?:{_STREET_SUFFIXES})(?:\s+(?:{_STREET_SUFFIXES}))?\b)\.?",
    re.IGNORECASE,
)

# Anchored at BOTH ends, deliberately. An earlier version matched a leading
# "no", which turned "no creek, not in the floodplain" into a "no" answer to
# whatever the builder had last asked — in testing, that silently recorded
# "no trees on the lot" from a sentence about creeks. A bare yes/no is only a
# reply to the pending question when the whole message is that reply;
# everything longer goes to the extractor, which reads what was actually said.
_AFFIRM = re.compile(
    r"^\s*(yes|yeah|yep|yup|correct|right|true|sure|affirmative)"
    r"[\s.,!]*$",
    re.IGNORECASE,
)
_DENY = re.compile(
    r"^\s*(no|nope|nah|negative|false|nada)[\s.,!]*$",
    re.IGNORECASE,
)


def _to_float(raw: str) -> Optional[float]:
    try:
        return float(raw.replace(",", ""))
    except (ValueError, AttributeError):
        return None




def _find(clause: str, phrases: tuple[str, ...]) -> list[int]:
    """
    Where each phrase occurs in the clause, matched on WORD BOUNDARIES.

    Substring matching put a tree in every address on a Street: `"tree" in
    "468 macon street"` is True, so `trees_on_or_adjacent_site` was set for
    anyone who typed their address out in full, which added a tree survey and
    a certified arborist to their packet. The Austin fixture writes "1802 W
    39th St" and never tripped it.

    Every occurrence is returned, not the first. A clause can both deny and
    assert — "no new bedroom, adding a bedroom upstairs" — and stopping at the
    first match would decide the fact on word order.

    The trailing plural is optional, because the boundary is the whole point
    and it cuts both ways. Every phrase in these lists is written singular, and
    `\bwaste line\b` does not match "waste lines" — so an applicant writing
    "extend the existing hot, cold, and waste lines to the sink's new location"
    matched no plumbing signal at all. The same asymmetry was already known
    from the other side, where "full bath" could not reach "full bathroom".
    Nobody writes a list of pipes in the singular.

    ARTICLES ARE INTERCHANGEABLE, for the same reason and with more reach.
    Every phrase in these tables is written with the INDEFINITE article —
    "into an adu", "removing a wall", "adding a window" — because that is how
    somebody says a thing the FIRST time. Once it has been introduced, English
    switches to the definite article, and the rest of the conversation says
    "the ADU", "the wall", "the window". A homeowner named the ADU in four
    consecutive messages and `gc_becomes_adu` stayed unset, because only the
    opening sentence used "an": the ADU Forms never joined the packet and a
    replacement-parking exhibit that state ADU law exempts never left it.

    Relaxing the slot here rather than writing "the" twins into the tables is
    what keeps it honest — twenty-two phrases needed one, and hand-writing
    them produces junk nobody says ("pergola with the roof", "panel to the
    different") while still missing the next table that gets added.
    """
    out: list[int] = []
    for phrase in phrases:
        pattern = re.sub(r"\b(?:an?|the)\b", "(?:an?|the)", re.escape(phrase))
        for m in re.finditer(rf"\b{pattern}(?:e?s)?\b", clause):
            out.append(m.start())
    return out


#: Ways of saying "the added floor area is zero" that contain no number.
#:
#: A conversion adds no floor area by definition, so this is the honest answer
#: to the question and the one a homeowner actually types. The numeric patterns
#: cannot read it — there is no digit to capture — so the builder treated a
#: clear answer as no answer and asked again.
_ZERO_ADDED_AREA = re.compile(
    r"\b(?:no|zero|not?\s+any|none)\s+"
    r"(?:new|added|additional)?\s*(?:gross\s+)?"
    r"(?:floor\s+area|square\s+footage|sq\.?\s*ft\.?|sf|gfa)\b"
    r"|\bnot\s+adding\s+(?:any\s+)?(?:new\s+)?"
    r"(?:gross\s+)?(?:floor\s+area|square\s+footage)\b"
)


#: "A new accessible bedroom and bathroom" adds both.
#:
#: The adjacency markers ("new bedroom", "new bathroom") miss two ordinary
#: shapes: an adjective between the marker and the noun, and a shared "new"
#: distributing across a list. "New bedroom and bathroom" set adds_bedroom and
#: left adds_bathroom unknown — the positive twin of the list-negation bug,
#: where a denial failed to reach the last item.
#:
#: Requires the NEW-marker, so "the existing bathroom stays" is untouched.
_ADDS_ROOM = {
    "adds_bedroom": "bedrooms?",
    "adds_bathroom": "bath(?:rooms?)?",
    "adds_kitchen": "kitchens?",
}
_NEW_MARKER = r"\b(?:new|add(?:s|ing)?|additional|extra|second)\b"


#: What ends the noun phrase a NEW-marker governs.
#:
#: The marker distributes across modifiers and coordinated nouns — "new bedroom
#: and bathroom", "one accessible full bathroom, a kitchenette" — and stops at
#: anything that starts a new grammatical relationship. A preposition or a verb
#: after the marker means the room word further along belongs to a different
#: phrase:
#:
#:     "the sink's NEW location within the enlarged KITCHEN"
#:
#: which recorded `adds_kitchen = True` on a message that said the kitchen is
#: being enlarged, not added — after the user had already denied adding one.
#: "new" governed "location"; "kitchen" is where the location is.
_PHRASE_BREAK = re.compile(
    r"\b(?:within|inside|into|onto|in|on|at|to|for|from|of|near|under|over|"
    r"by|with|beside|behind|around|through|between|against|beneath|"
    r"is|are|was|were|be|being|been|has|have|had|will|would|shall|"
    r"can|could|should|must|goes|going|moves?|moving|stays?|remains?)\b"
)


def _rooms_being_added(clause: str) -> dict[str, bool]:
    """
    Which room facts this clause settles, by distribution from one marker.

    Negation distributes too: "no new bedroom or bathroom" denies both, for the
    same reason "a new bedroom and bathroom" asserts both. Leaving the second
    room unknown would make the shorter answer the better one again.
    """
    found: dict[str, bool] = {}
    # A trailing "…are no" denies the whole clause; the marker scan cannot see
    # it, because it only ever looks backwards from the marker.
    tail_denied = is_denied_by_tail(clause)
    for marker in re.finditer(_NEW_MARKER, clause):
        # Only look forward, and only a clause's worth — a marker governs what
        # follows it, not what came before.
        tail = clause[marker.end():marker.end() + 60]
        # …and only as far as its own noun phrase runs.
        stop = _PHRASE_BREAK.search(tail)
        if stop:
            tail = tail[: stop.start()]
        asserted = (not tail_denied) and not is_negated(clause, marker.start())
        for key, noun in _ADDS_ROOM.items():
            if re.search(rf"\b{noun}\b", tail):
                found.setdefault(key, asserted)
    return found


def extract_facts(
    text: str, *, refused: "set[str] | None" = None
) -> dict[str, Any]:
    """
    Pull facts out of one user message.

    `refused` is an optional set this function ADDS to: facts the message
    addressed and deliberately failed to settle. It is not the same as a fact
    the message never mentioned, and the difference matters downstream — the
    model extractor fills anything the patterns left empty, so without this it
    cheerfully answers the questions the patterns just decided were
    unanswerable. "The creek is more than 50 feet away" leaves proximity to a
    100-foot line genuinely open; Haiku recorded "no creek within 100 ft".

    Returns `{fact_key: value}`. The caller decides provenance — everything
    from here is USER, since the user said it.

    Seam note: an LLM extractor replaces this function and nothing else, as
    long as it returns the same shape.
    """
    found: dict[str, Any] = {}
    lowered = text.lower()

    # A street name is not a statement about the site.
    #
    # "1700 Test OAK Drive" recorded trees_on_or_adjacent_site = True, because
    # "oak" is a tree signal and an address is made of words. That put a
    # certified arborist on the packet and an Erosion/Tree review on the
    # project, from a house number. It is the same shape as `"tree" in "468
    # Macon Street"`, which was caught in New York and fixed by narrowing that
    # one signal — the general case was left standing and simply waited for a
    # street called Oak.
    #
    # So the address is blanked out of the text the boolean pass reads. Blanked
    # rather than removed, because every other pattern indexes into this string
    # and shifting it would move their matches. The address itself has already
    # been captured from the ORIGINAL text above.
    # …and only when it IS one. The same `looks_like_a_street_name` test the
    # recording path uses, applied here too.
    #
    # This blanked the first regex match unvalidated, and half the street
    # suffix list is ordinary English: Creek, Ridge, Hollow, Bend, Point, Hill,
    # Glen, Meadow, View, Spring. So "more than 100 feet from a creek" matched
    # as the address "100 feet from a creek" and was erased from the text the
    # boolean pass reads — the creek fact simply vanished. In the longer
    # phrasing it was worse than vanishing: blanking left "…or stream
    # centerline" behind, "stream" read as an unnegated positive, and a
    # sentence saying the creek is FAR AWAY recorded one within 100 feet, which
    # adds an Erosion Hazard Zone review.
    #
    # Two implementations of one rule, again: the path that RECORDS an address
    # validated it and the path that ERASES it did not.
    for _addr in _ADDRESS_RE.finditer(text):
        if not looks_like_a_street_name(_addr.group(3)):
            continue
        a, b = _addr.span(1)
        lowered = lowered[:a] + (" " * (b - a)) + lowered[b:]
        break

    # Measurements are clause-scoped too, and a hedged clause states nothing.
    #
    # The ignorance guard originally covered only the booleans, so numbers went
    # in regardless: "I'd have to dig the deed out of the safe deposit box to
    # tell you for certain, the listing said 1992" recorded year_built = 1992
    # as a user-stated fact. In New York that number decides whether an ACP-5
    # asbestos investigation is required — the cutoff is 1987 — so a half-
    # remembered listing figure quietly answered a regulatory question the user
    # had just said they could not answer.
    #
    # Same rule, same reason as the booleans: an unknown must stay unknown.
    # Clauses that actually assert something, shared by the numeric, year
    # and boolean passes below.
    # Measurements need the stricter test; booleans only the strong one.
    # Questions and requests are dropped before anything is mined for facts.
    #
    # "Can you take the floodplain documentation off the list?" recorded
    # in_or_near_floodplain = True — the user asked to REMOVE a requirement and
    # the builder asserted the fact that causes it. "Why do I need a tree
    # survey?" put a tree on the lot. Asking about a requirement made it more
    # required, which is most of why the chat felt like it was not listening.
    lowered = statement_sentences(lowered)

    _all_clauses = asserting_clauses(lowered)
    _clause_list = asserting_clauses(lowered, for_quantity=True)

    for clause in _all_clauses:
        for key, value in _rooms_being_added(clause).items():
            found.setdefault(key, value)

    if any(_ZERO_ADDED_AREA.search(c) for c in _clause_list):
        found["added_gfa_sqft"] = 0.0

    # Feet-and-inches first, for the one fact where half a foot changes the
    # answer. The plain-feet pattern below would read "7 feet 6 inches" as 7.
    for _label in ("floor-to-ceiling", "floor to ceiling", "ceiling height", "ceiling"):
        if "below_grade_ceiling_height_ft" in found:
            break
        for _clause in _clause_list:
            _v = _feet_inches(_clause, _label)
            if _v is not None:
                found["below_grade_ceiling_height_ft"] = _v
                break

    for key, pattern in _NUMERIC_PATTERNS:
        if key in found:
            continue
        for clause in _clause_list:
            m = re.search(pattern, clause)
            if not m:
                continue
            value = _to_float(m.group(1))
            if value is not None:
                # "$40k" and "about 40 thousand" both mean 40,000. Scoped to
                # the matched span so a "k" elsewhere in the clause cannot
                # multiply an unrelated figure.
                if key == "estimated_cost_usd" and _THOUSANDS.search(
                    clause[m.start():m.end()]
                ):
                    value *= 1000
                found[key] = value
            break

    # An area a clause both states and proves, when no labelled pattern got
    # there first. Last, so anything that names its quantity outright wins.
    #
    # Which quantity it is comes from the clause's own noun: naming the lot
    # makes it the lot, naming nothing that owns an area makes it the work.
    # A clause naming the house or the existing structure is skipped entirely
    # — the dimensions might be either, and a wrong existing area is worse
    # than a missing one because it silently moves the FAR.
    for clause in _clause_list:
        proved = _proved_area(clause)
        if proved is None:
            continue
        if _LOT_NOUN.search(clause):
            found.setdefault("lot_area_sqft", proved)
        elif not _COMPETING_AREA_NOUN.search(clause):
            found.setdefault("added_gfa_sqft", proved)

    for pattern in _YEAR_PATTERNS:
        hit = None
        for clause in _clause_list:
            m = re.search(pattern, clause)
            if m:
                hit = m
                break
        if hit:
            year = int(hit.group(1))
            # A plausible construction year, not a square footage that happens
            # to have four digits.
            if 1830 <= year <= 2030:
                found["year_built"] = year
                break

    # Unit count is a MEASUREMENT and gets the same clause scoping as the rest.
    #
    # It was the one extraction pass still reading the raw message, so "It
    # might be maybe two units when we are done, I honestly have no idea"
    # recorded unit_count = 2 at full confidence — through a weak hedge AND a
    # strong one in the same sentence. It then decided unit_density and a
    # liquefaction prong. Every other numeric pass had been converted; this one
    # was missed because it lives in its own loop rather than in
    # _NUMERIC_PATTERNS.
    # `unit_count` is the count AFTER the work, and a message that states both
    # counts used to record the first one it could see — which is the BEFORE
    # count, because English puts it first ("one unit now, two after").
    #
    # Gathering every candidate and choosing between them, rather than
    # stopping at the first pattern that hits, is what makes the choice
    # possible at all. Clause ORDER decided this before, and clause order is
    # exactly the thing that is wrong.
    candidates: list[tuple[int, bool, bool]] = []   # (count, after?, before?)
    mentions_units = bool(_MENTIONS_UNITS.search(text))
    patterns = (
        (_UNIT_AFTER_PATTERNS + _UNIT_PATTERNS)
        if mentions_units
        else _UNIT_PATTERNS
    )
    for pattern in patterns:
        for clause in _clause_list:
            # EVERY match in the clause, not the first. "2 units and 3 units"
            # is one clause, and stopping at the first match made a message
            # stating two counts look like a message stating one — so the
            # refusal below could never trigger on the case that most needs
            # it.
            for m in re.finditer(pattern, clause):
                raw = m.group(1)
                count = _WORD_NUMBERS.get(raw)
                if count is None:
                    try:
                        count = int(raw)
                    except ValueError:
                        count = None
                if count is None or not (1 <= count <= 8):
                    continue
                # An AFTER pattern carries its own marker; for the ordinary
                # patterns the marker has to come from the clause around it.
                from_after_pattern = pattern in _UNIT_AFTER_PATTERNS
                candidates.append((
                    count,
                    from_after_pattern or bool(_AFTER_MARKER.search(clause)),
                    bool(_BEFORE_MARKER.search(clause)),
                ))

    after = [c for c, is_after, _ in candidates if is_after]
    if after:
        # Stated as "when the work is done" — that IS the fact.
        found["unit_count"] = after[0]
    elif candidates:
        values = {c for c, _, _ in candidates}
        if len(values) == 1:
            found["unit_count"] = candidates[0][0]
        else:
            # Two different counts and nothing saying which is the finished
            # one. Taking either is a coin flip presented as a fact, and the
            # builder will ask the question outright rather than guess.
            log.info(
                "[builder] unit_count refused — message states %s and nothing "
                "marks which is after the work", sorted(values)
            )

    # The first match whose street NAME reads like one. A number followed by
    # unit words and a street type is a sentence, not an address — see
    # `looks_like_a_street_name`.
    for m in _ADDRESS_RE.finditer(text):
        if looks_like_a_street_name(m.group(3)):
            found["address"] = m.group(1).strip()
            break

    # Booleans are read CLAUSE BY CLAUSE, and clauses that admit ignorance are
    # skipped entirely.
    #
    # Scanning the whole message meant the mere presence of a topic word set
    # the fact. "no idea about the floodplain honestly" contains "floodplain",
    # so it recorded in_or_near_floodplain = TRUE — the user said they did not
    # know, and the builder wrote down the strongest possible claim, stamped it
    # `Provenance.USER`, triggered a Floodplain review and put it on the
    # application as a stated fact. Same for "not sure", "no clue", "I don't
    # know if there's a creek".
    #
    # An unknown must stay unknown; that is the whole reason the trigger model
    # has a third state. Clause scope is what keeps this from over-correcting:
    # "no idea about the floodplain, but there's definitely no creek" still
    # records the creek.
    for clause in _all_clauses:
        # Some facts are about DISTANCE, and their signal word is only the
        # thing being measured from. "there is a dry creek maybe three blocks
        # away" matched `creek` and recorded within_100ft_of_creek = TRUE,
        # which fired an Erosion Hazard Zone review and put creek-buffer work
        # on the packet — from a sentence whose entire point was that the creek
        # is nowhere near.
        #
        # The speaker is answering the proximity question with a NO. Recording
        # False is not a guess; it is what "three blocks away" means about a
        # 100-foot threshold.
        far = _FAR_DISTANCE.search(clause) is not None
        # "…the new bathroom and fuel-gas answers are no" — the denial is the
        # last word and governs everything before it. Backward scanning cannot
        # see it, so it is asked once per clause rather than per phrase.
        tail_denial = is_denied_by_tail(clause)

        for key, positives, negatives in _BOOLEAN_SIGNALS:
            # Negation is read symmetrically, because a NEGATIVE phrase can be
            # negated too. "we're on septic out here, not on city sewer"
            # matched the negative "city sewer" and recorded
            # on_septic_system = False — the exact opposite of what the user
            # said, in the same sentence where they said it. Checking only the
            # positives for negation fixes half a bug and leaves the half that
            # inverts a stated fact.
            # A negated NEGATIVE is an assertion ("not on city sewer" means
            # they ARE on septic) — but only when the negator is a real one,
            # not the leading word of a NEIGHBOURING denial. "No driveway work
            # and no sidewalk work" put the first phrase's own "no" inside the
            # second phrase's look-back window, so a doubled denial read as an
            # assertion and driveway_or_rowwork came out TRUE. Two denials are
            # still a denial; the run-on is the phrasing a homeowner reaches
            # for, and both the full-stop and the "or" version already worked.
            negative_spans = [
                (at, at + len(p))
                for p in negatives
                for at in _find(clause, (p,))
            ]
            # A noun-only positive ("driveway") asserts nothing unless this
            # clause also says something is being DONE to it.
            noun_only = _NOUN_ONLY_SIGNALS.get(key, frozenset())
            if noun_only and not _WORK_VERB.search(clause):
                positives = tuple(p for p in positives if p not in noun_only)

            # For a fact that IS the work, "nothing touches it" denies it.
            # See the `preserving_ok` note in `hedging.is_negated`.
            preserving_ok = key not in _SCOPE_FACTS

            asserted = (not tail_denial) and (
                any(
                    not is_negated(clause, at, preserving_ok=preserving_ok)
                    for at in _find(clause, positives)
                ) or any(
                    is_negated(clause, at, ignoring=negative_spans,
                               across_coordinator=False)
                    for at in _find(clause, negatives)
                )
            )
            # Only the positives that ARE the fact can deny it when negated.
            # A negated proxy ("no new bathroom") says nothing about the fact
            # it was evidence for; reading it as a denial is how a message
            # naming a licensed master plumber recorded "no new plumbing".
            can_deny = tuple(
                p for p in positives if p not in _IMPLIES_ONLY.get(key, ())
            )
            denied = any(
                # `across_coordinator=False` here for the same reason the
                # assertion branch above uses it: a negator on the far side of
                # a comma is the neighbouring conjunct's own word, not an
                # operator on this phrase. Without it the two branches
                # disagreed — a carried "no" could not turn a negative into an
                # assertion, but it could still CANCEL the denial, which left
                # "No, deck only." answering the pool question with silence.
                not is_negated(clause, at, across_coordinator=False)
                for at in _find(clause, negatives)
            ) or any(
                is_negated(clause, at, preserving_ok=preserving_ok)
                for at in _find(clause, can_deny)
            ) or (tail_denial and bool(_find(clause, can_deny)))
            # A stated measurement beats keyword presence outright.
            if key in _PROXIMITY_THRESHOLD_FT:
                hits = _find(clause, positives) or _find(clause, negatives)
                if hits:
                    reading = _stated_distance_ft(clause, hits[0])
                    if reading is not None:
                        measured, bound = reading
                        threshold = _PROXIMITY_THRESHOLD_FT[key]
                        if bound > 0:
                            # "more than 100 feet" — the real distance is
                            # greater than the figure. It only settles the
                            # question when the figure already reaches the
                            # threshold; "more than 50 feet" could be either
                            # side of 100.
                            if measured >= threshold:
                                found[key] = False
                        elif bound < 0:
                            # "within 50 feet" — less than the figure. Settles
                            # it only when the figure is at or under the line.
                            if measured <= threshold:
                                found[key] = True
                        else:
                            found[key] = measured <= threshold
                        # Always stop here. Somebody who gave a distance has
                        # answered the question; if their answer does not
                        # settle it, the honest result is UNKNOWN. Falling
                        # through would let the mere word "creek" assert one
                        # within 100 feet of a lot the applicant just told us
                        # is more than fifty feet away.
                        if key not in found and refused is not None:
                            refused.add(key)
                        continue

            # A distance that clears the threshold turns the assertion around.
            if asserted and far and key in _PROXIMITY_FACTS:
                found[key] = False
                continue
            if asserted:
                if key in _DENIAL_STICKS_WITHIN_A_MESSAGE and found.get(key) is False:
                    continue
                found[key] = True
            elif denied:
                found[key] = False

    return found


def apply_answer_to_pending(
    text: str, pending_key: Optional[str]
) -> dict[str, Any]:
    """
    Interpret a bare "yes" / "no" against whatever was last asked.

    Without this, answering the builder's own question is the one thing the
    extractor cannot understand — the phrasing is in the question, not the
    answer.
    """
    if not pending_key:
        return {}
    if _AFFIRM.match(text):
        return {pending_key: True}
    if _DENY.match(text):
        return {pending_key: False}
    # A bare number answering a numeric question.
    m = re.match(r"^\s*([\d,]+(?:\.\d+)?)\s*(?:sq|square|sf|ft)?\.?\s*$", text.strip())
    if m and pending_key.endswith(("_sqft", "_count", "_built")):
        value = _to_float(m.group(1))
        if value is not None:
            return {pending_key: int(value) if pending_key.endswith(("_count", "_built")) else value}
    return {}


# ── "I don't know" ───────────────────────────────────────────────────────────
#
# Where to go and find the answer, per fact. Not knowing is the EXPECTED answer
# to most of these — a homeowner asked whether their lot is in the
# Wildland-Urban Interface is being asked to read a municipal hazard map, and
# the honest reply to "unsure" is a place to look, not a complaint about
# phrasing.
#
# Every entry is deliberately true in any US city. FEMA's map service is
# national; appraisal-district records, plats and 811 exist everywhere. The
# temptation is to name each city's own map viewer, and that is the `R- 434`
# mistake waiting to happen: four cities, one verified URL, three invented
# ones, printed under an authoritative-sounding sentence. Where a city's own
# tool is the right answer, the city's review reason already says so.
FACT_HELP: dict[str, str] = {
    "in_wildland_urban_interface": (
        "This is a mapped designation, not a judgement call — your city or "
        "county publishes a Wildland-Urban Interface or fire-hazard-severity "
        "map, and the fire marshal's office will read it for you over the "
        "phone. Rule of thumb while you find out: an interior lot with houses "
        "on every side is almost never in it; a lot backing onto a greenbelt, "
        "canyon, preserve or open brush often is."
    ),
    "in_or_near_floodplain": (
        "Look the address up on FEMA's Flood Map Service Center "
        "(msc.fema.gov) — it is free and covers the whole country. Your "
        "mortgage servicer also knows, because flood insurance is escrowed "
        "when a lender requires it."
    ),
    "within_100ft_of_creek": (
        "Any satellite map will show a creek or drainage channel behind the "
        "lot. What is easy to miss is a culverted or seasonal one, so it is "
        "worth asking a neighbour who has been there a while."
    ),
    "near_hazardous_pipeline": (
        "Transmission lines are marked above ground with yellow or orange "
        "posts along an easement. The National Pipeline Mapping System "
        "(npms.phmsa.dot.gov) shows them by address, and calling 811 before "
        "you dig is free and required anyway."
    ),
    "in_historic_district": (
        "Your city's preservation office or historic-district map answers "
        "this, and the answer is about the DISTRICT, not the age of the "
        "house — an old house outside a district is a different question from "
        "a new house inside one."
    ),
    "on_septic_system": (
        "If you get a monthly wastewater or sewer charge on your water bill, "
        "you are on city sewer. A septic tank means a lid or two in the yard "
        "and a pump-out every few years."
    ),
    "year_built": (
        "The county appraisal district or assessor record lists it by address, "
        "free and online. Your closing paperwork has it too."
    ),
    "lot_area_sqft": (
        "The appraisal-district record, the plat, or the survey from your "
        "closing packet. A rough length by width is enough to get started — "
        "say so and I will treat it as approximate."
    ),
    "trees_on_or_adjacent_site": (
        "Measure around the trunk with a tape at chest height and divide by "
        "3.14 to get the diameter. If it takes two people to reach around it, "
        "it is almost certainly big enough to matter."
    ),
    "impervious_area_sqft": (
        "Roof footprint plus driveway plus patios and walkways. Pacing it out "
        "is fine at this stage — the site plan will carry the real number."
    ),
    "storm_inlet_within_10ft": (
        "Stand at the end of your driveway and look along the curb for a grate "
        "or a kerb opening. This one you can answer in a minute."
    ),
    "exceeds_prescriptive_spans": (
        "If you do not have drawings yet, nobody knows this — it is a question "
        "for whoever designs the addition. Leave it and come back."
    ),
}

#: Said when a fact has no specific lookup. Deliberately short.
_GENERIC_HELP = (
    "Nobody expects you to know all of these off the top of your head."
)


def _consequence_of_not_knowing(
    project: PermitProject, key: str
) -> Optional[str]:
    """
    What staying unknown actually costs, read off THIS city's reviews.

    Derived rather than written per fact, so it names the right department in
    every jurisdiction and cannot go stale when a city's triggers change. The
    honest headline is that it costs very little: an unresolved review is a
    question still open, not a rejection, and the whole design keeps it that
    way rather than guessing.
    """
    blocked = [
        t.name
        for t in project.triggers()
        if t.is_unknown and key in t.resolves_with
    ]
    if not blocked:
        return None
    names = " and ".join(blocked) if len(blocked) <= 2 else (
        ", ".join(blocked[:-1]) + f" and {blocked[-1]}"
    )
    one = len(blocked) == 1
    return (
        f"Leaving it open keeps {names} unresolved and keeps anything "
        f"{'that review' if one else 'those reviews'} require"
        f"{'s' if one else ''} on your document list. That is a safe place to "
        f"leave it — I will not guess, and nothing else stops."
    )


def _ignorance_reply(project: PermitProject, key: Optional[str]) -> list[str]:
    """
    The reply when somebody says they do not know.

    This branch did not exist. "Unsure" fell through to the catch-all for an
    unparseable message and answered a perfectly good answer with "I couldn't
    pull anything concrete out of that. I'm matching on specific phrasings
    right now" — which blames the user for the phrasing, leaks how extraction
    works, and offers no way forward. It was also becoming untrue: the model
    extractor reads plain English, and it correctly finds nothing in "unsure",
    because there is nothing in it to find.

    Nothing is recorded here. An admission of ignorance must never become a
    value, which is the whole point of the tri-state.
    """
    lines = ["No problem — that one is genuinely hard to know."]

    help_text = FACT_HELP.get(key or "")
    if help_text:
        lines.append("")
        lines.append(f"**How to find out:** {help_text}")
    else:
        lines.append("")
        lines.append(_GENERIC_HELP)

    if key:
        consequence = _consequence_of_not_knowing(project, key)
        if consequence:
            lines.append("")
            lines.append(consequence)

    return lines


# ── Reply assembly ───────────────────────────────────────────────────────────


def _describe_envelope(project: PermitProject) -> list[str]:
    env = project.envelope()
    lines: list[str] = []

    if env.blocked:
        return lines

    lines.append(
        f"**Envelope** — FAR {env.far_percent:.1f}% "
        f"({env.gfa_allowance_sqft:,.0f} sq ft allowed"
        + (", Subchapter F" if env.subchapter_f_applies else f", HOME at {env.unit_count} units")
        + ")"
    )
    for check in env.checks:
        if check.passes is None:
            lines.append(f"  - {check.name}: not evaluated — {check.note}")
        elif check.passes:
            lines.append(
                f"  - {check.name}: {check.proposed:,.0f} / {check.limit:,.0f} "
                f"{check.unit} — clears with {check.headroom:,.0f} to spare"
            )
        else:
            lines.append(
                f"  - {check.name}: {check.proposed:,.0f} / {check.limit:,.0f} "
                f"{check.unit} — **over by {abs(check.headroom):,.0f}**"
            )
    return lines


def _describe_new_triggers(
    before: dict[str, str], after: tuple[Any, ...]
) -> list[str]:
    """Only report reviews whose status actually changed this turn."""
    lines: list[str] = []
    for t in after:
        was = before.get(t.key)
        if was == t.status:
            continue
        if t.status == "triggered":
            lines.append(f"**{t.name}** now applies — {t.reason}")
        elif was == "triggered" and t.status == "not_triggered":
            lines.append(f"**{t.name}** no longer applies — {t.reason}")
    return lines


#: A number followed by a square-footage unit, anywhere in the message.
_MEASUREMENT_RE = re.compile(
    r"([\d,]+(?:\.\d+)?)\s*(?:sq\.?\s*ft\.?|sqft|sf|square\s+feet)",
    re.IGNORECASE,
)


def unclaimed_measurements(
    user_text: str, extracted: dict[str, Any]
) -> tuple[float, ...]:
    """
    Square footages the user stated that we did not record.

    Total extraction failure already announces itself. PARTIAL failure did not,
    and that is the dangerous half: told "the address is 1802 W 39th St and I
    think the lot is about 7405 square feet", the builder replied "Got it —
    address = 1802 W 39th St" and dropped the lot area in silence. The user has
    no reason to doubt a confirmation that names one of the two things they
    said, so they move on believing a number is on file that is not. It
    resurfaces much later as an envelope that will not compute, with nothing
    connecting the two moments.

    Patterns can always be widened — and were — but no pattern set covers every
    phrasing, so the honest move is to notice a measurement went by unclaimed
    and say which one. Comparing VALUES rather than spans keeps this robust: it
    does not matter which pattern matched or how, only whether the number the
    user typed ended up somewhere.
    """
    seen: list[float] = []
    for raw in _MEASUREMENT_RE.findall(user_text or ""):
        try:
            seen.append(float(raw.replace(",", "")))
        except ValueError:
            continue
    if not seen:
        return ()

    kept = {
        float(v)
        for v in extracted.values()
        if isinstance(v, (int, float)) and not isinstance(v, bool)
    }
    # Order-preserving, de-duplicated, and only what is genuinely missing.
    out: list[float] = []
    for value in seen:
        if value not in kept and value not in out:
            out.append(value)
    return tuple(out)


def respond(project: PermitProject, user_text: str) -> str:
    """
    Process one user turn: extract, refresh, and report what moved.

    The reply reports *changes*, not the whole state. A chat that re-reads the
    entire project on every turn is unreadable by turn four, and the panel
    beside it already shows the full picture.
    """
    project.messages.append(ChatMessage(role="user", content=user_text))

    trigger_status_before = {t.key: t.status for t in project.triggers()}
    slots_required_before = {
        s.id for s in project.slots if s.applicability is Applicability.REQUIRED
    }

    pending = _last_pending_key(project)
    # Facts this message addressed and deliberately failed to settle.
    refused: set[str] = set()
    extracted = extract_facts(user_text, refused=refused)

    # Haiku fills only what the patterns missed, and only from spans it can
    # quote out of the user's own message. Ordering matters both ways: the
    # regex result goes in first so a pattern that fired stays authoritative,
    # and the pending-question answer goes in LAST so that a bare "yes" still
    # belongs to the question that was actually asked. Any failure inside the
    # model call returns {} and leaves the deterministic answer standing.
    # Skipped for a message that is only a question. There is nothing in it to
    # extract, and asking the extractor anyway spent a model call to be told
    # so — usually by returning prose, which logged "returned non-JSON" on
    # every question a user asked.
    if not contains_question(user_text) or statement_sentences(user_text.lower()).strip():
        from_model = extract_with_model(user_text, extracted)
        # A fact the patterns REFUSED is not a gap for the model to fill.
        #
        # `extract_with_model` fills anything absent from the regex result, and
        # a deliberate "this measurement does not settle it" looks exactly like
        # "never considered". So "The creek is more than 50 feet away" — which
        # leaves proximity to a 100-foot line genuinely open — came back from
        # Haiku as "no creek within 100 ft", and the applicant read a
        # confirmation of something nobody had established.
        for key in refused:
            if from_model.pop(key, None) is not None:
                log.info(
                    "[builder] model answered %s after the patterns refused it",
                    key,
                )
        extracted.update(from_model)

    extracted.update(apply_answer_to_pending(user_text, pending))

    # A NUMERIC question, answered in a sentence.
    #
    # `apply_answer_to_pending` only accepts a figure standing alone on the
    # line — "2400", or "2400 sq ft". Asked "roughly how much of the lot is
    # hard surface, in square feet?", a homeowner answering in the register
    # the question invites ("somewhere around 2,400 square feet I think — the
    # house footprint, the driveway, a walkway and a small patio") had the
    # number thrown away and was told "2,400 sq ft did not land — I could not
    # tell what that measures", immediately below the builder's own question
    # asking for exactly that measurement.
    #
    # Requiring EXACTLY ONE unclaimed figure is what makes this safe. A number
    # any pattern recognised is already claimed and never reaches here, so
    # "the lot is 6,000" while impervious cover is pending still lands as the
    # lot; and two loose numbers stay ambiguous rather than one of them being
    # silently attached to the question.
    if pending and pending.endswith("_sqft") and pending not in extracted:
        loose = unclaimed_measurements(user_text, extracted)
        if len(loose) == 1:
            extracted[pending] = loose[0]

    for key, value in extracted.items():
        project.facts.set(key, value, Provenance.USER)
    project.refresh()

    parts: list[str] = []

    if extracted:
        learned = ", ".join(
            describe_fact(k, v) for k, v in sorted(extracted.items())
        )
        parts.append(f"Got it — {learned}.")
        missed = unclaimed_measurements(user_text, extracted)
        if missed:
            numbers = " and ".join(f"{v:,.0f} sq ft" for v in missed)
            plural = len(missed) > 1
            # Say what did not land, then ASK. The previous wording dictated
            # the phrasings back at the user — 'Say it as "the lot is N sq ft"'
            # — which reads as filling in the system's form rather than
            # answering a person, and a tester flagged it as internal syntax
            # showing through. Naming the number is the useful half; the
            # template was not.
            # Offer the PENDING measurement as one of the choices.
            #
            # The three options were a fixed string, so the disambiguation
            # could not name the thing that had just been asked for: the
            # builder asked for impervious cover, got a figure it could not
            # place, and offered "the lot, the existing house, or what you are
            # adding" — a list with the right answer missing. A user who picks
            # none of three wrong options has no move left.
            options = "the lot, the existing house, or what you are adding"
            label = (FACT_READBACK.get(pending or "") or {}).get("label")
            if label and pending and pending.endswith("_sqft"):
                options = f"{label}, {options}"
            parts.append(
                f"{numbers} did not land — I could not tell "
                f"{'what those measure' if plural else 'what that measures'}. "
                f"Is it {options}?"
            )
    elif (answered := _answer_if_asking(project, user_text)):
        # A QUESTION, answered from this project's own state. Checked BEFORE
        # the ignorance branch: a question mark is what a question ends with,
        # and treating it as a shrug answered "What does gross floor area
        # mean?" with "that one is genuinely hard to know".
        parts.append(answered)
    elif is_bare_admission(user_text):
        # A stated "I don't know" is an ANSWER, and the most common one for the
        # mapped facts. It just is not a value, so it lands here with nothing
        # extracted — where it used to be treated as an unparseable message.
        parts.extend(_ignorance_reply(project, pending))
    else:
        # Genuinely could not read it. Say that without narrating the
        # extractor: "I'm matching on specific phrasings right now" told the
        # user about the implementation, blamed their wording, and stopped
        # being true once the model extractor landed.
        parts.append(
            "I didn't catch a fact in that one. Plain statements land best — "
            '"the lot is 7,405 sq ft", "built in 1954", "adding 380 sq ft" — '
            "and if you don't know something, saying so is a fine answer."
        )

    trigger_lines = _describe_new_triggers(trigger_status_before, project.triggers())
    if trigger_lines:
        parts.append("")
        parts.extend(trigger_lines)

    slots_required_after = {
        s.id for s in project.slots if s.applicability is Applicability.REQUIRED
    }
    newly_required = slots_required_after - slots_required_before
    if newly_required:
        names = [s.name for s in project.slots if s.id in newly_required]
        parts.append("")
        parts.append("**Added to your packet:** " + "; ".join(names))

    no_longer = slots_required_before - slots_required_after
    if no_longer:
        names = [s.name for s in project.slots if s.id in no_longer]
        parts.append("")
        parts.append("**No longer required:** " + "; ".join(names))

    env_lines = _describe_envelope(project)
    if env_lines:
        parts.append("")
        parts.extend(env_lines)

    # Ask something the user hasn't just been asked. Repeating the same
    # question verbatim because it went unanswered reads as not listening —
    # and the fact is still in `next_questions`, so it will come back around.
    # Compared by FACT KEY, not by prompt text.
    #
    # It used to compare rendered strings, which worked only while every
    # question had exactly one wording. The moment prompts gained a per-city
    # rider, the stored base and the rendered base+rider stopped being equal,
    # the dedup silently never matched, and the builder asked the same question
    # every turn — the "frozen chatbot" a tester described after leaving flood
    # and historic status unresolved.
    #
    # The key was always the right thing to compare. Text equality was a proxy
    # that happened to hold.
    already_asked = _recently_asked(project, depth=2)
    deferred = _deferred_question_keys(project)
    keys = project.next_question_keys(limit=50)
    remaining = [k for k in keys if k not in deferred]
    fresh = [k for k in remaining if k not in already_asked]
    chosen = fresh[0] if fresh else (remaining[0] if remaining else None)
    if chosen is not None:
        parts.append("")
        parts.append(prompt_for(project.jurisdiction, chosen))
    else:
        blocking = project.blocking_slots()
        parts.append("")

        # "I have everything I can compute" was said whenever `remaining` came
        # back empty — but `remaining` has the DEFERRED questions filtered out,
        # and the Next panel does not filter them, because deferral is
        # conversation state and the payload is built from the project. So the
        # chat announced it had everything while the panel beside it still
        # asked for the tree measurement the user had set aside.
        #
        # Filtering both views properly means moving deferral onto the project;
        # until then the message stops claiming what the panel contradicts.
        set_aside = [k for k in keys if k in deferred]
        still_open = (
            f" — apart from {len(set_aside)} question"
            f"{'s' if len(set_aside) != 1 else ''} you set aside, still in the panel"
            if set_aside else ""
        )
        if blocking:
            parts.append(
                f"I have everything I can compute{still_open}. {len(blocking)} document"
                f"{'s' if len(blocking) != 1 else ''} still need"
                f"{'' if len(blocking) != 1 else 's'} to be produced — see the panel."
            )
        elif set_aside:
            parts.append(
                f"Every required slot is filled. {len(set_aside)} question"
                f"{'s' if len(set_aside) != 1 else ''} you set aside "
                f"{'are' if len(set_aside) != 1 else 'is'} still in the panel."
            )
        else:
            parts.append("Every required slot is filled.")

    reply = "\n".join(parts)
    project.messages.append(ChatMessage(role="assistant", content=reply))
    return reply


def _answer_if_asking(project: PermitProject, user_text: str) -> Optional[str]:
    """
    Answer a question from the project's own state, or return None.

    Gated on the message actually READING as a question, so an ordinary
    unparseable statement still gets the "say it plainly" reply rather than a
    model call and a paragraph of guesswork. The model is only ever given this
    project's facts, triggers and document list — it is not asked to know
    anything about permits, because a fluent sentence about the wrong city's
    code is indistinguishable from a right one.
    """
    if not contains_question(user_text):
        return None
    from .assist import answer_question

    return answer_question(project, user_text)


def _recently_asked(project: PermitProject, depth: int = 2) -> set[str]:
    """Prompts the builder used in its last `depth` turns."""
    asked: set[str] = set()
    seen_turns = 0
    for msg in reversed(project.messages):
        if msg.role != "assistant":
            continue
        seen_turns += 1
        if seen_turns > depth:
            break
        for key, prompt in FACT_PROMPTS.items():
            if prompt in msg.content:
                asked.add(key)
    return asked


def _deferred_question_keys(project: PermitProject) -> set[str]:
    """Facts the homeowner explicitly left unknown earlier in this chat.

    Unknown is a valid answer. Keeping the fact tri-state but forgetting that
    the person already answered made the builder promise "safe place to leave
    it" and then ask again two turns later. A correction can still be stated
    at any time; this only stops the builder from prompting for the same
    unresolved fact again.
    """
    deferred: set[str] = set()
    pending: Optional[str] = None
    for msg in project.messages:
        if msg.role == "assistant":
            pending = next(
                (key for key, prompt in FACT_PROMPTS.items() if prompt in msg.content),
                None,
            )
            continue
        if pending is not None and admits_ignorance(msg.content):
            deferred.add(pending)
        pending = None
    return deferred


def _last_pending_key(project: PermitProject) -> Optional[str]:
    """
    Which fact the builder's last question was about.

    Reverse-maps the prompt text back to its key. Crude, and correct as long as
    prompts stay unique — which `FACT_PROMPTS` guarantees by being a dict keyed
    on the fact.
    """
    for msg in reversed(project.messages):
        if msg.role != "assistant":
            continue
        for key, prompt in FACT_PROMPTS.items():
            if prompt in msg.content:
                return key
        return None
    return None


def opening_message(project: PermitProject) -> str:
    """
    The builder's first turn, before the user has said anything.

    Every fact in here is read off the project. It used to open with "I'll
    build an **Austin residential addition** permit packet with you (`R- 434
    Addition & Alterations`)" and "Austin runs up to **eleven** parallel
    reviews" — for every city and every permit type, because the frontend
    hardcoded `create('austin', 'addition')` and no other pair was ever
    constructed. The first sentence a San Francisco homeowner read named the
    wrong city and an Austin form number.

    The matrix's Austin-leak sweep did not catch it: this function is called by
    the API route rather than by `respond()`, and the harness replays
    `respond()`. See `test_opening_message_is_jurisdiction_specific`.

    `R- 434` is deliberately gone rather than generalised. It is Austin's
    application form and no equivalent is carried per pair anywhere in the
    registry, so the honest options were to drop it or to invent three. A
    confidently wrong form number is worse than none — the applicant puts it on
    the cover sheet.
    """
    from ..agents.jurisdictions import display_name_for as city_label
    from ..agents.workflows import display_name_for as type_label

    city = city_label(project.jurisdiction)
    permit_label = type_label(project.jurisdiction, project.permit_type)
    scope = f"{city} {permit_label}" if permit_label else city

    # The real number for THIS city, not a constant. Austin runs eleven, San
    # José twelve, New York seventeen.
    review_count = len(project.triggers())

    lines = [
        f"I'll build your {scope} permit packet with you.",
        "",
        f"Your packet has **{sum(1 for s in project.slots if s.applicability is Applicability.REQUIRED)} "
        f"required documents** to start, plus "
        f"{len(project.unresolved_slots())} more that depend on your scope. "
        "That list comes from the same checklist our scanner grades against. "
        "The permitting authority can still request project-specific items "
        "during review, so treat this as a pre-check rather than a guarantee.",
        "",
        f"{city} runs up to {review_count} parallel reviews on one "
        "application. Tell me about the project and I'll work out which ones "
        "you've triggered.",
        "",
        FACT_PROMPTS["address"],
    ]
    reply = "\n".join(lines)
    project.messages.append(ChatMessage(role="assistant", content=reply))
    return reply
