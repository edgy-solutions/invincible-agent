"""A model's confidence written as words is read, and never turns a good choice into a failed answer.

MEASURED 2026-12-03 (perf, from the saved replies of two replays): 11 of 1,485 replies wrote the
confidence as `0. nine`, some of them on unchanged prompts. The reply is otherwise correct. The
BAML parser reads that as 0.0, and a verb under the supervisor's 0.40 is refused as low confidence,
so the question misses its verb. A confidence with no digits at all (`high`, nothing, `null`) makes
the parser raise, which is a 502.

THE RULE (architect, 2026-12-04: "first read it properly. '0. nine' is 0.9, and a stray space is not
unreadable"), only for a confidence that is not a number AND that the parser raised on, read as 0.0,
or read outside [0, 1] (it reads a quoted `"0,9"` as 9.0):
* READ: number words are digits (`zero` to `nine`), `point` is the decimal point, and spaces are
  dropped. So `0. nine`, `0. 9`, `0 . 9 5`, `zero point nine`, `point nine` and `.9` are read, and so
  is a quoted `"0,9"` with a decimal comma. A value read must lie in [0, 1].
* UNREAD: anything else (`high`, nothing, `null`, `nan`, `nine`, `1. five`) is `UNREADABLE` (0.5), the
  value the recall guard already caps a weak subject at: the choice stands, and nothing treats it as
  strong. Only then is the reply MARKED (`confidence_unread`) and logged as such, and a reply
  carrying the mark never seeds a workflow step (answer_step_seeding.py refuses it).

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
#: The mark on a reply whose confidence could not be read. Engine O's replies carry it under this
#: name, and seeding refuses on it.
MARK = "confidence_unread"

#: The confidence field and its value, as the model wrote it: a quoted string, or the rest of the
#: line up to the comma that ends the field or the closing brace.
_FIELD = re.compile(r'("confidence(?:_score)?"\s*:[ \t]*)("[^"\n]*"|[^,\n}]*)')
_WORDS = {w: str(i) for i, w in enumerate(
    "zero one two three four five six seven eight nine".split())}
_WORDS["point"] = "."


def read(said: str) -> float | None:
    """The number in [0, 1] that `said` writes, or None when it cannot be read as one."""
    text = re.sub(r"[a-z]+", lambda w: _WORDS.get(w.group(0), w.group(0)), said.lower())
    text = re.sub(r"\s+", "", text)
    if re.fullmatch(r"\d*,\d+", text):
        text = text.replace(",", ".")
    try:
        value = float(text)
    except ValueError:
        return None
    return value if math.isfinite(value) and 0.0 <= value <= 1.0 else None


def rewrite(reply: str) -> tuple[str, bool] | None:
    """``(reply with its confidence written as a number, whether it could not be read)``, or None
    when there is nothing to change: the confidence already is a number, or the reply has no
    confidence field. The LAST field counts: a model may think aloud before its reply."""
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
    value = read(said)
    unread = value is None
    value = UNREADABLE if unread else value
    return f"{reply[:found.start(2)]}{value}{reply[found.end(2):]}", unread


def readable(reply: str) -> str | None:
    """`rewrite`'s text alone."""
    out = rewrite(reply)
    return out and out[0]


def confidence_unread(result) -> bool:
    """Whether `result`, a parsed model reply, carries the mark."""
    return getattr(result, MARK, False) is True


def _beyond(said) -> bool:
    """A parsed confidence that cannot be one: NaN, or outside [0, 1]."""
    return isinstance(said, (int, float)) and not 0.0 <= said <= 1.0


def _mark(result):
    # The parsed types refuse a field they do not declare; the mark is not one, so it is set on the
    # instance directly. It is never serialised, and `confidence_unread` is how it is read.
    object.__setattr__(result, MARK, True)
    return result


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
        if said != 0 and not _beyond(said):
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
        out = rewrite(reply) if isinstance(reply, str) else None
        if out is None:
            return None
        text, unread = out
        try:
            parsed = getattr(self._inner.parse, name)(
                text, baml_options={"tb": opts["tb"]} if opts.get("tb") is not None else {})
        except Exception as exc:  # noqa: BLE001 -- it is broken in another way too
            _log.warning("%s: the reply does not parse with its confidence made readable (%s)",
                         name, type(exc).__name__)
            return None
        if unread:
            _log.warning("%s: the model's confidence could not be read; it stands at %s, and the "
                         "reply is marked %s and never seeds a step", name, UNREADABLE, MARK)
            return _mark(parsed)
        _log.warning("%s: the model's confidence was not a number; read as %s", name,
                     getattr(parsed, "confidence_score", getattr(parsed, "confidence", None)))
        return parsed
