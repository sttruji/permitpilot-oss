# Solar Agent

**File:** `backend/app/agents/solar_agent.py`
**Status:** ✅ Complete (local dev)
**Phase:** 7

---

## Purpose

San José solar / storage permit orchestrator node. Sits between the Permit Classification Agent and the validation pipeline. Detects the system subtype (rooftop PV, ground-mount, combined PV + ESS, storage-only), parses system size from text, and surfaces the three highest-rejection-rate concerns for residential solar permits in San José: rapid-shutdown coverage, fire-access pathway, and structural retrofit documentation.

This is the first non-ADU permit type to ship in the pipeline. It exercises the workflow-registry pattern introduced in the Phase 7 architecture refactor — the classification edge routes to `solar_agent` automatically based on the registered `WorkflowSpec(permit_type="solar_storage", entry_node="solar_agent", ...)`.

---

## Position in Graph

```
classification → solar_agent → missing_document → field_validator → zoning
              (when classified_permit_type == "solar_storage")
```

Deep scans continue through `site_plan → plan_consistency → policy_retrieval → risk_scoring → report_generation`. Light scans skip the Phase 2 deep nodes and go straight to `risk_scoring`.

---

## Inputs (from PermitReviewState)

| Field | Type | Description |
|---|---|---|
| `classified_permit_type` | `str` | Must be `"solar_storage"` for this node to run |
| `all_pages` | `list[PageInfo]` | All extracted pages — first 400 chars per page is included in the corpus |
| `sheet_index` | `list[str]` | Sheet titles included in the corpus |

---

## Outputs (written back to PermitReviewState)

| Field | Type | Description |
|---|---|---|
| `solar_subtype` | `str` | `rooftop_pv` \| `ground_mount` \| `combined_pv_ess` \| `storage_only` \| `unknown` |
| `solar_system_size_kw` | `Optional[float]` | Parsed kW DC system size; `None` when no plausible kW value is detected |
| `solar_module_count` | `Optional[int]` | Parsed module / panel count |
| `solar_includes_storage` | `Optional[bool]` | True when battery / ESS signals are detected; consumed by `evaluate_condition` for the `includes_battery_storage` checklist condition |
| `findings` | `list[Finding]` | Informational + concern findings |
| `agent_log` | `list[str]` | Appended log lines |

---

## Processing Logic

All detection uses compiled regex patterns on a lowercase corpus (first 400 chars per page + sheet index). No LLM — fast and free.

### 1. Subtype Detection

Order of decision:

| Result | Trigger |
|---|---|
| `storage_only` | Storage-only signals match (e.g., "battery only", "retrofit battery", "existing pv system") |
| `ground_mount` | Ground-mount signals match AND rooftop signals do not |
| `combined_pv_ess` | Storage signals match AND (rooftop signals match OR no ground-mount signals match) |
| `rooftop_pv` | Rooftop signals match |
| `rooftop_pv` (default) | No clear signal — most common SJ residential subtype, safer default than `unknown` for downstream condition evaluation |

**Rooftop signals:** "rooftop", "roof mount", "roof mounted/array", "composition shingle", "asphalt shingle"
**Ground-mount signals:** "ground mount", "pole mount", "ballasted/ballast foundation", "helical pile", "driven pile"
**Storage signals:** "ESS", "battery storage/system/backup", "energy storage", "Powerwall", "UL 9540", "Li-ion", "LFP", "BESS"
**Storage-only signals:** "battery only", "retrofit battery", "add battery to existing", "existing PV system"

### 2. System Size Extraction

Two regex passes on the corpus:

| Pattern | Filter | Result field |
|---|---|---|
| `(\d+(?:\.\d+)?)\s*kw\s*(?:dc\|ac\|system\|pv\|stc\|rated)?` | Take largest plausible value in `0.5 ≤ v ≤ 100` (residential range) | `solar_system_size_kw` |
| `\b(\d{1,3})\s*(?:modules?\|panels?)\b` | Take largest plausible value in `4 ≤ v ≤ 100` | `solar_module_count` |

The plausibility filters drop obvious false hits — boilerplate ("2500 kW"), fractions ("0.1 kW"), and degenerate counts ("1 panel", "200 panels"). The agent surfaces parsed values as informational findings; nothing gates on accuracy.

### 3. Rapid Shutdown Coverage (high priority)

Scans for NEC 690.12 / rapid shutdown language. RSD is the **#1 rejection reason** for rooftop PV in San José, so the agent reports both directions:

- **Found:** informational `low` finding confirming the language is present — reviewer still verifies the SLD shows the labeled initiator.
- **Not found** (and subtype is not `storage_only`): `high` ambiguous finding flagging the absence.

**RSD signals:** "rapid shutdown", "RSD", "NEC 690.12", "module-level shutdown/rapid", "MLPE", "shutdown initiator"

### 4. Fire-Access Pathway (rooftop only)

For `rooftop_pv` and `combined_pv_ess`, scans for CRC R331 / fire-access pathway language. If absent, produces a `medium` ambiguous finding — reviewers expect the roof plan to show pathways explicitly.

**Pathway signals:** "fire access", "access pathway", "3 ft pathway/setback/access", "CRC R331", "R331", "setback from ridge/hip/eave", "18 in from ridge"

### 5. Structural Retrofit Consideration

The agent defaults to assuming a retrofit unless positive new-construction signals are present (most SJ solar permits are retrofits on existing roofs). If retrofit-likely AND no PE-letter language is found AND subtype is rooftop, produces a `medium` ambiguous finding.

**Retrofit signals:** "existing roof/home/dwelling/structure/residence", "retrofit", "add solar to", "new system on existing"
**New-build signals:** "new construction PV/solar", "new home PV/solar", "part of new construction"
**PE letter signals:** "PE letter", "professional engineer", "structural letter/certification/verification", "engineer's letter", "stamped letter/calc", "roof load letter", "wind uplift calc"

---

## Findings Produced

| Finding | Status | Severity | Condition |
|---|---|---|---|
| System type identified: \<subtype label\> | present | low | Always |
| System size detected: \<kW, modules\> | present | low | Either value parsed |
| Rapid shutdown coverage noted in packet | present | low | RSD language found |
| Rapid shutdown (NEC 690.12) language not detected | ambiguous | high | RSD missing on non-`storage_only` subtype |
| Fire-access pathway language not detected | ambiguous | medium | Rooftop subtype + no pathway signals |
| No structural / PE-letter language detected for retrofit | ambiguous | medium | Retrofit-likely rooftop + no PE letter language |

---

## State Fields Added

| Field | Values |
|---|---|
| `solar_subtype` | `rooftop_pv` \| `ground_mount` \| `combined_pv_ess` \| `storage_only` \| `unknown` |
| `solar_system_size_kw` | `float \| None` — residential range 0.5–100 kW |
| `solar_module_count` | `int \| None` — residential range 4–100 |
| `solar_includes_storage` | `bool \| None` |

---

## Downstream Wiring

The Missing Document Agent loads `solar_checklist.yaml` automatically once `classified_permit_type == "solar_storage"`, via the workflow registry:

```python
WorkflowSpec(
    permit_type="solar_storage",
    entry_node="solar_agent",
    checklist_filename="solar_checklist.yaml",
    display_name="Solar / Storage",
)
```

Conditional checklist items auto-evaluate via `evaluate_condition` against five solar-specific keys registered in `CONDITION_SIGNALS`:

- `includes_battery_storage` — triggers battery spec, install manual, ESS setback diagram
- `retrofit_existing_roof` — triggers structural PE letter
- `ground_mount_installation` — triggers ground-mount foundation engineering
- `concurrent_reroof` — triggers reroof permit application
- `grid_tied_system` — triggers NEM-3 / utility interconnection application

---

## Phase 7+ Expansion

When the next non-ADU permit types ship (kitchen / bath remodel, electrical panel upgrade, addition), they follow this exact pattern:

1. Drop a checklist YAML in `backend/data/checklists/`
2. Write a type-specialist agent (analog of this file)
3. Add a `WorkflowSpec` to `workflows.py`
4. Register the entry node in `graph.py` via `register_workflow_entry`
5. Add condition signals to `CONDITION_SIGNALS` (if the checklist has type-specific conditional items)

The classification keyword tables in `classification.PERMIT_KEYWORDS` already recognize all of these types — the bottleneck is the type-specialist work, not the routing.
