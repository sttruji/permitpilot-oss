"""
The 2026-08-27 deep dive.

Its most useful sentence was the last one: "Several issues described as fixed in
the earlier handoff reappeared ... the running revision should be confirmed."
The running backend had been restarted at 18:22 WITHOUT `--reload`, so the
classifier committed two minutes later was not live. That explained part of the
report and not the rest, and the rest is here.

The thread through all of it is the same as the last two passes: **a name inside
a denial is not the thing named.** The builder had learned that; the scanner had
not, and the two disagreed inside one report.
"""

import pytest

from app.agents.tools.checklist_tools import match_by_aliases
from app.builder.conversation import extract_facts

LPC_ALIASES = ["landmarks preservation", "lpc", "landmark", "certificate of no effect"]


# ── the scanner reads a denial as presence ──────────────────────────────────


@pytest.mark.parametrize("corpus", [
    "no historic district or individual landmark per owner.",
    "property is outside any historic district or landmark designation",
    "not a designated landmark",
])
def test_a_denial_is_not_evidence_the_document_exists(corpus):
    """
    > "The scanner marked LPC approval present solely because the alias
    >  landmark appeared inside negative language. It simultaneously warned
    >  that LPC approval was required."

    One report saying a document is present and required, off a sentence whose
    whole purpose was to say the property is not landmarked. `_is_reference`
    already knew a pointer is not the document; a denial is not either.
    """
    assert match_by_aliases.invoke(
        {"aliases": LPC_ALIASES, "corpus": corpus}
    )["matched"] is False


@pytest.mark.parametrize("corpus", [
    "landmarks preservation commission certificate of no effect issued 2026-04-02",
    "the landmarks preservation commission approval is attached",
])
def test_a_real_approval_still_reads_as_present(corpus):
    assert match_by_aliases.invoke(
        {"aliases": LPC_ALIASES, "corpus": corpus}
    )["matched"] is True


# ── the review agent argues with the intake ─────────────────────────────────


def _nyc_review_findings(builder_conditions):
    from app.agents import nyc_review

    corpus = (
        "no historic district or individual landmark per owner. outside mapped "
        "flood zone per owner. no cellar work. cellar. habitable space. "
        "certificate of occupancy."
    )
    out = nyc_review.run({
        "classified_permit_type": "addition",
        "jurisdiction": "nyc",
        "all_pages": [{"filename": "p.pdf", "page_number": 1, "text": corpus,
                       "sheet_type": "floor_plan"}],
        "builder_conditions": builder_conditions,
    })
    return [f["title"].lower() for f in out["findings"]]


@pytest.mark.parametrize("word", ["landmark", "flood", "cellar"])
def test_the_review_agent_does_not_warn_about_what_was_ruled_out(word):
    """
    > "The builder correctly excluded CO change, floodplain, LPC, cellar and
    >  plumbing requirements, but the scan required or warned about several of
    >  them anyway."

    `builder_conditions` reached `missing_document` in 3d0f1ae, so the
    CHECKLIST stopped requiring the documents — while this node went on warning
    about them from the same corpus keywords. One report disagreeing with
    itself.
    """
    titles = _nyc_review_findings({
        "nyc_landmark_or_historic": False, "nyc_flood_zone": False,
        "nyc_cellar_conflict": False, "nyc_co_change": False,
    })
    assert not any(word in t for t in titles), titles


@pytest.mark.parametrize("word", ["landmark", "flood", "cellar"])
def test_it_still_warns_when_nobody_said_otherwise(word):
    """Absent is not False — an uploaded packet still gets the corpus reading."""
    assert any(word in t for t in _nyc_review_findings({}))


# ── addresses, and the sentences that are not addresses ─────────────────────


@pytest.mark.parametrize("text,expected", [
    ("We own 31-42 Juniper Mews in Queens, 11379.", "31-42 Juniper Mews"),
    ("our home at 815 Willowmere Hollow", "815 Willowmere Hollow"),
    ("1802 W 39th St", "1802 W 39th St"),
    ("350 5th Ave", "350 5th Ave"),
    ("12 Abbey Crescent", "12 Abbey Crescent"),
])
def test_addresses_that_should_read(text, expected):
    assert extract_facts(text).get("address") == expected


@pytest.mark.parametrize("text", [
    "The existing house is 1,920 square feet and the added floor area is 0 square feet.",
    "the lot is 7405 sq ft and the house is 1680 sq ft",
    "adding 620 sq ft to the rear",
])
def test_prose_about_areas_never_becomes_an_address(text):
    """
    Growing the suffix list is whack-a-mole and it hit twice in one sitting.
    "Sq" made "the lot is 7405 SQ ft ..." an address; dropping it left "Square",
    which made "1,920 SQUARE feet and the added floor area is 0 SQUARE" one —
    house number 920, street name "square feet and the added floor area is 0".
    Both times the real measurements went unrecorded.

    A street NAME has no units in it, and its digits belong to an ordinal. That
    kills the class rather than whichever word comes next.
    """
    facts = extract_facts(text)
    assert "address" not in facts, facts


def test_a_numbered_street_is_still_a_street():
    """
    The first version of the digit rule was `\\d+(?!th)`, and greedy digits
    backtrack: it matched the "3" of "39th", found "9th" after it, and declared
    West 39th Street a sentence. Whole runs are matched now.
    """
    from app.agents.tools.extraction_tools import looks_like_a_street_name

    assert looks_like_a_street_name("W 39th")
    assert looks_like_a_street_name("5th")
    assert not looks_like_a_street_name("square feet and the added floor area is 0")


# ── the kitchen said more than it knew ──────────────────────────────────────


def test_enlarging_a_kitchen_is_not_reported_as_no_kitchen_work():
    """
    > "Enlarging the existing kitchen/dining area, with no second kitchen
    >  repeatedly became no kitchen work."

    The fact is "adds OR MOVES a kitchen", and False is the right answer here.
    The readback claimed something bigger than the fact holds. The answer was
    right; the sentence describing it was not.
    """
    from app.builder.project import PermitProject
    from app.builder.conversation import respond

    text = "Enlarging the existing kitchen/dining area, with no second kitchen."
    assert extract_facts(text).get("adds_kitchen") is False

    project = PermitProject.create("nyc", "addition")
    echo = respond(project, text).splitlines()[0]
    assert "no kitchen work" not in echo.lower()
    assert "no new or relocated kitchen" in echo.lower()


def test_a_kitchenette_is_a_kitchen():
    """
    > "Explicit bathroom and kitchenette scope produced adds plumbing = true
    >  but adds kitchen = null."

    One sentence answering one question and not the other. In an ADU the
    kitchenette IS the kitchen.
    """
    facts = extract_facts("The ADU has a full bathroom and a kitchenette.")
    assert facts.get("adds_kitchen") is True
    assert facts.get("adds_bathroom") is True

    # `adds_plumbing` is DERIVED from those two rather than extracted, which is
    # why the report saw it true while the kitchen stayed null — the resolver
    # had the bathroom and nothing had the kitchenette.
    from app.builder.facts import FactSheet, Provenance
    from app.builder.project import CONDITION_RESOLVERS

    sheet = FactSheet()
    for key, value in facts.items():
        sheet.set(key, value, source=Provenance.USER)
    assert CONDITION_RESOLVERS["nyc_plumbing_scope"](sheet) is True


# ── questions and copy that read like a person wrote them ───────────────────


def test_a_detached_adu_is_not_asked_about_removing_walls():
    """
    > "Detached ADU flow asked about removing load-bearing walls, which felt
    >  inherited from an interior-remodel flow."

    It was. A free-standing new building has no existing walls, and the
    question reads as the product not having listened.

    Grounded in the applicant saying "detached" rather than inferred from the
    permit type — an ADU can be attached, and guessing would trade one wrong
    question for another.
    """
    from app.builder.project import PermitProject
    from app.builder.conversation import respond

    project = PermitProject.create("austin", "adu")
    respond(project, "We want a detached backyard cottage, about 640 square feet.")
    assert project.facts.get("is_detached") is True
    assert "removes_load_bearing_wall" not in project.next_question_keys(99)


def test_an_attached_conversion_is_still_asked():
    """The filter must not silence a question that genuinely applies."""
    from app.builder.project import PermitProject
    from app.builder.conversation import respond

    project = PermitProject.create("austin", "garage_conversion")
    respond(project, "converting the attached garage into a family room")
    assert project.facts.get("is_detached") is False
    # The whole list, not a slice: `respond` also calls the Haiku assist when a
    # key is present, which shifts positions between machines. What matters is
    # that the question is still asked at all.
    assert "removes_load_bearing_wall" in project.next_question_keys(99)


def test_the_filter_runs_over_the_whole_question_list():
    """
    Filtering only the trigger half left the slot-condition loop to add the
    question straight back — which is exactly what the tester saw, so the
    ordering is the fix and is worth pinning.
    """
    import inspect

    from app.builder.project import PermitProject

    source = inspect.getsource(PermitProject._wanted_keys)
    assert source.index("_NOT_ASKED_FOR_NEW_DETACHED") > source.index(
        "Envelope inputs last"
    ), "the filter has to be applied after every key has been collected"


@pytest.mark.parametrize("key,value,expected", [
    ("adds_plumbing", None, "not stated yet"),
    ("address", None, "not stated yet"),
    ("lot_area_sqft", 7800, "7,800"),
    ("adds_plumbing", True, "new plumbing"),
    ("year_built", 1972, "built 1972"),
])
def test_assumed_values_read_as_english_not_as_fields(key, value, expected):
    """
    > "Generated drafts expose internal implementation language such as BUILT
    >  ON VALUES NOBODY STATED and raw null fields."

    A handoff goes to somebody else's engineer. It printed
    `f"{key.replace('_',' ')} = {value}"`, so it read "adds plumbing = None"
    under that heading. None is "not stated yet" — the honest phrase — rather
    than the word None, which reads like a value.
    """
    from app.builder.project import describe_assumption

    assert expected in describe_assumption(key, value)


def test_the_handoff_heading_is_not_internal_phrasing():
    import inspect

    from app.builder import handoff

    # The rendered strings, not the comments — the comment explaining the fix
    # naturally contains the phrase it removed.
    strings = [
        line for line in inspect.getsource(handoff).splitlines()
        if not line.strip().startswith("#")
    ]
    assert not any("nobody stated" in line.lower() for line in strings)
    assert any("Assumed, not stated" in line for line in strings)


# ── areas people actually write ─────────────────────────────────────────────


@pytest.mark.parametrize("text,key,expected", [
    ("we're planning a 576 square foot detached ADU", "added_gfa_sqft", 576.0),
    ("It's a 576 sf cottage.", "added_gfa_sqft", 576.0),
    ("the cottage would be roughly 24 by 24, so 576 sq ft", "added_gfa_sqft", 576.0),
    ("existing conditioned area 1,650 sf", "existing_gfa_sqft", 1650.0),
    # Already worked; here so a future unit change cannot quietly drop them.
    ("The tax record says the lot is about 7,800 square feet.", "lot_area_sqft", 7800.0),
    ("the house is around 1,310 square feet, built in 1972", "existing_gfa_sqft", 1310.0),
    ("The proposed addition is 144 square feet.", "added_gfa_sqft", 144.0),
    ("adding 620 sq ft to the rear", "added_gfa_sqft", 620.0),
])
def test_stated_areas_are_read_without_being_restated(text, key, expected):
    """
    > "Both scenarios rejected clearly contextualized square-foot values as
    >  ambiguous until restated in unusually terse language."

    The unit was spelled three different ways across the patterns — some took
    "sf", some only "sq", some wanted "square feet" in full — so whether a
    figure was read came down to which pattern happened to reach it. And a size
    stated in front of the thing being built ("a 576 square foot detached ADU")
    matched nothing at all, which is how most people describe a cottage.
    """
    assert extract_facts(text).get(key) == expected


def test_a_lot_is_still_not_the_project():
    """The new patterns must not turn every area into the added one."""
    facts = extract_facts(
        "The lot is about 7,800 square feet and the house is 1,310 square feet."
    )
    assert facts.get("lot_area_sqft") == 7800.0
    assert facts.get("existing_gfa_sqft") == 1310.0
    assert facts.get("added_gfa_sqft") is None


# ── the scan reads what the sheet says it carries ──────────────────────────


def test_a_sheets_own_title_counts_as_evidence_of_the_drawing():
    """
    > "The uploaded PDF visibly contained a floor plan and was associated with
    >  Floor Plans, but the scan reported no floor-plan sheet."

    The page reads "PROPOSED ADU FLOOR PLAN". The vision classifier returned
    site_plan + elevation + cover_page and no floor_plan — recall from one call
    on a dense drawing is not something to depend on, and the applicant was
    told their floor plan was missing while its title was printed on the page.

    Only ever ADDS: the titles corroborate the model, never contradict it.
    """
    from app.agents.tools.vision_tools import sheet_types_named_in_text

    assert "floor_plan" in sheet_types_named_in_text(
        "PROPOSED ADU FLOOR PLAN\nSCALE 1/4\" = 1'-0\""
    )


def test_a_pointer_to_a_drawing_is_not_the_drawing():
    """The same distinction tier 3 needed: "see floor plan" points elsewhere."""
    from app.agents.tools.vision_tools import sheet_types_named_in_text

    assert sheet_types_named_in_text(
        "dimensions per floor plan, see floor plan for details"
    ) == []


def test_a_table_row_named_foundation_is_not_a_foundation_drawing():
    """
    The Austin sheet lists FOUNDATION beside PARKING and STORIES in a data
    table. There is no foundation drawing on it, and claiming one would be the
    false-positive direction.
    """
    from app.agents.tools.vision_tools import sheet_types_named_in_text

    assert "structural" not in sheet_types_named_in_text(
        "BUILDING HEIGHT (ADU)\nSTORIES\nFOUNDATION\nPARKING\nDEMOLITION"
    )


# ── copy that stops mid-sentence, and a button that 409s ───────────────────


def test_a_capped_summary_is_trimmed_to_a_finished_sentence():
    """
    > "One NYC executive-summary sentence was visibly truncated/malformed."

    The system prompt asks for three to five professional sentences and the cap
    was 300 tokens, which does not hold five sentences naming New York document
    titles. The cap is higher now, but a cap can always be hit — so hitting it
    trims back to the last sentence that finished rather than shipping the
    fragment. This is the first thing an applicant reads.
    """
    import types

    from app.agents import report_generation

    class Capped:
        stop_reason = "max_tokens"
        content = [types.SimpleNamespace(
            text="First sentence lands. Second one also lands. Third gets cut half"
        )]

    original = report_generation.call_claude
    report_generation.call_claude = lambda **kwargs: Capped()
    try:
        out = report_generation._generate_summary(
            readiness_score=61, correction_risk="High", confidence="Medium",
            blockers=[], high_issues=[], classified_permit_type="addition",
            address="x", review_id="r", jurisdiction="nyc",
        )
    finally:
        report_generation.call_claude = original
    assert out == "First sentence lands. Second one also lands."


def test_an_unsigned_application_is_described_as_unfinished_not_unreadable():
    """
    > "Austin's accepted application was detected, but the scan still reported
    >  no owner/applicant signature."

    The finding is right — the builder's drafted application IS unsigned. The
    wording was what made it read as a contradiction: "verify the field is
    present and legible" invites somebody to go looking for something that is
    genuinely not there.
    """
    from app.agents.field_validator import _missing_field_description

    text = _missing_field_description("signature", "Owner/contractor signature")
    assert "unfinished" in text and "sign it before it is filed" in text
    assert "legible" not in text

    other = _missing_field_description("address", "Property address")
    assert "legible" in other
