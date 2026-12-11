"""
Vision classification tools for the Ingestion Agent.

Uses Claude claude-sonnet-4-6 vision to identify what type of document/sheet
each page is — form, site plan, floor plan, elevation, structural, etc.
"""

from __future__ import annotations

import json
import os
import re
from typing import Optional

from langchain_core.tools import tool

from ...core.llm import call_claude

# Sheet types the classifier can return
SHEET_TYPES = [
    "site_plan",
    "floor_plan",
    "elevation",
    "structural",
    "mechanical",
    "electrical",
    "plumbing",
    "title_sheet",
    "form",
    "checklist",
    "energy_report",
    "cover_page",
    "notes_sheet",
    "detail_sheet",
    "unknown",
]

_CLASSIFY_SYSTEM = """\
You are a construction document classifier for permit packets. \
Given a page image (or text), identify the sheet/document type.

Respond ONLY with valid JSON — no prose. Schema:
{
  "sheet_type": "<the PRIMARY type, one of the allowed types>",
  "sheet_types": ["<every allowed type present on this page>"],
  "sheet_title": "<title from title block or header, or null>",
  "form_number": "<city form number if visible, e.g. 312, 313, 302, or null>",
  "confidence": <0.0 to 1.0>,
  "notes": "<brief reason, max 1 sentence>"
}

A single sheet often carries SEVERAL drawings — a small residential set
routinely puts the site plan, the floor plans and a foundation detail on one
page. List every type you can see in `sheet_types`, not just the dominant one.
If there is only one, `sheet_types` has one entry.

Allowed sheet_type values: """ + ", ".join(SHEET_TYPES)

_CLASSIFY_TEXT_SYSTEM = """\
You are a construction document classifier. Given extracted text from a permit \
document page, identify the sheet/document type.

Respond ONLY with valid JSON — no prose. Schema:
{
  "sheet_type": "<the PRIMARY type, one of the allowed types>",
  "sheet_types": ["<every allowed type present on this page>"],
  "sheet_title": "<title or header found in text, or null>",
  "form_number": "<city form number if visible, e.g. 312, 313, 302, or null>",
  "confidence": <0.0 to 1.0>,
  "notes": "<brief reason, max 1 sentence>"
}

A single sheet often carries SEVERAL drawings. List every type present in
`sheet_types`, not just the dominant one.

Allowed sheet_type values: """ + ", ".join(SHEET_TYPES)


@tool
def classify_page_with_vision(image_b64: str, page_hint: str = "", review_id: Optional[str] = None) -> dict:
    """
    Classify a document page using Claude vision.
    image_b64: base64-encoded PNG of the page.
    page_hint: optional context (filename, page number).
    Returns a classification dict with sheet_type, sheet_title, form_number, confidence.
    """
    user_content = []
    if page_hint:
        user_content.append({"type": "text", "text": f"File/page context: {page_hint}"})
    user_content.append({
        "type": "image",
        "source": {"type": "base64", "media_type": "image/png", "data": image_b64},
    })
    user_content.append({
        "type": "text",
        "text": "Classify this document page. Respond only with the JSON schema.",
    })

    msg = call_claude(
        agent_name="classify_page_with_vision",
        review_id=review_id,
        model="claude-sonnet-4-6",
        max_tokens=256,
        system=_CLASSIFY_SYSTEM,
        messages=[{"role": "user", "content": user_content}],
    )
    return _parse_classification(msg.content[0].text)


@tool
def classify_page_from_text(text: str, filename: str = "", review_id: Optional[str] = None) -> dict:
    """
    Classify a document page from its extracted text (no image needed).
    Faster and cheaper than vision; used when text extraction is sufficient.
    Returns a classification dict with sheet_type, sheet_title, form_number, confidence.
    """
    if not text or len(text.strip()) < 20:
        return {
            "sheet_type": "unknown",
            "sheet_title": None,
            "form_number": None,
            "confidence": 0.1,
            "notes": "Too little text to classify",
        }

    context = f"Filename: {filename}\n\n" if filename else ""
    msg = call_claude(
        agent_name="page_classifier",
        review_id=review_id,
        model="claude-sonnet-4-6",
        max_tokens=256,
        system=_CLASSIFY_TEXT_SYSTEM,
        messages=[{
            "role": "user",
            "content": f"{context}Page text (truncated to 1200 chars):\n\n{text[:1200]}\n\nClassify this page.",
        }],
    )
    return _parse_classification(msg.content[0].text)


#: Drawing titles a sheet uses to label what is on it.
#:
#: The model is asked to list every type it can see and it does not always
#: manage it: a dense Austin sheet reading "PROPOSED ADU FLOOR PLAN" came back
#: as site_plan + elevation + cover_page, with no floor_plan — so the scan told
#: an applicant their floor plan was missing while its title was printed on the
#: page. Recall from one call on a busy drawing is not something to depend on.
#:
#: A drawing TITLE is not the same as a mention of a document. "FLOOR PLAN" as
#: a label under a drawing says the drawing is there; "SEE FLOOR PLAN" points
#: somewhere else, which is why the reference guard still applies.
_TITLE_EVIDENCE: tuple[tuple[str, str], ...] = (
    (r"floor\s+plan", "floor_plan"),
    (r"(?:site|plot)\s+plan", "site_plan"),
    (r"elevations?\b", "elevation"),
    (r"(?:foundation|framing|structural)\s+(?:plan|details?)", "structural"),
    (r"building\s+section", "structural"),
    (r"(?:electrical\s+plan|panel\s+schedule|single[- ]line)", "electrical"),
    (r"plumbing\s+(?:plan|isometric|riser)", "plumbing"),
    (r"mechanical\s+plan", "mechanical"),
)

#: Words that make a title a POINTER rather than a label on the drawing.
_TITLE_REFERENCE = ("see ", "refer to", "per ", "shown on", "noted on", "sheet ")


def sheet_types_named_in_text(text: str) -> list[str]:
    """Drawing types this page's own titles say it carries."""
    lowered = (text or "").lower()
    found: list[str] = []
    for pattern, sheet_type in _TITLE_EVIDENCE:
        for m in re.finditer(pattern, lowered):
            before = lowered[max(0, m.start() - 24):m.start()]
            if any(marker in before for marker in _TITLE_REFERENCE):
                continue
            if sheet_type not in found:
                found.append(sheet_type)
            break
    return found


def classify_page(
    text: str,
    image_b64: str | None,
    filename: str = "",
    page_number: int = 0,
    vision_threshold: int = 80,
    review_id: Optional[str] = None,
) -> dict:
    """
    Choose the best classification strategy for a single page:
    - Use text-only classification if extracted text is rich enough.
    - Fall back to vision if text is sparse (scanned/image-based page).

    vision_threshold: min char count of clean text to prefer text-only classification.
    """
    hint = f"{filename} p.{page_number}" if page_number else filename
    clean = text.strip() if text else ""

    if len(clean) >= vision_threshold:
        result = classify_page_from_text.invoke(
            {"text": clean, "filename": hint, "review_id": review_id}
        )
    elif image_b64:
        result = classify_page_with_vision.invoke(
            {"image_b64": image_b64, "page_hint": hint, "review_id": review_id}
        )
    else:
        # No image and no text — use what little text we have
        result = classify_page_from_text.invoke(
            {"text": clean, "filename": hint, "review_id": review_id}
        )

    # The page's own titles corroborate the model, never contradict it: this
    # only ever ADDS a type the drawing says it carries.
    named = sheet_types_named_in_text(clean)
    if named:
        types = list(result.get("sheet_types") or [])
        for sheet_type in named:
            if sheet_type not in types:
                types.append(sheet_type)
        result["sheet_types"] = types
        if result.get("sheet_type") in (None, "", "unknown") and types:
            result["sheet_type"] = types[0]
    return result


# ── helpers ───────────────────────────────────────────────────────────────────

def _parse_classification(raw: str) -> dict:
    start = raw.find("{")
    end = raw.rfind("}") + 1
    try:
        result = json.loads(raw[start:end])
        if result.get("sheet_type") not in SHEET_TYPES:
            result["sheet_type"] = "unknown"

        # A page can hold more than one drawing.
        #
        # `sheet_type` was a single string, so one page was one document type.
        # A small residential set routinely puts the site plan, the floor plans
        # and a foundation detail on ONE sheet — and the classifier, forced to
        # choose, called it a floor plan. Tier 2 then looked for a page typed
        # `site_plan`, found none, and the packet was told its site plan was
        # missing while the site plan was visibly on the sheet.
        #
        # `sheet_type` is kept as the primary so every existing reader is
        # unaffected; `sheet_types` is the honest superset.
        types = result.get("sheet_types")
        if not isinstance(types, list):
            types = []
        types = [t for t in types if t in SHEET_TYPES]
        if result["sheet_type"] != "unknown" and result["sheet_type"] not in types:
            types.insert(0, result["sheet_type"])
        result["sheet_types"] = types or (
            [result["sheet_type"]] if result["sheet_type"] != "unknown" else []
        )

        result.setdefault("sheet_title", None)
        result.setdefault("form_number", None)
        result.setdefault("confidence", 0.5)
        result.setdefault("notes", "")
        return result
    except (json.JSONDecodeError, ValueError):
        # Try to extract sheet_type from raw text as last resort
        for st in SHEET_TYPES:
            if st in raw.lower():
                return {"sheet_type": st, "sheet_types": [st], "sheet_title": None,
                        "form_number": None, "confidence": 0.3, "notes": "parsed from raw text"}
        return {"sheet_type": "unknown", "sheet_types": [], "sheet_title": None,
                "form_number": None, "confidence": 0.1, "notes": "parse failed"}
