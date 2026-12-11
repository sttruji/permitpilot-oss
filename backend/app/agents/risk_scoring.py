"""
Risk Scoring Agent — Phase 2

Dedicated scoring node that runs between policy_retrieval and report_generation.
Applies calibrated per-agent weights and per-finding confidence to produce:

  - readiness_score (0–100)  : weighted deduction from 100
  - correction_risk (str)    : High / Medium / Low
  - confidence_score (str)   : High / Medium / Low

Key upgrade over the flat deduction table in report_generation:
  Each deduction = base_deduction × agent_weight × finding.confidence

This means LLM-generated findings (vision, consistency, policy) automatically
reduce the raw deduction proportionally to the model's stated confidence, while
deterministic findings (form number matches, regex extractions) carry full weight.

See docs/agents/risk_scoring.md for design notes.
"""

from __future__ import annotations

from typing import Any, Optional

from .state import Finding, PermitReviewState


# ── per-agent weights ─────────────────────────────────────────────────────────
# Reflect how reliable each agent's findings are in practice.
# 1.0 = fully calibrated / deterministic  0.7 = LLM-heavy / speculative
_AGENT_WEIGHTS: dict[str, float] = {
    "missing_document":  1.00,   # 3-tier deterministic + batched LLM
    "field_validator":   0.90,   # regex anchors + LLM extraction
    "zoning":            0.95,   # GIS API (authoritative), minor geocoding error risk
    "site_plan":         0.85,   # vision LLM; text fallback lowers accuracy
    "solar_site_plan":   0.85,   # vision LLM; subtype-aware schema
    "kitchen_bath_plan": 0.85,   # vision LLM; remodel floor-plan schema
    "decks_plan":        0.85,   # vision LLM; deck framing / detail / site schema
    "garage_conv_plan":  0.85,   # vision LLM; conversion floor-plan schema
    "electrical_panel_plan": 0.85,  # vision LLM; service-upgrade spec/plan schema
    "addition_plan":     0.85,   # vision LLM; addition plan-set schema
    "plan_consistency":  0.85,   # tier-1 deterministic, tier-2 LLM cross-check
    "adu_agent":         0.80,   # signal scan; heuristic, not rule-lookup
    "solar_agent":       0.80,   # signal scan; heuristic, not rule-lookup
    "kitchen_bath_agent": 0.80,  # signal scan; heuristic, not rule-lookup
    "decks_agent":       0.80,   # signal scan; heuristic, not rule-lookup
    "garage_conversion_agent": 0.80,  # signal scan; heuristic, not rule-lookup
    "electrical_panel_agent": 0.80,   # signal scan; heuristic, not rule-lookup
    "addition_agent":    0.80,   # signal scan; heuristic, not rule-lookup
    "policy_retrieval":  0.70,   # TF-IDF + LLM synthesis; citations only
    "classification":    0.90,
}
_DEFAULT_WEIGHT = 0.75


# ── base deduction table ──────────────────────────────────────────────────────
# Starting deduction before agent_weight × confidence × applicability scaling.
_BASE_DEDUCTIONS: dict[tuple[str, str], float] = {
    ("missing",      "critical"): 15.0,
    ("missing",      "high"):      8.0,
    ("missing",      "medium"):    3.0,
    ("missing",      "low"):       1.0,
    ("inconsistent", "critical"): 12.0,
    ("inconsistent", "high"):      6.0,
    ("inconsistent", "medium"):    2.0,
    ("ambiguous",    "critical"):  5.0,
    ("ambiguous",    "high"):      3.0,
    ("ambiguous",    "medium"):    1.0,
}

# Applicability multiplier — lets conditional checklist items that the agent
# couldn't confirm apply at all deduct much less than confirmed-applicable
# findings. Without this, a battery / ESS item on a PV-only packet (where
# `includes_battery_storage` couldn't be confirmed) would still cost several
# points of score even though the soften-logic already demoted it from
# missing→ambiguous.
_APPLICABILITY_MULTIPLIER: dict[str, float] = {
    "applies":        1.00,
    "unknown":        0.15,   # heavy de-weight — almost certainly doesn't apply
    "does_not_apply": 0.0,    # should not be in findings at all; defensive
}
_DEFAULT_APPLICABILITY = "applies"

# Small bonus for confirmed-present findings (caps at +5 total to avoid gaming)
_PRESENT_BONUS = 0.5
_MAX_BONUS = 5.0

#: Most of the 100 points a packet can lose to its DOCUMENT list.
#:
#: The deduction table is absolute — 15 points per missing critical — while the
#: number of critical documents varies by city and permit type. Measured across
#: the shipped checklists, the maximum a packet could lose to its own document
#: list is:
#:
#:     nyc/addition            193      austin/addition       172
#:     nyc/interior_remodel    153      san_jose/addition     146
#:
#: against a scale of 100. So the score saturated long before the packet was
#: actually empty: a New York remodel missing SEVEN of fourteen documents read
#: 0, and so did one missing all fourteen. At zero the number stops carrying
#: information, which is the one thing a readiness score has to do.
#:
#: It looked like a New York problem because NYC's process is a filing gate —
#: RDP seal, LMP, LME, asbestos, LPC, TPP are all genuinely "you cannot file
#: without this", so 8 to 10 of its items are honestly critical. The severity
#: labels are right; the arithmetic was wrong everywhere and worst there.
#:
#: The document list is now scored as a PROPORTION of itself: missing all of it
#: costs this much, missing none of it costs nothing, and the points in between
#: mean what they look like. Quality findings — inconsistencies, plan-reading
#: problems, zoning — keep their absolute weights and deduct from 100
#: independently, so a packet that is complete but wrong can still score badly.
_DOCUMENT_BUDGET = 80.0

#: The agent that defines what the document list IS.
#:
#: Review agents cite checklist ids so their findings fold into the right row,
#: but a city review runs against every permit type and cites requirements that
#: are not on every checklist — the cellar/basement determination is on the NYC
#: ADU and garage-conversion lists and on neither of the others. Letting a
#: review finding introduce an id would let it ADD a row to the denominator it
#: is being measured against, which is the same shape of error as the inflated
#: denominator above. So a review agent may only fold INTO a requirement the
#: checklist agent already reported; anything else keeps its absolute weight.
#:
#: If the checklist agent produced nothing at all — an upstream failure — there
#: is no list to be a proportion of, and every finding falls back to absolute
#: deductions, which is the behaviour that predates this scaling.
_CHECKLIST_AGENT = "missing_document"


# ── node entry point ──────────────────────────────────────────────────────────

def run(state: PermitReviewState) -> dict[str, Any]:
    log: list[str] = []
    errors: list[str] = []

    log.append("[risk_scoring] starting")

    findings: list[Finding] = state.get("findings", [])
    all_pages: list[dict] = state.get("all_pages", [])

    # ── weighted deduction ────────────────────────────────────────────────────
    raw_score = 100.0
    bonus = 0.0
    deduction_log: list[dict] = []

    # One requirement, one deduction.
    #
    # The Missing Document agent reports "Asbestos Investigation (ACP-5) —
    # missing" and the New York review agent reports "No asbestos investigation
    # for a pre-1987 building". Same requirement, same packet, two findings,
    # both deducting — and nine of NYC's eleven review findings pair off with a
    # checklist item like this. The two agents were structurally invisible to
    # each other because the review agents emitted `checklist_id=None`.
    #
    # Both findings still SHOW: the review one carries the sequencing and the
    # reason, which the checklist row does not. Only the arithmetic changes.
    #
    # Deduplicating by keeping the FIRST finding for an id would make the score
    # depend on the order the agents happen to run in. The requirement is
    # charged at the strongest case any agent made for it instead, which is both
    # order-independent and fail-closed.
    doc_rows: dict[str, list[tuple[float, dict]]] = {}

    # What each requirement is worth if it is missing outright.
    #
    # This is the denominator, and it has to be weighted exactly like the
    # numerator or the endpoints drift. The first version of this fix summed a
    # raw severity table for the denominator while the numerator carried
    # agent_weight x confidence, so a packet with every single document missing
    # scored 37 instead of 0 — the ratio topped out at whatever the agents'
    # average confidence was. Weighting both sides means confidence and
    # applicability decide how much a requirement COUNTS toward the verdict,
    # not how bad it is to be missing, and "all of it is gone" reads as 1.0.
    doc_ceiling: dict[str, float] = {}
    bonused: set[str] = set()

    # The document list, as the checklist agent reported it. See _CHECKLIST_AGENT.
    document_list: set[str] = {
        cid for f in findings
        if f.get("agent") == _CHECKLIST_AGENT and (cid := f.get("checklist_id"))
    }

    for f in findings:
        status = f.get("status", "")
        severity = f.get("severity", "")
        agent = f.get("agent", "")
        conf = float(f.get("confidence", 0.75))
        applicability = f.get("applicability") or _DEFAULT_APPLICABILITY
        checklist_id = f.get("checklist_id")
        if checklist_id not in document_list:
            checklist_id = None

        weight = _AGENT_WEIGHTS.get(agent, _DEFAULT_WEIGHT)
        app_mult = _APPLICABILITY_MULTIPLIER.get(applicability, 1.0)
        base = _BASE_DEDUCTIONS.get((status, severity), 0.0)
        deduction = base * weight * conf * app_mult

        if checklist_id:
            # Every requirement that produced a finding is part of the list,
            # including the satisfied ones — they are what the packet gets
            # credit for having.
            doc_ceiling[checklist_id] = max(
                doc_ceiling.get(checklist_id, 0.0),
                _BASE_DEDUCTIONS.get(("missing", severity), 0.0)
                * weight * conf * app_mult,
            )

        if base:
            row = {
                "finding_title": f["title"],
                "agent": agent,
                "status": status,
                "severity": severity,
                "base_deduction": -round(base, 2),
                "agent_weight": weight,
                "confidence": conf,
                "applicability": applicability,
                "applicability_multiplier": app_mult,
                "weighted_deduction": -round(deduction, 2),
            }
            deduction_log.append(row)
            if checklist_id:
                doc_rows.setdefault(checklist_id, []).append((deduction, row))
            else:
                # Not a proportion of anything; keeps its absolute weight.
                raw_score -= deduction
        elif status == "present" and checklist_id not in bonused:
            if checklist_id:
                bonused.add(checklist_id)
            bonus = min(bonus + _PRESENT_BONUS * conf, _MAX_BONUS)

    # Charge each requirement once, at its strongest reading.
    doc_lost = 0.0
    for cid, rows in doc_rows.items():
        best = max(rows, key=lambda r: r[0])
        doc_lost += best[0]
        for _, row in rows:
            if row is best[1]:
                continue
            row["weighted_deduction"] = 0.0
            row["note"] = (
                f"already counted under '{cid}' — one requirement is deducted "
                f"once, however many agents report it"
            )

    # Apply the document proportion once.
    #
    # 0 % of the list unsatisfied costs nothing; 100 % costs the whole budget.
    # The endpoints are exact, which is what the old absolute table could not
    # do — it could deduct 193 points against a scale of 100, so "missing seven
    # of fourteen" and "missing all fourteen" were the same number: zero.
    doc_total = sum(doc_ceiling.values())
    if doc_total > 0:
        doc_penalty = _DOCUMENT_BUDGET * min(1.0, doc_lost / doc_total)
        raw_score -= doc_penalty
        log.append(
            f"[risk_scoring] documents: {doc_lost:.1f}/{doc_total:.1f} of the "
            f"list unsatisfied -> -{doc_penalty:.1f} of {_DOCUMENT_BUDGET:.0f}"
        )

    readiness_score = max(0, min(100, round(raw_score + bonus)))

    # A finding that invalidates the PREMISE caps the number, not just the band.
    #
    # Deductions are proportional, which is right for a packet that is missing
    # things and wrong for a packet that is complete and belongs to a different
    # building. The intake/drawing reconciliation produced exactly that: a
    # report whose first line read "if these are the drawings for a different
    # property, nothing else in this report applies to your project", printed
    # above a score of 84.
    #
    # 84 is arithmetically correct — the sheets ARE complete — and it is a
    # contradiction inside one document, which is the failure this whole
    # subsystem exists to avoid. Completeness of the wrong drawings is not a
    # measure of anything, so the score is capped into the band whose name
    # matches what the finding says.
    invalidating = [
        f for f in findings
        if f.get("title") in _PREMISE_INVALIDATING and f.get("status") != "present"
    ]
    if invalidating and readiness_score > _INVALIDATED_CEILING:
        log.append(
            f"[risk_scoring] {invalidating[0]['title']!r} invalidates the "
            f"premise — capping {readiness_score} at {_INVALIDATED_CEILING}"
        )
        readiness_score = _INVALIDATED_CEILING

    log.append(
        f"[risk_scoring] raw={raw_score:.1f}, bonus={bonus:.1f}, "
        f"final={readiness_score}"
    )

    # ── correction risk ───────────────────────────────────────────────────────
    correction_risk = _compute_correction_risk(findings, readiness_score)

    # ── confidence ────────────────────────────────────────────────────────────
    confidence_score = _compute_confidence(all_pages, findings)

    log.append(
        f"[risk_scoring] correction_risk={correction_risk}, "
        f"confidence={confidence_score}"
    )

    return {
        "readiness_score": readiness_score,
        "correction_risk": correction_risk,
        "confidence_score": confidence_score,
        "agent_log": log,
        "errors": errors,
        "risk_deduction_log": deduction_log,
    }


# ── the readiness band ────────────────────────────────────────────────────────

#: Score at or above which a packet reads as essentially ready to file.
#:
#: Set against what the score now measures. With the document list scored as a
#: proportion of an 80-point budget, a packet missing a quarter of its documents
#: lands near 80 — so the old 80 threshold called that "High Readiness", which
#: is the wrong answer in the expensive direction. 90 is roughly "missing under
#: a tenth of the list by severity weight".
_HIGH_READINESS = 90

#: Below this the packet is missing something like a third of its list.
_MEDIUM_READINESS = 70

#: The values `_compute_correction_risk` emits. Anything else is a bug upstream,
#: and `readiness_label` treats it as "cannot rule out a blocker".
_KNOWN_RISKS = {"high", "medium", "low"}

_LABELS = {
    "high": "High Readiness",
    "medium": "Medium Readiness",
    "low": "Low Readiness",
}

#: Findings that make the rest of the report a measurement of the wrong thing.
#:
#: Matched by TITLE rather than by severity, because severity is about how much
#: a problem costs and this is about whether the other numbers mean anything.
#: A packet can be missing five critical documents and still be a true
#: description of the applicant's project; a packet of somebody else's drawings
#: cannot, however complete it is.
#:
#: Deliberately a short, explicit list. "Any critical finding invalidates the
#: premise" would be false — most critical findings are ordinary missing
#: documents — and would flatten every serious packet to the same number.
_PREMISE_INVALIDATING = frozenset({
    "Drawings are for a different address than the project",
})

#: The most a packet can score once its premise is in doubt. Inside the Low
#: band, so the number and the label finally say the same thing.
_INVALIDATED_CEILING = _MEDIUM_READINESS - 1


def readiness_label(score: int, correction_risk: Optional[str] = None) -> str:
    """
    The band shown next to the number.

    **A blocker caps the label, whatever the number says.** A packet missing
    exactly one critical document — the LPC approval, an ACP-5 — scores in the
    nineties, because it genuinely has almost everything. It also cannot be
    filed. Reading "High Readiness" there is the expensive direction to be
    wrong in: the applicant submits, and the counter rejects it.

    `correction_risk` is what already knows this — it returns High whenever a
    confirmed critical item is missing or inconsistent — so the band defers to
    it rather than walking the findings a second time and drifting from it.

    Passing no `correction_risk` falls back to the thresholds alone. That is
    for callers that genuinely only have a number (a rescan history row); it is
    not a default to reach for, because it is the reading that cannot see
    blockers.

    An unrecognised risk value caps too. The column is not constrained and the
    dev database already holds a row reading `moderate` — an exact match on
    "High" fails OPEN there, which is the direction that tells an applicant a
    blocked packet is ready to file. "High Readiness" is the claim that needs
    positive evidence, so anything this function cannot read is not evidence.
    """
    if score >= _HIGH_READINESS:
        band = "high"
    elif score >= _MEDIUM_READINESS:
        band = "medium"
    else:
        band = "low"

    risk = (correction_risk or "").strip().lower()
    if band == "high" and risk and (risk == "high" or risk not in _KNOWN_RISKS):
        band = "medium"

    return _LABELS[band]


# ── helpers ───────────────────────────────────────────────────────────────────

def _compute_correction_risk(findings: list[Finding], readiness_score: int) -> str:
    # Confirmed-blocker count — only items the agent is sure DO apply.
    def _is_confirmed(f: Finding) -> bool:
        return (f.get("applicability") or _DEFAULT_APPLICABILITY) != "unknown"

    critical_blockers = [
        f for f in findings
        if f["severity"] == "critical"
        and f["status"] in ("missing", "inconsistent")
        and _is_confirmed(f)
    ]
    high_issues = [
        f for f in findings
        if f["severity"] == "high"
        and f["status"] in ("missing", "inconsistent", "ambiguous")
    ]
    # Weight by the same applicability multiplier so unknown-applicability
    # items don't push a packet into "High risk" on their own.
    weighted_high = sum(
        _AGENT_WEIGHTS.get(f.get("agent", ""), _DEFAULT_WEIGHT)
        * float(f.get("confidence", 0.75))
        * _APPLICABILITY_MULTIPLIER.get(f.get("applicability") or _DEFAULT_APPLICABILITY, 1.0)
        for f in high_issues
    )

    if critical_blockers or readiness_score < 50:
        return "High"
    if weighted_high >= 1.5 or readiness_score < 70:
        return "Medium"
    return "Low"


def _compute_confidence(all_pages: list[dict], findings: list[Finding]) -> str:
    """
    Packet-level confidence: how much we trust the overall analysis.
    Distinct from per-finding confidence.
    """
    if not all_pages:
        return "Low"

    total = len(all_pages)
    ocr_count     = sum(1 for p in all_pages if p.get("ocr_used"))
    unknown_count = sum(1 for p in all_pages if (p.get("sheet_type") or "unknown") == "unknown")
    avg_page_conf = sum(float(p.get("confidence", 0.5)) for p in all_pages) / total

    ocr_ratio     = ocr_count / total
    unknown_ratio = unknown_count / total

    # Finding-level confidence: what fraction of findings have high confidence
    if findings:
        avg_finding_conf = sum(float(f.get("confidence", 0.75)) for f in findings) / len(findings)
    else:
        avg_finding_conf = 0.75

    overall = (avg_page_conf * 0.6) + (avg_finding_conf * 0.4)

    if ocr_ratio > 0.30 or unknown_ratio > 0.40 or overall < 0.55:
        return "Low"
    if ocr_ratio > 0.10 or unknown_ratio > 0.20 or overall < 0.70:
        return "Medium"
    return "High"
