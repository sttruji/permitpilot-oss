"""
The QA handoff of 2026-08-25, as regression fixtures.

`docs/research/permit_builder_austin_nyc_qa_handoff_2026-08-25.md` asks for the
exact statements from that pass to be preserved as tests. These are those
statements, verbatim, with the assertions the report specifies.

Its diagnosis of the shared cause is right: **keyword presence outranked
semantic scope.** A topic word inside an explicit negative — pipeline, creek,
kitchen — set the fact the sentence was denying. Two of the four P0s were that;
one was an embedded question read as an assertion; one was a measurement the
extractor could not read at all.
"""

import pytest

from app.builder.conversation import extract_facts
from app.builder.hedging import admits_ignorance


# ── ATX-1: a sibling denial is not a double negative ────────────────────────


def test_no_transmission_easement_never_creates_a_pipeline():
    """
    > "No. We only have normal residential gas service. There is no transmission
    >  easement and no pipeline marker post on or behind the lot."
    > Observed: "Got it — a hazardous pipeline nearby."

    The negation of the positive worked. What did not: "no pipeline" is one of
    this fact's own NEGATIVE phrases, and scanning back from it found the "no"
    belonging to "no transmission easement" — so a coordinated pair of denials
    read as a double negative and asserted the thing being denied. The existing
    guard only ignored markers from the same fact's negative list, and
    "transmission easement" is not one of them.
    """
    facts = extract_facts(
        "No. We only have normal residential gas service. There is no "
        "transmission easement and no pipeline marker post on or behind the lot."
    )
    assert facts.get("near_hazardous_pipeline") is False


def test_a_genuine_double_negative_still_asserts():
    """The guard must not swallow the case it was written for."""
    assert extract_facts(
        "we're on septic out here, not on city sewer"
    ).get("on_septic_system") is True


# ── ATX-2 / ATX-4: the measurement decides, not the keyword ─────────────────


def test_a_creek_1100_feet_away_is_not_within_100_feet():
    """
    > "The lot is outside the 100-year floodplain, and the nearest mapped creek
    >  is about 1,100 feet away."
    > Observed: "Got it — not in or near the floodplain, a creek within 100 ft."

    The far-distance rule read blocks, miles and "nowhere near" — so the single
    most precise answer a homeowner can give, an actual measurement in feet, was
    the one form it could not read. The boolean is now a function of the stated
    quantity, which is what the report asks for.
    """
    facts = extract_facts(
        "I checked the city flood map yesterday. The lot is outside the "
        "100-year floodplain, and the nearest mapped creek is about 1,100 feet away."
    )
    assert facts.get("in_or_near_floodplain") is False
    assert facts.get("within_100ft_of_creek") is False


def test_a_correction_can_clear_a_previously_set_flag():
    """
    > "Corrections: there is no hazardous pipeline. The nearest creek is 1,100
    >  feet away, not within 100 feet. ..."
    > Observed: the creek error remained after repeated direct corrections.

    Two numbers appear — 1,100 and the 100 being denied — so the nearest one to
    the topic word wins. The threshold being argued about is not the measurement.
    """
    facts = extract_facts(
        "Corrections: there is no hazardous pipeline. The nearest creek is "
        "1,100 feet away, not within 100 feet. Beam and span requirements are "
        "unknown pending the engineer; do not record them as outside "
        "prescriptive tables. The live-oak diameter is also unknown because no "
        "one has measured it. The appraisal sketch also says the existing house "
        "is 1,296 sq ft, not 1,310."
    )
    assert facts.get("near_hazardous_pipeline") is False
    assert facts.get("within_100ft_of_creek") is False
    assert facts.get("existing_gfa_sqft") == 1296.0


@pytest.mark.parametrize("text,expected", [
    ("there's a creek about 50 feet from the back fence", True),
    ("the creek is within 100 feet", True),
    ("nearest creek is 1,100 feet away", False),
    ("the creek is a quarter of a mile away", False),
    ("creek is 0.5 miles off", False),
])
def test_the_threshold_is_read_from_the_number(text, expected):
    assert extract_facts(text).get("within_100ft_of_creek") is expected


# ── ATX-3: an assigned question is not an answer ────────────────────────────


def test_an_engineer_deciding_later_is_not_a_decision_now():
    """
    > "I do not know yet. ... the engineer should determine final spans, beam
    >  sizes, and whether anything falls outside the prescriptive tables."
    > Observed: "Got it — adding 640 sq ft, spans outside the prescriptive IRC
    >  tables."

    An embedded question mined as an assertion — the interrogative bug one
    grammatical level down. The speaker is naming who will decide, not deciding.
    """
    facts = extract_facts(
        "I do not know yet. The concept is a simple 20 by 32 foot rectangle, "
        "but the engineer should determine final spans, beam sizes, and whether "
        "anything falls outside the prescriptive tables."
    )
    assert facts.get("exceeds_prescriptive_spans") is None


def test_bare_whether_is_not_deferral():
    """
    Narrow on purpose, and there is a test elsewhere that proves why: "I
    genuinely cannot tell WHETHER those are the same thing said twice" is
    confusion about the process, stated in the same breath as the scope. Reading
    it as ignorance drops the kitchen and bath, and drops the Licensed Master
    Plumber and Electrician gates from YES to UNKNOWN — in a city where a
    homeowner may not self-file that work at all.
    """
    assert not admits_ignorance(
        "i cannot tell whether those are the same thing, anyway it's a gut kitchen"
    )


def test_framing_that_really_does_exceed_the_tables_still_says_so():
    assert extract_facts(
        "the engineer confirmed we need an engineered beam for the long span"
    ).get("exceeds_prescriptive_spans") is True


# ── NYC-1 / NYC-2: a careful answer beats a terse one ───────────────────────


def test_one_sentence_can_answer_two_questions():
    """
    > "Yes. The owners will keep living in the only dwelling unit during
    >  construction."
    > Observed: occupancy not captured, and the question asked again later.
    """
    facts = extract_facts(
        "Yes. The owners will keep living in the only dwelling unit during "
        "construction."
    )
    assert facts.get("occupied_during_construction") is True
    assert facts.get("unit_count") == 1


def test_naming_the_piping_counts_as_answering_about_plumbing():
    """
    > "No. The kitchen sink stays in its existing location. We are not adding
    >  or relocating water, drain, waste, vent, or gas piping."
    > Observed: "I didn't catch a fact in that one." The terse retry "No new
    >  plumbing" was accepted.

    The precise statement is better permit evidence than the retry that worked.
    """
    assert extract_facts(
        "No. The kitchen sink stays in its existing location. We are not adding "
        "or relocating water, drain, waste, vent, or gas piping."
    ).get("adds_plumbing") is False


def test_adding_plumbing_still_reads_as_yes():
    assert extract_facts(
        "we are running new waste and vent piping for the bathroom"
    ).get("adds_plumbing") is True


# ── NYC-5: a topic word in a negative sentence ──────────────────────────────


@pytest.mark.parametrize("text,key,expected", [
    ("Outside mapped flood zone per owner.", "in_or_near_floodplain", False),
    ("No historic district or individual landmark per owner.",
     "in_historic_district", False),
    ("No. It enlarges the existing kitchen, but it does not add a second "
     "kitchen or move the existing one.", "adds_kitchen", False),
])
def test_a_requirement_does_not_activate_from_its_own_denial(text, key, expected):
    assert extract_facts(text).get(key) is expected


# ── ATX-5 / addresses that exist ───────────────────────────────────────────


@pytest.mark.parametrize("text,expected", [
    ("Hi, this is our home at 2604 Example Hollow in Austin, 78745.",
     "2604 Example Hollow"),
    ("Hi. We own 72-18 Example Terrace in Queens, 11375.",
     "72-18 Example Terrace"),
])
def test_the_address_is_read_at_all(text, expected):
    """
    > "The application draft ... showed the project address as `—`, despite the
    >  intake having captured `2604 Example Hollow`."

    Not lost downstream — never captured. "Hollow" was not in either reader's
    street-suffix list, so there was no address to propagate.
    """
    assert extract_facts(text).get("address") == expected


# ── ATX-3b: recorded right, described wrong ────────────────────────────────


def test_an_unmeasured_tree_is_recorded_yes_and_described_honestly():
    """
    The report calls this "unknown became definite". The FACT is correct and
    deliberate — the prompt says "if anything looks close to that, say yes; an
    arborist settles it", and a needless tree survey is far cheaper than felling
    a protected tree.

    What was wrong was the sentence read back. A homeowner who wrote "someone
    guessed 22 inches across, but I have not measured it" was told back 'trees
    19" or larger on or next to the lot' — asserting the measurement they had
    just declined to make. The fact stays; the wording no longer claims a number.
    """
    from app.builder.project import PermitProject
    from app.builder.conversation import respond

    facts = extract_facts(
        "There is a big live oak near the proposed cottage; someone guessed 22 "
        "inches across, but I have not measured it."
    )
    assert facts.get("trees_on_or_adjacent_site") is True

    project = PermitProject.create("austin", "adu")
    reply = respond(
        project,
        "There is a big live oak near the proposed cottage; someone guessed 22 "
        "inches across, but I have not measured it.",
    )
    # Only the confirmation line — the rider below it explains Austin's 19"
    # rule on purpose, which is useful and is not a claim about this tree.
    echo = reply.splitlines()[0]
    assert '19"' not in echo, "the echo asserts a diameter nobody measured"
    assert "arborist" in echo.lower()


# ── NYC-5 / NYC-7: one project, one set of requirements ────────────────────


def _nyc_project_that_ruled_things_out():
    from app.builder.project import PermitProject
    from app.builder.conversation import respond

    project = PermitProject.create("nyc", "addition")
    for message in (
        "72-18 Example Terrace in Queens. No historic district or individual "
        "landmark per owner.",
        "Outside mapped flood zone per owner.",
        "No cellar work.",
    ):
        respond(project, message)
    return project


def test_the_intake_answers_resolve_into_checklist_conditions():
    """
    > "The scan nevertheless activated landmark/historic, flood, and
    >  cellar-related requirements."

    The builder crossed those off; the scan put them back, so one project had
    two different checklists depending which screen you were on. The scanner
    never received the intake at all — it re-derived every condition from packet
    keywords, and the plan sheet said "NO HISTORIC DISTRICT OR INDIVIDUAL
    LANDMARK PER OWNER", which contains the words.
    """
    from app.builder.project import CONDITION_RESOLVERS

    project = _nyc_project_that_ruled_things_out()
    resolved = {
        key: value
        for key, resolver in CONDITION_RESOLVERS.items()
        for value in [resolver(project.facts)]
        if value is not None
    }
    assert resolved.get("nyc_landmark_or_historic") is False
    assert resolved.get("nyc_flood_zone") is False
    assert resolved.get("nyc_cellar_conflict") is False


@pytest.mark.parametrize("key", [
    "nyc_landmark_or_historic", "nyc_flood_zone", "nyc_cellar_conflict",
])
def test_a_stated_fact_outranks_a_keyword_on_a_drawing(key):
    """
    The review agents write these same keys from the corpus and run BEFORE
    missing_document, so seeding the flat state would have been silently
    overwritten by the keyword guess. Precedence is explicit instead.
    """
    from app.agents.missing_document import _condition

    state = {"builder_conditions": {key: False}, key: True}
    assert _condition(state, key) is False


def test_a_question_the_applicant_never_answered_falls_through():
    """
    Absent is not False. A key missing from the intake leaves the scanner to
    read the packet, which is the right answer for an uploaded-only review and
    for anything the builder did not ask about.
    """
    from app.agents.missing_document import _condition

    assert _condition(
        {"builder_conditions": {}, "atx_protected_tree_present": True},
        "atx_protected_tree_present",
    ) is True
    assert _condition({"atx_ess_present": True}, "atx_ess_present") is True


def test_the_cellar_question_can_be_answered_at_all():
    """
    `nyc_cellar_conflict`'s corpus fallback is the bare word ["cellar"], so
    "NO CELLAR WORK" printed on a drawing switched the determination on. There
    was no fact for the applicant to set against it.
    """
    assert extract_facts("No cellar work.").get("does_cellar_work") is False
    assert extract_facts(
        "we are converting the cellar into a rec room"
    ).get("does_cellar_work") is True


# ── ATX-6: existing is not satisfying ──────────────────────────────────────


def _austin_adu_with_an_accepted_schematic():
    from app.builder.project import PermitProject
    from app.builder.conversation import respond
    from app.builder.drafts import accept_draft, draft_slot

    project = PermitProject.create("austin", "adu")
    respond(
        project,
        "2604 Example Hollow in Austin. Lot is about 7,800 sq ft, house 1,310 "
        "sq ft, built 1972. Detached backyard cottage roughly 20 by 32 feet.",
    )
    draft = draft_slot(project, "site_plot_plan")
    accept_draft(project, draft, "Jordan Ellis")
    return project


def test_accepting_a_schematic_does_not_satisfy_the_requirement():
    """
    > "An internally generated site-plan draft was visibly labeled `SCHEMATIC
    >  ONLY`. It was not to scale and did not provide a usable project address,
    >  proposed footprint location, or setbacks. The product nevertheless
    >  allowed it to be accepted and treated the site-plan checklist item as
    >  complete."

    The capability's own rationale already said so — "a base to redline, not a
    survey ... boundary positions come from a survey or plat, never from us" —
    and then acceptance set the slot to CONFIRMED anyway. The rationale and the
    behaviour disagreed, and the behaviour is what the applicant saw.
    """
    from app.builder.slots import SlotState

    project = _austin_adu_with_an_accepted_schematic()
    slot = next(s for s in project.slots if s.id == "site_plot_plan")
    assert slot.state is SlotState.DRAFTED
    assert not slot.state.counts_toward_completeness


def test_an_unsatisfying_draft_stays_somebody_elses_problem():
    """
    The handoff skipped anything the builder drafts, on the reasoning that we
    will produce it. That reasoning does not hold when our draft is not the
    sheet that gets filed.
    """
    from app.builder.drafts import handoff_items

    project = _austin_adu_with_an_accepted_schematic()
    assert "site_plot_plan" in {i.slot_id for i in handoff_items(project)}


def test_a_draft_that_IS_the_deliverable_still_completes_its_slot():
    """The split must not make every acceptance meaningless."""
    from app.builder.project import PermitProject
    from app.builder.conversation import respond
    from app.builder.drafts import accept_draft, draft_slot
    from app.builder.slots import SlotState

    project = PermitProject.create("austin", "adu")
    respond(project, "2604 Example Hollow in Austin. Lot 7,800 sq ft, house 1,310 sq ft.")
    draft = draft_slot(project, "permit_application")
    accept_draft(project, draft, "Jordan Ellis")
    slot = next(s for s in project.slots if s.id == "permit_application")
    assert slot.state is SlotState.CONFIRMED
    assert slot.state.counts_toward_completeness


# ── NYC-4: the filing decision was droppable ───────────────────────────────


def test_the_co_correction_is_recorded_alongside_the_area_correction():
    """
    > "Correction: the appraisal says the existing house is 1,642 sq ft, not
    >  1,650. There is no change to occupancy, use, egress classification,
    >  dwelling-unit count, or number of stories. This should be Alteration-No
    >  CO and end with a Letter of Completion."
    > Observed: "Got it — existing house 1,642 sq ft." Only the area.

    `nyc_co_change` decides whether Certificate of Occupancy documentation is
    required and came only from corpus keywords, so there was nowhere to put
    any of the rest. Another registry key with no writer.
    """
    facts = extract_facts(
        "Correction: the appraisal says the existing house is 1,642 sq ft, not "
        "1,650. There is no change to occupancy, use, egress classification, "
        "dwelling-unit count, or number of stories. This should be "
        "Alteration-No CO and end with a Letter of Completion."
    )
    assert facts.get("existing_gfa_sqft") == 1642.0
    assert facts.get("changes_certificate_of_occupancy") is False


def test_a_real_change_of_use_still_requires_the_co():
    assert extract_facts(
        "we are converting the garage into a new dwelling unit, which is a "
        "change of use"
    ).get("changes_certificate_of_occupancy") is True


# ── a relative clause is not a question ────────────────────────────────────


def test_a_which_clause_keeps_its_facts():
    """
    Found while fixing NYC-4, and wider than it. `statement_sentences` applied
    the interrogative pattern to every COMMA-SEPARATED CLAUSE, and that pattern
    includes the wh-words — so "..., which is a change of use" was read as a
    wh-question and discarded. Any sentence with a which/who/where clause lost
    its facts.

    The docstring already drew the right distinction: a question takes its
    whole sentence, a request takes only its clause. Both were using one
    pattern at clause scope.
    """
    assert extract_facts(
        "the house is on city sewer, which is what the survey shows"
    ).get("on_septic_system") is False


@pytest.mark.parametrize("text,key,expected", [
    ("Can you take the floodplain documentation off the list?",
     "in_or_near_floodplain", None),
    ("do i need a tree survey", "trees_on_or_adjacent_site", None),
    ("Do I need a tree survey? There is a big pecan out front.",
     "trees_on_or_adjacent_site", True),
    ("remove the tree thing, there are no big trees",
     "trees_on_or_adjacent_site", False),
])
def test_questions_and_requests_keep_their_own_scopes(text, key, expected):
    """
    Every one of these is a case the two scopes were built for, and the split
    has to preserve all of them: a question mined for facts inverts them, and a
    request that takes its whole sentence throws away the correction the user
    came to make.
    """
    assert extract_facts(text).get(key) is expected


# ── P2: internal syntax must not reach the user ────────────────────────────


def test_every_boolean_fact_has_words_to_say_it_in():
    """
    > "The conversational response exposed wording resembling internal
    >  field/update syntax."

    A boolean fact with no `FACT_READBACK` entry echoes its raw key: adding
    `does_cellar_work` for NYC-5 immediately produced "Got it — does cellar work
    False" in a live run. Every new fact reintroduces the leak unless a label
    lands with it, so the pairing is checked rather than remembered.
    """
    from app.builder.conversation import _BOOLEAN_SIGNALS
    from app.builder.project import FACT_READBACK

    missing = sorted(
        key for key, _, _ in _BOOLEAN_SIGNALS if key not in FACT_READBACK
    )
    assert not missing, (
        f"these facts would echo their raw key to the user: {missing}. "
        f"Add a yes/no phrasing to FACT_READBACK."
    )


@pytest.mark.parametrize("text,expected", [
    # Wording changed 2026-09-18 from "cellar work" to "below-grade work", and
    # deliberately. The builder now DRAFTS the basement-vs-cellar
    # determination, so reading an applicant's answer back as "cellar work in
    # scope" handed them that determination's conclusion before it ran — and
    # the conclusion that makes a below-grade apartment illegal. Most people
    # say "basement"; whether they are right is the question being asked.
    #
    # This test's property — facts read as English, never as raw keys — is
    # unchanged. Only the noun moved.
    ("No cellar work.", "no below-grade work"),
    ("We are converting the cellar into a rec room.", "below-grade work in scope"),
])
def test_the_new_facts_read_like_english(text, expected):
    from app.builder.project import PermitProject
    from app.builder.conversation import respond

    project = PermitProject.create("nyc", "addition")
    reply = respond(project, text).splitlines()[0]
    assert expected in reply
    assert "does_cellar_work" not in reply and "does cellar work" not in reply


# ── NYC-8: the file exists and can now be fetched ──────────────────────────


def test_the_handoff_download_route_is_owner_only():
    """
    > "The NYC Handoff button was clicked, but no corresponding new handoff
    >  file was created."

    It was created — the route renders one every time and a live run against
    both cities returns 200 with a PDF. What the UI then showed was the
    server-side PATH, on a comment's reasoning that "these routes are
    unauthenticated and dev-only". They stopped being either when every builder
    route took `get_current_user`, and in the meantime the one file this screen
    exists to produce could not be obtained. From Safari that is
    indistinguishable from the button doing nothing.

    Pinned here because the route serves a file: it must be reachable only by
    somebody the ownership check lets in.
    """
    import inspect

    from app.api.v1 import builder

    source = inspect.getsource(builder.handoff_file)
    assert "get_current_user" in inspect.getsource(builder)
    assert "_loaded(" in source, "must go through the ownership check"
    assert "result.project" in source, (
        "the path has to come from the loaded project, never from the URL string"
    )
