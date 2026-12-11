"""
San Francisco, CA — the reviews this city runs, and the envelope it does not have.

Austin's residential packet fans out to eleven *utility and hazard* reviews:
Austin Energy, Austin Water, floodplain, creek erosion, WUI fire, tree, grading.
San Francisco's fans out to eleven reviews too, and almost none of them are the
same kind of thing. SF's rejection surface is the **Planning Department** and a
**discretionary clock**. The single most expensive thing that can happen to a
San Francisco residential permit is not a correction — it is a neighbour filing
Discretionary Review on day 29 of a §311 notification, which costs months and
cannot be designed away by being right about the Code.

So the shape of the answer is deliberately different. Where Austin asks "is
there a creek", San Francisco asks "does this increase exterior dimensions",
"is the building 50 or more years old", and "does the unit count change".

Three things this module refuses to do
--------------------------------------
1. **It does not import Austin's disciplines.** Austin Energy and Austin Water
   are city departments of Austin. San Francisco's electricity is PG&E (a
   private utility, outside the permit path) and its water and sewer are SFPUC.
   Nothing here should ever mention Austin, and `test`/harness assert it.

2. **It does not turn an unknown into a NO.** Same rule as `triggers.py`: a
   fact that is `None` produces UNKNOWN. There is one San Francisco-specific
   trap in this, big enough to have its own helper — see `_stated()` below.

3. **It does not invent section numbers.** Where a citation could not be
   verified against the current Code text, the comment says so in place of a
   number. A confidently wrong §-cite is worse than no cite, because the
   applicant will put it on the cover sheet.

Sources reused from the earlier SF jurisdiction pass rather than re-derived —
`docs/research/san_francisco_permits.md`, and the checklist headers in
`backend/data/checklists/san_francisco/*.yaml`, which carry the verified URLs
for §311, §317, Article 10/11, the 2025 code adoption, and the two San José
rules that are affirmatively wrong here (replacement parking, Form 312).
"""

from __future__ import annotations

from datetime import date
from typing import Optional

from ..facts import FactSheet
from ..jurisdictions import (
    EnvelopeRules,
    register_envelope,
    register_permit_types,
    register_triggers,
)
from ..triggers import NO, UNKNOWN, YES, ReviewTrigger, structure_age_years

# ── Thresholds ───────────────────────────────────────────────────────────────

#: San Francisco Planning screens a building as a POTENTIAL historic resource
#: at 50 years, not 45.
#:
#: Austin's number is 45 (`rules.austin.HISTORIC_REVIEW_AGE_YEARS`). The two are
#: NOT interchangeable and the gap is a live four-year band: a 1979 Diamond
#: Heights townhouse is 47 years old in 2026 — a Historic Preservation trigger
#: in Austin, and not a historic-resource screen in San Francisco. Importing
#: the constant instead of restating it here would have made that band silently
#: wrong in whichever city was not being looked at.
#:
#: Citation note: 50 years is CEQA's conventional screening age for a
#: "historical resource" (CEQA Guidelines §15064.5 defines the category; it
#: does not itself state 50). SF Planning applies the screen administratively
#: through its Preservation team and Historic Resource Evaluation process. It
#: is an administrative screening age, NOT a numbered Planning Code section,
#: and it must not be cited as one.
HISTORIC_RESOURCE_AGE_YEARS = 50

#: Planning Code §311 opens a 30-day neighbourhood notification period during
#: which any neighbour may request Discretionary Review. Verified via
#: sfplanning.org/resource/neighborhood-notification (see checklist header).
SECTION_311_NOTICE_DAYS = 30

#: SFPUC's Stormwater Management Requirements attach at this much disturbed
#: ground surface. Stated with a hedge: the 5,000 sq ft figure is the number I
#: have, and it has NOT been re-verified against the current SFPUC order.
#:
#: It is here mainly to be dismissed. A standard San Francisco lot is 25 x 100
#: — about 2,500 sq ft, TOTAL — so a single-lot residential project physically
#: cannot reach this threshold. That is why there is no Austin-style grading
#: and drainage review below: the mechanism Austin uses it for does not exist
#: here, because San Francisco is on a single combined sewer with no separate
#: storm system for a residential lot to discharge into.
STORMWATER_ORDINANCE_DISTURBED_SQFT = 5_000.0


def _tri(value: Optional[bool]) -> str:
    """None -> UNKNOWN. Deliberately restated rather than imported private."""
    if value is None:
        return UNKNOWN
    return YES if value else NO


def _stated(facts: FactSheet, key: str) -> bool:
    """
    Did a HUMAN give us this, or did the builder make it up?

    This exists for exactly one fact and it is the sharpest tri-state trap in
    the package. `PermitProject.create()` writes:

        facts.set("unit_count", 1, Provenance.ASSUMED)

    so `facts.get("unit_count")` is **never None**. Every `is None` test against
    it answers False, forever, on a number nobody ever said. In Austin that is
    survivable — unit count only picks a FAR row. In San Francisco it decides
    §317 (does the dwelling-unit count change?) and SFFD routing (is a dwelling
    unit being created?), and answering those from an assumption is the precise
    failure this whole tri-state model exists to prevent.

    So the unit-count reviews below ask `_stated()`, not `is not None`.

    KNOWN GAP, and it is not this module's to fix: `PermitProject.next_questions`
    filters on `facts.known(key)`, not on trust. Because `unit_count` is
    "known" the instant the project is created, the builder will never ASK for
    it — so a review that resolves only with a stated unit count stays UNKNOWN
    through an entire cooperative conversation unless the user volunteers it.
    The scenario matrix pins that behaviour so it cannot quietly change.
    """
    fact = facts.fact(key)
    return fact is not None and fact.is_trusted


#: Permit types that put a structure on the ground without adding floor area.
#:
#: Named after the QUESTION — does this project occupy yard? — rather than
#: after the type, because the next member of this set is a shed, a pergola or
#: a carport, and a predicate called `is_decks` would be re-read as "is this
#: the decks checklist" and answered wrongly for all three.
#:
#: The distinction exists because `added_gfa_sqft == 0` was being read as "the
#: footprint did not move". For a remodel or a garage conversion that is true.
#: For a deck it is false in the one direction that matters: the deck is in
#: the rear yard, which is the control that actually limits how big a San
#: Francisco house can be.
_YARD_OCCUPYING_TYPES = frozenset({"decks"})


def _occupies_the_yard_without_floor_area(permit_type: Optional[str]) -> bool:
    return permit_type in _YARD_OCCUPYING_TYPES


def evaluate_san_francisco_triggers(
    facts: FactSheet,
    *,
    today: Optional[date] = None,
    permit_type: Optional[str] = None,
) -> tuple[ReviewTrigger, ...]:
    """
    The eleven San Francisco reviews, evaluated against what is currently known.

    The count matching Austin's eleven is a coincidence and a slightly unlucky
    one — it invites the reading that this is Austin's list relabelled. It is
    not. Six of these (Planning conformity, §311, RDG, historic resource, §317,
    rear yard) sit inside one department that has no Austin equivalent, and
    three of Austin's biggest (Austin Energy, Austin Water, Erosion Hazard
    Zone) have no San Francisco equivalent at all.
    """
    g = facts.get

    triggers: list[ReviewTrigger] = []

    # ── 1. Planning Department — Planning Code conformity ────────────────────
    #
    # Always. DBI does not approve a residential building permit without
    # Planning sign-off, and Planning checks use, density, rear yard, exposure,
    # setbacks and the Height and Bulk District before it looks at design.
    #
    # Height: Planning Code §260 (height limits) and §261 (how they are
    # measured), with the numeric limit set by the Height and Bulk District on
    # the zoning map — 40-X across most RH-1/RH-2 blocks. The builder cannot
    # state the applicable limit because no fact key carries the zoning
    # district; see the EnvelopeRules comment at the bottom of this file.
    triggers.append(
        ReviewTrigger(
            key="planning_review",
            name="Planning Department review (SF Planning Code)",
            status=YES,
            reason=(
                "Every residential building permit is routed to Planning for "
                "Code conformity before DBI can approve it — use, density, "
                "rear yard, dwelling-unit exposure, and the Height and Bulk "
                "District limit under Planning Code §§260-261. Planning, not "
                "DBI, is where a San Francisco residential permit usually "
                "stalls."
            ),
            requires_documents=("permit_application", "site_plan", "elevations"),
        )
    )

    # ── 2. DBI — technical building code ─────────────────────────────────────
    #
    # Always. The 2025 California codes and the 2025 San Francisco amendments
    # became operative 2026-01-01 and the City states there is NO GRACE PERIOD:
    # an application filed on or after that date is reviewed against the 2025
    # edition no matter when the drawings were drawn. Verified — see the
    # checklist header URL for sf.gov's current-codes page.
    triggers.append(
        ReviewTrigger(
            key="dbi_building_code",
            name="DBI plan review (2025 SF Building & Residential Code)",
            status=YES,
            reason=(
                "Structural, egress, energy and green compliance under the 2025 "
                "California codes as amended by San Francisco, operative "
                "2026-01-01 with no grace period — a set still citing the 2022 "
                "codes invites a full re-check. San Francisco is a high-seismic "
                "region, so the existing structure must be shown to carry any "
                "added load."
            ),
            # A forced document OVERRIDES the checklist condition — see
            # `PermitProject.refresh`, which marks anything in here REQUIRED
            # "regardless of what the checklist condition says". So listing a
            # document here is not a hint; it makes that item's condition
            # dead code.
            #
            # `title24_energy_compliance` was listed unconditionally, which is
            # how San Francisco's deck checklist ended up demanding a
            # registered CF1R for an open deck even after the checklist was
            # corrected to ask for one only where Part 6 has something to
            # describe. Title 24 describes conditioned space; an uncovered
            # deck has none.
            #
            # For a deck the condition decides, and it can still say yes: a
            # roof deck over conditioned space alters the envelope, and
            # permanently installed outdoor lighting falls under CEC
            # §150.0(k). What it can no longer do is say yes by default.
            requires_documents=tuple(
                doc
                for doc in (
                    "floor_plans",
                    "title24_energy_compliance",
                    "green_building_compliance",
                    "code_basis_2025",
                )
                if not (
                    doc == "title24_energy_compliance"
                    and _occupies_the_yard_without_floor_area(permit_type)
                )
            ),
        )
    )

    # ── 3. Section 311 neighbourhood notification ────────────────────────────
    #
    # The clock. Planning Code §311 requires neighbourhood notification where
    # work increases the exterior dimensions of a building in an RH or RM
    # district, and opens a 30-day window in which ANY neighbour may request
    # Discretionary Review. Full Code compliance is not a defense — the
    # Planning Commission may take a project that satisfies every requirement.
    #
    # Two things the fact vocabulary cannot see, both stated in the reason
    # rather than guessed at:
    #
    #   * The zoning district. There is no `zoning_district` fact key, so this
    #     assumes an RH/RM district. That covers the overwhelming majority of
    #     San Francisco residential lots but it IS an assumption and the user
    #     is told so.
    #   * Whether a State-program ADU exemption applies. State-program ADUs are
    #     exempt from §311; Local-program ADUs are not. Nothing here can tell
    #     the two apart, so the trigger never claims the exemption for you.
    #
    # `added_gfa_sqft == 0` is treated as NO, not as "no exterior change" —
    # a front-facade alteration that adds no floor area (replacing a garage
    # door with a window, say) can still put the notification question live.
    # The reason says so, because a NO the applicant over-reads is how a
    # 30-day clock gets discovered late.
    added = g("added_gfa_sqft")
    second_story = g("adds_second_story")
    #
    # THE STATE-PROGRAM EXEMPTION, READ FIRST.
    #
    # This branch used to end "nothing here can tell them apart, so the
    # exemption is never assumed for you" — true when it was written and false
    # the moment `sf_adu_program_is_local` existed to carry the answer. The
    # checklist condition was wired to that fact and this review was not, so
    # the two halves of the same product disagreed: the packet correctly
    # dropped §311 notification for a State-program ADU while the review panel
    # beside it said §311 "now applies".
    #
    # A JADU needs no fact at all. San Francisco allows Junior ADUs only under
    # the State program, so the exemption is unconditional for that type.
    local_program = g("sf_adu_program_is_local")
    if permit_type == "jadu" or (
        permit_type == "adu" and local_program is False
    ):
        s311_status = NO
        s311_reason = (
            "State-program ADUs are exempt from §311 neighbourhood "
            "notification, and that exemption does not depend on how much "
            "area you add"
            + (
                " — a Junior ADU is State-program only in San Francisco, so "
                "there is no Local-program variant to check."
                if permit_type == "jadu"
                else ", so the 30-day Discretionary Review window is not in "
                "your path. It is one of the concrete reasons the program "
                "choice is worth making deliberately rather than inheriting "
                "from whoever drew the plans."
            )
        )
    elif (added is not None and float(added) > 0) or second_story is True:
        s311_status = YES
        s311_reason = (
            (
                f"The project adds {float(added):,.0f} sq ft"
                if added is not None and float(added) > 0
                else "The project adds a storey"
            )
            + ", which increases the building's exterior dimensions. In an RH "
            f"or RM district that requires §311 neighbourhood notification and "
            f"a {SECTION_311_NOTICE_DAYS}-day window in which any neighbour may "
            "request Discretionary Review. Plan the calendar from the start — "
            "satisfying every requirement of the Code is not a defense at a DR "
            "hearing."
            # Triggered-until-exempted is the safe default for a SCHEDULE
            # risk: a wrong NO here silently removes a 30-day clock from
            # somebody's calendar. But leaving it there without mentioning the
            # exemption hides a lever the applicant actually holds, so an ADU
            # whose program nobody has stated gets told the exemption exists.
            + (
                " One thing you can still change: a State-program ADU is "
                "exempt from §311 outright, and nobody has said which program "
                "this is filed under. If it is State-program, this review "
                "drops out entirely."
                if permit_type == "adu" and local_program is None
                else ""
            )
        )
    elif added is not None and float(added) == 0 and second_story is False:
        s311_status = NO
        s311_reason = (
            "No added floor area and no added storey, so the exterior "
            "dimensions do not increase. Read that narrowly: Planning makes "
            "the §311 determination off the site plan and elevations, and a "
            "front-facade alteration that adds no area can still be noticed. "
            "State the conclusion on the drawings rather than leaving it to be "
            "inferred."
        )
    else:
        s311_status = UNKNOWN
        s311_reason = (
            "Turns on whether the work increases the building's exterior "
            "dimensions, which is not yet known. Assumes an RH or RM district "
            "— no fact here carries the zoning district. A State-program ADU "
            "is exempt outright; say which program you are filing under and "
            "this resolves without the dimensions."
        )
    triggers.append(
        ReviewTrigger(
            key="section_311",
            name="Section 311 neighbourhood notification",
            status=s311_status,
            reason=s311_reason,
            resolves_with=tuple(
                k
                for k, v in (
                    ("added_gfa_sqft", added),
                    ("adds_second_story", second_story),
                )
                if v is None
            ),
            requires_documents=("section_311_notification", "elevations"),
        )
    )

    # ── 4. Residential Design Team / Residential Design Guidelines ───────────
    #
    # Separate from §311 on purpose, because the two do not have the same
    # scope. §311 is a NOTIFICATION obligation keyed to exterior dimensions.
    # The RDG are a discretionary DESIGN standard Planning's Residential Design
    # Team applies to residential exterior work — including work that adds no
    # floor area, and therefore including projects §311 never notices.
    #
    # Citation honesty: the Residential Design Guidelines are a document
    # adopted by the Planning Commission, NOT a numbered Planning Code section.
    # I could not verify which subsection of §311 (if any) confers the design-
    # review authority, so no section number is given. Cite it by name.
    if (added is not None and float(added) > 0) or second_story is True:
        rdg_status = YES
        rdg_reason = (
            "The building's massing changes, so Planning's Residential Design "
            "Team reviews it against the Residential Design Guidelines — "
            "scale relative to the neighbouring pattern, rear-facade depth "
            "against the mid-block open space, and the treatment of the "
            "street-facing facade. This is a discretionary judgement, not a "
            "dimension you can pass by arithmetic."
        )
    elif added is not None and float(added) == 0 and second_story is False:
        rdg_status = NO
        rdg_reason = (
            "No change to the massing. Note the RDG still reach a facade "
            "alteration that adds no floor area, and nothing in this fact set "
            "describes the facade — so this NO is about massing only."
        )
    else:
        rdg_status = UNKNOWN
        rdg_reason = (
            "Turns on whether the massing changes. The Residential Design "
            "Guidelines are applied by Planning's Residential Design Team as a "
            "discretionary standard, so a project can clear every numeric "
            "control and still be redesigned here."
        )
    triggers.append(
        ReviewTrigger(
            key="residential_design",
            name="Residential Design Team (Residential Design Guidelines)",
            status=rdg_status,
            reason=rdg_reason,
            resolves_with=tuple(
                k
                for k, v in (
                    ("added_gfa_sqft", added),
                    ("adds_second_story", second_story),
                )
                if v is None
            ),
            requires_documents=("elevations", "site_plan"),
        )
    )

    # ── 5. Historic resource review — CEQA, Article 10, Article 11 ───────────
    #
    # Three distinct instruments, deliberately reported as one review because
    # the applicant's first question is "does preservation touch this project",
    # and the answer routes to different desks:
    #
    #   Article 10 — landmarks and historic districts. Exterior alterations
    #     requiring a permit on a landmark, or on a contributory building in an
    #     Article 10 district, need a Certificate of Appropriateness reviewed
    #     against Article 10 and the Secretary of the Interior's Standards.
    #   Article 11 — the downtown C-3 conservation districts, §1111.6.
    #     Effectively never a single-family residential path, but it is the
    #     other half of the "historic district" answer and omitting it is how
    #     someone concludes Article 10 is the whole universe.
    #   CEQA — a building 50+ years old is screened as a POTENTIAL historical
    #     resource; a Category A or B rated property altering its front facade
    #     can pull Historic Resource Review into environmental review.
    #
    # The trap worth naming in the reason: "historic district" is ambiguous in
    # San Francisco and owners routinely answer it about the wrong one. A
    # National Register district is not an Article 10 district. Being in the
    # first changes the CEQA analysis; only the second requires a COA. An owner
    # who says "we're in a historic district" has usually read a plaque.
    #
    # And the fact that carries the most weight here is `year_built`, because
    # San Francisco's residential stock is overwhelmingly pre-1950 — the
    # post-1906 rebuild, the 1910s-20s Richmond, the 1930s-40s Sunset. On a
    # random SF residential parcel this review is closer to the default than
    # the exception, which is the opposite of how owners expect it to go.
    year_built = g("year_built")
    in_hist_district = g("in_historic_district")
    age = structure_age_years(year_built, today=today)
    hist_status = UNKNOWN
    hist_reason = (
        f"San Francisco screens a building as a potential historical resource "
        f"at {HISTORIC_RESOURCE_AGE_YEARS}+ years, or where it is a landmark or "
        "sits in an Article 10 historic district."
    )
    if in_hist_district:
        hist_status = YES
        hist_reason = (
            "The property is reported to be in a historic district. Pin down "
            "WHICH one before drawing: an Article 10 district means a "
            "Certificate of Appropriateness for exterior alterations; a "
            "National Register district does not, though it does change the "
            "CEQA analysis. Owners answer this about the wrong one constantly."
        )
    elif age is not None:
        if age >= HISTORIC_RESOURCE_AGE_YEARS:
            hist_status = YES
            hist_reason = (
                f"Built {year_built} — {age} years old, at or past San "
                f"Francisco's {HISTORIC_RESOURCE_AGE_YEARS}-year screening age, "
                "so the property is a potential historical resource until an "
                "evaluation says otherwise. That is a screen, not a finding: "
                "age alone does not make a building a landmark, and it does not "
                "by itself require a Certificate of Appropriateness. What it "
                "requires is a determination in the packet — include it, or "
                "include an explicit statement that the property is not a "
                "historic resource."
            )
        elif in_hist_district is False:
            hist_status = NO
            hist_reason = (
                f"Built {year_built} — {age} years old, under San Francisco's "
                f"{HISTORIC_RESOURCE_AGE_YEARS}-year screening age, and not in "
                "a historic district. Note this is FOUR YEARS more generous "
                "than Austin's 45-year threshold; a building in the 45-49 band "
                "clears here and does not clear there."
            )
        else:
            hist_reason = (
                f"Built {year_built} — {age} years old, under the "
                f"{HISTORIC_RESOURCE_AGE_YEARS}-year screening age, but "
                "historic-district status has not been confirmed. Article 10 "
                "district membership does not depend on the building's own age."
            )
    triggers.append(
        ReviewTrigger(
            key="historic_resource",
            name="Historic resource review (CEQA / Article 10 / Article 11)",
            status=hist_status,
            reason=hist_reason,
            resolves_with=tuple(
                k
                for k, v in (
                    ("year_built", year_built),
                    ("in_historic_district", in_hist_district),
                )
                if v is None
            ),
            requires_documents=("historic_determination",),
        )
    )

    # ── 6. Section 317 — dwelling-unit loss and "tantamount to demolition" ───
    #
    # Planning Code §317 (Residential Demolition, Merger, and Conversion)
    # requires Conditional Use authorization for projects that remove housing —
    # and, critically, also where an alteration is considered TANTAMOUNT TO
    # DEMOLITION. That threshold catches extensive remodels nobody involved
    # ever described as a demolition. A CU hearing is a different approval path
    # from a building permit, with its own calendar and its own way to fail.
    #
    # CITATION LIMIT, stated plainly: §317(b) defines the tantamount-to-
    # demolition test quantitatively, as percentages of the existing vertical
    # and horizontal envelope elements removed. I could not verify those
    # percentages against the current Planning Code text and they are therefore
    # NOT reproduced here. The builder's job is to say the calc must be run and
    # shown; running it from a half-remembered number would be worse than
    # silence, because it would be believed.
    #
    # Signals, and why each one:
    #   removes_load_bearing_wall — the only structural-removal signal in the
    #     vocabulary. It is a weak proxy for the §317(b) calc, and is treated
    #     as "this must be computed", never as "this is a demolition".
    #   unit_count, but only if STATED — see `_stated()`. The assumed 1 must
    #     not settle this.
    #   adds_kitchen — kitchens are how dwelling units get created, merged and
    #     eliminated on paper, and it is the first thing Planning looks for
    #     when deciding whether a "remodel" is really a merger.
    removes_wall = g("removes_load_bearing_wall")
    adds_kitchen = g("adds_kitchen")
    unit_count_stated = _stated(facts, "unit_count")
    unit_count = g("unit_count")

    s317_reasons: list[str] = []
    s317_status = NO

    # A STATED merger settles this outright, ahead of every proxy below.
    #
    # `sf_removes_or_merges_unit` was added for the checklist condition and
    # this review was never wired to it — the same one-sided wiring that left
    # §311 firing for a State-program ADU. So an applicant who wrote "we're
    # merging the two units into one" got the checklist item correctly marked
    # required, and a review panel beside it reading "the extent of structural
    # removal and any kitchen work are still open". Those proxies exist to
    # GUESS at a merger; they have no business running once somebody has said
    # there is one.
    merges_units = g("sf_removes_or_merges_unit")
    if merges_units is True:
        s317_status = YES
        s317_reasons.append(
            "you have stated that an existing dwelling unit is removed, "
            "merged or converted, which is §317 on its face rather than by "
            "inference — Conditional Use authorization is a hearing, and a "
            "different approval path from a building permit rather than a "
            "longer one"
        )
    elif removes_wall is True:
        s317_status = YES
        s317_reasons.append(
            "structure is being removed, so the §317(b) tantamount-to-"
            "demolition calculation has to be run and shown"
        )
    if adds_kitchen is True:
        s317_status = YES
        s317_reasons.append(
            "kitchen work is in scope, which is where Planning looks first to "
            "decide whether a project creates, merges or eliminates a unit"
        )
    if unit_count_stated and int(unit_count or 1) != 1:
        s317_status = YES
        s317_reasons.append(
            f"the finished lot has {int(unit_count)} dwelling units, so the "
            "before-and-after count has to be stated"
        )
    # A deck cannot reach §317, and asking about it is noise.
    #
    # §317 is about REMOVING housing — by demolition, merger, conversion, or
    # an alteration extensive enough to be tantamount to demolition. Building
    # a deck removes nothing, so the open questions this branch would raise
    # ("the extent of structural removal and any kitchen work are still open")
    # are questions a deck project has no answer to and no reason to consider.
    # Left as a plain NO with the reasons already accumulated above.
    if s317_status == NO and _occupies_the_yard_without_floor_area(permit_type):
        pass
    elif s317_status == NO and (
        removes_wall is None or adds_kitchen is None or not unit_count_stated
    ):
        s317_status = UNKNOWN
        if not unit_count_stated:
            s317_reasons.append(
                "the dwelling-unit count is an ASSUMPTION the builder made, not "
                "something you told us — §317 turns on the count changing, and "
                "an assumed count cannot settle it"
            )
        if removes_wall is None or adds_kitchen is None:
            s317_reasons.append(
                "the extent of structural removal and any kitchen work are "
                "still open"
            )
    triggers.append(
        ReviewTrigger(
            key="section_317",
            name="Section 317 dwelling-unit loss / tantamount to demolition",
            status=s317_status,
            reason=(
                "Planning Code §317 requires Conditional Use authorization to "
                "remove housing by demolition, merger or conversion, and also "
                "reaches alterations tantamount to demolition. Here: "
                + ("; ".join(s317_reasons) if s317_reasons else "nothing in scope removes, merges or converts a dwelling unit")
                + ". State the conclusion on the cover sheet even when it is "
                "that no units are affected — a §317 answer nobody wrote down "
                "is a §317 question the reviewer asks."
            ),
            resolves_with=tuple(
                k
                for k, ok in (
                    ("unit_count", unit_count_stated),
                    ("removes_load_bearing_wall", removes_wall is not None),
                    ("adds_kitchen", adds_kitchen is not None),
                )
                if not ok
            ),
            requires_documents=("section_317_analysis",),
        )
    )

    # ── 7. Rear yard — Planning Code §134 ────────────────────────────────────
    #
    # This is San Francisco's real bulk control, and it is why there is no FAR
    # in the envelope below. In the RH districts what limits how big a house
    # can get is not a floor-area ratio — it is the depth of the rear yard you
    # are not allowed to build in, plus the height limit overhead.
    #
    # Citation, with its limits stated: §134 sets the required rear yard in R
    # districts. The general RH rule is the greater of 45% of total lot depth
    # or 15 feet, but §134's own per-district provisions vary it, §134(c)-(e)
    # carry averaging and adjacent-building exceptions, and §136 lists what may
    # obstruct a required yard. I have NOT re-verified the per-district table
    # against the current Code, so the 45%/15 ft figure is given as the general
    # RH rule and this module does NOT compute compliance from it.
    #
    # THE GAP WORTH ESCALATING: the single most important number in the San
    # Francisco envelope is LOT DEPTH, and there is no fact key for it.
    # `FACT_PROMPTS` has `lot_area_sqft` but not lot depth or width, so a
    # 2,500 sq ft lot could be 25 x 100 (the standard) or 50 x 50 (a corner),
    # and those have different required rear yards. Until a depth key exists,
    # this review can say that Planning will check it and cannot say whether it
    # passes. That is the honest answer, and it is also a product gap.
    #
    # Second SF-specific point in the reason: a great many San Francisco
    # buildings already extend into what is now the required rear yard as legal
    # nonconforming structures. Converting that existing space to habitable use
    # adds no floor area and still draws Planning's attention, because it
    # intensifies an encroachment.
    footprint = g("building_footprint_sqft")
    lot_area = g("lot_area_sqft")
    if added is not None and float(added) > 0:
        ry_status = YES
        ry_reason = (
            f"The project adds {float(added):,.0f} sq ft, and on a San "
            "Francisco lot added area goes toward the rear more often than not. "
            "Planning Code §134 requires a rear yard in the RH districts — "
            "generally the greater of 45% of lot depth or 15 ft, subject to the "
            "per-district provisions and the §134(c)-(e) averaging exceptions, "
            "with §136 governing what may obstruct it. This builder CANNOT tell "
            "you whether you clear it: the fact set has lot AREA but not lot "
            "DEPTH, and the rear yard is measured in feet of depth. Get the "
            "depth off the survey before drawing the rear wall."
        )
    elif _occupies_the_yard_without_floor_area(permit_type):
        # Zero floor area does NOT mean nothing was built in the rear yard.
        #
        # This branch used to say "No added floor area, so nothing new is
        # built into the rear yard" for anything with `added_gfa_sqft == 0`,
        # and a deck is the counter-example the sentence was written without:
        # it adds no gross floor area and lands squarely in the required rear
        # yard. §134 sets the yard and §136 governs what may OBSTRUCT it —
        # this same function already cites §136 two branches up — so the
        # controlling question for a deck is not area at all.
        ry_status = UNKNOWN
        ry_reason = (
            "A deck adds no floor area and still occupies the rear yard, so "
            "the floor-area reasoning that settles this for a remodel does "
            "not apply. Planning Code §134 sets the required yard and §136 "
            "governs what may obstruct it, and for a deck the deciding "
            "variable is HEIGHT ABOVE GRADE rather than area — a deck close "
            "to grade and one raised to the level of the main floor are "
            "treated differently in the required yard. Two numbers settle it "
            "and this builder holds neither: the lot DEPTH, which the fact "
            "set does not carry at all, and the deck's finished height above "
            "existing grade at the rear. Get both off the survey before the "
            "deck is drawn."
        )
    elif added is not None and float(added) == 0:
        ry_status = NO
        ry_reason = (
            "No added floor area, so nothing new is built into the rear yard. "
            "One caveat that catches San Francisco projects specifically: if "
            "the building already extends into the required rear yard as a "
            "legal nonconforming structure, converting that space to habitable "
            "use intensifies the encroachment and Planning will look at it even "
            "though the footprint never moves."
        )
    else:
        ry_status = UNKNOWN
        ry_reason = (
            "Turns on whether anything is built toward the rear. Planning Code "
            "§134 is the control that actually limits how big a San Francisco "
            "house can be — more than any floor-area ratio, which the RH "
            "districts do not have. Note the builder can never fully settle "
            "this: the required yard is a percentage of LOT DEPTH and no fact "
            "key carries lot depth."
        )
    triggers.append(
        ReviewTrigger(
            key="rear_yard",
            name="Rear yard (Planning Code §134)",
            status=ry_status,
            reason=ry_reason,
            resolves_with=tuple(
                k
                for k, v in (
                    ("added_gfa_sqft", added),
                    ("building_footprint_sqft", footprint),
                    ("lot_area_sqft", lot_area),
                )
                if v is None
            ),
            requires_documents=("site_plan",),
        )
    )

    # ── 8. SFPUC — water and side sewer ──────────────────────────────────────
    #
    # The San Francisco Public Utilities Commission owns the water and the
    # sewer. This is the closest thing SF has to Austin Water, and it is not
    # very close: SFPUC does not stamp the plot plan on every residential
    # addition the way Austin Water does. It attaches when fixtures or a unit
    # are added.
    #
    # AGENCY SPLIT, unverified and flagged as such: the side-sewer connection
    # permit is issued by Public Works (Bureau of Street-Use and Mapping) even
    # though SFPUC owns the collection system. I have not re-verified which
    # counter issues it today. Treat the agency as the part to confirm, not the
    # requirement.
    #
    # `on_septic_system` is a FACT_PROMPTS key and this module deliberately
    # NEVER asks it. San Francisco is served end to end by a combined sewer;
    # there is no meaningful residential septic. Asking a San Francisco
    # homeowner whether they are on a septic tank is how a product tells its
    # user it does not actually know what city they are in.
    adds_plumbing = g("adds_plumbing")
    adds_bathroom = g("adds_bathroom")
    if adds_plumbing is True or adds_bathroom is True or adds_kitchen is True:
        puc_status = YES
        puc_reason = (
            "New plumbing fixtures are in scope. SFPUC water and wastewater "
            "capacity apply, and a new dwelling unit or an added fixture count "
            "can require a side-sewer connection permit and a water service "
            "review. San Francisco runs a COMBINED sewer — storm and sanitary "
            "in one pipe — which is also why there is no impervious-cover cap "
            "in the envelope below."
        )
    elif adds_plumbing is False and adds_bathroom is False and adds_kitchen is False:
        puc_status = NO
        puc_reason = (
            "No new plumbing, bathroom or kitchen in scope, so there is no "
            "fixture-count or side-sewer change for SFPUC to review."
        )
    else:
        puc_status = UNKNOWN
        puc_reason = (
            "Turns on whether plumbing fixtures are added. Separately, SFPUC's "
            "Stormwater Management Requirements attach at roughly "
            f"{STORMWATER_ORDINANCE_DISTURBED_SQFT:,.0f} sq ft of disturbed "
            "ground surface (figure not re-verified) — a standard 25 x 100 San "
            "Francisco lot is about 2,500 sq ft in total and cannot reach it, "
            "so a single-lot residential project is effectively never subject."
        )
    triggers.append(
        ReviewTrigger(
            key="sfpuc",
            name="SFPUC water and side sewer",
            status=puc_status,
            reason=puc_reason,
            resolves_with=tuple(
                k
                for k, v in (
                    ("adds_plumbing", adds_plumbing),
                    ("adds_bathroom", adds_bathroom),
                    ("adds_kitchen", adds_kitchen),
                )
                if v is None
            ),
        )
    )

    # ── 9. San Francisco Fire Department ─────────────────────────────────────
    #
    # NOTE THE ABSENCE: there is no square-footage threshold here. Austin
    # routes to Fire above 3,600 sq ft of conditioned area. San Francisco's
    # residential fire review is keyed to OCCUPANCY and UNIT COUNT, not size —
    # which matters because SF houses are small and would essentially never
    # trip a 3,600 sq ft trigger, so importing Austin's rule would have
    # produced a permanent, plausible-looking NO. `fire_review_sqft_threshold`
    # is None in the EnvelopeRules below for exactly this reason.
    #
    # Sprinklers: CRC R313 requires an automatic sprinkler system in new
    # one- and two-family dwellings. For an ADU created within an existing
    # structure, state ADU law bars requiring sprinklers where they are not
    # required for the primary dwelling. That statute was renumbered out of
    # Gov. Code §65852.2 in the 2024 recodification and I have NOT verified its
    # new section number, so it is cited by name and not by number.
    adds_bedroom = g("adds_bedroom")
    if unit_count_stated and int(unit_count or 1) > 1:
        fire_status = YES
        fire_reason = (
            f"The finished lot has {int(unit_count)} dwelling units. Creating a "
            "dwelling unit puts the project in front of SFFD for exiting, "
            "dwelling-unit separation and alarm requirements, and raises the "
            "sprinkler question — CRC R313 requires sprinklers in new one- and "
            "two-family dwellings, while state ADU law bars requiring them in "
            "an ADU where the primary dwelling has none. There is no square-"
            "footage threshold in San Francisco; this is about occupancy."
        )
    elif not unit_count_stated:
        fire_status = UNKNOWN
        fire_reason = (
            "Turns on whether a dwelling unit is being created, and the "
            "dwelling-unit count on file is the builder's own ASSUMPTION rather "
            "than something you stated. An assumed count is not an answer to a "
            "fire-routing question."
        )
    elif adds_bedroom is None:
        fire_status = UNKNOWN
        fire_reason = (
            f"{int(unit_count or 1)} dwelling unit stated, so no unit is being "
            "created — but whether a new sleeping room is added is still open, "
            "and that carries the emergency escape and alarm requirements SFFD "
            "checks alongside DBI."
        )
    else:
        fire_status = NO
        fire_reason = (
            f"{int(unit_count or 1)} dwelling unit stated and no change of "
            "occupancy, so SFFD does not take a separate review. Note this is "
            "an occupancy answer, not a size answer — San Francisco has no "
            "square-footage fire threshold for residential work."
        )
    triggers.append(
        ReviewTrigger(
            key="sffd",
            name="San Francisco Fire Department",
            status=fire_status,
            reason=fire_reason,
            resolves_with=tuple(
                k
                for k, ok in (
                    ("unit_count", unit_count_stated),
                    ("adds_bedroom", adds_bedroom is not None),
                )
                if not ok
            ),
        )
    )

    # ── 10. Public Works — Bureau of Street-Use and Mapping ──────────────────
    #
    # Right-of-way work. The San Francisco-specific content here is the curb
    # cut, and it runs the opposite direction from every suburban jurisdiction:
    # San Francisco abolished parking MINIMUMS citywide effective January 2019,
    # so nothing obliges you to keep a parking space — but removing a garage
    # entrance means the curb cut has to be closed and the sidewalk restored,
    # which is a Public Works permit and a real cost. "No parking requirement"
    # is not "no obstacle", and that confusion is common enough that the
    # garage-conversion checklist calls it out by name.
    #
    # The other thing almost every San Francisco job needs and almost nobody
    # budgets: a street-space permit. A 25 ft lot has no on-site staging room,
    # so the skip, the scaffold and the material drop all live in the parking
    # lane under a BSM permit. It is flagged in the reason on every status,
    # including NO, because it does not depend on whether ROW work is in the
    # design scope.
    #
    # Street trees are BSM's too (Public Works Code Article 16 by my note — NOT
    # verified, so it is described rather than cited). They are mentioned here
    # rather than given their own review because a street tree does not hold a
    # residential building permit the way Austin's tree ordinance does.
    row_work = g("driveway_or_rowwork")
    if row_work is True:
        row_reason = (
            "Sidewalk, curb or driveway work is in scope, which is a Public "
            "Works permit through the Bureau of Street-Use and Mapping, "
            "separate from the building permit. If this is a garage conversion: "
            "San Francisco abolished parking minimums citywide in January 2019, "
            "so nothing requires you to replace the parking space — but the "
            "curb cut still has to be closed and the sidewalk restored, and "
            "that is BSM's permit and your cost."
        )
    elif row_work is False:
        row_reason = (
            "No sidewalk, curb or driveway work in the design scope. Budget a "
            "street-space permit anyway: a standard 25 ft San Francisco lot has "
            "no on-site staging room, so scaffolding, the debris box and "
            "material drops occupy the parking lane under a BSM permit. Any "
            "street-tree work is also BSM's, not DBI's."
        )
    else:
        row_reason = (
            "Turns on whether the scope reaches the sidewalk, the curb or a "
            "driveway. Right-of-way work is permitted by Public Works' Bureau "
            "of Street-Use and Mapping, on its own timeline, and it is not part "
            "of the DBI packet."
        )
    triggers.append(
        ReviewTrigger(
            key="bsm_row",
            name="Public Works — Bureau of Street-Use and Mapping",
            status=_tri(row_work),
            reason=row_reason,
            resolves_with=("driveway_or_rowwork",) if row_work is None else (),
        )
    )

    # ── 11. Seismic hazard zone — liquefaction and earthquake landslide ──────
    #
    # THIS TRIGGER IS PERMANENTLY UNKNOWN, ON PURPOSE.
    #
    # California's Seismic Hazards Mapping Act (Public Resources Code §2690 et
    # seq.) has the California Geological Survey map liquefaction and
    # earthquake-induced landslide zones. A large share of eastern San
    # Francisco — the Marina, SoMa, Mission Bay, the old Mission Creek and
    # Islais Creek fills, much of the Bayview — is mapped liquefiable, and a
    # project in a designated zone needs a geotechnical investigation. (DBI
    # publishes an Administrative Bulletin on this; I could not verify its
    # number, so it is not cited.)
    #
    # There is no fact key for it. The available near-miss is
    # `in_or_near_floodplain`, and using it would be a textbook confidently-
    # wrong answer, so it is not used: the Marina is a liquefaction zone and is
    # NOT a FEMA flood zone, while Ocean Beach is coastal flood hazard sitting
    # on dune sand rather than fill. The two maps are unrelated in San
    # Francisco and answering one from the other would produce a determination
    # that reads authoritative and is backwards.
    #
    # So `resolves_with` is empty. That is not laziness — it is the difference
    # between "we don't know" and "we could know if you answered X", and the UI
    # should show this as a lookup the user has to go do, not as a question the
    # chat can close. The scenario matrix asserts it stays UNKNOWN in every
    # conversation, which is what stops someone from wiring it to the flood
    # answer later.
    triggers.append(
        ReviewTrigger(
            key="seismic_hazard",
            name="Seismic hazard zone (liquefaction / landslide)",
            status=UNKNOWN,
            reason=(
                "Cannot be determined from anything you can be asked in a chat. "
                "The California Geological Survey maps liquefaction and "
                "earthquake-induced landslide zones under the Seismic Hazards "
                "Mapping Act (Pub. Res. Code §2690 et seq.), and a project "
                "inside one needs a geotechnical investigation. Look your "
                "address up on the CGS zone map. Do NOT infer it from a flood "
                "answer: the Marina is liquefiable and is not a FEMA flood "
                "zone, and the maps do not overlap in San Francisco."
            ),
            resolves_with=(),
        )
    )

    return tuple(triggers)


# ── Registration ─────────────────────────────────────────────────────────────

#: San Francisco's envelope, expressed in a shape built for Austin's.
#:
#: FOUR of the six numeric fields are None, and that is the honest answer
#: rather than a gap. Each one below says why, because a None that nobody
#: explains gets "fixed" by the next person who sees an empty slot and
#: remembers a number from another city.
#:
#:   far_by_units = {}       There is no floor-area ratio in the RH districts.
#:                           FAR is a Planning Code control for the C, NC, RC
#:                           and downtown districts (§124); RH-1/RH-2/RH-3 are
#:                           governed by rear yard, height and setbacks. An
#:                           empty mapping makes `far_for()` return None for
#:                           every unit count, which is exactly the claim: not
#:                           "we haven't looked it up", but "this control does
#:                           not exist here". Putting 0.40 in this dict would
#:                           silently import Austin's Subchapter F answer.
#:
#:   building_coverage = None
#:                           No percentage lot-coverage cap in the RH
#:                           districts. Coverage is the RESIDUAL of the
#:                           required rear yard and any required setbacks — it
#:                           falls out of §134, it is not a separate limit. A
#:                           40% figure here would be Austin's.
#:
#:   impervious_cover = None
#:                           No residential impervious-cover cap at all. San
#:                           Francisco is on a single combined sewer, so there
#:                           is no separate storm system for a residential lot
#:                           to overload; SFPUC's stormwater controls attach by
#:                           DISTURBED AREA at a threshold a 2,500 sq ft lot
#:                           cannot reach. This one matters: real San Francisco
#:                           lots run well past 50% hard surface as a matter of
#:                           course, so Austin's 45% cap would fail ordinary,
#:                           fully compliant SF projects.
#:
#:   min_gfa_allowance_sqft = None
#:                           A floor under a FAR allowance, for a city with no
#:                           FAR. Austin's 2,300 sq ft exists because
#:                           Subchapter F would otherwise crush small lots.
#:
#:   fire_review_sqft_threshold = None
#:                           SFFD routes on occupancy and unit count, not area
#:                           — see trigger 9. Austin's 3,600 sq ft would be
#:                           worse than useless here, because SF houses are
#:                           small enough that it would read as a permanent,
#:                           confident NO.
#:
#: `max_units = 3` is real: RH-3 permits three dwelling units. ADUs sit outside
#: the density count and are additional to it, which is why an ADU project can
#: exceed the district's unit number without exceeding its density.
#:
#: LIMITATION, and it belongs in the report rather than being buried: nothing
#: currently READS this object. `PermitProject.envelope()` calls
#: `compute_envelope()` from `app/builder/envelope.py`, which takes no
#: jurisdiction and applies Austin's Subchapter F constants unconditionally.
#: Registering these rules makes San Francisco a supported jurisdiction and
#: documents the right numbers; it does not yet change the arithmetic the
#: builder shows a San Francisco user.
SAN_FRANCISCO_ENVELOPE = EnvelopeRules(
    basis="Rear yard, height and bulk district, and Residential Design Guidelines",
    citation=(
        "SF Planning Code §134 (rear yard) and §§260-261 (height limits and "
        "their measurement), with the numeric height set by the Height and "
        "Bulk District on the zoning map; Residential Design Guidelines "
        "(Planning Commission-adopted, not a numbered Code section). No FAR "
        "applies in the RH districts."
    ),
    far_by_units={},
    building_coverage=None,
    impervious_cover=None,
    min_gfa_allowance_sqft=None,
    fire_review_sqft_threshold=None,
    max_units=3,
)

register_envelope("san_francisco", SAN_FRANCISCO_ENVELOPE)
register_triggers("san_francisco", evaluate_san_francisco_triggers)

# `garage_conversion` is here on evidence rather than by analogy: it is the one
# variant in the matrix that states `added_gfa_sqft = 0`, and §311 and the
# design review still correctly refuse to say NO, because a garage door
# becoming windows is a facade alteration whatever the area. That is the proof
# this city's reviews read the facts rather than assuming an addition —
# `rear_yard` goes not_triggered on the same project, citing "No added floor
# area". Interior remodels are still out: untested here, as in San José.
# `decks` is here on the same evidence standard, and it did NOT pass on the
# first reading. The rear-yard review answered "No added floor area, so
# nothing new is built into the rear yard" — false for a deck, which adds no
# gross floor area and lands squarely in the required rear yard. §134 sets
# that yard and §136 governs what may obstruct it, so for a deck the control
# is height above grade rather than area, and the review now says so.
#
# §317 was the second one: it asked a deck project about "the extent of
# structural removal and any kitchen work", which a deck has no answer to.
# §317 is about REMOVING housing, and building a deck removes nothing.
#
# Both were the same mistake — reading `added_gfa_sqft == 0` as "the
# footprint did not move" — and both are fixed rather than tolerated, because
# a review that states a false reason is worse than one that stays silent.
register_permit_types(
    "san_francisco", ("addition", "adu", "decks", "garage_conversion", "jadu")
)
