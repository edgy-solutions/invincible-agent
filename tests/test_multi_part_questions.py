"""The multi-part question set: each row's expected actions, checked against what the engines and the
output rows declare. No model is called.

Run: uv run pytest tests/test_multi_part_questions.py -q
"""
from __future__ import annotations

import inspect
from collections import Counter
from pathlib import Path
from typing import Literal, Union, get_args, get_origin, get_type_hints

import pytest
import yaml

from agent_fleet.cost_agent import main as cost
from agent_fleet.cost_agent import measures as cost_measures
from agent_fleet.finance_agent import main as finance
from agent_fleet.finance_agent import measures as finance_measures
from agent_fleet.planning_agent import main as planning
from agent_fleet.planning_agent import measures as planning_measures
from agent_fleet.planning_agent.seed import build_seed
from agent_fleet.safety_agent import main as safety
from agent_fleet.safety_agent import measures as safety_measures

ROOT = Path(__file__).resolve().parents[1]
SETS = ROOT / "tests/eval/question_sets"
ROWS = yaml.safe_load((SETS / "multi_part.yaml").read_text(encoding="utf-8"))
OFFERS = set((ROOT / "tests/policy/goldens/reducer_offers.txt").read_text(encoding="utf-8").splitlines())
SHAPES = {"two_asks", "condition", "why", "across_periods"}
#: A slot that holds how many rows to show. Its words ("three") are not its value (3).
COUNT_SLOTS = {"top_n"}


def _engine_actions() -> tuple[dict, dict]:
    """Every action an engine's own table lists: its function, and the subjects it is asked of."""
    fns, subjects = {}, {}
    tables = [
        (finance_measures, [(v["verb"], v["fn"], (v["input_uri"], *v.get("also_askable_of", ()))) for v in finance.VERBS]),
        (planning_measures, [(v["verb"], v["fn"], (v["input_uri"], *v.get("also_askable_of", ()))) for v in planning.VERBS]),
        (safety_measures, [(v["verb"], v["fn"], (v["input_uri"], *v.get("also_askable_of", ()))) for v in safety.VERBS]),
        (cost_measures, [(v["verb"], v["fn"], (cost_measures.INPUT_URI[v["fn"]], *v.get("also_askable_of", ())))
                         for v in cost.CATALOGUE]),
    ]
    for measures, entries in tables:
        for verb, fn, asked_of in entries:
            fns[verb] = getattr(measures, fn)
            subjects.setdefault(verb, set()).update(asked_of)
    return fns, subjects


FNS, SUBJECTS = _engine_actions()
#: The parts and dataset actions have no such table. Their subjects are the ones the baseline routes.
BASELINE: dict[str, set[str]] = {}
for _row in yaml.safe_load((SETS / "baseline-563.yaml").read_text(encoding="utf-8")):
    BASELINE.setdefault(_row["expect"].get("verb_iri"), set()).add(_row["expect"].get("subject_uri"))

#: The slots whose value is an id the question gives by name, and the id the sample data has for each name.
ID_OF_NAME = {"capability_id": {c.name: c.capability_id for c in build_seed().capabilities}}

each_row = pytest.mark.parametrize("row", ROWS, ids=lambda r: r["id"])


def _controls(verb: str) -> set[str]:
    """The `group_by` / `filter` controls a built-in's shipped row opts in to."""
    if verb not in FNS:
        return set()
    path = ROOT / "policy" / "measure_verbs" / f"{FNS[verb].__name__}.yaml"
    if not path.exists():
        return set()
    row = yaml.safe_load(path.read_text(encoding="utf-8"))
    return set(row.get("inputs", {}).get("params", {}))


def _takes(verb: str) -> set[str]:
    return set(inspect.signature(FNS[verb]).parameters) - {"state"} if verb in FNS else set()


def _needs(verb: str) -> set[str]:
    """The parameters the action can't run without."""
    params = inspect.signature(FNS[verb]).parameters.values() if verb in FNS else ()
    return {p.name for p in params if p.default is p.empty} - {"state"}


def _seconds(row) -> list[dict]:
    return [a["then_reads"] for a in row["expect"]["asks"] if "then_reads" in a]


def _calls(row) -> list[dict]:
    """The expected actions, and the second calls code makes after them."""
    return row["expect"]["actions"] + _seconds(row)


def _from_the_first_ask(value) -> bool:
    return isinstance(value, str) and value.endswith(("the first ask kept", "the first ask found"))


def _choices(hint) -> tuple:
    """The values of a Literal, alone or inside an Optional."""
    if get_origin(hint) is Literal:
        return get_args(hint)
    if get_origin(hint) is Union:
        return tuple(v for arg in get_args(hint) for v in _choices(arg))
    return ()


def test_the_set_is_the_fifteen_rows():
    assert [r["id"] for r in ROWS] == [f"mp-F{n}" for n in range(1, 6)] + [
        "mp-C1", "mp-C2", "mp-P1", "mp-P2", "mp-P3", "mp-S1", "mp-S2", "mp-N1", "mp-N2", "mp-D1"]


def test_every_shape_is_asked_more_than_once():
    shapes = Counter(r["shape"] for r in ROWS)
    assert set(shapes) == SHAPES and min(shapes.values()) > 1


@each_row
def test_every_expected_action_is_one_the_engine_has_for_the_subject(row):
    assert row["expect"]["actions"]
    for call in _calls(row):
        subject = call.get("subject_uri", row["expect"]["subject_uri"])
        verb = call["verb_iri"]
        assert subject in (SUBJECTS[verb] if verb in SUBJECTS else BASELINE[verb])


@each_row
def test_every_expected_slot_is_one_the_action_takes(row):
    for call in _calls(row):
        takes = _takes(call["verb_iri"])
        assert set(call["slots"]) <= takes | _controls(call["verb_iri"])
        assert _needs(call["verb_iri"]) <= set(call["slots"]), "a required parameter is not given"
        assert "window" not in call["slots"], "a period stays in the question's own words"
        if "window" in call:
            assert "window" in takes
            assert call["window"].removeprefix("the ") in row["question"]


@each_row
def test_every_expected_slot_value_is_one_the_engine_offers_or_the_question_says(row):
    for call in _calls(row):
        hints = get_type_hints(FNS[call["verb_iri"]]) if call["verb_iri"] in FNS else {}
        for slot, value in call["slots"].items():
            if choices := _choices(hints.get(slot)):
                assert value in choices
            elif slot in COUNT_SLOTS | _controls(call["verb_iri"]):
                continue
            elif _from_the_first_ask(value):
                assert call in _seconds(row)
            elif slot in ID_OF_NAME:
                # The question says the name, and the call's subject is that name.
                assert (call.get("subject"), value) in ID_OF_NAME[slot].items()
            else:
                assert str(value) in row["question"]


@each_row
def test_an_expected_subject_is_in_the_questions_own_words(row):
    for call in _calls(row):
        if subject := call.get("subject"):
            assert subject in row["question"] or (_from_the_first_ask(subject) and call in _seconds(row))
        elif not call["slots"]:
            # Only the portfolio has no name to give: there is one.
            assert row["expect"]["subject_uri"].endswith("#Portfolio")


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
    """A control an engine takes as its own parameter (the funding gap's `group_by`) needs no dataset."""
    controls = any(set(call["slots"]) & _controls(call["verb_iri"]) - _takes(call["verb_iri"])
                   for call in _calls(row))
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
