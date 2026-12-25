"""The registrar's read-back probe asks Neo4j through the SDK writer that wrote the edge.

`v2_substrate.probe_both_stores` is the saga's postcondition: after the merge and the upsert it
reads both stores back, and a missing row makes the saga compensate. Its Neo4j half used to run
its own Cypher on the driver; it now asks `Neo4jGraphWriter.edge_payloads` (SDK v0.9.35) on the
predicate-edge family, under the edge's whole identity, as the registrar's delegate.

What these tests hold:

* ROUND TRIP. An edge written by `merge_neo4j_predicate_edge` reads back through the probe, into a
  report of exactly the three fields the saga's HTTP answer carries; a field the edge lacks reads
  `None`, as the old Cypher returned it.
* THE WHOLE IDENTITY. Another object, another key, or another relationship type is not the edge:
  the probe says "no edge" (the saga compensates). The type is the one the write creates and the
  compensation deletes; the old Cypher matched any type, so this is the one narrowing.
* A READ THAT COULD NOT BE ASKED RAISES. `unreachable` and `failed` raise `RegistrationNotReadBack`
  naming the graph store, from a `RegistrarStoreRefused` with the writer's outcome, never the
  "no edge" error and never a report, and the Weaviate half is not asked. The saga's step retries any exception, as it retried the driver's own.
* WHO ASKS. The registrar's delegate, from `MESH_REGISTRAR_ON_BEHALF_OF`; unset, nothing is asked.

The store double keeps what `write_edge` sends and answers the read from it, applying the
writer's filter parameters, as `tests/test_mesh_writers_conform.py::_EdgeStore` does.
"""
from __future__ import annotations

from typing import Any, Self

import pytest
from neo4j.exceptions import ServiceUnavailable

from agent_fleet.mesh_registrar import v2_substrate as sub

_VERB = "mesh:rendersAs"
_IN = "http://invincible-agent/onto#Plan"
_OUT = "http://invincible-agent/onto#Chart"
_TOOL = "urn:tool:charts:1"
_PROPS = {"endpoint_url": "http://engine/run", "provider": "charts", "timeout_s": 30,
          "owner_persona": "planner"}


class _Result:
    def __init__(self, rows: list) -> None:
        self._rows = rows

    def single(self) -> Any:
        return self._rows[0] if self._rows else None

    def __iter__(self):
        return iter(self._rows)


class _EdgeStore:
    """Keeps what the writer MERGEs and answers the read from it. `raises` makes every read
    (only reads: the write is what the test sets up) raise instead."""

    def __init__(self, raises: BaseException | None = None) -> None:
        self.edges: list[dict] = []
        self.reads: list[dict] = []
        self.raises = raises

    def session(self) -> _EdgeStore:
        return self

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> bool:
        return False

    def run(self, cypher: str, **params: Any) -> _Result:
        if "apoc.merge.relationship" in cypher:
            self.edges.append({"s": params["subject"], "o": params["object"],
                               "type": params["rel_type"], "props": dict(params["props"])})
            return _Result([{"n": 1}])
        assert "properties(mesh_r) AS props" in cypher, cypher
        self.reads.append(params)
        if self.raises is not None:
            raise self.raises
        rows = []
        for e in self.edges:
            verb, key = e["props"].get("iri"), e["props"].get("_tool_urn")
            if params["rel_type"] is not None and e["type"] != params["rel_type"]:
                continue
            wanted = {"subject": e["s"], "object": e["o"], "verb": verb, "edge_key": key}
            if any(params[n] is not None and params[n] != v for n, v in wanted.items()):
                continue
            rows.append({"subject": e["s"], "verb": verb, "object": e["o"], "key": key,
                         "props": dict(e["props"])})
        return _Result(rows)


@pytest.fixture(autouse=True)
def _the_registrar_is_a_delegate(monkeypatch):
    monkeypatch.setenv(sub.REGISTRAR_ON_BEHALF_OF_ENV, "registrar-owner")


@pytest.fixture
def weaviate_asked(monkeypatch):
    """The Weaviate half answers "present", and records that it was asked."""
    asked: list[str] = []

    def _exists(client: Any, row_id: str) -> bool:
        asked.append(row_id)
        return True

    monkeypatch.setattr(sub, "_predicate_row_exists", _exists)
    return asked


def _merge(store: _EdgeStore, **over: Any) -> None:
    args = {"driver": store, "verb_iri": _VERB, "input_uri": _IN, "output_uri": _OUT,
            "tool_urn": _TOOL, "rel_props": dict(_PROPS)}
    args.update(over)
    sub.merge_neo4j_predicate_edge(**args)


def _probe(store: _EdgeStore, **over: Any) -> dict:
    args = {"driver": store, "weaviate_client": object(), "verb_iri": _VERB, "input_uri": _IN,
            "output_uri": _OUT, "tool_urn": _TOOL}
    args.update(over)
    return sub.probe_both_stores(**args)


def test_the_edge_the_merge_wrote_reads_back_as_the_three_fields_the_saga_reports(weaviate_asked):
    store = _EdgeStore()
    _merge(store)
    got = _probe(store)
    assert got["neo4j"] == {"endpoint_url": "http://engine/run", "provider": "charts",
                            "timeout_s": 30}
    assert set(got) == {"neo4j", "weaviate_uuid"}
    assert weaviate_asked == [got["weaviate_uuid"]]


def test_a_field_the_edge_does_not_carry_reads_none_not_missing(weaviate_asked):
    """`edge_payloads` leaves an absent field out of the payload; the report keeps the key, as
    the old Cypher's `r.timeout_s AS timeout_s` did. The CONTROL is `provider`, present."""
    store = _EdgeStore()
    _merge(store, rel_props={"endpoint_url": None, "provider": "charts"})
    assert _probe(store)["neo4j"] == {"endpoint_url": None, "provider": "charts",
                                      "timeout_s": None}


@pytest.mark.parametrize("other", [
    {"output_uri": "http://invincible-agent/onto#Table"},
    {"tool_urn": "urn:tool:charts:2"},
    {"input_uri": "http://invincible-agent/onto#Budget"},
    {"verb_iri": "mesh:summarises"},
], ids=["object", "key", "subject", "verb"])
def test_an_edge_that_differs_in_one_identity_field_is_not_the_edge(other, weaviate_asked):
    """The CONTROL is the round trip above: the same store, probed with the written identity,
    answers. Here the probe asks for a different one and must say "no edge"."""
    store = _EdgeStore()
    _merge(store)
    with pytest.raises(RuntimeError, match="Neo4j has no edge"):
        _probe(store, **other)
    assert weaviate_asked == []


def test_an_edge_of_another_relationship_type_is_not_the_edge(weaviate_asked):
    """The read matches the type the write CREATES (the verb's local name), which the
    compensation deletes. An edge carrying the same `iri` and `_tool_urn` under any other type
    is not this registration's edge. The CONTROL is the same edge under its own type."""
    store = _EdgeStore()
    _merge(store)
    assert store.edges[0]["type"] == "rendersAs"
    _probe(store)
    store.edges[0]["type"] = "SOMETHING_ELSE"
    with pytest.raises(RuntimeError, match="Neo4j has no edge"):
        _probe(store)


def test_the_read_names_the_whole_identity_and_only_the_reported_fields(weaviate_asked):
    store = _EdgeStore()
    _merge(store)
    _probe(store)
    (params,) = store.reads
    assert (params["subject"], params["verb"], params["object"], params["edge_key"],
            params["rel_type"]) == (_IN, _VERB, _OUT, _TOOL, "rendersAs")


def test_an_unreachable_store_raises_its_outcome_not_no_edge(weaviate_asked):
    store = _EdgeStore(raises=ServiceUnavailable("bolt is down"))
    _merge(store)
    with pytest.raises(sub.RegistrationNotReadBack) as caught:
        _probe(store)
    assert (caught.value.store, caught.value.answered) == ("graph", False)
    refused = caught.value.__cause__
    assert isinstance(refused, sub.RegistrarStoreRefused)
    assert refused.outcome == "unreachable"
    assert "bolt is down" in (refused.detail or "")
    assert "no edge" not in str(caught.value)
    assert weaviate_asked == []


def test_a_failed_read_raises_its_outcome_not_no_edge(weaviate_asked):
    store = _EdgeStore(raises=ValueError("syntax"))
    _merge(store)
    with pytest.raises(sub.RegistrationNotReadBack) as caught:
        _probe(store)
    assert (caught.value.store, caught.value.answered) == ("graph", False)
    refused = caught.value.__cause__
    assert isinstance(refused, sub.RegistrarStoreRefused)
    assert refused.outcome == "failed"
    assert "no edge" not in str(caught.value)
    assert weaviate_asked == []


def test_the_probe_asks_as_the_registrars_delegate(monkeypatch, weaviate_asked):
    seen: list = []
    real = sub._writer

    class _Spy:
        def __init__(self, inner: Any) -> None:
            self._inner = inner

        def edge_payloads(self, initiator: Any, **kw: Any):
            seen.append(initiator)
            return self._inner.edge_payloads(initiator, **kw)

    store = _EdgeStore()
    _merge(store)
    monkeypatch.setattr(sub, "_writer", lambda driver, family: _Spy(real(driver, family)))
    _probe(store)
    (who,) = seen
    assert (who.kind, who.on_behalf_of) == ("delegate", "registrar-owner")


def test_with_no_one_to_act_for_nothing_is_asked(monkeypatch, weaviate_asked):
    store = _EdgeStore()
    _merge(store)
    monkeypatch.delenv(sub.REGISTRAR_ON_BEHALF_OF_ENV)
    with pytest.raises(sub.RegistrarIdentityUnset):
        _probe(store)
    assert store.reads == []
