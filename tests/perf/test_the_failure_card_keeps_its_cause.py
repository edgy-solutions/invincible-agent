"""A FAILED ANSWER'S CARD KEEPS THE CAUSE ITS STREAM SENT.

Before: the answer stream sent `pipeline_error(cause=...)` and marked the bundle failed, but wrote
no `resolved_intent["failure_cause"]`. The writer's backstop then wrote `NoCauseRecorded`, and the
card a person reloaded said no cause was recorded although the stream had sent one.

DRIVEN THROUGH THE REAL ``_generate_dagster_stream_inner``. Each case compares the bundle's
cause and message with the stream's own `pipeline_error` frame (never a typed string). THE
CONTROL is an answer that completes: it has no `failure_cause`. One case drives the real
``_dispatch_answer_artifact`` on a stall bundle and reads what the writer was handed.

Run:  uv run --frozen python -m pytest tests/perf/test_the_failure_card_keeps_its_cause.py -q
"""
from __future__ import annotations

import pytest

from tests.perf.test_a_failed_run_ends_with_a_card import (  # noqa: F401  (fixtures by name)
    ANSWER, STEPS, TRACE, _dagster, _drive, _of, _parse, _setup, base, stubbed_stream,
)
from tests.perf.test_a_stalled_durable_answer_ends_with_a_card import (  # noqa: F401
    _durable, _stuck, clock,
)
from tests.perf.test_the_ceiling_stops_the_run import stops  # noqa: F401

import iagent.gateway as gw  # noqa: E402

_REAL_DISPATCH = gw._dispatch_answer_artifact   # before the `base` fixture doubles it


def _cause(base):
    return base["bundles"][-1]["resolved_intent"]["failure_cause"]


def _same_as_frame(base, blob):
    errs = _of(_parse(blob), "pipeline_error")
    assert len(errs) == 1, errs
    fc = _cause(base)
    assert fc["exception"] == errs[0]["cause"]
    assert fc["message"] == errs[0]["message"]
    assert "status_code" not in fc
    assert "endpoint" not in fc
    assert base["bundles"][-1]["status"] == "failed"
    return fc, errs[0]


@pytest.mark.asyncio
async def test_a_stall_leaves_its_cause_with_step_trace_and_seconds(base, clock, monkeypatch):
    _durable(monkeypatch, _stuck, clock=clock)
    blob = await _drive()
    fc, err = _same_as_frame(base, blob)
    assert fc["step"] == err["failed_step"] == "locate_subject"
    assert fc["trace_id"] == err["trace_id"] == TRACE
    assert isinstance(fc["stalled_s"], int) and fc["stalled_s"] > 0


@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["dagster", "durable"])
async def test_a_run_failure_leaves_its_cause(base, monkeypatch, path):
    _setup(monkeypatch, path, status="FAILURE", failed_step="execute_subtask[0]")
    fc, err = _same_as_frame(base, await _drive())
    assert fc["step"] == err["failed_step"] and fc["trace_id"] == err["trace_id"] == TRACE


@pytest.mark.asyncio
@pytest.mark.parametrize("busy", [{"reason": "queue_full", "queue_max": 3},
                                  {"reason": "restarted"}])
async def test_a_refused_wait_leaves_its_cause(base, monkeypatch, busy):
    _dagster(monkeypatch, status="BUSY")

    async def _status(rid):
        return {"status": "BUSY", "busy": busy}

    monkeypatch.setattr(gw, "_get_run_status", _status)
    fc, _ = _same_as_frame(base, await _drive())
    assert set(fc) == {"exception", "message", "where"}


@pytest.mark.asyncio
async def test_a_payload_fetch_error_leaves_its_cause(base, monkeypatch):
    _dagster(monkeypatch, status="SUCCESS", payload={"error": "no output"})
    fc, err = _same_as_frame(base, await _drive())
    assert err["cause"] == "ui_payload_fetch_error"


@pytest.mark.asyncio
async def test_the_ceiling_timeout_leaves_its_cause(base, stops, monkeypatch):
    _dagster(monkeypatch, status="STARTED", steps=[])
    fc, err = _same_as_frame(base, await _drive())
    assert err["cause"] == "ui_payload_timeout"


def test_a_cause_already_on_the_bundle_is_kept():
    b = {"resolved_intent": {"verb_iri": "v", "failure_cause": {"exception": "Exact"}}}
    gw._record_failure_cause(b, cause="answer_run_stalled", message="m", where="w")
    assert b["resolved_intent"]["failure_cause"] == {"exception": "Exact"}
    assert b["resolved_intent"]["verb_iri"] == "v"


@pytest.mark.asyncio
async def test_the_CONTROL_an_answer_that_completes_has_no_cause(base, monkeypatch):
    _setup(monkeypatch, "dagster", status="SUCCESS",
           own={"payload": ANSWER, "referenced_uris": []})
    await _drive()
    b = base["bundles"][-1]
    assert b["status"] != "failed"
    assert "failure_cause" not in (b.get("resolved_intent") or {})


@pytest.mark.asyncio
async def test_the_real_writer_persists_the_streams_cause_not_the_fallback(
    base, clock, monkeypatch
):
    _durable(monkeypatch, _stuck, clock=clock)
    await _drive()
    bundle = base["bundles"][-1]
    sent = []

    class _Writer:
        async def dispatch_async(self, obj):
            sent.append(obj)

    monkeypatch.setattr(gw, "get_writer", lambda: _Writer())
    await _REAL_DISPATCH(bundle)
    for _ in range(5):
        await gw.asyncio.sleep(0)
    assert len(sent) == 1
    assert sent[0].resolved_intent["failure_cause"]["exception"] == "answer_run_stalled"
    assert sent[0].resolved_intent["failure_cause"]["exception"] != "NoCauseRecorded"
