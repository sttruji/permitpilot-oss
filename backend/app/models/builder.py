"""
Persistence for the AI-assisted permit builder.

Two tables. The split matters, and so does what is deliberately absent.

**`builder_projects` stores facts, slot STATE, and messages — not slots.**
The slot list is derived from `<jurisdiction>/<type>_checklist.yaml` on every
load, and only the per-slot *state* (empty / drafted / confirmed, plus its
content pointer and rationale) is stored against it. Storing the slot
definitions would freeze a copy of the checklist into every row, and the day
the checklist changes — which it does, five times in the last week — the stored
copy would silently disagree with the grader. The whole design premise is that
both halves read one file; persistence must not quietly fork it.

**`builder_drafts` stores the generated content and, crucially, the acceptance.**
An accepted draft carries a person's name and a timestamp. That is the record
of a human taking responsibility for a machine-generated sheet, and it is the
single thing in this feature that most obviously must survive a restart — the
in-memory version lost it every time uvicorn reloaded.

Drafts are kept even when their project's checklist no longer has the slot.
A row saying "Steven accepted the egress schedule on 2026-08-18" stays true
after the checklist is reorganised; deleting it to keep the schema tidy would
be destroying an audit trail to avoid a join returning None.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from ..db.base import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _as_utc(value: datetime) -> datetime:
    """
    Make a datetime comparable regardless of which database it came out of.

    SQLite ignores `DateTime(timezone=True)` and hands back naive values;
    Postgres returns aware ones. A naive value here was written by us as UTC,
    so that is what it is tagged as.
    """
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)


def utc_iso(value: Optional[datetime]) -> Optional[str]:
    """
    A timestamp as ISO-8601 UTC, ending in Z.

    Raw dict endpoints called `.isoformat()` straight on the column. SQLite has
    no native timezone type, so what comes back is naive even though it was
    written as UTC — and a naive ISO string has no offset, which a browser
    parses as LOCAL time. Some surfaces went through `_as_utc` first and some
    did not, so the project list and the review list disagreed about what day
    it was: projects showed the 25th while the reviews created minutes later
    showed the 26th.
    """
    return None if value is None else _as_utc(value).isoformat().replace(
        "+00:00", "Z"
    )


class BuilderProject(Base):
    """One permit under construction."""

    __tablename__ = "builder_projects"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: uuid.uuid4().hex[:12]
    )
    # Nullable so a project survives the account model changing shape, and so
    # the current unauthenticated dev flow can create one at all. When auth
    # lands this becomes the ownership check that these routes do not yet have.
    user_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True, index=True,
    )
    jurisdiction: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    permit_type: Mapped[str] = mapped_column(String(100), nullable=False, index=True)

    #: What the OWNER called it. Null until somebody types one, and null is the
    #: common case — the project is usually created before there is anything to
    #: name it after.
    #:
    #: Deliberately not defaulted to a derived string at write time. The natural
    #: name is the site address, and the address is not known when the project
    #: is created — it is the first thing the builder asks for. Storing
    #: "Untitled" then would freeze it, and storing the address later would make
    #: a user-typed name and a machine guess indistinguishable in the same
    #: column. `PermitProject.display_name` derives the fallback on read
    #: instead, so a project acquires a sensible label the moment the address
    #: lands and a typed name always wins. Same split as `facts.Provenance`.
    name: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)

    # JSON columns — always reassign; never mutate in place.
    #
    # facts:       {key: {value, source, note, recorded_at}}  — provenance is
    #              part of the value. A fact rehydrated without its source is a
    #              guess that has been promoted to a measurement.
    # slot_states: {slot_id: {state, content, rationale}}  — state only.
    # messages:    [{role, content, at}]
    facts: Mapped[Any] = mapped_column(JSON, nullable=False, default=dict)
    slot_states: Mapped[Any] = mapped_column(JSON, nullable=False, default=dict)
    messages: Mapped[Any] = mapped_column(JSON, nullable=False, default=list)

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )


class BuilderProjectShare(Base):
    """
    One person, other than the owner, granted access to a project.

    **Keyed on email, not user id, and never bound to one.** An invite goes to
    an address; it is resolved against the caller's address on every load. That
    costs a string compare per request and buys three things: revocation is
    instant with no cached grant to invalidate, sharing works with an engineer
    who has no account yet (the actual use case — you are inviting an outside
    professional, not a colleague), and there is no write hiding inside a read
    path to reason about.

    The consequence, stated because it is a real one: change your email and you
    lose access. That is arguably correct — the invite was to an address — but
    it will surprise somebody eventually.
    """

    __tablename__ = "builder_project_shares"
    __table_args__ = (
        UniqueConstraint("project_id", "invited_email", name="uq_builder_share"),
    )

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("builder_projects.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    #: Always stored lowercased. Matching is exact against a lowercased caller
    #: email — no normalisation beyond case, because Gmail-style dot and plus
    #: folding is a provider policy, not an identity rule, and guessing wrong
    #: about it grants access rather than denying it.
    invited_email: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    role: Mapped[str] = mapped_column(String(20), nullable=False, default="viewer")
    invited_by_user_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    #: Set rather than deleting the row, so "who had access and when" survives
    #: a revocation. A share is a permission grant; the grant having existed is
    #: a fact worth keeping.
    revoked_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    # ── Expiry ───────────────────────────────────────────────────────────────
    #
    # An UNCLAIMED invite expires. Once somebody has actually opened the
    # project, the grant is permanent until revoked.
    #
    # Be precise about what this does and does not fix. The risk it closes is a
    # mistyped address — nobody owns `engineer@example.invalid`, so nobody ever
    # opens it, and the standing grant lapses instead of sitting there forever.
    # It does NOT protect against a typo that lands on a real mailbox: that
    # person gets the invite, opens it, and now has permanent access. The email
    # tells them to ignore it if unexpected, and revocation is the remedy. An
    # expiry that also cut off people who ARE using the project would trade a
    # rare failure for a constant one.
    expires_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    #: First time this share successfully resolved to access. Also what lets the
    #: owner see "invited, never opened" — which is the state most likely to
    #: mean the address was wrong.
    first_accessed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    def is_usable(self, now: Optional[datetime] = None) -> bool:
        """
        Not revoked, and either already claimed or not yet expired.

        `_as_utc` is not defensive clutter. `DateTime(timezone=True)` is honoured
        by Postgres and quietly ignored by SQLite, which stores and returns a
        NAIVE datetime — so this comparison raises `TypeError` on the dev
        database and works fine in production, which is the worst possible way
        round. Normalising here means the two backends agree.
        """
        if self.revoked_at is not None:
            return False
        if self.first_accessed_at is not None:
            return True
        if self.expires_at is None:
            return True
        return _as_utc(now or _utcnow()) < _as_utc(self.expires_at)


class BuilderSlotAssignment(Base):
    """
    "The foundation plan is yours."

    Assignment is deliberately SEPARATE from access. A person is shared onto a
    project once and may be assigned several slots; a slot may also be nobody's
    yet. Collapsing the two would mean assigning work either granted access as a
    side effect — a surprising way to widen a permission — or required
    re-granting it per sheet.

    Assigning to somebody with no share is refused rather than auto-sharing,
    because "I gave the engineer one drawing" and "I gave the engineer the whole
    project" should not be the same click.
    """

    __tablename__ = "builder_slot_assignments"
    __table_args__ = (
        UniqueConstraint("project_id", "slot_id", name="uq_builder_slot_assignee"),
    )

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("builder_projects.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    slot_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    #: Lowercased, matched the same way a share is. One slot, one assignee —
    #: shared responsibility for a sealed drawing is nobody's responsibility.
    assignee_email: Mapped[str] = mapped_column(String(255), nullable=False, index=True)
    note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    assigned_by_user_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )

    # ── Completion ───────────────────────────────────────────────────────────
    #
    # Marking an assignment done and delivering the sheet are the SAME action.
    # A tick box that does not carry a file records that somebody says they
    # finished, which is not the same as the packet having the drawing in it —
    # and the packet is the thing that gets submitted.
    completed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    completed_by_user_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )


class BuilderSlotFile(Base):
    """
    A real document attached to a slot.

    Until this existed the builder tracked STATE and held no content, which
    meant "run a scan on my packet" could only ever have scanned the data
    sheets it drafts itself — no floor plans, no elevations, no foundation. The
    scan would have correctly reported everything missing, which is a paid
    report saying what the builder already said for free.
    """

    __tablename__ = "builder_slot_files"

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("builder_projects.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    slot_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    #: Path on disk. Same storage the review pipeline reads, so a packet can be
    #: handed to a scan without copying anything.
    path: Mapped[str] = mapped_column(Text, nullable=False)
    size_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    #: Who says this file satisfies this slot.
    #:
    #: "user"      — somebody chose it. This is what makes a slot PROVIDED.
    #: "suggested" — a classifier thinks the pages cover it. An OFFER, never a
    #:               satisfaction, and it shows as one until a person confirms.
    #:
    #: One physical sheet routinely covers several requirements — a small
    #: residential set puts site plan, floor plans and a foundation detail on
    #: one page — and the builder credited only the slot the upload was
    #: addressed to. There is one row per (file, slot), which the schema always
    #: allowed; nothing populated more than one.
    #:
    #: NULL on rows written before this column existed, and those were all
    #: user-chosen, so readers treat NULL as "user".
    source: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)
    #: When a person rejected a suggestion, so it does not come back.
    dismissed_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    uploaded_by_user_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )


#: How a file/slot association came to be. NULL means "user" — see above.
ASSOCIATION_USER = "user"
ASSOCIATION_SUGGESTED = "suggested"


def association_source(value: Optional[str]) -> str:
    """Read a stored source, defaulting the pre-column rows to user-chosen."""
    return value or ASSOCIATION_USER


class BuilderDraft(Base):
    """
    One generated sheet, and who took responsibility for it.

    Unique on (project_id, slot_id): re-drafting a slot replaces the proposal
    rather than accumulating a pile of them. An ACCEPTED draft being replaced is
    a different question — `repository.save_draft` refuses that rather than
    letting a fresh proposal silently overwrite somebody's signature.
    """

    __tablename__ = "builder_drafts"
    __table_args__ = (
        UniqueConstraint("project_id", "slot_id", name="uq_builder_draft_slot"),
    )

    id: Mapped[str] = mapped_column(
        String(36), primary_key=True, default=lambda: str(uuid.uuid4())
    )
    project_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("builder_projects.id", ondelete="CASCADE"),
        nullable=False, index=True,
    )
    slot_id: Mapped[str] = mapped_column(String(100), nullable=False, index=True)
    title: Mapped[str] = mapped_column(Text, nullable=False, default="")

    blocks: Mapped[Any] = mapped_column(JSON, nullable=False, default=list)
    derived_from: Mapped[Any] = mapped_column(JSON, nullable=False, default=list)
    assumptions: Mapped[Any] = mapped_column(JSON, nullable=False, default=list)
    verify_before_submitting: Mapped[Any] = mapped_column(
        JSON, nullable=False, default=list
    )

    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="proposed", index=True
    )
    schematic_only: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False
    )

    # The acceptance record — two columns, because they are two different facts
    # and collapsing them would lose the more important one.
    #
    #   accepted_by         a name somebody TYPED. "Jane Smith, PE". A CLAIM.
    #   accepted_by_user_id who was actually authenticated when they clicked.
    #                       A FACT, and the only one of the pair that cannot be
    #                       invented by the person making it.
    #
    # Keeping both is deliberate. The typed label is genuinely useful — the
    # person accepting is often recording that a licensed professional signed
    # off, which they are entitled to assert — but it is an assertion, and the
    # system records who made it. Forcing the label to equal the account name
    # would throw away the assertion; dropping the user id would leave only the
    # assertion. Same shape as `facts.Provenance`: the value and where it came
    # from are separate things.
    accepted_by: Mapped[Optional[str]] = mapped_column(String(200), nullable=True)
    accepted_by_user_id: Mapped[Optional[str]] = mapped_column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True, index=True,
    )
    accepted_at: Mapped[Optional[datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=_utcnow, onupdate=_utcnow
    )
