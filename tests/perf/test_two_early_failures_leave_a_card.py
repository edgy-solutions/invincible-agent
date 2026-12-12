"""TWO EARLY FAILURES LEAVE A CARD: `route_intent_failed` and `dagster_launch_failed`.

Before: both ended the stream with a `pipeline_error` and `stream_end` and stored no artifact, so a
person who reloaded saw nothing. Now each sends the failure card (`final_payload`) before
`stream_end` and dispatches ONE failed artifact whose `failure_cause` is the cause the frame sent.

DRIVEN THROUGH THE REAL ``_generate_dagster_stream_inner`` with the artifact writer captured. The
cause never holds `str(exc)`, a host or a status code; `endpoint` appears only when the call got no
response at all. THE CONTROL is an answer that completes: no failed artifact.

Run:  uv run --frozen python -m pytest tests/perf/test_two_early_failures_leave_a_card.py -q
"""
from __future__ import annotations

import json

import httpx
import pytest

from tests.perf.test_a_failed_run_ends_with_a_card import (  # noqa: F401  (fixtures by name)
    ANSWER, TRACE, _dagster, _drive, _of, _parse, _setup, base, stubbed_stream,
)
import tests.perf.test_a_failed_run_ends_with_a_card as _fc  # noqa: E402
import iagent.gateway as gw  # noqa: E402

SENTINEL = "SENTINEL-internal-host.invalid"


def _route_intent(monkeypatch, behaviour):
    """Make the REAL route_intent call run (no pre-resolved ask) against `behaviour`."""
    monkeypatch.setattr(gw, "_pre_resolved_from_ask", lambda *a, **k: {})

    class _Client:
        def __init__(self, *a, **k): ...
        async def __aenter__(self): return self
        async def __aexit__(self, *a): return False

        async def post(self, *a, **k):
            return behaviour()

    monkeypatch.setattr(gw.httpx, "AsyncClient", _Client)


def _transport_error():
    raise httpx.ConnectError(f"all connection attempts failed: http://{SENTINEL}:8000/route_intent")


def _http_500():
    return httpx.Response(500, json={"detail": "boom"},
                          request=httpx.Request("POST", f"http://{SENTINEL}:8000/route_intent"))


def _not_json():
    return httpx.Response(200, content=b"<html>not json</html>",
                          request=httpx.Request("POST", f"http://{SENTINEL}:8000/route_intent"))


def _order(pairs):
    return [n for n, _ in pairs]


def _one_failed_artifact(base):
    assert len(base["bundles"]) == 1, base["bundles"]
    b = base["bundles"][0]
    assert b["status"] == "failed"
    return b


def _frame_matches(pairs, fc, *, cause, step_kind):
    errs = _of(pairs, "pipeline_error")
    assert len(errs) == 1, errs
    assert errs[0]["cause"] == cause == fc["exception"]
    assert errs[0]["message"] == fc["message"]
    assert errs[0]["kind"] == step_kind
    names = _order(pairs)
    assert names.count("final_payload") == 1 and names.count("stream_end") == 1
    assert names.index("pipeline_error") < names.index("final_payload") < names.index("stream_end")
    assert names[-1] == "stream_end"
    card = _of(pairs, "final_payload")[0]["components"][0]
    assert card["archetype"] == "KNOWLEDGE_DOCUMENT"


def _no_leak(b):
    blob = json.dumps(b, default=str)
    assert SENTINEL not in blob
    assert "http://" not in blob and "https://" not in blob
    assert "all connection attempts failed" not in blob


_RI = {"exception": "route_intent_failed", "where": "route_intent", "trace_id": TRACE,
       "message": "The question could not be read, so no answer was started. Ask it again."}


@pytest.mark.asyncio
async def test_a_route_intent_transport_error_leaves_a_card(base, monkeypatch):
    _route_intent(monkeypatch, _transport_error)
    pairs = _parse(await _drive())
    b = _one_failed_artifact(base)
    fc = b["resolved_intent"]["failure_cause"]
    assert fc == {**_RI, "endpoint": "/route_intent"}
    _frame_matches(pairs, fc, cause="route_intent_failed", step_kind="understanding")
    _no_leak(b)


@pytest.mark.asyncio
@pytest.mark.parametrize("answer", [_http_500, _not_json], ids=["http_500", "non_json_200"])
async def test_a_route_intent_that_answered_badly_leaves_a_card_without_an_endpoint(
        base, monkeypatch, answer):
    _route_intent(monkeypatch, answer)
    pairs = _parse(await _drive())
    b = _one_failed_artifact(base)
    fc = b["resolved_intent"]["failure_cause"]
    assert fc == _RI
    assert "endpoint" not in fc and "status_code" not in fc
    _frame_matches(pairs, fc, cause="route_intent_failed", step_kind="understanding")
    _no_leak(b)


_LAUNCH = {"exception": "dagster_launch_failed", "where": "launch", "trace_id": TRACE,
           "message": "The answer could not be started. Ask it again."}


def _launch_fails(monkeypatch, path):
    if path == "dagster":
        _dagster(monkeypatch, status="SUCCESS")

        async def _none(*a, **k):
            return None

        monkeypatch.setattr(gw, "_launch_supervisor_job", _none)
    else:
        _fc._durable(monkeypatch, status="SUCCESS")
        da = gw._DURABLE_ANSWERS

        async def _none(*a, **k):
            return None

        monkeypatch.setattr(da, "launch", _none)


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["dagster", "durable"])
async def test_a_launch_failure_leaves_a_card(base, monkeypatch, path):
    _launch_fails(monkeypatch, path)
    pairs = _parse(await _drive())
    b = _one_failed_artifact(base)
    fc = b["resolved_intent"]["failure_cause"]
    assert fc == _LAUNCH
    assert "endpoint" not in fc and "status_code" not in fc and "stalled_s" not in fc
    _frame_matches(pairs, fc, cause="dagster_launch_failed", step_kind="waiting")
    names = _order(pairs)
    # the stage events keep their order: the wait starts, then fails, then the error and the card
    st = [(d["kind"], d["status"]) for n, d in pairs if n == "pipeline_stage"]
    assert st.index(("waiting", "started")) < st.index(("waiting", "failed"))
    assert names.index("pipeline_stage") < names.index("pipeline_error")
    _no_leak(b)


@pytest.mark.asyncio
async def test_a_launch_failure_on_the_wire_leaves_a_card(base, monkeypatch):
    """The durable path with the launch refused by the ingress, not a stubbed launch."""
    _fc._durable(monkeypatch, status="SUCCESS")
    da = gw._DURABLE_ANSWERS

    def h(req):
        return httpx.Response(503, json={})

    da._client_factory = lambda: _fc._RealAsyncClient(transport=httpx.MockTransport(h))
    pairs = _parse(await _drive())
    fc = _one_failed_artifact(base)["resolved_intent"]["failure_cause"]
    assert fc == _LAUNCH
    _frame_matches(pairs, fc, cause="dagster_launch_failed", step_kind="waiting")


@pytest.mark.asyncio
async def test_the_CONTROL_an_answer_that_completes_leaves_no_failed_artifact(base, monkeypatch):
    _setup(monkeypatch, "dagster", status="SUCCESS",
           own={"payload": ANSWER, "referenced_uris": []})
    pairs = _parse(await _drive())
    assert len(base["bundles"]) == 1
    assert base["bundles"][0]["status"] != "failed"
    assert "failure_cause" not in (base["bundles"][0].get("resolved_intent") or {})
    assert _of(pairs, "pipeline_error") == []


def test_the_two_sentences_are_one_constant_each():
    assert gw._ROUTE_INTENT_FAILED_MESSAGE == _RI["message"]
    assert gw._LAUNCH_FAILED_MESSAGE == _LAUNCH["message"]


# ---- order, ReadTimeout, trace id on the card, owner -------------------------------------------

def _read_timeout():
    raise httpx.ReadTimeout(f"timed out: http://{SENTINEL}:8000/route_intent")


async def _drive_marked(base, monkeypatch):
    """Drive the stream; return the event names and artifact writes in the order they happened."""
    marks = []
    seen = base["bundles"]
    real = gw._dispatch_answer_artifact

    async def _marking(bundle):
        marks.append("ARTIFACT")
        return await real(bundle)

    monkeypatch.setattr(gw, "_dispatch_answer_artifact", _marking)
    agen = gw._generate_dagster_stream_inner(_fc._req(), trace_id=TRACE, user_email=_fc.ALICE,
                                             caller_token=_fc.TOKEN)
    async for ev in agen:
        for line in ev.splitlines():
            if line.startswith("event:"):
                marks.append(line[6:].strip())
    assert len(seen) == 1
    return marks


def _site(monkeypatch, where):
    if where == "route_intent":
        _route_intent(monkeypatch, _transport_error)
    else:
        _launch_fails(monkeypatch, where)


_SITES = ["route_intent", "dagster", "durable"]


@pytest.mark.asyncio
@pytest.mark.parametrize("where", _SITES)
async def test_the_artifact_is_written_before_stream_end(base, monkeypatch, where):
    _site(monkeypatch, where)
    marks = await _drive_marked(base, monkeypatch)
    assert marks.count("ARTIFACT") == 1 and marks.count("stream_end") == 1
    assert marks.index("ARTIFACT") < marks.index("stream_end")
    assert marks.index("final_payload") < marks.index("stream_end")


@pytest.mark.asyncio
async def test_a_route_intent_read_timeout_counts_as_no_response(base, monkeypatch):
    _route_intent(monkeypatch, _read_timeout)
    await _drive()
    fc = _one_failed_artifact(base)["resolved_intent"]["failure_cause"]
    assert fc == {**_RI, "endpoint": "/route_intent"}
    _no_leak(base["bundles"][0])


@pytest.mark.asyncio
@pytest.mark.parametrize("where", _SITES)
async def test_the_live_card_carries_the_trace_id(base, monkeypatch, where):
    _site(monkeypatch, where)
    pairs = _parse(await _drive())
    card = _of(pairs, "final_payload")[0]["components"][0]
    assert TRACE in card["markdown_content"]


@pytest.mark.asyncio
@pytest.mark.parametrize("where", _SITES)
async def test_the_bundle_is_owned_by_the_caller(base, monkeypatch, where):
    _site(monkeypatch, where)
    caller = "caller-user-7"
    async for _ in gw._generate_dagster_stream_inner(
            _fc._req(), trace_id=TRACE, user_id=caller, user_email=_fc.ALICE,
            caller_token=_fc.TOKEN):
        pass
    b = _one_failed_artifact(base)
    assert b["produced_for"]["user_id"] == caller
