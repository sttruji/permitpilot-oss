"""
Garage Conversion Agent — Phase 7

San José residential garage-conversion orchestrator. Runs after Permit
Classification when `classified_permit_type == "garage_conversion"`, before
the validation pipeline (Missing Document → Field Validator → Zoning).

First-class extraction of the garage-conversion workflow from the ADU flow
(2026-07-01). The ADU agent still detects garage_conversion as an ADU
*subtype* when a packet is classified "adu"; this agent owns the workflow
when the packet itself is a garage-conversion permit.

Responsibilities:
  1. Conversion-use detection — adu | jadu | habitable_space | unknown.
     The single biggest routing split: ADU conversions get state-law
     parking exemptions + SJ ADU forms; non-ADU conversions owe
     replacement off-street parking under SJ Title 20 Ch. 20.90.
  2. Scope flags — gc_partial_garage_remains (R302.6 separation),
     gc_has_bedroom (R310 egress), gc_new_plumbing, gc_raised_floor,
     gc_structural_modifications. Written to state so Missing Document's
     `evaluate_condition` trusts them over raw corpus keyword scans.
  3. High-rejection signal scans:
       - replacement parking not addressed (non-ADU conversions)
       - fire separation language absent (partial garage / ADU)
       - bedroom egress window language absent
       - combustion air for furnace / water heater remaining in the
         converted space
       - raised floor without durable/PT wood language
       - slab cutting without post-tension verification note

Writes state fields:
    gc_conversion_use, gc_is_adu, gc_partial_garage_remains,
    gc_has_bedroom, gc_new_plumbing, gc_structural_modifications,
    gc_raised_floor
"""

from __future__ import annotations

import re
from typing import Any

from .code_vocabulary import translate_findings
from .jurisdictions import requires_replacement_parking
from .state import Finding, PermitReviewState
from .tools.checklist_tools import CORPUS_CHARS_PER_PAGE


# ── conversion-use signals ────────────────────────────────────────────────────

_JADU_SIGNALS = [
    r"\bjadu\b",
    r"junior\s+accessory",
    r"junior\s+adu",
    r"form\s*(?:no\.?\s*)?313",
]

_ADU_SIGNALS = [
    r"\badu\b",
    r"accessory\s+dwelling",
    r"second(?:ary)?\s+(?:dwelling\s+)?unit",
    r"granny\s+(?:flat|unit)",
    r"in[\s\-]law\s+(?:unit|suite|quarters)",
    r"form\s*(?:no\.?\s*)?312",
    r"adu\s+universal\s+checklist",
    r"\bkitchenette\b",
    r"new\s+dwelling\s+unit",
]

_HABITABLE_SPACE_SIGNALS = [
    r"family\s+room",
    r"\bbedroom\b",
    r"guest\s+room",
    r"home\s+office",
    r"\boffice\b",
    r"\bden\b",
    r"rec(?:reation)?\s+room",
    r"game\s+room",
    r"media\s+room",
    r"\bplayroom\b",
    r"\bgym\b",
    r"living\s+(?:space|area|room)",
    r"habitable\s+(?:space|room)",
]

# ── scope-flag signals ────────────────────────────────────────────────────────

_BEDROOM_SIGNALS = [
    r"\bbedroom\b",
    r"sleeping\s+room",
    r"guest\s+room",
]

_PARTIAL_GARAGE_SIGNALS = [
    r"garage\s+to\s+remain",
    r"remaining\s+garage",
    r"partial\s+(?:garage\s+)?conversion",
    r"portion\s+of\s+(?:the\s+)?garage",
    r"\(e\)\s*garage\s+to\s+remain",
    r"one[\s\-]car\s+garage\s+to\s+remain",
    r"tandem\s+garage",
]

_NEW_PLUMBING_SIGNALS = [
    r"\bbathroom\b",
    r"\bshower\b",
    r"\btoilet\b",
    r"water\s+closet",
    r"\blavatory\b",
    r"\bkitchenette\b",
    r"\bkitchen\b",
    r"\blaundry\b",
    r"wet\s+bar",
    r"\bsink\b",
    r"waste\s+(?:and|&)\s+vent",
    r"\bdwv\b",
]

_RAISED_FLOOR_SIGNALS = [
    r"raised\s+(?:wood\s+)?floor",
    r"\bsleepers?\b",
    r"floor\s+joists?\s+over\s+slab",
    r"new\s+subfloor",
    r"crawl\s*space",
]

_STRUCTURAL_SIGNALS = [
    r"shear\s+wall",
    r"structural\s+calc",
    r"\bengineer\b",
    r"professional\s+engineer",
    r"bearing\s+wall",
    r"new\s+opening",
    r"enlarged?\s+opening",
    r"\bbeam\b",
    r"portal\s+frame",
    r"\bholdown\b",
    r"hold[\s\-]down",
]

# ── high-rejection signal scans ──────────────────────────────────────────────

_PARKING_SIGNALS = [
    r"replacement\s+parking",
    r"parking\s+spaces?",
    r"off[\s\-]street\s+parking",
    r"\bdriveway\b",
    r"parking\s+(?:plan|exhibit|layout)",
]

_FIRE_SEPARATION_SIGNALS = [
    r"fire[\s\-]?(?:rated|separation|wall|assembly|barrier|partition)",
    r"1[\s\-]h(?:ou)?r\s+fire",
    r"one[\s\-]hour\s+fire",
    r"type\s+x",
    r"5/8\"\s+(?:type\s+x\s+)?gyp",
    r"self[\s\-]closing",
    r"r302\.[56]",
    r"dwelling\s+unit\s+separation",
    r"stc\s*45",
]

_EGRESS_SIGNALS = [
    r"\begress\b",
    r"escape\s+and\s+rescue",
    r"rescue\s+opening",
    r"r310",
    r"5\.7\s*(?:sq|square)",
    r"5\.0\s*(?:sq|square)",
]

_APPLIANCE_IN_GARAGE_SIGNALS = [
    r"\(e\)\s*(?:water\s+heater|furnace)",
    r"existing\s+(?:water\s+heater|furnace)",
    r"water\s+heater\s+(?:in|to\s+remain)",
    r"furnace\s+(?:in|to\s+remain)",
]

_COMBUSTION_AIR_SIGNALS = [
    r"combustion\s+air",
    r"cmc\s*701",
    r"outdoor\s+air\s+opening",
]

_DURABLE_WOOD_SIGNALS = [
    r"pressure[\s\-]treated",
    r"preservative[\s\-]treated",
    r"naturally\s+durable",
    r"\bpt\s+(?:wood|lumber|sill|sleeper)",
    r"r317",
]

_SLAB_CUT_SIGNALS = [
    r"saw[\s\-]?cut",
    r"cut\s+(?:the\s+)?slab",
    r"trench(?:ing)?\s+(?:the\s+)?slab",
    r"break\s+(?:the\s+)?slab",
]

_POST_TENSION_SIGNALS = [
    r"post[\s\-]tension",
    r"\bpt\s+slab\b",
    r"\btendon\b",
]


# ── node entry point ──────────────────────────────────────────────────────────

def run(state: PermitReviewState) -> dict[str, Any]:
    log: list[str] = []
    findings: list[Finding] = []

    log.append("[garage_conversion_agent] starting")

    all_pages = state.get("all_pages", [])
    corpus = _build_corpus(all_pages, state)

    # ── 1. Conversion-use detection ───────────────────────────────────────────
    is_jadu = _any_signal(corpus, _JADU_SIGNALS)
    is_adu = is_jadu or _any_signal(corpus, _ADU_SIGNALS)
    habitable = _any_signal(corpus, _HABITABLE_SPACE_SIGNALS)

    if is_jadu:
        conversion_use = "jadu"
    elif is_adu:
        conversion_use = "adu"
    elif habitable:
        conversion_use = "habitable_space"
    else:
        conversion_use = "unknown"

    log.append(
        f"[garage_conversion_agent] conversion_use={conversion_use} "
        f"(adu={is_adu}, jadu={is_jadu}, habitable={habitable})"
    )

    # ── 2. Scope flags ────────────────────────────────────────────────────────
    has_bedroom = _any_signal(corpus, _BEDROOM_SIGNALS)
    partial_garage = _any_signal(corpus, _PARTIAL_GARAGE_SIGNALS)
    new_plumbing = is_adu or _any_signal(corpus, _NEW_PLUMBING_SIGNALS)
    raised_floor = _any_signal(corpus, _RAISED_FLOOR_SIGNALS)
    structural = raised_floor or _any_signal(corpus, _STRUCTURAL_SIGNALS)

    log.append(
        f"[garage_conversion_agent] flags — bedroom={has_bedroom}, "
        f"partial_garage={partial_garage}, plumbing={new_plumbing}, "
        f"raised_floor={raised_floor}, structural={structural}"
    )

    # ── 3. Identification finding ─────────────────────────────────────────────
    findings.append(Finding(
        agent="garage_conversion_agent",
        checklist_id=None,
        title=f"Project type identified: {_use_label(conversion_use)}",
        description=(
            "This packet was classified as a garage conversion. Downstream "
            "checks (ADU forms vs replacement parking, fire separation, "
            "egress, plumbing scope) are scoped to the detected conversion use."
        ),
        severity="low",
        status="present",
        evidence=None,
        confidence=0.8 if conversion_use != "unknown" else 0.5,
    ))

    # ── 4. Parking — the ADU / non-ADU fork ───────────────────────────────────
    # SAN JOSÉ ONLY, and the single clearest reason this codebase keys on
    # jurisdiction. San José requires replacement off-street parking for a
    # non-ADU conversion (Title 20 Ch. 20.90) and exempts ADUs (Gov. Code
    # §66314). AUSTIN ABOLISHED PARKING MINIMUMS CITYWIDE IN LATE 2023 — no
    # conversion triggers replacement parking there, so BOTH branches of this
    # fork are wrong in Austin: the non-ADU branch invents a requirement, and
    # the ADU branch reassures the user about an exemption from a rule that
    # doesn't exist.
    if not requires_replacement_parking(state.get("jurisdiction")):
        log.append(
            "[garage_conversion_agent] no replacement-parking obligation here "
            "— fork suppressed"
        )
    elif is_adu:
        findings.append(Finding(
            agent="garage_conversion_agent",
            checklist_id=None,
            title="Garage-conversion ADU — replacement parking not required",
            description=(
                "State ADU law (Gov. Code 66314) prohibits San José from "
                "requiring replacement of off-street parking when a garage "
                "is converted to an ADU or JADU. No replacement-parking "
                "exhibit is needed; confirm the SJ ADU forms (Universal "
                "Checklist, Form 312) are included instead."
            ),
            severity="low",
            status="present",
            evidence=None,
            confidence=0.75,
        ))
    elif not _any_signal(corpus, _PARKING_SIGNALS):
        findings.append(Finding(
            agent="garage_conversion_agent",
            checklist_id=None,
            title="Replacement off-street parking not addressed",
            description=(
                "A non-ADU garage conversion eliminates required covered "
                "parking, and San José Title 20 Ch. 20.90 requires the site "
                "plan to show compliant replacement off-street spaces. No "
                "parking language (replacement parking, driveway, parking "
                "plan) was detected — Planning routes these submittals back "
                "before building review starts."
            ),
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.7,
        ))

    # ── 5. Fire separation (partial garage remains, or ADU created) ──────────
    if partial_garage or is_adu:
        if not _any_signal(corpus, _FIRE_SEPARATION_SIGNALS):
            reason = (
                "part of the garage remains a garage (CRC R302.6 — 1/2\" "
                "gypsum walls, 5/8\" Type X ceiling, self-closing door)"
                if partial_garage else
                "the conversion creates an ADU (minimum 1-hour, STC 45 "
                "dwelling-unit separation from foundation to roof sheathing "
                "per CBC 420.2)"
            )
            findings.append(Finding(
                agent="garage_conversion_agent",
                checklist_id=None,
                title="Fire separation documentation not detected",
                description=(
                    f"This conversion requires rated separation because "
                    f"{reason}. No fire-rated assembly language was found "
                    "in the packet."
                ),
                severity="high",
                status="ambiguous",
                evidence=None,
                confidence=0.7,
            ))

    # ── 6. Bedroom egress ─────────────────────────────────────────────────────
    if has_bedroom and not _any_signal(corpus, _EGRESS_SIGNALS):
        findings.append(Finding(
            agent="garage_conversion_agent",
            checklist_id=None,
            title="Bedroom egress window language not detected",
            description=(
                "The conversion creates a sleeping room, which needs an "
                "emergency escape and rescue opening per CRC R310.1 — 5.0 "
                "sq ft net clear at grade (24\" min height, 20\" min width, "
                "sill ≤44\" above floor). No egress or escape-and-rescue "
                "language was found; typical garage window openings are not "
                "egress-sized, so this is a top correction driver."
            ),
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.7,
        ))

    # ── 7. Furnace / water heater remaining in converted space ───────────────
    if (_any_signal(corpus, _APPLIANCE_IN_GARAGE_SIGNALS)
            and not _any_signal(corpus, _COMBUSTION_AIR_SIGNALS)):
        findings.append(Finding(
            agent="garage_conversion_agent",
            checklist_id=None,
            title="Combustion air for appliances in converted space not shown",
            description=(
                "The packet indicates an existing furnace or water heater "
                "remains in the converted area. Once the garage is enclosed "
                "and conditioned, fuel-burning appliances need outdoor "
                "combustion air openings per CMC 701.5, and an interior T&P "
                "discharge must be extended to the exterior. No combustion-"
                "air language was detected."
            ),
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.65,
        ))

    # ── 8. Raised floor durability ────────────────────────────────────────────
    if raised_floor and not _any_signal(corpus, _DURABLE_WOOD_SIGNALS):
        findings.append(Finding(
            agent="garage_conversion_agent",
            checklist_id=None,
            title="Raised floor without durable/treated wood specification",
            description=(
                "A raised floor over the garage slab is described, but no "
                "pressure-treated / naturally durable wood specification "
                "was found. CRC R317 requires sleepers and sill plates on "
                "concrete in contact with earth to be durable or "
                "preservative-treated, and under-floor spaces must be "
                "ventilated per R408.1."
            ),
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.6,
        ))

    # ── 9. Slab cutting without post-tension verification ────────────────────
    if (_any_signal(corpus, _SLAB_CUT_SIGNALS)
            and not _any_signal(corpus, _POST_TENSION_SIGNALS)):
        findings.append(Finding(
            agent="garage_conversion_agent",
            checklist_id=None,
            title="Slab cutting shown — verify slab is not post-tensioned",
            description=(
                "The plans call for saw-cutting or trenching the existing "
                "slab (typically for new plumbing). Before cutting, the "
                "slab must be verified not to be post-tensioned — cutting "
                "a tendon is dangerous and expensive to repair. Add a "
                "verification note to the plans."
            ),
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.6,
        ))

    log.append(
        f"[garage_conversion_agent] complete — use={conversion_use}, "
        f"{len(findings)} findings"
    )

    return {
        "gc_conversion_use": conversion_use,
        "gc_is_adu": is_adu,
        "gc_partial_garage_remains": partial_garage,
        "gc_has_bedroom": has_bedroom,
        "gc_new_plumbing": new_plumbing,
        "gc_structural_modifications": structural,
        "gc_raised_floor": raised_floor,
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


def _use_label(conversion_use: str) -> str:
    return {
        "adu":             "Garage conversion to ADU",
        "jadu":            "Garage conversion to JADU",
        "habitable_space": "Garage conversion to habitable space (non-ADU)",
        "unknown":         "Garage conversion (use undetermined)",
    }.get(conversion_use, "Garage conversion")
