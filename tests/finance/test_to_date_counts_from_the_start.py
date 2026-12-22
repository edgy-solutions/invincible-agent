"""A figure "to date" counts every period from the data's first one, whatever window was asked for.

The window says which periods an answer SHOWS. A cumulative figure beside them (cost and earned value to
date, the indices to date, the trailing rate, the estimate at completion, the to-complete index) counts all
spending up to the period it stands on. Before this was held, each restarted at the window's first period:
asked for the last two months, the burn card said $2.81M had been spent of a program that had spent $7.43M.

THE EXPECTED FIGURES ARE TYPED HERE, worked out by hand from the notional program's own table
(`agent_fleet/finance_agent/seed.py`, `_PACKAGES`), and never through engine code:

    per month, in thousands   FY26-01 FY26-02 FY26-03 FY26-04 FY26-05 FY26-06   to date
    planned (BCWS)               1150    1150    1150    1150    1150    1150      6900
    earned  (BCWP)               1000    1000    1050    1050    1100    1100      6300
    spent   (ACWP)               1005    1005    1255    1355    1405    1405      7430

Each is asked three ways, which must agree: the function over the seed, the route over the seed, and the route
over a catalogued dataset (where the earlier periods must first be READ).

Run: uv run --no-sync pytest -c pyproject.toml --rootdir=. -p no:cacheprovider -p no:langsmith_plugin tests/finance/test_to_date_counts_from_the_start.py
"""
from __future__ import annotations

from decimal import Decimal

import pytest

pl = pytest.importorskip("polars")

from fastapi.testclient import TestClient  # noqa: E402

from agent_fleet.finance_agent import main as engine  # noqa: E402
from agent_fleet.finance_agent import measures, seed  # noqa: E402
from iagent_pure.answer_account import account_entry, account_from_results, render_account  # noqa: E402
from tests.finance.test_a_declared_dimension_resolves_for_its_programs_members import (  # noqa: E402,F401
    ALICE, ONE, ROW_URN, _two_programs, _world, world,
)
from tests.finance.test_a_ranked_driver_opens_to_its_rows import call, serve, served  # noqa: E402,F401
from tests.finance.test_an_amount_opens_to_the_rows_it_was_computed_from import MovingGate  # noqa: E402
from tests.finance.test_fin_inputs_resolver import _clean_env, declared, frame_of  # noqa: E402,F401

pytestmark = pytest.mark.filterwarnings("ignore::jwt.warnings.InsecureKeyLengthWarning")

ALL = [f"FY26-0{i}" for i in range(1, 7)]
FIRST = ALL[0]
PLANNED = dict(zip(ALL, (1150, 1150, 1150, 1150, 1150, 1150)))
EARNED = dict(zip(ALL, (1000, 1000, 1050, 1050, 1100, 1100)))
SPENT = dict(zip(ALL, (1005, 1005, 1255, 1355, 1405, 1405)))
PLANNED_TO = dict(zip(ALL, (1150, 2300, 3450, 4600, 5750, 6900)))
EARNED_TO = dict(zip(ALL, (1000, 2000, 3050, 4100, 5200, 6300)))
SPENT_TO = dict(zip(ALL, (1005, 2010, 3265, 4620, 6025, 7430)))
BUDGET = 12000
#: the mean spend of up to three reported periods ending at each
TRAILING = dict(zip(ALL, ("1005", "1005", "1088.333333", "1205", "1338.333333", "1388.333333")))
K = Decimal(1000)

#: late, one month, a gap, from the start, and no window at all
WINDOWS = [ALL[4:], ALL[3:], [ALL[5]], [ALL[1], ALL[4]], ALL[:3], None]
windows = pytest.mark.parametrize("window", WINDOWS, ids=lambda w: "none" if w is None else "+".join(x[-2:] for x in w))
LATE = ALL[4:]
EARLY = ALL[:3]

TO_DATE = ("fin_burn_rate", "fin_performance_indices", "fin_eac_calculation", "fin_eac_comparison",
           "fin_tcpi", "fin_vac_cpi")
PERIOD_ONLY = ("fin_variance_analysis", "fin_variance_drivers", "fin_funding_status")
METHOD = {"fin_eac_calculation": {"method": "CPI"}}


def over_the_seed(fn, window=None, **extra):
    params = {"program_id": seed.PROGRAM_ID, **METHOD.get(fn, {}), **extra, **({"window": window} if window else {})}
    with TestClient(engine.app) as c:
        r = c.post(f"/measure/{fn}", json={"params": params, "user_email": ALICE})
    return r.status_code, r.json()


@pytest.fixture(params=["seed", "asset"])
def ask(request, declared, monkeypatch):
    """`ask(fn, window, **extra)`, over the seed or over the same program in a catalogued dataset."""
    if request.param == "seed":
        monkeypatch.setattr(engine, "can_view_program", lambda *a, **k: True)
        return over_the_seed
    return request.getfixturevalue("over_the_asset")


@pytest.fixture
def ev_world(tmp_path, monkeypatch):
    with _world("ev_fixture", tmp_path, monkeypatch) as w:
        gate = MovingGate({ROW_URN: w.frame})
        gate.granted = set(w.gate.granted)
        monkeypatch.setattr(engine.asset_inputs, "_load_client", gate.load)
        w.gate = gate
        serve(w, _two_programs(frame_of(), w.contract))
        yield w


@pytest.fixture
def over_the_asset(ev_world, declared):
    def go(fn, window=None, **extra):
        params = {"program_id": ONE, **METHOD.get(fn, {}), **extra, **({"window": window} if window else {})}
        return call(ev_world, ALICE, fn, params)
    go.world = ev_world
    return go


def rows_of(answer):
    status, env = answer
    assert status == 200, env
    return env["rows"]


def near(got, thousands):
    assert Decimal(str(got)) == pytest.approx(Decimal(str(thousands)) * K, abs=Decimal("0.01")), got


# -- the series ------------------------------------------------------------------------------------------

@windows
def test_1_the_burn_to_date_is_all_spending_up_to_each_period_shown(ask, window):
    rows = rows_of(ask("fin_burn_rate", window))
    assert [r["period"] for r in rows] == (window or ALL)
    for r in rows:
        p = r["period"]
        near(r["burn"], SPENT[p]), near(r["planned"], PLANNED[p])              # the month itself: unchanged
        near(r["cum_burn"], SPENT_TO[p]), near(r["cum_planned"], PLANNED_TO[p])
        near(r["budget_remaining"], BUDGET - SPENT_TO[p])
        assert float(r["trailing_rate"]) == pytest.approx(float(TRAILING[p]) * 1000, abs=0.01)
        assert r["trailing_periods"] == min(3, ALL.index(p) + 1)
        assert float(r["runway_periods"]) == pytest.approx((BUDGET - SPENT_TO[p]) / float(TRAILING[p]), abs=1e-4)


@windows
def test_2_the_indices_to_date_are_over_all_spending_and_the_months_own_are_unchanged(ask, window):
    rows = rows_of(ask("fin_performance_indices", window))
    assert [r["period"] for r in rows] == (window or ALL)
    for r in rows:
        p = r["period"]
        assert r["cpi"] == pytest.approx(EARNED[p] / SPENT[p]) and r["spi"] == pytest.approx(EARNED[p] / PLANNED[p])
        assert r["cum_cpi"] == pytest.approx(EARNED_TO[p] / SPENT_TO[p]), p
        assert r["cum_spi"] == pytest.approx(EARNED_TO[p] / PLANNED_TO[p]), p


@windows
def test_3_a_declared_measure_over_cumulative_quantities_counts_them_from_the_start(ask, window):
    for fn, want in (("fin_tcpi", lambda p: (BUDGET - EARNED_TO[p]) / (BUDGET - SPENT_TO[p])),
                     ("fin_vac_cpi", lambda p: 1000 * (BUDGET - BUDGET * SPENT_TO[p] / EARNED_TO[p]))):
        rows = rows_of(ask(fn, window))
        assert [r["period"] for r in rows] == (window or ALL), fn
        key = engine.DECLARED[fn].series_key
        for r in rows:
            p = r["period"]
            near(r["inputs"]["bcwp"], EARNED_TO[p]), near(r["inputs"]["acwp"], SPENT_TO[p])
            assert r[key] == pytest.approx(want(p), abs=0.01), (fn, p)


# -- the forecast ----------------------------------------------------------------------------------------

def _forecasts(p):
    """The three published formulas, by hand, over the spending up to `p`."""
    earned, spent, planned = (Decimal(x[p]) for x in (EARNED_TO, SPENT_TO, PLANNED_TO))
    left = BUDGET - earned
    return {"CPI": BUDGET * spent / earned, "REMAINING_AT_BUDGET": spent + left,
            "CPI_SPI": spent + left * spent * planned / (earned * earned)}


def test_4_the_hand_worked_forecasts_at_the_last_period():
    """The helper above against figures typed in full, so a slip in it cannot pass as the expectation."""
    assert {m: round(v * K) for m, v in _forecasts(ALL[5]).items()} == {
        "CPI": 14152381, "REMAINING_AT_BUDGET": 13130000, "CPI_SPI": 14792608}


@windows
def test_4_a_forecast_projects_all_the_spending_up_to_its_period(ask, window):
    last = (window or ALL)[-1]
    for method, want in _forecasts(last).items():
        (row,) = rows_of(ask("fin_eac_calculation", window, method=method))
        near(row["eac"], want), near(row["acwp"], SPENT_TO[last]), near(row["bcwp"], EARNED_TO[last])
        near(row["etc"], want - SPENT_TO[last])
        assert row["cpi"] == pytest.approx(EARNED_TO[last] / SPENT_TO[last])
        assert row["percent_complete"] == pytest.approx(EARNED_TO[last] / BUDGET)
        assert row["reported_periods"] == ALL.index(last) + 1
    rows = rows_of(ask("fin_eac_comparison", window))
    assert {r["method_label"] for r in rows} == set(_forecasts(last))
    for row in rows:
        near(row["eac"], _forecasts(last)[row["method_label"]]), near(row["acwp"], SPENT_TO[last])
        assert row["reported_periods"] == ALL.index(last) + 1


# -- what stays a sum over the window --------------------------------------------------------------------

def test_5_a_variance_of_two_months_is_still_those_two_months(ask):
    """Not to date, and not changed: a variance over a window is that window's own."""
    root = rows_of(ask("fin_variance_analysis", LATE))[0]
    assert root["acwp"] == 2810000 and root["bcwp"] == 2200000
    # The ranking leaves out an account with no variance, so its rows add up to the variance and not to the spend.
    rows = rows_of(ask("fin_variance_drivers", LATE, top_n=1000))
    assert sum(Decimal(str(r["value"])) for r in rows) == 2200000 - 2810000


# -- the verdict -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("window,said", [
    (None, "Spend above plan since FY26-04"),
    (ALL[3:], "Spend above plan since FY26-04"),                # it crossed in the first period shown
    (LATE, "Spend above plan since before FY26-05"),            # it had crossed before the first period shown
    ([ALL[0], ALL[5]], "Spend above plan since before FY26-06"),  # it crossed in the gap
    (ALL[:3], None),
])
def test_6_the_burn_verdict_never_dates_the_overspend_to_the_window(ask, window, said):
    _, env = ask("fin_burn_rate", window)
    assert env.get("verdict") == said


# -- the answer says so ----------------------------------------------------------------------------------

@pytest.mark.parametrize("fn", TO_DATE)
@pytest.mark.parametrize("window", [None, LATE], ids=["none", "late"])
def test_7_every_to_date_answer_states_its_periods_and_where_to_date_starts(ask, fn, window):
    status, env = ask(fn, window)
    assert status == 200, env
    assert env["window"] == (window or ALL)
    assert env["window_source"] == ("asked" if window else "default")
    assert env.get("window_asked") == window
    assert env["window_note"]
    assert env["to_date_from"] == FIRST


@pytest.mark.parametrize("fn", [f for f in PERIOD_ONLY if f != "fin_funding_status"])
def test_7_an_answer_with_no_to_date_figure_names_no_start(ask, fn):
    status, env = ask(fn, LATE)
    assert status == 200, env
    assert env["window"] == LATE and "to_date_from" not in env


def test_7_the_funding_status_names_no_start(monkeypatch):
    """Over the seed only: the funding status does not read a catalogued dataset."""
    monkeypatch.setattr(engine, "can_view_program", lambda *a, **k: True)
    status, env = over_the_seed("fin_funding_status", LATE)
    assert status == 200, env
    assert env["window"] == LATE and "to_date_from" not in env


def test_7_every_built_in_that_takes_a_window_is_in_one_of_the_two_lists():
    assert engine.WINDOW_VERBS == {f for f in (*TO_DATE, *PERIOD_ONLY) if f in measures.OUTPUT_URI}


START = "Figures to date count from FY26-01 through FY26-06."


@pytest.mark.parametrize("window,said", [
    (LATE, f"Periods asked: FY26-05, FY26-06.\n{START}"),
    ([ALL[1], ALL[4]], "Periods asked: FY26-02, FY26-05.\nFigures to date count from FY26-01 through FY26-05."),
    (None, f"No period was asked: every reported period, FY26-01 to FY26-06.\n{START}"),
])
def test_8_the_person_reads_which_periods_and_where_to_date_starts(ask, window, said):
    _, env = ask("fin_burn_rate", window)
    assert render_account(account_entry({"sub_query": "q", "expert_response": env})) == said


def test_8_an_answer_with_no_to_date_figure_says_its_periods_only(ask):
    _, env = ask("fin_variance_analysis", LATE)
    assert render_account(account_entry({"sub_query": "q", "expert_response": env})) == \
        "Periods asked: FY26-05, FY26-06."


def test_8_a_phrase_that_was_lost_is_not_also_called_unasked(ask):
    _, env = ask("fin_burn_rate", None)
    lost = [{"name": "window", "reason": "not_extracted", "spoken": "last quarter", "stage": "not_extracted"}]
    said = render_account(account_entry({"sub_query": "q", "expert_response": env}, lost))
    assert said == f'This covers FY26-01 to FY26-06; "last quarter" was not applied.\n{START}'


def _parts(ask, *parts):
    """What the person reads for an answer to several asks: (question, measure, window) each."""
    return render_account(account_from_results(
        [{"sub_query": q, "expert_response": ask(fn, window)[1]} for q, fn, window in parts]))


def test_8_two_parts_over_the_same_periods_say_so_once(ask):
    assert _parts(ask, ("What is the burn rate?", "fin_burn_rate", LATE),
                  ("What is the cost index?", "fin_performance_indices", LATE)) == \
        f"Periods asked: FY26-05, FY26-06.\n{START}"


def test_8_two_parts_over_different_periods_say_which_is_which(ask):
    assert _parts(ask, ("What is the burn rate?", "fin_burn_rate", LATE),
                  ("What is the cost index?", "fin_performance_indices", EARLY)) == (
        'Periods asked: FY26-05, FY26-06 (for "What is the burn rate").\n'
        'Figures to date count from FY26-01 through FY26-06 (for "What is the burn rate").\n'
        'Periods asked: FY26-01, FY26-02, FY26-03 (for "What is the cost index").\n'
        'Figures to date count from FY26-01 through FY26-03 (for "What is the cost index").')


def test_8_a_start_that_is_one_parts_only_names_that_part(ask):
    assert _parts(ask, ("What is the burn rate?", "fin_burn_rate", LATE),
                  ("What drove the variance?", "fin_variance_analysis", LATE)) == (
        "Periods asked: FY26-05, FY26-06.\n"
        'Figures to date count from FY26-01 through FY26-06 (for "What is the burn rate").')


# -- over the dataset ------------------------------------------------------------------------------------

@pytest.mark.parametrize("fn", TO_DATE)
def test_9_a_phrase_answers_as_the_periods_it_names(over_the_asset, declared, fn):
    if fn in declared:
        pytest.skip("a declared measure reads period labels only")
    _, phrase = over_the_asset(fn, ["this quarter"])
    _, labels = over_the_asset(fn, ALL[3:])
    assert phrase["window"] == ALL[3:] and phrase["rows"] == labels["rows"]
    assert phrase["to_date_from"] == labels["to_date_from"] == FIRST


def test_9_a_grouped_answer_counts_each_group_from_its_own_start(over_the_asset):
    """Integration and Test (3.1): 250 a month; Logistics (5.1): 150 a month."""
    rows = rows_of(over_the_asset("fin_performance_indices", LATE, group_by=["control_account"]))
    by = {(r["group"]["control_account"], r["period"]): r for r in rows}
    assert {p for _, p in by} == set(LATE) and len(by) == 10
    # 3.1 earned 250 a month; spent 250, 250, 450, 550, 550, 550
    assert by["3.1", "FY26-06"]["cum_cpi"] == pytest.approx(1500 / 2600)
    # 5.1 earned 125 a month; spent 150
    assert by["5.1", "FY26-05"]["cum_cpi"] == pytest.approx(125 / 150)


def test_9_spending_by_an_account_that_has_since_closed_still_counts(over_the_asset):
    w = over_the_asset.world
    closed = ~((pl.col("control_account").str.starts_with("5.1")) & pl.col("period").is_in(ALL[3:]))
    serve(w, _two_programs(frame_of(), w.contract).filter(closed))
    rows = rows_of(over_the_asset("fin_burn_rate", LATE))
    near(rows[-1]["cum_burn"], 7430 - 3 * 150)     # its three closed months are gone, its first three count
    grouped = rows_of(over_the_asset("fin_performance_indices", LATE, group_by=["control_account"]))
    assert "5.1" not in {r["group"]["control_account"] for r in grouped}   # nothing of it in the window


@pytest.mark.parametrize("fn", TO_DATE)
def test_9_a_window_the_dataset_holds_nothing_in_is_still_refused(over_the_asset, fn):
    w = over_the_asset.world
    serve(w, _two_programs(frame_of(), w.contract).filter(pl.col("period").is_in(ALL[:3])))
    status, body = over_the_asset(fn, [ALL[4]])
    assert status == 422 and "in this window" in body["detail"]["not_in_model"], body


def test_9_a_grouped_answer_over_a_window_holding_nothing_is_refused(over_the_asset):
    """Every group has earlier rows, which the figures to date read: they don't make the window answerable."""
    w = over_the_asset.world
    serve(w, _two_programs(frame_of(), w.contract).filter(pl.col("period").is_in(EARLY)))
    grouped = {"group_by": ["control_account"]}
    assert rows_of(over_the_asset("fin_performance_indices", EARLY, **grouped))   # the grouping itself is answerable
    status, body = over_the_asset("fin_performance_indices", [ALL[4]], **grouped)
    assert status == 422 and "in this window" in body["detail"]["not_in_model"], body


def test_9_a_phrase_drops_a_group_that_closed_before_its_periods(over_the_asset):
    """5.1 has rows in the first three months only, 3.1 in the last three only. The rows alone can't show a
    closed group that was kept, since it adds none: where "to date" starts does."""
    w = over_the_asset.world
    account, period = pl.col("control_account"), pl.col("period")
    serve(w, _two_programs(frame_of(), w.contract).filter(
        (account.str.starts_with("5.1") & period.is_in(EARLY)) | (account.str.starts_with("3.1") & period.is_in(ALL[3:]))))

    def asked(window):
        status, env = over_the_asset("fin_performance_indices", window, group_by=["control_account"])
        assert status == 200, env
        return {r["group"]["control_account"] for r in env["rows"]}, env["window"], env["to_date_from"]

    assert asked(["last 2 quarters"]) == ({"3.1", "5.1"}, ALL, FIRST)   # both are in the data
    assert asked(["this quarter"]) == ({"3.1"}, ALL[3:], ALL[3])
    assert asked(ALL[3:]) == ({"3.1"}, ALL[3:], ALL[3])


@pytest.mark.parametrize("world", ["ev_fixture", "program_b"], indirect=True)
def test_9_both_shipped_contracts_count_the_served_rows_from_the_first(served):
    """The oracle is the served frame, over amounts that differ by row."""
    w = served
    window = w.periods[-2:]
    status, env = call(w, ALICE, "fin_burn_rate", {"program_id": ONE, "window": window})
    assert status == 200, env
    assert [r["period"] for r in env["rows"]] == window and env["to_date_from"] == w.periods[0]
    for r in env["rows"]:
        upto = w.one.filter(pl.col("period").is_in(w.periods[: w.periods.index(r["period"]) + 1]))
        assert float(r["cum_burn"]) == pytest.approx(float(upto["acwp"].sum()), abs=0.01)
        assert float(r["cum_planned"]) == pytest.approx(float(upto["bcws"].sum()), abs=0.01)
