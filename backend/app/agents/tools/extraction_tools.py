"""
Field extraction tools for the Field Validator Agent.

Pass 1 — Regex extractors: address, APN, square footage, dates, signatures.
Pass 2 — LLM extractor: owner name, applicant, contractor, ADU description.

All extractors return a list of FieldOccurrence dicts so every value is
traced back to the exact filename and page number that produced it.
"""

from __future__ import annotations

import json
import os
import re
from typing import Any, Optional

from ...core.llm import call_claude
from langchain_core.tools import tool

MODEL = "claude-sonnet-4-6"

# ── regex patterns ────────────────────────────────────────────────────────────

# Street address — number + name + suffix (broad; filters noise in cross-check)
#: Street suffixes and house-number shapes, in ONE place.
#:
#: There were two address readers with two different lists — this one, and the
#: builder's in `builder/conversation.py`. The builder knew "Bend"; this one did
#: not. So a builder project on 1712 Mockingbird Bend produced a drafted
#: application carrying the address, and the scan of that very packet reported
#: "Property address not found" and deducted for it. The applicant had supplied
#: the address, the product had printed it, and the product then could not read
#: its own output.
#:
#: Hyphenated house numbers are the other half: "222-15 Hillside Ave" is one
#: Queens address, and requiring digits-then-space read it as "15 Hillside Ave"
#: — a different house on the same street.
STREET_SUFFIXES = (
    r"St(?:reet)?|Ave(?:nue)?|Blvd|Boulevard|Rd|Road|Dr(?:ive)?|Ln|Lane"
    r"|Way|Ct|Court|Pl(?:ace)?|Cir(?:cle)?|Hwy|Highway|Ter(?:race)?"
    r"|Bend|Trl|Trail|Pkwy|Parkway|Cove|Cv|Run|Path|Loop|Row|Walk|Pass"
    # "2604 Example Hollow" produced no address at all, in both readers, so the
    # Austin project's application draft and handoff both printed "—".
    r"|Hollow|Holw|Ridge|Rdg|Crossing|Xing|Bluff|Creek|Crk|Glen|Grove|Grv"
    r"|Knoll|Meadow|Mdw|Point|Pt|Vista|Vw|View|Springs?|Spg|Hill|Hls|Hills"
    # A street type has to be a word that is ONLY a street type here.
    #
    # This list is matched against arbitrary prose, so a suffix that is also a
    # common noun invents addresses out of sentences. Adding "Sq" for Square
    # did exactly that: "the lot is 7405 SQ ft and the house is 1680 SQ" parsed
    # as one address and the real measurements went unrecorded. Bare
    # abbreviations and everyday nouns — Bay, Green, Gate, Park, Rest, Key,
    # Well, Ways — are out for the same reason, however real they are as street
    # types somewhere.
    #
    # "31-42 Juniper Mews" is why the list grew: a New York report said "No
    # address provided" for a project whose address was in its first sentence.
    r"|Mews|Close|Crescent|Commons|Landing|Heights|Highlands|Junction"
    r"|Manor|Orchard|Village|Plaza|Turnpike|Expressway|Freeway"
    r"|Alley|Gardens|Estates|Harbor|Haven|Island|Valley|Summit|Ferry|Forest"
)
#: Tokens that mean the words between a number and a "street type" are not a
#: street name.
#:
#: Growing the suffix list is whack-a-mole, and it hit twice in one sitting:
#: "Sq" made "the lot is 7405 SQ ft ..." an address, and dropping it left
#: "Square", which made "1,920 SQUARE feet and the added floor area is 0
#: SQUARE" an address — house number 920, street name "square feet and the
#: added floor area is 0". The real measurements went unrecorded both times.
#:
#: A street NAME does not contain digits or units. Checking that kills the
#: whole class instead of whichever word comes next.
_UNIT_WORDS = re.compile(r"\b(?:sq|sf|ft|feet|foot|square|acres?)\b", re.I)

#: A whole digit run, and whether it carries an ordinal suffix.
#:
#: Matching the run entire rather than lookahead-ing off `\d+`: greedy digits
#: backtrack, so `\d+(?!th)` happily matches the "3" of "39th" and declares it
#: loose. West 39th Street is a street name; "…floor area is 0" is not.
_DIGIT_RUN = re.compile(r"\b\d[\d,]*(st|nd|rd|th)?\b", re.I)


def looks_like_a_street_name(name: str) -> bool:
    """
    Could this text between a house number and a street type be a street name?

    A street name has no units in it, and any digits it does have belong to an
    ordinal — West 39th Street is a street, "square feet and the added floor
    area is 0" is not.
    """
    text = name or ""
    if _UNIT_WORDS.search(text):
        return False
    return all(m.group(1) for m in _DIGIT_RUN.finditer(text))


HOUSE_NUMBER = r"\d{1,6}-\d{1,6}|\d{2,5}"

_ADDRESS_RE = re.compile(
    rf"\b({HOUSE_NUMBER})\s+([A-Za-z0-9][a-zA-Z0-9\s\.\'-]{{2,40}}?)"
    rf"\s+({STREET_SUFFIXES})\b",
    re.IGNORECASE,
)

# APN formats: 123-45-678 or 123-456-789
_APN_RE = re.compile(r'\b(\d{3}[-–]\d{2,3}[-–]\d{3})\b')

# Square footage: 850 sq ft / 1,200 sqft / 850 SF / 850 square feet
_SQFT_RE = re.compile(
    r'\b(\d{1,4}(?:,\d{3})?)\s*(?:sq\.?\s*ft\.?|sqft|square\s+feet|s\.f\.|SF)\b',
    re.IGNORECASE,
)

# Dates: MM/DD/YYYY or Month D, YYYY
_DATE_RE = re.compile(
    r'\b(\d{1,2}/\d{1,2}/\d{2,4}'
    r'|(?:Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)\w*\.?\s+\d{1,2},?\s+\d{4})\b',
    re.IGNORECASE,
)

# Signature indicators (word boundary safe)
_SIG_RE = re.compile(
    r'\b(signature|signed|sign here|owner signature|applicant signature'
    r'|authorized signature|wet signature|digitally signed|docusign)\b',
    re.IGNORECASE,
)


# ── Tier 1: regex extractors (exposed as LangChain tools) ─────────────────────

@tool
def extract_addresses(text: str, filename: str, page_number: int) -> list[dict]:
    """
    Extract property address candidates from a page of text.
    Returns list of FieldOccurrence dicts.
    """
    results = []
    for m in _ADDRESS_RE.finditer(text):
        # Same guard the builder uses: a street name has no digits or units.
        if not looks_like_a_street_name(m.group(2)):
            continue
        value = m.group(0).strip()
        if len(value) < 10:
            continue
        before = text[max(0, m.start() - _TITLE_BLOCK_WINDOW): m.start()]
        after = text[m.end(): m.end() + _TITLE_BLOCK_WINDOW]
        occ = _occurrence("address", value, filename, page_number)
        # A hint, not the raw text: storing the window itself would push page
        # content into extracted_fields and out into the report payload.
        if _is_title_block_address(before, after):
            occ["source_hint"] = "title_block"
        results.append(occ)
    return results


@tool
def extract_apn(text: str, filename: str, page_number: int) -> list[dict]:
    """Extract APN (Assessors Parcel Number) candidates from page text."""
    return [
        _occurrence("apn", m.group(1), filename, page_number)
        for m in _APN_RE.finditer(text)
    ]


#: What a square-footage figure on a sheet is ABOUT.
#:
#: A residential plan carries several areas and only one of them is the work:
#: the lot, the house as it stands, the house afterwards, and the piece being
#: added. Reading them as one undifferentiated pool means the lot argues with
#: the house and the extractor reports a conflict that is not one.
#:
#: Same rule as `austin_review._classify_sqft_figures`: each MARKER claims its
#: nearest figure, not the other way round, because "1,650 SQ FT ... LOT AREA:
#: 2,500 SQ FT" puts a label nearer to the wrong number about half the time.
_AREA_MARKERS: dict[str, tuple[str, ...]] = {
    "lot": ("lot area", "lot:", "site area", "parcel", "zoning lot",
            "impervious", "lot coverage", "rear yard", "front yard"),
    "existing": ("existing", "as-built", "as built", "present floor area"),
    "proposed": ("proposed", "total after", "new total", "resulting"),
    "addition": ("addition", "added", "new area", "bump-out", "bump out",
                 "converted", "conversion", "new construction area"),
    # A LIMIT, not a measurement of anything built. "FAR: 1,746 / 2,840 sq ft
    # allowed" states what zoning permits, and the builder's own accepted
    # tabulation sheet prints exactly that — so the allowance went into the
    # pool as a project area and a correct Austin packet was told its addition
    # area was "620 vs 2300 vs 2800".
    "allowance": ("allowed", "allowance", "maximum", "max ", "limit",
                  "permitted", "cap", "up to", "not to exceed", "budget"),
    # Individual rooms. Never the permitted area when the sheet also states a
    # project area — "New primary bedroom 214 sq ft" is a room on a drawing
    # that says the addition is 620.
    #
    # Deliberately excludes "garage" and "kitchen": a garage conversion and a
    # kitchen remodel are permitted BY those rooms, so their area is the
    # project area, and demoting it would leave those packets with none.
    "room": ("bedroom", "bathroom", "powder room", "closet", "laundry",
             "living room", "dining room", "den", "office", "hallway",
             "pantry", "mudroom", "ensuite", "en-suite"),
}

#: How close a marker must sit AFTER a figure to be describing that figure.
#:
#: "(620 sq ft added)" puts the label on the far side of the number it labels.
#: Forward-only matching handed "added" to the NEXT figure on the sheet — the
#: 214 sq ft bedroom — so a drawing stating a 620 sq ft addition four words
#: from the top reported its addition as 214, and the intake/drawing backstop
#: had nothing true to compare against. A trailing label within a few
#: characters is the strongest claim there is, stronger than any forward one.
_TRAILING_LABEL_CHARS = 4

#: What separates a trailing label from the start of the next statement.
_CLAUSE_BREAK = re.compile(r"[.;,\n|]")

#: The only markers allowed to claim a figure they FOLLOW.
#:
#: These are past participles — they complete the phrase the number is in
#: ("620 sq ft added"). Every other marker is a heading and always precedes its
#: value: "LOT AREA: 7,405", "EXISTING HOUSE 1,520". Letting those trail was a
#: regression the suite caught immediately — in
#: "CONVERTED AREA: 400 SQ FT  EXISTING HOUSE 1,520 SQ FT" the word EXISTING
#: sits two spaces after the 400 with no punctuation between, and claimed it.
_POST_POSITIVE_MARKERS = frozenset({"added", "converted"})

#: Plausible floor areas, in square feet.
#:
#: This was `300 <= val <= 1500`, a window sized for a San José ADU and never
#: revisited as the product took on additions, remodels, whole houses and lot
#: areas. On a real New York rear addition every single figure on the sheet
#: fell outside it — the 140 sq ft addition below, and the 1,650 existing,
#: 1,790 proposed and 2,500 lot above — so the scan reported the project area
#: missing while the drawing stated it four different ways. It was read as an
#: OCR problem; the OCR was fine.
_MIN_PLAUSIBLE_SQFT = 40
_MAX_PLAUSIBLE_SQFT = 25000


def _classify_area(text: str, figures: list[tuple[int, int, int]]) -> list[str | None]:
    """Tag each (value, start, end) figure with the nearest area marker's kind."""
    # A label on a drawing precedes its value: "LOT AREA: 2,500 SQ FT",
    # "EXISTING FIRST FLOOR AREA: 1,650 SQ FT". Nearest-in-either-direction
    # gets this wrong constantly, because the previous figure's digits sit
    # closer to the label than the value it introduces — "CONVERTED AREA: 400
    # SQ FT  EXISTING HOUSE 1,520 SQ FT" attached "existing" to the 400.
    #
    # So a marker claims the next figure AFTER it, and only looks backwards
    # when there is nothing after — with a penalty, so a genuine forward claim
    # from a more distant marker still wins.
    _BACKWARD_PENALTY = 1000
    claims: dict[int, tuple[int, str]] = {}
    lowered = text.lower()
    for kind, markers in _AREA_MARKERS.items():
        for marker in markers:
            start = 0
            while (at := lowered.find(marker, start)) != -1:
                end = at + len(marker)
                nearest, best = None, 10 ** 6
                for i, (_, f_start, f_end) in enumerate(figures):
                    if (
                        marker in _POST_POSITIVE_MARKERS
                        and 0 <= at - f_end <= _TRAILING_LABEL_CHARS
                        # …and in the same breath. "620 sq ft. Existing house
                        # 1,680" also puts a marker four characters after a
                        # figure, and it belongs to the sentence it starts,
                        # not the one it follows — which handed the addition's
                        # 620 to "existing" and dropped it.
                        and not _CLAUSE_BREAK.search(text[f_end:at])
                    ):
                        # "620 sq ft added" — the label is on the far side of
                        # the number it labels. Nothing beats being adjacent.
                        distance = -1
                    elif f_start >= end:
                        distance = f_start - end
                    elif at > f_end:
                        distance = (at - f_end) + _BACKWARD_PENALTY
                    else:
                        distance = 0
                    if distance < best:
                        nearest, best = i, distance
                if nearest is not None:
                    prior = claims.get(nearest)
                    if prior is None or best < prior[0]:
                        claims[nearest] = (best, kind)
                start = end
    return [claims[i][1] if i in claims else None for i in range(len(figures))]


@tool
def extract_sqft(text: str, filename: str, page_number: int) -> list[dict]:
    """
    Square footages that describe THE WORK, from page text.

    Lot and existing areas are dropped rather than pooled: neither is the area
    being permitted, and mixing them in makes a coherent sheet look
    self-contradictory. Where a sheet labels both an addition and a proposed
    total, the addition is the work — 140 sq ft of new floor area, not the
    1,790 the house becomes.
    """
    figures: list[tuple[int, int, int]] = []
    for m in _SQFT_RE.finditer(text):
        val = int(m.group(1).replace(",", ""))
        if _MIN_PLAUSIBLE_SQFT <= val <= _MAX_PLAUSIBLE_SQFT:
            figures.append((val, m.start(1), m.end()))
    if not figures:
        return []

    kinds = _classify_area(text, figures)
    addition = [f for f, k in zip(figures, kinds) if k == "addition"]
    # A room area is only demoted when the sheet states a project area too.
    # On a page that lists nothing but rooms, a room area is the best figure
    # available and dropping it would report the drawing as stating none.
    has_project_area = any(k in ("addition", "proposed", "existing") for k in kinds)
    fallback_kinds = (None,) if has_project_area else (None, "room")
    keep = addition or [
        f for f, k in zip(figures, kinds)
        if k == "proposed" or k in fallback_kinds
    ]
    return [
        _occurrence("sqft", str(value), filename, page_number)
        for value, _, _ in keep
    ]


@tool
def extract_dates(text: str, filename: str, page_number: int) -> list[dict]:
    """Extract date values from page text."""
    return [
        _occurrence("date", m.group(1), filename, page_number)
        for m in _DATE_RE.finditer(text)
    ]


@tool
def extract_signature_presence(text: str, filename: str, page_number: int) -> list[dict]:
    """
    Detect signature fields in page text.
    Returns list of FieldOccurrence dicts (one per detected signature indicator).
    """
    return [
        _occurrence("signature", m.group(1), filename, page_number)
        for m in _SIG_RE.finditer(text)
    ]


# ── Tier 2: LLM extraction for NLP-hard fields ────────────────────────────────

_LLM_SYSTEM = """\
You are extracting structured fields from San José ADU permit documents.
Extract the requested fields from the provided page texts.

For each field, return every distinct occurrence you find — one entry per
page/document where the field appears. If a field is not found, return an
empty list for it.

Respond ONLY with valid JSON — no prose before or after:
{
  "owner_name":  [{"value": "<name>", "filename": "<file>", "page": <n>}],
  "applicant":   [{"value": "<name>", "filename": "<file>", "page": <n>}],
  "contractor":  [{"value": "<name>", "filename": "<file>", "page": <n>}],
  "adu_type":    [{"value": "<detached|attached|garage_conversion|jadu>",
                   "filename": "<file>", "page": <n>}],
  "adu_description": [{"value": "<brief description>", "filename": "<file>", "page": <n>}]
}"""


@tool
def extract_nlp_fields(pages_json: str, review_id: Optional[str] = None) -> dict:
    """
    Extract owner name, applicant, contractor, and ADU type from a JSON list
    of page dicts ({"filename", "page_number", "text"}).
    Returns {"owner_name": [...], "applicant": [...], "contractor": [...],
             "adu_type": [...], "adu_description": [...]}.
    """
    pages = json.loads(pages_json)
    if not pages:
        return {k: [] for k in ("owner_name", "applicant", "contractor", "adu_type", "adu_description")}

    pages_block = "\n\n".join(
        f"[{p['filename']} p.{p['page_number']}]\n{p['text'][:600]}"
        for p in pages
    )

    msg = call_claude(
        agent_name="field_validator",
        review_id=review_id,
        model=MODEL,
        max_tokens=1024,
        system=_LLM_SYSTEM,
        messages=[{
            "role": "user",
            "content": f"Extract fields from these permit document pages:\n\n{pages_block}",
        }],
    )

    raw = msg.content[0].text.strip()
    start, end = raw.find("{"), raw.rfind("}") + 1
    result = json.loads(raw[start:end])

    # Normalise to FieldOccurrence schema
    out: dict[str, list[dict]] = {}
    for field in ("owner_name", "applicant", "contractor", "adu_type", "adu_description"):
        raw_list = result.get(field, [])
        out[field] = [
            _occurrence(
                field,
                item.get("value", ""),
                item.get("filename", ""),
                int(item.get("page", 0)),
            )
            for item in raw_list
            if item.get("value", "").strip()
        ]
    return out


# ── cross-check ───────────────────────────────────────────────────────────────

# Addresses of the permitting authority itself. These are printed on the
# letterhead of city forms, so any packet containing a blank application picks
# them up and reports the permit office as a conflicting project address.
#
# This was not hypothetical: on a real Austin filing (case C15-2022-0004,
# 1012 Shelley Ave) we told the applicant their address conflicted with
# "6310 wilhelmina delco drive" — the City of Austin Permitting and Development
# Center, verified on p.2 of their own submittal. Matching is on the street
# number + name only, since the suffix and city vary between forms.
_AGENCY_ADDRESS_MARKERS: tuple[str, ...] = (
    "6310 wilhelmina delco",     # Austin Permitting and Development Center
    "200 e santa clara",         # San José City Hall / Permit Center
    "200 east santa clara",
    "1901 s alamo",              # Austin DSD (legacy address, still on old forms)
    "505 barton springs",        # Austin One Texas Center (legacy DSD)
    "280 broadway",              # NYC Department of Buildings HQ
    "1 centre street",           # NYC Landmarks Preservation Commission / Municipal Bldg
    "one centre street",
    "59-17 junction",            # DOB Queens borough office
    "210 joralemon",             # DOB Brooklyn borough office
)

# An extracted "address" that is really OCR wreckage. Large-format sheets
# routinely fuse adjacent text runs, producing values like
# "207 e 34principal house 3306 grooms street" — which we then presented to the
# user as one of their addresses. A digit immediately followed by letters, or
# more than one street number in a single value, means the extraction failed.
_OCR_FUSED_DIGIT_ALPHA = re.compile(r"\d(?=[a-z]{3,})", re.IGNORECASE)
# The mirror image, and the one that got through. Large sheets fuse a caption
# into the address below it: on 265 Cumberland Street the "1940s Tax Photo"
# caption merged with the borough line to produce
# "1940s NYC265 Cumberland Street", which the digit-then-letters rule cannot
# see because the join runs letters-then-digits. Two or more letters
# immediately followed by a digit, with no space, is not something a real
# street address does — "Apt 3B" and "Route 9W" keep their space.
_OCR_FUSED_ALPHA_DIGIT = re.compile(r"[A-Za-z]{2,}(?=\d)")
_STREET_NUMBER_RUN = re.compile(r"(?:^|\s)\d{2,6}(?=\s)")


# ── design-professional title-block addresses ─────────────────────────────────
#
# Every sheet of a real drawing set carries the architect's or engineer's own
# office address in the title block. On 265 Cumberland Street (Brooklyn) that is
# "Boschen Design, Architecture / 111 John Street, Suite 1235" repeated on all 17
# sheets — so the address cross-check reported the applicant's own architect as a
# conflicting project address on every NYC packet we ran.
#
# `_AGENCY_ADDRESS_MARKERS` cannot solve this: that list works because there are
# a handful of permit offices, whereas there is one architect's address per firm.
# The distinguishing signal is not the value, it is what sits next to it — a
# practice name, and usually a phone number. So addresses now carry a
# `source_hint` set at extraction time from the surrounding text.
#
# Deliberately conservative. Dropping the *project* address by mistake would
# hide a genuine conflict, which is worse than the noise it fixes, so a
# suppression needs a practice marker in the run-up AND no project-address label
# in that same window. When in doubt the occurrence is kept.
_TITLE_BLOCK_WINDOW = 70

_PRACTICE_MARKERS = re.compile(
    r"architect(?:s|ure)?\b|engineer(?:s|ing)?\b|\bdesign(?:s|ers?)?\b|"
    r"\bstudio\b|\bassociates\b|\bconsult(?:ing|ants?)\b|\bsurveyor\b|"
    r"\bexpediter\b|\bp\.?c\.?\b|\bpllc\b|\bl\.?l\.?p\.?\b|\bd\.?p\.?c\.?\b|"
    r"\ba\.?i\.?a\.?\b|\bprepared by\b|\bdrawn by\b",
    re.IGNORECASE,
)

# If any of these label the address, it is being *declared* as the project
# address and must never be suppressed, whatever else is nearby.
_PROJECT_ADDRESS_LABELS = re.compile(
    r"premises|project\s*(?:address|location)?\s*:|job\s*address|site\s*address|"
    r"property\s*address|\baddress\s*:|located\s*at|\bsite\s*:|\bproject\b",
    re.IGNORECASE,
)


# A practice marker alone is not enough. "design" is an ordinary English word on
# a drawing set — "Proposed ADU design at 1428 Lincoln Ave" would suppress the
# *project* address, which is the one failure mode worse than the noise being
# fixed. A real title block also carries contact details, so a second,
# independent signal is required.
_CONTACT_SIGNALS = re.compile(
    r"\(\d{3}\)\s*\d{3}[-.\s]?\d{4}|\b\d{3}[-.]\d{3}[-.]\d{4}\b|"   # phone
    r"\bsuite\b|\bste\.?\s*\d|\b\d+(?:st|nd|rd|th)\s+floor\b|\bfl\.\s*\d|"  # office unit
    r"\b[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}\b",                    # email
    re.IGNORECASE,
)


def _is_title_block_address(before: str, after: str) -> bool:
    """
    True when the surrounding text marks this as a design professional's own
    office address rather than the project address.

    Requires BOTH a practice marker in the run-up and a contact signal nearby,
    and is vetoed outright by any project-address label. Three conditions,
    because suppressing the project address hides a genuine conflict — when the
    evidence is partial the occurrence is kept and the reviewer sees the noise.
    """
    if _PROJECT_ADDRESS_LABELS.search(before):
        return False
    if not _PRACTICE_MARKERS.search(before):
        return False
    return bool(_CONTACT_SIGNALS.search(before) or _CONTACT_SIGNALS.search(after))


def _is_agency_address(value: str) -> bool:
    v = re.sub(r"[,\.]", "", (value or "").lower())
    v = re.sub(r"\s+", " ", v).strip()
    return any(marker in v for marker in _AGENCY_ADDRESS_MARKERS)


def _is_garbled_address(value: str) -> bool:
    """True when the value is extraction noise rather than an address."""
    v = (value or "").strip()
    if len(v) > 90:                                  # no real address is this long
        return True
    if _OCR_FUSED_DIGIT_ALPHA.search(v):             # "34principal"
        return True
    if _OCR_FUSED_ALPHA_DIGIT.search(v):             # "NYC265"
        return True
    if len(_STREET_NUMBER_RUN.findall(" " + v + " ")) > 1:   # two street numbers
        return True
    return False


def usable_address_occurrences(occurrences: list[dict]) -> tuple[list[dict], list[str]]:
    """
    Split address occurrences into ones worth comparing and ones to discard.

    Returned as a pair rather than filtered silently so the caller can log what
    was dropped — a suppression that leaves no trace is how a real inconsistency
    gets hidden by a tuning change nobody remembers making.
    """
    kept, dropped = [], []
    for o in occurrences:
        value = o.get("value", "")
        if o.get("source_hint") == "title_block":
            dropped.append(f"design professional's own address: {value}")
        elif _is_agency_address(value):
            dropped.append(f"agency address: {value}")
        elif _is_garbled_address(value):
            dropped.append(f"garbled extraction: {value}")
        else:
            kept.append(o)
    return kept, dropped


def cross_check_field(
    field_name: str,
    occurrences: list[dict],
) -> dict[str, Any]:
    """
    Compare all extracted occurrences of a field for consistency.
    Returns:
      {"consistent": bool, "unique_values": list, "occurrences": list}
    """
    if not occurrences:
        return {"consistent": True, "unique_values": [], "occurrences": [], "dropped": []}

    dropped: list[str] = []
    if field_name == "address":
        occurrences, dropped = usable_address_occurrences(occurrences)
        if not occurrences:
            # Everything we found was the permit office or OCR noise. That is a
            # "no address detected" situation, not a conflict — the missing-field
            # check downstream is the honest way to report it.
            return {"consistent": True, "unique_values": [], "occurrences": [],
                    "dropped": dropped}

    normalised = [_normalise_value(field_name, o["value"]) for o in occurrences]
    unique = list(dict.fromkeys(normalised))  # deduplicate, preserve order

    consistent = len(unique) <= 1

    # For sqft: consistent if the majority of OCCURRENCES (weighted, not unique
    # values) fall within 10% of the median occurrence value.  This handles plan
    # sets with many pages and multiple style options where a rare outlier value
    # (BTU label, stray dimension) appears once while the real ADU sqft repeats
    # across 5-10 pages.
    if not consistent and field_name == "sqft":
        try:
            occ_vals = sorted(int(_normalise_value("sqft", o["value"])) for o in occurrences)
            median = occ_vals[len(occ_vals) // 2]
            if median > 0:
                in_cluster = sum(1 for n in occ_vals if abs(n - median) / median <= 0.10)
                # Consistent if ≥ 60% of occurrences cluster near the median
                if in_cluster >= max(2, len(occ_vals) * 0.60):
                    consistent = True
        except (ValueError, ZeroDivisionError):
            pass

    return {
        "consistent": consistent,
        "unique_values": unique,
        "occurrences": occurrences,
        "dropped": dropped,
    }


# ── helpers ───────────────────────────────────────────────────────────────────

def _occurrence(field: str, value: str, filename: str, page_number: int) -> dict:
    return {
        "field": field,
        "value": value.strip(),
        "filename": filename,
        "page_number": page_number,
        "normalized": _normalise_value(field, value),
    }


def _normalise_value(field: str, value: str) -> str:
    v = value.strip().lower()
    if field == "address":
        # collapse whitespace, remove punctuation for comparison
        v = re.sub(r"[,\.]", "", v)
        v = re.sub(r"\s+", " ", v)
        # normalise common abbreviations
        v = re.sub(r"\bst\b", "street", v)
        v = re.sub(r"\bave\b", "avenue", v)
        v = re.sub(r"\bblvd\b", "boulevard", v)
        v = re.sub(r"\bdr\b", "drive", v)
    elif field == "sqft":
        v = re.sub(r"[,\s]", "", v)  # strip commas/spaces from numbers
    elif field == "signature":
        return "present"
    elif field in ("owner_name", "applicant", "contractor"):
        v = re.sub(r"\s+", " ", v)
        # strip common prefixes/suffixes
        v = re.sub(r"\b(mr|mrs|ms|dr|jr|sr|inc|llc|corp)\b\.?", "", v).strip()
    return v
