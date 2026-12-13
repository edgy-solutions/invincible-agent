"""`reduce_answer` over the shipped output rows: each reducer behind its own setting, off by default."""
from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest

from agent_fleet.utils.answer_reductions import BUILT, reduce_answer, reducer_enabled, setting_name
from agent_fleet.utils.output_rows import load_output_rows
from agent_fleet.utils.reducers import Averaged, Ranked, Refused, Summed, TopN

ROWS = {uri.split("#")[1]: row for uri, row in load_output_rows().items()}
SETTINGS = [setting_name(r) for r in BUILT]


@pytest.fixture(autouse=True)
def _all_off(monkeypatch):
    for name in SETTINGS:
        monkeypatch.delenv(name, raising=False)


def on(monkeypatch, *reducers):
    for r in reducers:
        monkeypatch.setenv(setting_name(r), "true")


def answer(local, rows):
    return {"output_uri": ROWS[local].output, "rows": rows}


def run(local, reducer, rows, **kw):
    kw.setdefault("class_has_hierarchy", False)
    return reduce_answer(answer(local, rows), ROWS[local], reducer, **kw)


def refused(got, rule):
    assert isinstance(got, Refused), got
    assert got.rule == rule, got
    return got


EAC_ROWS = [{"program_id": "prog-1", "eac": 100.5, "cpi": 1.1, "value_unit": "USD"},
            {"program_id": "prog-2", "eac": 200, "cpi": 0.9, "value_unit": "USD"}]


# ---- the settings -----------------------------------------------------------------------------------

def test_the_four_settings_are_named_and_off_by_default(monkeypatch):
    assert SETTINGS == ["REDUCER_SUM", "REDUCER_AVERAGE", "REDUCER_RANK", "REDUCER_TOP_N"]
    for r in BUILT:
        assert reducer_enabled(r) is False
        got = refused(run("EstimateAtCompletion", r, EAC_ROWS, measure="eac", dimension="program_id",
                          contract_unit="USD", direction="descending", n=1), "off")
        assert got.detail == f"{setting_name(r)} is off"


def test_turning_one_on_turns_on_only_that_one(monkeypatch):
    on(monkeypatch, "sum")
    assert [reducer_enabled(r) for r in BUILT] == [True, False, False, False]
    assert isinstance(run("EstimateAtCompletion", "sum", EAC_ROWS, measure="eac", dimension="program_id",
                          contract_unit="USD"), Summed)
    refused(run("EstimateAtCompletion", "average", EAC_ROWS, measure="eac", dimension="program_id",
                contract_unit="USD"), "off")


@pytest.mark.parametrize("word, want", [("true", True), (" YES ", True), ("1", True), ("on", False), ("0", False),
                                        ("", False)])
def test_a_setting_is_on_only_for_true_one_or_yes(monkeypatch, word, want):
    monkeypatch.setenv("REDUCER_RANK", word)
    assert reducer_enabled("rank") is want


def test_a_reducer_that_is_not_built_is_refused_before_its_setting(monkeypatch):
    refused(run("EstimateAtCompletion", "difference", EAC_ROWS, measure="eac", dimension="program_id"), "not_built")


# ---- EstimateAtCompletion ---------------------------------------------------------------------------

def test_eac_sums_over_two_programs_and_averages(monkeypatch):
    on(monkeypatch, "sum", "average")
    got = run("EstimateAtCompletion", "sum", EAC_ROWS, measure="eac", dimension="program_id", contract_unit="USD")
    assert isinstance(got, Summed) and got.value == Decimal("300.5") and got.unit == "USD"
    assert got.additive_over == ()
    mean = run("EstimateAtCompletion", "average", EAC_ROWS, measure="eac", dimension="program_id",
               contract_unit="USD")
    assert isinstance(mean, Averaged) and mean.value == Decimal("150.25")


# ---- the currency is each row's own -----------------------------------------------------------------

def _eac(*units, key="value_unit"):
    return [{"program_id": f"prog-{i}", "eac": 100 - i, **({} if u is None else {key: u})}
            for i, u in enumerate(units, 1)]


def _money(reducer, rows, **kw):
    return run("EstimateAtCompletion", reducer, rows, measure="eac", dimension="program_id",
               direction="descending", n=1, **kw)


@pytest.mark.parametrize("contract_unit", [None, "USD"])
@pytest.mark.parametrize("reducer", BUILT)
def test_two_currencies_are_never_added_or_compared(monkeypatch, reducer, contract_unit):
    on(monkeypatch, reducer)
    got = refused(_money(reducer, _eac("USD", "EUR"), contract_unit=contract_unit), "unit")
    assert "EUR" in got.detail


@pytest.mark.parametrize("reducer", BUILT)
def test_the_rows_currency_is_the_answers_with_or_without_the_callers(monkeypatch, reducer):
    on(monkeypatch, reducer)
    for kw in ({}, {"contract_unit": "EUR"}):
        got = _money(reducer, _eac("EUR", "EUR"), **kw)
        assert not isinstance(got, Refused), got
        assert (got.unit if reducer in ("sum", "average") else got.entries[0].unit) == "EUR"


@pytest.mark.parametrize("contract_unit", [None, "USD"])
@pytest.mark.parametrize("units", [("USD", None), (None, None), ("USD", ""), ("USD", 5)])
@pytest.mark.parametrize("reducer", BUILT)
def test_a_row_that_states_no_currency_is_refused_and_never_given_one(monkeypatch, reducer, units, contract_unit):
    on(monkeypatch, reducer)
    refused(_money(reducer, _eac(*units), contract_unit=contract_unit), "unit_declared")


@pytest.mark.parametrize("reducer", BUILT)
def test_the_callers_currency_only_checks_the_rows(monkeypatch, reducer):
    on(monkeypatch, reducer)
    got = refused(_money(reducer, _eac("EUR", "EUR"), contract_unit="USD"), "unit")
    assert got.detail == "prog-1: the row is in EUR, not the expected USD"


def test_the_word_contract_is_not_a_currency(monkeypatch):
    on(monkeypatch, "sum")
    refused(_money("sum", _eac("contract", "contract")), "unit")


def test_a_series_whose_primary_measure_is_a_ratio_states_its_currency_as_amount_unit(monkeypatch):
    on(monkeypatch, "sum")
    rows = [{"period": f"2026-0{i}", "bcws": 10, "amount_unit": "USD"} for i in (1, 2)]
    got = run("PerformanceIndexSeries", "sum", rows, measure="bcws", dimension="period")
    assert isinstance(got, Summed) and (got.value, got.unit) == (Decimal("20"), "USD")
    rows[1]["amount_unit"] = "EUR"
    refused(run("PerformanceIndexSeries", "sum", rows, measure="bcws", dimension="period"), "unit")
    rows[1].update(amount_unit="USD", value_unit="EUR")
    got = refused(run("PerformanceIndexSeries", "sum", rows, measure="bcws", dimension="period"), "unit")
    assert got.detail == "2026-02: the row states two currencies ['EUR', 'USD']"


def test_a_measure_with_a_literal_unit_does_not_read_the_rows_currency(monkeypatch):
    """A cost row carries its money's currency beside its hours, so it is not every measure's unit."""
    on(monkeypatch, "rank")
    rows = [{"program_id": "p1", "cpi": 1.1, "value_unit": "USD"}, {"program_id": "p2", "cpi": 0.9}]
    got = run("EstimateAtCompletion", "rank", rows, measure="cpi", dimension="program_id", direction="ascending")
    assert isinstance(got, Ranked) and [(e.iri, e.unit) for e in got.entries] == [("p2", None), ("p1", None)]


def test_the_finance_engines_own_rows_state_the_currency(monkeypatch):
    """Every finance verb that answers in the contract's currency, run on its sample state."""
    from agent_fleet.finance_agent import measures
    from agent_fleet.finance_agent.seed import build_seed
    on(monkeypatch, "rank")
    state = build_seed()
    program = state.programs[0].program_id if isinstance(state.programs, (list, tuple)) else next(iter(state.programs))
    asked = {"fin_variance_analysis": ("VarianceDecomposition", "variance", "entity_id", {"variance_kind": "cost"}),
             "fin_eac_calculation": ("EstimateAtCompletion", "eac", "program_id", {"method": "CPI"}),
             "fin_eac_comparison": ("EstimateAtCompletionComparison", "eac", "method_label", {}),
             "fin_performance_indices": ("PerformanceIndexSeries", "bcws", "period", {}),
             "fin_burn_rate": ("BurnRateSeries", "burn", "period", {}),
             "fin_variance_drivers": ("VarianceDriverRanking", "contribution", "entity_id", {"variance_kind": "cost"})}
    money = {name for name, row in ROWS.items() if isinstance(row.measures, dict)
             and any(m.unit == "contract" for m in row.measures.values())}
    assert {name for name, *_ in asked.values()} == money
    for fn, (local, measure, dimension, slots) in asked.items():
        rows = getattr(measures, fn)(state, program_id=program, **slots)
        got = run(local, "rank", rows, measure=measure, dimension=dimension, direction="descending")
        assert isinstance(got, Ranked), (fn, got)
        assert {e.unit for e in got.entries} == {"USD"}, fn


def test_a_ratio_is_neither_summed_nor_averaged(monkeypatch):
    on(monkeypatch, "sum", "average")
    for r in ("sum", "average"):
        refused(run("EstimateAtCompletion", r, EAC_ROWS, measure="cpi", dimension="program_id"), "not_offered")


@pytest.mark.parametrize("reducer", BUILT)
def test_a_measure_the_row_does_not_declare_is_refused(monkeypatch, reducer):
    on(monkeypatch, reducer)
    # the rows carry the key with a figure, so only the row's declaration can refuse it
    rows = [{**r, "margin": 5} for r in EAC_ROWS]
    got = refused(run("EstimateAtCompletion", reducer, rows, measure="margin", dimension="program_id",
                      direction="descending", n=1), "not_offered")
    assert "declares no measure 'margin'" in got.detail


def test_a_dimension_that_is_not_in_the_grain_is_refused(monkeypatch):
    on(monkeypatch, "sum")
    refused(run("EstimateAtCompletion", "sum", EAC_ROWS, measure="eac", dimension="region"), "no_member_dimension")
    refused(run("ChangeLog", "sum", [], measure="x", dimension="program_id"), "no_member_dimension")


# ---- EstimateAtCompletionComparison -----------------------------------------------------------------

def _comparison(*methods):
    return [{"program_id": p, "method_label": m, "eac": v, "value_unit": "USD"} for m in methods
            for p, v in (("prog-1", 10), ("prog-2", 20))]


def test_a_total_over_two_methods_is_not_pinned_and_over_one_it_answers(monkeypatch):
    on(monkeypatch, "sum")
    kw = dict(measure="eac", dimension="program_id", contract_unit="USD")
    got = refused(run("EstimateAtCompletionComparison", "sum", _comparison("CPI", "SPI", "Mean"), **kw), "not_pinned")
    assert got.detail == "the rows hold 3 values of method_label; keep one before reducing"
    one = run("EstimateAtCompletionComparison", "sum", _comparison("CPI"), **kw)
    assert isinstance(one, Summed) and one.value == Decimal("30")


@pytest.mark.parametrize("lost", ["all", "one", "empty"])
def test_a_column_the_rows_have_lost_is_not_one_value(monkeypatch, lost):
    """Nothing then shows that the rows share a method."""
    on(monkeypatch, "sum")
    rows = _comparison("CPI")
    for r in (rows if lost != "one" else rows[:1]):
        r.pop("method_label")
        if lost == "empty":
            r["method_label"] = ""
    got = refused(run("EstimateAtCompletionComparison", "sum", rows, measure="eac", dimension="program_id"),
                  "not_pinned")
    assert got.detail == "a row has no method_label; nothing shows the rows share one"


# ---- BurnRateSeries ---------------------------------------------------------------------------------

def test_burn_sums_over_the_periods_but_the_running_total_does_not(monkeypatch):
    on(monkeypatch, "sum")
    rows = [{"period": "2026-01", "burn": 5, "cum_burn": 5, "value_unit": "USD"},
            {"period": "2026-02", "burn": 7, "cum_burn": 12, "value_unit": "USD"}]
    got = run("BurnRateSeries", "sum", rows, measure="burn", dimension="period", contract_unit="USD")
    assert isinstance(got, Summed) and got.value == Decimal("12")
    refused(run("BurnRateSeries", "sum", rows, measure="cum_burn", dimension="period", contract_unit="USD"),
            "not_offered")


# ---- PeriodCostSeries -------------------------------------------------------------------------------

def test_the_costliest_quarter_ranks_first_and_a_period_attribute_is_not_summed(monkeypatch):
    on(monkeypatch, "rank", "sum")
    rows = [{"period": f"FY26Q{q}", "total": v} for q, v in ((1, 1000000), (2, 1300000), (3, 5050000), (4, 5200000))]
    got = run("PeriodCostSeries", "rank", rows, measure="total", dimension="period", direction="descending")
    assert isinstance(got, Ranked)
    assert [(e.position, e.iri, e.value) for e in got.entries] == [
        (1, "FY26Q4", Decimal("5200000")), (2, "FY26Q3", Decimal("5050000")),
        (3, "FY26Q2", Decimal("1300000")), (4, "FY26Q1", Decimal("1000000"))]
    assert got.entries[0].unit == "USD"
    refused(run("PeriodCostSeries", "sum", rows, measure="total", dimension="period"), "not_offered")


# ---- FailureRecordSet -------------------------------------------------------------------------------

def test_failure_modes_are_ranked_by_an_attribute_identity(monkeypatch):
    on(monkeypatch, "top_n")
    rows = [{"entity_id": "bearing", "contribution": 4}, {"entity_id": "seal", "contribution": 9},
            {"entity_id": "valve", "contribution": 2}]
    got = run("FailureRecordSet", "top_n", rows, measure="contribution", dimension="entity_id",
              direction="descending", n=2)
    assert isinstance(got, TopN) and [e.iri for e in got.entries] == ["seal", "bearing"]
    assert got.label == "2 of 3 by Failures, highest first"
    over = run("FailureRecordSet", "top_n", rows, measure="contribution", dimension="entity_id",
               direction="descending", n=11)
    refused(over, "over_max_n")


def test_a_failure_row_with_no_entity_is_refused_not_dropped(monkeypatch):
    on(monkeypatch, "top_n")
    rows = [{"entity_id": "seal", "contribution": 9}, {"contribution": 40}]
    refused(run("FailureRecordSet", "top_n", rows, measure="contribution", dimension="entity_id",
                direction="descending", n=1), "no_member_identity")


def test_a_top_n_with_no_direction_is_refused(monkeypatch):
    on(monkeypatch, "top_n")
    rows = [{"entity_id": "seal", "contribution": 9}]
    refused(run("FailureRecordSet", "top_n", rows, measure="contribution", dimension="entity_id", n=1),
            "no_direction")


# ---- ConstraintViolationSet -------------------------------------------------------------------------

def _violations():
    """The planning engine's own rows: two dependencies that are short, and one it cannot evaluate."""
    from agent_fleet.planning_agent.entities import Dependency
    from agent_fleet.planning_agent.measures import plan_dependency_violations
    from agent_fleet.planning_agent.state import PlanStore
    from agent_fleet.planning_agent.seed import build_seed
    plan = PlanStore(build_seed()).resolve("baseline")
    return plan_dependency_violations(replace(plan, dependencies=[
        Dependency("D-short", "project", "P1", "project", "P2", "SS", 4000),
        Dependency("D-shorter", "project", "P1", "project", "P2", "SS", 5000),
        Dependency("D-open", "project", "P1", "project", "NOPE", "FS", 0)]))


@pytest.mark.parametrize("reducer", ["rank", "top_n"])
def test_a_dependency_the_engine_cannot_evaluate_is_listed_apart_with_its_reason(monkeypatch, reducer):
    on(monkeypatch, reducer)
    rows = _violations()
    assert [r["dependency_id"] for r in rows if "shortfall_days" not in r] == ["D-open"]
    got = run("ConstraintViolationSet", reducer, rows, measure="shortfall_days", dimension="dependency_id",
              direction="descending", n=1)
    assert isinstance(got, Ranked if reducer == "rank" else TopN), got
    assert [e.iri for e in got.entries] == ["D-shorter", "D-short"][:2 if reducer == "rank" else 1]
    assert got.without_figure == (("D-open", "P1 or NOPE has no planned interval"),)
    assert got.label.endswith("1 of 3 has no figure and is not ranked")


def test_a_missing_figure_is_listed_apart_only_when_the_engine_says_why(monkeypatch):
    on(monkeypatch, "rank")
    kw = dict(measure="shortfall_days", dimension="dependency_id", direction="descending")
    for change in ({"unresolvable": False}, {"reason": ""}, {"reason": None}):
        refused(run("ConstraintViolationSet", "rank", [dict(r, **change) if "shortfall_days" not in r else r
                                                       for r in _violations()], **kw), "measure_missing")


@pytest.mark.parametrize("reducer", ["sum", "average"])
def test_a_sum_or_average_still_refuses_a_row_the_engine_cannot_evaluate(monkeypatch, reducer):
    on(monkeypatch, reducer)
    rows = EAC_ROWS + [{"program_id": "prog-3", "unresolvable": True, "reason": "no baseline"}]
    refused(run("EstimateAtCompletion", reducer, rows, measure="eac", dimension="program_id"), "measure_missing")


def test_an_undefined_figure_is_listed_apart_with_its_text(monkeypatch):
    on(monkeypatch, "rank")
    for undefined in ("no work performed", {"reason": "no work performed"}):
        rows = EAC_ROWS + [{"program_id": "prog-3", "eac": None, "undefined": undefined}]
        got = run("EstimateAtCompletion", "rank", rows, measure="eac", dimension="program_id",
                  direction="ascending")
        assert [e.iri for e in got.entries] == ["prog-1", "prog-2"]
        assert got.without_figure == (("prog-3", "no work performed"),)


# ---- FundingStatusGrid ------------------------------------------------------------------------------

def test_funding_lines_across_two_periods_are_not_pinned_and_top_n_has_no_max_n(monkeypatch):
    on(monkeypatch, "sum", "top_n")
    rows = [{"line_id": line, "period": per, "authorized": 10}
            for per in ("2026-01", "2026-02") for line in ("L1", "L2")]
    refused(run("FundingStatusGrid", "sum", rows, measure="authorized", dimension="line_id"), "not_pinned")
    got = refused(run("FundingStatusGrid", "top_n", rows, measure="authorized", dimension="line_id",
                      direction="descending", n=1), "not_offered")
    assert "max_n" in got.detail
    one = run("FundingStatusGrid", "sum", [r for r in rows if r["period"] == "2026-01"], measure="authorized",
              dimension="line_id")
    assert isinstance(one, Summed) and one.value == Decimal("20") and one.unit == "USD"


# ---- the answer itself ------------------------------------------------------------------------------

def test_the_wrong_output_a_missing_measure_and_missing_rows_are_refused(monkeypatch):
    on(monkeypatch, "sum")
    kw = dict(measure="eac", dimension="program_id", contract_unit="USD", class_has_hierarchy=False)
    row = ROWS["EstimateAtCompletion"]
    refused(reduce_answer(answer("BurnRateSeries", EAC_ROWS), row, "sum", **kw), "wrong_output")
    refused(reduce_answer({"rows": EAC_ROWS}, row, "sum", **kw), "wrong_output")
    refused(reduce_answer({"output_uri": row.output}, row, "sum", **kw), "no_rows")
    refused(reduce_answer({"output_uri": row.output, "rows": "none"}, row, "sum", **kw), "no_rows")
    refused(run("EstimateAtCompletion", "sum", [{"program_id": "p1"}, {"program_id": "p2", "eac": 1}],
                measure="eac", dimension="program_id", contract_unit="USD"), "measure_missing")
    # a key present with None is a member with no figure, which a sum refuses
    refused(run("EstimateAtCompletion", "sum", [{"program_id": "p1", "eac": None}, EAC_ROWS[0]],
                measure="eac", dimension="program_id", contract_unit="USD"), "member_failed")


@pytest.mark.parametrize("reducer", ["sum", "average"])
def test_a_hierarchy_reaches_the_reducer(monkeypatch, reducer):
    on(monkeypatch, reducer)
    kw = dict(measure="eac", dimension="program_id", contract_unit="USD", class_has_hierarchy=True)
    refused(run("EstimateAtCompletion", reducer, EAC_ROWS, **kw), "hierarchy")
    refused(run("EstimateAtCompletion", reducer, EAC_ROWS, ancestors={"prog-2": frozenset({"prog-1"})}, **kw),
            "overlap")
    assert not isinstance(run("EstimateAtCompletion", reducer, EAC_ROWS, ancestors={}, **kw), Refused)


def test_a_measure_additive_over_the_subject_is_not_summed_over_an_attribute(monkeypatch):
    """Its offer is over the subjects asked about, not over the periods in the rows."""
    on(monkeypatch, "sum")
    shipped = ROWS["PeriodCostSeries"]
    row = replace(shipped, measures={"total": replace(shipped.measures["total"], additive_over=("subject",))})
    got = refused(reduce_answer(answer("PeriodCostSeries", [{"period": "FY26Q1", "total": 1}]), row, "sum",
                                measure="total", dimension="period", class_has_hierarchy=False), "not_offered")
    assert got.detail.startswith("'period' does not refer to a class")


def test_two_values_that_compare_equal_are_still_two(monkeypatch):
    on(monkeypatch, "sum")
    rows = [{"program_id": "p1", "method_label": 1, "eac": 1, "value_unit": "USD"},
            {"program_id": "p2", "method_label": True, "eac": 2, "value_unit": "USD"}]
    refused(run("EstimateAtCompletionComparison", "sum", rows, measure="eac", dimension="program_id",
                contract_unit="USD"), "not_pinned")


def test_a_row_with_its_measures_per_row_has_nothing_to_rank(monkeypatch):
    on(monkeypatch, "rank")
    got = refused(run("DeclaredMeasureSeries", "rank", [{"period": "2026-01", "x": 1}], measure="x",
                      dimension="period", direction="ascending"), "not_offered")
    assert "per row" in got.detail


def test_class_has_hierarchy_has_no_default():
    with pytest.raises(TypeError):
        reduce_answer(answer("EstimateAtCompletion", EAC_ROWS), ROWS["EstimateAtCompletion"], "sum",
                      measure="eac", dimension="program_id")
