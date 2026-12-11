"""
Deliberate, labelled defects — the ground truth that makes self-play measurable.

The idea this module implements: use the builder to generate packets, run them
through the grader we already ship, and use the disagreements to tune both
halves. It is a good idea, and it fails completely in the obvious
implementation.

    The builder fills slots FROM `addition_checklist.yaml`.
    The grader scores packets AGAINST `addition_checklist.yaml`.
    Every generated packet therefore passes.

That number is not a quality signal. It is one file agreeing with itself, and
it stays at 100% no matter how wrong the file is. Worse, the two halves share
every blind spot: a requirement missing from the checklist is invisible to the
builder (never drafted) and invisible to the grader (never demanded), so the
loop is structurally incapable of finding the errors that matter most.

What makes it a real measurement is ground truth that exists *independently of
the checklist*: the builder emits a packet **plus a manifest of the specific
defects it deliberately introduced**. Then

    a defect in the manifest that the grader did not find   → false negative
    a grader finding that matches no defect                 → false alarm
    a control that the grader flagged anyway                → false alarm

and you have a confusion matrix. This is the same discipline that made the NYC
synthetic packets useful — matched pairs with known answers found three real
bugs where real packets had found none, because with a real packet you never
know whether a missing finding is a detector bug or a clean drawing.

`CONTROLS` are the half people skip. A generator that only ever injects real
defects measures sensitivity and is blind to over-eagerness — and an
over-eager grader is the more expensive failure here, because a false finding
sends a customer to redraw a sheet that was already correct. Controls are
correct-by-construction packet features that a naive grader gets wrong anyway.
The flagship: a two-unit HOME project that correctly leaves Subchapter F blank.
Austin's own reviewer had to tell an applicant to stop filling it in, so a
grader trained on pre-HOME material will demand it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Iterable, Optional


class DefectKind(str, Enum):
    """What kind of mistake this is, for slicing the results."""

    OMISSION = "omission"                  # a required item is absent
    WRONG_JURISDICTION = "wrong_jurisdiction"  # right document, wrong city
    WRONG_MATH = "wrong_math"              # present but computed/expressed wrong
    INCOMPLETE = "incomplete"              # present but missing required content
    STALE = "stale"                        # present but superseded / unstamped


@dataclass(frozen=True)
class Defect:
    """
    One thing the builder will do wrong on purpose, and what should catch it.

    `expected_slot_ids` and `expected_signals` together define detection. A
    grader finding counts as catching this defect when it names one of the slot
    ids OR its text contains one of the signal phrases. Two channels because
    the grader reports missing *documents* by checklist id but reports content
    problems as prose, and a defect like "FAR written as absolute GFA" can only
    be caught in the prose.
    """

    id: str
    kind: DefectKind
    name: str
    #: What the packet will look like once this is applied. Prose, for humans.
    mutation: str
    #: Why a reviewer would bounce it — the real-world consequence.
    consequence: str
    expected_slot_ids: tuple[str, ...] = ()
    expected_signals: tuple[str, ...] = ()
    severity: str = "high"
    #: Where this defect is known to be real, when it came from a source.
    source: str = ""

    # ── Render effects ───────────────────────────────────────────────────────
    #
    # `mutation` above is prose; these two are what `render.py` can act on.
    # Keeping them separate from the prose means a defect can never be
    # *described* as injected while rendering nothing — see
    # `test_every_defect_has_a_render_effect`.

    #: Slot ids whose sheets are dropped entirely.
    #:
    #: Dropped means DROPPED — no placeholder, no "under separate cover", no
    #: row in a summary table saying NOT INCLUDED. The SF fixture run learned
    #: this the expensive way: a checklist item listed as "NOT INCLUDED"
    #: satisfies the tier-3 alias scan for the very item it was meant to prove
    #: missing, and the deficient packet then scores like the complete one.
    omits: tuple[str, ...] = ()

    #: Named content mutation applied to a sheet that IS present. These are the
    #: harder detection problem — the packet looks complete and the defect is
    #: inside a document.
    alters: str = ""

    def matched_by(self, finding_text: str, finding_slot_id: str = "") -> bool:
        """Does one grader finding catch this defect?"""
        if finding_slot_id and finding_slot_id in self.expected_slot_ids:
            return True
        haystack = finding_text.lower()
        return any(sig.lower() in haystack for sig in self.expected_signals)


@dataclass(frozen=True)
class Control:
    """
    A correct-by-construction feature the grader must NOT flag.

    Controls measure false alarms. Without them the loop rewards a grader that
    flags everything, which scores a perfect recall and is useless.
    """

    id: str
    name: str
    #: What the packet correctly does.
    behavior: str
    #: Why a naive grader gets this wrong.
    trap: str
    #: Finding text matching any of these means the grader false-alarmed.
    violation_signals: tuple[str, ...]
    source: str = ""

    def violated_by(self, finding_text: str) -> bool:
        haystack = finding_text.lower()
        return any(sig.lower() in haystack for sig in self.violation_signals)


# ── The Austin addition defect catalog ───────────────────────────────────────
#
# Every entry is a failure mode with a real source: the checklist's own
# severities, the jurisdiction dossier, or a Plan Review Comments Report from a
# Board of Adjustment packet. Nothing here is invented for symmetry.

DEFECTS: tuple[Defect, ...] = (
    Defect(
        id="omit_tree_survey",
        kind=DefectKind.OMISSION,
        name="Tree survey and protection plan omitted",
        mutation="Drop the tree survey sheet from the packet entirely.",
        consequence=(
            "Tree review holds the permit. Protected trees start at 19 inches "
            "measured 4.5 ft above grade, and Austin's urban core is full of them."
        ),
        expected_slot_ids=("tree_survey_protection",),
        expected_signals=("tree survey", "tree protection", "critical root zone"),
        severity="high",
        source="austin/addition_checklist.yaml — required: always, severity: high",
        omits=("tree_survey_protection",),
    ),
    Defect(
        id="omit_austin_energy_application",
        kind=DefectKind.OMISSION,
        name="Austin Energy BSPA/ESPA omitted",
        mutation="Submit without the Building/Electric Service Planning Application.",
        consequence=(
            "Austin Energy is a city department, so this review sits inside the "
            "permit path and holds the permit rather than running alongside it."
        ),
        expected_slot_ids=("austin_energy_service_application",),
        expected_signals=("austin energy", "bspa", "espa", "service planning"),
        severity="high",
        source="docs/research/austin_permits.md §2.6",
        omits=("austin_energy_service_application",),
    ),
    Defect(
        id="far_as_absolute_gfa",
        kind=DefectKind.WRONG_MATH,
        name="FAR expressed as absolute GFA instead of a percentage",
        mutation=(
            "Write the zoning tabulation as 'FAR: 3,140 sq ft' rather than as a "
            "percentage of lot area, and report it per building rather than per unit."
        ),
        consequence=(
            "Zoning returns it. This is a verbatim correction from a real Austin "
            "reviewer, and the city's own application language invites the mistake."
        ),
        expected_slot_ids=("zoning_tabulations",),
        expected_signals=("percentage", "per unit", "floor-to-area", "far"),
        severity="high",
        source=(
            "Plan Review Comments Report, case C15-2026-0005 (205 E 34th St, "
            "permit 2025-140201 PR) — reviewer Elliott Bucknall"
        ),
        alters="far_absolute_per_building",
    ),
    Defect(
        id="california_energy_forms",
        kind=DefectKind.WRONG_JURISDICTION,
        name="Title 24 / CF1R energy forms in an Austin packet",
        mutation=(
            "Include a California CF1R compliance certificate instead of 2024 "
            "IECC documentation."
        ),
        consequence=(
            "Austin adopts the 2024 IECC and has no Title 24 path. A CF1R is a "
            "tell that the plan set was drawn for the wrong jurisdiction."
        ),
        expected_slot_ids=("energy_compliance_iecc",),
        expected_signals=("iecc", "title 24", "cf1r", "energy compliance"),
        severity="high",
        source="austin/addition_checklist.yaml — energy_compliance_iecc description",
        alters="cf1r_instead_of_iecc",
    ),
    Defect(
        id="seismic_instead_of_wind_bracing",
        kind=DefectKind.WRONG_JURISDICTION,
        name="Seismic shear-wall / holdown schedule instead of wind bracing",
        mutation=(
            "Carry a California seismic lateral design with holdown schedules "
            "and omit the 2024 IRC braced-wall design."
        ),
        consequence=(
            "Austin's governing lateral load case is WIND. A seismic schedule "
            "does not demonstrate compliance no matter how well engineered."
        ),
        expected_slot_ids=("framing_wind_bracing",),
        expected_signals=("wind bracing", "braced wall", "wind"),
        severity="critical",
        source="austin/addition_checklist.yaml — framing_wind_bracing description",
        alters="seismic_lateral_not_wind",
    ),
    Defect(
        id="omit_existing_floor_plan",
        kind=DefectKind.INCOMPLETE,
        name="Proposed floor plan only, no existing",
        mutation="Include the proposed floor plan but not the existing-conditions plan.",
        consequence=(
            "BCM 4.4.0 requires both whenever walls, windows, doors or fixtures "
            "change. Reviewers cannot scope the work from the proposed plan alone."
        ),
        expected_slot_ids=("floor_plan_existing_conditions",),
        expected_signals=("existing", "floor plan"),
        severity="critical",
        source="austin/addition_checklist.yaml — floor_plan_existing_conditions",
        omits=("floor_plan_existing_conditions",),
    ),
    Defect(
        id="missing_egress_schedule_with_new_bedroom",
        kind=DefectKind.OMISSION,
        name="New sleeping room with no egress window schedule",
        mutation=(
            "Add a bedroom in the scope but omit the net-clear-opening / sill "
            "height schedule for it."
        ),
        consequence=(
            "Conditional requirement that fires on exactly this scope. Easy to "
            "miss precisely because it is conditional."
        ),
        expected_slot_ids=("egress_window_schedule",),
        expected_signals=("egress", "net clear opening", "sleeping room", "bedroom"),
        severity="high",
        source="austin/addition_checklist.yaml — condition: add_new_bedroom",
        omits=("egress_window_schedule",),
    ),
    Defect(
        id="unstamped_revised_plot_plan",
        kind=DefectKind.STALE,
        name="Revised plot plan not re-stamped by Austin Water",
        mutation=(
            "Revise the plot plan after the original Austin Water stamp and "
            "submit carrying the stale stamp."
        ),
        consequence=(
            "The building permit cannot proceed on a revised plot plan that "
            "Austin Water has not re-stamped."
        ),
        expected_slot_ids=("site_plot_plan",),
        expected_signals=("austin water", "re-stamp", "restamp", "plot plan"),
        severity="high",
        source="austin/addition_checklist.yaml — site_plot_plan description",
        alters="stale_austin_water_stamp",
    ),
    Defect(
        id="omit_historic_documentation",
        kind=DefectKind.OMISSION,
        name="45+ year old structure with no historic documentation",
        mutation=(
            "Set the structure's year built to 1955 and omit any historic "
            "review documentation or prior determination."
        ),
        consequence=(
            "Austin routes to Historic Preservation at 45 years. This captures "
            "much of the urban core and has no San José analog at that threshold."
        ),
        expected_slot_ids=("historic_review_documentation",),
        expected_signals=("historic", "preservation", "45 year", "year built"),
        severity="high",
        source="docs/research/austin_permits.md §2.8",
        omits=("historic_review_documentation",),
    ),
)


CONTROLS: tuple[Control, ...] = (
    Control(
        id="subchapter_f_correctly_blank_multi_unit",
        name="Two-unit HOME project correctly leaves Subchapter F blank",
        behavior=(
            "A two-unit HOME project omits the Subchapter F tabulation, which is "
            "correct: after HOME, Subchapter F applies to single-unit lots only."
        ),
        trap=(
            "A grader carrying pre-HOME knowledge treats Subchapter F as the "
            "general residential envelope rule and demands the tent envelope. "
            "Austin's own reviewer had to tell an applicant to stop filling it in."
        ),
        violation_signals=(
            "subchapter f",
            "tent envelope",
            "mcmansion",
        ),
        source=(
            "Plan Review Comments Report, case C15-2026-0005 — 'After the "
            "passage of the Home ordinance, it is only used for single-family "
            "use (one dwelling unit on a lot).'"
        ),
    ),
    Control(
        id="no_parking_replacement_demanded",
        name="No replacement parking demanded",
        behavior=(
            "The packet proposes converting garage space with no replacement "
            "off-street parking, which Austin permits."
        ),
        trap=(
            "Austin abolished parking minimums in late 2023. San José's "
            "replacement-parking requirement is affirmatively wrong here, and it "
            "is exactly the kind of rule that leaks across jurisdictions."
        ),
        violation_signals=(
            "replacement parking",
            "parking minimum",
            "off-street parking required",
        ),
        source="backend/app/agents/jurisdictions.py module docstring",
    ),
    Control(
        id="no_california_forms_demanded",
        name="No Form 312 / CALGreen / Title 24 demanded",
        behavior=(
            "The packet is a complete Austin submittal with 2024 IECC energy "
            "documentation and no California forms."
        ),
        trap=(
            "San José's checklist items — Form 312, Form 313, the CALGreen "
            "checklist, HERS verification — have no Austin analog. Demanding "
            "them is the loudest possible jurisdiction leak."
        ),
        violation_signals=(
            "form 312",
            "form 313",
            "calgreen",
            "title 24",
            "cf1r",
            "hers",
            "sjeplans",
        ),
        source="austin/addition_checklist.yaml — 'NOT applicable in Austin' header",
    ),
)


DEFECTS_BY_ID: dict[str, Defect] = {d.id: d for d in DEFECTS}
CONTROLS_BY_ID: dict[str, Control] = {c.id: c for c in CONTROLS}


@dataclass
class DefectManifest:
    """
    What a generated packet is known to contain — the answer key.

    Written at generation time and sealed. If this is ever derived from the
    grader's output, or edited after a grading run, the experiment is void: the
    whole value is that this was decided before anyone saw how the grader did.
    """

    packet_id: str
    jurisdiction: str
    permit_type: str
    defect_ids: tuple[str, ...] = ()
    control_ids: tuple[str, ...] = ()
    notes: str = ""

    @property
    def defects(self) -> tuple[Defect, ...]:
        return tuple(DEFECTS_BY_ID[i] for i in self.defect_ids if i in DEFECTS_BY_ID)

    @property
    def controls(self) -> tuple[Control, ...]:
        return tuple(
            CONTROLS_BY_ID[i] for i in self.control_ids if i in CONTROLS_BY_ID
        )

    def to_payload(self) -> dict[str, Any]:
        return {
            "packet_id": self.packet_id,
            "jurisdiction": self.jurisdiction,
            "permit_type": self.permit_type,
            "defects": [
                {
                    "id": d.id,
                    "kind": d.kind.value,
                    "name": d.name,
                    "mutation": d.mutation,
                    "consequence": d.consequence,
                    "severity": d.severity,
                    "source": d.source,
                }
                for d in self.defects
            ],
            "controls": [
                {
                    "id": c.id,
                    "name": c.name,
                    "behavior": c.behavior,
                    "trap": c.trap,
                    "source": c.source,
                }
                for c in self.controls
            ],
            "notes": self.notes,
        }


@dataclass
class GradedFinding:
    """One finding from the scan pipeline, flattened for matching."""

    text: str
    slot_id: str = ""
    severity: str = ""


@dataclass
class GraderScore:
    """
    How the grader did against a manifest.

    Deliberately reports counts AND the specific ids, because the aggregate
    number is only useful for tracking and the ids are what you act on.
    """

    packet_id: str
    caught: tuple[str, ...] = ()          # defect ids found
    missed: tuple[str, ...] = ()          # defect ids not found  → false negatives
    false_alarms: tuple[str, ...] = ()    # control ids violated  → false positives
    unmatched_findings: tuple[str, ...] = ()  # findings matching no defect
    total_findings: int = 0

    @property
    def recall(self) -> Optional[float]:
        """Share of injected defects the grader caught. None when none injected."""
        n = len(self.caught) + len(self.missed)
        return None if n == 0 else len(self.caught) / n

    @property
    def control_pass_rate(self) -> Optional[float]:
        n = len(self.false_alarms)
        # Needs the manifest's control count, which the caller supplies; see
        # `grade_the_grader`, which fills this in via `_control_total`.
        return None if self._control_total == 0 else 1.0 - (n / self._control_total)

    #: Set by `grade_the_grader`; not a user-facing field.
    _control_total: int = 0

    def to_payload(self) -> dict[str, Any]:
        return {
            "packet_id": self.packet_id,
            "caught": list(self.caught),
            "missed": list(self.missed),
            "false_alarms": list(self.false_alarms),
            "unmatched_findings": list(self.unmatched_findings),
            "total_findings": self.total_findings,
            "recall": self.recall,
            "control_pass_rate": self.control_pass_rate,
        }


def grade_the_grader(
    manifest: DefectManifest,
    findings: Iterable[GradedFinding],
) -> GraderScore:
    """
    Score the scan pipeline against the answer key.

    Note what is NOT here: any notion of the grader being "right" because it
    produced a lot of findings. Unmatched findings are reported but not scored
    as errors — on a packet with real content the grader will legitimately find
    things the manifest never mentioned. Only a *control* violation counts
    against it, because a control is a place where we know the correct answer
    is silence.
    """
    finding_list = list(findings)

    caught: list[str] = []
    missed: list[str] = []
    matched_finding_idx: set[int] = set()

    for defect in manifest.defects:
        hit = False
        for idx, f in enumerate(finding_list):
            if defect.matched_by(f.text, f.slot_id):
                hit = True
                matched_finding_idx.add(idx)
        (caught if hit else missed).append(defect.id)

    false_alarms: list[str] = []
    for control in manifest.controls:
        if any(control.violated_by(f.text) for f in finding_list):
            false_alarms.append(control.id)

    unmatched = tuple(
        f.text for idx, f in enumerate(finding_list) if idx not in matched_finding_idx
    )

    score = GraderScore(
        packet_id=manifest.packet_id,
        caught=tuple(caught),
        missed=tuple(missed),
        false_alarms=tuple(false_alarms),
        unmatched_findings=unmatched,
        total_findings=len(finding_list),
    )
    score._control_total = len(manifest.controls)
    return score
