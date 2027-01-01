"""`Neo4jGraph.class_edges` keeps iagent-mesh-sdk #41's contract.

`test_the_sdks_own_contract_check_passes_on_the_adapter` runs the SDK's own check over the adapter;
the other tests hold parts of the contract one at a time. No Neo4j runs here. The store below
answers from a small graph and takes only the hop bound from the text it is sent, so the tests that
use it hold what the adapter does with rows.
`test_the_statement_holds_the_clauses_the_contract_rests_on` holds the statement itself.
"""
from __future__ import annotations

import re

import pytest
from iagent_mesh import DelegateIdentityRefused, Initiator, ServiceIdentityRefused
from iagent_mesh.conformance import (
    ClassEdgesFixture,
    check_mesh_graph_class_edges_contract,
)

from agent_fleet.utils.mesh_graph import CLASS_EDGES_CYPHER, Neo4jGraph

ME = Initiator(subject="emp-1", kind="person")
SUB = "subClassOf"
CLASS = ["OntologyClass"]

NODES = {
    "ex:child": ["Zed", "OntologyClass", "Alpha"], "ex:mum": CLASS, "ex:dad": CLASS,
    "ex:root": CLASS, "ex:alone": CLASS, "ex:tool": CLASS, "ex:far": CLASS, "ex:item": ["Item"],
    # for the SDK's check, which wants a subject whose only edges are to its two parents
    "ex:heir": CLASS, "ex:bench": CLASS, "ex:lathe": CLASS, "ex:crate": CLASS, "ex:loose": ["Item"],
    **{f"ex:c{i}": CLASS for i in range(11)},
}
EDGES = [
    ("ex:child", "ex:mum", SUB), ("ex:child", "ex:dad", SUB),
    ("ex:mum", "ex:root", SUB), ("ex:dad", "ex:root", SUB),
    ("ex:mum", "ex:far", "uses"),
    ("ex:tool", "ex:child", "readsFrom"),
    ("ex:child", "ex:item", "hasInstance"),
    ("ex:heir", "ex:mum", SUB), ("ex:heir", "ex:dad", SUB),
    ("ex:lathe", "ex:bench", "readsFrom"), ("ex:crate", "ex:item", "hasInstance"),
    *[(f"ex:c{i}", f"ex:c{i + 1}", SUB) for i in range(10)],
]


class _Store:
    """The two halves of the statement, over NODES and EDGES. It keeps every duplicate row, as a
    store may, and reads the hop bound out of the text it is sent."""

    def __init__(self, raises=None):
        self.raises, self.calls = raises, []

    def session(self): return self
    def __enter__(self): return self
    def __exit__(self, *a): return False

    def run(self, cypher, *, uris, ancestors_of):
        self.calls.append((cypher, uris, ancestors_of))
        if self.raises:
            raise self.raises
        hops = int(re.search(r"\*0\.\.(\d+)\]", cypher).group(1))
        is_class = {u for u, labels in NODES.items() if "OntologyClass" in labels}
        rows = []
        for u in uris:
            if u not in is_class:
                continue
            near = [e for e in EDGES if u in e[:2] and set(e[:2]) <= is_class]
            rows += [self._row(u, e) for e in near or [(None, None, None)]]
        paths = [(ancestors_of, (None, None, None))] if ancestors_of in is_class else []
        for step in range(hops + 1):
            rows += [self._row(u, e) for u, e in paths]
            paths = [(e[1], e) for u, _ in paths for e in EDGES if e[0] == u and e[2] == SUB]
        return rows

    @staticmethod
    def _row(uri, edge):
        return {"uri": uri, "labels": NODES[uri], "source": edge[0], "target": edge[1],
                "relationship": edge[2]}


def _read(uris, store=None, **kw):
    return Neo4jGraph(driver=store or _Store()).class_edges(ME, uris, **kw)


def _split(out):
    assert out.outcome == "answered", out.detail
    rows = list(out.rows)
    nodes = [r for r in rows if r["kind"] == "node"]
    edges = [r for r in rows if r["kind"] == "edge"]
    assert rows == nodes + edges, "node rows come first"
    return ([n["uri"] for n in nodes],
            [(e["source"], e["target"], e["relationship"]) for e in edges])


def test_the_sdks_own_contract_check_passes_on_the_adapter():
    check_mesh_graph_class_edges_contract(
        graph=Neo4jGraph(driver=_Store()),
        fixture=ClassEdgesFixture(
            person=ME,
            lone_class="ex:alone",
            subject="ex:heir",
            parents=("ex:mum", "ex:dad"),
            walk_nodes=("ex:heir", "ex:mum", "ex:dad", "ex:root"),
            walk_edges=(("ex:heir", "ex:mum", SUB), ("ex:heir", "ex:dad", SUB),
                        ("ex:mum", "ex:root", SUB), ("ex:dad", "ex:root", SUB)),
            linked_class="ex:bench",
            incoming_neighbour="ex:lathe",
            incoming_edge=("ex:lathe", "ex:bench", "readsFrom"),
            instance_uri="ex:loose",
            mixed_class="ex:crate",
            instance_neighbour="ex:item",
            chain=tuple(f"ex:c{i}" for i in range(11)),
            chain_max_hops=8,
            leaving_edge=("ex:mum", "ex:far", "uses"),
        ),
    )


def test_a_class_with_no_edges_still_gets_its_node_row():
    assert list(_read(["ex:alone"]).rows) == [
        {"kind": "node", "uri": "ex:alone", "labels": ["OntologyClass"]}]


def test_every_edge_of_a_class_is_returned_with_its_direction_and_no_node_for_the_far_end():
    nodes, edges = _split(_read(["ex:child"]))
    assert nodes == ["ex:child"]
    assert edges == [("ex:child", "ex:dad", SUB), ("ex:child", "ex:mum", SUB),
                     ("ex:tool", "ex:child", "readsFrom")]


def test_the_walk_keeps_both_parents_and_follows_only_subclassof():
    nodes, edges = _split(_read(["ex:alone"], ancestors_of="ex:child"))
    assert nodes == ["ex:alone", "ex:child", "ex:dad", "ex:mum", "ex:root"]
    assert edges == [("ex:child", "ex:dad", SUB), ("ex:child", "ex:mum", SUB),
                     ("ex:dad", "ex:root", SUB), ("ex:mum", "ex:root", SUB)]


def test_a_class_asked_for_twice_and_walked_too_is_one_row_with_sorted_labels():
    out = _read(["ex:child", "ex:mum", "ex:child"], ancestors_of="ex:child")
    nodes, edges = _split(out)
    assert nodes == sorted(set(nodes)) and edges == sorted(set(edges))
    assert next(r for r in out.rows if r.get("uri") == "ex:child")["labels"] == [
        "Alpha", "OntologyClass", "Zed"]


@pytest.mark.parametrize("hops", [1, 3, 8])
def test_the_walk_reaches_max_hops_and_no_further(hops):
    nodes, edges = _split(_read(["ex:alone"], ancestors_of="ex:c0", max_hops=hops))
    assert nodes == ["ex:alone"] + [f"ex:c{i}" for i in range(hops + 1)]
    assert len(edges) == hops


def test_what_is_not_a_class_is_never_echoed():
    out = _read(["ex:child", "ex:item", "ex:unknown"], ancestors_of="ex:item")
    assert "ex:item" not in str(out.rows) and "ex:unknown" not in str(out.rows)
    assert _read(["ex:item"], ancestors_of="ex:unknown").outcome == "empty"


def test_a_store_that_raises_is_failed_and_no_driver_is_unreachable():
    assert _read(["ex:alone"], _Store(raises=RuntimeError("down"))).outcome == "failed"
    assert Neo4jGraph(driver=None).class_edges(ME, ["ex:alone"]).outcome == "unreachable"


@pytest.mark.parametrize("uris, kw", [
    ([], {}), ("ex:alone", {}), (["ex:alone", " "], {}), (["ex:alone", None], {}),
    (["ex:alone"], {"ancestors_of": ""}), (["ex:alone"], {"ancestors_of": "  "}),
    (["ex:alone"], {"max_hops": 0}), (["ex:alone"], {"max_hops": 9}),
    (["ex:alone"], {"max_hops": True}), (["ex:alone"], {"max_hops": "3"}),
])
def test_a_bad_argument_raises_before_any_read(uris, kw):
    store = _Store()
    with pytest.raises(ValueError):
        _read(uris, store, **kw)
    assert store.calls == []


@pytest.mark.parametrize("who, refusal", [
    (Initiator(subject="svc", kind="service"), ServiceIdentityRefused),
    (Initiator(subject="bot", kind="delegate", on_behalf_of="emp-1"), DelegateIdentityRefused)])
def test_only_a_person_is_answered(who, refusal):
    store = _Store()
    with pytest.raises(refusal):
        Neo4jGraph(driver=store).class_edges(who, ["ex:alone"])
    assert store.calls == []


def test_the_nodes_and_the_edges_come_from_one_statement():
    store = _Store()
    _read(["ex:mum", "ex:child"], store, ancestors_of="ex:child", max_hops=8)
    assert store.calls == [
        (CLASS_EDGES_CYPHER.replace("$MAXHOPS$", "8"), ["ex:child", "ex:mum"], "ex:child")]


@pytest.mark.parametrize("clause", [
    # a class with no edges keeps its row; edges both ways; no neighbour that is not a class
    "WHERE n.uri IN $uris\nOPTIONAL MATCH (n)-[r]-(m:OntologyClass)\nRETURN",
    # up from the start, itself included, by `subClassOf` alone
    ("MATCH p = (s:OntologyClass {uri: $ancestors_of})"
     "-[:subClassOf*0..$MAXHOPS$]->(n:OntologyClass)\n"),
    # never through a node that is not a class
    "WHERE all(c IN nodes(p) WHERE c:OntologyClass)\n",
    # each path gives its last edge, so between them the paths give every edge
    "WITH n, last(relationships(p)) AS r\nRETURN",
])
def test_the_statement_holds_the_clauses_the_contract_rests_on(clause):
    assert CLASS_EDGES_CYPHER.count(clause) == 1


def test_both_halves_of_the_statement_return_the_same_columns():
    asked, walk = CLASS_EDGES_CYPHER.split("UNION\n")
    columns = ("RETURN n.uri AS uri, labels(n) AS labels,\n"
               "       startNode(r).uri AS source, endNode(r).uri AS target, "
               "type(r) AS relationship\n")
    assert asked.endswith(columns) and walk.endswith(columns)
