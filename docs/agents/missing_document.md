# Missing Document Agent

**File:** `backend/app/agents/missing_document.py`  
**Status:** ✅ Complete  
**Phase:** 1

---

## Purpose

Checks every page of the ingested packet against the San José ADU required document checklist and produces a `Finding` for each checklist item. Findings are the primary input to the Report Generation Agent.

This agent is **ADU-specific** in Phase 1. The checklist source is `data/checklists/adu_checklist.yaml` — 7 always-required items and 8 conditional items.

---

## Position in Graph

```
classification → missing_document → field_validator → report_generation
```

---

## Inputs (from PermitReviewState)

| Field | Type | Description |
|---|---|---|
| `all_pages` | `list[PageInfo]` | All pages with `text`, `sheet_type`, `form_number` |
| `detected_forms` | `list[str]` | Form numbers found by ingestion (e.g. `["312"]`) |
| `sheet_index` | `list[str]` | Sheet titles detected by ingestion |
| `classified_permit_type` | `str` | Used to evaluate conditional item applicability |

---

## Outputs (written back to PermitReviewState)

| Field | Type | Description |
|---|---|---|
| `findings` | `list[Finding]` | One Finding per applicable checklist item |
| `agent_log` | `list[str]` | Appended log lines |
| `errors` | `list[str]` | Non-fatal errors |

---

## Finding Schema

```python
{
  "agent": "missing_document",
  "checklist_id": "site_plan",          # matches id in adu_checklist.yaml
  "title": "Site Plan",
  "description": "...",
  "severity": "critical" | "high" | "medium",
  "status": "present" | "missing" | "ambiguous",
  "evidence": "filename p.N — reason",  # or null
  "confidence": 0.0–1.0
}
```

---

## Processing Logic

### Step 1 — Build corpus
Concatenate all page texts + sheet titles into a single lowercase string used for keyword scanning.

### Step 2 — Evaluate conditional applicability
For each conditional checklist item, determine whether its condition applies:

| Condition | Evaluation method |
|---|---|
| `permit_type == 'jadu'` | Direct comparison to `classified_permit_type` |
| `attached_adu or garage_conversion` | `classified_permit_type` + "attached" keyword |
| `detached_new_construction` | Keyword scan for "detached" + "new construction" |
| `new_address_needed` | Keyword scan for "new address", "address assignment" |
| `utility_capacity_required` | Keyword scan for "water flow", "sewer service" |
| `hillside_or_soil_review_required` | Keyword scan for "hillside", "slope", "soils" |
| `new_construction or structural_modifications` | Keyword scan for "structural", "new construction" |
| `mep_scope_required` | Keyword scan for "mechanical", "electrical", "plumbing" |

Result: `"applies"` → check for document. `"does_not_apply"` → skip. `"unknown"` → check but soften any MISSING to AMBIGUOUS.

### Step 3 — Three deterministic tiers (no LLM)

**Tier 1 — Form number match** (confidence 0.95)  
Only for items with a `form_number` field. Checks if the form number appears in `state.detected_forms` (set by ingestion from page-level vision/text classification).

```
item.form_number in state.detected_forms → PRESENT
```

**Tier 2 — Sheet type match** (confidence 0.85)  
Only for items with `plan_sheet: true`. Checks if any page was classified as the expected sheet type.

| Checklist item | Expected `sheet_type` values |
|---|---|
| `site_plan` | `site_plan` |
| `floor_plan` | `floor_plan` |
| `building_elevations` | `elevation` |
| `structural_sheets` | `structural` |
| `mep_sheets` | `mechanical`, `electrical`, `plumbing` |

**Tier 3 — Alias keyword scan** (confidence 0.45–0.75)  
Searches the full corpus for each alias defined in the checklist YAML. Multiple alias hits increase confidence. Items below `CONFIDENCE_THRESHOLD` (0.60) go to the LLM pass.

### Step 4 — LLM batch (single Claude Sonnet call)

All items unresolved after tiers 1–3 are batched into **one API call**. The prompt includes:
- Unresolved item names and aliases
- Detected forms and sheet index
- Up to 15 pages × 400 chars of page text

Claude returns `{checklist_id, status, evidence, confidence}` for each.

### Step 5 — Build Findings

Each resolved item becomes a `Finding`. Conditional items where applicability is `"unknown"` have any MISSING finding softened to AMBIGUOUS.

Items evaluated as `"does_not_apply"` produce **no finding** (kept out of the report).

---

## Tools Used (`tools/checklist_tools.py`)

| Tool | Tier | Description |
|---|---|---|
| `load_adu_checklist` | — | Loads `adu_checklist.yaml` |
| `match_by_form_number` | 1 | Checks `detected_forms` list |
| `match_by_sheet_type` | 2 | Checks page `sheet_type` classifications |
| `match_by_aliases` | 3 | Keyword scan of corpus against item aliases |
| `evaluate_condition` | Pre | Determines conditional applicability |
| `build_corpus` | Pre | Builds full-text corpus from all pages |

---

## Configuration

| Constant | Default | Description |
|---|---|---|
| `CONFIDENCE_THRESHOLD` | `0.60` | Min confidence from deterministic tiers to skip LLM |
| `LLM_CHARS_PER_PAGE` | `400` | Chars per page sent to LLM batch call |
| `LLM_MAX_PAGES` | `15` | Max pages included in LLM batch prompt |
| `MODEL` | `claude-sonnet-4-6` | Model for LLM batch classification |

---

## Checklist Source

`data/checklists/adu_checklist.yaml` — 15 items total:

**Always required (7):** ADU Universal Checklist, Form 312, Title 24, CalGreen, Site Plan, Floor Plan, Elevations

**Conditional (8):** Form 313 (JADU only), Form 302 (new address), ADU Plan Requirements Worksheet, Water Flow Letter, Fire Separation docs, Geotechnical Report, Structural Sheets, MEP Sheets

---

## Expanding to New Permit Types

To add a checklist for a new permit type (e.g. kitchen remodel):
1. Add `data/checklists/kitchen_remodel_checklist.yaml` in the same schema
2. Load the correct checklist based on `classified_permit_type` at the top of `run()`
3. Extend `PLAN_SHEET_TYPE_MAP` and `CONDITION_SIGNALS` in `checklist_tools.py` as needed
