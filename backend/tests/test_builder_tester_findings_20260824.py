"""
Extraction failures found by an outside tester walking the builder, 2026-08-24.

Every case here is the tester's own wording, not a phrasing invented to
exercise a branch. That distinction is the whole reason these were found: the
scenario matrix is written by people who know which sentences the patterns
handle, and none of these sentences occurred to any of them.

All five are the same defect class — **a stated fact recorded as its
opposite**, or a fact invented from a word that was not a claim. Each one
propagated: an arborist onto the packet, an Erosion Hazard Zone review, sealed
structural calculations, a DOT requirement in the handoff.
"""

import pytest

from app.builder.conversation import extract_facts
from app.builder.drafts import Producer, handoff_items
from app.builder.facts import Provenance
from app.builder.project import PermitProject


# ── Negation the list did not contain ────────────────────────────────────────


def test_outside_a_district_is_a_denial():
    """
    Verbatim: "treat the property as outside any historic district".

    Recorded `in_historic_district = True` and added LPC approval to a New York
    packet, where Landmarks must clear BEFORE the DOB filing — so an invented
    historic district does not add a form, it reorders the whole job. The
    tester had to correct it twice before it came off.

    "outside" is how people deny a mapped overlay. They say where they are
    relative to it; they do not say "not".
    """
    assert extract_facts(
        "For this mock project, treat the property as outside any historic district."
    ) == {"in_historic_district": False}


@pytest.mark.parametrize(
    "text",
    [
        "the lot is well clear of any floodplain",
        "we are nowhere near a creek",
        "the property sits beyond the historic district",
    ],
)
def test_spatial_denials_read_as_denials(text):
    got = extract_facts(text)
    assert got, f"nothing extracted from {text!r}"
    assert all(v is False for v in got.values()), got


def test_a_list_denial_denies_every_item():
    """
    Verbatim: "No driveway, sidewalk, curb, or other right-of-way work is
    included."

    Recorded `driveway_or_rowwork = True`. Clause splitting — which is what
    makes hedges and negations scoped at all — put the governing "No" in the
    first clause and the matching phrase in the fourth, with nothing between
    them. The tester then wrote "Correction: there is NO ..." and watched that
    fail too, and the invented requirement reached the handoff PDF.
    """
    assert extract_facts(
        "No driveway, sidewalk, curb, or other right-of-way work is included."
    ) == {"driveway_or_rowwork": False}


def test_a_coordinated_list_head_keeps_the_row_denial():
    text = (
        "There is no new room, no bedroom, no kitchen work, no second story, "
        "and no driveway, sidewalk, curb, or right-of-way work."
    )
    assert extract_facts(text)["driveway_or_rowwork"] is False
    assert extract_facts(
        "Correction: there is no driveway, sidewalk, curb, or right-of-way work."
    )["driveway_or_rowwork"] is False


def test_the_carried_denial_stops_at_a_new_assertion():
    """
    The fix for the case above, over-applied, is the same bug pointing the
    other way. Both of these were caught by existing tests when the carry was
    looser, and both are worse than the bug being fixed: they deny something
    the user asserted.
    """
    # A second denial of its own — carrying makes it a double negative.
    assert extract_facts("no creek, not in the floodplain") == {
        "within_100ft_of_creek": False,
        "in_or_near_floodplain": False,
    }
    # Somebody correcting themselves mid-sentence.
    assert extract_facts("no new bedroom, adding a bedroom upstairs")["adds_bedroom"] is True
    # A new subject ends the list.
    got = extract_facts("No driveway or sidewalk work, we are adding a bedroom.")
    assert got["driveway_or_rowwork"] is False
    assert got["adds_bedroom"] is True


# ── A word that was not a claim ──────────────────────────────────────────────


def test_a_street_name_is_not_a_site_survey():
    """
    Verbatim: "We're at 1700 Test Oak Drive... built around '58."

    Recorded `trees_on_or_adjacent_site = True` — from the street name. That
    put a certified arborist on the professional work list and a tree review on
    the project, off a house number.

    This is `"tree" in "468 Macon Street"` again. That one was found in New
    York and fixed by narrowing a single signal; the general case was left
    standing and waited for a street called Oak.
    """
    got = extract_facts("We're at 1700 Test Oak Drive, built around '58.")
    assert got.get("address") == "1700 Test Oak Drive"
    assert "trees_on_or_adjacent_site" not in got


def test_masking_the_address_does_not_deafen_the_rest_of_the_sentence():
    """The mask must not swallow a real statement made alongside the address."""
    got = extract_facts(
        "We're at 1700 Test Oak Drive and there is a big pecan in the front yard."
    )
    assert got.get("address") == "1700 Test Oak Drive"
    assert got.get("trees_on_or_adjacent_site") is True


def test_a_real_tree_is_still_a_tree():
    assert extract_facts("There is a big oak on the lot.") == {
        "trees_on_or_adjacent_site": True
    }


# ── Distance ─────────────────────────────────────────────────────────────────


def test_a_creek_three_blocks_away_is_not_within_a_hundred_feet():
    """
    Verbatim: "there is a dry creek maybe three blocks away".

    Recorded `within_100ft_of_creek = True` and triggered Erosion Hazard Zone
    review. The signal word names the thing being measured FROM; the sentence's
    entire content was that it is nowhere near.
    """
    assert extract_facts("there is a dry creek maybe three blocks away") == {
        "within_100ft_of_creek": False
    }


@pytest.mark.parametrize(
    "text,key",
    [
        ("the creek is about half a mile away", "within_100ft_of_creek"),
        ("there is a pipeline easement two blocks over", "near_hazardous_pipeline"),
        ("the creek is on the other side of town", "within_100ft_of_creek"),
    ],
)
def test_distance_denies_proximity_facts(text, key):
    assert extract_facts(text).get(key) is False


def test_storm_inlet_has_no_text_signals_and_that_is_deliberate():
    """
    Guards an assumption I got wrong while writing these.

    `storm_inlet_within_10ft` is in `_PROXIMITY_FACTS` but has no entry in
    `_BOOLEAN_SIGNALS`, so no sentence sets it — it is answerable only by
    yes/no to the question the builder asks. Listing it as a proximity fact is
    correct and currently inert; if signals are ever added, the distance rule
    is already in place for them.

    Recorded because "nothing extracted" looked like a bug for several minutes
    and is not one.
    """
    from app.builder.conversation import _BOOLEAN_SIGNALS, _PROXIMITY_FACTS

    keyed = {k for k, _, _ in _BOOLEAN_SIGNALS}
    assert "storm_inlet_within_10ft" in _PROXIMITY_FACTS
    assert "storm_inlet_within_10ft" not in keyed


def test_a_creek_that_is_actually_close_still_registers():
    assert extract_facts("there is a creek right along the back fence") == {
        "within_100ft_of_creek": True
    }


# ── NYC second-pass scope ────────────────────────────────────────────────────


def test_nyc_bathroom_scope_extracts_the_filing_gates_a_homeowner_described():
    got = extract_facts(
        "This is a fee-simple detached one-family house, not a co-op or "
        "condominium. We will stay in the house during construction. Move the "
        "lavatory, add GFCI protection and a new exhaust fan. No FDNY scope."
    )
    assert got["is_coop_or_condo"] is False
    assert got["occupied_during_construction"] is True
    assert got["adds_plumbing"] is True
    assert got["adds_electrical_work"] is True
    assert got["has_fdny_scope"] is False


def test_added_floor_area_wording_does_not_report_a_stated_zero_as_dropped():
    got = extract_facts(
        "The existing house is 1,920 square feet and the added floor area is 0 square feet."
    )
    assert got["existing_gfa_sqft"] == 1920.0
    assert got["added_gfa_sqft"] == 0.0


def test_nyc_stated_scope_settles_tpp_lme_and_fdny_reviews():
    project = PermitProject.create("nyc", "bathroom_remodel")
    facts = {
        "year_built": 1947,
        "added_gfa_sqft": 0,
        "occupied_during_construction": True,
        "adds_electrical_work": True,
        "has_fdny_scope": False,
        "is_coop_or_condo": False,
        "adds_plumbing": True,
        "in_historic_district": False,
        "in_or_near_floodplain": False,
    }
    for key, value in facts.items():
        project.facts.set(key, value, Provenance.USER)
    project.refresh()

    triggers = {trigger.key: trigger for trigger in project.triggers()}
    assert triggers["tpp"].status == "triggered"
    assert triggers["lme"].status == "triggered"
    assert triggers["fdny"].status == "not_triggered"

    slots = {slot.id: slot for slot in project.slots}
    assert slots["building_alteration_agreement"].applicability.value == "not_required"
    assert slots["tenant_protection_plan"].applicability.value == "required"
    assert slots["electrical_lme_filing"].applicability.value == "required"


def test_austin_garage_trade_and_life_safety_work_is_routed_not_unknown():
    project = PermitProject.create("austin", "garage_conversion")
    for key, value in {
        "adds_plumbing": True,
        "adds_bathroom": True,
        "keeps_part_of_garage": True,
    }.items():
        project.facts.set(key, value, Provenance.USER)
    project.refresh()

    by_id = {item.slot_id: item for item in handoff_items(project)}
    assert by_id["electrical_plan"].producer is Producer.TRADE
    assert by_id["plumbing_plan"].producer is Producer.TRADE
    assert by_id["smoke_co_alarms"].producer is Producer.DESIGNER
    assert by_id["fire_separation_detail"].producer is Producer.DESIGNER
    assert extract_facts("the creek is within 100 ft of the rear line") == {
        "within_100ft_of_creek": True
    }


# ── Deferred answers ─────────────────────────────────────────────────────────


def test_a_deferred_answer_is_not_an_answer():
    """
    Verbatim: "One partition may be opened, and its load-bearing status is
    unknown pending engineer verification."

    Recorded `removes_load_bearing_wall = True`. That is the difference between
    a permit needing sealed structural calculations and one that does not — and
    the user's sentence said, in as many words, that nobody knows yet.
    """
    assert extract_facts(
        "One partition may be opened, and its load-bearing status is "
        "unknown pending engineer verification."
    ) == {}


@pytest.mark.parametrize(
    "text",
    [
        "whether it is load-bearing is TBD",
        "the floodplain status is to be determined",
        "historic district status pending the surveyor",
        "creek proximity needs verification",
    ],
)
def test_deferred_phrasings_record_nothing(text):
    assert extract_facts(text) == {}


def test_a_stated_structural_removal_still_registers():
    assert extract_facts("We are removing a load-bearing wall.") == {
        "removes_load_bearing_wall": True
    }


# ── Questions are not statements ─────────────────────────────────────────────
#
# Found while measuring the "frozen chatbot" complaint. It was not that the
# builder ignored questions — it MINED them, so asking about a requirement made
# it more required. The worst single inversion in the package.


@pytest.mark.parametrize(
    "text",
    [
        "Why do I need a tree survey?",
        "Can you take the floodplain documentation off the list?",
        "What does gross floor area mean?",
        "Do I need a historic review?",
        "please remove the DOT requirement",
        "should I be worried about the creek?",
    ],
)
def test_a_question_never_records_a_fact(text):
    """
    Verbatim behaviour before the fix:

        "Can you take the floodplain documentation off the list?"
        -> Got it — in or within 100 ft of the 100-year floodplain.

    The user asked to REMOVE a requirement and the builder recorded the fact
    that causes it. A question is a request for information about a property,
    not evidence about one.
    """
    assert extract_facts(text) == {}


def test_a_question_answered_in_the_same_breath_still_records_the_answer():
    """
    Sentence-scoped, not message-scoped. Asking and then answering is ordinary
    and dropping the whole turn would trade one inversion for a silent loss.
    """
    assert extract_facts(
        "Do I need a tree survey? There is a big pecan out front."
    ) == {"trees_on_or_adjacent_site": True}


def test_a_request_keeps_the_correction_that_follows_it():
    """
    Requests are dropped at CLAUSE level, not sentence level.

    "remove the tree thing, there are no big trees" is an instruction followed
    by the reason for it. The first version of this dropped the sentence and
    lost the correction — exactly the message somebody types when the builder
    has got something wrong.
    """
    assert extract_facts("remove the tree thing, there are no big trees") == {
        "trees_on_or_adjacent_site": False
    }
    assert extract_facts(
        "please remove the DOT requirement, there is no right-of-way work"
    ) == {"driveway_or_rowwork": False}


def test_a_question_mark_is_not_a_shrug():
    """
    "?" was briefly a soft-admission marker, which made every short question a
    shrug — "What does gross floor area mean?" was answered "that one is
    genuinely hard to know". A question mark is what a question ends with.
    """
    from app.builder.hedging import contains_question, is_bare_admission

    assert contains_question("What does gross floor area mean?")
    assert not is_bare_admission("What does gross floor area mean?")
    # A bare "?" on its own is still a shrug.
    assert is_bare_admission("?")
