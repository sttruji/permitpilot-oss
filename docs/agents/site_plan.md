# Site Plan Agent

## Purpose

Analyzes pages classified as site plans for permit-submission completeness. San José
reviewers commonly reject ADU packets for missing setback dimensions, missing north
arrows, and unclear ADU footprints. This agent surfaces those gaps before submission.

**Graph position:** `zoning → site_plan → report_generation`

## Input

Filters `state["all_pages"]` to pages where `sheet_type == "site_plan"`. Processes
up to 2 pages to control API cost. If no site plan pages are found the agent emits
one `critical/missing` finding and exits early.

## Analysis Strategy

### Vision (preferred)

When `image_b64` is present, the full page thumbnail is sent to `claude-sonnet-4-6`
as a base64 image message. Claude assesses each element visually.

### Text fallback

When `image_b64` is absent, the first 1 500 characters of extracted text are sent
with a note that no image is available. Useful when the ingestion agent could not
render a thumbnail.

## 7 Elements Checked

| Element | State keys |
|---------|------------|
| North arrow | `north_arrow` |
| Scale (bar or written) | `scale` |
| Property lines with dimensions | `property_lines` |
| Existing structures labeled | `existing_structures` |
| Proposed ADU footprint | `proposed_adu` |
| All setback dimensions | `setback_dimensions` |
| Street name and driveway | `street_shown` |

Each element is rated `"present"`, `"partial"`, or `"absent"`.
`overall_completeness` is `"complete"`, `"mostly_complete"`, or `"incomplete"`.

## Finding Severity Table

### Summary finding (one per page)

| `overall_completeness` | Severity | Status |
|------------------------|----------|--------|
| `complete` | low | present |
| `mostly_complete` | medium | ambiguous |
| `incomplete` | high | ambiguous |
| `unknown` | medium | ambiguous |

### Per-element absent findings

| Element | Severity |
|---------|----------|
| `setback_dimensions` | critical |
| `proposed_adu` | critical |
| `property_lines` | high |
| `existing_structures` | high |
| `scale` | high |
| `north_arrow` | medium |
| `street_shown` | low |

Partial elements emit one severity level lower than absent, with `status="ambiguous"`.
Present elements produce no finding.

All findings: `agent="site_plan"`, `confidence=0.85`,
`evidence="{filename} p.{page_number}"`.

## State Output

| Field | Type | Description |
|-------|------|-------------|
| `site_plan_check` | `dict \| None` | Full Claude analysis result for the first page analyzed; `{"pages": [...]}` if two pages were analyzed; `{}` if no site plan pages found |
| `findings` | `list[Finding]` | Appended to shared findings list |
| `agent_log` | `list[str]` | Prefixed `[site_plan]` |
| `errors` | `list[str]` | Non-fatal errors |
