"""
New York decks — and the energy gate that was unconditionally YES.

Almost everything on `deck_checklist.yaml` was already classified, because
NYC's rejection surface is a filing gate shared across its permit types: the
RDP seal, the asbestos date, the TPP, the LMP and LME filings do not care what
is being built. Two slots are the deck's own, and one condition had no
resolver.

The defect this carries a test for
----------------------------------
`evaluate_nyc_triggers` computes seventeen gates from facts and branched on
`permit_type` nowhere. That is right for five scopes and wrong for the sixth:
the energy gate was `status=YES` unconditionally, so an uncovered deck — which
encloses nothing and has no thermal envelope — was told to produce a tabular
NYCECC analysis.

Same shape as Austin's `else: <addition wording>`, arriving through a status
rather than through prose.

What must NOT be reused from Austin
-----------------------------------
Pools. Austin adopts the 2024 ISPSC; New York adopts none and governs pools
under NYC Building Code §3109. The barrier and bonding provisions are
different code, and citing Austin's here would cite a code New York does not
enforce.

One number is deliberately absent
---------------------------------
DOB's owner-facing Decks page states rail/post spacing of "no more than 5
inches", where the CRC and the ISPSC both use a 4-inch sphere.
`docs/research/nyc_permits.md` flags this as unconfirmed against the governing
Building Code section and says not to assert it, because a wrong guard
dimension is a safety error rather than a paperwork one. Nothing here states
it, and `test_no_guard_dimension_is_asserted` keeps it that way.
"""

from __future__ import annotations

import pytest

from app.builder import drafts
from app.builder.facts import FactSheet, Provenance
from app.builder.jurisdictions import builder_permit_types
from app.builder.project import CONDITION_RESOLVERS, PermitProject
from app.builder.rules.nyc import evaluate_nyc_triggers


def _facts(**kwargs) -> FactSheet:
    sheet = FactSheet()
    for key, value in kwargs.items():
        sheet.set(key, value, Provenance.USER)
    return sheet


def _project(**kwargs) -> PermitProject:
    project = PermitProject.create(jurisdiction="nyc", permit_type="decks")
    for key, value in kwargs.items():
        project.facts.set(key, value, Provenance.USER)
    project.refresh()
    return project


def _gate(key, permit_type="decks", **kwargs):
    triggers = evaluate_nyc_triggers(_facts(**kwargs), permit_type=permit_type)
    return next(t for t in triggers if t.key == key)


def test_decks_is_offered_in_nyc():
    assert "decks" in builder_permit_types("nyc")


# ── the energy gate ──────────────────────────────────────────────────────────


def test_an_uncovered_deck_takes_no_energy_analysis():
    """It encloses nothing. There is no thermal envelope to show."""
    assert _gate("energy", deck_has_roof=False).status == "not_triggered"


def test_roofing_it_brings_the_energy_code_back():
    """
    DOB can reclassify a roofed deck as an additional ROOM.

    That moves the zoning arithmetic and the applicable code provisions
    together — the roof is not a detail.
    """
    assert _gate("energy", deck_has_roof=True).is_triggered


def test_the_energy_gate_is_unknown_until_somebody_answers():
    """Not NO. Nobody has said whether the deck is covered."""
    assert _gate("energy").is_unknown


def test_every_other_scope_still_takes_the_energy_analysis():
    """
    The change must narrow decks and nothing else.

    An unconditional YES was correct for these five; the bug was that it was
    also applied to the sixth.
    """
    for permit_type in ("addition", "adu", "bathroom_remodel",
                        "kitchen_remodel", "garage_conversion"):
        assert _gate("energy", permit_type=permit_type).is_triggered, permit_type


def test_zoning_still_fires_on_a_deck():
    """
    A deck IS a zoning question in New York — rear-yard depth up to 8 ft under
    TPPN 4/03, 3 ft from the side lot lines. Narrowing the energy gate must
    not have narrowed this one.
    """
    assert _gate("zoning").status != "not_triggered"


# ── the pool condition ───────────────────────────────────────────────────────


def test_the_pool_condition_resolves_from_the_shared_fact():
    """
    The FACT is the same fact in both cities — is there a pool.

    What differs is the code each city answers it against, which is why the
    fact is shared and the reasoning is not.
    """
    resolve = CONDITION_RESOLVERS["deck_pool_spa"]
    assert resolve({"pool_in_scope": True}) is True
    assert resolve({"pool_in_scope": False}) is False
    assert resolve({}) is None


def test_the_pool_question_gets_asked():
    assert "pool_in_scope" in set(_project().next_question_keys(limit=40))


def test_a_deck_with_no_pool_is_not_asked_for_pool_compliance():
    slots = {s.id: s for s in _project(pool_in_scope=False).slots}
    assert slots["pool_compliance"].applicability.value == "not_required"


def test_a_deck_with_a_pool_is():
    slots = {s.id: s for s in _project(pool_in_scope=True).slots}
    assert slots["pool_compliance"].applicability.value == "required"


# ── what must not be borrowed from Austin ────────────────────────────────────


def test_the_pool_rationale_cites_new_yorks_code_not_austins():
    """
    Austin adopts the 2024 ISPSC. New York adopts none — §3109 governs.

    Citing the ISPSC here would cite a code the DOB plan examiner does not
    enforce, which is the same failure as quoting Austin's price to a New York
    firm, one layer down.
    """
    rationale = drafts.CAPABILITIES["pool_compliance"].rationale
    assert "3109" in rationale
    assert "ISPSC" in rationale, "the trap should be named, not just avoided"
    assert "adopts no ISPSC" in rationale or "no ISPSC" in rationale


def test_no_guard_dimension_is_asserted():
    """
    DOB's owner-facing page says 5 inches; the CRC and ISPSC say a 4-inch
    sphere. The research flags the 5-inch figure as unconfirmed against the
    governing Building Code section and says not to assert it.

    A wrong guard dimension is a safety error, not a paperwork one.
    """
    text = " ".join([
        drafts.CAPABILITIES["deck_dimensional_compliance"].rationale,
        drafts.CAPABILITIES["pool_compliance"].rationale,
        " ".join(t.reason for t in evaluate_nyc_triggers(_facts(), permit_type="decks")),
    ])
    for forbidden in ("5 inch", "5-inch", "four-inch", "4 inch", "4-inch"):
        assert forbidden not in text.lower(), forbidden


def test_only_a_licensed_professional_designs_a_deck_here():
    """
    New York permits nobody else to. Both deck-specific sheets are sealed
    work, which is why this type drafts almost nothing.
    """
    for slot_id in ("deck_dimensional_compliance", "pool_compliance"):
        capability = drafts.CAPABILITIES[slot_id]
        assert capability.requires_seal is True, slot_id
        assert capability.draftable is False, slot_id


# ── the checklist resolves ───────────────────────────────────────────────────


def test_every_slot_is_classified():
    project = _project()
    unlisted = [s.id for s in project.slots if s.id not in drafts.CAPABILITIES]
    assert not unlisted, unlisted


def test_every_condition_has_a_resolver():
    stuck = [
        s.id for s in _project().slots
        if s.rationale and "no resolver" in s.rationale
    ]
    assert not stuck, stuck


@pytest.mark.parametrize("fact", ["deck_has_roof", "pool_in_scope"])
def test_the_facts_that_decide_things_get_asked(fact):
    assert fact in set(_project().next_question_keys(limit=40))
