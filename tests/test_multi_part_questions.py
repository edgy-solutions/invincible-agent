"""The multi-part question set: each row's expected actions, checked against what the engine and the
output rows declare. No model is called.

Run: uv run pytest tests/test_multi_part_questions.py -q
"""
from __future__ import annotations

import inspect
from pathlib import Path
from typing import Literal, get_args, get_origin, get_type_hints

import pytest
import yaml

from agent_fleet.finance_agent import lookups
from agent_fleet.finance_agent import main as engine
from agent_fleet.finance_agent import measures
from agent_fleet.finance_agent.period_phrases import normalise

ROOT = Path(__file__).resolve().parents[1]
ROWS = yaml.safe_load((ROOT / "tests/eval/question_sets/multi_part.yaml").read_text(encoding="utf-8"))
VERBS = {v["verb"]: v for v in engine.VERBS}
OFFERS = set((ROOT / "tests/policy/goldens/reducer_offers.txt").read_text(encoding="utf-8").splitlines())
BY_ID = {r["id"]: r for r in ROWS}
#: The kinds of question the architect's calibration order of 2026-12-15 names, one row at least for each.
KINDS = {"compare_periods", "members_grouped", "range_phrase", "follow_up", "remainder", "structure",
         "fiscal_calendar", "missing_period"}
MARKS = {"today", "partly", "not yet"}
#: What a window may say and be read: a listed phrase, or a period, quarter, half or year of the sample calendar.
PHRASES = set(yaml.safe_load((ROOT / "policy/fin_period_phrases.yaml").read_text(encoding="utf-8"))["phrases"])
CALENDAR = yaml.safe_load(
    (ROOT / "policy/overlays/sample/fin_calendar/us_federal_fy26.yaml").read_text(encoding="utf-8"))["periods"]
READ = PHRASES | {normalise(p[k]) for p in CALENDAR for k in ("label", "quarter", "half", "fiscal_year")}

each_row = pytest.mark.parametrize("row", ROWS, ids=lambda r: r["id"])


def _controls(fn: str) -> set[str]:
    """The `group_by` / `filter` controls a built-in's shipped row opts in to."""
    path = ROOT / "policy" / "measure_verbs" / f"{fn}.yaml"
    if not path.exists():
        return set()
    row = yaml.safe_load(path.read_text(encoding="utf-8"))
    return set(row.get("inputs", {}).get("params", {}))


def test_the_set_is_f1_to_f5_then_the_calibration_rows():
    calibration = [r for r in ROWS if r["kind"] == "calibration"]
    assert [r["id"] for r in ROWS if r["kind"] == "multi_part"] == [f"mp-F{n}" for n in range(1, 6)]
    assert [r["id"] for r in calibration] == [f"mp-C{n}" for n in range(1, len(calibration) + 1)]
    assert [r["id"] for r in ROWS] == [f"mp-F{n}" for n in range(1, 6)] + [r["id"] for r in calibration]


def test_every_kind_the_calibration_names_has_a_row():
    assert {r["calibrates"] for r in ROWS if r["kind"] == "calibration"} == KINDS


@each_row
def test_a_calibration_row_is_marked_and_a_mark_short_of_today_says_why(row):
    if row["kind"] == "multi_part":
        assert not {"calibrates", "answerable", "gaps", "follows"} & set(row)
        return
    assert row["calibrates"] in KINDS and row["answerable"] in MARKS
    assert (row["answerable"] == "today") is (not row["gaps"])
    assert all(isinstance(g, str) and g.strip() for g in row["gaps"])


def _words(row) -> str:
    """The question, and the question of the row it follows: a follow-up leaves the program and
    the period in the first."""
    return " ".join([row["question"], *([BY_ID[row["follows"]]["question"]] if "follows" in row else [])])


@each_row
def test_every_expected_action_is_one_the_engine_has_for_the_subject(row):
    subject = row["expect"]["subject_uri"]
    # Only a calibration row no verb answers, or one answered by the answer it follows, has none.
    assert row["expect"]["actions"] or (row.get("answerable") == "not yet")
    for action in row["expect"]["actions"]:
        verb = VERBS[action["verb_iri"]]
        assert subject in (verb["input_uri"], *verb.get("also_askable_of", ()))


def _calls(row) -> list[dict]:
    """The expected actions, and the second calls code makes after them."""
    expect = row["expect"]
    return expect["actions"] + [a["then_reads"] for a in expect["asks"] if "then_reads" in a]


@each_row
def test_every_expected_slot_is_one_the_action_takes(row):
    for call in _calls(row):
        fn = VERBS[call["verb_iri"]]["fn"]
        takes = set(inspect.signature(getattr(measures, fn)).parameters) - {"state"}
        assert set(call["slots"]) <= takes | _controls(fn)
        assert "window" not in call["slots"], "a period stays in the question's own words"
        if "window" in call:
            assert "window" in takes
            assert call["window"].removeprefix("the ") in _words(row)


@each_row
def test_every_expected_slot_value_is_one_the_engine_offers(row):
    for call in _calls(row):
        hints = get_type_hints(getattr(measures, VERBS[call["verb_iri"]]["fn"]))
        for slot, value in call["slots"].items():
            if get_origin(hints.get(slot)) is Literal:
                assert value in get_args(hints[slot])
        assert call["slots"]["program_id"] in _words(row)


@each_row
def test_every_ask_is_answered_from_an_expected_action(row):
    expect = row["expect"]
    # A multi-part row asks more than one thing; a calibration row may ask one.
    assert len(expect["asks"]) > (1 if row["kind"] == "multi_part" else 0)
    # With no action, no ask has one to come from; with actions, every ask names one.
    assert all(("from" in a) is bool(expect["actions"]) for a in expect["asks"])
    assert {a["verb_iri"] for a in expect["actions"]} == {a["from"] for a in expect["asks"] if "from" in a}


@each_row
def test_a_second_read_differs_from_the_first_and_says_why(row):
    for ask in row["expect"]["asks"]:
        if second := ask.get("then_reads"):
            call = {k: v for k, v in second.items() if k != "why"}
            assert second["why"] and call not in row["expect"]["actions"]


@each_row
def test_every_named_combination_is_one_the_output_row_allows(row):
    for ask in row["expect"]["asks"]:
        if r := ask.get("reduces"):
            assert f"{r['output']} | {r['measure']} | {r['by']} | offered" in OFFERS
        if r := ask.get("rolls_up"):
            out = yaml.safe_load((ROOT / "policy/outputs" / f"{r['output']}.yaml").read_text(encoding="utf-8"))
            components = out["measures"][r["measure"]]["rolls_up"]["components"].values()
            assert all(r["over"] in out["measures"][c]["additive_over"] for c in components)


@each_row
def test_a_row_that_groups_filters_or_looks_up_says_it_needs_a_dataset(row):
    controls = any({"group_by", "filter"} & set(call["slots"]) for call in _calls(row))
    # The lookups read the deployment's dataset and never the seed (`measures` raises without one).
    looks_up = any(VERBS[call["verb_iri"]]["fn"] in lookups.LOOKUP_FNS for call in _calls(row))
    assert bool(row.get("needs_dataset")) is (controls or looks_up)


@each_row
def test_a_row_that_cannot_run_says_why(row):
    assert row["runnable"] is not bool(row.get("not_runnable_because"))



@each_row
def test_a_follow_up_follows_an_earlier_row_and_changes_one_thing(row):
    if "follows" not in row:
        assert row.get("calibrates") != "follow_up"
        return
    ids = [r["id"] for r in ROWS]
    assert ids.index(row["follows"]) < ids.index(row["id"])
    if row["calibrates"] != "follow_up":
        return
    (base,), (now,) = BY_ID[row["follows"]]["expect"]["actions"], row["expect"]["actions"]
    assert base["verb_iri"] == now["verb_iri"]
    was = {**base["slots"], "window": base.get("window")}
    is_ = {**now["slots"], "window": now.get("window")}
    assert len({k for k in was.keys() | is_.keys() if was.get(k) != is_.get(k)}) == 1


@each_row
def test_a_question_that_must_ask_for_its_period_names_no_period(row):
    if row["expect"].get("clarify") is None:
        return
    assert row["expect"]["clarify"] == "window" and row["answerable"] != "today"
    for call in row["expect"]["actions"]:
        param = inspect.signature(getattr(measures, VERBS[call["verb_iri"]]["fn"])).parameters["window"]
        # The period is optional to the engine, so leaving it out is answered, not refused.
        assert param.default is None and "window" not in call


@each_row
def test_a_row_marked_answerable_expects_only_a_window_the_engine_reads(row):
    # The engine lower-cases and collapses spaces, nothing more: "the last 12 months" is refused.
    if row.get("answerable") in (None, "not yet"):
        return
    for call in _calls(row):
        if "window" in call:
            assert normalise(call["window"]) in READ, call["window"]
