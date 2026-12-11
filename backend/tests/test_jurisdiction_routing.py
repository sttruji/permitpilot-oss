"""
Jurisdiction isolation tests.

The failure mode these exist to prevent is not a crash — it's a *confident
wrong answer*: reviewing an Austin packet against California code, or applying
San José's replacement-parking rule in a city that abolished parking minimums.
That kind of bug produces a clean-looking report that sends the user to the
counter with the wrong documents, so it has to be caught here rather than in
the field.
"""

from __future__ import annotations

import json

from pathlib import Path

import pytest

from app.agents import austin_review, jurisdictions as J, kitchen_bath_agent, workflows as W
from app.agents.graph import route_after_entry, unsupported_type_node
from app.agents.policy_retrieval import _resolve_corpus_and_queries
from app.agents.tools.checklist_tools import _load_checklist, checklist_path_for, evaluate_condition
from app.services.pricing import scan_price_cents


# ── jurisdiction normalization ────────────────────────────────────────────────

@pytest.mark.parametrize("raw,expected", [
    ("san_jose", "san_jose"),
    ("San José", "san_jose"),          # accented display name round-trips
    ("SAN JOSE", "san_jose"),
    ("san-jose", "san_jose"),
    ("sj", "san_jose"),
    ("austin", "austin"),
    ("Austin, TX", "austin"),
    ("austin_texas", "austin"),
    ("ATX", "austin"),
])
def test_normalize_accepts_known_spellings(raw, expected):
    assert J.normalize(raw) == expected


@pytest.mark.parametrize("raw", ["portland", "", None, "sacramento", "austin, mn"])
def test_normalize_rejects_unknown(raw):
    """Unknown input must return None so the API can 422 — never a guess."""
    assert J.normalize(raw) is None


# ── registry keying ───────────────────────────────────────────────────────────

def test_jadu_is_california_only():
    """
    JADU availability tracks STATE law, not city preference — which is exactly
    why this test had to be renamed when San Francisco registered.

    Austin's HOME amendments abolished the junior/accessory unit category and
    New York City's Zoning Resolution never had one, so both must stay
    unregistered and must NOT fall back to the San José workflow. California
    does have JADUs, so San Francisco is the first non-San-José jurisdiction
    where the type genuinely applies.

    The old name — `test_jadu_is_san_jose_only` — encoded the two-city
    assumption this whole expansion exists to break. It stated a fact about
    California as though it were a fact about San José, and it would have
    passed right up until the moment it became misleading.
    """
    for offered in ("san_jose", "san_francisco"):
        assert W.get_workflow(offered, "jadu") is not None, offered

    for absent in ("austin", "nyc"):
        assert W.get_workflow(absent, "jadu") is None, absent
        assert W.entry_node_for(absent, "jadu") == W.UNSUPPORTED_ENTRY_NODE, absent


def test_unsupported_type_names_the_other_jurisdiction():
    """A user who picked the wrong city should be told so explicitly."""
    result = unsupported_type_node(
        {"classified_permit_type": "jadu", "jurisdiction": "austin"}
    )
    description = result["findings"][0]["description"]
    assert "Austin" in description
    assert "San José" in description


def test_every_registered_workflow_has_its_artifacts_on_disk():
    """
    A WorkflowSpec pointing at a missing checklist fails the whole
    missing_document agent at runtime; a missing corpus silently drops every
    citation. Both are startup-detectable, so detect them.
    """
    missing = []
    for spec in W.iter_workflow_specs():
        path = checklist_path_for(spec.jurisdiction, spec.permit_type)
        if not path.exists():
            missing.append(f"checklist {spec.jurisdiction}/{spec.permit_type}")
        corpus, _ = _resolve_corpus_and_queries(spec.jurisdiction, spec.permit_type)
        if corpus.parent.parent.exists() and not corpus.exists():
            missing.append(f"corpus {spec.jurisdiction}/{spec.permit_type}")
    assert missing == []


def test_checklists_resolve_under_their_own_jurisdiction_directory():
    """
    The jurisdiction directory is joined by the resolver, not baked into the
    spec, so a spec physically cannot point at another city's checklist.
    """
    for spec in W.iter_workflow_specs():
        path = checklist_path_for(spec.jurisdiction, spec.permit_type)
        assert path.parent.name == J.data_dir_for(spec.jurisdiction)


def test_corpora_resolve_under_their_own_jurisdiction_directory():
    for spec in W.iter_workflow_specs():
        corpus, _ = _resolve_corpus_and_queries(spec.jurisdiction, spec.permit_type)
        assert corpus.parent.name == J.data_dir_for(spec.jurisdiction)


def test_legacy_null_jurisdiction_resolves_to_san_jose():
    """
    Reviews created before the jurisdiction column existed carry NULL. Those
    are San José by definition and must keep working unchanged.
    """
    assert J.data_dir_for(None) == "san_jose"
    assert checklist_path_for(None, "adu").parent.name == "san_jose"


# ── the parking inversion (the motivating bug) ────────────────────────────────

def test_san_jose_non_adu_conversion_can_require_replacement_parking():
    verdict = evaluate_condition(
        "gc_non_adu", "garage_conversion", "family room conversion",
        jurisdiction="san_jose", gc_is_adu=False,
    )
    assert verdict == "applies"


def test_austin_never_requires_replacement_parking():
    """
    Austin abolished off-street parking minimums in late 2023. The San José
    replacement-parking conditional must be affirmatively dropped, not left
    'unknown' — an unknown leaves a phantom item on the report.
    """
    verdict = evaluate_condition(
        "gc_non_adu", "garage_conversion", "family room conversion",
        jurisdiction="austin", gc_is_adu=False,
    )
    assert verdict == "does_not_apply"


def test_austin_checklists_never_require_a_california_artifact():
    """
    Austin runs 2024 I-Codes and the 2023 NEC. No Austin checklist may REQUIRE
    a California artifact.

    Only `name` and `aliases` are checked, because those are the fields with
    teeth: `name` is what the report tells the user to go produce, and
    `aliases` drive the tier-3 alias scan — a "cf1r" alias would actively
    match a California energy form and mark it satisfied. Descriptions are
    prose and legitimately mention California to draw the contrast ("a CF1R
    form indicates a plan set drawn for the wrong jurisdiction"), which is
    useful guidance rather than a defect.
    """
    banned = ("crc ", "title 24", "calgreen", "cf1r", "sjeplans", "form 312",
              "form 313", "hers", "sjpermits", "solarapp", "nem-3")
    offenders = []
    for spec in W.iter_workflow_specs():
        if spec.jurisdiction != J.AUSTIN:
            continue
        for item in _load_checklist(spec.jurisdiction, spec.permit_type):
            fields = [item.get("name", "")] + list(item.get("aliases") or [])
            blob = " ".join(fields).lower()
            for token in banned:
                if token in blob:
                    offenders.append(f"{spec.permit_type}:{item['id']}:{token}")
    assert offenders == []


def test_san_jose_checklists_never_require_an_austin_artifact():
    """The inverse guard — Austin process must not leak into San José."""
    banned = ("ab+c", "austin energy", "dgpa", "espa", "bspa", "subchapter f",
              "austin water", "iecc")
    offenders = []
    for spec in W.iter_workflow_specs():
        if spec.jurisdiction != J.SAN_JOSE:
            continue
        for item in _load_checklist(spec.jurisdiction, spec.permit_type):
            fields = [item.get("name", "")] + list(item.get("aliases") or [])
            blob = " ".join(fields).lower()
            for token in banned:
                if token in blob:
                    offenders.append(f"{spec.permit_type}:{item['id']}:{token}")
    assert offenders == []


# ── California-only findings must not fire outside San José ──────────────────
#
# Regression guard for a real leak found by the live matrix on 2026-07-28: the
# SHARED entry agents were emitting California code-compliance findings on
# Austin packets — "Title 24 lighting compliance language not detected" and
# "Water-conserving fixture (CALGreen / SB 407) note not detected". Austin
# enforces neither code. The checklist and corpus layers were correctly pinned;
# the findings inside the shared agents were not.
#
# Scope detection stays shared (reading a plan for fixtures and wall changes is
# jurisdiction-neutral). Only the code-compliance findings are gated.

# Things that DO NOT EXIST in Austin. A finding mentioning any of these on an
# Austin review is describing a requirement, a form, a portal, or a utility
# relationship that the applicant cannot act on. Must be zero.
_CA_ONLY_PHRASES = (
    "title 24", "calgreen", "sb 407", "cf1r",
    "sjeplans", "sjpermits",
    "form 312", "form 313", "pg&e", "66314",
    "crc r105.2", "title 20", "replacement parking",
    "off-street parking", "solarapp", "nem-3",
    # NOT bare "hers" — it substring-matches "others"/"gathers", the same
    # class of bug as "ess" inside "address".
    "hers verification", "hers rater",
)

# A DIFFERENT and narrower problem: requirements that genuinely exist in both
# cities but are cited to the California code. Egress windows, smoke/CO alarms
# and structural documentation are all required in Austin under the 2024 IRC —
# the advice is sound, the citation is not, and some of the numbers differ
# (California amends the grade-floor egress opening to 5.0 sq ft; the IRC uses
# 5.7 with a 5.0 grade-floor exception).
#
# Fixing this means re-citing each finding per jurisdiction, which is a
# research task per finding rather than a guard. Tracked as a known gap in
# docs/research/austin_permits.md; this test pins the CURRENT extent so it
# can't silently grow.
_CA_CITATION_PREFIXES = ("crc ", "cec ", "cbc ", "cfc ", "cpc ", "cmc ")

# Measured, not guessed — these are the current counts for the probe packets
# below. Lower is better; the test fails only if a count goes UP.
_KNOWN_CITATION_GAP = {
    "kitchen_bath_agent": 3,          # smoke/CO alarms, glazing, structural docs
    "garage_conversion_agent": 3,     # egress, combustion air, durable wood
    "addition_agent": 1,              # egress window
    "decks_agent": 5,                 # the CRC R507 deck family
    "electrical_panel_agent": 2,      # 230.85 disconnect, busbar/backfeed
    "adu_agent": 0,
    "solar_agent": 0,
}

_REMODEL_PAGES = [{
    "text": (
        "KITCHEN REMODEL. Relocate sink and dishwasher. New cabinets, new "
        "recessed lighting throughout. Remove wall between kitchen and dining. "
        "New gas range. Replace bathroom vanity and shower."
    ),
    "sheet_title": "FLOOR PLAN",
    "page_number": 1,
    "filename": "remodel.pdf",
}]


def _finding_blob(result: dict) -> str:
    return " ".join(
        f"{f.get('title', '')} {f.get('description', '')}"
        for f in result.get("findings", [])
    ).lower()


def test_kitchen_bath_agent_suppresses_california_findings_in_austin():
    from app.agents import kitchen_bath_agent

    austin = kitchen_bath_agent.run({
        "jurisdiction": "austin",
        "classified_permit_type": "kitchen_remodel",
        "all_pages": _REMODEL_PAGES,
    })
    blob = _finding_blob(austin)
    leaked = [p for p in _CA_ONLY_PHRASES if p in blob]
    assert leaked == [], f"California-only content leaked into Austin: {leaked}"


def test_kitchen_bath_agent_still_emits_california_findings_in_san_jose():
    """The suppression must not silently gut San José, which is the whole
    reason the checks exist."""
    from app.agents import kitchen_bath_agent

    sj = kitchen_bath_agent.run({
        "jurisdiction": "san_jose",
        "classified_permit_type": "kitchen_remodel",
        "all_pages": _REMODEL_PAGES,
    })
    blob = _finding_blob(sj)
    assert "title 24" in blob
    assert "calgreen" in blob or "sb 407" in blob


@pytest.mark.parametrize("module_name,permit_type,pages", [
    ("adu_agent", "adu", [{"text": "NEW DETACHED ADU 750 SF. Owner occupied."}]),
    ("garage_conversion_agent", "garage_conversion",
     [{"text": "CONVERT GARAGE TO FAMILY ROOM. Existing driveway to remain."}]),
    ("electrical_panel_agent", "electrical_panel_upgrade",
     [{"text": "SERVICE UPGRADE TO 200 AMP. Relocate panel to exterior wall."}]),
    ("addition_agent", "addition",
     [{"text": "PROPOSED 350 SF SINGLE STORY ADDITION. New bedroom."}]),
    ("solar_agent", "solar_storage",
     [{"text": "ROOFTOP PV 7.2 KW DC. 18 modules. Grid tied."}]),
    ("decks_agent", "decks",
     [{"text": "NEW FREESTANDING DECK 180 SF, 18 INCHES ABOVE GRADE."}]),
])
def test_entry_agents_emit_no_california_only_content_in_austin(
    module_name, permit_type, pages
):
    import importlib

    module = importlib.import_module(f"app.agents.{module_name}")
    result = module.run({
        "jurisdiction": "austin",
        "classified_permit_type": permit_type,
        "all_pages": pages,
    })
    blob = _finding_blob(result)
    leaked = [p for p in _CA_ONLY_PHRASES if p in blob]
    assert leaked == [], f"{module_name} leaked into Austin: {leaked}"


def test_austin_garage_conversion_never_mentions_replacement_parking():
    """
    The motivating bug, asserted at the agent level. Austin abolished parking
    minimums in late 2023; neither branch of San José's ADU/non-ADU parking
    fork may fire there — including the passing mention that used to sit in the
    project-type identification finding's description.
    """
    from app.agents import garage_conversion_agent

    result = garage_conversion_agent.run({
        "jurisdiction": "austin",
        "classified_permit_type": "garage_conversion",
        "all_pages": [{"text": "CONVERT GARAGE TO BEDROOM. No driveway change."}],
    })
    blob = _finding_blob(result)
    assert "replacement parking" not in blob
    assert "off-street parking" not in blob


def test_california_citation_gap_does_not_grow():
    """
    Pins the KNOWN, UNFIXED citation gap (see _CA_CITATION_PREFIXES).

    This is not an assertion that the behaviour is correct — it isn't. It's a
    ratchet: the count may go DOWN as findings are re-cited per jurisdiction,
    but it must not go up. A new California-cited finding added to a shared
    agent should fail here and force the author to decide what Austin's
    equivalent citation is.
    """
    import importlib

    probes = {
        "kitchen_bath_agent": ("kitchen_remodel", _REMODEL_PAGES),
        "garage_conversion_agent": ("garage_conversion",
                                    [{"text": "CONVERT GARAGE TO BEDROOM WITH BATHROOM. "
                                              "Raised floor over slab. Existing furnace to remain."}]),
        "addition_agent": ("addition", [{"text": "PROPOSED 350 SF ADDITION. New bedroom."}]),
        "decks_agent": ("decks", [{"text": "NEW ATTACHED DECK 400 SF, 48 INCHES ABOVE GRADE "
                                           "WITH STAIRS AND HOT TUB."}]),
        "electrical_panel_agent": ("electrical_panel_upgrade",
                                   [{"text": "SERVICE UPGRADE TO 200 AMP WITH EV CHARGER AND SOLAR."}]),
        "adu_agent": ("adu", [{"text": "NEW DETACHED ADU 750 SF."}]),
        "solar_agent": ("solar_storage", [{"text": "ROOFTOP PV 7.2 KW DC GRID TIED."}]),
    }

    regressions = []
    for module_name, (permit_type, pages) in probes.items():
        module = importlib.import_module(f"app.agents.{module_name}")
        result = module.run({
            "jurisdiction": "austin",
            "classified_permit_type": permit_type,
            "all_pages": pages,
        })
        count = sum(
            1 for f in result.get("findings", [])
            if any(p in f"{f.get('title','')} {f.get('description','')}".lower()
                   for p in _CA_CITATION_PREFIXES)
        )
        budget = _KNOWN_CITATION_GAP[module_name]
        if count > budget:
            regressions.append(f"{module_name}: {count} > budget {budget}")

    assert regressions == [], (
        "California-cited findings increased on Austin reviews: "
        + "; ".join(regressions)
    )


# ── graph routing ─────────────────────────────────────────────────────────────

def test_austin_packets_detour_through_austin_review():
    assert route_after_entry({"jurisdiction": "austin"}) == "austin_review"


@pytest.mark.parametrize("state", [
    {"jurisdiction": "san_jose"},
    {},                        # legacy review, no jurisdiction recorded
    {"jurisdiction": None},
])
def test_non_austin_packets_go_straight_to_missing_document(state):
    assert route_after_entry(state) == "missing_document"


def test_austin_review_is_a_noop_for_san_jose():
    """
    Belt-and-braces: even called directly, the node must not write Austin
    findings or atx_* flags onto a San José review.
    """
    result = austin_review.run({
        "jurisdiction": "san_jose",
        "classified_permit_type": "garage_conversion",
        "all_pages": [{"text": "protected heritage tree impervious cover subchapter f"}],
    })
    assert result.get("findings", []) == []
    assert not any(k.startswith("atx_") for k in result)


# ── austin_review detection ───────────────────────────────────────────────────

_AUSTIN_PAGES = [{
    "text": (
        "PROPOSED GARAGE CONVERSION TO BEDROOM. Existing residence built in 1968. "
        "New exterior wall at garage door opening. Existing live oak 28 inch "
        "diameter. Total conditioned area 2,150 sq ft."
    ),
    "sheet_title": "FLOOR PLAN",
    "page_number": 1,
    "filename": "packet.pdf",
}]


def test_austin_review_detects_tree_and_historic_signals():
    result = austin_review.run({
        "jurisdiction": "austin",
        "classified_permit_type": "garage_conversion",
        "all_pages": _AUSTIN_PAGES,
        "sheet_index": ["FLOOR PLAN"],
    })
    assert result["atx_protected_tree_present"] is True
    assert result["atx_structure_45_years_or_older"] is True   # 1968 ≤ 1981
    assert result["atx_exterior_envelope_change"] is True


def test_austin_review_does_not_flag_missing_trees_when_trees_are_shown():
    """The tree finding fires on ABSENCE. A packet that shows tree data must
    not be told it's missing tree data."""
    result = austin_review.run({
        "jurisdiction": "austin",
        "classified_permit_type": "garage_conversion",
        "all_pages": _AUSTIN_PAGES,
    })
    titles = [f["title"] for f in result["findings"]]
    assert not any("No tree information" in t for t in titles)


def test_austin_review_flags_absent_tree_data_on_site_disturbing_work():
    result = austin_review.run({
        "jurisdiction": "austin",
        "classified_permit_type": "addition",
        "all_pages": [{"text": "PROPOSED ADDITION. New foundation and framing."}],
    })
    titles = [f["title"] for f in result["findings"]]
    assert any("No tree information" in t for t in titles)


def test_austin_interior_garage_conversion_window_does_not_invent_site_disturbance():
    result = austin_review.run({
        "jurisdiction": "austin",
        "classified_permit_type": "garage_conversion",
        "all_pages": [{
            "text": (
                "INTERIOR PARTIAL GARAGE CONVERSION. New exterior window. "
                "Existing slab and building footprint remain unchanged."
            )
        }],
    })
    titles = [f["title"] for f in result["findings"]]
    assert result["atx_exterior_envelope_change"] is True
    assert not any("No tree information" in title for title in titles)
    assert "tree" not in result["atx_review_disciplines"]


def test_nyc_kitchen_bath_findings_do_not_describe_san_jose_routing_or_crc():
    result = kitchen_bath_agent.run({
        "jurisdiction": "nyc",
        "classified_permit_type": "bathroom_remodel",
        "all_pages": [{
            "text": "Bathroom remodel. Widen load-bearing wall opening."
        }],
        "sheet_index": [],
    })
    blob = " ".join(
        f"{finding['title']} {finding['description']}"
        for finding in result["findings"]
    )
    assert "SJPermits" not in blob
    assert "SJePlans" not in blob
    assert "San José" not in blob
    assert "CRC " not in blob
    assert "New York State PE or RA" in blob


def test_deep_tier_vision_prompts_do_not_send_california_code_to_austin():
    """The light tier was clean while deep still leaked.

    The vision agents hard-code San José's code vocabulary into the system
    prompt — "San José reviewers expect", CRC citations, "Seismic Design
    Category D2", Title 24 / CF1R-ADD. On an Austin deep scan that produced
    findings like "Title 24 notes not shown" for a code Texas does not adopt.
    """
    from app.agents import addition_plan, garage_conv_plan

    for module in (addition_plan, garage_conv_plan):
        austin = module._system_for("austin")
        for banned in ("Title 24", "CF1R", "San José", "CRC ", "Seismic Design Category"):
            assert banned not in austin, f"{module.__name__} leaks {banned!r} to Austin"
        assert "IRC R" in austin and "Austin" in austin

        # San José is untouched, and a legacy NULL jurisdiction still gets it.
        san_jose = module._system_for("san_jose")
        assert "San José" in san_jose and "CRC " in san_jose
        assert module._system_for(None) == san_jose


def test_every_deep_tier_prompt_is_clean_for_austin():
    """The 2026-07-29 fix covered two agents; four others still leaked.

    `addition_plan` and `garage_conv_plan` each carried a private copy of the
    swap table, so fixing them did nothing for `decks_plan`,
    `kitchen_bath_plan`, `solar_site_plan` or `electrical_panel_plan` — those
    had no jurisdiction guard at all and sent CRC/CEC/"San José reviewers
    expect" to the vision model on Austin packets.

    This enumerates every deep-tier prompt rather than naming two, so a new
    vision agent carrying California vocabulary fails here instead of in a
    customer's report.

    2026-08-01: enumerating "every deep-tier prompt" was itself only true of
    the vision agents, which keep their prompts in `app/agents/`. Three more
    lived one directory down in `app/agents/tools/` and were never listed —
    `retrieval_tools` ("a San José residential permit policy assistant"),
    `site_plan_tools` ("a San José ADU permit reviewer") and
    `consistency_tools` ("a San José ADU permit plan reviewer"). All three ran
    unmodified on every Austin deep scan. They are parameterized by reviewer
    label now, so each is built here with Austin's label and checked.
    """
    from app.agents.code_vocabulary import (
        for_jurisdiction, residual_california_tokens,
    )
    from app.agents import (addition_plan, garage_conv_plan, decks_plan,
                            kitchen_bath_plan, solar_site_plan,
                            electrical_panel_plan)
    from app.agents.tools.consistency_tools import _consistency_system
    from app.agents.tools.retrieval_tools import _synthesis_system
    from app.agents.tools.site_plan_tools import _site_plan_system

    atx = "Austin, TX"

    prompts = {
        "addition_plan": addition_plan._SYSTEM,
        "garage_conv_plan": garage_conv_plan._SYSTEM,
        "decks_plan/attached": decks_plan._build_system_prompt(True, True, True),
        "decks_plan/freestanding": decks_plan._build_system_prompt(False, False, False),
        "kitchen_bath_plan/kitchen": kitchen_bath_plan._KITCHEN_SYSTEM,
        "kitchen_bath_plan/bathroom": kitchen_bath_plan._BATHROOM_SYSTEM,
        "solar_site_plan/rooftop": solar_site_plan._ROOFTOP_SYSTEM,
        "solar_site_plan/ground": solar_site_plan._GROUND_MOUNT_SYSTEM,
        "electrical_panel_plan": electrical_panel_plan._SYSTEM,
        "retrieval_tools/synthesis": _synthesis_system(atx),
        "site_plan_tools": _site_plan_system(atx),
        "consistency_tools": _consistency_system(atx),
    }

    for name, prompt in prompts.items():
        leaks = residual_california_tokens(for_jurisdiction(prompt, "austin"))
        assert not leaks, f"{name} leaks {leaks} into an Austin prompt"

        # San José must be the untouched identity case, including legacy NULL.
        assert for_jurisdiction(prompt, "san_jose") == prompt
        assert for_jurisdiction(prompt, None) == prompt


def test_addition_agent_findings_carry_no_california_code_on_austin():
    """The prompts were only half of it — finding *text* leaked too.

    addition_agent stated "San José is in Seismic Design Category D2", "CRC
    R310" and "the San José Fire Code" unconditionally. Those strings are what
    the customer actually reads, and Austin is wind-governed and on the IRC.
    Two findings (SFHP, NFPA 13D sprinklers) have no Austin analogue at all and
    must disappear rather than be reworded — austin_review.py owns Austin's
    envelope controls and its >3,600 sq ft Fire Prevention referral.
    """
    from app.agents.addition_agent import run
    from app.agents.code_vocabulary import residual_california_tokens

    text = ("proposed second story addition over existing first floor. "
            "new master bedroom and bath. addition 800 sq ft. "
            "total floor area 4200 sq ft after addition.")
    pages = [{"page_number": 1, "text": text, "page_type": "floor_plan"}]

    def findings(juris):
        return run({"all_pages": pages, "jurisdiction": juris}).get("findings", [])

    austin = findings("austin")
    for f in austin:
        blob = f"{f['title']} {f.get('description', '')}"
        assert not residual_california_tokens(blob), \
            f"Austin finding leaks California code: {f['title']}"

    # San José keeps the findings that only make sense there.
    sj_titles = " | ".join(f["title"] for f in findings("san_jose"))
    atx_titles = " | ".join(f["title"] for f in austin)
    assert "SFHP" in sj_titles and "SFHP" not in atx_titles
    assert "sprinklers" in sj_titles and "sprinklers" not in atx_titles


def test_permit_office_address_is_not_a_project_address_conflict():
    """We reported the City of Austin's own address as the applicant's.

    City forms carry the permitting authority's address on their letterhead, so
    any packet containing a blank application picks it up. On case C15-2022-0004
    (1012 Shelley Ave) we told the applicant their address conflicted with
    "6310 Wilhelmina Delco Drive" — the Austin Permitting and Development
    Center, verified on p.2 of their own submittal.
    """
    from app.agents.tools.extraction_tools import cross_check_field

    def occ(v, p=1):
        return {"field": "address", "value": v, "filename": "pkt.pdf",
                "page_number": p, "normalized": v.lower()}

    r = cross_check_field("address", [
        occ("1012 Shelley Avenue"), occ("6310 Wilhelmina Delco Drive", 2)])
    assert r["consistent"], "permit-office address must not create a conflict"
    assert any("agency address" in d for d in r["dropped"])

    # San José's permit center too — this is not an Austin-only problem.
    r = cross_check_field("address", [
        occ("48 Loma Verde Ave"), occ("200 E Santa Clara St", 2)])
    assert r["consistent"]


def test_garbled_ocr_is_not_presented_as_an_address():
    """Large-format sheets fuse text runs; we showed the wreckage to the user.

    "207 e 34principal house 3306 grooms street" was reported as one of the
    applicant's addresses. A digit fused to letters, or two street numbers in
    one value, means extraction failed — not that the packet disagrees.
    """
    from app.agents.tools.extraction_tools import cross_check_field

    def occ(v, p=1):
        return {"field": "address", "value": v, "filename": "pkt.pdf",
                "page_number": p, "normalized": v.lower()}

    r = cross_check_field("address", [
        occ("205 E 34th Street"),
        occ("207 e 34principal house 3306 grooms street", 5)])
    assert r["consistent"]
    assert any("garbled" in d for d in r["dropped"])


def test_a_real_address_conflict_is_still_reported():
    """The suppressions above must not blind the check to actual conflicts."""
    from app.agents.tools.extraction_tools import cross_check_field

    def occ(v, p=1):
        return {"field": "address", "value": v, "filename": "pkt.pdf",
                "page_number": p, "normalized": v.lower()}

    r = cross_check_field("address", [
        occ("1012 Shelley Avenue"), occ("48 Loma Verde Ave", 3)])
    assert not r["consistent"]
    assert len(r["unique_values"]) == 2

    # Two near-identical street numbers stay a conflict: in a real submittal
    # that is precisely the typo that triggers a correction cycle.
    r = cross_check_field("address", [
        occ("205 E 34th Street"), occ("203 E 34th Street", 4)])
    assert not r["consistent"]


def test_austin_review_publishes_multi_unit_for_downstream_agents():
    """field_validator needs the unit count to avoid a wrong inconsistency.

    A three-unit HOME project legitimately has three different floor areas.
    Reporting "1274 vs 470 vs 1017" and instructing the applicant that "all
    documents must use the same value" is actively wrong advice, so the flag
    has to reach field_validator, which runs downstream of austin_review.
    """
    from app.agents.austin_review import run

    pages = [{"page_number": 1, "page_type": "floor_plan",
              "text": ("three unit residential project under the HOME "
                       "amendments. unit a 1274 sf, unit b 470 sf, "
                       "unit c 1017 sf.")}]
    out = run({"all_pages": pages, "jurisdiction": "austin",
               "permit_type": "adu"})
    assert out.get("atx_multi_unit") is True

    single = [{"page_number": 1, "page_type": "floor_plan",
               "text": "detached accessory dwelling unit, 470 sf."}]
    out = run({"all_pages": single, "jurisdiction": "austin",
               "permit_type": "adu"})
    assert not out.get("atx_multi_unit")


def test_code_section_numbers_do_not_trigger_form_302():
    """A bare "302" signal made unrelated code sections demand Form 302.

    Word boundaries already stop "R302" matching, but a standalone 302 is a
    section number in several unrelated systems. On the Riverside ADU plan set
    it hit "uniform administrative code section 302.9" and "ACI 302.2R-06" — a
    concrete finishing standard — while "form 302" appeared nowhere. Widening
    the corpus turned that from rare to reliable, which is how it surfaced.
    """
    from app.agents.tools.checklist_tools import evaluate_condition

    concrete_note = (
        "for additional information, see american concrete institute, "
        "aci 302.2r-06. fuel modification per uniform administrative code "
        "section 302.9. wall assembly per crc r302.6."
    )
    assert evaluate_condition(
        "new_address_needed", "adu", concrete_note, jurisdiction="san_jose"
    ) != "applies"

    # The real signal still works.
    assert evaluate_condition(
        "new_address_needed", "adu", "submit form 302 address assignment request",
        jurisdiction="san_jose",
    ) == "applies"


def _far_finding(pages):
    result = austin_review.run({
        "jurisdiction": "austin",
        "classified_permit_type": "adu",
        "all_pages": pages,
    })
    return next(
        (f for f in result["findings"] if "FAR / impervious" in f["title"]), None
    )


def test_subchapter_f_is_not_demanded_of_a_multi_unit_home_project():
    """Post-HOME, Subchapter F governs only one dwelling unit on a lot.

    An Austin reviewer told the applicant in C15-2026-0005 verbatim that the
    Subchapter F section "should not be filled out" for a three-unit project.
    Demanding it is a confidently wrong finding, not a harmless extra.
    """
    finding = _far_finding([{
        "text": (
            "THREE-UNIT RESIDENTIAL. BLDG 1 UNIT A & UNIT B. Home ordinance "
            "compliance. Proposed use: three-unit residential."
        ),
    }])
    assert finding is not None, "tabulation is still required whatever the unit count"
    assert "does NOT apply" in finding["description"]
    assert "0.65" in finding["description"]


def test_subchapter_f_still_applies_to_a_single_unit_project():
    finding = _far_finding([{
        "text": "PROPOSED DETACHED ADDITIONAL UNIT. Single family residence.",
    }])
    assert finding is not None
    assert "McMansion" in finding["description"]
    assert "tent" in finding["description"]


def test_fire_review_threshold_uses_largest_plausible_sqft():
    result = austin_review.run({
        "jurisdiction": "austin",
        "classified_permit_type": "addition",
        "all_pages": [{"text": "Existing 1,200 sq ft. Proposed total 4,100 sq ft."}],
    })
    titles = [f["title"] for f in result["findings"]]
    assert any("Fire Prevention review triggered" in t for t in titles)


def test_solar_ground_mount_flags_building_permit_requirement():
    result = austin_review.run({
        "jurisdiction": "austin",
        "classified_permit_type": "solar_storage",
        "all_pages": [{"text": "Proposed ground mount array 8.4 kW-dc with 13.5 kWh ESS."}],
    })
    titles = [f["title"] for f in result["findings"]]
    assert any("building permit" in t.lower() for t in titles)
    assert any("DG Plan Review" in t for t in titles)


# ── pricing ───────────────────────────────────────────────────────────────────

def test_austin_scans_are_priced_below_san_jose():
    assert scan_price_cents("austin", "light") == 500
    assert scan_price_cents("austin", "deep") == 750
    assert scan_price_cents("san_jose", "light") == 1000
    assert scan_price_cents("san_jose", "deep") == 1750
    # Austin is still below standard, but the gap narrowed from 5.0x to 2.0x
    # when standard was cut on 2026-08-16. The near-cost experiment survives;
    # its signal does not survive standard dropping much further.
    assert scan_price_cents("austin", "light") < scan_price_cents("san_jose", "light")


def test_unknown_jurisdiction_prices_at_san_jose_rates():
    """Never under-charge on an unrecognized value."""
    assert scan_price_cents(None, "light") == 1000


# ── corpus integrity ──────────────────────────────────────────────────────────

@pytest.mark.skipif(not (Path(__file__).resolve().parents[1] / "data/embeddings/austin/chunks_austin.json").is_file(), reason="Local policy corpus is unavailable")
def test_austin_corpus_chunks_have_resolvable_sources():
    corpus, _ = _resolve_corpus_and_queries("austin", "solar_storage")
    chunks = json.loads(corpus.read_text(encoding="utf-8"))
    assert len(chunks) >= 20
    for chunk in chunks:
        assert chunk["source_url"].startswith("https://")
        assert len(chunk["text"].split()) >= 40
    assert len({c["id"] for c in chunks}) == len(chunks)


# ══════════════════════════════════════════════════════════════════════════════
# New York City (jurisdiction expansion, 2026-08-13)
#
# The tests that matter most here are the isolation ones, for the reason the
# playbook gives: a jurisdiction mistake does not degrade the review, it produces
# a confident report against the wrong code. NYC adds a third shape of that
# failure — it shares Austin's "not California" property while being unlike
# Austin in the specific ways that a copy-paste expansion would get wrong.
# ══════════════════════════════════════════════════════════════════════════════

from app.agents import code_vocabulary as CV, nyc_review  # noqa: E402


# ── normalization ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize("raw,expected", [
    ("nyc", "nyc"),
    ("NYC", "nyc"),
    ("New York City", "nyc"),
    ("New York City, NY", "nyc"),          # the display name itself
    ("New York, NY", "nyc"),
    ("new_york_city", "nyc"),
    ("New York City, New York", "nyc"),
    ("Brooklyn", "nyc"),
    ("staten island", "nyc"),
    ("Queens", "nyc"),
    ("manhattan", "nyc"),
])
def test_normalize_accepts_nyc_spellings(raw, expected):
    assert J.normalize(raw) == expected


@pytest.mark.parametrize("raw", ["new jersey", "yonkers", "newark", "new york state"])
def test_normalize_rejects_near_miss_new_york_input(raw):
    """
    Neighbouring places must not resolve to NYC. Yonkers and Newark are minutes
    away and run entirely different code stacks, so a silent match would be the
    worst possible outcome — a confident review against the wrong city.
    """
    assert J.normalize(raw) is None


def test_every_display_name_round_trips():
    """
    Users paste the display name back in — it is the string the UI shows them.
    'New York City, NY' normalized to None when NYC was first registered,
    because the collapsed form 'new_york_city_ny' was not in the alias table.
    That is the same failure accent-folding exists to prevent for 'San José, CA',
    so pin it for every spec rather than for one city.
    """
    for spec in J.iter_jurisdictions():
        assert J.normalize(spec.display_name) == spec.slug, spec.display_name


# ── entry-agent vocabulary leakage ────────────────────────────────────────────
#
# `regression_matrix.py` checks leakage on full pipeline runs, which is slow and
# needs real packets. This runs every entry agent directly against one synthetic
# corpus that trips as many findings as possible, for every registered
# jurisdiction, and asserts no city's report names another city's code or
# utility.
#
# It exists because two leaks survived the entire NYC expansion: an `if
# is_san_jose else <Austin text>` inside an f-string told NYC applicants about
# an "Austin Energy service application", and another told them a bedroom needs
# an "IRC R310" opening — in the one city that adopts no residential code. Both
# were invisible to the earlier sweep because they were not standalone
# `Finding(...)` sites, and invisible to `code_vocabulary` because the swap
# tables had never been given those strings.

# A corpus deliberately dense enough to fire the code-citing findings in every
# entry agent at once. Realism is not the point; coverage is.
_LEAK_PROBE_TEXT = (
    "PROPOSED SECOND STORY ADDITION 600 SQ FT. NEW BEDROOM. TOTAL 4200 SQ FT. "
    "MAIN SERVICE PANEL UPGRADE TO 200 AMPS. RELOCATE SERVICE PANEL. "
    "GARAGE CONVERSION TO FAMILY ROOM. NEW ADU. KITCHEN REMODEL, NEW SINK. "
    "ROOFTOP PV SOLAR ARRAY. FREESTANDING DECK 150 SQ FT."
)

# Markers that must never appear in a given jurisdiction's findings.
#
# Note what is deliberately absent: "NEC" is NOT a San José marker. The
# California Electrical Code is NFPA 70 with state amendments, and rapid
# shutdown is universally cited as NEC 690.12, so a San José finding naming it
# is correct. A leakage guard that flags correct output gets muted, and a muted
# guard catches nothing — `regression_matrix.SJ_MARKERS` missing "crc" for
# months is the same lesson from the other direction.
# NOTE the form numbers. "Form 312" was added on 2026-08-15 after the
# is_san_jose() decomposition correctly turned the ADU owner-occupancy check ON
# for NYC — City of Yes does require it — but the finding text was untranslated,
# so NYC applicants were told to sign a San José form that does not exist in
# New York. A city name is easy to swap and easy to remember; a FORM NUMBER
# survives the catch-all rule silently. Add the artifact names, not just the
# code names.
_FOREIGN_MARKERS: dict[str, tuple[str, ...]] = {
    "san_jose": ("Austin", "IRC ", "IECC", "Con Edison", "DOB NOW"),
    # San Francisco keeps every California token — it enforces them. What it
    # must never show is another CITY's process: San José's portal and
    # service tiers, Austin's utility, NYC's filing system.
    "san_francisco": ("San Jos", "Austin", "IRC ", "IECC", "Con Edison",
                      "DOB NOW", "SJePlans", "SJPermits", "Form 312",
                      "Form 313", "SFHP"),
    "austin": ("San Jos", "CRC", "CEC ", "Title 24", "CALGreen", "PG&E",
               "Con Edison", "DOB NOW", "Form 312", "Form 313", "SFHP"),
    "nyc": ("San Jos", "Austin", "CRC", "IRC", "Title 24", "CALGreen", "PG&E",
            "IECC", "Form 312", "Form 313", "SFHP"),
}


def _entry_agent_modules():
    from app.agents import (
        addition_agent, adu_agent, decks_agent, electrical_panel_agent,
        garage_conversion_agent, kitchen_bath_agent, solar_agent,
    )
    return {
        "addition": addition_agent,
        "adu": adu_agent,
        "decks": decks_agent,
        "electrical_panel": electrical_panel_agent,
        "garage_conversion": garage_conversion_agent,
        "kitchen_bath": kitchen_bath_agent,
        "solar": solar_agent,
    }


@pytest.mark.parametrize("slug", sorted(_FOREIGN_MARKERS))
def test_no_entry_agent_leaks_foreign_vocabulary(slug):
    """
    No jurisdiction's findings may name another jurisdiction's code or utility.

    Every registered jurisdiction must appear in `_FOREIGN_MARKERS`; a new city
    that forgets to add itself is caught by
    `test_leak_probe_covers_every_jurisdiction` below rather than silently
    skipping this check.
    """
    page = {
        "filename": "A1.pdf", "page_number": 1,
        "sheet_type": "floor_plan", "text": _LEAK_PROBE_TEXT,
    }
    leaks = []
    for name, module in _entry_agent_modules().items():
        result = module.run({
            "all_pages": [page],
            "jurisdiction": slug,
            "document_text": _LEAK_PROBE_TEXT,
            "classified_permit_type": name,
        })
        for finding in result.get("findings", []):
            blob = f"{finding.get('title', '')} {finding.get('description', '')}"
            for marker in _FOREIGN_MARKERS[slug]:
                if marker in blob:
                    leaks.append(f"{name}: {marker!r} in {blob[:120]!r}")
    assert not leaks, f"{slug} findings leaked foreign vocabulary:\n" + "\n".join(leaks)


def test_leak_probe_covers_every_jurisdiction():
    """A new city must declare its foreign markers, not skip the check."""
    assert set(_FOREIGN_MARKERS) == set(J.all_slugs())


# ── San Francisco isolation ───────────────────────────────────────────────────

def test_sf_swaps_preserve_california_citations():
    """
    The single most important San Francisco test.

    San Francisco enforces the California codes, so unlike Austin and NYC its
    swap table must leave every code citation ALONE and change only process
    vocabulary. If SF ever falls through to `_GENERIC_SWAPS`, "Title 24"
    silently becomes "the adopted energy code" — not false, but strictly less
    useful than the truth, and the kind of degradation nobody notices because
    the output still reads fine.
    """
    text = (
        "San José reviewers expect a CF1R and Title 24 notes; upload to "
        "SJePlans. See CRC R507.9.2, CEC 230.85 and CALGreen 4.506."
    )
    sf = CV.for_jurisdiction(text, "san_francisco")

    # Every citation survives verbatim.
    for citation in ("CF1R", "Title 24", "CRC R507.9.2", "CEC 230.85",
                     "CALGreen 4.506"):
        assert citation in sf, f"SF lost the citation {citation!r}: {sf}"

    # Process vocabulary is translated.
    assert "SJePlans" not in sf
    assert "San José" not in sf and "San Jose" not in sf
    assert "San Francisco" in sf

    # And SF must never ride the generic net.
    assert CV.has_explicit_table("san_francisco")
    assert CV.swaps_for("san_francisco") is not CV._GENERIC_SWAPS


def test_sf_review_is_a_noop_for_every_other_jurisdiction():
    """
    Guard the node itself, not just the router. A graph rewiring must not be
    able to leak San Francisco findings into another city's report.
    """
    from app.agents import sf_review

    for spec in J.iter_jurisdictions():
        if spec.slug == J.SAN_FRANCISCO:
            continue
        result = sf_review.run({"jurisdiction": spec.slug, "all_pages": []})
        assert result.get("findings") is None, spec.slug
        assert "skipped" in " ".join(result.get("agent_log", [])), spec.slug


def test_no_sf_condition_key_is_a_substring_of_another():
    """
    `evaluate_condition` dispatches with `if key in condition`, so one sf_* key
    containing another would make the first match win and silently shadow the
    second. `sf_adu_state_program` and `sf_adu_local_program` are the near miss
    that makes this worth pinning.
    """
    from app.agents.tools import checklist_tools as CT

    keys = [k for k in CT.CONDITION_SIGNALS if k.startswith("sf_")]
    assert keys, "no sf_* condition keys registered"
    for a in keys:
        for b in keys:
            if a != b:
                assert a not in b, f"{a!r} is a substring of {b!r}"


def test_sf_checklists_never_require_another_jurisdictions_artifact():
    """
    Four San José / Austin artifacts do not exist in San Francisco, and asking
    for one is a confidently wrong request rather than a harmless extra.

    Checks `name` and `aliases` only — `description` legitimately draws
    contrasts ("there is no Form 312 here"), and asserting over prose would
    make the honest explanation the thing that fails.
    """
    import yaml
    from pathlib import Path

    banned = ("form 312", "form 313", "replacement parking",
              "single-family house permit", "sfhp",
              "assessors parcel number", "austin energy", "dob now")

    sf_dir = Path(__file__).resolve().parent.parent / "data" / "checklists" / "san_francisco"
    files = sorted(sf_dir.glob("*.yaml"))
    assert files, "no San Francisco checklists found"

    offenders = []
    for path in files:
        for item in yaml.safe_load(path.read_text())["documents"]:
            haystack = " ".join([item["name"], *item.get("aliases", [])]).lower()
            for token in banned:
                if token in haystack:
                    offenders.append(f"{path.name}:{item['id']} → {token!r}")
    assert offenders == [], offenders


def test_sf_offers_only_the_plan_review_types():
    """
    San Francisco registers five types, and the omissions are the decision.

    A contractor registered with the City gets kitchen & bath, electrical and
    solar permits INSTANTLY in SF — no plans, no plan review. There is no plan
    check to fail, so registering them would sell a review against a process
    that does not exist. They must route to `unsupported_type` rather than
    quietly inherit San José's workflow.
    """
    assert set(W.supported_permit_types("san_francisco")) == {
        "adu", "jadu", "addition", "decks", "garage_conversion",
    }
    for instant in ("kitchen_remodel", "bathroom_remodel",
                    "electrical_panel_upgrade", "solar_storage"):
        assert W.get_workflow("san_francisco", instant) is None, instant
        assert W.entry_node_for("san_francisco", instant) == W.UNSUPPORTED_ENTRY_NODE


def test_replacement_parking_is_asserted_in_all_four_directions():
    """
    The flagship inverted rule, and the reason jurisdiction is a required field.

    Three of four cities answer "no" for three DIFFERENT reasons — Austin
    abolished minimums in 2023, San Francisco in 2019, NYC kept three transit
    zones but exempted conversions and ADUs. A predicate that is right three
    times out of four survives casual testing, which makes it more dangerous
    than one that is plainly wrong. Assert every city explicitly.
    """
    assert J.requires_replacement_parking("san_jose") is True
    for no in ("austin", "nyc", "san_francisco"):
        assert J.requires_replacement_parking(no) is False, no

    # Legacy NULL rows are San José and keep the original behaviour.
    assert J.requires_replacement_parking(None) is True


def test_california_predicates_include_san_francisco():
    """
    The defect this expansion was built to find, pinned in both directions.

    `is_san_jose()` conflated "San José's process" with "California", and was
    wrong at four of six call sites the moment a second California city
    existed. Each predicate now has its own membership set, and
    `requires_adu_owner_occupancy` is the proof they genuinely differ — it
    groups San José with NYC and EXCLUDES San Francisco.
    """
    for ca in ("san_jose", "san_francisco"):
        assert J.applies_california_code(ca) is True, ca
        assert J.utility_is_pge(ca) is True, ca
    for not_ca in ("austin", "nyc"):
        assert J.applies_california_code(not_ca) is False, not_ca
        assert J.utility_is_pge(not_ca) is False, not_ca

    # San José's own process is San José's alone, even inside California.
    assert J.uses_sj_permit_process("san_jose") is True
    for other in ("san_francisco", "austin", "nyc"):
        assert J.uses_sj_permit_process(other) is False, other

    # NOT a California grouping — this is the whole argument.
    assert J.requires_adu_owner_occupancy("san_jose") is True
    assert J.requires_adu_owner_occupancy("nyc") is True
    assert J.requires_adu_owner_occupancy("san_francisco") is False
    assert J.requires_adu_owner_occupancy("austin") is False


def test_every_registered_jurisdiction_has_at_least_one_workflow():
    """
    A jurisdiction registered with no workflows is advertised by
    `/api/v1/jurisdictions` and offers the user nothing to select — a
    half-migration that looks like a broken product rather than a missing
    feature.
    """
    for spec in J.iter_jurisdictions():
        assert W.supported_permit_types(spec.slug), spec.slug


def test_every_jurisdiction_has_an_explicit_swap_table():
    """
    `_GENERIC_SWAPS` is a safety net for a city registered before its table is
    written; it should never actually catch anything. San Francisco makes this
    load-bearing rather than tidy — the generic net would strip the California
    citations SF genuinely enforces.
    """
    for spec in J.iter_jurisdictions():
        if spec.slug == J.SAN_JOSE:
            continue  # identity case — San José IS the source language
        assert CV.has_explicit_table(spec.slug), spec.slug


# ── policy corpora ────────────────────────────────────────────────────────────

def test_every_workflow_declares_a_policy_corpus():
    """
    Every workflow must name its corpus rather than relying on a default.

    `policy_retrieval._DEFAULT_CORPUS` exists and does work — San José `adu` and
    `jadu` reached the ADU corpus through it for months without declaring
    anything, and their reports did carry citations. So this is not a test
    against silence; it is a test against an IMPLICIT dependency.

    Two reasons that matters. The fallback resolves a hardcoded filename inside
    whatever jurisdiction directory is active, so it is one rename — or one new
    city — away from resolving to nothing. And `/health` could not see the gap:
    its check read `if spec.policy_corpus_filename:`, inspecting only the
    workflows that had asked to be inspected.

    The honest version of this lesson: a default that works is still worth
    making explicit, and a guard that only checks opted-in cases is not a guard.
    """
    offenders = [
        f"{spec.jurisdiction}/{spec.permit_type}"
        for spec in W.iter_workflow_specs()
        if not spec.policy_corpus_filename
    ]
    assert offenders == [], (
        "these workflows ship no policy citations: " + ", ".join(offenders)
    )


def test_every_workflow_has_policy_queries():
    """
    A corpus with no queries is the same failure wearing a different hat:
    retrieval is query-driven, so zero queries retrieves zero chunks.
    """
    offenders = [
        f"{spec.jurisdiction}/{spec.permit_type}"
        for spec in W.iter_workflow_specs()
        if not spec.policy_queries
    ]
    assert offenders == [], (
        "these workflows declare a corpus but never query it: "
        + ", ".join(offenders)
    )


# ── §317 detection, tuned against real packets ────────────────────────────────

def test_section_317_ignores_the_abbreviations_legend():
    """
    Every architectural set carries an abbreviations legend, and it reads
    "DEMO  DEMOLISH". Matching the bare word therefore fired §317 on a real San
    Francisco packet that removed no dwelling unit at all — and most alteration
    sets also carry a DEMOLITION PLAN sheet, which is about walls, not units.

    §317 is about the loss of DWELLING UNITS. Full-building demolition is
    matched by shape instead.
    """
    from app.agents import sf_review

    legend = (
        "abbreviations: cpt carpet ct ceramic tile ctr center dbl double "
        "demo demolish det detail dia diameter dn down ea each"
    )
    out = sf_review.run({
        "all_pages": [{"text": legend, "page_number": 1, "sheet_title": ""}],
        "jurisdiction": "san_francisco", "classified_permit_type": "addition",
        "sheet_index": [],
    })
    assert out["sf_unit_loss_scope"] is False

    # A whole building coming down IS a §317 matter and must still fire.
    real = "scope: demolition of the existing two story house and construction of a new house"
    out2 = sf_review.run({
        "all_pages": [{"text": real, "page_number": 1, "sheet_title": ""}],
        "jurisdiction": "san_francisco", "classified_permit_type": "addition",
        "sheet_index": [],
    })
    assert out2["sf_unit_loss_scope"] is True


def test_section_317_recognises_how_drawings_actually_say_it():
    """
    The "addressed" vocabulary was written from the Planning Code's phrasing and
    missed a real packet that addressed §317 *thoroughly* — two calculation
    tables headed "DEMOLITION JUSTIFICATION PER SFPC 317(b)(2)(b)" with
    percentage-removed figures.

    Architects write "SFPC 317" and "demolition calculations"; the statute says
    "Section 317" and "tantamount to demolition". Writing a detector from the
    statute rather than from the drawings produces a confident finding about a
    document that is sitting right in front of you.
    """
    from app.agents import sf_review

    text = (
        "demolition of the existing residence. "
        "demolition justification per sfpc 317(b)(2)(b) - part 1 front & rear "
        "total: 986 sq.ft. area removed % removed < 50 %"
    )
    out = sf_review.run({
        "all_pages": [{"text": text, "page_number": 1, "sheet_title": ""}],
        "jurisdiction": "san_francisco", "classified_permit_type": "addition",
        "sheet_index": [],
    })
    assert out["sf_unit_loss_scope"] is True
    titles = " ".join(f["title"] for f in out["findings"]).lower()
    assert "317" not in titles, f"§317 reported unaddressed despite the calcs: {titles}"


def test_site_permit_revision_log_is_history_not_a_route():
    """
    A title-block revision log reads "SITE PERMIT SUBMISSION 5-16-19" long after
    the filing has moved on. The phrase is present whether or not it describes
    the CURRENT filing — the form-label trap for the third time in San
    Francisco, after "AUTHORIZATION OF AGENT" and "APPLICABLE CODES".
    """
    from app.agents import sf_review

    log = ("revisions: exp. 03/31/18 - site permit submission 5-16-19 - "
           "response to nopdr 12-30-19")
    out = sf_review.run({
        "all_pages": [{"text": log, "page_number": 1, "sheet_title": ""}],
        "jurisdiction": "san_francisco", "classified_permit_type": "adu",
        "sheet_index": [],
    })
    assert out["sf_site_permit_path"] is False

    # An actual site-permit filing still registers.
    real = "filing route: site permit, form 1/2. detailed design to follow as addenda."
    out2 = sf_review.run({
        "all_pages": [{"text": real, "page_number": 1, "sheet_title": ""}],
        "jurisdiction": "san_francisco", "classified_permit_type": "adu",
        "sheet_index": [],
    })
    assert out2["sf_site_permit_path"] is True


# ── usable-text detection ─────────────────────────────────────────────────────

def test_mojibake_text_layer_is_not_treated_as_text():
    """
    A CAD export with a subset font and no ToUnicode map returns glyph indices,
    not characters — thousands of them.

    The OCR fallback used to fire only when text was ABSENT (`len < 80`), so
    18,000 characters of garbage sailed through and every downstream alias scan,
    address extraction and consistency check ran against gibberish. The result
    is the worst kind of output: a confident report, full of false "missing"
    findings, produced from a perfectly good plan set.

    Found on a real San Francisco Discretionary Review packet, and it was never
    an SF-only problem — a real Austin packet in our own corpus has the same
    encoding.
    """
    from app.agents.tools.pdf_tools import text_is_usable

    # Real sample: "1783 noe street / demolition of two story existing house"
    # under a fixed character shift. Control characters dominate.
    mojibake = ("\x13\x19\x1a\x15\x0201'\x02564''6\n&'/1.+6+10\x021(\x02691\x02"
                "5614;\x02':+56+0)\x02*175'\x10\x02%105647%6+10\x021(\x020'9" * 6)
    assert not text_is_usable(mojibake)

    clean = (
        "PROPOSED REAR ADDITION. New bedroom and bathroom at the second floor. "
        "See site plan for setbacks, rear yard and lot coverage calculations. "
        "All work to comply with the 2025 California Residential Code."
    )
    assert text_is_usable(clean)

    # Too short to judge counts as unusable, which is the pre-existing behaviour.
    assert not text_is_usable("A-1")

    # A number-heavy schedule must NOT be mistaken for mojibake: it still has
    # plenty of letters and effectively no control characters.
    schedule = (
        "JOIST SCHEDULE  J1 2x10 DF-L No.2 @ 16 o.c. span 11-6  "
        "J2 2x12 DF-L No.2 @ 16 o.c. span 14-0  BEAM B1 3-2x12 span 9-0  "
        "FOOTING F1 18 dia x 30 deep 2500 psi  POST P1 4x4 DF-L"
    )
    assert text_is_usable(schedule)


# ── San Francisco synthetic fixtures ──────────────────────────────────────────

def test_sf_synthetic_packets_score_clean():
    """
    Grade the SF pipeline against packets whose ground truth we control.

    The PDFs and their `.truth.json` sidecars are gitignored on purpose — both
    are regenerated by `scripts/build_sf_packets.py`, and a committed sidecar
    would go stale the moment someone edited the generator without re-running
    it. So this SKIPS when they are absent rather than failing; it is a
    correctness check for anyone who has built them, not a gate on a fresh
    clone.

    Asserts three things, and the third is the one San Francisco makes
    interesting:
      * nothing seeded ABSENT went unflagged   (recall)
      * nothing seeded PRESENT got flagged     (precision)
      * every seeded SMALL DEFECT was caught   (a wrong document, not a
        missing one — a 2022 code note after the 2025 cutover, an
        authorization dated four months back, San José's parking rule
        imported into an SF garage conversion)
    """
    import json
    import importlib.util
    from pathlib import Path

    root = Path(__file__).resolve().parent.parent.parent
    truths = sorted((root / "data" / "test_packets").glob("sf_synth_*.truth.json"))
    if not truths:
        pytest.skip("synthetic SF packets not built — run scripts/build_sf_packets.py")

    spec = importlib.util.spec_from_file_location(
        "score_sf_packets", root / "scripts" / "score_sf_packets.py")
    scorer = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(scorer)

    problems = []
    for tpath in truths:
        truth = json.loads(tpath.read_text())
        pdf = tpath.with_name(tpath.name.replace(".truth.json", ".pdf"))
        if not pdf.exists():
            continue
        missed, false_alarms, missed_defects = scorer.grade(
            truth, scorer.offline_report(truth, pdf))
        if missed:
            problems.append(f"{truth['packet']}: MISSED {missed}")
        if false_alarms:
            problems.append(f"{truth['packet']}: FALSE ALARM {false_alarms}")
        if missed_defects:
            problems.append(f"{truth['packet']}: DEFECT MISSED {missed_defects}")

    assert problems == [], "\n".join(problems)


# ── code basis freshness ──────────────────────────────────────────────────────

def test_code_basis_is_not_stale():
    """
    `code_basis` is shown on the review form as "Reviewed against …". It is a
    fact about the world that expires on someone else's schedule, so no ordinary
    assertion can catch it going wrong — San José advertised the 2022 CRC for
    seven months after California's 2025 edition took effect on 2026-01-01,
    while every test stayed green because nothing had *changed*.

    This is the only check that can fail without an edit, which is the entire
    point. If it fails: go re-read the jurisdiction's own published code list,
    correct `code_basis` if it moved, and bump `code_basis_verified` either way.
    Do not bump the date without actually looking.
    """
    stale = J.stale_code_bases()
    assert not stale, (
        "code_basis needs re-verification against the authority's published "
        "list (limit %d days): %s"
        % (J.CODE_BASIS_MAX_AGE_DAYS,
           ", ".join(f"{slug} — {age} days" for slug, age in stale))
    )


def test_stale_code_bases_flags_an_expired_date():
    """The detector must actually fire — a check that can never fail is decor."""
    from datetime import date, timedelta

    future = date.today() + timedelta(days=J.CODE_BASIS_MAX_AGE_DAYS + 30)
    flagged = {slug for slug, _ in J.stale_code_bases(future)}
    assert flagged == set(J.all_slugs())


def test_every_jurisdiction_declares_a_verification_date():
    """
    An unset date is exactly the state that let the stale CRC survive, so it
    counts as infinitely stale rather than passing by omission.
    """
    from datetime import date

    for spec in J.iter_jurisdictions():
        assert spec.code_basis_verified, spec.slug
        date.fromisoformat(spec.code_basis_verified)  # raises if malformed


def test_california_jurisdictions_do_not_advertise_a_superseded_edition():
    """
    California is triennial: 2016, 2019, 2022, 2025. Any CA jurisdiction naming
    an edition older than the current one is making a wrong, user-facing claim
    about which code we reviewed against. Bump CURRENT_CA_EDITION at the next
    rollover — the failure message will say so.
    """
    current_ca_edition = "2025"
    superseded = ("2016", "2019", "2022")
    for spec in J.iter_jurisdictions():
        if spec.state != "CA":
            continue
        assert current_ca_edition in spec.code_basis, spec.slug
        for old in superseded:
            assert old not in spec.code_basis, (
                f"{spec.slug} code_basis names superseded CA edition {old}: "
                f"{spec.code_basis}"
            )


# ── registry keying ───────────────────────────────────────────────────────────

def test_jadu_is_not_offered_in_nyc():
    """
    Austin has no JADU because HOME abolished the category; NYC has none because
    the Zoning Resolution never had one. Different reasons, same correct answer.
    """
    assert W.get_workflow("nyc", "jadu") is None
    assert "jadu" not in W.supported_permit_types("nyc")
    assert W.entry_node_for("nyc", "jadu") == W.UNSUPPORTED_ENTRY_NODE


def test_nyc_offers_the_same_eight_types_as_austin():
    assert set(W.supported_permit_types("nyc")) == set(W.supported_permit_types("austin"))


# ── the parking rule, now three-valued ────────────────────────────────────────

def test_nyc_never_requires_replacement_parking_on_a_conversion():
    """
    City of Yes exempted conversions and ADUs from parking mandates citywide, so
    the San José replacement-parking conditional must be affirmatively dropped —
    'unknown' would leave a phantom item on the report.

    Note the reasoning differs from Austin's even though the verdict matches:
    Austin abolished minimums outright, while NYC kept them in three transit
    zones and carved out this use. That is why the guard lives in its own branch
    rather than being folded in with Austin's.
    """
    verdict = evaluate_condition(
        "gc_non_adu", "garage_conversion", "family room conversion",
        jurisdiction="nyc", gc_is_adu=False,
    )
    assert verdict == "does_not_apply"


def test_parking_answer_differs_across_all_three_jurisdictions():
    """Asserted in every direction, because this is the motivating divergence."""
    args = ("gc_non_adu", "garage_conversion", "family room conversion")
    assert evaluate_condition(*args, jurisdiction="san_jose", gc_is_adu=False) == "applies"
    assert evaluate_condition(*args, jurisdiction="austin", gc_is_adu=False) == "does_not_apply"
    assert evaluate_condition(*args, jurisdiction="nyc", gc_is_adu=False) == "does_not_apply"


# ── artifact isolation ────────────────────────────────────────────────────────

def test_nyc_checklists_never_require_a_california_or_austin_artifact():
    """
    Same contract as the Austin guard, and the same field selection: only `name`
    and `aliases`, because those are the fields with teeth. A 'cf1r' alias would
    actively match a California energy form and mark it satisfied.
    """
    banned = (
        # California
        "crc ", "title 24", "calgreen", "cf1r", "sjeplans", "form 312",
        "form 313", "hers", "sjpermits", "nem-3",
        # Austin
        "ab+c", "austin energy", "dgpa", "espa", "bspa", "subchapter f",
        "austin water", "ispsc",
    )
    offenders = []
    for spec in W.iter_workflow_specs():
        if spec.jurisdiction != J.NYC:
            continue
        for item in _load_checklist(spec.jurisdiction, spec.permit_type):
            blob = " ".join(
                [item.get("name", "")] + list(item.get("aliases") or [])
            ).lower()
            for token in banned:
                if token in blob:
                    offenders.append(f"{spec.permit_type}:{item['id']}:{token}")
    assert offenders == []


def test_other_jurisdictions_never_require_an_nyc_artifact():
    """The inverse guard — NYC process must not leak into San José or Austin."""
    banned = ("dob now", "acp-5", "acp-7", "pw1", "landmarks preservation",
              "tenant protection", "licensed master plumber", "ed16a",
              "nycecc", "certificate of no effect", "laa")
    offenders = []
    for spec in W.iter_workflow_specs():
        if spec.jurisdiction == J.NYC:
            continue
        for item in _load_checklist(spec.jurisdiction, spec.permit_type):
            blob = " ".join(
                [item.get("name", "")] + list(item.get("aliases") or [])
            ).lower()
            for token in banned:
                if token in blob:
                    offenders.append(
                        f"{spec.jurisdiction}:{spec.permit_type}:{item['id']}:{token}"
                    )
    assert offenders == []


def test_no_nyc_condition_key_is_a_substring_of_another():
    """
    `evaluate_condition` matches condition keys with `in`, so an nyc_* key that
    is a substring of another would shadow it and silently answer for the wrong
    flag. Austin's block relies on the same property; assert it rather than
    trusting it.
    """
    keys = [k for k in _NYC_CONDITION_KEYS]
    for a in keys:
        for b in keys:
            if a is not b:
                assert a not in b, f"{a!r} is a substring of {b!r}"


_NYC_CONDITION_KEYS = (
    "nyc_rdp_identified",
    "nyc_plumbing_scope",
    "nyc_electrical_scope",
    "nyc_asbestos_investigation_required",
    "nyc_landmark_or_historic",
    "nyc_occupied_during_construction",
    "nyc_coop_or_condo",
    "nyc_co_change",
    "nyc_flood_zone",
    "nyc_ess_present",
    "nyc_cellar_conflict",
)


def test_every_checklist_condition_key_is_understood_by_the_evaluator():
    """
    A typo in a checklist's `condition:` silently produces 'unknown' forever,
    which reads on the report as a permanently ambiguous item rather than as a
    bug. Cheap to detect: every conditional key must either be one the evaluator
    branches on, or have corpus signals registered for it.
    """
    import inspect
    import re

    from app.agents.tools.checklist_tools import CONDITION_SIGNALS

    # The vocabulary of legal condition keys has two halves, and both are derived
    # rather than restated here — a hand-maintained list would itself drift.
    #   * state-flag keys: exactly the keyword parameters evaluate_condition
    #     accepts (deck_pool_spa, gc_is_adu, atx_*, nyc_*, ...)
    #   * corpus-only keys: the CONDITION_SIGNALS table
    state_keys = set(inspect.signature(evaluate_condition).parameters)

    # A third, smaller half: conditions that are whole expressions the evaluator
    # compares exactly, like "permit_type == 'jadu'". Scraped from the source so
    # adding one does not require remembering to update this test.
    source = inspect.getsource(evaluate_condition)
    literal_conditions = set(
        re.findall(r'condition\s*==\s*["\'](.+?)["\']', source)
    )

    known = state_keys | set(CONDITION_SIGNALS) | literal_conditions

    unknown = []
    for spec in W.iter_workflow_specs():
        for item in _load_checklist(spec.jurisdiction, spec.permit_type):
            if item.get("required") != "conditional":
                continue
            key = (item.get("condition") or "").strip()
            if not key:
                unknown.append(f"{spec.jurisdiction}:{spec.permit_type}:{item['id']}:<empty>")
                continue
            # Some conditions are small expressions rather than bare flags
            # (e.g. "permit_type == 'jadu'"); evaluate_condition branches on
            # those explicitly, so accept any key naming a known token.
            if not any(k in key for k in known):
                unknown.append(f"{spec.jurisdiction}:{spec.permit_type}:{item['id']}:{key}")
    assert unknown == []


# ── graph routing ─────────────────────────────────────────────────────────────

def test_nyc_packets_detour_through_nyc_review():
    assert route_after_entry({"jurisdiction": "nyc"}) == "nyc_review"
    assert route_after_entry({"jurisdiction": "Brooklyn"}) == "nyc_review"


def test_austin_and_san_jose_routing_is_unchanged_by_nyc():
    assert route_after_entry({"jurisdiction": "austin"}) == "austin_review"
    assert route_after_entry({"jurisdiction": "san_jose"}) == "missing_document"
    assert route_after_entry({"jurisdiction": None}) == "missing_document"


@pytest.mark.parametrize("other", ["san_jose", "austin", None])
def test_nyc_review_is_a_noop_elsewhere(other):
    """
    Guard the node itself, not just the routing, so it is safe to call directly
    in tests and cannot leak findings if the graph is ever rewired.
    """
    out = nyc_review.run({"jurisdiction": other, "all_pages": [], "sheet_index": []})
    assert out.get("findings") is None
    assert set(out) == {"agent_log"}


def test_austin_review_is_a_noop_for_nyc():
    out = austin_review.run({"jurisdiction": "nyc", "all_pages": [], "sheet_index": []})
    assert out.get("findings") is None


# ── nyc_review detection ──────────────────────────────────────────────────────

def _nyc_state(text: str, permit_type: str = "addition") -> dict:
    return {
        "jurisdiction": "nyc",
        "classified_permit_type": permit_type,
        "all_pages": [{"text": text, "sheet_title": ""}],
        "sheet_index": [],
    }


def _titles(out: dict) -> list[str]:
    return [f["title"] for f in out.get("findings", [])]


def test_nyc_review_flags_a_missing_registered_design_professional():
    """
    The highest-severity NYC finding, because it is not a correction: without a
    PE or RA as Applicant of Record the job cannot be submitted at all.
    """
    out = nyc_review.run(_nyc_state("proposed rear addition, new floor plan"))
    assert out["nyc_rdp_identified"] is False
    rdp = [f for f in out["findings"] if "Registered Design Professional" in f["title"]]
    assert len(rdp) == 1 and rdp[0]["severity"] == "critical"


def test_nyc_review_accepts_a_named_design_professional():
    out = nyc_review.run(_nyc_state(
        "Drawings prepared by Jane Roe, Registered Architect, signed and sealed."
    ))
    assert out["nyc_rdp_identified"] is True
    assert not any("Registered Design Professional" in t for t in _titles(out))


def test_nyc_review_requires_asbestos_investigation_for_a_pre_1987_building():
    out = nyc_review.run(_nyc_state("Year built 1928. Interior alteration."))
    assert out["nyc_year_built"] == 1928
    assert out["nyc_asbestos_investigation_required"] is True
    assert any("asbestos" in t.lower() for t in _titles(out))


def test_nyc_review_exempts_a_post_1987_building_from_asbestos():
    """AC 28-106.1 exempts buildings constructed after April 1, 1987."""
    out = nyc_review.run(_nyc_state("Year built 2004. Interior alteration."))
    assert out["nyc_year_built"] == 2004
    assert out["nyc_asbestos_investigation_required"] is False
    assert not any("asbestos" in t.lower() for t in _titles(out))


def test_nyc_review_does_not_read_a_code_vintage_as_a_construction_year():
    """
    NYC drawings routinely cite the 1968 Building Code and the 1961 Zoning
    Resolution on alterations to existing buildings. A naive oldest-year scan
    reads those as construction dates. An explicit 'year built' must win, and
    the bare code vintages must not be mistaken for one.
    """
    text = (
        "Existing building constructed under the 1968 Building Code; "
        "zoning per the 1961 Zoning Resolution. Year built 2009."
    )
    out = nyc_review.run(_nyc_state(text))
    assert out["nyc_year_built"] == 2009
    assert out["nyc_asbestos_investigation_required"] is False


def test_nyc_review_treats_an_unknown_construction_year_as_pre_1987():
    """
    Assuming the exemption is the unsafe direction — most of the city's housing
    stock predates 1987, so an unknown year must not silently skip the gate.
    """
    out = nyc_review.run(_nyc_state("Interior alteration, no dates given."))
    assert out["nyc_year_built"] is None
    assert out["nyc_asbestos_investigation_required"] is True


def test_nyc_review_flags_a_cellar_used_as_habitable_space():
    out = nyc_review.run(_nyc_state(
        "Convert existing cellar to a new bedroom and dwelling unit.",
        permit_type="adu",
    ))
    assert out["nyc_cellar_conflict"] is True
    assert any("Cellar" in t for t in _titles(out))


def test_nyc_review_does_not_flag_a_cellar_used_for_storage():
    out = nyc_review.run(_nyc_state(
        "Cellar to remain unfinished storage and mechanical space.",
        permit_type="adu",
    ))
    assert out["nyc_cellar_conflict"] is False


def test_nyc_review_flags_landmark_sequencing():
    out = nyc_review.run(_nyc_state(
        "Building is located within a designated historic district."
    ))
    assert out["nyc_landmark_or_historic"] is True
    assert any("LPC" in t for t in _titles(out))


def test_nyc_review_flags_energy_storage_for_fdny():
    out = nyc_review.run(_nyc_state(
        "Rooftop PV with 13.5 kWh battery storage, UL 9540 listed.",
        permit_type="solar_storage",
    ))
    assert out["nyc_ess_present"] is True
    assert any("FDNY" in t for t in _titles(out))


def test_nyc_review_publishes_gates_for_the_report():
    out = nyc_review.run(_nyc_state("Year built 1955. Plumbing riser diagram."))
    gates = out["nyc_review_gates"]
    assert any("Registered Design Professional" in g for g in gates)
    assert any("asbestos" in g.lower() for g in gates)


def test_nyc_flags_do_not_appear_on_austin_or_san_jose_runs():
    """No state leakage between jurisdictions."""
    for other in ("austin", "san_jose"):
        out = nyc_review.run(_nyc_state("anything") | {"jurisdiction": other})
        assert not any(k.startswith("nyc_") for k in out)


# ── code vocabulary ───────────────────────────────────────────────────────────

def test_every_registered_jurisdiction_has_an_explicit_vocabulary_table():
    """
    The module used to apply one table to every non-San-José jurisdiction, which
    would have told a Brooklyn architect about "IRC R507.9.2" — a citation to a
    code New York City does not adopt. `_GENERIC_SWAPS` is the safety net; this
    asserts it never actually catches anything.
    """
    for spec in J.iter_jurisdictions():
        if spec.slug == J.SAN_JOSE:
            continue
        assert CV.has_explicit_table(spec.slug), spec.slug


def test_nyc_prompts_never_cite_the_irc():
    """
    NYC adopts no residential code — the NYC Building Code governs one- and
    two-family dwellings too (Appendix M). `CRC R###` must therefore NOT become
    `IRC R###` the way it correctly does for Austin.
    """
    from app.agents import addition_plan, garage_conv_plan

    for module in (addition_plan, garage_conv_plan):
        nyc = module._system_for("nyc")
        assert "IRC" not in nyc, f"{module.__name__} cites the IRC to NYC"
        for banned in CV.CALIFORNIA_TOKENS:
            assert banned not in nyc, f"{module.__name__} leaks {banned!r} to NYC"
        assert "NYC" in nyc

        # Austin still gets the IRC, and San José is untouched.
        assert "IRC R" in module._system_for("austin")
        assert "CRC " in module._system_for("san_jose")


def test_every_deep_tier_prompt_is_clean_for_nyc():
    """Companion to the Austin sweep — every vision agent, not just two."""
    from app.agents import (
        addition_plan, decks_plan, electrical_panel_plan, garage_conv_plan,
        kitchen_bath_plan, solar_site_plan,
    )
    modules = (addition_plan, decks_plan, electrical_panel_plan,
               garage_conv_plan, kitchen_bath_plan, solar_site_plan)
    offenders = []
    for module in modules:
        for name in dir(module):
            value = getattr(module, name)
            if not isinstance(value, str) or len(value) < 200 or not name.isupper():
                continue
            rewritten = CV.for_jurisdiction(value, "nyc")
            residual = CV.residual_california_tokens(rewritten)
            if residual:
                offenders.append(f"{module.__name__}.{name}: {residual}")
            if "IRC" in rewritten:
                offenders.append(f"{module.__name__}.{name}: cites IRC to NYC")
    assert offenders == []


# ── pricing ───────────────────────────────────────────────────────────────────

def test_nyc_displayed_price_matches_what_stripe_would_charge():
    """
    NYC has no Stripe Prices of its own yet, so checkout falls back to the San
    José Price IDs and the customer is actually charged the San José amount.
    Displaying anything else would be the display-vs-charge drift `pricing.py`
    exists to prevent — the user would discover it on the Stripe page.

    When NYC Prices are minted, update `_PRICING` in the same commit and this
    test becomes the thing that reminds you.
    """
    from app.services.pricing import _PRICE_ID_SETTINGS, scan_price_id
    from app.core.config import settings

    light_attr, deep_attr = _PRICE_ID_SETTINGS[J.NYC]
    has_own_prices = bool(getattr(settings, light_attr, "")) and \
        bool(getattr(settings, deep_attr, ""))
    if has_own_prices:
        pytest.skip("NYC Stripe Prices are configured; drift guard not applicable")

    for tier in ("light", "deep"):
        assert scan_price_id("nyc", tier) == scan_price_id("san_jose", tier)
        assert scan_price_cents("nyc", tier) == scan_price_cents("san_jose", tier)


# ── corpus integrity ──────────────────────────────────────────────────────────

@pytest.mark.skipif(not (Path(__file__).resolve().parents[1] / "data/embeddings/nyc/chunks_nyc.json").is_file(), reason="Local policy corpus is unavailable")
def test_nyc_corpus_chunks_have_resolvable_sources():
    corpus, _ = _resolve_corpus_and_queries("nyc", "solar_storage")
    chunks = json.loads(corpus.read_text(encoding="utf-8"))
    assert len(chunks) >= 20
    for chunk in chunks:
        assert chunk["source_url"].startswith("https://")
        assert len(chunk["text"].split()) >= 40
    assert len({c["id"] for c in chunks}) == len(chunks)


@pytest.mark.skipif(not (Path(__file__).resolve().parents[1] / "data/embeddings/nyc/chunks_nyc.json").is_file(), reason="Local policy corpus is unavailable")
def test_no_nyc_policy_query_is_dead():
    """
    A query whose whole top-3 scores below 0.001 is filtered before synthesis and
    is wasted. Austin shipped 54/54 live; hold NYC to the same bar, using the
    same top_k the pipeline actually uses.
    """
    from app.agents.tools.retrieval_tools import build_tfidf_index, search_chunks

    corpus, _ = _resolve_corpus_and_queries("nyc", "adu")
    index = build_tfidf_index(json.loads(corpus.read_text(encoding="utf-8")))

    dead = []
    for spec in W.iter_workflow_specs():
        if spec.jurisdiction != J.NYC:
            continue
        for query in spec.policy_queries:
            top = search_chunks(query, index, top_k=3)
            if all(c["score"] < 0.001 for c in top):
                dead.append(f"{spec.permit_type}: {query[:60]}")
    assert dead == []


@pytest.mark.skipif(not (Path(__file__).resolve().parents[1] / "data/embeddings/nyc/chunks_nyc.json").is_file(), reason="Local policy corpus is unavailable")
def test_every_nyc_chunk_is_reachable_by_some_query():
    """
    A chunk no query retrieves is dead weight that still costs corpus noise.
    Checked at the pipeline's real top_k, so this is reachability in practice,
    not in principle.
    """
    from app.agents.tools.retrieval_tools import build_tfidf_index, search_chunks

    corpus, _ = _resolve_corpus_and_queries("nyc", "adu")
    chunks = json.loads(corpus.read_text(encoding="utf-8"))
    index = build_tfidf_index(chunks)

    reached = set()
    for spec in W.iter_workflow_specs():
        if spec.jurisdiction != J.NYC:
            continue
        for query in spec.policy_queries:
            for hit in search_chunks(query, index, top_k=3):
                if hit["score"] >= 0.001:
                    reached.add(hit["source_id"])
    assert sorted({c["source_id"] for c in chunks} - reached) == []


def test_seal_and_signature_title_block_counts_as_an_rdp():
    """Found on the first real NYC packet (265 Cumberland Street).

    Every one of its 17 sheets carries a "Seal & Signature" block naming the
    architect of record, but `_RDP_SIGNALS` only had the spelled-out "seal and
    signature". So nyc_review emitted a CRITICAL "No Registered Design
    Professional identified" while the checklist tier — which reads the same
    pages with an LLM — marked the corresponding item satisfied and quoted the
    seal block as evidence. The report contradicted itself, which is worse than
    either answer on its own.
    """
    for spelling in ("Seal & Signature", "Seal and Signature",
                     "Architect of Record", "Engineer of Record"):
        out = nyc_review.run(_nyc_state(f"L-1 {spelling} c 2026 Alterations"))
        assert out["nyc_rdp_identified"] is True, spelling
        assert not any("Registered Design Professional" in t for t in _titles(out)), spelling


def test_nyc_agency_addresses_are_not_project_address_conflicts():
    """The Austin/San José guard, extended to NYC's own permit offices."""
    from app.agents.tools.extraction_tools import cross_check_field

    def occ(v, p=1):
        return {"field": "address", "value": v, "filename": "pkt.pdf",
                "page_number": p, "normalized": v.lower()}

    for agency in ("280 Broadway", "1 Centre Street"):
        r = cross_check_field("address", [
            occ("265 Cumberland Street"), occ(agency, 2)])
        assert r["consistent"], f"{agency} must not create a conflict"


# ── entry-agent findings must not carry another jurisdiction's code ──────────

_ENTRY_AGENT_MODULES = (
    "decks_agent", "addition_agent", "garage_conversion_agent",
    "kitchen_bath_agent", "electrical_panel_agent", "adu_agent", "solar_agent",
)


@pytest.mark.parametrize("module_name", _ENTRY_AGENT_MODULES)
@pytest.mark.parametrize("target", ["austin", "nyc"])
def test_entry_agent_findings_carry_no_california_code(module_name, target):
    """The light tier was leaking while everyone was watching the deep tier.

    2026-07-29 fixed the *vision* prompts by routing them through
    `code_vocabulary.for_jurisdiction`. The *entry* agents were never fixed, and
    they write code citations straight into finding text. `decks_agent` had
    twelve `Finding(...)` sites quoting CRC R403.1.4 / R507.9.2 / R507.9 /
    R312.1 with no jurisdiction guard at all, so an Austin deck review has been
    quoting the California Residential Code at Austin applicants since the
    Austin expansion shipped. `addition_agent` used a binary
    `'CRC' if is_sj else 'IRC'` ternary — right for Austin, wrong for NYC, which
    adopts no residential code.

    It survived because `regression_matrix.SJ_MARKERS`, the leakage check built
    for precisely this, did not list "crc".

    This drives each agent with a corpus rich enough to trip its findings and
    asserts the emitted text is clean.
    """
    import importlib

    module = importlib.import_module(f"app.agents.{module_name}")

    corpus = (
        "proposed deck 42 inches above grade with stairs and guardrail, ledger "
        "attached to band joist, footing, hot tub spa, new bedroom sleeping "
        "room egress window, kitchen and bathroom remodel with gas piping and "
        "fixture relocation, garage conversion to habitable space, 200 amp "
        "service panel upgrade with EV charger, rooftop photovoltaic array "
        "with battery energy storage, second story addition 2400 square feet"
    )
    state = {
        "jurisdiction": target,
        "classified_permit_type": "decks",
        "all_pages": [{"text": corpus, "sheet_title": "A-1 SITE PLAN"}],
        "sheet_index": ["A-1 SITE PLAN"],
    }
    out = module.run(state)

    offenders = []
    irc_to_nyc = []
    for finding in out.get("findings", []):
        blob = f"{finding.get('title', '')} {finding.get('description', '')}"
        for token in CV.residual_california_tokens(blob):
            offenders.append(f"{finding.get('title', '')[:40]} :: {token}")
        if target == "nyc" and "IRC" in blob:
            irc_to_nyc.append(finding.get("title", "")[:60])

    # The California contract holds everywhere, now that findings are translated
    # at the return boundary.
    assert offenders == [], offenders

    # No IRC citation may reach NYC, which adopts no residential code.
    #
    # This was two xfails until 2026-08-14: `addition_agent` and
    # `kitchen_bath_agent` hardcoded Austin prose in `if is_sj else <Austin>`
    # ternaries, and the swap tables translate FROM San José vocabulary, not
    # from Austin's, so the return-boundary pass could not reach it. Both agents
    # now emit the canonical San José source language and the per-city phrasing
    # lives in the swap tables — where Austin's wording is preserved
    # byte-for-byte, pinned by test_austin_agent_wording_is_unchanged_by_the_refactor.
    assert irc_to_nyc == [], irc_to_nyc


def test_austin_agent_wording_is_unchanged_by_the_refactor():
    """Austin's hand-authored sentences must survive moving into the swap table.

    `addition_agent` and `kitchen_bath_agent` used to carry Austin's phrasing in
    an `if is_sj else <Austin>` ternary. Removing the ternary is only safe if the
    text Austin actually receives is byte-identical, so the replacement strings
    in `_AUSTIN_AGENT_SENTENCES` were lifted verbatim from those branches. This
    pins that: a well-meaning edit to the table is a change to what Austin
    customers read.
    """
    sj_lateral = (
        "The packet describes a second-story addition, but no lateral analysis "
        "/ shear wall / structural calculation language was detected. San José "
        "is in Seismic Design Category D2 — second-story additions need "
        "engineered lateral analysis, and the existing first-story walls and "
        "foundations must be checked for the added seismic mass. Missing "
        "lateral analysis is a classic multi-round correction."
    )
    austin = CV.for_jurisdiction(sj_lateral, "austin")
    assert austin == (
        "The packet describes a second-story addition, but no lateral analysis "
        "/ braced wall / structural calculation language was detected. Austin's "
        "governing lateral load case is WIND, not seismic — the 2024 IRC as "
        "amended requires a braced wall design, and the existing first-story "
        "walls and foundation must be shown to carry the added load. Missing "
        "lateral design is a classic multi-round correction."
    )

    sj_vent = (
        "ducted to the exterior per CRC R303.3 / CALGreen 4.506 — an openable "
        "window alone does not comply."
    )
    assert CV.for_jurisdiction(sj_vent, "austin") == (
        "ducted to the exterior per the adopted 2024 IRC R303.3 / 2024 UMC — an "
        "openable window alone does not comply."
    )

    # NYC gets a code it actually adopts, and no IRC anywhere.
    for text in (sj_lateral, sj_vent):
        nyc = CV.for_jurisdiction(text, "nyc")
        assert "IRC" not in nyc
        assert "Seismic Design Category" not in nyc
        assert CV.residual_california_tokens(nyc) == []
    assert "NYC Building Code Chapter 16" in CV.for_jurisdiction(sj_lateral, "nyc")

    # San José is untouched.
    assert CV.for_jurisdiction(sj_lateral, "san_jose") == sj_lateral


def test_apn_is_not_demanded_outside_san_jose():
    """An APN is a California county identifier and we asked for it everywhere.

    `_PROFILES` is keyed on permit type alone, so the ADU profile demanded an
    "Assessors Parcel Number (APN)" in every jurisdiction. Austin ADU reports
    have carried "Assessors Parcel Number (APN) not found" since the Austin
    expansion shipped, and the first synthetic NYC ADU packet reproduced it on a
    Queens property. New York City identifies property by Borough-Block-Lot and
    Austin by a Travis County (TCAD) ID; neither issues an APN.

    It is dropped rather than renamed because there is no extractor for a BBL or
    a TCAD ID — asking for one by name would move the wrong request, not remove
    it.
    """
    from app.agents.field_validator import _profile_for

    # San Francisco is included deliberately. It IS California and its
    # parcels do have an assessor identifier — but SF uses Block and Lot
    # (3512/043), and `extraction_tools._APN_RE` matches 123-45-678, which is
    # Santa Clara County's format alone. Requiring a field we cannot extract
    # emits a false "missing" on every review, which is the exact defect this
    # test was written for. Widen the regex before admitting SF.
    for jurisdiction in ("austin", "nyc", "Brooklyn", "san_francisco", "sf"):
        profile = _profile_for("adu", jurisdiction)
        assert "apn" not in profile["required_fields"], jurisdiction
        assert "apn" not in profile["inconsistency_severity"], jurisdiction
        assert "apn" not in profile["summary_fields"], jurisdiction

    # San José keeps it, and a legacy NULL jurisdiction behaves like San José.
    for jurisdiction in ("san_jose", None):
        profile = _profile_for("adu", jurisdiction)
        assert "apn" in profile["required_fields"], jurisdiction
        assert "apn" in profile["summary_fields"], jurisdiction


def test_landmark_finding_is_suppressed_once_the_lpc_permit_is_in_the_packet():
    """Found by the synthetic control packet, which carries its CNE on a sheet.

    `_LANDMARK_SIGNALS` includes bare "landmark", which also appears as a PW1
    *form field label* — so the finding fired on a packet that had already
    obtained a Certificate of No Effect, telling the applicant to go do the
    thing they had done. Approval evidence now suppresses it.
    """
    with_approval = nyc_review.run(_nyc_state(
        "Premises is within the Park Slope Historic District. "
        "LPC Certificate of No Effect, LPC Docket No. LPC-26-09912, attached."
    ))
    assert with_approval["nyc_landmark_or_historic"] is True
    assert with_approval["nyc_lpc_approval_present"] is True
    assert not any("LPC" in t for t in _titles(with_approval))

    without = nyc_review.run(_nyc_state(
        "Premises is within the Park Slope Historic District."))
    assert without["nyc_lpc_approval_present"] is False
    assert any("LPC" in t for t in _titles(without))


@pytest.mark.parametrize("text,expected", [
    ("Related Job (electrical ED16A) — not entered —", False),
    ("Related Job (electrical ED16A) EL-2026-0044182 filed", True),
    ("Related Job: N/A", False),
    ("no mention of the field at all", None),
])
def test_solar_related_job_linkage_reads_the_window_not_the_phrase(text, expected):
    """The highest-value NYC solar check, and one aliases cannot decide.

    "Related Job" is a PW1 field label present whether or not a value was
    entered, and "ED16A" / "Electrical Job No." appear on the electrical sheet
    regardless. The synthetic solar fixture — built with the Related Job
    deliberately not entered — scored 100 because every alias matched. The
    decision needs the text around the phrase.
    """
    from app.agents.nyc_review import _related_job_linked

    assert _related_job_linked(text.lower()) is expected


def test_solar_packet_without_the_related_job_link_is_flagged_critical():
    out = nyc_review.run(_nyc_state(
        "PW1 tab: Related Job (electrical ED16A) — not entered — . "
        "Rooftop photovoltaic array. Electrical Job No. EL-2026-0044182.",
        permit_type="solar_storage",
    ))
    assert out["nyc_solar_related_job_linked"] is False
    hits = [f for f in out["findings"] if "Related Job" in f["title"]]
    assert len(hits) == 1 and hits[0]["severity"] == "critical"


# ── the architect's own address is not the project address ────────────────────

def _addr(text: str):
    from app.agents.tools.extraction_tools import (
        extract_addresses, usable_address_occurrences,
    )
    occ = extract_addresses.invoke(
        {"text": text, "filename": "p.pdf", "page_number": 1})
    kept, dropped = usable_address_occurrences(occ)
    return ([o["value"] for o in kept],
            [d.split(": ", 1)[1] for d in dropped])


def test_design_professional_title_block_is_not_a_project_address():
    """We reported the applicant's own architect as a conflicting address.

    Every sheet of a real drawing set carries the design professional's office
    address in the title block. On 265 Cumberland Street that is "Boschen
    Design, Architecture / 111 John Street, Suite 1235" on all 17 sheets, so
    every NYC packet produced a "Property address inconsistency" naming the
    architect. `_AGENCY_ADDRESS_MARKERS` cannot fix this — it works because
    there are a handful of permit offices, whereas there is one office address
    per firm.
    """
    kept, dropped = _addr(
        "Alterations at 265 Cumberland Street Brooklyn, NY  Boschen Design, "
        "Architecture 111 John Street, Suite 1235 New York, NY 10038 "
        "(212) 619-2440"
    )
    assert kept == ["265 Cumberland Street"]
    assert dropped == ["111 John Street"]


def test_a_practice_word_alone_never_suppresses_an_address():
    """"design" is an ordinary English word on a drawing set.

    Suppressing the *project* address hides a genuine conflict, which is worse
    than the noise this fix removes — so a practice marker must be corroborated
    by a contact signal (phone, suite, email) before anything is dropped.
    """
    kept, dropped = _addr("Proposed ADU design at 1428 Lincoln Avenue San Jose CA")
    assert kept == ["1428 Lincoln Avenue"] and dropped == []

    # Firm name, but no contact details anywhere — keep it and let the reviewer
    # see the noise rather than risk hiding the project address.
    kept, dropped = _addr("Okonkwo Studio Architecture 190 Fifth Avenue")
    assert kept == ["190 Fifth Avenue"] and dropped == []


def test_a_labelled_project_address_survives_inside_a_title_block():
    """An explicit label vetoes suppression, whatever else is adjacent."""
    kept, dropped = _addr(
        "Ferreira Consulting Engineers (212) 555-0100  "
        "Project Address: 2233 Bedford Avenue"
    )
    assert kept == ["2233 Bedford Avenue"] and dropped == []


def test_a_real_two_address_conflict_still_reports():
    """The guard must not swallow the case it exists to preserve."""
    kept, dropped = _addr(
        "Premises: 1012 Shelley Avenue. Site plan references 3408 Bonnell Road."
    )
    assert kept == ["1012 Shelley Avenue", "3408 Bonnell Road"]
    assert dropped == []


def test_caption_fused_into_an_address_is_treated_as_garbled():
    """The mirror of the "34principal" fusion, and the one that got through.

    Large sheets fuse a caption into the line below. On 265 Cumberland Street a
    "1940s Tax Photo" caption merged with the borough line to produce
    "1940s NYC265 Cumberland Street", which we reported to the applicant as a
    conflicting property address. The existing guard only looked for
    digits-then-letters; this join runs letters-then-digits.
    """
    from app.agents.tools.extraction_tools import _is_garbled_address

    assert _is_garbled_address("1940s NYC265 Cumberland Street") is True
    assert _is_garbled_address("207 e 34principal house 3306 grooms street") is True

    # Real addresses, including a unit suffix, must survive. "Apt 3B" and
    # "Route 9W" keep their space; only a spaceless letters-digit join is noise.
    for good in ("265 Cumberland Street", "1428 Lincoln Avenue",
                 "2233 Bedford Avenue Apt 3B", "1012 Shelley Avenue",
                 "6310 Wilhelmina Delco Drive"):
        assert _is_garbled_address(good) is False, good


# ── landmark status: read the answer, not the label ──────────────────────────

@pytest.mark.parametrize("text,expected", [
    # A PW1 field label with a negative answer. The Queens synthetic ADU fixture
    # is exactly this, and it drew an LPC finding telling an ordinary homeowner
    # to obtain a permit their property does not need.
    ("Landmark / historic district  Not indicated", False),
    ("Landmark status: No", False),
    ("Property is not located in a historic district", False),
    ("Site is outside of any historic district", False),
    # Genuine landmark status.
    ("Premises is within the Park Slope Historic District", True),
    ("The building is a designated individual landmark", True),
    # "No" inside "Certificate of No Effect" / "Letter of No Objection" is NOT a
    # negative answer — those phrases prove landmark status. Treating them as
    # negation suppressed the finding on a genuinely landmarked property.
    ("Individual landmark; Certificate of No Effect attached", True),
    ("Landmark: Letter of No Objection on file", True),
    # "Docket No." abbreviates Number, not a negative answer. This suppressed
    # the finding on a packet that named its own LPC docket.
    ("Premises is within the Park Slope Historic District. LPC Certificate of "
     "No Effect, LPC Docket No. LPC-26-09912, attached.", True),
    ("Landmark status: No.", False),
    # Never raised at all.
    ("Proposed rear addition, no mention of designation", None),
])
def test_landmark_status_distinguishes_a_form_label_from_a_designation(text, expected):
    from app.agents.nyc_review import _landmark_status

    assert _landmark_status(text.lower()) is expected


def test_ordinary_property_gets_no_landmark_finding():
    """The behaviour the real packets could not test.

    Every real NYC packet came from LPC hearing materials, and LPC only sees
    landmarked buildings — so all four are landmark cases by construction and
    say nothing about how this behaves on ordinary work. A packet whose PW1
    answers the landmark question in the negative must stay quiet.
    """
    out = nyc_review.run(_nyc_state(
        "PW1: Landmark / historic district  Not indicated. "
        "Two-family dwelling, Richmond Hill, Queens.",
        permit_type="adu",
    ))
    assert out["nyc_landmark_or_historic"] is False
    assert not any("LPC" in t or "Landmark" in t for t in _titles(out))


# ── pricing is configurable, not just the Stripe Price ID ────────────────────

def test_displayed_price_is_env_configurable_per_market(monkeypatch):
    """Only the Price IDs used to be configurable, which left the drift open.

    `pricing.py` exists so the displayed and charged amounts cannot diverge, but
    until 2026-08-14 only the Stripe Price *ID* was an env var — set a market's
    Price in prod without also editing the hardcoded table and the UI advertises
    one number while Stripe charges another.
    """
    from app.core.config import settings
    from app.services import pricing as P

    assert P.pricing_for("nyc").light_cents == 1000          # table default
    monkeypatch.setattr(settings, "stripe_nyc_light_cents", 1200)
    monkeypatch.setattr(settings, "stripe_nyc_deep_cents", 2400)
    assert P.pricing_for("nyc") == P.ScanPricing(1200, 2400)
    # Aliases resolve to the same override.
    assert P.pricing_for("Brooklyn").light_cents == 1200
    # Other markets are untouched.
    assert P.pricing_for("austin").light_cents == 500
    assert P.pricing_for("san_jose").light_cents == 1000


def test_health_warns_when_a_price_id_is_set_without_its_display_amount(monkeypatch):
    """The half-configured state is the only one that silently mischarges."""
    from app.core.config import settings
    from app.services import pricing as P

    monkeypatch.setattr(settings, "stripe_nyc_light_price_id", "price_TEST")
    monkeypatch.setattr(settings, "stripe_nyc_light_cents", 0)
    warnings = P.pricing_config_warnings()
    assert any("stripe_nyc_light_cents is not" in w for w in warnings), warnings

    # Configure both and the warning goes away.
    monkeypatch.setattr(settings, "stripe_nyc_light_cents", 1200)
    assert not any("stripe_nyc_light_cents is not" in w
                   for w in P.pricing_config_warnings())
