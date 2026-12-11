"""
A kitchen remodel was citing the swimming-pool barrier code.

Austin, New York and San Francisco each keep ONE policy corpus serving every
permit type in that city, and retrieval is TF-IDF over the whole file. So a
query about a kitchen could rank a pool chunk, and did. Measured before this
existed:

    Austin    25% of everything retrieved came from another type's source
              (36% for the electrical panel upgrade)
    NYC       the solar filing-sequence source was the TOP-RANKED citation
              for both the bathroom and the kitchen remodel

Those chunks go straight into `synthesize_policy_citations`, so the cost is a
review citing a code section that does not govern the work — the same shape as
every other context leak in this codebase, arriving through retrieval instead
of through prose.

The fix is a `permit_types` tag on each source and a filter before the index is
built. NOT one file per type, which is what San José does: Austin's twelve
cross-cutting sources would have to be copied into eight files, and one fact
maintained by hand in eight places is what produced three spellings of Title 24.

Two ways this change could do harm, and a test for each:

  over-tagging   a type loses a source it needed, and a query that used to
                 retrieve something now retrieves nothing. `test_no_query_goes
                 _dead_after_scoping` holds the line at zero.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.agents import jurisdictions as jx
from app.agents import workflows as wf
from app.agents.policy_retrieval import scope_to_permit_type
from app.agents.tools.retrieval_tools import build_tfidf_index, search_chunks

EMBEDDINGS = Path(__file__).resolve().parent.parent / "data" / "embeddings"

def _pairs():
    for city in sorted(jx.all_slugs()):
        for permit_type in sorted(wf.supported_permit_types(city)):
            spec = wf.get_workflow(city, permit_type)
            corpus = EMBEDDINGS / city / (spec.policy_corpus_filename or "")
            if corpus.exists():
                yield city, permit_type, spec, corpus


PAIRS = list(_pairs())


@pytest.mark.skipif(not PAIRS, reason="No local policy corpora installed")
def test_there_are_pairs_to_sweep():
    """A guard on the guards: every sweep below passes vacuously on an empty list."""
    assert len(PAIRS) >= 29
    assert {city for city, *_ in PAIRS} == set(jx.all_slugs())


@pytest.mark.parametrize("city,permit_type", [(c, t) for c, t, _, _ in PAIRS])
def test_retrieval_never_reaches_another_permit_types_source(city, permit_type):
    """
    The guarantee. Nothing tagged for other types may be retrieved here.

    Untagged sources are cross-cutting and always allowed — that is the
    default and the reason this change can only narrow an over-broad type.
    """
    spec = wf.get_workflow(city, permit_type)
    chunks = json.loads((EMBEDDINGS / city / spec.policy_corpus_filename).read_text())
    owners = {c["source_id"]: (c.get("permit_types") or None) for c in chunks}

    index = build_tfidf_index(scope_to_permit_type(chunks, permit_type))
    leaked = []
    for query in spec.policy_queries or ():
        for hit in search_chunks(query, index, top_k=3):
            if hit["score"] < 0.001:
                continue
            serves = owners.get(hit["source_id"])
            if serves and permit_type not in serves:
                leaked.append((query[:40], hit["source_id"], serves))
    assert not leaked, f"{city}/{permit_type} retrieved another type's source: {leaked}"


@pytest.mark.parametrize("city,permit_type", [(c, t) for c, t, _, _ in PAIRS])
def test_no_query_goes_dead_after_scoping(city, permit_type):
    """
    Over-tagging is the one way this can do harm, so it is measured directly.

    A query whose every hit scores below 0.001 is dropped entirely by
    `policy_retrieval.run` — not degraded, dropped — so a type tagged out of
    the source that answered it loses the citation silently.
    """
    spec = wf.get_workflow(city, permit_type)
    chunks = json.loads((EMBEDDINGS / city / spec.policy_corpus_filename).read_text())
    index = build_tfidf_index(scope_to_permit_type(chunks, permit_type))

    dead = [
        query
        for query in spec.policy_queries or ()
        if all(hit["score"] < 0.001 for hit in search_chunks(query, index, top_k=3))
    ]
    assert not dead, f"{city}/{permit_type} has queries nothing answers: {dead}"


def test_run_actually_applies_the_scope(monkeypatch):
    """
    Through `run`, not through the helper.

    The first version of this file tested `scope_to_permit_type` directly and
    passed with the call site deleted — a correct filter nothing invoked, which
    is how a registry keyed by slot id ends up with generators nobody reaches.
    This one drives the real node and inspects what it was about to cite.

    Synthesis is stubbed because it calls a model; the value under test is its
    INPUT, which is exactly what the stub captures.
    """
    if not (EMBEDDINGS / "austin" / "chunks_austin.json").is_file():
        pytest.skip("Local policy corpus is unavailable")

    from app.agents import policy_retrieval

    captured: dict = {}

    def _capture(queries_and_chunks, *args, **kwargs):
        captured["chunks"] = queries_and_chunks
        return []

    monkeypatch.setattr(policy_retrieval, "synthesize_policy_citations", _capture)

    policy_retrieval.run(
        {
            "jurisdiction": "austin",
            "classified_permit_type": "kitchen_remodel",
            "review_id": "test",
        }
    )

    chunks = json.loads(
        (EMBEDDINGS / "austin" / "chunks_austin.json").read_text()
    )
    owners = {c["source_id"]: (c.get("permit_types") or None) for c in chunks}

    retrieved = {
        hit["source_id"]
        for entry in captured["chunks"]
        for hit in entry["chunks"]
        if hit["score"] >= 0.001
    }
    assert retrieved, "nothing was retrieved at all"

    leaked = {
        source_id
        for source_id in retrieved
        if owners.get(source_id) and "kitchen_remodel" not in owners[source_id]
    }
    assert not leaked, (
        f"run() sent another permit type's sources to synthesis: {sorted(leaked)}"
    )
    # The specific one that shipped: a kitchen remodel citing the pool barrier.
    assert "atx_pool_barrier" not in retrieved


def test_an_untagged_chunk_survives_every_scope():
    chunks = [{"source_id": "generic", "text": "x"}]
    for permit_type in ("addition", "solar_storage", "anything"):
        assert scope_to_permit_type(chunks, permit_type) == chunks


def test_an_empty_tag_list_means_every_type():
    """`[]` is what the builder writes for a cross-cutting source."""
    chunks = [{"source_id": "generic", "permit_types": [], "text": "x"}]
    assert scope_to_permit_type(chunks, "decks") == chunks


def test_a_tagged_chunk_is_dropped_for_other_types():
    """
    Needs a MIXED corpus to mean anything.

    With only the tagged chunk, scoping it away leaves nothing and the
    empty-scope fallback hands the whole corpus back — so the assertion would
    pass whether or not the filter worked. This is the shape of test that
    looks green and measures its own fallback.
    """
    chunks = [
        {"source_id": "generic", "permit_types": [], "text": "x"},
        {"source_id": "pool", "permit_types": ["decks"], "text": "y"},
    ]
    assert [c["source_id"] for c in scope_to_permit_type(chunks, "decks")] == [
        "generic",
        "pool",
    ]
    assert [
        c["source_id"] for c in scope_to_permit_type(chunks, "kitchen_remodel")
    ] == ["generic"]


def test_scoping_to_nothing_returns_the_whole_corpus():
    """
    The strictest reading would return an empty corpus and therefore no
    citations at all. Going from over-broad citations to none is not an
    improvement, so a scope that matches nothing falls back to everything —
    and `test_no_query_goes_dead_after_scoping` is what keeps that fallback
    from being load-bearing.
    """
    chunks = [{"source_id": "pool", "permit_types": ["decks"], "text": "x"}]
    assert scope_to_permit_type(chunks, "kitchen_remodel") == chunks


def test_no_permit_type_returns_the_whole_corpus():
    chunks = [{"source_id": "pool", "permit_types": ["decks"], "text": "x"}]
    assert scope_to_permit_type(chunks, None) == chunks
