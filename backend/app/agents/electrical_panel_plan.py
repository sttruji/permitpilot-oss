"""
Electrical Panel Plan / Spec Agent — Deep Scan

Analog of `garage_conv_plan.py` for electrical panel / service upgrade
packets. Runs on the deep-scan path for `classified_permit_type` ==
`electrical_panel_upgrade`, replacing the ADU-shaped site_plan agent.
Analyzes pages most likely to carry the service documentation (sheet
types: electrical, site_plan, elevation, detail_sheet).

Panel packets are small — often just an equipment spec, a one-line
diagram, and (on the plan-review path) a site plan. The high-correction
items reviewers check:

  1. Equipment rating — make/model, busbar ampacity, main breaker, AIC
  2. Breaker schedule — circuit directory with AFCI/GFCI identified
  3. Grounding & bonding — GEC, electrodes, water/gas bonds (Table 250.66)
  4. Single-line diagram — service entrance → meter → main → feeders
  5. Emergency disconnect — outdoor CEC 230.85 disconnect + labeling
  6. Surge protective device — CEC 230.67 Type 1/2 SPD noted
  7. Service location — panel/meter position with working clearance
     (110.26) and meter height (Greenbook 48"–75")
  8. Load calculation — CEC 220.83/220.87 table when load is added
  9. PG&E coordination — Your Projects / meter release notes

Pages judged `not_an_electrical_plan` (permit forms, city handouts) are
silently skipped, mirroring the garage-conversion agent's behavior.

Instant-online packets legitimately carry no plan sheets — when no
candidate pages exist, the severity of the "no plans" finding follows
`ep_plan_review_required` (critical on the plan-review path, medium
otherwise).

See docs/agents/electrical_panel_agent.md for the broader pipeline.
"""

from __future__ import annotations

import json
from typing import Any, Optional

from ..core.llm import call_claude
from .code_vocabulary import for_jurisdiction
from .state import Finding, PermitReviewState

MODEL = "claude-sonnet-4-6"

# Electrical sheets carry the one-line + schedule; site plans show the
# service location; elevations show the meter/panel on the wall; detail
# sheets carry grounding details and equipment cut sheets.
_RELEVANT_SHEET_TYPES = {"electrical", "site_plan", "elevation", "detail_sheet"}

_MAX_PAGES_ANALYZED = 8

# Status precedence for aggregation across multiple analyzed pages.
_STATUS_RANK = {"present": 3, "partial": 2, "absent": 1, "unknown": 0}
_OVERALL_RANK = {"complete": 3, "mostly_complete": 2, "incomplete": 1, "unknown": 0}


_ABSENT_FINDINGS: dict[str, tuple[str, str]] = {
    "equipment_rating":     ("high",   "Panel spec: equipment rating (busbar / main / AIC) not shown"),
    "breaker_schedule":     ("high",   "Panel spec: breaker schedule / circuit directory not shown"),
    "grounding_bonding":    ("high",   "Panel spec: grounding & bonding details not shown"),
    "single_line_diagram":  ("medium", "Panel spec: single-line diagram not shown"),
    "emergency_disconnect": ("medium", "Panel spec: outdoor emergency disconnect (230.85) not shown"),
    "surge_protection":     ("medium", "Panel spec: surge protective device (230.67) not shown"),
    "service_location":     ("medium", "Panel spec: service location / working clearance not shown"),
    "load_calculation":     ("medium", "Panel spec: load calculation not shown"),
    "pge_coordination":     ("medium", "Panel spec: PG&E coordination notes not shown"),
}

_PARTIAL_SEVERITY: dict[str, str] = {
    "equipment_rating":     "medium",
    "breaker_schedule":     "medium",
    "grounding_bonding":    "medium",
    "single_line_diagram":  "low",
    "emergency_disconnect": "low",
    "surge_protection":     "low",
    "service_location":     "low",
    "load_calculation":     "low",
    "pge_coordination":     "low",
}


_SYSTEM = """\
You are a San José residential permit reviewer analyzing an electrical panel / service upgrade document for completeness.
The applicant is replacing or upgrading dwelling service equipment (main panel, meter-main, or service relocation). San José reviewers expect the following elements across the submittal:

1. Equipment rating — make/model of the proposed panel or meter-main, busbar ampacity, main breaker size, AIC (interrupting) rating, voltage (120/240V 1Ø 3W)
2. Breaker schedule — circuit directory listing each circuit, with AFCI / GFCI / dual-function breakers identified
3. Grounding & bonding — grounding electrode system (ground rods, Ufer, water pipe), GEC size per Table 250.66, water + gas bonding, intersystem bonding termination
4. Single-line diagram — service entrance, meter, main disconnect, feeders, conductor sizes on one diagram
5. Emergency disconnect — outdoor, readily accessible disconnect marked "EMERGENCY DISCONNECT" (CEC 230.85)
6. Surge protection — Type 1 or Type 2 SPD in or adjacent to the service equipment (CEC 230.67)
7. Service location — panel/meter position shown (site plan or elevation) with CEC 110.26 working clearance (30"×36", 6'6" headroom) and meter height 48"–75" to center
8. Load calculation — CEC 220.83 or 220.87 table with connected loads, demand factors, and resulting amperes
9. PG&E coordination — utility application ("Your Projects"), meter release, or reconnection sequence noted

Any single sheet usually shows only SOME of these elements — that is normal. Assess only what THIS sheet shows: "present" (clearly visible and complete), "partial" (present but incomplete or hard to read), or "absent" (not found on this sheet).

Respond ONLY with valid JSON — no prose before or after:
{
  "equipment_rating":     "present" | "partial" | "absent",
  "breaker_schedule":     "present" | "partial" | "absent",
  "grounding_bonding":    "present" | "partial" | "absent",
  "single_line_diagram":  "present" | "partial" | "absent",
  "emergency_disconnect": "present" | "partial" | "absent",
  "surge_protection":     "present" | "partial" | "absent",
  "service_location":     "present" | "partial" | "absent",
  "load_calculation":     "present" | "partial" | "absent",
  "pge_coordination":     "present" | "partial" | "absent",
  "overall_completeness": "complete" | "mostly_complete" | "incomplete" | "not_an_electrical_plan",
  "missing_elements":     ["<brief label for each absent or partial element>"],
  "notes":                "<one sentence overall assessment>"
}

If this page is clearly NOT part of an electrical service submittal (e.g. a permit application form, an unrelated plan sheet, or a city handout), set overall_completeness to "not_an_electrical_plan" and mark all element fields "absent"."""


_SAFE_DEFAULT: dict[str, Any] = {
    "equipment_rating":     "unknown",
    "breaker_schedule":     "unknown",
    "grounding_bonding":    "unknown",
    "single_line_diagram":  "unknown",
    "emergency_disconnect": "unknown",
    "surge_protection":     "unknown",
    "service_location":     "unknown",
    "load_calculation":     "unknown",
    "pge_coordination":     "unknown",
    "overall_completeness": "unknown",
    "missing_elements":     [],
    "notes":                "Analysis could not be completed.",
}


# ── node entry point ──────────────────────────────────────────────────────────

def run(state: PermitReviewState) -> dict[str, Any]:
    log: list[str] = []
    errors: list[str] = []
    findings: list[Finding] = []

    log.append("[electrical_panel_plan] starting")

    subtype = state.get("ep_subtype") or "unknown"
    plan_review = bool(state.get("ep_plan_review_required"))
    review_id = state.get("review_id")

    all_pages = state.get("all_pages", [])
    candidate_pages = [
        p for p in all_pages
        if (p.get("sheet_type") or "") in _RELEVANT_SHEET_TYPES
        and (p.get("image_b64") or (p.get("text") or "").strip())
    ]

    # Single-line diagrams are often pure vector drawings with no extractable
    # text, so the page classifier labels them "unknown". Sweep those in as
    # vision candidates — a text-free page with an image is likely a drawing.
    if len(candidate_pages) < _MAX_PAGES_ANALYZED:
        seen = {id(p) for p in candidate_pages}
        for p in all_pages:
            if id(p) in seen:
                continue
            sheet_type = (p.get("sheet_type") or "unknown")
            if (
                sheet_type in ("unknown", "")
                and p.get("image_b64")
                and len((p.get("text") or "").strip()) < 200
            ):
                candidate_pages.append(p)
                log.append(
                    f"[electrical_panel_plan] swept in text-free page "
                    f"{p.get('page_number')} as likely diagram"
                )
            if len(candidate_pages) >= _MAX_PAGES_ANALYZED:
                break

    if not candidate_pages:
        log.append("[electrical_panel_plan] no candidate electrical/site/detail pages")
        if plan_review:
            findings.append(Finding(
                agent="electrical_panel_plan",
                checklist_id=None,
                title="Plan sheets not detected — required for plan review",
                description=(
                    "No page classified as an electrical, site plan, "
                    "elevation, or detail sheet was found. This project "
                    "triggers SJePlans plan review (relocation, exterior "
                    "finish change, >400A, or undergrounding), which "
                    "requires a single-line diagram and site plan."
                ),
                severity="critical",
                status="missing",
                evidence=None,
                confidence=0.85,
            ))
        else:
            findings.append(Finding(
                agent="electrical_panel_plan",
                checklist_id=None,
                title="No plan or spec sheets detected in packet",
                description=(
                    "No electrical, site-plan, elevation, or detail sheet "
                    "was found. The instant online permit path requires no "
                    "plans, but the packet should still carry the equipment "
                    "specification (make, model, ampacity, AIC) and breaker "
                    "schedule for inspection."
                ),
                severity="medium",
                status="ambiguous",
                evidence=None,
                confidence=0.75,
            ))
        return {"findings": findings, "agent_log": log, "errors": errors}

    pages_to_analyze = candidate_pages[:_MAX_PAGES_ANALYZED]
    log.append(
        f"[electrical_panel_plan] analyzing {len(pages_to_analyze)} candidate "
        f"pages (subtype={subtype}, plan_review={plan_review})"
    )

    analysis_results: list[dict[str, Any]] = []
    valid_plan_found = False

    for page in pages_to_analyze:
        filename = page.get("filename", "")
        page_number = page.get("page_number", 0)
        image_b64 = page.get("image_b64")
        text = page.get("text", "")

        log.append(
            f"[electrical_panel_plan] analyzing {filename} p.{page_number} "
            f"(image={'yes' if image_b64 else 'no'})"
        )

        result = _analyze_page(image_b64, text, filename, page_number, review_id,
                               state.get("jurisdiction"))
        analysis_results.append({**result, "filename": filename, "page_number": page_number})

        overall = result.get("overall_completeness", "unknown")
        evidence = f"{filename} p.{page_number}"

        if overall == "not_an_electrical_plan":
            log.append(f"[electrical_panel_plan] {evidence}: not an electrical plan, skipping")
            continue

        valid_plan_found = True
        log.append(
            f"[electrical_panel_plan] {evidence}: overall={overall}, "
            f"missing={result.get('missing_elements', [])}"
        )

    # Aggregate element + summary findings across analyzed pages
    if valid_plan_found:
        findings.extend(_aggregate_findings(analysis_results))

    if not valid_plan_found and pages_to_analyze:
        findings.append(Finding(
            agent="electrical_panel_plan",
            checklist_id=None,
            title="Electrical service documentation not identifiable in packet",
            description=(
                "Candidate sheets were analyzed but none were judged to be "
                "part of the electrical service submittal. Confirm the "
                "packet includes the equipment specification, breaker "
                "schedule, and (on the plan-review path) the single-line "
                "diagram and site plan."
            ),
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.7,
        ))

    log.append(
        f"[electrical_panel_plan] complete — {len(pages_to_analyze)} pages "
        f"analyzed, {len(findings)} findings"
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
        if r.get("overall_completeness") != "not_an_electrical_plan"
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
                agent="electrical_panel_plan",
                checklist_id=None,
                title=absent_title,
                description=f"{label} not found on any analyzed sheet ({pages_str}).",
                severity=absent_severity,
                status="missing",
                evidence=evidence,
                confidence=0.85,
            ))
        else:
            partial_title = absent_title.replace("not shown", "unclear")
            out.append(Finding(
                agent="electrical_panel_plan",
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
            agent="electrical_panel_plan", checklist_id=None,
            title="Electrical service submittal: complete",
            description="All expected service-upgrade elements verified across analyzed sheets.",
            severity="low", status="present", evidence=None, confidence=0.85,
        ))
    elif best_overall == "mostly_complete":
        out.append(Finding(
            agent="electrical_panel_plan", checklist_id=None,
            title="Electrical service submittal: minor items to review",
            description="Most service-upgrade elements verified; a few items need a closer look.",
            severity="medium", status="ambiguous", evidence=None, confidence=0.85,
        ))
    elif best_overall == "incomplete":
        out.append(Finding(
            agent="electrical_panel_plan", checklist_id=None,
            title="Electrical service submittal: incomplete — reviewers may request corrections",
            description="One or more service-upgrade elements were not located on the analyzed sheets.",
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
    """Vision-or-text analysis of a single page against the service-upgrade element schema."""
    try:
        content = _build_user_content(image_b64, text, filename, page_number)
        msg = call_claude(
            agent_name="electrical_panel_plan",
            review_id=review_id,
            model=MODEL,
            max_tokens=512,
            # _SYSTEM cites the California Electrical Code (CEC 230.85, 220.83,
            # 110.26). Austin is on the 2023 NEC — same article numbers, wrong
            # code name — so the prompt is translated rather than duplicated.
            system=for_jurisdiction(_SYSTEM, jurisdiction),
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
            {"type": "text", "text": f"{hint} Analyze this page against the electrical service upgrade schema."},
        ]
    excerpt = (text or "").strip()[:1500]
    return [
        {
            "type": "text",
            "text": (
                f"{hint} No image available — text-only analysis.\n\n"
                f"Extracted text:\n{excerpt}\n\n"
                "If this looks like part of an electrical service submittal, "
                "analyze it against the schema. If it's clearly a different "
                "artifact (permit form, unrelated sheet, handout), mark "
                "overall_completeness=\"not_an_electrical_plan\"."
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
