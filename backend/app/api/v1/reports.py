"""
GET /api/v1/reports/{review_id}     — retrieve the completed review report.
GET /api/v1/reports/{review_id}/pdf — download the completed review report as PDF.

Auth: Bearer token required. User must own the review.
Rate limit: 60/minute per IP.
"""

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy.ext.asyncio import AsyncSession

from ...agents.report_generation import with_current_label
from ...agents.risk_scoring import readiness_label
from ...core.deps import get_current_user
from ...core.rate_limit import limiter
from ...db.session import get_db
from ...models.user import User
from ...schemas import ReportResponse, ScanHistoryEntry, ScanHistoryEntryWithReport
from ...services.pdf_report import generate_report_pdf
from ...services.review_store import ReviewStatus, review_store

router = APIRouter(prefix="/reports", tags=["reports"])


@router.get("/{review_id}", response_model=ReportResponse)
@limiter.limit("60/minute")
async def get_report(
    request: Request,
    review_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ReportResponse:
    """
    Fetch the full report for a completed review.

    - 403 if the user doesn't own this review.
    - 202 with status field if the review is still processing.
    - 200 with full report dict when completed.
    """
    review = await review_store.get(review_id, db)
    if review is None:
        raise HTTPException(status_code=404, detail="Review not found.")
    if review.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied.")

    if review.status == ReviewStatus.FAILED:
        return ReportResponse(review_id=review_id, status=review.status.value, report=None)

    if review.status != ReviewStatus.COMPLETED:
        return JSONResponse(
            status_code=202,
            content={"review_id": review_id, "status": review.status.value, "report": None},
        )

    return ReportResponse(
        review_id=review_id,
        status=review.status.value,
        report=with_current_label(review.report),
    )


@router.get("/{review_id}/pdf")
@limiter.limit("20/minute")
async def get_report_pdf(
    request: Request,
    review_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Response:
    """
    Download the full report for a completed review as a PDF file.

    - 403 if the user doesn't own this review.
    - 404 if the review is not found.
    - 409 if the review is not yet completed or has no report.
    - 200 with a PDF attachment when completed.
    """
    review = await review_store.get(review_id, db)
    if review is None:
        raise HTTPException(status_code=404, detail="Review not found.")
    if review.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied.")

    if review.status != ReviewStatus.COMPLETED or review.report is None:
        raise HTTPException(
            status_code=409,
            detail="Report is not yet available. Check back when the review is completed.",
        )

    pdf_bytes = generate_report_pdf(with_current_label(review.report))

    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={
            "Content-Disposition": f'attachment; filename="permitpilot-{review_id[:8]}.pdf"'
        },
    )


@router.get("/{review_id}/history", response_model=list[ScanHistoryEntry])
@limiter.limit("60/minute")
async def get_scan_history(
    request: Request,
    review_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> list[ScanHistoryEntry]:
    """
    Return the list of previous completed scans for a review, oldest first.
    Does not include the current (active) scan.
    """
    review = await review_store.get(review_id, db)
    if review is None:
        raise HTTPException(status_code=404, detail="Review not found.")
    if review.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied.")

    return [
        ScanHistoryEntry(
            scan_number=entry["scan_number"],
            completed_at=entry["completed_at"],
            readiness_score=entry.get("readiness_score"),
            readiness_label=(
                readiness_label(entry["readiness_score"], entry.get("correction_risk"))
                if entry.get("readiness_score") is not None else None
            ),
            correction_risk=entry.get("correction_risk"),
            confidence_score=entry.get("confidence_score"),
            error_count=entry.get("error_count", 0),
        )
        for entry in review.scan_history
    ]


@router.get("/{review_id}/history/{scan_number}", response_model=ScanHistoryEntryWithReport)
@limiter.limit("60/minute")
async def get_historical_report(
    request: Request,
    review_id: str,
    scan_number: int,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ScanHistoryEntryWithReport:
    """
    Return the full report for a specific historical scan.
    """
    review = await review_store.get(review_id, db)
    if review is None:
        raise HTTPException(status_code=404, detail="Review not found.")
    if review.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied.")

    for entry in review.scan_history:
        if entry["scan_number"] == scan_number:
            return ScanHistoryEntryWithReport(
                scan_number=entry["scan_number"],
                completed_at=entry["completed_at"],
                readiness_score=entry.get("readiness_score"),
                readiness_label=(
                    readiness_label(entry["readiness_score"], entry.get("correction_risk"))
                    if entry.get("readiness_score") is not None else None
                ),
                correction_risk=entry.get("correction_risk"),
                confidence_score=entry.get("confidence_score"),
                error_count=entry.get("error_count", 0),
                report=with_current_label(entry.get("report")),
            )

    raise HTTPException(status_code=404, detail=f"No historical scan #{scan_number} found.")
