"""
"I don't know" is an answer, and for half these questions it is the expected one.

Found by watching somebody answer the Wildland-Urban Interface question as a
homeowner would. They typed "Unsure" and got:

    I couldn't pull anything concrete out of that. I'm matching on specific
    phrasings right now, so plain statements work best — "the lot is 7,405 sq
    ft", "built in 1954", "adding 380 sq ft".

Three things wrong at once. It blamed the user for the wording of a perfectly
good answer; it narrated the extractor to somebody who does not care how it
works; and it had stopped being true, because the model extractor reads plain
English and correctly finds nothing in "unsure" — there is nothing in it.

The detection was never the problem: `admits_ignorance("Unsure")` was already
True, which is why nothing was recorded. What was missing was a REPLY.
"""

from __future__ import annotations

import pytest

from app.builder.conversation import (
    FACT_HELP,
    ChatMessage,
    opening_message,
    respond,
)
from app.builder.hedging import admits_ignorance, is_bare_admission
from app.builder.jurisdictions import builder_permit_types, supported_jurisdictions
from app.builder.project import FACT_PROMPTS, PermitProject


def _asked(jurisdiction: str, permit_type: str, key: str) -> PermitProject:
    """A project sitting on one specific question, as the user would find it."""
    project = PermitProject.create(jurisdiction, permit_type)
    opening_message(project)
    project.messages.append(
        ChatMessage(role="assistant", content=FACT_PROMPTS[key])
    )
    return project


# ── Detection ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "text",
    [
        "Unsure",
        "unsure",
        "I don't know",
        "I dont know",
        "no idea",
        "not sure",
        "dunno",
        "idk",
        "Not a clue",
        "how would I know",
        "beats me",
        "I'd have to check",
        "no way to know",
    ],
)
def test_the_ways_people_actually_say_they_do_not_know(text):
    """
    One word, not a sentence.

    Somebody asked whether their lot abuts a greenbelt does not compose prose.
    Half of these were already handled; the short ones were not, and short is
    what people type.
    """
    assert admits_ignorance(text)


@pytest.mark.parametrize(
    "text",
    [
        "the lot is 7,405 sq ft",
        "built in 1954",
        "yes there is a creek",
        "no trees",
        "I know the year — 1962",
    ],
)
def test_a_plain_statement_is_not_an_admission_of_ignorance(text):
    assert not admits_ignorance(text)
    assert not is_bare_admission(text)


# ── The two questions are not the same question ──────────────────────────────


NYC_RAMBLE = (
    "OK so my cousin who did his basement says I need a permit and the "
    "architect keeps saying DOB NOW filing and I genuinely cannot tell "
    "whether those are the same thing said twice or two separate things I "
    "have to pay for separately, anyway it's a gut kitchen and bath"
)


def test_confusion_about_process_is_not_ignorance_about_a_fact():
    """
    The regression that split these two tests apart.

    "cannot tell" was briefly added to IGNORANCE_MARKERS. This real scenario
    turn — New York's rambling homeowner — then had its kitchen and bathroom
    suppressed, and the Licensed Master Plumber and Electrician gates fell from
    YES to UNKNOWN. In a city where a homeowner may not self-file that work
    under any circumstances, a wrong UNKNOWN strands the job.

    The speaker is confused about permits versus filings, and states their
    scope in the same breath. Nothing about that is "I do not know the answer
    to your question".
    """
    assert not admits_ignorance(NYC_RAMBLE)
    assert not is_bare_admission(NYC_RAMBLE)


@pytest.mark.parametrize("text", ["unclear", "can't tell", "no clue", "?"])
def test_soft_phrases_offer_help_but_never_suppress_extraction(text):
    """
    Permissive for the reply, conservative for the record.

    The costs are not symmetric: a false positive on the reply side is one
    unnecessary paragraph of guidance; on the extraction side it is a stated
    fact silently thrown away.
    """
    assert is_bare_admission(text)
    if text not in ("no clue",):  # "no clue" is a hard marker on both sides
        assert not admits_ignorance(text)


def test_a_soft_phrase_buried_in_a_long_message_is_not_an_admission():
    long_message = (
        "we talked to three contractors and honestly it is all a bit unclear "
        "to me how they price these things but anyway the lot is 7,405 sq ft "
        "and the house is 1,680 sq ft and we are adding 620 sq ft out back"
    )
    assert not is_bare_admission(long_message)


# ── The reply ────────────────────────────────────────────────────────────────


def test_saying_unsure_gets_help_rather_than_a_complaint_about_phrasing():
    project = _asked("austin", "adu", "in_wildland_urban_interface")
    reply = respond(project, "Unsure")

    assert "couldn't pull anything concrete" not in reply
    assert "matching on specific phrasings" not in reply, (
        "the reply narrated the extractor to the user"
    )
    # The actual help: where to go and find out.
    assert "fire-hazard" in reply.lower() or "fire marshal" in reply.lower()


def test_an_admission_of_ignorance_never_becomes_a_value():
    """
    The whole tri-state exists for this.

    "no idea about the floodplain honestly" was once recorded as
    `in_or_near_floodplain = True` under Provenance.USER. Adding a friendly
    reply must not quietly reintroduce a value.
    """
    project = _asked("austin", "addition", "in_or_near_floodplain")
    respond(project, "no idea honestly")

    assert project.facts.get("in_or_near_floodplain") is None
    assert not project.facts.known("in_or_near_floodplain")


def test_the_reply_says_what_staying_unknown_costs():
    project = _asked("austin", "adu", "in_wildland_urban_interface")
    reply = respond(project, "not a clue")

    assert "Fire prevention" in reply, "it should name the review by its real name"
    assert "safe place to leave it" in reply


def test_the_consequence_is_read_off_this_citys_reviews():
    """
    Derived, not written per fact — so it names the right department in every
    city and cannot go stale when a city's triggers change.
    """
    nyc = _asked("nyc", "addition", "in_or_near_floodplain")
    sf = _asked("san_francisco", "addition", "in_historic_district")

    nyc_reply = respond(nyc, "unsure")
    sf_reply = respond(sf, "unsure")

    assert "Appendix G" in nyc_reply
    assert "Article 10" in sf_reply
    # And no city may borrow another's departments.
    assert "Austin" not in nyc_reply and "Austin" not in sf_reply


def test_the_builder_moves_on_rather_than_re_asking_the_same_question():
    """Repeating a question that was just answered reads as not listening."""
    project = _asked("austin", "adu", "in_wildland_urban_interface")
    reply = respond(project, "unsure")

    assert FACT_PROMPTS["in_wildland_urban_interface"] not in reply
    others = [
        p for k, p in FACT_PROMPTS.items()
        if k != "in_wildland_urban_interface" and p in reply
    ]
    assert others, "the turn ended without asking anything else"


def test_a_deferred_unknown_is_not_reasked_two_turns_later():
    """"Safe place to leave it" must not turn into a short question loop."""
    project = _asked("austin", "adu", "in_wildland_urban_interface")
    replies = [respond(project, "unsure")]
    replies.append(respond(project, "No."))
    replies.append(respond(project, "No."))

    assert all(
        FACT_PROMPTS["in_wildland_urban_interface"] not in reply
        for reply in replies
    )
    assert project.facts.get("in_wildland_urban_interface") is None


def test_an_unreadable_message_still_says_so_without_narrating_the_extractor():
    project = _asked("austin", "addition", "year_built")
    reply = respond(project, "asdkjh qwe zzz")

    assert "matching on specific phrasings" not in reply
    assert "didn't catch a fact" in reply
    # And it points out that not knowing is allowed, which is the thing the
    # user could not have guessed.
    assert "saying so is a fine answer" in reply


# ── The help catalogue ───────────────────────────────────────────────────────


def test_every_help_entry_is_for_a_real_fact():
    """A typo here is silently dead text — the key would simply never match."""
    unknown = set(FACT_HELP) - set(FACT_PROMPTS)
    assert not unknown, f"help written for facts that do not exist: {unknown}"


def test_help_never_names_a_city_specific_tool():
    """
    Every entry has to be true in all four cities.

    Naming one city's map viewer is the `R- 434` mistake waiting to happen:
    one verified URL and three invented ones, printed under an
    authoritative-sounding sentence. Where a city's own tool is the answer,
    that city's review reason already says so.
    """
    for key, text in FACT_HELP.items():
        lowered = text.lower()
        for city in ("austin", "san josé", "san jose", "san francisco", "new york", "nyc"):
            assert city not in lowered, f"{key} help names {city}"


@pytest.mark.parametrize(
    "jurisdiction",
    sorted(supported_jurisdictions()),
)
def test_unsure_is_handled_in_every_city(jurisdiction):
    permit_type = builder_permit_types(jurisdiction)[0]
    project = _asked(jurisdiction, permit_type, "in_or_near_floodplain")
    reply = respond(project, "I don't know")

    assert "couldn't pull anything concrete" not in reply
    assert "msc.fema.gov" in reply, "the national flood map works everywhere"
    assert project.facts.get("in_or_near_floodplain") is None


# ── Regression: widening the markers must not swallow real facts ─────────────


def test_a_hedge_in_one_clause_does_not_suppress_a_fact_in_another():
    """
    Clause scoping still holds.

    Widening IGNORANCE_MARKERS makes suppression fire more often, and the
    failure mode is silent: a stated measurement quietly dropped because
    somebody hedged about something else in the same sentence.
    """
    project = _asked("austin", "addition", "lot_area_sqft")
    respond(project, "not sure about the floodplain, but the lot is 7,405 sq ft")

    assert project.facts.get("lot_area_sqft") == 7405.0
    assert project.facts.get("in_or_near_floodplain") is None
