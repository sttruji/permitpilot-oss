"""
Austin residential zoning envelope — FAR, building coverage, impervious cover.

This is the math Zoning recomputes from the site plan. Omitting it is a routine
correction; getting it wrong in a way that *looks* right is worse, because it
survives intake and dies in review ten business days later.

Two Austin-specific traps are encoded here, both taken from real reviewer
comments on BOA case C15-2026-0005 (205 E 34th St, permit 2025-140201 PR) and
recorded in `docs/research/austin_permits.md`:

  1. **Subchapter F is single-unit-only after HOME.** Reviewer Elliott
     Bucknall, 2025-11-06: *"The subchapter F section on page 3 should not be
     filled out. After the passage of the Home ordinance, it is only used for
     single-family use (one dwelling unit on a lot)."* Telling a two-unit HOME
     applicant to satisfy the tent envelope is a confidently wrong finding, so
     `subchapter_f_applies` is a unit count test, not a "is it residential"
     test.

  2. **FAR is a percentage, per unit.** Same report: *"the floor-to-area-ratio
     calculations should be expressed as a percentage, not the absolute
     gross-floor-area calculation... entered per each unit, not per each
     building (the application language is misleading)."* Note that the city's
     own form misleads on this — which is exactly why it is worth computing for
     the applicant rather than trusting them to read the form correctly.

The FAR *cap* remains lot-level (total GFA / lot area). The per-unit breakdown
is what the application asks you to enter. `EnvelopeResult` carries both,
because reporting only one of them reproduces the confusion the reviewer was
complaining about.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from .jurisdictions import EnvelopeRules, envelope_rules, register_envelope

# ── Subchapter F ("McMansion", 2006) — single-unit lots only, post-HOME ───────
#
# LDC 25-2 Subchapter F. The 2,300 sq ft floor is a minimum *allowance*, not a
# minimum requirement: a small lot whose 0.40 FAR works out under 2,300 sq ft
# still gets 2,300.
SUBCHAPTER_F_FAR = 0.40
SUBCHAPTER_F_MIN_GFA_ALLOWANCE = 2_300.0
SUBCHAPTER_F_BUILDING_COVERAGE = 0.40
SUBCHAPTER_F_IMPERVIOUS_COVER = 0.45

#: Height above grade at the side setback line where the Subchapter F "tent"
#: envelope begins sloping inward at 45°.
SUBCHAPTER_F_TENT_START_FT = 15.0

# ── HOME Phase 1 & 2 — up to three units on SF-1 / SF-2 / SF-3 ───────────────
#
# HOME raises FAR with unit count and, per the reviewer comment above, takes
# the project out of Subchapter F entirely at two units or more.
HOME_FAR_BY_UNITS: dict[int, float] = {
    1: SUBCHAPTER_F_FAR,   # one unit is still Subchapter F
    2: 0.55,
    3: 0.65,
}
HOME_MAX_UNITS = 3

#: Total conditioned area at which Fire review is triggered (see
#: `triggers.py`) — repeated here because the envelope calculation is where
#: the number that trips it is produced.
FIRE_REVIEW_SQFT_THRESHOLD = 3_600.0


@dataclass(frozen=True)
class EnvelopeCheck:
    """One limit, what was proposed against it, and whether it clears."""

    name: str
    proposed: float
    limit: float
    unit: str = "sq ft"
    #: None when the inputs needed to evaluate it are missing. A check that
    #: cannot be evaluated is NOT a passing check — see `EnvelopeResult.blocked`.
    passes: Optional[bool] = None
    note: str = ""

    @property
    def headroom(self) -> float:
        return self.limit - self.proposed

    @property
    def utilization(self) -> float:
        return 0.0 if self.limit <= 0 else self.proposed / self.limit


@dataclass
class EnvelopeResult:
    """
    The full envelope picture for one project.

    `far_percent_per_unit` exists because Austin's application asks for it in
    that form and its own labelling is misleading; see the module docstring.
    """

    lot_area_sqft: float
    unit_count: int
    subchapter_f_applies: bool
    checks: tuple[EnvelopeCheck, ...] = ()
    far_ratio: float = 0.0
    far_percent: float = 0.0
    far_percent_per_unit: tuple[float, ...] = ()
    gfa_allowance_sqft: float = 0.0
    #: Inputs the caller never supplied. Non-empty means the numbers below are
    #: incomplete and must not be presented as a compliance determination.
    missing_inputs: tuple[str, ...] = ()
    warnings: tuple[str, ...] = field(default_factory=tuple)

    @property
    def blocked(self) -> bool:
        """True when something could not be evaluated at all."""
        return bool(self.missing_inputs)

    @property
    def failing(self) -> tuple[EnvelopeCheck, ...]:
        return tuple(c for c in self.checks if c.passes is False)

    @property
    def clears(self) -> bool:
        """
        Every check evaluated and passed.

        Note the deliberate asymmetry: an unevaluated check makes this False.
        A gate that waves things through when it cannot see is the bug it was
        built to prevent.
        """
        if self.blocked or not self.checks:
            return False
        return all(c.passes is True for c in self.checks)


def subchapter_f_applies(unit_count: int) -> bool:
    """
    Does Subchapter F govern this project?

    Post-HOME: only single-unit lots. This is a *count* question, not a
    "is this residential" question — the distinction is the whole point of the
    reviewer correction in the module docstring, and naming the predicate after
    the question is what keeps it from being re-broadened by someone who
    remembers Subchapter F as "the residential envelope rule."
    """
    return unit_count <= 1


def far_limit_for(unit_count: int) -> float:
    """Maximum FAR for a lot with `unit_count` dwelling units."""
    if unit_count <= 1:
        return SUBCHAPTER_F_FAR
    return HOME_FAR_BY_UNITS.get(min(unit_count, HOME_MAX_UNITS), HOME_FAR_BY_UNITS[HOME_MAX_UNITS])


def compute_envelope(
    *,
    lot_area_sqft: Optional[float],
    existing_gfa_sqft: Optional[float],
    added_gfa_sqft: Optional[float],
    unit_count: int = 1,
    building_footprint_sqft: Optional[float] = None,
    impervious_area_sqft: Optional[float] = None,
    per_unit_gfa_sqft: Optional[tuple[float, ...]] = None,
    jurisdiction: str = "austin",
) -> EnvelopeResult:
    """
    Compute the zoning envelope for a residential addition.

    The ARITHMETIC is shared and the NUMBERS come from the registry, so a
    homeowner comparing two cities gets the same shape of answer with each
    city's own limits in it. `jurisdiction` defaults to Austin only because
    every existing caller means Austin; it is not a fallback, and an
    unregistered city raises rather than silently borrowing Austin's FAR.

    Every optional input that is None becomes an entry in `missing_inputs`
    rather than a zero. Treating an unknown footprint as 0 sq ft would report a
    comfortable pass on building coverage for a project nobody has measured —
    the single most dangerous thing this function could do.
    """
    rules = envelope_rules(jurisdiction)

    missing: list[str] = []
    warnings: list[str] = []

    if lot_area_sqft is None or lot_area_sqft <= 0:
        missing.append("lot_area_sqft")
    if existing_gfa_sqft is None:
        missing.append("existing_gfa_sqft")
    if added_gfa_sqft is None:
        missing.append("added_gfa_sqft")

    if unit_count > rules.max_units:
        warnings.append(
            f"{unit_count} units exceeds the {rules.max_units}-unit HOME ceiling on "
            f"SF-1/SF-2/SF-3 — this is not a HOME project and the FAR table here "
            f"does not apply."
        )

    # Subchapter F is an AUSTIN concept — a tent plane above the side setback.
    # No other city in scope has it, so it is reported only where it exists
    # rather than being generalised into a field that means nothing elsewhere.
    applies_f = jurisdiction == "austin" and subchapter_f_applies(unit_count)

    # A city with no FAR table does not get a FAR of zero.
    #
    # NYC's allowance is per zoning district and San Francisco's envelope is
    # rear yard, height and bulk rather than a ratio, so both register an empty
    # `far_by_units` — the honest statement that this arithmetic does not
    # transfer. An earlier version of this function turned that into
    # `far_cap = ... or 0.0`, and both cities then reported "Gross floor area
    # 1,830 / 0 sq ft — over", telling a homeowner they had exceeded a limit of
    # zero in a city where we do not know the limit at all.
    #
    # A confidently wrong rejection is worse than no answer: it is the exact
    # failure this product exists to prevent, and the user has no way to tell
    # it apart from a real one. So the envelope reports that it cannot be
    # computed here, and says what would be needed.
    if not rules.far_by_units:
        return EnvelopeResult(
            lot_area_sqft=lot_area_sqft or 0.0,
            unit_count=unit_count,
            subchapter_f_applies=applies_f,
            missing_inputs=("zoning_district_not_in_fact_vocabulary",),
            warnings=(
                f"{rules.basis}. This builder cannot compute a numeric envelope "
                f"for {jurisdiction} from the facts it collects — {rules.citation}. "
                f"The document list and the reviews below are still correct; only "
                f"the fit-check is unavailable.",
            ),
        )

    far_cap = rules.far_for(unit_count)
    if far_cap is None:
        # Above this ruleset's unit ceiling. Falling back to the top of the
        # table would report a limit the code does not actually grant.
        far_cap = rules.far_for(rules.max_units) or 0.0

    # Without lot area or the GFA pair there is nothing to compute. Return the
    # shape with the gaps named so the caller can ask for them.
    if missing:
        return EnvelopeResult(
            lot_area_sqft=lot_area_sqft or 0.0,
            unit_count=unit_count,
            subchapter_f_applies=applies_f,
            missing_inputs=tuple(missing),
            warnings=tuple(warnings),
        )

    assert lot_area_sqft is not None  # narrowed by the checks above
    total_gfa = float(existing_gfa_sqft or 0.0) + float(added_gfa_sqft or 0.0)

    # The 2,300 sq ft minimum allowance only exists under Subchapter F. A HOME
    # two-unit project gets 0.55 x lot and no floor.
    gfa_allowance = lot_area_sqft * far_cap
    if applies_f:
        gfa_allowance = max(gfa_allowance, (rules.min_gfa_allowance_sqft or 0.0))

    far_ratio = total_gfa / lot_area_sqft

    checks: list[EnvelopeCheck] = [
        EnvelopeCheck(
            name="Gross floor area / FAR",
            proposed=total_gfa,
            limit=gfa_allowance,
            passes=total_gfa <= gfa_allowance,
            note=(
                f"FAR {far_cap:.2f}"
                + (
                    f", or the {(rules.min_gfa_allowance_sqft or 0.0):,.0f} sq ft minimum "
                    f"allowance, whichever is greater"
                    if applies_f
                    else f" under HOME at {unit_count} units (no minimum allowance)"
                )
            ),
        )
    ]

    # A check only exists where the city has a limit to check against.
    #
    # `or 0.0` on a rule of None makes the limit ZERO, and the check then fails
    # for any number the user supplies. San José has an R-1 lot-coverage cap
    # and no impervious cap in this ruleset, so a homeowner who cleared FAR and
    # coverage was told "Impervious cover 2,740 / 0 — over", and `clears` went
    # False on a limit that does not exist. Same shape as the empty FAR table
    # bug one level up: a missing rule became the strictest possible rule.
    #
    # An absent limit produces an absent check, and the stated number is
    # carried in a warning so it is visibly recorded rather than silently
    # ignored. `clears` then reflects only limits the city actually imposes.
    if rules.building_coverage is None:
        if building_footprint_sqft is not None:
            warnings.append(
                f"Building footprint recorded as {float(building_footprint_sqft):,.0f} "
                f"sq ft. {jurisdiction} has no lot-coverage ratio in this "
                f"ruleset, so there is no coverage check to clear."
            )
    elif building_footprint_sqft is None:
        checks.append(
            EnvelopeCheck(
                name="Building coverage",
                proposed=0.0,
                limit=lot_area_sqft * (rules.building_coverage or 0.0),
                passes=None,
                note="building footprint not provided",
            )
        )
    else:
        limit = lot_area_sqft * (rules.building_coverage or 0.0)
        checks.append(
            EnvelopeCheck(
                name="Building coverage",
                proposed=float(building_footprint_sqft),
                limit=limit,
                passes=float(building_footprint_sqft) <= limit,
                note=f"{(rules.building_coverage or 0.0):.0%} of lot area",
            )
        )

    if rules.impervious_cover is None:
        if impervious_area_sqft is not None:
            warnings.append(
                f"Impervious cover recorded as {float(impervious_area_sqft):,.0f} "
                f"sq ft. {jurisdiction} has no impervious-cover ratio in this "
                f"ruleset, so there is no impervious check to clear."
            )
    elif impervious_area_sqft is None:
        checks.append(
            EnvelopeCheck(
                name="Impervious cover",
                proposed=0.0,
                limit=lot_area_sqft * (rules.impervious_cover or 0.0),
                passes=None,
                note="impervious area not provided",
            )
        )
    else:
        limit = lot_area_sqft * (rules.impervious_cover or 0.0)
        checks.append(
            EnvelopeCheck(
                name="Impervious cover",
                proposed=float(impervious_area_sqft),
                limit=limit,
                passes=float(impervious_area_sqft) <= limit,
                note=(
                    f"{(rules.impervious_cover or 0.0):.0%} of lot area — driveway, "
                    f"patio, walks and roof all count"
                ),
            )
        )

    # Per-unit FAR percentages. When the caller has not broken GFA out by unit,
    # an even split is an ASSUMPTION and is labelled as one rather than being
    # quietly presented as the answer.
    if per_unit_gfa_sqft:
        per_unit = tuple(
            (g / lot_area_sqft) * 100.0 for g in per_unit_gfa_sqft
        )
    elif unit_count > 1:
        per_unit = tuple(
            ((total_gfa / unit_count) / lot_area_sqft) * 100.0
            for _ in range(unit_count)
        )
        warnings.append(
            "Per-unit FAR was split evenly across units because a per-unit GFA "
            "breakdown was not supplied. The reviewer wants the real split — "
            "supply each unit's gross floor area before this goes on the "
            "application."
        )
    else:
        per_unit = (far_ratio * 100.0,)

    # Subchapter F prose is AUSTIN prose, in both directions.
    #
    # The negative branch is the one that leaked: it fired for every project
    # that is not a single Austin unit, INCLUDING every project in the three
    # other cities, so a San José homeowner was told "Subchapter F does NOT
    # apply at 2 units — leave the Subchapter F section of the application
    # blank". That is Texas zoning and an Austin form, named on a California
    # project, rendered straight into the rail.
    #
    # `applies_f` was already gated on jurisdiction, which made the POSITIVE
    # branch safe and left the else silently unguarded — the shape of half a
    # fix. Saying nothing about Subchapter F outside Austin is the whole
    # correct behaviour there.
    if jurisdiction == "austin":
        if applies_f:
            warnings.append(
                "Subchapter F applies (single unit): the tent envelope starts "
                f"{SUBCHAPTER_F_TENT_START_FT:.0f} ft above grade at the side "
                "setback line and slopes inward at 45°. Elevations must show it."
            )
        else:
            warnings.append(
                f"Subchapter F does NOT apply at {unit_count} units — after HOME "
                "it is single-unit-only. Leave the Subchapter F section of the "
                "application blank; filling it in draws a correction."
            )

    fire_threshold = rules.fire_review_sqft_threshold
    if fire_threshold is not None and total_gfa > fire_threshold:
        warnings.append(
            f"Total {total_gfa:,.0f} sq ft exceeds the "
            f"{fire_threshold:,.0f} sq ft Fire review threshold."
        )

    return EnvelopeResult(
        lot_area_sqft=lot_area_sqft,
        unit_count=unit_count,
        subchapter_f_applies=applies_f,
        checks=tuple(checks),
        far_ratio=far_ratio,
        far_percent=far_ratio * 100.0,
        far_percent_per_unit=per_unit,
        gfa_allowance_sqft=gfa_allowance,
        warnings=tuple(warnings),
    )


# ── Jurisdiction registration ────────────────────────────────────────────────
#
# Austin's numbers, expressed in the shared shape. The module constants above
# stay authoritative and are referenced rather than copied, so there is exactly
# one place each limit is written down.

AUSTIN_ENVELOPE = EnvelopeRules(
    basis="Subchapter F / HOME",
    citation="Austin LDC 25-2 Subchapter F; HOME Phase 1 & 2",
    far_by_units=dict(HOME_FAR_BY_UNITS),
    building_coverage=SUBCHAPTER_F_BUILDING_COVERAGE,
    impervious_cover=SUBCHAPTER_F_IMPERVIOUS_COVER,
    min_gfa_allowance_sqft=SUBCHAPTER_F_MIN_GFA_ALLOWANCE,
    fire_review_sqft_threshold=FIRE_REVIEW_SQFT_THRESHOLD,
    max_units=HOME_MAX_UNITS,
)

register_envelope("austin", AUSTIN_ENVELOPE)
