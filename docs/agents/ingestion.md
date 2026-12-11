# Ingestion Agent

**File:** `backend/app/agents/ingestion.py`  
**Status:** ✅ Complete  
**Phase:** 1

---

## Purpose

First node in the LangGraph pipeline. Converts raw uploaded PDF files into structured, page-level data that every downstream agent consumes. No validation logic lives here — only extraction and classification.

---

## Position in Graph

```
[START] → ingestion → classification → ...
```

---

## Inputs (from PermitReviewState)

| Field | Type | Description |
|---|---|---|
| `file_paths` | `list[str]` | Local temp paths or storage URLs for uploaded files |
| `review_id` | `str` | Review identifier for logging |

---

## Outputs (written back to PermitReviewState)

| Field | Type | Description |
|---|---|---|
| `documents` | `list[DocumentInfo]` | One entry per uploaded file; contains page list and detected types |
| `all_pages` | `list[PageInfo]` | Flat list of every page across all documents |
| `sheet_index` | `list[str]` | Unique sheet/plan titles detected (from title blocks) |
| `detected_forms` | `list[str]` | City form numbers found (e.g. `["312", "313"]`) |
| `agent_log` | `list[str]` | Appended log lines for tracing |
| `errors` | `list[str]` | Non-fatal errors (missing file, unsupported type, etc.) |

---

## PageInfo Schema

```python
{
  "doc_index": int,         # which uploaded file (0-based)
  "page_number": int,       # 1-based
  "filename": str,
  "text": str,              # extracted or OCR'd text
  "image_b64": str | None,  # base64 PNG thumbnail (when poppler available)
  "sheet_type": str,        # site_plan | floor_plan | elevation | form | ...
  "sheet_title": str | None,
  "form_number": str | None,
  "ocr_used": bool,
  "confidence": float       # 0.0–1.0
}
```

---

## Tools Used

### `tools/pdf_tools.py`

| Tool | Description |
|---|---|
| `get_pdf_page_count` | Returns page count for a PDF |
| `extract_pdf_page_text` | Extracts text from a single page via pypdf |
| `render_pdf_page_as_image` | Renders a page to base64 PNG via pdf2image/poppler |
| `ocr_image` | Runs Tesseract OCR on a base64 PNG |
| `extract_all_pages` | Convenience wrapper — runs extraction + optional render + OCR for all pages |

### `tools/vision_tools.py`

| Tool | Description |
|---|---|
| `classify_page_from_text` | Classifies page type from extracted text (Claude claude-sonnet-4-6, text-only) |
| `classify_page_with_vision` | Classifies page type from image (Claude claude-sonnet-4-6 vision) |
| `classify_page` | Auto-selects between text and vision based on text richness |

---

## Processing Logic

```
for each file_path:
  1. Validate file exists and is a PDF
  2. extract_all_pages()
     ├── pypdf text extraction per page
     ├── pdf2image render (if poppler installed)
     └── Tesseract OCR fallback (if text < 80 chars and image available)
  3. For each page → classify_page()
     ├── If text ≥ 80 chars → classify_page_from_text (Claude text)
     └── If text < 80 chars → classify_page_with_vision (Claude vision)
  4. Build PageInfo, accumulate DocumentInfo
  5. Collect unique sheet titles → sheet_index
  6. Collect form numbers → detected_forms
```

---

## Graceful Degradation

| Missing dependency | Behavior |
|---|---|
| poppler / pdf2image | No image rendering; text-only extraction and classification |
| Tesseract | No OCR; scanned pages classified from sparse text or marked `unknown` |
| Both missing | Text-only path; still functional for digitally-created PDFs |

---

## System Requirements

| Dependency | Type | Required for |
|---|---|---|
| `pypdf` | Python package | Text extraction (always) |
| `pdf2image` | Python package | PDF→PNG rendering |
| `poppler` | System binary | Backing pdf2image (`brew install poppler`) |
| `pytesseract` | Python package | OCR |
| `tesseract` | System binary | Backing pytesseract (`brew install tesseract`) |
| `ANTHROPIC_API_KEY` | Env var | Page classification via Claude |
