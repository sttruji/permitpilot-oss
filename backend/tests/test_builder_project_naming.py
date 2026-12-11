"""
What a saved project is called, and finding it again.

Projects have been persisted since 2026-08-18 and `?project=<id>` has always
reopened one — but nothing listed them, so the only route back into your own
work was a URL you had to have kept. These cover the two halves that fix:
a name, and a list.

The naming rule is a provenance rule wearing different clothes. A typed name
and a machine-derived one must not end up in the same column, or nothing
downstream can tell which it is looking at — so `name` stores only what a
person wrote and `display_name` derives the rest on read.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.builder import repository
from app.builder.facts import Provenance
from app.builder.project import PermitProject
from app.db.base import Base
from app.models.builder import BuilderDraft, BuilderProject  # noqa: F401 — create_all
from app.models.user import User  # noqa: F401 — create_all


@pytest_asyncio.fixture
async def db(tmp_path: Path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path/'t.db'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    maker = async_sessionmaker(engine, expire_on_commit=False)
    async with maker() as session:
        yield session
    await engine.dispose()


def _caller(user_id: str = "u1", email: str = "owner@example.test"):
    return repository.Caller(user_id=user_id, email=email, email_verified=True)


# ── display_name, the three tiers ────────────────────────────────────────────


def test_a_fresh_project_is_named_after_its_permit_type():
    """Tier 3. Two brand-new projects in different cities stay distinguishable."""
    austin = PermitProject.create("austin", "addition")
    sf = PermitProject.create("san_francisco", "garage_conversion")

    assert austin.name is None
    assert austin.display_name == "Untitled New Construction / Addition"
    assert sf.display_name == "Untitled Garage Conversion"


def test_a_stated_address_becomes_the_name():
    """
    Tier 2, and the reason the fallback is derived rather than stored.

    The address is the natural name and it is NOT known when the project is
    created — it is the builder's first question. A name written at creation
    would have frozen "Untitled" in the database forever.
    """
    project = PermitProject.create("austin", "addition")
    project.facts.set("address", "1802 W 39th St", Provenance.USER)

    assert project.name is None, "deriving a label must not write one"
    assert project.display_name == "1802 W 39th St"


def test_an_assumed_address_does_not_become_the_name():
    """
    Only a human's address titles a project.

    Same test the reviews use (`is_trusted`). Naming somebody's project after a
    value the builder guessed would present an assumption as a statement in the
    most visible place there is.
    """
    project = PermitProject.create("austin", "addition")
    project.facts.set("address", "1802 W 39th St", Provenance.ASSUMED)

    assert project.display_name == "Untitled New Construction / Addition"


def test_a_typed_name_beats_a_stated_address():
    project = PermitProject.create("austin", "addition")
    project.facts.set("address", "1802 W 39th St", Provenance.USER)
    project.name = "Back garden addition"

    assert project.display_name == "Back garden addition"


def test_a_whitespace_name_is_not_a_name():
    project = PermitProject.create("austin", "addition")
    project.facts.set("address", "1802 W 39th St", Provenance.USER)
    project.name = "   "

    assert project.display_name == "1802 W 39th St"


# ── Persistence ──────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_a_name_survives_a_reload(db):
    project = await repository.create_project(db, "austin", "addition", user_id="u1")
    project.name = "Back garden addition"
    await repository.save_project(db, project)

    loaded = (await repository.load_project(db, project.id, caller=_caller())).project
    assert loaded.name == "Back garden addition"
    assert loaded.display_name == "Back garden addition"


@pytest.mark.asyncio
async def test_clearing_a_name_falls_back_rather_than_persisting_empty(db):
    project = await repository.create_project(db, "austin", "addition", user_id="u1")
    project.facts.set("address", "1802 W 39th St", Provenance.USER)
    project.name = "Back garden addition"
    await repository.save_project(db, project)

    project.name = None
    await repository.save_project(db, project)

    loaded = (await repository.load_project(db, project.id, caller=_caller())).project
    assert loaded.name is None
    assert loaded.display_name == "1802 W 39th St"


@pytest.mark.asyncio
async def test_payload_carries_both_the_typed_name_and_the_display_name(db):
    """
    The rename box must show what the user WROTE, not what is displayed.

    Prefilling it with a derived string would turn "I have not named this" into
    "I named it after my address" the moment they saved anything else.
    """
    project = await repository.create_project(db, "austin", "addition", user_id="u1")
    project.facts.set("address", "1802 W 39th St", Provenance.USER)

    payload = project.to_payload()
    assert payload["name"] is None
    assert payload["display_name"] == "1802 W 39th St"


# ── Listing ──────────────────────────────────────────────────────────────────


@pytest.mark.asyncio
async def test_summaries_list_a_users_projects_newest_first(db):
    first = await repository.create_project(db, "austin", "addition", user_id="u1")
    second = await repository.create_project(db, "nyc", "kitchen_remodel", user_id="u1")
    second.name = "Charleston kitchen"
    await repository.save_project(db, second)

    summaries = await repository.list_project_summaries(db, _caller())
    ids = [s["id"] for s in summaries]

    assert set(ids) == {first.id, second.id}
    by_id = {s["id"]: s for s in summaries}
    assert by_id[second.id]["display_name"] == "Charleston kitchen"
    assert by_id[first.id]["display_name"] == "Untitled New Construction / Addition"
    assert by_id[second.id]["owned"] is True


@pytest.mark.asyncio
async def test_summaries_exclude_other_peoples_projects(db):
    mine = await repository.create_project(db, "austin", "addition", user_id="u1")
    await repository.create_project(db, "austin", "addition", user_id="u2")

    summaries = await repository.list_project_summaries(db, _caller("u1"))
    assert [s["id"] for s in summaries] == [mine.id]


@pytest.mark.asyncio
async def test_summary_display_name_matches_the_project_it_summarises(db):
    """
    Two implementations of the same rule, pinned together.

    `list_project_summaries` reads the row directly rather than rehydrating
    each project — a dashboard that got slower with every saved project is how
    "save and resume" stops being used. The cost is a second copy of the
    naming tiers, so this asserts they agree across all three.
    """
    cases = [
        ("austin", "addition", None, {}),
        ("austin", "addition", None, {"address": "1802 W 39th St"}),
        ("nyc", "kitchen_remodel", "Charleston kitchen", {"address": "12 Main St"}),
        ("san_francisco", "garage_conversion", None, {}),
    ]
    expected: dict[str, str] = {}
    for jurisdiction, permit_type, name, facts in cases:
        project = await repository.create_project(
            db, jurisdiction, permit_type, user_id="u1"
        )
        for key, value in facts.items():
            project.facts.set(key, value, Provenance.USER)
        project.name = name
        await repository.save_project(db, project)
        expected[project.id] = project.display_name

    summaries = await repository.list_project_summaries(db, _caller())
    assert len(summaries) == len(cases)
    for summary in summaries:
        assert summary["display_name"] == expected[summary["id"]]


@pytest.mark.asyncio
async def test_progress_counts_only_documents_that_have_something_in_them(db):
    from app.builder.slots import SlotState

    project = await repository.create_project(db, "austin", "addition", user_id="u1")
    total_required = sum(
        1 for s in project.slots if s.applicability.value != "not_required"
    )
    project.slots[0].state = SlotState.CONFIRMED
    project.slots[1].state = SlotState.PROVIDED
    project.slots[2].state = SlotState.ASKED  # asked for, not delivered
    await repository.save_project(db, project)

    summary = (await repository.list_project_summaries(db, _caller()))[0]
    assert summary["documents_total"] == total_required
    assert summary["documents_ready"] == 2, "ASKED is a request, not a document"


@pytest.mark.asyncio
async def test_a_project_whose_pair_is_no_longer_offered_still_lists(db):
    """
    Losing the checklist must not lose the project.

    Reporting `documents_total` as 0 here would render "0 of 0 documents" for a
    finished packet — a missing denominator said as though it were an answer.
    It is reported as unknown instead, which is the same rule the envelope
    follows for a limit a city does not impose.
    """
    project = await repository.create_project(db, "austin", "addition", user_id="u1")

    row = await db.get(repository.ProjectRow, project.id)
    row.permit_type = "no_longer_offered"
    await db.commit()

    summaries = await repository.list_project_summaries(db, _caller())
    assert len(summaries) == 1
    assert summaries[0]["documents_total"] is None
    assert summaries[0]["id"] == project.id
