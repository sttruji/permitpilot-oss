#!/usr/bin/env python3
"""
Generate the San Francisco checklists → backend/data/checklists/san_francisco/

Why generated rather than hand-written, same test the playbook asks for: count
the overlap first, then choose. San José and Austin checklists are hand-written
because their required document sets genuinely differ per type. NYC's are
generated because ten of ~16 items are the shared filing gate.

San Francisco lands with NYC, for its own reason. **Its rejection surface is a
discretionary clock, and a clock does not care what you are building.** Planning
Code §311 fires on any residential alteration in an RH or RM district that
increases exterior dimensions — deck, addition or ADU alike. §317, Article 10/11
historic review, the 30-day agent authorization and the 2025 code cutover are
equally type-agnostic. Twelve of ~17 items are shared, so they are defined once
in `core()` and a change lands in five files at a time.

**What is deliberately NOT here.** No re-statement of CRC framing tables, Title
24 mechanics or CALGreen measure lists beyond naming the required document. San
Francisco enforces the same California codes as San José and the shared
type-specialist agents already check them — correctly, since
`applies_california_code()` replaced `is_san_jose()`. Restating them would mean
two places to fix when the state amends a section.

Regenerate after editing:
    python scripts/build_sf_checklists.py

Sources are listed in SOURCES below; every one was verified HTTP 200 while this
was written. Full research trail: docs/research/san_francisco_permits.md
"""

from __future__ import annotations

import textwrap
from pathlib import Path

OUT_DIR = (
    Path(__file__).resolve().parent.parent
    / "backend" / "data" / "checklists" / "san_francisco"
)

SOURCES = """\
#   - Current SF building codes (2025, operative 2026-01-01, no grace period) —
#     https://www.sf.gov/resource--2025--current-san-francisco-building-codes
#   - Permit Services at DBI (four filing routes) —
#     https://www.sf.gov/departments--department-building-inspection--permit-services-dbi
#   - Form 3/8 over-the-counter application —
#     https://www.sf.gov/fill-out-your-over-counter-building-permit-application-form
#   - Documents for permit issuance (owner-builder, 30-day agent authorization) —
#     https://www.sf.gov/gather-documents-your-building-permit-issuance
#   - Planning Code §311 Neighborhood Notification —
#     https://sfplanning.org/resource/neighborhood-notification
#   - Discretionary Review —
#     https://sfplanning.org/resource/discretionary-review
#   - Planning Code §317 loss of dwelling units —
#     https://sfplanning.org/sites/default/files/documents/legis/code-summaries/080210_Loss_of_DU-PC_317.pdf
#   - Historic Preservation FAQs (Article 10 / 11, COA) —
#     https://sfplanning.org/historic-preservation-faqs
#   - Accessory Dwelling Units — State vs Local program —
#     https://sfplanning.org/accessory-dwelling-units
#   - Planning Director Bulletin No. 3 (State ADU program) —
#     https://sfplanning.org/resource/planning-director-bulletin-no-3-state-accessory-dwelling-unit-program
#   - Site permit addenda (AB-032) —
#     https://www.sf.gov/submit-construction-addenda-your-site-permit
#
# NOT applicable in San Francisco — do not "helpfully" add these back:
#   - Form 312 / 313 owner-occupancy declaration. California's AB 976 bars SF
#     from requiring owner occupancy for an ADU at all. There is no SF analogue.
#   - Replacement parking. Abolished citywide effective January 2019.
#   - Single-Family House Permit (SFHP). A San José planning instrument.
#   - Assessors Parcel Number in San José's 123-45-678 format. SF uses
#     Assessor's Block and Lot; our extractor cannot match it yet.
#
# Full research trail: docs/research/san_francisco_permits.md
"""

# An item is (id, name, aliases, required, condition, severity, description).
Item = tuple[str, str, list[str], str, str, str, str]


def item(id_, name, aliases, required, condition, severity, description) -> Item:
    return (id_, name, aliases, required, condition, severity, description)


def core() -> list[Item]:
    """
    The shared San Francisco core — twelve items on every checklist.

    Ordering matters for the report: the application and the drawings that make
    a submittal reviewable come first, then the discretionary controls that
    decide the SCHEDULE, then the California compliance documents.
    """
    return [
        item(
            "permit_application",
            "Building Permit Application (Form 3/8, or Form 1/2 for a site permit)",
            ["form 3/8", "form 3 / 8", "pink form", "form 1/2", "form 1 / 2",
             "building permit application", "application for building permit",
             "permit application"],
            "always", "", "critical",
            "The signed application. Form 3/8 covers additions, alterations and "
            "repairs to an existing building and is the form most residential "
            "work uses; Form 1/2 is the two-stage site permit. Over-the-counter "
            "submittals must be printed double-sided on legal 8.5 by 14 inch "
            "paper, two copies, and delivered in person to the Permit Center at "
            "49 South Van Ness — the OTC route stayed in-person even after DBI "
            "moved in-house plan review to 100 percent electronic review.",
        ),
        item(
            "site_plan",
            "Site plan with property lines, setbacks and existing vs. proposed footprint",
            ["site plan", "plot plan", "property line", "setback",
             "lot coverage", "site survey"],
            "always", "", "critical",
            "A dimensioned site plan showing property lines, the existing and "
            "proposed building footprints, setbacks, and rear yard. In San "
            "Francisco this drawing does double duty: it is the basis of the "
            "code review AND the document a Planning reviewer uses to decide "
            "whether the work increases exterior dimensions and therefore "
            "triggers §311 notification. An ambiguous footprint is not just a "
            "correction, it is a routing decision made against you.",
        ),
        item(
            "floor_plans",
            "Floor plans — existing and proposed",
            ["floor plan", "existing plan", "proposed plan", "demolition plan",
             "existing floor plan", "proposed floor plan"],
            "always", "", "critical",
            "Existing and proposed floor plans, clearly distinguished. Where "
            "walls are removed, show them as demolition rather than leaving the "
            "reader to infer the change by comparing sheets.",
        ),
        item(
            "elevations",
            "Elevations — existing and proposed",
            ["elevation", "exterior elevation", "front elevation",
             "rear elevation", "building elevation"],
            "always", "", "high",
            "Existing and proposed exterior elevations. Required wherever the "
            "exterior changes, and the drawing Planning relies on for both the "
            "§311 determination and, on a rated property, the historic review.",
        ),
        item(
            "section_311_notification",
            "Planning Code §311 neighbourhood notification — exposure acknowledged",
            ["section 311", "sec. 311", "neighborhood notification",
             "neighbourhood notification", "311 notification",
             "notice of addition", "discretionary review"],
            "conditional", "sf_section_311_exposure", "high",
            "Where the work increases exterior dimensions in an RH or RM "
            "district, Planning Code §311 requires neighbourhood notification "
            "and opens a 30-day public review period in which any neighbour may "
            "request Discretionary Review. State-program ADUs are exempt. This "
            "is not a drawing to produce so much as a schedule to plan: the "
            "Planning Commission may take a project that satisfies every "
            "requirement of the Code, so full compliance is not a defense and "
            "the 30 days cannot be designed away.",
        ),
        item(
            "historic_determination",
            "Historic resource determination (Certificate of Appropriateness or HRE)",
            ["certificate of appropriateness", "acoa",
             "historic resource evaluation", "historic resource review",
             "article 10", "article 11", "preservation",
             "not a historic resource"],
            "conditional", "sf_historic_resource", "high",
            "A Certificate of Appropriateness is required for exterior "
            "alterations requiring a permit on any Article 10 landmark or "
            "contributory building in an Article 10 district, reviewed against "
            "Article 10 and the Secretary of the Interior's Standards; Article "
            "11 governs downtown conservation districts under §1111.6. A "
            "Category A or B rated property changing its front facade can also "
            "trigger Historic Resource Review inside environmental review. "
            "Include the determination — or an explicit statement that the "
            "property is not a historic resource.",
        ),
        item(
            "section_317_analysis",
            "Planning Code §317 dwelling-unit loss analysis",
            ["section 317", "sec. 317", "tantamount to demolition",
             "dwelling unit removal", "unit merger",
             "conditional use authorization", "no dwelling units are removed"],
            "conditional", "sf_unit_loss_scope", "high",
            "Planning Code §317 requires Conditional Use authorization for "
            "projects removing housing by demolition, merger or conversion — "
            "and, critically, also where an alteration is considered TANTAMOUNT "
            "TO DEMOLITION, a threshold that catches extensive remodels never "
            "described as demolition. A Conditional Use hearing is a materially "
            "different approval path from a building permit. State the "
            "conclusion on the cover sheet even when it is that no units are "
            "affected.",
        ),
        item(
            "owner_agent_authorization",
            "Owner's Authorization of Agent — dated within the past 30 days",
            ["authorization of agent", "agent authorization",
             "authorized agent", "letter of authorization",
             "owner authorization"],
            "conditional", "sf_agent_filed", "high",
            "Where anyone other than the owner files, the owner must complete "
            "the Authorization of Agent section on page two of the application, "
            "and it must be DATED WITHIN THE PAST 30 DAYS at issuance. This is "
            "checked at the counter rather than at plan review, so a stale "
            "authorization turns away an otherwise complete packet before "
            "anyone opens the drawings. A tenant may not pull a permit unless "
            "acting as agent for the owner or the contractor.",
        ),
        item(
            "site_permit_addenda_schedule",
            "Approved addenda schedule (site permit path)",
            ["addenda schedule", "addendum schedule", "approved addenda",
             "site permit addenda"],
            "conditional", "sf_site_permit_path", "medium",
            "On the two-stage site permit path, DBI's review establishes only "
            "that no major factor precludes a code-complying design; detail "
            "arrives afterwards as numbered addenda. No addendum package may be "
            "submitted before the site permit issues, and a project intending "
            "multiple addenda must first have an addenda schedule approved by "
            "DBI and include it with each submission. Sequencing errors stall "
            "the job without any drawing being wrong.",
        ),
        item(
            "title24_energy_compliance",
            "Title 24 Part 6 energy compliance documentation (CF1R)",
            # NOT "title 24" or "energy compliance": those name the CODE and
             # the topic, and every California plan set cites Title 24 Part 6
             # in its governing-codes block. The registered document is the
             # CF1R, and these name it.
             ["cf1r", "cf-1r", "certificate of compliance",
              "title 24 compliance report", "title 24 report",
              "energy compliance report", "energy calculations",
              "res compliance", "hers report"],
            "always", "", "high",
            "California Energy Code compliance documentation, registered and "
            "matching the plans. San Francisco enforces Title 24 Part 6 exactly "
            "as the rest of California does, and layers its own green "
            "requirements on top. A CF1R whose assumptions contradict the "
            "drawings is a standard correction in every California "
            "jurisdiction.",
        ),
        item(
            "green_building_compliance",
            "CALGreen / San Francisco Green Building Code compliance",
            # NOT bare "calgreen" or "green building code": those are the
             # names of the CODE, cited by every compliant California set.
             ["calgreen checklist", "calgreen mandatory measures",
              "green building checklist", "green building compliance checklist",
              "residential green building checklist",
              "mandatory measures checklist"],
            "always", "", "medium",
            "The residential green building checklist. San Francisco maintains "
            "its own Green Building Code layered over CALGreen and is known to "
            "exceed the state baseline; confirm the current local requirements "
            "for the specific scope rather than submitting a bare state "
            "checklist.",
        ),
        item(
            "code_basis_2025",
            "Code basis note citing the 2025 California and San Francisco codes",
            # Edition-specific ONLY. "Applicable codes" and "code basis" are
            # SECTION HEADINGS that appear on a cover sheet whether or not the
            # edition beneath them is right, so including them made this item
            # satisfiable by a cover that says "comply with applicable codes"
            # and names no edition at all. Detect the answer, not the label.
            ["2025 california", "2025 crc", "2025 cbc", "2025 cec",
             "2025 san francisco", "2025 sf building code"],
            "always", "", "medium",
            "A cover-sheet note naming the codes the design was prepared under. "
            "The 2025 California codes and 2025 San Francisco amendments became "
            "operative January 1, 2026 and the City states there is NO GRACE "
            "PERIOD — an application filed on or after that date is reviewed "
            "against the 2025 edition regardless of when the drawings were "
            "prepared. A set still citing the 2022 codes signals a stale "
            "template and invites a full-set re-check.",
        ),
    ]


TYPES: dict[str, dict] = {
    "adu_checklist.yaml": {
        "title": "Accessory Dwelling Unit (ADU)",
        "notes": (
            "San Francisco runs TWO ADU programs and the applicant must choose. The\n"
            "# State program (Gov. Code §66323) is ministerial, 60 days, exempt from §311,\n"
            "# no Discretionary Review and no appeal. The SF Local program requires §311,\n"
            "# a Notice of Addition, and a Rent Board declaration under a Costa-Hawkins\n"
            "# regulatory agreement. Until the program is declared the required document\n"
            "# set is undetermined, which is why that item is critical.\n"
            "#\n"
            "# There is NO owner-occupancy form here. AB 976 bars San Francisco from\n"
            "# requiring owner occupancy for an ADU, so importing San José's Form 312\n"
            "# would ask for a document that does not exist."
        ),
        "extra": [
            item(
                "adu_program_declaration",
                "ADU program declaration — State (Gov. Code §66323) or SF Local (§207.1)",
                ["state adu", "local adu", "government code 66323", "66323",
                 "section 207.1", "ministerial approval", "adu program"],
                "always", "", "critical",
                "An explicit statement of which program the ADU is filed under. "
                "The two require different documents, run different clocks and "
                "carry different appeal exposure, so this is not a formality: "
                "without it, neither a reviewer nor this report can determine "
                "which requirements apply.",
            ),
            item(
                "adu_notice_of_addition",
                "Notice of Addition of ADU(s) — Local program",
                ["notice of addition", "notice of addition of adu",
                 "notification to residents"],
                "conditional", "sf_adu_local_program", "high",
                "Under the San Francisco Local ADU program the applicant must "
                "provide a Notice of Addition of ADU(s) to affected residents, "
                "alongside Planning Code §311 neighbourhood notification. The "
                "State program requires neither.",
            ),
            item(
                "adu_rent_board_declaration",
                "SF Rent Board declaration / Costa-Hawkins regulatory agreement",
                ["rent board", "costa-hawkins", "costa hawkins",
                 "regulatory agreement", "rent stabilization"],
                "conditional", "sf_adu_local_program", "high",
                "A Local program ADU is subject to San Francisco rent control "
                "through a Costa-Hawkins regulatory agreement and requires a "
                "declaration to the SF Rent Board. State law limits the City's "
                "ability to apply rent stabilization to some State-program ADUs, "
                "which is one of the substantive reasons the program choice "
                "matters rather than being paperwork preference.",
            ),
            item(
                "adu_unit_standards",
                "ADU unit standards — size, ceiling height, light, ventilation, egress",
                # NOT "adu" or "accessory dwelling unit". This is the ADU
                 # checklist — every packet graded against it says those words
                 # on every sheet, and they credited the habitability drawing
                 # on a packet that did not contain one.
                 #
                 # The SUBJECT words stay. Dropping them too was an
                 # over-correction: the sheet that satisfies this item is
                 # titled with them ("EGRESS … LIGHT AND VENTILATION"), and
                 # `sf_synth_adu_program_undeclared` — which seeds that sheet
                 # PRESENT — immediately reported it missing. The measured
                 # false positive was "accessory dwelling unit" alone.
                 ["adu unit standards", "unit standards",
                  "habitability standards", "habitable space standards",
                  "emergency escape and rescue", "net clear opening",
                  "crc r310", "light and ventilation",
                  "ceiling height", "natural light", "ventilation", "egress"],
                "always", "", "high",
                "Dimensioned demonstration that the unit meets habitability "
                "standards: floor area, ceiling height, natural light and "
                "ventilation, and emergency escape and rescue openings from any "
                "sleeping room per CRC R310.",
            ),
        ],
    },

    "jadu_checklist.yaml": {
        "title": "Junior Accessory Dwelling Unit (JADU)",
        "notes": (
            "San Francisco is the FIRST non-San-José jurisdiction where our jadu type\n"
            "# applies. Austin has no JADU because the HOME amendments abolished the\n"
            "# category; New York City's Zoning Resolution never had one. California does,\n"
            "# and San Francisco offers it — but ONLY under the State ADU program. The SF\n"
            "# Local program allows no JADUs at all, so filing one there is a program\n"
            "# selection error rather than a missing document.\n"
            "#\n"
            "# Owner occupancy is CONDITIONAL here, not flat. AB 1154 (eff. 2026-01-01)\n"
            "# amended Gov. Code §66333(b) so it applies only where the JADU shares\n"
            "# sanitation facilities with the main dwelling."
        ),
        "extra": [
            item(
                "jadu_state_program_declaration",
                "State ADU program declaration (JADUs are State-program only)",
                ["state adu", "government code 66323", "66323",
                 "ministerial approval", "junior accessory dwelling unit",
                 "junior adu", "jadu"],
                "always", "", "critical",
                "A Junior ADU is available in San Francisco only under the "
                "State ADU program; the SF Local program does not allow them. "
                "State the program explicitly. Filing a JADU as a Local-program "
                "project is a program error that adding drawings will not fix.",
            ),
            item(
                "jadu_sanitation_arrangement",
                "JADU sanitation arrangement — shared or private bathroom",
                ["shared bathroom", "private bathroom", "separate bathroom",
                 "shared sanitation", "sanitation facilities", "own bathroom"],
                "always", "", "high",
                "Show the bathroom arrangement on the floor plan and state the "
                "conclusion. This single fact decides whether an owner-occupancy "
                "requirement exists at all: AB 1154, effective January 1, 2026, "
                "requires owner occupancy for a JADU ONLY where it shares "
                "sanitation facilities with the main dwelling. A JADU with its "
                "own bathroom carries no such requirement.",
            ),
            item(
                "jadu_size_and_kitchen",
                "JADU size limit and efficiency kitchen",
                ["500 square feet", "efficiency kitchen", "junior adu",
                 "jadu", "cooking facilities", "interior entry"],
                "always", "", "high",
                "Dimensioned demonstration that the JADU is within the state "
                "size limit, is contained within the walls of the existing "
                "single-family dwelling, and includes an efficiency kitchen. "
                "Show the separate exterior entry and any interior connection.",
            ),
        ],
    },

    "addition_checklist.yaml": {
        "title": "Residential Addition",
        "notes": (
            "An addition increases exterior dimensions almost by definition, so §311\n"
            "# notification is the expected path rather than the exception — plan the\n"
            "# 30 days from the start.\n"
            "#\n"
            "# There is NO Single-Family House Permit here. SFHP is a San José planning\n"
            "# instrument with no San Francisco analogue; the SF controls are §311, "
            "Discretionary\n"
            "# Review and, on a rated property, Article 10/11."
        ),
        "extra": [
            item(
                "structural_details",
                "Structural plans, details and calculations",
                ["structural", "framing plan", "foundation plan",
                 "shear wall", "lateral", "structural calculations",
                 "engineer"],
                "conditional", "add_structural_calcs_required", "high",
                "Framing and foundation plans with member sizes and spans, plus "
                "lateral design where the addition adds mass or opens existing "
                "walls. San Francisco is in a high-seismic region and the "
                "existing structure must be shown to carry the added load.",
            ),
            item(
                "egress_and_light",
                "Egress, natural light and ventilation for new habitable rooms",
                ["egress", "emergency escape", "r310", "natural light",
                 "ventilation", "net clear"],
                "conditional", "add_new_bedroom", "high",
                "Every new sleeping room needs a CRC R310 emergency escape and "
                "rescue opening documented in a window schedule with net-clear "
                "dimensions rather than nominal sizes, plus natural light and "
                "ventilation for habitable rooms.",
            ),
        ],
    },

    "deck_checklist.yaml": {
        "title": "Deck / Roof Deck",
        # Title 24 Part 6 describes CONDITIONED SPACE, and an uncovered deck
        # has none. Inherited from the core it read "always / high", so every
        # San Francisco deck scan reported a registered CF1R missing — a
        # shipped false requirement on the best-prepared packets as much as
        # the worst.
        #
        # Conditional rather than deleted, because two deck cases really do
        # reach Part 6 and this checklist covers both: a ROOF DECK over
        # conditioned space is an envelope alteration, and permanently
        # installed outdoor lighting falls under CEC §150.0(k). The title of
        # this very checklist is "Deck / Roof Deck", so the roof case is the
        # normal one here rather than an edge.
        "core_overrides": {
            # NOT the same treatment as Title 24 below, and the difference is
            # the point. Part 6 describes conditioned space, so a CF1R for an
            # open deck describes nothing and the item becomes conditional.
            # CALGreen is not like that: its residential mandatory measures in
            # Chapter 4 are scoped to additions and alterations that increase
            # conditioned area or volume — which a deck does not — but the
            # CONSTRUCTION-side provisions attach to a deck permit regardless.
            #
            # So the requirement stays. What was wrong is what it asked FOR:
            # "the residential green building checklist", a mandatory-measures
            # package describing an envelope this project never creates, with
            # every alias checklist-shaped so a deck packet carrying the right
            # document — a waste management plan — matched none of them.
            #
            # No percentages here on purpose. The diversion rate has moved
            # between editions and this repo does not reproduce a threshold it
            # has not verified; and per the SF dossier's open question 3, the
            # local stringency over CALGreen is unquantified, so the note says
            # to confirm rather than asserting a number.
            "green_building_compliance": {
                "name": "CALGreen construction waste and site drainage compliance",
                "aliases": [
                    "construction waste management", "waste management plan",
                    "construction and demolition debris", "debris recovery",
                    "waste diversion", "c&d debris",
                    "stormwater during construction", "erosion control",
                    "green building checklist", "calgreen checklist",
                ],
                "description":
                    "CALGreen's residential mandatory measures in Chapter 4 "
                    "attach to additions and alterations that increase the "
                    "building's conditioned area or volume, which an "
                    "uncovered deck does not. What does attach to a deck "
                    "permit is the construction-side compliance: "
                    "construction waste reduction under \u00a74.408, and "
                    "stormwater drainage and retention during construction "
                    "under \u00a74.106. Submit those rather than a full "
                    "residential mandatory-measures checklist, which "
                    "describes an envelope this project does not create. San "
                    "Francisco layers its own Green Building Code over "
                    "CALGreen and the local stringency is not established "
                    "here \u2014 confirm the current requirement for this "
                    "scope with DBI before filing.",
            },
            "title24_energy_compliance": {
                "required": "conditional",
                "condition": "deck_energy_scope",
                "description":
                    "California Energy Code compliance documentation (CF1R), "
                    "required for a deck only where Title 24 Part 6 has "
                    "something to describe: a ROOF DECK over conditioned "
                    "space, which alters the building envelope, or "
                    "permanently installed outdoor lighting under CEC "
                    "\u00a7150.0(k). An uncovered deck at grade with neither "
                    "has no conditioned space, no envelope and no regulated "
                    "system, and a CF1R for it describes nothing.",
            },
        },
        "notes": (
            "A deck is where §311 catches people by surprise. It reads as a small\n"
            "# project, but a new deck increases the building's exterior dimensions, which\n"
            "# is exactly the §311 trigger in an RH or RM district. A roof deck adds\n"
            "# visibility from the street and the neighbours, which is what Discretionary\n"
            "# Review responds to.\n"
            "#\n"
            "# ZA Bulletin 4 enumerates notification exemptions and the dimensional tests\n"
            "# were NOT extracted during Phase 1 — see the dossier's open questions. Do not\n"
            "# assert an exemption this checklist has not verified."
        ),
        "extra": [
            item(
                "deck_framing_and_connection",
                "Deck framing plan and ledger / structural connection details",
                ["deck framing", "ledger", "joist", "beam", "post",
                 "connection detail", "r507"],
                "always", "", "high",
                "Framing plan with joist and beam sizes and spans, and the "
                "connection detail at the building. Ledger attachment is the "
                "single most common deck correction and the most common "
                "in-service failure.",
            ),
            item(
                "deck_footings",
                "Footing size, depth and bearing details",
                ["footing", "pier", "foundation", "bearing", "r403"],
                "always", "", "high",
                "Dimensioned footing sizes and depths with bearing capacity "
                "assumptions stated.",
            ),
            item(
                "deck_guards_and_stairs",
                "Guardrail and stair details",
                ["guardrail", "guard", "handrail", "stair", "riser", "tread",
                 "r312", "r311"],
                "conditional", "deck_elevated", "high",
                "Guardrail height and infill spacing with the load assumption "
                "stated, plus stair rise, run and handrail details where the "
                "deck is elevated or has stairs.",
            ),
        ],
    },

    "garage_conversion_checklist.yaml": {
        "title": "Garage Conversion",
        "notes": (
            "TWO San José rules are affirmatively wrong here and must not be imported.\n"
            "# There is no replacement-parking obligation — San Francisco abolished parking\n"
            "# minimums citywide effective January 2019. And there is no Form 312, because\n"
            "# AB 976 bars the City from requiring ADU owner occupancy.\n"
            "#\n"
            "# What San Francisco adds instead is §317. If the conversion removes, merges\n"
            "# or legalises a dwelling unit — including an unauthorized one — the project\n"
            "# may need Conditional Use authorization, which is a different approval path\n"
            "# from a building permit. 'No parking requirement' is not the same as 'no\n"
            "# obstacle'."
        ),
        "extra": [
            item(
                "conversion_use_statement",
                "Statement of the resulting use and dwelling-unit count",
                ["garage conversion", "conversion", "habitable space",
                 "dwelling unit", "unit count", "accessory dwelling unit"],
                "always", "", "critical",
                "State plainly what the converted space becomes and what the "
                "building's dwelling-unit count is before and after. This drives "
                "everything downstream: whether the project is an ADU, whether "
                "§317 applies, and whether a change of occupancy is involved.",
            ),
            item(
                "fire_separation",
                "Fire separation where a portion of the garage remains",
                ["fire separation", "fire-rated", "one-hour", "type x",
                 "self-closing", "r302.6", "dwelling unit separation"],
                "conditional", "gc_partial_garage_remains", "high",
                "Where part of the garage remains a garage, show the required "
                "separation assembly between it and the converted habitable "
                "space, including the door and any penetrations.",
            ),
            item(
                "conversion_egress",
                "Egress and light for the converted space",
                ["egress", "emergency escape", "r310", "natural light",
                 "ventilation", "net clear", "ceiling height"],
                "conditional", "gc_has_bedroom", "high",
                "A converted space used for sleeping needs a CRC R310 emergency "
                "escape and rescue opening with net-clear dimensions, plus "
                "ceiling height, natural light and ventilation for habitable "
                "rooms.",
            ),
            item(
                "conversion_floor_and_moisture",
                "Floor construction, moisture protection and slab work",
                ["raised floor", "sleeper", "pressure-treated", "r317",
                 "vapor barrier", "moisture", "slab"],
                "conditional", "gc_structural_modifications", "medium",
                "Where the floor is raised or the slab is cut, show the "
                "assembly: sleepers and sill plates on concrete must be "
                "preservative-treated or naturally durable per CRC R317, and "
                "moisture protection detailed.",
            ),
        ],
    },
}


def apply_core_overrides(core_items: list[Item], spec: dict) -> list[Item]:
    """
    Let one permit type adjust a shared-core item instead of inheriting it.

    The core exists because San Francisco's rejection surface is a
    discretionary clock, and a clock does not care what you are building. Some
    of the twelve are not clocks, though, and applying those to every type
    made a claim the city does not make: the deck checklist required a
    registered Title 24 CF1R, always, at high severity, for an open deck that
    has no conditioned space for a CF1R to describe.

    There was no mechanism to say "not this one here", so the wrong
    requirement was the path of least resistance. This is that mechanism, and
    it deliberately OVERRIDES rather than omits — a type that needs to change
    a core item usually needs to keep it under a condition, not delete it.
    """
    overrides = spec.get("core_overrides") or {}
    if not overrides:
        return core_items
    unknown = set(overrides) - {it[0] for it in core_items}
    if unknown:
        raise SystemExit(f"core_overrides names non-core items: {sorted(unknown)}")

    out: list[Item] = []
    for it in core_items:
        patch = overrides.get(it[0])
        if not patch:
            out.append(it)
            continue
        id_, name, aliases, required, condition, severity, description = it
        out.append(item(
            id_,
            patch.get("name", name),
            patch.get("aliases", aliases),
            patch.get("required", required),
            patch.get("condition", condition),
            patch.get("severity", severity),
            patch.get("description", description),
        ))
    return out


def render(filename: str, spec: dict) -> str:
    core_items = apply_core_overrides(core(), spec)
    # The application and the two drawings that make a submittal reviewable stay
    # at the top of every report; type-specific items follow; then the rest of
    # the shared core.
    head = core_items[:3]
    rest = core_items[3:]
    items = head + list(spec["extra"]) + rest

    seen: set[str] = set()
    for it in items:
        if it[0] in seen:
            raise SystemExit(f"{filename}: duplicate item id {it[0]!r}")
        seen.add(it[0])

    lines = [
        f"# San Francisco, CA — {spec['title']} submittal checklist",
        "#",
        "# GENERATED by scripts/build_sf_checklists.py — edit that file, not this one.",
        "#",
        "# Twelve of these items are the shared San Francisco core, defined once in",
        "# the generator. SF's rejection surface is a discretionary clock rather than",
        "# a per-type document list, and a clock does not care what you are building,",
        "# so the overlap between types is large. See the generator's docstring.",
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
            # Always quote — an alias like `220.83` parses as a YAML float
            # unquoted and the tier-3 alias scan raises TypeError when the
            # fields are joined. Learned on the NYC generator.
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
