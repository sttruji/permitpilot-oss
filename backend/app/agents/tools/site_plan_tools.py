from __future__ import annotations

import json
from typing import Any, Optional

from ...core.llm import call_claude

_DEFAULT_REVIEWER_LABEL = "San José, CA"


def _site_plan_system(reviewer_label: str) -> str:
    """
    Build the site-plan vision prompt for one jurisdiction.

    Only the reviewer persona varies. The seven elements below are what any
    plan checker looks for on a site plan, so the substance is shared; what was
    wrong until 2026-08-01 was telling the model it reviewed for San José while
    handing it an Austin packet.
    """
    return f"""\
You are an ADU permit reviewer for {reviewer_label}, analyzing a site plan sheet for completeness.
{reviewer_label} reviewers require the following elements on every site plan:

1. North arrow
2. Scale (bar or written, e.g. 1"=10')
3. Property lines with dimensions
4. Existing structures labeled (main house, garage, other buildings)
5. Proposed ADU footprint clearly labeled and dimensioned
6. All setback dimensions labeled (front, rear, and both sides)
7. Street name and driveway shown

For each element, assess: "present" (clearly visible and complete), "partial" (present but incomplete or hard to read), or "absent" (not found).

Respond ONLY with valid JSON — no prose before or after:
{{
  "north_arrow": "present" | "partial" | "absent",
  "scale": "present" | "partial" | "absent",
  "property_lines": "present" | "partial" | "absent",
  "existing_structures": "present" | "partial" | "absent",
  "proposed_adu": "present" | "partial" | "absent",
  "setback_dimensions": "present" | "partial" | "absent",
  "street_shown": "present" | "partial" | "absent",
  "overall_completeness": "complete" | "mostly_complete" | "incomplete",
  "missing_elements": ["<brief label for each absent or partial element>"],
  "notes": "<one sentence overall assessment>"
}}"""

_SAFE_DEFAULT: dict[str, Any] = {
    "north_arrow": "unknown",
    "scale": "unknown",
    "property_lines": "unknown",
    "existing_structures": "unknown",
    "proposed_adu": "unknown",
    "setback_dimensions": "unknown",
    "street_shown": "unknown",
    "overall_completeness": "unknown",
    "missing_elements": [],
    "notes": "Analysis could not be completed.",
}


def analyze_site_plan_page(
    image_b64: str | None,
    text: str,
    filename: str,
    page_number: int,
    review_id: Optional[str] = None,
    reviewer_label: str = _DEFAULT_REVIEWER_LABEL,
) -> dict[str, Any]:
    """Analyze a site plan page for completeness using Claude vision or text fallback."""
    try:
        content = _build_user_content(image_b64, text, filename, page_number)
        msg = call_claude(
            agent_name="site_plan",
            review_id=review_id,
            model="claude-sonnet-4-6",
            max_tokens=512,
            system=_site_plan_system(reviewer_label),
            messages=[{"role": "user", "content": content}],
        )
        return _parse_analysis(msg.content[0].text)
    except Exception:
        return dict(_SAFE_DEFAULT)


def _build_user_content(
    image_b64: str | None,
    text: str,
    filename: str,
    page_number: int,
) -> list[dict[str, Any]]:
    hint = f"File: {filename}, page {page_number}."
    if image_b64:
        return [
            {
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": "image/png",
                    "data": image_b64,
                },
            },
            {
                "type": "text",
                "text": f"{hint} Analyze this site plan image for completeness. Respond only with the JSON schema.",
            },
        ]
    excerpt = (text or "").strip()[:1500]
    return [
        {
            "type": "text",
            "text": (
                f"{hint} No image available — text-only analysis.\n\n"
                f"Extracted text:\n{excerpt}\n\n"
                "Analyze for site plan completeness based on the text above. "
                "Respond only with the JSON schema."
            ),
        }
    ]


def _parse_analysis(raw: str) -> dict[str, Any]:
    start = raw.find("{")
    end = raw.rfind("}") + 1
    try:
        result = json.loads(raw[start:end])
        for key in _SAFE_DEFAULT:
            result.setdefault(key, _SAFE_DEFAULT[key])
        return result
    except (json.JSONDecodeError, ValueError):
        return dict(_SAFE_DEFAULT)
