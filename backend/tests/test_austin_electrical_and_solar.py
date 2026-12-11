"""
Austin's two Austin Energy permits, and the review that was keyed to the
wrong fact.

Neither of these is a building-permit project. Solar and storage take an
Auxiliary Power Electrical Permit; service work takes an 'Upgrade' or a
'Repair' EP. Standard rooftop PV takes no building permit AT ALL, which is the
single most consequential fact about this type and the one a builder written
around additions gets wrong by default.

The defect these carry a test for
---------------------------------
`transformer_capacity_review` was conditioned on `atx_ess_present` — on having
a battery. The Solar Permitting Manual says the DG Planning Application /
Transformer Capacity review fires at 25 kW-ac combined, on the Downtown
Network, or with a grid-parallel generator. Having a battery triggers a
DIFFERENT review, DG Plan Review, which is a separate checklist item.

So the condition was wrong in both directions: a 5 kW rooftop array with a
small battery was told it needed a transformer capacity review it does not,
and a 30 kW array with no battery was not told about one it does. The item's
own NAME said "≥25 kW-ac" and its aliases listed "downtown network" and
"spinning generator" — the slot knew the rule and the condition did not.
"""

from __future__ import annotations

import pytest

from app.builder import drafts
from app.builder.conversation import extract_facts
from app.builder.facts import Provenance
from app.builder.jurisdictions import builder_permit_types
from app.builder.project import (
    CONDITION_RESOLVERS,
    TRANSFORMER_CAPACITY_REVIEW_KW_AC,
    PermitProject,
    prompt_for,
)
from app.builder.rules.austin import ELECTRICAL_PERMIT_TYPES, evaluate_austin_triggers

ELECTRICAL = ["electrical_panel_upgrade", "solar_storage"]


def _project(permit_type: str, **facts) -> PermitProject:
    project = PermitProject.create(jurisdiction="austin", permit_type=permit_type)
    for key, value in facts.items():
        project.facts.set(key, value, Provenance.USER)
    project.refresh()
    return project


def _trigger(triggers, key: str):
    return next(t for t in triggers if t.key == key)


def test_the_electrical_set_is_what_these_tests_assume():
    """Written out, not derived — a derived list collects zero cases when emptied."""
    assert sorted(ELECTRICAL_PERMIT_TYPES) == sorted(ELECTRICAL)
    for permit_type in ELECTRICAL:
        assert permit_type in builder_permit_types("austin")


def test_austin_now_offers_every_type_its_scanner_supports():
    from app.agents.workflows import supported_permit_types

    assert set(builder_permit_types("austin")) == set(supported_permit_types("austin"))


# ── no duplicate reviews ─────────────────────────────────────────────────────


@pytest.mark.parametrize("permit_type", ELECTRICAL)
def test_each_review_key_appears_exactly_once(permit_type):
    """
    These scopes append their own building_code and austin_water triggers.

    The generic ones are guarded rather than chained onto an `else`, so a
    mistake here produces two triggers under one key — which the UI would
    silently show one of, rather than failing.
    """
    keys = [t.key for t in evaluate_austin_triggers({}, permit_type=permit_type)]
    assert len(keys) == len(set(keys)), [k for k in keys if keys.count(k) > 1]


@pytest.mark.parametrize("permit_type", ELECTRICAL)
def test_neither_scope_describes_itself_as_a_building_permit_project(permit_type):
    prose = " ".join(
        t.reason for t in evaluate_austin_triggers({}, permit_type=permit_type)
    ).lower()
    assert "the addition changes gross floor area" not in prose


# ── the rooftop / ground-mount fork ──────────────────────────────────────────


def test_standard_rooftop_pv_takes_no_building_permit():
    trigger = _trigger(
        evaluate_austin_triggers(
            {"is_ground_mount_or_bipv": False, "inside_city_limits": True},
            permit_type="solar_storage",
        ),
        "building_code",
    )
    assert trigger.status == "not_triggered"


def test_ground_mount_inside_city_limits_does():
    trigger = _trigger(
        evaluate_austin_triggers(
            {"is_ground_mount_or_bipv": True, "inside_city_limits": True},
            permit_type="solar_storage",
        ),
        "building_code",
    )
    assert trigger.is_triggered


def test_the_same_array_in_the_etj_does_not():
    """Both facts are needed; neither settles it alone."""
    trigger = _trigger(
        evaluate_austin_triggers(
            {"is_ground_mount_or_bipv": True, "inside_city_limits": False},
            permit_type="solar_storage",
        ),
        "building_code",
    )
    assert trigger.status == "not_triggered"


def test_a_ground_mount_at_an_unknown_address_stays_open():
    trigger = _trigger(
        evaluate_austin_triggers(
            {"is_ground_mount_or_bipv": True}, permit_type="solar_storage"
        ),
        "building_code",
    )
    assert trigger.is_unknown


# ── the transformer capacity review, which is not the battery question ───────


def _transformer(**facts):
    return CONDITION_RESOLVERS["atx_transformer_capacity_review"](facts)


def test_a_small_system_with_a_battery_does_not_need_a_transformer_review():
    """The first half of the defect: a battery is not the trigger."""
    assert _transformer(
        total_der_capacity_kw_ac=5.0,
        has_energy_storage=True,
        on_downtown_network=False,
        has_spinning_generator=False,
    ) is False


def test_a_large_system_with_no_battery_does():
    """The second half: 25 kW-ac is the trigger, battery or not."""
    assert _transformer(
        total_der_capacity_kw_ac=30.0,
        has_energy_storage=False,
    ) is True


def test_the_threshold_is_inclusive():
    assert _transformer(
        total_der_capacity_kw_ac=TRANSFORMER_CAPACITY_REVIEW_KW_AC
    ) is True


@pytest.mark.parametrize("fact", ["on_downtown_network", "has_spinning_generator"])
def test_either_other_trigger_is_enough_on_its_own(fact):
    assert _transformer(total_der_capacity_kw_ac=5.0, **{fact: True}) is True


def test_an_unanswered_capacity_does_not_read_as_a_small_system():
    """Unknown, not False. A missing rule is not zero."""
    assert _transformer(on_downtown_network=False) is None


def test_the_battery_still_gates_dg_plan_review():
    """`atx_ess_present` was not wrong — it was on the wrong item."""
    assert CONDITION_RESOLVERS["atx_ess_present"]({"has_energy_storage": True}) is True


# ── the ESPA fork ────────────────────────────────────────────────────────────


def test_utility_side_work_takes_an_espa():
    trigger = _trigger(
        evaluate_austin_triggers(
            {"utility_side_work": True}, permit_type="electrical_panel_upgrade"
        ),
        "austin_energy",
    )
    assert trigger.is_triggered
    assert "espa" in trigger.requires_documents


def test_a_customer_side_panel_swap_does_not():
    trigger = _trigger(
        evaluate_austin_triggers(
            {"utility_side_work": False}, permit_type="electrical_panel_upgrade"
        ),
        "austin_energy",
    )
    assert trigger.status == "not_triggered"


def test_solar_always_takes_a_dgpa_and_an_interconnection_agreement():
    """No small-system exemption — the detail people expect and do not find."""
    trigger = _trigger(
        evaluate_austin_triggers({}, permit_type="solar_storage"), "austin_energy"
    )
    assert trigger.is_triggered
    assert {"dgpa", "interconnection_agreement"} <= set(trigger.requires_documents)


# ── conditions, questions and prompts ────────────────────────────────────────


@pytest.mark.parametrize("permit_type", ELECTRICAL)
def test_every_condition_has_a_resolver(permit_type):
    stuck = [
        s.id
        for s in _project(permit_type).slots
        if s.rationale and "no resolver" in s.rationale
    ]
    assert not stuck, f"conditions with no resolver: {stuck}"


@pytest.mark.parametrize(
    "permit_type,fact",
    [
        ("electrical_panel_upgrade", "utility_side_work"),
        ("electrical_panel_upgrade", "has_ev_charger"),
        ("solar_storage", "has_energy_storage"),
        ("solar_storage", "is_ground_mount_or_bipv"),
        ("solar_storage", "inside_city_limits"),
    ],
)
def test_the_facts_that_decide_things_actually_get_asked(permit_type, fact):
    assert fact in set(_project(permit_type).next_question_keys(limit=40))


@pytest.mark.parametrize(
    "fact",
    ["inside_city_limits", "on_downtown_network", "utility_side_work",
     "total_der_capacity_kw_ac"],
)
def test_no_prompt_carries_austin_into_another_city(fact):
    """
    Caught twice in one session: `pool_in_scope` and then `inside_city_limits`.

    FACT_PROMPTS is global. Anything city-specific belongs in
    FACT_PROMPT_RIDERS, which is keyed by jurisdiction.
    """
    for city in ("nyc", "san_francisco", "san_jose"):
        assert "austin" not in prompt_for(city, fact).lower()


# ── parsing ──────────────────────────────────────────────────────────────────


def test_kwh_is_not_read_as_kw_ac():
    """
    Battery ENERGY is not system OUTPUT.

    A 13.5 kWh Powerwall is about 5 kW-ac. Reading the first number as
    capacity overstates a battery project by roughly triple, which is enough
    to invent a transformer capacity review at the 25 kW-ac line.
    """
    assert extract_facts("It's a 13.5 kWh Powerwall.").get(
        "total_der_capacity_kw_ac"
    ) is None


def test_kw_ac_is_read():
    assert extract_facts("Total output is 7.6 kW-ac.").get(
        "total_der_capacity_kw_ac"
    ) == pytest.approx(7.6)


def test_a_battery_is_energy_storage_and_only_implies_fdny_scope():
    """
    "battery storage" is a direct positive for `has_energy_storage` and an
    implication for `has_fdny_scope`, which is an OR of three unrelated
    things. The denying direction is where this matters: "no battery" denies
    the ESS and says nothing about a standpipe.
    """
    facts = extract_facts("No battery, panels only.")
    assert facts.get("has_energy_storage") is False
    assert facts.get("has_fdny_scope") is None


# ── what we draft ────────────────────────────────────────────────────────────


def test_the_electrical_application_does_not_ask_for_floor_area():
    """A building-permit question on an electrical permit is an invented blank."""
    draft = drafts.draft_slot(
        _project("electrical_panel_upgrade"), "electrical_permit_application"
    )
    table = next(b for b in draft.blocks if b["type"] == "table")
    labels = " ".join(row[0] for row in table["rows"]).lower()
    assert "floor area" not in labels
    assert "service size" in labels


@pytest.mark.parametrize(
    "permit_type,slot_id",
    [
        ("electrical_panel_upgrade", "electrical_permit_application"),
        ("solar_storage", "aux_power_ep_application"),
    ],
)
def test_the_application_names_the_right_permit(permit_type, slot_id):
    draft = drafts.draft_slot(_project(permit_type), slot_id)
    table = next(b for b in draft.blocks if b["type"] == "table")
    route = next(row[1] for row in table["rows"] if row[0].startswith("Permit"))
    assert "Electrical Permit" in route or "Auxiliary Power" in route
    assert "Addition" not in route


def test_the_capacity_check_does_not_claim_the_figures_agree():
    """
    It lists what must match across four documents we do not hold.

    Anything we generate and then read back is not evidence, so this sheet
    names the comparison rather than performing it — and carries
    satisfies_requirement=False for that reason.
    """
    draft = drafts.draft_slot(
        _project("solar_storage", total_der_capacity_kw_ac=7.6),
        "capacity_figures_consistency",
    )
    prose = " ".join(
        line for block in draft.blocks for line in block.get("lines", [])
    ).lower()
    assert "does not verify" in prose
    assert drafts.CAPABILITIES["capacity_figures_consistency"].satisfies_requirement is False
