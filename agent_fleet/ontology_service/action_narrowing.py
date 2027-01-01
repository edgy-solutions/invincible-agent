"""Narrow one domain's actions before the model picks one: pure, no network, OFF by default.

The finance action step offers the model every finance action (25 entries with the always-offered
ones), and the pick takes 11 to 12 seconds. This module shortens that list in code, from what the
actions themselves declare, before the enum is built. It never picks an action: it returns a
SUBSET of the rows it was given, in their order, and the model still chooses among them (or
UNKNOWN). Accepted by the architect on 2026-12-28 with rev-d's six corrections, which are marked
below as (1) to (6).

THE PASSES, on the rows whose `domains` meet the narrowed domains (every other row - seedCanvas,
explain, another domain's action - passes through untouched and is always offered):

  1. OWNING PHRASES. An action's phrases are its `verb_synonyms` plus the comma list after
     "OWNS the phrasings:" in its description. A phrase counts when it occurs in the question as
     whole words. LONGEST MATCH: a hit that sits inside another action's longer hit does not count
     for its owner ("eac" inside "eac trend").
  2. NEIGHBOURS. A kept action brings in every action it is linked to, in BOTH directions (1). A
     link is the other action's name written in a description ("NOT ... - that is finBurnRate"),
     or a declared `neighbours` pair (5).

THE GUARDS, each of which returns the FULL list unchanged:
  - nothing kept;
  - a part of the question that matches no phrase (rev-d, 2026-12-31). The question is split at
    commas, semicolons, question marks and "and"; a part with any word outside the `stop_words` and no
    matched phrase asks for something no phrase named, so cutting the list could cut its action
    ("show the cost at completion and the performance index"). The phrases of the actions in
    `never_narrows_alone` do not count as a match here. A calendar phrase is said in passing
    ("which period had the highest spend" is a burn-rate question), so a part that names only a
    calendar phrase still asks for something unnamed; a question whose only phrase is a calendar
    one gets the full list by the same rule. That holds while no other action's phrase sits inside
    one of theirs, and a test checks it on the real registrations. This rule needs no number and no
    list of question words. It replaced a bound on the words outside the matched phrases, which
    protected long questions only. Measured on 2026-12-31 against the repo's own finance questions
    (87 distinct, as written and with the program's name removed) and rev-d's short wordings:
    none loses its right action, and 37 of the 87 are narrowed. rev-d wrote those wordings and chose
    the rule after seeing them, and a question that asks two things with no comma or "and" between
    them can still lose one, so the switch stays off until #796's harness has measured it;
  - exactly one kept, which has no link either way: one lone survivor counts as nothing found (3);
  - more than `MAX_KEPT` kept.

THE ASK. `ask_subject` is True only when the subject is unresolved, at least one action was kept,
and every kept action is registered against a subject class (has an `input_uri`) (2). It is a
reading for the caller, not an answer; this module asks nothing.

What does not count, said once (6): NO shared word counts on its own. Only a whole declared phrase
keeps an action. The `stop_words` play one part only: a part of the question made of
nothing but them does not count as a part that matches no phrase. They never keep an action.
The page's content-word fallback (a word shared with a phrase, less a stop list) was built and
measured on 2026-12-31 and dropped: on a rewording with no declared phrase ("what
will NP-MERIDIAN end up costing in total") it kept finDrillRows on the word "up" and cut
finEacCalculation, the right action. A question that uses no declared phrase is therefore not
narrowed at all: it gets the full list, and the model picks as it does today.

CONFIGURATION. The four lists named above (the narrowed `domains`, the `stop_words`, the
`neighbours` pairs and `never_narrows_alone`) are read from `policy/predicate_narrowing.yaml`, or
from the file `PREDICATE_NARROWING_FILE` names (the architect's ruling of 2027-01-01). Every value
in it was fitted to the repo's own questions. A missing or invalid file narrows nothing: every
question gets the full list (`no_config`), and one WARNING names the file. The switch itself stays
`PREDICATE_NARROWING`, and it is off.
"""
from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path

try:
    from agent_fleet.utils.failure_text import failure
except ImportError:  # the engine image is flat
    from utils.failure_text import failure  # type: ignore[no-redef]

#: The switch. Read on every call, so a test or an operator flips it without a restart path.
FLAG_ENV = "PREDICATE_NARROWING"
#: Where the four lists live (the architect's ruling of 2027-01-01: configuration, not code).
FILE_ENV = "PREDICATE_NARROWING_FILE"
FILE_NAME = "predicate_narrowing.yaml"
_TOP_KEYS = {"domains", "stop_words", "neighbours", "never_narrows_alone"}

#: More kept than this and the narrowing gives the full list back (the page's bound).
MAX_KEPT = 12

#: Where a question divides into the things it asks for.
_PARTS = re.compile(r"[,;?]|\band\b", re.I)
_OWNS = re.compile(r"OWNS the phrasings:\s*(.*?)(?:\.\s|\.$|$)", re.S)

_log = logging.getLogger(__name__)


class ConfigError(ValueError):
    """The narrowing file is missing or invalid. Always names the file."""


@dataclass(frozen=True)
class Config:
    """`policy/predicate_narrowing.yaml`, read and checked."""
    #: The domains whose actions are narrowed. Every row outside them is always offered.
    domains: frozenset[str]
    #: (6) Question glue. A part with only these words is not an unmatched part; never a reason to
    #: keep an action.
    stop_words: frozenset[str]
    #: (5) Declared neighbours, each a pair of two action names, linked both ways.
    neighbours: frozenset[frozenset[str]]
    #: Actions whose phrases never shorten the list by themselves: they do not count as a part's
    #: match.
    never_narrows_alone: frozenset[str]


def enabled() -> bool:
    return os.getenv(FLAG_ENV, "").strip().lower() in {"1", "true", "on", "yes"}


def _default_path() -> Path:
    """`<repo>/policy/predicate_narrowing.yaml`, found by walking up (as period_phrases finds its
    file), not by counting levels: in the flattened image this module is `/app/action_narrowing.py`."""
    for ancestor in Path(__file__).resolve().parents:
        candidate = ancestor / "policy" / FILE_NAME
        if candidate.is_file():
            return candidate
    return Path("/app/policy") / FILE_NAME


def _names(p: Path, key: str, value) -> frozenset[str]:
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        raise ConfigError(f"{p}: {key} must be a list of non-empty strings")
    return frozenset(v.strip() for v in value)


_cache: dict[tuple[str, int], Config] = {}


def _configured_path() -> Path:
    """The file `FILE_ENV` names, else the one found by walking up to `policy/`."""
    return Path(os.environ.get(FILE_ENV) or _default_path())


def load_config(path: str | Path | None = None) -> Config:
    """The declared lists. A missing or bad file RAISES `ConfigError`; nothing defaults."""
    p = Path(path) if path is not None else _configured_path()
    try:
        key = (str(p), p.stat().st_mtime_ns)
    except OSError as exc:
        raise ConfigError(f"{p}: cannot be read ({type(exc).__name__})") from exc
    if key in _cache:
        return _cache[key]
    try:
        import yaml  # noqa: PLC0415 -- engine O has PyYAML only through uvicorn[standard]
    except ImportError as exc:
        raise ConfigError(f"{p}: PyYAML is not installed") from exc
    try:
        raw = yaml.safe_load(p.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"{p}: cannot be read ({type(exc).__name__})") from exc
    except (yaml.YAMLError, ValueError, RecursionError) as exc:
        # PyYAML raises more than YAMLError: an impossible date ("2026-02-30") is a ValueError and
        # very deep nesting a RecursionError. Each must give the full list, not fail the question.
        raise ConfigError(f"{p}: is not valid YAML ({type(exc).__name__})") from exc
    if not isinstance(raw, dict):
        raise ConfigError(f"{p}: must be a mapping")
    if set(raw) != _TOP_KEYS:
        raise ConfigError(f"{p}: keys are {sorted(map(str, raw))}; expected {sorted(_TOP_KEYS)}")
    domains = _names(p, "domains", raw["domains"])
    if not domains:
        raise ConfigError(f"{p}: domains must name at least one domain")
    if not isinstance(raw["stop_words"], str):
        raise ConfigError(f"{p}: stop_words is one string of words separated by spaces")
    stop_words = frozenset(raw["stop_words"].split())
    if any(w != norm(w).strip() for w in stop_words):
        raise ConfigError(f"{p}: a stop word is one lowercase word of letters and digits")
    pairs = []
    for row in raw["neighbours"] if isinstance(raw["neighbours"], list) else [None]:
        pair = row.get("pair") if isinstance(row, dict) else None
        names = _names(p, "a neighbours pair", pair) if isinstance(pair, list) else None
        if names is None or len(pair) != 2 or len(names) != 2 or not str(row.get("why") or "").strip():
            raise ConfigError(f"{p}: each neighbours row is a pair of two different actions and a why")
        pairs.append(names)
    alone = []
    for row in raw["never_narrows_alone"] if isinstance(raw["never_narrows_alone"], list) else [None]:
        action = row.get("action") if isinstance(row, dict) else None
        if not isinstance(action, str) or not action.strip() or not str(row.get("why") or "").strip():
            raise ConfigError(f"{p}: each never_narrows_alone row is an action and a why")
        alone.append(action.strip())
    cfg = Config(domains, stop_words, frozenset(pairs), frozenset(alone))
    _cache.clear()
    _cache[key] = cfg
    return cfg


def norm(text: str) -> str:
    """Lowercase, every run of non-alphanumerics one space, padded so `" p " in q` is whole words."""
    return " " + " ".join(re.sub(r"[^0-9a-z]+", " ", (text or "").lower()).split()) + " "


def local_name(verb_iri: str) -> str:
    return (verb_iri or "").rsplit(":", 1)[-1].rsplit("#", 1)[-1]


def phrases(row: dict) -> frozenset[str]:
    """The row's owning phrases, normalised, without padding. Synonyms plus the OWNS list."""
    out = [str(s) for s in (row.get("verb_synonyms") or [])]
    m = _OWNS.search(row.get("description") or "")
    if m:
        out += m.group(1).split(",")
    return frozenset(p for p in (norm(x).strip() for x in out) if p)


def links(rows: list[dict], neighbours: frozenset[frozenset[str]] = frozenset()) -> dict[str, set[str]]:
    """verb local name -> the local names it is linked to, both directions (1), declared pairs (5)."""
    names = {local_name(r.get("verb_iri", "")) for r in rows} - {""}
    out: dict[str, set[str]] = {n: set() for n in names}
    for r in rows:
        a = local_name(r.get("verb_iri", ""))
        desc = r.get("description") or ""
        for b in names - {a}:
            if re.search(rf"(?<![A-Za-z0-9_]){re.escape(b)}(?![A-Za-z0-9_])", desc):
                out[a].add(b)
                out[b].add(a)
    for pair in neighbours:
        a, b = sorted(pair)
        if a in names and b in names:
            out[a].add(b)
            out[b].add(a)
    return out


@dataclass(frozen=True)
class Narrowing:
    #: The rows to offer, a subset of the input in its order. The full input on every guard.
    offered: list[dict]
    #: Local names of the narrowed-domain actions kept; empty on every guard.
    kept: tuple[str, ...]
    #: phrase | nothing_found | unmatched_part | lone_without_link | too_many
    #: | nothing_to_narrow | no_config
    reason: str
    #: (2) True only when the subject is unresolved and every kept action needs one.
    ask_subject: bool = False

    @property
    def narrowed(self) -> bool:
        return bool(self.kept)


def narrow(query: str, rows: list[dict], *, subject_resolved: bool,
           domains: frozenset[str] | None = None, max_kept: int = MAX_KEPT,
           config: Config | None = None) -> Narrowing:
    if config is None:
        path = _configured_path()
        try:
            config = load_config(path)
        except ConfigError as exc:
            # The path is configuration; the error's own text (which can repeat what was read
            # from the file) goes only through failure(), as a type and a hash (saf, 01-01).
            _log.warning("action narrowing: %s was not read (%s); every question gets the full list",
                         path, failure(exc))
            return Narrowing(list(rows), (), "no_config")
    domains = config.domains if domains is None else domains
    scoped = [r for r in rows if set(r.get("domains") or ()) & domains and r.get("verb_iri")]
    if not scoped:
        return Narrowing(list(rows), (), "nothing_to_narrow")
    q = norm(query)
    own = {local_name(r["verb_iri"]): phrases(r) for r in scoped}

    # Pass 1, with longest match: a hit inside another action's longer hit does not count.
    hits = {v: {p for p in ps if f" {p} " in q} for v, ps in own.items()}
    longer = [(v, p) for v, hs in hits.items() for p in hs]
    kept = {v for v, hs in hits.items()
            if any(not any(w != v and len(p2) > len(p) and f" {p} " in f" {p2} " for w, p2 in longer)
                   for p in hs)}
    if not kept:
        return Narrowing(list(rows), (), "nothing_found")
    every = {p for v, ps in own.items() if v not in config.never_narrows_alone for p in ps}
    for part in _PARTS.split(query or ""):
        pq = norm(part)
        if any(w not in config.stop_words for w in pq.split()) and not any(f" {p} " in pq for p in every):
            return Narrowing(list(rows), (), "unmatched_part")

    linked = links(scoped, config.neighbours)
    kept |= {n for v in list(kept) for n in linked.get(v, ())}
    if len(kept) == 1:
        return Narrowing(list(rows), (), "lone_without_link")
    if len(kept) > max_kept:
        return Narrowing(list(rows), (), "too_many")

    inside = {id(r) for r in scoped}
    offered = [r for r in rows if id(r) not in inside or local_name(r["verb_iri"]) in kept]
    kept_rows = [r for r in scoped if local_name(r["verb_iri"]) in kept]
    ask = (not subject_resolved) and all(r.get("input_uri") for r in kept_rows)
    return Narrowing(offered, tuple(sorted(kept)), "phrase", ask)
