"""Conformance for this fleet's two ``iagent_mesh`` writers (SDK v0.9.5), plus what it cannot reach.

Run: uv run --frozen pytest tests/test_mesh_writers_conform.py -v
Live: IAGENT_WRITER_SCRATCH=1 with NEO4J_URI/NEO4J_USERNAME/NEO4J_PASSWORD and/or
      WEAVIATE_HTTP_HOST/WEAVIATE_GRPC_HOST set — writes ONLY a uniquely named scratch Neo4j label
      and scratch Weaviate collections, and tears them down.

## WHAT IS SEALED OFFLINE AND WHAT ONLY THE LIVE ARMS CAN SEAL

``check_writer_offline`` proves the gate every writer shares (a bare service RAISES, a person and
a delegate are admitted, every write returns a ``MeshWriteResult``). The arms after it drive
hand-written doubles, which prove the writer's LOGIC — refuse-not-strip, the failure split, that
no request field reaches the query text — and say nothing about whether the call the writer makes
is one the store ACCEPTS. ``apoc.merge.relationship`` is checked for its arguments, never for
existing; ``collections.create(**named_vector_config(), ...)`` for its shape, never for whether
weaviate-client takes those keywords together.

That is the live half's job. ``check_graph_writer_contract``, ``..._has_edges_contract`` and
``..._key_only_delete_contract`` need a store that actually keys edges, so they run ONLY live, and
they run against the registrar's own predicate-family configuration with one thing changed: the
node label, which is a scratch label nothing else reads.

## THE READ SIDE OF THE GRAPH ARM IS DERIVED FROM ``Neo4jGraph.edge()``, WITH TWO SUBSTITUTIONS

The SDK arm reads back through ``MeshGraph.edge()``. The fleet's ``edge()`` cannot serve it
unmodified, for two reasons that are each a finding rather than a fixture choice:

* it is hard-wired to ``OntologyClass``, and a scratch run may not touch the production label;
* it ends ``LIMIT 1`` — it RESOLVES the cheapest edge rather than enumerating them — so the SDK's
  "one verb, two keys, two edges" read can never return 2 rows through it, whatever the writer did.

So the live arm takes ``edge()``'s own query text and substitutes exactly those two things, each
anchor-counted, so a change to the reader breaks this arm loudly instead of drifting from it. The
``LIMIT 1`` mismatch between the SDK arm and the fleet reader is routed to ca.
"""

from __future__ import annotations

import datetime
import hashlib
import importlib
import inspect
import os
import re
import types
import uuid
from pathlib import Path
from typing import Any, Optional, Sequence

import pytest
from iagent_mesh.conformance import (
    ConformanceFailure,
    assert_fixture_discriminates,
    check_graph_writer_contract,
    check_graph_writer_edge_payloads_contract,
    check_graph_writer_has_edges_contract,
    check_graph_writer_key_only_delete_contract,
    check_graph_writer_write_node_contract,
    check_vectors_writer_contract,
    check_vectors_writer_delete_contract,
    check_vectors_writer_embed_reuse_contract,
    check_vectors_writer_has_contract,
    check_vectors_writer_key_contract,
    check_vectors_writer_payload_contract,
    check_writer_marker,
    check_writer_offline,
)
from iagent_mesh.interfaces import (
    MESH_COLLECTION_META,
    EdgeIdentity,
    EdgeIdentityFilter,
    Initiator,
    ServiceIdentityRefused,
)
from iagent_mesh.results import MeshResult

from agent_fleet.utils.mesh_writers.neo4j_graph import ENDPOINT_ABSENT, Neo4jGraphWriter
from agent_fleet.utils.mesh_writers.weaviate_vectors import (
    FleetEmbedder,
    WeaviateVectorsWriter,
    _row_uuid,  # the writer's OWN id derivation: a test that recomputes it can diverge
)
from agent_fleet.utils.weaviate_utils import VECTOR_SPACE, named_vector_config

_PERSON = Initiator(subject="test-person", kind="person")
_SERVICE = Initiator(subject="test-service", kind="service")
_DELEGATE = Initiator(subject="test-delegate", kind="delegate", on_behalf_of="test-person")

#: The dimension the stub embedder serves. NOT 768: the production constant would make every
#: dimension assertion below pass whether the writer consults its embedder or its own module
#: constant, which is the precise defect `identity()` exists to prevent. A value nothing else in the
#: tree declares can only have come from the injected embedder.
_STUB_DIM = 11


class _StubEmbedder:
    """An ``Embedder`` that never leaves the process."""

    def __init__(self, *, fail: bool = False, model: str = "stub-embed-model") -> None:
        self.fail = fail
        self.model = model
        self.embedded: list[str] = []
        #: COUNTED SEPARATELY FROM `embedded`, and that separation is the point. A counter on
        #: `embed()` alone cannot see an `identity()` call — and `identity()` is not free: on the
        #: real `FleetEmbedder` it is a live request to the embed endpoint. An arm that proves
        #: "relocate does not embed" while relocate calls `identity()` every time is an arm that
        #: measures the cheaper half of the claim.
        self.identity_calls = 0

    def embed(self, text: str) -> Sequence[float]:
        self.embedded.append(text)
        if self.fail:
            raise RuntimeError("stub embedder refuses")
        return [0.5] * _STUB_DIM

    def identity(self) -> tuple[str, Optional[str], int]:
        self.identity_calls += 1
        return (self.model, None, _STUB_DIM)

    def embed_key(self, text: str) -> str:
        """Local arithmetic, not a call: it is NOT counted in `touches`, and it covers the model,
        so two stubs with two models give two keys for one text."""
        return hashlib.sha256(f"{self.model}\n{text}".encode()).hexdigest()

    def touches(self) -> tuple[int, int]:
        """Every way this embedder can be reached, as one comparable pair."""
        return (len(self.embedded), self.identity_calls)


class _KeylessEmbedder(_StubEmbedder):
    """An embedder that offers no embed key: the Protocol's two methods and nothing else."""

    embed_key = None  # type: ignore[assignment]


# ── the weaviate double ─────────────────────────────────────────────────────────────────────────

class _StubData:
    def __init__(self, collection: "_StubCollection") -> None:
        self._c = collection

    def exists(self, uuid: Any) -> bool:  # noqa: A002 — the client's own keyword
        return uuid in self._c.rows

    def insert(self, *, uuid: Any, properties: dict, vector: Any = None) -> None:  # noqa: A002
        self._c.calls.append(("insert", uuid, properties, vector))
        self._c.rows[uuid] = (properties, vector)

    def replace(self, *, uuid: Any, properties: dict, vector: Any = None) -> None:  # noqa: A002
        self._c.calls.append(("replace", uuid, properties, vector))
        self._c.rows[uuid] = (properties, vector)

    def update(self, *, uuid: Any, properties: dict = None, vector: Any = None) -> None:  # noqa: A002
        self._c.calls.append(("update", uuid, properties, vector))
        # A MERGE, as the real client's update is: properties not named keep their values. (This
        # double replaced them until the writer's relocate began naming one property.)
        existing = self._c.rows.get(uuid, ({}, None))
        self._c.rows[uuid] = ({**existing[0], **(properties or {})}, vector)

    def delete_by_id(self, uuid: Any) -> bool:  # noqa: A002
        self._c.calls.append(("delete", uuid, None, None))
        return self._c.rows.pop(uuid, None) is not None


class _StubCollection:
    def __init__(self, name: str, create_kwargs: dict) -> None:
        self.name = name
        self.create_kwargs = create_kwargs
        self.rows: dict[Any, tuple[dict, Any]] = {}
        self.calls: list[tuple] = []

    @property
    def data(self) -> _StubData:
        return _StubData(self)

    @property
    def query(self) -> _StubQuery:
        return _StubQuery(self)


class _StubQuery:
    def __init__(self, collection: _StubCollection) -> None:
        self._c = collection

    def fetch_object_by_id(self, uuid: Any, include_vector: bool = False) -> Any:
        row = self._c.rows.get(uuid)
        if row is None:
            return None
        properties, vector = row
        return types.SimpleNamespace(
            uuid=uuid, properties=dict(properties),
            vector=dict(vector or {}) if include_vector else {})


class _StubCollections:
    def __init__(self) -> None:
        self.by_name: dict[str, _StubCollection] = {}

    def exists(self, name: str) -> bool:
        return name in self.by_name

    def create(self, *, name: str, **kwargs: Any) -> _StubCollection:
        self.by_name[name] = _StubCollection(name, kwargs)
        return self.by_name[name]

    def get(self, name: str) -> _StubCollection:
        # NO AUTO-CREATE. The real client's `get` on a missing collection followed by `insert` is
        # auto-schema — the very hazard `_ensure_collection` exists to prevent — so a double that
        # quietly created one would make a writer that skipped the create look identical to one
        # that did it properly.
        if name not in self.by_name:
            raise KeyError(f"no collection {name!r}: the writer inserted without creating it")
        return self.by_name[name]


class _StubClient:
    def __init__(self) -> None:
        self.collections = _StubCollections()


class _ExplodingCollections(_StubCollections):
    """Every route into the store raises, to exercise the failure classification."""

    def __init__(self, exc: BaseException) -> None:
        super().__init__()
        self._exc = exc

    def exists(self, name: str) -> bool:
        raise self._exc


# ── the neo4j double ────────────────────────────────────────────────────────────────────────────

class _StubResult:
    def __init__(self, rows: list) -> None:
        self._rows = rows

    def single(self) -> Any:
        return self._rows[0] if self._rows else None

    def __iter__(self):
        return iter(self._rows)


class _StubSession:
    def __init__(self, driver: "_StubDriver") -> None:
        self._d = driver

    def __enter__(self) -> "_StubSession":
        return self

    def __exit__(self, *exc: Any) -> bool:
        return False

    def run(self, cypher: str, **params: Any) -> _StubResult:
        self._d.queries.append((cypher, params))
        if self._d.raises is not None:
            raise self._d.raises
        return _StubResult(list(self._d.rows))


class _StubDriver:
    def __init__(self, *, rows: Optional[list] = None, raises: BaseException = None) -> None:
        self.rows = [{"n": 1}] if rows is None else rows
        self.raises = raises
        self.queries: list[tuple[str, dict]] = []

    def session(self) -> _StubSession:
        return _StubSession(self)


#: THE REAL EXCEPTION, IMPORTED. A hand-written `class _ServiceUnavailable(Exception)` has the
#: `__name__` `_ServiceUnavailable`, so the writer's name-match never fires on it — the first draft
#: of this file did exactly that. Only the driver's own class can catch a rename in neo4j.
from neo4j.exceptions import ServiceUnavailable as _ServiceUnavailable  # noqa: E402


def _local(verb: str) -> str:
    return verb.split(":", 1)[-1]


#: A generic family for the offline arms: a type DERIVED from the verb, as the predicate family's
#: is, because that is the case where the type is computed from request data.
_FAMILY = dict(node_label="OntologyClass", node_key="uri", relationship_type=_local,
               verb_property="iri", key_property="_tool_urn")

_IDENTITY = EdgeIdentity(subject="urn:a", verb="mesh:relatesTo", object="urn:b", key="urn:tool:1")


def _graph(driver: Any = None, **over: Any) -> Neo4jGraphWriter:
    return Neo4jGraphWriter(driver=_StubDriver() if driver is None else driver,
                            **{**_FAMILY, **over})


# ── the shared offline conformance, both writers ─────────────────────────────────────────────────

def test_graph_writer_offline_conformance():
    writer = _graph()
    check_writer_offline(
        writer,
        operations=[
            ("write_edge", lambda i: writer.write_edge(i, identity=_IDENTITY)),
            ("delete_edges", lambda i: writer.delete_edges(
                i, identity_filter=EdgeIdentityFilter(key="urn:tool:1"))),
            ("write_node", lambda i: writer.write_node(i, label="OntologyClass", id="urn:a",
                                                        payload={"kind": "pdf"})),
        ],
    )


def test_has_edges_keeps_the_same_gate_and_answers_a_MeshResult():
    """`has_edges` returns a `MeshResult`, so `check_writer_offline` (which demands a
    `MeshWriteResult`) cannot carry it; its three-way gate is asserted here instead."""
    driver = _StubDriver(rows=[])
    writer = _graph(driver)
    f = EdgeIdentityFilter(key="urn:tool:1")
    with pytest.raises(ServiceIdentityRefused):
        writer.has_edges(_SERVICE, identity_filter=f)
    assert driver.queries == [], "a refused identity reached the store"
    assert isinstance(writer.has_edges(_DELEGATE, identity_filter=f), MeshResult)
    assert isinstance(writer.has_edges(_PERSON, identity_filter=f), MeshResult)


def test_vectors_writer_offline_conformance():
    client = _StubClient()
    writer = WeaviateVectorsWriter(client=client, embedder=_StubEmbedder())
    check_writer_offline(
        writer,
        operations=[
            ("write", lambda i: writer.write(i, collection="Scratch", id="row-1", text="hello")),
            ("relocate", lambda i: writer.relocate(
                i, collection="Scratch", id="row-1", vector=[0.5] * _STUB_DIM)),
            ("delete", lambda i: writer.delete(i, collection="Scratch", id="row-1")),
        ],
    )


def test_the_marker_this_writer_stamps_is_readable_by_the_contracts_own_reader():
    """``check_writer_marker`` round-trips the marker through the SDK's reader.

    The arguments are DERIVED from the writer and its embedder rather than typed: a hand-written
    ``model="stub-embed-model"`` here would pass while the writer stamped something else entirely.
    """
    embedder = _StubEmbedder()
    writer = WeaviateVectorsWriter(client=_StubClient(), embedder=embedder)
    model, version, dimension = embedder.identity()
    check_writer_marker(
        collection="Scratch",
        model=model,
        dimension=dimension,
        written_by=writer._written_by,  # noqa: SLF001 — the value under test is the one it stamps
        collection_created_unix_ms=1_759_000_000_000,
        version=version,
    )


# ── the vector space, at the create and at every write ──────────────────────────────────────────

def test_the_create_declares_the_named_space_and_the_write_addresses_it():
    client = _StubClient()
    writer = WeaviateVectorsWriter(client=client, embedder=_StubEmbedder())
    assert writer.write(_PERSON, collection="Scratch", id="row-1", text="hello").outcome == "written"

    created = client.collections.by_name["Scratch"].create_kwargs
    # The helper returns `vector_config` on the current client and `vectorizer_config` on the older
    # one; asserting the KEY would pin this test to a client version the fleet does not pin. What
    # matters is that a declaration was made at the create at all.
    assert {"vector_config", "vectorizer_config"} & set(created), (
        f"the create declared no vector configuration: {sorted(created)}"
    )

    _op, _uuid, _props, vector = client.collections.by_name["Scratch"].calls[0]
    assert vector == {VECTOR_SPACE: [0.5] * _STUB_DIM}, (
        f"the write did not address the space by name: {vector!r}. A positional list lands in the "
        f"legacy slot, which reads back as vectorised and which no search can target."
    )


def test_the_replace_path_addresses_the_space_too():
    """INSERT RUNS ONCE ON A COLD STORE; REPLACE RUNS ON EVERY RE-WRITE.

    Its own arm because it is the one that would have been missed — a fix applied only to insert
    works until the first re-ingest and then stops, and the symptom comes back looking like a
    regression somewhere else.
    """
    client = _StubClient()
    writer = WeaviateVectorsWriter(client=client, embedder=_StubEmbedder())
    writer.write(_PERSON, collection="Scratch", id="row-1", text="first")
    writer.write(_PERSON, collection="Scratch", id="row-1", text="second")

    ops = [c[0] for c in client.collections.by_name["Scratch"].calls]
    assert ops == ["insert", "replace"], f"expected one insert then one replace, got {ops}"
    assert client.collections.by_name["Scratch"].calls[1][3] == {VECTOR_SPACE: [0.5] * _STUB_DIM}


def test_the_same_logical_id_is_one_row_not_two():
    client = _StubClient()
    writer = WeaviateVectorsWriter(client=client, embedder=_StubEmbedder())
    writer.write(_PERSON, collection="Scratch", id="row-1", text="first")
    writer.write(_PERSON, collection="Scratch", id="row-1", text="second")
    rows = {k for k in client.collections.by_name["Scratch"].rows}
    assert len(rows) == 1, f"a caller-supplied id produced {len(rows)} rows"


# ── the marker's home ───────────────────────────────────────────────────────────────────────────

def test_the_marker_goes_in_its_own_collection_not_the_one_it_describes():
    """AND THE SEARCHED COLLECTION MUST NOT CONTAIN IT.

    Two failures in one shape, and the second is the one that would have shipped: a marker row
    inside a searched collection sits in the same BM25 and vector index as the content, so hybrid
    search can return the metadata as an answer chunk.
    """
    client = _StubClient()
    writer = WeaviateVectorsWriter(client=client, embedder=_StubEmbedder())
    writer.write(_PERSON, collection="Scratch", id="row-1", text="hello")

    assert MESH_COLLECTION_META in client.collections.by_name, (
        f"no {MESH_COLLECTION_META} collection was created, so the marker is nowhere the "
        f"contract's reader looks"
    )
    meta_rows = list(client.collections.by_name[MESH_COLLECTION_META].rows.values())
    assert len(meta_rows) == 1
    marker = meta_rows[0][0]
    assert marker["collection"] == "Scratch"
    assert marker["model"] == _StubEmbedder().model
    assert marker["dimension"] == _STUB_DIM, (
        "the stamped dimension did not come from the injected embedder — a writer stamping its own "
        "module constant agrees with a reader comparing its own module constant while both "
        "disagree with the vectors on disk"
    )
    assert "version" not in marker, (
        'an unversioned model must OMIT version, not store "None" — the reader would read that '
        "literal back as a real version and refuse a collection that is fine"
    )

    assert len(client.collections.by_name["Scratch"].rows) == 1, (
        "the described collection holds more than the one content row — a marker written in here "
        "is a search result"
    )


def test_the_marker_is_stamped_once_and_not_on_every_write():
    client = _StubClient()
    writer = WeaviateVectorsWriter(client=client, embedder=_StubEmbedder())
    for n in range(3):
        writer.write(_PERSON, collection="Scratch", id=f"row-{n}", text="hello")
    meta_calls = client.collections.by_name[MESH_COLLECTION_META].calls
    assert len(meta_calls) == 1, (
        f"the marker was written {len(meta_calls)} times — it is stamped in the same act that "
        f"CREATES the collection, not on every row"
    )


# ── refuse, do not strip ────────────────────────────────────────────────────────────────────────

def test_an_embed_failure_with_no_waiver_is_refused_and_writes_nothing():
    client = _StubClient()
    writer = WeaviateVectorsWriter(client=client, embedder=_StubEmbedder(fail=True))
    result = writer.write(_PERSON, collection="Scratch", id="row-1", text="hello")
    assert result.outcome == "refused", result
    assert "vector_required" in result.detail
    assert "Scratch" not in client.collections.by_name, (
        "REFUSED must mean nothing was touched: the collection was created before the embed was "
        "attempted, so a refusal left a side effect behind"
    )


def test_the_waiver_is_a_named_state_and_says_a_re_embed_is_needed():
    client = _StubClient()
    writer = WeaviateVectorsWriter(client=client, embedder=_StubEmbedder(fail=True))
    result = writer.write(
        _PERSON, collection="Scratch", id="row-1", text="hello", vector_required=False)
    assert result.outcome == "written_without_vector", result
    # A vectorless row cannot be repaired by `relocate` — there is no vector to move — so the
    # detail must send the operator to a re-embed. This is the one state the backfill cannot fix,
    # and a detail that said "relocate" would send them to the tool that cannot work.
    assert "re-embed" in result.detail.lower()
    _op, _uuid, _props, vector = client.collections.by_name["Scratch"].calls[0]
    assert vector is None, f"the waived write still passed a vector: {vector!r}"


def test_the_two_outcomes_are_distinguishable():
    """The fixture must tell the states apart, or every arm above is comparing a thing to itself."""
    client = _StubClient()
    ok = WeaviateVectorsWriter(client=client, embedder=_StubEmbedder()).write(
        _PERSON, collection="A", id="r", text="t")
    waived = WeaviateVectorsWriter(client=client, embedder=_StubEmbedder(fail=True)).write(
        _PERSON, collection="B", id="r", text="t", vector_required=False)
    assert_fixture_discriminates("write outcomes", ok, waived, describe=lambda r: r.outcome)


# ── relocate: the one door for a supplied vector ────────────────────────────────────────────────

def test_relocate_refuses_a_vector_of_the_wrong_dimension():
    client = _StubClient()
    writer = WeaviateVectorsWriter(client=client, embedder=_StubEmbedder())
    writer.write(_PERSON, collection="Scratch", id="row-1", text="hello")
    result = writer.relocate(_PERSON, collection="Scratch", id="row-1", vector=[0.1] * (_STUB_DIM + 1))
    assert result.outcome == "refused", result
    assert str(_STUB_DIM) in result.detail


def test_relocate_on_a_missing_row_is_failed_not_written():
    client = _StubClient()
    writer = WeaviateVectorsWriter(client=client, embedder=_StubEmbedder())
    writer.write(_PERSON, collection="Scratch", id="row-1", text="hello")
    result = writer.relocate(
        _PERSON, collection="Scratch", id="absent", vector=[0.1] * _STUB_DIM)
    assert result.outcome == "failed", result


def test_relocate_addresses_the_space_by_name():
    client = _StubClient()
    writer = WeaviateVectorsWriter(client=client, embedder=_StubEmbedder())
    writer.write(_PERSON, collection="Scratch", id="row-1", text="hello")
    moved = [0.9] * _STUB_DIM
    assert writer.relocate(
        _PERSON, collection="Scratch", id="row-1", vector=moved).outcome == "written"
    op, _uuid, _props, vector = client.collections.by_name["Scratch"].calls[-1]
    assert op == "update"
    assert vector == {VECTOR_SPACE: moved}


def test_relocate_after_a_write_touches_the_embedder_zero_times():
    """A relocate takes a PRECOMPUTED vector, so it has no business reaching the embed endpoint.

    The first draft called ``identity()`` on every relocate for the dimension to check against,
    which on ``FleetEmbedder`` is a live request: a relocate would then FAIL while the embed
    endpoint was down, reporting ``unreachable`` about a service it did not need, and would spend a
    round trip per call on a number that does not move. The writer now uses the dimension it
    OBSERVED when it last stored a vector.

    Asserted on ``touches()``, both channels, because the interesting call was never ``embed()``.
    """
    client = _StubClient()
    embedder = _StubEmbedder()
    writer = WeaviateVectorsWriter(client=client, embedder=embedder)
    writer.write(_PERSON, collection="Scratch", id="row-1", text="hello")

    before = embedder.touches()
    assert writer.relocate(
        _PERSON, collection="Scratch", id="row-1", vector=[0.9] * _STUB_DIM).outcome == "written"
    assert embedder.touches() == before, (
        f"relocate reached the embedder: (embed, identity) went {before} -> {embedder.touches()}"
    )


def test_the_observed_dimension_still_refuses_a_mismatch_without_asking_the_embedder():
    """The guard must survive being made cheaper — the memo REPLACES the probe, it does not
    replace the check. A relocate at the wrong dimension is still refused, and still without a
    call, so the saving cannot have come from skipping the comparison."""
    client = _StubClient()
    embedder = _StubEmbedder()
    writer = WeaviateVectorsWriter(client=client, embedder=embedder)
    writer.write(_PERSON, collection="Scratch", id="row-1", text="hello")

    before = embedder.touches()
    result = writer.relocate(
        _PERSON, collection="Scratch", id="row-1", vector=[0.1] * (_STUB_DIM + 1))
    assert result.outcome == "refused", result
    assert str(_STUB_DIM) in result.detail
    assert embedder.touches() == before


def test_a_relocate_before_any_write_falls_back_to_the_probe_rather_than_guessing():
    """The fallback path is REACHABLE and is not a constant.

    Nothing has been stored, so no dimension has been observed. The writer must ask rather than
    assume a number — a dimension invented in this module would be the fleet's next locally
    invented default — and the arm proves the ask happens by counting it.
    """
    client = _StubClient()
    embedder = _StubEmbedder()
    writer = WeaviateVectorsWriter(client=client, embedder=embedder)
    # `**named_vector_config()` ON A DOUBLE, WHERE IT CHANGES NO BEHAVIOUR, FOR TWO REASONS.
    #
    # (1) THE SEAL THIS COMMIT'S SIBLING WIDENED CAUGHT THIS LINE, and it was right to. That arm
    # (`tests/routing/test_a_vector_is_written_where_the_search_looks.py`) sweeps every
    # `collections.create` in the tree and refuses any that declares no vector configuration,
    # deliberately WITHOUT an exemption list — because an allow-list's population is every name that
    # could be added to it, and "it's only a test double" is exactly the excuse that would retire it.
    # A static walk cannot tell a real client from a stub, and the field that would discriminate is
    # the one nobody would keep accurate. So the call conforms instead of the seal excusing it.
    #
    # (2) INDEPENDENTLY, A DOUBLE FED A CALL PRODUCTION NEVER MAKES IS A WEAKER DOUBLE. The writer's
    # own creates pass `**named_vector_config()` (weaviate_vectors.py:391, :424). A stub exercised
    # with a bare create is being asked to accept a shape the real client is never handed, which is
    # how a double comes to prove the writer against a store that would have refused it.
    client.collections.create(name="Scratch", **named_vector_config())
    client.collections.by_name["Scratch"].rows[_row_uuid("Scratch", "row-1")] = ({}, None)

    assert embedder.touches() == (0, 0)
    result = writer.relocate(
        _PERSON, collection="Scratch", id="row-1", vector=[0.1] * (_STUB_DIM + 1))
    assert result.outcome == "refused", result
    assert embedder.identity_calls == 1, "the dimension was not asked for — was it assumed?"
    assert embedder.embedded == [], "a relocate embedded something"


# ── the SDK's own vectors arms, against the double ──────────────────────────────────────────────

def _vectors_pair(client: Any, **kw: Any):
    good = _StubEmbedder()
    writer = WeaviateVectorsWriter(client=client, embedder=good, **kw)
    failing = WeaviateVectorsWriter(client=client, embedder=_StubEmbedder(fail=True), **kw)
    return writer, failing, good


def _run_vectors_contracts(client: Any, collection: str, contains: Any, **kw: Any) -> None:
    """The SDK's write/relocate and delete arms. Shared by the offline and the live run, so the
    two differ in the client alone."""
    writer, failing, good = _vectors_pair(client, **kw)
    assert writer.write(_PERSON, collection=collection, id="row-1", text="hello").outcome == "written"
    check_vectors_writer_contract(
        call_write_with_failing_embedder=lambda: failing.write(
            _PERSON, collection=collection, id="row-f", text="t"),
        call_write_with_failing_embedder_opted_out=lambda: failing.write(
            _PERSON, collection=collection, id="row-g", text="t", vector_required=False),
        call_relocate_matching_dimension=lambda: writer.relocate(
            _PERSON, collection=collection, id="row-1", vector=[0.25] * _STUB_DIM),
        call_relocate_wrong_dimension=lambda: writer.relocate(
            _PERSON, collection=collection, id="row-1", vector=[0.25] * (_STUB_DIM + 1)),
        # BOTH ways the embedder can be reached, not only `embed()` — see `_StubEmbedder.touches`.
        embed_call_count=lambda: sum(good.touches()),
    )
    check_vectors_writer_delete_contract(
        call_write=lambda: writer.write(_PERSON, collection=collection, id="row-d", text="bye"),
        call_delete_written=lambda: writer.delete(_PERSON, collection=collection, id="row-d"),
        call_delete_never_written=lambda: writer.delete(
            _PERSON, collection=collection, id="never-written"),
        contains_after_delete=lambda: contains(collection, "row-d"),
    )


def test_the_sdk_vectors_contracts_hold_against_the_double():
    client = _StubClient()
    _run_vectors_contracts(
        client, "Scratch",
        lambda c, i: _row_uuid(c, i) in client.collections.by_name[c].rows)


# ── SDK v0.9.33: payload, key, has and embed reuse, against the double ─────────────────────────

#: What the writer sets itself in a collection whose text property is the default. Read from the
#: writer, so a property it starts stamping is excluded here without this file being told.
def _own_keys(writer: WeaviateVectorsWriter, collection: str) -> frozenset:
    return writer._reserved(collection)


def _row(client: _StubClient, collection: str, id: str) -> tuple | None:
    held = client.collections.by_name.get(collection)
    return None if held is None else held.rows.get(_row_uuid(collection, id))


def _stored_vector(client: _StubClient, collection: str, id: str) -> Sequence[float] | None:
    row = _row(client, collection, id)
    if row is None or not row[1]:
        return None
    return row[1].get(VECTOR_SPACE)


def test_the_sdk_payload_contract_holds_against_the_double():
    client = _StubClient()
    writer, failing, _good = _vectors_pair(client)

    def stored_payload(collection: str, id: str) -> dict | None:
        row = _row(client, collection, id)
        if row is None:
            return None
        own = _own_keys(writer, collection)
        return {k: v for k, v in row[0].items() if k not in own}

    check_vectors_writer_payload_contract(
        writer=writer, writer_with_failing_embedder=failing, initiator=_PERSON,
        collection="Scratch", id="row-p", text="payload text", reserved_key="mesh_id",
        stored_payload=stored_payload)


@pytest.mark.parametrize("reserved", ["mesh_id", "domains", "embed_key", "embed_served", "text"])
def test_every_property_the_writer_sets_is_refused_in_a_payload(reserved):
    """The SDK's arm names ONE reserved key; the writer sets five."""
    client = _StubClient()
    writer = WeaviateVectorsWriter(client=client, embedder=_StubEmbedder())
    r = writer.write_with_payload(
        _PERSON, collection="Scratch", id="r", text="t", payload={reserved: "x"})
    assert r.outcome == "refused" and reserved in r.detail
    assert client.collections.by_name == {}, "a refused payload reached the store"


def test_the_sdk_key_contract_holds_against_the_double():
    client = _StubClient()
    writer = WeaviateVectorsWriter(client=client, embedder=_StubEmbedder())
    # The collection exists before the arm reads its keys.
    assert writer.write(_PERSON, collection="Scratch", id="seed", text="seed").applied
    check_vectors_writer_key_contract(
        writer=writer, initiator=_PERSON, collection="Scratch", text="key text",
        key_shaped_id=str(uuid.uuid4()), natural_id="row-natural",
        vector=[0.25] * _STUB_DIM,
        stored_keys=lambda c: {str(k) for k in client.collections.by_name[c].rows})


def test_only_a_canonical_lower_case_uuid_is_a_key():
    """An upper-case or brace-wrapped UUID is a NAME, and is derived like any other: taking it as
    a key would give one object two ids that differ only in spelling."""
    canonical = str(uuid.uuid4())
    assert _row_uuid("S", canonical) == uuid.UUID(canonical)
    for spelled in (canonical.upper(), "{" + canonical + "}", canonical.replace("-", "")):
        assert _row_uuid("S", spelled) != uuid.UUID(canonical), spelled
        assert _row_uuid("S", spelled) == uuid.uuid5(uuid.NAMESPACE_DNS, f"S/{spelled}")


def test_the_sdk_has_contract_holds_against_the_double():
    client = _StubClient()
    writer = WeaviateVectorsWriter(client=client, embedder=_StubEmbedder())
    check_vectors_writer_has_contract(
        call_write=lambda: writer.write(_PERSON, collection="Scratch", id="row-h", text="here"),
        call_has_matching=lambda: writer.has(_PERSON, collection="Scratch", id="row-h"),
        call_has_not_matching=lambda: writer.has(_PERSON, collection="Scratch", id="never"))


def test_has_on_an_absent_collection_is_empty_and_creates_nothing():
    client = _StubClient()
    writer = WeaviateVectorsWriter(client=client, embedder=_StubEmbedder())
    assert writer.has(_PERSON, collection="Nowhere", id="r").outcome == "empty"
    assert client.collections.by_name == {}
    with pytest.raises(ServiceIdentityRefused):
        writer.has(_SERVICE, collection="Nowhere", id="r")


def test_has_reports_a_store_it_could_not_ask_as_unreachable_not_empty():
    class _Down:
        class collections:
            @staticmethod
            def exists(_name: str) -> bool:
                raise ConnectionError("store is down")

    r = WeaviateVectorsWriter(client=_Down(), embedder=_StubEmbedder()).has(
        _PERSON, collection="S", id="r")
    assert r.outcome == "unreachable", r.outcome


def test_the_sdk_embed_reuse_contract_holds_against_the_double():
    """Three writers over ONE store, three embedders, three counters. Each counter is BOTH ways
    an embedder can be reached (`touches`), so a reuse that probed `identity()` fails here too."""
    client = _StubClient()
    good, other = _StubEmbedder(), _StubEmbedder(model="another-embed-model")
    down = _StubEmbedder(fail=True)
    assert good.model == down.model != other.model
    writer = WeaviateVectorsWriter(client=client, embedder=good)
    # The collection is created (and its marker stamped, one `identity()` call) before the arm
    # counts anything.
    assert writer.write(_PERSON, collection="Scratch", id="seed", text="seed").applied
    check_vectors_writer_embed_reuse_contract(
        writer=writer,
        writer_with_other_embedder=WeaviateVectorsWriter(client=client, embedder=other),
        writer_with_failing_embedder=WeaviateVectorsWriter(client=client, embedder=down),
        initiator=_PERSON, collection="Scratch", id="row-e",
        text="the text", changed_text="the text, changed",
        vector=[0.25] * _STUB_DIM,
        embed_calls=lambda: sum(good.touches()),
        other_embed_calls=lambda: sum(other.touches()),
        failing_embed_calls=lambda: sum(down.touches()),
        stored_vector=lambda c, i: _stored_vector(client, c, i))
    assert writer.embeds_reused == 2, "steps 2 and 3 are this writer's two reuses"


def test_an_embedder_with_no_embed_key_always_embeds_and_stores_no_key():
    """The CONTROL for the reuse arm: the same two writes, an embedder that offers no key."""
    client = _StubClient()
    embedder = _KeylessEmbedder()
    writer = WeaviateVectorsWriter(client=client, embedder=embedder)
    for _ in range(2):
        assert writer.write(_PERSON, collection="Scratch", id="r", text="same").outcome == "written"
    assert len(embedder.embedded) == 2 and writer.embeds_reused == 0
    assert "embed_key" not in _row(client, "Scratch", "r")[0]


def test_relocate_clears_the_embed_key_and_keeps_the_payload():
    client = _StubClient()
    writer = WeaviateVectorsWriter(client=client, embedder=_StubEmbedder())
    assert writer.write_with_payload(
        _PERSON, collection="Scratch", id="r", text="t", payload={"kept": "yes"}).applied
    assert _row(client, "Scratch", "r")[0]["embed_key"]
    assert writer.relocate(
        _PERSON, collection="Scratch", id="r", vector=[0.25] * _STUB_DIM).outcome == "written"
    properties, vector = _row(client, "Scratch", "r")
    assert properties["embed_key"] == "" and properties["kept"] == "yes"
    assert vector == {VECTOR_SPACE: [0.25] * _STUB_DIM}


def test_a_collection_keeps_the_text_property_its_reader_reads():
    """The text is stored ONCE, under the property configured for the collection, and that name
    is the reserved one there."""
    client = _StubClient()
    writer = WeaviateVectorsWriter(
        client=client, embedder=_StubEmbedder(), text_properties={"Predicate": "search_text"})
    assert writer.write_with_payload(
        _PERSON, collection="Predicate", id="r", text="the words", payload={"text": "free"}).applied
    properties = _row(client, "Predicate", "r")[0]
    assert properties["search_text"] == "the words" and properties["text"] == "free"
    refused = writer.write_with_payload(
        _PERSON, collection="Predicate", id="r", text="t", payload={"search_text": "x"})
    assert refused.outcome == "refused" and "search_text" in refused.detail
    # A collection not named keeps the default.
    assert writer.write(_PERSON, collection="Other", id="r", text="plain").applied
    assert _row(client, "Other", "r")[0]["text"] == "plain"


def test_the_fleet_embed_key_is_the_one_predicate_rows_already_carry(monkeypatch):
    """Byte-identical to what the registrar stored before it wrote through this writer, so a roll
    does not re-embed every Predicate row. Computed with no request: `embed_document` and the
    probe both raise if reached."""
    import agent_fleet.utils.mesh_writers.weaviate_vectors as module
    from agent_fleet.utils.embed import DOCUMENT_PREFIX, embed_model_name

    def _reached(*_a: Any, **_k: Any) -> Any:
        raise AssertionError("embed_key reached the embed endpoint")

    monkeypatch.setattr(module, "embed_document", _reached)
    monkeypatch.setattr(module, "observe_query_embedding", _reached)
    text = "verb words for the key"
    expected = hashlib.sha256(
        f"{embed_model_name()}\n{DOCUMENT_PREFIX}{text}".encode()).hexdigest()
    assert FleetEmbedder().embed_key(text) == expected
    assert FleetEmbedder().embed_key(text + ".") != expected


# ── delete ──────────────────────────────────────────────────────────────────────────────────────

def test_delete_addresses_the_SAME_uuid_the_write_used_and_nothing_else():
    client = _StubClient()
    writer = WeaviateVectorsWriter(client=client, embedder=_StubEmbedder())
    writer.write(_PERSON, collection="S", id="keep", text="a")
    writer.write(_PERSON, collection="S", id="drop", text="b")
    assert writer.delete(_PERSON, collection="S", id="drop").outcome == "written"
    rows = client.collections.by_name["S"].rows
    assert _row_uuid("S", "drop") not in rows
    assert _row_uuid("S", "keep") in rows, "the delete reached a row it did not name"


def test_a_delete_on_an_absent_collection_is_written_and_CREATES_nothing():
    """Idempotent, and the trace of removing nothing is nothing — not an empty, marker-stamped
    collection that a create-on-demand would leave behind."""
    client = _StubClient()
    writer = WeaviateVectorsWriter(client=client, embedder=_StubEmbedder())
    assert writer.delete(_PERSON, collection="Never", id="x").outcome == "written"
    assert client.collections.by_name == {}


def test_a_delete_with_an_empty_argument_is_refused_before_the_store():
    client = _StubClient()
    client.collections = _ExplodingCollections(AssertionError("the store was touched"))
    writer = WeaviateVectorsWriter(client=client, embedder=_StubEmbedder())
    for kw in ({"collection": "", "id": "x"}, {"collection": "S", "id": "  "}):
        assert writer.delete(_PERSON, **kw).outcome == "refused", kw


def test_a_delete_splits_transport_from_store():
    gone = _StubClient()
    gone.collections = _ExplodingCollections(
        type("WeaviateConnectionError", (Exception,), {})("no route"))
    broken = _StubClient()
    broken.collections = _ExplodingCollections(ValueError("the store said no"))
    a = WeaviateVectorsWriter(client=gone, embedder=_StubEmbedder()).delete(
        _PERSON, collection="S", id="x")
    b = WeaviateVectorsWriter(client=broken, embedder=_StubEmbedder()).delete(
        _PERSON, collection="S", id="x")
    assert (a.outcome, b.outcome) == ("unreachable", "failed")


def test_the_marker_carrier_is_the_sdks_by_default_and_the_callers_when_named():
    default = _StubClient()
    WeaviateVectorsWriter(client=default, embedder=_StubEmbedder()).write(
        _PERSON, collection="S", id="r", text="t")
    named = _StubClient()
    WeaviateVectorsWriter(client=named, embedder=_StubEmbedder(),
                          meta_collection="ScratchMeta").write(
        _PERSON, collection="S", id="r", text="t")
    assert MESH_COLLECTION_META in default.collections.by_name
    assert "ScratchMeta" in named.collections.by_name
    assert MESH_COLLECTION_META not in named.collections.by_name, (
        "a named carrier still stamped the shared one — a scratch run would leave a marker for a "
        "collection it is about to delete")


# ── the failure split ───────────────────────────────────────────────────────────────────────────

def test_a_transport_error_is_unreachable_and_a_store_error_is_failed():
    """THE SPLIT AN OPERATOR READS TO DECIDE WHERE TO LOOK, so it gets both sides and a control.

    `unreachable` sends someone to a cluster; `failed` sends them to the code or the data. A writer
    that reported one as the other would send them to the wrong place with full confidence.
    """
    unreachable_client = _StubClient()
    unreachable_client.collections = _ExplodingCollections(
        type("WeaviateConnectionError", (Exception,), {})("no route"))
    writer = WeaviateVectorsWriter(client=unreachable_client, embedder=_StubEmbedder())
    out = writer.write(_PERSON, collection="Scratch", id="r", text="t")
    assert out.outcome == "unreachable", out

    failed_client = _StubClient()
    failed_client.collections = _ExplodingCollections(ValueError("the store said no"))
    writer = WeaviateVectorsWriter(client=failed_client, embedder=_StubEmbedder())
    out2 = writer.write(_PERSON, collection="Scratch", id="r", text="t")
    assert out2.outcome == "failed", out2

    # THE CONTROL: the two fixtures differ in exactly one thing — the exception's class NAME — and
    # the guard claims to discriminate on precisely that. Identical outcomes would indict the
    # classifier rather than the fixtures.
    assert_fixture_discriminates("store failure kinds", out, out2, describe=lambda r: r.outcome)


def test_the_graph_writer_splits_transport_from_store_the_same_way():
    assert _graph().write_edge(_PERSON, identity=_IDENTITY).outcome == "written"
    gone = _graph(_StubDriver(raises=_ServiceUnavailable("bolt down")))
    assert gone.write_edge(_PERSON, identity=_IDENTITY).outcome == "unreachable"
    # APOC absent, a constraint violation: the store was asked and said no. `failed`.
    refused_by_store = _graph(_StubDriver(
        raises=type("ClientError", (Exception,), {})("no procedure apoc.merge")))
    out = refused_by_store.write_edge(_PERSON, identity=_IDENTITY)
    assert out.outcome == "failed" and "apoc" in out.detail.lower(), out
    # The same split on the delete and existence paths.
    f = EdgeIdentityFilter(key="urn:tool:1")
    assert gone.delete_edges(_PERSON, identity_filter=f).outcome == "unreachable"
    assert refused_by_store.delete_edges(_PERSON, identity_filter=f).outcome == "failed"
    assert gone.has_edges(_PERSON, identity_filter=f).outcome == "unreachable"
    assert refused_by_store.has_edges(_PERSON, identity_filter=f).outcome == "failed"


@pytest.mark.parametrize("rows", [[], [{"n": 0}]], ids=["no-record", "zero-merged"])
def test_a_missing_endpoint_is_failed_and_NAMED_so_a_caller_can_tell_it_from_a_fault(rows):
    out = _graph(_StubDriver(rows=rows)).write_edge(_PERSON, identity=_IDENTITY)
    assert out.outcome == "failed", out
    assert out.detail.startswith(f"{ENDPOINT_ABSENT}:"), out.detail
    # THE CONTROL: a store fault is ALSO `failed`, and must NOT carry the prefix — the prefix is
    # the only thing that lets the registrar file one as `unresolved` and raise on the other.
    fault = _graph(_StubDriver(raises=ValueError("boom"))).write_edge(_PERSON, identity=_IDENTITY)
    assert fault.outcome == "failed" and not fault.detail.startswith(ENDPOINT_ABSENT), fault


def test_a_delete_matching_nothing_is_written():
    out = _graph(_StubDriver(rows=[{"n": 0}])).delete_edges(
        _PERSON, identity_filter=EdgeIdentityFilter(key="urn:none"))
    assert out.outcome == "written", out


def test_has_edges_answers_rows_and_says_empty_when_there_are_none():
    row = {"subject": "urn:a", "verb": "mesh:relatesTo", "object": "urn:b", "key": "urn:tool:1"}
    f = EdgeIdentityFilter(key="urn:tool:1")
    found = _graph(_StubDriver(rows=[row])).has_edges(_PERSON, identity_filter=f)
    none = _graph(_StubDriver(rows=[])).has_edges(_PERSON, identity_filter=f)
    assert (found.outcome, none.outcome) == ("answered", "empty")
    assert list(found.rows) == [row]


# ── nothing a caller sends reaches the query text ──────────────────────────────────────────────

_HOSTILE = "x`]->() DETACH DELETE n //"


def test_no_request_field_is_ever_interpolated_on_any_path():
    """The strongest property this writer has, asserted on all three paths and all four fields —
    including the relationship TYPE, which a derived-type family computes from the verb and which
    plain Cypher cannot parameterise in a pattern."""
    driver = _StubDriver()
    writer = _graph(driver, relationship_type=lambda v: v)  # the type IS the hostile verb
    ident = EdgeIdentity(subject=_HOSTILE + "s", verb=_HOSTILE + "v", object=_HOSTILE + "o",
                         key=_HOSTILE + "k")
    filt = EdgeIdentityFilter(subject=ident.subject, verb=ident.verb, object=ident.object,
                              key=ident.key)
    writer.write_edge(_PERSON, identity=ident, payload={"note": _HOSTILE})
    writer.delete_edges(_PERSON, identity_filter=filt)
    writer.has_edges(_PERSON, identity_filter=filt)
    driver.rows = []  # the write's `{"n": 1}` is not an edge row
    writer.edge_payloads(_PERSON, identity_filter=filt, fields=[_HOSTILE + "f"])
    assert len(driver.queries) == 4
    for cypher, params in driver.queries:
        assert _HOSTILE not in cypher and "DETACH" not in cypher, cypher
        assert all(_HOSTILE + "f" not in repr(v) for v in params.values()), (
            "a field name reached the store; fields are chosen after the read")
        assert params["rel_type"] == ident.verb, "the type must arrive as a parameter"
    w_params = driver.queries[0][1]
    assert (w_params["subject"], w_params["object"]) == (ident.subject, ident.object)
    assert w_params["identity"] == {"iri": ident.verb, "_tool_urn": ident.key}
    for _cypher, params in driver.queries[1:]:
        assert (params["subject"], params["object"], params["verb"], params["edge_key"]) == (
            ident.subject, ident.object, ident.verb, ident.key)


@pytest.mark.parametrize("field", ["node_label", "node_key", "verb_property", "key_property"])
def test_config_that_reaches_the_query_text_is_refused_at_CONSTRUCTION(field):
    with pytest.raises(ValueError, match="identifier"):
        _graph(**{field: "uri` WITH 1 AS x //"})
    # The control: the legal value of the same field is accepted, or the arm passes for the
    # wrong reason.
    assert isinstance(_graph(**{field: "Legal_Name1"}), Neo4jGraphWriter)


def test_a_writer_whose_verb_and_key_are_one_property_is_refused():
    with pytest.raises(ValueError, match="one property"):
        _graph(verb_property="iri", key_property="iri")


# ── write_node: an UPSERT, the opposite of write_edge's key-grants-multiplicity rule ────────────

def test_write_node_is_a_single_MERGE_keyed_by_label_and_id_not_two_different_writes():
    """The `_StubDriver` is stateless — it cannot show a second write landing on the first node —
    so this proves the UPSERT structurally instead, the same way the SDK's own
    `check_graph_writer_write_node_contract` proves it against a real store: two calls at the SAME
    (label, id) with DIFFERING payloads must emit the IDENTICAL Cypher text (one `MERGE`, no
    `ON CREATE`/`ON MATCH` branch to pick between) and the SAME `id` parameter — only `props`
    differs. A writer that appended (write_edge's rule) or branched on existence would show up
    here as either two distinct query texts or a second `id`."""
    driver = _StubDriver()
    writer = _graph(driver)
    first = writer.write_node(_PERSON, label="OntologyClass", id="urn:a", payload={"kind": "pdf"})
    second = writer.write_node(_PERSON, label="OntologyClass", id="urn:a",
                               payload={"kind": "docx"})
    assert first.outcome == second.outcome == "written"
    assert len(driver.queries) == 2
    (c1, p1), (c2, p2) = driver.queries
    assert c1 == c2, "the SAME (label, id) must produce the SAME query text on every call"
    assert "MERGE" in c1 and "ON CREATE" not in c1 and "ON MATCH" not in c1
    assert p1["id"] == p2["id"] == "urn:a"
    assert p1["props"] != p2["props"], "the SECOND write's payload must be the one that travels"
    assert p1["props"]["kind"] == "pdf" and p2["props"]["kind"] == "docx"


def test_a_hostile_label_is_refused_before_the_store():
    driver = _StubDriver()
    out = _graph(driver).write_node(_PERSON, label=_HOSTILE, id="urn:a")
    assert out.outcome == "refused", out
    assert driver.queries == [], "a refused label reached the store"


def test_a_legal_label_is_accepted_the_CONTROL_for_the_hostile_one_above():
    driver = _StubDriver()
    out = _graph(driver).write_node(_PERSON, label="Legal_Name1", id="urn:a")
    assert out.outcome == "written", out
    assert "Legal_Name1" in driver.queries[0][0]


def test_write_node_an_empty_id_is_refused_before_the_store():
    driver = _StubDriver()
    out = _graph(driver).write_node(_PERSON, label="OntologyClass", id="   ")
    assert out.outcome == "refused", out
    assert driver.queries == []


def test_write_node_no_request_field_reaches_the_query_text_except_the_validated_label():
    """Mirrors `test_no_request_field_is_ever_interpolated_on_any_path` for the one write_node
    adds: `label` legitimately reaches the query text (validated against `_SAFE_IDENTIFIER` first,
    see `_graph.write_node`'s docstring) — `id` and the payload never do, both staying PARAMETERS."""
    driver = _StubDriver()
    writer = _graph(driver)
    out = writer.write_node(_PERSON, label="OntologyClass", id=_HOSTILE + "id",
                            payload={"note": _HOSTILE})
    assert out.outcome == "written", out
    cypher, params = driver.queries[0]
    assert _HOSTILE not in cypher and "DETACH" not in cypher, cypher
    assert params["id"] == _HOSTILE + "id", "id must arrive as a parameter, verbatim"
    assert params["props"]["note"] == _HOSTILE


def test_a_node_payload_naming_the_node_key_property_is_REFUSED():
    """`_FAMILY`'s node_key is `uri` — identity for write_node comes from the call's own `id`
    argument, never from the payload riding beside it, same rule `write_edge` enforces for its
    verb/key properties."""
    driver = _StubDriver()
    out = _graph(driver).write_node(_PERSON, label="OntologyClass", id="urn:a",
                                    payload={"uri": "other"})
    assert out.outcome == "refused", out
    assert driver.queries == []


# ── identity is identity; payload rides beside it ───────────────────────────────────────────────

def test_identity_is_the_merge_key_and_is_also_written_as_properties():
    driver = _StubDriver()
    _graph(driver).write_edge(_PERSON, identity=_IDENTITY, payload={"cost_class": "fast"})
    _cypher, p = driver.queries[0]
    assert p["identity"] == {"iri": _IDENTITY.verb, "_tool_urn": _IDENTITY.key}
    # On CREATE, apoc sets only the props map — so identity must be in it, or the readers that
    # filter on `r.iri`/`r._tool_urn` would never see the edge.
    assert p["props"] == {"cost_class": "fast", "iri": _IDENTITY.verb,
                          "_tool_urn": _IDENTITY.key}
    assert p["rel_type"] == "relatesTo"


@pytest.mark.parametrize("prop", ["iri", "_tool_urn"])
def test_a_payload_naming_an_identity_property_is_REFUSED(prop):
    driver = _StubDriver()
    out = _graph(driver).write_edge(_PERSON, identity=_IDENTITY, payload={prop: "other"})
    assert out.outcome == "refused", out
    assert driver.queries == []


@pytest.mark.parametrize("payload", [
    {"m": {"nested": 1}},
    {"m": None},
    {"m": [[1]]},
    {"m": [1, "a"]},
    {"m": [True, 1]},
    {"": "x"},
    {1: "x"},
], ids=["map", "none", "nested-list", "mixed-list", "bool-int-list", "blank-key", "int-key"])
def test_a_payload_the_store_cannot_hold_is_REFUSED_WHOLE_never_stripped(payload):
    driver = _StubDriver()
    out = _graph(driver).write_edge(
        _PERSON, identity=_IDENTITY, payload={"keep": "me", **payload})
    assert out.outcome == "refused", out
    assert driver.queries == [], "a refusal reached the store — `refused` means before it"


def test_the_payload_neo4j_CAN_hold_lands_with_its_types_intact():
    """THE CONTROL for the refusals above, and the registrar's real shape: lists and a bool."""
    payload = {"s": "x", "i": 3, "f": 0.5, "b": False, "domains": ("a", "b"), "empty": [],
               "synonyms": ["one"]}
    driver = _StubDriver()
    assert _graph(driver).write_edge(_PERSON, identity=_IDENTITY, payload=payload).outcome \
        == "written"
    props = driver.queries[0][1]["props"]
    assert props["domains"] == ["a", "b"] and props["b"] is False and props["empty"] == []


def test_an_identity_that_is_not_an_EdgeIdentity_is_refused_before_the_store():
    driver = _StubDriver()
    writer = _graph(driver)
    assert writer.write_edge(_PERSON, identity=dict(_IDENTITY)).outcome == "refused"
    assert writer.delete_edges(_PERSON, identity_filter={"key": "k"}).outcome == "refused"
    assert driver.queries == []


# ── the family discriminator: why a key-only sweep cannot cross families ────────────────────────

def _where_line(cypher: str) -> str:
    (line,) = [ln for ln in cypher.splitlines() if ln.startswith("WHERE ")]
    return line


@pytest.mark.parametrize("path, extra", [("delete_edges", {}), ("has_edges", {}),
                                         ("edge_payloads", {"fields": ["endpoint_url"]})])
def test_the_family_discriminator_is_UNCONDITIONAL_on_both_filter_paths(path, extra):
    """Both identity properties must be PRESENT on every edge a filter path can touch, whatever the
    filter binds. Derived from the writer's own configuration, never restated: a family whose verb
    property is `verb_iri` must be discriminated on `verb_iri`."""
    for family in (_FAMILY, {**_FAMILY, "relationship_type": "PARAMETERISED_BY",
                             "verb_property": "verb_iri"}):
        driver = _StubDriver(rows=[])
        writer = _graph(driver, **family)
        getattr(writer, path)(_PERSON, identity_filter=EdgeIdentityFilter(key="k"), **extra)
        where = _where_line(driver.queries[0][0])
        assert where == (f"WHERE mesh_r.{family['verb_property']} IS NOT NULL "
                         f"AND mesh_r.{family['key_property']} IS NOT NULL"), where


def test_a_derived_type_narrows_only_when_the_verb_is_bound_and_a_fixed_type_always():
    derived = _StubDriver(rows=[])
    _graph(derived).delete_edges(_PERSON, identity_filter=EdgeIdentityFilter(key="k"))
    _graph(derived).delete_edges(_PERSON, identity_filter=EdgeIdentityFilter(verb="mesh:v"))
    fixed = _StubDriver(rows=[])
    _graph(fixed, relationship_type="PARAMETERISED_BY").delete_edges(
        _PERSON, identity_filter=EdgeIdentityFilter(key="k"))
    assert [q[1]["rel_type"] for q in derived.queries] == [None, "v"]
    assert fixed.queries[0][1]["rel_type"] == "PARAMETERISED_BY"

# ── edge_payloads (SDK v0.9.35): the read-back, limited to the fields asked for ─────────────────

class _EdgeStore:
    """A store double that KEEPS what ``write_edge`` sends and answers ``edge_payloads`` from it,
    applying ``_MATCH_FILTER``'s narrowing from the parameters. It answers in WRITE order, and the
    SDK arm writes the later-sorting edge first, so the writer's own sort is what puts rows in the
    SDK's order. (Reverse write order would be sorted order here, and would hide a missing sort.) Endpoints always exist here:
    the endpoint check is sealed above, against ``_StubDriver``."""

    def __init__(self) -> None:
        self.edges: list[dict] = []
        self.queries: list[tuple[str, dict]] = []

    def session(self) -> _EdgeStore:
        return self

    def __enter__(self) -> _EdgeStore:
        return self

    def __exit__(self, *exc: Any) -> bool:
        return False

    def run(self, cypher: str, **params: Any) -> _StubResult:
        self.queries.append((cypher, params))
        if "apoc.merge.relationship" in cypher:
            ident = params["identity"]
            for e in self.edges:
                if (e["s"], e["o"], e["type"], e["identity"]) == (
                        params["subject"], params["object"], params["rel_type"], ident):
                    e["props"].update(params["props"])
                    break
            else:
                self.edges.append({"s": params["subject"], "o": params["object"],
                                   "type": params["rel_type"], "identity": dict(ident),
                                   "props": dict(params["props"])})
            return _StubResult([{"n": 1}])
        assert "properties(mesh_r) AS props" in cypher, cypher
        rows = []
        for e in self.edges:
            verb, key = e["props"].get("iri"), e["props"].get("_tool_urn")
            if verb is None or key is None:
                continue
            if params["rel_type"] is not None and e["type"] != params["rel_type"]:
                continue
            wanted = {"subject": e["s"], "object": e["o"], "verb": verb, "edge_key": key}
            if any(params[n] is not None and params[n] != v for n, v in wanted.items()):
                continue
            rows.append({"subject": e["s"], "verb": verb, "object": e["o"], "key": key,
                         "props": dict(e["props"])})
        return _StubResult(rows)


_EP_IDENT = EdgeIdentity(subject="urn:s", verb="mesh:relatesTo", object="urn:z", key="urn:tool:9")
#: Shares the subject and sorts BEFORE `_EP_IDENT` (object `urn:a` < `urn:z`), and is written
#: after it: write order and the SDK's order differ, which is what the SDK arm requires.
_EP_SECOND = EdgeIdentity(subject="urn:s", verb="mesh:relatesTo", object="urn:a", key="urn:tool:9")
_EP_PAYLOAD = {"endpoint_url": "http://svc/run", "summary": "runs it", "domain": "ops"}


def test_the_sdk_edge_payloads_contract_holds_against_the_store_double():
    store = _EdgeStore()
    w = _graph(store)
    check_graph_writer_edge_payloads_contract(
        call_write_edge=lambda: w.write_edge(_PERSON, identity=_EP_IDENT, payload=_EP_PAYLOAD),
        written_identity=_EP_IDENT,
        written_payload=_EP_PAYLOAD,
        call_write_second_edge=lambda: w.write_edge(_PERSON, identity=_EP_SECOND,
                                                    payload={"summary": "the other"}),
        second_identity=_EP_SECOND,
        call_edge_payloads=lambda f, fields: w.edge_payloads(
            _PERSON, identity_filter=f, fields=fields),
        unwritten_filter=EdgeIdentityFilter(key="urn:tool:never"),
        call_edge_payloads_as_service=lambda: w.edge_payloads(
            _SERVICE, identity_filter=EdgeIdentityFilter(key="urn:tool:9"), fields=["summary"]),
    )


def test_a_field_the_edge_lacks_is_absent_and_an_unrequested_one_never_appears():
    driver = _StubDriver(rows=[{"subject": "urn:s", "verb": "mesh:v", "object": "urn:o",
                                "key": "k", "props": {"summary": "s", "domain": "d"}}])
    got = _graph(driver).edge_payloads(_PERSON, identity_filter=EdgeIdentityFilter(key="k"),
                                       fields=["summary", "endpoint_url"])
    assert got.outcome == "answered"
    assert list(got.rows) == [{"subject": "urn:s", "verb": "mesh:v", "object": "urn:o", "key": "k",
                         "payload": {"summary": "s"}}]


def test_the_identity_properties_are_never_payload_even_when_asked_for():
    """`write_edge` refuses the verb and key properties as payload keys, so they are not payload
    here either; the row already carries them as `verb` and `key`. The CONTROL is the third
    field, which is asked for in the same call and comes back."""
    driver = _StubDriver(rows=[{"subject": "urn:s", "verb": "mesh:v", "object": "urn:o",
                                "key": "k", "props": {"iri": "mesh:v", "_tool_urn": "k",
                                                      "summary": "s"}}])
    got = _graph(driver).edge_payloads(_PERSON, identity_filter=EdgeIdentityFilter(key="k"),
                                       fields=["iri", "_tool_urn", "summary"])
    assert got.rows[0]["payload"] == {"summary": "s"}


def test_a_stored_list_or_bool_comes_back_as_stored():
    """The registrar's predicate edge carries lists and a bool (see `write_edge`'s payload rule);
    the read-back returns them with their types, never as strings."""
    props = {"domains": ["ops", "fin"], "requires_human_approval": True}
    driver = _StubDriver(rows=[{"subject": "urn:s", "verb": "mesh:v", "object": "urn:o",
                                "key": "k", "props": props}])
    got = _graph(driver).edge_payloads(_PERSON, identity_filter=EdgeIdentityFilter(key="k"),
                                       fields=list(props))
    assert got.rows[0]["payload"] == props


@pytest.mark.parametrize("fields", [[], [""], ["  "], ["a", "a"], "endpoint_url", "abc", [1],
                                    None],
                         ids=["empty", "blank", "whitespace", "duplicate", "bare-str",
                              "bare-str-no-repeated-letter", "not-a-str", "none"])
def test_a_bad_field_list_is_a_ValueError_before_the_store_is_asked(fields):
    """`"abc"` is there because `"endpoint_url"` repeats a letter: split into characters, it is
    refused as a duplicate even when the bare-str check is gone."""
    driver = _StubDriver(rows=[])
    with pytest.raises(ValueError):
        _graph(driver).edge_payloads(_PERSON, identity_filter=EdgeIdentityFilter(key="k"),
                                     fields=fields)
    assert driver.queries == [], "the store was asked before the field list was checked"


def test_a_good_field_list_does_reach_the_store_the_CONTROL_for_the_refusals_above():
    driver = _StubDriver(rows=[])
    got = _graph(driver).edge_payloads(_PERSON, identity_filter=EdgeIdentityFilter(key="k"),
                                       fields=("a", "b"))
    assert got.outcome == "empty" and len(driver.queries) == 1


def test_edge_payloads_admits_a_delegate_and_refuses_a_filter_that_is_not_one():
    driver = _StubDriver(rows=[])
    w = _graph(driver)
    assert w.edge_payloads(_DELEGATE, identity_filter=EdgeIdentityFilter(key="k"),
                           fields=["a"]).outcome == "empty"
    bad = w.edge_payloads(_PERSON, identity_filter={"key": "k"}, fields=["a"])
    assert bad.outcome == "failed" and "EdgeIdentityFilter" in bad.detail
    assert len(driver.queries) == 1, "a filter of the wrong type reached the store"


@pytest.mark.parametrize("raises, outcome", [
    (_ServiceUnavailable("down"), "unreachable"),
    (OSError("reset"), "unreachable"),
    (RuntimeError("syntax"), "failed"),
])
def test_edge_payloads_splits_a_store_it_could_not_ask_from_one_that_failed(raises, outcome):
    got = _graph(_StubDriver(raises=raises)).edge_payloads(
        _PERSON, identity_filter=EdgeIdentityFilter(key="k"), fields=["a"])
    assert got.outcome == outcome
    assert got.detail.startswith("edge_payloads: "), got.detail


def test_edge_payloads_with_no_driver_is_unreachable():
    w = Neo4jGraphWriter(driver=None, **_FAMILY)
    got = w.edge_payloads(_PERSON, identity_filter=EdgeIdentityFilter(key="k"), fields=["a"])
    assert got.outcome == "unreachable" and got.detail.startswith("edge_payloads: ")


# ── the gate RAISES, on every operation of both writers ─────────────────────────────────────────

def test_a_service_identity_RAISES_and_does_not_return_a_refused_result():
    """Held separately from the conformance arm so a change to the SDK's suite cannot silently
    retire the one property this layer exists for. A ``refused`` is a value, and a caller that
    drops it has silently made an unauthorized write disappear."""
    graph = _graph()
    vectors = WeaviateVectorsWriter(client=_StubClient(), embedder=_StubEmbedder())
    f = EdgeIdentityFilter(key="k")
    for call in (
        lambda: graph.write_edge(_SERVICE, identity=_IDENTITY),
        lambda: graph.delete_edges(_SERVICE, identity_filter=f),
        lambda: graph.has_edges(_SERVICE, identity_filter=f),
        lambda: graph.edge_payloads(_SERVICE, identity_filter=f, fields=["a"]),
        lambda: graph.write_node(_SERVICE, label="OntologyClass", id="urn:a"),
        lambda: vectors.write(_SERVICE, collection="S", id="r", text="t"),
        lambda: vectors.relocate(_SERVICE, collection="S", id="r", vector=[0.1] * _STUB_DIM),
        lambda: vectors.delete(_SERVICE, collection="S", id="r"),
        lambda: vectors.has(_SERVICE, collection="S", id="r"),
        lambda: vectors.write_with_payload(
            _SERVICE, collection="S", id="r", text="t", payload={"k": "v"}),
    ):
        with pytest.raises(ServiceIdentityRefused):
            call()
    # AND THE STORE WAS NEVER TOUCHED. A raise after the write would be a refusal in name only.
    assert graph._driver.queries == []  # noqa: SLF001
    assert vectors._client.collections.by_name == {}  # noqa: SLF001


def test_a_delegate_is_admitted_where_a_service_is_not():
    """Asserted as a DIFFERENCE: the two fixtures differ in exactly `on_behalf_of`."""
    assert_fixture_discriminates(
        "delegate vs service", _DELEGATE, _SERVICE, describe=lambda i: i.on_behalf_of)
    writer = WeaviateVectorsWriter(client=_StubClient(), embedder=_StubEmbedder())
    assert writer.write(_DELEGATE, collection="S", id="r", text="t").outcome == "written"
    assert _graph().write_edge(_DELEGATE, identity=_IDENTITY).outcome == "written"
    assert _graph().write_node(_DELEGATE, label="OntologyClass", id="urn:a").outcome == "written"
    with pytest.raises(ServiceIdentityRefused):
        writer.write(_SERVICE, collection="S", id="r", text="t")
    with pytest.raises(ServiceIdentityRefused):
        _graph().write_node(_SERVICE, label="OntologyClass", id="urn:a")


def _the_transport_modules():
    """Each driver's exception module beside the name set its writer matches on.

    THE MODULE COMES FROM `sys.modules`, NEVER FROM AN ATTRIBUTE OF ITS PACKAGE. `import
    neo4j.exceptions` binds `neo4j` and then reads `.exceptions` off it, and a package that was
    re-imported while its submodule stayed cached has no such attribute. Measured 2026-10-01:
    `tests/routing/test_adr0019_pipeline_integrity.py` pops `sys.modules["neo4j"]` at import and
    re-imports the driver, so this seal went red in the full suite and green alone, with
    `AttributeError: module neo4j has no attribute exceptions`. `importlib.import_module` returns
    the cached entry and does not read the package's attribute.
    """
    from agent_fleet.utils.mesh_writers import neo4j_graph, weaviate_vectors

    return (
        (importlib.import_module("neo4j.exceptions"), neo4j_graph._TRANSPORT),          # noqa: SLF001
        (importlib.import_module("weaviate.exceptions"), weaviate_vectors._TRANSPORT),  # noqa: SLF001
    )


def test_every_transport_name_the_writers_match_on_is_a_real_exception():
    """A NAME-MATCHED SET IS A SET OF STRINGS, AND A TYPO IN ONE IS A GUARD THAT CANNOT FIRE."""
    for module, names in _the_transport_modules():
        assert names, f"{module.__name__}: the transport set is empty"
        for name in names:
            resolved = getattr(module, name, None)
            assert isinstance(resolved, type) and issubclass(resolved, BaseException), (
                f"{module.__name__}.{name} is not an exception class — a transport failure will "
                f"be reported as a store failure for as long as the name is wrong")



@pytest.mark.parametrize("package", ["neo4j", "weaviate"])
def test_the_transport_seal_survives_a_package_without_its_submodule_attribute(monkeypatch, package):
    """The state the full suite leaves, made in-process: the submodule cached in `sys.modules`,
    the package object without the attribute. The seal must still read the names it checks."""
    import sys

    importlib.import_module(f"{package}.exceptions")
    monkeypatch.delattr(sys.modules[package], "exceptions", raising=False)
    test_every_transport_name_the_writers_match_on_is_a_real_exception()

# ── the live half: scratch only, torn down ──────────────────────────────────────────────────────

_LIVE = bool(os.environ.get("IAGENT_WRITER_SCRATCH"))
_LIVE_GRAPH = _LIVE and bool(os.environ.get("NEO4J_URI"))
_LIVE_VECTORS = _LIVE and bool(os.environ.get("WEAVIATE_HTTP_HOST"))

_SCRATCH_URIS = [f"urn:mesh-writer-scratch:{n}" for n in ("s1", "o1", "s2", "o2")]


def _scratch_prefix(toplevel: Path | None = None, today: datetime.date | None = None) -> str:
    """`MeshWriterScratch_<lane>_<yyyymmdd>_`: every scratch name the live arms create carries the
    lane that wrote it and the day, so a census of either store can attribute a residue without
    this file's help. DERIVED, never typed: the lane is the worktree directory's `ia-NN` suffix
    (the charter's worktree<->lane mapping), the date is the run's own."""
    top = toplevel or Path(__file__).resolve().parents[1]
    m = re.fullmatch(r"ia-([0-9a-z]+)", top.name)
    lane = m.group(1) if m else "master"
    return f"MeshWriterScratch_{lane}_{(today or datetime.date.today()):%Y%m%d}_"


def test_the_scratch_prefix_names_the_lane_and_the_day():
    day = datetime.date(2026, 9, 30)
    assert _scratch_prefix(Path("/x/ia-74"), day) == "MeshWriterScratch_74_20260930_"
    assert _scratch_prefix(Path("/x/invincible-agent"), day) == "MeshWriterScratch_master_20260930_"
    # a Neo4j label and a Weaviate collection name both accept it unquoted
    assert re.fullmatch(r"[A-Z][A-Za-z0-9_]*", _scratch_prefix(Path("/x/ia-5f"), day) + "ab12")


def _scratch_edge_reader(driver: Any, label: str):
    """``Neo4jGraph.edge()``'s own query with exactly two substitutions, each anchor-counted —
    see the module docstring for why each is a finding and not a fixture choice."""
    from agent_fleet.utils.mesh_graph import Neo4jGraph

    src = inspect.getsource(Neo4jGraph.edge)
    (cypher,) = re.findall(r'"""\s*(MATCH.*?)"""', src, re.S)
    assert cypher.count("OntologyClass") == 2, cypher
    assert cypher.count("LIMIT 1") == 1, cypher
    cypher = cypher.replace("OntologyClass", label).replace("LIMIT 1", "")
    graph = Neo4jGraph(driver=driver)

    def edge(subject: str, verb: str) -> MeshResult:
        return graph._read("edge", cypher, subject=subject, verb=verb)  # noqa: SLF001

    return edge


@pytest.fixture
def scratch_graph():
    from neo4j import GraphDatabase

    driver = GraphDatabase.driver(
        os.environ["NEO4J_URI"],
        auth=(os.environ.get("NEO4J_USERNAME", "neo4j"), os.environ["NEO4J_PASSWORD"]))
    label = f"{_scratch_prefix()}{uuid.uuid4().hex[:12]}"
    with driver.session() as s:
        assert s.run(f"MATCH (n:{label}) RETURN count(n) AS n").single()["n"] == 0
        s.run(f"UNWIND $uris AS u CREATE (:{label} {{uri: u}})", uris=_SCRATCH_URIS)
    try:
        yield driver, label
    finally:
        with driver.session() as s:
            s.run(f"MATCH (n:{label}) DETACH DELETE n")
            left = s.run(f"MATCH (n:{label}) RETURN count(n) AS n").single()["n"]
        driver.close()
        assert left == 0, f"scratch label {label} not torn down: {left} node(s) remain"


def _live_writer(driver: Any, label: str, family: dict) -> Neo4jGraphWriter:
    # THE PRODUCTION FAMILY with one thing changed — the label — so what is proven is the
    # registrar's own configuration, not a configuration written for the test.
    return Neo4jGraphWriter(driver=driver, **{**family, "node_label": label})


@pytest.mark.skipif(not _LIVE_GRAPH, reason="IAGENT_WRITER_SCRATCH + NEO4J_URI unset")
@pytest.mark.live
def test_LIVE_the_sdk_graph_arms_hold_on_the_predicate_family(scratch_graph):
    from agent_fleet.mesh_registrar.v2_substrate import PREDICATE_EDGE_FAMILY

    driver, label = scratch_graph
    w = _live_writer(driver, label, PREDICATE_EDGE_FAMILY)
    read = _scratch_edge_reader(driver, label)
    s1, o1, s2, o2 = _SCRATCH_URIS
    verb, other = "mesh:scratchVerb", "mesh:scratchOther"

    def ident(key: str, s: str = s1, v: str = verb, o: str = o1) -> EdgeIdentity:
        return EdgeIdentity(subject=s, verb=v, object=o, key=key)

    check_graph_writer_contract(
        call_write_edge=lambda: w.write_edge(_PERSON, identity=ident("k1")),
        call_read_written_edge=lambda: read(s1, verb),
        call_read_unwritten_edge=lambda: read(s1, other),
        call_write_edge_same_verb_different_key=lambda: w.write_edge(
            _PERSON, identity=ident("k2")),
        call_read_edge_after_both_keys=lambda: read(s1, verb),
        call_delete_edge_by_identity=lambda: w.delete_edges(
            _PERSON, identity_filter=EdgeIdentityFilter(**dict(ident("k1")))),
        call_read_edge_after_delete=lambda: read(s1, verb),
    )
    check_graph_writer_has_edges_contract(
        call_write_edge=lambda: w.write_edge(_PERSON, identity=ident("k3", s=s2, o=o2)),
        call_has_edges_matching=lambda: w.has_edges(
            _PERSON, identity_filter=EdgeIdentityFilter(key="k3")),
        call_has_edges_not_matching=lambda: w.has_edges(
            _PERSON, identity_filter=EdgeIdentityFilter(key="k-never")),
    )
    # o1 sorts before o2, so the second write sorts before the first, as the SDK arm requires.
    ep_first, ep_second = ident("ep", o=o2), ident("ep", o=o1)
    check_graph_writer_edge_payloads_contract(
        call_write_edge=lambda: w.write_edge(
            _PERSON, identity=ep_first,
            payload={"summary": "s", "domain": "d", "endpoint_url": "u"}),
        written_identity=ep_first,
        written_payload={"summary": "s", "domain": "d", "endpoint_url": "u"},
        call_write_second_edge=lambda: w.write_edge(
            _PERSON, identity=ep_second, payload={"summary": "t"}),
        second_identity=ep_second,
        call_edge_payloads=lambda f, fields: w.edge_payloads(
            _PERSON, identity_filter=f, fields=fields),
        unwritten_filter=EdgeIdentityFilter(key="k-never"),
        call_edge_payloads_as_service=lambda: w.edge_payloads(
            _SERVICE, identity_filter=EdgeIdentityFilter(key="ep"), fields=["summary"]),
    )
    w.delete_edges(_PERSON, identity_filter=EdgeIdentityFilter(key="ep"))
    check_graph_writer_key_only_delete_contract(
        call_write_edge_a=lambda: w.write_edge(_PERSON, identity=ident("shared")),
        call_write_edge_b_same_key_different_triple=lambda: w.write_edge(
            _PERSON, identity=ident("shared", s=s2, v=other, o=o2)),
        call_delete_by_key_only=lambda: w.delete_edges(
            _PERSON, identity_filter=EdgeIdentityFilter(key="shared")),
        call_read_edge_a_after_delete=lambda: w.has_edges(
            _PERSON, identity_filter=EdgeIdentityFilter(subject=s1, verb=verb, key="shared")),
        call_read_edge_b_after_delete=lambda: w.has_edges(
            _PERSON, identity_filter=EdgeIdentityFilter(subject=s2, verb=other, key="shared")),
    )


def _drive_write_node_contract(driver: Any, label: str) -> None:
    """The SDK's `check_graph_writer_write_node_contract`, driven through the INGEST family -- the
    configuration `Neo4jIngestGraph` constructs its writer from -- with one thing changed: the
    label, a scratch one. The introspection answers a payload only when EXACTLY ONE node sits at
    (label, id): a store that appended would make the id reachable as two nodes, and the SDK arm
    has no read of its own that could see that, so the fixture refuses to name either of them."""
    from iagent.promotion_stores import INGEST_FACT_FAMILY

    w = _live_writer(driver, label, INGEST_FACT_FAMILY)
    key = INGEST_FACT_FAMILY["node_key"]
    node_id = "urn:mesh-writer-scratch:node"

    def payload() -> dict | None:
        with driver.session() as s:
            rows = s.run(f"MATCH (n:{label} {{{key}: $id}}) RETURN properties(n) AS p",
                         id=node_id).data()
        if len(rows) != 1:
            return None
        return {k: v for k, v in rows[0]["p"].items() if k != key}

    check_graph_writer_write_node_contract(
        call_write_node=lambda: w.write_node(
            _PERSON, label=label, id=node_id, payload={"kind": "pdf", "stage": "received"}),
        node_payload_after_write=payload,
        call_write_node_again_same_id_different_payload=lambda: w.write_node(
            _PERSON, label=label, id=node_id, payload={"kind": "pdf", "stage": "extracting"}),
        node_payload_after_second_write=payload,
    )


@pytest.mark.skipif(not _LIVE_GRAPH, reason="IAGENT_WRITER_SCRATCH + NEO4J_URI unset")
@pytest.mark.live
def test_LIVE_the_sdk_write_node_arm_holds_on_the_ingest_family(scratch_graph):
    """SDK 0.9.6's gate: the fleet's real writer passes `check_graph_writer_write_node_contract`
    against a real store, at the SDK sha the caller ships."""
    driver, label = scratch_graph
    _drive_write_node_contract(driver, label)


_NON_UPSERTS = {
    # appends: the id becomes reachable as two nodes, so the second read names no ONE node
    "append": ("CREATE (n:{label} {{{key}: $id}}) SET n += $props RETURN count(n) AS n",
               "the second write reported success"),
    # keeps the first write: the second payload never lands, so both reads are the same
    "first-write-wins": ("MERGE (n:{label} {{{key}: $id}}) ON CREATE SET n += $props "
                         "RETURN count(n) AS n", "does not discriminate"),
}


@pytest.mark.skipif(not _LIVE_GRAPH, reason="IAGENT_WRITER_SCRATCH + NEO4J_URI unset")
@pytest.mark.parametrize("name", sorted(_NON_UPSERTS))
@pytest.mark.live
def test_LIVE_the_write_node_arm_reds_on_each_non_upsert(scratch_graph, monkeypatch, name):
    """The control: the arm above is worth only what it refuses. Each template is a store
    behaviour the SDK contract names as the defect, and the live arm must red on both -- at
    the check that defect reaches, not merely somewhere."""
    from agent_fleet.utils.mesh_writers import neo4j_graph

    assert neo4j_graph._WRITE_NODE.count("MERGE") == 1  # noqa: SLF001 -- the subject replaced
    template, reached = _NON_UPSERTS[name]
    monkeypatch.setattr(neo4j_graph, "_WRITE_NODE", template)
    driver, label = scratch_graph
    with pytest.raises(ConformanceFailure, match=reached):
        _drive_write_node_contract(driver, label)


@pytest.mark.skipif(not _LIVE_GRAPH, reason="IAGENT_WRITER_SCRATCH + NEO4J_URI unset")
@pytest.mark.live
def test_LIVE_a_key_only_sweep_cannot_cross_families(scratch_graph):
    """Two families, same endpoints, same key. A key-only delete through one leaves the other's
    edge standing — the discriminator, proven against a store rather than read off a string."""
    from agent_fleet.mesh_registrar.v2_substrate import (
        PARAMETERISED_BY_FAMILY,
        PREDICATE_EDGE_FAMILY,
    )

    driver, label = scratch_graph
    pred = _live_writer(driver, label, PREDICATE_EDGE_FAMILY)
    param = _live_writer(driver, label, PARAMETERISED_BY_FAMILY)
    s1, o1, *_ = _SCRATCH_URIS
    ident = EdgeIdentity(subject=s1, verb="mesh:scratchVerb", object=o1, key="urn:tool:same")
    assert pred.write_edge(_PERSON, identity=ident).outcome == "written"
    assert param.write_edge(_PERSON, identity=ident).outcome == "written"
    key_only = EdgeIdentityFilter(key="urn:tool:same")
    assert pred.delete_edges(_PERSON, identity_filter=key_only).outcome == "written"
    assert pred.has_edges(_PERSON, identity_filter=key_only).outcome == "empty"
    assert param.has_edges(_PERSON, identity_filter=key_only).outcome == "answered", (
        "the predicate family's key-only sweep deleted a PARAMETERISED_BY edge")


@pytest.mark.skipif(not _LIVE_GRAPH, reason="IAGENT_WRITER_SCRATCH + NEO4J_URI unset")
@pytest.mark.live
def test_LIVE_an_absent_endpoint_is_named_and_NO_node_is_created(scratch_graph):
    from agent_fleet.mesh_registrar.v2_substrate import PREDICATE_EDGE_FAMILY

    driver, label = scratch_graph
    w = _live_writer(driver, label, PREDICATE_EDGE_FAMILY)
    out = w.write_edge(_PERSON, identity=EdgeIdentity(
        subject=_SCRATCH_URIS[0], verb="mesh:scratchVerb", object="urn:mesh-writer-scratch:nope",
        key="k"))
    assert out.outcome == "failed" and out.detail.startswith(ENDPOINT_ABSENT), out
    with driver.session() as s:
        n = s.run(f"MATCH (n:{label}) RETURN count(n) AS n").single()["n"]
    assert n == len(_SCRATCH_URIS), "a write with an absent endpoint created a node"


@pytest.mark.skipif(not _LIVE_GRAPH, reason="IAGENT_WRITER_SCRATCH + NEO4J_URI unset")
@pytest.mark.live
def test_LIVE_the_registrars_payload_shape_round_trips_with_its_types(scratch_graph):
    from agent_fleet.mesh_registrar.v2_substrate import PREDICATE_EDGE_FAMILY

    driver, label = scratch_graph
    w = _live_writer(driver, label, PREDICATE_EDGE_FAMILY)
    s1, o1, *_ = _SCRATCH_URIS
    payload = {"domains": ["a", "b"], "synonyms": [], "requires_human_approval": True,
               "cost_class": "fast", "slots": '[{"name": "x"}]'}
    assert w.write_edge(_PERSON, identity=EdgeIdentity(
        subject=s1, verb="mesh:scratchVerb", object=o1, key="k"), payload=payload).applied
    with driver.session() as s:
        r = s.run(f"MATCH (:{label} {{uri: $s}})-[r]->(:{label}) RETURN properties(r) AS p",
                  s=s1).single()["p"]
    assert {k: r[k] for k in payload} == payload
    assert (r["iri"], r["_tool_urn"]) == ("mesh:scratchVerb", "k")


@pytest.mark.skipif(not _LIVE_VECTORS, reason="IAGENT_WRITER_SCRATCH + WEAVIATE_HTTP_HOST unset")
@pytest.mark.live
def test_LIVE_the_sdk_vectors_arms_hold_and_a_written_row_is_retrievable_by_name():
    """Does the client ACCEPT the call the writer makes, and is the space it wrote the space a
    search reaches. Both collections are scratch; the shared marker carrier is never touched."""
    from agent_fleet.utils.weaviate_utils import create_weaviate_client

    client = create_weaviate_client()
    tag = uuid.uuid4().hex[:10]
    collection, meta = f"{_scratch_prefix()}{tag}", f"{_scratch_prefix()}{tag}_meta"
    before = set(client.collections.list_all())
    assert collection not in before and meta not in before
    try:
        _run_vectors_contracts(
            client, collection,
            lambda c, i: client.collections.get(c).data.exists(_row_uuid(c, i)),
            meta_collection=meta)
        handle = client.collections.get(collection)
        row = handle.query.fetch_object_by_id(_row_uuid(collection, "row-1"), include_vector=True)
        # PRESENCE IS NOT THE PROPERTY: the client maps the legacy slot onto `default` on read, so
        # only the consuming operation — a near-vector search in the named space — can tell.
        found = handle.query.near_vector(
            near_vector=row.vector[VECTOR_SPACE], target_vector=VECTOR_SPACE, limit=1)
        assert found.objects and found.objects[0].uuid == _row_uuid(collection, "row-1")
        assert client.collections.get(meta).data.exists(_row_uuid(meta, collection))
    finally:
        try:
            for name in (collection, meta):
                if client.collections.exists(name):
                    client.collections.delete(name)
            after = set(client.collections.list_all())
        finally:
            client.close()
    assert after == before, f"collections changed outside scratch: {sorted(after ^ before)}"


# --- what was SERVED is stored beside the embed key (ruled 2026-12-19) ------------------------


class _ServingEmbedder(_StubEmbedder):
    """A stub that also says what its endpoint SERVED, as a process would have observed it.

    ``observed`` is ``None`` until it embeds (a process that has had no reply), unless the test
    hands one in (a process that has already seen the endpoint). ``model`` (the REQUESTED name,
    which is all the key covers) stays the same across these stubs: the served model is what moves.
    """

    def __init__(self, *, serves: str = "served-a", observed=None, fail: bool = False) -> None:
        super().__init__(fail=fail)
        self.serves, self.observed = serves, observed

    def embed(self, text: str) -> Sequence[float]:
        vector = super().embed(text)
        self.observed = (self.serves, len(vector))
        return vector

    def served_identity(self):
        return self.observed


def _write_once(client, embedder, text="the text"):
    writer = WeaviateVectorsWriter(client=client, embedder=embedder)
    result = writer.write(_PERSON, collection="Scratch", id="r", text=text)
    return writer, result


def test_a_write_records_what_was_served_beside_the_key():
    client = _StubClient()
    _write_once(client, _ServingEmbedder())
    properties = _row(client, "Scratch", "r")[0]
    assert properties["embed_served"] == f"served-a|{_STUB_DIM}"
    assert properties["embed_key"], "the served identity is stored beside the key, not in its place"


def test_the_same_served_identity_reuses_the_vector():
    """The CONTROL for the two tests below: same key, same served identity, no embed."""
    client = _StubClient()
    _write_once(client, _ServingEmbedder())
    again = _ServingEmbedder(observed=("served-a", _STUB_DIM))
    writer, result = _write_once(client, again)
    assert result.outcome == "written" and again.embedded == [] and writer.embeds_reused == 1


def test_a_model_swapped_behind_the_same_name_is_embedded_again():
    client = _StubClient()
    _write_once(client, _ServingEmbedder())
    swapped = _ServingEmbedder(serves="served-b", observed=("served-b", _STUB_DIM))
    assert swapped.embed_key("the text") == _ServingEmbedder().embed_key("the text"), (
        "the fixture must keep the KEY equal, or the key and not the served identity refuses")
    writer, result = _write_once(client, swapped)
    assert result.outcome == "written" and swapped.embedded == ["the text"]
    assert writer.embeds_reused == 0
    assert _row(client, "Scratch", "r")[0]["embed_served"] == f"served-b|{_STUB_DIM}"


def test_a_swap_is_counted_with_both_identities():
    client = _StubClient()
    _write_once(client, _ServingEmbedder())
    swapped = _ServingEmbedder(serves="served-b", observed=("served-b", _STUB_DIM))
    writer, result = _write_once(client, swapped)
    assert result.outcome == "written"
    assert writer.embeds_after_swap == 1
    assert writer.swapped_from == f"served-a|{_STUB_DIM}"
    assert writer.swapped_to == f"served-b|{_STUB_DIM}"


def test_no_swap_counts_nothing():
    """Same identity, a process that observed nothing, and a first write: none is a swap."""
    client = _StubClient()
    writer, _ = _write_once(client, _ServingEmbedder())
    assert writer.embeds_after_swap == 0 and writer.swapped_from is None
    same = _ServingEmbedder(observed=("served-a", _STUB_DIM))
    writer, _ = _write_once(client, same)
    assert writer.embeds_after_swap == 0
    assert writer.swapped_from is None and writer.swapped_to is None
    writer, _ = _write_once(client, _ServingEmbedder(fail=True))
    assert writer.embeds_after_swap == 0
    assert writer.swapped_from is None and writer.swapped_to is None


def test_a_row_with_no_recorded_identity_is_not_counted_as_a_swap():
    client = _StubClient()
    _write_once(client, _StubEmbedder())                      # offers no served identity
    knows = _ServingEmbedder(serves="served-b", observed=("served-b", _STUB_DIM))
    writer, _ = _write_once(client, knows)
    assert writer.embeds_after_swap == 0 and writer.swapped_from is None


def test_a_swap_whose_embed_fails_is_not_counted():
    """The write is reported as written without a vector, and is not a counted re-embed."""
    client = _StubClient()
    _write_once(client, _ServingEmbedder())
    down = _ServingEmbedder(serves="served-b", observed=("served-b", _STUB_DIM), fail=True)
    writer = WeaviateVectorsWriter(client=client, embedder=down)
    result = writer.write(
        _PERSON, collection="Scratch", id="r", text="the text", vector_required=False)
    assert result.outcome == "written_without_vector"
    assert writer.embeds_after_swap == 0
    assert writer.swapped_from is None and writer.swapped_to is None


def test_a_swap_whose_store_fails_is_not_counted(monkeypatch):
    """The vector was made again, but the row was not written: nothing was re-embedded in it."""
    client = _StubClient()
    _write_once(client, _ServingEmbedder())

    def refuse(self, **_kwargs):
        raise RuntimeError("the store refused the write")

    monkeypatch.setattr(_StubData, "insert", refuse)
    monkeypatch.setattr(_StubData, "replace", refuse)
    swapped = _ServingEmbedder(serves="served-b", observed=("served-b", _STUB_DIM))
    writer, result = _write_once(client, swapped)
    assert result.outcome != "written"
    assert writer.embeds_after_swap == 0
    assert writer.swapped_from is None and writer.swapped_to is None


def test_one_writer_counts_a_swap_once_and_not_the_next_new_row():
    """A writer that re-embedded one row after a swap, then writes a row never stored before,
    has re-embedded one row, not two."""
    client = _StubClient()
    _write_once(client, _ServingEmbedder())
    swapped = _ServingEmbedder(serves="served-b", observed=("served-b", _STUB_DIM))
    writer = WeaviateVectorsWriter(client=client, embedder=swapped)
    writer.write(_PERSON, collection="Scratch", id="r", text="the text")
    result = writer.write(_PERSON, collection="Scratch", id="new", text="other text")
    assert result.outcome == "written"
    assert writer.embeds_after_swap == 1


def test_one_writer_counts_each_row_it_re_embedded_after_a_swap():
    client = _StubClient()
    for row in ("r", "s"):
        WeaviateVectorsWriter(client=client, embedder=_ServingEmbedder()).write(
            _PERSON, collection="Scratch", id=row, text=f"text of {row}")
    swapped = _ServingEmbedder(serves="served-b", observed=("served-b", _STUB_DIM))
    writer = WeaviateVectorsWriter(client=client, embedder=swapped)
    for row in ("r", "s"):
        assert writer.write(
            _PERSON, collection="Scratch", id=row, text=f"text of {row}").outcome == "written"
    assert writer.embeds_after_swap == 2


def test_a_row_whose_text_changed_is_not_counted_as_a_swap():
    """Its text, not the swap, is why it is embedded again (the writer's docstring says so)."""
    client = _StubClient()
    _write_once(client, _ServingEmbedder())
    swapped = _ServingEmbedder(serves="served-b", observed=("served-b", _STUB_DIM))
    writer, result = _write_once(client, swapped, text="another text")
    assert result.outcome == "written"
    assert writer.embeds_after_swap == 0 and writer.swapped_from is None


def test_a_changed_dimension_behind_the_same_name_is_embedded_again():
    client = _StubClient()
    _write_once(client, _ServingEmbedder())
    wider = _ServingEmbedder(observed=("served-a", _STUB_DIM + 1))
    _, result = _write_once(client, wider)
    assert result.outcome == "written" and wider.embedded == ["the text"]


def test_a_process_that_has_observed_nothing_reuses_while_the_endpoint_is_down():
    """Nothing to compare is not a difference: the row keeps its vector through an outage."""
    client = _StubClient()
    _write_once(client, _ServingEmbedder())
    before = _stored_vector(client, "Scratch", "r")
    down = _ServingEmbedder(fail=True)
    assert down.served_identity() is None
    writer, result = _write_once(client, down)
    assert result.outcome == "written" and down.embedded == [] and writer.embeds_reused == 1
    assert _stored_vector(client, "Scratch", "r") == before
    assert _row(client, "Scratch", "r")[0]["embed_served"] == f"served-a|{_STUB_DIM}", (
        "a reuse keeps the identity the vector was made under")


def test_a_swapped_model_is_not_reused_while_the_endpoint_is_down():
    """The row was served by A, this process has seen B, and the embed fails. In the SDK's
    terms the key is unequal, so this is NOT a reuse: the write must embed, and since it
    cannot, it says so. Nothing is counted as reused and nothing is stored -- the row keeps
    the vector, the key and the identity it had."""
    client = _StubClient()
    _write_once(client, _ServingEmbedder())
    before_vector = _stored_vector(client, "Scratch", "r")
    before = dict(_row(client, "Scratch", "r")[0])
    assert before["embed_served"] == f"served-a|{_STUB_DIM}"

    down = _ServingEmbedder(serves="served-b", observed=("served-b", _STUB_DIM), fail=True)
    assert down.embed_key("the text") == _ServingEmbedder().embed_key("the text"), (
        "the fixture must keep the KEY equal, or the key and not the served identity refuses")
    writer, result = _write_once(client, down)

    assert result.outcome != "written", (
        f"a vector made by another served model was reported written: {result}")
    assert writer.embeds_reused == 0
    assert _stored_vector(client, "Scratch", "r") == before_vector
    after = _row(client, "Scratch", "r")[0]
    assert after["embed_served"] == before["embed_served"]
    assert after["embed_key"] == before["embed_key"]


def test_a_row_with_no_recorded_identity_keeps_reusing():
    """Rows written before the property existed: their re-embed waits for Chris's word."""
    client = _StubClient()
    _write_once(client, _StubEmbedder())                      # offers no served identity
    assert "embed_served" not in _row(client, "Scratch", "r")[0]
    knows = _ServingEmbedder(serves="served-b", observed=("served-b", _STUB_DIM))
    writer, result = _write_once(client, knows)
    assert result.outcome == "written" and knows.embedded == [] and writer.embeds_reused == 1
    assert "embed_served" not in _row(client, "Scratch", "r")[0], (
        "a reuse must not stamp a row with an identity nothing observed for its vector")


def test_a_served_record_of_another_dimension_is_not_stored():
    """The record is read after the embed returns; one whose dimension is not this vector's is
    another call's, and is discarded rather than stored against this vector."""
    client = _StubClient()

    class Stale(_ServingEmbedder):
        def embed(self, text):
            vector = _StubEmbedder.embed(self, text)
            self.observed = ("served-a", len(vector) + 3)
            return vector

    _write_once(client, Stale())
    properties = _row(client, "Scratch", "r")[0]
    assert properties["embed_key"] and "embed_served" not in properties


def test_relocate_clears_the_served_identity_with_the_key():
    client = _StubClient()
    writer, _ = _write_once(client, _ServingEmbedder())
    assert writer.relocate(
        _PERSON, collection="Scratch", id="r", vector=[0.25] * _STUB_DIM).outcome == "written"
    properties = _row(client, "Scratch", "r")[0]
    assert properties["embed_key"] == "" and properties["embed_served"] == ""
