"""
POST /api/v1/reviews  — submit a permit packet and start a review.
GET  /api/v1/reviews/{review_id} — poll review status.

Auth: Bearer token required.
Rate limits: 10 review creations/hour per user; 60 status polls/minute per IP.
"""

import logging
from typing import List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, UploadFile
from fastapi import File as FastAPIFile
from fastapi import Form
from sqlalchemy import update as sa_update
from sqlalchemy.ext.asyncio import AsyncSession

from ...agents.report_generation import with_current_label
from ...agents.risk_scoring import readiness_label
from ...agents.jurisdictions import (
    iter_jurisdictions,
    normalize as normalize_jurisdiction,
)
from ...core.config import settings
from ...core.deps import get_current_user
from ...core.rate_limit import limiter
from ...core.storage import UploadValidationError, read_upload_capped, save_upload, validate_pdf_bytes
from ...db.session import get_db
from ...models.user import User
from ...services.pricing import scan_price_id
from ...schemas import ReviewCreateResponse, ReviewStatusResponse, ScoreSummary
from ...services.review_store import ReviewStatus, review_store
from ...services.scan_billing import NoScansRemaining, settle_scan
from ...workers.tasks import run_pipeline

log = logging.getLogger(__name__)
router = APIRouter(prefix="/reviews", tags=["reviews"])

_MAX_BYTES = settings.max_upload_mb * 1024 * 1024


@router.post("", response_model=ReviewCreateResponse, status_code=202)
@limiter.limit("10/hour")
async def create_review(
    request: Request,
    background_tasks: BackgroundTasks,
    files: List[UploadFile] = FastAPIFile(...),
    jurisdiction: str = Form(...),
    permit_type: Optional[str] = Form(None),
    address: Optional[str] = Form(None),
    scan_type: str = Form(default="light"),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ReviewCreateResponse:
    """
    Accept a permit packet (1–10 PDFs) and kick off a review.
    Returns review_id and a Stripe checkout URL (null in dev mode).

    `jurisdiction` is REQUIRED and is never inferred from the packet. San José
    and Austin run different code stacks — and in the case of garage-conversion
    parking, opposite rules — so a wrong jurisdiction yields confident findings
    against the wrong code rather than a graceful degradation.
    """
    if not current_user.is_verified:
        raise HTTPException(status_code=403, detail="Please verify your email before running a scan.")

    if not files:
        raise HTTPException(status_code=422, detail="At least one file is required.")
    if len(files) > settings.max_files_per_review:
        raise HTTPException(
            status_code=422,
            detail=f"Maximum {settings.max_files_per_review} files per review.",
        )
    if scan_type not in ("light", "deep"):
        raise HTTPException(status_code=422, detail="scan_type must be 'light' or 'deep'.")

    jurisdiction_slug = normalize_jurisdiction(jurisdiction)
    if jurisdiction_slug is None:
        supported = ", ".join(j.slug for j in iter_jurisdictions())
        raise HTTPException(
            status_code=422,
            detail=f"Unknown jurisdiction '{jurisdiction}'. Supported: {supported}.",
        )

    review = await review_store.create(
        permit_type=permit_type,
        address=address,
        file_paths=[],
        user_id=current_user.id,
        scan_type=scan_type,
        jurisdiction=jurisdiction_slug,
        db=db,
    )
    review_id = review.review_id

    saved_paths: List[str] = []
    for upload in files:
        try:
            data = await read_upload_capped(upload, _MAX_BYTES)
            safe_name = validate_pdf_bytes(data, upload.filename, _MAX_BYTES)
        except UploadValidationError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail)
        saved = save_upload(review_id, safe_name, data)
        saved_paths.append(str(saved))

    await review_store.set_file_paths(review_id, saved_paths, db)

    # Shared with the permit builder's submit-for-review, which had only the
    # dev-mode and Stripe branches of this and therefore charged subscribers
    # twice. One implementation so the two cannot drift again.
    try:
        settlement = await settle_scan(
            user=current_user,
            review_id=review_id,
            scan_type=scan_type,
            jurisdiction=jurisdiction_slug,
            db=db,
            dev_mode=settings.dev_mode,
            create_checkout=_create_stripe_session,
        )
    except NoScansRemaining:
        raise HTTPException(
            status_code=402,
            detail="No scans remaining this period. Upgrade your plan or wait for renewal.",
        ) from None

    checkout_url = settlement.checkout_url
    message = settlement.message

    if settlement.run_now:
        await review_store.update_status(review_id, ReviewStatus.QUEUED, db)
        await db.commit()
        background_tasks.add_task(run_pipeline, review_id)
        return ReviewCreateResponse(
            review_id=review_id,
            status=ReviewStatus.QUEUED.value,
            checkout_url=None,
            message=message,
        )

    # Only the Stripe branch reaches here — every settlement that runs now has
    # already returned — so the status is unconditionally PENDING_PAYMENT. It
    # used to be keyed on `settings.dev_mode`, which was correct only because
    # dev mode was the sole non-Stripe path; with credits in the mix that test
    # would have reported a queued complimentary scan as awaiting payment.
    return ReviewCreateResponse(
        review_id=review_id,
        status=ReviewStatus.PENDING_PAYMENT.value,
        checkout_url=checkout_url,
        message="Review created. Complete payment to start processing.",
    )


@router.get("", response_model=List[ReviewStatusResponse])
@limiter.limit("60/minute")
async def list_reviews(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> List[ReviewStatusResponse]:
    """Return all reviews belonging to the authenticated user, newest first."""
    records = await review_store.list_by_user(str(current_user.id), db)
    result = []
    for review in records:
        scores = None
        if review.status == ReviewStatus.COMPLETED and review.readiness_score is not None:
            scores = ScoreSummary(
                readiness_score=review.readiness_score,
                readiness_label=readiness_label(review.readiness_score, review.correction_risk),
                correction_risk=review.correction_risk,
                confidence=review.confidence_score,
            )
        result.append(ReviewStatusResponse(
            review_id=review.review_id,
            status=review.status.value,
            permit_type=review.permit_type,
            jurisdiction=review.jurisdiction,
            address=review.address,
            scan_type=review.scan_type,
            rescan_count=review.rescan_count,
            created_at=review.created_at,
            updated_at=review.updated_at,
            scores=scores,
            error_count=len(review.errors),
            has_outcome=review.outcome_submitted_to_city is not None,
            city_result=review.outcome_city_result,
        ))
    return result


@router.get("/{review_id}", response_model=ReviewStatusResponse)
@limiter.limit("60/minute")
async def get_review(
    request: Request,
    review_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ReviewStatusResponse:
    """Return the current status and score summary for a review."""
    review = await review_store.get(review_id, db)
    if review is None:
        raise HTTPException(status_code=404, detail="Review not found.")
    if review.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied.")

    scores = None
    if review.status == ReviewStatus.COMPLETED and review.readiness_score is not None:
        scores = ScoreSummary(
            readiness_score=review.readiness_score,
            readiness_label=readiness_label(review.readiness_score, review.correction_risk),
            correction_risk=review.correction_risk,
            confidence=review.confidence_score,
        )

    return ReviewStatusResponse(
        review_id=review.review_id,
        status=review.status.value,
        permit_type=review.permit_type,
        jurisdiction=review.jurisdiction,
        address=review.address,
        scan_type=review.scan_type,
        rescan_count=review.rescan_count,
        created_at=review.created_at,
        updated_at=review.updated_at,
        scores=scores,
        error_count=len(review.errors),
        has_outcome=review.outcome_submitted_to_city is not None,
        city_result=review.outcome_city_result,
        report=(
            with_current_label(review.report)
            if review.status == ReviewStatus.COMPLETED else None
        ),
    )


@router.post("/{review_id}/rescan", response_model=ReviewCreateResponse, status_code=202)
@limiter.limit("10/hour")
async def rescan_review(
    request: Request,
    review_id: str,
    background_tasks: BackgroundTasks,
    files: List[UploadFile] = FastAPIFile(...),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> ReviewCreateResponse:
    """
    Submit corrected documents and queue a re-scan.

    - First re-scan (rescan_count == 0) is free and queues immediately.
    - Subsequent re-scans require payment at the original scan_type price.
    - Only allowed when the review is completed or failed.
    """
    if not current_user.is_verified:
        raise HTTPException(status_code=403, detail="Please verify your email before running a scan.")

    review = await review_store.get(review_id, db)
    if review is None:
        raise HTTPException(status_code=404, detail="Review not found.")
    if review.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied.")
    if review.status not in (ReviewStatus.COMPLETED, ReviewStatus.FAILED):
        raise HTTPException(
            status_code=409,
            detail="Re-scan is only available for completed or failed reviews.",
        )
    if not files:
        raise HTTPException(status_code=422, detail="At least one updated file is required.")
    if len(files) > settings.max_files_per_review:
        raise HTTPException(
            status_code=422,
            detail=f"Maximum {settings.max_files_per_review} files per review.",
        )

    saved_paths: List[str] = []
    for upload in files:
        try:
            data = await read_upload_capped(upload, _MAX_BYTES)
            safe_name = validate_pdf_bytes(data, upload.filename, _MAX_BYTES)
        except UploadValidationError as exc:
            raise HTTPException(status_code=exc.status_code, detail=exc.detail)
        saved = save_upload(review_id, safe_name, data)
        saved_paths.append(str(saved))

    is_subscribed = (
        current_user.subscription_status == "active"
        and current_user.subscription_tier is not None
    )
    is_free = review.rescan_count == 0
    checkout_url: Optional[str] = None

    if is_subscribed:
        result = await db.execute(
            sa_update(User)
            .where(User.id == current_user.id, User.scans_remaining > 0)
            .values(scans_remaining=User.scans_remaining - 1)
        )
        await db.commit()
        if result.rowcount == 0:
            raise HTTPException(
                status_code=402,
                detail="No scans remaining this period. Upgrade your plan or wait for renewal.",
            )
        await review_store.rescan(review_id, saved_paths, ReviewStatus.QUEUED.value, db)
        await db.commit()
        background_tasks.add_task(run_pipeline, review_id)
        log.info("[reviews] subscription re-scan queued for %s (tier=%s)", review_id, current_user.subscription_tier)
        return ReviewCreateResponse(
            review_id=review_id,
            status=ReviewStatus.QUEUED.value,
            checkout_url=None,
            message=f"Re-scan queued (subscription: {current_user.subscription_tier}).",
        )

    if is_free or settings.dev_mode:
        await review_store.rescan(review_id, saved_paths, ReviewStatus.QUEUED.value, db)
        await db.commit()
        background_tasks.add_task(run_pipeline, review_id)
        status_value = ReviewStatus.QUEUED.value
        message = "Re-scan queued."
        log.info("[reviews] re-scan queued for %s (free=%s)", review_id, is_free)
    else:
        await review_store.rescan(review_id, saved_paths, ReviewStatus.PENDING_PAYMENT.value, db)
        checkout_url = await _create_stripe_session(
            review_id, review.scan_type, review.jurisdiction, db
        )
        status_value = ReviewStatus.PENDING_PAYMENT.value
        message = "Complete payment to start re-scan."
        log.info("[reviews] paid re-scan pending payment for %s", review_id)

    return ReviewCreateResponse(
        review_id=review_id,
        status=status_value,
        checkout_url=checkout_url,
        message=message,
    )


async def _create_stripe_session(
    review_id: str, scan_type: str, jurisdiction: Optional[str], db: AsyncSession
) -> str:
    import stripe  # type: ignore
    stripe.api_key = settings.stripe_secret_key
    price_id = scan_price_id(jurisdiction, scan_type)
    if not price_id:
        log.error(
            "[reviews] Stripe price ID not configured for jurisdiction=%s scan_type=%s",
            jurisdiction, scan_type,
        )
        raise HTTPException(status_code=503, detail="Payment not configured. Contact support.")
    try:
        session = stripe.checkout.Session.create(
            mode="payment",
            line_items=[{"price": price_id, "quantity": 1}],
            client_reference_id=review_id,
            allow_promotion_codes=True,
            success_url=f"{settings.frontend_url}/review/{review_id}?payment=success",
            cancel_url=f"{settings.frontend_url}/review/{review_id}?payment=cancelled",
        )
    except stripe.error.StripeError as exc:
        log.error("[reviews] Stripe error creating session for %s: %s", review_id, exc)
        raise HTTPException(status_code=502, detail=f"Payment provider error: {exc.user_message or str(exc)}")
    await review_store.update_stripe_session(review_id, session.id, db)
    return session.url



