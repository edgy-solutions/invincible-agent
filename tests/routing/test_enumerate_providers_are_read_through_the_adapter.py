"""`/enumerate_instances` finds its providers through `Neo4jGraph.providers_for`, and replies as before.

The route used to run its own statement in its own session. Every test here but the last two passes
on the code before the move too: they drive the route over a fake registry and read its reply.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest
from iagent_mesh import Initiator

from agent_fleet.ontology_service import main as eo
from agent_fleet.utils import mesh_graph
from agent_fleet.utils.failure_text import sha8
from tests._helpers.verified_caller import install

PERSON = "alice@example.com"
INSTANCE_CLASS = "http://invincible-agent/mesh#InstanceClass"
OTHER_CLASS = "http://invincible-agent/mesh#SomethingElse"


def _edge(url, provider="engine-x", subject=INSTANCE_CLASS, timeout_s=None, domains=None):
    return {"subject": subject, "endpoint_url": url, "provider": provider,
            "timeout_s": timeout_s, "domains": domains}


class _Rows(list):
    def data(self): return [dict(r) for r in self]


class _Driver:
    """The registry's `mesh:enumerateInstances` edges. A statement that names the one class, in its
    text or as a parameter, gets that class's edges; any other gets them all."""

    def __init__(self, edges=(), raises=None):
        self.edges, self.raises, self.reads = list(edges), raises, 0

    def session(self): return self
    def __enter__(self): return self
    def __exit__(self, *a): return False

    def run(self, cypher, **params):
        self.reads += 1
        if self.raises:
            raise self.raises
        one_class = INSTANCE_CLASS in cypher or (
            "{uri: $subject_uri}" in cypher and params["subject_uri"] == INSTANCE_CLASS)
        return _Rows({k: v for k, v in e.items() if k != "subject"} for e in self.edges
                     if not one_class or e["subject"] == INSTANCE_CLASS)


@pytest.fixture
def ask(monkeypatch):
    """ask(driver) -> (the reply, [(endpoint asked, its time budget)])."""
    from fastapi.testclient import TestClient
    install(monkeypatch, eo, PERSON, [])
    monkeypatch.setattr(eo, "_ENUMERATE_PROVIDERS_CACHE", None)
    monkeypatch.setattr(eo, "_ENUMERATE_PROVIDERS_CACHE_TS", 0.0)

    def _go(driver):
        asked = []

        class _Client:
            def __init__(self, *a, timeout=None, **kw): self.timeout = timeout
            async def __aenter__(self): return self
            async def __aexit__(self, *exc): return False

            async def post(self, url, **kw):
                asked.append((url, self.timeout))
                return SimpleNamespace(status_code=200, text="", json=lambda: {
                    "outcome": "empty", "members": [], "count": 0})

        monkeypatch.setattr(eo, "_NEO4J_DRIVER", driver)
        monkeypatch.setattr(eo.httpx, "AsyncClient", _Client)
        reply = TestClient(eo.app).post("/enumerate_instances", json={
            "class_uri": "http://x#C", "user_email": PERSON, "entitled_domains": []})
        assert reply.status_code == 200, reply.text
        return reply.json(), asked
    return _go


def test_each_registered_provider_is_asked_with_its_own_budget(ask):
    floor = eo._INSTANCE_RESOLVER_FANOUT_TIMEOUT_S
    reply, asked = ask(_Driver([
        _edge("http://a", timeout_s="5.0"), _edge("http://b"), _edge("http://c", timeout_s="soon")]))
    assert reply == {"outcome": "empty", "members": [], "count": 0}
    assert asked == [("http://a", 5.0), ("http://b", floor), ("http://c", floor)]


def test_an_edge_on_another_class_or_with_no_endpoint_is_not_asked(ask):
    """The person's token goes to every endpoint asked, so the set may not widen."""
    _, asked = ask(_Driver([
        _edge("http://a", timeout_s=5.0), _edge("http://other", subject=OTHER_CLASS), _edge(None)]))
    assert asked == [("http://a", 5.0)]


def test_an_empty_registry_is_no_provider(ask):
    reply, _ = ask(_Driver())
    assert reply == {"outcome": "no_provider", "members": [], "count": 0,
                     "detail": "no mesh:enumerateInstances provider is registered"}


def test_a_failed_read_says_a_reason_and_is_not_cached(ask, capsys):
    reply, asked = ask(_Driver(raises=RuntimeError("bolt: refused")))
    assert reply == {
        "outcome": "registry_unavailable", "members": [], "count": 0,
        "detail": "the provider registry could not be read: error"}
    assert asked == []
    printed = capsys.readouterr().out
    assert ("enumerate-provider discovery failed (Neo4jGraph reason=error type=RuntimeError "
            f"sha8={sha8('bolt: refused')} setting=NEO4J_URI) — ") in printed
    assert "bolt: refused" not in printed
    _, asked = ask(_Driver([_edge("http://a", timeout_s=5.0)]))
    assert asked == [("http://a", 5.0)]


def test_no_driver_says_unreachable(ask):
    reply, _ = ask(None)
    assert reply == {"outcome": "registry_unavailable", "members": [], "count": 0,
                     "detail": "the provider registry could not be read: unreachable"}


def test_a_second_ask_inside_the_ttl_reads_nothing(ask):
    driver = _Driver([_edge("http://a", timeout_s=5.0)])
    ask(driver)
    _, asked = ask(driver)
    assert asked == [("http://a", 5.0)] and driver.reads == 1


def test_the_lookup_is_made_as_the_person(ask, monkeypatch):
    seen = []
    real = mesh_graph.Neo4jGraph.providers_for

    def spy(self, initiator, verb):
        seen.append((initiator.subject, initiator.kind, verb, self._providers_subject_uri))
        return real(self, initiator, verb)

    monkeypatch.setattr(eo.Neo4jGraph, "providers_for", spy)
    ask(_Driver([_edge("http://a")]))
    assert seen == [(PERSON, "person", "mesh:enumerateInstances", INSTANCE_CLASS)]


def test_the_one_class_statement_seeks_the_class_and_names_an_unnamed_provider():
    seen = []

    class _Session(_Driver):
        def run(self, cypher, **params):
            seen.append((cypher, params))
            return _Rows()

    who = Initiator(subject=PERSON, kind="person")
    mesh_graph.Neo4jGraph(
        driver=_Session(), providers_subject_uri=INSTANCE_CLASS).providers_for(who, "mesh:v")
    mesh_graph.Neo4jGraph(driver=_Session()).providers_for(who, "mesh:v")
    (one, one_params), (every, every_params) = seen
    assert "(:OntologyClass {uri: $subject_uri})-[r]->" in one and "$subject_uri" not in every
    assert one_params == {"verb": "mesh:v", "subject_uri": INSTANCE_CLASS}
    assert every_params == {"verb": "mesh:v"}
    assert all("coalesce(r.provider, type(r)) AS provider" in c for c in (one, every))
    # Without it the person's token would go to the endpoint of every verb on the class. The store
    # above does not look at the verb, so only this line would notice.
    assert all("WHERE r.iri = $verb\n" in c for c in (one, every))
