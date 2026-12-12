"""The most an engine may send its model in one call. A prompt over it is refused, never sent.

Architect, 2026-11-29, of engine E: "with a stated ceiling on prompt size. A prompt over the ceiling
is refused with a named cause, never sent." 2026-11-30: "The prompt ceiling then covers every engine."
The size is in characters, because no engine has a tokenizer for the model it is configured with. It
is measured in front of every call: an agent's loop keeps every tool result, so a prompt that began
small can end large.

An agent's calls are checked by `PromptCeiling.check` (`agent_run(before_call=...)`), a BAML client's
by `CeilingClient`.
"""
import json
import os
from typing import Any, Callable, Mapping, Optional

DEFAULT_CEILING_CHARS = 120_000
OUTCOME = "prompt_over_ceiling"
#: The status a run's step ends with when its prompt was refused; the handler answers the refusal.
REFUSED_PROMPT = 413
#: The share of the ceiling a person's past answers may take, as one part in this many.
PAST_ANSWERS_PART = 10

SCHEMA, PAST, TOOL_RESULTS, TOOLS, REST = (
    "the graph schema", "past answers", "tool results", "the descriptions of the tools",
    "the rest (the instructions, the question and the model's own steps)")


def ceiling_setting(engine: str) -> str:
    return f"ENGINE_{engine}_PROMPT_CEILING_CHARS"


def ceiling_from_env(engine: str, env: Optional[Mapping[str, str]] = None) -> int:
    setting = ceiling_setting(engine)
    raw = (os.environ if env is None else env).get(setting) or str(DEFAULT_CEILING_CHARS)
    if not (raw.isascii() and raw.isdigit() and int(raw) > 0):
        raise ValueError(f"{setting}={raw!r} is not a positive whole number of characters")
    return int(raw)


def refusal_body(reason: str) -> dict:
    """The run's answer, so nothing retries it, in the form the card draws a refusal from."""
    return {"refused": True, "outcome": OUTCOME, "reason": reason}


def past_answers_within(answers: list, ceiling: int) -> list:
    """Whole answers in their rank order, until a tenth of the ceiling is used."""
    left, kept = ceiling // PAST_ANSWERS_PART, []
    for answer in answers:
        left -= len(answer)
        if left < 0:
            break
        kept.append(answer)
    return kept


class PromptOverCeiling(RuntimeError):
    """Raised in place of a model call whose prompt is over the ceiling."""


def _field(message: Any, name: str) -> Any:
    return message.get(name) if isinstance(message, dict) else getattr(message, name, None)


def _size(message: Any) -> int:
    content = _field(message, "content")
    if isinstance(content, str):
        size = len(content)
    else:
        size = sum(len(part["text"]) if isinstance(part, dict) and isinstance(part.get("text"), str)
                   else len(str(part)) for part in content or [])
    calls = _field(message, "tool_calls")
    return size + (len(str(calls)) if calls else 0)


def _is_tool_result(message: Any) -> bool:
    role = _field(message, "role")
    return str(getattr(role, "value", role)) in ("tool-response", "tool")


def _tool_size(tool: Any) -> int:
    from smolagents.models import get_tool_json_schema  # noqa: PLC0415 - loaded with the agent
    return len(json.dumps(get_tool_json_schema(tool)))


class PromptCeiling:
    """One run's ceiling: `check` goes in front of every model call (`agent_run(before_call=...)`)."""

    def __init__(self, ceiling: int, engine: str, schema: str = "", past: str = ""):
        self.ceiling, self.engine, self.calls, self.refusal = ceiling, engine, 0, None
        self._parts = {SCHEMA: len(schema), PAST: len(past)}

    def check(self, messages: Any, tools: Any) -> None:
        # A run refused once makes no later call: the loop catches some failures and asks again.
        if self.refusal:
            raise PromptOverCeiling(self.refusal)
        self.calls += 1
        results = sum(_size(m) for m in messages or [] if _is_tool_result(m))
        described = sum(_tool_size(t) for t in tools or [])
        total = sum(_size(m) for m in messages or []) + described
        parts = {**self._parts, TOOL_RESULTS: results, TOOLS: described}
        parts[REST] = max(0, total - sum(parts.values()))
        # Sizes only. It is what the ceiling can be set from.
        print(f"[Engine {self.engine} PROMPT] step={self.calls} chars={total} ceiling={self.ceiling} "
              f"schema={parts[SCHEMA]} past={parts[PAST]} results={results} tools={described}")
        if total > self.ceiling:
            largest = max(parts, key=parts.get)
            self.refusal = (
                f"The prompt for step {self.calls} is {total} characters, over the ceiling of "
                f"{self.ceiling} ({ceiling_setting(self.engine)}), so it was not sent. Its largest part is "
                f"{largest}: {parts[largest]} characters.")
            raise PromptOverCeiling(self.refusal)


def _rendered_size(body: Any) -> int:
    messages = body.get("messages") if isinstance(body, dict) else None
    return sum(_size(m) for m in messages) if isinstance(messages, list) else len(json.dumps(body))


class CeilingClient:
    """A BAML client that refuses a call whose rendered prompt is over the ceiling.

    Each call is rendered first (BAML's own `request`, which sends nothing), so what is measured is
    what would be sent. `refuse` makes what is raised: an engine on Restate passes one that its run
    does not retry. Put it outside the recorder, so a refused call records no model call.
    """

    def __init__(self, inner: Any, ceiling: int, engine: str,
                 refuse: Callable[[str], Exception] = PromptOverCeiling):
        self._inner, self._ceiling, self._engine, self._refuse = inner, ceiling, engine, refuse

    def __getattr__(self, name: str) -> Any:
        attr = getattr(self._inner, name)
        if not (name[:1].isupper() and callable(attr)):
            return attr

        async def checked(*args: Any, **kwargs: Any) -> Any:
            await self._check(name, args, kwargs)
            return await attr(*args, **kwargs)

        checked.__name__ = name
        return checked

    async def _check(self, name: str, args: tuple, kwargs: dict) -> None:
        kwargs = dict(kwargs)
        # A render has no call to abort and nothing to collect.
        options = {k: v for k, v in (kwargs.pop("baml_options", None) or {}).items()
                   if k not in ("abort_controller", "collector")}
        request = await getattr(self._inner.request, name)(*args, **kwargs, baml_options=options)
        size = _rendered_size(request.body.json())
        print(f"[Engine {self._engine} PROMPT] call={name} chars={size} ceiling={self._ceiling}")
        if size > self._ceiling:
            raise self._refuse(
                f"The prompt for {name} is {size} characters, over the ceiling of {self._ceiling} "
                f"({ceiling_setting(self._engine)}), so it was not sent.")
