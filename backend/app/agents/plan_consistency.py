from __future__ import annotations

from typing import Any

from .jurisdictions import resolved_display_name_for
from .state import Finding, PermitReviewState
from .tools.consistency_tools import check_sheet_index, llm_cross_sheet_check

MODEL = "claude-sonnet-4-6"

_TYPE_PRIORITY = ["title_sheet", "cover_page", "floor_plan", "site_plan", "elevation"]


def run(state: PermitReviewState) -> dict[str, Any]:
    log: list[str] = []
    errors: list[str] = []
    findings: list[Finding] = []

    log.append("[plan_consistency] starting")

    all_pages: list[dict] = state.get("all_pages", [])
    sheet_index: list[str] = state.get("sheet_index", [])
    adu_subtype: str | None = state.get("adu_subtype")

    if not all_pages:
        log.append("[plan_consistency] no pages in state — skipping")
        return {
            "consistency_check": {
                "overall_consistency": "consistent",
                "issue_count": 0,
                "notes": "No pages available to check.",
            },
            "findings": findings,
            "agent_log": log,
            "errors": errors,
        }

    # ── Tier 1: deterministic sheet-index checks ──────────────────────────────
    tier1_issues = check_sheet_index(sheet_index, all_pages)
    log.append(f"[plan_consistency] tier 1: {len(tier1_issues)} issue(s) found")

    # ── Tier 2: LLM cross-sheet check ─────────────────────────────────────────
    pages_by_type: dict[str, dict] = {}
    for type_key in _TYPE_PRIORITY:
        match = next((p for p in all_pages if p.get("sheet_type") == type_key), None)
        if match:
            # Map title_sheet/cover_page to "title" for prompt clarity
            label = "title" if type_key in ("title_sheet", "cover_page") else type_key
            if label not in pages_by_type:
                pages_by_type[label] = match

    llm_inconsistencies: list[dict] = []
    overall_consistency = "consistent"
    notes = ""

    if len(pages_by_type) < 2:
        log.append("[plan_consistency] tier 2: fewer than 2 sheet types available — skipping LLM")
    else:
        log.append(f"[plan_consistency] tier 2: checking {list(pages_by_type.keys())}")
        llm_inconsistencies, overall_consistency, notes = llm_cross_sheet_check(
            pages_by_type, adu_subtype, MODEL,
            review_id=state.get("review_id"),
            reviewer_label=resolved_display_name_for(state.get("jurisdiction")),
        )
        log.append(
            f"[plan_consistency] tier 2: overall_consistency={overall_consistency}, "
            f"{len(llm_inconsistencies)} inconsistency(ies)"
        )

    # ── Convert to Findings ───────────────────────────────────────────────────
    for issue in tier1_issues:
        findings.append(Finding(
            agent="plan_consistency",
            checklist_id=None,
            title=issue["issue"],
            description=issue["issue"],
            severity=issue["severity"],
            status="ambiguous",
            evidence=issue.get("evidence"),
            confidence=0.8,
        ))

    for item in llm_inconsistencies:
        severity = item.get("severity", "medium")
        status = "inconsistent" if severity == "high" else "ambiguous"
        label = item.get("type", "conflict").replace("_", " ")
        findings.append(Finding(
            agent="plan_consistency",
            checklist_id=None,
            title=f"Cross-sheet conflict: {label}",
            description=item.get("description", ""),
            severity=severity,
            status=status,
            evidence=", ".join(item.get("sheets_involved", [])),
            confidence=0.8,
        ))

    all_issues = tier1_issues + llm_inconsistencies

    if overall_consistency == "consistent" and not tier1_issues:
        findings.append(Finding(
            agent="plan_consistency",
            checklist_id=None,
            title="Plan set: internally consistent",
            description=notes or "No cross-sheet conflicts detected.",
            severity="low",
            status="present",
            evidence=None,
            confidence=0.8,
        ))

    log.append(
        f"[plan_consistency] complete — overall={overall_consistency}, "
        f"total issues={len(all_issues)}, findings={len(findings)}"
    )

    return {
        "consistency_check": {
            "overall_consistency": overall_consistency,
            "issue_count": len(all_issues),
            "notes": notes,
        },
        "findings": findings,
        "agent_log": log,
        "errors": errors,
    }
