"""
Gated drafting — the builder proposes, a human disposes.

The product idea this serves: put in an address, describe the change, and get
most of a permit packet back in minutes. The danger it has to survive: a
generated sheet that looks finished is more dangerous than no sheet at all,
because it will be submitted. So every draft here is a *proposal* that a person
has to accept by name, and the sheets that legally require a seal are refused
outright rather than drafted badly.

Three rules, all enforced in code rather than in prose:

  1. **Only some slots are draftable, and the list is short.** A slot outside
     `CAPABILITIES` cannot be drafted at all — `draft_slot` raises. The
     temptation is to widen this because a model can emit *something* for any
     sheet; a foundation plan that is not sealed by an engineer is not a
     foundation plan, it is a liability with linework.

  2. **A draft never counts as done.** It lands in `SlotState.DRAFTED`, which
     `counts_toward_completeness` already excludes. Only `accept_draft` moves it
     to CONFIRMED, and that requires a named human. "The builder wrote something
     plausible" and "this packet is ready" are different claims.

  3. **A refusal names who *can* produce the sheet.** This is the half that
     turns a limitation into help. "We can't draw your foundation plan" is
     useless; "this needs a Texas licensed PE's seal, and here is exactly what
     they need from you" is the handoff. `handoff.py` renders that list as the
     file you send them.

Assumptions are tracked per draft and surfaced, because a draft built on a lot
area nobody measured is a different object from one built on a survey — and the
whole failure mode of this feature is a number that looks authoritative because
it is typeset.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from enum import Enum
from functools import partial
from typing import Any, Callable, Optional

from .envelope import compute_envelope
from .facts import Provenance
from .project import PermitProject, describe_assumption
from .slots import Applicability, Slot, SlotState


class Producer(str, Enum):
    """Who can actually produce a sheet the builder will not draft."""

    BUILDER = "builder"                  # we can draft it
    DESIGNER = "designer"                # architect / residential designer
    ENGINEER = "engineer"                # licensed PE/RA for that state, sealed
    SURVEYOR = "surveyor"                # licensed surveyor
    ARBORIST = "arborist"                # certified arborist / tree survey
    TRADE = "trade"                      # licensed electrician / plumber / HVAC
    APPLICANT = "applicant"              # the owner, from records they hold
    AUTHORITY = "authority"              # a determination only the city can make
    #: Nobody has said who produces this sheet.
    #:
    #: `CAPABILITIES` is keyed by SLOT ID, and slot ids come from each city's
    #: own checklist — so outside Austin almost nothing matched. New York: 0 of
    #: 14. San Francisco: 1 of 14. `handoff_items` skipped every unmatched slot,
    #: returned an empty list, and the handoff PDF told the applicant's engineer
    #: "Nothing outstanding — every required item is accounted for" on a packet
    #: missing nine documents.
    #:
    #: Unknown is not absent. A sheet nobody has classified still has to be
    #: produced by somebody, and saying so is the only honest option.
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class DraftCapability:
    """
    Whether the builder drafts a given slot, and what it takes if not.

    `needs_from_you` is deliberately concrete. A designer who receives "we need
    your floor plans" has learned nothing; one who receives "measured as-builts
    at 1/4 inch scale with ceiling heights and window sizes" can quote the job.
    """

    slot_id: str
    producer: Producer
    #: Why the builder does or does not draft this.
    rationale: str
    #: What the outside party needs in order to produce it.
    needs_from_you: tuple[str, ...] = ()
    #: True when the finished sheet legally requires a professional seal.
    requires_seal: bool = False
    #: True when accepting our draft actually SATISFIES the requirement.
    #:
    #: Not everything we can draft is the deliverable. The site plan is drafted
    #: as an explicit schematic — this file's own rationale for it says "a base
    #: to redline, not a survey ... boundary positions come from a survey or
    #: plat, never from us" — and accepting it still marked the requirement
    #: complete, removed it from the handoff and advanced the progress bar. The
    #: rationale and the behaviour disagreed, and the behaviour was the one the
    #: applicant saw.
    #:
    #: False means the draft is real work and worth accepting — it gives the
    #: designer something to redline — but the requirement stays open.
    satisfies_requirement: bool = True

    @property
    def draftable(self) -> bool:
        return self.producer is Producer.BUILDER


#: CRC R314 / R315, written once and pointed at by two slot ids.
#:
#: The addition checklist calls it `smoke_co_note` and the garage checklist
#: `smoke_co_alarm_notes`. Same requirement, and their display names differ
#: just enough that `test_one_display_name_means_one_slot_id` does not catch
#: it. Rewriting live scanner data to tidy the builder would be a fix in the
#: wrong layer, so the knowledge lives in one place and both ids share it.
_SMOKE_CO_CAPABILITY = DraftCapability(
    slot_id="smoke_co_note",
    producer=Producer.DESIGNER,
    rationale=(
        "Alarm locations belong on the coordinated floor plan: smoke alarms "
        "in each sleeping room, outside each sleeping area and on every "
        "storey; CO alarms outside sleeping areas. The trap is scope — CRC "
        "R314.2.2 and R315.2.2 bring the ENTIRE dwelling up to current "
        "placement rules, not just the rooms being touched."
    ),
    needs_from_you=(
        "A floor plan of the whole house, including rooms outside the work area",
        "Existing alarm locations and whether they are hardwired",
    ),
)


# ── What we draft, and what we refuse ────────────────────────────────────────
#
# Keyed by checklist slot id. Every slot in the Austin addition checklist is
# listed, including the ones we refuse — an unlisted slot is an oversight, and
# `test_every_addition_slot_has_a_capability` fails on it rather than letting it
# silently become undraftable-by-omission.

CAPABILITIES: dict[str, DraftCapability] = {
    # ── Draftable: data, arithmetic, and schedules derived from stated facts ──
    "permit_application": DraftCapability(
        slot_id="permit_application",
        producer=Producer.BUILDER,
        rationale=(
            "A form. Every field is a project fact you have already stated, so "
            "drafting it is transcription rather than authorship."
        ),
    ),
    "zoning_tabulations": DraftCapability(
        slot_id="zoning_tabulations",
        producer=Producer.BUILDER,
        rationale=(
            "Arithmetic against published limits. The math is the same math "
            "Zoning will redo from your site plan, so there is no judgement to "
            "borrow — only a chance to get it right before they do."
        ),
    ),
    "egress_window_schedule": DraftCapability(
        slot_id="egress_window_schedule",
        producer=Producer.BUILDER,
        rationale=(
            "A table computed from window sizes you supply, checked against "
            "the 2024 IRC R310 minimums."
        ),
    ),
    "energy_compliance_iecc": DraftCapability(
        slot_id="energy_compliance_iecc",
        producer=Producer.BUILDER,
        rationale=(
            "The prescriptive path is a lookup table for Climate Zone 2A. This "
            "drafts the assembly schedule; a performance-path project needs "
            "modelling software instead."
        ),
    ),
    "site_plot_plan": DraftCapability(
        slot_id="site_plot_plan",
        producer=Producer.BUILDER,
        rationale=(
            "Drafted as a SCHEMATIC only, from dimensions you state — a base to "
            "redline, not a survey. Austin requires a to-scale plot plan, and "
            "boundary positions come from a survey or plat, never from us."
        ),
        satisfies_requirement=False,
    ),

    # ── Refused: needs field measurement, a seal, or an outside determination ─
    "floor_plan_existing_conditions": DraftCapability(
        slot_id="floor_plan_existing_conditions",
        producer=Producer.DESIGNER,
        rationale=(
            "Existing conditions have to be measured. Nothing in a chat "
            "transcript tells anyone where the walls actually are."
        ),
        needs_from_you=(
            "Field-measured as-builts of the affected area",
            "Ceiling heights, window and door sizes",
            "Which walls are being removed, and whether any are load-bearing",
        ),
    ),
    "floor_plan_proposed": DraftCapability(
        slot_id="floor_plan_proposed",
        producer=Producer.DESIGNER,
        rationale=(
            "The proposed plan is the design. Drafting it would be inventing "
            "your project rather than documenting it."
        ),
        needs_from_you=(
            "Room layout and uses for the new area",
            "Door and window schedule",
            "Smoke and CO alarm locations",
            "Plumbing fixture locations",
        ),
    ),
    "exterior_elevations": DraftCapability(
        slot_id="exterior_elevations",
        producer=Producer.DESIGNER,
        rationale=(
            "Elevations are what Zoning uses to check the Subchapter F tent "
            "envelope, and they depend on measured existing grade."
        ),
        needs_from_you=(
            "Existing and proposed grade at each elevation",
            "Overall height above average natural grade",
            "Finish materials",
        ),
    ),
    "foundation_plan": DraftCapability(
        slot_id="foundation_plan",
        producer=Producer.ENGINEER,
        rationale=(
            "Requires a Texas licensed professional engineer's seal, including "
            "the connection detail between the new and existing foundation."
        ),
        needs_from_you=(
            "Soil report or the geotechnical assumptions to design against",
            "Existing foundation type (slab / pier and beam) and condition",
            "The proposed footprint and loads",
        ),
        requires_seal=True,
    ),
    "framing_wind_bracing": DraftCapability(
        slot_id="framing_wind_bracing",
        producer=Producer.ENGINEER,
        rationale=(
            "Austin's governing lateral case is WIND, not seismic. Braced-wall "
            "design inside the prescriptive IRC tables can come from a designer; "
            "anything outside them needs a sealed design."
        ),
        needs_from_you=(
            "Roof and floor framing layout",
            "Braced wall line locations",
            "Any spans or openings outside the prescriptive IRC tables",
        ),
        requires_seal=True,
    ),
    "structural_calculations": DraftCapability(
        slot_id="structural_calculations",
        producer=Producer.ENGINEER,
        rationale=(
            "Sealed calculations, or Austin's Structural Verification Report "
            "alternative on qualifying projects."
        ),
        needs_from_you=(
            "Framing layout and member sizes being proposed",
            "Loads and spans outside the prescriptive tables",
        ),
        requires_seal=True,
    ),
    "tree_survey_protection": DraftCapability(
        slot_id="tree_survey_protection",
        producer=Producer.ARBORIST,
        rationale=(
            "Requires a field survey. Trunk diameter is measured at 4.5 ft above "
            "grade and decides whether a tree is Protected (19\") or Heritage "
            "(24\" of a listed species) — that is a measurement, not an estimate."
        ),
        needs_from_you=(
            "Location, species and trunk diameter of every tree on or adjacent "
            "to the lot",
            "Critical root zones drawn on the plan",
            "Protective fencing SHOWN on the tree plan, not just noted",
        ),
    ),
    "austin_energy_service_application": DraftCapability(
        slot_id="austin_energy_service_application",
        producer=Producer.APPLICANT,
        rationale=(
            "Filed through Austin Energy's own portal against your service "
            "account. Austin Energy is a city department, so this review sits "
            "inside the permit path and will hold the permit if unresolved."
        ),
        needs_from_you=(
            "Austin Energy service account number",
            "Existing service size and meter location",
            "Whether the service size is changing",
        ),
    ),
    "historic_review_documentation": DraftCapability(
        slot_id="historic_review_documentation",
        producer=Producer.APPLICANT,
        rationale=(
            "Needs records research and photographs. Austin routes to Historic "
            "Preservation at 45 years, which captures much of the urban core."
        ),
        needs_from_you=(
            "Documented year of construction",
            "Photographs of all four elevations",
            "Any prior historic determination for the address",
        ),
    ),
    "floodplain_erosion_documentation": DraftCapability(
        slot_id="floodplain_erosion_documentation",
        producer=Producer.AUTHORITY,
        rationale=(
            "Floodplain and Erosion Hazard Zone status is a determination from "
            "city mapping, not something to infer from the look of the lot. "
            "Austin's creek network reaches parcels that appear nowhere near "
            "water."
        ),
        needs_from_you=(
            "FEMA FIRM panel number and effective date",
            "Distance to the nearest creek or stream centerline",
            "A floodplain determination from the city if either is close",
        ),
    ),
    "mep_plans": DraftCapability(
        slot_id="mep_plans",
        producer=Producer.TRADE,
        rationale=(
            "Trade design under the 2023 NEC and 2024 UPC/UMC, by the licensed "
            "trades who will pull the permits."
        ),
        needs_from_you=(
            "Panel schedule and load calculation",
            "Fixture and DWV layout for added plumbing",
            "Equipment sizing for added conditioned space",
        ),
    ),
    # ── Austin garage-conversion sheets ──────────────────────────────────────
    "electrical_plan": DraftCapability(
        slot_id="electrical_plan",
        producer=Producer.TRADE,
        rationale="The electrician owns circuiting, load calculations and the panel schedule.",
        needs_from_you=("Existing panel rating", "Proposed receptacles, lights and equipment"),
    ),
    "plumbing_plan": DraftCapability(
        slot_id="plumbing_plan",
        producer=Producer.TRADE,
        rationale="The licensed plumber owns the fixture, supply, waste and vent layout.",
        needs_from_you=("Fixture locations", "Existing water, waste and vent tie-in locations"),
    ),
    # ── Austin interior remodel (kitchen / bath) ─────────────────────────────
    #
    # `electrical_plan` and `plumbing_plan` above are shared with the garage
    # conversion. These five were the rest of `interior_remodel_checklist.yaml`
    # and had no entry at all, which is what kept the two remodel types out of
    # the builder: undraftable by omission rather than by decision.
    "trade_permit_declaration": DraftCapability(
        slot_id="trade_permit_declaration",
        producer=Producer.BUILDER,
        rationale=(
            "Which trades are in scope is a question the chat already asks, "
            "and Austin only issues the trade permits alongside the building "
            "permit when the application declares them."
        ),
        satisfies_requirement=True,
    ),
    "scope_of_work": DraftCapability(
        slot_id="scope_of_work",
        producer=Producer.BUILDER,
        rationale=(
            "A narrative assembled from stated facts. This is the one sheet "
            "here that is pure transcription, so drafting it invents nothing."
        ),
        satisfies_requirement=True,
    ),
    "mechanical_plan": DraftCapability(
        slot_id="mechanical_plan",
        producer=Producer.TRADE,
        rationale=(
            "The mechanical contractor owns ventilation rates, duct routing "
            "and equipment sizing under the 2024 UMC."
        ),
        needs_from_you=(
            "Room volumes and existing exhaust routing",
            "Whether any conditioned-air distribution is being altered",
        ),
    ),
    "structural_details": DraftCapability(
        slot_id="structural_details",
        producer=Producer.ENGINEER,
        rationale=(
            "Removing a bearing wall means a header, its bearing and the load "
            "path below it. A detail that is not sealed is not a detail."
        ),
        needs_from_you=(
            "Span of the opening and what bears on the wall above",
            "What is under the bearing points, down to the foundation",
        ),
        requires_seal=True,
    ),
    "gas_piping": DraftCapability(
        slot_id="gas_piping",
        producer=Producer.TRADE,
        rationale=(
            "The licensed plumber sizes gas piping and produces the isometric."
        ),
        needs_from_you=(
            "Appliance BTU ratings and their locations",
            "Meter location and existing pipe sizes",
        ),
    ),
    # ── San José ────────────────────────────────────────────────────────────
    #
    # Two things about this city's ids are worth knowing before reading these.
    #
    # `site_plan` is ONE id serving four different content requirements — the
    # ADU footprint, the deck footprint, the panel location, the PV equipment
    # layout — because each checklist names its own version the same thing.
    # A registry keyed by bare slot id can only give one answer, and that is
    # fine HERE: who draws it and what they need from you is identical across
    # all four. What differs is the content, which each checklist states in
    # its own description. It would not be fine for a capability that has to
    # say something type-specific.
    #
    # `smoke_co_note` and `smoke_co_alarm_notes` are the same requirement
    # under two ids — CRC R314/R315, in the addition and garage checklists
    # respectively. Their display names differ just enough that the
    # same-name guard does not catch it. Rather than rewrite live scanner
    # data to tidy the builder, the text is written once below and both ids
    # point at it.
    "site_plan": DraftCapability(
        slot_id="site_plan",
        producer=Producer.DESIGNER,
        rationale=(
            "A dimensioned site plan with property lines, existing "
            "structures, the proposed footprint, labelled setbacks, a north "
            "arrow and a scale. What it must SHOW differs by permit type — "
            "an ADU footprint, a deck, a panel location, a PV array — but it "
            "is the same drawing discipline and the same measurements every "
            "time. Boundary positions come from a survey or plat, never from "
            "us."
        ),
        needs_from_you=(
            "Lot dimensions and the location of every existing structure",
            "Where the new work sits, and its distance to each property line",
        ),
    ),
    "site_plan_setbacks": DraftCapability(
        slot_id="site_plan_setbacks",
        producer=Producer.DESIGNER,
        rationale=(
            "The addition checklist's name for the same drawing, with lot "
            "coverage called out alongside the setbacks."
        ),
        needs_from_you=(
            "Lot area and the existing building footprint",
            "Distance from the addition to each property line",
        ),
    ),
    "building_elevations": DraftCapability(
        slot_id="building_elevations",
        producer=Producer.DESIGNER,
        rationale=(
            "Exterior elevations with heights, finishes and openings. "
            "Measured off the design, not derived from facts."
        ),
        needs_from_you=("Existing grade and finished floor heights",),
    ),
    "cross_section": DraftCapability(
        slot_id="cross_section",
        producer=Producer.DESIGNER,
        rationale=(
            "A cut through the building showing floor-to-ceiling heights, "
            "framing depths and the roof assembly."
        ),
        needs_from_you=("Ceiling heights and the roof pitch",),
    ),
    "framing_plan": DraftCapability(
        slot_id="framing_plan",
        producer=Producer.ENGINEER,
        rationale=(
            "Roof and floor framing with member sizes, spans and connections. "
            "San José is in Seismic Design Category D2, so a complete lateral "
            "load path and positive connections into the existing structure "
            "are part of the drawing rather than an add-on."
        ),
        needs_from_you=(
            "Existing framing: member size, span and spacing",
            "Span of the new framing and what bears on it",
        ),
        requires_seal=True,
    ),
    "structural_sheets": DraftCapability(
        slot_id="structural_sheets",
        producer=Producer.ENGINEER,
        rationale=(
            "Foundation and framing sheets for the unit. Seismic Design "
            "Category D2 again: the lateral system is designed, not selected "
            "from a table."
        ),
        needs_from_you=("Soil bearing basis, and the foundation type intended",),
        requires_seal=True,
    ),
    "structural_calcs": DraftCapability(
        slot_id="structural_calcs",
        producer=Producer.ENGINEER,
        rationale=(
            "Engineered calculations with lateral analysis, shear wall design "
            "and holdown hardware. Deliberately NOT unified with Austin's "
            "`structural_calculations`: only one of the two is in "
            "PLAN_SHEET_TYPE_MAP, because Austin's is a sealed document and "
            "San José's bundles drawn details."
        ),
        needs_from_you=(
            "Openings being created or enlarged, and what bears above them",
            "Whether a raised floor or new opening changes the shear walls",
        ),
        requires_seal=True,
    ),
    "geotech_report": DraftCapability(
        slot_id="geotech_report",
        producer=Producer.ENGINEER,
        rationale=(
            "A soils investigation by a geotechnical engineer, required on "
            "hillside lots and where soil conditions are in question. Field "
            "work — borings and lab testing — not a desk exercise."
        ),
        needs_from_you=("Site access for the drilling rig",),
        requires_seal=True,
    ),
    "mep_sheets": DraftCapability(
        slot_id="mep_sheets",
        producer=Producer.TRADE,
        rationale=(
            "Mechanical, electrical and plumbing sheets, each owned by its "
            "own licensed trade under the 2025 California codes as San José "
            "amends them in SJMC Title 24."
        ),
        needs_from_you=(
            "Existing service size and panel location",
            "Where water, waste and vent tie in",
        ),
    ),
    "mechanical_heating_plan": DraftCapability(
        slot_id="mechanical_heating_plan",
        producer=Producer.TRADE,
        rationale=(
            "Heating and ventilation for the converted space. CRC requires "
            "habitable rooms to hold 68°F, which is what makes this a sheet "
            "rather than a note."
        ),
        needs_from_you=("Existing heating system and its capacity",),
    ),
    "fire_separation_docs": DraftCapability(
        slot_id="fire_separation_docs",
        producer=Producer.DESIGNER,
        rationale=(
            "The rated assembly between the dwelling and what it adjoins — "
            "CRC R302.6 for a garage, and the dwelling-unit separation where "
            "an ADU attaches. A listed assembly with its number, not a "
            "description of one."
        ),
        needs_from_you=(
            "Which walls and ceilings form the separation",
            "Existing construction on both sides of it",
        ),
    ),
    "fire_sprinkler_plan": DraftCapability(
        slot_id="fire_sprinkler_plan",
        producer=Producer.TRADE,
        rationale=(
            "An NFPA 13D system designed by a licensed fire-protection "
            "contractor. Past 3,600 sq ft of total floor area San José "
            "requires the ENTIRE house protected — existing plus new — not "
            "just the addition, which is the part that surprises people."
        ),
        needs_from_you=(
            "Water service size and static pressure at the meter",
            "A floor plan of the whole house, not only the addition",
        ),
    ),
    "parking_replacement_plan": DraftCapability(
        slot_id="parking_replacement_plan",
        producer=Producer.DESIGNER,
        rationale=(
            "Where the displaced covered parking goes. San José is the only "
            "one of the four cities that still requires replacement parking "
            "on a NON-ADU garage conversion (Title 20 Ch. 20.90) — state ADU "
            "law exempts the ADU case, which is why this turns on what the "
            "garage becomes."
        ),
        needs_from_you=(
            "Where the replacement space will sit, with its dimensions",
            "Driveway width and access to it",
        ),
    ),
    "title24_energy": DraftCapability(
        slot_id="title24_energy",
        producer=Producer.ENGINEER,
        rationale=(
            "A registered CF1R compliance report from state-approved "
            "software such as EnergyPro, produced by an energy consultant. "
            "The registration is the document — an unregistered printout of "
            "the same numbers is not accepted."
        ),
        needs_from_you=(
            "Proposed assemblies, window products and equipment efficiencies",
            "Conditioned floor area being added or altered",
        ),
    ),
    "calgreen_checklist": DraftCapability(
        slot_id="calgreen_checklist",
        producer=Producer.DESIGNER,
        rationale=(
            "The CALGreen (Title 24 Part 11) residential checklist, completed "
            "against the drawings. It also carries the SB 407 obligation to "
            "bring noncompliant plumbing fixtures elsewhere in the house up "
            "to standard before the permit finals — a whole-house duty "
            "attached to a partial-house project."
        ),
        needs_from_you=(
            "Existing fixture types throughout the house, not just the work area",
        ),
    ),
    "adu_universal_checklist": DraftCapability(
        slot_id="adu_universal_checklist",
        producer=Producer.APPLICANT,
        rationale=(
            "San José's own ADU submittal checklist. You confirm each item "
            "and sign it; the city treats it as your statement that the "
            "package is complete, which is not something anyone can assert "
            "on your behalf."
        ),
        needs_from_you=("A complete package to check it against",),
    ),
    "adu_forms": DraftCapability(
        slot_id="adu_forms",
        producer=Producer.APPLICANT,
        rationale=(
            "The garage-conversion checklist bundles what the ADU checklist "
            "splits: the Universal Checklist and the Form 312 owner "
            "declaration as one item. Same two documents, one id — which is "
            "why converting a garage to an ADU and building one from scratch "
            "read differently in the packet."
        ),
        needs_from_you=("A signed Form 312 and the completed checklist",),
    ),
    "adu_building_plan_requirements": DraftCapability(
        slot_id="adu_building_plan_requirements",
        producer=Producer.DESIGNER,
        rationale=(
            "San José's worksheet confirming the plan set carries everything "
            "the ADU review expects. Answered against the drawings, so it "
            "follows them rather than leading."
        ),
        needs_from_you=("The plan set it is being checked against",),
    ),
    "property_owner_declaration": DraftCapability(
        slot_id="property_owner_declaration",
        producer=Producer.APPLICANT,
        rationale=(
            "Form 312 — the owner certifies they occupy or will occupy the "
            "property. A sworn statement by the owner, which nobody else can "
            "make and no draft can stand in for."
        ),
        needs_from_you=("The owner's signature, and occupancy intent",),
    ),
    "property_owner_acknowledgement": DraftCapability(
        slot_id="property_owner_acknowledgement",
        producer=Producer.APPLICANT,
        rationale=(
            "Signed authorisation from the property owner for the work, with "
            "the owner-builder declaration where that applies. On some intake "
            "workflows the permit-application signature satisfies it; on "
            "others it is a separate page."
        ),
        needs_from_you=("The owner's signature, dated",),
    ),
    "jadu_deed_restriction": DraftCapability(
        slot_id="jadu_deed_restriction",
        producer=Producer.APPLICANT,
        rationale=(
            "Form 313, recorded against the title. A JADU carries an "
            "owner-occupancy restriction that runs with the land, so this is "
            "a recorded legal instrument rather than a submittal document — "
            "it outlives the permit."
        ),
        needs_from_you=(
            "The owner's signature before a notary",
            "Recording with the County Recorder",
        ),
    ),
    "address_assignment_request": DraftCapability(
        slot_id="address_assignment_request",
        producer=Producer.AUTHORITY,
        rationale=(
            "Form 302. You ask; the city assigns. A new unit needs its own "
            "address before utilities can be metered to it, and the number "
            "is the city's to issue."
        ),
        needs_from_you=("The site plan showing where the new unit sits",),
    ),
    "water_flow_letter": DraftCapability(
        slot_id="water_flow_letter",
        producer=Producer.AUTHORITY,
        rationale=(
            "The water or sewer purveyor states whether existing capacity "
            "serves the new unit. Their letter is the document; a project "
            "cannot assert its own capacity."
        ),
        needs_from_you=(
            "The service address and the number of units after the work",
        ),
    ),
    "sfhp_planning_approval": DraftCapability(
        slot_id="sfhp_planning_approval",
        producer=Producer.AUTHORITY,
        rationale=(
            "The Single-Family House Permit is San José's discretionary "
            "fork, and the review with no analog in the other three cities. "
            "Planning's approval is the document, and a project that needs "
            "one stops being a building-permit project and becomes a "
            "Planning project — with the schedule that implies."
        ),
        needs_from_you=(
            "The full plan set, because the review is discretionary rather "
            "than a checklist",
        ),
    ),
    # ── San José electrical panel upgrade ────────────────────────────────────
    #
    # California's CEC, and two provisions with no analog in the other three
    # cities: the outdoor emergency disconnect (CEC 230.85) and the surge
    # protective device requirement. Austin's 2023 NEC and New York's amended
    # NFPA 70-2020 both number these articles differently or not at all.
    "panel_equipment_spec": DraftCapability(
        slot_id="panel_equipment_spec",
        producer=Producer.TRADE,
        rationale=(
            "Manufacturer cut sheets for the panel and service equipment, "
            "with the ratings the inspector checks against the load "
            "calculation."
        ),
        needs_from_you=("Model numbers once the equipment is selected",),
    ),
    "emergency_disconnect_note": DraftCapability(
        slot_id="emergency_disconnect_note",
        producer=Producer.TRADE,
        rationale=(
            "CEC 230.85 requires an outdoor emergency disconnect on a "
            "one- or two-family dwelling, and California's posture on it "
            "differs from Austin's 2023 NEC. It is a note plus a location on "
            "the drawing, and the location is the part that gets corrected."
        ),
        needs_from_you=("Where the disconnect will sit, reachable from outside",),
    ),
    "surge_protection_note": DraftCapability(
        slot_id="surge_protection_note",
        producer=Producer.TRADE,
        rationale=(
            "A surge protective device is required on a service replacement "
            "under the CEC. Cheap, small, and a correction cycle if it is not "
            "on the drawing."
        ),
        needs_from_you=("The SPD model, integral to the panel or separate",),
    ),
    "grounding_bonding_notes": DraftCapability(
        slot_id="grounding_bonding_notes",
        producer=Producer.TRADE,
        rationale=(
            "The grounding electrode system and bonding: what electrodes "
            "exist, what is being added, and how water and gas piping bond. "
            "An existing house often has less than the current code wants, "
            "which is found during the work rather than before it."
        ),
        needs_from_you=(
            "Existing grounding electrodes, if known",
            "Whether there is metallic water piping entering the building",
        ),
    ),
    "smoke_co_verification": DraftCapability(
        slot_id="smoke_co_verification",
        producer=Producer.APPLICANT,
        rationale=(
            "California requires whole-house smoke and CO alarm compliance to "
            "be verified at a permit final, even for electrical-only work. "
            "You confirm the alarms are in place; nobody can verify your "
            "bedrooms from a drawing."
        ),
        needs_from_you=(
            "Working alarms in every sleeping room, outside each sleeping "
            "area and on every storey",
        ),
    ),
    "pge_coordination": DraftCapability(
        slot_id="pge_coordination",
        producer=Producer.AUTHORITY,
        rationale=(
            "PG&E is an investor-owned utility, so its service application "
            "runs beside the city permit rather than inside it — the same "
            "shape as Con Edison in New York and the opposite of Austin "
            "Energy, which is municipal and sits in the permit path."
        ),
        needs_from_you=(
            "Requested service size and meter location",
            "A PG&E service request number once opened",
        ),
    ),
    "ev_circuit_details": DraftCapability(
        slot_id="ev_circuit_details",
        producer=Producer.TRADE,
        rationale=(
            "Circuit sizing, disconnect and any load-management device for "
            "the charger, sized against the service by the electrician."
        ),
        needs_from_you=("Charger model and its amperage",),
    ),
    "solar_backfeed_calc": DraftCapability(
        slot_id="solar_backfeed_calc",
        producer=Producer.TRADE,
        rationale=(
            "The CEC 705.12 busbar calculation — the 120% rule — for backfed "
            "solar or storage. It depends on the busbar rating and where the "
            "breaker lands, both properties of the panel actually installed."
        ),
        needs_from_you=(
            "Panel busbar rating and main breaker size",
            "Inverter output current",
        ),
    ),
    # ── San José solar / storage ─────────────────────────────────────────────
    "roof_plan_array_layout": DraftCapability(
        slot_id="roof_plan_array_layout",
        producer=Producer.DESIGNER,
        rationale=(
            "Array layout on the roof plan with setbacks and fire-access "
            "pathways. A measured drawing of a specific roof."
        ),
        needs_from_you=(
            "Roof dimensions, pitch, and existing obstructions",
            "Module count and orientation",
        ),
    ),
    "module_datasheet": DraftCapability(
        slot_id="module_datasheet",
        producer=Producer.TRADE,
        rationale=(
            "The manufacturer's datasheet for the module actually being "
            "installed. Its electrical figures are what the capacity "
            "calculations have to agree with."
        ),
        needs_from_you=("Module make and model",),
    ),
    "inverter_datasheet": DraftCapability(
        slot_id="inverter_datasheet",
        producer=Producer.TRADE,
        rationale=(
            "The inverter datasheet, carrying the AC output the service "
            "load calculation and the 120% rule both read."
        ),
        needs_from_you=("Inverter make and model",),
    ),
    "racking_datasheet": DraftCapability(
        slot_id="racking_datasheet",
        producer=Producer.TRADE,
        rationale=(
            "The racking system's listing and its attachment schedule. The "
            "LISTING is what the reviewer checks — a generic detail of the "
            "same geometry is not one."
        ),
        needs_from_you=("Racking product and its ICC-ES or equivalent report",),
    ),
    "rapid_shutdown_compliance": DraftCapability(
        slot_id="rapid_shutdown_compliance",
        producer=Producer.TRADE,
        rationale=(
            "Rapid shutdown under CEC 690.12, with the initiation device and "
            "the labelling. A firefighter provision, which is why it is "
            "critical rather than a note."
        ),
        needs_from_you=(
            "Module-level or string-level shutdown method, and the device",
        ),
    ),
    "battery_spec_sheet": DraftCapability(
        slot_id="battery_spec_sheet",
        producer=Producer.TRADE,
        rationale=(
            "The battery datasheet with its UL 9540 listing. California reads "
            "storage through the CRC and CFC rather than through New York's "
            "FDNY Certificate of Approval route — same equipment, different "
            "approval path, and neither city's paperwork substitutes."
        ),
        needs_from_you=("Battery make, model and aggregate kWh",),
    ),
    "ess_installation_manual": DraftCapability(
        slot_id="ess_installation_manual",
        producer=Producer.TRADE,
        rationale=(
            "The manufacturer's installation manual, submitted because the "
            "listing is conditional on installing it the way the manual says."
        ),
        needs_from_you=("The manual for the specific model",),
    ),
    "ess_setback_diagram": DraftCapability(
        slot_id="ess_setback_diagram",
        producer=Producer.DESIGNER,
        rationale=(
            "Where the battery sits relative to doors, windows, property "
            "lines and other units, dimensioned. The separation distances are "
            "the whole point, so a location note will not do."
        ),
        needs_from_you=(
            "Proposed battery location",
            "Distances to the nearest door, window and lot line",
        ),
    ),
    "structural_letter": DraftCapability(
        slot_id="structural_letter",
        producer=Producer.ENGINEER,
        rationale=(
            "A stamped letter or calculation that the existing roof framing "
            "carries the added dead load. Required on a retrofit because "
            "nobody designed that roof for panels."
        ),
        needs_from_you=(
            "Existing rafter size, span and spacing",
            "Array weight and attachment spacing",
        ),
        requires_seal=True,
    ),
    "ground_mount_foundation": DraftCapability(
        slot_id="ground_mount_foundation",
        producer=Producer.ENGINEER,
        rationale=(
            "Foundation design for a ground-mounted array — a structure in "
            "the yard with its own wind and seismic case, in Seismic Design "
            "Category D2."
        ),
        needs_from_you=(
            "Array dimensions and height",
            "Soil conditions at the location",
        ),
        requires_seal=True,
    ),
    "reroof_permit": DraftCapability(
        slot_id="reroof_permit",
        producer=Producer.APPLICANT,
        rationale=(
            "A separate reroof permit when the roof is replaced alongside the "
            "solar work. Two permits, and doing the solar first means taking "
            "the array off again — a sequencing question rather than a "
            "paperwork one."
        ),
        needs_from_you=("The reroof scope and its contractor",),
    ),
    "nem_interconnection_application": DraftCapability(
        slot_id="nem_interconnection_application",
        producer=Producer.AUTHORITY,
        rationale=(
            "PG&E's interconnection application. Theirs to approve, and under "
            "NEM-3 the compensation terms differ enough from earlier tariffs "
            "that the economics people arrive with are often out of date."
        ),
        needs_from_you=(
            "System capacity and the account holder's details",
        ),
    ),
    # ── San José decks ───────────────────────────────────────────────────────
    #
    # The most detail-heavy of San José's types, and the one where the numbers
    # differ most from the other cities. California amends the guard height to
    # 42 inches where the IRC says 36; the hold-down tension ties are a CRC
    # requirement with a named part number; and the WUI provisions have no
    # Austin or New York analog at all.
    "submittal_checklist_form_351": DraftCapability(
        slot_id="submittal_checklist_form_351",
        producer=Producer.APPLICANT,
        rationale=(
            "San José's own submittal checklist. You confirm the package is "
            "complete and sign it — the city reads it as your statement, not "
            "anyone else's."
        ),
        needs_from_you=("A complete package to check it against",),
    ),
    "elevations_height_callouts": DraftCapability(
        slot_id="elevations_height_callouts",
        producer=Producer.DESIGNER,
        rationale=(
            "Elevations with the height above grade called out at the highest "
            "point. That dimension is what decides whether guards are "
            "required at all, so it is the drawing the reviewer checks first."
        ),
        needs_from_you=(
            "Existing grade at each corner of the deck",
            "Finished deck surface height",
        ),
    ),
    "connection_details": DraftCapability(
        slot_id="connection_details",
        producer=Producer.DESIGNER,
        rationale=(
            "Post-to-beam and beam-to-joist connections with the hardware "
            "named. CRC R507 is prescriptive about these, and 'nailed' is not "
            "one of the options — the hardware is the detail."
        ),
        needs_from_you=(
            "Beam and joist sizes and spans",
            "Post size and how it meets the footing",
        ),
    ),
    "stair_detail": DraftCapability(
        slot_id="stair_detail",
        producer=Producer.DESIGNER,
        rationale=(
            "Stringer attachment with riser, tread, width and headroom under "
            "CRC R311.7 — riser at most 7¾ inches, tread at least 10, clear "
            "width at least 36, headroom at least 6 ft 8 in. Dimensions on a "
            "drawing, not a note saying they will be met."
        ),
        needs_from_you=(
            "Total rise from grade to deck surface",
            "Where the stairs land and how much run is available",
        ),
    ),
    "guardrail_handrail_detail": DraftCapability(
        slot_id="guardrail_handrail_detail",
        producer=Producer.DESIGNER,
        rationale=(
            "42 inches minimum in California — a state amendment STRICTER "
            "than the IRC's 36, so a detail drawn to the model code is short "
            "by half a foot. With the 4-inch sphere rule for baluster spacing "
            "and the post-to-framing connection, which is the part that "
            "actually fails."
        ),
        needs_from_you=(
            "Guard material and post spacing",
            "How the posts connect to the deck framing",
        ),
    ),
    "ledger_attachment_detail": DraftCapability(
        slot_id="ledger_attachment_detail",
        producer=Producer.DESIGNER,
        rationale=(
            "CRC R507.9: bolt or lag diameter and spacing, staggered and at "
            "least 2 inches from the edges, with Z-flashing over the ledger "
            "per R703.4. The flashing is not a finish detail — a ledger that "
            "rots is how attached decks come off buildings."
        ),
        needs_from_you=(
            "Existing band joist size and what it is made of",
            "Wall finish the ledger passes through",
        ),
    ),
    "lateral_tension_tie_detail": DraftCapability(
        slot_id="lateral_tension_tie_detail",
        producer=Producer.DESIGNER,
        rationale=(
            "Two hold-downs rated 1,500 lb each under CRC R507.9.2, tying the "
            "deck framing to the dwelling's floor framing through the band "
            "joist. This is separate from the ledger bolts and does a "
            "different job — the bolts carry gravity, these resist the deck "
            "pulling away."
        ),
        needs_from_you=(
            "Access to the floor framing inside, for the tie to reach",
        ),
    ),
    "structural_calcs_pe_stamp": DraftCapability(
        slot_id="structural_calcs_pe_stamp",
        producer=Producer.ENGINEER,
        rationale=(
            "Calculations stamped by a California-licensed civil or "
            "structural engineer. Required when the deck is elevated above 30 "
            "inches, carries a pool or spa, or integrates with a retaining "
            "wall — any one of which is enough, so a deck at grade with a hot "
            "tub on it still needs the stamp."
        ),
        needs_from_you=(
            "Deck dimensions, height above grade and what sits on it",
            "Soil bearing basis for the footings",
        ),
        requires_seal=True,
    ),
    "wui_materials_note": DraftCapability(
        slot_id="wui_materials_note",
        producer=Producer.DESIGNER,
        rationale=(
            "Ignition-resistant materials under CRC R337 and CBC Chapter 7A, "
            "where the property sits in the Wildland-Urban Interface. A "
            "California body of requirements with no Austin or New York "
            "analog, so there is nothing to copy across for it."
        ),
        needs_from_you=(
            "Decking and framing materials, with their listings",
        ),
    ),
    # ── San José kitchen / bath remodel ──────────────────────────────────────
    #
    # One checklist serves both types, the way Austin's interior remodel does.
    # What differs from Austin is the code family underneath: California's
    # CEC, Title 24 Part 6 and CALGreen, none of which have an Austin analog,
    # and all of which have article numbers that overlap the NEC enough to
    # make a copied citation read as correct.
    "electrical_layout": DraftCapability(
        slot_id="electrical_layout",
        producer=Producer.TRADE,
        rationale=(
            "Receptacle layout under CEC 210.8 — GFCI at the kitchen counter, "
            "and the spacing rules that decide how many circuits the room "
            "needs. The California Electrical Code, not the NEC that Austin "
            "adopts: the article numbers line up and the amendments do not."
        ),
        needs_from_you=(
            "Counter runs and appliance locations",
            "Existing panel capacity",
        ),
    ),
    "title24_lighting": DraftCapability(
        slot_id="title24_lighting",
        producer=Producer.DESIGNER,
        rationale=(
            "Title 24 §150.0(k) — every new or replaced luminaire must be "
            "high-efficacy, and a screw-base fixture only counts if the lamp "
            "is JA8-certified. The control requirements come with it, which "
            "is what makes this a documented schedule rather than a note."
        ),
        needs_from_you=("The fixture schedule, with lamp types and controls",),
    ),
    "water_fixture_compliance": DraftCapability(
        slot_id="water_fixture_compliance",
        producer=Producer.DESIGNER,
        rationale=(
            "CALGreen 4.303 flow limits on the new fixtures, and SB 407 on "
            "the old ones. SB 407 is the part that catches people: it reaches "
            "noncompliant fixtures ELSEWHERE in the house, so a bathroom "
            "remodel can oblige you to change a toilet in a room nobody is "
            "touching before the permit finals."
        ),
        needs_from_you=(
            "Proposed fixture models and their flow rates",
            "Existing fixture types in the REST of the house",
        ),
    ),
    "ventilation_exhaust": DraftCapability(
        slot_id="ventilation_exhaust",
        producer=Producer.TRADE,
        rationale=(
            "Mechanical ventilation for the remodelled rooms — a bathroom "
            "needs a humidistat-controlled exhaust fan, and the duct route "
            "and termination are part of the design rather than the install."
        ),
        needs_from_you=(
            "Room volumes and where the duct can terminate outside",
        ),
    ),
    "structural_plans": DraftCapability(
        slot_id="structural_plans",
        producer=Producer.ENGINEER,
        rationale=(
            "Framing plans and calculations for a wall removal or a changed "
            "opening: header sizing, post and footing loads, and the load "
            "path underneath. San José sits in Seismic Design Category D2, so "
            "an opening in a shear wall is a lateral question as well as a "
            "gravity one."
        ),
        needs_from_you=(
            "Span of the opening and what bears above it",
            "What is under the bearing points, down to the foundation",
        ),
        requires_seal=True,
    ),
    "window_door_schedule": DraftCapability(
        slot_id="window_door_schedule",
        producer=Producer.DESIGNER,
        rationale=(
            "Sizes with U-factor and SHGC for Title 24, plus safety-glazing "
            "callouts. The glazing callouts are a CRC hazard-location "
            "question — near a door, near a tub — not a performance one, and "
            "the two live in the same schedule."
        ),
        needs_from_you=(
            "Window and door products with their performance ratings",
            "Where each one sits relative to doors, tubs and walking surfaces",
        ),
    ),
    "gas_line_diagram": DraftCapability(
        slot_id="gas_line_diagram",
        producer=Producer.TRADE,
        rationale=(
            "The licensed plumber sizes gas piping under CPC Chapter 12, "
            "working from appliance BTU demand and the developed length back "
            "to the meter."
        ),
        needs_from_you=(
            "Appliance BTU ratings and their locations",
            "Meter location and existing pipe sizes",
        ),
    ),
    # One requirement, two ids, one piece of text. CRC R314/R315.
    "smoke_co_note": _SMOKE_CO_CAPABILITY,
    "smoke_co_alarm_notes": _SMOKE_CO_CAPABILITY,
    # ── New York solar / storage ─────────────────────────────────────────────
    #
    # Two permits, always: a construction work permit to the GC and an
    # electrical permit to the LME, filed as Job Type Alteration / Work Type
    # Solar. Most of what follows is about the ORDER they happen in.
    "electrical_related_job_link": DraftCapability(
        slot_id="electrical_related_job_link",
        producer=Producer.BUILDER,
        rationale=(
            "The single highest-value check on this type, and a pure "
            "sequencing one: the electrical job number has to be entered as a "
            "Related Job on the PW1 tab BEFORE the Alteration application is "
            "submitted. Miss it and a PAA is required to add it before any "
            "permit can issue — cheap to fix at the desk, expensive to "
            "discover after submission. The builder can lay out the order; it "
            "cannot enter your job numbers, so accepting this does not close "
            "the requirement."
        ),
        satisfies_requirement=False,
    ),
    "site_roof_plans_equipment": DraftCapability(
        slot_id="site_roof_plans_equipment",
        producer=Producer.DESIGNER,
        rationale=(
            "Plot, site and roof plans plus elevations showing the modules, "
            "the main meter, the AC disconnect and the inverter, with height "
            "and setback for the specific zoning district. Measured drawings "
            "of a specific roof, not a template."
        ),
        needs_from_you=(
            "Roof dimensions, pitch and obstructions",
            "Proposed module layout and equipment locations",
        ),
    ),
    "structural_wind_racking": DraftCapability(
        slot_id="structural_wind_racking",
        producer=Producer.ENGINEER,
        rationale=(
            "Structural and wind analysis statements with full racking and "
            "anchorage details as a LISTED assembly — the listing is what the "
            "examiner checks, and a generic detail is not one."
        ),
        needs_from_you=(
            "Existing roof framing: member size, span and spacing",
            "Racking product and its listing",
        ),
        requires_seal=True,
    ),
    "fire_code_access_compliance": DraftCapability(
        slot_id="fire_code_access_compliance",
        producer=Producer.DESIGNER,
        rationale=(
            "Access landings, fire access paths, railings, markings and "
            "placards, dimensioned and to scale on the DOB submittal. If the "
            "layout cannot comply, an FDNY Rooftop Access Variance (TM-5, "
            "$420) must be APPROVED BEFORE the DOB filing and its Letter of "
            "Acceptance uploaded with it — another ordering trap, not a "
            "document you can add later."
        ),
        needs_from_you=(
            "Roof plan with the proposed array outline",
            "Existing roof access point and any parapet or setback",
        ),
    ),
    "ess_fdny_certificate_of_approval": DraftCapability(
        slot_id="ess_fdny_certificate_of_approval",
        producer=Producer.AUTHORITY,
        rationale=(
            "FDNY issues the Certificate of Approval for the battery PRODUCT, "
            "and no site plan review happens without one — no COA, no review. "
            "Outdoor stationary systems of 2 kWh or less are excepted. Behind "
            "it sit UL 1741, UL 1973, UL 9540 and full-scale UL 9540A "
            "thermal-runaway testing, plus a Hazard Mitigation Analysis "
            "sealed by a NYS PE or RA."
        ),
        needs_from_you=(
            "Battery make and model, and its aggregate kWh",
            "Whether the installation is indoor or outdoor",
        ),
    ),
    "solar_tax_abatement": DraftCapability(
        slot_id="solar_tax_abatement",
        producer=Producer.APPLICANT,
        rationale=(
            "Two things only you can do. The Tax Abatement tab appears on the "
            "filing ONLY if the PW1 question is answered yes, and Construction "
            "Sign-Off must be requested by MARCH 15 for the abatement to reach "
            "that July 1 tax year. Both are deadlines against your own filing "
            "rather than documents anyone prepares for you."
        ),
        needs_from_you=(
            "Answer the PW1 abatement question at filing, not afterwards",
            "Request Construction Sign-Off before March 15",
        ),
    ),
    # ── New York electrical service / panel upgrade ──────────────────────────
    "panel_schedule_riser": DraftCapability(
        slot_id="panel_schedule_riser",
        producer=Producer.TRADE,
        rationale=(
            "The Licensed Master Electrician owns the panel schedule and the "
            "riser diagram, under the 2025 NYC Electrical Code — NFPA 70-2020 "
            "with New York amendments. Article numbering overlaps the 2023 NEC "
            "that Austin uses and the CEC that San José uses, which is exactly "
            "what makes a citation copied from either one a jurisdiction leak."
        ),
        needs_from_you=(
            "Existing and proposed service size in amps",
            "Existing circuit inventory",
        ),
    ),
    "utility_service_coordination": DraftCapability(
        slot_id="utility_service_coordination",
        producer=Producer.AUTHORITY,
        rationale=(
            "Con Edison is an investor-owned utility standing BESIDE the "
            "permit path, not inside it the way Austin Energy's municipal "
            "service planning application sits inside Austin's. Their service "
            "determination is theirs to issue and is coordinated separately "
            "from the DOB filing."
        ),
        needs_from_you=(
            "Requested service size and meter location",
            "Con Edison account or service request number once opened",
        ),
    ),
    # ── New York deck / porch ────────────────────────────────────────────────
    #
    # Every other slot on this checklist is already classified — NYC's filing
    # gates are shared across its permit types, which is the whole design of
    # that corpus and that rules module. These two are the deck's own.
    "deck_dimensional_compliance": DraftCapability(
        slot_id="deck_dimensional_compliance",
        producer=Producer.ENGINEER,
        rationale=(
            "DOB publishes unusually specific numbers for one- and two-family "
            "decks — 8 ft maximum depth into the rear yard under TPPN 4/03, "
            "3 ft minimum from the sides to the property line, 40 psf floor "
            "load, bracing at column and beam connections, anchors rather than "
            "nails, no combustible material within 3 ft of a lot line, and no "
            "storage underneath. Showing a deck meets them is a dimensioned "
            "drawing, and in New York only a licensed PE or RA may design a "
            "deck or porch at all."
        ),
        needs_from_you=(
            "Deck dimensions and height above grade",
            "Distances to each property line",
            "Whether anything will be stored underneath",
        ),
        requires_seal=True,
    ),
    "pool_compliance": DraftCapability(
        slot_id="pool_compliance",
        producer=Producer.ENGINEER,
        rationale=(
            "New York governs pools under NYC Building Code §3109 and adopts "
            "no ISPSC — so the barrier and bonding provisions are NOT the ones "
            "Austin's pool checklist cites, and reusing that reasoning here "
            "would cite a code New York does not enforce."
        ),
        needs_from_you=(
            "Pool or spa dimensions, depth and location on the lot",
            "Barrier line and gate hardware",
        ),
        requires_seal=True,
    ),
    # ── Austin pool / uncovered deck ─────────────────────────────────────────
    #
    # Austin issues one permit for both, so this checklist carries pool sheets
    # a deck-only project will never need. They are gated on
    # `atx_pool_in_scope`; a capability still has to exist for each, because
    # "not applicable to this project" and "nobody knows who produces this"
    # are different answers and only one of them is honest.
    "pool_structural_plan": DraftCapability(
        slot_id="pool_structural_plan",
        producer=Producer.ENGINEER,
        rationale=(
            "A pool shell is an engineered structure — soil-bearing, wall "
            "sections and reinforcement — under the 2024 ISPSC as Austin "
            "adopts it."
        ),
        needs_from_you=(
            "Pool dimensions and depth profile",
            "Soil conditions, and whether the shell sits near a slope or "
            "retaining wall",
        ),
        requires_seal=True,
    ),
    "barrier_plan": DraftCapability(
        slot_id="barrier_plan",
        producer=Producer.DESIGNER,
        rationale=(
            "The barrier is a dimensioned plan with gate hardware and sight "
            "lines, drawn against the site plan. It is a drawing, not a "
            "worksheet, and the barrier line has to be on the site plan too."
        ),
        needs_from_you=(
            "Fence line, gate locations and swing direction",
            "Existing fencing that will form part of the barrier",
        ),
    ),
    "pool_electrical_plan": DraftCapability(
        slot_id="pool_electrical_plan",
        producer=Producer.TRADE,
        rationale=(
            "The electrician owns the equipotential bonding grid, GFCI "
            "protection and pump circuit under the 2023 NEC."
        ),
        needs_from_you=(
            "Pump motor and panel locations",
            "Existing service rating",
        ),
    ),
    "deck_framing_foundation": DraftCapability(
        slot_id="deck_framing_foundation",
        producer=Producer.DESIGNER,
        rationale=(
            "Joist and beam spans, footing sizes, ledger attachment and guard "
            "details. Prescriptive spans are a drawing exercise; an elevated "
            "deck, a hot tub point load or a ledger into an unknown band "
            "joist is an engineering one."
        ),
        needs_from_you=(
            "Deck size, height above grade and whether it attaches to the house",
            "Whether a hot tub or spa will sit on it",
        ),
    ),
    "elevations": DraftCapability(
        slot_id="elevations",
        producer=Producer.DESIGNER,
        rationale=(
            "Heights above grade, guard heights and how the structure meets "
            "the house are measured off the drawing, not derived from facts."
        ),
        needs_from_you=("Finished floor heights and existing grade",),
    ),
    "austin_energy_bspa": DraftCapability(
        slot_id="austin_energy_bspa",
        producer=Producer.AUTHORITY,
        rationale=(
            "Austin Energy issues the Building and Electric Service Planning "
            "Application response. The utility's answer is the document."
        ),
        needs_from_you=("Proposed pool equipment load and panel location",),
    ),
    "impervious_cover_tabulation": DraftCapability(
        slot_id="impervious_cover_tabulation",
        producer=Producer.BUILDER,
        rationale=(
            "Impervious cover is arithmetic over areas, and `compute_envelope` "
            "already reads Austin's limits out of the envelope registry."
        ),
        satisfies_requirement=True,
    ),
    "ossf_documentation": DraftCapability(
        slot_id="ossf_documentation",
        producer=Producer.AUTHORITY,
        rationale=(
            "Austin Water's OSSF section holds the septic permit and the "
            "drain-field location. You cannot deck over a drain field, and "
            "their record is what settles where it is."
        ),
        needs_from_you=("Address and, if you have it, the original OSSF permit number",),
    ),
    # ── Austin electrical service / panel upgrade ────────────────────────────
    #
    # A trade-heavy type: the licensed electrician owns almost all of it, and
    # Austin Energy owns the rest. What the builder can honestly add is the
    # application and the sequencing warning, not the engineering.
    "electrical_permit_application": DraftCapability(
        slot_id="electrical_permit_application",
        producer=Producer.BUILDER,
        rationale=(
            "The Austin electrical permit application is transcription from "
            "facts already stated, the same as the building permit form."
        ),
        satisfies_requirement=True,
    ),
    "single_line_diagram": DraftCapability(
        slot_id="single_line_diagram",
        producer=Producer.TRADE,
        rationale=(
            "The electrician draws the service entrance, grounding electrode "
            "system and overcurrent protection as one diagram."
        ),
        needs_from_you=(
            "Existing and proposed service size in amps",
            "Whether the service is overhead or underground",
        ),
    ),
    "load_calculation": DraftCapability(
        slot_id="load_calculation",
        producer=Producer.TRADE,
        rationale=(
            "An NEC Article 220 calculation against the actual connected "
            "load. The arithmetic is standard; the inputs are an inventory of "
            "the house that the electrician takes."
        ),
        needs_from_you=(
            "Square footage, and the nameplate load of every fixed appliance",
            "EV charger and any planned future load",
        ),
    ),
    "panel_schedule": DraftCapability(
        slot_id="panel_schedule",
        producer=Producer.TRADE,
        rationale="Circuit-by-circuit assignment, which follows the final design.",
        needs_from_you=("Existing circuit inventory",),
    ),
    "equipment_spec_sheets": DraftCapability(
        slot_id="equipment_spec_sheets",
        producer=Producer.TRADE,
        rationale=(
            "Manufacturer cut sheets for the panel, meter can, inverter or "
            "battery. They come from the supplier, and Austin Energy "
            "Distribution Metering Operations has to approve service "
            "equipment BEFORE it is purchased."
        ),
        needs_from_you=("Model numbers once the equipment is selected",),
    ),
    "site_plan_service_location": DraftCapability(
        slot_id="site_plan_service_location",
        producer=Producer.BUILDER,
        rationale=(
            "The schematic site plan with the service point marked. A "
            "coordination base, not a survey — the same restriction the "
            "site plot plan carries, and for the same reason."
        ),
        satisfies_requirement=False,
    ),
    "espa": DraftCapability(
        slot_id="espa",
        producer=Producer.AUTHORITY,
        rationale=(
            "Austin Energy signs the Electric Service Planning Application to "
            "certify they can supply the load and voltage requested. Their "
            "signature is the document; nobody else can produce it."
        ),
        needs_from_you=(
            "Requested service size and voltage",
            "Meter location",
        ),
    ),
    "bspa": DraftCapability(
        slot_id="bspa",
        producer=Producer.AUTHORITY,
        rationale=(
            "Austin Energy's Building Service Planning Application response, "
            "which applies when the exterior is modified or a structure added."
        ),
        needs_from_you=("Proposed exterior change and its service impact",),
    ),
    "ev_charger_details": DraftCapability(
        slot_id="ev_charger_details",
        producer=Producer.TRADE,
        rationale=(
            "Circuit sizing, disconnect and load-management strategy for the "
            "charger, which the electrician sizes against the service."
        ),
        needs_from_you=("Charger model and amperage",),
    ),
    "solar_backfeed_calculation": DraftCapability(
        slot_id="solar_backfeed_calculation",
        producer=Producer.TRADE,
        rationale=(
            "The NEC 705.12 busbar calculation for backfed solar. It depends "
            "on busbar rating and breaker placement, which are properties of "
            "the panel actually installed."
        ),
        needs_from_you=(
            "Panel busbar rating and main breaker size",
            "Inverter output current",
        ),
    ),
    "exterior_finish_detail": DraftCapability(
        slot_id="exterior_finish_detail",
        producer=Producer.DESIGNER,
        rationale=(
            "How new equipment meets a finished wall is a drawn detail, not a "
            "calculation."
        ),
        needs_from_you=("Existing wall finish and the equipment footprint",),
    ),
    # ── Austin solar / storage ───────────────────────────────────────────────
    #
    # The most document-heavy Austin type and the least draftable. Almost
    # every item is either the utility's to issue or the installer's to
    # produce from equipment that has not been chosen yet.
    "aux_power_ep_application": DraftCapability(
        slot_id="aux_power_ep_application",
        producer=Producer.BUILDER,
        rationale=(
            "The Auxiliary Power EP application is transcription, and the "
            "capacity figures on it are the ones the consistency check reads."
        ),
        satisfies_requirement=True,
    ),
    "dgpa": DraftCapability(
        slot_id="dgpa",
        producer=Producer.AUTHORITY,
        rationale=(
            "The Distributed Generation Planning Application is Austin "
            "Energy's form and Austin Energy's answer. Required for every "
            "Auxiliary Power EP without exception."
        ),
        needs_from_you=(
            "Inverter and array capacity",
            "Equipment model numbers",
        ),
    ),
    "wire_diagram": DraftCapability(
        slot_id="wire_diagram",
        producer=Producer.TRADE,
        rationale=(
            "The design packet: array layout, conductor sizing, rapid "
            "shutdown, disconnect locations. The installer's drawing."
        ),
        needs_from_you=(
            "Module and inverter models and string configuration",
            "Point of interconnection",
        ),
    ),
    "interconnection_agreement": DraftCapability(
        slot_id="interconnection_agreement",
        producer=Producer.AUTHORITY,
        rationale=(
            "A signed agreement between the customer and Austin Energy. "
            "Required for ALL residential DG — there is no small-system "
            "exemption, which is the detail people expect to find and do not."
        ),
        needs_from_you=("Account holder details and system capacity",),
    ),
    "capacity_figures_consistency": DraftCapability(
        slot_id="capacity_figures_consistency",
        producer=Producer.BUILDER,
        rationale=(
            "The manual says the figures on the application 'should match the "
            "attached DGPA, Wire Diagram, and Equipment Spec Sheets'. "
            "Cross-document numeric agreement is a check, and a check over "
            "documents we have not been given is a checklist of what to "
            "compare — not the comparison. It does not close the requirement."
        ),
        satisfies_requirement=False,
    ),
    "building_permit_plan_set": DraftCapability(
        slot_id="building_permit_plan_set",
        producer=Producer.ENGINEER,
        rationale=(
            "Ground-mount and roof-integrated PV inside city limits take a "
            "full Residential Plan Review with engineer-stamped plans. "
            "Standard rooftop PV takes no building permit at all."
        ),
        needs_from_you=(
            "Array layout and foundation or attachment design",
            "Wind and structural loading basis",
        ),
        requires_seal=True,
    ),
    "ess_dg_plan_review": DraftCapability(
        slot_id="ess_dg_plan_review",
        producer=Producer.AUTHORITY,
        rationale=(
            "Austin Energy's DG Plan Review, triggered by the presence of a "
            "battery. Failing it more than twice incurs a re-review fee, "
            "which makes the first submission worth getting right."
        ),
        needs_from_you=("Battery model, capacity and location",),
    ),
    "transformer_capacity_review": DraftCapability(
        slot_id="transformer_capacity_review",
        producer=Producer.AUTHORITY,
        rationale=(
            "Austin Energy checks the serving transformer. Triggered at "
            "25 kW-ac combined, on the Downtown Network, or with a "
            "grid-parallel generator — NOT simply by having a battery."
        ),
        needs_from_you=("Combined AC output and the service address",),
    ),
    "espa_upgrade_permit": DraftCapability(
        slot_id="espa_upgrade_permit",
        producer=Producer.AUTHORITY,
        rationale=(
            "Same ESPA as the service-upgrade type, and required for the same "
            "reason: this is utility-side work, so it is an 'Upgrade' EP."
        ),
        needs_from_you=("Requested service size and meter configuration",),
    ),
    "meter_photo": DraftCapability(
        slot_id="meter_photo",
        producer=Producer.APPLICANT,
        rationale=(
            "A photograph of the existing meter and equipment. You take it; "
            "nobody can produce it for you."
        ),
        needs_from_you=("A clear photo showing the meter number and the can",),
    ),
    "smoke_co_alarms": DraftCapability(
        slot_id="smoke_co_alarms",
        producer=Producer.DESIGNER,
        rationale="Alarm locations belong on the coordinated life-safety floor plan.",
        needs_from_you=("Existing alarm locations", "Bedroom and hallway layout"),
    ),
    "fire_separation_detail": DraftCapability(
        slot_id="fire_separation_detail",
        producer=Producer.DESIGNER,
        rationale="The plan designer must document the rated assembly between garage and habitable space.",
        needs_from_you=("Existing wall and ceiling construction", "Door and penetration locations"),
    ),
    "garage_door_infill_detail": DraftCapability(
        slot_id="garage_door_infill_detail",
        producer=Producer.ENGINEER,
        rationale="An infilled vehicle opening needs a designed wall, foundation and lateral connection.",
        needs_from_you=("Opening dimensions", "Existing slab and header construction"),
        requires_seal=True,
    ),

    # ── New York City alteration filing ─────────────────────────────────────
    "dob_now_job_filing": DraftCapability(
        slot_id="dob_now_job_filing",
        producer=Producer.BUILDER,
        rationale=(
            "The DATA for the filing is transcription — address, work class, "
            "areas, unit count, year built, trade permits — and every field is "
            "a fact you have already stated. The FILING is not ours to make: "
            "only the NYS PE or RA acting as Applicant of Record can submit it "
            "in DOB NOW: Build, so accepting this draft does not close the "
            "requirement. It is the worksheet you hand them."
        ),
        needs_from_you=(
            "Owner NYC.ID approval",
            "Estimated construction cost, which this draft omits",
        ),
        # The worksheet is real work and worth accepting. The job filing stays
        # open until somebody licensed actually files it.
        satisfies_requirement=False,
    ),
    "rdp_sealed_drawings": DraftCapability(
        slot_id="rdp_sealed_drawings",
        producer=Producer.ENGINEER,
        rationale="NYC requires a New York State PE or RA to sign and seal the filing set.",
        needs_from_you=("Measured existing conditions", "Approved design scope"),
        requires_seal=True,
    ),
    "existing_proposed_plans": DraftCapability(
        slot_id="existing_proposed_plans",
        producer=Producer.ENGINEER,
        rationale="The Applicant of Record must coordinate and seal existing and proposed plans.",
        needs_from_you=("Field measurements", "Fixture, door and finish selections"),
        requires_seal=True,
    ),
    "hic_contractor_license": DraftCapability(
        slot_id="hic_contractor_license",
        producer=Producer.TRADE,
        rationale="The selected home-improvement contractor supplies its active DCWP license.",
        needs_from_you=("Selected contractor and contract scope",),
    ),
    "building_alteration_agreement": DraftCapability(
        slot_id="building_alteration_agreement",
        producer=Producer.APPLICANT,
        rationale="A co-op or condo owner obtains the private agreement and board approval.",
        needs_from_you=("Managing-agent requirements", "Board approval and building rules"),
    ),
    "asbestos_investigation": DraftCapability(
        slot_id="asbestos_investigation",
        producer=Producer.TRADE,
        rationale="A Certified Asbestos Investigator performs and files the ACP assessment.",
        needs_from_you=("Access to affected materials", "Known construction and renovation dates"),
    ),
    "landmarks_approval": DraftCapability(
        slot_id="landmarks_approval",
        producer=Producer.AUTHORITY,
        rationale="LPC issues the CNE, PMW or Certificate of Appropriateness.",
        needs_from_you=("Designation status", "Existing photographs and proposed scope"),
    ),
    "tenant_protection_plan": DraftCapability(
        slot_id="tenant_protection_plan",
        producer=Producer.BUILDER,
        rationale=(
            "The OWNER's half, as a worksheet. The plan itself is signed by "
            "both the Registered Design Professional and the owner and is "
            "approved before the permit issues, so this does not close the "
            "requirement. What it does is turn the six statutory sections of "
            "AC 28-104.8.4 into the questions your RDP will ask you anyway — "
            "answering them needs no licence, and it is the difference between "
            "them starting from a blank page and starting from a brief."
        ),
        needs_from_you=(
            "Which units are occupied, and during which parts of the work",
            "Notice you will give before any utility interruption",
        ),
        # NOT requires_seal: the sheet a seal attaches to is the plan, which
        # this is explicitly not. Marking it sealed would make `accept_draft`
        # refuse to draft it at all.
        satisfies_requirement=False,
    ),
    "plumbing_lmp_filing": DraftCapability(
        slot_id="plumbing_lmp_filing",
        producer=Producer.TRADE,
        rationale="Only a NYC Licensed Master Plumber may submit the plumbing filing.",
        needs_from_you=("Fixture scope", "Existing and proposed riser information"),
    ),
    "electrical_lme_filing": DraftCapability(
        slot_id="electrical_lme_filing",
        producer=Producer.TRADE,
        rationale="Only a NYC Licensed Master Electrician may submit the electrical filing.",
        needs_from_you=("Electrical scope and loads", "Existing service and panel information"),
    ),
    "energy_analysis": DraftCapability(
        slot_id="energy_analysis",
        producer=Producer.ENGINEER,
        rationale="The Applicant of Record coordinates the NYCECC analysis on the sealed drawings.",
        needs_from_you=("Affected assemblies and equipment", "Product performance data"),
        requires_seal=True,
    ),
    "technical_reports_special_inspections": DraftCapability(
        slot_id="technical_reports_special_inspections",
        producer=Producer.ENGINEER,
        rationale="The design professional identifies required TR1 inspections and the inspection agency.",
        needs_from_you=("Selected special-inspection agency", "Final construction scope"),
        requires_seal=True,
    ),
    "flood_compliance": DraftCapability(
        slot_id="flood_compliance",
        producer=Producer.ENGINEER,
        rationale="Appendix G elevations and substantial-improvement analysis require the design professional.",
        needs_from_you=("FIRM/PFIRM data", "Market value and project cost"),
        requires_seal=True,
    ),
    "cost_affidavit": DraftCapability(
        slot_id="cost_affidavit",
        producer=Producer.BUILDER,
        rationale=(
            "PW3 data is transcription apart from one number. The declared "
            "cost comes from your signed contract or an itemised estimate and "
            "the builder will not guess it — it drives the filing fee, it is "
            "verified again at sign-off, and in the floodplain it feeds the "
            "substantial-improvement test. Everything around it is already "
            "stated. The PW3 is filed with the job by the Applicant of Record, "
            "so accepting this does not close the requirement."
        ),
        needs_from_you=("Signed contract or itemized construction estimate",),
        satisfies_requirement=False,
    ),

    # ── Austin ADU slots that had no entry at all ─────────────────────────────
    #
    # Found by the same sweep that found the New York seven. The registry test
    # covered the Austin ADDITION checklist by name, so the ADU checklist —
    # this product's original flagship — had three slots nobody had classified,
    # one of which is the FAR tabulation the builder can compute outright.
    "unit_count_far_tabulation": DraftCapability(
        slot_id="unit_count_far_tabulation",
        producer=Producer.BUILDER,
        rationale=(
            "The same arithmetic as the addition's zoning tabulation, against "
            "the FAR that the resulting unit count selects. Reading the "
            "one-unit ratio for a two-unit lot is the Subchapter F mistake BOA "
            "case C15-2026-0005 corrected, so the unit count is what picks the "
            "limit here rather than a default."
        ),
    ),
    "floor_plans": DraftCapability(
        slot_id="floor_plans",
        producer=Producer.DESIGNER,
        rationale=(
            "BCM 4.4.0 wants scale, room labels, wall dimensions, ceiling "
            "heights, window and door sizes, detector locations and fixture "
            "locations. Every one of those is a measurement of a building "
            "nobody here has stood in."
        ),
        needs_from_you=(
            "Measured as-builts at 1/4 inch scale",
            "Ceiling heights and window sizes room by room",
        ),
    ),
    "austin_water_tap": DraftCapability(
        slot_id="austin_water_tap",
        producer=Producer.AUTHORITY,
        rationale=(
            "Tap size and OSSF review are Austin Water's determination, and "
            "the site plan comes back re-stamped by them. Nothing drafted here "
            "can stand in for that stamp."
        ),
        needs_from_you=(
            "Service address and existing meter size",
            "A site plan submitted to Austin Water for tap review",
        ),
    ),

    # ── New York slots that had no entry at all ───────────────────────────────
    #
    # This registry's own header says an unlisted slot is an oversight rather
    # than a decision, and `test_every_addition_slot_has_a_capability` was
    # written to catch exactly that — for Austin. Seven NYC slots were unlisted,
    # so `draft_slot` raised KeyError on them and the builder drafted NOTHING in
    # New York on any of its five permit types, while AGENTS.md recorded New
    # York as the city with the BEST draft coverage. A tester read the result
    # plainly: "NYC feels more like a checklist than a builder."
    #
    # `test_every_offered_slot_has_a_capability` now sweeps every offered pair
    # in every launch city, so the next city cannot be silently empty.
    "zoning_analysis": DraftCapability(
        slot_id="zoning_analysis",
        producer=Producer.DESIGNER,
        rationale=(
            "Deliberately NOT drafted, and this is the reason rather than an "
            "omission. A Zoning Analysis turns on the ZR district, and "
            "`NYC_ENVELOPE.far_by_units` is empty on purpose — R5B and R6B are "
            "different numbers and there is no citywide FAR to state. Drafting "
            "a worksheet that says 'cannot compute' would be a hollow sheet "
            "answering a real gap, and picking a ratio would be a fabrication "
            "with a percent sign on it. The block comment in rules/nyc.py sets "
            "out the four things that have to land before this can change."
        ),
        needs_from_you=(
            "Zoning district and overlays from ZoLa",
            "Required yards and height limits for that district",
        ),
    ),
    "certificate_of_occupancy_documentation": DraftCapability(
        slot_id="certificate_of_occupancy_documentation",
        producer=Producer.AUTHORITY,
        rationale=(
            "The existing Certificate of Occupancy is a Department record. It "
            "is pulled from DOB's files, not written — and if the building "
            "predates 1938 it may have none, in which case a Letter of No "
            "Objection takes its place."
        ),
        needs_from_you=(
            "Block and lot, to pull the CO from DOB NOW / Building Information "
            "Search",
        ),
    ),
    "cellar_basement_determination": DraftCapability(
        slot_id="cellar_basement_determination",
        producer=Producer.BUILDER,
        rationale=(
            "The definition is a ratio, and a ratio is arithmetic. NYC calls "
            "the space a basement when at least half its height sits above "
            "curb level and a cellar when more than half is below, and the "
            "consequence is absolute: City of Yes permits a basement apartment "
            "and does not permit a cellar one. Almost every applicant calls "
            "the space a basement, so the label is exactly what is in dispute "
            "— and this is the cheapest moment to find out the drawing will "
            "disagree."
        ),
        # This was DESIGNER, and the objection it carried was right and is kept:
        # "cellar or basement turns on measured grade against the finished
        # floor, on EVERY FACE of the building. That is a survey and a section,
        # not a fact anybody can state from memory."
        #
        # True of the FILED DETERMINATION, which is why satisfies_requirement
        # stays False and the draft says on its face that the RDP's section
        # governs. It is not true of the arithmetic. Refusing to divide two
        # numbers the applicant can measure with a tape, because a surveyor
        # will later do it properly, withheld the one answer that decides
        # whether the project is possible at all — and withheld it until after
        # the drawings were paid for.
        needs_from_you=(
            "Existing grade elevations at each wall, for the filed section",
            "Finished floor elevation of the lowest storey",
        ),
        satisfies_requirement=False,
    ),
    "habitability_compliance": DraftCapability(
        slot_id="habitability_compliance",
        producer=Producer.BUILDER,
        rationale=(
            "The BRIEF is draftable; the finding is not. Light, air, ceiling "
            "height and egress are judged against the drawings as a set — that "
            "reasoning stays with the design professional, and this sheet "
            "states no thresholds at all because the repo does not carry New "
            "York's. What it does is carry the measurements already stated "
            "into the rows that need them, and say when a cellar determination "
            "has made the whole question moot."
        ),
        # Was DESIGNER, and the objection it carried is kept and still true:
        # "asserting it from intake answers would be inventing the finding
        # rather than making it." Nothing below overturns that. Unlike
        # basement-vs-cellar — one ratio, one legally defined answer — this is
        # four separate judgements against a drawing set.
        #
        # The change is narrower than the producer flag suggests. This draft
        # prints NO minimum ceiling height, NO light ratio and NO ventilation
        # ratio, because backend/data/checklists/nyc/ has none and the
        # checklist itself says these are NYC BC provisions rather than IRC
        # sections. Supplying them from memory would put an invented code
        # number in front of a designer who would reasonably read it as
        # sourced.
        #
        # To make this a genuine pass/fail check: source the NYC BC provisions
        # into the checklist the way Austin's Subchapter F numbers are, and the
        # generator can compare against them instead of leaving the column for
        # the RDP.
        needs_from_you=(
            "Room-by-room areas, window areas and ceiling heights",
            "Egress path from each habitable room",
        ),
        satisfies_requirement=False,
    ),
    "adu_eligibility_statement": DraftCapability(
        slot_id="adu_eligibility_statement",
        producer=Producer.DESIGNER,
        rationale=(
            "City of Yes eligibility depends on district, lot geometry and the "
            "existing building's conformity — a zoning determination, not a "
            "transcription."
        ),
        needs_from_you=(
            "Zoning district and lot dimensions from ZoLa and the survey",
        ),
    ),
    "site_survey": DraftCapability(
        slot_id="site_survey",
        producer=Producer.SURVEYOR,
        rationale=(
            "Boundary positions come from a licensed survey. The builder can "
            "draw a schematic to think with; it cannot state where the line is."
        ),
        needs_from_you=("A current survey by a Registered Land Surveyor",),
    ),
    "structural_plans_details": DraftCapability(
        slot_id="structural_plans_details",
        producer=Producer.ENGINEER,
        rationale=(
            "Foundation, framing and lateral design is engineering, and the "
            "sheet is sealed. Nothing here may stand in for it."
        ),
        needs_from_you=(
            "Existing framing sizes, spans and bearing conditions",
            "Soil bearing assumption or a geotechnical report",
        ),
        requires_seal=True,
    ),

    # ── San Francisco ────────────────────────────────────────────────────────
    #
    # Four things about this city shaped the classifications below.
    #
    # THE PROGRAM CHOICE IS A DOCUMENT, NOT A PREFERENCE. An ADU here is filed
    # under the State program (Gov. Code §66323) or the SF Local program
    # (Planning Code §207.1). They require different documents, run different
    # clocks and carry different appeal exposure — Local-program units take
    # rent control through a Costa-Hawkins agreement, State-program units are
    # exempt from §311 notification. Three slots exist only to record which
    # one, and they are drafted rather than assigned because stating a choice
    # the applicant has made is exactly what this builder can do honestly.
    #
    # SOME OF THESE ARE SCHEDULES, NOT SHEETS. §311 notification and the site
    # permit addenda schedule produce no drawing at all: they are 30-day
    # clocks and sequencing rules, and the failure mode is a project that
    # satisfies every requirement of the Code and still stalls. Classifying
    # them AUTHORITY says the true thing — the applicant cannot produce them,
    # and no amount of drawing will substitute.
    #
    # §317 IS THE ONE THAT CATCHES PEOPLE. "Tantamount to demolition" is a
    # threshold reached by extensive remodels nobody describes as demolition,
    # and crossing it moves the project from a building permit to a
    # Conditional Use hearing. That determination is not ours to make.

    "adu_program_declaration": DraftCapability(
        slot_id="adu_program_declaration",
        producer=Producer.BUILDER,
        rationale=(
            "A statement of which ADU program this is filed under — State "
            "(Gov. Code §66323) or SF Local (Planning Code §207.1). Drafted "
            "from your answer rather than inferred: the two paths diverge on "
            "rent control, on §311 notification and on appeal exposure, so "
            "guessing it would be guessing the requirements themselves."
        ),
        needs_from_you=("Which program you are filing under",),
    ),
    "jadu_state_program_declaration": DraftCapability(
        slot_id="jadu_state_program_declaration",
        producer=Producer.BUILDER,
        rationale=(
            "A JADU is available in San Francisco only under the State "
            "program — the Local program does not allow them — so unlike the "
            "ADU declaration there is no choice to record and the sheet can "
            "be written outright. Filing a JADU as a Local-program project is "
            "a program error that adding drawings will not fix."
        ),
    ),
    "conversion_use_statement": DraftCapability(
        slot_id="conversion_use_statement",
        producer=Producer.BUILDER,
        rationale=(
            "What the converted space becomes, and the building's "
            "dwelling-unit count before and after. Both are facts you have "
            "already given. It reads like a formality and drives everything "
            "downstream — whether this is an ADU, whether §317 applies, and "
            "whether a change of occupancy is involved."
        ),
    ),
    "code_basis_2025": DraftCapability(
        slot_id="code_basis_2025",
        producer=Producer.BUILDER,
        rationale=(
            "A cover-sheet note naming the codes the design was prepared "
            "under, written from this city's own recorded code stack rather "
            "than from a number typed here. San Francisco states there is NO "
            "GRACE PERIOD: an application filed on or after 2026-01-01 is "
            "reviewed against the 2025 edition regardless of when the "
            "drawings were prepared, and a set still citing 2022 signals a "
            "stale template and invites a full-set recheck."
        ),
    ),
    "egress_and_light": DraftCapability(
        slot_id="egress_and_light",
        producer=Producer.BUILDER,
        rationale=(
            "A window schedule carrying NET CLEAR dimensions for every new "
            "sleeping room, per CRC R310, plus the natural light and "
            "ventilation areas. Drafted as a schedule to fill and check "
            "against the windows actually specified — nominal catalogue "
            "sizes are what fails this, because a nominal 4'0\" x 3'0\" unit "
            "does not give 5.7 sq ft of net clear opening."
        ),
        needs_from_you=(
            "Manufacturer net-clear opening dimensions for each egress window",
            "Finished sill height above the floor",
        ),
        satisfies_requirement=False,
    ),
    "conversion_egress": DraftCapability(
        slot_id="conversion_egress",
        producer=Producer.BUILDER,
        rationale=(
            "Same schedule as a new sleeping room in an addition: a CRC R310 "
            "emergency escape and rescue opening with net-clear dimensions, "
            "with ceiling height, natural light and ventilation stated for "
            "the habitable room. A converted garage is the case where "
            "ceiling height after a raised floor most often fails."
        ),
        needs_from_you=(
            "Manufacturer net-clear opening dimensions for the egress window",
            "Finished ceiling height after the floor build-up",
        ),
        satisfies_requirement=False,
    ),

    # ── San Francisco — drawings and analysis somebody else produces ─────────

    "adu_unit_standards": DraftCapability(
        slot_id="adu_unit_standards",
        producer=Producer.DESIGNER,
        rationale=(
            "A dimensioned demonstration on the drawings that the unit meets "
            "habitability standards — floor area, ceiling height, natural "
            "light and ventilation, and escape openings from any sleeping "
            "room. It is a drawing that proves a set of numbers, not the "
            "numbers on their own."
        ),
        needs_from_you=("Measured as-builts of the space being converted",),
    ),
    "jadu_size_and_kitchen": DraftCapability(
        slot_id="jadu_size_and_kitchen",
        producer=Producer.DESIGNER,
        rationale=(
            "Dimensioned proof that the JADU is within the state size limit, "
            "sits within the walls of the existing single-family dwelling, "
            "and has an efficiency kitchen — with the separate exterior entry "
            "and any interior connection shown."
        ),
        needs_from_you=("Measured as-builts showing the existing wall line",),
    ),
    "jadu_sanitation_arrangement": DraftCapability(
        slot_id="jadu_sanitation_arrangement",
        producer=Producer.DESIGNER,
        rationale=(
            "The bathroom arrangement shown on the floor plan, with the "
            "conclusion stated. This one fact decides whether an "
            "owner-occupancy requirement exists at all: AB 1154, effective "
            "2026-01-01, requires owner occupancy for a JADU ONLY where it "
            "shares sanitation facilities with the main dwelling. A JADU with "
            "its own bathroom carries no such requirement."
        ),
        needs_from_you=("Whether the JADU has its own bathroom or shares one",),
    ),
    "conversion_floor_and_moisture": DraftCapability(
        slot_id="conversion_floor_and_moisture",
        producer=Producer.DESIGNER,
        rationale=(
            "The floor assembly where the slab is cut or the floor raised. "
            "Sleepers and sill plates in contact with concrete must be "
            "preservative-treated or naturally durable per CRC R317, and the "
            "moisture protection has to be drawn rather than noted."
        ),
        needs_from_you=(
            "Existing slab elevation relative to the adjoining finished floor",
        ),
    ),
    "fire_separation": DraftCapability(
        slot_id="fire_separation",
        producer=Producer.DESIGNER,
        rationale=(
            "The rated assembly between the part of the garage that stays a "
            "garage and the new habitable space, including the door and every "
            "penetration. Only required where a portion remains a garage — a "
            "full conversion removes the separation question by removing the "
            "garage."
        ),
        needs_from_you=("Existing wall construction at the separation line",),
    ),
    "section_317_analysis": DraftCapability(
        slot_id="section_317_analysis",
        producer=Producer.DESIGNER,
        rationale=(
            "Whether Planning Code §317 applies, stated on the cover sheet "
            "even when the conclusion is that it does not. §317 catches "
            "projects removing housing by demolition, merger or conversion — "
            "and also alterations considered TANTAMOUNT TO DEMOLITION, a "
            "threshold extensive remodels reach without anyone calling them "
            "demolition. Crossing it moves the project to a Conditional Use "
            "hearing, which is a different approval path, not a longer one."
        ),
        needs_from_you=(
            "Percentages of existing exterior walls and framing to be removed",
        ),
    ),
    "green_building_compliance": DraftCapability(
        slot_id="green_building_compliance",
        producer=Producer.DESIGNER,
        # One entry, two scopes, and the rationale has to be true in both.
        #
        # CAPABILITIES is keyed by SLOT ID, so this text is shown for an ADU
        # and for a deck alike — and the deck checklist now asks for a
        # different document under the same id, because CALGreen's Chapter 4
        # mandatory measures are scoped to work that increases conditioned
        # area or volume. Writing this for the ADU case alone would put the
        # wrong instruction in front of a deck applicant, which is the same
        # slot-id drift that made a correct generator unreachable before.
        rationale=(
            "What CALGreen asks for depends on whether the work creates "
            "conditioned space. On an addition, ADU or conversion it is the "
            "residential mandatory-measures checklist; on a deck, which adds "
            "no conditioned area or volume, Chapter 4 does not attach and "
            "what remains is the construction-side compliance — waste "
            "reduction and stormwater during construction. San Francisco "
            "runs its own Green Building Code layered over CALGreen and "
            "exceeds the state baseline, so confirm the current local "
            "requirement for this scope rather than reusing a checklist from "
            "another California job."
        ),
        needs_from_you=(
            "Specified fixtures, appliances and finishes with their water and "
            "efficiency ratings, where the work creates conditioned space",
            "Your waste hauler and the intended diversion route, where it "
            "does not",
        ),
    ),
    "title24_energy_compliance": DraftCapability(
        slot_id="title24_energy_compliance",
        producer=Producer.ENGINEER,
        rationale=(
            "A registered CF1R from an energy consultant, with assumptions "
            "matching the drawings. San Francisco enforces Title 24 Part 6 "
            "exactly as the rest of California does and layers its own green "
            "requirements on top. A CF1R that contradicts the plans is a "
            "standard correction in every California jurisdiction."
        ),
        needs_from_you=(
            "Final window U-factor and SHGC, insulation values and HVAC "
            "equipment efficiencies",
        ),
    ),

    # ── San Francisco decks ──────────────────────────────────────────────────

    "deck_framing_and_connection": DraftCapability(
        slot_id="deck_framing_and_connection",
        producer=Producer.ENGINEER,
        rationale=(
            "Joist and beam sizes with spans, and the connection detail where "
            "the deck meets the building. The ledger is the single most "
            "common deck correction and the most common in-service failure — "
            "decks come away from houses at the ledger, not in the middle — "
            "so this is sealed work and nothing here stands in for it. San "
            "Francisco is a high-seismic region, which reaches the lateral "
            "connection as well as the gravity one."
        ),
        needs_from_you=(
            "Deck dimensions and the intended joist direction",
            "What the ledger attaches to — rim joist, concrete, or stucco "
            "over framing — and its condition",
        ),
        requires_seal=True,
    ),
    "deck_footings": DraftCapability(
        slot_id="deck_footings",
        producer=Producer.ENGINEER,
        rationale=(
            "Footing sizes and depths with the bearing capacity assumption "
            "stated. The assumption is the part that gets rejected: a footing "
            "schedule with no stated bearing value cannot be checked, and San "
            "Francisco's made ground and liquefaction zones mean the default "
            "presumptive value is not safe to assume everywhere in the city."
        ),
        needs_from_you=(
            "Soil bearing assumption, or a geotechnical report where the lot "
            "is in a mapped liquefaction or landslide zone",
        ),
        requires_seal=True,
    ),
    "deck_guards_and_stairs": DraftCapability(
        slot_id="deck_guards_and_stairs",
        producer=Producer.DESIGNER,
        rationale=(
            "Guard height and infill spacing with the load assumption stated, "
            "plus stair rise, run and handrail details. Two numbers here are "
            "routinely drawn from the model code and are wrong in California: "
            "the guard is 42 inches, not the IRC's 36, and the guard is "
            "required once the walking surface is more than 30 inches above "
            "what is below it. A detail drawn to the IRC is short by half a "
            "foot."
        ),
        needs_from_you=(
            "Finished deck height above existing grade at its highest point",
            "Whether there are stairs, and the total rise",
        ),
    ),

    # ── San Francisco — the owner's own paperwork ────────────────────────────

    "owner_agent_authorization": DraftCapability(
        slot_id="owner_agent_authorization",
        producer=Producer.APPLICANT,
        rationale=(
            "The Authorization of Agent section on page two of the "
            "application, signed by the owner where anyone else files. It "
            "must be DATED WITHIN THE PAST 30 DAYS at issuance, and it is "
            "checked at the counter rather than at plan review — so a stale "
            "authorization turns away an otherwise complete packet before "
            "anyone opens the drawings. Sign it late rather than early."
        ),
        needs_from_you=("The owner's signature, dated within the past 30 days",),
    ),
    "adu_notice_of_addition": DraftCapability(
        slot_id="adu_notice_of_addition",
        producer=Producer.APPLICANT,
        rationale=(
            "Notice of Addition of ADU(s) to affected residents, required by "
            "the SF Local program and served by you alongside §311 "
            "notification. The State program requires neither, which is one "
            "of the concrete differences between the two paths."
        ),
        needs_from_you=("The current resident list for the building",),
    ),
    "adu_rent_board_declaration": DraftCapability(
        slot_id="adu_rent_board_declaration",
        producer=Producer.APPLICANT,
        rationale=(
            "A declaration to the SF Rent Board, with the Costa-Hawkins "
            "regulatory agreement. A Local-program ADU is subject to San "
            "Francisco rent control; state law limits the City's ability to "
            "apply rent stabilization to some State-program units. This is "
            "the substantive reason the program choice is not paperwork "
            "preference."
        ),
        needs_from_you=("Owner signature on the regulatory agreement",),
    ),

    # ── San Francisco — determinations only the City makes ───────────────────

    "historic_determination": DraftCapability(
        slot_id="historic_determination",
        producer=Producer.AUTHORITY,
        rationale=(
            "A Certificate of Appropriateness, or a Historic Resource "
            "Evaluation where one is called for. Required for exterior "
            "alterations on any Article 10 landmark or contributory building "
            "in an Article 10 district, reviewed against the Secretary of "
            "the Interior's Standards; Article 11 governs the downtown "
            "conservation districts. A Category A or B rated property "
            "changing its front facade can trigger Historic Resource Review "
            "on its own."
        ),
        needs_from_you=(
            "The property's historic rating and district, from the Planning "
            "Department's Property Information Map",
        ),
    ),
    "section_311_notification": DraftCapability(
        slot_id="section_311_notification",
        producer=Producer.AUTHORITY,
        rationale=(
            "Planning runs the notification; what you produce is a schedule "
            "with room in it. Work increasing exterior dimensions in an RH or "
            "RM district opens a 30-day public review period in which any "
            "neighbour may request Discretionary Review — and the Planning "
            "Commission may take a project that satisfies every requirement "
            "of the Code, so full compliance is not a defence against the "
            "delay. State-program ADUs are exempt."
        ),
        needs_from_you=(
            "Thirty days in your schedule after Planning starts the notice, "
            "before you count on the permit",
            "Your zoning district, to confirm whether RH/RM notification "
            "applies at all",
        ),
    ),
    "site_permit_addenda_schedule": DraftCapability(
        slot_id="site_permit_addenda_schedule",
        producer=Producer.AUTHORITY,
        rationale=(
            "On the two-stage site permit path the schedule is prepared by "
            "your design team and APPROVED by DBI, and it is the approved "
            "version the submittal needs. No addendum package may be "
            "submitted before the site permit issues, and a project intending "
            "multiple addenda must have the schedule approved first and "
            "include it with each submission. The failure here is sequencing "
            "— the job stalls without a single drawing being wrong."
        ),
        needs_from_you=(
            "The intended addenda sequence from your architect or engineer",
        ),
    ),
}


class DraftStatus(str, Enum):
    PROPOSED = "proposed"       # generated, nobody has looked
    ACCEPTED = "accepted"       # a named human took responsibility for it
    REJECTED = "rejected"       # looked at and thrown out


@dataclass
class Draft:
    """
    One proposed sheet.

    `assumptions` is not decoration. It is the list of numbers the draft used
    that nobody actually stated, and it is the difference between a document
    and a guess wearing a document's clothes.
    """

    slot_id: str
    title: str
    #: Rendered lines / table rows, ready for the sheet renderer.
    blocks: list[dict[str, Any]] = field(default_factory=list)
    #: Fact keys the draft was computed from.
    derived_from: tuple[str, ...] = ()
    #: Facts that were assumed rather than stated, with the assumed value.
    assumptions: tuple[tuple[str, Any], ...] = ()
    #: What a human must check before this is submittable.
    verify_before_submitting: tuple[str, ...] = ()
    status: DraftStatus = DraftStatus.PROPOSED
    accepted_by: str = ""
    accepted_at: Optional[datetime] = None
    #: True when this is a coordination base rather than a finished sheet.
    schematic_only: bool = False

    @property
    def rests_on_assumptions(self) -> bool:
        return bool(self.assumptions)

    def to_payload(self) -> dict[str, Any]:
        return {
            "slot_id": self.slot_id,
            "title": self.title,
            "blocks": self.blocks,
            "derived_from": list(self.derived_from),
            # `reading` is the sentence; `key` and `value` stay for anything
            # that needs the raw pair.
            #
            # `handoff.py` learned this once — its own comment records that it
            # used to print "adds plumbing = None" and "lot area sqft = 7800"
            # to somebody's engineer — and the panel that renders the same list
            # in the app was never told. A tester read "building footprint
            # sqft = null" off an Austin FAR draft and "added gfa sqft = null"
            # off a NYC PW3. Two renderers, one fixed, and the broken one is
            # the one an applicant looks at every time.
            "assumptions": [
                {"key": k, "value": v, "reading": describe_assumption(k, v)}
                for k, v in self.assumptions
            ],
            "verify_before_submitting": list(self.verify_before_submitting),
            "status": self.status.value,
            "accepted_by": self.accepted_by,
            "accepted_at": self.accepted_at.isoformat() if self.accepted_at else None,
            "schematic_only": self.schematic_only,
            "rests_on_assumptions": self.rests_on_assumptions,
        }


class NotDraftable(Exception):
    """Raised when something asks the builder to draft what it will not draft."""

    def __init__(self, capability: DraftCapability) -> None:
        self.capability = capability
        super().__init__(
            f"{capability.slot_id} is produced by the {capability.producer.value}, "
            f"not the builder: {capability.rationale}"
        )


# ── Generators ───────────────────────────────────────────────────────────────
#
# Each takes the project and returns a Draft. They read facts through a helper
# that records whether a value was stated or assumed, so `assumptions` is built
# as a side effect of using a number rather than remembered separately.


class _FactReader:
    """Reads facts and remembers which ones it had to invent."""

    def __init__(self, project: PermitProject) -> None:
        self.project = project
        self.used: list[str] = []
        self.assumed: list[tuple[str, Any]] = []

    def __call__(self, key: str, default: Any = None) -> Any:
        value = self.project.facts.get(key)
        self.used.append(key)
        if value is None:
            self.assumed.append((key, default))
            return default
        source = self.project.facts.source_of(key)
        if source == Provenance.ASSUMED:
            self.assumed.append((key, value))
        return value


def _draft_permit_application(
    project: PermitProject, slot_id: str = "permit_application"
) -> Draft:
    f = _FactReader(project)
    route, work_class = _permit_application_profile(project)
    added_default = 0 if project.permit_type in {
        "bathroom_remodel",
        "kitchen_remodel",
    } else None
    rows = [
        ["Project address", str(f("address", "—"))],
        ["Permit / application route", route],
        ["Work class", work_class],
    ]
    # Floor area is a building-permit question. Austin's electrical permits do
    # not ask it, and printing "Proposed added floor area: TO BE SUPPLIED" on
    # an Auxiliary Power EP invents a blank for the applicant to worry about
    # filling — the same objection as naming a foundation plan on a kitchen
    # remodel, one row lower down.
    from .rules.austin import ELECTRICAL_PERMIT_TYPES

    is_electrical_permit = (
        project.jurisdiction == "austin"
        and project.permit_type in ELECTRICAL_PERMIT_TYPES
    )
    if not is_electrical_permit:
        # The unit count AFTER the work, and an ADU cannot default to one.
        #
        # This read `f("unit_count", 1)` for every permit type. On an addition
        # or a remodel a default of one is a reasonable guess; on an ADU it is
        # wrong by definition, because the entire project is the addition of a
        # dwelling unit. A San Francisco ADU application printed "Dwelling
        # units on lot (after): 1" — a field a reviewer reads, contradicting
        # the work class two rows above it.
        #
        # Two is not the fix either. San Francisco's Local ADU program is used
        # heavily on multi-unit buildings, so "existing 1 + 1" is a guess about
        # the existing count rather than a fact about the new unit. What IS
        # true for every ADU is that the count goes up by at least one, so
        # that is what an unanswered field says.
        # ASSUMED counts as unstated here. `unit_count` is seeded to 1 at
        # project creation with `Provenance.ASSUMED`, and that seed is what
        # printed the wrong number — so testing for None alone would have
        # fixed nothing. The seed is left in place deliberately: the envelope
        # math reads `unit_count` for density and FAR, and changing what every
        # project starts from to correct one row of one sheet is a much larger
        # blast radius than this row deserves.
        stated_units = (
            project.facts.get("unit_count")
            if project.facts.source_of("unit_count") != Provenance.ASSUMED
            else None
        )
        if project.permit_type in ("adu", "jadu") and stated_units is None:
            units_after = "TO BE STATED — one more than the existing count"
        else:
            units_after = str(f("unit_count", 1))
        rows += [
            ["Existing gross floor area", _sqft(f("existing_gfa_sqft"))],
            ["Proposed added floor area", _sqft(f("added_gfa_sqft", added_default))],
            ["Dwelling units on lot (after)", units_after],
        ]
    else:
        rows.append(
            ["Service size (existing → proposed)", "TO BE SUPPLIED, in amps"]
        )
    rows += [
        ["Year existing structure built", str(f("year_built", "—"))],
        ["Trade permits required", _trade_permits(project, f)],
    ]
    # The cost is a fact now, so the sheet can carry it — and must stop saying
    # it does not. A tester gave the contract price, watched the PW3 use it,
    # and read "confirm the estimated construction value, which this draft
    # omits" on the application sheet beside it.
    cost = project.facts.get("estimated_cost_usd")
    has_cost = isinstance(cost, (int, float)) and not isinstance(cost, bool)
    if has_cost:
        rows.append(["Estimated cost of work", f"${cost:,.0f}"])

    verify = [
        "Confirm the address exactly as it appears on the deed",
        (
            "Confirm the estimated construction value against your contract"
            if has_cost
            else "Confirm the estimated construction value, which this draft omits"
        ),
        "Confirm the contractor and licence numbers",
    ]
    if slot_id == "dob_now_job_filing":
        verify.insert(0, (
            "This is the DATA for the filing, not the filing. Only the "
            "Registered Design Professional acting as Applicant of Record can "
            "submit it in DOB NOW: Build."
        ))
    return Draft(
        slot_id=slot_id,
        title=f"{_application_title(project)} — draft data",
        blocks=[{"type": "table", "header": ["Field", "Value"], "rows": rows}],
        derived_from=tuple(f.used),
        assumptions=tuple(f.assumed),
        verify_before_submitting=tuple(verify),
    )


def _permit_application_profile(project: PermitProject) -> tuple[str, str]:
    """City/type-specific labels without borrowing another city's form class."""
    profiles = {
        ("austin", "addition"): (
            "R-434 Addition & Alterations",
            "Addition and remodel",
        ),
        ("austin", "garage_conversion"): (
            "Garage Conversion / Carport / Porch Enclosure application",
            "Garage conversion / interior remodel",
        ),
        ("austin", "adu"): (
            "Residential New Construction / Addition — confirm AB+C route",
            "Accessory dwelling unit",
        ),
        ("austin", "bathroom_remodel"): (
            "Residential Interior Remodel application",
            "Interior bathroom remodel",
        ),
        ("austin", "kitchen_remodel"): (
            "Residential Interior Remodel application",
            "Interior kitchen remodel",
        ),
        ("austin", "decks"): (
            "Residential Pool and/or Uncovered Deck application",
            "Pool and/or uncovered deck",
        ),
        # Both are ELECTRICAL permits, not building permits. Saying
        # "building permit" on either would describe the wrong filing, and
        # for standard rooftop PV there is no building permit at all.
        ("austin", "electrical_panel_upgrade"): (
            "Residential Electrical Permit — 'Upgrade' (utility side) or "
            "'Repair' (customer side)",
            "Electrical service / panel upgrade",
        ),
        ("austin", "solar_storage"): (
            "Residential Auxiliary Power Electrical Permit",
            "Solar / energy storage interconnection",
        ),
        ("nyc", "bathroom_remodel"): (
            "DOB NOW: Build — Alteration filing; confirm work type with applicant of record",
            "Interior bathroom remodel",
        ),
        ("nyc", "kitchen_remodel"): (
            "DOB NOW: Build — Alteration filing; confirm work type with applicant of record",
            "Interior kitchen remodel",
        ),
        ("nyc", "garage_conversion"): (
            "DOB NOW: Build — Alteration filing; confirm work type with applicant of record",
            "Garage conversion",
        ),
        ("nyc", "addition"): (
            "DOB NOW: Build — Alteration filing; confirm work type with applicant of record",
            "Building addition",
        ),
        ("nyc", "adu"): (
            "DOB NOW: Build — Alteration filing; confirm work type with applicant of record",
            "Additional dwelling unit",
        ),
    }
    known = profiles.get((project.jurisdiction, project.permit_type))
    if known is not None:
        return known

    from ..agents.jurisdictions import get_jurisdiction
    from ..agents.workflows import display_name_for

    spec = get_jurisdiction(project.jurisdiction)
    authority = spec.permit_authority if spec is not None else "the permitting authority"
    label = display_name_for(project.jurisdiction, project.permit_type)
    return f"Confirm route with {authority}", label or project.permit_type.replace("_", " ").title()


def _application_title(project: PermitProject) -> str:
    from ..agents.jurisdictions import display_name_for as city_name
    from ..agents.workflows import display_name_for as type_name

    city = city_name(project.jurisdiction)
    permit = type_name(project.jurisdiction, project.permit_type) or "Residential"
    return f"{city} {permit} permit application"


def _trade_permits(project: PermitProject, f: _FactReader) -> str:
    """A scoped declaration; jurisdictional filing/seal details stay for review."""
    # Read the inference's INPUTS through the fact reader too.
    #
    # The inference itself was right — a new bathroom means plumbing — but it
    # reached past `f` into `project.facts`, so the draft printed "Plumbing" in
    # the required trades while its own derived-from data still showed
    # `adds_plumbing = null`. The document contradicted itself on the same
    # page, and nothing recorded WHY plumbing was there.
    #
    # `_resolve_new_plumbing` in project.py owns this rule; this is its second
    # implementation, so it defers to it and only handles the reading.
    from .project import _resolve_new_plumbing

    plumbing = f("adds_plumbing")
    if plumbing is None:
        bathroom = f("adds_bathroom")
        kitchen = f("adds_kitchen")
        derived = _resolve_new_plumbing(project.facts)
        plumbing = derived if derived is not None else (
            bathroom is True or kitchen is True
        )
        # Record what was actually concluded, not the blank that was read.
        # Leaving the null in place is what put "adds_plumbing = null" on a
        # page that also said Plumbing was required.
        f.assumed = [
            (key, plumbing if key == "adds_plumbing" else value)
            for key, value in f.assumed
        ]

    trades: list[str] = []
    if project.permit_type in {
        "addition",
        "adu",
        "bathroom_remodel",
        "garage_conversion",
        "kitchen_remodel",
    }:
        trades.append("Electrical")
    if plumbing:
        trades.append("Plumbing")
    if project.permit_type in {
        "addition",
        "adu",
        "bathroom_remodel",
        "garage_conversion",
        "kitchen_remodel",
    }:
        trades.append("Mechanical")
    return ", ".join(trades) if trades else "TO BE CONFIRMED"


#: What each city calls its floor-area worksheet, and what it wants in it.
#:
#: The arithmetic is shared — `compute_envelope` already reads each city's
#: limits out of the registry — but the SHEET is not the same sheet. Austin's
#: tabulation is the deliverable; New York's Zoning Analysis also wants the ZR
#: district, the yards and the height envelope, none of which this computes.
#: So NYC gets the same table under its own name, explicitly as a base, and
#: `satisfies_requirement=False` keeps the requirement open. That is the
#: `site_plot_plan` pattern: real work worth accepting, not the filed sheet.
#: Keyed by (jurisdiction, requested slot id) because Austin has TWO of these:
#: `zoning_tabulations` on an addition and `unit_count_far_tabulation` on an
#: ADU, which is the same arithmetic under the name that checklist uses.
_ZONING_SLOT: dict[tuple[str, str], str] = {
    ("austin", "zoning_tabulations"): "Zoning Tabulations — draft",
    ("austin", "unit_count_far_tabulation"):
        "Unit Count + FAR / Impervious Cover Tabulation — draft",
    # A deck or pool adds cover without adding floor area, so the pool/deck
    # checklist asks for the cover half under its own name. Same arithmetic,
    # same envelope registry, third name for it.
    ("austin", "impervious_cover_tabulation"):
        "Impervious Cover Tabulation — draft",
}


def _draft_zoning_tabulations(
    project: PermitProject, slot_id: str = "zoning_tabulations"
) -> Draft:
    f = _FactReader(project)
    lot = f("lot_area_sqft")
    existing = f("existing_gfa_sqft")
    added = f("added_gfa_sqft")
    units = int(f("unit_count", 1) or 1)
    footprint = f("building_footprint_sqft")
    impervious = f("impervious_area_sqft")

    # `compute_envelope` defaults to Austin, which is right for every caller
    # that predates this and wrong for every caller after it. Passing the
    # project's own city is what stops a New York worksheet being computed
    # against Subchapter F — the leak this codebase has already paid for four
    # times over.
    jurisdiction = project.jurisdiction
    title = _ZONING_SLOT.get(
        (jurisdiction, slot_id), "Zoning Tabulations — draft"
    )

    env = compute_envelope(
        lot_area_sqft=lot, existing_gfa_sqft=existing, added_gfa_sqft=added,
        unit_count=units, building_footprint_sqft=footprint,
        impervious_area_sqft=impervious,
        jurisdiction=jurisdiction,
    )

    if env.blocked:
        rows = [["Cannot compute", ", ".join(env.missing_inputs).replace("_", " ")]]
    else:
        rows = [
            [c.name,
             f"{c.proposed:,.0f} {c.unit}",
             f"{c.limit:,.0f} {c.unit}",
             "—" if c.passes is None else ("clears" if c.passes else "OVER")]
            for c in env.checks
        ]
        rows.insert(0, [
            "Floor-to-area ratio (per unit)",
            f"{env.far_percent:.1f}%",
            f"{(env.gfa_allowance_sqft / env.lot_area_sqft) * 100:.0f}%",
            "clears" if env.far_percent <= (env.gfa_allowance_sqft / env.lot_area_sqft) * 100 else "OVER",
        ])

    verify = [
        "Confirm lot area against the plat or survey, not the tax record",
        "Confirm gross floor area is measured the way this city defines it",
        "Impervious cover must include driveway, patio, walks AND roof",
    ]
    notes = list(env.warnings)

    return Draft(
        slot_id=slot_id,
        title=title,
        blocks=[
            {"type": "table",
             "header": ["Item", "Proposed", "Allowed", "Status"], "rows": rows},
            {"type": "notes", "lines": notes},
        ],
        derived_from=tuple(f.used),
        assumptions=tuple(f.assumed),
        verify_before_submitting=tuple(verify),
    )


#: Which code the egress opening is measured against, per city.
#:
#: This note read "2024 IRC R310 as amended by City Code Ch. 25-12" —
#: unconditional, and Austin's. `egress_window_schedule` is also San José's
#: slot, so a California applicant was handed a schedule citing the
#: International Residential Code and a chapter of Austin's municipal code.
#: California adopts the CRC; there is no Ch. 25-12 in San José.
#:
#: The leak swept past it. `test_no_draft_names_another_city` matched on city
#: NAMES and agency names, and this sentence contains neither — the city is
#: present only as "City Code", and the giveaway is the code edition. Markers
#: there now include the code families for that reason.
#:
#: The minimums in the table above are deliberately NOT keyed: 5.7 sq ft, 24
#: inches, 20 inches and a 44-inch sill are identical in the IRC and the CRC.
#: Only the citation differs, so only the citation is per-city.
_EGRESS_CODE_NOTE: dict[str, str] = {
    "austin": "2024 IRC R310 as amended by Austin City Code Ch. 25-12.",
    "san_jose": "2025 CRC R310, as adopted by San José.",
    "san_francisco": (
        "2025 CRC R310, as amended by the San Francisco Building Code."
    ),
}

#: What each city's checklist calls this schedule.
_EGRESS_SLOT_TITLE: dict[str, str] = {
    "egress_window_schedule": "Egress Window Schedule — draft",
    "egress_and_light": (
        "Egress, Natural Light and Ventilation Schedule — draft"
    ),
    "conversion_egress": (
        "Egress and Light for the Converted Space — draft"
    ),
}


def _draft_egress_schedule(
    project: PermitProject, slot_id: str = "egress_window_schedule"
) -> Draft:
    """
    Egress schedule for new sleeping rooms.

    Drafts the *requirement* row with the code minimums and leaves the proposed
    unit blank when no window sizes were stated. A schedule with invented
    dimensions would be the single easiest way for this feature to put a wrong
    number in front of a reviewer.
    """
    f = _FactReader(project)
    windows = f("egress_windows", None)

    header = ["Mark", "Room", "Unit size", "Net clear opening",
              "Clear ht.", "Clear wd.", "Sill A.F.F."]
    minimums = ["min", "any sleeping room", "—", "5.7 sq ft",
                '24"', '20"', '44" max']
    if windows:
        rows = [minimums] + [
            [w.get("mark", "?"), w.get("room", "—"), w.get("size", "—"),
             w.get("net_clear", "—"), w.get("clear_height", "—"),
             w.get("clear_width", "—"), w.get("sill", "—")]
            for w in windows
        ]
    else:
        rows = [minimums, ["W-?", "(new sleeping room)", "TO BE SUPPLIED",
                           "TO BE SUPPLIED", "TO BE SUPPLIED",
                           "TO BE SUPPLIED", "TO BE SUPPLIED"]]

    notes = [
        "Net clear opening is the actual free area with the sash open — not "
        "the rough opening or the unit size.",
    ]
    citation = _EGRESS_CODE_NOTE.get(project.jurisdiction)
    if citation:
        notes.insert(0, citation)
    if slot_id in ("egress_and_light", "conversion_egress"):
        notes.append(
            "Habitable rooms also need natural light and ventilation: glazing "
            "at 8% of floor area and openable area at 4%, unless mechanical "
            "ventilation is provided and shown."
        )

    return Draft(
        slot_id=slot_id,
        title=_EGRESS_SLOT_TITLE.get(slot_id, "Egress Window Schedule — draft"),
        blocks=[
            {"type": "table", "header": header, "rows": rows},
            {"type": "notes", "lines": notes},
        ],
        derived_from=tuple(f.used),
        assumptions=tuple(f.assumed),
        verify_before_submitting=(
            "Net clear opening must be taken from the manufacturer's data, not "
            "computed from the nominal unit size",
            "Confirm sill height above FINISHED floor",
        ),
    )


def _draft_code_basis_note(project: PermitProject) -> Draft:
    """
    The cover-sheet note naming the codes this design was prepared under.

    Reads the city's own recorded code stack rather than spelling an edition
    here. That is the whole point of the slot: an edition typed into a
    generator is a fact that goes wrong while the file sits still, and San
    José advertised the 2022 CRC for seven months after the 2025 edition took
    effect with every test green, because nothing had *changed*.

    `JurisdictionSpec.code_basis` is already guarded by a check that fails on
    a DATE rather than on a diff — `test_code_basis_is_not_stale`. Rendering
    that value means this sheet inherits the guard instead of needing a second
    one that nobody remembers to bump.
    """
    from ..agents.jurisdictions import get_jurisdiction

    spec = get_jurisdiction(project.jurisdiction)
    rows = [
        ["Code basis", spec.code_basis],
        ["Verified against the City's published list", spec.code_basis_verified],
    ]
    return Draft(
        slot_id="code_basis_2025",
        title="Code Basis Note — draft for the cover sheet",
        blocks=[
            {"type": "table", "header": ["Item", "Value"], "rows": rows},
            {"type": "notes", "lines": [
                "San Francisco states there is NO GRACE PERIOD. An "
                "application filed on or after 2026-01-01 is reviewed against "
                "the 2025 edition regardless of when the drawings were "
                "prepared.",
                "A set still citing the 2022 codes reads as a stale template "
                "and invites a recheck of the whole set rather than a note.",
            ]},
        ],
        verify_before_submitting=(
            "Confirm the edition against the City's published code list on "
            "the day you file",
        ),
    )


def _draft_adu_program_declaration(project: PermitProject) -> Draft:
    """
    Which ADU program this is filed under, and what that choice carries.

    Drafted from the applicant's stated program rather than inferred. The two
    paths are not variants of one requirement: they differ on rent control, on
    neighbourhood notification and on who may appeal, so choosing for them
    would be choosing their requirements.
    """
    f = _FactReader(project)
    local = f("sf_adu_program_is_local", None)

    if local is True:
        program = "San Francisco Local program (Planning Code §207.1)"
    elif local is False:
        program = "State program (Gov. Code §66323)"
    else:
        program = "TO BE STATED — see the comparison below"

    rows = [
        ["Program", program],
        ["Rent control",
         "Local: subject to SF rent control via a Costa-Hawkins regulatory "
         "agreement.  State: the City's ability to apply rent stabilization "
         "is limited by state law."],
        ["§311 neighbourhood notification",
         "Local: applies where exterior dimensions increase in an RH or RM "
         "district.  State: exempt."],
        ["Notice of Addition to residents",
         "Local: required.  State: not required."],
    ]
    return Draft(
        slot_id="adu_program_declaration",
        title="ADU Program Declaration — draft",
        blocks=[
            {"type": "table", "header": ["Item", "Value"], "rows": rows},
            {"type": "notes", "lines": [
                "Without this stated, neither a reviewer nor this report can "
                "determine which requirements apply — which is why it is "
                "critical rather than administrative.",
            ]},
        ],
        derived_from=tuple(f.used),
        assumptions=tuple(f.assumed),
        verify_before_submitting=(
            "Confirm the program with Planning before the set is finalised — "
            "changing it later changes the document list",
        ),
    )


def _draft_jadu_program_declaration(project: PermitProject) -> Draft:
    """
    A JADU in San Francisco is State-program only.

    Unlike the ADU declaration there is no choice to record, so this one can
    be written outright rather than drafted from an answer.
    """
    rows = [
        ["Program", "State ADU program (Junior ADU)"],
        ["SF Local program", "Not available — the Local program does not "
                             "allow Junior ADUs."],
        ["Owner occupancy",
         "Required ONLY where the JADU shares sanitation facilities with the "
         "main dwelling (AB 1154, effective 2026-01-01). A JADU with its own "
         "bathroom carries no such requirement."],
    ]
    return Draft(
        slot_id="jadu_state_program_declaration",
        title="JADU Program Declaration — draft",
        blocks=[
            {"type": "table", "header": ["Item", "Value"], "rows": rows},
            {"type": "notes", "lines": [
                "Filing a JADU as a Local-program project is a program error, "
                "and no amount of added drawing corrects it.",
            ]},
        ],
        verify_before_submitting=(
            "Confirm whether the JADU shares a bathroom with the main "
            "dwelling — that answer decides whether owner occupancy applies",
        ),
    )


def _draft_conversion_use_statement(project: PermitProject) -> Draft:
    """
    What the converted space becomes, and the unit count either side of it.

    Reads like a formality and decides three other things: whether this is an
    ADU, whether Planning Code §317 applies, and whether a change of occupancy
    is involved.
    """
    f = _FactReader(project)
    becomes_adu = f("gc_becomes_adu", None)
    units_after = f("unit_count", None)

    if becomes_adu is True:
        use = "Accessory dwelling unit"
    elif becomes_adu is False:
        use = "Habitable space within the existing dwelling (not a separate unit)"
    else:
        use = "TO BE STATED"

    if isinstance(units_after, (int, float)):
        after = f"{int(units_after)}"
        before = f"{int(units_after) - 1}" if becomes_adu is True else after
    else:
        after = before = "TO BE STATED"

    rows = [
        ["Resulting use of the converted space", use],
        ["Dwelling units before", before],
        ["Dwelling units after", after],
        ["Change of occupancy", "U (garage) to R-3 for the converted area"],
    ]
    return Draft(
        slot_id="conversion_use_statement",
        title="Statement of Resulting Use and Unit Count — draft",
        blocks=[
            {"type": "table", "header": ["Item", "Value"], "rows": rows},
            {"type": "notes", "lines": [
                "A conversion that REMOVES a dwelling unit, rather than "
                "adding one, is a §317 matter and a different approval path. "
                "State the count either side even when it does not change.",
            ]},
        ],
        derived_from=tuple(f.used),
        assumptions=tuple(f.assumed),
        verify_before_submitting=(
            "Confirm the existing unit count against the Planning "
            "Department's records, not against what is there now — an "
            "unpermitted unit already on site changes the §317 answer",
            "Confirm the change of occupancy with DBI where any part of the "
            "garage remains a garage",
        ),
    )


def _draft_trade_permit_declaration(project: PermitProject) -> Draft:
    """
    Which trades this remodel has to declare on the application.

    Austin issues the electrical, plumbing and mechanical permits alongside the
    express building permit ONLY when the application declares them, and the
    research names undeclared trade scope as the most common interior-remodel
    delay. The facts that settle it are ones the chat already collects, so this
    is a real answer rather than a worksheet — but a trade left UNKNOWN is
    printed as UNKNOWN, never as "not required". Declaring nothing because
    nobody was asked is exactly the failure this sheet exists to prevent.
    """
    f = _FactReader(project)

    electrical = f("adds_electrical_work")
    plumbing = f("adds_plumbing")
    relocation = f("relocates_plumbing_fixtures")
    gas = f("does_gas_work")

    def _mark(value: Optional[bool]) -> str:
        if value is True:
            return "REQUIRED"
        if value is False:
            return "Not required"
        return "UNKNOWN — answer before filing"

    plumbing_needed: Optional[bool]
    if plumbing is True or relocation is True:
        plumbing_needed = True
    elif plumbing is False and relocation is False:
        plumbing_needed = False
    else:
        plumbing_needed = None

    rows = [
        ["Electrical", _mark(electrical),
         "New or altered circuits, receptacle spacing, AFCI/GFCI (2023 NEC)"],
        ["Plumbing", _mark(plumbing_needed),
         "New fixtures, or any fixture moving to a new location"],
        # No fact settles mechanical on its own. A bathroom almost always
        # needs exhaust ventilation and a kitchen usually does, but "almost
        # always" is not a declaration, and printing "Not required" because
        # nothing was asked is the exact hazard this sheet warns about.
        ["Mechanical", _mark(None),
         "Ventilation, exhaust and any change to conditioned-air distribution"],
        ["Gas", _mark(gas),
         "New or relocated gas appliance, or any change to gas piping"],
    ]

    unknowns = [r[0] for r in rows if r[1].startswith("UNKNOWN")]
    notes = [
        "Austin's Residential Interior Remodel application carries a "
        "\"Trade Permits Required\" field. Checking it lets the trade permits "
        "issue alongside the express building permit; leaving it blank is the "
        "most commonly cited cause of interior-remodel delay.",
        "Trade permits are pulled by the licensed trade contractors, not by "
        "the homeowner. This sheet declares the SCOPE; it does not pull them.",
    ]
    if unknowns:
        notes.append(
            "Unanswered and therefore undeclared: "
            + ", ".join(unknowns)
            + ". An undeclared trade is not a trade that is not required."
        )

    return Draft(
        slot_id="trade_permit_declaration",
        title="Trade Permits Declaration — draft",
        blocks=[
            {"type": "table",
             "header": ["Trade", "Declaration", "What makes it apply"],
             "rows": rows},
            {"type": "notes", "lines": notes},
        ],
        derived_from=tuple(f.used),
        assumptions=tuple(f.assumed),
        verify_before_submitting=(
            "Confirm each declared trade against the contractor's actual scope",
            "Mechanical is inferred from the rest of the scope and should be "
            "confirmed with the HVAC contractor",
        ),
    )


def _draft_scope_of_work(project: PermitProject) -> Draft:
    """
    The written scope, assembled from what the applicant actually said.

    Austin's interior-remodel application wants a narrative, and a narrative is
    the one deliverable here that is pure transcription of stated facts. Every
    line is a fact the chat collected; nothing is inferred, and anything not
    stated is absent rather than assumed — a scope of work that invents an item
    is worse than a short one.
    """
    f = _FactReader(project)

    stated: list[str] = []

    def _line(key: str, yes: str, no: Optional[str] = None) -> None:
        value = f(key)
        if value is True:
            stated.append(yes)
        elif value is False and no:
            stated.append(no)

    _line("adds_kitchen", "Kitchen remodel.")
    _line("adds_bathroom", "Bathroom remodel.")
    _line(
        "relocates_plumbing_fixtures",
        "Plumbing fixtures are being relocated.",
        "Plumbing fixtures remain in their existing locations.",
    )
    _line("adds_plumbing", "New plumbing is being run.")
    _line("adds_electrical_work", "Electrical work is in scope.")
    _line("does_gas_work", "Gas work is in scope.")
    _line(
        "removes_load_bearing_wall",
        "A load-bearing wall is being removed.",
        "No load-bearing walls are being removed.",
    )
    _line(
        "changes_windows_or_doors",
        "Window or exterior door openings are changing.",
    )
    _line(
        "exterior_envelope_change",
        "The work reaches the exterior envelope.",
        "All work stays inside the existing exterior walls.",
    )

    if not stated:
        stated.append(
            "Nothing has been stated about the scope yet. This sheet fills in "
            "as the questions are answered."
        )

    return Draft(
        slot_id="scope_of_work",
        title="Written Scope of Work — draft",
        blocks=[
            {"type": "notes", "lines": stated},
            {"type": "notes", "lines": [
                "Assembled only from answers given. An item that has not been "
                "discussed does not appear here, which means a short scope "
                "means a short conversation, not a small project.",
            ]},
        ],
        derived_from=tuple(f.used),
        assumptions=tuple(f.assumed),
        verify_before_submitting=(
            "Read it against the contractor's proposal and add anything the "
            "conversation did not cover",
        ),
    )


def _draft_capacity_figures_consistency(project: PermitProject) -> Draft:
    """
    The cross-document numbers that have to agree, and what we know of them.

    Austin Energy's Solar Permitting Manual says the capacity figures on the
    application "should match the attached DGPA, Wire Diagram, and Equipment
    Spec Sheets". That is a comparison across four documents, and we hold none
    of them — so this is the list of what to compare, with the one figure the
    chat has collected filled in. It carries `satisfies_requirement=False` for
    exactly that reason: naming the check is not performing it.

    Anything we generate and then read back is not evidence, which is why this
    sheet does not claim the figures agree. It says where they must.
    """
    f = _FactReader(project)
    capacity = f("total_der_capacity_kw_ac")
    stated = (
        f"{capacity:g} kW-ac (as stated in this conversation)"
        if isinstance(capacity, (int, float))
        else "NOT YET STATED"
    )

    rows = [
        ["Total DER inverter capacity (kW-ac)", stated],
        ["Solar array capacity (kW-dc)", "FROM THE WIRE DIAGRAM"],
        ["Inverter output (kW-ac)", "FROM THE EQUIPMENT SPEC SHEETS"],
        ["ESS energy (kWh) and output (kW-ac)", "FROM THE EQUIPMENT SPEC SHEETS"],
        ["Main DG disconnect rating (A)", "FROM THE WIRE DIAGRAM"],
    ]
    return Draft(
        slot_id="capacity_figures_consistency",
        title="Capacity Figures — cross-document check list",
        blocks=[
            {"type": "table",
             "header": ["Figure", "Where it comes from"], "rows": rows},
            {"type": "notes", "lines": [
                "The Solar Permitting Manual requires the figures on the "
                "application to match the DGPA, the wire diagram and the "
                "equipment spec sheets. A disagreement between any two of "
                "them is a correction cycle.",
                "This sheet lists what must agree. It does NOT verify that "
                "they do — the four documents are not in hand, and a check "
                "run against documents we generated ourselves would not be "
                "evidence of anything.",
                "kWh is battery ENERGY and kW-ac is OUTPUT. They are "
                "different numbers and the application asks for both.",
            ]},
        ],
        derived_from=tuple(f.used),
        assumptions=tuple(f.assumed),
        verify_before_submitting=(
            "Put the four documents side by side and confirm every figure "
            "above matches across all of them",
        ),
    )


def _draft_electrical_related_job(project: PermitProject) -> Draft:
    """
    The order the two NYC solar filings have to happen in.

    Solar always takes two permits — a construction work permit to the GC and
    an electrical permit to the LME — and the research calls the link between
    them the highest-value single check on this type. It is a pure sequencing
    defect: the electrical job number goes on the PW1 tab as a Related Job
    BEFORE the Alteration application is submitted, and if it does not, a PAA
    is needed before any permit can issue.

    This is a running order, not a document. It carries
    `satisfies_requirement=False` because the builder does not have your job
    numbers and cannot enter them — what it can do is make sure nobody
    discovers the ordering after submitting.
    """
    f = _FactReader(project)
    ess = f("has_energy_storage")

    steps = [
        ["1", "LME files the electrical application in DOB NOW",
         "Gets you the electrical job number everything below needs"],
        ["2", "Enter that job number as a Related Job on the PW1 tab",
         "BEFORE submitting the Alteration application"],
        ["3", "Submit the Alteration application (Job Type: Alteration, "
              "Work Type: Solar)",
         "Out of order, this needs a PAA to correct"],
        ["4", "Electrical permit is ISSUED",
         "The GC cannot request the solar work permit until it is"],
        ["5", "GC requests the construction work permit", "—"],
    ]
    notes = [
        "Two permits, always: a construction work permit to the general "
        "contractor and an electrical permit to the Licensed Master "
        "Electrician. Neither substitutes for the other.",
        "The Related Job link is the step people miss. It is cheap at the "
        "desk and expensive after submission, which is the whole reason it "
        "is worth checking before you file.",
        "Alteration filings do not touch the Certificate of Occupancy — this "
        "one ends in a Letter of Completion.",
        "The final inspection is performed by the APPLICANT (BB2018-008), "
        "not by a DOB inspector.",
    ]
    if ess is True:
        notes.append(
            "There is a battery in scope, so the FDNY Certificate of Approval "
            "for the product must exist before any site plan review happens. "
            "No COA, no review — that gate sits ahead of everything above."
        )
    elif ess is None:
        notes.append(
            "Nobody has said whether a battery is included. If one is, an "
            "FDNY Certificate of Approval for the product is required before "
            "any site plan review, which would move this order again."
        )

    return Draft(
        slot_id="electrical_related_job_link",
        title="Solar filing order — electrical job link",
        blocks=[
            {"type": "table",
             "header": ["Step", "Action", "Why the order matters"],
             "rows": steps},
            {"type": "notes", "lines": notes},
        ],
        derived_from=tuple(f.used),
        assumptions=tuple(f.assumed),
        verify_before_submitting=(
            "Confirm the electrical job number is on the PW1 Related Job tab "
            "before you submit the Alteration application",
        ),
    )


def _draft_energy_compliance(project: PermitProject) -> Draft:
    f = _FactReader(project)
    rows = [
        ["Ceiling", "R-38", "TO BE CONFIRMED"],
        ["Wood frame wall", "R-13 + R-5ci", "TO BE CONFIRMED"],
        ["Slab perimeter", "R-0", "TO BE CONFIRMED"],
        ["Fenestration U-factor", "0.40 max", "TO BE CONFIRMED"],
        ["Fenestration SHGC", "0.25 max", "TO BE CONFIRMED"],
        ["Duct insulation (unconditioned space)", "R-8", "TO BE CONFIRMED"],
    ]
    return Draft(
        slot_id="energy_compliance_iecc",
        title="Energy Compliance — 2024 IECC prescriptive, draft",
        blocks=[
            {"type": "table",
             "header": ["Assembly", "Required (CZ 2A)", "Proposed"], "rows": rows},
            {"type": "notes", "lines": [
                "Austin adopts the 2024 IECC under City Code Ch. 25-12. There is "
                "no Title 24 or CALGreen path here.",
                "Air sealing per R402.4, blower door at or below 5.0 ACH50.",
                "Duct testing per R403.3.5.",
                "Prescriptive path only. A performance-path project needs "
                "modelling software and is outside what this drafts.",
            ]},
        ],
        derived_from=tuple(f.used),
        assumptions=tuple(f.assumed),
        verify_before_submitting=(
            "Proposed column must be filled from the actual assemblies and "
            "window product data",
            "Confirm the project is taking the prescriptive path",
        ),
    )


#: The six things a Tenant Protection Plan must address, per AC 28-104.8.4.
#:
#: Taken from the NYC checklist's own description of the slot, which is the
#: sourced artifact in this repo — not from recollection. The headings are the
#: statute's; the questions under each are what the RDP has to be told in order
#: to write that section, and they are questions rather than assertions on
#: purpose. This worksheet collects; it does not decide.
_TPP_SECTIONS: tuple[tuple[str, str], ...] = (
    ("Egress",
     "Which exit does each occupied unit use while work is under way, and is "
     "any part of it inside the work area at any stage?"),
    ("Fire safety",
     "How are alarms, extinguishers and any temporary partitions maintained, "
     "and who checks them at the end of each working day?"),
    ("Structural safety",
     "Is any structural element altered, shored or temporarily removed while "
     "the building is occupied?"),
    ("Health requirements",
     "Dust, fumes and debris control, and the disposal route for construction "
     "waste that keeps it out of occupied space."),
    ("Housing standards",
     "How heat, hot water, gas, electricity and water are maintained to every "
     "occupied unit, and the notice given before any planned interruption."),
    ("Noise",
     "Working hours, and compliance with the Noise Code where work runs "
     "outside them."),
)


def _draft_tenant_protection_plan(project: PermitProject) -> Draft:
    """
    The owner's half of a Tenant Protection Plan, as a worksheet.

    The TPP itself is signed by BOTH the Registered Design Professional and the
    owner, and is approved after job approval and before permit issuance — so
    this is emphatically not it, and `satisfies_requirement=False` keeps the
    requirement open. What it is: the six statutory sections with the facts the
    applicant has already stated filled in, and the question each section still
    needs answered, in the form the RDP will ask for them.

    That is the whole complaint a tester made about New York — twelve documents
    that need somebody else and nothing the homeowner can do while they wait.
    Answering these six questions is work that has to happen anyway, it does
    not need a licence, and it is the difference between an RDP starting from a
    blank page and starting from a brief.
    """
    f = _FactReader(project)
    units = f("unit_count", 1)
    occupied = f("occupied_during_construction")
    structural = project.facts.get("removes_load_bearing_wall")
    plumbing = project.facts.get("adds_plumbing")
    electrical = project.facts.get("adds_electrical_work")

    known = [
        ["Building stays occupied during construction",
         "Yes" if occupied else ("No" if occupied is False else "not yet stated")],
        ["Dwelling units on the lot", str(units)],
        ["Structural element altered or removed",
         "Yes" if structural else ("No" if structural is False else "not yet stated")],
        ["Plumbing work (possible water interruption)",
         "Yes" if plumbing else ("No" if plumbing is False else "not yet stated")],
        ["Electrical work (possible power interruption)",
         "Yes" if electrical else ("No" if electrical is False else "not yet stated")],
    ]

    return Draft(
        slot_id="tenant_protection_plan",
        title="Tenant Protection Plan — owner's worksheet (draft)",
        blocks=[
            {"type": "table",
             "header": ["What you have told us", "Answer"], "rows": known},
            {"type": "table",
             "header": ["Section (AC 28-104.8.4)", "What your RDP needs from you"],
             "rows": [[name, question] for name, question in _TPP_SECTIONS]},
            {"type": "notes", "lines": [
                "This worksheet is not the Tenant Protection Plan. The plan "
                "itself is signed by both the Registered Design Professional "
                "and the owner, and is approved after job approval and before "
                "the permit is issued.",
                "Local Law 154 of 2017 requires 72 hours' written notice to "
                "DOB before work starts.",
                "Local Law 106 of 2019 governs the Notice to Occupants.",
            ]},
        ],
        derived_from=tuple(f.used),
        assumptions=tuple(f.assumed),
        verify_before_submitting=(
            "Your RDP writes and signs the plan — this is the brief for it",
            "Confirm which units are occupied, and for which parts of the work",
            "Confirm the notice you will give before any utility interruption",
        ),
    )


def _draft_cost_affidavit(project: PermitProject) -> Draft:
    """
    PW3 data — the declared cost of the work and the job it belongs to.

    The cost drives the filing fee, and in the floodplain it feeds the
    substantial-improvement calculation, so it is not a formality. It is also
    the one number on this sheet the builder cannot derive: it comes from a
    signed contract or an itemised estimate. Stated, it is transcribed; unknown,
    it is named as the single outstanding field rather than guessed at.
    """
    f = _FactReader(project)
    cost = project.facts.get("estimated_cost_usd")
    rows = [
        ["Project address", str(f("address", "—"))],
        ["Work class", _permit_application_profile(project)[1]],
        ["Declared cost of the work",
         f"${cost:,.0f}" if isinstance(cost, (int, float)) else "TO BE SUPPLIED"],
        ["Proposed added floor area", _sqft(f("added_gfa_sqft"))],
        ["Dwelling units on the lot (after)", str(f("unit_count", 1))],
    ]
    notes = [
        "The declared cost drives the DOB filing fee and is verified at "
        "sign-off, so a figure that does not match the contract is a problem "
        "later rather than a saving now.",
    ]
    if project.facts.get("in_or_near_floodplain"):
        notes.append(
            "This property is in or near the floodplain, where the declared "
            "cost also feeds the substantial-improvement calculation — the "
            "test that decides whether the whole building must be brought into "
            "flood compliance."
        )
    if not isinstance(cost, (int, float)):
        notes.append(
            "No cost has been stated yet. It comes from your signed contract "
            "or an itemised estimate; the builder will not guess it."
        )

    return Draft(
        slot_id="cost_affidavit",
        title="Cost Affidavit (PW3) — draft data",
        blocks=[
            {"type": "table", "header": ["Field", "Value"], "rows": rows},
            {"type": "notes", "lines": notes},
        ],
        derived_from=tuple(f.used),
        assumptions=tuple(f.assumed),
        verify_before_submitting=(
            "The declared cost must match your contract or itemised estimate",
            "The PW3 is filed with the job by the Applicant of Record",
            "Cost is verified again at sign-off",
        ),
    )


#: Plot-plan notes that are true in ONE city, keyed on that city.
#:
#: These lines used to sit unconditional in a generator every city reaches, and
#: they were Austin's. A San José garage conversion rendered "Austin requires a
#: to-scale plot plan" and "A revised plot plan must be re-stamped by Austin
#: Water before the building permit can proceed" — on a sheet for a California
#: homeowner, naming a utility with no jurisdiction in the state and a stamp
#: they cannot obtain from anyone.
#:
#: Deliberately NOT exhaustive and deliberately NOT defaulted. A city with
#: nothing verified to say here contributes no line, because the alternative
#: — writing a plausible sentence per city so the table looks complete — is
#: how the Austin line got here. The two generic lines above every entry carry
#: what is true anywhere; everything in this table had to be established for
#: that city first. `test_no_site_plan_draft_names_another_city` sweeps it.
_SITE_PLAN_CITY_NOTES: dict[str, tuple[str, ...]] = {
    "austin": (
        "Austin requires a to-scale plot plan with every setback dimensioned "
        "on a leader line to the property line.",
        "A revised plot plan must be re-stamped by Austin Water before the "
        "building permit can proceed.",
    ),
    "san_jose": (
        "San José reviews the plan set through SJePlans, started at "
        "SJPermits.org.",
        "Water service is not citywide — three retailers split San José by "
        "address, and the Fire Bureau's flow letter comes from whichever one "
        "serves this parcel. Confirm it before the set is finalised.",
    ),
}


def _draft_schematic_site_plan(
    project: PermitProject, slot_id: str = "site_plot_plan"
) -> Draft:
    """
    A schematic site plan — a base to redline, explicitly not a survey.

    Austin's plot plan must be to scale with dimensioned setbacks carried on
    leader lines, and boundary positions come from a survey or plat. What this
    can honestly do is lay out the stated dimensions so the designer starts from
    arithmetic that already checks out, rather than from a blank sheet.
    """
    f = _FactReader(project)
    lot = f("lot_area_sqft")
    footprint = f("building_footprint_sqft")
    added = f("added_gfa_sqft")

    rows = [
        ["Lot area", _sqft(lot)],
        ["Existing building footprint", _sqft(footprint)],
        ["Proposed addition footprint", _sqft(added)],
        ["Front setback", "TO BE DIMENSIONED"],
        ["Side setbacks", "TO BE DIMENSIONED"],
        ["Rear setback", "TO BE DIMENSIONED"],
    ]
    if slot_id == "site_plan_service_location":
        rows.append(["Electric service point", "TO BE LOCATED"])
        rows.append(["Meter location", "TO BE LOCATED"])
    return Draft(
        slot_id=slot_id,
        title="Site Plan — SCHEMATIC, coordination base only",
        blocks=[
            {"type": "table", "header": ["Item", "Value"], "rows": rows},
            {"type": "notes", "lines": [
                "SCHEMATIC ONLY. Boundary positions are not surveyed and no "
                "dimension on this sheet may be scaled.",
                "The permit set needs a to-scale plot plan with every setback "
                "dimensioned on a leader line to the property line.",
                *_SITE_PLAN_CITY_NOTES.get(project.jurisdiction, ()),
            ]},
        ],
        derived_from=tuple(f.used),
        assumptions=tuple(f.assumed),
        verify_before_submitting=(
            "Replace with a to-scale plot plan built on a survey or plat",
            "Dimension every setback with a leader to the property line",
            "Show easements, driveway and any right-of-way work",
        ),
        schematic_only=True,
    )





def _sqft_plain(value) -> str:
    """"180 sq ft", not "180.0 sq ft" — same reason as `_feet`."""
    return f"{value:g} sq ft" if isinstance(value, (int, float)) else "—"


def _feet(value) -> str:
    """
    "8 ft", not "8.0 ft".

    Extraction yields floats, so every measurement arrived with a trailing .0
    and printed that way on sheets a person reads. Harmless and machine-ish;
    a drawing note says 8 ft. Non-integers keep their decimal — 7.5 ft is 7.5.
    """
    if not isinstance(value, (int, float)):
        return "TO BE MEASURED"
    return f"{value:g} ft"


def _draft_cellar_basement_determination(project: PermitProject) -> Draft:
    """
    Basement or cellar — the arithmetic, and what it costs to be wrong.

    NYC's definition is a ratio, not a label: a BASEMENT has at least half its
    height above curb level, a CELLAR has more than half below. The consequence
    is absolute — City of Yes permits a basement apartment as an ADU typology
    and does not permit a cellar one, and a cellar is not a story.

    Worth drafting precisely because the applicant's own word for the space is
    the thing in dispute. Almost everybody calls it a basement. The checklist
    says "the drawing governs, not the label", and this is the cheapest
    possible moment to find out the drawing will disagree — before anyone is
    paid to draw a section.

    `satisfies_requirement=False`: the filed artifact is a section by the RDP
    showing the curb-level relationship. This is the determination and the two
    numbers behind it, which is the brief for that section rather than the
    section.
    """
    f = _FactReader(project)
    height = project.facts.get("below_grade_ceiling_height_ft")
    above = project.facts.get("below_grade_height_above_curb_ft")

    verdict = "NOT YET DETERMINED"
    detail = (
        "Both measurements are needed before this can be answered. Neither is "
        "guessed at here: the answer decides whether a dwelling unit is legal "
        "in this space, and a confident wrong answer is worse than an open "
        "question."
    )
    fraction_row = "—"

    if isinstance(height, (int, float)) and isinstance(above, (int, float)) and height > 0:
        f.used.append("below_grade_ceiling_height_ft")
        f.used.append("below_grade_height_above_curb_ft")
        share = float(above) / float(height)
        fraction_row = f"{share * 100:.0f}% of the height is above curb level"
        if float(above) > float(height):
            verdict = "MEASUREMENTS DISAGREE"
            detail = (
                f"The height above curb ({above} ft) exceeds the total "
                f"floor-to-ceiling height ({height} ft), which cannot be true "
                f"of the same space. One of the two was measured from a "
                f"different reference — re-measure before relying on either."
            )
        elif share >= 0.5:
            verdict = "BASEMENT"
            detail = (
                "At least half the height is above curb level, so this is a "
                "basement. A basement MAY contain a dwelling unit, and City of "
                "Yes allows a basement apartment as an ADU typology. It still "
                "has to satisfy habitability — light, air, ceiling height and "
                "egress — which is a separate requirement on this checklist."
            )
        else:
            verdict = "CELLAR"
            detail = (
                "More than half the height is below curb level, so this is a "
                "cellar. A cellar generally MAY NOT contain a dwelling unit, "
                "and City of Yes does not permit a cellar apartment. A cellar "
                "is also not a story, which changes the zoning analysis. If "
                "the project depends on a unit in this space, that is a "
                "problem to solve now rather than after drawings."
            )

    rows = [
        ["Project address", str(f("address", "—"))],
        ["Floor-to-ceiling height", _feet(height)],
        ["Height above curb level", _feet(above)],
        ["Proportion above curb", fraction_row],
        ["Determination", verdict],
    ]

    return Draft(
        slot_id="cellar_basement_determination",
        title="Basement vs. Cellar Determination (draft)",
        blocks=[
            {"type": "table", "header": ["Item", "Value"], "rows": rows},
            {"type": "notes", "lines": [
                detail,
                "NYC defines a basement as having at least half its height "
                "above curb level, and a cellar as having more than half "
                "below.",
                "This worksheet is not the filed artifact. The curb-level "
                "relationship is shown on a section drawn by your Registered "
                "Design Professional, and that drawing governs — not this "
                "determination and not the word anyone uses for the space.",
            ]},
        ],
        derived_from=tuple(f.used),
        assumptions=tuple(f.assumed),
        verify_before_submitting=(
            "Have both heights measured rather than estimated",
            "Confirm the curb level your measurement is taken from",
            "Your RDP shows the relationship on a section",
        ),
    )



#: The four habitability tests, and what settles each.
#:
#: Thresholds live in `app/builder/rules/nyc.py`, read out of NYC Building Code
#: 2022 Chapter 12 and recorded in docs/research/nyc_permits.md. They are NOT
#: restated here — a second copy of a code number is how a $10 CTA reached 14
#: Austin guides — and they were researched rather than recalled because NYC
#: amends the model code upward on two of the three. Every IBC figure is wrong
#: for New York: light is 10% where the IBC says 8%, habitable ventilation 5%
#: where it says 4%.
_HABITABILITY_UNMEASURED: tuple[tuple[str, str], ...] = (
    (
        "Natural light",
        "Glazed area of each room, and its floor area.",
    ),
    (
        "Ventilation",
        "Openable area of each room, or the mechanical system replacing it.",
    ),
    (
        "Means of egress",
        "Egress is a route, not a ratio — occupancy, travel distance, the path "
        "out of the building, and whether a second means is required here. "
        "Stays with your design professional.",
    ),
)


def _draft_habitability_compliance(project: PermitProject) -> Draft:
    """
    Habitability, checked where it can be and briefed where it cannot.

    This started as a brief with no thresholds, because the repo carried none
    for New York and inventing them would have put a fabricated code figure in
    front of a designer. The provisions are now sourced
    (docs/research/nyc_permits.md), so the one test whose inputs the builder
    already collects — ceiling height — is a real pass/fail. Light and
    ventilation need room-by-room areas nobody has been asked for yet and stay
    briefed. Egress is a route and stays with the RDP permanently.

    The ceiling threshold DEPENDS ON BUILDING TYPE, which is the subtle part.
    A habitable room is 8 ft; a habitable room in the basement of a one- or
    two-family dwelling is 7 ft. That is a full foot, and getting it wrong in
    the strict direction fails a compliant room and sends somebody to dig out a
    floor they did not need to touch. When the building type is unknown, both
    are shown with their conditions rather than one being assumed.
    """
    from .rules import nyc as nyc_rules

    f = _FactReader(project)
    height = project.facts.get("below_grade_ceiling_height_ft")
    above = project.facts.get("below_grade_height_above_curb_ft")
    one_or_two_family = project.facts.get("is_one_or_two_family")

    cite = nyc_rules.HABITABILITY_CITATIONS
    general = nyc_rules.MIN_CEILING_HABITABLE_FT
    basement_1_2 = nyc_rules.MIN_CEILING_BASEMENT_1_2_FAMILY_FT

    # ── ceiling height: the one that can be decided ──────────────────────────
    if not isinstance(height, (int, float)):
        ceiling_known = "—"
        ceiling_verdict = (
            f"Not measured. Habitable rooms need {general:g} ft "
            f"({cite['ceiling_height']}); a habitable room in the basement of a "
            f"one- or two-family dwelling needs {basement_1_2:g} ft."
        )
    else:
        f.used.append("below_grade_ceiling_height_ft")
        ceiling_known = f"{_feet(height)} measured"
        if one_or_two_family is True:
            limit = basement_1_2
            basis = (
                f"{limit:g} ft — habitable room in the basement of a one- or "
                f"two-family dwelling ({cite['ceiling_height']})"
            )
        elif one_or_two_family is False:
            limit = general
            basis = f"{limit:g} ft — habitable rooms ({cite['ceiling_height']})"
        else:
            limit = None
            basis = (
                f"{general:g} ft for habitable rooms, or {basement_1_2:g} ft if "
                f"this is the basement of a one- or two-family dwelling "
                f"({cite['ceiling_height']}). Which applies depends on the "
                f"building type, which you have not told us."
            )

        if limit is None:
            if float(height) >= general:
                ceiling_verdict = f"MEETS either limit — {basis}"
            elif float(height) >= basement_1_2:
                ceiling_verdict = (
                    f"DEPENDS ON BUILDING TYPE — {_feet(height)} clears the "
                    f"{basement_1_2:g} ft basement figure but not the "
                    f"{general:g} ft general one. {basis}"
                )
            else:
                ceiling_verdict = f"BELOW either limit — {basis}"
        elif float(height) >= limit:
            ceiling_verdict = f"MEETS {basis}"
        else:
            short = limit - float(height)
            ceiling_verdict = (
                f"BELOW — short by {short:g} ft against {basis}"
            )

    # ── light and ventilation: ratios against the room's own floor area ──────
    #
    # Per ROOM, which is what BC 1205.2.1 and 1203.5.1.2.1 say. Computed only
    # when the room's floor area is known, because a ratio needs a denominator
    # and defaulting one would decide the test rather than run it.
    floor_area = project.facts.get("habitable_room_floor_area_sqft")
    glazed = project.facts.get("habitable_room_glazed_area_sqft")
    openable = project.facts.get("habitable_room_openable_area_sqft")
    has_floor = isinstance(floor_area, (int, float)) and floor_area > 0
    if has_floor:
        f.used.append("habitable_room_floor_area_sqft")

    def _ratio_row(label, measured, share, citation, fact_key, noun):
        """One of the two ratio tests, or an honest account of why not."""
        if not isinstance(measured, (int, float)):
            return [
                label,
                "—",
                f"At least {share:.0%} of the room's floor area ({citation}). "
                f"The {noun} has not been measured.",
            ]
        f.used.append(fact_key)
        if not has_floor:
            return [
                label,
                _sqft_plain(measured),
                f"At least {share:.0%} of the room's floor area ({citation}). "
                f"The room's floor area has not been given, so there is nothing "
                f"to take a percentage of.",
            ]
        need = float(floor_area) * share
        actual = float(measured) / float(floor_area)
        status = "MEETS" if float(measured) >= need else "BELOW"
        detail = (
            f"{status} — {_sqft_plain(measured)} is {actual:.1%} of "
            f"{_sqft_plain(floor_area)}; {share:.0%} means "
            f"{_sqft_plain(need)} ({citation})"
        )
        if status == "BELOW":
            detail += f". Short by {_sqft_plain(need - float(measured))}"
        return [label, _sqft_plain(measured), detail]

    rows = [["Ceiling height", ceiling_known, ceiling_verdict]]
    rows.append(_ratio_row(
        "Natural light", glazed, nyc_rules.MIN_NATURAL_LIGHT_SHARE,
        cite["natural_light"], "habitable_room_glazed_area_sqft", "glazed area",
    ))
    rows.append(_ratio_row(
        "Ventilation", openable, nyc_rules.MIN_NATURAL_VENTILATION_SHARE,
        cite["ventilation"], "habitable_room_openable_area_sqft", "openable area",
    ))
    rows.append([
        "Means of egress", "—",
        "Egress is a route, not a ratio — occupancy, travel distance, the path "
        "out of the building, and whether a second means is required here. "
        "Stays with your design professional.",
    ])

    notes = [
        "Light and ventilation are ratios against the floor area of THE ROOM "
        "SERVED, so this sheet tests one room — the below-grade one you "
        "described. Every other habitable room is judged on its own numbers, "
        "and a unit passes only when all of them do. Passing here is not "
        "passing for the unit.",
        "Glazed area and openable area are different numbers and are asked for "
        "separately. A fixed pane has glass and opens nothing; a double-hung "
        "opens about half of its. Deriving one from the other would invent the "
        "figure that decides the ventilation test.",
        "Measurement is finished floor to the finished underside of the "
        "ceiling or ceiling beams, not to the joists.",
        nyc_rules.LL49_PROGRAM_AREA_NOTE,
    ]

    if isinstance(height, (int, float)) and isinstance(above, (int, float)) and height > 0:
        if float(above) <= float(height) and float(above) / float(height) < 0.5:
            notes.insert(
                0,
                "Before any of these: your measurements make this space a "
                "CELLAR, and City of Yes does not allow a cellar apartment as "
                "an ADU typology. If the plan is a unit here, habitability is "
                "not the obstacle — the determination is. See the Basement vs. "
                "Cellar Determination.",
            )

    return Draft(
        slot_id="habitability_compliance",
        title="Habitability — light, air, ceiling height, egress (draft)",
        blocks=[
            {"type": "table",
             "header": ["Test", "Measured", "Limit and status"],
             "rows": rows},
            {"type": "notes", "lines": notes},
        ],
        derived_from=tuple(f.used),
        assumptions=tuple(f.assumed),
        verify_before_submitting=(
            "Confirm whether this is a one- or two-family dwelling — it moves "
            "the ceiling limit by a foot",
            "Room-by-room floor, glazed and openable areas still have to be measured",
            "Egress is judged for the route out of the building, not the room",
        ),
    )


_GENERATORS: dict[str, Callable[[PermitProject], Draft]] = {
    "permit_application": _draft_permit_application,
    # One generator, three names. The arithmetic is shared and
    # `compute_envelope` reads each city's limits out of the registry; what
    # differs is what the sheet is called and what it still needs on top.
    "zoning_tabulations": _draft_zoning_tabulations,
    "unit_count_far_tabulation": partial(
        _draft_zoning_tabulations, slot_id="unit_count_far_tabulation"
    ),
    # NYC's PW1 worksheet. `_permit_application_profile` already carried a
    # DOB NOW: Build entry for all five NYC permit types — written, correct,
    # and unreachable, because NYC's slot is called `dob_now_job_filing` and
    # the registry is keyed by slot id.
    "dob_now_job_filing": partial(
        _draft_permit_application, slot_id="dob_now_job_filing"
    ),
    "tenant_protection_plan": _draft_tenant_protection_plan,
    "cost_affidavit": _draft_cost_affidavit,
    "cellar_basement_determination": _draft_cellar_basement_determination,
    "habitability_compliance": _draft_habitability_compliance,
    "egress_window_schedule": _draft_egress_schedule,
    # San Francisco names the same schedule twice, once for a new habitable
    # room in an addition and once for a converted garage. Same code minimums,
    # different sheet name and one extra note about light and ventilation.
    "egress_and_light": partial(
        _draft_egress_schedule, slot_id="egress_and_light"
    ),
    "conversion_egress": partial(
        _draft_egress_schedule, slot_id="conversion_egress"
    ),
    "code_basis_2025": _draft_code_basis_note,
    "adu_program_declaration": _draft_adu_program_declaration,
    "jadu_state_program_declaration": _draft_jadu_program_declaration,
    "conversion_use_statement": _draft_conversion_use_statement,
    "energy_compliance_iecc": _draft_energy_compliance,
    "site_plot_plan": _draft_schematic_site_plan,
    "trade_permit_declaration": _draft_trade_permit_declaration,
    "scope_of_work": _draft_scope_of_work,
    "impervious_cover_tabulation": partial(
        _draft_zoning_tabulations, slot_id="impervious_cover_tabulation"
    ),
    # Austin's two electrical permits. Same application generator, different
    # form name and work class — `_permit_application_profile` carries both so
    # neither describes itself as a building permit.
    "electrical_permit_application": partial(
        _draft_permit_application, slot_id="electrical_permit_application"
    ),
    "aux_power_ep_application": partial(
        _draft_permit_application, slot_id="aux_power_ep_application"
    ),
    "site_plan_service_location": partial(
        _draft_schematic_site_plan, slot_id="site_plan_service_location"
    ),
    "capacity_figures_consistency": _draft_capacity_figures_consistency,
    "electrical_related_job_link": _draft_electrical_related_job,
}


def _sqft(value: Any) -> str:
    try:
        return f"{float(value):,.0f} sq ft"
    except (TypeError, ValueError):
        return "TO BE SUPPLIED"


# ── The gate ─────────────────────────────────────────────────────────────────


def capability_for(slot_id: str) -> Optional[DraftCapability]:
    return CAPABILITIES.get(slot_id)


def draft_slot(project: PermitProject, slot_id: str) -> Draft:
    """
    Produce a draft, or refuse with the reason and who to call instead.

    Raises `NotDraftable` rather than returning an empty draft. A caller that
    gets a Draft object back must be able to trust that something was actually
    drafted.
    """
    capability = CAPABILITIES.get(slot_id)
    if capability is None:
        raise KeyError(
            f"{slot_id} has no declared drafting capability. Add one to "
            f"CAPABILITIES — a slot that is undraftable by omission is an "
            f"oversight, not a decision."
        )
    if not capability.draftable:
        raise NotDraftable(capability)

    # A BUILDER capability with no generator is a promise the product cannot
    # keep, and the bare KeyError this used to raise named only the slot id.
    # Marking San Francisco's slots draftable surfaced six of them at once;
    # the message now says which half of the pair is missing.
    generator = _GENERATORS.get(slot_id)
    if generator is None:
        raise KeyError(
            f"{slot_id} is declared BUILDER in CAPABILITIES but has no "
            f"entry in _GENERATORS. Either write the generator or change the "
            f"producer — a slot the builder offers to draft and then cannot "
            f"is worse than one it never offered."
        )
    draft = generator(project)

    slot = _slot(project, slot_id)
    if slot is not None:
        slot.state = SlotState.DRAFTED
        slot.content = draft.title
        slot.rationale = (
            "Drafted by the builder — proposal only, not accepted."
            + (" Rests on assumed values." if draft.rests_on_assumptions else "")
        )
    return draft


#: Why an accepted draft still leaves its requirement open, per slot.
#:
#: This sentence was hardcoded as "a base to redline. The filed sheet still has
#: to come from a survey or a designer" — true of the schematic site plan it
#: was written for, and shown verbatim on a New York PW3, where there is no
#: survey and no designer involved. A tester read it there and correctly called
#: it copy for the wrong document.
_WHY_STILL_OPEN: dict[str, str] = {
    "site_plot_plan": (
        "a base to redline. The filed sheet still has to come from a survey "
        "or a designer."
    ),
    "dob_now_job_filing": (
        "this is the data for the filing, not the filing. Only the Registered "
        "Design Professional acting as Applicant of Record can submit it in "
        "DOB NOW: Build."
    ),
    "cost_affidavit": (
        "the PW3 is filed with the job by the Applicant of Record, and the "
        "declared cost is verified again at sign-off."
    ),
    "tenant_protection_plan": (
        "the plan itself is signed by both your Registered Design "
        "Professional and you, and approved before the permit is issued. "
        "This is the brief for it."
    ),
    "zoning_analysis": (
        "the district, the yards and the height envelope still have to come "
        "from your Registered Design Professional."
    ),
}

_WHY_STILL_OPEN_DEFAULT = (
    "the filed version still has to come from the professional responsible "
    "for it."
)


def accept_draft(
    project: PermitProject, draft: Draft, accepted_by: str
) -> Draft:
    """
    A named human takes responsibility for a draft, moving the slot to CONFIRMED.

    `accepted_by` is required and must be non-empty. The whole point of the gate
    is that somebody's name is attached; an anonymous acceptance is the same as
    no gate, and would let an automated caller mark its own output as reviewed.
    """
    who = (accepted_by or "").strip()
    if not who:
        raise ValueError(
            "accept_draft requires the name of the person accepting it. An "
            "unattributed acceptance is not a review."
        )

    capability = CAPABILITIES[draft.slot_id]
    if capability.requires_seal:
        # Unreachable today because sealed sheets are never drafted, and kept
        # as a second lock rather than a comment: if a future generator is added
        # for a sealed sheet, this refuses to let a chat acceptance stand in for
        # an engineer's seal.
        raise NotDraftable(capability)

    draft.status = DraftStatus.ACCEPTED
    draft.accepted_by = who
    draft.accepted_at = datetime.now(timezone.utc)

    slot = _slot(project, draft.slot_id)
    if slot is not None:
        slot.accepted_by = who
        if not capability.satisfies_requirement:
            # Accepted, and still outstanding. DRAFTED already does not count
            # toward completeness and keeps the item on the handoff, which is
            # exactly the state this needs — the draft is worth having and is
            # not the sheet that gets filed.
            slot.state = SlotState.DRAFTED
            slot.rationale = f"Accepted by {who} — {_WHY_STILL_OPEN.get(draft.slot_id, _WHY_STILL_OPEN_DEFAULT)}"
        else:
            slot.state = SlotState.CONFIRMED
            slot.rationale = f"Draft accepted by {who}."
    return draft


def reject_draft(project: PermitProject, draft: Draft, reason: str = "") -> Draft:
    draft.status = DraftStatus.REJECTED
    slot = _slot(project, draft.slot_id)
    if slot is not None:
        slot.state = SlotState.EMPTY
        slot.content = None
        # Rejecting after accepting is legitimate — somebody looks again and
        # changes their mind — and leaving the acceptance behind would keep
        # the panel silent about a slot that is now empty.
        slot.accepted_by = None
        slot.rationale = f"Draft rejected. {reason}".strip()
    return draft


def _slot(project: PermitProject, slot_id: str) -> Optional[Slot]:
    return next((s for s in project.slots if s.id == slot_id), None)


# ── The handoff list ─────────────────────────────────────────────────────────


@dataclass(frozen=True)
class HandoffItem:
    """One sheet somebody else has to produce, and what they need from you."""

    slot_id: str
    name: str
    producer: Producer
    rationale: str
    needs_from_you: tuple[str, ...]
    requires_seal: bool
    severity: str


def handoff_items(project: PermitProject) -> tuple[HandoffItem, ...]:
    """
    Everything this project needs that the builder will not draft.

    Only slots that are actually required or still unresolved — a sheet the
    project has ruled out is not somebody's problem. This is the list
    `handoff.py` renders into the file you send your engineer.
    """
    items: list[HandoffItem] = []
    for slot in project.slots:
        if slot.applicability is Applicability.NOT_REQUIRED:
            continue
        capability = CAPABILITIES.get(slot.id)

        # An upload is not a seal.
        #
        # A tester attached a plan whose own title block read "UNSEALED — NYS
        # PE/RA REVIEW REQUIRED" to a requirement for sealed drawings. The slot
        # went PROVIDED, dropped off this list, and the handoff's outstanding
        # sealed-item count went down — telling somebody the riskiest, most
        # expensive item on their packet was handled. The later scan caught the
        # missing RDP, but by then the builder had already said it was fine.
        #
        # Nothing here can verify a seal: it is a stamp on a drawing, often an
        # image, and CONFIRMED is only reachable by accepting a draft. So a
        # seal-required slot holding a mere upload stays on the handoff, for
        # the same reason DRAFTED does not count toward completeness — the
        # builder has something plausible, not something verified.
        seal_unverified = (
            capability is not None
            and capability.requires_seal
            and slot.state is SlotState.PROVIDED
        )
        if slot.state.counts_toward_completeness and not seal_unverified:
            continue
        if seal_unverified:
            items.append(HandoffItem(
                slot_id=slot.id,
                name=slot.name,
                producer=capability.producer,
                rationale=(
                    "A file is attached, but nothing has verified it carries a "
                    "professional seal — PermitPilot cannot read a stamp. "
                    "Confirm with whoever produced it that the sheet you are "
                    "filing is sealed and signed."
                ),
                needs_from_you=(),
                requires_seal=True,
                severity=slot.severity,
            ))
            continue
        if (capability is not None and capability.draftable
                and capability.satisfies_requirement):
            # We will produce it, so it is not somebody else's problem.
            #
            # Unless our draft is not the deliverable. The schematic site plan
            # is a base to redline; the sheet that gets filed still comes from
            # a survey or a designer, so it stays on the list of what somebody
            # else owes.
            continue
        if capability is None:
            # Unclassified, which outside Austin is most of them. Listed rather
            # than dropped: the alternative was a handoff claiming nothing was
            # outstanding while nine documents were missing.
            items.append(HandoffItem(
                slot_id=slot.id,
                name=slot.name,
                producer=Producer.UNKNOWN,
                rationale=(
                    "Still required, and PermitPilot has not classified who "
                    "produces it in this city. Check the checklist entry and "
                    "assign it before you file."
                ),
                needs_from_you=(),
                requires_seal=False,
                severity=slot.severity,
            ))
            continue
        items.append(HandoffItem(
            slot_id=slot.id,
            name=slot.name,
            producer=capability.producer,
            rationale=capability.rationale,
            needs_from_you=capability.needs_from_you,
            requires_seal=capability.requires_seal,
            severity=slot.severity,
        ))
    # Sealed work first — it has the longest lead time and gates the rest.
    order = {Producer.ENGINEER: 0, Producer.SURVEYOR: 1, Producer.ARBORIST: 2,
             Producer.DESIGNER: 3, Producer.TRADE: 4, Producer.APPLICANT: 5,
             Producer.AUTHORITY: 6}
    items.sort(key=lambda i: (order.get(i.producer, 9), i.slot_id))
    return tuple(items)
