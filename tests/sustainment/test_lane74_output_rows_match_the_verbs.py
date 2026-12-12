"""Lane 74's four output rows say what their verbs emit.

NoticePartSet, WhereUsedSet, DispositionReview and CanvasSeedResult each have a row in
`policy/outputs`. The loader checks a row's shape; these tests hold each row to the code that emits
its answer. restate_analyst/main.py, review_starter.py and gateway.py are read as source text, not
imported.

Every measure of these rows is held to be a number, not only a name:
- A DispositionReview measure is a number only if its value in the STARTED answer is `len(...)`, or
  is `build["k"]` where the composer returns `build.<attr>` for `k` and `ReviewBuild` annotates that
  attribute `int`.
- A CanvasSeedResult measure is a number only if its `CanvasSeedResponse` field is annotated `int`
  or `float`.

Each check has two controls: a copy of the row with a non-numeric key added as a measure, and a
copy of the producer source with a measure's value or field made a string.
"""
from __future__ import annotations

import ast
import re
import shutil
from decimal import Decimal
from pathlib import Path

import pytest

from agent_fleet.ontology_service import notice_parts, where_used
from agent_fleet.utils import output_rows as orows

REPO = Path(__file__).resolve().parents[2]
SHIPPED = REPO / "policy" / "outputs"
MESH = "http://invincible-agent/mesh#"
NOTICE, WHERE, DISP, CANVAS = (MESH + n for n in
                               ("NoticePartSet", "WhereUsedSet", "DispositionReview", "CanvasSeedResult"))
MAIN_SRC = (REPO / "agent_fleet" / "restate_analyst" / "main.py").read_text(encoding="utf-8")
STARTER_SRC = (REPO / "agent_fleet" / "restate_analyst" / "review_starter.py").read_text(encoding="utf-8")
GATEWAY_SRC = (REPO / "src" / "iagent" / "gateway.py").read_text(encoding="utf-8")
COMPOSER_SRC = (REPO / "agent_fleet" / "restate_analyst" / "review_composer.py").read_text(encoding="utf-8")
NUMBER_TYPES = {"int", "float"}


def _names(row) -> set[str]:
    measures = set(row.measures) if isinstance(row.measures, dict) else set()
    return set(row.dimensions) | measures


def _numeric(v) -> bool:
    return isinstance(v, (int, float, Decimal)) and not isinstance(v, bool)


def _registered_uri(source: str, verb: str) -> str:
    """The `output_uri=` of the registration naming `verb`, read from source text."""
    i = source.index(f'"{verb}"') if f'"{verb}"' in source else source.index(verb)
    return re.search(r'output_uri="([^"]+)"', source[i:]).group(1)


@pytest.fixture(scope="module")
def rows():
    return orows.load_output_rows(SHIPPED)


# (a) the shipped rows load and match the code's own constants
def test_the_shipped_rows_load_and_match_the_code_constants(rows):
    for uri in (NOTICE, WHERE, DISP, CANVAS):
        assert uri in rows
    assert where_used.OUTPUT_URI == WHERE
    assert notice_parts.OUTPUT_URI == NOTICE
    assert _registered_uri(MAIN_SRC, "mesh:proposeDisposition") == DISP


# (b) WhereUsedSet
def test_where_used_rows_carry_every_grain_dimension_and_measure(rows):
    from agent_fleet.ontology_service.where_used import load_dataset, where_used as ask

    row = rows[WHERE]
    ds = load_dataset()
    table = []
    for ident in ds.identities:
        got = ask(ds, ident, caller_id="lane74-test-caller", can_view_program=lambda p, c: True)
        if got.get("status") == "ok" and got.get("rows"):
            table = got["rows"]
            break
    assert table, "no part of the shipped dataset has a where-used row; the test would pass vacuously"
    for r in table:
        for name in set(row.grain) | set(row.dimensions):
            assert name in r, name
        for name in row.measures:
            assert name in r and (r[name] is None or _numeric(r[name])), name
        assert _numeric(r["qty_per"])


# (c) NoticePartSet
def test_notice_part_rows_carry_every_grain_and_dimension(rows):
    row = rows[NOTICE]
    got = notice_parts.instances_by_property("N1", [{"uri": "http://x/a", "mpn": "M1"}])
    assert got["rows"]
    for r in got["rows"]:
        for name in set(row.grain) | set(row.dimensions):
            assert name in r, name
    assert got["target"]["class"] == "pcn:Component"
    cls = row.dimensions["instance"].refers_to
    assert cls[0] == "class" and cls[1].split("#")[1] == got["target"]["class"].split(":")[1]


# (d) DispositionReview
def test_disposition_review_names_are_keys_of_the_started_answer(rows):
    keys: set[str] = set()
    for node in ast.walk(ast.parse(STARTER_SRC)):
        if isinstance(node, ast.Dict):
            lit = {k.value: v for k, v in zip(node.keys, node.values)
                   if isinstance(k, ast.Constant) and isinstance(k.value, str)}
            st = lit.get("status")
            if isinstance(st, ast.Constant) and st.value == "STARTED" and "workflow_id" in lit:
                keys = set(lit)
    assert keys, "the STARTED return dict moved; update this reader"
    assert _names(rows[DISP]) <= keys


# (f) CanvasSeedResult
def test_canvas_seed_names_are_fields_of_the_response_and_registered_three_times(rows):
    fields: set[str] = set()
    for node in ast.walk(ast.parse(GATEWAY_SRC)):
        if isinstance(node, ast.ClassDef) and node.name == "CanvasSeedResponse":
            fields = {n.target.id for n in node.body
                      if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name)}
    assert fields, "CanvasSeedResponse moved; update this reader"
    assert _names(rows[CANVAS]) <= fields
    assert GATEWAY_SRC.count(f'output_uri="{CANVAS}"') == 3


# (g) the measures of DispositionReview and CanvasSeedResult are numbers, not only names
def _annotated(src: str, cls: str, types: set[str]) -> set[str]:
    """Fields of class `cls` whose annotation is a bare name in `types`."""
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.ClassDef) and node.name == cls:
            return {n.target.id for n in node.body
                    if isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name)
                    and isinstance(n.annotation, ast.Name) and n.annotation.id in types}
    raise AssertionError(f"class {cls} moved; update this reader")


def _started_values(src: str) -> dict:
    """The STARTED answer's literal keys, mapped to their value expressions."""
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Dict):
            lit = {k.value: v for k, v in zip(node.keys, node.values)
                   if isinstance(k, ast.Constant) and isinstance(k.value, str)}
            st = lit.get("status")
            if isinstance(st, ast.Constant) and st.value == "STARTED" and "workflow_id" in lit:
                return lit
    raise AssertionError("the STARTED return dict moved; update this reader")


def _composed_values(src: str) -> dict:
    """The dict `build_review_from_request` returns, its keys mapped to their value expressions."""
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.FunctionDef) and node.name == "build_review_from_request":
            for ret in ast.walk(node):
                if isinstance(ret, ast.Return) and isinstance(ret.value, ast.Dict):
                    return {k.value: v for k, v in zip(ret.value.keys, ret.value.values)
                            if isinstance(k, ast.Constant)}
    raise AssertionError("build_review_from_request moved; update this reader")


def _is_int_source(expr, composed: dict, int_fields: set[str]) -> bool:
    if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name) and expr.func.id == "len":
        return True
    if (isinstance(expr, ast.Subscript) and isinstance(expr.value, ast.Name)
            and expr.value.id == "build" and isinstance(expr.slice, ast.Constant)):
        src = composed.get(expr.slice.value)
        return (isinstance(src, ast.Attribute) and isinstance(src.value, ast.Name)
                and src.value.id == "build" and src.attr in int_fields)
    return False


def _disposition_non_numbers(row, starter_src: str = STARTER_SRC) -> set[str]:
    started = _started_values(starter_src)
    composed = _composed_values(starter_src)
    int_fields = _annotated(COMPOSER_SRC, "ReviewBuild", {"int"})
    return {m for m in row.measures
            if m not in started or not _is_int_source(started[m], composed, int_fields)}


def _canvas_non_numbers(row, gateway_src: str = GATEWAY_SRC) -> set[str]:
    return set(row.measures) - _annotated(gateway_src, "CanvasSeedResponse", NUMBER_TYPES)


def _row_with_extra_measure(tmp_path, uri: str, line: str):
    name = uri.split("#")[1]
    src = (SHIPPED / f"{name}.yaml").read_text(encoding="utf-8")
    mutated, n = re.subn(r"^measures:\n", "measures:\n" + line + "\n", src, flags=re.M)
    assert n == 1
    (tmp_path / f"{name}.yaml").write_text(mutated, encoding="utf-8")
    return orows.load_output_rows(tmp_path)[uri]


def test_disposition_review_measures_are_numbers(rows):
    assert rows[DISP].measures
    assert _disposition_non_numbers(rows[DISP]) == set()


@pytest.mark.parametrize("key", ["ruleset_ref", "counts", "workflow_id"])
def test_control_a_non_numeric_disposition_key_as_a_measure_is_caught(key, tmp_path):
    row = _row_with_extra_measure(tmp_path, DISP, f'  {key}: {{label: "{key}"}}')
    assert _disposition_non_numbers(row) == {key}


def test_control_a_disposition_count_emitted_as_text_is_caught(rows):
    mutated, n = re.subn(r'"count": len\(batch_items\)', '"count": str(len(batch_items))', STARTER_SRC)
    assert n == 1
    assert _disposition_non_numbers(rows[DISP], mutated) == {"count"}


def test_canvas_seed_measures_are_numbers(rows):
    assert rows[CANVAS].measures
    assert _canvas_non_numbers(rows[CANVAS]) == set()


@pytest.mark.parametrize("key", ["artifact_ids", "template_id"])
def test_control_a_non_numeric_canvas_field_as_a_measure_is_caught(key, tmp_path):
    row = _row_with_extra_measure(tmp_path, CANVAS, f'  {key}: {{label: "{key}"}}')
    assert _canvas_non_numbers(row) == {key}


def test_control_a_canvas_measure_annotated_as_text_is_caught(rows):
    mutated, n = re.subn(r"^(\s+)seeded: int\b", r"\1seeded: str", GATEWAY_SRC, flags=re.M)
    assert n == 1
    assert _canvas_non_numbers(rows[CANVAS], mutated) == {"seeded"}


# (e) mutation control
@pytest.mark.parametrize("uri", [NOTICE, WHERE, DISP, CANVAS])
def test_removing_a_row_file_leaves_exactly_that_uri_missing(uri, tmp_path):
    copy = tmp_path / "outputs"
    shutil.copytree(SHIPPED, copy)
    (copy / f"{uri.split('#')[1]}.yaml").unlink()
    assert {NOTICE, WHERE, DISP, CANVAS} - set(orows.load_output_rows(copy)) == {uri}
