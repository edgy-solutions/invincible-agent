"""ADR-0053 §5 for the built-ins: an answer names the measure module that computed its figures, at the module's
own version, so a figure that moved with a module bump is told apart from a figure that moved with the data.

A declared row already says so in `method` (another shape, and `test_the_method_block_is_one_shape_across_engines`
holds it). A built-in says it in `method_module`: `{"name": <module>, "version": <its VERSION>}`. The wire census
(test_the_wire_carries_what_the_engine_declares.py) asserts the key equals `measures.METHOD_MODULE[fn]` over the
seed; this file holds that table against the code it describes, and the key on the wire over the asset too.
"""
from __future__ import annotations

import ast
import importlib
import io
import tokenize
from pathlib import Path

import pytest

pytest.importorskip("polars")

from agent_fleet.finance_agent import measures  # noqa: E402
from tests.finance.test_a_declared_dimension_resolves_for_its_programs_members import _two_programs, world  # noqa: E402,F401
from tests.finance.test_a_ranked_driver_opens_to_its_rows import answer, page, serve, served  # noqa: E402,F401
from tests.finance.lookup_serving import post_lookup  # noqa: E402
from tests.finance.test_fin_inputs_resolver import _clean_env, declared, frame_of  # noqa: E402,F401
from agent_fleet.finance_agent import seed  # noqa: E402
from tests.finance.test_to_date_counts_from_the_start import (  # noqa: E402,F401
    ALICE, METHOD, ONE, TestClient, ask, call, engine, ev_world, over_the_asset, over_the_seed,
)

pytestmark = pytest.mark.filterwarnings("ignore::jwt.warnings.InsecureKeyLengthWarning")

_MEASURES = Path(measures.__file__)
_MODULES_PACKAGE = "agent_fleet.finance_agent.measure_modules"
#: every built-in the /measure route computes, but the drill (a page of rows, with its own seals)
BUILT_INS = tuple(sorted(set(measures.OUTPUT_URI) - {"fin_drill_rows"}))
FUNDING = "fin_funding_status"   # reads no catalogued dataset, so it is asked over the seed only
LOOKUPS = ("fin_calendar_periods", "fin_hierarchy_children")
DECLARED = ("fin_tcpi", "fin_vac_cpi")


def _modules_each_verb_calls() -> dict[str, set[str]]:
    """DERIVED FROM measures.py ITSELF: for each `fin_*` function, the measure modules its body reaches, following
    the module-level functions and tables it names. The modules are the names measures.py imports from
    `measure_modules`, read from its imports rather than listed here."""
    tree = ast.parse(_MEASURES.read_text(encoding="utf-8"))
    modules: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[-1] == "measure_modules":
            modules |= {a.asname or a.name for a in node.names}
    assert modules, "measures.py imports nothing from measure_modules -- this derivation can find no module"
    defined: dict[str, ast.AST] = {}
    for node in tree.body:
        if isinstance(node, ast.FunctionDef):
            defined[node.name] = node
        elif isinstance(node, (ast.Assign, ast.AnnAssign)):
            for target in (node.targets if isinstance(node, ast.Assign) else [node.target]):
                if isinstance(target, ast.Name) and target.id != "METHOD_MODULE":
                    defined[target.id] = node

    def reached(fn: str) -> set[str]:
        seen, todo, used = set(), [fn], set()
        while todo:
            name = todo.pop()
            if name in seen or name not in defined:
                continue
            seen.add(name)
            named = {n.id for n in ast.walk(defined[name]) if isinstance(n, ast.Name)}
            used |= named & modules
            todo += sorted(named - seen)
        return used

    return {fn: reached(fn) for fn in defined if fn.startswith("fin_") and isinstance(defined[fn], ast.FunctionDef)}


def _other_ways_to_reach_a_module(src: str) -> list[str]:
    """THE DERIVATION'S BLIND SPOT, closed by refusing it: the derivation sees a module only as a name bound by
    `from <...>measure_modules import (<module>, ...)`. Any other way measures.py could reach one -- `import
    <...>measure_modules.<module>`, `from <...>measure_modules.<module> import <fn>`, or the package named
    anywhere but in such an import -- would derive no module for the verb that uses it, and the table could
    then omit it unseen. Each is named here."""
    out: list[str] = []
    allowed_lines: set[int] = set()
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.ImportFrom):
            parts = (node.module or "").split(".")
            if parts[-1] == "measure_modules":
                allowed_lines |= set(range(node.lineno, node.end_lineno + 1))
            elif "measure_modules" in parts:
                out.append(f"line {node.lineno}: `from {node.module} import ...` reaches a module's names directly")
        elif isinstance(node, ast.Import):
            for a in node.names:
                if "measure_modules" in a.name.split("."):
                    out.append(f"line {node.lineno}: `import {a.name}` reaches a module directly")
    for tok in tokenize.generate_tokens(io.StringIO(src).readline):
        if tok.type == tokenize.NAME and tok.string == "measure_modules" and tok.start[0] not in allowed_lines:
            out.append(f"line {tok.start[0]}: the package is named outside a `from ... import` of its modules")
        elif tok.type == tokenize.STRING and "measure_modules" in tok.string:
            out.append(f"line {tok.start[0]}: the package is named in a string, which an import by name could use")
    return out


def _the_table_agrees_with_the_code(table, derived) -> list[str]:
    out: list[str] = []
    for fn, mods in sorted(derived.items()):
        if len(mods) > 1:
            out.append(f"{fn} computes with {sorted(mods)}: `method_module` names one module, so its shape must "
                       f"change before this verb can say which algorithm ran")
        elif mods and fn not in table:
            out.append(f"{fn} computes with {sorted(mods)[0]} and names no module on the wire")
        elif mods and table[fn]["name"] != next(iter(mods)):
            out.append(f"{fn} computes with {next(iter(mods))} and names {table[fn]['name']}")
        elif not mods and fn in table:
            out.append(f"{fn} computes with no measure module and names {table[fn]['name']}")
    for fn in sorted(set(table) - set(derived)):
        out.append(f"{fn} names a module and measures.py defines no such verb")
    return out


def test_the_module_each_built_in_names_is_the_one_its_code_calls():
    derived = _modules_each_verb_calls()
    assert not _the_table_agrees_with_the_code(measures.METHOD_MODULE, derived)
    assert {fn for fn, mods in derived.items() if mods} == set(BUILT_INS) - set(LOOKUPS)
    assert not any(derived[fn] for fn in (*LOOKUPS, "fin_drill_rows"))


def test_measures_reaches_a_module_only_the_way_the_derivation_reads():
    assert not _other_ways_to_reach_a_module(_MEASURES.read_text(encoding="utf-8"))


def test_the_import_form_check_can_fail():
    """THE CONTROL: each other way to reach a module is named, and the form the derivation reads is not."""
    src = (
        "from agent_fleet.finance_agent.measure_modules import (\n    burn_series,\n)\n"
        "from agent_fleet.finance_agent.measure_modules.eac_formulas import estimate_at_completion\n"
        "import agent_fleet.finance_agent.measure_modules.funding_grid\n"
        "x = agent_fleet.finance_agent.measure_modules.funding_grid.build\n"
        "m = importlib.import_module('measure_modules.tcpi')\n"
    )
    said = _other_ways_to_reach_a_module(src)
    # lines 1-3 are the form the derivation reads; 4 to 7 are each another way, and each is named
    assert {int(s.split(":")[0].split()[1]) for s in said} == {4, 5, 6, 7}, said


def test_the_comparison_can_fail():
    """THE CONTROL: each way the table and the code can disagree is reported."""
    derived = _modules_each_verb_calls()
    table = dict(measures.METHOD_MODULE)
    table["fin_burn_rate"] = {**table["fin_burn_rate"], "name": "index_series"}       # the wrong module
    del table["fin_funding_status"]                                                    # a verb names none
    table["fin_calendar_periods"] = {"name": "funding_grid", "version": "1.0.0"}      # a lookup names one
    table["fin_no_such_verb"] = {"name": "eac_formulas", "version": "1.0.0"}          # no such verb
    said = _the_table_agrees_with_the_code(table, {**derived, "fin_two": {"eac_formulas", "burn_series"}})
    assert len(said) == 5, said


def test_the_version_is_the_modules_own():
    """Read from the module, never typed: variance_driver_ranking is at 2.0.0 and the others at 1.0.0, so a version
    typed once for all of them reds here."""
    seen = set()
    for fn, said in measures.METHOD_MODULE.items():
        module = importlib.import_module(f"{_MODULES_PACKAGE}.{said['name']}")
        assert said == {"name": said["name"], "version": module.VERSION}, fn
        seen.add(module.VERSION)
    assert len(seen) > 1, "the control is gone: every module is at one version, so a typed version would pass"


@pytest.mark.parametrize("fn", sorted(set(BUILT_INS) - set(LOOKUPS) - {FUNDING}))
def test_a_built_in_answer_names_its_module_and_version(ask, fn):
    """Over the seed and over the asset: the same module computes either way."""
    status, env = ask(fn, None)
    assert status == 200, env
    assert env["method_module"] == measures.METHOD_MODULE[fn]


def test_the_funding_status_names_its_module_too(monkeypatch):
    monkeypatch.setattr(engine, "can_view_program", lambda *a, **k: True)
    status, env = over_the_seed(FUNDING)
    assert status == 200, env
    assert env["method_module"] == {"name": "funding_grid", "version": measures.METHOD_MODULE[FUNDING]["version"]}


def test_an_answer_carries_a_copy_of_the_table_not_the_table(monkeypatch):
    """A consumer that edits its answer must not edit the table every later answer is read from."""
    monkeypatch.setattr(engine, "can_view_program", lambda *a, **k: True)
    fn = "fin_variance_drivers"
    before = dict(measures.METHOD_MODULE[fn])
    env = engine._measure_envelope(fn, {"program_id": seed.PROGRAM_ID}, caller=ALICE)
    assert env["method_module"] == before and env["method_module"] is not measures.METHOD_MODULE[fn]
    env["method_module"]["version"] = "edited downstream"
    assert measures.METHOD_MODULE[fn] == before


@pytest.mark.parametrize("fn", DECLARED)
def test_a_declared_row_carries_its_method_block_and_no_method_module(ask, fn):
    """The key is a built-in's: a declared row names its module in `method`, which carries the version already."""
    status, env = ask(fn, None)
    assert status == 200, env
    assert "method_module" not in env and env["method"]["version"]


def test_a_built_in_the_table_does_not_name_sends_no_key(monkeypatch):
    """ABSENT, NOT EMPTY, where the envelope decides it. No built-in reaches the envelope's no-entry branch today
    (the lookups and the drill return through their own builders), so this test makes one: a built-in whose
    table entry is gone sends no `method_module`. An empty `{}` reds here. A consumer that reads the key by
    presence, as `test_a_measure_is_an_overlay_row` does, would otherwise take the answer as one a module computed."""
    monkeypatch.setattr(engine, "can_view_program", lambda *a, **k: True)
    fn = "fin_variance_drivers"
    monkeypatch.delitem(measures.METHOD_MODULE, fn)
    env = engine._measure_envelope(fn, {"program_id": seed.PROGRAM_ID}, caller=ALICE)
    assert "method_module" not in env, env.get("method_module")


@pytest.mark.parametrize("fn", LOOKUPS)
def test_a_lookup_answer_sends_no_method_module(monkeypatch, fn):
    """A lookup computes with no module, so its answer names none, by absence. Membership is granted as the wire
    census grants it: `post_lookup` grants the asset, not the program."""
    monkeypatch.setattr(engine, "can_view_program", lambda *a, **k: True)
    r = post_lookup(fn, {"program_id": seed.PROGRAM_ID}, ALICE)
    assert r.status_code == 200, r.text
    assert "method_module" not in r.json()


def test_a_drill_page_sends_no_method_module(served):
    """The drill is a page of rows and computes no figure, so it names no module either."""
    status, got = page(served, answer(served)["rows"][0]["drill"])
    assert status == 200, got
    assert "method_module" not in got
