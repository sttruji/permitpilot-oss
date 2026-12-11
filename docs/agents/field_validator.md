# Field Validator Agent

**File:** `backend/app/agents/field_validator.py`  
**Status:** ✅ Complete  
**Phase:** 1

---

## Purpose

Extracts key fields from every page of the permit packet and cross-checks them for consistency across documents. Produces `Finding` objects for any inconsistencies (e.g. address mismatch between application and plans) and for required fields that could not be located.

This is the second validation agent in the Phase 1 pipeline, running after Missing Document Agent and before Report Generation.

---

## Position in Graph

```
missing_document → field_validator → report_generation
```

---

## Inputs (from PermitReviewState)

| Field | Type | Description |
|---|---|---|
| `all_pages` | `list[PageInfo]` | All extracted pages with `text`, `sheet_type`, `filename`, `page_number` |

---

## Outputs (written back to PermitReviewState)

| Field | Type | Description |
|---|---|---|
| `findings` | `list[Finding]` | One Finding per inconsistency + one per missing required field |
| `extracted_fields` | `dict` | Full field extraction table for use by Report Generation Agent |
| `agent_log` | `list[str]` | Appended log lines |
| `errors` | `list[str]` | Non-fatal errors (LLM failure, etc.) |

---

## Extracted Fields

| Field | Extraction method | Required |
|---|---|---|
| `address` | Regex | Yes |
| `apn` | Regex | Yes |
| `sqft` | Regex | Yes |
| `date` | Regex | No |
| `signature` | Regex (keyword scan) | Yes |
| `owner_name` | LLM | Yes |
| `applicant` | LLM | No |
| `contractor` | LLM | No |
| `adu_type` | LLM | No |
| `adu_description` | LLM | No |

---

## extracted_fields Schema

```python
{
  "address": {
    "consistent": bool,
    "unique_values": ["123 main street san jose ca"],
    "occurrences": [
      {"field": "address", "value": "123 Main St", "filename": "app.pdf",
       "page_number": 1, "normalized": "123 main street"}
    ]
  },
  "apn": { ... },
  "sqft": { ... },
  ...
}
```

---

## Processing Logic

### Pass 1 — Regex extraction (zero API cost)

Runs on every page. Five regex patterns:

| Pattern | Example matches |
|---|---|
| Address | `1234 Oak Ave`, `85 N. First Street` |
| APN | `123-45-678`, `123-456-789` |
| Square footage | `850 sq ft`, `1,200 sqft`, `850 SF` |
| Date | `05/20/2026`, `May 20, 2026` |
| Signature | `signature`, `signed`, `digitally signed`, `docusign` |

Each match is stored as a `FieldOccurrence` with `{field, value, filename, page_number, normalized}`.

### Pass 2 — LLM extraction (one Claude Sonnet call)

Targets NLP-hard fields that regex cannot reliably capture: owner name, applicant, contractor, ADU type.

**Page selection strategy:** Form/cover/title pages are prioritised (up to 12 total). Remaining slots filled with the most text-rich non-form pages. This keeps the prompt focused on the documents most likely to contain applicant information.

Claude returns every distinct occurrence of each field per page, including the source file and page number.

### Pass 3 — Cross-check and normalisation

For each field type, all occurrences are normalised and compared:

```
occurrences → normalise → deduplicate → unique_values
  len(unique_values) > 1 → INCONSISTENT finding
  len(unique_values) == 0 (required field) → MISSING finding
```

**Normalisation per field type:**
- `address`: lowercase, strip punctuation, expand common abbreviations (St→street, Ave→avenue)
- `sqft`: strip commas and spaces from numbers
- `owner_name`/`applicant`/`contractor`: lowercase, strip titles (Mr, Mrs, Inc, LLC)

---

## Finding Types Produced

### Inconsistency finding
```python
{
  "agent": "field_validator",
  "title": "Property address inconsistency",
  "severity": "critical",       # see severity table below
  "status": "inconsistent",
  "description": 'Found conflicting property address values: "123 oak ave" vs "125 oak ave"...',
  "evidence": 'app.pdf p.1: "123 Oak Ave"; plans.pdf p.1: "125 Oak Ave"',
  "confidence": 0.9
}
```

### Missing field finding
```python
{
  "agent": "field_validator",
  "title": "Assessors Parcel Number (APN) not found",
  "severity": "high",
  "status": "missing",
  "description": "APN could not be extracted from any page. Verify it is present...",
  "confidence": 0.7
}
```

---

## Severity Table

| Field | Missing | Inconsistent |
|---|---|---|
| Address | high | **critical** |
| APN | high | **critical** |
| Square footage | high | high |
| Owner name | high | high |
| ADU type | — | high |
| Applicant | — | medium |
| Contractor | — | medium |
| Signature | **critical** | — |

---

## Tools Used (`tools/extraction_tools.py`)

| Tool | Pass | Description |
|---|---|---|
| `extract_addresses` | 1 | Regex address extraction per page |
| `extract_apn` | 1 | APN pattern matching |
| `extract_sqft` | 1 | Square footage pattern matching |
| `extract_dates` | 1 | Date pattern matching |
| `extract_signature_presence` | 1 | Signature keyword detection |
| `extract_nlp_fields` | 2 | Claude Sonnet — owner, applicant, contractor, ADU type |
| `cross_check_field` | 3 | Normalise and compare occurrences |

---

## Configuration

| Constant | Default | Description |
|---|---|---|
| `_LLM_MAX_PAGES` | `12` | Max pages sent to LLM for NLP extraction |
| `_LLM_MAX_CHARS` | `600` | Chars per page sent to LLM |
| `_LLM_PRIORITY_SHEET_TYPES` | form, cover_page, title_sheet, checklist | Sheet types prioritised for LLM |
| `MODEL` (in extraction_tools) | `claude-sonnet-4-6` | LLM for NLP extraction |

---

## Expanding for New Permit Types

The regex patterns and cross-check logic are permit-type-agnostic — they will work on any document that contains addresses, APNs, and numeric fields. To add new required fields for a different permit type:
1. Add a new regex extractor tool in `extraction_tools.py`
2. Add the field to `_REQUIRED_FIELDS` in `field_validator.py` with severity
3. Add it to `_INCONSISTENCY_SEVERITY` if cross-document consistency should be checked
