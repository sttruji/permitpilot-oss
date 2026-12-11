"""
The readiness score has to stay a number that means something.

Reported as "NYC floors at zero". The diagnosis that fit the symptom — the New
York review agent and the Missing Document agent both deducting for the same
requirement — was real but not sufficient. Measuring the deduction table
against the shipped checklists showed the score saturating in every city:

    nyc/addition          193      austin/addition       172
    nyc/interior_remodel  153      san_jose/addition     146

points of possible deduction, against a scale of 100. So a New York remodel
missing SEVEN of its fourteen documents read 0, and so did one missing all
fourteen. New York only exhausted it fastest, because its process is a filing
gate — RDP seal, LMP, LME, asbestos, LPC, TPP are each genuinely "you cannot
file without this", so eight to ten of its rows are honestly critical. The
severity labels were right. The arithmetic was wrong everywhere.

There were no tests on `readiness_score` at all, which is how it drifted this
far without anyone noticing. These assert on the properties rather than on
particular numbers, so the weights stay tunable.
"""

import pytest

from app.agents import risk_scoring
from app.agents.tools.checklist_tools import _load_checklist

#: `interior_remodel` is NOT one of these on purpose: it is not a registered
#: permit type in any city and resolves to the ADU checklist by fallback, so a
#: test naming it would be asserting on the fallback rather than on New York's
#: interior-remodel list. `kitchen_remodel` is what routes there.
CITIES = [
    ("nyc", "kitchen_remodel"),
    ("nyc", "addition"),
    ("austin", "addition"),
    ("san_jose", "addition"),
    ("san_francisco", "addition"),
]


def _packet(city, permit_type, missing_fraction, confidence=0.85):
    """A checklist-agent finding per document, the first N% of them missing."""
    items = _load_checklist(city, permit_type)
    cutoff = round(len(items) * missing_fraction)
    return [
        {
            "agent": "missing_document",
            "checklist_id": item["id"],
            "title": item["name"],
            "description": "",
            "severity": item.get("severity", "medium"),
            "status": "missing" if i < cutoff else "present",
            "evidence": None,
            "confidence": confidence,
            "applicability": "applies",
        }
        for i, item in enumerate(items)
    ]


def _score(findings):
    return risk_scoring.run({"findings": findings, "all_pages": []})["readiness_score"]


# ── the reported bug ─────────────────────────────────────────────────────────


@pytest.mark.parametrize("city,permit_type", CITIES)
def test_a_half_empty_packet_and_an_empty_one_are_different_numbers(city, permit_type):
    """
    The actual complaint. Both read 0, so the score stopped distinguishing the
    applicant who has half a packet from the one who has none — and half a
    packet is the normal state of a permit application in progress.
    """
    half = _score(_packet(city, permit_type, 0.5))
    empty = _score(_packet(city, permit_type, 1.0))
    assert half > empty, f"{city}/{permit_type}: half={half} empty={empty}"
    assert half > 0, f"{city}/{permit_type} floors a half-complete packet at zero"


@pytest.mark.parametrize("city,permit_type", CITIES)
def test_the_score_falls_step_by_step_as_documents_go_missing(city, permit_type):
    """Strictly monotone, not just non-increasing — every quarter has to move."""
    scores = [
        _score(_packet(city, permit_type, f))
        for f in (0.0, 0.25, 0.5, 0.75, 1.0)
    ]
    assert scores == sorted(scores, reverse=True), f"{city}/{permit_type}: {scores}"
    assert len(set(scores)) == len(scores), (
        f"{city}/{permit_type} cannot tell these apart: {scores}"
    )


@pytest.mark.parametrize("city,permit_type", CITIES)
def test_a_complete_packet_scores_full_marks(city, permit_type):
    assert _score(_packet(city, permit_type, 0.0)) == 100


# ── one requirement, one deduction ───────────────────────────────────────────


def _nyc_review_echo(checklist_id, title, severity="critical"):
    """A review-agent finding about a requirement the checklist also reports."""
    return {
        "agent": "nyc_review",
        "checklist_id": checklist_id,
        "title": title,
        "description": "",
        "severity": severity,
        "status": "missing",
        "evidence": None,
        "confidence": 0.6,
    }


def test_reporting_a_requirement_twice_does_not_deduct_twice():
    """
    "Asbestos Investigation (ACP-5) — missing" from the checklist agent and "No
    asbestos investigation for a pre-1987 building" from the New York review
    agent are one requirement. Before they shared an id they were structurally
    invisible to each other and both deducted.
    """
    base = _packet("nyc", "kitchen_remodel", 0.5)
    echoed = base + [
        _nyc_review_echo(f["checklist_id"], f"review: {f['checklist_id']}",
                         f["severity"])
        for f in base if f["status"] == "missing"
    ]
    assert _score(echoed) == _score(base)


def test_folding_two_reports_keeps_the_stronger_case():
    """
    The other half of charging once. "Strongest" is the larger WEIGHTED
    deduction, not the scarier severity label: the review agent rating New
    York's deck-checklist plumbing row `critical` at 0.6 confidence and 0.75
    agent weight makes a genuinely weaker case than the checklist agent rating
    it `high` at 0.85 and 1.00. Whichever wins, folding must never charge less
    than the larger of the two — that is the direction that would let a packet
    look better for having been reported twice.
    """
    base = _packet("nyc", "decks", 0.5)
    row = next(
        f for f in base
        if f["status"] == "missing" and f["severity"] != "critical"
    )
    echo = _nyc_review_echo(row["checklist_id"], "review: unfileable", "critical")
    out = risk_scoring.run({"findings": base + [echo], "all_pages": []})

    pair = [
        r for r in out["risk_deduction_log"]
        if r["finding_title"] in (row["title"], "review: unfileable")
    ]
    assert len(pair) == 2, "both reports must still appear"
    charged = [r for r in pair if not r.get("note")]
    folded = [r for r in pair if r.get("note")]
    assert len(charged) == 1 and len(folded) == 1, pair
    assert folded[0]["weighted_deduction"] == 0.0
    # The charged one is the larger of the two weighted deductions.
    assert abs(charged[0]["weighted_deduction"]) >= abs(
        folded[0]["base_deduction"]
        * folded[0]["agent_weight"]
        * folded[0]["confidence"]
        * folded[0]["applicability_multiplier"]
    )


def test_the_second_report_still_appears_in_the_report():
    """
    Only the arithmetic dedupes. The review finding carries the sequencing and
    the reason — that the LPC approval must precede the DOB filing — which the
    checklist row does not, so it has to stay visible.
    """
    base = _packet("nyc", "kitchen_remodel", 0.5)
    cid = next(f["checklist_id"] for f in base if f["status"] == "missing")
    echo = _nyc_review_echo(cid, "review: sequencing matters here")
    out = risk_scoring.run({"findings": base + [echo], "all_pages": []})

    titles = [row["finding_title"] for row in out["risk_deduction_log"]]
    assert "review: sequencing matters here" in titles
    folded = next(
        r for r in out["risk_deduction_log"]
        if r["finding_title"] == "review: sequencing matters here"
    )
    assert folded["weighted_deduction"] == 0.0
    assert cid in folded["note"]


def test_duplicates_cannot_make_a_packet_score_higher():
    """
    The first version of this fix scaled each deduction by a denominator summed
    over FINDINGS, so a duplicate inflated it and the packet scored 57 instead
    of 37 — the same packet read better for being reported twice, which is the
    opposite of the bug being fixed. The denominator is over distinct
    requirements now.
    """
    base = _packet("nyc", "kitchen_remodel", 1.0)
    echoed = base + [
        _nyc_review_echo(f["checklist_id"], f"review: {f['checklist_id']}")
        for f in base
    ]
    assert _score(echoed) <= _score(base)


def test_which_agent_reports_first_does_not_change_the_score():
    """
    Deduplicating by keeping whichever finding arrived first would make the
    score depend on agent execution order. The requirement is charged at the
    strongest case any agent made for it.
    """
    base = _packet("nyc", "kitchen_remodel", 0.5)
    cid = next(f["checklist_id"] for f in base if f["status"] == "missing")
    echo = _nyc_review_echo(cid, "review echo")
    assert _score([echo] + base) == _score(base + [echo])


def test_a_review_agent_cannot_invent_a_checklist_row():
    """
    A city review runs against every permit type and cites requirements that
    are not on every checklist — NYC's cellar/basement determination is on the
    ADU and garage-conversion lists and on neither of the others. If citing an
    id were enough to join the document list, a review finding could ADD a row
    to the denominator it is measured against. It has to fall back to an
    absolute deduction instead.
    """
    complete = _packet("nyc", "kitchen_remodel", 0.0)
    assert _score(complete) == 100

    stray = _nyc_review_echo("cellar_basement_determination", "cellar conflict", "high")
    out = risk_scoring.run({"findings": complete + [stray], "all_pages": []})

    charged = next(
        r for r in out["risk_deduction_log"]
        if r["finding_title"] == "cellar conflict"
    )
    assert charged["weighted_deduction"] < 0, (
        "a finding citing a row this checklist does not have stopped counting "
        "entirely, instead of falling back to an absolute deduction"
    )
    assert "note" not in charged, "it was treated as a duplicate of a row that is not there"


# ── quality findings are not a proportion of anything ────────────────────────


def test_a_complete_packet_that_is_wrong_can_still_score_badly():
    """
    The document budget caps what the LIST can cost, not what the packet can.
    Findings about quality — inconsistencies, plan-reading problems, zoning —
    keep their absolute weights and deduct from 100 independently.
    """
    complete = _packet("nyc", "kitchen_remodel", 0.0)
    inconsistent = complete + [
        {
            "agent": "plan_consistency",
            "checklist_id": None,
            "title": f"dimension conflict {i}",
            "description": "",
            "severity": "critical",
            "status": "inconsistent",
            "evidence": None,
            "confidence": 0.9,
        }
        for i in range(8)
    ]
    # Worse than a packet that is missing half its documents but is otherwise
    # coherent, which is the comparison an applicant would actually make.
    assert _score(inconsistent) < _score(_packet("nyc", "kitchen_remodel", 0.5))


def test_a_packet_with_no_findings_at_all_is_not_penalised():
    """No document list means no proportion to take — not a zero."""
    assert _score([]) == 100
