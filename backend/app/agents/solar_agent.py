"""
Solar Agent — Phase 7

San José solar / storage permit orchestrator. Runs after Permit Classification
when `classified_permit_type == "solar_storage"`, before the validation
pipeline (Missing Document → Field Validator).

Responsibilities:
  1. Subtype detection — rooftop_pv | ground_mount | combined_pv_ess |
     storage_only | unknown.
  2. System size extraction — kW DC and module count parsed from packet text.
  3. Storage detection — sets `solar_includes_storage` for downstream
     condition evaluation in Missing Document.
  4. Rapid-shutdown coverage signal — high-priority NEC 690.12 check;
     rooftop PV packets that don't mention RSD almost always bounce.
  5. Fire-access pathway signal — CRC R331 / 3-ft pathway language scan on
     rooftop arrays.
  6. Structural retrofit consideration — flags retrofit installs that don't
     mention a PE structural letter.

Writes state fields:
    solar_subtype, solar_system_size_kw, solar_module_count,
    solar_includes_storage
"""

from __future__ import annotations

import re
from typing import Any, Optional

from .code_vocabulary import translate_findings
from .jurisdictions import applies_california_code
from .state import Finding, PermitReviewState
from .tools.checklist_tools import CORPUS_CHARS_PER_PAGE


# ── subtype signals ───────────────────────────────────────────────────────────

_ROOFTOP_SIGNALS = [
    r"roof[\s\-]?(?:top|mount)",
    r"rooftop\s+pv",
    r"roof\s+(?:mounted|array)",
    r"composition\s+shingle",
    r"comp\s+shingle",
    r"asphalt\s+shingle",
]

_GROUND_MOUNT_SIGNALS = [
    r"ground[\s\-]mount",
    r"ground\s+array",
    r"pole\s+mount",
    r"ballast(?:ed)?\s+(?:foundation|mount|array)",
    r"helical\s+pile",
    r"driven\s+pile",
]

_STORAGE_SIGNALS = [
    r"\bess\b",
    r"battery\s+(?:storage|system|backup|module|pack)",
    r"energy\s+storage",
    r"stationary\s+storage",
    r"powerwall",
    r"\bbess\b",
    r"ul\s*9540",
    r"li[\-\s]?ion",
    r"lithium\s+iron",
    r"\blfp\b",
]

# Storage-only retrofit signals (no new PV)
_STORAGE_ONLY_SIGNALS = [
    r"storage[\s\-]only",
    r"battery[\s\-]only",
    r"add(?:ing)?\s+battery\s+to\s+existing",
    r"retrofit\s+battery",
    r"existing\s+(?:pv|solar)\s+system",
]


# ── rapid shutdown ────────────────────────────────────────────────────────────

_RSD_SIGNALS = [
    r"rapid[\s\-]?shutdown",
    r"\brsd\b",
    r"nec\s+690[\.\s]?12",
    r"module[\s\-]?level\s+(?:shutdown|rapid)",
    r"\bmlpe\b",
    r"shutdown\s+initiator",
]


# ── fire access pathway ───────────────────────────────────────────────────────

_FIRE_PATHWAY_SIGNALS = [
    r"fire\s+access",
    r"access\s+pathway",
    r"3\s*(?:'|ft|foot|feet)\s+(?:pathway|setback|access)",
    r"crc\s+r3?31",
    r"\br331\b",
    r"setback\s+from\s+(?:ridge|hip|eave)",
    r"18\s*(?:in|inch|inches|\")\s+from\s+ridge",
]


# ── retrofit vs new construction ──────────────────────────────────────────────

_RETROFIT_SIGNALS = [
    r"existing\s+(?:roof|home|dwelling|structure|residence)",
    r"\bretrofit\b",
    r"add(?:ing)?\s+solar\s+to",
    r"new\s+(?:pv\s+)?system\s+on\s+existing",
]

_NEW_BUILD_SIGNALS = [
    r"new\s+construction\s+(?:pv|solar)",
    r"new\s+home\s+(?:pv|solar)",
    r"part\s+of\s+new\s+construction",
]


# ── structural / PE letter signals ────────────────────────────────────────────

_PE_LETTER_SIGNALS = [
    r"\bpe\s+letter",
    r"professional\s+engineer",
    r"structural\s+(?:letter|certification|verification|analysis)",
    r"engineer'?s\s+letter",
    r"stamped\s+(?:letter|calc)",
    r"roof\s+load\s+(?:letter|certification|analysis)",
    r"wind\s+uplift\s+(?:calc|analysis|letter)",
]


# ── system size extraction ────────────────────────────────────────────────────

# Match "5.2 kW", "10 kW DC", "7.04kW system" — captures the numeric value
_KW_PATTERN = re.compile(
    r"(\d+(?:\.\d+)?)\s*kw\s*(?:dc|ac|system|pv|stc|rated)?\b",
    re.IGNORECASE,
)

# Match "12 modules", "20 panels"
_MODULE_COUNT_PATTERN = re.compile(
    r"\b(\d{1,3})\s*(?:modules?|panels?)\b",
    re.IGNORECASE,
)


# ── node entry point ──────────────────────────────────────────────────────────

def run(state: PermitReviewState) -> dict[str, Any]:
    log: list[str] = []
    findings: list[Finding] = []

    log.append("[solar_agent] starting")

    all_pages = state.get("all_pages", [])
    corpus = _build_corpus(all_pages, state)

    # ── 1. Subtype + storage detection ────────────────────────────────────────
    includes_storage = _any_signal(corpus, _STORAGE_SIGNALS)
    storage_only = _any_signal(corpus, _STORAGE_ONLY_SIGNALS)
    ground_mount = _any_signal(corpus, _GROUND_MOUNT_SIGNALS)
    rooftop = _any_signal(corpus, _ROOFTOP_SIGNALS)

    if storage_only:
        subtype = "storage_only"
    elif ground_mount and not rooftop:
        subtype = "ground_mount"
    elif includes_storage and (rooftop or not ground_mount):
        subtype = "combined_pv_ess"
    elif rooftop:
        subtype = "rooftop_pv"
    else:
        # Default to rooftop_pv — by far the most common subtype in the
        # SJ residential solar market.
        subtype = "rooftop_pv"

    log.append(
        f"[solar_agent] subtype={subtype} "
        f"(storage={includes_storage}, ground={ground_mount}, rooftop={rooftop})"
    )

    # ── 2. System size ────────────────────────────────────────────────────────
    system_size_kw = _extract_system_size_kw(corpus)
    module_count = _extract_module_count(corpus)
    log.append(
        f"[solar_agent] system_size_kw={system_size_kw} module_count={module_count}"
    )

    # ── 3. Findings: subtype identification (always informational) ───────────
    subtype_label = _subtype_label(subtype, includes_storage)
    findings.append(Finding(
        agent="solar_agent",
        checklist_id=None,
        title=f"System type identified: {subtype_label}",
        description=(
            f"This packet was classified as a {subtype_label} based on the "
            "submitted documents. Downstream checks (battery setbacks, "
            "structural letter, fire-access pathway) are scoped accordingly."
        ),
        severity="low",
        status="present",
        evidence=None,
        confidence=0.8 if (rooftop or ground_mount or storage_only) else 0.6,
    ))

    # ── 4. System size summary (informational when known) ───────────────────
    if system_size_kw is not None or module_count is not None:
        parts = []
        if system_size_kw is not None:
            parts.append(f"{system_size_kw:g} kW")
        if module_count is not None:
            parts.append(f"{module_count} modules")
        size_str = ", ".join(parts)
        findings.append(Finding(
            agent="solar_agent",
            checklist_id=None,
            title=f"System size detected: {size_str}",
            description=(
                "Approximate system size parsed from packet text. Verify "
                "this matches the single-line diagram, module datasheet "
                "quantities, and the service load calculation."
            ),
            severity="low",
            status="present",
            evidence=None,
            confidence=0.7,
        ))

    # ── 5. Rapid shutdown (HIGH — most common rooftop PV rejection) ─────────
    rsd_found = _any_signal(corpus, _RSD_SIGNALS)
    if subtype != "storage_only":
        if not rsd_found:
            findings.append(Finding(
                agent="solar_agent",
                checklist_id=None,
                title="Rapid shutdown (NEC 690.12) language not detected",
                description=(
                    "No rapid-shutdown documentation language was detected "
                    "in the packet. All roof-mounted PV systems must show "
                    "NEC 690.12 module-level rapid shutdown compliance, "
                    "including a labeled initiator switch at or near the "
                    "service panel and array de-energization to ≤80 V "
                    "within 30 s. Intake reviewers reject packets that "
                    "don't make this explicit."
                ),
                severity="high",
                status="ambiguous",
                evidence=None,
                confidence=0.7,
            ))
        else:
            findings.append(Finding(
                agent="solar_agent",
                checklist_id=None,
                title="Rapid shutdown coverage noted in packet",
                description=(
                    "Rapid-shutdown language was detected in the packet. "
                    "Verify the labeled initiator switch is shown on the "
                    "single-line diagram and the deactivation behavior is "
                    "called out."
                ),
                severity="low",
                status="present",
                evidence=None,
                confidence=0.7,
            ))

    # ── 6. Fire-access pathway (rooftop-only) ───────────────────────────────
    # SAN JOSÉ ONLY. The setback dimensions cited here are CRC R324 / CFC
    # 605.11 as amended in California. Austin reviews rooftop PV through the
    # Austin Energy Auxiliary Power EP, which does not apply the California
    # pathway geometry — austin_review covers the Austin routing forks
    # (ground-mount/BIPV building permit, ESS → DGPR) instead.
    if (applies_california_code(state.get("jurisdiction"))
            and subtype in ("rooftop_pv", "combined_pv_ess")):
        if not _any_signal(corpus, _FIRE_PATHWAY_SIGNALS):
            findings.append(Finding(
                agent="solar_agent",
                checklist_id=None,
                title="Fire-access pathway language not detected",
                description=(
                    "No fire-access pathway documentation was found in the "
                    "packet. Rooftop PV must show CRC / CFC-compliant access "
                    "pathways on the roof plan (typically 3 ft along ridges "
                    "and hips, 18 in setback from the ridge for single-"
                    "family residential)."
                ),
                severity="medium",
                status="ambiguous",
                evidence=None,
                confidence=0.6,
            ))

    # ── 7. Structural retrofit consideration ────────────────────────────────
    retrofit_signal = _any_signal(corpus, _RETROFIT_SIGNALS)
    new_build_signal = _any_signal(corpus, _NEW_BUILD_SIGNALS)
    pe_letter_signal = _any_signal(corpus, _PE_LETTER_SIGNALS)

    # Default to retrofit when nothing positively indicates new construction
    is_retrofit = retrofit_signal or not new_build_signal
    if subtype in ("rooftop_pv", "combined_pv_ess") and is_retrofit and not pe_letter_signal:
        findings.append(Finding(
            agent="solar_agent",
            checklist_id=None,
            title="No structural / PE-letter language detected for retrofit",
            description=(
                "This appears to be a retrofit on an existing roof. "
                "Reviewers typically require a PE-stamped structural letter "
                "(or a pre-engineered datasheet keyed to the install) "
                "confirming the existing roof can support the added dead and "
                "wind-uplift loads from the mounting system. No such "
                "language was found in the packet text."
            ),
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.55,
        ))

    log.append(
        f"[solar_agent] complete — subtype={subtype}, {len(findings)} findings"
    )

    return {
        "solar_subtype": subtype,
        "solar_system_size_kw": system_size_kw,
        "solar_module_count": module_count,
        "solar_includes_storage": includes_storage,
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


def _extract_system_size_kw(corpus: str) -> Optional[float]:
    """Largest plausible residential-range kW value mentioned in the corpus."""
    matches = _KW_PATTERN.findall(corpus)
    if not matches:
        return None
    values = []
    for m in matches:
        try:
            v = float(m)
            # Residential range — drops obvious false hits (e.g. "2500 kW" in
            # boilerplate fine print, "0.1 kW" parsed from a fraction).
            if 0.5 <= v <= 100:
                values.append(v)
        except ValueError:
            pass
    return max(values) if values else None


def _extract_module_count(corpus: str) -> Optional[int]:
    matches = _MODULE_COUNT_PATTERN.findall(corpus)
    if not matches:
        return None
    values = []
    for m in matches:
        try:
            v = int(m)
            # Plausible residential range; filters out things like "1 panel" or
            # "200 panels" which usually point at boilerplate.
            if 4 <= v <= 100:
                values.append(v)
        except ValueError:
            pass
    return max(values) if values else None


def _subtype_label(subtype: str, includes_storage: bool) -> str:
    base = {
        "rooftop_pv":      "Rooftop solar PV",
        "ground_mount":    "Ground-mount solar PV",
        "combined_pv_ess": "Rooftop solar PV + battery storage",
        "storage_only":    "Battery / ESS retrofit (no new PV)",
        "unknown":         "Solar / storage (subtype undetermined)",
    }.get(subtype, "Solar / storage")
    if subtype == "rooftop_pv" and includes_storage:
        return base + " with battery storage"
    return base
