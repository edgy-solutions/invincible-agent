"""A question about a manual, from the supervisor to engine E's walk, with no model asked on the way.

`execute_subtask` runs as it is: the slots it fills, the disposition it takes, the body it posts. Its HTTP
hops are answered by the real apps: engine O's `/fill_slots` and engine E's `/query_graph`, with both of
engine E's switches on. The action, its slots and its domains are the ones engine E registers, read from
its own lifespan.

The doubles are at the edges: the manual stores and the authorizer (`desk`), the titles the store holds,
engine O's binding of the caller, and every model. THE ACTION IS GIVEN, NOT PICKED: `_classify_route` is
stubbed, because picking an action asks a model today. So this holds the choice of the aspect, not the
choice of the action.

Run: uv run --frozen --extra agent-fleet python -m pytest tests/routing/test_a_manual_question_reaches_its_walk_with_no_model.py -q
"""
from __future__ import annotations

import asyncio
import json
import types
from urllib.parse import urlsplit

import pytest
import requests

from src.iagent.defs import dynamic_supervisor as ds
from tests.test_engine_e_manual_question import ANN, PROC, desk, engine, main  # noqa: F401  (fixtures)

from fastapi.testclient import TestClient  # noqa: E402

import agent_fleet.neo4j_expert.manual_routing as mr  # noqa: E402
import agent_fleet.ontology_service.main as eo  # noqa: E402

ROUTE = "/query_graph"
VERB = "mesh:queryKnowledgeGraph"
TITLE = "Restore the cache"


class _Context:
    run_id = "run-1"
    log = types.SimpleNamespace(**dict.fromkeys(("debug", "info", "warning", "error"), lambda *a, **k: None))
    get_mapping_key = staticmethod(lambda: "task_0")
    log_event = add_output_metadata = staticmethod(lambda _said: None)


def _registered(monkeypatch) -> dict:
    """The manuals action engine E registers, as the registry would hand it to the supervisor. It is
    registered once per kind of subject, to one endpoint and with one set of slots."""
    rows = []
    monkeypatch.setattr(main, "engine_mint", lambda **_k: None)
    monkeypatch.setattr(main, "register_engine_to_mesh", lambda **row: rows.append(row))

    async def start():
        async with main.lifespan(main.app):
            pass
    asyncio.run(start())
    found = [r for r in rows if r["verb"] == VERB]
    assert {urlsplit(r["endpoint_url"]).path for r in found} == {ROUTE}
    assert len({json.dumps(r.get("slots") or []) for r in found}) == 1
    row = found[0]
    return {"verb_iri": row["verb"], "score": 0.9, "owner_persona": row["owner_persona"],
            "endpoint": row["endpoint_url"], "domains": row["domains"], "slots": json.dumps(row.get("slots") or [])}


@pytest.fixture
def ask(desk, monkeypatch):  # noqa: F811
    """`ask(question)` is the subtask's result. `ask.hops` are its HTTP calls, `ask.models` the models asked."""
    predicate, hops, models = _registered(monkeypatch), [], []

    class Models:
        def __getattr__(self, name):
            def asked(*_a, **_k):
                models.append(name)
                raise RuntimeError("no model answers here")
            return asked

    async def bound(request, **_k):
        return request, None

    monkeypatch.setattr(eo, "b", Models())
    async def agent_loop(*_a, **_k):
        models.append("the agent loop")
        raise RuntimeError("the agent loop does not run here")

    async def fill(*_a):
        models.append("engine E's slot filler")
        raise RuntimeError("no model answers here")

    monkeypatch.setattr(main, "run_engine", agent_loop)
    monkeypatch.setattr(mr, "_fill", fill)
    monkeypatch.setattr(mr, "_read", lambda _cypher, _params: [{"uri": PROC, "label": TITLE}])
    monkeypatch.setattr(mr, "MANUAL_QUESTIONS_ROUTED", True)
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
    monkeypatch.setattr(ds, "_classify_route", lambda *_a, **_k: (ds._ROUTING_MATCHED, dict(predicate), {
        "subject_uri": "http://edgy-solutions.com/ontology/mil#ProcedureDataModule",
        "subject_instance_id": PROC, "subject_instance_label": TITLE}))

    def run(question):
        config = ds.SupervisorQueryConfig(user_query=question, thread_id="th", user_email=ANN,
                                          user_persona="MECHANIC", entitled_domains=["MAINTENANCE"])
        return ds.execute_subtask.compute_fn.decorated_fn(_Context(), config, {"sub_query": question})
    run.hops, run.models = hops, models
    return run


@pytest.mark.parametrize("question, aspects", [
    ("What are the steps for Restore the cache?", ["steps"]),
    ("What tools does Restore the cache need?", ["tools"]),
    ("What warnings are there in Restore the cache?", ["warnings"]),
    ("What tools and what warnings are there in Restore the cache?", ["tools", "warnings"]),
], ids=lambda v: "-".join(v) if isinstance(v, list) else "")
def test_the_aspect_is_read_from_the_question_and_no_model_is_asked(desk, ask, question, aspects):  # noqa: F811
    result = ask(question)
    assert ask.models == []
    assert ask.hops[-1] == ROUTE and ask.hops.count(ROUTE) == 1
    assert desk.searched == []  # a search asks the embedding model

    # the route's own words, sources and notice, so nothing shown beside the answer is lost on the way
    reply, straight = result["expert_response"], desk.put(aspects, [PROC]).json()
    assert straight["outcome"] == ("answered" if len(aspects) == 1 else "choose")
    assert reply["manual"]["outcome"] == straight["outcome"] and reply["manual"]["ask"] == straight.get("ask")
    assert {k: reply[k] for k in ("summary", "sources", "notice")} == {
        k: straight["answer"][k] for k in ("summary", "sources", "notice")}
    assert result["disposition"] == "route" and result["route_status"] == "matched"


def test_a_model_that_is_asked_is_seen(ask):
    """The control: `models == []` above says something only if a call would have been counted."""
    ask("Tell me about Restore the cache")
    assert ask.models == ["engine E's slot filler"]
    ds.requests.post("http://engine-o.test/fill_slots", json={
        "query": "Tell me about the cache", "verb_iri": "mesh:aVerb", "user_email": ANN, "declarations": [
            {"name": "aspect", "type": "str", "required": True, "kind": "spoken-mandatory", "values": ["steps"]}]})
    assert ask.models == ["engine E's slot filler", "FillVerbSlots"]
