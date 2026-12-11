# NYC Review Agent

Jurisdiction-specific review node for New York City packets. Companion to
[`austin_review`](../research/austin_permits.md); the two occupy the same
position in the graph and follow the same contract, but they are answering
different questions about their cities.

- **Module:** `backend/app/agents/nyc_review.py`
- **Node name:** `nyc_review`
- **Runs when:** `jurisdictions.normalize(state["jurisdiction"]) == "nyc"`
- **Research trail:** `docs/research/nyc_permits.md`
- **Tests:** `backend/tests/test_jurisdiction_routing.py` (the NYC section)

---

## Purpose

Austin's cross-cutting surface is **eleven parallel technical reviews**: the
packet is complete, and eleven desks each look at it. NYC's is a **filing
gate**: the question is less "will this pass review" than "is this filing
legally submittable at all."

That difference is the whole design. In San José and Austin a homeowner or
contractor can pull most residential permits themselves. In New York City they
usually cannot:

- a **NYS PE or RA** must be the Applicant of Record and must submit the filing
- a **Licensed Master Plumber** must file anything touching plumbing or fuel gas
- a **Licensed Master Electrician** must file the electrical work
- only a **licensed General Contractor** can request the work permit
- **DEP**, **LPC** and sometimes **FDNY** have to be satisfied before or
  alongside DOB

A NYC packet can be technically excellent and still be unfileable. That is why
the licensing findings here carry higher severity than anything `austin_review`
emits, and why the missing-RDP finding is the only `critical` in either node.

---

## Graph position

```
<type-specialist entry agent>
        │
        ├── jurisdiction == austin → austin_review ──┐
        ├── jurisdiction == nyc    → nyc_review ─────┤
        └── otherwise ───────────────────────────────┤
                                                     ▼
                                             missing_document
```

Routing lives in `graph.route_after_entry`, driven by
`_JURISDICTION_REVIEW_NODES` — a dict keyed on slug, so a fourth city is a row
rather than another `elif`, and the conditional-edge map is derived from the
same dict so a router return value can never point at an unwired node.

`run()` guards itself as well as being guarded by the router: it returns
`{"agent_log": [...]}` and nothing else for any non-NYC jurisdiction. That makes
it safe to call directly in tests and means it cannot leak findings if the graph
is ever rewired.

---

## Inputs

| Field | Source | Use |
|---|---|---|
| `jurisdiction` | user-declared, required | guard |
| `classified_permit_type` | `classification` | type-derived scope defaults |
| `all_pages` | `ingestion` | corpus (capped at `CORPUS_CHARS_PER_PAGE` per page) |
| `sheet_index` | `ingestion` | corpus |

LLM-free and heuristic, like the other entry agents, so it runs on the light
tier where there is no budget for a vision or model pass.

## Outputs

| State field | Meaning |
|---|---|
| `nyc_rdp_identified` | a NYS PE/RA is named — required Applicant of Record |
| `nyc_plumbing_scope` | plumbing/fuel-gas work present — only an LMP may file it |
| `nyc_licensed_plumber_identified` | an LMP / LAA filing is referenced |
| `nyc_electrical_scope` | electrical work present — only an LME may file it |
| `nyc_licensed_electrician_identified` | an LME / ED16A filing is referenced |
| `nyc_asbestos_investigation_required` | pre-1987 build — DEP ACP-5/ACP-7 before permit |
| `nyc_year_built` | construction year, explicit if stated else inferred |
| `nyc_landmark_or_historic` | LPC permit required **before** the DOB filing |
| `nyc_co_change` | Alteration-CO — new/amended Certificate of Occupancy |
| `nyc_flood_zone` | BC Appendix G / substantial-improvement math |
| `nyc_ess_present` | battery storage — FDNY COA + 3 RCNY §608-01 |
| `nyc_cellar_conflict` | "cellar" used alongside habitable space |
| `nyc_review_gates` | gates and agencies this packet likely passes through, for the report |

All are `None` on San José and Austin reviews. The `nyc_*` family is
authoritative in `evaluate_condition`, checked before any corpus keyword scan,
in a block guarded by `_is_nyc`.

---

## The two thresholds worth understanding

### April 1, 1987 — asbestos

DEP requires an investigation before a DOB permit for any building constructed
before **April 1, 1987**; AC §28-106.1 exempts buildings after it. This is a
better threshold than Austin's rolling 45-year historic window because it is a
fixed calendar date, so a packet that states its construction year answers it
deterministically.

Two deliberate choices in `_construction_year()`:

1. **An explicit "year built" wins.** Only if none is found does the agent fall
   back to the oldest plausible year on the sheets.
2. **Code vintages are excluded from the fallback.** NYC drawings routinely cite
   the **1968 Building Code** and the **1961 Zoning Resolution** on alterations
   to existing buildings, and 1987 itself appears whenever the packet correctly
   states the asbestos rule. A naive oldest-year scan reads all of those as
   construction dates. `_CODE_VINTAGE_YEARS` filters them.

An **unknown** year is treated as pre-1987, not post. Most of the city's housing
stock predates 1987, so assuming the exemption is the unsafe direction — the
same reasoning `austin_review` applies to an unparseable square footage.

### Basement vs. cellar

A **basement** has at least half its height above curb level and is a story; a
**cellar** has more than half below and is not. A cellar generally cannot hold a
legal dwelling unit, and City of Yes lists basement apartments among the
eligible ADU typologies while cellar apartments are not eligible.

The finding fires only when the packet uses "cellar" **and** describes habitable
space **and** the type is one where a unit could be created (`adu`,
`garage_conversion`, `addition`). A cellar described as storage or mechanical
space is not flagged — that is the normal, legal case.

---

## Findings

| # | Finding | Severity | Fires when |
|---|---|---|---|
| 1 | No Registered Design Professional identified | **critical** | no PE/RA signal anywhere |
| 2 | Plumbing scope with no LMP filing | high | plumbing scope, no LMP reference |
| 3 | Electrical scope with no LME filing | high | electrical scope, no LME reference |
| 4 | No asbestos investigation for a pre-1987 building | high | pre-1987 (or unknown), no ACP reference |
| 5 | Landmark / historic district — LPC precedes the DOB filing | high | any landmark signal |
| 6 | Occupied building with no Tenant Protection Plan | high | occupancy signal, no TPP |
| 7 | No NYCECC analysis on the plans | medium | no energy-code signal |
| 8 | No special inspections / Technical Reports identified | medium | no TR/special-inspection signal |
| 9 | Flood zone without a substantial-improvement calculation | high | flood signal, no calculation |
| 10 | Cellar referenced alongside habitable space | high | see above |
| 11 | Energy storage requires an FDNY Certificate of Approval | high | ESS signal on a `solar_storage` packet |

### On the severity of finding 1

It is `critical` but carries `confidence=0.6`, and the description says so out
loud: a professional seal is usually a **stamped image**, not text, so a light
tier text scan can miss a sealed set. The finding tells the reader to check the
title block before treating it as an omission. That is the same "tier
limitation, not a checklist gap" honesty the Austin dossier applies to
line-art structural sheets.

---

## Known weaknesses

- **Finding 1 will false-positive on image-only title blocks.** See above. The
  deep tier is where this should be resolved; the light tier cannot see a stamp.
- **Every real test packet is a landmark case.** The packets came from LPC
  presentation materials (see `data/test_packets/README.md`), and LPC only sees
  landmarked buildings and historic districts. So finding 5 fires on all of
  them by construction, and the set says nothing about how the node behaves on
  ordinary NYC work. A non-landmark plan set still needs sourcing.
- **`_ELECTRICAL_SIGNALS` includes "meter" and "riser"**, which appear on
  plumbing risers and water meters too. The consequence is a spurious LME
  finding on a plumbing-only job — annoying rather than dangerous, but it is a
  known source of noise.
- **Scores are untuned.** No baseline has been established against real NYC
  packets yet; the first runs are recorded as measurements, not targets.
- **Zoning is declarative.** `supports_zoning_lookup=False` for NYC, and no ZoLa
  integration exists, so FAR, yards and sky exposure plane land as "show your
  math" findings rather than computed checks — the same posture Austin takes on
  Subchapter F.
