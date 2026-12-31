"""The two shared-shape output rows say what the providers actually emit.

`InstanceResolution` and `InstanceEnumeration` are declared once, in `policy/outputs`, for engines
that each build their own dicts. This module reads each provider's source with `ast` (it imports no
engine) and holds that every name a row declares is a key the provider really puts on a candidate
(resolution) or a member (enumeration), that every resolution provider carries the four candidate
keys, and that every enumeration answer carries `outcome` and `members`. The Enumeration row
declares no measure and never names `count`, which describes the list. Each row has a mutation
control: a fabricated name is reported missing by the same `_missing` function the seals use.
Safety builds members as `{"instance_id": ..., **member}`, so for a dict that spreads, the helper
also reads the `{"identifier", "label"}` literals the spread comes from.

Two seals answer Lane 1's review. `score` is never summed: its loaded `additive_over` is empty,
and a copy of the row declaring `[instance_id]` is caught. And the provider check is not
vacuous on real sources: each provider's source, with `score` renamed, is reported missing
`score`, and with `class_uri` renamed, is reported missing exactly `class_uri`.

Two seals answer gov's review.
- Each listed provider registers the verb (`mesh:resolveInstance` or `mesh:enumerateInstances`),
  and every such registration's `output_uri` resolves to the row's URI. The registration is read as
  code, not searched as text, so a docstring naming the verb does not count.
- Each resolution provider's `score` is a number at every place it is set.
Each seal has controls: a registration's URI changed, a registration's verb renamed, and each
score site made text.
"""
from __future__ import annotations

import ast
import copy
import re
from pathlib import Path

import pytest

from agent_fleet.utils.output_rows import load_output_rows

ROOT = Path(__file__).resolve().parents[2]
RES_URI = "http://invincible-agent/mesh#InstanceResolution"
ENUM_URI = "http://invincible-agent/mesh#InstanceEnumeration"

# engine -> (file that builds the candidates, file that registers mesh:resolveInstance)
RESOLUTION_PROVIDERS = {
    "D": ("agent_fleet/datahub_wrapper/datahub_answers.py", "agent_fleet/datahub_wrapper/main.py"),
    "E": ("agent_fleet/neo4j_expert/main.py", "agent_fleet/neo4j_expert/main.py"),
    "O": ("agent_fleet/ontology_service/instance_resolution.py",
          "agent_fleet/ontology_service/main.py"),
    "P": ("agent_fleet/planning_agent/main.py", "agent_fleet/planning_agent/main.py"),
    "cost": ("agent_fleet/cost_agent/instances.py", "agent_fleet/cost_agent/main.py"),
    "fin": ("agent_fleet/finance_agent/main.py", "agent_fleet/finance_agent/main.py"),
    "saf": ("agent_fleet/safety_agent/instances.py", "agent_fleet/safety_agent/main.py"),
}
# engine -> (file that builds the members, file that registers mesh:enumerateInstances)
ENUMERATION_PROVIDERS = {
    "P": ("agent_fleet/planning_agent/main.py", "agent_fleet/planning_agent/main.py"),
    "cost": ("agent_fleet/cost_agent/instances.py", "agent_fleet/cost_agent/main.py"),
    "fin": ("agent_fleet/finance_agent/main.py", "agent_fleet/finance_agent/main.py"),
    "saf": ("agent_fleet/safety_agent/instances.py", "agent_fleet/safety_agent/main.py"),
}
CANDIDATE_CORE = {"instance_id", "class_uri", "label", "score"}


def _tree(rel: str) -> ast.AST:
    return ast.parse((ROOT / rel).read_text(encoding="utf-8"))


def _dict_keysets(tree: ast.AST):
    """(string keys, has_spread) of every dict literal."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            keys = {k.value for k in node.keys
                    if isinstance(k, ast.Constant) and isinstance(k.value, str)}
            yield keys, any(k is None for k in node.keys)


def _candidate_keys(rel: str) -> set:
    return _candidate_keys_in(_tree(rel))


def _candidate_keys_in(tree: ast.AST) -> set:
    out: set = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "InstanceCandidate":
            out |= {s.target.id for s in node.body
                    if isinstance(s, ast.AnnAssign) and isinstance(s.target, ast.Name)}
    for keys, _ in _dict_keysets(tree):
        if {"instance_id", "score"} <= keys:
            out |= keys
    return out


def _member_keys(rel: str) -> set:
    tree = _tree(rel)
    out: set = set()
    spreads = False
    for keys, spread in _dict_keysets(tree):
        if "instance_id" in keys and "score" not in keys:
            if "label" in keys:
                out |= keys
            elif spread:
                out |= keys
                spreads = True
    if spreads:  # the spread's source: {"identifier", "label"} literals
        for keys, _ in _dict_keysets(tree):
            if {"identifier", "label"} <= keys and "instance_id" not in keys:
                out |= keys
    return out


def _answer_keys(rel: str) -> set:
    out: set = set()
    for keys, _ in _dict_keysets(_tree(rel)):
        if {"outcome", "members"} <= keys:
            out |= keys
    return out


def _row_names(row) -> set:
    return set(row.grain) | set(row.dimensions) | set(row.measures)


def _missing(row_names, provider_keys) -> set:
    return set(row_names) - set(provider_keys)


@pytest.fixture(scope="module")
def rows():
    return load_output_rows(ROOT / "policy" / "outputs")


def test_rows_load_under_their_uris(rows):
    assert RES_URI in rows and ENUM_URI in rows


@pytest.mark.parametrize("engine", list(RESOLUTION_PROVIDERS), ids=lambda e: f"engine-{e}")
def test_resolution_row_matches_provider(rows, engine):
    keys = _candidate_keys(RESOLUTION_PROVIDERS[engine][0])
    assert CANDIDATE_CORE <= keys, CANDIDATE_CORE - keys
    assert _missing(_row_names(rows[RES_URI]), keys) == set()


@pytest.mark.parametrize("engine", list(ENUMERATION_PROVIDERS), ids=lambda e: f"engine-{e}")
def test_enumeration_row_matches_provider(rows, engine):
    path = ENUMERATION_PROVIDERS[engine][0]
    assert _missing(_row_names(rows[ENUM_URI]), _member_keys(path)) == set()
    assert {"outcome", "members"} <= _answer_keys(path)


def test_enumeration_row_has_no_measures_and_no_count(rows):
    row = rows[ENUM_URI]
    assert not row.measures
    assert "count" not in _row_names(row)


def test_mutation_resolution_extra_name_is_reported():
    names = _row_names(load_output_rows(ROOT / "policy" / "outputs")[RES_URI]) | {"relevance"}
    assert any("relevance" in _missing(names, _candidate_keys(b))
               for b, _ in RESOLUTION_PROVIDERS.values())


def test_mutation_enumeration_extra_name_is_reported():
    names = _row_names(load_output_rows(ROOT / "policy" / "outputs")[ENUM_URI]) | {"count"}
    assert any("count" in _missing(names, _member_keys(p))
               for p, _ in ENUMERATION_PROVIDERS.values())


def test_candidate_helper_is_not_vacuous():
    assert _candidate_keys("agent_fleet/utils/output_rows.py") == set()


def _score_is_never_summed(row) -> bool:
    return row.measures["score"].additive_over == ()


def test_score_is_never_summed(rows):
    assert _score_is_never_summed(rows[RES_URI])


def test_control_score_summed_over_instances_is_caught(tmp_path):
    src = (ROOT / "policy" / "outputs" / "InstanceResolution.yaml").read_text(encoding="utf-8")
    mutated, n = re.subn(r"additive_over: \[\]", "additive_over: [instance_id]", src)
    assert n == 1
    (tmp_path / "InstanceResolution.yaml").write_text(mutated, encoding="utf-8")
    assert not _score_is_never_summed(load_output_rows(tmp_path)[RES_URI])


def _renamed(rel: str, name: str, to: str) -> ast.AST:
    """The provider's source with `name` renamed as a dict key and as a class field."""
    src = (ROOT / rel).read_text(encoding="utf-8")
    src, n = re.subn(rf"([\"']){name}\1", rf"\g<1>{to}\1", src)
    src, m = re.subn(rf"^(\s+){name}(\s*:)", rf"\g<1>{to}\2", src, flags=re.M)
    assert n + m > 0, f"{rel} has no {name!r} to rename"
    return ast.parse(src)


@pytest.mark.parametrize("engine", list(RESOLUTION_PROVIDERS), ids=lambda e: f"engine-{e}")
def test_control_provider_without_score_is_reported(rows, engine):
    keys = _candidate_keys_in(_renamed(RESOLUTION_PROVIDERS[engine][0], "score", "relevance"))
    assert "score" in _missing(_row_names(rows[RES_URI]), keys)


@pytest.mark.parametrize("engine", list(RESOLUTION_PROVIDERS), ids=lambda e: f"engine-{e}")
def test_control_provider_without_class_uri_is_reported_alone(rows, engine):
    keys = _candidate_keys_in(_renamed(RESOLUTION_PROVIDERS[engine][0], "class_uri", "kind_iri"))
    assert _missing(_row_names(rows[RES_URI]), keys) == {"class_uri"}


# Each listed provider registers the verb with this row's URI as its output (gov's ask 1 on #697).
# Three registration forms are read: `verb=` / `output_uri=` keywords with a literal, the same
# keywords with `MESH + "..."`, and a dict with "verb" / "output_uri" keys. A name in a
# concatenation resolves only through a module-level string constant of that file.
SHAPES = {
    "resolution": ("mesh:resolveInstance", RES_URI, "InstanceResolution",
                   {e: reg for e, (_, reg) in RESOLUTION_PROVIDERS.items()}),
    "enumeration": ("mesh:enumerateInstances", ENUM_URI, "InstanceEnumeration",
                    {e: reg for e, (_, reg) in ENUMERATION_PROVIDERS.items()}),
}
REGISTRATIONS = [(shape, engine) for shape, (_, _, _, regs) in SHAPES.items() for engine in regs]


def _string_constants(tree: ast.AST) -> dict:
    return {t.id: n.value.value for n in getattr(tree, "body", [])
            if isinstance(n, ast.Assign) and isinstance(n.value, ast.Constant)
            and isinstance(n.value.value, str) for t in n.targets if isinstance(t, ast.Name)}


def _resolve_str(expr, env: dict):
    if isinstance(expr, ast.Constant) and isinstance(expr.value, str):
        return expr.value
    if isinstance(expr, ast.Name):
        return env.get(expr.id)
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, ast.Add):
        left, right = _resolve_str(expr.left, env), _resolve_str(expr.right, env)
        return left + right if left is not None and right is not None else None
    return None


def _registered_outputs(tree: ast.AST, verb: str) -> list:
    """The resolved `output_uri` of every registration of `verb` (None where it can't resolve)."""
    env = _string_constants(tree)
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            kw = {k.arg: k.value for k in node.keywords if k.arg}
        elif isinstance(node, ast.Dict):
            kw = {k.value: v for k, v in zip(node.keys, node.values)
                  if isinstance(k, ast.Constant) and isinstance(k.value, str)}
        else:
            continue
        if "verb" in kw and "output_uri" in kw and _resolve_str(kw["verb"], env) == verb:
            out.append(_resolve_str(kw["output_uri"], env))
    return out


@pytest.mark.parametrize("shape,engine", REGISTRATIONS, ids=lambda x: x)
def test_provider_registers_the_verb_with_the_row_uri(shape, engine):
    verb, uri, _, regs = SHAPES[shape]
    outputs = _registered_outputs(_tree(regs[engine]), verb)
    assert outputs, f"{regs[engine]} registers no {verb}"
    assert set(outputs) == {uri}, outputs


def _registration_mutated(src: str, verb: str, old: str, new: str) -> str:
    """`src` with the output URI of the first registration of `verb` changed from `old` to `new`."""
    m = re.search(rf'(?:\bverb=|"verb":\s*)"{re.escape(verb)}"', src)
    assert m, f"no registration of {verb}"
    i = src.index(f'{old}"', m.end())
    assert i - m.end() < 400, "the output URI is not in this registration"
    return src[:i] + new + src[i + len(old):]


@pytest.mark.parametrize("shape,engine", REGISTRATIONS, ids=lambda x: x)
def test_control_a_registration_with_another_output_uri_is_caught(shape, engine):
    verb, uri, local, regs = SHAPES[shape]
    src = (ROOT / regs[engine]).read_text(encoding="utf-8")
    other = {"resolution": "InstanceMatch", "enumeration": "InstanceList"}[shape]
    outputs = _registered_outputs(ast.parse(_registration_mutated(src, verb, local, other)), verb)
    assert uri.replace(local, other) in outputs and set(outputs) != {uri}


@pytest.mark.parametrize("shape,engine", REGISTRATIONS, ids=lambda x: x)
def test_control_a_renamed_registration_verb_is_caught(shape, engine):
    verb, _, _, regs = SHAPES[shape]
    src = (ROOT / regs[engine]).read_text(encoding="utf-8")
    mutated, n = re.subn(rf'(\bverb=|"verb":\s*)"{re.escape(verb)}"',
                         r'\1"mesh:lookupInstance"', src)
    assert n >= 1
    assert _registered_outputs(ast.parse(mutated), verb) == []


# `score` is a number in each resolution provider (gov's ask 2 on #697), read statically as #696
# reads its measures. A score site is a candidate dict's "score" value, a `score=` keyword of an
# `InstanceCandidate(...)` call, or the `score` field annotation of a class `InstanceCandidate`.
# A value is a number if it is a numeric literal; a call to round, float, int, len or abs; min or
# max of numbers; a call to a function of the same file annotated `-> int` or `-> float`; an
# attribute `<x>.<field>` where that file's `InstanceCandidate` annotates `<field>` int or float;
# a conditional or sum of numbers; or a local name whose every assignment in its function is one.
NUMBER_TYPES = {"int", "float"}
NUMBER_CALLS = {"round", "float", "int", "len", "abs"}


def _parents(tree: ast.AST) -> dict:
    return {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}


def _candidate_number_fields(tree: ast.AST) -> set:
    return {s.target.id for node in ast.walk(tree)
            if isinstance(node, ast.ClassDef) and node.name == "InstanceCandidate"
            for s in node.body if isinstance(s, ast.AnnAssign) and isinstance(s.target, ast.Name)
            and isinstance(s.annotation, ast.Name) and s.annotation.id in NUMBER_TYPES}


def _number_functions(tree: ast.AST) -> set:
    return {n.name for n in ast.walk(tree)
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
            and isinstance(n.returns, ast.Name) and n.returns.id in NUMBER_TYPES}


def _is_number(expr, tree, parents, seen=frozenset()) -> bool:
    again = lambda e: _is_number(e, tree, parents, seen)  # noqa: E731
    if isinstance(expr, ast.Constant):
        return isinstance(expr.value, (int, float)) and not isinstance(expr.value, bool)
    if isinstance(expr, ast.IfExp):
        return again(expr.body) and again(expr.orelse)
    if isinstance(expr, ast.BinOp) and isinstance(expr.op, (ast.Add, ast.Sub, ast.Mult, ast.Div)):
        return again(expr.left) and again(expr.right)
    if isinstance(expr, ast.Call) and isinstance(expr.func, ast.Name):
        if expr.func.id in NUMBER_CALLS:
            return True
        if expr.func.id in {"min", "max"}:
            return bool(expr.args) and all(again(a) for a in expr.args)
        return expr.func.id in _number_functions(tree)
    if isinstance(expr, ast.Attribute):
        return expr.attr in _candidate_number_fields(tree)
    if isinstance(expr, ast.Name) and expr.id not in seen:
        fn = expr
        while fn in parents and not isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            fn = parents[fn]
        values = [n.value for n in ast.walk(fn) if isinstance(n, ast.Assign)
                  for t in n.targets if isinstance(t, ast.Name) and t.id == expr.id]
        return bool(values) and all(_is_number(v, tree, parents, seen | {expr.id}) for v in values)
    return False


def _score_sites(tree: ast.AST) -> list:
    """(kind, owner, index) for every score site, in walk order."""
    sites = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == "InstanceCandidate":
            sites += [("field", node, i) for i, s in enumerate(node.body)
                      if isinstance(s, ast.AnnAssign) and isinstance(s.target, ast.Name)
                      and s.target.id == "score"]
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
              and node.func.id == "InstanceCandidate"):
            sites += [("keyword", node, i) for i, k in enumerate(node.keywords) if k.arg == "score"]
        elif isinstance(node, ast.Dict):
            keys = [k.value if isinstance(k, ast.Constant) else None for k in node.keys]
            if "instance_id" in keys and "score" in keys:
                sites.append(("dict", node, keys.index("score")))
    return sites


def _non_number_score_lines(tree: ast.AST) -> set:
    parents = _parents(tree)
    bad = set()
    for kind, owner, i in _score_sites(tree):
        if kind == "field":
            ann = owner.body[i].annotation
            ok, line = isinstance(ann, ast.Name) and ann.id in NUMBER_TYPES, owner.body[i].lineno
        elif kind == "keyword":
            value = owner.keywords[i].value
            ok, line = _is_number(value, tree, parents), value.lineno
        else:
            ok, line = _is_number(owner.values[i], tree, parents), owner.values[i].lineno
        if not ok:
            bad.add(line)
    return bad


@pytest.mark.parametrize("engine", list(RESOLUTION_PROVIDERS), ids=lambda e: f"engine-{e}")
def test_provider_score_is_a_number(engine):
    tree = _tree(RESOLUTION_PROVIDERS[engine][0])
    assert _score_sites(tree), "no score site found; the check would pass vacuously"
    assert _non_number_score_lines(tree) == set()


def _as_text(tree: ast.AST, n: int):
    """A copy of `tree` with score site `n` made text, and that site's line."""
    tree = copy.deepcopy(tree)
    kind, owner, i = _score_sites(tree)[n]
    if kind == "field":
        owner.body[i].annotation = ast.Name(id="str", ctx=ast.Load())
        return tree, owner.body[i].lineno
    holder, attr = (owner.keywords[i], "value") if kind == "keyword" else (owner.values, i)
    value = getattr(holder, attr) if kind == "keyword" else holder[attr]
    wrapped = ast.Call(func=ast.Name(id="str", ctx=ast.Load()), args=[value], keywords=[])
    ast.copy_location(wrapped, value)
    if kind == "keyword":
        holder.value = wrapped
    else:
        holder[attr] = wrapped
    return tree, value.lineno


@pytest.mark.parametrize("engine", list(RESOLUTION_PROVIDERS), ids=lambda e: f"engine-{e}")
def test_control_each_score_site_made_text_is_caught(engine):
    """A value made text is caught at its own line alone. A field annotated `str` is caught at its
    own line, and also at every `<x>.score` read through it (O's four candidate dicts)."""
    tree = _tree(RESOLUTION_PROVIDERS[engine][0])
    for n, (kind, _, _) in enumerate(_score_sites(tree)):
        mutated, line = _as_text(tree, n)
        bad = _non_number_score_lines(mutated)
        assert line in bad and (kind == "field" or bad == {line}), (n, line, bad)


def test_control_cost_score_emitted_as_a_string_is_caught():
    src = (ROOT / "agent_fleet/cost_agent/instances.py").read_text(encoding="utf-8")
    mutated, n = re.subn(r'"score": round\(min\(score, 1\.0\), 3\)',
                         '"score": str(round(min(score, 1.0), 3))', src)
    assert n == 1
    assert len(_non_number_score_lines(ast.parse(mutated))) == 1


def test_control_a_score_assigned_text_in_its_function_is_caught():
    src = (ROOT / "agent_fleet/safety_agent/instances.py").read_text(encoding="utf-8")
    mutated, n = re.subn(r"score = _score\(identifier, m\)",
                         "score = str(_score(identifier, m))", src)
    assert n == 1
    assert _non_number_score_lines(ast.parse(mutated))
