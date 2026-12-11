"""
San Francisco's conditions, and the facts that settle them.

The city's checklists fork on things that are not properties of the building:
which ADU program you filed under, whether you or an agent is filing, whether
you took the two-stage site permit path. Getting one wrong does not produce a
drawing correction — it produces the wrong document list.
"""

import pytest

from app.builder import project as P
from app.builder.conversation import extract_facts
from app.builder.facts import Provenance
from app.builder.jurisdictions import builder_permit_types
from app.builder.project import PermitProject


def _conditions() -> set[str]:
    out = set()
    for permit_type in builder_permit_types("san_francisco"):
        for slot in PermitProject.create("san_francisco", permit_type).slots:
            if slot.condition:
                out.add(slot.condition)
    return out


def test_there_are_conditions_to_sweep():
    """A guard on the guards below, which pass vacuously on an empty set."""
    assert len(_conditions()) >= 7


def test_every_san_francisco_condition_has_a_resolver():
    known = (
        set(P.CONDITION_RESOLVERS)
        | set(P.SCOPE_CONDITION_RESOLVERS)
        | set(P.TRIGGER_CONDITION_RESOLVERS)
    )
    missing = sorted(_conditions() - known)
    assert not missing, (
        f"no resolver for {missing}. An unresolved condition is a slot the "
        f"builder can neither require nor rule out, and it stays that way "
        f"however many questions the applicant answers."
    )


def test_every_condition_names_the_facts_that_settle_it():
    """
    A resolver with no entry in `_condition_fact_keys` resolves correctly and
    is never asked about — the builder has no question to put to the user, so
    the condition sits unknown forever.
    """
    for condition in sorted(_conditions()):
        assert P._condition_fact_keys(condition), (
            f"{condition} has a resolver but names no facts, so nothing in "
            f"the conversation can ever settle it"
        )


# ── the facts must be hearable, not just askable ─────────────────────────────


SF_FACTS = (
    "sf_adu_program_is_local",
    "filed_by_agent",
    "increases_exterior_dimensions",
    "sf_uses_site_permit",
    "sf_removes_or_merges_unit",
)


@pytest.mark.parametrize("fact", SF_FACTS)
def test_every_new_fact_has_a_prompt_and_a_readback(fact):
    assert fact in P.FACT_PROMPTS, f"{fact} cannot be asked"
    assert fact in P.FACT_READBACK, f"{fact} cannot be echoed back"


@pytest.mark.parametrize(
    "text,fact,expected",
    [
        # Each phrasing is the way somebody actually answers the prompt as
        # written, not a keyword lifted back out of the signal list.
        ("We're filing under the State program, not the local one.",
         "sf_adu_program_is_local", False),
        ("It'll be the SF Local program with the Costa-Hawkins agreement.",
         "sf_adu_program_is_local", True),
        ("My architect is filing on my behalf.", "filed_by_agent", True),
        ("I'm filing it myself as the owner.", "filed_by_agent", False),
        ("We're pushing out the back wall by 8 feet.",
         "increases_exterior_dimensions", True),
        ("Everything stays inside the existing walls.",
         "increases_exterior_dimensions", False),
        ("We're taking the site permit path with addenda.",
         "sf_uses_site_permit", True),
        ("Just a full building permit in one go.", "sf_uses_site_permit", False),
        # "merging the TWO units" — a count sits between the verb and the
        # noun, which is how people say it, and the article relaxation in
        # `_find` does not reach across a word that is not an article.
        ("We're merging the two units into one.",
         "sf_removes_or_merges_unit", True),
        ("No units removed, the unit count is unchanged.",
         "sf_removes_or_merges_unit", False),
    ],
)
def test_the_san_francisco_facts_can_be_extracted(text, fact, expected):
    """
    The San José facts added last week shipped with prompts and readbacks and
    NO extraction signals, so the builder could ask each question and could
    not hear the answer. Four were stated in one message and none landed. A
    prompt without a signal is a question the product cannot receive.
    """
    assert extract_facts(text).get(fact) is expected, text


# ── §311 is an AND with an exemption carved out of it ───────────────────────


@pytest.mark.parametrize(
    "permit_type,exterior,local,expected",
    [
        # A State-program ADU is exempt OUTRIGHT — including when nobody has
        # said what the exterior does, because the exemption does not depend
        # on it.
        ("adu", True, False, False),
        ("adu", None, False, False),
        # A Local-program ADU that grows is exposed.
        ("adu", True, True, True),
        # No exterior change settles it for every type and every program.
        ("adu", False, True, False),
        ("addition", False, None, False),
        # An addition has no program to depend on, so the program answer is
        # irrelevant rather than missing.
        ("addition", True, None, True),
        ("addition", True, False, True),
        # Unknowns stay unknown. A wrong False here silently removes a 30-day
        # public review period from somebody's schedule.
        ("adu", True, None, None),
        ("adu", None, None, None),
        ("addition", None, None, None),
    ],
)
def test_section_311_exposure(permit_type, exterior, local, expected):
    resolver = P.SCOPE_CONDITION_RESOLVERS["sf_section_311_exposure"]
    facts = {
        "increases_exterior_dimensions": exterior,
        "sf_adu_program_is_local": local,
    }
    assert resolver(facts, permit_type) is expected


# ── the whole city, answered ────────────────────────────────────────────────


ANSWERED = {
    "increases_exterior_dimensions": True,
    "sf_adu_program_is_local": True,
    "filed_by_agent": True,
    "sf_uses_site_permit": False,
    "sf_removes_or_merges_unit": False,
    "in_historic_district": False,
    "keeps_part_of_garage": False,
    "adds_bedroom": True,
    "adds_plumbing": True,
    "adds_bathroom": True,
    "adds_kitchen": True,
    "removes_load_bearing_wall": False,
    "raises_floor": True,
    "adds_second_story": False,
    "exceeds_prescriptive_spans": False,
    "closes_garage_door_opening": True,
    # Decks. The height is the one that settles `deck_elevated`, and it is a
    # MEASUREMENT rather than a yes/no on purpose: CRC R312.1 wants a guard
    # once the walking surface is more than 30 inches above what is below it,
    # and a homeowner asked "is the deck elevated?" answers about how it looks
    # rather than about the number.
    "deck_height_above_grade_in": 36.0,
    "deck_has_stairs": True,
    "deck_is_attached": True,
    "pool_in_scope": False,
    "in_wildland_urban_interface": False,
    # Title 24 Part 6 describes conditioned space. A deck only reaches it as a
    # roof deck over conditioned space, or through permanently installed
    # outdoor lighting under CEC §150.0(k).
    "deck_over_conditioned_space": False,
    "deck_has_permanent_lighting": False,
}


@pytest.mark.parametrize("permit_type", builder_permit_types("san_francisco"))
def test_an_answered_project_has_nothing_left_unresolved(permit_type):
    project = PermitProject.create("san_francisco", permit_type)
    for key, value in ANSWERED.items():
        project.facts.set(key, value, Provenance.USER)
    project.refresh()

    unresolved = [
        (s.id, s.condition) for s in project.slots
        if s.applicability.value not in ("required", "not_required")
    ]
    assert not unresolved, (
        f"{permit_type} still cannot place {unresolved} after every question "
        f"has been answered"
    )


def test_the_answers_actually_move_something():
    """
    A guard on the guard above: if every slot were unconditionally required,
    it would pass while proving nothing about the resolvers.
    """
    project = PermitProject.create("san_francisco", "garage_conversion")
    for key, value in ANSWERED.items():
        project.facts.set(key, value, Provenance.USER)
    project.refresh()
    ruled_out = [
        s.id for s in project.slots if s.applicability.value == "not_required"
    ]
    assert ruled_out, "no answer ruled anything out — the conditions are inert"


# ── a fact wired to the checklist must also reach the review ────────────────


def _trigger(project, key):
    return next(t for t in project.triggers() if t.key == key)


def test_a_stated_merger_reaches_the_317_review():
    """
    `sf_removes_or_merges_unit` was added for the checklist condition and the
    §317 REVIEW was never wired to it. An applicant who wrote "we're merging
    the two units into one" got the checklist item correctly marked required,
    and a review panel beside it saying "the extent of structural removal and
    any kitchen work are still open" — proxies that exist to GUESS at a
    merger, still guessing after somebody said there was one.

    This is the second time the same shape appeared in San Francisco; §311 had
    it with the ADU program fact. A fact that resolves a checklist condition
    has to reach the prose that explains the same question.
    """
    from app.builder.conversation import respond

    project = PermitProject.create("san_francisco", "addition")
    respond(project, "We're merging the two units into one — 2 units before, 1 after.")

    assert project.facts.get("sf_removes_or_merges_unit") is True
    # The AFTER count, not the before — see test_builder_conversation.py.
    assert project.facts.get("unit_count") == 1

    slot = next(s for s in project.slots if s.id == "section_317_analysis")
    assert slot.applicability.value == "required"
    assert _trigger(project, "section_317").status == "triggered"


def test_a_state_program_adu_drops_the_311_review():
    """The §311 half of the same lesson, asserted on the review rather than
    the checklist condition."""
    project = PermitProject.create("san_francisco", "adu")
    for key, value in [("added_gfa_sqft", 480.0), ("sf_adu_program_is_local", False)]:
        project.facts.set(key, value, Provenance.USER)
    project.refresh()
    assert _trigger(project, "section_311").status == "not_triggered"


def test_a_local_program_adu_keeps_the_311_review():
    project = PermitProject.create("san_francisco", "adu")
    for key, value in [("added_gfa_sqft", 480.0), ("sf_adu_program_is_local", True)]:
        project.facts.set(key, value, Provenance.USER)
    project.refresh()
    assert _trigger(project, "section_311").status == "triggered"


def test_an_undeclared_program_is_told_the_exemption_exists():
    """
    Triggered-until-exempted is the safe default for a schedule risk, but
    leaving it there silently hides a lever the applicant holds.
    """
    project = PermitProject.create("san_francisco", "adu")
    project.facts.set("added_gfa_sqft", 480.0, Provenance.USER)
    project.refresh()
    trigger = _trigger(project, "section_311")
    assert trigger.status == "triggered"
    assert "State-program" in (trigger.reason or "")


# ── Title 24 on an open deck ────────────────────────────────────────────────


TITLE24 = "title24_energy_compliance"


def _title24_slot(permit_type: str, **facts):
    project = PermitProject.create("san_francisco", permit_type)
    for key, value in facts.items():
        project.facts.set(key, value, Provenance.USER)
    project.refresh()
    return next(s for s in project.slots if s.id == TITLE24)


def test_an_open_deck_does_not_need_a_cf1r():
    """
    San Francisco's deck checklist demanded a registered Title 24 CF1R —
    always, high severity — for an open deck. Part 6 describes CONDITIONED
    SPACE, and an uncovered deck has none, so the document it asked for
    describes nothing.

    It came from `core()` in scripts/build_sf_checklists.py: twelve items
    applied to every permit type with no mechanism to say "not this one
    here", on the stated theory that SF's rejection surface is a
    discretionary clock and "a clock does not care what you are building". A
    CF1R does care.
    """
    slot = _title24_slot(
        "decks",
        deck_over_conditioned_space=False,
        deck_has_permanent_lighting=False,
    )
    assert slot.applicability.value == "not_required", slot.rationale


@pytest.mark.parametrize(
    "facts,why",
    [
        ({"deck_over_conditioned_space": True},
         "a roof deck alters the envelope under it"),
        ({"deck_over_conditioned_space": False,
          "deck_has_permanent_lighting": True},
         "permanently installed outdoor lighting is CEC §150.0(k)"),
    ],
)
def test_the_two_decks_that_do_reach_part_6(facts, why):
    """
    Conditional, not deleted. This checklist is titled "Deck / Roof Deck", so
    the roof case is the normal one here rather than an edge.
    """
    assert _title24_slot("decks", **facts).applicability.value == "required", why


def test_an_unanswered_deck_asks_rather_than_assuming():
    assert _title24_slot("decks").applicability.value == "unresolved"


@pytest.mark.parametrize("permit_type", ["adu", "addition", "garage_conversion", "jadu"])
def test_every_other_san_francisco_type_still_needs_the_cf1r(permit_type):
    """The fix must not leak past decks — these all create conditioned space."""
    assert _title24_slot(permit_type).applicability.value == "required"


def test_a_triggered_review_cannot_resurrect_the_deck_cf1r():
    """
    The checklist condition alone was not enough. `PermitProject.refresh`
    marks anything in a triggered review's `requires_documents` REQUIRED
    "regardless of what the checklist condition says", and the DBI plan review
    listed `title24_energy_compliance` unconditionally — so correcting the
    checklist left the condition as dead code and the deck still demanding a
    CF1R.

    This is the third time in San Francisco that a fact was wired to one side
    of the product and not the other. Asserted on the review's own document
    list so the next person to add a forced document sees what it overrides.
    """
    from app.builder.facts import FactSheet
    from app.builder.rules.san_francisco import evaluate_san_francisco_triggers
    from app.builder.triggers import required_document_ids

    for permit_type, expected in (("decks", False), ("addition", True)):
        triggers = evaluate_san_francisco_triggers(
            FactSheet(), permit_type=permit_type
        )
        forced = required_document_ids(triggers)
        assert (TITLE24 in forced) is expected, (
            f"{permit_type}: DBI review forcing the CF1R is {TITLE24 in forced}, "
            f"expected {expected}"
        )


def test_the_scanner_resolves_the_deck_guard_condition_by_name():
    """
    San Francisco names this condition `deck_elevated`; San José names the
    same question `deck_guards_required`. The scanner had a branch for San
    José's name only, so SF's guard-and-stair item could never resolve either
    way and fell to the model on every deck packet — including ones whose own
    section sheet states the deck is under 30 inches with no stairs.

    A registry keyed by the CITY's name for a question drifts the moment a
    second city names it differently. Asserted on the scanner's resolver
    rather than the slot, because that is where the name lookup happens.
    """
    from app.agents.tools.checklist_tools import evaluate_condition

    def resolve(**flags):
        return evaluate_condition(
            "deck_elevated", "decks", "", jurisdiction="san_francisco", **flags
        )

    assert resolve(deck_elevated=False, deck_has_stairs=False) == "does_not_apply"
    assert resolve(deck_elevated=True, deck_has_stairs=False) == "applies"
    assert resolve(deck_elevated=False, deck_has_stairs=True) == "applies"
    assert resolve(deck_elevated=None, deck_has_stairs=None) == "unknown"


def test_a_denied_roof_deck_does_not_put_the_deck_in_part_6():
    """
    A good plan set states what a project is NOT, and the packet that found
    this said "It is NOT a roof deck and is not over conditioned space. No
    permanently installed lighting." — three denials read as three
    assertions, so the sheet arguing the deck was out of Title 24 scope was
    the thing that put it in.
    """
    from app.agents.decks_agent import (
        _DECK_LIGHTING_SIGNALS,
        _ROOF_DECK_SIGNALS,
        _any_signal_asserted,
    )

    denied = (
        "it is not a roof deck and is not over conditioned space. "
        "no permanently installed lighting."
    )
    assert not _any_signal_asserted(denied, _ROOF_DECK_SIGNALS)
    assert not _any_signal_asserted(denied, _DECK_LIGHTING_SIGNALS)

    asserted = "new roof deck over the living room with deck lighting on a switch"
    assert _any_signal_asserted(asserted, _ROOF_DECK_SIGNALS)
    assert _any_signal_asserted(asserted, _DECK_LIGHTING_SIGNALS)


def test_the_energy_flag_survives_the_state_round_trip():
    """
    `PermitReviewState` is the seam this fell through. The agent wrote
    `deck_energy_scope`, the condition read it, and nothing happened — an
    undeclared field is dropped in transit, so correcting the checklist AND
    the agent together still changed nothing until the declaration existed.
    """
    from app.agents.state import PermitReviewState

    annotations = getattr(PermitReviewState, "__annotations__", {})
    for field in ("deck_energy_scope", "deck_over_conditioned_space"):
        assert field in annotations, (
            f"{field} is written by decks_agent but not declared on the state, "
            f"so it never reaches evaluate_condition"
        )


# ── CALGreen on a deck: right scope, not a dropped requirement ───────────────
#
# Deliberately NOT the same treatment as Title 24 above, and the difference is
# the finding. Part 6 describes conditioned space, so a CF1R for an open deck
# describes nothing and that item became conditional. CALGreen is not like
# that: Chapter 4's residential mandatory measures are scoped to work that
# increases conditioned area or volume — which a deck does not — but the
# construction-side provisions attach to a deck permit regardless.
#
# So the requirement stays and the DESCRIPTION changes. What was wrong was
# what it asked FOR: "the residential green building checklist", with every
# alias checklist-shaped, so a deck packet carrying the correct document — a
# waste management plan — matched none of them.


def _sf_doc(permit_type_file: str, doc_id: str) -> dict:
    import yaml

    path = CHECKLISTS_DIR / f"{permit_type_file}_checklist.yaml"
    return next(
        d for d in yaml.safe_load(path.read_text())["documents"]
        if d["id"] == doc_id
    )


CHECKLISTS_DIR = __import__("pathlib").Path("data/checklists/san_francisco")
GREEN = "green_building_compliance"


def test_green_building_is_still_required_on_a_deck():
    """
    The opposite call from Title 24, on purpose. Construction waste reduction
    and stormwater during construction attach to a deck permit, so dropping
    this would trade a false requirement for a missed one.
    """
    assert _sf_doc("deck", GREEN)["required"] == "always"
    assert _title24_slot(
        "decks",
        deck_over_conditioned_space=False,
        deck_has_permanent_lighting=False,
    ).applicability.value == "not_required", (
        "Title 24 is the one that becomes conditional; if this ever fails the "
        "two treatments have been confused"
    )


def test_the_deck_asks_for_the_document_a_deck_actually_owes():
    from app.agents.tools.checklist_tools import match_by_aliases

    aliases = _sf_doc("deck", GREEN)["aliases"]

    # Findable when it is there, in the forms it really takes.
    for corpus in (
        "construction waste management plan\nnonhazardous construction and "
        "demolition debris diverted at a permitted facility.\n",
        "general notes\nconstruction waste diversion.\nerosion control and "
        "stormwater during construction.\n",
        "residential green building checklist\nmandatory measures\n",
    ):
        assert match_by_aliases.invoke(
            {"aliases": aliases, "corpus": corpus}
        )["matched"], corpus[:50]

    # And not findable from the governing-codes block, which is the trap that
    # produced the original false positive on this very item.
    for corpus in (
        "deck plan and framing\njoists 2x8 df-l at 16 o.c.\n",
        "governing codes: 2025 crc as amended by the 2025 san francisco "
        "building code, title 24 part 6 energy, and calgreen.\n",
    ):
        assert not match_by_aliases.invoke(
            {"aliases": aliases, "corpus": corpus}
        )["matched"], corpus[:50]


@pytest.mark.parametrize("checklist", ["adu", "addition", "garage_conversion", "jadu"])
def test_the_other_types_keep_the_mandatory_measures_framing(checklist):
    """These create conditioned space, so Chapter 4 does attach to them."""
    doc = _sf_doc(checklist, GREEN)
    assert "checklist" in doc["name"].lower() or "green building" in doc["name"].lower()
    assert any("calgreen checklist" == a.lower() for a in doc["aliases"])


def test_the_shared_capability_is_true_for_both_scopes():
    """
    `CAPABILITIES` is keyed by SLOT ID, so one rationale is shown for an ADU
    and for a deck alike — and they now owe different documents under that id.
    Writing it for the ADU case alone puts the wrong instruction in front of a
    deck applicant, which is the slot-id drift this repo has already paid for.
    """
    from app.builder.drafts import CAPABILITIES

    rationale = CAPABILITIES[GREEN].rationale.lower()
    assert "conditioned" in rationale, "does not say what the scope turns on"
    assert "deck" in rationale, "does not cover the no-conditioned-space case"
    assert "mandatory-measures" in rationale or "mandatory measures" in rationale


def test_no_diversion_percentage_is_asserted():
    """
    The diversion rate has moved between CALGreen editions, and this repo does
    not reproduce a threshold it has not verified — the same rule that kept
    §317(b)'s percentages out of the trigger prose.
    """
    import re

    text = _sf_doc("deck", GREEN)["description"]
    assert not re.search(r"\d+\s*(?:%|percent)", text), text
