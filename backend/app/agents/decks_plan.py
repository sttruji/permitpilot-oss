"""
Decks Plan Agent — Phase 7 (Deep Scan)

Vision analog of `solar_site_plan.py` and `kitchen_bath_plan.py` for deck
permit packets. Runs on the deep-scan path for `classified_permit_type ==
"decks"`, replacing the ADU-shaped site_plan agent.

Deck reviewers don't check setback diagrams (zoning still runs upstream)
or ADU floor-plan elements. They check the elements whose absence drives
the top deck plan-check corrections:

  1. Footing detail — depth callout + post-base hardware (critical)
  2. Ledger attachment detail (critical when attached_to_dwelling)
  3. Lateral tension tie detail R507.9.2 (critical when attached)
  4. Connection details — post-to-beam, joist hangers (high)
  5. Guardrail detail with post connection (critical when elevated)
  6. Stair detail with handrail (high when has_stairs)
  7. Framing plan — joist + beam + post layout (critical)
  8. Height-above-grade callouts on elevations (high)
  9. Dimensions + scale (medium)

Pages judged `not_a_deck_plan` (specs, hardware cut sheets, the permit
application form itself) are silently skipped, mirroring solar's
`not_a_roof_plan` and kitchen/bath's `not_a_remodel_plan` behavior.

When the deck is freestanding-only and the agent has no attached-ledger
flag, ledger / lateral-tie elements are dropped from the schema — they
genuinely do not apply.
"""

from __future__ import annotations

import json
from typing import Any, Optional

from ..core.llm import call_claude
from .code_vocabulary import for_jurisdiction
from .state import Finding, PermitReviewState

MODEL = "claude-sonnet-4-6"

# Page types most likely to contain deck plan elements. SJ deck plan sets
# tend to land on these sheet types after ingestion classification.
_RELEVANT_SHEET_TYPES = {
    "site_plan", "floor_plan", "structural", "detail_sheet",
    "foundation", "elevation",
}

_MAX_PAGES_ANALYZED = 8

# Status precedence for aggregation across multiple analyzed pages.
# `present` on any page wins — the canonical detail sheet for an element
# (e.g. ledger detail on D-1.0) doesn't need to repeat on every other sheet.
_STATUS_RANK = {"present": 3, "partial": 2, "absent": 1, "unknown": 0}
_OVERALL_RANK = {"complete": 3, "mostly_complete": 2, "incomplete": 1, "unknown": 0}


# Per-element severity when the element is `absent`. Elements with severity
# `critical` reflect items that San José Standard Plan Review will not
# approve without (footings, framing, attached-deck ledger + lateral tie).
_ABSENT_FINDINGS: dict[str, tuple[str, str]] = {
    "framing_plan":         ("critical", "Deck plan: framing plan (joists / beams / posts) not shown"),
    "footing_detail":       ("critical", "Deck plan: footing detail with depth callout not shown"),
    "ledger_detail":        ("critical", "Deck plan: ledger attachment detail not shown"),
    "lateral_tie_detail":   ("critical", "Deck plan: lateral tension tie detail (R507.9.2) not shown"),
    "connection_details":   ("high",     "Deck plan: post-beam / joist-hanger connection details not shown"),
    "guardrail_detail":     ("critical", "Deck plan: guardrail detail with post connection not shown"),
    "stair_detail":         ("high",     "Deck plan: stair detail with handrail not shown"),
    "height_callouts":      ("high",     "Deck plan: height-above-grade callouts not shown on elevations"),
    "dimensions":           ("medium",   "Deck plan: dimensions not shown"),
    "scale":                ("medium",   "Deck plan: scale not shown"),
}

_PARTIAL_SEVERITY: dict[str, str] = {
    "framing_plan":        "high",
    "footing_detail":      "high",
    "ledger_detail":       "high",
    "lateral_tie_detail":  "high",
    "connection_details":  "medium",
    "guardrail_detail":    "high",
    "stair_detail":        "medium",
    "height_callouts":     "medium",
    "dimensions":          "low",
    "scale":               "low",
}


# ── system prompt ─────────────────────────────────────────────────────────────

def _build_system_prompt(
    attached: bool,
    elevated: bool,
    has_stairs: bool,
) -> str:
    """
    The schema the LLM evaluates against is identical in keys; what changes
    is the emphasis in the human-readable description. We always ask about
    every element so the JSON parser can rely on a stable shape, but we
    tell the model which elements are critical for this deck's context.
    """
    attached_clause = (
        "This is an ATTACHED deck (ledger to dwelling) — the ledger "
        "attachment detail AND the R507.9.2 lateral tension tie detail "
        "(two hold-downs at 1500 lb each, e.g. Simpson DTT2Z) are both "
        "critical and must be visible."
        if attached else
        "This deck has no ledger to a dwelling (freestanding or "
        "attachment is undetermined) — ledger_detail and lateral_tie_detail "
        "may legitimately be absent. Mark them 'absent' but do not interpret "
        "absence as a failure unless other signals indicate ledger attachment."
    )
    elevated_clause = (
        "The deck walking surface is more than 30 inches above grade — a "
        "42-inch guardrail with post-to-rim-joist connection detail is "
        "critical (CRC R312.1 California amendment)."
        if elevated else
        "The deck height above grade is undetermined or low — a guardrail "
        "may not be required. Mark guardrail_detail accurately based on "
        "what the sheet shows."
    )
    stairs_clause = (
        "The deck has stairs — a stair detail with stringer, rise / run, "
        "and handrail (≥4 risers triggers handrail per CRC R311.7.8) "
        "must be shown."
        if has_stairs else
        "No stairs were detected — stair_detail may be absent without "
        "indicating a problem."
    )

    return f"""\
You are a San José residential permit reviewer analyzing a deck plan sheet for completeness.

Context for this packet:
- {attached_clause}
- {elevated_clause}
- {stairs_clause}

San José Standard Plan Review expects the following elements somewhere across the deck plan sheets:

1. Framing plan — joist size + spacing + span, beam size + span, post locations + sizes (CRC R507.4 / R507.5 / R507.6)
2. Footing detail — diameter / dimension, depth below grade, post-base hardware (CRC R507.3 + R407.3)
3. Ledger attachment detail — bolt or lag schedule (size, spacing, edge distance) + Z-flashing (CRC R507.9, R703.4); applies only when the deck is attached to the dwelling
4. Lateral tension tie detail — two hold-downs at 1500 lb each per CRC R507.9.2; applies only when attached
5. Connection details — post-to-beam (post cap), beam-to-joist (joist hanger), post-to-footing (post base)
6. Guardrail detail — 42" height, baluster spacing rejects 4" sphere, AND the guardrail-post-to-deck-framing connection; required when walking surface >30" above grade
7. Stair detail — stringer attachment, rise / run, headroom, handrail (≥4 risers), stair illumination R303.7
8. Height-above-grade callouts on elevations — at every point of the deck
9. Dimensions — overall plan dimensions, footing locations, beam / joist spacing
10. Scale (bar or written, e.g. 1/4"=1')

For each element, assess: "present" (clearly visible and complete), "partial" (present but incomplete or hard to read), or "absent" (not found on this sheet).

Respond ONLY with valid JSON — no prose before or after:
{{
  "framing_plan":       "present" | "partial" | "absent",
  "footing_detail":     "present" | "partial" | "absent",
  "ledger_detail":      "present" | "partial" | "absent",
  "lateral_tie_detail": "present" | "partial" | "absent",
  "connection_details": "present" | "partial" | "absent",
  "guardrail_detail":   "present" | "partial" | "absent",
  "stair_detail":       "present" | "partial" | "absent",
  "height_callouts":    "present" | "partial" | "absent",
  "dimensions":         "present" | "partial" | "absent",
  "scale":              "present" | "partial" | "absent",
  "overall_completeness": "complete" | "mostly_complete" | "incomplete" | "not_a_deck_plan",
  "missing_elements":   ["<brief label for each absent or partial element>"],
  "notes":              "<one sentence overall assessment>"
}}

If this page is clearly NOT a deck plan sheet (a permit form, a hardware product spec sheet, general notes / specifications, or a non-deck sheet), set overall_completeness to "not_a_deck_plan" and mark all element fields "absent".
"""


_SAFE_DEFAULT: dict[str, Any] = {
    "framing_plan":         "unknown",
    "footing_detail":       "unknown",
    "ledger_detail":        "unknown",
    "lateral_tie_detail":   "unknown",
    "connection_details":   "unknown",
    "guardrail_detail":     "unknown",
    "stair_detail":         "unknown",
    "height_callouts":      "unknown",
    "dimensions":           "unknown",
    "scale":                "unknown",
    "overall_completeness": "unknown",
    "missing_elements":     [],
    "notes":                "Analysis could not be completed.",
}


# ── node entry point ──────────────────────────────────────────────────────────

def run(state: PermitReviewState) -> dict[str, Any]:
    log: list[str] = []
    errors: list[str] = []
    findings: list[Finding] = []

    log.append("[decks_plan] starting")

    attached = bool(state.get("deck_attached_to_dwelling"))
    elevated = bool(state.get("deck_elevated"))
    has_stairs = bool(state.get("deck_has_stairs"))
    review_id = state.get("review_id")

    candidate_pages = [
        p for p in state.get("all_pages", [])
        if (p.get("sheet_type") or "") in _RELEVANT_SHEET_TYPES
        and (p.get("image_b64") or (p.get("text") or "").strip())
    ]

    if not candidate_pages:
        log.append("[decks_plan] no candidate site/structural/foundation/elevation pages")
        findings.append(Finding(
            agent="decks_plan",
            checklist_id=None,
            title="Deck plan sheets not detected",
            description=(
                "No page classified as a site plan, structural / framing "
                "plan, foundation plan, detail sheet, or elevation was "
                "found in the packet. Residential plan review for decks "
                "expects the full sheet set: site, framing, foundation, "
                "elevations, and details."
            ),
            severity="critical",
            status="missing",
            evidence=None,
            confidence=0.85,
        ))
        return {"findings": findings, "agent_log": log, "errors": errors}

    pages_to_analyze = candidate_pages[:_MAX_PAGES_ANALYZED]
    log.append(
        f"[decks_plan] analyzing {len(pages_to_analyze)} candidate pages "
        f"(attached={attached}, elevated={elevated}, has_stairs={has_stairs})"
    )

    # The prompt is authored in San José's code language (CRC R507, "Standard
    # Plan Review"). Translate before it reaches the vision model, or an Austin
    # deck gets reviewed against California sections that do not apply.
    system = for_jurisdiction(
        _build_system_prompt(attached, elevated, has_stairs),
        state.get("jurisdiction"),
    )

    # Elements that legitimately don't apply for this packet — never emit
    # critical findings for these even when the LLM marks them absent.
    suppress_absent = set()
    if not attached:
        suppress_absent.update({"ledger_detail", "lateral_tie_detail"})
    if not elevated:
        # Guards may legitimately be absent on low-profile decks
        suppress_absent.add("guardrail_detail")
    if not has_stairs:
        suppress_absent.add("stair_detail")

    analysis_results: list[dict[str, Any]] = []
    valid_plan_found = False

    for page in pages_to_analyze:
        filename = page.get("filename", "")
        page_number = page.get("page_number", 0)
        image_b64 = page.get("image_b64")
        text = page.get("text", "")

        log.append(
            f"[decks_plan] analyzing {filename} p.{page_number} "
            f"(image={'yes' if image_b64 else 'no'})"
        )

        result = _analyze_page(image_b64, text, filename, page_number, system, review_id)
        analysis_results.append({**result, "filename": filename, "page_number": page_number})

        overall = result.get("overall_completeness", "unknown")
        evidence = f"{filename} p.{page_number}"

        if overall == "not_a_deck_plan":
            log.append(f"[decks_plan] {evidence}: not a deck plan, skipping")
            continue

        valid_plan_found = True
        log.append(
            f"[decks_plan] {evidence}: overall={overall}, "
            f"missing={result.get('missing_elements', [])}"
        )

    # Aggregate element + summary findings across analyzed pages
    if valid_plan_found:
        findings.extend(_aggregate_findings(analysis_results, suppress_absent))

    if not valid_plan_found and pages_to_analyze:
        findings.append(Finding(
            agent="decks_plan",
            checklist_id=None,
            title="Deck plan sheets not identifiable in packet",
            description=(
                "Candidate sheets were analyzed but none were judged to be "
                "the deck plan. Confirm the submittal includes a framing "
                "plan, foundation plan with footing details, elevations "
                "with height callouts, and connection details."
            ),
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.7,
        ))

    log.append(
        f"[decks_plan] complete — {len(pages_to_analyze)} pages analyzed, "
        f"{len(findings)} findings"
    )

    return {
        "site_plan_check": {"pages": analysis_results},
        "findings": findings,
        "agent_log": log,
        "errors": errors,
    }


# ── helpers ───────────────────────────────────────────────────────────────────

def _aggregate_findings(
    analysis_results: list[dict[str, Any]],
    suppress_absent: set[str],
) -> list[Finding]:
    """
    Roll per-page LLM judgments up to one finding per element + one overall
    summary. `present` on any page wins for an element; the worst overall
    status across pages drives the summary.
    """
    valid = [
        r for r in analysis_results
        if r.get("overall_completeness") != "not_a_deck_plan"
    ]
    if not valid:
        return []

    out: list[Finding] = []

    for element, (absent_severity, absent_title) in _ABSENT_FINDINGS.items():
        if element in suppress_absent:
            continue
        best = "unknown"
        for r in valid:
            val = r.get(element, "unknown")
            if _STATUS_RANK.get(val, 0) > _STATUS_RANK.get(best, 0):
                best = val
        if best not in ("absent", "partial"):
            continue
        contributing = [
            f"p.{r.get('page_number', 0)}" for r in valid
            if r.get(element) == best
        ]
        pages_str = ", ".join(contributing) if contributing else ""
        first_file = valid[0].get("filename") or ""
        evidence = f"{first_file} {pages_str}".strip() or None
        label = absent_title.split(": ", 1)[-1].capitalize()
        if best == "absent":
            out.append(Finding(
                agent="decks_plan",
                checklist_id=None,
                title=absent_title,
                description=f"{label} not found on any analyzed deck-plan sheet ({pages_str}).",
                severity=absent_severity,
                status="missing",
                evidence=evidence,
                confidence=0.85,
            ))
        else:
            partial_title = (
                absent_title.replace("not shown", "unclear")
                            .replace("not dimensioned", "partially dimensioned")
                            .replace("missing", "incomplete")
            )
            out.append(Finding(
                agent="decks_plan",
                checklist_id=None,
                title=partial_title,
                description=f"{label} is present but incomplete on analyzed sheets ({pages_str}).",
                severity=_PARTIAL_SEVERITY[element],
                status="ambiguous",
                evidence=evidence,
                confidence=0.85,
            ))

    best_overall = "unknown"
    for r in valid:
        o = r.get("overall_completeness", "unknown")
        if _OVERALL_RANK.get(o, 0) > _OVERALL_RANK.get(best_overall, 0):
            best_overall = o

    if best_overall == "complete":
        out.append(Finding(
            agent="decks_plan", checklist_id=None,
            title="Deck plan: complete",
            description="All required deck-plan elements verified across analyzed sheets.",
            severity="low", status="present", evidence=None, confidence=0.85,
        ))
    elif best_overall == "mostly_complete":
        out.append(Finding(
            agent="decks_plan", checklist_id=None,
            title="Deck plan: minor items to review",
            description="Most deck-plan elements verified; a few items need a closer look.",
            severity="medium", status="ambiguous", evidence=None, confidence=0.85,
        ))
    elif best_overall == "incomplete":
        out.append(Finding(
            agent="decks_plan", checklist_id=None,
            title="Deck plan: incomplete — reviewers may request corrections",
            description="One or more deck-plan elements were not located on the analyzed sheets.",
            severity="high", status="ambiguous", evidence=None, confidence=0.85,
        ))

    return out


def _analyze_page(
    image_b64: Optional[str],
    text: str,
    filename: str,
    page_number: int,
    system_prompt: str,
    review_id: Optional[str],
) -> dict[str, Any]:
    """Vision-or-text analysis of a single page against the deck-plan schema."""
    try:
        content = _build_user_content(image_b64, text, filename, page_number)
        msg = call_claude(
            agent_name="decks_plan",
            review_id=review_id,
            model=MODEL,
            max_tokens=512,
            system=system_prompt,
            messages=[{"role": "user", "content": content}],
        )
        return _parse_analysis(msg.content[0].text)
    except Exception:
        return dict(_SAFE_DEFAULT)


def _build_user_content(
    image_b64: Optional[str],
    text: str,
    filename: str,
    page_number: int,
) -> list[dict[str, Any]]:
    hint = f"File: {filename}, page {page_number}."
    if image_b64:
        return [
            {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": image_b64}},
            {"type": "text", "text": f"{hint} Analyze this page against the deck-plan schema."},
        ]
    excerpt = (text or "").strip()[:1500]
    return [
        {
            "type": "text",
            "text": (
                f"{hint} No image available — text-only analysis.\n\n"
                f"Extracted text:\n{excerpt}\n\n"
                "If this looks like a deck plan sheet (site, framing, "
                "foundation, elevations, or details), analyze it. If it's "
                "clearly a different artifact (permit form, hardware spec "
                "sheet, general notes), mark overall_completeness="
                "\"not_a_deck_plan\"."
            ),
        }
    ]


def _parse_analysis(raw: str) -> dict[str, Any]:
    start = raw.find("{")
    end = raw.rfind("}") + 1
    if start < 0 or end <= start:
        return dict(_SAFE_DEFAULT)
    try:
        parsed = json.loads(raw[start:end])
    except json.JSONDecodeError:
        return dict(_SAFE_DEFAULT)
    out = dict(_SAFE_DEFAULT)
    out.update({k: v for k, v in parsed.items() if k in out})
    return out
