"""Pydantic request / response schemas for the PermitPilot API."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Annotated, Any, Dict, List, Optional

from pydantic import BaseModel, BeforeValidator, EmailStr, Field


def _as_utc_iso(value: Any) -> Any:
    """
    Render a timestamp as ISO-8601 UTC, with the Z that says so.

    These fields are typed `str`, so a datetime reached them through `str()` and
    came out as "2026-08-18 20:50:43.289224" — space separated, no offset. A
    browser parses that as LOCAL time, so a review created at 20:50 Central
    displayed as the next day while the session was still on the 25th. Both
    reviews and handoffs crossed midnight in a QA pass because of it.

    The storage is the reason it is naive: the columns are DateTime(timezone=
    True) and SQLite has no native timezone type, so what comes back has no
    tzinfo even though it was written as UTC. Naive is therefore ASSUMED UTC
    here, which is what every writer in this codebase actually does — see
    `_utcnow` on the models.
    """
    if isinstance(value, datetime):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    return value


#: A timestamp field that always leaves the API unambiguous.
UtcTimestamp = Annotated[str, BeforeValidator(_as_utc_iso)]
OptionalUtcTimestamp = Annotated[Optional[str], BeforeValidator(_as_utc_iso)]


# ── Auth ──────────────────────────────────────────────────────────────────────

class SignupRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=10, max_length=128)
    name: Optional[str] = Field(default=None, max_length=255)
    # Where this person came from, captured client-side. Optional and length-
    # capped: it is diagnostic only, arrives from an untrusted query string, and
    # must never be able to fail a signup. The frontend truncates rather than
    # sending something over-long, so a 422 here is impossible in practice.
    attribution: Optional[str] = Field(default=None, max_length=120)
    attribution_landing: Optional[str] = Field(default=None, max_length=255)


class SigninRequest(BaseModel):
    email: EmailStr
    password: str


class RefreshRequest(BaseModel):
    refresh_token: str


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int  # access token TTL in seconds


class UserResponse(BaseModel):
    id: str
    email: str
    name: Optional[str] = None
    is_verified: bool
    google_linked: bool
    subscription_tier: Optional[str] = None
    subscription_status: Optional[str] = None
    scans_remaining: int = 0
    # Saved jurisdiction preference; None until the user picks one.
    default_jurisdiction: Optional[str] = None


class UpdateProfileRequest(BaseModel):
    """
    Partial profile update. Every field is optional — omit a field to leave it
    unchanged. `default_jurisdiction` accepts any spelling the jurisdiction
    registry recognizes and is stored normalized; pass an empty string to clear
    the preference.
    """
    name: Optional[str] = Field(default=None, max_length=255)
    default_jurisdiction: Optional[str] = Field(default=None, max_length=50)


# ── Onboarding / complimentary scan ─────────────────────────────────────────

class OnboardingCompleteRequest(BaseModel):
    role: str = Field(min_length=2, max_length=50)
    packets_per_month: str = Field(min_length=1, max_length=30)
    permit_types: List[str] = Field(min_length=1, max_length=3)
    biggest_pain: str = Field(min_length=2, max_length=80)
    company_name: Optional[str] = Field(default=None, max_length=255)
    website: Optional[str] = Field(default=None, max_length=255)


class OnboardingStatusResponse(BaseModel):
    status: str  # pending | completed | skipped | ineligible
    is_verified: bool
    has_complimentary_credit: bool = False


# ── Review ────────────────────────────────────────────────────────────────────

class ReviewCreateResponse(BaseModel):
    review_id: str
    status: str
    checkout_url: Optional[str] = None
    message: str


class ScoreSummary(BaseModel):
    readiness_score: Optional[int] = None
    readiness_label: Optional[str] = None
    correction_risk: Optional[str] = None
    confidence: Optional[str] = None


class ReviewStatusResponse(BaseModel):
    review_id: str
    status: str
    permit_type: Optional[str] = None
    # Canonical slug ("san_jose" | "austin"). None on reviews created before
    # the Austin expansion; the UI renders those as San José.
    jurisdiction: Optional[str] = None
    address: Optional[str] = None
    scan_type: str = "light"
    rescan_count: int = 0
    created_at: UtcTimestamp
    updated_at: UtcTimestamp
    scores: Optional[ScoreSummary] = None
    error_count: int = 0
    has_outcome: bool = False
    city_result: Optional[str] = None
    report: Optional[Dict[str, Any]] = None


# ── Report ────────────────────────────────────────────────────────────────────

class ReportResponse(BaseModel):
    review_id: str
    status: str
    report: Optional[Dict[str, Any]] = None


# ── Payment ───────────────────────────────────────────────────────────────────

class CheckoutRequest(BaseModel):
    review_id: str


class CheckoutResponse(BaseModel):
    checkout_url: str
    session_id: str


# ── Subscription ─────────────────────────────────────────────────────────────

class SubscriptionCheckoutRequest(BaseModel):
    price_id: str


class SubscriptionStatusResponse(BaseModel):
    tier: Optional[str] = None
    status: Optional[str] = None
    scans_remaining: int = 0
    period_end: Optional[str] = None


# ── Scan History ─────────────────────────────────────────────────────────────

class ScanHistoryEntry(BaseModel):
    scan_number: int
    completed_at: UtcTimestamp
    readiness_score: Optional[int] = None
    # Sent so the client never has to re-derive the band from the number. It
    # cannot: only the backend knows a blocker caps it.
    readiness_label: Optional[str] = None
    correction_risk: Optional[str] = None
    confidence_score: Optional[str] = None
    error_count: int = 0


class ScanHistoryEntryWithReport(ScanHistoryEntry):
    report: Optional[Dict[str, Any]] = None


# ── Upload presigned ──────────────────────────────────────────────────────────

class PresignedUrlResponse(BaseModel):
    upload_url: str
    method: str
    fields: Dict[str, str] = {}
    file_key: str
    expires_in: int


# ── Outcomes ──────────────────────────────────────────────────────────────────

class OutcomeRequest(BaseModel):
    submitted_to_city: bool
    city_result: Optional[str] = None   # 'accepted'|'corrections_required'|'pending'|'rejected'
    correction_cycles: Optional[int] = None
    submitted_at: OptionalUtcTimestamp = None
    issued_at: OptionalUtcTimestamp = None
    notes: Optional[str] = Field(default=None, max_length=2000)


class OutcomeResponse(BaseModel):
    review_id: str
    submitted_to_city: Optional[bool] = None
    city_result: Optional[str] = None
    correction_cycles: Optional[int] = None
    submitted_at: OptionalUtcTimestamp = None
    issued_at: OptionalUtcTimestamp = None
    notes: Optional[str] = None
    correction_letter_path: Optional[str] = None
    has_outcome: bool = False


# ── Email verification / password reset ──────────────────────────────────────

class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str
    password: str = Field(min_length=10, max_length=128)


class OutcomeExportEntry(BaseModel):
    review_id: str
    user_id: Optional[str]
    permit_type: Optional[str]
    address: Optional[str]
    scan_type: str
    readiness_score: Optional[int]
    correction_risk: Optional[str]
    confidence_score: Optional[str]
    rescan_count: int
    submitted_to_city: Optional[bool]
    city_result: Optional[str]
    correction_cycles: Optional[int]
    submitted_at: OptionalUtcTimestamp
    issued_at: OptionalUtcTimestamp
    has_correction_letter: bool
    created_at: UtcTimestamp
