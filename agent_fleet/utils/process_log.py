"""What a service's process logs about a failure and about a request, whoever writes the line.

Two parts of a log line are not written by us, and both can hold what a caller or a store said:

- **An exception that is logged with its traceback**, by the server, by a library or by our own
  `logger.exception`. The line keeps its first words, then has the reason, the type, the hash and the
  place in our code, as `UncaughtFailure` writes them. This covers a failed start or stop and a
  background task too. The server prints a failed start as text it is handed, so that text is
  replaced where it is handed over.
- **The server's line for each request**, a WebSocket attempt's too. It keeps the client's address, the
  method, the HTTP version and the status. In place of the path it has the matched route's template, or
  `unmatched`.

This runs inside a log call, and a log call never raises into the code that logs. So whatever fails
here leaves a fixed text and the exception's type.

Add `ProcessLog` LAST, so that it is outermost: `app.add_middleware(ProcessLog)`. saf's rulings of
2026-12-24. Sealed in `tests/security/test_a_process_logs_no_exception_text_and_no_path.py`.
"""
from __future__ import annotations

import logging
import re
import sys
import threading
from contextvars import ContextVar
from typing import Any

try:
    from utils.failure_text import failure  # type: ignore[no-redef]
    from utils.uncaught import _raised_at  # type: ignore[no-redef]
except ImportError:
    from agent_fleet.utils.failure_text import failure
    from agent_fleet.utils.uncaught import _raised_at

__all__ = ["ProcessLog"]

#: A method is whatever token the caller sent, so only these are printed.
_METHODS = {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "TRACE", "CONNECT"}

#: (the app, the request's scope, the scope as it came: a mounted app changes it). The server writes
#: its line inside the call that sends the reply.
_REQUEST: ContextVar[tuple[Any, dict, dict] | None] = ContextVar("process_log_request", default=None)


def described(exc: BaseException) -> str:
    return f"{failure(exc)} at={_raised_at(exc)}"


def _described_or_named(exc: BaseException) -> str:
    """For a caller that must go on: an exception's own `str()` can raise."""
    try:
        return described(exc)
    except Exception:  # noqa: BLE001
        return f"it could not be described: type={type(exc).__name__}"


# ── an exception in a log record ────────────────────────────────────────────────────────────────

def _words(record: logging.LogRecord) -> str:
    if record.name == "asyncio":
        # Its message goes on with the task's or the callback's repr, which holds the exception's.
        return re.match(r"[A-Za-z' ]*", str(record.msg)).group().strip()
    args = record.args
    if isinstance(args, tuple):
        args = tuple(failure(a) if isinstance(a, BaseException) else a for a in args)
    elif isinstance(args, dict):
        args = {k: failure(a) if isinstance(a, BaseException) else a for k, a in args.items()}
    try:
        return (str(record.msg) % args if args else str(record.msg)).strip()
    except (TypeError, ValueError, KeyError):  # the values do not fit the words, so the words alone
        return str(record.msg).strip()


def _without_its_text(record: logging.LogRecord) -> logging.LogRecord:
    exc = record.exc_info[1] if isinstance(record.exc_info, tuple) else None
    if exc is None:
        return record
    try:
        record.msg = f"{_words(record)} {described(exc)}".strip()
    except Exception:  # noqa: BLE001 - a value's, the message's or the exception's own `str()` raised
        record.msg = f"a log line that could not be built: type={type(exc).__name__}"
    record.args = ()
    record.exc_info = record.exc_text = None
    return record


def _install_the_record_factory() -> None:
    """On the factory and not on a handler: a server or a library that configures logging later
    replaces the handlers, and a handler of its own would still print the traceback."""
    before = logging.getLogRecordFactory()
    if getattr(before, "_process_log", False):
        return

    def factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
        return _without_its_text(before(*args, **kwargs))

    factory._process_log = True  # type: ignore[attr-defined]
    logging.setLogRecordFactory(factory)


def _thread_failed(args: Any) -> None:
    if args.exc_value is not None and not issubclass(args.exc_type, SystemExit):
        logging.getLogger("process").error("an exception ended a thread: %s", _described_or_named(args.exc_value))


def _process_failed(kind: type[BaseException], exc: BaseException, tb: Any) -> None:
    if issubclass(kind, KeyboardInterrupt):
        sys.__excepthook__(kind, exc, tb)
    else:
        print(f"ERROR: an exception ended the process: {_described_or_named(exc)}", file=sys.stderr, flush=True)


# ── the server's line for each request ──────────────────────────────────────────────────────────

def _template(app: Any, scope: dict, asked: dict) -> str:
    """The matched route's own template. What a mounted app serves is under its mount's."""
    routes = [r for r in getattr(app, "routes", ()) if hasattr(r, "path")]
    for known in routes:
        if known is scope.get("route"):
            return known.path
    # A middleware answered before the router ran, or the route is a mounted app's own. So ask the
    # routes in the router's way: the first that matches whole, else the first that matches in part.
    found = [(known.matches(asked)[0].value, known.path) for known in routes]
    return max(found, key=lambda f: f[0])[1] if any(value for value, _ in found) else "unmatched"


def _where() -> str:
    request = _REQUEST.get()
    try:
        return _template(*request) if request else "unmatched"
    except Exception as exc:  # noqa: BLE001 - a path's value that its route cannot convert
        return f"(a path that could not be matched: type={type(exc).__name__})"


class _RequestLine(logging.Filter):
    """uvicorn's record of a request has five values: client, method, path with its query, version and
    status, and its formatter takes no other number. A WebSocket attempt's is on another logger and
    has the client, the path and, unless it was accepted or refused with 403, the status."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            self._rewrite(record)
        except Exception as exc:  # noqa: BLE001
            record.msg = f"a request's log line could not be built: type={type(exc).__name__}"
            record.args = ()
        return True

    @staticmethod
    def _rewrite(record: logging.LogRecord) -> None:
        args = record.args if isinstance(record.args, tuple) else ()
        if record.name == "uvicorn.error":
            if '"WebSocket ' not in str(record.msg):
                return  # one of the server's other lines
            if len(args) in (2, 3):
                record.args = (args[0], _where(), *args[2:])
                return
        elif len(args) == 5:
            client, method, _path, version, status = args
            record.args = (client, method if method in _METHODS else "other", _where(), version, status)
            return
        record.msg, record.args = "a request, logged in a form this process does not know", ()


def _install_the_request_line() -> None:
    for name in ("uvicorn.access", "uvicorn.error"):
        log = logging.getLogger(name)  # a logger's filter outlives a new logging configuration
        if not any(isinstance(f, _RequestLine) for f in log.filters):
            log.addFilter(_RequestLine())


# ── the app ─────────────────────────────────────────────────────────────────────────────────────

class ProcessLog:
    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict, receive: Any, send: Any) -> None:
        if scope["type"] == "lifespan":
            await self._lifespan(scope, receive, send)
            return
        if scope["type"] in ("http", "websocket"):
            _REQUEST.set((scope.get("app"), scope, dict(scope)))
        await self.app(scope, receive, send)

    async def _lifespan(self, scope: dict, receive: Any, send: Any) -> None:
        _install_the_record_factory()
        _install_the_request_line()
        threading.excepthook, sys.excepthook = _thread_failed, _process_failed
        failed: list[dict] = []

        async def _send(message: dict) -> None:
            if message["type"].endswith(".failed"):
                failed.append(message)
            else:
                await send(message)

        raised: BaseException | None = None
        try:
            await self.app(scope, receive, _send)
        except BaseException as exc:  # noqa: BLE001 - raised again below
            raised = exc
        # Outside the `except`: hypercorn raises an error of its own on this message, and raised
        # inside it that error would carry the first one along.
        for message in failed:
            did = "start" if message["type"] == "lifespan.startup.failed" else "stop"
            why = _described_or_named(raised) if raised else "reason=error"
            await send({**message, "message": f"the application did not {did}: {why}"})
        if raised:
            raise raised
