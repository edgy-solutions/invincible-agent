"""EVERY `pipeline_stage` EVENT SAYS WHEN IT HAPPENED, on every path.

`elapsed_ms` was sent on the direct path alone, so nobody could read from the gateway where the time of a
routed answer went. Now each stage's event carries the milliseconds from the start of its stream.

The streams are the real ones, driven on the stream's own clock (`_stall_clock`) with doubles at the
engines. The clock starts at 5 s, so a number measured from anything but the stream's start is off.

Run: uv run --frozen --extra agent-fleet python -m pytest tests/perf/test_every_stage_says_when_it_happened.py -q
"""
from __future__ import annotations

import ast
from pathlib import Path
from types import SimpleNamespace

import pytest

from tests.perf.test_a_failed_run_ends_with_a_card import (  # noqa: F401  (fixtures by name)
    _drive, _of, _parse, base, stubbed_stream,
)
from tests.perf.test_a_stalled_durable_answer_ends_with_a_card import (  # noqa: F401
    ANSWER, POLL_S, _durable, _stuck, clock,
)
from tests.perf.test_the_answer_says_how_long_it_waits import (  # noqa: F401
    _first_step_at, _moving_until, expected, routed,
)
from tests.routing.test_rerun_route import h  # noqa: F401

import iagent.gateway as gw  # noqa: E402
from iagent import direct_dispatch as dd  # noqa: E402

GATEWAY = Path(__file__).resolve().parents[2] / "src" / "iagent" / "gateway.py"
START, INTENT_S = 5.0, 2.0
POLL_MS = POLL_S * 1000


@pytest.fixture
def ticking(clock, monkeypatch):
    """The clock at START; `spend(s)` moves it, and `/route_intent` costs INTENT_S."""
    clock["now"] = START

    def spend(seconds):
        clock["now"] += seconds

    def costly(client):
        class _Costly(client):
            async def post(self, url, *a, **k):
                if "route_intent" in str(url):
                    spend(INTENT_S)
                return await super().post(url, *a, **k)
        monkeypatch.setattr(gw.httpx, "AsyncClient", _Costly)

    return SimpleNamespace(spend=spend, costly=costly, clock=clock)


def stages(blob):
    """[(kind, status, elapsed_ms)] in order; every one has a number, and none goes backwards."""
    got = [(d["kind"], d["status"], d.get("elapsed_ms")) for d in _of(_parse(blob), "pipeline_stage")]
    assert got and all(type(ms) is int for *_, ms in got), got
    times = [ms for *_, ms in got]
    assert times == sorted(times) and times[0] >= 0, got
    return got


def when(got, kind, status):
    hits = [ms for k, s, ms in got if (k, s) == (kind, status)]
    assert hits, (kind, status, got)
    return hits[0]


# ── the run path ───────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_a_routed_answer_times_every_stage_from_the_start_of_the_stream(
    routed, ticking, expected, monkeypatch
):
    ticking.costly(gw.httpx.AsyncClient)
    _durable(monkeypatch, _first_step_at(20, _moving_until(200)), clock=ticking.clock)
    blob = await _drive()
    got = stages(blob)
    assert when(got, "understanding", "started") == 0
    assert when(got, "understanding", "completed") == INTENT_S * 1000   # before the answer's birth
    assert when(got, "waiting", "started") == INTENT_S * 1000
    for kind, status in (("waiting", "completed"), ("locating", "started")):
        assert 0 <= when(got, kind, status) - (20 - START) * 1000 <= POLL_MS, got
    assert when(got, "composing", "completed") >= (200 - START) * 1000
    # `answer_timing` keeps its own, later origin.
    assert _of(_parse(blob), "answer_timing")[0]["elapsed_ms"] < INTENT_S * 1000


@pytest.mark.asyncio
@pytest.mark.parametrize("snap", [
    lambda now, n: {"status": "FAILURE", "events": [], "steps": [], "result": None},
    lambda now, n: {"status": "STARTED", "events": [], "steps": [], "result": None},
], ids=["the run fails", "the run stalls"])
async def test_a_stage_that_fails_says_when(routed, ticking, expected, monkeypatch, snap):
    ticking.costly(gw.httpx.AsyncClient)
    _durable(monkeypatch, snap, clock=ticking.clock)
    got = stages(await _drive())
    assert when(got, "waiting", "failed") == int((ticking.clock["now"] - START) * 1000)


# ── the direct path ────────────────────────────────────────────────────────────────────────────

def dispatch(ticking, monkeypatch, kind=dd.ABSTAIN, raises=False):
    """The dispatch, 3 s in its one step. Its events are sent when it returns, 1 s later."""
    def _fake(**kw):
        kw["on_stage"](dd.STAGE_VERIFYING, "started")
        ticking.spend(3)
        if raises:
            raise RuntimeError("raised in the test")
        kw["on_stage"](dd.STAGE_VERIFYING, "completed")
        ticking.spend(1)
        return SimpleNamespace(kind=kind, reason="declined in the test", missing_domains=[],
                               routing_mat=None, engine_response=None, verb_iri="", subject_uri="",
                               expert_mat=None, plan_mat=None)
    monkeypatch.setattr(gw, "dispatch_pre_resolved", _fake)


@pytest.mark.asyncio
async def test_a_direct_answer_is_timed_from_the_start_and_by_when_each_step_happened(
    base, ticking, expected, monkeypatch
):
    seen = {}

    async def _rendered(*, began, **_kw):
        seen["began"] = began
        yield gw._stage_from(began)(dd.STAGE_RENDERING, "started")

    dispatch(ticking, monkeypatch)
    monkeypatch.setattr(gw, "_stream_direct_outcome", _rendered)
    blob = await _drive()
    got = [(d["kind"], d["status"], d["elapsed_ms"]) for d in _of(_parse(blob), "pipeline_stage")]
    assert when(got, dd.STAGE_VERIFYING, "started") == 0
    assert when(got, dd.STAGE_VERIFYING, "completed") == 3000    # not 4000, when it was sent
    assert when(got, "locating", "started") == 4000
    assert when(got, dd.STAGE_RENDERING, "started") == 4000 and seen["began"] == START


@pytest.mark.asyncio
async def test_a_direct_path_that_falls_back_keeps_one_clock(base, ticking, expected, monkeypatch):
    dispatch(ticking, monkeypatch, kind=dd.FALL_BACK)
    _durable(monkeypatch, _first_step_at(20, _moving_until(200)), clock=ticking.clock)
    got = [(d["kind"], d["status"], d["elapsed_ms"])
           for d in _of(_parse(await _drive()), "pipeline_stage")]
    assert when(got, dd.STAGE_VERIFYING, "completed") == 3000
    assert when(got, "waiting", "started") == 4000
    assert 0 <= when(got, "locating", "started") - (20 - START) * 1000 <= POLL_MS, got


# ── a re-run ───────────────────────────────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_a_re_run_times_every_stage_and_its_rendering(h, monkeypatch):
    now = {"t": START}
    monkeypatch.setattr(gw, "_stall_clock", lambda: now["t"])
    real = gw.dispatch_pre_resolved

    def _slow(**kw):
        now["t"] += 3
        out = real(**kw)
        now["t"] += 1
        return out

    monkeypatch.setattr(gw, "dispatch_pre_resolved", _slow)
    got = stages(await h["go"]())
    assert when(got, dd.STAGE_VERIFYING, "started") == 3000      # not 4000, when it was sent
    assert when(got, dd.STAGE_RENDERING, "completed") == 4000


# ── every stream, and every stream to come ─────────────────────────────────────────────────────

def test_a_stream_that_announces_a_stage_takes_the_timed_one():
    """The paths above cannot reach every early exit. This holds the calls none of them reach."""
    tree = ast.parse(GATEWAY.read_text(encoding="utf-8"))
    calls = {}
    for f in tree.body:
        if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef)) and f.name not in ("_stage", "_stage_from"):
            used = [n.lineno for n in ast.walk(f) if isinstance(n, ast.Call)
                    and getattr(n.func, "id", "") == "_stage"]
            timed = [n.lineno for n in ast.walk(f) if isinstance(n, ast.Assign)
                     and getattr(n.targets[0], "id", "") == "_stage"
                     and isinstance(n.value, ast.Call) and getattr(n.value.func, "id", "") == "_stage_from"]
            if used:
                calls[f.name] = len(used)
                assert timed and timed[0] < min(used), f"{f.name} sends a stage without its time"
    assert set(calls) == {"_generate_dagster_stream_inner", "_stream_direct_outcome", "_rerun_stream"}
    assert sum(calls.values()) > 35


def test_with_no_start_to_measure_from_no_number_is_sent():
    assert "elapsed_ms" not in gw._stage_from(None)("composing", "started")
    assert '"elapsed_ms": 0' in gw._stage_from(gw._stall_clock() + 60)("composing", "started")
