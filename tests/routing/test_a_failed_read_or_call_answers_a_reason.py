"""A FAILED READ OR MODEL CALL ANSWERS A REASON, AND THE LOG KEEPS A HASH.

One test for each kind of place engine O speaks from: a 503, a 502, a 500, a field of a 200, a log
line. Every double fails with one message that names a store address, and the message may appear in
neither the reply nor the log. The type and the hash must appear in the log, or nobody could tell
one outage from another. A log line about a store also names the setting that holds its address.
The seal over the whole engine is
`tests/security/test_engine_o_says_a_reason_not_an_exceptions_text.py`.

Run: uv run --frozen --extra agent-fleet python -m pytest tests/routing/test_a_failed_read_or_call_answers_a_reason.py -q
"""
from __future__ import annotations

import asyncio
import json
import socket
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from neo4j.exceptions import ServiceUnavailable

from agent_fleet.ontology_service import main as eo
from agent_fleet.ontology_service.caller_binding import Binding
from agent_fleet.utils.failure_text import read_failure, sha8
from agent_fleet.utils.mesh_vectors import WeaviateVectors
from iagent_mesh.interfaces import Initiator
from iagent_mesh.results import MeshResult

#: Shaped like a driver's own message. The names are reserved, not real.
MESSAGE = "Couldn't connect to graph.invalid:7687 (resolved to 192.0.2.7), statement MATCH (n)"
PIECES = ("graph.invalid", "192.0.2.7", "Couldn't connect", "MATCH (n)")
ANA = "ana@x"
A_CLASS = [{"uri": "urn:x#A", "label": "A", "description": "d", "score": None}]


def _boom(*_, **__):
    raise RuntimeError(MESSAGE)


async def _aboom(*_, **__):
    raise RuntimeError(MESSAGE)


class _Dead:
    """A driver or a model client whose every use fails."""

    session = execute_query = staticmethod(_boom)

    def __getattr__(self, _name):
        return _aboom


@pytest.fixture
def dead(monkeypatch):
    async def bound(request, **_):
        return request, Binding(ANA, "person", ("MAINTENANCE",), "absent")

    async def classes(*_, **__):
        return [dict(c) for c in A_CLASS]

    monkeypatch.setattr(eo, "_bound", bound)
    monkeypatch.setenv("TOPAZ_DIRECTORY_URL", "http://directory.invalid")
    monkeypatch.setattr(eo, "_NEO4J_DRIVER", _Dead())
    monkeypatch.setattr(eo, "b", _Dead())
    monkeypatch.setattr(eo, "weaviate_hybrid_search", classes)
    return monkeypatch


def _logged(caplog, capsys) -> str:
    printed = capsys.readouterr()
    return caplog.text + printed.out + printed.err


def _holds(said: str, logged: str, setting: str = "") -> None:
    for piece in PIECES:
        assert piece not in said, f"the reply repeats the message: {said}"
        assert piece not in logged, f"the log repeats the message: {logged}"
    assert f"reason=error type=RuntimeError sha8={sha8(MESSAGE)}{setting}" in logged, logged


def _verbs_for():
    return eo._compat_rows_via_mesh_sync("urn:x#A", 2, ANA)


def _operable():
    return asyncio.run(eo.operable_subjects(eo.OperableSubjectsRequest(user_email=ANA, domain="D")))


def _table():
    return asyncio.run(eo.classify_legacy_table(eo.LegacyTableDossier(table_name="t")))


NEO4J = " setting=NEO4J_URI"


@pytest.mark.parametrize("call, status, words, setting", [
    pytest.param(_verbs_for, 503, "MeshGraph.verbs_for did not answer: error", NEO4J, id="503"),
    pytest.param(_operable, 500, "operable_subjects query failed: error", NEO4J, id="500"),
    pytest.param(_table, 502, "BAML Table Classification failed: error", "", id="502-model-call"),
])
def test_a_refusal_carries_a_reason(dead, caplog, capsys, call, status, words, setting):
    with pytest.raises(HTTPException) as refused:
        call()
    assert (refused.value.status_code, refused.value.detail) == (status, words)
    _holds(str(refused.value.detail), _logged(caplog, capsys), setting)


@pytest.mark.parametrize("raised, kind", [
    (ConnectionRefusedError(MESSAGE), "unreachable_refused"), (TimeoutError(MESSAGE), "unreachable_timeout"),
    (socket.gaierror(-2, MESSAGE), "unreachable_name"), (ConnectionResetError(MESSAGE), "unreachable")])
def test_a_store_that_cannot_be_reached_says_how_in_the_reply_and_the_log(
        dead, caplog, capsys, raised, kind):
    """The driver raises its own class from the socket's error, as the real one does."""
    def session(*_, **__):
        raise ServiceUnavailable(MESSAGE) from raised

    dead.setattr(eo, "_NEO4J_DRIVER", type("Driver", (), {"session": staticmethod(session)})())
    with pytest.raises(HTTPException) as refused:
        _operable()
    assert refused.value.detail == f"operable_subjects query failed: {kind}"
    logged = _logged(caplog, capsys)
    assert f"reason={kind} type=ServiceUnavailable sha8={sha8(MESSAGE)}{NEO4J}" in logged
    assert not [p for p in PIECES if p in logged or p in refused.value.detail]


def test_the_reasoning_of_a_200_carries_a_reason(dead, caplog, capsys):
    declared = [{"name": "lot", "type": "string", "description": "the lot", "source": "spoken"}]
    dead.setattr(eo, "_slot_spec", lambda _d: ("lot", {"lot": declared[0]}))
    got = asyncio.run(eo.fill_slots(eo.FillSlotsRequest(
        query="what did lot 4 cost", verb_iri="urn:x#v", declarations=json.dumps(declared),
        user_email=ANA, acting_domains=["COST"])))
    assert got.reasoning == "slot extraction unavailable: error"
    _holds(got.reasoning, _logged(caplog, capsys))


@pytest.mark.parametrize("read, reason", [
    (MeshResult.failed(f"providers_for: RuntimeError: {MESSAGE}"), "error"),
    (MeshResult.unreachable(MESSAGE), "unreachable")])
def test_an_unread_resolver_registry_says_which_reason(dead, read, reason):
    dead.setattr(eo, "_discover_instance_resolvers", lambda *_, **__: read)
    _, provenance = asyncio.run(eo._resolve_instance("lot 4", "q", user_email=ANA))
    assert provenance["instance_match"] == "registry_unavailable"
    assert provenance["instance_detail"] == f"the resolver registry could not be read: {reason}"


def test_a_log_line_alone_keeps_type_and_hash(dead, caplog, capsys):
    dead.setattr(eo, "execute_sparql", _aboom)
    match = asyncio.run(eo._match_docs_subject("a page", {}))
    assert match == {"page": None, "candidates": [], "error": "error"}
    _holds(str(match), _logged(caplog, capsys), " setting=JENA_SPARQL_ENDPOINT")


def test_a_sparql_outage_names_each_store_by_type_and_hash(dead):
    """This exception reaches the web server's own log when no route catches it."""
    dead.setattr(eo, "_JENA_ENDPOINT", "http://jena.invalid/q")
    dead.setattr(eo, "_jena_client", _boom)
    dead.setattr(eo, "_get_local_graph", _boom)
    with pytest.raises(eo.SubstrateUnavailable) as out:
        asyncio.run(eo.execute_sparql("SELECT ?s WHERE { ?s ?p ?o }", domain="MAINTENANCE"))
    said = str(out.value)
    assert said.count(f"type=RuntimeError sha8={sha8(MESSAGE)}") == 2, said
    assert not [p for p in PIECES if p in said]


class _Jena:
    """A client whose POST raises what it is given, or answers with that status."""

    def __init__(self, does):
        self.does = does

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_):
        return False

    async def post(self, *_, **__):
        if isinstance(self.does, int):
            return eo.httpx.Response(self.does, text=MESSAGE)
        raise self.does


def _refused():
    exc = eo.httpx.ConnectError(MESSAGE)
    exc.__cause__ = ConnectionRefusedError(111, MESSAGE)
    return exc


@pytest.mark.parametrize("does, reason", [
    (_refused(), "unreachable_refused"),
    (eo.httpx.ReadTimeout(MESSAGE), "unreachable_timeout"),
    (500, "store_error"),
])
def test_a_sparql_outage_says_how_jena_failed(dead, caplog, capsys, does, reason):
    """The refusal holds neither store's exception, so it carries the reason as one word. The rdflib
    fallback fails too, and its reason is not the one the caller hears."""
    dead.setattr(eo, "_JENA_ENDPOINT", "http://jena.invalid/q")
    dead.setattr(eo, "_jena_client", lambda: _Jena(does))
    dead.setattr(eo, "_get_local_graph", _boom)
    with pytest.raises(eo.SubstrateUnavailable) as out:
        asyncio.run(eo.execute_sparql("SELECT ?s WHERE { ?s ?p ?o }", domain="MAINTENANCE"))
    assert out.value.__cause__ is None and out.value.__suppress_context__ is True
    assert not [p for p in PIECES if p in str(out.value)]
    match = asyncio.run(eo._match_docs_subject("a page", {}))
    assert match["error"] == reason
    logged = _logged(caplog, capsys)
    assert f"reason={reason} " in logged and not [p for p in PIECES if p in logged]


def test_a_provider_call_logs_neither_the_name_asked_nor_the_message(dead, capsys, caplog):
    dead.setattr(eo.httpx, "AsyncClient", _boom)
    dead.setattr(eo, "_relay_authorization", lambda: ("none", {}))
    got = asyncio.run(eo._call_resolver(
        {"provider": "p", "endpoint_url": "http://provider.invalid/r"},
        "the thing asked about", "q", user_email=ANA))
    assert got.status == "error"
    logged = _logged(caplog, capsys)
    assert "the thing asked about" not in logged
    assert f"identifier sha8={sha8('the thing asked about')}" in logged
    _holds("", logged)


def test_a_provider_call_that_carries_a_bearer_logs_the_type_alone(dead, capsys, caplog):
    """No reason and no hash either: the failure's text could name the token."""
    dead.setattr(eo.httpx, "AsyncClient", _boom)
    dead.setattr(eo, "_relay_authorization", lambda: ("relay", {"Authorization": "Bearer made-up"}))
    got = asyncio.run(eo._call_resolver(
        {"provider": "p", "endpoint_url": "http://provider.invalid/r"},
        "the thing asked about", "q", user_email=ANA))
    assert got.status == "error"
    logged = _logged(caplog, capsys)
    assert f"ERRORED on identifier sha8={sha8('the thing asked about')}: RuntimeError\n" in logged
    assert sha8(MESSAGE) not in logged and "made-up" not in logged
    assert not [p for p in PIECES if p in logged], logged


def test_a_provider_call_that_ran_out_of_time_logs_neither_the_name_asked_nor_the_message(dead, capsys, caplog):
    def late(*_, **__):
        raise eo.httpx.ReadTimeout(MESSAGE)

    dead.setattr(eo.httpx, "AsyncClient", late)
    dead.setattr(eo, "_relay_authorization", lambda: ("none", {}))
    got = asyncio.run(eo._call_resolver(
        {"provider": "p", "endpoint_url": "http://provider.invalid/r"},
        "the thing asked about", "q", user_email=ANA))
    assert got.status == "timeout"
    logged = _logged(caplog, capsys)
    assert "EXCEEDED its budget" in logged and "ReadTimeout after" in logged
    assert f"identifier sha8={sha8('the thing asked about')}" in logged
    assert "the thing asked about" not in logged and not [p for p in PIECES if p in logged], logged


# ── the vector adapter: engine O logs what it reports and what it returns ───────────────────

class _Collections:
    """A Weaviate whose collections are there, or that fails when asked; a search always fails."""

    def __init__(self, there: bool) -> None:
        self.exists = (lambda _name: True) if there else _boom
        self.get = self.use = _boom


def _vectors(there: bool) -> WeaviateVectors:
    def embed(_text):
        return SimpleNamespace(vector=[0.1], served="m", requested="m", dimension=1)

    return WeaviateVectors(client=SimpleNamespace(collections=_Collections(there)), embed=embed,
                           filters=SimpleNamespace(), metadata=lambda **_: None)


@pytest.mark.parametrize("pool, collection", [
    (lambda: eo._class_pool_via_mesh_sync("q", domains=["D"], user_email=ANA), "OntologyClass"),
    (lambda: eo._predicate_pool_via_mesh_sync("q", ["D"], 5, user_email=ANA), "Predicate"),
], ids=["classes", "verbs"])
def test_a_failed_embedding_reaches_engine_os_log_without_its_message(dead, capsys, caplog, pool, collection):
    """The real adapter, with engine O's own `report`. The search after it fails too, so it is a 503."""
    dead.setattr(eo, "_WEAVIATE_CLIENT", SimpleNamespace(collections=_Collections(True)))
    dead.setattr(eo, "observe_query_embedding", _boom)
    with pytest.raises(HTTPException) as refused:
        pool()
    assert refused.value.status_code == 503
    logged = _logged(caplog, capsys)
    _holds(str(refused.value.detail), logged)
    assert (f"nominate({collection}): embedding failed, degrading to bm25 "
            f"(reason=error type=RuntimeError sha8={sha8(MESSAGE)} setting=LLM_BASE_URL)") in logged, logged


@pytest.mark.parametrize("there, read", [
    (False, lambda v, who: v.nominate(who, collection="C", text="q")),
    (True, lambda v, who: v.nominate(who, collection="C", text="q")),
    (False, lambda v, who: v.collection_present(who, collection="C")),
    (False, lambda v, who: v.fields(who, collection="C")),
    (True, lambda v, who: v.fields(who, collection="C")),
], ids=["nominate-is-it-there", "nominate-search", "collection_present", "fields-is-it-there", "fields-read"])
def test_a_vector_read_that_raised_gives_its_type_to_the_log_line(there, read):
    """`read_failure` finds the type in the adapter's detail. Without it, the first word of the
    message would be printed as the type."""
    result = read(_vectors(there), Initiator(subject=ANA, kind="person"))
    assert result.outcome in ("failed", "unreachable") and MESSAGE in result.detail
    line = read_failure(result, "WEAVIATE_HTTP_HOST")
    assert f"type=RuntimeError sha8={sha8(MESSAGE)} " in line, line
