"""
One document, several requirements — ATX-7 from the 2026-08-25 QA handoff.

    "The Austin mock PDF contained site-plan, floor-plan, and elevation
     information but was uploaded through the Floor Plans slot. Only that
     selected checklist item became checked."

The builder decided what a document satisfied from the dropdown the uploader
picked, and never opened the file. A small residential set routinely puts the
site plan, the floor plans and a foundation detail on ONE sheet — the case
`checklist_tools` was taught to handle in 5748d11 — so the other requirements
stayed outstanding, the progress bar was wrong, and the handoff asked an
engineer for sheets already in the packet.

**This is step A, built so step B lands on it.** An association carries a
SOURCE: `user` when a person said so, `suggested` when a classifier proposes
it. Only `user` satisfies a requirement. Nothing produces suggestions yet — the
field, the payload and the dismiss path exist now so the classifier has
somewhere to put them, and so that the distinction between an offer and a
satisfaction is settled before there is pressure to blur it.
"""

import pytest

from app.models.builder import (
    ASSOCIATION_SUGGESTED,
    ASSOCIATION_USER,
    association_source,
)


def test_a_row_written_before_the_column_existed_is_a_user_choice():
    """
    Every association that existed before `source` was added was chosen by a
    person through the upload dropdown. NULL therefore means user, and reading
    it as anything else would retroactively turn real satisfactions into
    unconfirmed offers.
    """
    assert association_source(None) == ASSOCIATION_USER
    assert association_source("") == ASSOCIATION_USER


def test_the_two_sources_are_distinct():
    assert ASSOCIATION_USER != ASSOCIATION_SUGGESTED
    assert association_source(ASSOCIATION_SUGGESTED) == ASSOCIATION_SUGGESTED


def test_a_document_id_is_stable_and_hides_the_path():
    """
    A document is one path with a row per requirement, so no row id names it
    and the row ids move as associations change. The path is the identity, and
    a digest of it can go to a client without handing over the filesystem.
    """
    from app.builder.repository import document_id

    a = document_id("/srv/uploads/proj/A-101.pdf")
    b = document_id("/srv/uploads/proj/A-101.pdf")
    c = document_id("/srv/uploads/proj/A-102.pdf")
    assert a == b and a != c
    assert "/" not in a and "uploads" not in a


def test_the_migration_adds_both_columns():
    """
    `create_all` never adds columns to a table that already exists, so a new
    column without an entry here means production 500s on the first query that
    selects it.
    """
    from main import _ADDITIVE_COLUMNS

    columns = dict(_ADDITIVE_COLUMNS["builder_slot_files"])
    assert "source" in columns
    assert "dismissed_at" in columns


def test_the_upload_route_accepts_more_than_one_requirement():
    import inspect

    from app.api.v1 import builder

    signature = inspect.signature(builder.upload_slot_file)
    assert "also_satisfies" in signature.parameters


@pytest.mark.parametrize("route", [
    "/projects/{project_id}/documents/{document_id}/slots",
    "/projects/{project_id}/documents/{document_id}/suggestions/{slot_id}",
])
def test_the_editing_routes_exist(route):
    from app.api.v1 import builder

    paths = {r.path for r in builder.router.routes}
    assert any(route in p for p in paths), sorted(paths)


def test_every_project_payload_carries_documents():
    """
    `_decorate`'s own docstring records what happens when a field is added to
    one route only: a freshly-created project and a reloaded one become
    different shapes, and the UI renders whichever it happened to get. Every
    payload goes through `_decorated` now.
    """
    import inspect

    from app.api.v1 import builder

    source = inspect.getsource(builder)
    assert source.count("_decorated(") >= 7, (
        "a project payload is being built without documents on it"
    )
    assert '"documents"' in inspect.getsource(builder._decorated)


# ── step B: the producer ───────────────────────────────────────────────────


def test_the_producer_only_ever_writes_suggestions():
    """
    A classifier that auto-satisfies is ATX-6 with a better excuse — that was a
    schematic marking a requirement complete because it existed. Everything the
    page classifier proposes is an offer waiting for a person.
    """
    import inspect

    from app.api.v1 import builder

    source = inspect.getsource(builder._write_suggestions)
    assert "ASSOCIATION_SUGGESTED" in source
    assert "ASSOCIATION_USER" not in source


def test_suggestions_are_produced_after_the_response():
    """
    One model call per page, so inline would make a plan-set upload sit for
    seconds with no explanation. An offer arriving a moment later is exactly as
    useful, because it is waiting for a person either way.
    """
    import inspect

    from app.api.v1 import builder

    assert "background_tasks" in inspect.signature(builder.upload_slot_file).parameters
    assert "_write_suggestions" in inspect.getsource(builder.upload_slot_file)


def test_the_producer_opens_its_own_session():
    """
    It runs after the request's `get_db` has been torn down. Reusing that
    session is the shape of bug that had a background task read a row its own
    request had not committed.
    """
    import inspect

    from app.api.v1 import builder

    assert "AsyncSessionLocal" in inspect.getsource(builder._write_suggestions)


def test_the_producer_shares_the_scanner_mapping():
    """
    `PLAN_SHEET_TYPE_MAP` is the scanner's tier-2 table. A second copy here
    would drift, and this codebase has paid for that repeatedly.
    """
    import inspect

    from app.builder import classify

    assert "PLAN_SHEET_TYPE_MAP" in inspect.getsource(classify)


def test_nothing_is_proposed_for_a_requirement_already_answered():
    """
    Re-offering something a person has confirmed or dismissed is why a
    dismissal is kept rather than deleted.
    """
    from app.builder.classify import suggest_associations

    assert suggest_associations(
        "/nonexistent.pdf",
        {"site_plot_plan", "exterior_elevations"},
        already={"site_plot_plan", "exterior_elevations"},
    ) == []


def test_an_unreadable_document_does_not_break_the_upload():
    """
    The file is attached and the person can say what it covers, which is the
    behaviour that predates the classifier. A reader that cannot open a PDF
    must not turn a successful upload into a failure.
    """
    from app.builder.classify import suggest_associations

    assert suggest_associations(
        "/definitely/not/a/file.pdf", {"site_plot_plan"}
    ) == []


def test_a_requirement_with_no_sheet_type_is_never_proposed():
    """
    A Cost Affidavit, a licence and a tabulation are documents and none of them
    is a sheet type. Mapping one would make this propose the wrong thing
    confidently.
    """
    from app.agents.tools.checklist_tools import PLAN_SHEET_TYPE_MAP

    for unmappable in ("cost_affidavit", "hic_contractor_license",
                       "zoning_tabulations", "tenant_protection_plan"):
        assert unmappable not in PLAN_SHEET_TYPE_MAP


@pytest.mark.parametrize("checklist_id,sheet_type", [
    ("existing_proposed_plans", "floor_plan"),
    ("structural_plans_details", "structural"),
    ("site_survey", "site_plan"),
    ("panel_schedule_riser", "electrical"),
])
def test_new_york_can_match_a_sheet_at_all(checklist_id, sheet_type):
    """
    NYC had NOTHING in this map. Its checklist ids are its own, and the table
    was written against San José's and Austin's — so the scanner's tier 2 could
    never match a sheet in New York, and the producer would have had nothing to
    propose there either. Half the launch.
    """
    from app.agents.tools.checklist_tools import PLAN_SHEET_TYPE_MAP

    assert sheet_type in PLAN_SHEET_TYPE_MAP[checklist_id]
