"""
POST /api/v1/payments/checkout      — create a Stripe checkout session (auth required).
POST /api/v1/payments/webhook       — Stripe webhook (no auth, signature-verified).
POST /api/v1/payments/confirm/{id}  — client-side fallback payment verification.

Webhook events handled: checkout.session.completed, checkout.session.expired.
Rate limit: checkout 10/minute per user; webhook exempt (Stripe IP only).
"""

import logging
from datetime import datetime, timezone
from typing import Any, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.config import settings
from ...core.deps import get_current_user
from ...core.rate_limit import limiter
from ...db.session import get_db
from ...models.user import User
from ...schemas import CheckoutRequest, CheckoutResponse
from ...services.review_store import ReviewStatus, review_store
from ...services.pricing import scan_price_id
from ...services.subscription_service import scans_for_tier, tier_for_price_id
from ...workers.tasks import run_pipeline

log = logging.getLogger(__name__)
router = APIRouter(prefix="/payments", tags=["payments"])


@router.post("/checkout", response_model=CheckoutResponse)
@limiter.limit("10/minute")
async def create_checkout(
    request: Request,
    body: CheckoutRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CheckoutResponse:
    """Create a Stripe checkout session for an existing pending review."""
    if settings.dev_mode:
        raise HTTPException(
            status_code=400,
            detail="Stripe is not configured. Running in dev mode — payment is skipped.",
        )

    review = await review_store.get(body.review_id, db)
    if review is None:
        raise HTTPException(status_code=404, detail="Review not found.")
    if review.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied.")
    if review.status != ReviewStatus.PENDING_PAYMENT:
        raise HTTPException(
            status_code=409,
            detail=f"Review is not awaiting payment (status={review.status.value}).",
        )

    import stripe  # type: ignore
    stripe.api_key = settings.stripe_secret_key
    price_id = scan_price_id(review.jurisdiction, review.scan_type)
    if not price_id:
        raise HTTPException(
            status_code=500,
            detail=(
                f"Stripe price not configured for jurisdiction="
                f"{review.jurisdiction} scan_type={review.scan_type}"
            ),
        )
    session = stripe.checkout.Session.create(
        mode="payment",
        line_items=[{"price": price_id, "quantity": 1}],
        client_reference_id=body.review_id,
        success_url=f"{settings.frontend_url}/review/{body.review_id}?payment=success",
        cancel_url=f"{settings.frontend_url}/review/{body.review_id}?payment=cancelled",
    )
    await review_store.update_stripe_session(body.review_id, session.id, db)
    log.info("[payments] checkout session %s created for review %s", session.id, body.review_id)
    return CheckoutResponse(checkout_url=session.url, session_id=session.id)


async def _find_user_by_customer(customer_id: str, db: AsyncSession) -> Optional[User]:
    result = await db.execute(select(User).where(User.stripe_customer_id == customer_id))
    return result.scalar_one_or_none()


@router.post("/webhook", status_code=200)
@limiter.exempt
async def stripe_webhook(
    request: Request,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    Stripe webhook — no auth header, verified by Stripe signature instead.

    Handled events:
      checkout.session.completed  — payment succeeded, queue the pipeline.
      checkout.session.expired    — user abandoned checkout, log and leave
                                    the review in pending_payment so they
                                    can pay again.

    Idempotent: if the review is already past pending_payment the event is
    acknowledged and ignored so Stripe retries don't double-run the pipeline.
    """
    if not settings.stripe_webhook_secret:
        log.error("[payments] STRIPE_WEBHOOK_SECRET is not configured — webhook rejected")
        raise HTTPException(status_code=500, detail="Webhook secret not configured.")

    payload = await request.body()

    import stripe  # type: ignore
    stripe.api_key = settings.stripe_secret_key
    sig = request.headers.get("stripe-signature", "")

    try:
        event = stripe.Webhook.construct_event(payload, sig, settings.stripe_webhook_secret)
    except stripe.error.SignatureVerificationError:
        log.warning("[payments] webhook signature verification failed — possible replay attack")
        raise HTTPException(status_code=400, detail="Invalid Stripe signature.")
    except Exception as exc:
        log.error("[payments] webhook parse error: %s", exc)
        raise HTTPException(status_code=400, detail="Webhook parse error.")

    event_type: str = event.type
    session = event.data.object
    review_id: str = getattr(session, "client_reference_id", None) or ""

    log.info("[payments] webhook received event=%s review=%s", event_type, review_id or "(none)")

    # ── checkout.session.completed ────────────────────────────────────────────
    if event_type == "checkout.session.completed":
        mode = getattr(session, "mode", "payment")

        if mode == "subscription":
            # New subscription purchase
            _meta = getattr(session, "metadata", None) or {}
            user_id: str = getattr(_meta, "user_id", None) or ""
            tier: str = getattr(_meta, "tier", None) or ""
            customer_id_raw = getattr(session, "customer", None) or ""
            subscription_id = getattr(session, "subscription", None) or ""
            if not user_id or not tier:
                log.warning("[payments] subscription checkout missing metadata user_id/tier")
                return {"received": True}

            import stripe  # type: ignore
            stripe.api_key = settings.stripe_secret_key
            sub = stripe.Subscription.retrieve(subscription_id) if subscription_id else None
            period_end_ts = getattr(sub, "current_period_end", None) if sub else None
            period_end = (
                datetime.fromtimestamp(period_end_ts, tz=timezone.utc) if period_end_ts else None
            )
            scans = scans_for_tier(tier)

            result = await db.execute(select(User).where(User.id == user_id))
            user = result.scalar_one_or_none()
            if user:
                user.stripe_customer_id = customer_id_raw or user.stripe_customer_id
                user.stripe_subscription_id = subscription_id
                user.subscription_tier = tier
                user.subscription_status = "active"
                user.scans_remaining = scans
                user.period_end = period_end
                await db.commit()
                log.info("[payments] subscription activated tier=%s scans=%d user=%s", tier, scans, user_id)

        else:
            # One-time review payment
            if not review_id:
                return {"received": True}
            review = await review_store.get(review_id, db)
            if review is None:
                log.warning("[payments] review %s not found", review_id)
                return {"received": True}
            if review.status != ReviewStatus.PENDING_PAYMENT:
                log.info("[payments] idempotency skip review=%s status=%s", review_id, review.status.value)
                return {"received": True}
            await review_store.update_status(review_id, ReviewStatus.QUEUED, db)
            await db.commit()
            background_tasks.add_task(run_pipeline, review_id)
            log.info("[payments] pipeline queued for review %s via webhook", review_id)

    # ── checkout.session.expired ──────────────────────────────────────────────
    elif event_type == "checkout.session.expired":
        log.info("[payments] checkout expired — review %s stays in pending_payment", review_id)

    # ── customer.subscription.updated ─────────────────────────────────────────
    elif event_type == "customer.subscription.updated":
        customer_id_sub = getattr(session, "customer", None) or ""
        new_status = getattr(session, "status", "") or ""
        items = getattr(session, "items", None)
        price_id = ""
        if items and hasattr(items, "data") and items.data:
            price_id = getattr(items.data[0].price, "id", "") or ""
        new_tier = tier_for_price_id(price_id) if price_id else None

        user = await _find_user_by_customer(customer_id_sub, db)
        if user:
            if new_tier:
                user.subscription_tier = new_tier
            if new_status:
                user.subscription_status = new_status
            await db.commit()
            log.info("[payments] subscription updated user=%s tier=%s status=%s", user.id, new_tier, new_status)

    # ── customer.subscription.deleted ────────────────────────────────────────
    elif event_type == "customer.subscription.deleted":
        customer_id_sub = getattr(session, "customer", None) or ""
        user = await _find_user_by_customer(customer_id_sub, db)
        if user:
            user.subscription_tier = None
            user.subscription_status = "canceled"
            user.stripe_subscription_id = None
            user.scans_remaining = 0
            user.period_end = None
            await db.commit()
            log.info("[payments] subscription canceled user=%s", user.id)

    # ── invoice.paid — handle renewals ────────────────────────────────────────
    elif event_type == "invoice.paid":
        billing_reason = getattr(session, "billing_reason", None) or ""
        if billing_reason == "subscription_cycle":
            customer_id_inv = getattr(session, "customer", None) or ""
            user = await _find_user_by_customer(customer_id_inv, db)
            if user and user.subscription_tier:
                tier_scans = scans_for_tier(user.subscription_tier)
                rollover = min(user.scans_remaining, tier_scans)
                user.scans_remaining = tier_scans + rollover

                # Update period_end from subscription
                sub_id = getattr(session, "subscription", None) or ""
                if sub_id:
                    import stripe  # type: ignore
                    stripe.api_key = settings.stripe_secret_key
                    sub = stripe.Subscription.retrieve(sub_id)
                    ts = getattr(sub, "current_period_end", None)
                    if ts:
                        user.period_end = datetime.fromtimestamp(ts, tz=timezone.utc)

                await db.commit()
                log.info(
                    "[payments] renewal — user=%s tier=%s new_scans=%d (rollover=%d)",
                    user.id, user.subscription_tier, user.scans_remaining, rollover,
                )

    return {"received": True}


@router.post("/confirm/{review_id}", status_code=200)
@limiter.limit("20/minute")
async def confirm_payment(
    request: Request,
    review_id: str,
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> Any:
    """
    Called by the frontend after Stripe redirects back with ?payment=success.
    Retrieves the Stripe session, verifies payment_status == 'paid', then
    transitions the review to QUEUED and starts the pipeline.
    Idempotent — safe to call multiple times.
    """
    review = await review_store.get(review_id, db)
    if review is None:
        raise HTTPException(status_code=404, detail="Review not found.")
    if review.user_id != current_user.id:
        raise HTTPException(status_code=403, detail="Access denied.")

    if review.status in (ReviewStatus.QUEUED, ReviewStatus.PROCESSING):
        return {"status": review.status.value, "message": "Already processing."}
    if review.status == ReviewStatus.COMPLETED:
        return {"status": review.status.value, "message": "Already completed."}

    if review.status != ReviewStatus.PENDING_PAYMENT:
        raise HTTPException(status_code=409, detail=f"Unexpected status: {review.status.value}")

    if not review.stripe_session_id:
        raise HTTPException(status_code=400, detail="No Stripe session associated with this review.")

    import stripe  # type: ignore
    stripe.api_key = settings.stripe_secret_key
    try:
        session = stripe.checkout.Session.retrieve(review.stripe_session_id)
    except Exception as exc:
        log.error("[payments] could not retrieve session %s: %s", review.stripe_session_id, exc)
        raise HTTPException(status_code=502, detail="Could not verify payment with Stripe.")

    if session.payment_status != "paid":
        raise HTTPException(status_code=402, detail=f"Payment not complete (status={session.payment_status}).")

    await review_store.update_status(review_id, ReviewStatus.QUEUED, db)
    await db.commit()
    background_tasks.add_task(run_pipeline, review_id)
    log.info("[payments] confirm — pipeline queued for review %s", review_id)
    return {"status": ReviewStatus.QUEUED.value, "message": "Payment confirmed. Pipeline started."}
