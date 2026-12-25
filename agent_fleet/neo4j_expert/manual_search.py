"""Engine E's search of the manual text, in its two forms, behind MANUAL_SEARCH_VIA_MESH.

OFF (the default): the engine's own query, unchanged. near_vector on an `embed_query` vector, bm25
when the embedding fails, the domain filter AND-ed with exact-match metadata filters.
ON: the same search through the fleet's `MeshVectors` reader, `mode="vector_only"`, as Engine W's
knowledge search does it.

THE FLAG CHOOSES THE RETRIEVAL, NEVER THE ENFORCEMENT. Both forms return hits, and the tool in
`service.py` asks `can_read` for each hit's source document before the model sees it, on both.

What a caller can see change with the flag ON, each held to its form by
tests/test_engine_e_manual_search_via_mesh.py:
  1. A request that names no caller is refused by name before any search. OFF, it searches.
  2. A list or set filter value means "one of these". OFF, every value is `equal`.
  3. A chunk with neither `source_url` nor `uri` gets a card address made of its document and page,
     because a reader's row carries no store id. Two such chunks of one page share one card.
  4. A collection that is not there reads as "no relevant manual text". OFF, it is an error.
  5. A card's relevance is the chunk's similarity. OFF, it is the 0.0 near_vector gives as `score`.
  6. A search that failed says that it failed, or that the store was not reached, and no more.
"""
from __future__ import annotations

import os
from types import SimpleNamespace
from typing import Any

import weaviate.classes as wvc
from iagent_mesh.interfaces import Initiator

try:
    from utils.embed import embed_query, observe_query_embedding
    from utils.mesh_vectors import WeaviateVectors
except ImportError:
    from agent_fleet.utils.embed import embed_query, observe_query_embedding
    from agent_fleet.utils.mesh_vectors import WeaviateVectors

_VIA_MESH_RAW = os.getenv("MANUAL_SEARCH_VIA_MESH")
MANUAL_SEARCH_VIA_MESH = (_VIA_MESH_RAW or "").strip().lower() in ("true", "1", "yes")
print(
    f"manual search: {'MESH (MeshVectors.nominate)' if MANUAL_SEARCH_VIA_MESH else 'DIRECT'} "
    f"({'explicit config' if _VIA_MESH_RAW is not None else 'DEFAULT (off)'}) "
    f"[neo4j_expert: MANUAL_SEARCH_VIA_MESH]",
    flush=True,
)

LIMIT = 3

CALLER_REQUIRED = (
    "Manual text search refused: it reads on a person's behalf, and this request names no caller "
    "(user_email is missing or blank). No search was run."
)


class CallerRequired(ValueError):
    """The mesh form was asked to search with no caller. Raised before any search."""


class ManualSearchFailed(RuntimeError):
    """The mesh form got no answer. Its text says which kind, and nothing the store said."""


def _direct(client, collection_name: str, domain_label: str, query: str, metadata_filters) -> list:
    """The engine's own query, moved here unchanged from the tool's body."""
    collection = client.collections.get(collection_name)
    # Strict domain segregation, AND-ed with whatever the caller filters on.
    final_filter = wvc.query.Filter.by_property("domain").equal(domain_label)
    if metadata_filters and isinstance(metadata_filters, dict):
        final_filter = wvc.query.Filter.all_of([final_filter] + [
            wvc.query.Filter.by_property(key).equal(value) for key, value in metadata_filters.items()])
    asked = wvc.query.MetadataQuery(score=True, certainty=True, distance=True)
    # The vector comes from embed_query (the gateway's /embeddings), not from the store's own
    # near_text vectorizer, which points at a host the cluster cannot reach.
    try:
        response = collection.query.near_vector(
            near_vector=embed_query(query), limit=LIMIT, filters=final_filter, return_metadata=asked)
    except Exception as embed_err:
        print(f"embed_query failed in Engine E; BM25 fallback: {embed_err}")
        response = collection.query.bm25(
            query=query, limit=LIMIT, filters=final_filter, return_metadata=asked)
    return list(response.objects)


def _hit(row: dict[str, Any]) -> SimpleNamespace:
    """A reader's row in the shape the gate and the source card read off a driver object."""
    properties = dict(row)
    score = properties.pop("score", None)
    page = properties.get("page_number")
    return SimpleNamespace(
        properties=properties,
        metadata=SimpleNamespace(score=score, certainty=None, distance=None),
        uuid=f"{properties.get('doc_id') or 'unknown'}" + (f"/p{page}" if page is not None else ""),
    )


def _via_mesh(client, collection_name: str, domain_label: str, query: str, metadata_filters,
              caller_email: str) -> list:
    if not (caller_email or "").strip():
        raise CallerRequired(CALLER_REQUIRED)
    if not domain_label:
        # The reader takes "no domain" as "every domain". The direct query asks for the domain "",
        # which no chunk has.
        return []
    reader = WeaviateVectors(
        client=client,
        embed=observe_query_embedding,
        filters=wvc.query.Filter,
        metadata=wvc.query.MetadataQuery,
        report=lambda m: print(f"[Engine E] mesh manual search: {m}", flush=True),
    )
    result = reader.nominate(
        Initiator(subject=caller_email, kind="person"),
        collection=collection_name,
        text=query,
        domains=[domain_label],
        limit=LIMIT,
        mode="vector_only",
        metadata_filters=metadata_filters if isinstance(metadata_filters, dict) else {},
    )
    if result.outcome == "unreachable":
        raise ManualSearchFailed("the manual text store could not be reached")
    if result.outcome == "failed":
        raise ManualSearchFailed("the manual text search failed")
    if result.mode == "bm25":
        print("[Engine E] manual search DEGRADED to bm25 (the embedding failed)", flush=True)
    return [_hit(row) for row in (result.rows or ())]


def search(client, *, collection_name: str, domain_label: str, query: str, metadata_filters,
           caller_email: str) -> list:
    """The hits, UNGATED, by the form the flag names. The tool gates each one before the model."""
    if MANUAL_SEARCH_VIA_MESH:
        return _via_mesh(client, collection_name, domain_label, query, metadata_filters, caller_email)
    return _direct(client, collection_name, domain_label, query, metadata_filters)
