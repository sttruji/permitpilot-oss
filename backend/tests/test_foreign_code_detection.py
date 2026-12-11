"""
Detecting a packet drawn for another jurisdiction's code stack.

Everything in `code_vocabulary` before `foreign_code_tells` runs outbound — it
rewrites *our* findings so we never cite Title 24 at an Austin builder. Nothing
read the other direction until a generated-packet run on 2026-08-17 found the
hole: a competent California plan set filed in Austin scored a clean report.

The two failure modes pull in opposite directions and both are tested here:

  * **Missing it** is silent. The applicant gets a clean report on drawings
    that demonstrate compliance with a code Texas does not adopt, and finds out
    at review.
  * **Over-firing** is expensive in a different way. Austin genuinely has a
    Seismic Design Category (it is A) and a wind-braced wall can genuinely use
    a hold-down, so a detector keyed on those alone would flag correct packets
    and send people to redraw sheets that were already right.

Hence strong tells fire alone and corroborating tells need a partner.
"""

from __future__ import annotations

import pytest

from app.agents.code_vocabulary import foreign_code_tells


# ── Fires when it should ─────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "corpus",
    [
        "CF1R-ALT Certificate of Compliance, Title 24 Part 6",
        "2022 California Residential Code (CRC)",
        "CALGreen Residential Mandatory Measures checklist attached",
        "Registered with the California Energy Commission data registry",
    ],
)
def test_a_strong_california_tell_fires_alone_in_austin(corpus):
    assert foreign_code_tells(corpus, "austin")


def test_two_corroborating_tells_fire_together_in_austin():
    corpus = (
        "Seismic Design Category D2. Site Class D. "
        "Holdown schedule: Simpson HDU5-SDS2.5 at each shear wall end post."
    )
    tells = foreign_code_tells(corpus, "austin")
    assert len(tells) >= 2


def test_nyc_vocabulary_is_foreign_in_austin():
    assert foreign_code_tells("Filed via DOB NOW, see TR-1 report", "austin")


def test_california_vocabulary_is_foreign_in_nyc():
    """
    NYC is the third answer, not the opposite of Austin. It adopts neither
    California code nor the IRC, so a CF1R is just as foreign there.
    """
    assert foreign_code_tells("Title 24 CF1R compliance certificate", "nyc")


# ── Stays quiet when it should ───────────────────────────────────────────────


def test_a_native_austin_packet_is_clean():
    corpus = (
        "2024 International Residential Code as amended by City Code Ch. 25-12. "
        "Wind bracing per Section R602.10. Ultimate design wind speed 115 mph. "
        "Energy compliance under the 2024 IECC, Climate Zone 2A."
    )
    assert foreign_code_tells(corpus, "austin") == []


def test_one_corroborating_tell_alone_does_not_fire():
    """
    Austin is Seismic Design Category A, so a plan set naming its SDC is doing
    something ordinary. Firing on that alone would flag correct packets.
    """
    corpus = "Seismic Design Category A. Ultimate design wind speed 115 mph."
    assert foreign_code_tells(corpus, "austin") == []


def test_a_holdown_alone_does_not_fire():
    """A wind-braced wall panel can legitimately use a hold-down."""
    corpus = (
        "Braced wall panels per Method CS-WSP. "
        "Hold-down schedule at braced wall panel ends per Detail 5/S2.0."
    )
    assert foreign_code_tells(corpus, "austin") == []


@pytest.mark.parametrize("jurisdiction", ["san_jose", "san_francisco"])
def test_california_vocabulary_is_native_where_california_code_applies(jurisdiction):
    """
    The predicate is "does California code apply here", not "is this Austin".
    San Francisco is California — a CF1R is native there, and flagging it would
    be the same class of confidently-wrong finding in reverse.
    """
    corpus = (
        "CF1R-ALT Certificate of Compliance, Title 24 Part 6. "
        "CALGreen Residential Mandatory Measures. "
        "Seismic Design Category D2 with holdown schedule."
    )
    assert foreign_code_tells(corpus, jurisdiction) == []


def test_an_unknown_jurisdiction_returns_nothing():
    """
    No jurisdiction means no code family, and a detector with no reference
    frame has nothing to compare against. Guessing would invent findings.
    """
    assert foreign_code_tells("Title 24 CF1R", None) == []
    assert foreign_code_tells("Title 24 CF1R", "atlantis") == []


def test_detection_is_case_insensitive():
    assert foreign_code_tells("TITLE 24 PART 6 COMPLIANCE", "austin")


# ── The finding austin_review emits ──────────────────────────────────────────


def _austin_state(text: str) -> dict:
    return {
        "all_pages": [{
            "filename": "p.pdf", "page_number": 1, "sheet_type": "unknown",
            "text": text, "sheet_title": "", "form_number": None,
        }],
        "jurisdiction": "austin",
        "classified_permit_type": "addition",
        "sheet_index": [],
    }


def test_austin_review_flags_a_california_packet():
    from app.agents import austin_review

    result = austin_review.run(_austin_state(
        "CF1R-ALT Certificate of Compliance. Title 24 Part 6. "
        "Seismic Design Category D2. Holdown schedule per S2.0."
    ))
    titles = [f["title"] for f in result["findings"]]
    assert any("another jurisdiction" in t for t in titles)


def test_the_foreign_code_finding_is_critical():
    """
    Every other Austin finding says a document is missing, which costs a review
    cycle. This one says the drawings prove compliance with the wrong code,
    which costs a redraw.
    """
    from app.agents import austin_review

    result = austin_review.run(_austin_state("CF1R Title 24 compliance certificate"))
    finding = next(
        f for f in result["findings"] if "another jurisdiction" in f["title"]
    )
    assert finding["severity"] == "critical"


def test_austin_review_does_not_flag_a_native_packet():
    from app.agents import austin_review

    result = austin_review.run(_austin_state(
        "2024 IRC as amended. Wind bracing per R602.10. 2024 IECC Climate Zone 2A. "
        "Tree survey with critical root zones. Austin Energy BSPA-2026-04471. "
        "FAR 31.1% of lot area. Historic: structure built 1954, not in a district."
    ))
    titles = [f["title"] for f in result["findings"]]
    assert not any("another jurisdiction" in t for t in titles)
