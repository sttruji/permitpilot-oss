"""
Ingestion Agent — Phase 1

LangGraph node that processes uploaded permit packet files into structured
page-level data consumed by every downstream validation agent.

Responsibilities:
  1. Accept a list of file paths from PermitReviewState.
  2. For each file: extract text per page, render page images, run OCR on
     sparse pages, classify each page (sheet type, title, form number).
  3. Build DocumentInfo + PageInfo objects and write them to state.
  4. Populate sheet_index and detected_forms for use by downstream agents.

This node does NOT call LLMs for validation — that is the job of the
Missing Document, Field Validator, and other downstream agents.
Classification calls (vision/text) are lightweight Claude calls scoped
to a single page at a time.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from .state import DocumentInfo, PageInfo, PermitReviewState
from .tools.pdf_tools import extract_all_pages
from .tools.vision_tools import classify_page

# How many pages to send through vision classification per document.
# Remaining pages use text-only classification to control cost.
MAX_VISION_PAGES_PER_DOC = 20

# Minimum text length to skip vision and use text-only classification.
VISION_FALLBACK_THRESHOLD = 80


def run(state: PermitReviewState) -> dict[str, Any]:
    """
    Ingestion node entry point.
    Receives the full state, returns a partial update dict.
    LangGraph merges this into the running state.
    """
    file_paths: list[str] = state.get("file_paths", [])
    review_id: str = state.get("review_id", "unknown")

    log: list[str] = []
    errors: list[str] = []
    documents: list[DocumentInfo] = []
    all_pages: list[PageInfo] = []
    sheet_index: list[str] = []
    detected_forms: list[str] = []

    log.append(f"[ingestion] starting — {len(file_paths)} file(s) for review {review_id}")

    for doc_idx, file_path in enumerate(file_paths):
        path = Path(file_path)
        if not path.exists():
            errors.append(f"File not found: {file_path}")
            log.append(f"[ingestion] missing file: {file_path}")
            continue

        suffix = path.suffix.lower()
        if suffix != ".pdf":
            errors.append(f"Unsupported file type '{suffix}': {path.name}")
            log.append(f"[ingestion] skipped non-PDF: {path.name}")
            continue

        log.append(f"[ingestion] processing {path.name}")

        try:
            raw_pages = _extract_pages(file_path, path.name, log)
        except Exception as exc:
            errors.append(f"Failed to extract {path.name}: {exc}")
            log.append(f"[ingestion] extraction error {path.name}: {exc}")
            continue

        doc_pages: list[PageInfo] = []
        doc_types: list[str] = []

        for raw in raw_pages:
            classification = classify_page(
                text=raw.get("text", ""),
                image_b64=raw.get("image_b64"),
                filename=path.name,
                page_number=raw["page_number"],
                vision_threshold=VISION_FALLBACK_THRESHOLD,
                review_id=review_id,
            )

            sheet_type = classification.get("sheet_type", "unknown")
            sheet_types = classification.get("sheet_types") or (
                [sheet_type] if sheet_type != "unknown" else []
            )
            sheet_title = classification.get("sheet_title")
            form_number = classification.get("form_number")
            confidence = float(classification.get("confidence", 0.5))

            page_info: PageInfo = {
                "doc_index": doc_idx,
                "page_number": raw["page_number"],
                "filename": path.name,
                "text": raw.get("text", ""),
                "image_b64": raw.get("image_b64"),
                "sheet_type": sheet_type,
                # Every type on the page, not just the dominant one. One sheet
                # commonly carries the site plan AND the floor plans AND a
                # foundation detail; typing it as one of them reported the
                # others missing.
                "sheet_types": sheet_types,
                "sheet_title": sheet_title,
                "form_number": form_number,
                "ocr_used": raw.get("ocr_used", False),
                "confidence": confidence,
            }

            doc_pages.append(page_info)
            all_pages.append(page_info)

            for st in (sheet_types or [sheet_type]):
                if st not in doc_types:
                    doc_types.append(st)

            if sheet_title and sheet_title not in sheet_index:
                sheet_index.append(sheet_title)

            if form_number and form_number not in detected_forms:
                detected_forms.append(form_number)

        doc_info: DocumentInfo = {
            "index": doc_idx,
            "filename": path.name,
            "file_path": file_path,
            "page_count": len(doc_pages),
            "pages": doc_pages,
            "detected_types": doc_types,
        }
        documents.append(doc_info)
        log.append(
            f"[ingestion] {path.name}: {len(doc_pages)} pages, "
            f"types={doc_types}, forms={[p['form_number'] for p in doc_pages if p['form_number']]}"
        )

    log.append(
        f"[ingestion] complete — {len(documents)} docs, {len(all_pages)} pages, "
        f"sheet_index={sheet_index}, forms={detected_forms}"
    )

    return {
        "documents": documents,
        "all_pages": all_pages,
        "sheet_index": sheet_index,
        "detected_forms": detected_forms,
        "agent_log": log,
        "errors": errors,
    }


# ── internal helpers ──────────────────────────────────────────────────────────

def _extract_pages(file_path: str, filename: str, log: list[str]) -> list[dict]:
    """
    Extract pages from a PDF. Renders images where possible for vision
    classification; falls back gracefully when poppler is not available.
    """
    # Probe whether pdf2image/poppler is available
    can_render = _check_render_available()
    if not can_render:
        log.append(
            f"[ingestion] pdf2image/poppler not available — "
            "text extraction only (install poppler for vision analysis)"
        )

    raw_pages = extract_all_pages(
        file_path=file_path,
        render_images=can_render,
        ocr_fallback=True,
        max_pages=60,
    )
    return raw_pages


def _check_render_available() -> bool:
    try:
        from pdf2image import convert_from_path  # noqa: F401
        return True
    except ImportError:
        return False
