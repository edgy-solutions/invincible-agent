"""ADR-0053 §5 for engine-cost: an answer names the method that computed its figures, at its own version, so a
figure that moved with a formula change is told apart from a figure that moved with the data.

It is sent as `method_module`, `{"name", "version"}`, the key engine-finance's built-ins use, so the gateway's
re-run check reads both engines alike. One version per measure (architect, 2026-12-24).

A TYPED VERSION IS ONLY AS GOOD AS THE HABIT OF BUMPING IT, so `_COMPUTED_AT` pins each measure's version beside
a digest of the code that computes it. A change to that code turns this file red until somebody says, per
measure, whether the figures can move:

* they can: bump the version in `measures.METHOD_MODULE`, and pin the new version and digest here;
* they cannot (a label, a rename): pin the new digest alone.
"""
from __future__ import annotations

import ast
import hashlib
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from agent_fleet.cost_agent import measures
from agent_fleet.cost_agent import main as engine

#: Each measure with one call that answers. Every one of them, or the arms below cover less than they say.
CALLS = {
    "cost_lot_breakdown":          {"lot": 3, "rate_vintage": "2021-02-01"},
    "cost_unit_price_trend":       {},
    "cost_rate_comparison":        {"lot": 3, "rate_vintage": "2021-02-01"},
    "cost_labor_composition":      {"lot": 3},
    "cost_price_composition":      {"lot": 3, "rate_vintage": "2021-02-01"},
    "cost_rate_assumptions":       {},
    "cost_category_breakdown":     {"lot": 3},
    "cost_supplier_concentration": {"lot": 3},
}

#: measure -> (its version, the digest of the code that computes it at that version).
_COMPUTED_AT = {
    "cost_lot_breakdown":          ("1.0.0", "d109ec4df6783fd7"),
    "cost_unit_price_trend":       ("1.0.0", "296cebddbb6e21db"),
    "cost_rate_comparison":        ("1.0.0", "384317db46b56aa1"),
    "cost_labor_composition":      ("1.0.0", "7d438ca713c37d5c"),
    "cost_price_composition":      ("1.0.0", "449e230cab15b6cb"),
    "cost_rate_assumptions":       ("1.0.0", "3c1c64bbbe18356f"),
    "cost_category_breakdown":     ("1.0.0", "78dac92d797f5659"),
    "cost_supplier_concentration": ("1.0.0", "a70d32017d53e83e"),
}

_ENGINE = Path(measures.__file__).parent
#: The files a measure's figures are computed in. `seed.py` is the data and `export.py` the packager.
_COMPUTING_FILES = ("measures.py", "pricing.py", "entities.py")


@pytest.fixture(scope="module")
def client():
    with TestClient(engine.app) as c:
        yield c


def _ask(client, fn, params):
    r = client.post(f"/measure/{fn}", json={"params": params})
    assert r.status_code == 200, r.text
    return r.json()


# ── on the wire ─────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("fn", sorted(CALLS))
def test_every_cost_answer_names_its_method_and_version(client, fn):
    body = _ask(client, fn, CALLS[fn])
    assert body["refused"] is False, body
    assert body["method_module"] == {"name": fn, "version": measures.METHOD_MODULE[fn]["version"]}
    assert body["method_module"]["version"].strip()


def test_every_measure_has_a_version_and_the_export_has_none():
    assert set(measures.METHOD_MODULE) == set(measures.VERBS) - {"package_export"} == set(CALLS)


def test_the_version_is_the_measures_own(client, monkeypatch):
    """ONE PER MEASURE: a bump to one is on that one's answers and on nobody else's."""
    monkeypatch.setitem(measures.METHOD_MODULE, "cost_lot_breakdown",
                        {"name": "cost_lot_breakdown", "version": "9.9.9"})
    got = {fn: _ask(client, fn, p)["method_module"]["version"] for fn, p in CALLS.items()}
    assert [fn for fn, v in got.items() if v == "9.9.9"] == ["cost_lot_breakdown"]


def test_a_refusal_names_no_method(client):
    """A refusal computed nothing, so no method produced it."""
    for params in ({"lot": 3}, {"lot": 3, "rate_vintage": ""}, {"lot": 4, "rate_vintage": "2021-02-01"},
                   {"lot": 999, "rate_vintage": "2021-02-01"}):
        body = _ask(client, "cost_lot_breakdown", params)
        assert body["refused"] is True and "method_module" not in body, (params, body)


def test_an_answer_that_ignored_a_parameter_still_names_its_method(client):
    body = _ask(client, "cost_labor_composition", {"lot": 3, "rate_vintage": "2021-02-01"})
    assert body["ignored_params"] == ["rate_vintage"], body
    assert body["method_module"] == measures.METHOD_MODULE["cost_labor_composition"], body


def test_the_export_names_no_version(client, monkeypatch):
    """`package_export` answers and computes no figure. Its own function is stood in for: it needs a build."""
    monkeypatch.setitem(measures.VERBS, "package_export", lambda state, **kw: {"output_uri": "x"})
    params = {s: "x" for s in engine.slot_decls.mandatory_slots("package_export")}
    body = _ask(client, "package_export", params)
    assert body["refused"] is False and "method_module" not in body, body


def test_the_answer_carries_a_copy_of_the_table():
    import asyncio
    fn = "cost_labor_composition"
    before = dict(measures.METHOD_MODULE[fn])
    env = asyncio.run(engine.measure(fn, engine.MeasureRequest(params=CALLS[fn])))
    env["method_module"]["version"] = "edited downstream"
    assert measures.METHOD_MODULE[fn] == before


def test_the_citation_does_not_move_with_the_version(client, monkeypatch):
    """`artifact_id` is a hash of the measure, its params and its answer. The version is beside the answer, not
    in it, so ids already cited still reproduce."""
    fn = "cost_price_composition"
    first = _ask(client, fn, CALLS[fn])["artifact_id"]
    monkeypatch.setitem(measures.METHOD_MODULE, fn, {"name": fn, "version": "9.9.9"})
    assert _ask(client, fn, CALLS[fn])["artifact_id"] == first


# ── what a re-run does with it ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("fn", sorted(CALLS))
def test_the_rerun_check_can_tell_that_a_cost_method_changed(client, monkeypatch, fn):
    """THE CONSUMER, over a real cost answer: the gateway keeps the version, compares it, and keeps none of the
    formula's input values."""
    from src.iagent import gateway as gw
    stored = gw._computed_by(_ask(client, fn, CALLS[fn]))
    assert stored == {"method_module": dict(measures.METHOD_MODULE[fn])}
    assert not gw._rerun_method_changed(stored, gw._computed_by(_ask(client, fn, CALLS[fn])))
    monkeypatch.setitem(measures.METHOD_MODULE, fn, {"name": fn, "version": "9.9.9"})
    assert gw._rerun_method_changed(stored, gw._computed_by(_ask(client, fn, CALLS[fn])))


# ── the version moves when the computation does ─────────────────────────────────────────────

def _defined(sources: dict[str, str]) -> dict[str, list[tuple[str, ast.AST]]]:
    """Every module-level name in the computing files and what defines it, docstrings dropped. The version
    table itself is left out: a bump is not a change to the computation."""
    out: dict[str, list[tuple[str, ast.AST]]] = {}
    for file, src in sources.items():
        for node in ast.parse(src).body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                names = [node.name]
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                names = [t.id for t in targets if isinstance(t, ast.Name)]
            else:
                continue
            for inner in ast.walk(node):
                body = getattr(inner, "body", None)
                if (isinstance(inner, (ast.FunctionDef, ast.ClassDef)) and body
                        and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant)
                        and isinstance(body[0].value.value, str)):
                    inner.body = body[1:] or [ast.Pass()]
            for name in names:
                if name != "METHOD_MODULE":
                    out.setdefault(name, []).append((file, node))
    return out


def _computation(fn: str, sources: dict[str, str]) -> tuple[str, set[str]]:
    """The digest of everything `fn` reaches by name, and the names it reached. Comments and docstrings do not
    count. `CostState` is reached through every measure's signature, so the entities' own arithmetic is in it."""
    defined, seen, todo = _defined(sources), set(), [fn]
    while todo:
        name = todo.pop()
        if name in seen or name not in defined:
            continue
        seen.add(name)
        for _file, node in defined[name]:
            todo += [n.id for n in ast.walk(node) if isinstance(n, ast.Name)]
    text = "\n".join(f"{file}:{name}\n{ast.unparse(node)}"
                     for name in sorted(seen) for file, node in defined[name])
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16], seen


def _reached_outside(fn: str, sources: dict[str, str]) -> set[str]:
    """What `fn` uses from a module the digest does not read: neither a computing file nor the standard
    library. A figure that came from there could move with the digest unmoved."""
    outside: dict[str, dict[str, str]] = {}
    for file, src in sources.items():
        for node in ast.walk(ast.parse(src)):
            if isinstance(node, ast.Import):
                bound = [(a.asname or a.name.split(".")[0], a.name) for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                package = (node.module or "").endswith("cost_agent")
                bound = [(a.asname or a.name, a.name if package else node.module or a.name) for a in node.names]
            else:
                continue
            for name, module in bound:
                if (module.split(".")[0] not in sys.stdlib_module_names
                        and f"{module.split('.')[-1]}.py" not in _COMPUTING_FILES):
                    outside.setdefault(file, {})[name] = module
    defined = _defined(sources)
    return {f"{outside[file][n.id].split('.')[-1]}.{n.id}" for name in _computation(fn, sources)[1]
            for file, node in defined[name] for n in ast.walk(node)
            if isinstance(n, ast.Name) and n.id in outside.get(file, {})}


def _sources() -> dict[str, str]:
    return {f: (_ENGINE / f).read_text(encoding="utf-8") for f in _COMPUTING_FILES}


def test_a_changed_computation_is_a_named_decision():
    sources = _sources()
    now = {fn: (measures.METHOD_MODULE[fn]["version"], _computation(fn, sources)[0]) for fn in CALLS}
    moved = {fn: now[fn] for fn in now if now[fn] != _COMPUTED_AT.get(fn)}
    assert not moved and set(_COMPUTED_AT) == set(now), (
        "the code that computes these cost measures is not the code pinned at their version. For each: if its "
        "figures can move, bump it in measures.METHOD_MODULE; either way pin it here as "
        f"{moved}")


def test_no_measure_computes_with_a_module_the_digest_does_not_read():
    sources = _sources()
    outside = {fn: reached for fn in CALLS if (reached := _reached_outside(fn, sources))}
    assert not outside, f"add the module to _COMPUTING_FILES and re-pin: {outside}"


@pytest.mark.parametrize("call, named", [
    ('lots_for_recipient("internal")', "seed.lots_for_recipient"),
    ("canvas_reader.resolve(None)", "canvas.canvas_reader")])
def test_a_reach_into_another_engine_module_is_named(call, named):
    """The control: each way `measures.py` could take a figure from outside the digest (lane 74, on #939)."""
    old = '    """Applied versus estimating rates for one lot, factor by factor."""\n'
    sources = _edited("measures.py", old, old + f"    {call}\n")
    assert {fn for fn in CALLS if _reached_outside(fn, sources)} == {"cost_rate_comparison"}
    assert _reached_outside("cost_rate_comparison", sources) == {named}


def _edited(file: str, old: str, new: str) -> dict[str, str]:
    sources = _sources()
    assert sources[file].count(old) == 1, f"{old!r} is in {file} {sources[file].count(old)} times"
    return {**sources, file: sources[file].replace(old, new)}


def _moved_by(sources: dict[str, str]) -> set[str]:
    before = _sources()
    return {fn for fn in CALLS if _computation(fn, before)[0] != _computation(fn, sources)[0]}


def test_a_shared_pricing_change_reaches_every_measure_that_prices_and_only_those():
    old = "def unit_price(build: PriceBuildUp, quantity: int) -> Decimal:\n"
    assert _moved_by(_edited("pricing.py", old, old + "    quantity = quantity + 1\n")) == {
        "cost_unit_price_trend", "cost_price_composition"}


def test_an_entitys_own_arithmetic_is_part_of_the_computation():
    assert _moved_by(_edited("entities.py", "return self.hours * self.rate",
                             "return self.hours * self.rate * 2")) == set(CALLS)


def test_a_change_inside_one_measure_reaches_that_measure_alone():
    assert _moved_by(_edited("measures.py", 'getattr(applied, f), getattr(est, f)',
                             'getattr(est, f), getattr(applied, f)')) == {"cost_rate_comparison"}


def test_a_comment_or_a_docstring_is_not_a_change():
    old = '    """Applied versus estimating rates for one lot, factor by factor."""\n'
    assert _moved_by(_edited("measures.py", old, '    """Other words."""\n    # and a comment\n')) == set()


def test_a_bump_is_not_a_change_to_the_computation():
    table = next(ast.get_source_segment(src, node) for src in [_sources()["measures.py"]]
                 for node in ast.parse(src).body
                 if isinstance(node, ast.AnnAssign) and node.target.id == "METHOD_MODULE")
    now = measures.METHOD_MODULE["cost_lot_breakdown"]["version"]
    assert f'"{now}"' in table
    assert _moved_by(_edited("measures.py", table, table.replace(f'"{now}"', '"9.9.9"'))) == set()
