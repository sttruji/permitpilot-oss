"""
What a New York homeowner can do while the licensed work is queued.

NYC drafted nothing at all until 2026-08-31, then one sheet. A tester's summary
of that state was "NYC feels more like a checklist than a builder": twelve
documents needing somebody else and nothing the applicant could produce.

Two more, both deliberately NOT the filed document:

  tenant_protection_plan  the six statutory sections of AC 28-104.8.4 turned
                          into the questions the RDP will ask anyway, with the
                          answers already stated filled in. The plan itself is
                          signed by BOTH the RDP and the owner and is approved
                          before the permit issues.

  cost_affidavit          PW3 data. Transcription apart from one number, which
                          the builder refuses to guess because it sets the
                          filing fee, is verified again at sign-off, and in the
                          floodplain feeds the substantial-improvement test.

Both carry `satisfies_requirement=False`, so accepting them leaves the
requirement open and the item on the handoff. A draft that marks a requirement
complete because it exists is the whole failure mode this feature was built
around.
"""

import pytest

from app.builder.drafts import CAPABILITIES, draft_slot
from app.builder.project import DRAFT_INPUT_FACTS, PermitProject, describe_fact
from app.builder.conversation import extract_facts

NYC_TYPES = ("addition", "adu", "bathroom_remodel", "garage_conversion",
             "kitchen_remodel")


def _project(permit_type: str = "garage_conversion") -> PermitProject:
    p = PermitProject.create("nyc", permit_type)
    for key, value in (
        ("address", "41-27 Sample Crescent"),
        ("existing_gfa_sqft", 1608.0),
        ("added_gfa_sqft", 240.0),
        ("unit_count", 1),
        ("occupied_during_construction", True),
        ("adds_plumbing", True),
    ):
        p.facts.set(key, value, None)
    return p


@pytest.mark.parametrize("permit_type", NYC_TYPES)
def test_new_york_drafts_three_things_on_every_type(permit_type):
    """
    Per type, not per city. Five NYC permit types would all pass a per-city
    check the moment one of them worked.
    """
    project = PermitProject.create("nyc", permit_type)
    draftable = {
        s.id for s in project.slots
        if s.applicability.value != "not_required"
        and CAPABILITIES.get(s.id)
        and CAPABILITIES[s.id].draftable
    }
    assert {"dob_now_job_filing", "tenant_protection_plan",
            "cost_affidavit"} <= draftable


@pytest.mark.parametrize("slot_id", ["tenant_protection_plan", "cost_affidavit"])
def test_neither_closes_its_requirement(slot_id):
    assert CAPABILITIES[slot_id].draftable
    assert CAPABILITIES[slot_id].satisfies_requirement is False


def test_the_tpp_worksheet_is_not_marked_as_needing_a_seal():
    """
    `accept_draft` refuses any slot flagged `requires_seal`, so marking the
    worksheet sealed would make it undraftable — the seal attaches to the
    plan, which this explicitly is not.
    """
    assert CAPABILITIES["tenant_protection_plan"].requires_seal is False


def test_the_tpp_covers_all_six_statutory_sections():
    """
    AC 28-104.8.4, as recorded in the NYC checklist's own description of this
    slot. Taken from the sourced artifact in the repo, not from recollection.
    """
    draft = draft_slot(_project(), "tenant_protection_plan")
    blob = " ".join(
        str(cell).lower()
        for block in draft.blocks if block["type"] == "table"
        for row in block["rows"] for cell in row
    )
    for section in ("egress", "fire safety", "structural safety",
                    "health requirements", "housing standards", "noise"):
        assert section in blob, f"TPP worksheet omits {section}"


def test_the_tpp_says_plainly_that_it_is_not_the_plan():
    draft = draft_slot(_project(), "tenant_protection_plan")
    notes = " ".join(
        line for b in draft.blocks if b["type"] == "notes" for line in b["lines"]
    )
    assert "not the Tenant Protection Plan" in notes
    assert "Local Law 154 of 2017" in notes


def test_the_tpp_reports_an_unstated_fact_as_unstated():
    """
    Blank is a lie in a worksheet somebody hands to a professional — it reads
    as "no". The three states have to stay three.
    """
    draft = draft_slot(_project(), "tenant_protection_plan")
    answers = [
        row[1] for b in draft.blocks if b["type"] == "table"
        for row in b["rows"]
    ]
    assert "not yet stated" in answers


def test_the_pw3_refuses_to_invent_a_cost():
    draft = draft_slot(_project(), "cost_affidavit")
    rows = {r[0]: r[1] for b in draft.blocks if b["type"] == "table" for r in b["rows"]}
    assert rows["Declared cost of the work"] == "TO BE SUPPLIED"
    notes = " ".join(
        line for b in draft.blocks if b["type"] == "notes" for line in b["lines"]
    )
    assert "will not guess it" in notes


def test_the_pw3_uses_a_stated_cost():
    project = _project()
    project.facts.set("estimated_cost_usd", 42000.0, None)
    draft = draft_slot(project, "cost_affidavit")
    rows = {r[0]: r[1] for b in draft.blocks if b["type"] == "table" for r in b["rows"]}
    assert rows["Declared cost of the work"] == "$42,000"


def test_the_pw3_names_the_floodplain_consequence_only_in_the_floodplain():
    """
    The substantial-improvement test is a real and serious consequence of the
    declared cost — and it is not one everywhere, so asserting it on a dry lot
    would be a fabricated stake.
    """
    dry = draft_slot(_project(), "cost_affidavit")
    assert not any(
        "substantial-improvement" in line
        for b in dry.blocks if b["type"] == "notes" for line in b["lines"]
    )

    wet = _project()
    wet.facts.set("in_or_near_floodplain", True, None)
    flooded = draft_slot(wet, "cost_affidavit")
    assert any(
        "substantial-improvement" in line
        for b in flooded.blocks if b["type"] == "notes" for line in b["lines"]
    )


# ── the cost fact ─────────────────────────────────────────────────────────────

@pytest.mark.parametrize(
    "text,expected",
    [
        ("The contract is $42,000.", 42000.0),
        ("The job will cost about $40k.", 40000.0),
        ("Our estimate is 55 thousand dollars.", 55000.0),
        ("The budget is around $18,500.", 18500.0),
        ("It is a $40k job on a 7,800 sq ft lot.", 40000.0),
        # A bare number in a sentence about a house is an area far more often
        # than a price, and guessing wrong puts a fabricated figure on a sworn
        # affidavit. A currency symbol or a scale word is required.
        ("The lot is about 7,800 square feet.", None),
        ("The house is 1,438 square feet, built in 1968.", None),
        ("We want a 240 square foot conversion.", None),
        ("I have no idea what it will cost.", None),
    ],
)
def test_cost_extraction(text, expected):
    assert extract_facts(text).get("estimated_cost_usd") == expected


def test_the_cost_reads_back_as_money_not_as_a_measurement():
    assert describe_fact("estimated_cost_usd", 42000.0) == "cost of work $42,000"


def test_the_cost_is_asked_for_last():
    """
    It changes neither the document list nor whether the project fits — it
    changes whether a sheet comes out filled in. Asking for it before the lot
    area would be the builder optimising for its own output over the
    applicant's answer.
    """
    project = PermitProject.create("nyc", "garage_conversion")
    # The full ordering, not `next_question_keys()` — that takes the first
    # three, and being outside them is the point.
    wanted = project._wanted_keys()
    assert "estimated_cost_usd" in wanted, "nothing would ever ask for it"
    assert wanted[-1] == "estimated_cost_usd", (
        f"cost should be the last thing asked, got order {wanted}"
    )


def test_the_cost_does_not_crowd_out_a_real_question():
    """
    The three questions actually put in front of somebody must still be the
    ones that change their document list or their envelope.
    """
    project = PermitProject.create("nyc", "garage_conversion")
    assert "estimated_cost_usd" not in project.next_question_keys()


def test_the_cost_stops_being_asked_once_stated():
    project = PermitProject.create("nyc", "garage_conversion")
    project.facts.set("estimated_cost_usd", 42000.0, None)
    assert "estimated_cost_usd" not in project._wanted_keys()


def test_every_draft_input_fact_has_a_prompt():
    """
    A key in DRAFT_INPUT_FACTS with no prompt is a question the builder wants
    to ask and cannot phrase.
    """
    from app.builder.project import FACT_PROMPTS

    for slot_id, keys in DRAFT_INPUT_FACTS.items():
        assert slot_id in CAPABILITIES, f"{slot_id} is not a known slot"
        for key in keys:
            assert key in FACT_PROMPTS, f"{key} has no prompt"
