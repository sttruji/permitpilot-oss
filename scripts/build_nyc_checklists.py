#!/usr/bin/env python3
"""
Build the NYC checklists → backend/data/checklists/nyc/*_checklist.yaml

**Why these are generated when San José's and Austin's are hand-written.**

The shape of the jurisdiction decides. San José's checklists share almost
nothing: a deck needs CRC R507 items, solar needs NEC 690 items, and the overlap
is a couple of generic lines. Austin's share more — the tree survey and the
Austin Energy application recur — but each type still enters through its own web
form with its own document list, so a hand-written file per type reads naturally.

New York City is different in degree enough to be different in kind. Ten of the
roughly sixteen items on every NYC checklist are the same items, because NYC's
rejection surface is a filing gate rather than a document list: the Registered
Design Professional, the Licensed Master Plumber, the Licensed Master
Electrician, the DEP asbestos investigation, the LPC approval, the Tenant
Protection Plan, the energy analysis, the Technical Reports, the flood
documentation and the cost affidavit apply whether you are building a deck or a
dwelling unit. Hand-writing those into seven files would create seventy copies of
ten facts — including the April 1 1987 asbestos date, the Local Law 154 of 2017
vs 2021 collision, and the rule that the special inspector cannot work for the
General Contractor. Those are precisely the facts that drift.

`code_vocabulary.py` already carries this lesson in its docstring: duplicated
knowledge is the bug, one table is the fix. Same call here.

Re-run after editing CORE or TYPES:
    python scripts/build_nyc_checklists.py

The emitted YAML carries a "generated" header so nobody edits the output and
loses it on the next build. Everything else about the files — schema, loader,
resolver path — is identical to the hand-written jurisdictions.
"""

from __future__ import annotations

import textwrap
from pathlib import Path

OUT_DIR = (
    Path(__file__).resolve().parent.parent
    / "backend" / "data" / "checklists" / "nyc"
)

SOURCES = """\
#   - DOB NOW: Build — https://www.nyc.gov/site/buildings/industry/dob-now-build.page
#   - Professional Certification —
#     https://www.nyc.gov/site/buildings/industry/professional-certification.page
#   - Project Requirements: Asbestos (AC 28-106.1, April 1 1987) —
#     https://www.nyc.gov/site/buildings/dob/project-requirements-asbestos.page
#   - LPC Applications — https://www.nyc.gov/site/lpc/applications/applications.page
#   - TPP Requirements (AC 28-104.8.4, LL154/2017, LL106/2019) —
#     https://www.nyc.gov/site/buildings/safety/tpp-requirements.page
#   - Special Inspections — https://www.nyc.gov/site/buildings/industry/special-inspections.page
#   - Project Requirements for Owner: Plumbing —
#     https://www.nyc.gov/site/buildings/property-or-business-owner/project-requirements-owner-plumbing.page
#   - Energy Conservation Code (2025 NYCECC, eff. 2026-03-30) —
#     https://www.nyc.gov/site/buildings/codes/energy-conservation-code.page
#
# Full research trail: docs/research/nyc_permits.md
"""

# An item is (id, name, aliases, required, condition, severity, description).
Item = tuple[str, str, list[str], str, str, str, str]


def item(id_, name, aliases, required, condition, severity, description) -> Item:
    return (id_, name, aliases, required, condition, severity, description)


# ── the shared filing gate ────────────────────────────────────────────────────
#
# Present on every NYC checklist. Order is deliberate: the two items that make a
# filing legally submittable at all come first, so they lead the report.

def core(*, plumbing_severity: str = "high",
         electrical_severity: str = "high") -> list[Item]:
    """
    The shared NYC core.

    `plumbing_severity` / `electrical_severity` are parameters because the trade
    filings are not equally load-bearing across types: a bathroom remodel
    without an LMP is dead on arrival (critical), while a deck that happens to
    mention a light fixture is not (high). Everything else in the core is
    identical by construction.
    """
    return [
        item(
            "dob_now_job_filing",
            "DOB NOW: Build Job Filing (PW1)",
            ["pw1", "job filing", "dob now", "plans work application",
             "alteration application", "work permit application"],
            "always", "", "critical",
            "The job filing submitted in DOB NOW: Build, identifying job type, "
            "work type and review type (Standard Plan Review or Professional "
            "Certification). These selections cannot be changed after filing, "
            "so an incorrect choice is a restart rather than a correction.",
        ),
        item(
            "rdp_sealed_drawings",
            "Registered Design Professional — sealed drawings and Applicant of Record",
            ["registered architect", "professional engineer",
             "registered design professional", "applicant of record",
             "signed and sealed", "architect seal", "engineer seal"],
            "always", "", "critical",
            "Only a New York State licensed PE or RA may submit the filing, and "
            "they sign and seal every drawing, statement and document as "
            "Applicant of Record. A registered Filing Representative may prepare "
            "the application but may not submit it, and an owner cannot "
            "self-file. Without an RDP the job is not fileable at all.",
        ),
        item(
            "asbestos_investigation",
            "Asbestos Investigation (ACP-5 / ACP-7) or Exemption",
            ["asbestos", "acp-5", "acp5", "acp-7", "acp7",
             "certified asbestos investigator", "asbestos exemption",
             "asbestos assessment"],
            "conditional", "nyc_asbestos_investigation_required", "critical",
            "Buildings constructed before April 1, 1987 need a DEP asbestos "
            "investigation by a Certified Asbestos Investigator before DOB will "
            "issue a permit. The usual result is an ACP-5 filed in DEP's ARTS "
            "system with the control number carried onto the PW1; abatement "
            "scope becomes an ACP-7 followed by an ACP-21. AC 28-106.1 exempts "
            "buildings constructed after that date, and the exemption may be "
            "claimed at intake.",
        ),
        item(
            "landmarks_approval",
            "Landmarks Preservation Commission Approval (CNE / PMW / C of A)",
            ["landmark", "landmarks preservation", "certificate of no effect",
             "certificate of appropriateness", "permit for minor work",
             "historic district", "portico"],
            "conditional", "nyc_landmark_or_historic", "critical",
            "Landmarked buildings and buildings inside historic districts need "
            "a Landmarks Preservation Commission permit BEFORE the DOB filing, "
            "uploaded with the initial submission. LPC issues a Certificate of "
            "No Effect, a Permit for Minor Work, or a Certificate of "
            "Appropriateness depending on scope. The sequencing is the point: "
            "this cannot be cleared later in response to DOB objections.",
        ),
        item(
            "tenant_protection_plan",
            "Tenant Protection Plan (TPP)",
            ["tenant protection plan", "tpp", "occupied during construction",
             "notice to occupants", "occupied dwelling"],
            "conditional", "nyc_occupied_during_construction", "critical",
            "Required where any dwelling unit will be occupied during "
            "construction (AC 28-104.8.4), signed by BOTH the Registered Design "
            "Professional and the owner, covering egress, fire safety, "
            "structural safety, health requirements, housing standards and "
            "noise. Approved after job approval and before permit issuance. "
            "Local Law 154 of 2017 requires 72 hours' written notice to DOB "
            "before work starts, and Local Law 106 of 2019 governs the Notice "
            "to Occupants. (Local Law 154 of 2021 is a different law entirely — "
            "building electrification.)",
        ),
        item(
            "plumbing_lmp_filing",
            "Plumbing Filing by a Licensed Master Plumber",
            ["licensed master plumber", "master plumber", "lmp",
             "plumbing application", "limited alteration application", "laa",
             "riser diagram"],
            "conditional", "nyc_plumbing_scope", plumbing_severity,
            "Only a Licensed Master Plumber may file plumbing or fuel-gas work "
            "— not the owner, not the general contractor, not the architect. "
            "Minor repair and replacement goes on a Limited Alteration "
            "Application, issued only to an LMP; scope beyond a Limited "
            "Plumbing Alteration additionally requires PE or RA drawings.",
        ),
        item(
            "electrical_lme_filing",
            "Electrical Filing by a Licensed Master Electrician",
            ["licensed master electrician", "master electrician", "lme",
             "electrical application", "ed16a", "electrical permit"],
            "conditional", "nyc_electrical_scope", electrical_severity,
            "A separate electrical filing that only a NYC Licensed Master "
            "Electrician may submit, working for a registered NYC electrical "
            "firm and maintaining a place of business in the city rather than a "
            "home office (AC 28-408, 28-410). Homeowners cannot self-file "
            "electrical work under any circumstances.",
        ),
        item(
            "energy_analysis",
            "NYCECC Tabular Energy Analysis",
            ["energy analysis", "nycecc", "energy conservation code",
             "rescheck", "comcheck", "u-factor", "r-value"],
            "always", "", "high",
            "Tabular energy analysis on the plans per RCNY 5000-01, with the "
            "correct residential or commercial NYCECC statements and the "
            "associated progress inspections identified. Applications complete "
            "on or after 2026-03-30 fall under the 2025 NYCECC (2024 IECC / "
            "ASHRAE 90.1-2022 basis), under which historic buildings are no "
            "longer automatically exempt. If REScheck is used it must be the "
            "2025 New York City version — the IECC version is not accepted.",
        ),
        item(
            "technical_reports_special_inspections",
            "Technical Reports (TR1) / Special Inspections",
            ["technical report", "tr1", "tr-1", "special inspection",
             "special inspector", "progress inspection", "inspection agency"],
            "always", "", "high",
            "Technical Reports identifying the registered Special Inspection "
            "Agency responsible for each required inspection, named before the "
            "permit issues. The special inspector must be a third party and "
            "cannot work for the General Contractor. For Occupancy Group R-3 "
            "buildings three stories or less, a registered design professional "
            "with relevant experience may perform most special inspections, "
            "though excavation and foundation work needs more.",
        ),
        item(
            "flood_compliance",
            "Flood-Resistant Construction Documentation (BC Appendix G)",
            ["flood", "floodplain", "base flood elevation",
             "design flood elevation", "substantial improvement", "firm panel",
             "appendix g", "flood hazard"],
            "conditional", "nyc_flood_zone", "high",
            "FIRM/PFIRM panel reference, base flood elevation, design flood "
            "elevation, the flood lines shown on the elevations, and the "
            "substantial-improvement calculation. Work costing 50 percent or "
            "more of the structure's pre-improvement market value forces the "
            "whole building into full flood compliance as if newly built.",
        ),
        item(
            "cost_affidavit",
            "Cost Affidavit (PW3)",
            ["cost affidavit", "pw3", "estimated cost", "construction cost"],
            "always", "", "medium",
            "Declared cost of the work, filed with the job and verified at "
            "sign-off. It drives the filing fee and, in the floodplain, feeds "
            "the substantial-improvement calculation.",
        ),
    ]


ZONING_ITEM = item(
    "zoning_analysis",
    "Zoning Analysis (ZR district, FAR, yards, height)",
    ["zoning analysis", "zoning diagram", "floor area ratio", "far calculation",
     "lot coverage", "yard", "sky exposure plane", "perimeter wall height"],
    "always", "", "high",
    "District, floor area ratio, lot coverage, required front, side and rear "
    "yards, and height governed by perimeter wall height or sky exposure plane "
    "depending on the district, taken from the current Zoning Resolution and "
    "the district shown on ZoLa. Note that a basement is a story and a cellar "
    "is not, which changes both the story count and the floor area.",
)

CO_ITEM = item(
    "certificate_of_occupancy_documentation",
    "Existing Certificate of Occupancy / proposed CO change",
    ["certificate of occupancy", "existing c of o",
     "amended certificate of occupancy", "use group",
     "occupancy classification", "letter of no objection"],
    "conditional", "nyc_co_change", "critical",
    "Work that changes occupancy or use, alters egress substantially, or "
    "changes the number of stories is an Alteration-CO and ends in a new or "
    "amended Certificate of Occupancy under AC 28-118.3. Provide the existing "
    "CO — or a Letter of No Objection where the building predates COs — and the "
    "proposed amended CO. Work that does not change the CO ends instead in a "
    "Letter of Completion.",
)

PLANS_ITEM = item(
    "existing_proposed_plans",
    "Existing and Proposed Floor Plans, Elevations and Sections",
    ["floor plan", "existing plan", "proposed plan", "elevation", "section",
     "demolition plan"],
    "always", "", "critical",
    "Existing and proposed conditions for every affected level, with "
    "dimensions, room labels, ceiling heights, and window and door sizes or a "
    "schedule, plus elevations and sections where the envelope or level "
    "relationships change.",
)

CELLAR_ITEM = item(
    "cellar_basement_determination",
    "Basement vs. Cellar Determination",
    ["cellar", "basement", "curb level", "below grade"],
    "conditional", "nyc_cellar_conflict", "high",
    "A basement has at least half its height above curb level and may contain a "
    "dwelling unit; a cellar has more than half below and generally may not, "
    "and is not a story. City of Yes allows basement apartments as an ADU "
    "typology but not cellar apartments. Show the curb-level relationship on "
    "the section — the drawing governs, not the label.",
)


# ── per-type checklists ───────────────────────────────────────────────────────

TYPES: dict[str, dict] = {
    "adu_checklist.yaml": {
        "title": "Accessory Dwelling Unit (ADU)",
        "notes": (
            "Creating a dwelling unit is a change of occupancy, so an ADU is an\n"
            "# Alteration-CO — or a New Building for a detached backyard cottage — and\n"
            "# ends in a new or amended Certificate of Occupancy, not a Letter of\n"
            "# Completion.\n"
            "#\n"
            "# NYC requires owner-occupancy for an ADU, which is the OPPOSITE of Austin's\n"
            "# HOME amendments. It is a zoning eligibility condition rather than a San José\n"
            "# style recorded deed restriction, so it lives in the eligibility item below\n"
            "# and does NOT justify importing Form 312 / 313."
        ),
        "core_kwargs": {"plumbing_severity": "critical",
                        "electrical_severity": "critical"},
        "extra": [
            item(
                "adu_eligibility_statement",
                "ADU Zoning Eligibility Statement (City of Yes)",
                ["accessory dwelling unit", "adu", "city of yes",
                 "owner occupancy", "800 square feet", "backyard cottage"],
                "always", "", "critical",
                "Demonstration that the proposed ADU qualifies: 800 sq ft or "
                "less, on the same lot as a one- or two-family home, with the "
                "owner residing at the property. Confirm the lot is not in the "
                "expanded flood area (2050/2080 floodplains), which bars "
                "basement and detached ADUs, and for a detached ADU that the "
                "lot is not in a historic district or in R1-2A, R2A or R3A "
                "outside the greater transit zone.",
            ),
            ZONING_ITEM, PLANS_ITEM, CO_ITEM, CELLAR_ITEM,
        ],
    },
    "garage_conversion_checklist.yaml": {
        "title": "Garage Conversion",
        "notes": (
            "A garage conversion is not a distinct DOB permit type — it is an\n"
            "# Alteration, and where it creates a dwelling unit it is an Alteration-CO and\n"
            "# also one of the ADU typologies recognized by City of Yes.\n"
            "#\n"
            "# NO REPLACEMENT PARKING ITEM. City of Yes exempted conversions from parking\n"
            "# mandates citywide, so San José's Title 20 Ch. 20.90 replacement-parking\n"
            "# requirement has no NYC counterpart. The outcome matches Austin's but the\n"
            "# reasoning does not — Austin abolished minimums outright, while NYC kept them\n"
            "# in three transit zones and carved out this use — so the reasoning must not\n"
            "# be copied across to other NYC types."
        ),
        "core_kwargs": {"plumbing_severity": "critical",
                        "electrical_severity": "critical"},
        "extra": [
            ZONING_ITEM, PLANS_ITEM, CO_ITEM, CELLAR_ITEM,
            item(
                "habitability_compliance",
                "Habitability Compliance (light, air, ceiling height, egress)",
                ["ceiling height", "natural light", "ventilation", "egress",
                 "window area", "habitable room", "means of egress"],
                "always", "", "high",
                "A converted garage becoming habitable space must satisfy the "
                "NYC Building Code requirements for ceiling height, natural "
                "light and ventilation, and means of egress. Note that New York "
                "City does not adopt the IRC, so these are NYC Building Code "
                "provisions rather than IRC R303/R304/R310 sections.",
            ),
        ],
    },
    "interior_remodel_checklist.yaml": {
        "title": "Interior Remodel (kitchen + bathroom)",
        "notes": (
            "Kitchen and bathroom remodels share one checklist, as they do in Austin.\n"
            "# Filed as an Alteration with no CO change, ending in a Letter of Completion.\n"
            "#\n"
            "# The gate here is PLUMBING. Fixture relocation exceeds ordinary plumbing work\n"
            "# and needs an LMP filing; only an LMP may hold an LAA. And in a NYC co-op or\n"
            "# condo the building is occupied during construction essentially by definition,\n"
            "# so the Tenant Protection Plan is the rule rather than the exception."
        ),
        "core_kwargs": {"plumbing_severity": "critical",
                        "electrical_severity": "critical"},
        "extra": [
            PLANS_ITEM,
            item(
                "hic_contractor_license",
                "Home Improvement Contractor (HIC) License",
                ["home improvement contractor", "hic license", "dcwp",
                 "department of consumer", "contractor license"],
                "always", "", "medium",
                "Alteration work in one- to four-family homes and in individual "
                "condominium or cooperative apartments requires a Home "
                "Improvement Contractor license issued by the Department of "
                "Consumer and Worker Protection. This applies even to work that "
                "needs no DOB permit — exemption from a permit is not exemption "
                "from licensing.",
            ),
            item(
                "building_alteration_agreement",
                "Building Alteration Agreement (co-op / condo)",
                ["alteration agreement", "board approval", "managing agent",
                 "cooperative", "condominium", "house rules"],
                "conditional", "nyc_occupied_during_construction", "medium",
                "Most New York City cooperatives and condominiums require a "
                "signed alteration agreement and board approval before work "
                "begins. This is a private requirement rather than a DOB one, "
                "so it will not appear as a DOB objection — but it stops the "
                "job just as effectively, and it is usually the long pole on a "
                "Manhattan or Brooklyn apartment remodel.",
            ),
        ],
    },
    "deck_checklist.yaml": {
        "title": "Deck / Porch",
        "notes": (
            "New York City does NOT combine pools and decks into one permit type the way\n"
            "# Austin does, and it has not adopted the ISPSC — pools are NYC Building Code\n"
            "# §3109. This checklist covers decks and porches; the pool item below is the\n"
            "# conditional bridge for a packet that includes one.\n"
            "#\n"
            "# DOB publishes unusually specific dimensional requirements for decks. They are\n"
            "# reproduced in the dimensional item below, cited to the DOB page they came\n"
            "# from. See the Known Gaps section of docs/research/nyc_permits.md on the\n"
            "# 5-inch rail spacing figure specifically."
        ),
        "core_kwargs": {"plumbing_severity": "medium",
                        "electrical_severity": "medium"},
        "extra": [
            ZONING_ITEM,
            item(
                "structural_plans_details",
                "Structural Plans, Framing and Foundation Details",
                ["framing plan", "foundation plan", "structural detail",
                 "footing", "joist", "beam", "ledger", "post"],
                "always", "", "critical",
                "Framing and foundation plans with connection details. Only a "
                "New York State licensed PE or RA may design a deck or porch in "
                "New York City, so these drawings are sealed by definition.",
            ),
            item(
                "deck_dimensional_compliance",
                "Deck Dimensional and Materials Compliance",
                ["rear yard", "property line", "guard", "railing",
                 "rail spacing", "live load", "40 psf", "combustible"],
                "always", "", "high",
                "DOB's stated requirements for decks and porches: depth up to 8 "
                "feet from the building into the rear yard (Zoning Resolution "
                "and DOB TPPN 4/03); at least 3 feet between the sides of the "
                "deck and the property line; spaces between rails and posts no "
                "more than 5 inches; bracing at column and beam connections for "
                "elevated decks; floor loads supporting at least 40 pounds per "
                "square foot; proper anchors rather than nails; combustible "
                "materials such as wood not permitted within 3 feet of lot "
                "lines or in multiple dwellings; and no storage below the deck. "
                "A roof over the deck may reclassify it as an additional room, "
                "changing both the zoning math and the applicable provisions.",
            ),
            item(
                "pool_compliance",
                "Swimming Pool Compliance (BC §3109)",
                ["swimming pool", "pool", "spa", "hot tub", "pool barrier",
                 "pool fence"],
                "conditional", "deck_pool_spa", "high",
                "Pools are governed by NYC Building Code §3109 — New York City "
                "has not adopted the ISPSC, so an ISPSC citation is to a code "
                "the city does not enforce. Sections 3109.3 through 3109.5.4.7 "
                "cover electrical precautions, materials, wall and bottom "
                "slopes, ladders and handholds, walkways, depth markings, "
                "diving boards, fences gates and locks, and overhead clearance. "
                "Never place a pool on a deck that has not been structurally "
                "engineered for the load.",
            ),
        ],
    },
    "addition_checklist.yaml": {
        "title": "Addition / Enlargement",
        "notes": (
            "An enlargement is any addition of gross floor area (Building Code) or of\n"
            "# floor area to a building or zoning lot (Zoning Resolution). Adding a complete\n"
            "# story or changing use makes it an Alteration-CO with a new or amended\n"
            "# Certificate of Occupancy; a large enough project is a New Building.\n"
            "#\n"
            "# This is the type where the flood substantial-improvement calculation is most\n"
            "# likely to bind, and where the zoning envelope does the most work."
        ),
        "core_kwargs": {"plumbing_severity": "critical",
                        "electrical_severity": "critical"},
        "extra": [
            ZONING_ITEM, PLANS_ITEM, CO_ITEM,
            item(
                "structural_plans_details",
                "Structural Plans — Foundation, Framing and Lateral",
                ["framing plan", "foundation plan", "structural detail",
                 "structural calculation", "lateral", "connection detail"],
                "always", "", "critical",
                "Foundation and framing plans with connection details and, "
                "where the scope calls for it, sealed structural calculations. "
                "The lateral design basis is set by NYC Building Code Chapter "
                "16 — not by California seismic design categories and not by "
                "Austin's wind-bracing regime.",
            ),
            item(
                "site_survey",
                "Survey / Plot Plan by a Registered Land Surveyor",
                ["survey", "plot plan", "site plan", "land surveyor",
                 "property line", "lot dimensions"],
                "always", "", "high",
                "A plot plan showing lot dimensions, existing and proposed "
                "building footprints, yards and distances to property lines. "
                "New York State licenses Registered Land Surveyors "
                "specifically, and an enlargement's zoning analysis depends on "
                "the survey being right.",
            ),
        ],
    },
    "electrical_checklist.yaml": {
        "title": "Electrical Service / Panel Upgrade",
        "notes": (
            "The controlling fact is that ONLY a NYC Licensed Master Electrician may file\n"
            "# electrical work — a homeowner cannot self-file under any circumstances. That\n"
            "# makes the LME item critical here rather than merely high.\n"
            "#\n"
            "# Code basis is the 2025 NYC Electrical Code (NFPA 70-2020 with NYC\n"
            "# amendments), NOT the 2023 NEC that Austin uses and NOT the California\n"
            "# Electrical Code. NEC article numbers carry over; the amendments do not.\n"
            "#\n"
            "# DOB Electrical Plan Review is required only at 1000 kVA or above 600 volts,\n"
            "# which is far outside residential scope — so a residential panel upgrade is a\n"
            "# permit-and-inspection path, not a plan-review path. Con Edison is an\n"
            "# investor-owned utility beside the permit path, the opposite of Austin Energy."
        ),
        "core_kwargs": {"plumbing_severity": "medium",
                        "electrical_severity": "critical"},
        "extra": [
            item(
                "load_calculation",
                "Service Load Calculation",
                ["load calculation", "load calc", "service size", "ampacity",
                 "demand load", "220.83", "220.87"],
                "always", "", "high",
                "Calculation supporting the proposed service size under the "
                "2025 NYC Electrical Code. NEC article numbering carries over "
                "from NFPA 70-2020, but the New York City amendments differ "
                "from both the plain NEC and the California Electrical Code.",
            ),
            item(
                "panel_schedule_riser",
                "Panel Schedule and Riser / Single-Line Diagram",
                ["panel schedule", "riser diagram", "single line diagram",
                 "one line diagram", "circuit directory"],
                "always", "", "high",
                "Panel schedule with circuit directory and a riser or "
                "single-line diagram showing the service entrance, main "
                "disconnect, grounding and bonding, and the distribution to "
                "subpanels.",
            ),
            item(
                "utility_service_coordination",
                "Con Edison Service Coordination",
                ["con edison", "coned", "utility", "service application",
                 "meter", "psegli", "pseg long island"],
                "always", "", "medium",
                "Con Edison is an investor-owned utility, so its service work "
                "runs alongside the DOB permit rather than inside it — the "
                "opposite of Austin Energy, which is a city department whose "
                "review holds the permit. Coordinate the service application, "
                "meter work and any service upgrade with Con Edison (or PSEG "
                "Long Island in the Rockaways) in parallel with the filing.",
            ),
        ],
    },
    "solar_checklist.yaml": {
        "title": "Solar / Storage",
        "notes": (
            "The highest-value NYC solar check is a SEQUENCING one: the electrical job\n"
            "# number must be entered as a Related Job on the PW1 tab BEFORE the Alteration\n"
            "# application is submitted. Miss it and a Post Approval Amendment is required\n"
            "# before any permit can issue. The electrical permit must then be issued before\n"
            "# the General Contractor can request the solar work permit.\n"
            "#\n"
            "# Energy storage is a separate track with a hard prerequisite: no FDNY\n"
            "# Certificate of Approval, no plan review at all."
        ),
        "core_kwargs": {"plumbing_severity": "medium",
                        "electrical_severity": "critical"},
        "extra": [
            item(
                "electrical_related_job_link",
                "Electrical Job Linked as a Related Job on the PW1",
                # Deliberately NARROW. "related job" is a PW1 field label that
                # appears whether or not a value was entered, and "ed16a" /
                # "electrical job number" / "photo voltaic" appear on the
                # electrical sheet regardless — so the broad list marked this
                # satisfied on a packet whose PW1 said "not entered", and the
                # synthetic solar fixture scored 100 with the defect present.
                # The linkage decision now belongs to nyc_review, which reads
                # the window around the phrase; these aliases only match text
                # that states the linkage outright.
                ["linked as a related job", "related job number",
                 "related job entered"],
                "always", "", "critical",
                "The LME's electrical application (ED16A) must be entered as a "
                "Related Job on the PW1 tab BEFORE the Alteration application "
                "is submitted to DOB. If it is not, a Post Approval Amendment "
                "must be filed to add it before a permit can issue. The "
                "electrical filing uses Category of Work 'Sustainable Energy "
                "Installs' with Sustainable Type 'Photo Voltaic'.",
            ),
            item(
                "site_roof_plans_equipment",
                "Plot, Site and Roof Plans with Equipment Locations",
                ["plot plan", "site plan", "roof plan", "elevation",
                 "main meter", "ac disconnect", "inverter"],
                "always", "", "critical",
                "Plot plan showing buildings, streets, trees, structures, "
                "utilities, site hazards and adjacent buildings; site, roof and "
                "elevation drawings showing the proposed modules and equipment "
                "with the main meter, AC disconnect switch and inverter "
                "locations called out; and the height and setback requirements "
                "for the specific zoning district so zoning compliance can be "
                "verified.",
            ),
            item(
                "structural_wind_racking",
                "Structural and Wind Analysis with Racking / Anchorage Details",
                ["structural analysis", "wind analysis", "racking",
                 "anchorage", "attachment detail", "uplift"],
                "always", "", "high",
                "Structural and wind analysis statements, plus full racking "
                "system and anchorage details listed as an assembly with its "
                "structural criteria.",
            ),
            item(
                "fire_code_access_compliance",
                "Fire Code Rooftop Access and Path Compliance",
                ["fire code", "fdny", "rooftop access", "access path",
                 "clear path", "landing", "placard", "marking"],
                "always", "", "high",
                "Fire Code compliance is demonstrated on the DOB submittal "
                "itself — access landings, fire access paths and railings "
                "dimensioned and drawn to scale, with all required markings and "
                "placards shown. A filing in full compliance needs no separate "
                "FDNY application. Where compliance is not possible, a Rooftop "
                "Access Variance (TM-5) must be filed with FDNY and approved "
                "BEFORE the DOB application, with the Letter of Acceptance "
                "uploaded alongside it.",
            ),
            item(
                "ess_fdny_certificate_of_approval",
                "FDNY Certificate of Approval for Energy Storage",
                ["certificate of approval", "coa", "ul 9540", "ul 9540a",
                 "ul 1973", "hazard mitigation analysis", "energy storage",
                 "battery"],
                "conditional", "nyc_ess_present", "critical",
                "Every ESS product must hold an FDNY Certificate of Approval "
                "before any site-specific plan review will be considered — no "
                "COA, no review. The COA rests on UL 1741, UL 1973 and UL 9540 "
                "listings plus full-scale UL 9540A thermal-runaway testing and "
                "a Hazard Mitigation Analysis sealed by a NYS PE or RA. A DOB "
                "construction work permit is required for every stationary ESS "
                "of any size; only outdoor stationary units of 2 kWh or less "
                "are excepted from the COA. All indoor systems, and outdoor "
                "systems over 20 kWh aggregate, must additionally be inspected "
                "and permitted by FDNY (2022 NYC Fire Code §608, 3 RCNY "
                "§608-01).",
            ),
            item(
                "solar_tax_abatement",
                "Solar Property Tax Abatement Election",
                ["tax abatement", "pta", "property tax abatement",
                 "abatement application"],
                "always", "", "medium",
                "The Tax Abatement tab only appears if the PW1 property tax "
                "abatement question is answered yes, and solar included in a "
                "New Building application needs a separate filing to claim it. "
                "Construction Sign-Off must be requested by March 15 for the "
                "abatement to apply to that July 1 tax year.",
            ),
        ],
    },
}


def render(filename: str, spec: dict) -> str:
    core_items = core(**spec.get("core_kwargs", {}))
    # Type-specific items lead, then the shared gate, except that the two items
    # which decide whether the filing is submittable at all stay at the top.
    head = core_items[:2]
    rest = core_items[2:]
    items = head + list(spec["extra"]) + rest

    seen: set[str] = set()
    for it in items:
        if it[0] in seen:
            raise SystemExit(f"{filename}: duplicate item id {it[0]!r}")
        seen.add(it[0])

    lines = [
        f"# New York City, NY — {spec['title']} submittal checklist",
        "#",
        "# GENERATED by scripts/build_nyc_checklists.py — edit that file, not this one.",
        "#",
        "# Ten of these items are the shared NYC filing gate, defined once in the",
        "# generator. NYC's rejection surface is who may file rather than which",
        "# documents a per-type form lists, so the overlap between types is far larger",
        "# than in San José or Austin. See the generator's docstring.",
        "#",
        "# Sources:",
        SOURCES.rstrip(),
        "#",
        f"# {spec['notes']}",
        "",
        "documents:",
    ]

    for id_, name, aliases, required, condition, severity, description in items:
        lines.append(f"  - id: {id_}")
        lines.append(f'    name: "{name}"')
        lines.append("    aliases:")
        for a in aliases:
            # Always quote. An alias like `220.83` (an NEC article) is a YAML
            # float unquoted, and the tier-3 alias scan does substring and regex
            # matching against strings — a float alias raises TypeError when the
            # fields are joined. Caught by
            # test_nyc_checklists_never_require_a_california_or_austin_artifact,
            # which blew up on `" ".join(...)` rather than on the assertion.
            escaped = a.replace('"', '\\"')
            lines.append(f'      - "{escaped}"')
        lines.append(f"    required: {required}")
        if required == "conditional":
            lines.append(f"    condition: {condition}")
        lines.append(f"    severity: {severity}")
        lines.append("    description: >")
        for line in textwrap.wrap(" ".join(description.split()), width=72):
            lines.append(f"      {line}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    for filename, spec in TYPES.items():
        (OUT_DIR / filename).write_text(render(filename, spec), encoding="utf-8")
        print(f"wrote {filename}")
    print(f"\n{len(TYPES)} checklists → {OUT_DIR}")


if __name__ == "__main__":
    main()
