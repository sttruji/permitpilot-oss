"""
Kitchen / Bath Floor Plan Agent — Phase 7 (Deep Scan)

Analog of `solar_site_plan.py` for kitchen / bathroom remodel packets. Runs
on the deep-scan path for `classified_permit_type` in (`kitchen_remodel`,
`bathroom_remodel`), replacing the ADU-shaped site_plan agent. Analyzes
pages most likely to contain the remodel floor plans (sheet types:
floor_plan, detail_sheet, electrical).

Remodel reviewers check different elements than ADU reviewers — there is
no lot, no setbacks, no elevations. The high-correction items on remodel
floor plans are:

  1. Existing vs proposed distinction — both layouts shown (or demo plan
     with wall legend) so the reviewer can see what actually changes
  2. Wall legend — existing / new / demolished linetypes identified
  3. Fixture + appliance layout — drawn and labeled in the proposed plan
  4. Dimensions — room dimensions and code clearances (WC 15 in
     centerline / 24 in front, shower 30 in circle)
  5. Electrical symbols — receptacles (GFCI), lighting, switches shown
  6. Ventilation — exhaust fan / range hood located with CFM
  7. Window / door tags — labeled, with tempered-glazing callouts near
     tubs / showers (CRC R308.4)
  8. Scale

Pages judged `not_a_remodel_plan` (specs, forms, cut sheets) are silently
skipped, mirroring the solar agent's `not_a_roof_plan` behavior.

See docs/agents/kitchen_bath_agent.md for the broader remodel pipeline.
"""

from __future__ import annotations

import json
from typing import Any, Optional

from ..core.llm import call_claude
from .code_vocabulary import for_jurisdiction
from .state import Finding, PermitReviewState

MODEL = "claude-sonnet-4-6"

# Page types most likely to contain the remodel floor plans. Small remodel
# packets often put existing/proposed on one sheet the ingestion classifier
# tags floor_plan; electrical layouts land in `electrical`; some vendors
# use detail sheets.
_RELEVANT_SHEET_TYPES = {"floor_plan", "detail_sheet", "electrical"}

_MAX_PAGES_ANALYZED = 8

# Status precedence for aggregation across multiple analyzed pages.
_STATUS_RANK = {"present": 3, "partial": 2, "absent": 1, "unknown": 0}
_OVERALL_RANK = {"complete": 3, "mostly_complete": 2, "incomplete": 1, "unknown": 0}


_ABSENT_FINDINGS: dict[str, tuple[str, str]] = {
    "existing_proposed":   ("critical", "Floor plan: existing-vs-proposed layouts not shown"),
    "wall_legend":         ("high",     "Floor plan: wall legend (existing/new/demo) not shown"),
    "fixture_layout":      ("critical", "Floor plan: fixture / appliance layout not shown"),
    "dimensions":          ("high",     "Floor plan: dimensions not shown"),
    "electrical_symbols":  ("medium",   "Floor plan: electrical symbols (GFCI outlets, lighting) not shown"),
    "ventilation_shown":   ("medium",   "Floor plan: exhaust fan / range hood not shown"),
    "fixture_clearances":  ("medium",   "Floor plan: fixture clearances not dimensioned"),
    "window_door_tags":    ("low",      "Floor plan: window / door tags missing"),
    "scale":               ("medium",   "Floor plan: scale not shown"),
}

_PARTIAL_SEVERITY: dict[str, str] = {
    "existing_proposed":  "high",
    "wall_legend":        "medium",
    "fixture_layout":     "high",
    "dimensions":         "medium",
    "electrical_symbols": "low",
    "ventilation_shown":  "low",
    "fixture_clearances": "low",
    "window_door_tags":   "low",
    "scale":              "low",
}


# ── system prompts (kitchen vs bathroom emphasis) ─────────────────────────────

_KITCHEN_SYSTEM = """\
You are a San José residential permit reviewer analyzing a kitchen remodel floor plan sheet for completeness.
San José reviewers expect the following elements on a major kitchen remodel plan:

1. Existing vs proposed — both layouts shown (or a demolition plan), so what changes is unambiguous
2. Wall legend — existing / new / demolished wall linetypes identified
3. Fixture + appliance layout — sink, range/cooktop, hood, dishwasher, refrigerator drawn and labeled in the proposed plan
4. Dimensions — room dimensions and counter run lengths
5. Electrical symbols — counter receptacles marked GFCI, lighting fixtures, switches, dedicated appliance circuits noted
6. Ventilation — range hood located with CFM rating and duct route to exterior
7. Fixture clearances — working clearances / aisle widths where relevant
8. Window / door tags — labeled openings; tempered glazing callouts where required
9. Scale (bar or written, e.g. 1/4"=1')

For each element, assess: "present" (clearly visible and complete), "partial" (present but incomplete or hard to read), or "absent" (not found on this sheet).

Respond ONLY with valid JSON — no prose before or after:
{
  "existing_proposed":  "present" | "partial" | "absent",
  "wall_legend":        "present" | "partial" | "absent",
  "fixture_layout":     "present" | "partial" | "absent",
  "dimensions":         "present" | "partial" | "absent",
  "electrical_symbols": "present" | "partial" | "absent",
  "ventilation_shown":  "present" | "partial" | "absent",
  "fixture_clearances": "present" | "partial" | "absent",
  "window_door_tags":   "present" | "partial" | "absent",
  "scale":              "present" | "partial" | "absent",
  "overall_completeness": "complete" | "mostly_complete" | "incomplete" | "not_a_remodel_plan",
  "missing_elements":   ["<brief label for each absent or partial element>"],
  "notes":              "<one sentence overall assessment>"
}

If this page is clearly NOT a remodel floor plan (e.g. a permit form, product spec sheet, or general notes page), set overall_completeness to "not_a_remodel_plan" and mark all element fields "absent"."""


_BATHROOM_SYSTEM = """\
You are a San José residential permit reviewer analyzing a bathroom remodel floor plan sheet for completeness.
San José reviewers expect the following elements on a major bathroom remodel plan:

1. Existing vs proposed — both layouts shown (or a demolition plan), so what changes is unambiguous
2. Wall legend — existing / new / demolished wall linetypes identified
3. Fixture layout — toilet, lavatory, tub/shower drawn and labeled in the proposed plan
4. Dimensions — room dimensions
5. Electrical symbols — GFCI receptacle, lighting (vacancy sensor / dimmer noted), switches
6. Ventilation — exhaust fan located with CFM rating and duct route to exterior
7. Fixture clearances — water closet 15 in centerline to side walls / 24 in clear in front; shower min 30 in circle — dimensioned or verifiable from the drawing
8. Window / door tags — labeled openings; tempered glazing callout for any glazing within 60 in of tub or shower
9. Scale (bar or written, e.g. 1/4"=1')

For each element, assess: "present" | "partial" | "absent".

Respond ONLY with valid JSON matching the same schema as the kitchen case (same field names: existing_proposed, wall_legend, fixture_layout, dimensions, electrical_symbols, ventilation_shown, fixture_clearances, window_door_tags, scale, overall_completeness, missing_elements, notes). Set overall_completeness to "complete" | "mostly_complete" | "incomplete" | "not_a_remodel_plan"."""


_SAFE_DEFAULT: dict[str, Any] = {
    "existing_proposed":   "unknown",
    "wall_legend":         "unknown",
    "fixture_layout":      "unknown",
    "dimensions":          "unknown",
    "electrical_symbols":  "unknown",
    "ventilation_shown":   "unknown",
    "fixture_clearances":  "unknown",
    "window_door_tags":    "unknown",
    "scale":               "unknown",
    "overall_completeness": "unknown",
    "missing_elements":    [],
    "notes":               "Analysis could not be completed.",
}


# ── node entry point ──────────────────────────────────────────────────────────

def run(state: PermitReviewState) -> dict[str, Any]:
    log: list[str] = []
    errors: list[str] = []
    findings: list[Finding] = []

    log.append("[kitchen_bath_plan] starting")

    kb_subtype = state.get("kb_subtype") or "unknown"
    review_id = state.get("review_id")

    candidate_pages = [
        p for p in state.get("all_pages", [])
        if (p.get("sheet_type") or "") in _RELEVANT_SHEET_TYPES
        and (p.get("image_b64") or (p.get("text") or "").strip())
    ]

    if not candidate_pages:
        log.append("[kitchen_bath_plan] no candidate floor-plan/detail/electrical pages")
        findings.append(Finding(
            agent="kitchen_bath_plan",
            checklist_id=None,
            title="Remodel floor plan not detected",
            description=(
                "No page classified as a floor plan, detail sheet, or electrical "
                "sheet was found in the packet. Dimensioned existing + proposed "
                "floor plans are required for San José major-remodel plan check."
            ),
            severity="critical",
            status="missing",
            evidence=None,
            confidence=0.85,
        ))
        return {"findings": findings, "agent_log": log, "errors": errors}

    pages_to_analyze = candidate_pages[:_MAX_PAGES_ANALYZED]
    log.append(f"[kitchen_bath_plan] analyzing {len(pages_to_analyze)} candidate pages")

    system = for_jurisdiction(
        _BATHROOM_SYSTEM if kb_subtype == "bathroom" else _KITCHEN_SYSTEM,
        state.get("jurisdiction"),
    )

    analysis_results: list[dict[str, Any]] = []
    valid_plan_found = False

    for page in pages_to_analyze:
        filename = page.get("filename", "")
        page_number = page.get("page_number", 0)
        image_b64 = page.get("image_b64")
        text = page.get("text", "")

        log.append(
            f"[kitchen_bath_plan] analyzing {filename} p.{page_number} "
            f"(image={'yes' if image_b64 else 'no'})"
        )

        result = _analyze_page(image_b64, text, filename, page_number, system, review_id)
        analysis_results.append({**result, "filename": filename, "page_number": page_number})

        overall = result.get("overall_completeness", "unknown")
        evidence = f"{filename} p.{page_number}"

        if overall == "not_a_remodel_plan":
            log.append(f"[kitchen_bath_plan] {evidence}: not a remodel plan, skipping")
            continue

        valid_plan_found = True
        log.append(
            f"[kitchen_bath_plan] {evidence}: overall={overall}, "
            f"missing={result.get('missing_elements', [])}"
        )

    # Aggregate element + summary findings across analyzed pages
    if valid_plan_found:
        findings.extend(_aggregate_findings(analysis_results))

    if not valid_plan_found and pages_to_analyze:
        findings.append(Finding(
            agent="kitchen_bath_plan",
            checklist_id=None,
            title="Remodel floor plan not identifiable in packet",
            description=(
                "Candidate sheets were analyzed but none were judged to be "
                "the remodel floor plan. Confirm the submittal includes "
                "dimensioned existing + proposed layouts of the remodeled "
                "rooms with a wall legend."
            ),
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.7,
        ))

    log.append(
        f"[kitchen_bath_plan] complete — {len(pages_to_analyze)} pages analyzed, "
        f"{len(findings)} findings"
    )

    return {
        "site_plan_check": {"pages": analysis_results},
        "findings": findings,
        "agent_log": log,
        "errors": errors,
    }


# ── helpers ───────────────────────────────────────────────────────────────────

def _aggregate_findings(analysis_results: list[dict[str, Any]]) -> list[Finding]:
    """
    Roll per-page LLM judgments up to one finding per element + one overall
    summary. `present` on any page wins for an element.
    """
    valid = [
        r for r in analysis_results
        if r.get("overall_completeness") != "not_a_remodel_plan"
    ]
    if not valid:
        return []

    out: list[Finding] = []

    for element, (absent_severity, absent_title) in _ABSENT_FINDINGS.items():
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
                agent="kitchen_bath_plan",
                checklist_id=None,
                title=absent_title,
                description=f"{label} not found on any analyzed floor-plan sheet ({pages_str}).",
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
                agent="kitchen_bath_plan",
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
            agent="kitchen_bath_plan", checklist_id=None,
            title="Remodel floor plan: complete",
            description="All required floor-plan elements verified across analyzed sheets.",
            severity="low", status="present", evidence=None, confidence=0.85,
        ))
    elif best_overall == "mostly_complete":
        out.append(Finding(
            agent="kitchen_bath_plan", checklist_id=None,
            title="Remodel floor plan: minor items to review",
            description="Most floor-plan elements verified; a few items need a closer look.",
            severity="medium", status="ambiguous", evidence=None, confidence=0.85,
        ))
    elif best_overall == "incomplete":
        out.append(Finding(
            agent="kitchen_bath_plan", checklist_id=None,
            title="Remodel floor plan: incomplete — reviewers may request corrections",
            description="One or more floor-plan elements were not located on the analyzed sheets.",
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
    """Vision-or-text analysis of a single page against the remodel element schema."""
    try:
        content = _build_user_content(image_b64, text, filename, page_number)
        msg = call_claude(
            agent_name="kitchen_bath_plan",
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
            {"type": "text", "text": f"{hint} Analyze this page against the remodel floor-plan schema."},
        ]
    excerpt = (text or "").strip()[:1500]
    return [
        {
            "type": "text",
            "text": (
                f"{hint} No image available — text-only analysis.\n\n"
                f"Extracted text:\n{excerpt}\n\n"
                "If this looks like a remodel floor plan, analyze it against "
                "the schema. If it's clearly a different artifact (form, spec "
                "sheet, notes), mark overall_completeness=\"not_a_remodel_plan\"."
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
