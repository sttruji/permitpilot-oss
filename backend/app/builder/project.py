"""
PermitProject — the aggregate the chat is editing.

A scan is a one-shot: bytes in, report out, done. A project is the opposite —
long-lived, incrementally known, and useful at every stage of incompleteness.
That difference drives the whole design here. Nothing in this module refuses to
answer because an input is missing; it answers with what it knows and names the
gap. A builder that only works once you have already assembled everything is a
validator with extra steps.

The three views it maintains, all recomputed from facts on every change:

  facts     — what is known, and from where (`facts.py`)
  slots     — what the packet needs, from the grader's checklist (`slots.py`)
  triggers  — which of Austin's eleven reviews fire (`triggers.py`)

They interlock. Triggers promote conditional slots to required. Facts settle
conditions. The envelope math is derived from facts and feeds the Fire trigger.
Change one fact and all three views move.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Optional

from .envelope import EnvelopeResult, compute_envelope
from .jurisdictions import intake_note
from .facts import FactSheet, Provenance
from .slots import Applicability, Slot, SlotState, build_slots, checklist_provenance
from .triggers import (
    ReviewTrigger,
    evaluate_triggers,
    required_document_ids,
    structure_age_years,
    unresolved_questions,
)

# ── Display labels ───────────────────────────────────────────────────────────
#
# Imported lazily inside the helpers: `app.agents.workflows` pulls in the
# LangGraph workflow registry, and this module is imported by the rules
# packages during registration, which must not depend on it.


def _city_label(jurisdiction: str) -> str:
    from ..agents.jurisdictions import display_name_for

    return display_name_for(jurisdiction)


def _type_label(jurisdiction: str, permit_type: str) -> Optional[str]:
    from ..agents.workflows import display_name_for

    return display_name_for(jurisdiction, permit_type)


# ── Condition resolution ─────────────────────────────────────────────────────
#
# Checklist conditionals are named in the YAML (`condition: add_new_bedroom`).
# Resolving them is the builder's job, not the checklist's — the checklist only
# declares that the item is conditional and on what.
#
# Each resolver returns True / False / None, and None means "still unknown",
# which keeps the slot UNRESOLVED rather than silently dropping it. A
# conditional requirement that quietly resolves to "not required" because
# nobody answered is indistinguishable, in the packet, from one that genuinely
# does not apply — and only one of those gets returned at intake.


def _resolve_structural_calcs(facts: FactSheet) -> Optional[bool]:
    explicit = facts.get("structural_calcs_required")
    if explicit is not None:
        return bool(explicit)
    # Removing a load-bearing wall or spanning beyond the prescriptive IRC
    # tables both put a project outside the tables.
    signals = (
        facts.get("removes_load_bearing_wall"),
        facts.get("exceeds_prescriptive_spans"),
        facts.get("adds_second_story"),
    )
    if any(s is True for s in signals):
        return True
    if all(s is False for s in signals):
        return False
    return None


def _resolve_45_years(facts: FactSheet) -> Optional[bool]:
    # Imported inside the function, the way `drafts.py` reaches NYC's
    # thresholds: the rules modules import this one, so a module-scope import
    # of a city would be a cycle. The fact key is `atx_`-prefixed and San
    # Francisco deliberately restates its own 50 rather than sharing this 45 —
    # the two are four years apart and not interchangeable.
    from .rules.austin import HISTORIC_REVIEW_AGE_YEARS

    if facts.get("in_historic_district") is True:
        return True
    age = structure_age_years(facts.get("year_built"))
    if age is None:
        return None
    return age >= HISTORIC_REVIEW_AGE_YEARS


def _resolve_exterior_envelope_change(facts: FactSheet) -> Optional[bool]:
    explicit = facts.get("exterior_envelope_change")
    if explicit is not None:
        return bool(explicit)
    added = facts.get("added_gfa_sqft")
    if added is not None:
        # Any added floor area moves the exterior envelope.
        return float(added) > 0
    return None


def _resolve_new_bedroom(facts: FactSheet) -> Optional[bool]:
    v = facts.get("adds_bedroom")
    return None if v is None else bool(v)


def _resolve_new_plumbing(facts: FactSheet) -> Optional[bool]:
    v = facts.get("adds_plumbing")
    if v is not None:
        return bool(v)
    # A new bathroom or kitchen is new plumbing by definition.
    if facts.get("adds_bathroom") is True or facts.get("adds_kitchen") is True:
        return True
    return None


def _resolve_not_fact(fact_key: str):
    """
    The complement of a boolean fact, with unknown staying unknown.

    `not None` is True in Python, which would turn "nobody has said whether
    this is a ground mount" into "it is a roof retrofit" — a confident answer
    from no information.
    """

    def resolve(facts: FactSheet) -> Optional[bool]:
        value = facts.get(fact_key)
        return None if value is None else not bool(value)

    return resolve


def _resolve_any_true(*fact_keys: str):
    """
    True if any named fact is True, False only when every one is False.

    The usual three-valued shape: one yes settles it, and it takes a complete
    set of noes to say no. A single unanswered input leaves the whole thing
    open rather than quietly reading as not-required.
    """

    def resolve(facts: FactSheet) -> Optional[bool]:
        values = [facts.get(key) for key in fact_keys]
        if any(value is True for value in values):
            return True
        if all(value is False for value in values):
            return False
        return None

    return resolve


def _resolve_boolean_fact(fact_key: str):
    def resolve(facts: FactSheet) -> Optional[bool]:
        value = facts.get(fact_key)
        return None if value is None else bool(value)

    return resolve


def _resolve_gc_structural_modifications(facts: FactSheet) -> Optional[bool]:
    signals = (
        facts.get("removes_load_bearing_wall"),
        facts.get("raises_floor"),
    )
    if any(signal is True for signal in signals):
        return True
    if all(signal is False for signal in signals):
        return False
    return None


def _resolve_interior_structural(facts: FactSheet) -> Optional[bool]:
    """
    Structural details for an interior remodel, which means wall removal.

    Deliberately NOT `_resolve_gc_structural_modifications`, which also reads
    `raises_floor`. A raised floor is how a garage slab becomes habitable; it
    has no bearing on whether a kitchen needs a header detail, and borrowing
    the garage rule would require sealed details from anyone who said yes to a
    question nobody asked them.
    """
    value = facts.get("removes_load_bearing_wall")
    return None if value is None else bool(value)


def _resolve_kb_fixture_relocation(facts: FactSheet) -> Optional[bool]:
    """
    Whether plumbing fixtures MOVE, which is not the same as new plumbing.

    Austin treats relocation as the trigger for plumbing trade permits and
    inspections. Replacing a sink in its existing location is not it; moving
    the sink four feet is. `adds_plumbing` cannot answer this — a like-for-like
    swap adds no plumbing and relocates nothing, while a relocation can add no
    fixtures at all — so a stated relocation is read on its own, and adding a
    bathroom or kitchen implies one only because those fixtures are new
    locations by definition.
    """
    explicit = facts.get("relocates_plumbing_fixtures")
    if explicit is not None:
        return bool(explicit)
    if facts.get("adds_bathroom") is True or facts.get("adds_kitchen") is True:
        return True
    return None


def _resolve_atx_trade_permits(facts: FactSheet) -> Optional[bool]:
    """
    Does the application have to declare trade scope?

    Austin issues electrical, plumbing and mechanical permits alongside the
    express building permit ONLY when the application declares them, and
    failing to declare is the most cited interior-remodel delay in the
    research. So any one trade in scope is enough to require the declaration.

    Unknown beats False here for the usual reason: a packet that quietly says
    "no trade permits required" because nobody was asked is a packet that gets
    held at intake.
    """
    signals = (
        facts.get("adds_electrical_work"),
        facts.get("adds_plumbing"),
        facts.get("does_gas_work"),
        _resolve_kb_fixture_relocation(facts),
    )
    if any(signal is True for signal in signals):
        return True
    if all(signal is False for signal in signals):
        return False
    return None


def _resolve_atx_subchapter_f(facts: FactSheet) -> Optional[bool]:
    """
    Whether Subchapter F's FAR and cover limits bind this lot.

    A unit-count test, not a "is it residential" test — `envelope.py` owns the
    rule and is imported inside the function because that module registers
    Austin's envelope and importing it at module scope from here would be a
    cycle. Unknown unit count stays None: Subchapter F drives the impervious
    cover tabulation, and deciding it does not apply because nobody said how
    many units are on the lot is how a required tabulation disappears.
    """
    units = facts.get("unit_count")
    if units is None:
        return None
    from .envelope import subchapter_f_applies

    return subchapter_f_applies(int(units))


#: Service size above which San José sends a panel upgrade to SJePlans plan
#: review rather than issuing it instantly online.
#:
#: At or under this, "Service Change/Survey up to 400 Amps" issues immediately
#: at SJPermits.org — which is the answer a cost-anxious homeowner actually
#: wants, and the reason this threshold is worth stating rather than routing
#: everything through plan review.
SJ_INSTANT_PERMIT_MAX_AMPS = 400.0


#: Walking-surface height above grade at which CRC R312.1 requires a guard,
#: and above which San José treats a deck as elevated for engineering.
#:
#: Stated in inches to match the checklist and the code. The GUARD ITSELF is
#: 42 inches in California — a state amendment stricter than the IRC's 36 —
#: which is a separate number and not this one. Two guard figures that both
#: read as "the deck rail number" is exactly how a dimension gets copied into
#: the wrong city.
DECK_GUARD_THRESHOLD_IN = 30.0


#: Combined Solar + ESS output at which Austin Energy adds the DG Planning
#: Application / Transformer Capacity review.
#:
#: Source: Austin Energy Solar Permitting Manual (May 2026), via
#: docs/research/austin_permits.md §5.1.
TRANSFORMER_CAPACITY_REVIEW_KW_AC = 25.0


def _resolve_atx_requires_building_permit(facts: FactSheet) -> Optional[bool]:
    """
    Whether a solar project needs a building permit on top of the Aux Power EP.

    Standard rooftop PV does not — Austin issues the Auxiliary Power Electrical
    Permit and no building permit at all. Ground-mount and building-integrated
    PV do, but ONLY inside city limits; the same array in the ETJ goes back to
    the Aux Power EP route. So this is an AND of two facts and neither one
    settles it alone, which is why a ground-mount with an unknown address
    stays None rather than reading as a building permit.
    """
    ground_or_bipv = facts.get("is_ground_mount_or_bipv")
    inside = facts.get("inside_city_limits")
    if ground_or_bipv is False or inside is False:
        return False
    if ground_or_bipv is True and inside is True:
        return True
    return None


def _resolve_atx_transformer_capacity_review(facts: FactSheet) -> Optional[bool]:
    """
    Austin Energy's transformer capacity review, which is not the ESS question.

    The checklist had this conditioned on `atx_ess_present`, and the manual
    says something different: the DG Planning Application / Transformer
    Capacity review fires when combined Solar + ESS output reaches 25 kW-ac,
    OR the project interconnects to the Downtown Network, OR there is an
    interconnected spinning generator. Having a battery is the trigger for a
    DIFFERENT review — DG Plan Review — which `atx_ess_present` still gates
    correctly.

    Conditioned on the battery, this was wrong in both directions: a 5 kW
    rooftop array with a small battery was told it needed a transformer
    capacity review it does not, and a 30 kW array with no battery was not
    told about one it does. A condition named after a fact it does not depend
    on, which is the same shape as the floodplain bug above.

    All three triggers are read, because any one is sufficient and only all
    three being false makes it genuinely not apply.
    """
    capacity = facts.get("total_der_capacity_kw_ac")
    downtown = facts.get("on_downtown_network")
    spinning = facts.get("has_spinning_generator")

    over_threshold: Optional[bool] = None
    if capacity is not None:
        over_threshold = float(capacity) >= TRANSFORMER_CAPACITY_REVIEW_KW_AC

    signals = (over_threshold, downtown, spinning)
    if any(signal is True for signal in signals):
        return True
    if all(signal is False for signal in signals):
        return False
    return None


def _resolve_deck_elevated(facts: FactSheet) -> Optional[bool]:
    """Above 30 inches at the walking surface — CRC R312.1's trigger."""
    height = facts.get("deck_height_above_grade_in")
    if height is None:
        return None
    return float(height) > DECK_GUARD_THRESHOLD_IN


def _resolve_deck_needs_engineering(facts: FactSheet) -> Optional[bool]:
    """
    A stamped calculation, required by any one of several things.

    San José asks for a California-licensed engineer's stamp when the deck is
    elevated above 30 inches, supports a pool or spa, or integrates with a
    retaining wall. Any one is enough, so one YES settles it and it takes a
    complete set of noes to say no — a deck at grade with a hot tub on it
    still needs the calculation.
    """
    signals = (
        _resolve_deck_elevated(facts),
        facts.get("pool_in_scope"),
    )
    if any(signal is True for signal in signals):
        return True
    if all(signal is False for signal in signals):
        return False
    return None


def _resolve_sj_plan_review(facts: FactSheet) -> Optional[bool]:
    """
    Whether San José sends this panel upgrade to plan review.

    Four things do it: moving the panel, changing the exterior finish, going
    over 400 amps, or undergrounding the service. Any one is enough, so a
    200-amp job that relocates the meter still lands in plan review — which
    is the case people expect to be instant and is not.
    """
    amps = facts.get("proposed_service_amps")
    over_threshold = (
        None if amps is None else float(amps) > SJ_INSTANT_PERMIT_MAX_AMPS
    )
    signals = (
        facts.get("relocates_panel"),
        facts.get("changes_exterior_finish"),
        over_threshold,
        facts.get("utility_side_work"),
    )
    if any(signal is True for signal in signals):
        return True
    if all(signal is False for signal in signals):
        return False
    return None


def _resolve_sj_load_calc(facts: FactSheet) -> Optional[bool]:
    """
    A CEC 220 load calculation, required once load is being added or the
    service is being changed.

    Reads the things that add load rather than asking again: a new service
    size, an EV charger, solar backfeed, or utility-side work.
    """
    signals = (
        facts.get("proposed_service_amps") is not None or None,
        facts.get("has_ev_charger"),
        facts.get("has_solar_interplay"),
        facts.get("utility_side_work"),
    )
    if any(signal is True for signal in signals):
        return True
    if all(signal is False for signal in signals):
        return False
    return None


def _resolve_nyc_asbestos(facts: FactSheet) -> Optional[bool]:
    """Whether the pre-April-1987 investigation gate applies from a stated year."""
    year = facts.get("year_built")
    if year is None:
        return None
    # A year-only fact cannot settle which side of April 1 a 1987 building is on.
    if int(year) == 1987:
        return None
    return int(year) < 1987


def _resolve_nyc_electrical(facts: FactSheet) -> Optional[bool]:
    explicit = facts.get("adds_electrical_work")
    if explicit is not None:
        return bool(explicit)
    implied = (facts.get("adds_bathroom"), facts.get("adds_kitchen"))
    if any(value is True for value in implied):
        return True
    return None


def _resolve_atx_floodplain(facts: dict) -> Optional[bool]:
    """
    Does this Austin packet owe Floodplain / Erosion Hazard documentation?

    It was gated on `atx_exterior_envelope_change`, which every addition sets —
    so a tester who said the lot is outside the 100-year floodplain, with the
    nearest creek half a mile away, was still required to produce flood
    documentation and then penalised in the scan for not having it. The
    condition was named after a fact it does not depend on.

    Two facts settle it, and either one alone can require the document:
    floodplain membership, and creek proximity for the erosion hazard zone.
    Both False means it genuinely does not apply. Anything unresolved stays
    None, so the builder asks rather than assumes — New York already reads its
    own flood requirement this way via `nyc_flood_zone`.
    """
    flood = facts.get("in_or_near_floodplain")
    creek = facts.get("within_100ft_of_creek")
    if flood is True or creek is True:
        return True
    if flood is False and creek is False:
        return False
    return None


#: Conditions that depend on the SCOPE as well as the facts.
#:
#: San José's ADU and JADU checklists write some conditions as little
#: expressions — `permit_type == 'jadu'`, `attached_adu or garage_conversion`.
#: They look like a language and are not one: the scanner handles each as an
#: explicit special case in `checklist_tools.evaluate_condition`, with
#: hand-written logic per string. So they are condition KEYS that happen to
#: contain punctuation, and matching them literally is correct.
#:
#: They need the permit type, which `CONDITION_RESOLVERS` entries never
#: receive. Rather than change thirty resolver signatures for four conditions,
#: these take `(facts, permit_type)` and are consulted first.
#: Conditions that mirror a review TRIGGER rather than a fact.
#:
#: San José's Single-Family House Permit is a five-prong discretionary test
#: and `rules/san_jose.py` already evaluates it — any prong at YES makes the
#: review YES, a NO requires every prong closed, and anything else is UNKNOWN.
#: Re-deriving that here would be the same rule maintained in two places,
#: which is the shape that produced three spellings of Title 24.
#:
#: So the condition reads the trigger's own answer. The whole-house sprinkler
#: retrofit is the same story: the threshold is stated once, in the rules
#: module, and the checklist item follows it.
TRIGGER_CONDITION_RESOLVERS: dict[str, str] = {
    "add_sfhp_required": "sfhp",
    "add_sprinklers_triggered": "fire",
}

SCOPE_CONDITION_RESOLVERS: dict[str, Any] = {
    "permit_type == 'jadu'": lambda facts, permit_type: permit_type == "jadu",
    # Fire separation between a dwelling and what it attaches to. A garage
    # conversion always attaches; an ADU only when it is not detached.
    # Reads `is_detached`, INVERTED, rather than a fact of its own.
    #
    # The first version of this added `adu_is_attached` and asked for it. That
    # was a duplicate: `is_detached` already existed, already had extraction
    # signals with "attached" among its negatives, and was already being
    # filled from the opening message. The new fact had a prompt and no
    # parsing, so the chat could never populate it — a correct resolver
    # reading a fact nothing writes. Caught by using the product, not by the
    # tests, which set facts directly.
    "attached_adu or garage_conversion": lambda facts, permit_type: (
        True
        if permit_type == "garage_conversion"
        else (
            None
            if facts.get("is_detached") is None
            else not bool(facts.get("is_detached"))
        )
        if permit_type in ("adu", "jadu")
        else False
    ),
    # A detached ADU built new, as against a conversion of something standing.
    "detached_new_construction": lambda facts, permit_type: _resolve_all_known(
        detached=facts.get("is_detached"),
        new=facts.get("is_new_construction"),
        want=lambda detached, new: bool(detached) and bool(new),
    ),
    # San José's garage-conversion checklist forks on whether the result is an
    # ADU, and the two halves are mutually exclusive rather than independent.
    "gc_is_adu": lambda facts, permit_type: (
        None if facts.get("gc_becomes_adu") is None
        else bool(facts.get("gc_becomes_adu"))
    ),
    "gc_non_adu": lambda facts, permit_type: (
        None if facts.get("gc_becomes_adu") is None
        else not bool(facts.get("gc_becomes_adu"))
    ),
    # §311 notification is an AND with an exemption carved out of it, and the
    # exemption is why this is scope-aware rather than a plain fact read.
    #
    # Notification attaches where the work increases exterior dimensions in an
    # RH or RM district — and State-program ADUs are exempt outright. So on an
    # `adu` the answer depends on the program; on an `addition` there is no
    # program to depend on, and asking about one would be asking a question
    # with no bearing.
    #
    # Written to keep UNKNOWN unknown in both directions. "No exterior change"
    # settles it False for any type; a State-program ADU settles it False
    # whatever the dimensions do; and everything else waits rather than
    # guessing, because a wrong False here silently removes a 30-day clock
    # from somebody's schedule.
    "sf_section_311_exposure": lambda facts, permit_type: (
        False
        if facts.get("increases_exterior_dimensions") is False
        else False
        if (permit_type in ("adu", "jadu")
            and facts.get("sf_adu_program_is_local") is False)
        else None
        if facts.get("increases_exterior_dimensions") is None
        else None
        if (permit_type in ("adu", "jadu")
            and facts.get("sf_adu_program_is_local") is None)
        else True
    ),
}


def _resolve_all_known(*, want, **signals):
    """True/False only when every input is known; None otherwise."""
    if any(value is None for value in signals.values()):
        return None
    return want(**signals)


CONDITION_RESOLVERS: dict[str, Any] = {
    "add_structural_calcs_required": _resolve_structural_calcs,
    "atx_structure_45_years_or_older": _resolve_45_years,
    "atx_exterior_envelope_change": _resolve_exterior_envelope_change,
    "add_new_bedroom": _resolve_new_bedroom,
    "add_new_plumbing": _resolve_new_plumbing,
    "gc_has_bedroom": _resolve_new_bedroom,
    "gc_new_plumbing": _resolve_new_plumbing,
    "gc_structural_modifications": _resolve_gc_structural_modifications,
    "gc_fire_separation_required": _resolve_boolean_fact("keeps_part_of_garage"),
    # ── San Francisco ───────────────────────────────────────────────────────
    #
    # Two of these reuse a fact rather than introducing one. San Francisco's
    # garage checklist asks whether part of the garage stays a garage, which
    # is the question San José already asks as `keeps_part_of_garage`; and
    # its historic trigger is answered by the district question every city
    # asks. Adding `sf_`-prefixed twins would have been a second fact nothing
    # writes — the shape that made `adu_is_attached` unanswerable.
    #
    # The one caveat worth recording: San Francisco's historic trigger is
    # genuinely BROADER than the district question. A Category A or B rated
    # property changing its front facade can reach Historic Resource Review
    # without being in an Article 10 district at all, so this resolver is
    # correct where it fires and can under-fire. The capability rationale
    # sends the applicant to the Planning Department's Property Information
    # Map for the rating, which is the only place that answer exists.
    # San Francisco's deck checklist calls the guard trigger `deck_elevated`;
    # San José calls the same question `deck_guards_required`. One resolver,
    # because it is one question — CRC R312.1 wants a guard once the walking
    # surface is more than 30 inches above what is below it, and the city's
    # name for the condition does not change the height.
    "deck_elevated": _resolve_deck_elevated,
    # Title 24 Part 6 describes conditioned space, and an uncovered deck has
    # none — so the CF1R this checklist used to demand of every deck had
    # nothing to describe. Two deck cases do reach Part 6 and one checklist
    # covers both, which is why this is an OR rather than a single fact: a
    # roof deck over conditioned space alters the envelope, and permanently
    # installed outdoor lighting falls under CEC §150.0(k).
    "deck_energy_scope": _resolve_any_true(
        "deck_over_conditioned_space", "deck_has_permanent_lighting"
    ),
    "gc_partial_garage_remains": _resolve_boolean_fact("keeps_part_of_garage"),
    "sf_historic_resource": _resolve_boolean_fact("in_historic_district"),
    "sf_adu_local_program": _resolve_boolean_fact("sf_adu_program_is_local"),
    "sf_agent_filed": _resolve_boolean_fact("filed_by_agent"),
    "sf_site_permit_path": _resolve_boolean_fact("sf_uses_site_permit"),
    "sf_unit_loss_scope": _resolve_boolean_fact("sf_removes_or_merges_unit"),
    "gc_garage_door_infill_required": _resolve_boolean_fact(
        "closes_garage_door_opening"
    ),
    "nyc_asbestos_investigation_required": _resolve_nyc_asbestos,
    "nyc_landmark_or_historic": _resolve_boolean_fact("in_historic_district"),
    "nyc_plumbing_scope": _resolve_new_plumbing,
    "nyc_electrical_scope": _resolve_nyc_electrical,
    "nyc_occupied_during_construction": _resolve_boolean_fact(
        "occupied_during_construction"
    ),
    "nyc_coop_or_condo": _resolve_boolean_fact("is_coop_or_condo"),
    "nyc_flood_zone": _resolve_boolean_fact("in_or_near_floodplain"),
    "nyc_cellar_conflict": _resolve_boolean_fact("does_cellar_work"),
    "nyc_co_change": _resolve_boolean_fact("changes_certificate_of_occupancy"),
    "atx_in_floodplain_or_erosion_zone": _resolve_atx_floodplain,
    # Austin interior remodel (kitchen / bath). These six conditions are on
    # `interior_remodel_checklist.yaml`; five had no resolver here, so every
    # conditional slot on that checklist read "Condition ... has no resolver —
    # treat as open" no matter what the applicant said.
    "structural_modifications": _resolve_interior_structural,
    "kb_fixture_relocation": _resolve_kb_fixture_relocation,
    "kb_gas_work": _resolve_boolean_fact("does_gas_work"),
    "kb_window_door_change": _resolve_boolean_fact("changes_windows_or_doors"),
    "atx_trade_permits_required": _resolve_atx_trade_permits,
    # Austin pool / uncovered deck. Austin issues one permit for both, so the
    # deck checklist carries the pool sheets and `atx_pool_in_scope` is what
    # keeps a deck-only project from being asked for a safety barrier.
    "atx_pool_in_scope": _resolve_boolean_fact("pool_in_scope"),
    # New York asks the same question of a deck and reads it against a
    # different code: NYC BC §3109, with no ISPSC adoption. The FACT is the
    # same fact — whether there is a pool — so it is shared; the answer each
    # city gives to it is not.
    "deck_pool_spa": _resolve_boolean_fact("pool_in_scope"),
    # Same shared fact, third city, third body of rules: New York reads a
    # battery against 2022 NYC Fire Code §608 and 3 RCNY §608-01, where Austin
    # reads it against Austin Energy's DG Plan Review. Whether there is a
    # battery is one question; what it means is not.
    "nyc_ess_present": _resolve_boolean_fact("has_energy_storage"),
    # ── San José electrical panel ────────────────────────────────────────
    "ep_relocation": _resolve_boolean_fact("relocates_panel"),
    "ep_plan_review_required": _resolve_sj_plan_review,
    "ep_load_calc_required": _resolve_sj_load_calc,
    # ── San José solar / storage ─────────────────────────────────────────
    #
    # Three of these read facts Austin already collects. The QUESTION is the
    # same in both cities; the code each one answers it against is not.
    "includes_battery_storage": _resolve_boolean_fact("has_energy_storage"),
    "ground_mount_installation": _resolve_boolean_fact("is_ground_mount_or_bipv"),
    "retrofit_existing_roof": _resolve_not_fact("is_ground_mount_or_bipv"),
    "concurrent_reroof": _resolve_boolean_fact("concurrent_reroof"),
    "grid_tied_system": _resolve_boolean_fact("is_grid_tied"),
    # ── San José decks ───────────────────────────────────────────────────
    "deck_has_stairs": _resolve_boolean_fact("deck_has_stairs"),
    "deck_attached_to_dwelling": _resolve_boolean_fact("deck_is_attached"),
    "deck_guards_required": _resolve_deck_elevated,
    "deck_needs_engineering": _resolve_deck_needs_engineering,
    # The WUI question is the same question Austin asks, and the same fact.
    # What differs is the answer each city's code gives it.
    "deck_wui_zone": _resolve_boolean_fact("in_wildland_urban_interface"),
    # ── San José ADU / JADU ──────────────────────────────────────────────
    #
    # These read like sentences because San José's checklist writes them that
    # way, and the scanner special-cases each string. Matching literally is
    # what keeps the two halves reading the same checklist the same way.
    "new_construction or structural_modifications": _resolve_any_true(
        "is_new_construction", "removes_load_bearing_wall"
    ),
    # Mechanical, electrical or plumbing drawings. Derived rather than asked:
    # the builder already collects each trade separately, and asking again in
    # the aggregate would be a fourth question with no new information.
    "mep_scope_required": _resolve_any_true(
        "adds_electrical_work", "adds_plumbing", "adds_mechanical_work"
    ),
    "new_address_needed": _resolve_boolean_fact("needs_new_address"),
    "utility_capacity_required": _resolve_boolean_fact("utility_capacity_upgrade"),
    "hillside_or_soil_review_required": _resolve_boolean_fact("on_hillside_lot"),
    # The builder already treats `trees_on_or_adjacent_site` as the
    # protected-tree question — the tree trigger in rules/austin.py reads the
    # same fact and states the 19"/24" thresholds in its reason. Mapping the
    # condition to a second, finer fact would ask the applicant to measure a
    # trunk before the arborist has been anywhere near the site.
    "atx_protected_tree_present": _resolve_boolean_fact("trees_on_or_adjacent_site"),
    "atx_subject_to_subchapter_f": _resolve_atx_subchapter_f,
    # Austin electrical service / panel upgrade. `atx_utility_side_work` is
    # the Upgrade/Repair fork and is shared with solar, where it gates the
    # ESPA and the meter photo.
    "atx_utility_side_work": _resolve_boolean_fact("utility_side_work"),
    "ep_ev_charger": _resolve_boolean_fact("has_ev_charger"),
    "ep_solar_interplay": _resolve_boolean_fact("has_solar_interplay"),
    "ep_exterior_finish_change": _resolve_boolean_fact("changes_exterior_finish"),
    # Austin solar / storage.
    "atx_ess_present": _resolve_boolean_fact("has_energy_storage"),
    "atx_requires_building_permit": _resolve_atx_requires_building_permit,
    "atx_transformer_capacity_review": _resolve_atx_transformer_capacity_review,
}

#: Facts a draftable sheet needs that nothing else would ever ask for.
#:
#: The question ordering in `_wanted_keys` is driven by consequence: an unsettled
#: review comes first, then an unsettled document, then whether the project
#: fits. A fact like the declared cost sits outside all three — no review turns
#: on it and no document is added or removed by it — so nothing asked for it,
#: and the PW3 worksheet came out with a hole where its only real number goes.
#:
#: Asked LAST, and only while the slot that needs it is still outstanding. A
#: builder that asks for what improves its own output before asking what
#: changes the applicant's answer has its priorities backwards.
DRAFT_INPUT_FACTS: dict[str, tuple[str, ...]] = {
    "cost_affidavit": ("estimated_cost_usd",),
    # Basement vs cellar is arithmetic on two measurements, and the answer
    # decides whether a below-grade dwelling unit is possible at all: City of
    # Yes permits a basement apartment and does not permit a cellar one. That
    # makes these the highest-value numbers in an NYC below-grade project, and
    # the cheapest possible moment to learn them is before anyone is paid to
    # draw a section.
    "cellar_basement_determination": (
        "below_grade_ceiling_height_ft",
        "below_grade_height_above_curb_ft",
    ),
    "habitability_compliance": (
        "below_grade_ceiling_height_ft",
        "is_one_or_two_family",
        "habitable_room_floor_area_sqft",
        "habitable_room_glazed_area_sqft",
        "habitable_room_openable_area_sqft",
    ),
}

#: Facts the builder computes rather than asks for. Kept as an explicit set
#: because they legitimately appear in triggers' `resolves_with` lists — they
#: DO settle those reviews — but the resolution has to come from arithmetic,
#: not from a question.
DERIVED_FACT_KEYS: frozenset[str] = frozenset({"total_gfa_sqft"})

#: Plain-English prompts for the facts the chat needs. Keyed by fact key so the
#: same wording is used whether the question comes from an unresolved trigger
#: or an unresolved slot condition.
#:
#: **These are city-neutral, and they were not.** A New York homeowner was told
#: to "search 'Austin flood pro'" for their flood zone and asked whether their
#: water bill comes from Austin Water. Four of these questions named Austin's
#: maps, thresholds and utility, and every city got them — the same leak as the
#: opening message and the intake note, in the questions themselves.
#:
#: The city-specific half now lives in `FACT_PROMPT_RIDERS`, appended per
#: jurisdiction. The base stays here and stays stable because
#: `_last_pending_key` reverse-maps a rendered message back to its fact key by
#: looking for the base text inside it.
FACT_PROMPTS: dict[str, str] = {
    "address": "What's the property address?",
    "lot_area_sqft": "How big is the lot, in square feet?",
    # Per ROOM, not per unit — BC 1205.2.1 and 1203.5.1.2.1 are ratios against
    # "the floor area of the room served". Asked about the below-grade room
    # because that is the one in question; the sheet says every other habitable
    # room gets the same test on its own numbers.
    "habitable_room_floor_area_sqft": (
        "How big is that below-grade room, in square feet? Length times width "
        "is fine."
    ),
    "habitable_room_glazed_area_sqft": (
        "Roughly how much window GLASS does that room have, in square feet? "
        "Width times height of the glazed part of each window, added up."
    ),
    # Never derived from the glazed figure. A fixed window has glass and opens
    # nothing; a double-hung opens about half. Inferring it would invent the
    # number that decides the ventilation test.
    "habitable_room_openable_area_sqft": (
        "And how much of that window area actually OPENS? A double-hung opens "
        "about half its glass; a fixed pane opens none."
    ),
    # Moves the habitable ceiling minimum by a full foot — 8 ft generally,
    # 7 ft for a habitable room in the basement of a one- or two-family
    # dwelling (BC 1208.2). Worth one question, because guessing strict fails
    # a compliant room and guessing loose passes a non-compliant one.
    "is_one_or_two_family": (
        "Is the building a one- or two-family house, or a larger multiple "
        "dwelling?"
    ),
    # Two measurements, one consequence. NYC calls a below-grade space a
    # BASEMENT when at least half its height is above curb level and a CELLAR
    # when more than half is below — and a cellar may not hold a dwelling unit.
    # Asked as a height and a portion-above rather than as "is it a basement or
    # a cellar", because the label is the thing in dispute: the checklist's own
    # note is "the drawing governs, not the label", and an applicant who
    # believes they have a basement is exactly who needs the arithmetic done.
    "below_grade_ceiling_height_ft": (
        "For the below-grade space, what is the floor-to-ceiling height in "
        "feet?"
    ),
    "below_grade_height_above_curb_ft": (
        "And how much of that height sits ABOVE curb level — measured from the "
        "curb outside to the ceiling of that space, in feet?"
    ),
    "estimated_cost_usd": (
        "Roughly what will the work cost? The contract price, or your best "
        "itemized estimate — labour and materials, not the permit fees. It "
        "goes on the cost affidavit and sets the filing fee, and it gets "
        "checked again at sign-off, so a number that matches your contract is "
        "worth more than a low one."
    ),
    "existing_gfa_sqft": (
        "How big is the house right now, in square feet? The heated, finished "
        "area — the number on your tax record or listing. A detached garage "
        "is counted separately."
    ),
    "added_gfa_sqft": "How many square feet are you adding?",
    "year_built": "What year was the house built?",
    "unit_count": "How many dwelling units will be on the lot when you're done?",
    "building_footprint_sqft": (
        "Once the addition is built, how many square feet of the lot will have "
        "building on it? Ground-floor outline only, seen from above — a "
        "two-story house counts its footprint once, and this INCLUDES the new "
        "addition, not just what is there today."
    ),
    "impervious_area_sqft": (
        "Roughly how much of the lot is hard surface, in square feet? Add up "
        "the roof footprint, driveway, walkways, patios and any shed — "
        "anything rain runs off instead of soaking through. Gravel counts; "
        "an uncovered deck with gaps usually does not."
    ),
    "trees_on_or_adjacent_site": (
        "Are there any big trees on the lot or just over the line on a "
        "neighbor's? If anything looks close to that, say yes — an arborist "
        "settles it."
    ),
    "in_historic_district": "Is the property in a historic district?",
    "in_or_near_floodplain": (
        "Is any part of the lot in a flood zone? If your lender requires flood "
        "insurance, the answer is almost certainly yes. It matters within "
        "100 ft of the boundary too, not only inside it."
    ),
    "within_100ft_of_creek": "Is there a creek or stream within 100 ft?",
    "in_wildland_urban_interface": (
        "Is the property near open wildland — greenbelt, preserve, canyon or "
        "undeveloped brush? It adds a fire review. If you are on an ordinary "
        "interior city lot "
        "with neighbors on all sides, the answer is no."
    ),
    "near_hazardous_pipeline": (
        "Is there a fuel or gas transmission pipeline near the property? Not "
        "your house's gas line — the big buried lines, usually marked by "
        "yellow or orange posts along an easement or the back of a lot. Most "
        "properties have none."
    ),
    "on_septic_system": (
        "Is the property on a septic tank rather than city sewer? If your water "
        "bill has a monthly wastewater or sewer charge on it, you are on sewer."
    ),
    "driveway_or_rowwork": (
        "Does the scope include driveway or sidewalk work in the right-of-way?"
    ),
    "storm_inlet_within_10ft": (
        "Is there a storm drain in the curb within about 10 ft of where the "
        "driveway meets the street? The metal grate or curb opening that "
        "street water runs into."
    ),
    "adds_bedroom": "Does the addition create a new bedroom?",
    "adds_bathroom": "Does it add a bathroom?",
    "adds_kitchen": "Does it add or move a kitchen?",
    "adds_plumbing": "Is any new plumbing being run?",
    "adds_electrical_work": (
        "Does the scope include electrical work, such as new wiring, lights, "
        "receptacles, a GFCI, or an exhaust fan?"
    ),
    "removes_load_bearing_wall": "Are you removing any load-bearing walls?",
    "exterior_envelope_change": (
        "Does the work touch an exterior wall — moving one, or adding, "
        "removing or resizing a window or door opening in one?"
    ),
    # The base carries no city name. The first draft ended "Austin uses one
    # permit for both", which is true, useful, and appeared in New York's,
    # San Francisco's and San José's question lists — caught by
    # `test_the_questions_never_name_another_city`. The Austin half is a rider.
    "pool_in_scope": (
        "Does this project include a pool, spa or hot tub, or is it a deck "
        "on its own?"
    ),
    # A roof is not a detail on a deck. NYC treats a roofed deck as
    # potentially an additional ROOM, which moves both the zoning arithmetic
    # and which code provisions apply — including whether there is a thermal
    # envelope to analyse at all.
    "deck_has_roof": (
        "Will the deck be covered by a roof or permanent canopy, or is it "
        "open to the sky?"
    ),
    # ── San José ADU / JADU / garage conversion ──────────────────────────
    "is_new_construction": (
        "Is this building something new from the ground up, or converting "
        "space that already exists?"
    ),
    "needs_new_address": (
        "Will the new unit need its own street address, separate from the "
        "main house?"
    ),
    "utility_capacity_upgrade": (
        "Does the water or electrical service to the property need upgrading "
        "for the new unit?"
    ),
    "on_hillside_lot": (
        "Is the lot on a hillside or a slope, rather than flat ground?"
    ),
    "adds_mechanical_work": (
        "Does the scope include heating, cooling or ventilation work — a new "
        "furnace, mini-split, or ductwork?"
    ),
    # ── San José decks ───────────────────────────────────────────────────
    #
    # Height in INCHES, because every threshold it feeds is written in inches:
    # guards above 30 inches, and California's 42-inch guard height amendment.
    # Converting to feet here would mean converting back at both call sites.
    "deck_height_above_grade_in": (
        "How high is the deck surface above the ground at its highest point, "
        "in inches? A step or two off the ground is fine to estimate."
    ),
    # ── San José electrical / solar ──────────────────────────────────────
    "proposed_service_amps": (
        "What size will the electrical service be after the work, in amps? "
        "200 and 400 are the common answers."
    ),
    "relocates_panel": (
        "Is the panel or meter moving to a different location, or staying "
        "where it is?"
    ),
    "concurrent_reroof": (
        "Is the roof being replaced at the same time as the solar work?"
    ),
    "is_grid_tied": (
        "Will the system stay connected to the utility grid, rather than "
        "running the property off-grid?"
    ),
    "deck_is_attached": (
        "Will the deck attach to the house, or stand free of it on its own "
        "posts?"
    ),
    "deck_has_stairs": (
        "Will the deck have stairs?"
    ),
    "gc_becomes_adu": (
        "Will the converted garage become a separate dwelling unit with its "
        "own kitchen and bathroom, or extra space for the main house?"
    ),
    # ── electrical service / panel upgrade ───────────────────────────────────
    #
    # The Upgrade/Repair fork. It decides whether an ESPA is required at all,
    # and it is the single most consequential question on this permit type —
    # which is why it is asked in the homeowner's terms (where the work is)
    # rather than the utility's ('Upgrade' EP versus 'Repair' EP).
    "utility_side_work": (
        "Does the work touch anything on the utility's side of the meter — "
        "the service drop or lateral, the weatherhead, the meter can, or "
        "going from overhead to underground? Swapping the breaker panel "
        "inside the house is the other case."
    ),
    "has_ev_charger": (
        "Is an EV charger part of this work, now or wired for later?"
    ),
    "has_solar_interplay": (
        "Is there solar on the property already, or planned, that feeds back "
        "into this panel?"
    ),
    "changes_exterior_finish": (
        "Will the new meter or panel change how the outside wall looks — new "
        "equipment on a finished wall, or a flush mount becoming surface "
        "mount?"
    ),
    # ── solar / storage ──────────────────────────────────────────────────────
    "has_energy_storage": (
        "Does the system include a battery — an energy storage system like a "
        "Powerwall?"
    ),
    "is_ground_mount_or_bipv": (
        "Is the array ground-mounted, or built into the roof as solar "
        "shingles? A standard rack on an existing roof is the other case."
    ),
    # City-free base, Austin detail in the rider — the second time this exact
    # leak has been caught in this file today.
    "inside_city_limits": (
        "Is the property inside the city limits, rather than in the "
        "extraterritorial jurisdiction or outside the city?"
    ),
    "total_der_capacity_kw_ac": (
        "What is the combined AC output of the system in kW — inverter "
        "kW-ac plus any battery?"
    ),
    "has_spinning_generator": (
        "Is there a generator that runs in parallel with the grid, rather "
        "than a transfer switch that takes the house off it?"
    ),
    "on_downtown_network": (
        "Does the property connect to the utility's downtown network grid? "
        "If you are not in the downtown core, the answer is no."
    ),
    "relocates_plumbing_fixtures": (
        "Is any sink, toilet, tub, shower or dishwasher moving to a new "
        "location, rather than being replaced where it already sits?"
    ),
    "does_gas_work": (
        "Does the work involve gas — a new or moved gas range, cooktop, "
        "dryer or water heater, or any change to gas piping?"
    ),
    "changes_windows_or_doors": (
        "Are any windows or exterior doors being added, removed, resized or "
        "moved?"
    ),
    "adds_second_story": "Is this a second-story addition?",
    "keeps_part_of_garage": (
        "Will any part of the existing garage remain usable as a garage or "
        "garage storage after the conversion?"
    ),
    "raises_floor": "Will the converted area get a raised or built-up floor?",
    "deck_over_conditioned_space": (
        "Is this a roof deck — built on top of heated, occupied space like a "
        "room or a finished garage? A deck on posts over open ground or over "
        "an unconditioned crawl space is not."
    ),
    "deck_has_permanent_lighting": (
        "Will the deck get permanently wired lighting — step lights, wall "
        "sconces, anything on a switch? Plug-in or solar string lights do not "
        "count."
    ),
    # ── San Francisco ───────────────────────────────────────────────────────
    #
    # Each of these asks about a FORK IN THE PROCESS rather than about the
    # building, which is unusual among these prompts and is why they are
    # worded as choices. Getting one wrong does not produce a drawing
    # correction; it produces the wrong document list.
    "sf_adu_program_is_local": (
        "Are you filing this ADU under the State program or San Francisco's "
        "own Local program? They are not two names for one thing — the Local "
        "program brings rent control through a Costa-Hawkins agreement and "
        "neighbourhood notification, and the State program exempts you from "
        "both. If nobody has told you, say so and ask Planning before the "
        "drawings are finished."
    ),
    "filed_by_agent": (
        "Will you be filing the application yourself as the owner, or is "
        "someone filing on your behalf — an architect, a contractor or a "
        "permit expediter?"
    ),
    "increases_exterior_dimensions": (
        "Will the work change the building's exterior dimensions — pushing "
        "out a wall, raising the roof, or adding anything outside the "
        "existing footprint? Work entirely inside the existing walls does "
        "not count."
    ),
    "sf_uses_site_permit": (
        "Are you filing a full building permit in one go, or taking the "
        "two-stage site permit path with the detail following as numbered "
        "addenda? Most straightforward residential projects file the full "
        "permit."
    ),
    "sf_removes_or_merges_unit": (
        "Will the work remove, merge or convert any existing dwelling unit — "
        "including an unpermitted one that is already being lived in? Say yes "
        "if you are unsure: this is the question that decides whether the "
        "project needs a Conditional Use hearing rather than a permit."
    ),
    "closes_garage_door_opening": (
        "Will the garage-door opening be removed and framed in as an exterior wall?"
    ),
    "occupied_during_construction": (
        "Will anyone live in any dwelling unit in the building while construction is underway?"
    ),
    "is_coop_or_condo": "Is this property a co-op or condominium?",
    "has_fdny_scope": (
        "Does the project include battery storage, rooftop solar, or standpipe or sprinkler work?"
    ),
    "exceeds_prescriptive_spans": (
        "Any unusually long beams or wide openings — say a header over 12 ft, "
        "or a room spanning more than about 20 ft without support? If you do "
        "not know, say so and your engineer will determine it."
    ),
}


#: How each fact reads back to a homeowner.
#:
#: The confirmation line used to be built by `f"{key.replace('_','.')} = {v}"`,
#: which put database identifiers in front of the customer: "adds bedroom =
#: True", "driveway or rowwork = False", "existing gfa sqft = 1680.0". Nobody
#: says "rowwork" — it is ROW work, right-of-way — and `= True` is not an
#: answer to a question anybody asked. The keys are for us; this table is what
#: the user hears.
#:
#: Booleans need BOTH phrasings, not a negated one. "no new bedroom" and "not
#: in the floodplain" are different shapes, and mechanically prefixing "not"
#: produces "not driveway or rowwork". Numbers carry their own unit because
#: 1,680 sq ft and 1954 and 1 unit format three different ways.
#:
#: A fact missing from this table is caught by a test, not by a fallback — the
#: fallback would just leak the identifier again, quietly, for whichever field
#: somebody adds next.
#: City-specific help appended to a question, where we can source it.
#:
#: Austin's entries are the text that used to live inside FACT_PROMPTS and be
#: shown to everybody. A city with no entry gets the neutral question and
#: nothing more — the same rule as `intake_note`: no sourced local knowledge,
#: no claim. Inventing "New York publishes this per address, search ..." for
#: three cities to keep the shape symmetrical is how a helpful sentence becomes
#: a wrong one.
FACT_PROMPT_RIDERS: dict[str, dict[str, str]] = {
    "austin": {
        "trees_on_or_adjacent_site": (
            "Austin cares about trunks 19 inches or more across, measured "
            "4.5 ft up from the ground — about 60 inches around with a tape "
            "measure at chest height."
        ),
        "in_or_near_floodplain": (
            'Austin publishes this per address — search "Austin flood pro".'
        ),
        "in_wildland_urban_interface": (
            "Austin calls this the Wildland-Urban Interface."
        ),
        "on_septic_system": (
            "In Austin the wastewater charge comes from Austin Water."
        ),
        "pool_in_scope": (
            "Austin issues one permit for pools and uncovered decks together, "
            "so the answer decides whether the pool sheets apply at all."
        ),
        "inside_city_limits": (
            "Inside Austin city limits a ground-mount or solar-shingle array "
            "takes a full Residential Plan Review; the same array in the ETJ "
            "does not."
        ),
        "on_downtown_network": (
            "Austin Energy calls this the Downtown Network."
        ),
        "utility_side_work": (
            "Austin calls the utility-side version an 'Upgrade' EP and the "
            "customer-side one a 'Repair' EP."
        ),
        "total_der_capacity_kw_ac": (
            "Austin Energy adds a transformer capacity review at 25 kW-ac "
            "combined."
        ),
    },
    "nyc": {
        # Sourced from backend/data/checklists/nyc/*.yaml — DOB is the city's
        # own floodplain administrator, which is why the question matters here.
        "in_or_near_floodplain": (
            "DOB is the city's Floodplain Administrator and Appendix G governs "
            "the work, so this decides more than a form."
        ),
    },
}


def prompt_for(jurisdiction: str, key: str) -> str:
    """
    The question for this fact, with any sourced local help appended.

    The BASE is returned unchanged when a city has no rider, and the base is
    always the leading text — `_last_pending_key` finds it by substring, so a
    rider can be added or removed without breaking the mapping from a rendered
    message back to the fact it was asking about.
    """
    base = FACT_PROMPTS.get(key, f"What is {key.replace('_', ' ')}?")
    rider = FACT_PROMPT_RIDERS.get(jurisdiction, {}).get(key)
    return f"{base} {rider}" if rider else base


def describe_assumption(key: str, value: Any) -> str:
    """
    One assumed value, in the words the chat would use.

    Generated documents printed `f"{key.replace('_','')} = {value}"`, so a
    handoff an applicant sends to their engineer read "adds plumbing = None"
    and "lot area sqft = 7800" under the heading "Built on values nobody
    stated". Raw keys and raw nulls, in a document going to somebody else.

    None is "not stated yet" — the honest phrase — rather than the word None,
    which reads as a value.
    """
    entry = FACT_READBACK.get(key) or {}
    label = entry.get("label") or key.replace("_", " ")

    if value is None:
        return f"{label} — not stated yet"
    if isinstance(value, bool):
        return entry.get("yes" if value else "no", f"{label}: {'yes' if value else 'no'}")
    if entry.get("template"):
        # `raw` is the value untouched — a year must not be thousands-grouped.
        # `value` is the grouped form, for the quantities where 40000 reading
        # as "40,000" is the whole point.
        return entry["template"].format(
            raw=value,
            value=f"{value:,.0f}" if isinstance(value, (int, float)) else value,
            s="" if str(value) == "1" else "s",
        )
    unit = entry.get("unit")
    shown = f"{value:,.0f}" if isinstance(value, (int, float)) else str(value)
    return f"{label} {shown}{' ' + unit if unit else ''}"


FACT_READBACK: dict[str, dict[str, str]] = {
    "address": {"label": "address"},
    "lot_area_sqft": {"label": "lot", "unit": "sq ft"},
    # "25 kW-ac combined output", not "total der capacity kw ac 25". The unit
    # is part of the meaning here — kW-ac is output and kWh is energy, and the
    # readback is where a misheard battery figure would be visible.
    "total_der_capacity_kw_ac": {
        "template": "{value} kW-ac combined output"
    },
    "existing_gfa_sqft": {"label": "existing house", "unit": "sq ft"},
    "added_gfa_sqft": {"label": "adding", "unit": "sq ft"},
    # Read back as prose rather than "below grade ceiling height ft 8.0". The
    # two are phrased so they make sense in the same confirmation line: "8 ft
    # floor-to-ceiling below grade, 3 ft of it above curb level".
    "below_grade_ceiling_height_ft": {
        "template": "{value} ft floor-to-ceiling below grade"
    },
    "below_grade_height_above_curb_ft": {
        "template": "{value} ft of it above curb level"
    },
    # `template` for the two numbers that are not measurements: a year must
    # not be thousands-grouped ("built 1,954") and a unit count reads as a
    # counted noun, not a labelled quantity.
    # Money, not a measurement: no unit suffix, a leading symbol instead.
    "estimated_cost_usd": {"template": "cost of work ${value}"},
    "year_built": {"template": "built {raw}"},
    "unit_count": {"template": "{raw} dwelling unit{s}"},
    # Derived, and it reaches the user: it is the largest number in the
    # envelope and it appears in the assumptions panel. Without an entry here
    # `describe_fact` falls through to its last-resort branch and renders the
    # raw key — "total gfa sqft 2300.0", trailing decimal and all.
    "total_gfa_sqft": {"label": "total floor area when finished", "unit": "sq ft"},
    "building_footprint_sqft": {
        "label": "building footprint after the addition",
        "unit": "sq ft",
    },
    "impervious_area_sqft": {"label": "impervious cover", "unit": "sq ft"},
    "trees_on_or_adjacent_site": {
        # The question is "might a protected tree be here", not "is this trunk
        # 19 inches". The prompt says so outright — "if anything looks close to
        # that, say yes; an arborist settles it" — and answering yes on a
        # guess is the intended, fail-closed behaviour: an unnecessary tree
        # survey is cheap, a felled protected tree is a stop-work order.
        #
        # The echo did not say that. A homeowner who wrote "someone guessed 22
        # inches across, but I have not measured it" was told back 'trees 19"
        # or larger on or next to the lot', which asserts the measurement they
        # had just declined to make. The fact was right and the sentence was
        # wrong, so the sentence is what changes.
        "yes": "a tree that may be protected — an arborist confirms the size",
        "no": 'no trees 19" or larger',
    },
    # A fact with no entry here echoes its raw key — "does cellar work False" —
    # which is the internal-syntax leak a tester flagged, and every new fact
    # reintroduces it unless a label lands with it.
    "is_detached": {
        "yes": "a detached, free-standing structure",
        "no": "attached to the existing house",
    },
    "is_one_or_two_family": {
        "yes": "a one- or two-family house",
        "no": "a multiple dwelling",
    },
    "habitable_room_floor_area_sqft": {"label": "that room", "unit": "sq ft"},
    "habitable_room_glazed_area_sqft": {"label": "window glass", "unit": "sq ft"},
    "habitable_room_openable_area_sqft": {"label": "openable", "unit": "sq ft"},
    "does_cellar_work": {
        # "below-grade", not "cellar". The fact key is historical; the label is
        # what the applicant reads. Someone who said "basement" and was told
        # "cellar work in scope" has been handed the CONCLUSION of the
        # basement-vs-cellar determination before it has run — and handed the
        # answer that makes their project illegal, at that. The readback must
        # name the scope without prejudging the arithmetic.
        "yes": "below-grade work in scope",
        "no": "no below-grade work",
    },
    "changes_certificate_of_occupancy": {
        "yes": "a change of use or occupancy — the CO has to change",
        "no": "no change to the Certificate of Occupancy",
    },
    "in_historic_district": {
        "yes": "in a historic district",
        "no": "not in a historic district",
    },
    "in_or_near_floodplain": {
        "yes": "in or within 100 ft of the 100-year floodplain",
        "no": "not in or near the floodplain",
    },
    "within_100ft_of_creek": {
        "yes": "a creek within 100 ft",
        "no": "no creek within 100 ft",
    },
    "in_wildland_urban_interface": {
        "yes": "in the Wildland-Urban Interface",
        "no": "not in the Wildland-Urban Interface",
    },
    "near_hazardous_pipeline": {
        "yes": "a hazardous pipeline nearby",
        "no": "no hazardous pipeline nearby",
    },
    "on_septic_system": {"yes": "on septic", "no": "on city sewer"},
    "driveway_or_rowwork": {
        "yes": "driveway or right-of-way work in scope",
        "no": "no driveway or right-of-way work",
    },
    "storm_inlet_within_10ft": {
        "yes": "a storm inlet within 10 ft of the driveway cut",
        "no": "no storm inlet within 10 ft",
    },
    "adds_bedroom": {"yes": "adding a bedroom", "no": "no new bedroom"},
    "adds_bathroom": {"yes": "adding a bathroom", "no": "no new bathroom"},
    "adds_kitchen": {
        # The fact is "adds OR MOVES a kitchen". Saying "no kitchen work" back
        # is a bigger claim than the fact holds, and a tester who wrote
        # "enlarging the existing kitchen/dining area, with no second kitchen"
        # was told the product had recorded no kitchen work at all. The answer
        # was right; the sentence describing it was not.
        "yes": "adding or moving a kitchen",
        "no": "no new or relocated kitchen",
    },
    "adds_plumbing": {"yes": "new plumbing", "no": "no new plumbing"},
    "adds_electrical_work": {
        "yes": "electrical work in scope",
        "no": "no electrical work",
    },
    "removes_load_bearing_wall": {
        "yes": "removing a load-bearing wall",
        "no": "no load-bearing walls removed",
    },
    "exterior_envelope_change": {
        "yes": "the exterior envelope is changing",
        "no": "the work stays inside the existing exterior walls",
    },
    "pool_in_scope": {
        "yes": "a pool, spa or hot tub is included",
        "no": "a deck on its own, with no pool",
    },
    "deck_has_roof": {
        "yes": "the deck will be roofed",
        "no": "an uncovered deck, open to the sky",
    },
    "is_new_construction": {
        "yes": "new construction",
        "no": "converting existing space",
    },
    "needs_new_address": {
        "yes": "the unit needs its own address",
        "no": "no separate address needed",
    },
    "utility_capacity_upgrade": {
        "yes": "a utility capacity upgrade is needed",
        "no": "existing utility capacity is enough",
    },
    "on_hillside_lot": {
        "yes": "a hillside or sloping lot",
        "no": "a flat lot",
    },
    "adds_mechanical_work": {
        "yes": "mechanical work in scope",
        "no": "no mechanical work",
    },
    "proposed_service_amps": {"template": "{value} A service"},
    "relocates_panel": {
        "yes": "the panel is moving",
        "no": "the panel stays where it is",
    },
    "concurrent_reroof": {
        "yes": "a reroof at the same time",
        "no": "no reroof",
    },
    "is_grid_tied": {
        "yes": "grid-tied",
        "no": "off-grid",
    },
    "deck_is_attached": {
        "yes": "attached to the house",
        "no": "a freestanding deck",
    },
    "deck_has_stairs": {
        "yes": "the deck has stairs",
        "no": "no stairs",
    },
    "deck_height_above_grade_in": {
        "template": "{value} in above grade"
    },
    "gc_becomes_adu": {
        "yes": "the garage becomes a separate dwelling unit",
        "no": "extra space for the main house, not a separate unit",
    },
    "utility_side_work": {
        "yes": "work on the utility side of the meter",
        "no": "customer-side work only",
    },
    "has_ev_charger": {
        "yes": "an EV charger in scope",
        "no": "no EV charger",
    },
    "has_solar_interplay": {
        "yes": "solar feeding back into this panel",
        "no": "no solar on this panel",
    },
    "changes_exterior_finish": {
        "yes": "the exterior finish changes at the equipment",
        "no": "no change to the exterior finish",
    },
    "has_energy_storage": {
        "yes": "a battery is included",
        "no": "no battery",
    },
    "is_ground_mount_or_bipv": {
        "yes": "ground-mounted or roof-integrated",
        "no": "a standard rack on an existing roof",
    },
    "inside_city_limits": {
        "yes": "inside Austin city limits",
        "no": "outside city limits or in the ETJ",
    },
    "has_spinning_generator": {
        "yes": "a grid-parallel generator",
        "no": "no grid-parallel generator",
    },
    "on_downtown_network": {
        "yes": "on the Downtown Network",
        "no": "not on the Downtown Network",
    },
    "relocates_plumbing_fixtures": {
        "yes": "plumbing fixtures moving to new locations",
        "no": "fixtures stay where they are",
    },
    "does_gas_work": {
        "yes": "gas work in scope",
        "no": "no gas work",
    },
    "changes_windows_or_doors": {
        "yes": "windows or exterior doors changing",
        "no": "windows and doors unchanged",
    },
    "adds_second_story": {
        "yes": "a second-story addition",
        "no": "no second story",
    },
    "keeps_part_of_garage": {
        "yes": "part of the garage remains garage/storage",
        "no": "the whole garage is converted",
    },
    "deck_over_conditioned_space": {
        "yes": "a roof deck over conditioned space",
        "no": "not over conditioned space",
    },
    "deck_has_permanent_lighting": {
        "yes": "permanently wired deck lighting",
        "no": "no permanently wired lighting",
    },
    "sf_adu_program_is_local": {
        "yes": "filing under San Francisco's Local ADU program",
        "no": "filing under the State ADU program",
    },
    "filed_by_agent": {
        "yes": "someone other than the owner is filing",
        "no": "the owner is filing",
    },
    "increases_exterior_dimensions": {
        "yes": "the exterior dimensions change",
        "no": "the work stays inside the existing walls",
    },
    "sf_uses_site_permit": {
        "yes": "taking the two-stage site permit path",
        "no": "filing a full building permit",
    },
    "sf_removes_or_merges_unit": {
        "yes": "an existing dwelling unit is removed, merged or converted",
        "no": "no existing dwelling unit is removed, merged or converted",
    },
    "raises_floor": {
        "yes": "a raised floor in the converted area",
        "no": "no raised floor",
    },
    "closes_garage_door_opening": {
        "yes": "the garage-door opening will be framed in",
        "no": "the garage door remains",
    },
    "occupied_during_construction": {
        "yes": "the building will remain occupied during construction",
        "no": "the building will be vacant during construction",
    },
    "is_coop_or_condo": {
        "yes": "a co-op or condominium",
        "no": "not a co-op or condominium",
    },
    "has_fdny_scope": {
        "yes": "battery, rooftop solar, standpipe, or sprinkler work in scope",
        "no": "no battery, rooftop solar, standpipe, or sprinkler work",
    },
    "exceeds_prescriptive_spans": {
        "yes": "spans outside the prescriptive IRC tables",
        "no": "spans within the prescriptive IRC tables",
    },
}

def describe_fact(key: str, value: Any) -> str:
    """
    One fact, phrased the way a person would say it.

    Falls back to a spaced key only for something genuinely unregistered, which
    a test forbids — the fallback exists so a stray fact cannot crash a reply,
    not as a supported path.
    """
    spec = FACT_READBACK.get(key)
    if spec is None:
        return f"{key.replace('_', ' ')} {value}"

    if isinstance(value, bool):
        return spec.get("yes" if value else "no", f"{key.replace('_', ' ')}")

    if isinstance(value, (int, float)):
        # 7405.0 is a lot size, not a measurement to three decimals.
        #
        # Trailing zeros stripped: a ceiling height of 7.5 ft was read back as
        # "7.50 ft", which is not how anybody says a measurement and reads as
        # machine output. 236.75 keeps both its decimals; 7.50 loses one.
        number = (
            f"{value:,.0f}"
            if float(value).is_integer()
            else f"{value:,.2f}".rstrip("0").rstrip(".")
        )
        template = spec.get("template")
        if template:
            # Same substitution vocabulary as `describe_assumption`, which
            # formats the same `FACT_READBACK` templates from a second place.
            # Two renderers for one table: adding `value` to one of them and
            # not the other is a KeyError on whichever surface you did not
            # test, which is exactly what happened.
            return template.format(
                raw=f"{value:.0f}" if float(value).is_integer() else value,
                value=number,
                s="" if abs(float(value) - 1) < 1e-9 else "s",
            )
        label = spec.get("label", key.replace("_", " "))
        unit = spec.get("unit", "")
        return f"{label} {number} {unit}".strip()

    label = spec.get("label", key.replace("_", " "))
    return f"{label} {value}".strip()



@dataclass
class ChatMessage:
    role: str  # "user" | "assistant"
    content: str
    at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def to_payload(self) -> dict[str, Any]:
        return {"role": self.role, "content": self.content, "at": self.at.isoformat()}


@dataclass
class PermitProject:
    """One permit under construction."""

    id: str
    jurisdiction: str
    permit_type: str
    facts: FactSheet = field(default_factory=FactSheet)
    slots: tuple[Slot, ...] = ()
    messages: list[ChatMessage] = field(default_factory=list)
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    #: What the owner typed, or None. See `display_name` for what gets shown.
    name: Optional[str] = None

    @classmethod
    def create(cls, jurisdiction: str, permit_type: str) -> "PermitProject":
        project = cls(
            id=uuid.uuid4().hex[:12],
            jurisdiction=jurisdiction,
            permit_type=permit_type,
        )
        project.slots = build_slots(jurisdiction, permit_type)
        # Unit count defaults to 1 and is labelled ASSUMED, not stated. The
        # difference is the highest-consequence branch in the package: it picks
        # the floor-area row in Austin (Subchapter F), decides §317 and fire
        # routing in San Francisco, and drives the unit-density review in San
        # José.
        #
        # The note said "Changes whether Subchapter F applies" — Austin's
        # McMansion ordinance, named to New York, San Francisco and San José
        # users, because this string is written once at creation and the panel
        # that shows it renders whatever is here. Kept true in every city by
        # describing the EFFECT rather than one city's rule for it.
        project.facts.set(
            "unit_count",
            1,
            Provenance.ASSUMED,
            note=(
                "Nobody has said how many dwelling units end up on the lot, so "
                "I assumed one. It changes the floor-area you are allowed and "
                "which reviews apply — correct it in the chat if it is not one."
            ),
        )
        return project

    @property
    def display_name(self) -> str:
        """
        What to call this project on a list, in three falling-back tiers.

        1. What the owner typed. Always wins.
        2. The site address — derived, never stored. A project is created
           before the address is known (it is the builder's first question), so
           writing a name at creation would either freeze "Untitled" forever or
           put a machine guess in the same column as a human's answer, where
           nothing downstream could tell them apart. Deriving on read means the
           label sharpens by itself the moment the address lands.
        3. The permit type, so a brand-new project is still distinguishable
           from another brand-new project in a different city.

        The address is used only when a HUMAN supplied it. `is_trusted` is the
        same test the reviews use — an assumed or inferred address is not
        something to title someone's project with.
        """
        typed = (self.name or "").strip()
        if typed:
            return typed

        address = self.facts.fact("address")
        if address is not None and address.is_trusted and str(address.value).strip():
            return str(address.value).strip()

        label = _type_label(self.jurisdiction, self.permit_type)
        return f"Untitled {label}" if label else "Untitled project"

    # ── Derived views ────────────────────────────────────────────────────────

    def envelope(self) -> EnvelopeResult:
        f = self.facts
        per_unit = f.get("per_unit_gfa_sqft")
        return compute_envelope(
            lot_area_sqft=f.get("lot_area_sqft"),
            existing_gfa_sqft=f.get("existing_gfa_sqft"),
            added_gfa_sqft=f.get("added_gfa_sqft"),
            unit_count=int(f.get("unit_count") or 1),
            building_footprint_sqft=f.get("building_footprint_sqft"),
            impervious_area_sqft=f.get("impervious_area_sqft"),
            per_unit_gfa_sqft=tuple(per_unit) if per_unit else None,
            jurisdiction=self.jurisdiction,
        )

    def triggers(self, *, today: Optional[date] = None) -> tuple[ReviewTrigger, ...]:
        # Passing self.jurisdiction is the whole fix. This called
        # evaluate_triggers(self.facts) and took the Austin default, so a San
        # José project reported Austin Energy and Austin Water as its reviews.
        # An unregistered city now raises instead of quietly answering as
        # Austin — see app/builder/jurisdictions.py for why that is not a
        # regression but the point.
        return evaluate_triggers(
            self.facts,
            today=today,
            jurisdiction=self.jurisdiction,
            permit_type=self.permit_type,
        )

    def refresh(self) -> None:
        """
        Recompute everything downstream of facts.

        Called after any fact write. Cheap enough to run unconditionally, which
        is worth more than the cycles: a view that is only refreshed when
        someone remembers to refresh it is a view that will be stale exactly
        when it matters.
        """
        # Total GFA is derived, and the Fire trigger reads it.
        existing = self.facts.get("existing_gfa_sqft")
        added = self.facts.get("added_gfa_sqft")
        if existing is not None and added is not None:
            source_facts = (
                self.facts.fact("existing_gfa_sqft"),
                self.facts.fact("added_gfa_sqft"),
            )
            derived_source = (
                Provenance.CALCULATED
                if all(fact is not None and fact.is_trusted for fact in source_facts)
                else Provenance.DERIVED
            )
            self.facts.set(
                "total_gfa_sqft",
                float(existing) + float(added),
                derived_source,
                note="existing + added",
            )

        triggers = self.triggers()
        trigger_required = required_document_ids(triggers)

        for slot in self.slots:
            if slot.applicability is Applicability.NOT_REQUIRED:
                continue

            # A triggered review can make an otherwise-conditional item
            # mandatory regardless of what the checklist condition says.
            if slot.id in trigger_required:
                slot.applicability = Applicability.REQUIRED
                if not slot.rationale:
                    slot.rationale = "Required by a triggered review."
                continue

            if slot.condition is None:
                continue

            # Conditions that mirror a trigger read its status directly, so
            # the rule stays stated once in the rules module.
            trigger_key = TRIGGER_CONDITION_RESOLVERS.get(slot.condition)
            if trigger_key is not None:
                trigger = next(
                    (t for t in triggers if t.key == trigger_key), None
                )
                if trigger is None or trigger.is_unknown:
                    slot.applicability = Applicability.UNRESOLVED
                    slot.rationale = (
                        f"Follows the {trigger_key} review, which is not "
                        f"settled yet."
                    )
                elif trigger.is_triggered:
                    slot.applicability = Applicability.REQUIRED
                    slot.rationale = f"The {trigger_key} review is triggered."
                else:
                    slot.applicability = Applicability.NOT_REQUIRED
                    slot.state = SlotState.NOT_APPLICABLE
                    slot.rationale = f"The {trigger_key} review does not apply."
                continue

            # Scope-dependent conditions first — they need the permit type,
            # which the facts-only resolvers never receive.
            scoped = SCOPE_CONDITION_RESOLVERS.get(slot.condition)
            if scoped is not None:
                answer = scoped(self.facts, self.permit_type)
                if answer is True:
                    slot.applicability = Applicability.REQUIRED
                    slot.rationale = f"Condition '{slot.condition}' is met."
                elif answer is False:
                    slot.applicability = Applicability.NOT_REQUIRED
                    slot.state = SlotState.NOT_APPLICABLE
                    slot.rationale = f"Condition '{slot.condition}' does not apply."
                else:
                    slot.applicability = Applicability.UNRESOLVED
                    slot.rationale = f"Condition '{slot.condition}' not yet answered."
                continue

            resolver = CONDITION_RESOLVERS.get(slot.condition)
            if resolver is None:
                # An unknown condition key stays unresolved rather than being
                # dropped. Silently discarding a requirement because we don't
                # recognise its condition is the failure mode this guards.
                slot.applicability = Applicability.UNRESOLVED
                slot.rationale = (
                    f"Condition '{slot.condition}' has no resolver — treat as open."
                )
                continue

            answer = resolver(self.facts)
            if answer is True:
                slot.applicability = Applicability.REQUIRED
                slot.rationale = f"Condition '{slot.condition}' is met."
            elif answer is False:
                slot.applicability = Applicability.NOT_REQUIRED
                slot.state = SlotState.NOT_APPLICABLE
                slot.rationale = f"Condition '{slot.condition}' does not apply."
            else:
                slot.applicability = Applicability.UNRESOLVED
                slot.rationale = f"Condition '{slot.condition}' not yet answered."

    # ── Status ───────────────────────────────────────────────────────────────

    def blocking_slots(self) -> tuple[Slot, ...]:
        return tuple(s for s in self.slots if s.blocks_submittal)

    def unresolved_slots(self) -> tuple[Slot, ...]:
        return tuple(
            s for s in self.slots if s.applicability is Applicability.UNRESOLVED
        )

    def completeness(self) -> float:
        """Share of required slots that are filled. Drafts do not count."""
        required = [
            s for s in self.slots if s.applicability is Applicability.REQUIRED
        ]
        if not required:
            return 0.0
        done = sum(1 for s in required if s.state.counts_toward_completeness)
        return done / len(required)

    def next_questions(self, limit: int = 3) -> tuple[str, ...]:
        """
        The most useful things to ask next, as rendered prompts.

        Ordered by leverage rather than by list position: facts that unlock a
        review trigger come before facts that only fill a slot condition,
        because a trigger can change the entire document set.
        """
        return tuple(prompt_for(self.jurisdiction, k) for k in self.next_question_keys(limit))

    #: Questions that cannot apply to a free-standing new building.
    #:
    #: A detached ADU has no existing walls, so "are you removing any
    #: load-bearing walls?" is a question inherited from the interior-remodel
    #: flow, and it reads as the product not having listened. The answer is
    #: definitionally no, so it is answered rather than asked — and answering it
    #: also settles the structural-calculation condition that wanted it.
    _NOT_ASKED_FOR_NEW_DETACHED = frozenset({"removes_load_bearing_wall"})

    def _is_new_detached_structure(self) -> bool:
        """Grounded in what the applicant said, not inferred from the type."""
        return self.facts.get("is_detached") is True

    def _wanted_keys(self) -> list[str]:
        """The ordering both `next_questions` and `next_question_keys` use."""
        wanted: list[str] = []

        for key in unresolved_questions(self.triggers()):
            if key not in wanted and not self.facts.known(key):
                wanted.append(key)

        # Never ask for something we compute. `total_gfa_sqft` appears in the
        # Fire trigger's `resolves_with` because it is what settles that
        # review, but it is derived from existing + added — asking the user for
        # it invites a third number that disagrees with the two we already have.
        wanted = [k for k in wanted if k not in DERIVED_FACT_KEYS]

        for slot in self.unresolved_slots():
            resolver_keys = _condition_fact_keys(slot.condition)
            for key in resolver_keys:
                if key not in wanted and not self.facts.known(key):
                    wanted.append(key)

        # Envelope inputs last — important, but they don't change *which*
        # documents are needed, only whether the project fits.
        for key in ("lot_area_sqft", "existing_gfa_sqft", "added_gfa_sqft"):
            if key not in wanted and not self.facts.known(key):
                wanted.append(key)

        # …and then what a draftable sheet needs in order to be worth drafting.
        #
        # Genuinely last. These change neither the document list nor whether
        # the project fits — they change whether a sheet the builder can
        # produce comes out filled in or with a hole in it. Asking for a cost
        # before asking the lot area would be the builder optimising for its
        # own output over the applicant's answer, and a tester has already
        # reported this flow asking questions in the wrong order once.
        for slot in self.slots:
            if slot.applicability is not Applicability.REQUIRED:
                continue
            if slot.state.counts_toward_completeness:
                continue
            for key in DRAFT_INPUT_FACTS.get(slot.id, ()):
                if key not in wanted and not self.facts.known(key):
                    wanted.append(key)

        # Applied LAST, over the whole list. Filtering only the trigger half
        # left the slot-condition loop to add it straight back, which is what
        # a detached-ADU applicant saw.
        if self._is_new_detached_structure():
            wanted = [k for k in wanted if k not in self._NOT_ASKED_FOR_NEW_DETACHED]

        return wanted

    def _pending_question(self) -> Optional[str]:
        """The prompt in the builder's most recent message, if it asked one."""
        from .conversation import _last_pending_key

        key = _last_pending_key(self)
        if key is None or self.facts.known(key):
            return None
        return prompt_for(self.jurisdiction, key)

    def next_question_keys(self, limit: int = 3) -> tuple[str, ...]:
        """
        The same ordering as `next_questions`, as fact keys.

        Callers that need to compare questions — "have I just asked this?" —
        must compare keys. Comparing rendered text worked only while a fact had
        exactly one wording, and stopped the moment prompts gained a per-city
        rider.
        """
        return tuple(self._wanted_keys()[:limit])

    def to_payload(self) -> dict[str, Any]:
        env = self.envelope()
        trigs = self.triggers()
        return {
            "id": self.id,
            "jurisdiction": self.jurisdiction,
            "permit_type": self.permit_type,
            # Both, deliberately. `name` is null until somebody types one, so
            # the rename field can show an empty box rather than pre-filling
            # itself with a derived string the user never wrote — which would
            # turn "I have not named this" into "I named it after my address"
            # the first time they saved anything else.
            "name": self.name,
            "display_name": self.display_name,
            # Labels resolved here rather than in the frontend. The builder
            # header used to read "Austin, TX · residential addition &
            # alteration · R- 434" as literal JSX for every project — the same
            # leak as the opening message, on the surface directly above it.
            # A slug-to-label map in the client is just that hardcoding with
            # more steps, and it goes stale the first time a city is added.
            # Null for three of the four cities. The panel that shows this
            # rendered Austin's intake policy for every project everywhere.
            # The question the CHAT actually asked last.
            #
            # The rail showed `next_questions[0]` — the highest-leverage
            # outstanding fact — while the chat asked a DEDUPLICATED question,
            # skipping anything it had just asked. Two selection rules over the
            # same list, so they disagreed whenever the top question had gone
            # unanswered, and a tester read that as the panel being stale.
            #
            # Reading it back off the transcript makes them agree by
            # construction rather than by both being careful.
            "pending_question": self._pending_question(),
            "intake_note": intake_note(self.jurisdiction),
            "jurisdiction_label": _city_label(self.jurisdiction),
            "permit_type_label": (
                _type_label(self.jurisdiction, self.permit_type) or self.permit_type
            ),
            "created_at": self.created_at.isoformat(),
            "checklist_source": checklist_provenance(
                self.jurisdiction, self.permit_type
            ),
            "completeness": self.completeness(),
            "facts": self.facts.to_payload(),
            "unconfirmed_facts": [
                {
                    "key": f.key,
                    "value": f.value,
                    "source": f.source,
                    "note": f.note,
                    # The panel rendered `key.replace('_', ' ') + " = " + value`,
                    # so it showed "unit count = 1" — a variable dump in the
                    # one place the user is being asked to check our work.
                    # `describe_fact` is the same phrasing the chat reads back,
                    # so the two halves of the product now say it identically.
                    "reading": describe_fact(f.key, f.value),
                }
                for f in self.facts.untrusted()
            ],
            "slots": [s.to_payload() for s in self.slots],
            "triggers": [
                {
                    "key": t.key,
                    "name": t.name,
                    "status": t.status,
                    "reason": t.reason,
                    "resolves_with": list(t.resolves_with),
                }
                for t in trigs
            ],
            "envelope": {
                "blocked": env.blocked,
                "missing_inputs": list(env.missing_inputs),
                "lot_area_sqft": env.lot_area_sqft,
                "unit_count": env.unit_count,
                "subchapter_f_applies": env.subchapter_f_applies,
                "far_percent": env.far_percent,
                "far_percent_per_unit": list(env.far_percent_per_unit),
                "gfa_allowance_sqft": env.gfa_allowance_sqft,
                "clears": env.clears,
                "checks": [
                    {
                        "name": c.name,
                        "proposed": c.proposed,
                        "limit": c.limit,
                        "unit": c.unit,
                        "passes": c.passes,
                        "note": c.note,
                        "headroom": c.headroom,
                    }
                    for c in env.checks
                ],
                "warnings": list(env.warnings),
            },
            "next_questions": list(self.next_questions()),
            "messages": [m.to_payload() for m in self.messages],
        }


def _condition_fact_keys(condition: Optional[str]) -> tuple[str, ...]:
    """Which facts would settle a given checklist condition."""
    return {
        "add_structural_calcs_required": (
            "removes_load_bearing_wall",
            "adds_second_story",
            "exceeds_prescriptive_spans",
        ),
        "atx_structure_45_years_or_older": ("year_built", "in_historic_district"),
        "atx_exterior_envelope_change": ("added_gfa_sqft",),
        "add_new_bedroom": ("adds_bedroom",),
        "add_new_plumbing": ("adds_plumbing", "adds_bathroom", "adds_kitchen"),
        "gc_has_bedroom": ("adds_bedroom",),
        "gc_new_plumbing": ("adds_plumbing", "adds_bathroom", "adds_kitchen"),
        "gc_structural_modifications": (
            "removes_load_bearing_wall",
            "raises_floor",
        ),
        "gc_fire_separation_required": ("keeps_part_of_garage",),
        "gc_garage_door_infill_required": ("closes_garage_door_opening",),
        "gc_partial_garage_remains": ("keeps_part_of_garage",),
        "sf_historic_resource": ("in_historic_district",),
        "sf_adu_local_program": ("sf_adu_program_is_local",),
        "sf_agent_filed": ("filed_by_agent",),
        "sf_site_permit_path": ("sf_uses_site_permit",),
        "sf_unit_loss_scope": ("sf_removes_or_merges_unit",),
        # Both, and in this order: the exterior question applies to every
        # permit type, the program question only to an ADU. Asking the
        # program first on an addition would be asking about a fork that
        # project is not standing at.
        "sf_section_311_exposure": (
            "increases_exterior_dimensions",
            "sf_adu_program_is_local",
        ),
        "nyc_asbestos_investigation_required": ("year_built",),
        "nyc_landmark_or_historic": ("in_historic_district",),
        "nyc_plumbing_scope": (
            "adds_plumbing",
            "adds_bathroom",
            "adds_kitchen",
        ),
        "nyc_electrical_scope": (
            "adds_electrical_work",
            "adds_bathroom",
            "adds_kitchen",
        ),
        "nyc_occupied_during_construction": ("occupied_during_construction",),
        "nyc_coop_or_condo": ("is_coop_or_condo",),
        "nyc_flood_zone": ("in_or_near_floodplain",),
        # Austin interior remodel. Without these the conditions resolve but
        # the chat never asks what would resolve them, so every conditional
        # sheet on the kitchen/bath checklist sits open forever.
        "structural_modifications": ("removes_load_bearing_wall",),
        "kb_fixture_relocation": (
            "relocates_plumbing_fixtures",
            "adds_bathroom",
            "adds_kitchen",
        ),
        "kb_gas_work": ("does_gas_work",),
        "kb_window_door_change": ("changes_windows_or_doors",),
        "atx_trade_permits_required": (
            "adds_electrical_work",
            "adds_plumbing",
            "does_gas_work",
            "relocates_plumbing_fixtures",
        ),
        # Austin pool / uncovered deck.
        "atx_pool_in_scope": ("pool_in_scope",),
        "deck_pool_spa": ("pool_in_scope",),
        "nyc_ess_present": ("has_energy_storage",),
        "ep_relocation": ("relocates_panel",),
        "ep_plan_review_required": (
            "proposed_service_amps",
            "relocates_panel",
            "changes_exterior_finish",
            "utility_side_work",
        ),
        "ep_load_calc_required": (
            "proposed_service_amps",
            "has_ev_charger",
            "has_solar_interplay",
        ),
        "includes_battery_storage": ("has_energy_storage",),
        "ground_mount_installation": ("is_ground_mount_or_bipv",),
        "retrofit_existing_roof": ("is_ground_mount_or_bipv",),
        "concurrent_reroof": ("concurrent_reroof",),
        "grid_tied_system": ("is_grid_tied",),
        "deck_has_stairs": ("deck_has_stairs",),
        "deck_attached_to_dwelling": ("deck_is_attached",),
        "deck_guards_required": ("deck_height_above_grade_in",),
        "deck_elevated": ("deck_height_above_grade_in", "deck_has_stairs"),
        "deck_energy_scope": (
            "deck_over_conditioned_space",
            "deck_has_permanent_lighting",
        ),
        "deck_needs_engineering": (
            "deck_height_above_grade_in",
            "pool_in_scope",
        ),
        "deck_wui_zone": ("in_wildland_urban_interface",),
        "atx_protected_tree_present": ("trees_on_or_adjacent_site",),
        "atx_subject_to_subchapter_f": ("unit_count",),
        # Austin electrical service / panel upgrade.
        "atx_utility_side_work": ("utility_side_work",),
        "ep_ev_charger": ("has_ev_charger",),
        "ep_solar_interplay": ("has_solar_interplay",),
        "ep_exterior_finish_change": ("changes_exterior_finish",),
        # Austin solar / storage.
        "atx_ess_present": ("has_energy_storage",),
        "atx_requires_building_permit": (
            "is_ground_mount_or_bipv",
            "inside_city_limits",
        ),
        "atx_transformer_capacity_review": (
            "total_der_capacity_kw_ac",
            "on_downtown_network",
            "has_spinning_generator",
        ),
    }.get(condition or "", ())
