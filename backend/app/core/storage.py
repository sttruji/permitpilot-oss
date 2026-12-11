"""
File storage abstraction.

Phase 1: local filesystem only.
Phase 5 (launch readiness): swap to S3/R2 by setting STORAGE_BACKEND=s3 in env.
"""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from .config import settings

if TYPE_CHECKING:
    from fastapi import UploadFile


PDF_MAGIC = b"%PDF-"
_FILENAME_FORBIDDEN = re.compile(r"[\x00-\x1f\x7f]")
_FILENAME_MAX_LEN = 200
_READ_CHUNK_BYTES = 64 * 1024


class UploadValidationError(Exception):
    """Raised when an uploaded file fails validation. API layer maps to HTTP."""

    def __init__(self, status_code: int, detail: str) -> None:
        self.status_code = status_code
        self.detail = detail
        super().__init__(detail)


def ensure_dirs() -> None:
    """Create upload and review data directories if they don't exist."""
    settings.uploads_dir.mkdir(parents=True, exist_ok=True)
    settings.reviews_dir.mkdir(parents=True, exist_ok=True)


def get_review_upload_dir(review_id: str) -> Path:
    path = settings.uploads_dir / review_id
    path.mkdir(parents=True, exist_ok=True)
    return path


def sanitize_filename(filename: Optional[str], default: str = "upload.pdf") -> str:
    """
    Return a safe filename:
      - strip any directory components (defence against path traversal)
      - drop control characters (\\x00 - \\x1f, \\x7f)
      - drop leading dots/dashes (no hidden / option-style names)
      - truncate to a sane length while preserving the extension
      - fall back to `default` if the result is empty
    """
    if not filename:
        return default
    base = Path(filename).name
    cleaned = _FILENAME_FORBIDDEN.sub("", base).strip().lstrip(".-")
    if not cleaned:
        return default
    if len(cleaned) > _FILENAME_MAX_LEN:
        stem = Path(cleaned).stem
        suffix = Path(cleaned).suffix[:16]
        cleaned = stem[: _FILENAME_MAX_LEN - len(suffix)] + suffix
    return cleaned


async def read_upload_capped(upload: "UploadFile", max_bytes: int) -> bytes:
    """
    Read an UploadFile in 64KB chunks, aborting (and freeing memory) if the
    cumulative size would exceed `max_bytes`. Prevents a single OOMing
    request from a lying Content-Length / chunked transfer attacker.
    """
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await upload.read(_READ_CHUNK_BYTES)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            # Drop everything we have, then raise.
            chunks.clear()
            mb = max_bytes // (1024 * 1024)
            raise UploadValidationError(
                413,
                f"{upload.filename or 'upload'} exceeds the {mb} MB limit.",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def validate_pdf_bytes(
    data: bytes,
    filename: Optional[str],
    max_bytes: int,
    default_name: str = "upload.pdf",
) -> str:
    """
    Validate an uploaded PDF and return its sanitized filename.

    Raises UploadValidationError with the correct HTTP status:
      - 413 if the file exceeds max_bytes
      - 422 if the file is empty
      - 415 if the magic bytes are not %PDF-

    The magic-byte check protects the downstream OCR / Claude vision pipeline
    from being fed renamed binaries, HTML, zip bombs, etc.
    """
    safe_name = sanitize_filename(filename, default_name)

    size = len(data)
    if size == 0:
        raise UploadValidationError(422, f"{safe_name} is empty.")
    if size > max_bytes:
        mb = max_bytes // (1024 * 1024)
        raise UploadValidationError(413, f"{safe_name} exceeds the {mb} MB limit.")

    if not data.startswith(PDF_MAGIC):
        raise UploadValidationError(
            415,
            f"{safe_name} is not a valid PDF. Only PDF files are accepted.",
        )

    return safe_name


def save_upload(review_id: str, filename: str, data: bytes) -> Path:
    """
    Save an uploaded file to local storage.
    Assumes the filename has already been sanitized by `sanitize_filename`
    or `validate_pdf_bytes`. Returns the absolute path to the saved file.
    """
    safe_name = Path(filename).name  # belt-and-suspenders path strip
    dest = get_review_upload_dir(review_id) / safe_name
    dest.write_bytes(data)
    return dest


def delete_review_uploads(review_id: str) -> None:
    upload_dir = settings.uploads_dir / review_id
    if upload_dir.exists():
        shutil.rmtree(upload_dir)
