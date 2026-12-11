"""
Solar Site/Roof Plan Agent — Phase 7 (Deep Scan)

Analog of `site_plan.py` for solar / storage permit packets. Runs on the
deep-scan path for `classified_permit_type == "solar_storage"`, replacing
the ADU-shaped site_plan agent. Analyzes pages most likely to contain the
roof plan + array layout (sheet types: site_plan, detail_sheet, electrical
on solar packets the ingestion classifier puts the roof / array layout in
detail_sheet most often).

Solar reviewers check different elements than ADU reviewers — there are
no ADU footprints, no setback-to-property-line dimensions for rooftop
arrays. Instead, the high-rejection items on solar roof plans are:

  1. Fire-access pathways per CRC R324 / CFC 605.11 — 3 ft along ridges,
     18 in setback from the ridge (single-family residential)
  2. Array layout — modules drawn with dimensions, mounting attachment
     pattern visible
  3. Equipment locations on the roof plan — inverter, AC/DC disconnects,
     RSD initiator labeled
  4. Conduit run path from array → inverter → service panel
  5. Array boundary defined (for NEC 690.12 rapid shutdown compliance)
  6. Module count consistency with SLD / module datasheet

For ground-mount subtype, the checks shift to property-line setbacks,
foundation locations, and array dimensions. Storage-only packets get
limited useful signal from this agent and are short-circuited.

See docs/agents/solar_agent.md for the broader solar pipeline.
"""

from __future__ import annotations

import json
from typing import Any, Optional

from ..core.llm import call_claude
from .code_vocabulary import for_jurisdiction
from .state import Finding, PermitReviewState

MODEL = "claude-sonnet-4-6"

# Page types most likely to contain the roof plan / array layout in a
# solar packet. Vendor packets vary — Planet Plan Sets style puts the
# roof plan in PV 3.0/3.1 sheets which ingestion typically classifies as
# `detail_sheet`. Other vendors put it on `site_plan`. We accept all
# likely-relevant types and let the LLM judge per page.
_RELEVANT_SHEET_TYPES = {"site_plan", "detail_sheet", "electrical"}

# Cap on pages sent to vision LLM — avoids running on every datasheet
_MAX_PAGES_ANALYZED = 8

# Status precedence for aggregation across multiple analyzed pages.
_STATUS_RANK = {"present": 3, "partial": 2, "absent": 1, "unknown": 0}
_OVERALL_RANK = {"complete": 3, "mostly_complete": 2, "incomplete": 1, "unknown": 0}


_ABSENT_FINDINGS: dict[str, tuple[str, str]] = {
    "fire_access_pathway":      ("high",    "Roof plan: fire-access pathway not shown"),
    "array_layout":             ("critical","Roof plan: PV array layout not shown"),
    "module_attachment":        ("medium",  "Roof plan: module attachment pattern not visible"),
    "rsd_initiator_labeled":    ("high",    "Roof plan: RSD initiator location not labeled"),
    "equipment_locations":      ("medium",  "Roof plan: inverter / disconnect locations not shown"),
    "array_boundary":           ("medium",  "Roof plan: array boundary not defined"),
    "module_dimensions":        ("low",     "Roof plan: module dimensions not shown"),
    "scale":                    ("medium",  "Roof plan: scale not shown"),
    "north_arrow":              ("low",     "Roof plan: north arrow missing"),
}

_PARTIAL_SEVERITY: dict[str, str] = {
    "fire_access_pathway":   "medium",
    "array_layout":          "high",
    "module_attachment":     "low",
    "rsd_initiator_labeled": "medium",
    "equipment_locations":   "low",
    "array_boundary":        "low",
    "module_dimensions":     "low",
    "scale":                 "low",
    "north_arrow":           "low",
}


# ── system prompts (rooftop vs ground-mount) ──────────────────────────────────

_ROOFTOP_SYSTEM = """\
You are a San José solar PV permit reviewer analyzing a roof / array layout sheet for completeness.
San José reviewers expect the following elements on a residential rooftop PV roof plan:

1. Fire-access pathway — 3 ft pathway along ridges, 18 in setback from ridge (CRC R324 / CFC 605.11)
2. PV array layout — modules drawn on the roof outline with row/column structure
3. Module attachment pattern — visible mounting points or rail layout
4. RSD initiator location — rapid shutdown switch labeled (NEC 690.12)
5. Equipment locations — inverter, AC disconnect, DC disconnect, meter shown on the roof or adjacent
6. Array boundary — clear boundary line defining the array for rapid-shutdown purposes
7. Module dimensions — module width × height called out at least once
8. Scale (bar or written, e.g. 1/8"=1')
9. North arrow

For each element, assess: "present" (clearly visible and complete), "partial" (present but incomplete or hard to read), or "absent" (not found on this sheet).

Respond ONLY with valid JSON — no prose before or after:
{
  "fire_access_pathway":   "present" | "partial" | "absent",
  "array_layout":          "present" | "partial" | "absent",
  "module_attachment":     "present" | "partial" | "absent",
  "rsd_initiator_labeled": "present" | "partial" | "absent",
  "equipment_locations":   "present" | "partial" | "absent",
  "array_boundary":        "present" | "partial" | "absent",
  "module_dimensions":     "present" | "partial" | "absent",
  "scale":                 "present" | "partial" | "absent",
  "north_arrow":           "present" | "partial" | "absent",
  "overall_completeness":  "complete" | "mostly_complete" | "incomplete" | "not_a_roof_plan",
  "missing_elements":      ["<brief label for each absent or partial element>"],
  "notes":                 "<one sentence overall assessment>"
}

If this page is clearly NOT a roof plan (e.g. it's a manufacturer datasheet, single-line diagram, or general notes), set overall_completeness to "not_a_roof_plan" and mark all element fields "absent"."""


_GROUND_MOUNT_SYSTEM = """\
You are a San José solar PV permit reviewer analyzing a ground-mount array site plan for completeness.
For ground-mount installations, reviewers expect:

1. Array layout — modules drawn with row/column structure on the parcel
2. Property line setbacks — distance from each property line dimensioned
3. Foundation locations — pier / pile / ballast locations marked
4. Fencing — if system voltage > 50V DC, perimeter fencing required and shown
5. Equipment locations — inverter pad, disconnects, conduit run to service
6. Array dimensions — overall array footprint dimensioned
7. Module attachment / racking system — type identified
8. Scale + north arrow

For each element, assess: "present" | "partial" | "absent".

Respond ONLY with valid JSON matching the same schema as the rooftop case (use these same field names; if an element doesn't apply to ground-mount mark it "present" and note in `notes`). Set overall_completeness to one of the four values."""


_SAFE_DEFAULT: dict[str, Any] = {
    "fire_access_pathway":   "unknown",
    "array_layout":          "unknown",
    "module_attachment":     "unknown",
    "rsd_initiator_labeled": "unknown",
    "equipment_locations":   "unknown",
    "array_boundary":        "unknown",
    "module_dimensions":     "unknown",
    "scale":                 "unknown",
    "north_arrow":           "unknown",
    "overall_completeness":  "unknown",
    "missing_elements":      [],
    "notes":                 "Analysis could not be completed.",
}


# ── node entry point ──────────────────────────────────────────────────────────

def run(state: PermitReviewState) -> dict[str, Any]:
    log: list[str] = []
    errors: list[str] = []
    findings: list[Finding] = []

    log.append("[solar_site_plan] starting")

    solar_subtype = state.get("solar_subtype") or "rooftop_pv"
    review_id = state.get("review_id")

    if solar_subtype == "storage_only":
        log.append("[solar_site_plan] storage-only subtype — skipping (no array layout to analyze)")
        return {"findings": [], "agent_log": log, "errors": errors}

    candidate_pages = [
        p for p in state.get("all_pages", [])
        if (p.get("sheet_type") or "") in _RELEVANT_SHEET_TYPES
        and (p.get("image_b64") or (p.get("text") or "").strip())
    ]

    if not candidate_pages:
        log.append("[solar_site_plan] no candidate roof/site/detail pages")
        findings.append(Finding(
            agent="solar_site_plan",
            checklist_id=None,
            title="Roof plan / array layout not detected",
            description=(
                "No page classified as a site plan, detail sheet, or electrical sheet "
                "was found in the packet. The roof plan with array layout is required "
                "for SJ residential PV plan check."
            ),
            severity="critical",
            status="missing",
            evidence=None,
            confidence=0.85,
        ))
        return {"findings": findings, "agent_log": log, "errors": errors}

    # Cap pages — vendor packets often have multiple detail sheets; analyzing
    # all of them is wasteful. Take the first few; the agent will mark any
    # non-roof-plan pages with overall_completeness="not_a_roof_plan".
    pages_to_analyze = candidate_pages[:_MAX_PAGES_ANALYZED]
    log.append(f"[solar_site_plan] analyzing {len(pages_to_analyze)} candidate pages")

    system = for_jurisdiction(
        _GROUND_MOUNT_SYSTEM if solar_subtype == "ground_mount" else _ROOFTOP_SYSTEM,
        state.get("jurisdiction"),
    )

    analysis_results: list[dict[str, Any]] = []
    valid_roof_plan_found = False

    for page in pages_to_analyze:
        filename = page.get("filename", "")
        page_number = page.get("page_number", 0)
        image_b64 = page.get("image_b64")
        text = page.get("text", "")

        log.append(
            f"[solar_site_plan] analyzing {filename} p.{page_number} "
            f"(image={'yes' if image_b64 else 'no'})"
        )

        result = _analyze_page(image_b64, text, filename, page_number, system, review_id)
        analysis_results.append({**result, "filename": filename, "page_number": page_number})

        overall = result.get("overall_completeness", "unknown")
        evidence = f"{filename} p.{page_number}"

        if overall == "not_a_roof_plan":
            log.append(f"[solar_site_plan] {evidence}: not a roof plan, skipping")
            continue

        valid_roof_plan_found = True
        log.append(
            f"[solar_site_plan] {evidence}: overall={overall}, "
            f"missing={result.get('missing_elements', [])}"
        )

    # Aggregate element + summary findings across analyzed pages
    if valid_roof_plan_found:
        findings.extend(_aggregate_findings(analysis_results))

    if not valid_roof_plan_found and pages_to_analyze:
        # We had candidate pages but none were judged as actual roof plans —
        # surface this so the reviewer knows the array layout is unverifiable.
        findings.append(Finding(
            agent="solar_site_plan",
            checklist_id=None,
            title="Roof plan / array layout not identifiable in packet",
            description=(
                "Candidate detail/site sheets were analyzed but none were "
                "judged to be the PV roof plan / array layout. Confirm the "
                "submittal includes a clearly-labeled roof plan showing the "
                "array, fire-access pathways, and equipment locations."
            ),
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.7,
        ))

    log.append(
        f"[solar_site_plan] complete — {len(pages_to_analyze)} pages analyzed, "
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
        if r.get("overall_completeness") != "not_a_roof_plan"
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
                agent="solar_site_plan",
                checklist_id=None,
                title=absent_title,
                description=f"{label} not found on any analyzed roof-plan sheet ({pages_str}).",
                severity=absent_severity,
                status="missing",
                evidence=evidence,
                confidence=0.85,
            ))
        else:
            partial_title = (
                absent_title.replace("not shown", "unclear")
                            .replace("not labeled", "partially labeled")
                            .replace("missing", "incomplete")
                            .replace("not visible", "partially visible")
                            .replace("not defined", "partially defined")
            )
            out.append(Finding(
                agent="solar_site_plan",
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
            agent="solar_site_plan", checklist_id=None,
            title="Roof plan: complete",
            description="All required roof-plan elements verified across analyzed sheets.",
            severity="low", status="present", evidence=None, confidence=0.85,
        ))
    elif best_overall == "mostly_complete":
        out.append(Finding(
            agent="solar_site_plan", checklist_id=None,
            title="Roof plan: minor items to review",
            description="Most roof-plan elements verified; a few items need a closer look.",
            severity="medium", status="ambiguous", evidence=None, confidence=0.85,
        ))
    elif best_overall == "incomplete":
        out.append(Finding(
            agent="solar_site_plan", checklist_id=None,
            title="Roof plan: incomplete — reviewers may request corrections",
            description="One or more roof-plan elements were not located on the analyzed sheets.",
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
    """Vision-or-text analysis of a single page against the solar element schema."""
    try:
        content = _build_user_content(image_b64, text, filename, page_number)
        msg = call_claude(
            agent_name="solar_site_plan",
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
            {"type": "text", "text": f"{hint} Analyze this page against the solar roof-plan schema."},
        ]
    excerpt = (text or "").strip()[:1500]
    return [
        {
            "type": "text",
            "text": (
                f"{hint} No image available — text-only analysis.\n\n"
                f"Extracted text:\n{excerpt}\n\n"
                "If this looks like a roof plan / array layout, analyze it against "
                "the schema. If it's clearly a different artifact (datasheet, SLD, "
                "notes), mark overall_completeness=\"not_a_roof_plan\"."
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
