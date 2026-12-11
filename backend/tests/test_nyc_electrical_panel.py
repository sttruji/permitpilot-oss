"""
New York's electrical service / panel upgrade — a different professional, and
a review that does not reach it.

Two gates in `evaluate_nyc_triggers` were written for scopes that file
drawings, and a panel upgrade does not file any.

**Plan examination.** DOB Electrical Plan Review applies at 1000 KVA or above,
or over 600 volts — both far outside residential scope. Unconditional YES told
an owner to elect Standard Plan Review versus Professional Certification, a
decision that is not on their filing at all. It is NO now, with the thresholds
stated.

**Applicant of Record.** The gate was `rdp`, YES unconditionally, with a
comment that there is no owner self-file path in New York. That second half is
still true here and the first half is not: a NYC Licensed Master Electrician
files the ED16A and is the applicant of record. So the gate stays YES — an
owner still cannot self-file — and names the LME instead of a PE or RA.

Getting that distinction wrong in either direction is expensive. Saying "no
professional needed" would be dangerously wrong; saying "you need a PE" sends
somebody to hire one they do not need for this filing.

**The code basis is a leak risk.** The 2025 NYC Electrical Code is NFPA 70-2020
with New York amendments. Article numbering broadly overlaps Austin's 2023 NEC
and San José's CEC, so a citation copied from either is a jurisdiction leak
that reads as correct.
"""

from __future__ import annotations

import pytest

from app.builder import drafts
from app.builder.facts import FactSheet, Provenance
from app.builder.jurisdictions import builder_permit_types
from app.builder.project import PermitProject
from app.builder.rules.nyc import evaluate_nyc_triggers

TYPE = "electrical_panel_upgrade"
OTHER_TYPES = ("addition", "adu", "bathroom_remodel", "kitchen_remodel",
               "garage_conversion", "decks")


def _facts(**kwargs) -> FactSheet:
    sheet = FactSheet()
    for key, value in kwargs.items():
        sheet.set(key, value, Provenance.USER)
    return sheet


def _gate(key, permit_type=TYPE, **kwargs):
    triggers = evaluate_nyc_triggers(_facts(**kwargs), permit_type=permit_type)
    return next(t for t in triggers if t.key == key)


def _project(**kwargs) -> PermitProject:
    project = PermitProject.create(jurisdiction="nyc", permit_type=TYPE)
    for key, value in kwargs.items():
        project.facts.set(key, value, Provenance.USER)
    project.refresh()
    return project


def test_the_type_is_offered():
    assert TYPE in builder_permit_types("nyc")


# ── plan examination does not reach residential scale ────────────────────────


def test_plan_examination_does_not_apply():
    gate = _gate("dob_plan_exam")
    assert gate.status == "not_triggered"
    assert "1000 KVA" in gate.reason
    assert "600 volts" in gate.reason


def test_no_review_type_election_is_offered():
    """
    Standard Plan Review versus Professional Certification is a real and
    consequential election — on filings that HAVE a plan exam. Presenting it
    here invents a decision.
    """
    reason = _gate("dob_plan_exam").reason
    assert "Professional Certification" not in reason or "no Standard" in reason


@pytest.mark.parametrize("permit_type", OTHER_TYPES)
def test_every_other_scope_still_takes_plan_examination(permit_type):
    """The change must narrow this type and nothing else."""
    assert _gate("dob_plan_exam", permit_type=permit_type).is_triggered


# ── who files it ─────────────────────────────────────────────────────────────


def test_the_applicant_of_record_is_the_lme():
    gate = _gate("rdp")
    assert "Licensed Master Electrician" in gate.name
    assert "electrical_lme_filing" in gate.requires_documents


def test_the_owner_still_cannot_self_file():
    """
    The half of the original gate that stays true.

    Narrowing this to "no PE required" must not read as "you can do it
    yourself" — New York permits that for nobody, on any of these types.
    """
    gate = _gate("rdp")
    assert gate.is_triggered
    assert "cannot self-file" in gate.reason


def test_it_says_when_a_design_professional_comes_back():
    """Adding plan work changes the answer, and the reason says so."""
    assert "structural" in _gate("rdp").reason.lower()


@pytest.mark.parametrize("permit_type", OTHER_TYPES)
def test_every_other_scope_still_names_a_design_professional(permit_type):
    gate = _gate("rdp", permit_type=permit_type)
    assert "Registered Design Professional" in gate.name
    assert gate.is_triggered


# ── energy ───────────────────────────────────────────────────────────────────


def test_a_panel_upgrade_takes_no_energy_analysis():
    """It encloses nothing and insulates nothing."""
    assert _gate("energy").status == "not_triggered"


def test_the_deck_energy_branch_still_works():
    """Two scopes now share that if/elif. Neither may swallow the other."""
    assert _gate("energy", permit_type="decks", deck_has_roof=True).is_triggered
    assert _gate("energy", permit_type="decks", deck_has_roof=False).status == (
        "not_triggered"
    )
    assert _gate("energy", permit_type="addition").is_triggered


# ── the code basis is New York's ─────────────────────────────────────────────


def test_the_electrical_rationale_names_new_yorks_code():
    """
    NFPA 70-2020 with NYC amendments — not Austin's 2023 NEC, not the CEC.

    Article numbering overlaps all three, which is what makes a copied
    citation read as correct while being wrong.
    """
    rationale = drafts.CAPABILITIES["panel_schedule_riser"].rationale
    assert "2025 NYC Electrical Code" in rationale
    assert "NFPA 70-2020" in rationale
    assert "2023 NEC" in rationale, "the trap should be named, not just avoided"


def test_con_edison_is_described_as_beside_the_permit_path():
    """
    The structural opposite of Austin.

    Austin Energy is municipal and its service application sits INSIDE the
    permit path; Con Edison is investor-owned and coordinated separately.
    Treating them the same would put a utility approval in the wrong place in
    the sequence.
    """
    rationale = drafts.CAPABILITIES["utility_service_coordination"].rationale
    assert "Con Edison" in rationale
    assert "investor-owned" in rationale
    assert drafts.CAPABILITIES["utility_service_coordination"].producer.name == (
        "AUTHORITY"
    )


# ── the checklist resolves ───────────────────────────────────────────────────


def test_every_slot_is_classified():
    unlisted = [s.id for s in _project().slots if s.id not in drafts.CAPABILITIES]
    assert not unlisted, unlisted


def test_every_condition_has_a_resolver():
    stuck = [
        s.id for s in _project().slots
        if s.rationale and "no resolver" in s.rationale
    ]
    assert not stuck, stuck


def test_the_lme_filing_is_required_once_electrical_scope_is_known():
    """The whole type is electrical work, so this should not stay open."""
    slots = {s.id: s for s in _project(adds_electrical_work=True).slots}
    assert slots["electrical_lme_filing"].applicability.value == "required"
