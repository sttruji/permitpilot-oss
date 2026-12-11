from __future__ import annotations

import json
import logging
import math
import re
from typing import Any, Optional

from ...core.llm import call_claude

logger = logging.getLogger(__name__)

_DEFAULT_JURISDICTION_LABEL = "San José, CA"


def _synthesis_system(jurisdiction_label: str) -> str:
    """
    Build the synthesis system prompt for one jurisdiction.

    This was a hardcoded "You are a San José residential permit policy
    assistant" until 2026-08-01, which meant every Austin deep scan asked a
    model primed on California for a summary of Texas code. The topics and
    excerpts were Austin's, so the output mostly survived — but the standing
    instruction was still wrong, and it is exactly the class of defect the
    2026-07-29 sweep was meant to end.

    The `title` field is what the customer reads. Topics are keyword-stuffed
    TF-IDF retrieval strings ("FAR floor to area ratio 0.40 0.55 0.65 unit
    count impervious cover") and were never written to be shown to anyone.
    """
    return f"""You are a residential permit policy assistant for {jurisdiction_label}. For each
topic provided, synthesize a concise policy citation from the supplied source excerpts.

Your response must be valid JSON only — no prose before or after:
{{
  "citations": [
    {{
      "topic": "<the topic string, copied back verbatim>",
      "title": "<a short human-readable heading, 3-8 words, title case>",
      "policy_text": "<1-3 sentence policy summary citing the source>",
      "source_name": "<name of most relevant source>",
      "source_url": "<URL of that source>",
      "confidence": <0.0 to 1.0>
    }}
  ]
}}

Rules:
- Only cite what is actually in the provided excerpts.
- If excerpts don't contain enough information for a topic, set confidence < 0.4 and note the gap.
- Keep policy_text to 1-3 sentences maximum.
- Use plain language, not bureaucratic jargon.
- `title` is shown to the applicant as a heading. Write it as a human would —
  do not echo the topic's search keywords, code numbers, or acronym lists.
- Never mention "the excerpts", "the provided sources" or the retrieval itself.
  The applicant is reading a statement of policy, not a description of how it
  was looked up. Write "Austin uses IECC-based compliance", not "the excerpts
  do not reference Title 24"."""


def citation_heading(citation: dict) -> str:
    """
    The customer-facing heading for one policy citation.

    Prefers the model's `title`. Falls back to the raw topic when the model
    omits it — but truncates on a word boundary, because the previous
    `topic[:60]` cut produced headings like "Policy: Austin 2024 IECC energy
    compliance insulation U-factor no Ti" in shipped reports.
    """
    title = (citation.get("title") or "").strip()
    if title:
        return title

    topic = (citation.get("topic") or "").strip()
    if len(topic) <= 60:
        return topic
    clipped = topic[:60].rsplit(" ", 1)[0]
    return f"{clipped}…"


def _tokenize(text: str) -> list[str]:
    tokens = re.split(r"\W+", text.lower())
    return [t for t in tokens if len(t) >= 3 and not t.isdigit()]


def build_tfidf_index(chunks: list[dict]) -> dict:
    n_docs = len(chunks)
    doc_tokens: dict[str, list[str]] = {}
    doc_freq: dict[str, int] = {}

    for chunk in chunks:
        cid = chunk["id"]
        tokens = _tokenize(chunk.get("text", ""))
        doc_tokens[cid] = tokens
        for term in set(tokens):
            doc_freq[term] = doc_freq.get(term, 0) + 1

    tf_idf: dict[str, dict[str, float]] = {}
    for chunk in chunks:
        cid = chunk["id"]
        tokens = doc_tokens[cid]
        if not tokens:
            tf_idf[cid] = {}
            continue
        term_counts: dict[str, int] = {}
        for t in tokens:
            term_counts[t] = term_counts.get(t, 0) + 1
        scores: dict[str, float] = {}
        for term, count in term_counts.items():
            tf = count / len(tokens)
            idf = math.log(n_docs / (1 + doc_freq.get(term, 0)))
            scores[term] = tf * idf
        top50 = sorted(scores.items(), key=lambda x: x[1], reverse=True)[:50]
        tf_idf[cid] = dict(top50)

    return {"chunks": chunks, "tf_idf": tf_idf, "doc_freq": doc_freq, "n_docs": n_docs}


def search_chunks(query: str, index: dict, top_k: int = 5) -> list[dict]:
    query_terms = _tokenize(query)
    tf_idf = index["tf_idf"]
    chunks = index["chunks"]

    chunk_scores: list[tuple[float, dict]] = []
    for chunk in chunks:
        cid = chunk["id"]
        chunk_tfidf = tf_idf.get(cid, {})
        score = sum(chunk_tfidf.get(term, 0.0) for term in query_terms)
        chunk_scores.append((score, chunk))

    chunk_scores.sort(key=lambda x: x[0], reverse=True)
    return [{**chunk, "score": score} for score, chunk in chunk_scores[:top_k]]


def synthesize_policy_citations(
    queries_and_chunks: list[dict],
    model: str,
    review_id: Optional[str] = None,
    jurisdiction_label: str = _DEFAULT_JURISDICTION_LABEL,
) -> list[dict]:
    if not queries_and_chunks:
        return []

    parts: list[str] = [
        "For each topic below, synthesize a policy citation from the provided excerpts.\n"
    ]
    for item in queries_and_chunks:
        topic = item["topic"]
        chunks = item["chunks"][:3]
        parts.append(f"TOPIC: {topic}")
        parts.append("EXCERPTS:")
        for chunk in chunks:
            source = chunk.get("source_name", "Unknown source")
            text = chunk.get("text", "")[:300]
            parts.append(f"[{source}] {text}")
        parts.append("---")

    user_message = "\n".join(parts)

    try:
        response = call_claude(
            agent_name="policy_retrieval",
            review_id=review_id,
            model=model,
            max_tokens=4096,
            system=_synthesis_system(jurisdiction_label),
            messages=[{"role": "user", "content": user_message}],
        )
        raw = response.content[0].text
        start = raw.find("{")
        end = raw.rfind("}")
        if start == -1 or end == -1:
            logger.warning("policy synthesis: no JSON object in response")
            return []
        try:
            parsed = json.loads(raw[start : end + 1])
        except json.JSONDecodeError:
            # Hit max_tokens mid-array — salvage the complete citations.
            from ..missing_document import _repair_truncated_json

            logger.warning("policy synthesis: truncated JSON, salvaging complete citations")
            parsed = json.loads(_repair_truncated_json(raw, key="citations"))
        return parsed.get("citations", [])
    except Exception:
        logger.exception("policy synthesis failed")
        return []
