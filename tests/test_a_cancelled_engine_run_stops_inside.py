"""A cancelled engine run stops inside the engine: its model call is cut off and nothing follows it.

Architect, 2026-11-29: "A cancelled run must stop inside the engine. Today dropped attempts keep
working." A worker thread blocked on a model call cannot be told to stop, so a dropped attempt held
the model host until its answer came.

The model host is a local socket that reads a request and stays silent; no model runs. The client is
the real LiteLLM one behind smolagents' LiteLLMModel, the loop is smolagents' own, and the cancel
comes through the real Restate SDK, whose wire frames are written by hand. What a live Restate sends
is not measured here.

Run: uv run pytest tests/test_a_cancelled_engine_run_stops_inside.py -q
"""
from __future__ import annotations

import asyncio
import concurrent.futures
import contextvars
import json
import socket
import struct
import threading
import time
import types

import pytest
import restate

from agent_fleet.utils import restate_run_limit as rl


class _Host:
    """A model host. Silent, it holds every request; otherwise it answers with a completion."""

    def __init__(self, replies=()):
        self._listen = socket.create_server(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self._listen.getsockname()[1]}/v1"
        self.replies, self.asked = list(replies), 0
        self.held, self.left = threading.Event(), threading.Event()
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        while True:
            try:
                conn, _ = self._listen.accept()
            except OSError:
                return
            threading.Thread(target=self._serve, args=(conn,), daemon=True).start()

    def _serve(self, conn):
        with conn:
            try:
                self._answer(conn)
            except OSError:
                self.left.set()

    def _answer(self, conn):
        data = b""
        while True:
            while b"\r\n\r\n" not in data:
                chunk = conn.recv(65536)
                if not chunk:
                    return
                data += chunk
            head, _, data = data.partition(b"\r\n\r\n")
            size = next(int(x.split(b":")[1]) for x in head.split(b"\r\n") if x.lower().startswith(b"content-length"))
            while len(data) < size:
                data += conn.recv(65536)
            data = data[size:]
            self.asked += 1
            if not self.replies:
                self.held.set()
                if conn.recv(1) == b"":
                    self.left.set()
                return
            body = json.dumps({"id": "1", "object": "chat.completion", "created": 1, "model": "m", "choices": [
                {"index": 0, "finish_reason": "stop", "message": self.replies.pop(0)}],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}}).encode()
            conn.sendall(b"HTTP/1.1 200 OK\r\ncontent-type: application/json\r\ncontent-length: "
                         + str(len(body)).encode() + b"\r\n\r\n" + body)

    def close(self):
        self._listen.close()


def _call(name, **arguments):
    return {"role": "assistant", "content": None, "tool_calls": [
        {"id": "c", "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}]}


@pytest.fixture
def host():
    made = []

    def make(replies=()):
        made.append(_Host(replies))
        return made[-1]

    yield make
    for h in made:
        h.close()


def _agent(url, tools=()):
    from smolagents import LiteLLMModel, ToolCallingAgent
    return ToolCallingAgent(tools=list(tools), model=LiteLLMModel(
        model_id="openai/m", api_base=url, api_key="none"), verbosity_level=0)


def _tool(fn):
    from smolagents import tool

    @tool
    def look(q: str) -> str:
        """Looks.

        Args:
            q: what to look for
        """
        return fn(q)

    return look


class _Ctx:
    async def run(self, _name, action, **_k):
        return await action()


def _limited(left=60.0):
    return rl.begin_run(_Ctx(), {"run_deadline_epoch_s": time.time() + left}, rl.RunSettings(900), ())


def _ended():
    """Wraps an agent's run so a test can see the worker thread return."""
    done = threading.Event()

    def watch(agent):
        run = agent.run

        def wrapped(prompt):
            try:
                return run(prompt)
            finally:
                done.set()

        agent.run = wrapped
        return agent

    return done, watch


async def _wait(event, s):
    return await asyncio.to_thread(event.wait, s)


def test_control_a_run_left_alone_answers(host):
    h, asked = host([_call("look", q="x"), _call("final_answer", answer="DONE")]), []
    agent = _agent(h.url, [_tool(lambda q: asked.append(q) or "found")])
    assert asyncio.run(_limited().agent_run(agent, "q")) == "DONE"
    assert h.asked == 2 and asked == ["x"]


def test_a_cancel_cuts_the_call_in_flight(host):
    async def go():
        h = host()
        done, watch = _ended()
        task = asyncio.ensure_future(_limited().agent_run(watch(_agent(h.url)), "q"))
        assert await _wait(h.held, 30)
        task.cancel()
        at = time.monotonic()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert await _wait(h.left, 5) and await _wait(done, 5)
        return time.monotonic() - at, h.asked

    took, asked = asyncio.run(go())
    assert asked == 1 and took < 5


def test_control_the_host_is_not_left_before_a_cancel(host):
    async def go():
        h = host()
        done, watch = _ended()
        task = asyncio.ensure_future(_limited().agent_run(watch(_agent(h.url)), "q"))
        assert await _wait(h.held, 30)
        early = await _wait(h.left, 1.5) or done.is_set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert await _wait(done, 5)
        return early

    assert asyncio.run(go()) is False


def test_the_deadline_cuts_it_too(host):
    async def go():
        h = host()
        done, watch = _ended()
        limited = _limited(3.0)
        agent = watch(_agent(h.url))

        async def step():
            return await limited.agent_run(agent, "q")

        with pytest.raises(restate.TerminalError) as caught:
            await limited.run("run-smolagent", step)
        assert await _wait(h.left, 5) and await _wait(done, 5)
        return caught.value.status_code, h.asked

    assert asyncio.run(go()) == (504, 1)


def test_a_call_that_fails_fails_as_the_client_says():
    # Bound and closed, never accepted on: on Linux a close does not end another thread's accept().
    with socket.create_server(("127.0.0.1", 0)) as s:
        url = f"http://127.0.0.1:{s.getsockname()[1]}/v1"

    with pytest.raises(Exception) as caught:
        asyncio.run(_limited().agent_run(_agent(url), "q"))
    assert "Connection error" in str(caught.value) or "InternalServerError" in str(caught.value)


def test_the_calls_own_timeout_is_not_the_polls():
    """`concurrent.futures.TimeoutError` is the builtin one: a call that raised it has ended."""
    class _Client:
        async def acompletion(self, **_k):
            raise TimeoutError("the call's own")

    async def go():
        stop = threading.Event()
        cut = rl._CutClient(_Client(), asyncio.get_running_loop(), stop)
        try:
            return await asyncio.wait_for(asyncio.to_thread(cut.completion), 5)
        finally:
            stop.set()                              # a thread that still waits would never end

    with pytest.raises(TimeoutError, match="the call's own"):
        asyncio.run(go())


def test_a_streamed_call_is_the_clients_own():
    client = types.SimpleNamespace(completion=lambda **k: ("sync", k), acompletion=None)

    async def go():
        return rl._CutClient(client, asyncio.get_running_loop(), threading.Event()).completion(stream=True)

    assert asyncio.run(go()) == ("sync", {"stream": True})


def test_the_async_call_uses_the_sync_calls_http_client():
    """LiteLLM's async default is another HTTP client, which reads neither the proxy settings nor
    the certificate settings the engines run with."""
    from litellm.llms.custom_httpx.http_handler import AsyncHTTPHandler

    agent = _agent("http://127.0.0.1:9/v1")

    async def go():
        before = agent.model.client
        _limited()._guard_model(agent.model, threading.Event())
        return before

    import litellm
    was = litellm.disable_aiohttp_transport
    try:
        asyncio.run(go())
        assert litellm.disable_aiohttp_transport is True
        assert AsyncHTTPHandler._should_use_aiohttp_transport() is False
    finally:
        litellm.disable_aiohttp_transport = was


def _at_once(host, runs, pool=None):
    """Answers of `runs` runs started together, and the requests their hosts saw."""
    async def go():
        if pool is not None:
            asyncio.get_running_loop().set_default_executor(concurrent.futures.ThreadPoolExecutor(pool))
        hosts = [host([_call("final_answer", answer="DONE")]) for _ in range(runs)]

        async def one(h):
            limited, agent = _limited(8.0), _agent(h.url)

            async def step():
                return await limited.agent_run(agent, "q")

            return await limited.run("run-smolagent", step)

        answers = await asyncio.gather(*map(one, hosts), return_exceptions=True)
        return answers, [h.asked for h in hosts]

    return asyncio.run(go())


@pytest.mark.parametrize("pool,runs", [(1, 1), (2, 2), (2, 5), (4, 4)])
def test_runs_at_once_do_not_take_the_threads_their_calls_need(host, pool, runs):
    assert _at_once(host, runs, pool) == (["DONE"] * runs, [1] * runs)


def test_runs_past_the_number_of_threads_wait_their_turn(host, monkeypatch):
    monkeypatch.setattr(rl, "_RUN_THREADS", concurrent.futures.ThreadPoolExecutor(2))
    assert _at_once(host, 5) == (["DONE"] * 5, [1] * 5)


def test_as_many_runs_go_at_once_as_before():
    assert rl._RUN_THREADS._max_workers == concurrent.futures.ThreadPoolExecutor()._max_workers


def test_a_run_has_its_callers_context():
    var = contextvars.ContextVar("var", default="none")
    agent = types.SimpleNamespace(model=None, run=lambda p: (p, var.get()))

    async def go():
        var.set("the caller's")
        return await _limited().agent_run(agent, "q")

    assert asyncio.run(go()) == ("q", "the caller's")


def test_a_run_cancelled_in_the_line_never_starts(monkeypatch):
    threads = concurrent.futures.ThreadPoolExecutor(1)
    monkeypatch.setattr(rl, "_RUN_THREADS", threads)
    started, go_on = [], threading.Event()
    first = types.SimpleNamespace(model=None, run=lambda p: started.append(p) or go_on.wait(10))
    second = types.SimpleNamespace(model=None, run=started.append)

    async def go():
        one = asyncio.ensure_future(_limited().agent_run(first, "first"))
        two = asyncio.ensure_future(_limited().agent_run(second, "second"))
        await asyncio.sleep(0.2)
        two.cancel()
        await asyncio.gather(two, return_exceptions=True)
        go_on.set()
        return await one

    assert asyncio.run(go()) is True
    threads.shutdown(wait=True)
    assert started == ["first"]


def test_no_tool_starts_past_the_deadline(host):
    asked = []
    h = host([_call("look", q="x")])
    limited, agent = _limited(5.0), _agent(h.url, [_tool(lambda q: asked.append(q) or "found")])
    generate = agent.model.generate

    def late(*a, **k):                              # it answers in time, and the deadline passes after it
        out = generate(*a, **k)
        limited.deadline = time.time() - 1
        return out

    agent.model.generate = late
    with pytest.raises(Exception, match="the run was stopped"):
        asyncio.run(limited.agent_run(agent, "q"))
    assert h.asked == 1 and asked == []


def test_no_tool_starts_after_a_cancel(host):
    asked = []

    async def go():
        h = host([_call("look", q="x")])
        done, watch = _ended()
        agent = watch(_agent(h.url, [_tool(lambda q: asked.append(q) or "found")]))
        sent, cancelled = threading.Event(), threading.Event()
        limited = _limited()
        task = None

        generate = agent.model.generate

        def held(*a, **k):                          # the call has returned; its tool has not started
            out = generate(*a, **k)
            sent.set()
            cancelled.wait(10)
            return out

        agent.model.generate = held
        task = asyncio.ensure_future(limited.agent_run(agent, "q"))
        assert await _wait(sent, 30)
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        cancelled.set()
        assert await _wait(done, 5)
        return h.asked

    assert asyncio.run(go()) == 1 and asked == []


def test_before_call_stands_in_front_of_every_call_and_its_raise_replaces_it(host):
    h, seen = host([_call("look", q="x"), _call("final_answer", answer="DONE")]), []

    def check(messages, tools):
        seen.append((len(messages), sorted(t.name for t in tools)))
        if len(seen) == 2:
            raise ValueError("not sent")

    agent = _agent(h.url, [_tool(lambda q: "found")])
    with pytest.raises(Exception, match="not sent"):
        asyncio.run(_limited().agent_run(agent, "q", before_call=check))
    assert h.asked == 1 and [n for _, n in seen] == [["final_answer", "look"]] * 2
    assert seen[1][0] > seen[0][0] > 0


def test_a_stopped_run_is_not_measured_again(host):
    seen = []

    async def go():
        limited = _limited(-1)
        agent = _agent(host().url)
        with pytest.raises(Exception):
            await limited.agent_run(agent, "q", before_call=lambda *a: seen.append(a))

    asyncio.run(go())
    assert seen == []


@pytest.mark.parametrize("stopped", ["cut", "past", "running"])
def test_work_inside_a_tool_can_ask(stopped):
    limited = _limited(-1 if stopped == "past" else 60)
    if stopped == "cut":
        limited._abort_models()
    if stopped == "running":
        assert limited.check() is None
        return
    with pytest.raises(rl.RunStopped):
        limited.check()


def test_a_model_that_is_not_litellms_is_left_as_it_is():
    class _Model:
        client = types.SimpleNamespace(acompletion=None)

        def generate(self, *_a, **_k):
            return None

    model, agent = _Model(), types.SimpleNamespace(run=lambda p: p)
    agent.model = model

    async def go():
        return await _limited().agent_run(agent, "q")

    assert asyncio.run(go()) == "q" and model.client is _Model.client


# through the SDK ---------------------------------------------------------------------------------------

START, INPUT, SIGNAL, END = 0x0000, 0x0400, 0xFBFF, 0x0003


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


class _Attempt:
    """One attempt of an invocation, as the server streams it to the SDK."""

    def __init__(self, app, service, handler, body):
        self.inbox, self.out, self.status = asyncio.Queue(), b"", None
        self.scope = {"type": "http", "method": "POST", "path": f"/invoke/{service}/{handler}", "headers": [
            (b"content-type", b"application/vnd.restate.invocation.v5")], "extensions": {}, "http_version": "2"}
        start = _field(1, b"0123456789abcdef") + _field(2, b"inv_1") + _field(3, 1)
        self.send(_frame(START, start) + _frame(INPUT, _field(14, _field(1, body))))
        self.task = asyncio.ensure_future(app(self.scope, self.inbox.get, self._take))

    async def _take(self, message):
        self.status = message.get("status", self.status)
        self.out += message.get("body", b"")

    def send(self, data, more=True):
        self.inbox.put_nowait({"type": "http.request", "body": data, "more_body": more})

    def cancel(self):
        self.send(_frame(SIGNAL, _field(2, 1) + _field(4, b"")))

    def drop(self):
        self.inbox.put_nowait({"type": "http.disconnect"})

    async def until_end(self, s=10):
        until = time.monotonic() + s
        while END not in _kinds(self.out):
            assert time.monotonic() < until, (self.status, [hex(k) for k in _kinds(self.out)])
            await asyncio.sleep(0.02)


def _service(agent):
    service = restate.Service("Double")

    @service.handler()
    async def ask(ctx: restate.Context, request: dict) -> str:
        limited = rl.begin_run(ctx, request, rl.RunSettings(900), ())

        async def run_smolagent() -> str:
            return str(await limited.agent_run(agent, "q"))

        return await limited.run("run-smolagent", run_smolagent)

    return restate.app(services=[service])


async def _attempt(host_, replies=()):
    h = host_(replies)
    done, watch = _ended()
    body = json.dumps({"run_deadline_epoch_s": time.time() + 60}).encode()
    return h, done, _Attempt(_service(watch(_agent(h.url))), "Double", "ask", body)


def test_control_an_attempt_left_alone_proposes_its_answer(host):
    async def go():
        h, done, attempt = await _attempt(host, [_call("final_answer", answer="DONE")])
        assert await _wait(done, 30)
        until = time.monotonic() + 5
        while b"DONE" not in attempt.out and time.monotonic() < until:
            await asyncio.sleep(0.02)
        out = attempt.out
        attempt.drop()
        await asyncio.wait_for(asyncio.gather(attempt.task, return_exceptions=True), 5)
        return out

    assert b"DONE" in asyncio.run(go())


def test_a_cancelled_invocation_leaves_the_model_host(host):
    async def go():
        h, done, attempt = await _attempt(host)
        assert await _wait(h.held, 30)
        attempt.cancel()
        await attempt.until_end()
        attempt.send(b"", more=False)                # the server closes its half once it has the end
        assert await _wait(h.left, 5) and await _wait(done, 5)
        await asyncio.wait_for(attempt.task, 5)
        return h.asked

    assert asyncio.run(go()) == 1


def test_a_dropped_attempt_leaves_the_model_host(host):
    async def go():
        h, done, attempt = await _attempt(host)
        assert await _wait(h.held, 30)
        attempt.drop()
        assert await _wait(h.left, 5) and await _wait(done, 5)
        await asyncio.wait_for(asyncio.gather(attempt.task, return_exceptions=True), 5)
        return h.asked

    assert asyncio.run(go()) == 1
