# Playbook — Adding a New Region-Specific Permit Type

End-to-end procedure for expanding PermitPilot to a new permit type (e.g.
electrical panel upgrade, addition, deck). Derived from the two completed
expansions: Solar/Storage (2026-05-30) and Kitchen/Bath Remodels (2026-06-11,
commit `41438fa`). Point a fresh session at this file and it should be able to
ship a new type without rediscovering the pattern.

**Reference implementations to study first:**
- `git show 41438fa --stat` — kitchen/bath, the most recent and most complete example
- `backend/app/agents/workflows.py` — the registry; its docstring is the 4-step short version of this playbook
- `docs/agents/solar_agent.md` and `docs/agents/kitchen_bath_agent.md` — agent design docs with test-result tables and known weaknesses

---

## Ground rules (read before touching anything)

1. **Local only until told otherwise.** Phase 7 permit types are committed to
   local `main` and intentionally NOT pushed — prod serves ADU-only pending
   outreach feedback. Never `git push` without explicit instruction.
2. **Git identity.** Every commit: `git -c user.email="maintainer@example.com"
   -c user.name="your Git username" commit ...`. The macOS keychain holds a different
   account that Vercel rejects.
3. **Dev environment.** Backend runs via the anaconda `python` (plain
   `python3` lacks deps) with `uvicorn --reload` on `localhost:8000`; log at
   `/tmp/permitpilot_backend.log` (grep it for `WatchFiles ... Reloading` to
   confirm hot-reload picked up edits). Frontend dev server on
   `localhost:5173`. Local DB is sqlite at `backend/data/permitpilot.db`
   (`reviews` table keys on `review_id`, not `id`).
4. **Test account.** `maintainer@example.com` must have `is_verified=1`,
   `subscription_tier='pro'`, `subscription_status='active'`,
   `scans_remaining=20` — fix via sqlite UPDATE if scans 403/402.
5. **Test packets: use both, for different jobs.** This rule used to read "Do
   NOT synthesize PDFs; this has been explicitly rejected." That is no longer
   the practice, and the reason is worth understanding rather than inverting.

   A **real** packet has *unknown ground truth*. When the report says "no
   Tenant Protection Plan", you cannot tell a correct finding from a missed
   detector without reading seventeen sheets yourself. Real packets are for
   REALISM — they invalidate assumptions that handout-tuned code made, and
   they are the only thing allowed to set a score baseline.

   A **synthetic** packet has *known ground truth*, because you put the items
   in. It is for MEASUREMENT: grade on **missed** (seeded absent, not flagged)
   and **false alarms** (seeded present, flagged anyway). That is a
   precision/recall harness, not a baseline.

   The synthetic half has earned its place. Every graded pass so far has
   found defects the test suite could not see — a CF1R demanded of every open
   deck in San Francisco, a scanner reading an applicant's own list of
   obligations as evidence of having met them, and a packet missing seven
   documents that scored 81/100. The suite could not see any of them because
   it sets facts directly and never reads a PDF.

   Still true, and the reason the old rule existed: **never let a synthetic
   packet set a baseline a real one could.** Keep the two sets clearly
   separated and say so in the harness output.

   Real packets go in `data/test_packets/` (gitignored) with their provenance
   in the README there. Generators and graders live in `scripts/` —
   `build_nyc_packets.py` + `score_nyc_packets.py` are the reference pair, and
   `build_sf_packets.py` + `score_sf_packets.py` the San Francisco one, wired
   into the suite by `test_sf_synthetic_packets_score_clean`. See
   [new_jurisdiction.md](new_jurisdiction.md) §"If the boards yield nothing"
   for the full treatment, and
   [testing_the_permit_builder.md](testing_the_permit_builder.md) §8 for the
   builder→checker loop that closes on itself.

---

## Phase 1 — Domain research

Output of this phase: a written understanding (it ends up in the checklist
YAML comments + the agent doc) of:

- The city's **required document list** for the type, with severities — which
  missing items are outright submission blockers vs. correction risks.
- **Submission routing splits** the city makes (e.g. kitchen/bath minor =
  online permit at SJPermits.org vs. major = SJePlans plan review; solar =
  SolarAPP+ eligibility). These become agent findings, not just checklist items.
- **Subtypes** the entry agent should detect (rooftop_pv / ground_mount /
  combined_pv_ess; kitchen / bathroom / kitchen_and_bath).
- **Conditional requirements** and what signal makes them apply (ESS present →
  UL 9540 docs; gas work → gas piping diagram).
- The **code sections** that drive the top rejection reasons (these seed the
  policy corpus and the SEO guides).

Sources: city building-division bulletins, the relevant CRC/CEC/CPC/CMC/Title
24/CALGreen sections, utility program pages (e.g. PG&E NEM-3). Keep source
URLs — every policy chunk needs one.

## Phase 2 — Backend data artifacts

1. **Checklist YAML** → `backend/data/checklists/<type>_checklist.yaml`
   (MUST live under `backend/` — Railway only deploys that dir; this broke
   launch day once). Follow the existing format: per-document `id`, `name`,
   `aliases` (lowercase phrases for tier-3 alias scan), `required:
   always|conditional`, `condition: <key>`, `severity:
   critical|high|medium`, `description`. Put research citations in the header
   comment. ~12–17 items; aim for a baseline set + conditionals.
2. **Policy corpus** → `backend/data/embeddings/chunks_<type>.json`. List of
   ~15–18 chunk objects matching the schema of `chunks_solar.json` /
   `chunks_kitchen_bath.json` (`id`, `source_id`, `source_name`, `source_url`,
   `chunk_index`, `indexed_at`, embedding fields, `text`). Retrieval is
   runtime TF-IDF, so chunk *text* quality is what matters — one focused code
   topic per chunk, written in the vocabulary a query would use.
3. **Policy queries** — 10–12 query strings, one per corpus topic. They live
   on the WorkflowSpec (next phase). Verify every query hits a relevant chunk
   (the solar pass checked top-1 scores; anything scoring < 0.001 is filtered
   before synthesis and is a wasted query).

## Phase 3 — Backend code

Work through these in order; each is small.

1. **`classification.py`** — add the permit type to the known-types list and
   a weighted keyword table entry (phrases + scores). Note user-declared
   dropdown values are normalized with `.strip().lower().replace(" ", "_")`,
   so the frontend value `"Kitchen Remodel"` → `kitchen_remodel`.
2. **Entry agent** → `backend/app/agents/<type>_agent.py`. Pattern (see
   `kitchen_bath_agent.py`): module-level regex/phrase signal lists with
   **word-boundary matching** (a bare `"ess"` substring once matched inside
   "addr**ess**" and falsely triggered the battery condition) → subtype
   detection → scope flags → findings for the high-rejection items. Write the
   authoritative flags to state (add the new fields to `PermitReviewState`),
   prefixed per type (`kb_*`, `solar_*`).
3. **`workflows.py`** — register the `WorkflowSpec(permit_type, entry_node,
   checklist_filename, display_name, skip_pipeline_nodes,
   policy_corpus_filename, policy_queries)`. Use `skip_pipeline_nodes=
   ("zoning",)` for types where the parcel's zoning situation can't change
   (interior remodels, rooftop solar). Multiple permit types may share one
   entry node + checklist (kitchen/bathroom do).
4. **`tools/checklist_tools.py`** — implement any new `condition:` keys in
   `CONDITION_SIGNALS`, and add state-flag short-circuits in
   `evaluate_condition`: the entry agent's flags are **authoritative and
   consulted BEFORE corpus keyword scans** (this is what stops a datasheet
   mentioning "ground mount" from flipping a rooftop job's conditionals).
5. **`field_validator.py`** — add a `_PROFILES` entry: `required_fields`
   (with severities + labels), `inconsistency_severity`,
   `address_trusted_sheet_types` (drop sheet types that pollute the address
   pool with manufacturer addresses — datasheets classify as `form`),
   `run_signature_present_finding`, and **`summary_fields`** — the set of
   fields surfaced in the report's Packet Details tab. Without this last one,
   ADU-only fields (`apn`, `sqft`, `adu_type`, `adu_description`) leak into
   the new type's report (fixed 2026-06-11, commit `3c601a8`). Alias-share
   profiles where appropriate (`_PROFILES["bathroom_remodel"] =
   _PROFILES["kitchen_remodel"]`).
6. **`risk_scoring.py`** — add the new agents to `_AGENT_WEIGHTS` (unlisted
   agents fall back to `_DEFAULT_WEIGHT = 0.75`; fine for heuristic signal
   scanners, but set it deliberately).
7. **`graph.py`** — entry routing from classification and the
   `entry_node → missing_document` edge are **automatic** via the registry.
   You only touch graph.py for the deep tier: register the vision node, add a
   branch in `route_after_zoning`, and edge it into `policy_retrieval`.
8. **Deep-tier vision agent** → `backend/app/agents/<type>_plan.py` (pattern:
   `kitchen_bath_plan.py`, `garage_conv_plan.py` — post-4a04833 aggregation).
   Select relevant sheet types, cap at 8 pages (`_MAX_PAGES_ANALYZED = 8`),
   define a per-element severity dict (1–2 critical elements max), give the
   LLM a `not_a_<x>_plan` escape verdict so datasheet pages are silently
   skipped, and emit a safe-default critical finding when no relevant plan
   page is found at all. **Findings must be aggregated across pages, never
   emitted per-page**: collect per-page JSON verdicts in a loop, then merge
   with an `_aggregate_findings()` pass — present-on-any-page wins (rank
   statuses via `_STATUS_RANK`/`_OVERALL_RANK`), one finding per element with
   rolled-up page evidence, plus one packet-level summary finding. The
   system prompt should also say "any single sheet usually shows only SOME
   of these elements — that is normal" so the model doesn't over-flag.
   (The old cap-3 + per-page-finding pattern double-counted absences and
   missed detail-sheet blocks past page 3 — fixed in 4a04833.)
   `plan_consistency` stays ADU-only unless the new type's sheet conventions
   actually map to its cross-checks (solar, kitchen/bath, decks, and garage
   conversion all skip it).

**LLM call gotchas (both bit us):** size `max_tokens` for the worst case
(12 policy topics needed 4096, not 2048) and never swallow parse failures with
a bare `except` — use the shared `missing_document._repair_truncated_json(raw,
key=...)` salvage for truncated JSON arrays, and log what happened.

## Phase 4 — Pipeline testing (new type)

1. Find real test packets (see ground rule 5).
2. Run light + deep through the live API:
   `python scripts/test_pipeline.py --file data/test_packets/<f>.pdf
   --base-url http://localhost:8000 --scan-type {light|deep}
   --permit-type <type> [--address ...] [--raw]`.
   Full report JSON lands at repo root as `review_<id>.json` — check
   `report.field_summary` keys, citation counts, and the agent_log.
3. Also submit once with the **exact frontend dropdown value** (e.g.
   `--permit-type "Kitchen Remodel"`) to prove normalization + routing.
4. Iterate on false positives. Known recurring sources: alias-tier (tier 3)
   matches on instructional handouts that *name* documents without containing
   them (inflates scores — known open weakness); manufacturer addresses on
   spec sheets; over-broad condition signals. Expect a score arc across
   iterations (solar went 54 → 0 → 24 → 51 → 65 → 76) — log it in the agent doc.

## Phase 5 — Regression testing (all existing types)

Re-run the full matrix against current baselines — **every registered permit
type, light AND deep**. As of 2026-06-11 the baselines are: ADU light 53 /
deep 50 (8/8 citations, `chunks.json`), solar light 76 / deep 56–59 (10/10
citations, `chunks_solar.json`), kitchen/bath per `docs/agents/
kitchen_bath_agent.md`. For each run verify:

- classification lands on the right type; correct field_validator profile in
  the agent_log (`profile=<type> required_fields=[...]`)
- zoning ran (ADU) or was skipped (types with `skip_pipeline_nodes`)
- deep tier routed to the correct vision agent and policy corpus
  (`corpus=chunks_<x>.json` in the policy_retrieval log), full citation count
- `field_summary` keys match the type's `summary_fields`
- no state leakage between types (no `kb_*` flags on solar runs, etc.)
- scores within a few points of baseline — vision-agent runs vary ±3; bigger
  swings mean a real regression

## Phase 6 — Frontend

1. **Dropdown** — add `{ value, label }` to the permit-type options in
   `frontend/src/pages/review/NewReview.tsx` (value is free-text; backend
   normalizes).
2. **SEO guides** — ~5 long-form articles in
   `frontend/src/pages/guides/content/*.tsx` using the shared
   `GuideComponents` (H2, P, Ul/Ol/Li, Strong, Callout, Lede, Faq, TocList).
   Standard mix: city checklist, submission-path explainer, 1–2 code
   compliance topics, "why permits get returned". Each needs FAQs (they emit
   FAQ JSON-LD).
3. **Registry** — `guides-registry.ts`: extend the `PermitTrack` union, add 5
   `GuideMeta` entries (slug, category, readingTime, publishedAt).
4. **`GuidesIndex.tsx`** — new `GuideTrackSection` (pick a lucide icon +
   accent color), update `useSeo` title/description, hero, bottom CTA.
5. **`frontend/public/sitemap.xml`** — add the 5 guide URLs (priority 0.8,
   monthly).
6. **`Landing.tsx`** — add a permit-type card (icon, 4 bullet items, accent),
   fix the grid cols for the new count, update hero copy / bottom CTA /
   audiences list.
7. **Verify**: `tsc` clean + production build clean. There is no browser
   automation in this environment — say so explicitly and have the user click
   through the dev frontend (localhost:5173) for visual verification.

## Phase 7 — Documentation + work log

1. **Agent design doc** → `docs/agents/<type>_agent.md`. Follow
   `kitchen_bath_agent.md`: purpose, graph position, input/output tables,
   processing logic, downstream wiring (evaluate_condition, field_validator
   profile, risk_scoring), deep-tier element severity table, **test results
   table with the actual scores**, and a Known Weaknesses section (be honest —
   alias false positives etc. live here).
2. **`AGENTS.md`** — update the agent tables (Core Pipeline / Validation
   rows), tick the Phase checklist item with a one-line detail, add the
   Agent Docs table row, and append a Completed Work Log row **at the bottom
   of the table** (newest-last) summarizing what shipped, bugs found+fixed,
   and the test/regression scores.

## Phase 8 — Commit

One feature commit (or feature + follow-up fixes), local only:

```
git add <specific files>   # never -A; test packets are gitignored, keep it that way
git commit -m "feat: <type> permit type — full pipeline + deep tier + SEO (local)"
```

Do not push. Confirm with the user before any push, ever.

---

## Quick pitfall checklist (every one of these has actually happened)

- [ ] `max_tokens` sized for worst case on batched LLM calls; truncation
      salvaged via `_repair_truncated_json`, never bare-`except`-ed to `[]`
- [ ] word-boundary matching on short signal tokens (`"ess"` ⊂ "address")
- [ ] `summary_fields` set on the field_validator profile (Packet Details leak)
- [ ] checklist YAML under `backend/data/checklists/` (Railway deploy root)
- [ ] no `from __future__ import annotations` in FastAPI route files with
      Pydantic models (breaks route registration)
- [ ] `await db.commit()` after ORM mutations BEFORE
      `background_tasks.add_task()` (Starlette runs tasks pre-cleanup)
- [ ] state-flag short-circuits in `evaluate_condition` BEFORE corpus keywords
- [ ] datasheet-heavy packets: tighten `address_trusted_sheet_types`
- [ ] real test packets only, gitignored under `data/test_packets/`
- [ ] regression matrix re-run on ALL existing types before calling it done
