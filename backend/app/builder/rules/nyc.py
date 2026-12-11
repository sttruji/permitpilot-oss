"""
Which of New York City's review gates does this project pass through?

Austin's shape is *eleven parallel technical reviews*: the packet is complete,
and eleven desks each look at it. New York City's shape is a **filing gate**.
The question here is less "will this pass review" than "is this filing legally
submittable at all", because a NYS PE or RA must be the Applicant of Record, a
Licensed Master Plumber must file the plumbing, and a Licensed Master
Electrician must file the electrical. A packet can be technically excellent and
still be unfileable, which has no San José or Austin analog.

That difference is why this module does not merely rename Austin's disciplines.
Austin Energy and Austin Water do not appear here, and neither does the Tree
ordinance, the Erosion Hazard Zone, or the Wildland-Urban Interface — those are
Texas facts about a Texas city. Con Edison, NYC's electric utility, is
investor-owned and sits *beside* the permit path rather than inside it, which is
the exact opposite of Austin Energy: there is deliberately no Con Edison
trigger, because a Con Ed delay does not hold a DOB permit.

Gate keys and names are taken from `app/agents/nyc_review.py::_NYC_GATES` on
purpose. The scanner already ships those twelve gates; a builder that invents a
thirteenth vocabulary for the same twelve things guarantees the two halves of
the product disagree in front of the same user. Five gates are added here that
the scanner folds into other nodes or does not need — the PW1 filing itself,
DOB plan examination, the Zoning Resolution, DEP's sewer/water connection, and
DOT's right-of-way — because the builder is asked "what is in my path" before a
document exists, which is a wider question than "what is wrong with this PDF".

Source for every threshold and citation below: `docs/research/nyc_permits.md`,
which is the Phase-1 dossier the NYC checklists and `nyc_review.py` also trace
back to. Where that dossier records a gap, this module records the same gap
rather than papering over it — see the FAR discussion in `NYC_ENVELOPE`, and
the two permanently-UNKNOWN gates at the bottom of `evaluate_nyc_triggers`.

Design note — the three-valued return. Identical to Austin's and for a sharper
reason. Most of what decides an NYC gate is a fact about the *building* that a
homeowner genuinely does not have: the year of construction, landmark
designation, whether anyone will be living there during the work. Reporting
"Landmarks: not triggered" because nobody has looked the block up on ZoLa is how
this builder would tell a Stuyvesant Heights owner to file with DOB first —
which is not a correction, it is a restart, because the LPC approval has to be
uploaded WITH the initial filing. Every `None` fact below produces UNKNOWN.
"""

from __future__ import annotations

from datetime import date
from typing import Any, Optional

from ..facts import FactSheet, Provenance
from ..jurisdictions import (
    EnvelopeRules,
    register_envelope,
    register_permit_types,
    register_triggers,
)
from ..triggers import NO, UNKNOWN, YES, ReviewTrigger

# ── Thresholds ───────────────────────────────────────────────────────────────

#: DEP requires an asbestos investigation before DOB will issue a permit for
#: work in a building constructed before this date; AC §28-106.1 exempts
#: buildings constructed after it.
#:
#: This is the best threshold in the dossier and the reason the asbestos gate
#: below is sharper than Austin's historic gate: Austin's is a *rolling*
#: 45 years, so the same building answers differently in different years,
#: whereas this is a fixed calendar date that a stated year built settles
#: deterministically — except in exactly one year. See `_asbestos_status`.
ASBESTOS_CUTOFF = date(1987, 4, 1)

#: The 2025 NYCECC applies to applications *complete* on or after this date;
#: applications complete on or before 2026-03-29 stay under the 2020 NYCECC.
#:
#: Carried as a date rather than baked into prose because the answer changes
#: while this file sits still — the same failure mode as a code_basis line that
#: goes stale without a diff. A packet assembled today is a new filing, so the
#: 2025 code governs; the branch exists so that replaying an older project, or
#: reading this module in a year, does not silently rewrite history.
NYCECC_2025_EFFECTIVE = date(2026, 3, 30)

#: DCWP Home Improvement Contractor licensing reaches alteration work in
#: buildings of this many dwelling units or fewer, plus individual condo/co-op
#: apartments. Above it the work is in a multiple dwelling, which is outside the
#: residential scope this jurisdiction ships.
HIC_MAX_DWELLING_UNITS = 4

#: Registered design professionals with relevant experience may perform most
#: special inspections themselves on Occupancy Group R-3 buildings of this many
#: stories or fewer. Real relief for one- and two-family work, and worth saying
#: out loud, because "special inspections" reads to a homeowner as another firm
#: to hire.
RDP_SELF_INSPECTION_MAX_STORIES = 3


def _tri(value: Optional[bool]) -> str:
    """None is UNKNOWN. Never NO. The whole module depends on this."""
    if value is None:
        return UNKNOWN
    return YES if value else NO


def _stated(facts: FactSheet, key: str) -> Any:
    """
    The value of `key` only when somebody actually asserted it.

    `PermitProject.create` seeds `unit_count = 1` with `Provenance.ASSUMED` so
    the envelope has something to work with. That is a reasonable default and a
    terrible input to a gate: `facts.get("unit_count")` returns 1 for a project
    nobody has said anything about, so a trigger that reads it can never be
    UNKNOWN and will confidently answer "one dwelling unit" about a Bed-Stuy
    two-family. Reading the provenance instead of the value is what keeps an
    assumption from being laundered into an answer — the same argument
    `facts.py` makes about putting a guess in front of a plan reviewer.
    """
    fact = facts.fact(key)
    if fact is None or not fact.is_trusted:
        return None
    return fact.value


def _plumbing_scope(facts: FactSheet) -> Optional[bool]:
    """
    True / False / None — does this project have plumbing scope?

    Any one YES settles it. Everything explicitly NO settles it the other way.
    A mix of NO and unknown stays unknown, because the one nobody answered is
    the one that could still be a fixture move — and fixture relocation is what
    takes the work past "ordinary plumbing work" into an LMP filing.
    """
    signals = (
        facts.get("adds_plumbing"),
        facts.get("adds_bathroom"),
        facts.get("adds_kitchen"),
    )
    if any(s is True for s in signals):
        return True
    if all(s is False for s in signals):
        return False
    return None


def _tri_state(value: Optional[bool]) -> str:
    """YES / NO / UNKNOWN from an optional boolean, unknown staying unknown."""
    if value is None:
        return UNKNOWN
    return YES if value else NO


def evaluate_nyc_triggers(
    facts: FactSheet,
    *,
    today: Optional[date] = None,
    permit_type: Optional[str] = None,
) -> tuple[ReviewTrigger, ...]:
    """
    Evaluate New York City's seventeen review gates against what is known.

    Reads a FactSheet rather than keyword arguments for the same reason Austin's
    evaluator does: the caller hands over a half-filled project mid-chat and
    gets back a mix of answers and questions.
    """
    g = facts.get
    ref = today or date.today()

    added = g("added_gfa_sqft")
    year_built = g("year_built")
    landmarked = g("in_historic_district")
    in_flood = g("in_or_near_floodplain")
    on_septic = g("on_septic_system")
    row_work = g("driveway_or_rowwork")
    second_story = g("adds_second_story")
    units = _stated(facts, "unit_count")
    plumbing = _plumbing_scope(facts)
    occupied_during_construction = g("occupied_during_construction")
    electrical_scope = g("adds_electrical_work")
    fdny_scope = g("has_fdny_scope")

    triggers: list[ReviewTrigger] = []

    # 1 — The filing itself. Always.
    #
    # Named as a gate rather than assumed, because the persona this is tuned for
    # says "permit" and means the PW1, and the two are not the same object: the
    # *job filing* is approved first, and only then can the licensed GC request
    # the work *permit*. Getting that ordering wrong is most of the confusion in
    # a first NYC filing.
    triggers.append(
        ReviewTrigger(
            key="dob_filing",
            name="DOB NOW: Build job filing (PW1)",
            status=YES,
            reason=(
                "Every job goes into DOB NOW: Build — BIS no longer accepts new "
                "filings. The PW1 is the application, the PW3 cost affidavit "
                "goes with it, and every stakeholder (the design professional, "
                "you as owner, the plumber, the electrician, the general "
                "contractor) needs their own NYC.ID. You will have to log in and "
                "approve the filing yourself; an architect cannot do that step "
                "for you, and it is the most common schedule surprise for owners "
                "who assumed their architect handles everything. Approval of the "
                "job filing is not a permit — the licensed GC requests the work "
                "permit afterwards."
            ),
            requires_documents=("dob_now_job_filing", "cost_affidavit"),
        )
    )

    # 2 — Plan examination, and the review-type election that goes with it.
    if permit_type == "electrical_panel_upgrade":
        # DOB Electrical Plan Review is required only at 1000 KVA or above, or
        # over 600 volts — both far outside residential scope. A house panel
        # upgrade is a permit-and-inspection path, and telling an owner to
        # elect Standard Review versus Professional Certification invents a
        # decision that is not on their filing.
        triggers.append(
            ReviewTrigger(
                key="dob_plan_exam",
                name="DOB plan examination (2022 NYC Construction Codes)",
                status=NO,
                reason=(
                    "DOB Electrical Plan Review applies at 1000 KVA or above, "
                    "or above 600 volts. A residential service or panel "
                    "upgrade is well under both, so this is a permit-and-"
                    "inspection path rather than a plan-review one, and there "
                    "is no Standard-versus-Professional-Certification election "
                    "to make."
                ),
            )
        )
    else:
        triggers.append(
            ReviewTrigger(
                key="dob_plan_exam",
            name="DOB plan examination (2022 NYC Construction Codes)",
            status=YES,
            reason=(
                "Structural, egress and fire-safety compliance under the 2022 "
                "NYC Construction Codes, which amend the I-Codes heavily — a "
                "bare IBC or IRC section number carried over from another city "
                "is not a citation here. At filing you also elect Standard Plan "
                "Review (a DOB examiner reviews and issues Objections) or "
                "Professional Certification (your PE/RA certifies compliance and "
                "the filing is accepted without plan exam, subject to audit). "
                "Pro-Cert must be selected at pre-filing, every later amendment "
                "to a Pro-Cert filing must itself be Pro-Cert, and 20% of those "
                "amendments are audited. DOB's own solar guidance says the Job "
                "Type / Work Type / Review Type selections cannot be changed "
                "later, so this is a structural decision, not a correction."
            ),
                requires_documents=(
                    "existing_proposed_plans",
                    "structural_plans_details",
                ),
            )
        )

    # 3 — Applicant of Record. The highest-consequence NYC gate.
    #
    # Not a document requirement — a legal one. There is no owner self-file
    # path in New York for any of these types. WHO the licensed applicant is
    # differs: a PE or RA for anything that files drawings, and a Licensed
    # Master Electrician for a standalone electrical filing.
    if permit_type == "electrical_panel_upgrade":
        triggers.append(
            ReviewTrigger(
                key="rdp",
                name="Licensed Master Electrician (LME) as Applicant of Record",
                status=YES,
                reason=(
                    "A NYC Licensed Master Electrician files the ED16A "
                    "electrical application in DOB NOW and is the applicant of "
                    "record. The LME must work for a NYC-registered electrical "
                    "firm and keep a place of business in the city — not a "
                    "home office (AC §28-408, §28-410). Homeowners cannot "
                    "self-file this under any circumstances. A PE or RA is not "
                    "the applicant here because a residential panel upgrade "
                    "files no drawings; adding structural or plan work changes "
                    "that and brings a design professional back in."
                ),
                requires_documents=("electrical_lme_filing",),
            )
        )
    else:
        triggers.append(
            ReviewTrigger(
                key="rdp",
                name="Registered Design Professional (PE/RA) as Applicant of Record",
                status=YES,
                reason=(
                    "A New York State licensed Professional Engineer or Registered "
                    "Architect must submit the filing and becomes the Applicant of "
                    "Record, signing and sealing every plan sheet, statement and "
                    "document. A registered Filing Representative may prepare the "
                    "application but may not submit it, and an owner cannot "
                    "self-file. This is the single biggest difference between New "
                    "York City and cities where a homeowner or contractor pulls "
                    "their own residential permit — it is not a review you can fail, "
                    "it is a filing you cannot make."
                ),
                requires_documents=("rdp_sealed_drawings",),
            )
        )


    # 4 — Zoning Resolution bulk.
    #
    # Note what this trigger does NOT do: it does not report a FAR. See
    # `NYC_ENVELOPE` below for why that number cannot be produced from this
    # fact vocabulary, and why refusing to produce it is the correct behaviour
    # rather than a missing feature.
    if added is None:
        zoning_status = UNKNOWN
        zoning_reason = (
            "Whether the Zoning Resolution binds turns on whether the work adds "
            "floor area to the zoning lot. Say how many square feet you are "
            "adding — zero is a real answer and settles this."
        )
    elif float(added) > 0:
        zoning_status = YES
        zoning_reason = (
            f"Adding {float(added):,.0f} sq ft is an enlargement, so the Zoning "
            "Resolution binds: floor area ratio for your district, front/side/"
            "rear yards, and the massing control — a perimeter wall height with "
            "a required setback or pitched roof in R2X/R3/R4/R4-1/R4A, or a sky "
            "exposure plane in R1-R2. The sky exposure plane is NYC's signature "
            "massing rule: an imaginary sloping surface rising from the street "
            "line that your building may not penetrate, so height is limited by "
            "how far back you are, not by a flat cap. Note also that a basement "
            "counts as a story and a cellar does "
            "not, which changes both the story count and the floor area."
        )
    else:
        zoning_status = NO
        zoning_reason = (
            "No floor area is being added, so the bulk regulations are not "
            "reopened. Two things would put the Zoning Resolution back in scope "
            "and neither is visible from what you have told me: a change in the "
            "number of dwelling units, and a new window or opening in a lot-line "
            "wall, which is a light-and-air question rather than a bulk one."
        )
    triggers.append(
        ReviewTrigger(
            key="zoning",
            name="Zoning Resolution bulk compliance",
            status=zoning_status,
            reason=zoning_reason,
            resolves_with=() if added is not None else ("added_gfa_sqft",),
            requires_documents=("zoning_analysis", "site_survey"),
        )
    )

    # 5 — Certificate of Occupancy: Alteration-CO versus a Letter of Completion.
    #
    # Three things send a job down the Alteration-CO path: a change in the
    # number of stories, a change of use, and a change in the number of dwelling
    # units. This vocabulary can see the first one. It cannot see the other two,
    # so a "no new story" answer closes one path and leaves two open — which is
    # UNKNOWN, not NO. Fail closed: telling somebody their addition ends in a
    # Letter of Completion when it actually amends their CO is a difference of
    # months.
    if second_story is True:
        co_status = YES
        co_reason = (
            "Adding a story changes the number of stories, which makes this an "
            "Alteration-CO (the old Alt-1) rather than a plain Alteration. It "
            "ends in a new or amended Certificate of Occupancy under AC "
            "§28-118.3, not a Letter of Completion, and AC §28-118.16 covers a "
            "Temporary CO if you need to occupy before sign-off."
        )
    elif second_story is False:
        co_status = UNKNOWN
        co_reason = (
            "No added story, so that path to Alteration-CO is closed. Two are "
            "still open and I cannot see either from what you have told me: a "
            "change of use, and a change in the number of dwelling units. Pull "
            "the building's current Certificate of Occupancy and check what it "
            "says the building is — if the work contradicts it, this is an "
            "Alteration-CO. A pre-1938 building may have no CO at all, which is "
            "its own conversation."
        )
    else:
        co_status = UNKNOWN
        co_reason = (
            "Whether this ends in an amended Certificate of Occupancy or a "
            "Letter of Completion turns on a change in stories, use, or dwelling "
            "unit count. Tell me whether a story is being added and I can close "
            "at least the first of those."
        )
    triggers.append(
        ReviewTrigger(
            key="co",
            name="New or amended Certificate of Occupancy",
            status=co_status,
            reason=co_reason,
            resolves_with=() if second_story is not None else ("adds_second_story",),
            requires_documents=("certificate_of_occupancy_documentation",),
        )
    )

    # 6 — Landmarks Preservation Commission.
    #
    # Sequencing is the entire point. LPC comes BEFORE the DOB filing and the
    # approval is uploaded with it, so discovering this late is a restart rather
    # than a correction — which is why an unknown here is worth surfacing loudly
    # instead of defaulting to "probably not".
    #
    # Vocabulary caveat: `in_historic_district` is the only landmark-shaped fact
    # that exists, and NYC has two distinct designations — an *individual
    # landmark* and a building inside a *historic district*. They have the same
    # consequence for this gate (an LPC permit first), so conflating them here is
    # tolerable. It is NOT tolerable on the filing itself, and the reason text
    # says so rather than letting the conflation travel.
    triggers.append(
        ReviewTrigger(
            key="lpc",
            name="Landmarks Preservation Commission",
            status=_tri(landmarked),
            reason=(
                "Work on a designated individual landmark, or on any building "
                "inside a historic district, needs an LPC permit BEFORE the DOB "
                "filing, and the approval has to be uploaded with the initial "
                "filing. LPC issues a Certificate of No Effect where the work "
                "needs a DOB permit but does not touch protected features, a "
                "Permit for Minor Work where it touches protected features but "
                "needs no DOB permit, and a Certificate of Appropriateness for "
                "substantial work. Applications go through LPC's Portico portal, "
                "and designation is checkable per address on the DOB Property "
                "Profile Overview. Individual-landmark status and historic-"
                "district status are different designations — say which one "
                "applies on the filing, not just 'landmarked'."
            ),
            resolves_with=("in_historic_district",),
            requires_documents=("landmarks_approval",),
        )
    )

    # 7 — DEP asbestos investigation.
    asbestos_status, asbestos_reason = _asbestos_status(year_built)
    triggers.append(
        ReviewTrigger(
            key="asbestos",
            name="DEP asbestos investigation (ACP-5 / ACP-7)",
            status=asbestos_status,
            reason=asbestos_reason,
            resolves_with=("year_built",) if year_built is None else (),
            requires_documents=("asbestos_investigation",),
        )
    )

    # 8 — Tenant Protection Plan.
    tpp_reason = (
        "A Tenant Protection Plan is required when any dwelling unit remains "
        "occupied during construction. It is signed by BOTH the design "
        "professional and owner under AC §28-104.8.4 and covers egress, fire "
        "safety, structural safety, health requirements, housing standards and "
        "noise. It is approved after the job filing but before the permit "
        "issues; DOB also receives 72 hours' written notice before work starts "
        "under Local Law 154 of 2017, and occupants receive the notice governed "
        "by Local Law 106 of 2019."
    )
    if occupied_during_construction is False:
        tpp_reason = (
            "You stated that every dwelling unit will be vacant during "
            "construction, so the occupied-building Tenant Protection Plan gate "
            "does not apply. The design professional should confirm that the "
            "vacancy plan remains true through the work."
        )
    if units is not None and int(units) > 1:
        tpp_reason += (
            f" With {int(units)} dwelling units on the lot, assume a TPP applies "
            "unless the whole building is vacated for the duration."
        )
    triggers.append(
        ReviewTrigger(
            key="tpp",
            name="Tenant Protection Plan",
            status=_tri(occupied_during_construction),
            reason=tpp_reason,
            resolves_with=("occupied_during_construction",)
            if occupied_during_construction is None else (),
            requires_documents=("tenant_protection_plan",),
        )
    )

    # 9 — Special and progress inspections.
    triggers.append(
        ReviewTrigger(
            key="special_inspection",
            name="Special / progress inspections (Technical Reports)",
            status=YES,
            reason=(
                "Technical Reports (TR1 and its companions) name the Special "
                "Inspection Agency at filing, and the responsible agencies must "
                "be identified before a permit issues. The Special Inspector has "
                "to be a third party — they may not work for your General "
                "Contractor. Real relief for a house this size: a registered "
                "design professional with relevant experience may perform most "
                "special inspections on Occupancy Group R-3 buildings of "
                f"{RDP_SELF_INSPECTION_MAX_STORIES} stories or fewer, so this is "
                "often your architect or engineer rather than another firm. "
                "Excavation and foundation work needs additional qualifications."
            ),
            requires_documents=("technical_reports_special_inspections",),
        )
    )

    # 10 — Energy code.
    if ref >= NYCECC_2025_EFFECTIVE:
        energy_edition = (
            "the 2025 NYCECC (2024 IECC + ASHRAE 90.1-2022 base), which governs "
            f"applications completed on or after "
            f"{NYCECC_2025_EFFECTIVE.isoformat()}"
        )
        energy_extra = (
            " Two traps in the 2025 edition: historic buildings are no longer "
            "automatically exempt, which contradicts what most architects carry "
            "over from the previous cycle, and if you use REScheck it must be "
            "the 2025 New York City version — the IECC version is not accepted."
        )
    else:
        energy_edition = (
            "the 2020 NYCECC, which still governs applications completed on or "
            f"before {date(2026, 3, 29).isoformat()}"
        )
        energy_extra = (
            " The 2025 NYCECC takes over on "
            f"{NYCECC_2025_EFFECTIVE.isoformat()}; if this filing will not be "
            "complete before then, design to the newer code."
        )
    if permit_type == "electrical_panel_upgrade":
        # Replacing a service or a panel encloses nothing and insulates
        # nothing. There is no thermal envelope to show compliance for,
        # and the NYCECC edition debate above is beside the point.
        triggers.append(
            ReviewTrigger(
                key="energy",
                name="NYC Energy Conservation Code analysis + progress inspection",
                status=NO,
                reason=(
                    "A service or panel upgrade changes no part of the thermal "
                    "envelope, so there is no tabular energy analysis to put on "
                    "a drawing. Lighting and receptacle provisions live in the "
                    "Electrical Code, not the Energy Code."
                ),
            )
        )
    elif permit_type == "decks":
        # An uncovered deck adds no conditioned space, so there is no thermal
        # envelope for the NYCECC to analyse. A ROOF changes that: DOB treats
        # a roofed deck as potentially an additional ROOM, which moves the
        # zoning arithmetic and the applicable code provisions together
        # (docs/research/nyc_permits.md §5.4).
        #
        # Unconditional YES was correct for the five scopes this evaluator was
        # written for and wrong for the sixth — the same shape Austin's review
        # wording had, arriving through a status rather than through prose.
        roofed = g("deck_has_roof")
        triggers.append(
            ReviewTrigger(
                key="energy",
                name="NYC Energy Conservation Code analysis + progress inspection",
                status=_tri_state(roofed),
                reason=(
                    "An uncovered deck encloses nothing, so there is no "
                    "thermal envelope to show compliance for. Roofing it can "
                    "reclassify the space as an additional room, which brings "
                    "the energy code back along with a different zoning "
                    f"calculation. Under {energy_edition}.{energy_extra}"
                ),
                resolves_with=("deck_has_roof",),
                requires_documents=("energy_analysis",),
            )
        )
    else:
        triggers.append(
            ReviewTrigger(
                key="energy",
                name="NYC Energy Conservation Code analysis + progress inspection",
                status=YES,
                reason=(
                    "Compliance is shown as a tabular energy analysis on the drawings "
                    "(RCNY 5000-01) with the correct residential NYCECC statements "
                    f"and the associated progress inspections identified, under "
                    f"{energy_edition}.{energy_extra}"
                ),
                requires_documents=("energy_analysis",),
            )
        )

    # 11 — Licensed Master Plumber.
    triggers.append(
        ReviewTrigger(
            key="lmp",
            name="Licensed Master Plumber filing",
            status=_tri(plumbing),
            reason=(
                "Only a Licensed Master Plumber may file plumbing or fuel-gas "
                "work in New York City — not you, not the general contractor, "
                "not the architect. Minor repair and replacement goes on a "
                "Limited Alteration Application, which is issued only to an LMP; "
                "anything past Limited Plumbing Alteration scope additionally "
                "needs PE or RA drawings. Watch the trap in the exemption list: "
                "swapping a plumbing fixture needs no permit but still needs an "
                "LMP, so 'no permit' does not mean 'no license'."
            ),
            resolves_with=tuple(
                k
                for k in ("adds_plumbing", "adds_bathroom", "adds_kitchen")
                if g(k) is None
            ),
            requires_documents=("plumbing_lmp_filing",),
        )
    )

    # 12 — Licensed Master Electrician.
    #
    # Explicit scope wins; otherwise infer only a YES from work that necessarily
    # adds branch circuits. Missing evidence remains unknown rather than becoming
    # a false exemption.
    electrical_signals = (
        ("new floor area, which needs receptacles and lighting", added is not None and float(added) > 0),
        ("a new or relocated kitchen", g("adds_kitchen") is True),
        ("a new bathroom", g("adds_bathroom") is True),
    )
    electrical_hits = [label for label, hit in electrical_signals if hit]
    if electrical_hits:
        electrical_prefix = (
            "This scope implies electrical work — "
            + "; ".join(electrical_hits)
            + ". "
        )
    elif electrical_scope is True:
        electrical_prefix = "You stated that the scope includes electrical work. "
    elif electrical_scope is False:
        electrical_prefix = (
            "You stated that the scope includes no electrical work, so the "
            "separate electrical filing gate does not apply. "
        )
    else:
        electrical_prefix = (
            "I cannot tell yet whether there is electrical scope, and I will "
            "keep the filing gate open until you answer. "
        )
    triggers.append(
        ReviewTrigger(
            key="lme",
            name="Licensed Master Electrician filing",
            status=_tri(electrical_scope) if electrical_scope is not None
            else (YES if electrical_hits else UNKNOWN),
            reason=electrical_prefix
            + "Electrical work is a SEPARATE filing that only a NYC Licensed "
            "Master Electrician may submit through DOB NOW, using the ED16A. The "
            "LME must work for a NYC-registered electrical firm and keep a place "
            "of business in the city rather than a home office (AC §28-408, "
            "§28-410). Homeowners cannot self-file electrical work under any "
            "circumstances. The code basis is the 2025 NYC Electrical Code (NFPA "
            "70-2020 with NYC amendments) — not the bare NEC.",
            resolves_with=("adds_electrical_work",)
            if electrical_scope is None and not electrical_hits else (),
            requires_documents=("electrical_lme_filing",),
        )
    )

    # 13 — General Contractor and Home Improvement Contractor licensing.
    if units is not None and int(units) > HIC_MAX_DWELLING_UNITS:
        gc_extra = (
            f" At {int(units)} dwelling units this is a multiple dwelling rather "
            "than a 1-4 family building, so the DCWP Home Improvement Contractor "
            "requirement does not reach it — and the building is outside the "
            "residential scope this jurisdiction is written for."
        )
    else:
        gc_extra = (
            " Alteration work in a 1-, 2-, 3- or 4-family home, or in an "
            "individual condo or co-op apartment, additionally requires the "
            "contractor to hold a Home Improvement Contractor license from DCWP. "
            "That one applies even to work that needs no permit at all."
        )
    triggers.append(
        ReviewTrigger(
            key="gc",
            name="Licensed General Contractor work permit",
            status=YES,
            reason=(
                "Once the job filing is approved, only a NYC-licensed General "
                "Contractor can request the work permit. You cannot request it "
                "and neither can your architect." + gc_extra
            ),
            requires_documents=("hic_contractor_license",),
        )
    )

    # 14 — Flood.
    triggers.append(
        ReviewTrigger(
            key="flood",
            name="Flood-resistant construction (BC Appendix G)",
            status=_tri(in_flood),
            reason=(
                "DOB is the city's Floodplain Administrator and NYC Building Code "
                "Appendix G governs work in the floodplain. The concept that "
                "decides the cost of this is SUBSTANTIAL IMPROVEMENT: where the "
                "cost of the work equals or exceeds 50% of the pre-improvement "
                "market value of the structure, the entire building has to be "
                "brought into full flood-zone compliance as if it were new. Plans "
                "carry the FIRM/PFIRM reference, the base flood elevation, the "
                "design flood elevation and the calculation itself. Check this "
                "per address rather than by eye — the mapped area reaches blocks "
                "that look nothing like waterfront, and the city's 2050 and 2080 "
                "expanded flood area additionally bars basement and detached "
                "ADUs even where Appendix G alone would not."
            ),
            resolves_with=("in_or_near_floodplain",),
            requires_documents=("flood_compliance",),
        )
    )

    # 15 — DEP sewer / water connection.
    #
    # A NO here is grounded on a stated fact (the site is on the city system),
    # not on the absence of one, and the reason names the residual that this
    # builder cannot see. That is the difference between fail-closed and
    # fail-quiet.
    if on_septic is True:
        dep_status = YES
        dep_reason = (
            "The site is on a private disposal system rather than the city "
            "sewer, so DEP is in the path: a private sewage disposal system "
            "serving the property has to be approved by DEP, and work that "
            "affects it is filed by your Licensed Master Plumber. Private "
            "systems are rare in most of the city and ordinary in parts of "
            "Staten Island and eastern Queens."
        )
    elif on_septic is False:
        dep_status = NO
        dep_reason = (
            "You are on the city sewer and nothing you have described creates or "
            "relocates the house connection, so DEP's connection review is not in "
            "your path. It comes back the moment a new or relocated sewer or "
            "water house connection is needed — that is a site connection "
            "proposal filed with DEP by a Licensed Master Plumber, separate from "
            "the DOB job. DEP is also the agency behind the asbestos "
            "investigation listed above; that one is tracked separately."
        )
    else:
        dep_status = UNKNOWN
        dep_reason = (
            "Whether DEP is in your path turns on whether the property is on the "
            "city sewer or a private disposal system, and on whether the sewer or "
            "water house connection changes."
        )
    triggers.append(
        ReviewTrigger(
            key="dep",
            name="DEP sewer / water connection",
            status=dep_status,
            reason=dep_reason,
            resolves_with=("on_septic_system",) if on_septic is None else (),
        )
    )

    # 16 — NYC DOT, right-of-way.
    triggers.append(
        ReviewTrigger(
            key="dot",
            name="NYC DOT sidewalk and curb cut (right-of-way)",
            status=_tri(row_work),
            reason=(
                "Work in the public right-of-way is NYC DOT's, not DOB's, and "
                "they are separate applications on separate schedules. A curb cut "
                "needs BOTH a DOB curb cut approval and a DOT permit; sidewalk "
                "work needs a DOT sidewalk permit; a construction fence, shed or "
                "container occupying the roadway or sidewalk needs its own DOT "
                "permit. Note that in New York City the abutting owner — you — is "
                "responsible for maintaining the sidewalk, so DOT will look at "
                "what is there now, not only at what you are building."
            ),
            resolves_with=("driveway_or_rowwork",),
        )
    )

    # 17 — FDNY.
    triggers.append(
        ReviewTrigger(
            key="fdny",
            name="FDNY (energy storage / rooftop access)",
            status=_tri(fdny_scope),
            reason=(
                "FDNY is a separate Authority Having Jurisdiction from DOB, with "
                "its own filings and its own approvals. On a one- or two-family "
                "job it comes in through three doors: battery energy "
                "storage (2022 NYC Fire Code §608 and 3 RCNY §608-01 — every ESS "
                "product needs an FDNY Certificate of Approval before any site "
                "plan review happens at all), rooftop access and fire access "
                "paths for a solar array, and any standpipe or sprinkler "
                "alteration. If none is in scope, this gate is not triggered; "
                "the design professional should confirm that on the filing."
            ),
            resolves_with=("has_fdny_scope",) if fdny_scope is None else (),
        )
    )

    return tuple(triggers)


def _asbestos_status(year_built: Optional[int]) -> tuple[str, str]:
    """
    Asbestos gate status and reason, from the year built alone.

    The one interesting case is 1987 itself. The cutoff is April 1, 1987, not
    "1987", so a bare construction year of 1987 does NOT settle this — the
    building could be on either side of the line by a matter of weeks. The
    vocabulary carries a year and not a date, so the honest answer for that one
    year is UNKNOWN. Rounding it either way would be a coin flip presented as a
    determination, and the two outcomes are "you are exempt" and "you cannot get
    a permit until DEP signs off", which is not a coin worth flipping.
    """
    common = (
        "DEP requires an investigation by a Certified Asbestos Investigator, "
        "filed in DEP's ARTS system, before DOB will issue a permit. The usual "
        "outcome is an ACP-5 Asbestos Assessment Report with the control number "
        "carried onto the PW1; where abatement is actually needed it becomes an "
        "ACP-7 notification, a Certified Asbestos Handler abates, and DEP issues "
        "an ACP-21 or ACP-20 that goes to DOB before the permit. An exemption "
        "can be claimed on the PW1 where no existing materials are disturbed."
    )
    if year_built is None:
        return (
            UNKNOWN,
            "The cutoff is a fixed date — buildings constructed before April 1, "
            "1987 need an asbestos investigation; AC §28-106.1 exempts those "
            "built after it. Tell me the year and this closes one way or the "
            "other. Most of the city's housing stock predates 1987, so assume "
            "you are inside it until the year says otherwise. " + common,
        )

    year = int(year_built)
    if year == ASBESTOS_CUTOFF.year:
        return (
            UNKNOWN,
            f"Built {year} — and {year} is the one year a bare year cannot "
            "answer, because the cutoff is April 1, 1987, not 1987. A building "
            "finished that February needs the investigation and one finished "
            "that June does not (AC §28-106.1). Find the actual completion date "
            "on the Certificate of Occupancy before assuming the exemption. "
            + common,
        )
    if year < ASBESTOS_CUTOFF.year:
        return (
            YES,
            f"Built {year}, before the April 1, 1987 cutoff, so an asbestos "
            "investigation is required before DOB issues the permit. " + common,
        )
    return (
        NO,
        f"Built {year}, after the April 1, 1987 cutoff, so AC §28-106.1 exempts "
        "the building from the asbestos investigation requirement. Keep the "
        "construction date handy — this is verified before the permit issues.",
    )


# ── Zoning envelope ──────────────────────────────────────────────────────────
#
# THE HONEST EMPTY. Read this before adding a number to it.
#
# `EnvelopeRules` was shaped around Austin, where a single citywide rule
# (Subchapter F, then HOME) sets FAR as a function of DWELLING UNIT COUNT. New
# York City's floor area ratio is not a function of unit count at all. It is a
# function of the ZONING DISTRICT the lot sits in — R1-2 and R3-1 and R4A and
# R5B and R6B are different numbers, and in some districts the answer further
# depends on the building type on the lot and on whether the Quality Housing
# option is elected.
#
# `FACT_PROMPTS` has no zoning district key. There is therefore no honest FAR to
# put here, and `far_by_units` is EMPTY rather than populated with one
# district's ratio wearing the label "NYC's FAR". Picking, say, 0.5 because the
# research dossier says R1-R3 are "on the order of 0.5" would produce an
# allowance that looks surveyed, computes cleanly, prints to two decimal places,
# and is wrong for most of the housing stock this jurisdiction serves — the
# precise failure `facts.py` describes as laundering a guess into something that
# looks measured. `far_for()` returns None for every unit count, which is the
# correct answer to a question nobody has given us the inputs for.
#
# What it would take to fill this in, concretely:
#
#   1. A `zoning_district` fact in FACT_PROMPTS ("R6B", "R4-1", ...), which a
#      homeowner can read off ZoLa (zola.planning.nyc.gov) by address. This is
#      the whole unlock; everything else is detail.
#   2. `far_by_units` reshaped, or bypassed, so the key is the district rather
#      than the unit count. Unit count is genuinely the wrong axis here, so this
#      is a dataclass change and not a data change.
#   3. A lot-type fact (interior / corner / through), because yards and their
#      minimums differ by lot type.
#   4. For the pitched-roof districts, the attic allowance — an addition on top
#      of the base FAR, not a separate cap.
#   5. Current numbers read from zr.planning.nyc.gov. The DCP "Zoning Data
#      Tables" PDF used during the NYC research carries a 2006 copyright notice
#      and its parking row is definitively stale after City of Yes (Dec 2024),
#      so the dossier deliberately records the bulk figures as SHAPE and not as
#      authority. Nothing here should assert a number sourced from it.
#
# Until then NYC's envelope answer is "declare it and show your math", which is
# the same posture `docs/research/nyc_permits.md` §4 records for the scanner
# (`supports_zoning_lookup` is False for NYC). Consistency between the two
# halves matters more than having a number.
#
# CITATION HONESTY: the `citation` string below names the Zoning Resolution and
# says which article the residence-district bulk regulations sit in, and stops
# there. It does not cite a section number, because the NYC dossier explicitly
# records that the bulk figures were never pinned to a current source, and
# inventing "ZR §23-141" to make the field look complete would be worse than an
# honest gap — a fabricated citation is the one kind of error a reader cannot
# catch by reading.

NYC_ENVELOPE = EnvelopeRules(
    basis="Zoning Resolution floor area ratio — district-specific, not computed",
    citation=(
        "NYC Zoning Resolution, residence district bulk regulations "
        "(zr.planning.nyc.gov). District not captured by this fact vocabulary, "
        "so no section is cited and no FAR is asserted."
    ),
    # Empty on purpose. See the block comment above.
    far_by_units={},
    # None: several NYC residence districts do cap lot coverage, but the cap is
    # specific to the district AND to the building type on the lot, so there is
    # no citywide number of the kind Austin's 40% is. A single figure here would
    # be a fabrication with a percent sign on it.
    building_coverage=None,
    # None: the Zoning Resolution has no impervious-cover cap. The concept does
    # not map. Stormwater is DEP's, through the Unified Stormwater Rule at the
    # site connection, and it is not expressed as a share of lot area — so this
    # is not "a number we haven't found yet", it is a field with no NYC referent.
    impervious_cover=None,
    # None: NYC grants no minimum GFA allowance. Austin's 2,300 sq ft floor
    # exists so a small lot is not zoned down to nothing under Subchapter F;
    # there is no NYC analog. The pitched-roof districts do have an attic
    # allowance, but that is a bonus ON TOP of a district FAR, not a floor
    # under it, and it cannot be expressed in this field.
    min_gfa_allowance_sqft=None,
    # None: NYC attaches no review at a square-footage threshold. Austin's 3,600
    # sq ft fire trigger has no counterpart — FDNY enters a one- or two-family
    # job through energy storage, rooftop solar access, or a standpipe/sprinkler
    # alteration, and sprinkler requirements are driven by height, story count
    # and occupancy group rather than by floor area. Putting any number here
    # would invent a threshold that does not exist.
    fire_review_sqft_threshold=None,
    # Two, not three. This jurisdiction ships for one- and two-family homes
    # (Occupancy Group R-3) plus individual condo/co-op apartments. At three or
    # more units the building is a multiple dwelling under R-2 and the Multiple
    # Dwelling Law, which is a different code path and out of scope — so the
    # honest answer above two is "ask", which is what `max_units` means.
    max_units=2,
)


# ── Registration ─────────────────────────────────────────────────────────────

register_envelope("nyc", NYC_ENVELOPE)
register_triggers("nyc", evaluate_nyc_triggers)

# The widest scope of the four cities, and the only one that includes interior
# remodels — on evidence, not on generosity. New York's shape is a FILING GATE
# rather than a zoning queue: asbestos, the licensed trades (GC, LMP, LME), the
# CO question and DOB NOW filing all attach to an alteration whether or not it
# adds a square foot. Checked directly against a zero-added-area remodel, every
# reason stays true and `zoning` resolves to not_triggered citing "No floor
# area is being added" — the discrimination is on the FACTS, which is what
# makes the permit type safe to vary.
#
# Registry naming trap: the type is `kitchen_remodel` / `bathroom_remodel`.
# `interior_remodel` is the CHECKLIST FILENAME both of them point at, and it is
# not a permit type at all — asking for it silently served nyc/adu_checklist.yaml.
register_permit_types(
    "nyc",
    (
        "addition",
        "adu",
        "bathroom_remodel",
        "garage_conversion",
        "kitchen_remodel",
        # Deck / porch. New York's own numbers, not Austin's: pools here are
        # NYC BC §3109 with no ISPSC adoption, and only a NYS-licensed PE or
        # RA may design a deck or porch at all — which is why almost nothing
        # on this checklist is drafted.
        "decks",
        # Electrical service / panel upgrade. The applicant of record is the
        # LME rather than a PE or RA, and DOB plan review does not reach
        # residential scale at all — both of which this evaluator now says.
        "electrical_panel_upgrade",
        # Solar / storage. Two permits always, and the order between them is
        # the thing that goes wrong — see `_draft_electrical_related_job`.
        "solar_storage",
    ),
)


# ── Habitability thresholds ──────────────────────────────────────────────────
#
# Source: docs/research/nyc_permits.md, "Habitability — light, air, ceiling
# height". Read out of NYC Building Code 2022 Chapter 12 rather than recalled,
# and that distinction earned its keep: NYC amends the model code UPWARD on two
# of the three, so every IBC figure is wrong here. Light is 10% where the IBC
# says 8%; habitable-space ventilation is 5% where the IBC says 4%.
#
# These exist so the builder's habitability sheet can compare rather than leave
# the column blank. Nothing else may restate them — a second copy of a code
# number is how a $10 CTA ended up on 14 Austin guides.

#: BC §1208.2. Measured finished floor to finished underside of ceiling or
#: ceiling beams.
MIN_CEILING_HABITABLE_FT = 8.0

#: BC §1208.2 exception — habitable rooms in BASEMENTS of one- or two-family
#: dwellings, including any projecting beams.
#:
#: A full foot below the general minimum, and decisive for the case the builder
#: actually sees most: a below-grade ADU in a rowhouse. Applying the 8 ft
#: figure there would fail a compliant room and send somebody to re-excavate a
#: floor they did not need to touch.
MIN_CEILING_BASEMENT_1_2_FAMILY_FT = 7.0

#: BC §1205.2.1 — net glazed area as a share of the floor area of the room
#: served.
MIN_NATURAL_LIGHT_SHARE = 0.10

#: BC §1203.5.1.2.1 — openable area to the outdoors as a share of the floor
#: area of the HABITABLE space. §1203.5.1.1.1 sets 0.04 for merely *occupiable*
#: space; that is a different test for a different class of room, and an ADU or
#: converted garage is judged against this one.
MIN_NATURAL_VENTILATION_SHARE = 0.05

#: Citations, carried with the numbers so a sheet can print where a limit comes
#: from. A threshold whose source a designer cannot see is one they have to
#: re-derive, which defeats the point of stating it.
HABITABILITY_CITATIONS = {
    "ceiling_height": "NYC BC §1208.2",
    "natural_light": "NYC BC §1205.2.1",
    "ventilation": "NYC BC §1203.5.1.2.1",
}

#: LL 49 of 2019 — the East New York demonstration programme — modifies
#: below-grade height percentage, floor-to-ceiling height, egress, emergency
#: escape openings, natural light and air, and fire protection, for 1- and
#: 2-family buildings IN THAT PROGRAMME AREA ONLY.
#:
#: Not encoded as an alternative threshold set on purpose. The builder does not
#: know whether a lot is in the programme area, and silently applying a pilot's
#: relaxed rules citywide is the same shape as Subchapter F reaching New York.
#: The sheet names the programme so somebody inside it knows to look, and does
#: not pretend to check it.
LL49_PROGRAM_AREA_NOTE = (
    "Local Law 49 of 2019 runs a demonstration programme in the East New York "
    "Program Area which modifies ceiling height, egress, light and air for 1- "
    "and 2-family buildings. If your property is in that area these limits are "
    "not the ones you are judged against — check with DOB."
)
