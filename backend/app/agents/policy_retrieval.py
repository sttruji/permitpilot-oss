from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from .jurisdictions import data_dir_for, display_name_for, resolved_display_name_for
from .state import Finding, PermitReviewState
from .tools.retrieval_tools import (
    build_tfidf_index,
    citation_heading,
    search_chunks,
    synthesize_policy_citations,
)
from .workflows import get_workflow

logger = logging.getLogger(__name__)

MODEL = "claude-sonnet-4-6"
_EMBEDDINGS_DIR = Path(__file__).parent.parent.parent / "data" / "embeddings"
_DEFAULT_CORPUS = "chunks.json"  # legacy / ADU default

# ADU-corpus queries — used when the active workflow doesn't declare its own.
_DEFAULT_POLICY_QUERIES: tuple[str, ...] = (
    "ADU Universal Checklist required documents",
    "Property Owner Declaration Form 312 owner occupancy requirement",
    "CalGreen checklist green building requirements",
    "ADU setback requirements property lines",
    "ADU square footage size limits San José",
    "Address Assignment Request Form 302 new address",
    "Title 24 energy documentation requirement",
    "fire separation distance attached ADU garage conversion",
)


def _resolve_corpus_and_queries(
    jurisdiction: str | None, permit_type: str | None
) -> tuple[Path, tuple[str, ...]]:
    """
    Look up the corpus file + query set for the current (jurisdiction,
    permit_type) from the workflow registry. Falls back to the jurisdiction's
    ADU corpus + queries when the pair has no registered workflow or didn't
    override.

    The corpus is resolved under the jurisdiction's own directory, so an Austin
    review can only ever cite Austin code. Retrieving a California Residential
    Code chunk for a Texas packet would be a citation the user could be
    penalized for following.
    """
    spec = get_workflow(jurisdiction, permit_type)
    corpus_filename = (spec.policy_corpus_filename if spec else None) or _DEFAULT_CORPUS
    queries = (spec.policy_queries if spec and spec.policy_queries else _DEFAULT_POLICY_QUERIES)
    return _EMBEDDINGS_DIR / data_dir_for(jurisdiction) / corpus_filename, queries


def scope_to_permit_type(
    chunks: list[dict], permit_type: str | None
) -> list[dict]:
    """
    Drop the chunks that belong to a DIFFERENT permit type.

    A city corpus is one file serving every permit type in that city, so a
    kitchen-remodel query could retrieve Austin's swimming-pool barrier code
    and a solar query could retrieve the garage-conversion route. Measured
    before this existed: 25% of everything Austin retrieved came from another
    permit type's source, 36% for the electrical panel upgrade. Those chunks
    go straight into citation synthesis, so the cost is a review citing a code
    section that does not govern the work.

    A chunk with no `permit_types` — or an empty one — is cross-cutting and
    survives every scope. That is the common case and it is deliberately the
    default: an untagged source stays as reachable as it was, so adding tags
    can only ever narrow a type that was already over-broad, never silently
    starve one nobody has classified yet.

    Filtering BEFORE the index is built rather than after the search, because
    TF-IDF weights a term by how rare it is across the corpus. Scoped first,
    "bonding grid" is rare among the solar chunks it competes with rather than
    rare across a pool of eight permit types, and the ranking reflects the
    documents that could actually apply.

    An unknown `permit_type` (None, or a type nothing is tagged for) returns
    the corpus untouched. Returning nothing would be the strictest possible
    reading and would take a review from over-broad citations to no citations.
    """
    if not permit_type:
        return chunks
    scoped = [
        chunk
        for chunk in chunks
        if not chunk.get("permit_types")
        or permit_type in chunk["permit_types"]
    ]
    return scoped or chunks


def run(state: PermitReviewState) -> dict[str, Any]:
    log: list[str] = []
    errors: list[str] = []
    findings: list[Finding] = []
    citations: list[dict] = []

    permit_type = state.get("classified_permit_type")
    jurisdiction = state.get("jurisdiction")
    chunks_path, queries = _resolve_corpus_and_queries(jurisdiction, permit_type)
    log.append(
        f"[policy_retrieval] starting — jurisdiction={jurisdiction} "
        f"({display_name_for(jurisdiction)}) permit_type={permit_type} "
        f"corpus={chunks_path.parent.name}/{chunks_path.name} queries={len(queries)}"
    )

    if not chunks_path.exists():
        logger.warning("policy_retrieval: corpus not found at %s", chunks_path)
        log.append(f"[policy_retrieval] {chunks_path.name} not found — skipping")
        return {
            "policy_citations": citations,
            "findings": findings,
            "agent_log": log,
            "errors": errors,
        }

    chunks: list[dict] = json.loads(chunks_path.read_text(encoding="utf-8"))
    log.append(f"[policy_retrieval] loaded {len(chunks)} chunks from {chunks_path.name}")

    scoped = scope_to_permit_type(chunks, permit_type)
    if len(scoped) != len(chunks):
        log.append(
            f"[policy_retrieval] scoped to {len(scoped)} chunks for "
            f"permit_type={permit_type} — {len(chunks) - len(scoped)} belong to "
            f"other permit types"
        )
    chunks = scoped

    index = build_tfidf_index(chunks)

    queries_and_chunks: list[dict] = []
    for query in queries:
        top = search_chunks(query, index, top_k=3)
        if all(c["score"] < 0.001 for c in top):
            log.append(f"[policy_retrieval] query '{query[:40]}...' — no relevant content, skipping")
            continue
        queries_and_chunks.append({"topic": query, "chunks": top})

    log.append(f"[policy_retrieval] {len(queries_and_chunks)} queries sent to synthesis")

    citations = synthesize_policy_citations(
        queries_and_chunks,
        MODEL,
        review_id=state.get("review_id"),
        jurisdiction_label=resolved_display_name_for(jurisdiction),
    )
    log.append(f"[policy_retrieval] synthesis returned {len(citations)} citation(s)")

    for citation in citations:
        if citation.get("confidence", 0.0) >= 0.5:
            findings.append(Finding(
                agent="policy_retrieval",
                checklist_id=None,
                title=f"Policy: {citation_heading(citation)}",
                description=citation["policy_text"],
                severity="low",
                status="present",
                evidence=f"{citation['source_name']} — {citation['source_url']}",
                confidence=citation["confidence"],
            ))

    log.append(
        f"[policy_retrieval] complete — {len(citations)} citations produced, "
        f"{len(findings)} findings written"
    )

    return {
        "policy_citations": citations,
        "findings": findings,
        "agent_log": log,
        "errors": errors,
    }
