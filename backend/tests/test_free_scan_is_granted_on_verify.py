"""
The free scan is granted by verifying an email, not by answering questions.

It used to be granted only inside `complete_onboarding`. `skip_onboarding`
granted nothing, and the dashboard had no route back to the questions — so
"your first scan on signup is free", the hook in every outreach email, was
reachable only along a path most people never walked. A user who verified and
clicked through to the dashboard held no credit and met a paywall.

Found 2026-09-06 by walking signup as a new user rather than by reading code:
the persona clicked "Get your pre-check — $5", stalled on a screen offering an
unnamed "bonus", took the one link that led onward, and silently lost the thing
she had been promised.

The first test is the fix. The rest are what the fix must not break — moving a
giveaway earlier in the funnel is exactly the change that quietly gives away
more than one.

Follows test_onboarding_flow.py: AsyncSessionLocal directly, and a purge scoped
to one address so a suite run against a database with real rows cannot harm
them. The redemption fingerprint must be purged too — it outlives the account
on purpose, so leaving it would let a second run assert against a dirty slate.
"""

from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import delete, select

from app.db.session import AsyncSessionLocal, engine
from app.models.onboarding import ComplimentaryScanRedemption, ScanCredit
from app.services.scan_credit_service import (
    complete_onboarding,
    email_fingerprint,
    grant_complimentary_scan,
    skip_onboarding,
)
from app.models.onboarding import OnboardingResponse


async def _purge(db, *, emails: list[str], user_ids: list[str]) -> None:
    await db.execute(delete(ScanCredit).where(ScanCredit.user_id.in_(user_ids)))
    await db.execute(
        delete(OnboardingResponse).where(OnboardingResponse.user_id.in_(user_ids))
    )
    for email in emails:
        await db.execute(
            delete(ComplimentaryScanRedemption).where(
                ComplimentaryScanRedemption.email_fingerprint == email_fingerprint(email)
            )
        )
    await db.commit()


async def _credit_rows(db, user_id: str) -> list[tuple[str, str]]:
    result = await db.execute(
        select(ScanCredit.credit_type, ScanCredit.status).where(
            ScanCredit.user_id == user_id
        )
    )
    return [tuple(r) for r in result.all()]


def run(body):
    """
    Run one coroutine with one session, and DISPOSE THE ENGINE afterwards.

    The disposal is load-bearing when this file is run ON ITS OWN. On SQLite
    the engine holds an aiosqlite connection serviced by a NON-DAEMON worker
    thread; closing the session does not end it, so the interpreter blocks
    forever in `threading._shutdown` after the tests have already passed.

    Worth knowing because the symptom lies: a run that prints nothing and never
    exits reads exactly like a database lock. It is not one. Two wrong guesses
    (contention with the dev server, then event-loop reuse) before
    `faulthandler.dump_traceback_later` showed the work finishing and the
    process wedging on the way out. Reach for that before theorising.

    Separately: these tests share the developer's SQLite database, so rows left
    behind by hand-testing against a local server can hang the whole suite.
    That is what `_purge` is for, and why it runs before AND after each test.
    """
    async def _run():
        try:
            async with AsyncSessionLocal() as db:
                return await body(db)
        finally:
            await engine.dispose()
    return asyncio.run(_run())


def test_verifying_grants_the_credit():
    """The fix. A verified email is the only thing required."""
    email, uid = "grant-on-verify@example.com", "user-verify-1"

    async def check(db):
        await _purge(db, emails=[email], user_ids=[uid])
        granted = await grant_complimentary_scan(
            user_id=uid, verified_email=email, db=db
        )
        rows = await _credit_rows(db, uid)
        await _purge(db, emails=[email], user_ids=[uid])
        return granted, rows

    granted, rows = run(check)
    assert granted is True
    assert rows == [("onboarding_scan", "available")]


def test_granting_twice_does_not_give_two_scans():
    """
    Idempotent, because it is called from two places now: verification grants
    it, and `complete_onboarding` still calls the same helper as a fallback for
    accounts verified before this change.
    """
    email, uid = "grant-twice@example.com", "user-verify-2"

    async def check(db):
        await _purge(db, emails=[email], user_ids=[uid])
        first = await grant_complimentary_scan(user_id=uid, verified_email=email, db=db)
        second = await grant_complimentary_scan(user_id=uid, verified_email=email, db=db)
        rows = await _credit_rows(db, uid)
        await _purge(db, emails=[email], user_ids=[uid])
        return first, second, rows

    first, second, rows = run(check)
    assert (first, second) == (True, False)
    assert len(rows) == 1


def test_one_free_scan_per_email_across_accounts():
    """
    The abuse property, unchanged by moving the grant earlier.

    `ComplimentaryScanRedemption` holds a UNIQUE fingerprint of the verified
    email, so the offer is once per address however many accounts point at it.
    That record exists separately from the credit for exactly this reason, and
    it is why granting sooner does not grant more.
    """
    email = "recycled-address@example.com"
    ids = ["account-a", "account-b"]

    async def check(db):
        await _purge(db, emails=[email], user_ids=ids)
        a = await grant_complimentary_scan(user_id=ids[0], verified_email=email, db=db)
        b = await grant_complimentary_scan(user_id=ids[1], verified_email=email, db=db)
        rows_b = await _credit_rows(db, ids[1])
        await _purge(db, emails=[email], user_ids=ids)
        return a, b, rows_b

    a, b, rows_b = run(check)
    assert a is True
    assert b is False, "a second account on the same email was given a second free scan"
    assert rows_b == []


def test_skipping_the_questions_keeps_the_credit():
    """
    The behaviour that was actually broken.

    Skipping used to mean no credit at all. It must now be irrelevant to the
    credit: the scan was earned by verifying, and declining four marketing
    questions cannot take it back.
    """
    email, uid = "skipper@example.com", "user-skipper"

    async def check(db):
        await _purge(db, emails=[email], user_ids=[uid])
        await grant_complimentary_scan(user_id=uid, verified_email=email, db=db)
        await skip_onboarding(uid, db)
        rows = await _credit_rows(db, uid)
        await _purge(db, emails=[email], user_ids=[uid])
        return rows

    assert run(check) == [("onboarding_scan", "available")]


def test_answering_after_verifying_reports_the_existing_credit():
    """
    `complete_onboarding` must report the credit it FOUND, not the one it made.

    Its second return value used to mean "I just created one", so a user who
    already held a credit would have been told the offer was spent — and the UI
    reads that value to decide whether to show the free-scan state.
    """
    email, uid = "answers-after@example.com", "user-answers"

    async def check(db):
        await _purge(db, emails=[email], user_ids=[uid])
        await grant_complimentary_scan(user_id=uid, verified_email=email, db=db)
        status, has_credit = await complete_onboarding(
            user_id=uid,
            verified_email=email,
            role="general_contractor",
            packets_per_month="1_2",
            permit_types=["adu"],
            biggest_pain="missing_forms",
            company_name=None,
            website=None,
            db=db,
        )
        rows = await _credit_rows(db, uid)
        await _purge(db, emails=[email], user_ids=[uid])
        return status, has_credit, rows

    status, has_credit, rows = run(check)
    assert status == "completed"
    assert has_credit is True, "held a credit but was told the offer was spent"
    assert len(rows) == 1


def test_fingerprint_is_stable_and_case_insensitive():
    """The uniqueness above is only as good as the key it is built on."""
    assert email_fingerprint("Person@Example.com ") == email_fingerprint(
        "person@example.com"
    )
    assert email_fingerprint("a@example.com") != email_fingerprint("b@example.com")
