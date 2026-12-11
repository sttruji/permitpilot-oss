"""
AI-assisted permit builder API — BETA, authenticated, on by default.

Mounted when `settings.enable_permit_builder` is true, which since the
2026-09-03 launch is the default. Austin and NYC only — `require_offered_pair`
at the create route is the product gate, distinct from the rules gate under it.

This file's history is worth keeping. It shipped unauthenticated, with no
ownership check on a project id, and said so in this docstring: a data leak
with a REST interface, which is why the flag existed and defaulted off. Both
holes are closed:

  auth       `router` carries `dependencies=[Depends(get_current_user)]`, so
             every route needs a session — including /capabilities, /catalog
             and /options, which are the frontend's feature probe.
  ownership  `_loaded` resolves the caller's role and separates "no access"
             (404, because a twelve-hex id existing is itself a disclosure)
             from "not enough access" (403).

`accepted_by` is still a string somebody typed. It is no longer only that:
`save_draft(..., accepted_by_user_id=user.id)` binds the typed name to the
authenticated session that submitted it, so the label now has a signature
behind it even though the label itself stays free text.

NOTE — no `from __future__ import annotations` in this file. It defines Pydantic
models used as FastAPI route annotations, and the postponed-evaluation import
breaks route registration when FastAPI tries to resolve them.
"""

import asyncio
import logging
import json
from typing import Any, Dict, List, Optional

from fastapi import (
    APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile,
)
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.jurisdictions import AUSTIN
from app.agents.risk_scoring import readiness_label
from app.builder.conversation import opening_message, respond
from app.builder.drafts import (
    CAPABILITIES,
    Draft,
    DraftStatus,
    NotDraftable,
    accept_draft,
    draft_slot,
    handoff_items,
    reject_draft,
)
from app.builder.defects import (
    CONTROLS,
    DEFECTS,
    DefectManifest,
    GradedFinding,
    grade_the_grader,
)
from app.builder.handoff import render_handoff
from app.builder.jurisdictions import (
    UnsupportedJurisdiction,
    UnsupportedPermitType,
    builder_options,
    require_offered_pair,
)
from app.builder import repository
from app.builder.render import render_packet
from app.builder.sheets import render_accepted_drafts
from app.core.deps import get_current_user
from app.core.email import (
    send_project_invite_email,
    send_slot_assignment_email,
    send_slot_completed_email,
)
from app.core.storage import (
    UploadValidationError,
    read_upload_capped,
    save_upload,
    validate_pdf_bytes,
)
from app.core.config import settings
from app.builder.slots import SlotState
from app.db import get_db
# Imported rather than reimplemented. Price lookup, jurisdiction fallback and
# the Stripe error handling all live in one place; a second copy here is the
# shape of bug this codebase has already paid for twice.
from app.api.v1.reviews import _create_stripe_session
from app.services.review_store import ReviewStatus, review_store
from app.services.scan_billing import NoScansRemaining, settle_scan
from app.workers.tasks import run_pipeline
from app.models.builder import BuilderProject as BuilderProjectRow, utc_iso
from app.models.review import Review
from app.models.user import User
from sqlalchemy import select


# Projects and drafts are persisted (app/builder/repository.py). They used to
# live in a process-local dict, which lost every accepted draft on reload — and
# an accepted draft carries a person's name, which is the one thing here that
# most obviously must survive a restart.
#
# `_loaded` is a helper, not a cache: it resolves a project_id to its rehydrated
# project + drafts, or raises 404. Nothing is memoised, because two workers
# holding divergent copies of the same project is exactly the failure the
# database was introduced to end.


async def _loaded(
    db: AsyncSession, project_id: str, user: User, *, need_write: bool = False
) -> repository.LoadResult:
    """
    Load a project the caller may see, enforcing the role the route needs.

    Two different failures, two different codes, and the distinction is load
    bearing:

      404  no access at all. A 403 here would confirm the id exists, and these
           ids are twelve hex characters — short enough that confirming
           existence is a real disclosure. "Not found" and "not shared with
           you" have to be indistinguishable from outside.

      403  access, but not enough of it. A viewer already knows the project
           exists — they can read it — so refusing their write leaks nothing
           and telling them plainly is just correct.
    """
    result = await repository.load_project(
        db, project_id, caller=repository.Caller.from_user(user)
    )
    if result is None:
        raise HTTPException(status_code=404, detail="No such project")
    if need_write and not repository.Role.can_write(result.role):
        raise HTTPException(
            status_code=403,
            detail=(
                "You have view-only access to this project. Ask the owner for "
                "collaborator access to change it."
            ),
        )
    return result


async def _decorated(
    db: AsyncSession,
    payload: Dict[str, Any],
    result: repository.LoadResult,
    assignments: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    `_decorate` plus the attached documents, which need a query.

    Every project payload carries `documents` for the same reason it carries
    `your_role`: a field present on one route and absent on another makes a
    freshly-created project and a reloaded one different shapes, and the UI
    renders whichever it happens to have.
    """
    payload = _decorate(payload, result, assignments)
    payload["documents"] = await repository.list_documents(db, result.project.id)
    return payload


def _decorate(
    payload: Dict[str, Any],
    result: repository.LoadResult,
    assignments: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Attach the fields every project payload should carry.

    `your_role` and `assignments` used to be added only by the GET route, so a
    freshly-created project and a reloaded one were different shapes — and the
    UI, which keys its upload and assign controls off `your_role`, silently
    rendered a read-only project until you refreshed. One decorator, applied
    everywhere a project goes out.
    """
    payload["your_role"] = result.role
    payload["assignments"] = assignments if assignments is not None else {}
    return _with_checklist_notes(payload, result)


def _with_checklist_notes(payload: Dict[str, Any], result: repository.LoadResult) -> Dict[str, Any]:
    """
    Surface a checklist change rather than letting it move numbers silently.

    A project saved before the 2026-08-17 floor-plan split reloads against a
    checklist that has two slots where it stored one. That legitimately drops
    its completeness, and a user watching the number fall deserves to know why.
    """
    if result.checklist_moved:
        payload["checklist_changed"] = {
            "orphaned_states": list(result.orphaned_states),
            "unattachable_drafts": list(result.unattachable_drafts),
        }
    return payload


# Auth is declared at the ROUTER, not only on each handler. Routes that need
# the user object still depend on it individually — but a new route added later
# is authenticated whether or not its author remembered, which is the failure
# this codebase keeps hitting: a protection that exists only where somebody put
# it. `/capabilities` and `/catalog` carry no user data, and are gated anyway so
# there is no "which routes did I cover" question to get wrong.
_MAX_BYTES = settings.max_upload_mb * 1024 * 1024

log = logging.getLogger(__name__)

router = APIRouter(
    prefix="/builder",
    tags=["builder"],
    dependencies=[Depends(get_current_user)],
)


class CreateProjectRequest(BaseModel):
    jurisdiction: str = Field(default=AUSTIN)
    permit_type: str = Field(default="addition")


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)


class ChatResponse(BaseModel):
    reply: str
    project: Dict[str, Any]


class RenderRequest(BaseModel):
    """
    Render a project to a PDF packet with a sealed answer key.

    `defect_ids` and `control_ids` name entries from `/builder/catalog`. An
    empty list on both renders the packet as the project actually stands, which
    is the control arm of a matched pair.
    """

    defect_ids: List[str] = Field(default_factory=list)
    control_ids: List[str] = Field(default_factory=list)
    name: Optional[str] = None


class GradeRequest(BaseModel):
    """
    Score a scan run against a packet's answer key.

    `findings` is the grader's output flattened to text — this endpoint does
    not care which agent produced them, only whether they name the defects the
    manifest says are present.
    """

    packet_id: str
    jurisdiction: str = Field(default=AUSTIN)
    permit_type: str = Field(default="addition")
    defect_ids: List[str] = Field(default_factory=list)
    control_ids: List[str] = Field(default_factory=list)
    findings: List[str] = Field(default_factory=list)
    finding_slot_ids: List[str] = Field(default_factory=list)


class AcceptDraftRequest(BaseModel):
    """
    Accept a drafted sheet on behalf of a named person.

    `accepted_by` is required and validated non-empty at the model AND in
    `drafts.accept_draft`. Belt and braces on purpose: the entire safety
    property of this feature is that a generated sheet cannot become part of a
    submittal without a human putting their name on it, and a default value
    here would quietly dissolve that.
    """

    accepted_by: str = Field(min_length=1, max_length=200)


class RejectDraftRequest(BaseModel):
    reason: str = Field(default="", max_length=500)


class AssignRequest(BaseModel):
    """Put one sheet on one person. They must already have access."""

    email: str = Field(min_length=3, max_length=255)
    note: str = Field(default="", max_length=500)


class SubmitForReviewRequest(BaseModel):
    """Hand the assembled packet to the scan pipeline."""

    scan_type: str = Field(default="light", pattern="^(light|deep)$")


class ShareRequest(BaseModel):
    """
    Grant access by email.

    `role` is constrained to what an owner may hand out. There is no "owner"
    value: a project has exactly one, and transferring it is a different
    operation with different consequences than sharing.
    """

    email: str = Field(min_length=3, max_length=255)
    role: str = Field(default="viewer", pattern="^(viewer|collaborator)$")


@router.get("/capabilities")
def capabilities() -> Dict[str, Any]:
    """
    What the builder drafts, what it refuses, and who produces the rest.

    The refusal half is the useful half — it is the consultant handoff list,
    and it is what the UI shows next to every sheet the builder will not draw.
    """
    return {
        "capabilities": [
            {
                "slot_id": c.slot_id,
                "producer": c.producer.value,
                "draftable": c.draftable,
                "requires_seal": c.requires_seal,
                "rationale": c.rationale,
                "needs_from_you": list(c.needs_from_you),
            }
            for c in CAPABILITIES.values()
        ]
    }


@router.get("/catalog")
def catalog() -> Dict[str, Any]:
    """
    The defect and control catalog — the answer keys available for generation.

    Exposed so the tuning harness can enumerate what it can inject without
    importing the backend package.
    """
    return {
        "defects": [
            {
                "id": d.id,
                "kind": d.kind.value,
                "name": d.name,
                "mutation": d.mutation,
                "consequence": d.consequence,
                "severity": d.severity,
                "source": d.source,
                "expected_slot_ids": list(d.expected_slot_ids),
            }
            for d in DEFECTS
        ],
        "controls": [
            {
                "id": c.id,
                "name": c.name,
                "behavior": c.behavior,
                "trap": c.trap,
                "source": c.source,
            }
            for c in CONTROLS
        ],
    }


@router.get("/options")
def options() -> Dict[str, Any]:
    """
    The cities and permit types the builder can actually serve.

    The frontend must read this rather than carry its own list. The naive cross
    product is 12 permit types x 4 cities = 48, of which 16 are real; the other
    32 used to resolve to that city's ADU checklist and would have offered a
    homeowner an ADU document list under their own city's name.

    Derived from `builder_permit_types()`, which is the same gate
    `create_project` enforces — so the selector cannot offer a pair that
    creation would reject, and adding a city to the registry adds it here with
    no frontend change.
    """
    return {"options": [dict(o) for o in builder_options()]}


@router.get("/projects")
async def list_projects(
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Every project the caller can open, newest activity first.

    This is what makes the builder resumable in practice. Projects have been
    persisted since 2026-08-18 and `?project=<id>` has always reopened one —
    but nothing listed them, so the only way back into your own work was a URL
    you had to have kept. A saved project nobody can find is not saved.

    Shared projects are included and flagged, because an engineer invited to
    one sheet needs a way back to it too, and their invite email is the same
    "URL you had to keep" problem one step removed.
    """
    summaries = await repository.list_project_summaries(
        db, repository.Caller.from_user(user)
    )
    return {"projects": summaries}


class RenameProjectRequest(BaseModel):
    #: Empty string clears it, which is a real choice — the project falls back
    #: to its site address. `None` would be ambiguous with "field omitted".
    name: str = Field(default="", max_length=200)


@router.put("/projects/{project_id}/name")
async def rename_project(
    project_id: str,
    payload: RenameProjectRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Name a project, or clear the name to fall back to the site address.

    Write access, not ownership. A collaborator is already trusted to change
    the packet's contents; refusing them the label would be a strange place to
    draw the line.
    """
    result = await _loaded(db, project_id, user, need_write=True)
    result.project.name = payload.name.strip() or None
    await repository.save_project(db, result.project)
    assignments = await repository.list_assignments(db, project_id)
    return await _decorated(db, result.project.to_payload(), result, assignments)


@router.post("/projects")
async def create_project(
    payload: CreateProjectRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    try:
        # The launch gate, checked here rather than inside `build_slots`. Which
        # cities have correct rules and which cities we are open in are two
        # different facts; `require_offered_pair` is the second one, and it is
        # asked at the boundary so the first stays testable across all four.
        require_offered_pair(payload.jurisdiction, payload.permit_type)
        project = await repository.create_project(
            db, payload.jurisdiction, payload.permit_type, user_id=user.id
        )
    except (UnsupportedJurisdiction, UnsupportedPermitType) as exc:
        # 400, not 404: the pair is well-formed and simply not offered, and the
        # message names what IS offered there. This is the branch that used to
        # be unreachable — the ADU fallback made every pair resolve, so the
        # FileNotFoundError guard below never fired and a bad pair produced a
        # confident, wrong document list instead of an error.
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        # No checklist for this pair. Say so plainly rather than returning an
        # empty slot list, which would read as "this permit needs nothing."
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    reply = opening_message(project)
    # The opening message is part of the transcript, so it has to land before
    # the response does — otherwise a reload shows a project whose first turn
    # never happened.
    await repository.save_project(db, project)
    payload = project.to_payload()
    payload["your_role"] = repository.Role.OWNER
    payload["assignments"] = {}
    return {"reply": reply, "project": payload}


@router.get("/projects/{project_id}")
async def get_project(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    result = await _loaded(db, project_id, user)
    return await _decorated(
        db,
        result.project.to_payload(),
        result,
        await repository.list_assignments(db, project_id),
    )


@router.post("/projects/{project_id}/chat", response_model=ChatResponse)
async def chat(
    project_id: str,
    payload: ChatRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> ChatResponse:
    result = await _loaded(db, project_id, user, need_write=True)
    reply = respond(result.project, payload.message)
    await repository.save_project(db, result.project)
    return ChatResponse(
        reply=reply,
        project=await _decorated(
            db,
            result.project.to_payload(), result,
            await repository.list_assignments(db, project_id),
        ),
    )


@router.post("/projects/{project_id}/draft/{slot_id}")
async def draft(
    project_id: str,
    slot_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Draft one sheet, or explain who produces it instead.

    A refusal returns 422 with the producer and what they need from you — not
    an error the UI should swallow, but content it should render. "We can't
    draw your foundation plan" is useless; "this needs a Texas PE's seal and
    here is what they need from you" is the handoff.
    """
    result = await _loaded(db, project_id, user, need_write=True)
    project = result.project

    try:
        produced = draft_slot(project, slot_id)
    except NotDraftable as exc:
        c = exc.capability
        raise HTTPException(
            status_code=422,
            detail={
                "reason": "not_draftable",
                "slot_id": c.slot_id,
                "producer": c.producer.value,
                "requires_seal": c.requires_seal,
                "rationale": c.rationale,
                "needs_from_you": list(c.needs_from_you),
            },
        ) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    # Both writes, in order. The slot moved to DRAFTED in `draft_slot`, so a
    # crash between these would leave a project claiming a draft that has no row.
    try:
        await repository.save_draft(db, project_id, produced)
    except ValueError as exc:
        # Re-drafting over an accepted draft. Refused rather than silently
        # replacing a record that carries somebody's name.
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    await repository.save_project(db, project)
    return {
        "draft": produced.to_payload(),
        "project": await _decorated(
            db,
            project.to_payload(), result,
            await repository.list_assignments(db, project_id),
        ),
    }


@router.post("/projects/{project_id}/draft/{slot_id}/accept")
async def accept(
    project_id: str,
    slot_id: str,
    payload: AcceptDraftRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    result = await _loaded(db, project_id, user, need_write=True)
    produced = result.drafts.get(slot_id)
    if produced is None:
        raise HTTPException(status_code=404, detail="No draft for that slot")

    try:
        accept_draft(result.project, produced, payload.accepted_by)
    except NotDraftable as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # The acceptance is the whole point of persisting any of this — a named
    # human taking responsibility for a generated sheet. It lands first.
    await repository.save_draft(
        db, project_id, produced, accepted_by_user_id=user.id
    )
    await repository.save_project(db, result.project)
    return {
        "draft": produced.to_payload(),
        "project": await _decorated(
            db,
            result.project.to_payload(), result,
            await repository.list_assignments(db, project_id),
        ),
    }


@router.post("/projects/{project_id}/draft/{slot_id}/reject")
async def reject(
    project_id: str,
    slot_id: str,
    payload: RejectDraftRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    result = await _loaded(db, project_id, user, need_write=True)
    produced = result.drafts.get(slot_id)
    if produced is None:
        raise HTTPException(status_code=404, detail="No draft for that slot")

    reject_draft(result.project, produced, payload.reason)
    # The row goes, rather than being kept as a rejected tombstone. A discarded
    # proposal is not an audit record — nobody signed it — and leaving it would
    # block the next draft on the unique (project_id, slot_id) constraint.
    await repository.delete_draft(db, project_id, slot_id)
    await repository.save_project(db, result.project)
    return {
        "draft": produced.to_payload(),
        "project": await _decorated(
            db,
            result.project.to_payload(), result,
            await repository.list_assignments(db, project_id),
        ),
    }


@router.post("/projects/{project_id}/handoff")
async def handoff(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Render the separate file you send to your engineer / designer / arborist.

    Letter portrait rather than a plan sheet, and containing no drawings — see
    `handoff.py` for why both of those are deliberate.
    """
    result = await _loaded(db, project_id, user)
    project = result.project
    drafts = list(result.drafts.values())
    assignments = await repository.list_assignments(db, project_id)
    path = render_handoff(project, drafts, assignments=assignments)
    items = handoff_items(project)
    return {
        "path": str(path),
        "outstanding_items": len(items),
        "sealed_items": sum(1 for i in items if i.requires_seal),
        "items": [
            {
                "slot_id": i.slot_id,
                "name": i.name,
                "producer": i.producer.value,
                "requires_seal": i.requires_seal,
                "needs_from_you": list(i.needs_from_you),
                "assignee_email": assignments.get(i.slot_id, {}).get("assignee_email"),
            }
            for i in items
        ],
        "drafts_included": len(drafts),
    }


@router.get("/projects/{project_id}/handoff/file")
async def handoff_file(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> FileResponse:
    """
    Download the handoff PDF.

    The UI used to print the server-side PATH — "data/handoffs/handoff_x.pdf" —
    on the reasoning, recorded in a comment there, that "these routes are
    unauthenticated and dev-only; serving a file over them would be the wrong
    thing to do". That was true once and is not now: every builder route takes
    `get_current_user` and `_loaded` enforces ownership.

    Meanwhile the effect on a real user was that the builder's headline output,
    the file you send your engineer, could not be obtained. A tester clicked
    Handoff, got a path they could not open, and reported that no handoff file
    was created.

    Rendered on demand rather than read off disk: the project changes, and a
    stale PDF from an earlier click is worse than a slower request. The path is
    built from the loaded project's own id, never from the URL string, so there
    is nothing to traverse with.
    """
    result = await _loaded(db, project_id, user)
    drafts = list(result.drafts.values())
    assignments = await repository.list_assignments(db, project_id)
    path = render_handoff(result.project, drafts, assignments=assignments)
    if not path.exists():
        raise HTTPException(status_code=500, detail="Handoff file could not be written.")
    return FileResponse(
        path,
        media_type="application/pdf",
        filename=f"{result.project.display_name} — handoff.pdf",
    )


@router.get("/projects/{project_id}/shares")
async def list_shares(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """Who has access. Visible to anyone who can see the project."""
    result = await _loaded(db, project_id, user)
    shares = await repository.list_shares(db, project_id)
    return {
        "your_role": result.role,
        "can_share": repository.Role.can_share(result.role),
        "shares": [
            {
                "email": sh.invited_email,
                "role": sh.role,
                "created_at": utc_iso(sh.created_at),
                "opened": sh.first_accessed_at is not None,
                "expires_at": (
                    utc_iso(sh.expires_at)
                    if sh.expires_at and sh.first_accessed_at is None
                    else None
                ),
            }
            for sh in shares
        ],
    }


@router.post("/projects/{project_id}/shares")
async def create_share(
    project_id: str,
    payload: ShareRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Share the project with someone.

    Owner-only, checked here AND in the repository. The duplicate is deliberate:
    this layer produces the good error message, that layer is the one that still
    holds if a future caller forgets to come through here.
    """
    result = await _loaded(db, project_id, user)
    if not repository.Role.can_share(result.role):
        raise HTTPException(
            status_code=403, detail="Only the project owner can share it."
        )
    try:
        share = await repository.share_project(
            db, project_id,
            email=payload.email,
            role=payload.role,
            invited_by=repository.Caller.from_user(user),
        )
    except repository.ShareError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    # Does the invitee already have a verified account? Decides one paragraph
    # of the email — telling somebody who is already verified to go verify is
    # noise that makes the real instruction easier to ignore next time.
    invitee = (
        await db.execute(select(User).where(User.email == share.invited_email))
    ).scalar_one_or_none()
    needs_verification = invitee is None or not invitee.is_verified

    sent = await send_project_invite_email(
        to=share.invited_email,
        project_id=project_id,
        project_address=result.project.facts.get("address"),
        permit_label="Austin, TX — residential addition & alteration",
        role=share.role,
        shared_by=(user.name or user.email),
        recipient_needs_verification=needs_verification,
    )

    # The grant is recorded whether or not the mail went out — the share is
    # valid, and failing the request would be a lie about what happened. But it
    # is NOT reported as if it worked: the sender is the one person who can fix
    # a failed invite, by messaging them directly, and only if they are told.
    if sent:
        note = (
            "Invite emailed."
            + (
                f" They must verify {share.invited_email} before the project "
                f"appears for them."
                if needs_verification
                else ""
            )
        )
    else:
        note = (
            "Access granted, but the invite email could not be sent — tell them "
            "yourself. They need an account on this address"
            + (", with the address verified" if needs_verification else "")
            + ", then the project appears in their builder."
        )

    return {
        "email": share.invited_email,
        "role": share.role,
        "invite_sent": sent,
        "needs_verification": needs_verification,
        "note": note,
    }


@router.delete("/projects/{project_id}/shares/{email}")
async def delete_share(
    project_id: str,
    email: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    result = await _loaded(db, project_id, user)
    if not repository.Role.can_share(result.role):
        raise HTTPException(
            status_code=403, detail="Only the project owner can revoke access."
        )
    try:
        removed = await repository.revoke_share(
            db, project_id, email=email,
            revoked_by=repository.Caller.from_user(user),
        )
    except repository.ShareError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not removed:
        raise HTTPException(status_code=404, detail="No active share for that address")
    return {"revoked": email.strip().lower()}


@router.put("/projects/{project_id}/slots/{slot_id}/assignment")
async def assign_slot(
    project_id: str,
    slot_id: str,
    payload: AssignRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """Assign one sheet to somebody who already has access."""
    result = await _loaded(db, project_id, user)
    if not repository.Role.can_share(result.role):
        raise HTTPException(
            status_code=403, detail="Only the project owner can assign work."
        )
    if slot_id not in {sl.id for sl in result.project.slots}:
        raise HTTPException(status_code=404, detail="No such slot on this project")
    try:
        row = await repository.assign_slot(
            db, project_id, slot_id,
            email=payload.email, note=payload.note,
            assigned_by=repository.Caller.from_user(user),
        )
    except repository.ShareError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    slot = next(sl for sl in result.project.slots if sl.id == slot_id)
    capability = CAPABILITIES.get(slot_id)
    sent = await send_slot_assignment_email(
        to=row.assignee_email,
        project_id=project_id,
        project_address=result.project.facts.get("address"),
        slot_name=slot.name,
        note=row.note or "",
        assigned_by=(user.name or user.email),
        requires_seal=bool(capability and capability.requires_seal),
    )
    return {
        "slot_id": slot_id,
        "assignee_email": row.assignee_email,
        "note": row.note or "",
        "notified": sent,
        # Same rule as the share invite: a grant that could not be announced is
        # not reported as if it were. The assigner is the only person who can
        # repair it, and only if they are told.
        "note_to_owner": (
            "They have been emailed."
            if sent
            else "Assigned, but the email could not be sent — tell them yourself."
        ),
    }


@router.delete("/projects/{project_id}/slots/{slot_id}/assignment")
async def unassign_slot(
    project_id: str,
    slot_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    result = await _loaded(db, project_id, user)
    if not repository.Role.can_share(result.role):
        raise HTTPException(
            status_code=403, detail="Only the project owner can assign work."
        )
    try:
        removed = await repository.unassign_slot(
            db, project_id, slot_id,
            requested_by=repository.Caller.from_user(user),
        )
    except repository.ShareError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not removed:
        raise HTTPException(status_code=404, detail="That slot is not assigned")
    return {"slot_id": slot_id, "assignee_email": None}


async def _write_suggestions(project_id: str, path: str, filename: str) -> None:
    """
    Classify an uploaded document and record what it looks like it covers.

    Runs AFTER the response. One model call per page, so doing it inline would
    make a plan-set upload sit for several seconds with no explanation — and a
    suggestion arriving a moment later is exactly as useful, because it is an
    offer waiting for a person either way.

    Opens its own session: this runs after the request's `get_db` has been torn
    down, which is the shape of bug that made a background task read a row its
    own request had not committed yet.

    Everything it writes is `suggested`. Nothing here satisfies a requirement.
    """
    from app.builder.classify import suggest_associations
    from app.db.session import AsyncSessionLocal
    from app.models.builder import ASSOCIATION_SUGGESTED

    try:
        async with AsyncSessionLocal() as db:
            loaded = await repository.load_project(db, project_id)
            if loaded is None:
                return
            documents = await repository.list_documents(db, project_id)
            mine = next(
                (d for d in documents
                 if repository.document_id(path) == d["document_id"]),
                None,
            )
            already = set(mine["dismissed"]) if mine else set()
            already |= {a["slot_id"] for a in (mine["satisfies"] if mine else [])}

            suggestions = await asyncio.to_thread(
                suggest_associations,
                path,
                {sl.id for sl in loaded.project.slots},
                already=already,
                filename=filename,
            )
            for suggestion in suggestions:
                await repository.attach_slot_file(
                    db, project_id, suggestion.slot_id,
                    filename=filename, path=path,
                    size_bytes=mine["size_bytes"] if mine else 0,
                    uploaded_by=repository.Caller(user_id=None, email=""),
                    source=ASSOCIATION_SUGGESTED,
                )
            if suggestions:
                log.info(
                    "[builder] %s suggested %d association(s) for %s",
                    project_id, len(suggestions), filename,
                )
    except Exception as exc:
        # A classifier that cannot read a PDF must not break an upload that
        # already succeeded. The file is attached and the person can say what
        # it covers, which is the behaviour that predates this.
        log.warning("[builder] suggestion pass failed for %s: %s", filename, exc)


@router.post("/projects/{project_id}/slots/{slot_id}/file")
async def upload_slot_file(
    project_id: str,
    slot_id: str,
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    also_satisfies: str = Form(""),
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Attach the finished document, which is also how an assignment is completed.

    `also_satisfies` is a comma-separated list of other slot ids this same file
    covers. One physical sheet routinely covers several requirements — a small
    residential set puts site plan, floor plans and a foundation detail on one
    page — and crediting only the slot the upload was addressed to left the
    other requirements outstanding, the progress bar wrong, and the handoff
    asking an engineer for sheets already in the packet.

    A form field rather than JSON because the upload is multipart. Every slot
    named here is the uploader's own claim, so all of them satisfy; nothing on
    this route produces a suggestion.

    Permission is write access OR being the assignee. The second half is the
    point of assignment: you share view-only with an engineer and give them one
    sheet, and they must be able to hand it back without being granted edit
    rights over the whole project.
    """
    result = await _loaded(db, project_id, user)
    slot = next((sl for sl in result.project.slots if sl.id == slot_id), None)
    if slot is None:
        raise HTTPException(status_code=404, detail="No such slot on this project")

    assignments = await repository.list_assignments(db, project_id)
    caller = repository.Caller.from_user(user)
    if not repository.may_deliver_slot(result.role, slot_id, assignments, caller):
        raise HTTPException(
            status_code=403,
            detail=(
                "You have view-only access and this sheet is not assigned to "
                "you. Ask the owner for collaborator access, or to assign it."
            ),
        )

    try:
        data = await read_upload_capped(file, _MAX_BYTES)
        safe_name = validate_pdf_bytes(data, file.filename, _MAX_BYTES)
    except UploadValidationError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc

    # Stored under the project id in the same tree the review pipeline reads,
    # so handing this packet to a scan copies nothing.
    saved = save_upload(project_id, safe_name, data)

    extra = [s.strip() for s in (also_satisfies or "").split(",") if s.strip()]
    known = {sl.id for sl in result.project.slots}
    unknown = [s for s in extra if s not in known]
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=f"Not requirements on this project: {', '.join(sorted(unknown))}",
        )

    for target in dict.fromkeys([slot_id, *extra]):
        await repository.attach_slot_file(
            db, project_id, target,
            filename=safe_name, path=str(saved), size_bytes=len(data),
            uploaded_by=caller,
        )
        covered = next((sl for sl in result.project.slots if sl.id == target), None)
        if covered is not None:
            covered.state = SlotState.PROVIDED
            covered.content = safe_name
            covered.rationale = f"Delivered by {user.email}."
    await repository.save_project(db, result.project)

    # Propose the other requirements this sheet covers, after the response.
    background_tasks.add_task(
        _write_suggestions, project_id, str(saved), safe_name
    )

    # Tell the owner, unless the owner is the one who uploaded it.
    notified = False
    owner_row = await db.get(BuilderProjectRow, project_id)
    if owner_row is not None and owner_row.user_id and owner_row.user_id != user.id:
        owner = await db.get(User, owner_row.user_id)
        if owner is not None:
            notified = await send_slot_completed_email(
                to=owner.email,
                project_id=project_id,
                project_address=result.project.facts.get("address"),
                slot_name=slot.name,
                completed_by=(user.name or user.email),
                filename=safe_name,
                remaining=len(result.project.blocking_slots()),
            )

    return {
        "slot_id": slot_id,
        "filename": safe_name,
        "size_bytes": len(data),
        "owner_notified": notified,
        "project": result.project.to_payload(),
    }


class DocumentSlotsRequest(BaseModel):
    slot_ids: List[str] = Field(default_factory=list)


@router.put("/projects/{project_id}/documents/{document_id}/slots")
async def set_document_slots(
    project_id: str,
    document_id: str,
    payload: DocumentSlotsRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Say which requirements one document satisfies.

    Idempotent — send the full list you want. Adding and removing are the same
    call, so a half-applied change is not representable, and confirming a
    suggestion is not a separate verb: include the slot and the association
    becomes the person's own. A confirmed suggestion and a chosen association
    are the same claim, and storing them apart would leave two ways to be
    satisfied.

    Slots that lose their last document go back to unfilled. Anything else
    would let a requirement stay green because a file used to be there.
    """
    result = await _loaded(db, project_id, user, need_write=True)
    known = {sl.id for sl in result.project.slots}
    unknown = [s for s in payload.slot_ids if s not in known]
    if unknown:
        raise HTTPException(
            status_code=422,
            detail=f"Not requirements on this project: {', '.join(sorted(unknown))}",
        )

    removed = await repository.set_document_slots(
        db, project_id, document_id, payload.slot_ids,
        caller=repository.Caller(user_id=str(user.id), email=user.email),
    )
    if removed is None:
        raise HTTPException(status_code=404, detail="No such document on this project.")

    files = await repository.list_slot_files(db, project_id)
    for slot in result.project.slots:
        if slot.id in payload.slot_ids:
            slot.state = SlotState.PROVIDED
        elif slot.id in removed and not files.get(slot.id):
            slot.state = SlotState.EMPTY
            slot.content = None
            slot.rationale = "The document that covered this was unassigned."
    await repository.save_project(db, result.project)

    return {
        "documents": await repository.list_documents(db, project_id),
        "completeness": result.project.completeness(),
    }


@router.delete("/projects/{project_id}/documents/{document_id}/suggestions/{slot_id}")
async def dismiss_document_suggestion(
    project_id: str,
    document_id: str,
    slot_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Reject a suggested association.

    Kept rather than deleted, so a classifier re-reading the same pages does
    not offer it again. Asking somebody the same question twice after they have
    answered is its own kind of broken.
    """
    await _loaded(db, project_id, user, need_write=True)
    if not await repository.dismiss_suggestion(db, project_id, document_id, slot_id):
        raise HTTPException(
            status_code=404,
            detail="No live suggestion for that document and requirement.",
        )
    return {"documents": await repository.list_documents(db, project_id)}


@router.post("/projects/{project_id}/render")
async def render(
    project_id: str,
    payload: RenderRequest,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Render the project to a PDF plan set plus its `.truth.json` answer key.

    Returns paths rather than the file itself — these are fixtures headed for
    the scoring harness, not downloads for a user, and the truth sidecar has to
    land beside the PDF for `scripts/score_builder_packets.py` to find it.
    """
    project = (await _loaded(db, project_id, user, need_write=True)).project

    unknown = [
        d for d in payload.defect_ids if d not in {x.id for x in DEFECTS}
    ] + [c for c in payload.control_ids if c not in {x.id for x in CONTROLS}]
    if unknown:
        # Silently dropping an unknown id would write a manifest claiming the
        # packet contains a defect it does not — an answer key that lies.
        raise HTTPException(
            status_code=400,
            detail=f"Unknown defect or control ids: {', '.join(unknown)}",
        )

    manifest = DefectManifest(
        packet_id=payload.name or project.id,
        jurisdiction=project.jurisdiction,
        permit_type=project.permit_type,
        defect_ids=tuple(payload.defect_ids),
        control_ids=tuple(payload.control_ids),
    )
    pdf_path, truth_path = render_packet(project, manifest, name=payload.name)
    truth = json.loads(truth_path.read_text())

    return {
        "pdf_path": str(pdf_path),
        "truth_path": str(truth_path),
        "sheets": truth["sheets"],
        "sheet_numbers": truth["sheet_numbers"],
        "slots_absent": truth["slots_absent"],
        "alterations": truth["alterations"],
        "assumed_facts": truth["assumed_facts"],
    }


@router.get("/projects/{project_id}/review-readiness")
async def review_readiness(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Can this project be scanned, and what would the scan see?

    Answered separately from submitting so the UI can offer the button honestly
    — including the case where the packet is incomplete, which is allowed. A
    scan of an incomplete packet is a legitimate thing to buy; the builder has
    already told you what is missing for free, so what you are paying for is
    the review of what IS there.
    """
    result = await _loaded(db, project_id, user)
    paths = await repository.packet_file_paths(db, project_id)
    blocking = result.project.blocking_slots()
    # Only drafts that are part of the SUBMITTAL count toward what a scan
    # would read — the same rule `render_accepted_drafts` applies, because a
    # panel that promises a sheet the renderer then drops is how somebody pays
    # for a scan of a packet they do not have. A New York applicant can accept
    # all three worksheets and still have nothing to scan, and that is the
    # truth: none of the three is a document they file.
    accepted = [
        d for d in result.drafts.values()
        if d.status is DraftStatus.ACCEPTED
        and (cap := CAPABILITIES.get(d.slot_id)) is not None
        and cap.satisfies_requirement
    ]
    worksheets = [
        d for d in result.drafts.values()
        if d.status is DraftStatus.ACCEPTED and d not in accepted
    ]
    unreviewed = [d for d in result.drafts.values() if d.status is DraftStatus.PROPOSED]
    return {
        "attached_documents": len(paths),
        "accepted_draft_sheets": len(accepted),
        "accepted_worksheets": [d.slot_id for d in worksheets],
        "unreviewed_drafts": [d.slot_id for d in unreviewed],
        "can_submit": bool(paths) or bool(accepted),
        "missing_required": [sl.name for sl in blocking],
        "completeness": result.project.completeness(),
        # Says what the scan will actually see, and — more usefully — what it
        # will NOT. A draft sitting unreviewed is not in the packet, and the
        # moment to learn that is before paying, not after reading a report
        # that flagged a sheet you thought you had included.
        "note": (
            f"The scan reads {len(paths)} attached document"
            f"{'' if len(paths) == 1 else 's'}"
            + (
                f" plus {len(accepted)} accepted data sheet"
                f"{'' if len(accepted) == 1 else 's'}."
                if accepted
                else "."
            )
            + (
                f" {len(unreviewed)} draft"
                f"{'' if len(unreviewed) == 1 else 's'} still awaiting your "
                f"review will NOT be included."
                if unreviewed
                else ""
            )
            + (
                f" Your {len(worksheets)} accepted worksheet"
                f"{'' if len(worksheets) == 1 else 's'} "
                f"{'is' if len(worksheets) == 1 else 'are'} for you and your "
                f"professional and {'is' if len(worksheets) == 1 else 'are'} "
                f"not part of the submittal, so {'it is' if len(worksheets) == 1 else 'they are'} "
                f"not scanned."
                if worksheets
                else ""
            )
        ),
    }


@router.post("/projects/{project_id}/submit-for-review")
async def submit_for_review(
    project_id: str,
    payload: SubmitForReviewRequest,
    background_tasks: BackgroundTasks,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Run the assembled packet through the scanner without a round trip.

    The point of the feature: a project that is finished should not have to be
    downloaded, re-uploaded into a new review, and re-declared. The files are
    already on disk in the shape the pipeline reads.

    Owner-only. A scan costs money and is charged to somebody — a collaborator
    spending the owner's money on their behalf is not a decision to make by
    default.
    """
    result = await _loaded(db, project_id, user)
    if not repository.Role.can_share(result.role):
        raise HTTPException(
            status_code=403,
            detail="Only the project owner can submit it for review.",
        )
    if not user.is_verified:
        raise HTTPException(
            status_code=403,
            detail="Please verify your email before running a scan.",
        )

    paths = await repository.packet_file_paths(db, project_id)

    # Accepted drafts render through `sheets.py`, NOT `render.py`. The latter
    # stamps every page SYNTHETIC TEST FIXTURE — NOT FOR SUBMITTAL, which is
    # correct for a test fixture and would be a lie on somebody's real packet.
    drafts_pdf, unreviewed = render_accepted_drafts(
        result.project, result.drafts.values(),
        name=f"drafts_{project_id}",
    )
    if drafts_pdf is not None:
        paths.append(str(drafts_pdf))

    if not paths:
        raise HTTPException(
            status_code=422,
            detail=(
                "Nothing to scan — no documents are attached and no drafts have "
                "been accepted. Upload the sheets, have your assignees upload "
                "theirs, or accept a draft."
            ),
        )

    review = await review_store.create(
        permit_type=result.project.permit_type,
        address=result.project.facts.get("address"),
        file_paths=list(paths),
        user_id=user.id,
        scan_type=payload.scan_type,
        jurisdiction=result.project.jurisdiction,
        builder_project_id=project_id,
        db=db,
    )
    # Commit before queueing. Starlette runs background tasks BEFORE the
    # get_db dependency finishes cleanup, so a task that reads this row must
    # not race the commit that creates it.
    await review_store.set_file_paths(review.review_id, list(paths), db)

    # Shared with POST /reviews. This route used to know only about dev mode
    # and Stripe, so a subscriber holding prepaid scans was sent to Checkout to
    # pay again, and a complimentary first scan could not be spent from the
    # builder at all.
    try:
        settlement = await settle_scan(
            user=user,
            review_id=review.review_id,
            scan_type=payload.scan_type,
            jurisdiction=result.project.jurisdiction,
            db=db,
            dev_mode=settings.dev_mode,
            create_checkout=_create_stripe_session,
        )
    except NoScansRemaining:
        raise HTTPException(
            status_code=402,
            detail=(
                "No scans remaining this period. Upgrade your plan or wait for "
                "renewal."
            ),
        ) from None

    if settlement.run_now:
        # Status first, then commit, then queue. Starlette runs background
        # tasks BEFORE get_db finishes cleanup, so the task must not race the
        # write that tells it there is anything to do.
        await review_store.update_status(review.review_id, ReviewStatus.QUEUED, db)
        await db.commit()
        background_tasks.add_task(run_pipeline, review.review_id)

    return {
        "review_id": review.review_id,
        "scan_type": payload.scan_type,
        "documents": len(paths),
        "payment": settlement.method,
        "message": settlement.message,
        "included_draft_sheets": drafts_pdf is not None,
        # Named rather than counted. "2 drafts excluded" prompts a shrug;
        # "zoning_tabulations was not included" prompts a click.
        "excluded_unreviewed_drafts": list(unreviewed),
        "checkout_url": settlement.checkout_url,
        "missing_required": [sl.name for sl in result.project.blocking_slots()],
    }


@router.get("/projects/{project_id}/scans")
async def project_scans(
    project_id: str,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
) -> Dict[str, Any]:
    """
    Every scan this project has launched, newest first.

    Closes the loop the submit endpoint opened. Submitting handed the packet to
    the review pipeline and then said nothing further, so the readiness score —
    the whole reason for running it — lived on a page the builder never linked
    to. The score coming back is what makes the next round of work obvious.
    """
    await _loaded(db, project_id, user)          # access check
    rows = (
        await db.execute(
            select(Review)
            .where(Review.builder_project_id == project_id)
            .order_by(Review.created_at.desc())
        )
    ).scalars().all()

    scans = [
        {
            "review_id": r.review_id,
            "scan_type": r.scan_type,
            "status": r.status,
            "readiness_score": r.readiness_score,
            # The band travels with the number. Deriving it on the client from
            # the score alone cannot see blockers — a packet missing one
            # critical document scores in the nineties and still cannot be
            # filed — so the client would paint it green under a label saying
            # otherwise.
            "readiness_label": (
                readiness_label(r.readiness_score, r.correction_risk)
                if r.readiness_score is not None else None
            ),
            "correction_risk": r.correction_risk,
            "documents": len(r.file_paths or []),
            "created_at": utc_iso(r.created_at),
        }
        for r in rows
    ]
    latest_scored = next(
        (s for s in scans if s["readiness_score"] is not None), None
    )
    return {
        "scans": scans,
        # Surfaced separately because it is the one number the UI shows without
        # anybody opening anything — and "the most recent scan" and "the most
        # recent scan that actually produced a score" are different rows when
        # one is still queued or failed.
        "latest_scored": latest_scored,
    }


@router.post("/grade")
def grade(payload: GradeRequest) -> Dict[str, Any]:
    """
    Grade the grader against a manifest.

    This is the man-in-the-middle step: the builder generated a packet with
    known defects, the scan pipeline produced findings, and this scores one
    against the other. `missed` is the list worth acting on.
    """
    manifest = DefectManifest(
        packet_id=payload.packet_id,
        jurisdiction=payload.jurisdiction,
        permit_type=payload.permit_type,
        defect_ids=tuple(payload.defect_ids),
        control_ids=tuple(payload.control_ids),
    )

    slot_ids = payload.finding_slot_ids
    findings = [
        GradedFinding(
            text=text,
            slot_id=slot_ids[i] if i < len(slot_ids) else "",
        )
        for i, text in enumerate(payload.findings)
    ]

    score = grade_the_grader(manifest, findings)
    return {"manifest": manifest.to_payload(), "score": score.to_payload()}
