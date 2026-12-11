"""
Shared state object that flows through the entire PermitPilot LangGraph.

Every node receives the full state and returns a partial update dict.
Fields are additive — nodes only write what they produce.
"""

from __future__ import annotations

import operator
from typing import Annotated, Any, Optional
from typing_extensions import TypedDict


class PageInfo(TypedDict):
    """One page extracted from an uploaded document."""
    doc_index: int          # which uploaded file (0-based)
    page_number: int        # 1-based page number within the file
    filename: str
    text: str               # extracted text (may be empty for image-only pages)
    image_b64: Optional[str]  # base64-encoded PNG thumbnail, present when rendered
    sheet_type: Optional[str] # e.g. "site_plan", "floor_plan", "form", "elevation", "unknown"
    sheet_title: Optional[str]
    form_number: Optional[str]   # e.g. "312", "313"
    ocr_used: bool
    confidence: float           # 0.0–1.0


class DocumentInfo(TypedDict):
    """One uploaded file."""
    index: int
    filename: str
    file_path: str          # local temp path or storage URL
    page_count: int
    pages: list[PageInfo]
    detected_types: list[str]   # sheet types found in this doc


class Finding(TypedDict, total=False):
    """A single issue or observation produced by any validation agent."""
    agent: str
    checklist_id: Optional[str]
    title: str
    description: str
    severity: str           # "critical" | "high" | "medium" | "low"
    status: str             # "missing" | "present" | "ambiguous" | "inconsistent"
    evidence: Optional[str]
    confidence: float
    # Conditional-checklist context. Set by Missing Document agent when the
    # checklist item has a `condition:` that evaluates to "unknown" — i.e.
    # we couldn't tell whether the item applies at all. Risk scoring uses
    # this to weight ambiguous-from-conditional findings much lower than
    # genuinely ambiguous ones.
    #   - "applies"        → conditional item that does apply
    #   - "unknown"        → couldn't determine applicability (soft signal)
    #   - "does_not_apply" → filtered out before findings; not emitted
    #   - None (omitted)   → not a conditional item; treat normally
    applicability: Optional[str]


class PermitReviewState(TypedDict):
    """
    The single state object threaded through every node in the LangGraph graph.
    Nodes return partial dicts; LangGraph merges them via reducer (append for lists).
    """
    # ── inputs ────────────────────────────────────────────────────────────────
    review_id: str
    file_paths: list[str]       # uploaded file paths / URLs
    permit_type: Optional[str]  # user-declared type; may be None until classified
    address: Optional[str]
    scan_type: Optional[str]    # "light" | "deep"
    # User-declared jurisdiction slug ("san_jose" | "austin"). REQUIRED at the
    # API boundary and never inferred from packet text — see jurisdictions.py
    # for why guessing is worse than refusing. Legacy reviews created before
    # this field existed are backfilled to "san_jose".
    jurisdiction: Optional[str]

    # ── ingestion outputs ─────────────────────────────────────────────────────
    documents: list[DocumentInfo]
    all_pages: list[PageInfo]
    sheet_index: list[str]      # titles of detected plan sheets
    detected_forms: list[str]   # form numbers found (e.g. ["312"])

    # ── classification outputs ────────────────────────────────────────────────
    classified_permit_type: Optional[str]

    # ── adu agent outputs ─────────────────────────────────────────────────────
    adu_subtype: Optional[str]           # detached | attached | jadu | garage_conversion | unknown
    adu_construction_type: Optional[str] # new_construction | conversion | unknown

    # ── solar agent outputs ──────────────────────────────────────────────────
    solar_subtype: Optional[str]            # rooftop_pv | ground_mount | combined_pv_ess | storage_only | unknown
    solar_system_size_kw: Optional[float]   # parsed system size in kW DC
    solar_module_count: Optional[int]       # parsed module/panel count
    solar_includes_storage: Optional[bool]  # convenience flag for downstream condition evaluation

    # ── kitchen/bath agent outputs ───────────────────────────────────────────
    kb_subtype: Optional[str]                # kitchen | bathroom | kitchen_and_bath | unknown
    kb_remodel_class: Optional[str]          # major | minor | unknown
    kb_structural_change: Optional[bool]     # wall removal / framing / opening changes detected
    kb_fixture_relocation: Optional[bool]    # fixtures/appliances moved or added (plan-review trigger)
    kb_window_door_change: Optional[bool]    # window/door opening or frame changes
    kb_gas_work: Optional[bool]              # new/relocated/extended gas piping

    # ── garage conversion agent outputs ──────────────────────────────────────
    gc_conversion_use: Optional[str]         # adu | jadu | habitable_space | unknown
    gc_is_adu: Optional[bool]                # conversion creates an ADU/JADU — state parking exemption applies
    gc_partial_garage_remains: Optional[bool]  # part of garage stays a garage — R302.6 separation applies
    gc_has_bedroom: Optional[bool]           # sleeping room created — R310 egress window required
    gc_new_plumbing: Optional[bool]          # new bath/kitchen/laundry — plumbing plan required
    gc_structural_modifications: Optional[bool]  # bearing/shear changes, raised floor, heavy equipment
    gc_raised_floor: Optional[bool]          # raised wood floor over slab — R317/R408 durability + venting

    # ── electrical panel agent outputs ───────────────────────────────────────
    ep_subtype: Optional[str]                # relocation | service_upgrade | subpanel | like_for_like | unknown
    ep_new_service_amps: Optional[int]       # proposed service ampacity (largest standard size detected)
    ep_relocation: Optional[bool]            # panel/service moves — plan review + site plan + PG&E approval
    ep_ev_charger: Optional[bool]            # EVSE drives the upgrade — CEC 625 circuit details
    ep_solar_interplay: Optional[bool]       # PV/ESS backfeed present — 705.12(B) 120% busbar check
    ep_exterior_finish_change: Optional[bool]  # semi-flush→surface / stucco work — R703.1 WRB detail + plan review
    ep_load_calc_required: Optional[bool]    # load added (EV/ADU/electrification) — CEC 220.83/220.87 calc
    ep_plan_review_required: Optional[bool]  # relocation / exterior finish / >400A / undergrounding — SJePlans path

    # ── addition agent outputs ───────────────────────────────────────────────
    add_subtype: Optional[str]               # second_story | single_story | sunroom_enclosure | unknown
    add_addition_sqft: Optional[int]         # parsed addition square footage
    add_total_sqft: Optional[int]            # parsed total/combined dwelling square footage (sprinkler check)
    add_second_story: Optional[bool]         # second-story scope — lateral analysis + SFHP 60% rule guidance
    add_new_bedroom: Optional[bool]          # new sleeping room — R310 egress window schedule required
    add_new_plumbing: Optional[bool]         # bath/kitchen/laundry in addition — plumbing/mechanical plan
    add_structural_calcs_required: Optional[bool]  # second story or engineered scope — stamped calcs required
    add_sfhp_required: Optional[bool]        # >2 stories/30 ft, FAR, historic, riparian — Planning SFHP
    add_sprinklers_triggered: Optional[bool]  # total gross floor area >3,600 sq ft — whole-house NFPA 13D

    # ── decks agent outputs ──────────────────────────────────────────────────
    deck_subtype: Optional[str]              # attached_dwelling | freestanding | unknown
    deck_elevated: Optional[bool]            # walking surface >30" above grade (triggers 42" guard + structural calcs)
    deck_attached_to_dwelling: Optional[bool]  # ledger present — triggers R507.9 ledger + R507.9.2 lateral tie
    deck_has_stairs: Optional[bool]          # 4+ risers — triggers handrail + illumination
    deck_pool_spa: Optional[bool]            # hot tub / spa supported — triggers PE-stamped point-load calc
    deck_wui_zone: Optional[bool]            # in WUI / fire-hazard zone — triggers R337 / Ch 7A materials
    deck_needs_engineering: Optional[bool]   # computed: elevated OR pool_spa OR non-prescriptive span
    # Title 24 Part 6 describes CONDITIONED SPACE, and an uncovered deck has
    # none — so San Francisco's deck checklist asks for a CF1R only where Part
    # 6 has something to describe. A field the agent writes but this class
    # does not declare is dropped on the way through, which is why correcting
    # the checklist and the agent together still changed nothing until these
    # two lines existed.
    deck_over_conditioned_space: Optional[bool]  # roof deck — envelope alteration
    deck_energy_scope: Optional[bool]        # computed: roof deck OR permanent outdoor lighting

    # ── austin review agent outputs (jurisdiction=austin only) ───────────────
    # Written by austin_review, which runs between the type-specialist entry
    # agent and missing_document for Austin packets. These are Austin's
    # cross-cutting review disciplines — they apply across permit types, which
    # is why they live in one node rather than being duplicated into each
    # type agent. All are None on San José reviews.
    atx_subject_to_subchapter_f: Optional[bool]      # LDC Subchapter F "McMansion" FAR/tent/impervious envelope
    atx_multi_unit: Optional[bool]                   # 2-3 units (HOME) — per-unit floor areas differ legitimately
    atx_protected_tree_present: Optional[bool]       # tree ≥19" DBH signalled — §25-8-621 permit + CRZ fencing
    atx_exterior_envelope_change: Optional[bool]     # new structure / exterior modified — Austin Energy BSPA
    atx_trade_permits_required: Optional[bool]       # electrical/plumbing/mechanical scope — declare at application
    atx_structure_45_years_or_older: Optional[bool]  # historic review threshold (no San José analog)
    atx_ess_present: Optional[bool]                  # battery storage — triggers AE DG Plan Review
    atx_requires_building_permit: Optional[bool]     # ground-mount/BIPV solar — Residential Plan Review + stamped plans
    atx_utility_side_work: Optional[bool]            # work utility-side of meter — ESPA + 'Upgrade' EP
    atx_review_disciplines: Optional[list[str]]      # which of the 11 Austin reviews this packet likely triggers

    # ── what the applicant told the builder ──────────────────────────────────
    # Checklist condition flags resolved from a builder project's facts, keyed
    # by the same names the checklists use. Declared here because LangGraph
    # merges state against this TypedDict, and an undeclared key does not
    # survive the graph.
    #
    # Read through `missing_document._condition`, which prefers these over the
    # corpus-derived flags the review agents write: what somebody stated
    # outranks what a keyword scan inferred from their drawings.
    builder_conditions: dict

    # Slot id -> filenames a person said cover that requirement, from the same
    # project. Declared here for the same reason as `builder_conditions`: an
    # undeclared key does not survive the graph.
    #
    # Read by `missing_document` as its highest tier of presence evidence. It
    # answers "is this document in the packet" and nothing else — whether the
    # drawing is adequate stays with the agents that read the drawing.
    builder_documents: dict

    # Requirements our own accepted draft must not be allowed to satisfy.
    #
    # A draft with `satisfies_requirement=False` is rendered into the packet and
    # scanned like any other page — and its text NAMES the document it is a
    # worksheet for, so every corpus tier matches it. A PW1 worksheet made the
    # scanner report the job filing Present on the strength of the words "DOB
    # NOW" that we printed ourselves.
    builder_unsatisfied_slots: list

    # Filenames in this packet that the builder produced. Their contents
    # restate the applicant's intake, so field extraction must not read
    # measurements off them and then compare those against that same intake.
    builder_generated_files: list

    # ── nyc review agent outputs (jurisdiction=nyc only) ─────────────────────
    # Written by nyc_review, in the same graph position austin_review occupies.
    # Where Austin's flags describe the *technical reviews* a packet will face,
    # NYC's describe *filing gates* — who is legally permitted to submit, and
    # which other agency must sign off first. A NYC packet can be technically
    # sound and still be unfileable, which is why the licensing flags exist at
    # all. All are None on San José and Austin reviews.
    nyc_rdp_identified: Optional[bool]               # a NYS PE/RA is named — required Applicant of Record
    nyc_plumbing_scope: Optional[bool]               # plumbing/fuel-gas work — only an LMP may file it
    nyc_licensed_plumber_identified: Optional[bool]  # an LMP / LAA filing is referenced
    nyc_electrical_scope: Optional[bool]             # electrical work — only an LME may file it
    nyc_licensed_electrician_identified: Optional[bool]  # an LME / ED16A filing is referenced
    nyc_asbestos_investigation_required: Optional[bool]  # pre-1987 build — DEP ACP-5/ACP-7 before permit
    nyc_year_built: Optional[int]                    # construction year, explicit if stated else inferred
    nyc_landmark_or_historic: Optional[bool]         # LPC permit required BEFORE the DOB filing
    nyc_occupied_during_construction: Optional[bool] # Tenant Protection Plan required (AC §28-104.8.4)
    nyc_coop_or_condo: Optional[bool]                # private board alteration agreement gate
    nyc_co_change: Optional[bool]                    # Alteration-CO — new/amended Certificate of Occupancy
    nyc_flood_zone: Optional[bool]                   # BC Appendix G / substantial-improvement math
    nyc_ess_present: Optional[bool]                  # battery storage — FDNY COA + 3 RCNY §608-01
    nyc_cellar_conflict: Optional[bool]              # "cellar" used alongside habitable space — not a legal DU
    nyc_review_gates: Optional[list[str]]            # gates and agencies this packet likely passes through

    # ── sf review agent outputs (jurisdiction=san_francisco only) ────────────
    # Written by sf_review, same graph position as austin_review / nyc_review.
    #
    # The pattern across the three is worth naming, because it is what the
    # jurisdiction axis is actually modelling. Austin's flags describe the
    # technical REVIEWS a packet faces; NYC's describe filing GATES — who may
    # legally submit; San Francisco's describe EXPOSURE — the discretionary
    # clocks and parallel approval paths a packet has walked into. An SF packet
    # is almost never unfileable, but it can very easily be two months slower
    # than the applicant planned, and none of that is visible in the drawings.
    #
    # All are None on San José, Austin and NYC reviews.
    sf_section_311_exposure: Optional[bool]          # exterior expansion ⇒ 30-day neighbour notification + DR risk
    sf_historic_resource: Optional[bool]             # Article 10/11 or Category A/B referenced
    sf_historic_determination_present: Optional[bool]  # a COA / HRE / "not a resource" determination is shown
    sf_unit_loss_scope: Optional[bool]               # §317 demolition, merger, conversion or unauthorized unit
    sf_adu_program: Optional[str]                    # "state" | "local" | None when undeclared (the finding)
    sf_adu_state_program: Optional[bool]             # State program ⇒ ministerial, 60 days, §311-exempt, JADU allowed
    sf_adu_local_program: Optional[bool]             # Local program ⇒ §311 + Notice of Addition + Rent Board declaration
    sf_jadu_owner_occupancy: Optional[bool]          # AB 1154 — required only when the JADU shares sanitation
    sf_agent_filed: Optional[bool]                   # agent, not owner ⇒ authorization must be <30 days old
    sf_authorization_age_days: Optional[int]         # days since the owner signed; None when unreadable
    sf_site_permit_path: Optional[bool]              # two-stage Form 1/2 site permit plus numbered addenda
    sf_review_gates: Optional[list[str]]             # SF-specific controls this packet was evaluated against

    # ── zoning agent outputs ──────────────────────────────────────────────────
    zoning_district: Optional[str]           # e.g. "R1-8"
    parcel_info: Optional[dict[str, Any]]   # geocode, lot area, APN, overlays, source timestamp

    # ── site plan agent outputs ───────────────────────────────────────────────
    site_plan_check: Optional[dict[str, Any]]  # structured site plan completeness analysis

    # ── plan consistency agent outputs ────────────────────────────────────────
    consistency_check: Optional[dict[str, Any]]  # cross-sheet consistency analysis

    # ── policy retrieval agent outputs ────────────────────────────────────────
    policy_citations: Optional[list[dict[str, Any]]]  # retrieved policy snippets with citations

    # ── validation outputs (populated by downstream agents) ──────────────────
    findings: Annotated[list[Finding], operator.add]
    extracted_fields: Optional[dict[str, Any]]  # structured field table from field_validator

    # ── scoring / report (populated last) ────────────────────────────────────
    readiness_score: Optional[int]
    correction_risk: Optional[str]
    confidence_score: Optional[str]
    risk_deduction_log: Optional[list[dict[str, Any]]]  # weighted deduction breakdown from risk_scoring
    report: Optional[dict[str, Any]]

    # ── execution metadata ────────────────────────────────────────────────────
    errors: Annotated[list[str], operator.add]
    agent_log: Annotated[list[str], operator.add]
