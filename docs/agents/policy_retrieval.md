# Policy Retrieval Agent

## Purpose

Retrieves official San José ADU policy snippets from a local corpus and annotates the
report with source citations. Users see *why* something is required and *where* the rule
comes from.

**Graph position:** `plan_consistency → policy_retrieval → report_generation`

## Corpus

| Property | Value |
|----------|-------|
| File | `data/embeddings/chunks.json` |
| Chunks | 138 |
| Sources | ADU process page, bulletins/forms listing, ADU overview, two ADU Universal Checklist PDFs (Bulletin 210) |

No embeddings or vector database required — keyword TF-IDF search runs entirely in-process.

## Search Strategy

TF-IDF index is built at runtime from chunk text:

1. Tokenize (lowercase, split on `\W+`, drop tokens < 3 chars or pure digits)
2. Compute TF = term count / doc length
3. Compute IDF = log(N / (1 + df))
4. Retain top-50 terms per chunk by TF-IDF score

Queries are tokenized the same way; chunk score = sum of TF-IDF weights for matching terms.

## Fixed Policy Queries

Eight queries always run, covering the most common ADU checklist topics:

1. ADU Universal Checklist required documents
2. Property Owner Declaration Form 312 owner occupancy requirement
3. CalGreen checklist green building requirements
4. ADU setback requirements property lines
5. ADU square footage size limits San José
6. Address Assignment Request Form 302 new address
7. Title 24 energy documentation requirement
8. Fire separation distance attached ADU garage conversion

Queries where all top-3 chunks score < 0.001 are filtered out before synthesis.

## Claude Synthesis

All remaining queries and their top-3 chunks are sent in a **single batched call** to
Claude Sonnet. The model returns a JSON array of citations (topic, policy_text,
source_name, source_url, confidence).

## Finding Type

| Property | Value |
|----------|-------|
| Agent | `policy_retrieval` |
| Severity | `low` |
| Status | `present` |
| Threshold | `confidence >= 0.5` |
| Title pattern | `"Policy: {topic[:60]}"` |
| Evidence | `"{source_name} — {source_url}"` |

Low-confidence citations (< 0.5) are stored in state but do not produce findings.

## State Output

| Field | Type | Description |
|-------|------|-------------|
| `policy_citations` | `list[dict]` | All citations from synthesis, including low-confidence |
| `findings` | `list[Finding]` | Appended to shared findings list (confidence >= 0.5 only) |
| `agent_log` | `list[str]` | Prefixed `[policy_retrieval]` |
| `errors` | `list[str]` | Non-fatal errors |
