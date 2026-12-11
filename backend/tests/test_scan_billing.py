"""
Who pays for a scan, and in what order credits are spent.

There were two copies of this decision. `POST /reviews` had four branches;
the permit builder's `submit-for-review` had two. A subscriber who assembled a
packet in the builder was sent to Stripe Checkout to pay again while holding
prepaid scans, and an account's complimentary first scan could not be spent
there at all.

Every test here passes a `create_checkout` that RAISES. A credit branch that
quietly fell through to Stripe would return a checkout URL and look like a
successful response; making the Stripe path explode is what turns "we charged
them anyway" into a failure the suite can see.
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.db.base import Base
from app.models.onboarding import ScanCredit  # noqa: F401 — create_all
from app.models.user import User
from app.services.scan_billing import NoScansRemaining, settle_scan


@pytest_asyncio.fixture
async def db(tmp_path: Path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path/'b.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        yield session
    await engine.dispose()


async def _user(db, **kwargs) -> User:
    user = User(
        id=kwargs.pop("id", "u1"),
        email=kwargs.pop("email", "owner@example.test"),
        hashed_password="x",
        is_verified=True,
        **kwargs,
    )
    db.add(user)
    await db.commit()
    return user


async def _grant_onboarding_credit(db, user_id: str) -> None:
    db.add(
        ScanCredit(
            user_id=user_id,
            credit_type="onboarding_scan",
            status="available",
            granted_at=datetime.now(timezone.utc),
        )
    )
    await db.commit()


async def _explode(*_args, **_kwargs):
    raise AssertionError(
        "Stripe was reached. A user holding a credit must not be charged."
    )


async def _fake_checkout(review_id, scan_type, jurisdiction, db):
    return f"https://checkout.test/{review_id}/{scan_type}/{jurisdiction}"


# ── Credits are spent before money ───────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_complimentary_credit_runs_the_scan_without_charging(db):
    user = await _user(db)
    await _grant_onboarding_credit(db, user.id)

    settlement = await settle_scan(
        user=user, review_id="r1", scan_type="deep", jurisdiction="austin",
        db=db, dev_mode=False, create_checkout=_explode,
    )

    assert settlement.run_now is True
    assert settlement.method == "complimentary"
    assert settlement.checkout_url is None


@pytest.mark.asyncio
async def test_a_complimentary_credit_is_spent_only_once(db):
    user = await _user(db)
    await _grant_onboarding_credit(db, user.id)

    first = await settle_scan(
        user=user, review_id="r1", scan_type="light", jurisdiction="austin",
        db=db, dev_mode=False, create_checkout=_fake_checkout,
    )
    second = await settle_scan(
        user=user, review_id="r2", scan_type="light", jurisdiction="austin",
        db=db, dev_mode=False, create_checkout=_fake_checkout,
    )

    assert first.method == "complimentary"
    assert second.method == "stripe", "the free scan was redeemed twice"


@pytest.mark.asyncio
async def test_a_subscriber_spends_an_allowance_rather_than_paying(db):
    user = await _user(
        db, subscription_status="active", subscription_tier="pro", scans_remaining=3
    )

    settlement = await settle_scan(
        user=user, review_id="r1", scan_type="deep", jurisdiction="nyc",
        db=db, dev_mode=False, create_checkout=_explode,
    )

    assert settlement.run_now is True
    assert settlement.method == "subscription"
    await db.refresh(user)
    assert user.scans_remaining == 2


@pytest.mark.asyncio
async def test_the_onboarding_credit_is_spent_before_the_subscription(db):
    """
    Order is not arbitrary.

    The onboarding credit is a one-off; subscription scans refill every period.
    Spending the renewable one first would silently strand the other.
    """
    user = await _user(
        db, subscription_status="active", subscription_tier="pro", scans_remaining=5
    )
    await _grant_onboarding_credit(db, user.id)

    settlement = await settle_scan(
        user=user, review_id="r1", scan_type="light", jurisdiction="austin",
        db=db, dev_mode=False, create_checkout=_explode,
    )

    assert settlement.method == "complimentary"
    await db.refresh(user)
    assert user.scans_remaining == 5, "the subscription allowance was touched"


@pytest.mark.asyncio
async def test_a_subscriber_out_of_scans_is_told_so_rather_than_charged_again(db):
    """
    402, not a Checkout redirect.

    Somebody already paying monthly who has run out should be offered an
    upgrade, not quietly billed a second time in the same period.
    """
    user = await _user(
        db, subscription_status="active", subscription_tier="starter", scans_remaining=0
    )

    with pytest.raises(NoScansRemaining):
        await settle_scan(
            user=user, review_id="r1", scan_type="light", jurisdiction="austin",
            db=db, dev_mode=False, create_checkout=_explode,
        )


@pytest.mark.asyncio
async def test_an_inactive_subscription_does_not_spend_a_stale_balance(db):
    """A cancelled plan with scans still on the row must not keep granting them."""
    user = await _user(
        db, subscription_status="canceled", subscription_tier="pro", scans_remaining=4
    )

    settlement = await settle_scan(
        user=user, review_id="r1", scan_type="light", jurisdiction="austin",
        db=db, dev_mode=False, create_checkout=_fake_checkout,
    )

    assert settlement.method == "stripe"
    await db.refresh(user)
    assert user.scans_remaining == 4


# ── The paid paths ───────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_dev_mode_runs_without_charging_but_only_after_credits(db):
    user = await _user(db)
    settlement = await settle_scan(
        user=user, review_id="r1", scan_type="light", jurisdiction="austin",
        db=db, dev_mode=True, create_checkout=_explode,
    )
    assert settlement.run_now is True
    assert settlement.method == "dev_mode"


@pytest.mark.asyncio
async def test_everybody_else_goes_to_checkout_with_their_scan_type_and_city(db):
    user = await _user(db)
    settlement = await settle_scan(
        user=user, review_id="r1", scan_type="deep", jurisdiction="san_francisco",
        db=db, dev_mode=False, create_checkout=_fake_checkout,
    )

    assert settlement.run_now is False
    assert settlement.method == "stripe"
    # The price is chosen per (city, scan type); both must reach the session.
    assert "deep" in settlement.checkout_url
    assert "san_francisco" in settlement.checkout_url


@pytest.mark.asyncio
async def test_a_settlement_never_both_runs_and_charges(db):
    """
    The two outcomes are exclusive by construction.

    A settlement with neither is a scan nobody pays for and nobody runs — the
    silent failure this shape exists to make impossible.
    """
    user = await _user(db)
    for dev_mode in (True, False):
        settlement = await settle_scan(
            user=user, review_id="r1", scan_type="light", jurisdiction="austin",
            db=db, dev_mode=dev_mode, create_checkout=_fake_checkout,
        )
        assert settlement.run_now != bool(settlement.checkout_url)
