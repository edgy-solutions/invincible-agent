"""A model's confidence written as words is read, and never turns a good choice into a failed answer.

MEASURED 2026-12-03 (perf, from the saved replies of two replays): 11 of 1,485 replies wrote the
confidence as `0. nine`, some of them on unchanged prompts. The reply is otherwise correct. The
BAML parser reads that as 0.0, and a verb under the supervisor's 0.40 is refused as low confidence,
so the question misses its verb. A confidence with no digits at all (`high`, nothing, `null`) makes
the parser raise, which is a 502.

THE RULE, only for a confidence that is not a number AND that the parser raised on or read as 0.0:
* `0.` and one digit or number word is that digit: `0. nine` and `0. 9` are 0.9.
* Anything else is `UNREADABLE` (0.5), the value the recall guard already caps a weak subject at:
  the choice stands, and nothing treats it as strong.

Only the confidence's own text is changed, and the reply is parsed again by the same parser, so a
reply that is broken in any other way still fails exactly as it does today. A confidence that is a
number is never touched, 0.0 included. No model call is made.
"""
from __future__ import annotations

import logging
import math
import re

_log = logging.getLogger(__name__)

UNREADABLE = 0.5

#: The confidence field and its value, as the model wrote it: a quoted string, or the rest of the
#: line up to the comma that ends the field or the closing brace.
_FIELD = re.compile(r'("confidence(?:_score)?"\s*:[ \t]*)("[^"\n]*"|[^,\n}]*)')
_WORDS = {w: str(i) for i, w in enumerate(
    "zero one two three four five six seven eight nine".split())}
_SPOKEN = re.compile(r"0?\s*\.\s*(\d+|" + "|".join(_WORDS) + r")")


def readable(reply: str) -> str | None:
    """``reply`` with its confidence written as a number, or None when there is nothing to change:
    the confidence already is a number, or the reply has no confidence field. The LAST field counts:
    a model may think aloud before its reply."""
    found = None
    for found in _FIELD.finditer(reply or ""):
        pass
    if found is None:
        return None
    said = found.group(2).strip().strip('"').strip()
    try:
        if math.isfinite(float(said.rstrip("%."))):
            return None
    except ValueError:
        pass
    spoken = _SPOKEN.fullmatch(said.lower())
    digits = spoken and _WORDS.get(spoken.group(1), spoken.group(1))
    value = float("0." + digits) if digits else UNREADABLE
    return f"{reply[:found.start(2)]}{value}{reply[found.end(2):]}"


class ReadableConfidenceClient:
    """Wraps the BAML async client. Every model call is made once and unchanged; only a reply whose
    confidence could not be read is parsed a second time."""

    def __init__(self, inner, *, collector_factory=None):
        self._inner = inner
        self._collector_factory = collector_factory

    def __getattr__(self, name):
        attr = getattr(self._inner, name)
        if name[:1].isupper() and callable(attr):
            async def _read(*args, **kwargs):
                return await self._call(name, attr, args, kwargs)

            _read.__name__ = name
            return _read
        return attr

    def _collector(self):
        if self._collector_factory is not None:
            return self._collector_factory()
        import baml_py
        return baml_py.Collector()

    async def _call(self, name, fn, args, kwargs):
        opts = dict(kwargs.get("baml_options") or {})
        if not opts.get("collector"):
            opts["collector"] = self._collector()
        try:
            result = await fn(*args, **{**kwargs, "baml_options": opts})
        except Exception as exc:
            again = self._again(name, getattr(exc, "raw_output", None), opts)
            if again is None:
                raise
            return again
        said = getattr(result, "confidence_score", getattr(result, "confidence", None))
        if said != 0:
            return result
        again = self._again(name, self._reply(opts["collector"]), opts)
        return result if again is None else again

    @staticmethod
    def _reply(collector):
        try:
            return (collector[0] if isinstance(collector, list) else collector).last.raw_llm_response
        except Exception:  # noqa: BLE001 -- no text to read means nothing to change
            return None

    def _again(self, name, reply, opts):
        """The reply parsed with its confidence made readable, or None: today's outcome stands."""
        text = readable(reply) if isinstance(reply, str) else None
        if text is None:
            return None
        try:
            parsed = getattr(self._inner.parse, name)(
                text, baml_options={"tb": opts["tb"]} if opts.get("tb") is not None else {})
        except Exception as exc:  # noqa: BLE001 -- it is broken in another way too
            _log.warning("%s: the reply does not parse with its confidence made readable (%s)",
                         name, type(exc).__name__)
            return None
        _log.warning("%s: the model's confidence was not a number; read as %s", name,
                     getattr(parsed, "confidence_score", getattr(parsed, "confidence", None)))
        return parsed
