"""
Decks Agent — Phase 7

San José residential deck orchestrator. Runs after Permit Classification
when `classified_permit_type == "decks"`, before the validation pipeline
(Missing Document → Field Validator → Zoning).

Responsibilities:
  1. Subtype detection — attached_dwelling | freestanding | unknown.
  2. Scope flags — elevated (>30" above grade), attached_to_dwelling
     (ledger present), has_stairs (≥4 risers), pool_spa, wui_zone, and the
     computed needs_engineering flag. Written to state so Missing Document's
     `evaluate_condition` can trust them over raw corpus keyword scans.
  3. CRC R105.2 exemption guidance — when the packet describes a deck that
     is freestanding AND ≤200 sf AND ≤30" above grade AND does not serve a
     required exit door, the agent surfaces the possibility that no permit
     is required (planning permits may still be).
  4. High-rejection signal scans:
       - missing R507.9.2 lateral tension tie (the single most-cited deck
         correction in California plan check)
       - missing ledger flashing / bolt schedule callout
       - missing footing depth callout
       - missing guardrail post connection
       - missing handrail / stair illumination
       - missing G185 / hot-dip-galvanized fastener spec in PT lumber
       - missing WUI / Ch 7A material note when in fire-hazard zone

Writes state fields:
    deck_subtype, deck_elevated, deck_attached_to_dwelling, deck_has_stairs,
    deck_pool_spa, deck_wui_zone, deck_needs_engineering,
    deck_over_conditioned_space, deck_energy_scope
"""

from __future__ import annotations

import re
from typing import Any

from .code_vocabulary import translate_findings
from .jurisdictions import applies_california_code
from .state import Finding, PermitReviewState
from .tools.checklist_tools import CORPUS_CHARS_PER_PAGE


# ── subtype signals ───────────────────────────────────────────────────────────

_ATTACHED_SIGNALS = [
    r"\bledger\b",
    r"ledger\s+board",
    r"ledger\s+attachment",
    r"band\s+joist",
    r"rim\s+joist",
    r"attached\s+(?:to\s+)?(?:dwelling|house|residence|home|building)",
    r"deck\s+attached",
    r"attached\s+deck",
]

_FREESTANDING_SIGNALS = [
    r"\bfreestanding\b",
    r"free[\s\-]standing",
    r"detached\s+deck",
    r"stand[\s\-]?alone\s+deck",
    r"not\s+attached",
    # Doubled posts/beams at house side
    r"doubled\s+post",
    r"6\s*in\s+gap\s+from\s+siding",
]


# ── energy-code scope ─────────────────────────────────────────────────────────
#
# Title 24 Part 6 describes CONDITIONED SPACE, and an uncovered deck has none.
# San Francisco's deck checklist required a registered CF1R anyway — always,
# high severity — because the item arrives from the shared core in
# `scripts/build_sf_checklists.py`, twelve documents applied to every type on
# the stated theory that SF's rejection surface is a discretionary clock and
# "a clock does not care what you are building". A CF1R does care.
#
# Two things about a deck DO reach Part 6, and both are detectable:
#
#   A ROOF DECK over conditioned space. The assembly under it is the building
#   envelope, so building on it is an envelope alteration. San Francisco's
#   checklist is literally titled "Deck / Roof Deck", which is why this is the
#   case that matters here rather than an edge case.
#
#   PERMANENTLY INSTALLED OUTDOOR LIGHTING attached to the building, covered
#   by CEC §150.0(k). Portable or plug-in fixtures are not.
_ROOF_DECK_SIGNALS = [
    r"roof\s+deck",
    r"roof[\s\-]?top\s+deck",
    r"deck\s+(?:over|above)\s+(?:the\s+)?(?:conditioned|heated|living|"
    r"occupied)\s+space",
    r"deck\s+(?:over|above)\s+(?:the\s+)?(?:garage|kitchen|bedroom|"
    r"living\s+room)",
    r"over\s+conditioned\s+space",
    r"occupied\s+roof",
]

_DECK_LIGHTING_SIGNALS = [
    r"permanently\s+installed\s+(?:outdoor\s+)?light",
    r"outdoor\s+lighting",
    r"exterior\s+lighting",
    r"deck\s+lighting",
    r"stair\s+light",
    r"\b150\.0\(k\)",
]


# ── scope flags ───────────────────────────────────────────────────────────────

# Walking-surface above 30" triggers guards + (typically) engineering
_ELEVATED_SIGNALS = [
    r"elevat(?:ed|ion)\s+deck",
    r">\s*30\s*(?:in|\")",
    r"more\s+than\s+30\s*(?:in|inches)",
    r"3[0-9]\s*(?:in|\")\s+(?:above|a\.?f\.?f\.?|a\.?g\.?)",
    r"[4-9]\d?\s*(?:in|\")\s+above\s+grade",   # 40", 60", 96" above grade
    r"\d+'-\d+\"\s+above\s+(?:finish\s+)?grade",
    r"(?:second|2nd)\s+(?:story|floor)\s+deck",
    r"(?:second|2nd)\s+(?:story|floor)\s+balcony",
    r"raised\s+deck",
    r"high\s+deck",
]

_GUARDS_REQUIRED_SIGNALS = [
    r"\bguardrail\b",
    r"guard\s+rail",
    r"\bguard\s+detail",
    r"\bbaluster\b",
    r"\bpicket\b",
    r"42\"\s+(?:guard|high)",
    r"42\s*(?:in|inch)\s+(?:guard|high)",
    r"\br312\b",
    r"r312\.1",
]

_STAIRS_SIGNALS = [
    r"\bstair\b",
    r"\bstairs\b",
    r"\bstringer\b",
    r"\btread\b",
    r"\briser\b",
    r"\bhandrail\b",
    r"hand\s+rail",
    r"stair\s+detail",
    r"\br311\b",
    r"r311\.7",
]

_POOL_SPA_SIGNALS = [
    r"\bhot\s+tub\b",
    r"\bspa\b",
    r"\bjacuzzi\b",
    r"swim\s+spa",
    r"swimming\s+pool",
    r"pool\s+deck",
    r"point\s+load",
    r"concentrated\s+load",
]

_WUI_SIGNALS = [
    r"\bwui\b",
    r"wildland[\s\-]urban",
    r"wildland\s+interface",
    r"very\s+high\s+fire",
    r"vhfhsz",
    r"fire[\s\-]hazard\s+severity",
    r"ignition[\s\-]resistant",
    r"\br337\b",
    r"chapter\s+7a",
    r"ch\s*\.?\s*7a",
    r"sfm\s+12-7a",
]

# Existing R507.9.2 lateral-tie callout
_LATERAL_TIE_SIGNALS = [
    r"lateral\s+(?:load\s+)?(?:tension\s+)?tie",
    r"hold[\s\-]?down",
    r"\bdtt2z\b",
    r"\bdtt1z\b",
    r"1500\s*(?:lb|lbs|pound)",
    r"r507\.9\.2",
    r"tension\s+tie",
]

# Ledger bolt-schedule + flashing
_LEDGER_DETAIL_SIGNALS = [
    r"ledger\s+(?:bolt|fastener)\s+schedule",
    r"bolt\s+schedule",
    r"lag\s+(?:bolt|screw)\s+schedule",
    r"ledger\s+flashing",
    r"z[\s\-]?flashing",
    r"r507\.9",
    r"r703\.4",
]

# Footing depth callouts (looking for explicit depth dimension on a footing)
_FOOTING_DEPTH_SIGNALS = [
    r"footing\s+depth",
    r"embedment\s+depth",
    r"\d+\"\s+(?:deep|depth|min)",
    r"\d+\s*(?:in|inches)\s+(?:deep|depth|below)",
    r"below\s+(?:undisturbed\s+)?grade",
    r"r403\.1",
    r"r507\.3",
]

# Guardrail-post connection (the specific high-correction detail)
_GUARDRAIL_POST_SIGNALS = [
    r"guard(?:rail)?\s+post\s+(?:connection|attachment|to)",
    r"post\s+(?:to\s+)?rim\s+joist",
    r"hold[\s\-]?down.*guard",
    r"\babu\d",   # Simpson ABU post bases sometimes co-located with guard
    r"42\"\s+post",
]

# Stair illumination (R303.7) — frequently missed
_STAIR_ILLUMINATION_SIGNALS = [
    r"stair\s+(?:illumination|lighting|light)",
    r"illuminate\s+stair",
    r"r303\.7",
    r"top\s+(?:and|&)\s+bottom\s+(?:of\s+)?stair",
]

# G185 / HDG fastener spec for pressure-treated lumber
_FASTENER_SPEC_SIGNALS = [
    r"g[\s\-]?185",
    r"hot[\s\-]?dip\s+galvaniz",
    r"\bhdg\b",
    r"stainless\s+steel\s+(?:fastener|screw|bolt)",
    r"a153",
    r"a653",
    r"r317\.3",
]

# Height-above-grade callouts (drives guard-required determination)
_HEIGHT_CALLOUT_SIGNALS = [
    r"\d+'-\d+\"\s+(?:above|a\.?f\.?f\.?|a\.?g\.?)",
    r"\d+\"\s+above\s+(?:finish\s+)?grade",
    r"\d+\s*(?:in|inches)\s+above\s+(?:finish\s+)?grade",
    r"finish\s+grade\s+(?:elevation|el\.)",
    r"top\s+of\s+deck\s+el",
    r"deck\s+(?:elevation|height)",
]

# Engineering / PE stamp language (used as a *positive* signal — present means
# the packet already includes engineering documentation)
_ENGINEERING_SIGNALS = [
    r"structural\s+calc",
    r"\bengineer\b",
    r"professional\s+engineer",
    r"\bp\.?e\.?\s+(?:letter|stamp|seal)",
    r"\bstamped\b",
    r"sealed\s+(?:by|drawing)",
    r"engineered\s+(?:design|drawing)",
]

# Retaining wall + permeable area / impervious surface — informational
_RETAINING_SIGNALS = [
    r"retaining\s+wall",
    r"site\s+retaining",
    r"keystone\s+wall",
    r"crib\s+wall",
]


# ── node entry point ──────────────────────────────────────────────────────────

def run(state: PermitReviewState) -> dict[str, Any]:
    log: list[str] = []
    findings: list[Finding] = []

    log.append("[decks_agent] starting")

    all_pages = state.get("all_pages", [])
    corpus = _build_corpus(all_pages, state)

    # ── 1. Subtype detection ──────────────────────────────────────────────────
    attached = _any_signal(corpus, _ATTACHED_SIGNALS)
    freestanding = _any_signal(corpus, _FREESTANDING_SIGNALS)

    # Attached signal wins when both fire — ledger callout is a stronger
    # positive than a freestanding mention (which can appear in spec sheets
    # of post bases sold for both attached and freestanding use).
    if attached:
        subtype = "attached_dwelling"
    elif freestanding:
        subtype = "freestanding"
    else:
        subtype = "unknown"

    log.append(
        f"[decks_agent] subtype={subtype} "
        f"(attached={attached}, freestanding={freestanding})"
    )

    # ── 2. Scope flags ────────────────────────────────────────────────────────
    elevated = _any_signal(corpus, _ELEVATED_SIGNALS)
    guards_present = _any_signal(corpus, _GUARDS_REQUIRED_SIGNALS)
    has_stairs = _any_signal(corpus, _STAIRS_SIGNALS)
    pool_spa = _any_signal(corpus, _POOL_SPA_SIGNALS)
    wui_zone = _any_signal(corpus, _WUI_SIGNALS)
    # See `_ROOF_DECK_SIGNALS`. Either prong puts Title 24 Part 6 in scope;
    # neither puts it there by default, which is the whole point.
    roof_deck = _any_signal_asserted(corpus, _ROOF_DECK_SIGNALS)
    deck_lighting = _any_signal_asserted(corpus, _DECK_LIGHTING_SIGNALS)
    energy_scope = roof_deck or deck_lighting

    # If guards are detailed in the plans, the deck is almost certainly
    # elevated — treat that as a positive signal even when no explicit
    # height callout fires.
    if guards_present and not elevated:
        elevated = True

    # Engineering required when any of: elevated, pool/spa supporting, or
    # plans declare retaining wall integration. Spans exceeding R507 tables
    # can't be detected from text alone — handled at calc-check time.
    retaining = _any_signal(corpus, _RETAINING_SIGNALS)
    needs_engineering = elevated or pool_spa or retaining

    log.append(
        f"[decks_agent] flags — elevated={elevated}, guards_present={guards_present}, "
        f"stairs={has_stairs}, pool_spa={pool_spa}, wui={wui_zone}, "
        f"retaining={retaining}, needs_engineering={needs_engineering}"
    )

    # ── 3. Identification finding ─────────────────────────────────────────────
    findings.append(Finding(
        agent="decks_agent",
        checklist_id=None,
        title=f"Project type identified: {_subtype_label(subtype, elevated)}",
        description=(
            "This packet was classified as a deck permit. Downstream checks "
            "(ledger attachment, lateral tie, guards, zoning setbacks) are "
            "scoped to the detected subtype and elevation."
        ),
        severity="low",
        status="present",
        evidence=None,
        confidence=0.8 if (attached or freestanding) else 0.6,
    ))

    # ── 4. CRC R105.2 exemption guidance ──────────────────────────────────────
    # A freestanding, low-profile deck without stairs may not need a building
    # permit at all. Surface this as guidance rather than a finding when the
    # packet's signals all point that way.
    #
    # SAN JOSÉ ONLY. The 200 sq ft / 30-inch exemption thresholds are the
    # California Residential Code's. Austin permits pools and uncovered decks
    # together under one application with its own scope rules, so telling an
    # Austin applicant their deck may be exempt under CRC R105.2 would be
    # advice about a code their reviewer does not use.
    if (applies_california_code(state.get("jurisdiction"))
            and subtype == "freestanding"
            and not elevated
            and not has_stairs
            and not pool_spa):
        findings.append(Finding(
            agent="decks_agent",
            checklist_id=None,
            title="May qualify for CRC R105.2 building-permit exemption",
            description=(
                "The packet describes a freestanding deck no more than 30 "
                "inches above grade without stairs serving a required exit. "
                "Under CRC R105.2 such a deck is exempt from a building "
                "permit if it is 200 sq ft or smaller, freestanding, and "
                "does not serve a required exit door. A planning permit "
                "for setback or design review may still apply — confirm "
                "with San José before withdrawing the application."
            ),
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.5,
        ))

    # ── 5. R507.9.2 lateral tension tie (the top California deck correction) ─
    if subtype == "attached_dwelling" or attached:
        if not _any_signal(corpus, _LATERAL_TIE_SIGNALS):
            findings.append(Finding(
                agent="decks_agent",
                checklist_id=None,
                title="R507.9.2 lateral tension tie detail not detected",
                description=(
                    "Attached decks must show two hold-down tension devices "
                    "(Simpson DTT2Z or equivalent, each rated 1500 lb) "
                    "connecting the deck framing to the dwelling floor "
                    "framing through the band joist per CRC R507.9.2. This "
                    "is the single most-cited deck correction in California "
                    "plan check — no language about lateral ties or DTT "
                    "hardware appears in the packet."
                ),
                severity="critical",
                status="ambiguous",
                evidence=None,
                confidence=0.75,
            ))

        # Ledger bolt schedule + flashing
        if not _any_signal(corpus, _LEDGER_DETAIL_SIGNALS):
            findings.append(Finding(
                agent="decks_agent",
                checklist_id=None,
                title="Ledger bolt schedule + flashing detail not detected",
                description=(
                    "An attached deck requires a ledger attachment detail "
                    "per CRC R507.9 — bolt diameter / spacing schedule "
                    "(staggered, 2\" min from edges) and Z-flashing over the "
                    "ledger behind the wall covering per R703.4. The detail "
                    "could not be located in the packet text."
                ),
                severity="critical",
                status="ambiguous",
                evidence=None,
                confidence=0.7,
            ))

    # ── 6. Footing depth callout ─────────────────────────────────────────────
    if not _any_signal(corpus, _FOOTING_DEPTH_SIGNALS):
        findings.append(Finding(
            agent="decks_agent",
            checklist_id=None,
            title="Footing depth / embedment callout not detected",
            description=(
                "No footing-depth dimension was found. CRC R403.1.4 / "
                "R507.3 require footings to extend at least 12 inches "
                "below undisturbed ground; the depth must be explicitly "
                "dimensioned on the foundation plan or a footing detail. "
                "Missing depth callouts are a recurring San José deck "
                "correction."
            ),
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.65,
        ))

    # ── 7. Height-above-grade callout (drives guard determination) ───────────
    if not _any_signal(corpus, _HEIGHT_CALLOUT_SIGNALS):
        findings.append(Finding(
            agent="decks_agent",
            checklist_id=None,
            title="Deck height above grade not callout",
            description=(
                "No dimension giving the walking-surface height above finish "
                "grade was located. The 30-inch threshold drives both the "
                "guardrail requirement (CRC R312.1) and the engineered-"
                "structural-calc requirement; reviewers need an explicit "
                "height callout at every point of the deck."
            ),
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.6,
        ))

    # ── 8. Guards + post connection when deck is (likely) elevated ───────────
    if elevated:
        if not guards_present:
            findings.append(Finding(
                agent="decks_agent",
                checklist_id=None,
                title="Guardrail detail not detected on an elevated deck",
                description=(
                    "The packet indicates the deck walking surface exceeds "
                    "30 inches above grade. CRC R312.1 with the California "
                    "amendment requires a 42-inch guard with baluster "
                    "spacing that rejects a 4-inch sphere. No guardrail "
                    "detail language was located."
                ),
                severity="critical",
                status="ambiguous",
                evidence=None,
                confidence=0.7,
            ))
        if not _any_signal(corpus, _GUARDRAIL_POST_SIGNALS):
            findings.append(Finding(
                agent="decks_agent",
                checklist_id=None,
                title="Guardrail post-to-rim-joist connection detail not detected",
                description=(
                    "The single most-flagged guard correction in plan check "
                    "is a guardrail post connection that isn't shown in "
                    "section — only in plan view. Provide a detail showing "
                    "how each guardrail post anchors to the deck framing "
                    "(typically blocking + hold-down to resist the 200-lb "
                    "concentrated top-rail load per CRC R301.5)."
                ),
                severity="high",
                status="ambiguous",
                evidence=None,
                confidence=0.65,
            ))

    # ── 9. Stair-specific corrections ─────────────────────────────────────────
    if has_stairs:
        if not _any_signal(corpus, _STAIR_ILLUMINATION_SIGNALS):
            findings.append(Finding(
                agent="decks_agent",
                checklist_id=None,
                title="Stair illumination note (R303.7) not detected",
                description=(
                    "CRC R303.7 requires illumination at the top and bottom "
                    "landings of every stair. The note is one of the most "
                    "commonly missed items on deck plans — add a stair-"
                    "illumination callout to the electrical or stair detail."
                ),
                severity="medium",
                status="ambiguous",
                evidence=None,
                confidence=0.6,
            ))

    # ── 10. Pressure-treated fastener spec (G185 / HDG) ───────────────────────
    if not _any_signal(corpus, _FASTENER_SPEC_SIGNALS):
        findings.append(Finding(
            agent="decks_agent",
            checklist_id=None,
            title="G185 / hot-dip-galvanized fastener specification not detected",
            description=(
                "CRC R317.3 requires fasteners and connector hardware in "
                "preservative-treated lumber to be hot-dip galvanized to "
                "ASTM A153 / A653 G185, stainless steel, silicon bronze, or "
                "copper. Plain electroplated zinc corrodes through modern "
                "ACQ / copper-azole chemistry within months. A generic "
                "'galvanized fasteners' note is rejected — specify G185 / "
                "HDG / SS explicitly."
            ),
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.6,
        ))

    # ── 11. WUI material note (when in WUI zone) ──────────────────────────────
    # The agent can't reliably detect WUI zoning from text alone — only when
    # the packet itself names it. Surface as guidance, not as a missing item.
    if wui_zone:
        findings.append(Finding(
            agent="decks_agent",
            checklist_id=None,
            title="WUI zone — confirm ignition-resistant deck materials (R337 / Ch 7A)",
            description=(
                "The packet references the wildland-urban interface. CRC "
                "R337 / CBC Chapter 7A require non-combustible, heavy-"
                "timber, or SFM 12-7A-4 / 12-7A-4A-listed decking on the "
                "walking surface. Generic 'composite decking' is rejected — "
                "name the listed product and SFM listing number."
            ),
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.6,
        ))

    # ── 12. Engineering required but not detected ─────────────────────────────
    if needs_engineering and not _any_signal(corpus, _ENGINEERING_SIGNALS):
        triggers = []
        if elevated:
            triggers.append("walking surface above 30 inches")
        if pool_spa:
            triggers.append("supports a hot tub or spa point load")
        if retaining:
            triggers.append("integrates with a retaining wall")
        findings.append(Finding(
            agent="decks_agent",
            checklist_id=None,
            title="Engineered design indicators but no engineer stamp / calc language",
            description=(
                f"The packet indicates the deck {', '.join(triggers)}. San "
                "José Standard Plan Review will not approve a non-"
                "prescriptive deck without structural calculations stamped "
                "by a California-licensed engineer. No 'P.E.', 'engineer', "
                "or 'structural calc' language was located in the packet."
            ),
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.6,
        ))

    log.append(
        f"[decks_agent] complete — subtype={subtype}, "
        f"roof_deck={roof_deck}, energy_scope={energy_scope}, "
        f"needs_engineering={needs_engineering}, {len(findings)} findings"
    )

    return {
        "deck_subtype": subtype,
        "deck_elevated": elevated,
        "deck_attached_to_dwelling": (subtype == "attached_dwelling") or attached,
        "deck_has_stairs": has_stairs,
        "deck_pool_spa": pool_spa,
        "deck_wui_zone": wui_zone,
        "deck_over_conditioned_space": roof_deck,
        "deck_energy_scope": energy_scope,
        "deck_needs_engineering": needs_engineering,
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


def _any_signal_asserted(corpus: str, patterns: list[str]) -> bool:
    """
    `_any_signal`, but a DENIED mention does not count.

    A good plan set states what a project is not. The deck packet that found
    this said "It is NOT a roof deck and is not over conditioned space. No
    permanently installed lighting." — three denials, and a bare `re.search`
    read all three as assertions, so the sheet arguing it was OUT of Title 24
    scope was the thing that put it in.

    Reuses the scanner's existing `_is_denied` rather than growing a second
    denial vocabulary beside it; that one already carries the window and the
    marker list, and a divergence between them would be invisible.

    Only the energy-scope signals use this. The other flags on this agent are
    unchanged, because widening a denial guard everywhere at once is how a
    real detection quietly disappears.
    """
    from .tools.checklist_tools import _is_denied

    for pattern in patterns:
        for m in re.finditer(pattern, corpus):
            if not _is_denied(corpus, m.start()):
                return True
    return False


def _subtype_label(subtype: str, elevated: bool) -> str:
    if subtype == "attached_dwelling":
        return "Attached deck" + (" (elevated)" if elevated else "")
    if subtype == "freestanding":
        return "Freestanding deck" + (" (elevated)" if elevated else "")
    return "Deck (attachment type undetermined)"
