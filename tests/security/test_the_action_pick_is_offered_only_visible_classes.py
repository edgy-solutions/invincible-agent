"""`/classify_predicate` puts an action to the model only when the caller may see every class it names.

saf's ruling (2026-12-25): the rule `/search_predicates` follows, by the same function. A listing finds
the withheld rows and the one search leaves them out, so the prompt, the reply and the audit row are
those of a store that never had them. A row the listing missed is cut after the search.

The listing, the search, the model and the ancestor walk are doubles; the check is the real `_can_view_class`,
with only its HTTP call replaced, so its three answers (yes, no, cannot say) arrive the way the
authorizer gives them.
"""
from __future__ import annotations

import types

import httpx
import pytest
from fastapi.testclient import TestClient

from agent_fleet.ontology_service import main as eo
from tests._helpers import verified_caller

BOB = "bob@example.com"
BODY = "someone.else@example.com"
OPEN, SHUT, OUT = "http://x/onto#Open", "http://x/onto#Shut", "http://x/onto#Out"


def _row(verb, subject=OPEN, score=0.5, domains=("MAINTENANCE",), output=OUT):
    return {"input_uri": subject, "verb_type": "read", "verb_iri": "mesh:" + verb, "endpoint": "http://e/" + verb,
            "output_uri": output, "owner_persona": "p", "domains": list(domains), "description": "does " + verb,
            "cost_class": "low", "requires_human_approval": False, "score": score,
            "id": f"{verb}|{subject}|{output}"}


WITHHELD = [_row("takesShut", SHUT, 0.95), _row("givesShut", score=0.85, output=SHUT),
            _row("shutAnywhere", SHUT, 0.8, domains=())]
KEPT = [_row("openOne", score=0.9), _row("openTwo", score=0.7)]
ROWS = [WITHHELD[0], KEPT[0], *WITHHELD[1:], KEPT[1]]
ALL = [r["verb_iri"] for r in ROWS]


class _Enum:
    def __init__(self):
        self.shown, self.Predicate = {}, self

    def add_value(self, iri):
        return types.SimpleNamespace(description=lambda text: self.shown.__setitem__(iri, text))


class Rig:
    def __init__(self, monkeypatch, listed):
        self.rows, self.asked, self.audit, self.prompts, self.unoffered = list(ROWS), [], [], [], frozenset()
        self.pick = "mesh:openTwo"
        self.answer = lambda iri: httpx.Response(200, json={"decisions": [{"decision": "allowed", "is": iri != SHUT}]})
        verified_caller.install(monkeypatch, eo, BOB, ["MAINTENANCE"])
        rig = self

        def _found(verb_iris):
            return [dict(r) for r in rig.rows if verb_iris is None or r["verb_iri"] in verb_iris]

        def _listing(query, entitled_domains, verb_iris=None, vector=(), renderers=False):
            return [r for r in _found(verb_iris) if listed or SHUT not in (r["input_uri"], r["output_uri"])]

        async def _search(query, entitled_domains, limit=10, user_email="", verb_iris=None, without=None, vector=()):
            rig.left_out = list(without or [])
            return [r for r in _found(verb_iris) if r["id"] not in rig.left_out]

        async def _chain(subject_uri, *a, **k):
            return types.SimpleNamespace(outcome="answered", detail="", rows=[{"uri": subject_uri, "hops": 0}])

        async def _unoffered(*a):
            return rig.unoffered

        class _Model:
            async def ClassifyPredicate(self, **kw):
                rig.prompts.append({**kw, "baml_options": kw["baml_options"]["tb"].shown})
                return types.SimpleNamespace(resolved_verb_iri=rig.pick, confidence_score=0.8, reasoning="fits")

        def _post(url, **kw):
            seen = kw["json"]["resource_context"]
            rig.asked.append((seen["user_id"], seen["iri"]))
            got = rig.answer(seen["iri"])
            got.request = httpx.Request("POST", url)
            return got

        monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", True)
        monkeypatch.setattr(eo, "_question_vector", lambda query: None)
        monkeypatch.setattr(eo, "_predicate_registrations_sync", _listing)
        monkeypatch.setattr(eo, "predicate_hybrid_search", _search)
        monkeypatch.setattr(eo, "_get_subject_ancestor_chain", _chain)
        monkeypatch.setattr(eo, "_read_unoffered", _unoffered)
        monkeypatch.setattr(eo, "TypeBuilder", _Enum)
        monkeypatch.setattr(eo, "b", _Model())
        monkeypatch.setattr(eo.httpx, "post", _post)
        monkeypatch.setattr(eo, "_emit_routing_decision", lambda **k: rig.audit.append(k))
        self.client = TestClient(eo.app)

    def post(self, **body):
        for seen in (self.asked, self.audit, self.prompts):
            seen.clear()
        return self.client.post("/classify_predicate", json={
            "query": "q", "request_id": "r1", "entitled_domains": ["MAINTENANCE"], "user_email": BODY, **body})

    def everything(self, **body):
        """What the caller gets, what the model is sent and what the audit keeps, timings aside."""
        reply = self.post(**body)
        (row,) = self.audit
        return reply.status_code, reply.json(), [dict(p) for p in self.prompts], {
            k: v for k, v in row.items() if not k.endswith("_ms")}


@pytest.fixture(params=[True, False], ids=["listed", "missed by the listing"])
def rig(monkeypatch, request):
    return Rig(monkeypatch, request.param)


LISTED = {"subject_uri": OPEN, "compatible_verb_iris": ALL}
BODIES = pytest.mark.parametrize("body", [{}, LISTED], ids=["subject unknown", "verbs listed"])


@BODIES
def test_the_model_is_offered_only_actions_on_visible_classes(rig, body):
    r = rig.post(**body)
    assert r.status_code == 200, r.text
    (prompt,) = rig.prompts
    assert list(prompt["baml_options"]) == ["mesh:openOne", "mesh:openTwo", "UNKNOWN"]
    assert r.json()["candidate_verb_iris"] == ["mesh:openOne", "mesh:openTwo"]
    assert r.json()["resolved_verb_iri"] == "mesh:openTwo"


@BODIES
@pytest.mark.parametrize("left", [KEPT, []], ids=["some left", "none left"])
def test_reply_prompt_and_audit_row_are_those_of_a_store_without_the_row(rig, body, left):
    rig.rows = [WITHHELD[0], *left, *WITHHELD[1:]]
    held = rig.everything(**body)
    rig.rows = list(left)
    assert held == rig.everything(**body)
    assert held[0] == 200 and held[1]["classify_called"] is bool(left) and len(held[2]) == bool(left)


def test_a_withheld_action_that_is_also_not_offered_is_not_named(rig):
    rig.unoffered = frozenset({"mesh:takesShut", "mesh:openOne"})
    assert rig.post().json()["not_offered_verb_iris"] == ["mesh:openOne"]


def test_an_action_registered_on_two_classes_is_offered_through_the_visible_one(rig):
    rig.rows = [_row("both", SHUT, 0.9), _row("both", OPEN, 0.4)]
    rig.pick = "mesh:both"
    assert rig.post().json()["predicate"]["input_uri"] == OPEN
    assert SHUT not in str(rig.prompts)


def test_each_class_is_asked_once_for_the_verified_caller(rig):
    rig.post()
    assert sorted(rig.asked) == [(BOB, OPEN), (BOB, OUT), (BOB, SHUT)]


def test_a_row_that_names_no_input_class_is_not_offered_and_no_output_class_is_fine(rig):
    rig.rows = [_row("nameless", ""), _row("openTwo", output="")]
    assert rig.post().json()["candidate_verb_iris"] == ["mesh:openTwo"]


def _refused(iri):
    raise httpx.ConnectError("no route")


@BODIES
@pytest.mark.parametrize("answer", [
    _refused,
    lambda iri: httpx.Response(500),
    lambda iri: httpx.Response(200, json={"decisions": "no"}),
    lambda iri: httpx.Response(200, json={"decisions": [{"decision": "allowed", "is": True}]})
    if iri == OPEN else httpx.Response(503),
], ids=["unreachable", "error status", "unreadable answer", "one class unanswered"])
def test_an_authorizer_that_cannot_answer_is_a_503_with_one_audit_row_and_no_model_call(rig, body, answer):
    rig.answer = answer
    r = rig.post(**body)
    assert r.status_code == 503 and r.json()["detail"]["error"] == "authorization_unavailable"
    assert rig.prompts == []
    (row,) = rig.audit
    assert (row["fallback_reason"], row["classifier_reasoning"]) == ("authorizer_unavailable", "_AuthorizerOutage")
    assert row["candidates_raw"] == [] and row["picked_verb"] is None and row["user_id"] == BOB


def test_nothing_found_asks_nothing(rig):
    rig.rows = []
    assert rig.post().json()["classify_called"] is False and rig.asked == []


def test_with_the_flag_off_nothing_is_asked_and_every_action_is_offered(rig, monkeypatch):
    monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", False)
    rig.rows = [*ROWS, _row("nameless", "")]
    assert rig.post().json()["candidate_verb_iris"] == [r["verb_iri"] for r in rig.rows]
    assert rig.asked == []


def test_both_routes_hold_their_rows_through_one_function(rig, monkeypatch):
    calls = []
    real = eo._visible_predicate_search

    async def _spy(query, view, *, route, **kw):
        got = await real(query, view, route=route, **kw)
        calls.append((route, [r["verb_iri"] for r in got]))
        return got

    monkeypatch.setattr(eo, "_visible_predicate_search", _spy)
    monkeypatch.setattr(eo, "_WEAVIATE_CLIENT", types.SimpleNamespace(
        collections=types.SimpleNamespace(exists=lambda name: True)))
    rig.post()
    rig.client.post("/search_predicates", json={"query": "q", "entitled_domains": ["MAINTENANCE"]})
    kept = [r["verb_iri"] for r in KEPT]
    assert calls == [("classify_predicate", kept), ("search_predicates", kept)]


@BODIES
def test_the_search_is_told_which_rows_to_leave_out(monkeypatch, body):
    rig = Rig(monkeypatch, True)
    rig.post(**body)
    assert sorted(rig.left_out) == sorted(r["id"] for r in WITHHELD)
