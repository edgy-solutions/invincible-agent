"""Period phrases: what a question's `window` may say, and the periods each one means.

THE MODEL ONLY PICKS. A `window` element is a period label, a quarter / half / fiscal-year label of
the declared fiscal calendar, or a phrase from the fixed list in `policy/fin_period_phrases.yaml`.
Turning it into periods is this module's code, from the calendar and the reporting cut-off; nothing
is guessed. What is not on the list, a date phrase ("since March", "in 2025"), and a phrase whose
periods all fall after the cut-off are REFUSED (`WindowRefused`, a code and a plain message).

TWO SETTINGS ARE DECLARED, NOT CODED (both in the same file):
  * `last_means`: "last quarter" is the most recent quarter all of whose periods are reported
    (`most_recent_complete`), or the quarter before the one holding the cut-off (`before_current`).
  * `before_first_reported`: "last 4 quarters" that reaches before the first reported period answers
    with what exists and says so (`partial`), or refuses (`refuse`). When none of the asked periods
    exist it refuses either way.
A file that is missing, or holds an unknown setting value or a phrase entry with an unknown unit or which,
does not stop the engine: no phrase is read, the fault is an ERROR in the log at start, and an answer says
that a phrase was not applied (RULED 2026-12-12: never a silent fallback). See `settings`.

PURE: `resolve` reads no store. The caller supplies the calendar, the reported periods (first
reported through the cut-off, in calendar order) and the settings.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Optional

import yaml

ENV = "FIN_PERIOD_PHRASES"
FILE_NAME = "fin_period_phrases.yaml"

LAST_MEANS = ("most_recent_complete", "before_current")
BEFORE_FIRST = ("partial", "refuse")
UNITS = ("period", "month", "quarter", "half", "year", "all")
WHICH = ("this", "last")
_TOP_KEYS = {"last_means", "before_first_reported", "phrases"}

#: The plural a message uses for each unit.
_PLURAL = {"period": "periods", "month": "months", "quarter": "quarters", "half": "halves",
           "year": "fiscal years", "all": "periods"}
_SINGULAR = {"period": "period", "month": "month", "quarter": "quarter", "half": "half",
             "year": "fiscal year", "all": "period"}


class PhrasesError(ValueError):
    """The declared phrase file is invalid. Always names the file."""


class WindowRefused(Exception):
    """A `window` this engine will not read. `code` is a stable name; `message` is plain words."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class Phrase:
    unit: str
    which: str
    n: int = 1


@dataclass(frozen=True)
class Settings:
    last_means: str
    before_first_reported: str
    phrases: dict[str, Phrase]       # keyed by the normalised phrase (lower case, single spaces)
    source: str = ""
    declared: bool = True            # False: the phrase file is missing or broken (see `settings`)
    problem: str = ""                # why, for the log: it names the file, so it is never put in an answer

    def labels(self) -> list[str]:
        """The phrases as the file wrote them are not kept; the normalised keys are the offered words."""
        return list(self.phrases)


@dataclass(frozen=True)
class Resolution:
    periods: list[str]
    source: str                      # "asked" | "default"
    asked: Optional[list[str]]
    note: str
    phrases_unread: str = ""         # set on a default made while no phrase can be read: what the answer must say
    empty: tuple[str, ...] = ()      # periods in `periods` in which the program has no data: computed over, never stated as read


def normalise(text: str) -> str:
    return " ".join(str(text).split()).lower()


# ── loading ─────────────────────────────────────────────────────────────────────────────

def _default_path() -> Path:
    """`<repo>/policy/fin_period_phrases.yaml`, found by walking up (as `measure_verbs` finds its
    policy directory), not by counting levels: in the flattened image this file is `/app/<module>.py`."""
    here = Path(__file__).resolve()
    for ancestor in here.parents:
        candidate = ancestor / "policy" / FILE_NAME
        if candidate.is_file():
            return candidate
    return Path("/app/policy") / FILE_NAME


def load_settings(path: str | Path | None = None) -> Settings:
    """The declared settings and phrase list. A bad file RAISES `PhrasesError`; nothing defaults."""
    p = Path(path) if path is not None else Path(os.environ.get(ENV) or _default_path())
    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise PhrasesError(f"{p}: cannot be read ({type(exc).__name__})") from exc
    except yaml.YAMLError as exc:
        raise PhrasesError(f"{p}: is not valid YAML") from exc
    if not isinstance(raw, dict):
        raise PhrasesError(f"{p}: must be a mapping")
    extra = sorted(set(raw) - _TOP_KEYS, key=str)
    if extra:
        raise PhrasesError(f"{p}: unknown key(s) {extra}; expected {sorted(_TOP_KEYS)}")
    for key, allowed in (("last_means", LAST_MEANS), ("before_first_reported", BEFORE_FIRST)):
        if raw.get(key) not in allowed:
            raise PhrasesError(f"{p}: {key} is {raw.get(key)!r}; it is one of {list(allowed)}")
    entries = raw.get("phrases")
    if not isinstance(entries, dict) or not entries:
        raise PhrasesError(f"{p}: phrases must be a non-empty mapping")
    phrases: dict[str, Phrase] = {}
    for name, spec in entries.items():
        key = normalise(name)
        if not key:
            raise PhrasesError(f"{p}: an empty phrase")
        if key in phrases:
            raise PhrasesError(f"{p}: phrase {name!r} is listed twice")
        if not isinstance(spec, dict):
            raise PhrasesError(f"{p}: phrase {name!r} must be a mapping of unit, which and n")
        unknown = sorted(set(spec) - {"unit", "which", "n"}, key=str)
        if unknown:
            raise PhrasesError(f"{p}: phrase {name!r} has unknown key(s) {unknown}")
        unit, which, n = spec.get("unit"), spec.get("which"), spec.get("n")
        if unit not in UNITS:
            raise PhrasesError(f"{p}: phrase {name!r} has unit {unit!r}; it is one of {list(UNITS)}")
        if which not in WHICH:
            raise PhrasesError(f"{p}: phrase {name!r} has which {which!r}; it is one of {list(WHICH)}")
        if which == "last":
            if unit == "all":
                raise PhrasesError(f"{p}: phrase {name!r}: 'last' has no meaning for unit 'all'")
            if isinstance(n, bool) or not isinstance(n, int) or n < 1:
                raise PhrasesError(f"{p}: phrase {name!r}: 'last' needs n, a whole number of 1 or more")
        elif n is not None:
            raise PhrasesError(f"{p}: phrase {name!r}: 'this' takes no n")
        phrases[key] = Phrase(unit=unit, which=which, n=n if which == "last" else 1)
    return Settings(raw["last_means"], raw["before_first_reported"], phrases, str(p))


_cache: dict[str, Settings] = {}


#: What a person is told when a phrase they asked for cannot be read, and when none was seen but one may have
#: been said. Neither names the file: that is the log's.
PHRASES_UNREAD = ("this deployment's list of period phrases is missing or broken, so only exact period labels "
                  "are read")
PHRASES_UNREAD_DEFAULT = ('Period phrases such as "last quarter" cannot be read in this deployment, so if the '
                          "question named one, it was not applied")


def settings() -> Settings:
    """The settings the environment declares, loaded on first use and once per path: never at import, so the
    file is not a boot dependency.

    NEVER RAISES, AND NEVER HIDES WHY. A missing or broken file yields `declared=False` with `problem` naming
    the file and the fault: exact period labels and the default window are still read, a phrase is refused
    with `PHRASES_UNREAD`, and a default says `PHRASES_UNREAD_DEFAULT`. `main`'s lifespan logs `problem` as an
    error at start."""
    key = os.environ.get(ENV) or str(_default_path())
    if key not in _cache:
        try:
            _cache[key] = load_settings(key)
        except PhrasesError as exc:
            _cache[key] = Settings(LAST_MEANS[0], BEFORE_FIRST[0], {}, key, declared=False, problem=str(exc))
    return _cache[key]


def exact(periods: list[str], asked: "list[str] | str", *, missing: "list[str] | tuple" = ()) -> Resolution:
    """The resolution of a window that named period labels and nothing else: those periods, as asked. `missing`
    are the periods asked that hold no data, before, after or between the reported periods: the note names them
    and they are not among the periods used. Nothing is refused."""
    given = [asked] if isinstance(asked, str) else list(asked)
    tail = f"; nothing is reported for {', '.join(missing)}" if missing else ""
    return Resolution([p for p in periods if p not in missing], "asked", given,
                      "periods asked: " + ", ".join(given) + tail)


def name_empty(res: Resolution, held: "set[str] | frozenset[str]", order: dict[str, int]) -> Resolution:
    """`res` with the periods of it that hold no data (not in `held`) named as such in the note and listed in
    `empty`, so the answer does not state them as read. `periods` stays whole: the figure is computed over it.
    `res` itself when none is empty."""
    empty = tuple(p for p in res.periods if p in order and p not in held)
    if not empty:
        return res
    clause = f"; nothing is reported for {_span(list(empty), order)}"
    tail = f". {res.phrases_unread}" if res.phrases_unread else ""
    if tail and res.note.endswith(tail):
        note = res.note[:-len(tail)] + clause + tail   # the trailing sentence stays last
    else:
        note = res.note + clause
    return replace(res, note=note, empty=empty)


def labels_only_calendar(labels: Any) -> Any:
    """A calendar that knows its period labels and nothing else: no quarter, half or fiscal year is named.
    For an engine whose periods were installed bare; a quarter label or "last quarter" then resolves to nothing."""
    from types import SimpleNamespace
    rows = tuple(SimpleNamespace(label=lab, quarter="", half="", fiscal_year="") for lab in labels)
    return SimpleNamespace(periods=rows, labels=tuple(labels), order={lab: i for i, lab in enumerate(labels)})


# ── resolution ──────────────────────────────────────────────────────────────────────────

_MONTHS = ("january february march april may june july august september october november december "
           "jan feb mar apr jun jul aug sep sept oct nov dec").split()
_DATE_WORDS = ("since", "before", "after", "from", "until")
_DATE_RE = re.compile(r"\b(" + "|".join((*_MONTHS, *_DATE_WORDS)) + r")\b|\b(19|20)\d{2}\b", re.I)


def _span(labels: list[str], order: dict[str, int]) -> str:
    """`<first> to <last>`, or one label; runs that are not contiguous are joined with commas."""
    runs: list[list[str]] = []
    for lab in sorted(labels, key=order.__getitem__):
        if runs and order[lab] == order[runs[-1][-1]] + 1:
            runs[-1].append(lab)
        else:
            runs.append([lab])
    return ", ".join(r[0] if len(r) == 1 else f"{r[0]} to {r[-1]}" for r in runs)


def check_named(window: "list[str] | str", *, calendar: Any, settings: Settings) -> None:
    """Refuse, BEFORE any read, a window element that is neither a calendar label nor a listed phrase.

    Master refused an unknown period before it read a row; a phrase is read after, but a string that names
    nothing must not cost a read. Raises `WindowRefused` as `resolve` does; returns None when every element
    is something `resolve` can try."""
    known = {r.label.lower() for r in calendar.periods}
    if settings.declared:
        for r in calendar.periods:
            known |= {str(getattr(r, a)).lower() for a in ("quarter", "half", "fiscal_year") if getattr(r, a)}
        known |= set(settings.phrases)
    for el in ([window] if isinstance(window, str) else list(window)):
        text = " ".join(str(el).split())
        if text.lower() in known:
            continue
        if not settings.declared:
            raise WindowRefused("window_phrase_unknown", PHRASES_UNREAD)
        if _DATE_RE.search(text):
            raise WindowRefused("window_date_phrase",
                                f"{text!r} is a date phrase: dates are not read; name a period, quarter, "
                                "half or year of the fiscal calendar")
        raise WindowRefused("window_phrase_unknown",
                            f"{text!r} is not a phrase this engine reads: only the listed phrases "
                            "and the fiscal calendar's period, quarter, half and year labels are accepted")


def default(periods: list[str], *, calendar: Any, settings: Settings,
            reporting: Optional[str] = None) -> Resolution:
    """No window was asked: `periods` are the ones the answer sums, said so. `reporting` is the period the data
    reports through, when it names one: where `periods` run past it, the note says the later ones are included."""
    order = calendar.order
    note = f"every reported period, {_span(periods, order)}"
    if reporting in order and order[reporting] < order[periods[-1]]:
        note = (f"every period in the data, {_span(periods, order)}, including those after its reporting period, "
                f"{reporting}")
    if not settings.declared:   # "no period was asked" is not known here: a phrase could not have been offered
        return Resolution(list(periods), "default", None, f"{note}. {PHRASES_UNREAD_DEFAULT}",
                          phrases_unread=PHRASES_UNREAD_DEFAULT)
    return Resolution(list(periods), "default", None, f"no period was asked: {note}")


def resolve(window: list[str] | str | None, *, calendar: Any, reported: list[str],
            settings: Settings) -> Resolution:
    """The periods a `window` means, from the declared calendar and the reporting cut-off.

    `reported` is the program's reported periods in calendar order, first reported through the
    cut-off (inclusive). `window` None is the default: every reported period, said so."""
    order = calendar.order
    rep = [p for p in reported if p in order]
    if not rep:
        raise WindowRefused("window_before_first_reported", "no period is reported for this program")
    first, cutoff = rep[0], rep[-1]
    if window is None:
        return default(rep, calendar=calendar, settings=settings)
    asked = [window] if isinstance(window, str) else list(window)
    if not asked:
        raise WindowRefused("window_phrase_unknown", "an empty window was asked; name a period, a quarter, "
                            "a half, a fiscal year or a listed phrase")
    rows = calendar.periods
    labels = [r.label for r in rows]
    cut_i, first_i = order[cutoff], order[first]
    repset = set(rep)

    def units(kind: str) -> list[tuple[str, list[str]]]:
        """(unit label, its periods) in calendar order."""
        if kind in ("period", "month"):
            return [(r.label, [r.label]) for r in rows]
        attr = {"quarter": "quarter", "half": "half", "year": "fiscal_year"}[kind]
        out: dict[str, list[str]] = {}
        for r in rows:
            if getattr(r, attr):  # a calendar of bare labels names no quarter, half or year
                out.setdefault(getattr(r, attr), []).append(r.label)
        return list(out.items())

    named: dict[str, list[str]] = {}          # case-folded calendar label -> its periods
    for r in rows:
        named.setdefault(r.label.lower(), [r.label])
    if settings.declared:
        for kind in ("quarter", "half", "year"):
            for lab, pers in units(kind):
                named.setdefault(lab.lower(), pers)

    def reached(candidates: list[str], what: str) -> list[str]:
        """`candidates` kept to the reported periods; refused when none remain."""
        kept = [p for p in candidates if p in repset]
        if kept:
            return kept
        if all(order[p] > cut_i for p in candidates):
            raise WindowRefused("window_after_cutoff",
                                f"{what} falls after the reporting cut-off; reported only through {cutoff}")
        raise WindowRefused("window_before_first_reported",
                            f"{what} falls before the first reported period; nothing is reported before {first}")

    nothing_before = f"; nothing is reported before {first}"
    starts_early = False                      # some asked range starts before the data does: said once, at the end
    got: list[str] = []
    notes: list[str] = []
    for el in asked:
        text = " ".join(str(el).split())
        key = text.lower()
        if key in named:
            periods = reached(named[key], text)
            starts_early |= order[named[key][0]] < first_i
            got += periods
            notes.append(f"{text}: {_span(periods, order)}" if len(named[key]) > 1 else text)
            continue
        ph = settings.phrases.get(key)
        if ph is None:
            if not settings.declared:
                raise WindowRefused("window_phrase_unknown", PHRASES_UNREAD)
            if _DATE_RE.search(text):
                raise WindowRefused("window_date_phrase",
                                    f"{text!r} is a date phrase: dates are not read; name a period, quarter, "
                                    "half or year of the fiscal calendar")
            raise WindowRefused("window_phrase_unknown",
                                f"{text!r} is not a phrase this engine reads: only the listed phrases "
                                "and the fiscal calendar's period, quarter, half and year labels are accepted")
        if ph.unit == "all":
            got += rep
            notes.append(f"{text}: {_span(rep, order)}")
            continue
        us = units(ph.unit)
        if not any(cutoff in ps for _, ps in us):
            raise WindowRefused("window_phrase_unknown",
                                f"{text!r} cannot be read: the fiscal calendar names no {_PLURAL[ph.unit]}")
        holds = next(i for i, (_, ps) in enumerate(us) if cutoff in ps)
        if ph.which == "this":
            lab, ps = us[holds]
            kept = [p for p in ps if p in repset]
            starts_early |= order[ps[0]] < first_i
            got += kept
            if all(order[p] <= cut_i for p in ps):
                span = _span(kept, order)
                notes.append(f"{text} = {lab}" + ("" if span == lab else f": {span}"))
            else:
                notes.append(f"{lab} so far: {_span(kept, order)} (reported through {cutoff})")
            continue
        # "last": the anchor unit, then the n units ending at it
        if settings.last_means == "before_current":
            anchor = holds - 1
        else:
            anchor = max((i for i, (_, ps) in enumerate(us) if order[ps[-1]] <= cut_i), default=-1)
        lo = anchor - ph.n + 1
        chosen = [us[i] for i in range(max(lo, 0), anchor + 1)]
        have = [(lab, [p for p in ps if p in repset]) for lab, ps in chosen]
        have = [(lab, ps) for lab, ps in have if ps]
        if not have:
            if anchor < 0:
                if settings.last_means == "before_current":  # the first one may be complete: it is the current one
                    raise WindowRefused(
                        "window_not_yet_complete",
                        f"no {_SINGULAR[ph.unit]} before {us[holds][0]} is in the fiscal calendar: "
                        f"reported {_span(rep, order)}")
                raise WindowRefused(
                    "window_not_yet_complete",
                    f"no {_SINGULAR[ph.unit]} is complete yet: reported {_span(rep, order)}")
            if all(order[ps[-1]] < first_i for _, ps in chosen):
                raise WindowRefused("window_before_first_reported", f"{text!r}: nothing is reported before {first}")
            raise WindowRefused("window_after_cutoff", f"{text!r} falls after the reporting cut-off; "
                                f"reported only through {cutoff}")
        short = len(have) < ph.n
        count = (f"{len(have)} of the {ph.n} {_PLURAL[ph.unit]} asked: "
                 f"{have[0][0] if len(have) == 1 else have[0][0] + ' to ' + have[-1][0]}")
        early = short or order[have[0][1][0]] > order[chosen[0][1][0]]
        if early and settings.before_first_reported == "refuse":
            raise WindowRefused("window_before_first_reported", f"{text!r} reaches before the first reported "
                                f"period: {count}{nothing_before}")
        starts_early |= early
        pers = [p for _, ps in have for p in ps]
        got += pers
        if short:
            notes.append(f"{text} = {count}")
        else:
            names = have[0][0] if len(have) == 1 else f"{have[0][0]} to {have[-1][0]}"
            tail = _span(pers, order)
            notes.append(f"{text} = {names}" + ("" if names == tail else f": {tail}"))
    periods = sorted(set(got), key=order.__getitem__)
    return Resolution(periods, "asked", asked, "; ".join(notes) + (nothing_before if starts_early else ""))
