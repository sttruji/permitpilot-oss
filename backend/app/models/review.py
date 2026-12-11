"""Review model — persists permit packet reviews in Postgres/SQLite."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from ..db.base import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Review(Base):
    __tablename__ = "reviews"

    review_id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    status: Mapped[str] = mapped_column(
        String(50), nullable=False, default="pending_payment", index=True
    )
    user_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    permit_type: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    # Canonical jurisdiction slug ("san_jose" | "austin"). Required on new
    # submissions; nullable so rows created before the Austin expansion
    # (2026-07-28) still load — those are San José by definition and the
    # pipeline backfills them via LEGACY_DEFAULT_JURISDICTION.
    jurisdiction: Mapped[Optional[str]] = mapped_column(
        String(50), nullable=True, index=True
    )
    address: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    scan_type: Mapped[str] = mapped_column(String(20), nullable=False, default="light")
    stripe_session_id: Mapped[Optional[str]] = mapped_column(
        String(255), nullable=True, index=True
    )
    rescan_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)

    # Set when this review was launched from a builder project rather than from
    # a direct upload. Lives on the REVIEW rather than as a list on the project
    # because a project can spawn many scans over its life and a review belongs
    # to exactly one project — putting the link on the many side means there is
    # nothing to keep in sync. Nullable: every review before 2026-08-18, and
    # every ordinary upload, has no project.
    builder_project_id: Mapped[Optional[str]] = mapped_column(
        String(36), nullable=True, index=True
    )

    # JSON columns — always reassign; never mutate in place
    file_paths: Mapped[Any] = mapped_column(JSON, nullable=False, default=list)
    errors: Mapped[Any] = mapped_column(JSON, nullable=False, default=list)
    scan_history: Mapped[Any] = mapped_column(JSON, nullable=False, default=list)
    report: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)

    readiness_score: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    correction_risk: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    confidence_score: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)

    # Outcome tracking
    outcome_submitted_to_city: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    outcome_city_result: Mapped[Optional[str]] = mapped_column(String(100), nullable=True)
    outcome_correction_cycles: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    outcome_submitted_at: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    outcome_issued_at: Mapped[Optional[str]] = mapped_column(String(50), nullable=True)
    outcome_notes: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    correction_letter_path: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )

    def __repr__(self) -> str:
        return f"<Review id={self.review_id} status={self.status}>"
