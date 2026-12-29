"""A line that says a store was reached names the setting that holds its address, never the address.

saf's ruling of 2026-12-24: "A line that names where a store sits gives away the same thing whether or
not the connection worked. The line names the setting it read ("Connected to Neo4j (NEO4J_URI)") and
never its value." Engine O's own line is held by `tests/test_engine_o_registers_when_its_stores_answer.py`.

The seal reads every module of `agent_fleet/` and `src/`. Within one function it follows a store's
address from the setting, or from a name that says what it holds (`_NEO4J_URI`), through assignments
and string methods into a `print` or a logger call. It does not follow an address through an
argument, an attribute, a container or another module, and it does not look for one inside an
exception's text or a reply: other seals hold those.

Run: uv run --frozen --extra agent-fleet python -m pytest tests/security/test_no_line_names_where_a_store_sits.py -q
"""
from __future__ import annotations

import ast
import asyncio
import logging
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
HOST = "db-7.plant.internal"

#: A setting, or a name in our source, that holds where a store sits.
_ADDRESS = re.compile(
    r"(NEO4J|WEAVIATE|JENA|SPARQL|DATAHUB|MINIO|S3|POSTGRES|DATABASE|ELECTRIC|TOPAZ)_?\w*"
    r"(URI|URL|HOST|ENDPOINT|DSN|PORT)\b", re.IGNORECASE)
#: Calls whose result still holds the text they were given.
_KEEPS_THE_TEXT = {"strip", "rstrip", "lstrip", "replace", "split", "format", "join", "str", "repr",
                   "removeprefix", "urlparse", "urlsplit"}
_LOG_METHODS = {"debug", "info", "warning", "error", "exception", "critical", "log"}
_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)

#: file -> how many of its lines may stand. This one prints which ENGINE serves a predicate, by the graph
#: store and by the vector store: an engine's address under a name that starts with a store's.
ALLOWED = {"src/iagent/defs/dynamic_supervisor.py": 1}


def _own_nodes(scope: ast.AST):
    """The nodes of `scope` without those of a function defined inside it."""
    todo = list(ast.iter_child_nodes(scope))
    while todo:
        node = todo.pop()
        yield node
        if not isinstance(node, _FUNCTIONS):
            todo += ast.iter_child_nodes(node)


def _is_a_line(call: ast.AST) -> bool:
    if not isinstance(call, ast.Call):
        return False
    if isinstance(call.func, ast.Name):
        return call.func.id == "print"
    return (isinstance(call.func, ast.Attribute) and call.func.attr in _LOG_METHODS
            and "log" in ast.unparse(call.func.value).lower())


def printed_addresses(source: str) -> list[int]:
    """The line of every print or logger call that is given a store's address."""
    tree = ast.parse(source)
    ours = {n.name for n in ast.walk(tree) if isinstance(n, _FUNCTIONS)}

    def carries(node: ast.AST, held: set[str]) -> bool:
        if isinstance(node, ast.Name):
            return node.id in held or bool(_ADDRESS.search(node.id))
        if isinstance(node, ast.Attribute):
            return bool(_ADDRESS.search(node.attr) or _ADDRESS.search(f"{ast.unparse(node.value)}_{node.attr}"))
        if isinstance(node, ast.Subscript):
            return bool(_ADDRESS.search(ast.unparse(node.slice))) or carries(node.value, held)
        if isinstance(node, ast.Call):
            name = getattr(node.func, "attr", getattr(node.func, "id", ""))
            if name in ("getenv", "get") and node.args and isinstance(node.args[0], ast.Constant):
                return bool(_ADDRESS.search(str(node.args[0].value)))
            given = [*node.args, *([node.func.value] if isinstance(node.func, ast.Attribute) else [])]
            passes_on = name in _KEEPS_THE_TEXT or isinstance(node.func, ast.Name) and name in ours
            return passes_on and any(carries(a, held) for a in given)
        return any(carries(c, held) for c in ast.iter_child_nodes(node) if isinstance(c, ast.expr))

    found: list[int] = []

    def look(scope: ast.AST, held: set[str]) -> None:
        held, nodes, before = set(held), list(_own_nodes(scope)), -1
        while len(held) != before:
            before = len(held)
            for n in nodes:
                if isinstance(n, (ast.Assign, ast.AnnAssign, ast.NamedExpr)) and n.value and carries(n.value, held):
                    for target in getattr(n, "targets", None) or [n.target]:
                        held |= {x.id for x in ast.walk(target)
                                 if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store)}
        for n in nodes:
            if isinstance(n, _FUNCTIONS):
                look(n, held)
            elif _is_a_line(n) and any(carries(a, held) for a in [*n.args, *(k.value for k in n.keywords)]):
                found.append(n.lineno)

    look(tree, set())
    return sorted(found)


def _modules() -> list[Path]:
    skip = {".venv", "__pycache__", "node_modules", "baml_client"}
    return [p for top in ("agent_fleet", "src") for p in sorted((ROOT / top).rglob("*.py"))
            if not skip & set(p.relative_to(ROOT).parts)]


def test_no_line_in_the_fleet_prints_a_stores_address():
    modules = _modules()
    assert len(modules) > 200, "the seal reads the whole fleet"
    seen = {str(p.relative_to(ROOT)): printed_addresses(p.read_text(encoding="utf-8")) for p in modules}
    counts = {path: len(lines) for path, lines in seen.items() if lines}
    assert counts == ALLOWED, {path: lines for path, lines in seen.items() if lines and path not in ALLOWED}


def test_the_one_line_allowed_is_about_engines():
    [path] = ALLOWED
    source = (ROOT / path).read_text(encoding="utf-8")
    [line] = printed_addresses(source)
    assert "predicate_endpoint_skew" in "".join(source.splitlines()[line - 1:line + 1])


@pytest.mark.parametrize("planted", [
    'print(f"Connected to Neo4j at {_NEO4J_URI}")',
    'print("at", os.environ["WEAVIATE_HTTP_HOST"])',
    'logger.info("uri=%s", os.getenv("NEO4J_URI", "bolt://x"))',
    'uri = os.getenv("NEO4J_URI", "")\nlogging.getLogger("x").warning("up %s", uri)',
    ('def f():\n    raw = os.environ.get("WEAVIATE_HTTP_HOST").strip()\n    h, p = parse(raw)\n    print(f"{h}:{p}")\n'
     'def parse(v):\n    return v.split(":")'),
    'a = JENA_SPARQL_ENDPOINT\nb = a\nc = f"<{b}>"\n_log.debug(c)',
    'print(settings.topaz_url)',
    'logger.info("x", extra={"at": DATAHUB_GMS_URL})',
    'def f():\n    def g():\n        print(host)\n    host = MINIO_ENDPOINT\n    g()',
])
def test_control_a_planted_line_is_seen(planted):
    assert len(printed_addresses(planted)) == 1


@pytest.mark.parametrize("clean", [
    'print("Connected to Neo4j (NEO4J_URI)")',
    'logger.info("set: %s", bool(NEO4J_URI))',
    'driver = GraphDatabase.driver(NEO4J_URI)\nprint(driver)',
    'def f():\n    uri = NEO4J_URI\ndef g(uri):\n    print(uri)',
])
def test_control_what_names_no_address_is_left_alone(clean):
    assert printed_addresses(clean) == []


# ── what the lines say ──────────────────────────────────────────────────────────────────────────────

def test_the_shared_vector_client_names_its_settings(monkeypatch, capsys):
    from agent_fleet.utils import weaviate_utils

    given = {}
    monkeypatch.setenv("WEAVIATE_HTTP_HOST", f"http://{HOST}:18080")
    monkeypatch.setenv("WEAVIATE_GRPC_HOST", f"{HOST}:15051")
    monkeypatch.setattr(weaviate_utils.weaviate, "connect_to_custom", lambda **k: given.update(k) or "client")
    assert weaviate_utils.create_weaviate_client() == "client"
    assert (given["http_host"], given["http_port"], given["grpc_host"], given["grpc_port"]) == (
        HOST, 18080, HOST, 15051)
    assert capsys.readouterr().out == (
        "[Fleet Shared] Connected to Weaviate (WEAVIATE_HTTP_HOST, WEAVIATE_GRPC_HOST)\n")


def test_the_answer_writer_names_its_setting(monkeypatch, caplog):
    import neo4j

    from src.iagent import answer_artifact_writer as w

    asked = []
    monkeypatch.setattr(w, "_writer_singleton", None)
    monkeypatch.setattr(neo4j.GraphDatabase, "driver", lambda uri, **_k: asked.append(uri) or object())
    monkeypatch.setenv("NEO4J_URI", f"bolt://{HOST}:7687")
    monkeypatch.setenv("NEO4J_PASSWORD", "x")
    with caplog.at_level(logging.DEBUG):
        assert w.get_writer() is not None
    assert asked == [f"bolt://{HOST}:7687"]
    assert HOST not in caplog.text
    assert "AnswerArtifactWriter initialized: uri=(NEO4J_URI) max_retries=3 backoff=0.50s" in caplog.text


def test_a_catalog_search_names_its_setting(monkeypatch, capsys):
    from agent_fleet.datahub_wrapper import main as d

    asked = []

    class _Client:
        def __init__(self, **_k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *_a):
            return None

        async def post(self, url, **_k):
            asked.append(url)
            return SimpleNamespace(status_code=200, text="{}", raise_for_status=lambda: None, json=dict)

    async def allowed(*_a):
        return True, "test"

    monkeypatch.setattr(d, "DATAHUB_GMS_URL", f"http://{HOST}:8080/api/graphql")
    monkeypatch.setattr(d, "_domain_view_gate", allowed)
    monkeypatch.setattr(d.httpx, "AsyncClient", _Client)
    asyncio.run(d.query_metadata(d.MetadataQueryRequest(user_query="q")))
    said = capsys.readouterr().out
    assert asked == [f"http://{HOST}:8080/api/graphql"]
    assert HOST not in said and "DEBUG: Sending request to DataHub GMS (DATAHUB_GMS_URL)" in said
