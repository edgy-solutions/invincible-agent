"""A re-run reuses the original answer's presentation and never asks a model (ruled 12-06).

THE SEAL. It drives the REAL `/orchestrate` re-run route (setting on) against the REAL presentation
agent's `render_ui` in-process: the gateway's `/render_ui` POST is routed to it. Engine dispatch and
the answer store are the doubles of `test_rerun_route.py`. Every model entry is a sentinel that
records the access and raises: the PA's `b`, and any outbound (non-loopback) socket. The gateway
imports no BAML or LLM client (grep'd: none), so the PA's `b` and the socket are the whole surface.

Cases: (a) a model-free archetype of each family is applied with zero model calls; (b) one that needs
a model fails `presentation_needs_model` with zero calls; (c) an original with no archetype or two is
refused 422 before any dispatch or render. The CONTROL drives `/render_ui` without `no_model` on (b)'s
data and the sentinel DOES record a call, so it can fire.

Run: uv run pytest tests/routing/test_a_rerun_asks_no_model.py -q
"""
from __future__ import annotations

import importlib
import json
import socket
import sys
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException, Response

import iagent.gateway as gw
from iagent import direct_dispatch as dd
from tests.routing.test_rerun_route import (  # noqa: F401 -- the fixture and its doubles
    _OLD, _HttpReq, _Resp, _User, h,
)

_STUBS = ("baml_client", "baml_client.types", "baml_client.type_builder")
_MAIN = "agent_fleet.presentation_agent.main"

_FLAT = {"summary": "s", "slot": "period", "disposition": "ask"}
_PROJECTED = {"summary": "s", "rows": [{"period": "2026-01", "value": 1}]}
_EDGELESS = {"summary": "nothing upstream",
             "structured_data": {"outcome": "no_match", "match_count": 0, "asset_label": "A"}}
_CHART = {"summary": "s", "data": [{"name": "a", "value": 1}, {"name": "b", "value": 2}]}


@pytest.fixture(scope="module")
def m():
    mp = pytest.MonkeyPatch()
    for n in _STUBS:
        mp.setitem(sys.modules, n, MagicMock())
    mp.delitem(sys.modules, _MAIN, raising=False)
    mod = importlib.import_module(_MAIN)
    mp.setitem(sys.modules, _MAIN, mod)
    try:
        yield mod
    finally:
        mp.undo()


class _Sentinel:
    """Stands where a model client stands: every access is recorded, then refused."""
    def __init__(self, calls): self._calls = calls
    def __getattr__(self, name):
        self._calls.append(name)
        raise AssertionError(f"a model was asked: {name}")


@pytest.fixture
def pa(h, m, monkeypatch):
    calls: list = []
    monkeypatch.setattr(m, "b", _Sentinel(calls))
    real_connect = socket.socket.connect

    def _connect(self, address, *a, **k):
        host = address[0] if isinstance(address, tuple) else address
        if host not in ("127.0.0.1", "::1", "localhost"):
            calls.append(f"socket:{host}")
            raise OSError("outbound socket blocked")
        return real_connect(self, address, *a, **k)
    monkeypatch.setattr(socket.socket, "connect", _connect)

    h["render_bodies"] = []

    class _Client:
        def __init__(self, *a, **k): ...
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, url, *a, **k):
            h["posts"].append(str(url))
            if "route_intent" in str(url):
                raise RuntimeError("route_intent called")
            if "render_ui" not in str(url):
                return _Resp({"type": "CARD"})
            body = k["json"]
            h["render_bodies"].append(body)
            response = Response()
            payload = await m.render_ui(m.RenderRequest(**body), response)

            class _R:
                headers = response.headers
                def raise_for_status(self): ...
                def json(self): return payload
            return _R()
    monkeypatch.setattr(gw.httpx, "AsyncClient", _Client)
    h["calls"], h["pa"] = calls, m
    return h


async def _rerun(h, original, engine_body):
    h["stored_components"] = original
    h["engine_body"] = engine_body
    resp = await h["orch"]()
    return "".join([c async for c in resp.body_iterator])


# -- (a) a model-free archetype of each family: applied, zero model calls, same archetype --------

@pytest.mark.parametrize("archetype,engine,expect", [
    ("ELICITATION", _FLAT, "ELICITATION"),                  # flat
    ("PERIOD_SERIES", _PROJECTED, "PERIOD_SERIES"),         # projected
    ("KNOWLEDGE_DOCUMENT", _EDGELESS, "KNOWLEDGE_DOCUMENT"),  # the deterministic document
    # An original PROCESS_TOPOLOGY re-run on edgeless data degrades to the document, as the PA
    # always has (ADR-0030 rule 2): it is model-free, and the card's archetype is the document's.
    ("PROCESS_TOPOLOGY", _EDGELESS, "KNOWLEDGE_DOCUMENT"),
])
@pytest.mark.asyncio
async def test_a_model_free_archetype_is_applied_with_zero_model_calls(pa, archetype, engine, expect):
    await _rerun(pa, [{"archetype": archetype}], engine)
    assert pa["calls"] == []
    assert pa["bundles"][-1]["outcome"] == "applied"
    assert pa["render_bodies"][-1]["archetype"] == archetype
    assert pa["render_bodies"][-1]["no_model"] is True
    new = pa["bundles"][-1]["rendered_output"]["components"]
    assert [c["archetype"] for c in new] == [expect]


# -- (b) an archetype that needs a model: failed, cause, zero model calls, not retryable --------

@pytest.mark.asyncio
async def test_an_archetype_that_needs_a_model_fails_presentation_needs_model(pa):
    blob = await _rerun(pa, [{"archetype": "CHART_WIDGET"}], _CHART)
    assert pa["calls"] == []
    b = pa["bundles"][-1]
    assert b["outcome"] == "failed" and b["status"] == "failed" and b["rendered_output"] is None
    assert b["resolved_intent"]["failure_cause"]["exception"] == "presentation_needs_model"
    assert '"cause": "presentation_needs_model"' in blob and '"retryable": false' in blob
    assert "render_ui_failed" not in blob and "final_payload" not in blob


# -- (c) not reusable: 422 before any dispatch or render --------------------------------------

@pytest.mark.parametrize("original,which", [
    ([{"title": "no archetype"}, {"archetype": ""}], "no presentation"),
    ([{"archetype": "CHART_WIDGET"}, {"archetype": "KNOWLEDGE_DOCUMENT"}], "more than one"),
])
@pytest.mark.asyncio
async def test_an_original_without_exactly_one_archetype_is_not_reusable(pa, original, which):
    pa["stored_components"] = original
    with pytest.raises(HTTPException) as ei:
        await pa["orch"]()
    assert ei.value.status_code == 422 and ei.value.detail["cause"] == "presentation_not_reusable"
    assert which in ei.value.detail["message"]
    assert pa["dispatch"] == [] and pa["render_bodies"] == [] and pa["bundles"] == []
    assert pa["stream_reached"] == [] and pa["calls"] == []


@pytest.mark.asyncio
async def test_two_components_of_one_archetype_are_reusable(pa):
    await _rerun(pa, [{"archetype": "PERIOD_SERIES"}, {"archetype": "PERIOD_SERIES"}], _PROJECTED)
    assert pa["bundles"][-1]["outcome"] == "applied" and pa["calls"] == []


# -- the control: the sentinel can fire ---------------------------------------------------------

@pytest.mark.asyncio
async def test_control_render_ui_without_no_model_on_b_data_does_record_a_model_call(pa):
    body = {"raw_data": [{"persona": "P", "route_status": "matched", "expert_response": _CHART}],
            "user_persona": "P", "archetype": "CHART_WIDGET"}
    async with gw.httpx.AsyncClient() as client:
        try:
            await client.post("http://pa/render_ui", json=body)
        except Exception:  # noqa: BLE001 -- the sentinel raised through every fallback
            pass
    assert "RenderAsChart" in pa["calls"]


@pytest.mark.asyncio
async def test_control_the_same_body_with_no_model_records_nothing_and_refuses(pa, m):
    body = {"raw_data": [{"persona": "P", "route_status": "matched", "expert_response": _CHART}],
            "user_persona": "P", "archetype": "CHART_WIDGET", "no_model": True}
    async with gw.httpx.AsyncClient() as client:
        r = await client.post("http://pa/render_ui", json=body)
    assert pa["calls"] == []
    assert r.headers["X-Presentation-Path"] == m.PRESENTATION_PATH_NO_MODEL_REFUSED
    assert r.json() == {"components": [], "refused": "presentation_needs_model"}


@pytest.mark.asyncio
async def test_a_non_loopback_socket_is_recorded_and_refused(pa):
    with pytest.raises(OSError):
        socket.socket().connect(("203.0.113.9", 80))
    assert pa["calls"] == ["socket:203.0.113.9"]


# -- the pick's body is unchanged; the PA is unchanged with both fields absent ------------------

@pytest.mark.asyncio
async def test_a_picks_render_body_carries_neither_archetype_nor_no_model(pa):
    outcome = dd.DirectOutcome(
        kind=dd.ROUTED, engine_response=_PROJECTED, predicate={"verb_iri": "v", "owner_persona": "P"})
    bundle = {"question_text": "q", "resolved_intent": {}}
    try:
        _ = [e async for e in gw._stream_direct_outcome(
            outcome=outcome, bundle=bundle, session_id="s", frontend_id="fe", user_persona="P")]
    except Exception:  # noqa: BLE001 -- a mutant may break the tail; the body is the claim
        pass
    (body,) = pa["render_bodies"]
    assert "archetype" not in body and "no_model" not in body
    assert set(body) == {"raw_data", "user_persona", "persona", "output_uri", "frontend_id",
                         "frontend_version"}


@pytest.mark.asyncio
async def test_a_rerun_render_body_is_a_picks_plus_exactly_archetype_and_no_model(pa):
    await _rerun(pa, [{"archetype": "PERIOD_SERIES"}], _PROJECTED)
    (body,) = pa["render_bodies"]
    assert set(body) == {"raw_data", "user_persona", "persona", "output_uri", "frontend_id",
                         "frontend_version", "archetype", "no_model"}


@pytest.mark.asyncio
async def test_the_pa_with_both_fields_absent_is_unchanged(m):
    assert m.RenderRequest(raw_data=[]).archetype is None
    assert m.RenderRequest(raw_data=[]).no_model is False
    raw = [{"persona": "P", "route_status": "matched", "expert_response": _PROJECTED}]
    r1, r2 = Response(), Response()
    a = await m.render_ui(m.RenderRequest(raw_data=raw, output_uri="x:Y", user_persona="P"), r1)
    b = await m.render_ui(m.RenderRequest(
        raw_data=raw, output_uri="x:Y", user_persona="P", archetype=None, no_model=False), r2)
    assert json.dumps(a, sort_keys=True, default=str) == json.dumps(b, sort_keys=True, default=str)
    assert r1.headers.get("X-Presentation-Path") == r2.headers.get("X-Presentation-Path")


# -- #707 ask 1: a stored archetype with NO hardened renderer is refused, not sent to a model -----
# "TIMELINE_CARD" is in neither the flat nor the projected set and has no renderer, so render_ui
# reaches its DesignUI fallback; with no_model that call must hit the sentinel's refusal.

@pytest.mark.asyncio
async def test_an_archetype_with_no_hardened_renderer_is_refused_with_zero_model_calls(pa):
    blob = await _rerun(pa, [{"archetype": "TIMELINE_CARD"}], _PROJECTED)
    assert pa["calls"] == []
    b = pa["bundles"][-1]
    assert b["outcome"] == "failed" and b["status"] == "failed" and b["rendered_output"] is None
    assert b["resolved_intent"]["failure_cause"]["exception"] == "presentation_needs_model"
    assert '"cause": "presentation_needs_model"' in blob


# -- #707 ask 2: the stored archetype is fixed; a payload-declared shape never re-selects it -----

@pytest.mark.asyncio
async def test_a_declared_shape_naming_another_archetype_does_not_reselect(pa):
    body = dict(_PROJECTED, render={"shape": "ELICITATION"})
    await _rerun(pa, [{"archetype": "PERIOD_SERIES"}], body)
    assert pa["calls"] == []
    b = pa["bundles"][-1]
    assert b["outcome"] == "applied"
    out = b["rendered_output"]
    assert [c["archetype"] for c in out["components"]] == ["PERIOD_SERIES"]
    assert out["presentation_provenance"] == {
        "presentation_source": "rerun", "selection_basis": "fixed-archetype"}
