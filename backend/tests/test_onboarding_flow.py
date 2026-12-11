"""Local regression coverage for the complimentary-scan onboarding flow."""

from __future__ import annotations

import asyncio

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.db.session import AsyncSessionLocal
from app.models.onboarding import ComplimentaryScanRedemption, ScanCredit
from app.models.user import User
from app.services.scan_credit_service import email_fingerprint, redeem_onboarding_credit
from main import app

TEST_EMAIL = "onboarding-flow@example.com"


def _purge(email: str) -> None:
    """
    Return the database to "this email has never existed" for one address.

    The test signs up, deletes the account, then signs up again to prove the
    redemption fingerprint outlives account deletion — and leaves that second
    account behind. So the first signup of the *next* run got 409 instead of
    201, and the suite failed on every run after its first. It had been red
    since 2026-07-11 for exactly this reason.

    The fingerprint row must go too, not just the users. That row is the whole
    point of the test (it is what makes a recreated account "ineligible"), so
    leaving it would make a fresh run assert against a slate that is not clean.
    Scoped to one address rather than truncating the tables, so running the
    suite against a database with real rows in it cannot destroy them.
    """
    async def _run() -> None:
        async with AsyncSessionLocal() as db:
            user_ids = list(
                (await db.execute(select(User.id).where(User.email == email))).scalars()
            )
            if user_ids:
                await db.execute(delete(ScanCredit).where(ScanCredit.user_id.in_(user_ids)))
                await db.execute(delete(User).where(User.id.in_(user_ids)))
            await db.execute(
                delete(ComplimentaryScanRedemption).where(
                    ComplimentaryScanRedemption.email_fingerprint == email_fingerprint(email)
                )
            )
            await db.commit()
    asyncio.run(_run())


@pytest.fixture(autouse=True)
def clean_slate():
    """Purge before AND after: before so a crashed prior run cannot poison this
    one, after so this run leaves nothing behind for the next."""
    _purge(TEST_EMAIL)
    yield
    _purge(TEST_EMAIL)


def _verify_email(email: str) -> None:
    async def _run() -> None:
        async with AsyncSessionLocal() as db:
            user = await db.scalar(select(User).where(User.email == email))
            assert user is not None
            user.is_verified = True
            await db.commit()
    asyncio.run(_run())


def _credit_state(user_id: str, review_id: str | None = None) -> tuple[int, bool]:
    async def _run() -> tuple[int, bool]:
        async with AsyncSessionLocal() as db:
            if review_id:
                redeemed = await redeem_onboarding_credit(user_id, review_id, db)
                await db.commit()
            else:
                redeemed = False
            credits = list((await db.execute(select(ScanCredit).where(ScanCredit.user_id == user_id))).scalars())
            return len(credits), redeemed
    return asyncio.run(_run())


def test_onboarding_credit_is_single_use_and_survives_account_deletion() -> None:
    email = TEST_EMAIL
    answers = {
        "role": "designer_drafter",
        "packets_per_month": "3_5",
        "permit_types": ["adu", "garage_conversion"],
        "biggest_pain": "corrections_resubmittals",
        "company_name": "Example Drafting",
    }

    with TestClient(app) as client:
        signup = client.post("/api/v1/auth/signup", json={"email": email, "password": "strong-password-123", "name": "Example"})
        assert signup.status_code == 201
        token = signup.json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}
        _verify_email(email)

        pending = client.get("/api/v1/onboarding/status", headers=headers)
        assert pending.status_code == 200
        assert pending.json() == {"status": "pending", "is_verified": True, "has_complimentary_credit": False}

        completed = client.post("/api/v1/onboarding/complete", json=answers, headers=headers)
        assert completed.status_code == 200
        assert completed.json()["status"] == "completed"
        assert completed.json()["has_complimentary_credit"] is True

        profile = client.get("/api/v1/auth/me", headers=headers)
        user_id = profile.json()["id"]
        count, redeemed = _credit_state(user_id, "review-123")
        assert (count, redeemed) == (1, True)
        _, second_redeem = _credit_state(user_id, "review-456")
        assert second_redeem is False

        deleted = client.delete("/api/v1/auth/me", headers=headers)
        assert deleted.status_code == 204

        recreated = client.post("/api/v1/auth/signup", json={"email": email, "password": "different-password-123", "name": "Example Again"})
        assert recreated.status_code == 201
        recreated_headers = {"Authorization": f"Bearer {recreated.json()['access_token']}"}
        _verify_email(email)
        ineligible = client.post("/api/v1/onboarding/complete", json=answers, headers=recreated_headers)
        assert ineligible.status_code == 200
        assert ineligible.json()["status"] == "ineligible"
        assert ineligible.json()["has_complimentary_credit"] is False

    # Scoped to THIS test's email, not the whole table.
    #
    # It counted every row in `complimentary_scan_redemptions` and asserted
    # exactly 1 — but this test writes to the real dev database through the
    # application's own session factory, so it leaves its row behind. It could
    # therefore pass exactly once, on a clean database, and failed on every run
    # after that with `assert 3 == 1`.
    #
    # That made "N tests passed" depend on how many times the suite had been
    # run locally, which is the property a test suite exists NOT to have. Two
    # agents working the same tree reported different totals on identical code
    # because of it.
    #
    # The behaviour under test is unchanged and is the interesting part: the
    # redemption is keyed on an email FINGERPRINT, so deleting the account and
    # signing up again must not mint a second complimentary scan.
    fingerprint = email_fingerprint(email)

    async def _redemption_count() -> int:
        async with AsyncSessionLocal() as db:
            rows = (
                await db.execute(
                    select(ComplimentaryScanRedemption).where(
                        ComplimentaryScanRedemption.email_fingerprint == fingerprint
                    )
                )
            ).scalars()
            return len(list(rows))
    assert asyncio.run(_redemption_count()) == 1
