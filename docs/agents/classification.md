# Permit Classification Agent

**File:** `backend/app/agents/classification.py`  
**Status:** ✅ Complete  
**Phase:** 1

---

## Purpose

Determines the permit type for the submitted packet. In Phase 1, this routes all detected ADU / JADU / garage conversion projects to the ADU workflow. In Phase 5+, it routes to specialized agents for other permit types.

This is the **routing decision point** for the entire graph — every downstream validation agent is selected based on this node's output.

---

## Position in Graph

```
ingestion → classification ──→ adu_workflow (Phase 1)
                           ├──→ remodel_workflow     (Phase 5)
                           ├──→ electrical_workflow  (Phase 5)
                           └──→ unknown_handler
```

Uses a **LangGraph conditional edge** — `route_after_classification()` inspects `classified_permit_type` and returns the next node name.

---

## Inputs (from PermitReviewState)

| Field | Type | Description |
|---|---|---|
| `permit_type` | `str \| None` | User-declared permit type from UI form (trusted if set) |
| `all_pages` | `list[PageInfo]` | All extracted pages with `sheet_type`, `form_number`, `text` |
| `detected_forms` | `list[str]` | Form numbers found by ingestion (e.g. `["312"]`) |
| `sheet_index` | `list[str]` | Detected sheet titles |

---

## Outputs (written back to PermitReviewState)

| Field | Type | Description |
|---|---|---|
| `classified_permit_type` | `str` | Final permit type (see classes below) |
| `agent_log` | `list[str]` | Appended classification log lines |

---

## Permit Type Classes

| Class | Routed to (Phase 1) | Routed to (Phase 5+) |
|---|---|---|
| `adu` | ADU workflow | ADU agent |
| `jadu` | ADU workflow | ADU agent |
| `garage_conversion` | ADU workflow | ADU agent |
| `kitchen_remodel` | unknown handler | Remodel agent |
| `bathroom_remodel` | unknown handler | Remodel agent |
| `addition` | unknown handler | Addition agent |
| `electrical_panel_upgrade` | unknown handler | Electrical agent |
| `solar_storage` | unknown handler | Solar agent |
| `reroof` | unknown handler | Reroof agent |
| `plumbing_gas` | unknown handler | Plumbing agent |
| `unknown` | unknown handler | — |

---

## Classification Strategy (Two-Pass)

### Pass 1 — Rules Engine (no LLM, instant)

Scores each permit class using keyword hits across three signal sources:

| Signal source | Weight |
|---|---|
| `detected_forms` from ingestion | Highest — form numbers are highly specific |
| `sheet_index` titles | High |
| Aggregated page text (first 300 chars/page, up to 5 pages) | Medium |

If the top-scoring class has a score ≥ the `RULES_CONFIDENCE_THRESHOLD` (default: 3), classification is finalised without an LLM call.

### Pass 2 — LLM Fallback (Claude, only when rules are ambiguous)

Called only when Pass 1 produces no confident winner. Sends Claude a structured summary:
- User-declared type (if any)
- Detected form numbers
- Sheet types from ingestion
- Condensed text from up to 6 pages

Claude returns one of the permit type classes plus a confidence score and reasoning string.

---

## Keyword Signal Map

```
adu / accessory dwelling / second unit / detached unit → adu
jadu / junior adu / junior accessory → jadu
garage conversion / garage conv / convert garage → garage_conversion
kitchen / kitchen remodel → kitchen_remodel
bathroom / bath remodel → bathroom_remodel
addition / room addition / sq ft addition → addition
panel upgrade / electrical panel / service upgrade → electrical_panel_upgrade
solar / photovoltaic / PV / battery storage → solar_storage
reroof / re-roof / roof replacement → reroof
plumbing / gas line / water heater → plumbing_gas
Form 312 → adu (strong signal)
Form 313 → jadu (strong signal)
```

---

## Graph Routing

After this node, `route_after_classification()` is a conditional edge function:

```python
def route_after_classification(state) -> str:
    t = state.get("classified_permit_type", "unknown")
    if t in ("adu", "jadu", "garage_conversion"):
        return "missing_document"   # enters ADU workflow
    return "unsupported_type"       # graceful falloff
```

This is the mechanism that will power multi-jurisdiction routing in Phase 5+.

---

## Tools Used

No LangChain tools are invoked directly. Claude is called via the `anthropic` SDK in the LLM fallback path.

| Component | Purpose |
|---|---|
| `PERMIT_KEYWORDS` dict | Rules-engine keyword → permit type scoring map |
| `_rules_classify()` | Fast deterministic pass, no LLM |
| `_llm_classify()` | Claude fallback for ambiguous packets |
| `route_after_classification()` | Exported for use as a LangGraph conditional edge |

---

## Configuration

| Constant | Default | Description |
|---|---|---|
| `RULES_CONFIDENCE_THRESHOLD` | `3` | Min keyword score to skip LLM pass |
| `MAX_TEXT_CHARS_PER_PAGE` | `300` | Chars taken from each page for LLM context |
| `MAX_PAGES_FOR_LLM` | `6` | Max pages summarised for LLM fallback |
| `MODEL` | `claude-haiku-4-5-20251001` | Cheapest capable model — classification is not complex |
