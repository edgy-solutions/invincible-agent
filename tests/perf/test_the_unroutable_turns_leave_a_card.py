"""THE TWO UNROUTABLE TURNS LEAVE A CARD: `seed_panel_unroutable` and `askable_pick_unroutable`.

Before: both ended the stream with a `pipeline_error` and `stream_end` and stored no artifact.
Now each sends the failure card (`final_payload`) and dispatches ONE failed artifact whose
`failure_cause` is the cause the frame sent, then `stream_end`. The turn never slides into routing.

Run:  uv run --frozen python -m pytest tests/perf/test_the_unroutable_turns_leave_a_card.py -q
"""
from __future__ import annotations

import pytest

from tests.perf.test_a_failed_run_ends_with_a_card import (  # noqa: F401  (fixtures by name)
    ALICE, TOKEN, TRACE, _of, _parse, base, stubbed_stream,
)
import iagent.gateway as gw  # noqa: E402

_SEED_MSG = "this template's panel declares no subject, so it cannot be dispatched directly"
_PICK_MSG = "this askable measure is no longer on the list, so it cannot be dispatched directly"

_SEED = {"exception": "seed_panel_unroutable", "where": "seed_panel", "message": _SEED_MSG}
_PICK = {"exception": "askable_pick_unroutable", "where": "askable_pick", "message": _PICK_MSG}


def _request(kind):
    kw = {"message": "label only", "session_id": "s-unroutable-1"}
    if kind == "seed":
        kw["seed_panel"] = {"template": "t", "panel": "p"}
    else:
        kw["askable_pick"] = {"verb": "mesh:someVerb", "bindings": {}}
    return gw.InterviewRequest(**kw)


def _route_nowhere(monkeypatch, kind):
    """Make the branch reachable and make any attempt to route or launch fail the test."""
    calls = []
    if kind == "seed":
        monkeypatch.setattr(gw, "_pre_resolved_from_seed_panel", lambda *a, **k: ({}, {}))
    elif kind == "pick_entry":
        monkeypatch.setattr(gw, "_askable_pick_entry", lambda *a, **k: (None, None))
    else:  # pick_parts
        monkeypatch.setattr(gw, "_askable_pick_parts", lambda *a, **k: None)

    class _Client:
        def __init__(self, *a, **k): ...
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False

        async def post(self, *a, **k):
            # the session-status probe before the branch is not routing; anything else is
            if not str(a[0]).endswith("/get_status"):
                calls.append(("post", a))
            raise AssertionError("reached the network")

        async def get(self, *a, **k):
            calls.append(("get", a))
            raise AssertionError("reached the network")

    async def _launch(*a, **k):
        calls.append(("launch", a))
        raise AssertionError("reached a launch")

    monkeypatch.setattr(gw.httpx, "AsyncClient", _Client)
    monkeypatch.setattr(gw, "_launch_supervisor_job", _launch)
    monkeypatch.setattr(gw, "_DURABLE_ANSWERS", type("D", (), {"launch": staticmethod(_launch)})())
    return calls


async def _drive(kind, trace_id=TRACE):
    req = _request("seed" if kind == "seed" else "pick")
    events = []
    async for ev in gw._generate_dagster_stream_inner(
            req, trace_id=trace_id, user_email=ALICE, caller_token=TOKEN):
        events.append(ev)
    return _parse("".join(events))


_CASES = [("seed", _SEED), ("pick_entry", _PICK), ("pick_parts", _PICK)]
_IDS = ["seed_panel", "askable_pick_entry_missing", "askable_pick_unparseable"]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind,expected", _CASES, ids=_IDS)
async def test_an_unroutable_turn_leaves_one_failed_artifact_and_a_card(
        base, monkeypatch, kind, expected):
    calls = _route_nowhere(monkeypatch, kind)
    pairs = await _drive(kind)
    assert calls == []
    assert len(base["bundles"]) == 1, base["bundles"]
    b = base["bundles"][0]
    assert b["status"] == "failed"
    fc = b["resolved_intent"]["failure_cause"]
    assert fc == {**expected, "trace_id": TRACE}
    errs = _of(pairs, "pipeline_error")
    assert len(errs) == 1
    assert errs[0]["cause"] == fc["exception"] and errs[0]["message"] == fc["message"]
    assert errs[0]["kind"] == "understanding"
    assert errs[0]["retryable"] is False
    names = [n for n, _ in pairs]
    assert names.count("final_payload") == 1 and names.count("stream_end") == 1
    assert (names.index("pipeline_stage") < names.index("pipeline_error")
            < names.index("final_payload") < names.index("stream_end"))
    assert names[-1] == "stream_end"
    st = [(d["kind"], d["status"]) for n, d in pairs if n == "pipeline_stage"]
    assert st == [("understanding", "started")]
    card = _of(pairs, "final_payload")[0]["components"][0]
    assert card["archetype"] == "KNOWLEDGE_DOCUMENT"
    assert TRACE in card["markdown_content"]


@pytest.mark.asyncio
@pytest.mark.parametrize("kind,expected", _CASES, ids=_IDS)
async def test_an_unroutable_turn_with_no_trace_id_says_so(base, monkeypatch, kind, expected):
    _route_nowhere(monkeypatch, kind)
    pairs = await _drive(kind, trace_id="")
    assert len(base["bundles"]) == 1
    fc = base["bundles"][0]["resolved_intent"]["failure_cause"]
    assert fc == expected and "trace_id" not in fc
    card = _of(pairs, "final_payload")[0]["components"][0]
    assert "This run has no trace id." in card["markdown_content"]


def test_the_two_sentences_are_one_constant_each():
    assert gw._SEED_PANEL_UNROUTABLE_MESSAGE == _SEED_MSG
    assert gw._ASKABLE_PICK_UNROUTABLE_MESSAGE == _PICK_MSG


@pytest.mark.asyncio
async def test_the_CONTROL_an_ordinary_question_leaves_no_unroutable_cause(base, monkeypatch):
    from tests.perf.test_a_failed_run_ends_with_a_card import ANSWER, _drive as _d, _setup
    _setup(monkeypatch, "dagster", status="SUCCESS",
           own={"payload": ANSWER, "referenced_uris": []})
    pairs = _parse(await _d())
    causes = [(b.get("resolved_intent") or {}).get("failure_cause") for b in base["bundles"]]
    assert not any(c and str(c.get("exception", "")).endswith("_unroutable") for c in causes)
    assert [e for e in _of(pairs, "pipeline_error")
            if str(e.get("cause", "")).endswith("_unroutable")] == []
