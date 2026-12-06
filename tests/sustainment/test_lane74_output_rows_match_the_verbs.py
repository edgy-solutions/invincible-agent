"""Lane 74's four output rows say what their verbs emit.

NoticePartSet, WhereUsedSet, DispositionReview and CanvasSeedResult each have a row in
`policy/outputs`. The loader checks a row's shape; these tests hold each row to the code that emits
its answer. restate_analyst/main.py, review_starter.py and gateway.py are read as source text, not
imported.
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


# (e) mutation control
@pytest.mark.parametrize("uri", [NOTICE, WHERE, DISP, CANVAS])
def test_removing_a_row_file_leaves_exactly_that_uri_missing(uri, tmp_path):
    copy = tmp_path / "outputs"
    shutil.copytree(SHIPPED, copy)
    (copy / f"{uri.split('#')[1]}.yaml").unlink()
    assert {NOTICE, WHERE, DISP, CANVAS} - set(orows.load_output_rows(copy)) == {uri}
