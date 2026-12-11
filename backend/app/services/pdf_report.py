"""
PDF report generator for PermitPilot.

Generates a professional Letter-size PDF from a completed report dict using fpdf2.
No external fonts required — uses the built-in Helvetica family.
"""

from __future__ import annotations

from typing import Any

from fpdf import FPDF

# ── Constants ─────────────────────────────────────────────────────────────────

PAGE_W = 215.9   # Letter width  in mm  (8.5 in)
PAGE_H = 279.4   # Letter height in mm (11.0 in)
MARGIN = 19.05   # 0.75 in in mm
CONTENT_W = PAGE_W - 2 * MARGIN

# Brand blue
BLUE = (37, 99, 235)
DARK = (17, 24, 39)
GRAY = (107, 114, 128)
LIGHT_GRAY = (156, 163, 175)
RED = (220, 38, 38)
ORANGE = (234, 88, 12)
AMBER = (217, 119, 6)
GREEN = (22, 163, 74)
BORDER_GRAY = (229, 231, 235)


# ── Safety helper ─────────────────────────────────────────────────────────────

def _safe(text: str) -> str:
    """Replace any non-Latin-1 characters so fpdf2 doesn't raise."""
    if not isinstance(text, str):
        text = str(text) if text is not None else ""
    return text.encode("latin-1", errors="replace").decode("latin-1")


def _fmt_date(ts: str) -> str:
    """Return first 10 chars of an ISO timestamp (YYYY-MM-DD)."""
    if not ts:
        return ""
    return _safe(ts[:10])


def _truncate(text: str, max_chars: int) -> str:
    text = _safe(text)
    if len(text) <= max_chars:
        return text
    return text[: max_chars - 1] + "…".encode("latin-1", errors="replace").decode("latin-1")


# ── PDF class ─────────────────────────────────────────────────────────────────

class PermitPilotPDF(FPDF):
    """FPDF subclass with custom header/footer."""

    def __init__(self, disclaimer: str = "") -> None:
        super().__init__(orientation="P", unit="mm", format="Letter")
        self._disclaimer = _truncate(disclaimer, 90)
        self.set_margins(MARGIN, MARGIN, MARGIN)
        self.set_auto_page_break(auto=True, margin=MARGIN + 6)

    # ------------------------------------------------------------------
    # Header
    # ------------------------------------------------------------------
    def header(self) -> None:
        self.set_font("Helvetica", "B", 9)
        self.set_text_color(*BLUE)
        self.cell(0, 5, "PermitPilot", ln=False)

        self.set_font("Helvetica", "", 8)
        self.set_text_color(*GRAY)
        self.cell(0, 5, "Confidential", align="R", ln=True)

        # thin separator
        self.set_draw_color(*LIGHT_GRAY)
        self.set_line_width(0.2)
        self.line(MARGIN, self.get_y() + 1, PAGE_W - MARGIN, self.get_y() + 1)
        self.ln(4)

    # ------------------------------------------------------------------
    # Footer
    # ------------------------------------------------------------------
    def footer(self) -> None:
        self.set_y(-MARGIN + 2)
        self.set_draw_color(*LIGHT_GRAY)
        self.set_line_width(0.2)
        self.line(MARGIN, self.get_y(), PAGE_W - MARGIN, self.get_y())
        self.ln(1.5)

        self.set_font("Helvetica", "", 7)
        self.set_text_color(*LIGHT_GRAY)
        self.cell(CONTENT_W * 0.75, 4, self._disclaimer, ln=False)
        self.cell(CONTENT_W * 0.25, 4, f"Page {self.page_no()}", align="R", ln=True)


# ── Drawing helpers ───────────────────────────────────────────────────────────

def _section_header(pdf: FPDF, title: str) -> None:
    """Uppercase blue section title with thin rule beneath."""
    pdf.set_font("Helvetica", "B", 9)
    pdf.set_text_color(*BLUE)
    pdf.cell(0, 5, _safe(title.upper()), ln=True)

    pdf.set_draw_color(*BLUE)
    pdf.set_line_width(0.3)
    pdf.line(MARGIN, pdf.get_y(), PAGE_W - MARGIN, pdf.get_y())
    pdf.ln(3)

    # reset to dark text
    pdf.set_text_color(*DARK)


def _severity_color(severity: str) -> tuple[int, int, int]:
    s = (severity or "").lower()
    if s == "critical":
        return RED
    if s == "high":
        return ORANGE
    if s == "medium":
        return AMBER
    return GREEN


def _render_finding(pdf: FPDF, finding: dict[str, Any]) -> None:
    """Render a single finding: bold title + severity tag, description, evidence."""
    title = _safe(finding.get("title", "Untitled"))
    severity = _safe(finding.get("severity", ""))
    description = _safe(finding.get("description", ""))
    evidence = _safe(finding.get("evidence", "") or "")

    # Title + severity
    pdf.set_font("Helvetica", "B", 9)
    pdf.set_text_color(*DARK)

    # Write title then severity inline
    title_w = CONTENT_W - 30
    pdf.cell(title_w, 5, title, ln=False)

    if severity:
        pdf.set_font("Helvetica", "B", 7)
        pdf.set_text_color(*_severity_color(severity))
        pdf.cell(30, 5, severity.upper(), align="R", ln=True)
    else:
        pdf.ln()

    # Description
    if description:
        pdf.set_font("Helvetica", "", 8.5)
        pdf.set_text_color(*GRAY)
        pdf.multi_cell(CONTENT_W, 4.5, description)

    # Evidence
    if evidence:
        pdf.set_font("Helvetica", "I", 7.5)
        pdf.set_text_color(*LIGHT_GRAY)
        pdf.multi_cell(CONTENT_W, 4, _truncate(evidence, 200))

    pdf.ln(2)


# ── Page 1 builders ───────────────────────────────────────────────────────────

def _build_page1(pdf: PermitPilotPDF, report: dict[str, Any]) -> None:
    pdf.add_page()

    # --- Title block ---
    address = _safe(report.get("address") or "No address provided")
    permit_type = _safe(report.get("permit_type") or "")
    generated_at = _fmt_date(report.get("generated_at") or "")

    pdf.set_font("Helvetica", "B", 17)
    pdf.set_text_color(*DARK)
    pdf.multi_cell(CONTENT_W, 8, address)
    pdf.ln(1)

    subtitle_parts = []
    if permit_type:
        subtitle_parts.append(permit_type)
    if generated_at:
        subtitle_parts.append(generated_at)
    subtitle = " \xb7 ".join(subtitle_parts)  # middle dot is latin-1 0xB7

    pdf.set_font("Helvetica", "", 9)
    pdf.set_text_color(*GRAY)
    pdf.cell(0, 5, subtitle, ln=True)
    pdf.ln(5)

    # --- Score banner ---
    scores = report.get("scores") or {}
    score_breakdown = report.get("score_breakdown") or {}
    readiness_score = scores.get("readiness_score", 0) or 0
    readiness_label = _safe(scores.get("readiness_label") or "")
    correction_risk = _safe(scores.get("correction_risk") or "")
    confidence = _safe(scores.get("confidence") or "")
    blockers_count = score_breakdown.get("blockers_count", 0) or 0
    high_count = score_breakdown.get("high_count", 0) or 0

    banner_y = pdf.get_y()
    banner_h = 36

    pdf.set_draw_color(*BORDER_GRAY)
    pdf.set_line_width(0.4)
    pdf.rect(MARGIN, banner_y, CONTENT_W, banner_h)

    # Big score number
    pdf.set_xy(MARGIN + 4, banner_y + 4)
    pdf.set_font("Helvetica", "B", 28)
    pdf.set_text_color(*BLUE)
    pdf.cell(22, 12, str(readiness_score), ln=False)

    # Label under score
    pdf.set_xy(MARGIN + 4, banner_y + 16)
    pdf.set_font("Helvetica", "", 8)
    pdf.set_text_color(*GRAY)
    pdf.cell(22, 5, readiness_label, ln=False)

    # 2-col grid of stats (right side of banner)
    col_x1 = MARGIN + 32
    col_x2 = MARGIN + 32 + (CONTENT_W - 36) / 2
    row1_y = banner_y + 5
    row2_y = banner_y + 20

    stats = [
        ("Correction Risk", correction_risk, col_x1, row1_y),
        ("Confidence", confidence, col_x2, row1_y),
        ("Blockers", str(blockers_count), col_x1, row2_y),
        ("High Risk", str(high_count), col_x2, row2_y),
    ]
    col_w = (CONTENT_W - 36) / 2

    for label, value, cx, cy in stats:
        pdf.set_xy(cx, cy)
        pdf.set_font("Helvetica", "", 6.5)
        pdf.set_text_color(*LIGHT_GRAY)
        pdf.cell(col_w, 4, label.upper(), ln=True)

        pdf.set_xy(cx, cy + 4)
        pdf.set_font("Helvetica", "B", 9)
        pdf.set_text_color(*DARK)
        pdf.cell(col_w, 5, value, ln=False)

    pdf.set_y(banner_y + banner_h + 6)

    # --- Executive summary ---
    _section_header(pdf, "Executive Summary")
    exec_summary = _safe(report.get("executive_summary") or "")
    if exec_summary:
        pdf.set_font("Helvetica", "", 9)
        pdf.set_text_color(*DARK)
        pdf.multi_cell(CONTENT_W, 5, exec_summary)
    pdf.ln(4)

    # --- Score breakdown table ---
    deductions = score_breakdown.get("deductions") or []
    if deductions:
        _section_header(pdf, "Score Breakdown")

        # Table header
        pdf.set_font("Helvetica", "B", 7.5)
        pdf.set_text_color(*GRAY)
        col_finding = CONTENT_W * 0.55
        col_agent = CONTENT_W * 0.25
        col_ded = CONTENT_W * 0.20
        pdf.cell(col_finding, 5, "FINDING", ln=False)
        pdf.cell(col_agent, 5, "AGENT", ln=False)
        pdf.cell(col_ded, 5, "DEDUCTION", align="R", ln=True)

        pdf.set_draw_color(*BORDER_GRAY)
        pdf.set_line_width(0.2)
        pdf.line(MARGIN, pdf.get_y(), PAGE_W - MARGIN, pdf.get_y())
        pdf.ln(1.5)

        starting = score_breakdown.get("starting_score", 100)
        pdf.set_font("Helvetica", "", 7.5)
        pdf.set_text_color(*GRAY)
        pdf.cell(col_finding, 4.5, f"Starting score: {starting}", ln=True)
        pdf.ln(1)

        for ded in deductions:
            ftitle = _safe(ded.get("finding_title") or "")
            agent = _safe(ded.get("agent") or "")
            wded = ded.get("weighted_deduction", 0) or 0
            sev = (ded.get("severity") or "").lower()

            pdf.set_font("Helvetica", "", 8)
            pdf.set_text_color(*_severity_color(sev))

            # Truncate title if needed
            ftitle_short = _truncate(ftitle, 55)
            pdf.cell(col_finding, 4.5, ftitle_short, ln=False)

            pdf.set_text_color(*GRAY)
            pdf.set_font("Helvetica", "", 7.5)
            pdf.cell(col_agent, 4.5, _truncate(agent, 28), ln=False)

            pdf.set_font("Helvetica", "B", 8)
            pdf.set_text_color(*RED)
            pdf.cell(col_ded, 4.5, f"-{wded:.1f}", align="R", ln=True)

        # Final score row
        final = score_breakdown.get("final_score", readiness_score)
        pdf.ln(1.5)
        pdf.set_draw_color(*BORDER_GRAY)
        pdf.line(MARGIN, pdf.get_y(), PAGE_W - MARGIN, pdf.get_y())
        pdf.ln(1.5)
        pdf.set_font("Helvetica", "B", 9)
        pdf.set_text_color(*BLUE)
        pdf.cell(col_finding + col_agent, 5, "Final Score", ln=False)
        pdf.cell(col_ded, 5, str(final), align="R", ln=True)

    pdf.ln(3)


# ── Page 2+ builders ──────────────────────────────────────────────────────────

def _build_findings_sections(pdf: PermitPilotPDF, report: dict[str, Any]) -> None:
    """Render Submission Blockers, High Risk, and Medium Risk finding sections."""
    blockers = report.get("submission_blockers") or []
    high = report.get("high_risk_issues") or []
    medium = report.get("medium_risk_issues") or []

    if blockers:
        _section_header(pdf, f"Submission Blockers ({len(blockers)})")
        for f in blockers:
            _render_finding(pdf, f)
        pdf.ln(3)

    if high:
        _section_header(pdf, f"High Risk Issues ({len(high)})")
        for f in high:
            _render_finding(pdf, f)
        pdf.ln(3)

    if medium:
        _section_header(pdf, f"Medium Risk Issues ({len(medium)})")
        for f in medium:
            _render_finding(pdf, f)
        pdf.ln(3)


def _build_documents_section(pdf: PermitPilotPDF, report: dict[str, Any]) -> None:
    detected = report.get("detected_documents") or []
    missing = report.get("missing_documents") or []

    if not detected and not missing:
        return

    _section_header(pdf, "Documents")

    if detected:
        pdf.set_font("Helvetica", "B", 8.5)
        pdf.set_text_color(*DARK)
        pdf.cell(0, 5, f"Detected ({len(detected)})", ln=True)
        pdf.ln(1)
        for f in detected:
            _render_finding(pdf, f)

    if missing:
        pdf.set_font("Helvetica", "B", 8.5)
        pdf.set_text_color(*DARK)
        pdf.cell(0, 5, f"Missing ({len(missing)})", ln=True)
        pdf.ln(1)
        for f in missing:
            _render_finding(pdf, f)

    pdf.ln(3)


def _build_policy_section(pdf: PermitPilotPDF, report: dict[str, Any]) -> None:
    citations = report.get("policy_citations") or []
    if not citations:
        return

    _section_header(pdf, "Deep Scan — Policy Citations".encode("latin-1", errors="replace").decode("latin-1"))

    for c in citations:
        _render_finding(pdf, c)

    pdf.ln(3)


def _build_packet_section(pdf: PermitPilotPDF, report: dict[str, Any]) -> None:
    pkt = report.get("packet_summary") or {}
    if not pkt:
        return

    _section_header(pdf, "Packet Details")

    details = [
        ("Files Uploaded", str(pkt.get("files_uploaded", 0))),
        ("Total Pages", str(pkt.get("total_pages", 0))),
        ("OCR Pages", str(pkt.get("ocr_pages", 0))),
    ]

    sheet_types = pkt.get("sheet_types_found") or []
    forms = pkt.get("forms_detected") or []

    pdf.set_font("Helvetica", "", 8.5)
    pdf.set_text_color(*DARK)

    for label, value in details:
        pdf.set_font("Helvetica", "B", 8)
        pdf.set_text_color(*GRAY)
        pdf.cell(40, 5, _safe(label + ":"), ln=False)
        pdf.set_font("Helvetica", "", 8.5)
        pdf.set_text_color(*DARK)
        pdf.cell(0, 5, _safe(value), ln=True)

    if sheet_types:
        pdf.set_font("Helvetica", "B", 8)
        pdf.set_text_color(*GRAY)
        pdf.cell(40, 5, "Sheet Types:", ln=False)
        pdf.set_font("Helvetica", "", 8.5)
        pdf.set_text_color(*DARK)
        pdf.cell(0, 5, _safe(", ".join(str(s) for s in sheet_types)), ln=True)

    if forms:
        pdf.set_font("Helvetica", "B", 8)
        pdf.set_text_color(*GRAY)
        pdf.cell(40, 5, "Forms Detected:", ln=False)
        pdf.set_font("Helvetica", "", 8.5)
        pdf.set_text_color(*DARK)
        pdf.multi_cell(CONTENT_W - 40, 5, _safe(", ".join(str(f) for f in forms)))

    pdf.ln(3)


# ── Public API ────────────────────────────────────────────────────────────────

def generate_report_pdf(report: dict) -> bytes:
    """
    Generate a professional PDF from a completed PermitPilot report dict.

    Parameters
    ----------
    report:
        The report dict as returned by the report generation agent.

    Returns
    -------
    bytes
        Raw PDF bytes ready to stream to the client.
    """
    disclaimer = _safe(report.get("disclaimer") or "")
    pdf = PermitPilotPDF(disclaimer=disclaimer)
    pdf.set_title(_safe(f"PermitPilot Report — {report.get('address') or 'No address'}"))
    pdf.set_author("PermitPilot")

    # Page 1 — title, score banner, executive summary, score breakdown
    _build_page1(pdf, report)

    # Page 2+ — findings, documents, policy, packet details
    pdf.add_page()
    _build_findings_sections(pdf, report)
    _build_documents_section(pdf, report)
    _build_policy_section(pdf, report)
    _build_packet_section(pdf, report)

    return bytes(pdf.output())
