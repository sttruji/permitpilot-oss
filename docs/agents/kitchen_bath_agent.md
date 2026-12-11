# Kitchen / Bath Agent

**File:** `backend/app/agents/kitchen_bath_agent.py`
**Status:** ✅ Complete (local dev — not pushed to prod)
**Phase:** 7

---

## Purpose

San José kitchen / bathroom remodel orchestrator node. Sits between the Permit Classification Agent and the validation pipeline. One agent serves two registered permit types — `kitchen_remodel` and `bathroom_remodel` — both declared in the workflow registry with `entry_node="kitchen_bath_agent"` and a shared `kitchen_bath_checklist.yaml`.

The agent's core job is encoding San José's **minor vs major remodel split**: in-place like-for-like fixture replacement rides a same-day online permit at SJPermits.org (no plan review), while any wall/framing change, window/door opening change, or relocated/added fixture forces full plan review through SJePlans. Which path a packet is on determines which documents are actually required, so the agent's scope flags feed directly into checklist condition evaluation.

It also scans for the highest-rejection-rate compliance signals on remodel intake: existing-vs-proposed plan distinction, Title 24 §150.0(k) lighting notes, smoke/CO alarms (CRC R314/R315), ventilation (bath fan / range hood), and CALGreen / SB 407 water-fixture notes.

---

## Position in Graph

```
classification → kitchen_bath_agent → missing_document → field_validator → [zoning skipped]
              (when classified_permit_type in {"kitchen_remodel", "bathroom_remodel"})
```

Both workflow specs declare `skip_pipeline_nodes=("zoning",)` — interior remodels don't change use, lot coverage, or setbacks, so the zoning node short-circuits.

Light scans go straight to `risk_scoring`. Deep scans route `zoning-exit → kitchen_bath_plan → policy_retrieval → risk_scoring` (see Deep Scan section below).

---

## Inputs (from PermitReviewState)

| Field | Type | Description |
|---|---|---|
| `classified_permit_type` | `str` | `"kitchen_remodel"` or `"bathroom_remodel"` |
| `all_pages` | `list[PageInfo]` | First 400 chars of each page included in the signal corpus |
| `sheet_index` | `list[str]` | Sheet titles included in the corpus |

---

## Outputs (written back to PermitReviewState)

| Field | Type | Description |
|---|---|---|
| `kb_subtype` | `str` | `kitchen` \| `bathroom` \| `kitchen_and_bath` \| `unknown` — corpus signals first, classifier's split as fallback |
| `kb_remodel_class` | `str` | `major` \| `minor` \| `unknown` — San José routing path implied by the scope |
| `kb_structural_change` | `Optional[bool]` | Wall removal / framing / beam / shear-wall signals detected |
| `kb_fixture_relocation` | `Optional[bool]` | Relocated or added fixture signals (incl. tub-to-shower, island sink, DWV) |
| `kb_window_door_change` | `Optional[bool]` | New / enlarged / infilled window or door opening signals |
| `kb_gas_work` | `Optional[bool]` | Gas line / piping / range / isometric signals |
| `findings` | `list[Finding]` | Informational + concern findings |
| `agent_log` | `list[str]` | Appended log lines |

---

## Processing Logic

1. **Subtype detection** — kitchen vs bathroom signal regexes over the corpus. Both → `kitchen_and_bath`. Neither → trust the classifier's kitchen/bathroom split (the user-declared type normalizes through classification).
2. **Scope flags** — four independent regex scans (structural, fixture relocation, window/door, gas) plus a minor-scope scan (`like-for-like`, `in-kind`, `same location`, `no structural`, ...).
3. **Remodel-class routing** — any of structural / relocation / window-door ⇒ `major`. Otherwise minor-scope signals ⇒ `minor`. Otherwise `unknown`, which produces the high-severity "scope is ambiguous — reviewers cannot route the project" finding (a real intake-rejection cause).
4. **Compliance scans** — absence findings for existing-vs-proposed labels (high), Title 24 lighting (high), smoke/CO (high), ventilation (medium, **subtype-scoped**: bath fan only for bathroom subtypes, range hood only for kitchen subtypes), CALGreen/SB 407 (medium).
5. **Structural-without-engineering** — when `kb_structural_change` is true but no calc/engineer/framing-plan language exists, a high finding flags the gap.

---

## Downstream Wiring

- **`evaluate_condition` (checklist_tools.py)** treats the `kb_*` state flags as authoritative *before* falling back to corpus keyword scans, mirroring the solar `solar_subtype` / `solar_includes_storage` pattern. Special case: `kb_gas_work` condition on a `bathroom` subtype with no gas corpus signal returns `does_not_apply` (bathrooms rarely have gas scope), so the gas-piping checklist item doesn't deduct on bathroom packets.
- **`field_validator.py`** has a `kitchen_remodel` profile (shared by `bathroom_remodel`): address (high) + owner name (medium) + signature (high) required; no APN/sqft requirements; trusted address sheets include forms, cover/title sheets, floor plans, and site plans.
- **`risk_scoring`** weights `kitchen_bath_agent` findings like other type-specialist agents; conditional checklist items with `applicability=unknown` deduct at the standard 0.15× multiplier.

---

## Deep Scan: Kitchen / Bath Floor Plan Agent

**File:** `backend/app/agents/kitchen_bath_plan.py` — vision analog of `solar_site_plan.py`.

Analyzes up to 3 pages with sheet types `floor_plan` / `detail_sheet` / `electrical`, checking the 9 elements remodel reviewers actually look for:

| Element | Severity when absent |
|---|---|
| existing_proposed | critical |
| fixture_layout | critical |
| wall_legend | high |
| dimensions | high |
| electrical_symbols (GFCI, lighting) | medium |
| ventilation_shown (fan / hood) | medium |
| fixture_clearances (WC 15" CL / 24" front, shower 30") | medium |
| scale | medium |
| window_door_tags (incl. tempered glazing per R308.4) | low |

Pages judged `not_a_remodel_plan` (specs, forms, cut sheets) are silently skipped. When no remodel floor plan is found at all, a critical "Remodel floor plan not detected" finding is emitted via safe-default — validated on a guidance-handout packet that ingestion classified as forms (deep score correctly dropped to 17/33 territory).

Deep path also swaps the policy corpus: `chunks_kitchen_bath.json` (15 chunks — minor/major split, CEC 210.8/210.12/210.52, Title 24 §150.0(k)/JA8, CALGreen/SB 407, CRC R314/R315, R308.4 glazing, bath/kitchen ventilation, structural, plumbing clearances, CF1R-ALT) + 12 kitchen/bath queries declared on the WorkflowSpecs.

---

## Test Results (2026-06-11, local)

| Packet | Scan | Score | Notes |
|---|---|---|---|
| `kitchen_remodel_combined.pdf` (3 city handouts merged) | light | 84 | Inflated by alias tier false-positives on instructional text naming documents ("provide structural calcs" → detected) — known adversarial-packet weakness, acceptable for guidance-style packets |
| `bathroom_remodel_lcf.pdf` (LCF handout w/ real existing+proposed drawings) | light | 33 | Correctly flags missing application, scope, structural |
| `bathroom_remodel_lcf.pdf` | deep | 27 | `kitchen_bath_plan` correctly emitted floor-plan-not-detected critical (pages classified as forms); 12/12 policy citations after the max_tokens fix |
| Frontend dropdown value `"Kitchen Remodel"` | light | 84 | Normalization in classification (`strip/lower/space→underscore`) routes correctly |

Real full plan sets for kitchen remodels are not publicly available (unlike solar vendor samples); outreach respondents' packets will inform the next iteration.

---

## Known Weaknesses / Future Expansion

- **Alias-tier false positives on guidance text** — checklist handouts that *name* documents ("submit a window schedule") satisfy tier-3 alias detection. A real fix needs instructional-context detection in `missing_document`; affects all permit types but most visible here because the only public test packets are handouts.
- **Minor-permit advisory only** — the agent flags when a scope may qualify for the SJPermits.org online permit but doesn't alter the checklist; a future `minor` workflow variant could skip plan-set requirements entirely.
- **Gas-to-induction electrical scope** — detected as neither gas work nor (currently) panel/load-calc scope; candidate signal set for the next iteration.
