# Addition Agent — Design Doc

**Status:** ✅ Phase 7 — local 2026-07-06
**Owner:** `backend/app/agents/addition_agent.py` + `backend/app/agents/addition_plan.py`
**Trigger:** AGENTS.md Phase 7 backlog — "Additions."

---

## Purpose

The Addition Agent is the entry node for the `addition` permit-type
workflow. Additions are the widest-scope residential type in the catalog
— a single project touches zoning (setbacks / lot coverage / FAR),
structural (SDC D2 lateral), energy (§150.2(a) / CF1R-ADD), life-safety
(R310 egress, R314/R315 alarms, the 3,600 sq ft sprinkler threshold),
and electrical (210.12 / 210.52). Two routing forks drive the review:

- **City service level:** additions **under 500 sq ft** (single-story,
  conventional construction) may qualify for Over-the-Counter review;
  **500 sq ft and over — or any second story** — go through the
  Residential Service with full SJePlans plan review.
- **Planning overlay:** a **Single-Family House Permit (SFHP)** is
  required at >30 ft or beyond 2 stories, FAR > 0.45, riparian
  proximity, Historic Resources Inventory listing, or ≥10,000 sq ft
  impervious surface. Second-story additions get **administrative**
  approval only when the second story is ≤60% of the first floor
  (including attached garage) AND sits 10 ft behind the front setback.

The agent's responsibilities:

1. Detect the **subtype** (`second_story` | `single_story` |
   `sunroom_enclosure` | `unknown`) plus **addition** and **total**
   square footage.
2. Set the scope flags consumed by `evaluate_condition`:
   `add_structural_calcs_required`, `add_sfhp_required`,
   `add_sprinklers_triggered`, `add_new_bedroom`, `add_new_plumbing`.
3. Run the high-rejection signal scans (see Findings below).

---

## Graph position

```
classification → addition_agent → missing_document → field_validator → zoning
  → (light) → risk_scoring → report_generation
  → (deep)  → addition_plan → policy_retrieval → risk_scoring → report_generation
```

Zoning is **NOT** skipped — `WorkflowSpec.skip_pipeline_nodes=()`.
Additions change the footprint, so setbacks, the 40% R-1-8 lot-coverage
cap, height, and FAR all move (same rationale as decks and garage
conversions, opposite of rooftop solar / panel upgrades). Deep tier
routes zoning-exit → `addition_plan` → `policy_retrieval` (skipping ADU
`plan_consistency`).

---

## Inputs (from `PermitReviewState`)

| Field | Source | Notes |
|-------|--------|-------|
| `all_pages` | ingestion | Page text (first 400 chars/page) used for signal scans |
| `sheet_index` | ingestion | Sheet titles concatenated into corpus |
| `classified_permit_type` | classification | Must equal `"addition"` |
| `review_id` | API | Echoed into Anthropic calls for cost logging (deep tier only) |

The entry agent makes NO LLM calls. All detection is regex / phrase
based.

---

## Outputs (partial state update)

| Field | Type | Meaning |
|-------|------|---------|
| `add_subtype` | `second_story \| single_story \| sunroom_enclosure \| unknown` | Priority: second_story > single_story > sunroom_enclosure |
| `add_addition_sqft` | `int \| None` | Parsed addition area (max match wins, bounds 50–20,000) |
| `add_total_sqft` | `int \| None` | Parsed total dwelling area — drives the sprinkler trigger |
| `add_second_story` | `bool` | Second-story language present |
| `add_new_bedroom` | `bool` | Bedroom / sleeping room / master suite language |
| `add_new_plumbing` | `bool` | Bathroom / kitchen / laundry / wet bar / DWV language |
| `add_structural_calcs_required` | `bool` | second_story OR engineered language (lateral analysis, shear wall, moment frame, holdown) |
| `add_sfhp_required` | `bool` | SFHP / third story / riparian / Historic Resources Inventory / FAR-exceed language |
| `add_sprinklers_triggered` | `bool \| None` | **Tri-state:** total > 3,600 → True; total ≤ 3,600 → False; total unknown → None (condition falls to corpus scan) |
| `findings` | `list[Finding]` | The signal-scan findings (below) |

### Square-footage parsing

Three addition-area regexes ("(N) sq ft addition", "addition of N sq
ft", "new/proposed addition … N sq ft") and two total-area regexes
("total floor/living area … N", "N sf total"). All matches are
sanity-bounded to **50–20,000** so page numbers and code sections never
register; the **max** match wins. Total sqft feeding the tri-state
sprinkler flag is the one numeric value with a hard code consequence
(NFPA 13D whole-house), which is why unknown maps to `None` rather than
`False` — the checklist conditional then falls back to the corpus scan
instead of silently suppressing the item.

---

## Findings emitted

Always:
- **Project type identified** — low-severity informational with subtype
  + parsed sqft.

The service-level fork (when addition sqft parsed):
- <500 sq ft and not second-story → **May qualify for Over-the-Counter
  review** (low, informational — "OTC changes the queue, not the
  submittal").
- Otherwise → **Full plan review required (Residential Service /
  SJePlans)** (low, informational).

Conditional signal scans (fire when scope is present but documentation
language is absent):
- **Setbacks / lot coverage not addressed** — high. No setback /
  property-line / lot-coverage / FAR language anywhere. The top
  Planning-desk bounce for additions.
- **Second-story addition without structural-calculation language** —
  high. Second-story scope with no lateral / shear-wall / calc language.
  SDC D2 means the existing first story must be checked for the added
  seismic mass.
- **Second story — verify SFHP administrative-approval criteria** —
  medium, always fires on second-story scope. Guidance to show the ≤60%
  ratio calc (garage counts toward the first floor) + 10 ft placement.
- **New bedroom without egress-window language** — high. Bedroom scope
  with no R310 / net-clear / emergency-escape language.
- **Total floor area > 3,600 sq ft — whole-house sprinklers not
  addressed** — high. Fires only when `add_sprinklers_triggered is True`
  and no sprinkler/13D language exists.
- **Existing-vs-proposed distinction not detected** — medium. No
  existing / (E) / demo language — plans showing only the proposed
  state are rejected at plan check.

---

## Downstream wiring

### `tools/checklist_tools.evaluate_condition`
For `classified_permit_type == "addition"` the add_* state flags are
AUTHORITATIVE (corpus keyword fallback only when a flag is None):
`add_structural_calcs_required`, `add_sfhp_required`,
`add_sprinklers_triggered`, `add_new_bedroom`, `add_new_plumbing`.
The tri-state sprinkler flag is the reason the block `break`s to the
corpus scan on None instead of returning. No add_* key is a substring
of another.

### `addition_checklist.yaml` (16 items: 11 baseline + 5 conditional)
Baseline: permit application, site plan w/ setbacks, existing+proposed
floor plans, exterior elevations, foundation plan, framing plan, cross
section, Title 24 CF1R-ADD, smoke/CO alarm note (whole dwelling),
electrical plan (210.12/210.52), CALGreen.
Conditionals: structural calculations (`add_structural_calcs_required`),
SFHP application (`add_sfhp_required`), sprinkler plans/note
(`add_sprinklers_triggered`), egress window schedule (`add_new_bedroom`),
plumbing plan (`add_new_plumbing`).

### `tools/checklist_tools.PLAN_SHEET_TYPE_MAP`
Tier-2 sheet-type matches added: `site_plan_setbacks → site_plan`,
`exterior_elevations → elevation`, `foundation_plan → structural`,
`framing_plan → structural`. (Additive-only — a sheet-type match can
only flip items to "present"; misses fall through to alias/LLM tiers.)

### `field_validator._PROFILES["addition"]`
- Required fields: `address` (high), `sqft` (medium, labeled "Addition
  area (sq ft)"), `owner_name` (medium), `signature` (high).
- `address_trusted_sheet_types`: `{form, cover_page, title_sheet,
  site_plan, floor_plan}`.
- `summary_fields`: address / sqft / date / signature / owner /
  applicant / contractor.

### `risk_scoring._AGENT_WEIGHTS`
- `addition_agent`: 0.80 (signal scan)
- `addition_plan`: 0.85 (vision LLM)

### Classification keywords
"addition" scoring expanded: strong phrases (second-story addition,
single-story addition, room/bedroom/master suite/family room addition,
proposed/home addition, sunroom, patio enclosure, addition to existing)
at 3–4 points; `cf1r-add` at 4 (the Title 24 addition form almost never
appears outside addition packets); bare ` addition ` capped at 1 point
so incidental uses don't win.

### Policy corpus
`chunks_addition.json` — 17 chunks; 16 registry queries covering the
OTC/500 sq ft split, SFHP triggers, the 60% second-story rule, R-1-8
setbacks + 40% lot coverage, the 3,600 sq ft NFPA 13D trigger, Title 24
§150.2(a)/CF1R-ADD, energy-match, HERS, CALGreen, lateral/shear/
holdowns, R403 foundation connection, R310 egress, R314/R315 alarms,
R302.1 fire separation, AFCI 210.12 + 210.52, plan completeness. All 16
queries verified to hit the corpus (0 misses).

---

## Deep-tier — `addition_plan` vision agent

Analog of `garage_conv_plan.py`. Analyzes up to **8 pages** from sheet
types `{floor_plan, elevation, structural, detail_sheet}` using the
per-page → aggregate pattern (present-on-any-page wins, one finding per
element with rolled-up page evidence).

### Per-element severity table (10 elements)

| Element | Absent severity | Partial severity |
|---------|-----------------|------------------|
| `existing_proposed` (existing vs new distinguished) | critical | high |
| `room_dimensions` | high | medium |
| `foundation_detail` (footings, R403 connection to existing) | high | medium |
| `framing_members` (sizes/spans, headers) | high | medium |
| `lateral_bracing` (shear walls, holdowns) | medium | low |
| `elevations_height` (height dimensioned — 30 ft trigger) | medium | low |
| `egress_windows` (R310 in new sleeping rooms) | medium | low |
| `insulation_energy` (envelope values vs CF1R) | medium | low |
| `smoke_co_alarms` (whole-dwelling locations) | medium | low |
| `scale` | medium | low |

`not_an_addition_plan` verdict skips handouts / forms / unrelated
sheets. A critical "no addition plan pages" finding fires when no
candidate pages exist. Partial-title transform maps both "not shown" and
"not distinguished" → "unclear".

---

## Test results

| Packet | Tier | Score | Notes |
|--------|------|-------|-------|
| `addition_poway_room_addition.pdf` (real Poway CA room-addition sample plans, 6pp) | light | 33/100 | classified `addition`; setback + existing/proposed scans behaved |
| `addition_bloomington_handout.pdf` (real Bloomington MN draw-plan handout, 4pp) | light | 27/100 | handout correctly scored low — missing app, calcs, Title 24 |
| `addition_ketchikan_sample_plan.pdf` (real Ketchikan AK drawn plan set, 3pp) | deep | 43/100 | addition_plan vision: existing/proposed unclear, room dimensions unclear, elevations not shown; framing judged present; 16 policy citations |

Low absolute scores reflect that public reference packets are handouts
and sample sets, not full submittals — the agent is correctly
identifying the gap (same pattern as decks).

Cross-type regression (12-scan matrix, vision-enabled deep): ADU 54/41,
solar 76/73, bathroom 33, kitchen 74, decks 97/79, garage 45/40, EP
74/70 — all classified correctly, zero add_* leakage (literal report
grep), zero addition agents/findings in non-addition runs. The ADU deep
delta (41 vs 55 prior) traced to `plan_consistency` LLM variance
(6 cross-sheet conflict findings this run) — no addition-path agent
appears in that report.

---

## Known weaknesses

1. **Alias-tier false positives.** Same inherited weakness as all types
   — a city handout NAMING a document can satisfy the alias scan. See
   `kitchen_bath_agent.md`.
2. **Max-wins sqft parsing conflates numbers.** "1,200 sq ft existing +
   400 sq ft addition" parses the addition regexes correctly, but an
   unlabeled "total 1,600 sq ft" near addition language could inflate
   `add_addition_sqft` and flip the OTC finding. Bounded: both findings
   are low-severity informational.
3. **`_PLUMBING_SIGNALS` includes bare `\bkitchen\b` / `\bbath\b`** —
   a floor-plan label on an EXISTING kitchen sets `add_new_plumbing`
   and requires the plumbing-plan conditional. Conservative direction:
   worst case is one extra "missing" item, not a suppressed one.
4. **60% rule is guidance, not arithmetic.** The agent can't measure
   floor areas, so the SFHP ratio finding always fires on second-story
   scope as medium guidance rather than computing the ratio.
5. **Subtype priority can mask combined scope.** A single-story addition
   with a sunroom classifies `single_story`; sunroom-specific guidance
   is not emitted separately.

---

## Future Expansion (Phase 7.5+)

- **60%-ratio extraction** — parse first/second-floor area callouts and
  compute the administrative-approval ratio deterministically.
- **Lot-coverage arithmetic** — combine parsed lot area + footprint to
  check the 40% cap instead of only detecting the language.
- **CF1R-ADD tier check** — verify the energy form tier (≤300 / ≤700 /
  >700) matches the parsed addition sqft.
- **Window-schedule reader** — extract net-clear dimensions and verify
  R310 compliance (5.7 sq ft / 44" sill) rather than detecting egress
  language.
