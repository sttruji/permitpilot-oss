# Electrical Panel Upgrade Agent — Design Doc

**Status:** ✅ Phase 7 — local 2026-07-02
**Owner:** `backend/app/agents/electrical_panel_agent.py` + `backend/app/agents/electrical_panel_plan.py`
**Trigger:** AGENTS.md Phase 7 backlog — "Electrical panel upgrades."

---

## Purpose

The Electrical Panel Agent is the entry node for the
`electrical_panel_upgrade` permit-type workflow. Panel upgrades are the
inverse of every other Phase 7 type: **most of them skip plan review
entirely.** A like-for-like replacement or ampacity upgrade in the same
location is an instant online permit at SJPermits.org ("Service
Change/Survey up to 400 Amps" — no plans required), so the failure point
moves from the Planning/Building desk to the field inspection. The
agent's core job is the **permit-path fork**:

- **Instant online path:** same-location replacement/upgrade ≤400A. The
  packet is an equipment spec, not a plan set — the review focuses on
  the inspection-failure items (CEC 230.85 disconnect, 230.67 SPD,
  grounding, load calc).
- **SJePlans plan-review path:** triggered by any of **relocation**,
  **exterior finish alteration** (flush/semi-flush mount into stucco —
  WRB repair per R703), **service over 400A**, or
  **overhead-to-underground conversion**. These need a single-line
  diagram + site plan.

The agent's responsibilities:

1. Detect the **subtype** (`relocation` | `service_upgrade` | `subpanel`
   | `like_for_like` | `unknown`) and the proposed **service ampacity**.
2. Set the scope flags consumed by `evaluate_condition`:
   `ep_relocation`, `ep_ev_charger`, `ep_solar_interplay`,
   `ep_exterior_finish_change`, `ep_load_calc_required`,
   `ep_plan_review_required`.
3. Run the high-rejection signal scans (see Findings below).

---

## Graph position

```
classification → electrical_panel_agent → missing_document → field_validator
  → (light)  → risk_scoring → report_generation
  → (deep)   → electrical_panel_plan → policy_retrieval → risk_scoring → report_generation
```

Zoning IS skipped — `WorkflowSpec.skip_pipeline_nodes=("zoning",)`.
Replacing or relocating service equipment on the same parcel changes no
setback, lot-coverage, or use determination (same rationale as rooftop
solar); the instant-vs-plan-review fork is handled by the agent's state
flags, not a zoning lookup. Deep tier routes zoning-exit →
`electrical_panel_plan` → `policy_retrieval` (skipping ADU
`plan_consistency`).

---

## Inputs (from `PermitReviewState`)

| Field | Source | Notes |
|-------|--------|-------|
| `all_pages` | ingestion | Page text (first 400 chars/page) used for signal scans |
| `sheet_index` | ingestion | Sheet titles concatenated into corpus |
| `classified_permit_type` | classification | Must equal `"electrical_panel_upgrade"` |
| `review_id` | API | Echoed into Anthropic calls for cost logging (deep tier only) |

The entry agent makes NO LLM calls. All detection is regex / phrase
based.

---

## Outputs (partial state update)

| Field | Type | Meaning |
|-------|------|---------|
| `ep_subtype` | `relocation \| service_upgrade \| subpanel \| like_for_like \| unknown` | Priority: relocation > service_upgrade > subpanel > like_for_like |
| `ep_new_service_amps` | `int \| None` | Max standard service size found in the packet (see amp parsing below) |
| `ep_relocation` | `bool` | Relocation language — the strongest plan-review trigger |
| `ep_ev_charger` | `bool` | EV / EVSE / charger / 625.4x language |
| `ep_solar_interplay` | `bool` | PV / backfeed / ESS / 705.12 language |
| `ep_exterior_finish_change` | `bool` | Stucco / flush-mount / WRB / R703 language |
| `ep_load_calc_required` | `bool` | ev_charger OR added-load language (ADU, heat pump, induction, spa, electrification) |
| `ep_plan_review_required` | `bool` | relocation OR exterior_finish OR undergrounding OR amps > 400 |
| `findings` | `list[Finding]` | The high-rejection scan findings (below) |

### Ampacity parsing

`_AMP_RE` = `\b(\d{2,3})\s*[\-]?\s*a(?:mps?|mperes?)?\b` — matches
"200 amp", "200-amp", "200A", "400a" (drawings usually use the bare "A"
suffix). Matches are filtered through `_SERVICE_AMP_SIZES`
`{100, 125, 150, 175, 200, 225, 320, 400, 600}` so branch-breaker and
conductor callouts (15/20/30/50) never register. **Two distinct standard
sizes in one packet is itself a service-upgrade signal** ("100 amp panel
… 200 amp service" → {100, 200} → upgrade); the proposed service is
taken as the max.

---

## Findings emitted

Always:
- **Project type identified** — low-severity informational with the
  detected subtype + ampacity.

The permit-path fork:
- Plan-review triggers present → **Plan review required — not eligible
  for instant online permit** (medium), listing the specific triggers.
- like_for_like / service_upgrade with no trigger → **Eligible for
  instant online permit (SJPermits.org)** (low, informational).

Conditional signal scans (fire when the scope signal is present but the
documentation language is absent):
- **EV charger scope without load-calculation language** — high. SJ
  requires the CEC 220.83/220.87 calc for EVSE when the existing panel
  is ≤125A; inspectors may demand it on any upgrade adding load.
- **Outdoor emergency disconnect (CEC 230.85) not addressed** — medium.
  Fires on interior-panel language (garage/hallway/closet) with no
  disconnect / meter-main language. The most-missed 2023-cycle item.
- **Solar backfeed present — 120% busbar check not shown** — medium.
  Solar/ESS language with no 705.12 / 120% / busbar language.
- **Service relocation without PG&E coordination language** — high.
  Relocation with no PG&E / Your Projects / meter release / Greenbook
  language. PG&E must approve the new meter location (48"–75" to
  center) before the city finalizes.

---

## Downstream wiring

### `tools/checklist_tools.evaluate_condition`
For `classified_permit_type == "electrical_panel_upgrade"` the ep state
flags are AUTHORITATIVE (corpus keyword fallback only when a flag is
None): `ep_load_calc_required`, `ep_plan_review_required`,
`ep_relocation`, `ep_ev_charger`, `ep_solar_interplay`,
`ep_exterior_finish_change`. The permit-path fork must not be decided by
loose corpus keywords ("solar" on an unrelated flyer, "stucco" in a
general-notes block). No ep_* key is a substring of another.

### `electrical_panel_checklist.yaml` (13 items)
Always-required (7): permit application, panel/equipment spec,
emergency-disconnect note (230.85), surge-protection note (230.67),
grounding & bonding notes, smoke/CO self-certification, PG&E
coordination.
Conditionals (6): load calculation (`ep_load_calc_required`),
single-line diagram (`ep_plan_review_required`), site plan
(`ep_relocation`), EV circuit details (`ep_ev_charger`), solar backfeed
calc (`ep_solar_interplay`), exterior finish detail
(`ep_exterior_finish_change`).

> YAML gotcha discovered here: numeric aliases like `230.85` must be
> quoted or PyYAML parses them as floats and `match_by_aliases` throws a
> pydantic `string_type` ValidationError.

### `tools/checklist_tools.PLAN_SHEET_TYPE_MAP`
Tier-2 sheet-type matches: `single_line_diagram → electrical`,
`site_plan → site_plan`. (Additive-only, same contract as other types.)

### `field_validator._PROFILES["electrical_panel_upgrade"]`
- Required fields: `address` (high), `owner_name` (medium) ONLY — no
  APN, no sqft, no signature blocker (`run_signature_present_finding=False`).
  Instant-online packets are equipment specs, not signed applications.
- `address_trusted_sheet_types`: `{form, cover_page, title_sheet,
  site_plan}` — panel cut sheets list manufacturer addresses (Square D,
  Eaton, Siemens), so the address pool stays on packet-authored sheets.

### `risk_scoring._AGENT_WEIGHTS`
- `electrical_panel_agent`: 0.80 (signal scan)
- `electrical_panel_plan`: 0.85 (vision LLM)

### Policy corpus
`chunks_electrical_panel.json` — 19 chunks; 15 registry queries covering
the instant-online vs SJePlans fork, CEC 110.26 working clearance,
PG&E Your Projects / Greenbook meter height, 230.85 emergency
disconnect, 230.67 SPD, grounding electrode system (25-ohm single-rod
test), bonding + intersystem termination, AFCI 210.12 on
modified/extended circuits, 110.3(B) listed breakers + 408.4 circuit
directory, busbar/AIC ratings, 220.83/220.87 load calcs, 625.41/625.42
EVSE 125%, 705.12 120% rule, smoke/CO self-certification.

---

## Deep-tier — `electrical_panel_plan` vision agent

Analog of `decks_plan.py` / `garage_conv_plan.py`. Analyzes up to
**8 pages** from sheet types `{electrical, site_plan, elevation,
detail_sheet}` using the per-page → aggregate pattern.

**Diagram-page sweep (new with this type):** single-line diagrams are
usually pure vector drawings with zero extractable text, so the page
classifier labels them `unknown` and the sheet-type filter would drop
them. After the normal candidate pass, the agent sweeps in text-free
pages (`sheet_type in ("unknown","")`, has `image_b64`, <200 chars of
text) as likely diagrams, up to the page cap. This is how the Scottsdale
test packet's SLD pages (p.4–8) get analyzed.

### Per-element severity table (9 elements)

| Element | Absent severity | Partial severity |
|---------|-----------------|------------------|
| `equipment_rating` (busbar / main / AIC / voltage) | high | medium |
| `breaker_schedule` (circuit directory, AFCI/GFCI identified) | high | medium |
| `grounding_bonding` (GES, GEC per 250.66, bonding) | high | medium |
| `single_line_diagram` | medium | low |
| `emergency_disconnect` (230.85) | medium | low |
| `surge_protection` (230.67) | medium | low |
| `service_location` (110.26 clearance, meter 48"–75") | medium | low |
| `load_calculation` (220.83/220.87) | medium | low |
| `pge_coordination` | medium | low |

`not_an_electrical_plan` verdict skips forms / handouts / unrelated
sheets. A critical "no electrical plan pages" finding fires when no
candidate pages exist; medium/high ambiguous variants fire when
candidates existed but none were judged electrical submittal content.

---

## Test results

| Packet | Tier | Score | Notes |
|--------|------|-------|-------|
| `panel_riverside_service_upgrade.pdf` (real Riverside CA checklist, no-plans path) | light | 74/100 | service_upgrade subtype, instant-permit finding, 200A parsed |
| `panel_santaclarita_400a.pdf` (real Santa Clarita 400A+ handout) | light | 77/100 | "400a" bare-suffix parsing verified after `_AMP_RE` fix |
| `panel_scottsdale_service_upgrade.pdf` (real Scottsdale plan set, 8pp with vector SLD pages) | deep | 70/100 | 6 vision calls; diagram sweep pulled p.4–8; SLD detected on drawing pages; 15 policy citations |

Also verified: dropdown display-name normalization ("Electrical Panel
Upgrade" → `electrical_panel_upgrade`) and the rules classifier
(keyword score 16 on the Riverside packet).

> **Local-env note:** `pdf2image` was missing from the local anaconda
> env until this type shipped — all earlier local "deep" runs were
> text-only. It's now installed (poppler via homebrew), so local deep
> scans do real vision and older deep-score baselines shift upward.
> Prod always had it via requirements.txt.

Cross-type regression (10-scan matrix): all types classified correctly,
zero ep_* leakage, zero electrical_panel agent findings in non-EP runs.

---

## Known weaknesses

1. **Alias-tier false positives.** Same inherited weakness as all types
   — a city handout NAMING a document can satisfy the alias scan. See
   `kitchen_bath_agent.md`.
2. **Ampacity whitelist can miss odd services.** A 60A→125A upgrade
   only registers the 125; a genuinely non-standard size (e.g. 250A
   commercial-style) is invisible. Conservative — subtype detection
   still works via the phrase signals.
3. **`_EV_SIGNALS` includes bare `\bev\b`** — abbreviations in
   unrelated text can set `ep_ev_charger` and trigger the load-calc
   conditional. Bounded: worst case is one extra ambiguous finding.
4. **Existing-panel size is not separated from proposed.** The agent
   reports the max standard size as the proposed service; it does not
   model the existing→proposed pair, so "adequacy of the existing
   service" checks aren't possible yet.
5. **Load-calc arithmetic is not verified.** The agent detects the
   presence of 220.83/220.87 language, not whether the math supports
   the proposed load — a deep-tier extension could read the table.

---

## Future Expansion (Phase 7.5+)

- **SLD structural read** — extend `electrical_panel_plan` (or the
  deferred Solar SLD agent, task #10) to extract conductor sizes, main
  breaker, and busbar rating from the single-line and check the 120%
  rule arithmetic deterministically.
- **Existing/proposed service pair modeling** — parse "X amp to Y amp"
  phrases into distinct fields to enable adequacy checks.
- **Load-calculation table reader** — extract the 220.83/220.87 line
  items and verify the demand math against the proposed service size.
- **Meter-height vision check** — read the elevation callout for the
  48"–75" Greenbook window when an elevation sheet exists.
