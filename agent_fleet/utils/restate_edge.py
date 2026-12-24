"""What Restate is told, and logs, about a handler or a step that failed: a reason, never the text.

The library sends a failed handler's `repr(e)` and traceback to the server and logs the traceback. For a
failed step (`ctx.run`) it sends `str(e)`. The server stores both. A driver's or a model library's message
can hold an address, a query or a row, so `failures_without_text` stands at both edges and raises
`Failed` in the exception's place, with the reason, the type and the hash (saf's ruling of 2026-12-24).

**It changes no retry.** The library decides by the exception's class: a `TerminalError` ends the
invocation, its own control exceptions end the attempt, and everything else is tried again. For a
handler it also looks for those classes in what the exception was raised `from`. Each of them passes
through here as it is. Everything else becomes `Failed`, which is tried again as before.

A `TerminalError` keeps the words it was built with. `terminal_text.py` is what engine A builds its own
from.

Use: `Service("Name", invocation_context_managers=[failures_without_text])`. Every Restate service has it;
`tests/security/test_restate_is_told_a_reason_not_an_exceptions_text.py` holds them to it.
"""
from __future__ import annotations

import functools
import inspect
import logging
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

from restate.exceptions import SdkInternalBaseException, TerminalError
from restate.extensions import current_context
from restate.server_context import DisconnectedException

try:
    from utils.failure_text import failure  # type: ignore[no-redef]
    from utils.uncaught import _raised_at  # type: ignore[no-redef]
except ImportError:
    from agent_fleet.utils.failure_text import failure
    from agent_fleet.utils.uncaught import _raised_at

__all__ = ["Failed", "failures_without_text"]

log = logging.getLogger("restate_edge")

#: What the library acts on by class. Its control exceptions and a cancel are not `Exception`s, so the
#: arms below never catch them.
_THE_LIBRARYS = (TerminalError, DisconnectedException)


class Failed(Exception):
    """A handler or a step failed. Its words are `failure(...)`'s and nothing else."""


def _stands(exc: BaseException) -> bool:
    """Is `exc` one the library acts on, for a handler: itself, or in what it was raised from?"""
    if isinstance(exc, _THE_LIBRARYS):
        return True
    cause = exc.__cause__
    while cause is not None:
        if isinstance(cause, (TerminalError, SdkInternalBaseException)):
            return True
        cause = cause.__cause__
    return False


def _in_its_place(what: str, exc: Exception) -> Failed:
    said = failure(exc)
    log.error("a Restate %s failed: %s at=%s", what, said, _raised_at(exc))
    return Failed(said)


def _step(action: Callable[..., Any]) -> Callable[..., Any]:
    """`action`, raising `Failed` for what the library would send as text. It stays a coroutine
    function if it was one, and keeps its signature: the library reads both."""
    if inspect.iscoroutinefunction(action):
        @functools.wraps(action)
        async def run(*args: Any, **kwargs: Any) -> Any:
            try:
                return await action(*args, **kwargs)
            except _THE_LIBRARYS:
                raise
            except Exception as exc:  # noqa: BLE001
                raise _in_its_place("step", exc) from None
    else:
        @functools.wraps(action)
        def run(*args: Any, **kwargs: Any) -> Any:
            try:
                return action(*args, **kwargs)
            except _THE_LIBRARYS:
                raise
            except Exception as exc:  # noqa: BLE001
                raise _in_its_place("step", exc) from None
    return run


def _hold_the_steps(ctx: Any) -> None:
    """Every step this invocation starts goes through `_step`. The context is this invocation's own."""
    for name in ("run", "run_typed"):
        start = getattr(ctx, name)

        def held(step: str, action: Callable[..., Any], *args: Any, _start: Any = start, **kwargs: Any) -> Any:
            return _start(step, _step(action), *args, **kwargs)

        setattr(ctx, name, functools.wraps(start)(held))


@asynccontextmanager
async def failures_without_text() -> AsyncIterator[None]:
    _hold_the_steps(current_context())
    try:
        yield
    except Exception as exc:
        if _stands(exc):
            raise
        raise _in_its_place("handler", exc) from None
