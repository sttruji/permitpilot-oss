# Playbook — Adding a Jurisdiction to the Permit Builder

Procedure for teaching the **builder** a new city or permit type. Derived from
one build-out: Austin (the original, 2026-08-19) plus San José, San Francisco
and New York City added in a single day (2026-08-22), which is when almost
everything in §0 was found.

Companion to [`new_jurisdiction.md`](new_jurisdiction.md) and
[`new_permit_type.md`](new_permit_type.md), which cover the **scanner** — the
pipeline that grades an uploaded packet. Different subsystem, different job.
The builder helps assemble a packet *before* there is anything to scan, and it
talks to the user, which is why its failure modes are about language rather
than about PDFs.

**Reference implementations:** `app/builder/rules/san_jose.py` (a city with a
numeric FAR), `rules/nyc.py` and `rules/san_francisco.py` (cities whose
envelope genuinely does not reduce to a ratio — read these before you invent a
number). `data/builder_scenarios/matrix/MATRIX.md` for the test grid.

---

## 0. What four cities taught us

Read this section before writing anything. Austin alone made the architecture
look far more general than it was, and every item below is a defect that
shipped into a working demo.

### 0.1 A default is the right shape for a preference and the wrong shape for a fact

`triggers.py` and `envelope.py` were written for Austin and contained no
reference to a jurisdiction at all. `build_slots()` *did* read the right
checklist per city, so the document list changed correctly — which is exactly
what hid it:

```
austin           slots=16  triggers=11
san_jose         slots=17  triggers=11   <- Austin Energy, Austin Water
san_francisco    slots=14  triggers=11   <- Austin Energy, Austin Water
nyc              slots=16  triggers=11   <- Austin Energy, Austin Water
```

A San José homeowner would have been told to file an Austin Energy Building
Service Planning Application.

**The registry raises rather than defaults.** `RULES.get(city, AUSTIN)` is the
obvious shape and it is the shape that has now burned this repo three times.
An unregistered city fails at project creation, where the mistake is, instead
of producing confident answers from another state's code.

### 0.1b Gate every axis the answer varies along, not the one that burned you

§0.1 gated the **city** axis. The **permit type** axis had the identical hole
and hid in the identical way, and it survived another four sessions because
everyone was now watching for the word "Austin" rather than for the shape.

Two independent failures, one cause — `permit_type` reaches `build_slots()`
and nothing else:

1. **The checklist fell back.** `checklist_path_for()` resolves an unregistered
   pair to that city's ADU checklist. Deliberate, documented, and *correct in
   the scanner*, where the workflow registry gates the call site first. The
   builder reused the helper without that gate, so every pair "worked":

   ```
   nyc / interior_remodel   -> nyc/adu_checklist.yaml
   austin / pool_deck       -> austin/adu_checklist.yaml
   ```

   `nyc/interior_remodel` was a live variant **in this matrix**. It had built an
   ADU document list for a Staten Island kitchen job for its entire existence,
   demanding an ADU Zoning Eligibility Statement and a Basement vs. Cellar
   Determination while never asking for the Home Improvement Contractor licence
   a NYC remodel actually needs. The matrix passed throughout, because it grades
   facts and reviews and **never looks at the slot list**. Note the naming trap
   that made it possible: `interior_remodel` is the CHECKLIST FILENAME;
   the permit types are `kitchen_remodel` and `bathroom_remodel`.

2. **The reviews did not vary at all.** `evaluate_triggers()` and
   `compute_envelope()` never receive `permit_type`, so every type in a city
   gets that city's whole queue. An Austin bathroom remodel adding zero square
   feet is told:

   ```
   triggered  austin_energy  "An addition modifies the exterior ..."
   triggered  austin_water   "Tap review runs on every addition ..."
   triggered  zoning         "Every addition changes gross floor area ..."
   ```

   Three reviews asserted as required, reasoning about an addition, on a job
   that adds nothing. The slot count *does* change (16 -> 12), so the visible
   half looked right — §0.1's exact tell.

**Which types are safe is a per-city question about prose, not a global one.**
San Francisco and New York word their reviews neutrally ("Every residential
building permit is routed to Planning") and resolve a zero-area job on the
facts — SF's `rear_yard` and NYC's `zoning` both go not_triggered, citing "No
added floor area". Austin's do not. So each rules module declares its own scope
with `register_permit_types`, and `builder_permit_types()` intersects that
declaration with the pairs that have a real checklist: two independent
statements that must agree, which is a check rather than a fallback. 48 naive
pairs, 16 honest ones.

**Ask what else is keyed on the thing you just gated.** Anything reachable by a
parameter the caller can vary needs the same question asked of it.

### 0.2 Half a fix reads as a whole one

`applies_f` was gated on jurisdiction. That made the *positive* Subchapter F
branch safe and left the `else` unguarded — and the `else` is the branch that
fires for every project in every other city by construction. So three cities
rendered:

> "Subchapter F does NOT apply at 2 units — after HOME it is single-unit-only.
> Leave the Subchapter F section of the application blank."

Texas zoning and an Austin form, on a California project, in a string the rail
renders verbatim. **When you gate a conditional on jurisdiction, gate both
arms.** Grep the whole file for the concept, not just the line you touched.

### 0.3 A missing rule is not a rule of zero

Hit twice, at two levels of the same function:

| city | field | what the user saw |
|---|---|---|
| NYC, SF | `far_by_units = {}` | "Gross floor area 1,830 / **0** sq ft — over" |
| San José | `impervious_cover = None` | "Impervious cover 2,740 / **0** — over" |

Both cities were **right** to leave the field empty. NYC's allowance is per
zoning district; SF's envelope is rear yard, height and bulk rather than a
ratio; San José's SFHP prong counts impervious *created or replaced* against
10,000 sq ft rather than capping the total. `or 0.0` turned honest emptiness
into the strictest possible limit and reported a false failure.

- No rule → **no check**. Not passing, not failing: absent.
- Carry the user's stated number in a `warning` so it is visibly recorded.
- Whole ruleset absent → block the envelope with a reason naming what is
  missing, and say the document list and reviews are still correct.

A confidently wrong rejection is worse than no answer: the user cannot tell it
from a real one. A missing answer prompts a question; a wrong one prompts a
redesign.

### 0.4 A guard scanning the wrong surface is worse than no guard

`run_builder_matrix.py` swept trigger **names** for Austin content and was
therefore blind to §0.2 — names were the one surface that happened to be clean.
It now sweeps trigger names, trigger reasons, envelope warnings and check
notes. That immediately caught a second instance: NYC's zoning trigger
explaining the sky exposure plane as *"the structural analog of Austin's
Subchapter F tent"*, which is a developer's analogy shown to a homeowner.

**When you write a guard, ask which surfaces it does NOT see.**

The third instance was the **first sentence the user reads**, and it survived
every sweep above:

> "I'll build an **Austin residential addition** permit packet with you
> (`R- 434 Addition & Alterations`). ... **Austin** runs up to **eleven**
> parallel reviews on one application."

Served verbatim for a NYC kitchen remodel, an SF garage conversion and a San
José JADU — wrong city, wrong scope, and an Austin form number. The sweep
covers what `respond()` returns; `opening_message()` is called by the **API
route**, so the harness never replays it. It surfaced the moment a project was
created in a second city from a terminal, which took one `curl`.

Two rules fall out. **A leak sweep must enumerate the surfaces a user can read,
not the surfaces the harness happens to produce** — grep for who calls what, and
check the entry points the tests do not go through. And when generalising a
hardcoded string, **drop the facts you cannot source rather than inventing
parallels**: `R- 434` is gone because no equivalent form number is carried per
pair anywhere in the registry, and a confidently wrong form number is worse than
none — the applicant puts it on the cover sheet.

### 0.5 The extraction bug family: a stated fact recorded as its opposite

Ten of these were found in one day. They all end the same way — a fact the user
stated, or explicitly declined to state, stored as its opposite under
`Provenance.USER` and fed into a regulatory decision. Assume more exist.

| user said | was recorded as | cause |
|---|---|---|
| "no idea about the floodplain" | `in_or_near_floodplain = True` | topic word matched anywhere in the message |
| "There's no new kitchen" | `adds_kitchen = True` | negatives are literal phrases; this phrasing wasn't listed |
| "not on city sewer" | `on_septic_system = False` | the *negative* phrase matched while itself negated |
| "468 Macon **Street**" | `trees_on_or_adjacent_site = True` | `"tree" in "street"` — substring, not word |
| "No driveway work **and** no sidewalk work" | `driveway_or_rowwork = True` | first denial's "no" sat in the second's look-back window |
| "an oak out front **but I'm not sure** it's big enough" | `trees = True` | hedge arrived *after* the assertion it retracts |
| "I'd have to dig out the deed… the listing said 1992" | `year_built = 1992` | hedges guarded booleans only; numbers walked past |
| "might be **maybe** two units… no idea" | `unit_count = 2` | the one pass never clause-scoped |
| "a row house from 1893 over in **Bed-Stuy**" | `in_historic_district = True` | the model *inferred* from world knowledge |
| "not sure if that oak is **big enough to matter**" | `trees = True` | model answered "is there an X", field means "an X that qualifies" |

The generalizable rules now live in `app/builder/hedging.py`:

- Match booleans **clause by clause**, never against the whole message.
- Skip clauses that admit ignorance; scope that hedge **forward** through the
  sentence, resuming at a contrastive conjunction.
- A hedge introduced **by** a contrastive retracts what preceded it —
  direction is decided by what *follows* the conjunction, not the conjunction.
- Read negation **symmetrically**: a negated negative is an assertion, but a
  negator that is part of another matched phrase is that phrase's word.
- Separate **strong ignorance** ("no idea") from **quantity hedging**
  ("maybe", "ballpark"). The second suppresses numbers only — "the creek's
  maybe 60 feet off" still asserts the creek.
- Match on **word boundaries**.
- Apply all of it to numbers, years and counts too, not just booleans.

### 0.6 Two extractors must be held to one rule by one function

The deterministic path and the Haiku path drifted: the model path tested only
strong ignorance markers and only the clause holding its quote, so "adding
*maybe* 512 square feet?" passed there while the regex path correctly refused
it. Both call `asserting_clauses()` now. **Two guards disagreeing about the
same sentence is how a guard rots.**

### 0.7 Span grounding proves words exist; it cannot tell evidence from inference

The model must return the span it read each value from, and a quote not
literally present drops the value. That stops fabrication and not inference —
see the Bed-Stuy row above. For booleans, the quote must additionally carry a
word the fact is *expressed with*, drawn from the same signal vocabulary the
regex uses. Novel phrasings still pass ("on the National Register" carries
*register*); a place name carries nothing.

### 0.8 The prompt and the extractor must agree

`FACT_PROMPTS` asked *"What's the total building footprint **after the
addition**?"* while the pattern was `footprint\s+(?:is|of)?\s*N`. The single
most likely reply — echoing the question — matched nothing. **After writing a
prompt, feed its own words back through `extract_facts()`.**

---

## 1. Architecture

```
app/builder/
  jurisdictions.py   registry: EnvelopeRules, register_*, raises on unknown
  rules/             one module per city; importing the package registers all
  triggers.py        ReviewTrigger + Austin's evaluator + the dispatcher
  envelope.py        shared arithmetic; NUMBERS come from the registry
  facts.py           FactSheet, Provenance; set() refuses downgrades
  project.py         PermitProject, FACT_PROMPTS, FACT_READBACK
  conversation.py    deterministic extraction + respond()
  extract_llm.py     Haiku second pass, span-grounded
  hedging.py         one rule set, shared by both extractors
  slots.py           reads the SAME checklist the scanner grades against
```

The arithmetic is shared and the **numbers** are per city, so a homeowner
comparing two cities gets the same shape of answer with different limits in it.

---

## 2. Phase 1 — research

Same discipline as `new_jurisdiction.md` §1. What the builder needs that the
scanner does not:

- **The review disciplines by name**, as the city names them, with citations.
- **What resolves each one** — which of the *existing* `FACT_PROMPTS` keys
  would settle it. You may **not** invent fact keys; the vocabulary is fixed
  and shared across cities.
- **The envelope numbers**, or an honest statement that the city has none of
  that shape. NYC and SF are the reference for the second case.
- **Which reviews can never be settled by conversation.** A Historic Resources
  Inventory listing is a lookup the user must go do. Model it as a terminal
  UNKNOWN with `resolves_with=()` and say so in the `reason`.

---

## 3. Phase 2 — the rules module

Create `app/builder/rules/<slug>.py`. Importing the package registers it; there
is no import list to edit.

```python
from ..jurisdictions import EnvelopeRules, register_envelope, register_triggers
from ..triggers import ReviewTrigger, UNKNOWN, YES, NO

def evaluate_<slug>_triggers(facts, *, today=None) -> tuple[ReviewTrigger, ...]:
    ...

register_triggers("<slug>", evaluate_<slug>_triggers)
register_envelope("<slug>", EnvelopeRules(basis=..., citation=..., ...))
```

**Hard rules:**

- **Tri-state is mandatory.** A fact that is `None` produces UNKNOWN, never NO.
  Fail closed. An unresolved trigger is not a passing one.
- Every `resolves_with` entry must be a real `FACT_PROMPTS` key.
- Every `requires_documents` id must exist in that city's checklist YAML.
- Where a citation cannot be verified, **say so in the `reason`** rather than
  inventing a section number.
- Leave `EnvelopeRules` fields `None` when the city has no such concept, and
  explain why in a comment. See §0.3.
- Write the `reason` for a homeowner, not for a reviewer, and **never mention
  another city**. See §0.4.

---

## 4. Phase 3 — scenarios

Write `data/builder_scenarios/matrix/<slug>.json`. Full contract and
conventions in `MATRIX.md`; the essentials:

- Two permit types, two conversations each.
- A **seed** no other city uses, so invented numbers cannot collide and let one
  city pass on another's arithmetic.
- A **persona** no other city has. Author the non-cooperative conversation in
  that voice.
- `cooperative` states facts plainly and must pass in **both** harness modes —
  so use phrasings the deterministic patterns document.
- The tuned conversation carries `must_not_extract`: keys that must stay unset
  after a turn admitting ignorance.
- Exercise **both** hedge strengths: a strong one that suppresses everything in
  scope, and a weak quantity hedge where a boolean in the same clause survives.

**Best practice, learned the hard way:** have a *separate agent* author these,
with its own seed and persona, and instruct it not to bend a scenario to go
green. Three of the highest-value bugs in this matrix were found by an author
refusing to make its own test pass.

---

## 5. Phase 4 — verify

Run from the **repo root**, not from `backend/` — several helpers resolve paths
relative to the root, and `cd backend` in a compound command has silently
broken this before.

```bash
# registration + no leak
python -c "
import sys; sys.path.insert(0,'backend')
from app.builder.jurisdictions import supported_jurisdictions, envelope_rules
from app.builder.triggers import evaluate_triggers
from app.builder.facts import FactSheet
print(sorted(supported_jurisdictions()))
t = evaluate_triggers(FactSheet(), jurisdiction='<slug>')
print(len(t), 'reviews,', sum(1 for x in t if x.is_unknown), 'UNKNOWN on empty facts')
assert not any('Austin' in x.name for x in t)
print(envelope_rules('<slug>'))
"

python scripts/run_builder_matrix.py --only <slug> --no-llm   # fast, free, offline
python scripts/run_builder_matrix.py --only <slug>            # run TWICE — Haiku is non-deterministic
cd backend && python -m pytest tests/ -q
```

**Checklist:**

- [ ] `supported_jurisdictions()` includes the slug
- [ ] Reviews are the city's own; no other city named in any user-visible string
- [ ] Most triggers are UNKNOWN on an empty `FactSheet` (fail-closed)
- [ ] Matrix 2/2 in `--no-llm` **and** twice with Haiku
- [ ] Full backend suite green
- [ ] Any red that is a **real defect** is kept red and reported, not bent green

---

## 6. Gotchas that cost time

- **`dev_mode` is derived**, not a setting: `not settings.stripe_secret_key`.
  There is no `DEV_MODE` env var. To exercise a scan with no charge, start the
  backend with `STRIPE_SECRET_KEY=""` **and** `ENABLE_PERMIT_BUILDER=true`.
- **Run uvicorn with `--reload`** before verifying a fix, or the server serves
  pre-edit code and a working fix looks broken.
- **Tests must not call the model.** `builder_llm_extraction` is off via
  `tests/conftest.py`; without it the suite needs network and a key, and costs
  money to run.
- The pytest wrapper sometimes hangs after the run completes. Redirect to a
  file **outside** the job directory and read it in a separate call.

---

## 7. Not solved

Name these rather than rediscovering them.

- **NYC and SF cannot compute a numeric envelope**, by design — the fact
  vocabulary carries no zoning district. Adding one is a `FACT_PROMPTS` change
  that touches every city.
- **Defect discovery has not decelerated.** Each new testing surface — another
  person, another city, another differently-seeded author — has produced fresh
  §0.5-class bugs. Treat that rate, not the fixed count, as the readiness
  signal, and get real projects through it rather than more synthetic ones.
