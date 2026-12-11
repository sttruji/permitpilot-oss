from __future__ import annotations

import json
from typing import Any, Optional

from ...core.llm import call_claude

_PLAN_SHEET_TYPES = {
    "site_plan",
    "floor_plan",
    "elevation",
    "structural",
    "mechanical",
    "electrical",
    "plumbing",
}

_DEFAULT_REVIEWER_LABEL = "San José, CA"


def _consistency_system(reviewer_label: str) -> str:
    """
    Build the cross-sheet consistency prompt for one jurisdiction.

    Every conflict listed below (address, square footage, bedroom count, scale)
    is a conflict in any city, so only the persona varies. Until 2026-08-01
    this was a constant naming San José, which ran unchanged on Austin packets.
    """
    return f"""\
You are an ADU permit plan reviewer for {reviewer_label}, checking for cross-sheet inconsistencies.
You will be given text excerpts from several sheets in a plan set.
Identify any conflicts or inconsistencies between the sheets, such as:
- Different project names, addresses, or APN numbers across sheets
- Square footage listed differently on different sheets (beyond minor rounding)
- ADU type described differently (e.g. "detached" on one sheet, "attached" on another)
- Number of bedrooms or bathrooms inconsistent across sheets
- Drawing scale or units that appear incompatible
- Proposed vs existing conditions that don't align

Respond ONLY with valid JSON — no prose before or after:
{{
  "inconsistencies": [
    {{
      "type": "<short label, e.g. 'sqft_conflict'>",
      "description": "<what conflicts and where>",
      "severity": "high" | "medium" | "low",
      "sheets_involved": ["<sheet type 1>", "<sheet type 2>"]
    }}
  ],
  "overall_consistency": "consistent" | "minor_issues" | "significant_issues",
  "notes": "<one sentence summary>"
}}

If no inconsistencies are found, return an empty inconsistencies list and "consistent" for overall_consistency."""


def check_sheet_index(sheet_index: list[str], all_pages: list[dict]) -> list[dict]:
    """Deterministic cross-check: sheet index titles vs detected plan sheets."""
    issues: list[dict] = []

    plan_pages = [p for p in all_pages if p.get("sheet_type") in _PLAN_SHEET_TYPES]
    n_plan_pages = len(plan_pages)

    floor_plan_count = sum(1 for p in all_pages if p.get("sheet_type") == "floor_plan")

    if sheet_index and n_plan_pages == 0:
        issues.append({
            "issue": "Sheet index present but no plan sheets detected",
            "severity": "high",
            "evidence": f"Sheet index has {len(sheet_index)} entries; zero plan-type pages found",
        })

    if floor_plan_count > 3:
        issues.append({
            "issue": f"Unusually high number of floor plan sheets ({floor_plan_count}) — verify this is intentional",
            "severity": "medium",
            "evidence": f"{floor_plan_count} pages classified as floor_plan",
        })

    if len(sheet_index) > 5 and n_plan_pages < len(sheet_index) // 2:
        issues.append({
            "issue": f"Sheet index lists {len(sheet_index)} sheets but only {n_plan_pages} plan sheets detected in packet",
            "severity": "medium",
            "evidence": f"sheet_index length={len(sheet_index)}, plan pages detected={n_plan_pages}",
        })

    return issues


def llm_cross_sheet_check(
    pages_by_type: dict[str, Any],
    adu_subtype: str | None,
    model: str,
    review_id: Optional[str] = None,
    reviewer_label: str = _DEFAULT_REVIEWER_LABEL,
) -> tuple[list[dict], str, str]:
    """
    Single Claude call checking for cross-sheet text inconsistencies.
    Returns (inconsistencies, overall_consistency, notes).
    """
    try:
        sheet_blocks = []
        for sheet_type, page in pages_by_type.items():
            text = (page.get("text") or "").strip()[:600]
            if text:
                sheet_blocks.append(f"[{sheet_type}]\n{text}")

        if not sheet_blocks:
            return [], "consistent", ""

        subtype_hint = f"\nADU subtype (from earlier classification): {adu_subtype}" if adu_subtype else ""
        user_content = (
            f"Check these plan sheets for cross-sheet inconsistencies.{subtype_hint}\n\n"
            + "\n\n".join(sheet_blocks)
        )

        msg = call_claude(
            agent_name="plan_consistency",
            review_id=review_id,
            model=model,
            max_tokens=768,
            system=_consistency_system(reviewer_label),
            messages=[{"role": "user", "content": user_content}],
        )

        raw = msg.content[0].text.strip()
        start = raw.find("{")
        end = raw.rfind("}") + 1
        parsed = json.loads(raw[start:end])
        return (
            parsed.get("inconsistencies", []),
            parsed.get("overall_consistency", "consistent"),
            parsed.get("notes", ""),
        )
    except Exception:
        return [], "consistent", ""
