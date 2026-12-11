"""
POST /api/v1/subscriptions/checkout — create Stripe subscription checkout session.
GET  /api/v1/subscriptions/status   — return current plan + scans remaining.
POST /api/v1/subscriptions/portal   — open Stripe billing portal (manage / cancel).

Auth: Bearer token required on all routes.
Rate limit: 10/minute for checkout and portal; 60/minute for status.
"""

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.config import settings
from ...core.deps import get_current_user
from ...core.rate_limit import limiter
from ...db.session import get_db
from ...models.user import User
from ...schemas import CheckoutResponse, SubscriptionCheckoutRequest, SubscriptionStatusResponse
from ...services.subscription_service import tier_for_price_id

log = logging.getLogger(__name__)
router = APIRouter(prefix="/subscriptions", tags=["subscriptions"])


@router.post("/checkout", response_model=CheckoutResponse)
@limiter.limit("10/minute")
async def create_subscription_checkout(
    request: Request,
    body: SubscriptionCheckoutRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> CheckoutResponse:
    """
    Create a Stripe Checkout session (mode=subscription).
    Redirects to /settings?subscription=success on completion.
    """
    if settings.dev_mode:
        raise HTTPException(status_code=400, detail="Stripe is not configured.")

    tier = tier_for_price_id(body.price_id)
    if not tier:
        raise HTTPException(status_code=400, detail="Invalid price ID.")

    import stripe  # type: ignore
    stripe.api_key = settings.stripe_secret_key

    customer_id = current_user.stripe_customer_id
    try:
        if not customer_id:
            customer = stripe.Customer.create(
                email=current_user.email,
                name=current_user.name or current_user.email,
                metadata={"user_id": str(current_user.id)},
            )
            customer_id = customer.id
            current_user.stripe_customer_id = customer_id
            await db.commit()
            log.info("[subscriptions] created Stripe customer %s for user %s", customer_id, current_user.id)

        session = stripe.checkout.Session.create(
            customer=customer_id,
            mode="subscription",
            line_items=[{"price": body.price_id, "quantity": 1}],
            success_url=f"{settings.frontend_url}/settings?subscription=success",
            cancel_url=f"{settings.frontend_url}/pricing",
            metadata={"user_id": str(current_user.id), "tier": tier},
        )
    except stripe.error.StripeError as exc:
        log.error("[subscriptions] Stripe error for user %s: %s", current_user.id, exc)
        raise HTTPException(status_code=502, detail=f"Payment provider error: {exc.user_message or str(exc)}")
    log.info("[subscriptions] checkout session %s created for user %s tier=%s", session.id, current_user.id, tier)
    return CheckoutResponse(checkout_url=session.url, session_id=session.id)


@router.get("/status", response_model=SubscriptionStatusResponse)
@limiter.limit("60/minute")
async def get_subscription_status(
    request: Request,
    current_user: User = Depends(get_current_user),
) -> SubscriptionStatusResponse:
    """Return the current user's subscription tier, status, and scans remaining."""
    return SubscriptionStatusResponse(
        tier=current_user.subscription_tier,
        status=current_user.subscription_status,
        scans_remaining=current_user.scans_remaining or 0,
        period_end=current_user.period_end.isoformat() if current_user.period_end else None,
    )


@router.post("/portal")
@limiter.limit("10/minute")
async def create_billing_portal(
    request: Request,
    current_user: User = Depends(get_current_user),
) -> Any:
    """
    Create a Stripe billing portal session so the user can manage or
    cancel their subscription. Returns {"url": "..."}.
    """
    if not current_user.stripe_customer_id:
        raise HTTPException(status_code=400, detail="No billing account found.")

    import stripe  # type: ignore
    stripe.api_key = settings.stripe_secret_key
    portal = stripe.billing_portal.Session.create(
        customer=current_user.stripe_customer_id,
        return_url=f"{settings.frontend_url}/settings",
    )
    return {"url": portal.url}
