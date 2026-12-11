#!/usr/bin/env python3
"""
check_packet.py — PermitPilot Phase 0 Internal CLI

Takes a San José ADU permit packet (directory of PDFs or single PDF)
and outputs a missing-document report.

Usage:
    python scripts/check_packet.py <path-to-packet-dir>
    python scripts/check_packet.py <single-file.pdf>
    python scripts/check_packet.py /path/to/packet --output-json results.json

Requirements:
    - ANTHROPIC_API_KEY in .env or environment
    - pip install -r scripts/requirements.txt
"""

import argparse
import json
import os
import sys
from pathlib import Path
from textwrap import indent

ROOT = Path(__file__).parent.parent

try:
    from dotenv import load_dotenv
    load_dotenv(ROOT / ".env")
except ImportError:
    pass

import yaml
from anthropic import Anthropic

CHECKLIST_FILE = ROOT / "data" / "checklists" / "adu_checklist.yaml"
MODEL = "claude-sonnet-4-6"
MAX_TEXT_PER_DOC = 3000   # chars of extracted text sent per document
MAX_PAGES_PER_DOC = 15    # page cap to keep prompt manageable


# ── PDF text extraction ───────────────────────────────────────────────────────

def extract_pdf_text(pdf_path: Path) -> str:
    try:
        from pypdf import PdfReader
        reader = PdfReader(str(pdf_path))
        pages: list[str] = []
        for i, page in enumerate(reader.pages[:MAX_PAGES_PER_DOC]):
            text = (page.extract_text() or "").strip()
            if text:
                pages.append(f"[p.{i + 1}] {text}")
        return "\n".join(pages)
    except Exception as exc:
        return f"[extraction failed: {exc}]"


# ── checklist ─────────────────────────────────────────────────────────────────

def load_checklist() -> list[dict]:
    if not CHECKLIST_FILE.exists():
        print(f"Checklist not found: {CHECKLIST_FILE}", file=sys.stderr)
        sys.exit(1)
    return yaml.safe_load(CHECKLIST_FILE.read_text())["documents"]


def checklist_for_prompt(checklist: list[dict]) -> str:
    lines: list[str] = []
    for item in checklist:
        req = item["required"]
        tag = "[REQUIRED]" if req == "always" else f"[CONDITIONAL: {item.get('condition', '')}]"
        aliases = ", ".join(item.get("aliases", [])[:4])
        lines.append(f"- id={item['id']} | {item['name']} {tag}")
        if aliases:
            lines.append(f"  known aliases: {aliases}")
    return "\n".join(lines)


# ── packet loading ────────────────────────────────────────────────────────────

def collect_pdfs(packet_path: Path) -> list[Path]:
    if packet_path.is_file():
        if packet_path.suffix.lower() == ".pdf":
            return [packet_path]
        print(f"Not a PDF: {packet_path}", file=sys.stderr)
        sys.exit(1)
    if packet_path.is_dir():
        pdfs = sorted(packet_path.glob("*.pdf")) + sorted(packet_path.glob("*.PDF"))
        return list(dict.fromkeys(pdfs))  # deduplicate, preserve order
    print(f"Path not found: {packet_path}", file=sys.stderr)
    sys.exit(1)


def build_inventory(pdfs: list[Path]) -> list[dict]:
    inventory: list[dict] = []
    for pdf in pdfs:
        text = extract_pdf_text(pdf)
        inventory.append({
            "filename": pdf.name,
            "text": text[:MAX_TEXT_PER_DOC],
            "truncated": len(text) > MAX_TEXT_PER_DOC,
        })
    return inventory


def inventory_for_prompt(inventory: list[dict]) -> str:
    parts: list[str] = []
    for doc in inventory:
        note = " [text truncated]" if doc["truncated"] else ""
        parts.append(f"=== FILE: {doc['filename']}{note} ===\n{doc['text']}")
    return "\n\n".join(parts)


# ── Claude classification ─────────────────────────────────────────────────────

SYSTEM_PROMPT = """\
You are a San José ADU permit packet reviewer. Your job is to examine \
extracted text from uploaded permit documents and determine which required \
checklist items are present, missing, or ambiguous.

Rules:
- Be practical: if text clearly matches a document type (even partially), mark it PRESENT.
- Mark AMBIGUOUS if you see hints of a document but can't confirm completeness.
- Mark MISSING only if there is no evidence at all in any document.
- Conditional items: mark MISSING only if text strongly suggests the condition applies \
(e.g., "JADU" → JADU deed restriction expected). Otherwise mark NOT_APPLICABLE.
- Always cite the filename and page when marking PRESENT or AMBIGUOUS.
- Respond ONLY with valid JSON — no prose before or after.\
"""

USER_PROMPT_TEMPLATE = """\
CHECKLIST ITEMS TO CHECK:
{checklist_items}

PACKET DOCUMENT INVENTORY:
{document_inventory}

Respond with this JSON structure:
{{
  "findings": [
    {{
      "checklist_id": "<id from checklist>",
      "checklist_name": "<name>",
      "status": "PRESENT | MISSING | AMBIGUOUS | NOT_APPLICABLE",
      "evidence": "<filename, page, and brief reason — or null>",
      "confidence": "high | medium | low"
    }}
  ],
  "packet_notes": "<1-3 sentences on overall packet quality or notable observations>"
}}
"""


def classify_with_claude(client: Anthropic, checklist: list[dict], inventory: list[dict]) -> dict:
    user_msg = USER_PROMPT_TEMPLATE.format(
        checklist_items=checklist_for_prompt(checklist),
        document_inventory=inventory_for_prompt(inventory),
    )

    message = client.messages.create(
        model=MODEL,
        max_tokens=2048,
        system=SYSTEM_PROMPT,
        messages=[{"role": "user", "content": user_msg}],
    )

    raw = message.content[0].text.strip()

    # extract JSON even if model prefixes prose
    start = raw.find("{")
    end = raw.rfind("}") + 1
    if start < 0 or end <= start:
        raise ValueError(f"No JSON found in response:\n{raw}")
    return json.loads(raw[start:end])


# ── output formatting ─────────────────────────────────────────────────────────

ICONS = {
    "PRESENT": "✓",
    "MISSING": "✗",
    "AMBIGUOUS": "?",
    "NOT_APPLICABLE": "—",
}

SEV_ORDER = {"critical": 0, "high": 1, "medium": 2}


def print_report(findings: list[dict], notes: str, checklist: list[dict], pdfs: list[Path]) -> None:
    c_map = {item["id"]: item for item in checklist}

    present = [f for f in findings if f["status"] == "PRESENT"]
    missing = [f for f in findings if f["status"] == "MISSING"]
    ambiguous = [f for f in findings if f["status"] == "AMBIGUOUS"]

    def is_required(f: dict) -> bool:
        return c_map.get(f["checklist_id"], {}).get("required") == "always"

    missing_required = sorted(
        [f for f in missing if is_required(f)],
        key=lambda f: SEV_ORDER.get(c_map.get(f["checklist_id"], {}).get("severity", "medium"), 99),
    )
    missing_conditional = [f for f in missing if not is_required(f)]

    print()
    print("=" * 62)
    print("  PERMITPILOT — ADU PACKET REVIEW  (Phase 0 Internal CLI)")
    print("=" * 62)
    print(f"  Packet: {pdfs[0].parent if len(pdfs) > 1 else pdfs[0]}")
    print(f"  Files : {', '.join(p.name for p in pdfs)}")
    print(f"  Model : {MODEL}")
    print("-" * 62)

    if present:
        print(f"\n✓ PRESENT ({len(present)})")
        for f in present:
            conf = f.get("confidence", "")
            ev = f.get("evidence") or ""
            print(f"  [{'  '+conf+'  ':^6}] {f['checklist_name']}")
            if ev:
                print(f"           → {ev}")

    if ambiguous:
        print(f"\n? AMBIGUOUS ({len(ambiguous)})")
        for f in ambiguous:
            ev = f.get("evidence") or ""
            print(f"  {f['checklist_name']}")
            if ev:
                print(f"    → {ev}")

    if missing_required:
        print(f"\n✗ MISSING — REQUIRED ({len(missing_required)})")
        for f in missing_required:
            sev = c_map.get(f["checklist_id"], {}).get("severity", "").upper()
            print(f"  [{sev:^8}] {f['checklist_name']}")

    if missing_conditional:
        print(f"\n~ MISSING — CONDITIONAL ({len(missing_conditional)})")
        for f in missing_conditional:
            cond = c_map.get(f["checklist_id"], {}).get("condition", "")
            print(f"  {f['checklist_name']}")
            if cond:
                print(f"    (applies if: {cond})")

    # readiness score
    req_findings = [f for f in findings if is_required(f)]
    if req_findings:
        n_present = sum(1 for f in req_findings if f["status"] == "PRESENT")
        ratio = n_present / len(req_findings)
        if ratio >= 0.9:
            level, bar = "HIGH  ", "█████"
        elif ratio >= 0.6:
            level, bar = "MEDIUM", "███░░"
        else:
            level, bar = "LOW   ", "█░░░░"
        score = int(ratio * 100)
        print(f"\n  Readiness: {level} {score}/100  {bar}")
        print(f"  ({n_present}/{len(req_findings)} required docs detected)")

    if notes:
        print(f"\n  Notes: {notes}")

    print()
    print("  DISCLAIMER: PermitPilot is an informational pre-submission tool.")
    print("  It does not replace review by the city, an architect, or engineer.")
    print("=" * 62)
    print()


# ── main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(
        description="PermitPilot Phase 0 — Check ADU permit packet for missing documents"
    )
    parser.add_argument("packet", help="Path to packet directory or a single PDF")
    parser.add_argument("--output-json", metavar="PATH", help="Save findings as JSON")
    args = parser.parse_args()

    api_key = os.getenv("ANTHROPIC_API_KEY")
    if not api_key:
        print("Error: ANTHROPIC_API_KEY not found. Set it in .env or environment.", file=sys.stderr)
        sys.exit(1)

    checklist = load_checklist()
    packet_path = Path(args.packet)

    print("Scanning packet...")
    pdfs = collect_pdfs(packet_path)
    if not pdfs:
        print("No PDF files found.", file=sys.stderr)
        sys.exit(1)
    print(f"Found {len(pdfs)} PDF(s): {[p.name for p in pdfs]}")

    print("Extracting text...")
    inventory = build_inventory(pdfs)

    print(f"Classifying with {MODEL}...")
    client = Anthropic(api_key=api_key)

    try:
        result = classify_with_claude(client, checklist, inventory)
    except (json.JSONDecodeError, ValueError) as exc:
        print(f"Parse error: {exc}", file=sys.stderr)
        sys.exit(1)

    findings = result.get("findings", [])
    notes = result.get("packet_notes", "")

    print_report(findings, notes, checklist, pdfs)

    if args.output_json:
        out_path = Path(args.output_json)
        out_path.write_text(json.dumps(result, indent=2), encoding="utf-8")
        print(f"Findings saved to {out_path}")


if __name__ == "__main__":
    main()
