"""Atomic onboarding bonus and scan-credit operations."""

from __future__ import annotations

import hashlib
import hmac
from datetime import datetime, timezone

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ..core.config import settings
from ..models.onboarding import ComplimentaryScanRedemption, OnboardingResponse, ScanCredit

ONBOARDING_OFFER_CODE = "onboarding_scan_v1"


def email_fingerprint(email: str) -> str:
    """Return an irreversible, domain-separated fingerprint for offer abuse prevention."""
    normalized = email.strip().casefold().encode("utf-8")
    return hmac.new(
        settings.secret_key.encode("utf-8"),
        b"permitpilot/complimentary-scan/v1:" + normalized,
        hashlib.sha256,
    ).hexdigest()


async def onboarding_status(user_id: str, db: AsyncSession) -> tuple[str, bool]:
    response = await db.get(OnboardingResponse, user_id)
    credit = await db.scalar(
        select(ScanCredit).where(
            ScanCredit.user_id == user_id,
            ScanCredit.credit_type == "onboarding_scan",
            ScanCredit.status == "available",
        )
    )
    return (response.status if response is not None else "pending", credit is not None)


async def grant_complimentary_scan(
    *, user_id: str, verified_email: str, db: AsyncSession, commit: bool = True
) -> bool:
    """
    Give this account its one free scan. True if a credit was actually created.

    Extracted from `complete_onboarding` on 2026-09-06 so that **verifying your
    email** grants it, rather than answering a questionnaire.

    The old arrangement was: verify, then complete onboarding, then the credit
    exists. `skip_onboarding` granted nothing, and the dashboard offered no
    route back to the questions. So the "first scan free" promised in every
    outreach email was reachable only by a path most people never took — a
    user who verified and clicked through to the dashboard silently had no
    credit and hit a paywall. That is the likeliest explanation for the one
    real signup on 2026-06-21 that never ran a single scan.

    The abuse property is unchanged and is the reason this stays a separate
    record: `ComplimentaryScanRedemption` has a UNIQUE fingerprint of the
    verified email, so one free scan exists per email address ever, no matter
    how many accounts it is attached to. Granting earlier does not grant more.

    Idempotent — safe to call from verification and again from onboarding.
    """
    fingerprint = email_fingerprint(verified_email)

    existing = await db.scalar(
        select(ScanCredit).where(
            ScanCredit.user_id == user_id,
            ScanCredit.credit_type == "onboarding_scan",
        )
    )
    if existing is not None:
        return False

    # Savepoint keeps the parent transaction usable when a former account's
    # fingerprint already owns the unique redemption record.
    try:
        async with db.begin_nested():
            db.add(
                ComplimentaryScanRedemption(
                    offer_code=ONBOARDING_OFFER_CODE,
                    email_fingerprint=fingerprint,
                )
            )
            await db.flush()
    except IntegrityError:
        return False

    db.add(ScanCredit(user_id=user_id, credit_type="onboarding_scan", status="available"))
    if commit:
        await db.commit()
    return True


async def complete_onboarding(
    *,
    user_id: str,
    verified_email: str,
    role: str,
    packets_per_month: str,
    permit_types: list[str],
    biggest_pain: str,
    company_name: str | None,
    website: str | None,
    db: AsyncSession,
) -> tuple[str, bool]:
    """Store the response and grant one generic credit if this email is eligible."""
    existing = await db.get(OnboardingResponse, user_id)
    if existing is not None:
        status, has_credit = await onboarding_status(user_id, db)
        return status, has_credit

    # Verification has normally granted this already; this call is the
    # fallback for accounts verified before 2026-09-06, and is a no-op
    # otherwise. `status` still reports whether THIS account owns a credit,
    # which is what the UI reads.
    granted_now = await grant_complimentary_scan(
        user_id=user_id, verified_email=verified_email, db=db, commit=False
    )
    has_credit = granted_now or bool(
        await db.scalar(
            select(ScanCredit).where(
                ScanCredit.user_id == user_id,
                ScanCredit.credit_type == "onboarding_scan",
                ScanCredit.status == "available",
            )
        )
    )
    already_redeemed = not has_credit

    response = OnboardingResponse(
        user_id=user_id,
        status="ineligible" if already_redeemed else "completed",
        role=role,
        packets_per_month=packets_per_month,
        permit_types=permit_types,
        biggest_pain=biggest_pain,
        company_name=company_name or None,
        website=website or None,
    )
    db.add(response)
    await db.commit()
    return response.status, has_credit


async def skip_onboarding(user_id: str, db: AsyncSession) -> str:
    """Persist an intentional skip so this account is not re-prompted later."""
    existing = await db.get(OnboardingResponse, user_id)
    if existing is not None:
        return existing.status
    db.add(OnboardingResponse(user_id=user_id, status="skipped"))
    await db.commit()
    return "skipped"


async def redeem_onboarding_credit(user_id: str, review_id: str, db: AsyncSession) -> bool:
    """Atomically reserve one bonus credit for an initial scan request."""
    result = await db.execute(
        update(ScanCredit)
        .where(
            ScanCredit.user_id == user_id,
            ScanCredit.credit_type == "onboarding_scan",
            ScanCredit.status == "available",
        )
        .values(
            status="redeemed",
            redeemed_review_id=review_id,
            redeemed_at=datetime.now(timezone.utc),
        )
    )
    return result.rowcount == 1
