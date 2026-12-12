"""THE DIRECT PATH STATES WHAT IT DID NOT ANSWER, as the supervisor's path does.

`account` / `account_text` were attached only by the Dagster supervisor; the gateway's own
`_stream_direct_outcome` (picks, seed panels, re-runs) attached nothing. These drive the real
generators with stubs (no network, no model): the sentence reaches the card, the stored bundle,
and a re-run's carried refusal lives or dies by whether the person changed that setting.

Run: uv run pytest tests/routing/test_the_direct_path_states_its_account.py -q
"""
from __future__ import annotations

import copy
import dataclasses
import json
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
for _p in (str(_REPO / "src"), str(_REPO)):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import iagent.gateway as gw  # noqa: E402
from iagent import direct_dispatch as dd  # noqa: E402
from iagent_pure import answer_account as aa  # noqa: E402
from tests.routing.test_rerun_route import (  # noqa: E402,F401
    _NEW, _OLD, _V, _renders, h,
)
from tests.routing.test_the_direct_path_stream_actually_runs import (  # noqa: E402
    _bundle, _outcome, _parsed,
)

FELL = {"name": "window", "reason": "not_extracted", "spoken": "last quarter",
        "stage": "not_extracted"}
WINDOW = ["FY26-01", "FY26-02", "FY26-03", "FY26-04", "FY26-05", "FY26-06"]
SENTENCE = 'This covers FY26-01 to FY26-06; "last quarter" was not applied.'
_ENVELOPE = {"window": WINDOW, "window_source": "default"}


def _with(refused, engine_extra=None):
    out = _outcome()
    slots = dd.materialization(
        verb_iri="mesh:costCategoryBreakdown", disposition="route",
        accepted_slots=json.dumps({"lot": 4}), refused_slots=json.dumps(refused),
        slot_resolution="{}", subject_uri="http://invincible-agent/cost#CostCategory",
        owner_persona="COST_ANALYST")
    er = dict(out.engine_response)
    er.update(engine_extra if engine_extra is not None else _ENVELOPE)
    return dataclasses.replace(out, slots_mat=slots, engine_response=er)


class _Engine:
    """Engine F double. `payload` is deep-copied per call; the posted body is kept."""

    def __init__(self, payload):
        self.payload, self.bodies = payload, []

    def __call__(self, *a, **k):
        return self

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, json=None):
        self.bodies.append(copy.deepcopy(json))
        return self

    def raise_for_status(self):
        return None

    def json(self):
        return copy.deepcopy(self.payload)

    @property
    def headers(self):
        return {"X-Presentation-Path": "archetype-hardened"}


_CARD = {"components": [{"archetype": "CHART_WIDGET", "subject_concept": "x"}]}
_DOC = {"components": [{"archetype": "DOCUMENT_CARD", "markdown_content": "Body."}]}


async def _drive(outcome, payload, monkeypatch, **kw):
    eng = _Engine(payload)
    monkeypatch.setattr(gw.httpx, "AsyncClient", eng)
    bundle = _bundle()
    evs = [e async for e in gw._stream_direct_outcome(
        outcome=outcome, bundle=bundle, session_id="sess-1",
        frontend_id="cortex-ui-desktop", user_persona="COST_ANALYST", **kw)]
    finals = [p for n, p in _parsed(evs) if n == "final_payload"]
    return finals[0] if finals else None, bundle, eng


@pytest.mark.asyncio
async def test_a_projected_card_carries_the_sentence_and_the_bundle_stores_it(monkeypatch):
    final, bundle, _ = await _drive(_with([FELL]), _CARD, monkeypatch)
    assert final["account_text"] == SENTENCE
    assert final["components"] == _CARD["components"], "the account touched the components"
    assert bundle["status"] == "complete"
    assert bundle["rendered_output"]["account_text"] == SENTENCE
    assert bundle["rendered_output"]["account"]["conditions"][0]["slot"] == "window"


@pytest.mark.asyncio
async def test_a_document_card_carries_it_inline_as_exactly_blank_line_plus_text(monkeypatch):
    final, _, _ = await _drive(_with([FELL]), _DOC, monkeypatch)
    assert final["account_text"] == SENTENCE
    assert final["components"][0]["markdown_content"] == "Body." + "\n\n" + SENTENCE


@pytest.mark.asyncio
async def test_nothing_refused_adds_no_account_text(monkeypatch):
    final, bundle, _ = await _drive(_with([], engine_extra={}), _CARD, monkeypatch)
    assert "account_text" not in final
    assert "account_text" not in bundle["rendered_output"]


@pytest.mark.asyncio
async def test_this_turns_own_refusal_replaces_a_carried_one_of_the_same_name(monkeypatch):
    carried = {**FELL, "spoken": "this spring"}
    final, bundle, _ = await _drive(_with([FELL]), _CARD, monkeypatch, carried_refusals=[carried])
    assert bundle["resolved_intent"]["refused_slots"] == [FELL]
    assert final["account_text"] == SENTENCE
    assert len(final["account"]["conditions"]) == 1


def _keys(o):
    if isinstance(o, dict):
        for k, v in o.items():
            yield k
            yield from _keys(v)
    elif isinstance(o, list):
        for v in o:
            yield from _keys(v)


@pytest.mark.asyncio
async def test_the_render_request_body_never_carries_an_account(monkeypatch):
    _, _, eng = await _drive(_with([FELL]), _CARD, monkeypatch)
    assert eng.bodies and "account" not in set(_keys(eng.bodies[0]))
    assert "account_text" not in set(_keys(eng.bodies[0]))


@pytest.mark.asyncio
async def test_an_account_that_raises_leaves_the_answer_whole(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("account broke")
    monkeypatch.setattr(gw, "account_entry", boom)
    final, bundle, _ = await _drive(_with([FELL]), _CARD, monkeypatch)
    assert final is not None and bundle["status"] == "complete"
    assert "account" not in final and "account_text" not in final
    assert final["components"] == _CARD["components"]


# ── a re-run ─────────────────────────────────────────────────────────────────────────────

def _stored_refusal(h, monkeypatch, refused):
    inner = gw._entitled_artifact_rec

    async def _rec(_id, _user):
        rec = await inner(_id, _user)
        ri = json.loads(rec["resolved_intent"])
        ri["refused_slots"] = refused
        rec["resolved_intent"] = json.dumps(ri)
        return rec
    monkeypatch.setattr(gw, "_entitled_artifact_rec", _rec)
    h["engine_body"] = {"data": [1], **_ENVELOPE}


@pytest.mark.asyncio
async def test_a_rerun_that_changes_nothing_about_the_window_keeps_and_stores_the_refusal(
        h, monkeypatch):
    _stored_refusal(h, monkeypatch, [FELL])
    blob = await h["go"]()
    assert SENTENCE.replace('"', '\\"') in blob
    b = h["bundles"][-1]
    assert b["outcome"] == "applied"
    assert b["resolved_intent"]["refused_slots"] == [FELL]
    assert b["rendered_output"]["account_text"] == SENTENCE


@pytest.mark.asyncio
async def test_a_rerun_that_binds_the_window_drops_the_sentence_and_the_record(h, monkeypatch):
    _stored_refusal(h, monkeypatch, [FELL])
    h["stored_settings"] = {**h["stored_settings"], "window": {
        "value": "FY26-Q3", "source": "spoken", "kind": "one", "label": "Window",
        "referent": "http://example.invalid/ont#Window"}}
    import iagent.gateway as _gw
    decls = json.loads(json.dumps([
        {"name": "period", "kind": "spoken-mandatory", "type": "string", "required": True,
         "values": ["FY26-Q3", "FY26-Q4"]},
        {"name": "window", "kind": "spoken-optional", "type": "string",
         "values": ["FY26-Q3", "FY26-Q4"], "label": "Window",
         "referent": "http://example.invalid/ont#Window"}]))
    h["verbs"] = [{"verb_iri": _V, "endpoint_url": "http://engine/x", "owner_persona": "P",
                   "slots": json.dumps(decls), "domains": ["CELL_B"]}]
    h["engine_body"] = {"data": [1]}
    await h["go"](rerun={"of": _OLD, "bindings": {"window": "FY26-Q4"}})
    b = h["bundles"][-1]
    assert b["outcome"] == "applied", b
    assert "last quarter" not in json.dumps(b["rendered_output"])
    assert not any(r.get("name") == "window"
                   for r in b["resolved_intent"].get("refused_slots") or [])


@pytest.mark.asyncio
async def test_prestream_returns_the_originals_refusals_and_junk_becomes_empty(h, monkeypatch):
    for stored, want in (([FELL], [FELL]), ("junk", []), (None, []), ({"a": 1}, [])):
        _stored_refusal(h, monkeypatch, stored)
        req = gw.InterviewRequest(message="", session_id="s-rr", rerun={"of": _OLD})
        from tests.routing.test_rerun_route import _User
        ctx = await gw._rerun_prestream(req, _User())
        try:
            assert ctx["refused_slots"] == want
        finally:
            gw._rerun_release(ctx)


# ── the renderer ─────────────────────────────────────────────────────────────────────────

def test_a_blank_ask_never_renders_not_answered_colon_dot():
    for reason, extra in ((aa.ENGINE_EMPTY, {}), (aa.NO_MATCH, {"slot": "lot", "spoken": "x"}),
                          (aa.NO_MATCH, {"slot": "lot"}), (aa.REFUSED, {"detail": "no"})):
        for blank in ("", None, "  ?"):
            a = aa.make_ask(blank, aa.NOT_ANSWERED, reason, **extra)
            text = aa.render_account({"asks": [a], "conditions": [], "shown": None})
            assert text.startswith("Not answered."), text
            assert "Not answered: ." not in text


def test_a_named_ask_renders_exactly_as_before():
    a = aa.make_ask("what did it cost?", aa.NOT_ANSWERED, aa.ENGINE_EMPTY)
    assert aa.render_account({"asks": [a], "conditions": [], "shown": None}) == (
        "Not answered: what did it cost. The search ran but returned nothing to show; this "
        "does not mean there is nothing to find.")
    b = aa.make_ask("why", aa.NOT_ANSWERED, aa.REFUSED, detail="policy says no")
    assert aa.render_account({"asks": [b], "conditions": [], "shown": None}) == (
        "Not answered: why. policy says no.")
