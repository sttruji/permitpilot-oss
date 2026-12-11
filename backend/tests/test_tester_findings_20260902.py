"""
The 2026-09-02 pass. Two user-undetectable wrong answers and three visible ones.

The blocker is the sharpest version yet of a defect this codebase keeps
meeting. A draft with `satisfies_requirement=False` is rendered into the packet
and scanned like any other page, and its text NAMES the document it is a
worksheet for — so `match_by_aliases` found "DOB NOW" and "Registered Design
Professional" in OUR OWN sheet and reported both requirements Present,
Critical. A mention is not a presence, and this time we wrote the mention.
"""

import pytest

from app.agents.field_validator import _reconcile_with_intake
from app.agents.missing_document import _deterministic_check
from app.agents.tools.extraction_tools import extract_sqft
from app.builder.conversation import extract_facts


def kept(text: str) -> list[str]:
    return [
        o["value"]
        for o in extract_sqft.invoke(
            {"text": text, "filename": "f.pdf", "page_number": 1}
        )
    ]


# ── #1  our own worksheet is not the document ─────────────────────────────────

PW1 = {
    "id": "dob_now_job_filing",
    "name": "DOB NOW: Build Job Filing (PW1)",
    "description": "The job filing submitted in DOB NOW: Build.",
    "aliases": ["dob now", "pw1"],
}
OUR_WORKSHEET = "DOB NOW: Build — Alteration filing; confirm work type with applicant of record"


def test_our_own_draft_cannot_satisfy_the_requirement_it_describes():
    result = _deterministic_check(
        PW1, [], [], OUR_WORKSHEET,
        unsatisfied_slots=["dob_now_job_filing"],
    )
    assert result["status"] == "missing"
    assert result["tier"] == "builder_draft_only"


def test_the_applicants_real_document_still_wins():
    """
    Tier 0 outranks the veto. Somebody who filed the PW1 and attached proof of
    it has answered the question; what we know about our own drafts does not
    override that.
    """
    result = _deterministic_check(
        PW1, [], [], OUR_WORKSHEET,
        stated_documents={"dob_now_job_filing": ["pw1_receipt.pdf"]},
        unsatisfied_slots=["dob_now_job_filing"],
    )
    assert result["status"] == "present"
    assert result["tier"] == "stated_by_applicant"


def test_an_uploaded_packet_is_unaffected():
    """No builder, no drafts of ours in it, nothing vetoed."""
    result = _deterministic_check(PW1, [], [], OUR_WORKSHEET)
    assert result["tier"] == "alias"


def test_the_veto_only_covers_the_slot_it_names():
    other = {"id": "rdp_sealed_drawings", "name": "Sealed drawings",
             "description": "", "aliases": ["registered design professional"]}
    result = _deterministic_check(
        other, [], [], "Registered Design Professional named as applicant",
        unsatisfied_slots=["dob_now_job_filing"],
    )
    assert result["tier"] != "builder_draft_only"


# ── #2 / #3  the sheet's real areas, not its room dimensions ──────────────────

THE_SHEET = (
    "Proposed total gross floor area 2,300 sq ft (620 sq ft added).\n"
    "New primary bedroom 214 sq ft. New primary bathroom 96 sq ft.\n"
    'Ceiling height 9\'-0" in the addition.'
)


def test_a_trailing_label_claims_the_figure_it_follows():
    """
    "(620 sq ft added)" puts the label after its number. Forward-only matching
    handed "added" to the next figure on the sheet — the 214 sq ft bedroom — so
    a drawing stating a 620 sq ft addition reported 214, and the intake/drawing
    backstop had nothing true to compare against.
    """
    assert kept(THE_SHEET) == ["620"]


def test_a_heading_still_may_not_claim_backwards():
    """
    The narrow half of the same rule. In "CONVERTED AREA: 400 SQ FT  EXISTING
    HOUSE 1,520 SQ FT" the word EXISTING sits two spaces after the 400 with no
    punctuation between — and it belongs to the sentence it starts.
    """
    assert kept("CONVERTED AREA: 400 SQ FT  EXISTING HOUSE 1,520 SQ FT") == ["400"]


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Addition area 620 sq ft. Existing house 1,680 sq ft.", ["620"]),
        ("Lot area 7,405 sq ft. Addition 620 sq ft.", ["620"]),
        ("EXISTING: 1,680 SQ FT\nADDED: 620 SQ FT\nTOTAL: 2,300 SQ FT", ["620"]),
        ("Existing 1,650 sq ft. Proposed total 1,790 sq ft (140 sq ft added).",
         ["140"]),
        # A room area is only demoted when the sheet states a project area too.
        ("New primary bedroom 214 sq ft. New primary bathroom 96 sq ft.",
         ["214", "96"]),
        # …and these two rooms ARE the project, so they are never demoted.
        ("Converted garage 240 sq ft. Existing house 1,608 sq ft.", ["240"]),
        ("Kitchen remodel area 180 sq ft.", ["180"]),
    ],
)
def test_area_classification(text, expected):
    assert kept(text) == expected


# ── #4  a value explained by one quantity cannot contradict another ───────────

def test_the_derived_total_does_not_contradict_the_existing_area():
    """
    Stated 1,438 existing and a 308 addition; the drawings printed 1,746 —
    exactly 1,438 + 308. 1,746 is 21% from 1,438, inside the same-quantity
    band, so it looked like a disagreement. It is the total, and we computed it.
    """
    assert not _reconcile_with_intake(
        {"existing_gfa_sqft": 1438.0, "added_gfa_sqft": 308.0,
         "total_gfa_sqft": 1746.0},
        {"sqft": [{"value": "1746"}]},
        [],
    )


def test_a_genuine_disagreement_still_fires():
    findings = _reconcile_with_intake(
        {"added_gfa_sqft": 713.0, "existing_gfa_sqft": 1680.0,
         "total_gfa_sqft": 2393.0},
        {"sqft": [{"value": "620"}]},
        [],
    )
    assert len(findings) == 1
    assert "713" in findings[0]["evidence"] and "620" in findings[0]["evidence"]


def test_a_correct_packet_is_silent():
    assert not _reconcile_with_intake(
        {"added_gfa_sqft": 620.0, "existing_gfa_sqft": 1680.0,
         "total_gfa_sqft": 2300.0, "lot_area_sqft": 7000.0},
        {"sqft": [{"value": "620"}]},
        [],
    )


# ── #5  a distance with a comparator in front of it ───────────────────────────

@pytest.mark.parametrize(
    "text,expected",
    [
        ("The property is more than 100 feet from a creek.", False),
        ("We are more than 100 feet from a creek or stream centerline.", False),
        ("The property is not within 100 feet of a creek or stream centerline.",
         False),
        ("There is a creek about 900 feet away.", False),
        ("There is a creek about 40 feet away.", True),
        ("A creek runs within 50 feet of the rear property line.", True),
        # Past the figure but not past the threshold — it does not settle it,
        # and a stated distance must not fall back to keyword presence.
        ("The creek is more than 50 feet away.", None),
        ("There is a creek behind the property.", True),
    ],
)
def test_creek_proximity(text, expected):
    assert extract_facts(text).get("within_100ft_of_creek") is expected


@pytest.mark.parametrize(
    "text,expected",
    [
        ("We own 1712 Mockingbird Bend in Austin.", "1712 Mockingbird Bend"),
        ("We own 400 Shoal Creek Boulevard.", "400 Shoal Creek Boulevard"),
    ],
)
def test_a_real_address_is_still_read_and_blanked(text, expected):
    """
    The creek bug was the address blanker, not the distance reader: half the
    street-suffix list is ordinary English, so "100 feet from a creek" matched
    as an address and was ERASED from the text the boolean pass reads. The
    recording path validated the match with `looks_like_a_street_name`; the
    erasing path did not. Real addresses must keep working.
    """
    assert extract_facts(text)["address"] == expected


def test_a_measurement_is_not_an_address():
    facts = extract_facts("The property is more than 100 feet from a creek.")
    assert facts.get("address") is None


# ── a worksheet is not in the submittal at all ────────────────────────────────

def _accepted(jurisdiction, permit_type, slot_ids):
    from app.builder.drafts import accept_draft, draft_slot
    from app.builder.project import PermitProject

    project = PermitProject.create(jurisdiction, permit_type)
    for key, value in (("address", "1 Test St"), ("lot_area_sqft", 7000.0),
                       ("existing_gfa_sqft", 1600.0), ("added_gfa_sqft", 300.0)):
        project.facts.set(key, value, None)
    drafts = []
    for slot_id in slot_ids:
        draft = draft_slot(project, slot_id)
        accept_draft(project, draft, "Nora Chen")
        drafts.append(draft)
    return project, drafts


def test_new_york_worksheets_never_reach_the_scan():
    """
    The fix for the blocker, at the source. Vetoing each worksheet's own
    requirement downstream was not enough: two of the three false Present
    verdicts were for slots we never drafted, because the rendered text names
    the professional and the filing system. A sheet that is not part of the
    submittal does not go into the packet.
    """
    import pathlib
    import tempfile

    from app.agents.tools.pdf_tools import extract_all_pages
    from app.builder.sheets import render_accepted_drafts

    project, drafts = _accepted(
        "nyc", "garage_conversion",
        ["dob_now_job_filing", "tenant_protection_plan", "cost_affidavit"],
    )
    with tempfile.TemporaryDirectory() as tmp:
        path, _ = render_accepted_drafts(
            project, drafts, out_dir=pathlib.Path(tmp), name="t"
        )
        assert path is None, "no NYC draft is part of the submittal"


def test_austin_sheets_that_ARE_the_deliverable_still_render():
    """
    The other half. Austin's application and tabulation satisfy their
    requirements and belong in the packet; dropping them would report a
    completed application missing.
    """
    import pathlib
    import tempfile

    from app.agents.tools.pdf_tools import extract_all_pages
    from app.builder.sheets import render_accepted_drafts

    project, drafts = _accepted(
        "austin", "addition",
        ["permit_application", "zoning_tabulations", "site_plot_plan"],
    )
    with tempfile.TemporaryDirectory() as tmp:
        path, _ = render_accepted_drafts(
            project, drafts, out_dir=pathlib.Path(tmp), name="t"
        )
        assert path is not None
        pages = extract_all_pages(
            str(path), render_images=False, ocr_fallback=False, max_pages=10
        )
        # Two, not three: the schematic site plan is a base to redline and is
        # not the filed sheet either.
        assert len(pages) == 2
        text = " ".join((p.get("text") or "") for p in pages)
        assert "DOB NOW" not in text
        assert "Registered Design Professional" not in text


def test_the_pw1_stops_saying_it_omits_a_cost_it_has():
    from app.builder.drafts import draft_slot
    from app.builder.project import PermitProject

    project = PermitProject.create("nyc", "garage_conversion")
    project.facts.set("address", "1 Test St", None)
    project.facts.set("estimated_cost_usd", 42000.0, None)
    draft = draft_slot(project, "dob_now_job_filing")

    rows = {r[0]: r[1] for b in draft.blocks if b["type"] == "table" for r in b["rows"]}
    assert rows["Estimated cost of work"] == "$42,000"
    assert not any(
        "which this draft omits" in v for v in draft.verify_before_submitting
    )
