"""Shared embedding helper for all iagent-side Weaviate vector reads/writes.

Single source of truth for "what embedding model do we use" AND "what task
prefix do we send." Same function shape (and identical constants) exists
in doc-tools/doc_tools/utils/embed.py. A grep across both repos for
``DEFAULT_EMBED_MODEL`` / ``EXPECTED_EMBED_DIM`` / ``DOCUMENT_PREFIX`` /
``QUERY_PREFIX`` shows every call site — that IS the contract, by design.

Why this exists (and why we DON'T use Weaviate's server-side text2vec module):

  - Server-side `text2vec-ollama` puts the contract in Weaviate config.
    Writer and reader agree only if Weaviate is deployed correctly in every
    cluster. Schema change (new model) is silent — vectors become
    incompatible without any code failing CI.

  - Code-side embed (the goat-yard-archive pattern) puts the contract in
    code: one model name + one dim + one prefix scheme, one helper function
    per intent, one grep to verify alignment. Schema change forces both
    source touches; the guard test asserts only one model-name string and
    one prefix declaration exists.

Why the task prefix split (embed_document vs embed_query):

  nomic-embed-text-v1.5 (and v1) was trained with task-specific prefixes
  baked into the input. Skipping them OR mixing prefixed-vs-unprefixed
  between writer and reader silently splits the embedding space and
  retrieval quality collapses — exactly the silent-fragility class this
  module exists to eliminate. Per nomic-ai's docs:

    - ``search_document: <text>`` for corpus / chunks at write time
    - ``search_query: <text>`` for user queries at read time
    - ``clustering: <text>`` and ``classification: <text>`` for other tasks
      (not used today; add helpers when those tasks land)

  Backends behave differently on prefixes:

    - Ollama: passes ``input`` through verbatim. NO auto-prefix.
    - vLLM / sentence-transformers: MAY auto-prefix depending on config.
    - Real OpenAI / OpenRouter: no prefix concept; just a different model.

  By prefixing in OUR code we get one consistent wire payload regardless of
  backend. When deploying behind vLLM/sentence-transformers, DISABLE that
  server's auto-prefix (otherwise you double-prefix — still consistent
  within itself, but different from Ollama-routed vectors).

Both writers and readers in iagent + doc-tools call THIS module. Weaviate
collections are created WITHOUT a `vectorizer_config`; we always pass
`vector=...` explicitly to Weaviate write/query APIs.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
import httpx


# Default model name. Changing this requires a Weaviate collection rebuild
# (vectors stored under the old model are not numerically compatible with
# vectors from a new model, even if the dimensions match). Keep the default
# stable; override per cluster via LLM_EMBED_MODEL when migrating.
DEFAULT_EMBED_MODEL = "nomic-embed-text"

# Expected embedding dimensionality for the default model. nomic-embed-text
# is nomic-bert-v1.5, which outputs 768-dim vectors. Used by:
#
#   - probe_embedding_dim() — call from engine startup to assert the
#     configured endpoint actually returns the expected dim; surfaces a
#     model-swap mistake immediately rather than at first query.
#   - cross-repo agreement enforcement: doc-tools/doc_tools/utils/embed.py
#     declares the SAME EXPECTED_EMBED_DIM constant. Code review on either
#     constant catches drift.
#
# Weaviate v4 collections WITHOUT a vectorizer_config (our pattern) lock
# the dimension on the FIRST write. Subsequent writes of a different dim
# are rejected loudly with "vector lengths don't match" — that's the
# cross-repo safety net on top of this constant.
#
# Migration to a different-dim model:
#   1. Wipe (or rename + recreate) the affected Weaviate collections.
#   2. Update EXPECTED_EMBED_DIM in BOTH embed.py files.
#   3. Update DEFAULT_EMBED_MODEL in both files.
#   4. Backfill writes to repopulate vectors.
EXPECTED_EMBED_DIM = 768

# Task prefixes. See module docstring for the rationale. Both writer and
# reader call THIS module's helpers; the prefix is on the wire payload, so
# the backend (Ollama / vLLM / OpenAI / OpenRouter) sees a consistent
# request regardless of how it was constructed.
DOCUMENT_PREFIX = "search_document: "
QUERY_PREFIX = "search_query: "


def _resolve_endpoint() -> tuple[str, str, str]:
    """(base_url, api_key, model) tuple with the standard fallbacks.

    Standalone so callers (and tests) can introspect what we resolved
    without having to re-derive it.
    """
    base_url = os.getenv("LLM_BASE_URL") or os.getenv("OPENAI_BASE_URL")
    if not base_url:
        # THE REMEDY IS DERIVED, NOT HARDCODED. This message used to name
        # `http://iagent-litellm:4000/v1` unconditionally — and in a cluster
        # where no such service is deployed, following it verbatim replaces a
        # loud, working fallback with a broken endpoint. An error message is
        # documentation at the moment of failure; a stale one is worse than
        # none, because it is trusted precisely when nobody has time to check.
        #
        # OLLAMA_BASE_URL is the environment's own declaration of where an
        # OpenAI-compatible endpoint lives, so when it is present it is the
        # honest suggestion. Otherwise the message names the VARIABLE and
        # declines to guess an address it cannot verify.
        _hint = os.getenv("OLLAMA_BASE_URL")
        suggestion = (
            f"This environment already declares OLLAMA_BASE_URL={_hint} — if that "
            f"endpoint serves /embeddings, it is the likely value."
            if _hint else
            "Point it at an OpenAI-compatible endpoint that exposes /embeddings "
            "(an in-cluster LiteLLM proxy or an Ollama server's /v1). No default "
            "is assumed: sandbox and work use different endpoints, and inheriting "
            "the wrong one fails worse than not setting it."
        )
        raise RuntimeError(
            "embed requires LLM_BASE_URL (or OPENAI_BASE_URL) to be set. " + suggestion
        )
    api_key = os.getenv("LLM_API_KEY") or os.getenv("OPENAI_API_KEY") or "any"
    model = os.getenv("LLM_EMBED_MODEL", DEFAULT_EMBED_MODEL)
    return base_url, api_key, model


def embed_model_name() -> str:
    """The model name a write would request right now (env first, then the default).

    Same resolution as ``_resolve_endpoint`` but without its base-URL requirement, so a
    caller can key a cache on the model without a gateway configured.
    """
    return os.getenv("LLM_EMBED_MODEL", DEFAULT_EMBED_MODEL)


def _post_embedding(input_payload, timeout: float) -> list:
    """Raw POST against the OpenAI /embeddings endpoint.

    Private — callers must use embed_document / embed_query / their batch
    variants so the task prefix is enforced. The guard test forbids direct
    /embeddings POST in any module other than this one.

    Returns the raw `data` list (list of {embedding: [...], index: ...}
    objects). Strict response validation is done by the public helpers.
    """
    base_url, api_key, model = _resolve_endpoint()
    r = httpx.post(
        f"{base_url.rstrip('/')}/embeddings",
        json={"model": model, "input": input_payload},
        headers={"Authorization": f"Bearer {api_key}"},
        timeout=timeout,
    )
    r.raise_for_status()
    payload = r.json()
    data = payload.get("data") or []
    if not data:
        raise RuntimeError(
            f"Embedding endpoint {base_url} returned an empty response for "
            f"model={model!r}: {payload!r}"
        )
    _record_served(payload.get("model"), model, data)
    return data


#: What the SERVER said it served on the last call, and what we asked for.
#: RULED 2026-09-15: a vector's identity is what PRODUCED it, not what the code believes.
#: `model` here is env-overridable (`LLM_EMBED_MODEL`, L125), so `DEFAULT_EMBED_MODEL` records an
#: INTENT; the response's `model` records the ACT. They can differ two ways — a deployment
#: overriding the variable, and an endpoint serving something other than what was asked for — and
#: the second is invisible to every constant on either side of the wire.
#: Measured 2026-09-15 against the configured endpoint: the response carries
#: `"model": "nomic-embed-text"`, unversioned, in the same payload as the vector it describes.
#: The third member is the length of the first vector in that same reply, ``None`` when the reply
#: carried no vector. One reply is one assignment: a concurrent reply can replace the whole record,
#: never pair one call's model with another call's dimension.
_LAST_SERVED: tuple[str | None, str, int | None] | None = None


def _record_served(served: str | None, requested: str, data: list) -> None:
    global _LAST_SERVED
    first = data[0].get("embedding") if data and isinstance(data[0], dict) else None
    _LAST_SERVED = (served, requested, len(first) if first else None)


def last_served_identity() -> tuple[str, int] | None:
    """``(served model, dimension)`` from this process's LAST embedding reply. No request is made.

    ``None`` until this process has had a reply, and ``None`` when that reply named no model or
    carried no vector: absent is a state, and the requested model is never substituted for it.
    ``None`` too when that reply answered a request for a model other than the one a write would
    request now: what was observed under one requested name says nothing about another.
    The endpoint reports one ``model`` string and no separate version, so that string is the
    served version (ruled 2026-12-19).
    """
    last = _LAST_SERVED
    if last is None:
        return None
    served, requested, dimension = last
    if served is None or not dimension or requested != embed_model_name():
        return None
    return (served, dimension)


@dataclass(frozen=True)
class EmbeddingObservation:
    """What a real embedding call OBSERVED — never what a constant declares.

    This is the reader's half of the `MeshCollectionMeta` contract: the marker beside a vector
    collection records the model that produced its vectors, and a reader comparing its own
    MODULE CONSTANT against that marker would be comparing two beliefs. It has to compare what
    THIS process would actually embed with.
    """

    served: str | None
    """What the endpoint said it served. `None` if the response omitted it — absent is a STATE."""

    requested: str
    """What we asked for — kept so `served != requested` is visible rather than merged away."""

    dimension: int
    """The length of the vector we actually got, never `EXPECTED_EMBED_DIM`."""

    vector: tuple[float, ...] = ()
    """THE VECTOR ITSELF, carried with the identity that produced it.

    Returning these separately would let a caller pair a vector from one call with a model name
    from another — the two-moments problem the served-identity field exists to close. One call,
    one response, one object.
    """

    @property
    def diverged(self) -> bool:
        """The endpoint served something other than what was requested."""
        return self.served is not None and self.served != self.requested


def observe_query_embedding(text: str, timeout: float = 30.0) -> EmbeddingObservation:
    """Embed a probe and report what the endpoint ACTUALLY did.

    One call, one response: the identity and the vector cannot come from different moments.
    """
    vector = embed_query(text, timeout=timeout)
    served, requested = _LAST_SERVED[:2] if _LAST_SERVED else (None, _resolve_endpoint()[2])
    return EmbeddingObservation(
        served=served, requested=requested, dimension=len(vector), vector=tuple(vector)
    )


def embed_document(text: str, timeout: float = 30.0) -> list[float]:
    """Embed ONE corpus chunk for storage in Weaviate.

    Prefixes with DOCUMENT_PREFIX so the backend sees the task-prefixed
    form nomic-embed-text was trained on. Writers MUST use this (not
    embed_query) for corpus inserts — otherwise queries (prefixed with
    QUERY_PREFIX) land in a different region of the embedding space and
    retrieval scores collapse.
    """
    data = _post_embedding(f"{DOCUMENT_PREFIX}{text}", timeout=timeout)
    if "embedding" not in data[0]:
        raise RuntimeError(f"Embedding response missing 'embedding' key: {data[0]!r}")
    return list(data[0]["embedding"])


def embed_documents(texts: list[str], timeout: float = 60.0) -> list[list[float]]:
    """Batch-embed corpus chunks. Same prefix discipline as embed_document.

    Used for ingest paths that have many chunks ready at once (e.g.
    ontology_assets sync, multi-chunk document ingest). Single round-trip
    against backends that support batch input; backends that don't fall
    back to a sequential loop internally.
    """
    prefixed = [f"{DOCUMENT_PREFIX}{t}" for t in texts]
    data = _post_embedding(prefixed, timeout=timeout)
    if len(data) != len(texts):
        raise RuntimeError(
            f"Embedding endpoint returned {len(data)} vectors for "
            f"{len(texts)} inputs"
        )
    return [list(d["embedding"]) for d in data]


def embed_query(text: str, timeout: float = 30.0) -> list[float]:
    """Embed a user query for search. Always prefixed with QUERY_PREFIX.

    Readers MUST use this (not embed_document) for query vectors. The
    asymmetric prefix encoding is what tells nomic-embed-text the task
    type; using the wrong prefix produces a vector in the wrong subspace
    of the embedding space and retrieval scores collapse silently.
    """
    data = _post_embedding(f"{QUERY_PREFIX}{text}", timeout=timeout)
    if "embedding" not in data[0]:
        raise RuntimeError(f"Embedding response missing 'embedding' key: {data[0]!r}")
    return list(data[0]["embedding"])


def probe_embedding_dim(probe_text: str = "iagent embed probe") -> int:
    """Optional startup probe — assert the configured endpoint returns
    EXPECTED_EMBED_DIM vectors. Raises with a clear message on mismatch so
    a misconfigured LLM_EMBED_MODEL is caught at boot, not on first write.

    Probes via embed_query (any helper works — they all use the same
    underlying call); EXPECTED_EMBED_DIM is independent of task prefix.
    """
    vec = embed_query(probe_text)
    dim = len(vec)
    if dim != EXPECTED_EMBED_DIM:
        _, _, model = _resolve_endpoint()
        raise RuntimeError(
            f"Embedding-model dimension mismatch: model={model!r} returned "
            f"{dim}-dim vectors but the codebase expects EXPECTED_EMBED_DIM="
            f"{EXPECTED_EMBED_DIM} (the dim for DEFAULT_EMBED_MODEL="
            f"{DEFAULT_EMBED_MODEL!r}). EITHER your LLM_EMBED_MODEL is set "
            f"to a different-dim model than the default, OR you intend "
            f"to migrate the codebase to a new embedder — in which case "
            f"update EXPECTED_EMBED_DIM in agent_fleet/utils/embed.py AND "
            f"doc-tools/doc_tools/utils/embed.py, AND wipe/rebuild every "
            f"Weaviate collection that stores vectors. See the EXPECTED_EMBED_DIM "
            f"docstring for the full migration checklist."
        )
    return dim
