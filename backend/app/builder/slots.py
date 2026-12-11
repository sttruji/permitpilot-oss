"""
Slots — the list of things a packet needs, derived from the grader's checklist.

This module contains no knowledge of what Austin requires. It reads
`backend/data/checklists/<jurisdiction>/<type>_checklist.yaml` through
`checklist_path_for` — the exact function the Missing Document Agent uses — and
turns each entry into a slot the builder has to fill.

That shared read is the point. The scanner asks "which of these is absent from
the packet?"; the builder asks "which of these do we still have to make?" Same
file, same ids, same severities, opposite direction. A checklist correction
lands on both halves in one commit, and a document the grader will demand can
never be one the builder didn't know to ask for.

What this module deliberately does NOT do is decide whether a conditional item
applies. That answer depends on the project's facts and on which reviews it
triggers, so it lives in `project.py` where both are in hand. Here, a
conditional item becomes a slot with `applicability=UNRESOLVED` and the name of
the condition that would settle it.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional

import yaml

from ..agents.tools.checklist_tools import checklist_path_for
from .jurisdictions import require_supported_pair


def builder_checklist_path(jurisdiction: str, permit_type: str):
    """
    `checklist_path_for`, with the builder's gate in front of it.

    The shared helper falls back to that city's ADU checklist for any pair the
    workflow registry does not know. In the scanner that is correct — the
    registry has already decided the pair exists before the helper is reached.
    The builder had no such gate, so every pair resolved and most resolved to
    ADU. This is that missing gate, and it is the only way this module is
    allowed to reach a checklist.
    """
    require_supported_pair(jurisdiction, permit_type)
    return checklist_path_for(jurisdiction, permit_type)


class SlotState(str, Enum):
    """Where one required item stands."""

    EMPTY = "empty"                 # nothing yet
    ASKED = "asked"                 # the builder has requested it
    DRAFTED = "drafted"             # the builder produced a draft
    PROVIDED = "provided"           # the user supplied the real thing
    CONFIRMED = "confirmed"         # the user checked a draft and accepted it
    NOT_APPLICABLE = "not_applicable"

    @property
    def is_filled(self) -> bool:
        return self in (SlotState.PROVIDED, SlotState.CONFIRMED)

    @property
    def counts_toward_completeness(self) -> bool:
        """
        DRAFTED deliberately does not count.

        Austin rejects partial submittals at intake rather than correcting them
        in review, so "the builder wrote something plausible" is not the same
        as "this packet is ready." A draft nobody has looked at is an unreviewed
        assertion, and treating it as done is how the builder would ship its own
        hallucinations into a submittal.
        """
        return self.is_filled or self is SlotState.NOT_APPLICABLE


class Applicability(str, Enum):
    REQUIRED = "required"
    UNRESOLVED = "unresolved"       # conditional, condition not yet answered
    NOT_REQUIRED = "not_required"


#: Slots the builder can draft on its own from project facts. Everything else
#: needs a designer, a surveyor, an arborist, or a sealed engineer — and saying
#: so plainly, with who to call, is more useful than pretending otherwise.
#:
#: Keep this honest. The temptation is to add sheets here because a model can
#: emit *something* for them; a foundation plan that is not sealed by an
#: engineer is not a foundation plan, it is a liability with linework.
#:
#: This module is a leaf — `drafts.py` imports it, so it cannot import back —
#: which means this list and `drafts.CAPABILITIES` are two places that must
#: agree. They are held together by
#: `test_the_two_draftable_lists_agree`, not by anyone remembering.
DRAFTABLE_SLOT_IDS: frozenset[str] = frozenset(
    {
        "permit_application",       # a form, fillable from facts
        "zoning_tabulations",       # arithmetic, see envelope.py
        "egress_window_schedule",   # a table derived from the window list
        "energy_compliance_iecc",   # an assembly/R-value schedule
        # SCHEMATIC only — a coordination base, never a survey. See
        # `drafts._draft_schematic_site_plan` for what that restriction means.
        "site_plot_plan",
        # The same two sheets under the names other checklists give them.
        # Austin's ADU checklist calls the FAR worksheet
        # `unit_count_far_tabulation`; New York calls the application data
        # `dob_now_job_filing`. Both were unreachable purely because this
        # registry is keyed by slot id and nobody had added the alias — which
        # is why New York drafted nothing at all on any of its five types.
        "unit_count_far_tabulation",
        "dob_now_job_filing",
        # New York's homeowner-side work. Neither is the filed document — the
        # TPP is signed by the RDP and the owner, the PW3 is filed with the job
        # by the Applicant of Record — so both carry
        # `satisfies_requirement=False` and stay on the handoff.
        "tenant_protection_plan",
        "cost_affidavit",
        # Arithmetic on two measurements, and the answer decides whether a
        # below-grade dwelling unit is legal at all. Also not the filed
        # artifact — the RDP's section shows the curb-level relationship and
        # that drawing governs — so it too carries
        # `satisfies_requirement=False`.
        "cellar_basement_determination",
        # The BRIEF for the habitability finding, not the finding. States no
        # thresholds — the repo carries none for New York — so it too stays
        # `satisfies_requirement=False`.
        "habitability_compliance",
        # Austin interior remodel. Both ARE the deliverable — the trade
        # declaration is a field on Austin's own application and the scope of
        # work is a narrative of stated facts — so unlike New York's pair
        # above, these carry `satisfies_requirement=True`.
        "trade_permit_declaration",
        "scope_of_work",
        # The cover half of the same envelope arithmetic, under the name the
        # pool/deck checklist gives it. A deck adds impervious cover without
        # adding floor area, which is why that checklist asks for cover alone.
        "impervious_cover_tabulation",
        # Austin's two electrical permits. The applications are transcription
        # and close their requirement; the service-location site plan is a
        # schematic base and does NOT, same as `site_plot_plan`; and the
        # capacity cross-check names the figures that must agree across four
        # documents we do not hold, so it does not close anything either.
        "electrical_permit_application",
        "aux_power_ep_application",
        "site_plan_service_location",
        "capacity_figures_consistency",
        # A running order rather than a document. New York's solar filing
        # needs the electrical job linked on PW1 before the Alteration is
        # submitted, and discovering that afterwards costs a PAA. Carries
        # `satisfies_requirement=False` — the builder has no job numbers.
        "electrical_related_job_link",
        # San Francisco's two egress sheets, under the names its own
        # checklists give them: `egress_and_light` for a new habitable room in
        # an addition, `conversion_egress` for a converted garage. Same code
        # minimums as `egress_window_schedule` above — 5.7 sq ft, 24", 20",
        # 44" sill are identical in the IRC and the CRC — and like it, both
        # carry `satisfies_requirement=False`, because the net clear opening
        # has to come from the manufacturer's data and we do not hold it.
        "egress_and_light",
        "conversion_egress",
        # The three San Francisco declarations. Each is a STATEMENT rather
        # than a drawing, which is the whole reason the builder can produce
        # them: the facts are ones the applicant has already given.
        #
        # The ADU one is drafted from the stated program and refuses to guess,
        # because State (Gov. Code §66323) and SF Local (Planning Code §207.1)
        # differ on rent control, on §311 notification and on appeal exposure
        # — inferring the program would be inferring the requirements. The
        # JADU one needs no answer at all: San Francisco allows Junior ADUs
        # only under the State program, so there is nothing to choose.
        "adu_program_declaration",
        "jadu_state_program_declaration",
        "conversion_use_statement",
        # The cover-sheet code note. Renders the jurisdiction's own recorded
        # `code_basis` rather than an edition spelled out in the generator —
        # an edition typed into code is a fact that goes wrong while the file
        # sits still, and `test_code_basis_is_not_stale` already fails on a
        # DATE rather than on a diff. Rendering that value inherits the guard.
        "code_basis_2025",
    }
)


@dataclass
class Slot:
    """One required item in a packet under construction."""

    id: str
    name: str
    severity: str
    description: str
    applicability: Applicability
    state: SlotState = SlotState.EMPTY
    #: Condition key from the checklist, when this item is conditional.
    condition: Optional[str] = None
    aliases: tuple[str, ...] = ()
    #: Free text the builder or user attached — a draft, a filename, a note.
    content: Optional[str] = None
    #: Why this slot is in whatever state it is in.
    rationale: str = ""
    #: Who accepted the draft on this slot, if anybody did.
    #:
    #: A FIELD rather than a sentence, because acceptance is a fact two
    #: different surfaces have to agree about and prose is not an interface.
    #: A schematic that has been accepted stays DRAFTED on purpose — it is a
    #: base to redline, not the sheet that gets filed — so "drafted" alone
    #: cannot tell the two apart. The row learned to read the rationale for
    #: the string "accepted by"; the next-action card never did, and told an
    #: applicant their site plan was "drafted and waiting for you to accept
    #: it" for as long as they looked at it, minutes after they had accepted
    #: it, with the row beside it saying so.
    accepted_by: Optional[str] = None

    @property
    def is_draftable(self) -> bool:
        return self.id in DRAFTABLE_SLOT_IDS

    @property
    def blocks_submittal(self) -> bool:
        """
        Would submitting right now get bounced on this slot?

        Only REQUIRED slots block. An UNRESOLVED conditional does not block —
        it is a question, and the chat's job is to ask it. Treating unresolved
        as blocking would make every project look permanently incomplete.
        """
        return (
            self.applicability is Applicability.REQUIRED
            and not self.state.counts_toward_completeness
        )

    def to_payload(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "severity": self.severity,
            "description": self.description.strip(),
            "applicability": self.applicability.value,
            "state": self.state.value,
            "condition": self.condition,
            "draftable": self.is_draftable,
            "blocks_submittal": self.blocks_submittal,
            "content": self.content,
            "rationale": self.rationale,
            "accepted_by": self.accepted_by,
            # Accepted AND still outstanding. The one state prose was carrying
            # on its own: a schematic somebody signed off that is nevertheless
            # not the filed sheet.
            "accepted_but_unsatisfying": bool(
                self.accepted_by and self.state is SlotState.DRAFTED
            ),
        }


def load_checklist(
    jurisdiction: str, permit_type: str
) -> dict[str, Any]:
    """Read the same YAML the Missing Document Agent scores against."""
    path = builder_checklist_path(jurisdiction, permit_type)
    if not path.exists():
        raise FileNotFoundError(
            f"No checklist for ({jurisdiction}, {permit_type}) at {path}. "
            f"The builder cannot invent a document list — register the workflow "
            f"and write the checklist first."
        )
    with path.open("r", encoding="utf-8") as fh:
        return yaml.safe_load(fh) or {}


def build_slots(jurisdiction: str, permit_type: str) -> tuple[Slot, ...]:
    """
    Turn a checklist into the slot list for a fresh project.

    `required: always` becomes REQUIRED. `required: conditional` becomes
    UNRESOLVED and carries its condition key forward, to be settled later
    against project facts.
    """
    data = load_checklist(jurisdiction, permit_type)
    slots: list[Slot] = []

    for entry in data.get("documents", []) or []:
        required = str(entry.get("required", "always")).lower()
        if required == "conditional":
            applicability = Applicability.UNRESOLVED
        elif required in ("never", "not_required"):
            applicability = Applicability.NOT_REQUIRED
        else:
            applicability = Applicability.REQUIRED

        slots.append(
            Slot(
                id=str(entry["id"]),
                name=str(entry.get("name", entry["id"])),
                severity=str(entry.get("severity", "medium")),
                description=str(entry.get("description", "")),
                applicability=applicability,
                condition=entry.get("condition"),
                aliases=tuple(entry.get("aliases", []) or []),
                state=(
                    SlotState.NOT_APPLICABLE
                    if applicability is Applicability.NOT_REQUIRED
                    else SlotState.EMPTY
                ),
            )
        )

    return tuple(slots)


def checklist_provenance(jurisdiction: str, permit_type: str) -> str:
    """
    The path the slot list came from, for display.

    Surfacing this in the UI is not decoration. When someone asks "why is the
    builder demanding a tree survey," the answer should be a file they can open,
    not a model's recollection.
    """
    return str(builder_checklist_path(jurisdiction, permit_type))
