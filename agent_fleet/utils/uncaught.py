"""The exception no route caught: the same 500 as before, and a log line without its message.

With nothing here, Starlette answers 500 "Internal Server Error" and raises the exception again, and
uvicorn prints it whole: its message, and the message of every exception behind it. A handler
registered for `Exception` does not change that, because Starlette raises again after calling one.
So this is a middleware, and it does not raise again.

The log line keeps what finds the defect: the route's function, the reason, the type, the hash, and
the place in our own code where it was raised. saf's ruling of 2026-12-24 for engine O.
"""
from __future__ import annotations

import logging
import traceback
from pathlib import Path

from starlette.responses import PlainTextResponse

try:
    from utils.failure_text import failure  # type: ignore[no-redef]
except ImportError:
    from agent_fleet.utils.failure_text import failure

__all__ = ["UncaughtFailure"]

#: `agent_fleet/` in the repo, `/app` in an engine's image: everything of ours is under it.
_OURS = Path(__file__).resolve().parents[1]
#: The two files that catch an exception to report it: never the place where it was raised.
_REPORTERS = {Path(__file__), Path(__file__).with_name("restate_edge.py")}


def _raised_at(exc: BaseException) -> str:
    """`folder/file.py:line:function` of the last frame in our own code, the path taken from our own
    root and never the absolute one. A frame's source line is not read. For a group it is the first
    member's that has one: the group's own frames only say where the tasks were awaited."""
    if isinstance(exc, BaseExceptionGroup):
        for member in exc.exceptions:
            if (at := _raised_at(member)) != "-":
                return at
    at = "-"
    for frame, line in traceback.walk_tb(exc.__traceback__):
        path = Path(frame.f_code.co_filename)
        if "site-packages" in path.parts or path in _REPORTERS:
            continue
        for root in (_OURS, _OURS.parent / "src"):  # the supervisor's service lives in `src/`
            if path.is_relative_to(root):
                at = f"{path.relative_to(root).as_posix()}:{line}:{frame.f_code.co_name}"
    return at


class UncaughtFailure:
    """Add it LAST, so that it is outermost and sees what the other middlewares raise too."""

    def __init__(self, app, log: logging.Logger, engine: str) -> None:
        self.app, self.log, self.engine = app, log, engine

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def _send(message) -> None:
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, receive, _send)
        except Exception as exc:  # noqa: BLE001 - a cancel is not an Exception, and passes through
            # The function's name and not the path, which can hold an identifier the caller typed.
            route = getattr(scope.get("endpoint"), "__name__", "-")
            self.log.error("[%s] an exception no route caught: route=%s %s at=%s",
                           self.engine, route, failure(exc), _raised_at(exc))
            # Once the reply has begun it cannot be changed. Returning early leaves it unfinished,
            # and the server closes the connection, so a cut reply is never taken for a whole one.
            if not started:
                await PlainTextResponse("Internal Server Error", status_code=500)(scope, receive, send)
