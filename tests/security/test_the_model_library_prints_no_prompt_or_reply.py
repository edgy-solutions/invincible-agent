"""THE MODEL LIBRARY PRINTS NO PROMPT AND NO REPLY, WHATEVER THE ENVIRONMENT SAYS.

BAML prints the whole prompt and the whole reply of every call to the process's output at its default
level, and so to the service log. `agent_fleet/utils/model_library_log.py` turns that off, and each engine
imports it before the generated client.

Each run here is the REAL library (0.219.0) in a process of its own, because it writes past Python to the
process's own output. The model is a stub on 127.0.0.1 that answers one call well, one with a 500 and one
with a reply that does not parse. Engine O is driven through its own route; Engines E, A, W and F through
the client each has configured for itself. Engines O and E have started first: their app is imported and
its real startup has run, with every store at an address where nothing listens and registration left off,
as it is by default.

`error` prints nothing of these calls in 0.219.0, so what is printed cannot tell it from `off`. The value
in force after the calls can, and it is read from the process, where the library reads it (saf's ruling of
2026-12-24).

KNOWN LIMITS. Engines B and C import only the client's types; their import order is read from the source,
as is everyone else's. `tests/eval/planning_eval_runner.py`, which a person runs in their own terminal, is
not covered.
"""
from __future__ import annotations

import ast
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("baml_py")

ROOT = Path(__file__).resolve().parents[2]
PROMPT, REPLY = "PROMPT-4417-WORD", "REPLY-9023-WORD"
THE_PLACE = "agent_fleet/utils/model_library_log.py"

# The stub answers by the word the prompt holds, so one process makes all three calls.
CHILD = '''
import asyncio, http.server, json, os, sys, threading
PROMPT, REPLY, SETUP = sys.argv[1:4]
seen = []
INTENT = {"mode": "ONE_SHOT", "entity_refs": [REPLY], "confidence": 0.9, "reasoning": REPLY}
GRAPH = {"confidence_score": 0.9, "referenced_uris": [REPLY], "data": {"tool_list": [REPLY], "safety_warnings": [], "short_answer": REPLY}}
class Stub(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_POST(self):
        asked = self.rfile.read(int(self.headers["content-length"])).decode()
        case = next(c for c in ("refused", "unread", "good") if f"{PROMPT}-{c}" in asked)
        seen.append(case)
        text = REPLY + " is not an object" if case == "unread" else json.dumps(GRAPH if "Neo4j" in asked else INTENT)
        body = json.dumps({"id": "x", "object": "chat.completion", "created": 1, "model": "m",
            "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": text}}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 1, "total_tokens": 2}})
        if case == "refused": body = json.dumps({"error": {"message": REPLY}})
        self.send_response(500 if case == "refused" else 200)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(body)))
        self.end_headers(); self.wfile.write(body.encode())
server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stub)
threading.Thread(target=server.serve_forever, daemon=True).start()
os.environ.update(SMOLAGENTS_PROVIDER="openai", OPENAI_API_KEY="none", OPENAI_MODEL="m",
                  OPENAI_BASE_URL=f"http://127.0.0.1:{server.server_port}/v1")
exec(SETUP)
said = {}
for case in ("good", "refused", "unread"):
    try:
        asyncio.run(ask(f"{PROMPT}-{case}")); said[case] = "answered"
    except Exception as exc:
        said[case] = type(exc).__name__
import subprocess
from baml_py.logging import get_log_level
# What a program started from here inherits. `os.environ` does not see a `putenv`.
in_force = subprocess.run([sys.executable, "-c", "import os; print(os.environ.get('BAML_LOG', ''))"],
                          capture_output=True, text=True, check=True).stdout.strip()
print("RESULT " + json.dumps({"said": said, "seen": seen, "level": get_log_level(), "started": globals().get("started"),
                              "in_force": in_force}), flush=True)
os._exit(0)  # a started engine keeps threads that ask for its stores again
'''

THE_CLIENT = """
from baml_client import b
from agent_fleet.llm_utils import init_baml_client
client = init_baml_client(b)
def ask(words): return client.ExtractIntent(words)
"""
WITHOUT = "sys.path.insert(0, 'baml_shared/baml_client')\n" + THE_CLIENT
WITH = "from agent_fleet.utils import model_library_log\n" + WITHOUT
START = """
from fastapi.testclient import TestClient
running = TestClient({}.app)
running.__enter__()  # runs the startup, and raises if it fails
started = True
"""
ENGINE_O = """
import agent_fleet.ontology_service.main as engine
engine.ENABLE_AGENTIC_AUTH = False
""" + START.format("engine") + """
def ask(words): return engine.route_intent(engine.RouteIntentRequest(query=words))
"""
ENGINE_E = """
sys.path.insert(0, 'baml_shared/baml_client')
import agent_fleet.neo4j_expert.main as main
import agent_fleet.neo4j_expert.service as engine
""" + START.format("main") + """
def ask(words): return engine.b.FormatGraphResponse(words, "Mechanic")
"""
ANOTHER = """
sys.path[:0] = ["baml_shared/baml_client", "agent_fleet/restate_analyst"]  # A imports its own `orchestrator` as its image does
import agent_fleet.{} as engine
def ask(words): return engine.b.ExtractIntent(words)
"""
ENGINES = {"engine-o": ENGINE_O, "engine-e": ENGINE_E, "engine-a": ANOTHER.format("restate_analyst.main"),
           "engine-w": ANOTHER.format("weaviate_expert.service"), "engine-f": ANOTHER.format("presentation_agent.main")}

# Port 9 on this machine: nothing listens, so a startup asks every store it would ask and is refused.
NOWHERE = {"NEO4J_URI": "bolt://127.0.0.1:9", "JENA_SPARQL_ENDPOINT": "http://127.0.0.1:9/mesh/sparql",
           "WEAVIATE_HTTP_HOST": "127.0.0.1:9", "WEAVIATE_GRPC_HOST": "127.0.0.1:9",
           "TOPAZ_AUTHORIZER_URL": "http://127.0.0.1:9", "TOPAZ_DIRECTORY_URL": "http://127.0.0.1:9",
           "MESH_REGISTER_ON_STARTUP": "false"}


def _run(setup: str, outside: str | None) -> tuple[str, dict]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("BAML_") and not k.endswith("_SECRET")}
    env.update(NOWHERE)
    env["PYTHONPATH"] = os.pathsep.join((str(ROOT), str(ROOT / "src")))
    if outside is not None:
        env["BAML_LOG"] = outside
    ran = subprocess.run([sys.executable, "-c", CHILD, PROMPT, REPLY, setup], cwd=ROOT, env=env, text=True,
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=240)
    results = [line for line in ran.stdout.splitlines() if line.startswith("RESULT ")]
    assert ran.returncode == 0 and len(results) == 1, ran.stdout[-3000:]
    return ran.stdout, json.loads(results[0][7:])


def _silent(printed: str, result: dict) -> None:
    # The three calls were made and ended the three ways, so there was something to print.
    assert result["seen"][0] == "good" and set(result["seen"]) == {"good", "refused", "unread"}, result
    assert result["said"]["good"] == "answered", result
    assert "answered" not in (result["said"]["refused"], result["said"]["unread"]), result
    for word in (PROMPT, REPLY):
        assert word not in printed, printed[:3000]
    # `error` prints nothing of these three calls either, in this version. Only `off` says so by its name.
    assert (result["in_force"], result["level"]) == ("off", "OFF"), result


def test_the_library_does_print_them_when_nothing_stops_it():
    printed, _ = _run(WITHOUT, None)
    assert printed.count(PROMPT) >= 3 and REPLY in printed, printed[:3000]


@pytest.mark.parametrize("outside", [None, "", "off", "error", "warn", "info", "debug", "DEBUG"])
def test_no_value_set_from_outside_reopens_it(outside):
    printed, result = _run(WITH, outside)
    _silent(printed, result)
    notice = [line for line in printed.splitlines() if line.startswith("model library: ")]
    assert len(notice) == 1, printed[:3000]
    assert ("set from outside and is not used" in notice[0]) is (outside not in (None, "off")), notice


@pytest.mark.parametrize("engine", ENGINES)
def test_an_engine_prints_no_prompt_and_no_reply(engine):
    printed, result = _run(ENGINES[engine], "info")
    assert result["started"] or engine not in ("engine-o", "engine-e"), result
    _silent(printed, result)
    assert printed.count("model library: its own log is off") == 1, printed[:3000]


def _files() -> list[Path]:
    return [p for top in ("agent_fleet", "src", "baml_shared", "scripts") for p in sorted((ROOT / top).rglob("*.py"))
            if not {".venv", "__pycache__", "baml_client", "node_modules"} & set(p.relative_to(ROOT).parts)]


def _names(node: ast.AST) -> list[str]:
    if isinstance(node, ast.Import):
        return [a.name for a in node.names]
    if isinstance(node, ast.ImportFrom):
        return [f"{node.module or ''}.{a.name}" for a in node.names]
    if isinstance(node, ast.Call) and ast.unparse(node.func).split(".")[-1] in ("import_module", "__import__"):
        return [a.value for a in node.args if isinstance(a, ast.Constant) and isinstance(a.value, str)]
    return []


def _is_the_place(node: ast.stmt) -> bool:
    """The import in both layouts, and nothing that lets a file go on without it."""
    return (isinstance(node, ast.Try) and not node.orelse and not node.finalbody and len(node.handlers) == 1
            and [_names(n) for n in node.body] == [["utils.model_library_log"]]
            and [_names(n) for n in node.handlers[0].body] == [["agent_fleet.utils.model_library_log"]])


def test_every_file_that_imports_the_client_turns_the_log_off_first():
    importers = {}
    for path in _files():
        tree = ast.parse(path.read_text(encoding="utf-8"))
        client = [n.lineno for n in ast.walk(tree) for name in _names(n) if name.split(".")[0] == "baml_client"]
        if client:
            off = [n.lineno for n in tree.body if _is_the_place(n)]
            importers[path.relative_to(ROOT).as_posix()] = bool(off) and off[0] < min(client)
    assert {"agent_fleet/ontology_service/main.py", "agent_fleet/swarms_scraper/main.py"} <= set(importers)
    late = [name for name, first in importers.items() if not first]
    assert not late, f"import {THE_PLACE} before `baml_client` in {late}"


def _sets_it(source: str) -> list[int]:
    """The lines of `source` that name the library's setting, in any way that could write it."""
    tree = ast.parse(source)
    prose = {id(n.value) for n in ast.walk(tree) if isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant)}
    found = []
    for node in ast.walk(tree):
        text = node.value if isinstance(node, ast.Constant) and id(node) not in prose else getattr(node, "arg", None)
        text = text.decode("latin-1") if isinstance(text, bytes) else text
        if isinstance(text, str) and re.search(r"\bBAML_LOG\b", text) \
                or getattr(node, "attr", getattr(node, "id", None)) == "set_log_level" \
                or isinstance(node, ast.Attribute) and ast.unparse(node.value).endswith("model_library_log") \
                or any(n.startswith("baml_py.logging") or "model_library_log." in n for n in _names(node)):
            found.append(node.lineno)
    return found


def test_nothing_else_sets_the_librarys_log():
    """ONE SETTER. The library reads `BAML_LOG` at every call, so any later write prints again.

    WHAT THIS CANNOT SEE: a library that sets the variable itself; a value changed from outside the
    process after its start; a name put together at run time. `test_an_engine_prints_no_prompt_and_no_reply`
    reads the value in force after a real startup and catches the first two when they happen by then."""
    found = [p.relative_to(ROOT).as_posix() for p in _files() if _sets_it(p.read_text(encoding="utf-8"))]
    assert found == [THE_PLACE], found


@pytest.mark.parametrize("second", [
    'os.environ["BAML_LOG"] = "info"', 'os.environ.setdefault("BAML_LOG", "info")', 'os.putenv("BAML_LOG", "info")',
    'os.environ.update(BAML_LOG="info")', 'os.environ |= {"BAML_LOG": "info"}', 'os.environb[b"BAML_LOG"] = b"info"',
    'del os.environ["BAML_LOG"]', 'os.environ.pop("BAML_LOG", None)', 'os.system("export BAML_LOG=info")',
    'os.environ[model_library_log.NAME] = "info"', 'from agent_fleet.utils.model_library_log import NAME',
    'from baml_py.logging import set_log_level', 'baml_py.logging.set_log_level("INFO")', 'import baml_py.logging'])
def test_a_second_setter_is_seen(second):
    assert _sets_it(f"import os\n{second}\n") == [2] * len(_sets_it(second)) != []


def test_what_is_no_setter_is_left_alone():
    assert _sets_it('"""Says BAML_LOG in its prose."""\nfrom utils import model_library_log\nos.environ["BAML_LOGO"] = "x"\n') == []
