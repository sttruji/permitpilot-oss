"""
Basement or cellar — the one NYC answer that decides whether a project exists.

NYC defines the two by ratio, not by name: a BASEMENT has at least half its
height above curb level, a CELLAR has more than half below. City of Yes permits
a basement apartment as an ADU typology and does not permit a cellar one, so
for a below-grade unit this is not a document requirement — it is the question
of whether there is a project at all.

The builder refused to answer it until 2026-09-18, on the grounds that the
filed determination needs measured grade at every face of the building. That is
true of the FILED artifact, and the draft says so on its face while carrying
`satisfies_requirement=False`. It is not true of the arithmetic, and withholding
the arithmetic meant an applicant discovered their cellar after paying for
drawings.

The tests that matter most here are the ones about being WRONG. A confident
"BASEMENT" over a cellar is worse than no answer, because it is acted on.
"""

from __future__ import annotations

import pytest

from app.builder.conversation import extract_facts
from app.builder.drafts import CAPABILITIES, draft_slot
from app.builder.jurisdictions import builder_permit_types
from app.builder.project import DRAFT_INPUT_FACTS, FACT_PROMPTS, PermitProject
from app.builder.slots import DRAFTABLE_SLOT_IDS

SLOT = "cellar_basement_determination"


def project_with(height=None, above=None, permit_type="adu") -> PermitProject:
    p = PermitProject.create("nyc", permit_type)
    if height is not None:
        p.facts.set("below_grade_ceiling_height_ft", height, "stated")
    if above is not None:
        p.facts.set("below_grade_height_above_curb_ft", above, "stated")
    return p


def determination(height=None, above=None) -> str:
    draft = draft_slot(project_with(height, above), SLOT)
    for block in draft.blocks:
        if block["type"] == "table":
            for row in block["rows"]:
                if row[0] == "Determination":
                    return row[1]
    raise AssertionError("draft has no Determination row")


def notes(height=None, above=None) -> str:
    draft = draft_slot(project_with(height, above), SLOT)
    return " ".join(
        line for b in draft.blocks if b["type"] == "notes" for line in b["lines"]
    )


# ── the arithmetic ────────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "height,above,expected",
    [
        (8, 3, "CELLAR"),      # 37.5% above — clearly below half
        (8, 5, "BASEMENT"),    # 62.5% above
        (10, 2, "CELLAR"),
        (10, 8, "BASEMENT"),
        (7.5, 4, "BASEMENT"),  # 53%
        (7.5, 3, "CELLAR"),    # 40%
    ],
)
def test_the_ratio_decides(height, above, expected):
    assert determination(height, above) == expected


def test_exactly_half_is_a_basement():
    """
    "At least half its height above curb level" — so the boundary belongs to
    BASEMENT. Off by one here flips a legal project into an illegal one, or
    the reverse, on the exact case most likely to be argued.
    """
    assert determination(8, 4) == "BASEMENT"


def test_a_hair_under_half_is_a_cellar():
    assert determination(8, 3.99) == "CELLAR"


# ── being wrong is worse than being silent ────────────────────────────────────

def test_nothing_known_determines_nothing():
    """
    No guess from no data. The answer decides whether a dwelling unit is legal,
    and a confident wrong answer is acted on where an open question is asked
    about.
    """
    assert determination() == "NOT YET DETERMINED"


def test_half_the_measurements_determines_nothing():
    """
    A height alone cannot imply a ratio. Defaulting the missing number to zero
    would read as "entirely below curb" and condemn a legal basement.
    """
    assert determination(8, None) == "NOT YET DETERMINED"
    assert determination(None, 4) == "NOT YET DETERMINED"


def test_impossible_measurements_are_named_not_averaged():
    """
    Height above curb exceeding total height cannot be true of one space — the
    two were taken from different references. Silently clamping to 100% would
    turn a measuring error into a confident BASEMENT.
    """
    assert determination(8, 9) == "MEASUREMENTS DISAGREE"
    assert "re-measure" in notes(8, 9).lower()


def test_zero_height_does_not_divide_by_zero():
    assert determination(0, 0) == "NOT YET DETERMINED"


# ── what the draft tells the applicant ────────────────────────────────────────

def test_a_cellar_says_the_apartment_is_not_allowed():
    """
    The consequence is the whole point. A determination that says "CELLAR" and
    leaves the reader to look up what that means has not helped them.
    """
    text = notes(8, 3).lower()
    assert "may not" in text
    assert "city of yes" in text


def test_a_basement_does_not_imply_the_project_is_clear():
    """
    Basement permits a unit; it does not make it habitable. Letting a reader
    walk away thinking the question is settled would be its own overclaim.
    """
    text = notes(8, 5).lower()
    assert "habitab" in text


def test_the_draft_says_the_section_governs():
    """
    The objection the old DESIGNER capability carried was right and is kept:
    the filed determination comes from a surveyed section. The draft must say
    so rather than presenting itself as the answer of record.
    """
    for h, a in ((8, 3), (8, 5), (None, None)):
        text = notes(h, a).lower()
        assert "section" in text
        assert "governs" in text


def test_the_draft_does_not_satisfy_the_requirement():
    """
    Real work, still open. Accepting it must not tick the slot and remove it
    from the handoff — the same rule the TPP and cost affidavit follow.
    """
    assert CAPABILITIES[SLOT].draftable
    assert CAPABILITIES[SLOT].satisfies_requirement is False


# ── wiring ────────────────────────────────────────────────────────────────────

def test_both_draftable_lists_include_it():
    """
    `slots.py` is a leaf and cannot import `drafts.py`, so the two lists are
    held together by agreement. NYC drafted nothing at all on any type once
    because of a gap exactly like this.
    """
    assert SLOT in DRAFTABLE_SLOT_IDS
    assert SLOT in {c.slot_id for c in CAPABILITIES.values() if c.draftable}


def test_the_builder_knows_to_ask_for_the_measurements():
    """
    A draftable sheet nobody is asked the inputs for comes out with a hole in
    it every time.
    """
    assert DRAFT_INPUT_FACTS[SLOT] == (
        "below_grade_ceiling_height_ft",
        "below_grade_height_above_curb_ft",
    )
    for key in DRAFT_INPUT_FACTS[SLOT]:
        assert key in FACT_PROMPTS, f"{key} has no question"


def test_it_reaches_the_nyc_types_that_have_the_slot():
    """
    adu and garage_conversion carry the cellar slot; the interior remodels do
    not. Asserted per type rather than per city — NYC's five types passed a
    per-city check once while four of them drafted nothing.
    """
    with_slot = []
    for permit_type in builder_permit_types("nyc"):
        p = PermitProject.create("nyc", permit_type)
        ids = {s.id for s in p.slots if s.applicability.value != "not_required"}
        if SLOT in ids:
            with_slot.append(permit_type)
    assert set(with_slot) == {"adu", "garage_conversion"}, with_slot


# ── the measurements can be spoken ────────────────────────────────────────────

@pytest.mark.parametrize(
    "said,key,value",
    [
        ("the ceiling height is 8 feet", "below_grade_ceiling_height_ft", 8.0),
        ("floor-to-ceiling is about 7.5 ft", "below_grade_ceiling_height_ft", 7.5),
        ("it sits 4 feet above curb level", "below_grade_height_above_curb_ft", 4.0),
        ("about 3 ft above the curb", "below_grade_height_above_curb_ft", 3.0),
        ("roughly 2 feet above grade", "below_grade_height_above_curb_ft", 2.0),
        # Phrasings from an actual walkthrough, not invented ones. The first
        # version of these patterns passed every example I wrote and failed on
        # the first sentence a persona typed — "the ceiling height DOWN THERE
        # is 8 feet" — because natural speech puts words between the label and
        # the number. Tests written from the same mental model as the regex
        # cannot catch that; a real transcript can.
        ("the ceilings are only about 7 ft down there",
         "below_grade_ceiling_height_ft", 7.0),
        ("roughly 3 feet of it sits above the curb",
         "below_grade_height_above_curb_ft", 3.0),
    ],
)
def test_measurements_are_extracted_from_speech(said, key, value):
    assert extract_facts(said).get(key) == value


def test_a_unitless_number_is_not_a_measurement():
    """
    "the ceiling is 8" could be feet, or a count of something else. A wrong
    height does not produce a vague answer here — it produces a confident
    determination about the wrong space, so the unit is required.
    """
    facts = extract_facts("the ceiling is 8")
    assert "below_grade_ceiling_height_ft" not in facts


def test_the_two_measurements_do_not_capture_each_other():
    """
    They appear in the same breath and are both "N feet". Crossing them swaps
    numerator and denominator and inverts the answer.
    """
    facts = extract_facts("ceiling height is 8 feet, about 3 feet above curb level")
    assert facts.get("below_grade_ceiling_height_ft") == 8.0
    assert facts.get("below_grade_height_above_curb_ft") == 3.0


def test_the_sentence_a_real_persona_typed():
    """
    Verbatim from a builder walkthrough on 2026-09-18. Both numbers arrive in
    one sentence, each with words between the label and the figure, and the
    builder answered "I didn't catch a fact in that one".
    """
    facts = extract_facts(
        "The ceiling height down there is 8 feet, and about 3 feet of it is "
        "above curb level."
    )
    assert facts.get("below_grade_ceiling_height_ft") == 8.0
    assert facts.get("below_grade_height_above_curb_ft") == 3.0


def test_a_loose_gap_does_not_cross_into_another_number():
    """
    The widened patterns allow intervening words, bounded so they cannot span
    a sentence or skip a digit. "the lot is 8 feet wide" must not become a
    ceiling height just because the word appeared earlier in the line.
    """
    facts = extract_facts("the ceiling height is fine, the lot is 8 feet wide")
    assert "below_grade_ceiling_height_ft" not in facts


@pytest.mark.parametrize(
    "said,expected",
    [
        ("I want to turn the basement into a rental apartment", True),
        ("a basement apartment for my mother", True),
        ("finishing the basement", True),
        ("converting the cellar into an apartment", True),
        ("no basement work", False),
        ("not touching the basement", False),
    ],
)
def test_basement_vocabulary_triggers_the_determination(said, expected):
    """
    The gap the walkthrough found. The NEGATIVE list already knew the word —
    "no basement work" turned this off — while the positive list knew only
    "cellar", so the most common way to describe the project set nothing and
    the determination never ran.

    That asymmetry is backwards for this fact specifically: almost nobody says
    cellar, and an applicant who says "basement" is exactly the one who needs
    the arithmetic, because they may be wrong.
    """
    assert extract_facts(said).get("does_cellar_work") is expected


def test_describing_a_basement_is_not_scoping_work_in_it():
    """Phrase-scoped, so a bare mention is not a scope."""
    assert "does_cellar_work" not in extract_facts("the basement stairs are steep")


def test_the_readback_does_not_prejudge_the_determination():
    """
    An applicant who said "basement" and was read back "cellar work in scope"
    has been handed the determination's conclusion before it ran — and the
    conclusion that makes their project illegal.
    """
    from app.builder.project import FACT_READBACK

    label = FACT_READBACK["does_cellar_work"]
    assert "cellar" not in label["yes"].lower()
    assert "cellar" not in label["no"].lower()


# ── habitability: the brief, not the finding ──────────────────────────────────

HAB = "habitability_compliance"


def habitability(height=None, above=None, permit_type="garage_conversion"):
    return draft_slot(project_with(height, above, permit_type), HAB)


def hab_text(height=None, above=None) -> str:
    d = habitability(height, above)
    parts = [d.title]
    for b in d.blocks:
        if b["type"] == "table":
            parts += [" ".join(str(c) for c in row) for row in b["rows"]]
        else:
            parts += b["lines"]
    return " ".join(parts)


def test_every_number_on_the_habitability_sheet_is_sourced():
    """
    The property that replaced "state no thresholds at all".

    The first version of this sheet printed no limits, because the repo carried
    none for New York and inventing one would have put a fabricated code figure
    in front of a designer who would reasonably read it as sourced. The
    provisions are now researched into docs/research/nyc_permits.md and encoded
    in rules/nyc.py, so the sheet states them — and this test is what keeps the
    old guarantee alive under the new design.

    Every number on the sheet must be either something the applicant supplied
    or a threshold declared in the rules module. A figure from neither is an
    invented one, which is the failure the original test existed to prevent.
    """
    import re

    from app.builder.rules import nyc as nyc_rules

    supplied = {"8", "8.0", "3", "3.0"}
    thresholds = {
        f"{nyc_rules.MIN_CEILING_HABITABLE_FT:g}",
        f"{nyc_rules.MIN_CEILING_BASEMENT_1_2_FAMILY_FT:g}",
        f"{nyc_rules.MIN_NATURAL_LIGHT_SHARE:.0%}".rstrip("%"),
        f"{nyc_rules.MIN_NATURAL_VENTILATION_SHARE:.0%}".rstrip("%"),
    }
    # Citations are sourced by definition, so remove them from the text before
    # scanning rather than trying to enumerate their digits — "1208.2" and
    # "1203.5.1.2.1" tokenise differently depending on where you cut them, and
    # a test that has to guess its own tokenisation is a test that will lie.
    text = hab_text(8, 3)
    for citation in nyc_rules.HABITABILITY_CITATIONS.values():
        text = text.replace(citation, "")
    text = text.replace(nyc_rules.LL49_PROGRAM_AREA_NOTE, "")

    allowed = supplied | thresholds
    found = set(re.findall(r"\d+(?:\.\d+)?", text))
    invented = {n for n in found if n not in allowed}
    assert not invented, (
        f"habitability sheet printed numbers from neither the applicant nor "
        f"rules/nyc.py: {sorted(invented)}"
    )


def test_the_thresholds_are_new_yorks_not_the_model_codes():
    """
    The reason this had to be researched rather than recalled.

    NYC amends the IBC upward on two of the three. Light is 10% where the IBC
    says 8%; habitable-space ventilation is 5% where it says 4%; and the
    habitable ceiling is 8 ft where the IBC says 7 ft 6 in. Every figure a
    reasonable person would supply from memory is wrong for New York.
    """
    from app.builder.rules import nyc as nyc_rules

    assert nyc_rules.MIN_NATURAL_LIGHT_SHARE == 0.10, "IBC's 8% is not NYC's"
    assert nyc_rules.MIN_NATURAL_VENTILATION_SHARE == 0.05, "IBC's 4% is not NYC's"
    assert nyc_rules.MIN_CEILING_HABITABLE_FT == 8.0
    assert nyc_rules.MIN_CEILING_BASEMENT_1_2_FAMILY_FT == 7.0


def test_the_sheet_cites_where_each_limit_comes_from():
    """A threshold a designer cannot trace is one they have to re-derive."""
    text = hab_text(8, 5)
    for citation in ("1208.2", "1205.2.1", "1203.5.1.2.1"):
        assert citation in text, citation


def test_the_ll49_carve_out_is_named_not_applied():
    """
    Local Law 49 modifies ceiling height, egress, light and air for 1-2 family
    buildings in the East New York Program Area ONLY. DOB's own basement
    guidance is written for that programme, and encoding its relaxed numbers as
    general thresholds would hand every NYC applicant a pilot's rules — the
    same shape as Subchapter F reaching New York.

    So the sheet names the programme and does not pretend to check it.
    """
    text = hab_text(8, 5)
    assert "Local Law 49" in text
    assert "East New York" in text


def test_it_carries_the_measurement_already_stated():
    """The transcription half — the part that is honestly draftable."""
    assert "8 ft" in hab_text(8, 5)
    assert "7.5 ft" in hab_text(7.5, 5), "a non-integer must keep its decimal"


def test_it_names_what_settles_each_test():
    """
    A row that names a test without saying what settles it is not useful. The
    unmeasured ones say what has to be collected; the measured one says what it
    was compared against.
    """
    text = hab_text().lower()
    for phrase in ("glazed area", "openable area", "route", "ft"):
        assert phrase in text, phrase


def test_a_cellar_makes_habitability_moot_and_says_so():
    """
    The most useful line on the sheet. A cellar may not contain a dwelling unit
    at all, so for a planned unit the four tests are not difficult — they are
    beside the point, and the obstacle is the determination.
    """
    text = hab_text(8, 3).lower()          # 38% above curb — cellar
    assert "cellar" in text
    assert "moot" in text or "not the obstacle" in text


def test_a_basement_does_not_get_the_cellar_warning():
    """The cross-reference must not fire where it does not apply."""
    text = hab_text(8, 5).lower()          # 62% above curb — basement
    assert "not the obstacle" not in text


def test_unknown_measurements_get_no_cross_reference():
    assert "not the obstacle" not in hab_text().lower()


def test_the_brief_does_not_satisfy_the_requirement():
    assert CAPABILITIES[HAB].draftable
    assert CAPABILITIES[HAB].satisfies_requirement is False


def test_egress_stays_with_the_design_professional():
    """
    Ceiling height became a real check because its inputs are collectable.
    Egress cannot: it is a route, not a ratio — occupancy, travel distance, the
    path out of the building. It must stay explicitly with the RDP rather than
    drifting into something the sheet appears to answer.
    """
    text = hab_text(8, 5).lower()
    assert "design professional" in text
    assert "route" in text


def test_habitability_is_in_both_draftable_lists():
    assert HAB in DRAFTABLE_SLOT_IDS
    assert HAB in {c.slot_id for c in CAPABILITIES.values() if c.draftable}


def test_habitability_reaches_both_types_that_create_living_space():
    """
    Asserted per type — a per-city check passed once while four of five NYC
    types drafted nothing.

    The ADU checklist did not carry this slot at all until 2026-09-18, so an
    NYC accessory dwelling unit was never checked for ceiling height, light,
    ventilation or egress — by the builder OR by the scanner that grades
    against the same file. An ADU is habitable space by definition, and the
    identical slot was already on NYC's garage conversion checklist, so this
    was a gap rather than a decision.
    """
    with_slot = {
        pt for pt in builder_permit_types("nyc")
        if HAB in {
            s.id for s in PermitProject.create("nyc", pt).slots
            if s.applicability.value != "not_required"
        }
    }
    assert with_slot == {"adu", "garage_conversion"}, with_slot


# ── light and ventilation as real checks ──────────────────────────────────────

def hab_rows(**facts):
    p = PermitProject.create("nyc", "adu")
    for k, v in facts.items():
        if v is not None:
            p.facts.set(k, v, "stated")
    d = draft_slot(p, HAB)
    return {r[0]: r for b in d.blocks if b["type"] == "table" for r in b["rows"]}


def test_natural_light_passes_at_ten_percent():
    """BC 1205.2.1 — 10% of the room's floor area, not the IBC's 8%."""
    rows = hab_rows(habitable_room_floor_area_sqft=180,
                    habitable_room_glazed_area_sqft=18)
    assert rows["Natural light"][2].startswith("MEETS")


def test_natural_light_fails_just_below():
    rows = hab_rows(habitable_room_floor_area_sqft=180,
                    habitable_room_glazed_area_sqft=17)
    detail = rows["Natural light"][2]
    assert detail.startswith("BELOW")
    assert "Short by" in detail


def test_the_ibc_figure_would_have_passed_a_failing_room():
    """
    The concrete cost of recalling instead of sourcing. 8% of 180 is 14.4 sq
    ft; NYC needs 18. A room with 15 sq ft of glass passes the IBC and fails
    New York, and the builder would have told the applicant it was fine.
    """
    rows = hab_rows(habitable_room_floor_area_sqft=180,
                    habitable_room_glazed_area_sqft=15)
    assert rows["Natural light"][2].startswith("BELOW")


def test_ventilation_uses_the_habitable_five_percent():
    """
    BC 1203.5.1.2.1 (habitable, 5%) not 1203.5.1.1.1 (occupiable, 4%). At 180
    sq ft that is 9 sq ft against 7.2 — a room with 8 sq ft openable passes the
    wrong test and fails the right one.
    """
    rows = hab_rows(habitable_room_floor_area_sqft=180,
                    habitable_room_openable_area_sqft=8)
    assert rows["Ventilation"][2].startswith("BELOW")
    rows = hab_rows(habitable_room_floor_area_sqft=180,
                    habitable_room_openable_area_sqft=9)
    assert rows["Ventilation"][2].startswith("MEETS")


def test_no_floor_area_means_no_ratio_rather_than_a_guess():
    """
    A ratio needs a denominator. Defaulting one would decide the test instead
    of running it — and would decide it from nothing.
    """
    rows = hab_rows(habitable_room_glazed_area_sqft=20)
    detail = rows["Natural light"][2]
    assert "MEETS" not in detail and "BELOW" not in detail
    assert "nothing to take a percentage of" in detail


def test_openable_is_never_derived_from_glazed():
    """
    A fixed pane has glass and opens nothing. Inferring openable area from
    glazed area would invent the number that decides ventilation — so a room
    with glass stated and openable unstated must report ventilation as
    unmeasured, not as a fraction of the glass.
    """
    rows = hab_rows(habitable_room_floor_area_sqft=180,
                    habitable_room_glazed_area_sqft=40)
    detail = rows["Ventilation"][2]
    assert "MEETS" not in detail and "BELOW" not in detail
    assert "not been measured" in detail


def test_the_sheet_says_it_tested_one_room():
    """
    The tests are per room served. A sheet that passes one room and reads as
    passing the unit is the most likely way this gets misused.
    """
    d = draft_slot(project_with(8, 5), HAB)
    notes = " ".join(l for b in d.blocks if b["type"] == "notes" for l in b["lines"])
    assert "one room" in notes.lower()
    assert "not passing for the unit" in notes.lower()


@pytest.mark.parametrize("said,key,value", [
    ("the room is 180 square feet", "habitable_room_floor_area_sqft", 180.0),
    ("the habitable space is 150 sq ft", "habitable_room_floor_area_sqft", 150.0),
    ("the window is 12 sq ft", "habitable_room_glazed_area_sqft", 12.0),
    ("about 6 sq ft opens", "habitable_room_openable_area_sqft", 6.0),
    ("openable area is 6 square feet", "habitable_room_openable_area_sqft", 6.0),
])
def test_room_areas_are_extracted(said, key, value):
    assert extract_facts(said).get(key) == value


def test_a_room_area_does_not_capture_the_window_area():
    """
    The bug this ordering exists to prevent. With a free gap,
    "180 sq ft room with 20 sq ft of glass" matched "room with 20 sq ft" and
    recorded the ROOM as 20 sq ft — a wrong number the applicant was told was
    understood, which is worse than extracting nothing.
    """
    facts = extract_facts("180 sq ft room with 20 sq ft of glass")
    assert facts.get("habitable_room_floor_area_sqft") == 180.0
    assert facts.get("habitable_room_glazed_area_sqft") == 20.0


def test_room_areas_do_not_capture_the_lot_or_the_house():
    """Four sq-ft facts share a unit; only vocabulary keeps them apart."""
    facts = extract_facts("the lot is 2000 sq ft and the house is 2400 sq ft")
    assert "habitable_room_floor_area_sqft" not in facts
    assert facts.get("lot_area_sqft") == 2000.0
