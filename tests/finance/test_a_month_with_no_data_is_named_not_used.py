"""A month inside the reported span in which the program has no data is named as such, not used (the
architect's ruling on fin's audit, 2026-12-14: "an answer names only the periods it read").

#813 did this for the periods BEFORE the first and AFTER the last reported period. A GAP month, one between
them with no fact carrying a BCWP or an ACWP, is the same case: the answer says "nothing is reported for it" and
leaves it out of `window`, the list of periods used. It does so for every kind of window: exact labels, a phrase,
and no window at all. THE FIGURES DO NOT CHANGE: what the verb is computed over is what it was, and only what
the answer states differs.

The world is the notional program of `test_to_date_counts_from_the_start.py` (facts FY26-01 to FY26-06) with
every FY26-03 fact taken out, over the seed and over the catalogued asset.

THE EXPECTED VALUES ARE TYPED HERE and were written before the change.

Run: uv run --no-sync pytest -c pyproject.toml --rootdir=. -p no:cacheprovider -p no:langsmith_plugin tests/finance/test_a_month_with_no_data_is_named_not_used.py
"""
from __future__ import annotations

import pytest

pl = pytest.importorskip("polars")

from tests.finance.test_a_declared_dimension_resolves_for_its_programs_members import _two_programs, world  # noqa: E402,F401
from tests.finance.test_a_ranked_driver_opens_to_its_rows import serve, served  # noqa: E402,F401
from tests.finance.test_fin_inputs_resolver import _clean_env, declared, frame_of  # noqa: E402,F401
from tests.finance.test_to_date_counts_from_the_start import (  # noqa: E402,F401
    ALL, ask, engine, ev_world, over_the_asset, over_the_seed,
)

pytestmark = pytest.mark.filterwarnings("ignore::jwt.warnings.InsecureKeyLengthWarning")

GAP = "FY26-03"
BOTH = ("fin_burn_rate", "fin_performance_indices", "fin_variance_analysis", "fin_variance_drivers",
        "fin_eac_calculation", "fin_eac_comparison", "fin_tcpi", "fin_vac_cpi")
#: The built-ins read a period phrase; a declared measure reads period labels only and refuses a phrase
#: (`test_to_date_counts_from_the_start.py`), so the phrase cases are asked of the built-ins.
BUILT_IN = BOTH[:6]
SAYS = "nothing is reported for FY26-03"


def _ok(answer):
    status, env = answer
    assert status == 200, env
    return env


@pytest.fixture(params=["seed", "asset"])
def gap(request, declared, monkeypatch):
    """`gap(fn, window, **extra)` over a program with no fact in FY26-03, from the seed or from the asset."""
    if request.param == "seed":
        monkeypatch.setattr(engine, "can_view_program", lambda *a, **k: True)
        monkeypatch.setattr(engine.STATE, "facts", [f for f in engine.STATE.facts if f.period != GAP])
        return over_the_seed
    w = request.getfixturevalue("ev_world")
    serve(w, _two_programs(frame_of(), w.contract).filter(pl.col("period") != GAP))
    return request.getfixturevalue("over_the_asset")


# -- 1. each kind of window names the gap and does not list it -------------------------------------------

@pytest.mark.parametrize("fn", BOTH)
def test_1_an_exact_window_over_the_gap_names_it_and_leaves_it_out(gap, fn):
    env = _ok(gap(fn, ["FY26-02", "FY26-03", "FY26-04"]))
    assert env["window"] == ["FY26-02", "FY26-04"]
    assert env["window_asked"] == ["FY26-02", "FY26-03", "FY26-04"]
    assert SAYS in env["window_note"]


@pytest.mark.parametrize("fn", BUILT_IN)
def test_1_a_phrase_over_the_gap_names_it_and_leaves_it_out(gap, fn):
    env = _ok(gap(fn, ["last 6 periods"]))
    assert env["window"] == ["FY26-01", "FY26-02", "FY26-04", "FY26-05", "FY26-06"]
    assert env["window_note"] == "last 6 periods = FY26-01 to FY26-06; nothing is reported for FY26-03"


@pytest.mark.parametrize("fn", BUILT_IN)
def test_1_a_quarter_over_the_gap_names_it_and_leaves_it_out(gap, fn):
    env = _ok(gap(fn, ["FY26-Q1"]))
    assert env["window"] == ["FY26-01", "FY26-02"]
    assert env["window_note"] == "FY26-Q1: FY26-01 to FY26-03; nothing is reported for FY26-03"


@pytest.mark.parametrize("fn", BOTH)
def test_1_no_window_names_the_gap_and_leaves_it_out(gap, fn):
    env = _ok(gap(fn, None))
    assert env["window"] == ["FY26-01", "FY26-02", "FY26-04", "FY26-05", "FY26-06"]
    assert env["window_note"] == ("no period was asked: every reported period, FY26-01 to FY26-06; "
                                  "nothing is reported for FY26-03")


def test_1_the_funding_status_names_the_gap_too(declared, monkeypatch):
    monkeypatch.setattr(engine, "can_view_program", lambda *a, **k: True)
    monkeypatch.setattr(engine.STATE, "facts", [f for f in engine.STATE.facts if f.period != GAP])
    env = _ok(over_the_seed("fin_funding_status", ["FY26-02", "FY26-03", "FY26-04"]))
    assert env["window"] == ["FY26-02", "FY26-04"] and SAYS in env["window_note"]


# -- 2. the figures are what they were ---------------------------------------------------------------------
# What is stated changed; what is computed over must not have. A period with no fact adds nothing to a sum, so
# the figures of the unchanged computation (the span, FY26-03 in it) must equal the ones from the statement
# without the gap named, and those of the exact full span, which now leaves FY26-03 out of the call.

@pytest.mark.parametrize("fn", ["fin_burn_rate", "fin_variance_analysis"])
@pytest.mark.parametrize("window", [None, ["last 6 periods"]], ids=["none", "last-6"])
def test_2_naming_the_gap_changes_no_figure(gap, monkeypatch, fn, window):
    named = _ok(gap(fn, window))
    monkeypatch.setattr(engine.period_phrases, "name_empty", lambda res, held, order: res)
    unnamed = _ok(gap(fn, window))
    assert GAP in unnamed["window"] and GAP not in named["window"]       # the patch really restores the old statement
    assert named["rows"] == unnamed["rows"]


def _amounts(rows):
    """`rows` without `period_count`, at every depth. The count is not an amount: the default calls the verb with
    no window and counts every calendar period, an exact window counts the periods it was computed over."""
    if isinstance(rows, list):
        return [_amounts(r) for r in rows]
    if isinstance(rows, dict):
        return {k: _amounts(v) for k, v in rows.items() if k != "period_count"}
    return rows


@pytest.mark.parametrize("fn", ["fin_burn_rate", "fin_variance_analysis"])
def test_2_the_default_and_the_full_span_give_the_same_figures(gap, fn):
    assert _amounts(_ok(gap(fn, None))["rows"]) == _amounts(_ok(gap(fn, ALL))["rows"])


# -- 3. no gap, no clause ----------------------------------------------------------------------------------

@pytest.mark.parametrize("fn,window,used", [
    (fn, window, used) for fn in BOTH for window, used in ((None, ALL), (["FY26-02", "FY26-03", "FY26-04"], ALL[1:4]))
] + [
    (fn, window, used) for fn in BUILT_IN for window, used in ((["last 6 periods"], ALL), (["FY26-Q1"], ALL[:3]))
])
def test_3_a_program_with_every_month_states_its_window_as_before(ask, fn, window, used):
    env = _ok(ask(fn, window))
    assert env["window"] == used
    assert "nothing is reported" not in env["window_note"]


# -- 4. no input carries a month with ONE of the two measures (gov, #820 review) -------------------------
# `_periods_holding_data` counts a month that has a BCWP or an ACWP, and "or" -> "and" survives every test
# above, because the engine never computes over such a month. An asset's contract must declare the measure
# columns `nullable: false` (`asset_inputs`, the contract check) and a null among a read's rows is refused
# before any fact is built; the seed is checked whole at startup. These cases are that refusal on the
# asset, naming the column: a month with one measure is never a month the window could keep or name.

@pytest.mark.parametrize("blank", ["bcwp", "acwp"])
@pytest.mark.parametrize("fn", BOTH)
def test_4_an_asset_month_with_one_measure_is_refused_naming_the_column(ev_world, over_the_asset, blank, fn):
    frame = _two_programs(frame_of(), ev_world.contract)
    serve(ev_world, frame.with_columns(pl.when(pl.col("period") == GAP).then(None).otherwise(pl.col(blank))
                                       .alias(blank)))
    status, env = over_the_asset(fn, ["FY26-02", "FY26-03", "FY26-04"])
    assert status == 502, env
    assert env["detail"]["error"] == "asset_contract_violation"
    assert env["detail"]["rule"] == "null_value"
    assert env["detail"]["message"] == f"null value(s) in column {blank}"
