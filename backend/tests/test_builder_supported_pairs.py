"""
Which (city, permit type) pairs the builder is allowed to build.

The defect these exist for
--------------------------
`checklist_path_for()` falls back to that city's ADU checklist for any pair the
workflow registry does not know. In the scanner that is correct — the registry
gates the call site first. The builder reused the helper without that gate, so
EVERY pair resolved and most resolved to ADU:

    nyc / interior_remodel  -> nyc/adu_checklist.yaml
    austin / pool_deck      -> austin/adu_checklist.yaml

`nyc/interior_remodel` was a live variant in the conversation matrix. It built
an ADU document list for a Staten Island kitchen job for as long as it existed,
and the matrix passed throughout, because the matrix grades facts and reviews
and never looks at the slot list.

So these tests deliberately iterate EVERY jurisdiction and EVERY offered pair
rather than asserting about Austin. A test written against one city is how the
first version of this shipped.
"""

import pytest

from app.agents.tools.checklist_tools import checklist_path_for
from app.agents.workflows import get_workflow
from app.builder.jurisdictions import (
    UnsupportedJurisdiction,
    UnsupportedPermitType,
    builder_options,
    builder_permit_types,
    offered_jurisdictions,
    require_supported_pair,
    supported_jurisdictions,
)
from app.builder.project import PermitProject
from app.builder.slots import build_slots, checklist_provenance


def offered_pairs() -> list[tuple[str, str]]:
    """
    Every pair with real rules, in every city, whether or not it is on sale.

    Sweeps below use this rather than the launch list on purpose. Austin and
    New York are what a homeowner can pick today; San Francisco and San José
    are still in the tree and still have to stay leak-free while they wait.
    """
    return [
        (slug, pt)
        for slug in sorted(supported_jurisdictions())
        for pt in builder_permit_types(slug)
    ]


def launched_pairs() -> list[tuple[str, str]]:
    """The subset a homeowner can actually start today."""
    return [
        (slug, pt)
        for slug, pt in offered_pairs()
        if slug in offered_jurisdictions()
    ]


def test_there_are_offered_pairs():
    """A guard on the guards: every test below passes vacuously on an empty list."""
    pairs = offered_pairs()
    assert pairs, "no pairs offered — the rules modules did not register"
    assert len({slug for slug, _ in pairs}) == 4


@pytest.mark.parametrize("jurisdiction,permit_type", offered_pairs())
def test_offered_pair_resolves_to_its_own_checklist(jurisdiction, permit_type):
    """
    No offered pair may reach the ADU fallback.

    The assertion is on the REGISTRY rather than on the filename, because the
    fallback and a legitimate ADU mapping produce the same path. San José's
    `jadu` genuinely points at `adu_checklist.yaml` — that is the registry's own
    decision, not a fallback, and asserting `"adu" not in filename` would fail
    on it while passing on a real fallback in a city that happens to be missing.
    """
    spec = get_workflow(jurisdiction, permit_type)
    assert spec is not None, f"{jurisdiction}/{permit_type} is offered but unregistered"

    path = checklist_path_for(jurisdiction, permit_type)
    assert path.name == spec.checklist_filename
    assert path.parent.name != "", "checklist must be namespaced by jurisdiction"
    assert path.exists(), f"{path} is registered but not on disk"


@pytest.mark.parametrize("jurisdiction,permit_type", offered_pairs())
def test_offered_pair_builds_a_real_packet(jurisdiction, permit_type):
    """Every pair the UI can offer must actually create."""
    project = PermitProject.create(jurisdiction, permit_type)
    assert project.slots, f"{jurisdiction}/{permit_type} produced an empty slot list"
    assert project.triggers()
    assert jurisdiction in checklist_provenance(jurisdiction, permit_type)


@pytest.mark.parametrize(
    "jurisdiction,permit_type",
    [
        # The one that shipped: an unregistered type that silently served ADU.
        ("nyc", "interior_remodel"),
        # `interior_remodel` is the checklist FILENAME for kitchen/bathroom
        # remodel. It has never been a permit type in any city.
        ("austin", "interior_remodel"),
        ("san_jose", "interior_remodel"),
        # `pool_deck` is likewise a filename; the type is `decks`.
        ("austin", "pool_deck"),
        # `san_jose/kitchen_remodel` used to sit here. It is offered now, and
        # this list has shrunk once per type added — which is the point of it:
        # a pair leaves only when something deliberately makes it real.
        # Registered in the scanner, deliberately not offered in the builder.
        #
        # `bathroom_remodel` and `kitchen_remodel` used to sit here for a
        # reason that has since been fixed rather than worked around: Austin's
        # review prose was written in the voice of an addition, because the
        # scope wording ended in `else: <addition>`. It is a keyed lookup now
        # and both types are offered, so they have moved to the offered list.
        # Not registered in this city at all.
        ("austin", "jadu"),
        ("san_francisco", "solar_storage"),
        ("", ""),
    ],
)
def test_unoffered_pair_raises_rather_than_falling_back(jurisdiction, permit_type):
    with pytest.raises((UnsupportedPermitType, UnsupportedJurisdiction)):
        require_supported_pair(jurisdiction, permit_type)
    with pytest.raises((UnsupportedPermitType, UnsupportedJurisdiction)):
        build_slots(jurisdiction, permit_type)


def test_unsupported_jurisdiction_still_raises():
    with pytest.raises(UnsupportedJurisdiction):
        require_supported_pair("chicago", "addition")


def test_unsupported_permit_type_names_what_is_offered():
    """
    The error has to be actionable. "Not supported" sends someone to the source;
    "offered there: addition, adu, garage_conversion" answers the question.
    """
    # `jadu`, not `solar_storage`: Austin now offers every permit type its
    # scanner supports, and HOME removed the accessory-use category that a
    # JADU would sit in, so it is the one type Austin genuinely has no analog
    # for. See docs/research/austin_permits.md §6.
    with pytest.raises(UnsupportedPermitType) as exc:
        require_supported_pair("austin", "jadu")
    message = str(exc.value)
    assert "austin" in message
    assert "addition" in message and "garage_conversion" in message


def test_options_payload_matches_the_gate():
    """
    The selector cannot offer a pair that creation would reject, in either
    direction. Two lists that must agree is exactly how the frontend hardcoding
    its own list would rot.

    The comparison is against LAUNCH scope, not rules scope: San Francisco and
    San José have correct rules and are deliberately off the menu, so
    `offered_pairs()` is the wrong side of this equality and
    `launched_pairs()` is the right one. See `test_builder_launch_scope.py`.
    """
    seen: list[tuple[str, str]] = []
    for option in builder_options():
        slug = option["jurisdiction"]
        assert option["label"] and option["label"] != slug, "city label missing"
        assert option["permit_types"], "a city with no types must not be offered"
        for entry in option["permit_types"]:
            require_supported_pair(slug, entry["id"])  # must not raise
            assert entry["label"] and entry["label"] != entry["id"]
            seen.append((slug, entry["id"]))

    assert sorted(seen) == sorted(launched_pairs())


def test_scanner_fallback_is_left_alone():
    """
    The builder's gate must NOT be implemented by removing the shared fallback.

    `checklist_path_for` is the Missing Document Agent's path too, where the
    fallback is deliberate and the workflow registry gates the call site
    upstream. Changing it there would be a fix in the wrong layer.
    """
    path = checklist_path_for("austin", "not_a_permit_type")
    assert path.name == "adu_checklist.yaml"
    assert path.parent.name == "austin"


@pytest.mark.parametrize("jurisdiction,permit_type", offered_pairs())
def test_opening_message_is_jurisdiction_specific(jurisdiction, permit_type):
    """
    The first sentence the user reads must name THEIR city.

    It opened with "I'll build an Austin residential addition permit packet
    with you (`R- 434 Addition & Alterations`)" for every pair, and said
    "Austin runs up to eleven parallel reviews" underneath. Nobody saw it
    because the frontend only ever created Austin additions.

    The matrix's Austin-leak sweep could not have caught this: `opening_message`
    is called by the API route, and the harness replays `respond()`. So the
    check lives here, where it runs against every offered pair.
    """
    from app.agents.jurisdictions import display_name_for
    from app.builder.conversation import opening_message

    project = PermitProject.create(jurisdiction, permit_type)
    message = opening_message(project)

    assert display_name_for(jurisdiction) in message

    if jurisdiction != "austin":
        assert "Austin" not in message
        # Austin's residential addition application. Nothing outside Austin has
        # a form by this number, and no other city's form number is carried
        # anywhere in the registry — so it must not be reintroduced for any of
        # them.
        assert "R- 434" not in message

    # The review count has to be the real one for this city, not a constant.
    assert str(len(project.triggers())) in message
    assert "eleven" not in message.lower()
    assert "nothing can be required" not in message.lower()
    assert "pre-check rather than a guarantee" in message


@pytest.mark.parametrize("jurisdiction,permit_type", offered_pairs())
def test_the_payload_never_carries_another_citys_prose(jurisdiction, permit_type):
    """
    Sweep the strings the PANEL renders, not just the ones chat returns.

    Two Austin sentences reached every city through the payload rather than
    through `respond()`, so the matrix could not see either:

      header       "Austin, TX · residential addition & alteration · R- 434"
      packet panel "Austin rejects partial submittals at intake ..."

    The second is TRUE in Austin and sourced in its checklist header, which is
    why it is registered per city and null elsewhere rather than deleted or
    reworded into a generic claim about a process nobody verified.
    """
    project = PermitProject.create(jurisdiction, permit_type)
    payload = project.to_payload()

    for field in ("jurisdiction_label", "permit_type_label", "intake_note"):
        value = payload.get(field)
        if value and jurisdiction != "austin":
            assert "Austin" not in str(value), f"{field} leaked Austin prose"

    # The assumptions panel. `unit_count` is seeded at creation with a note
    # written once, and it said "Changes whether Subchapter F applies" —
    # Austin's McMansion ordinance, named to New York, San Francisco and San
    # José users. A note attached to a fact at creation cannot mention one
    # city's rule, because creation is where the city is least in evidence.
    for fact in payload["unconfirmed_facts"]:
        blob = f"{fact.get('note') or ''} {fact.get('reading') or ''}"
        assert "Subchapter F" not in blob or jurisdiction == "austin", (
            f"{fact['key']} names Austin's Subchapter F in {jurisdiction}"
        )
        if jurisdiction != "austin":
            assert "Austin" not in blob, f"{fact['key']} leaked Austin prose"
        # And it must read as a sentence, not a variable dump.
        assert "_" not in (fact.get("reading") or ""), (
            f"{fact['key']} reading is a raw key: {fact.get('reading')!r}"
        )

    if jurisdiction == "austin":
        assert payload["intake_note"], "Austin's sourced note went missing"
    else:
        assert payload["intake_note"] is None, (
            "an unsourced intake claim is worse than none — nobody has "
            "verified what this city does with an incomplete filing"
        )


@pytest.mark.parametrize("jurisdiction,permit_type", offered_pairs())
def test_the_questions_never_name_another_city(jurisdiction, permit_type):
    """
    The QUESTIONS leaked too, and nothing was watching them.

    A New York homeowner was told to look up their flood zone by searching
    "Austin flood pro", and asked whether their water bill comes from Austin
    Water. Four prompts carried Austin's maps, thresholds and utility, and
    every city got them verbatim.

    Local knowledge is genuinely useful, so it is not deleted — it moves to
    `FACT_PROMPT_RIDERS`, keyed by city, absent by default.
    """
    from app.builder.project import FACT_PROMPTS, prompt_for

    for key in FACT_PROMPTS:
        text = prompt_for(jurisdiction, key)
        if jurisdiction != "austin":
            assert "Austin" not in text, f"{key} asks a {jurisdiction} user about Austin"
        for other in ("San José", "San Jose", "Title 24", "Form 312"):
            if jurisdiction != "san_jose":
                assert other not in text, f"{key} names {other} in {jurisdiction}"


@pytest.mark.parametrize("jurisdiction,permit_type", offered_pairs())
def test_the_handoff_names_this_city_and_lists_what_is_missing(
    jurisdiction, permit_type
):
    """
    Two failures in one document, both reported by a tester.

    The header was the literal string "Austin, TX · R- 434 Addition &
    Alterations" on every handoff in every city — a New York applicant sent
    their engineer a page headed with a Texas form number.

    Worse, the body said "Nothing outstanding — every required item is
    accounted for" on a packet missing nine documents. `handoff_items` looked
    each slot up in `CAPABILITIES`, which is keyed by Austin's slot ids, and
    SKIPPED anything it could not find. Outside Austin that was almost
    everything: New York matched 0 of 14, San Francisco 1 of 14.
    """
    from app.builder.drafts import handoff_items

    project = PermitProject.create(jurisdiction, permit_type)
    required = [
        s for s in project.slots if s.applicability.value != "not_required"
    ]
    items = handoff_items(project)

    assert required, "no required slots to begin with"
    assert items, (
        f"{jurisdiction}/{permit_type} has {len(required)} required documents "
        f"and the handoff would claim nothing is outstanding"
    )


def test_every_matrix_scenario_uses_an_offered_pair():
    """
    Close the loop that let `interior_remodel` drift.

    The matrix is the builder's own test surface, and it was exercising a pair
    the builder cannot honestly serve. Nothing connected the two, so nothing
    noticed for as long as the scenario existed.
    """
    import json
    from pathlib import Path

    matrix_dir = (
        Path(__file__).parent.parent / "data" / "builder_scenarios" / "matrix"
    )
    files = sorted(matrix_dir.glob("*.json"))
    assert files, "no matrix scenarios found"

    for path in files:
        data = json.loads(path.read_text(encoding="utf-8"))
        slug = data["jurisdiction"]
        for variant in data["variants"]:
            permit_type = variant["permit_type"]
            require_supported_pair(slug, permit_type)  # must not raise
