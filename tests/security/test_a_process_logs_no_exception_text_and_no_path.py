"""WHAT A PROCESS LOGS ABOUT A FAILURE AND ABOUT A REQUEST (saf, 2026-12-24).

Whoever writes the line -- the server, a library, or our own `logger.exception` -- a logged exception
is its reason, its type, its hash and the place in our code, and a request is its method, the matched
route's template, the HTTP version and the status.

The first tests run a small app under the real servers, started both ways, and read all they printed.
The seal at the end reads the source: every app adds `ProcessLog`, last.

KNOWN LIMITS. A failure while a module is imported comes before any app exists, so Python prints it.
A message that a caller of the logger built from an exception, without `exc_info`, is that caller's.
"""
from __future__ import annotations

import ast
import asyncio
import importlib
import logging
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from agent_fleet.utils import process_log
from agent_fleet.utils.failure_text import sha8

REPO = Path(__file__).resolve().parents[2]

APP = '''
import asyncio, logging, os, sys, threading
sys.path.insert(0, os.environ["ZQ_REPO"])
from contextlib import asynccontextmanager
from fastapi import FastAPI, WebSocket
from fastapi.responses import PlainTextResponse
from agent_fleet.utils.process_log import ProcessLog

MODE = os.environ.get("ZQ_MODE", "")


def fail(where):
    try:
        raise ConnectionRefusedError(f"zq-inner-{where}")
    except ConnectionRefusedError as exc:
        raise RuntimeError(f"zq-outer-{where}") from exc


@asynccontextmanager
async def lifespan(app):
    if MODE == "start":
        fail("start")
    yield
    if MODE == "stop":
        fail("stop")


app = FastAPI(lifespan=lifespan)


@app.get("/parts/{part}")
async def part(part: str):
    return part


@app.get("/numbers/{number:int}")
async def number(number: int):
    return "ok"


@app.websocket("/live/{part}")
async def live(ws: WebSocket, part: str, who: str):
    if who == "zq-status":
        await ws.send_denial_response(PlainTextResponse("no", status_code=418))
        return
    if who == "zq-query":
        await ws.accept()
    await ws.close()


@app.get("/fails/{part}")
async def fails(part: str):
    fail(part)


@app.get("/behind/{part}")
async def behind(part: str):
    async def _work():
        fail(part)
    asyncio.create_task(_work())
    await asyncio.sleep(0.05)
    import gc; gc.collect()
    t = threading.Thread(target=fail, args=(part,)); t.start(); t.join()
    try:
        fail(part)
    except RuntimeError:
        logging.getLogger("zq").exception("our own words")
    return "ok"


async def mounted(scope, receive, send):
    await PlainTextResponse("ok")(scope, receive, send)

app.mount("/mounted", mounted)

inner = FastAPI()


@inner.get("/in/{part}")
@app.get("/second/{part}")
@app.get("/first/{part}")
async def shared(part: str):
    return "ok"

app.mount("/sub", inner)


@app.middleware("http")
async def early(request, call_next):
    if "zq-early" in request.url.query:
        return PlainTextResponse("no", status_code=403)
    return await call_next(request)

if MODE != "without":
    app.add_middleware(ProcessLog)

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host="127.0.0.1", port=int(os.environ["ZQ_PORT"]))
'''

COMMAND = {
    "uvicorn, command line": ["-m", "uvicorn", "zq_app:app", "--host", "127.0.0.1", "--port", "{port}"],
    "uvicorn, h11": ["-m", "uvicorn", "zq_app:app", "--host", "127.0.0.1", "--port", "{port}",
                     "--http", "h11", "--ws", "wsproto"],
    "uvicorn, from code": ["zq_app.py"],
    "hypercorn": ["-m", "hypercorn", "zq_app:app", "--bind", "127.0.0.1:{port}"],
}
UVICORN = [name for name in COMMAND if name != "hypercorn"]


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Served:
    def __init__(self, tmp: Path, server: str, mode: str = "") -> None:
        (tmp / "zq_app.py").write_text(APP, encoding="utf-8")
        self.port = _free_port()
        self.log = tmp / "out.log"
        env = {**os.environ, "ZQ_REPO": str(REPO), "ZQ_MODE": mode, "ZQ_PORT": str(self.port),
               "PYTHONPATH": str(tmp), "PYTHONUNBUFFERED": "1", "PYTHONDONTWRITEBYTECODE": "1"}
        with self.log.open("wb") as out:
            self.process = subprocess.Popen(
                [sys.executable, *(a.format(port=self.port) for a in COMMAND[server])],
                cwd=tmp, env=env, stdout=out, stderr=subprocess.STDOUT)

    def up(self) -> Served:
        for _ in range(300):
            assert self.process.poll() is None, self.text()
            with socket.socket() as s:
                if s.connect_ex(("127.0.0.1", self.port)) == 0:
                    return self
            time.sleep(0.1)
        raise AssertionError("it did not listen")

    def get(self, path: str, method: str = "GET") -> int:
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", method=method)
        try:
            with urllib.request.urlopen(request, timeout=20) as r:
                return r.status
        except urllib.error.HTTPError as exc:
            return exc.code

    def upgrade(self, path: str) -> int:
        """Ask for a WebSocket, and give the status of the answer."""
        with socket.create_connection(("127.0.0.1", self.port), timeout=20) as s:
            s.sendall((f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: Upgrade\r\n"
                       "Upgrade: websocket\r\nSec-WebSocket-Version: 13\r\n"
                       "Sec-WebSocket-Key: MDEyMzQ1Njc4OWFiY2RlZg==\r\n\r\n").encode())
            with s.makefile("rb") as answer:
                return int(answer.readline().split()[1])

    def end(self) -> str:
        self.process.terminate()
        self.process.wait(timeout=30)
        return self.text()

    def text(self) -> str:
        return self.log.read_text(encoding="utf-8", errors="replace")


@pytest.fixture
def serve(tmp_path):
    started = []

    def _serve(server: str, mode: str = "") -> Served:
        started.append(Served(tmp_path, server, mode))
        return started[-1]

    yield _serve
    for one in started:
        if one.process.poll() is None:
            one.process.kill()
            one.process.wait(timeout=30)


# ── A REQUEST ───────────────────────────────────────────────────────────────────────────────────

ASKED = [  # path, method, status, what the line has in place of the path
    ("/parts/zq-part?who=zq-query", "GET", 200, "GET /parts/{part}"),
    ("/parts/zq-part?who=zq-query", "POST", 405, "POST /parts/{part}"),
    ("/parts/zq-part?who=zq-early", "GET", 403, "GET /parts/{part}"),
    ("/mounted/zq-part?who=zq-query", "GET", 200, "GET /mounted"),
    # One function serves both, and a third route inside the app mounted at /sub.
    ("/first/zq-part", "GET", 200, "GET /first/{part}"),
    ("/second/zq-part", "GET", 200, "GET /second/{part}"),
    ("/sub/in/zq-part?who=zq-query", "GET", 200, "GET /sub"),
    ("/sub/none/zq-part?who=zq-query", "GET", 404, "GET /sub"),
    ("/zq-part?who=zq-query", "GET", 404, "GET unmatched"),
    ("/zq-part?who=zq-early", "GET", 403, "GET unmatched"),
    ("/parts/zq-part", "PROPFIND", 405, "other /parts/{part}"),
    ("/fails/zq-part?who=zq-query", "GET", 500, "GET /fails/{part}"),
]


@pytest.mark.parametrize("server", UVICORN)
def test_a_request_line_has_the_routes_template(serve, server):
    served = serve(server).up()
    for path, method, status, _ in ASKED:
        assert served.get(path, method) == status, (path, method)
    said = served.end()
    assert "zq-" not in said and "PROPFIND" not in said, said
    lines = re.findall(r'127\.0\.0\.1:\d+ - "([^"]*)" (\d+)', said)
    assert lines == [(f"{shown} HTTP/1.1", str(status)) for _, _, status, shown in ASKED], said


ATTEMPTS = [  # path, the answer's status, what the line has after the client
    ("/live/zq-part?who=zq-query", 101, '"WebSocket /live/{part}" [accepted]'),
    ("/live/zq-part?who=zq-close", 403, '"WebSocket /live/{part}" 403'),
    ("/live/zq-part?who=zq-status", 418, '"WebSocket /live/{part}" 418'),
    ("/zq-part?who=zq-query", 403, '"WebSocket unmatched" 403'),
]


@pytest.mark.parametrize("server", UVICORN)
def test_a_websocket_attempts_line_has_the_routes_template(serve, server):
    served = serve(server).up()
    for path, status, _ in ATTEMPTS:
        assert served.upgrade(path) == status, path
    said = served.end()
    assert "zq-" not in said, said
    assert re.findall(r'127\.0\.0\.1:\d+ - ("WebSocket .*)', said) == [shown for _, _, shown in ATTEMPTS], said


@pytest.mark.parametrize("server", UVICORN)
def test_CONTROL_without_it_the_same_attempts_show_the_path(serve, server):
    served = serve(server, "without").up()
    for path, status, _ in ATTEMPTS:
        assert served.upgrade(path) == status, path
    said = served.end()
    for path, _, shown in ATTEMPTS:
        assert f'"WebSocket {path}" {shown.split()[-1]}' in said, said


#: More digits than Python turns into a number, so matching the path to its route raises.
LONG = "/numbers/" + "7" * 5000


@pytest.mark.parametrize("server", UVICORN)
def test_a_request_whose_line_cannot_have_a_template_is_answered_as_before(serve, server):
    served = serve(server).up()
    assert served.get(f"{LONG}?who=zq-early") == 403
    said = served.end()
    # Twenty digits: a process id or a port may hold a short run of sevens, never this one.
    assert "7" * 20 not in said and "zq-" not in said and "Traceback" not in said, said
    assert '"GET (a path that could not be matched: type=ValueError) HTTP/1.1" 403' in said, said


@pytest.mark.parametrize("server", UVICORN)
def test_CONTROL_without_it_the_same_requests_show_the_path(serve, server):
    served = serve(server, "without").up()
    served.get("/parts/zq-part?who=zq-query")
    served.get("/fails/zq-part")
    said = served.end()
    assert "/parts/zq-part?who=zq-query" in said and "zq-inner-zq-part" in said


@pytest.mark.parametrize(("name", "words", "values", "said"), [
    ("uvicorn.access", "%s asked %s", ("me", "/zq-part"), "a request, logged in a form"),
    ("uvicorn.error", '%s - "WebSocket %s" %s %s', ("me", "/zq-part", 1, 2), "a request, logged in a form"),
    ("uvicorn.error", 'me - "WebSocket /zq-part" 403', None, "a request, logged in a form"),
    ("uvicorn.access", "%s %s %s %s %s", ("me", ["zq"], "/zq-part", "1.1", 200),
     "a request's log line could not be built: type=TypeError"),
])
def test_a_record_in_a_form_it_does_not_know_shows_nothing_of_it(name, words, values, said):
    record = logging.LogRecord(name, 20, "x", 1, words, values, None)
    assert process_log._RequestLine().filter(record) is True
    assert record.getMessage().startswith(said) and "zq" not in record.getMessage()


def test_the_servers_other_lines_stay():
    record = logging.LogRecord("uvicorn.error", 20, "x", 1, "Started server process [%d]", (7,), None)
    assert process_log._RequestLine().filter(record) is True
    assert record.getMessage() == "Started server process [7]"


# ── A FAILURE ───────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("server", COMMAND)
def test_a_failure_while_serving_is_logged_without_its_text(serve, server):
    served = serve(server).up()
    assert served.get("/fails/zq-part") == 500
    assert served.get("/behind/zq-part") == 200
    said = served.end()
    assert "zq-" not in said and "Traceback" not in said, said
    what = f"type=RuntimeError sha8={sha8('zq-outer-zq-part')} at="
    # The request, the forgotten task, the thread and our own `exception`: each its own line.
    lines = [line for line in said.splitlines() if what in line]
    assert len(lines) == 4, said
    assert all("reason=unreachable_refused" in line for line in lines), said
    assert sum("our own words reason=" in line for line in lines) == 1
    assert sum("Task exception was never retrieved reason=" in line for line in lines) == 1
    assert sum("an exception ended a thread: reason=" in line for line in lines) == 1


@pytest.mark.parametrize("server", COMMAND)
def test_a_start_that_fails_is_logged_without_its_text_and_the_process_ends(serve, server):
    """With the exit code it has without us: hypercorn's is 0."""
    served = serve(server, "start")
    assert served.process.wait(timeout=60) == (0 if server == "hypercorn" else 3)
    said = served.text()
    assert "zq-" not in said, said
    assert f"did not start: reason=unreachable_refused type=RuntimeError sha8={sha8('zq-outer-start')}" in said


@pytest.mark.parametrize("server", COMMAND)
def test_a_stop_that_fails_is_logged_without_its_text(serve, server):
    said = serve(server, "stop").up().end()
    assert "zq-" not in said, said
    assert f"did not stop: reason=unreachable_refused type=RuntimeError sha8={sha8('zq-outer-stop')}" in said


@pytest.mark.parametrize("server", COMMAND)
def test_CONTROL_without_it_a_failed_request_shows_its_text(serve, server):
    served = serve(server, "without").up()
    served.get("/fails/zq-part")
    assert "zq-outer-zq-part" in served.end()


@pytest.fixture
def lines(caplog):
    process_log._install_the_record_factory()
    caplog.set_level("DEBUG")
    return lambda: [r.getMessage() for r in caplog.records]


def _raised(exc: BaseException) -> BaseException:
    try:
        raise exc
    except BaseException as raised:  # noqa: BLE001
        return raised


def test_the_words_and_the_values_of_a_line_stay_and_an_exception_among_them_does_not(lines, caplog):
    exc = _raised(ValueError("zq-text"))
    log = logging.getLogger("zq")
    log.error("read %s of %d: %s", "parts", 3, exc, exc_info=exc)
    log.error("read %(what)s: %(why)s", {"what": "parts", "why": exc}, exc_info=exc)
    log.error("100% of it", exc_info=exc)
    log.error("bad %d", "zq-kept", exc_info=exc)
    log.info("nothing raised: %s", "zq-kept")
    log.error("50%% of it", exc_info=exc)
    said = lines()
    short = f"reason=error type=ValueError sha8={sha8('zq-text')}"
    assert said[0].startswith(f"read parts of 3: {short} {short} at=")
    assert said[1].startswith(f"read parts: {short} {short} at=")
    assert said[2].startswith(f"100% of it {short} at=")
    assert said[3].startswith(f"bad %d {short} at=")
    assert said[4] == "nothing raised: zq-kept"
    assert said[5].startswith(f"50%% of it {short} at="), "without values, logging changes no word"
    assert "zq-text" not in caplog.text and "Traceback" not in caplog.text


class _Raises:
    def __init__(self, kind: type[Exception]) -> None:
        self.kind = kind

    def __str__(self) -> str:
        raise self.kind("zq-text")


class _SaysNothing(Exception):
    def __str__(self) -> str:
        return None  # type: ignore[return-value]  # noqa: PLE0307 - what is tested


class _CannotSay(Exception):
    def __str__(self) -> str:
        raise RuntimeError("zq-text")


#: What is logged, with what values, and which exception with it.
CANNOT_BE_BUILT = {
    "a value, RuntimeError": ("read %s", (_Raises(RuntimeError),), ValueError("zq-text")),
    "a value, AttributeError": ("read %s", (_Raises(AttributeError),), ValueError("zq-text")),
    "a value, KeyError": ("read %s", (_Raises(KeyError),), ValueError("zq-text")),
    "the message, RuntimeError": (_Raises(RuntimeError), (), ValueError("zq-text")),
    "the message, TypeError": (_Raises(TypeError), (), ValueError("zq-text")),
    "the exception raises": ("read %s", ("zq-value",), _CannotSay("zq-text")),
    "the exception says None": ("read %s", ("zq-value",), _SaysNothing("zq-text")),
    "an exception among the values": ("read %s", (_CannotSay("zq-text"),), ValueError("zq-text")),
}


@pytest.mark.parametrize("name", CANNOT_BE_BUILT)
def test_a_log_call_never_raises_into_the_code_that_logs(lines, caplog, name):
    words, values, exc = CANNOT_BE_BUILT[name]
    exc = _raised(exc)
    logging.getLogger("zq").error(words, *values, exc_info=exc)
    if name == "a value, KeyError":  # taken for a value that does not fit the words
        assert lines()[0].startswith("read %s reason=error type=ValueError")
    else:
        assert lines() == [f"a log line that could not be built: type={type(exc).__name__}"]
    assert "zq-text" not in caplog.text and "Traceback" not in caplog.text


@pytest.mark.parametrize("exc", [_CannotSay("zq-text"), _SaysNothing("zq-text")])
def test_a_failure_that_cannot_be_described_still_ends_a_start_a_thread_and_a_process(exc, lines, capsys):
    """uvicorn takes an app that raises and does not say its start failed for one with no start, and
    then serves it."""
    async def _fails(scope, receive, send):
        await send({"type": "lifespan.startup.failed", "message": "zq-text"})
        raise exc
    said = f"it could not be described: type={type(exc).__name__}"
    sent, raised = _lifespan(_fails)
    sys.excepthook(type(exc), exc, None)
    threading.excepthook(threading.ExceptHookArgs((type(exc), exc, None, None)))
    assert raised is exc
    assert sent == [{"type": "lifespan.startup.failed", "message": f"the application did not start: {said}"}]
    assert capsys.readouterr().err == f"ERROR: an exception ended the process: {said}\n"
    assert lines()[-1] == f"an exception ended a thread: {said}"


def test_a_failure_says_where_in_our_own_code_it_was_raised(monkeypatch):
    from agent_fleet.utils import failure_text
    monkeypatch.setattr(failure_text, "sha8", lambda _m: 1 / 0)
    with pytest.raises(ZeroDivisionError) as caught:
        failure_text.failure(ValueError("x"))
    assert re.search(r" at=utils/failure_text\.py:\d+:\w+$", _described_at(caught.value))
    gateway = compile("def ask():\n    raise ValueError\nask()", str(REPO / "src/iagent/gateway.py"), "exec")
    with pytest.raises(ValueError) as caught:
        exec(gateway, {})  # noqa: S102
    assert _described_at(caught.value) == " at=iagent/gateway.py:2:ask"
    # This file only raises again what the app raised, so it is never the place.
    passed_on = compile("def _lifespan():\n    raise ValueError\n_lifespan()", process_log.__file__, "exec")
    with pytest.raises(ValueError) as caught:
        exec(passed_on, {})  # noqa: S102
    assert _described_at(caught.value) == " at=-"


def test_an_exception_that_ends_the_process_or_a_thread_is_described(caplog, capsys):
    def lines():
        return [r.getMessage() for r in caplog.records if r.name == "process"]

    async def _starts(scope, receive, send):
        await send({"type": "lifespan.startup.complete"})
    assert _lifespan(_starts) == ([{"type": "lifespan.startup.complete"}], None)
    once = logging.getLogRecordFactory()
    _lifespan(_starts)
    assert logging.getLogRecordFactory() is once, "each start adds one more"
    exc = _raised(ValueError("zq-text"))
    sys.excepthook(type(exc), exc, exc.__traceback__)
    said = capsys.readouterr().err
    assert re.fullmatch(rf"ERROR: an exception ended the process: reason=error type=ValueError "
                        rf"sha8={sha8('zq-text')} at=\S+\n", said), said
    threading.excepthook(threading.ExceptHookArgs((type(exc), exc, exc.__traceback__, None)))
    assert re.match(rf"an exception ended a thread: reason=error type=ValueError sha8={sha8('zq-text')} at=",
                    lines()[0]), lines()
    threading.excepthook(threading.ExceptHookArgs((SystemExit, SystemExit(), None, None)))
    assert len(lines()) == 1, "a thread that asked to end did not fail"


def _described_at(exc: BaseException) -> str:
    return f" at={process_log._raised_at(exc)}"


# ── THE APP'S START, AS A TEST CLIENT SEES IT ───────────────────────────────────────────────────

def _lifespan(app) -> tuple[list[dict], BaseException | None]:
    sent: list[dict] = []

    async def _receive():
        return {"type": "lifespan.startup"}

    async def _send(message):
        sent.append(message)

    async def _run():
        await process_log.ProcessLog(app)({"type": "lifespan"}, _receive, _send)
    try:
        asyncio.run(_run())
    except BaseException as exc:  # noqa: BLE001
        return sent, exc
    return sent, None


def test_a_failed_start_still_raises_and_an_app_with_no_lifespan_is_told_apart():
    failed = RuntimeError("zq-text")

    async def _fails(scope, receive, send):
        await send({"type": "lifespan.startup.failed", "message": "zq-text"})
        raise failed

    async def _knows_no_lifespan(scope, receive, send):
        raise failed

    async def _says_so_and_returns(scope, receive, send):
        await send({"type": "lifespan.startup.failed", "message": "zq-text"})

    sent, raised = _lifespan(_fails)
    assert raised is failed and [m["type"] for m in sent] == ["lifespan.startup.failed"]
    assert "zq" not in sent[0]["message"] and "type=RuntimeError" in sent[0]["message"]
    assert _lifespan(_knows_no_lifespan) == ([], failed)
    sent, raised = _lifespan(_says_so_and_returns)
    assert raised is None and "zq" not in sent[0]["message"]


# ── THE SOURCE ──────────────────────────────────────────────────────────────────────────────────

def adds_it_last(source: str) -> list[int]:
    """The lines that build an app in this module for which `ProcessLog` is not the last one added."""
    tree, wrong = ast.parse(source), []
    for scope in ast.walk(tree):
        if not isinstance(scope, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for built in scope.body:
            call = getattr(built, "value", None)
            if not (isinstance(built, (ast.Assign, ast.AnnAssign)) and isinstance(call, ast.Call)
                    and getattr(call.func, "attr", getattr(call.func, "id", "")) in {"FastAPI", "Starlette"}):
                continue
            target = built.targets[0] if isinstance(built, ast.Assign) else built.target
            added = []
            for node in scope.body:
                if (isinstance(node, ast.Expr) and isinstance(node.value, ast.Call)
                        and ast.unparse(node.value.func) == f"{target.id}.add_middleware"):
                    added.append((node.lineno, ast.unparse(node.value.args[0])))
                for d in getattr(node, "decorator_list", []):
                    if isinstance(d, ast.Call) and ast.unparse(d.func) == f"{target.id}.middleware":
                        added.append((node.lineno, node.name))
            if not added or max(added)[1] != "ProcessLog":
                wrong.append(built.lineno)
    return wrong


def _apps() -> list[Path]:
    return sorted(p for root in ("agent_fleet", "src") for p in (REPO / root).rglob("*.py")
                  if ".venv" not in p.parts and re.search(r"\b(FastAPI|Starlette)\(", p.read_text(encoding="utf-8")))


def test_every_app_adds_it_last():
    apps = _apps()
    assert len(apps) >= 19, apps
    wrong = [f"{p.relative_to(REPO).as_posix()}:{line}" for p in apps
             for line in adds_it_last(p.read_text(encoding="utf-8"))]
    assert wrong == [], f"add `app.add_middleware(ProcessLog)` after the app's last middleware: {wrong}"


def test_every_app_that_is_started_is_one_the_seal_reads():
    """What the chart, the Procfile and the images start, by module."""
    where = [REPO / "Procfile", *(REPO / "helm").rglob("*.yaml"), *(REPO / ".github").rglob("*")]
    named = set()
    for path in where:
        if path.is_file():
            for m in re.finditer(r"(?:uvicorn|hypercorn)\b[\s\-\w\"']*?([\w.]+):(?:app)\b",
                                 path.read_text(encoding="utf-8", errors="replace")):
                named.add(m.group(1))
    elsewhere = {"dag_tools.domain_broker.main",  # another repository's
                 "MAIN_MODULE", "main"}  # an engine's own `main.py`
    ours = {p.relative_to(REPO).with_suffix("").as_posix().replace("/", ".") for p in _apps()}
    unread = {n for n in named - elsewhere if not any(o.endswith(n) for o in ours)}
    assert "src.iagent.gateway" in named and unread == set()


@pytest.mark.parametrize(("source", "wrong"), [
    ("app = FastAPI()\napp.add_middleware(ProcessLog)", []),
    ("app = FastAPI()", [1]),
    ("app = FastAPI()\napp.add_middleware(ProcessLog)\napp.add_middleware(Other)", [1]),
    ("app = FastAPI()\napp.add_middleware(ProcessLog)\n@app.middleware('http')\nasync def f(r, n): ...", [1]),
    ("app = FastAPI()\nif x:\n    app.add_middleware(ProcessLog)", [1]),
    ("app = FastAPI()\nother.add_middleware(ProcessLog)", [1]),
    ("def create():\n    app = fastapi.FastAPI()\n    return app", [2]),
    ("def create():\n    app = FastAPI()\n    app.add_middleware(ProcessLog)\n    return app", []),
])
def test_CONTROL_the_seal_tells_them_apart(source, wrong):
    assert adds_it_last(source) == wrong


def test_the_real_apps_put_it_outermost():
    app = importlib.import_module("agent_fleet.docs_agent.main").app
    assert [m.cls.__name__ for m in app.user_middleware][0] == "ProcessLog"
