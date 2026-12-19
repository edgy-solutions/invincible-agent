"""No two values of one argument share a phrase (step 5a, ruling 3 of 2026-12-17).

A phrasing sits under the value it decides. Two values of one argument claiming one phrase is the
confusion again, so the seal reads the phrases off the REGISTRATION (`_registration_calls`), where
they ride on each enum slot as `value_phrases`, and fails on any phrase under two values.

Run: uv run --no-sync python -I -m pytest -c pyproject.toml --rootdir=. -p no:cacheprovider tests/routing/test_no_two_values_of_one_argument_share_a_phrase.py
"""
from __future__ import annotations

import copy
from pathlib import Path

import pytest

from agent_fleet.finance_agent import main as engine
from tests.finance.test_every_flow_function_has_a_sample import CALENDAR  # noqa: F401

SAMPLE = Path(__file__).resolve().parents[2] / "policy" / "overlays" / "sample" / "measure_verbs"


@pytest.fixture
def calls(monkeypatch):
    monkeypatch.setenv("MEASURE_VERB_OVERLAY_DIRS", str(SAMPLE))
    monkeypatch.setenv("FIN_CALENDAR_OVERLAY_DIRS", str(CALENDAR))
    monkeypatch.setattr(engine, "DECLARED", engine._load_declared())
    return engine._registration_calls()


def phrase_of(text: str) -> str:
    return " ".join(text.lower().split())


def shared(calls) -> list[tuple[str, str, list[str]]]:
    """`(verb, argument, [values])` for each phrase that sits under two values of one argument."""
    out = []
    for call in calls:
        for slot in call["slots"]:
            seen: dict[str, list[str]] = {}
            for value, phrases in (slot.get("value_phrases") or {}).items():
                for p in phrases:
                    seen.setdefault(phrase_of(p), []).append(value)
            out += [(call["verb"], f"{slot['name']}: {p!r}", vs) for p, vs in seen.items() if len(set(vs)) > 1]
    return out


def test_no_phrase_sits_under_two_values_of_one_argument(calls):
    assert shared(calls) == []


def test_the_phrases_are_declared_at_all(calls):                                              # CONTROL: an empty dict passes the seal above
    slots = [s for c in calls for s in c["slots"] if s.get("value_phrases")]
    assert {s["name"] for s in slots} == {"figures", "aspect"}
    assert all(any(ps for ps in s["value_phrases"].values()) for s in slots)


def test_a_doctored_copy_with_one_duplicated_phrase_is_caught(calls):
    doctored = copy.deepcopy(calls)
    (aspect,) = [s for c in doctored for s in c["slots"] if s["name"] == "aspect" and s.get("value_phrases")]
    phrases = aspect["value_phrases"]
    phrases["who"].append(phrases["where"][0].upper())                                       # the same words, in another case
    hits = shared(doctored)
    assert len(hits) == 1 and set(hits[0][2]) == {"where", "who"}
