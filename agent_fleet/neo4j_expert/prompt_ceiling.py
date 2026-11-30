"""The most engine E may send its model in one call. A prompt over it is refused, never sent.

Architect, 2026-11-29: "with a stated ceiling on prompt size. A prompt over the ceiling is refused
with a named cause, never sent." The size is in characters, because the engine has no tokenizer for
the model it is configured with. It is measured in front of every call: the loop keeps every tool
result, so a prompt that began small can end large.
"""
import json
import os
from typing import Any, Mapping, Optional

CEILING_SETTING = "ENGINE_E_PROMPT_CEILING_CHARS"
DEFAULT_CEILING_CHARS = 120_000
OUTCOME = "prompt_over_ceiling"
#: The share of the ceiling a person's past answers may take, as one part in this many.
PAST_ANSWERS_PART = 10

SCHEMA, PAST, TOOL_RESULTS, TOOLS, REST = (
    "the graph schema", "past answers", "tool results", "the descriptions of the tools",
    "the rest (the instructions, the question and the model's own steps)")


def ceiling_from_env(env: Optional[Mapping[str, str]] = None) -> int:
    raw = (os.environ if env is None else env).get(CEILING_SETTING) or str(DEFAULT_CEILING_CHARS)
    if not (raw.isascii() and raw.isdigit() and int(raw) > 0):
        raise ValueError(f"{CEILING_SETTING}={raw!r} is not a positive whole number of characters")
    return int(raw)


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

    def __init__(self, ceiling: int, schema: str = "", past: str = ""):
        self.ceiling, self.calls, self.refusal = ceiling, 0, None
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
        print(f"[Engine E PROMPT] step={self.calls} chars={total} ceiling={self.ceiling} "
              f"schema={parts[SCHEMA]} past={parts[PAST]} results={results} tools={described}")
        if total > self.ceiling:
            largest = max(parts, key=parts.get)
            self.refusal = (
                f"The prompt for step {self.calls} is {total} characters, over the ceiling of "
                f"{self.ceiling} ({CEILING_SETTING}), so it was not sent. Its largest part is "
                f"{largest}: {parts[largest]} characters.")
            raise PromptOverCeiling(self.refusal)
