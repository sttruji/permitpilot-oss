"""
New York solar and storage — mostly a question of ORDER.

The research calls this the best-documented NYC type and the one with the most
checkable cross-document structure. Almost everything that goes wrong with it
is sequencing rather than content:

    the electrical job number must be a Related Job on the PW1 tab BEFORE
    the Alteration application is submitted — miss it and a PAA is needed
    before any permit can issue

    the electrical permit must be ISSUED before the GC can request the
    solar work permit

    an FDNY Rooftop Access Variance, where one is needed, must be APPROVED
    before the DOB filing, with its Letter of Acceptance uploaded

    an FDNY Certificate of Approval for a battery must exist before any
    site plan review happens — no COA, no review

None of those is a missing document at the moment it goes wrong. They are
cheap at the desk and expensive after submission, which is exactly what a
document review is for, and why `electrical_related_job_link` is drafted as a
running order rather than left as a line item.

It carries `satisfies_requirement=False`: the builder has no job numbers and
cannot enter them. What it can do is stop somebody discovering the order after
they have filed.
"""

from __future__ import annotations

import pytest

from app.builder import drafts
from app.builder.jurisdictions import builder_permit_types
from app.builder.facts import Provenance
from app.builder.project import CONDITION_RESOLVERS, PermitProject

TYPE = "solar_storage"


def _project(**kwargs) -> PermitProject:
    project = PermitProject.create(jurisdiction="nyc", permit_type=TYPE)
    for key, value in kwargs.items():
        project.facts.set(key, value, Provenance.USER)
    project.refresh()
    return project


def _draft_text(project) -> str:
    draft = drafts.draft_slot(project, "electrical_related_job_link")
    parts = []
    for block in draft.blocks:
        if block["type"] == "table":
            parts += [" ".join(str(c) for c in row) for row in block["rows"]]
        else:
            parts += block.get("lines", [])
    return " ".join(parts)


def test_the_type_is_offered():
    assert TYPE in builder_permit_types("nyc")


def test_new_york_now_offers_every_type_its_scanner_supports():
    """The three missing types are done."""
    from app.agents.workflows import supported_permit_types

    assert set(builder_permit_types("nyc")) == set(supported_permit_types("nyc"))


# ── the sequencing brief ─────────────────────────────────────────────────────


def test_the_filing_order_is_drafted():
    draft = drafts.draft_slot(_project(), "electrical_related_job_link")
    assert draft.blocks
    table = next(b for b in draft.blocks if b["type"] == "table")
    assert len(table["rows"]) >= 5, "the order needs its steps"


def test_the_related_job_link_comes_before_submission():
    """The highest-value single check on this type."""
    text = _draft_text(_project())
    assert "Related Job" in text
    assert "PW1" in text
    assert "BEFORE submitting" in text


def test_the_paa_consequence_is_stated():
    """
    Naming the cost is what makes the ordering land.

    "Do this first" is advice; "or you file a PAA before any permit issues"
    is a reason.
    """
    assert "PAA" in _draft_text(_project())


def test_both_permits_are_named():
    """Two permits, always — and neither substitutes for the other."""
    text = _draft_text(_project())
    assert "Licensed Master Electrician" in text
    assert "general contractor" in text.lower() or "GC" in text


def test_it_does_not_claim_to_close_the_requirement():
    """The builder has no job numbers, so it cannot do the linking."""
    assert drafts.CAPABILITIES[
        "electrical_related_job_link"
    ].satisfies_requirement is False


def test_a_battery_moves_the_order_and_the_brief_says_so():
    """
    The FDNY Certificate of Approval gate sits AHEAD of everything else.

    No COA, no site plan review — so a battery does not add a step at the
    end, it adds one at the front.
    """
    text = _draft_text(_project(has_energy_storage=True))
    assert "Certificate of Approval" in text
    assert "No COA, no review" in text


def test_an_unanswered_battery_question_is_not_read_as_no():
    """Unknown, and the brief says what would change if the answer is yes."""
    text = _draft_text(_project())
    assert "Nobody has said whether a battery" in text


def test_a_stated_no_battery_does_not_raise_the_fdny_gate():
    text = _draft_text(_project(has_energy_storage=False))
    assert "No COA, no review" not in text


# ── the ESS condition ────────────────────────────────────────────────────────


def test_the_ess_condition_resolves_from_the_shared_battery_fact():
    """
    Third city, third body of rules, same fact.

    Austin reads a battery against Austin Energy's DG Plan Review; New York
    reads it against 2022 NYC Fire Code §608 and 3 RCNY §608-01. Whether
    there IS a battery is one question; what it means is not.
    """
    resolve = CONDITION_RESOLVERS["nyc_ess_present"]
    assert resolve({"has_energy_storage": True}) is True
    assert resolve({"has_energy_storage": False}) is False
    assert resolve({}) is None


def test_no_battery_means_no_fdny_certificate_slot():
    slots = {s.id: s for s in _project(has_energy_storage=False).slots}
    assert slots["ess_fdny_certificate_of_approval"].applicability.value == (
        "not_required"
    )


def test_a_battery_requires_it():
    slots = {s.id: s for s in _project(has_energy_storage=True).slots}
    assert slots["ess_fdny_certificate_of_approval"].applicability.value == "required"


def test_the_battery_question_gets_asked():
    assert "has_energy_storage" in set(_project().next_question_keys(limit=40))


# ── the other ordering traps are written down ────────────────────────────────


def test_the_fdny_variance_must_precede_the_dob_filing():
    rationale = drafts.CAPABILITIES["fire_code_access_compliance"].rationale
    assert "TM-5" in rationale
    assert "BEFORE the DOB filing" in rationale


def test_the_abatement_deadline_is_named():
    """
    March 15, and the PW1 question that has to be answered at filing.

    Both are deadlines against the applicant's own filing rather than
    documents anyone prepares for them, which is why this is APPLICANT.
    """
    capability = drafts.CAPABILITIES["solar_tax_abatement"]
    assert "MARCH 15" in capability.rationale.upper()
    assert capability.producer.name == "APPLICANT"


def test_the_racking_must_be_a_listed_assembly():
    rationale = drafts.CAPABILITIES["structural_wind_racking"].rationale
    assert "LISTED" in rationale
    assert drafts.CAPABILITIES["structural_wind_racking"].requires_seal is True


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


@pytest.mark.parametrize(
    "permit_type", ["decks", "electrical_panel_upgrade", "solar_storage"]
)
def test_all_three_new_types_build_a_real_packet(permit_type):
    """A guard on the three of them together, not one at a time."""
    project = PermitProject.create(jurisdiction="nyc", permit_type=permit_type)
    assert project.slots
    assert project.triggers()
