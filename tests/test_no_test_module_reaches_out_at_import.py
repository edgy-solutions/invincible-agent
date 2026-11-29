"""Importing a test module contacts no host and starts no tool.

Order (architect, via Chris, 2026-11-28): "No test suite may reach sandbox or the model host.
Tests use stubs." tests/conftest.py deselects `live` tests AFTER their modules are imported, so a
call in module scope, in a `skipif(...)` argument or in a `pytestmark` list fires on every
collection, live mark or not. Four modules did that: three asked docker, two of them listed the
shared model host's models, and one asked engine-lg. A precondition is asked by a fixture, so it
runs only when a test it guards runs.

What counts as running at import: module-level statements, class bodies, decorators and argument
defaults. A function body counts only when something that runs at import calls it, directly or
through helpers in its module or imported from another module under tests/.

What is refused there: an HTTP call, a socket or store connection, `os.system`, and a subprocess
whose program is not the literal "git" (git reads this checkout; it contacts nothing).

Not seen by the AST walk: a helper outside tests/, a helper called through an attribute, and a
call made by a class constructor. The last test covers the four known modules by executing them
with sockets and processes recorded.
"""
from __future__ import annotations

import ast
import runpy
import socket
import subprocess
import warnings
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_TESTS = _ROOT / "tests"

_VERBS = {"get", "post", "put", "patch", "delete", "head", "options", "request", "stream"}
_SUBPROCESS = {"run", "Popen", "check_output", "check_call", "call"}
_OPENERS = {"urlopen", "create_connection", "urlretrieve"}


def _dotted(node: ast.AST) -> str:
    parts: list[str] = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


def _program(call: ast.Call) -> str | None:
    """argv[0] when it is a literal, else None."""
    argv = call.args[0] if call.args else next(
        (k.value for k in call.keywords if k.arg == "args"), None)
    if isinstance(argv, (ast.List, ast.Tuple)) and argv.elts:
        first = argv.elts[0]
        if isinstance(first, ast.Constant) and isinstance(first.value, str):
            return first.value
    return None


def _reaches_out(call: ast.Call) -> str | None:
    name = _dotted(call.func)
    head, last = name.partition(".")[0], name.rpartition(".")[2]
    if last in _OPENERS:
        return name
    if head in ("httpx", "requests") and last in _VERBS:
        return name
    if name in ("os.system", "os.popen"):
        return name
    if name.endswith("GraphDatabase.driver"):
        return name
    if head == "weaviate" and last.startswith("connect_to"):
        return name
    if head in ("psycopg", "psycopg2") and last == "connect":
        return name
    is_subprocess = (head == "subprocess" and last in _SUBPROCESS) or name in (
        "Popen", "check_output", "check_call")
    if is_subprocess and _program(call) != "git":
        return f"{name}({_program(call) or 'a program that is not a literal'})"
    return None


def _run_at_import(node: ast.AST):
    """Every node evaluated when `node` is evaluated at import."""
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        for part in (*node.decorator_list, *node.args.defaults,
                     *filter(None, node.args.kw_defaults)):
            yield from _run_at_import(part)
        return
    if isinstance(node, ast.Lambda):
        return
    if (isinstance(node, ast.If) and isinstance(node.test, ast.Compare)
            and _dotted(node.test.left) == "__name__"):
        return
    yield node
    for child in ast.iter_child_nodes(node):
        yield from _run_at_import(child)


class _Module:
    def __init__(self, source: str):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", SyntaxWarning)
            self.tree = ast.parse(source)
        self.functions = {n.name: n for n in ast.walk(self.tree)
                          if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        self.imported = {
            a.asname or a.name: (n.module.rpartition(".")[2], a.name)
            for n in ast.walk(self.tree) if isinstance(n, ast.ImportFrom) and n.module
            for a in n.names}


class _Walk:
    """Follows calls across the modules it is given (stem -> source)."""

    def __init__(self, sources: dict[str, str]):
        self._sources = sources
        self._modules: dict[str, _Module] = {}

    def module(self, stem: str) -> _Module | None:
        if stem not in self._modules and stem in self._sources:
            self._modules[stem] = _Module(self._sources[stem])
        return self._modules.get(stem)

    def found(self, module: _Module, call: ast.Call, seen: set) -> str | None:
        hit = _reaches_out(call)
        if hit or not isinstance(call.func, ast.Name):
            return hit
        name = call.func.id
        target = name
        if name not in module.functions:
            stem, target = module.imported.get(name, ("", name))
            module = self.module(stem)
            if module is None or target not in module.functions:
                return None
        if (id(module), target) in seen:
            return None
        seen.add((id(module), target))
        for node in ast.walk(module.functions[target]):
            if isinstance(node, ast.Call):
                deeper = self.found(module, node, seen)
                if deeper:
                    return f"{name} -> {deeper}"
        return None

    def at_import(self, source: str) -> list[str]:
        """`line: what` for every call that reaches out when `source` is imported."""
        module = _Module(source)
        out = []
        for statement in module.tree.body:
            for node in _run_at_import(statement):
                if isinstance(node, ast.Call):
                    hit = self.found(module, node, set())
                    if hit:
                        out.append(f"{node.lineno}: {hit}")
        return out


def _import_calls(source: str, siblings: dict[str, str] | None = None) -> list[str]:
    return _Walk(siblings or {}).at_import(source)


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def test_no_module_under_tests_reaches_out_at_import():
    sources = {p: _read(p) for p in sorted(_TESTS.rglob("*.py")) if "__pycache__" not in p.parts}
    walk = _Walk({p.stem: s for p, s in sources.items()})
    bad = [f"{p.relative_to(_ROOT).as_posix()}:{hit}"
           for p, s in sources.items() for hit in walk.at_import(s)]
    assert not bad, (
        "importing these test modules contacts a host or starts a tool; ask the precondition in a "
        "fixture instead:\n  " + "\n  ".join(bad))


def test_the_walk_reads_the_git_calls_it_allows():
    """Non-vacuity on the real tree: the same walk sees git at import, and allows only git."""
    source = _read(_TESTS / "test_chart_version_tracks_chart_content.py")
    assert _import_calls(source) == []
    assert _import_calls(source.replace('["git", *args]', '["docker", *args]'))


# --- controls: each form is refused, and a call that does not run at import is not ------------

_HELPER = "import urllib.request\ndef up():\n    return urllib.request.urlopen('http://x')\n"

_REFUSED = {
    "module-statement": "import httpx\nhttpx.get('http://x')\n",
    "skipif-through-a-helper":
        _HELPER + "import pytest\npytestmark = pytest.mark.skipif(not up(), reason='x')\n",
    "two-helpers-deep": _HELPER + "def outer():\n    return up()\nX = outer()\n",
    "inside-an-if": _HELPER + "if not up():\n    X = 1\n",
    "class-body": _HELPER + "class T:\n    x = up()\n",
    "decorator":
        _HELPER + "import pytest\n"
                  "@pytest.mark.skipif(not up(), reason='x')\n"
                  "def test_a():\n    pass\n",
    "argument-default": _HELPER + "def test_a(x=up()):\n    pass\n",
    "docker": "import subprocess\nsubprocess.run(['docker', 'version'])\n",
    "unknown-program": "import subprocess\nCMD = ['x']\nsubprocess.run(CMD)\n",
    "socket": "import socket\nsocket.create_connection(('x', 1))\n",
    "neo4j": "from neo4j import GraphDatabase\nd = GraphDatabase.driver('bolt://x')\n",
}

_ALLOWED = {
    "in-a-test": _HELPER + "def test_a():\n    up()\n",
    "in-a-fixture": _HELPER + "import pytest\n"
                              "@pytest.fixture(autouse=True)\ndef f():\n    up()\n",
    "in-a-lambda": _HELPER + "f = lambda: up()\n",
    "under-main": _HELPER + "if __name__ == '__main__':\n    up()\n",
    "git": "import subprocess\nsubprocess.run(['git', 'ls-files'])\n",
    "a-dict-get": "import os\nX = os.environ.get('Y')\n",
}


@pytest.mark.parametrize("source", _REFUSED.values(), ids=_REFUSED)
def test_control_refused(source):
    assert len(_import_calls(source)) == 1, _import_calls(source)


@pytest.mark.parametrize("source", _ALLOWED.values(), ids=_ALLOWED)
def test_control_allowed(source):
    assert _import_calls(source) == []


def test_control_a_helper_imported_from_another_test_module_is_followed():
    importer = "from tests._helper import up\n"
    assert _import_calls(importer + "X = up()\n", {"_helper": _HELPER})
    assert _import_calls(importer, {"_helper": _HELPER}) == []


# --- behaviour: the four modules that used to, executed -----------------------------------------

_WERE_REACHING = [
    "tests/test_engine_images.py",
    "tests/test_engine_llm_connectivity.py",
    "tests/test_engine_mem0_roundtrip.py",
    "tests/graph_host/test_ratified_rows_are_served_by_the_mesh.py",
]


def _recorded(monkeypatch, path: Path) -> list[str]:
    seen: list[str] = []

    def refuse(label):
        def inner(*args, **kwargs):
            seen.append(label)
            raise OSError(f"{label} is refused in this test")
        return inner

    monkeypatch.setattr(subprocess, "Popen", refuse("subprocess"))
    monkeypatch.setattr(socket, "getaddrinfo", refuse("name lookup"))
    monkeypatch.setattr(socket.socket, "connect", refuse("connect"))
    monkeypatch.setenv("GRAPH_HOST_URL", "http://graph-host.invalid")
    monkeypatch.syspath_prepend(str(path.parent))
    runpy.run_path(str(path))
    return seen


@pytest.mark.parametrize("rel", _WERE_REACHING)
def test_executing_the_module_contacts_nothing(monkeypatch, rel):
    assert _recorded(monkeypatch, _ROOT / rel) == []


def test_control_the_recorder_sees_a_swallowed_lookup_and_a_swallowed_process(monkeypatch, tmp_path):
    probe = tmp_path / "probe.py"
    probe.write_text(
        "import subprocess, urllib.request\n"
        "for f in (lambda: urllib.request.urlopen('http://h.invalid', timeout=1),\n"
        "          lambda: subprocess.run(['docker', 'version'])):\n"
        "    try:\n"
        "        f()\n"
        "    except OSError:\n"
        "        pass\n", encoding="utf-8")
    assert _recorded(monkeypatch, probe) == ["name lookup", "subprocess"]
