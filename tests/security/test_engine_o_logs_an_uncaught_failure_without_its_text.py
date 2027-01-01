"""AN EXCEPTION NO ROUTE CAUGHT: THE SAME 500, AND NOT A WORD OF ITS TEXT IN THE LOG.

The web server prints an uncaught exception whole, with its message and the message of every exception
behind it. That was the known limit of `test_engine_o_says_a_reason_not_an_exceptions_text.py`.

The tests run a real uvicorn on a local socket and read everything the process logs, because the
printing is uvicorn's own: a test client would not show it. The control runs the same app without the
middleware and must see the message.

Run: uv run --frozen --extra agent-fleet python -m pytest tests/security/test_engine_o_logs_an_uncaught_failure_without_its_text.py -q
"""
from __future__ import annotations

import ast
import asyncio
import contextlib
import logging
import socket
import threading
import time
from pathlib import Path

import httpx
import pytest
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import StreamingResponse
from fastapi.testclient import TestClient
from pydantic import BaseModel

from agent_fleet.utils import uncaught
from agent_fleet.utils.failure_text import sha8
from agent_fleet.utils.uncaught import UncaughtFailure

ROOT = Path(__file__).resolve().parents[2]
MESSAGE = "Couldn't connect to graph.invalid:7687 with MATCH (n)"
BEHIND = "the row said 192.0.2.7"
PIECES = ("graph.invalid", "MATCH (n)", "192.0.2.7", "Traceback")


class _Shape(BaseModel):
    n: int


def _app(with_middleware: bool = True, *, inner: bool = True, lifespan=None) -> FastAPI:
    app = FastAPI(lifespan=lifespan)

    @app.get("/raises/{typed}")
    async def raises(typed: str):
        try:
            raise ValueError(BEHIND)
        except ValueError as exc:
            raise RuntimeError(MESSAGE) from exc

    @app.get("/wrong-shape", response_model=_Shape)
    async def wrong_shape():
        return {"n": MESSAGE}               # FastAPI's own error repeats what the route returned

    @app.get("/refuses")
    async def refuses():
        raise HTTPException(403, "no grant")

    @app.get("/cut")
    async def cut():
        async def body():
            yield b"half"
            raise RuntimeError(MESSAGE)
        return StreamingResponse(body())

    if inner:                               # engine O has one of these too
        @app.middleware("http")
        async def outer(request, call_next):
            if request.url.path == "/outer":
                raise RuntimeError(MESSAGE)
            return await call_next(request)

    if with_middleware:
        app.add_middleware(UncaughtFailure, log=logging.getLogger("engine-under-test"), engine="E")
    return app


@pytest.fixture
def ask(caplog, monkeypatch):
    """Serve an app on a free local port and ask it. Gives (reply or the client's error, the log)."""
    servers = []
    for name in ("uvicorn", "uvicorn.error"):
        # Another test in the process may have started a server with uvicorn's own log settings,
        # which keep these records from the root logger. The controls below failed that way.
        monkeypatch.setattr(logging.getLogger(name), "propagate", True)
        monkeypatch.setattr(logging.getLogger(name), "disabled", False)

    def go(app, path):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(uvicorn.Config(app, log_config=None, lifespan="off"))
        thread = threading.Thread(target=lambda: asyncio.run(server.serve(sockets=[sock])), daemon=True)
        thread.start()
        servers.append((server, thread))
        until = time.monotonic() + 20
        while not server.started and time.monotonic() < until:
            time.sleep(0.01)
        assert server.started
        with caplog.at_level(logging.INFO):
            try:
                got = httpx.get(f"http://127.0.0.1:{sock.getsockname()[1]}{path}", timeout=20, trust_env=False)
            except httpx.HTTPError as exc:
                got = exc
            server.should_exit = True       # the log is whole once the server has ended
            thread.join(20)
        assert not thread.is_alive()
        # The access line repeats the path; what is held here is what the failure itself adds.
        kept = [r for r in caplog.records if r.name != "uvicorn.access" and not r.name.startswith("httpx")]
        return got, "\n".join(logging.Formatter().format(r) for r in kept)

    yield go
    for server, thread in servers:
        server.should_exit = True
        thread.join(20)


def _same_500(got) -> None:
    assert (got.status_code, got.text, got.headers["content-type"]) == (
        500, "Internal Server Error", "text/plain; charset=utf-8")


def test_control_without_it_the_server_prints_the_message(ask):
    got, log = ask(_app(with_middleware=False), "/raises/typed-by-the-caller")
    _same_500(got)
    assert all(p in log for p in PIECES), log


def test_the_reply_is_the_same_500_and_the_log_has_no_text(ask):
    got, log = ask(_app(), "/raises/typed-by-the-caller")
    _same_500(got)
    assert ("[E] an exception no route caught: route=raises reason=error type=RuntimeError "
            f"sha8={sha8(MESSAGE)} at=") in log
    assert not [p for p in (*PIECES, "typed-by-the-caller") if p in log], log


@pytest.mark.parametrize("path, kind", [("/wrong-shape", "ResponseValidationError"), ("/outer", "RuntimeError")])
def test_an_error_outside_the_routes_own_code_is_held_too(ask, path, kind):
    got, log = ask(_app(), path)
    _same_500(got)
    assert f"type={kind} " in log and not [p for p in PIECES if p in log], log


def test_a_refusal_is_not_touched(ask):
    got, log = ask(_app(), "/refuses")
    assert (got.status_code, got.json()) == (403, {"detail": "no grant"})
    assert "no route caught" not in log


def test_a_reply_cut_in_the_middle_stays_cut(ask):
    got, log = ask(_app(inner=False), "/cut")
    assert isinstance(got, httpx.RemoteProtocolError), got
    assert "type=RuntimeError" in log and not [p for p in PIECES if p in log], log


def test_control_starlettes_own_middleware_already_ends_a_cut_reply_as_whole(ask):
    """`@app.middleware("http")` ends the body itself when the route's stream breaks, so in an engine
    that has one the caller sees a whole reply, with or without this change. Only the log differs."""
    got, log = ask(_app(with_middleware=False), "/cut")
    assert (got.status_code, got.text) == (200, "half") and MESSAGE in log
    got, _ = ask(_app(), "/cut")
    assert (got.status_code, got.text) == (200, "half")


def test_the_line_says_where_in_our_code(tmp_path, monkeypatch):
    """The last frame of ours, not the library's below it; its path from our root; no source line."""
    ours, theirs = tmp_path / "engine" / "main.py", tmp_path / "site-packages" / "driver.py"
    ours.parent.mkdir()
    theirs.parent.mkdir()
    theirs.write_text("def call():\n    raise RuntimeError('secret words')\n", encoding="utf-8")
    ours.write_text("def reads(call):\n    note = 1\n    call()\ndef route(call):\n    reads(call)\n", encoding="utf-8")
    monkeypatch.setattr(uncaught, "_OURS", (tmp_path,))
    a, b = {}, {}
    exec(compile(theirs.read_text(encoding="utf-8"), str(theirs), "exec"), a)
    exec(compile(ours.read_text(encoding="utf-8"), str(ours), "exec"), b)
    with pytest.raises(RuntimeError) as out:
        b["route"](a["call"])               # two frames of ours: the later one is where it was raised
    assert uncaught._raised_at(out.value) == "engine/main.py:3:reads"
    # A group raised here, in no code of ours, still gives the place of the member that has one.
    group = ExceptionGroup("tasks", [ValueError("secret words"), ExceptionGroup("inner", [out.value])])
    assert uncaught._raised_at(group) == "engine/main.py:3:reads"
    assert uncaught._raised_at(ExceptionGroup("tasks", [ValueError("secret words")])) == "-"


def test_the_line_is_an_error(ask, caplog):
    ask(_app(), "/raises/x")
    assert [r.levelname for r in caplog.records if "no route caught" in r.getMessage()] == ["ERROR"]


def test_what_is_not_a_request_is_passed_on():
    """The engine's startup and shutdown come through here too."""
    ran = []

    @contextlib.asynccontextmanager
    async def lifespan(_app):
        ran.append("started")
        yield
        ran.append("stopped")

    with TestClient(_app(lifespan=lifespan)):
        assert ran == ["started"]
    assert ran == ["started", "stopped"]


def test_a_cancel_passes_through():
    async def app(*_):
        raise asyncio.CancelledError

    with pytest.raises(asyncio.CancelledError):
        asyncio.run(UncaughtFailure(app, logging.getLogger("x"), "E")({"type": "http"}, None, None))


def test_engine_o_carries_it_outside_every_other_but_the_process_log():
    """Read from the source, so that a later `add_middleware` or `@app.middleware` turns this red.
    `ProcessLog` raises nothing of its own and answers nothing, so it is the one that may be outside."""
    tree = ast.parse((ROOT / "agent_fleet/ontology_service/main.py").read_text(encoding="utf-8"))
    added = [n for n in ast.walk(tree) if isinstance(n, ast.Call)
             and ast.unparse(n.func) in ("app.add_middleware", "app.middleware")]
    last = [ast.unparse(n) for n in sorted(added, key=lambda n: n.lineno)[-2:]]
    assert last == ["app.add_middleware(UncaughtFailure, log=_failure_log, engine='Engine O')",
                    "app.add_middleware(ProcessLog)"]


def test_the_middleware_itself_is_under_the_seal():
    from test_engine_o_says_a_reason_not_an_exceptions_text import text_sites
    source = (ROOT / "agent_fleet/utils/uncaught.py").read_text(encoding="utf-8")
    # `exc.__traceback__` is read for file, line and function; the source line and message are not.
    assert not text_sites(source.replace("_raised_at(exc)", "type(exc)"), "uncaught.py")
    assert "format_exc" not in source and "exc_info" not in source
