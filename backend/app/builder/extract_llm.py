"""
Span-grounded fact extraction with Haiku, behind the deterministic patterns.

Why this exists
---------------
The regex table is fast, free, offline and auditable, and it fails the moment a
homeowner phrases something a way nobody anticipated. Walking the product as a
first-time user, two facts in five were dropped on first contact — "the lot is
about 7405 square feet" (the hedge) and "the house is 1680 square feet" (the
noun). Both were fixed by adding patterns, which is exactly the problem: every
fix is retrospective, and the next phrasing fails the same way.

So the patterns stay as the fast path and Haiku fills only what they missed.
Regex wins every key it can claim; the model never overrides a deterministic
match, because a pattern that fired is more predictable than a model that
agreed with it.

The hallucination guard
-----------------------
A model asked to extract will, under pressure, produce a plausible number. In
this product an invented lot area is worse than a missing one: it flows into
FAR, into the zoning tabulation sheet, and onto a form that goes to the city,
all wearing `Provenance.USER` as though the homeowner had stated it.

So the model does not merely return values — it must return the **span it read
them from**, and we check that span appears verbatim in the user's own message.
A value whose quote is not literally present is dropped. That turns "did the
model make this up?" from a judgement call into a string comparison. It cannot
catch a genuine misreading of real words, which is what the readback line in
the chat is for: every extracted fact is echoed back in plain English on the
same turn, so a wrong reading is visible immediately rather than at submittal.

Failure posture
---------------
Every failure path returns `{}` and lets the deterministic result stand. No API
key, a timeout, a malformed response, an unknown key, a value of the wrong
type — all of it degrades to "the regex answer", which is the behaviour that
shipped before this file existed. Chat must never break because extraction was
ambitious.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Optional

from ..core.config import settings
from .hedging import asserting_clauses
from .project import FACT_PROMPTS

log = logging.getLogger(__name__)

#: Small, fast, and priced for a call on every chat turn.
MODEL = "claude-haiku-4-5-20251001"

#: Hard ceiling on the reply. The schema is a short JSON array; anything longer
#: than this is a runaway, not an answer.
MAX_TOKENS = 700

#: Facts whose value is a yes/no.
_BOOLEAN_KEYS = frozenset(
    k
    for k in FACT_PROMPTS
    if k.startswith(("adds_", "in_", "on_", "near_", "within_", "removes_", "exceeds_"))
    or k in {
        "trees_on_or_adjacent_site",
        "driveway_or_rowwork",
        "storm_inlet_within_10ft",
        "keeps_part_of_garage",
        "raises_floor",
        "closes_garage_door_opening",
        "occupied_during_construction",
        "is_coop_or_condo",
        "has_fdny_scope",
    }
)

#: Facts whose value is a number.
_NUMERIC_KEYS = frozenset(
    k for k in FACT_PROMPTS if k.endswith(("_sqft", "_count", "_built"))
)

#: Free text.
_TEXT_KEYS = frozenset({"address"})

#: Sanity bounds, so a decimal-point slip cannot become a zoning input.
#: Deliberately generous — this rejects nonsense, not unusual projects.
_NUMERIC_BOUNDS: dict[str, tuple[float, float]] = {
    "lot_area_sqft": (100, 5_000_000),
    "existing_gfa_sqft": (50, 200_000),
    "added_gfa_sqft": (1, 200_000),
    "building_footprint_sqft": (50, 200_000),
    "impervious_area_sqft": (1, 5_000_000),
    "year_built": (1700, 2100),
    "unit_count": (1, 50),
}

_PROMPT = """\
You extract permit facts from one message written by a homeowner.

Return a JSON array. Each element is:
  {{"key": <one key from the list>, "value": <number|true|false|string>,
    "quote": "<the exact words from the message that state it>"}}

The keys, and what each means:
{catalog}

Hard rules:
- Extract ONLY what the message actually states. If it is not stated, leave it
  out. An omission is correct; a guess is a defect.
- "quote" must be copied VERBATIM from the message — the literal substring you
  read the value from. Do not paraphrase, correct spelling, or expand it.
- Numbers: digits only, no units, no separators. "7,405 sq ft" -> 7405.
- Hedges are still statements. "about 7405 square feet" -> 7405.
- Booleans: a denial is a fact. "no creek nearby" -> within_100ft_of_creek
  false. "not in the floodplain" -> in_or_near_floodplain false.
- Do NOT infer one fact from another. A bedroom does not imply plumbing. An
  addition does not imply a second story.
- "I don't know", "not sure", "I'd have to check" state NOTHING. Omit them.
- building_footprint_sqft means the footprint AFTER the addition. If the
  message clearly means the current/existing footprint only, omit it.

Return [] if the message states no facts. Return the array and nothing else.\
"""


def _catalog() -> str:
    """The key list handed to the model, described in its own words."""
    return "\n".join(f"  {k}: {FACT_PROMPTS[k]}" for k in sorted(FACT_PROMPTS))


def _normalise(text: str) -> str:
    """
    Loosen a string just enough to compare a quote against the message.

    Whitespace and case only. Punctuation is deliberately NOT stripped: a model
    that rewrote the words should fail this check, and letting it drop commas
    would let it drop digits too.
    """
    return re.sub(r"\s+", " ", (text or "")).strip().lower()


def _coerce(key: str, value: Any) -> Optional[Any]:
    """The value in the type this fact is allowed to have, or None to drop it."""
    if key in _BOOLEAN_KEYS:
        return value if isinstance(value, bool) else None

    if key in _NUMERIC_KEYS:
        if isinstance(value, bool):  # bool is an int subclass; not a measurement
            return None
        if isinstance(value, str):
            try:
                value = float(value.replace(",", "").strip())
            except ValueError:
                return None
        if not isinstance(value, (int, float)):
            return None
        low, high = _NUMERIC_BOUNDS.get(key, (0, float("inf")))
        if not (low <= float(value) <= high):
            return None
        return int(value) if key in {"year_built", "unit_count"} else float(value)

    if key in _TEXT_KEYS:
        text = str(value).strip()
        return text or None

    return None



#: Words too common to count as evidence for anything.
_STOPWORDS = frozenset(
    "a an the is are was were be been being of on in at to for and or no not "
    "any some new add adds adding it its this that with within".split()
)


#: What a claim about each MEASUREMENT would be worded with.
#:
#: Span grounding proves the digits are in the text and says nothing about
#: which quantity they are. "…a rear addition of 620 square feet, making 2,300
#: square feet total" gave `building_footprint_sqft = 2,300` — a real number,
#: read off a real span, filed under a field the sentence never mentions. The
#: reconciliation gate then reported "building footprint: you said 2,300,
#: drawings say 2,800" on a packet that was entirely correct.
#:
#: Built by hand rather than from the numeric patterns, because those are
#: regexes with escapes and character classes in them, and a vocabulary derived
#: from a regex is a vocabulary nobody can read. Matched by PREFIX so "adding"
#: satisfies "add" and "converted" satisfies "convert".
_NUMERIC_VOCAB: dict[str, tuple[str, ...]] = {
    "lot_area_sqft": ("lot", "parcel", "site", "zoning lot"),
    "existing_gfa_sqft": ("exist", "current", "as-built", "as built", "today",
                          "house", "home", "structure", "residence", "tax",
                          "appraisal"),
    "added_gfa_sqft": ("add", "addition", "new", "bump", "extension",
                       "cottage", "adu", "casita", "granny", "convert",
                       "conversion", "garage", "enlarge", "expand"),
    "total_gfa_sqft": ("total", "altogether", "combined", "resulting",
                       "after", "overall", "finish"),
    "building_footprint_sqft": ("footprint", "coverage", "ground floor",
                                "first floor", "covered", "under roof"),
    # "hardscape" is what a contractor says for impervious cover, and leaving
    # it out dropped the figure from a matrix conversation written in exactly
    # that voice — the envelope then could not evaluate impervious cover and
    # the project stopped clearing. A vocabulary check is only as good as the
    # vocabulary, and the trade register is half of what people type here.
    "impervious_area_sqft": ("impervious", "hardscape", "hard surface",
                             "hard-surface", "paving", "paved", "pavement",
                             "driveway", "patio", "walk", "sidewalk",
                             "concrete", "runoff", "coverage"),
    "estimated_cost_usd": ("cost", "contract", "budget", "estimate", "price",
                           "quote", "value", "$"),
    "year_built": ("built", "construct", "vintage", "dates", "erected",
                   "original"),
    "unit_count": ("unit", "dwelling", "apartment", "family", "adu"),
}


def _quote_names_the_quantity(key: str, lowered_quote: str) -> bool:
    """
    Does the span say WHICH measurement it is?

    A number is not self-labelling. This is the numeric half of the same rule
    booleans already have — the span has to carry the quantity's own words, not
    merely a figure the model decided to file somewhere.
    """
    words = _NUMERIC_VOCAB.get(key)
    if not words:
        return True  # nothing declared; do not invent a barrier
    return any(w in lowered_quote for w in words)


def _vocabulary_for(key: str) -> frozenset[str]:
    """
    Words that a claim about this fact would plausibly contain.

    Built from the deterministic signal phrases plus the fact key itself, so
    the two extractors agree on what a fact is even talked about. Imported
    lazily because `conversation` imports this module — the cycle is real, and
    at call time `conversation` is always already loaded.
    """
    from .conversation import _BOOLEAN_SIGNALS

    words = set(key.split("_"))
    for signal_key, positives, negatives in _BOOLEAN_SIGNALS:
        if signal_key != key:
            continue
        for phrase in positives + negatives:
            words.update(phrase.replace("-", " ").split())
    return frozenset(w for w in words if w and w not in _STOPWORDS and len(w) > 2)


def _quote_mentions(key: str, lowered_quote: str) -> bool:
    """Does the quoted span use any of this fact's own vocabulary?"""
    vocab = _vocabulary_for(key)
    if not vocab:
        return True  # nothing to check against; do not invent a barrier
    tokens = set(re.findall(r"[a-z]+", lowered_quote))
    return bool(tokens & vocab)


def extract_with_model(
    user_text: str, already_found: dict[str, Any]
) -> dict[str, Any]:
    """
    Facts the deterministic patterns missed, or `{}` on any problem.

    `already_found` is the regex result. Keys in it are never returned — the
    pattern that fired stays authoritative, so turning this on cannot change
    any extraction that already worked.
    """
    text = (user_text or "").strip()
    if not text:
        return {}
    if not getattr(settings, "builder_llm_extraction", True):
        return {}
    if not getattr(settings, "anthropic_api_key", ""):
        return {}

    wanted = [k for k in FACT_PROMPTS if k not in already_found]
    if not wanted:
        return {}

    try:
        from ..core.llm import call_claude

        msg = call_claude(
            agent_name="builder_extract",
            model=MODEL,
            max_tokens=MAX_TOKENS,
            system=_PROMPT.format(catalog=_catalog()),
            messages=[{"role": "user", "content": text}],
        )
        raw = "".join(
            getattr(block, "text", "") for block in getattr(msg, "content", [])
        ).strip()
    except Exception as exc:  # noqa: BLE001 — chat must survive any failure here
        log.warning("[builder] model extraction unavailable: %s", exc)
        return {}

    # The model was told to return bare JSON; tolerate a fenced block anyway,
    # because that is a formatting slip rather than a wrong answer.
    fence = re.search(r"```(?:json)?\s*(.+?)\s*```", raw, re.S)
    if fence:
        raw = fence.group(1)

    try:
        items = json.loads(raw)
    except json.JSONDecodeError:
        log.warning("[builder] model extraction returned non-JSON")
        return {}
    if not isinstance(items, list):
        return {}

    haystack = _normalise(text)
    out: dict[str, Any] = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        key = item.get("key")
        if key not in FACT_PROMPTS or key in already_found or key in out:
            continue

        quote = _normalise(item.get("quote", ""))
        if not quote or quote not in haystack:
            # The span it claimed to read is not in what the user wrote.
            log.info(
                "[builder] dropped ungrounded extraction key=%s quote=%r", key, quote
            )
            continue

        # The span is real, but is it an ASSERTION?
        #
        # A model resolves "is there an X" when the field means "is there an X
        # that QUALIFIES": "not sure if that oak is big enough to matter"
        # produced trees_on_or_adjacent_site = True, because an oak is
        # undeniably present. The uncertainty is about the 19-inch threshold
        # the fact actually turns on. Span grounding cannot see this — the
        # quote is genuinely in the text.
        #
        # Both extractors are held to the SAME rule, computed by the same
        # function, for two reasons found the hard way. A first version tested
        # only the strong ignorance markers, so "we're adding maybe 512 square
        # feet?" sailed through the model path while the regex path correctly
        # refused it — the two disagreed about the same sentence. And it
        # tested only the clause holding the quote, so a rambling turn that
        # opened with "no clue if we're landmarked" and went on to "the whole
        # block is protected" had its hedge in one clause and its claim in the
        # next, and recorded in_historic_district = True.
        #
        # Numbers are held to the stricter test, because a hedge on a quantity
        # ("maybe 512") is a guess even when the speaker is sure the thing
        # exists.
        allowed = asserting_clauses(haystack, for_quantity=key in _NUMERIC_KEYS)
        if not any(quote in clause for clause in allowed):
            log.info("[builder] dropped hedged extraction key=%s quote=%r", key, quote)
            continue

        # For a boolean, the quote must be ABOUT this fact, not merely present.
        #
        # Span grounding proves the words exist; it cannot tell evidence from
        # inference. Given "a row house from 1893 over in Bed-Stuy" the model
        # returned in_historic_district = True on roughly two runs in three,
        # quoting "over in Bed-Stuy" — a span that is genuinely in the text.
        # It was reasoning from world knowledge about the neighbourhood, not
        # reading a claim the user made, and the user had said only where they
        # live. The prompt already forbids inferring one fact from another; the
        # model complies most of the time, which is the worst kind of rule to
        # rely on.
        #
        # So the quote has to carry a word this fact is actually expressed
        # with. Novel phrasings still pass — "the block is on the National
        # Register" carries "register" — while a place name carries nothing
        # and is dropped.
        if key in _BOOLEAN_KEYS and not _quote_mentions(key, quote):
            log.info("[builder] dropped inferred extraction key=%s quote=%r", key, quote)
            continue

        # Numbers used to be exempt here, on the reasoning that "a
        # measurement's evidence is the digits, which span grounding already
        # checked". That is true of the digits and false of the FIELD. Given
        # "…a rear addition of 620 square feet, making 2,300 square feet
        # total", the model filed 2,300 as `building_footprint_sqft` — a real
        # number, off a real span, under a name the sentence never uses. The
        # reconciliation gate then reported "building footprint: you said
        # 2,300, drawings say 2,800" on a packet that was entirely correct.
        #
        # A number is not self-labelling. Same rule as above, own vocabulary.
        if key in _NUMERIC_KEYS and not _quote_names_the_quantity(key, quote):
            log.info(
                "[builder] dropped unlabelled measurement key=%s quote=%r",
                key, quote,
            )
            continue

        value = _coerce(key, item.get("value"))
        if value is None:
            continue
        out[key] = value

    return out
