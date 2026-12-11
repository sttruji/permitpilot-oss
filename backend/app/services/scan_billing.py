"""
How a scan gets paid for — decided once, for every route that starts one.

There are two ways to launch a scan and there were two copies of this decision.
`POST /reviews` had four branches (complimentary credit, subscription credit,
dev mode, Stripe); the permit builder's `submit-for-review` had two (dev mode,
Stripe). So a subscriber who assembled a packet in the builder was sent to
Checkout to pay again while holding prepaid credits, and an account's
complimentary first scan could not be spent there at all.

Nothing announced the divergence, because both paths worked — one just charged
money it should not have. That is the same shape as the two extractors in
`app/builder/`: two implementations of one rule, drifting quietly, discovered
only when somebody compared them by hand.

**Order matters and is not arbitrary.** Free things are spent before paid ones,
and the onboarding credit before the subscription allowance, because the
onboarding credit is a one-off that expires with the account's first scan while
subscription credits refill every period. Spending the renewable one first
would silently strand the other.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

from sqlalchemy import update as sa_update
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.user import User
from .scan_credit_service import redeem_onboarding_credit

log = logging.getLogger(__name__)


class NoScansRemaining(Exception):
    """Subscriber whose allowance is spent. A 402, not a Checkout redirect."""


@dataclass(frozen=True)
class ScanSettlement:
    """
    How this scan is being paid for.

    `run_now` and `checkout_url` are mutually exclusive by construction: either
    the scan is already paid for and the pipeline should start, or it is not
    and the caller has somewhere to send the user. A settlement carrying
    neither is a scan nobody pays for and nobody runs.
    """

    run_now: bool
    method: str            # "complimentary" | "subscription" | "dev_mode" | "stripe"
    message: str
    checkout_url: Optional[str] = None


async def settle_scan(
    *,
    user: User,
    review_id: str,
    scan_type: str,
    jurisdiction: Optional[str],
    db: AsyncSession,
    dev_mode: bool,
    create_checkout,
) -> ScanSettlement:
    """
    Decide who pays for this scan, spending any credit the user already holds.

    `create_checkout` is injected rather than imported so this module does not
    depend on the API layer that calls it — and so a test can prove the credit
    branches are taken by passing something that raises if Stripe is reached.

    Raises `NoScansRemaining` for a subscriber with an empty allowance. That is
    deliberately NOT a fall-through to Checkout: somebody who is already paying
    monthly and has run out should be told so and offered an upgrade, not
    quietly charged a second time in the same period.
    """
    if await redeem_onboarding_credit(user.id, review_id, db):
        await db.commit()
        log.info("[billing] complimentary credit -> %s (%s)", review_id, scan_type)
        return ScanSettlement(
            run_now=True,
            method="complimentary",
            message="Your complimentary scan is queued.",
        )

    is_subscribed = (
        user.subscription_status == "active" and user.subscription_tier is not None
    )
    if is_subscribed:
        # Guarded UPDATE rather than read-then-write: two scans launched at
        # once must not both see the same positive balance and both spend it.
        result = await db.execute(
            sa_update(User)
            .where(User.id == user.id, User.scans_remaining > 0)
            .values(scans_remaining=User.scans_remaining - 1)
        )
        await db.commit()
        if result.rowcount == 0:
            raise NoScansRemaining()
        log.info(
            "[billing] subscription credit -> %s (tier=%s)",
            review_id, user.subscription_tier,
        )
        return ScanSettlement(
            run_now=True,
            method="subscription",
            message=f"Review queued (subscription: {user.subscription_tier}).",
        )

    if dev_mode:
        log.info("[billing] dev mode -> %s (%s)", review_id, scan_type)
        return ScanSettlement(
            run_now=True,
            method="dev_mode",
            message=f"Review queued (dev mode — payment skipped, scan_type={scan_type}).",
        )

    checkout_url = await create_checkout(review_id, scan_type, jurisdiction, db)
    return ScanSettlement(
        run_now=False,
        method="stripe",
        message="Redirecting to checkout.",
        checkout_url=checkout_url,
    )
