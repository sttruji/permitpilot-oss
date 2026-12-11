"""
Outcome Learning Loop endpoints.

POST /api/v1/reviews/{review_id}/outcome           — record city submission outcome
GET  /api/v1/reviews/{review_id}/outcome           — retrieve outcome for a review
POST /api/v1/reviews/{review_id}/outcome/correction-letter — upload correction letter PDF
GET  /api/v1/admin/outcomes/export                 — export outcome data for current user
"""

import logging
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile
from fastapi import File as FastAPIFile
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.config import settings
from ...core.deps import get_current_user
from ...core.rate_limit import limiter
from ...core.storage import UploadValidationError, read_upload_capped, save_upload, validate_pdf_bytes
from ...db.session import get_db
from ...models.user import User
from ...schemas import OutcomeExportEntry, OutcomeRequest, OutcomeResponse
from ...services.review_store import review_store

log = logging.getLogger(__name__)

router = APIRouter(prefix="/reviews", tags=["outcomes"])

_MAX_BYTES = settings.max_upload_mb * 1024 * 1024


@router.post("/{review_id}/outcome", response_model=OutcomeResponse)
@limiter.limit("20/minute")
async def submit_outcome(
    request: Request,
    review_id: str,
    body: OutcomeRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> OutcomeResponse:
    """Record the city submission outcome for a completed review."""
    review = await review_store.get(review_id, db)
    if review is None:
        raise HTTPException(status_code=404, detail="Review not found.")
    if review.user_id != str(current_user.id):
        raise HTTPException(status_code=403, detail="Access denied.")

    await review_store.set_outcome(
        review_id=review_id,
        submitted_to_city=body.submitted_to_city,
        city_result=body.city_result,
        correction_cycles=body.correction_cycles,
        submitted_at=body.submitted_at,
        issued_at=body.issued_at,
        notes=body.notes,
        db=db,
    )
    log.info("[outcomes] outcome recorded for review %s by user %s", review_id, current_user.id)

    updated = await review_store.get(review_id, db)
    if updated is None:
        raise HTTPException(status_code=500, detail="Failed to read updated review.")

    return OutcomeResponse(
        review_id=review_id,
        submitted_to_city=updated.outcome_submitted_to_city,
        city_result=updated.outcome_city_result,
        correction_cycles=updated.outcome_correction_cycles,
        submitted_at=updated.outcome_submitted_at,
        issued_at=updated.outcome_issued_at,
        notes=updated.outcome_notes,
        correction_letter_path=updated.correction_letter_path,
        has_outcome=updated.outcome_submitted_to_city is not None,
    )


@router.get("/{review_id}/outcome", response_model=OutcomeResponse)
@limiter.limit("60/minute")
async def get_outcome(
    request: Request,
    review_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> OutcomeResponse:
    """Retrieve the recorded outcome for a review."""
    review = await review_store.get(review_id, db)
    if review is None:
        raise HTTPException(status_code=404, detail="Review not found.")
    if review.user_id != str(current_user.id):
        raise HTTPException(status_code=403, detail="Access denied.")

    return OutcomeResponse(
        review_id=review_id,
        submitted_to_city=review.outcome_submitted_to_city,
        city_result=review.outcome_city_result,
        correction_cycles=review.outcome_correction_cycles,
        submitted_at=review.outcome_submitted_at,
        issued_at=review.outcome_issued_at,
        notes=review.outcome_notes,
        correction_letter_path=review.correction_letter_path,
        has_outcome=review.outcome_submitted_to_city is not None,
    )


@router.post("/{review_id}/outcome/correction-letter")
@limiter.limit("20/minute")
async def upload_correction_letter(
    request: Request,
    review_id: str,
    file: UploadFile = FastAPIFile(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """Upload a correction letter PDF for a review."""
    review = await review_store.get(review_id, db)
    if review is None:
        raise HTTPException(status_code=404, detail="Review not found.")
    if review.user_id != str(current_user.id):
        raise HTTPException(status_code=403, detail="Access denied.")

    try:
        data = await read_upload_capped(file, _MAX_BYTES)
        safe_name = validate_pdf_bytes(
            data, file.filename, _MAX_BYTES, default_name="correction_letter.pdf"
        )
    except UploadValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail)

    saved = save_upload(review_id, safe_name, data)
    await review_store.set_correction_letter(review_id, str(saved), db)
    log.info("[outcomes] correction letter saved for review %s", review_id)

    rescan_available = review.rescan_count == 0

    return {
        "message": "Correction letter saved successfully.",
        "correction_letter_saved": True,
        "rescan_available": rescan_available,
    }


@router.get("/admin/outcomes/export", response_model=List[OutcomeExportEntry], tags=["outcomes"])
@limiter.limit("60/minute")
async def export_outcomes(
    request: Request,
    all: bool = False,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> List[OutcomeExportEntry]:
    """
    Export outcome data.
    When all=False (default), returns only the current user's outcomes that have
    submitted_to_city set.
    """
    records = await review_store.list_by_user(str(current_user.id), db)
    result: List[OutcomeExportEntry] = []
    for review in records:
        if review.outcome_submitted_to_city is None:
            continue
        result.append(
            OutcomeExportEntry(
                review_id=review.review_id,
                user_id=review.user_id,
                permit_type=review.permit_type,
                address=review.address,
                scan_type=review.scan_type,
                readiness_score=review.readiness_score,
                correction_risk=review.correction_risk,
                confidence_score=review.confidence_score,
                rescan_count=review.rescan_count,
                submitted_to_city=review.outcome_submitted_to_city,
                city_result=review.outcome_city_result,
                correction_cycles=review.outcome_correction_cycles,
                submitted_at=review.outcome_submitted_at,
                issued_at=review.outcome_issued_at,
                has_correction_letter=review.correction_letter_path is not None,
                created_at=review.created_at,
            )
        )
    return result
