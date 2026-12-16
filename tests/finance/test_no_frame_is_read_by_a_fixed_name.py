"""No code of the finance agent reads a dataset frame by one of the nine fixed names (2026-12-01).

A frame read goes through the contract's column map (`asset_inputs.column_map`, `state_columns`,
`level_column`). This scans every module of `agent_fleet/finance_agent/` for the nine names used as a
frame column: a subscript `x["bcws"]`, a `pl.col("bcws")`, or a name inside a list handed to a frame
method (`select`, `group_by`, `unique`, `sort`, `drop`, `rename`, `with_columns`, `filter`, ...).
A use that is not a dataset frame (the seed's own entities, a wire key, a series row of the
answer) is on the allowlist, by (file, enclosing function, name), each with the reason. An entry that
no longer matches anything is itself a failure.
"""
from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2] / "agent_fleet" / "finance_agent"
NINE = {"program_id", "program_name", "program_bac", "bcws", "bcwp", "acwp", "control_account",
        "work_package", "period"}
FRAME_METHODS = {"select", "group_by", "unique", "sort", "drop", "rename", "with_columns", "filter",
                 "agg", "over", "pivot", "join", "partition_by", "to_dicts", "get_column", "drop_nulls"}


def hits(source: str) -> set[tuple[str, str]]:
    """`{(enclosing function, name)}` for each use of a nine-name as a frame column."""
    tree = ast.parse(source)
    found: set[tuple[str, str]] = set()

    def names(node) -> list[str]:
        return [n.value for n in ast.walk(node)
                if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value in NINE]

    def visit(node, fn):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            fn = node.name
        if isinstance(node, ast.Subscript):
            sl = node.slice
            if isinstance(sl, ast.Constant) and sl.value in NINE:
                found.add((fn, sl.value))
            elif isinstance(sl, (ast.List, ast.Tuple)):
                found.update((fn, n) for n in names(sl))
        elif isinstance(node, ast.Call):
            f = node.func
            attr = f.attr if isinstance(f, ast.Attribute) else (f.id if isinstance(f, ast.Name) else "")
            if attr == "col" or attr in FRAME_METHODS:
                for a in [*node.args, *(k.value for k in node.keywords)]:
                    found.update((fn, n) for n in names(a))
        for child in ast.iter_child_nodes(node):
            visit(child, fn)

    visit(tree, "<module>")
    return found


#: (file, enclosing function, name) -> why this is not a dataset frame read.
ALLOW: dict[tuple[str, str, str], str] = {
    ('asset_inputs.py', 'dataset_frame', 'period'):
        'a basis or keyword word of a declared measure row, not a dataset frame column',
    ('drill.py', 'annotate_builtin', 'program_id'):
        "a wire / value-param key (the request's `program_id`, a drill value's params), not a frame column",
    ('drill.py', 'annotate_series', 'period'):
        "a key of an answer's series row or a declared row's roles dict, not a dataset frame column",
    ('drill.py', 'decode', 'program_id'):
        "a wire / value-param key (the request's `program_id`, a drill value's params), not a frame column",
    ('main.py', '_dataset_envelope', 'period'):
        'a basis or keyword word of a declared measure row, not a dataset frame column',
    ('main.py', '_dataset_envelope', 'program_id'):
        "a wire / value-param key (the request's `program_id`, a drill value's params), not a frame column",
    ('main.py', '_dataset_series_envelope', 'period'):
        "a key of an answer's series row (a grouped row keeps `period` first), not a dataset frame column",
    ('main.py', '_dataset_series_envelope', 'program_id'):
        "a wire / value-param key (the request's `program_id`, a drill value's params), not a frame column",
    ('main.py', '_measure_envelope', 'period'):
        "a key of the built-in's answer row (a grouped row keeps `period` first), not a dataset frame column",
    ('main.py', '_declared_envelope', 'period'):
        "a key of run_declared's answer row (a grouped row keeps `period` first), not a dataset frame column",
    ('measures.py', 'performance_indices_combined', 'period'):
        "a key of the performance indices' answer row (index_series.build's literal `period`), not a dataset frame column",
    ('index_condition.py', 'apply', 'period'):
        "a key of the performance indices' answer row (index_series.build's literal `period`), not a dataset frame column",
    ('main.py', '_drill_read', 'program_id'):
        "a wire / value-param key (the request's `program_id`, a drill value's params), not a frame column",
    ('main.py', '_drill_read_builtin', 'program_id'):
        "a wire / value-param key (the request's `program_id`, a drill value's params), not a frame column",
    ('main.py', '_drill_read_series', 'period'):
        'a basis or keyword word of a declared measure row, not a dataset frame column',
    ('main.py', '_drill_read_series', 'program_id'):
        "a wire / value-param key (the request's `program_id`, a drill value's params), not a frame column",
    ('main.py', '_drill_read_variance', 'period'):
        "a drill value's params key (the answer's declared period), not a frame column",
    ('main.py', '_drill_read_variance', 'program_id'):
        "a drill value's params key, not a frame column",
    ('main.py', '_drill_scope', 'period'):
        'a basis or keyword word of a declared measure row, not a dataset frame column',
    ('main.py', '_lookup_envelope', 'program_id'):
        "a wire / value-param key (the request's `program_id`, a drill value's params), not a frame column",
    ('main.py', '_row_frame', 'program_id'):
        "a wire / value-param key (the request's `program_id`, a drill value's params), not a frame column",
    ('main.py', '_variance_envelope', 'period'):
        "a wire / value-param key (the request's `period`, the answer's declared period), not a frame column",
    ('main.py', '_variance_envelope', 'program_id'):
        "a wire / value-param key (the request's `program_id`, a drill value's params), not a frame column",
    ('main.py', 'drill_rows_download', 'program_id'):
        "a wire / value-param key (the request's `program_id`, a drill value's params), not a frame column",
    ('measure_modules/ev_series.py', 'cumulative', 'acwp'):
        "a point of the answer's EV series (seed entities), not a dataset frame column",
    ('measure_modules/ev_series.py', 'cumulative', 'bcwp'):
        "a point of the answer's EV series (seed entities), not a dataset frame column",
    ('measure_modules/ev_series.py', 'cumulative', 'bcws'):
        "a point of the answer's EV series (seed entities), not a dataset frame column",
    ('measure_modules/funding_grid.py', 'build', 'period'):
        "a key of an answer's series row or a declared row's roles dict, not a dataset frame column",
    ('measure_modules/index_series.py', 'periods_present', 'period'):
        "a key of an answer's series row or a declared row's roles dict, not a dataset frame column",
    ('measure_verbs.py', '_check_dataset_series', 'period'):
        'a basis or keyword word of a declared measure row, not a dataset frame column',
    ('measure_verbs.py', 'dataset_series_verdict', 'period'):
        "a key of an answer's series row or a declared row's roles dict, not a dataset frame column",
    ('measure_verbs.py', 'declared_verdict', 'period'):
        "a key of an answer's series row or a declared row's roles dict, not a dataset frame column",
    ('measure_verbs.py', 'run_dataset_series', 'period'):
        "a key of an answer's series row or a declared row's roles dict, not a dataset frame column",
    ('measures.py', 'fin_variance_drivers', 'control_account'):
        'a hierarchy role word (the level asked for), not a column name; the column is `level_column(contract, level)`',
    ('measures.py', 'fin_variance_drivers', 'work_package'):
        'a hierarchy role word (the level asked for), not a column name; the column is `level_column(contract, level)`',
    ('variance_selection.py', '_parse', 'program_id'):
        "a wire / value-param key (the request's `program_id`, a drill value's params), not a frame column (a selection file's key)",
}


def scan() -> dict[tuple[str, str, str], None]:
    out = {}
    for path in sorted(ROOT.rglob("*.py")):
        for fn, name in hits(path.read_text(encoding="utf-8")):
            out[(path.relative_to(ROOT).as_posix(), fn, name)] = None
    return out


def test_no_dataset_frame_is_read_by_a_fixed_name():
    unlisted = sorted(set(scan()) - set(ALLOW))
    assert not unlisted, f"a frame read by a fixed name; go through the column map, or allowlist with a reason: {unlisted}"


def test_every_allowlist_entry_still_matches():
    stale = sorted(set(ALLOW) - set(scan()))
    assert not stale, f"allowlist entries that match nothing: {stale}"


def test_every_allowlist_entry_gives_a_reason():
    assert all(len(why) > 10 for why in ALLOW.values())


def test_control_the_scan_sees_a_planted_fixed_name_read():
    assert hits('def f(df):\n    return df["bcws"].sum()\n') == {("f", "bcws")}
    assert hits('import polars as pl\ndef g(df):\n    return df.select(pl.col("period"))\n') == {("g", "period")}
    assert hits('def h(df):\n    return df.group_by(["program_id", "x"])\n') == {("h", "program_id")}
    assert hits('def k(df, m):\n    return df[m.planned]\n') == set()
