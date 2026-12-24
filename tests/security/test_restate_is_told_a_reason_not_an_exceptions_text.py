"""What Restate is told, and logs, about a failed handler or step holds a reason, not the exception's
text; and no failure is retried more or less often for it (saf's ruling of 2026-12-24).

Every case goes through the library's own server over its wire format, twice: a service as it was on
master and the same service with `failures_without_text`. The messages the library sends the server must
be the same in kind and order. Only their text differs.

Run: uv run --frozen --extra agent-fleet python -m pytest tests/security/test_restate_is_told_a_reason_not_an_exceptions_text.py -q
"""
from __future__ import annotations

import ast
import asyncio
import logging
import struct
import subprocess
import time
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import restate
from pydantic import BaseModel
from restate.exceptions import SdkInternalBaseException, SuspendedException
from restate.server_context import DisconnectedException

from agent_fleet.utils import restate_edge
from agent_fleet.utils.failure_text import sha8
from agent_fleet.utils.restate_edge import failures_without_text

ROOT = Path(__file__).resolve().parents[2]
TEXT = "cannot reach db-7.plant.internal as svc_probe"
OURS = "the row names no audience"

START, INPUT, OUTPUT, END = 0x0000, 0x0400, 0x0401, 0x0003
SUSPENDED, ERROR, PROPOSED = 0x0001, 0x0002, 0x0005
#: The messages that end an attempt, or that the attempt then waits on the server for.
LAST = {END, ERROR, SUSPENDED, PROPOSED}


class DriverError(Exception):
    """A type of its own, to check that the type is kept."""


# ── one attempt, as the server sees it ──────────────────────────────────────────────────────────────

def _field(number: int, value) -> bytes:
    if isinstance(value, int):
        return bytes([number << 3, value])
    return bytes([number << 3 | 2, len(value)]) + value


def _frame(kind: int, body: bytes) -> bytes:
    return struct.pack(">HHI", kind, 0, len(body)) + body


def _frames(raw: bytes) -> list[tuple[int, bytes]]:
    out = []
    while len(raw) >= 8:
        kind, _flags, size = struct.unpack(">HHI", raw[:8])
        out.append((kind, raw[8:8 + size]))
        raw = raw[8 + size:]
    return out


async def _attempt(body, edge: bool, tried: int = 0, closed: bool = False) -> list[tuple[int, bytes]]:
    """One attempt of an invocation whose handler is `body`, after `tried` failed ones. The server then
    sends back what the first of them stored, and the count."""
    stored = [f for f in await _attempt(body, edge) if f[0] not in LAST] if tried else []
    service = restate.Service("Double", invocation_context_managers=[failures_without_text] if edge else None)

    @service.handler()
    async def go(ctx: restate.Context, request: dict) -> dict:
        return await body(ctx)

    app, inbox, out = restate.app(services=[service]), asyncio.Queue(), bytearray()

    async def send(message):
        out.extend(message.get("body", b""))

    scope = {"type": "http", "method": "POST", "path": "/invoke/Double/go", "http_version": "2",
             "extensions": {}, "headers": [(b"content-type", b"application/vnd.restate.invocation.v5")]}
    start = _field(1, b"0123456789abcdef") + _field(2, b"inv_1") + _field(3, 1 + len(stored))
    if tried:
        start += _field(7, tried)
    inbox.put_nowait({"type": "http.request", "more_body": True,
                      "body": _frame(START, start) + _frame(INPUT, _field(14, _field(1, b"{}")))
                      + b"".join(_frame(*f) for f in stored)})
    if closed:
        inbox.put_nowait({"type": "http.request", "more_body": False, "body": b""})
    task = asyncio.ensure_future(app(scope, inbox.get, send))
    stop = time.monotonic() + 10
    while not LAST & {k for k, _ in _frames(bytes(out))} and not task.done():
        assert time.monotonic() < stop, _frames(bytes(out))
        await asyncio.sleep(0.01)
    await asyncio.sleep(0.05)
    inbox.put_nowait({"type": "http.disconnect"})
    await asyncio.wait_for(asyncio.gather(task, return_exceptions=True), 5)
    return _frames(bytes(out))


def _kinds(frames) -> list[int]:
    return [k for k, _ in frames]


@pytest.fixture
def told(caplog, capfd):
    """`told(body)` gives the kinds sent without the edge, the kinds sent with it, and everything the
    second attempt sent, logged or printed."""
    caplog.set_level(logging.DEBUG)

    def run(body, tried: int = 0, closed: bool = False):
        before = _kinds(asyncio.run(_attempt(body, False, tried, closed)))
        caplog.clear()
        capfd.readouterr()
        frames = asyncio.run(_attempt(body, True, tried, closed))
        wire = b"".join(b for _, b in frames).decode("utf-8", "replace")
        return before, _kinds(frames), wire, caplog.text + "".join(capfd.readouterr())
    return run


def _is_a_reason(said: str, kind: str = "DriverError", text: str = TEXT) -> None:
    assert text not in said and "plant.internal" not in said and "svc_probe" not in said, said
    assert f"reason=error type={kind} sha8={sha8(text)}" in said, said


# ── a handler ───────────────────────────────────────────────────────────────────────────────────────

async def _raises(ctx):
    raise DriverError(TEXT)


async def _raises_from(ctx):
    try:
        raise ValueError(TEXT)
    except ValueError as exc:
        raise DriverError(TEXT) from exc


async def _raises_during(ctx):
    try:
        raise ValueError(TEXT)
    except ValueError:
        raise DriverError(TEXT)


async def _raises_during_a_terminal(ctx):
    """What is raised decides. The terminal one was being handled, so the library tries again."""
    try:
        raise restate.TerminalError(TEXT)
    except restate.TerminalError:
        raise DriverError(TEXT)


@pytest.mark.parametrize("body", [_raises, _raises_from, _raises_during, _raises_during_a_terminal])
def test_a_failed_handler_is_tried_again_and_its_text_is_held_back(told, body):
    before, after, wire, logged = told(body)
    assert ERROR in before and OUTPUT not in before, "the control: the library asks for another try"
    assert after == before
    _is_a_reason(wire)
    _is_a_reason(logged)
    assert "a Restate handler failed: " in logged


def test_the_CONTROL_without_the_edge_the_text_is_sent_and_logged(caplog):
    frames = asyncio.run(_attempt(_raises, False))
    assert any(TEXT.encode() in body for _, body in frames) and TEXT in caplog.text


async def _ends(ctx):
    raise restate.TerminalError(OURS, status_code=409)


async def _ends_by_its_cause(ctx):
    try:
        raise restate.TerminalError(OURS, status_code=409)
    except restate.TerminalError as exc:
        raise DriverError(TEXT) from exc


async def _ends_by_a_further_cause(ctx):
    try:
        await _ends_by_its_cause(ctx)
    except DriverError as exc:
        raise ValueError(TEXT) from exc


@pytest.mark.parametrize("body", [_ends, _ends_by_its_cause, _ends_by_a_further_cause])
def test_a_terminal_failure_ends_the_invocation_with_its_own_words(told, body):
    before, after, wire, logged = told(body)
    assert OUTPUT in before and END in before and ERROR not in before
    assert after == before
    assert OURS in wire and TEXT not in wire
    assert "a Restate handler failed" not in logged and TEXT not in logged


async def _sleeps(ctx):
    await ctx.sleep(timedelta(hours=1))         # the server has closed its side: the attempt is suspended


async def _sleeps_and_wraps(ctx):
    try:
        await ctx.sleep(timedelta(hours=1))
    except SdkInternalBaseException as exc:     # what no code of ours should do, and the library allows for
        raise DriverError(TEXT) from exc


@pytest.mark.parametrize("body", [_sleeps, _sleeps_and_wraps])
def test_a_suspended_attempt_is_no_failure(told, body):
    before, after, wire, logged = told(body, closed=True)
    assert before[-1] == SUSPENDED and ERROR not in before and OUTPUT not in before
    assert after == before
    assert TEXT not in wire and "a Restate" not in logged


@pytest.mark.parametrize("exc", [SuspendedException(), DisconnectedException(), asyncio.CancelledError()],
                         ids=["suspended", "disconnected", "cancelled"])
def test_what_stops_an_attempt_from_outside_passes_through(monkeypatch, exc):
    """The library raises these where it waits on the connection. Raised by hand in a handler they leave
    it waiting, so this one is tested on the edge alone."""
    monkeypatch.setattr(restate_edge, "current_context", lambda: SimpleNamespace(run=None, run_typed=None))

    async def through():
        async with failures_without_text():
            raise exc

    def step():
        raise exc

    with pytest.raises(type(exc)) as seen:
        asyncio.run(through())
    assert seen.value is exc
    with pytest.raises(type(exc)) as seen:
        restate_edge._step(step)()
    assert seen.value is exc


def test_a_handler_that_answers_is_untouched(told):
    async def answers(ctx):
        return {"answer": "DONE"}

    before, after, wire, logged = told(answers)
    assert after == before == [OUTPUT, END] and "DONE" in wire
    assert "a Restate" not in logged


# ── a step ──────────────────────────────────────────────────────────────────────────────────────────

def _plain(fail):
    def step() -> dict:
        return fail()
    return step


def _awaited(fail):
    async def step() -> dict:
        return fail()
    return step


def _by_run(step, **opts):
    async def body(ctx):
        return await ctx.run("step", step, **opts)
    return body


def _by_run_typed(step, **opts):
    async def body(ctx):
        return await ctx.run_typed("step", step, restate.RunOptions(**opts))
    return body


def _fails():
    raise DriverError(TEXT)


def _fails_from_a_terminal():
    try:
        raise restate.TerminalError(OURS)
    except restate.TerminalError as exc:
        raise DriverError(TEXT) from exc


def _fails_for_good():
    raise restate.TerminalError(OURS, status_code=409)


STEPS = pytest.mark.parametrize("start", [_by_run, _by_run_typed])
FORMS = pytest.mark.parametrize("form", [_plain, _awaited])


@STEPS
@FORMS
@pytest.mark.parametrize("fail", [_fails, _fails_from_a_terminal])
def test_a_failed_step_is_tried_again_and_its_text_is_held_back(told, start, form, fail):
    before, after, wire, logged = told(start(form(fail)))
    assert ERROR in before and PROPOSED not in before, "the control: the library asks for another try"
    assert after == before
    _is_a_reason(wire)
    _is_a_reason(logged)
    assert logged.count("a Restate step failed: ") == 1


@STEPS
@FORMS
def test_a_step_is_given_up_after_the_same_number_of_tries(told, start, form):
    body, kinds = start(form(_fails), max_attempts=3), []
    for tried in range(3):
        before, after, wire, _ = told(body, tried)
        assert after == before
        _is_a_reason(wire)
        kinds.append(PROPOSED in after)
    assert kinds == [False, False, True], "the third try is the last, and the library then says so for good"


@STEPS
@FORMS
def test_a_terminal_step_is_not_tried_again_and_keeps_its_own_words(told, start, form):
    before, after, wire, logged = told(start(form(_fails_for_good)))
    assert PROPOSED in before and ERROR not in before
    assert after == before
    assert OURS in wire and "a Restate step failed" not in logged


@STEPS
@FORMS
def test_a_step_that_answers_is_untouched(told, start, form):
    before, after, wire, logged = told(start(form(lambda: {"answer": "DONE"})))
    assert PROPOSED in before and ERROR not in before
    assert after == before
    assert "DONE" in wire and "a Restate" not in logged


class Row(BaseModel):
    name: str


async def _named(first: str, *, second: str) -> Row:
    return Row(name=first + second)


def _named_plain(first: str, *, second: str) -> Row:
    return Row(name=first + second)


@pytest.mark.parametrize("step", [_named, _named_plain])
def test_a_typed_step_keeps_its_arguments_and_its_return_type(told, step):
    async def body(ctx):
        return await ctx.run_typed("step", step, restate.RunOptions(), "DO", second="NE")

    before, after, wire, _ = told(body)
    assert after == before and '{"name":"DONE"}' in wire


# ── every service, and the place named ──────────────────────────────────────────────────────────────

#: Lane sdk's file. The architect assigns it with the registrar's `/health`.
NOT_YET = {"agent_fleet/mesh_registrar/v2_restate.py"}
KINDS = {"Service", "Workflow", "VirtualObject"}


def services(source: str) -> list[tuple[int, bool]]:
    """Each Restate object made in `source`: its line, and whether the edge stands on it."""
    found = []
    for n in ast.walk(ast.parse(source)):
        name = getattr(n.func, "id", getattr(n.func, "attr", "")) if isinstance(n, ast.Call) else ""
        if name in KINDS and n.args:
            found.append((n.lineno, any(k.arg == "invocation_context_managers"
                                        and "failures_without_text" in ast.unparse(k.value) for k in n.keywords)))
    return found


def test_every_restate_object_in_the_fleet_has_the_edge():
    files = subprocess.run(["git", "grep", "-lE", r"\b(import restate|from restate)\b", "--", "agent_fleet/*.py",
                            "src/*.py"], cwd=ROOT, capture_output=True, text=True, check=True).stdout.split()
    made = {f: services((ROOT / f).read_text(encoding="utf-8")) for f in files}
    bare = {f for f, found in made.items() if any(not held for _, held in found)}
    assert bare == NOT_YET
    assert sum(len(v) for v in made.values()) >= 17, "the control: the search still finds the fleet's objects"


def test_control_a_bare_object_is_seen():
    assert services('s = Service("A")\nw = restate.Workflow("B", invocation_context_managers=[failures_without_text])\n') \
        == [(1, False), (2, True)]


def test_the_line_names_the_place_in_our_own_code(told, tmp_path, monkeypatch):
    from agent_fleet.utils import uncaught
    ours = tmp_path / "src" / "iagent" / "work.py"
    ours.parent.mkdir(parents=True)
    ours.write_text("def work(exc):\n    raise exc\n", encoding="utf-8")
    monkeypatch.setattr(uncaught, "_OURS", tmp_path / "agent_fleet")
    scope: dict = {}
    exec(compile(ours.read_text(encoding="utf-8"), str(ours), "exec"), scope)

    async def body(ctx):
        scope["work"](DriverError(TEXT))

    assert "at=iagent/work.py:2:work" in told(body)[3]
