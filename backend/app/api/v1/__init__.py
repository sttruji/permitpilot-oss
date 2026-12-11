"""v1 API router — aggregates all route modules."""

from fastapi import APIRouter

from app.core.config import settings

from .auth import router as auth_router
from .jurisdictions import router as jurisdictions_router
from .outcomes import router as outcomes_router
from .payments import router as payments_router
from .reports import router as reports_router
from .reviews import router as reviews_router
from .subscriptions import router as subscriptions_router
from .uploads import router as uploads_router
from .onboarding import router as onboarding_router

v1_router = APIRouter(prefix="/api/v1")
v1_router.include_router(auth_router)
v1_router.include_router(jurisdictions_router)
v1_router.include_router(reviews_router)
v1_router.include_router(outcomes_router)
v1_router.include_router(reports_router)
v1_router.include_router(payments_router)
v1_router.include_router(subscriptions_router)
v1_router.include_router(uploads_router)
v1_router.include_router(onboarding_router)

# Beta, on by default since the 2026-09-03 launch. The import stays inside the
# guard: it is what makes ENABLE_PERMIT_BUILDER=false a real off switch rather
# than a 404 in front of code that still loaded — a broken builder module can
# be disabled in prod without a revert.
if settings.enable_permit_builder:
    from .builder import router as builder_router

    v1_router.include_router(builder_router)
