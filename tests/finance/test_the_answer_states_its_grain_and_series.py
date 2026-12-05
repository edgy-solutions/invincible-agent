"""A MULTI_SERIES answer states what ran: its grain, its calendar and each series' declaration.

The envelope copies and never declares. `grain` is the period then each `group_by` column in request order, each
entry's `label` and `refers_to` copied from the dataset's contract (an old-form contract declares no label, so the
answer states null, never one made up). `calendar_id` is the row's resolved one, on every answer. Each series
states `label`, `unit` (absent stays absent) and `additive_over` (absent is `[]`). The expected values are read from
the LOADED contract and row, never typed.

Run: uv run --no-sync python -I -m pytest -c pyproject.toml --rootdir=. -p no:cacheprovider tests/finance/test_the_answer_states_its_grain_and_series.py
"""
from __future__ import annotations

import pytest

pytest.importorskip("polars")

from agent_fleet.finance_agent import asset_inputs, measure_verbs  # noqa: E402
from agent_fleet.finance_agent import main as engine  # noqa: E402
from tests.finance.test_fin_inputs_resolver import _clean_env  # noqa: E402,F401
from tests.finance.test_group_by_declared_dimensions import (  # noqa: E402,F401
    CONTRACT, GROUPED, PLAIN, SAMPLES, _load, build, contract_text, row_text,
)


def wire(refers_to):
    """The contract's `refers_to` as written, derived here from the loaded tuple."""
    if refers_to is None:
        return None
    kind, uri = refers_to
    return {"class": uri} if kind == "class" else "attribute"


def decl(contract, column):
    (entry,) = [d for d in contract.dimension_decls if d[0] == column]
    return {"dimension": column, "label": entry[1], "refers_to": wire(entry[2])}


def period_entry(contract):
    return {"dimension": "period", "label": contract.period_label, "refers_to": wire(contract.period_refers_to)}


def ask(post, **params):
    status, env, _ = post(params)
    assert status == 200, env
    return env


# -- 1 -----------------------------------------------------------------------------------------

def test_an_ungrouped_answer_states_the_period_alone(build):
    post = build()
    contract = post.rows[GROUPED].contract
    assert contract.period_label and contract.period_refers_to
    env = ask(post)
    assert env["grain"] == [period_entry(contract)]
    # control: a grouped answer's grain has more entries
    assert len(ask(post, group_by=["control_account"])["grain"]) > len(env["grain"])
    # and the row that opts into nothing states it too
    status, plain, _ = post(fn=PLAIN)
    assert status == 200 and plain["grain"] == [period_entry(post.rows[PLAIN].contract)]


# -- 2 -----------------------------------------------------------------------------------------

def test_a_grouped_answer_states_its_group_columns_in_the_order_requested(build):
    post = build()
    contract = post.rows[GROUPED].contract
    assert decl(contract, "region")["refers_to"] == "attribute"
    assert decl(contract, "control_account")["refers_to"] != "attribute"
    env = ask(post, group_by=["region", "control_account"])
    assert env["grain"] == [period_entry(contract), decl(contract, "region"), decl(contract, "control_account")]
    # control: the other order gives the other order
    env = ask(post, group_by=["control_account", "region"])
    assert env["grain"] == [period_entry(contract), decl(contract, "control_account"), decl(contract, "region")]


# -- 3 -----------------------------------------------------------------------------------------

def test_a_filter_does_not_change_the_grain(build):
    post = build()
    contract = post.rows[GROUPED].contract
    env = ask(post, filter=[{"dimension": "region", "in": ["east"]}])
    assert env["grain"] == [period_entry(contract)]
    # control: the same filter with a group_by adds the group
    env = ask(post, filter=[{"dimension": "region", "in": ["east"]}], group_by=["control_account"])
    assert env["grain"] == [period_entry(contract), decl(contract, "control_account")]


# -- 4 -----------------------------------------------------------------------------------------

def old_form(text: str) -> str:
    """The same contract written in the old form: a column-name scope, CURIE dimensions, no period label."""
    out = []
    skip = False
    for line in text.splitlines():
        if line.startswith("scope:"):
            line = "scope: program_id"
        elif line.startswith("dimensions:"):
            out.append(line)
            out.append("  control_account: fin:ControlAccount")
            out.append("  work_package: fin:WorkPackage")
            skip = True
            continue
        elif skip and line.startswith("  "):
            continue
        else:
            skip = False
        if line.strip().startswith(("label: \"Period\"", "refers_to: {class: \"http://invincible-agent/fin#FiscalPeriod\"}")):
            continue
        out.append(line)
    return "\n".join(out) + "\n"


def test_an_old_form_contract_states_no_label_and_the_class_it_wrote(build):
    post = build(contract=old_form)
    contract = post.rows[GROUPED].contract
    assert contract.form == "old" and contract.period_label is None
    env = ask(post, group_by=["control_account", "work_package"])
    cls = {c: asset_inputs.expand_class(curie) for c, curie in contract.dimensions}
    assert cls["control_account"].startswith("http://")
    assert env["grain"] == [
        {"dimension": "period", "label": None, "refers_to": None},
        {"dimension": "control_account", "label": None, "refers_to": {"class": cls["control_account"]}},
        {"dimension": "work_package", "label": None, "refers_to": {"class": cls["work_package"]}},
    ]
    # control: the new form states the labels
    post = build()
    new = ask(post, group_by=["control_account"])
    assert all(e["label"] for e in new["grain"])


# -- 5 -----------------------------------------------------------------------------------------

def test_calendar_id_is_stated_on_an_ungrouped_and_a_grouped_answer(build):
    post = build()
    row = post.rows[GROUPED]
    assert row.calendar_id
    for params in ({}, {"group_by": ["control_account"]}):
        assert ask(post, **params)["calendar_id"] == row.calendar_id
    # control: the value is the row's, so another row's id is what that row states
    status, plain, _ = post(fn=PLAIN)
    assert plain["calendar_id"] == post.rows[PLAIN].calendar_id
    # and `controls` stays with the opted-in row
    assert "controls" not in plain and "controls" in ask(post)


# -- 6 -----------------------------------------------------------------------------------------

def dataset_series_rows(monkeypatch):
    """Every dataset series row the engine loads from the shipped sample directory (the engine has no declared
    rows until a deployment names its directories)."""
    monkeypatch.setenv("MEASURE_VERB_OVERLAY_DIRS", str(SAMPLES))
    monkeypatch.setenv("DATASET_CONTRACT_DIR", str(CONTRACT.parent))
    return [r for r in engine._load_declared().values() if r.kind == measure_verbs.KIND_DATASET and r.series]


def test_every_series_of_every_loaded_row_states_label_unit_and_additive_over(monkeypatch):
    """Built through the helper from each loaded row (not by serving every row): the same code the envelope runs."""
    rows = dataset_series_rows(monkeypatch)
    assert len(rows) >= 2
    for row in rows:
        stated = engine._series_states(row.series)
        assert len(stated) == len(row.series)
        for got, declared in zip(stated, row.series):
            assert got["label"] == declared["label"], row.measure_id
            assert ("unit" in got) == ("unit" in declared) and got.get("unit") == declared.get("unit")
            assert got["additive_over"] == list(declared.get("additive_over", [])), row.measure_id
            assert {k: v for k, v in got.items() if k != "additive_over"} == \
                   {k: v for k, v in declared.items() if k != "additive_over"}


def test_a_series_that_declares_additive_over_carries_it_through_the_answer(build, tmp_path, monkeypatch):
    post = build()
    row = post.rows[GROUPED]
    # control: the shipped sample declares none, and the answer says `[]`
    assert all("additive_over" not in s for s in row.series)
    assert all(s["additive_over"] == [] for s in ask(post)["series"])
    text = row_text(grouped=True, group_by_max=2, filterable=True)
    old = "{key: pv, label: Planned value, unit: USD, cumulative: true, evidence: through}"
    assert text.count(old) == 1
    text = text.replace(old, "{key: pv, label: Planned value, unit: USD, additive_over: [period]}")
    rows = _load(tmp_path, monkeypatch, "declares", text)
    (tmp_row,) = rows.values()
    (pv,) = [s for s in tmp_row.series if s["key"] == "pv"]
    assert pv["additive_over"] == ["period"] and pv["unit"] == "USD"
    (stated,) = [s for s in engine._series_states(tmp_row.series) if s["key"] == "pv"]
    assert stated["additive_over"] == ["period"] and stated["unit"] == "USD"


# -- 7 -----------------------------------------------------------------------------------------

def test_an_absent_unit_stays_absent():
    stated = engine._series_states(({"key": "idx", "label": "Index"}, {"key": "amt", "label": "Amount", "unit": "USD"}))
    assert "unit" not in stated[0] and stated[0]["additive_over"] == []
    assert stated[1]["unit"] == "USD"
