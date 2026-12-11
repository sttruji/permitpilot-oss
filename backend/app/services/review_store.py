"""
Postgres-backed async review store.

All methods accept an AsyncSession and do not commit — callers own the
transaction boundary (either get_db() auto-commit or explicit db.commit()
in background tasks).
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from enum import Enum
from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.review import Review


class ReviewStatus(str, Enum):
    PENDING_PAYMENT = "pending_payment"
    QUEUED          = "queued"
    PROCESSING      = "processing"
    COMPLETED       = "completed"
    FAILED          = "failed"


class ReviewRecord:
    """
    Thin wrapper around a Review ORM row — preserves the legacy attribute
    interface.

    **A property missing here is not a missing property; it is a wrong answer.**
    A hand-maintained mirror of a table only stays a mirror while somebody
    remembers to add the next column, and `builder_project_id` was added to
    `Review` and never added here. `_builder_conditions` read it as
    `getattr(review, "builder_project_id", None)` — a default written to mean
    "this review did not come from a project" — so every builder-originated
    scan since the bridge shipped answered "no project" and ran with none of
    the applicant's stated facts. A New York homeowner who said "no landmark,
    outside the flood zone, no cellar work, no change of occupancy" was billed
    for a report that raised all four.

    `test_review_record_mirrors_every_column` now fails the moment a column
    exists without a property, which is the only durable form of the rule.
    """

    def __init__(self, row: Review) -> None:
        self._row = row

    @property
    def review_id(self) -> str:
        return self._row.review_id

    @property
    def builder_project_id(self) -> Optional[str]:
        """The builder project this scan was submitted from, if any."""
        return self._row.builder_project_id

    @property
    def status(self) -> ReviewStatus:
        return ReviewStatus(self._row.status)

    @property
    def permit_type(self) -> Optional[str]:
        return self._row.permit_type

    @property
    def jurisdiction(self) -> Optional[str]:
        return self._row.jurisdiction

    @property
    def address(self) -> Optional[str]:
        return self._row.address

    @property
    def file_paths(self) -> List[str]:
        return self._row.file_paths or []

    @property
    def stripe_session_id(self) -> Optional[str]:
        return self._row.stripe_session_id

    @property
    def report(self) -> Optional[Dict[str, Any]]:
        return self._row.report

    @property
    def readiness_score(self) -> Optional[int]:
        return self._row.readiness_score

    @property
    def correction_risk(self) -> Optional[str]:
        return self._row.correction_risk

    @property
    def confidence_score(self) -> Optional[str]:
        return self._row.confidence_score

    @property
    def user_id(self) -> Optional[str]:
        return self._row.user_id

    @property
    def scan_type(self) -> str:
        return self._row.scan_type or "light"

    @property
    def rescan_count(self) -> int:
        return self._row.rescan_count or 0

    @property
    def errors(self) -> List[str]:
        return self._row.errors or []

    @property
    def scan_history(self) -> List[Dict[str, Any]]:
        return self._row.scan_history or []

    @property
    def outcome_submitted_to_city(self) -> Optional[bool]:
        return self._row.outcome_submitted_to_city

    @property
    def outcome_city_result(self) -> Optional[str]:
        return self._row.outcome_city_result

    @property
    def outcome_correction_cycles(self) -> Optional[int]:
        return self._row.outcome_correction_cycles

    @property
    def outcome_submitted_at(self) -> Optional[str]:
        return self._row.outcome_submitted_at

    @property
    def outcome_issued_at(self) -> Optional[str]:
        return self._row.outcome_issued_at

    @property
    def outcome_notes(self) -> Optional[str]:
        return self._row.outcome_notes

    @property
    def correction_letter_path(self) -> Optional[str]:
        return self._row.correction_letter_path

    @property
    def created_at(self) -> str:
        return self._row.created_at.isoformat()

    @property
    def updated_at(self) -> str:
        return self._row.updated_at.isoformat()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "review_id": self.review_id,
            "status": self._row.status,
            "permit_type": self.permit_type,
            "address": self.address,
            "file_paths": self.file_paths,
            "user_id": self.user_id,
            "stripe_session_id": self.stripe_session_id,
            "scan_type": self.scan_type,
            "rescan_count": self.rescan_count,
            "scan_history": self.scan_history,
            "report": self.report,
            "readiness_score": self.readiness_score,
            "correction_risk": self.correction_risk,
            "confidence_score": self.confidence_score,
            "errors": self.errors,
            "outcome_submitted_to_city": self.outcome_submitted_to_city,
            "outcome_city_result": self.outcome_city_result,
            "outcome_correction_cycles": self.outcome_correction_cycles,
            "outcome_submitted_at": self.outcome_submitted_at,
            "outcome_issued_at": self.outcome_issued_at,
            "outcome_notes": self.outcome_notes,
            "correction_letter_path": self.correction_letter_path,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


class ReviewStore:
    """Async Postgres-backed review repository."""

    async def create(
        self,
        permit_type: Optional[str],
        address: Optional[str],
        file_paths: List[str],
        db: AsyncSession,
        user_id: Optional[str] = None,
        stripe_session_id: Optional[str] = None,
        scan_type: str = "light",
        jurisdiction: Optional[str] = None,
        builder_project_id: Optional[str] = None,
    ) -> ReviewRecord:
        row = Review(
            review_id=str(uuid.uuid4()),
            status=ReviewStatus.PENDING_PAYMENT.value,
            permit_type=permit_type,
            jurisdiction=jurisdiction,
            address=address,
            file_paths=file_paths,
            user_id=user_id,
            stripe_session_id=stripe_session_id,
            scan_type=scan_type,
            builder_project_id=builder_project_id,
            rescan_count=0,
            scan_history=[],
            report=None,
            readiness_score=None,
            correction_risk=None,
            confidence_score=None,
            errors=[],
            outcome_submitted_to_city=None,
            outcome_city_result=None,
            outcome_correction_cycles=None,
            outcome_submitted_at=None,
            outcome_issued_at=None,
            outcome_notes=None,
            correction_letter_path=None,
        )
        db.add(row)
        await db.flush()
        return ReviewRecord(row)

    async def get(self, review_id: str, db: AsyncSession) -> Optional[ReviewRecord]:
        row = await db.get(Review, review_id)
        return ReviewRecord(row) if row else None

    async def update_status(
        self, review_id: str, status: ReviewStatus, db: AsyncSession
    ) -> None:
        row = await db.get(Review, review_id)
        if row is None:
            return
        row.status = status.value

    async def update_stripe_session(
        self, review_id: str, session_id: str, db: AsyncSession
    ) -> None:
        row = await db.get(Review, review_id)
        if row is None:
            return
        row.stripe_session_id = session_id

    async def complete(
        self,
        review_id: str,
        report: Optional[Dict[str, Any]],
        readiness_score: Optional[int],
        correction_risk: Optional[str],
        confidence_score: Optional[str],
        errors: List[str],
        db: AsyncSession,
    ) -> None:
        row = await db.get(Review, review_id)
        if row is None:
            return
        row.status = ReviewStatus.COMPLETED.value
        row.report = report
        row.readiness_score = readiness_score
        row.correction_risk = correction_risk
        row.confidence_score = confidence_score
        row.errors = errors

    async def rescan(
        self, review_id: str, new_file_paths: List[str], new_status: str, db: AsyncSession
    ) -> None:
        row = await db.get(Review, review_id)
        if row is None:
            return
        # Archive current completed scan before clearing
        if row.status == ReviewStatus.COMPLETED.value and row.report is not None:
            history_entry: Dict[str, Any] = {
                "scan_number": row.rescan_count,
                "completed_at": row.updated_at.isoformat(),
                "readiness_score": row.readiness_score,
                "correction_risk": row.correction_risk,
                "confidence_score": row.confidence_score,
                "error_count": len(row.errors or []),
                "report": row.report,
            }
            history = list(row.scan_history or [])
            history.append(history_entry)
            row.scan_history = history
        row.file_paths = new_file_paths
        row.status = new_status
        row.report = None
        row.readiness_score = None
        row.correction_risk = None
        row.confidence_score = None
        row.errors = []
        row.rescan_count = (row.rescan_count or 0) + 1

    async def set_file_paths(
        self, review_id: str, file_paths: List[str], db: AsyncSession
    ) -> None:
        row = await db.get(Review, review_id)
        if row is None:
            return
        row.file_paths = file_paths

    async def fail(self, review_id: str, error: str, db: AsyncSession) -> None:
        row = await db.get(Review, review_id)
        if row is None:
            return
        row.status = ReviewStatus.FAILED.value
        row.errors = list(row.errors or []) + [error]

    async def set_outcome(
        self,
        review_id: str,
        submitted_to_city: bool,
        city_result: Optional[str],
        correction_cycles: Optional[int],
        submitted_at: Optional[str],
        issued_at: Optional[str],
        notes: Optional[str],
        db: AsyncSession,
    ) -> None:
        row = await db.get(Review, review_id)
        if row is None:
            return
        row.outcome_submitted_to_city = submitted_to_city
        row.outcome_city_result = city_result
        row.outcome_correction_cycles = correction_cycles
        row.outcome_submitted_at = submitted_at
        row.outcome_issued_at = issued_at
        row.outcome_notes = notes

    async def set_correction_letter(
        self, review_id: str, letter_path: str, db: AsyncSession
    ) -> None:
        row = await db.get(Review, review_id)
        if row is None:
            return
        row.correction_letter_path = letter_path

    async def list_by_user(
        self, user_id: str, db: AsyncSession
    ) -> List[ReviewRecord]:
        result = await db.execute(
            select(Review)
            .where(Review.user_id == user_id)
            .order_by(Review.created_at.desc())
        )
        rows = result.scalars().all()
        return [ReviewRecord(row) for row in rows]

    async def find_by_stripe_session(
        self, session_id: str, db: AsyncSession
    ) -> Optional[ReviewRecord]:
        result = await db.execute(
            select(Review).where(Review.stripe_session_id == session_id)
        )
        row = result.scalar_one_or_none()
        return ReviewRecord(row) if row else None


# Module-level singleton
review_store = ReviewStore()
