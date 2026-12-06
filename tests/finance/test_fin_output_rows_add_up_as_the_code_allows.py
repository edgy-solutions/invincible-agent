"""Every fin output row's measures add up over exactly what the code that emits them allows.

`additive_over` tells a consumer which grain columns a measure may be summed across. Narrowing it
only withholds a total; WIDENING it lets a card add up figures whose sum means nothing (a running
total over periods, an authorization repeated in every period, the same budget on every EAC method's
row). So each declaration is pinned here, beside the reason the producing code gives, and a change to
any row's `additive_over` must change this table and say why. The planning rows have the same table
(`tests/planning/test_planning_output_rows_match_the_verbs.py`, `_ADDITIVE`).
"""
from __future__ import annotations

from pathlib import Path

from agent_fleet.finance_agent import measures
from agent_fleet.utils import output_rows as orows

SHIPPED = Path(__file__).resolve().parents[2] / "policy" / "outputs"

_PERIOD_AMOUNT = "an amount for that one period (`_totals_exact` over the period); periods add"
_RUNNING = "a running total to date; summed over periods it counts each period again"
_RATIO = "a ratio"
_PROGRAM_TOTAL = "the program's total over the window; programs are disjoint, so they add"
_EAC = ("the program's estimate (eac_formulas); a sum over programs is the bottom-up rollup, not the "
        "estimate of the summed inputs under a CPI method")
_ONE_PER_METHOD = ("one value per method for one program; methods are alternative forecasts, never "
                   "added over method_label")
_REPEATED = ("the program's figure repeated on every method's row; over method_label it would count "
             "it once per method")
_POSITION = ("a position to date for one funding line, repeated or rising over periods; lines add, "
             "periods do not")
_FLOORED = ("max(0, ...) per line (funding_grid): a sum over lines totals each line's own amount, "
            "and lines do not offset, as one appropriation cannot cover another")
_TREE = ("a node of the decomposition tree; the records mix program, control-account and work-package "
         "levels and a parent contains its children, so no sum over entity_id is meaningful")
_DRIVER = ("one member of ONE level (control account or work package), each over a disjoint set of "
           "work packages; contribution is bcwp - acwp or bcwp - bcws, linear, so members add")

_ADDITIVE: dict[tuple[str, str], tuple[list[str], str]] = {
    ("BurnRateSeries", "burn"): (["period"], "ACWP of that one period (burn_series)"),
    ("BurnRateSeries", "planned"): (["period"], "BCWS of that one period (burn_series)"),
    ("BurnRateSeries", "cum_burn"): ([], _RUNNING),
    ("BurnRateSeries", "cum_planned"): ([], _RUNNING),
    ("BurnRateSeries", "trailing_rate"): ([], "the mean of the last burns, a rate"),
    ("BurnRateSeries", "runway_periods"): ([], "(BAC - cum_burn) / trailing_rate, a count of periods ahead"),

    ("EstimateAtCompletion", "eac"): (["program_id"], _EAC),
    ("EstimateAtCompletion", "vac"): (["program_id"], "bac - eac, linear in eac"),
    ("EstimateAtCompletion", "etc"): (["program_id"], "eac - acwp, linear in eac"),
    ("EstimateAtCompletion", "bac"): (["program_id"], "the program's budget at completion"),
    ("EstimateAtCompletion", "bcws"): (["program_id"], _PROGRAM_TOTAL),
    ("EstimateAtCompletion", "bcwp"): (["program_id"], _PROGRAM_TOTAL),
    ("EstimateAtCompletion", "acwp"): (["program_id"], _PROGRAM_TOTAL),
    ("EstimateAtCompletion", "cpi"): ([], _RATIO),
    ("EstimateAtCompletion", "spi"): ([], _RATIO),
    ("EstimateAtCompletion", "percent_complete"): ([], _RATIO),

    ("EstimateAtCompletionComparison", "eac"): (["program_id"], _ONE_PER_METHOD),
    ("EstimateAtCompletionComparison", "value"): (["program_id"], _ONE_PER_METHOD),
    ("EstimateAtCompletionComparison", "vac"): (["program_id"], _ONE_PER_METHOD),
    ("EstimateAtCompletionComparison", "etc"): (["program_id"], _ONE_PER_METHOD),
    ("EstimateAtCompletionComparison", "bac"): (["program_id"], _REPEATED),
    ("EstimateAtCompletionComparison", "bcws"): (["program_id"], _REPEATED),
    ("EstimateAtCompletionComparison", "bcwp"): (["program_id"], _REPEATED),
    ("EstimateAtCompletionComparison", "acwp"): (["program_id"], _REPEATED),
    ("EstimateAtCompletionComparison", "cpi"): ([], _RATIO),
    ("EstimateAtCompletionComparison", "spi"): ([], _RATIO),
    ("EstimateAtCompletionComparison", "percent_complete"): ([], _RATIO),

    ("FundingStatusGrid", "authorized"): (["line_id"], "one authorization per line, on every period; " + _POSITION),
    ("FundingStatusGrid", "required"): (["line_id"], "the line's authorization under its planning name; " + _POSITION),
    ("FundingStatusGrid", "obligated"): (["line_id"], _POSITION),
    ("FundingStatusGrid", "committed"): (["line_id"], "obligated under its planning name; " + _POSITION),
    ("FundingStatusGrid", "expended"): (["line_id"], _POSITION),
    ("FundingStatusGrid", "secured"): (["line_id"], "expended under its planning name; " + _POSITION),
    ("FundingStatusGrid", "gap"): (["line_id"], "authorized - obligated, signed, linear in positions"),
    ("FundingStatusGrid", "unobligated_balance"): (["line_id"], "authorized - obligated, signed, linear in positions"),
    ("FundingStatusGrid", "unexpended_balance"): (["line_id"], "obligated - expended, signed, linear in positions"),
    ("FundingStatusGrid", "shortfall"): (["line_id"], "authorized - obligated, " + _FLOORED),
    ("FundingStatusGrid", "at_risk"): (["line_id"], "authorized - expended, " + _FLOORED),

    ("PerformanceIndexSeries", "bcws"): (["period"], _PERIOD_AMOUNT),
    ("PerformanceIndexSeries", "bcwp"): (["period"], _PERIOD_AMOUNT),
    ("PerformanceIndexSeries", "acwp"): (["period"], _PERIOD_AMOUNT),
    ("PerformanceIndexSeries", "cost_variance"): (["period"], "bcwp - acwp of the period, linear"),
    ("PerformanceIndexSeries", "schedule_variance"): (["period"], "bcwp - bcws of the period, linear"),
    ("PerformanceIndexSeries", "cum_bcws"): ([], _RUNNING),
    ("PerformanceIndexSeries", "cum_bcwp"): ([], _RUNNING),
    ("PerformanceIndexSeries", "cum_acwp"): ([], _RUNNING),
    ("PerformanceIndexSeries", "cpi"): ([], _RATIO),
    ("PerformanceIndexSeries", "spi"): ([], _RATIO),
    ("PerformanceIndexSeries", "cum_cpi"): ([], _RATIO),
    ("PerformanceIndexSeries", "cum_spi"): ([], _RATIO),

    ("VarianceDecomposition", "variance"): ([], _TREE),
    ("VarianceDecomposition", "residual"): ([], "the net of a node's immaterial children; " + _TREE),
    ("VarianceDecomposition", "bcws"): ([], _TREE),
    ("VarianceDecomposition", "bcwp"): ([], _TREE),
    ("VarianceDecomposition", "acwp"): ([], _TREE),
    ("VarianceDecomposition", "share_of_root"): ([], _RATIO),

    ("VarianceDriverRanking", "contribution"): (["entity_id"], _DRIVER),
    ("VarianceDriverRanking", "value"): (["entity_id"], "the contribution again; " + _DRIVER),
    ("VarianceDriverRanking", "bcws"): (["entity_id"], _DRIVER),
    ("VarianceDriverRanking", "bcwp"): (["entity_id"], _DRIVER),
    ("VarianceDriverRanking", "acwp"): (["entity_id"], _DRIVER),
    ("VarianceDriverRanking", "variance_total"): ([], "the level's whole total, repeated on every member's row"),
    ("VarianceDriverRanking", "share_of_total"): ([], _RATIO),
}


def _declared() -> dict[tuple[str, str], list[str]]:
    outputs = set(measures.OUTPUT_URI.values())
    return {(uri.split("#")[1], key): list(m.additive_over)
            for uri, row in orows.load_output_rows(SHIPPED).items()
            if uri in outputs and isinstance(row.measures, dict)
            for key, m in row.measures.items()}


def test_every_fin_measure_adds_up_over_exactly_what_the_code_allows():
    assert _declared() == {k: v[0] for k, v in _ADDITIVE.items()}


def test_every_entry_names_its_reason():
    assert all(reason.strip() for _, reason in _ADDITIVE.values())


def test_a_measure_adds_up_only_over_its_own_grain():
    outputs = set(measures.OUTPUT_URI.values())
    for uri, row in orows.load_output_rows(SHIPPED).items():
        if uri in outputs and isinstance(row.measures, dict):
            for key, m in row.measures.items():
                assert set(m.additive_over) <= set(row.grain), (uri, key)


def test_the_table_reaches_every_fin_output_that_declares_measures():
    # control: the comparison is not vacuous; each output class that declares a measure has a row here
    classes = {cls for cls, _ in _ADDITIVE}
    assert classes == {"BurnRateSeries", "EstimateAtCompletion", "EstimateAtCompletionComparison",
                       "FundingStatusGrid", "PerformanceIndexSeries", "VarianceDecomposition",
                       "VarianceDriverRanking"}
    assert {cls for cls, _ in _declared()} == classes
