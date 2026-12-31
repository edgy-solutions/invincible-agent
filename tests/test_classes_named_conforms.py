"""`Neo4jGraph.classes_named` keeps the SDK's contract.

The SDK's own check runs first. No Neo4j runs here: the store below reads the label and the two ways to
match out of the statement it is sent, and applies them to a small set of nodes.
"""
from __future__ import annotations

import re

import pytest
from iagent_mesh import DelegateIdentityRefused, Initiator, ServiceIdentityRefused
from iagent_mesh.conformance import (
    ClassesNamedFixture,
    ConformanceFailure,
    check_mesh_graph_classes_named_contract,
)

from agent_fleet.utils import mesh_graph
from agent_fleet.utils.mesh_graph import Neo4jGraph

ME = Initiator(subject="emp-1", kind="person")
SERVICE = Initiator(subject="svc:engine-o", kind="service")
DELEGATE = Initiator(subject="svc:engine-o", kind="delegate", on_behalf_of="emp-1")
CLASS, ITEM = ["OntologyClass"], ["Item"]
NODES = {
    "http://a/cost#Rate": CLASS, "http://a/fin#Part": CLASS, "http://b/fin#Part": CLASS,
    "http://a/ops#Job": CLASS, "http://i/ops#Job": ITEM, "http://i/ops#Only": ITEM,
    "http://a/ops#Bare": CLASS, "http://a/xcost#Line": CLASS,
}
FIXTURE = ClassesNamedFixture(
    class_uri="http://a/ops#Bare", unique_curie="cost:Rate", unique_curie_uri="http://a/cost#Rate",
    ambiguous_curie="fin:Part", ambiguous_uris=("http://a/fin#Part", "http://b/fin#Part"),
    shadowed_curie="ops:Job", shadowed_class_uri="http://a/ops#Job",
    shadowed_instance_uri="http://i/ops#Job", instance_only_curie="ops:Only",
    instance_only_uri="http://i/ops#Only", unlabelled_class_uri="http://a/ops#Bare",
    lookalike_curie="cost:Line", lookalike_uri="http://a/xcost#Line",
    iri_name="http://z/cost#Rate", iri_tail_class_uri="http://a/cost#Rate",
    bare_local="Rate", blank_side_name=":Rate", absent_name="cost:Nothing")

_STATEMENT = re.compile(
    r"UNWIND \$asked AS ask OPTIONAL MATCH \(c(?::(\w+))?\) "
    r"WHERE c\.uri = ask\.name OR c\.uri ENDS WITH ask\.suffix "
    r"RETURN ask\.name AS name, collect\(DISTINCT c\.uri\) AS uris")


class _Store:
    """Rows come back in reverse, and matches unsorted: a store promises no order."""

    def __init__(self, raises=None):
        self.raises, self.calls = raises, []

    def session(self): return self
    def __enter__(self): return self
    def __exit__(self, *a): return False

    def run(self, cypher, *, asked):
        self.calls.append(asked)
        if self.raises:
            raise self.raises
        label = _STATEMENT.fullmatch(cypher)[1]
        return [{"name": a["name"], "uris": [
            u for u, labels in reversed(NODES.items())
            if (label is None or label in labels)
            and (u == a["name"] or (a["suffix"] is not None and u.endswith(a["suffix"])))]}
            for a in reversed(asked)]


def _graph(store=None, **over):
    return Neo4jGraph(driver=store or _Store(), **{"service_reads": ("classes_named",), **over})


def test_it_keeps_the_sdks_contract():
    check_mesh_graph_classes_named_contract(graph=_graph(), fixture=FIXTURE)


def test_the_check_fails_when_an_instance_is_a_candidate(monkeypatch):
    """Control: the check above can fail."""
    text = mesh_graph.CLASSES_NAMED_CYPHER
    monkeypatch.setattr(mesh_graph, "CLASSES_NAMED_CYPHER", text.replace(":OntologyClass", ""))
    with pytest.raises(ConformanceFailure, match="instance"):
        check_mesh_graph_classes_named_contract(graph=_graph(), fixture=FIXTURE)


def test_a_service_is_refused_unless_the_instance_names_this_read():
    store = _Store()
    with pytest.raises(ServiceIdentityRefused):
        _graph(store, service_reads=()).classes_named(SERVICE, ["cost:Rate"])
    with pytest.raises(DelegateIdentityRefused):
        _graph(store).classes_named(DELEGATE, ["cost:Rate"])
    assert store.calls == []
    assert _graph(store, service_reads=()).classes_named(ME, ["cost:Rate"]).answered_ok


@pytest.mark.parametrize("names", [[], "cost:Rate", b"cost:Rate", ["cost:Rate", 7], ["cost:Rate", " "]])
def test_a_bad_list_of_names_is_refused_before_the_store_is_asked(names):
    store = _Store()
    with pytest.raises(ValueError, match="classes_named"):
        _graph(store).classes_named(ME, names)
    assert store.calls == []


def test_one_statement_answers_every_name_once():
    store = _Store()
    out = _graph(store).classes_named(ME, ["cost:Rate", "none:Such", "cost:Rate"])
    assert list(out.rows) == [{"name": "cost:Rate", "uris": ["http://a/cost#Rate"]},
                              {"name": "none:Such", "uris": []}]
    assert store.calls == [[{"name": "cost:Rate", "suffix": "/cost#Rate"},
                            {"name": "none:Such", "suffix": "/none#Such"}]]


@pytest.mark.parametrize("graph,outcome", [
    (lambda: Neo4jGraph(driver=None), "unreachable"),
    (lambda: _graph(_Store(raises=RuntimeError("down"))), "failed"),
])
def test_an_outage_is_never_an_absent_class(graph, outcome):
    out = graph().classes_named(ME, ["cost:Rate"])
    assert (out.outcome, list(out.rows)) == (outcome, [])
