# ADU Agent

**File:** `backend/app/agents/adu_agent.py`  
**Status:** ✅ Complete  
**Phase:** 1

---

## Purpose

San José ADU-specific orchestrator node. Sits between the Permit Classification Agent and the validation pipeline. Determines the ADU subtype, detects construction type, and scans for key ADU-specific signals before routing to the checklist validators.

In Phase 2, this node will also dispatch to the Zoning Agent and Site Plan Agent based on subtype and project scope.

---

## Position in Graph

```
classification → adu_agent → missing_document → field_validator → report_generation
```

---

## Inputs (from PermitReviewState)

| Field | Type | Description |
|---|---|---|
| `classified_permit_type` | `str` | "adu" \| "jadu" \| "garage_conversion" |
| `all_pages` | `list[PageInfo]` | All extracted pages (text used for signal scanning) |
| `sheet_index` | `list[str]` | Sheet titles (included in corpus) |

---

## Outputs (written back to PermitReviewState)

| Field | Type | Description |
|---|---|---|
| `adu_subtype` | `str` | detached \| attached \| jadu \| garage_conversion |
| `adu_construction_type` | `str` | new_construction \| conversion \| unknown |
| `findings` | `list[Finding]` | Informational ADU-specific findings |
| `agent_log` | `list[str]` | Appended log lines |

---

## Processing Logic

All signal detection uses compiled regex patterns on a lowercase corpus (first 400 chars/page + sheet index). No LLM — fast and free.

### 1. ADU Subtype Detection

| `classified_permit_type` | Logic |
|---|---|
| `jadu` | Subtype = `jadu` (already specific) |
| `garage_conversion` | Subtype = `garage_conversion` (already specific) |
| `adu` | Scan for detached vs attached signals. Default to `detached` when ambiguous (most common San José type). |

**Detached signals:** "detached adu", "detached unit", "backyard cottage/home", "new adu", "new structure", etc.  
**Attached signals:** "attached adu", "interior conversion", "addition to existing/primary", etc.

### 2. Construction Type Detection

| Result | Signals |
|---|---|
| `new_construction` | "new construction", "new adu", "new building", "proposed new" |
| `conversion` | "conversion", "converting existing", "interior remodel", "garage conv" |
| `unknown` | No clear signal — or tied |

`garage_conversion` type always maps to `conversion`.

### 3. Owner Occupancy Signal Scan

Scans corpus for owner occupancy language (e.g., "owner-occupant", "owner will reside", "property owner will occupy"). This is separate from the formal Form 312 check in the Missing Document Agent — it looks for the declaration language anywhere in the packet text.

### 4. Fire Separation Signal (attached / garage_conversion only)

For `attached` or `garage_conversion` subtypes, scans for fire-rated assembly language. If not found, produces a high-severity ambiguous finding.

---

## Findings Produced

| Finding | Status | Severity | Condition |
|---|---|---|---|
| ADU type identified: \<subtype\> | present | low | Always |
| Owner occupancy language detected | present | low | Owner occupancy language found |
| Owner occupancy language not found in packet text | ambiguous | medium | No owner occupancy language found |
| Fire-rated assembly notes detected | present | low | Attached/garage_conversion + fire signal found |
| Fire separation documentation not found | ambiguous | high | Attached/garage_conversion + no fire signal |

---

## State Fields Added

These fields are written to `PermitReviewState` for use by downstream agents and report generation:

| Field | Values |
|---|---|
| `adu_subtype` | `detached` \| `attached` \| `jadu` \| `garage_conversion` |
| `adu_construction_type` | `new_construction` \| `conversion` \| `unknown` |

---

## Phase 2 Expansion

When Phase 2 agents are implemented, this node will:
- Dispatch to the **Zoning Agent** (geocode → parcel → zoning district overlay)
- Dispatch to the **Site Plan Agent** (validate setbacks, north arrow, scale)
- Use `adu_subtype` + `adu_construction_type` to determine which Phase 2 agents to run and in what order
