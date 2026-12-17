"""The `average` reducer's declaration row, its loader and its offer-time predicate (item 4b)."""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest
import yaml

from agent_fleet.utils import reducers
from agent_fleet.utils.output_rows import Dimension, Measure, OutputRow, load_output_rows
from agent_fleet.utils.reducers import (FUNCTIONS, NotOffered, Offer, average_offer, load_reducers,
                                         sum_applies)

ROWS = load_output_rows()
FIN = "http://invincible-agent/fin#"
GOOD = {"name": "average", "function": "average", "operands": "one_measure_over_a_set",
        "applies_when": "sum_applies", "result_unit": "measure", "result_additive_over": []}
COUNT = {"name": "count", "function": "count", "operands": "members_of_a_set",
         "applies_when": "always", "result_unit": "count", "result_additive_over": []}


def _write(tmp_path: Path, body: dict, stem: str = "average") -> Path:
    (tmp_path / f"{stem}.yaml").write_text(yaml.safe_dump(body), encoding="utf-8")
    return tmp_path


def _ship_the_rest(directory: Path) -> None:
    """The loader wants a row for every function: copy the shipped rows of the other three reducers."""
    for stem in ("sum", "rank", "top_n"):
        shutil.copy(reducers.reducers_dir() / f"{stem}.yaml", directory / f"{stem}.yaml")


def _set_classes(row) -> list[str]:
    specs = list(row.dimensions.values()) + ([row.period] if row.period is not None else [])
    return sorted({s.refers_to[1] for s in specs if s.refers_to[0] == "class"})


ALL_CLASSES = sorted({c for r in ROWS.values() for c in _set_classes(r)})


def _cases():
    for uri, row in ROWS.items():
        if row.measures == "per_row" or not isinstance(row.measures, dict):
            continue
        for key in row.measures:
            for cls in _set_classes(row):
                yield pytest.param(row, key, cls, id=f"{uri.split('#')[1]}-{key}-{cls.split('#')[1]}")


# ---- the shipped row and the loader ---------------------------------------------------------------

def test_the_shipped_row_loads_and_functions_match_it():
    rows = load_reducers()
    assert set(rows) == set(FUNCTIONS) == {"average", "count", "sum", "rank", "top_n"}
    assert rows["average"].result_additive_over == []


@pytest.mark.parametrize("bad, reason", [
    ({**GOOD, "extra": 1}, "unknown key"),
    ({k: v for k, v in GOOD.items() if k != "operands"}, "missing key"),
    ({**GOOD, "name": "mean"}, "file stem"),
    ({**GOOD, "function": "median"}, "names no function"),
    ({**GOOD, "operands": "two_figures"}, "operands"),
    ({**GOOD, "applies_when": "sometimes"}, "applies_when"),
    ({**GOOD, "result_unit": "percent"}, "result_unit"),
    ({**GOOD, "result_additive_over": "none"}, "not a list"),
])
def test_the_loader_refuses_a_bad_row_and_loads_the_control(tmp_path, bad, reason):
    control = tmp_path / "control"
    control.mkdir()
    _write(control, GOOD)
    _write(control, COUNT, "count")
    _ship_the_rest(control)
    assert "average" in load_reducers(control)
    broken = tmp_path / "broken"
    broken.mkdir()
    _write(broken, bad)
    _write(broken, COUNT, "count")
    _ship_the_rest(broken)
    with pytest.raises(ValueError) as err:
        load_reducers(broken)
    assert reason in str(err.value) and "average.yaml" in str(err.value)


def test_a_function_with_no_row_is_refused(monkeypatch):
    load_reducers()  # control: loads as shipped
    monkeypatch.setitem(FUNCTIONS, "median", lambda *a, **k: None)
    with pytest.raises(ValueError, match="'median' has no row"):
        load_reducers()


def test_the_directory_is_read_from_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("REDUCERS_DIR", str(tmp_path / "missing"))
    with pytest.raises(ValueError, match="not a directory"):
        reducers.reducers_dir()
    monkeypatch.setenv("REDUCERS_DIR", str(tmp_path))
    assert reducers.reducers_dir() == tmp_path


# ---- A1: average is offered exactly where sum applies ---------------------------------------------

@pytest.mark.parametrize("row, key, cls", list(_cases()))
def test_average_is_offered_exactly_where_sum_applies(row, key, cls):
    assert isinstance(average_offer(row, key, cls), Offer) == isinstance(sum_applies(row, key, cls), str)
    if row.measures[key].rolls_up is not None:
        assert isinstance(average_offer(row, key, cls), NotOffered)


def test_the_population_is_not_empty():
    assert len(list(_cases())) > len(GOLDEN)


# ---- the offered set, written from the rows -------------------------------------------------------

_EAC_KEYS = ["eac", "vac", "etc", "bac", "bcws", "bcwp", "acwp"]
GOLDEN = sorted(
    # EstimateAtCompletion (grain program_id): the seven money measures declare additive_over [program_id].
    [("EstimateAtCompletion", k, FIN + "Program", "program_id") for k in _EAC_KEYS]
    # EstimateAtCompletionComparison (grain program_id, method_label): the same seven (`value` is the wire alias of `eac`, not a measure).
    + [("EstimateAtCompletionComparison", k, FIN + "Program", "program_id") for k in _EAC_KEYS]
    # FundingStatusGrid (grain line_id, period): additive over line_id only; shortfall and at_risk are not.
    + [("FundingStatusGrid", k, FIN + "FundingLine", "line_id")
       for k in ["authorized", "obligated", "expended", "unobligated_balance", "unexpended_balance"]]
    # The flows of the two series, additive over period; the cumulative stocks and ratios are not.
    + [("BurnRateSeries", k, FIN + "FiscalPeriod", "period") for k in ["burn", "planned"]]
    + [("PerformanceIndexSeries", k, FIN + "FiscalPeriod", "period")
       for k in ["bcws", "bcwp", "acwp", "cost_variance", "schedule_variance"]]
)


def test_the_offered_set_is_the_golden_list():
    offered = sorted(
        (uri.split("#")[1], key, cls, o.dimension)
        for uri, row in ROWS.items() if isinstance(row.measures, dict)
        for key in row.measures for cls in ALL_CLASSES  # every class against every row, ones the row never names too
        for o in [average_offer(row, key, cls)] if isinstance(o, Offer))
    assert offered == GOLDEN


# ---- A2, flag 2, flag 15 --------------------------------------------------------------------------

_EIGHT = [("EstimateAtCompletion", k) for k in ("cpi", "spi", "percent_complete")] \
    + [("EstimateAtCompletionComparison", k) for k in ("cpi", "spi", "percent_complete")] \
    + [("PerformanceIndexSeries", k) for k in ("cpi", "spi")]
_RATIOS = ("cpi", "spi", "percent_complete", "cum_cpi", "cum_spi", "share_of_root", "share_of_total")


@pytest.mark.parametrize("local, key", _EIGHT)
def test_a_roll_up_measure_is_never_averaged(local, key):
    row = ROWS[next(u for u in ROWS if u.endswith("#" + local))]
    for cls in _set_classes(row):
        got = average_offer(row, key, cls)
        assert isinstance(got, NotOffered) and "never averaged" in got.reason


def _offers():
    for uri, row in ROWS.items():
        if isinstance(row.measures, dict):
            for key in row.measures:
                for cls in _set_classes(row):
                    got = average_offer(row, key, cls)
                    if isinstance(got, Offer):
                        yield row, key, got


def test_no_offer_averages_a_ratio():
    for row, key, got in _offers():
        assert key not in _RATIOS
        assert not any(r in got.text for r in _RATIOS)


def test_an_attribute_or_value_dimension_is_never_the_member_dimension():
    seen = 0
    for row in ROWS.values():
        loose = {n for n, d in row.dimensions.items() if d.refers_to[0] in ("attribute", "value")}
        if loose:
            seen += 1
        for key in (row.measures if isinstance(row.measures, dict) else {}):
            for cls in ALL_CLASSES:
                got = average_offer(row, key, cls)
                if isinstance(got, Offer):
                    assert got.dimension not in loose
    assert seen > 0  # the control: such rows exist


def test_the_offer_text_uses_the_label_not_the_key():
    count = 0
    for row, key, got in _offers():
        count += 1
        label = row.measures[key].label
        assert label in got.text
        assert key == label or key not in got.text.replace(label, "")
    assert count == len(GOLDEN)


def _two_programs(second: str) -> OutputRow:
    """A synthetic row whose grain has two dimensions; `second` is the class the second one refers to."""
    return OutputRow(output=FIN + "Synthetic", grain=("from_program", "to_program"),
                     dimensions={"from_program": Dimension("From", ("class", FIN + "Program")),
                                 "to_program": Dimension("To", ("class", second))},
                     measures={"amount": Measure("Amount", "contract", ("from_program", "to_program"))},
                     source="synthetic")


def test_two_grain_dimensions_referring_to_the_set_class_are_refused_naming_both():
    got = average_offer(_two_programs(FIN + "Program"), "amount", FIN + "Program")
    assert isinstance(got, NotOffered) and "more than one grain dimension" in got.reason
    assert "from_program" in got.reason and "to_program" in got.reason
    control = average_offer(_two_programs(FIN + "Contract"), "amount", FIN + "Program")
    assert isinstance(control, Offer) and control.dimension == "from_program"


def test_the_image_ships_the_reducers():
    """Without the COPY the image declares no reducer, and the loader's /app fallback finds nothing."""
    dockerfile = (Path(__file__).resolve().parents[1] / ".github" / "docker" / "Dockerfile.agent").read_text(encoding="utf-8")
    assert "COPY policy/reducers/ /app/policy/reducers/" in dockerfile.splitlines()
