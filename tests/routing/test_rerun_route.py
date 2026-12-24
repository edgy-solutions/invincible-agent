"""Step 2, slice 3: the re-run field on POST /orchestrate, behind IAGENT_RERUN_ENABLED.

A re-run is a pick whose measure is the STORED answer's: it goes through the pick's own direct
path (`dispatch_pre_resolved`, `_stream_direct_outcome`, `/render_ui`), takes a pick's admission
(none), and never routes. The doubles record their calls; the tests read the records.

Run: uv run pytest tests/routing/test_rerun_route.py tests/routing/test_answer_controls.py -q
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest
from fastapi import HTTPException

_REPO = Path(__file__).resolve().parents[2]
for _p in (str(_REPO / "src"), str(_REPO)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import iagent.gateway as gw  # noqa: E402
from iagent import direct_dispatch as dd  # noqa: E402
from iagent import menu_blocks  # noqa: E402

_VAR = "IAGENT_RERUN_ENABLED"
_V = "mesh:finSomeMeasure"
_SUBJ = "http://example.invalid/ont#Subj"
_OLD, _NEW = "answer-old", "answer-new"
_METHOD = {"measure_id": "m1", "name": "m", "version": "1", "module_sha256": "aaa"}
_DECLS = [
    {"name": "period", "kind": "spoken-mandatory", "type": "string", "required": True,
     "values": ["FY26-Q3", "FY26-Q4"]},
    {"name": "cpi_floor", "kind": "spoken-optional", "type": "string", "values": ["0.9", "0.95"],
     "label": "CPI floor", "referent": "http://example.invalid/ont#Floor"},
]
_STORED = {"period": {"value": "FY26-Q3", "source": "spoken", "kind": "one",
                      "label": "Period", "referent": "http://example.invalid/ont#Period"},
           "cpi_floor": {"value": "0.9", "source": "picked", "kind": "one",
                         "label": "CPI floor", "referent": "http://example.invalid/ont#Floor"}}


class _Cell:
    def __init__(self, persona, domain):
        self.persona, self.domain = persona, domain


class _Ent:
    cells = [_Cell("P1", "CELL_A"), _Cell("P2", "CELL_B")]


class _User:
    entitlements = _Ent()
    id, authz_id, email, entitlement_source = "u1", "a@example.invalid", "a@example.invalid", "none"
    azp = None


class _HttpReq:
    headers: dict = {}


class _Resp:
    headers = {"X-Presentation-Path": "deterministic-document"}

    def __init__(self, body): self._b = body
    def raise_for_status(self): ...
    def json(self): return self._b


@pytest.fixture
def h(monkeypatch):
    monkeypatch.setenv(_VAR, "true")
    monkeypatch.setattr(gw, "_RERUN_ACTIVE", {})      # the per-person count starts at 0 each test
    r = {"posts": [], "bundles": [], "launch": [], "reserve": [], "verify": [], "dispatch": [],
         "stream_reached": [], "cells_offered": ["CELL_B"], "owner": True, "newest": True,
         "stored_method": _METHOD, "stored_settings": dict(_STORED), "engine_method": _METHOD,
         "stored_blocks": {}, "engine_blocks": {},
         "verbs": None, "hold": 0.0, "dispatch_raises": None, "override": None,
         "t_dispatch": None, "composed": True,
         "stored_components": [{"archetype": "CHART_WIDGET"}]}
    monkeypatch.setattr(menu_blocks, "askable", lambda: menu_blocks.AskableMeasures(
        r["composed"], [{"verb": _V, "cells": list(r["cells_offered"]), "subject": _SUBJ,
                "name": "n", "description": "d", "phrasings": [], "shape": None, "unit": None,
                "example_ask": None, "group_label": None}], []))

    class _Client:
        def __init__(self, *a, **k): ...
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False
        async def post(self, url, *a, **k):
            r["posts"].append(str(url))
            if "route_intent" in str(url):
                raise RuntimeError("route_intent called")
            return _Resp({"type": "CARD", "figures": [1, 2]})
    monkeypatch.setattr(gw.httpx, "AsyncClient", _Client)

    async def _store(bundle): r["bundles"].append(bundle)
    monkeypatch.setattr(gw, "_dispatch_answer_artifact", _store)
    monkeypatch.setattr(gw, "_accumulated_slots", lambda *a, **k: {})

    async def _launch(*a, **k):
        r["launch"].append(k)
        return None
    monkeypatch.setattr(gw, "_launch_supervisor_job", _launch)

    class _Backend:
        async def reserve(self, *a, **k): r["reserve"].append(a); return None
        async def launch(self, *a, **k): r["launch"].append(k); return None
    monkeypatch.setattr(gw, "_answer_backend", lambda *a, **k: _Backend())

    def _find(subject, domains, **kw):
        r["verify"].append(list(domains))
        verbs = r["verbs"] if r["verbs"] is not None else [{
            "verb_iri": _V, "endpoint_url": "http://engine/x", "owner_persona": "P",
            "slots": json.dumps(_DECLS), "domains": ["CELL_B"]}]
        return verbs, None
    monkeypatch.setattr(dd, "find_compatible_verbs", _find)
    monkeypatch.setattr(dd, "_VERBS_FOR_MUTANT", None, raising=False)

    def _post(endpoint, **k):
        r["engine"] = k
        body = dict(r["engine_body"]) if r.get("engine_body") else {"data": [1]}
        if r["engine_method"] is not None:
            body["method"] = r["engine_method"]
        body.update(r["engine_blocks"])
        return _Resp(body)
    real = dd.dispatch_pre_resolved

    def _dispatch(**kw):
        r["dispatch"].append(kw)
        if r["dispatch_raises"]:
            raise r["dispatch_raises"]
        if r["override"] is not None:
            return r["override"]
        r["t_dispatch"] = time.time()
        if r["hold"]:
            time.sleep(r["hold"])
        out = real(post=_post, **kw)
        r["t_end"] = time.time()
        return out
    monkeypatch.setattr(gw, "dispatch_pre_resolved", _dispatch)

    async def _rec(_id, _user):
        if _id != _OLD:
            raise HTTPException(status_code=404, detail="x")
        # `method` is stored in `resolved_intent`. The rendered output is what the render returned,
        # which is components and nothing else.
        ro = {"components": r["stored_components"]}
        return {"id": _OLD, "is_owner": r["owner"], "question_text": "q",
                "rendered_output": ro,
                "resolved_intent": json.dumps({"verb_iri": _V, "subject_uri": _SUBJ,
                                               "settings": r["stored_settings"],
                                               **({"method": r["stored_method"]} if r["stored_method"] else {}),
                                               **r["stored_blocks"]})}
    monkeypatch.setattr(gw, "_entitled_artifact_rec", _rec)
    monkeypatch.setattr(gw, "_answer_is_newest", lambda _id: r["newest"])
    monkeypatch.setattr(gw, "_rerun_newest_id", lambda _id: _NEW)
    monkeypatch.setattr(gw, "_resolve_ask_cell", lambda *a, **k: ("P1", ["CELL_A"], "default"))

    _real_rerun_stream = gw._rerun_stream

    def _rerun_stream(request, *, ctx, **kw):
        r["stream_reached"].append(ctx)
        return _real_rerun_stream(request, ctx=ctx, **kw)
    monkeypatch.setattr(gw, "_rerun_stream", _rerun_stream)

    async def go(rerun=None, **fields):
        req = gw.InterviewRequest(message=fields.pop("message", ""), session_id="s-rr",
                                  rerun=rerun if rerun is not None else {"of": _OLD}, **fields)
        ctx = await gw._rerun_prestream(req, _User())
        try:
            evs = [e async for e in gw._rerun_stream(
                req, ctx=ctx, user_persona="P1", entitled_domains=["CELL_A"], user_id="u1",
                entitlement_source="none")]
        finally:
            gw._rerun_release(ctx)
        return "".join(evs)

    async def orch(rerun=None, **fields):
        req = gw.InterviewRequest(message=fields.pop("message", ""), session_id="s-rr",
                                  rerun=rerun if rerun is not None else {"of": _OLD}, **fields)
        return await gw.orchestrate(req, _HttpReq(), _User())

    r["go"], r["orch"] = go, orch
    return r


def _renders(h): return len([u for u in h["posts"] if "render_ui" in u])
def _routed(h): return [u for u in h["posts"] if "route_intent" in u]
def _outcome(h): return h["bundles"][-1]["outcome"]


# ── before the stream: 9.5 rows 1 to 4, and the flag ─────────────────────────────────────

@pytest.mark.asyncio
async def test_flag_off_refuses_rerun_off_before_the_stream(h, monkeypatch):
    monkeypatch.delenv(_VAR, raising=False)
    with pytest.raises(HTTPException) as ei:
        await h["orch"]()
    assert ei.value.status_code == 422 and ei.value.detail["cause"] == "rerun_off"
    assert h["stream_reached"] == [] and h["bundles"] == [] and h["reserve"] == []
    assert gw._rerun_enabled() is False


@pytest.mark.asyncio
async def test_control_flag_on_a_rerun_alone_reaches_the_stream(h):
    resp = await h["orch"]()
    _ = [c async for c in resp.body_iterator]      # the response streams: drive it
    assert len(h["stream_reached"]) == 1


@pytest.mark.parametrize("field,value", [
    ("message", "hello"), ("askable_pick", {"verb": _V, "bindings": {}}),
    ("answering_artifact_id", "a1"), ("seed_panel", {"template_id": "t", "panel": 0}),
    ("spoken_slot", "period"), ("spoken_answer", "x")])
@pytest.mark.asyncio
async def test_a_forbidden_companion_is_refused_one_case_each(h, field, value):
    with pytest.raises(HTTPException) as ei:
        await h["orch"](**{field: value})
    assert ei.value.status_code == 422 and ei.value.detail["cause"] == "rerun_body_refused"
    assert h["stream_reached"] == [] and h["bundles"] == [] and h["reserve"] == []


@pytest.mark.parametrize("body", [
    {"of": _OLD, "measure": "x"}, {"of": _OLD, "verb": "x"},
    {"of": _OLD, "filters": [{"dimension": "org", "in": ["N"]}]},
    {"of": _OLD, "bindings": {"nope": "1"}},
    {"of": _OLD, "bindings": {"period": 5}}])
@pytest.mark.asyncio
async def test_an_unknown_key_filters_or_undeclared_binding_is_refused_before_the_stream(h, body):
    with pytest.raises(HTTPException) as ei:
        await h["orch"](rerun=body)
    assert ei.value.status_code == 422 and ei.value.detail["cause"] == "rerun_body_refused"
    assert h["stream_reached"] == [] and h["bundles"] == [] and h["reserve"] == []


@pytest.mark.asyncio
async def test_not_found_and_not_the_callers_get_one_404_byte_for_byte(h):
    with pytest.raises(HTTPException) as missing:
        await h["orch"](rerun={"of": "nope"})
    h["owner"] = False
    with pytest.raises(HTTPException) as foreign:
        await h["orch"](rerun={"of": _OLD})
    assert missing.value.status_code == foreign.value.status_code == 404
    assert missing.value.detail == f"no artifact {'nope'!r} for you"
    assert foreign.value.detail == f"no artifact {_OLD!r} for you"
    assert h["stream_reached"] == [] and h["bundles"] == []
    h["owner"] = True
    assert await h["orch"]() is not None          # the control: the owner


@pytest.mark.asyncio
async def test_only_the_newest_is_rerun(h):
    h["newest"] = False
    with pytest.raises(HTTPException) as ei:
        await h["orch"]()
    assert ei.value.status_code == 409 and ei.value.detail["cause"] == "rerun_not_newest"
    assert ei.value.detail["newest"] == _NEW
    assert h["stream_reached"] == [] and h["bundles"] == [] and h["reserve"] == []
    h["newest"] = True
    assert await h["orch"]() is not None          # the control: the newest


# ── the stream: no routing, one verify, a pick's admission ──────────────────────────────

@pytest.mark.asyncio
async def test_a_rerun_makes_no_model_or_routing_call_and_verifies_once(h):
    blob = await h["go"]({"of": _OLD})
    assert _outcome(h) == "applied" and "final_payload" in blob
    assert _routed(h) == [] and h["launch"] == [], "a re-run routed or launched the supervisor"
    assert len(h["verify"]) == 1, "the verify is called EXACTLY once on the success path"
    assert _renders(h) == 1


@pytest.mark.asyncio
async def test_control_a_first_question_still_calls_route_intent(h):
    req = gw.InterviewRequest(message="how are we doing", session_id="s-first")
    try:
        _ = [e async for e in gw._generate_dagster_stream_inner(req)]
    except Exception:  # noqa: BLE001
        pass
    assert _routed(h), "the control did not reach /route_intent"


@pytest.mark.asyncio
async def test_a_rerun_takes_exactly_a_picks_admission(h, monkeypatch):
    """Both go through `dispatch_pre_resolved` and neither reserves, launches or says
    `answer_admitted`: the same admission state, asserted through the same function."""
    blob = await h["go"]({"of": _OLD})
    rerun_dispatch, rerun_reserve, rerun_launch = len(h["dispatch"]), list(h["reserve"]), list(h["launch"])
    h["dispatch"].clear()
    monkeypatch.setattr(gw, "_pre_resolved_from_ask", lambda *a, **k: {})
    req = gw.InterviewRequest(message="label", session_id="s-pick",
                              askable_pick={"verb": _V, "bindings": {"period": "FY26-Q3"}})
    pick_blob = "".join([e async for e in gw._generate_dagster_stream_inner(req)])
    assert (rerun_dispatch, len(h["dispatch"])) == (1, 1), "not the same dispatch function"
    assert rerun_reserve == h["reserve"] == [] and rerun_launch == h["launch"] == []
    assert "answer_admitted" not in blob and "answer_admitted" not in pick_blob


@pytest.mark.asyncio
async def test_control_a_first_pick_renders_once(h, monkeypatch):
    req = gw.InterviewRequest(message="label", session_id="s-pick",
                              askable_pick={"verb": _V, "bindings": {"period": "FY26-Q3"}})
    _ = [e async for e in gw._generate_dagster_stream_inner(req)]
    assert _renders(h) == 1


@pytest.mark.asyncio
async def test_a_miss_is_not_offered_with_exactly_two_verifier_calls_and_no_render(h):
    h["verbs"] = []
    blob = await h["go"]({"of": _OLD})
    b = h["bundles"][-1]
    assert b["outcome"] == "value_refused"
    assert "not_offered" in blob and gw._RERUN_NOT_OFFERED in blob
    # The second call is `_verb_declared_outside_cell`'s unscoped re-check: unchanged behaviour.
    assert len(h["verify"]) == 2 and h["verify"][1] == []
    assert _renders(h) == 0 and h["launch"] == [] and _routed(h) == []
    assert b["rendered_output"] is None and "final_payload" not in blob


@pytest.mark.asyncio
async def test_an_askable_miss_is_not_offered_and_no_engine_is_called(h):
    h["cells_offered"] = ["SOMEWHERE_ELSE"]
    blob = await h["go"]({"of": _OLD})
    assert _outcome(h) == "value_refused" and "not_offered" in blob
    assert h["dispatch"] == [] and _renders(h) == 0       # nothing was dispatched
    h2 = h
    h2["cells_offered"] = ["CELL_B"]
    h2["bundles"].clear()
    await h["go"]({"of": _OLD})
    assert _outcome(h) == "applied"                         # the control: the verb is offered


@pytest.mark.asyncio
async def test_a_verb_offered_only_under_a_non_default_cell_reruns_under_that_cell(h):
    assert h["cells_offered"] == ["CELL_B"]                 # the default cell is CELL_A
    await h["go"]({"of": _OLD})
    (call,) = h["dispatch"]
    assert call["entitled_domains"] == ["CELL_B"] and call["acting_persona"] == "P2"
    assert _outcome(h) == "applied"
    assert h["verify"] == [["CELL_B"]]


@pytest.mark.asyncio
async def test_a_dispatch_fall_back_that_is_not_a_miss_is_failed(h):
    h["override"] = dd.DirectOutcome(kind=dd.FALL_BACK, reason="verifier unreachable: down")
    await h["go"]({"of": _OLD})
    assert _outcome(h) == "failed" and h["launch"] == [] and _routed(h) == []
    assert _renders(h) == 0


@pytest.mark.asyncio
async def test_an_ask_fall_back_is_failed_and_never_reaches_the_supervisor(h, monkeypatch):
    h["override"] = dd.DirectOutcome(kind=dd.ASK, reason="a slot is unbound")
    await h["go"]({"of": _OLD})
    assert _outcome(h) == "failed" and h["launch"] == [] and _routed(h) == []
    # THE CONTROL: a pick whose ASK falls back still reaches the supervisor double.
    monkeypatch.setattr(gw, "_pre_resolved_from_ask", lambda *a, **k: {})
    req = gw.InterviewRequest(message="label", session_id="s-pick",
                              askable_pick={"verb": _V, "bindings": {}})
    _ = [e async for e in gw._generate_dagster_stream_inner(req)]
    assert len(h["launch"]) == 1, "the control pick did not reach the supervisor"


@pytest.mark.asyncio
async def test_a_dispatch_raise_is_failed_and_never_reaches_the_routed_run(h, monkeypatch):
    h["dispatch_raises"] = RuntimeError("boom")
    await h["go"]({"of": _OLD})
    assert _outcome(h) == "failed" and h["launch"] == [] and _routed(h) == []
    # THE CONTROL: a pick whose dispatch raises still continues to the routed run.
    monkeypatch.setattr(gw, "_pre_resolved_from_ask", lambda *a, **k: {})
    req = gw.InterviewRequest(message="label", session_id="s-pick",
                              askable_pick={"verb": _V, "bindings": {}})
    _ = [e async for e in gw._generate_dagster_stream_inner(req)]
    assert len(h["launch"]) == 1, "the control pick did not continue to the run"


# ── the values and the settings ──────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_a_param_left_out_keeps_its_stored_value_and_source(h):
    await h["go"]({"of": _OLD, "bindings": {"cpi_floor": "0.95"}})
    (call,) = h["dispatch"]
    assert call["bound_slots"]["period"] == "FY26-Q3"
    s = h["bundles"][-1]["resolved_intent"]["settings"]
    assert s["period"] == _STORED["period"]     # left out: kept whole, label and referent too
    cpi = next(d for d in _DECLS if d["name"] == "cpi_floor")
    assert s["cpi_floor"] == {"value": "0.95", "source": "picked", "kind": "one",
                              "label": cpi["label"], "referent": cpi["referent"]}   # changed


_PROG = {"name": "program", "kind": "spoken-optional", "type": "string", "label": "Program",
         "referent": "http://example.invalid/ont#Program", "value_labels": {"P2": "Meridian"}}


def test_rerun_changed_value_carries_label_kind_referent_and_declared_value_label():
    out = gw._rerun_settings({"program": {"value": "P1", "source": "picked"}},
                             {"program": "P2"}, [_PROG])
    assert out["program"] == {"value": "P2", "source": "picked", "kind": "one",
                              "label": "Program", "referent": _PROG["referent"],
                              "value_label": "Meridian"}


def test_rerun_changed_value_not_in_value_labels_has_no_value_label():
    out = gw._rerun_settings({"program": {"value": "P1", "source": "picked"}},
                             {"program": "P3"}, [_PROG])
    assert "value_label" not in out["program"]
    assert out["program"]["value"] == "P3" and out["program"]["source"] == "picked"
    assert out["program"]["label"] == "Program" and out["program"]["kind"] == "one"


def test_rerun_changed_value_without_a_declared_label_drops_the_stored_value_label():
    stored = {"program": {"value": "P2", "source": "picked", "kind": "one", "label": "Program",
                          "referent": _PROG["referent"], "value_label": "Meridian"}}
    out = gw._rerun_settings(stored, {"program": "P3"}, [_PROG])
    assert "value_label" not in out["program"]      # the old value's words never ride along
    assert out["program"]["value"] == "P3" and out["program"]["source"] == "picked"


def test_rerun_default_carries_label_kind_referent_and_source_default():
    out = gw._rerun_settings({}, {}, [{**_PROG, "default": "P2"}])
    assert out["program"] == {"value": "P2", "source": "default", "kind": "one",
                              "label": "Program", "referent": _PROG["referent"],
                              "value_label": "Meridian"}


def test_rerun_non_dict_stored_value_left_alone_claims_no_source():
    out = gw._rerun_settings({"program": "P1"}, {}, [_PROG])
    assert out["program"]["value"] == "P1" and out["program"]["source"] == ""
    assert out["program"]["label"] == "Program" and out["program"]["kind"] == "one"


@pytest.mark.asyncio
async def test_an_unchanged_value_keeps_its_source_and_a_changed_one_is_picked(h):
    await h["go"]({"of": _OLD, "bindings": {"period": "FY26-Q3", "cpi_floor": "0.95"}})
    s = h["bundles"][-1]["resolved_intent"]["settings"]
    assert s["period"]["source"] == "spoken" and s["cpi_floor"]["source"] == "picked"


@pytest.mark.asyncio
async def test_a_kept_value_is_still_checked(h):
    h["stored_settings"] = {**_STORED, "period": {"value": "FY25-Q1", "source": "spoken"}}
    blob = await h["go"]({"of": _OLD})
    assert _outcome(h) == "value_refused" and "value_refused" in blob
    assert "engine" not in h, "the engine ran on a value outside the person's options"
    assert _renders(h) == 0
    h["stored_settings"] = dict(_STORED)       # the control: the same param, in the options
    h["bundles"].clear()
    await h["go"]({"of": _OLD})
    assert _outcome(h) == "applied"


@pytest.mark.asyncio
async def test_a_sent_value_outside_the_options_is_refused_whole(h):
    await h["go"]({"of": _OLD, "bindings": {"period": "FY99-Q9"}})
    assert _outcome(h) == "value_refused" and "engine" not in h


def test_a_list_is_checked_element_by_element_and_never_narrowed():
    from iagent_pure.answer_controls import value_allowed
    d = {"name": "g", "values": ["a", "b"]}
    assert value_allowed(d, ["a", "b"]) is True
    assert value_allowed(d, ["a", "x"]) is False        # one outside refuses the whole list
    assert value_allowed({"name": "g"}, "anything") is True   # no plain list: nothing to check


@pytest.mark.asyncio
async def test_accepted_at_is_the_admission_time(h):
    h["hold"] = 0.3
    await h["go"]({"of": _OLD})
    b = h["bundles"][-1]
    assert b["accepted_at"] <= int(h["t_dispatch"] * 1000)
    assert int(h["t_end"] * 1000) - b["accepted_at"] >= 300      # stamped before the hold
    # THE CONTROL: a run that is not held, the two stamps are within the hold.
    h["hold"], h["bundles"] = 0.0, []
    await h["go"]({"of": _OLD})
    assert int(h["t_end"] * 1000) - h["bundles"][-1]["accepted_at"] < 300


# ── the method ───────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_a_changed_method_puts_no_figure_on_the_stream_or_in_the_store(h):
    h["engine_method"] = {**_METHOD, "module_sha256": "bbb"}
    blob = await h["go"]({"of": _OLD})
    b = h["bundles"][-1]
    assert b["outcome"] == "measure_refused" and "measure_changed" in blob
    assert _renders(h) == 0 and "final_payload" not in blob and "context_update" not in blob
    assert b["rendered_output"] is None and b["status"] == "failed"
    # THE CONTROL: the same method applies and streams its figures.
    h["engine_method"], h["posts"], h["bundles"] = _METHOD, [], []
    blob = await h["go"]({"of": _OLD})
    assert _outcome(h) == "applied" and "final_payload" in blob and _renders(h) == 1
    assert h["bundles"][-1]["rendered_output"] is not None


@pytest.mark.asyncio
async def test_a_declared_measure_that_was_only_renamed_still_reruns(h):
    """`name` is what a declared measure is called. Its version and its hash say what computes it."""
    h["engine_method"] = {**_METHOD, "name": "renamed"}
    await h["go"]({"of": _OLD})
    assert _outcome(h) == "applied" and _renders(h) == 1


_MODULE = {"name": "index_series", "version": "1.2.0"}


def _a_built_in(h, stored, served):
    """A built-in sends no `method`; it names its module in `method_module`."""
    h["stored_method"] = h["engine_method"] = None
    h["stored_blocks"] = {"method_module": stored} if stored else {}
    h["engine_blocks"] = {"method_module": served} if served else {}
    h["posts"], h["bundles"] = [], []


@pytest.mark.asyncio
@pytest.mark.parametrize("served", [{**_MODULE, "version": "1.3.0"}, {**_MODULE, "name": "other"}, None])
async def test_a_built_in_whose_module_changed_is_held(h, served):
    _a_built_in(h, _MODULE, served)
    blob = await h["go"]({"of": _OLD})
    assert _outcome(h) == "measure_refused" and "final_payload" not in blob and _renders(h) == 0
    # THE CONTROL: the same module applies, and the new answer names it for the next re-run.
    _a_built_in(h, _MODULE, dict(_MODULE))
    await h["go"]({"of": _OLD})
    assert _outcome(h) == "applied"
    assert h["bundles"][-1]["resolved_intent"]["method_module"] == _MODULE


@pytest.mark.asyncio
async def test_a_built_in_answered_before_its_module_was_kept_reruns_unchecked(h):
    _a_built_in(h, None, _MODULE)
    await h["go"]({"of": _OLD})
    assert _outcome(h) == "applied"


@pytest.mark.asyncio
async def test_a_measure_that_moved_from_built_in_to_declared_is_a_change(h):
    _a_built_in(h, _MODULE, None)
    h["engine_method"] = _METHOD
    await h["go"]({"of": _OLD})
    assert _outcome(h) == "measure_refused"


@pytest.mark.asyncio
@pytest.mark.parametrize("block", ["method", "method_module"])
async def test_a_first_answer_keeps_what_the_rerun_compares(h, monkeypatch, block):
    """END TO END OVER ONE RECORD: what the first answer stored is what the re-run reads. The two
    were tested apart, and the fixture's stored `method` sat where nothing writes one."""
    served = _METHOD if block == "method" else _MODULE
    _a_built_in(h, None, None)
    h["engine_blocks"] = {block: dict(served)}
    monkeypatch.setattr(gw, "_pre_resolved_from_ask", lambda *a, **k: {})
    req = gw.InterviewRequest(message="label", session_id="s-pick",
                              askable_pick={"verb": _V, "bindings": {"period": "FY26-Q3"}})
    _ = [e async for e in gw._generate_dagster_stream_inner(req)]
    first = h["bundles"][-1]
    assert block not in first["rendered_output"], "the render carried it after all"
    h["stored_blocks"] = {k: v for k, v in first["resolved_intent"].items() if k in gw._COMPUTED_BY}
    assert h["stored_blocks"] == {block: served}

    h["engine_blocks"] = {block: {**served, "version": "bumped"}}
    await h["go"]({"of": _OLD})
    assert _outcome(h) == "measure_refused"


def test_only_what_identifies_the_method_is_kept():
    """A cost `method` states the formula's inputs with their values. Those stay with the answer."""
    cost = {"formula": "a / b", "inputs": [{"name": "a", "value": 12.5}]}
    assert gw._computed_by({"method": cost}) == {}
    assert gw._computed_by({"method": {**cost, "version": "3"}}) == {"method": {"version": "3"}}
    assert gw._computed_by(None) == gw._computed_by({"method": "x"}) == {}


@pytest.mark.asyncio
async def test_an_answer_with_no_method_reruns_unchecked(h):
    h["stored_method"] = None
    h["engine_method"] = {**_METHOD, "module_sha256": "anything"}
    await h["go"]({"of": _OLD})
    b = h["bundles"][-1]
    assert b["outcome"] == "applied" and _renders(h) == 1
    assert b["resolved_intent"]["method"]["module_sha256"] == "anything"


# ── the record ───────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_a_rerun_answer_is_stored_with_its_lineage_and_no_canvas_id(h, monkeypatch):
    await h["go"]({"of": _OLD})
    b = h["bundles"][-1]
    assert b["rerun_of"] == _OLD and b["rerun_cause"] == "control" and b["outcome"] == "applied"
    assert isinstance(b["accepted_at"], int)
    assert "canvas_id" not in b, "a canvas_id would break the newest-in-fold `IS NULL` read"
    assert gw._NEWEST_IN_FOLD_CYPHER.count("canvas_id IS NULL") == 1
    assert "rerun_of: $id" in gw._NEWEST_IN_FOLD_CYPHER
    from iagent.answer_artifact_writer import AnswerArtifactBundle
    assert "canvas_id" not in AnswerArtifactBundle.__dataclass_fields__


def _names(blob): return [l[7:] for l in blob.split("\n") if l.startswith("event: ")]


def _last(blob):
    ev = [l for l in blob.split("\n\n") if l.strip()][-1]
    return ev.split("\n")[0][7:], json.loads(ev.split("data: ", 1)[1])


@pytest.mark.asyncio
async def test_a_rerun_emits_a_picks_events_and_its_last_names_the_new_answer(h, monkeypatch):
    blob = await h["go"]({"of": _OLD})
    kind, data = _last(blob)
    assert kind == "stream_end"
    assert data == {"id": h["bundles"][-1]["id"], "rerun_of": _OLD, "outcome": "applied"}
    monkeypatch.setattr(gw, "_pre_resolved_from_ask", lambda *a, **k: {})
    req = gw.InterviewRequest(message="label", session_id="s-pick",
                              askable_pick={"verb": _V, "bindings": {"period": "FY26-Q3"}})
    pick = "".join([e async for e in gw._generate_dagster_stream_inner(req)])
    assert set(_names(blob)) == set(_names(pick)), "a re-run invented an event name"
    assert _last(pick)[0] == "stream_end"        # the control: a pick ends on the same event


@pytest.mark.asyncio
async def test_the_writer_gets_the_four_fields_for_a_rerun_and_none_for_a_first_answer(monkeypatch):
    seen = []

    class _W:
        async def dispatch_async(self, bundle): seen.append(bundle)
    monkeypatch.setattr(gw, "get_writer", lambda: _W())
    base = {"id": "a", "question_text": "q", "message_id": "m", "valid_as_of": 1,
            "status": "complete", "produced_by": {}, "produced_for": {}, "resolved_intent": {},
            "routing": None, "sources": [], "graph_trace": [], "rendered_output": None,
            "derived_from_artifact_id": None}
    import asyncio
    for extra in ({}, {"rerun_of": "o", "accepted_at": 5, "outcome": "applied",
                       "rerun_cause": "control"}):
        await gw._dispatch_answer_artifact({**base, **extra})
        await asyncio.sleep(0)
    first, rerun = seen
    assert (first.rerun_of, first.accepted_at, first.outcome, first.rerun_cause) == (None,) * 4
    assert (rerun.rerun_of, rerun.accepted_at, rerun.outcome, rerun.rerun_cause) == (
        "o", 5, "applied", "control")


# ── gov's four (issuecomment-7453425507) ────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_R5_a_403_from_the_lookup_answers_exactly_as_a_missing_answer(h, monkeypatch):
    """`_entitled_artifact_rec` raises 403 for a caller with no identity. A re-run reports it as
    the SAME 404 and the SAME body as a missing answer, so a stranger cannot tell the two apart."""
    async def _no_identity(_id, _user):
        raise HTTPException(status_code=403, detail="no identity")
    monkeypatch.setattr(gw, "_entitled_artifact_rec", _no_identity)
    with pytest.raises(HTTPException) as forbidden:
        await h["orch"](rerun={"of": "nope"})
    async def _missing(_id, _user):
        raise HTTPException(status_code=404, detail="not there")
    monkeypatch.setattr(gw, "_entitled_artifact_rec", _missing)
    with pytest.raises(HTTPException) as missing:
        await h["orch"](rerun={"of": "nope"})
    assert forbidden.value.status_code == missing.value.status_code == 404
    assert forbidden.value.detail == missing.value.detail == f"no artifact {'nope'!r} for you"
    assert h["stream_reached"] == [] and h["bundles"] == []


@pytest.mark.asyncio
async def test_M1_a_stored_method_the_lookup_no_longer_returns_is_measure_refused(h):
    """The stored answer has a method; the current run returns none. That is a change, not a
    pass: `measure_refused`, with no figure on the stream or in the store."""
    h["engine_method"] = None
    blob = await h["go"]({"of": _OLD})
    b = h["bundles"][-1]
    assert b["outcome"] == "measure_refused" and "measure_changed" in blob
    assert _renders(h) == 0 and "final_payload" not in blob
    assert b["rendered_output"] is None and b["status"] == "failed"


@pytest.mark.asyncio
async def test_C1_an_unreadable_askable_list_is_failed_and_dispatches_nothing(h):
    h["composed"] = False
    blob = await h["go"]({"of": _OLD})
    assert _outcome(h) == "failed" and "rerun_cannot_check" in blob
    assert h["dispatch"] == [], "a re-run dispatched with no list to check against"
    assert _renders(h) == 0 and "engine" not in h and h["launch"] == []
    h["composed"], h["bundles"] = True, []              # the control: the list reads
    await h["go"]({"of": _OLD})
    assert _outcome(h) == "applied" and len(h["dispatch"]) == 1


@pytest.mark.asyncio
async def test_V1_a_mandatory_param_with_no_value_and_no_default_is_value_refused(h):
    h["stored_settings"] = {"cpi_floor": _STORED["cpi_floor"]}      # `period` was never bound
    blob = await h["go"]({"of": _OLD})
    assert _outcome(h) == "value_refused" and "value_refused" in blob
    assert "engine" not in h, "the engine ran with a mandatory param unbound"
    assert _renders(h) == 0 and h["launch"] == []
    # The dispatch IS entered (`accept_slots` runs inside it); the engine post double is not.
    assert "final_payload" not in blob and h["bundles"][-1]["rendered_output"] is None


# ── A2 (gov): the re-run's dispatch hop carries the caller's identity as the normal stream does ──

def _on_behalf_of_in(fn_name):
    import ast
    tree = ast.parse((_REPO / "src" / "iagent" / "gateway.py").read_text(encoding="utf-8"))
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, (ast.AsyncFunctionDef, ast.FunctionDef)) and n.name == fn_name)
    hops = [c for c in ast.walk(fn) if isinstance(c, ast.Call) and c.args
            and ast.unparse(c.args[0]) == "dispatch_pre_resolved"]
    return [{k.arg: ast.unparse(k.value) for k in c.keywords}.get("on_behalf_of") for c in hops]


def test_the_rerun_hop_passes_on_behalf_of_exactly_as_the_normal_stream_does():
    normal = _on_behalf_of_in("_generate_dagster_stream_inner")
    rerun = _on_behalf_of_in("_rerun_stream")
    assert normal == ["user_email or ''"], normal       # the control: the form it is compared to
    assert rerun == normal, rerun


def _src_fn(fn_name):
    import ast
    tree = ast.parse((_REPO / "src" / "iagent" / "gateway.py").read_text(encoding="utf-8"))
    return next(n for n in ast.walk(tree)
                if isinstance(n, (ast.AsyncFunctionDef, ast.FunctionDef)) and n.name == fn_name)


def test_the_callers_identity_in_the_context_is_the_value_orchestrate_hands_the_stream():
    """ctx["caller"] is assigned from `current_user.authz_id` (what orchestrate passes as
    `user_email=`), and `_rerun_stream`'s `user_email` is read from ctx["caller"] and nothing else."""
    import ast
    fn = _src_fn("_rerun_prestream")
    callers = [ast.unparse(v) for d in ast.walk(fn) if isinstance(d, ast.Dict)
               for k, v in zip(d.keys, d.values)
               if isinstance(k, ast.Constant) and k.value == "caller"]
    assert callers == ["current_user.authz_id"], callers
    orch = _src_fn("orchestrate")
    passed = [ast.unparse(k.value) for c in ast.walk(orch) if isinstance(c, ast.Call)
              and ast.unparse(c.func) == "generate_dagster_stream"
              for k in c.keywords if k.arg == "user_email"]
    assert passed == ["current_user.authz_id"], passed      # the control: the value compared to
    rs = _src_fn("_rerun_stream")
    assigns = [ast.unparse(a.value) for a in ast.walk(rs) if isinstance(a, ast.Assign)
               and any(isinstance(t, ast.Name) and t.id == "user_email" for t in a.targets)]
    assert assigns == ["ctx['caller']"], assigns


@pytest.mark.asyncio
async def test_the_rerun_dispatch_receives_the_callers_identity(h):
    await h["go"]({"of": _OLD})
    (call,) = h["dispatch"]
    assert call["on_behalf_of"] == "a@example.invalid"


# ── the per-person limit, and no answer slot (ruled 12-06) ───────────────────────────────

@pytest.mark.asyncio
async def test_a_rerun_is_served_while_both_answer_slots_are_full(h, monkeypatch):
    class _Full:
        async def reserve(self, *a, **k): raise AssertionError("a re-run asked for a slot")
        async def launch(self, *a, **k): raise AssertionError("a re-run asked for a slot")
    monkeypatch.setattr(gw, "_answer_backend", lambda *a, **k: _Full())
    blob = await h["go"]({"of": _OLD})
    assert _outcome(h) == "applied" and "final_payload" in blob and h["reserve"] == []


@pytest.mark.parametrize("raw,want", [(None, 2), ("5", 5), ("0", 2), ("-3", 2), ("x", 2), ("", 2)])
def test_the_per_person_limit_reads_the_env_at_call_time_and_falls_back_to_2(monkeypatch, raw, want):
    if raw is None:
        monkeypatch.delenv("IAGENT_RERUN_PER_PERSON_LIMIT", raising=False)
    else:
        monkeypatch.setenv("IAGENT_RERUN_PER_PERSON_LIMIT", raw)
    assert gw._rerun_per_person_limit() == want


@pytest.mark.asyncio
async def test_a_third_concurrent_rerun_is_refused_429_and_aclose_returns_the_count_to_zero(h):
    req = gw.InterviewRequest(message="", session_id="s-rr", rerun={"of": _OLD})
    held = []
    for _ in range(2):
        ctx = await gw._rerun_prestream(req, _User())
        it = gw.generate_dagster_stream(
            req, user_id="u1", user_email="a@example.invalid", user_persona="P1",
            entitled_domains=["CELL_A"], entitlement_source="none", rerun_ctx=ctx)
        await it.__anext__()                       # started: the slot is held
        held.append(it)
    assert gw._RERUN_ACTIVE == {"a@example.invalid": 2}
    with pytest.raises(HTTPException) as ei:
        await gw._rerun_prestream(req, _User())
    assert ei.value.status_code == 429 and ei.value.detail["cause"] == "rerun_busy"
    assert h["bundles"] == [] and len(h["stream_reached"]) == 2
    for it in held:                                 # the client disconnects
        await it.aclose()
    assert gw._RERUN_ACTIVE == {}
    ctx = await gw._rerun_prestream(req, _User())   # the control: a slot is free again
    gw._rerun_release(ctx)
    assert gw._RERUN_ACTIVE == {}


class _UserB(_User):
    authz_id = "b@example.invalid"


@pytest.mark.asyncio
async def test_the_limit_is_per_person_one_person_at_it_does_not_refuse_another(h):
    req = gw.InterviewRequest(message="", session_id="s-rr", rerun={"of": _OLD})
    held = []
    for _ in range(2):                              # person A holds the whole limit
        ctx = await gw._rerun_prestream(req, _User())
        it = gw.generate_dagster_stream(
            req, user_id="u1", user_email="a@example.invalid", user_persona="P1",
            entitled_domains=["CELL_A"], entitlement_source="none", rerun_ctx=ctx)
        await it.__anext__()
        held.append(it)
    assert gw._RERUN_ACTIVE == {"a@example.invalid": 2}
    ctx_b = await gw._rerun_prestream(req, _UserB())          # B is still admitted
    assert gw._RERUN_ACTIVE == {"a@example.invalid": 2, "b@example.invalid": 1}
    with pytest.raises(HTTPException) as ei:                  # A's next is still refused
        await gw._rerun_prestream(req, _User())
    assert ei.value.status_code == 429 and ei.value.detail["cause"] == "rerun_busy"
    gw._rerun_release(ctx_b)
    for it in held:
        await it.aclose()
    assert gw._RERUN_ACTIVE == {}


@pytest.mark.asyncio
async def test_a_stream_built_and_never_iterated_releases_its_slot_when_collected(h):
    import gc
    req = gw.InterviewRequest(message="", session_id="s-rr", rerun={"of": _OLD})
    ctx = await gw._rerun_prestream(req, _User())
    it = gw.generate_dagster_stream(
        req, user_id="u1", user_email="a@example.invalid", user_persona="P1",
        entitled_domains=["CELL_A"], entitlement_source="none", rerun_ctx=ctx)
    assert gw._RERUN_ACTIVE == {"a@example.invalid": 1}      # held, and its finally can never run
    del it, ctx
    gc.collect()
    assert gw._RERUN_ACTIVE == {}
