"""An explain question about a documentation page, from the supervisor to engine E's answer, with no model asked.

Built like `test_a_manual_question_reaches_its_walk_with_no_model.py`: `execute_subtask` runs as it is, and
its HTTP hops are answered by the real apps, engine O's `/fill_slots` and engine E's `/query_graph`, with
engine E's three switches on. The stores are doubles: the pieces are the rows doc-tools' writer makes, each
naming its page. The action and the page are GIVEN, by the `_classify_route` stub, as engine O would hand
them over: picking an action asks a model today.

TWO ACTIONS, AND ONLY ONE ASKS NO MODEL.
* The manuals action, as engine E registers it. It has no parameter to fill, so nothing is asked.
* `explain`, as the docs engine registers it, WITH ITS ADDRESS CHANGED to engine E's. It declares a required
  `subject`, and engine O asks a model to fill it before the action is dispatched, though the page is known
  by then. Engine E asks none. The last test holds that, so the day it changes is seen.
Nothing in production sends either of them to engine E about a page yet: the manuals action is registered
for no page, and `explain` names the docs engine. One registration for both engines is a later change.

Run: uv run --frozen --extra agent-fleet python -m pytest tests/routing/test_an_explain_question_about_a_page_asks_no_model.py -q
"""
from __future__ import annotations

import asyncio
import importlib
import json
import types
from urllib.parse import urlsplit

import pytest
import requests

from src.iagent.defs import dynamic_supervisor as ds
from tests.docs.test_the_stored_piece_reader import PAGE, TERM, TOP, StoredPieces, on_a_page
from tests.routing import test_a_manual_question_reaches_its_walk_with_no_model as manuals
from tests.test_engine_e_manual_question import ANN, desk, engine, main  # noqa: F401  (fixtures)

from fastapi.testclient import TestClient  # noqa: E402

import agent_fleet.neo4j_expert.manual_routing as mr  # noqa: E402
import agent_fleet.neo4j_expert.manual_walks as mw  # noqa: E402
import agent_fleet.ontology_service.main as eo  # noqa: E402
from agent_fleet.ontology_service.doc_pages import DOCPAGE_CLASS  # noqa: E402

ROUTE, VERB = manuals.ROUTE, "mesh:explain"


def _explain(monkeypatch) -> dict:
    """The explain action as the docs engine registers it, at engine E's address instead of its own."""
    docs, rows = importlib.import_module("agent_fleet.docs_agent.main"), []
    monkeypatch.setenv("MESH_REGISTER_ON_STARTUP", "true")
    for name in ("agent_fleet.utils.mesh_registration", "utils.mesh_registration"):  # it tries both
        try:
            module = importlib.import_module(name)
        except ImportError:
            continue
        monkeypatch.setattr(module, "engine_mint", lambda **_k: None)
        monkeypatch.setattr(module, "register_engine_to_mesh", lambda **row: rows.append(row))

    async def start():
        async with docs.lifespan(docs.app):
            pass
    asyncio.run(start())
    [row] = [r for r in rows if r["verb"] == VERB]
    assert row["input_uri"] in ("mesh:DocPage", DOCPAGE_CLASS) and urlsplit(row["endpoint_url"]).path == "/explain"
    return {"verb_iri": row["verb"], "score": 0.9, "owner_persona": row.get("owner_persona") or "",
            "endpoint": f"http://engine-e.test{ROUTE}", "domains": row["domains"],
            "slots": json.dumps(row.get("slots") or [])}


@pytest.fixture
def ask(desk, monkeypatch):  # noqa: F811
    """`ask(question)` is the subtask's result. `ask.hops` are its HTTP calls, `ask.models` the models asked,
    `ask.action` the action it was routed to."""
    actions = {"manuals": manuals._registered(monkeypatch), "explain": _explain(monkeypatch)}
    hops, models = [], []

    class Models:
        def __getattr__(self, name):
            def asked(*_a, **_k):
                models.append(name)
                raise RuntimeError("no model answers here")
            return asked

    async def bound(request, **_k):
        return request, None

    async def agent_loop(*_a, **_k):
        models.append("the agent loop")
        raise RuntimeError("the agent loop does not run here")

    async def fill(*_a):
        models.append("engine E's slot filler")
        raise RuntimeError("no model answers here")

    desk.store, desk.topaz.may = StoredPieces(change=on_a_page()), {PAGE}
    monkeypatch.setattr(mw, "PIECE_STORE_WALKS_ENABLED", True)
    monkeypatch.setattr(mr, "MANUAL_QUESTIONS_ROUTED", True)
    monkeypatch.setattr(mr, "_fill", fill)
    monkeypatch.setattr(mr, "_read", lambda *_a: pytest.fail("a page's question read the titles"))
    monkeypatch.setattr(main, "run_engine", agent_loop)
    monkeypatch.setattr(eo, "b", Models())
    monkeypatch.setattr(eo, "_bound", bound)
    apps = {ROUTE: TestClient(main.app), "/fill_slots": TestClient(eo.app)}

    def post(url, json=None, **_k):
        path = urlsplit(url).path
        hops.append(path)
        assert path in apps, f"the supervisor called {path}, which this question has no need of"
        answered, reply = apps[path].post(path, json=json), requests.Response()
        reply.status_code, reply._content, reply.url = answered.status_code, answered.content, url
        return reply

    monkeypatch.setattr(ds.requests, "post", post)
    monkeypatch.setattr(ds, "_caller_token_for", lambda *_a, **_k: "")
    monkeypatch.setattr(ds, "_classify_route", lambda *_a, **_k: (ds._ROUTING_MATCHED, dict(actions[run.action]), {
        "subject_uri": DOCPAGE_CLASS, "subject_instance_id": PAGE, "subject_instance_label": "Restore the build cache"}))

    def run(question):
        config = ds.SupervisorQueryConfig(user_query=question, thread_id="th", user_email=ANN,
                                          user_persona="MECHANIC", entitled_domains=["MAINTENANCE"])
        return ds.execute_subtask.compute_fn.decorated_fn(manuals._Context(), config, {"sub_query": question})
    run.hops, run.models, run.action = hops, models, "manuals"
    return run


@pytest.mark.parametrize("question, leg, aspects, subjects", [
    ("Explain the restore page", "explain", ["contents"], [TOP]),
    ("What is in the restore page?", "rule", ["contents"], [TOP]),
    ("What is the meaning of warm copy?", "rule", ["meaning"], [TERM]),
    ("What is a warm copy?", "explain", ["meaning", "contents"], [TERM, TOP]),
], ids=["explain-contents", "cued-contents", "cued-meaning", "explain-asks-which"])
def test_a_page_is_explained_from_its_pieces_and_no_model_is_asked(desk, ask, question, leg, aspects, subjects):  # noqa: F811
    result = ask(question)
    assert ask.models == []
    assert ask.hops[-1] == ROUTE and ask.hops.count(ROUTE) == 1
    assert desk.searched == []  # a search asks the embedding model
    assert {(a["subject_id"], a["object_id"]) for a in desk.topaz.asked} == {(ANN, PAGE)}

    reply, straight = result["expert_response"], desk.put(aspects, subjects).json()
    assert straight["outcome"] == ("answered" if len(subjects) == 1 else "choose")
    assert reply["manual"] == {"outcome": straight["outcome"], "aspect_leg": leg, "ask": straight.get("ask")}
    assert {k: reply[k] for k in ("summary", "sources", "notice")} == {
        k: straight["answer"][k] for k in ("summary", "sources", "notice")}
    assert result["disposition"] == "route" and result["route_status"] == "matched"


def test_a_page_she_may_not_read_is_not_answered_and_is_not_named(desk, ask):  # noqa: F811
    desk.topaz.may = set()
    result = ask("Explain the restore page")
    assert result["expert_response"]["manual"]["outcome"] == "nothing" and ask.models == []
    assert TOP not in json.dumps(result["expert_response"]) and PAGE not in json.dumps(result["expert_response"])


def test_a_model_that_is_asked_is_seen(ask):
    """The control: `models == []` above says something only if a call would have been counted."""
    ask("Tell me about the restore page")
    assert ask.models == ["engine E's slot filler"]


def test_explain_as_it_is_registered_asks_one_model_in_engine_o_and_none_in_engine_e(desk, ask, monkeypatch):  # noqa: F811
    """Its `subject` is filled by a model call before the dispatch. The page then binds by code, whatever it said."""
    class Filler:
        async def FillVerbSlots(self, **_k):
            ask.models.append("FillVerbSlots")
            return types.SimpleNamespace(slots_json="{}", confidence=0.9, reasoning="")

    async def found(_words, _memo=None):
        return {"page": {"iri": PAGE, "title": "Restore the build cache"}, "candidates": []}

    monkeypatch.setattr(eo, "b", Filler())
    monkeypatch.setattr(eo, "_match_docs_subject", found)
    ask.action = "explain"
    reply = ask("Explain the restore page")["expert_response"]
    assert reply["manual"] == {"outcome": "answered", "aspect_leg": "explain", "ask": None}
    assert reply["summary"] == desk.put(["contents"], [TOP]).json()["answer"]["summary"]
    assert ask.models == ["FillVerbSlots"] and ask.hops == ["/fill_slots", ROUTE]
