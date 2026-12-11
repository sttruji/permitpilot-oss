"""
The handoff file — what you send your engineer, designer, or arborist.

This is the separate artifact in the workflow: the builder assembles what it can
and produces one document listing everything it will not draft, who produces
each piece, and precisely what they need from you to quote and deliver it. You
send that file out, the work comes back, and you pull it into the packet.

**Deliberately letter portrait, not 24" x 36" landscape.** Every other PDF this
package emits is a plan sheet. This one must be impossible to mistake for one —
not by reading the watermark, but by its shape in a folder and its proportions
on screen. Format is the cheapest possible guard against a document being filed
as something it is not, and it costs nothing to spend.

What it deliberately does NOT contain: any drawing. A handoff document with
suggestive linework invites a designer to trace it, and a traced schematic
carries the builder's assumptions into a sheet that will be sealed. The drafts
that made it in are here as *data* — tables and stated values — because that is
what an outside party actually needs to work from.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Optional

from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.pdfgen import canvas

from .drafts import Draft, DraftStatus, HandoffItem, Producer, handoff_items
from .jurisdictions import intake_note as _intake_note
from .project import PermitProject, describe_assumption, _city_label, _type_label

PAGE_W, PAGE_H = letter          # 8.5" x 11" portrait — see module docstring
MARGIN = 54                      # 0.75"
LINE = 13.5

PRODUCER_LABEL: dict[Producer, str] = {
    Producer.ENGINEER: "Licensed engineer or architect — SEALED",
    Producer.SURVEYOR: "Licensed surveyor",
    Producer.ARBORIST: "Certified arborist / tree survey",
    Producer.DESIGNER: "Architect or residential designer",
    Producer.TRADE: "Licensed trade contractor",
    Producer.APPLICANT: "You (owner / applicant)",
    Producer.AUTHORITY: "City determination",
}


def _producer_label(project: PermitProject, producer: Producer) -> str:
    """Return the professional credential that applies where this project files."""
    if producer is not Producer.ENGINEER:
        return PRODUCER_LABEL.get(producer, producer.value)

    return {
        "austin": "Licensed engineer (Texas PE) — SEALED",
        "nyc": "New York State licensed PE or RA — SEALED",
        "san_jose": "California licensed engineer or architect — SEALED",
        "san_francisco": "California licensed engineer or architect — SEALED",
    }.get(project.jurisdiction, PRODUCER_LABEL[Producer.ENGINEER])

DEFAULT_OUT_DIR = (
    Path(__file__).resolve().parent.parent.parent / "data" / "handoffs"
)


class _Page:
    """A flowing text cursor with automatic page breaks."""

    def __init__(self, c: canvas.Canvas, title: str) -> None:
        self.c = c
        self.title = title
        self.y = 0.0
        self.page_no = 0
        self._new_page()

    def _new_page(self) -> None:
        if self.page_no:
            self.c.showPage()
        self.page_no += 1
        c = self.c
        c.setFillColor(colors.Color(0.93, 0.94, 0.97))
        c.rect(0, PAGE_H - 46, PAGE_W, 46, stroke=0, fill=1)
        c.setFillColor(colors.Color(0.25, 0.28, 0.35))
        c.setFont("Helvetica-Bold", 9)
        c.drawString(MARGIN, PAGE_H - 29, self.title.upper())
        c.drawRightString(PAGE_W - MARGIN, PAGE_H - 29, f"page {self.page_no}")
        c.setFillColor(colors.black)
        self.y = PAGE_H - 76

    def space(self, amount: float = LINE) -> None:
        self.y -= amount
        if self.y < MARGIN + 40:
            self._new_page()

    def need(self, amount: float) -> None:
        """Break to a new page if `amount` of vertical room is not left."""
        if self.y - amount < MARGIN + 40:
            self._new_page()

    def text(self, s: str, size: float = 9.5, bold: bool = False,
             indent: float = 0.0, colour=colors.black) -> None:
        self.c.setFont("Helvetica-Bold" if bold else "Helvetica", size)
        self.c.setFillColor(colour)
        for line in _wrap(s, int((PAGE_W - 2 * MARGIN - indent) / (size * 0.5))):
            self.need(LINE)
            self.c.drawString(MARGIN + indent, self.y, line)
            self.y -= LINE
        self.c.setFillColor(colors.black)

    def heading(self, s: str, size: float = 13) -> None:
        self.need(LINE * 3)
        self.space(6)
        self.c.setFont("Helvetica-Bold", size)
        self.c.drawString(MARGIN, self.y, s)
        self.y -= 6
        self.c.setLineWidth(0.8)
        self.c.line(MARGIN, self.y, PAGE_W - MARGIN, self.y)
        self.y -= LINE

    def bullet(self, s: str, size: float = 9.5) -> None:
        self.c.setFont("Helvetica", size)
        for i, line in enumerate(_wrap(s, 92)):
            self.need(LINE)
            self.c.drawString(MARGIN + 10, self.y, "•" if i == 0 else " ")
            self.c.drawString(MARGIN + 22, self.y, line)
            self.y -= LINE

    def table(self, header: list[str], rows: list[list[str]]) -> None:
        widths = _column_widths(header, rows)
        self.need(LINE * (len(rows) + 2))
        for r, row in enumerate(([header] + rows) if header else rows):
            self.need(LINE)
            x = MARGIN
            self.c.setFont("Helvetica-Bold" if (header and r == 0) else "Helvetica", 8.5)
            for w, cell in zip(widths, row):
                self.c.drawString(x, self.y, str(cell)[:int(w / 4.6)])
                x += w
            self.y -= LINE
        self.space(4)


def _wrap(s: str, width: int) -> list[str]:
    words, out, line = str(s).split(), [], ""
    for w in words:
        if len(line) + len(w) + 1 <= width:
            line = f"{line} {w}".strip()
        else:
            out.append(line)
            line = w
    if line or not out:
        out.append(line)
    return out


def _column_widths(header: list[str], rows: list[list[str]]) -> list[float]:
    n = max([len(header)] + [len(r) for r in rows]) if (header or rows) else 1
    usable = PAGE_W - 2 * MARGIN
    if n <= 1:
        return [usable]
    first = usable * 0.34
    rest = (usable - first) / (n - 1)
    return [first] + [rest] * (n - 1)


def render_handoff(
    project: PermitProject,
    drafts: Iterable[Draft] = (),
    *,
    out_dir: Optional[Path] = None,
    name: Optional[str] = None,
    assignments: Optional[dict] = None,
) -> Path:
    """
    Render the handoff document.

    `drafts` are included as DATA — the values an outside party will design
    against — never as drawings. See the module docstring for why.
    """
    out_dir = out_dir or DEFAULT_OUT_DIR
    out_dir.mkdir(parents=True, exist_ok=True)
    address = str(project.facts.get("address", "address not stated"))
    filename = name or f"handoff_{project.id}"
    path = out_dir / f"{filename}.pdf"

    c = canvas.Canvas(str(path), pagesize=letter)
    c.setTitle(f"Permit packet handoff — {address}")
    c.setAuthor("PermitPilot builder — coordination document, not a permit set")
    c.setSubject(
        "What this project still needs and who produces it. Not a submittal."
    )
    page = _Page(c, f"Permit packet handoff — {address}")

    # ── What this is, stated before anything else ────────────────────────────
    page.text("PERMIT PACKET HANDOFF", size=17, bold=True)
    page.space(2)
    page.text(address, size=11, bold=True)
    # Was literally "Austin, TX · R- 434 Addition & Alterations" on every
    # handoff in every city — a New York applicant sent their engineer a
    # document headed with a Texas form number.
    page.text(f"{_city_label(project.jurisdiction)}  ·  "
              f"{_type_label(project.jurisdiction, project.permit_type) or project.permit_type}",
              size=9.5, colour=colors.Color(0.35, 0.35, 0.4))
    page.space(8)

    c.setFillColor(colors.Color(1.0, 0.97, 0.90))
    c.rect(MARGIN, page.y - 52, PAGE_W - 2 * MARGIN, 58, stroke=0, fill=1)
    c.setFillColor(colors.black)
    page.space(2)
    page.text("This is not a permit set and nothing in it may be submitted.",
              size=9.5, bold=True, indent=8)
    page.text(
        "It lists what this project still needs, who is qualified to produce "
        "each item, and what they need from you. Drawings and sealed documents "
        "are produced by the professionals named below — not by this tool.",
        size=9, indent=8,
    )
    page.space(10)

    # ── Project data the outside party designs against ───────────────────────
    page.heading("Project data")
    facts = project.facts
    rows: list[list[str]] = []
    for key, label in (
        ("lot_area_sqft", "Lot area"),
        ("existing_gfa_sqft", "Existing gross floor area"),
        ("added_gfa_sqft", "Proposed added floor area"),
        ("building_footprint_sqft", "Building footprint (after)"),
        ("impervious_area_sqft", "Impervious cover (after)"),
        ("unit_count", "Dwelling units on lot (after)"),
        ("year_built", "Year existing structure built"),
    ):
        fact = facts.fact(key)
        if fact is None:
            rows.append([label, "not stated", "—"])
            continue
        value = fact.value
        # Units matter here. A bare "7,405" in a column headed "Value" next to
        # "Lot area" is readable, but the same column also carries unit counts
        # and years — so the reader has to infer which is which, and a designer
        # reading 620 as square metres is not a hypothetical mistake.
        shown = f"{float(value):,.0f} sq ft" if key.endswith("_sqft") else str(value)
        rows.append([label, shown, "stated" if fact.is_trusted else fact.source])
    page.table(["Item", "Value", "Source"], rows)

    unconfirmed = facts.untrusted()
    if unconfirmed:
        page.text(
            "Values marked assumed or derived were not measured. Confirm them "
            "before designing against them.",
            size=8.5, colour=colors.Color(0.6, 0.35, 0.0),
        )
        page.space(4)

    # ── Reviews this project triggers ────────────────────────────────────────
    triggers = project.triggers()
    fired = [t for t in triggers if t.is_triggered]
    unknown = [t for t in triggers if t.is_unknown]
    page.heading("Reviews this project triggers")
    page.text(
        f"{_city_label(project.jurisdiction)} runs up to {len(triggers)} "
        f"parallel reviews on one residential application. "
        f"{len(fired)} {'is' if len(fired) == 1 else 'are'} triggered here"
        + (
            f"; {len(unknown)} {'is' if len(unknown) == 1 else 'are'} still "
            f"undetermined."
            if unknown
            else "."
        ),
        size=9,
    )
    page.space(3)
    for t in fired:
        page.bullet(f"{t.name} — {t.reason}")
    if unknown:
        page.space(4)
        page.text("Still undetermined:", size=9, bold=True)
        for t in unknown:
            page.bullet(f"{t.name} — {t.reason}")

    # ── The handoff list, grouped by who produces it ─────────────────────────
    items = handoff_items(project)
    page.heading("What is still needed, and who produces it")
    if not items:
        page.text("Nothing outstanding — every required item is accounted for.",
                  size=9.5)
    else:
        page.text(
            f"{len(items)} item{'' if len(items) == 1 else 's'}. Sealed work "
            f"is listed first because it has "
            "the longest lead time and other sheets depend on it.",
            size=9,
        )
        page.space(6)
        current: Optional[Producer] = None
        for item in items:
            if item.producer is not current:
                current = item.producer
                page.need(LINE * 4)
                page.space(4)
                page.text(_producer_label(project, current),
                          size=10, bold=True,
                          colour=colors.Color(0.15, 0.25, 0.5))
            page.need(LINE * 4)
            seal = "  [REQUIRES SEAL]" if item.requires_seal else ""
            page.text(f"{item.name}{seal}", size=9.5, bold=True, indent=10)
            # Who owns this sheet, when somebody does. The point of the handoff
            # is that work leaves the building; a list with no names on it makes
            # the reader guess which lines are theirs.
            assigned = (assignments or {}).get(item.slot_id, {}).get("assignee_email")
            if assigned:
                page.text(f"Assigned to {assigned}", size=8.8, indent=10,
                          colour=colors.Color(0.15, 0.35, 0.15))
            page.text(item.rationale, size=8.8, indent=10,
                      colour=colors.Color(0.3, 0.3, 0.35))
            if item.needs_from_you:
                page.text("They will need from you:", size=8.5, indent=10,
                          colour=colors.Color(0.3, 0.3, 0.35))
                for need in item.needs_from_you:
                    page.bullet(need, size=8.5)
            page.space(3)

    # ── Drafts, as data only ─────────────────────────────────────────────────
    draft_list = [d for d in drafts]
    if draft_list:
        page.heading("Data already assembled")
        page.text(
            "Produced by the builder from the values above. Every one is a "
            "proposal — check it before it goes anywhere near a submittal.",
            size=9,
        )
        page.space(4)
        for d in draft_list:
            page.need(LINE * 5)
            status = {
                DraftStatus.ACCEPTED: f"accepted by {d.accepted_by}",
                DraftStatus.REJECTED: "rejected",
                DraftStatus.PROPOSED: "PROPOSED — not yet reviewed",
            }[d.status]
            page.space(4)
            page.text(f"{d.title}  ({status})", size=9.5, bold=True)
            if d.schematic_only:
                page.text("SCHEMATIC ONLY — not to scale, not a survey, do not "
                          "trace or dimension from this.",
                          size=8.5, bold=True,
                          colour=colors.Color(0.7, 0.25, 0.0))
            for block in d.blocks:
                if block.get("type") == "table":
                    page.table(block.get("header", []), block.get("rows", []))
                elif block.get("type") == "notes":
                    for line in block.get("lines", []):
                        page.bullet(line, size=8.5)
            if d.assumptions:
                # Was "Built on values nobody stated:" over raw keys and raw
                # Nones — internal phrasing in a document the applicant sends
                # to their engineer.
                page.text("Assumed, not stated — confirm before filing:",
                          size=8.5, bold=True,
                          colour=colors.Color(0.6, 0.35, 0.0))
                for key, value in d.assumptions:
                    page.bullet(describe_assumption(key, value), size=8.5)
            if d.verify_before_submitting:
                page.text("Verify before submitting:", size=8.5, bold=True)
                for line in d.verify_before_submitting:
                    page.bullet(line, size=8.5)

    # ── Footer ───────────────────────────────────────────────────────────────
    page.space(10)
    page.text(
        f"Generated {datetime.now(timezone.utc).date().isoformat()} by "
        f"PermitPilot."
        + (f" {_intake_note(project.jurisdiction)}" if _intake_note(project.jurisdiction) else ""),
        size=8, colour=colors.Color(0.45, 0.45, 0.5),
    )

    c.showPage()
    c.save()
    return path
