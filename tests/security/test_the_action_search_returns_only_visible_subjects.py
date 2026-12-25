"""`/search_predicates` returns an action only when the caller may see every class it names.

saf's ruling (2026-12-25): a row goes back only if the caller may view the class it takes and the
class it returns, by the check `/resolve` applies, and a row that carries no domain is still held.

The search is a double; the check is the real `_can_view_class`, with only its HTTP call replaced,
so its three answers (yes, no, cannot say) arrive the way the authorizer gives them.
"""
from __future__ import annotations

import asyncio

import httpx
import pytest
from fastapi.testclient import TestClient

from agent_fleet.ontology_service import main as eo
from tests._helpers import verified_caller

BOB = "bob@example.com"
BODY = "someone.else@example.com"
OPEN, SHUT, ALSO_OPEN = "http://x/onto#Open", "http://x/onto#Shut", "http://x/onto#AlsoOpen"
OUT = "http://x/onto#Out"


def _row(verb, subject, score, domains=("MAINTENANCE",), output=OUT):
    return {"input_uri": subject, "verb_type": "read", "verb_iri": "mesh:" + verb, "endpoint": "http://e/" + verb,
            "output_uri": output, "owner_persona": "p", "domains": list(domains),
            "cost_class": "low", "requires_human_approval": False, "score": score}


ROWS = [_row("shutFirst", SHUT, 0.95), _row("openOne", OPEN, 0.9), _row("shutAnywhere", SHUT, 0.8, domains=()),
        _row("openTwo", OPEN, 0.7), _row("openThree", ALSO_OPEN, 0.6)]
WITHOUT_SHUT = [r for r in ROWS if r["input_uri"] != SHUT]


class Rig:
    def __init__(self, monkeypatch):
        self.rows, self.asked, self.decisions = list(ROWS), [], []
        self.answer = lambda iri: httpx.Response(200, json={"decisions": [{"decision": "allowed", "is": iri != SHUT}]})
        self.caller = verified_caller.install(monkeypatch, eo, BOB, ["MAINTENANCE"])
        rig = self

        class _Weaviate:
            class collections:
                @staticmethod
                def exists(name):
                    return True

        async def _search(query, entitled_domains, limit=10, user_email="", verb_iris=None, renderers=False):
            return [dict(r) for r in rig.rows]

        def _again(query, entitled_domains, limit=10, verb_iris=None, without=None, vector=(), renderers=False):
            """The listing, and the search that leaves out the rows it is told of."""
            return [dict(r, id=str(i)) for i, r in enumerate(rig.rows) if str(i) not in (without or [])]

        def _post(url, **kw):
            seen = kw["json"]["resource_context"]
            rig.asked.append((seen["user_id"], seen["iri"]))
            got = rig.answer(seen["iri"])
            got.request = httpx.Request("POST", url)
            return got

        monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", True)
        monkeypatch.setattr(eo, "_WEAVIATE_CLIENT", _Weaviate())
        monkeypatch.setattr(eo, "predicate_hybrid_search", _search)
        monkeypatch.setattr(eo, "_predicate_hybrid_search_sync", _again)
        monkeypatch.setattr(eo, "_question_vector", lambda _q: None)
        monkeypatch.setattr(eo.httpx, "post", _post)
        monkeypatch.setattr(eo, "_emit_routing_decision", lambda **k: rig.decisions.append(k))
        self.client = TestClient(eo.app)

    def post(self, **body):
        self.asked.clear()
        self.decisions.clear()
        return self.client.post("/search_predicates", json={
            "query": "q", "entitled_domains": ["MAINTENANCE"], "user_email": BODY, **body})

    def verbs(self):
        r = self.post()
        assert r.status_code == 200, r.text
        return [c["verb_iri"] for c in r.json()["candidates"]]


@pytest.fixture()
def rig(monkeypatch):
    return Rig(monkeypatch)


def test_only_rows_on_a_visible_subject_go_back_in_the_order_found(rig):
    assert rig.verbs() == ["mesh:openOne", "mesh:openTwo", "mesh:openThree"]


def test_a_row_with_no_domain_is_still_held_by_its_class(rig):
    rig.rows = [_row("shutAnywhere", SHUT, 0.8, domains=()), _row("openAnywhere", OPEN, 0.7, domains=())]
    assert rig.verbs() == ["mesh:openAnywhere"]


def test_each_class_is_asked_once_for_the_verified_caller(rig):
    rig.post()
    assert sorted(rig.asked) == [(BOB, ALSO_OPEN), (BOB, OPEN), (BOB, OUT), (BOB, SHUT)]


@pytest.mark.parametrize("left", [WITHOUT_SHUT, []], ids=["some left", "none left"])
def test_the_reply_and_the_routing_row_are_those_of_a_store_without_the_row(rig, left):
    def _seen():
        reply = rig.post(request_id="r1")
        (row,) = rig.decisions
        return reply.status_code, reply.json(), {k: v for k, v in row.items() if not k.endswith("_ms")}

    rig.rows = left + [r for r in ROWS if r["input_uri"] == SHUT]
    held = _seen()
    rig.rows = list(left)
    assert held == _seen()
    assert held[0] == 200 and held[1]["found"] is bool(left)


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
    assert rig.decisions == []


def test_a_row_whose_output_class_is_withheld_does_not_go_back(rig):
    rig.rows = [_row("givesShut", OPEN, 0.9, output=SHUT), _row("openOne", OPEN, 0.8),
                _row("givesShutAnywhere", ALSO_OPEN, 0.7, domains=(), output=SHUT)]
    assert rig.verbs() == ["mesh:openOne"]


def test_a_row_that_names_no_output_class_is_held_by_its_input_alone(rig):
    rig.rows = [_row("openOne", OPEN, 0.9, output=""), _row("shutOne", SHUT, 0.8, output="")]
    assert rig.verbs() == ["mesh:openOne"]
    assert sorted(rig.asked) == [(BOB, OPEN), (BOB, SHUT)]


def test_the_log_gives_a_count_and_no_class(rig, caplog):
    caplog.set_level("INFO", logger=eo.__name__)
    rig.post()
    (line,) = [r.getMessage() for r in caplog.records if "withheld" in r.getMessage()]
    assert line == "search_predicates: 2 registration(s) not offered, class withheld"
    caplog.clear()
    rig.rows = list(WITHOUT_SHUT)
    rig.post()
    assert not [r for r in caplog.records if "withheld" in r.getMessage()]


@pytest.mark.parametrize("nameless", ["", None])
def test_a_row_that_names_no_subject_does_not_go_back(rig, nameless):
    rig.rows = [_row("nameless", nameless, 0.9), _row("openOne", OPEN, 0.8)]
    assert rig.verbs() == ["mesh:openOne"]
    assert sorted(rig.asked) == [(BOB, OPEN), (BOB, OUT)]


def test_an_answer_that_holds_no_decision_is_a_no(rig):
    rig.answer = lambda iri: httpx.Response(200, json={"decisions": []})
    assert rig.verbs() == []


def test_nothing_found_asks_nothing(rig):
    rig.rows = []
    assert rig.verbs() == [] and rig.asked == []


def test_with_the_flag_off_nothing_is_asked_and_every_row_goes_back(rig, monkeypatch):
    monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", False)
    rig.rows = [*ROWS, _row("nameless", "", 0.5)]
    assert rig.verbs() == [r["verb_iri"] for r in rig.rows]
    assert rig.asked == []


def test_the_route_and_the_input_declared_pool_ask_through_one_function(rig, monkeypatch):
    callers = []
    real = eo._ClassView.viewable

    async def _spy(self, uris):
        callers.append(self._caller)
        return await real(self, uris)

    monkeypatch.setattr(eo._ClassView, "viewable", _spy)
    rig.post()
    of_the_route = len(callers)
    asyncio.run(eo._input_declared_pool(eo.ResolveRequest(query="q", user_email=BOB), ["MAINTENANCE"]))
    assert 0 < of_the_route < len(callers) and set(callers) == {BOB}
