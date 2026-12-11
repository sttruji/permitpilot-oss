# Garage Conversion Agent — Design Doc

**Status:** ✅ Phase 7 — local 2026-07-02
**Owner:** `backend/app/agents/garage_conversion_agent.py` + `backend/app/agents/garage_conv_plan.py`
**Trigger:** AGENTS.md Phase 7 backlog — "already partly covered by ADU agent; extract as first-class type."

---

## Purpose

The Garage Conversion Agent is the entry node for the `garage_conversion`
permit-type workflow. Garage conversions were previously handled only as
an ADU *subtype* inside the ADU agent; this extraction makes them a
first-class permit type because roughly half of San José garage
conversions are **not** ADUs — they're family rooms, offices, and
bedrooms — and the two paths have opposite requirements:

- **Garage → ADU / JADU:** state law (Gov. Code §66314) *prohibits* the
  city from requiring replacement parking, but the SJ ADU forms
  (Universal Checklist, Form 312 Property Owner Declaration) become
  required documents.
- **Garage → habitable space (non-ADU):** no ADU forms, but SJ Title 20
  Ch. 20.90 requires the site plan to show compliant **replacement
  off-street parking** — the single biggest Planning-desk bounce for
  these submittals.

The ADU agent still detects garage conversions as an ADU subtype when a
packet is classified `adu`; this agent owns the workflow when the packet
itself is classified `garage_conversion`.

The agent's job is to:

1. Detect the **conversion use** (`adu` | `jadu` | `habitable_space` |
   `unknown`) — the biggest routing split in the workflow.
2. Set the scope flags consumed by `evaluate_condition` for
   conditional-checklist items: `gc_is_adu`, `gc_partial_garage_remains`,
   `gc_has_bedroom`, `gc_new_plumbing`, `gc_raised_floor`,
   `gc_structural_modifications`.
3. Run the high-rejection signal scans that drive the top
   garage-conversion corrections (see Findings below).

---

## Graph position

```
classification → garage_conversion_agent → missing_document → field_validator → zoning
  → (light)  → risk_scoring → report_generation
  → (deep)   → garage_conv_plan → policy_retrieval → risk_scoring → report_generation
```

Zoning is NOT skipped — `WorkflowSpec.skip_pipeline_nodes=()`. A non-ADU
conversion changes the parking count on the parcel, so the zoning lookup
stays in the topology. The `route_after_zoning` conditional edge
dispatches deep + garage_conversion → `garage_conv_plan`, which feeds
`policy_retrieval` (skipping `plan_consistency`, like solar / kitchen-bath
/ decks — conversion sheet conventions don't map onto the ADU
title/floor/site/elevation cross-check).

---

## Inputs (from `PermitReviewState`)

| Field | Source | Notes |
|-------|--------|-------|
| `all_pages` | ingestion | Page text (first 400 chars/page) + sheet_type used for signal scans |
| `sheet_index` | ingestion | Sheet titles concatenated into corpus |
| `classified_permit_type` | classification | Must equal `"garage_conversion"` for the agent to fire |
| `review_id` | API | Echoed into Anthropic calls for cost logging (deep tier only) |

The entry agent does NOT make LLM calls. All signal detection is regex /
phrase based (JADU checked before ADU so Form 313 packets don't get
mislabeled; `is_adu` is true for both).

---

## Outputs (partial state update)

| Field | Type | Meaning |
|-------|------|---------|
| `gc_conversion_use` | `adu \| jadu \| habitable_space \| unknown` | JADU signals win over ADU signals; habitable-room language is the non-ADU fallback |
| `gc_is_adu` | `bool` | True for both adu and jadu — drives the parking / ADU-forms fork |
| `gc_partial_garage_remains` | `bool` | "garage to remain" / partial / tandem language — triggers R302.6 separation |
| `gc_has_bedroom` | `bool` | Sleeping-room language — triggers R310 egress conditional |
| `gc_new_plumbing` | `bool` | Bathroom / kitchenette / laundry / DWV language. Forced True when ADU (ADUs always add plumbing) |
| `gc_raised_floor` | `bool` | Sleepers / joists-over-slab / new subfloor / crawl space |
| `gc_structural_modifications` | `bool` | Shear wall / beam / new opening / holdown signals; forced True when raised_floor |
| `findings` | `list[Finding]` | The high-rejection scan findings (see below) |

---

## Processing logic

### 1. Conversion-use detection
- **JADU** signals: `\bjadu\b`, junior accessory, Form 313.
- **ADU** signals: `\badu\b`, accessory dwelling, granny flat, in-law,
  Form 312, ADU Universal Checklist, kitchenette, new dwelling unit.
- **Habitable-space** signals: family room, bedroom, office, den, rec /
  game / media room, gym, living space, habitable room.
- Precedence: jadu > adu > habitable_space > unknown.

### 2. Findings emitted

Always:
- **Project type identified** — low-severity informational with the
  detected conversion use.

The ADU / non-ADU fork:
- ADU path → low-severity informational: **replacement parking not
  required** (Gov. Code §66314), pointing at the SJ ADU forms instead.
- Non-ADU path with no parking language → **Replacement off-street
  parking not addressed** — high severity (Title 20 Ch. 20.90; Planning
  bounces these before building review starts).

Conditional on partial_garage OR is_adu, when no fire-separation language:
- **Fire separation documentation not detected** — high. Reason text
  adapts: R302.6 (½" gyp walls, ⅝" Type X ceiling, self-closing door)
  for partial conversions; CBC 420.2 1-hour / STC 45 dwelling-unit
  separation for ADUs.

Conditional on has_bedroom, when no egress language:
- **Bedroom egress window language not detected** — high (CRC R310.1 —
  5.0 sq ft net clear at grade; typical garage windows are not
  egress-sized).

Conditional on existing furnace / water heater remaining, when no
combustion-air language:
- **Combustion air not shown** — medium (CMC 701.5 outdoor combustion
  air once the space is enclosed and conditioned).

Conditional on raised_floor, when no durable-wood language:
- **Raised floor without durable/treated wood specification** — medium
  (CRC R317 sleepers/sills, R408.1 underfloor ventilation).

Conditional on slab-cut language, when no post-tension language:
- **Slab cutting shown — verify slab is not post-tensioned** — medium.

---

## Downstream wiring

### `tools/checklist_tools.evaluate_condition`
For `classified_permit_type == "garage_conversion"` the gc state flags
are AUTHORITATIVE (corpus keyword fallback only when a flag is None):

- `gc_is_adu` → applies when True, does_not_apply when False.
- `gc_non_adu` → the inverse fork (named without "not" because condition
  matching is substring-based).
- `gc_fire_separation_required` → applies when partial_garage OR is_adu.
- `gc_has_bedroom`, `gc_new_plumbing`, `gc_structural_modifications` →
  flag authoritative.

### `garage_conversion_checklist.yaml` (17 items)
Always-required: permit application, site/plot plan, floor plan
(existing + proposed), elevations, electrical plan, mechanical/heating
plan, Title 24 CF1R-ALT, smoke/CO note, address/scope consistency.
Conditionals: ADU forms (`gc_is_adu`), replacement-parking exhibit
(`gc_non_adu`), fire-separation details (`gc_fire_separation_required`),
egress window schedule (`gc_has_bedroom`), plumbing plan
(`gc_new_plumbing`), structural calcs (`gc_structural_modifications`).

### `tools/checklist_tools.PLAN_SHEET_TYPE_MAP`
Tier-2 sheet-type matches for `site_plot_plan`,
`floor_plan_existing_proposed`, `electrical_plan`,
`mechanical_heating_plan`, `plumbing_plan`, `structural_calcs`.
(Additive-only: a sheet-type match can flip an item to "present" but a
miss falls through to alias / LLM tiers — verified no cross-type score
regression.)

### `field_validator._PROFILES["garage_conversion"]`
- Required fields: `address` (high), `sqft` (medium — converted area),
  `owner_name` (medium), `signature` (high). No APN.
- `address_trusted_sheet_types`: `{form, cover_page, title_sheet,
  site_plan, floor_plan}`.
- No `adu_type` / `adu_description` summary fields — those belong to the
  ADU workflow's report.

### `risk_scoring._AGENT_WEIGHTS`
- `garage_conversion_agent`: 0.80 (signal scan)
- `garage_conv_plan`: 0.85 (vision LLM)

### Policy corpus
`chunks_garage_conversion.json` — 17 chunks; 13 registry queries
covering §66314 parking, Title 20 replacement parking, R302.5/R302.6 +
CBC 420.2 separation, R303/R304/R305 habitable-room standards, R310
egress, door-infill structural, R317/R408 raised floors, Title 24
CF1R-ALT, CEC 210.8/210.12/210.52, R314/R315 alarms, CMC 701.5
combustion air. All 13 queries verified to hit distinct chunks
(TF-IDF scores 0.10–0.35, 0 misses).

---

## Deep-tier — `garage_conv_plan` vision agent

Analog of `kitchen_bath_plan.py` / `decks_plan.py`. Analyzes up to
**8 pages** from sheet types `{floor_plan, elevation, electrical,
detail_sheet}` using the per-page → aggregate pattern: per-page JSON
verdicts are merged by `_aggregate_findings()` — present-on-any-page
wins, one finding per element with rolled-up page evidence, plus one
summary finding.

### Per-element severity table

| Element | Absent severity | Partial severity | Notes |
|---------|-----------------|------------------|-------|
| `existing_proposed` | critical | high | Existing vs proposed distinction — submission blocker |
| `garage_door_infill` | high | medium | Infill wall framing + foundation curb at the old door opening |
| `room_dimensions` | high | medium | R304/R305 minimum area + ceiling height verification |
| `fire_separation` | medium | low | Rated-assembly callouts (when required, entry agent flags drive severity upstream) |
| `egress_windows` | medium | low | Window schedule with net-clear dimensions |
| `smoke_co_alarms` | medium | low | R314/R315 device locations |
| `electrical_symbols` | medium | low | Receptacle spacing / GFCI / AFCI symbols |
| `insulation_notes` | medium | low | Title 24 wall/ceiling insulation callouts |
| `heating_shown` | medium | low | R303.10 heat source for the new habitable space |
| `scale` | medium | low | |

`not_a_conversion_plan` verdict skips handouts / forms / spec sheets. A
critical "Conversion floor plan not detected" fires when no relevant
sheet pages exist; a high/ambiguous variant fires when all candidate
pages were judged not-a-conversion-plan.

---

## Test results

| Packet | Tier | Score | Notes |
|--------|------|-------|-------|
| `garage_conv_southgate_standard_plan.pdf` (real city standard-plan set) | light | 45/100 | ADU fork correct: adu_forms missing-critical, parking_replacement suppressed, plumbing applies, egress skipped, infill + smoke/CO detected on correct pages. |
| `garage_conv_southgate_standard_plan.pdf` | deep | 36/100 | Submitted as `"Garage Conversion"` — proves display-name normalization. `garage_conv_plan` aggregated evidence across p.3–p.4; all 13 policy citations retrieved; plan_consistency skipped. |

Cross-type regression (light): ADU 54 (baseline 53), solar 76 (76),
bathroom 25 (LLM-tier variance, investigated — additive-only map proven),
decks 97. Deep: ADU 37, solar 69, kitchen 14, decks 89. **Zero garage
findings and zero garage agents in any other type's run.**

---

## Known weaknesses

1. **Alias-tier false positives.** Same inherited weakness as all permit
   types — instructional handouts NAMING a document can satisfy the
   alias scan. See `kitchen_bath_agent.md`.
2. **Conversion-use detection is text-only.** A packet that never says
   "ADU"/"bedroom"/"office" lands in `unknown` and takes the non-ADU
   parking path by default (`gc_is_adu=False`). Conservative — worst
   case is a high-severity ambiguous parking finding the user can
   dismiss.
3. **Replacement-parking adequacy is not checked.** The agent detects
   whether parking is *addressed*, not whether the proposed spaces meet
   Ch. 20.90 dimensional standards. A site-plan vision extension could
   measure this.
4. **Post-tension detection is note-based.** The agent can only see
   whether the plans mention post-tension verification, not whether the
   slab actually is PT (no as-built data source).
5. **Partial-conversion square-footage split is not computed.** When
   part of the garage remains, the agent can't verify the remaining
   parking stall still meets minimum dimensions — same gap as #3.

---

## Future Expansion (Phase 7.5+)

- **Replacement-parking site-plan vision check** — locate the proposed
  parking spaces on the site plan and verify count + dimensions against
  Ch. 20.90 (shared need with the decks setback check).
- **Egress window schedule reader** — extract net-clear width/height/
  sill values from the window schedule and check R310.2.1 arithmetic
  deterministically instead of via LLM judgment.
- **ADU-workflow handoff** — when `gc_conversion_use=adu` and the packet
  is rich enough, optionally run the ADU agent's Form 312 / Universal
  Checklist field checks inline rather than only flagging the documents
  as missing.
- **JADU-specific checklist items** — Form 313 and the owner-occupancy
  deed restriction are currently covered by the generic ADU-forms item;
  a JADU fork would tighten this.
