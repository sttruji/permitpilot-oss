"""Optional research onboarding that grants one complimentary scan credit."""

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from ...core.deps import get_current_user
from ...core.rate_limit import limiter
from ...db.session import get_db
from ...models.user import User
from ...schemas import (
    OnboardingCompleteRequest,
    OnboardingStatusResponse,
)
from ...services.scan_credit_service import (
    complete_onboarding,
    onboarding_status,
    skip_onboarding,
)

router = APIRouter(prefix="/onboarding", tags=["onboarding"])

_ROLES = {
    "designer_drafter",
    "general_contractor",
    "permit_expediter",
    "architect",
    "solar_electrical_contractor",
    "homeowner",
    "other",
}
_VOLUMES = {"0", "1_2", "3_5", "6_10", "11_plus"}
_PERMIT_TYPES = {
    "adu",
    "solar_storage",
    "kitchen_bath",
    "decks",
    "garage_conversion",
    "electrical_panel_upgrade",
    "addition",
}
_PAINS = {
    "missing_forms",
    "plan_coordination",
    "zoning_code",
    "corrections_resubmittals",
    "client_handoff",
    "other",
}


def _validate_answers(body: OnboardingCompleteRequest) -> None:
    if body.role not in _ROLES:
        raise HTTPException(status_code=422, detail="Invalid role selection.")
    if body.packets_per_month not in _VOLUMES:
        raise HTTPException(status_code=422, detail="Invalid packet-volume selection.")
    if body.biggest_pain not in _PAINS:
        raise HTTPException(status_code=422, detail="Invalid pain-point selection.")
    if any(permit_type not in _PERMIT_TYPES for permit_type in body.permit_types):
        raise HTTPException(status_code=422, detail="Invalid permit-type selection.")
    if len(set(body.permit_types)) != len(body.permit_types):
        raise HTTPException(status_code=422, detail="Choose each permit type only once.")


@router.get("/status", response_model=OnboardingStatusResponse)
@limiter.limit("30/minute")
async def get_onboarding_status(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> OnboardingStatusResponse:
    status, has_credit = await onboarding_status(current_user.id, db)
    return OnboardingStatusResponse(
        status=status,
        is_verified=current_user.is_verified,
        has_complimentary_credit=has_credit,
    )


@router.post("/complete", response_model=OnboardingStatusResponse)
@limiter.limit("10/hour")
async def complete_onboarding_questions(
    request: Request,
    body: OnboardingCompleteRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> OnboardingStatusResponse:
    if not current_user.is_verified:
        raise HTTPException(status_code=403, detail="Verify your email before claiming the complimentary scan.")
    _validate_answers(body)
    status, has_credit = await complete_onboarding(
        user_id=current_user.id,
        verified_email=current_user.email,
        role=body.role,
        packets_per_month=body.packets_per_month,
        permit_types=body.permit_types,
        biggest_pain=body.biggest_pain,
        company_name=body.company_name.strip() if body.company_name else None,
        website=body.website.strip() if body.website else None,
        db=db,
    )
    return OnboardingStatusResponse(
        status=status,
        is_verified=True,
        has_complimentary_credit=has_credit,
    )


@router.post("/skip", response_model=OnboardingStatusResponse)
@limiter.limit("10/hour")
async def skip_onboarding_questions(
    request: Request,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db),
) -> OnboardingStatusResponse:
    if not current_user.is_verified:
        raise HTTPException(status_code=403, detail="Verify your email before continuing.")
    status = await skip_onboarding(current_user.id, db)
    return OnboardingStatusResponse(status=status, is_verified=True, has_complimentary_credit=False)
