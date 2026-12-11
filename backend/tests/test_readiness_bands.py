"""
The band next to the number has to agree with whether the packet can be filed.

Two problems, found after rescaling the readiness score.

**The thresholds no longer matched the distribution.** They were written for a
scale where the score saturated. With the document list scored as a proportion
of an 80-point budget, a packet missing a quarter of its documents lands near
80 — and the old cut called that "High Readiness".

**A number cannot see a blocker.** A packet missing exactly one critical
document scores in the nineties, because it genuinely has almost everything.
It also cannot be filed. No threshold on the score alone can tell those apart,
so the band defers to `correction_risk`, which already knows.

The thresholds had four copies — two backend files at 80/60, the frontend at
80/60, and PermitBuilder at 80/55, already drifting. There is one now, and the
one place that has to restate it across a language boundary is checked here.
"""

import pathlib
import re

import pytest

from app.agents.risk_scoring import (
    _HIGH_READINESS,
    _MEDIUM_READINESS,
    readiness_label,
)

REPO = pathlib.Path(__file__).resolve().parents[2]


# ── the bands themselves ─────────────────────────────────────────────────────


def test_a_complete_packet_reads_high():
    assert readiness_label(100, "Low") == "High Readiness"


def test_missing_a_quarter_of_the_list_is_not_high_readiness():
    """
    The drift the rescale exposed. A packet missing a quarter of its documents
    scores around 80, which the old threshold called ready to file.
    """
    assert readiness_label(80, "Medium") != "High Readiness"
    assert readiness_label(83, "Medium") != "High Readiness"


def test_a_blocker_caps_the_band_however_high_the_score():
    """
    The expensive direction to be wrong in: the applicant reads "High
    Readiness", submits, and the counter rejects it for the one critical
    document that is missing. correction_risk returns High whenever a confirmed
    critical item is missing or inconsistent.
    """
    for score in (90, 94, 99, 100):
        assert readiness_label(score, "High") == "Medium Readiness", score


def test_a_blocker_does_not_promote_a_bad_packet():
    """The cap only ever lowers. A packet at 40 with a blocker stays Low."""
    assert readiness_label(40, "High") == "Low Readiness"


@pytest.mark.parametrize("risk", ["High", "high", "HIGH", "  High  "])
def test_the_cap_does_not_depend_on_how_the_risk_was_spelled(risk):
    assert readiness_label(97, risk) == "Medium Readiness"


@pytest.mark.parametrize("risk", ["moderate", "bogus", "Guarded"])
def test_a_risk_value_we_cannot_read_caps_rather_than_failing_open(risk):
    """
    The column is not constrained, and the dev database already holds a row
    reading `moderate`. An exact match on "High" fails open there — it tells an
    applicant with a blocked packet that it is ready to file, which is the
    expensive direction. "High Readiness" is the claim that needs positive
    evidence; a value this function cannot read is not evidence.
    """
    assert readiness_label(97, risk) == "Medium Readiness"


@pytest.mark.parametrize("risk", [None, "", "   "])
def test_an_absent_risk_is_absent_not_unreadable(risk):
    """
    Distinct from the case above. No risk at all means the caller only has a
    number — a rescan history row — and falls back to the thresholds. Treating
    that as unreadable would cap every such row for no reason.
    """
    assert readiness_label(97, risk) == "High Readiness"


def test_the_band_never_rises_as_the_score_falls():
    order = {"Low Readiness": 0, "Medium Readiness": 1, "High Readiness": 2}
    for risk in (None, "Low", "Medium", "High"):
        ranks = [order[readiness_label(s, risk)] for s in range(100, -1, -1)]
        assert ranks == sorted(ranks, reverse=True), risk


def test_no_correction_risk_falls_back_to_the_thresholds():
    """
    For callers that genuinely only have a number — a rescan history row. It is
    the reading that cannot see blockers, so it is a fallback and not a default.
    """
    assert readiness_label(95) == "High Readiness"
    assert readiness_label(_MEDIUM_READINESS - 1) == "Low Readiness"


# ── the copy that crosses a language boundary ────────────────────────────────


def test_the_frontend_numeric_fallback_matches_the_backend():
    """
    `readinessBand` in the frontend restates these two numbers, because it has
    to colour a score when no label came with it. That is the one copy that
    cannot be removed, so it is checked instead — this exact duplication is
    what drifted to 80/55 in PermitBuilder while the backend said 80/60.
    """
    src = (REPO / "frontend/src/lib/utils.ts").read_text()
    body = src[src.index("export function readinessBand") :]
    body = body[: body.index("\n}")]

    found = [int(n) for n in re.findall(r"score >= (\d+)", body)]
    assert found == [_HIGH_READINESS, _MEDIUM_READINESS], (
        f"frontend readinessBand uses {found}, backend uses "
        f"[{_HIGH_READINESS}, {_MEDIUM_READINESS}]"
    )


@pytest.mark.parametrize(
    "path",
    [
        "backend/app/agents/report_generation.py",
        "backend/app/api/v1/reviews.py",
        "backend/app/api/v1/builder.py",
        "frontend/src/pages/review/ReviewDetail.tsx",
        "frontend/src/pages/builder/PermitBuilder.tsx",
        "frontend/src/pages/dashboard/Dashboard.tsx",
    ],
)
def test_no_module_rebuilds_the_bands_for_itself(path):
    """
    Every one of these files used to carry, or sat next to, its own copy of the
    cut points. They all read the shared one now.
    """
    src = (REPO / path).read_text()
    strays = re.findall(r"(?:score|readiness_score)!?\s*>=\s*(\d+)", src)
    assert not strays, f"{path} compares a readiness score against {strays}"


# ── the label stored inside the report JSON ──────────────────────────────────


def test_every_api_path_that_serves_a_stored_report_refreshes_its_label():
    """
    `readiness_label` is written INTO the report JSON at scan time, so a report
    generated under the old bands keeps asserting them forever. Three endpoints
    serve that JSON and each needed the same refresh — and the one that was
    missed, `GET /reviews/{id}`, is the one the detail page actually renders,
    so the dashboard row said "Medium Readiness" while the banner on the same
    review said "High Readiness".

    Persisted derived data is the trap. This checks the read paths rather than
    the storage, because the storage is not going to stop being a snapshot.
    """
    api = REPO / "backend/app/api/v1"
    offenders = []
    for path in sorted(api.glob("*.py")):
        for n, line in enumerate(path.read_text().splitlines(), 1):
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            serves_report = (
                "report=review.report" in stripped
                or 'report=entry.get("report")' in stripped
                or "generate_report_pdf(review.report" in stripped
            )
            if serves_report:
                offenders.append(f"{path.name}:{n}: {stripped}")
    assert not offenders, (
        "these serve the stored report without refreshing its readiness_label; "
        f"wrap them in with_current_label(): {offenders}"
    )
