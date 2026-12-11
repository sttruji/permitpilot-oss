"""
Permit Classification Agent — Phase 1

Determines the permit type from packet content and routes the LangGraph
to the correct downstream workflow via a conditional edge.

Two-pass strategy:
  Pass 1: Fast rules engine — keyword scoring across form numbers, sheet
          titles, and page text. No LLM, instant, free.
  Pass 2: Claude Haiku fallback — only when rules score is below threshold.
          Sends a compact packet summary, returns the permit type class.

See docs/agents/classification.md for full design notes.
"""

from __future__ import annotations

import json
import os
from typing import Any

from ..core.llm import call_claude

from .jurisdictions import display_name_for
from .state import PermitReviewState
from .workflows import entry_node_for

# ── permit type constants ─────────────────────────────────────────────────────

PERMIT_TYPES = [
    "adu",
    "jadu",
    "garage_conversion",
    "kitchen_remodel",
    "bathroom_remodel",
    "decks",
    "addition",
    "electrical_panel_upgrade",
    "solar_storage",
    "reroof",
    "plumbing_gas",
    "unknown",
]

# ── tunable constants ─────────────────────────────────────────────────────────

RULES_CONFIDENCE_THRESHOLD = 3   # min cumulative keyword score to skip LLM
MAX_TEXT_CHARS_PER_PAGE = 300
MAX_PAGES_FOR_LLM = 6
MODEL = "claude-haiku-4-5-20251001"

# ── keyword scoring map ───────────────────────────────────────────────────────
# Structure: { permit_type: [(keyword, score), ...] }
# Scores are cumulative across all signal sources.

PERMIT_KEYWORDS: dict[str, list[tuple[str, int]]] = {
    "adu": [
        ("accessory dwelling unit", 4),
        (" adu ", 3), ("detached adu", 4), ("attached adu", 4),
        ("new adu", 3), ("adu addition", 3), ("second unit", 2),
        ("accessory unit", 2), ("granny unit", 2), ("backyard home", 2),
        ("in-law unit", 2), ("form 312", 4), ("form no. 312", 4),
        ("property owner declaration", 3),
    ],
    "jadu": [
        ("junior accessory dwelling", 4), ("jadu", 4),
        ("junior adu", 4), ("form 313", 4), ("form no. 313", 4),
        ("deed restriction", 2), ("junior unit", 2),
    ],
    "garage_conversion": [
        ("garage conversion", 4), ("garage conv", 4),
        ("convert garage", 4), ("converting garage", 3),
        ("garage to adu", 4), ("garage to unit", 3),
        ("detached garage", 2),
    ],
    "kitchen_remodel": [
        ("kitchen remodel", 4), ("kitchen renovation", 4),
        ("kitchen alteration", 3), ("kitchen", 1),
    ],
    "bathroom_remodel": [
        ("bathroom remodel", 4), ("bath remodel", 4),
        ("bathroom renovation", 4), ("bathroom alteration", 3),
    ],
    "decks": [
        ("deck plan", 4), ("deck construction", 4),
        ("attached deck", 4), ("freestanding deck", 4),
        ("new deck", 4), ("deck addition", 4),
        ("ledger board", 3), ("ledger attachment", 4),
        ("deck framing", 4), ("deck footing", 3),
        ("guardrail", 2), ("guard rail", 2),
        ("deck height", 2), ("deck stair", 3),
        # Strong CRC-section anchors — almost never appear outside deck packets
        ("r507.9", 4), ("507.9.2", 4), ("dtt2z", 4),
        # 1-word "deck" gets a single point; the CRC anchors carry the signal
        (" deck ", 1),
    ],
    "addition": [
        ("room addition", 4), ("building addition", 4),
        ("sq ft addition", 3), ("new addition", 3),
        ("first floor addition", 3), ("second floor addition", 3),
        ("second story addition", 4), ("second-story addition", 4),
        ("single story addition", 4), ("single-story addition", 4),
        ("proposed addition", 4), ("home addition", 4),
        ("bedroom addition", 4), ("master suite addition", 4),
        ("family room addition", 4), ("addition to existing", 3),
        ("addition and remodel", 3), ("sunroom", 3),
        ("patio enclosure", 3),
        # Title 24 addition form — almost never appears outside addition packets
        ("cf1r-add", 4),
        # 1-word "addition" gets a single point; phrases carry the signal
        (" addition ", 1),
    ],
    "electrical_panel_upgrade": [
        ("panel upgrade", 4), ("electrical panel", 3),
        ("service upgrade", 3), ("service panel", 3),
        ("panel replacement", 4), ("service change", 3),
        ("meter main", 3), ("meter-main", 3),
        ("load center", 2), ("200 amp", 2),
        ("100 amp", 2), ("main panel", 2),
    ],
    "solar_storage": [
        ("solar", 3), ("photovoltaic", 4), (" pv ", 3),
        ("solar panels", 4), ("battery storage", 3),
        ("energy storage", 3), ("stationary storage", 3),
    ],
    "reroof": [
        ("reroof", 4), ("re-roof", 4), ("roof replacement", 4),
        ("roofing", 2), ("new roof", 3),
    ],
    "plumbing_gas": [
        ("plumbing", 2), ("gas line", 3), ("water heater", 3),
        ("sewer", 2), ("water service", 2),
    ],
}


# ── node entry point ──────────────────────────────────────────────────────────

def run(state: PermitReviewState) -> dict[str, Any]:
    """
    Classification node. Returns partial state update with classified_permit_type.
    """
    log: list[str] = []
    log.append("[classification] starting")

    # 1. Trust user-declared type if it's a known class
    user_declared = (state.get("permit_type") or "").strip().lower().replace(" ", "_")
    if user_declared in PERMIT_TYPES and user_declared != "unknown":
        log.append(f"[classification] user-declared type accepted: {user_declared}")
        return {
            "classified_permit_type": user_declared,
            "agent_log": log,
        }

    # 2. Build signal corpus
    form_text = " ".join(state.get("detected_forms", []))
    sheet_text = " ".join(state.get("sheet_index", []))
    pages = state.get("all_pages", [])
    page_texts = " ".join(
        p.get("text", "")[:MAX_TEXT_CHARS_PER_PAGE]
        for p in pages[:20]
    )
    corpus = f"{form_text} {sheet_text} {page_texts}".lower()

    # 3. Rules pass
    permit_type, rules_score = _rules_classify(corpus)
    log.append(f"[classification] rules pass → {permit_type} (score={rules_score})")

    if rules_score >= RULES_CONFIDENCE_THRESHOLD:
        log.append("[classification] rules confidence sufficient — skipping LLM")
        return {
            "classified_permit_type": permit_type,
            "agent_log": log,
        }

    # 4. LLM fallback
    log.append("[classification] rules inconclusive — invoking LLM fallback")
    try:
        llm_type, llm_confidence, reasoning = _llm_classify(state)
        log.append(
            f"[classification] LLM → {llm_type} "
            f"(confidence={llm_confidence}, reason={reasoning[:80]})"
        )
        return {
            "classified_permit_type": llm_type,
            "agent_log": log,
        }
    except Exception as exc:
        log.append(f"[classification] LLM error: {exc} — falling back to rules result")
        return {
            "classified_permit_type": permit_type if permit_type != "unknown" else "unknown",
            "agent_log": log,
        }


# ── conditional edge function (exported for graph.py) ────────────────────────

def route_after_classification(state: PermitReviewState) -> str:
    """
    LangGraph conditional edge. Inspects classified_permit_type and returns
    the name of the next node to execute, by consulting the workflow registry.

    The registry (`agents.workflows`) maps (jurisdiction, permit_type) →
    entry_node. Pairs without a registered workflow fall through to
    `unsupported_type` so the report can surface a clear "not supported in this
    city" finding — e.g. `jadu` is real in San José but has no Austin analog,
    since the HOME amendments abolished the junior-unit category.
    """
    return entry_node_for(
        state.get("jurisdiction"), state.get("classified_permit_type")
    )


# ── rules engine ──────────────────────────────────────────────────────────────

def _rules_classify(corpus: str) -> tuple[str, int]:
    """
    Score each permit type by keyword hits in the corpus string.
    Returns (best_type, best_score).
    """
    scores: dict[str, int] = {pt: 0 for pt in PERMIT_TYPES}

    for permit_type, kw_list in PERMIT_KEYWORDS.items():
        for keyword, weight in kw_list:
            if keyword.lower() in corpus:
                scores[permit_type] += weight

    best_type = max(scores, key=lambda t: scores[t])
    best_score = scores[best_type]

    if best_score == 0:
        return "unknown", 0

    # Require clear winner — if top two are tied, treat as ambiguous
    sorted_scores = sorted(scores.values(), reverse=True)
    if len(sorted_scores) > 1 and sorted_scores[0] == sorted_scores[1]:
        return "unknown", sorted_scores[0]

    return best_type, best_score


# ── LLM fallback ──────────────────────────────────────────────────────────────

_LLM_SYSTEM_TEMPLATE = f"""\
You are a permit classification expert for {{jurisdiction_label}} building permits.
Given a summary of a permit packet, classify it into exactly one permit type.

Allowed types: {", ".join(PERMIT_TYPES)}

Respond ONLY with valid JSON — no prose before or after:
{{
  "permit_type": "<one of the allowed types>",
  "confidence": <0.0 to 1.0>,
  "reasoning": "<one sentence>"
}}"""


def _llm_classify(state: PermitReviewState) -> tuple[str, float, str]:
    """
    Calls Claude Haiku with a compact packet summary.
    Returns (permit_type, confidence, reasoning).
    """
    # Build compact summary for LLM
    summary_lines = [
        f"User-declared type: {state.get('permit_type') or 'not specified'}",
        f"Detected forms: {state.get('detected_forms') or 'none'}",
        f"Sheet index: {state.get('sheet_index') or 'none'}",
        f"Sheet types found: {list({p.get('sheet_type') for p in state.get('all_pages', [])})}",
        "",
        "Page text samples:",
    ]
    for page in state.get("all_pages", [])[:MAX_PAGES_FOR_LLM]:
        text = (page.get("text") or "").strip()[:MAX_TEXT_CHARS_PER_PAGE]
        if text:
            summary_lines.append(
                f"  [{page.get('filename')} p.{page.get('page_number')}] {text}"
            )

    prompt = "\n".join(summary_lines) + "\n\nClassify this permit packet."

    msg = call_claude(
        agent_name="classification",
        review_id=state.get("review_id"),
        model=MODEL,
        max_tokens=256,
        system=_LLM_SYSTEM_TEMPLATE.format(
            jurisdiction_label=display_name_for(state.get("jurisdiction"))
        ),
        messages=[{"role": "user", "content": prompt}],
    )

    raw = msg.content[0].text.strip()
    start, end = raw.find("{"), raw.rfind("}") + 1
    result = json.loads(raw[start:end])

    permit_type = result.get("permit_type", "unknown")
    if permit_type not in PERMIT_TYPES:
        permit_type = "unknown"

    return (
        permit_type,
        float(result.get("confidence", 0.5)),
        str(result.get("reasoning", "")),
    )
