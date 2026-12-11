"""
Addition Agent — Phase 7

San José residential addition orchestrator. Runs after Permit
Classification when `classified_permit_type == "addition"`, before the
validation pipeline (Missing Document → Field Validator → Zoning).

Two routing forks drive the review:

  1. City service level — additions under 500 sq ft may qualify for
     Over-the-Counter review; 500 sq ft and over go through the
     Residential Service with full SJePlans plan review.
  2. Planning overlay — a Single-Family House Permit (SFHP) is required
     when the house/addition exceeds 30 ft or 2 stories, FAR > 0.45,
     riparian proximity, Historic Resources Inventory listing, or
     ≥10,000 sq ft of impervious surface. Second-story additions get
     administrative approval only when the second story is ≤60% of the
     first floor and set back an extra 10 ft from the front setback.

Responsibilities:
  1. Subtype detection — second_story | single_story | sunroom_enclosure
     | unknown, plus addition and total square footage.
  2. Scope flags — add_second_story, add_new_bedroom, add_new_plumbing,
     add_structural_calcs_required, add_sfhp_required,
     add_sprinklers_triggered. Written to state so Missing Document's
     `evaluate_condition` trusts them over raw corpus keyword scans.
  3. High-rejection signal scans:
       - setbacks / lot coverage not addressed on the site plan (the
         top Planning-desk bounce)
       - second-story scope without lateral/structural-calc language
       - second-story 60%-rule administrative-approval guidance
       - new bedroom without R310 egress-window language
       - total floor area over 3,600 sq ft without sprinkler language
       - no existing-vs-proposed distinction language

Writes state fields:
    add_subtype, add_addition_sqft, add_total_sqft, add_second_story,
    add_new_bedroom, add_new_plumbing, add_structural_calcs_required,
    add_sfhp_required, add_sprinklers_triggered
"""

from __future__ import annotations

import re
from typing import Any, Optional

from .code_vocabulary import translate_findings
from .jurisdictions import applies_california_code, uses_sj_permit_process
from .state import Finding, PermitReviewState
from .tools.checklist_tools import CORPUS_CHARS_PER_PAGE


# ── subtype signals ───────────────────────────────────────────────────────────

_SECOND_STORY_SIGNALS = [
    r"second[\s\-]story",
    r"second[\s\-]floor\s+addition",
    r"2nd[\s\-](?:story|floor)",
    r"upper[\s\-](?:floor|level)\s+addition",
    r"add(?:ing|ition\s+of)?\s+a\s+(?:second\s+)?story",
    r"two[\s\-]story\s+addition",
]

_SINGLE_STORY_SIGNALS = [
    r"single[\s\-]story\s+addition",
    r"one[\s\-]story\s+addition",
    r"first[\s\-]floor\s+addition",
    r"room\s+addition",
    r"bump[\s\-]?out",
    r"(?:bedroom|bathroom|family\s+room|master\s+(?:suite|bedroom)|kitchen|living\s+room|great\s+room)\s+addition",
    r"addition\s+to\s+(?:the\s+)?(?:existing\s+)?(?:residence|dwelling|house|home|single[\s\-]family)",
]

_SUNROOM_SIGNALS = [
    r"sun[\s\-]?room",
    r"patio\s+enclosure",
    r"enclos(?:e|ed|ing)\s+(?:the\s+)?(?:patio|porch)",
    r"conservatory",
    r"solarium",
]

# ── scope-flag signals ────────────────────────────────────────────────────────

_BEDROOM_SIGNALS = [
    r"\bbedroom\b",
    r"sleeping\s+room",
    r"master\s+suite",
    r"guest\s+(?:room|suite)",
]

_PLUMBING_SIGNALS = [
    r"\bbathroom\b",
    r"\bbath\b",
    r"powder\s+room",
    r"\bkitchen\b",
    r"kitchenette",
    r"\blaundry\b",
    r"wet\s+bar",
    r"\bshower\b",
    r"water\s+closet",
    r"\bdwv\b",
]

_ENGINEERED_SIGNALS = [
    r"structural\s+calc",
    r"lateral\s+analysis",
    r"shear\s+wall",
    r"moment\s+frame",
    r"steel\s+(?:beam|column|frame)",
    r"engineered?\s+(?:beam|design|drawings)",
    r"hold[\s\-]?down",
]

_SFHP_SIGNALS = [
    r"single[\s\-]family\s+house\s+permit",
    r"\bsfhp\b",
    r"third\s+story",
    r"3rd\s+story",
    r"three[\s\-]story",
    r"historic\s+resources?\s+inventory",
    r"riparian",
    r"floor\s+area\s+ratio\s+exceed",
]

# ── high-rejection documentation signals ──────────────────────────────────────

_SETBACK_DOC_SIGNALS = [
    r"\bsetbacks?\b",
    r"property\s+line",
    r"lot\s+coverage",
    r"\bfar\b",
    r"floor\s+area\s+ratio",
]

_EGRESS_DOC_SIGNALS = [
    r"\begress\b",
    r"emergency\s+escape",
    r"r310",
    r"net\s+clear",
    r"rescue\s+opening",
]

_SPRINKLER_DOC_SIGNALS = [
    r"sprinkler",
    r"nfpa\s*13d",
    r"\b13d\b",
]

_EXISTING_PROPOSED_SIGNALS = [
    r"\bexisting\b",
    r"\(e\)",
    r"\bdemo(?:lition|lish)?\b",
    r"walls?\s+to\s+(?:be\s+)?remov",
]

# Square footage. Values are sanity-bounded downstream (50–20,000) so page
# numbers and code sections don't register.
_ADDITION_SQFT_RES = [
    re.compile(r"(\d[\d,]{1,5})\s*(?:sq\.?\s*ft\.?|square\s+f(?:ee|oo)t|s\.?f\.?)\s*(?:new\s+)?addition"),
    re.compile(r"addition\s+of\s+(?:approx(?:imately|\.)?\s+)?(\d[\d,]{1,5})\s*(?:sq\.?\s*ft\.?|square\s+f(?:ee|oo)t|s\.?f\.?)"),
    re.compile(r"(?:new|proposed)\s+addition[^.\n]{0,30}?(\d[\d,]{1,5})\s*(?:sq\.?\s*ft\.?|square\s+f(?:ee|oo)t|s\.?f\.?)"),
]

_TOTAL_SQFT_RES = [
    re.compile(r"total\s+(?:gross\s+|conditioned\s+)?(?:floor\s+|living\s+)?area[^.\n]{0,20}?(\d[\d,]{1,5})\s*(?:sq\.?\s*ft\.?|square\s+f(?:ee|oo)t|s\.?f\.?)?"),
    re.compile(r"(\d[\d,]{1,5})\s*(?:sq\.?\s*ft\.?|s\.?f\.?)\s+total"),
]

_SQFT_MIN, _SQFT_MAX = 50, 20000

_SPRINKLER_TRIGGER_SQFT = 3600
_OTC_LIMIT_SQFT = 500


# ── node entry point ──────────────────────────────────────────────────────────

def run(state: PermitReviewState) -> dict[str, Any]:
    log: list[str] = []
    findings: list[Finding] = []

    log.append("[addition_agent] starting")

    # Resolved once, used by every finding below that carries code citations or
    # process guidance. These are TWO questions, and collapsing them into one
    # `is_san_jose` was wrong the moment a second California city appeared:
    #
    #   ca_code    — does this jurisdiction enforce the California codes? True
    #                in San Francisco too, so anything gated on it stays on.
    #   sj_process — is this San José's own service levels, SFHP planning
    #                overlay, and Fire Code local amendments? Nobody else has
    #                these, not even another California city.
    #
    # Several findings here used to state San José code unconditionally and
    # reached Austin reports verbatim ("Seismic Design Category D2" on a
    # wind-governed project). Those now write San José as the source language
    # and are translated by code_vocabulary at the return boundary.
    ca_code = applies_california_code(state.get("jurisdiction"))
    sj_process = uses_sj_permit_process(state.get("jurisdiction"))

    all_pages = state.get("all_pages", [])
    corpus = _build_corpus(all_pages, state)

    # ── 1. Subtype + square footage ───────────────────────────────────────────
    second_story = _any_signal(corpus, _SECOND_STORY_SIGNALS)
    single_story = _any_signal(corpus, _SINGLE_STORY_SIGNALS)
    sunroom = _any_signal(corpus, _SUNROOM_SIGNALS)

    if second_story:
        subtype = "second_story"
    elif single_story:
        subtype = "single_story"
    elif sunroom:
        subtype = "sunroom_enclosure"
    else:
        subtype = "unknown"

    addition_sqft = _parse_sqft(corpus, _ADDITION_SQFT_RES)
    total_sqft = _parse_sqft(corpus, _TOTAL_SQFT_RES)

    log.append(
        f"[addition_agent] subtype={subtype} addition_sqft={addition_sqft} "
        f"total_sqft={total_sqft}"
    )

    # ── 2. Scope flags ────────────────────────────────────────────────────────
    # Tri-state. None means a bedroom is drawn but nobody said whether it is
    # new, which is not the same as one being added.
    new_bedroom = _mentions_new_room(corpus, _BEDROOM_SIGNALS)
    new_plumbing = _any_signal(corpus, _PLUMBING_SIGNALS)
    engineered = _any_signal(corpus, _ENGINEERED_SIGNALS)
    structural_calcs_required = second_story or engineered
    sfhp_required = _any_signal(corpus, _SFHP_SIGNALS)

    if total_sqft is not None:
        sprinklers_triggered: Optional[bool] = total_sqft > _SPRINKLER_TRIGGER_SQFT
    else:
        sprinklers_triggered = None  # unknown — condition falls to corpus scan

    log.append(
        f"[addition_agent] flags — second_story={second_story}, "
        f"bedroom={new_bedroom}, plumbing={new_plumbing}, "
        f"structural_calcs={structural_calcs_required}, sfhp={sfhp_required}, "
        f"sprinklers={sprinklers_triggered}"
    )

    # ── 3. Identification finding ─────────────────────────────────────────────
    findings.append(Finding(
        agent="addition_agent",
        checklist_id=None,
        title=f"Project type identified: {_subtype_label(subtype, addition_sqft)}",
        description=(
            "This packet was classified as a residential addition. "
            "Downstream checks (service level, Planning triggers, "
            "structural, energy, sprinklers) are scoped to the detected "
            "project scope."
        ),
        severity="low",
        status="present",
        evidence=None,
        confidence=0.8 if subtype != "unknown" else 0.5,
    ))

    # ── 4. Service-level fork ─────────────────────────────────────────────────
    # SAN JOSÉ ONLY. The <500 sq ft over-the-counter vs SJePlans plan-review
    # split, and the SFHP planning overlay below it, are San José service
    # levels. Austin runs every new-construction/addition application through
    # the same 10-business-day Residential Plan Review regardless of size —
    # there is no OTC tier to route to.
    if not sj_process:
        log.append(
            "[addition_agent] not San José’s permit process — OTC/SJePlans "
            "service-level fork suppressed"
        )
    elif addition_sqft is not None:
        if addition_sqft < _OTC_LIMIT_SQFT and subtype != "second_story":
            findings.append(Finding(
                agent="addition_agent",
                checklist_id=None,
                title=f"May qualify for Over-the-Counter review ({addition_sqft} sq ft)",
                description=(
                    "San José offers Over-the-Counter review at the Permit "
                    "Center for simple single-family additions under 500 "
                    "sq ft. The full plan set is still required — OTC "
                    "changes the queue, not the submittal."
                ),
                severity="low",
                status="present",
                evidence=None,
                confidence=0.7,
            ))
        else:
            findings.append(Finding(
                agent="addition_agent",
                checklist_id=None,
                title="Full plan review required (Residential Service / SJePlans)",
                description=(
                    f"At {addition_sqft} sq ft"
                    + (" with second-story scope" if subtype == "second_story" else "")
                    + ", this addition goes through the Residential Service "
                    "with electronic plan review at SJePlans — Building, "
                    "plus Planning and Fire routing where applicable."
                ),
                severity="low",
                status="present",
                evidence=None,
                confidence=0.7,
            ))

    # ── 5. Setbacks / lot coverage not addressed ──────────────────────────────
    if not _any_signal(corpus, _SETBACK_DOC_SIGNALS):
        findings.append(Finding(
            agent="addition_agent",
            checklist_id=None,
            title="Setbacks / lot coverage not addressed",
            description=(
                "No setback, property-line, or lot-coverage language was "
                "detected. An addition changes the building footprint, so "
                "the site plan must show distances to all property lines "
                "and a lot-coverage calculation (40% cap in R-1-8; "
                "20 ft front / 5 ft side / 20–25 ft rear typical). "
                "Setback and coverage issues are the most common "
                "Planning-desk bounce for addition submittals."
            ),
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.7,
        ))

    # ── 6. Second-story scope ─────────────────────────────────────────────────
    if second_story:
        if not engineered:
            findings.append(Finding(
                agent="addition_agent",
                checklist_id=None,
                title="Second-story addition without structural-calculation language",
                # Written in San José's vocabulary unconditionally, because
                # San José is this codebase's *source language*: findings are
                # translated once at the return boundary by
                # `code_vocabulary.translate_findings`.
                #
                # This used to be an `if is_sj else <Austin text>` ternary. That
                # is correct for exactly two jurisdictions and silently wrong for
                # the third — New York City received Austin's "governing lateral
                # load case is WIND" and a 2024 IRC citation, for a code NYC does
                # not adopt. The per-city phrasing now lives in the swap tables,
                # which is the one place that already knows what each city calls
                # things. Austin's wording is preserved byte-for-byte there.
                description=(
                    "The packet describes a second-story addition, but no "
                    "lateral analysis / shear wall / structural "
                    "calculation language was detected. San José is in "
                    "Seismic Design Category D2 — second-story additions "
                    "need engineered lateral analysis, and the existing "
                    "first-story walls and foundations must be checked "
                    "for the added seismic mass. Missing lateral analysis "
                    "is a classic multi-round correction."
                ),
                severity="high",
                status="ambiguous",
                evidence=None,
                confidence=0.7,
            ))
        # SAN JOSÉ ONLY. The Single-Family House Permit and its 60%-of-first-
        # floor administrative threshold are San José planning constructs with
        # no Austin analogue. Austin's equivalent envelope controls — Subchapter
        # F FAR / building coverage / the 15-ft tent, as amended by HOME — are
        # owned by austin_review.py, so emitting this here on an Austin packet
        # both cites the wrong rule and duplicates a finding the packet already
        # gets correctly.
        if sj_process:
            findings.append(Finding(
                agent="addition_agent",
                checklist_id=None,
                title="Second story — verify SFHP administrative-approval criteria",
                description=(
                    "Second-story additions qualify for administrative "
                    "(Director-level) Single-Family House Permit approval "
                    "only when the second-story floor area is ≤60% of the "
                    "first floor (including attached garage) AND the addition "
                    "sits 10 ft behind the required front setback. Show the "
                    "ratio calculation on the plans; exceeding it means the "
                    "full discretionary process with neighborhood noticing. "
                    "A house exceeding 30 ft or two stories requires the "
                    "SFHP outright."
                ),
                severity="medium",
                status="ambiguous",
                evidence=None,
                confidence=0.7,
            ))

    # ── 7. New bedroom without egress language ────────────────────────────────
    # Only when a bedroom is positively marked NEW.
    #
    # This fired on `new_bedroom` being merely truthy, and `new_bedroom` was
    # any occurrence of the word — so an unchanged "BEDROOM 2" on a floor
    # plan produced a CRC R310 egress finding against a room nobody is
    # touching. An invented requirement costs the applicant a window
    # schedule, or a designer's hour arguing it is not needed.
    if new_bedroom is True and not _any_signal(corpus, _EGRESS_DOC_SIGNALS):
        findings.append(Finding(
            agent="addition_agent",
            checklist_id=None,
            title="New bedroom without egress-window language",
            description=(
                "The addition includes a sleeping room, but no emergency "
                "escape / egress language was detected. Every new bedroom "
                "needs a CRC R310 emergency escape and rescue opening "
                "— 5.7 sq ft net clear (5.0 at grade), "
                "max 44\" sill — documented in a window schedule with "
                "net-clear dimensions, not nominal sizes."
            ),
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.7,
        ))

    # ── 8. Sprinkler trigger ──────────────────────────────────────────────────
    # SAN JOSÉ ONLY. Austin uses the same 3,600 sq ft number but with a
    # different consequence — it routes the application to Fire Prevention
    # review rather than requiring an NFPA 13D system throughout the dwelling.
    # austin_review.py:419 already emits that finding, so running this one on an
    # Austin packet would both cite the wrong code and contradict it.
    if sj_process and sprinklers_triggered and not _any_signal(corpus, _SPRINKLER_DOC_SIGNALS):
        findings.append(Finding(
            agent="addition_agent",
            checklist_id=None,
            title=f"Total floor area {total_sqft} sq ft — whole-house sprinklers not addressed",
            description=(
                "The packet indicates the dwelling exceeds 3,600 sq ft "
                "total gross floor area after the addition, but no fire "
                "sprinkler language was detected. The San José Fire Code "
                "requires the ENTIRE dwelling to be protected with an "
                "NFPA 13D system when an addition pushes the total past "
                "3,600 sq ft — acknowledge the trigger on the cover "
                "sheet (deferred submittal is acceptable at intake)."
            ),
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.7,
        ))

    # ── 9. Existing-vs-proposed distinction ───────────────────────────────────
    if not _any_signal(corpus, _EXISTING_PROPOSED_SIGNALS):
        findings.append(Finding(
            agent="addition_agent",
            checklist_id=None,
            title="Existing-vs-proposed distinction not detected",
            description=(
                "No existing / (E) / demolition language was detected. "
                "Addition floor plans must distinguish existing walls, "
                "walls to be removed, and new construction — packets "
                "showing only the proposed state are rejected at plan "
                "check."
            ),
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.65,
        ))

    log.append(
        f"[addition_agent] complete — subtype={subtype}, "
        f"{len(findings)} findings"
    )

    return {
        "add_subtype": subtype,
        "add_addition_sqft": addition_sqft,
        "add_total_sqft": total_sqft,
        "add_second_story": second_story,
        "add_new_bedroom": new_bedroom,
        "add_new_plumbing": new_plumbing,
        "add_structural_calcs_required": structural_calcs_required,
        "add_sfhp_required": sfhp_required,
        "add_sprinklers_triggered": sprinklers_triggered,
        "findings": translate_findings(findings, state.get("jurisdiction")),
        "agent_log": log,
    }


# ── helpers ───────────────────────────────────────────────────────────────────

#: How much of each page the flag scan reads.
#:
#: Was 400, hardcoded here and in six sibling agents. These agents derive the
#: flags that `evaluate_condition` treats as AUTHORITATIVE — they deliberately
#: override the corpus keyword scan, on the grounds that an agent that has
#: actually read the packet beats a loose substring match. They were reading
#: 400 characters per page against the shared corpus's 6,000, so the
#: authoritative source was fifteen times blinder than the fallback it
#: outranks, and a page's title block alone spends 135 of those characters.
#:
#: Found by grading a San José garage conversion against a known answer key:
#: the packet said "raised sleeper floor over existing slab", which is the
#: trigger for structural details, and it sits past the 400th character of its
#: page. The flag came back False, the condition resolved to does_not_apply,
#: and `structural_calcs` was dropped from the report — not reported missing,
#: not reported present, simply absent. A silently dropped requirement is the
#: worst of the three outcomes, because nothing on the page invites a second
#: look.
_PAGE_TEXT_CHARS = CORPUS_CHARS_PER_PAGE

def _build_corpus(all_pages: list[dict], state: PermitReviewState) -> str:
    page_text = " ".join((p.get("text") or "")[:_PAGE_TEXT_CHARS] for p in all_pages)
    sheet_text = " ".join(state.get("sheet_index", []))
    return (page_text + " " + sheet_text).lower()


def _any_signal(corpus: str, patterns: list[str]) -> bool:
    return any(re.search(pat, corpus) for pat in patterns)


#: How a drawing says a room is NEW, and how it says the room is already there.
#:
#: "(N)" and "(E)" are the standard drafting shorthand and appear on almost
#: every residential sheet that shows both conditions.
_NEW_ROOM_MARKERS = re.compile(
    r"\(\s*n\s*\)|\bnew\b|\bproposed\b|\badded\b|\baddition\b", re.IGNORECASE
)
_EXISTING_ROOM_MARKERS = re.compile(
    r"\(\s*e\s*\)|\bexisting\b|\be\.\s|\bto\s+remain\b|\bunchanged\b|\bno\s+work\b",
    re.IGNORECASE,
)

#: How far either side of a room label to look for its condition marker.
#: A floor-plan label reads "(N) BEDROOM 3" or "BEDROOM 2 (E) TO REMAIN".
_ROOM_MARKER_WINDOW = 30


def _mentions_new_room(corpus: str, patterns: list[str]) -> Optional[bool]:
    """
    Is a room of this kind being ADDED, or merely drawn?

    True  — at least one mention is marked new / proposed.
    False — every mention is marked existing.
    None  — the room appears with no condition marker either way.

    `_any_signal(corpus, _BEDROOM_SIGNALS)` was a bare `\\bbedroom\\b` over the
    whole packet, so a floor plan labelling an UNCHANGED room "BEDROOM 2" set
    `new_bedroom = True` and the agent reported "New bedroom without
    egress-window language" — a CRC R310 requirement invented from a room that
    is not being touched. Every floor plan with bedrooms on it triggered this.

    A word is not a claim. A room label is a label.
    """
    saw_any = False
    for pat in patterns:
        for m in re.finditer(pat, corpus):
            saw_any = True
            lo = max(0, m.start() - _ROOM_MARKER_WINDOW)
            window = corpus[lo:m.end() + _ROOM_MARKER_WINDOW]
            here = m.start() - lo          # where the room word sits in `window`

            # NEAREST marker wins, not first-found.
            #
            # A plan lists rooms one after another: "(N) BEDROOM 3  (E)
            # BEDROOM 2 TO REMAIN". A fixed window around either room contains
            # BOTH markers, so "existing wins" read the new bedroom as
            # existing and "new wins" would read the existing one as new.
            # Distance is what actually attaches a marker to its label.
            def _nearest(rx: re.Pattern) -> Optional[int]:
                best: Optional[int] = None
                for hit in rx.finditer(window):
                    d = abs(hit.start() - here)
                    if best is None or d < best:
                        best = d
                return best

            new_at = _nearest(_NEW_ROOM_MARKERS)
            old_at = _nearest(_EXISTING_ROOM_MARKERS)
            if new_at is not None and (old_at is None or new_at < old_at):
                return True
    if not saw_any:
        return False              # no such room mentioned at all
    return None                   # mentioned, but nobody said which


def _parse_sqft(corpus: str, regexes: list[re.Pattern]) -> Optional[int]:
    values = []
    for rx in regexes:
        for m in rx.finditer(corpus):
            try:
                v = int(m.group(1).replace(",", ""))
            except ValueError:
                continue
            if _SQFT_MIN <= v <= _SQFT_MAX:
                values.append(v)
    return max(values) if values else None


def _subtype_label(subtype: str, sqft: Optional[int]) -> str:
    sqft_str = f" ({sqft} sq ft)" if sqft else ""
    return {
        "second_story":      f"Second-story addition{sqft_str}",
        "single_story":      f"Single-story addition{sqft_str}",
        "sunroom_enclosure": f"Sunroom / patio enclosure{sqft_str}",
        "unknown":           f"Residential addition (scope undetermined){sqft_str}",
    }.get(subtype, "Residential addition")
