"""
Read an uploaded document and propose which requirements it covers.

The producer half of ATX-7. Step A let a person say "this sheet is also the site
plan"; this is the part that notices without being told.

**Everything here is a suggestion and nothing here satisfies anything.** The
association is written with `source="suggested"`, which renders as a dashed chip
with a confirm and a dismiss, contributes nothing to completeness, completes no
assignment, and does not pull a file into a scan on its own. That separation is
the whole design and it is not an accident of caution: ATX-6 in the same QA pass
was a schematic marking a requirement complete because it existed, and a
classifier that auto-satisfies is the same failure with a better excuse.

The mapping is `PLAN_SHEET_TYPE_MAP`, shared with the scanner's tier 2 rather
than restated. It is deliberately partial — a Cost Affidavit, a licence and a
tabulation are documents but not sheet types, and mapping one would make this
propose the wrong thing confidently.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Optional

from ..agents.tools.checklist_tools import PLAN_SHEET_TYPE_MAP
from ..agents.tools.pdf_tools import extract_all_pages
from ..agents.tools.vision_tools import classify_page

log = logging.getLogger(__name__)

#: How many pages to classify.
#:
#: One call per page, so a thirty-sheet set is thirty calls and a slow upload.
#: A residential submittal puts what matters on its first sheets, and the cost
#: of stopping early is a suggestion nobody gets — which is exactly where this
#: feature started, so it is not a regression.
PAGE_CAP = 12


@dataclass(frozen=True)
class SlotSuggestion:
    slot_id: str
    #: What was seen, in words, for the tooltip on the chip.
    evidence: str


def _slots_for_sheet_type(sheet_type: str, candidates: set[str]) -> list[str]:
    """Which of this project's requirements a sheet of this type could cover."""
    return [
        slot_id
        for slot_id in candidates
        if sheet_type in PLAN_SHEET_TYPE_MAP.get(slot_id, [])
    ]


def suggest_associations(
    path: str,
    slot_ids: set[str],
    *,
    already: set[str] = frozenset(),
    filename: str = "",
) -> list[SlotSuggestion]:
    """
    Classify a document's pages and propose the requirements it covers.

    `already` is every slot this document is associated with or has been
    dismissed for. Re-proposing something a person has answered is its own kind
    of broken, and it is the reason a dismissal is kept rather than deleted.

    Failures are swallowed and logged. A classifier that cannot read a PDF must
    not fail the upload — the file is attached and the person can say what it
    covers, which is the behaviour that existed before this module.
    """
    candidates = {s for s in slot_ids if s in PLAN_SHEET_TYPE_MAP} - set(already)
    if not candidates:
        return []

    try:
        pages = extract_all_pages(path, max_pages=PAGE_CAP)
    except Exception as exc:
        log.warning("[builder.classify] could not read %s: %s", filename or path, exc)
        return []

    found: dict[str, str] = {}
    for page in pages:
        try:
            result = classify_page(
                text=page.get("text") or "",
                image_b64=page.get("image_b64"),
                filename=filename or path,
                page_number=page.get("page_number", 0),
            )
        except Exception as exc:
            log.warning("[builder.classify] page classification failed: %s", exc)
            continue

        # Every type on the page, not only the dominant one — a small
        # residential set puts the site plan, the floor plans and a foundation
        # detail on ONE sheet, which is the packet this product is for.
        types = {str(t).lower() for t in (result.get("sheet_types") or [])}
        primary = (result.get("sheet_type") or "").lower()
        if primary:
            types.add(primary)
        types.discard("unknown")

        for sheet_type in types:
            for slot_id in _slots_for_sheet_type(sheet_type, candidates):
                if slot_id in found:
                    continue
                title = result.get("sheet_title") or sheet_type.replace("_", " ")
                found[slot_id] = (
                    f"'{title}' on page {page.get('page_number', '?')} of "
                    f"{filename or 'this document'}"
                )

    return [SlotSuggestion(slot_id=k, evidence=v) for k, v in sorted(found.items())]
