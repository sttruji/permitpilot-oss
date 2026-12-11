"""
Conversation extraction against the way homeowners actually type.

Separate from test_permit_builder.py because these cases have a different
provenance: each one was typed into the running UI during a manual walkthrough
by somebody pretending to have never seen a permit checklist. The scripted
prompts in the scenario WALKTHROUGH all passed; these are what happened when
the phrasing drifted a few words away from them.
"""

import pytest

from app.builder.conversation import extract_facts

# ── Homeowner phrasing (found by walking the UI as a first-time user) ────────
#
# Every case below is something a homeowner actually typed during a manual
# walkthrough, not something invented to exercise a branch. Two of them were
# silently dropped at the time, which is why they are here.


@pytest.mark.parametrize(
    "text,expected",
    [
        # Hedges. Homeowners do not know square footages to the foot. Only
        # `added_gfa_sqft` used to allow "about", so this worked for the
        # addition and silently failed for everything else.
        ("the lot is about 7405 square feet", "lot_area_sqft"),
        ("our lot is roughly 7,405 sq ft", "lot_area_sqft"),
        ("footprint is approximately 2100", "building_footprint_sqft"),
        ("impervious is around 3000", "impervious_area_sqft"),
        ("adding about 620 sq ft", "added_gfa_sqft"),
        # "the house is N" — how somebody who has never said "gross floor
        # area" states their existing area. Previously required the literal
        # word "existing".
        ("the house is 1680 square feet", "existing_gfa_sqft"),
        ("the home measures ~1680 square feet", "existing_gfa_sqft"),
        ("no idea what that is. the house is 1680 square feet", "existing_gfa_sqft"),
    ],
)
def test_homeowner_phrasings_extract(text, expected):
    assert expected in extract_facts(text)


def test_addition_to_the_house_is_not_read_as_existing_area():
    """
    The guard on the "house is N" pattern.

    "the addition to the house is 620 sq ft" contains the literal substring
    "house is 620 sq ft". Recording that as the EXISTING area is worse than
    extracting nothing: it is a wrong number the user was told was understood,
    and it feeds FAR directly.
    """
    assert "existing_gfa_sqft" not in extract_facts(
        "the addition to the house is 620 sq ft"
    )


def test_partial_extraction_is_reported_not_silent():
    """
    A measurement we could not place must be named.

    Total failure already announced itself. Partial failure did not, so
    "the address is X and the lot is about 7405 square feet" replied
    "Got it — address = X" and dropped the area without a word.
    """
    from app.builder.conversation import unclaimed_measurements

    text = "we have 4200 sq ft of patio out back"
    extracted = extract_facts(text)
    assert unclaimed_measurements(text, extracted) == (4200.0,)


def test_measurements_we_did_record_are_not_reported_as_missed():
    """No false alarms — the check compares values, not match spans."""
    from app.builder.conversation import unclaimed_measurements

    text = "the lot is 7405 sq ft and the house is 1680 sq ft"
    extracted = extract_facts(text)
    assert unclaimed_measurements(text, extracted) == ()


# ── Readback vocabulary ─────────────────────────────────────────────────────


def test_every_prompted_fact_has_a_readback():
    """
    The guard that keeps identifiers out of the chat.

    The confirmation line was built from the fact KEY, so it read "adds bedroom
    = True" and "driveway or rowwork = False" at the customer. FACT_READBACK
    replaces that — but only for keys somebody remembered to add. This test is
    what makes adding a fact without its phrasing a failing build rather than a
    leak nobody notices until it is on screen.
    """
    from app.builder.project import FACT_PROMPTS, FACT_READBACK

    missing = sorted(set(FACT_PROMPTS) - set(FACT_READBACK))
    assert not missing, f"facts with no readback phrasing: {missing}"


def test_boolean_facts_have_both_phrasings():
    """
    "no" is not "not " + "yes".

    Negating mechanically produces "not driveway or rowwork". Both directions
    have to be written out.
    """
    from app.builder.project import FACT_READBACK

    bad = [
        key
        for key, spec in FACT_READBACK.items()
        if ("yes" in spec or "no" in spec) and not ("yes" in spec and "no" in spec)
    ]
    assert not bad, f"boolean facts missing a phrasing: {bad}"


def test_readback_never_emits_raw_identifiers():
    """No underscores, no '= True', no 'sqft' reaching the user."""
    from app.builder.project import FACT_PROMPTS, describe_fact

    samples = {bool: True, float: 1680.0, int: 1954, str: "1802 W 39th St"}
    for key in FACT_PROMPTS:
        for value in samples.values():
            out = describe_fact(key, value)
            assert "_" not in out, f"{key} leaked an identifier: {out!r}"
            assert "True" not in out and "False" not in out, f"{key}: {out!r}"


def test_year_is_not_thousands_grouped():
    """"built 1,954" was the first thing the new formatter got wrong."""
    from app.builder.project import describe_fact

    assert describe_fact("year_built", 1954) == "built 1954"


def test_unit_count_reads_as_a_counted_noun():
    from app.builder.project import describe_fact

    assert describe_fact("unit_count", 1) == "1 dwelling unit"
    assert describe_fact("unit_count", 2) == "2 dwelling units"


def test_footprint_readback_states_which_footprint():
    """
    The label carries the disambiguation the PROMPT carries.

    "What's the total building footprint after the addition?" is unambiguous —
    but only if you saw it. Somebody who volunteers "footprint is 2100" never
    does, so the confirmation has to say which number it just recorded.
    """
    from app.builder.project import describe_fact

    assert "after the addition" in describe_fact("building_footprint_sqft", 2100.0)


# ── "I don't know" is not an answer ──────────────────────────────────────────


@pytest.mark.parametrize(
    "text",
    [
        "no idea about the floodplain honestly",
        "not sure about the floodplain",
        "I don't know if there's a creek",
        "no clue whether we are in a historic district",
        "I'd have to check whether we're in the wildland urban interface",
        "hard to say if there's a pipeline near us",
    ],
)
def test_admitting_ignorance_states_nothing(text):
    """
    An unknown must stay unknown.

    The boolean signals used to be matched against the WHOLE message, so the
    mere presence of a topic word set the fact: "no idea about the floodplain"
    contains "floodplain" and recorded in_or_near_floodplain = True. The user
    said they did not know and the builder wrote down the strongest possible
    claim, stamped Provenance.USER, triggered a Floodplain review off it, and
    carried it onto the application as stated fact.

    Fail-closed is the whole reason the trigger model has a third state; this
    is the extractor honouring it.
    """
    assert extract_facts(text) == {}


def test_ignorance_is_scoped_to_its_clause():
    """
    Over-correcting would be its own bug.

    Suppressing the entire message on one hedge would throw away facts the user
    did state. "no idea about the floodplain, but there's definitely no creek"
    knows one thing and not the other, and must record exactly that one.
    """
    got = extract_facts(
        "no idea about the floodplain, but there is definitely no creek"
    )
    assert got == {"within_100ft_of_creek": False}


def test_denials_still_read_as_denials():
    """The guard must not swallow an ordinary "no"."""
    assert extract_facts("no creek, not in the floodplain") == {
        "within_100ft_of_creek": False,
        "in_or_near_floodplain": False,
    }
    assert extract_facts("no driveway work") == {"driveway_or_rowwork": False}


@pytest.mark.parametrize(
    "text",
    [
        (
            "I honestly don't know. The neighbor has a mature pecan maybe 25 "
            "feet from the garage, but I haven't measured its trunk or surveyed "
            "the line."
        ),
        (
            "I don't know. My lender does not require flood insurance, but I "
            "have not checked FloodPro or measured the 100-foot boundary."
        ),
    ],
)
def test_a_later_unchecked_qualification_retracts_the_apparent_answer(text):
    """The second-pass Austin homeowner's unknowns must remain unknown."""
    got = extract_facts(text)
    assert "trees_on_or_adjacent_site" not in got
    assert "in_or_near_floodplain" not in got


def test_interior_city_lot_language_denies_wui():
    got = extract_facts(
        "No. It is an ordinary interior city lot with neighboring houses on "
        "every side—no greenbelt, preserve, canyon, or undeveloped brush nearby."
    )
    assert got.get("in_wildland_urban_interface") is False


def test_bend_is_a_supported_street_suffix():
    got = extract_facts(
        "I own 2407 Sample Bend, Austin, TX 78704. The house was built in 1966."
    )
    assert got.get("address") == "2407 Sample Bend"


def test_partial_garage_conversion_scope_extracts_builder_conditions():
    got = extract_facts(
        "Convert the rear half into an office with a half bath. The front half "
        "stays garage/storage. We will raise the converted floor four inches, "
        "and the garage door stays."
    )
    assert got.get("adds_plumbing") is True
    assert got.get("keeps_part_of_garage") is True
    assert got.get("raises_floor") is True
    assert got.get("closes_garage_door_opening") is False


# ── A plain denial must not be recorded as its opposite ─────────────────────


@pytest.mark.parametrize(
    "text,key",
    [
        ("There's no new kitchen — the kitchen stays exactly where it is.", "adds_kitchen"),
        ("We are not removing a load-bearing wall.", "removes_load_bearing_wall"),
        ("We're not doing any driveway work.", "driveway_or_rowwork"),
        ("Not adding a bathroom.", "adds_bathroom"),
        ("It is not a historic district.", "in_historic_district"),
        ("We are not adding a second story.", "adds_second_story"),
        ("no second story", "adds_second_story"),
    ],
)
def test_plain_denials_are_recorded_as_false(text, key):
    """
    Six of these seven used to be stored as TRUE.

    The negative lists are hand-written literal phrases, so whether a denial
    was understood came down to whether somebody had thought of that exact
    wording. "no second story" was in the list and worked; "not adding a second
    story" was not, so the positive "second story" matched and the fact was
    recorded against a user who had just denied it — stamped Provenance.USER,
    and in San Francisco it pulled a §317 dwelling-unit-loss analysis into the
    packet off a kitchen that was never being touched.

    Worse than the floodplain bug it resembles: there is no hedge to notice, so
    the ignorance guard structurally cannot reach it. Negation has to be read
    from the clause.
    """
    assert extract_facts(text).get(key) is False


@pytest.mark.parametrize(
    "text,key",
    [
        ("we are adding a new kitchen", "adds_kitchen"),
        ("there is a big live oak in the back", "trees_on_or_adjacent_site"),
        ("adding a bedroom and a new bathroom", "adds_bathroom"),
        # The negator governs its own clause only.
        ("no new bedroom but we are adding a bathroom", "adds_bathroom"),
    ],
)
def test_assertions_still_read_as_true(text, key):
    """The negation guard must not swallow an ordinary statement."""
    assert extract_facts(text).get(key) is True


def test_a_denial_and_an_assertion_in_one_clause_asserts():
    """
    Every occurrence must be negated for the fact to be False.

    "no new bedroom, adding a bedroom upstairs" asserts one. Taking the first
    match and stopping would lose it.
    """
    got = extract_facts("no new bedroom, adding a bedroom upstairs")
    assert got.get("adds_bedroom") is True


# ── Found by the San José scenario agent ────────────────────────────────────


def test_a_doubled_denial_is_still_a_denial():
    """
    "No driveway work and no sidewalk work." read as TRUE.

    A negated NEGATIVE is an assertion — "not on city sewer" means they ARE on
    septic — but the first phrase's own "no" sat inside the second phrase's
    look-back window, so the second denial looked negated and the fact
    inverted. Both the full-stop and the "or" phrasings already worked; the
    run-on is the one a homeowner actually types.
    """
    assert extract_facts("No driveway work and no sidewalk work.").get(
        "driveway_or_rowwork"
    ) is False
    # The genuine double negative must still invert.
    assert extract_facts(
        "we're on septic out here, not on city sewer"
    ).get("on_septic_system") is True


def test_a_hedge_after_a_contrastive_retracts_what_preceded_it():
    """
    "X but I'm not sure" is a speaker taking X back.

    Forward scoping alone read this as an assertion followed by an unrelated
    doubt and recorded the tree. The contrastive was resetting the hedge in one
    direction only — right for "no idea about the floodplain BUT there's
    definitely no creek", a turn toward something known, and exactly wrong when
    the turn is toward something doubted. Direction is decided by what follows
    the conjunction.
    """
    assert "trees_on_or_adjacent_site" not in extract_facts(
        "There's an oak out front but I'm not sure it's big enough to matter."
    )
    # The forward case must survive unchanged.
    assert extract_facts(
        "no idea about the floodplain, but there is definitely no creek"
    ).get("within_100ft_of_creek") is False


def test_unit_count_is_clause_scoped_like_every_other_measurement():
    """
    The one extraction pass that still read the raw message.

    "It might be maybe two units when we are done, I honestly have no idea"
    recorded unit_count = 2 at full confidence, through a weak hedge AND a
    strong one, and then decided a density review off it. Missed in the earlier
    conversion because it lives in its own loop rather than _NUMERIC_PATTERNS.
    """
    assert "unit_count" not in extract_facts(
        "It might be maybe two units when we are done, I honestly have no idea."
    )
    assert extract_facts("two units total when we are done").get("unit_count") == 2


def test_no_austin_prose_reaches_another_city():
    """
    Austin's Subchapter F copy was rendering on San José projects.

    `applies_f` was gated on jurisdiction, which made the POSITIVE branch safe
    and left the else unguarded — half a fix. So every non-Austin project got
    "Subchapter F does NOT apply at N units — leave the Subchapter F section of
    the application blank": Texas zoning and an Austin form, on a California
    project, in a string the rail renders verbatim.
    """
    import re

    from app.builder.facts import Provenance
    from app.builder.project import PermitProject

    for slug in ("san_jose", "nyc", "san_francisco"):
        project = PermitProject.create(slug, "addition")
        for key, value in [
            ("lot_area_sqft", 9000.0),
            ("existing_gfa_sqft", 1500.0),
            ("added_gfa_sqft", 500.0),
            ("unit_count", 2),
        ]:
            project.facts.set(key, value, Provenance.USER)

        env = project.envelope()
        surfaces = list(env.warnings) + [c.note or "" for c in env.checks]
        surfaces += [t.name for t in project.triggers()]
        surfaces += [t.reason for t in project.triggers()]
        for text in surfaces:
            assert not re.search(r"\baustin\b|subchapter f", text, re.I), (
                f"{slug} leaked Austin content: {text[:120]}"
            )


# ── The question that manufactured its own false positive ───────────────────
#
# Both cases below were typed into the running San José builder during a
# walkthrough as a homeowner converting an attached garage. Neither is
# invented: they are one message, and it broke two different ways at once.


def test_naming_the_driveway_is_not_driveway_work():
    """
    The impervious-area question asks the user to add up "the roof footprint,
    DRIVEWAY, walkways, patios". Answering it named the driveway, and
    `driveway_or_rowwork` was a bare substring match on that noun — so the
    builder replied "Got it — driveway or right-of-way work in scope" and
    triggered a Public Works right-of-way permit, on its own schedule, for a
    project whose same sentence said nothing outside was changing.

    Three prompts in conversation.py instruct the user to say "driveway",
    including the storm-inlet hint "stand at the end of your driveway". A
    system cannot ask for a word and read that word back as intent.
    """
    facts = extract_facts(
        "Somewhere around 2,400 square feet I think — the house footprint, "
        "the driveway, a front walkway and a small back patio. No shed. "
        "Nothing is changing outside, the garage stays where it is and keeps "
        "the same roof."
    )
    assert facts.get("driveway_or_rowwork") is not True, (
        "naming the driveway as an existing surface was read as scope of work"
    )


@pytest.mark.parametrize(
    "text",
    [
        "we're replacing the driveway",
        "new driveway approach off the street",
        "widening the driveway and cutting a new curb cut",
        "the sidewalk out front gets torn out and repoured",
        "needs an encroachment permit for the right-of-way",
    ],
)
def test_actual_right_of_way_work_still_registers(text):
    """The other half of the fix: the trigger must still fire when it should."""
    assert extract_facts(text).get("driveway_or_rowwork") is True, text


def test_a_numeric_question_answered_in_a_sentence_lands():
    """
    `apply_answer_to_pending` accepted a figure only when it stood ALONE on
    the line. Asked "roughly how much of the lot is hard surface, in square
    feet?", a homeowner who answered in the register the question invites was
    told "2,400 sq ft did not land — I could not tell what that measures",
    directly beneath the builder's own request for that measurement.

    Asserted through `respond` rather than `extract_facts` because the bug
    lives in the seam between them: extraction legitimately cannot place a
    loose number, and the pending question is the context that places it.
    """
    from app.builder.conversation import respond
    from app.builder.project import ChatMessage, FACT_PROMPTS, PermitProject

    project = PermitProject.create("san_jose", "garage_conversion")
    # `pending` is reverse-mapped from the last assistant message, so the
    # question has to have actually been asked.
    project.messages.append(
        ChatMessage(role="assistant",
                    content=FACT_PROMPTS["impervious_area_sqft"])
    )

    reply = respond(
        project,
        "Somewhere around 2,400 square feet I think — the house footprint, "
        "the driveway, a front walkway and a small back patio.",
    )

    assert project.facts.get("impervious_area_sqft") == 2400.0, (
        f"the answer to the pending question was discarded; reply was: {reply}"
    )
    assert "did not land" not in reply


def test_the_disambiguation_offers_the_measurement_it_asked_for():
    """
    When a figure genuinely cannot be placed, the three options offered were a
    fixed string — "the lot, the existing house, or what you are adding" —
    which could not name the thing just asked for. Two loose numbers while
    impervious cover is pending must offer impervious cover.
    """
    from app.builder.conversation import respond
    from app.builder.project import ChatMessage, FACT_PROMPTS, PermitProject

    project = PermitProject.create("san_jose", "garage_conversion")
    # `pending` is reverse-mapped from the last assistant message, so the
    # question has to have actually been asked.
    project.messages.append(
        ChatMessage(role="assistant",
                    content=FACT_PROMPTS["impervious_area_sqft"])
    )

    reply = respond(project, "maybe 2,400 sq ft, or 3,100 sq ft counting the patio")

    if "did not land" in reply:
        assert "impervious cover" in reply, reply


# ── the count before the work is not the count after it ─────────────────────
#
# `unit_count` means the number of dwelling units when the work is DONE.
# People state it as a contrast, and English puts the before-count first:
# "one unit now, two after". The second half almost never repeats the noun, so
# no pattern could see it, while the first half always matched — and the
# extractor stopped at the first hit. Six of ten natural phrasings recorded
# the wrong number.


@pytest.mark.parametrize(
    "text,expected",
    [
        ("one unit now, two after", 2),
        ("one unit now and two when the work is done", 2),
        ("it's 1 unit today, 2 after the ADU", 2),
        ("there is one dwelling unit now; there will be two", 2),
        ("currently 2 units, 3 when finished", 3),
        ("we have 1 unit and we'll end up with 2", 2),
    ],
)
def test_the_after_count_wins_over_the_before_count(text, expected):
    assert extract_facts(text).get("unit_count") == expected, text


def test_a_merger_records_the_count_going_down():
    """
    The case with teeth. "3 units before, 2 after the merger" recorded 3, so
    the count never decreased, so Planning Code §317's dwelling-unit-loss test
    could not fire — on the one project type §317 exists for. A merger that
    reads as no change is a Conditional Use hearing nobody was told about.
    """
    assert extract_facts("3 units before, 2 after the merger")["unit_count"] == 2


@pytest.mark.parametrize(
    "text,expected",
    [
        # Single-count phrasings must be untouched by any of this.
        ("2 dwelling units when the work is done", 2),
        ("there will be 2 units", 2),
        ("the house plus the new ADU, so two units", 2),
        ("it's a single family home", 1),
        ("the only dwelling unit on the lot", 1),
        ("3 units", 3),
        (
            "The owners will keep living in the only dwelling unit during "
            "construction",
            1,
        ),
    ],
)
def test_a_single_stated_count_still_lands(text, expected):
    assert extract_facts(text).get("unit_count") == expected, text


def test_two_counts_and_nothing_saying_which_is_final_refuses():
    """
    Choosing either would be a coin flip presented as a fact. Refusing leaves
    the builder to ask the question outright, which it already knows how to do.

    This needs EVERY match in a clause, not the first: "2 units and 3 units"
    is one clause, and stopping at the first match made a message stating two
    counts look like a message stating one.
    """
    for text in ("2 units and 3 units", "either 2 units or 3 units"):
        assert extract_facts(text).get("unit_count") is None, text


@pytest.mark.parametrize(
    "text",
    [
        # A bare number followed by "after" is only a dwelling count when the
        # message is about dwellings at all.
        "the deck sits 2 ft after the step",
        "pour the slab 3 days after the inspection",
        # ...and even then, only when the number is the count itself.
        "we're adding 2 bedrooms after the ADU is framed",
        # The hedge guard this pass must not undo. Named in the extractor's
        # own comment: recorded 2 at full confidence through a weak hedge AND
        # a strong one, then decided unit_density off it.
        "It might be maybe two units when we are done, I honestly have no idea",
    ],
)
def test_the_after_patterns_do_not_invent_a_count(text):
    assert extract_facts(text).get("unit_count") is None, text
