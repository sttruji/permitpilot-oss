"""
Render ACCEPTED drafts as real sheets, for a real packet.

Separate module from `render.py` on purpose, and the separation is the safety
property. `render.py` exists to manufacture *test fixtures*: it stamps every
page `SYNTHETIC TEST FIXTURE — NOT FOR SUBMITTAL`, and that watermark is load
bearing there. This file produces pages that go into somebody's actual permit
packet and into a paid scan, so it must not carry that mark — and the two must
not live side by side where a future caller can reach for the wrong one by
autocomplete. `test_sheets_never_watermarks` pins it.

Two rules, both about not laundering a machine's guess into a submittal:

  1. **Only ACCEPTED drafts render.** A proposal is something the builder wrote
     that nobody has looked at. It has no business in a packet or in a scan,
     and `render_accepted_drafts` silently skipping them would be worse than
     refusing — so it filters and reports what it filtered.

  2. **Every sheet carries its provenance.** "Prepared with PermitPilot ·
     accepted by <name> on <date>" in the title block. A reviewer looking at a
     computer-generated tabulation is entitled to know it was computer
     generated and who signed off. Hiding that would make the sheet look more
     authoritative than it is, which is the whole failure mode this package is
     built around avoiding.

What it deliberately does NOT reprint: the draft's `assumptions` list. Those
were shown at acceptance, which is when they could still change the decision.
Printing "lot area assumed" on the face of a submittal sheet invites a
correction on a number the applicant has already taken responsibility for —
and the unconfirmed-values panel still shows them in the builder.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Iterable, Optional

from reportlab.lib import colors
from reportlab.pdfgen import canvas

from .drafts import CAPABILITIES, Draft, DraftStatus
from .project import PermitProject

# Matches the plan-sheet geometry the rest of a packet uses, so these do not
# stand out as the odd pages in a set.
PAGE_W, PAGE_H = 36 * 72, 24 * 72
MARGIN = 40

DEFAULT_OUT_DIR = (
    Path(__file__).resolve().parent.parent.parent / "data" / "packets"
)

#: Sheet numbers for the draftable slots, so a rendered set is ordered the way
#: a reviewer expects rather than by dict iteration.
SHEET_NUMBERS: dict[str, str] = {
    "permit_application": "A0.1",
    "zoning_tabulations": "A0.2",
    "site_plot_plan": "A1.0",
    "egress_window_schedule": "A2.2",
    "energy_compliance_iecc": "T1.0",
}


def _border(c: canvas.Canvas) -> None:
    c.setStrokeColor(colors.black)
    c.setLineWidth(1.6)
    c.rect(MARGIN / 2, MARGIN / 2, PAGE_W - MARGIN, PAGE_H - MARGIN)


def _text(c, x, y, lines, size=10, leading=15, bold=False):
    for line in lines:
        c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        c.drawString(x, y, str(line))
        y -= leading
    return y


def _heading(c, x, y, text, size=16):
    c.setFont("Helvetica-Bold", size)
    c.drawString(x, y, text)
    c.setLineWidth(0.9)
    c.line(x, y - 6, x + c.stringWidth(text, "Helvetica-Bold", size), y - 6)
    return y - 26


def _table(c, x, y, header, rows, row_h=20, size=10):
    if not rows:
        return y
    widths = _widths(header, rows)
    for r, row in enumerate(([header] + rows) if header else rows):
        cx = x
        for w, cell in zip(widths, row):
            c.setLineWidth(0.6)
            c.rect(cx, y - row_h, w, row_h, stroke=1, fill=0)
            c.setFont("Helvetica-Bold" if (header and r == 0) else "Helvetica", size)
            c.drawString(cx + 5, y - row_h + 6, str(cell)[:70])
            cx += w
        y -= row_h
    return y - 10


def _widths(header, rows):
    n = max([len(header or [])] + [len(r) for r in rows]) or 1
    usable = (PAGE_W - 2 * MARGIN) * 0.62
    first = usable * 0.4
    return [first] + [(usable - first) / max(n - 1, 1)] * (n - 1)


def _title_block(c, project: PermitProject, draft: Draft, sheet_no: str,
                 index: int, total: int) -> None:
    w, h = 480, 150
    x, y = PAGE_W - MARGIN / 2 - w - 6, MARGIN / 2 + 6
    c.setFillColor(colors.white)
    c.setStrokeColor(colors.black)
    c.setLineWidth(1.1)
    c.rect(x, y, w, h, stroke=1, fill=1)
    c.setFillColor(colors.black)

    address = str(project.facts.get("address", "ADDRESS NOT STATED")).upper()
    ty = y + h - 18
    c.setFont("Helvetica-Bold", 11)
    c.drawString(x + 8, ty, address[:58])
    ty -= 14
    c.setFont("Helvetica", 9)
    c.drawString(x + 8, ty, "Austin, Travis County, TX")
    ty -= 12
    c.drawString(x + 8, ty, "Permit class: R- 434 Addition & Alterations")

    c.setLineWidth(0.7)
    c.line(x, y + 74, x + w, y + 74)

    # Provenance. A reviewer looking at a computer-generated tabulation is
    # entitled to know it was computer generated, and who took it on.
    c.setFont("Helvetica", 8.2)
    c.setFillColor(colors.Color(0.3, 0.3, 0.35))
    c.drawString(x + 8, y + 58, "Prepared with PermitPilot")
    when = draft.accepted_at.date().isoformat() if draft.accepted_at else date.today().isoformat()
    c.drawString(x + 8, y + 46, f"Accepted by {draft.accepted_by} on {when}")
    c.drawString(x + 8, y + 34,
                 "Applicant is responsible for verifying all values shown.")
    c.setFillColor(colors.black)

    c.setFont("Helvetica-Bold", 18)
    c.drawRightString(x + w - 10, y + 46, sheet_no)
    c.setFont("Helvetica", 8.6)
    c.drawRightString(x + w - 10, y + 30, f"Sheet {index} of {total}")


def _draw_draft(c, project: PermitProject, draft: Draft,
                sheet_no: str, index: int, total: int) -> None:
    _border(c)
    y = _heading(c, MARGIN, PAGE_H - 90, draft.title.replace(" — draft", "").upper(), 20)

    for block in draft.blocks:
        if block.get("type") == "table":
            y = _table(c, MARGIN, y, block.get("header", []), block.get("rows", []))
        elif block.get("type") == "notes":
            lines = [ln for ln in block.get("lines", []) if ln]
            if lines:
                y -= 6
                y = _text(c, MARGIN, y, lines, size=9.5, leading=14)
        y -= 8

    if draft.verify_before_submitting:
        y -= 10
        y = _heading(c, MARGIN, y, "NOTES", 12)
        _text(c, MARGIN, y,
              [f"— {n}" for n in draft.verify_before_submitting],
              size=9, leading=13)

    _title_block(c, project, draft, sheet_no, index, total)


def drafts_filename(project_id: str) -> str:
    """
    What the rendered draft set is called, in one place.

    The scanner has to be able to recognise its own product in a packet, and a
    naming convention spelled out at two call sites is a convention until
    somebody changes one of them.
    """
    return f"drafts_{project_id}.pdf"


def render_accepted_drafts(
    project: PermitProject,
    drafts: Iterable[Draft],
    *,
    out_dir: Optional[Path] = None,
    name: Optional[str] = None,
) -> tuple[Optional[Path], tuple[str, ...]]:
    """
    Render every accepted draft that is part of the SUBMITTAL to one PDF.

    Returns `(path, skipped_slot_ids)`. The path is None when nothing was
    accepted — an empty PDF in a packet is worse than no PDF, and a caller that
    got a path back for zero sheets would happily attach it.

    `skipped_slot_ids` names drafts that were proposed but never accepted, so
    the caller can say "3 drafts are waiting for your review" rather than
    silently shipping a thinner packet than the user thinks they have.

    **A draft that does not satisfy its requirement is not in the packet.**
    That is what `satisfies_requirement=False` means — a schematic site plan is
    a base to redline, a PW1 worksheet is data for a filing somebody else
    makes — and none of them is a sheet the applicant submits. Including them
    was worse than merely wrong: the rendered text NAMES the document it is a
    worksheet for, so the scanner's alias tier found "DOB NOW" and "Registered
    Design Professional" in our own sheets and reported both requirements
    Present, Critical, on a project where nobody had filed or sealed anything.
    Two of those hits were for slots we never drafted at all — the
    contamination was not limited to the worksheet's own requirement, which is
    why filtering here is the fix rather than a per-slot veto downstream.
    """
    accepted, skipped = [], []
    for d in drafts:
        if d.status is not DraftStatus.ACCEPTED:
            skipped.append(d)
            continue
        capability = CAPABILITIES.get(d.slot_id)
        if capability is not None and not capability.satisfies_requirement:
            continue
        accepted.append(d)
    if not accepted:
        return None, tuple(d.slot_id for d in skipped)

    accepted.sort(key=lambda d: SHEET_NUMBERS.get(d.slot_id, "Z9.9"))

    out_dir = out_dir or DEFAULT_OUT_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{name or f'drafts_{project.id}'}.pdf"

    c = canvas.Canvas(str(path), pagesize=(PAGE_W, PAGE_H))
    address = str(project.facts.get("address", "permit packet"))
    c.setTitle(f"Permit data sheets — {address}")
    c.setAuthor("Prepared with PermitPilot")
    for i, draft in enumerate(accepted, 1):
        _draw_draft(c, project, draft,
                    SHEET_NUMBERS.get(draft.slot_id, f"A{i}.0"),
                    i, len(accepted))
        c.showPage()
    c.save()
    return path, tuple(d.slot_id for d in skipped)
