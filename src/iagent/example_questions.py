"""Example questions: typed text a person can try, declared per engine in
`agent_fleet/<engine>/examples.yaml` and baked into the image.

Architect ruling: "Build the example-questions form and route, with finance first. Each example
declares the action it should reach, is filtered by the person's grants, and needs no model call."

A file is exactly two top-level keys, `cells` (the engine's DOMAINS: a non-empty list of non-empty
strings) and `examples` (entries of exactly `question` and `verb`). There is no `bindings` key: a
question shown to a person carries no asset or instance. `question` is one non-empty line of at
most 200 characters, unique within the file (case-folded, whitespace-collapsed); `verb` matches
`^mesh:[A-Za-z][A-Za-z0-9]*$`.

A file that fails any rule contributes nothing and is named in `invalid` (the whole file, so a
half-served file cannot hide the fault). The same verb in two engines' files leaves both out and
names both. `composed` is True when at least one file was read, even if refused; False when none
was found or the package directory could not be listed. Never raises.

This module imports only the standard library, `yaml` and the `agent_fleet` package `__init__`
(for its path): nothing that reaches a model, an engine, the network or `baml_client`.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

import agent_fleet

logger = logging.getLogger(__name__)

_TOP_KEYS = frozenset({"cells", "examples"})
_ENTRY_KEYS = frozenset({"question", "verb"})
_VERB = re.compile(r"^mesh:[A-Za-z][A-Za-z0-9]*$")
_MAX_QUESTION = 200
_CACHE: dict = {}


def _log_unreadable(source: str, exc: BaseException) -> None:
    """The served reason is short; the log carries the cause's type and text."""
    logger.error("%s could not be read: %s: %s", source, type(exc).__name__, exc, exc_info=exc)


def _package_dir() -> Path:
    return Path(agent_fleet.__file__).resolve().parent


@dataclass(frozen=True)
class ExampleQuestions:
    composed: bool
    examples: list = field(default_factory=list)
    invalid: list = field(default_factory=list)


class _Refused(Exception):
    """A rule of the form failed; the text is the served reason."""


def _norm(q: str) -> str:
    return " ".join(q.casefold().split())


def _parse(text: str) -> tuple[list, list]:
    data = yaml.safe_load(text)
    if not isinstance(data, dict):
        raise _Refused("not a mapping")
    extra = sorted(str(k) for k in set(data) - _TOP_KEYS)
    if extra:
        raise _Refused(f"unknown key: {extra[0]}")
    missing = sorted(_TOP_KEYS - set(data))
    if missing:
        raise _Refused(f"missing key: {missing[0]}")
    cells = data["cells"]
    if (not isinstance(cells, list) or not cells
            or not all(isinstance(c, str) and c.strip() for c in cells)):
        raise _Refused("cells must be a non-empty list of non-empty strings")
    entries = data["examples"]
    if not isinstance(entries, list):
        raise _Refused("examples must be a list")
    out, seen = [], set()
    for i, e in enumerate(entries, 1):
        if not isinstance(e, dict):
            raise _Refused(f"example {i} is not a mapping")
        extra = sorted(str(k) for k in set(e) - _ENTRY_KEYS)
        if extra:
            raise _Refused(f"example {i}: unknown key: {extra[0]}")
        missing = sorted(_ENTRY_KEYS - set(e))
        if missing:
            raise _Refused(f"example {i}: missing key: {missing[0]}")
        q, verb = e["question"], e["verb"]
        if not isinstance(q, str) or not q.strip():
            raise _Refused(f"example {i}: question is empty")
        if len(q) > _MAX_QUESTION:
            raise _Refused(f"example {i}: question is over {_MAX_QUESTION} characters")
        if "\n" in q or "\r" in q:
            raise _Refused(f"example {i}: question is not a single line")
        if not isinstance(verb, str) or not _VERB.match(verb):
            raise _Refused(f"example {i}: verb is not of the form mesh:<name>")
        key = _norm(q)
        if key in seen:
            raise _Refused(f"example {i}: question repeats an earlier one")
        seen.add(key)
        out.append({"question": q, "verb": verb})
    return out, [c for c in cells]


def _files() -> list[Path] | None:
    try:
        return sorted(_package_dir().glob("*/examples.yaml"))
    except Exception as exc:
        _log_unreadable("the agent_fleet package directory", exc)
        return None


def _cache_key(files: list[Path]) -> tuple:
    key = []
    for f in files:
        try:
            st = f.stat()
            key.append((str(f), st.st_mtime_ns, st.st_size))
        except OSError:
            key.append((str(f), None, None))
    return tuple(key)


def load() -> ExampleQuestions:
    """The example questions of every valid `examples.yaml`, sorted by (engine, file order), the
    refused files, and whether anything was read. Never raises."""
    try:
        files = _files()
        if files is None:
            return ExampleQuestions(False)
        key = _cache_key(files)
        if key in _CACHE:
            return _CACHE[key]
        invalid: list = []
        per_file: dict[str, list] = {}
        for f in files:
            engine = f.parent.name
            source = f"{engine}/examples.yaml"
            try:
                entries, cells = _parse(f.read_text(encoding="utf-8"))
            except _Refused as exc:
                logger.error("%s is refused: %s", source, exc)
                invalid.append({"source": source, "reason": str(exc)})
                continue
            except Exception as exc:
                _log_unreadable(source, exc)
                invalid.append({"source": source, "reason": f"unreadable: {type(exc).__name__}"})
                continue
            per_file[engine] = [{"question": e["question"], "verb": e["verb"], "engine": engine,
                                 "cells": list(cells)} for e in entries]
        by_verb: dict[str, set] = {}
        for engine, rows in per_file.items():
            for r in rows:
                by_verb.setdefault(r["verb"], set()).add(engine)
        clash = {v: sorted(es) for v, es in by_verb.items() if len(es) > 1}
        for verb, engines in sorted(clash.items()):
            for engine in engines:
                other = next(o for o in engines if o != engine)
                invalid.append({"source": f"{engine}/examples.yaml", "reason": (
                    f"ambiguous: {other}/examples.yaml declares the same verb ({verb})")})
        examples = [r for engine in sorted(per_file) for r in per_file[engine]
                    if r["verb"] not in clash]
        invalid.sort(key=lambda i: i["source"])
        result = ExampleQuestions(bool(files), examples, invalid)
        _CACHE[key] = result
        return result
    except Exception as exc:  # never raises
        _log_unreadable("example questions", exc)
        return ExampleQuestions(False, [], [{"source": "example_questions",
                                             "reason": f"unreadable: {type(exc).__name__}"}])


def clear_cache() -> None:
    _CACHE.clear()
