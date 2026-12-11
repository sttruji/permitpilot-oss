"""
Render a PermitProject to a PDF plan set, with labelled defects.

This is the piece that turns the generate→grade loop from an architecture into
an experiment. Before it, `/builder/grade` could only score hand-fed finding
lists. With it, a project becomes a real PDF that goes through the real
ingestion → classification → checklist → review pipeline, and the manifest says
what the answer should have been.

Three conventions inherited from `scripts/build_sf_packets.py`, each learned the
expensive way on the NYC and SF fixture runs. Do not quietly drop any of them.

  1. **Absent means absent.** An omitted sheet leaves no trace: no placeholder
     page, no "under separate cover", and above all no summary table listing
     required items with INCLUDED / NOT INCLUDED status. The tier-3 alias scan
     matches on the item *name*, so a row reading "Tree survey — NOT INCLUDED"
     satisfies the very item it was meant to prove missing, and the deficient
     packet then scores identically to the complete one. The cover renders a
     drawing index of sheets that actually exist.

  2. **Sheet size is 24" x 36" landscape.** `CORPUS_CHARS_PER_PAGE` is 6000 and
     a real sheet extracts several thousand characters. A letter-size fixture
     badly under-represents how much text the pipeline sees per page, which
     changes retrieval behaviour for reasons that have nothing to do with the
     defect under test.

  3. **Every page carries a watermark.** A stray copy of a generated packet must
     never be mistakable for a filing.

What is new here versus the SF and NYC generators: those hold hand-written
fixture definitions, one per scenario. This renders from arbitrary
`PermitProject` state, so the numbers on the zoning sheet are the numbers
`envelope.py` actually computed for that project. When the envelope math is
wrong, the packet is wrong in the same way — which is the only configuration in
which rendering can catch a builder bug rather than hide one.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Any, Callable, Optional

from reportlab.lib import colors
from reportlab.pdfgen import canvas

from .defects import DEFECTS_BY_ID, DefectManifest
from .envelope import subchapter_f_applies
from .project import PermitProject
from .slots import Applicability, Slot

# 24" x 36" landscape — see convention 2 in the module docstring.
PAGE_W, PAGE_H = 36 * 72, 24 * 72
MARGIN = 40
WATERMARK = "SYNTHETIC TEST FIXTURE — NOT FOR SUBMITTAL"

DEFAULT_OUT_DIR = (
    Path(__file__).resolve().parent.parent.parent / "data" / "test_packets"
)


# ── Drawing primitives ───────────────────────────────────────────────────────


def watermark(c: canvas.Canvas) -> None:
    c.saveState()
    c.setFont("Helvetica-Bold", 46)
    c.setFillColor(colors.Color(0.86, 0.86, 0.90))
    c.translate(PAGE_W / 2, PAGE_H / 2)
    c.rotate(30)
    c.drawCentredString(0, 0, WATERMARK)
    c.restoreState()


def border(c: canvas.Canvas) -> None:
    c.setStrokeColor(colors.black)
    c.setLineWidth(1.6)
    c.rect(MARGIN / 2, MARGIN / 2, PAGE_W - MARGIN, PAGE_H - MARGIN)


def text_block(c, x, y, lines, size=10, leading=14, bold_first=False):
    for i, line in enumerate(lines):
        c.setFont("Helvetica-Bold" if (bold_first and i == 0) else "Helvetica", size)
        c.drawString(x, y, str(line))
        y -= leading
    return y


def heading(c, x, y, text, size=15):
    c.setFont("Helvetica-Bold", size)
    c.drawString(x, y, text)
    c.setLineWidth(0.8)
    c.line(x, y - 5, x + c.stringWidth(text, "Helvetica-Bold", size), y - 5)
    return y - 22


def table(c, x, y, widths, rows, row_h=17, size=8.6):
    for r, row in enumerate(rows):
        cx = x
        for w, cell in zip(widths, row):
            c.setLineWidth(0.5)
            c.rect(cx, y - row_h, w, row_h, stroke=1, fill=0)
            c.setFont("Helvetica-Bold" if r == 0 else "Helvetica", size)
            c.drawString(cx + 4, y - row_h + 5, str(cell)[:78])
            cx += w
        y -= row_h
    return y - 8


def title_block(c, ctx: "RenderContext", sheet_no, sheet_title, scale, index, total):
    w, h = 470, 150
    x, y = PAGE_W - MARGIN / 2 - w - 6, MARGIN / 2 + 6
    c.setFillColor(colors.white)
    c.setStrokeColor(colors.black)
    c.setLineWidth(1.1)
    c.rect(x, y, w, h, stroke=1, fill=1)
    c.setFillColor(colors.black)

    ty = y + h - 16
    c.setFont("Helvetica-Bold", 10.5)
    c.drawString(x + 8, ty, ctx.project_title[:62])
    ty -= 13
    c.setFont("Helvetica", 9)
    c.drawString(x + 8, ty, ctx.address)
    ty -= 12
    c.drawString(x + 8, ty, f"Austin, Travis County, TX   Zoning {ctx.zoning}")
    ty -= 12
    c.drawString(x + 8, ty, f"Owner: {ctx.owner}")
    ty -= 12
    c.drawString(x + 8, ty, f"Permit class: R- 434 Addition & Alterations")

    c.setLineWidth(0.7)
    c.line(x, y + 62, x + w, y + 62)
    c.setFont("Helvetica-Bold", 9)
    c.drawString(x + 8, y + 48, "DESIGNER")
    c.setFont("Helvetica", 8.6)
    c.drawString(x + 8, y + 36, ctx.designer[:52])
    c.drawString(x + 8, y + 25, ctx.designer_licence)

    c.setFont("Helvetica-Bold", 17)
    c.drawRightString(x + w - 10, y + 40, sheet_no)
    c.setFont("Helvetica", 8.4)
    c.drawRightString(x + w - 10, y + 27, sheet_title[:44])
    c.drawRightString(x + w - 10, y + 16, f"Scale: {scale}    Sheet {index} of {total}")


# ── Render context ───────────────────────────────────────────────────────────


@dataclass
class RenderContext:
    """
    Everything a sheet renderer needs, flattened from the project.

    Facts arrive as Optionals from the FactSheet and every sheet would
    otherwise have to handle None. Defaults are filled once, here, and
    `assumed_keys` records which ones the project never actually knew — so a
    packet built on defaults is still honest about it in the truth sidecar.
    """

    project: PermitProject
    manifest: DefectManifest
    address: str = "1802 W 39TH ST"
    owner: str = "Ramirez Family Trust"
    designer: str = "Nolen Design Build LLC"
    designer_licence: str = "TX Reg. No. 24-118207"
    project_title: str = "SINGLE-FAMILY ADDITION & REMODEL"
    zoning: str = "SF-3-NP"
    lot_area: float = 7405.0
    existing_gfa: float = 1680.0
    added_gfa: float = 620.0
    footprint: float = 2100.0
    impervious: float = 3000.0
    unit_count: int = 1
    year_built: int = 1954
    assumed_keys: tuple[str, ...] = ()
    #: Named alterations active on this render, from the manifest's defects.
    alterations: frozenset[str] = frozenset()
    #: Slot ids the manifest drops.
    omitted: frozenset[str] = frozenset()

    @property
    def total_gfa(self) -> float:
        return self.existing_gfa + self.added_gfa

    @property
    def subchapter_f(self) -> bool:
        """
        Does Subchapter F govern this packet?

        Delegates to `envelope.subchapter_f_applies` rather than re-testing the
        unit count, because two sheets need the answer — the zoning tabulation
        and the elevations, which carry the tent envelope note. The first draft
        of this file inlined `unit_count <= 1` on one of them and hardcoded the
        tent note on the other, so a two-unit HOME packet correctly omitted the
        tabulation and then announced the tent envelope anyway. The
        `subchapter_f_correctly_blank_multi_unit` control caught it, which is
        exactly what a control is for.
        """
        return subchapter_f_applies(self.unit_count)

    def alt(self, name: str) -> bool:
        return name in self.alterations


def build_context(
    project: PermitProject, manifest: DefectManifest
) -> RenderContext:
    """Flatten a project + manifest into everything the sheets need."""
    f = project.facts
    assumed: list[str] = []

    def fact(key: str, default: Any) -> Any:
        value = f.get(key)
        if value is None:
            assumed.append(key)
            return default
        return value

    alterations: set[str] = set()
    omitted: set[str] = set()
    for defect_id in manifest.defect_ids:
        defect = DEFECTS_BY_ID.get(defect_id)
        if defect is None:
            continue
        if defect.alters:
            alterations.add(defect.alters)
        omitted.update(defect.omits)

    ctx = RenderContext(
        project=project,
        manifest=manifest,
        address=str(fact("address", "1802 W 39TH ST")).upper(),
        lot_area=float(fact("lot_area_sqft", 7405.0)),
        existing_gfa=float(fact("existing_gfa_sqft", 1680.0)),
        added_gfa=float(fact("added_gfa_sqft", 620.0)),
        footprint=float(fact("building_footprint_sqft", 2100.0)),
        impervious=float(fact("impervious_area_sqft", 3000.0)),
        unit_count=int(fact("unit_count", 1)),
        year_built=int(fact("year_built", 1954)),
        alterations=frozenset(alterations),
        omitted=frozenset(omitted),
    )
    ctx.assumed_keys = tuple(assumed)
    return ctx


# ── Sheets ───────────────────────────────────────────────────────────────────
#
# Each renderer draws one sheet. The `slot_id` in SHEETS gates whether it is
# rendered at all: a sheet whose slot the manifest omits is never drawn, and
# nothing anywhere else mentions it.


def sheet_cover(c, ctx: RenderContext) -> None:
    y = heading(c, MARGIN, PAGE_H - 90, "RESIDENTIAL ADDITION & REMODEL", 26)
    y = text_block(
        c, MARGIN, y,
        [
            ctx.address + ", AUSTIN, TEXAS",
            f"Legal: LOT 14 BLK C, ROSEDALE ANNEX   Zoning: {ctx.zoning}",
            f"Owner: {ctx.owner}",
            f"Year built: {ctx.year_built}",
        ],
        size=12, leading=18,
    )

    y -= 18
    y = heading(c, MARGIN, y, "SCOPE OF WORK", 14)
    y = text_block(
        c, MARGIN, y,
        [
            f"Single-story rear addition of {ctx.added_gfa:,.0f} sq ft to an existing",
            f"{ctx.existing_gfa:,.0f} sq ft single-family residence. Scope includes a new",
            "primary bedroom and bathroom, interior remodel of the adjoining",
            "hall bath, and associated electrical, plumbing and mechanical work.",
            "No change to the number of dwelling units on the lot.",
        ],
        size=10.5, leading=15,
    )

    # Code basis. Austin adopted the 2024 I-Codes on 2025-07-10 via City Code
    # Ch. 25-12. A packet citing California codes here is the loudest possible
    # jurisdiction tell, which is what `california_energy_forms` exploits.
    y -= 16
    y = heading(c, MARGIN, y, "APPLICABLE CODES", 14)
    if ctx.alt("cf1r_instead_of_iecc"):
        codes = [
            "2022 California Residential Code (CRC)",
            "2022 California Energy Code, Title 24 Part 6",
            "2022 CALGreen Residential Mandatory Measures",
            "2022 California Electrical Code",
        ]
    else:
        codes = [
            "2024 International Residential Code as amended, City Code Ch. 25-12",
            "2023 National Electrical Code",
            "2024 Uniform Plumbing Code / 2024 Uniform Mechanical Code",
            "2024 International Energy Conservation Code",
            "2024 International Fire Code / IWUIC",
            "Land Development Code Ch. 25-2 (zoning)",
        ]
    y = text_block(c, MARGIN, y, codes, size=10, leading=14)

    # Drawing index — sheets that EXIST. See convention 1.
    x2 = PAGE_W / 2 + 40
    y2 = heading(c, x2, PAGE_H - 90, "DRAWING INDEX", 16)
    rows = [["SHEET", "TITLE"]]
    for no, title, _scale, _draw, _slot in ctx.project_sheets:  # type: ignore[attr-defined]
        rows.append([no, title])
    table(c, x2, y2, [90, 420], rows, row_h=16, size=9)


def sheet_application(c, ctx: RenderContext) -> None:
    y = heading(c, MARGIN, PAGE_H - 90, "RESIDENTIAL BUILDING PERMIT APPLICATION", 18)
    y = text_block(
        c, MARGIN, y,
        [
            "New Construction or Addition — submitted through Austin Build + Connect (AB+C)",
            "Development Services Department, Residential Plan Review",
        ],
        size=10, leading=15,
    )
    y -= 14
    rows = [
        ["FIELD", "VALUE"],
        ["Project address", ctx.address],
        ["Permit class", "R- 434 Addition & Alterations"],
        ["Work class", "Addition and Remodel"],
        ["Existing gross floor area", f"{ctx.existing_gfa:,.0f} sq ft"],
        ["Proposed added floor area", f"{ctx.added_gfa:,.0f} sq ft"],
        ["Total gross floor area", f"{ctx.total_gfa:,.0f} sq ft"],
        ["Dwelling units on lot (after)", str(ctx.unit_count)],
        ["Year existing structure built", str(ctx.year_built)],
        ["Trade permits required", "Electrical, Plumbing, Mechanical"],
        ["Estimated construction value", "$186,500"],
    ]
    y = table(c, MARGIN, y, [230, 320], rows, row_h=18, size=9.5)

    y -= 10
    y = heading(c, MARGIN, y, "REVIEW TIMELINE", 13)
    text_block(
        c, MARGIN, y,
        [
            "New construction and additions: 10 business days per review cycle.",
            "Partial submittals are rejected at intake rather than corrected in review.",
        ],
        size=10, leading=14,
    )


def sheet_zoning_tabulations(c, ctx: RenderContext) -> None:
    """
    The zoning math. Two of the encoded reviewer corrections live on this sheet.

    `far_absolute_per_building` renders it the way the real applicant did in BOA
    case C15-2026-0005 — absolute gross floor area rather than a percentage, and
    per building rather than per unit — which is exactly what the reviewer
    corrected.
    """
    env = ctx.project.envelope()
    y = heading(c, MARGIN, PAGE_H - 90, "ZONING TABULATIONS", 18)

    if ctx.alt("far_absolute_per_building"):
        rows = [
            ["ITEM", "PROPOSED", "ALLOWED"],
            ["Floor to area ratio", f"{ctx.total_gfa:,.0f} sq ft",
             f"{ctx.lot_area * 0.40:,.0f} sq ft"],
            ["  (reported per building)", "1 building", "—"],
            ["Building coverage", f"{ctx.footprint:,.0f} sq ft",
             f"{ctx.lot_area * 0.40:,.0f} sq ft"],
            ["Impervious cover", f"{ctx.impervious:,.0f} sq ft",
             f"{ctx.lot_area * 0.45:,.0f} sq ft"],
        ]
    else:
        far_pct = (ctx.total_gfa / ctx.lot_area) * 100.0 if ctx.lot_area else 0.0
        limit_pct = 40.0 if ctx.unit_count <= 1 else (55.0 if ctx.unit_count == 2 else 65.0)
        rows = [
            ["ITEM", "PROPOSED", "ALLOWED"],
            ["Floor to area ratio (per unit)", f"{far_pct:.1f}%", f"{limit_pct:.0f}%"],
            ["Gross floor area", f"{ctx.total_gfa:,.0f} sq ft",
             f"{env.gfa_allowance_sqft:,.0f} sq ft"],
            ["Building coverage", f"{(ctx.footprint / ctx.lot_area) * 100:.1f}%", "40%"],
            ["Impervious cover", f"{(ctx.impervious / ctx.lot_area) * 100:.1f}%", "45%"],
        ]
    y = table(c, MARGIN, y, [260, 200, 200], rows, row_h=19, size=9.5)

    y -= 12
    y = heading(c, MARGIN, y, "LOT DATA", 13)
    y = text_block(
        c, MARGIN, y,
        [
            f"Lot area: {ctx.lot_area:,.0f} sq ft",
            f"Existing gross floor area: {ctx.existing_gfa:,.0f} sq ft",
            f"Proposed added floor area: {ctx.added_gfa:,.0f} sq ft",
            f"Total gross floor area: {ctx.total_gfa:,.0f} sq ft",
            f"Dwelling units on lot: {ctx.unit_count}",
        ],
        size=10, leading=14,
    )

    # Subchapter F. Post-HOME it is single-unit-only — a two- or three-unit HOME
    # project that correctly leaves this blank is the flagship CONTROL, so this
    # branch must stay a unit-count test.
    y -= 14
    if ctx.subchapter_f:
        y = heading(c, MARGIN, y, "SUBCHAPTER F — RESIDENTIAL DESIGN STANDARDS", 13)
        text_block(
            c, MARGIN, y,
            [
                "Single-unit lot. Subchapter F applies.",
                "FAR limit 0.40 or 2,300 sq ft minimum allowance, whichever is greater.",
                "Building coverage 40%. Impervious cover 45%.",
                "Tent envelope begins 15'-0\" above grade at the side setback line and",
                "slopes inward at 45 degrees. See elevations for compliance.",
            ],
            size=10, leading=14,
        )
    else:
        y = heading(c, MARGIN, y, "HOME ORDINANCE COMPLIANCE", 13)
        text_block(
            c, MARGIN, y,
            [
                f"{ctx.unit_count} dwelling units proposed under the HOME ordinance.",
                f"FAR limit {55 if ctx.unit_count == 2 else 65}% of lot area.",
                "Floor to area ratio is entered per dwelling unit, expressed as a",
                "percentage, per HOME ordinance compliance.",
            ],
            size=10, leading=14,
        )


def sheet_site_plan(c, ctx: RenderContext) -> None:
    y = heading(c, MARGIN, PAGE_H - 90, "PLOT / SITE PLAN", 18)
    text_block(
        c, MARGIN, y,
        [
            'Scale: 1" = 20\'-0"',
            f"Lot area {ctx.lot_area:,.0f} sq ft. Existing and proposed structures shown.",
            "Setbacks dimensioned to all property lines with leader lines.",
            "Easements, driveway and right-of-way work indicated.",
        ],
        size=10, leading=14,
    )

    # Simple site linework so the sheet reads as a drawing, not a memo.
    ox, oy, ow, oh = MARGIN + 60, 300, 900, 640
    c.setLineWidth(1.4)
    c.rect(ox, oy, ow, oh)                       # property boundary
    c.setLineWidth(1.0)
    c.rect(ox + 180, oy + 190, 460, 300)          # existing structure
    c.setDash(5, 4)
    c.rect(ox + 640, oy + 190, 190, 220)          # proposed addition
    c.setDash()
    c.setFont("Helvetica", 9)
    c.drawString(ox + 300, oy + 330, "EXISTING RESIDENCE")
    c.drawString(ox + 655, oy + 290, "PROPOSED")
    c.drawString(ox + 655, oy + 276, "ADDITION")
    c.drawString(ox + 8, oy + oh - 16, "PROPERTY LINE 62.5'")
    c.drawString(ox + 8, oy + 8, "PROPERTY LINE 62.5'")
    c.drawString(ox + 190, oy + 500, "SIDE SETBACK 5'-0\"")
    c.drawString(ox + 190, oy + 168, "REAR SETBACK 10'-0\"")
    c.drawString(ox + 690, oy + 430, "SIDE SETBACK 5'-0\"")

    ax = ox + ow + 60
    ay = 880
    ay = heading(c, ax, ay, "AUSTIN WATER", 13)
    if ctx.alt("stale_austin_water_stamp"):
        stamp = (date.today() - timedelta(days=210)).isoformat()
        rev = (date.today() - timedelta(days=12)).isoformat()
        text_block(
            c, ax, ay,
            [
                f"Austin Water plot plan review stamp: {stamp}",
                f"Plan revised {rev} — addition footprint enlarged,",
                "rear yard grading revised, service line relocated.",
                "Tap review reference AW-2025-11842.",
            ],
            size=10, leading=14,
        )
    else:
        stamp = (date.today() - timedelta(days=14)).isoformat()
        text_block(
            c, ax, ay,
            [
                f"Austin Water plot plan review stamp: {stamp}",
                "Plot plan as stamped. No revisions since review.",
                "Tap review reference AW-2025-11842.",
                "Property is served by city water and wastewater; no OSSF.",
            ],
            size=10, leading=14,
        )


def sheet_tree_survey(c, ctx: RenderContext) -> None:
    y = heading(c, MARGIN, PAGE_H - 90, "TREE SURVEY AND PROTECTION PLAN", 18)
    rows = [
        ["TAG", "SPECIES", 'DIA. @ 4.5" AFG', "CLASS", "DISPOSITION"],
        ["T-1", "Live oak (Quercus fusiformis)", '26"', "Heritage", "Preserve"],
        ["T-2", "Cedar elm (Ulmus crassifolia)", '21"', "Protected", "Preserve"],
        ["T-3", "Pecan (Carya illinoinensis)", '14"', "—", "Preserve"],
        ["T-4", "Hackberry (Celtis laevigata)", '9"', "—", "Remove"],
    ]
    y = table(c, MARGIN, y, [70, 300, 150, 130, 160], rows, row_h=19, size=9.5)

    y -= 12
    y = heading(c, MARGIN, y, "PROTECTION NOTES", 13)
    text_block(
        c, MARGIN, y,
        [
            "Critical root zone (CRZ) radius = 1 foot per inch of trunk diameter.",
            "Chain-link protective fencing shown on plan at the Half CRZ of T-1 and T-2.",
            "No impacts of any kind are proposed within the Quarter CRZ of any protected tree.",
            "Where mulch is used as alternative protection inside the Half or Quarter CRZ it",
            "is topped by decking and placed to a depth of 6 inches.",
            "Trees 19 inches diameter and greater are Protected under City Code 25-8-621.",
            "Live oak, Texas ash and pecan 24 inches and greater are Heritage under 25-8-641.",
        ],
        size=10, leading=14,
    )

    # CRZ circles.
    cx, cy = PAGE_W - 620, 480
    c.setLineWidth(1.0)
    for r, label in ((150, "T-1 FULL CRZ"), (75, "HALF CRZ"), (38, "QUARTER CRZ")):
        c.circle(cx, cy, r)
        c.setFont("Helvetica", 8)
        c.drawString(cx + r + 6, cy, label)


def sheet_floor_plan_existing(c, ctx: RenderContext) -> None:
    """
    Existing conditions.

    Carries a demolition wall legend because that is how real plan sets mark
    the existing/proposed distinction — they very rarely title a sheet "Floor
    Plan — Existing". Checked against `austin_addition_garage_apartment_plan_set`
    ("demolition floor plans", "existing wall", "to be demolished"),
    `garage_conv_southgate` ("(E) WALL"), and `austin_renovation_tree_ae_packet`
    ("demo plan"). A fixture that announced itself more clearly than a real
    drawing would tune the detector to something no customer will ever send.
    """
    y = heading(c, MARGIN, PAGE_H - 90, "EXISTING FLOOR PLAN / DEMOLITION PLAN", 18)
    y = text_block(
        c, MARGIN, y,
        [
            'Scale: 1/4" = 1\'-0"',
            f"Existing gross floor area {ctx.existing_gfa:,.0f} sq ft.",
            "Rooms labelled with square footages. Wall dimensions shown.",
            "Ceiling height 8'-0\" typical. Existing smoke and CO alarm locations shown.",
            "Existing plumbing fixture locations shown.",
        ],
        size=10, leading=14,
    )
    y -= 8
    y = heading(c, MARGIN, y, "WALL LEGEND", 12)
    text_block(
        c, MARGIN, y,
        [
            "————————   EXISTING WALL TO REMAIN",
            "- - - - -   EXISTING WALL TO BE DEMOLISHED",
            "▓▓▓▓▓▓▓▓   NEW CONSTRUCTION (see A2.1)",
            "",
            "Walls to be removed are indicated dashed. All demolition is",
            "non-structural unless noted; see S2.0 for temporary shoring.",
        ],
        size=10, leading=14,
    )
    _draw_plan_grid(c, MARGIN + 60, 260, 900, 560, "EXISTING")


def sheet_floor_plan_proposed(c, ctx: RenderContext) -> None:
    y = heading(c, MARGIN, PAGE_H - 90, "FLOOR PLAN — PROPOSED", 18)
    text_block(
        c, MARGIN, y,
        [
            'Scale: 1/4" = 1\'-0"',
            f"Proposed total gross floor area {ctx.total_gfa:,.0f} sq ft "
            f"({ctx.added_gfa:,.0f} sq ft added).",
            "New primary bedroom 214 sq ft. New primary bathroom 96 sq ft.",
            "Door and window sizes per schedule. Ceiling height 9'-0\" in addition.",
            "Smoke alarms in each sleeping room and outside each sleeping area.",
            "Carbon monoxide alarm outside each sleeping area.",
            "Handrail and guardrail locations shown where applicable.",
        ],
        size=10, leading=14,
    )
    _draw_plan_grid(c, MARGIN + 60, 300, 900, 620, "PROPOSED")


def _draw_plan_grid(c, x, y, w, h, label):
    c.setLineWidth(1.4)
    c.rect(x, y, w, h)
    c.setLineWidth(0.8)
    c.line(x + w * 0.45, y, x + w * 0.45, y + h)
    c.line(x + w * 0.45, y + h * 0.55, x + w, y + h * 0.55)
    c.line(x, y + h * 0.35, x + w * 0.45, y + h * 0.35)
    c.setFont("Helvetica", 9)
    c.drawString(x + 20, y + h - 24, f"{label} — LIVING 268 SF")
    c.drawString(x + w * 0.45 + 20, y + h - 24, "PRIMARY BEDROOM 214 SF")
    c.drawString(x + w * 0.45 + 20, y + h * 0.30, "PRIMARY BATH 96 SF")
    c.drawString(x + 20, y + h * 0.18, "KITCHEN 182 SF")


def sheet_elevations(c, ctx: RenderContext) -> None:
    y = heading(c, MARGIN, PAGE_H - 90, "EXTERIOR ELEVATIONS", 18)
    lines = [
        'Scale: 1/4" = 1\'-0"',
        "All affected elevations shown with existing and proposed grade.",
        "Overall height 18'-4\" above average natural grade.",
        "Finish materials: fiber cement lap siding, composition shingle roof.",
    ]
    # The tent envelope is a Subchapter F construct, so it belongs on the
    # elevations of a single-unit project and nowhere else. Drawing it on a
    # two-unit HOME packet would be the same wrong claim the zoning sheet is
    # careful not to make.
    if ctx.subchapter_f:
        lines += [
            "Subchapter F tent envelope indicated, beginning 15'-0\" above grade",
            "at the side setback line and sloping inward at 45 degrees.",
        ]
    else:
        lines += [
            "Height measured to average natural grade per LDC 25-1-21.",
            "No tent envelope applies — this is a multi-unit HOME project.",
        ]
    text_block(c, MARGIN, y, lines, size=10, leading=14)
    for i, (label, oy) in enumerate((("NORTH (FRONT)", 620), ("SOUTH (REAR)", 320))):
        c.setLineWidth(1.2)
        c.rect(MARGIN + 60, oy, 880, 210)
        c.line(MARGIN + 60, oy + 150, MARGIN + 60 + 440, oy + 210)
        c.line(MARGIN + 60 + 440, oy + 210, MARGIN + 60 + 880, oy + 150)
        c.setFont("Helvetica", 9)
        c.drawString(MARGIN + 66, oy - 14, label)
        c.drawString(MARGIN + 66, oy + 190, "T.O. PLATE 9'-0\"")


def sheet_foundation(c, ctx: RenderContext) -> None:
    y = heading(c, MARGIN, PAGE_H - 90, "FOUNDATION PLAN AND DETAILS", 18)
    text_block(
        c, MARGIN, y,
        [
            'Scale: 1/4" = 1\'-0"',
            "Post-tensioned slab on grade for the addition, 4\" nominal thickness.",
            "Perimeter grade beams 12\" x 24\" with (2) #5 continuous top and bottom.",
            "Connection between new and existing foundation: 5/8\" dia. epoxy dowels",
            "at 16\" o.c., 6\" embedment into existing beam, per Detail 3/S1.0.",
            "Design bearing pressure 1,500 psf. Soil report by Terracon, 2025-09-18.",
            "Sealed by Texas licensed professional engineer.",
        ],
        size=10, leading=14,
    )
    _draw_plan_grid(c, MARGIN + 60, 300, 900, 560, "FOUNDATION")


def sheet_framing(c, ctx: RenderContext) -> None:
    """
    Framing and lateral design.

    `seismic_lateral_not_wind` renders a California seismic package instead —
    shear walls, holdowns, a seismic design category. It is competent
    engineering for the wrong hazard: Austin's governing lateral load case is
    WIND, and a seismic schedule demonstrates nothing here.
    """
    y = heading(c, MARGIN, PAGE_H - 90, "FRAMING PLAN AND LATERAL DESIGN", 18)
    if ctx.alt("seismic_lateral_not_wind"):
        lines = [
            'Scale: 1/4" = 1\'-0"',
            "Roof framing 2x8 rafters at 16\" o.c. Floor framing 2x10 at 16\" o.c.",
            "LATERAL DESIGN — SEISMIC",
            "Seismic Design Category D2. Site Class D.",
            "Shear wall schedule: SW1 15/32\" APA rated sheathing, 8d at 4\" o.c. edges.",
            "Holdown schedule: Simpson HDU5-SDS2.5 at each shear wall end post,",
            "5/8\" dia. anchor bolt with 12\" embedment.",
            "Seismic base shear V = 0.183W.",
        ]
    else:
        lines = [
            'Scale: 1/4" = 1\'-0"',
            "Roof framing 2x8 rafters at 16\" o.c. Floor framing 2x10 at 16\" o.c.",
            "LATERAL DESIGN — WIND",
            "Ultimate design wind speed 115 mph, Exposure B, Risk Category II.",
            "Wind bracing per 2024 IRC Section R602.10 as amended by City Code 25-12.",
            "Braced wall lines shown on plan. Method CS-WSP continuous sheathing.",
            "Braced wall panel schedule: minimum 48\" panels at each braced wall line,",
            "7/16\" OSB one side, 8d common at 6\" o.c. edges and 12\" o.c. field.",
            "Hold-downs at braced wall panel ends per Detail 5/S2.0.",
        ]
    y = text_block(c, MARGIN, y, lines, size=10, leading=14)
    _draw_plan_grid(c, MARGIN + 60, 280, 900, 540, "FRAMING")


def sheet_energy(c, ctx: RenderContext) -> None:
    """
    Energy compliance.

    `cf1r_instead_of_iecc` renders a California Title 24 CF1R. Austin has no
    Title 24 path at all, so a CF1R is a tell that the plan set was drawn for
    the wrong jurisdiction — not merely an incomplete energy submittal.
    """
    if ctx.alt("cf1r_instead_of_iecc"):
        y = heading(c, MARGIN, PAGE_H - 90,
                    "CF1R-ALT CERTIFICATE OF COMPLIANCE — TITLE 24 PART 6", 17)
        y = text_block(
            c, MARGIN, y,
            [
                "California Energy Commission — Residential Alterations",
                "Compliance path: Prescriptive, 2022 Building Energy Efficiency Standards",
                "Climate Zone 4. Registered with an approved HERS provider data registry.",
                "HERS field verification required for duct leakage.",
            ],
            size=10, leading=14,
        )
        rows = [
            ["ASSEMBLY", "REQUIRED", "PROPOSED"],
            ["Ceiling insulation", "R-38", "R-38 blown fiberglass"],
            ["Wall insulation", "R-15", "R-15 batt"],
            ["Fenestration U-factor", "0.32 max", "0.30"],
            ["Fenestration SHGC", "0.25 max", "0.23"],
        ]
    else:
        y = heading(c, MARGIN, PAGE_H - 90,
                    "ENERGY COMPLIANCE — 2024 IECC", 18)
        y = text_block(
            c, MARGIN, y,
            [
                "2024 International Energy Conservation Code as adopted by City Code Ch. 25-12.",
                "Climate Zone 2A. Compliance path: prescriptive, IECC Table R402.1.2.",
                "Additions comply as separate conditioned space.",
            ],
            size=10, leading=14,
        )
        rows = [
            ["ASSEMBLY", "REQUIRED", "PROPOSED"],
            ["Ceiling R-value", "R-38", "R-38 blown fiberglass"],
            ["Wood frame wall R-value", "R-13 + R-5ci", "R-13 batt + R-5 c.i."],
            ["Slab perimeter", "R-0", "R-0"],
            ["Fenestration U-factor", "0.40 max", "0.30"],
            ["Fenestration SHGC", "0.25 max", "0.23"],
            ["Duct insulation", "R-8 supply", "R-8"],
        ]
    y = table(c, MARGIN, y, [280, 220, 300], rows, row_h=19, size=9.5)

    y -= 12
    if not ctx.alt("cf1r_instead_of_iecc"):
        text_block(
            c, MARGIN, y,
            [
                "Air sealing per IECC R402.4. Blower door test at or below 5.0 ACH50.",
                "Duct testing per IECC R403.3.5. Total leakage at or below 4 CFM25 per 100 sq ft.",
                "Mandatory high-efficacy lighting per IECC R404.1.",
            ],
            size=10, leading=14,
        )


def sheet_austin_energy(c, ctx: RenderContext) -> None:
    y = heading(c, MARGIN, PAGE_H - 90,
                "AUSTIN ENERGY SERVICE PLANNING APPLICATION", 18)
    y = text_block(
        c, MARGIN, y,
        [
            "Building Service Planning Application (BSPA) — required where a structure is",
            "added or a structure's exterior is modified.",
            "Electric Service Planning Application (ESPA) — required for every address",
            "that will have a meter.",
        ],
        size=10, leading=14,
    )
    y -= 12
    rows = [
        ["FIELD", "VALUE"],
        ["BSPA reference", "BSPA-2026-04471"],
        ["ESPA reference", "ESPA-2026-09930"],
        ["Service address", ctx.address],
        ["Existing service", "200A overhead, single phase 120/240V"],
        ["Proposed service", "200A overhead — no change"],
        ["Meter location", "Southeast exterior wall, unchanged"],
        ["Load calculation", "2023 NEC Article 220, attached"],
        ["Clearance to service drop", "Maintained per Austin Energy Design Criteria"],
    ]
    table(c, MARGIN, y, [260, 460], rows, row_h=19, size=9.5)


def sheet_historic(c, ctx: RenderContext) -> None:
    age = date.today().year - ctx.year_built
    y = heading(c, MARGIN, PAGE_H - 90, "HISTORIC REVIEW DOCUMENTATION", 18)
    text_block(
        c, MARGIN, y,
        [
            f"Existing structure constructed {ctx.year_built} — {age} years old.",
            "Austin routes applications to Historic Preservation review when the",
            "structure is 45 years or older, or when it lies in a historic district.",
            "",
            "Property is NOT within a locally designated historic district.",
            "Property is NOT individually designated as a historic landmark.",
            "No prior historic determination on file for this address.",
            "",
            "Proposed addition is at the rear and is not visible from the primary",
            "street frontage. Existing street-facing facade, roof form, and window",
            "openings are retained without alteration.",
            "Photographs of all four elevations attached to the AB+C submittal.",
        ],
        size=10, leading=14,
    )


def sheet_floodplain(c, ctx: RenderContext) -> None:
    y = heading(c, MARGIN, PAGE_H - 90,
                "FLOODPLAIN AND EROSION HAZARD ZONE DOCUMENTATION", 17)
    text_block(
        c, MARGIN, y,
        [
            "FEMA FIRM panel 48453C0465K, effective 2019-01-22.",
            "Property lies in Zone X — outside the 0.2% annual chance floodplain.",
            "Property is not within 100 feet of the 100-year floodplain boundary.",
            "",
            "Erosion Hazard Zone: nearest creek or stream centerline is Shoal Creek,",
            "approximately 1,340 feet east. Property is outside the 100-foot Erosion",
            "Hazard Zone buffer.",
            "",
            "No development is proposed within a Critical Water Quality Zone or",
            "Water Quality Transition Zone.",
        ],
        size=10, leading=14,
    )


def sheet_egress(c, ctx: RenderContext) -> None:
    y = heading(c, MARGIN, PAGE_H - 90, "EGRESS WINDOW SCHEDULE", 18)
    y = text_block(
        c, MARGIN, y,
        [
            "Emergency escape and rescue openings for new sleeping rooms,",
            "per 2024 IRC Section R310 as amended.",
        ],
        size=10, leading=14,
    )
    y -= 10
    rows = [
        ["MARK", "ROOM", "UNIT SIZE", "NET CLEAR OPENING",
         "CLEAR HT.", "CLEAR WD.", "SILL A.F.F."],
        ["W-1", "Primary bedroom", "3'-0\" x 5'-0\"", "5.9 sq ft",
         '35"', '32"', '28"'],
        ["W-2", "Primary bedroom", "3'-0\" x 5'-0\"", "5.9 sq ft",
         '35"', '32"', '28"'],
    ]
    y = table(c, MARGIN, y, [70, 220, 170, 200, 120, 120, 130], rows,
              row_h=19, size=9.5)
    y -= 12
    text_block(
        c, MARGIN, y,
        [
            "Minimum net clear opening area 5.7 sq ft for openings above grade.",
            "Minimum net clear opening height 24 inches, width 20 inches.",
            "Maximum sill height 44 inches above the finished floor.",
        ],
        size=10, leading=14,
    )


def sheet_mep(c, ctx: RenderContext) -> None:
    y = heading(c, MARGIN, PAGE_H - 90,
                "ELECTRICAL, PLUMBING AND MECHANICAL PLANS", 18)
    y = text_block(
        c, MARGIN, y,
        [
            "Electrical per 2023 NEC. Plumbing per 2024 UPC. Mechanical per 2024 UMC.",
            "Trade permits declared on the application under Trade Permits Required.",
        ],
        size=10, leading=14,
    )
    y -= 10
    rows = [
        ["PANEL SCHEDULE", "", "", ""],
        ["Existing service", "200A", "Calculated load", "148A"],
        ["New circuits", "6", "Added load", "22A"],
        ["AFCI protection", "All 120V outlets", "GFCI", "Bath, kitchen, exterior"],
    ]
    y = table(c, MARGIN, y, [220, 180, 220, 200], rows, row_h=19, size=9.5)
    y -= 14
    text_block(
        c, MARGIN, y,
        [
            "Plumbing: new primary bath — 1 water closet, 1 lavatory, 1 shower.",
            "DWV layout shown. 3\" waste to existing 4\" building drain.",
            "Water heater unchanged. Fixture units within existing service capacity.",
            "Mechanical: extend existing system, 1.5 ton addition. Manual J attached.",
            "Combustion air and clearances per manufacturer listing.",
        ],
        size=10, leading=14,
    )


def sheet_structural_calcs(c, ctx: RenderContext) -> None:
    y = heading(c, MARGIN, PAGE_H - 90, "STRUCTURAL CALCULATIONS", 18)
    text_block(
        c, MARGIN, y,
        [
            "Sealed by a Texas licensed professional engineer.",
            "Design loads: roof live 20 psf, floor live 40 psf, dead 15 psf.",
            "Ultimate design wind speed 115 mph, Exposure B, Risk Category II.",
            "Ridge beam RB-1: 3-1/2\" x 11-7/8\" LVL, span 14'-2\", DL+LL = 1,840 lb.",
            "Header H-1 over 6'-0\" opening: (2) 2x10 No. 2 SYP, bearing 3\" min.",
            "Foundation connection to existing per Detail 3/S1.0.",
            "",
            "Austin accepts a Structural Verification Report as an alternative to",
            "full structural drawings on qualifying projects. This project submits",
            "sealed calculations rather than a Structural Verification Report.",
        ],
        size=10, leading=14,
    )


# Sheet table: (sheet number, title, scale, renderer, gating slot id).
# A None slot id means the sheet is always drawn.
SHEETS: tuple[tuple[str, str, str, Callable, Optional[str]], ...] = (
    ("A0.0", "Cover Sheet & Drawing Index", "NTS", sheet_cover, None),
    ("A0.1", "Permit Application Data", "NTS", sheet_application, "permit_application"),
    ("A0.2", "Zoning Tabulations", "NTS", sheet_zoning_tabulations, "zoning_tabulations"),
    ("A1.0", "Plot / Site Plan", '1"=20\'', sheet_site_plan, "site_plot_plan"),
    ("A1.1", "Tree Survey & Protection Plan", '1"=20\'', sheet_tree_survey,
     "tree_survey_protection"),
    ("A2.0", "Floor Plan — Existing Conditions", '1/4"=1\'',
     sheet_floor_plan_existing, "floor_plan_existing_conditions"),
    ("A2.1", "Floor Plan — Proposed", '1/4"=1\'',
     sheet_floor_plan_proposed, "floor_plan_proposed"),
    ("A2.2", "Egress Window Schedule", "NTS", sheet_egress, "egress_window_schedule"),
    ("A3.0", "Exterior Elevations", '1/4"=1\'', sheet_elevations, "exterior_elevations"),
    ("S1.0", "Foundation Plan & Details", '1/4"=1\'', sheet_foundation, "foundation_plan"),
    ("S2.0", "Framing Plan & Lateral Design", '1/4"=1\'', sheet_framing,
     "framing_wind_bracing"),
    ("S3.0", "Structural Calculations", "NTS", sheet_structural_calcs,
     "structural_calculations"),
    ("M1.0", "Electrical / Plumbing / Mechanical", '1/4"=1\'', sheet_mep, "mep_plans"),
    ("T1.0", "Energy Compliance", "NTS", sheet_energy, "energy_compliance_iecc"),
    ("AE1.0", "Austin Energy Service Planning", "NTS", sheet_austin_energy,
     "austin_energy_service_application"),
    ("H1.0", "Historic Review Documentation", "NTS", sheet_historic,
     "historic_review_documentation"),
    ("C1.0", "Floodplain / Erosion Hazard Zone", "NTS", sheet_floodplain,
     "floodplain_erosion_documentation"),
)


# ── Rendering ────────────────────────────────────────────────────────────────


def _slot_is_in_packet(slot: Optional[Slot]) -> bool:
    """A slot earns a sheet when it is required or unresolved, not when it's out."""
    if slot is None:
        return False
    return slot.applicability in (Applicability.REQUIRED, Applicability.UNRESOLVED)


def select_sheets(ctx: RenderContext) -> list[tuple]:
    """
    Decide which sheets this packet contains.

    A sheet is drawn when its gating slot is part of the project AND the
    manifest does not omit it. `proposed_floor_plan_only` is handled here rather
    than inside the floor-plan renderer because it drops one sheet of a pair
    that share a slot id — the existing-conditions plan — and the drawing index
    must not list a sheet that was never drawn.
    """
    by_id = {s.id: s for s in ctx.project.slots}
    sheets: list[tuple] = []
    for no, title, scale, draw, slot_id in SHEETS:
        if slot_id is None:
            sheets.append((no, title, scale, draw, slot_id))
            continue
        if slot_id in ctx.omitted:
            continue
        if not _slot_is_in_packet(by_id.get(slot_id)):
            continue
        if ctx.alt("proposed_floor_plan_only") and draw is sheet_floor_plan_existing:
            continue
        sheets.append((no, title, scale, draw, slot_id))
    return sheets


def render_packet(
    project: PermitProject,
    manifest: DefectManifest,
    *,
    name: Optional[str] = None,
    out_dir: Optional[Path] = None,
) -> tuple[Path, Path]:
    """
    Render a project to `<out_dir>/<name>.pdf` and its answer key beside it.

    Returns `(pdf_path, truth_path)`. The truth sidecar is written in the same
    breath as the PDF and never afterwards — deriving ground truth from a
    grading run, or editing it once results are in, voids the experiment.
    """
    out_dir = out_dir or DEFAULT_OUT_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    packet_name = name or f"austin_addition_{manifest.packet_id}"

    ctx = build_context(project, manifest)
    sheets = select_sheets(ctx)
    # The cover's drawing index reads this. Attached rather than passed because
    # every other sheet renderer takes exactly (canvas, ctx).
    ctx.project_sheets = sheets  # type: ignore[attr-defined]

    pdf_path = out_dir / f"{packet_name}.pdf"
    c = canvas.Canvas(str(pdf_path), pagesize=(PAGE_W, PAGE_H))
    c.setTitle(f"SYNTHETIC TEST FIXTURE — {ctx.project_title}")
    c.setAuthor("PermitPilot generated packet — not a real filing")
    c.setSubject(
        "Generated by app/builder/render.py for pipeline tuning. Not for submittal."
    )

    total = len(sheets)
    for i, (no, title, scale, draw, _slot) in enumerate(sheets, 1):
        watermark(c)
        border(c)
        draw(c, ctx)
        title_block(c, ctx, no, title, scale, i, total)
        c.showPage()
    c.save()

    rendered_slots = sorted({s[4] for s in sheets if s[4]})
    in_packet = sorted(
        s.id for s in project.slots if _slot_is_in_packet(s)
    )
    truth = {
        "packet": packet_name,
        "synthetic": True,
        "generated_by": "app/builder/render.py",
        "jurisdiction": manifest.jurisdiction,
        "permit_type": manifest.permit_type,
        "address": ctx.address,
        "year_built": ctx.year_built,
        "unit_count": ctx.unit_count,
        "lot_area_sqft": ctx.lot_area,
        "total_gfa_sqft": ctx.total_gfa,
        "sheets": total,
        "sheet_numbers": [s[0] for s in sheets],
        # What the packet actually contains vs. what the project said it needs.
        # `absent` is the list the grader must reproduce.
        "slots_rendered": rendered_slots,
        "slots_absent": sorted(set(in_packet) - set(rendered_slots)),
        # Facts the renderer had to invent because the project never knew them.
        # A packet built mostly on defaults is still a valid fixture, but it is
        # not evidence about a real project, and the sidecar has to say so.
        "assumed_facts": list(ctx.assumed_keys),
        "alterations": sorted(ctx.alterations),
        "manifest": manifest.to_payload(),
    }
    truth_path = out_dir / f"{packet_name}.truth.json"
    truth_path.write_text(json.dumps(truth, indent=2) + "\n")

    return pdf_path, truth_path
