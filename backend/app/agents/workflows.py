"""
Workflow registry, keyed on (jurisdiction, permit_type).

The single source of truth for how a classified permit type routes through the
LangGraph pipeline. Adding a new permit type for an existing jurisdiction is:

  1. Register a WorkflowSpec here.
  2. Add the agent module declared in `entry_node` (e.g. `solar_agent.py`).
  3. Drop the checklist YAML at
     `backend/data/checklists/<jurisdiction_data_dir>/<checklist_filename>`.
  4. Wire the entry node into `graph.py` (which reads from this registry to
     build its conditional edge map automatically).

Adding a whole new jurisdiction is `docs/playbooks/new_jurisdiction.md`.

**Why the key is a pair.** The same permit_type means different things in
different cities. A San José garage conversion triggers a Title 20 Ch. 20.90
replacement-parking review; an Austin one cannot, because Austin abolished
parking minimums in late 2023. Keying only on permit_type would silently apply
one city's rules to the other's packet, which is worse than not supporting the
type at all — it produces confident, wrong findings. `filenames` here are bare
names; the jurisdiction's data directory is joined by the resolver so a spec
physically cannot point at another city's corpus.

Four call sites consult this registry — keep them in sync:

  - `classification.route_after_classification`  → uses `entry_node_for()`
  - `tools/checklist_tools` (load_checklist)     → uses `checklist_path_for()`
  - `policy_retrieval`                           → uses `get_workflow()`
  - `graph.build_graph`                          → uses `route_map()` and
                                                   `iter_workflow_specs()`
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .jurisdictions import (
    AUSTIN,
    NYC,
    SAN_FRANCISCO,
    SAN_JOSE,
    normalize as normalize_jurisdiction,
)

# Node name used as the fallback edge target when no workflow handles the type.
# Owned by graph.py; lives as a string constant here so the registry can refer
# to it without importing the graph module (which imports this file).
UNSUPPORTED_ENTRY_NODE = "unsupported_type"


@dataclass(frozen=True)
class WorkflowSpec:
    """
    Declarative description of one permit-type workflow in one jurisdiction.

    Fields:
      jurisdiction          — canonical slug from `jurisdictions.py`
                              ("san_jose" | "austin"). Half the registry key.
      permit_type           — matches `classified_permit_type` on state.
                              The other half of the registry key.
      entry_node            — LangGraph node name where this workflow starts
                              (the type-specialist agent — e.g. "adu_agent").
                              Jurisdictions deliberately SHARE entry nodes: the
                              scope detection they do (is there a bedroom? is
                              gas being run? is the deck elevated?) is a
                              property of the drawings, not the city. What
                              differs by city is the required document set, the
                              code citations, and the process findings — which
                              live in the checklist, the corpus, and the
                              jurisdiction-specific review node respectively.
      checklist_filename    — bare filename; resolved under
                              backend/data/checklists/<jurisdiction data_dir>/
      display_name          — human-readable label used in reports / logs
      skip_pipeline_nodes   — node names that should no-op when this workflow
                              runs. Pipeline nodes consult `should_skip()` at
                              entry and return empty-state when listed here.
                              Used to suppress agents that don't apply to a
                              type (e.g. zoning lookup is meaningless for
                              rooftop solar — it changes nothing on the lot).
    """
    jurisdiction: str
    permit_type: str
    entry_node: str
    checklist_filename: str
    display_name: str
    skip_pipeline_nodes: tuple[str, ...] = ()
    # Policy Retrieval Agent config — which chunks file to load and which
    # queries to run against it. None on either field falls back to the
    # jurisdiction's ADU corpus / ADU queries (legacy default). Solar /
    # Storage points at its own corpus with solar-specific queries.
    policy_corpus_filename: Optional[str] = None
    policy_queries: tuple[str, ...] = ()


# ── Registry ──────────────────────────────────────────────────────────────────
#
# Multiple permit types can share the same entry node (e.g. ADU, JADU, and
# garage-conversion all enter through `adu_agent`, which then branches on
# subtype). When they do, they typically share the same checklist too — the
# checklist's own conditional fields disambiguate downstream.
#
# Ordering doesn't matter; lookups are by permit_type.

# Kitchen + bathroom remodels share one corpus (CEC 210.8/210.12 wiring,
# Title 24 §150.0(k) lighting, CALGreen/SB 407 fixtures, CRC alarms/glazing/
# ventilation, structural wall removal, CPC clearances) and one query set.
_DECKS_POLICY_QUERIES: tuple[str, ...] = (
    "When does a deck require a building permit San José exemption 200 sf 30 inches attached",
    "Standard Plan Review SJePlans submittal Form 351 deck",
    "CRC R301.5 deck live load 40 psf design load",
    "CRC R507.3 deck footings size depth post base hardware",
    "CRC R507.4 R507.5 R507.6 deck posts beams joists span tables prescriptive",
    "CRC R507.9 deck ledger attachment bolt schedule flashing band joist",
    "CRC R507.9.2 lateral load tension tie 1500 lb hold down DTT2Z attached deck",
    "CRC R311.7 stair geometry rise run handrail four risers illumination",
    "CRC R312.1 deck guards 30 inches above grade 42 inch California height baluster",
    "CRC R317 decay protection pressure treated lumber G185 fasteners stainless",
    "CRC R337 CBC chapter 7A wildland urban interface ignition resistant deck materials",
    "San José zoning Title 20 setbacks lot coverage accessory structure deck",
    "When deck plans require engineering structural calculations PE stamp pool spa elevated",
)

_GARAGE_CONVERSION_POLICY_QUERIES: tuple[str, ...] = (
    "Garage conversion building permit required combination permit plan review San Jose",
    "ADU garage conversion replacement parking exemption Government Code 66314",
    "Off-street parking replacement non-ADU garage conversion Title 20 zoning",
    "Fire separation garage dwelling R302.6 one hour ADU dwelling unit separation",
    "Habitable room minimum area ceiling height R304 R305 garage slab",
    "Emergency escape rescue egress window bedroom R310 clear opening",
    "Natural light ventilation habitable room R303 heating 68 degrees",
    "Garage door opening infill framing foundation curb shear wall structural",
    "Raised floor sleepers pressure treated slab underfloor ventilation R408 R317",
    "Title 24 CF1R-ALT insulation windows U-factor energy compliance addition",
    "GFCI AFCI receptacle spacing 210.52 panel load calculation electrical",
    "Smoke carbon monoxide alarm R314 R315 final inspection",
    "Water heater furnace garage combustion air seismic T&P discharge",
)

_ELECTRICAL_PANEL_POLICY_QUERIES: tuple[str, ...] = (
    "Service change panel upgrade instant online permit 400 amps San Jose SJPermits",
    "Plan review trigger panel relocation exterior finish over 400 amps undergrounding SJePlans",
    "Working clearance 110.26 panel 30 inches wide 36 deep headroom closet bathroom",
    "PG&E Your Projects application meter release disconnect reconnect Greenbook meter height",
    "Outdoor emergency disconnect dwelling 230.85 marking service disconnect label",
    "Grounding electrode system ground rod Ufer water pipe 25 ohm GEC Table 250.66",
    "Water pipe gas CSST bonding jumper intersystem bonding termination neutral separation subpanel",
    "AFCI arc fault protection modified extended branch circuits 210.12 GFCI",
    "Surge protective device SPD Type 2 required service replacement 230.67",
    "Panelboard busbar rating AIC interrupting rating available fault current series rated 408.36",
    "Breaker listed for panel 110.3(B) handle ties multiwire circuit directory 408.4",
    "Load calculation existing dwelling 220.83 220.87 EV charger added load service size",
    "EVSE EV charger continuous load 125 percent breaker conductor 625.41 625.42",
    "Solar PV backfeed breaker 120 percent rule busbar 705.12 interconnection",
    "Smoke carbon monoxide alarm self-certification water heater strapping stucco surface mount",
)

_ADDITION_POLICY_QUERIES: tuple[str, ...] = (
    "Addition under 500 square feet over the counter OTC review San Jose SJePlans",
    "Single-Family House Permit SFHP trigger 30 feet two stories FAR 0.45 historic riparian",
    "Second story addition administrative approval 60 percent first floor front setback",
    "San Jose R-1-8 setbacks lot coverage 40 percent height limit Title 20 zoning addition",
    "Fire sprinkler whole dwelling NFPA 13D 3600 square feet total gross floor area addition",
    "Title 24 section 150.2 addition CF1R-ADD prescriptive envelope glazing limit",
    "Energy form values match plans window sizes R-values HVAC correction",
    "HERS duct leakage testing extended ducts addition 150.2(b)",
    "CALGreen residential checklist addition measures",
    "Lateral analysis shear wall holdowns second story addition seismic design category",
    "New foundation connection existing footing dowels anchor bolts CRC R403",
    "Egress window new bedroom R310 net clear opening sill height schedule",
    "Smoke carbon monoxide alarms entire dwelling addition R314 R315",
    "Fire separation distance property line 5 feet R302.1 projections openings",
    "AFCI receptacle spacing 210.12 210.52 new habitable rooms electrical plan",
    "Existing proposed floor plan demolition walls dimensions plan completeness",
)

_KITCHEN_BATH_POLICY_QUERIES: tuple[str, ...] = (
    "Minor versus major kitchen bathroom remodel online permit San Jose plan review",
    "GFCI AFCI protection kitchen countertop bathroom receptacle branch circuits",
    "Kitchen small appliance branch circuits receptacle spacing 210.52",
    "Title 24 high efficacy lighting JA8 vacancy sensor dimmer",
    "Water conserving fixtures CALGreen SB 407 flow rate toilet showerhead",
    "Smoke carbon monoxide alarm requirement remodel alteration R314 R315",
    "Safety glazing tempered glass tub shower window R308",
    "Bathroom exhaust fan humidistat 50 cfm ventilation",
    "Kitchen range hood 100 cfm makeup air ducted exterior",
    "Load bearing wall removal beam header structural calculation engineer",
    "Water closet clearance shower compartment minimum size plumbing",
    "CF1R-ALT energy alterations insulation window U-factor",
)

# ── Austin query sets ─────────────────────────────────────────────────────────
#
# All Austin workflows read one corpus, so the query set is what makes a
# retrieval type-specific. Each set opens with the cross-cutting Austin
# questions every residential packet needs answered (which code edition, which
# portal, which of the eleven reviews) and then narrows to the type.

_AUSTIN_COMMON_QUERIES: tuple[str, ...] = (
    "Austin adopted building code edition 2024 IRC 2023 NEC Chapter 25-12 amendments",
    "Austin Build and Connect AB+C portal residential plan review submittal partial rejected",
    "Austin eleven residential review disciplines zoning tree fire floodplain Austin Energy",
    "Austin protected tree 19 inch heritage tree 24 inch critical root zone 25-8-621",
    "Austin historic preservation review structure 45 years or older historic district",
)

_AUSTIN_ADU_QUERIES: tuple[str, ...] = _AUSTIN_COMMON_QUERIES + (
    "Austin HOME amendments three dwelling units SF-1 SF-2 SF-3 owner occupancy eliminated",
    "Austin FAR floor to area ratio 0.40 0.55 0.65 unit count impervious cover",
    "Austin detached ADU minimum lot size 5750 square feet HOME phase 2",
    "Austin Energy ESPA electric service planning application new meter address",
    "Austin Water tap wastewater on-site sewage facility OSSF new dwelling unit",
    "Austin new construction foundation framing wind bracing structural verification report",
    "Austin 2024 IECC energy compliance insulation U-factor no Title 24 CF1R",
)

_AUSTIN_ADDITION_QUERIES: tuple[str, ...] = _AUSTIN_COMMON_QUERIES + (
    "Austin new construction addition site plan floor plan elevations foundation framing",
    "Austin Subchapter F McMansion FAR 0.40 building coverage 40 percent tent envelope",
    "Austin wind bracing braced wall not seismic lateral holdown",
    "Austin structural verification report alternative to structural drawings",
    "Austin fire prevention review 3600 square feet wildland urban interface",
    "Austin Energy building service planning application BSPA exterior modified",
    "Austin floodplain 100-year erosion hazard zone creek centerline 100 feet",
    "Austin 2024 IECC energy compliance insulation fenestration duct sealing",
)

_AUSTIN_REMODEL_QUERIES: tuple[str, ...] = _AUSTIN_COMMON_QUERIES + (
    "Austin interior remodel trade permits required electrical plumbing mechanical declaration",
    "Austin remodel permit required structural electrical plumbing mechanical cosmetic exempt",
    "Austin Building Criteria Manual 4.4.0 floor plan existing proposed smoke carbon monoxide",
    "Austin 2023 NEC AFCI GFCI receptacle spacing branch circuit remodel",
    "Austin 2024 Uniform Plumbing Code fixture relocation DWV trade permit inspection",
    "Austin 2024 IECC energy compliance altered envelope window replacement",
)

_AUSTIN_GARAGE_QUERIES: tuple[str, ...] = _AUSTIN_COMMON_QUERIES + (
    "Austin garage conversion carport porch enclosure permit application five business days",
    "Austin eliminated minimum parking requirements 2023 no replacement parking conversion",
    "Austin garage door opening infill exterior wall structural matching materials",
    "Austin IECC insulate walls ceiling slab HVAC converted garage conditioned space",
    "Austin egress window bedroom conversion smoke carbon monoxide detector",
    "Austin floor plan existing proposed walls dimensions use of each space",
)

_AUSTIN_POOL_DECK_QUERIES: tuple[str, ...] = _AUSTIN_COMMON_QUERIES + (
    "Austin residential pool uncovered deck permit application site plan setbacks",
    "Austin pool barrier 48 inches 4 inch sphere self-closing self-latching 54 inches",
    "Austin pool electrical bonding grid 8 AWG solid copper 3 feet GFCI pump motor",
    "Austin 2024 International Swimming Pool and Spa Code ISPSC adopted",
    "Austin pool deck framing foundation footing joist beam details",
    "Austin impervious cover 45 percent pool decking coping Subchapter F",
    "Austin Energy BSPA swimming pool new structure exterior modified",
)

_AUSTIN_ELECTRICAL_QUERIES: tuple[str, ...] = _AUSTIN_COMMON_QUERIES + (
    "Austin Energy repair versus upgrade electrical permit utility side customer side meter",
    "Austin Energy ESPA electric service planning application load voltage infrastructure",
    "Austin Energy Distribution Metering Operations approve service equipment before purchase",
    "Austin 2023 NEC load calculation service size panel schedule busbar rating",
    "Austin EV charger EVSE continuous load 125 percent branch circuit",
    "Austin PV ESS backfeed busbar interconnection auxiliary power permit",
)

_AUSTIN_SOLAR_QUERIES: tuple[str, ...] = _AUSTIN_COMMON_QUERIES + (
    "Austin Energy auxiliary power electrical permit solar DG ESS spinning generator",
    "Austin Energy DGPA distributed generation planning application required upload",
    "Austin Energy interconnection agreement required all residential DG projects",
    "Austin ground mount solar shingles building integrated photovoltaic residential plan review building permit",
    "Austin Energy DG plan review DGPR energy storage system 25 kW-ac transformer capacity",
    "Austin solar DG capacity inverter output total DER inverter capacity match DGPA wire diagram spec sheets",
    "Austin main DG disconnect amperage solar disconnect not property amperage",
    "Austin permission to operate PTO final inspection solar meter distributed metering operations",
    "Austin ESPA upgrade permit utility side of meter repair permit customer side",
)


# ── NYC query sets ────────────────────────────────────────────────────────────
#
# Same shape as Austin's: one shared corpus, and the query set is what makes a
# retrieval type-specific. The common block leads with NYC's filing gate rather
# than its technical reviews, because that is where NYC packets actually fail —
# a job with no Registered Design Professional and no Licensed Master Plumber
# cannot be submitted at all, however good the drawings are.

_NYC_COMMON_QUERIES: tuple[str, ...] = (
    "New York City Registered Design Professional PE RA Applicant of Record DOB NOW Build owner cannot self-file",
    "NYC Licensed Master Plumber Licensed Master Electrician General Contractor Home Improvement Contractor license",
    "NYC DEP asbestos investigation ACP-5 ACP-7 April 1 1987 Certified Asbestos Investigator exemption",
    "NYC Landmarks Preservation Commission certificate of no effect appropriateness historic district before DOB filing",
    "NYC Tenant Protection Plan occupied during construction 72 hour notice Local Law 154 of 2017",
    "NYC 2022 Construction Codes 2015 IBC basis no International Residential Code adopted amendments",
    "NYC 2025 Energy Conservation Code tabular energy analysis RCNY 5000-01 REScheck New York City version",
    "NYC special inspections Technical Report TR1 third party not general contractor R-3 three stories",
)

_NYC_ADU_QUERIES: tuple[str, ...] = _NYC_COMMON_QUERIES + (
    "City of Yes accessory dwelling unit 800 square feet owner occupancy one or two family home",
    "NYC ADU detached backyard cottage historic district R1-2A R2A R3A greater transit zone prohibited",
    "NYC basement versus cellar curb level dwelling unit story Local Law 49 of 2019",
    "NYC Alteration-CO new or amended Certificate of Occupancy change of occupancy AC 28-118.3",
    "NYC zoning residence district floor area ratio yards perimeter wall sky exposure plane ZoLa",
    "NYC expanded flood area 2050 2080 floodplain basement detached ADU not allowed",
)

_NYC_GARAGE_QUERIES: tuple[str, ...] = _NYC_COMMON_QUERIES + (
    "NYC garage conversion alteration accessory dwelling unit typology City of Yes",
    "City of Yes parking mandates conversions ADUs exempt citywide inner outer transit zone",
    "NYC basement versus cellar curb level dwelling unit story habitable",
    "NYC Alteration-CO change of occupancy new dwelling unit Certificate of Occupancy",
    "NYC Building Code ceiling height natural light ventilation means of egress habitable room",
)

_NYC_REMODEL_QUERIES: tuple[str, ...] = _NYC_COMMON_QUERIES + (
    "NYC kitchen bathroom remodel Alteration Letter of Completion no Certificate of Occupancy change",
    "NYC Limited Alteration Application LAA licensed master plumber fixture relocation ordinary plumbing work",
    "NYC work exempt from permit 28-105.4 minor alterations ordinary repairs cabinets painting",
    "NYC Home Improvement Contractor license DCWP one to four family individual apartment",
    "NYC cooperative condominium alteration agreement board approval occupied building",
)

_NYC_DECK_QUERIES: tuple[str, ...] = _NYC_COMMON_QUERIES + (
    "NYC deck porch 8 feet rear yard 3 feet property line rail spacing 5 inches 40 pounds per square foot",
    "NYC deck porch only PE or RA may design combustible materials lot line no storage below",
    "NYC swimming pool Building Code 3109 no ISPSC adopted barrier fence gate",
    "NYC zoning rear yard permitted obstruction TPPN 4/03 deck balcony",
)

_NYC_ADDITION_QUERIES: tuple[str, ...] = _NYC_COMMON_QUERIES + (
    "NYC enlargement addition floor area Zoning Resolution Building Code gross floor area",
    "NYC Alteration-CO additional story change of use amended Certificate of Occupancy temporary CO",
    "NYC zoning residence district FAR yards perimeter wall height sky exposure plane ZoLa survey",
    "NYC Building Code Chapter 16 lateral design basis structural foundation framing",
    "NYC flood Appendix G substantial improvement 50 percent market value base flood elevation",
    "NYC registered land surveyor plot plan lot dimensions property line",
)

_NYC_ELECTRICAL_QUERIES: tuple[str, ...] = _NYC_COMMON_QUERIES + (
    "2025 NYC Electrical Code NFPA 70 2020 amendments Title 28 December 21 2025",
    "NYC Licensed Master Electrician place of business not home office 28-408 28-410 registered firm",
    "NYC Electrical Plan Review 1000 kVA above 600 volts professional engineer registered architect",
    "NYC service load calculation panel schedule riser single line diagram grounding bonding",
    "Con Edison investor owned utility service application meter PSEG Long Island",
)

_NYC_SOLAR_QUERIES: tuple[str, ...] = _NYC_COMMON_QUERIES + (
    "NYC solar Alteration job type Solar work type electrical permit ED16A related job PW1 before submission",
    "NYC solar post approval amendment PAA related job electrical permit issued before work permit general contractor",
    "NYC solar plot plan roof plan main meter AC disconnect inverter zoning height setback",
    "NYC solar structural wind analysis racking anchorage assembly",
    "NYC solar Fire Code rooftop access path landing placard FDNY rooftop access variance TM-5 letter of acceptance",
    "FDNY energy storage Certificate of Approval UL 9540A hazard mitigation analysis 3 RCNY 608-01",
    "FDNY ESS outdoor 20 kWh indoor inspection operating permit 2 kWh exception DOB construction work permit",
    "NYC solar property tax abatement PW1 question March 15 construction sign-off Letter of Completion",
)



# ── San Francisco query sets ──────────────────────────────────────────────────
#
# The common block leads with the discretionary clock rather than with code,
# because that is where San Francisco packets actually lose time. There are
# deliberately NO California code queries here: SF enforces the same CRC, CEC,
# Title 24 and CALGreen as San José, the San José corpora already carry those
# chunks with better per-type targeting, and duplicating them would mean two
# places to fix when the state amends a section.
_SF_COMMON_QUERIES: tuple[str, ...] = (
    "San Francisco Planning Code 311 neighborhood notification 30 day RH RM district exterior dimensions",
    "San Francisco Discretionary Review Planning Commission project meets Planning Code requirements",
    "San Francisco Planning Code 317 loss of dwelling units demolition merger tantamount to demolition conditional use",
    "San Francisco Article 10 Article 11 certificate of appropriateness historic district survey rating",
    "San Francisco DBI Form 3/8 over the counter in-house electronic plan review site permit addenda",
    "San Francisco owner builder authorization of agent 30 days tenant may not pull permit",
    "San Francisco 2025 California codes 2025 amendments operative January 1 2026 no grace period",
)

_SF_ADU_QUERIES: tuple[str, ...] = _SF_COMMON_QUERIES + (
    "San Francisco State ADU program Government Code 66323 ministerial 60 days exempt from 311",
    "San Francisco Local ADU program Notice of Addition Rent Board Costa-Hawkins regulatory agreement",
    "San Francisco ADU owner occupancy AB 976 city may not require",
    "San Francisco parking minimums abolished citywide no replacement parking required",
)

_SF_JADU_QUERIES: tuple[str, ...] = _SF_COMMON_QUERIES + (
    "junior accessory dwelling unit State ADU program only San Francisco Local program does not allow JADU",
    "JADU owner occupancy AB 1154 shared sanitation facilities Government Code 66333",
    "San Francisco State ADU program Government Code 66323 ministerial 60 days exempt from 311",
)

_SF_ADDITION_QUERIES: tuple[str, ...] = _SF_COMMON_QUERIES + (
    "San Francisco addition exterior dimensions increase neighborhood notification expected path",
    "San Francisco Family Zoning Plan R~4 height bulk district rezoning December 2025",
)

_SF_DECK_QUERIES: tuple[str, ...] = _SF_COMMON_QUERIES + (
    "San Francisco deck roof deck exterior dimensions 311 notification zoning administrator bulletin 4 exemption",
)

_SF_GARAGE_QUERIES: tuple[str, ...] = _SF_COMMON_QUERIES + (
    "San Francisco parking minimums abolished citywide no replacement parking required garage conversion",
    "San Francisco unauthorized dwelling unit legalization Section 317 conditional use",
)

# ── San José ADU / JADU ───────────────────────────────────────────────────────
#
# Declared explicitly on 2026-08-15. Note carefully what this did and did NOT
# fix, because the first version of this comment got it wrong.
#
# It did NOT restore missing citations. `policy_retrieval._DEFAULT_CORPUS` is
# "chunks.json" and `_DEFAULT_POLICY_QUERIES` is an eight-query ADU set, both
# of which exist precisely for a workflow that declares neither — so San José
# ADU was reaching this corpus by fallback all along and its reports carried
# citations. Claiming otherwise was an overclaim built on reading the registry
# without reading the consumer.
#
# What it DOES fix is that the dependency was implicit. A registry entry that
# silently relies on a default in another module is one rename away from
# breaking, and `/health` genuinely could not see it (that check read `if
# spec.policy_corpus_filename:`, so an undeclared corpus was skipped rather
# than reported — fixed in the same change).
#
# The queries below are the UNION of the old defaults and a wider set written
# against the corpus. Measured on the 138 chunks: defaults reached 22 distinct
# chunks at mean top score 0.278; the union reaches 34 at 0.377. Replacing
# rather than merging would have LOST 14 chunks the defaults found — the
# defaults cover Form 302 address assignment and CalGreen, which a
# freshly-written list did not think to ask about.
#
# Content is the ADU Universal Checklist (Bulletin 210, 2020 and 2023
# editions), the ADU plan review process pages, and SJePlans submittal.
_SJ_ADU_QUERIES: tuple[str, ...] = (
    # Inherited from policy_retrieval._DEFAULT_POLICY_QUERIES — kept verbatim so
    # the explicit declaration is a superset of the fallback it replaces.
    "ADU Universal Checklist required documents",
    "Property Owner Declaration Form 312 owner occupancy requirement",
    "CalGreen checklist green building requirements",
    "ADU setback requirements property lines",
    "ADU square footage size limits San José",
    "Address Assignment Request Form 302 new address",
    "Title 24 energy documentation requirement",
    "fire separation distance attached ADU garage conversion",
    # Added 2026-08-15.
    "San José ADU Universal Checklist Bulletin 210 required documents submittal",
    "San José ADU plan review process permit steps intake Development Services",
    "San José ADU Form 312 property owner declaration owner occupancy affidavit",
    "San José ADU setbacks rear yard side yard separation from main dwelling",
    "San José ADU maximum size square footage height limits one story two story",
    "San José ADU site plan requirements lot coverage existing proposed structures",
    "San José ADU Title 24 energy compliance CF1R documentation requirements",
    "San José ADU fire sprinkler smoke alarm carbon monoxide requirements",
    "San José ADU utility service water sewer electrical separate meter",
    "SJePlans electronic plan submittal upload requirements file format",
    "San José ADU building bulletins forms required at permit application",
    "San José ADU parking requirement exemption conversion existing space",
)

_WORKFLOWS: tuple[WorkflowSpec, ...] = (
    WorkflowSpec(
        jurisdiction=SAN_JOSE,
        permit_type="adu",
        entry_node="adu_agent",
        checklist_filename="adu_checklist.yaml",
        display_name="ADU (Accessory Dwelling Unit)",
        policy_corpus_filename="chunks.json",
        policy_queries=_SJ_ADU_QUERIES,
    ),
    WorkflowSpec(
        jurisdiction=SAN_JOSE,
        permit_type="jadu",
        entry_node="adu_agent",
        checklist_filename="adu_checklist.yaml",
        display_name="JADU (Junior Accessory Dwelling Unit)",
        policy_corpus_filename="chunks.json",
        policy_queries=_SJ_ADU_QUERIES,
    ),
    # First-class since 2026-07-01 (was an ADU-agent subtype). Zoning is NOT
    # skipped — non-ADU conversions trigger replacement-parking review under
    # SJ Title 20 Ch. 20.90, so the parcel lookup stays relevant.
    WorkflowSpec(
        jurisdiction=SAN_JOSE,
        permit_type="garage_conversion",
        entry_node="garage_conversion_agent",
        checklist_filename="garage_conversion_checklist.yaml",
        display_name="Garage Conversion",
        policy_corpus_filename="chunks_garage_conversion.json",
        policy_queries=_GARAGE_CONVERSION_POLICY_QUERIES,
    ),
    # ── Phase 7 ────────────────────────────────────────────────────────────────
    WorkflowSpec(
        jurisdiction=SAN_JOSE,
        permit_type="solar_storage",
        entry_node="solar_agent",
        checklist_filename="solar_checklist.yaml",
        display_name="Solar / Storage",
        # Rooftop solar doesn't change zoning compliance — the parcel's
        # use stays residential, no setback or lot-coverage shift. The
        # zoning lookup just adds a "could not geocode" finding when the
        # vendor cover sheet omits the address. Skip the whole node.
        skip_pipeline_nodes=("zoning",),
        # Solar-specific policy corpus (NEC 690 / 705, CFC 1207, CRC R324
        # / R328, UL listings, Title 24 Part 6 solar mandate, SolarAPP+).
        policy_corpus_filename="chunks_solar.json",
        policy_queries=(
            "Rapid shutdown NEC 690.12 module-level requirement initiator",
            "Fire access pathway CRC R324 solar rooftop setback 18 inches ridge",
            "Energy storage system setback CFC 1207 indoor outdoor clearance UL 9540",
            "Service load 120 percent rule NEC 705.12 backfeed busbar",
            "UL listings solar PV inverter module racking 1741 2703",
            "Title 24 Part 6 solar mandate California new construction PV",
            "PG and E NEM-3 interconnection application net energy metering",
            "Structural roof load PE letter retrofit wind uplift attachment",
            "SolarAPP plus streamlined permit San Jose residential",
            "Battery storage residential setback aggregated kWh limit",
        ),
    ),
    WorkflowSpec(
        jurisdiction=SAN_JOSE,
        permit_type="kitchen_remodel",
        entry_node="kitchen_bath_agent",
        checklist_filename="kitchen_bath_checklist.yaml",
        display_name="Kitchen Remodel",
        # Interior remodel — parcel use, setbacks, and lot coverage don't
        # change, so the zoning lookup adds nothing but geocode noise.
        skip_pipeline_nodes=("zoning",),
        policy_corpus_filename="chunks_kitchen_bath.json",
        policy_queries=_KITCHEN_BATH_POLICY_QUERIES,
    ),
    WorkflowSpec(
        jurisdiction=SAN_JOSE,
        permit_type="bathroom_remodel",
        entry_node="kitchen_bath_agent",
        checklist_filename="kitchen_bath_checklist.yaml",
        display_name="Bathroom Remodel",
        skip_pipeline_nodes=("zoning",),
        policy_corpus_filename="chunks_kitchen_bath.json",
        policy_queries=_KITCHEN_BATH_POLICY_QUERIES,
    ),
    # Decks — driven by Dylan Evans / Dream Build Services customer signal
    # (2026-06-08). Decks DO change zoning compliance (setbacks + lot
    # coverage when >30" above grade), so zoning is NOT skipped — unlike
    # kitchen/bath (interior) or rooftop solar (no lot change).
    WorkflowSpec(
        jurisdiction=SAN_JOSE,
        permit_type="decks",
        entry_node="decks_agent",
        checklist_filename="decks_checklist.yaml",
        display_name="Deck",
        policy_corpus_filename="chunks_decks.json",
        policy_queries=_DECKS_POLICY_QUERIES,
    ),
    # Electrical panel / service upgrades. Zoning is skipped — replacing or
    # relocating service equipment on the same parcel changes no setback,
    # lot-coverage, or use determination (same rationale as rooftop solar);
    # the permit-path fork (instant online vs SJePlans) is handled by the
    # electrical_panel_agent's state flags instead.
    WorkflowSpec(
        jurisdiction=SAN_JOSE,
        permit_type="electrical_panel_upgrade",
        entry_node="electrical_panel_agent",
        checklist_filename="electrical_panel_checklist.yaml",
        display_name="Electrical Panel Upgrade",
        skip_pipeline_nodes=("zoning",),
        policy_corpus_filename="chunks_electrical_panel.json",
        policy_queries=_ELECTRICAL_PANEL_POLICY_QUERIES,
    ),
    # Residential additions. Zoning is NOT skipped — additions change
    # setbacks, lot coverage (40% cap in R-1-8), height, and FAR, so the
    # parcel lookup is directly load-bearing for the Planning-desk checks.
    WorkflowSpec(
        jurisdiction=SAN_JOSE,
        permit_type="addition",
        entry_node="addition_agent",
        checklist_filename="addition_checklist.yaml",
        display_name="Addition",
        policy_corpus_filename="chunks_addition.json",
        policy_queries=_ADDITION_POLICY_QUERIES,
    ),
    # ── Austin, TX (jurisdiction expansion, 2026-07-28) ───────────────────────
    #
    # Eight of San José's nine types map to Austin. `jadu` deliberately does
    # NOT: the HOME amendments eliminated the primary/secondary accessory-use
    # distinction, so a "junior ADU" is not a permit class that exists here.
    # Offering it would invent a review against nothing.
    #
    # All Austin workflows share one policy corpus (`chunks_austin.json`) and
    # differentiate by query set. Austin's dominant rejection surface is its
    # eleven cross-cutting review disciplines rather than per-type code
    # sections, so per-type corpora would be near-identical copies — see the
    # rationale in scripts/build_austin_corpus.py.
    #
    # Zoning runs on the four types that change what is on the lot — addition,
    # adu, garage_conversion, decks — against the City of Austin's own address,
    # zoning and jurisdiction layers (`tools/austin_gis.py`, live 2026-09-24).
    # It stays skipped on the interior remodels, the panel upgrade and solar,
    # which change no footprint; that is the same split San José uses.
    #
    # What the lookup adds is the DISTRICT and whether the address is
    # full-purpose or ETJ. `austin_review` still covers the LDC 25-2 /
    # Subchapter F envelope declaratively, because Austin publishes no parcel
    # fabric and the arithmetic needs a lot area the city does not serve.
    WorkflowSpec(
        jurisdiction=AUSTIN,
        permit_type="adu",
        entry_node="adu_agent",
        checklist_filename="adu_checklist.yaml",
        display_name="Additional Dwelling Unit (HOME)",
        policy_corpus_filename="chunks_austin.json",
        policy_queries=_AUSTIN_ADU_QUERIES,
    ),
    WorkflowSpec(
        jurisdiction=AUSTIN,
        permit_type="addition",
        entry_node="addition_agent",
        checklist_filename="addition_checklist.yaml",
        display_name="New Construction / Addition",
        policy_corpus_filename="chunks_austin.json",
        policy_queries=_AUSTIN_ADDITION_QUERIES,
    ),
    WorkflowSpec(
        jurisdiction=AUSTIN,
        permit_type="garage_conversion",
        entry_node="garage_conversion_agent",
        checklist_filename="garage_conversion_checklist.yaml",
        display_name="Garage Conversion / Porch Enclosure",
        policy_corpus_filename="chunks_austin.json",
        policy_queries=_AUSTIN_GARAGE_QUERIES,
    ),
    WorkflowSpec(
        jurisdiction=AUSTIN,
        permit_type="kitchen_remodel",
        entry_node="kitchen_bath_agent",
        checklist_filename="interior_remodel_checklist.yaml",
        display_name="Interior Remodel (Kitchen)",
        skip_pipeline_nodes=("zoning",),
        policy_corpus_filename="chunks_austin.json",
        policy_queries=_AUSTIN_REMODEL_QUERIES,
    ),
    WorkflowSpec(
        jurisdiction=AUSTIN,
        permit_type="bathroom_remodel",
        entry_node="kitchen_bath_agent",
        checklist_filename="interior_remodel_checklist.yaml",
        display_name="Interior Remodel (Bathroom)",
        skip_pipeline_nodes=("zoning",),
        policy_corpus_filename="chunks_austin.json",
        policy_queries=_AUSTIN_REMODEL_QUERIES,
    ),
    # Austin combines pools and uncovered decks into ONE permit type and one
    # application form — a structural difference from San José, where decks
    # stand alone and there is no adopted ISPSC at all.
    WorkflowSpec(
        jurisdiction=AUSTIN,
        permit_type="decks",
        entry_node="decks_agent",
        checklist_filename="pool_deck_checklist.yaml",
        display_name="Pool / Uncovered Deck",
        policy_corpus_filename="chunks_austin.json",
        policy_queries=_AUSTIN_POOL_DECK_QUERIES,
    ),
    WorkflowSpec(
        jurisdiction=AUSTIN,
        permit_type="electrical_panel_upgrade",
        entry_node="electrical_panel_agent",
        checklist_filename="electrical_checklist.yaml",
        display_name="Electrical Service / Panel Upgrade",
        skip_pipeline_nodes=("zoning",),
        policy_corpus_filename="chunks_austin.json",
        policy_queries=_AUSTIN_ELECTRICAL_QUERIES,
    ),
    WorkflowSpec(
        jurisdiction=AUSTIN,
        permit_type="solar_storage",
        entry_node="solar_agent",
        checklist_filename="solar_checklist.yaml",
        display_name="Solar / Storage (Auxiliary Power EP)",
        skip_pipeline_nodes=("zoning",),
        policy_corpus_filename="chunks_austin.json",
        policy_queries=_AUSTIN_SOLAR_QUERIES,
    ),
    # ── New York City, NY (jurisdiction expansion, 2026-08-13) ────────────────
    #
    # Eight of San José's nine types map to NYC. `jadu` deliberately does NOT:
    # the Zoning Resolution has no junior/accessory sub-category, so the class
    # simply does not exist here. Austin reached the same answer by a different
    # route — HOME abolished the category — and both produce the correct
    # `unsupported_type` response rather than a review against nothing.
    #
    # All NYC workflows share one policy corpus (`chunks_nyc.json`) and
    # differentiate by query set, for the reason recorded in
    # scripts/build_nyc_corpus.py: NYC's rejection surface is a filing gate that
    # is identical across types, not per-type code sections.
    #
    # Zoning runs on the four types that change what sits on the lot —
    # addition, adu, garage_conversion, decks — against NYC GeoSearch and
    # PLUTO (`tools/nyc_gis.py`, live 2026-09-24). It stays skipped on the
    # interior remodels, the panel upgrade and solar, which is the same split
    # Austin and San José use.
    #
    # `nyc_review` still covers the Zoning Resolution envelope — FAR, yards,
    # sky exposure plane — declaratively. What the lookup adds is the
    # DISTRICT, the lot area, and the year built that decides the pre-1987
    # asbestos gate.
    WorkflowSpec(
        jurisdiction=NYC,
        permit_type="adu",
        entry_node="adu_agent",
        checklist_filename="adu_checklist.yaml",
        display_name="Accessory Dwelling Unit (City of Yes)",
        policy_corpus_filename="chunks_nyc.json",
        policy_queries=_NYC_ADU_QUERIES,
    ),
    WorkflowSpec(
        jurisdiction=NYC,
        permit_type="addition",
        entry_node="addition_agent",
        checklist_filename="addition_checklist.yaml",
        display_name="Addition / Enlargement",
        policy_corpus_filename="chunks_nyc.json",
        policy_queries=_NYC_ADDITION_QUERIES,
    ),
    WorkflowSpec(
        jurisdiction=NYC,
        permit_type="garage_conversion",
        entry_node="garage_conversion_agent",
        checklist_filename="garage_conversion_checklist.yaml",
        display_name="Garage Conversion",
        policy_corpus_filename="chunks_nyc.json",
        policy_queries=_NYC_GARAGE_QUERIES,
    ),
    WorkflowSpec(
        jurisdiction=NYC,
        permit_type="kitchen_remodel",
        entry_node="kitchen_bath_agent",
        checklist_filename="interior_remodel_checklist.yaml",
        display_name="Interior Remodel (Kitchen)",
        skip_pipeline_nodes=("zoning",),
        policy_corpus_filename="chunks_nyc.json",
        policy_queries=_NYC_REMODEL_QUERIES,
    ),
    WorkflowSpec(
        jurisdiction=NYC,
        permit_type="bathroom_remodel",
        entry_node="kitchen_bath_agent",
        checklist_filename="interior_remodel_checklist.yaml",
        display_name="Interior Remodel (Bathroom)",
        skip_pipeline_nodes=("zoning",),
        policy_corpus_filename="chunks_nyc.json",
        policy_queries=_NYC_REMODEL_QUERIES,
    ),
    # Unlike Austin, NYC does NOT combine pools and decks into one permit type,
    # and it has never adopted the ISPSC — pools are NYC Building Code §3109.
    # So this is a deck/porch checklist with a conditional pool item, not a
    # copy of Austin's pool_deck_checklist.
    WorkflowSpec(
        jurisdiction=NYC,
        permit_type="decks",
        entry_node="decks_agent",
        checklist_filename="deck_checklist.yaml",
        display_name="Deck / Porch",
        policy_corpus_filename="chunks_nyc.json",
        policy_queries=_NYC_DECK_QUERIES,
    ),
    WorkflowSpec(
        jurisdiction=NYC,
        permit_type="electrical_panel_upgrade",
        entry_node="electrical_panel_agent",
        checklist_filename="electrical_checklist.yaml",
        display_name="Electrical Service / Panel Upgrade",
        skip_pipeline_nodes=("zoning",),
        policy_corpus_filename="chunks_nyc.json",
        policy_queries=_NYC_ELECTRICAL_QUERIES,
    ),
    WorkflowSpec(
        jurisdiction=NYC,
        permit_type="solar_storage",
        entry_node="solar_agent",
        checklist_filename="solar_checklist.yaml",
        display_name="Solar / Storage",
        skip_pipeline_nodes=("zoning",),
        policy_corpus_filename="chunks_nyc.json",
        policy_queries=_NYC_SOLAR_QUERIES,
    ),
    # ── San Francisco ─────────────────────────────────────────────────────────
    #
    # FIVE types, not nine, and the omissions are deliberate. A contractor
    # registered with the City gets kitchen & bath, electrical, plumbing,
    # reroofing and solar permits INSTANTLY in San Francisco — no plans, no plan
    # review. There is no plan check to fail, so "we catch what gets your plans
    # returned" does not describe those jobs, and registering them would sell a
    # review against a process that does not exist. They route to
    # `unsupported_type`, which names the jurisdictions where they ARE offered.
    #
    # `jadu` IS registered here — San Francisco is the first non-San-José
    # jurisdiction where it genuinely applies. Austin abolished the category
    # under HOME; NYC's Zoning Resolution never had one. California does, and SF
    # offers it under the State ADU program only.
    WorkflowSpec(
        jurisdiction=SAN_FRANCISCO,
        permit_type="adu",
        entry_node="adu_agent",
        checklist_filename="adu_checklist.yaml",
        display_name="Accessory Dwelling Unit (State or Local program)",
        policy_corpus_filename="chunks_sf.json",
        policy_queries=_SF_ADU_QUERIES,
    ),
    WorkflowSpec(
        jurisdiction=SAN_FRANCISCO,
        permit_type="jadu",
        entry_node="adu_agent",
        checklist_filename="jadu_checklist.yaml",
        display_name="Junior Accessory Dwelling Unit (State program)",
        policy_corpus_filename="chunks_sf.json",
        policy_queries=_SF_JADU_QUERIES,
    ),
    WorkflowSpec(
        jurisdiction=SAN_FRANCISCO,
        permit_type="addition",
        entry_node="addition_agent",
        checklist_filename="addition_checklist.yaml",
        display_name="Residential Addition",
        policy_corpus_filename="chunks_sf.json",
        policy_queries=_SF_ADDITION_QUERIES,
    ),
    WorkflowSpec(
        jurisdiction=SAN_FRANCISCO,
        permit_type="decks",
        entry_node="decks_agent",
        checklist_filename="deck_checklist.yaml",
        display_name="Deck / Roof Deck",
        policy_corpus_filename="chunks_sf.json",
        policy_queries=_SF_DECK_QUERIES,
    ),
    WorkflowSpec(
        jurisdiction=SAN_FRANCISCO,
        permit_type="garage_conversion",
        entry_node="garage_conversion_agent",
        checklist_filename="garage_conversion_checklist.yaml",
        display_name="Garage Conversion",
        policy_corpus_filename="chunks_sf.json",
        policy_queries=_SF_GARAGE_QUERIES,
    ),
    # Future workflows land here. The classification keyword tables already
    # recognize them; they route to `unsupported_type` until their agent +
    # checklist ship.
)


_BY_KEY: dict[tuple[str, str], WorkflowSpec] = {
    (w.jurisdiction, w.permit_type): w for w in _WORKFLOWS
}


# ── Public API ────────────────────────────────────────────────────────────────


def get_workflow(
    jurisdiction: Optional[str], permit_type: Optional[str]
) -> Optional[WorkflowSpec]:
    """
    Return the WorkflowSpec for a (jurisdiction, permit_type) pair, or None if
    that pair is unregistered.

    There is deliberately NO cross-jurisdiction fallback. If Austin doesn't
    register `jadu`, the answer is "unsupported", not "use San José's". The
    HOME amendments abolished Austin's junior-unit category entirely, so
    falling back would review the packet against a permit class that does not
    exist in that city.
    """
    if not permit_type:
        return None
    slug = normalize_jurisdiction(jurisdiction)
    if not slug:
        return None
    return _BY_KEY.get((slug, permit_type))


def entry_node_for(jurisdiction: Optional[str], permit_type: Optional[str]) -> str:
    """
    Return the LangGraph node name to enter for a (jurisdiction, permit_type).
    Falls back to the unsupported-type handler when the pair is unregistered.
    """
    spec = get_workflow(jurisdiction, permit_type)
    return spec.entry_node if spec else UNSUPPORTED_ENTRY_NODE


def checklist_filename_for(
    jurisdiction: Optional[str], permit_type: Optional[str]
) -> Optional[str]:
    """
    Return the bare checklist YAML filename for a (jurisdiction, permit_type),
    or None if the pair is unregistered. Callers that need the *path* should
    use `tools.checklist_tools.checklist_path_for()`, which joins the
    jurisdiction's data directory.
    """
    spec = get_workflow(jurisdiction, permit_type)
    return spec.checklist_filename if spec else None


def supported_permit_types(jurisdiction: Optional[str]) -> tuple[str, ...]:
    """
    Permit types registered for one jurisdiction, sorted. Used by the
    unsupported-type handler to tell the user what IS available in the city
    they selected, and by the API to drive the frontend dropdown.
    """
    slug = normalize_jurisdiction(jurisdiction)
    if not slug:
        return ()
    return tuple(sorted(w.permit_type for w in _WORKFLOWS if w.jurisdiction == slug))


def display_name_for(
    jurisdiction: Optional[str], permit_type: Optional[str]
) -> Optional[str]:
    """Human-readable label for a registered (jurisdiction, permit_type)."""
    spec = get_workflow(jurisdiction, permit_type)
    return spec.display_name if spec else None


def iter_workflow_specs() -> tuple[WorkflowSpec, ...]:
    """All registered workflows. Used by graph.build_graph for edge wiring."""
    return _WORKFLOWS


def all_entry_nodes() -> tuple[str, ...]:
    """
    Unique entry-node names across all registered workflows, plus the
    unsupported-type fallback. Used by graph.py to build the conditional
    edge map after classification.
    """
    seen: list[str] = []
    for w in _WORKFLOWS:
        if w.entry_node not in seen:
            seen.append(w.entry_node)
    if UNSUPPORTED_ENTRY_NODE not in seen:
        seen.append(UNSUPPORTED_ENTRY_NODE)
    return tuple(seen)


def route_map() -> dict[str, str]:
    """
    Identity mapping of edge-key → node-name for `graph.add_conditional_edges`.
    `route_after_classification` returns one of these keys directly.
    """
    return {node: node for node in all_entry_nodes()}


def should_skip(
    node_name: str, jurisdiction: Optional[str], permit_type: Optional[str]
) -> bool:
    """
    True iff the registered workflow for (jurisdiction, permit_type) lists
    `node_name` in its `skip_pipeline_nodes`. Pipeline nodes call this at entry
    to early-exit cleanly without removing themselves from the graph topology.

    Skips are per-jurisdiction because the rationale is jurisdictional. San
    José skips zoning for garage conversions never — replacement parking makes
    the parcel relevant. Austin can skip it, because parking minimums are gone.
    """
    spec = get_workflow(jurisdiction, permit_type)
    return spec is not None and node_name in spec.skip_pipeline_nodes
