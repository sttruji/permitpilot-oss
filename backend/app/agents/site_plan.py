from __future__ import annotations

from typing import Any

from .jurisdictions import resolved_display_name_for
from .state import Finding, PermitReviewState
from .tools.site_plan_tools import analyze_site_plan_page

_ABSENT_FINDINGS: dict[str, tuple[str, str]] = {
    "setback_dimensions": ("critical", "Site plan: setback dimensions missing"),
    "proposed_adu":       ("critical", "Site plan: ADU footprint not shown"),
    "property_lines":     ("high",     "Site plan: property lines missing"),
    "existing_structures":("high",     "Site plan: existing structures not labeled"),
    "scale":              ("high",     "Site plan: scale not shown"),
    "north_arrow":        ("medium",   "Site plan: north arrow missing"),
    "street_shown":       ("low",      "Site plan: street name/driveway not shown"),
}

_PARTIAL_SEVERITY: dict[str, str] = {
    "setback_dimensions": "high",
    "proposed_adu":       "high",
    "property_lines":     "medium",
    "existing_structures":"medium",
    "scale":              "medium",
    "north_arrow":        "medium",
    "street_shown":       "medium",
}


def run(state: PermitReviewState) -> dict[str, Any]:
    log: list[str] = []
    errors: list[str] = []
    findings: list[Finding] = []

    log.append("[site_plan] starting")

    site_plan_pages = [
        p for p in state.get("all_pages", [])
        if p.get("sheet_type") == "site_plan"
    ]

    if not site_plan_pages:
        log.append("[site_plan] no site plan pages found in packet")
        findings.append(Finding(
            agent="site_plan",
            checklist_id=None,
            title="Site plan page not detected",
            description=(
                "No page classified as a site plan was found in the uploaded packet. "
                "Completeness analysis could not be performed. "
                "This is separate from the missing-document check — the file may be present "
                "but was not recognized as a site plan."
            ),
            severity="critical",
            status="missing",
            evidence=None,
            confidence=0.85,
        ))
        return {
            "site_plan_check": {},
            "findings": findings,
            "agent_log": log,
            "errors": errors,
        }

    analysis_results: list[dict[str, Any]] = []

    for page in site_plan_pages[:2]:
        filename = page.get("filename", "")
        page_number = page.get("page_number", 0)
        image_b64 = page.get("image_b64")
        text = page.get("text", "")

        log.append(
            f"[site_plan] analyzing {filename} p.{page_number} "
            f"(image={'yes' if image_b64 else 'no'})"
        )

        result = analyze_site_plan_page(
            image_b64, text, filename, page_number,
            review_id=state.get("review_id"),
            reviewer_label=resolved_display_name_for(state.get("jurisdiction")),
        )
        analysis_results.append(result)

        overall = result.get("overall_completeness", "unknown")
        notes = result.get("notes", "")
        evidence = f"{filename} p.{page_number}"

        log.append(
            f"[site_plan] {filename} p.{page_number}: "
            f"overall={overall}, missing={result.get('missing_elements', [])}"
        )

        # Summary finding
        if overall == "complete":
            summary_severity, summary_status, summary_title = (
                "low", "present", "Site plan: complete"
            )
        elif overall == "mostly_complete":
            summary_severity, summary_status, summary_title = (
                "medium", "ambiguous", "Site plan: minor items to review"
            )
        elif overall == "incomplete":
            summary_severity, summary_status, summary_title = (
                "high", "ambiguous", "Site plan: incomplete — reviewers may request corrections"
            )
        else:
            summary_severity, summary_status, summary_title = (
                "medium", "ambiguous", "Site plan: could not be fully analyzed"
            )

        findings.append(Finding(
            agent="site_plan",
            checklist_id=None,
            title=summary_title,
            description=notes or f"Overall completeness: {overall}.",
            severity=summary_severity,
            status=summary_status,
            evidence=evidence,
            confidence=0.85,
        ))

        # Per-element findings for absent/partial
        for element, (absent_severity, absent_title) in _ABSENT_FINDINGS.items():
            value = result.get(element, "unknown")
            if value == "absent":
                findings.append(Finding(
                    agent="site_plan",
                    checklist_id=None,
                    title=absent_title,
                    description=f"{absent_title.split(': ', 1)[-1].capitalize()} not found on {filename} p.{page_number}.",
                    severity=absent_severity,
                    status="missing",
                    evidence=evidence,
                    confidence=0.85,
                ))
            elif value == "partial":
                findings.append(Finding(
                    agent="site_plan",
                    checklist_id=None,
                    title=absent_title.replace("missing", "incomplete").replace("not shown", "unclear").replace("not labeled", "partially labeled"),
                    description=f"{absent_title.split(': ', 1)[-1].capitalize()} is present but incomplete or hard to read on {filename} p.{page_number}.",
                    severity=_PARTIAL_SEVERITY[element],
                    status="ambiguous",
                    evidence=evidence,
                    confidence=0.85,
                ))

    site_plan_check: dict[str, Any] = (
        analysis_results[0] if len(analysis_results) == 1 else {"pages": analysis_results}
    )

    log.append(
        f"[site_plan] complete — {len(site_plan_pages)} site plan page(s), "
        f"{len(findings)} findings"
    )

    return {
        "site_plan_check": site_plan_check,
        "findings": findings,
        "agent_log": log,
        "errors": errors,
    }
