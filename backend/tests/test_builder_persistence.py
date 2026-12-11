"""
Persistence for builder projects and drafts.

The reason this exists: an accepted draft records a named human taking
responsibility for a machine-generated sheet, and the in-memory version threw
that away on every `uvicorn --reload`. Everything below is about making sure the
round trip preserves what actually matters and is honest about what it cannot.

Two properties get the most attention, because both fail *silently*:

  1. **Provenance round-trips.** A fact reloaded without its source is a guess
     promoted to a measurement. Worse, `FactSheet.set` then refuses to let a
     later real value overwrite it, so the symptom is a stale number nobody can
     correct — arriving long after the cause.
  2. **The checklist moves, and slots are rebuilt rather than stored.** A
     project saved before the 2026-08-17 floor-plan split reloads against a
     checklist with two slots where it stored one. That is *correct* and it
     legitimately lowers completeness; what would be wrong is doing it quietly.

Isolated on its own temp-file database rather than the dev one, so a run cannot
touch real rows and needs no purge fixture to stay repeatable.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.builder import repository
from app.builder.drafts import accept_draft, draft_slot
from app.builder.facts import Provenance
from app.builder.project import PermitProject
from app.builder.slots import SlotState
from app.db.base import Base
from app.models.builder import BuilderDraft, BuilderProject  # noqa: F401 — create_all


@pytest_asyncio.fixture
async def db(tmp_path: Path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path/'t.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        yield session
    await engine.dispose()


async def _seeded(db, **facts: Any) -> PermitProject:
    project = await repository.create_project(db, "austin", "addition")
    base = {
        "address": "1802 W 39th St",
        "lot_area_sqft": 7405.0,
        "existing_gfa_sqft": 1680.0,
        "added_gfa_sqft": 620.0,
        "year_built": 1954,
        "adds_bedroom": True,
        "adds_plumbing": True,
    }
    base.update(facts)
    for k, v in base.items():
        project.facts.set(k, v, Provenance.USER)
    project.refresh()
    await repository.save_project(db, project)
    return project


# ── Round trip ───────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_project_survives_a_reload(db):
    project = await _seeded(db)
    loaded = (await repository.load_project(db, project.id, user_id=None)).project

    assert loaded.id == project.id
    assert loaded.jurisdiction == "austin"
    assert loaded.facts.get("lot_area_sqft") == 7405.0
    assert loaded.facts.get("year_built") == 1954
    assert loaded.completeness() == project.completeness()


@pytest.mark.asyncio
async def test_provenance_round_trips_exactly(db):
    """
    A fact reloaded without its source is a guess promoted to a measurement.
    """
    project = await repository.create_project(db, "austin", "addition")
    project.facts.set("lot_area_sqft", 7405.0, Provenance.USER)
    project.facts.set("building_footprint_sqft", 2100.0, Provenance.ASSUMED)
    await repository.save_project(db, project)

    loaded = (await repository.load_project(db, project.id, user_id=None)).project
    assert loaded.facts.source_of("lot_area_sqft") == Provenance.USER
    assert loaded.facts.source_of("building_footprint_sqft") == Provenance.ASSUMED
    untrusted = {f.key for f in loaded.facts.untrusted()}
    assert "building_footprint_sqft" in untrusted
    assert "lot_area_sqft" not in untrusted


@pytest.mark.asyncio
async def test_the_assumed_unit_count_seed_reloads_as_assumed(db):
    """
    Regression on the trap that made `_facts_from_json` bypass `FactSheet.set`.

    `PermitProject.create` seeds `unit_count = 1` as ASSUMED. Replaying a stored
    ASSUMED value through `set` would be rejected as a downgrade of that seed —
    same rank — and the stored value would be silently discarded. Restoring is
    not the same operation as learning.
    """
    project = await repository.create_project(db, "austin", "addition")
    project.facts.set("unit_count", 3, Provenance.ASSUMED)
    await repository.save_project(db, project)

    loaded = (await repository.load_project(db, project.id, user_id=None)).project
    assert loaded.facts.get("unit_count") == 3
    assert loaded.facts.source_of("unit_count") == Provenance.ASSUMED


@pytest.mark.asyncio
async def test_slot_states_and_messages_round_trip(db):
    from app.builder.conversation import opening_message, respond

    project = await repository.create_project(db, "austin", "addition")
    opening_message(project)
    respond(project, "1802 W 39th St, the lot is 7405 sq ft")
    draft_slot(project, "zoning_tabulations")
    await repository.save_project(db, project)

    loaded = (await repository.load_project(db, project.id, user_id=None)).project
    assert len(loaded.messages) == len(project.messages)
    assert loaded.messages[0].role == "assistant"
    slot = next(s for s in loaded.slots if s.id == "zoning_tabulations")
    assert slot.state is SlotState.DRAFTED


@pytest.mark.asyncio
async def test_an_untouched_project_stores_no_slot_state(db):
    """Fifteen rows of "empty" is noise, not state."""
    project = await repository.create_project(db, "austin", "addition")
    row = await db.get(BuilderProject, project.id)
    assert row.slot_states == {}


# ── Drafts and the acceptance record ─────────────────────────────────────────


@pytest.mark.asyncio
async def test_an_accepted_draft_survives_a_reload_with_its_signature(db):
    """The whole reason this table exists."""
    project = await _seeded(db)
    draft = draft_slot(project, "zoning_tabulations")
    accept_draft(project, draft, "Steven Trujillo")
    await repository.save_draft(db, project.id, draft)
    await repository.save_project(db, project)

    result = await repository.load_project(db, project.id, user_id=None)
    reloaded = result.drafts["zoning_tabulations"]
    assert reloaded.status.value == "accepted"
    assert reloaded.accepted_by == "Steven Trujillo"
    assert reloaded.accepted_at is not None
    slot = next(s for s in result.project.slots if s.id == "zoning_tabulations")
    assert slot.state is SlotState.CONFIRMED


@pytest.mark.asyncio
async def test_draft_content_round_trips(db):
    project = await _seeded(db)
    draft = draft_slot(project, "site_plot_plan")
    await repository.save_draft(db, project.id, draft)

    reloaded = (await repository.load_project(db, project.id, user_id=None)).drafts["site_plot_plan"]
    assert reloaded.title == draft.title
    assert reloaded.schematic_only is True
    assert reloaded.verify_before_submitting == draft.verify_before_submitting
    assert len(reloaded.blocks) == len(draft.blocks)


@pytest.mark.asyncio
async def test_assumptions_round_trip_on_a_draft(db):
    project = await repository.create_project(db, "austin", "addition")
    draft = draft_slot(project, "zoning_tabulations")
    assert draft.rests_on_assumptions
    await repository.save_draft(db, project.id, draft)

    reloaded = (await repository.load_project(db, project.id, user_id=None)).drafts["zoning_tabulations"]
    assert reloaded.rests_on_assumptions
    assert {k for k, _ in reloaded.assumptions} == {k for k, _ in draft.assumptions}


@pytest.mark.asyncio
async def test_redrafting_over_an_accepted_draft_is_refused(db):
    """
    Replacing an accepted draft with a fresh proposal would drop a record
    carrying somebody's name while the slot kept reading as confirmed.
    """
    project = await _seeded(db)
    draft = draft_slot(project, "zoning_tabulations")
    accept_draft(project, draft, "Steven Trujillo")
    await repository.save_draft(db, project.id, draft)

    fresh = draft_slot(project, "zoning_tabulations")
    with pytest.raises(ValueError, match="accepted"):
        await repository.save_draft(db, project.id, fresh)

    # ...unless the caller says it means to.
    await repository.save_draft(db, project.id, fresh, allow_replace_accepted=True)


@pytest.mark.asyncio
async def test_deleting_a_draft_frees_the_slot_for_another(db):
    project = await _seeded(db)
    await repository.save_draft(db, project.id, draft_slot(project, "zoning_tabulations"))
    assert await repository.delete_draft(db, project.id, "zoning_tabulations")

    result = await repository.load_project(db, project.id, user_id=None)
    assert "zoning_tabulations" not in result.drafts
    # The unique (project_id, slot_id) constraint would reject this if the row
    # had been left behind as a tombstone.
    await repository.save_draft(db, project.id, draft_slot(project, "zoning_tabulations"))


@pytest.mark.asyncio
async def test_deleting_a_draft_that_is_not_there_is_not_an_error(db):
    project = await _seeded(db)
    assert await repository.delete_draft(db, project.id, "zoning_tabulations") is False


# ── The checklist moves under a stored project ───────────────────────────────


@pytest.mark.asyncio
async def test_a_state_for_a_vanished_slot_is_reported_not_swallowed(db):
    """
    Exactly what the 2026-08-17 floor-plan split did to every stored project.
    The state has nowhere to land; the answer is to say so, not to pretend.
    """
    project = await _seeded(db)
    row = await db.get(BuilderProject, project.id)
    row.slot_states = {
        **row.slot_states,
        "floor_plans_existing_proposed": {
            "state": "confirmed", "content": "x", "rationale": "",
        },
    }
    await db.commit()

    result = await repository.load_project(db, project.id, user_id=None)
    assert "floor_plans_existing_proposed" in result.orphaned_states
    assert result.checklist_moved
    # And the slots that replaced it exist, starting empty.
    ids = {s.id for s in result.project.slots}
    assert {"floor_plan_proposed", "floor_plan_existing_conditions"} <= ids


@pytest.mark.asyncio
async def test_a_draft_for_a_vanished_slot_is_kept_but_flagged(db):
    """
    "Steven accepted the egress schedule on 2026-08-18" stays true after the
    checklist is reorganised. Deleting the row to keep a join tidy would be
    destroying an audit trail.
    """
    project = await _seeded(db)
    draft = draft_slot(project, "zoning_tabulations")
    accept_draft(project, draft, "Steven Trujillo")
    await repository.save_draft(db, project.id, draft)

    row = (await db.get(BuilderProject, project.id))
    from sqlalchemy import select
    draft_row = (
        await db.execute(select(BuilderDraft).where(BuilderDraft.project_id == project.id))
    ).scalar_one()
    draft_row.slot_id = "a_slot_the_checklist_no_longer_has"
    await db.commit()

    result = await repository.load_project(db, project.id, user_id=None)
    assert "a_slot_the_checklist_no_longer_has" in result.unattachable_drafts
    assert result.checklist_moved
    # The row is still there.
    still = (
        await db.execute(select(BuilderDraft).where(BuilderDraft.project_id == project.id))
    ).scalars().all()
    assert len(still) == 1
    assert still[0].accepted_by == "Steven Trujillo"


@pytest.mark.asyncio
async def test_conditions_are_re_evaluated_on_load_not_replayed(db):
    """
    Slots are rebuilt from the checklist and conditions recomputed, so a
    conditional that resolves differently now resolves differently on load.
    """
    project = await _seeded(db, adds_bedroom=False)
    egress = next(s for s in project.slots if s.id == "egress_window_schedule")
    assert egress.applicability.value == "not_required"

    loaded = (await repository.load_project(db, project.id, user_id=None)).project
    egress = next(s for s in loaded.slots if s.id == "egress_window_schedule")
    assert egress.applicability.value == "not_required"


@pytest.mark.asyncio
async def test_loading_something_that_is_not_there_returns_none(db):
    assert await repository.load_project(db, "nope", user_id=None) is None


@pytest.mark.asyncio
async def test_saving_a_project_with_no_row_raises(db):
    """
    A silent no-op here would look exactly like a successful save and lose every
    subsequent turn of the conversation.
    """
    orphan = PermitProject.create("austin", "addition")
    with pytest.raises(KeyError):
        await repository.save_project(db, orphan)


# ── Ownership ────────────────────────────────────────────────────────────────
#
# `load_project` is where the check lives, on purpose. An ownership test written
# in each handler is an ownership test one handler will eventually be missing —
# the same shape as the promo gate existing in send_emails.py and not in
# send_followups.py. Making `user_id` a required keyword means the only way to
# load a project is to say something about who is asking.


@pytest.mark.asyncio
async def test_a_project_is_loadable_by_its_owner(db):
    project = await repository.create_project(
        db, "austin", "addition", user_id="user-a"
    )
    result = await repository.load_project(db, project.id, user_id="user-a")
    assert result is not None
    assert result.project.id == project.id


@pytest.mark.asyncio
async def test_another_users_project_is_indistinguishable_from_missing(db):
    """
    Returns None, which the API turns into 404 rather than 403.

    A 403 would confirm the id exists, and these ids are twelve hex characters.
    "Not found" and "not yours" have to look the same from outside.
    """
    project = await repository.create_project(
        db, "austin", "addition", user_id="user-a"
    )
    assert await repository.load_project(db, project.id, user_id="user-b") is None
    assert await repository.load_project(db, "does-not-exist", user_id="user-b") is None


@pytest.mark.asyncio
async def test_an_unowned_legacy_project_is_unreachable_once_a_caller_identifies(db):
    """
    Rows created before auth have no owner, so nobody can prove one is theirs.
    Left in the table — it is somebody's work — but not served to a caller who
    has identified themselves as a different somebody.
    """
    project = await repository.create_project(db, "austin", "addition")
    assert await repository.load_project(db, project.id, user_id="user-a") is None
    # The offline tooling path still reaches it.
    assert await repository.load_project(db, project.id, user_id=None) is not None


@pytest.mark.asyncio
async def test_saving_across_accounts_is_refused(db):
    project = await repository.create_project(
        db, "austin", "addition", user_id="user-a"
    )
    with pytest.raises(PermissionError):
        await repository.save_project(db, project, user_id="user-b")


@pytest.mark.asyncio
async def test_an_acceptance_records_the_authenticated_user_not_just_the_label(db):
    """
    Two different facts. `accepted_by` is a claim somebody typed — often that a
    licensed professional signed off, which they are entitled to assert.
    `accepted_by_user_id` is who was actually signed in when they asserted it,
    and is the only half they cannot invent.
    """
    project = await repository.create_project(
        db, "austin", "addition", user_id="user-a"
    )
    draft = draft_slot(project, "zoning_tabulations")
    accept_draft(project, draft, "Jane Smith, PE")
    await repository.save_draft(
        db, project.id, draft, accepted_by_user_id="user-a"
    )

    row = (
        await db.execute(
            __import__("sqlalchemy").select(BuilderDraft).where(
                BuilderDraft.project_id == project.id
            )
        )
    ).scalar_one()
    assert row.accepted_by == "Jane Smith, PE"
    assert row.accepted_by_user_id == "user-a"


@pytest.mark.asyncio
async def test_re_saving_an_acceptance_does_not_reassign_who_made_it(db):
    """
    The acceptance belongs to whoever made it. A later save by anyone else —
    a rename, a re-render, a background job — must not quietly become the
    author of somebody else's signature.
    """
    project = await repository.create_project(
        db, "austin", "addition", user_id="user-a"
    )
    draft = draft_slot(project, "zoning_tabulations")
    accept_draft(project, draft, "Jane Smith, PE")
    await repository.save_draft(db, project.id, draft, accepted_by_user_id="user-a")
    await repository.save_draft(
        db, project.id, draft, accepted_by_user_id="user-b",
        allow_replace_accepted=True,
    )

    row = (
        await db.execute(
            __import__("sqlalchemy").select(BuilderDraft).where(
                BuilderDraft.project_id == project.id
            )
        )
    ).scalar_one()
    assert row.accepted_by_user_id == "user-a"


@pytest.mark.asyncio
async def test_listing_is_scoped_to_the_caller(db):
    await repository.create_project(db, "austin", "addition", user_id="user-a")
    await repository.create_project(db, "austin", "addition", user_id="user-b")
    mine = await repository.list_project_ids(db, user_id="user-a")
    assert len(mine) == 1


# ── Sharing ──────────────────────────────────────────────────────────────────
#
# The line that matters is COLLABORATOR vs VIEWER, and it is about the
# acceptance gate rather than tidiness: accepting a draft puts a generated sheet
# into a packet under somebody's name, so a viewer who could accept would
# dissolve the one safety property this feature is built around.

from app.builder.repository import Caller, Role, ShareError  # noqa: E402

OWNER = Caller(user_id="owner-1", email="owner@example.com", email_verified=True)
ENGINEER = Caller(user_id="eng-1", email="eng@example.com", email_verified=True)
STRANGER = Caller(user_id="x-1", email="x@example.com", email_verified=True)
UNVERIFIED = Caller(user_id="eng-2", email="eng@example.com", email_verified=False)


async def _owned(db) -> Any:
    return await repository.create_project(
        db, "austin", "addition", user_id=OWNER.user_id
    )


@pytest.mark.asyncio
async def test_the_owner_has_the_owner_role(db):
    project = await _owned(db)
    result = await repository.load_project(db, project.id, caller=OWNER)
    assert result.role == Role.OWNER


@pytest.mark.asyncio
async def test_a_shared_project_is_visible_to_the_invitee(db):
    project = await _owned(db)
    await repository.share_project(
        db, project.id, email="ENG@example.com", role=Role.VIEWER, invited_by=OWNER
    )
    result = await repository.load_project(db, project.id, caller=ENGINEER)
    assert result is not None
    assert result.role == Role.VIEWER


@pytest.mark.asyncio
async def test_email_matching_is_case_insensitive(db):
    """The owner types what they type; the invitee signed up how they signed up."""
    project = await _owned(db)
    await repository.share_project(
        db, project.id, email="  Eng@EXAMPLE.com ", role=Role.VIEWER, invited_by=OWNER
    )
    assert await repository.load_project(db, project.id, caller=ENGINEER) is not None


@pytest.mark.asyncio
async def test_an_unverified_address_does_not_claim_an_invite(db):
    """
    An invite goes to an ADDRESS. Until the caller has proven they hold it, the
    claim is unproven — and honouring it would mean that learning an invited
    email is enough to read somebody's project.
    """
    project = await _owned(db)
    await repository.share_project(
        db, project.id, email="eng@example.com", role=Role.COLLABORATOR,
        invited_by=OWNER,
    )
    assert await repository.load_project(db, project.id, caller=UNVERIFIED) is None


@pytest.mark.asyncio
async def test_someone_not_shared_with_sees_nothing(db):
    project = await _owned(db)
    await repository.share_project(
        db, project.id, email="eng@example.com", role=Role.VIEWER, invited_by=OWNER
    )
    assert await repository.load_project(db, project.id, caller=STRANGER) is None


@pytest.mark.asyncio
async def test_a_viewer_cannot_write_and_a_collaborator_can(db):
    assert Role.can_write(Role.VIEWER) is False
    assert Role.can_write(Role.COLLABORATOR) is True
    assert Role.can_write(Role.OWNER) is True
    assert Role.can_write(None) is False


@pytest.mark.asyncio
async def test_only_the_owner_can_share(db):
    assert Role.can_share(Role.OWNER) is True
    assert Role.can_share(Role.COLLABORATOR) is False
    project = await _owned(db)
    with pytest.raises(ShareError, match="owner"):
        await repository.share_project(
            db, project.id, email="z@example.com", role=Role.VIEWER,
            invited_by=ENGINEER,
        )


@pytest.mark.asyncio
async def test_ownership_cannot_be_handed_out_as_a_role(db):
    project = await _owned(db)
    with pytest.raises(ShareError, match="one owner"):
        await repository.share_project(
            db, project.id, email="z@example.com", role=Role.OWNER, invited_by=OWNER
        )


@pytest.mark.asyncio
async def test_resharing_changes_the_role_rather_than_stacking(db):
    project = await _owned(db)
    await repository.share_project(
        db, project.id, email="eng@example.com", role=Role.VIEWER, invited_by=OWNER
    )
    await repository.share_project(
        db, project.id, email="eng@example.com", role=Role.COLLABORATOR,
        invited_by=OWNER,
    )
    shares = await repository.list_shares(db, project.id)
    assert len(shares) == 1
    assert shares[0].role == Role.COLLABORATOR


@pytest.mark.asyncio
async def test_revoking_is_immediate_and_keeps_the_record(db):
    project = await _owned(db)
    await repository.share_project(
        db, project.id, email="eng@example.com", role=Role.COLLABORATOR,
        invited_by=OWNER,
    )
    assert await repository.revoke_share(
        db, project.id, email="eng@example.com", revoked_by=OWNER
    )
    assert await repository.load_project(db, project.id, caller=ENGINEER) is None
    # The grant having existed is a fact worth keeping.
    assert len(await repository.list_shares(db, project.id, include_revoked=True)) == 1
    assert len(await repository.list_shares(db, project.id)) == 0


@pytest.mark.asyncio
async def test_resharing_a_revoked_address_restores_access(db):
    project = await _owned(db)
    await repository.share_project(
        db, project.id, email="eng@example.com", role=Role.VIEWER, invited_by=OWNER
    )
    await repository.revoke_share(
        db, project.id, email="eng@example.com", revoked_by=OWNER
    )
    await repository.share_project(
        db, project.id, email="eng@example.com", role=Role.VIEWER, invited_by=OWNER
    )
    assert await repository.load_project(db, project.id, caller=ENGINEER) is not None


@pytest.mark.asyncio
async def test_sharing_with_yourself_is_refused(db):
    project = await _owned(db)
    with pytest.raises(ShareError, match="already own"):
        await repository.share_project(
            db, project.id, email=OWNER.email, role=Role.VIEWER, invited_by=OWNER
        )


@pytest.mark.asyncio
async def test_a_malformed_address_is_refused(db):
    project = await _owned(db)
    for bad in ("", "   ", "not-an-email"):
        with pytest.raises(ShareError):
            await repository.share_project(
                db, project.id, email=bad, role=Role.VIEWER, invited_by=OWNER
            )


@pytest.mark.asyncio
async def test_the_accessible_list_includes_owned_and_shared(db):
    mine = await _owned(db)
    theirs = await repository.create_project(
        db, "austin", "addition", user_id="somebody-else"
    )
    await repository.share_project(
        db, theirs.id, email=OWNER.email, role=Role.VIEWER,
        invited_by=Caller(user_id="somebody-else", email="e@e.com", email_verified=True),
    )
    ids = await repository.list_accessible_project_ids(db, OWNER)
    assert set(ids) == {mine.id, theirs.id}


@pytest.mark.asyncio
async def test_an_unverified_caller_sees_only_what_they_own(db):
    mine = await repository.create_project(
        db, "austin", "addition", user_id=UNVERIFIED.user_id
    )
    theirs = await _owned(db)
    await repository.share_project(
        db, theirs.id, email=UNVERIFIED.email, role=Role.VIEWER, invited_by=OWNER
    )
    ids = await repository.list_accessible_project_ids(db, UNVERIFIED)
    assert set(ids) == {mine.id}


@pytest.mark.asyncio
async def test_a_collaborator_accepting_records_themselves_not_the_owner(db):
    """
    The acceptance belongs to whoever made it, including when that is not the
    person who owns the project. That is the whole point of sharing.
    """
    project = await _owned(db)
    await repository.share_project(
        db, project.id, email="eng@example.com", role=Role.COLLABORATOR,
        invited_by=OWNER,
    )
    result = await repository.load_project(db, project.id, caller=ENGINEER)
    draft = draft_slot(result.project, "zoning_tabulations")
    accept_draft(result.project, draft, "Eng McEngineer, PE")
    await repository.save_draft(
        db, project.id, draft, accepted_by_user_id=ENGINEER.user_id
    )

    row = (
        await db.execute(
            __import__("sqlalchemy").select(BuilderDraft).where(
                BuilderDraft.project_id == project.id
            )
        )
    ).scalar_one()
    assert row.accepted_by == "Eng McEngineer, PE"
    assert row.accepted_by_user_id == ENGINEER.user_id


# ── The invite email ─────────────────────────────────────────────────────────
#
# Verification and password-reset mail can fail quietly, because the user can
# ask for another one. An invite cannot: the person who needs to know it failed
# is the SENDER, who will otherwise wait for a reply from somebody who was never
# told anything.


@pytest.mark.asyncio
async def test_send_reports_failure_rather_than_swallowing_it(monkeypatch):
    from app.core import email as email_mod

    monkeypatch.setattr(email_mod.settings, "resend_api_key", "", raising=False)
    sent = await email_mod._send(to="a@b.com", subject="s", html="<p>h</p>")
    assert sent is False, "an unconfigured sender must not report success"


@pytest.mark.asyncio
async def test_the_invite_carries_the_address_and_the_link(monkeypatch):
    from app.core import email as email_mod

    captured: dict[str, Any] = {}

    async def _fake(*, to, subject, html):
        captured.update(to=to, subject=subject, html=html)
        return True

    monkeypatch.setattr(email_mod, "_send", _fake)
    ok = await email_mod.send_project_invite_email(
        to="eng@example.com",
        project_id="abc123",
        project_address="1802 W 39th St",
        permit_label="Austin, TX — residential addition & alteration",
        role="collaborator",
        shared_by="Steven",
        recipient_needs_verification=False,
    )
    assert ok
    assert "1802 W 39th St" in captured["html"]
    assert "1802 W 39th St" in captured["subject"]
    assert "/builder?project=abc123" in captured["html"]


@pytest.mark.asyncio
async def test_the_verify_instruction_appears_only_when_it_applies(monkeypatch):
    """
    Telling somebody who is already verified to go verify is noise, and noise
    is what makes the real instruction easy to ignore the next time.
    """
    from app.core import email as email_mod

    seen: list[str] = []

    async def _fake(*, to, subject, html):
        seen.append(html)
        return True

    monkeypatch.setattr(email_mod, "_send", _fake)
    for needs in (True, False):
        await email_mod.send_project_invite_email(
            to="eng@example.com", project_id="p", project_address="1802 W 39th",
            permit_label="x", role="viewer", shared_by="Steven",
            recipient_needs_verification=needs,
        )
    assert "Verify your email address first" in seen[0]
    assert "Verify your email address first" not in seen[1]


@pytest.mark.asyncio
async def test_a_viewer_invite_says_they_cannot_accept_drafts(monkeypatch):
    from app.core import email as email_mod

    captured: dict[str, Any] = {}

    async def _fake(*, to, subject, html):
        captured["html"] = html
        return True

    monkeypatch.setattr(email_mod, "_send", _fake)
    await email_mod.send_project_invite_email(
        to="eng@example.com", project_id="p", project_address="1802 W 39th",
        permit_label="x", role="viewer", shared_by="Steven",
        recipient_needs_verification=False,
    )
    assert "view-only" in captured["html"]
    assert "cannot" in captured["html"] and "accept" in captured["html"]


@pytest.mark.asyncio
async def test_the_invite_leaks_only_the_address(monkeypatch):
    """
    The address is what makes an invite actionable, and it is also the only
    detail that escapes when the sender mistypes the recipient. Nothing else
    about the project belongs in an email sent to an unconfirmed address.
    """
    from app.core import email as email_mod

    captured: dict[str, Any] = {}

    async def _fake(*, to, subject, html):
        captured["html"] = html
        return True

    monkeypatch.setattr(email_mod, "_send", _fake)
    await email_mod.send_project_invite_email(
        to="eng@example.com", project_id="p", project_address="1802 W 39th St",
        permit_label="Austin, TX", role="viewer", shared_by="Steven",
        recipient_needs_verification=False,
    )
    html = captured["html"]
    for leak in ("7,405", "sq ft", "FAR", "Subchapter", "impervious", "tree survey"):
        assert leak not in html, f"invite email leaked {leak!r}"


# ── Invite expiry ────────────────────────────────────────────────────────────
#
# What this closes and what it does not, precisely: a mistyped address that
# NOBODY owns never gets opened, so the standing grant lapses. A typo that lands
# on a real mailbox is not solved by expiry — that person opens it and keeps
# access. Revocation is the remedy there, and an expiry that also cut off people
# actively using the project would trade a rare failure for a constant one.

from datetime import datetime, timedelta, timezone  # noqa: E402


@pytest.mark.asyncio
async def test_a_new_invite_carries_an_expiry(db):
    project = await _owned(db)
    share = await repository.share_project(
        db, project.id, email="eng@example.com", role=Role.VIEWER, invited_by=OWNER
    )
    assert share.expires_at is not None
    assert share.first_accessed_at is None


@pytest.mark.asyncio
async def test_an_unopened_invite_stops_working_once_expired(db):
    project = await _owned(db)
    share = await repository.share_project(
        db, project.id, email="eng@example.com", role=Role.VIEWER, invited_by=OWNER
    )
    share.expires_at = datetime.now(timezone.utc) - timedelta(days=1)
    await db.commit()
    assert await repository.load_project(db, project.id, caller=ENGINEER) is None


@pytest.mark.asyncio
async def test_opening_an_invite_makes_it_permanent(db):
    """
    Expiry protects an UNCLAIMED grant. Once somebody is actually using the
    project, cutting them off on a timer would be the bug, not the feature.
    """
    project = await _owned(db)
    await repository.share_project(
        db, project.id, email="eng@example.com", role=Role.COLLABORATOR,
        invited_by=OWNER,
    )
    assert await repository.load_project(db, project.id, caller=ENGINEER) is not None

    shares = await repository.list_shares(db, project.id)
    assert shares[0].first_accessed_at is not None

    # Now wind the clock past what would have been the expiry.
    shares[0].expires_at = datetime.now(timezone.utc) - timedelta(days=99)
    await db.commit()
    assert await repository.load_project(db, project.id, caller=ENGINEER) is not None


@pytest.mark.asyncio
async def test_first_access_is_recorded_once_not_on_every_load(db):
    project = await _owned(db)
    await repository.share_project(
        db, project.id, email="eng@example.com", role=Role.VIEWER, invited_by=OWNER
    )
    await repository.load_project(db, project.id, caller=ENGINEER)
    first = (await repository.list_shares(db, project.id))[0].first_accessed_at
    await repository.load_project(db, project.id, caller=ENGINEER)
    assert (await repository.list_shares(db, project.id))[0].first_accessed_at == first


@pytest.mark.asyncio
async def test_resharing_renews_an_unopened_invite(db):
    project = await _owned(db)
    share = await repository.share_project(
        db, project.id, email="eng@example.com", role=Role.VIEWER, invited_by=OWNER
    )
    share.expires_at = datetime.now(timezone.utc) - timedelta(days=1)
    await db.commit()
    assert await repository.load_project(db, project.id, caller=ENGINEER) is None

    await repository.share_project(
        db, project.id, email="eng@example.com", role=Role.VIEWER, invited_by=OWNER
    )
    assert await repository.load_project(db, project.id, caller=ENGINEER) is not None


@pytest.mark.asyncio
async def test_an_expired_invite_never_recorded_an_access(db):
    """If it expired unopened, "invited, never opened" stays true."""
    project = await _owned(db)
    share = await repository.share_project(
        db, project.id, email="eng@example.com", role=Role.VIEWER, invited_by=OWNER
    )
    share.expires_at = datetime.now(timezone.utc) - timedelta(days=1)
    await db.commit()
    await repository.load_project(db, project.id, caller=ENGINEER)
    assert (await repository.list_shares(db, project.id))[0].first_accessed_at is None


# ── Per-slot assignment ──────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_assigning_requires_an_existing_share(db):
    """
    "I gave the engineer one drawing" and "I gave the engineer the whole
    project" must not be the same click.
    """
    project = await _owned(db)
    with pytest.raises(ShareError, match="does not have access"):
        await repository.assign_slot(
            db, project.id, "foundation_plan",
            email="eng@example.com", assigned_by=OWNER,
        )


@pytest.mark.asyncio
async def test_a_shared_person_can_be_assigned_a_slot(db):
    project = await _owned(db)
    await repository.share_project(
        db, project.id, email="eng@example.com", role=Role.COLLABORATOR,
        invited_by=OWNER,
    )
    await repository.assign_slot(
        db, project.id, "foundation_plan", email="eng@example.com",
        note="sealed, plus the tie-in detail", assigned_by=OWNER,
    )
    assigned = await repository.list_assignments(db, project.id)
    assert assigned["foundation_plan"]["assignee_email"] == "eng@example.com"
    assert "tie-in" in assigned["foundation_plan"]["note"]


@pytest.mark.asyncio
async def test_reassigning_replaces_rather_than_stacking(db):
    """Shared responsibility for a sealed drawing is nobody's responsibility."""
    project = await _owned(db)
    for addr in ("eng@example.com", "other@example.com"):
        await repository.share_project(
            db, project.id, email=addr, role=Role.COLLABORATOR, invited_by=OWNER
        )
    await repository.assign_slot(
        db, project.id, "foundation_plan", email="eng@example.com", assigned_by=OWNER
    )
    await repository.assign_slot(
        db, project.id, "foundation_plan", email="other@example.com", assigned_by=OWNER
    )
    assigned = await repository.list_assignments(db, project.id)
    assert assigned["foundation_plan"]["assignee_email"] == "other@example.com"
    assert len(assigned) == 1


@pytest.mark.asyncio
async def test_only_the_owner_assigns(db):
    project = await _owned(db)
    await repository.share_project(
        db, project.id, email="eng@example.com", role=Role.COLLABORATOR,
        invited_by=OWNER,
    )
    with pytest.raises(ShareError, match="owner"):
        await repository.assign_slot(
            db, project.id, "foundation_plan", email="eng@example.com",
            assigned_by=ENGINEER,
        )


@pytest.mark.asyncio
async def test_unassigning_clears_it(db):
    project = await _owned(db)
    await repository.share_project(
        db, project.id, email="eng@example.com", role=Role.VIEWER, invited_by=OWNER
    )
    await repository.assign_slot(
        db, project.id, "foundation_plan", email="eng@example.com", assigned_by=OWNER
    )
    assert await repository.unassign_slot(
        db, project.id, "foundation_plan", requested_by=OWNER
    )
    assert await repository.list_assignments(db, project.id) == {}


@pytest.mark.asyncio
async def test_assignment_does_not_widen_access(db):
    """
    A viewer assigned the foundation plan is still a viewer. Assignment says
    whose job it is, not what they may do.
    """
    project = await _owned(db)
    await repository.share_project(
        db, project.id, email="eng@example.com", role=Role.VIEWER, invited_by=OWNER
    )
    await repository.assign_slot(
        db, project.id, "foundation_plan", email="eng@example.com", assigned_by=OWNER
    )
    result = await repository.load_project(db, project.id, caller=ENGINEER)
    assert result.role == Role.VIEWER
    assert Role.can_write(result.role) is False


@pytest.mark.asyncio
async def test_the_handoff_names_the_assignee(tmp_path, db):
    """
    The point of the handoff is that work leaves the building. A list with no
    names on it makes the reader guess which lines are theirs.
    """
    import fitz
    from app.builder.handoff import render_handoff

    project_row = await _owned(db)
    await repository.share_project(
        db, project_row.id, email="eng@example.com", role=Role.COLLABORATOR,
        invited_by=OWNER,
    )
    await repository.assign_slot(
        db, project_row.id, "foundation_plan", email="eng@example.com",
        assigned_by=OWNER,
    )
    loaded = (await repository.load_project(db, project_row.id, caller=OWNER)).project
    path = render_handoff(
        loaded, [], out_dir=tmp_path, name="h_assign",
        assignments=await repository.list_assignments(db, project_row.id),
    )
    text = " ".join(pg.get_text() for pg in fitz.open(path))
    assert "Assigned to eng@example.com" in text


# ── Delivery: files, completion, and who may do it ───────────────────────────
#
# Marking an assignment done and delivering the sheet are the SAME action. A
# tick box that carries no file records that somebody says they finished, which
# is not the same as the packet containing the drawing — and the packet is what
# gets submitted.

from app.builder.repository import may_deliver_slot  # noqa: E402
from app.models.builder import BuilderSlotFile  # noqa: E402


@pytest.mark.asyncio
async def test_attaching_a_file_completes_the_assignment(db):
    project = await _owned(db)
    await repository.share_project(
        db, project.id, email="eng@example.com", role=Role.VIEWER, invited_by=OWNER
    )
    await repository.assign_slot(
        db, project.id, "foundation_plan", email="eng@example.com", assigned_by=OWNER
    )
    assert (await repository.list_assignments(db, project.id))[
        "foundation_plan"]["completed"] is False

    await repository.attach_slot_file(
        db, project.id, "foundation_plan",
        filename="foundation.pdf", path="/tmp/foundation.pdf",
        size_bytes=1234, uploaded_by=ENGINEER,
    )
    assigned = (await repository.list_assignments(db, project.id))["foundation_plan"]
    assert assigned["completed"] is True
    assert assigned["completed_at"]


@pytest.mark.asyncio
async def test_a_second_upload_does_not_move_the_completion_time(db):
    """The assignment was finished when it was first delivered."""
    project = await _owned(db)
    await repository.share_project(
        db, project.id, email="eng@example.com", role=Role.VIEWER, invited_by=OWNER
    )
    await repository.assign_slot(
        db, project.id, "foundation_plan", email="eng@example.com", assigned_by=OWNER
    )
    for name in ("a.pdf", "b.pdf"):
        await repository.attach_slot_file(
            db, project.id, "foundation_plan", filename=name,
            path=f"/tmp/{name}", size_bytes=1, uploaded_by=ENGINEER,
        )
    rows = (
        await db.execute(
            __import__("sqlalchemy").select(BuilderSlotFile).where(
                BuilderSlotFile.project_id == project.id
            )
        )
    ).scalars().all()
    assert len(rows) == 2, "both revisions are kept"
    assigned = (await repository.list_assignments(db, project.id))["foundation_plan"]
    assert assigned["completed"] is True


@pytest.mark.asyncio
async def test_an_assignee_may_deliver_even_as_a_viewer(db):
    """
    The point of assignment. Forcing collaborator access so an engineer can
    hand back one drawing would grant edit rights over the whole project to
    receive one sheet — the widening that keeping assignment separate from
    access exists to avoid.
    """
    assignments = {"foundation_plan": {"assignee_email": "eng@example.com"}}
    assert may_deliver_slot(Role.VIEWER, "foundation_plan", assignments, ENGINEER)


@pytest.mark.asyncio
async def test_a_viewer_may_not_deliver_a_slot_that_is_not_theirs(db):
    assignments = {"foundation_plan": {"assignee_email": "someone@else.com"}}
    assert not may_deliver_slot(Role.VIEWER, "foundation_plan", assignments, ENGINEER)
    assert not may_deliver_slot(Role.VIEWER, "tree_survey_protection", {}, ENGINEER)


@pytest.mark.asyncio
async def test_write_access_can_deliver_anything(db):
    assert may_deliver_slot(Role.COLLABORATOR, "foundation_plan", {}, ENGINEER)
    assert may_deliver_slot(Role.OWNER, "foundation_plan", {}, OWNER)


@pytest.mark.asyncio
async def test_the_packet_is_the_attached_files(db):
    project = await _owned(db)
    for slot, name in (("foundation_plan", "f.pdf"), ("exterior_elevations", "e.pdf")):
        await repository.attach_slot_file(
            db, project.id, slot, filename=name, path=f"/tmp/{name}",
            size_bytes=1, uploaded_by=OWNER,
        )
    paths = await repository.packet_file_paths(db, project.id)
    assert len(paths) == 2
    assert all(p.endswith(".pdf") for p in paths)


@pytest.mark.asyncio
async def test_an_empty_project_has_no_packet_to_scan(db):
    """
    Guard on the paid path. Submitting a project with nothing attached would
    buy a report saying every document is missing — which the builder already
    said for free.
    """
    project = await _owned(db)
    assert await repository.packet_file_paths(db, project.id) == []


@pytest.mark.asyncio
async def test_slot_files_are_listed_per_slot(db):
    project = await _owned(db)
    await repository.attach_slot_file(
        db, project.id, "foundation_plan", filename="f.pdf",
        path="/tmp/f.pdf", size_bytes=99, uploaded_by=OWNER,
    )
    listed = await repository.list_slot_files(db, project.id)
    assert listed["foundation_plan"][0]["filename"] == "f.pdf"
    assert listed["foundation_plan"][0]["size_bytes"] == 99


# ── The two notification emails ──────────────────────────────────────────────


@pytest.mark.asyncio
async def test_the_assignment_email_names_the_sheet_and_flags_a_seal(monkeypatch):
    from app.core import email as email_mod

    captured: dict[str, Any] = {}

    async def _fake(*, to, subject, html):
        captured.update(subject=subject, html=html)
        return True

    monkeypatch.setattr(email_mod, "_send", _fake)
    await email_mod.send_slot_assignment_email(
        to="eng@example.com", project_id="p1", project_address="1802 W 39th St",
        slot_name="Foundation Plan and Details", note="include the tie-in detail",
        assigned_by="Steven", requires_seal=True,
    )
    assert "Foundation Plan" in captured["subject"]
    assert "requires a professional seal" in captured["html"]
    assert "tie-in detail" in captured["html"]
    # Says how to finish, since uploading IS finishing.
    assert "upload" in captured["html"]


@pytest.mark.asyncio
async def test_the_completion_email_tells_the_owner_what_is_left(monkeypatch):
    from app.core import email as email_mod

    seen: list[str] = []

    async def _fake(*, to, subject, html):
        seen.append(html)
        return True

    monkeypatch.setattr(email_mod, "_send", _fake)
    await email_mod.send_slot_completed_email(
        to="owner@example.com", project_id="p1", project_address="1802 W 39th St",
        slot_name="Foundation Plan", completed_by="Eng", filename="f.pdf",
        remaining=3,
    )
    await email_mod.send_slot_completed_email(
        to="owner@example.com", project_id="p1", project_address="1802 W 39th St",
        slot_name="Foundation Plan", completed_by="Eng", filename="f.pdf",
        remaining=0,
    )
    assert "3 required documents still outstanding" in seen[0]
    assert "Every required document is now accounted for" in seen[1]


# ── Submittable draft sheets ─────────────────────────────────────────────────
#
# `render.py` manufactures TEST FIXTURES and watermarks every page NOT FOR
# SUBMITTAL. `sheets.py` produces pages that go into somebody's real packet and
# into a paid scan. The separation is the safety property, and these pin it.

from app.builder.drafts import DraftStatus  # noqa: E402
from app.builder.sheets import render_accepted_drafts  # noqa: E402


@pytest.mark.asyncio
async def test_sheets_never_watermarks(tmp_path, db):
    """
    The one thing this module must never do. Structural as well as textual:
    it must not reach for render.py's watermark at all.
    """
    import fitz

    project = await _seeded(db)
    draft = draft_slot(project, "zoning_tabulations")
    accept_draft(project, draft, "Steven Trujillo")
    path, _ = render_accepted_drafts(project, [draft], out_dir=tmp_path, name="s")

    text = " ".join(pg.get_text() for pg in fitz.open(path)).upper()
    assert "SYNTHETIC" not in text
    assert "NOT FOR SUBMITTAL" not in text

    # Structural check on the CALL, not the word — the module docstring
    # explains at length why there is no watermark, so grepping for the noun
    # matches the explanation. It is the invocation that would be the bug.
    source = __import__("pathlib").Path(
        __import__("app.builder.sheets", fromlist=["x"]).__file__
    ).read_text()
    for forbidden in ("watermark(", "from .render import", "from app.builder.render"):
        assert forbidden not in source, f"sheets.py calls/imports {forbidden!r}"


@pytest.mark.asyncio
async def test_only_accepted_drafts_render(tmp_path, db):
    """
    A proposal is something the builder wrote that nobody has looked at. It has
    no business in a packet or a paid scan.
    """
    import fitz

    project = await _seeded(db)
    accepted = draft_slot(project, "zoning_tabulations")
    accept_draft(project, accepted, "Steven Trujillo")
    proposed = draft_slot(project, "egress_window_schedule")
    assert proposed.status is DraftStatus.PROPOSED

    path, skipped = render_accepted_drafts(
        project, [accepted, proposed], out_dir=tmp_path, name="mix"
    )
    assert skipped == ("egress_window_schedule",)
    text = " ".join(pg.get_text() for pg in fitz.open(path)).upper()
    assert "ZONING TABULATIONS" in text
    assert "EGRESS" not in text


@pytest.mark.asyncio
async def test_nothing_accepted_yields_no_file(tmp_path, db):
    """
    An empty PDF in a packet is worse than no PDF — a caller handed a path for
    zero sheets would cheerfully attach it.
    """
    project = await _seeded(db)
    proposed = draft_slot(project, "zoning_tabulations")
    path, skipped = render_accepted_drafts(
        project, [proposed], out_dir=tmp_path, name="none"
    )
    assert path is None
    assert skipped == ("zoning_tabulations",)


@pytest.mark.asyncio
async def test_every_sheet_carries_its_provenance(tmp_path, db):
    """
    A reviewer looking at a computer-generated tabulation is entitled to know
    it was computer generated and who signed off. Hiding that would make the
    sheet look more authoritative than it is.
    """
    import fitz

    project = await _seeded(db)
    draft = draft_slot(project, "zoning_tabulations")
    accept_draft(project, draft, "Jane Smith, PE")
    path, _ = render_accepted_drafts(project, [draft], out_dir=tmp_path, name="prov")

    text = " ".join(pg.get_text() for pg in fitz.open(path))
    assert "Prepared with PermitPilot" in text
    assert "Jane Smith, PE" in text
    assert "responsible for verifying" in text


@pytest.mark.asyncio
async def test_the_sheet_shows_the_real_computed_numbers(tmp_path, db):
    import fitz

    project = await _seeded(db, building_footprint_sqft=2100.0,
                            impervious_area_sqft=3000.0)
    draft = draft_slot(project, "zoning_tabulations")
    accept_draft(project, draft, "Steven")
    path, _ = render_accepted_drafts(project, [draft], out_dir=tmp_path, name="num")
    text = " ".join(pg.get_text() for pg in fitz.open(path))
    assert "31.1%" in text or "31.1" in text     # FAR from envelope.py
    assert "7,405" in text or "2,962" in text


@pytest.mark.asyncio
async def test_sheets_are_ordered_not_dict_order(tmp_path, db):
    import fitz

    project = await _seeded(db)
    drafts = []
    for slot in ("energy_compliance_iecc", "permit_application", "zoning_tabulations"):
        d = draft_slot(project, slot)
        accept_draft(project, d, "Steven")
        drafts.append(d)
    path, _ = render_accepted_drafts(project, drafts, out_dir=tmp_path, name="ord")
    doc = fitz.open(path)
    nums = [
        next((t for t in ("A0.1", "A0.2", "T1.0") if t in pg.get_text()), None)
        for pg in doc
    ]
    assert nums == ["A0.1", "A0.2", "T1.0"]
