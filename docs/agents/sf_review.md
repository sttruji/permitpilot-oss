# `sf_review` — San Francisco cross-cutting review

**Added 2026-08-15.** Sits in the graph position `austin_review` and `nyc_review`
occupy: a conditional detour between the workflow-entry node and
`missing_document`, reached only when
`jurisdictions.normalize(state["jurisdiction"]) == SAN_FRANCISCO`. The node also
guards itself, so it is safe to call directly in tests and cannot leak findings
through a graph rewiring.

Research trail: [`docs/research/san_francisco_permits.md`](../research/san_francisco_permits.md).

---

## Why this node exists, and why its severities look different

The playbook's question is *what shape do this city's failures have?* Four
cities, four answers:

| City | Rejection surface | Node emits |
|---|---|---|
| San José | Document completeness | (no node — the checklist is the model) |
| Austin | Eleven parallel technical reviews | `austin_review` — discipline warnings |
| NYC | A **filing gate** — who may legally submit | `nyc_review` — `critical` blockers |
| **San Francisco** | A **discretionary clock** | `sf_review` — **exposure**, mostly `high` |

Planning Code §311 gives neighbours **30 days** on any residential alteration in
an RH or RM district that increases exterior dimensions. Discretionary Review
then lets the Planning Commission take a project that meets *every* requirement
of the Planning Code. So a San Francisco packet can be technically perfect,
correctly filed by an eligible applicant, and still lose two months.

That is why almost nothing here is `critical`. `nyc_review` reserves `critical`
for **unfileable** — no Registered Design Professional means the filing cannot
be made at all. Nearly nothing in San Francisco is unfileable. What SF findings
describe is **exposure**: a clock the applicant has not planned for, a parallel
approval path they have not been told about, a prerequisite determination that
is missing. The wording says *what will happen*, not *what is missing*.

**The one genuine `critical` is the ADU program fork**, and it earns it on the
same reasoning a missing RDP does. San Francisco runs a State program and a
Local program with different document sets, different clocks and different
appeal exposure. A packet that does not declare which one it is filed under is
not missing a document — it means *we cannot tell the applicant which documents
they need*. That is a different and worse failure than an incomplete set.

---

## What it deliberately does not do

**No California code findings.** San Francisco enforces the CRC, CEC, CPC, CMC,
Title 24 and CALGreen exactly as San José does, and the shared type-specialist
agents already cover them — correctly, since `applies_california_code()`
replaced `is_san_jose()`. Restating them here would duplicate knowledge across
two modules, which is the bug `code_vocabulary` exists to prevent.

This is the cleanest expression of the fourth city's lesson: **the thing that
makes San Francisco different is not its code, it is its process.**

---

## Findings

| # | Finding | Severity | Trigger |
|---|---|---|---|
| 1 | §311 notification not addressed | high | exterior expansion, not a State-program ADU |
| 2 | Historic status without a determination | high | Article 10/11 or Category A/B referenced |
| 3 | §317 unit loss not addressed | high | demolition / merger / unauthorized unit scope |
| 4 | ADU program not declared | **critical** | `adu`/`jadu` with neither vocabulary present |
| 5 | JADU filed under the Local program | **critical** | JADU + Local declared |
| 6 | JADU sanitation arrangement not stated | medium | JADU, bathroom arrangement undetermined |
| 7 | Agent-filed — verify 30-day authorization | medium | agent filing signals |
| 8 | Superseded code edition cited | high | 2016/2019/2022 cited, no 2025 |
| 9 | Packet asserts a parking requirement SF lacks | medium | "replacement parking is required" etc. |
| 10 | Site permit — addenda schedule not referenced | medium | site permit path, no schedule |

Finding 9 is worth noting: it fires on a packet that is *wrong in the
applicant's favour*. San Francisco abolished parking minimums in January 2019,
so a sheet describing replacement parking as required has almost certainly been
adapted from another jurisdiction's template — which is worth checking for
elsewhere in the set.

---

## Two detectors that read the answer, not the label

**`_adu_program()`** returns `"state"`, `"local"`, or `None`. `None` means *not
stated*, which is the finding — it does not mean "neither", because every SF ADU
is filed under one of the two. When both vocabularies appear the packet is
contradicting itself and it returns `None` for the same reason: an ambiguous
declaration is not a declaration.

**`_jadu_owner_occupancy_applies()`** returns `True` / `False` / `None`. This is
the trap NYC's `_landmark_status` was written for — "sanitation facilities"
appears on a form whether or not anything was filled in, so a keyword hit proves
nothing. Here the two outcomes have genuinely different vocabulary (a shared
bath versus a private one), so both are detectable and `None` stays honest.

AB 1154, effective 2026-01-01, made this rule *conditional*: a JADU needs owner
occupancy **only** where it shares sanitation facilities with the main dwelling.
That is a fourth distinct answer on an axis where the other three cities give
flat ones, and it affects San José too.

---

## State flags

Authoritative in `evaluate_condition`, exactly like the `gc_*`, `ep_*`, `atx_*`
and `nyc_*` families.

```
sf_section_311_exposure          sf_adu_program ("state" | "local" | None)
sf_historic_resource             sf_adu_state_program
sf_historic_determination_present  sf_adu_local_program
sf_unit_loss_scope               sf_jadu_owner_occupancy
sf_agent_filed                   sf_site_permit_path
sf_review_gates
```

`sf_adu_state_program` and `sf_adu_local_program` are **`None` when the program
is undeclared, not `False`.** `False` would tell `evaluate_condition` the item
*does not apply*, silently dropping the Notice of Addition and Rent Board items
from a Local-program packet that merely forgot to say so. Undeclared is
*unknown*, and finding #4 is what surfaces it.

---

## Known weaknesses

1. **§317 thresholds are not computed.** The "tantamount to demolition"
   percentage tests live in a Code Implementation Document that Phase 1 did not
   locate, so the node flags the *scope* and asks for the applicant's conclusion
   rather than deriving it.
2. **§311 exemptions are not encoded.** ZA Bulletin 4 enumerates alterations
   exempt from notification; the dimensional tests were not extracted. The node
   therefore over-triggers on small exterior work rather than asserting an
   exemption it has not verified — the safer direction, but it will produce
   false positives on genuinely exempt jobs.
3. **The Local-program envelope exemption is not detected.** A Local ADU built
   wholly within an existing building envelope is §311-exempt, but that test
   needs drawing geometry the light tier does not have.
4. **Zoning district is inferred, not looked up.** `_RH_RM_SIGNALS` only raises
   confidence when a district is named on the sheet. SF has good open GIS and a
   real parcel lookup would make this exact; `supports_zoning_lookup` is `False`
   until one exists.
5. **No real SF packets have been run through it.** Every signal list is derived
   from the published sources, not from observed drawings. Expect the alias
   lists to need widening on first contact — that is what happened in all three
   previous cities.
