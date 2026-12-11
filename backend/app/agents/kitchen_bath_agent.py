"""
Kitchen / Bath Agent — Phase 7

San José kitchen / bathroom remodel orchestrator. Runs after Permit
Classification when `classified_permit_type` is `kitchen_remodel` or
`bathroom_remodel`, before the validation pipeline (Missing Document →
Field Validator).

Responsibilities:
  1. Subtype detection — kitchen | bathroom | kitchen_and_bath | unknown.
  2. Remodel-class routing signal — San José splits remodels into *minor*
     (online permit at SJPermits.org, no plan review: in-place fixture
     swaps) and *major* (plan review: wall/window changes, framing
     changes, relocated or added fixtures). The agent detects which path
     the packet's scope implies and flags scope ambiguity.
  3. Scope flags for downstream condition evaluation — structural change,
     fixture relocation, window/door change, gas work. Written to state
     so Missing Document's `evaluate_condition` can trust them over raw
     corpus keyword scans.
  4. High-rejection signal scans — Title 24 §150.0(k) lighting notes,
     smoke/CO alarm notes (CRC R314/R315), ventilation (bath fan /
     range hood), SB 407 / CALGreen fixture compliance, and the
     existing-vs-proposed floor plan distinction.

Writes state fields:
    kb_subtype, kb_remodel_class, kb_structural_change,
    kb_fixture_relocation, kb_window_door_change, kb_gas_work
"""

from __future__ import annotations

import re
from typing import Any

from .code_vocabulary import translate_findings
from .jurisdictions import applies_california_code, uses_sj_permit_process
from .state import Finding, PermitReviewState
from .tools.checklist_tools import CORPUS_CHARS_PER_PAGE


# ── subtype signals ───────────────────────────────────────────────────────────

_KITCHEN_SIGNALS = [
    r"kitchen\s+(?:remodel|renovation|alteration|layout|plan)",
    r"\bkitchen\b",
    r"range\s+hood",
    r"\bcooktop\b",
    r"kitchen\s+island",
    r"\bbacksplash\b",
]

_BATHROOM_SIGNALS = [
    r"bath(?:room)?\s+(?:remodel|renovation|alteration|layout|plan)",
    r"\bbathroom\b",
    r"\bshower\b",
    r"\bbathtub\b",
    r"\btub\b",
    r"\bvanity\b",
    r"water\s+closet",
    r"\bwc\b",
]


# ── remodel-class signals (San José minor vs major split) ─────────────────────

_STRUCTURAL_SIGNALS = [
    r"remov(?:e|ing|al)\s+(?:\(e\)\s+)?(?:bearing\s+)?wall",
    r"wall\s+(?:to\s+be\s+)?(?:removed|demolished)",
    r"load[\s\-]?bearing",
    r"bearing\s+wall",
    r"new\s+(?:beam|header)",
    r"\blvl\b",
    r"\bglulam\b",
    r"beam\s+calc",
    r"header\s+schedule",
    r"shear\s+wall",
    r"framing\s+(?:plan|modification|change)",
    r"demo(?:lition)?\s+plan",
]

_FIXTURE_RELOCATION_SIGNALS = [
    r"relocat(?:e|ed|ing|ion)",
    r"new\s+(?:sink|toilet|shower|tub|fixture)\s+location",
    r"mov(?:e|ed|ing)\s+(?:the\s+)?(?:sink|toilet|shower|tub|range|cooktop|dishwasher)",
    r"tub[\s\-]to[\s\-]shower",
    r"convert\s+(?:the\s+)?tub",
    r"add(?:ed|ing)?\s+(?:a\s+)?(?:sink|toilet|shower|bathroom|half\s+bath|powder)",
    r"new\s+(?:island|peninsula)\s+sink",
    r"\bdwv\b",
    r"drain\s*,?\s*waste\s*,?\s*(?:and\s+)?vent",
    r"plumbing\s+isometric",
]

_WINDOW_DOOR_SIGNALS = [
    r"new\s+window",
    r"window\s+(?:relocat|enlarg|infill|opening)",
    r"enlarg(?:e|ed|ing)\s+(?:the\s+)?window",
    r"infill\s+(?:\(e\)\s+)?window",
    r"new\s+door\s+opening",
    r"relocat\w*\s+door",
    r"window\s+schedule",
    r"\(n\)\s+window",
]

_GAS_SIGNALS = [
    r"gas\s+(?:line|pip(?:e|ing)|range|cooktop|outlet)",
    r"new\s+gas",
    r"extend\s+gas",
    r"fuel\s+gas",
    r"gas\s+isometric",
]

# In-place / like-for-like scope — points at the SJPermits.org online
# minor permit rather than plan review
_MINOR_SCOPE_SIGNALS = [
    r"like[\s\-]for[\s\-]like",
    r"in[\s\-]kind",
    r"same\s+location",
    r"existing\s+location",
    r"no\s+structural",
    r"fixtures?\s+(?:to\s+)?remain",
    r"no\s+(?:wall|layout|plumbing)\s+changes?",
]


# ── high-rejection compliance signals ─────────────────────────────────────────

_TITLE24_LIGHTING_SIGNALS = [
    r"title\s*24",
    r"high[\s\-]efficacy",
    r"\bja8\b",
    r"150\.0\(k\)",
    r"vacancy\s+sensor",
    r"cf[\-\s]?1r",
]

_SMOKE_CO_SIGNALS = [
    r"smoke\s+(?:alarm|detector)",
    r"carbon\s+monoxide",
    r"co\s+(?:alarm|detector)",
    r"\br314\b",
    r"\br315\b",
]

_BATH_VENT_SIGNALS = [
    r"exhaust\s+fan",
    r"bath\s+fan",
    r"\bhumidistat\b",
    r"\d+\s*cfm",
    r"ventilation\s+fan",
]

_KITCHEN_VENT_SIGNALS = [
    r"range\s+hood",
    r"kitchen\s+hood",
    r"hood\s+vent",
    r"\d+\s*cfm",
    r"makeup\s+air",
    r"exhaust\s+(?:duct|fan)",
]

_WATER_FIXTURE_SIGNALS = [
    r"\bcalgreen\b",
    r"sb\s*407",
    r"1\.28\s*gpf",
    r"1\.8\s*gpm",
    r"1\.2\s*gpm",
    r"water[\s\-]conserving",
    r"low[\s\-]flow",
    r"flow\s+rate",
]

_EXISTING_PROPOSED_SIGNALS = [
    r"existing\s+(?:floor\s+)?plan",
    r"proposed\s+(?:floor\s+)?plan",
    r"\(e\)\s+(?:floor\s+)?plan",
    r"\(n\)\s+(?:floor\s+)?plan",
    r"demo(?:lition)?\s+plan",
    r"existing\s+(?:and|&|/)\s+proposed",
]

_ENGINEERING_SIGNALS = [
    r"structural\s+calc",
    r"beam\s+calc",
    r"\bengineer\b",
    r"professional\s+engineer",
    r"stamped",
    r"\bp\.?e\.?\s+(?:letter|stamp)",
    r"structural\s+(?:plan|sheet|detail)",
]


# ── node entry point ──────────────────────────────────────────────────────────

def run(state: PermitReviewState) -> dict[str, Any]:
    log: list[str] = []
    findings: list[Finding] = []

    log.append("[kitchen_bath_agent] starting")

    all_pages = state.get("all_pages", [])
    corpus = _build_corpus(all_pages, state)
    classified = state.get("classified_permit_type") or ""

    # Scope detection below is jurisdiction-neutral — reading a plan for
    # fixtures, wall changes and gas work is a property of the drawings. The
    # CODE-COMPLIANCE findings are not, so the California-specific ones are
    # gated on these flags. Two separate questions: Title 24 and CALGreen
    # are STATEWIDE (so San Francisco needs them), while the OTC-vs-SJePlans
    # routing fork is San José’s own process and nobody else’s.
    ca_code = applies_california_code(state.get("jurisdiction"))
    sj_process = uses_sj_permit_process(state.get("jurisdiction"))
    if not ca_code:
        log.append(
            "[kitchen_bath_agent] non-California code family — "
            "Title 24 / CALGreen checks suppressed"
        )
    if not sj_process:
        log.append(
            "[kitchen_bath_agent] not San José’s permit process — "
            "SJPermits/SJePlans routing fork suppressed"
        )

    # ── 1. Subtype detection ──────────────────────────────────────────────────
    kitchen = _any_signal(corpus, _KITCHEN_SIGNALS)
    bathroom = _any_signal(corpus, _BATHROOM_SIGNALS)

    if kitchen and bathroom:
        subtype = "kitchen_and_bath"
    elif kitchen:
        subtype = "kitchen"
    elif bathroom:
        subtype = "bathroom"
    else:
        # Trust the classifier's split when the corpus is thin
        subtype = "kitchen" if classified == "kitchen_remodel" else (
            "bathroom" if classified == "bathroom_remodel" else "unknown"
        )

    log.append(
        f"[kitchen_bath_agent] subtype={subtype} "
        f"(kitchen={kitchen}, bathroom={bathroom})"
    )

    # ── 2. Scope flags ────────────────────────────────────────────────────────
    structural_change = _any_signal(corpus, _STRUCTURAL_SIGNALS)
    fixture_relocation = _any_signal(corpus, _FIXTURE_RELOCATION_SIGNALS)
    window_door_change = _any_signal(corpus, _WINDOW_DOOR_SIGNALS)
    gas_work = _any_signal(corpus, _GAS_SIGNALS)
    minor_scope = _any_signal(corpus, _MINOR_SCOPE_SIGNALS)

    is_major = structural_change or fixture_relocation or window_door_change
    if is_major:
        remodel_class = "major"
    elif minor_scope:
        remodel_class = "minor"
    else:
        remodel_class = "unknown"

    log.append(
        f"[kitchen_bath_agent] class={remodel_class} "
        f"(structural={structural_change}, relocation={fixture_relocation}, "
        f"window_door={window_door_change}, gas={gas_work}, minor_scope={minor_scope})"
    )

    # ── 3. Findings: subtype identification (always informational) ───────────
    findings.append(Finding(
        agent="kitchen_bath_agent",
        checklist_id=None,
        title=f"Project type identified: {_subtype_label(subtype)}",
        description=(
            f"This packet was classified as a {_subtype_label(subtype)} based "
            "on the submitted documents. Downstream checks (ventilation, "
            "clearances, electrical circuits) are scoped accordingly."
        ),
        severity="low",
        status="present",
        evidence=None,
        confidence=0.8 if (kitchen or bathroom) else 0.6,
    ))

    # ── 4. Remodel-class routing (San José minor vs major) ───────────────────
    # SAN JOSÉ ONLY. The minor-vs-major fork routes between SJPermits.org's
    # online permit and SJePlans plan review. Austin has neither: it issues one
    # Interior Remodel permit through AB+C and forks on TRADE permits instead,
    # which austin_review covers.
    if sj_process and remodel_class == "major":
        scope_bits = []
        if structural_change:
            scope_bits.append("wall / framing changes")
        if fixture_relocation:
            scope_bits.append("relocated or added fixtures")
        if window_door_change:
            scope_bits.append("window / door changes")
        findings.append(Finding(
            agent="kitchen_bath_agent",
            checklist_id=None,
            title="Major remodel — plan review path confirmed",
            description=(
                f"The packet scope includes {', '.join(scope_bits)}, which "
                "puts this project on San José's major-remodel path (full "
                "plan review via SJePlans). The checks below assume the "
                "complete plan-review document set is required."
            ),
            severity="low",
            status="present",
            evidence=None,
            confidence=0.8,
        ))
    elif sj_process and remodel_class == "minor":
        findings.append(Finding(
            agent="kitchen_bath_agent",
            checklist_id=None,
            title="Scope may qualify for the SJPermits.org online minor permit",
            description=(
                "The packet describes in-place fixture replacement with no "
                "wall, window, or fixture-location changes. San José issues "
                "minor kitchen/bathroom remodel permits online at "
                "SJPermits.org without plan review — if that matches the "
                "actual scope, a full plan submittal may be unnecessary. "
                "Verify nothing in the scope relocates fixtures or alters "
                "framing before taking the online path."
            ),
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.6,
        ))
    elif sj_process:
        findings.append(Finding(
            agent="kitchen_bath_agent",
            checklist_id=None,
            title="Remodel scope is ambiguous — reviewers cannot route the project",
            description=(
                "The packet does not clearly state whether walls, windows, "
                "or fixture locations change. San José routes remodels to "
                "either the online minor permit (in-place replacement only) "
                "or full plan review (any layout, framing, or fixture-count "
                "change) — a scope of work that doesn't make this explicit "
                "is a common cause of intake rejection. State what moves "
                "and what stays."
            ),
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.65,
        ))

    # ── 5. Existing vs proposed floor plan distinction ────────────────────────
    if not _any_signal(corpus, _EXISTING_PROPOSED_SIGNALS):
        findings.append(Finding(
            agent="kitchen_bath_agent",
            checklist_id=None,
            title="Existing-vs-proposed plan distinction not detected",
            description=(
                "No 'existing plan' / 'proposed plan' / demolition-plan "
                "labels were detected. Remodel submittals must show the "
                "existing layout alongside the proposed layout (or a demo "
                "plan with a wall legend) so the reviewer can see exactly "
                "which walls and fixtures change."
            ),
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.65,
        ))

    # ── 6. Title 24 lighting note (most common intake correction) ────────────
    # SAN JOSÉ ONLY. Title 24 Part 6 §150.0(k) is California energy code.
    # Austin's energy path is the 2024 IECC, which has no JA8 high-efficacy or
    # vacancy-sensor equivalent — flagging its absence there would be a
    # confident finding about a code Texas does not enforce.
    if ca_code and not _any_signal(corpus, _TITLE24_LIGHTING_SIGNALS):
        findings.append(Finding(
            agent="kitchen_bath_agent",
            checklist_id=None,
            title="Title 24 lighting compliance language not detected",
            description=(
                "No Title 24 §150.0(k) lighting notes were detected. All "
                "new or replaced luminaires in a remodel must be high-"
                "efficacy (JA8-certified for screw-base), with a vacancy "
                "sensor or dimmer in bathrooms and dimmer/vacancy-sensor "
                "controls for most kitchen lighting. Add a lighting "
                "compliance note or fixture schedule to the electrical "
                "sheet."
            ),
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.7,
        ))

    # ── 7. Smoke / CO alarm note ──────────────────────────────────────────────
    if not _any_signal(corpus, _SMOKE_CO_SIGNALS):
        findings.append(Finding(
            agent="kitchen_bath_agent",
            checklist_id=None,
            title="Smoke / CO alarm compliance note not detected",
            description=(
                "Permitted interior alterations can trigger whole-dwelling "
                "smoke and carbon-monoxide alarm compliance. Plans must note "
                "alarm locations (each "
                "bedroom, hall outside sleeping areas, every story) or "
                "include the self-certification. No alarm language was "
                "found in the packet."
            ),
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.7,
        ))

    # ── 8. Ventilation (subtype-scoped) ───────────────────────────────────────
    if subtype in ("bathroom", "kitchen_and_bath"):
        if not _any_signal(corpus, _BATH_VENT_SIGNALS):
            findings.append(Finding(
                agent="kitchen_bath_agent",
                checklist_id=None,
                title="Bathroom exhaust ventilation not detected",
                # The requirement is real in every city; only the citation is
                # jurisdictional, so the citation is written in San José's
                # vocabulary and translated at the return boundary by
                # `code_vocabulary.translate_findings`. The previous
                # `if sj_only else <Austin citation>` ternary sent NYC a 2024 IRC
                # section number, and NYC adopts no residential code.
                description=(
                    "No bathroom exhaust fan documentation was found. "
                    "Bathrooms with a tub or shower need a humidistat-"
                    "controlled exhaust fan (min 50 cfm intermittent) "
                    "ducted to the exterior per CRC R303.3 / CALGreen 4.506"
                    " — an openable window alone does not comply."
                ),
                severity="medium",
                status="ambiguous",
                evidence=None,
                confidence=0.65,
            ))
    if subtype in ("kitchen", "kitchen_and_bath"):
        if not _any_signal(corpus, _KITCHEN_VENT_SIGNALS):
            findings.append(Finding(
                agent="kitchen_bath_agent",
                checklist_id=None,
                title="Kitchen range hood / exhaust not detected",
                description=(
                    "No range hood or kitchen exhaust documentation was "
                    "found. Kitchens need a vented range hood (min 100 cfm "
                    "intermittent) ducted to the exterior per ASHRAE 62.2, "
                    "with makeup air when total exhaust exceeds 400 cfm. "
                    "Show the hood, CFM rating, and duct termination."
                ),
                severity="medium",
                status="ambiguous",
                evidence=None,
                confidence=0.65,
            ))

    # ── 9. Water-conserving fixture note ──────────────────────────────────────
    # SAN JOSÉ ONLY. CALGreen 4.303 and SB 407 are California measures; Texas
    # adopts neither, and Austin has no CALGreen analog at all.
    if ca_code and not _any_signal(corpus, _WATER_FIXTURE_SIGNALS):
        findings.append(Finding(
            agent="kitchen_bath_agent",
            checklist_id=None,
            title="Water-conserving fixture (CALGreen / SB 407) note not detected",
            description=(
                "No CALGreen 4.303 / SB 407 fixture-flow language was "
                "found. New fixtures must meet flow limits (toilets 1.28 "
                "gpf, showerheads 1.8 gpm, bath faucets 1.2 gpm, kitchen "
                "faucets 1.8 gpm), and SB 407 requires bringing all "
                "noncompliant fixtures in pre-1994 dwellings up to "
                "standard when permit work occurs."
            ),
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.6,
        ))

    # ── 10. Structural work without engineering language ─────────────────────
    if structural_change and not _any_signal(corpus, _ENGINEERING_SIGNALS):
        jurisdiction = (state.get("jurisdiction") or "").lower()
        if jurisdiction == "nyc":
            structural_close = (
                "The New York State PE or RA Applicant of Record must show the "
                "member sizing and complete load path on the sealed filing set."
            )
        elif jurisdiction == "austin":
            structural_close = (
                "Austin plan review requires member sizing and a complete load "
                "path, with sealed calculations when the work is not prescriptive."
            )
        elif ca_code:
            structural_close = (
                "The California filing must show member sizing and a complete "
                "load path, with engineered calculations beyond prescriptive limits."
            )
        else:
            structural_close = (
                "The filing must show member sizing and a complete load path, "
                "with engineering where the adopted code requires it."
            )
        findings.append(Finding(
            agent="kitchen_bath_agent",
            checklist_id=None,
            title="Structural changes without engineering documentation language",
            description=(
                "The packet indicates wall or framing changes, but no "
                "structural calculation, framing plan, or engineer "
                "language was detected. Load-bearing modifications need "
                "beam/header sizing with a load path to footings. "
                + structural_close
            ),
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.6,
        ))

    log.append(
        f"[kitchen_bath_agent] complete — subtype={subtype}, "
        f"class={remodel_class}, {len(findings)} findings"
    )

    return {
        "kb_subtype": subtype,
        "kb_remodel_class": remodel_class,
        "kb_structural_change": structural_change,
        "kb_fixture_relocation": fixture_relocation,
        "kb_window_door_change": window_door_change,
        "kb_gas_work": gas_work,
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


def _subtype_label(subtype: str) -> str:
    return {
        "kitchen":          "Kitchen remodel",
        "bathroom":         "Bathroom remodel",
        "kitchen_and_bath": "Kitchen + bathroom remodel",
        "unknown":          "Kitchen / bath remodel (room undetermined)",
    }.get(subtype, "Kitchen / bath remodel")
