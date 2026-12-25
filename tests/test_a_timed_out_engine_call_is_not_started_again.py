"""A STEP'S ENGINE CALL THAT TIMED OUT IS NOT STARTED AGAIN (architect, 2026-11-30).

Before: a workflow step that stopped waiting for an engine raised a plain exception. Restate retries
a plain exception, and each retry of the POST is a NEW engine run: the same question, from its start,
for as long as the engine stays slow. The runs are counted here at a real server slower than the step.

A timeout, ours or the engine's 504, is terminal. THE CONTROL is everything else a step retries.
"""
from __future__ import annotations

import asyncio
import http.server
import json
import socket
import struct
import sys
import threading
import time
from datetime import timedelta
from pathlib import Path

import pytest
import requests
import restate

_ROOT = Path(__file__).resolve().parents[1]
for _p in (_ROOT, _ROOT / "src", _ROOT / "agent_fleet" / "restate_analyst"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from agent_fleet.restate_analyst import main as ra  # noqa: E402
from agent_fleet.restate_analyst import spo_step_executor as pkg  # noqa: E402

TRIES = 4                                   # the SDK sets no limit; four is enough to see a repeat
STEP_S = 0.3


class _Engine:
    """Counts the runs it is asked to start. `held`: never answers. `part`: sends the headers and half
    the body, then "stalls" or is "dropped". Else answers that status."""

    def __init__(self, status=200, held=False, part=None):
        self.runs, self.open = 0, threading.Event()
        me = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_POST(self):
                me.runs += 1
                self.rfile.read(int(self.headers.get("content-length") or 0))
                if held:
                    me.open.wait(20)
                    return
                body = b'{"answer": 1}'
                self.send_response(status)
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body[:6] if part else body)
                if part == "stalls":
                    self.wfile.flush()
                    me.open.wait(20)

            def log_message(self, *a):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.server.daemon_threads = True
        self.url = f"http://127.0.0.1:{self.server.server_port}/run"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.open.set()
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture
def engine():
    made = []

    def make(**kw):
        made.append(_Engine(**kw))
        return made[-1]

    yield make
    for e in made:
        e.close()


def _executors():
    """Every copy of the executor a caller may have imported: the engine's image has it flat."""
    return [m for n, m in sys.modules.items()
            if n.endswith("spo_step_executor") and hasattr(m, "execute_direct_call")]


@pytest.fixture(autouse=True)
def short(monkeypatch):
    for m in _executors():
        monkeypatch.setattr(m, "STEP_HTTP_TIMEOUT", STEP_S)
        monkeypatch.setattr(m, "check_can_invoke", lambda *a, **k: True)
        monkeypatch.setattr(m, "mint_case_runner_token", lambda: "t")
    monkeypatch.setattr(ra, "AGENT_HTTP_TIMEOUT", STEP_S)


def _spo(url):
    return pkg.dispatch_spo_step({"verb_iri": "mesh:v", "endpoint_url": url}, "s",
                                 {"authz_id": "a@x", "entitled_domains": ["X"]})


def _direct(url, capability="mesh:v"):
    return pkg.execute_direct_call({"id": "s", "capability": capability, "endpoint": url},
                                   {"authz_id": "a@x"})


def _service(url):
    return ra._execute_service_task({"id": "s", "agent_endpoint": url})


STEPS = {"spo_operation": _spo, "direct_call": _direct, "service_task": _service}
TERMINAL = (restate.TerminalError, pkg.StepFailAndRelease)   # the runner maps the second to the first


def _as_restate_runs_it(step, url):
    """The SDK's rule: a terminal error ends the step, any other exception starts it again."""
    for n in range(1, TRIES + 1):
        try:
            return n, step(url)
        except TERMINAL as exc:
            return n, exc
        except Exception as exc:  # noqa: BLE001
            last = exc
    return TRIES, last


def _says(end, sentence, kind):
    """The executor's own error says it in words. A `TerminalError` goes to Restate's server, so it says
    the same as a reason and a type, and holds none of the words."""
    if isinstance(end, restate.TerminalError):
        assert f"reason=timed_out_not_started_again type={kind} " in str(end), str(end)
        assert sentence not in str(end), str(end)
    else:
        assert sentence in str(end) and "not started again" in str(end), str(end)


# a timeout -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("step", STEPS.values(), ids=list(STEPS))
def test_a_run_the_step_stopped_waiting_for_is_started_once(engine, step):
    e = engine(held=True)
    tried, end = _as_restate_runs_it(step, e.url)
    assert (tried, e.runs) == (1, 1), repr(end)
    assert isinstance(end, TERMINAL) and end.status_code == 504
    _says(end, f"did not answer within {STEP_S:g} s", "ReadTimeout")


@pytest.mark.parametrize("status", [200, 500])
@pytest.mark.parametrize("step", STEPS.values(), ids=list(STEPS))
def test_an_answer_that_stalls_after_its_headers_is_not_started_again(engine, step, status):
    e = engine(part="stalls", status=status)
    tried, end = _as_restate_runs_it(step, e.url)
    assert (tried, e.runs) == (1, 1), repr(end)
    assert isinstance(end, TERMINAL) and end.status_code == 504
    _says(end, f"then sent nothing for {STEP_S:g} s", "ConnectionError")


@pytest.mark.parametrize("step", STEPS.values(), ids=list(STEPS))
def test_the_CONTROL_an_answer_the_server_drops_partway_is_retried(engine, step):
    e = engine(part="dropped")
    tried, end = _as_restate_runs_it(step, e.url)
    assert (tried, e.runs) == (TRIES, TRIES) and not isinstance(end, TERMINAL)
    assert isinstance(end, requests.exceptions.RequestException)


@pytest.mark.parametrize("step", STEPS.values(), ids=list(STEPS))
def test_a_run_the_engine_says_timed_out_is_started_once(engine, step):
    e = engine(status=504)
    tried, end = _as_restate_runs_it(step, e.url)
    assert (tried, e.runs) == (1, 1), repr(end)
    assert isinstance(end, TERMINAL) and end.status_code == 504
    _says(end, '{"answer": 1}', "StepFailAndRelease")


# the control: what a step still retries ----------------------------------------------------------------

@pytest.mark.parametrize("status", [500, 502, 503])
@pytest.mark.parametrize("step", STEPS.values(), ids=list(STEPS))
def test_the_CONTROL_another_5xx_is_retried(engine, step, status):
    e = engine(status=status)
    tried, end = _as_restate_runs_it(step, e.url)
    assert (tried, e.runs) == (TRIES, TRIES) and isinstance(end, requests.exceptions.HTTPError)


@pytest.mark.parametrize("step", STEPS.values(), ids=list(STEPS))
def test_the_CONTROL_an_engine_that_is_not_there_is_retried(step):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    tried, end = _as_restate_runs_it(step, f"http://127.0.0.1:{port}/run")
    assert tried == TRIES and isinstance(end, requests.exceptions.ConnectionError)


@pytest.mark.parametrize("step", STEPS.values(), ids=list(STEPS))
def test_the_CONTROL_a_connect_that_timed_out_started_no_run_and_is_retried(monkeypatch, step):
    def post(*a, **k):
        raise requests.exceptions.ConnectTimeout("no")

    monkeypatch.setattr(requests, "post", post)
    tried, end = _as_restate_runs_it(step, "http://e/run")
    assert tried == TRIES and isinstance(end, requests.exceptions.ConnectTimeout)


@pytest.mark.parametrize("step", STEPS.values(), ids=list(STEPS))
def test_the_CONTROL_an_engine_that_answers_is_asked_once(engine, step):
    e = engine()
    tried, end = _as_restate_runs_it(step, e.url)
    assert (tried, e.runs, end) == (1, 1, {"answer": 1})


@pytest.mark.parametrize("kw", [{"held": True}, {"status": 504}, {"part": "stalls"}],
                         ids=["held", "504", "stalls"])
def test_an_internal_write_is_no_engine_run_and_is_retried_as_before(engine, kw):
    e = engine(**kw)
    [capability] = pkg.INTERNAL_WRITE_CAPABILITIES
    tried, end = _as_restate_runs_it(lambda url: _direct(url, capability), e.url)
    assert (tried, e.runs) == (TRIES, TRIES) and not isinstance(end, TERMINAL)


# through the SDK ---------------------------------------------------------------------------------------

START, INPUT, PROPOSED, ERROR, SUSPENDED = 0x0000, 0x0400, 0x0005, 0x0002, 0x0001


def _field(number, value):
    if isinstance(value, int):
        return bytes([number << 3, value])
    return bytes([number << 3 | 2, len(value)]) + value


def _frame(kind, body):
    return struct.pack(">HHI", kind, 0, len(body)) + body


def _kinds(raw):
    out = []
    while len(raw) >= 8:
        kind, _flags, size = struct.unpack(">HHI", raw[:8])
        out.append(kind)
        raw = raw[8 + size:]
    return out


async def _attempt(step, *, until, close_input_when=None, s=10):
    """One attempt of an invocation whose only step is `step`: the bytes the SDK sent back."""
    service = restate.Service("Double")

    @service.handler()
    async def go(ctx: restate.Context, request: dict) -> dict:
        return await ctx.run("step", step)

    app, inbox, out = restate.app(services=[service]), asyncio.Queue(), bytearray()

    async def send(message):
        out.extend(message.get("body", b""))

    scope = {"type": "http", "method": "POST", "path": "/invoke/Double/go", "http_version": "2",
             "extensions": {}, "headers": [(b"content-type", b"application/vnd.restate.invocation.v5")]}
    start = _field(1, b"0123456789abcdef") + _field(2, b"inv_1") + _field(3, 1)
    inbox.put_nowait({"type": "http.request", "more_body": True,
                      "body": _frame(START, start) + _frame(INPUT, _field(14, _field(1, b"{}")))})
    task = asyncio.ensure_future(app(scope, inbox.get, send))
    stop = time.monotonic() + s
    while until not in _kinds(bytes(out)):
        assert time.monotonic() < stop, [hex(k) for k in _kinds(bytes(out))]
        if close_input_when is not None and close_input_when():
            inbox.put_nowait({"type": "http.request", "body": b"", "more_body": False})
            close_input_when = None
        await asyncio.sleep(0.02)
    if close_input_when is None and not task.done():
        await asyncio.sleep(0.2)
    inbox.put_nowait({"type": "http.disconnect"})
    await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 5)
    return bytes(out)


def test_restate_is_told_the_timed_out_step_failed(engine):
    e = engine(held=True)
    raw = asyncio.run(_attempt(lambda: _service(e.url), until=PROPOSED))
    assert ERROR not in _kinds(raw) and b"reason=timed_out_not_started_again" in raw and e.runs == 1


def test_the_CONTROL_restate_is_told_a_503_is_to_be_tried_again(engine):
    e = engine(status=503)
    raw = asyncio.run(_attempt(lambda: _service(e.url), until=ERROR))
    assert PROPOSED not in _kinds(raw) and e.runs == 1


# the attempt that waits --------------------------------------------------------------------------------

def test_a_step_in_flight_outlives_the_inactivity_timeout(engine):
    """Restate closes its half of an attempt that has been silent for its inactivity timeout. The step
    still ends where it is, so only the abort timeout has to outlast it."""
    began = threading.Event()

    def step():
        began.set()
        time.sleep(1)
        return {"answer": "DONE"}

    raw = asyncio.run(_attempt(step, until=PROPOSED, close_input_when=began.is_set))
    assert b"DONE" in raw and ERROR not in _kinds(raw)


def _workflows():
    from agent_fleet.restate_analyst import (
        autonomous_review_workflow, grouped_review_workflow, safety_acceptance_workflow, workflow_runner)

    return [(autonomous_review_workflow.autonomous_review, 1800), (grouped_review_workflow.grouped_review, 1800),
            (safety_acceptance_workflow.safety_acceptance, 1800), (workflow_runner.workflow_runner, 1800),
            (ra.bpmn_workflow, 120)]


def test_every_workflow_whose_steps_wait_outlasts_their_wait():
    for workflow, wait_s in _workflows():
        assert workflow.abort_timeout is not None, workflow.name
        assert workflow.abort_timeout >= timedelta(seconds=wait_s + 60), workflow.name
        assert workflow.inactivity_timeout is None, workflow.name   # a person's wait suspends as before


def test_no_workflow_of_this_engine_is_left_out():
    named = {w.name for w, _ in _workflows()}
    found = set()
    for path in (_ROOT / "agent_fleet" / "restate_analyst").glob("*.py"):
        for line in path.read_text(encoding="utf-8").splitlines():
            if "= Workflow(" in line:
                found.add(line.split('"')[1])
    assert found == named and len(found) == 5


@pytest.mark.parametrize("wait_s,want", [(1800, 1860), (120, 600), (600, 660), (540, 600), (0.5, 600)])
def test_the_abort_timeout_outlasts_the_wait_and_is_never_below_restates_own(wait_s, want):
    assert pkg.workflow_options(wait_s) == {"abort_timeout": timedelta(seconds=want)}


def test_the_settings_reach_restate():
    """The manifest the engine answers discovery with."""
    sent = []

    async def go():
        got = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message):
            got.append(message.get("body", b""))

        await restate.app(services=[w for w, _ in _workflows()])(
            {"type": "http", "method": "GET", "path": "/discover", "http_version": "2", "extensions": {},
             "headers": [(b"accept", b"application/vnd.restate.endpointmanifest.v3+json")]}, receive, send)
        sent.extend(json.loads(b"".join(got))["services"])

    asyncio.run(go())
    assert {s["name"]: s.get("abortTimeout") for s in sent} == {
        w.name: int(w.abort_timeout.total_seconds() * 1000) for w, _ in _workflows()}
    assert not [s["name"] for s in sent if "inactivityTimeout" in s]
