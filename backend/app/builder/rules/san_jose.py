"""
San José, CA — the reviews this city runs, and the only envelope in the package
that is actually made of numbers.

Three cities have been written before this one and each had a different shape.
Austin's rejection surface is ELEVEN PARALLEL UTILITY AND HAZARD REVIEWS. New
York City's is a FILING GATE — a PE or RA must be the Applicant of Record and a
licensed trade must file the plumbing and the electrical, so a technically
perfect packet can still be unfileable. San Francisco's is a DISCRETIONARY
CLOCK — a neighbour requesting Discretionary Review on day 29 of a §311 notice
costs months and cannot be designed away by being right about the Code.

San José's is a ROUTING FORK, and it forks twice before anyone looks at a
drawing:

  1. SIZE picks the counter. An addition under 500 sq ft may qualify for
     Over-the-Counter review at the Development Services Permit Center — plans
     reviewed while you wait. 500 sq ft and over goes to the Residential
     Service and full SJePlans electronic plan review by Building, and where
     applicable Planning and Fire.
  2. A HANDFUL OF NUMERIC THRESHOLDS picks whether Planning takes a second,
     discretionary bite. The Single-Family House Permit is the one review here
     with no analog in the other three cities: cross FAR 0.45, or 30 feet, or
     two stories, or land on the Historic Resources Inventory, and a
     building-permit project becomes a discretionary Planning project with its
     own calendar.

Which is why this is the first module in the package with a populated
`far_by_units`. Austin has a ratio (Subchapter F / HOME). New York City's is
per zoning district and no fact key carries the district, so `NYC_ENVELOPE`
leaves the table empty on purpose. San Francisco's RH districts have no FAR at
all — rear yard and height do the work — so `SAN_FRANCISCO_ENVELOPE` leaves it
empty too. San José has 0.45, it is published, it is the number the Planning
counter actually applies, and refusing to compute it here would be a different
kind of dishonesty from the one those two modules are avoiding.

Read `SAN_JOSE_ENVELOPE` at the bottom before touching any number in it. Two of
the six fields are still None and both have reasons, and one of those Nones
collides with a bug in `compute_envelope` that is documented there rather than
papered over.

Four things this module refuses to do
-------------------------------------
1. **It does not import Austin's disciplines.** Austin Energy and Austin Water
   are departments of the City of Austin. San José's electricity is PG&E (an
   investor-owned utility, outside the permit path — San José Clean Energy
   buys the power but PG&E still owns the wires and the meter). Its water is
   not one utility either; see the `water_sewer` review, where that turns out
   to be the single most delay-prone fact in a San José residential packet.

2. **It does not turn an unknown into a NO.** A `None` fact produces UNKNOWN.
   Two reviews here are permanently UNKNOWN because the fact that would settle
   them has no key in `FACT_PROMPTS` at all, and they are kept visible rather
   than dropped — see `geologic_hazard`, and the Historic Resources Inventory
   half of `historic` and `sfhp`.

3. **It does not read `year_built` as a historic screen.** Austin routes to
   Historic Preservation at 45 years and San Francisco screens at 50. San José
   has NO age rule. Its trigger is a LISTING, and a 1912 Naglee Park bungalow
   that nobody ever surveyed is not on the Inventory while a 1955 ranch that
   was surveyed may be. Carrying the age idea across the state line would have
   produced a confident answer from a fact that does not decide anything here.

4. **It does not invent section numbers.** Where a citation could not be
   pinned to current text the comment says so and the prose names the rule
   instead. A wrong §-cite is worse than no cite because the applicant puts it
   on the cover sheet and the reviewer reads it.

Sources
-------
Reused from the earlier San José jurisdiction work rather than re-derived —
San José was the original city here and its citations are already in the repo:

  * `backend/data/checklists/san_jose/addition_checklist.yaml` header — the
    SFHP trigger list, the OTC/500 sq ft split, the SJMC Ch. 20.30 standards,
    the SJMC Ch. 17.12 sprinkler threshold, with URLs.
  * `backend/data/embeddings/san_jose/chunks_addition.json` — the same, plus
    the second-story 60% administrative-approval rule and the CRC/Title 24
    detail behind `building_code`.
  * `backend/data/embeddings/san_jose/chunks.json` — ADU Universal Checklist
    (Bulletin #210, rev. 03/21/2023), which is where the flood-zone letters,
    the geohazard lookup, the WUI question, the hydrant flow letter and the
    tree question are stated in the city's own words.
  * `backend/app/agents/jurisdictions.py` — the 2025 California code basis
    (`code_basis_verified="2026-08-14"`) and the replacement-parking rule.

Verified against current city pages while writing this module: the SJMC
Ch. 13.32 ordinance-size tree measurement, the SJMC Ch. 13.48 historic permit
sections, the Public Works Geologic Hazard Clearance triggers, and San José's
SB 9 standards (Ordinance 30706).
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
from ..triggers import NO, UNKNOWN, YES, ReviewTrigger

# ── Thresholds ───────────────────────────────────────────────────────────────

#: Floor area ratio above which a Planning-level Single-Family House Permit is
#: required on top of the building permit.
#:
#: This is NOT a prohibition and the prose must never read like one. 0.4501 is
#: a legal house; it is a house that now needs a discretionary Planning
#: approval, with a calendar and a fee and the possibility of conditions. The
#: envelope check below will print it as "over", because that is the only shape
#: `EnvelopeCheck` has — the reason text is where the difference gets said.
#:
#: Source: City of San José, Single-Family House Permit page (the SFHP trigger
#: list), carried in the addition checklist header and in
#: `chunks_addition.json`.
SFHP_FAR_THRESHOLD = 0.45

#: The other SFHP prongs, in the city's own order.
SFHP_MAX_HEIGHT_FT = 30
SFHP_MAX_STORIES = 2
#: Impervious surface CREATED, REPLACED, ALTERED OR RECONFIGURED — not the
#: total on the lot. The distinction matters and the reason says it, because a
#: homeowner reads "10,000 sq ft of impervious surface" as a lot condition.
SFHP_IMPERVIOUS_SQFT = 10_000.0
#: Riparian prong: construction within this many feet of a riparian corridor,
#: but only on a lot of at least half an acre. Both halves are required.
RIPARIAN_BUFFER_FT = 100
#: Half an acre, in square feet. Below this the riparian SFHP prong cannot fire
#: and neither can the ADU 100-foot riparian setback in SJMC §20.30.150 —
#: which is a real and counter-intuitive result for somebody whose back fence
#: is on a creek.
RIPARIAN_MIN_LOT_SQFT = 21_780.0

#: Second-story additions qualify for administrative (Director-level) SFHP
#: approval, without a public hearing, only when BOTH hold: second-storey floor
#: area is no more than this share of the first floor INCLUDING the attached
#: garage, and the second storey is set back a further 10 ft behind the
#: required front setback. Neither is computable here — no fact key carries a
#: per-storey area split or a setback dimension — so these are stated in the
#: reason as something to draw and show, not evaluated.
SECOND_STORY_ADMIN_RATIO = 0.60
SECOND_STORY_ADMIN_EXTRA_SETBACK_FT = 10

#: San José Fire Code (SJMC Ch. 17.12): when an addition takes the dwelling's
#: total gross floor area past this, the ENTIRE house — existing plus new —
#: must be protected by an NFPA 13D system. Not just the addition.
#:
#: Numerically identical to Austin's Fire review threshold in `rules/austin.py`,
#: and arrived at for a completely different reason: Austin's routes a review,
#: San José's mandates a whole-house sprinkler retrofit. Restated here rather
#: than imported, for the same reason San Francisco restates its 50-year
#: screen — two numbers that agree today are still two numbers.
WHOLE_HOUSE_SPRINKLER_SQFT = 3_600.0

#: Additions below this may qualify for Over-the-Counter review; at or above
#: it, SJePlans electronic plan review. A routing fact, not a code limit, and
#: the first thing a cost-anxious homeowner actually wants to know.
OTC_MAX_ADDITION_SQFT = 500.0

#: Ordinance-size tree, SJMC Ch. 13.32: a single trunk measuring 38 inches or
#: more in CIRCUMFERENCE at 4.5 ft above ground, or a multi-trunk tree whose
#: trunk circumferences at that height add to 38 inches or more.
#:
#: 38 inches of circumference is about 12 inches of diameter. Austin's
#: Protected tree is 19 inches of DIAMETER — roughly 60 inches around. San
#: José's threshold is therefore reached by a tree barely half the size, which
#: inverts the usual homeowner intuition that "it's probably not big enough".
#: In San José it usually is.
ORDINANCE_TREE_CIRCUMFERENCE_IN = 38
ORDINANCE_TREE_MEASURE_HEIGHT_FT = 4.5

#: FEMA zones that pull San José's flood-zone design requirements (Bulletin
#: #211). Zones D and X are explicitly excluded.
#:
#: This is why a yes/no flood answer is weaker here than it looks: every parcel
#: is in SOME zone, and "X" is a zone. See the `flood` review.
FLOOD_ZONES_REQUIRING_DESIGN = ("A", "AE", "AH", "AO")

#: A "liquefaction" designation on SJPermits.org requires a Geologic Clearance
#: only when the project constructs this many dwelling units or more. A
#: "geohazard" or "landslide" designation requires clearance regardless.
LIQUEFACTION_CLEARANCE_MIN_UNITS = 2

#: Fire flow the closest hydrant has to deliver, evidenced by a letter from the
#: water company, submitted WITH the application. The city's own ADU page says
#: in bold that not having this letter is a main reason permits are delayed.
HYDRANT_FLOW_GPM = 1_000
HYDRANT_FLOW_PSI = 20

#: Maximum lot coverage in the R-1-8 district, SJMC Title 20 Ch. 20.30
#: (Table 20-60, §20.30.200). See the note on the conflicting figure in
#: `SAN_JOSE_ENVELOPE` before changing this.
R1_8_LOT_COVERAGE = 0.40


def _tri(value: Optional[bool]) -> str:
    """None -> UNKNOWN. Restated rather than imported; the whole module rests on it."""
    if value is None:
        return UNKNOWN
    return YES if value else NO


def _stated(facts: FactSheet, key: str) -> bool:
    """
    Did a HUMAN give us this, or did the builder make it up?

    Identical in shape to San Francisco's helper and load-bearing for the same
    one fact. `PermitProject.create()` writes:

        facts.set("unit_count", 1, Provenance.ASSUMED)

    so `facts.get("unit_count")` is NEVER None and every `is None` test against
    it answers False forever, on a number nobody said.

    In San José that assumption reaches two places, and one of them is worse
    than San Francisco's §317 case. `unit_density` reads it, which is
    survivable. `geologic_hazard` reads it too — a "liquefaction" mapping
    requires a Geologic Clearance only at two or more units, so an assumed
    count of 1 would quietly answer a Public Works question about ground that
    can liquefy under a house. That is the shape of answer this package exists
    to refuse.

    KNOWN GAP, inherited and not this module's to fix:
    `PermitProject.next_questions` filters on `facts.known(key)` rather than on
    trust, so `unit_count` is "known" from the moment the project is created
    and the chat will never ask for it. A review that resolves only with a
    STATED unit count therefore stays UNKNOWN through an entire cooperative
    conversation unless the user volunteers the number. Both scenarios in
    `matrix/san_jose.json` volunteer it, on purpose, so that the reviews which
    depend on it are actually exercised.
    """
    fact = facts.fact(key)
    return fact is not None and fact.is_trusted


def _far_from(
    lot_area: Optional[float],
    existing: Optional[float],
    added: Optional[float],
) -> Optional[float]:
    """
    Floor area ratio, or None when any input is missing.

    Deliberately recomputed here instead of reading `total_gfa_sqft` off the
    FactSheet. That key is DERIVED and only exists after `PermitProject.refresh`
    has run with BOTH GFA numbers present, so reading it would make this review
    depend on refresh ordering rather than on what the user has said. The
    arithmetic is one line; the coupling would not be.
    """
    if lot_area is None or float(lot_area) <= 0:
        return None
    if existing is None or added is None:
        return None
    return (float(existing) + float(added)) / float(lot_area)


def evaluate_san_jose_triggers(
    facts: FactSheet,
    *,
    today: Optional[date] = None,
    permit_type: Optional[str] = None,
) -> tuple[ReviewTrigger, ...]:
    """
    San José's twelve residential reviews, against what is currently known.

    `today` is accepted to satisfy the evaluator contract and is deliberately
    UNUSED. Austin's historic threshold is a rolling 45 years and San
    Francisco's screen is a rolling 50, so both of those modules answer
    differently in different calendar years and their scenarios carry a known
    expiry date because of it. Nothing in San José turns on the clock: every
    threshold below is a size, a distance, a count or a map lookup. That makes
    these rules cheaper to keep true, and it is worth knowing which kind of
    ruleset you are reading.

    What the signature CANNOT see, and it matters here more than in the other
    three cities: `permit_type`. `PermitProject.triggers()` passes only the
    FactSheet, so an addition and an ADU with identical facts get identical
    answers. Two San José rules genuinely differ between them — state ADU law
    makes an ADU ministerial, which is flatly incompatible with the
    discretionary Single-Family House Permit, and the whole-house sprinkler
    trigger reaches an ATTACHED ADU over 500 sq ft but not a detached one. Both
    are handled by saying so in the reason rather than by guessing which
    project this is.
    """
    g = facts.get

    lot_area = g("lot_area_sqft")
    existing = g("existing_gfa_sqft")
    added = g("added_gfa_sqft")
    footprint = g("building_footprint_sqft")
    impervious = g("impervious_area_sqft")
    second_story = g("adds_second_story")
    in_hist = g("in_historic_district")
    in_flood = g("in_or_near_floodplain")
    near_creek = g("within_100ft_of_creek")
    in_wui = g("in_wildland_urban_interface")
    has_trees = g("trees_on_or_adjacent_site")
    row_work = g("driveway_or_rowwork")
    on_septic = g("on_septic_system")
    adds_plumbing = g("adds_plumbing")
    adds_bathroom = g("adds_bathroom")
    adds_kitchen = g("adds_kitchen")
    adds_bedroom = g("adds_bedroom")
    units_stated = _stated(facts, "unit_count")
    units = int(g("unit_count") or 1)

    total_gfa = (
        float(existing) + float(added)
        if existing is not None and added is not None
        else None
    )
    far = _far_from(lot_area, existing, added)

    triggers: list[ReviewTrigger] = []

    # ── 1. Planning Division — zoning conformance ────────────────────────────
    #
    # Always. Building will not finalize a residential permit that Planning has
    # not signed off on, and Planning is checking setbacks, lot coverage,
    # height and storeys off the site plan before it looks at anything else.
    # The addition checklist header names setback encroachments and
    # lot-coverage overruns as the single most common Planning-desk bounce, and
    # that is a drawing problem, not a code problem: the numbers are published.
    #
    # DISTRICT ASSUMPTION, stated out loud rather than buried. `FACT_PROMPTS`
    # has no `zoning_district` key, so the standards quoted here are R-1-8's —
    # the most common San José single-family district and the one the existing
    # checklists were written against. R-1-5, R-1-1, R-1-2, R-1-RR, R-2 and the
    # PD districts have their own rows in Table 20-60. Anyone in a PD has a set
    # of conditions of record instead of a table, which no general rule can
    # anticipate.
    otc_note = ""
    if added is not None:
        if float(added) < OTC_MAX_ADDITION_SQFT:
            otc_note = (
                f" At {float(added):,.0f} sq ft you are under the "
                f"{OTC_MAX_ADDITION_SQFT:,.0f} sq ft line, so this may qualify "
                "for Over-the-Counter review at the Permit Center — plans "
                "checked while you wait — rather than a full SJePlans "
                "electronic review. Ask for it; nobody offers it unprompted."
            )
        else:
            otc_note = (
                f" At {float(added):,.0f} sq ft you are at or over the "
                f"{OTC_MAX_ADDITION_SQFT:,.0f} sq ft line, so this goes through "
                "the Residential Service: application at SJPermits.org, full "
                "plan set uploaded to SJePlans, reviewed by Building and where "
                "applicable Planning and Fire. Incomplete packages are rejected "
                "at intake, before plan review starts."
            )
    triggers.append(
        ReviewTrigger(
            key="planning_zoning",
            name="Planning Division zoning conformance (SJMC Title 20 Ch. 20.30)",
            status=YES,
            reason=(
                "Every residential building permit is checked against the Title "
                "20 residential development standards in Table 20-60 (SJMC "
                "§20.30.200) before Building can finalize it. Assuming R-1-8, "
                "the common single-family district: 20 ft front, 5 ft side, "
                f"20-25 ft rear, {R1_8_LOT_COVERAGE:.0%} maximum lot coverage, "
                f"and {SFHP_MAX_HEIGHT_FT} ft / {SFHP_MAX_STORIES} storeys. "
                "SJMC §20.30.280 carries a limited rear-setback exception for "
                "single-storey additions to single-family homes. ADU standards "
                "are their own section (§20.30.150), including the 6-foot "
                "horizontal distance rule between buildings (§20.30.520). This "
                "builder cannot confirm your district — no fact here carries "
                "one — so check yours on SJPermits.org before drawing to these "
                "numbers." + otc_note
            ),
            requires_documents=(
                # Addition checklist ids, then ADU checklist ids. The two files
                # do not share a vocabulary — `site_plan_setbacks` versus
                # `site_plan`, `exterior_elevations` versus
                # `building_elevations` — so both are named and whichever
                # checklist is loaded matches its own. An id that is not in the
                # loaded checklist is simply ignored by `PermitProject.refresh`.
                "site_plan_setbacks",
                "exterior_elevations",
                "site_plan",
                "building_elevations",
            ),
        )
    )

    # ── 2. Building Division — technical code ────────────────────────────────
    #
    # Always. California ran its triennial rollover on 2025-07-01 and the 2025
    # edition governs applications filed on or after 2026-01-01, adopted by San
    # José with SJMC Title 24 amendments. `app/agents/jurisdictions.py` carries
    # that as `code_basis` with `code_basis_verified="2026-08-14"`, and it is
    # worth knowing that field exists because it read "2022 California
    # Residential Code" for seven months after the rollover without any test
    # failing — a code basis goes wrong while the file sits still.
    #
    # Seismic Design Category D2 is the part homeowners are least ready for. It
    # is why a second storey in San José is not a framing exercise: the
    # existing first-storey walls and footings have to carry the new seismic
    # mass, which routinely means new shear panels, holdowns and footing work
    # INSIDE the house you were not planning to open up.
    triggers.append(
        ReviewTrigger(
            key="building_code",
            name="Building Division plan review (2025 California codes, SJMC Title 24)",
            status=YES,
            reason=(
                "Structural, egress, energy and green compliance under the 2025 "
                "California Residential, Electrical, Plumbing and Mechanical "
                "Codes with San José's SJMC Title 24 amendments, plus Title 24 "
                "Part 6 energy and CALGreen (Part 11) — effective 2026-01-01. A "
                "set still citing the 2022 cycle draws corrections before "
                "substantive review begins. San José is in Seismic Design "
                "Category D2, so the addition needs a complete lateral load "
                "path (CRC R602.10) and positive connections into the existing "
                "structure. Three whole-house consequences people miss: smoke "
                "and CO alarms come up to current placement rules throughout "
                "the ENTIRE dwelling (CRC R314.2.2 / R315.2.2), not just the "
                "new rooms; every new sleeping room needs a compliant "
                "emergency escape opening with net-clear dimensions in the "
                "window schedule (CRC R310); and CALGreen brings the SB 407 "
                "obligation to bring noncompliant plumbing fixtures elsewhere "
                "in the house up to standard before the permit finals."
            ),
            requires_documents=(
                "floor_plan_proposed",
                "floor_plan_existing_conditions",
                "cross_section",
                "title24_energy",
                "calgreen_checklist",
                "smoke_co_note",
                # The ADU checklist carries one `floor_plans` sheet where the
                # addition checklist splits it into existing/proposed. Both are
                # listed because both are real requirements. The energy and
                # CALGreen ids are no longer repeated here — they used to be
                # spelled two ways each across San Jose's own checklists, and
                # this list carried every spelling to compensate.
                "floor_plans",
            ),
        )
    )

    # ── 3. Single-Family House Permit — the discretionary fork ───────────────
    #
    # The review with no analog in the other three cities, and the one that
    # turns a building-permit project into a Planning project. Five prongs, any
    # one of which is enough; the city lists them on the SFHP page and the
    # addition checklist header reproduces them.
    #
    # Each prong is evaluated to YES / closed / open, and the aggregate follows
    # the only rule that is safe: ANY prong at YES makes the review YES; a
    # review is NO only when EVERY prong is closed; anything else is UNKNOWN.
    #
    # WHICH MEANS THIS REVIEW CAN NEVER READ NO FROM THIS FACT VOCABULARY, and
    # that is deliberate rather than an oversight. The Historic Resources
    # Inventory prong has no fact key. `in_historic_district` answers the
    # DISTRICT half of the Inventory (CLD — City Landmark District, and CNS —
    # City Conservation Area) and says nothing about the INDIVIDUAL half (CLS —
    # City Landmark Site or Structure, and CCL — Candidate City Landmark). A
    # homeowner who correctly answers "no, we're not in a historic district"
    # has closed half the question, and this builder would be inventing the
    # other half if it called that a NO. The right fix is an
    # `on_historic_resources_inventory` key in `FACT_PROMPTS`, checkable per
    # address on the city's Historic Resources Inventory map; until then the
    # honest output is an open prong the reason names explicitly.
    sfhp_hits: list[str] = []
    sfhp_open: list[str] = []
    sfhp_closed: list[str] = []
    sfhp_resolves: list[str] = []

    # (a) FAR.
    if far is None:
        sfhp_open.append(
            "the floor area ratio, which needs the lot area, the existing "
            "floor area and the area you are adding"
        )
        for key, value in (
            ("lot_area_sqft", lot_area),
            ("existing_gfa_sqft", existing),
            ("added_gfa_sqft", added),
        ):
            if value is None:
                sfhp_resolves.append(key)
    elif far > SFHP_FAR_THRESHOLD:
        sfhp_hits.append(
            f"the finished floor area ratio is {far:.3f}, over the "
            f"{SFHP_FAR_THRESHOLD:.2f} threshold"
        )
    else:
        sfhp_closed.append(
            f"FAR {far:.3f} is at or under {SFHP_FAR_THRESHOLD:.2f}"
        )

    # (b) Height and storeys.
    #
    # The prong is "EXCEEDS 30 ft or two storeys", so a two-storey house does
    # not hit it — adding a second storey to a single-storey house lands
    # exactly ON the limit, not past it. That is the off-by-one worth being
    # careful about, and it is why `adds_second_story is True` does NOT make
    # this a YES. What it does is leave the prong open, because a second storey
    # added to a house that already has two is a third, and nothing here
    # carries the existing storey count.
    if second_story is None:
        sfhp_open.append("whether the work adds a storey")
        sfhp_resolves.append("adds_second_story")
    elif second_story is True:
        sfhp_open.append(
            f"whether the finished house exceeds {SFHP_MAX_STORIES} storeys or "
            f"{SFHP_MAX_HEIGHT_FT} ft — adding a storey to a single-storey "
            "house lands ON the limit rather than past it, but nothing here "
            "carries the existing storey count or the ridge height"
        )
    else:
        sfhp_closed.append(
            f"no storey is being added, so a house already within the "
            f"{SFHP_MAX_STORIES}-storey / {SFHP_MAX_HEIGHT_FT} ft limit stays "
            "within it"
        )

    # (c) Riparian corridor, on a lot of half an acre or more. BOTH halves.
    if near_creek is None:
        sfhp_open.append(
            f"whether construction is within {RIPARIAN_BUFFER_FT} ft of a "
            "riparian corridor"
        )
        sfhp_resolves.append("within_100ft_of_creek")
    elif near_creek is True and lot_area is None:
        sfhp_open.append(
            "the lot area — the riparian prong only applies at half an acre "
            "and up"
        )
        sfhp_resolves.append("lot_area_sqft")
    elif near_creek is True and float(lot_area or 0) >= RIPARIAN_MIN_LOT_SQFT:
        sfhp_hits.append(
            f"construction is within {RIPARIAN_BUFFER_FT} ft of a riparian "
            f"corridor on a lot of {float(lot_area or 0):,.0f} sq ft, at or "
            f"over the {RIPARIAN_MIN_LOT_SQFT:,.0f} sq ft half-acre line"
        )
    elif near_creek is True:
        sfhp_closed.append(
            f"there is a riparian corridor within {RIPARIAN_BUFFER_FT} ft, but "
            f"the lot is {float(lot_area or 0):,.0f} sq ft — under the "
            f"{RIPARIAN_MIN_LOT_SQFT:,.0f} sq ft half-acre line this prong "
            "does not apply"
        )
    else:
        sfhp_closed.append("no riparian corridor within reach")

    # (d) Historic Resources Inventory. Never closable — see the block comment.
    if in_hist is True:
        sfhp_hits.append(
            "the property is reported as historically designated, which puts "
            "it on the Historic Resources Inventory prong"
        )
    elif in_hist is False:
        sfhp_open.append(
            "whether the house itself is on the Historic Resources Inventory "
            "as an individual listing — you have said it is not in a historic "
            "DISTRICT, which closes the CLD and CNS categories and says "
            "nothing about CLS (City Landmark) or CCL (Candidate City "
            "Landmark). Look the address up on the Historic Resources "
            "Inventory map; I have no way to ask you this"
        )
    else:
        sfhp_open.append(
            "whether the property is on the Historic Resources Inventory, as a "
            "district or as an individual listing"
        )
        sfhp_resolves.append("in_historic_district")

    # (e) Impervious surface created, replaced, altered or reconfigured.
    if impervious is None:
        sfhp_open.append("how much hard surface the work creates or replaces")
        sfhp_resolves.append("impervious_area_sqft")
    elif float(impervious) >= SFHP_IMPERVIOUS_SQFT:
        sfhp_hits.append(
            f"{float(impervious):,.0f} sq ft of impervious surface is at or "
            f"over the {SFHP_IMPERVIOUS_SQFT:,.0f} sq ft prong — note the city "
            "counts surface CREATED, REPLACED, ALTERED OR RECONFIGURED, not "
            "the total sitting on the lot, so confirm which number this is"
        )
    else:
        sfhp_closed.append(
            f"{float(impervious):,.0f} sq ft of impervious surface on the whole "
            f"lot is under the {SFHP_IMPERVIOUS_SQFT:,.0f} sq ft prong, and "
            "what the prong actually counts (surface created or replaced) "
            "cannot exceed the total"
        )

    if sfhp_hits:
        sfhp_status = YES
    elif sfhp_open:
        sfhp_status = UNKNOWN
    else:  # pragma: no cover — unreachable while prong (d) has no fact key
        sfhp_status = NO

    sfhp_reason = (
        "A Planning-level Single-Family House Permit is required IN ADDITION "
        "to the building permit when any one of five things is true: the floor "
        f"area ratio exceeds {SFHP_FAR_THRESHOLD:.2f}; the house exceeds "
        f"{SFHP_MAX_HEIGHT_FT} ft or {SFHP_MAX_STORIES} storeys; construction "
        f"is within {RIPARIAN_BUFFER_FT} ft of a riparian corridor on a lot of "
        "half an acre or more; the property is on the Historic Resources "
        f"Inventory; or {SFHP_IMPERVIOUS_SQFT:,.0f} sq ft or more of impervious "
        "surface is created, replaced, altered or reconfigured. "
    )
    if sfhp_hits:
        sfhp_reason += "TRIGGERED: " + "; ".join(sfhp_hits) + ". "
    if sfhp_open:
        sfhp_reason += "STILL OPEN: " + "; ".join(sfhp_open) + ". "
    if sfhp_closed and not sfhp_hits:
        sfhp_reason += "Ruled out: " + "; ".join(sfhp_closed) + ". "
    sfhp_reason += (
        "This is a discretionary approval on its own calendar and Building "
        "will not issue until it is in the package, so the expensive mistake "
        "is submitting a building-only set and finding out at routing. "
        f"If a second storey is in scope, it can be approved administratively "
        f"— no public hearing — only when the upper floor is no more than "
        f"{SECOND_STORY_ADMIN_RATIO:.0%} of the first floor INCLUDING the "
        f"attached garage AND it sits {SECOND_STORY_ADMIN_EXTRA_SETBACK_FT} ft "
        "further back than the required front setback; show that ratio "
        "calculation on the elevations so Planning can check eligibility at "
        "intake. One thing this builder cannot tell you: if the floor area "
        "you are adding is an ACCESSORY DWELLING UNIT, state ADU law requires "
        "ministerial approval and a discretionary SFHP cannot be applied to "
        "it. I am not told whether this project is an addition or an ADU, so "
        "say which on the cover sheet."
    )
    triggers.append(
        ReviewTrigger(
            key="sfhp",
            name="Single-Family House Permit (Planning)",
            status=sfhp_status,
            reason=sfhp_reason,
            resolves_with=tuple(dict.fromkeys(sfhp_resolves)),
            requires_documents=("sfhp_planning_approval",),
        )
    )

    # ── 4. San José Fire Department ──────────────────────────────────────────
    #
    # Two things fire this and they carry different consequences, so the
    # documents promoted depend on WHICH prong hit rather than on the status.
    #
    #   Square footage — SJMC Ch. 17.12: past 3,600 sq ft TOTAL, the whole
    #     dwelling gets an NFPA 13D system. This is the line that turns a
    #     modest addition budget into a whole-house retrofit, and it is why the
    #     sprinkler plan is promoted ONLY when this prong hits.
    #   Wildland-Urban Interface — the WUI Fire Conformance Policy. Real in San
    #     José in a way it is not in San Francisco: the eastern foothills and
    #     the Almaden and Alum Rock edges are mapped, and it changes exterior
    #     assemblies rather than requiring sprinklers.
    #
    # Everything in the third paragraph of the reason applies on EVERY status,
    # including NO, because it is about site geometry and the water supply
    # rather than about the scope of work — and because the hydrant flow letter
    # is, by the city's own account, a main reason permits sit.
    fire_hits: list[str] = []
    fire_status = NO
    sprinklers_triggered = False
    if total_gfa is not None and total_gfa > WHOLE_HOUSE_SPRINKLER_SQFT:
        fire_status = YES
        sprinklers_triggered = True
        fire_hits.append(
            f"{total_gfa:,.0f} sq ft total is past the "
            f"{WHOLE_HOUSE_SPRINKLER_SQFT:,.0f} sq ft line in SJMC Ch. 17.12, "
            "so the ENTIRE dwelling — the existing house as well as the new "
            "work — must be protected by an NFPA 13D sprinkler system"
        )
    if in_wui is True:
        fire_status = YES
        fire_hits.append(
            "the property is in a mapped Wildland-Urban Interface zone, so the "
            "WUI Fire Conformance Policy governs exterior assemblies, vents, "
            "eaves and decking"
        )
    if fire_status == NO and (total_gfa is None or in_wui is None):
        fire_status = UNKNOWN
        fire_hits.append(
            "the finished total floor area or the WUI mapping is still unknown"
        )

    triggers.append(
        ReviewTrigger(
            key="fire",
            name="San José Fire Department",
            status=fire_status,
            reason=(
                (
                    "Triggered by " + "; ".join(fire_hits) + ". "
                    if fire_status != NO
                    else (
                        f"Neither the {WHOLE_HOUSE_SPRINKLER_SQFT:,.0f} sq ft "
                        "whole-house sprinkler line in SJMC Ch. 17.12 nor the "
                        "Wildland-Urban Interface mapping applies. "
                    )
                )
                + "Note the sprinkler rule reaches an ATTACHED accessory "
                "dwelling unit over 500 sq ft that pushes the combined floor "
                "area past the line; a detached one is a separate building and "
                "is counted differently, and a primary residence that already "
                "has sprinklers requires them in the new unit regardless of "
                "area. Independent of any of that, the Fire Bureau checks the "
                "site geometry on every residential submittal: a hydrant "
                "within 600 ft of every exterior wall (CFC 507.5.1, SJ "
                "Ordinance 29807 §17.12.440), access within 200 ft of the curb "
                "along a 3-foot clear path (CFC 503.1.1), legible premises "
                f"identification (CFC 505), and a letter from YOUR water "
                f"company confirming {HYDRANT_FLOW_GPM:,} gpm at "
                f"{HYDRANT_FLOW_PSI} psi at the closest hydrant. Request that "
                "letter the day you decide to build. The city says plainly "
                "that not having it is a main reason permits are delayed, and "
                "it is the one item on this list that depends on somebody "
                "outside the city answering their email."
            ),
            resolves_with=tuple(
                k
                for k, v in (
                    ("existing_gfa_sqft", existing),
                    ("added_gfa_sqft", added),
                    ("in_wildland_urban_interface", in_wui),
                )
                if v is None
            ),
            # Conditional on the PRONG, not on the status. `fire_sprinkler_plan`
            # is the addition checklist's item and its condition
            # (`add_sprinklers_triggered`) has no resolver in
            # `project.CONDITION_RESOLVERS`, so without this promotion it sits
            # UNRESOLVED forever. Promoting it on a WUI-only trigger would be
            # worse than leaving it: it would demand a sprinkler plan from a
            # 1,900 sq ft foothill house that does not need one.
            requires_documents=(
                ("fire_sprinkler_plan", "water_flow_letter")
                if sprinklers_triggered
                else ("water_flow_letter",)
            ),
        )
    )

    # ── 5. Tree removal permit ───────────────────────────────────────────────
    #
    # SJMC Ch. 13.32 for trees on private property, Ch. 13.28 for street trees,
    # which are the City Arborist's rather than the property owner's even
    # though they stand in front of your house.
    #
    # The number is the point. 38 inches of CIRCUMFERENCE at 4.5 ft is about a
    # 12-inch trunk. Austin's Protected tree is 19 inches of DIAMETER — about
    # 60 inches around — so a tree that is comfortably below the threshold in
    # Austin is comfortably above it here. Anyone porting the Austin rule would
    # have produced a permanent, plausible "no permit needed" for most San José
    # back yards.
    #
    # VOCABULARY DEFECT, worth naming because the user sees it. The prompt for
    # `trees_on_or_adjacent_site` in `FACT_PROMPTS` reads "Austin cares about
    # trunks 19 inches or more across" and is shown verbatim to a San José
    # homeowner, who will then measure against the wrong number in the wrong
    # unit for the wrong city. The prompts are jurisdiction-blind; that is a
    # real defect and it is not fixable from inside this file.
    #
    # There is also no tree document in either San José checklist — no analog
    # of Austin's `tree_survey_protection` — so a triggered tree permit here
    # promotes nothing into the packet. `requires_documents` is empty because
    # naming an id that does not exist would look like coverage.
    triggers.append(
        ReviewTrigger(
            key="tree",
            name="Tree removal permit (SJMC Ch. 13.32 / Ch. 13.28)",
            status=_tri(has_trees),
            reason=(
                "A permit is required to remove an ordinance-size tree on "
                "private property. Ordinance size is a single trunk of "
                f"{ORDINANCE_TREE_CIRCUMFERENCE_IN} inches or more in "
                f"CIRCUMFERENCE measured "
                f"{ORDINANCE_TREE_MEASURE_HEIGHT_FT:.1f} ft above the ground — "
                "or a multi-trunk tree whose trunks add up to that — which is "
                "roughly a 12-inch trunk, about 38 inches around with a tape. "
                "That is much smaller than most people expect, so 'it's "
                "probably not big enough' is usually wrong in San José. "
                "Heritage trees are separately designated and cannot be pruned "
                "or removed without the City Arborist; street trees are the "
                "city's under Ch. 13.28 even where they stand in front of your "
                "house. Measure before you assume, and note that a tree you "
                "intend to KEEP still belongs on the site plan, because "
                "trenching or paving inside its root zone is how a protected "
                "tree gets killed by a project that never proposed removing it."
            ),
            resolves_with=("trees_on_or_adjacent_site",),
        )
    )

    # ── 6. Historic Resources Inventory / Historic Preservation permit ───────
    #
    # THIS REVIEW CAN NEVER READ NO. See the (d) prong of the SFHP above for
    # the argument; it is the same missing fact and the same fix.
    #
    # And note what is NOT here: any use of `year_built`. Austin's historic
    # trigger is 45 rolling years, San Francisco's screen is 50, and San José
    # has neither. The trigger is a listing on the Historic Resources
    # Inventory, which is the product of survey work rather than of arithmetic.
    # A 1912 house that was never surveyed is not listed; a 1955 house that was
    # can be. Reading the year here would manufacture a determination out of a
    # fact that decides nothing in this city.
    #
    # CEQA is the one place age does come back, and it comes back CONDITIONALLY
    # on the SFHP: a discretionary approval pulls the project into CEQA, where
    # 50-plus years is the conventional screening age for a potential
    # historical resource. That is a CEQA screen, not a San José listing, and
    # it is described in the reason rather than computed — because computing it
    # would mean coupling this review's status to another review's status, and
    # the coupling is what someone would later mistake for an age rule.
    if in_hist is True:
        hist_status = YES
        hist_reason = (
            "The property is reported as historically designated. Pin down "
            "WHICH category before drawing, because they route differently: a "
            "City Landmark or a building inside a City Landmark District needs "
            "a Historic Preservation (HP) Permit under SJMC §13.48.210, "
            "reviewed against the Secretary of the Interior's Standards for "
            "Rehabilitation. Other Historic Resources Inventory categories can "
            "instead go through a Permit Adjustment under SJMC §20.100.500, "
            "which is available only for minor modification of architectural "
            "elements that does not change the character or use. Ordinary "
            "in-kind maintenance needs neither. Being on the Inventory in any "
            "category also fires the Single-Family House Permit prong above."
        )
    elif in_hist is False:
        hist_status = UNKNOWN
        hist_reason = (
            "You have told me the property is not in a historic DISTRICT, "
            "which closes two of the four Historic Resources Inventory "
            "categories — CLD (City Landmark District) and CNS (City "
            "Conservation Area). It does not close the two individual ones: "
            "CLS (City Landmark Site or Structure) and CCL (Candidate City "
            "Landmark) attach to a single building on an ordinary block with "
            "no district around it. Look the address up on the city's Historic "
            "Resources Inventory map, and on the California Historical "
            "Resources list for Santa Clara County. I cannot ask you this "
            "directly — there is no fact for individual listing — so this "
            "review stays open until you check. Note also that the year the "
            "house was built does NOT answer this in San José: there is no age "
            "threshold here, unlike some other cities. Age only re-enters "
            "through CEQA, and only if a discretionary approval such as a "
            "Single-Family House Permit is required, at which point 50-plus "
            "years is the conventional screening age for a potential "
            "historical resource."
        )
    else:
        hist_status = UNKNOWN
        hist_reason = (
            "Whether preservation touches this project turns on the Historic "
            "Resources Inventory, not on the age of the house — San José has "
            "no age threshold. Check the address on the Historic Resources "
            "Inventory map for all four categories: City Landmark, Candidate "
            "City Landmark, City Landmark District and City Conservation Area. "
            "A listing means an HP Permit under SJMC §13.48.210 or, for the "
            "lesser categories and minor work, a Permit Adjustment under SJMC "
            "§20.100.500 — and it fires the Single-Family House Permit prong."
        )
    triggers.append(
        ReviewTrigger(
            key="historic",
            name="Historic Resources Inventory / HP Permit (SJMC Ch. 13.48)",
            status=hist_status,
            reason=hist_reason,
            # Empty once `in_historic_district` has been answered EITHER way,
            # because no remaining fact key can move this. `unresolved_questions`
            # will therefore stop offering it, which is correct: this is a
            # lookup the user has to go do, not a question the chat can close.
            resolves_with=("in_historic_district",) if in_hist is None else (),
        )
    )

    # ── 7. Flood zone ────────────────────────────────────────────────────────
    #
    # The San José-specific content is that the answer is a LETTER, not a
    # boolean. Zones A, AE, AH and AO pull the flood-zone design requirements
    # in Bulletin #211; zones D and X are explicitly excluded. Every parcel is
    # in some zone, so "are you in a flood zone" is technically always yes and
    # is not the question the plan checker is asking.
    #
    # That gap has a consequence upstream that this file cannot fix and should
    # not hide: `conversation._BOOLEAN_SIGNALS` lists "flood zone" as a POSITIVE
    # phrase, so a San José homeowner who says "we're in flood zone X" — which
    # means they are exempt — has `in_or_near_floodplain = True` recorded
    # against them and gets sent down a flood-design path they do not need. The
    # fix is a fact that carries the zone letter; the reason below at least
    # tells the user to state the letter rather than the yes/no.
    triggers.append(
        ReviewTrigger(
            key="flood",
            name="Flood zone design requirements",
            status=_tri(in_flood),
            reason=(
                "San José keys this to the FEMA zone LETTER, not to a yes/no. "
                "Zones "
                + ", ".join(FLOOD_ZONES_REQUIRING_DESIGN)
                + " pull the flood-zone design requirements in Building "
                "Bulletin #211; zones D and X are excluded, and since every "
                "parcel sits in SOME zone, 'we're in a flood zone' is not by "
                "itself an answer. Look the address up on SJPermits.org and "
                "write the actual letter on the cover sheet — questions go to "
                "408-535-7803 or floodzoneinfo@sanjoseca.gov. Two things "
                "commonly surprise people: San José's mapped zones follow "
                "Coyote Creek, the Guadalupe River, Los Gatos Creek and the "
                "old Alviso baylands and reach blocks that look nothing like "
                "waterfront; and being in a mapped zone changes the finished "
                "floor elevation, which changes the stairs, which changes the "
                "plan — so it is a design input, not a piece of paperwork."
            ),
            resolves_with=("in_or_near_floodplain",),
        )
    )

    # ── 8. Geologic Hazard Clearance — Public Works ──────────────────────────
    #
    # PERMANENTLY UNKNOWN, ON PURPOSE, and the sharpest example in the package
    # of why the assumed unit count is dangerous.
    #
    # Public Works issues a Geologic Hazard Clearance, and it is needed BEFORE
    # a building permit. The triggers are map designations on SJPermits.org:
    #
    #   "geohazard" or "landslide"  -> clearance required, any project
    #   "liquefaction"              -> clearance required only when the project
    #                                  constructs two or more dwelling units
    #
    # There is no fact key for any of that. The nearest available fact is
    # `in_or_near_floodplain`, and reading it would be a textbook confidently-
    # wrong answer, so it is not read. Santa Clara Valley liquefaction follows
    # buried creek channels, alluvial fan margins and bay mud; the FEMA flood
    # map follows present-day surface hydrology. They overlap along Coyote
    # Creek and diverge everywhere else, and a determination that reads
    # authoritative and is backwards about ground stability is not a
    # determination anyone should ship.
    #
    # `resolves_with` is empty. That is the difference between "we do not know"
    # and "we could know if you answered X": the UI should show this as a
    # lookup the user has to go do. What the reason CAN do is tell them which
    # answer they are looking for, and the unit-count sentence below is the
    # reason `_stated()` exists — the second unit is what makes a liquefaction
    # mapping bite, and the builder's own assumed 1 must never be what closes
    # that question.
    geo_reason = (
        "Cannot be determined from anything this chat knows how to ask. Look "
        "your address up on SJPermits.org under 'Geohazards' and 'Seismic "
        "Hazards'; it answers yes, no, or 'landslide'. A geohazard or "
        "landslide designation requires a Geologic Hazard Clearance from the "
        "Director of Public Works BEFORE any grading or building permit "
        "issues, and the clearance can carry a geotechnical investigation and "
        "mitigation measures with it. Questions: 408-535-7802 or "
        "pwgeneralinfo@sanjoseca.gov. Do NOT infer this from a flood answer — "
        "liquefaction here follows buried creek channels and bay mud, the "
        "flood map follows present-day surface water, and the two agree in "
        "only a few places. "
    )
    if units_stated and units >= LIQUEFACTION_CLEARANCE_MIN_UNITS:
        geo_reason += (
            f"You have stated {units} dwelling units, which matters for the "
            "third designation: a LIQUEFACTION mapping requires a Geologic "
            f"Clearance once a project builds "
            f"{LIQUEFACTION_CLEARANCE_MIN_UNITS} or more units. At your count "
            "it applies, so check the liquefaction layer as well as the "
            "geohazard one."
        )
    elif units_stated:
        geo_reason += (
            f"At the {units} dwelling unit you have stated, a LIQUEFACTION "
            "mapping on its own would not require a clearance — that prong "
            f"starts at {LIQUEFACTION_CLEARANCE_MIN_UNITS} units. A geohazard "
            "or landslide designation still would."
        )
    else:
        geo_reason += (
            "One prong depends on a fact nobody has stated: a LIQUEFACTION "
            f"mapping requires a Geologic Clearance at "
            f"{LIQUEFACTION_CLEARANCE_MIN_UNITS} or more dwelling units. The "
            "unit count on file is this builder's own assumption, not "
            "something you told us, and an assumption is not an answer to a "
            "question about ground that can liquefy. Say how many units the "
            "lot will have when you are done."
        )
    triggers.append(
        ReviewTrigger(
            key="geologic_hazard",
            name="Geologic Hazard Clearance (Public Works)",
            status=UNKNOWN,
            reason=geo_reason,
            resolves_with=(),
            # Named for documentation, and it can never actually promote:
            # `required_document_ids` only reads TRIGGERED reviews and this one
            # is UNKNOWN by construction. Left here so that adding a
            # `in_geologic_hazard_zone` fact later wires the document up with
            # no further edit.
            requires_documents=("geotech_report",),
        )
    )

    # ── 9. Riparian corridor / Valley Water ──────────────────────────────────
    #
    # Two separate things behind one creek, and they do not have the same
    # scope, which is the part worth getting right:
    #
    #   The CITY's 100-foot riparian setback applies to lots of half an acre or
    #     more (SJMC §20.30.150 states it for ADUs; it is also the SFHP prong).
    #     On a standard 6,000-9,000 sq ft San José lot backing a creek, it does
    #     NOT apply — which is genuinely counter-intuitive and worth saying,
    #     because that homeowner has been told by neighbours that they cannot
    #     build.
    #   VALLEY WATER — the Santa Clara Valley Water District — owns creek
    #     easements and rights of way across the county and issues its OWN
    #     encroachment permit for work inside them. That is not the city's
    #     permit, it is not on the city's schedule, and lot size has nothing to
    #     do with it.
    #
    # So the status follows creek proximity, and the reason splits the answer.
    if near_creek is True:
        if lot_area is not None and float(lot_area) >= RIPARIAN_MIN_LOT_SQFT:
            rip_detail = (
                f"Your lot is {float(lot_area):,.0f} sq ft, at or over half an "
                f"acre, so the city's {RIPARIAN_BUFFER_FT}-foot riparian "
                "setback applies AND the Single-Family House Permit riparian "
                "prong fires. Both are live."
            )
        elif lot_area is not None:
            rip_detail = (
                f"Your lot is {float(lot_area):,.0f} sq ft, under the "
                f"{RIPARIAN_MIN_LOT_SQFT:,.0f} sq ft half-acre line, so the "
                f"city's {RIPARIAN_BUFFER_FT}-foot riparian setback does NOT "
                "apply to you and neither does the Single-Family House Permit "
                "riparian prong. That surprises people whose back fence is on "
                "the creek, and it is worth confirming with a planner rather "
                "than taking from a chat."
            )
        else:
            rip_detail = (
                f"Whether the city's {RIPARIAN_BUFFER_FT}-foot riparian "
                "setback applies depends on the lot area — it starts at half "
                f"an acre ({RIPARIAN_MIN_LOT_SQFT:,.0f} sq ft). Tell me the "
                "lot size and I can close that half."
            )
        rip_reason = (
            "There is a creek, stream or riparian corridor within reach. "
            + rip_detail
            + " Separately, and regardless of lot size: Valley Water (the "
            "Santa Clara Valley Water District) holds easements and rights of "
            "way along the county's creeks and issues its own encroachment "
            "permit for work inside them. Pull your title report and the "
            "parcel map and find out whether one crosses your back yard — "
            "that permit is on Valley Water's calendar, not the city's, and "
            "discovering it late is the expensive version. Construction near a "
            "creek also carries erosion and sediment control obligations "
            "during the work itself."
        )
    elif near_creek is False:
        rip_reason = (
            "No creek, stream or riparian corridor within reach, so neither "
            f"the city's {RIPARIAN_BUFFER_FT}-foot setback nor a Valley Water "
            "encroachment permit is in your path. Read that narrowly: San "
            "José has culverted and fenced watercourses that do not look like "
            "creeks from a back yard, and a storm drain easement is a "
            "different thing again. If there is any hard-surface channel or "
            "fenced strip behind the property, check the parcel map."
        )
    else:
        rip_reason = (
            "Turns on whether a creek, stream or riparian corridor is within "
            f"{RIPARIAN_BUFFER_FT} ft. Two different rules sit behind that "
            f"answer: the city's {RIPARIAN_BUFFER_FT}-foot riparian setback, "
            "which only applies to lots of half an acre or more and is also a "
            "Single-Family House Permit prong; and Valley Water's own "
            "encroachment permit for work inside a district easement or right "
            "of way, which applies at any lot size and is not on the city's "
            "schedule."
        )
    triggers.append(
        ReviewTrigger(
            key="riparian",
            name="Riparian corridor / Valley Water encroachment",
            status=_tri(near_creek),
            reason=rip_reason,
            resolves_with=tuple(
                k
                for k, v in (
                    ("within_100ft_of_creek", near_creek),
                    ("lot_area_sqft", lot_area),
                )
                if v is None
            ),
        )
    )

    # ── 10. Public Works — right of way ──────────────────────────────────────
    #
    # Driveway approach, sidewalk, curb and gutter are Public Works' and are a
    # separate permit from the building permit, on a separate schedule.
    #
    # The San José-specific content is the parking rule, and it runs the
    # OPPOSITE way from the other three cities in this package. San José still
    # requires REPLACEMENT PARKING when a garage is converted to something that
    # is not an ADU (SJMC Title 20 Ch. 20.90) — Austin abolished minimums
    # citywide in 2023, San Francisco in 2019, and New York City exempted
    # conversions and ADUs. San José is the only "yes" of the four, and
    # `app/agents/jurisdictions.py` carries it as a required per-jurisdiction
    # flag for exactly that reason. Convert the garage to an ADU and the
    # replacement requirement disappears under state law; convert it to a
    # family room and it does not. Same room, same wall, different answer.
    if row_work is True:
        row_reason = (
            "Driveway, sidewalk or curb work is in scope, which is a Public "
            "Works permit separate from the building permit and on its own "
            "schedule. Build the driveway approach to the city standard detail "
            "— a non-conforming approach is a redo at your cost, poured. "
            "Street trees in the planting strip are the City Arborist's under "
            "SJMC Ch. 13.28, not yours, so anything that touches one is a "
            "separate approval again."
        )
    elif row_work is False:
        row_reason = (
            "No driveway, sidewalk or curb work in the design scope, so Public "
            "Works' right-of-way permit is not in your path. Two things still "
            "reach the sidewalk on a project that never intended to: a "
            "construction dumpster or material drop in the parking lane needs "
            "its own encumbrance permit, and any damage to the existing "
            "sidewalk during the work is the abutting owner's to repair. "
            "Photograph the sidewalk before the first delivery."
        )
    else:
        row_reason = (
            "Turns on whether the scope reaches the driveway approach, the "
            "sidewalk or the curb. Right-of-way work is permitted by Public "
            "Works, separately from the building permit and on its own "
            "schedule. Worth settling early: if a garage is being converted, "
            "San José is the rare California city that still requires "
            "REPLACEMENT PARKING for a non-ADU conversion (SJMC Title 20 "
            "Ch. 20.90), and where that replacement space goes usually decides "
            "whether the driveway changes."
        )
    triggers.append(
        ReviewTrigger(
            key="public_works_row",
            name="Public Works right-of-way permit",
            status=_tri(row_work),
            reason=row_reason,
            resolves_with=("driveway_or_rowwork",) if row_work is None else (),
        )
    )

    # ── 11. Water service and sanitary sewer ─────────────────────────────────
    #
    # This is San José's closest thing to Austin Water and it is a different
    # animal, because San José does not have one water utility. Three retailers
    # split the city by geography: San Jose Water Company (investor-owned,
    # CPUC-regulated, most of the city), the San José Municipal Water System
    # (city-run, serving Evergreen, Alviso, Edenvale and North San José) and
    # Great Oaks Water Company (south San José). Which one you have is decided
    # by your address, not by your city, and a homeowner frequently does not
    # know — they pay a bill without reading the letterhead.
    #
    # That is not trivia. The Fire Bureau wants a hydrant flow letter from YOUR
    # water company, and the city's own ADU material says in bold that missing
    # that letter is a main reason permits are delayed. So the highest-value
    # sentence this builder can say to a San José homeowner is "find out who
    # your water company is today", and it is in the reason on every status.
    #
    # The SANITARY SEWER is the city's own (Environmental Services), flowing to
    # the San José-Santa Clara Regional Wastewater Facility.
    #
    # `on_septic_system` exists in `FACT_PROMPTS` and is deliberately NOT in
    # `resolves_with`. Inside the city limits San José is essentially fully
    # sewered — there are unsewered pockets on the eastern and southern
    # fringes, so unlike San Francisco this is not an absurd question, but it is
    # a near-certain "no" and spending one of three question slots on it would
    # crowd out the water-company question, which is the one that actually
    # delays permits. The prompt for it also names Austin Water, which is its
    # own reason not to put it in front of this user.
    if adds_plumbing is True or adds_bathroom is True or adds_kitchen is True:
        water_status = YES
        water_detail = (
            "New plumbing fixtures are in scope, so there is a fixture-count "
            "and capacity question for both the water service and the sanitary "
            "sewer lateral. "
        )
    elif adds_plumbing is False and adds_bathroom is False and adds_kitchen is False:
        water_status = NO
        water_detail = (
            "No new plumbing, bathroom or kitchen in scope, so there is no "
            "fixture-count change for the water service or the sewer lateral "
            "to absorb. "
        )
    else:
        water_status = UNKNOWN
        water_detail = (
            "Turns on whether plumbing fixtures are added — a bathroom, a "
            "kitchen, or a laundry. "
        )
    if on_septic is True:
        water_detail += (
            "You have said the property is on septic, which is unusual inside "
            "the city limits and changes the conversation entirely: an on-site "
            "system serving a new or enlarged dwelling is reviewed separately "
            "and may need to be replaced or abandoned in favour of a sewer "
            "connection. Raise it before you draw. "
        )
    triggers.append(
        ReviewTrigger(
            key="water_sewer",
            name="Water service and sanitary sewer",
            status=water_status,
            reason=(
                water_detail
                + "The part everyone gets wrong: San José is not served by one "
                "water utility. Three retailers split the city by address — "
                "San Jose Water Company (investor-owned, most of the city), "
                "the San José Municipal Water System (city-run: Evergreen, "
                "Alviso, Edenvale, North San José) and Great Oaks Water "
                "Company (south San José). Find out which one is yours TODAY, "
                "before anything is drawn, because the Fire Bureau wants a "
                f"letter from them confirming {HYDRANT_FLOW_GPM:,} gpm at "
                f"{HYDRANT_FLOW_PSI} psi at the nearest hydrant, submitted "
                "WITH the application, and waiting on that letter is one of "
                "the most common reasons a San José permit sits. The city's "
                "utility lookup or Valley Water's retailer finder will tell "
                "you by address. The sanitary sewer is separate and IS the "
                "city's — Environmental Services, discharging to the San "
                "José-Santa Clara Regional Wastewater Facility — and a new "
                "dwelling unit can need its own lateral rather than a tee into "
                "the existing one."
            ),
            resolves_with=tuple(
                k
                for k, v in (
                    ("adds_plumbing", adds_plumbing),
                    ("adds_bathroom", adds_bathroom),
                    ("adds_kitchen", adds_kitchen),
                )
                if v is None
            ),
            requires_documents=("water_flow_letter", "plumbing_plan", "mep_sheets"),
        )
    )

    # ── 12. Dwelling-unit count — SB 9 and ADU density ───────────────────────
    #
    # Reads `_stated()`, not `is not None`, for the reason at the top of this
    # file: the builder seeds `unit_count = 1` as ASSUMED, so a plain
    # `is None` test can never be true and this review would answer "one
    # dwelling unit, nothing to see" about a project nobody has described.
    #
    # What this review cannot do is tell an SB 9 duplex apart from an ADU, and
    # the difference is large: SB 9 is a second PRIMARY unit under Ordinance
    # 30706 with its own conformance checklist and, for a lot split, a
    # three-year owner-occupancy attestation; an ADU is a secondary unit that
    # sits OUTSIDE the density count entirely and comes with Form 312 instead.
    # `permit_type` is not visible from this signature, so the reason describes
    # both paths and says which fact would separate them.
    if not units_stated:
        density_status = UNKNOWN
        density_detail = (
            "The dwelling-unit count on file is this builder's own assumption "
            "rather than something you stated, and an assumed count cannot "
            "settle a density question. Tell me how many units the lot will "
            "have when the work is done. "
        )
    elif units > 1:
        density_status = YES
        density_detail = (
            f"You have stated {units} dwelling units on the lot when the work "
            "is done, so a density path applies. "
        )
    else:
        density_status = NO
        density_detail = (
            "You have stated a single dwelling unit on the lot, so no "
            "additional-density path applies. If that changes — an ADU, a "
            "junior ADU, an SB 9 second unit — it changes several answers "
            "above, including the liquefaction prong of the Geologic Hazard "
            "Clearance. "
        )
    triggers.append(
        ReviewTrigger(
            key="unit_density",
            name="Dwelling-unit count (SB 9 / ADU density)",
            status=density_status,
            reason=(
                density_detail
                + "Two different paths reach a second unit in San José and "
                "they are not interchangeable. SB 9 (San José Ordinance 30706, "
                "effective 2022-01-01) allows a second PRIMARY unit "
                "ministerially on lots zoned R-1-1, R-1-2, R-1-5, R-1-8, "
                "R-1-RR or PD, subject to the SB 9 Duplex Project Zoning "
                "Conformance Checklist; San José limits SB 9 units to a 0.45 "
                "ratio per lot or 800 sq ft per unit, whichever is greater, at "
                f"up to {SFHP_MAX_STORIES} storeys and "
                f"{SFHP_MAX_HEIGHT_FT} ft, and an urban lot split adds a "
                "three-year owner-occupancy attestation and a 1,200 sq ft "
                "minimum for each resulting lot. An ADU is the other path: it "
                "sits outside the density count, follows SJMC §20.30.150 for "
                "size, height and setbacks, and carries the Form 312 Property "
                "Owner Declaration plus a Form 302 address assignment where "
                "the unit gets its own address. State ADU law also bars the "
                "city from applying a floor-area or lot-coverage standard that "
                "would prevent an 800 sq ft ADU, which is why the envelope "
                "arithmetic below can be conservative for an ADU project — it "
                "counts the new floor area against the ratio, and the city may "
                "not. Say which path you are on; this builder is not told."
            ),
            resolves_with=() if units_stated else ("unit_count",),
            requires_documents=(
                "property_owner_declaration",
                "address_assignment_request",
            ),
        )
    )

    return tuple(triggers)


# ── Zoning envelope ──────────────────────────────────────────────────────────
#
# THE FIRST POPULATED TABLE THAT IS NOT AUSTIN'S. Read all four notes before
# changing a number.
#
# far_by_units = {1: 0.45, 2: 0.45}
# ---------------------------------
# 0.45 is real, published, and the number the Planning counter applies — but it
# is a REVIEW THRESHOLD, not a prohibition, and the distinction has to survive
# into whatever prose is built on it. Crossing 0.45 does not make a house
# illegal; it makes it a discretionary Single-Family House Permit, with a
# calendar and a fee and the chance of conditions. `EnvelopeCheck` has only
# "passes / fails", so the check below will print "over" for a house that is
# perfectly buildable. The `basis` string is written to be read alongside it.
#
# Two units carries the same 0.45 for a different reason and from a different
# source: San José's SB 9 ordinance limits the units to a 0.45 ratio per lot
# OR 800 sq ft per unit, whichever is greater. Two independent rules landing on
# the same ratio is a coincidence worth knowing about, because it means a
# future change to one of them will silently leave this table half right.
#
# `max_units = 2` and NOT 3. R-1 is a single-family district; SB 9 adds a
# second primary unit ministerially; at three or more primary units the lot is
# R-2, R-M or a PD with its own row in Table 20-60 that this ruleset does not
# carry. ADUs are additional to the density count rather than part of it, so an
# ADU project can exceed the district's unit number without exceeding its
# density — which is exactly the case `max_units` is not able to express, and
# the reason the `unit_density` review says so in words.
#
# building_coverage = 0.40
# ------------------------
# R-1-8 maximum lot coverage, SJMC Title 20 Ch. 20.30 (Table 20-60, §20.30.200),
# and the number the addition checklist and `chunks_addition.json` both carry.
#
# CONFLICT IN THIS REPO, recorded rather than silently resolved:
# `backend/data/embeddings/san_jose/chunks_decks.json` states "R-1-8 maximum 45
# percent, R-1-5 maximum 50 percent" for the same districts, citing the same
# chapter. Three sources say 40% (the addition checklist header, the addition
# embedding, and the current code text) and one says 45%. 0.40 is used here as
# the more conservative and better-corroborated figure. The decks chunk should
# be corrected or its source re-read; that is a separate change to a file this
# task does not touch, and leaving the disagreement undocumented is how it
# survives another six months.
#
# Note also that this is a PER-DISTRICT number and no fact key carries the
# district. R-1-5 and R-1-1 differ. The `planning_zoning` review says the
# district is assumed; anything built on this constant inherits that assumption.
#
# impervious_cover = None — AND IT BREAKS THE ARITHMETIC. READ THIS.
# ------------------------------------------------------------------
# San José has NO lot-wide percentage impervious-cover cap for residential
# property. This is not "a number we have not found": the concept does not
# exist here in that form. What San José has instead is threshold-based —
# 10,000 sq ft of impervious surface created, replaced, altered or
# reconfigured fires the Single-Family House Permit prong and the C.3
# stormwater treatment requirement, and Council Policy 6-29 asks small and
# single-family projects for site-design measures below that. SJMC §20.30.440
# limits paving in the FRONT SETBACK, which is a share of the front yard and
# not of the lot. None of those is expressible as `impervious_cover`.
#
# Setting a number anyway would import a limit San José does not have. Austin's
# 45% is the tempting one and it is measurably wrong here: an ordinary San José
# lot with a house, a driveway, a patio and a detached ADU runs well past 45%
# hard surface as a matter of course, so Austin's cap would fail compliant San
# José projects with a confident, plausible-looking number.
#
# BUT `compute_envelope` DOES NOT HANDLE THIS NONE. Both coverage checks read
#
#     limit = lot_area_sqft * (rules.impervious_cover or 0.0)
#
# so a None becomes a LIMIT OF ZERO, and a project that states its impervious
# area gets told "Impervious cover: 5,213 / 0 sq ft — over by 5,213". That is
# precisely the failure `envelope.py`'s own docstring describes fixing for FAR:
# "both cities then reported 'Gross floor area 1,830 / 0 sq ft — over', telling
# a homeowner they had exceeded a limit of zero in a city where we do not know
# the limit at all... A confidently wrong rejection is worse than no answer."
# The fix was applied to `far_by_units` — via the early return when the table is
# empty — and NOT to `building_coverage` or `impervious_cover`.
#
# New York City and San Francisco never reach that code, because their empty
# FAR tables return before it. San José is the first jurisdiction with a real
# FAR table AND a genuinely absent impervious cap, so it is the first to hit
# it. `matrix/san_jose.json` pins the ADU variant at `envelope_clears: true` —
# a project that clears every San José limit that actually exists — and that
# expectation FAILS today for this reason. The failure is the report, not a
# scenario to bend. What it needs is a check that is SKIPPED, or carried as
# `passes=None` with an explanatory note, when the rule for it is None.
#
# min_gfa_allowance_sqft = None
# -----------------------------
# San José does have a floor of exactly this shape — SB 9's "0.45 ratio per lot
# or 800 sq ft per unit, whichever is greater" — and it still cannot go here,
# for two reasons. The field is a TOTAL and San José's floor is PER UNIT, so
# 800 would be the wrong number for the two-unit case this table exists to
# describe. And the field is unreachable anyway: `compute_envelope` applies it
# only inside `if applies_f:`, which is `jurisdiction == "austin" and ...`, so
# no non-Austin city can ever read it. Both facts are worth recording; only one
# of them is this module's to fix.
#
# fire_review_sqft_threshold = 3,600
# ----------------------------------
# Real and San José's own: SJMC Ch. 17.12, the whole-house NFPA 13D trigger.
# It happens to equal Austin's Fire review threshold, which those two cities
# arrived at independently and for different purposes. Also currently unread —
# `compute_envelope` warns off its own module constant rather than off this
# field — so San José gets a correct-looking warning by coincidence rather than
# by wiring. Recorded because it is the right number, and flagged because a
# coincidence is not a mechanism.

SAN_JOSE_ENVELOPE = EnvelopeRules(
    basis=(
        "Single-Family House Permit threshold (FAR 0.45) and R-1 lot coverage "
        "— a discretionary-review line, not a hard cap"
    ),
    citation=(
        "City of San José Single-Family House Permit (FAR 0.45, 30 ft / 2 "
        "storeys, riparian within 100 ft on a lot of half an acre or more, "
        "Historic Resources Inventory listing, 10,000 sq ft of impervious "
        "surface created or replaced); SJMC Title 20 Ch. 20.30 Table 20-60 "
        "(§20.30.200) for R-1-8 lot coverage; SJMC Ch. 17.12 for the 3,600 sq "
        "ft whole-house sprinkler trigger; SB 9 per San José Ordinance 30706. "
        "District assumed R-1-8 — no fact key carries the zoning district."
    ),
    far_by_units={1: SFHP_FAR_THRESHOLD, 2: SFHP_FAR_THRESHOLD},
    building_coverage=R1_8_LOT_COVERAGE,
    impervious_cover=None,
    min_gfa_allowance_sqft=None,
    fire_review_sqft_threshold=WHOLE_HOUSE_SPRINKLER_SQFT,
    max_units=2,
)


# ── Registration ─────────────────────────────────────────────────────────────

register_envelope("san_jose", SAN_JOSE_ENVELOPE)
register_triggers("san_jose", evaluate_san_jose_triggers)

# The addition family only. San José's review prose IS scope-neutral ("Every
# residential building permit is checked against the Title 20 residential
# standards"), so a remodel would not be told anything false here — but the
# queue still runs tree, riparian and geologic hazard, and none of those has
# been exercised against a no-added-area job in the conversation matrix.
# Untested is not the same as wrong, and it is also not the same as ready.
register_permit_types(
    "san_jose",
    (
        "addition",
        "adu",
        "garage_conversion",
        "jadu",
        # Kitchen and bathroom remodels share one checklist, the way Austin's
        # interior remodel does. What differs is the code family underneath —
        # CEC, Title 24 Part 6 and CALGreen, none of which Austin adopts, and
        # all of which have article numbers close enough to the NEC to make a
        # copied citation read as correct.
        "bathroom_remodel",
        "kitchen_remodel",
        # Decks. The most detail-heavy of San José's types and the one whose
        # numbers differ most from the others: California amends the guard
        # height to 42 inches where the IRC says 36, and the WUI provisions
        # have no Austin or New York analog at all.
        "decks",
        # Electrical service / panel upgrade and solar / storage. Both sit on
        # California's CEC, with two provisions that have no analog in the
        # other three cities: the CEC 230.85 outdoor emergency disconnect and
        # the surge protective device on a service replacement.
        "electrical_panel_upgrade",
        "solar_storage",
    ),
)
