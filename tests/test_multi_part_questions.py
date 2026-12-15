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

from agent_fleet.finance_agent import main as engine
from agent_fleet.finance_agent import measures

ROOT = Path(__file__).resolve().parents[1]
ROWS = yaml.safe_load((ROOT / "tests/eval/question_sets/multi_part.yaml").read_text(encoding="utf-8"))
VERBS = {v["verb"]: v for v in engine.VERBS}
OFFERS = set((ROOT / "tests/policy/goldens/reducer_offers.txt").read_text(encoding="utf-8").splitlines())

each_row = pytest.mark.parametrize("row", ROWS, ids=lambda r: r["id"])


def _controls(fn: str) -> set[str]:
    """The `group_by` / `filter` controls a built-in's shipped row opts in to."""
    path = ROOT / "policy" / "measure_verbs" / f"{fn}.yaml"
    if not path.exists():
        return set()
    row = yaml.safe_load(path.read_text(encoding="utf-8"))
    return set(row.get("inputs", {}).get("params", {}))


def test_the_set_is_f1_to_f5():
    assert [r["id"] for r in ROWS] == [f"mp-F{n}" for n in range(1, 6)]


@each_row
def test_every_expected_action_is_one_the_engine_has_for_the_subject(row):
    subject = row["expect"]["subject_uri"]
    assert row["expect"]["actions"]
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
            assert call["window"].removeprefix("the ") in row["question"]


@each_row
def test_every_expected_slot_value_is_one_the_engine_offers(row):
    for call in _calls(row):
        hints = get_type_hints(getattr(measures, VERBS[call["verb_iri"]]["fn"]))
        for slot, value in call["slots"].items():
            if get_origin(hints.get(slot)) is Literal:
                assert value in get_args(hints[slot])
        assert call["slots"]["program_id"] in row["question"]


@each_row
def test_every_ask_is_answered_from_an_expected_action(row):
    expect = row["expect"]
    assert len(expect["asks"]) > 1
    assert {a["verb_iri"] for a in expect["actions"]} == {a["from"] for a in expect["asks"]}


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
def test_a_row_that_groups_or_filters_says_it_needs_a_dataset(row):
    controls = any({"group_by", "filter"} & set(call["slots"]) for call in _calls(row))
    assert bool(row.get("needs_dataset")) is controls


@each_row
def test_a_row_that_cannot_run_says_why(row):
    assert row["runnable"] is not bool(row.get("not_runnable_because"))


# The architect's ruling of 14 Dec, resolving a conflict with baseline-563: a plural child named
# through a program is asked of the child class, as the owner-reviewed baseline has it. The ruling
# names F2 and F5 only, so nothing else is pinned here. Each pin names the baseline row of the same
# shape that the ruling followed, so the pin fails if that row stops saying so.
FIN = "http://invincible-agent/fin#"
RULED_SUBJECTS = {
    "mp-F2": (FIN + "FundingLine", "t2-finFundingStatus-fin-FundingLine-1-fx"),
    "mp-F5": (FIN + "ControlAccount", "t4-finVarianceDrivers-fin-ControlAccount-2-fx"),
}


@pytest.mark.parametrize("row_id", sorted(RULED_SUBJECTS))
def test_a_ruled_subject_is_the_child_class_the_baseline_expects(row_id):
    subject, witness = RULED_SUBJECTS[row_id]
    baseline = yaml.safe_load(
        (ROOT / "tests/eval/question_sets/baseline-563.yaml").read_text(encoding="utf-8"))
    witnessed = [r["expect"]["subject_uri"] for r in baseline if r["id"] == witness]
    assert witnessed == [subject], f"{witness} no longer expects {subject}"
    assert {r["id"]: r for r in ROWS}[row_id]["expect"]["subject_uri"] == subject
