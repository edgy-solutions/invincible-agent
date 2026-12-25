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

A WHOLE-NUMBER FIT (`fit_percent`, ClassifyPredicate's field since 2026-12-22, an int in 0..100) is
read by the same rule on its own scale, named by the field. OBSERVED on baml-py 0.219.0, 2026-12-22,
parsing an int field offline: `90`, `"90"`, `90%`, `90.` and `100.0` read 90, 90, 90, 90 and 100;
`1e2` reads 100; `101` and `-5` are read as they are, beyond the range; and a DECIMAL is rounded
without a word: `90.5` is 91, `0.9` is 1, `0. nine` is 0, `9/10` is 1. `ninety`, `nine zero`,
`forty-five`, `one hundred`, `high`, `null`, nothing, and a reply without the field all raise. So a
decimal never reaches the model-facing reader as an error, and the reply's own text is checked on
every call, not only on a failure.
* READ: a whole-number literal 0..100 (left alone), the number words `zero` to `ninety`, a tens word
  and a digit (`forty five`, `forty-five`), `hundred` and `one hundred`, and a digit-word sequence
  (`nine zero` is 90, `four 5` is 45). The value must be a whole number in 0..100.
* UNREAD: everything else, ANY decimal included (`0.9`, `90.5`, `0. nine`: it is not a whole number,
  so it is marked and not rounded), `101`, `-5`, `90%`, `9/10`, `high`, `null`, nothing. It stands at
  `FIT_UNREADABLE` (50) and carries the mark.
* The parser also takes the key bare, in single quotes, or with the value after a line break, and
  rounds a decimal in each (found by rev-c, 2026-12-23), so the reader finds the field in all of
  them. A parsed fit whose field the text does not show, or whose value is outside 0..100, is
  marked at 50 too.
"""
from __future__ import annotations

import logging
import math
import re

_log = logging.getLogger(__name__)

UNREADABLE = 0.5
#: The same value on the 0..100 scale of `fit_percent`.
FIT_UNREADABLE = 50
#: The mark on a reply whose confidence could not be read. Engine O's replies carry it under this
#: name, and seeding refuses on it.
MARK = "confidence_unread"

#: The confidence field and its value, as the model wrote it: a quoted string, or the rest of the
#: line up to the comma that ends the field or the closing brace.
_FIELD = re.compile(r'("confidence(?:_score)?"\s*:[ \t]*)("[^"\n]*"|[^,\n}]*)')
#: The `fit_percent` field and its value, in every spelling the parser accepts: the key in double
#: quotes, in single quotes or bare, and the value on the same line or after a line break. The key
#: must stand where a key does, at the start of a line or after `{` or `,`, so that prose naming the
#: field mid-sentence is not taken for it.
_FIT = re.compile(r"""((?:^|[{,])[ \t]*(?:"fit_percent"|'fit_percent'|fit_percent)\s*:\s*)"""
                  r"""("[^"\n]*"|'[^'\n]*'|[^,\n}]*)""", re.M)
_WORDS = {w: str(i) for i, w in enumerate(
    "zero one two three four five six seven eight nine".split())}
_WORDS["point"] = "."
_TENS = {w: 10 * (i + 2) for i, w in enumerate(
    "twenty thirty forty fifty sixty seventy eighty ninety".split())}
_TEENS = {w: 10 + i for i, w in enumerate(
    "ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split())}


def _digit(token: str) -> str | None:
    """`nine` or `9` as "9"; None for any other token."""
    if re.fullmatch(r"\d", token):
        return token
    return None if token == "point" else _WORDS.get(token)


def read_percent(said: str) -> int | None:
    """The whole number in 0..100 that `said` writes in words or digit words, or None."""
    # A hyphen joins two words (`forty-five`); any other `-` stays in a token `_digit` rejects.
    tokens = re.split(r"\s+|(?<=[a-z])-(?=[a-z])", said.lower().strip())
    value = None
    if tokens in (["hundred"], ["one", "hundred"]):
        value = 100
    elif len(tokens) == 1 and tokens[0] in _TEENS:
        value = _TEENS[tokens[0]]
    elif len(tokens) == 1 and tokens[0] in _TENS:
        value = _TENS[tokens[0]]
    elif len(tokens) == 2 and tokens[0] in _TENS and _digit(tokens[1]) not in (None, "0"):
        value = _TENS[tokens[0]] + int(_digit(tokens[1]))
    elif all(_digit(t) is not None for t in tokens):
        value = int("".join(_digit(t) for t in tokens))
    return value if value is not None and 0 <= value <= 100 else None


def _whole_percent(said: str) -> bool:
    """A whole-number literal in 0..100, which the parser reads as it stands."""
    return re.fullmatch(r"\d+", said) is not None and int(said) <= 100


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


def _fit_said(field: re.Match) -> str:
    """What the model wrote as the fit, without its quotes."""
    return field.group(2).strip().strip("\"'").strip()


def _fit_why(said: str) -> str:
    """Why a fit the model wrote cannot stand, as the log says it. Perf counts the replies by these
    sentences, so each kind of fit has its own: a number beyond 0..100, a number that is not a whole
    number (`0.9`, `90.5`, `0. nine`, `90%`), and anything else."""
    try:
        value = float(re.sub(r"\s+", "", said).rstrip("%"))
    except ValueError:
        value = read(said)
    if value is not None and math.isfinite(value) and not 0 <= value <= 100:
        return "its fit_percent is outside 0..100"
    if value is not None and math.isfinite(value):
        return "its fit_percent is not written as a whole number"
    return "its fit_percent could not be read"


def _is_number(said: str) -> bool:
    try:
        return math.isfinite(float(said.rstrip("%.")))
    except ValueError:
        return False


def _last(field: re.Pattern, reply: str | None) -> re.Match | None:
    """The LAST match of `field` in `reply`: a model may think aloud before its reply."""
    found = None
    for found in field.finditer(reply or ""):
        pass
    return found


def rewrite(reply: str) -> tuple[str, bool] | None:
    """``(reply with its confidence written as a number, whether it could not be read)``, or None
    when there is nothing to change: the confidence already is a number, or the reply has no
    confidence field. The LAST field counts: a model may think aloud before its reply."""
    found = _last(_FIT, reply)
    if found is not None:
        said = _fit_said(found)
        if _whole_percent(said):
            return None
        value = read_percent(said)
        unread = value is None
        value = FIT_UNREADABLE if unread else value
        return f"{reply[:found.start(2)]}{value}{reply[found.end(2):]}", unread
    found = _last(_FIELD, reply)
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
    return getattr(result, "confidence_score", getattr(result, "confidence", getattr(result, "fit_percent", None)))


def _set_confidence(item, value: float) -> None:
    setattr(item, next(f for f in ("confidence_score", "confidence", "fit_percent") if hasattr(item, f)), value)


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
                # The parser raises on a fit written in words (`ninety`, `high`), so a fit reply
                # reaches the reader here as well as through `_fit`.
                found = _last(_FIT, raw) if isinstance(raw, str) else None
                again = self._again(name, raw, opts,
                                    fit_why=None if found is None else _fit_why(_fit_said(found)))
            if again is None:
                raise
            return again
        if isinstance(result, list):
            again = self._each(name, self._reply(opts["collector"]), opts)
            return result if again is None else again
        if hasattr(result, "fit_percent"):
            return self._fit(name, result, self._reply(opts["collector"]), opts)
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

    def _fit(self, name, result, reply, opts):
        """A parsed whole-number fit, as it stands only when the reply's text shows a whole number in
        0..100. The parser rounds a decimal into an int without a word (`0.9` is 1), so the reply's
        own text is checked on every call. A fit whose text cannot be found, whose reply will not
        parse once made readable, or whose value is outside 0..100 stands at `FIT_UNREADABLE` and
        carries the mark. With no reply text at all there is nothing to read, and the parse stands
        when it is in range."""
        found = _last(_FIT, reply) if isinstance(reply, str) else None
        if isinstance(reply, str) and found is None:
            return self._unread_fit(name, result, "its fit_percent was not found in the reply's text")
        if found is not None and rewrite(reply) is not None:
            again = self._again(name, reply, opts, fit_why=_fit_why(_fit_said(found)))
            if again is not None:
                return again
            return self._unread_fit(name, result, "it does not parse with its fit_percent made readable")
        said = result.fit_percent
        if isinstance(said, int) and not isinstance(said, bool) and 0 <= said <= 100:
            return result
        return self._unread_fit(name, result, "its fit_percent is outside 0..100")

    @staticmethod
    def _unread_fit(name, result, why):
        _set_confidence(result, FIT_UNREADABLE)
        _log.warning("%s: %s; it stands at %s, and the reply is marked %s and never seeds a step",
                     name, why, FIT_UNREADABLE, MARK)
        return _mark(result)

    def _again(self, name, reply, opts, *, fit_why=None):
        """The reply parsed with its confidence made readable, or None: today's outcome stands.
        `fit_why` is given for a `fit_percent` reply: the log then says what was wrong with the fit,
        in `_fit_why`'s words, and not the sentences for a confidence in [0, 1]."""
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
        if unread and fit_why is not None:
            return self._unread_fit(name, parsed, fit_why)
        if fit_why is not None:
            _log.warning("%s: its fit_percent was written in words; read as %s", name,
                         _confidence(parsed))
            return parsed
        if unread:
            _log.warning("%s: the model's confidence could not be read; it stands at %s, and the "
                         "reply is marked %s and never seeds a step", name, _confidence(parsed), MARK)
            return _mark(parsed)
        _log.warning("%s: the model's confidence was not a number; read as %s", name,
                     _confidence(parsed))
        return parsed
