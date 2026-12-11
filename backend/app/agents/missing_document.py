"""
Missing Document Agent — Phase 1

LangGraph node that checks the ingested packet against the San José ADU
required document checklist and produces a Finding for every checklist item.

Three deterministic tiers run first (no LLM, instant):
  Tier 1 — form number match (from ingestion's detected_forms)
  Tier 2 — sheet type match  (from ingestion's page classifications)
  Tier 3 — alias keyword scan (across all page text)

A single batched Claude Sonnet call resolves any items still unresolved
after the deterministic tiers. One API call regardless of packet size.

See docs/agents/missing_document.md for full design notes.
"""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Any, Optional

from ..core.llm import call_claude

from .state import Finding, PermitReviewState
from .tools.checklist_tools import (
    _load_checklist,
    build_corpus,
    evaluate_condition,
    match_by_aliases,
    match_by_form_number,
    match_by_sheet_type,
)
from .workflows import get_workflow

log = logging.getLogger(__name__)

MODEL = "claude-sonnet-4-6"

# Confidence threshold below which a deterministic match is treated as ambiguous
CONFIDENCE_THRESHOLD = 0.60

# Bumped from 1024 → 4096 after a 17-item solar checklist truncated mid-item
# and lost the entire batch. At ~55 tokens per JSON item, 4096 leaves
# comfortable margin for ~50 items with verbose evidence strings.
LLM_MAX_OUTPUT_TOKENS = 4096

# Max chars of page text passed per page to the LLM batch call
LLM_CHARS_PER_PAGE = 400
LLM_MAX_PAGES = 15


# ── node entry point ──────────────────────────────────────────────────────────

def _condition(state: dict, key: str):
    """
    What the applicant STATED beats what the packet looks like.

    The review agents derive these flags from corpus keywords and run before
    this node, so they overwrite anything seeded into the flat state. A plan
    sheet reading "NO HISTORIC DISTRICT OR INDIVIDUAL LANDMARK PER OWNER"
    contains the words and switched the landmark requirement on — after the
    intake had switched it off. Same for flood and cellar.

    Precedence, highest first:
      1. `builder_conditions` — the applicant answered the question directly.
      2. the flat state — a review agent read it off the packet.

    A key absent from `builder_conditions` was never answered, which is not the
    same as answered "no", so it falls through rather than forcing False.
    """
    seeded = state.get("builder_conditions") or {}
    if key in seeded:
        return seeded[key]
    return state.get(key)


def run(state: PermitReviewState) -> dict[str, Any]:
    log: list[str] = []
    errors: list[str] = []
    findings: list[Finding] = []

    log.append("[missing_document] starting")

    permit_type = state.get("classified_permit_type") or state.get("permit_type") or "adu"
    jurisdiction = state.get("jurisdiction")
    adu_subtype = _condition(state, "adu_subtype")
    solar_subtype = _condition(state, "solar_subtype")
    solar_includes_storage = _condition(state, "solar_includes_storage")
    kb_subtype = _condition(state, "kb_subtype")
    kb_structural_change = _condition(state, "kb_structural_change")
    kb_fixture_relocation = _condition(state, "kb_fixture_relocation")
    kb_window_door_change = _condition(state, "kb_window_door_change")
    kb_gas_work = _condition(state, "kb_gas_work")
    deck_subtype = _condition(state, "deck_subtype")
    deck_elevated = _condition(state, "deck_elevated")
    deck_energy_scope = _condition(state, "deck_energy_scope")
    deck_attached_to_dwelling = _condition(state, "deck_attached_to_dwelling")
    deck_has_stairs = _condition(state, "deck_has_stairs")
    deck_pool_spa = _condition(state, "deck_pool_spa")
    deck_wui_zone = _condition(state, "deck_wui_zone")
    deck_needs_engineering = _condition(state, "deck_needs_engineering")
    gc_is_adu = _condition(state, "gc_is_adu")
    gc_partial_garage_remains = _condition(state, "gc_partial_garage_remains")
    gc_has_bedroom = _condition(state, "gc_has_bedroom")
    gc_new_plumbing = _condition(state, "gc_new_plumbing")
    gc_structural_modifications = _condition(state, "gc_structural_modifications")
    ep_relocation = _condition(state, "ep_relocation")
    ep_ev_charger = _condition(state, "ep_ev_charger")
    ep_solar_interplay = _condition(state, "ep_solar_interplay")
    ep_exterior_finish_change = _condition(state, "ep_exterior_finish_change")
    ep_load_calc_required = _condition(state, "ep_load_calc_required")
    ep_plan_review_required = _condition(state, "ep_plan_review_required")
    add_structural_calcs_required = _condition(state, "add_structural_calcs_required")
    add_sfhp_required = _condition(state, "add_sfhp_required")
    add_sprinklers_triggered = _condition(state, "add_sprinklers_triggered")
    add_new_bedroom = _condition(state, "add_new_bedroom")
    add_new_plumbing = _condition(state, "add_new_plumbing")
    all_pages = state.get("all_pages", [])
    detected_forms = state.get("detected_forms", [])
    sheet_index = state.get("sheet_index", [])
    review_id = state.get("review_id")
    # Slot id -> filenames the applicant said cover that requirement. Empty for
    # an uploaded packet, which has nobody to have said anything.
    stated_documents = state.get("builder_documents") or {}
    # Requirements our own accepted draft may not satisfy.
    unsatisfied_slots = state.get("builder_unsatisfied_slots") or []

    try:
        checklist = _load_checklist(jurisdiction, permit_type)
    except FileNotFoundError as exc:
        errors.append(str(exc))
        log.append(f"[missing_document] checklist load error: {exc}")
        return {"findings": findings, "agent_log": log, "errors": errors}

    corpus = build_corpus(all_pages, sheet_index)
    log.append(f"[missing_document] corpus built — {len(corpus):,} chars, {len(checklist)} items")

    # ── Phase 1: deterministic tiers ─────────────────────────────────────────
    resolved: dict[str, dict] = {}    # checklist_id → resolution dict
    unresolved: list[dict] = []

    for item in checklist:
        item_id = item["id"]
        required = item["required"]
        condition = item.get("condition", "")

        # Evaluate conditional applicability
        if required == "conditional":
            applicability = evaluate_condition(
                condition, permit_type, corpus,
                jurisdiction=jurisdiction,
                adu_subtype=adu_subtype,
                solar_subtype=solar_subtype,
                solar_includes_storage=solar_includes_storage,
                kb_subtype=kb_subtype,
                kb_structural_change=kb_structural_change,
                kb_fixture_relocation=kb_fixture_relocation,
                kb_window_door_change=kb_window_door_change,
                kb_gas_work=kb_gas_work,
                deck_subtype=deck_subtype,
                deck_elevated=deck_elevated,
                deck_energy_scope=deck_energy_scope,
                deck_attached_to_dwelling=deck_attached_to_dwelling,
                deck_has_stairs=deck_has_stairs,
                deck_pool_spa=deck_pool_spa,
                deck_wui_zone=deck_wui_zone,
                deck_needs_engineering=deck_needs_engineering,
                gc_is_adu=gc_is_adu,
                gc_partial_garage_remains=gc_partial_garage_remains,
                gc_has_bedroom=gc_has_bedroom,
                gc_new_plumbing=gc_new_plumbing,
                gc_structural_modifications=gc_structural_modifications,
                ep_relocation=ep_relocation,
                ep_ev_charger=ep_ev_charger,
                ep_solar_interplay=ep_solar_interplay,
                ep_exterior_finish_change=ep_exterior_finish_change,
                ep_load_calc_required=ep_load_calc_required,
                ep_plan_review_required=ep_plan_review_required,
                add_structural_calcs_required=add_structural_calcs_required,
                add_sfhp_required=add_sfhp_required,
                add_sprinklers_triggered=add_sprinklers_triggered,
                add_new_bedroom=add_new_bedroom,
                add_new_plumbing=add_new_plumbing,
                atx_subject_to_subchapter_f=_condition(state, "atx_subject_to_subchapter_f"),
                atx_protected_tree_present=_condition(state, "atx_protected_tree_present"),
                atx_exterior_envelope_change=_condition(state, "atx_exterior_envelope_change"),
                atx_trade_permits_required=_condition(state, "atx_trade_permits_required"),
                atx_structure_45_years_or_older=_condition(state, "atx_structure_45_years_or_older"),
                atx_ess_present=_condition(state, "atx_ess_present"),
                atx_requires_building_permit=_condition(state, "atx_requires_building_permit"),
                atx_utility_side_work=_condition(state, "atx_utility_side_work"),
                atx_in_floodplain_or_erosion_zone=_condition(state, "atx_in_floodplain_or_erosion_zone"),
                nyc_rdp_identified=_condition(state, "nyc_rdp_identified"),
                nyc_plumbing_scope=_condition(state, "nyc_plumbing_scope"),
                nyc_electrical_scope=_condition(state, "nyc_electrical_scope"),
                nyc_asbestos_investigation_required=_condition(state, "nyc_asbestos_investigation_required"),
                nyc_landmark_or_historic=_condition(state, "nyc_landmark_or_historic"),
                nyc_occupied_during_construction=_condition(state, "nyc_occupied_during_construction"),
                nyc_coop_or_condo=_condition(state, "nyc_coop_or_condo"),
                nyc_co_change=_condition(state, "nyc_co_change"),
                nyc_flood_zone=_condition(state, "nyc_flood_zone"),
                nyc_ess_present=_condition(state, "nyc_ess_present"),
                nyc_cellar_conflict=_condition(state, "nyc_cellar_conflict"),
                sf_section_311_exposure=_condition(state, "sf_section_311_exposure"),
                sf_historic_resource=_condition(state, "sf_historic_resource"),
                sf_unit_loss_scope=_condition(state, "sf_unit_loss_scope"),
                sf_adu_state_program=_condition(state, "sf_adu_state_program"),
                sf_adu_local_program=_condition(state, "sf_adu_local_program"),
                sf_agent_filed=_condition(state, "sf_agent_filed"),
                sf_site_permit_path=_condition(state, "sf_site_permit_path"),
            )
            if applicability == "does_not_apply":
                log.append(f"[missing_document] {item_id}: condition does not apply — skipping")
                continue  # don't emit a finding for N/A items
        else:
            applicability = "applies"

        resolution = _deterministic_check(
            item, detected_forms, all_pages, corpus,
            stated_documents=stated_documents,
            unsatisfied_slots=unsatisfied_slots,
        )

        if resolution["confidence"] >= CONFIDENCE_THRESHOLD:
            resolved[item_id] = {**resolution, "applicability": applicability, "item": item}
            log.append(
                f"[missing_document] {item_id}: {resolution['status']} "
                f"(tier={resolution['tier']}, conf={resolution['confidence']:.2f})"
            )
        else:
            unresolved.append({"item": item, "applicability": applicability,
                               "tier_result": resolution})
            log.append(f"[missing_document] {item_id}: unresolved after deterministic tiers")

    # ── Phase 2: LLM batch for unresolved items ───────────────────────────────
    if unresolved:
        log.append(f"[missing_document] sending {len(unresolved)} unresolved items to LLM")
        try:
            llm_results = _batch_llm_classify(
                unresolved, all_pages, detected_forms, sheet_index,
                review_id=review_id, permit_type=permit_type,
                jurisdiction=jurisdiction,
            )
            for item_id, result in llm_results.items():
                matching = next((u for u in unresolved if u["item"]["id"] == item_id), None)
                if matching:
                    resolved[item_id] = {
                        **result,
                        "tier": "llm",
                        "applicability": matching["applicability"],
                        "item": matching["item"],
                    }
                    log.append(
                        f"[missing_document] {item_id}: LLM → {result['status']} "
                        f"(conf={result['confidence']:.2f})"
                    )
        except Exception as exc:
            errors.append(f"LLM batch call failed: {exc}")
            log.append(f"[missing_document] LLM error: {exc} — using tier fallbacks")
            # Fall back: treat unresolved as ambiguous
            for u in unresolved:
                iid = u["item"]["id"]
                tr = u["tier_result"]
                resolved[iid] = {
                    "status": "ambiguous",
                    "evidence": tr.get("evidence"),
                    "confidence": 0.3,
                    "tier": "fallback",
                    "applicability": u["applicability"],
                    "item": u["item"],
                }

    # ── Build Findings ────────────────────────────────────────────────────────
    for item_id, res in resolved.items():
        item = res["item"]
        applicability = res["applicability"]
        status = res["status"]

        # For conditional items where we're unsure, soften MISSING to AMBIGUOUS
        if status == "missing" and applicability == "unknown":
            status = "ambiguous"

        finding: Finding = {
            "agent": "missing_document",
            "checklist_id": item_id,
            "title": item["name"],
            "description": _build_description(item, status, applicability),
            "severity": item.get("severity", "medium"),
            "status": status,
            "evidence": res.get("evidence"),
            "confidence": res["confidence"],
            # Forward applicability so Risk Scoring can de-weight items whose
            # conditional applicability was undetermined. Only conditional
            # items carry a non-default applicability — non-conditional items
            # implicitly have applicability="applies".
            "applicability": applicability if item.get("condition") else "applies",
        }
        findings.append(finding)

    present = sum(1 for f in findings if f["status"] == "present")
    missing = sum(1 for f in findings if f["status"] == "missing")
    ambiguous = sum(1 for f in findings if f["status"] == "ambiguous")
    log.append(
        f"[missing_document] complete — "
        f"{present} present, {missing} missing, {ambiguous} ambiguous"
    )

    return {"findings": findings, "agent_log": log, "errors": errors}


# ── deterministic tiers ───────────────────────────────────────────────────────

#: Qualities a requirement can demand that a drawing can openly disclaim.
#:
#: `(what the requirement asks for, what the sheet says instead, how to say it)`
#:
#: Deliberately tiny, and only for disclaimers a sheet makes about ITSELF in
#: standard drafting language. This is not a general adequacy check — those
#: belong to the agents that read the drawing. It exists because a person
#: confirming "this file is my site plan" is telling the truth about the file
#: and says nothing about whether the file meets the requirement, and one
#: disclaimer is common enough and consequential enough to be worth catching:
#: Austin's plot plan must be to scale, and "SITE PLAN (NOT TO SCALE)" is
#: printed on the sheet in the applicant's own title block.
_QUALITY_DISCLAIMERS: tuple[tuple[str, str, str], ...] = (
    (
        r"\bto\s+scale\b|\bscaled\b|\bat\s+\d+/\d+\s*(?:inch|\")\s*scale\b",
        r"\bnot\s+to\s+scale\b|\bn\.?t\.?s\.?\b",
        "it is not to scale",
    ),
)


def _disclaimed_quality(item: dict, corpus: str) -> Optional[str]:
    """
    A quality this requirement names that the packet openly says it lacks.

    Read off the requirement's own name and description, so adding a checklist
    item that says "to scale" inherits the check with no further wiring.
    """
    demanded = f"{item.get('name', '')} {item.get('description', '')}".lower()
    text = (corpus or "").lower()
    for wanted, disclaimed, phrasing in _QUALITY_DISCLAIMERS:
        if re.search(wanted, demanded) and re.search(disclaimed, text):
            return phrasing
    return None


def _deterministic_check(
    item: dict,
    detected_forms: list[str],
    all_pages: list[dict],
    corpus: str,
    stated_documents: Optional[dict] = None,
    unsatisfied_slots: Optional[list] = None,
) -> dict:
    """
    Run tiers 0–3 against a single checklist item.
    Returns {"status", "evidence", "confidence", "tier"}.
    """
    item_id = item["id"]

    # Tier 0: the applicant attached a file to this requirement and said so.
    #
    # Above the classifier on purpose. Tiers 1–3 answer "does this packet look
    # like it contains X"; a person attaching their drawing set to the
    # Structural Plans slot has answered "it does" directly, and the scanner
    # telling them otherwise about their own submission is not a second
    # opinion, it is a contradiction with no way for them to resolve it.
    #
    # This settles PRESENCE only. Whether the drawing carries enough detail is
    # a different question, still asked by the plan-consistency and
    # type-specialist agents, which read the pages rather than this dict — so
    # an inadequate sheet still earns its finding, just not "not found in
    # packet" for a document sitting in the packet.
    names = (stated_documents or {}).get(item_id) or []
    if names:
        joined = ", ".join(names)
        disclaimed = _disclaimed_quality(item, corpus)
        if disclaimed:
            # The applicant is right that the document is here and the sheet
            # itself says it does not meet the requirement. Both are true, and
            # reporting only the first is how a "SITE PLAN (NOT TO SCALE)"
            # satisfied a requirement literally named "Plot / Site Plan (to
            # scale)" at 95% confidence.
            return {
                "status": "ambiguous",
                "evidence": (
                    f"Applicant identified {joined} as this document, but the "
                    f"sheet itself says {disclaimed}"
                ),
                "confidence": 0.5,
                "tier": "stated_by_applicant",
            }
        return {
            "status": "present",
            "evidence": f"Applicant identified {joined} as this document",
            "confidence": 0.95,
            "tier": "stated_by_applicant",
        }

    # Tier 0b: our own worksheet is in the packet, and it is not the document.
    #
    # Below tier 0 on purpose — the applicant attaching the real thing and
    # saying so outranks anything we know about our own drafts — and above
    # every corpus tier, which is the whole point.
    #
    # Without it the packet defeats itself. An accepted PW1 worksheet is
    # rendered into the scan, its text reads "DOB NOW: Build", and tier 3
    # reports the job filing Present, Critical on a project where nobody has
    # filed anything. The words really are in the packet. We printed them.
    if item_id in (unsatisfied_slots or ()):
        return {
            "status": "missing",
            "evidence": None,
            "confidence": 0.95,
            "tier": "builder_draft_only",
            "note": (
                "The packet contains the builder's worksheet for this item, "
                "which is not the item."
            ),
        }

    # Tier 1: form number
    if item.get("form_number"):
        result = match_by_form_number.invoke({
            "form_number": item["form_number"],
            "detected_forms": detected_forms,
        })
        if result["matched"]:
            return {
                "status": "present",
                "evidence": result["evidence"],
                "confidence": result["confidence"],
                "tier": "form_number",
            }

    # Tier 2: sheet type (plan sheets only)
    if item.get("plan_sheet"):
        result = match_by_sheet_type.invoke({
            "checklist_id": item_id,
            "all_pages": all_pages,
        })
        if result["matched"]:
            return {
                "status": "present",
                "evidence": result["evidence"],
                "confidence": result["confidence"],
                "tier": "sheet_type",
            }

    # Tier 3: alias keyword scan
    result = match_by_aliases.invoke({
        "aliases": item.get("aliases", []),
        "corpus": corpus,
    })
    if result["matched"]:
        status = "present" if result["confidence"] >= CONFIDENCE_THRESHOLD else "ambiguous"
        return {
            "status": status,
            "evidence": f"Alias '{result['matched_alias']}' found in packet text",
            "confidence": result["confidence"],
            "tier": "alias",
        }

    # Nothing found
    return {
        "status": "missing",
        "evidence": None,
        "confidence": 0.55,   # below threshold → goes to LLM
        "tier": "none",
    }


# ── LLM batch classification ──────────────────────────────────────────────────

# Permit-type-agnostic. Earlier version hardcoded "San José ADU permit
# reviewer" which biased the LLM on solar / kitchen / electrical packets.
_LLM_SYSTEM_TEMPLATE = """\
You are a San José building permit reviewer checking whether specific \
required documents are present in an uploaded permit packet for a {type_label} project.

For each checklist item, return PRESENT, MISSING, or AMBIGUOUS based solely \
on the packet content provided. Be practical: if text clearly matches a document \
type (even partially), mark PRESENT. Mark AMBIGUOUS only when there is some \
evidence but it's incomplete. Mark MISSING only when there is no evidence at all.

Be concise in evidence strings — one short sentence max. Long evidence \
strings risk truncating the response.

Respond ONLY with valid JSON — no prose before or after:
{{
  "results": [
    {{
      "checklist_id": "<id>",
      "status": "PRESENT" | "MISSING" | "AMBIGUOUS",
      "evidence": "<page or brief reason, or null>",
      "confidence": <0.0 to 1.0>
    }}
  ]
}}"""


def _build_system_prompt(jurisdiction: str | None, permit_type: str | None) -> str:
    spec = get_workflow(jurisdiction, permit_type)
    type_label = spec.display_name if spec else "building"
    return _LLM_SYSTEM_TEMPLATE.format(type_label=type_label)


def _repair_truncated_json(raw: str, key: str = "results") -> str:
    """
    Salvage every complete `{key}[]` entry from a Claude response that
    hit max_tokens mid-array. The response shape is always:

        { "<key>": [ {item}, {item}, ..., {<truncated>} ] }

    Strategy: locate the start of the array, then walk forward
    character by character tracking brace depth (correctly handling
    strings + escapes), collecting each balanced `{...}` object. Any
    partial trailing object — the one that hit the token cap mid-string —
    is silently dropped. Reconstruct the minimal valid wrapper around the
    surviving items.

    Robust to whatever indentation / whitespace Claude returns.
    """
    m = re.search(rf'"{re.escape(key)}"\s*:\s*\[', raw)
    if not m:
        raise ValueError(f"no `{key}` array in response")
    array_start = m.end()

    items: list[str] = []
    depth = 0
    item_start: int | None = None
    in_string = False
    escape = False

    for i in range(array_start, len(raw)):
        c = raw[i]
        if escape:
            escape = False
            continue
        if c == "\\":
            escape = True
            continue
        if c == '"':
            in_string = not in_string
            continue
        if in_string:
            continue
        if c == "{":
            if depth == 0:
                item_start = i
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0 and item_start is not None:
                items.append(raw[item_start : i + 1])
                item_start = None
        elif c == "]" and depth == 0:
            break

    if not items:
        raise ValueError("no complete items in array")
    return '{"%s": [%s]}' % (key, ", ".join(items))


def _batch_llm_classify(
    unresolved: list[dict],
    all_pages: list[dict],
    detected_forms: list[str],
    sheet_index: list[str],
    review_id: str | None = None,
    permit_type: str | None = None,
    jurisdiction: str | None = None,
) -> dict[str, dict]:
    """
    Single Claude call to classify all unresolved checklist items.
    Returns {checklist_id: {status, evidence, confidence}}.

    Resilient to truncation: if Claude hits max_tokens mid-response, we
    salvage the complete items via `_repair_truncated_json` rather than
    losing every result. Logs a warning so we can spot when the cap is
    chronically too low and bump it.
    """
    # Build compact packet summary
    page_summaries: list[str] = []
    for page in all_pages[:LLM_MAX_PAGES]:
        text = (page.get("text") or "").strip()[:LLM_CHARS_PER_PAGE]
        fn = page.get("filename", "")
        pn = page.get("page_number", "")
        st = page.get("sheet_type") or "unknown"
        fn_num = page.get("form_number")
        parts = [f"[{fn} p.{pn}] type={st}"]
        if fn_num:
            parts.append(f"form={fn_num}")
        if text:
            parts.append(text)
        page_summaries.append("  ".join(parts))

    items_block = "\n".join(
        f'- id={u["item"]["id"]} | {u["item"]["name"]}\n'
        f'  aliases: {", ".join(u["item"].get("aliases", [])[:4])}'
        for u in unresolved
    )

    prompt = f"""CHECKLIST ITEMS TO RESOLVE:
{items_block}

PACKET CONTENT:
Detected forms: {detected_forms or "none"}
Sheet index: {sheet_index or "none"}

Page summaries:
{chr(10).join(page_summaries)}

Classify each checklist item."""

    msg = call_claude(
        agent_name="missing_document",
        review_id=review_id,
        model=MODEL,
        max_tokens=LLM_MAX_OUTPUT_TOKENS,
        system=_build_system_prompt(jurisdiction, permit_type),
        messages=[{"role": "user", "content": prompt}],
    )

    raw = msg.content[0].text.strip()
    stop_reason = getattr(msg, "stop_reason", None)
    start, end = raw.find("{"), raw.rfind("}") + 1
    candidate = raw[start:end] if start >= 0 and end > start else raw

    try:
        data = json.loads(candidate)
    except json.JSONDecodeError as exc:
        if stop_reason == "max_tokens":
            log.warning(
                "[missing_document] max_tokens=%d truncated batch (review=%s, "
                "items=%d) — repairing JSON to salvage complete results",
                LLM_MAX_OUTPUT_TOKENS, review_id, len(unresolved),
            )
        else:
            log.warning(
                "[missing_document] JSON decode error (review=%s, stop=%s) at "
                "char %d: %s — attempting repair",
                review_id, stop_reason, exc.pos, exc.msg,
            )
        try:
            data = json.loads(_repair_truncated_json(raw))
        except Exception as repair_exc:
            # Genuinely unparseable — re-raise the original so the caller
            # falls back to the deterministic tier results.
            raise json.JSONDecodeError(
                f"JSON repair failed ({repair_exc!r}); original: {exc.msg}",
                exc.doc, exc.pos,
            ) from exc

    out: dict[str, dict] = {}
    for r in data.get("results", []):
        cid = r.get("checklist_id")
        if cid:
            out[cid] = {
                "status": r.get("status", "AMBIGUOUS").lower(),
                "evidence": r.get("evidence"),
                "confidence": float(r.get("confidence", 0.6)),
            }
    return out


# ── description builder ───────────────────────────────────────────────────────

def _build_description(item: dict, status: str, applicability: str) -> str:
    base = item.get("description", "").strip()
    if status == "present":
        return f"Detected in packet. {base}"
    if status == "missing":
        if applicability == "applies":
            return f"Not found in packet. {base}"
        return f"May be required — condition unclear. {base}"
    # ambiguous
    return f"Partial evidence found but could not confirm completeness. {base}"
