"""`/classify_legacy_table` answers from the verified caller's own domains and visible classes.

saf's ruling (2026-12-25): the request's domain is held to what the calling account holds, each
candidate class goes through `_can_view_class` before the model for that same account, a caller with
no grant gets no candidates, and an authorizer that cannot answer is a 503.

Both reads and the model are doubles; the binding and the class check are the real ones, with only
the directory's and the authorizer's answers replaced.
"""
from __future__ import annotations

import types

import httpx
import pytest
from fastapi.testclient import TestClient

from agent_fleet.ontology_service import main as eo
from tests._helpers import verified_caller

SERVICE = "svc:doc-tools"
HELD = "DATA_ENGINEERING"
OPEN, SHUT, ALSO_OPEN = "http://x/onto#Open", "http://x/onto#Shut", "http://x/onto#AlsoOpen"


class Rig:
    def __init__(self, monkeypatch):
        self.monkeypatch = monkeypatch
        self.pool, self.graph = [OPEN, SHUT, ALSO_OPEN], []
        self.searched, self.graph_read, self.offered, self.asked, self.model_calls = [], [], [], [], []
        self.answer = lambda iri: httpx.Response(200, json={"decisions": [{"decision": "allowed", "is": iri != SHUT}]})
        self.caller = verified_caller.install(monkeypatch, eo, SERVICE, [HELD])
        rig = self

        async def _search(query, domain=None, domains=None, limit=10):
            rig.searched.append((domain, domains))
            return [{"uri": u, "label": "l", "description": "d"} for u in rig.pool]

        async def _graph(_query, domain="MAINTENANCE", **_k):
            rig.graph_read.append(domain)
            return [{"cls": u, "label": "l", "definition": "d"} for u in rig.graph]

        class _Builder:
            class OntologyClass:
                @staticmethod
                def add_value(uri):
                    rig.offered.append(uri)
                    return types.SimpleNamespace(description=lambda _text: None)

        async def _classify(**kw):
            rig.model_calls.append(kw["domain"])
            return types.SimpleNamespace(resolved_uri=rig.offered[0], confidence_score=0.9, reasoning="r")

        def _post(url, **kw):
            seen = kw["json"]["resource_context"]
            rig.asked.append((seen["user_id"], seen["iri"]))
            got = rig.answer(seen["iri"])
            got.request = httpx.Request("POST", url)
            return got

        monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", True)
        monkeypatch.setattr(eo, "weaviate_hybrid_search", _search)
        monkeypatch.setattr(eo, "execute_sparql", _graph)
        monkeypatch.setattr(eo, "TypeBuilder", _Builder)
        monkeypatch.setattr(eo, "b", types.SimpleNamespace(ClassifyLegacyTable=_classify))
        monkeypatch.setattr(eo.httpx, "post", _post)
        self.client = TestClient(eo.app)

    def post(self, **body):
        for seen in (self.searched, self.graph_read, self.offered, self.asked, self.model_calls):
            seen.clear()
        return self.client.post("/classify_legacy_table", json={"table_name": "T1", "domain": HELD, **body})

    def nothing_was_read(self):
        return not (self.searched or self.graph_read or self.offered or self.asked or self.model_calls)


@pytest.fixture()
def rig(monkeypatch):
    return Rig(monkeypatch)


def _no_match(reply, domain):
    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert body["resolved_uri"] is None and body["confidence_score"] == 0.0
    assert body["reasoning"].endswith(f"for domain {domain}.")


# the class check -------------------------------------------------------------------------------------------


def test_the_model_is_offered_only_visible_classes_in_the_order_found(rig):
    rig.pool = [SHUT, OPEN, ALSO_OPEN]
    r = rig.post()
    assert rig.offered == [OPEN, ALSO_OPEN]
    assert r.json()["resolved_uri"] == OPEN


def test_classes_read_from_the_graph_are_held_too(rig):
    rig.pool, rig.graph = [], [SHUT, OPEN]
    rig.post()
    assert rig.graph_read == [HELD] and rig.offered == [OPEN]


def test_each_class_is_asked_once_for_the_account_that_called(rig):
    rig.pool = [OPEN, SHUT, OPEN]
    rig.post()
    assert sorted(rig.asked) == [(SERVICE, OPEN), (SERVICE, SHUT)]


def test_with_no_visible_class_the_model_is_not_asked(rig):
    rig.pool = [SHUT]
    _no_match(rig.post(), HELD)
    assert rig.model_calls == [] and rig.graph_read == []


@pytest.mark.parametrize("agentic", [True, False], ids=["flag on", "flag off"])
def test_a_class_with_no_name_is_not_offered(rig, agentic):
    rig.monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", agentic)
    rig.pool = [None, "", OPEN]
    assert rig.post().status_code == 200
    assert rig.offered == [OPEN]


def _refused(iri):
    raise httpx.ConnectError("no route")


@pytest.mark.parametrize("answer", [
    _refused,
    lambda iri: httpx.Response(500),
    lambda iri: httpx.Response(200, json={"decisions": "no"}),
    lambda iri: httpx.Response(200, json={"decisions": [{"decision": "allowed", "is": True}]})
    if iri == OPEN else httpx.Response(503),
], ids=["unreachable", "error status", "unreadable answer", "one class unanswered"])
def test_an_authorizer_that_cannot_answer_is_a_503_and_never_a_no(rig, answer):
    rig.answer = answer
    r = rig.post()
    assert r.status_code == 503
    assert r.json()["detail"]["error"] == "authorization_unavailable"
    assert rig.model_calls == []


def test_with_the_flag_off_no_class_is_asked_and_every_class_is_offered(rig):
    rig.monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", False)
    rig.post()
    assert rig.offered == [OPEN, SHUT, ALSO_OPEN] and rig.asked == []


# the domain ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("agentic", [True, False], ids=["flag on", "flag off"])
@pytest.mark.parametrize("domain", ["FINANCE", "MESH", "", "  ", "-", "-no-grant-"], ids=repr)
def test_a_domain_the_account_does_not_hold_reads_nothing(rig, domain, agentic):
    rig.monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", agentic)
    _no_match(rig.post(domain=domain), domain)
    assert rig.nothing_was_read()


@pytest.mark.parametrize("domain", [HELD, " data_engineering "], ids=repr)
def test_a_held_domain_is_the_only_one_searched(rig, domain):
    rig.caller.held[SERVICE] = (HELD, "FINANCE")
    rig.pool = []
    rig.post(domain=domain)
    assert rig.searched == [(HELD, None)] and rig.graph_read == [HELD]


def test_a_request_that_names_no_domain_asks_for_the_documented_default(rig):
    r = rig.client.post("/classify_legacy_table", json={"table_name": "T1"})
    assert r.status_code == 200 and rig.searched == [("DATA_ENGINEERING", None)]


def test_an_account_with_no_grant_reads_nothing(rig):
    rig.caller.held[SERVICE] = ()
    _no_match(rig.post(), HELD)
    assert rig.nothing_was_read()


@pytest.mark.parametrize("agentic", [True, False], ids=["flag on", "flag off"])
def test_an_unverified_caller_reads_nothing(rig, agentic):
    rig.monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", agentic)
    rig.monkeypatch.setattr(eo, "_current_caller", lambda: None)
    _no_match(rig.post(), HELD)
    assert rig.nothing_was_read() and rig.caller.directory_calls == []


def test_a_person_named_in_the_body_changes_nothing(rig):
    rig.caller.held["alice@example.com"] = ("FINANCE",)
    _no_match(rig.post(domain="FINANCE", user_email="alice@example.com", on_behalf_of="alice@example.com"), "FINANCE")
    assert rig.nothing_was_read() and set(rig.caller.directory_calls) == {SERVICE}
