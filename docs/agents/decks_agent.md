# Decks Agent — Design Doc

**Status:** ✅ Phase 7 — local 2026-06-28
**Owner:** `backend/app/agents/decks_agent.py` + `backend/app/agents/decks_plan.py`
**Trigger:** Dylan Evans / Dream Build Services customer signal logged 2026-06-08 (see `outreach/customer_feedback.md`).

---

## Purpose

The Decks Agent is the entry node for the `decks` permit-type workflow.
San José decks differ from kitchen/bath and rooftop solar in a key way:
**they DO change zoning compliance** (setbacks + lot coverage when the
walking surface is more than 30" above grade). So the pipeline does NOT
skip the zoning node — zoning is left in the topology and the agent
relies on the corresponding `chunks_decks.json` corpus for zoning policy
citations as well as code-of-construction citations.

The agent's job is to:

1. Classify the deck **subtype** (`attached_dwelling` | `freestanding` |
   `unknown`).
2. Set the scope flags consumed by `evaluate_condition` for
   conditional-checklist items: `deck_elevated`,
   `deck_attached_to_dwelling`, `deck_has_stairs`, `deck_pool_spa`,
   `deck_wui_zone`, plus the computed `deck_needs_engineering` flag.
3. Surface the CRC R105.2 permit-exemption guidance when the packet
   describes a deck that may not need a building permit at all.
4. Run the high-rejection signal scans that drive the top deck plan-check
   corrections — the lateral tension tie (R507.9.2), ledger detail
   (R507.9), footing depth, guardrail post connection, stair illumination
   (R303.7), and G185 / HDG fastener spec (R317.3).

---

## Graph position

```
classification → decks_agent → missing_document → field_validator → zoning
  → (light)  → risk_scoring → report_generation
  → (deep)   → decks_plan → policy_retrieval → risk_scoring → report_generation
```

Zoning is NOT skipped — `WorkflowSpec.skip_pipeline_nodes=()`. The
`route_after_zoning` conditional edge dispatches deep + decks → `decks_plan`,
which feeds `policy_retrieval` (skipping `plan_consistency`, just like
solar and kitchen/bath — deck sheet conventions don't map onto the ADU
title/floor/site/elevation cross-check).

---

## Inputs (from `PermitReviewState`)

| Field | Source | Notes |
|-------|--------|-------|
| `all_pages` | ingestion | Page text + sheet_type used for signal scans |
| `sheet_index` | ingestion | Sheet titles concatenated into corpus |
| `classified_permit_type` | classification | Must equal `"decks"` for the agent to fire |
| `review_id` | API | Echoed into every Anthropic call for cost logging |

The agent does NOT make LLM calls. All signal detection is regex / phrase
based with word-boundary matching for short tokens (no false positives on
short literals like `"r507"` matching inside other text — every CRC
section signal uses an explicit `r\d{3}\.\d` regex).

---

## Outputs (partial state update)

| Field | Type | Meaning |
|-------|------|---------|
| `deck_subtype` | `attached_dwelling \| freestanding \| unknown` | Determined by ledger / band-joist signal vs freestanding signal |
| `deck_elevated` | `bool` | Walking surface > 30" above grade. Derived from explicit height callouts AND from the presence of a guardrail detail (guards almost always imply elevated). |
| `deck_attached_to_dwelling` | `bool` | Ledger present. True when subtype = attached_dwelling. |
| `deck_has_stairs` | `bool` | Any stair/stringer/handrail/riser language. |
| `deck_pool_spa` | `bool` | Hot tub / spa / pool deck — triggers engineered point-load calcs. |
| `deck_wui_zone` | `bool` | Wildland-Urban Interface language detected (R337 / Ch 7A / SFM 12-7A). |
| `deck_needs_engineering` | `bool` | Computed: `elevated OR pool_spa OR retaining_wall`. Drives the engineering-stamp-required conditional. |
| `findings` | `list[Finding]` | The high-rejection scan findings (see below) |

---

## Processing logic

### 1. Subtype detection
- **Attached** signals (any match): `\bledger\b`, `ledger\s+board`,
  `band\s+joist`, `rim\s+joist`, `attached\s+(?:to\s+)?dwelling|house|...`,
  `deck\s+attached`.
- **Freestanding** signals: `\bfreestanding\b`, `free[\s\-]standing`,
  `detached\s+deck`, `stand[\s\-]?alone\s+deck`, doubled posts at house
  side, `6\s*in\s+gap\s+from\s+siding`.
- **Tie-break:** if both fire, attached wins (ledger callout is a stronger
  positive than a freestanding mention, which can appear on post-base
  spec sheets that are sold for both attached and freestanding use).

### 2. Scope flags
- `deck_elevated` = explicit `>30"`, `40"`-`99"` height callouts, `2nd story`
  language, `raised deck`, OR presence of guardrail signals (R312 / 42"
  guard / baluster).
- `deck_has_stairs` = stair / stringer / tread / riser / handrail signals.
- `deck_pool_spa` = hot tub / spa / pool deck / point load / concentrated
  load.
- `deck_wui_zone` = `\bwui\b`, `wildland[\s\-]urban`, `very high fire`,
  `vhfhsz`, R337, Chapter 7A, SFM 12-7A.
- `deck_needs_engineering` = `elevated OR pool_spa OR retaining_signal`.

### 3. Findings emitted
Always:
- **Project type identified** — low-severity informational with the
  identified subtype.
- **Footing depth callout** missing — high severity.
- **Height-above-grade callouts** missing — medium severity.
- **G185 / HDG fastener spec** missing — medium severity (R317.3).

Conditional on attached:
- **R507.9.2 lateral tension tie** missing — **critical** (the top CA
  correction).
- **Ledger bolt schedule + flashing** missing — critical (R507.9).

Conditional on elevated:
- **Guardrail detail** missing — critical (CRC R312.1 California
  amendment, 42").
- **Guardrail post connection detail** missing — high.

Conditional on has_stairs:
- **Stair illumination note (R303.7)** missing — medium.

Conditional on WUI signals present:
- **WUI ignition-resistant material confirmation** — high informational.

Conditional on needs_engineering AND no engineer/calc signal:
- **Engineered design indicators but no engineer stamp** — high.

Special case — CRC R105.2 exemption guidance:
- When subtype = freestanding AND NOT elevated AND NOT has_stairs AND NOT
  pool_spa, emit a medium-severity ambiguous finding pointing out that
  the deck may not need a building permit at all (planning permits may
  still apply).

---

## Downstream wiring

### `tools/checklist_tools.evaluate_condition`
Adds `deck_subtype`, `deck_elevated`, `deck_attached_to_dwelling`,
`deck_has_stairs`, `deck_pool_spa`, `deck_wui_zone`, and
`deck_needs_engineering` as kwargs. For `classified_permit_type == "decks"`:

- `deck_attached_to_dwelling` condition → applies when the flag is True OR
  subtype = attached_dwelling; does_not_apply when subtype = freestanding.
- `deck_has_stairs` → flag is authoritative (True → applies, False →
  does_not_apply).
- `deck_guards_required` → applies when elevated OR has_stairs; doesn't
  apply when both are False.
- `deck_needs_engineering` → flag authoritative.
- `deck_wui_zone` → True → applies; otherwise returns "unknown" (we cannot
  detect WUI mapping from text alone).

When the state flag isn't set (e.g. agent didn't fire or the field is
None), evaluation falls back to corpus keyword scan against
`CONDITION_SIGNALS`.

### `field_validator._PROFILES["decks"]`
- Required fields: `address` (high), `owner_name` (medium), `signature`
  (high). No APN, no sqft.
- Address inconsistency: high. Owner: medium.
- `address_trusted_sheet_types`: `{form, cover_page, title_sheet,
  site_plan}` — explicitly excludes hardware spec / cut sheets so Simpson
  / DeckMaster manufacturer business addresses don't pollute the address
  pool.
- `run_signature_present_finding`: True.
- `summary_fields`: `{address, date, signature, owner_name, applicant,
  contractor}` — keeps Packet Details clean of ADU-only fields
  (`apn`, `sqft`, `adu_type`, `adu_description`).

### `risk_scoring._AGENT_WEIGHTS`
- `decks_agent`: 0.80 (signal scan)
- `decks_plan`: 0.85 (vision LLM)

---

## Deep-tier — `decks_plan` vision agent

Analog of `solar_site_plan.py` and `kitchen_bath_plan.py`. Analyzes up to
3 pages from sheet types `{site_plan, floor_plan, structural,
detail_sheet, foundation, elevation}`.

The system prompt **adapts to context flags** (attached / elevated /
has_stairs) — the schema keys are stable so JSON parsing stays
deterministic, but the human-readable description tells the model which
elements are critical for THIS packet. Elements that legitimately don't
apply (ledger / lateral_tie on freestanding decks; guardrail on
low-profile decks; stair_detail with no stairs) are suppressed from
absent-finding emission via the `suppress_absent` set.

### Per-element severity table

| Element | Absent severity | Partial severity | Notes |
|---------|-----------------|------------------|-------|
| `framing_plan` | critical | high | Joist + beam + post layout — submission blocker |
| `footing_detail` | critical | high | Footing diameter + depth + post base hardware |
| `ledger_detail` | critical | high | Only emitted when attached |
| `lateral_tie_detail` | critical | high | R507.9.2 — only emitted when attached |
| `connection_details` | high | medium | Post-beam, joist hangers, post base |
| `guardrail_detail` | critical | high | Only emitted when elevated |
| `stair_detail` | high | medium | Only emitted when has_stairs |
| `height_callouts` | high | medium | Drives guard-required determination |
| `dimensions` | medium | low | |
| `scale` | medium | low | |

`not_a_deck_plan` verdict skips datasheets / forms / spec sheets cleanly.

A safe-default critical finding fires when no relevant sheet pages were
found at all.

---

## Test results

| Packet | Tier | Score | Notes |
|--------|------|-------|-------|
| `deck_riverton_ut.pdf` (47p — attached + freestanding mix, real Simpson DTTZ + LUS28 callouts) | light | TBD | Verifies attached subtype detection, lateral-tie + ledger detection, footing-depth handling. |
| `deck_riverton_ut.pdf` | deep | TBD | Vision pass against framing/detail sheets; expect ledger + lateral_tie present on the annotated sample. |
| `deck_awc_dca6.pdf` (44p — canonical AWC prescriptive guide, attached + non-ledger sections) | light | TBD | Tests the broad-corpus / canonical-reference case. |
| `deck_sandiego_pds044.pdf` (3p — minimal CA jurisdictional framing plan) | light | TBD | Tests the minimal-submittal case. |

Score updates land here after live runs.

---

## Known weaknesses

1. **Alias-tier false positives.** The third-tier alias scan in
   missing_document matches phrases like "ledger attachment detail" even
   when the page is an instructional handout NAMING the document rather
   than CONTAINING it. Inherited weakness across all permit types — see
   the same note in `kitchen_bath_agent.md`. Mitigated by requiring
   multiple hits before treating a checklist item as resolved.
2. **WUI zone detection is text-only.** The agent can't reliably know
   whether the deck's parcel is in the SJ Fire Department mapped WUI
   zone — only when the packet ITSELF references R337 / Ch 7A / SFM
   12-7A. False negatives are likely on packets in WUI zones that omit
   the required note. Zoning agent's parcel lookup (when it eventually
   adds an SJ WUI layer) would close this gap.
3. **Setback compliance is not structurally checked.** The site_plan
   agent isn't yet wired for deck-specific elements (deck footprint
   distance to property line, lot-coverage calc) — currently relies on
   the zoning agent's general parcel + zoning_district report. A
   `decks_site_plan` agent or extension to `decks_plan` is the natural
   Phase 7.5 work here.
4. **Prescriptive vs engineered span check is keyword-only.** The agent
   marks a deck as needing engineering when it sees elevated/pool/spa/
   retaining language, but cannot evaluate whether stated joist or beam
   spans actually exceed R507 tables. That check needs a structured
   reader against the R507 tables and is deferred.
5. **CRC R105.2 exemption guidance is conservative.** Surfaces as a
   medium-severity ambiguous finding rather than dropping the entire
   packet score, because the agent can't confirm the area is ≤200 sqft
   from text alone (sqft callouts on deck plans are not as standardized
   as on ADU plans).

---

## Future Expansion (Phase 7.5+)

- **Deck SLD-equivalent vision pass** — extend `decks_plan` (or add a
  sibling) to specifically locate the lateral-tie callout in a wall
  section. Currently the LLM judges presence of `lateral_tie_detail`;
  a dedicated single-element pass would catch the specific section-vs-
  plan-view distinction reviewers flag.
- **Footing-table reader** — extract the actual joist/beam span values
  and check against R507 tables to demote the `engineering_required`
  finding from heuristic to deterministic.
- **WUI parcel layer in zoning** — add the SJ Fire Department WUI
  shapefile to the zoning agent so deck packets in mapped WUI zones get
  an authoritative trigger instead of relying on packet self-disclosure.
- **Setback-on-site-plan vision check** — locate the deck-to-property-line
  dimension on the site plan and verify it meets the R-1 5'/20' minimum
  (or the relevant district minimum from the zoning agent's lookup).
