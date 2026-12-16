"""`fin_performance_indices` carries `combined`: the cost and schedule indices over ALL the rows it answers.

Summed across the answered periods and groups, never to date (`cum_cpi` is the to-date figure). Each figure is
recomputed here, in Decimal, from the answer's OWN rows; none is typed by hand.

Run: uv run --no-sync pytest -c pyproject.toml --rootdir=. -p no:cacheprovider -p no:langsmith_plugin tests/finance/test_the_combined_index_is_over_the_rows_answered.py
"""
from __future__ import annotations

from decimal import Decimal

import pytest

pl = pytest.importorskip("polars")

from agent_fleet.finance_agent import main as engine  # noqa: E402
from agent_fleet.finance_agent import measures  # noqa: E402
from tests.finance.test_fin_inputs_resolver import _clean_env  # noqa: E402,F401
from tests.finance.test_group_by_builtin_indices import FN, served  # noqa: E402,F401
from tests.finance.test_group_by_state_rows import PROGRAM, build, frame  # noqa: E402,F401

AMOUNTS = ("bcws", "bcwp", "acwp")


def sums(rows):
    return {f: sum((Decimal(r[f"{f}_exact"]) for r in rows), Decimal(0)) for f in AMOUNTS}


def assert_combined_is_the_rows(env, groups):
    rows, c = env["rows"], env["combined"]
    s = sums(rows)
    assert c["periods"] == list(dict.fromkeys(r["period"] for r in rows))
    assert c["groups"] == groups
    for f in AMOUNTS:
        assert Decimal(c[f"{f}_exact"]) == s[f]
    assert Decimal(c["cost_variance_exact"]) == s["bcwp"] - s["acwp"]
    assert Decimal(c["schedule_variance_exact"]) == s["bcwp"] - s["bcws"]
    assert c["cpi_exact"] == str(s["bcwp"] / s["acwp"])
    assert c["spi_exact"] == str(s["bcwp"] / s["bcws"])
    assert c["amount_unit"] == rows[0].get("amount_unit")
    return c


def test_1_over_the_seed_with_no_window_it_is_the_sum_of_every_row(served):
    status, env = served(asset=False)({}, fn=FN)
    assert status == 200 and env["rows"]
    c = assert_combined_is_the_rows(env, 1)
    assert c["periods"] == [r["period"] for r in env["rows"]]
    assert c["cpi"] == pytest.approx(float(Decimal(c["cpi_exact"])))


def test_2_a_window_not_at_the_start_is_summed_over_the_periods_it_reported(served):
    post = served(asset=False)
    _, whole = post({}, fn=FN)
    periods = [r["period"] for r in whole["rows"]]
    window = periods[1:4]
    status, env = post({"window": window}, fn=FN)
    assert status == 200 and len(env["rows"]) == 3
    c = assert_combined_is_the_rows(env, 1)
    assert c["periods"] == [r["period"] for r in env["rows"]] and set(c["periods"]) <= set(window)
    assert c["periods"][0] != periods[0]
    assert Decimal(c["acwp_exact"]) != Decimal(whole["combined"]["acwp_exact"])


def test_3_with_a_control_account_it_is_over_that_accounts_rows(served):
    post = served(asset=False)
    _, whole = post({}, fn=FN)
    ca = sorted(a.ca_id for a in engine.STATE.accounts_of(PROGRAM))[0]
    status, env = post({"ca_id": ca}, fn=FN)
    assert status == 200 and env["rows"]
    c = assert_combined_is_the_rows(env, 1)
    assert Decimal(c["acwp_exact"]) < Decimal(whole["combined"]["acwp_exact"])


def test_4_grouping_does_not_change_the_combined_figure(served):
    post = served()
    accounts = sorted(frame()["control_account"].unique().to_list())[:2]
    keep = [{"dimension": "control_account", "in": accounts}]
    s_a, flat = post({"filter": keep}, fn=FN)
    s_b, grouped = post({"filter": keep, "group_by": ["control_account"]}, fn=FN)
    assert (s_a, s_b) == (200, 200)
    a = assert_combined_is_the_rows(flat, 1)
    b = assert_combined_is_the_rows(grouped, 2)
    assert len(grouped["rows"]) > len(flat["rows"])
    for k in ("bcwp_exact", "acwp_exact", "bcws_exact", "cpi_exact"):
        assert a[k] == b[k], k


def test_5_an_answer_with_no_rows_carries_no_combined_key(served, monkeypatch):
    post = served(asset=False)
    monkeypatch.setattr(engine.STATE, "facts", [])
    status, env = post({}, fn=FN)
    assert status == 200 and env["rows"] == [] and "combined" not in env


def test_6_a_zero_actual_gives_no_cost_index_and_still_gives_the_planned_sum():
    rows = [{"period": "P1", "bcws": 10.0, "bcwp": 4.0, "acwp": 0.0, "amount_unit": "USD"},
            {"period": "P2", "bcws": 5.5, "bcwp": 1.0, "acwp": 0.0, "amount_unit": "USD"}]
    c = measures.performance_indices_combined(rows)
    assert c["cpi"] is None and "cpi_exact" not in c
    assert Decimal(c["bcws_exact"]) == Decimal("15.5") and c["groups"] == 1
    assert c["spi_exact"] == str(Decimal("5.0") / Decimal("15.5"))
    assert measures.performance_indices_combined([]) is None
