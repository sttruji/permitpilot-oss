"""
PDF parsing tools for the Ingestion Agent.

Each function is also exposed as a LangChain tool so the agent can call
them via tool-use if needed, but they are called directly by the ingestion
node for the main pipeline path.
"""

from __future__ import annotations

import base64
import io
import re
from pathlib import Path
from typing import Optional

from langchain_core.tools import tool


# ── PDF text extraction ───────────────────────────────────────────────────────

@tool
def extract_pdf_page_text(file_path: str, page_number: int) -> dict:
    """
    Extract text from a single PDF page (1-based page_number).
    Returns {"text": str, "char_count": int, "is_empty": bool}.
    """
    from pypdf import PdfReader
    reader = PdfReader(file_path)
    if page_number < 1 or page_number > len(reader.pages):
        return {"text": "", "char_count": 0, "is_empty": True,
                "error": f"page {page_number} out of range (1–{len(reader.pages)})"}
    text = reader.pages[page_number - 1].extract_text() or ""
    text = _clean_text(text)
    return {"text": text, "char_count": len(text), "is_empty": len(text.strip()) < 20}


@tool
def get_pdf_page_count(file_path: str) -> dict:
    """Return the number of pages in a PDF file."""
    from pypdf import PdfReader
    try:
        reader = PdfReader(file_path)
        return {"page_count": len(reader.pages), "file_path": file_path}
    except Exception as exc:
        return {"page_count": 0, "error": str(exc)}


# ── Page rendering (PDF → image) ─────────────────────────────────────────────

@tool
def render_pdf_page_as_image(file_path: str, page_number: int, dpi: int = 150) -> dict:
    """
    Render a PDF page to a base64-encoded PNG.
    Returns {"image_b64": str, "width": int, "height": int} or {"error": str}.
    Uses pdf2image (poppler) if available, falls back to pypdf+PIL for text-only pages.
    """
    try:
        from pdf2image import convert_from_path
        images = convert_from_path(
            file_path, dpi=dpi, first_page=page_number, last_page=page_number
        )
        if not images:
            return {"error": "pdf2image returned no images"}
        img = images[0]
        return _image_to_b64_dict(img)
    except ImportError:
        pass
    except Exception as exc:
        return {"error": f"pdf2image error: {exc}"}

    # Fallback: render via pypdf annotation data (text-only; no raster)
    return {"error": "pdf2image not installed; install poppler to enable image rendering"}


# ── OCR ───────────────────────────────────────────────────────────────────────

@tool
def ocr_image(image_b64: str) -> dict:
    """
    Run Tesseract OCR on a base64-encoded PNG image.
    Returns {"text": str, "confidence": float}.
    Requires tesseract to be installed on the system.
    """
    try:
        import pytesseract
        from PIL import Image

        img_bytes = base64.b64decode(image_b64)
        img = Image.open(io.BytesIO(img_bytes))
        data = pytesseract.image_to_data(img, output_type=pytesseract.Output.DICT)
        words = [w for w in data["text"] if w.strip()]
        confs = [int(c) for c in data["conf"] if str(c).strip() != "-1"]
        text = " ".join(words)
        confidence = (sum(confs) / len(confs) / 100) if confs else 0.0
        return {"text": text, "confidence": round(confidence, 3)}
    except ImportError:
        return {"text": "", "confidence": 0.0,
                "error": "pytesseract not installed; install tesseract for OCR support"}
    except Exception as exc:
        return {"text": "", "confidence": 0.0, "error": str(exc)}



@tool
def ocr_pdf_page(file_path: str, page_number: int, dpi: int = 150) -> dict:
    """
    Render a PDF page at full resolution and OCR it. Returns {"text", "confidence"}.

    **Why this exists instead of reusing the vision render.** `render_pdf_page_as_image`
    downscales to 1568px on the long edge, because that is what keeps vision-model
    token cost sane. OCR wants the opposite: a 36" x 24" architectural sheet at
    150 DPI is 5400px wide, and squeezing that to 1568 turns 12px drawing text
    into 3px. Tesseract returned "GENERAL NOTES in ast tesco ss TS csr" — the
    heading survived and nothing else did.

    One render cannot serve both. This path renders for OCR and never downscales,
    and it skips the base64 round trip entirely since the image goes straight to
    tesseract. It only runs on pages whose text layer is missing or unusable,
    which is rare, so the cost is bounded.
    """
    try:
        from pdf2image import convert_from_path
        import pytesseract

        images = convert_from_path(
            file_path, dpi=dpi, first_page=page_number, last_page=page_number
        )
        if not images:
            return {"text": "", "confidence": 0.0, "error": "no image rendered"}
        text = pytesseract.image_to_string(images[0])
        return {"text": text, "confidence": 0.6 if text.strip() else 0.0}
    except ImportError as exc:
        return {"text": "", "confidence": 0.0, "error": f"OCR unavailable: {exc}"}
    except Exception as exc:
        return {"text": "", "confidence": 0.0, "error": str(exc)}


# ── Usable-text detection ─────────────────────────────────────────────────────
#
# Added 2026-08-15 after a real San Francisco plan set decoded to mojibake.
#
# CAD applications routinely export PDFs with a SUBSET FONT and no ToUnicode
# map, so the text layer holds raw glyph indices rather than characters.
# `extract_text()` happily returns thousands of characters of it:
#
#     "\x13\x19\x1a\x15\x0201'\x02564''6" — which is really "1783 noe street"
#
# The old OCR fallback only fired when text was ABSENT (`len < 80`). Eighteen
# thousand characters of garbage is not absent, so it sailed through — and every
# downstream alias scan, address extraction and consistency check then ran
# against gibberish and reported everything as missing. A confidently wrong
# report, produced from a perfectly good plan set.
#
# This was NOT an SF-only problem. `austin_addition_tree_impervious_packet.pdf`,
# a real packet in our own test corpus, has the same encoding — so the defect has
# been quietly degrading an existing regression input as well.
#
# The discriminator is stark enough to be safe. Measured across mojibake pages
# and clean ones from four jurisdictions:
#
#     mojibake : control chars 17-32% of body, letters  1-13%
#     clean    : control chars  0-1.2%,        letters 70-96%
#
# Thresholds sit in the middle of that gap. A legitimately number-heavy sheet —
# a framing schedule, a fixture table — still carries plenty of letters and
# effectively no control characters, so it is not caught.
_MOJIBAKE_CONTROL_RATIO = 0.10
_MOJIBAKE_MIN_ALPHA_RATIO = 0.25
_MIN_USABLE_TEXT_CHARS = 80


def text_is_usable(text: str) -> bool:
    """
    True iff `text` looks like real extracted text rather than glyph indices.

    Deliberately public: `tests/` asserts the thresholds against real fixtures,
    and a silent regression here would be invisible in the report — the
    pipeline would keep producing findings, just wrong ones.
    """
    body = [c for c in text if not c.isspace()]
    if len(body) < _MIN_USABLE_TEXT_CHARS:
        return False
    control = sum(1 for c in body if ord(c) < 32)
    alpha = sum(1 for c in body if c.isalpha() and ord(c) < 128)
    if control / len(body) > _MOJIBAKE_CONTROL_RATIO:
        return False
    return alpha / len(body) >= _MOJIBAKE_MIN_ALPHA_RATIO


# ── Full-document extraction (convenience wrapper) ────────────────────────────

def extract_all_pages(
    file_path: str,
    render_images: bool = True,
    ocr_fallback: bool = True,
    max_pages: int = 60,
) -> list[dict]:
    """
    Extract text and optionally render images for every page in a PDF.
    Returns a list of raw page dicts (not yet PageInfo — caller maps to state).

    render_images: attempt to render each page as a PNG for vision classification
    ocr_fallback: run OCR when the extracted text is missing or unusable — a
        scanned page, or a CAD export whose subset font has no ToUnicode map
    max_pages: hard cap to keep memory reasonable
    """
    from pypdf import PdfReader

    reader = PdfReader(file_path)
    total = min(len(reader.pages), max_pages)
    pages: list[dict] = []

    for i in range(total):
        page_num = i + 1
        raw_text = reader.pages[i].extract_text() or ""
        text = _clean_text(raw_text)
        ocr_used = False

        image_b64: Optional[str] = None

        # Render image for vision analysis (and as OCR source)
        if render_images:
            render_result = render_pdf_page_as_image.invoke(
                {"file_path": file_path, "page_number": page_num}
            )
            if "image_b64" in render_result:
                image_b64 = render_result["image_b64"]

        # OCR fallback for pages whose text layer is missing OR unusable.
        #
        # "Unusable" is the part that used to be missed: a CAD-exported sheet can
        # return 18,000 characters of glyph indices, which is not short and is
        # not text. See `text_is_usable`.
        if ocr_fallback and not text_is_usable(text):
            # Full-resolution render, NOT the downscaled vision thumbnail.
            # See ocr_pdf_page for why reusing `image_b64` loses the text.
            ocr_result = ocr_pdf_page.invoke(
                {"file_path": file_path, "page_number": page_num}
            )
            ocr_text = ocr_result.get("text", "").strip()
            # Only accept OCR output if it is itself usable. On a genuinely
            # blank sheet OCR returns noise, and swapping empty text for noise
            # is a downgrade — the alias scan can then match on garbage.
            if ocr_text and (text_is_usable(ocr_text) or not text.strip()):
                text = ocr_result["text"]
                ocr_used = True

        pages.append({
            "page_number": page_num,
            "text": text,
            "image_b64": image_b64,
            "ocr_used": ocr_used,
        })

    return pages


# ── helpers ───────────────────────────────────────────────────────────────────

def _clean_text(text: str) -> str:
    text = re.sub(r"\s{3,}", "  ", text)
    text = re.sub(r"[^\x20-\x7E\n]", " ", text)
    return text.strip()


def _image_to_b64_dict(img) -> dict:
    from PIL import Image
    buf = io.BytesIO()
    # Downscale if very large to keep token count manageable for vision
    max_dim = 1568
    w, h = img.size
    if max(w, h) > max_dim:
        scale = max_dim / max(w, h)
        img = img.resize((int(w * scale), int(h * scale)), Image.LANCZOS)
    img.save(buf, format="PNG")
    b64 = base64.b64encode(buf.getvalue()).decode()
    return {"image_b64": b64, "width": img.size[0], "height": img.size[1]}
