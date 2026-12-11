"""
ADU Agent — Phase 1

San José ADU-specific orchestrator node. Runs after Permit Classification,
before the validation pipeline (Missing Document → Field Validator).

Responsibilities in Phase 1:
  1. ADU subtype detection — detached vs attached for "adu" type;
     jadu and garage_conversion are already specific from classification.
  2. Construction type detection — new construction vs conversion.
  3. Owner occupancy signal scan — checks for declaration language in
     text, separate from the formal Form 312 check in Missing Document.
  4. Writes adu_subtype + adu_construction_type to state for downstream
     use (condition evaluation, report display).
  5. Produces informational findings summarising what was detected.

In Phase 2 this node will dispatch to the Zoning and Site Plan agents
based on subtype and project scope.

See docs/agents/adu_agent.md for design notes.
"""

from __future__ import annotations

import re
from typing import Any

from .code_vocabulary import translate_findings
from .jurisdictions import requires_adu_owner_occupancy
from .state import Finding, PermitReviewState
from .tools.checklist_tools import CORPUS_CHARS_PER_PAGE

# ── subtype keyword signals ───────────────────────────────────────────────────

_DETACHED_SIGNALS = [
    r"detached\s+adu",
    r"detached\s+unit",
    r"detached\s+accessory",
    r"backyard\s+(?:cottage|home|unit)",
    r"new\s+(?:detached\s+)?construction",
    r"new\s+adu",
    r"new\s+unit",
    r"new\s+(?:accessory\s+)?structure",
]

_ATTACHED_SIGNALS = [
    r"attached\s+adu",
    r"attached\s+unit",
    r"attached\s+accessory",
    r"interior\s+conversion",
    r"attached\s+to\s+(?:the\s+)?(?:main|primary|existing)",
    r"addition\s+to\s+(?:the\s+)?(?:main|primary|existing)",
]

# ── construction type signals ─────────────────────────────────────────────────

_NEW_CONSTRUCTION_SIGNALS = [
    r"new\s+construction",
    r"new\s+adu",
    r"new\s+unit",
    r"new\s+building",
    r"new\s+structure",
    r"proposed\s+new",
]

_CONVERSION_SIGNALS = [
    r"conversion",
    r"convert(?:ing)?\s+(?:existing|garage|space)",
    r"existing\s+structure",
    r"existing\s+space",
    r"interior\s+remodel",
    r"interior\s+conversion",
    r"garage\s+conv",
]

# ── owner occupancy signals ───────────────────────────────────────────────────

_OWNER_OCCUPANCY_SIGNALS = [
    r"owner[\s\-]occupi",
    r"owner\s+will\s+(?:reside|occupy|live)",
    r"owner[\s\-]occupant",
    r"owner\s+resides",
    r"property\s+owner\s+(?:will\s+)?occup",
    r"owner\s+(?:occupancy|occupation)\s+(?:required|requirement|certification)",
]

# ── fire separation signals ───────────────────────────────────────────────────

_FIRE_SEPARATION_SIGNALS = [
    r"fire[\s\-]?(?:rated|separation|wall|assembly)",
    r"1[\s\-]hour\s+fire",
    r"one[\s\-]hour\s+fire",
    r"fire\s+barrier",
    r"fire\s+partition",
]


# ── node entry point ──────────────────────────────────────────────────────────

def run(state: PermitReviewState) -> dict[str, Any]:
    log: list[str] = []
    findings: list[Finding] = []

    log.append("[adu_agent] starting")

    classified_permit_type = state.get("classified_permit_type") or "adu"
    all_pages = state.get("all_pages", [])

    # Build a single lowercase corpus for signal scanning
    corpus = _build_corpus(all_pages, state)

    # ── 1. ADU subtype ────────────────────────────────────────────────────────
    adu_subtype = _detect_subtype(classified_permit_type, corpus)
    log.append(f"[adu_agent] subtype={adu_subtype}")

    # ── 2. Construction type ──────────────────────────────────────────────────
    adu_construction_type = _detect_construction_type(classified_permit_type, corpus)
    log.append(f"[adu_agent] construction_type={adu_construction_type}")

    # ── 3. Owner occupancy signal ─────────────────────────────────────────────
    owner_occ_found = _any_signal(corpus, _OWNER_OCCUPANCY_SIGNALS)
    log.append(f"[adu_agent] owner_occupancy_language={'found' if owner_occ_found else 'not found'}")

    # ── 4. Fire separation signal (relevant for attached / garage_conversion) ─
    fire_sep_found = _any_signal(corpus, _FIRE_SEPARATION_SIGNALS)

    # ── 5. Produce findings ───────────────────────────────────────────────────

    # Subtype identification — always informational
    subtype_label = _subtype_label(adu_subtype)
    findings.append(Finding(
        agent="adu_agent",
        checklist_id=None,
        title=f"ADU type identified: {subtype_label}",
        description=(
            f"This packet was classified as a {subtype_label} based on the "
            "content of the submitted documents. Downstream checks are scoped "
            "accordingly."
        ),
        severity="low",
        status="present",
        evidence=None,
        confidence=0.8 if adu_subtype != "unknown" else 0.5,
    ))

    # Owner occupancy — SAN JOSÉ ONLY.
    # California ADU law and San José's Form 312 Property Owner Declaration
    # both turn on owner occupancy. Austin's HOME Phase 1 amendments
    # ELIMINATED the owner-occupancy requirement outright, and Austin has no
    # equivalent declaration form — so asking an Austin applicant for one asks
    # for a document that does not exist.
    if not requires_adu_owner_occupancy(state.get("jurisdiction")):
        log.append("[adu_agent] owner-occupancy not required here — check suppressed")
    elif owner_occ_found:
        findings.append(Finding(
            agent="adu_agent",
            checklist_id=None,
            title="Owner occupancy language detected",
            description=(
                "Owner occupancy declaration language was found in the packet text. "
                "Confirm the formal Property Owner Declaration (Form 312) is also "
                "signed and included."
            ),
            severity="low",
            status="present",
            evidence=None,
            confidence=0.75,
        ))
    else:
        findings.append(Finding(
            agent="adu_agent",
            checklist_id=None,
            title="Owner occupancy language not found in packet text",
            description=(
                "No owner occupancy declaration language was detected in the packet. "
                "San José ADU permits require the property owner to certify occupancy "
                "via the signed Property Owner Declaration (Form 312). Ensure this "
                "language appears on the application form."
            ),
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.65,
        ))

    # Fire separation — only flag if subtype warrants it
    if adu_subtype in ("attached", "garage_conversion"):
        if fire_sep_found:
            findings.append(Finding(
                agent="adu_agent",
                checklist_id=None,
                title="Fire-rated assembly notes detected",
                description=(
                    "Fire separation documentation language was found in the packet. "
                    "Verify the assembly details meet San José requirements for the "
                    "applicable separation between the ADU and the primary structure."
                ),
                severity="low",
                status="present",
                evidence=None,
                confidence=0.7,
            ))
        else:
            findings.append(Finding(
                agent="adu_agent",
                checklist_id=None,
                title="Fire separation documentation not found",
                description=(
                    f"This {subtype_label} requires fire-rated assembly documentation "
                    "between the ADU and the primary structure. No fire separation "
                    "language was detected in the submitted documents."
                ),
                severity="high",
                status="ambiguous",
                evidence=None,
                confidence=0.7,
            ))

    log.append(
        f"[adu_agent] complete — "
        f"subtype={adu_subtype}, construction={adu_construction_type}, "
        f"{len(findings)} findings"
    )

    return {
        "adu_subtype": adu_subtype,
        "adu_construction_type": adu_construction_type,
        "findings": translate_findings(findings, state.get("jurisdiction")),
        "agent_log": log,
    }


# ── detection helpers ─────────────────────────────────────────────────────────

def _detect_subtype(classified_permit_type: str, corpus: str) -> str:
    """
    For jadu and garage_conversion the permit type IS the subtype.
    For 'adu', scan for detached vs attached signals; default to detached
    (the most common San José ADU type) when signals are ambiguous.
    """
    if classified_permit_type in ("jadu", "garage_conversion"):
        return classified_permit_type

    attached_score = sum(
        1 for pat in _ATTACHED_SIGNALS if re.search(pat, corpus)
    )
    detached_score = sum(
        1 for pat in _DETACHED_SIGNALS if re.search(pat, corpus)
    )

    if attached_score > detached_score:
        return "attached"
    if detached_score > 0:
        return "detached"
    # Neither signal found — default to detached (most common, safer assumption)
    return "detached"


def _detect_construction_type(classified_permit_type: str, corpus: str) -> str:
    if classified_permit_type == "garage_conversion":
        return "conversion"

    new_score = sum(
        1 for pat in _NEW_CONSTRUCTION_SIGNALS if re.search(pat, corpus)
    )
    conv_score = sum(
        1 for pat in _CONVERSION_SIGNALS if re.search(pat, corpus)
    )

    if new_score > conv_score:
        return "new_construction"
    if conv_score > new_score:
        return "conversion"
    return "unknown"


def _any_signal(corpus: str, patterns: list[str]) -> bool:
    return any(re.search(pat, corpus) for pat in patterns)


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
    page_text = " ".join(
        (p.get("text") or "")[:_PAGE_TEXT_CHARS] for p in all_pages
    )
    sheet_text = " ".join(state.get("sheet_index", []))
    return (page_text + " " + sheet_text).lower()


def _subtype_label(adu_subtype: str) -> str:
    return {
        "detached":          "Detached ADU",
        "attached":          "Attached ADU",
        "jadu":              "Junior ADU (JADU)",
        "garage_conversion": "Garage Conversion ADU",
        "unknown":           "ADU (subtype undetermined)",
    }.get(adu_subtype, "ADU")
