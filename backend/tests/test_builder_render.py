"""
Tests for the builder's PDF renderer.

The single most important property here is **absent means absent**. A generated
packet that omits the tree survey must contain no trace of a tree survey
anywhere — not a placeholder page, not a "see separate submittal" note, and
above all not a row in a summary table reading "Tree survey — NOT INCLUDED".

That last one is not hypothetical. The tier-3 alias scan matches on the item
*name*, so a NOT-INCLUDED row satisfies the very item it was meant to prove
missing, and the deficient packet scores identically to the complete one. The
SF fixture run lost real time to exactly that before the rule was written down.
These tests are what stop it coming back through a well-meaning "let's show the
user what's missing" change to the cover sheet.
"""

from __future__ import annotations

import json

import fitz
import pytest

from app.builder.defects import DEFECTS, DefectManifest
from app.builder.facts import Provenance
from app.builder.project import PermitProject
from app.builder.render import build_context, render_packet, select_sheets


def _project(**overrides) -> PermitProject:
    project = PermitProject.create("austin", "addition")
    facts = {
        "address": "1802 W 39th St",
        "lot_area_sqft": 7405.0,
        "existing_gfa_sqft": 1680.0,
        "added_gfa_sqft": 620.0,
        "building_footprint_sqft": 2100.0,
        "impervious_area_sqft": 3000.0,
        "unit_count": 1,
        "year_built": 1954,
        "in_historic_district": False,
        "trees_on_or_adjacent_site": True,
        "adds_bedroom": True,
        "adds_plumbing": True,
        "adds_second_story": False,
        "removes_load_bearing_wall": False,
        "exceeds_prescriptive_spans": False,
        "in_or_near_floodplain": False,
        "within_100ft_of_creek": False,
        "in_wildland_urban_interface": False,
        "near_hazardous_pipeline": False,
        "on_septic_system": False,
        "driveway_or_rowwork": False,
    }
    facts.update(overrides)
    for key, value in facts.items():
        project.facts.set(key, value, Provenance.USER)
    project.refresh()
    return project


def _manifest(defect_ids=(), control_ids=(), packet_id="t") -> DefectManifest:
    return DefectManifest(
        packet_id=packet_id, jurisdiction="austin", permit_type="addition",
        defect_ids=tuple(defect_ids), control_ids=tuple(control_ids),
    )


def _text(pdf_path) -> str:
    doc = fitz.open(pdf_path)
    return " ".join(page.get_text() for page in doc).lower()


# ── It renders at all ────────────────────────────────────────────────────────


def test_a_clean_project_renders_every_required_sheet(tmp_path):
    project = _project()
    pdf, truth_path = render_packet(
        project, _manifest(), name="clean", out_dir=tmp_path
    )
    assert pdf.exists()
    truth = json.loads(truth_path.read_text())
    assert truth["slots_absent"] == []
    assert truth["sheets"] > 10


def test_every_page_carries_the_synthetic_watermark(tmp_path):
    """A stray copy must never be mistakable for a filing."""
    pdf, _ = render_packet(_project(), _manifest(), name="w", out_dir=tmp_path)
    doc = fitz.open(pdf)
    for page in doc:
        assert "SYNTHETIC TEST FIXTURE" in page.get_text()


def test_sheets_carry_enough_text_to_be_a_realistic_corpus(tmp_path):
    """
    A near-empty sheet changes retrieval behaviour for reasons unrelated to the
    defect under test. Not a fidelity guarantee — just a floor.
    """
    pdf, _ = render_packet(_project(), _manifest(), name="d", out_dir=tmp_path)
    doc = fitz.open(pdf)
    for page in doc:
        assert len(page.get_text()) > 300


# ── Absent means absent ──────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "defect_id,forbidden",
    [
        ("omit_tree_survey", ("tree survey", "critical root zone", "heritage")),
        ("omit_austin_energy_application", ("austin energy", "bspa", "espa")),
        ("omit_historic_documentation", ("historic review", "historic preservation")),
        ("missing_egress_schedule_with_new_bedroom",
         ("egress window", "net clear opening")),
    ],
)
def test_an_omitted_sheet_leaves_no_trace_anywhere(tmp_path, defect_id, forbidden):
    pdf, _ = render_packet(
        _project(), _manifest([defect_id]), name=defect_id, out_dir=tmp_path
    )
    text = _text(pdf)
    for phrase in forbidden:
        assert phrase not in text, (
            f"{defect_id} left '{phrase}' in the packet. An omitted item must "
            f"leave no trace — a mention satisfies the alias scan for the very "
            f"item it was meant to prove missing."
        )


def test_the_clean_packet_does_contain_what_the_deficient_one_drops(tmp_path):
    """The matched-pair check. Without this, the test above passes vacuously."""
    pdf, _ = render_packet(_project(), _manifest(), name="pair", out_dir=tmp_path)
    text = _text(pdf)
    for phrase in ("tree survey", "austin energy", "egress window",
                   "historic review"):
        assert phrase in text


def test_the_drawing_index_never_lists_a_sheet_that_was_not_drawn(tmp_path):
    pdf, truth_path = render_packet(
        _project(), _manifest(["omit_tree_survey"]), name="idx", out_dir=tmp_path
    )
    truth = json.loads(truth_path.read_text())
    doc = fitz.open(pdf)
    cover = doc[0].get_text()
    # A1.1 is the tree sheet. It must not appear in the index on the cover.
    assert "A1.1" not in cover
    assert "A1.1" not in truth["sheet_numbers"]


# ── Content alterations ──────────────────────────────────────────────────────


def test_the_california_energy_defect_renders_a_cf1r_not_an_iecc_sheet(tmp_path):
    pdf, _ = render_packet(
        _project(), _manifest(["california_energy_forms"]),
        name="cf1r", out_dir=tmp_path,
    )
    text = _text(pdf)
    assert "cf1r" in text
    assert "title 24" in text
    assert "2024 international energy conservation code" not in text


def test_the_seismic_defect_renders_holdowns_not_wind_bracing(tmp_path):
    pdf, _ = render_packet(
        _project(), _manifest(["seismic_instead_of_wind_bracing"]),
        name="seismic", out_dir=tmp_path,
    )
    text = _text(pdf)
    assert "seismic design category" in text
    assert "holdown" in text
    assert "wind bracing" not in text


def test_the_far_defect_renders_absolute_gfa_not_a_percentage(tmp_path):
    pdf, _ = render_packet(
        _project(), _manifest(["far_as_absolute_gfa"]),
        name="far", out_dir=tmp_path,
    )
    text = _text(pdf)
    assert "per building" in text
    assert "floor to area ratio (per unit)" not in text


def test_dropping_the_existing_plan_keeps_the_proposed_one(tmp_path):
    """
    The pair shares one checklist slot, so this drops one sheet of two rather
    than the whole slot.
    """
    pdf, truth_path = render_packet(
        _project(), _manifest(["omit_existing_floor_plan"]),
        name="halfpair", out_dir=tmp_path,
    )
    truth = json.loads(truth_path.read_text())
    assert "A2.0" not in truth["sheet_numbers"]   # existing
    assert "A2.1" in truth["sheet_numbers"]       # proposed
    text = _text(pdf)
    assert "floor plan — proposed" in text or "floor plan" in text


# ── Subchapter F, the flagship control ───────────────────────────────────────


def test_a_single_unit_packet_fills_in_subchapter_f(tmp_path):
    pdf, _ = render_packet(
        _project(unit_count=1), _manifest(), name="one", out_dir=tmp_path
    )
    assert "subchapter f" in _text(pdf)


def test_a_two_unit_home_packet_correctly_leaves_subchapter_f_blank(tmp_path):
    """
    Post-HOME, Subchapter F is single-unit-only. A two-unit packet that omits it
    is CORRECT, and this fixture is what proves the grader stays quiet about it.
    Source: Plan Review Comments Report, BOA case C15-2026-0005.
    """
    pdf, _ = render_packet(
        _project(unit_count=2), _manifest(), name="two", out_dir=tmp_path
    )
    text = _text(pdf)
    assert "subchapter f" not in text
    assert "home ordinance" in text
    assert "per dwelling unit" in text


# ── The answer key ───────────────────────────────────────────────────────────


def test_the_truth_sidecar_is_written_beside_the_pdf(tmp_path):
    pdf, truth_path = render_packet(
        _project(), _manifest(["omit_tree_survey"], ["no_california_forms_demanded"]),
        name="key", out_dir=tmp_path,
    )
    assert truth_path.exists()
    truth = json.loads(truth_path.read_text())
    assert truth["synthetic"] is True
    assert truth["manifest"]["defects"][0]["id"] == "omit_tree_survey"
    assert truth["manifest"]["controls"][0]["id"] == "no_california_forms_demanded"
    assert "tree_survey_protection" in truth["slots_absent"]


def test_facts_the_renderer_invented_are_recorded_as_assumed(tmp_path):
    """
    A packet built on defaults is a valid fixture but is not evidence about a
    real project. The sidecar has to say which numbers nobody supplied.
    """
    bare = PermitProject.create("austin", "addition")
    bare.refresh()
    _pdf, truth_path = render_packet(
        bare, _manifest(), name="bare", out_dir=tmp_path
    )
    truth = json.loads(truth_path.read_text())
    assert "lot_area_sqft" in truth["assumed_facts"]
    assert "year_built" in truth["assumed_facts"]


def test_every_defect_has_a_render_effect():
    """
    A defect described as injected but rendering nothing would sit in a manifest
    claiming a packet contains a problem it does not contain — the answer key
    would be lying, and every score computed against it would be wrong.
    """
    for defect in DEFECTS:
        assert defect.omits or defect.alters, (
            f"{defect.id} has prose in `mutation` but no render effect."
        )


def test_every_render_effect_names_a_real_slot():
    from app.builder.slots import build_slots

    slot_ids = {s.id for s in build_slots("austin", "addition")}
    for defect in DEFECTS:
        for slot_id in defect.omits:
            assert slot_id in slot_ids, f"{defect.id} omits unknown slot {slot_id}"


def test_selecting_sheets_skips_slots_that_do_not_apply():
    """A slot the project resolved as not-required earns no sheet."""
    project = _project(adds_bedroom=False)
    ctx = build_context(project, _manifest())
    sheets = select_sheets(ctx)
    assert "egress_window_schedule" not in {s[4] for s in sheets}
