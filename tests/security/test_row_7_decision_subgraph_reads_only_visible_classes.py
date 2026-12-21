"""Row 7: POST /decision_subgraph reads only the ontology classes the caller may SEE.

The route used to return every OntologyClass node it read for the caller's `class_uris` and
`subject_uri`, with no visibility check. Engine O decides class visibility with `_can_view_class`
(the `invincible_agent.ontology.can_view` rego); the BFF now asks the same question, the same way,
before a class leaves the route.

A withheld class reads as MISSING (ADR-0025 amendment, ruled 2026-12-18): no bit, no count, no new
field. So the strongest assertion here is equality: the response for a caller who cannot see class X
equals the response the route gives when X is not in the graph at all.

The gate is always on: `ENABLE_AGENTIC_AUTH` changes neither what the route returns nor what it
asks the authorizer (engine O's own `_can_view_class` still follows its flag).

Neo4j and the authorizer are doubles; nothing reaches a network.
"""
from __future__ import annotations

import asyncio
import sys
from types import SimpleNamespace
from pathlib import Path

import httpx
import pytest

_SRC = Path(__file__).resolve().parent.parent.parent / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

import iagent.gateway as gw  # noqa: E402
from fastapi import HTTPException  # noqa: E402

URL = "http://topaz.test"
A, B, N, P1, P2, P3 = "urn:A", "urn:B", "urn:N", "urn:P1", "urn:P2", "urn:P3"

# (source, target, type): A and B are captured, N is A's 1-hop neighbour, P1..P3 are A's ancestors.
GRAPH = {
    "nodes": {A: ["OntologyClass"], B: ["OntologyClass"], N: ["OntologyClass"],
              P1: ["OntologyClass"], P2: ["OntologyClass"], P3: ["OntologyClass"]},
    "edges": [(A, P1, "subClassOf"), (P1, P2, "subClassOf"), (P2, P3, "subClassOf"),
              (A, N, "relatesTo"), (B, A, "relatesTo")],
}


def _without(graph, *gone):
    return {"nodes": {u: l for u, l in graph["nodes"].items() if u not in gone},
            "edges": [e for e in graph["edges"] if e[0] not in gone and e[1] not in gone]}




class _Session:
    """Answers the route's two Cypher reads from a small graph model."""

    def __init__(self, graph):
        self.g = graph

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def run(self, cypher, **kw):
        if "uris" in kw:
            return self._neighbourhood(kw["uris"])
        return self._chain(kw["subject"])

    def _neighbourhood(self, uris):
        out = []
        for u in uris:
            if u not in self.g["nodes"]:
                continue
            touching = [e for e in self.g["edges"] if u in (e[0], e[1])]
            if not touching:
                out.append({"uri": u, "labels": self.g["nodes"][u], "rel_type": None,
                            "neighbor_uri": None, "outgoing": None})
            for s, t, ty in touching:
                out.append({"uri": u, "labels": self.g["nodes"][u], "rel_type": ty,
                            "neighbor_uri": t if s == u else s, "outgoing": s == u})
        return out

    def _chain(self, subject):
        if subject not in self.g["nodes"]:
            return []
        paths = []

        def walk(nodes, edges):
            paths.append((nodes, edges))
            for s, t, ty in self.g["edges"]:
                if ty == "subClassOf" and s == nodes[-1] and len(edges) < 8:
                    walk(nodes + [t], edges + [(s, t)])

        walk([subject], [])
        return [{"nodes": [{"uri": n, "labels": self.g["nodes"][n]} for n in ns],
                 "edges": [{"source": s, "target": t} for s, t in es]} for ns, es in paths]


class _Driver:
    def __init__(self, graph):
        self.graph = graph

    def session(self):
        s = _Session(self.graph)
        orig = s.run

        def run(cypher, **kw):
            res = orig(cypher, **kw)
            return [_RowGetter(r) for r in res]
        s.run = run
        return s


class _RowGetter:
    def __init__(self, d):
        self.d = d

    def get(self, k, default=None):
        return self.d.get(k, default)


class Pdp:
    """The authorizer double: `hidden` iris answer no, the rest yes."""

    def __init__(self):
        self.hidden = set()
        self.body = None       # None: answer by `hidden`; else the raw answer to give
        self.outage = False
        self.calls = []

    def post(self, url, **kw):
        self.calls.append((url, kw))
        request = httpx.Request("POST", url)
        if self.outage:
            raise httpx.ConnectError("down", request=request)
        if self.body is not None:
            return httpx.Response(200, json=self.body, request=request)
        iri = kw["json"]["resource_context"]["iri"]
        return httpx.Response(
            200, json={"decisions": [{"decision": "allowed", "is": iri not in self.hidden}]},
            request=request)

    def asked(self):
        return [kw["json"]["resource_context"]["iri"] for _u, kw in self.calls]


@pytest.fixture
def pdp(monkeypatch):
    p = Pdp()
    monkeypatch.setattr(httpx, "post", p.post)
    monkeypatch.setenv("TOPAZ_AUTHORIZER_URL", URL)
    monkeypatch.setenv("ENABLE_AGENTIC_AUTH", "true")
    return p


def _call(monkeypatch, graph, *, uris=(A, B), subject=A, user="emp-1"):
    monkeypatch.setattr(gw, "neo4j_driver", _Driver(graph))
    req = gw.DecisionSubgraphRequest(class_uris=list(uris), subject_uri=subject)
    me = SimpleNamespace(id="u1", email="someone@example.com", authz_id=user)
    return asyncio.run(gw.decision_subgraph(req, current_user=me))


def _dump(resp):
    return resp.model_dump()


# 1
def test_flag_off_still_asks_and_withholds(monkeypatch, pdp):
    monkeypatch.setenv("ENABLE_AGENTIC_AUTH", "false")
    pdp.hidden = {A, N, P2}
    r = _call(monkeypatch, GRAPH)
    assert pdp.calls
    assert A not in {n["uri"] for n in r.live_nodes}
    assert N not in {n["uri"] for n in r.context_nodes}
    monkeypatch.setenv("ENABLE_AGENTIC_AUTH", "true")
    assert _dump(r) == _dump(_call(monkeypatch, GRAPH))


# 2
def test_the_flag_changes_neither_the_answer_nor_the_asks(monkeypatch, pdp):
    for hidden in (set(), {A, N, P2}, {B}):
        pdp.hidden = hidden
        out = {}
        # Every spelling, and unset (None): the route must answer and ask the same for all.
        for flag in ("true", "false", "False", "0", "no", "", None):
            if flag is None:
                monkeypatch.delenv("ENABLE_AGENTIC_AUTH", raising=False)
            else:
                monkeypatch.setenv("ENABLE_AGENTIC_AUTH", flag)
            pdp.calls.clear()
            out[flag] = (_dump(_call(monkeypatch, GRAPH)), pdp.asked())
        assert out["true"][1]
        for flag, got in out.items():
            assert got == out["true"], flag


# 3
def test_a_withheld_captured_class_reads_as_missing(monkeypatch, pdp):
    pdp.hidden = {B}
    r = _call(monkeypatch, GRAPH)
    assert B not in {n["uri"] for n in r.live_nodes}
    assert all(B not in (e["source"], e["target"]) for e in r.live_edges)
    pdp.hidden = set()
    assert _dump(r) == _dump(_call(monkeypatch, _without(GRAPH, B)))


# 4
def test_a_withheld_neighbour_is_not_context_and_its_captured_node_stays(monkeypatch, pdp):
    pdp.hidden = {N}
    r = _call(monkeypatch, GRAPH)
    assert N not in {n["uri"] for n in r.context_nodes}
    assert all(N not in (e["source"], e["target"]) for e in r.live_edges)
    assert A in {n["uri"] for n in r.live_nodes}
    pdp.hidden = set()
    assert _dump(r) == _dump(_call(monkeypatch, _without(GRAPH, N)))


# 5
def test_the_chain_stops_before_the_first_withheld_ancestor(monkeypatch, pdp):
    pdp.hidden = {P2}
    r = _call(monkeypatch, GRAPH)
    assert r.ancestor_chain == [A, P1]
    everywhere = ({n["uri"] for n in r.live_nodes} | {n["uri"] for n in r.context_nodes}
                  | {x for e in r.live_edges for x in (e["source"], e["target"])})
    assert P2 not in everywhere and P3 not in everywhere
    pdp.hidden = set()
    assert _dump(r) == _dump(_call(monkeypatch, _without(GRAPH, P2, P3)))


# 6
def test_a_withheld_subject_has_no_chain_and_reads_as_absent(monkeypatch, pdp):
    pdp.hidden = {A}
    r = _call(monkeypatch, GRAPH, uris=(B,), subject=A)
    assert r.ancestor_chain == []
    pdp.hidden = set()
    assert _dump(r) == _dump(_call(monkeypatch, _without(GRAPH, A), uris=(B,), subject=A))


# 6b
def test_the_response_shape_did_not_change():
    assert set(gw.DecisionSubgraphResponse.model_fields) == {
        "available", "reason", "live_nodes", "live_edges", "context_nodes", "ancestor_chain"}


# 7
def test_an_unreachable_authorizer_is_503_not_couldnt_check(monkeypatch, pdp):
    pdp.outage = True
    with pytest.raises(HTTPException) as raised:
        _call(monkeypatch, GRAPH)
    assert raised.value.status_code == 503
    assert raised.value.detail["error"] == "authorization_unavailable"


# 8
@pytest.mark.parametrize("body", [{"decisions": [{"decision": "allowed", "is": "false"}]},
                                  {"decisions": "allowed"}, {"decisions": [1]}])
def test_a_malformed_answer_is_503(monkeypatch, pdp, body):
    pdp.body = body
    with pytest.raises(HTTPException) as raised:
        _call(monkeypatch, GRAPH)
    assert raised.value.status_code == 503


# 9
def test_a_neo4j_failure_is_couldnt_check_without_the_exception_text(monkeypatch, pdp):
    class Boom:
        def session(self):
            raise RuntimeError("secret-host-7 refused bolt://10.1.2.3")

    monkeypatch.setattr(gw, "neo4j_driver", Boom())
    req = gw.DecisionSubgraphRequest(class_uris=[A], subject_uri=A)
    me = SimpleNamespace(id="u1", authz_id="emp-1")
    r = asyncio.run(gw.decision_subgraph(req, current_user=me))
    assert r.available is False and r.reason == "live graph read failed"
    assert "secret-host-7" not in r.model_dump_json() and "10.1.2.3" not in r.model_dump_json()
    assert pdp.calls == []


# 10
def test_an_iri_is_asked_once_across_node_neighbour_and_chain(monkeypatch, pdp):
    _call(monkeypatch, GRAPH)
    asked = pdp.asked()
    assert asked.count(A) == 1, "A is a captured node, a neighbour (of B) and the chain subject"
    assert len(asked) == len(set(asked))


# 11
def test_the_body_and_url_are_the_ones_engine_o_sends(monkeypatch, pdp):
    eo = pytest.importorskip("agent_fleet.ontology_service.main",
                             reason="the ontology service's imports are not installed here")
    monkeypatch.setenv("ONTOLOGY_DEFAULT_VISIBILITY", "Deny")
    monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", True)
    monkeypatch.setattr(eo, "TOPAZ_AUTHORIZER_URL", URL)
    monkeypatch.setattr(eo, "ONTOLOGY_DEFAULT_VISIBILITY", "deny")
    assert eo._can_view_class("emp-1", A) is True
    assert gw._can_view_ontology_class("emp-1", A) is True
    (eo_url, eo_kw), (gw_url, gw_kw) = pdp.calls
    assert gw_url == eo_url
    assert gw_kw["json"] == eo_kw["json"]
    assert gw_kw["timeout"] == eo_kw["timeout"]
    assert gw_kw["headers"] == eo_kw["headers"]


# 12
def test_each_env_name_and_default_is_the_one_engine_o_reads(monkeypatch, pdp):
    for k in ("TOPAZ_AUTHORIZER_URL", "TOPAZ_URL", "ONTOLOGY_DEFAULT_VISIBILITY"):
        monkeypatch.delenv(k, raising=False)

    def one():
        pdp.calls.clear()
        gw._can_view_ontology_class("emp-1", A)
        url, kw = pdp.calls[0]
        return url, kw["json"]["resource_context"]["default_visibility"]

    assert one() == ("http://topaz-svc:8383/api/v2/authz/is", "releasable")
    monkeypatch.setenv("TOPAZ_URL", "http://alt.test")
    assert one()[0] == "http://alt.test/api/v2/authz/is"
    monkeypatch.setenv("TOPAZ_AUTHORIZER_URL", URL)
    assert one()[0] == f"{URL}/api/v2/authz/is"
    monkeypatch.setenv("ONTOLOGY_DEFAULT_VISIBILITY", "DENY")
    assert one()[1] == "deny"
    def check():
        pdp.hidden = set()
        pdp.calls.clear()
        gw._can_view_ontology_class("emp-1", A)
        assert len(pdp.calls) == 1
        pdp.hidden = {A}
        assert gw._can_view_ontology_class("emp-1", A) is False
        pdp.hidden = set()

    for val in ("true", "1", "yes", "TRUE", "false", "0", "no", ""):
        monkeypatch.setenv("ENABLE_AGENTIC_AUTH", val)
        check()
    monkeypatch.delenv("ENABLE_AGENTIC_AUTH", raising=False)
    check()


# 13
def test_the_identity_sent_is_the_authz_id_not_the_email(monkeypatch, pdp):
    _call(monkeypatch, GRAPH, user="  emp-77 ")
    assert pdp.calls
    for _url, kw in pdp.calls:
        assert kw["json"]["identity_context"]["identity"] == "emp-77"
        assert kw["json"]["resource_context"]["user_id"] == "emp-77"
        assert "example.com" not in repr(kw["json"])


def test_an_empty_iri_is_a_no_and_a_defect_is_a_no(monkeypatch, pdp):
    assert gw._can_view_ontology_class("emp-1", "") is False
    pdp.body = {"decisions": []}
    assert gw._can_view_ontology_class("emp-1", A) is False
