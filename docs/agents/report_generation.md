# Report Generation Agent

**File:** `backend/app/agents/report_generation.py`  
**Status:** ✅ Complete  
**Phase:** 1

---

## Purpose

Final node in the LangGraph pipeline. Consumes all findings from upstream validation agents (Missing Document, Field Validator) and produces a structured readiness report. No validation logic lives here — this agent only aggregates, scores, and narrates.

---

## Position in Graph

```
field_validator → report_generation → END
unsupported_type → report_generation → END
```

---

## Inputs (from PermitReviewState)

| Field | Type | Description |
|---|---|---|
| `findings` | `list[Finding]` | All findings from upstream agents |
| `all_pages` | `list[PageInfo]` | All extracted pages (used for confidence scoring) |
| `documents` | `list[DocumentInfo]` | Uploaded files (count for packet summary) |
| `extracted_fields` | `dict` | Field extraction results from Field Validator |
| `classified_permit_type` | `str` | Permit type from Classification Agent |
| `address` | `str \| None` | Property address (falls back to extracted_fields) |
| `review_id` | `str` | Unique review identifier |
| `sheet_index` | `list[str]` | Sheet types found in packet |
| `detected_forms` | `list[str]` | Form numbers detected |

---

## Outputs (written back to PermitReviewState)

| Field | Type | Description |
|---|---|---|
| `report` | `dict` | Full structured report (see schema below) |
| `readiness_score` | `int` | 0–100 readiness score |
| `correction_risk` | `str` | High / Medium / Low |
| `confidence_score` | `str` | High / Medium / Low |
| `agent_log` | `list[str]` | Appended log lines |
| `errors` | `list[str]` | Non-fatal errors (e.g. LLM summary failure) |

---

## Scoring Logic

### Readiness Score (0–100)

Deterministic deduction-based. Starts at 100. Each finding deducts points based on `(status, severity)`:

| Status | Critical | High | Medium | Low |
|---|---|---|---|---|
| missing | −15 | −8 | −3 | −1 |
| inconsistent | −12 | −6 | −2 | — |
| ambiguous | −5 | −3 | −1 | — |

Score floors at 0. The full deduction log is included in `score_breakdown` for auditability.

**Labels:**
- ≥ 80 → High Readiness
- ≥ 60 → Medium Readiness
- < 60 → Low Readiness

### Correction-Risk Score

| Condition | Risk |
|---|---|
| Any critical blocker OR readiness < 50 | High |
| Any high-severity issue OR readiness < 70 | Medium |
| Otherwise | Low |

### Confidence Score

Derived from packet quality metrics across all pages:

| Condition | Confidence |
|---|---|
| OCR ratio > 30% OR unknown sheet ratio > 40% OR avg confidence < 0.50 | Low |
| OCR ratio > 10% OR unknown sheet ratio > 20% OR avg confidence < 0.70 | Medium |
| Otherwise | High |

---

## Executive Summary

Generated via Claude Haiku (`claude-haiku-4-5-20251001`). 3–5 professional sentences that:
1. State the overall readiness level and score
2. Name the most critical issues (if any)
3. End with the most important action item

Falls back to a deterministic template if the LLM call fails.

---

## Report Schema

```python
{
  "review_id": str,
  "generated_at": str,          # ISO 8601 UTC
  "permit_type": str,
  "address": str,

  "scores": {
    "readiness_score": int,      # 0–100
    "readiness_label": str,      # "High/Medium/Low Readiness"
    "correction_risk": str,      # "High" | "Medium" | "Low"
    "confidence": str,           # "High" | "Medium" | "Low"
  },

  "executive_summary": str,

  # Findings partitioned by role
  "submission_blockers": list[FindingDict],   # critical missing/inconsistent
  "high_risk_issues":    list[FindingDict],
  "medium_risk_issues":  list[FindingDict],
  "detected_documents":  list[FindingDict],   # present docs from missing_document agent
  "missing_documents":   list[FindingDict],   # missing/ambiguous docs
  "field_issues":        list[FindingDict],   # all field_validator findings

  # Packet-level summary
  "packet_summary": {
    "files_uploaded": int,
    "total_pages": int,
    "sheet_types_found": list[str],
    "forms_detected": list[str],
    "sheet_index": list[str],
    "ocr_pages": int,
  },

  # Privacy-safe field summary (no raw extracted values)
  "field_summary": {
    "address": {"found": bool, "consistent": bool, "occurrence_count": int},
    "apn": { ... },
    ...
  },

  # Audit trail for the readiness score
  "score_breakdown": {
    "starting_score": 100,
    "deductions": [
      {"finding_title": str, "agent": str, "status": str, "severity": str, "deduction": int}
    ],
    "final_score": int,
    "total_findings": int,
    "blockers_count": int,
    "high_count": int,
    "medium_count": int,
    "present_count": int,
  },

  "disclaimer": str,
}
```

---

## Tools Used

| Tool / Module | Description |
|---|---|
| `anthropic.Anthropic` | Direct SDK call for executive summary (Claude Haiku) |
| `_compute_readiness` | Deterministic deduction scoring |
| `_compute_correction_risk` | Risk tier derivation |
| `_compute_confidence` | Packet quality → confidence tier |

No LangChain tools are used — this agent only aggregates state and calls the Anthropic SDK directly for the summary.

---

## Privacy

`field_summary` omits all raw extracted values (addresses, owner names, APN numbers). Only presence/consistency/count metadata is stored in the report dict. This protects applicant PII in stored or transmitted reports.
