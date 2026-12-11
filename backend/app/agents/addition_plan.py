"""
Addition Plan Agent — Deep Scan

Analog of `garage_conv_plan.py` for residential-addition packets. Runs on the
deep-scan path for `classified_permit_type` == `addition`, replacing the
ADU-shaped site_plan agent. Analyzes pages most likely to contain the
addition plan set (sheet types: floor_plan, elevation, structural,
detail_sheet).

Additions have a distinctive correction profile — the reviewer is checking
that new construction ties correctly into an existing dwelling. The
high-correction items on addition plans are:

  1. Existing vs proposed distinction — existing walls, walls to be removed,
     and new construction differentiated (reviewers reject proposed-only sets)
  2. Room labels + dimensions — addition rooms labeled with use, dimensions
     shown, and the addition's square footage called out
  3. Foundation detail — footing sizes/depths and the new-to-existing
     foundation connection (CRC R403; dowels/epoxy anchors)
  4. Framing members — headers, beams, rafters/joists with sizes and spans
     (CRC R502/R802); missing beam sizes are a top correction
  5. Lateral bracing — braced wall panels / shear walls with holdowns
     (CRC R602.10, SDC D2)
  6. Elevations + height — affected sides shown with the addition's height
     (>30 ft or third story triggers a Planning SFHP)
  7. Egress — emergency escape opening for any new sleeping room (CRC R310)
  8. Insulation / Title 24 notes — R-values and CF1R-ADD references for the
     new envelope (§150.2)
  9. Smoke / CO alarm symbols — whole-dwelling upgrade trigger (R314/R315)
 10. Scale

Pages judged `not_an_addition_plan` (forms, spec sheets, handouts) are
silently skipped, mirroring the garage-conversion agent's behavior.

See docs/agents/addition_agent.md for the broader pipeline.
"""

from __future__ import annotations

import json
from typing import Any, Optional

from ..core.llm import call_claude
from .code_vocabulary import for_jurisdiction
from .state import Finding, PermitReviewState

MODEL = "claude-sonnet-4-6"

# Page types most likely to show the addition. Floor plans carry the
# existing/proposed layouts; elevations show height + affected sides;
# structural sheets carry foundation/framing/lateral; detail sheets carry
# sections and connection details.
_RELEVANT_SHEET_TYPES = {"floor_plan", "elevation", "structural", "detail_sheet"}

_MAX_PAGES_ANALYZED = 8

# Status precedence for aggregation across multiple analyzed pages.
_STATUS_RANK = {"present": 3, "partial": 2, "absent": 1, "unknown": 0}
_OVERALL_RANK = {"complete": 3, "mostly_complete": 2, "incomplete": 1, "unknown": 0}


_ABSENT_FINDINGS: dict[str, tuple[str, str]] = {
    "existing_proposed":  ("critical", "Addition plan: existing-vs-proposed construction not distinguished"),
    "room_dimensions":    ("high",     "Addition plan: room labels / dimensions / area callout not shown"),
    "foundation_detail":  ("high",     "Addition plan: foundation detail / connection to existing not shown"),
    "framing_members":    ("high",     "Addition plan: framing member sizes and spans not shown"),
    "lateral_bracing":    ("medium",   "Addition plan: braced wall panels / shear walls not shown"),
    "elevations_height":  ("medium",   "Addition plan: exterior elevations with height not shown"),
    "egress_windows":     ("medium",   "Addition plan: egress openings for new rooms not shown"),
    "insulation_energy":  ("medium",   "Addition plan: insulation / energy notes not shown"),
    "smoke_co_alarms":    ("medium",   "Addition plan: smoke / CO alarm locations not shown"),
    "scale":              ("medium",   "Addition plan: scale not shown"),
}

_PARTIAL_SEVERITY: dict[str, str] = {
    "existing_proposed":  "high",
    "room_dimensions":    "medium",
    "foundation_detail":  "medium",
    "framing_members":    "medium",
    "lateral_bracing":    "low",
    "elevations_height":  "low",
    "egress_windows":     "low",
    "insulation_energy":  "low",
    "smoke_co_alarms":    "low",
    "scale":              "low",
}


_SYSTEM = """\
You are a San José residential permit reviewer analyzing a room-addition plan sheet for completeness.
The applicant is adding conditioned floor area to an existing single-family dwelling (room addition, second story, or sunroom conversion). San José reviewers expect the following elements across the addition plan set:

1. Existing vs proposed — existing walls, walls to be removed, and new construction clearly differentiated (line weights, legend, or a demolition plan)
2. Room labels + dimensions — new rooms labeled with use, dimensions shown, and the addition's square footage called out
3. Foundation detail — footing sizes/depths for the addition and the connection to the existing foundation (dowels, epoxy anchors, CRC R403)
4. Framing members — headers, beams, rafters/joists with sizes and spans (CRC R502/R802), including any beam schedule
5. Lateral bracing — braced wall panels or shear walls with holdown hardware called out (CRC R602.10; San José is Seismic Design Category D2)
6. Elevations + height — affected exterior sides shown with the addition's height and roof lines
7. Egress — emergency escape and rescue opening for any new sleeping room, with size callouts (CRC R310)
8. Insulation / Title 24 notes — R-values for new walls/ceiling/floor and window U-factors or a CF1R-ADD reference (§150.2)
9. Smoke / CO alarm symbols — locations shown throughout the dwelling, not just the addition (CRC R314/R315)
10. Scale (bar or written, e.g. 1/4"=1')

Any single sheet usually shows only SOME of these elements — that is normal. Assess only what THIS sheet shows: "present" (clearly visible and complete), "partial" (present but incomplete or hard to read), or "absent" (not found on this sheet).

Respond ONLY with valid JSON — no prose before or after:
{
  "existing_proposed":  "present" | "partial" | "absent",
  "room_dimensions":    "present" | "partial" | "absent",
  "foundation_detail":  "present" | "partial" | "absent",
  "framing_members":    "present" | "partial" | "absent",
  "lateral_bracing":    "present" | "partial" | "absent",
  "elevations_height":  "present" | "partial" | "absent",
  "egress_windows":     "present" | "partial" | "absent",
  "insulation_energy":  "present" | "partial" | "absent",
  "smoke_co_alarms":    "present" | "partial" | "absent",
  "scale":              "present" | "partial" | "absent",
  "overall_completeness": "complete" | "mostly_complete" | "incomplete" | "not_an_addition_plan",
  "missing_elements":   ["<brief label for each absent or partial element>"],
  "notes":              "<one sentence overall assessment>"
}

If this page is clearly NOT part of an addition plan set (e.g. a permit form, product spec sheet, or a city handout), set overall_completeness to "not_an_addition_plan" and mark all element fields "absent"."""


def _system_for(jurisdiction: Optional[str]) -> str:
    """San José prompt by default; Austin gets its own code vocabulary."""
    return for_jurisdiction(_SYSTEM, jurisdiction)


_SAFE_DEFAULT: dict[str, Any] = {
    "existing_proposed":   "unknown",
    "room_dimensions":     "unknown",
    "foundation_detail":   "unknown",
    "framing_members":     "unknown",
    "lateral_bracing":     "unknown",
    "elevations_height":   "unknown",
    "egress_windows":      "unknown",
    "insulation_energy":   "unknown",
    "smoke_co_alarms":     "unknown",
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

    log.append("[addition_plan] starting")

    add_subtype = state.get("add_subtype") or "unknown"
    review_id = state.get("review_id")

    candidate_pages = [
        p for p in state.get("all_pages", [])
        if (p.get("sheet_type") or "") in _RELEVANT_SHEET_TYPES
        and (p.get("image_b64") or (p.get("text") or "").strip())
    ]

    if not candidate_pages:
        log.append("[addition_plan] no candidate plan/elevation/structural pages")
        findings.append(Finding(
            agent="addition_plan",
            checklist_id=None,
            title="Addition plan sheets not detected",
            description=(
                "No page classified as a floor plan, elevation, structural, or "
                "detail sheet was found in the packet. Dimensioned existing + "
                "proposed floor plans, elevations, and foundation/framing plans "
                "for the addition are required for San José plan check."
            ),
            severity="critical",
            status="missing",
            evidence=None,
            confidence=0.85,
        ))
        return {"findings": findings, "agent_log": log, "errors": errors}

    pages_to_analyze = candidate_pages[:_MAX_PAGES_ANALYZED]
    log.append(
        f"[addition_plan] analyzing {len(pages_to_analyze)} candidate pages "
        f"(subtype={add_subtype})"
    )

    analysis_results: list[dict[str, Any]] = []
    valid_plan_found = False

    for page in pages_to_analyze:
        filename = page.get("filename", "")
        page_number = page.get("page_number", 0)
        image_b64 = page.get("image_b64")
        text = page.get("text", "")

        log.append(
            f"[addition_plan] analyzing {filename} p.{page_number} "
            f"(image={'yes' if image_b64 else 'no'})"
        )

        result = _analyze_page(image_b64, text, filename, page_number, review_id,
                               state.get("jurisdiction"))
        analysis_results.append({**result, "filename": filename, "page_number": page_number})

        overall = result.get("overall_completeness", "unknown")
        evidence = f"{filename} p.{page_number}"

        if overall == "not_an_addition_plan":
            log.append(f"[addition_plan] {evidence}: not an addition plan, skipping")
            continue

        valid_plan_found = True
        log.append(
            f"[addition_plan] {evidence}: overall={overall}, "
            f"missing={result.get('missing_elements', [])}"
        )

    # Aggregate element + summary findings across analyzed pages
    if valid_plan_found:
        findings.extend(_aggregate_findings(analysis_results))

    if not valid_plan_found and pages_to_analyze:
        findings.append(Finding(
            agent="addition_plan",
            checklist_id=None,
            title="Addition plan set not identifiable in packet",
            description=(
                "Candidate sheets were analyzed but none were judged to be "
                "the addition plan set. Confirm the submittal includes "
                "dimensioned existing + proposed floor plans, elevations of "
                "affected sides, and foundation/framing plans for the addition."
            ),
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.7,
        ))

    log.append(
        f"[addition_plan] complete — {len(pages_to_analyze)} pages analyzed, "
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
        if r.get("overall_completeness") != "not_an_addition_plan"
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
                agent="addition_plan",
                checklist_id=None,
                title=absent_title,
                description=f"{label} not found on any analyzed plan sheet ({pages_str}).",
                severity=absent_severity,
                status="missing",
                evidence=evidence,
                confidence=0.85,
            ))
        else:
            partial_title = absent_title.replace("not shown", "unclear").replace(
                "not distinguished", "unclear")
            out.append(Finding(
                agent="addition_plan",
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
            agent="addition_plan", checklist_id=None,
            title="Addition plan: complete",
            description="All required addition-plan elements verified across analyzed sheets.",
            severity="low", status="present", evidence=None, confidence=0.85,
        ))
    elif best_overall == "mostly_complete":
        out.append(Finding(
            agent="addition_plan", checklist_id=None,
            title="Addition plan: minor items to review",
            description="Most addition-plan elements verified; a few items need a closer look.",
            severity="medium", status="ambiguous", evidence=None, confidence=0.85,
        ))
    elif best_overall == "incomplete":
        out.append(Finding(
            agent="addition_plan", checklist_id=None,
            title="Addition plan: incomplete — reviewers may request corrections",
            description="One or more addition-plan elements were not located on the analyzed sheets.",
            severity="high", status="ambiguous", evidence=None, confidence=0.85,
        ))

    return out


def _analyze_page(
    image_b64: Optional[str],
    text: str,
    filename: str,
    page_number: int,
    review_id: Optional[str],
    jurisdiction: Optional[str] = None,
) -> dict[str, Any]:
    """Vision-or-text analysis of a single page against the addition element schema."""
    try:
        content = _build_user_content(image_b64, text, filename, page_number)
        msg = call_claude(
            agent_name="addition_plan",
            review_id=review_id,
            model=MODEL,
            max_tokens=512,
            system=_system_for(jurisdiction),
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
            {"type": "text", "text": f"{hint} Analyze this page against the addition plan schema."},
        ]
    excerpt = (text or "").strip()[:1500]
    return [
        {
            "type": "text",
            "text": (
                f"{hint} No image available — text-only analysis.\n\n"
                f"Extracted text:\n{excerpt}\n\n"
                "If this looks like part of a residential-addition plan set, "
                "analyze it against the schema. If it's clearly a different "
                "artifact (form, spec sheet, handout), mark "
                "overall_completeness=\"not_an_addition_plan\"."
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
