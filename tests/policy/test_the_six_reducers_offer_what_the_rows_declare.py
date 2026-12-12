"""The offered set of the six reducers over every declared output row, as one golden file (X3).

The test list for the six reducers (74, 2026-12-07; rulings of 2026-12-08 recorded in it) asks for a
parametrised check over `load_output_rows()` that holds all 36 rows × 6 reducers, so that a changed
declaration shows as one diff line. `goldens/reducer_offers.txt` is that file, one line per decision:

    <row> | <measure, or * for the row> | <reducer>[ over <member dimension>] | offered / refused: <why>

Where a reducer is built, its line comes from the code: `sum` from `reducers.sum_applies`, `average`
from `reducers.average_offer` and `count` from `reducers.count_offer` (C1: offered for every row,
measures or none). Where it is not built yet, its line comes from the test list's rule, and the rule is
written once, below:

- `rank` (R1): offered for every measure of a row that declares measures. The units' literal is a
  run-time check, not an offer-time one.
- `top_n` (T1, T2, ruled 2026-12-08): offered for every measure of a row that declares `max_n`, and
  refused on any row that does not.
- `difference` (D1): offered for every measure. Its two operands' unit is a run-time check.

When `rank`, `top_n` or `difference` lands in `agent_fleet/utils/reducers.py`, its rule here is
replaced by the code's predicate, and the golden must not move.

`sum` and `average` are asked once per candidate member dimension: each grain dimension (the period
too) whose `refers_to` is a class, with that class as the set's, and the reserved `subject` (flag 1,
ruled 2026-12-08), with a class that no row names. A `per_row` row's measures are declared elsewhere
(`policy/measures/`), so it gets one line per reducer saying so (flag 17).

To regenerate after a reviewed change of declaration: run this file as a script with `--write`
(`PYTHONPATH=. uv run python tests/policy/test_the_six_reducers_offer_what_the_rows_declare.py --write`), then read
the diff line by line before staging it.
"""
from __future__ import annotations

import difflib
import sys
from pathlib import Path

import pytest
import yaml

from agent_fleet.utils.output_rows import PER_ROW, SUBJECT, OutputRow, load_output_rows, rollup_dimensions
from agent_fleet.utils.reducers import (NotOffered, Offer, average_offer, count_offer, member_dimension,
                                         sum_applies)

GOLDEN = Path(__file__).parent / "goldens" / "reducer_offers.txt"
REDUCERS = ("count", "sum", "average", "rank", "top_n", "difference")
#: A class no output row refers to: the set the answer was asked about, when the row's grain has none.
NO_ROW_NAMES_IT = "http://invincible-agent/test#NoRowNamesThisClass"


def _local(row: OutputRow) -> str:
    return row.output.split("#", 1)[1]


def _members(row: OutputRow) -> list[tuple[str, str]]:
    """(member dimension, the set's class) for every candidate: class-valued grain names, then `subject`."""
    out: list[tuple[str, str]] = []
    if isinstance(row.grain, tuple):
        for name in row.grain:
            spec = row.period if name == "period" else row.dimensions.get(name)
            if spec is not None and spec.refers_to[0] == "class":
                out.append((name, spec.refers_to[1]))
    out.append((SUBJECT, NO_ROW_NAMES_IT))
    return out


def _verdict(got: object) -> str:
    if isinstance(got, NotOffered):
        return f"refused: {got.reason}"
    return "offered"


def lines_for(row: OutputRow) -> list[str]:
    name = _local(row)
    out = [f"{name} | * | count | {_verdict(count_offer(row))}"]
    if row.measures == PER_ROW:
        out += [f"{name} | * | {r} | per row: each measure's own declaration in policy/measures decides (flag 17)"
                for r in REDUCERS[1:]]
        return out
    if not row.measures:
        out += [f"{name} | * | {r} | refused: the row declares no measures" for r in REDUCERS[1:]]
        return out
    for key in sorted(row.measures):
        for dim, cls in _members(row):
            got = sum_applies(row, key, cls)
            out.append(f"{name} | {key} | sum over {dim} | {_verdict(got)}")
        for dim, cls in _members(row):
            got = average_offer(row, key, cls)
            out.append(f"{name} | {key} | average over {dim} | {_verdict(got)}")
        out.append(f"{name} | {key} | rank | offered")
        out.append(f"{name} | {key} | top_n | " + (f"offered, N up to {row.max_n}" if row.max_n is not None
                                                     else "refused: the row declares no max_n"))
        out.append(f"{name} | {key} | difference | offered")
    return out


def offered_set(rows: dict[str, OutputRow]) -> str:
    lines = [line for row in sorted(rows.values(), key=_local) for line in lines_for(row)]
    return "\n".join(lines) + "\n"


ROWS = load_output_rows()


# ---- X3: the golden -------------------------------------------------------------------------------

def test_the_offered_set_of_all_36_rows_is_the_golden_file():
    want = GOLDEN.read_text(encoding="utf-8")
    got = offered_set(ROWS)
    if got != want:
        diff = "".join(difflib.unified_diff(want.splitlines(True), got.splitlines(True),
                                            "golden", "the rows today", n=0))
        pytest.fail(f"the offered set moved; read each line, then regenerate (see the module docstring):\n{diff}")


def test_the_golden_covers_every_row_and_every_reducer():
    assert len(ROWS) == 36
    seen: dict[str, set[str]] = {}
    for line in GOLDEN.read_text(encoding="utf-8").splitlines():
        row, _measure, decision, _verdict_text = line.split(" | ", 3)
        seen.setdefault(row, set()).add(decision.split(" over ", 1)[0])
    assert seen == {_local(r): set(REDUCERS) for r in ROWS.values()}  # every row asked of all six
    counted = {line.split(" | ")[0] for line in GOLDEN.read_text(encoding="utf-8").splitlines()
               if line.endswith(" | * | count | offered")}
    assert counted == set(seen)  # C1: count on all 36


def test_a_measure_line_is_asked_of_the_code_not_restated():
    """The sum and average lines are the code's: a refusal's reason is the code's own text."""
    text = GOLDEN.read_text(encoding="utf-8")
    eac = next(r for r in ROWS.values() if _local(r) == "EstimateAtCompletion")
    assert "EstimateAtCompletion | eac | sum over program_id | offered" in text
    assert f"EstimateAtCompletion | cpi | average over program_id | {_verdict(average_offer(eac, 'cpi', eac.dimensions['program_id'].refers_to[1]))}" in text


# ---- flag 1, ruled 2026-12-08: `subject` in additive_over -----------------------------------------

FP = "http://invincible-agent/fin#FiscalPeriod"
PROGRAM = "http://invincible-agent/fin#Program"
_PERIOD = f'period: {{label: "Period", refers_to: {{class: "{FP}"}}, calendar: dataset}}\n'


def _row(tmp_path: Path, local: str, body: str) -> OutputRow:
    (tmp_path / f"{local}.yaml").write_text(f'output: "http://invincible-agent/test#{local}"\n' + body,
                                            encoding="utf-8")
    return load_output_rows(tmp_path)[f"http://invincible-agent/test#{local}"]


def _burn(tmp_path: Path, over: str) -> OutputRow:
    return _row(tmp_path, "Burn", "grain: [period]\ndimensions: {}\n" + _PERIOD
                + f'measures:\n  burn: {{label: "Burn", unit: contract, additive_over: {over}}}\n')


def test_the_sum_of_burn_over_the_programs_is_offered_where_the_row_declares_subject(tmp_path):
    """§4's example, which stands for rows that declare it: the programs are in no grain dimension."""
    row = _burn(tmp_path, "[period, subject]")
    assert row.measures["burn"].additive_over == ("period", "subject")
    assert member_dimension(row, PROGRAM) == SUBJECT
    assert sum_applies(row, "burn", PROGRAM) == SUBJECT
    assert isinstance(average_offer(row, "burn", PROGRAM), Offer)
    assert sum_applies(row, "burn", FP) == "period"  # its own period is still its own dimension


def test_without_subject_the_same_row_offers_no_sum_over_the_programs(tmp_path):
    """The control: the shipped BurnRateSeries, which does not declare `subject`."""
    row = _burn(tmp_path, "[period]")
    got = sum_applies(row, "burn", PROGRAM)
    assert isinstance(got, NotOffered) and "not additive over subject" in got.reason
    assert isinstance(average_offer(row, "burn", PROGRAM), NotOffered)


def test_a_grain_dimension_of_the_sets_class_is_the_member_never_subject(tmp_path):
    """§1 as amended: the row's own dimension of the set's class decides, and `subject` is not added."""
    row = _row(tmp_path, "Eac", f'grain: [program_id]\ndimensions: {{program_id: {{label: "Program", '
               f'refers_to: {{class: "{PROGRAM}"}}}}}}\nperiod: none\n'
               'measures:\n  eac: {label: "EAC", unit: USD, additive_over: [subject]}\n')
    assert member_dimension(row, PROGRAM) == "program_id"
    got = sum_applies(row, "eac", PROGRAM)
    assert isinstance(got, NotOffered) and "not additive over program_id" in got.reason


def test_an_attribute_dimension_is_never_matched_so_its_set_is_the_subject(tmp_path):
    """Flag 2 holds: matching is by class. A set of programs over an attribute-keyed row is `subject`."""
    row = _row(tmp_path, "Gap", 'grain: [subject_id]\ndimensions: {subject_id: {label: "Group", '
               'refers_to: attribute}}\nperiod: none\n'
               'measures:\n  gap: {label: "Gap", unit: USD, additive_over: [subject_id]}\n')
    assert member_dimension(row, PROGRAM) == SUBJECT
    assert isinstance(sum_applies(row, "gap", PROGRAM), NotOffered)


def test_a_one_record_row_may_be_summed_across_its_subjects(tmp_path):
    """Flag 16: `grain: []` has no dimension, so `subject` is the only way it is ever summable."""
    row = _row(tmp_path, "One", "grain: []\ndimensions: {}\nperiod: none\n"
               'measures:\n  n: {label: "Parts in review", unit: count, additive_over: [subject]}\n')
    assert sum_applies(row, "n", PROGRAM) == SUBJECT


def test_a_ratio_rolls_up_over_the_subjects_when_every_component_lists_subject(tmp_path):
    row = _row(tmp_path, "Idx", "grain: [period]\ndimensions: {}\n" + _PERIOD + "measures:\n"
               '  bcwp: {label: "Earned", unit: USD, additive_over: [period, subject]}\n'
               '  acwp: {label: "Actual", unit: USD, additive_over: [subject]}\n'
               '  cpi: {label: "CPI", rolls_up: {components: {bcwp: bcwp, acwp: acwp}, formula: "bcwp / acwp", '
               'undefined_when: "acwp == 0"}}\n')
    assert rollup_dimensions(row, "cpi") == (SUBJECT,)


@pytest.mark.parametrize("body, why", [
    ("grain: [subject]\ndimensions: {subject: {label: S, refers_to: attribute}}\nperiod: none\nmeasures: {}\n",
     "reserved"),
    ("grain: dataset\ndimensions: {}\nperiod: none\nmeasures:\n  x: {label: X, additive_over: [subject]}\n",
     "grain is `dataset`"),
    ("grain: [period]\ndimensions: {}\n" + _PERIOD + "measures:\n  x: {label: X, additive_over: [subjects]}\n",
     "not in the grain"),
], ids=["a-dimension-named-subject", "subject-on-a-dataset-grain", "a-misspelt-subject"])
def test_the_loader_refuses_what_subject_does_not_mean(tmp_path, body, why):
    (tmp_path / "Bad.yaml").write_text('output: "http://invincible-agent/test#Bad"\n' + body, encoding="utf-8")
    with pytest.raises(ValueError, match=why):
        load_output_rows(tmp_path)


def test_no_shipped_row_declares_subject_yet():
    """The ruling allows it; nothing in policy/outputs uses it, so the golden has no `offered` over subject."""
    assert not any(SUBJECT in m.additive_over for r in ROWS.values() if isinstance(r.measures, dict)
                   for m in r.measures.values())
    assert " over subject | offered" not in GOLDEN.read_text(encoding="utf-8")


# ---- flag 4, ruled 2026-12-08: max_n ---------------------------------------------------------------

_RANKED = "grain: [period]\ndimensions: {}\n" + _PERIOD + 'measures:\n  burn: {label: "Burn", unit: USD}\n'


def test_a_row_may_declare_max_n_and_top_n_is_offered_up_to_it(tmp_path):
    row = _row(tmp_path, "Ranked", "max_n: 10\n" + _RANKED)
    assert row.max_n == 10
    assert f"{_local(row)} | burn | top_n | offered, N up to 10" in lines_for(row)


def test_without_max_n_top_n_is_refused(tmp_path):
    row = _row(tmp_path, "Ranked", _RANKED)
    assert row.max_n is None
    assert f"{_local(row)} | burn | top_n | refused: the row declares no max_n" in lines_for(row)


#: The rows that declare `max_n`, and its value (R-143, ruled 2026-12-10; R-136 left both open):
#: one value, 10, under the follow-on cap of 20 (R-125), each confirmed by its row's owner. WhereUsedSet stays undeclared; VarianceDecomposition and
#: VarianceDriverRanking are dropped; FundingStatusGrid and FundingGapSet are deferred.
DECLARED_MAX_N = {"EstimateAtCompletion": 10, "FailureRecordSet": 10, "OrphanedHazardSet": 10,
                  "ConstraintViolationSet": 10}


def test_exactly_the_ruled_rows_declare_max_n_with_the_ruled_value():
    assert {_local(r): r.max_n for r in ROWS.values() if r.max_n is not None} == DECLARED_MAX_N


def test_top_n_is_offered_on_exactly_the_measures_of_the_ruled_rows_and_refused_elsewhere():
    lines = [line for line in GOLDEN.read_text(encoding="utf-8").splitlines() if " | top_n | " in line]
    offered = {tuple(line.split(" | ")[:2]) for line in lines if " | top_n | offered" in line}
    want = {(_local(r), m) for r in ROWS.values() if _local(r) in DECLARED_MAX_N for m in r.measures}
    assert offered == want
    assert all(line.endswith(" | top_n | offered, N up to 10") for line in lines if " | top_n | offered" in line)
    assert all(" | top_n | refused: " in line or " | top_n | per row: " in line
               for line in lines if " | top_n | offered" not in line)


@pytest.mark.parametrize("value", [0, -3, True, "5", 2.5, None], ids=["zero", "negative", "bool", "str", "float", "null"])
def test_max_n_is_a_positive_integer(tmp_path, value):
    (tmp_path / "Ranked.yaml").write_text('output: "http://invincible-agent/test#Ranked"\n'
                                          + yaml.safe_dump({"max_n": value}) + _RANKED, encoding="utf-8")
    with pytest.raises(ValueError, match="max_n"):
        load_output_rows(tmp_path)


def test_max_n_on_a_row_with_no_measures_is_refused(tmp_path):
    (tmp_path / "Empty.yaml").write_text('output: "http://invincible-agent/test#Empty"\nmax_n: 5\n'
                                         "grain: []\ndimensions: {}\nperiod: none\nmeasures: {}\n", encoding="utf-8")
    with pytest.raises(ValueError, match="nothing to rank"):
        load_output_rows(tmp_path)


def test_any_other_unknown_top_level_key_is_still_refused(tmp_path):
    (tmp_path / "Odd.yaml").write_text('output: "http://invincible-agent/test#Odd"\nmin_n: 5\n' + _RANKED,
                                       encoding="utf-8")
    with pytest.raises(ValueError, match="unknown top-level key"):
        load_output_rows(tmp_path)


if __name__ == "__main__":
    if sys.argv[1:] != ["--write"]:
        sys.exit("usage: test_the_six_reducers_offer_what_the_rows_declare.py --write")
    GOLDEN.parent.mkdir(exist_ok=True)
    GOLDEN.write_text(offered_set(ROWS), encoding="utf-8", newline="\n")
    print(f"wrote {GOLDEN} ({len(offered_set(ROWS).splitlines())} lines)")
