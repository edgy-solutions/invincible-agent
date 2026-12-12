"""Example questions: the form (agent_fleet/<engine>/examples.yaml), the loader, the route
`GET /example_questions`, and the regression set. Expectations are read from the files, never typed
beyond the rule under test.

Run: uv run pytest tests/test_example_questions.py -q
"""
from __future__ import annotations

import ast
import re
import socket
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from src.iagent import example_questions, gateway

ROOT = Path(__file__).resolve().parents[1]
FLEET = ROOT / "agent_fleet"
_GOOD = {"cells": ["CELL_A"], "examples": [
    {"question": "How are we doing?", "verb": "mesh:aVerb"},
    {"question": "What is next?", "verb": "mesh:bVerb"}]}


@pytest.fixture(autouse=True)
def _fresh():
    example_questions.clear_cache()
    yield
    example_questions.clear_cache()


def _put(pkg: Path, engine: str, data) -> None:
    d = pkg / engine
    d.mkdir(parents=True, exist_ok=True)
    text = data if isinstance(data, str) else yaml.safe_dump(data, sort_keys=False)
    (d / "examples.yaml").write_text(text, encoding="utf-8")


def _use(monkeypatch, pkg: Path) -> None:
    monkeypatch.setattr(example_questions, "_package_dir", lambda: pkg)
    example_questions.clear_cache()


def _mut(**over):
    out = {"cells": list(_GOOD["cells"]), "examples": [dict(e) for e in _GOOD["examples"]]}
    out.update(over)
    return out


# ---- a. the loader's rules -------------------------------------------------------------------

def test_a_valid_file_is_served_with_engine_and_cells(tmp_path, monkeypatch):
    _put(tmp_path, "eng_one", _GOOD)
    _use(monkeypatch, tmp_path)
    r = example_questions.load()
    assert r.composed is True and r.invalid == []
    assert [(e["question"], e["verb"], e["engine"], e["cells"]) for e in r.examples] == [
        ("How are we doing?", "mesh:aVerb", "eng_one", ["CELL_A"]),
        ("What is next?", "mesh:bVerb", "eng_one", ["CELL_A"])]


def _bad_examples():
    ok = _GOOD["examples"]
    return {
        "unknown top-level key": {**_mut(), "extra": 1},
        "unknown entry key": _mut(examples=[{**ok[0], "other": 1}]),
        "bindings key": _mut(examples=[{**ok[0], "bindings": {}}]),
        "empty question": _mut(examples=[{"question": "  ", "verb": "mesh:aVerb"}]),
        "201-char question": _mut(examples=[{"question": "q" * 201, "verb": "mesh:aVerb"}]),
        "newline in question": _mut(examples=[{"question": "a\nb", "verb": "mesh:aVerb"}]),
        "bad verb form": _mut(examples=[{"question": "q?", "verb": "aVerb"}]),
        "empty cells": _mut(cells=[]),
        "blank cell": _mut(cells=[" "]),
        "duplicate question": _mut(examples=[ok[0], {"question": "  how ARE we   doing?",
                                                     "verb": "mesh:bVerb"}]),
        "non-mapping yaml": "- a\n- b\n",
        "unparseable yaml": "cells: [unclosed\n  examples: : :",
    }


@pytest.mark.parametrize("name", list(_bad_examples()))
def test_a_broken_file_is_refused_whole_and_a_second_file_is_still_served(
        tmp_path, monkeypatch, name):
    _put(tmp_path, "aaa_bad", _bad_examples()[name])
    _put(tmp_path, "zzz_good", {"cells": ["CELL_Z"], "examples": [
        {"question": "Fine?", "verb": "mesh:zVerb"}]})
    _use(monkeypatch, tmp_path)
    r = example_questions.load()
    assert r.composed is True
    assert [i["source"] for i in r.invalid] == ["aaa_bad/examples.yaml"], r.invalid
    assert [e["engine"] for e in r.examples] == ["zzz_good"]


def test_the_same_verb_in_two_engines_leaves_both_out_and_names_both(tmp_path, monkeypatch):
    _put(tmp_path, "e1", {"cells": ["C"], "examples": [
        {"question": "One?", "verb": "mesh:shared"}, {"question": "Own one?", "verb": "mesh:own1"}]})
    _put(tmp_path, "e2", {"cells": ["C"], "examples": [{"question": "Two?", "verb": "mesh:shared"}]})
    _use(monkeypatch, tmp_path)
    r = example_questions.load()
    assert sorted(i["source"] for i in r.invalid) == ["e1/examples.yaml", "e2/examples.yaml"]
    assert all(i["reason"].startswith("ambiguous") for i in r.invalid)
    assert [e["verb"] for e in r.examples] == ["mesh:own1"]


def test_no_files_is_not_composed(tmp_path, monkeypatch):
    _use(monkeypatch, tmp_path)
    r = example_questions.load()
    assert r.composed is False and r.examples == [] and r.invalid == []


def test_an_unlistable_directory_is_not_composed_and_never_raises(monkeypatch):
    def boom():
        raise OSError("gone")
    monkeypatch.setattr(example_questions, "_package_dir", boom)
    example_questions.clear_cache()
    assert example_questions.load().composed is False


def test_load_never_raises_when_the_parser_does(tmp_path, monkeypatch):
    _put(tmp_path, "eng_one", _GOOD)
    _use(monkeypatch, tmp_path)

    def boom(*a, **k):
        raise RuntimeError("no")
    monkeypatch.setattr(yaml, "safe_load", boom)
    r = example_questions.load()
    assert r.composed is True and r.examples == []
    assert [i["source"] for i in r.invalid] == ["eng_one/examples.yaml"]


def test_the_cache_follows_the_file(tmp_path, monkeypatch):
    _put(tmp_path, "eng_one", _GOOD)
    _use(monkeypatch, tmp_path)
    assert len(example_questions.load().examples) == 2
    _put(tmp_path, "eng_one", {"cells": ["CELL_A"], "examples": [
        {"question": "Only one that is longer?", "verb": "mesh:aVerb"}]})
    assert len(example_questions.load().examples) == 1


# ---- b. the shipped files --------------------------------------------------------------------

def _shipped_engines() -> list[str]:
    return sorted(p.parent.name for p in FLEET.glob("*/examples.yaml"))


def test_there_is_a_shipped_file():
    assert "finance_agent" in _shipped_engines()


def test_every_shipped_file_loads_clean_and_holds_three_to_five():
    r = example_questions.load()
    assert r.composed is True and r.invalid == [], r.invalid
    for engine in _shipped_engines():
        n = sum(1 for e in r.examples if e["engine"] == engine)
        assert 3 <= n <= 5, (engine, n)


# ---- c. each declared action is one the engine registers; cells are the engine's DOMAINS ------

def _domains_value(value: ast.expr, names: dict[str, str]):
    """DOMAINS as a list of strings: a list whose items are string literals or names bound earlier
    at module level to a string literal (cost_agent: `DOMAINS = [DOMAIN]`). Every engine declares a
    list. Anything else (a tuple, a call, an unbound name) is None, which the caller reports as a
    mismatch rather than a crash."""
    if not isinstance(value, ast.List):
        return None
    out = []
    for elt in value.elts:
        if isinstance(elt, ast.Constant) and isinstance(elt.value, str):
            out.append(elt.value)
        elif isinstance(elt, ast.Name) and elt.id in names:
            out.append(names[elt.id])
        else:
            return None
    return out


def _check_against_main(main_text: str, cells: list[str], verbs: list[str]) -> list[str]:
    """Problems: DOMAINS (a module-level list of string literals, or of names bound at module level
    to one) must equal `cells`; each verb must occur as a string constant in the engine's main.py.
    The module is parsed, never imported."""
    tree = ast.parse(main_text)
    domains = None
    names: dict[str, str] = {}
    for node in tree.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1
                and isinstance(node.targets[0], ast.Name)
                and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)):
            names[node.targets[0].id] = node.value.value
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "DOMAINS" for t in node.targets):
            domains = _domains_value(node.value, names)
        elif (isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
              and node.target.id == "DOMAINS" and node.value is not None):
            domains = _domains_value(node.value, names)
    consts = {n.value for n in ast.walk(tree) if isinstance(n, ast.Constant)
              and isinstance(n.value, str)}
    problems = []
    if domains != list(cells):
        problems.append(f"cells {cells} differ from DOMAINS {domains}")
    problems += [f"verb {v} is not in main.py" for v in verbs if v not in consts]
    return problems


@pytest.mark.parametrize("engine", _shipped_engines())
def test_the_declared_verbs_are_registered_and_cells_are_the_engines_domains(engine):
    data = yaml.safe_load((FLEET / engine / "examples.yaml").read_text(encoding="utf-8"))
    main = (FLEET / engine / "main.py").read_text(encoding="utf-8")
    assert _check_against_main(main, data["cells"], [e["verb"] for e in data["examples"]]) == []


def test_control_a_verb_main_does_not_hold_is_caught():
    text = 'DOMAINS = ["C"]\nX = "mesh:held"\n'
    assert _check_against_main(text, ["C"], ["mesh:held"]) == []
    assert _check_against_main(text, ["C"], ["mesh:held", "mesh:missing"]) == [
        "verb mesh:missing is not in main.py"]


def test_control_cells_that_differ_from_domains_are_caught():
    text = 'DOMAINS = ["C"]\nX = "mesh:held"\n'
    assert _check_against_main(text, ["D"], ["mesh:held"])
    assert _check_against_main("X = 1\n", ["C"], [])


def test_control_domains_through_a_module_constant_is_read_and_still_checked():
    text = 'DOMAIN = "C"\nDOMAINS = [DOMAIN]\nX = "mesh:held"\n'
    assert _check_against_main(text, ["C"], ["mesh:held"]) == []
    assert _check_against_main(text, ["D"], ["mesh:held"])
    # a name never bound to a string literal is a mismatch, not a crash
    assert _check_against_main('DOMAINS = [C]\n', ["C"], [])  # unbound, even when its name is the cell
    # only the list form is read: a tuple of the right value is still a mismatch
    assert _check_against_main('DOMAINS = ("C",)\n', ["C"], [])


def test_finance_verbs_are_rows_of_its_verb_table_and_none_is_a_lookup():
    from agent_fleet.finance_agent import main as fin
    table = {v["verb"] for v in fin.VERBS}
    lookups = {"mesh:finCalendarPeriods", "mesh:finHierarchyChildren", "mesh:finDrillRows"}
    data = yaml.safe_load((FLEET / "finance_agent" / "examples.yaml").read_text(encoding="utf-8"))
    for e in data["examples"]:
        assert e["verb"] in table, e["verb"]
        assert e["verb"] not in lookups, e["verb"]


# ---- d. no customer context, no instance ----------------------------------------------------

def _context_problems(q: str) -> list[str]:
    out = []
    if re.search(r"\b[A-Z]{2,}-[A-Z0-9-]+\b", q):
        out.append("an id-shaped token")
    if re.search(r"\blot \d+\b", q, re.I):
        out.append("a lot number")
    if "http" in q:
        out.append("a url")
    if "@" in q:
        out.append("an address")
    if re.search(r"\d", q):
        out.append("a digit")
    return out


def test_no_shipped_question_names_an_instance():
    for e in example_questions.load().examples:
        assert _context_problems(e["question"]) == [], e["question"]


@pytest.mark.parametrize("q", [
    "what is the burn rate on NP-MERIDIAN", "how concentrated is purchasing on lot 4",
    "see http://x", "mail a@b", "last 3 periods"])
def test_control_a_question_with_context_is_caught(q):
    assert _context_problems(q)


# ---- e. no model call ------------------------------------------------------------------------

_PROBE = r"""
import sys
sys.path[:0] = [{root!r}, {root!r} + "/src"]
from iagent import example_questions
r = example_questions.load()
engines = {engines!r}
bad = sorted(m for m in sys.modules
             if m.split(".")[0] in ("baml_client", "openai", "anthropic", "litellm", "httpx", "requests")
             or any(m == "agent_fleet." + e + ".main" for e in engines))
print("PROBE", len(r.examples), r.invalid, bad)
"""


def test_loading_imports_nothing_that_reaches_a_model_or_an_engine():
    engines = sorted(p.name for p in FLEET.iterdir() if p.is_dir())
    code = _PROBE.format(root=ROOT.as_posix(), engines=engines)
    p = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=300)
    line = [ln for ln in p.stdout.splitlines() if ln.startswith("PROBE ")]
    assert len(line) == 1, p.stderr[-1500:]
    shipped = sum(len(yaml.safe_load((FLEET / e / "examples.yaml").read_text(encoding="utf-8"))
                      ["examples"]) for e in _shipped_engines())
    assert line[0] == f"PROBE {shipped} [] []", line[0]


def test_load_needs_no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("a connect was attempted")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    example_questions.clear_cache()
    r = example_questions.load()
    assert sum(1 for e in r.examples if e["engine"] == "finance_agent") == 5


# ---- f. the route ----------------------------------------------------------------------------

def _User(cells, default=None):
    from iagent.auth import User
    from iagent.authz.topaz_client import EntitlementCell, Entitlements
    cs = [EntitlementCell(persona=p, domain=d) for p, d in cells]
    return User(id="u1", authz_id="alice@example.com", entitlement_source="none",
                entitled_domains=[d for _, d in cells],
                entitlements=Entitlements(cells=cs, default=cs[0] if (default and cs) else None))


def _get(user, params=None):
    gateway.app.dependency_overrides[gateway.get_current_user] = lambda: user
    try:
        with TestClient(gateway.app) as c:
            return c.get("/example_questions", params=params)
    finally:
        gateway.app.dependency_overrides.clear()


def test_the_finance_holder_gets_the_five():
    r = _get(_User([("ANALYST", "PROGRAM_FINANCE")], default=True))
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["composed"] is True and j["invalid"] == []
    assert len(j["examples"]) == 5 and {e["engine"] for e in j["examples"]} == {"finance_agent"}
    assert j["domains"] == ["PROGRAM_FINANCE"]


def test_the_cost_holder_gets_the_cost_examples_and_no_finance_ones():
    data = yaml.safe_load((FLEET / "cost_agent" / "examples.yaml").read_text(encoding="utf-8"))
    r = _get(_User([("COST_ANALYST", "PRODUCTION_COST")], default=True))
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["composed"] is True and j["invalid"] == []
    assert [e["question"] for e in j["examples"]] == [e["question"] for e in data["examples"]]
    assert {e["engine"] for e in j["examples"]} == {"cost_agent"}


def test_the_sustainment_holder_gets_the_safety_examples_and_no_finance_or_cost_ones():
    data = yaml.safe_load((FLEET / "safety_agent" / "examples.yaml").read_text(encoding="utf-8"))
    r = _get(_User([("SAFETY_ENGINEER", "SUSTAINMENT")], default=True))
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["composed"] is True and j["invalid"] == []
    assert [e["question"] for e in j["examples"]] == [e["question"] for e in data["examples"]]
    assert len(j["examples"]) == 5 and {e["engine"] for e in j["examples"]} == {"safety_agent"}


def test_a_caller_without_the_domain_gets_none():
    r = _get(_User([("OTHER", "OTHER_DOMAIN")], default=True))
    assert r.status_code == 200, r.text
    assert r.json()["composed"] is True and r.json()["examples"] == []


def test_a_cell_not_held_is_refused_as_askable_measures_does():
    user = _User([("ANALYST", "PROGRAM_FINANCE")], default=True)
    r = _get(user, {"active_persona": "ANALYST", "active_domains": ["SOMEWHERE_ELSE"]})
    assert r.status_code == 403
    assert _get(user, {"active_persona": "ANALYST"}).status_code == 400
    ok = _get(user, {"active_persona": "ANALYST", "active_domains": ["PROGRAM_FINANCE"]})
    assert ok.status_code == 200 and len(ok.json()["examples"]) == 5


def test_an_invalid_file_is_named_and_the_valid_one_still_served(tmp_path, monkeypatch):
    _put(tmp_path, "aaa_bad", "- not a mapping\n")
    _put(tmp_path, "zzz_good", {"cells": ["PROGRAM_FINANCE"], "examples": [
        {"question": "Fine?", "verb": "mesh:zVerb"}]})
    _use(monkeypatch, tmp_path)
    j = _get(_User([("ANALYST", "PROGRAM_FINANCE")], default=True)).json()
    assert [i["source"] for i in j["invalid"]] == ["aaa_bad/examples.yaml"]
    assert [e["engine"] for e in j["examples"]] == ["zzz_good"]


# ---- g. the regression set -------------------------------------------------------------------

def _generator():
    import importlib.util
    spec = importlib.util.spec_from_file_location(
        "generate_example_question_set", ROOT / "scripts" / "generate_example_question_set.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_the_committed_set_is_what_the_generator_produces_now():
    gen = _generator()
    assert gen.OUT.read_bytes().decode("utf-8") == gen.render(gen.build())
    assert b"\r" not in gen.OUT.read_bytes()


def test_every_shipped_example_has_exactly_one_row():
    rows = yaml.safe_load(_generator().OUT.read_text(encoding="utf-8"))
    for e in example_questions.load().examples:
        hits = [r for r in rows if r["question"] == e["question"]]
        assert len(hits) == 1 and hits[0]["expect"]["verb_iri"] == e["verb"], e
        assert hits[0]["expect"]["slots"] == {} and hits[0]["kind"] == "route"
    assert len(rows) == len(example_questions.load().examples)
