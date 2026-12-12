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

A REPLY THAT IS A LIST (a call that may return several actions) is read item by item under the same
rule. It needs its own path because the parser never raises for one bad item: `0. nine` reads as 0.0
as above, but `high`, `0. 9`, `null` or nothing at all drops that item from the list without a word
(checked on baml-py 0.219.0, 2026-12-12). So the reply's own text says whether a confidence is
garbled, not the parsed items, a dropped item comes back, and only the item whose confidence could
not be read carries the mark.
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


def _said(field: re.Match) -> str:
    """What the model wrote as the confidence, without its quotes."""
    return field.group(2).strip().strip('"').strip()


def _is_number(said: str) -> bool:
    try:
        return math.isfinite(float(said.rstrip("%.")))
    except ValueError:
        return False


def rewrite(reply: str) -> tuple[str, bool] | None:
    """``(reply with its confidence written as a number, whether it could not be read)``, or None
    when there is nothing to change: the confidence already is a number, or the reply has no
    confidence field. The LAST field counts: a model may think aloud before its reply."""
    found = None
    for found in _FIELD.finditer(reply or ""):
        pass
    if found is None:
        return None
    said = _said(found)
    if _is_number(said):
        return None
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


def _confidence(result):
    """The confidence of a parsed reply, or of one item of a list reply; None when it has none."""
    return getattr(result, "confidence_score", getattr(result, "confidence", None))


def _set_confidence(item, value: float) -> None:
    setattr(item, "confidence_score" if hasattr(item, "confidence_score") else "confidence", value)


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
            raw = getattr(exc, "raw_output", None)
            again = self._each(name, raw, opts)
            if again is None:
                again = self._again(name, raw, opts)
            if again is None:
                raise
            return again
        if isinstance(result, list):
            again = self._each(name, self._reply(opts["collector"]), opts)
            return result if again is None else again
        said = _confidence(result)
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

    def _parse(self, name, text, opts):
        return getattr(self._inner.parse, name)(
            text, baml_options={"tb": opts["tb"]} if opts.get("tb") is not None else {})

    def _each(self, name, reply, opts):
        """A list reply with each garbled confidence made readable, or None: the reply is no list, or
        today's outcome stands.

        Each garbled confidence is first written as its own placeholder number, so an item in the
        parsed list is matched to the field it came from by value, never by counting: a model may
        think aloud before the list, and an item may be dropped for another reason."""
        fields = [f for f in _FIELD.finditer(reply) if not _is_number(_said(f))] \
            if isinstance(reply, str) else []
        if not fields:
            return None
        holders = [UNREADABLE + (n + 1) / 2**40 for n in range(len(fields))]

        def parsed(as_written=None):
            text, at = [], 0
            for n, field in enumerate(fields):
                if n != as_written:
                    text += [reply[at:field.start(2)], repr(holders[n])]
                    at = field.end(2)
            try:
                return self._parse(name, "".join(text) + reply[at:], opts)
            except Exception:  # noqa: BLE001 -- it is broken in another way too
                return None

        items = parsed()
        if not isinstance(items, list):
            return None
        changed = False
        for n, field in enumerate(fields):
            at = next((i for i, item in enumerate(items) if _confidence(item) == holders[n]), None)
            if at is None:
                continue  # not one of the reply's items: thought aloud, or dropped for another reason
            own = parsed(as_written=n)  # what the parser itself reads there, `9/10` for one
            own = _confidence(own[at]) if isinstance(own, list) and len(own) == len(items) else None
            if own and not _beyond(own):
                _set_confidence(items[at], own)
                continue
            changed, value = True, read(_said(field))
            _set_confidence(items[at], UNREADABLE if value is None else value)
            if value is None:
                _mark(items[at])
                _log.warning("%s: the confidence of item %d could not be read; it stands at %s, and "
                             "the item is marked %s and never seeds a step", name, at + 1, UNREADABLE, MARK)
            else:
                _log.warning("%s: the confidence of item %d was not a number; read as %s",
                             name, at + 1, value)
        return items if changed else None

    def _again(self, name, reply, opts):
        """The reply parsed with its confidence made readable, or None: today's outcome stands."""
        out = rewrite(reply) if isinstance(reply, str) else None
        if out is None:
            return None
        text, unread = out
        try:
            parsed = self._parse(name, text, opts)
        except Exception as exc:  # noqa: BLE001 -- it is broken in another way too
            _log.warning("%s: the reply does not parse with its confidence made readable (%s)",
                         name, type(exc).__name__)
            return None
        if unread:
            _log.warning("%s: the model's confidence could not be read; it stands at %s, and the "
                         "reply is marked %s and never seeds a step", name, UNREADABLE, MARK)
            return _mark(parsed)
        _log.warning("%s: the model's confidence was not a number; read as %s", name,
                     _confidence(parsed))
        return parsed
