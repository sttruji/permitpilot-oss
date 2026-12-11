"""
Which of Austin's eleven residential reviews does this project trigger?

One Austin residential application fans out to as many as eleven parallel
reviews. Each is a separate rejection surface, and the applicant usually
discovers which ones apply *after* submitting. Answering it up front is the
single most useful thing the builder does before a line is drawn, because the
answer changes what has to be in the packet — a Historic trigger is not an
extra form, it is a different submittal.

Source: `docs/research/austin_permits.md` §2, from the Residential Plan Review
page and the discipline list on the intake forms.

Design note — the three-valued return. Every trigger answers YES, NO, or
UNKNOWN, and UNKNOWN is a first-class result rather than a defaulted NO. Most
of these depend on facts about the *parcel* (floodplain, creek proximity, year
built, WUI) that the applicant frequently does not have to hand. Reporting
"Floodplain review: not triggered" when nobody has checked the flood map is how
a builder produces a confident, wrong, and expensive answer. So the UI shows
unknowns as questions to resolve, not as clear.

Austin lived in `app/builder/triggers.py` until 2026-09-24, because it was the
first city and there was nothing to be consistent with yet. Its review rules
now sit beside the other three. What stayed behind in `triggers.py` is the
machinery every city shares: `ReviewTrigger`, the YES/NO/UNKNOWN vocabulary,
and the dispatch that picks a city's evaluator.

One half of Austin is still elsewhere. `register_envelope("austin", ...)` and
the Subchapter F / HOME constants remain in `app/builder/envelope.py`, because
Subchapter F is not a separable data table — `compute_envelope` branches on
`jurisdiction == "austin"` inline, and lifting the constants out without
untangling those branches would leave the numbers here and the logic there.
"""

from __future__ import annotations

from datetime import date
from typing import Optional

from ..facts import FactSheet
from ..jurisdictions import (
    register_intake_note,
    register_permit_types,
    register_triggers,
)
from ..triggers import NO, UNKNOWN, YES, ReviewTrigger, structure_age_years

# ── Trigger thresholds ───────────────────────────────────────────────────────

#: Austin routes to Historic Preservation when the structure is this old or
#: older. Much of the urban core clears it, which makes it the highest-frequency
#: surprise in an Austin residential packet.
HISTORIC_REVIEW_AGE_YEARS = 45

#: Fire review threshold on total conditioned area.
FIRE_REVIEW_SQFT_THRESHOLD = 3_600.0

#: Erosion Hazard Zone reaches this far from a creek or stream centerline.
EROSION_HAZARD_ZONE_FT = 100

#: Floodplain review reaches this far beyond the 100-year floodplain boundary.
FLOODPLAIN_BUFFER_FT = 100

#: Grading review triggers when a storm inlet is within this distance of a
#: proposed driveway cut.
STORM_INLET_PROXIMITY_FT = 10


#: Scopes this module can describe. `register_permit_types` at the bottom is
#: the other half of the same statement, and `test_austin_scope_wording` keeps
#: the two from drifting apart.
INTERIOR_REMODEL_TYPES = frozenset({"bathroom_remodel", "kitchen_remodel"})

#: Scopes whose permit is an ELECTRICAL permit rather than a building permit.
#:
#: Austin issues these through Austin Energy's side of the house — an
#: Auxiliary Power EP for solar and storage, an 'Upgrade' or 'Repair' EP for
#: service work. Standard rooftop PV takes no building permit at all, which is
#: why treating either of these as a building scope produces a packet of
#: sheets nobody asked for.
ELECTRICAL_PERMIT_TYPES = frozenset({"electrical_panel_upgrade", "solar_storage"})


def _scope(wording: dict[str, str], permit_type: Optional[str], review: str) -> str:
    """
    The wording for THIS scope, or a loud failure.

    These lookups used to be `if garage_conversion / elif adu / else`, and the
    `else` branch held the ADDITION's wording. That is fine while Austin offers
    exactly three scopes and one of them is an addition; it is a wrong-answer
    path the moment a fourth is registered, because an interior remodel would
    have introduced itself as a project that "changes gross floor area" and
    Zoning would have demanded a site plan for a kitchen. The same shape has
    shipped here before under a guard named for the city it leaked out of.

    Raising beats defaulting: an unregistered scope is a bug in this file, and
    a missing key that reads as an addition is the bug being invisible.
    """
    try:
        return wording[permit_type]  # type: ignore[index]
    except KeyError:
        raise KeyError(
            f"Austin {review} review has no wording for permit type "
            f"{permit_type!r}. Add it to the map in rules/austin.py rather "
            f"than letting it inherit another scope's description."
        ) from None


def _tri(value: Optional[bool]) -> str:
    if value is None:
        return UNKNOWN
    return YES if value else NO


def evaluate_austin_triggers(
    facts: FactSheet,
    *,
    today: Optional[date] = None,
    permit_type: Optional[str] = None,
) -> tuple[ReviewTrigger, ...]:
    """
    Evaluate all eleven AUSTIN reviews against what is currently known.

    Reads FactSheet rather than a pile of keyword arguments so the caller can
    hand it a half-filled project and get back a mix of answers and questions —
    which is exactly the state a project is in during a chat.
    """
    g = facts.get

    # `permit_type=None` is the historical default: every caller that omits it
    # means a general Austin project, which is the addition case, and that is
    # what the old `else` branch gave them. Normalised once here so the scope
    # maps below can stay exhaustive without three copies of the same
    # fallback. An UNRECOGNISED string still raises — that is the property
    # worth keeping, and the reason this is a normalisation rather than a
    # `.get(permit_type, addition_wording)`.
    scope = permit_type or "addition"

    triggers: list[ReviewTrigger] = []

    # 1 — Zoning. Triggered by a change to the envelope or the use, which is
    #     every scope EXCEPT an interior remodel that stays inside the walls,
    #     and the electrical scopes, which mostly add nothing to the lot.
    if scope == "electrical_panel_upgrade":
        triggers.append(
            ReviewTrigger(
                key="zoning",
                name="Zoning (LDC Ch. 25-2)",
                status=NO,
                reason=(
                    "Replacing or upgrading electrical service changes no "
                    "floor area, building coverage or impervious cover. The "
                    "review that matters on this permit type is Austin "
                    "Energy's, not Zoning's."
                ),
            )
        )
    elif scope == "solar_storage":
        # A rack on an existing roof adds nothing to the lot. A ground-mount
        # array is a structure in the yard with setbacks and cover of its own.
        ground = g("is_ground_mount_or_bipv")
        triggers.append(
            ReviewTrigger(
                key="zoning",
                name="Zoning (LDC Ch. 25-2)",
                status=_tri(ground),
                reason=(
                    "Panels racked on an existing roof add no floor area, "
                    "coverage or impervious cover. A ground-mounted array is "
                    "a structure in the yard, so setbacks and cover are a "
                    "zoning question again."
                ),
                resolves_with=("is_ground_mount_or_bipv",),
                requires_documents=("site_plan_service_location",),
            )
        )
    elif scope in INTERIOR_REMODEL_TYPES:
        # Nothing about a kitchen or bathroom remodel moves FAR, building
        # coverage or impervious cover, so there is no zoning case to answer
        # and no site plan to draw — unless the work reaches the envelope, at
        # which point it stops being an interior remodel. Asserting YES here
        # would have demanded a site plot plan and zoning tabulations for a
        # project that replaces cabinets.
        envelope_change = g("exterior_envelope_change")
        triggers.append(
            ReviewTrigger(
                key="zoning",
                name="Zoning (LDC Ch. 25-2)",
                status=_tri(envelope_change),
                reason=(
                    "An interior remodel that stays within the existing "
                    "exterior walls changes no floor area, building coverage "
                    "or impervious cover, so Zoning has nothing to recompute. "
                    "Moving or enlarging an exterior wall, window or door "
                    "opening changes that and takes the project out of the "
                    "interior-remodel scope."
                ),
                resolves_with=("exterior_envelope_change",),
                requires_documents=("site_plot_plan", "zoning_tabulations"),
            )
        )
    else:
        triggers.append(
            ReviewTrigger(
                key="zoning",
                name="Zoning (LDC Ch. 25-2)",
                status=YES,
                reason=_scope(
                    {
                        "addition": (
                            "The addition changes gross floor area, so Zoning "
                            "recomputes FAR, building coverage and impervious "
                            "cover from the site plan."
                        ),
                        "adu": (
                            "An ADU changes dwelling-unit count and floor area, "
                            "so Zoning checks the site plan, FAR, building "
                            "coverage and impervious cover."
                        ),
                        "garage_conversion": (
                            "Garage-conversion review checks the proposed "
                            "residential use and the existing site, setbacks "
                            "and impervious cover shown on the plot plan."
                        ),
                        "decks": (
                            "A deck or pool is new impervious cover in the "
                            "yard, so Zoning checks setbacks, easements and "
                            "the impervious-cover total against the plot plan "
                            "— which is why Austin wants distances to every "
                            "property line and structure on it."
                        ),
                    },
                    scope,
                    "Zoning",
                ),
                requires_documents=("site_plot_plan", "zoning_tabulations"),
            )
        )

    # 2 — Technical building code. Always, but a remodel is reviewed against a
    #     different set of sheets than a scope that builds new structure. A
    #     kitchen remodel has no foundation plan and no wind bracing, and
    #     naming documents that its checklist does not contain would put
    #     requirements in the handoff that nobody can satisfy.
    if scope == "electrical_panel_upgrade":
        # The 2023 NEC, and specifically NOT the California Electrical Code.
        # Article numbering overlaps, which is exactly what makes it worth
        # naming: San Jose's CEC 230.85 outdoor-disconnect posture is a
        # different amendment, and a set written to it draws corrections here.
        triggers.append(
            ReviewTrigger(
                key="building_code",
                name="Electrical code (2023 NEC as amended)",
                status=YES,
                reason=(
                    "Service and panel work is reviewed against the 2023 NEC "
                    "as Austin adopts it — load calculation, panel schedule "
                    "and the single-line diagram. Service equipment also has "
                    "to be approved by Austin Energy Distribution Metering "
                    "Operations BEFORE it is bought or installed, which is a "
                    "sequencing trap rather than a document."
                ),
                requires_documents=(
                    "single_line_diagram",
                    "load_calculation",
                    "panel_schedule",
                    "equipment_spec_sheets",
                ),
            )
        )
    elif scope == "solar_storage":
        # The routing fork that decides whether there is a building permit at
        # all. Standard rooftop PV is an Auxiliary Power EP and nothing else.
        needs_building_permit = None
        ground = g("is_ground_mount_or_bipv")
        inside = g("inside_city_limits")
        if ground is False or inside is False:
            needs_building_permit = False
        elif ground is True and inside is True:
            needs_building_permit = True
        triggers.append(
            ReviewTrigger(
                key="building_code",
                name="Residential Plan Review (building permit)",
                status=_tri(needs_building_permit),
                reason=(
                    "Standard rooftop PV takes an Auxiliary Power Electrical "
                    "Permit and NO building permit. Ground-mount or "
                    "roof-integrated PV inside city limits takes a full "
                    "Residential Plan Review with engineer-stamped plans and "
                    "a City inspection; the same array in the ETJ goes back "
                    "to the Aux Power EP route. Both answers are needed "
                    "before this is settled."
                ),
                resolves_with=("is_ground_mount_or_bipv", "inside_city_limits"),
                requires_documents=("building_permit_plan_set",),
            )
        )
    elif scope in INTERIOR_REMODEL_TYPES:
        code_reason = (
            "Interior work still meets the I-Codes adopted by City Code "
            "Ch. 25-12 on 2025-07-10. For a kitchen or bathroom the live "
            "sections are the 2023 NEC receptacle spacing and AFCI/GFCI rules, "
            "fixture clearances, and mechanical ventilation. BCM 4.4.0 also "
            "wants both existing and proposed plans whenever walls, windows, "
            "doors or fixtures move."
        )
        code_documents = (
            "floor_plan_proposed",
            "floor_plan_existing_conditions",
            "scope_of_work",
            # Not a review discipline — Austin's eleven are unchanged — but the
            # application's "Trade Permits Required" field is the single most
            # cited interior-remodel delay in the research: undeclared trade
            # scope means the trade permits do not issue alongside the express
            # building permit.
            "trade_permit_declaration",
        )
    elif scope == "decks":
        # Austin adopts the 2024 ISPSC, which San Jose does not — the pool
        # provisions are a separate code, not a chapter of the IRC. Egress and
        # energy are not the live sections here; structure and the safety
        # barrier are.
        code_reason = (
            "Framing, footings and guards under the I-Codes adopted by City "
            "Code Ch. 25-12, and — where a pool or spa is in scope — the 2024 "
            "ISPSC that Austin adopts for pool structure, depth markings and "
            "the safety barrier."
        )
        code_documents = (
            "deck_framing_foundation",
            "elevations",
        )
    else:
        code_reason = (
            "Structural, egress and energy compliance under the I-Codes "
            "adopted by City Code Ch. 25-12 on 2025-07-10."
        )
        code_documents = (
            "floor_plan_proposed",
            "floor_plan_existing_conditions",
            "foundation_plan",
            "framing_wind_bracing",
            "energy_compliance_iecc",
        )
    if scope not in ELECTRICAL_PERMIT_TYPES:
        # The electrical scopes appended their own above — the NEC rather than
        # the IRC for a panel, and a fork that may mean no building permit at
        # all for rooftop PV. Guarded rather than chained onto the `else` so
        # that adding a scope cannot produce two `building_code` triggers, one
        # of which the UI would silently drop.
        triggers.append(
            ReviewTrigger(
                key="building_code",
                name="Technical building code (2024 IRC as amended)",
                status=YES,
                reason=code_reason,
                requires_documents=code_documents,
            )
        )

    # 3 — Tree ordinance. Any tree ≥19" on or adjacent to the site.
    has_trees = g("trees_on_or_adjacent_site")
    triggers.append(
        ReviewTrigger(
            key="tree",
            name="Tree ordinance (§25-8-621 / §25-8-641)",
            status=_tri(has_trees),
            reason=(
                'Trees 19" diameter and up are Protected; 24" and up of live oak, '
                'Texas ash or pecan are Heritage and removal is barred except '
                "under §25-8-641. Diameter is measured 4.5 ft above grade."
            ),
            resolves_with=("trees_on_or_adjacent_site",),
            requires_documents=("tree_survey_protection",),
        )
    )

    # 4 — Fire. >3,600 sq ft total, WUI, or hazardous pipeline proximity.
    total_sqft = g("total_gfa_sqft")
    in_wui = g("in_wildland_urban_interface")
    near_pipeline = g("near_hazardous_pipeline")
    fire_reasons: list[str] = []
    fire_status = NO
    if total_sqft is not None and float(total_sqft) > FIRE_REVIEW_SQFT_THRESHOLD:
        fire_status = YES
        fire_reasons.append(
            f"{float(total_sqft):,.0f} sq ft total exceeds the "
            f"{FIRE_REVIEW_SQFT_THRESHOLD:,.0f} sq ft threshold"
        )
    if in_wui:
        fire_status = YES
        fire_reasons.append("the site is in the Wildland-Urban Interface")
    if near_pipeline:
        fire_status = YES
        fire_reasons.append("the site is near a hazardous pipeline")
    if fire_status == NO and (
        total_sqft is None or in_wui is None or near_pipeline is None
    ):
        fire_status = UNKNOWN
        fire_reasons.append(
            "square footage, WUI status or pipeline proximity is still unknown"
        )
    triggers.append(
        ReviewTrigger(
            key="fire",
            name="Fire prevention",
            status=fire_status,
            reason=(
                "Triggered by "
                + (
                    "; ".join(fire_reasons)
                    if fire_reasons
                    else "structures over 3,600 sq ft, WUI location, or pipeline proximity"
                )
                + "."
            ),
            resolves_with=(
                "total_gfa_sqft",
                "in_wildland_urban_interface",
                "near_hazardous_pipeline",
            ),
        )
    )

    # 5 — Floodplain.
    in_flood = g("in_or_near_floodplain")
    triggers.append(
        ReviewTrigger(
            key="floodplain",
            name="Floodplain",
            status=_tri(in_flood),
            reason=(
                f"Triggered inside the 100-year floodplain or within "
                f"{FLOODPLAIN_BUFFER_FT} ft of it. Determine this from city "
                "mapping — many affected lots do not look like waterfront."
            ),
            resolves_with=("in_or_near_floodplain",),
            requires_documents=("floodplain_erosion_documentation",),
        )
    )

    # 6 — Austin Energy. Scope-specific wording keeps a conversion from being
    #     described as an addition in the handoff.
    if scope in INTERIOR_REMODEL_TYPES:
        # A remodel inside an existing conditioned footprint adds no
        # conditioned area and no metered address, so the service-planning
        # path is not automatic the way it is for the three growth scopes.
        # New circuits are a trade-permit matter, reviewed below.
        triggers.append(
            ReviewTrigger(
                key="austin_energy",
                name="Austin Energy (BSPA / ESPA)",
                status=NO,
                reason=(
                    "An interior remodel adds no conditioned area and no new "
                    "metered address, so there is no service-planning "
                    "application to file. New or moved circuits are handled "
                    "under the electrical trade permit instead."
                ),
            )
        )
    elif scope == "electrical_panel_upgrade":
        # ESPA is the whole point of this permit type. Austin Energy's
        # signature certifies they can supply the requested load — but it is
        # required for UTILITY-side work ('Upgrade' EP); a customer-side
        # panel swap is a 'Repair' EP and does not take one.
        utility_side = g("utility_side_work")
        triggers.append(
            ReviewTrigger(
                key="austin_energy",
                name="Austin Energy (ESPA)",
                status=_tri(utility_side),
                reason=(
                    "Work on the utility side of the meter is an 'Upgrade' "
                    "EP and takes an Electric Service Planning Application, "
                    "which Austin Energy signs to certify they can supply the "
                    "load and voltage you are asking for. A panel swap on the "
                    "customer side is a 'Repair' EP and does not."
                ),
                resolves_with=("utility_side_work",),
                requires_documents=("espa",),
            )
        )
    elif scope == "solar_storage":
        # The only unconditional YES in this function, and correctly so: the
        # manual requires a DGPA for every Auxiliary Power EP and an
        # Interconnection Agreement for ALL residential DG.
        triggers.append(
            ReviewTrigger(
                key="austin_energy",
                name="Austin Energy (DGPA / Interconnection)",
                status=YES,
                reason=(
                    "Every solar, storage or grid-parallel generator project "
                    "in Austin Energy territory takes an Auxiliary Power "
                    "Electrical Permit, and every one of those takes a "
                    "Distributed Generation Planning Application. An "
                    "Interconnection Agreement is required for ALL "
                    "residential DG — there is no small-system exemption."
                ),
                requires_documents=(
                    "dgpa",
                    "interconnection_agreement",
                    "wire_diagram",
                ),
            )
        )
    elif scope == "decks":
        # An uncovered deck is unconditioned and carries no load worth
        # planning service around. Pool equipment is the opposite — a pump
        # motor, panel and bonded lighting is real added demand — and Austin
        # issues ONE permit for both, so the answer is the pool question
        # rather than the scope.
        pool = g("pool_in_scope")
        triggers.append(
            ReviewTrigger(
                key="austin_energy",
                name="Austin Energy (BSPA / ESPA)",
                status=_tri(pool),
                reason=(
                    "An uncovered deck on its own adds no conditioned load "
                    "and no metered address. Pool equipment does — pump "
                    "motor, panel and bonded lighting — so a pool takes the "
                    "service-planning path and a bare deck does not."
                ),
                resolves_with=("pool_in_scope",),
                requires_documents=("austin_energy_bspa",),
            )
        )
    else:
        triggers.append(
            ReviewTrigger(
                key="austin_energy",
                name="Austin Energy (BSPA / ESPA)",
                status=YES,
                reason=_scope(
                    {
                        "addition": (
                            "The addition modifies the exterior and adds "
                            "conditioned load, so Austin Energy reviews the "
                            "Building and Electric Service Planning "
                            "Applications before permit issuance."
                        ),
                        "adu": (
                            "An ADU adds conditioned load and may add a metered "
                            "address, so Austin Energy reviews the Building and "
                            "Electric Service Planning Applications before "
                            "permit issuance."
                        ),
                        "garage_conversion": (
                            "Converting garage area to conditioned space adds "
                            "electrical and HVAC load. Austin Energy reviews "
                            "service planning through BSPA / ESPA, and the "
                            "service path must be settled before permit "
                            "issuance."
                        ),
                    },
                    scope,
                    "Austin Energy",
                ),
                requires_documents=("austin_energy_service_application",),
            )
        )

    # 7 — Austin Water. Additions always take the tap path; a garage conversion
    #     does so when it adds plumbing, or takes OSSF review on septic.
    #     An interior remodel reads the same way: no dwelling area is added, so
    #     tap review turns on whether fixtures are actually being added rather
    #     than on the scope itself. Relocating a sink within a kitchen is a
    #     plumbing trade permit, not a capacity question.
    #     A deck or pool reads the same way and for a sharper reason: Austin
    #     wants the septic location drawn on the plot plan, because you cannot
    #     build a deck over a drain field. Tap capacity is not the question;
    #     OSSF is. The electrical scopes have neither question.
    on_septic = g("on_septic_system")
    if scope in ELECTRICAL_PERMIT_TYPES:
        # No fixtures, no tap, no drain field question. The one wrinkle worth
        # naming is a trench for a service lateral, and that is a grading and
        # right-of-way matter rather than an Austin Water one.
        triggers.append(
            ReviewTrigger(
                key="austin_water",
                name="Austin Water (tap / OSSF)",
                status=NO,
                reason=(
                    "Electrical work adds no plumbing fixtures and no water "
                    "demand, so there is no tap review. A trench for a "
                    "service lateral is a grading and right-of-way question, "
                    "not a water one."
                ),
            )
        )
    elif (
        scope == "garage_conversion"
        or scope == "decks"
        or scope in INTERIOR_REMODEL_TYPES
    ):
        plumbing_signals = (
            g("adds_plumbing"),
            g("adds_bathroom"),
            g("adds_kitchen"),
        )
        new_plumbing: Optional[bool]
        if any(signal is True for signal in plumbing_signals):
            new_plumbing = True
        elif all(signal is False for signal in plumbing_signals):
            new_plumbing = False
        else:
            new_plumbing = None

        if new_plumbing is True or on_septic is True:
            water_status = YES
        elif new_plumbing is False and on_septic is False:
            water_status = NO
        else:
            water_status = UNKNOWN
        scope_noun = {
            "decks": "project",
            "garage_conversion": "conversion",
        }.get(scope, "remodel")
        water_reason = (
            f"The {scope_noun} adds plumbing fixtures, so Austin Water reviews "
            "tap capacity. "
            if new_plumbing is True
            else "Austin Water applicability depends on new plumbing and septic status. "
        )
        if on_septic is True:
            water_reason += "The site is on septic, so OSSF review also applies."
        elif on_septic is None:
            water_reason += "OSSF review also applies if the site is on septic."
        else:
            water_reason += "The site is on city sewer, so OSSF review does not apply."
        water_resolves = tuple(
            key
            for key, value in (
                ("adds_plumbing", new_plumbing),
                ("on_septic_system", on_septic),
            )
            if value is None
        )
    else:
        water_status = YES
        water_reason = (
            "Tap review runs on this added dwelling area. "
            + (
                "The site is on septic, so On-Site Sewage Facility review applies as well."
                if on_septic
                else "On-Site Sewage Facility review applies additionally if the site is on septic."
            )
            + " A revised plot plan must be re-stamped by Austin Water before the building permit proceeds."
        )
        water_resolves = () if on_septic is not None else ("on_septic_system",)
    # The electrical scopes appended their own austin_water above. Guarded the
    # same way as the building code review, and for the same reason: two
    # triggers under one key is a silent drop, not an error.
    if scope not in ELECTRICAL_PERMIT_TYPES:
        triggers.append(
            ReviewTrigger(
                key="austin_water",
                name="Austin Water (tap / OSSF)",
                status=water_status,
                reason=water_reason,
                resolves_with=water_resolves,
            )
        )

    # 8 — Historic preservation. 45+ years old, or in a historic district.
    year_built = g("year_built")
    in_hist_district = g("in_historic_district")
    age = structure_age_years(year_built, today=today)
    hist_status = UNKNOWN
    hist_reason = (
        f"Austin routes to Historic Preservation when the structure is "
        f"{HISTORIC_REVIEW_AGE_YEARS}+ years old or sits in a historic district."
    )
    if in_hist_district:
        hist_status = YES
        hist_reason = "The property is in a historic district."
    elif age is not None:
        if age >= HISTORIC_REVIEW_AGE_YEARS:
            hist_status = YES
            hist_reason = (
                f"Built {year_built} — {age} years old, at or past the "
                f"{HISTORIC_REVIEW_AGE_YEARS}-year threshold."
            )
        elif in_hist_district is False:
            hist_status = NO
            hist_reason = (
                f"Built {year_built} — {age} years old, under the "
                f"{HISTORIC_REVIEW_AGE_YEARS}-year threshold, and not in a "
                "historic district."
            )
        else:
            hist_reason = (
                f"Built {year_built} — {age} years old, under the "
                f"{HISTORIC_REVIEW_AGE_YEARS}-year threshold, but historic-district "
                "status has not been confirmed."
            )
    triggers.append(
        ReviewTrigger(
            key="historic",
            name="Historic preservation",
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
            requires_documents=("historic_review_documentation",),
        )
    )

    # 9 — Erosion Hazard Zone.
    near_creek = g("within_100ft_of_creek")
    triggers.append(
        ReviewTrigger(
            key="erosion_hazard",
            name="Erosion Hazard Zone",
            status=_tri(near_creek),
            reason=(
                f"Triggered within {EROSION_HAZARD_ZONE_FT} ft of a creek or "
                "stream centerline. Austin's creek network reaches lots that do "
                "not appear to be near water."
            ),
            resolves_with=("within_100ft_of_creek",),
            requires_documents=("floodplain_erosion_documentation",),
        )
    )

    # 10 — Grading and drainage.
    driveway_work = g("driveway_or_rowwork")
    inlet_near = g("storm_inlet_within_10ft")
    if driveway_work is False:
        grading_status, grading_reason = (
            NO,
            "No driveway cut or right-of-way work in scope.",
        )
    elif driveway_work and inlet_near:
        grading_status, grading_reason = (
            YES,
            f"A storm inlet is within {STORM_INLET_PROXIMITY_FT} ft of the "
            "proposed driveway cut.",
        )
    elif driveway_work and inlet_near is False:
        grading_status, grading_reason = (
            NO,
            "Driveway work is in scope but no storm inlet is within "
            f"{STORM_INLET_PROXIMITY_FT} ft.",
        )
    else:
        grading_status, grading_reason = (
            UNKNOWN,
            "Depends on whether the scope includes a driveway cut and whether a "
            f"storm inlet sits within {STORM_INLET_PROXIMITY_FT} ft of it.",
        )
    triggers.append(
        ReviewTrigger(
            key="grading_drainage",
            name="Grading and drainage",
            status=grading_status,
            reason=grading_reason,
            resolves_with=tuple(
                k
                for k, v in (
                    ("driveway_or_rowwork", driveway_work),
                    ("storm_inlet_within_10ft", inlet_near),
                )
                if v is None
            ),
        )
    )

    # 11 — Transportation & Public Works.
    triggers.append(
        ReviewTrigger(
            key="transportation",
            name="Transportation & Public Works",
            status=_tri(driveway_work),
            reason=(
                "Triggered by driveway or sidewalk work in the right-of-way."
            ),
            resolves_with=("driveway_or_rowwork",),
        )
    )

    return tuple(triggers)


# ── Registration ─────────────────────────────────────────────────────────────

register_triggers("austin", evaluate_austin_triggers)

# Every scope here has type-aware review wording above, and `_scope` raises
# rather than defaulting if one is added without it. Kitchen and bathroom
# remodels joined on 2026-09-24: both map to Austin's Interior Remodel permit
# and share `interior_remodel_checklist.yaml`, which is why they are registered
# as a pair — there is no Austin distinction between them at the permit level,
# only in which fixtures move.
register_permit_types(
    "austin",
    (
        "addition",
        "adu",
        "garage_conversion",
        "bathroom_remodel",
        "kitchen_remodel",
        # Austin's "Pool and/or Uncovered Deck" — one permit, one form, two
        # very different projects. `pool_in_scope` is what tells them apart,
        # and the pool sheets on the checklist are gated on it.
        "decks",
        # The two Austin Energy scopes. Neither is a building-permit project
        # by default: solar is an Auxiliary Power EP and service work is an
        # 'Upgrade' or 'Repair' EP, so their reviews are appended separately
        # rather than sharing the IRC path.
        "electrical_panel_upgrade",
        "solar_storage",
    ),
)

# Sourced: the header of data/checklists/austin/addition_checklist.yaml —
# "Review clock: 10 business days per cycle. Partial submittals are rejected at
# intake rather than corrected in review, so completeness is the schedule."
#
# This sentence was rendered by the packet panel for every project in every
# city. The other three have no note registered because nobody has verified
# what THEY do with an incomplete filing, and inventing a parallel would be the
# `R- 434` mistake again.
register_intake_note(
    "austin",
    "Austin rejects partial submittals at intake rather than correcting them "
    "in review, so completeness is the schedule.",
)

