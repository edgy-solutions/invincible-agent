"""Gateway v0.2 substrate writers.

Neo4j + Weaviate writers for the v0.2 atomic-registration saga.

THE GRAPH HALF GOES THROUGH THE SDK WRITER (iagent-mesh v0.9.5). The four edge paths --
predicate merge and compensation, PARAMETERISED_BY sync and compensation -- hand an
EdgeIdentity / EdgeIdentityFilter to ``Neo4jGraphWriter`` (agent_fleet/utils/mesh_writers),
configured by ``PREDICATE_EDGE_FAMILY`` or ``PARAMETERISED_BY_FAMILY``, as the registrar's
DELEGATE (``registrar_initiator``). No edge-writing Cypher remains in this module; the read
probe is the only statement here. The Weaviate half is still direct.

Lifted from ``doc_tools/assets/aitool_linker.py`` per ADR-0006 §Addendum
(2026-06-13). Behavioral difference from the lifted versions:
**exceptions PROPAGATE here.** The sensor's path could swallow Weaviate
failures because Cypher exact-match was the routing fallback. The
saga can't swallow them — it has to know the substrate truth in order
to compensate. The conjunctive-read invariant the rollback decision
rests on is broken the moment a substrate write fails silently.

Each write raises on failure; the edge paths turn a writer result that is not applied
back into a raise. ``compensate_*`` mirrors handle "the write succeeded but we now need
to undo it" — they MUST be idempotent so the Restate saga can replay
a compensation step that already partially ran.
"""

from __future__ import annotations

import logging
import os
import re
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from typing import Any, Optional
from uuid import UUID

from iagent_mesh.interfaces import EdgeIdentity, EdgeIdentityFilter, Initiator
from iagent_mesh.write_results import MeshWriteResult

try:  # package first: one module object per exception and class (the image copies utils/)
    from agent_fleet.utils.mesh_writers.neo4j_graph import ENDPOINT_ABSENT, Neo4jGraphWriter
except ImportError:  # pragma: no cover - container layout
    from utils.mesh_writers.neo4j_graph import ENDPOINT_ABSENT, Neo4jGraphWriter  # type: ignore[no-redef]

try:
    from agent_fleet.utils.mesh_writers.weaviate_vectors import FleetEmbedder, WeaviateVectorsWriter
except ImportError:  # pragma: no cover - container layout
    from utils.mesh_writers.weaviate_vectors import (  # type: ignore[no-redef]
        FleetEmbedder,
        WeaviateVectorsWriter,
    )

try:
    from agent_fleet.utils.failure_text import failure, read_failure, read_reason
except ImportError:  # pragma: no cover - container layout
    from utils.failure_text import failure, read_failure, read_reason  # type: ignore[no-redef]

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Helpers shared with the lifted code
# ---------------------------------------------------------------------------

def _get_verb_local_name(verb_iri: str) -> str:
    """`mesh:lookupOwnership` → `lookupOwnership`. Pure string op."""
    if ":" in verb_iri:
        return verb_iri.split(":", 1)[1]
    if "#" in verb_iri:
        return verb_iri.rsplit("#", 1)[1]
    return verb_iri.rsplit("/", 1)[-1]


def _build_search_text(
    *, verb_iri: str, verb_local: str, synonyms: list[str], description: str
) -> str:
    """The BM25-indexed blob Engine O's hybrid search runs against.

    Anti-synonyms are intentionally NOT folded in — Engine O reads them
    separately and applies a lexical-overlap penalty after Weaviate
    returns candidates.
    """
    parts = [verb_iri, verb_local]
    parts.extend(synonyms)
    if description:
        parts.append(description)
    return " ".join(filter(None, parts))


def _deterministic_predicate_uuid(
    verb_iri: str,
    input_uri: str,
    frontend_id: str = "",
    archetype: str = "",
    frontend_version: str = "",
) -> UUID:
    """Same UUID5 derivation as ``aitool_linker.sync_predicate_to_weaviate``
    — keeps the deterministic key compatible across the gateway and the
    historic sensor path so re-syncs upsert the same row.

    TWO SPECIES, TWO KEY SHAPES, and the verb shape is FROZEN.

    A verb is uniquely identified by ``(verb_iri, input_uri)``: one provider
    answers one verb for one input type. Passing no frontend/archetype produces
    a byte-identical name string to the original derivation, so every existing
    verb row upserts to the SAME uuid it already has. Changing that would not
    "migrate" them — it would mint new uuids and leave the originals orphaned as
    duplicates, which is the failure a schema change is most likely to cause
    silently.

    A PRESENTATION is not: a menu entry is ``(subject, archetype)`` and it
    belongs to a specific frontend. Cortex rendering OwnershipFact as a
    KNOWLEDGE_DOCUMENT and OpenDDIL rendering the same subject as a CHART_WIDGET
    are two real, simultaneous menu entries — under the verb-shaped key they
    collide on ``(mesh:rendersAs, OwnershipFact)`` and the second silently
    overwrites the first. That collision was DEFERRED when the manifest learned
    the species, on the grounds that nothing yet read per-frontend menus. The
    read path is what makes it bite, so it is closed here rather than discovered
    as a mystery overwrite by the first two-frontend deployment.

    A PRESENTATION IS ALSO PER VERSION, and the version is the LAST part of the
    name. A stale browser tab still runs the old bundle while a fresh one runs
    the new, and the two ask for different menus; under the two-frontend key the
    second deploy overwrites the first and the stale tab is served a menu its
    bundle cannot render. ``frontend_version`` is appended ONLY when non-empty,
    so an unversioned presentation and every verb keep the exact name string
    they had -- they upsert to the uuid they already own. Appending ``|`` with an
    empty version would have been the cheaper code and would have re-minted every
    existing presentation row as a duplicate.
    """
    import hashlib
    name = f"{verb_iri}|{input_uri}"
    if frontend_id or archetype:
        name = f"{name}|{frontend_id}|{archetype}"
    if frontend_version:
        name = f"{name}|{frontend_version}"
    # uuid5 over NAMESPACE_DNS with a known name string. We compute it
    # without importing weaviate's helper to keep this module
    # dependency-light at import time.
    namespace = UUID("6ba7b810-9dad-11d1-80b4-00c04fd430c8")  # NAMESPACE_DNS
    h = hashlib.sha1(namespace.bytes + name.encode("utf-8")).digest()
    return UUID(bytes=h[:16], version=5)


# ---------------------------------------------------------------------------
# Neo4j writes — through the SDK's MeshGraphWriter, never a local Cypher string
# ---------------------------------------------------------------------------
#
# EVERY GRAPH WRITE THIS MODULE MAKES GOES THROUGH `Neo4jGraphWriter` (agent_fleet/utils/
# mesh_writers/neo4j_graph.py), configured by one of the two FAMILIES below. The four
# functions keep their names, arguments and return values, so the saga is unchanged; what is
# gone is the Cypher they used to carry. A family is the whole difference between them:
#
#   family             relationship type                     verb prop   key prop
#   predicate edge     the verb's local name (DERIVED)       iri         _tool_urn
#   PARAMETERISED_BY   PARAMETERISED_BY (FIXED)              verb_iri    _tool_urn
#
# IDENTITY IS `(verb, key)` AND THE KEY IS `_tool_urn`, per doc-tools a44b9fb. Without
# `_tool_urn` in the match-key, N providers offering the same predicate collapse into one edge
# with last-write-wins. The substrate-invariant test
# `tests/routing/test_substrate_invariants.py::test_mesh_resolve_instance_has_one_edge_per_provider`
# pins this property; the saga MUST preserve it.
#
# A WRITE IS ATTRIBUTED TO A PERSON, OR TO A DELEGATE ACTING FOR ONE. The registrar is a service,
# and the writer RAISES for a bare service identity. Who the registrar acts on behalf of is not
# derivable from a manifest, so it is configuration, and an unset value is an error at the write
# rather than a default invented here.

#: The two edge families this module writes. Exported so a test can construct the SAME writer
#: against a scratch label (tests/test_mesh_writers_conform.py) rather than restate the config.
PREDICATE_EDGE_FAMILY = {
    "node_label": "OntologyClass",
    "node_key": "uri",
    "relationship_type": _get_verb_local_name,
    "verb_property": "iri",
    "key_property": "_tool_urn",
}
PARAMETERISED_BY_FAMILY = {
    "node_label": "OntologyClass",
    "node_key": "uri",
    "relationship_type": "PARAMETERISED_BY",
    "verb_property": "verb_iri",
    "key_property": "_tool_urn",
}

REGISTRAR_ON_BEHALF_OF_ENV = "MESH_REGISTRAR_ON_BEHALF_OF"
_REGISTRAR_SUBJECT = "mesh-registrar"


class RegistrarIdentityUnset(RuntimeError):
    """The registrar was asked to write without knowing whom it writes for."""


def registrar_initiator() -> Initiator:
    """The registrar as a DELEGATE, from configuration. Raises when unset.

    NOT a service identity with the check skipped, and not a person invented to satisfy it:
    either would be an attribution no one can be asked about, which is what the gate refuses.
    """
    on_behalf_of = os.getenv(REGISTRAR_ON_BEHALF_OF_ENV, "").strip()
    if not on_behalf_of:
        raise RegistrarIdentityUnset(
            f"{REGISTRAR_ON_BEHALF_OF_ENV} is unset: the registrar writes graph edges as a "
            f"delegate and must name the person it acts for. No edge was written."
        )
    return Initiator(subject=_REGISTRAR_SUBJECT, kind="delegate", on_behalf_of=on_behalf_of)


def _writer(driver: Any, family: dict) -> Neo4jGraphWriter:
    return Neo4jGraphWriter(driver=driver, **family)


class RegistrarStoreRefused(RuntimeError):
    """A store, reached through its SDK writer, did not do what the registrar asked.

    Carries the writer's own answer, so a caller reads WHY from ``outcome`` (the SDK's word:
    ``denied``, ``unavailable``, ``rejected``...) and never by parsing the message. A
    ``RuntimeError`` subclass: the saga's compensation path already catches that, and a write the
    store refused must reach it exactly as before.
    """

    def __init__(self, what: str, *, outcome: str, detail: str | None, context: dict | None = None):
        self.what = what
        self.outcome = outcome
        self.detail = detail
        self.context = dict(context or {})
        self.failure_reason = read_reason(self)  # what a line about this may say: see `failure_text`
        super().__init__(f"{what}: {outcome}: {detail} {self.context}")


#: What a line says when the read-back fails: by store, and by whether that store answered.
NOT_READ_BACK = {
    ("graph", True): "the graph store has no edge for the new verb",
    ("vector", True): "the vector store has no Predicate row for the new verb",
    ("graph", False): "the graph store could not be read back",
    ("vector", False): "the vector store could not be read back",
}


class RegistrationNotReadBack(RuntimeError):
    """One store does not hold the write, or did not say whether it does.

    A line names the store from ``store`` and ``answered`` (the key of `NOT_READ_BACK`), never from
    the message. When the store did not say, the client's own exception is the ``__cause__``, and a
    line gives that one's reason, type and hash.
    """

    def __init__(self, message: str, *, store: str, answered: bool = True):
        self.store = store
        self.answered = answered
        super().__init__(message)


@contextmanager
def _reading_back(store: str):
    """The caller says which store it reads; whatever the read raises goes on with that name."""
    try:
        yield
    except Exception as exc:
        raise RegistrationNotReadBack("the read-back failed", store=store, answered=False) from exc


def _raise_unless_applied(what: str, result: MeshWriteResult, **context: Any) -> None:
    """Exceptions PROPAGATE here (module docstring) — a write result is turned back into one."""
    if not result.applied:
        raise RegistrarStoreRefused(
            what, outcome=result.outcome, detail=result.detail, context=context,
        )


def _count(driver: Any, family: dict, initiator: Initiator, f: EdgeIdentityFilter) -> int:
    """How many edges a filter matches, BEFORE a delete removes them.

    `delete_edges` answers written-or-not and never a count; the saga logs the count and a
    test asserts it, so it is read first. A failed read RAISES rather than counting zero: a zero
    from an unreachable store is the confident-empty answer `MeshResult` exists to prevent.
    """
    seen = _writer(driver, family).has_edges(initiator, identity_filter=f)
    if seen.outcome == "empty":
        return 0
    if seen.outcome != "answered":
        raise RegistrarStoreRefused("edge count failed", outcome=seen.outcome, detail=seen.detail)
    return len(seen.rows)


def merge_neo4j_predicate_edge(
    *,
    driver: Any,
    verb_iri: str,
    input_uri: str,
    output_uri: str,
    tool_urn: str,
    rel_props: dict,
    initiator: Optional[Initiator] = None,
) -> None:
    """MERGE the predicate edge from input to output. Raises on failure.

    ``rel_props`` is the full property bag the relationship should carry — everything the
    discovery Cypher reads (provider, timeout_s, endpoint_url, owner_persona, ...). It may carry
    `iri` and `_tool_urn` (main.py's builder does); they MUST equal the identity, because the
    writer sets them from it and refuses a payload that names them.

    A `None` VALUE IS OMITTED, NOT WRITTEN. The writer refuses `None` (refuse-not-strip), and
    the old Cypher stored it as "no property" anyway. The only value in main.py's bag that can be
    `None` is `endpoint_url`, which its validator requires for an Engine and forbids for a
    Presentation; `arity` and `timeout_s` are already omitted when unset.

    Idempotency: the writer MERGEs on `(iri, _tool_urn)` and updates the props on a match, so
    re-running this after the saga replayed past it is safe — the same write happens.
    """
    for prop, expected in (("iri", verb_iri), ("_tool_urn", tool_urn)):
        if prop in rel_props and rel_props[prop] != expected:
            raise ValueError(
                f"merge_neo4j_predicate_edge: rel_props[{prop!r}]={rel_props[prop]!r} disagrees "
                f"with the identity {expected!r}"
            )
    payload = {
        k: v for k, v in rel_props.items() if k not in ("iri", "_tool_urn") and v is not None
    }
    payload["_input_uri"] = input_uri
    payload["_output_uri"] = output_uri
    result = _writer(driver, PREDICATE_EDGE_FAMILY).write_edge(
        initiator or registrar_initiator(),
        identity=EdgeIdentity(subject=input_uri, verb=verb_iri, object=output_uri, key=tool_urn),
        payload=payload,
    )
    # An absent endpoint is a Contract D violation that should have been caught upstream of the
    # saga; the writer names it ENDPOINT_ABSENT and this raises with both URIs.
    _raise_unless_applied(
        "merge_neo4j_predicate_edge", result, input_uri=input_uri, output_uri=output_uri)


# ── PARAMETERISED_BY: the verb is reachable from a class it TAKES, not only one it is ABOUT ──
#
# Contract (one declaration, in tests/routing/test_the_pool_reaches_parameterised_verbs.py):
#
#     (verb_subject:OntologyClass)-[:PARAMETERISED_BY]->(referent:OntologyClass)
#         verb_iri : the verb's registered `iri`, joining back to the verb relationship
#         slot     : the declaring slot's name
#         required : the slot's own flag, ALWAYS written, true or false
#
# THE DIRECTION IS FORCED, NOT CHOSEN. The ruling said "an edge from the verb to each referent
# class". A verb in this graph IS a relationship, and NEO4J CANNOT ORIGINATE AN EDGE AT A
# RELATIONSHIP — so it runs from the verb's SUBJECT class and carries `verb_iri` to say which
# verb it speaks for. Without that property one edge would admit EVERY verb on that subject.
#
# `required` IS ALWAYS WRITTEN, including false. The pool filters with
# `coalesce(p.required, false) = true`, which is DEFENCE against a missing property rather than
# permission to omit it: an edge with no `required` is one the pool silently ignores, and that
# shortfall is invisible from both sides. Writing false also keeps the consumer's control arm
# meaningful — an arm asserting "a required:false edge does not widen the pool" is asserting
# against a case that cannot occur if this function never writes one.
#
# IDENTITY IS THE PAIR `(verb_iri, _tool_urn)`, NOT THE VERB. One verb iri may be registered by
# several providers from DIFFERENT subject classes, so `_tool_urn` says whose parameterisation an
# edge is — exactly as it does on the verb relationship itself. The pool joins on both halves.
#
# ONE EDGE PER REFERENT, NOT PER SLOT. The SDK writer keys an edge on its endpoints plus
# `(verb, key)`, so two slots naming the SAME referent class are one edge. The old Cypher put
# `slot` in the match-key and wrote two. Nothing reads `p.slot` (the pool reads `required`,
# `verb_iri` and `_tool_urn`), so the edge carries every declaring slot's name, sorted and
# comma-joined, and `required` is true when ANY of them is — the one reading under which the
# pool admits the verb exactly when the per-slot edges would have.
#
# ONLY SPOKEN SLOTS CARRY A REFERENT, so only spoken slots can parameterise. A handle is
# resolved by the dispatcher and was never something a speaker names. Nothing is filtered on
# `kind` here — the absence of `referent` already encodes it, and a second gate would be a
# second implementation of that rule.


def _parameterised_filter(*, verb_iri: str, input_uri: str, tool_urn: str) -> EdgeIdentityFilter:
    return EdgeIdentityFilter(subject=input_uri, verb=verb_iri, key=tool_urn)


def sync_parameterised_by_edges(
    *,
    driver: Any,
    verb_iri: str,
    input_uri: str,
    tool_urn: str,
    slots: Any,
    initiator: Optional[Initiator] = None,
) -> dict:
    """Make this verb's PARAMETERISED_BY edges EXACTLY match its current declaration.

    A SYNC, NOT A MERGE, and the difference is a real defect rather than tidiness. MERGE alone
    is ACCRETIVE: a slot removed from a manifest leaves its edge behind, and that edge keeps
    widening the pool for a parameter the verb no longer takes — a verb admitted for a reason
    that has ceased to be true. Deleting this verb's edges first makes the edge set a statement
    about the CURRENT declaration rather than about every declaration there has ever been.

    SCOPED TO `(verb_iri, _tool_urn)`, AND THE PAIR IS LOAD-BEARING. Scoping the delete to
    `verb_iri` alone was an ACTIVE defect, not a theoretical one: ONE VERB CAN HAVE SEVERAL
    PROVIDERS. `mesh:finVarianceDrivers` is registered by `engine_fin_finance` from `fin#Program`
    and by `engine_fin_finance_by_subject` from `fin#ControlAccount`, both declaring
    `program_id`. Under a verb-only sync the SECOND provider to register would DELETE the first's
    parameterisation and write only its own — the first silently loses its widening until it
    happens to re-register, and nothing errors anywhere. The predicate compensation below filters
    on BOTH "so a concurrent registration that already committed for a different provider is NOT
    collaterally deleted". The parameterisation edge inherits that identity or it inherits that
    bug.

    Returns ``{"written": [...], "unresolved": [...], "deleted": n}``. `written` names SLOTS
    (every slot whose referent's edge was written); `unresolved` names slots whose referent class
    has no OntologyClass node — REPORTED, never silently dropped.

    WHY UNRESOLVED IS NOT AN EXCEPTION. `merge_neo4j_predicate_edge` raises when the input or
    output class is missing, because without them the verb cannot be reached at all. A missing
    REFERENT is different in kind: the verb is still reachable through its own subject by the
    coverage leg, so raising here would turn a working registration into an outage over a
    widening it never had. Silence is the other error — that is the silent-shortfall shape, a
    pool that is correct and short at once — so the caller is handed the names and logs them.
    ONLY an absent endpoint is unresolved; any other failed or unreachable write RAISES, and the
    saga logs it as a failed sync.
    """
    who = initiator or registrar_initiator()
    writer = _writer(driver, PARAMETERISED_BY_FAMILY)
    scope = _parameterised_filter(verb_iri=verb_iri, input_uri=input_uri, tool_urn=tool_urn)

    deleted = _count(driver, PARAMETERISED_BY_FAMILY, who, scope)
    _raise_unless_applied(
        "sync_parameterised_by_edges(delete)", writer.delete_edges(who, identity_filter=scope),
        verb_iri=verb_iri, tool_urn=tool_urn)

    # referent -> (slot names, required-by-any), in declaration order of first appearance.
    by_referent: dict = {}
    for decl in (slots or []):
        if not (isinstance(decl, dict) and decl.get("referent")):
            continue
        slot_name = str(decl.get("name") or "")
        if not slot_name:
            continue
        names, required = by_referent.get(str(decl["referent"]), ([], False))
        # bool() is deliberate: a manifest carrying required="false" (a STRING) would otherwise
        # be written truthy, and the pool's `= true` would admit an optional slot — the
        # unconstrained enum ADR-0018 exists to prevent.
        by_referent[str(decl["referent"])] = (
            names + [slot_name], required or bool(decl.get("required", False)))

    written: list = []
    unresolved: list = []
    for referent, (names, required) in by_referent.items():
        result = writer.write_edge(
            who,
            identity=EdgeIdentity(subject=input_uri, verb=verb_iri, object=referent, key=tool_urn),
            payload={"slot": ",".join(sorted(names)), "required": required},
        )
        if result.applied:
            written += names
        elif result.outcome == "failed" and (result.detail or "").startswith(ENDPOINT_ABSENT):
            unresolved += [{"slot": n, "referent": referent} for n in names]
        else:
            _raise_unless_applied(
                "sync_parameterised_by_edges", result, verb_iri=verb_iri, referent=referent)

    if unresolved:
        logger.warning(
            "parameterised_by: %d slot(s) declare a referent with no OntologyClass node, so "
            "%s will NOT be reachable through them: %s. The verb is still reachable through "
            "its own subject; this is a shortfall in the widening, not an outage.",
            len(unresolved), verb_iri, unresolved,
        )

    return {"written": written, "unresolved": unresolved, "deleted": deleted}


def compensate_parameterised_by_edges(
    *,
    driver: Any,
    verb_iri: str,
    input_uri: str,
    tool_urn: str,
    initiator: Optional[Initiator] = None,
) -> int:
    """DELETE this PROVIDER's PARAMETERISED_BY edges for this verb. Idempotent."""
    who = initiator or registrar_initiator()
    scope = _parameterised_filter(verb_iri=verb_iri, input_uri=input_uri, tool_urn=tool_urn)
    deleted = _count(driver, PARAMETERISED_BY_FAMILY, who, scope)
    _raise_unless_applied(
        "compensate_parameterised_by_edges",
        _writer(driver, PARAMETERISED_BY_FAMILY).delete_edges(who, identity_filter=scope),
        verb_iri=verb_iri, tool_urn=tool_urn)
    return deleted


def compensate_neo4j_predicate_edge(
    *,
    driver: Any,
    verb_iri: str,
    input_uri: str,
    output_uri: str,
    tool_urn: str,
    initiator: Optional[Initiator] = None,
) -> int:
    """DELETE the predicate edge for this registration's identity.

    Returns the count of edges deleted (0 if no edge matched — the saga
    is replaying a compensation step that already ran, which is fine).
    Idempotent by construction: the filter binds the exact identity, so
    concurrent registrations for other providers survive.
    """
    who = initiator or registrar_initiator()
    scope = EdgeIdentityFilter(subject=input_uri, verb=verb_iri, object=output_uri, key=tool_urn)
    deleted = _count(driver, PREDICATE_EDGE_FAMILY, who, scope)
    _raise_unless_applied(
        "compensate_neo4j_predicate_edge",
        _writer(driver, PREDICATE_EDGE_FAMILY).delete_edges(who, identity_filter=scope),
        verb_iri=verb_iri, tool_urn=tool_urn)
    return deleted


# ---------------------------------------------------------------------------
# Weaviate writer — Predicate collection upsert
# ---------------------------------------------------------------------------

_PREDICATE_COLLECTION = "Predicate"

#: Running count of Predicate rows whose vector was reused (embed skipped) in this process.
#: Shown since process start as ``embeds_reused`` on the registrar's status surface (main.py).
_EMBED_REUSED = {"n": 0}


def _embed_key_property(wvc: Any) -> Any:
    """`embed_key`: hash of (model, exact embedded text); not searchable, not filterable."""
    return wvc.config.Property(
        name="embed_key",
        data_type=wvc.config.DataType.TEXT,
        skip_vectorization=True,
        index_searchable=False,
        index_filterable=False,
    )


def _embed_served_property(wvc: Any) -> Any:
    """`embed_served`: the served model and dimension of the row's vector, written by the fleet's
    vectors writer beside `embed_key`; not searchable, not filterable."""
    return wvc.config.Property(
        name="embed_served",
        data_type=wvc.config.DataType.TEXT,
        skip_vectorization=True,
        index_searchable=False,
        index_filterable=False,
    )


def _embed_key(text: str, model: str, prefix: str) -> str:
    """sha256 over the exact payload embed_document sends plus the requested model."""
    import hashlib

    return hashlib.sha256(f"{model}\n{prefix}{text}".encode("utf-8")).hexdigest()


#: The property Engine O's hybrid search reads the row's text from. The writer stores the text
#: there, once (ruled 2026-12-16: configured per collection on the writer, no second copy).
_PREDICATE_TEXT_PROPERTY = "search_text"


class _RegistrarEmbedder(FleetEmbedder):
    """The fleet embedder, with the registrar's embed key and its call-time lookup.

    ``embed_document`` is looked up at each call, under the name the runtime imports it by, as
    the registrar always has. The embed key is :func:`_embed_key`, unchanged, so a Predicate row
    stored before the registrar wrote through the SDK keeps reusing its vector.
    """

    def embed(self, text: str) -> Any:
        try:
            from utils.embed import embed_document
        except ImportError:
            from agent_fleet.utils.embed import embed_document
        return embed_document(text)

    def embed_key(self, text: str) -> str:
        try:
            from utils.embed import DOCUMENT_PREFIX, embed_model_name
        except ImportError:
            from agent_fleet.utils.embed import DOCUMENT_PREFIX, embed_model_name
        return _embed_key(text, embed_model_name(), DOCUMENT_PREFIX)

    def served_identity(self) -> Any:
        """The served model and dimension of this process's last embedding reply, looked up under
        the same name ``embed`` uses, so both read one module's record. No request is made."""
        try:
            from utils.embed import last_served_identity
        except ImportError:
            from agent_fleet.utils.embed import last_served_identity
        return last_served_identity()


#: What the start observation embeds, and the timeout handed to the embed request. httpx applies
#: that timeout to each phase of the request (connect, read, write, pool), so it is not a bound on
#: the total wait. The text is never stored.
_START_OBSERVATION_TEXT = "mesh-registrar start"
_START_OBSERVATION_TIMEOUT_S = 5.0


def observe_embed_endpoint_at_start() -> Any:
    """Ask the embedding endpoint once, so this process knows what it serves before it writes.

    Ruled by the architect, 2026-12-21. A registrar whose writes are all reuses never embeds, so
    it never learns the served model and never notices a swapped one. One request at start sets
    that observation; the reply's vector is discarded. Best effort: an endpoint that does not
    answer is logged by exception class and the registrar starts as it did before, reusing on
    the key alone until its first embedding. Returns the observed identity, or None.
    """
    try:
        from utils.embed import embed_document
    except ImportError:
        from agent_fleet.utils.embed import embed_document
    try:
        embed_document(_START_OBSERVATION_TEXT, timeout=_START_OBSERVATION_TIMEOUT_S)
    except Exception as e:  # noqa: BLE001 -- never stop the start on the observation
        logger.warning(
            "[mesh_registrar v2] embed endpoint not observed at start: %s", type(e).__name__
        )
        return None
    return _RegistrarEmbedder().served_identity()


def _predicate_writer(weaviate_client: Any) -> WeaviateVectorsWriter:
    """The SDK vectors writer over the Predicate collection. Built per call: it holds no state
    the registrar needs across calls, and the client it wraps is the caller's."""
    return WeaviateVectorsWriter(
        client=weaviate_client,
        embedder=_RegistrarEmbedder(),
        written_by="agent_fleet.mesh_registrar.v2_substrate",
        text_properties={_PREDICATE_COLLECTION: _PREDICATE_TEXT_PROPERTY},
    )


def _predicate_row_id(
    verb_iri: str, input_uri: str, frontend_id: str, archetype: str, frontend_version: str,
) -> str:
    """The row's EXISTING key, as the id handed to the writer. A canonical lower-case UUID is
    stored under exactly that key, so every row keeps the uuid it already has."""
    return str(_deterministic_predicate_uuid(
        verb_iri, input_uri, frontend_id or "", archetype or "", frontend_version or "",
    ))


def _ensure_predicate_collection(weaviate_client: Any) -> None:
    """Create the Weaviate ``Predicate`` collection WITH
    ``IndexPropertyLength=true`` if it does not already exist.

    The registrar is the FIRST writer to touch this collection after a
    substrate wipe — it runs on engine self-registration, BEFORE the
    doc-tools sensor's ``aitool_linker`` pass. A bare ``collections.get()``
    followed by ``data.insert()`` (below) lets Weaviate AUTO-SCHEMA create
    the collection with default config — i.e. WITHOUT the length index. Engine
    O's ``/classify_predicate`` ORs a ``domains length == 0`` clause into its
    domain-scope filter, and Weaviate rejects that clause unless property
    length is indexed:

        "Property length must be indexed to be filterable! add
         IndexPropertyLength: true to the invertedIndexConfig in Predicate."

    When it rejects, the predicate hybrid search returns empty and routing
    silently degrades to the generalist for every entitled-domain caller
    (work 2026-07-18: the doc-tools fold was in place but never fired because
    the registrar had already auto-created the indexless collection). This
    mirrors ``doc_tools/assets/aitool_linker._ensure_predicate_collection`` so
    that WHICHEVER writer creates the collection first sets the index. No-op
    when the collection already exists.
    """
    import weaviate.classes as wvc

    try:
        from utils.weaviate_utils import named_vector_config
    except ImportError:  # pragma: no cover — import path differs by runtime
        from agent_fleet.utils.weaviate_utils import named_vector_config

    if weaviate_client.collections.exists(_PREDICATE_COLLECTION):
        # A collection created before `embed_key` or `embed_served` existed lacks the property;
        # add it so the first replace does not depend on auto-schema being enabled. Best effort:
        # any failure (property present, auto-schema covers it) must not block a registration.
        try:
            coll = weaviate_client.collections.get(_PREDICATE_COLLECTION)
            names = {p.name for p in coll.config.get().properties}
            for name, declare in (
                ("embed_key", _embed_key_property), ("embed_served", _embed_served_property),
            ):
                if name not in names:
                    coll.config.add_property(declare(wvc))
        except Exception as e:
            print("[mesh_registrar v2] embed property check skipped: "
                  f"{failure(e, 'WEAVIATE_HTTP_HOST', 'WEAVIATE_GRPC_HOST')}")
        return
    weaviate_client.collections.create(
        name=_PREDICATE_COLLECTION,
        inverted_index_config=wvc.config.Configure.inverted_index(
            index_property_length=True,
        ),
        # THE VECTOR SPACE IS DECLARED, not left to the client's implicit default. A bare
        # create emits a space named `default` that a positional `vector=` never writes to,
        # so every row reads back as vectorised and no vector search can find one. See
        # `weaviate_utils.VECTOR_SPACE` for the measurement; the WRITE half is at the
        # `data.insert`/`data.replace` below and the two must name the same space.
        **named_vector_config(),
        properties=[
            wvc.config.Property(name="verb_iri", data_type=wvc.config.DataType.TEXT),
            wvc.config.Property(name="verb_local", data_type=wvc.config.DataType.TEXT),
            wvc.config.Property(name="input_uri", data_type=wvc.config.DataType.TEXT),
            wvc.config.Property(name="output_uri", data_type=wvc.config.DataType.TEXT),
            wvc.config.Property(name="endpoint_url", data_type=wvc.config.DataType.TEXT),
            wvc.config.Property(name="owner_persona", data_type=wvc.config.DataType.TEXT),
            wvc.config.Property(name="domains", data_type=wvc.config.DataType.TEXT_ARRAY),
            wvc.config.Property(name="cost_class", data_type=wvc.config.DataType.TEXT),
            wvc.config.Property(name="requires_human_approval", data_type=wvc.config.DataType.BOOL),
            wvc.config.Property(name="search_text", data_type=wvc.config.DataType.TEXT),
            wvc.config.Property(name="synonyms", data_type=wvc.config.DataType.TEXT_ARRAY),
            wvc.config.Property(name="anti_synonyms", data_type=wvc.config.DataType.TEXT_ARRAY),
            wvc.config.Property(name="description", data_type=wvc.config.DataType.TEXT),
            wvc.config.Property(name="tool_urn", data_type=wvc.config.DataType.TEXT),
            _embed_key_property(wvc),
            _embed_served_property(wvc),
            # ── SECOND SPECIES PAYLOAD (presentations) ────────────────────────
            # A verb row is fully described by (input)-[verb]->(output). A
            # PRESENTATION row is not: the selector also needs to know WHOSE menu
            # it is on, what archetype to name, which fields the archetype needs,
            # and whether it recomputes. Without these the row carries the triple
            # and not the MENU -- `menu_for()` cannot scope, `_satisfies()` cannot
            # evaluate fit, and `_is_live_view()` is always False, which would
            # make ADR-0042 Ruling 9 silently vacuous while reading as enforced.
            wvc.config.Property(name="tool_kind", data_type=wvc.config.DataType.TEXT),
            wvc.config.Property(name="frontend_id", data_type=wvc.config.DataType.TEXT),
            wvc.config.Property(name="archetype", data_type=wvc.config.DataType.TEXT),
            # PER-VERSION MENUS. `frontend_version` is the bundle that registered the
            # row ("" = unversioned); `registered_at` is ISO-8601 UTC with a Z, written
            # by the REGISTRAR at upsert, so lexicographic order IS time order and the
            # reader can pick the newest version without parsing a date.
            wvc.config.Property(name="frontend_version", data_type=wvc.config.DataType.TEXT),
            wvc.config.Property(name="registered_at", data_type=wvc.config.DataType.TEXT),
            wvc.config.Property(name="expected_fields", data_type=wvc.config.DataType.TEXT_ARRAY),
            # BOOL, and ABSENT MEANS NOTHING -- not False-meaning-live and not
            # True-meaning-live by accident. This mirrors `_is_live_view()` in
            # agent_fleet/presentation_agent/capability_registry.py (ab0bcfd),
            # where a contract that never declared `recomputes` says NOTHING. The
            # two ends of that contract must keep the same honest default, so this
            # cites that author rather than re-deciding it here.
            wvc.config.Property(name="recomputes", data_type=wvc.config.DataType.BOOL),
            # ── THE COMMIT POINT, AS A FIELD ──────────────────────────────────
            # Written LAST, after the probe has confirmed BOTH stores. Its
            # presence is the row's own assertion that its registration
            # completed; its ABSENCE means the row is debris — a write that
            # landed and whose registration never finished.
            #
            # WHY IT EXISTS. The registrar writes two stores and the system's
            # invariant is conjunctive: /classify_predicate "only sees verbs
            # present in BOTH", which is what makes a half-write benignly
            # orphaned. graph_menu_source reads WEAVIATE ONLY, so without this a
            # row whose Neo4j edge is missing is served as a valid menu entry.
            # Observed 2026-08-21: a saga bug compensated ten good writes, the
            # Weaviate compensation addressed the wrong uuid and left the rows
            # standing, and those orphans would have been served as
            # cortex-ui-desktop's menu — the debris of a FAILURE read as a
            # registration.
            #
            # ONE FIELD, THREE CONSUMERS: the reader FILTERS on it, the
            # compensator SELECTS by it, a sweeper KEYS on it. Cheaper than a
            # Neo4j round trip inside every render decision, which would pay
            # latency forever to guard a state that exists only during failures.
            wvc.config.Property(name="registration_complete", data_type=wvc.config.DataType.BOOL),
        ],
    )
    logger.info(
        "Created Weaviate %s collection with IndexPropertyLength=true "
        "(registrar first-writer path).",
        _PREDICATE_COLLECTION,
    )


def upsert_weaviate_predicate_row(
    *,
    weaviate_client: Any,
    tool_kind: str = "Engine",
    frontend_id: str = "",
    archetype: str = "",
    frontend_version: str = "",
    expected_fields: "list[str] | None" = None,
    recomputes: "bool | None" = None,
    verb_iri: str,
    input_uri: str,
    output_uri: str,
    description: str,
    endpoint_url: str | None,
    owner_persona: str,
    domains: list[str],
    cost_class: str,
    requires_human_approval: bool,
    synonyms: list[str],
    anti_synonyms: list[str],
    tool_urn: str,
    registered_at: "str | None" = None,
    registration_complete: bool = False,
) -> str:
    """Upsert the Predicate row Engine O's hybrid search reads against.

    Written through the SDK's vectors writer (``write_with_payload``): one whole-object write,
    the vector embedded by the writer or reused when the text and model are unchanged. Returns
    the ``registered_at`` it stored, which :func:`mark_registration_complete` carries into the
    second write. ``registered_at`` and ``registration_complete`` are that second write's two
    arguments; a first write passes neither.

    Deterministic UUID over `(verb_iri, input_uri)` keeps re-syncs
    idempotent. Raises on any Weaviate exception — the saga MUST know
    if Weaviate didn't accept the write, because the conjunctive-read
    invariant is only safe if both stores agree.
    """
    verb_local = _get_verb_local_name(verb_iri)
    search_text = _build_search_text(
        verb_iri=verb_iri,
        verb_local=verb_local,
        synonyms=synonyms,
        description=description,
    )

    stamped = registered_at or datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
    # The text (`search_text`) and `domains` are the writer's own arguments, so they are not in
    # the payload: the writer stores each once, under the property Engine O reads.
    payload: dict = {
        "verb_iri": verb_iri,
        "verb_local": verb_local,
        "input_uri": input_uri,
        "output_uri": output_uri,
        "owner_persona": owner_persona,
        "cost_class": cost_class,
        "requires_human_approval": bool(requires_human_approval),
        "synonyms": tuple(synonyms),
        "anti_synonyms": tuple(anti_synonyms),
        "description": description,
        "tool_urn": tool_urn,
        # Species + frontend. A row with no tool_kind is an Engine row, which is
        # what every pre-existing row is; the read side defaults the same way.
        "tool_kind": tool_kind or "Engine",
        "frontend_id": frontend_id or "",
        "archetype": archetype or "",
        "frontend_version": frontend_version or "",
        # Write time, for the stale-row sweep — the registrar's own clock, the same one a
        # deploy's startedAt is compared against. Server-side timestamps would need a config
        # change on a collection that already exists, and the sweep must not depend on a
        # setting it cannot guarantee. The second (mark-complete) write carries the FIRST
        # write's value, so completing a registration does not make its row look newer.
        "registered_at": stamped,
        # What a presentation declares it reads (the submitted_fields contract).
        # Always written, empty when undeclared, so a re-registration that DROPS
        # the declaration clears the stored value instead of leaving a stale one.
        "expected_fields": tuple(expected_fields or []),
    }
    # A presentation has no endpoint, and its manifest may not carry one, so this is None for it.
    # The row then has no such property, as the edge already does. The writer refuses None.
    if endpoint_url is not None:
        payload["endpoint_url"] = endpoint_url
    # Whether a presentation RECOMPUTES its value. Written only when DECLARED: each write
    # replaces the whole row, so an omitted key is absent, and absent is the value that means
    # "not declared". Stamping False here would be the registrar answering a question the
    # presentation was never asked. This mirrors `_is_live_view()` in capability_registry.py
    # (ab0bcfd): "a contract that never declared the flag says NOTHING, and is not read as
    # live." The two ends of ADR-0042 Ruling 9 must keep the same default or the ruling means
    # different things at the writer and the reader.
    if recomputes is not None:
        payload["recomputes"] = bool(recomputes)
    # Present only on the second write. A first write leaves it absent, and absent is what a
    # reader treats as "not complete".
    if registration_complete:
        payload["registration_complete"] = True

    # Create the collection WITH the length index if absent, BEFORE the write — otherwise
    # Weaviate auto-schema creates it indexless and Engine O's domain-scope filter can never run
    # (see helper docstring). Collection creation stays the registrar's own (a listed exception).
    _ensure_predicate_collection(weaviate_client)

    # The writer embeds with embed_document() — Predicate rows are CORPUS, and the read-side
    # hybrid query uses embed_query; asymmetric prefixes are the contract (utils/embed.py). It
    # reuses the stored vector when the embed key (model + exact embedded text) is unchanged and
    # the row holds a vector, and then calls no embedder.
    #
    # vector_required=False: on embed gateway failure the row is still written WITHOUT a vector,
    # so the registration saga isn't blocked on the LLM stack being healthy. BM25 queries still
    # work; a backfill can populate vectors once the gateway is restored.
    writer = _predicate_writer(weaviate_client)
    result = writer.write_with_payload(
        registrar_initiator(),
        collection=_PREDICATE_COLLECTION,
        id=_predicate_row_id(verb_iri, input_uri, frontend_id, archetype, frontend_version),
        text=search_text,
        payload=payload,
        domains=list(domains),
        vector_required=False,
    )
    if result.outcome == "written_without_vector":
        print(f"[mesh_registrar v2] embed_document failed for Predicate row "
              f"{verb_iri}|{input_uri}; writing without vector "
              f"(BM25-only until backfill): {read_failure(result, 'LLM_BASE_URL')}")
    # Exceptions PROPAGATE (module docstring): the saga MUST know if Weaviate did not accept the
    # write, because the conjunctive-read invariant is only safe if both stores agree.
    _raise_unless_applied(
        "predicate row write", result, verb_iri=verb_iri, input_uri=input_uri,
    )
    # Ruled 2026-12-22: after a served-model swap, a registration that re-embedded rows says so
    # in one plain line, with the count. Counted by the writer from what it did; no store call.
    if writer.embeds_after_swap:
        logger.warning(
            "[mesh_registrar v2] the embedding endpoint now serves %s, not %s: "
            "re-embedded %d Predicate row(s) for %s|%s",
            writer.swapped_to, writer.swapped_from, writer.embeds_after_swap,
            verb_iri, input_uri,
        )
    # The status surface counts embeds a REGISTRATION skipped. The second write reuses the
    # first write's vector every time, by construction, and is not counted.
    if not registration_complete:
        _EMBED_REUSED["n"] += writer.embeds_reused
    return stamped


def _predicate_row_exists(weaviate_client: Any, row_id: str) -> bool:
    """Is the row there. A store that could not say RAISES: an unreachable store read as "absent"
    is the confident-empty answer `MeshResult` exists to prevent."""
    seen = _predicate_writer(weaviate_client).has(
        registrar_initiator(), collection=_PREDICATE_COLLECTION, id=row_id,
    )
    if seen.outcome == "empty":
        return False
    if seen.outcome != "answered":
        raise RegistrarStoreRefused(
            "predicate row check failed", outcome=seen.outcome, detail=seen.detail,
            context={"row_id": row_id},
        )
    return True


def mark_registration_complete(
    *,
    weaviate_client: Any,
    registered_at: str,
    verb_iri: str,
    input_uri: str,
    frontend_id: str = "",
    archetype: str = "",
    frontend_version: str = "",
    **row: Any,
) -> bool:
    """Stamp the row as COMPLETE. The saga's final act, after the probe.

    Called only once both stores have been confirmed by ``probe_both_stores``,
    so the field means exactly "this registration finished" and never "a write
    landed here". A row written but never marked is debris by definition, which
    is what lets a single-store reader stay honest without a second round trip.

    A SECOND FULL WRITE of the same row (ruled 2026-12-16), since the SDK writer replaces whole
    objects and has no partial update: ``row`` is every other argument the first
    :func:`upsert_weaviate_predicate_row` took, and ``registered_at`` is the value that first
    write returned. The text is unchanged, so the writer reuses the stored vector and calls no
    embedder; a row the first write stored WITHOUT a vector is embedded again here.

    Returns False when the row is absent — the caller has nothing to mark, which
    is itself a disagreement worth surfacing rather than swallowing.
    """
    if not (registered_at or "").strip():
        raise ValueError(
            "registered_at is empty: the second write carries the first write's value"
        )
    row_id = _predicate_row_id(verb_iri, input_uri, frontend_id, archetype, frontend_version)
    if not _predicate_row_exists(weaviate_client, row_id):
        return False
    upsert_weaviate_predicate_row(
        weaviate_client=weaviate_client,
        verb_iri=verb_iri,
        input_uri=input_uri,
        frontend_id=frontend_id,
        archetype=archetype,
        frontend_version=frontend_version,
        registered_at=registered_at,
        registration_complete=True,
        **row,
    )
    return True


def compensate_weaviate_predicate_row(
    *, weaviate_client: Any, verb_iri: str, input_uri: str,
    frontend_id: str = "", archetype: str = "",
    frontend_version: str = "",
) -> bool:
    """DELETE the Predicate row for this identity.

    Returns True if the row was deleted, False if it didn't exist (the
    saga is replaying a compensation that already ran). Idempotent.

    THE IDENTITY MUST MATCH THE WRITE'S. When the key gained its
    frontend/archetype parts for presentations, this call site kept the
    two-part form and silently addressed a DIFFERENT row — so a
    compensation would delete nothing while reporting success, leaving the
    half-written row it was supposed to remove. Both sides now take the id from
    :func:`_predicate_row_id`.
    """
    row_id = _predicate_row_id(verb_iri, input_uri, frontend_id, archetype, frontend_version)
    if not _predicate_row_exists(weaviate_client, row_id):
        return False
    _raise_unless_applied(
        "predicate row delete",
        _predicate_writer(weaviate_client).delete(
            registrar_initiator(), collection=_PREDICATE_COLLECTION, id=row_id,
        ),
        verb_iri=verb_iri, input_uri=input_uri,
    )
    return True


# ---------------------------------------------------------------------------
# Compensate-on-rescope sweep (Step 1 of the contamination-fix sequence)
# ---------------------------------------------------------------------------
#
# Background. The Weaviate Predicate collection's row UUID is
# ``uuid5(verb_iri, input_uri)``. When an engine *migrates* the
# ``input_uri`` it registers a verb against (e.g. the catalog-verb
# migration that moved ``analyzeDataset`` from
# ``mesh:DatasetAnalysisRequest`` to ``idp#Dataset``), the new
# registration mints a *new* UUID. The OLD row — same engine, same
# verb, prior input_uri — is left orphaned, because nothing in the
# registration path knew to delete it. After enough migrations the
# collection accretes rename-stale duplicates, and Weaviate's
# vector-similarity search can return the wrong one — which is how a
# verb resolved correctly but dispatched to the wrong endpoint.
#
# This sweep is the per-call compensate-on-rescope. Each registration
# now sweeps rows where:
#
#   * ``tool_urn`` equals the engine's CURRENT tool_urn (the
#     cross-engine isolation guarantee — the sweep cannot touch
#     another engine's records because the tool_urn would differ).
#   * ``verb_iri`` equals the verb being registered (so the sweep
#     touches only the verb under registration; an engine registering
#     N verbs runs N independent narrow sweeps).
#   * Canonicalized ``input_uri`` does NOT match the canonicalized
#     current input_uri (so the row being upserted survives the sweep).
#
# The compact-form vs full-IRI hazard is handled by canonicalizing
# both sides through ``_canonical_iri`` before comparison. A row
# stored as ``mesh:AgentTask`` is canonicalized to
# ``http://invincible-agent/mesh#AgentTask`` for the comparison, so a
# row in compact form still gets deleted when the current registration
# is in full form (and vice versa). Without canonicalization, the
# sweep would either fail to delete (under-delete) or delete its own
# current registration (over-delete — catastrophic).
#
# What the sweep deliberately does NOT catch:
#
#   * Rename-orphans where the tool_urn itself changed
#     (e.g. ``engine_a_analyze_dataset`` → ``engine_a_restate_analyst``).
#     A sweep keyed on the engine's CURRENT tool_urn can't see records
#     under the OLD tool_urn. That's the correct safety boundary — a
#     fuzzy "looks like one of my old names" match would risk deleting
#     records that aren't actually yours. Rename-orphans are caught
#     downstream by the substrate dedup guard (catches
#     ``(verb_iri, input_uri)`` collisions on the SAME canonical pair)
#     and the seed-collection drop+recreate (kills the historical
#     artifact permanently, since the writer that created it is
#     retired and the orphan never recurs).
#
# Failure shape:
#
#   * Sweep failure must NOT block the registration itself. The new
#     row was already upserted; failing the sweep would leave the
#     substrate in a coherent (though duplicated) state. Logged at
#     WARNING, the dedup guard catches the residual.

# Compact-prefix → full-IRI base, feeding `_canonical_iri` below, which folds BOTH SIDES of the
# dedup sweep's comparison. A namespace missing here is not inert: the sweep compares a compact
# row against a full one, they never match, and the duplicate this module exists to catch is not
# caught.
#
# THE INSTRUCTION UNDER THIS COMMENT WAS IGNORED FOUR TIMES, and could be, because nothing read
# it. `fin:`, `cost:`, `safety:` and `docs:` were each added to the registration and lookup
# tables and not to this one. The seal that exists to catch exactly that
# (tests/planning/test_lookup_prefixes_are_derived) named TWO tables in a hand-written constant
# and this is the third, so its green meant less than it read. The table set is now derived by
# AST, which is why this block is no longer somewhere a namespace can quietly not be.
#
# `pcn:` was in NO table at all while already being used on a live path.
_IRI_PREFIXES: dict[str, str] = {
    "mesh:": "http://invincible-agent/mesh#",
    "idp:": "http://invincible-agent/idp#",
    "fin:": "http://invincible-agent/fin#",
    "cost:": "http://invincible-agent/cost#",
    "docs:": "http://invincible-agent/docs#",
    # The two SUSTAINMENT namespaces: a different authority and path from their four neighbours
    # above (`internal/sustainment/...`, not `invincible-agent/...`), which is what makes adding
    # one by copying a neighbour the likely error rather than the safe move.
    "safety:": "http://internal/sustainment/safety#",
    "pcn:": "http://internal/sustainment/pcn#",
    # training_extension.ttl (2026-10-24): doc-tools' own namespace, NOT `internal/...`.
    "training:": "http://edgy-solutions.com/ontology/training#",
}


def _canonical_iri(iri: str) -> str:
    """Expand a compact-form CURIE to its full IRI.

    Idempotent on full IRIs — anything that doesn't start with a known
    compact prefix is returned unchanged, so this can be applied to
    both sides of a comparison without surprises. Falsy input maps to
    empty string so set-membership comparisons stay stable.
    """
    if not iri:
        return ""
    for prefix, expansion in _IRI_PREFIXES.items():
        if iri.startswith(prefix):
            return expansion + iri[len(prefix):]
    return iri


def sweep_stale_weaviate_predicate_rows(
    *,
    weaviate_client: Any,
    verb_iri: str,
    current_input_uri: str,
    tool_urn: str,
) -> list[dict]:
    """Compensate-on-rescope sweep for the engine's prior registrations of this verb.

    Deletes rows in the Predicate collection where:

      * ``tool_urn`` equals the engine's current ``tool_urn``, AND
      * ``verb_iri`` equals the verb being registered, AND
      * canonical(``input_uri``) does NOT equal canonical(``current_input_uri``).

    The first two clauses keep the sweep cross-engine-isolated and
    cross-verb-isolated; the third clause is what makes the sweep an
    *upsert* in effect — the row being upserted is preserved by
    matching the canonical input_uri, every other input_uri for this
    (engine, verb) pair is treated as a rename-stale orphan.

    Returns a list of ``{uuid, input_uri}`` dicts for the rows
    deleted, so the saga and tests can assert the surgical scope.
    Empty list = nothing to sweep, the steady-state condition after
    the first post-deploy boot.

    Raises only on Weaviate transport errors; the caller should log
    and continue rather than failing the registration. The new row
    was already upserted; the sweep is best-effort hygiene.
    """
    from weaviate.classes.query import Filter

    collection = weaviate_client.collections.get(_PREDICATE_COLLECTION)
    canonical_current = _canonical_iri(current_input_uri)

    candidates = collection.query.fetch_objects(
        filters=(
            Filter.by_property("tool_urn").equal(tool_urn)
            & Filter.by_property("verb_iri").equal(verb_iri)
        ),
        limit=100,
    )

    deleted: list[dict] = []
    for obj in candidates.objects:
        row_input_uri = (obj.properties or {}).get("input_uri") or ""
        if _canonical_iri(row_input_uri) == canonical_current:
            # Row matches the registration we just upserted — keep it.
            continue
        collection.data.delete_by_id(uuid=obj.uuid)
        deleted.append({"uuid": str(obj.uuid), "input_uri": row_input_uri})

    return deleted


def _registered_at_utc(value: Any) -> "datetime | None":
    """Normalise a ``registered_at`` to a tz-aware datetime, or None when undated.

    The weaviate v4 client hands a DATE property back as ``datetime`` (naive is
    taken as UTC); older paths hand back an ISO-8601 str (``Z`` suffix, fractional
    seconds). Empty, None or unparseable is undated.
    """
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
    else:
        return None
    return dt if dt.tzinfo is not None else dt.replace(tzinfo=timezone.utc)


def evict_undeployed_frontend_versions(
    *,
    weaviate_client: Any,
    frontend_id: str,
    keep_version: str,
    retention_s: float,
    now: "datetime | None" = None,
) -> list[dict]:
    """Delete the Presentation rows of versions this frontend no longer serves.

    Runs after a registration of ``keep_version`` has committed. A row of
    ``frontend_id`` is deleted when its ``frontend_version`` differs from
    ``keep_version`` AND it is either unversioned, undated, or registered more
    than ``retention_s`` ago. The retention window is what lets a stale tab keep
    its own menu for a while after a deploy; the unversioned/undated rows are
    legacy debris that no tab is asking for by version.

    When ``keep_version`` is empty the registration was itself unversioned, so
    there is no deployed version to compare against: unversioned rows are NEVER
    deleted then (they are the live ones), and only versioned rows past
    retention go.

    SCOPE: only ``tool_kind == "Presentation"`` rows of exactly this
    ``frontend_id``. Another frontend and every verb row are untouched.

    NEO4J IS DELIBERATELY NOT TOUCHED. A presentation's edge is keyed
    ``(subject=input_uri, verb, object=output_uri, key=tool_urn)`` and the
    tool_urn is built from the manifest name, which carries no version. All
    versions of a frontend therefore share ONE edge; deleting it for an evicted
    version would remove the live version's half of the conjunctive-read pair.

    ``registered_at`` arrives as a ``datetime`` from the weaviate client and as a
    str from older paths; both are normalised to tz-aware datetimes (naive =
    UTC) before comparing. An unparseable value counts as undated.

    Returns ``[{uuid, frontend_version, archetype, input_uri}]`` for what it deleted.
    """
    from weaviate.classes.query import Filter

    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    cutoff = now - timedelta(seconds=retention_s)
    keep_version = keep_version or ""

    collection = weaviate_client.collections.get(_PREDICATE_COLLECTION)
    candidates = collection.query.fetch_objects(
        filters=(
            Filter.by_property("tool_kind").equal("Presentation")
            & Filter.by_property("frontend_id").equal(frontend_id)
        ),
        limit=1000,
    )

    deleted: list[dict] = []
    for obj in candidates.objects:
        props = obj.properties or {}
        ver = props.get("frontend_version") or ""
        if ver == keep_version:
            continue
        reg_at = _registered_at_utc(props.get("registered_at"))
        # keep_version "" never reaches here with ver "" (equal, kept above), so an
        # unversioned row survives an unversioned registration without a clause of its own.
        if ver and reg_at and reg_at >= cutoff:
            continue
        collection.data.delete_by_id(uuid=obj.uuid)
        deleted.append({
            "uuid": str(obj.uuid),
            "frontend_version": ver,
            "archetype": props.get("archetype") or "",
            "input_uri": props.get("input_uri") or "",
        })
    return deleted


# ---------------------------------------------------------------------------
# Read-back probe — the gateway's own postcondition test
# ---------------------------------------------------------------------------

#: What the Neo4j half reads back off the edge it wrote, and reports in the saga's `probe`. Every
#: name is always a key of the report: a field the edge does not carry reads `None`, as the probe's
#: own Cypher used to return it, though `edge_payloads` leaves it out of the payload.
_PROBE_EDGE_FIELDS = ("endpoint_url", "provider", "timeout_s")


def probe_both_stores(
    *,
    driver: Any,
    weaviate_client: Any,
    verb_iri: str,
    input_uri: str,
    output_uri: str,
    tool_urn: str,
    frontend_id: str = "",
    archetype: str = "",
    frontend_version: str = "",
) -> dict:
    """Read both stores back and assert the registration is observable.

    Returns a small dict with what each store reported. Raises if either
    store is missing the row — that's the "saga claims success but the
    substrate disagrees" failure mode the read-back probe exists to
    catch BEFORE returning 200 to the caller.

    THE NEO4J HALF READS THROUGH THE WRITER THAT WROTE THE EDGE: `edge_payloads` on the
    predicate-edge family, under the edge's whole identity `(subject, verb, object, key)`, as the
    registrar's delegate (`registrar_initiator`), as the Weaviate half reads. It matches the
    relationship type the write creates and the compensation deletes. A read that could not be
    asked (`unreachable`, `failed`) RAISES, as the driver's own exception used to, and the saga's
    step retries it; only `empty` is "the read-back disagrees".
    """
    # Neo4j side
    who = registrar_initiator()
    scope = EdgeIdentityFilter(subject=input_uri, verb=verb_iri, object=output_uri, key=tool_urn)
    with _reading_back("graph"):
        read = _writer(driver, PREDICATE_EDGE_FAMILY).edge_payloads(
            who, identity_filter=scope, fields=list(_PROBE_EDGE_FIELDS),
        )
        if read.outcome not in ("answered", "empty"):
            raise RegistrarStoreRefused(
                "probe_both_stores(neo4j read-back)", outcome=read.outcome, detail=read.detail,
                context={"verb_iri": verb_iri, "tool_urn": tool_urn},
            )
    rows = list(read.rows) if read.outcome == "answered" else []
    if not rows:
        raise RegistrationNotReadBack(
            f"probe_both_stores: Neo4j has no edge for "
            f"({input_uri})-[{verb_iri} tool_urn={tool_urn}]->({output_uri}). "
            f"The merge claimed success but the read-back disagrees — saga "
            f"will compensate.",
            store="graph",
        )

    # Weaviate side.
    # SAME IDENTITY AS THE WRITE. This read-back is the saga's proof that the
    # upsert landed; addressing a different uuid than the writer used makes it
    # report "the upsert claimed success but the read-back disagrees" for a row
    # that is sitting there perfectly — and the saga then COMPENSATES a good
    # write and returns 503. Observed 2026-08-21 the moment presentation rows
    # gained a per-frontend key and this call site did not.
    deterministic_uuid = _deterministic_predicate_uuid(
        verb_iri, input_uri, frontend_id or "", archetype or "",
        frontend_version or "",
    )
    # Read through the writer's `has`: the row's existing key is the id (`_predicate_row_id`).
    with _reading_back("vector"):
        there = _predicate_row_exists(weaviate_client, str(deterministic_uuid))
    if not there:
        raise RegistrationNotReadBack(
            f"probe_both_stores: Weaviate has no Predicate row for "
            f"verb_iri={verb_iri!r} input_uri={input_uri!r} "
            f"(uuid={deterministic_uuid}). The upsert claimed success "
            f"but the read-back disagrees — saga will compensate.",
            store="vector",
        )

    payload = rows[0]["payload"]
    return {
        "neo4j": {f: payload.get(f) for f in _PROBE_EDGE_FIELDS},
        "weaviate_uuid": str(deterministic_uuid),
    }
