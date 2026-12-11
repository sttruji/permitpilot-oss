"""
The shared vocabulary for "which reviews does this project trigger?", and the
dispatch that asks the right city.

No rules live here. Each city answers for itself in `app/builder/rules/`, and
this module holds only what all of them speak: the three-valued status, the
`ReviewTrigger` record, and the two readers that turn a set of triggers into
questions to ask and documents to require.

Design note — the three-valued status. Every trigger answers YES, NO, or
UNKNOWN, and UNKNOWN is a first-class result rather than a defaulted NO. Most
of these depend on facts about the *parcel* (floodplain, creek proximity, year
built, WUI) that the applicant frequently does not have to hand. Reporting
"Floodplain review: not triggered" when nobody has checked the flood map is how
a builder produces a confident, wrong, and expensive answer. So the UI shows
unknowns as questions to resolve, not as clear.

Austin's eleven reviews lived in this file until 2026-09-24 — it was the first
city and had nothing to be consistent with. They are now in
`app/builder/rules/austin.py` alongside the other three.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Optional

from .facts import FactSheet
from .jurisdictions import trigger_evaluator

YES = "triggered"
NO = "not_triggered"
UNKNOWN = "unknown"


@dataclass(frozen=True)
class ReviewTrigger:
    """One of the eleven disciplines and whether this project hits it."""

    key: str
    name: str
    status: str
    reason: str
    #: What the applicant would have to tell us to resolve an UNKNOWN.
    resolves_with: tuple[str, ...] = ()
    #: Checklist document ids this review makes non-negotiable when triggered.
    requires_documents: tuple[str, ...] = ()

    @property
    def is_unknown(self) -> bool:
        return self.status == UNKNOWN

    @property
    def is_triggered(self) -> bool:
        return self.status == YES


def structure_age_years(
    year_built: Optional[int], today: Optional[date] = None
) -> Optional[int]:
    """Age of the existing structure, or None when the year is unknown."""
    if not year_built:
        return None
    ref = today or date.today()
    return ref.year - int(year_built)


def unresolved_questions(
    triggers: tuple[ReviewTrigger, ...],
) -> tuple[str, ...]:
    """
    Every fact key that would turn an UNKNOWN into a YES or NO.

    De-duplicated and order-preserving, so the chat can walk them in the order
    the reviews are listed rather than in dict order.
    """
    seen: list[str] = []
    for t in triggers:
        if not t.is_unknown:
            continue
        for key in t.resolves_with:
            if key not in seen:
                seen.append(key)
    return tuple(seen)


def required_document_ids(
    triggers: tuple[ReviewTrigger, ...],
) -> frozenset[str]:
    """Checklist document ids made mandatory by the triggered reviews."""
    ids: set[str] = set()
    for t in triggers:
        if t.is_triggered:
            ids.update(t.requires_documents)
    return frozenset(ids)


# ── Dispatch ─────────────────────────────────────────────────────────────────

def evaluate_triggers(
    facts: FactSheet,
    *,
    today: Optional[date] = None,
    jurisdiction: str = "austin",
    permit_type: Optional[str] = None,
) -> tuple[ReviewTrigger, ...]:
    """
    The reviews THIS city runs on THIS project.

    `jurisdiction` defaults to Austin only because every existing caller means
    Austin and passing it everywhere in one change would bury the interesting
    part. It is not a fallback: an unregistered city raises rather than
    quietly answering with Austin's eleven disciplines, which is what this
    function did for every city until now.
    """
    return trigger_evaluator(jurisdiction)(
        facts, today=today, permit_type=permit_type
    )
