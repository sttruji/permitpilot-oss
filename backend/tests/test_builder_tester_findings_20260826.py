"""
Builder defects found by an outside tester driving the real UI, 2026-08-26.

Two of them were rated critical by the tester, and both are the same shape the
codebase keeps meeting from different directions: **a word near a thing is not a
claim about that thing.** One reads a denial as an assertion; the other reads a
lot as a house.

    "This garage conversion does not include battery storage, rooftop solar,
     a standpipe, or sprinkler work."
    -> "Got it - battery, rooftop solar, standpipe, or sprinkler work in scope"
       and an FDNY review on the packet.

    A 1,892 sq ft house on a 7,200 sq ft lot
    -> "Fire Prevention review triggered (7,200 sq ft > 3,600)"

The tester's own summary of why this matters is the right test oracle: "trust
breaks when a detailed no becomes yes."
"""

import pathlib

import pytest
import yaml

from app.agents.austin_review import _conditioned_sqft
from app.agents.tools.checklist_tools import evaluate_condition
from app.builder.project import CONDITION_RESOLVERS
from app.builder.conversation import extract_facts
from app.builder.hedging import carry_list_negation, is_negated


# ── a denial of four things denies all four ──────────────────────────────────


REPORTED = (
    "This garage conversion does not include battery storage, rooftop solar, "
    "a standpipe, or sprinkler work."
)


def test_a_mid_sentence_denial_covers_every_item_it_lists():
    """
    The carry only started from a clause the negator OPENED — "no A, B and C".
    A homeowner writes the subject first, so the negator lands mid-clause and
    nothing carried. Two of the four items fell inside the look-back window and
    were negated anyway; "sprinkler work" did not, and one un-negated positive
    is enough to assert the fact.
    """
    assert extract_facts(REPORTED).get("has_fdny_scope") is False


@pytest.mark.parametrize(
    "text",
    [
        REPORTED,
        "The project does not include solar, battery storage or sprinkler work.",
        "This job doesn't involve rooftop solar, standpipes, or sprinklers.",
        "No battery storage, rooftop solar, standpipe or sprinkler work.",
    ],
)
def test_however_the_denial_is_phrased(text):
    assert extract_facts(text).get("has_fdny_scope") is not True


def test_the_last_item_of_a_list_is_still_in_the_list():
    """
    The narrow half of the same bug. Both list patterns end in `$` over
    character classes that exclude ".", so the one item carrying a full stop —
    always the last — was the one item that never qualified as a list item.
    """
    carried = carry_list_negation(
        ["does not include battery storage", " rooftop solar", " or sprinkler work."]
    )
    tail = next(c for c in carried if "sprinkler work" in c)
    assert is_negated(tail, tail.index("sprinkler work"))


def test_the_list_still_ends_at_a_clause_with_its_own_verb():
    """
    The widening must not swallow the next sentence. A clause with a subject
    and a verb is an assertion of its own, not another item in somebody else's
    denial.
    """
    assert extract_facts("no new bedroom, adding a bedroom upstairs").get(
        "adds_bedroom"
    ) is True


def test_a_second_denial_is_still_a_denial():
    """Two negatives in a run-on are not a double negative."""
    facts = extract_facts("no creek, not in the floodplain")
    assert facts.get("in_or_near_floodplain") is False
    assert facts.get("within_100ft_of_creek") is False


def test_saying_it_IS_in_scope_still_records_yes():
    """The fix must not make everything False."""
    assert extract_facts(
        "we are adding battery storage and rooftop solar"
    ).get("has_fdny_scope") is True


# ── a lot is not a building ──────────────────────────────────────────────────


def test_the_lot_does_not_trigger_a_fire_review():
    """
    `_largest_sqft` took the biggest square-footage figure anywhere in the
    packet, and the lot is always bigger than the house standing on it. The
    tester's Austin addition — 1,892 sq ft conditioned on a 7,200 sq ft lot —
    was told to expect Fire Prevention review at 7,200 > 3,600.
    """
    corpus = (
        "one-story addition. existing house 1,508 sq ft plus a 384 sq ft "
        "addition = 1,892 sq ft conditioned. lot area 7,200 sq ft."
    )
    assert _conditioned_sqft(corpus) == 1892


def test_a_marker_claims_its_own_figure_not_the_nearest_one():
    """
    Direction matters. In this sentence "lot" sits closer to the 1,892 than
    "dwelling" does, so letting each figure look outward for a label reads the
    house as the lot and drops it. Each marker claims its nearest figure
    instead, and both land where they belong.
    """
    assert _conditioned_sqft("7,200 sq ft lot with a 1,892 sq ft dwelling") == 1892


def test_a_genuinely_large_house_still_triggers_the_review():
    """The fix must not silence a real one."""
    assert _conditioned_sqft(
        "total conditioned floor area 4,200 sq ft on a 9,000 sq ft lot"
    ) == 4200


def test_a_packet_with_only_a_lot_area_says_nothing():
    """
    Unknown, not "under threshold" — but also not a guess off the lot. The
    caller stays quiet, because a false Fire Prevention finding costs the
    applicant a review they do not need.
    """
    assert _conditioned_sqft("lot area 7,200 sq ft") is None


def test_impervious_cover_is_not_a_building_either():
    assert _conditioned_sqft(
        "impervious cover 3,900 sq ft; building 1,700 sq ft"
    ) == 1700


def test_an_unlabelled_figure_is_still_used_when_nothing_is_labelled():
    """Recall matters where the packet simply never says what the number is."""
    assert _conditioned_sqft("project is 4,150 sq ft") == 4150


# ── the flood document is about the flood ────────────────────────────────────


CHECKLISTS = pathlib.Path(__file__).resolve().parents[1] / "data" / "checklists"
_FLOOD_RESOLVER = CONDITION_RESOLVERS["atx_in_floodplain_or_erosion_zone"]


def test_a_lot_outside_the_floodplain_does_not_owe_flood_documentation():
    """
    The tester said the lot was outside the 100-year floodplain, the nearest
    creek about half a mile away, definitely more than 100 ft. The document
    stayed required and the scan then deducted for its absence.

    The condition was `atx_exterior_envelope_change` — which every addition
    sets. It was named after a fact it does not depend on.
    """
    assert _FLOOD_RESOLVER(
        {"in_or_near_floodplain": False, "within_100ft_of_creek": False}
    ) is False


@pytest.mark.parametrize(
    "facts",
    [
        {"in_or_near_floodplain": True, "within_100ft_of_creek": False},
        {"in_or_near_floodplain": False, "within_100ft_of_creek": True},
    ],
)
def test_either_fact_alone_still_requires_it(facts):
    """Floodplain membership and creek proximity are separate triggers."""
    assert _FLOOD_RESOLVER(facts) is True


@pytest.mark.parametrize(
    "facts", [{}, {"in_or_near_floodplain": False}, {"within_100ft_of_creek": True}]
)
def test_an_unresolved_fact_is_unknown_not_no(facts):
    """Tri-state. Unknown makes the builder ask; it never assumes exempt."""
    assert _FLOOD_RESOLVER(facts) is not False


@pytest.mark.parametrize("flag,expected", [
    (True, "applies"), (False, "does_not_apply"), (None, "unknown"),
])
def test_the_scanner_reads_the_same_condition(flag, expected):
    """
    The checklist YAML is read by the builder AND the scanner. Repointing the
    condition without teaching both would leave one of them treating the key as
    unrecognised — which silently falls through to "unknown".
    """
    assert evaluate_condition(
        condition="atx_in_floodplain_or_erosion_zone",
        corpus="one story addition, no flood language anywhere",
        classified_permit_type="addition",
        jurisdiction="austin",
        atx_in_floodplain_or_erosion_zone=flag,
    ) == expected


def test_no_austin_checklist_still_gates_flood_on_the_envelope():
    """The repoint has to cover every checklist carrying the item."""
    offenders = []
    for path in sorted((CHECKLISTS / "austin").glob("*.yaml")):
        for item in yaml.safe_load(path.read_text())["documents"]:
            if item["id"] == "floodplain_erosion_documentation":
                if item.get("condition") != "atx_in_floodplain_or_erosion_zone":
                    offenders.append(f"{path.name}: {item.get('condition')}")
    assert not offenders, offenders


# ── a conversion adds no floor area, and says so in English ─────────────────


@pytest.mark.parametrize(
    "text",
    [
        "No new floor area. The existing 240-square-foot garage is being "
        "converted, so added gross floor area is 0.",
        "no added floor area, we're converting the existing 240 sq ft garage",
        "added gross floor area is 0",
        "we're not adding any floor area",
        "there is no additional square footage",
    ],
)
def test_saying_the_added_area_is_zero_counts_as_answering(text):
    """
    The tester's answer was rejected and the builder asked again, then asked
    whether a garage conversion was a second-storey addition. Only the
    unnatural phrase "adding 0 sq ft" got through.

    Two causes. The numeric pattern wanted "floor area" (not "gross floor
    area") followed by a unit, so "added gross floor area is 0" matched
    nothing. And a plain denial — "no new floor area" — carries no digit for a
    numeric pattern to capture at all.
    """
    assert extract_facts(text).get("added_gfa_sqft") == 0.0


def test_a_real_addition_still_reads_its_number():
    """The zero path must not swallow genuine areas."""
    assert extract_facts("adding a 384 sq ft addition").get("added_gfa_sqft") == 384.0
    assert extract_facts("new floor area of 384 sq ft").get("added_gfa_sqft") == 384.0


def test_zero_is_an_answer_not_a_missing_value():
    """
    The failure this codebase keeps meeting: 0 is falsy, and a truthiness check
    would treat a stated zero as never answered — leaving the loop exactly
    where it was. `FactSheet.known` tests presence, and this pins that.
    """
    from app.builder.project import PermitProject
    from app.builder.conversation import respond

    project = PermitProject(
        id="t-zero", jurisdiction="nyc", permit_type="garage_conversion"
    )
    respond(project, "Converting the existing 240 sq ft garage to an office.")
    respond(project, "No new floor area, added gross floor area is 0.")
    assert "added_gfa_sqft" not in project.next_question_keys(6)


# ── one address, two readers that disagreed ─────────────────────────────────


@pytest.mark.parametrize("text,expected", [
    ("222-15 Hillside Ave, Queens NY 11427. Converting the garage.", "222-15 Hillside Ave"),
    ("The property is at 1712 Mockingbird Bend.", "1712 Mockingbird Bend"),
    ("41-07 Crescent St, Long Island City", "41-07 Crescent St"),
    ("842 Malone Rd, San Jose, CA 95125", "842 Malone Rd"),
])
def test_the_builder_reads_the_whole_house_number(text, expected):
    """
    Hyphenated house numbers are standard in Queens — "222-15 Hillside Ave" is
    one address. Requiring digits-then-space captured "15 Hillside Ave", a
    different house on the same street, and the trailing period of a sentence
    ended up inside the drafted application as "1712 Mockingbird Bend.".
    """
    assert extract_facts(text).get("address") == expected


@pytest.mark.parametrize("text,expected", [
    ("Project address 1712 Mockingbird Bend.", "1712 Mockingbird Bend"),
    ("Project address 222-15 Hillside Ave", "222-15 Hillside Ave"),
    ("842 Malone Rd, San Jose", "842 Malone Rd"),
])
def test_the_scanner_reads_what_the_builder_printed(text, expected):
    """
    The sharpest form of "builder facts leak before scan validation": the
    builder drafted a permit application carrying the address, and the scan of
    that same packet reported "Property address not found" and deducted for it.

    Two address readers with two different suffix lists. The builder knew
    "Bend"; the scanner did not, and the tester's Austin street was a Bend. The
    product could not read its own output.
    """
    from app.agents.tools.extraction_tools import _ADDRESS_RE
    match = _ADDRESS_RE.search(text)
    assert match is not None and match.group(0) == expected


def test_both_readers_share_one_suffix_list():
    """
    The drift is the defect, not the missing word. Pin that the builder builds
    its pattern from the scanner's constants so a suffix added to one is not
    absent from the other.
    """
    import inspect

    from app.builder import conversation

    source = inspect.getsource(conversation)
    assert "_STREET_SUFFIXES" in source and "_HOUSE_NUMBER" in source, (
        "the builder should compose its address pattern from the shared "
        "constants in agents/tools/extraction_tools.py, not restate them"
    )


# ── a precise answer is not no answer ───────────────────────────────────────
#
# Finding 8. Each of these produced NOTHING — not a wrong value, no value —
# so the builder asked again and the bare word "No." was the only thing that
# worked. A homeowner who answers carefully should not do worse than one who
# answers curtly.


def test_femas_own_name_for_the_floodplain_is_understood():
    """
    "special flood hazard area" is the term on the FIRM panel, so it is what a
    diligent applicant writes. It was in neither the positive nor the negative
    list, so the sentence matched nothing and the "outside" never had anything
    to negate.
    """
    assert extract_facts(
        "outside the special flood hazard area and more than 100 feet from the boundary"
    ).get("in_or_near_floodplain") is False


def test_a_span_answer_reaches_the_fact_that_reads_it():
    """
    `_resolve_structural_calcs` consults `exceeds_prescriptive_spans`, and
    nothing anywhere could set it — the resolver asked for a fact no extractor
    produced. A registry key with no writer is invisible until somebody answers
    the question it belongs to.
    """
    assert extract_facts(
        "nothing over a 12-foot header or 20-foot unsupported span"
    ).get("exceeds_prescriptive_spans") is False


def test_mentioning_a_header_is_not_claiming_to_exceed_the_tables():
    """
    Positives are narrow on purpose. A 12-foot header is not by itself a claim
    that the prescriptive tables do not cover it, and over-requiring structural
    calculations is the same failure as a false Fire Prevention review.
    """
    assert extract_facts(
        "there is a 12-foot header over the opening"
    ).get("exceeds_prescriptive_spans") is not True


def test_framing_that_really_does_exceed_them_still_says_so():
    assert extract_facts(
        "we need an engineered beam for the long span"
    ).get("exceeds_prescriptive_spans") is True


def test_stating_the_addition_size_directly_is_read():
    """
    "The addition is 384 sq ft" — subject, verb, number. The tester's 384 was
    ignored and only recovered later from the separate "16 by 24" dimensions.
    """
    assert extract_facts("the addition is 384 sq ft").get("added_gfa_sqft") == 384.0


# ── a draft must not contradict itself ──────────────────────────────────────


def _austin_addition_with_a_bathroom():
    """
    Built through the regex extractor only. `respond` will also call the Haiku
    assist when ANTHROPIC_API_KEY is set, and a test that quietly depends on a
    network call passes on one machine and fails on another — this one did,
    which is how the gap below was found.
    """
    from app.builder.project import PermitProject
    from app.builder.conversation import respond

    project = PermitProject(id="t-draft", jurisdiction="austin", permit_type="addition")
    respond(
        project,
        "1712 Mockingbird Bend. One-story 384 sq ft addition with a new "
        "accessible bedroom and bathroom.",
    )
    assert project.facts.get("adds_bathroom") is True, (
        "the regex extractor alone must read this sentence"
    )
    return project


@pytest.mark.parametrize("text,expected", [
    ("a new accessible bedroom and bathroom", {"adds_bedroom": True, "adds_bathroom": True}),
    ("new bedroom and bathroom", {"adds_bedroom": True, "adds_bathroom": True}),
    ("no new bedroom or bathroom", {"adds_bedroom": False, "adds_bathroom": False}),
])
def test_one_new_distributes_across_the_rooms_it_governs(text, expected):
    """
    The positive twin of the list-negation bug. "New bedroom and bathroom" set
    adds_bedroom and left adds_bathroom unknown, and an adjective between the
    marker and the noun — "new ACCESSIBLE bedroom" — broke both. Negation
    distributes the same way, or the shorter answer is the better one again.
    """
    facts = extract_facts(text)
    for key, value in expected.items():
        assert facts.get(key) is value, (key, facts)


def test_an_existing_room_is_not_a_new_one():
    """The marker is required, so nothing here fires."""
    facts = extract_facts("the existing bathroom stays as it is")
    assert facts.get("adds_bathroom") is not True


def test_the_application_explains_why_plumbing_is_required():
    """
    Finding 9. The accepted application listed Plumbing under required trades
    while displaying `adds_plumbing = null`, on the same page, for a project
    with a stated new bathroom.

    The inference was right — a new bathroom means plumbing — but it reached
    past the fact reader into the raw facts, so nothing recorded WHY plumbing
    was there and the blank it had read stayed on the page.
    """
    from app.builder.drafts import draft_slot

    draft = _austin_addition_with_a_bathroom()
    rendered = draft_slot(draft, "permit_application")

    trades = next(
        row[1] for row in rendered.blocks[0]["rows"]
        if row[0] == "Trade permits required"
    )
    assert "Plumbing" in trades
    assert "adds_bathroom" in rendered.derived_from, (
        "the fact that justifies the Plumbing line has to be recorded as used"
    )


def test_the_draft_never_shows_a_null_for_something_it_concluded():
    """The specific artifact: `adds_plumbing = null` next to required Plumbing."""
    from app.builder.drafts import draft_slot

    rendered = draft_slot(_austin_addition_with_a_bathroom(), "permit_application")
    assumed = dict(rendered.assumptions)
    assert assumed.get("adds_plumbing") is True


# ── an upload is not a seal, and one sheet is not two documents ─────────────


def _nyc_conversion_with_an_upload(*, sealed: bool):
    """A project with one slot marked PROVIDED, which is what an upload does."""
    from app.builder.drafts import CAPABILITIES
    from app.builder.project import PermitProject
    from app.builder.conversation import respond
    from app.builder.slots import SlotState

    # `create` builds the slots; the bare constructor leaves them empty, which
    # makes a handoff test silently pass over nothing.
    project = PermitProject.create("nyc", "garage_conversion")
    respond(project, "222-15 Hillside Ave. Converting the existing 240 sq ft garage.")
    slot = next(
        (
            s for s in project.slots
            if (cap := CAPABILITIES.get(s.id)) is not None
            and cap.requires_seal is sealed
        ),
        None,
    )
    if slot is None:
        pytest.skip(f"no requires_seal={sealed} slot on this project")
    slot.state = SlotState.PROVIDED
    return project, slot


def test_uploading_to_a_sealed_requirement_leaves_it_on_the_handoff():
    """
    Finding 6. A plan whose own title block read "UNSEALED — NYS PE/RA REVIEW
    REQUIRED" was attached to a sealed-drawings requirement. The slot went
    PROVIDED, dropped off the handoff, and the outstanding sealed-item count
    went down — telling the applicant the riskiest item on the packet was
    handled.

    Nothing in the builder can verify a seal; it is a stamp, often an image.
    So an upload into a seal-required slot stays listed, for the same reason a
    draft never counts as done.
    """
    from app.builder.drafts import handoff_items

    project, slot = _nyc_conversion_with_an_upload(sealed=True)
    listed = {item.slot_id for item in handoff_items(project)}
    assert slot.id in listed, "an upload silently cleared a sealed requirement"

    item = next(i for i in handoff_items(project) if i.slot_id == slot.id)
    assert item.requires_seal is True
    assert "seal" in item.rationale.lower()


def test_a_slot_with_no_seal_requirement_still_clears_on_upload():
    """The fix must not make every upload meaningless."""
    from app.builder.drafts import handoff_items

    project, slot = _nyc_conversion_with_an_upload(sealed=False)
    assert slot.id not in {i.slot_id for i in handoff_items(project)}


def test_the_project_names_itself_once_the_address_lands():
    """
    Finding 10. The NYC project stayed "Untitled Garage Conversion" after
    receiving the address and had to be renamed by hand.

    Not a naming bug — `display_name` already prefers a trusted address. It was
    the address bug wearing a different hat: the Queens house number would not
    parse, so there was no trusted address to name it with. Pinned here because
    the symptom and the cause are in different files, and a future regression in
    one would look like a bug in the other.
    """
    from app.builder.project import PermitProject
    from app.builder.conversation import respond

    project = PermitProject.create("nyc", "garage_conversion")
    assert project.display_name == "Untitled Garage Conversion"
    respond(
        project,
        "222-15 Hillside Ave, Queens NY 11427. Converting the existing 240 "
        "sq ft garage to an office, laundry and half bath.",
    )
    assert project.display_name == "222-15 Hillside Ave"
