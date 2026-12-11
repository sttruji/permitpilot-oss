"""Regression coverage for city-specific copy emitted after a review/build."""

from types import SimpleNamespace

import pytest

from app.agents import report_generation
from app.builder.drafts import Producer
from app.builder.handoff import _producer_label
from app.builder.project import PermitProject


@pytest.mark.parametrize(
    "jurisdiction,expected,forbidden",
    [
        ("austin", "Texas PE", "New York State"),
        ("nyc", "New York State licensed PE or RA", "Texas PE"),
        ("san_jose", "California licensed engineer or architect", "Texas PE"),
        ("san_francisco", "California licensed engineer or architect", "Texas PE"),
    ],
)
def test_handoff_engineer_credential_matches_project_city(
    jurisdiction, expected, forbidden
):
    project = PermitProject.create(jurisdiction, "addition")
    label = _producer_label(project, Producer.ENGINEER)

    assert expected in label
    assert forbidden not in label


@pytest.mark.parametrize(
    "jurisdiction,city,authority,forbidden",
    [
        (
            "austin",
            "Austin, TX",
            "Austin Development Services Department",
            "San José",
        ),
        (
            "nyc",
            "New York City, NY",
            "NYC Department of Buildings",
            "Austin",
        ),
    ],
)
def test_report_copy_uses_review_jurisdiction(
    monkeypatch, jurisdiction, city, authority, forbidden
):
    captured = {}

    def fake_call_claude(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(content=[SimpleNamespace(text="A useful city-safe summary.")])

    monkeypatch.setattr(report_generation, "call_claude", fake_call_claude)

    result = report_generation.run(
        {
            "review_id": "copy-boundary-test",
            "jurisdiction": jurisdiction,
            "classified_permit_type": "addition",
            "address": "10 Example Street",
            "findings": [],
            "documents": [],
            "all_pages": [],
            "extracted_fields": {},
        }
    )
    report = result["report"]
    system = captured["system"]
    prompt = captured["messages"][0]["content"]

    assert report["jurisdiction"] == jurisdiction
    assert report["jurisdiction_label"] == city
    assert city in system
    assert city in prompt
    assert authority in report["disclaimer"]
    assert forbidden not in system
    assert forbidden not in report["disclaimer"]


def test_legacy_report_prompt_uses_same_city_as_legacy_corpus(monkeypatch):
    captured = {}

    def fake_call_claude(**kwargs):
        captured.update(kwargs)
        return SimpleNamespace(content=[SimpleNamespace(text="Legacy summary.")])

    monkeypatch.setattr(report_generation, "call_claude", fake_call_claude)

    result = report_generation.run(
        {
            "review_id": "legacy-copy-boundary-test",
            "classified_permit_type": "adu",
            "findings": [],
            "documents": [],
            "all_pages": [],
            "extracted_fields": {},
        }
    )

    assert result["report"]["jurisdiction_label"] == "San José, CA"
    assert "San José, CA" in captured["system"]
    assert "Jurisdiction: San José, CA" in captured["messages"][0]["content"]


def test_unknown_jurisdiction_disclaimer_does_not_guess_a_city():
    disclaimer = report_generation._disclaimer("not-a-city")

    assert "your local permitting authority" in disclaimer
    assert "San José" not in disclaimer
    assert "Austin" not in disclaimer
    assert "NYC" not in disclaimer
