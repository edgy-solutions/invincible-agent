"""`fin_performance_indices` takes `every_period {index: cpi|spi, below|above: N}`: with a `group_by`, only the
groups whose PERIOD index meets the bound in EVERY period the answer read are kept, and the answer says so.

The frames are built here, three accounts over three periods; every expectation is recomputed in Decimal from the
frame's own quantities. `combined` is over the groups KEPT.

Run: uv run --no-sync pytest -c pyproject.toml --rootdir=. -p no:cacheprovider -p no:langsmith_plugin tests/finance/test_an_index_condition_holds_in_every_period.py
"""
from __future__ import annotations

from decimal import Decimal

import pytest

pl = pytest.importorskip("polars")

from agent_fleet.finance_agent import index_condition, main as engine, measure_verbs, measures  # noqa: E402
from agent_fleet.finance_agent.entities import fiscal_periods  # noqa: E402
from agent_fleet.finance_agent.grouping import Refused  # noqa: E402
from tests.finance import test_group_by_state_rows as state_rows  # noqa: E402
from tests.finance.test_fin_inputs_resolver import _clean_env  # noqa: E402,F401
from tests.finance.test_group_by_builtin_indices import FN, OPT, _load, served  # noqa: E402,F401
from tests.finance.test_group_by_state_rows import build, frame  # noqa: E402,F401

_FRAME = frame  # the original, kept: a test patches the module's name
AMOUNTS = ("bcws", "bcwp", "acwp")
GB = {"group_by": ["control_account"]}


def cell(bcwp, bcws=1000, acwp=1000):
    return (bcws, bcwp, acwp)


#: account rank -> {period rank: (bcws, bcwp, acwp)}; a period left out has NO row for that account.
#: A: CPI below 0.9 in all three. B: below in two of three. C: no row in the middle period.
T1 = {0: {0: cell(850), 1: cell(860), 2: cell(880)},
      1: {0: cell(850), 1: cell(880), 2: cell(950)},
      2: {0: cell(850), 2: cell(850)}}


def the_frame(table):
    base = _FRAME()
    accounts = sorted(base["control_account"].unique().to_list())[:len(table)]
    periods = list(fiscal_periods())[:3]
    rows = []
    for row in base.filter(pl.col("control_account").is_in(accounts) & pl.col("period").is_in(periods)).to_dicts():
        got = table[accounts.index(row["control_account"])].get(periods.index(row["period"]))
        if got is not None:
            rows.append({**row, **dict(zip(AMOUNTS, got))})
    return pl.DataFrame(rows, schema=base.schema), accounts, periods


@pytest.fixture
def served_with(served, monkeypatch):
    def make(table, **kw):
        monkeypatch.setattr(state_rows, "frame", lambda variant="prog": the_frame(table)[0])
        return served(**kw)
    return make


def index_of(f, ca, period, which):
    """The period index of one account in one period, from the frame's quantities; None where it has no row."""
    sub = f.filter((pl.col("control_account") == ca) & (pl.col("period") == period))
    if sub.is_empty():
        return None
    s = {a: sum((Decimal(str(v)) for v in sub[a].to_list()), Decimal(0)) for a in AMOUNTS}
    return s["bcwp"] / (s["acwp"] if which == "cpi" else s["bcws"])


def expected(table, which, op, bound):
    f, accounts, periods = the_frame(table)
    bound = Decimal(str(bound))
    meets, without = [], 0
    for ca in accounts:
        figs = [index_of(f, ca, p, which) for p in periods]
        if any(x is None for x in figs):
            without += 1
        elif all((x < bound) if op == "below" else (x > bound) for x in figs):
            meets.append(ca)
    return meets, without, accounts, periods


def groups_of(env):
    return list(dict.fromkeys(r["group"]["control_account"] for r in env["rows"]))


def cond(**kw):
    return {"index": "cpi", **kw}


def test_1_only_the_groups_that_hold_in_every_period_are_kept(served_with):
    meets, without, accounts, periods = expected(T1, "cpi", "below", "0.9")
    assert len(meets) == 1 and without == 1 and len(accounts) == 3  # the frame is what the test says it is
    status, env = served_with(T1)({**GB, "every_period": cond(below="0.9")}, fn=FN)
    assert status == 200
    assert groups_of(env) == meets == [accounts[0]]
    assert {r["period"] for r in env["rows"]} == set(periods) and len(env["rows"]) == 3
    assert env["condition"] == {"index": "cpi", "below": "0.9", "periods": periods, "groups_considered": 3,
                                "groups_meeting": 1, "groups_without_a_figure": 1}
    assert env["controls"]["group_by"] == ["control_account"]


def test_2_combined_is_over_the_groups_kept_not_all_three(served_with):
    post = served_with(T1)
    _, plain = post(GB, fn=FN)
    status, env = post({**GB, "every_period": cond(below="0.9")}, fn=FN)
    f, accounts, periods = the_frame(T1)
    mine = f.filter(pl.col("control_account") == accounts[0])
    s = {a: sum((Decimal(str(v)) for v in mine[a].to_list()), Decimal(0)) for a in AMOUNTS}
    c = env["combined"]
    assert c["groups"] == 1
    for a in AMOUNTS:
        assert Decimal(c[f"{a}_exact"]) == s[a]
    assert c["cpi_exact"] == str(s["bcwp"] / s["acwp"])
    assert c["spi_exact"] == str(s["bcwp"] / s["bcws"])
    assert Decimal(c["acwp_exact"]) < Decimal(plain["combined"]["acwp_exact"])  # not all three accounts'
    assert plain["combined"]["groups"] == 3 and "condition" not in plain


def test_3_a_period_index_equal_to_the_bound_does_not_meet_below(served_with):
    table = {0: {0: cell(850), 1: cell(860), 2: cell(880)}, 1: {0: cell(900), 1: cell(850), 2: cell(850)}}
    meets, _, accounts, _ = expected(table, "cpi", "below", "0.9")
    assert index_of(the_frame(table)[0], accounts[1], the_frame(table)[2][0], "cpi") == Decimal("0.9")
    post = served_with(table)
    _, env = post({**GB, "every_period": cond(below="0.9")}, fn=FN)
    assert groups_of(env) == meets == [accounts[0]]
    assert env["condition"]["groups_meeting"] == 1 and env["condition"]["groups_without_a_figure"] == 0
    _, env = post({**GB, "every_period": cond(below=0.9)}, fn=FN)  # a number reads as the same bound
    assert groups_of(env) == meets
    _, env = post({**GB, "every_period": cond(above="0.85")}, fn=FN)  # and 0.85 is not above 0.85 either
    assert accounts[1] not in groups_of(env)


#: bcws 800 so the schedule index differs from the cost index (bcwp / 800 against bcwp / 1000).
T2 = {0: {p: cell(b, bcws=800) for p, b in enumerate((950, 960, 970))},
      1: {p: cell(b, bcws=800) for p, b in enumerate((950, 850, 960))}}


@pytest.mark.parametrize("index,bound,n", [("cpi", "0.9", 1), ("spi", "1.1", 1), ("spi", "1.0", 2)])
def test_4_above_works_on_either_index(served_with, index, bound, n):
    meets, _, accounts, _ = expected(T2, index, "above", bound)
    assert len(meets) == n
    status, env = served_with(T2)({**GB, "every_period": {"index": index, "above": bound}}, fn=FN)
    assert status == 200 and groups_of(env) == meets
    assert env["condition"]["above"] == bound and "below" not in env["condition"]
    assert env["condition"]["index"] == index and env["condition"]["groups_meeting"] == n


def test_5_no_group_meets_is_an_empty_answer_that_says_so(served_with):
    status, env = served_with(T1)({**GB, "every_period": cond(below="0.1")}, fn=FN)
    assert status == 200 and env["rows"] == [] and "combined" not in env
    assert env["condition"]["groups_meeting"] == 0 and env["condition"]["groups_considered"] == 3
    assert env["condition"]["groups_without_a_figure"] == 1


def test_6_the_refusals(served_with):
    post = served_with(T1)
    for bad in (cond(index="cum_cpi", below="0.9"), cond(below="0.9", above="0.5"), cond(below=True),
                cond(below="abc"), cond(below="NaN"), cond(), {"below": "0.9"}, cond(below="0.9", extra=1),
                "cpi", ["cpi"], cond(index=7, below="0.9")):
        status, body = post({**GB, "every_period": bad}, fn=FN)
        assert status == 422 and body["detail"]["refused"] == "bad_condition", bad
        assert body["detail"]["param"] == "every_period" and body["detail"]["reason"], bad
    for params in ({"every_period": cond(below="0.9")}, {"group_by": [], "every_period": cond(below="0.9")}):
        status, body = post(params, fn=FN)
        assert (status, body["detail"]) == (422, {"refused": "condition_needs_group_by", "param": "every_period"})


def test_6b_over_the_seed_the_existing_dimension_refusal_comes_first(served):
    status, body = served(asset=False)({**GB, "every_period": cond(below="0.9")}, fn=FN)
    assert (status, body["detail"]) == (422, {"refused": "dimension_not_offered", "param": "group_by"})


def test_7_a_row_that_declares_no_condition_refuses_the_param_as_it_refuses_any(served, monkeypatch):
    from tests.finance.test_group_by_builtin_indices import _row
    post = served()
    monkeypatch.setitem(engine.SOURCES, FN, _row(condition_indices=()))
    status, body = post({**GB, "every_period": cond(below="0.9")}, fn=FN)
    assert status == 400 and "every_period" in str(body["detail"])


def _load_params(tmp_path, monkeypatch, params, fn=FN):
    return _load(tmp_path, monkeypatch, f"measure_id: {fn}\nsource: asset\ninputs:\n  params:\n{params}")


GROUP = "    group_by: {dimensions: declared, max: 2}\n"


def test_8_the_loader_admits_the_declaration_only_in_its_shape(tmp_path, monkeypatch):
    rows = _load_params(tmp_path, monkeypatch, GROUP + "    every_period: {indices: [spi]}\n")
    row = next(r for r in rows if r.measure_id == FN)
    assert row.condition_indices == ("spi",) and row.controls == ("group_by", "every_period")
    cases = [
        ("    filter: {dimensions: declared}\n    every_period: {indices: [cpi]}\n", FN, "group_by"),
        (GROUP + "    every_period: {indices: [cum_cpi]}\n", FN, "every_period.indices"),
        (GROUP + "    every_period: {indices: []}\n", FN, "every_period.indices"),
        (GROUP + "    every_period: {indices: [cpi], extra: 1}\n", FN, "every_period"),
        (GROUP + "    every_period: {}\n", FN, "every_period"),
        (GROUP + "    every_period: {indices: [cpi]}\n", "fin_burn_rate", "only"),
    ]
    for params, fn, word in cases:
        with pytest.raises(ValueError) as ei:
            _load_params(tmp_path, monkeypatch, params, fn)
        assert word in str(ei.value) and (fn in str(ei.value)), params


def test_9_the_shipped_row_declares_both_indices():
    shipped = {r.measure_id: r for r in measure_verbs.load_measure_sources(
        builtins=(list(measures.OUTPUT_URI), [v["verb"].split(":", 1)[-1] for v in engine.VERBS]))}
    assert shipped[FN].condition_indices == ("cpi", "spi")
    assert shipped[FN].controls == ("group_by", "filter", "every_period")


def test_10_the_pure_module():
    rows = lambda *xs: [{"period": p, "cpi": v} for p, v in xs]  # noqa: E731
    c = index_condition.parse({"index": "cpi", "above": 1}, ("cpi", "spi"))
    assert c == index_condition.Condition("cpi", "above", Decimal(1))
    kept, rep = index_condition.apply([rows(("P1", 1.5), ("P2", 1.2)), rows(("P1", 1.5), ("P2", None))], c)
    assert len(kept) == 1 and rep["groups_without_a_figure"] == 1 and rep["periods"] == ["P1", "P2"]
    with pytest.raises(Refused):
        index_condition.parse({"index": "spi", "above": 1}, ("cpi",))
