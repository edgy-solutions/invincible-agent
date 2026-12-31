"""An engine run handed to Restate ends when its caller gives up, and never outlasts it.

Architect, 2026-11-28: "an engine run handed to Restate has a retry limit and a total time limit no
longer than its caller's deadline. When the caller gives up, the invocation is cancelled." A
question's caller had timed out at 900 s, and Restate retried the engine run 38 more times over
seven hours.

No Restate server and no model: the ingress is a double, and a model call is a thread that waits.
What a live Restate does with the declared policy and with a cancel is not measured here.

Engines A and DA are not importable from a checkout, so they are held by source; E and W are driven.

Run: uv run pytest tests/test_an_engine_run_ends_with_its_caller.py -q
"""
from __future__ import annotations

import ast
import asyncio
import contextlib
import importlib.util
import json
import socket
import sys
import threading
import time
import types
from pathlib import Path

import httpx
import pytest
import restate
import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from restate.discovery import compute_discovery_json
from starlette.middleware.base import BaseHTTPMiddleware

from tests.conftest import stub_modules

try:
    from agent_fleet.utils import restate_run_limit as rl
except ImportError:                 # the unfixed tree: every seal below fails rather than collecting
    rl = None

_REPO = Path(__file__).resolve().parents[1]

#: engine -> (file of the run service, its handler, file of the proxy, the engine's own limit)
ENGINES = {
    "AnalystService": ("agent_fleet/restate_analyst/main.py", "analyze",
                       "agent_fleet/restate_analyst/main.py", "analyze_proxy", 1800),
    "DataAnalystService": ("agent_fleet/data_analyst/main.py", "analyze_data",
                           "agent_fleet/data_analyst/main.py", "analyze_data_proxy", 1800),
    "Neo4jExpertService": ("agent_fleet/neo4j_expert/service.py", "query_graph",
                           "agent_fleet/neo4j_expert/main.py", "query_graph_proxy", 900),
    "WeaviateExpertService": ("agent_fleet/weaviate_expert/service.py", "query_knowledge",
                              "agent_fleet/weaviate_expert/main.py", "query_knowledge_proxy", 300),
}
#: Restate services that are not an engine run with a caller waiting on it: a stateful workflow or
#: object, started and then read. A new one must be put on one side or the other.
NOT_ENGINE_RUNS = {
    "AutonomousReview", "DagsterRunTracker", "DispatchItem", "GroupedReview", "BPMNWorkflowRunner",
    "ProcessInterviewer", "ProcessInterviewerV2", "ReviewStarter", "SafetyAcceptance",
    "WorkflowRunner", "CaseEpisode", "SupervisorAnswer",
}


def _src(path: str) -> str:
    return (_REPO / path).read_text(encoding="utf-8")


def _function(path: str, name: str) -> ast.AST:
    (node,) = [n for n in ast.walk(ast.parse(_src(path)))
               if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == name]
    return node


def _names_called(node: ast.AST) -> list[str]:
    return [ast.unparse(n.func) for n in ast.walk(node) if isinstance(n, ast.Call)]


# the settings -----------------------------------------------------------------------------------


@pytest.mark.parametrize("env,want", [
    ({}, (900.0, 3)), ({"ENGINE_RUN_LIMIT_S": "", "ENGINE_RUN_MAX_ATTEMPTS": ""}, (900.0, 3)),
    ({"ENGINE_RUN_LIMIT_S": "120.5"}, (120.5, 3)), ({"ENGINE_RUN_MAX_ATTEMPTS": "5"}, (900.0, 5))])
def test_the_settings_are_read(env, want):
    got = rl.RunSettings.from_env(900, env)
    assert (got.limit_s, got.max_attempts) == want


@pytest.mark.parametrize("name", ["ENGINE_RUN_LIMIT_S", "ENGINE_RUN_MAX_ATTEMPTS"])
@pytest.mark.parametrize("raw", ["0", "-5", "soon", "nan", "inf"])
def test_a_setting_that_is_not_a_positive_number_is_refused_by_name(name, raw):
    with pytest.raises(ValueError, match=name):
        rl.RunSettings.from_env(900, {name: raw})


def test_a_fraction_of_an_attempt_is_refused():
    with pytest.raises(ValueError, match="ENGINE_RUN_MAX_ATTEMPTS"):
        rl.RunSettings.from_env(900, {"ENGINE_RUN_MAX_ATTEMPTS": "2.5"})


@pytest.mark.parametrize("caller", ["1800", "900", "901", "300", "120", "30", "2", "0.5"])
def test_the_run_ends_before_the_proxy_and_the_proxy_before_the_caller(caller):
    run, wait = rl.RunSettings(900).limits_for(caller)
    assert 0 < run < wait < float(caller)
    assert run <= 900
    # it is not cut far below the caller's own wait for nothing
    assert run >= min(900, float(caller) - 10.0) * 0.85


@pytest.mark.parametrize("caller", [None, "", "soon", "0", "-3", "nan", "inf"])
def test_without_a_usable_caller_timeout_the_engines_own_limit_applies(caller):
    run, wait = rl.RunSettings(900).limits_for(caller)
    assert run == 900 and wait > run


def test_a_patient_caller_never_raises_the_limit():
    assert rl.RunSettings(300).limits_for("7200")[0] == 300


# what each engine declares to Restate ---------------------------------------------------------


def _service_names() -> dict[str, str]:
    found = {}
    for root in ("agent_fleet", "src"):
        for path in (_REPO / root).rglob("*.py"):
            if ".venv" in path.parts or "baml_client" in path.parts:
                continue
            text = path.read_text(encoding="utf-8")
            if "restate" not in text:
                continue
            for n in ast.walk(ast.parse(text)):
                if (isinstance(n, ast.Call) and ast.unparse(n.func).split(".")[-1]
                        in {"Service", "Workflow", "VirtualObject"}
                        and n.args and isinstance(n.args[0], ast.Constant)):
                    found[n.args[0].value] = [ast.unparse(k.value) for k in n.keywords if k.arg is None]
    return found


def test_every_restate_service_is_an_engine_run_with_limits_or_named_as_not_one():
    found = _service_names()
    runs = {n for n, splats in found.items() if splats == ["RUN_SETTINGS.service_options()"]}
    assert runs == set(ENGINES)
    unplaced = set(found) - runs - NOT_ENGINE_RUNS
    # (the registrar's saga is built under its own name and is not an engine run)
    assert not {n for n in unplaced if n not in _registrar_names()}, unplaced


def _registrar_names() -> set[str]:
    return {n for n in _service_names()
            if any(f'"{n}"' in p.read_text(encoding="utf-8")
                   for p in (_REPO / "agent_fleet/mesh_registrar").rglob("*.py")
                   if ".venv" not in p.parts)}


@pytest.mark.parametrize("name", list(ENGINES))
def test_each_engine_keeps_the_limit_its_proxy_had(name):
    path, *_rest, limit = ENGINES[name]
    assert f"RUN_SETTINGS = RunSettings.from_env(default_limit_s={limit})" in _src(path)


@pytest.mark.parametrize("attempts", [3, 7])
def test_the_manifest_restate_reads_carries_the_policy(attempts):
    svc = restate.Service("X", **rl.RunSettings(900, attempts).service_options())

    @svc.handler()
    async def go(ctx: restate.Context, request: dict) -> dict:
        return {}

    rl.add_cancel_handler(svc)
    ep = restate.endpoint.Endpoint()
    ep.bind(svc)
    (got,) = json.loads(compute_discovery_json(ep, 4, "bidi"))["services"]
    assert got["retryPolicyMaxAttempts"] == attempts
    assert got["retryPolicyOnMaxAttempts"] == "KILL"          # not the default, PAUSE
    assert got["retryPolicyInitialInterval"] >= 1000
    assert got["inactivityTimeout"] > 900_000                 # a long step is not aborted, then rerun
    assert got["abortTimeout"] <= 60_000
    assert got["idempotencyRetention"] <= 600_000
    assert {h["name"] for h in got["handlers"]} == {"go", "cancel_run"}


@pytest.mark.parametrize("name", list(ENGINES))
def test_each_run_handler_takes_its_limit_first_and_can_be_cancelled(name):
    path, handler, *_ = ENGINES[name]
    fn = _function(path, handler)
    body = fn.body[1:] if ast.get_docstring(fn) else fn.body
    first = ast.unparse(body[0])
    assert first.startswith("ctx = begin_run(ctx, request, RUN_SETTINGS"), first
    assert "add_cancel_handler(" in _src(path)
    # the model loop runs through the limited context, never in a bare thread
    assert "ctx.agent_run" in _names_called(fn)
    assert not [n for n in ast.walk(ast.parse(_src(path)))
                if isinstance(n, ast.Call) and ast.unparse(n.func).endswith("to_thread")
                and n.args and ast.unparse(n.args[0]) == "agent.run"]


@pytest.mark.parametrize("name", list(ENGINES))
def test_each_proxy_hands_its_run_over_through_the_one_helper(name):
    _path, handler, proxy_file, proxy, _limit = ENGINES[name]
    fn = _function(proxy_file, proxy)
    (call,) = [n for n in ast.walk(fn)
               if isinstance(n, ast.Call) and ast.unparse(n.func) == "run_engine"]
    kw = {k.arg: ast.unparse(k.value) for k in call.keywords}
    assert (kw["service"], kw["handler"]) == (repr(name), repr(handler))
    assert not [c for c in _names_called(fn) if c.endswith("AsyncClient")]
    # the innermost `try` around the hand-over decides which handler sees its exception
    tries = [n for n in ast.walk(fn) if isinstance(n, ast.Try)
             and any(call is c for b in n.body for c in ast.walk(b))]
    inner = min(tries, key=lambda t: len(list(ast.walk(t)))).handlers
    handlers = [ast.unparse(h.type) for h in inner]
    assert handlers.index("RunGivenUp") < handlers.index("Exception")
    # and answers with its status: a 200 would read as an answer
    given_up = inner[handlers.index("RunGivenUp")]
    (reply,) = [n for n in ast.walk(given_up)
                if isinstance(n, ast.Call) and ast.unparse(n.func) == "JSONResponse"]
    assert {k.arg: ast.unparse(k.value) for k in reply.keywords}["status_code"] == f"{given_up.name}.status"


def test_no_other_code_posts_an_engine_run_to_the_ingress():
    offenders = []
    for root in ("agent_fleet", "src"):
        for path in (_REPO / root).rglob("*.py"):
            if ".venv" in path.parts:
                continue
            text = path.read_text(encoding="utf-8")
            offenders += [f"{path.name}: {n}" for n, (_p, h, *_r) in ENGINES.items()
                          if f"/{n}/{h}" in text]
    assert offenders == []


# the handler's half -----------------------------------------------------------------------------


class _Ctx:
    """`ctx.run` as the SDK runs it: a TerminalError ends the run, anything else is retried."""

    def __init__(self):
        self.steps, self.cancelled = {}, []

    async def run(self, name, action, **_k):
        out = action()
        if asyncio.iscoroutine(out):
            out = await out
        self.steps[name] = out
        return out

    def key(self):
        return "k"

    def cancel_invocation(self, invocation_id):
        self.cancelled.append(invocation_id)


async def _begin(left_s, settings=None, optional=()):
    ctx = _Ctx()
    request = {"q": 1, "run_deadline_epoch_s": time.time() + left_s}
    limited = rl.begin_run(ctx, request, settings or rl.RunSettings(900), optional)
    return ctx, limited, request


def _run(coro):
    return asyncio.run(coro)


def test_the_stamped_deadline_is_taken_and_removed_from_the_request():
    ctx, limited, request = _run(_begin(50))
    assert 48 < limited.remaining() <= 50
    assert request == {"q": 1}                 # the engine's own request models never see it


def test_a_retry_keeps_the_first_attempts_deadline_and_adds_no_journal_step(monkeypatch):
    stamp, ctx = time.time() + 50, _Ctx()
    first = rl.begin_run(ctx, {"run_deadline_epoch_s": stamp}, rl.RunSettings(900))
    real = time.time
    monkeypatch.setattr(rl.time, "time", lambda: real() + 40)
    again = rl.begin_run(ctx, {"run_deadline_epoch_s": stamp}, rl.RunSettings(900))
    assert first.deadline == again.deadline == stamp and again.remaining() < 11
    assert ctx.steps == {}                     # a run in flight at an upgrade still replays


@pytest.mark.parametrize("stamp", ["inf", 9e12])
def test_a_direct_caller_cannot_extend_the_engines_own_limit(stamp):
    limited = rl.begin_run(_Ctx(), {"run_deadline_epoch_s": stamp}, rl.RunSettings(60))
    assert 58 < limited.remaining() <= 60


@pytest.mark.parametrize("stamp", [None, "soon", "nan", 10 ** 400, 0, -5, 1.0])
@pytest.mark.parametrize("make", ["async", "sync"])
def test_a_run_with_no_deadline_or_one_that_has_passed_makes_no_step(stamp, make):
    ran = []

    async def a():
        ran.append(1)

    async def go():
        ctx = _Ctx()
        request = {} if stamp is None else {"run_deadline_epoch_s": stamp}
        limited = rl.begin_run(ctx, request, rl.RunSettings(900))
        with pytest.raises(restate.TerminalError) as caught:
            await limited.run("work", a if make == "async" else lambda: ran.append(1))
        return ctx, caught.value

    ctx, err = _run(go())
    assert err.status_code == 504 and ctx.steps == {} and ran == []


def test_a_step_still_running_at_the_deadline_is_ended_terminally():
    async def go():
        ctx, limited, _ = await _begin(0.3)

        async def slow():
            await asyncio.sleep(5)

        t0 = time.monotonic()
        with pytest.raises(restate.TerminalError) as caught:
            await limited.run("work", slow)
        return time.monotonic() - t0, caught.value

    took, err = _run(go())
    assert took < 1.5 and err.status_code == 504
    assert "ENGINE_RUN_LIMIT_S=900 s" in str(err) and "'work'" in str(err)


@pytest.mark.parametrize("make", ["async", "sync"])
def test_no_step_starts_after_the_deadline(make):
    async def go():
        ctx, limited, _ = await _begin(0.05)
        await asyncio.sleep(0.1)
        ran = []

        async def a():
            ran.append(1)

        with pytest.raises(restate.TerminalError):
            await limited.run("late", a if make == "async" else lambda: ran.append(1))
        return ran

    assert _run(go()) == []


def test_a_failure_after_the_deadline_is_not_retried_and_one_before_it_is():
    async def go(left, wait):
        _ctx, limited, _ = await _begin(left)

        async def fails():
            time.sleep(wait)                   # blocks past the deadline: the timeout cannot fire first
            raise RuntimeError("model host refused")

        with pytest.raises(Exception) as caught:
            await limited.run("work", fails)
        return caught.value

    assert isinstance(_run(go(0.2, 0.4)), restate.TerminalError)
    early = _run(go(60, 0))
    assert type(early) is RuntimeError         # control: Restate still retries it


def test_a_steps_own_timeout_is_not_read_as_the_runs():
    async def go():
        _ctx, limited, _ = await _begin(60)

        async def own():
            raise TimeoutError("the step's own")

        with pytest.raises(TimeoutError, match="the step's own"):
            await limited.run("work", own)

    _run(go())


def test_a_terminal_error_keeps_its_own_code():
    async def go():
        _ctx, limited, _ = await _begin(0.01)

        async def pdp():
            time.sleep(0.05)
            raise restate.TerminalError("authorizer down", status_code=503)

        with pytest.raises(restate.TerminalError) as caught:
            await limited.run("work", pdp)
        return caught.value.status_code

    assert _run(go()) == 503


def test_an_optional_trailing_step_is_skipped_and_the_answer_stands():
    async def go():
        _ctx, limited, _ = await _begin(0.2, optional=("save-memory",))

        async def slow():
            await asyncio.sleep(5)

        first = await limited.run("save-memory", slow)
        second = await limited.run("save-memory", lambda: "never")
        return first, second

    assert _run(go()) == ("skipped-run-limit", "skipped-run-limit")


@pytest.mark.parametrize("name", ["AnalystService", "Neo4jExpertService"])
def test_saving_memory_is_the_optional_step(name):
    path, handler, *_ = ENGINES[name]
    assert "optional=('save-memory',)" in ast.unparse(_function(path, handler))


def test_control_a_step_inside_its_limit_answers_with_its_own_result_and_arguments():
    async def go():
        ctx, limited, _ = await _begin(60)

        async def ok():
            return "answer"

        assert await limited.run("a", ok) == "answer"
        assert await limited.run("b", lambda: "plain") == "plain"
        assert limited.key() == "k"            # everything else is the context's own
        return ctx.steps

    assert {"a": "answer", "b": "plain"}.items() <= _run(go()).items()


# the model loop -----------------------------------------------------------------------------------


class _Model:
    def __init__(self, hold=None):
        self.calls, self.hold, self.in_call = [], hold, threading.Event()

    def generate(self, *_a, **kwargs):
        self.calls.append(kwargs)
        self.in_call.set()
        if self.hold is not None:
            self.hold.wait(10)
        return "thought"


class LiteLLMModel(_Model):                    # named as smolagents names it
    pass


class OpenAIServerModel(_Model):
    def __init__(self, hold=None):
        super().__init__(hold)
        self.client = types.SimpleNamespace(max_retries=2)


class _Agent:
    """A smolagents loop: model call after model call, until it is told to stop."""

    def __init__(self, model, steps=50):
        self.model, self.steps, self.interrupted, self.ended = model, steps, False, threading.Event()

    def run(self, prompt):
        try:
            for _ in range(self.steps):
                self.model.generate([prompt])
                time.sleep(0.02)
            return f"answer to {prompt}"
        finally:
            self.ended.set()

    def interrupt(self):
        self.interrupted = True


def test_control_an_agent_inside_its_limit_answers():
    async def go():
        _ctx, limited, _ = await _begin(60)
        agent = _Agent(_Model(), steps=3)
        return await limited.agent_run(agent, "q"), agent.model.calls

    answer, calls = _run(go())
    assert answer == "answer to q" and calls == [{}, {}, {}]   # an unknown model gets no new argument


def test_at_the_deadline_the_loop_makes_no_further_model_call():
    async def go():
        _ctx, limited, _ = await _begin(0.4)
        agent = _Agent(_Model(), steps=500)

        async def step():
            return await limited.agent_run(agent, "q")

        with pytest.raises(restate.TerminalError):
            await limited.run("run-smolagent", step)
        at_limit = len(agent.model.calls)
        assert agent.ended.wait(2)
        return at_limit, len(agent.model.calls), agent.interrupted

    at_limit, after, interrupted = _run(go())
    assert 0 < at_limit <= after <= at_limit + 1 and after < 100
    assert interrupted


def test_a_cancel_stops_the_loop_after_the_call_in_flight():
    async def go():
        _ctx, limited, _ = await _begin(60)
        hold = threading.Event()
        agent = _Agent(_Model(hold), steps=500)
        task = asyncio.ensure_future(limited.agent_run(agent, "q"))
        await asyncio.to_thread(agent.model.in_call.wait, 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        hold.set()                             # the call in flight returns on its own
        assert await asyncio.to_thread(agent.ended.wait, 5)
        return len(agent.model.calls), agent.interrupted

    assert _run(go()) == (1, True)


def test_engine_das_own_limit_stops_the_loop_too():
    # `asyncio.wait_for(ctx.agent_run(...), timeout=_AGENT_TIMEOUT_S)`, as analyze_data writes it
    assert ("asyncio.wait_for(ctx.agent_run(agent, augmented_prompt, before_call=ceiling.check), "
            "timeout=_AGENT_TIMEOUT_S)" in ast.unparse(_function("agent_fleet/data_analyst/main.py", "analyze_data")))

    async def go():
        _ctx, limited, _ = await _begin(60)
        agent = _Agent(_Model(), steps=500)
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(limited.agent_run(agent, "q"), timeout=0.2)
        assert await asyncio.to_thread(agent.ended.wait, 5)
        return len(agent.model.calls), agent.interrupted

    calls, interrupted = _run(go())
    assert 0 < calls < 100 and interrupted


@pytest.mark.parametrize("cls", [LiteLLMModel, OpenAIServerModel])
def test_a_model_call_may_run_only_until_the_deadline_and_is_not_retried_past_it(cls):
    async def go():
        _ctx, limited, _ = await _begin(20)
        agent = _Agent(cls(), steps=1)
        await limited.agent_run(agent, "q")
        return agent.model

    model = _run(go())
    (kwargs,) = model.calls
    assert 18 < kwargs["timeout"] <= 20
    if cls is LiteLLMModel:
        assert kwargs["max_retries"] == 0
    else:
        assert model.client.max_retries == 0 and "max_retries" not in kwargs


@pytest.mark.parametrize("route, timeout", [
    ("litellm-openai", None), ("openai", None),
    # LiteLLM's message holds the timeout's digits, and smolagents reads this one as a rate limit.
    ("litellm-openai", 1.429),
])
def test_the_real_clients_stop_once_at_the_limit(route, timeout, monkeypatch):
    """The smolagents models an engine can be configured with, against a socket that never answers:
    ONE connection, ended at the deadline. Without `max_retries` each made three, and so did
    smolagents' own retries when the timeout's text held "429".

    LiteLLM repeats a failed call `litellm.num_retries` times more, a setting of the whole process that
    swarms makes 3 when it builds a model. Engine C is the only engine with swarms, and it runs no
    smolagents model, so here the setting is what those engines have: none."""
    smol = pytest.importorskip("smolagents")
    events, srv = [], socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(8)

    def serve():
        while True:
            try:
                conn, _ = srv.accept()
            except OSError:
                return
            events.append("accept")
            threading.Thread(target=_drain, args=(conn,), daemon=True).start()

    def _drain(conn):
        with contextlib.suppress(OSError):
            while conn.recv(1 << 16):
                pass
        events.append("closed")

    threading.Thread(target=serve, daemon=True).start()
    url = f"http://127.0.0.1:{srv.getsockname()[1]}/v1"
    if route == "openai":
        pytest.importorskip("openai")
        model = smol.OpenAIServerModel(model_id="m", api_base=url, api_key="x")
    else:
        pytest.importorskip("litellm")
        model = smol.LiteLLMModel(model_id="openai/m", api_base=url, api_key="x")
        import litellm  # noqa: PLC0415 - its import is slow and is not the call's time
        monkeypatch.setattr(litellm, "num_retries", None)
    model.retryer.wait_seconds = 0          # an unfixed run sleeps minutes between its attempts

    ended = threading.Event()

    class _One:
        def __init__(self):
            self.model = model

        def run(self, _prompt):
            given = {"timeout": timeout} if timeout else {}
            try:
                return self.model.generate(
                    [{"role": "user", "content": [{"type": "text", "text": "hi"}]}], **given)
            finally:
                ended.set()

    async def go():
        _ctx, limited, _ = await _begin(2.0)
        t0 = time.monotonic()
        with pytest.raises(Exception):
            await limited.agent_run(_One(), "q")
        return time.monotonic() - t0

    took = _run(go())
    # The run is over before its thread is. Count once the client itself has given up, so that a retry
    # is always seen, and once the socket's end has been read.
    assert ended.wait(30), "the client is still calling"
    until = time.monotonic() + 30
    while events.count("closed") < max(1, events.count("accept")) and time.monotonic() < until:
        time.sleep(0.02)
    srv.close()
    assert events == ["accept", "closed"], events
    # Wide: LiteLLM's first call is slow. Without the limit the call runs for the client's own 600 s.
    assert took < 30.0, took


@pytest.mark.parametrize("kind", ["LiteLLMModel", "OpenAIServerModel", "InferenceClientModel"])
def test_a_rate_limited_call_is_not_waited_out_inside_the_thread(kind):
    """Every smolagents client sleeps 2 to 16 minutes between three attempts of a real 429 too. It is
    the run's attempts that repeat it, inside the deadline."""
    smol = pytest.importorskip("smolagents")
    calls = []

    def limited_call(**_k):
        calls.append(1)
        raise RuntimeError("Error code: 429 - too many requests")

    chat = types.SimpleNamespace(completions=types.SimpleNamespace(create=limited_call))
    client = types.SimpleNamespace(completion=limited_call, chat=chat, chat_completion=limited_call)
    key = "token" if kind == "InferenceClientModel" else "api_key"
    model = getattr(smol, kind)(model_id="m", **{key: "x"})
    model.client = client
    model.retryer.wait_seconds = 0
    agent = types.SimpleNamespace(model=model, run=lambda _p: model.generate(
        [{"role": "user", "content": [{"type": "text", "text": "hi"}]}]))

    async def go():
        _ctx, limited, _ = await _begin(30)
        with pytest.raises(RuntimeError, match="429"):
            await limited.agent_run(agent, "q")

    _run(go())
    assert calls == [1]


def test_an_agent_whose_model_cannot_be_guarded_still_runs():
    async def go():
        _ctx, limited, _ = await _begin(60)
        agent = types.SimpleNamespace(run=lambda p: "ok", model=object())
        bare = types.SimpleNamespace(run=lambda p: "ok")
        return await limited.agent_run(agent, "q"), await limited.agent_run(bare, "q")

    assert _run(go()) == ("ok", "ok")


def test_a_baml_call_ends_at_the_deadline_or_with_the_run(monkeypatch):
    import baml_py
    made = []

    class _Abort:
        def __init__(self, timeout_ms=None):
            self.timeout_ms, self.aborted_ = timeout_ms, False
            made.append(self)

        def abort(self):
            self.aborted_ = True

    monkeypatch.setattr(baml_py, "AbortController", _Abort)

    async def go():
        _ctx, limited, _ = await _begin(30)
        options = limited.baml_options(collector="c")

        async def slow():
            await asyncio.sleep(5)

        task = asyncio.ensure_future(limited.run("format-baml", slow))
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return options

    options = _run(go())
    (controller,) = made
    assert options == {"collector": "c", "abort_controller": controller}
    assert 28_000 < controller.timeout_ms <= 30_000
    assert controller.aborted_                 # cancelling an await does not stop a BAML request


@pytest.mark.parametrize("path,call", [
    ("agent_fleet/restate_analyst/main.py", "b.ExtractPlatformScope"),
    ("agent_fleet/neo4j_expert/service.py", "b.FormatGraphResponse"),
    ("agent_fleet/weaviate_expert/service.py", "b.FormatKnowledgeResponse")])
def test_the_engines_baml_calls_carry_the_runs_abort(path, call):
    calls = [n for n in ast.walk(ast.parse(_src(path)))
             if isinstance(n, ast.Call) and ast.unparse(n.func) == call]
    assert calls
    for n in calls:
        kw = {k.arg: ast.unparse(k.value) for k in n.keywords}
        assert kw["baml_options"].startswith("ctx.baml_options("), kw
        if "neo4j" in path:                    # its formatting trace is read from the collector
            assert "collector=collector" in kw["baml_options"], kw


def _engine(name):
    stub = types.ModuleType("baml_client")
    stub.b = types.SimpleNamespace(with_options=lambda **_k: None)
    with stub_modules({"baml_client": stub}):
        if name == "W":
            import agent_fleet.weaviate_expert.service as mod
        else:
            import agent_fleet.neo4j_expert.service as mod
    return mod


@pytest.mark.parametrize("stamp", [{"run_deadline_epoch_s": 1}, {}], ids=["given-up", "left-over"])
@pytest.mark.parametrize("name,handler", [("E", "query_graph"), ("W", "query_knowledge")])
def test_a_retry_after_the_caller_gave_up_does_no_work(name, handler, stamp, monkeypatch):
    mod, ctx = _engine(name), _Ctx()
    if name == "W":                            # its client is opened outside any step
        monkeypatch.setattr(mod, "get_weaviate_client", lambda: None)
        monkeypatch.setattr(mod, "fetch_weaviate_schema", lambda *a: pytest.fail("a step ran"))
    else:
        monkeypatch.setattr(mod, "fetch_dynamic_schema_from_neo4j", lambda *a: pytest.fail("a step ran"))
    monkeypatch.setattr(mod, "get_smolagent_model", lambda *a, **k: pytest.fail("the model loop started"))
    with pytest.raises(restate.TerminalError) as caught:
        _run(getattr(mod, handler)(ctx, {"user_query": "q", "domain": "X", **stamp}))
    assert caught.value.status_code == 504 and ctx.steps == {}


@pytest.mark.parametrize("name", ["E", "W"])
def test_the_engines_service_declares_its_limits(name):
    mod = _engine(name)
    policy = mod.service.invocation_retry_policy
    assert policy.max_attempts == 3 and policy.on_max_attempts == "kill"
    assert mod.service.inactivity_timeout.total_seconds() > mod.RUN_SETTINGS.limit_s
    ctx = _Ctx()
    out = _run(mod.service.handlers["cancel_run"].fn(ctx, {"invocation_id": "inv_1abc"}))
    assert ctx.cancelled == ["inv_1abc"] and out == {"cancelled": "inv_1abc"}


@pytest.mark.parametrize("bad", [{}, {"invocation_id": ""}, {"invocation_id": "Service/x"}, None])
def test_cancel_run_refuses_what_is_not_an_invocation_id(bad):
    svc = restate.Service("X")
    rl.add_cancel_handler(svc)
    ctx = _Ctx()
    with pytest.raises(restate.TerminalError) as caught:
        _run(svc.handlers["cancel_run"].fn(ctx, bad))
    assert caught.value.status_code == 400 and ctx.cancelled == []


# the proxy's half -------------------------------------------------------------------------------


class _Ingress:
    """The Restate ingress: holds a run until told, names it by its idempotency key, cancels it."""

    def __init__(self, hold=None, status=200, fail=None, send_failures=0, body=b'{"ok": true}',
                 cancel_failures=0):
        self.hold, self.status, self.fail, self.body = hold, status, fail, body
        self.send_failures, self.cancel_failures = send_failures, cancel_failures
        self.calls, self.timeouts = [], []

    def transport(self):
        async def handle(request: httpx.Request) -> httpx.Response:
            path = request.url.path
            self.calls.append((path, json.loads(request.content or b"{}"),
                               request.headers.get("Idempotency-Key")))
            if path.endswith("/send"):
                if self.send_failures:
                    self.send_failures -= 1
                    return httpx.Response(503)
                return httpx.Response(202, json={"invocationId": "inv_42", "status": "PreviouslyAccepted"})
            if path.endswith("/cancel_run"):
                if self.cancel_failures:
                    self.cancel_failures -= 1
                    return httpx.Response(503)
                return httpx.Response(200, json={})
            if self.fail is not None:
                raise self.fail
            if self.hold is not None:
                await asyncio.sleep(self.hold)
            return httpx.Response(self.status, content=self.body)

        return httpx.MockTransport(handle)

    def install(self, monkeypatch):
        real, transport = httpx.AsyncClient, self.transport()

        def client(*a, **k):
            self.timeouts.append(k.get("timeout", 5.0))        # httpx's own default
            return real(transport=transport, **k)

        monkeypatch.setattr(rl.httpx, "AsyncClient", client)
        return self

    def kinds(self):
        return [p.rsplit("/", 1)[-1] for p, *_ in self.calls]


class _Request:
    def __init__(self, headers=None, gone_after=None, broken=False):
        self.headers, self._gone, self._broken = headers or {}, gone_after, broken

    async def receive(self):
        if self._broken:
            await asyncio.sleep(self._gone or 0)
            raise RuntimeError("nothing to receive")
        if self._gone is None:
            await asyncio.sleep(3600)
        await asyncio.sleep(self._gone)
        return {"type": "http.disconnect"}


async def _post(request, settings=None, payload=None):
    try:
        resp = await rl.run_engine(request, settings or rl.RunSettings(900), ingress="http://restate",
                                   service="Svc", handler="go", payload=payload or {"q": 1})
        return resp.status_code
    finally:
        while rl._STOPPING:                    # the cancel is detached; let it land
            await asyncio.gather(*list(rl._STOPPING))


def test_a_run_that_answers_is_relayed_and_never_cancelled(monkeypatch):
    ing = _Ingress(status=409).install(monkeypatch)
    t0 = time.time()
    assert _run(_post(_Request({"X-Run-Deadline-S": "100"}), payload={"run_deadline_epoch_s": 9e12})) == 409
    ((path, body, key),) = ing.calls
    assert path == "/Svc/go" and len(key) == 32
    # the proxy's deadline, not the one a client put in the body
    assert t0 + 85 < body["run_deadline_epoch_s"] < t0 + 100


def test_the_client_waits_at_least_as_long_as_the_proxy(monkeypatch):
    """httpx's default of 5 s would end, and so cancel, every longer run."""
    ing = _Ingress().install(monkeypatch)
    _run(_post(_Request()))
    (timeout,) = ing.timeouts
    assert timeout > rl.RunSettings(900).limits_for(None)[1] >= 900


def test_each_run_has_its_own_key(monkeypatch):
    ing = _Ingress().install(monkeypatch)
    _run(_post(_Request()))
    _run(_post(_Request()))
    assert len({k for *_rest, k in ing.calls}) == 2


def _assert_cancelled(ing):
    (_p, _b, key), (send, send_body, send_key), (cancel, cancel_body, _k) = ing.calls
    assert send == "/Svc/go/send" and send_key == key      # the key names the running invocation
    assert send_body == {"run_deadline_epoch_s": 0}        # and were it new, it ends at once
    assert cancel == "/Svc/cancel_run" and cancel_body == {"invocation_id": "inv_42"}


def test_when_the_wait_ends_the_run_is_cancelled(monkeypatch):
    ing = _Ingress(hold=30).install(monkeypatch)
    t0 = time.monotonic()
    with pytest.raises(rl.RunGivenUp) as caught:
        _run(_post(_Request({"X-Run-Deadline-S": "1"})))
    assert time.monotonic() - t0 < 1.5                     # before the caller's own second and a bit
    assert caught.value.status == 504 and "ENGINE_RUN_LIMIT_S" in str(caught.value)
    _assert_cancelled(ing)


def test_when_the_caller_hangs_up_the_run_is_cancelled(monkeypatch):
    ing = _Ingress(hold=30).install(monkeypatch)
    t0 = time.monotonic()
    with pytest.raises(rl.RunGivenUp) as caught:
        _run(_post(_Request(gone_after=0.2)))
    assert time.monotonic() - t0 < 2 and caught.value.status == 499
    _assert_cancelled(ing)


def test_when_the_proxys_own_task_is_cancelled_the_run_is(monkeypatch):
    ing = _Ingress(hold=30).install(monkeypatch)

    async def go():
        task = asyncio.ensure_future(_post(_Request()))
        await asyncio.sleep(0.2)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    _run(go())
    _assert_cancelled(ing)


def test_when_the_ingress_call_breaks_midway_the_run_is_cancelled(monkeypatch):
    ing = _Ingress(fail=httpx.ReadError("reset")).install(monkeypatch)
    with pytest.raises(httpx.ReadError):
        _run(_post(_Request()))
    _assert_cancelled(ing)


def test_a_run_that_never_reached_restate_is_not_cancelled(monkeypatch):
    ing = _Ingress(fail=httpx.ConnectError("refused")).install(monkeypatch)
    with pytest.raises(httpx.ConnectError):
        _run(_post(_Request()))
    assert ing.kinds() == ["go"]


def test_a_cancel_that_fails_is_tried_again(monkeypatch):
    real_sleep = asyncio.sleep
    ing = _Ingress(hold=30, send_failures=2).install(monkeypatch)
    monkeypatch.setattr(rl.asyncio, "sleep", lambda s: real_sleep(min(s, 0.01) if s in (1, 2) else s))
    with pytest.raises(rl.RunGivenUp):
        _run(_post(_Request(gone_after=0.1)))
    assert ing.kinds() == ["go", "send", "send", "send", "cancel_run"]


def test_a_cancel_that_is_refused_is_tried_again(monkeypatch):
    """`cancel_run` answering an error is a run still going, not a cancelled one."""
    real_sleep = asyncio.sleep
    ing = _Ingress(hold=30, cancel_failures=1).install(monkeypatch)
    monkeypatch.setattr(rl.asyncio, "sleep", lambda s: real_sleep(min(s, 0.01) if s in (1, 2) else s))
    with pytest.raises(rl.RunGivenUp):
        _run(_post(_Request(gone_after=0.1)))
    assert ing.kinds() == ["go", "send", "cancel_run", "send", "cancel_run"]


def test_a_request_that_cannot_say_its_caller_left_does_not_start_the_wait_again(monkeypatch):
    ing = _Ingress(hold=30).install(monkeypatch)
    t0 = time.monotonic()
    with pytest.raises(rl.RunGivenUp) as caught:
        _run(_post(_Request({"X-Run-Deadline-S": "2"}, gone_after=1.2, broken=True)))
    assert time.monotonic() - t0 < 3.0 and caught.value.status == 504
    _assert_cancelled(ing)


def test_a_request_that_cannot_say_its_caller_left_still_gets_its_answer(monkeypatch):
    ing = _Ingress(hold=0.2).install(monkeypatch)
    assert _run(_post(_Request(broken=True))) == 200
    assert ing.kinds() == ["go"]


@contextlib.contextmanager
def _served(app):
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.02)
    try:
        yield f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}"
    finally:
        server.should_exit = True
        thread.join(5)


@pytest.mark.parametrize("middleware", [False, True], ids=["plain", "behind-BaseHTTPMiddleware"])
@pytest.mark.parametrize("leaves", [True, False], ids=["hangs-up", "waits"])
def test_a_real_caller_that_hangs_up_over_http_cancels_the_run(middleware, leaves):
    """A real server, a real client, and the ingress as a second real server. Engine W's app has
    BaseHTTPMiddleware, which wraps the request's receive."""
    seen: list = []
    ingress, proxy = FastAPI(), FastAPI()

    @ingress.post("/Svc/go")
    async def go():
        seen.append("go")
        await asyncio.sleep(8 if leaves else 0.6)
        return {"answer": 1}

    @ingress.post("/Svc/go/send")
    async def send():
        seen.append("send")
        return JSONResponse({"invocationId": "inv_7"}, status_code=202)

    @ingress.post("/Svc/cancel_run")
    async def cancel(request: Request):
        seen.append((await request.json())["invocation_id"])
        return {}

    if middleware:
        async def passthrough(request, call_next):
            return await call_next(request)
        proxy.add_middleware(BaseHTTPMiddleware, dispatch=passthrough)

    with _served(ingress) as ingress_url:
        @proxy.post("/engine")
        async def engine(request: Request):
            payload = await request.json()
            try:
                resp = await rl.run_engine(request, rl.RunSettings(60), ingress=ingress_url,
                                           service="Svc", handler="go", payload=payload)
                return JSONResponse(resp.json(), status_code=resp.status_code)
            except rl.RunGivenUp as exc:
                return JSONResponse({}, status_code=exc.status)

        with _served(proxy) as proxy_url:
            if leaves:
                with pytest.raises(httpx.ReadTimeout):
                    httpx.post(f"{proxy_url}/engine", json={"q": 1}, timeout=3)
            else:
                assert httpx.post(f"{proxy_url}/engine", json={"q": 1}, timeout=30).json() == {"answer": 1}
            for _ in range(250 if leaves else 10):
                if "inv_7" in seen:
                    break
                time.sleep(0.02)
    assert seen == (["go", "send", "inv_7"] if leaves else ["go"])


# the callers --------------------------------------------------------------------------------------

#: every place that calls an engine run's proxy: (file, how its own timeout is written, its headers)
CALLERS = [
    ("src/iagent/defs/dynamic_supervisor.py", "SPECIALIST_TIMEOUT_S", "_run_deadline(", 1),
    ("src/iagent/defs/dynamic_supervisor.py", "GENERALIST_TIMEOUT_S", "_run_deadline(", 1),
    ("src/iagent/defs/agent_routers.py", "_ENGINE_TIMEOUT_S", "_RUN_DEADLINE", 3),
    ("agent_fleet/restate_analyst/spo_step_executor.py", "STEP_HTTP_TIMEOUT", "headers", 4),
    ("agent_fleet/restate_analyst/orchestrator/discovery.py", "TOOL_HTTP_TIMEOUT_S", "headers", 1),
    ("agent_fleet/restate_analyst/main.py", "AGENT_HTTP_TIMEOUT", "headers", 1),
]


@pytest.mark.parametrize("path,timeout,headers,count", CALLERS, ids=[f"{c[0].split('/')[-1]}:{c[1]}" for c in CALLERS])
def test_each_caller_sends_the_timeout_it_waits_for(path, timeout, headers, count):
    # The analyst's two human-task posts share its setting, and reach no engine.
    posts = [{k.arg: ast.unparse(k.value) for k in n.keywords} for n in ast.walk(ast.parse(_src(path)))
             if isinstance(n, ast.Call)
             and (ast.unparse(n.func).endswith(".post") or ast.unparse(n.func) == "post_engine_run")
             and not (n.args and "/human" in ast.unparse(n.args[0]))]
    matched = [kw for kw in posts if kw.get("timeout") == timeout]
    assert len(matched) == count
    for kw in matched:
        assert headers in kw["headers"], kw
        if headers == "_run_deadline(":
            assert kw["headers"].rstrip(")").endswith(timeout), kw     # its own, not the other one's
    if path.endswith("spo_step_executor.py"):      # which of its posts can be an engine run: below
        assert [kw["headers"] for kw in matched].count("_with_deadline(headers)") == 2
    elif headers == "headers":
        assert f"headers['X-Run-Deadline-S'] = str({timeout})" in ast.unparse(ast.parse(_src(path)))


def test_the_supervisors_header_is_the_timeout_and_keeps_the_others():
    from iagent.defs import dynamic_supervisor as ds
    assert ds._run_deadline({"X-Trace-Id": "t"}, 300) == {"X-Trace-Id": "t", "X-Run-Deadline-S": "300"}


def test_the_triggers_header_is_their_timeout():
    from iagent.defs import agent_routers as ar
    assert ar._RUN_DEADLINE == {"X-Run-Deadline-S": str(ar._ENGINE_TIMEOUT_S)}


@pytest.fixture
def executor(monkeypatch):
    spec = importlib.util.spec_from_file_location(
        "spo_step_executor_seal", _REPO / "agent_fleet/restate_analyst/spo_step_executor.py")
    mod = importlib.util.module_from_spec(spec)
    monkeypatch.setitem(sys.modules, spec.name, mod)   # its dataclasses look their module up
    spec.loader.exec_module(mod)
    return mod


def test_the_step_executors_header_is_its_timeout_and_keeps_the_others(executor):
    assert executor._with_deadline({"a": "b"}) == {
        "a": "b", "X-Run-Deadline-S": str(executor.STEP_HTTP_TIMEOUT)}


@pytest.mark.parametrize("capability,sent", [("mesh:anything", True), ("origin.write", False)])
@pytest.mark.parametrize("jwt", [None, "t"])
def test_a_direct_call_says_how_long_it_waits_unless_it_is_an_internal_write(
        executor, monkeypatch, capability, sent, jwt):
    """A mesh verb's endpoint can be an engine run; an internal write's never is."""
    posts = []

    def post(url, **kw):
        posts.append(kw)
        raise RuntimeError("sent")

    monkeypatch.setattr(executor, "check_can_invoke", lambda *a, **k: True)
    monkeypatch.setattr(executor, "mint_case_runner_token", lambda: "t")
    monkeypatch.setattr(executor.requests, "post", post)
    with pytest.raises(RuntimeError, match="sent"):
        executor.execute_direct_call({"id": "s", "capability": capability, "endpoint": "http://e/x"},
                                     {"authz_id": "a@x", **({"user_jwt": jwt} if jwt else {})})
    deadline = {"X-Run-Deadline-S": str(executor.STEP_HTTP_TIMEOUT)} if sent else {}
    assert [p["headers"] for p in posts] == [{"Authorization": "Bearer t", **deadline}]
    assert posts[0]["timeout"] == executor.STEP_HTTP_TIMEOUT


def test_a_declared_query_is_no_engine_run_and_sends_no_deadline():
    tree = ast.parse(_src("agent_fleet/restate_analyst/spo_step_executor.py"))
    [fn] = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "execute_declared_query"]
    assert "_with_deadline" not in ast.unparse(fn) and "/declared_query" in ast.unparse(fn)


def test_a_callers_header_names_the_one_the_proxy_reads():
    assert rl.CALLER_HEADER == "X-Run-Deadline-S"
