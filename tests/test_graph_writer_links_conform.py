"""`Neo4jGraphWriter`'s SDK v0.9.38 methods over links and records, held to the SDK's own contracts.

The store is `tests/link_graph_double.py`. The contracts also write records and ask whether a node
exists, which this writer does not offer yet, so the fixture below does those two on the double.
"""
from __future__ import annotations

from typing import Any

import pytest
from iagent_mesh.conformance import (
    check_graph_writer_delete_links_contract,
    check_graph_writer_delete_node_if_unlinked_contract,
    check_graph_writer_linked_sources_contract,
    check_graph_writer_merge_links_contract,
    check_graph_writer_update_records_contract,
)
from iagent_mesh.interfaces import Initiator, NodeMatch
from iagent_mesh.results import MeshResult
from iagent_mesh.write_results import MeshWriteResult
from neo4j.exceptions import ServiceUnavailable

from agent_fleet.utils.mesh_writers.neo4j_graph import Neo4jGraphWriter
from tests.link_graph_double import LinkGraph

_PERSON = Initiator(subject="human:steward@example.com", kind="person")
_FAMILY = dict(node_label="Thing", node_key="id", relationship_type="FACT", verb_property="verb",
               key_property="fact_key")
_PART = NodeMatch(labels=("Component",), equals={"mpn": "A"})
_NOTICE = NodeMatch(labels=("SustainmentNotice",), equals={"provenance_ingest_id": "i-1"})


class _WithRecords(Neo4jGraphWriter):
    """The writer under test, and the two methods the contracts use to fill and ask the store."""

    def _node(self, label: str, **key: Any) -> dict:
        got = self._driver.find(label, lambda p: all(p.get(k) == v for k, v in key.items()))
        return got[0] if got else self._driver.add(label, **key)

    def write_record(self, initiator, *, label, id, properties, on_create={}, links=(), sequence):
        node = self._node(label, id=id)
        node["props"].update(properties)
        for link in links:
            target = self._node(link.target_label, **link.target_key)
            target["props"].update(link.target_properties)
            self._driver.link(node, link.verb, target, **link.properties)
        counter = self._node("WatermarkSequence", key=sequence)["props"]
        counter["value"] = node["props"]["watermark"] = counter.get("value", 0) + 1
        return MeshWriteResult.written(watermark=counter["value"])

    def has_node(self, initiator, *, label, id):
        got = self._driver.find(label, lambda p: p.get("id") == id)
        return MeshResult.answered([{"id": id}]) if got else MeshResult.empty()


@pytest.fixture
def graph():
    return LinkGraph()


@pytest.fixture
def writer(graph):
    return _WithRecords(driver=graph, **_FAMILY)


def test_delete_node_if_unlinked_keeps_the_sdk_contract(writer):
    check_graph_writer_delete_node_if_unlinked_contract(writer=writer)


def test_delete_links_keeps_the_sdk_contract(writer, graph):
    def read_links(label, id):
        return [(x["verb"], sorted(x["to"]["labels"])[0], x["to"]["props"]["id"], x["props"])
                for x in graph.links
                if label in x["from"]["labels"] and x["from"]["props"].get("id") == id]

    check_graph_writer_delete_links_contract(writer=writer, read_links=read_links)


def test_merge_links_keeps_the_sdk_contract(writer, graph):
    def read_incoming(label, node_id):
        return [(x["verb"], id(x["from"]), x["from"]["labels"], x["from"]["props"],
                 dict(x["props"]))
                for x in graph.links
                if label in x["to"]["labels"] and x["to"]["props"].get("id") == node_id]

    check_graph_writer_merge_links_contract(writer=writer, read_incoming=read_incoming)


def test_linked_sources_keeps_the_sdk_contract(writer):
    check_graph_writer_linked_sources_contract(writer=writer)


def test_update_records_keeps_the_sdk_contract(writer, graph):
    def read_node(label, id):
        return next((n["props"] for n in graph.find(label, lambda p: p.get("id") == id)), None)

    check_graph_writer_update_records_contract(writer=writer, read_node=read_node)


def test_an_update_that_matches_nothing_makes_no_counter(writer, graph):
    graph.add("Thing", id="a")
    assert writer.update_records(_PERSON, **{**_CALLS["update_records"], "equals": {"id": "b"}}).count == 0
    assert graph.find("WatermarkSequence", lambda p: True) == []


def test_an_update_finds_the_record_by_the_writers_own_key_and_never_changes_it(graph):
    writer = Neo4jGraphWriter(driver=graph, **{**_FAMILY, "node_key": "uri"})
    graph.add("Thing", uri="x")
    assert writer.update_records(_PERSON, **_CALLS["update_records"]).count == 1
    with pytest.raises(ValueError, match="uri"):
        writer.update_records(_PERSON, **{**_CALLS["update_records"], "set": {"uri": "y"}})


_CALLS = {
    "update_records": dict(label="Thing", equals={"id": "x"}, set={"state": "s"},
                           append={"history": "e"}, only_if_absent=("gone_at",), sequence="seq"),
    "delete_node_if_unlinked": dict(label="Thing", id="x"),
    "delete_links": dict(verb="SUBJECT_TO", source=_PART, target=_NOTICE),
    "merge_links": dict(verb="SUBJECT_TO", source_labels=("Component",), source_key={"mpn": "A"},
                        target=_NOTICE),
    "linked_sources": dict(verb="SUBJECT_TO", source_labels=("Component",), source_key="mpn",
                           target=_NOTICE),
}


@pytest.mark.parametrize("method", sorted(_CALLS))
def test_a_store_that_fails_is_said_by_type_and_hash_never_by_its_message(method):
    def ask(driver):
        return getattr(Neo4jGraphWriter(driver=driver, **_FAMILY), method)(_PERSON, **_CALLS[method])

    down = ask(LinkGraph(raises=ServiceUnavailable("bolt://graph.internal:7687 refused")))
    broken = ask(LinkGraph(raises=ValueError("row held part XK-77")))
    assert (down.outcome, broken.outcome) == ("unreachable", "failed")
    assert down.detail.startswith(f"{method}: ServiceUnavailable: sha8=")
    assert broken.detail.startswith(f"{method}: ValueError: sha8=")
    assert "graph.internal" not in down.detail and "XK-77" not in broken.detail
    assert ask(None).outcome == "unreachable"


_HOSTILE = "x}) DETACH DELETE n //"


@pytest.mark.parametrize("method,change", [
    ("update_records", {"label": _HOSTILE}),
    ("update_records", {"equals": {_HOSTILE: "A"}}),
    ("update_records", {"append": {_HOSTILE: "A"}}),
    ("update_records", {"only_if_absent": (_HOSTILE,)}),
    ("update_records", {"only_if_present": (_HOSTILE,)}),
    ("delete_node_if_unlinked", {"label": _HOSTILE}),
    ("delete_links", {"verb": _HOSTILE}),
    ("delete_links", {"source": NodeMatch(labels=("Component",), equals={_HOSTILE: "A"})}),
    ("delete_links", {"target": NodeMatch(labels=("Notice",), one_of={_HOSTILE: ("A",)})}),
    ("merge_links", {"verb": _HOSTILE}),
    ("merge_links", {"source_key": {_HOSTILE: "A"}}),
    ("merge_links", {"target": NodeMatch(labels=("Notice",), equals={_HOSTILE: "A"})}),
])
def test_a_name_that_would_change_the_query_is_refused_before_the_store(graph, writer, method, change):
    with pytest.raises(ValueError):
        getattr(writer, method)(_PERSON, **{**_CALLS[method], **change})
    assert graph.queries == []


def test_every_value_and_every_link_property_name_is_a_parameter(graph, writer):
    graph.add("SustainmentNotice", provenance_ingest_id=_HOSTILE)
    notice = NodeMatch(labels=("SustainmentNotice",), equals={"provenance_ingest_id": _HOSTILE})
    part = NodeMatch(labels=("Component",), one_of={"mpn": (_HOSTILE,)})
    assert writer.merge_links(
        _PERSON, verb="SUBJECT_TO", source_labels=("Component",), source_key={"mpn": _HOSTILE},
        target=notice, properties={_HOSTILE: _HOSTILE}).count == 1
    assert writer.linked_sources(
        _PERSON, verb="SUBJECT_TO", source_labels=("Component",), source_key="mpn",
        target=notice).rows[0]["sources"] == [_HOSTILE]
    assert writer.delete_links(_PERSON, verb="SUBJECT_TO", source=part, target=notice).count == 1
    assert writer.delete_node_if_unlinked(_PERSON, label="Thing", id=_HOSTILE).count == 0
    graph.add("Thing", id=_HOSTILE)
    assert writer.update_records(
        _PERSON, label="Thing", equals={"id": _HOSTILE}, set={_HOSTILE: _HOSTILE},
        append={"history": _HOSTILE}, sequence=_HOSTILE).count == 1
    assert len(graph.queries) == 5
    assert not [text for text, _ in graph.queries if "DETACH" in text]
