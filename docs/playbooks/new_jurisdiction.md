# Playbook — Adding a New Jurisdiction

Procedure for expanding PermitPilot to a new city. Derived from two shipped
expansions: **Austin, TX** (2026-07-28), which forced jurisdiction to become an
axis instead of an assumption, and **New York City** (2026-08-13), which broke
several things the two-city version of this playbook took for granted — plus
**San Francisco Phase 1** (2026-08-14), which found the residue the NYC pass
missed *before* writing any SF code. Where they disagree, the later lesson is
usually the more general one — see §0.

Companion to [`new_permit_type.md`](new_permit_type.md), which covers adding a
permit *type* to a jurisdiction that already exists. Read that one first if
you're doing that instead; the two are different jobs.

**Reference implementations:** `docs/research/austin_permits.md` and
`docs/research/nyc_permits.md` for what Phase 1 output should look like;
`austin_review.py` and `nyc_review.py` for the cross-cutting node.

---

## 0. What the third and fourth cities taught us

Read this before Phase 1. Austin alone made the architecture look more general
than it was.

**Two-valued logic reads as exhaustive when you have two values.** The single
most repeated defect in this codebase is `if is_san_jose(...) else <the other
city>`. It is invisible with two cities and silently wrong on the third — NYC
received Austin's "governing lateral load case is WIND" and IRC citations for a
code it does not adopt. Found in four places during the NYC work, including
`code_vocabulary`'s own fallback, two entry agents, and a frontend accent
colour. **Branch on a keyed lookup with an explicit default, never a ternary**,
and add a test that iterates `iter_jurisdictions()` so a new city cannot ride on
another's entry.

**The worse variant is no guard at all.** `decks_agent` cited CRC sections
unconditionally, so *Austin* deck reviews quoted California code at Austin
applicants from the Austin launch until 2026-08-14. It survived because
`regression_matrix.SJ_MARKERS` — the leakage check built for exactly this —
never listed `"crc"`. When you add a leakage guard, verify the marker list
contains the tokens your agents actually emit.

**Findings are translated once, at the boundary.** Entry agents write code
citations straight into finding text. Rather than guard twelve `Finding(...)`
sites, `code_vocabulary.translate_findings()` rewrites titles and descriptions
at each agent's return. Agents therefore write in **San José vocabulary as the
source language**; per-city phrasing lives in the swap tables. Only text
changes, so scores cannot move.

**Not every city's surface is a list of documents.** Austin's rejection surface
is eleven parallel technical reviews. NYC's is a **filing gate** — who is legally
permitted to submit at all (a NYS PE/RA as Applicant of Record, a Licensed
Master Plumber for plumbing, a Licensed Master Electrician for electrical). A
NYC packet can be technically excellent and unfileable. Ask what *shape* the
city's failures have before writing a checklist; it decides whether your
cross-cutting node emits `high` review warnings or `critical` blockers.

**Some checks cannot be decided by keyword at all.** A form *label* is present
whether or not the field was filled in. "Related Job" appears on the PW1 either
way; "Landmark / historic district" appears with the answer "Not indicated".
Both produced confidently wrong findings until the detector read the **window
around** the phrase instead of the phrase. If a signal is also a form label,
alias matching is the wrong tier for it.

**Jurisdiction-specific vocabulary hides in shared tables.** `field_validator`'s
`_PROFILES` is keyed on permit type alone, so the ADU profile demanded an
"Assessors Parcel Number" — a California county identifier — in every city.
Austin ADU reports asked for one for months. NYC uses Borough-Block-Lot, Austin
a TCAD ID. Grep shared tables for the *names* of things, not just for code
citations.

### The fourth city: name the predicate after the question, not the city

San Francisco found the residue the NYC pass missed, and it is the more
dangerous half.

**A guard written to exclude one city excludes every future city by default.**
`is_san_jose()` is a well-named helper with an accurate docstring, and four of
its six call sites are wrong for SF. It quietly means two things at once — "is
this San José's *process*" and "is this *California*" — which are the same
question only while San José is the sole California city. Under it, SF loses the
CRC R105.2 deck exemption, CRC R324 / CFC 605.11 fire-access pathway geometry,
PG&E coordination, and Title 24 / CALGreen. Every one of those guards justifies
itself in comments by contrast with *Austin*, and every comment is true. Correct
reasoning about the city in front of you still produces a guard that is wrong
about the city after it.

**Group by question, not by geography.** The corrected shape is one predicate
per question, each with its own membership set:

```
applies_california_code(j)      → san_jose, sf
utility_is_pge(j)               → san_jose, sf
uses_sj_permit_process(j)       → san_jose
requires_adu_owner_occupancy(j) → san_jose, nyc     ← note: not California
```

That last row is the tell. San José and NYC share an answer that SF does not,
across two thousand miles and two different code stacks. Any predicate named
after a place will eventually be asked a question that place does not answer.

**Silence is the failure mode to fear.** NYC's bug cited IRC sections at a city
that adopts no residential code — loud, and visibly wrong to a reader. SF's
would simply omit the CF1R and the fire-access pathway, and the report looks
clean while doing it. A missing finding is worse than a wrong one, because
nothing in the output invites the user to question it. **When you add a
jurisdiction guard, ask what it now suppresses, not just what it prevents.**

**Some facts expire without anyone editing the file.** San José advertised the
2022 CRC for seven months after California's 2025 edition took effect, and every
test stayed green because nothing had *changed*. No ordinary assertion can catch
that class of bug. `JurisdictionSpec.code_basis_verified` +
`stale_code_bases()` + `test_code_basis_is_not_stale` exist for it: a check that
fails on a **date** rather than on a diff. When you register a city, set the
verification date honestly, and when the test fires, go re-read the authority's
published list rather than bumping the date.

---

## Ground rules

1. **Local only until told otherwise.** Same rule as new permit types. Never
   `git push` without explicit instruction.
2. **Git identity.** Every commit: `git -c user.email="maintainer@example.com"
   -c user.name="your Git username" commit ...`.
3. **Never infer the jurisdiction from packet text.** This is the whole premise.
   See §1.
4. **Real source URLs on every policy chunk.** A chunk without a resolvable
   `source_url` is a hallucination risk with a citation attached to it.
5. **Real test packets only** (ground rule 5 of the permit-type playbook).
   Austin shipped without them — see the Known Gaps section there — and its
   scores are therefore untuned. Don't repeat that if you can avoid it.

---

## 1. Why jurisdiction is required, not inferred

The instinct is to classify the city from the packet the way we classify the
permit type. Resist it.

Permit type misclassification degrades gracefully: the checklist is wrong, the
score is off, the user notices the report is about the wrong kind of project.
Jurisdiction misclassification does not degrade — it produces a **confident
report against the wrong code**. Worse, the failure is invisible: an Austin
packet reviewed as San José gets a clean-looking report telling the user to
produce a CF1R energy form that does not exist in Texas.

The Austin expansion surfaced a case where the rules are outright **inverted**:

> San José requires replacement parking for a non-ADU garage conversion
> (Title 20 Ch. 20.90). Austin abolished off-street parking minimums citywide
> in late 2023. The same packet, the same permit type, opposite answers.

So: `jurisdiction` is a required form field, validated at the API boundary with
a 422 on anything unrecognized. `jurisdictions.normalize()` returns `None`
rather than guessing.

---

## 2. Phase 1 — Domain research

Output: a dossier at `docs/research/<city>_permits.md`. Austin's is the model.
It must answer:

- **Which codes are adopted, in which edition, effective when.** This is the
  single highest-value fact and it is usually on one page of the city's
  building-technical-codes site. Austin: 2024 I-Codes effective 2025-07-10,
  2023 NEC, local amendments in City Code Ch. 25-12.
- **What replaces the things the existing jurisdictions have.** Austin has no
  CALGreen, no Title 24/CF1R, no HERS. It has the 2024 IECC instead. Every
  absence is as load-bearing as every presence.
- **The permit portal and the intake model.** One universal application, or
  per-type forms? Austin uses per-type JotForms into AB+C.
- **The review disciplines.** Who actually looks at the packet. Austin fans out
  to eleven reviews; San José does not work this way. This shapes your agent
  design more than anything else (see §4).
- **The utility model.** Municipal (Austin Energy, inside the permit path) vs
  investor-owned (PG&E, beside it). Changes whether utility sign-off blocks
  the permit.
- **The zoning envelope.** FAR, coverage, setbacks, and any local signature
  control (Austin's Subchapter F "tent" envelope).
- **Per-type mapping.** Which of our existing permit types exist here, under
  what local name, and — critically — **which do not exist at all**. Austin has
  no JADU; the HOME amendments abolished the category.

Finish with an explicit **Open questions / known gaps** section. Austin's names
three, including that no real test packets were sourced. Being honest there is
what makes the dossier trustworthy later.

---

## 3. Phase 2 — Register the jurisdiction

`backend/app/agents/jurisdictions.py` — add a `JurisdictionSpec`:

```python
JurisdictionSpec(
    slug="austin",
    display_name="Austin, TX",
    state="TX",
    data_dir="austin",
    permit_portal="Austin Build + Connect (AB+C)",
    code_basis="2024 IRC with Ch. 25-12 amendments, 2023 NEC, ...",
    electric_utility="Austin Energy",
    supports_zoning_lookup=False,
    aliases=("austin_tx", "atx", "austin texas", "city of austin"),
)
```

`aliases` matter more than they look — users paste display names back in, and
normalization is accent- and case-insensitive precisely because "San José"
round-trips through the UI.

Set `supports_zoning_lookup=False` unless you have actually wired a parcel/GIS
integration for the city. The `zoning` node self-skips on False; leaving it
True without an integration geocodes the new city's addresses against Santa
Clara County and emits a bogus "parcel not found" finding.

Then create the data directories:

```
backend/data/checklists/<slug>/
backend/data/embeddings/<slug>/
```

---

## 4. Phase 3 — Decide what's shared and what's city-specific

This is the design judgment call. The rule that emerged from Austin:

| Layer | Shared or per-jurisdiction | Why |
|---|---|---|
| Type-specialist entry agents (`adu_agent`, `decks_agent`, …) | **Shared** | They read drawings for scope — is there a bedroom, is gas being run, is the deck elevated. That's a property of the plans, not the city. |
| Checklists | **Per-jurisdiction** | The required document set is the city's. |
| Policy corpora | **Per-jurisdiction** | Citations must be to the code the reviewer actually enforces. |
| Cross-cutting review disciplines | **One per-jurisdiction node** | See below. |
| Deep-tier vision agents | **Shared** | They read sheet content; severity tuning may eventually diverge. |

**The cross-cutting node.** If the city has review disciplines that apply
across permit types (tree ordinance, historic threshold, utility service
application), put them in ONE node — `austin_review.py` is the reference —
wired as a conditional detour between the entry agent and `missing_document`:

```python
def route_after_entry(state):
    if jurisdictions.normalize(state.get("jurisdiction")) == jurisdictions.AUSTIN:
        return "austin_review"
    return "missing_document"
```

Duplicating that logic into seven type agents means seven places to fix when
the tree ordinance changes. The node writes `<prefix>_*` state flags which are
authoritative in `evaluate_condition`, exactly like the `gc_*` / `ep_*`
families.

**Guard the node itself**, not just the routing — `austin_review.run()` returns
early for non-Austin jurisdictions, so it's safe to call directly in tests and
can't leak findings if the graph is ever rewired.

---

## 5. Phase 4 — Checklists and corpus

**Checklists** → `backend/data/checklists/<slug>/<type>_checklist.yaml`, same
schema as existing ones. The header comment should carry the source URLs *and*
an explicit "NOT applicable here" list naming the other jurisdiction's
artifacts you deliberately left out. That comment is what stops the next person
from "helpfully" adding a CF1R item back.

**Corpus.** San José has one corpus per type because its *code sections* differ
per type. Austin has one shared corpus because its dominant rejection surface
is cross-cutting disciplines that repeat across every type. **Pick the shape
that matches the city**. Supply local corpora built from sources you have permission to use.

Either way, each `WorkflowSpec` supplies its own `policy_queries`. Retrieval is
query-driven TF-IDF, so a broad corpus with targeted queries retrieves what a
narrow corpus would.

**Verify no dead queries.** Anything scoring < 0.001 is filtered before
synthesis and is wasted:

```python
for q in queries:
    top = search_chunks(q, index, top_k=3)
    assert max(c["score"] for c in top) >= 0.001, q
```

Austin shipped 54/54 live.

---

## 6. Phase 5 — Register workflows

`workflows.py`, keyed on `(jurisdiction, permit_type)`:

```python
WorkflowSpec(
    jurisdiction=AUSTIN,
    permit_type="garage_conversion",
    entry_node="garage_conversion_agent",     # shared
    checklist_filename="garage_conversion_checklist.yaml",  # bare name
    display_name="Garage Conversion / Porch Enclosure",
    policy_corpus_filename="chunks_austin.json",
    policy_queries=_AUSTIN_GARAGE_QUERIES,
)
```

`checklist_filename` and `policy_corpus_filename` are **bare names**. The
jurisdiction directory is joined by the resolver, so a spec physically cannot
point at another city's artifacts.

**Do not register a type the city doesn't have.** There is deliberately no
cross-jurisdiction fallback in `get_workflow()`; an unregistered pair routes to
`unsupported_type`, which tells the user the type isn't offered *here* and
names the jurisdictions where it is.

---

## 7. Phase 6 — Pricing

`backend/app/services/pricing.py` — add a row to `_PRICING` and, if the market
gets its own rate, two Stripe Price objects plus config keys.

Display amounts and Price IDs live in the same module on purpose: when they
live in different files they drift, and the user discovers it at the Stripe
checkout page. `pricing_config_warnings()` surfaces unset IDs on `/health`.

Fall back to the default jurisdiction's Price ID when a new one is unset —
an over-charge is refundable; a 503 checkout or an accidental free scan is
worse.

**Creating live Stripe Prices is an outward-facing action. Confirm with the
user before doing it; never mint them unilaterally.**

---

## 8. Phase 7 — Frontend

Nothing should be hard-coded. `GET /api/v1/jurisdictions` serves slugs, display
names, portals, code basis, per-tier prices, and the permit-type list derived
from the registry — so adding a market makes it appear in the UI with no
frontend change.

- `NewReview.tsx`: jurisdiction selector, rendered **first** and required.
  Prefill from `user.default_jurisdiction`; leave blank when unset so the pick
  is explicit. Clear a selected permit type the new city doesn't support.
- `Settings.tsx`: "Default jurisdiction" preference, with a real "no default"
  option.
- Verify `tsc --noEmit` and `npm run build` clean. There is no browser
  automation here — say so and have the user click through `localhost:5173`.

---

## 9. Phase 8 — Testing

`backend/tests/test_jurisdiction_routing.py` is the model. The tests that
matter most are the ones asserting **isolation**, because the failure mode is a
plausible-looking wrong answer:

- normalization accepts every spelling and rejects unknowns (returns `None`,
  never a guess)
- the inverted rule, asserted in **both** directions
- every registered workflow's checklist and corpus exist on disk
- checklists/corpora resolve under their own jurisdiction directory
- no jurisdiction's checklist `name`/`aliases` reference another's artifacts —
  check those fields, not `description`, since prose legitimately draws
  contrasts
- legacy NULL-jurisdiction rows still resolve to the default
- the cross-cutting node is a no-op for other jurisdictions

Then re-run the **full regression matrix** for existing jurisdictions
(`docs/playbooks/new_permit_type.md` Phase 5). Jurisdiction work touches shared
code paths; the existing city's scores must not move.

### Finding real plan sets in the new city

Do this *before* tuning anything. Application forms and handouts prove routing
and nothing else — worse, they *name* the documents they require without
containing them, which is precisely the input that inflates alias matching.

**The boards are not reliable everywhere.** They were for Austin. In NYC the
structural analog — the Board of Standards and Appeals — releases case folders
only by written request at **$50 each**, and the city's own rules commentary
notes that digital access to application submissions "has been identified as
missing". Budget a real search, and record the dead ends so the next person does
not repeat them (`data/test_packets/README.md` has NYC's).

What worked for NYC instead was the **Landmarks Preservation Commission's public
hearing presentation materials** — one PDF per agenda item, address in the
filename, dates enumerable from the calendar. Note the sampling bias that
creates, though: LPC only sees landmarked buildings, so every packet sourced
that way is a landmark case by construction and says nothing about how a
landmark-sensitive detector behaves on ordinary work. **Write the bias down**,
and where you can, answer the question it blocks in the detector instead — NYC's
`_landmark_status` now reads the answer beside the phrase, and a synthetic
ordinary-property fixture proves the finding stays quiet.

Also check whether a source is *free to take*. NYC's HPD publishes ten DOB
pre-approved ADU drawing sets, which would be ideal — but the RFS states the
design professional retains all IP and homeowners contract separately to use a
set. That is an owner decision, not an engineering one.

The reliable source is usually not the permit portal; submitted plans are rarely public.
It is the city's **quasi-judicial boards** — board of adjustment / zoning
variance, historic landmark commission, planning commission. Their agenda backup
is public record, and a variance case bundles the *entire* filing: application,
utility forms, tree survey, and the architect's drawn sheets. For Austin that is
`services.austintexas.gov/edims/document.cfm?id=<n>`.

Three things learned doing this for Austin:

1. **Look for an enumerable mirror.** `bandc.crccheck.com` indexes Austin's board
   documents with the EDIMS id embedded in the URL slug, turning "search the
   site" into "iterate ids and profile the PDFs."
2. **Score candidates before reading them.** Most board documents are decision
   sheets and legal briefs. Rank by density of drawing vocabulary (`sheet
   number`, `scale`, `= 1'-0"`, `floor plan`, `elevation`) combined with page
   orientation — landscape 22"x34" pages carrying those keywords are the plan set.
3. **Re-bundle to submittal shape, and never mix cases.** Keep the application
   and drawing sheets, drop the appeal briefs. Mind the extraction page cap: in
   one Austin case the drawings sat at pp.61-75 and fell entirely outside the
   60-page window, so the pipeline would have scored the legal brief. Do *not*
   combine pages from different properties to assemble a "complete" packet — the
   addresses won't agree and you will defeat your own cross-sheet consistency
   agent.

Expect real plan sets to invalidate assumptions that handout-tuned code made,
including baselines you thought were stable. They did here: see
`CORPUS_CHARS_PER_PAGE` in `checklist_tools.py`. When a baseline moves, decide
whether the *old* number was right before rebaselining — ours was inflated by a
truncation bug that stopped conditional requirements from ever firing.

If the boards yield nothing, build synthetic packets — but understand what they
are *for*, because it is not what the earlier version of this playbook assumed.

Real and synthetic packets answer different questions. A real packet has
**unknown ground truth**: when the report says "no Tenant Protection Plan", you
cannot tell a correct finding from a missed detector without reading seventeen
sheets. Good for realism, useless for tuning. A synthetic packet has **known
ground truth**, because you put the items in.

So generate them as **matched pairs** — the same project filed well and filed
badly — with a machine-readable sidecar of exactly which items are present, and
grade the pipeline on **missed** (seeded absent, not flagged) and **false
alarms** (seeded present, flagged anyway). That is a precision/recall harness,
not a baseline. `scripts/build_nyc_packets.py` + `scripts/score_nyc_packets.py`
are the reference; `build_deck_packet.py` is the older San José single-packet
precedent.

It works: NYC's four fixtures found three real defects, two of them
pre-existing bugs in *Austin*.

**The rule still stands — never let a synthetic packet set a baseline a real one
could.** Keep the two sets clearly separated and say so in the harness output.

One trap, because it is easy to inflict on yourself: do not print a summary
table listing every required item with an INCLUDED / NOT INCLUDED status. The
tier-3 alias scan matches the item *name*, so "Registered Design Professional
seal — NOT INCLUDED" satisfies the very item it was meant to prove missing, and
your deficient fixture scores like the complete one. That is a fixture
artifact — no real plan set carries such a table — so remove it rather than
guarding it.

A **drawing index that over-lists is the opposite case**, and the advice here
used to conflate them. Real sets genuinely ship with sheets the index still
names: one gets cut late and nobody revises the cover. The scanner guards that
now (`_index_regions`, bounded by the index's own number/title cadence), so a
fixture whose index names sheets it does not contain is a legitimate
adversarial case rather than a mistake. Seed one deliberately.

Five things belong in a fixture on purpose, because each was a real false
positive before it became a guard. They are how you check the guards still
hold:

| Seed this | It used to be read as |
|---|---|
| A drawing index naming absent sheets | those sheets being present |
| A governing-codes block — "CALGreen", "Title 24 Part 6" | the CALGreen checklist and the CF1R |
| A statement of obligations — "subject to a Costa-Hawkins agreement", "§311 notification applies" | having satisfied all three |
| Denials — "It is NOT a roof deck", "no permanently installed lighting" | assertions |
| The subject rather than the document — "ADU" on an ADU checklist, "mini-split" for a mechanical plan | the drawing itself |

The general rule under all five: a mention is not the document. A pointer is
not, a denial is not, a listing is not, an obligation is not, and the subject
matter is not. When you write a new city's aliases, ask of each one whether it
names the DOCUMENT or merely its topic — `calgreen` names a code, `adu` names
the project, and both credited sheets that were never filed.

---

## 10. Phase 9 — Migrations

`Base.metadata.create_all` creates missing **tables** but never adds columns to
existing ones. Any new column needs an entry in `_ADDITIVE_COLUMNS` in
`backend/main.py` or prod 500s on the first query that selects it.

That function was SQLite-only until the Austin work, which was survivable only
because every prior column happened to land on a table `create_all` was
creating fresh. It now runs on Postgres too. Keep additions **nullable or
defaulted** — it executes against a live database with no rollback story.

---

## Quick pitfall checklist

- [ ] `supports_zoning_lookup=False` unless a real parcel/GIS integration exists
- [ ] checklist/corpus filenames are bare; the resolver joins the jurisdiction dir
- [ ] no cross-jurisdiction fallback in the registry — unsupported means unsupported
- [ ] types the city doesn't have are *not registered* (Austin has no `jadu`)
- [ ] every policy chunk has a resolvable `source_url`
- [ ] zero dead policy queries (< 0.001 top score)
- [ ] `_ADDITIVE_COLUMNS` updated for any new column, both dialects
- [ ] display price and Stripe Price ID in the same module
- [ ] live Stripe Prices confirmed with the user before creation
- [ ] existing jurisdictions' regression scores unchanged
- [ ] `docs/research/<city>_permits.md` has an honest Known Gaps section
- [ ] no `if is_san_jose(...) else <other city>` ternaries — keyed lookup + a
      test that iterates every registered jurisdiction
- [ ] entry-agent findings translated at the return boundary, not per-`Finding`
- [ ] leakage markers in `regression_matrix.py` actually contain the tokens the
      agents emit (`crc `, `cec `, `cbc ` were missing for months)
- [ ] shared tables grepped for jurisdiction-specific *names*, not just code
      citations (`apn` was demanded in every city)
- [ ] any signal that is also a form label is decided by window, not by alias
- [ ] test-packet sampling bias written down, and answered in the detector where
      the sample cannot answer it
- [ ] every jurisdiction predicate is named after the *question* it answers, not
      after a city — and you checked what each existing guard now **suppresses**
      for the new city, not only what it prevents
- [ ] `code_basis_verified` set from an actual reading of the authority's
      published code list, on the day you read it
