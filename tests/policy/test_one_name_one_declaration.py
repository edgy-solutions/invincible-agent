"""One name, one declaration: a same-named amount sums across periods in every dated row, or in none.

Ruled by the architect, 2026-12-06. Two output rows that both carry a period and both name a measure
`committed` (say) cannot disagree about whether it adds over the period: a card that sums it over
periods on one row would read the same name, on the other, as a position that must not be summed.
So for every measure name that appears in two or more rows whose grain contains the period column,
`period` is in `additive_over` in all of them or in none of them.

Only the period is compared. Rows of different grains legitimately differ over every other column:
`bcws` is additive over [program_id] in EstimateAtCompletion, over [period] in PerformanceIndexSeries
and over [] in VarianceDecomposition (a tree), and each is right for its own grain.

A row's period column: the OutputRow model has no column name in its `period` block (label,
refers_to, calendar only); the column is always the grain name `period` (`output_rows.PERIOD`). So a
row counts as dated here when `period` is in its grain.
"""
from __future__ import annotations

from collections import defaultdict
from pathlib import Path

from agent_fleet.utils import output_rows as orows

SHIPPED = Path(__file__).resolve().parents[2] / "policy" / "outputs"


def _dated_declarations(rows=None) -> dict[str, dict[str, tuple[str, ...]]]:
    """{measure name: {row output URI: additive_over}} over the rows whose grain has the period. Keyed
    by the whole URI, not the class name after `#`: two namespaces may each declare a class of the
    same name, and a key by class name would let one row overwrite the other unseen."""
    out: dict[str, dict[str, tuple[str, ...]]] = defaultdict(dict)
    for row in (orows.load_output_rows(SHIPPED) if rows is None else rows).values():
        if isinstance(row.grain, str) or orows.PERIOD not in row.grain:
            continue
        if isinstance(row.measures, str):  # `per_row`: no declared names
            continue
        for name, measure in row.measures.items():
            out[name][row.output] = tuple(measure.additive_over)
    return out


def _disagreements(declared) -> list[str]:
    bad = []
    for name, rows in sorted(declared.items()):
        if len(rows) < 2:
            continue
        if len({orows.PERIOD in a for a in rows.values()}) > 1:
            bad.append(f"{name}: " + ", ".join(f"{r} additive_over={list(a)}" for r, a in sorted(rows.items())))
    return bad


def test_a_shared_name_sums_over_the_period_in_every_dated_row_or_in_none():
    bad = _disagreements(_dated_declarations())
    assert not bad, "a name is additive over the period in some rows and not in others:\n" + "\n".join(bad)


def test_the_check_fires_on_the_state_before_the_ruling():
    """Control. At this head no name is shared by two dated rows (finance's grid stopped declaring
    required/committed/secured/gap), so the seal above compares nothing today and guards the next
    shared name. This re-declares the grid's `required` as it was before the ruling, in memory, and
    asserts the check names it with both rows."""
    rows = dict(orows.load_output_rows(SHIPPED))
    grid = next(r for r in rows.values() if r.output.endswith("#FundingStatusGrid"))
    gap = next(r for r in rows.values() if r.output.endswith("#FundingGapSet"))
    assert orows.PERIOD in grid.grain and orows.PERIOD in gap.grain
    assert "required" not in grid.measures and orows.PERIOD in gap.measures["required"].additive_over
    old = orows.Measure("Required", "USD", ("line_id",))
    rows[grid.output] = orows.OutputRow(grid.output, grid.grain, grid.dimensions, grid.period,
                                        {**grid.measures, "required": old}, grid.source)
    bad = _disagreements(_dated_declarations(rows))
    assert len(bad) == 1 and bad[0].startswith("required:") and "FundingStatusGrid" in bad[0] and "FundingGapSet" in bad[0], bad


def test_two_classes_of_one_name_in_two_namespaces_are_two_rows():
    """Two output URIs that end in the same class name are two rows. This copies FundingGapSet to a
    second namespace, in memory, with `required` no longer additive over the period, and asserts the
    check names both URIs."""
    rows = dict(orows.load_output_rows(SHIPPED))
    gap = next(r for r in rows.values() if r.output.endswith("#FundingGapSet"))
    assert orows.PERIOD in gap.measures["required"].additive_over
    namespace, cls = gap.output.rsplit("#", 1)
    twin = f"{namespace}-twin#{cls}"
    assert twin not in rows
    flat = orows.Measure(gap.measures["required"].label, gap.measures["required"].unit, ())
    rows[twin] = orows.OutputRow(twin, gap.grain, gap.dimensions, gap.period,
                                 {**gap.measures, "required": flat}, gap.source)
    bad = _disagreements(_dated_declarations(rows))
    assert any(b.startswith("required:") and gap.output in b and twin in b for b in bad), bad
