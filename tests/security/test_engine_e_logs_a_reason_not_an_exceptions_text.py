"""ENGINE E's OWN LOG LINES SAY A REASON, NEVER AN EXCEPTION'S TEXT, AND NOTHING THE AGENT READ.

saf's rulings of 2026-12-24, on engine O's pattern. A log line about a failure carries a fixed reason,
the exception's type, the first 8 hex of the sha256 of its message, and the NAME of the setting that
holds the address. What a caller typed, a caller's account and a node's identity are hashes too. The
agent library prints every tool call and everything a tool returned unless it is told not to: that is
content read as the caller, so engine E runs it silent. The calibration record is printed to the same
log, so it holds op names, counts and hashes, and no node the gate refused.

THE SEAL reads the syntax tree. In an `except ... as e` arm of engine E, no `print` or `logger` call
may use `e` except inside `failure(...)` or `read_failure(...)`, and nothing may ask for a traceback. No log call may use one of
`PRIVATE` except inside `sha8(...)`.

KNOWN LIMITS. Replies and tool results that repeat an exception's text are not covered: they are in
`REPLIES_THAT_REPEAT` below, counted, so that a new one is seen. A line that holds a name bound from an
exception is seen only when the name is the exception's own. What the Restate library logs for a
handler that raised is not engine E's line and still holds the message.

Run: uv run --frozen --extra agent-fleet python -m pytest tests/security/test_engine_e_logs_a_reason_not_an_exceptions_text.py -q
"""
from __future__ import annotations

import ast
import asyncio
import json
import logging
import sys
import types
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from agent_fleet.utils.failure_text import sha8  # noqa: E402
from tests.test_engine_e_sends_a_bounded_prompt import (  # noqa: E402, F401
    ANSWER, FETCH, _model, _Past, engine)

ENGINE = ROOT / "agent_fleet" / "neo4j_expert"
MODULES = sorted(p.name for p in ENGINE.glob("*.py"))
LOGGERS = {"logger", "logging", "_failure_log"}
#: What a log line may name as the place an address is set.
SETTINGS = {"NEO4J_URI", "TOPAZ_DIRECTORY_URL", "RESTATE_INGRESS_URL", "LLM_BASE_URL", "WEAVIATE_HTTP_HOST"}
#: Replies and tool results that still repeat an exception's text, per module. Not a log line, so not
#: ruled yet. The count may fall and not rise.
REPLIES_THAT_REPEAT = {"main.py": 2, "service.py": 7}

#: Names that hold the caller's account, the caller's words, or a node's identity.
PRIVATE = {"caller_email", "user_id", "user_email", "user_query", "semantic_query", "query", "question",
           "identifier", "canonical", "source_id", "uri", "uris", "from_uri", "denied", "granted",
           "name_contains", "label", "metadata_filters"}

SECRET = "SECRET-HOST.invalid:7687 said the caller typed SECRET-NAME"


def _is_log(call: ast.Call) -> bool:
    f = call.func
    if isinstance(f, ast.Name):
        return f.id == "print"
    return isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) and f.value.id in LOGGERS


def _bare_uses(node: ast.AST, var: str) -> bool:
    """Whether `node` uses `var` outside a `failure(...)` or `read_failure(...)` call or `type(...)`."""
    if isinstance(node, ast.Call) and getattr(node.func, "id", "") in {"failure", "read_failure", "type", "isinstance"}:
        return False
    if isinstance(node, ast.Name) and node.id == var:
        return True
    return any(_bare_uses(c, var) for c in ast.iter_child_nodes(node))


def _arms(tree: ast.AST):
    return [n for n in ast.walk(tree) if isinstance(n, ast.ExceptHandler)]


def log_sites(source: str) -> list[int]:
    """Lines of a log call that can repeat an exception's text."""
    tree, found = ast.parse(source), set()
    for arm in _arms(tree):
        for call in (n for n in ast.walk(arm) if isinstance(n, ast.Call) and _is_log(n)):
            if arm.name and any(_bare_uses(a, arm.name) for a in [*call.args, *(k.value for k in call.keywords)]):
                found.add(call.lineno)
    for n in ast.walk(tree):
        if isinstance(n, (ast.Import, ast.ImportFrom)) and "traceback" in [
                getattr(n, "module", None), *(a.name for a in n.names)]:
            found.add(n.lineno)
        if isinstance(n, ast.Call) and _is_log(n) and (
                any(k.arg == "exc_info" for k in n.keywords)
                or (isinstance(n.func, ast.Attribute) and n.func.attr == "exception")):
            found.add(n.lineno)
    return sorted(found)


def private_sites(source: str) -> list[int]:
    """Lines of a log call that print one of `PRIVATE` outside `sha8(...)`, `len(...)` or `failure(...)`."""
    def bare(node):
        if isinstance(node, ast.Call) and getattr(node.func, "id", "") in {"sha8", "len", "failure"}:
            return False
        if (isinstance(node, ast.Name) and node.id in PRIVATE) or (
                isinstance(node, ast.Attribute) and node.attr in PRIVATE):
            return True
        return any(bare(c) for c in ast.iter_child_nodes(node))
    return sorted({n.lineno for n in ast.walk(ast.parse(source))
                   if isinstance(n, ast.Call) and _is_log(n) and any(map(bare, ast.iter_child_nodes(n)))})


def reply_sites(source: str) -> list[int]:
    """Lines of a `return` in an except arm that repeats the exception's text."""
    return sorted({r.lineno for arm in _arms(ast.parse(source)) if arm.name
                   for r in ast.walk(arm) if isinstance(r, ast.Return) and r.value is not None
                   and _bare_uses(r.value, arm.name)})


@pytest.mark.parametrize("module", MODULES)
def test_no_log_line_can_repeat_an_exceptions_text(module):
    assert log_sites((ENGINE / module).read_text(encoding="utf-8")) == []


@pytest.mark.parametrize("module", MODULES)
def test_no_log_line_prints_the_caller_or_a_node(module):
    assert private_sites((ENGINE / module).read_text(encoding="utf-8")) == []


@pytest.mark.parametrize("planted, seen", [
    ('print(f"x {caller_email!r}")', [1]), ('logger.warning("x %s", str(user_id))', [1]),
    ('print(f"x {request.identifier}")', [1]), ('print(f"{len(denied)} {denied}")', [1]),
    ('print(f"x {sha8(caller_email)} {len(denied)}")', []),
])
def test_control_a_private_name_is_seen(planted, seen):
    assert private_sites(planted) == seen


@pytest.mark.parametrize("module", MODULES)
def test_the_replies_that_repeat_one_are_the_known_ones(module):
    assert len(reply_sites((ENGINE / module).read_text(encoding="utf-8"))) == REPLIES_THAT_REPEAT.get(module, 0)


ARM = "try:\n    f()\nexcept Exception as e:\n    "


@pytest.mark.parametrize("planted", [
    'print(f"x {e}")', 'print("x", str(e))', 'logger.warning("x %s", e)', 'logger.warning("x", exc_info=True)',
    'logger.exception("x")', 'print(f"x {e!r}")', 'print("x " + repr(e.args))', "import traceback",
    "from traceback import format_exc", 'print(failure(e), e)',
])
def test_control_a_planted_line_is_seen(planted):
    assert log_sites(ARM + planted + "\n") == [4]


def test_control_the_allowed_forms_are_not_seen():
    assert log_sites(ARM + 'print(f"x {failure(e)} {type(e).__name__}")\n    raise\n') == []


def test_control_a_reply_is_seen():
    assert reply_sites(ARM + 'return {"summary": str(e)}\n') == [4]


def test_the_settings_named_are_literals_the_fleet_reads():
    named = set()
    for module in MODULES:
        for n in ast.walk(ast.parse((ENGINE / module).read_text(encoding="utf-8"))):
            if isinstance(n, ast.Call) and getattr(n.func, "id", "") in {"failure", "read_failure"}:
                assert all(isinstance(a, ast.Constant) for a in n.args[1:]), (module, n.lineno)
                named |= {a.value for a in n.args[1:]}
    assert named == SETTINGS


# ── what the lines say ──────────────────────────────────────────────────────────────────────────

@pytest.fixture
def printed(capfd, caplog):
    """Everything the process wrote: stdout, stderr and the log records."""
    caplog.set_level(logging.DEBUG)

    def read() -> str:
        out, err = capfd.readouterr()
        return out + err + caplog.text
    return read


def _is_silent(text: str) -> None:
    assert "SECRET" not in text and "Traceback" not in text


def test_the_agents_steps_are_not_printed(engine, printed):
    engine.content["text"] = "SECRET-CONTENT"
    model = _model([FETCH, ("final_answer", {"answer": "SECRET-ANSWER"})])
    with pytest.raises(_Past):
        engine.run(model, user_query="q")
    assert "SECRET-CONTENT" in model.sent[1]  # the agent did read it
    text = printed()
    assert "SECRET-CONTENT" not in text and "SECRET-ANSWER" not in text and "Calling tool" not in text


def test_a_step_that_fails_is_not_printed_either(engine, printed):
    """At the agent library's `ERROR` level a failed step prints what the model asked for."""
    model = _model([("SECRET-TOOL", {"SECRET-ARGUMENT": "SECRET-VALUE"}), ("final_answer", {"answer": "a"})])
    with pytest.raises(_Past):
        engine.run(model, user_query="q")
    assert "SECRET-TOOL" in model.sent[1]  # the step did fail, and the model was told
    _is_silent(printed())


class _Manuals:
    """The manual text store: a vector search that fails, and one chunk for the keyword search."""

    def __init__(self):
        self.collections = self.query = self

    def get(self, _name):
        return self

    def near_vector(self, **_k):
        raise RuntimeError(SECRET)

    def bm25(self, **_k):
        return types.SimpleNamespace(objects=[types.SimpleNamespace(
            uuid="SECRET-UUID", metadata=None, properties={"text": "SECRET-TEXT", "source_url": "SECRET-DOC"})])


def test_the_calibration_record_holds_counts_and_hashes_only(engine, printed, monkeypatch):
    """The whole record is compared, so a field that comes back is seen whatever it is called."""
    monkeypatch.setattr(engine.e, "ENABLE_AGENTIC_AUTH", True)
    monkeypatch.setattr(engine.e, "_can_read_document", lambda _who, uri: uri == "SECRET-MINE")
    monkeypatch.setattr(engine.e.manual_search, "embed_query", lambda _q: [0.1])
    monkeypatch.setattr(engine.e, "get_weaviate_client", _Manuals)
    known = engine.driver.answer
    engine.driver.answer = lambda cypher, params: (
        [{"uri": "SECRET-FOUND", "label": "SECRET-FOUND"}] if " AS uri" in cypher else known(cypher, params))
    model = _model([
        ("find_nodes", {"label": "SECRET_LABEL", "name_contains": "SECRET-NAME"}),
        ("find_nodes", {"label": "SECRET LABEL"}),
        ("traverse", {"from_uri": "SECRET-FROM"}),
        ("get_graph_schema", {"label": "SECRET_LABEL"}),
        ("count_accessible", {"label": "SECRET_LABEL"}),
        ("fetch_content", {"uris": ["SECRET-MINE", "SECRET-REFUSED"]}),
        ("search_manual_text", {"semantic_query": "SECRET-WORDS"}),
        ANSWER])
    with pytest.raises(_Past):
        engine.run(model, user_query="SECRET-QUESTION", user_email="SECRET@x", user_id="SECRET-ID")
    text = printed()
    records = [json.loads(x.split("[Engine E CALIB] ", 1)[1]) for x in text.splitlines()
               if x.startswith("[Engine E CALIB] {")]
    assert records == [{
        "engine": "E", "caller": sha8("SECRET@x"), "domain": "M", "intent": sha8("SECRET-QUESTION"),
        "auth_enabled": True,
        "ops": [{"op": "find_nodes", "name_filter": True, "result_n": 1}, {"op": "find_nodes", "error": True},
                {"op": "traverse", "result_n": 1}, {"op": "get_graph_schema", "result_n": 0},
                {"op": "count_accessible", "accessible_count": 0},
                {"op": "fetch_content", "requested_n": 2, "granted_n": 1, "denied_n": 1},
                {"op": "search_manual_text", "kept_n": 0, "dropped_n": 1}],
        "n_ops": 7, "n_steps": 8, "reached_final": True, "tool_errors": 1, "step_errors": 0, "struggle": 1}]
    assert f"fetch_content DENIED 1 ungated node(s) (caller sha8={sha8('SECRET@x')})" in text
    assert "search_manual_text DROPPED 1" in text and f"BEFORE synthesis (caller sha8={sha8('SECRET@x')})" in text
    assert f"BM25 fallback: reason=error type=RuntimeError sha8={sha8(SECRET)} setting=LLM_BASE_URL|WEAVIATE_HTTP_HOST" in text
    # The agent did get the refused node named, as before: only the log lost it.
    assert "SECRET-REFUSED" in "".join(model.sent)
    _is_silent(text)


#: The names of engine E's own lookups. A failed call is recorded by one of these and nothing else.
LOOKUPS = {"get_graph_schema", "find_nodes", "traverse", "fetch_content", "count_accessible", "search_manual_text"}
#: Every value the calibration record may be given, as written: counts and yes/no values.
COUNTS = {"len(hop.edges)", "len(rows)", "len(uris)", "len(granted)", "len(denied)", "len(results)",
          "dropped", "n", "bool(name_contains)", "True"}


def test_every_calibration_call_gives_a_lookups_name_and_counts():
    """The run above reaches one failing call. This reads them all."""
    tree = ast.parse((ENGINE / "service.py").read_text(encoding="utf-8"))
    calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "_calib"]
    assert len(calls) == 17
    for call in calls:
        given = {k.arg: k.value for k in call.keywords}
        assert not call.args and None not in given, f"line {call.lineno}: name every field"
        assert ast.literal_eval(given.pop("op")) in LOOKUPS, f"line {call.lineno}"
        assert {ast.unparse(v) for v in given.values()} <= COUNTS, f"line {call.lineno}: not a count or a yes/no"


def test_a_failed_schema_read_says_its_reason(engine, printed):
    def down(*_a):
        raise RuntimeError(SECRET)
    engine.driver.answer = down
    with pytest.raises(_Past):
        engine.run(_model([ANSWER]))
    text = printed()
    # The reader gives the error's type and not its text, so the hash is of its own fixed words.
    assert ("the graph schema could not be read: Neo4jGraph reason=error type=RuntimeError "
            f"sha8={sha8('graph.shape: RuntimeError')} setting=NEO4J_URI") in text
    _is_silent(text)


def test_a_failed_agent_run_says_its_reason(engine, printed, monkeypatch):
    def no_agent(*_a, **_k):
        raise RuntimeError(SECRET)
    monkeypatch.setattr(engine.e, "ToolCallingAgent", no_agent)
    with pytest.raises(RuntimeError):
        engine.run(_model([ANSWER]))
    text = printed()
    assert f"[Engine E] the agent run failed: reason=error type=RuntimeError sha8={sha8(SECRET)}" in text
    _is_silent(text)


def test_a_failed_read_check_says_its_reason_and_denies(engine, printed, monkeypatch):
    def broken(*_a, **_k):
        raise ValueError(SECRET)
    monkeypatch.setattr(engine.e.httpx, "post", broken)
    assert engine.e._can_read_document("a@x", "doc-1") is False
    text = printed()
    assert f"src sha8={sha8('doc-1')}: reason=error type=ValueError sha8={sha8(SECRET)} setting=TOPAZ_DIRECTORY_URL" in text
    _is_silent(text)


@pytest.fixture
def main(engine, monkeypatch):
    import agent_fleet.neo4j_expert.main as m
    return m


def _call(app, method, path, **kw):
    async def go():
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://e") as c:
            return await c.request(method, path, **kw)
    return asyncio.run(go())


class _Down:
    def session(self):
        raise ConnectionRefusedError(SECRET)


@pytest.mark.parametrize("path, typed, looked_up", [
    ("/resolve_instance", "SECRET-NAME", "SECRET-NAME"),
    ("/resolve_dmc", "DMC-SECRET", "SECRET-CANONICAL"),
])
def test_a_failed_lookup_says_its_reason_and_a_hash_of_the_name(main, printed, monkeypatch, path, typed, looked_up):
    from agent_fleet.neo4j_expert import tools
    monkeypatch.setattr(tools, "get_neo4j_driver", lambda: _Down())
    monkeypatch.setitem(sys.modules, "tools", tools)
    monkeypatch.setattr(main, "canonicalize_dmc", lambda _v: looked_up)
    said = _call(main.app, "POST", path, json={"identifier": typed})
    assert said.status_code == 200 and said.json()["candidates"] == []
    text = printed()
    assert (f"sha8={sha8(looked_up)}: reason=unreachable_refused type=ConnectionRefusedError "
            f"sha8={sha8(SECRET)} setting=NEO4J_URI") in text
    _is_silent(text)


@pytest.mark.parametrize("raised, reason, status", [
    (httpx.ConnectError(SECRET), "unreachable", 502), (RuntimeError(SECRET), "error", 500)])
def test_a_failed_proxy_call_says_its_reason(main, printed, monkeypatch, raised, reason, status):
    async def down(*_a, **_k):
        raise raised
    monkeypatch.setattr(main, "run_engine", down)
    said = _call(main.app, "POST", "/query_graph", json={"user_query": "q"})
    assert said.status_code == status
    text = printed()
    assert f"reason={reason} type={type(raised).__name__} sha8={sha8(SECRET)} setting=RESTATE_INGRESS_URL" in text
    _is_silent(text)
