# Solar Site / Roof Plan Agent

**File:** `backend/app/agents/solar_site_plan.py`
**Status:** ✅ Complete (local dev — Phase 7 deep scan piece 2 of 2)
**Phase:** 7

---

## Purpose

The deep-scan equivalent of `site_plan.py` for the Solar / Storage workflow. Runs vision-LLM analysis of pages most likely to contain the roof plan / array layout (and, for ground-mount packets, the ground-mount site plan). Replaces the ADU-shaped `site_plan` agent on the solar deep-scan path so its ADU-specific checks (ADU footprint, setback-to-property-line dimensions, existing-structures labeling) don't false-flag on solar packets.

The solar element schema is materially different from ADU:
- Solar reviewers don't check setback-to-property-line for rooftop arrays — the array sits on an existing roof.
- They DO check fire-access pathways (CRC R324 / CFC 605.11) and module/array layout, which the ADU agent has no concept of.
- For ground-mount subtype the schema shifts to property-line setbacks, foundation locations, and perimeter fencing for high-voltage systems.

---

## Position in Graph

```
classification → solar_agent → missing_document → field_validator
              → zoning (skipped via WorkflowSpec.skip_pipeline_nodes)
              → [conditional on scan_type + permit_type]
                  light → risk_scoring
                  deep + permit_type==solar_storage → solar_site_plan
              → policy_retrieval (uses chunks_solar.json corpus)
              → risk_scoring → report_generation
```

Note: solar deep skips `plan_consistency` entirely. The ADU plan-consistency agent's sheet vocabulary (title / floor / site / elevation) doesn't match solar plan-sheet conventions (PV 1.0 cover / PV 3.x site+roof / PV 4.x electrical), so it would mostly no-op on solar packets. If a future solar packet shows enough cross-sheet signal to warrant a consistency check, a `solar_plan_consistency.py` analog can slot in here.

---

## Inputs (from PermitReviewState)

| Field | Type | Description |
|---|---|---|
| `classified_permit_type` | `str` | Must be `"solar_storage"` for this node to be routed to |
| `solar_subtype` | `str` | Drives the system prompt selection — `rooftop_pv` / `combined_pv_ess` use the rooftop schema; `ground_mount` uses the ground-mount schema; `storage_only` short-circuits |
| `all_pages` | `list[PageInfo]` | Pages with sheet_type in {site_plan, detail_sheet, electrical} are candidates |
| `review_id` | `str` | Forwarded to call_claude for cost / usage tracking |

---

## Outputs (written back to PermitReviewState)

| Field | Type | Description |
|---|---|---|
| `site_plan_check` | `dict` | `{"pages": [{...per-page analysis...}]}` — full per-page LLM verdict |
| `findings` | `list[Finding]` | Summary + per-element findings (see below) |
| `agent_log` | `list[str]` | Appended log lines |

---

## Processing Logic

### 1. Storage-only short-circuit

If `solar_subtype == "storage_only"`, the agent returns immediately with an empty findings list. ESS-only retrofits don't have an array layout to analyze; the ESS-setback checks live in `missing_document` (with the `ess_setback_diagram` checklist item) and in the policy citations.

### 2. Candidate page selection

Selects pages with `sheet_type` in `{"site_plan", "detail_sheet", "electrical"}` that have either a base64 PNG thumbnail or non-empty text. Capped at the first 3 candidates to keep cost bounded — most packets have one true roof-plan page and a few false-positive candidates.

### 3. Per-page vision analysis

Each candidate page goes to Claude Sonnet with the rooftop-vs-ground-mount system prompt:

**Rooftop schema (9 elements):**
- `fire_access_pathway` (high) — CRC R324 / CFC 605.11 — 3 ft along ridges, 18 in from ridge
- `array_layout` (critical) — modules drawn on roof outline with row/column structure
- `module_attachment` (medium) — mounting points or rail layout visible
- `rsd_initiator_labeled` (high) — NEC 690.12 rapid-shutdown switch labeled
- `equipment_locations` (medium) — inverter / disconnects / meter
- `array_boundary` (medium) — for NEC 690.12 rapid-shutdown compliance
- `module_dimensions` (low) — called out at least once
- `scale` (medium) — bar or written
- `north_arrow` (low)

**Ground-mount schema (same field names, different criteria):**
- `fire_access_pathway` → reused as "perimeter access" (3 ft service path around array)
- `array_layout` → ground-mount panel layout
- `module_attachment` → foundation/footing locations
- `equipment_locations` → inverter pad and conduit run
- Property-line setbacks tracked under `array_boundary`

Each element is rated `present` | `partial` | `absent`. The agent also returns `overall_completeness` (`complete` | `mostly_complete` | `incomplete` | `not_a_roof_plan`) — `not_a_roof_plan` is the LLM telling us this page is a datasheet / SLD / notes sheet and shouldn't be scored against the roof-plan schema.

### 4. Findings generation

- One **summary finding** per analyzed page (low / medium / high severity depending on overall_completeness), unless the page is judged `not_a_roof_plan` in which case it's silently skipped.
- One **per-element finding** for every `absent` or `partial` value, severity per the absent/partial severity tables above.
- If all candidate pages were judged `not_a_roof_plan`, a `high` "Roof plan / array layout not identifiable in packet" finding is emitted so the reviewer knows the array layout couldn't be verified.

### 5. Vision-or-text fallback

The page is sent with its base64 PNG thumbnail when available. When the thumbnail is missing (some scan-only PDFs), the agent falls back to a text-only prompt with the first 1500 characters of extracted text. The text-only path is less reliable for "did the array layout get drawn" type checks but still catches missing labels, scale callouts, and explicit setback dimensions.

---

## Findings Produced (typical solar packet)

| Finding | Status | Severity | Condition |
|---|---|---|---|
| Roof plan: complete | present | low | overall_completeness=complete |
| Roof plan: minor items to review | ambiguous | medium | overall_completeness=mostly_complete |
| Roof plan: incomplete — reviewers may request corrections | ambiguous | high | overall_completeness=incomplete |
| Roof plan: fire-access pathway not shown | missing | high | CRC R324 pathway not visible |
| Roof plan: PV array layout not shown | missing | critical | module layout not drawn |
| Roof plan: RSD initiator location not labeled | missing | high | NEC 690.12 switch not called out |
| Roof plan: \<element\> unclear / partially defined | ambiguous | low–medium | element=partial |
| Roof plan / array layout not identifiable in packet | ambiguous | high | All candidate pages judged not_a_roof_plan |

---

## State Fields Used

Reads `classified_permit_type` and `solar_subtype` directly. The solar_subtype field is populated by `solar_agent.run()` earlier in the pipeline, so the routing dependency is straightforward (solar_agent always runs before this node on the solar workflow path).

---

## Why Skip `plan_consistency` for Solar?

The ADU `plan_consistency` agent (Tier 1 deterministic sheet-index check + Tier 2 LLM cross-sheet text comparison) is tuned for ADU sheet conventions: it expects `title_sheet`, `floor_plan`, `site_plan`, `elevation` headings and cross-checks dimensions across them. Solar packets use different conventions — Planet Plan Sets style PV 1.0 (cover) / PV 3.0 (site+roof) / PV 4.0 (electrical) — and the relevant cross-sheet checks (SLD module count vs datasheet vs roof plan count, inverter rating vs panel busbar, system size in kW across cover and CF-1R) are different consistency questions entirely. Rather than have plan_consistency emit noise on solar packets, the graph routes solar deep directly from `solar_site_plan` → `policy_retrieval`.

If those cross-checks become important enough to warrant a dedicated agent (Phase 7.5 candidate), `solar_plan_consistency.py` can slot into the edge.

---

## Future Expansion

| Item | Notes |
|---|---|
| `solar_sld.py` — vision-check the single-line diagram | Verify RSD switch on SLD, disconnect placements, conductor sizing callouts, grounding diagram, 120% rule calc visible. Defer until score signal warrants. |
| `solar_plan_consistency.py` — solar cross-sheet | Module count agreement: SLD vs roof plan vs module datasheet count vs Title 24 CF-1R. Inverter rating agreement: SLD vs inverter datasheet vs CF-1R. |
| Ground-mount-specific schema refinements | Current schema reuses field names with reinterpreted meanings; a dedicated ground-mount schema (foundation type, perimeter fencing, equipment-pad construction) would be more accurate when ground-mount permits start landing. |
