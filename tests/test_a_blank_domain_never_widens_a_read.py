"""A blank domain matches nothing; only a caller that gives no scope searches every domain.

The rule is held where it lives (the `MeshVectors` reader), and at each place that builds the list
the reader is handed: Engine O's class scan, on both of its paths, and Engine W's knowledge search.
Each arm asserts that the store was not asked, not only that no rows came back.

Run: uv run --frozen pytest tests/test_a_blank_domain_never_widens_a_read.py -v
"""
from __future__ import annotations

import asyncio
import logging
import sys
import types
from pathlib import Path

import pytest
from fastapi import HTTPException

_REPO = Path(__file__).resolve().parents[1]
for _p in (str(_REPO), str(_REPO / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from iagent_mesh.interfaces import Initiator, ServiceIdentityRefused  # noqa: E402

import test_engine_w_knowledge_search_via_mesh as engine_w  # noqa: E402
from agent_fleet.ontology_service import caller_binding  # noqa: E402
from agent_fleet.utils.mesh_vectors import WeaviateVectors  # noqa: E402
from tests._helpers import verified_caller  # noqa: E402
from test_engine_w_knowledge_search_via_mesh import wired  # noqa: E402,F401
from test_mesh_vectors_conforms import _Client, _Filters, _Meta, _Obs  # noqa: E402
from test_predicate_hybrid_search import (  # noqa: E402,F401
    _FakeClient, _FakeObject, ontology_main,
)

PERSON = Initiator(subject="alice@example.com", kind="person")
BLANK_LISTS = [[""], ["  "], ["", " ", "\t"], [None], ("",)]
COLLECTIONS = ["DocumentChunks", "OntologyClass", "Predicate"]


class _Untouchable:
    """A store that answers any use of it with a failure of the test."""

    def __getattr__(self, name):
        raise AssertionError(f"the store was asked ({name}) for a scope that matches nothing")


def _reader(client, said, embedded):
    def embed(text):
        embedded.append(text)
        return _Obs()
    return WeaviateVectors(client=client, embed=embed, filters=_Filters, metadata=_Meta,
                           fetch_marker=lambda _c: None, oldest_object_unix_ms=lambda _c: None,
                           report=said.append)


# ── the reader ──────────────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("collection", COLLECTIONS)
@pytest.mark.parametrize("mode", ["vector_only", "hybrid"])
@pytest.mark.parametrize("domains", BLANK_LISTS, ids=repr)
def test_only_blank_names_match_nothing_and_the_store_is_not_asked(domains, mode, collection):
    said, embedded = [], []
    got = _reader(_Untouchable(), said, embedded).nominate(
        PERSON, collection=collection, text="torque spec", domains=domains, mode=mode)
    assert got.outcome == "empty" and not got.rows
    assert embedded == [], "the question was embedded for a search that never runs"
    assert said == [f"nominate({collection}): not searched, reason=blank_domains"]


@pytest.mark.parametrize("domains,want", [
    (["", "docs"], ("equal", "domain", "DOCS")),
    (["  ", " docs "], ("equal", "domain", "DOCS")),
    ([None, "docs", "", "mesh"], ("contains_any", "domain", ("DOCS", "MESH"))),
], ids=repr)
def test_a_mixed_list_keeps_its_real_names_trimmed(domains, want):
    client, said = _Client([{"uri": "x"}]), []
    got = _reader(client, said, []).nominate(
        PERSON, collection="OntologyClass", text="q", domains=domains)
    assert got.outcome == "answered" and "blank_domains" not in " ".join(said)
    assert client.collections._q.last["filters"] == want


@pytest.mark.parametrize("collection", COLLECTIONS)
@pytest.mark.parametrize("scope", [{}, {"domains": ()}, {"domains": []}], ids=repr)
def test_control_no_scope_still_searches_every_domain(scope, collection):
    client, said = _Client([{"uri": "x"}]), []
    got = _reader(client, said, []).nominate(PERSON, collection=collection, text="q", **scope)
    assert got.outcome == "answered" and "blank_domains" not in " ".join(said)
    assert client.collections._q.last["filters"] is None


def test_a_blank_scope_does_not_pass_a_request_the_reader_refuses():
    """The refusals come first: a service, and a mode outside the vocabulary."""
    reader = _reader(_Untouchable(), [], [])
    with pytest.raises(ServiceIdentityRefused):
        reader.nominate(Initiator(subject="svc:indexer", kind="service"),
                        collection="OntologyClass", text="q", domains=[""])
    with pytest.raises(ValueError):
        reader.nominate(PERSON, collection="OntologyClass", text="q", domains=[""], mode="other")


# ── Engine O's class scan, on both paths ────────────────────────────────────────────────────


def _no_embedding(*_a, **_k):
    raise RuntimeError("no embedding in this test")


def _scan(main, monkeypatch, client, via_mesh, **scope):
    monkeypatch.setattr(main, "_WEAVIATE_CLIENT", client)
    monkeypatch.setattr(main, "embed_query", _no_embedding)
    monkeypatch.setattr(main, "observe_query_embedding", _no_embedding)
    monkeypatch.setattr(main, "ONTOLOGY_CLASS_POOL_VIA_MESH", via_mesh)
    return asyncio.run(main.class_pool_with_mode(
        "what is an archetype", user_email="alice@example.com", **scope))


def _store():
    return _FakeClient([_FakeObject({"uri": "u", "label": "l", "definition": "d"}, score=0.5)])


BOTH = pytest.mark.parametrize("via_mesh", [True, False], ids=["mesh", "direct"])


@BOTH
@pytest.mark.parametrize("scope", [{"domains": [""]}, {"domains": ["  ", ""]}, {"domain": ""},
                                   {"domain": "  "}, {"domains": [""], "domain": "DOCS"}], ids=repr)
def test_engine_o_a_blank_scope_reaches_the_class_scan_as_no_match(
        ontology_main, monkeypatch, caplog, via_mesh, scope):  # noqa: F811
    client = _store()
    with caplog.at_level(logging.WARNING):
        rows, mode = _scan(ontology_main, monkeypatch, client, via_mesh, **scope)
    assert (rows, mode) == ([], None)
    assert client.collections._cached == {}, "the class collection was opened for a blank scope"
    lines = [r.getMessage() for r in caplog.records if "blank_domains" in r.getMessage()]
    assert len(lines) == 1 and "DOCS" not in lines[0], lines


@BOTH
@pytest.mark.parametrize("scope", [{}, {"domains": []}, {"domains": None, "domain": None}], ids=repr)
def test_control_engine_o_no_scope_still_scans_every_class(
        ontology_main, monkeypatch, via_mesh, scope):  # noqa: F811
    client = _store()
    rows, _mode = _scan(ontology_main, monkeypatch, client, via_mesh, **scope)
    assert [r["uri"] for r in rows] == ["u"]
    assert client.collections.get("OntologyClass").query.last_call["filters"] is None


@BOTH
def test_engine_o_a_mixed_scope_keeps_its_real_name(ontology_main, monkeypatch, via_mesh):  # noqa: F811
    client = _store()
    _scan(ontology_main, monkeypatch, client, via_mesh, domains=["", " docs "])
    sent = client.collections.get("OntologyClass").query.last_call["filters"]
    assert sent == ontology_main.wvc.query.Filter.by_property("domain").contains_any(["DOCS", "MESH"])


def _classify_table(main, monkeypatch, domain, graph_reads=None):
    graph_reads = [] if graph_reads is None else graph_reads

    async def _graph(_query, domain="MAINTENANCE", **_k):
        graph_reads.append(domain)
        return []

    monkeypatch.setattr(main, "_WEAVIATE_CLIENT", _FakeClient([]))
    monkeypatch.setattr(main, "embed_query", _no_embedding)
    monkeypatch.setattr(main, "execute_sparql", _graph)
    verified_caller.install(monkeypatch, main, "alice@example.com", ["SUSTAINMENT"])
    reply = asyncio.run(main.classify_legacy_table(
        main.LegacyTableDossier(table_name="T1", domain=domain)))
    return reply, graph_reads


@pytest.mark.parametrize("domain", ["", "   "], ids=repr)
def test_a_legacy_table_with_a_blank_domain_is_not_classified_from_another_one(
        ontology_main, monkeypatch, domain):  # noqa: F811
    reads = []
    with pytest.raises(HTTPException) as refused:
        _classify_table(ontology_main, monkeypatch, domain, reads)
    assert refused.value.status_code == 400 and refused.value.detail["reason"] == "blank_domain"
    assert reads == [], f"the graph was read for {reads}"


def test_control_a_legacy_table_with_a_domain_still_falls_back_to_the_graph(
        ontology_main, monkeypatch):  # noqa: F811
    monkeypatch.setenv("TOPAZ_DIRECTORY_URL", "http://directory.invalid")  # never called: the grant is stubbed
    _reply, graph_reads = _classify_table(ontology_main, monkeypatch, "SUSTAINMENT")
    assert graph_reads == ["SUSTAINMENT"]


@pytest.mark.parametrize("asked", [None, [], [""], ["  "], ["NOT_HELD"]], ids=repr)
@pytest.mark.parametrize("held", [[], ["DOCS"]], ids=repr)
def test_a_bound_request_never_carries_an_empty_or_a_blank_scope(asked, held):
    """What the routes that bind their caller hand to the class scan and to the verb pool."""
    caller = types.SimpleNamespace(authz_id="alice@example.com", verified=True)
    for who in (caller, None):
        grants = caller_binding.bind(who, asked=asked, held_of=lambda _s: held,
                                     cache=caller_binding.GrantCache()).grants
        assert grants and all(g.strip() for g in grants), grants


# ── Engine W, through the live tool ─────────────────────────────────────────────────────────


def _ask_w(monkeypatch, client, **request):
    return engine_w._drive_live_tool(
        monkeypatch, client, {"user_query": "q", "user_email": engine_w.CALLER, **request})


@pytest.mark.parametrize("domain", ["", "   ", "\t"], ids=repr)
def test_engine_w_a_blank_domain_finds_nothing_and_does_not_search(
        wired, monkeypatch, capsys, domain):  # noqa: F811
    wired(True)
    client = engine_w._Client()
    answer = _ask_w(monkeypatch, client, domain=domain)
    assert answer.startswith("No relevant information found")
    assert client.query.sent == [], "Engine W searched for a blank domain"
    assert capsys.readouterr().out.count("reason=blank_domains") == 1


@pytest.mark.parametrize("request_,label", [({}, "MAINTENANCE"),
                                            ({"domain": " data-eng ops "}, "DATA_ENG_OPS")], ids=repr)
def test_control_engine_w_a_named_or_missing_domain_still_searches_it(
        wired, monkeypatch, request_, label):  # noqa: F811
    wired(True)
    client = engine_w._Client()
    _ask_w(monkeypatch, client, **request_)
    (sent,) = client.query.sent
    want = engine_w.s.wvc.query.Filter.by_property("domain").equal(label)
    assert engine_w._render(sent["filters"]) == engine_w._render(want)
