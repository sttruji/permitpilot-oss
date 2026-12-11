# Plan Consistency Agent

## Purpose

Finds cross-sheet and cross-document conflicts in the uploaded plan set. Distinct from
the Field Validator (which extracts and normalises field values) — this agent asks:
does the plan set hang together internally?

**Graph position:** `site_plan → plan_consistency → report_generation`

## Analysis Strategy

### Tier 1 — Deterministic sheet-index checks

No LLM. Compares the sheet index (title strings from the title block) against the
set of pages detected by the ingestion agent.

| Check | Trigger | Severity |
|-------|---------|----------|
| Sheet index present but no plan sheets detected | sheet_index non-empty and zero plan-type pages found | high |
| Unusually high floor plan count | > 3 floor_plan pages | medium |
| Sheet index far exceeds detected pages | index > 5 and plan pages < index // 2 | medium |

### Tier 2 — LLM cross-sheet text comparison

One Claude Sonnet call. Sends up to 600 characters of text from up to 4 key sheets
(title/cover, floor plan, site plan, elevation) and asks Claude to identify conflicts.

Skipped when fewer than 2 sheet types are available — not enough material to cross-check.

## Finding Types

| Source | Status | Severity |
|--------|--------|----------|
| Tier 1 issue | ambiguous | as detected (high/medium) |
| LLM inconsistency — high severity | inconsistent | high |
| LLM inconsistency — medium/low severity | ambiguous | medium/low |
| No issues found | present | low — "Plan set: internally consistent" |

All findings: `agent="plan_consistency"`, `confidence=0.8`, `checklist_id=None`.

## State Output

| Field | Type | Description |
|-------|------|-------------|
| `consistency_check` | `dict` | `{overall_consistency, issue_count, notes}` |
| `findings` | `list[Finding]` | Appended to shared findings list |
| `agent_log` | `list[str]` | Prefixed `[plan_consistency]` |
| `errors` | `list[str]` | Non-fatal errors |

`overall_consistency` values: `"consistent"` | `"minor_issues"` | `"significant_issues"`
