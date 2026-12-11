"""Onboarding answers and scan-credit records.

The redemption table intentionally has no user foreign key.  It retains only
an HMAC fingerprint after account deletion so the complimentary offer cannot
be reclaimed by creating a new account with the same verified email.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import JSON, DateTime, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from ..db.base import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class OnboardingResponse(Base):
    __tablename__ = "onboarding_responses"

    # A user gets one terminal onboarding decision: completed, skipped, or
    # ineligible (the verified email had already claimed this offer).
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    status: Mapped[str] = mapped_column(String(30), nullable=False)
    role: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    packets_per_month: Mapped[Optional[str]] = mapped_column(String(30), nullable=True)
    permit_types: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)
    biggest_pain: Mapped[Optional[str]] = mapped_column(String(80), nullable=True)
    company_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    website: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow
    )


class ScanCredit(Base):
    __tablename__ = "scan_credits"
    __table_args__ = (
        UniqueConstraint("user_id", "credit_type", name="uq_scan_credit_user_type"),
    )

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    user_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # Credits are intentionally scan-type agnostic: the onboarding offer can
    # fund either an existing Light or Deep scan selection.
    credit_type: Mapped[str] = mapped_column(String(60), nullable=False, default="onboarding_scan")
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="available", index=True)
    redeemed_review_id: Mapped[Optional[str]] = mapped_column(String(36), nullable=True, index=True)
    granted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
    redeemed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)


class ComplimentaryScanRedemption(Base):
    __tablename__ = "complimentary_scan_redemptions"
    __table_args__ = (
        UniqueConstraint("offer_code", "email_fingerprint", name="uq_offer_email_fingerprint"),
    )

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    offer_code: Mapped[str] = mapped_column(String(60), nullable=False, default="onboarding_scan_v1")
    # HMAC(normalized verified email, server secret), never the raw email.
    email_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    redeemed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow)
