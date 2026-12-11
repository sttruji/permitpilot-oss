"""
No city's drafted sheet may name another city.

This file exists because of a sheet a homeowner actually saw. Walking the San
José builder through a garage conversion produced a Site Plan whose notes read
"Austin requires a to-scale plot plan" and "A revised plot plan must be
re-stamped by Austin Water before the building permit can proceed". Austin
Water has no jurisdiction in California; the second line instructs a San José
applicant to obtain a stamp that does not exist for them.

The generator had no jurisdiction branching at all — the lines were written
when Austin was the only city and stayed unconditional through three more.
Every previous leak of this shape was caught in prompts, reviews or envelope
prose; DRAFTS were never swept, which is the whole lesson: a guard is only
worth what its entry points cover.

Swept by CALLING every draftable slot in every supported city, including the
ones still gated off, rather than by reading the tables. A generator reached
through a slot id nobody listed is exactly the one that leaks.
"""

import json
import re

import pytest

from app.builder.drafts import CAPABILITIES, draft_slot
from app.builder.jurisdictions import builder_permit_types, supported_jurisdictions
from app.builder.project import PermitProject
from app.builder.facts import Provenance


#: What each city calls itself and the bodies only it has.
#:
#: Utilities and agencies, not just the city name — "Austin" alone would have
#: missed a line naming only Austin Water, and that was the more dangerous of
#: the two sentences because it sounds like a generic utility review.
CITY_MARKERS: dict[str, str] = {
    # "Ch. 25-12" is Austin's municipal code, and it reached a San José sheet
    # in a sentence containing no city name at all: "2024 IRC R310 as amended
    # by City Code Ch. 25-12". Markers that only name cities cannot see a leak
    # whose only fingerprint is a code citation.
    "austin": r"\bAustin\b|Subchapter F|\bTCEQ\b|Travis County|Ch\.\s?25-12",
    "nyc": r"\bNYC\b|New York City|\bDOB NOW\b|Con Ed(?:ison)?|\bFDNY\b",
    "san_jose": r"San Jos[eé]|SJPermits|SJePlans|Santa Clara",
    "san_francisco": r"San Francisco|\bSFPUC\b|\bSF Planning\b",
}

#: Facts set on every project before drafting, to open conditional branches.
#:
#: A sweep over empty projects renders only the unconditional prose. That
#: would have caught THIS bug and would miss the next one hiding behind an
#: `if f("...")`, so the sweep states everything it can and drafts from that.
_OPENING_FACTS: dict[str, object] = {
    "lot_area_sqft": 6000.0,
    "existing_gfa_sqft": 1450.0,
    "added_gfa_sqft": 400.0,
    "building_footprint_sqft": 1600.0,
    "impervious_area_sqft": 2400.0,
    "unit_count": 2,
    "year_built": 1968,
    "adds_plumbing": True,
    "adds_electrical_work": True,
    "adds_bedroom": True,
    "adds_bathroom": True,
    "gc_becomes_adu": True,
}


def _pairs() -> list[tuple[str, str]]:
    return [
        (slug, pt)
        for slug in sorted(supported_jurisdictions())
        for pt in builder_permit_types(slug)
    ]


def _rendered(project: PermitProject, slot_id: str) -> str:
    draft = draft_slot(project, slot_id)
    return json.dumps(
        {
            "title": draft.title,
            "blocks": draft.blocks,
            "verify": list(draft.verify_before_submitting or ()),
            "assumptions": list(draft.assumptions or ()),
            "rationale": getattr(draft, "rationale", None),
        },
        default=str,
    )


def test_there_are_drafts_to_sweep():
    """A guard on the guard: the sweep below passes vacuously on an empty list."""
    total = 0
    for slug, pt in _pairs():
        project = PermitProject.create(slug, pt)
        total += sum(
            1 for s in project.slots
            if CAPABILITIES.get(s.id) and CAPABILITIES[s.id].draftable
        )
    assert total > 50, f"only {total} draftable slots found — did the sweep break?"


@pytest.mark.parametrize("jurisdiction,permit_type", _pairs())
def test_no_draft_names_another_city(jurisdiction, permit_type):
    project = PermitProject.create(jurisdiction, permit_type)
    for key, value in _OPENING_FACTS.items():
        project.facts.set(key, value, Provenance.USER)
    project.refresh()

    for slot in project.slots:
        cap = CAPABILITIES.get(slot.id)
        if not (cap and cap.draftable):
            continue
        text = _rendered(project, slot.id)
        for other, pattern in CITY_MARKERS.items():
            if other == jurisdiction:
                continue
            found = re.search(pattern, text)
            assert not found, (
                f"{jurisdiction}/{permit_type} slot {slot.id!r} names "
                f"{other}: {found.group(0)!r}. A sheet the applicant files "
                f"cannot cite another city's agency."
            )


def test_the_site_plan_is_the_one_that_leaked():
    """
    Pinned separately from the sweep above so the original defect keeps its
    own name. The sweep would catch a regression here, but it would report it
    as one of eighty slots rather than as this sheet.
    """
    project = PermitProject.create("san_jose", "garage_conversion")
    project.facts.set("lot_area_sqft", 6000.0, Provenance.USER)
    text = _rendered(project, "site_plot_plan")
    assert "Austin" not in text
    assert "to-scale plot plan" in text, (
        "the generic requirement was dropped along with the Austin sentence"
    )


#: Saying a code does NOT apply here is not citing it.
#:
#: Austin's energy sheet reads "Austin adopts the 2024 IECC under City Code
#: Ch. 25-12. There is no Title 24 or CALGreen path here." That sentence is
#: correct, and it is useful precisely BECAUSE it names the California route —
#: a designer arriving from a California job goes looking for Title 24 and
#: needs to be told it is absent, not left to wonder.
#:
#: The same distinction the scanner draws between a document and a denial of
#: one. A blunt substring check cannot tell an affirmative citation from its
#: negation, and loosening the check to let this through would have let a real
#: leak through with it, so the negation is scoped to the sentence.
_CODE_DENIAL = re.compile(
    r"\b(?:no|not|never|rather than|instead of|unlike|does not|do not|"
    r"is not|are not|has no|have no|there is no|outside)\b",
    re.IGNORECASE,
)


def _is_denied_here(text: str, at: int) -> bool:
    start = max(0, text.rfind(".", 0, at) + 1)
    for opener in ('", "', "\\n"):
        cut = text.rfind(opener, 0, at)
        if cut > start:
            start = cut + len(opener)
    return bool(_CODE_DENIAL.search(text[start:at]))


# ── the code family axis ─────────────────────────────────────────────────────


def test_no_draft_cites_the_wrong_code_family():
    """
    A city name is not the only way a sheet gives away the wrong jurisdiction.

    The egress schedule note read "2024 IRC R310 as amended by City Code Ch.
    25-12" — unconditional, and Austin's. San José reaches the same generator,
    so a California applicant got a schedule citing the International
    Residential Code and a chapter of a Texas city's municipal code. The sweep
    above walked straight past it: the sentence contains no city name, no
    agency, nothing the marker list was looking for.

    `code_family` exists for exactly this distinction and is a required field
    on every JurisdictionSpec, deliberately undefaulted. California cities
    adopt the CRC and Title 24; Austin adopts the IRC; New York has its own
    code entirely. Citing the other family is a wrong, user-facing claim about
    which code the design was checked against.
    """
    from app.agents.jurisdictions import get_jurisdiction

    #: Patterns that belong to ONE code family and are wrong in the others.
    forbidden = {
        "california": (r"\bIRC\b", r"\bIBC\b", r"International Residential"),
        "model_codes": (r"\bCRC\b", r"\bCALGreen\b", r"Title 24"),
        "nyc": (r"\bCRC\b", r"\bIRC\b", r"Title 24", r"\bCALGreen\b"),
    }

    for jurisdiction, permit_type in _pairs():
        family = get_jurisdiction(jurisdiction).code_family
        patterns = forbidden.get(family, ())
        project = PermitProject.create(jurisdiction, permit_type)
        for key, value in _OPENING_FACTS.items():
            project.facts.set(key, value, Provenance.USER)
        project.refresh()

        for slot in project.slots:
            cap = CAPABILITIES.get(slot.id)
            if not (cap and cap.draftable):
                continue
            text = _rendered(project, slot.id)
            for pattern in patterns:
                for found in re.finditer(pattern, text):
                    if _is_denied_here(text, found.start()):
                        continue
                    assert False, (
                        f"{jurisdiction}/{permit_type} slot {slot.id!r} is a "
                        f"{family} jurisdiction but cites {found.group(0)!r}"
                    )


# ── a capability the builder cannot keep ─────────────────────────────────────


@pytest.mark.parametrize("jurisdiction,permit_type", _pairs())
def test_every_draftable_slot_can_actually_be_drafted(jurisdiction, permit_type):
    """
    `CAPABILITIES` says who produces a sheet; `_GENERATORS` actually makes it.
    Nothing tied the two together, so marking San Francisco's slots BUILDER
    declared six documents draftable that raised KeyError on the way to being
    drafted — the UI would offer "Draft it" and the click would fail.

    Asserted by CALLING every draftable slot in every supported city rather
    than by comparing the two dictionaries, because the generators are
    registered through `partial` and by shared function, and a key that exists
    proves nothing about whether it runs.
    """
    from app.builder.drafts import draft_slot

    project = PermitProject.create(jurisdiction, permit_type)
    for key, value in _OPENING_FACTS.items():
        project.facts.set(key, value, Provenance.USER)
    project.refresh()

    for slot in project.slots:
        cap = CAPABILITIES.get(slot.id)
        if not (cap and cap.draftable):
            continue
        draft = draft_slot(project, slot.id)
        assert draft.title, f"{jurisdiction}/{permit_type} {slot.id} drafted no title"
        assert draft.blocks, f"{jurisdiction}/{permit_type} {slot.id} drafted nothing"
