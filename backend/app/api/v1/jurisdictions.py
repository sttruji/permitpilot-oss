"""
GET /api/v1/jurisdictions — the markets PermitPilot reviews, and what each
one costs and covers.

The frontend drives its jurisdiction selector, permit-type dropdown, and scan
price labels off this one response instead of hard-coding three parallel lists
that drift apart. Adding a market to `agents/jurisdictions.py` plus a handful
of WorkflowSpecs makes it appear in the UI with no frontend change.

Public (no auth): the landing page advertises coverage and pricing before
sign-up.

NOTE: no `from __future__ import annotations` here — it breaks FastAPI route
registration on modules that declare Pydantic models.
"""

import logging
from typing import List

from fastapi import APIRouter, Request

from ...agents.jurisdictions import iter_jurisdictions
from ...agents.workflows import display_name_for, supported_permit_types
from ...core.rate_limit import limiter
from ...services.pricing import pricing_for

log = logging.getLogger(__name__)
router = APIRouter(prefix="/jurisdictions", tags=["jurisdictions"])

from pydantic import BaseModel  # noqa: E402  (kept below the router for clarity)


class PermitTypeOption(BaseModel):
    value: str
    label: str


class JurisdictionOption(BaseModel):
    slug: str
    display_name: str
    state: str
    permit_portal: str
    code_basis: str
    electric_utility: str
    light_scan_cents: int
    deep_scan_cents: int
    permit_types: List[PermitTypeOption]


@router.get("", response_model=List[JurisdictionOption])
@limiter.limit("60/minute")
async def list_jurisdictions(request: Request) -> List[JurisdictionOption]:
    """
    Every supported jurisdiction with its permit types and scan pricing.

    `permit_types` is derived from the workflow registry, so a type only
    appears for a city where a checklist and policy corpus actually exist.
    That's what keeps the UI from offering, say, a JADU review in Austin — a
    permit class the HOME amendments abolished.
    """
    options: List[JurisdictionOption] = []
    for spec in iter_jurisdictions():
        pricing = pricing_for(spec.slug)
        types = [
            PermitTypeOption(
                value=pt,
                label=display_name_for(spec.slug, pt) or pt.replace("_", " ").title(),
            )
            for pt in supported_permit_types(spec.slug)
        ]
        options.append(
            JurisdictionOption(
                slug=spec.slug,
                display_name=spec.display_name,
                state=spec.state,
                permit_portal=spec.permit_portal,
                code_basis=spec.code_basis,
                electric_utility=spec.electric_utility,
                light_scan_cents=pricing.light_cents,
                deep_scan_cents=pricing.deep_cents,
                permit_types=types,
            )
        )
    return options
