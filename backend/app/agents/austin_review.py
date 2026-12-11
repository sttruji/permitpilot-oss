"""
Austin Review Agent — jurisdiction-specific review disciplines.

Runs between the type-specialist entry agent and `missing_document`, for
Austin packets only. San José reviews route straight through.

**Why one node instead of Austin branches inside each type agent.** Austin
fans a single residential application out to as many as eleven parallel
reviews (zoning, technical building code, tree, fire, floodplain, Austin
Energy, Austin Water, historic, erosion hazard, grading/drainage, and
Transportation & Public Works). Those disciplines are *orthogonal to permit
type* — a tree survey is required whether you're adding a bedroom, pouring a
pool, or converting a garage. Duplicating that logic into seven type agents
would mean seven places to fix when the tree ordinance changes. The type
agents keep doing what they're good at (reading drawings for scope), and this
node owns "what does Austin additionally want to see."

What it produces:
  - `atx_*` state flags, which are authoritative for Austin checklist
    conditions in `evaluate_condition`
  - findings for the disciplines this packet appears to trigger but not address
  - `atx_review_disciplines`, the list of reviews we think will be invoked,
    surfaced in the report so the applicant knows who will be looking

Deliberately heuristic and LLM-free, matching the other entry agents: it runs
on every Austin scan including the light tier, where there is no budget for a
vision or LLM pass.

Sources for every threshold and citation here: `docs/research/austin_permits.md`.
"""

from __future__ import annotations

import re
from typing import Any, Optional

from .code_vocabulary import foreign_code_tells
from .jurisdictions import AUSTIN, normalize as normalize_jurisdiction
from .state import Finding, PermitReviewState
from .tools.checklist_tools import CORPUS_CHARS_PER_PAGE

AGENT_NAME = "austin_review"

# ── checklist ids for requirements Austin names differently per permit type ───
#
# Most findings below cite one checklist id directly. These two do not, because
# the same requirement is a different row on different lists: the tabulation an
# addition owes is FAR and building coverage, the one an ADU owes also counts
# units, and Austin Energy's application is a BSPA on some lists and an ESPA on
# others.
#
# A permit type that is absent from these tables genuinely has no such row on
# its checklist, so `.get()` returning None is the right answer rather than a
# lookup failure — and Risk Scoring drops an id its checklist never listed, so
# the finding falls back to an absolute deduction rather than inventing a row.
_FAR_TABULATION_ID: dict[str, str] = {
    "addition": "zoning_tabulations",
    "adu": "unit_count_far_tabulation",
}
_AUSTIN_ENERGY_ID: dict[str, str] = {
    "addition": "austin_energy_service_application",
    "adu": "austin_energy_service_application",
    "electrical_panel_upgrade": "bspa",
    "decks": "austin_energy_bspa",
}

# ── signal tables ─────────────────────────────────────────────────────────────
#
# Multi-word entries match as plain substrings (the spaces act as implicit
# boundaries). Single tokens are matched with \b...\b — the codebase has been
# bitten twice by bare short tokens ("ess" inside "address", "nem" inside
# "NEMA"), so anything under ~5 characters must be a word-boundary match.

_TREE_SIGNALS = (
    "protected tree", "heritage tree", "critical root zone", "root zone",
    "tree survey", "tree protection", "tree ordinance", "city arborist",
    "tree removal", "tree permit", "existing tree", "live oak", "pecan",
    "diameter at breast height", "caliper",
)
# "dbh" and "crz" are the two abbreviations worth catching, but only as words.
_TREE_TOKENS = ("dbh", "crz")

_SUBCHAPTER_F_SIGNALS = (
    "subchapter f", "mcmansion", "mc mansion", "floor to area ratio",
    "floor-to-area ratio", "gross floor area", "tent envelope",
    "building coverage", "impervious cover", "impervious coverage",
    "setback plane", "f.a.r.",
)

# Post-HOME, Subchapter F applies only to a single dwelling unit on a lot. An
# Austin plan reviewer told the applicant in case C15-2026-0005 (205 E 34th St)
# verbatim: "The subchapter F section on page 3 should not be filled out. After
# the passage of the Home ordinance, it is only used for single-family use (one
# dwelling unit on a lot)." Telling a two- or three-unit applicant to satisfy
# Subchapter F is therefore a confidently wrong finding, so detect unit count
# and drop the envelope half of the finding when the project is multi-unit.
_MULTI_UNIT_SIGNALS = (
    "two-unit", "three-unit", "two unit", "three unit", "2-unit", "3-unit",
    "unit a", "unit b", "unit 1", "unit 2", "unit 3", "duplex",
    "two dwelling units", "three dwelling units", "multi-unit", "multifamily",
    "home ordinance", "home amendments",
)

# How the FAR tabulation is EXPRESSED, not whether it exists.
#
# Reviewer Elliott Bucknall, case C15-2026-0005: "the floor-to-area-ratio
# calculations should be expressed as a percentage, not the absolute
# gross-floor-area calculation ... entered per each unit, not per each building
# (the application language is misleading) since that is what matters for Home
# ordinance compliance."
#
# Note what he says about the city's own form: it invites the mistake. That is
# what makes this worth flagging rather than trusting the applicant to read the
# application correctly — a packet can be entirely diligent and still get this
# wrong, because the form asked the wrong question.
_FAR_AS_PERCENTAGE_SIGNALS = (
    "far %", "far percent", "far percentage", "% of lot", "percent of lot",
    "percentage of lot", "floor to area ratio (%", "f.a.r. %",
    "ratio as a percentage", "far (percent",
)
_FAR_PER_UNIT_SIGNALS = (
    "per unit", "per dwelling unit", "per each unit", "unit a far", "unit b far",
    "far per unit", "each dwelling unit",
)
# Narrow on purpose. The first draft included "total building area" and
# "per structure", and the blank City of Austin application form tripped it —
# "TOTAL BUILDING AREA (total a through i)" is a field label for summing floor
# areas, not a declaration that FAR was reported per building. Caught by running
# the detector against real packets before shipping it, which is the only place
# that class of over-broad signal shows up.
_FAR_PER_BUILDING_SIGNALS = (
    "per building", "per each building", "far per building",
)

# Austin Water re-stamps a plot plan after any revision, and the building permit
# cannot proceed on a plan carrying a stamp older than the revision it shows.
_WATER_STAMP_SIGNALS = (
    "austin water", "aw review", "water stamp", "plot plan review stamp",
    "tap review", "austin water approval",
)
_PLAN_REVISED_SIGNALS = (
    "plan revised", "revised plot plan", "revision date", "rev. date",
    "plot plan revised", "revised site plan", "delta 1", "revision 1",
    "footprint enlarged", "grading revised",
)

_EXTERIOR_SIGNALS = (
    "new construction", "exterior wall", "exterior elevation", "new structure",
    "building footprint", "addition", "new addition", "exterior modification",
    "roof plan", "new foundation", "slab on grade", "swimming pool",
)

# Tree review turns on ground/footprint disturbance, not every exterior change.
# A garage conversion can add a window (an exterior-envelope change for Austin
# Energy) without moving a wall, foundation, driveway or root-zone surface.
_SITE_DISTURBANCE_SIGNALS = (
    "new structure", "building footprint", "footprint enlarged", "addition",
    "new addition", "new foundation", "slab on grade", "swimming pool",
    "deck footing", "new driveway", "grading revised", "site disturbance",
)
_NO_SITE_DISTURBANCE_SIGNALS = (
    "footprint remains unchanged", "footprint remain unchanged",
    "no foundation work", "no site disturbance", "existing slab remains",
)

_TRADE_SIGNALS = (
    "electrical permit", "plumbing permit", "mechanical permit", "hvac permit",
    "trade permit", "licensed electrician", "licensed plumber",
    "fire sprinkler permit", "new circuit", "panel schedule", "gas line",
    "relocate plumbing", "fixture relocation", "hvac", "ductwork",
)

_HISTORIC_SIGNALS = (
    "historic", "historic district", "historic landmark", "historic review",
    "preservation", "contributing structure", "national register",
    "year built", "originally built", "built in 19",
)

_ESS_SIGNALS = (
    "energy storage", "battery storage", "battery backup", "powerwall",
    "storage capacity", "kwh", "ul 9540", "bess", "encharge", "franklin agate",
)

_SOLAR_BUILDING_PERMIT_SIGNALS = (
    "ground mount", "ground-mount", "ground mounted", "solar shingle",
    "solar shingles", "building integrated photovoltaic", "bipv",
    "pole mount", "engineer stamped", "engineer-stamped",
)

_UTILITY_SIDE_SIGNALS = (
    "utility side", "service lateral", "weatherhead", "service drop",
    "meter can", "meter socket", "overhead to underground", "service upgrade",
    "espa", "electric service planning", "service entrance",
)

_FLOODPLAIN_SIGNALS = (
    "floodplain", "flood plain", "100-year", "100 year flood", "fema",
    "firm panel", "base flood elevation", "erosion hazard", "creek",
    "waterway", "detention",
)

_AUSTIN_ENERGY_SIGNALS = (
    "austin energy", "bspa", "espa", "building service planning",
    "electric service planning", "service planning application",
)

_AUSTIN_WATER_SIGNALS = (
    "austin water", "water tap", "wastewater tap", "tap permit",
    "on-site sewage", "ossf", "septic",
)

# Fire review threshold — Austin routes >3,600 SF conditioned structures to
# Fire Prevention. Same numeric threshold San José uses for NFPA 13D, but a
# different consequence (review vs. sprinklers), so it's computed here rather
# than reused from the addition agent.
_FIRE_REVIEW_SQFT = 3600

_SQFT_RE = re.compile(
    r"(\d{1,2}[,\.]?\d{3}|\d{3,5})\s*(?:sq\.?\s*ft|sf|square\s*f(?:ee|oo)t)",
    re.IGNORECASE,
)

# A number next to "sq ft" is not a building.
#
# The fire threshold is about CONDITIONED STRUCTURE area, and a residential
# packet is full of other areas: the lot, the impervious cover, the yard. A
# real Austin addition — 1,892 sq ft of house on a 7,200 sq ft lot — reported
# "Fire Prevention review triggered (7,200 sq ft > 3,600)", because the reader
# took the largest figure anywhere in the packet and the lot is always larger
# than the house sitting on it. That sends a homeowner to a review they do not
# need.
_BUILDING_AREA_MARKERS = (
    "conditioned", "condition ed", "floor area", "building area", "gross floor",
    "heated", "under roof", "living area", "livable", "habitable",
    "building footprint", "house", "dwelling", "residence", "structure",
    "addition", "total building", "first floor", "second floor", "ground floor",
)
_LOT_AREA_MARKERS = (
    "lot", "site area", "parcel", "tract", "property area", "impervious",
    "coverage", "yard", "setback", "easement", "right of way",
    "driveway", "patio", "deck area", "pool", "landscape", "open space",
)
_YEAR_RE = re.compile(r"\b(18\d{2}|19\d{2}|20[0-2]\d)\b")

# Austin's eleven residential review disciplines, in the order the city lists
# them. Keys are stable identifiers; values are the human labels used in the
# report.
_DISCIPLINES = {
    "zoning": "Zoning (LDC Ch. 25-2)",
    "building": "Technical building code (2024 IRC + Ch. 25-12 amendments)",
    "tree": "Tree ordinance (City Arborist)",
    "fire": "Fire prevention",
    "floodplain": "Floodplain",
    "austin_energy": "Austin Energy",
    "austin_water": "Austin Water",
    "historic": "Historic preservation",
    "erosion": "Erosion Hazard Zone",
    "drainage": "Grading and drainage",
    "tpw": "Transportation & Public Works",
}


def _has_phrase(corpus: str, phrases: tuple[str, ...]) -> bool:
    return any(p in corpus for p in phrases)


def _has_token(corpus: str, tokens: tuple[str, ...]) -> bool:
    return any(re.search(rf"\b{re.escape(t)}\b", corpus) for t in tokens)


def _classify_sqft_figures(corpus: str) -> list[tuple[int, Optional[str]]]:
    """
    Every plausible square-footage figure, tagged "building", "lot" or None.

    Each MARKER claims its nearest figure, rather than each figure looking
    around for a marker. The direction matters: in "7,200 sq ft lot with a
    1,892 sq ft dwelling" the word "lot" sits closer to the 1,892 than
    "dwelling" does, so a figure-looks-outward rule labels the house as the lot
    and drops it. Reading it the other way, "lot" is adjacent to the 7,200 it
    actually describes and "dwelling" is adjacent to the 1,892, and both land
    where they belong.
    """
    figures: list[tuple[int, int, int]] = []   # (value, span_start, span_end)
    for match in _SQFT_RE.finditer(corpus):
        raw = match.group(1).replace(",", "").replace(".", "")
        try:
            value = int(raw)
        except ValueError:
            continue
        # Ignore implausible values — page dimensions, scale bars, dollar
        # figures that happened to be followed by "sf".
        if 100 <= value <= 30000:
            figures.append((value, match.start(1), match.end()))
    if not figures:
        return []

    claims: dict[int, tuple[int, str]] = {}   # figure index -> (distance, kind)
    for kind, markers in (("building", _BUILDING_AREA_MARKERS),
                          ("lot", _LOT_AREA_MARKERS)):
        for marker in markers:
            for hit in re.finditer(rf"\b{re.escape(marker)}\b", corpus):
                nearest, best = None, 10**6
                for i, (_, f_start, f_end) in enumerate(figures):
                    if hit.start() > f_end:
                        distance = hit.start() - f_end
                    elif hit.end() < f_start:
                        distance = f_start - hit.end()
                    else:
                        distance = 0
                    if distance < best:
                        nearest, best = i, distance
                if nearest is None:
                    continue
                prior = claims.get(nearest)
                if prior is None or best < prior[0]:
                    claims[nearest] = (best, kind)

    return [(value, claims[i][1] if i in claims else None)
            for i, (value, _, _) in enumerate(figures)]


def _conditioned_sqft(corpus: str) -> Optional[int]:
    """
    The structure's conditioned area, for the fire-review threshold.

    Figures labelled as lot, impervious cover or yard are dropped rather than
    ranked, because they are not the thing the threshold is about. When some
    figure IS labelled as building area, only those are considered; unlabelled
    numbers are used only when nothing in the packet is labelled at all.

    Returns None when nothing qualifies. The caller treats that as "unknown"
    and stays quiet — a false "Fire Prevention review triggered" costs the
    applicant a review they do not need, which is the failure being fixed here.
    """
    classified = _classify_sqft_figures(corpus)
    building = [v for v, kind in classified if kind == "building"]
    if building:
        return max(building)
    unlabelled = [v for v, kind in classified if kind is None]
    return max(unlabelled) if unlabelled else None


def _oldest_year(corpus: str) -> Optional[int]:
    """Oldest 4-digit year mentioned — a weak proxy for construction date."""
    years = [int(m.group(1)) for m in _YEAR_RE.finditer(corpus)]
    return min(years) if years else None


def run(state: PermitReviewState) -> dict[str, Any]:
    log: list[str] = []
    findings: list[Finding] = []

    jurisdiction = state.get("jurisdiction")
    if normalize_jurisdiction(jurisdiction) != AUSTIN:
        # Not an error — the graph routes San José packets past this node, and
        # this guard makes the node safe to call directly in tests.
        log.append(f"[{AGENT_NAME}] skipped — jurisdiction={jurisdiction}")
        return {"agent_log": log}

    permit_type = state.get("classified_permit_type")
    pages = state.get("all_pages", [])
    sheet_index = state.get("sheet_index", [])

    parts = list(sheet_index)
    for page in pages:
        if page.get("sheet_title"):
            parts.append(page["sheet_title"])
        parts.append((page.get("text") or "")[:CORPUS_CHARS_PER_PAGE])
    corpus = " ".join(parts).lower()

    log.append(
        f"[{AGENT_NAME}] starting — permit_type={permit_type} "
        f"corpus={len(corpus):,} chars"
    )

    # ── scope flags ───────────────────────────────────────────────────────────
    tree_present = _has_phrase(corpus, _TREE_SIGNALS) or _has_token(corpus, _TREE_TOKENS)
    subchapter_f = _has_phrase(corpus, _SUBCHAPTER_F_SIGNALS)
    multi_unit = _has_phrase(corpus, _MULTI_UNIT_SIGNALS)
    exterior_change = _has_phrase(corpus, _EXTERIOR_SIGNALS)
    trade_permits = _has_phrase(corpus, _TRADE_SIGNALS)
    ess_present = _has_phrase(corpus, _ESS_SIGNALS)
    solar_bp = _has_phrase(corpus, _SOLAR_BUILDING_PERMIT_SIGNALS)
    utility_side = _has_phrase(corpus, _UTILITY_SIDE_SIGNALS)

    # Historic: the ordinance triggers at 45 years, so anything built in or
    # before this year is in scope. Computed from the packet's oldest year
    # mention, which is a weak signal — hence `high`-not-`critical` findings
    # and a flag left None when no year is found at all.
    oldest_year = _oldest_year(corpus)
    historic_flag: Optional[bool] = None
    if _has_phrase(corpus, _HISTORIC_SIGNALS):
        historic_flag = True
    elif oldest_year is not None:
        historic_flag = oldest_year <= 1981  # 2026 − 45

    # Exterior envelope changes are near-certain for these types regardless of
    # what the text says; the type is a stronger signal than the keywords.
    if permit_type in ("addition", "adu", "decks"):
        exterior_change = True
    site_disturbance = (
        False if _has_phrase(corpus, _NO_SITE_DISTURBANCE_SIGNALS)
        else _has_phrase(corpus, _SITE_DISTURBANCE_SIGNALS)
    )
    if permit_type in ("addition", "adu", "decks"):
        site_disturbance = True
    if permit_type in ("kitchen_remodel", "bathroom_remodel"):
        trade_permits = True

    sqft = _conditioned_sqft(corpus)

    # ── which reviews this packet likely triggers ─────────────────────────────
    disciplines: list[str] = ["zoning", "building"]
    if tree_present or site_disturbance:
        disciplines.append("tree")
    if sqft is not None and sqft > _FIRE_REVIEW_SQFT:
        disciplines.append("fire")
    floodplain_flag = _has_phrase(corpus, _FLOODPLAIN_SIGNALS)
    if floodplain_flag:
        disciplines.extend(["floodplain", "erosion"])
    if exterior_change or utility_side or _has_phrase(corpus, _AUSTIN_ENERGY_SIGNALS):
        disciplines.append("austin_energy")
    if _has_phrase(corpus, _AUSTIN_WATER_SIGNALS) or permit_type in ("adu", "addition"):
        disciplines.append("austin_water")
    if historic_flag:
        disciplines.append("historic")
    seen: list[str] = []
    for d in disciplines:
        if d not in seen:
            seen.append(d)
    disciplines = seen

    log.append(
        f"[{AGENT_NAME}] flags subchapter_f={subchapter_f} tree={tree_present} "
        f"exterior={exterior_change} site_disturbance={site_disturbance} "
        f"trade={trade_permits} ess={ess_present} "
        f"solar_bp={solar_bp} utility_side={utility_side} "
        f"historic={historic_flag} sqft={sqft}"
    )
    log.append(f"[{AGENT_NAME}] likely reviews: {', '.join(disciplines)}")

    # ── findings ──────────────────────────────────────────────────────────────

    # Tree ordinance. Austin's is strict enough that a site plan with no tree
    # information is a routine rejection, so the *absence* of any tree signal
    # on a packet that disturbs the site is itself the finding.
    if site_disturbance and not tree_present:
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id="tree_survey_protection",
            title="No tree information on a site-disturbing project",
            description=(
                "Austin regulates trees ≥19 inches in diameter (measured 4.5 ft "
                "above grade) as Protected, and ≥24 inches of certain species "
                "(live oak, Texas ash, pecan) as Heritage. Removal of a "
                "Protected tree requires a permit under City Code §25-8-621; "
                "Heritage removal is prohibited except under §25-8-641. This "
                "packet changes the building footprint or disturbs the site "
                "but shows no tree "
                "survey, trunk diameters, species, critical root zones, or "
                "protective fencing. Residential submittals are routinely "
                "returned for this."
            ),
            severity="high",
            status="missing",
            evidence=None,
            confidence=0.7,
        ))

    # FAR / impervious tabulation. The tabulation itself is required whatever the
    # unit count; only the Subchapter F envelope is single-unit-only, so the
    # description forks rather than the finding being suppressed.
    if permit_type in ("addition", "adu") and not subchapter_f:
        if multi_unit:
            envelope = (
                "Under the HOME amendments FAR is 0.55 for two units and 0.65 "
                "for three, and it is measured per unit as a percentage of lot "
                "size — not per building. Subchapter F ('McMansion') does NOT "
                "apply here: post-HOME it governs only a single dwelling unit on "
                "a lot, so leave that section of the application blank."
            )
        else:
            envelope = (
                "Austin's Subchapter F ('McMansion') standards cap floor-to-area "
                "ratio at 0.40 for a single-unit lot (with a 2,300 sq ft minimum "
                "allowance), building coverage at 40%, and impervious cover at "
                "45%, and impose a sloped 'tent' envelope starting 15 ft above "
                "grade at the side setback line."
            )
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id=_FAR_TABULATION_ID.get(permit_type),
            title="No FAR / impervious cover tabulation",
            description=(
                f"{envelope} No FAR, building-coverage, or impervious-cover "
                "calculation was found. Zoning review computes these from the "
                "site plan; showing your math up front is the difference between "
                "one review cycle and two."
            ),
            severity="high",
            status="missing",
            evidence=None,
            confidence=0.68,
        ))

    # FAR tabulation PRESENT but expressed the way the city's own form invites.
    #
    # The finding above fires when the math is absent. This one fires when the
    # math is there and written as an absolute gross-floor-area number, or per
    # building rather than per unit. Both are corrections; only the first was
    # ever detected, because "is it there" is easy and "is it right" is not.
    #
    # Deliberately requires positive evidence of the WRONG form rather than
    # merely the absence of the right one. A tabulation that says "FAR 0.31"
    # with no "%" is ambiguous — plenty of correct sheets write the ratio — and
    # flagging on absence alone would fire on most well-drawn packets.
    if permit_type in ("addition", "adu") and subchapter_f:
        as_percentage = _has_phrase(corpus, _FAR_AS_PERCENTAGE_SIGNALS)
        per_unit = _has_phrase(corpus, _FAR_PER_UNIT_SIGNALS)
        per_building = _has_phrase(corpus, _FAR_PER_BUILDING_SIGNALS)

        wrong_form: list[str] = []
        if per_building and not per_unit:
            wrong_form.append(
                "reported per building rather than per dwelling unit"
            )
        if multi_unit and not as_percentage:
            # Only asserted on multi-unit projects. That is where the reviewer
            # made the correction, and where per-unit percentage is what HOME
            # compliance is actually measured on.
            wrong_form.append(
                "not expressed as a percentage of lot area"
            )

        if wrong_form:
            findings.append(Finding(
                agent=AGENT_NAME,
                checklist_id=None,
                title="FAR tabulation is present but expressed the wrong way",
                description=(
                    "The floor-to-area-ratio tabulation appears to be "
                    + " and ".join(wrong_form)
                    + ". Austin wants FAR as a percentage of lot area, entered "
                    "per each dwelling unit — not the absolute gross-floor-area "
                    "figure, and not per building. This is a verbatim correction "
                    "from an Austin plan reviewer, who also noted that the "
                    "application's own language is misleading on the point, so a "
                    "diligent applicant can get it wrong by reading the form "
                    "correctly."
                ),
                severity="medium",
                status="review",
                evidence=None,
                confidence=0.6,
            ))

    # Plot plan revised after the Austin Water stamp.
    #
    # Austin Water re-stamps a plot plan after any revision, and the building
    # permit cannot proceed on a stale stamp. Needs BOTH signals: a packet that
    # merely carries a revision block is normal, and one that merely names
    # Austin Water is correct. It is the pair that is the problem.
    if (
        _has_phrase(corpus, _WATER_STAMP_SIGNALS)
        and _has_phrase(corpus, _PLAN_REVISED_SIGNALS)
    ):
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id=None,
            title="Plot plan may have been revised after the Austin Water stamp",
            description=(
                "This packet references both an Austin Water plot plan review "
                "stamp and a revision to the plot plan. A revised plot plan must "
                "be re-stamped by Austin Water before the building permit can "
                "proceed — the original stamp does not carry forward. Confirm "
                "the stamp post-dates the latest revision, or route the revised "
                "sheet back through Austin Water before submitting."
            ),
            severity="medium",
            status="review",
            evidence=None,
            confidence=0.55,
        ))

    # Packet drawn for another jurisdiction's code stack.
    #
    # Found by a generated-packet run on 2026-08-17: a competent California
    # plan set filed in Austin — CF1R certificate, seismic shear-wall and
    # holdown schedules, 2022 CRC on the cover — scored a clean report. The
    # checklist header has listed these as "NOT applicable in Austin" since the
    # jurisdiction shipped, but a comment cannot fail. This is that comment
    # turned into a check.
    #
    # Severity is critical rather than high on purpose: every other finding
    # here says a document is missing, which costs a review cycle. This one
    # says the drawings demonstrate compliance with a code Texas does not
    # adopt, which costs a redraw.
    foreign_tells = foreign_code_tells(corpus, jurisdiction)
    if foreign_tells:
        joined = ", ".join(foreign_tells[:6])
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id=None,
            title="Packet appears to be drawn for another jurisdiction",
            description=(
                f"This packet contains {joined}. Austin adopts the 2024 I-Codes "
                "and the 2023 NEC under City Code Ch. 25-12; it has no Title 24 "
                "or CALGreen path, and its governing lateral load case is WIND, "
                "not seismic. Documentation demonstrating compliance with "
                "California code does not demonstrate compliance here no matter "
                "how well engineered it is. Energy compliance must be shown "
                "under the 2024 IECC, and the lateral design must show wind "
                "bracing per 2024 IRC R602.10 as amended."
            ),
            severity="critical",
            status="missing",
            evidence=None,
            confidence=0.82,
        ))

    # Austin Energy service application.
    if exterior_change and not _has_phrase(corpus, _AUSTIN_ENERGY_SIGNALS):
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id=_AUSTIN_ENERGY_ID.get(permit_type),
            title="Austin Energy service application not referenced",
            description=(
                "Austin Energy requires a Building Service Planning Application "
                "(BSPA) whenever a new structure is added or the exterior of a "
                "structure is modified, and an Electric Service Planning "
                "Application (ESPA) for every address that will have a meter. "
                "Austin Energy's signature certifies it can supply the requested "
                "load, voltage, and infrastructure. Neither appears in this "
                "packet. Because Austin Energy is a city department rather than "
                "a third-party utility, this review is inside the permit path "
                "and will hold the permit."
            ),
            severity="high",
            status="missing",
            evidence=None,
            confidence=0.65,
        ))

    # Trade permit declaration.
    if trade_permits and "trade permit" not in corpus:
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id="trade_permit_declaration",
            title="Trade permits not declared on the application",
            description=(
                "This scope includes electrical, plumbing, and/or mechanical "
                "work, but the packet does not indicate the 'Trade Permits "
                "Required' selection. Austin issues trade permits separately "
                "from the building permit, and declaring them at application "
                "time is what allows them to be issued alongside the express "
                "building permit. Omitting the declaration means going back for "
                "them after the fact, which is the most common avoidable delay "
                "on Austin interior remodels."
            ),
            severity="medium",
            status="missing",
            evidence=None,
            confidence=0.6,
        ))

    # Historic review.
    if historic_flag:
        year_note = (
            f" The earliest year referenced in the packet is {oldest_year}."
            if oldest_year is not None else ""
        )
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id="historic_review_documentation",
            title="Historic preservation review likely triggered",
            description=(
                "Austin routes residential permits to Historic Preservation "
                "review when the structure is 45 years or older, or sits in a "
                "historic district — a threshold with no San José equivalent, "
                "and one that captures much of Austin's urban core."
                f"{year_note} Confirm the construction date and, if it is 1981 "
                "or earlier, expect this review and budget schedule for it."
            ),
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.55,
        ))

    # Fire review threshold.
    if sqft is not None and sqft > _FIRE_REVIEW_SQFT:
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id=None,
            title=f"Fire Prevention review triggered ({sqft:,} sq ft > 3,600)",
            description=(
                "Austin routes residential structures over 3,600 sq ft to Fire "
                "Prevention review, as it does for projects in the "
                "wildland-urban interface or near hazardous pipelines. The "
                f"packet references {sqft:,} sq ft. Confirm this is the "
                "conditioned area being permitted and plan for the additional "
                "review."
            ),
            severity="medium",
            status="ambiguous",
            evidence=None,
            confidence=0.6,
        ))

    # Solar routing fork — the single highest-value Austin solar check.
    if permit_type == "solar_storage" and solar_bp:
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id="building_permit_plan_set",
            title="Ground-mount / solar-shingle system needs a building permit",
            description=(
                "Standard rooftop PV in Austin Energy territory needs only an "
                "Auxiliary Power Electrical Permit. Ground-mounted arrays and "
                "building-integrated PV (solar shingles) INSIDE Austin city "
                "limits are different: they require City of Austin Residential "
                "Plan Review, engineer-stamped plan sets, a corresponding "
                "Building Permit, and a CoA inspection. The same systems in the "
                "ETJ or outside city limits stay on the Auxiliary Power EP path. "
                "Confirm which side of the city limit this address is on — the "
                "required document set differs substantially."
            ),
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.7,
        ))

    # ESS → Austin Energy DG Plan Review.
    if permit_type == "solar_storage" and ess_present:
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id="ess_dg_plan_review",
            title="Battery storage triggers Austin Energy DG Plan Review",
            description=(
                "Any distributed-generation project that includes an Energy "
                "Storage System goes through Austin Energy's DG Plan Review "
                "(DGPR), in addition to the Auxiliary Power EP. A combined "
                "Solar + ESS output at or above 25 kW-ac additionally triggers "
                "Distributed Generation Planning Application / Transformer "
                "Capacity review. Failing DGPR more than twice incurs a "
                "re-review fee, so the capacity figures on the application, the "
                "DGPA, the wire diagram, and the equipment spec sheets must all "
                "agree before submission."
            ),
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.72,
        ))

    # Utility-side work → ESPA + 'Upgrade' EP.
    if permit_type == "electrical_panel_upgrade" and utility_side:
        findings.append(Finding(
            agent=AGENT_NAME,
            checklist_id="espa",
            title="Utility-side work requires an ESPA and an 'Upgrade' permit",
            description=(
                "Austin splits electrical service work by which side of the "
                "meter it touches: work on the utility side is an 'Upgrade' EP "
                "and requires an approved Electric Service Planning Application, "
                "while customer-side work is a 'Repair' EP. Service equipment "
                "must also be approved by Austin Energy Distribution Metering "
                "Operations BEFORE it is purchased or installed — buying the "
                "wrong meter-main is an expensive and common mistake here."
            ),
            severity="high",
            status="ambiguous",
            evidence=None,
            confidence=0.68,
        ))

    log.append(f"[{AGENT_NAME}] complete — {len(findings)} finding(s)")

    return {
        "atx_subject_to_subchapter_f": subchapter_f,
        # Consumed by field_validator downstream, which would otherwise report a
        # two- or three-unit project's differing per-unit floor areas as a
        # document inconsistency and tell the applicant to make them match.
        "atx_multi_unit": multi_unit,
        "atx_protected_tree_present": tree_present,
        "atx_exterior_envelope_change": exterior_change,
        # The flood document is about the FLOOD, not the envelope. See the
        # checklist comment on floodplain_erosion_documentation.
        "atx_in_floodplain_or_erosion_zone": floodplain_flag or None,
        "atx_trade_permits_required": trade_permits,
        "atx_structure_45_years_or_older": historic_flag,
        "atx_ess_present": ess_present,
        "atx_requires_building_permit": solar_bp if permit_type == "solar_storage" else None,
        "atx_utility_side_work": utility_side,
        "atx_review_disciplines": [_DISCIPLINES[d] for d in disciplines],
        "findings": findings,
        "agent_log": log,
    }
