"""ENGINE E's OWN LOG LINES AND REPLIES SAY A REASON, NEVER AN EXCEPTION'S TEXT, AND NOTHING THE AGENT READ.

saf's rulings of 2026-12-24, on engine O's pattern. A log line about a failure carries a fixed reason,
the exception's type, the first 8 hex of the sha256 of its message, and the NAME of the setting that
holds the address. What a caller typed, a caller's account and a node's identity are hashes too. The
agent library prints every tool call and everything a tool returned unless it is told not to: that is
content read as the caller, so engine E runs it silent. The calibration record is printed to the same
log, so it holds op names, counts and hashes, and no node the gate refused.

THE SEAL reads the syntax tree. In an `except ... as e` arm of engine E, no `print` or `logger` call
may use `e` except inside `failure(...)`, and nothing may ask for a traceback. No log call may use one of
`PRIVATE` except inside `sha8(...)`.

A REPLY OR A TOOL'S ANSWER is held to the same: in such an arm `e` reaches a reply, a variable or a new
exception's words only through `failure_reason(...)`, which gives one of a closed list. What a tool
answers goes to the model, and can go from there into the answer.

KNOWN LIMITS. A line that holds a name bound from an exception is seen only when the name is the
exception's own. What the Restate library logs for a handler that raised is not engine E's line and
still holds the message.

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
#: Exceptions whose words are written in this repository, so a reply may give them.
OUR_WORDS = {"RunGivenUp", "manual_search.CallerRequired", "manual_search.ManualSearchFailed"}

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
    """Whether `node` uses `var` outside a `failure(...)` call or `type(...)`."""
    if isinstance(node, ast.Call) and getattr(node.func, "id", "") in {"failure", "failure_reason", "type", "isinstance"}:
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


def _only_our_refusal(arm: ast.ExceptHandler) -> bool:
    """An arm that raises everything again but the prompt ceiling's refusal, whose sentence
    `utils/prompt_ceiling.py` writes. The guard must be the arm's first statement."""
    return ast.unparse(arm.body[0]) == f"if {arm.name}.status_code != REFUSED_PROMPT:\n    raise"


def reply_sites(source: str) -> list[int]:
    """Lines of an except arm that use the exception anywhere its text could leave by: a reply, a
    tool's answer, a variable, a new exception's words. `raise e` and `raise ... from e` are free."""
    found = set()
    for arm in _arms(ast.parse(source)):
        if not arm.name or (arm.type and ast.unparse(arm.type)) in OUR_WORDS or _only_our_refusal(arm):
            continue
        for n in ast.walk(arm):
            if isinstance(n, ast.Raise):
                said = [] if isinstance(n.exc, ast.Name) or n.exc is None else [n.exc]
            elif isinstance(n, (ast.Return, ast.Assign, ast.AugAssign, ast.AnnAssign, ast.Expr)) and n.value is not None:
                said = [n.value]
            else:
                continue
            if any(_bare_uses(x, arm.name) for x in said):
                found.add(n.lineno)
    return sorted(found)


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
def test_no_reply_can_repeat_an_exceptions_text(module):
    assert reply_sites((ENGINE / module).read_text(encoding="utf-8")) == []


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


@pytest.mark.parametrize("guard, seen", [
    ("if e.status_code != REFUSED_PROMPT:\n        raise", []),
    ("if e.status_code == REFUSED_PROMPT:\n        raise", [6]),
    ("if e.status_code != REFUSED_PROMPT:\n        pass", [6]),
])
def test_control_only_the_prompt_ceilings_refusal_is_free(guard, seen):
    assert reply_sites(ARM + guard + "\n    return refusal_body(e.message)\n") == seen


def test_the_refused_prompt_status_is_only_ever_raised_with_the_ceilings_own_sentence():
    raised = [ast.unparse(n.args[0]) for module in MODULES
              for n in ast.walk(ast.parse((ENGINE / module).read_text(encoding="utf-8")))
              if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "TerminalError"
              and any(k.arg == "status_code" and ast.unparse(k.value) in {"REFUSED_PROMPT", "413"}
                      for k in n.keywords)]
    assert sorted(raised) == ["ceiling.refusal", "reason"]


def test_the_settings_named_are_literals_the_fleet_reads():
    named = set()
    for module in MODULES:
        for n in ast.walk(ast.parse((ENGINE / module).read_text(encoding="utf-8"))):
            if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "failure":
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
    assert len(calls) == 18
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
    assert f"the graph schema could not be read: reason=error type=RuntimeError sha8={sha8(SECRET)} setting=NEO4J_URI" in text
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
    words = "Failed to connect to Restate Server" if status == 502 else "The call to Restate failed"
    assert said.json() == {"status": "FAILED", "summary": f"{words}. Reason: {reason}"}
    text = printed()
    assert f"reason={reason} type={type(raised).__name__} sha8={sha8(SECRET)} setting=RESTATE_INGRESS_URL" in text
    _is_silent(text)


def test_a_run_that_was_given_up_still_says_our_own_words(main, monkeypatch):
    async def gave_up(*_a, **_k):
        raise main.RunGivenUp(504, "the run did not answer within 5 s and was stopped")
    monkeypatch.setattr(main, "run_engine", gave_up)
    said = _call(main.app, "POST", "/query_graph", json={"user_query": "q"})
    assert (said.status_code, said.json()["summary"]) == (504, "the run did not answer within 5 s and was stopped")


def test_a_failed_tool_tells_the_model_a_reason_and_the_log_a_hash(engine, printed, monkeypatch):
    """The real loop: what a tool answers is in the next prompt."""
    class Dead:
        collections = property(lambda _s: (_ for _ in ()).throw(ConnectionRefusedError(SECRET)))

    monkeypatch.setattr(engine.e, "get_weaviate_client", Dead)
    engine.driver.answer = lambda *_a: (_ for _ in ()).throw(ConnectionRefusedError(SECRET))
    calls = [("get_graph_schema", {"label": "Part"}), ("find_nodes", {"label": "Part"}),
             ("traverse", {"from_uri": "u"}), ("count_accessible", {"label": "Part"}),
             ("search_manual_text", {"semantic_query": "w"})]
    model = _model([*calls, ANSWER])
    with pytest.raises(_Past):
        engine.run(model)
    text, last = printed(), model.sent[-1]
    for words in ("get_graph_schema error", "find_nodes error", "traverse error", "count_accessible error",
                  "Error executing semantic search"):
        assert f"{words}: unreachable_refused" in last, words
    assert "SECRET" not in "".join(model.sent)
    for tool, _args in calls:
        setting = "WEAVIATE_HTTP_HOST" if tool == "search_manual_text" else "NEO4J_URI"
        assert (f"[Engine E] {tool} failed: reason=unreachable_refused type=ConnectionRefusedError "
                f"sha8={sha8(SECRET)} setting={setting}") in text, tool
    _is_silent(text)


#: One call of each tool the agent has.
EVERY_TOOL = [("get_graph_schema", {"label": "Part"}), ("find_nodes", {"label": "Part"}),
              ("traverse", {"from_uri": "u"}), ("fetch_content", {"uris": ["u-1"]}),
              ("count_accessible", {"label": "Part"}), ("search_manual_text", {"semantic_query": "w"})]


@pytest.mark.parametrize("fails", ["the-stores", "the-read-check"])
def test_no_tool_leaves_an_exceptions_text_in_the_agents_memory(engine, printed, monkeypatch, fails):
    """The agent library writes what a tool RAISES into the step the model reads next, and the model can
    repeat it in the answer. So every tool answers with a reason and none raises (saf, 2026-12-24)."""
    asked = []

    def dead(*_a, **_k):
        asked.append(1)
        raise ValueError(SECRET)  # not a connection's own type: no arm may count on one

    if fails == "the-stores":
        engine.driver.answer = dead
        monkeypatch.setattr(engine.e, "get_weaviate_client",
                            lambda: types.SimpleNamespace(collections=types.SimpleNamespace(get=dead)))
    else:
        rows, graph = [{"uri": "u-1", "label": "l"}], engine.driver.answer
        engine.driver.answer = lambda cypher, params: (
            rows if "RETURN n.uri AS uri" in cypher else graph(cypher, params))
        monkeypatch.setattr(engine.e, "get_weaviate_client", _Manuals)
        monkeypatch.setattr(engine.e.manual_search, "embed_query", lambda _q: [0.0])
        monkeypatch.setattr(engine.e, "ENABLE_AGENTIC_AUTH", True)
        monkeypatch.setattr(engine.e.httpx, "post", dead)
    model, offered = _model([*EVERY_TOOL, ANSWER]), set()
    inner = model.generate

    def generate(messages, tools_to_call_from=None, **k):
        offered.update(t.name for t in tools_to_call_from or [])
        return inner(messages, tools_to_call_from, **k)

    model.generate = generate
    with pytest.raises(_Past):
        engine.run(model)
    assert offered == {name for name, _args in EVERY_TOOL} | {"final_answer"}, "a tool this test does not call"
    assert len(model.sent) == len(EVERY_TOOL) + 1 and len(asked) >= 3
    # `sent[-1]` is the whole memory: every call and what each one left in it.
    assert all(name in model.sent[-1] for name, _args in EVERY_TOOL)
    assert "SECRET" not in "".join(model.sent)
    assert "Error executing tool" not in model.sent[-1], "a tool raised"
    _is_silent(printed())


def test_a_failed_step_is_a_reason_in_the_trace_the_caller_gets(engine, printed):
    """The model's own mistake goes back to the model whole, as before. The trace has the reason."""
    model = _model([("SECRET_TOOL", {}), ANSWER])
    with pytest.raises(_Past):
        engine.run(model)
    _answer, trace = engine.ctx.values["run-smolagent"]
    assert "Error: the step failed. Reason: error\n" in trace and "SECRET" not in trace
    assert "SECRET_TOOL" in model.sent[-1]
    text = printed()
    assert "[Engine E] a step of the agent failed: reason=error type=AgentToolExecutionError sha8=" in text
    _is_silent(text)


def test_the_manual_searchs_two_errors_hold_our_words_only():
    """What lets the two into OUR_WORDS. The one value in them is the name of an error's type."""
    raised = sorted(ast.unparse(n.exc) for f in MODULES
                    for n in ast.walk(ast.parse((ENGINE / f).read_text(encoding="utf-8")))
                    if isinstance(n, ast.Raise) and n.exc is not None
                    and ast.unparse(n.exc).split("(")[0] in {"CallerRequired", "ManualSearchFailed"})
    assert raised == [
        "CallerRequired(CALLER_REQUIRED)",
        "ManualSearchFailed('the manual text search failed')",
        "ManualSearchFailed('the manual text store could not be reached')",
        "ManualSearchFailed(f'the search did not accept these metadata filters ({type(refused).__name__})')",
    ]


def test_the_read_outside_the_loop_says_a_reason(printed, monkeypatch, caplog):
    from agent_fleet.neo4j_expert import service

    def down(*_a, **_k):
        raise ConnectionRefusedError(SECRET)
    fields = service.fetch_weaviate_schema(types.SimpleNamespace(collections=types.SimpleNamespace(get=down)), "C")
    assert fields == "Could not fetch Weaviate schema: unreachable_refused"
    text = printed()
    assert f"type=ConnectionRefusedError sha8={sha8(SECRET)} setting=WEAVIATE_HTTP_HOST" in text
    _is_silent(text)


@pytest.mark.parametrize("planted, seen", [
    ('return {"error": f"x {e}"}', [4]), ("said = str(e)", [4]), ('said += f"{e}"', [4]), ("errors.append(e)", [4]),
    ('raise ValueError(f"x {e}") from None', [4]), ('raise ValueError(f"x {failure_reason(e)}") from e', []),
    ("raise e", []), ("return failure_reason(e)", []), ("seen.append(type(e).__name__)", []),
])
def test_control_a_planted_reply_is_seen(planted, seen):
    assert reply_sites(ARM + planted + "\n") == seen
