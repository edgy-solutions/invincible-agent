"""An engine run handed to Restate ends when its caller gives up, and never outlasts it.

Architect, 2026-11-28: "an engine run handed to Restate has a retry limit and a total time limit no
longer than its caller's deadline. When the caller gives up, the invocation is cancelled." The case:
a question's caller timed out at 900 s, and Restate retried the engine run 38 more times over seven
hours, restarting the model loop each time.

Three limits, in order: the RUN ends first, then the PROXY stops waiting, then the CALLER would.

- Each engine's settings (`RunSettings`, from the environment; refused unless a positive number):
  `ENGINE_RUN_LIMIT_S`, how long one run may take over all its attempts, and
  `ENGINE_RUN_MAX_ATTEMPTS`, how many attempts Restate may make before it ends the run.
- A caller sends its own timeout in `X-Run-Deadline-S`. A shorter one lowers the limit of that run;
  a longer one never raises it.
- The proxy (`run_engine`) stamps the run's deadline into the payload. The handler (`begin_run`)
  reads it from there, so a retry keeps the first attempt's deadline, and every `ctx.run` step is
  refused once it has passed. The refusal is inside the step because a step is journaled: ending
  the handler anywhere else would not replay.
- When the proxy's wait ends, or the caller hangs up, the proxy cancels the invocation. The ingress
  has no cancel, so the proxy asks for the invocation id by its idempotency key and hands it to the
  engine's own `cancel_run` handler.
"""
import asyncio
import concurrent.futures
import contextvars
import functools
import inspect
import logging
import math
import os
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Callable, Mapping, Optional

import httpx
from restate import Context, TerminalError
from restate.retry_policy import InvocationRetryPolicy

logger = logging.getLogger(__name__)

LIMIT_SETTING = "ENGINE_RUN_LIMIT_S"
ATTEMPTS_SETTING = "ENGINE_RUN_MAX_ATTEMPTS"
#: A caller's own timeout, in seconds, as a request header.
CALLER_HEADER = "X-Run-Deadline-S"
#: The run's deadline in the payload, in epoch seconds.
DEADLINE_KEY = "run_deadline_epoch_s"

_DEFAULT_MAX_ATTEMPTS = 3
_MARGIN_S = 5.0
_CANCEL_TRIES = 3
_CANCEL_HTTP_S = 15.0
#: smolagents models whose `generate` accepts a per-call `timeout`.
_LITELLM_MODELS = {"LiteLLMModel"}
_OPENAI_MODELS = {"OpenAIModel", "OpenAIServerModel"}


def _positive(raw: Any) -> Optional[float]:
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) and value > 0 else None


@dataclass(frozen=True)
class RunSettings:
    limit_s: float
    max_attempts: int = _DEFAULT_MAX_ATTEMPTS

    @classmethod
    def from_env(cls, default_limit_s: float, env: Optional[Mapping[str, str]] = None) -> "RunSettings":
        env = os.environ if env is None else env
        raw_limit, raw_attempts = env.get(LIMIT_SETTING) or default_limit_s, env.get(ATTEMPTS_SETTING)
        limit = _positive(raw_limit)
        if limit is None:
            raise ValueError(f"{LIMIT_SETTING}={raw_limit!r} is not a positive number of seconds")
        attempts = _DEFAULT_MAX_ATTEMPTS
        if raw_attempts:
            parsed = _positive(raw_attempts)
            if parsed is None or parsed != int(parsed):
                raise ValueError(f"{ATTEMPTS_SETTING}={raw_attempts!r} is not a positive whole number")
            attempts = int(parsed)
        return cls(limit, attempts)

    def service_options(self) -> dict:
        """What the engine declares to Restate for its run service."""
        return {
            "invocation_retry_policy": InvocationRetryPolicy(
                initial_interval=timedelta(seconds=10), exponentiation_factor=3.0,
                max_interval=timedelta(seconds=60), max_attempts=self.max_attempts,
                on_max_attempts="kill"),
            # A step sends Restate nothing while a model works. At the server's default (1 min, then
            # 10 min to abort) a long step was aborted and the whole loop restarted; the run's own
            # limit ends it instead.
            "inactivity_timeout": timedelta(seconds=self.limit_s + 60),
            "abort_timeout": timedelta(seconds=60),
            # The key is only for cancelling a live run.
            "idempotency_retention": timedelta(minutes=10),
        }

    def limits_for(self, caller_raw: Optional[str]) -> tuple[float, float]:
        """`(run_s, proxy_wait_s)`, with run < proxy wait < the caller's own timeout."""
        caller = _positive(caller_raw)
        if caller is None:
            return self.limit_s, self.limit_s + _MARGIN_S
        margin = min(_MARGIN_S, caller * 0.05)
        run = min(self.limit_s, caller - 2 * margin)
        return run, run + margin


# The handler's half ---------------------------------------------------------------------------


#: The agent runs' own threads, as many as the event loop's default pool has. Not that pool: a run's
#: thread waits for calls that themselves need one of its threads (LiteLLM's and the OpenAI client's),
#: so a pool full of runs would send nothing and end none.
_RUN_THREADS = concurrent.futures.ThreadPoolExecutor(thread_name_prefix="agent-run")


class RunStopped(RuntimeError):
    """Raised in place of a model or tool call once the run has been stopped or is past its limit."""


class _CutClient:
    """A LiteLLM client whose completion can be cut off from another thread.

    A thread blocked on a socket cannot be told to stop. So the call is awaited on the engine's own
    event loop, and the loop's thread waits for it: cancelling the await closes the connection, and
    the model host sees its caller leave.
    """

    _POLL_S = 0.2

    def __init__(self, client: Any, loop: asyncio.AbstractEventLoop, stop: threading.Event):
        self._client, self._loop, self._stop = client, loop, stop
        # The async client LiteLLM picks by default reads neither the proxy settings nor the
        # certificate settings the sync one does. This is the same HTTP client for both.
        client.disable_aiohttp_transport = True

    def __getattr__(self, name: str) -> Any:
        return getattr(self._client, name)

    def completion(self, *args: Any, **kwargs: Any) -> Any:
        if kwargs.get("stream"):
            return self._client.completion(*args, **kwargs)
        call = asyncio.run_coroutine_threadsafe(self._client.acompletion(*args, **kwargs), self._loop)
        while True:
            try:
                return call.result(timeout=self._POLL_S)
            except concurrent.futures.CancelledError:
                raise RunStopped("the run was stopped; its model call was cut off") from None
            except concurrent.futures.TimeoutError:
                if call.done():
                    return call.result()           # the call's own timeout, not the poll's
                if self._stop.is_set() or self._loop.is_closed():
                    call.cancel()
                    raise RunStopped("the run was stopped; its model call was cut off") from None


class LimitedContext:
    """The handler's Restate context, with every `ctx.run` step held to the run's deadline."""

    def __init__(self, ctx: Any, deadline: float, limit_s: float, optional: frozenset):
        self._ctx, self.deadline, self._limit_s, self._optional = ctx, deadline, limit_s, optional
        self._aborts: list = []
        self._cut = threading.Event()

    def __getattr__(self, name: str) -> Any:
        return getattr(self._ctx, name)

    def remaining(self) -> float:
        return self.deadline - time.time()

    def check(self) -> None:
        """Raise when the run was stopped or is past its limit: for work inside a tool."""
        if self._cut.is_set() or self.remaining() <= 0:
            raise RunStopped("the run was stopped; no further work is done for it")

    def _over(self, step: str) -> str:
        if step in self._optional:
            return "skipped-run-limit"
        raise TerminalError(
            f"the run reached its time limit at step {step!r} and was stopped "
            f"({LIMIT_SETTING}={self._limit_s:g} s, or the caller's own timeout when that is shorter)",
            status_code=504)

    def _abort_models(self) -> None:
        self._cut.set()
        for controller in self._aborts:
            controller.abort()

    def run(self, name: str, action: Any, *args: Any, **kwargs: Any) -> Any:
        if inspect.iscoroutinefunction(action):
            @functools.wraps(action)
            async def step(*a: Any, **k: Any) -> Any:
                left = self.remaining()
                if left <= 0:
                    return self._over(name)
                try:
                    async with asyncio.timeout(left) as bound:
                        return await action(*a, **k)
                except TerminalError:
                    raise
                except asyncio.CancelledError:
                    self._abort_models()
                    raise
                except Exception as exc:  # noqa: BLE001
                    if isinstance(exc, TimeoutError) and bound.expired():
                        self._abort_models()
                        return self._over(name)
                    # A failure after the deadline is not worth an attempt nobody waits for.
                    if self.remaining() <= 0:
                        return self._over(name)
                    raise
        else:
            @functools.wraps(action)
            def step(*a: Any, **k: Any) -> Any:
                return self._over(name) if self.remaining() <= 0 else action(*a, **k)
        return self._ctx.run(name, step, *args, **kwargs)

    async def agent_run(self, agent: Any, prompt: str,
                        before_call: Optional[Callable[[Any, Any], None]] = None) -> Any:
        """`agent.run(prompt)` in a worker thread that stops when the run does.

        Cancelling the await alone leaves the thread running the model loop. On a cancel the model
        call in flight is cut off (LiteLLM's; another client's ends when it returns or at the run's
        deadline), and no further model call or tool call starts.

        `before_call(messages, tools)` runs in front of every model call; what it raises is raised
        in place of the call.
        """
        stop = threading.Event()
        self._guard_model(getattr(agent, "model", None), stop, before_call)
        self._guard_tools(agent, stop)
        try:
            # As `asyncio.to_thread` does, with the caller's context, on threads of its own.
            return await asyncio.get_running_loop().run_in_executor(
                _RUN_THREADS, contextvars.copy_context().run, agent.run, prompt)
        except asyncio.CancelledError:
            stop.set()
            interrupt = getattr(agent, "interrupt", None)
            if interrupt is not None:
                interrupt()
            raise

    def _guard_tools(self, agent: Any, stop: threading.Event) -> None:
        original = getattr(agent, "execute_tool_call", None)
        if original is None:
            return

        def guarded(*a: Any, **k: Any) -> Any:
            if stop.is_set() or self.remaining() <= 0:
                raise RunStopped("the run was stopped; no further tool call is made")
            return original(*a, **k)

        agent.execute_tool_call = guarded

    def _guard_model(self, model: Any, stop: threading.Event,
                     before_call: Optional[Callable[[Any, Any], None]] = None) -> None:
        classes = {c.__name__ for c in type(model).__mro__}
        litellm, openai = bool(classes & _LITELLM_MODELS), bool(classes & _OPENAI_MODELS)
        if litellm and hasattr(getattr(model, "client", None), "acompletion"):
            model.client = _CutClient(model.client, asyncio.get_running_loop(), stop)
        # Both clients retry a timed-out call twice, each with the whole timeout again, so a call
        # with 1 s left took over 3 s. The run has its own attempts.
        if openai and hasattr(getattr(model, "client", None), "max_retries"):
            model.client.max_retries = 0
        # smolagents retries what it reads as a rate limit: any error with "429" in its text, and a
        # timeout's text holds the digits of its own value. It sleeps minutes, past the deadline,
        # then calls the model for a caller that has left.
        if hasattr(getattr(model, "retryer", None), "max_attempts"):
            model.retryer.max_attempts = 1
        for name in ("generate", "generate_stream"):
            original = getattr(model, name, None)
            if original is None:
                continue

            def guarded(*a: Any, _original: Any = original, **k: Any) -> Any:
                left = self.remaining()
                if stop.is_set() or left <= 0:
                    raise RunStopped("the run was stopped; no further model call is made")
                if before_call is not None:
                    before_call(a[0] if a else k.get("messages"), k.get("tools_to_call_from"))
                if litellm or openai:
                    k["timeout"] = min(left, k.get("timeout") or left)
                if litellm:
                    k["max_retries"] = 0
                return _original(*a, **k)

            setattr(model, name, guarded)

    def baml_options(self, **options: Any) -> dict:
        """`baml_options` whose model request is aborted at the deadline, or when the run stops."""
        from baml_py import AbortController  # noqa: PLC0415 - not every engine has BAML
        controller = AbortController(timeout_ms=max(1, int(self.remaining() * 1000)))
        self._aborts.append(controller)
        return {**options, "abort_controller": controller}


def begin_run(ctx: Any, request: dict, settings: RunSettings,
              optional: tuple = ()) -> LimitedContext:
    """The first thing an engine's run handler does: take the run's deadline.

    The deadline is the one the proxy stamped, never later than the engine's own limit from now. The
    stamp is part of the run's input, which Restate keeps, so every attempt has the same one and no
    journal step is added. A run nobody stamped has no caller that waits, so it makes no step: that
    ends a run left over from before this code. `optional` names trailing steps that are skipped
    past the deadline rather than failing the run.
    """
    stamped = request.pop(DEADLINE_KEY, None)
    try:
        given = float(stamped) if stamped is not None else 0.0
    except (TypeError, ValueError, OverflowError):
        given = 0.0
    if math.isnan(given):
        given = 0.0
    return LimitedContext(ctx, min(given, time.time() + settings.limit_s), settings.limit_s,
                          frozenset(optional))


def add_cancel_handler(service: Any) -> None:
    """`cancel_run` on the engine's service: the proxy's way to cancel an invocation."""

    @service.handler("cancel_run")
    async def cancel_run(ctx: Context, request: dict) -> dict:
        invocation_id = str((request or {}).get("invocation_id") or "")
        if not invocation_id.startswith("inv_"):
            raise TerminalError("cancel_run needs an invocation_id", status_code=400)
        ctx.cancel_invocation(invocation_id)
        return {"cancelled": invocation_id}


# The proxy's half -----------------------------------------------------------------------------


class RunGivenUp(Exception):
    """The proxy stopped waiting: its wait ended (504), or the caller hung up (499)."""

    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


_STOPPING: set = set()


async def _caller_gone(request: Any) -> None:
    """Return when the caller hangs up. Not `request.is_disconnected()`: behind Starlette's
    BaseHTTPMiddleware that polls a wrapped receive."""
    while (await request.receive()).get("type") != "http.disconnect":
        pass


async def _cancel(ingress: str, service: str, handler: str, key: str, why: str) -> bool:
    """Cancel the run the idempotency key names. Never raises."""
    for attempt in range(1, _CANCEL_TRIES + 1):
        try:
            async with httpx.AsyncClient(timeout=_CANCEL_HTTP_S) as client:
                # Same key, so this names the running invocation. Had the run never arrived, this
                # starts one that ends at once: its deadline has passed.
                sent = await client.post(f"{ingress}/{service}/{handler}/send",
                                         json={DEADLINE_KEY: 0}, headers={"Idempotency-Key": key})
                sent.raise_for_status()
                invocation_id = sent.json()["invocationId"]
                done = await client.post(f"{ingress}/{service}/cancel_run",
                                         json={"invocation_id": invocation_id})
                done.raise_for_status()
            logger.warning("engine run cancelled: %s/%s %s (%s)", service, handler, invocation_id, why)
            return True
        except Exception as exc:  # noqa: BLE001
            logger.error("engine run NOT cancelled (try %d of %d): %s/%s (%s): %r",
                         attempt, _CANCEL_TRIES, service, handler, why, exc)
            if attempt < _CANCEL_TRIES:
                await asyncio.sleep(attempt)
    return False


def _cancel_soon(*args: Any) -> None:
    # Detached: the request that gave up is ending, and may itself be being cancelled.
    task = asyncio.get_running_loop().create_task(_cancel(*args))
    _STOPPING.add(task)
    task.add_done_callback(_STOPPING.discard)


async def run_engine(request: Any, settings: RunSettings, *, ingress: str, service: str,
                     handler: str, payload: dict) -> httpx.Response:
    """Run the engine's handler through the Restate ingress and wait for its answer.

    Raises `RunGivenUp` when the wait ends or the caller hangs up, and httpx's own error when the
    ingress fails. Whenever the run may still be going, its invocation is cancelled.
    """
    run_s, wait_s = settings.limits_for(request.headers.get(CALLER_HEADER))
    key = uuid.uuid4().hex
    started = time.time()
    body = {**payload, DEADLINE_KEY: started + run_s}

    def give_up(why: str) -> None:
        _cancel_soon(ingress, service, handler, key, why)

    async with httpx.AsyncClient(timeout=wait_s + _MARGIN_S) as client:
        post = asyncio.ensure_future(client.post(f"{ingress}/{service}/{handler}", json=body,
                                                 headers={"Idempotency-Key": key}))
        gone = asyncio.ensure_future(_caller_gone(request))
        try:
            waiting = {post, gone}
            while True:
                left = started + wait_s - time.time()
                done, _ = await asyncio.wait(waiting, timeout=max(0.0, left),
                                             return_when=asyncio.FIRST_COMPLETED)
                if post in done:
                    try:
                        return post.result()
                    except (httpx.ConnectError, httpx.ConnectTimeout):
                        raise                      # the run never reached Restate
                    except httpx.HTTPError as exc:
                        give_up(f"the ingress call failed: {type(exc).__name__}")
                        raise
                if gone in done:
                    if gone.exception() is None:
                        give_up("the caller hung up")
                        raise RunGivenUp(499, "the caller hung up, and the run was stopped")
                    waiting = {post}               # it cannot say; the wait still ends
                    continue
                if not done:
                    give_up(f"no answer within {wait_s:g} s")
                    raise RunGivenUp(504, f"the run did not answer within {wait_s:g} s and was stopped "
                                          f"({LIMIT_SETTING}={settings.limit_s:g} s, or the caller's "
                                          f"own timeout when that is shorter)")
        except asyncio.CancelledError:
            give_up("the proxy request was cancelled")
            raise
        finally:
            post.cancel()
            gone.cancel()
            await asyncio.gather(post, gone, return_exceptions=True)
