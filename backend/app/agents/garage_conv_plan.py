"""
Garage Conversion Floor Plan Agent — Deep Scan

Analog of `kitchen_bath_plan.py` for garage-conversion packets. Runs on the
deep-scan path for `classified_permit_type` == `garage_conversion`, replacing
the ADU-shaped site_plan agent. Analyzes pages most likely to contain the
conversion floor plans (sheet types: floor_plan, elevation, electrical,
detail_sheet).

Garage conversions have a distinctive correction profile — the reviewer is
checking that a non-habitable space is being brought up to habitable-space
code. The high-correction items on conversion plans are:

  1. Existing vs proposed distinction — what the garage is now vs what it
     becomes, with the garage door removal noted
  2. Garage-door infill — framing / wall detail where the vehicle door is
     removed (header, studs, foundation connection, exterior finish)
  3. Fire separation — where any garage area remains adjacent to the
     converted space or dwelling (CRC R302.5/R302.6 callouts)
  4. Egress — emergency escape openings for any sleeping room (CRC R310)
  5. Room labels + dimensions — proposed use labeled, habitable-room
     minimums verifiable (CRC R304/R305)
  6. Smoke / CO alarm symbols (CRC R314/R315)
  7. Electrical symbols — receptacles (GFCI/AFCI), lighting, switches
  8. Insulation / Title 24 notes — wall, ceiling, slab R-values for the
     newly conditioned envelope
  9. Heating — a heat source for the converted space (CRC R303.10, 68°F)
 10. Scale

Pages judged `not_a_conversion_plan` (forms, spec sheets, handouts) are
silently skipped, mirroring the kitchen/bath agent's behavior.

See docs/agents/garage_conversion_agent.md for the broader pipeline.
"""

from __future__ import annotations

import json
from typing import Any, Optional

from ..core.llm import call_claude
from .code_vocabulary import for_jurisdiction
from .state import Finding, PermitReviewState

MODEL = "claude-sonnet-4-6"

# Page types most likely to show the conversion. Floor plans carry the
# layout; elevations show the door infill from outside; electrical sheets
# carry GFCI/alarm symbols; detail sheets carry infill framing sections.
_RELEVANT_SHEET_TYPES = {"floor_plan", "elevation", "electrical", "detail_sheet"}

_MAX_PAGES_ANALYZED = 8

# Status precedence for aggregation across multiple analyzed pages.
_STATUS_RANK = {"present": 3, "partial": 2, "absent": 1, "unknown": 0}
_OVERALL_RANK = {"complete": 3, "mostly_complete": 2, "incomplete": 1, "unknown": 0}


_ABSENT_FINDINGS: dict[str, tuple[str, str]] = {
    "existing_proposed":  ("critical", "Conversion plan: existing-vs-proposed layouts not shown"),
    "garage_door_infill": ("high",     "Conversion plan: garage-door infill detail not shown"),
    "fire_separation":    ("medium",   "Conversion plan: fire-separation callout not shown"),
    "egress_windows":     ("medium",   "Conversion plan: egress openings not shown"),
    "room_dimensions":    ("high",     "Conversion plan: room labels / dimensions not shown"),
    "smoke_co_alarms":    ("medium",   "Conversion plan: smoke / CO alarm locations not shown"),
    "electrical_symbols": ("medium",   "Conversion plan: electrical symbols (GFCI outlets, lighting) not shown"),
    "insulation_notes":   ("medium",   "Conversion plan: insulation / energy notes not shown"),
    "heating_shown":      ("medium",   "Conversion plan: heat source for converted space not shown"),
    "scale":              ("medium",   "Conversion plan: scale not shown"),
}

_PARTIAL_SEVERITY: dict[str, str] = {
    "existing_proposed":  "high",
    "garage_door_infill": "medium",
    "fire_separation":    "low",
    "egress_windows":     "low",
    "room_dimensions":    "medium",
    "smoke_co_alarms":    "low",
    "electrical_symbols": "low",
    "insulation_notes":   "low",
    "heating_shown":      "low",
    "scale":              "low",
}


_SYSTEM = """\
You are a San José residential permit reviewer analyzing a garage-conversion plan sheet for completeness.
The applicant is converting garage area to habitable space (an ADU, JADU, or added living space). San José reviewers expect the following elements across the conversion plan set:

1. Existing vs proposed — existing garage layout and proposed converted layout both shown (or a demolition plan), with the garage door noted for removal
2. Garage-door infill — framing/wall detail where the vehicle door is removed: header, stud wall, connection to existing foundation or curb, exterior finish to match
3. Fire separation — 1/2" gypsum board (5/8" Type X at ceilings below habitable rooms) called out on any wall/ceiling between remaining garage area or dwelling and the converted space, with a self-closing 20-min or solid-core door (CRC R302.5/R302.6)
4. Egress — emergency escape and rescue opening (window or door) for any sleeping room, with size callouts (CRC R310)
5. Room labels + dimensions — proposed rooms labeled with use, dimensions shown (habitable rooms min 70 sq ft / 7 ft in any direction, CRC R304/R305)
6. Smoke / CO alarm symbols — smoke alarms in sleeping rooms and hallways, CO alarm (CRC R314/R315)
7. Electrical symbols — receptacles (GFCI/AFCI noted), lighting fixtures, switches
8. Insulation / Title 24 notes — R-values for newly conditioned walls, ceiling, and floor/slab
9. Heating — a heat source capable of 68°F shown or noted for the converted space (CRC R303.10)
10. Scale (bar or written, e.g. 1/4"=1')

Any single sheet usually shows only SOME of these elements — that is normal. Assess only what THIS sheet shows: "present" (clearly visible and complete), "partial" (present but incomplete or hard to read), or "absent" (not found on this sheet).

Respond ONLY with valid JSON — no prose before or after:
{
  "existing_proposed":  "present" | "partial" | "absent",
  "garage_door_infill": "present" | "partial" | "absent",
  "fire_separation":    "present" | "partial" | "absent",
  "egress_windows":     "present" | "partial" | "absent",
  "room_dimensions":    "present" | "partial" | "absent",
  "smoke_co_alarms":    "present" | "partial" | "absent",
  "electrical_symbols": "present" | "partial" | "absent",
  "insulation_notes":   "present" | "partial" | "absent",
  "heating_shown":      "present" | "partial" | "absent",
  "scale":              "present" | "partial" | "absent",
  "overall_completeness": "complete" | "mostly_complete" | "incomplete" | "not_a_conversion_plan",
  "missing_elements":   ["<brief label for each absent or partial element>"],
  "notes":              "<one sentence overall assessment>"
}

If this page is clearly NOT part of a conversion plan set (e.g. a permit form, product spec sheet, or a city handout), set overall_completeness to "not_a_conversion_plan" and mark all element fields "absent"."""


def _system_for(jurisdiction: Optional[str]) -> str:
    """San José prompt by default; Austin gets its own code vocabulary."""
    return for_jurisdiction(_SYSTEM, jurisdiction)


_SAFE_DEFAULT: dict[str, Any] = {
    "existing_proposed":   "unknown",
    "garage_door_infill":  "unknown",
    "fire_separation":     "unknown",
    "egress_windows":      "unknown",
    "room_dimensions":     "unknown",
    "smoke_co_alarms":     "unknown",
    "electrical_symbols":  "unknown",
    "insulation_notes":    "unknown",
    "heating_shown":       "unknown",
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

    log.append("[garage_conv_plan] starting")

    conversion_use = state.get("gc_conversion_use") or "unknown"
    review_id = state.get("review_id")

    candidate_pages = [
        p for p in state.get("all_pages", [])
        if (p.get("sheet_type") or "") in _RELEVANT_SHEET_TYPES
        and (p.get("image_b64") or (p.get("text") or "").strip())
    ]

    if not candidate_pages:
        log.append("[garage_conv_plan] no candidate plan/elevation/electrical pages")
        findings.append(Finding(
            agent="garage_conv_plan",
            checklist_id=None,
            title="Conversion floor plan not detected",
            description=(
                "No page classified as a floor plan, elevation, electrical, or "
                "detail sheet was found in the packet. Dimensioned existing + "
                "proposed floor plans of the converted garage are required for "
                "San José plan check."
            ),
            severity="critical",
            status="missing",
            evidence=None,
            confidence=0.85,
        ))
        return {"findings": findings, "agent_log": log, "errors": errors}

    pages_to_analyze = candidate_pages[:_MAX_PAGES_ANALYZED]
    log.append(
        f"[garage_conv_plan] analyzing {len(pages_to_analyze)} candidate pages "
        f"(conversion_use={conversion_use})"
    )

    analysis_results: list[dict[str, Any]] = []
    valid_plan_found = False

    for page in pages_to_analyze:
        filename = page.get("filename", "")
        page_number = page.get("page_number", 0)
        image_b64 = page.get("image_b64")
        text = page.get("text", "")

        log.append(
            f"[garage_conv_plan] analyzing {filename} p.{page_number} "
            f"(image={'yes' if image_b64 else 'no'})"
        )

        result = _analyze_page(image_b64, text, filename, page_number, review_id,
                               state.get("jurisdiction"))
        analysis_results.append({**result, "filename": filename, "page_number": page_number})

        overall = result.get("overall_completeness", "unknown")
        evidence = f"{filename} p.{page_number}"

        if overall == "not_a_conversion_plan":
            log.append(f"[garage_conv_plan] {evidence}: not a conversion plan, skipping")
            continue

        valid_plan_found = True
        log.append(
            f"[garage_conv_plan] {evidence}: overall={overall}, "
            f"missing={result.get('missing_elements', [])}"
        )

    # Aggregate element + summary findings across analyzed pages
    if valid_plan_found:
        findings.extend(_aggregate_findings(analysis_results))

    if not valid_plan_found and pages_to_analyze:
        findings.append(Finding(
            agent="garage_conv_plan",
            checklist_id=None,
            title="Conversion floor plan not identifiable in packet",
            description=(
                "Candidate sheets were analyzed but none were judged to be "
                "the conversion plan. Confirm the submittal includes "
                "dimensioned existing + proposed floor plans of the converted "
                "garage with the door infill and habitable-space details."
            ),
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.7,
        ))

    log.append(
        f"[garage_conv_plan] complete — {len(pages_to_analyze)} pages analyzed, "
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
        if r.get("overall_completeness") != "not_a_conversion_plan"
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
                agent="garage_conv_plan",
                checklist_id=None,
                title=absent_title,
                description=f"{label} not found on any analyzed plan sheet ({pages_str}).",
                severity=absent_severity,
                status="missing",
                evidence=evidence,
                confidence=0.85,
            ))
        else:
            partial_title = absent_title.replace("not shown", "unclear")
            out.append(Finding(
                agent="garage_conv_plan",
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
            agent="garage_conv_plan", checklist_id=None,
            title="Conversion plan: complete",
            description="All required conversion-plan elements verified across analyzed sheets.",
            severity="low", status="present", evidence=None, confidence=0.85,
        ))
    elif best_overall == "mostly_complete":
        out.append(Finding(
            agent="garage_conv_plan", checklist_id=None,
            title="Conversion plan: minor items to review",
            description="Most conversion-plan elements verified; a few items need a closer look.",
            severity="medium", status="ambiguous", evidence=None, confidence=0.85,
        ))
    elif best_overall == "incomplete":
        out.append(Finding(
            agent="garage_conv_plan", checklist_id=None,
            title="Conversion plan: incomplete — reviewers may request corrections",
            description="One or more conversion-plan elements were not located on the analyzed sheets.",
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
    """Vision-or-text analysis of a single page against the conversion element schema."""
    try:
        content = _build_user_content(image_b64, text, filename, page_number)
        msg = call_claude(
            agent_name="garage_conv_plan",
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
            {"type": "text", "text": f"{hint} Analyze this page against the garage-conversion plan schema."},
        ]
    excerpt = (text or "").strip()[:1500]
    return [
        {
            "type": "text",
            "text": (
                f"{hint} No image available — text-only analysis.\n\n"
                f"Extracted text:\n{excerpt}\n\n"
                "If this looks like part of a garage-conversion plan set, "
                "analyze it against the schema. If it's clearly a different "
                "artifact (form, spec sheet, handout), mark "
                "overall_completeness=\"not_a_conversion_plan\"."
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
