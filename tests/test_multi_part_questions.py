"""The multi-part question set: each row's expected actions, checked against what the engine and the
output rows declare. No model is called.

Run: uv run pytest tests/test_multi_part_questions.py -q
"""
from __future__ import annotations

import inspect
from pathlib import Path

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


@each_row
def test_every_expected_slot_is_one_the_action_takes(row):
    for action in row["expect"]["actions"]:
        fn = VERBS[action["verb_iri"]]["fn"]
        takes = set(inspect.signature(getattr(measures, fn)).parameters) - {"state"}
        assert set(action["slots"]) <= takes | _controls(fn)
        assert "window" not in action["slots"], "a period stays in the question's own words"
        if "window" in action:
            assert "window" in takes
            assert action["window"].removeprefix("the ") in row["question"]


@each_row
def test_every_ask_names_an_expected_action_or_is_not_offered(row):
    expect = row["expect"]
    actions = {a["verb_iri"] for a in expect["actions"]}
    assert len(expect["asks"]) > 1
    named = {a["from"] for a in expect["asks"]}
    assert actions == named - {None}, "each action answers an ask, and each ask's action is expected"
    assert sum(a["from"] is None for a in expect["asks"]) == len(expect["not_offered"])


@each_row
def test_every_named_combination_is_one_the_output_row_allows(row):
    for ask in row["expect"]["asks"]:
        if r := ask.get("reduces"):
            assert f"{r['output']} | {r['measure']} | {r['by']} | offered" in OFFERS
        if r := ask.get("rolls_up"):
            out = yaml.safe_load((ROOT / "policy/outputs" / f"{r['output']}.yaml").read_text(encoding="utf-8"))
            components = out["measures"][r["measure"]]["rolls_up"]["components"].values()
            assert all(r["over"] in out["measures"][c]["additive_over"] for c in components)


def test_the_accounts_combined_index_is_still_not_offered():
    """F5's second ask expects a refusal in words. If this fails, the index can now be combined over
    accounts and the row should expect the figure."""
    out = yaml.safe_load((ROOT / "policy/outputs/PerformanceIndexSeries.yaml").read_text(encoding="utf-8"))
    assert out["measures"]["cpi"]["rolls_up"]["components"] == {"bcwp": "bcwp", "acwp": "acwp"}
    assert out["measures"]["bcwp"]["additive_over"] == out["measures"]["acwp"]["additive_over"] == ["period"]


@each_row
def test_a_row_that_cannot_run_says_why(row):
    assert row["runnable"] is not bool(row.get("not_runnable_because"))
