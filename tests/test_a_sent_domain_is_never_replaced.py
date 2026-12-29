"""A domain name that was sent and names nothing matches nothing. It is never answered from
`MAINTENANCE`, the default of a request that sends no domain (saf, 2026-12-25).

A name names nothing when it is blank or has no letter or digit in it. Held at `execute_sparql`,
where a domain becomes the graphs a query reads, and at the routes that hand it a request's domain.
The blank cases assert that no store was asked, not only that no rows came back.
"""
from __future__ import annotations

import asyncio
import re
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

_REPO = Path(__file__).resolve().parents[1]
for _p in (str(_REPO), str(_REPO / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import agent_fleet.ontology_service.main as eo  # noqa: E402
from _helpers import verified_caller  # noqa: E402

QUERY = "SELECT ?cls WHERE { ?cls a ?t }"
NAMES_NOTHING = ["", " ", "\t\n", "-", "_", " - _ ", "!?"]
ALICE = "alice@example.com"


@pytest.fixture
def graphs(monkeypatch):
    """The graphs each query named, in order. The store has one row in every graph."""
    named: list[list[str]] = []

    class _Jena:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_exc):
            return False

        async def post(self, _url, data, headers):
            named.append(re.findall(r"<http://internal/([^>]*)>", data["query"].split("GRAPH")[0]))
            row = {"cls": {"value": "http://x/C"}, "label": {"value": "C"}, "part": {"value": "http://x/P"}}
            return type("R", (), {"status_code": 200, "json": lambda _s: {"results": {"bindings": [row]}}})()

    def _no_local_graph():
        raise AssertionError("the local graph was read")

    monkeypatch.setattr(eo, "_JENA_ENDPOINT", "http://fuseki/ds/query")
    monkeypatch.setattr(eo, "_jena_client", _Jena)
    monkeypatch.setattr(eo, "_get_local_graph", _no_local_graph)
    return named


def _read(**scope):
    return asyncio.run(eo.execute_sparql(QUERY, **scope))


def _pairs(*names):
    return [g for n in names for g in (n, f"{n}_INSTANCES")]


@pytest.mark.parametrize("name", NAMES_NOTHING, ids=repr)
def test_a_name_that_names_nothing_reads_nothing(graphs, capsys, name):
    assert _read(domain=name) == [] and _read(domains=[name]) == []
    assert graphs == []
    assert capsys.readouterr().out == "[Engine O] execute_sparql: not read, reason=blank_domains\n" * 2


def test_a_list_of_only_such_names_reads_nothing_whatever_the_single_name_says(graphs):
    assert _read(domain="DOCS", domains=NAMES_NOTHING) == [] and _read(domains=[None]) == []
    assert graphs == []


def test_beside_a_real_name_it_is_dropped(graphs):
    assert _read(domains=["", "DOCS", "-", None, "MESH"])
    assert graphs == [_pairs("DOCS", "MESH")]


@pytest.mark.parametrize("scope", [{}, {"domain": None}, {"domains": None}, {"domains": []}], ids=repr)
def test_control_no_domain_sent_is_the_documented_default(graphs, scope):
    assert _read(**scope)
    assert graphs == [_pairs("MAINTENANCE")]


@pytest.mark.parametrize("name,graph", [
    ("SUSTAINMENT", "SUSTAINMENT"), ("NO_GRANT", "NO_GRANT"), ("A-1", "A1"), ("x> <y", "xy")])
def test_control_a_real_name_is_read_as_before(graphs, name, graph):
    assert _read(domain=name) and _read(domains=[name])
    assert graphs == [_pairs(graph)] * 2


# ── the routes ──────────────────────────────────────────────────────────────────────────────


@pytest.fixture
def post(monkeypatch, graphs):
    verified_caller.install(monkeypatch, eo, ALICE, {ALICE: ["MAINTENANCE"]})
    monkeypatch.setattr(eo, "_can_view_class", lambda _who, _uri: True)

    async def _keeps(items, _iri_of, memo=None):
        return items

    monkeypatch.setattr(eo, "_keep_documents_caller_may_read", _keeps)
    client = TestClient(eo.app, raise_server_exceptions=False)

    def _post(path, **body):
        r = client.post(path, json=body)
        assert r.status_code == 200, r.text
        return r.json()

    return _post


@pytest.mark.parametrize("name", ["", "  ", "-"], ids=repr)
def test_classes_of_such_a_domain_are_none(post, graphs, name):
    reply = post("/classes", query="q", domain=name)
    assert (reply["classes"], reply["count"], graphs) == ([], 0, [])


def test_control_classes_without_a_domain_are_the_defaults(post, graphs):
    assert post("/classes", query="q")["count"] == 1
    assert graphs == [_pairs("MAINTENANCE")]


@pytest.mark.parametrize("name", ["", "  ", "-"], ids=repr)
def test_instances_of_such_a_domain_are_none(post, graphs, name):
    reply = post("/instances_by_property", disposition_state="OPEN", domain=name)
    assert (reply["parts"], reply["count"], graphs) == ([], 0, [])


def test_control_instances_without_a_domain_are_the_routes_default(post, graphs):
    assert post("/instances_by_property", disposition_state="OPEN")["count"] == 1
    assert graphs == [_pairs("SUSTAINMENT")]


@pytest.mark.parametrize("name", ["", "  ", "-"], ids=repr)
def test_a_legacy_table_in_such_a_domain_finds_no_class(monkeypatch, graphs, name):
    async def _nothing(**_k):
        return []

    monkeypatch.setattr(eo, "weaviate_hybrid_search", _nothing)
    reply = asyncio.run(eo.classify_legacy_table(eo.LegacyTableDossier(table_name="T1", domain=name)))
    assert (reply.resolved_uri, reply.confidence_score, graphs) == (None, 0.0, [])
