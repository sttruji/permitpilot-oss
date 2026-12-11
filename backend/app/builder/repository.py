"""
Load and save builder projects and drafts.

This is the serialization boundary, and it carries the one hard problem in
persisting this feature: **the checklist moves.**

A project stores per-slot *state*, not slots. On load, the slot list is rebuilt
from the current `<jurisdiction>/<type>_checklist.yaml` and the stored states
are applied onto it. That means a checklist change propagates to old projects
for free, which is the design premise of the whole package — but it also means
three things can happen that a naive `pickle` of the object would have hidden:

  * **A slot disappeared.** Its stored state has nowhere to land. Dropped, and
    reported in `LoadResult.orphaned_states` so it is visible rather than
    silent. The floor-plan split on 2026-08-17 did exactly this: every project
    holding `floor_plans_existing_proposed` state now finds two new slots.
  * **A slot appeared.** It starts EMPTY, which is correct — nobody has
    supplied it — and it correctly drops the project's completeness. A packet
    that got less complete because the city wants more is telling the truth.
  * **An accepted draft's slot vanished.** The draft row stays. It records that
    a named person accepted something on a date, and that remains true after a
    checklist reorganisation. It simply cannot reattach, and
    `LoadResult.unattachable_drafts` says so.

Provenance round-trips exactly. A fact reloaded without its source would be a
guess promoted to a measurement, and `FactSheet.set` would then refuse to let a
later real value overwrite it — the failure would show up as a stale number
nobody could correct.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any, Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models.builder import BuilderDraft as DraftRow
from ..models.builder import BuilderProject as ProjectRow
from ..models.builder import BuilderProjectShare as ShareRow
from ..models.builder import BuilderSlotAssignment as AssignmentRow
from ..models.builder import BuilderSlotFile as SlotFileRow
from ..models.builder import (
    ASSOCIATION_SUGGESTED,
    ASSOCIATION_USER,
    _as_utc,
    association_source,
    utc_iso,
)
from .drafts import CAPABILITIES, Draft, DraftStatus
from .facts import Provenance
from .project import ChatMessage, PermitProject
from .slots import Applicability, Slot, SlotState, build_slots

logger = logging.getLogger(__name__)

#: How long an UNCLAIMED invite stays good. Two weeks is long enough for an
#: engineer to get to their inbox and short enough that a mistyped address
#: does not hold a grant indefinitely. Claimed shares never expire.
INVITE_TTL_DAYS = 14


class Role:
    """
    What a caller may do with a project. Ordered, weakest first.

    The line that matters is COLLABORATOR vs VIEWER, and it is about the
    acceptance gate rather than about tidiness. Accepting a draft puts a
    machine-generated sheet into a packet under somebody's name; if a viewer
    could do it, sharing would dissolve the one safety property this whole
    feature is built around.
    """

    VIEWER = "viewer"
    COLLABORATOR = "collaborator"
    OWNER = "owner"

    ORDER = (VIEWER, COLLABORATOR, OWNER)
    #: Roles an owner may hand out. OWNER is not among them — a project has one.
    GRANTABLE = (VIEWER, COLLABORATOR)

    @classmethod
    def can_write(cls, role: Optional[str]) -> bool:
        return role in (cls.COLLABORATOR, cls.OWNER)

    @classmethod
    def can_share(cls, role: Optional[str]) -> bool:
        return role == cls.OWNER


@dataclass(frozen=True)
class Caller:
    """
    Who is asking, reduced to the two things access depends on.

    `email_verified` is load-bearing and is the first place in this product
    where verification is enforced at all. An invite is sent to an address; a
    caller claiming that address has proven nothing until the address is
    verified, and without that check anyone who learned an invited email could
    register it and read somebody's project.

    The tradeoff, stated plainly because it will bite: nothing else in the
    product requires verification, so if the verification mail flow breaks,
    shares stop binding and the symptom is "my engineer says he can't see it".
    """

    user_id: str
    email: str
    email_verified: bool = False

    @property
    def normalized_email(self) -> str:
        return (self.email or "").strip().lower()

    @classmethod
    def from_user(cls, user: Any) -> "Caller":
        return cls(
            user_id=user.id,
            email=user.email or "",
            email_verified=bool(getattr(user, "is_verified", False)),
        )


@dataclass
class LoadResult:
    """
    A project, plus everything that did not survive the round trip cleanly.

    Returned rather than logged-and-forgotten because a caller showing this to
    a user is the difference between "your packet changed under you and here is
    why" and a completeness number that quietly moved.
    """

    project: PermitProject
    #: How the caller reached this project. None only on the offline path.
    role: Optional[str] = None
    drafts: dict[str, Draft] = field(default_factory=dict)
    #: slot_ids whose stored state no longer matches any slot in the checklist.
    orphaned_states: tuple[str, ...] = ()
    #: slot_ids of drafts whose slot no longer exists. The rows are kept.
    unattachable_drafts: tuple[str, ...] = ()

    @property
    def checklist_moved(self) -> bool:
        return bool(self.orphaned_states or self.unattachable_drafts)


# ── Serialization ────────────────────────────────────────────────────────────


def _facts_to_json(project: PermitProject) -> dict[str, Any]:
    return {
        f.key: {
            "value": f.value,
            "source": f.source,
            "note": f.note,
            "recorded_at": utc_iso(f.recorded_at),
        }
        for f in project.facts
    }


def _facts_from_json(project: PermitProject, blob: Any) -> None:
    """
    Restore facts with their original provenance.

    Note the direct write into `_facts` rather than `FactSheet.set`. `set`
    refuses to downgrade, which is exactly right during a conversation and
    exactly wrong here: `PermitProject.create` has already seeded
    `unit_count = 1` as ASSUMED, and a stored ASSUMED value replaying through
    `set` would be rejected as a downgrade of the seed it is supposed to
    replace. Restoring is not the same operation as learning.
    """
    from .facts import Fact

    if not isinstance(blob, dict):
        return
    for key, payload in blob.items():
        if not isinstance(payload, dict):
            continue
        recorded = payload.get("recorded_at")
        try:
            when = datetime.fromisoformat(recorded) if recorded else datetime.now(timezone.utc)
        except (TypeError, ValueError):
            when = datetime.now(timezone.utc)
        project.facts._facts[key] = Fact(          # noqa: SLF001 — see docstring
            key=key,
            value=payload.get("value"),
            source=payload.get("source", "assumed"),
            note=payload.get("note", ""),
            recorded_at=when,
        )


def _slot_states_to_json(project: PermitProject) -> dict[str, Any]:
    """
    Only slots that have moved off their default. A project where nothing has
    happened yet stores `{}` rather than fifteen rows of "empty".
    """
    out: dict[str, Any] = {}
    for slot in project.slots:
        if slot.state is SlotState.EMPTY and not slot.content:
            continue
        out[slot.id] = {
            "state": slot.state.value,
            "content": slot.content,
            "rationale": slot.rationale,
            "accepted_by": slot.accepted_by,
        }
    return out


def _apply_slot_states(
    project: PermitProject, blob: Any
) -> tuple[str, ...]:
    """Apply stored states onto freshly-built slots. Returns orphaned ids."""
    if not isinstance(blob, dict):
        return ()
    by_id = {s.id: s for s in project.slots}
    orphaned: list[str] = []
    for slot_id, payload in blob.items():
        slot = by_id.get(slot_id)
        if slot is None:
            orphaned.append(slot_id)
            continue
        if not isinstance(payload, dict):
            continue
        try:
            slot.state = SlotState(payload.get("state", "empty"))
        except ValueError:
            slot.state = SlotState.EMPTY
        slot.content = payload.get("content")
        slot.rationale = payload.get("rationale", "")
        # Projects saved before this field existed carry the fact in their
        # rationale and nowhere else. Reading it back is what stops a reload
        # from resurrecting the stale "waiting for you to accept it" card on
        # every project accepted before today.
        slot.accepted_by = payload.get("accepted_by") or _accepted_by_in(
            payload.get("rationale", "")
        )
    return tuple(orphaned)


#: "Schematic accepted by Jordan Ellis — a base to redline." / "Draft accepted
#: by Jordan Ellis."
_ACCEPTED_BY_PROSE = re.compile(
    r"\b(?:schematic\s+|draft\s+)?accepted\s+by\s+(.+?)(?:\s+—|\.\s*$|$)",
    re.IGNORECASE,
)


def _accepted_by_in(rationale: str) -> Optional[str]:
    """
    Recover an acceptance from the sentence it used to be stored in.

    A back-fill, not an interface. New writes carry `accepted_by`; this is only
    for rows written before the field existed, and it is the reason those
    projects do not have to be re-accepted to lose the stale card.
    """
    match = _ACCEPTED_BY_PROSE.search(rationale or "")
    return match.group(1).strip() if match else None


def _draft_to_row(
    project_id: str,
    draft: Draft,
    row: Optional[DraftRow] = None,
    accepted_by_user_id: Optional[str] = None,
) -> DraftRow:
    row = row or DraftRow(project_id=project_id, slot_id=draft.slot_id)
    row.title = draft.title
    row.blocks = list(draft.blocks)
    row.derived_from = list(draft.derived_from)
    row.assumptions = [{"key": k, "value": v} for k, v in draft.assumptions]
    row.verify_before_submitting = list(draft.verify_before_submitting)
    row.status = draft.status.value
    row.schematic_only = draft.schematic_only
    row.accepted_by = draft.accepted_by or None
    row.accepted_at = draft.accepted_at
    # Only stamped on the transition to accepted. Re-saving an already
    # accepted draft must not silently reassign whose acceptance it was.
    if accepted_by_user_id and row.accepted_by_user_id is None:
        row.accepted_by_user_id = accepted_by_user_id
    return row


def _draft_from_row(row: DraftRow) -> Draft:
    try:
        status = DraftStatus(row.status)
    except ValueError:
        status = DraftStatus.PROPOSED
    return Draft(
        slot_id=row.slot_id,
        title=row.title,
        blocks=list(row.blocks or []),
        derived_from=tuple(row.derived_from or ()),
        assumptions=tuple(
            (a.get("key"), a.get("value")) for a in (row.assumptions or [])
            if isinstance(a, dict)
        ),
        verify_before_submitting=tuple(row.verify_before_submitting or ()),
        status=status,
        accepted_by=row.accepted_by or "",
        accepted_at=row.accepted_at,
        schematic_only=bool(row.schematic_only),
    )


# ── Public API ───────────────────────────────────────────────────────────────


async def create_project(
    db: AsyncSession,
    jurisdiction: str,
    permit_type: str,
    *,
    user_id: Optional[str] = None,
) -> PermitProject:
    project = PermitProject.create(jurisdiction, permit_type)
    project.refresh()
    row = ProjectRow(
        id=project.id,
        user_id=user_id,
        jurisdiction=jurisdiction,
        permit_type=permit_type,
        facts=_facts_to_json(project),
        slot_states=_slot_states_to_json(project),
        messages=[],
    )
    db.add(row)
    await db.commit()
    return project


async def resolve_role(
    db: AsyncSession, project_row: ProjectRow, caller: Optional[Caller]
) -> Optional[str]:
    """
    What may this caller do with this project? None means no access at all.

    One function, deliberately. Access resolution is the security boundary, and
    a boundary spread across handlers is one that a handler will eventually be
    missing — the shape this codebase has already been bitten by twice.

    Order matters: owner first, then an active share matched on the caller's
    VERIFIED email. An unverified address is an unproven claim, and honouring it
    would mean that learning an invited email is enough to read the project.
    """
    if caller is None:
        return None                     # offline tooling asks with user_id=None
    if project_row.user_id and project_row.user_id == caller.user_id:
        return Role.OWNER
    if project_row.user_id is None:
        # Predates ownership. Nobody can prove it is theirs.
        return None
    if not caller.email_verified or not caller.normalized_email:
        return None

    share = (
        await db.execute(
            select(ShareRow).where(
                ShareRow.project_id == project_row.id,
                ShareRow.invited_email == caller.normalized_email,
                ShareRow.revoked_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if share is None or not share.is_usable():
        return None

    # Record the claim. One write, once, guarded — after this the share no
    # longer expires, and the owner can see "invited, never opened", which is
    # the state most likely to mean the address was wrong.
    if share.first_accessed_at is None:
        share.first_accessed_at = datetime.now(timezone.utc)
        await db.commit()
    return share.role


async def load_project(
    db: AsyncSession,
    project_id: str,
    *,
    user_id: Optional[str] = None,
    caller: Optional[Caller] = None,
) -> Optional[LoadResult]:
    """
    Rehydrate a project the caller may see, rebuilding slots from the checklist.

    Pass `caller` for a real request. `user_id=None, caller=None` means "no
    access check" and is for offline tooling only — `scripts/` and tests. The
    legacy `user_id=` form is still honoured as an owner-only check so existing
    callers keep working, but `caller` is what the API uses.

    Returns None both for "no such project" and "no access to it". The API turns
    that into a 404, deliberately: a 403 would confirm the id exists, and these
    ids are twelve hex characters — short enough that confirming existence is a
    real disclosure. Insufficient ROLE is a different question and does get a
    403, because somebody who can already see the project learns nothing from it.
    """
    row = await db.get(ProjectRow, project_id)
    if row is None:
        return None

    role: Optional[str] = None
    if caller is not None:
        role = await resolve_role(db, row, caller)
        if role is None:
            return None
    elif user_id is not None:
        if row.user_id != user_id or row.user_id is None:
            return None
        role = Role.OWNER

    project = PermitProject(
        id=row.id,
        jurisdiction=row.jurisdiction,
        permit_type=row.permit_type,
        created_at=row.created_at,
        name=row.name,
    )
    project.slots = build_slots(row.jurisdiction, row.permit_type)
    _facts_from_json(project, row.facts)
    orphaned = _apply_slot_states(project, row.slot_states)
    project.messages = [
        ChatMessage(
            role=m.get("role", "assistant"),
            content=m.get("content", ""),
            at=_parse_dt(m.get("at")),
        )
        for m in (row.messages or [])
        if isinstance(m, dict)
    ]
    # Recompute everything derived. Conditions may resolve differently than they
    # did when the project was last saved, because the checklist can have
    # changed since.
    project.refresh()

    draft_rows = (
        await db.execute(
            select(DraftRow).where(DraftRow.project_id == project_id)
        )
    ).scalars().all()

    slot_ids = {s.id for s in project.slots}
    drafts: dict[str, Draft] = {}
    unattachable: list[str] = []
    for draft_row in draft_rows:
        if draft_row.slot_id not in slot_ids:
            # Kept in the database — an acceptance record stays true after the
            # checklist is reorganised — but it has nothing to attach to.
            unattachable.append(draft_row.slot_id)
            continue
        drafts[draft_row.slot_id] = _draft_from_row(draft_row)

    if orphaned or unattachable:
        logger.info(
            "[builder] project %s loaded across a checklist change — "
            "orphaned states=%s unattachable drafts=%s",
            project_id, list(orphaned), unattachable,
        )

    return LoadResult(
        project=project,
        role=role,
        drafts=drafts,
        orphaned_states=orphaned,
        unattachable_drafts=tuple(unattachable),
    )


async def save_project(
    db: AsyncSession, project: PermitProject, *, user_id: Optional[str] = None
) -> None:
    row = await db.get(ProjectRow, project.id)
    if row is None:
        raise KeyError(f"No stored project {project.id}")
    if user_id is not None and row.user_id != user_id:
        # Belt and braces. Every caller already loaded through `load_project`,
        # which filters by owner — but a save that trusted an in-memory object
        # would write across accounts if that ever stopped being true.
        raise PermissionError(f"Project {project.id} is not owned by {user_id}")
    row.facts = _facts_to_json(project)
    row.slot_states = _slot_states_to_json(project)
    row.messages = [m.to_payload() for m in project.messages]
    row.name = project.name
    await db.commit()


async def save_draft(
    db: AsyncSession,
    project_id: str,
    draft: Draft,
    *,
    allow_replace_accepted: bool = False,
    accepted_by_user_id: Optional[str] = None,
) -> None:
    """
    Persist a draft, refusing to silently overwrite an accepted one.

    Re-drafting a slot whose previous draft was ACCEPTED would replace a record
    carrying somebody's name with a fresh unreviewed proposal, and the slot
    would keep looking confirmed while its content changed underneath. The
    caller has to say it means to.
    """
    existing = (
        await db.execute(
            select(DraftRow).where(
                DraftRow.project_id == project_id,
                DraftRow.slot_id == draft.slot_id,
            )
        )
    ).scalar_one_or_none()

    if (
        existing is not None
        and existing.status == DraftStatus.ACCEPTED.value
        and draft.status is not DraftStatus.ACCEPTED
        and not allow_replace_accepted
    ):
        raise ValueError(
            f"{draft.slot_id} already has a draft accepted by "
            f"{existing.accepted_by!r}. Replacing it would drop that "
            f"acceptance while the slot still reads as confirmed."
        )

    row = _draft_to_row(project_id, draft, existing, accepted_by_user_id)
    if existing is None:
        db.add(row)
    await db.commit()


async def delete_draft(db: AsyncSession, project_id: str, slot_id: str) -> bool:
    row = (
        await db.execute(
            select(DraftRow).where(
                DraftRow.project_id == project_id, DraftRow.slot_id == slot_id
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return False
    await db.delete(row)
    await db.commit()
    return True


async def list_project_ids(
    db: AsyncSession, *, user_id: Optional[str] = None, limit: int = 50
) -> tuple[str, ...]:
    stmt = select(ProjectRow.id).order_by(ProjectRow.updated_at.desc()).limit(limit)
    if user_id is not None:
        stmt = stmt.where(ProjectRow.user_id == user_id)
    return tuple((await db.execute(stmt)).scalars().all())


def _parse_dt(value: Any) -> datetime:
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return datetime.now(timezone.utc)


# ── Sharing ──────────────────────────────────────────────────────────────────


class ShareError(Exception):
    """A share could not be created for a reason the caller should see."""


async def share_project(
    db: AsyncSession,
    project_id: str,
    *,
    email: str,
    role: str,
    invited_by: Caller,
) -> ShareRow:
    """
    Grant someone access by email. Re-sharing the same address changes the role.

    Only the owner may share, and that is checked here rather than trusted from
    the caller — the API checks it too, and this is the layer that would still
    hold if a future background job forgot.
    """
    normalized = (email or "").strip().lower()
    if not normalized or "@" not in normalized:
        raise ShareError("A valid email address is required.")
    if role not in Role.GRANTABLE:
        raise ShareError(
            f"role must be one of {', '.join(Role.GRANTABLE)} — a project has "
            f"exactly one owner and ownership is not transferable here."
        )

    row = await db.get(ProjectRow, project_id)
    if row is None or row.user_id != invited_by.user_id:
        raise ShareError("Only the project owner can share it.")
    if normalized == invited_by.normalized_email:
        # Sharing with yourself would create a share that shadows nothing and
        # confuses the members list. Owner already has strictly more access.
        raise ShareError("You already own this project.")

    existing = (
        await db.execute(
            select(ShareRow).where(
                ShareRow.project_id == project_id,
                ShareRow.invited_email == normalized,
            )
        )
    ).scalar_one_or_none()

    expires = datetime.now(timezone.utc) + timedelta(days=INVITE_TTL_DAYS)
    if existing is not None:
        existing.role = role
        existing.revoked_at = None      # re-sharing un-revokes
        existing.invited_by_user_id = invited_by.user_id
        # Re-sharing renews an unclaimed invite. Once claimed, expiry is moot
        # and resetting it would be a no-op that reads as if it were not.
        if existing.first_accessed_at is None:
            existing.expires_at = expires
        share = existing
    else:
        share = ShareRow(
            project_id=project_id,
            invited_email=normalized,
            role=role,
            invited_by_user_id=invited_by.user_id,
            expires_at=expires,
        )
        db.add(share)
    await db.commit()
    return share


async def revoke_share(
    db: AsyncSession, project_id: str, *, email: str, revoked_by: Caller
) -> bool:
    """Revoke by setting a timestamp — the grant having existed stays true."""
    row = await db.get(ProjectRow, project_id)
    if row is None or row.user_id != revoked_by.user_id:
        raise ShareError("Only the project owner can revoke access.")

    share = (
        await db.execute(
            select(ShareRow).where(
                ShareRow.project_id == project_id,
                ShareRow.invited_email == (email or "").strip().lower(),
                ShareRow.revoked_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if share is None:
        return False
    share.revoked_at = datetime.now(timezone.utc)
    await db.commit()
    return True


async def list_shares(
    db: AsyncSession, project_id: str, *, include_revoked: bool = False
) -> tuple[ShareRow, ...]:
    stmt = select(ShareRow).where(ShareRow.project_id == project_id)
    if not include_revoked:
        stmt = stmt.where(ShareRow.revoked_at.is_(None))
    return tuple((await db.execute(stmt.order_by(ShareRow.created_at))).scalars().all())


async def list_accessible_project_ids(
    db: AsyncSession, caller: Caller, limit: int = 50
) -> tuple[str, ...]:
    """Projects the caller owns, plus ones actively shared with their address."""
    owned = list(
        (
            await db.execute(
                select(ProjectRow.id)
                .where(ProjectRow.user_id == caller.user_id)
                .order_by(ProjectRow.updated_at.desc())
                .limit(limit)
            )
        ).scalars().all()
    )
    if not caller.email_verified or not caller.normalized_email:
        return tuple(owned)
    shared = list(
        (
            await db.execute(
                select(ShareRow.project_id).where(
                    ShareRow.invited_email == caller.normalized_email,
                    ShareRow.revoked_at.is_(None),
                )
            )
        ).scalars().all()
    )
    seen: list[str] = []
    for pid in owned + shared:
        if pid not in seen:
            seen.append(pid)
    return tuple(seen[:limit])


async def list_project_summaries(
    db: AsyncSession, caller: Caller, limit: int = 50
) -> list[dict[str, Any]]:
    """
    Enough about each accessible project to list it, and no more.

    Deliberately NOT `load_project` in a loop. That rebuilds the slot list from
    YAML, replays every fact through the provenance rules and rehydrates the
    whole transcript, per project, to render one row — and it would run the
    checklist read once per project rather than once per distinct
    (city, permit type). A dashboard that got slower with every project a user
    saved is how "save and resume" becomes something people stop using.

    Progress comes from the stored `slot_states` blob, which is the only part
    of the packet that is actually persisted; the denominator needs the
    checklist, so slot lists are memoised per pair for the length of the call.
    """
    from ..agents.jurisdictions import display_name_for as city_label
    from ..agents.workflows import display_name_for as type_label

    ids = await list_accessible_project_ids(db, caller, limit=limit)
    if not ids:
        return []

    rows = list(
        (
            await db.execute(
                select(ProjectRow)
                .where(ProjectRow.id.in_(ids))
                .order_by(ProjectRow.updated_at.desc())
            )
        ).scalars().all()
    )

    slots_by_pair: dict[tuple[str, str], tuple[Slot, ...]] = {}
    summaries: list[dict[str, Any]] = []

    for row in rows:
        pair = (row.jurisdiction, row.permit_type)
        if pair not in slots_by_pair:
            try:
                slots_by_pair[pair] = build_slots(*pair)
            except Exception:
                # A project whose pair is no longer offered must still be
                # LISTED — it is the user's work and it still opens. Only the
                # progress fraction is unavailable, so it is reported as
                # unknown rather than as zero, which would read as "you have
                # done nothing" about a finished packet.
                slots_by_pair[pair] = ()
        slots = slots_by_pair[pair]

        required_ids = {
            s.id for s in slots if s.applicability is not Applicability.NOT_REQUIRED
        }
        states = row.slot_states if isinstance(row.slot_states, dict) else {}
        filled = sum(
            1
            for sid, blob in states.items()
            if sid in required_ids
            and isinstance(blob, dict)
            and blob.get("state") in ("drafted", "provided", "confirmed")
        )

        # The same three tiers as `PermitProject.display_name`, read straight
        # off the row instead of off a rehydrated project. Both are resolved
        # server-side so there is exactly one place that decides what a project
        # is called; a frontend computing the last tier itself would drift the
        # first time the fallback changed. `test_summary_display_name_matches_project`
        # pins the two implementations together.
        typed = (row.name or "").strip()
        address = ""
        facts = row.facts if isinstance(row.facts, dict) else {}
        blob = facts.get("address")
        if isinstance(blob, dict) and Provenance.is_trusted(str(blob.get("source"))):
            address = str(blob.get("value") or "").strip()
        label = type_label(row.jurisdiction, row.permit_type)
        fallback = f"Untitled {label}" if label else "Untitled project"

        summaries.append(
            {
                "id": row.id,
                "name": row.name,
                "display_name": typed or address or fallback,
                "jurisdiction": row.jurisdiction,
                "permit_type": row.permit_type,
                "jurisdiction_label": city_label(row.jurisdiction),
                "permit_type_label": label or row.permit_type,
                "documents_total": len(required_ids) or None,
                "documents_ready": filled,
                "updated_at": utc_iso(row.updated_at),
                "created_at": utc_iso(row.created_at),
                "owned": row.user_id == caller.user_id,
            }
        )

    return summaries


# ── Per-slot assignment ──────────────────────────────────────────────────────


async def assign_slot(
    db: AsyncSession,
    project_id: str,
    slot_id: str,
    *,
    email: str,
    note: str = "",
    assigned_by: Caller,
) -> AssignmentRow:
    """
    Put one sheet on one person.

    Requires an existing, usable share for that address rather than creating
    one. "I gave the engineer one drawing" and "I gave the engineer the whole
    project" should not be the same click — and assignment does not widen
    access, so an assignee with no share would simply be unable to do the work.
    """
    normalized = (email or "").strip().lower()
    project = await db.get(ProjectRow, project_id)
    if project is None or project.user_id != assigned_by.user_id:
        raise ShareError("Only the project owner can assign work.")

    share = (
        await db.execute(
            select(ShareRow).where(
                ShareRow.project_id == project_id,
                ShareRow.invited_email == normalized,
                ShareRow.revoked_at.is_(None),
            )
        )
    ).scalar_one_or_none()
    if share is None:
        raise ShareError(
            f"{normalized} does not have access to this project. Share it with "
            f"them first — assigning work does not grant access on its own."
        )

    existing = (
        await db.execute(
            select(AssignmentRow).where(
                AssignmentRow.project_id == project_id,
                AssignmentRow.slot_id == slot_id,
            )
        )
    ).scalar_one_or_none()
    if existing is not None:
        # One slot, one assignee. Shared responsibility for a sealed drawing is
        # nobody's responsibility, so reassigning replaces rather than adds.
        existing.assignee_email = normalized
        existing.note = note or None
        existing.assigned_by_user_id = assigned_by.user_id
        row = existing
    else:
        row = AssignmentRow(
            project_id=project_id,
            slot_id=slot_id,
            assignee_email=normalized,
            note=note or None,
            assigned_by_user_id=assigned_by.user_id,
        )
        db.add(row)
    await db.commit()
    return row


async def unassign_slot(
    db: AsyncSession, project_id: str, slot_id: str, *, requested_by: Caller
) -> bool:
    project = await db.get(ProjectRow, project_id)
    if project is None or project.user_id != requested_by.user_id:
        raise ShareError("Only the project owner can change assignments.")
    row = (
        await db.execute(
            select(AssignmentRow).where(
                AssignmentRow.project_id == project_id,
                AssignmentRow.slot_id == slot_id,
            )
        )
    ).scalar_one_or_none()
    if row is None:
        return False
    await db.delete(row)
    await db.commit()
    return True


async def list_assignments(db: AsyncSession, project_id: str) -> dict[str, dict[str, Any]]:
    """`{slot_id: {assignee_email, note}}` — shaped for the project payload."""
    rows = (
        await db.execute(
            select(AssignmentRow).where(AssignmentRow.project_id == project_id)
        )
    ).scalars().all()
    return {
        r.slot_id: {
            "assignee_email": r.assignee_email,
            "note": r.note or "",
            "completed": r.completed_at is not None,
            "completed_at": utc_iso(r.completed_at),
        }
        for r in rows
    }


# ── Slot files and completion ────────────────────────────────────────────────


def may_deliver_slot(
    role: Optional[str], slot_id: str, assignments: dict[str, dict[str, Any]],
    caller: Caller,
) -> bool:
    """
    May this caller attach a document to this slot?

    Write access, OR being the person the slot is assigned to. The second half
    matters: the natural workflow is to share view-only with an engineer and
    assign them one sheet. Forcing collaborator access just so they can hand
    that sheet back would mean granting edit rights over the whole project to
    receive one drawing — which is exactly the widening that assignment was
    kept separate from access to avoid.
    """
    if Role.can_write(role):
        return True
    assigned = assignments.get(slot_id, {}).get("assignee_email")
    return bool(assigned) and assigned == caller.normalized_email


def document_id(path: str) -> str:
    """
    A stable public id for one physical file.

    A document is one path with a row per requirement it satisfies, so the row
    ids move as associations are added and removed and none of them names the
    document. The path does, and a digest of it can be handed to a client
    without handing over the filesystem layout.
    """
    return hashlib.sha256(path.encode("utf-8")).hexdigest()[:16]


async def _document_path(db: AsyncSession, project_id: str, doc_id: str) -> Optional[str]:
    """Resolve a public document id back to the path it stands for."""
    rows = (
        await db.execute(
            select(SlotFileRow.path).where(SlotFileRow.project_id == project_id)
        )
    ).scalars().all()
    for path in dict.fromkeys(rows):
        if document_id(path) == doc_id:
            return path
    return None


async def attach_slot_file(
    db: AsyncSession,
    project_id: str,
    slot_id: str,
    *,
    filename: str,
    path: str,
    size_bytes: int,
    uploaded_by: Caller,
    source: str = ASSOCIATION_USER,
) -> SlotFileRow:
    """
    Attach a document and mark any assignment on the slot complete.

    Delivering the sheet IS completing the assignment — a tick box that carries
    no file records that somebody says they finished, which is not the same as
    the packet containing the drawing, and the packet is what gets submitted.
    """
    row = SlotFileRow(
        project_id=project_id, slot_id=slot_id, filename=filename,
        path=path, size_bytes=size_bytes, source=source,
        uploaded_by_user_id=uploaded_by.user_id,
    )
    db.add(row)

    assignment = (
        await db.execute(
            select(AssignmentRow).where(
                AssignmentRow.project_id == project_id,
                AssignmentRow.slot_id == slot_id,
            )
        )
    ).scalar_one_or_none()
    # A suggestion is an offer, so it completes nobody's assignment. Only a
    # person deciding the sheet covers this requirement does that.
    if (source == ASSOCIATION_USER
            and assignment is not None and assignment.completed_at is None):
        assignment.completed_at = datetime.now(timezone.utc)
        assignment.completed_by_user_id = uploaded_by.user_id

    await db.commit()
    return row


async def list_slot_files(
    db: AsyncSession, project_id: str
) -> dict[str, list[dict[str, Any]]]:
    rows = (
        await db.execute(
            select(SlotFileRow).where(SlotFileRow.project_id == project_id)
            .order_by(SlotFileRow.created_at)
        )
    ).scalars().all()
    out: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        # Only what a person said satisfies the slot. A live suggestion belongs
        # in `list_documents`, where it renders as an offer; a dismissed one
        # belongs nowhere.
        if r.dismissed_at is not None:
            continue
        if association_source(r.source) != ASSOCIATION_USER:
            continue
        out.setdefault(r.slot_id, []).append({
            "id": r.id,
            "document_id": document_id(r.path),
            "filename": r.filename,
            "size_bytes": r.size_bytes,
            "created_at": utc_iso(r.created_at),
        })
    return out


async def list_documents(
    db: AsyncSession, project_id: str
) -> list[dict[str, Any]]:
    """
    Attached files, one entry each, with every requirement they satisfy.

    The shape the UI needs and the shape B needs. A document carries a list of
    associations, each tagged with who said so:

        {"document_id": ..., "filename": "A-101.pdf",
         "satisfies": [{"slot_id": "floor_plan_proposed", "source": "user"},
                       {"slot_id": "site_plot_plan", "source": "suggested"}]}

    Nothing produces "suggested" yet. The field exists now so the classifier
    that will produce them has somewhere to put them, and so the UI that
    renders them differently is written and exercised before it matters —
    rather than the association list being reshaped later under a feature.
    """
    rows = (
        await db.execute(
            select(SlotFileRow).where(SlotFileRow.project_id == project_id)
            .order_by(SlotFileRow.created_at)
        )
    ).scalars().all()

    docs: dict[str, dict[str, Any]] = {}
    for r in rows:
        doc = docs.setdefault(r.path, {
            "document_id": document_id(r.path),
            "filename": r.filename,
            "size_bytes": r.size_bytes,
            "created_at": utc_iso(r.created_at),
            "satisfies": [],
            "dismissed": [],
        })
        entry = {
            "slot_id": r.slot_id,
            "source": association_source(r.source),
            "created_at": utc_iso(r.created_at),
        }
        if r.dismissed_at is not None:
            doc["dismissed"].append(r.slot_id)
        else:
            doc["satisfies"].append(entry)
    return list(docs.values())


async def set_document_slots(
    db: AsyncSession,
    project_id: str,
    doc_id: str,
    slot_ids: list[str],
    *,
    caller: Caller,
) -> Optional[list[str]]:
    """
    Set which requirements a document satisfies, as a person's decision.

    Idempotent: pass the full list you want. Adding and removing are the same
    call, which keeps the client simple and means a half-applied change is not
    representable.

    Confirming a suggestion is not a separate verb — it is including that slot
    in this list, which promotes the row to `user`. That is deliberate: a
    confirmed suggestion and a chosen association are the same claim, and
    storing them differently would leave two ways to be satisfied.

    Returns the slots whose association was removed, so the caller can put
    those slots back to unfilled. None if the document does not exist.
    """
    rows = (
        await db.execute(
            select(SlotFileRow).where(SlotFileRow.project_id == project_id)
        )
    ).scalars().all()
    mine = [r for r in rows if document_id(r.path) == doc_id]
    if not mine:
        return None

    template = mine[0]
    wanted = list(dict.fromkeys(slot_ids))
    have = {r.slot_id: r for r in mine}

    removed: list[str] = []
    for slot_id, row in have.items():
        if slot_id in wanted:
            row.source = ASSOCIATION_USER
            row.dismissed_at = None
        elif association_source(row.source) == ASSOCIATION_USER:
            await db.delete(row)
            removed.append(slot_id)

    for slot_id in wanted:
        if slot_id in have:
            continue
        db.add(SlotFileRow(
            project_id=project_id, slot_id=slot_id,
            filename=template.filename, path=template.path,
            size_bytes=template.size_bytes, source=ASSOCIATION_USER,
            uploaded_by_user_id=caller.user_id,
        ))
    await db.commit()
    return removed


async def dismiss_suggestion(
    db: AsyncSession, project_id: str, doc_id: str, slot_id: str
) -> bool:
    """
    Reject a suggested association so it stops being offered.

    Kept rather than deleted: a classifier that re-reads the same pages would
    propose it again, and asking somebody the same question twice after they
    have answered is its own kind of broken.
    """
    rows = (
        await db.execute(
            select(SlotFileRow).where(
                SlotFileRow.project_id == project_id,
                SlotFileRow.slot_id == slot_id,
            )
        )
    ).scalars().all()
    hit = next((r for r in rows if document_id(r.path) == doc_id), None)
    if hit is None or association_source(hit.source) != ASSOCIATION_SUGGESTED:
        return False
    hit.dismissed_at = datetime.now(timezone.utc)
    await db.commit()
    return True


async def stated_slot_documents(
    db: AsyncSession, project_id: str
) -> dict[str, list[str]]:
    """
    Which requirements a PERSON said each attached file covers.

    Slot id -> filenames, for `source="user"` rows only, dismissals excluded.
    This is testimony, not classification: somebody looked at the sheet, looked
    at the requirement, and said the one covers the other. `source="suggested"`
    rows are the classifier's offer and are deliberately absent — an
    unconfirmed guess must not settle a requirement, which is the whole
    separation `classify.py` was built around.

    Exists because the scanner was re-deriving this from scratch and
    disagreeing with the person who told us. A New York applicant attached
    their drawing set to the Structural Plans requirement, confirmed it, and
    the report they paid for said Structural Plans were missing.
    """
    rows = (
        await db.execute(
            select(SlotFileRow).where(
                SlotFileRow.project_id == project_id,
                SlotFileRow.dismissed_at.is_(None),
            ).order_by(SlotFileRow.slot_id, SlotFileRow.created_at)
        )
    ).scalars().all()

    stated: dict[str, list[str]] = {}
    for row in rows:
        if association_source(row.source) != ASSOCIATION_USER:
            continue
        names = stated.setdefault(row.slot_id, [])
        if row.filename not in names:
            names.append(row.filename)
    return stated


async def packet_file_paths(db: AsyncSession, project_id: str) -> list[str]:
    """
    Every attached document, in slot order — what a scan would receive.

    Deliberately NOT including the builder's own accepted drafts. Those render
    through `render.py`, which stamps every page SYNTHETIC TEST FIXTURE — NOT
    FOR SUBMITTAL, and shipping that into a paid scan of somebody's real packet
    would be worse than omitting it. A clean render path for accepted drafts is
    the missing piece; see the doc.
    """
    rows = (
        await db.execute(
            select(SlotFileRow).where(SlotFileRow.project_id == project_id)
            .order_by(SlotFileRow.slot_id, SlotFileRow.created_at)
        )
    ).scalars().all()
    # One row per (slot, file), so a combined sheet assigned to the site-plan
    # AND the floor-plan requirement appears twice — and a small residential
    # set routinely IS one sheet satisfying several requirements. Sending it
    # twice made the packet read as "2 documents", and the scanner ingested,
    # classified and charged for the same pages a second time, with every
    # finding on them counted twice over.
    #
    # Deduplicated by path, in first-seen order. Satisfying two requirements
    # with one sheet is legitimate; being two documents is not.
    seen: set[str] = set()
    paths: list[str] = []
    for row in rows:
        # A dismissed suggestion is not a reason to scan a file. If the same
        # file is attached elsewhere by a person, that row carries it in.
        if row.dismissed_at is not None:
            continue
        if row.path in seen:
            continue
        seen.add(row.path)
        paths.append(row.path)
    return paths
