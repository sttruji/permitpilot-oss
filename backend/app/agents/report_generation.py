"""
Report Generation Agent — Phase 1

Final node in the LangGraph pipeline. Consumes all findings from upstream
validation agents and produces:

  1. Readiness Score (0–100) — deterministic, deduction-based, fully auditable.
  2. Correction-Risk Score  — High / Medium / Low.
  3. Confidence Score       — High / Medium / Low, derived from packet quality.
  4. Executive summary      — 3–5 sentence narrative via Claude Haiku.
  5. Structured report dict — written to state.report for API / PDF renderer.

No validation logic lives here. This agent only aggregates, scores, and narrates.

See docs/agents/report_generation.md for full design notes.
"""

from __future__ import annotations

import json
import logging
import os
import re
from datetime import datetime, timezone
from typing import Any, Optional

from ..core.llm import call_claude
from . import risk_scoring
from .risk_scoring import readiness_label
from .jurisdictions import get_jurisdiction, resolved_display_name_for

from .state import Finding, PermitReviewState

log = logging.getLogger(__name__)

_SUMMARY_MODEL = "claude-haiku-4-5-20251001"

# Scoring lives in risk_scoring, which this module calls when the graph did not
# already run it. There used to be a second deduction table here for that case;
# it drifted into a bug the other copy did not have, so there is now one.


def _disclaimer(jurisdiction: str | None) -> str:
    """
    The report's last sentence, naming the office THIS applicant files with.

    It ended "...confirm requirements directly with the San José Development
    Services Permit Center" on every report in every city, so an Austin or New
    York applicant was pointed at a California office. A closing line telling
    somebody where to go is a bad place to name the wrong city.

    Falls back to a city-neutral phrase rather than a default office: pointing
    an unknown jurisdiction at a named counter is the failure being fixed.
    """
    spec = get_jurisdiction(jurisdiction)
    where = (
        f"the {spec.permit_authority}" if spec
        else "your local permitting authority"
    )
    return (
        "PermitPilot is an informational pre-submission readiness tool. "
        "It does not provide legal, architectural, engineering, or official city approval. "
        "Final permit decisions are made by the relevant government agency and licensed "
        "professionals where applicable. Always confirm requirements directly with "
        f"{where} before submitting."
    )


def with_current_label(report: Optional[dict]) -> Optional[dict]:
    """
    Recompute `readiness_label` from the score rather than serving the frozen one.

    The label is derived, and it was being persisted inside the report JSON at
    scan time — so a report rendered under the old bands kept saying "High
    Readiness" while `/reviews` computed "Medium Readiness" from the same score
    and risk. The dashboard row and the detail banner for one review disagreed.

    The score and the correction risk are the stored facts. The band is a
    reading of them, and a reading has to come from whatever the current rule
    is, or every threshold change leaves old reports asserting the old one.

    Copied rather than mutated: `review.report` is the ORM-attached dict, and
    writing through it would mark the row dirty and persist the derived value
    right back into the column this is working around.
    """
    if not report:
        return report
    scores = report.get("scores")
    if not isinstance(scores, dict) or scores.get("readiness_score") is None:
        return report
    return {
        **report,
        "scores": {
            **scores,
            "readiness_label": readiness_label(
                scores["readiness_score"], scores.get("correction_risk")
            ),
        },
    }

# ── node entry point ──────────────────────────────────────────────────────────

def run(state: PermitReviewState) -> dict[str, Any]:
    log: list[str] = []
    errors: list[str] = []

    log.append("[report_generation] starting")

    findings: list[Finding] = state.get("findings", [])
    all_pages: list[dict] = state.get("all_pages", [])
    documents: list[dict] = state.get("documents", [])
    extracted_fields: dict = state.get("extracted_fields") or {}
    classified_permit_type = state.get("classified_permit_type") or state.get("permit_type") or "adu"
    address = state.get("address") or _extract_address_from_fields(extracted_fields)
    review_id = state.get("review_id", "unknown")
    jurisdiction = state.get("jurisdiction")

    # ── 1. Score ─────────────────────────────────────────────────────────────
    # Use risk_scoring agent output if available (weighted); fall back to flat deduction.
    pre_score = state.get("readiness_score")
    if pre_score is not None:
        readiness_score = pre_score
        correction_risk = state.get("correction_risk") or _compute_correction_risk(findings, readiness_score)
        confidence = state.get("confidence_score") or _compute_confidence(all_pages)
        deductions = state.get("risk_deduction_log") or []
        log.append("[report_generation] using risk_scoring agent scores")
    else:
        # Run the scoring agent here rather than keeping a second deduction
        # table. The flat one that used to live in this file subtracted an
        # absolute amount per finding, which meant a New York packet could lose
        # 193 points against a scale of 100 — it read 0 whether the applicant
        # was missing half their documents or all of them. That bug was fixed
        # in risk_scoring, and a copy of the rule here is a copy of the bug.
        scored = risk_scoring.run(state)
        readiness_score = scored["readiness_score"]
        deductions = scored["risk_deduction_log"]
        correction_risk = scored["correction_risk"]
        confidence = scored["confidence_score"]
        log.append("[report_generation] risk_scoring not present — running it inline")

    log.append(
        f"[report_generation] scores — "
        f"readiness={readiness_score}, risk={correction_risk}, confidence={confidence}"
    )

    # ── 2. Partition findings by role ─────────────────────────────────────────
    # Items whose conditional applicability is "unknown" — the soften-logic
    # in missing_document already demoted MISSING→AMBIGUOUS for them — get
    # routed to a separate "uncertain items" bucket so they don't visually
    # mix with confirmed problems in the blocker/high/medium sections.
    def _is_uncertain(f: Finding) -> bool:
        return (
            f.get("status") == "ambiguous"
            and (f.get("applicability") or "applies") == "unknown"
        )

    uncertain_items = [f for f in findings if _is_uncertain(f)]
    confirmed = [f for f in findings if not _is_uncertain(f)]

    blockers       = _filter(confirmed, statuses={"missing", "inconsistent"}, severities={"critical"})
    high_issues    = _filter(confirmed, statuses={"missing", "inconsistent", "ambiguous"}, severities={"high"})
    medium_issues  = _filter(confirmed, statuses={"missing", "inconsistent", "ambiguous"}, severities={"medium"})
    present_items  = _filter(findings, statuses={"present"})

    md_findings    = [f for f in findings if f["agent"] == "missing_document"]
    fv_findings    = [f for f in findings if f["agent"] == "field_validator"]
    policy_findings = [f for f in findings if f["agent"] == "policy_retrieval"]
    low_info_findings = _filter(findings, statuses={"present", "ambiguous"}, severities={"low"})

    # ── 3. Executive summary ──────────────────────────────────────────────────
    executive_summary = ""
    try:
        executive_summary = _generate_summary(
            readiness_score=readiness_score,
            correction_risk=correction_risk,
            confidence=confidence,
            blockers=blockers,
            high_issues=high_issues,
            classified_permit_type=classified_permit_type,
            address=address,
            review_id=review_id,
            jurisdiction=jurisdiction,
        )
        log.append("[report_generation] executive summary generated")
    except Exception as exc:
        errors.append(f"Summary generation failed: {exc}")
        log.append(f"[report_generation] summary error: {exc}")
        executive_summary = _fallback_summary(readiness_score, correction_risk, blockers)

    # ── 4. Assemble report dict ───────────────────────────────────────────────
    report: dict[str, Any] = {
        "review_id": review_id,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "permit_type": classified_permit_type,
        "address": address or "Not specified",

        "scores": {
            "readiness_score": readiness_score,
            "readiness_label": readiness_label(readiness_score, correction_risk),
            "correction_risk": correction_risk,
            "confidence": confidence,
        },

        "executive_summary": executive_summary,

        # Partitioned findings for report sections
        "submission_blockers": _serialise_findings(blockers),
        "high_risk_issues":    _serialise_findings(high_issues),
        "medium_risk_issues":  _serialise_findings(medium_issues),
        # Conditional checklist items whose applicability the agent couldn't
        # confirm. Shown separately from confirmed problems so the user can
        # quickly judge "this probably doesn't apply" vs "this is missing".
        "uncertain_items":     _serialise_findings(uncertain_items),
        "detected_documents":  _serialise_findings(
            [f for f in md_findings if f["status"] == "present"]
        ),
        "missing_documents":   _serialise_findings(
            [f for f in md_findings if f["status"] in ("missing", "ambiguous")]
        ),
        "field_issues":        _serialise_findings(fv_findings),

        # Policy citations from RAG retrieval (low severity, informational)
        "policy_citations":    _serialise_findings(policy_findings),

        # Packet-level summary
        "packet_summary": {
            "files_uploaded": len(documents),
            "total_pages": len(all_pages),
            "sheet_types_found": _unique_sheet_types(all_pages),
            "forms_detected": state.get("detected_forms") or [],
            "sheet_index": state.get("sheet_index") or [],
            "ocr_pages": sum(1 for p in all_pages if p.get("ocr_used")),
        },

        # Field extraction summary (values present, not raw strings — privacy)
        "field_summary": _summarise_fields(extracted_fields),

        # Audit trail for the readiness score
        "score_breakdown": {
            "starting_score": 100,
            "deductions": deductions,
            "final_score": readiness_score,
            "total_findings": len(findings),
            "blockers_count": len(blockers),
            "high_count": len(high_issues),
            "medium_count": len(medium_issues),
            "present_count": len(present_items),
        },

        "disclaimer": _disclaimer(jurisdiction),
        # Carried so the REPORT PAGE can name the city too. Three strings there
        # read "Did you submit this packet to San José?" and "San José ADU
        # policy excerpts" regardless of the review's city — the frontend had
        # no jurisdiction to render, so it rendered the one it was written for.
        "jurisdiction": jurisdiction,
        "jurisdiction_label": resolved_display_name_for(jurisdiction),
    }

    log.append(
        f"[report_generation] complete — "
        f"{len(blockers)} blockers, {len(high_issues)} high, "
        f"{len(medium_issues)} medium, {len(present_items)} present"
    )

    return {
        "report": report,
        "readiness_score": readiness_score,
        "correction_risk": correction_risk,
        "confidence_score": confidence,
        "agent_log": log,
        "errors": errors,
    }


# ── scoring ───────────────────────────────────────────────────────────────────

def _compute_correction_risk(findings: list[Finding], readiness_score: int) -> str:
    critical_blockers = [
        f for f in findings
        if f["severity"] == "critical" and f["status"] in ("missing", "inconsistent")
    ]
    high_issues = [
        f for f in findings
        if f["severity"] == "high" and f["status"] in ("missing", "inconsistent", "ambiguous")
    ]

    if critical_blockers or readiness_score < 50:
        return "High"
    if high_issues or readiness_score < 70:
        return "Medium"
    return "Low"


def _compute_confidence(all_pages: list[dict]) -> str:
    if not all_pages:
        return "Low"

    total = len(all_pages)
    ocr_count    = sum(1 for p in all_pages if p.get("ocr_used"))
    unknown_count = sum(1 for p in all_pages if (p.get("sheet_type") or "unknown") == "unknown")
    avg_conf     = sum(float(p.get("confidence", 0.5)) for p in all_pages) / total

    ocr_ratio     = ocr_count / total
    unknown_ratio = unknown_count / total

    if ocr_ratio > 0.30 or unknown_ratio > 0.40 or avg_conf < 0.50:
        return "Low"
    if ocr_ratio > 0.10 or unknown_ratio > 0.20 or avg_conf < 0.70:
        return "Medium"
    return "High"


# ── executive summary ─────────────────────────────────────────────────────────

_SUMMARY_SYSTEM = """\
You are a residential permit pre-check assistant for {city}, writing an
executive summary of a {permit_type} packet review. Write 3–5 clear,
professional sentences.

Rules:
- State the overall readiness level and score in the first sentence.
- Name the most critical issues (by title) if any exist.
- End with the single most important action the applicant should take.
- Do not use bullet points. Do not fabricate city code citations.
- Never name a city, code, form or office other than {city}'s.
- Do not guarantee approval or claim the packet is compliant.
- Keep the tone helpful and practical, not alarming.
- Do NOT state how many issues there are. No "five critical items", no "three
  blockers", no counts of any kind. The report prints the real counts directly
  beside your summary, and a number in your sentence that disagrees with the
  number on the screen is worse than no number at all. Name the issues instead
  of counting them.
- The issue list you are given is the most severe items only, never the
  complete list. Write as though more may exist, because they usually do."""


def _generate_summary(
    readiness_score: int,
    correction_risk: str,
    confidence: str,
    blockers: list[Finding],
    high_issues: list[Finding],
    classified_permit_type: str,
    address: str | None,
    review_id: Optional[str] = None,
    jurisdiction: str | None = None,
) -> str:
    # The list is capped at five, and the model was reading the cap as the
    # total. On a NYC packet with SEVEN blockers it opened "Five critical items
    # are currently missing:" and then named four of them — three numbers for
    # one fact, none of which matched the seven printed in the report header
    # two inches above. Saying the list is partial, in the list itself, is what
    # stops a cap from being read as a count.
    everything = blockers + high_issues
    top_issues = everything[:5]
    issues_text = (
        "\n".join(f"- {f['title']} ({f['severity']}, {f['status']})" for f in top_issues)
        if top_issues else "No critical or high-severity issues found."
    )
    if len(everything) > len(top_issues):
        issues_text += "\n(This is the most severe subset, not the full list.)"

    prompt = (
        f"Jurisdiction: {resolved_display_name_for(jurisdiction)}\n"
        f"Permit type: {classified_permit_type.replace('_', ' ').title()}\n"
        f"Address: {address or 'not specified'}\n"
        f"Readiness Score: {readiness_score}/100 ({readiness_label(readiness_score, correction_risk)})\n"
        f"Correction Risk: {correction_risk}\n"
        f"Review Confidence: {confidence}\n\n"
        f"Top issues:\n{issues_text}\n\n"
        "Write the executive summary."
    )

    system = _SUMMARY_SYSTEM.format(
        city=resolved_display_name_for(jurisdiction),
        permit_type=classified_permit_type.replace("_", " "),
    )

    def ask(messages: list[dict]) -> str:
        msg = call_claude(
            agent_name="report_generation",
            review_id=review_id,
            model=_SUMMARY_MODEL,
            # The system prompt asks for three to five professional sentences,
            # and 300 tokens does not hold five sentences that name New York
            # document titles — "Registered Design Professional — sealed
            # drawings and Applicant of Record" is most of a sentence on its
            # own. A tester saw the result: a summary that stopped mid-sentence.
            max_tokens=700,
            system=system,
            messages=messages,
        )
        if getattr(msg, "stop_reason", None) == "max_tokens":
            log.info("[report_generation] summary hit the token cap — trimming")
        return _trim_to_last_finished_sentence(msg.content[0].text.strip())

    messages = [{"role": "user", "content": prompt}]
    text = ask(messages)

    # A prompt rule is an instruction, not a guarantee, and this is the first
    # thing an applicant reads. One retry, only on the failure path, naming the
    # sentence that broke the rule — cheaper than shipping a summary that
    # contradicts the count printed beside it.
    counted = _counts_findings(text)
    if counted:
        log.info(
            "[report_generation] summary stated a count (%r) — retrying once",
            counted,
        )
        text = ask(messages + [
            {"role": "assistant", "content": text},
            {"role": "user", "content": (
                f"You wrote {counted!r}. Do not state how many issues there "
                f"are — the report prints the real counts beside your summary "
                f"and yours will not match. Rewrite the summary naming the "
                f"issues instead of counting them. Change nothing else."
            )},
        ])
        if _counts_findings(text):
            log.warning("[report_generation] summary still states a count")
    return text


#: A number applied to the findings themselves.
#:
#: Deliberately narrow: it must be a count OF issues, not any number. Scores
#: ("42/100"), areas and code sections are all legitimate and common, and a
#: rule that caught those would fire on almost every summary.
_FINDING_NOUN = (
    r"(?:critical\s+)?(?:items?|issues?|blockers?|deficiencies|deficiency|"
    r"gaps?|documents?|findings?|problems?|omissions?)"
)
_COUNT_WORD = (
    r"(?:one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|"
    r"\d{1,3})"
)
_STATES_A_COUNT = re.compile(
    rf"\b{_COUNT_WORD}\s+(?:\w+\s+){{0,2}}?{_FINDING_NOUN}\b", re.IGNORECASE
)


def _counts_findings(text: str) -> Optional[str]:
    """The offending phrase if the summary counts findings, else None."""
    match = _STATES_A_COUNT.search(text or "")
    return match.group(0) if match else None


#: Punctuation that can legitimately close a summary, once decoration is off.
_SENTENCE_END = (".", "!", "?")

#: Trailing decoration that is not punctuation and is not an unfinished word.
#: "…before resubmitting for review.**" is a complete sentence in bold.
_DECORATION = "*_`\"')]} \n\t"


def _trim_to_last_finished_sentence(text: str) -> str:
    """
    Never ship a summary that stops mid-word.

    This used to run only when `stop_reason == "max_tokens"` — trusting a
    LABEL about the text rather than the text. The label is read through
    `getattr(msg, ..., None)`, which is the same shape that silently disabled
    the whole builder intake bridge: a missing attribute and a finished
    response are indistinguishable, and the failure is a fragment on the first
    thing an applicant reads on a report they paid for.

    So the question asked is the one that can be checked. Does this text end in
    a finished sentence? If not, it did not finish, whatever the provider said
    about why. A summary one sentence shorter reads as written; one that ends
    "Befo" reads as broken.
    """
    stripped = text.rstrip()
    if not stripped:
        return text
    if stripped.rstrip(_DECORATION).endswith(_SENTENCE_END):
        return text

    cut = max(stripped.rfind(c) for c in _SENTENCE_END)
    if cut <= 0:
        # Nothing in it finished. A single unfinished sentence is still more
        # use to a reader than an empty summary, and the fallback summary is
        # only reachable when the call itself failed.
        return text
    return stripped[: cut + 1]


def _fallback_summary(
    readiness_score: int,
    correction_risk: str,
    blockers: list[Finding],
) -> str:
    label = readiness_label(readiness_score, correction_risk)
    blocker_names = ", ".join(f['title'] for f in blockers[:3]) if blockers else "none identified"
    return (
        f"This packet received a readiness score of {readiness_score}/100 ({label}) "
        f"with a {correction_risk.lower()} correction risk. "
        f"Submission blockers: {blocker_names}. "
        "Review all flagged items before submitting to the city."
    )


# ── helpers ───────────────────────────────────────────────────────────────────

def _filter(
    findings: list[Finding],
    statuses: set[str],
    severities: Optional[set[str]] = None,
) -> list[Finding]:
    return [
        f for f in findings
        if f.get("status") in statuses
        and (severities is None or f.get("severity") in severities)
    ]


def _serialise_findings(findings: list[Finding]) -> list[dict]:
    return [
        {
            "agent": f["agent"],
            "checklist_id": f.get("checklist_id"),
            "title": f["title"],
            "description": f["description"],
            "severity": f["severity"],
            "status": f["status"],
            "evidence": f.get("evidence"),
            "confidence": f["confidence"],
            "applicability": f.get("applicability"),
        }
        for f in findings
    ]


def _unique_sheet_types(all_pages: list[dict]) -> list[str]:
    """
    Every drawing type the packet was found to carry, not one per page.

    This read `sheet_type` — the single dominant type — so a sheet classified
    as [site_plan, floor_plan, elevation] contributed "site_plan" and the
    report told the applicant their packet contained a site plan and a cover
    page. The matching had already been fixed to read the whole list; the line
    that reports what was found had not, so the two halves of one report
    disagreed and the visible half was the wrong one.

    `sheet_type` is still read, so a page classified before `sheet_types`
    existed still contributes.
    """
    seen: list[str] = []
    for p in all_pages:
        primary = p.get("sheet_type") or "unknown"
        page_types = [primary] + [str(t) for t in (p.get("sheet_types") or [])]
        # "unknown" is a real answer for a page nothing could be read off, and
        # a misleading one beside types that WERE read. `classify_page` only
        # leaves the primary unknown when the list is empty too, so dropping it
        # here cannot hide a genuinely unclassified page.
        named = [t for t in page_types if t and t != "unknown"]
        for st in (named or ["unknown"]):
            if st not in seen:
                seen.append(st)
    return seen


def _summarise_fields(extracted_fields: dict) -> dict:
    """
    Return a privacy-safe summary of extracted_fields:
    whether each field was found and if it was consistent.
    Omits raw extracted values.
    """
    summary: dict[str, dict] = {}
    for field, result in extracted_fields.items():
        summary[field] = {
            "found": bool(result.get("occurrences")),
            "consistent": result.get("consistent", True),
            "occurrence_count": len(result.get("occurrences", [])),
        }
    return summary


def _extract_address_from_fields(extracted_fields: dict) -> str | None:
    addr_result = extracted_fields.get("address", {})
    occurrences = addr_result.get("occurrences", [])
    if occurrences:
        return occurrences[0].get("value")
    return None
