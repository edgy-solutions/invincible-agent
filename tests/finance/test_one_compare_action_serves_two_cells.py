"""One compare action serves two cells (step 5a, ruled 2026-12-17).

The two retired verbs are cells of one action: `figures` x `aspect`. The overlay rows carry the cell
(`figures` and `aspect`) in place of `verb`; the engine registers ONE action and serves it by finding
the row for the asked cell, answering AS THAT ROW. Nothing here reads a model, a network or a cluster.

The retired verb names are never typed here (nor anywhere in the engine): they are read from the
fold map, the one data file that names them.

Run: uv run --no-sync python -I -m pytest -c pyproject.toml --rootdir=. -p no:cacheprovider tests/finance/test_one_compare_action_serves_two_cells.py
"""
from __future__ import annotations

import dataclasses
import datetime
import logging
from pathlib import Path
from typing import get_args

import pytest
import yaml

pl = pytest.importorskip("polars")

from fastapi.testclient import TestClient  # noqa: E402

from agent_fleet.finance_agent import main as engine  # noqa: E402
from agent_fleet.finance_agent import measure_verbs, measures, slots as slots_mod  # noqa: E402
from tests.finance.test_every_flow_function_has_a_sample import (  # noqa: E402
    ALLOWED, BOREAL, CALENDAR, URN_EV, URN_VER, Gate, versions_frame,
)
from tests.finance.test_fin_inputs_resolver import _clean_env, token  # noqa: E402,F401
from tests.finance.test_variance_decomposition_eac_row import frame as eac_frame  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
SAMPLE = REPO / "policy" / "overlays" / "sample" / "measure_verbs"
FOLDS = REPO / "policy" / "overlays" / "measure_verb_folds.yaml"
MERIDIAN = "NP-MERIDIAN"
EAC_ROW, VERSIONS_ROW = "fin_flow_eac_variance", "fin_flow_version_difference"
FIGURES, ASPECTS = list(get_args(measures.Figures)), list(get_args(measures.Aspect))
#: cell -> (measure_id, program, params the cell's row asks for)
CELLS = {("at_completion", "where"): (EAC_ROW, MERIDIAN, {}),
         ("versions", "where"): (VERSIONS_ROW, BOREAL, {"version_a": "EAC-GOV", "version_b": "PMB"})}
FOLD_FILE = yaml.safe_load(FOLDS.read_text(encoding="utf-8"))
OLD_VERBS = sorted(FOLD_FILE["folds"])


# -- the world: the shipped sample rows, a double holding one grant -------------------------------

@pytest.fixture
def world(monkeypatch):
    monkeypatch.delenv("DATASET_CONTRACT_DIR", raising=False)
    monkeypatch.setenv("MEASURE_VERB_OVERLAY_DIRS", str(SAMPLE))
    monkeypatch.setenv("FIN_CALENDAR_OVERLAY_DIRS", str(CALENDAR))
    rows = engine._load_declared()
    monkeypatch.setattr(engine, "DECLARED", rows)
    gate = Gate({URN_EV: eac_frame(), URN_VER: versions_frame()})
    monkeypatch.setattr(engine.asset_inputs, "_load_client", gate.load)
    monkeypatch.setattr(engine, "can_view_program", lambda program, caller_id, **kw: program in {MERIDIAN, BOREAL})
    monkeypatch.setattr(engine, "_held_domains", lambda caller: frozenset({"PROGRAM_FINANCE"}))
    monkeypatch.setenv("CENTRAL_GATEWAY_URL", "http://gateway.test")
    return gate


@pytest.fixture
def post(world):
    with TestClient(engine.app) as c:
        def call(fn, program=MERIDIAN, **params):
            r = c.post(f"/measure/{fn}", json={"params": {"program_id": program, **params}, "user_email": ALLOWED},
                       headers={"Authorization": f"Bearer {token(ALLOWED)}"})
            return r.status_code, r.json()
        yield call


def compare_calls():
    return [c for c in engine._registration_calls() if c["verb"] == engine.COMPARE_VERB]


def names_an_old_verb(call) -> bool:
    return str(call["verb"]).split(":")[-1] in OLD_VERBS or str(call["fn"]) in OLD_VERBS


# -- registration ---------------------------------------------------------------------------------

def test_one_compare_call_and_no_call_names_a_retired_verb(world):
    calls = engine._registration_calls()
    assert len(compare_calls()) == 1
    assert not [c for c in calls if names_an_old_verb(c)]
    # CONTROL: the predicate fires on a call that does name one, and the fold map names two.
    assert names_an_old_verb({"verb": "mesh:" + OLD_VERBS[0], "fn": "x"}) and len(OLD_VERBS) == 2


def test_the_cell_rows_register_nothing_of_their_own(world):
    cells = {r.measure_id for r in engine.DECLARED.values() if r.is_cell}
    assert cells == {EAC_ROW, VERSIONS_ROW}
    fns = {c["fn"] for c in engine._registration_calls()}
    assert not (cells & fns)
    assert {r.measure_id for r in engine.DECLARED.values() if not r.is_cell} <= fns          # CONTROL: others still register


def test_the_call_is_on_the_program_with_the_declared_output_class(world):
    (call,) = compare_calls()
    assert call["input_uri"] == engine._declared_input_uri()
    assert call["output_uri"] == measures.FIN + measure_verbs.DECLARED_OUTPUT_CLASS
    assert call["name"] == "engine_fin_finance" and call["fn"] == "fin_compare"
    assert call["domains"] == sorted({c for r in engine.DECLARED.values() if r.is_cell for c in r.cells})
    assert call["offered"] is True


def test_the_slot_enums_are_the_literals_and_the_defaults_are_declared(world):
    by = {s["name"]: s for s in compare_calls()[0]["slots"]}
    assert by["figures"]["values"] == FIGURES and by["aspect"]["values"] == ASPECTS
    assert by["figures"]["kind"] == "spoken-mandatory" and "default" not in by["figures"]
    assert by["aspect"]["kind"] == "spoken-optional" and by["aspect"]["default"] == "all"
    for n in ("version_a", "version_b"):
        assert by[n]["kind"] == "spoken-optional" and by[n]["required"] is False
    for n in ("figures", "aspect"):
        assert set(by[n]["value_labels"]) == set(by[n]["values"])                           # every value has its words
    assert by["figures"]["values"] != FIGURES[:-1]                                           # CONTROL: the comparison can fail


def test_the_phrases_ride_on_the_slot_under_the_value_they_decide(world):
    by = {s["name"]: s for s in compare_calls()[0]["slots"]}
    assert by["figures"]["value_phrases"] == slots_mod.VALUE_PHRASES["figures"]
    assert set(by["aspect"]["value_phrases"]) <= set(ASPECTS) and by["aspect"]["value_phrases"]


# -- serving: the answer is the cell row's own ------------------------------------------------------

@pytest.mark.parametrize("cell", sorted(CELLS))
def test_the_compare_answer_is_the_row_answer(post, cell):
    fn, program, params = CELLS[cell]
    s1, direct = post(fn, program, **params)
    s2, compared = post("fin_compare", program, figures=cell[0], aspect=cell[1], **params)
    assert (s1, s2) == (200, 200), (direct, compared)
    assert direct["rows"] and compared["rows"] == direct["rows"]
    assert compared["output_uri"] == direct["output_uri"] and compared["render"] == direct["render"]
    assert compared["measure"] == fn
    assert "compare_note" not in compared                                                    # aspect was given


def test_the_two_cells_answer_differently(post):                                             # CONTROL for the equality above
    a = post("fin_compare", MERIDIAN, figures="at_completion", aspect="where")[1]
    b = post("fin_compare", BOREAL, figures="versions", aspect="where", version_a="EAC-GOV", version_b="PMB")[1]
    assert a["rows"] != b["rows"]


def test_the_versions_cell_asks_for_its_versions_at_serve_time(post):
    status, body = post("fin_compare", BOREAL, figures="versions", aspect="where")
    assert status == 422 and set(body["detail"]["needs_slots"]) == {"version_a", "version_b"}


SERVED_FIGURES = [f for f in FIGURES if any(f == c[0] for c in CELLS)]


def test_a_missing_figures_asks_offering_only_the_served_figures(post):
    """Ruled 2026-12-19 (Q4): the one compare card asks which figures, offering only served cells."""
    assert SERVED_FIGURES and SERVED_FIGURES != FIGURES                                       # CONTROL: some are not served
    status, body = post("fin_compare", MERIDIAN)
    d = body["detail"]
    assert status == 422 and d["needs_slots"] == ["figures"]
    assert d["question"] == "which figures — " + ", ".join(SERVED_FIGURES) + "?"
    assert d["slots"][0]["values"] == SERVED_FIGURES
    assert set(d["slots"][0]["value_labels"]) == set(SERVED_FIGURES)
    assert set(d["slots"][0].get("value_phrases", {})) <= set(SERVED_FIGURES)


def test_a_missing_aspect_that_is_not_served_is_asked_with_the_served_aspects(post):
    for cell in sorted(CELLS):
        _fn, program, params = CELLS[cell]
        status, body = post("fin_compare", program, figures=cell[0], **params)
        d = body["detail"]
        assert status == 422 and d["needs_slots"] == ["aspect"], body
        assert d["question"] == "which aspect — where?" and d["slots"][0]["values"] == ["where"]
    assert post("fin_compare", MERIDIAN, figures="at_completion", aspect="where")[0] == 200   # CONTROL: given, it serves


def test_an_unserved_cell_is_asked_never_refused(post):
    status, body = post("fin_compare", MERIDIAN, figures="at_completion", aspect="who")
    assert status == 422 and body["detail"]["needs_slots"] == ["aspect"]
    assert body["detail"]["question"] == "which aspect — where?"
    status, body = post("fin_compare", MERIDIAN, figures="cost_to_date", aspect="where")
    assert status == 422 and body["detail"]["needs_slots"] == ["figures"]
    assert body["detail"]["question"] == "which figures — at_completion, versions?"
    status, body = post("fin_compare", MERIDIAN, figures="nonsense")
    assert status == 422 and body["detail"]["needs_slots"] == ["figures"]
    assert body["detail"]["question"] == "which figures — at_completion, versions?"


def test_a_served_all_is_answered_with_a_note_naming_the_other_aspects(post, monkeypatch):
    row = engine.DECLARED[EAC_ROW]
    both = {**engine.DECLARED, "fin_flow_eac_all": dataclasses.replace(row, measure_id="fin_flow_eac_all", aspect="all")}
    monkeypatch.setattr(engine, "DECLARED", both)
    status, env = post("fin_compare", MERIDIAN, figures="at_completion")
    assert status == 200 and env["measure"] == "fin_flow_eac_all"
    assert env["compare_note"] == "Also served for these figures, by aspect: where."
    status, env = post("fin_compare", MERIDIAN, figures="at_completion", aspect="all")       # CONTROL: asked, so no note
    assert status == 200 and "compare_note" not in env


def test_the_cell_check_is_the_cell_rows(post, monkeypatch):
    monkeypatch.setattr(engine, "_held_domains", lambda caller: frozenset({"SOMETHING_ELSE"}))
    status, body = post("fin_compare", MERIDIAN, figures="at_completion", aspect="where")
    assert status == 403 and body["detail"]["error"] == "measure_not_in_cell"
    assert body["detail"]["measure"] == EAC_ROW


# -- the loader -------------------------------------------------------------------------------------

def row_text(name=EAC_ROW):
    return (SAMPLE / f"{name}.yaml").read_text(encoding="utf-8")


def load(tmp_path, **files):
    d = tmp_path / "overlay"
    d.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (d / name).write_text(text, encoding="utf-8")
    return measure_verbs.load_measure_verbs(overlay_dirs=[d])


def test_a_cell_row_loads_and_carries_its_cell(tmp_path):
    (row,) = [r for r in load(tmp_path, **{"a.yaml": row_text()}) if r.measure_id == EAC_ROW]
    assert (row.figures, row.aspect, row.verb, row.is_cell) == ("at_completion", "where", "", True)


@pytest.mark.parametrize("edit, why", [
    (lambda t: t.replace("figures: at_completion\n", "figures: at_completion\nverb: someVerb\n"), "never both"),
    (lambda t: t.replace("aspect: where\n", ""), "without `aspect`"),
    (lambda t: t.replace("figures: at_completion\n", ""), "without `figures`"),
    (lambda t: t.replace("aspect: where", "aspect: nowhere"), "is not one of"),
    (lambda t: t.replace("figures: at_completion", "figures: nothing"), "is not one of"),
])
def test_a_malformed_pair_is_refused_at_load_naming_the_file(tmp_path, edit, why):
    with pytest.raises(measure_verbs.MeasureVerbError) as e:
        load(tmp_path, **{"bad_row.yaml": edit(row_text())})
    assert "bad_row.yaml" in str(e.value) and why in str(e.value)
    load(tmp_path / "ok", **{"good_row.yaml": row_text()})                                   # CONTROL: unedited, it loads


def test_two_rows_claiming_one_cell_are_refused_naming_both_files(tmp_path):
    other = row_text().replace(f"measure_id: {EAC_ROW}", "measure_id: fin_flow_eac_twin")
    with pytest.raises(measure_verbs.MeasureVerbError) as e:
        load(tmp_path, **{"first.yaml": row_text(), "second.yaml": other})
    assert "first.yaml" in str(e.value) and "second.yaml" in str(e.value) and "cell" in str(e.value)
    different = other.replace("aspect: where", "aspect: who")
    load(tmp_path / "ok", **{"first.yaml": row_text(), "second.yaml": different})             # CONTROL: another cell loads


# -- the one-release fold map -----------------------------------------------------------------------

def old_verb_row(figures):
    (verb,) = [v for v, cell in FOLD_FILE["folds"].items() if cell["figures"] == figures]
    text = row_text(EAC_ROW if figures == "at_completion" else VERSIONS_ROW)
    cell = FOLD_FILE["folds"][verb]
    return verb, text.replace(f"figures: {cell['figures']}\naspect: {cell['aspect']}\n", f"verb: {verb}\n")


@pytest.mark.parametrize("figures", ["at_completion", "versions"])
def test_a_retired_verb_loads_as_its_cell_with_one_warning(tmp_path, caplog, figures):
    verb, text = old_verb_row(figures)
    assert f"verb: {verb}" in text                                                           # the edit happened
    with caplog.at_level(logging.WARNING, logger=measure_verbs._log.name):
        rows = load(tmp_path, **{"old_row.yaml": text})
    (row,) = [r for r in rows if r.is_cell]
    assert (row.figures, row.aspect, row.verb) == (figures, "where", "")
    (rec,) = [r for r in caplog.records if r.levelno == logging.WARNING and "retired" in r.getMessage()]
    msg = rec.getMessage()
    assert "old_row.yaml" in msg and verb in msg and f"figures: {figures}" in msg and "aspect: where" in msg


def test_a_verb_that_is_not_folded_loads_unchanged_and_silent(tmp_path, caplog):
    text = row_text("fin_flow_cost_variance")
    with caplog.at_level(logging.WARNING, logger=measure_verbs._log.name):
        rows = load(tmp_path, **{"plain.yaml": text})
    (row,) = [r for r in rows if r.measure_id == "fin_flow_cost_variance"]
    assert row.verb and not row.is_cell and row.verb not in OLD_VERBS
    assert not [r for r in caplog.records if "retired" in r.getMessage()]


def fold_map_is_due(through: datetime.date, today: datetime.date) -> bool:
    return today > through


def test_the_fold_map_is_deleted_once_its_date_has_passed():
    through = FOLD_FILE["through"]
    assert fold_map_is_due(through, datetime.date.today()) is False, (
        f"the fold map's `through` ({through}) has passed: delete policy/overlays/measure_verb_folds.yaml "
        f"and the fold code in measure_verbs.py")
    assert fold_map_is_due(through, through + datetime.timedelta(days=1)) is True            # CONTROL: the check can fail
