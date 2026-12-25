"""What a service's process logs about a failure and about a request, whoever writes the line.

Two parts of a log line are not written by us, and both can hold what a caller or a store said:

- **An exception that is logged with its traceback**, by the server, by a library or by our own
  `logger.exception`. The line keeps its first words, then has the reason, the type, the hash and the
  place in our code, as `UncaughtFailure` writes them. This covers a failed start or stop and a
  background task too. The server prints a failed start as text it is handed, so that text is
  replaced where it is handed over.
- **The server's line for each request.** It keeps the client's address, the method, the HTTP version
  and the status. In place of the path it has the matched route's template, or `unmatched`.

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

#: (the app, the request's scope). The server writes its line inside the call that sends the reply.
_REQUEST: ContextVar[tuple[Any, dict] | None] = ContextVar("process_log_request", default=None)


def described(exc: BaseException) -> str:
    return f"{failure(exc)} at={_raised_at(exc)}"


# ── an exception in a log record ────────────────────────────────────────────────────────────────

def _without_its_text(record: logging.LogRecord) -> logging.LogRecord:
    exc = record.exc_info[1] if isinstance(record.exc_info, tuple) else None
    if exc is None:
        return record
    if record.name == "asyncio":
        # Its message goes on with the task's or the callback's repr, which holds the exception's.
        words = re.match(r"[A-Za-z' ]*", str(record.msg)).group().strip()
    else:
        args = record.args
        if isinstance(args, tuple):
            args = tuple(failure(a) if isinstance(a, BaseException) else a for a in args)
        elif isinstance(args, dict):
            args = {k: failure(a) if isinstance(a, BaseException) else a for k, a in args.items()}
        try:
            words = (str(record.msg) % args if args else str(record.msg)).strip()
        except (TypeError, ValueError, KeyError):  # a log line never raises
            words = str(record.msg).strip()
    record.msg, record.args = f"{words} {described(exc)}".strip(), ()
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
        logging.getLogger("process").error("an exception ended a thread: %s", described(args.exc_value))


def _process_failed(kind: type[BaseException], exc: BaseException, tb: Any) -> None:
    if issubclass(kind, KeyboardInterrupt):
        sys.__excepthook__(kind, exc, tb)
    else:
        print(f"ERROR: an exception ended the process: {described(exc)}", file=sys.stderr, flush=True)


# ── the server's line for each request ──────────────────────────────────────────────────────────

def _template(app: Any, scope: dict) -> str:
    """The matched route's own template. What a mounted app serves is under its mount's."""
    routes = [r for r in getattr(app, "routes", ()) if hasattr(r, "path")]
    if (endpoint := scope.get("endpoint")) is not None:
        for known in routes:
            if known is scope.get("route") or endpoint in (getattr(known, "endpoint", None),
                                                           getattr(known, "app", None)):
                return known.path
        return "unmatched"
    # A middleware answered before the router ran, so ask the routes.
    found = [(known.matches(scope)[0].value, known.path) for known in routes]
    return max(found, key=lambda f: f[0])[1] if any(value for value, _ in found) else "unmatched"


class _RequestLine(logging.Filter):
    """uvicorn's record has five arguments: client, method, path with its query, version, status."""

    def filter(self, record: logging.LogRecord) -> bool:
        request = _REQUEST.get()
        if isinstance(record.args, tuple) and len(record.args) == 5:
            client, method, _path, version, status = record.args
            where = _template(*request) if request else "unmatched"
            record.args = (client, method if method in _METHODS else "other", where, version, status)
        else:
            record.msg, record.args = "a request, logged in a form this process does not know", ()
        return True


def _install_the_request_line() -> None:
    log = logging.getLogger("uvicorn.access")  # a logger's filter outlives a new logging configuration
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
        if scope["type"] == "http":
            _REQUEST.set((scope.get("app"), scope))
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
            why = described(raised) if raised else "reason=error"
            await send({**message, "message": f"the application did not {did}: {why}"})
        if raised:
            raise raised
