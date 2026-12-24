"""Engine A's terminal errors name a reason, never the text of the failure underneath.

Restate stores a terminal error's message on its server and returns it to whoever started the
invocation, and a failed dispatch copies it into a triage row. Until 2026-12-24 fifteen of them, and
the triage row, repeated an exception or a reply: a store's address, a login service's answer, an
engine's words about a caller's data (saf's ruling of 2026-12-24, invincible-agent/lane/saf).

TWO HALVES. `test_EVERY_…` reads the source: each terminal error built from another error or from a
reply is on `BUILT_FROM_ANOTHER`, marked `reason` or `ours`, and a `reason` one passes what it was
built from through `utils/terminal_text.py`. The rest drive the real handlers with planted text.

NOT COVERED HERE: engine A's log lines, and sentences of our own that name an account or repeat a
value the caller typed."""
from __future__ import annotations

import ast
import importlib
import json
import os
import re
from pathlib import Path

import pytest
import requests
import yaml

from agent_fleet.restate_analyst import safety_acceptance_workflow as saw
from agent_fleet.utils import terminal_text as tt
from agent_fleet.utils.artifact_provenance import ArtifactUnreadable
from tests.test_a_case_runs_from_trigger_to_terminal import (  # noqa: F401 -- fixtures
    _Cluster,
    _facts,
    _refused,
    main,
    policy,
    registered,
    restate,
    wd,
    wr,
)
from tests.test_definition_driven import _TRIGGER, _Ctx, _stub_can_invoke
from tests.test_dispatch_driver import (  # noqa: F401
    _invoke,
    _payload,
    _stub_service_mint,
    dispatch_driver,
)
from tests.test_review_starter import _START, _FakeContext, _request, _wire, starter

# By its flat name, which is what main imports its calls from. The imports above put it on the path.
ex = importlib.import_module("spo_step_executor")

PLANTED = "zq-planted-71f3 at http://zq-host-88ac:7687"
MARKS = ("zq-planted-71f3", "zq-host-88ac")
SHA = r"sha8=[0-9a-f]{8}"
ENGINE_A = Path(main.__file__).resolve().parent


def _clean(text: str) -> str:
    assert not [m for m in MARKS if m in text], text
    return text


def _says(text: str, *parts: str) -> None:
    """`text` holds each of `parts` (patterns), and nothing planted."""
    _clean(text)
    for part in parts:
        assert re.search(part, text), (part, text)


# ── THE SOURCE: WHICH MESSAGE IS WHICH ──────────────────────────────────────────────────────

ERRORS = {"TerminalError", "CaseRoutingError", "DecisionError"}
#: What a message may pass another failure through.
MADE_SAFE = {"said", "refused", "cause_of", "failure", "sha8", "type"}
#: A step's answer, wherever it appears in engine A. (`cause`, the triage row's, has its own check.)
BORROWED = {"result"}
REPLY = {"text", "content"}

R, O = "reason", "ours"
BUILT_FROM_ANOTHER = {
    # saf's first table: the reason, the type and the hash.
    ("main.py", "_execute_service_task", "service task {}: status={} {}"): R,
    ("main.py", "_run_definition", "stub verb registry: {}"): R,
    ("main.py", "_do_query", "step {}: status={} {}"): R,
    ("main.py", "_do_spo", "step {}: status={} {}"): R,
    ("main.py", "_do_dc", "step {}: status={} {}"): R,
    ("main.py", "_run_definition", "direct_call {} declares outcome_from {},"): R,
    ("dispatch_driver.py", "_fail_terminal_on_4xx", "{} rejected ({}) — malformed/unprocessab"): R,
    ("dispatch_driver.py", "_file_dispatch_failure_triage", "dispatch {} failed terminally ({}) AND t#1"): R,
    ("dispatch_driver.py", "_file_dispatch_failure_triage", "dispatch {} failed terminally ({}) AND t#2"): R,
    ("dispatch_driver.py", "_file_dispatch_failure_triage", "dispatch {} failed terminally ({}) AND t#3"): R,
    ("review_starter.py", "start_review", "cannot derive the admission posture for "): R,
    ("safety_acceptance_workflow.py", "run", "no acceptance definition selected for th"): R,
    ("safety_acceptance_workflow.py", "run", "{} selected {} for this level and this r"): R,
    ("workflow_runner.py", "_load", "this case chose {} and this runtime cann"): R,
    # What `workflow_runner._terminal` repeats: these three modules' own sentences, so a library's
    # words are cut where the sentence is made.
    ("case_routing.py", "load_triggers", "could not compose triggers from {} + {}:"): R,
    ("case_routing.py", "provenance_block", "an input revision carries a `provenance`"): R,
    ("case_routing.py", "next_revision", "the chain's head is not an ArtifactRevis"): R,
    ("case_routing.py", "newer_revision", "a kept revision is not an ArtifactRevisi"): R,
    ("decision_table.py", "load_tables", "could not read decision tables in {}: {}"): R,
    ("decision_table.py", "load_tables", "could not compose decision tables from s"): R,

    # OURS: the failure it repeats is a sentence this repo wrote.
    # `UnboundPlaceholder` names a placeholder nobody declared, which is what an author must fix.
    ("autonomous_review_workflow.py", "run", "str(exc)"): O,
    ("workflow_runner.py", "_load", "step {}: {}"): O,
    # Refused capability, or "the authorizer could not be asked". An account in it is a hash.
    ("main.py", "_gate", "str(e)"): O,
    # An import that failed names a module.
    ("case_routing.py", "load_triggers", "iagent-mesh SDK is not importable: {}"): O,
    ("decision_table.py", "load_tables", "iagent-mesh SDK is not importable, so th"): O,
    ("workflow_runner.py", "_stamp_seeded_by", "cannot stamp seeded_by: {}"): O,
    ("workflow_runner.py", "_write_case_summary", "cannot write the case summary: {}"): O,
    ("workflow_runner.py", "_write_action_record", "cannot write the action record: {}"): O,
    # A `CaseRoutingError` or `DecisionError` passed on. Those that wrap a library's are listed above.
    ("workflow_runner.py", "_go", "str(exc)"): O,
    ("case_routing.py", "select", "trigger {}: {}"): O,
    ("case_routing.py", "chain", "after {}: {}"): O,
    ("case_routing.py", "verb_consequences", "after {}: {}"): O,
    ("case_routing.py", "refresh_url", "str(exc)"): O,
}


def _template(node: ast.AST) -> str:
    if isinstance(node, ast.JoinedStr):
        return "".join(v.value if isinstance(v, ast.Constant) else "{}" for v in node.values)
    return node.value if isinstance(node, ast.Constant) else ast.unparse(node)


def _called(node: ast.AST) -> str:
    return ast.unparse(node.func).split(".")[-1] if isinstance(node, ast.Call) else ""


def _borrowed(node: ast.AST, names: set) -> bool:
    """Whether `node` repeats a caught exception, a reply or a name that holds one."""
    if _called(node) in MADE_SAFE:
        return False
    if isinstance(node, ast.Attribute) and node.attr == "status_code":
        return False
    if isinstance(node, ast.Attribute) and node.attr in REPLY or _called(node) == "json":
        return True
    if isinstance(node, ast.Name):
        return node.id in names
    return any(_borrowed(c, names) for c in ast.iter_child_nodes(node))


def _mentions(node: ast.AST, names: set) -> bool:
    return any(isinstance(n, ast.Name) and n.id in names or _called(n) in MADE_SAFE - {"type"} | {"json"}
               or isinstance(n, ast.Attribute) and n.attr in REPLY for n in ast.walk(node))


def census(source: str, name: str) -> dict:
    """{(file, function, how the message starts): whether it still repeats another failure's text}."""
    tree = ast.parse(source)
    parent = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
    found: list = []
    for call in ast.walk(tree):
        if _called(call) not in ERRORS or not call.args:
            continue
        names, where, node = set(BORROWED), None, call
        while node in parent:
            node = parent[node]
            if isinstance(node, ast.ExceptHandler) and node.name:
                names.add(node.name)
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                where = where or node
        for _ in range(4):  # what is assigned from a borrowed value is borrowed
            for a in ast.walk(where or tree):
                if isinstance(a, ast.Assign) and _borrowed(a.value, names):
                    names |= {t.id for t in a.targets if isinstance(t, ast.Name)}
        if _mentions(call.args[0], names | {"cause"}):
            found.append((call.lineno, (name, where.name if where else "", _template(call.args[0])[:40]),
                          _borrowed(call.args[0], names)))
    out: dict = {}
    for _, key, bad in sorted(found, key=lambda f: f[0]):
        twins = [k for _, k, _ in found if k == key]
        if len(twins) > 1:
            n = 1 + sum(k[:2] == key[:2] and k[2].startswith(f"{key[2]}#") for k in out)
            key = (*key[:2], f"{key[2]}#{n}")
        out[key] = bad
    return out


def _engine_a() -> dict:
    out: dict = {}
    for path in sorted(ENGINE_A.rglob("*.py")):
        if "__pycache__" not in path.parts:
            out.update(census(path.read_text(encoding="utf-8"), path.name))
    return out


def test_EVERY_TERMINAL_ERROR_BUILT_FROM_ANOTHER_IS_CLASSIFIED():
    found = _engine_a()
    new = sorted(set(found) - set(BUILT_FROM_ANOTHER))
    gone = sorted(set(BUILT_FROM_ANOTHER) - set(found))
    assert not new, ("a terminal error repeats another failure or a reply. Pass that through "
                     f"utils/terminal_text.py and list it as a reason, or say why it is ours: {new}")
    assert not gone, f"listed and no longer in the source: {gone}"
    repeats = sorted(k for k, bad in found.items() if bad and BUILT_FROM_ANOTHER[k] == R)
    assert not repeats, f"listed as a reason, and it still repeats the text: {repeats}"


@pytest.mark.parametrize("line, caught", [
    ('raise restate.TerminalError(f"a: {exc}")', True),
    ('raise restate.TerminalError(str(exc))', True),
    ('why = str(exc)[:300]; raise restate.TerminalError(f"a: {why}")', True),
    ('raise restate.TerminalError(f"a: {resp.text}")', True),
    ('raise restate.TerminalError(f"a: {resp.json()}")', True),
    ('raise CaseRoutingError(f"a: {exc.args[0]}")', True),
    ('raise restate.TerminalError(f"a: {said(exc)}")', False),
    ('raise restate.TerminalError(f"a: {exc.status_code} {said(exc)}")', False),
])
def test_the_census_sees_each_way_a_message_can_repeat_a_failure(line, caught):
    source = f"def f(resp):\n    try:\n        g()\n    except E as exc:\n        {line}\n"
    assert list(census(source, "x.py").values()) == [caught]


def test_the_triage_rows_cause_is_made_in_one_place():
    """The three routing errors and the row repeat `cause`, so what is passed as it must be safe."""
    source = (ENGINE_A / "dispatch_driver.py").read_text(encoding="utf-8")
    given = [k.value for c in ast.walk(ast.parse(source)) if isinstance(c, ast.Call)
             for k in c.keywords if k.arg == "cause"]
    assert given and {_called(v) for v in given} == {"cause_of"}, [ast.unparse(v) for v in given]


def test_every_step_refusal_carries_a_reason_from_the_list():
    source = (ENGINE_A / "spo_step_executor.py").read_text(encoding="utf-8")
    source += (ENGINE_A / "main.py").read_text(encoding="utf-8").split("from __future__")[-1].partition("\n")[2]
    calls = [c for c in ast.walk(ast.parse(source)) if _called(c) == "StepFailAndRelease"]
    said = [next((ast.literal_eval(k.value) for k in c.keywords if k.arg == "reason"), None) for c in calls]
    assert len(said) > 20 and set(said) <= set(tt.STEP_REASONS), said


# ── THE MESSAGE PARTS ───────────────────────────────────────────────────────────────────────

def test_a_reason_outside_the_list_is_not_repeated():
    exc = RuntimeError(PLANTED)
    exc.reason = "zq-planted-71f3"
    _says(tt.said(exc), r"reason=error", r"type=RuntimeError", SHA)


@pytest.mark.parametrize("message, status, reason", [
    ("reason=no_entitled_recipients status=422", 422, "no_entitled_recipients"),
    ("reason=zq_not_ours at zq-host-88ac", 422, "request_refused"),
    (PLANTED, 403, "access_denied"),
    (PLANTED, 500, "error"),
])
def test_the_triage_cause_keeps_the_step_the_status_and_the_reason(message, status, reason):
    text = tt.cause_of("mint_task", restate.TerminalError(message, status_code=status))
    assert "zq_not_ours" not in text
    _says(text, "^step=mint_task ", f"status={status} ", f"reason={reason} ", SHA)


# ── THE STEPS OF A DEFINITION ───────────────────────────────────────────────────────────────

class _Reply:
    def __init__(self, status=200, body=None):
        self.status_code = status
        self._body = {"detail": PLANTED} if body is None else body
        self.text = json.dumps(self._body)

    def json(self):
        return self._body

    def raise_for_status(self):
        assert self.status_code < 400, self.status_code


def _posts(monkeypatch, answer):
    """Every POST is answered by `answer(url)`: a reply, or an error to raise."""
    def post(url, **_kw):
        got = answer(url)
        if isinstance(got, BaseException):
            raise got
        return got
    monkeypatch.setattr(requests, "post", post)


@pytest.fixture
def step(monkeypatch):
    """Runs a definition of one step and returns the terminal error's message."""
    monkeypatch.setattr(ex, "outbound_auth_headers", lambda **_: {})
    monkeypatch.setattr(ex, "mint_case_runner_token", lambda: "stub")
    _stub_can_invoke(monkeypatch, lambda *_a, **_k: True)
    monkeypatch.setattr(ex, "check_can_invoke", lambda *_a, **_k: True)
    monkeypatch.setattr(wd, "load_stub_verbs", dict)
    monkeypatch.setattr(wd, "load_query_verbs", dict)

    async def run(status, trigger=None, **declared):
        definition = {"id": "d", "name": "d", "steps": [{"id": "s1", **declared}]}
        return await _refused(main._run_definition(
            _Ctx(), "wf", definition, {**_TRIGGER, **(trigger or {})}, from_registry=True), status)
    return run


SPO = {"kind": "spo_operation", "subject": "http://x/part", "verb": "mesh:look"}
CALL = {"kind": "direct_call", "endpoint": "http://zq-host-88ac:7687/write", "capability": "mesh:write"}


@pytest.mark.asyncio
async def test_a_verb_the_eligibility_read_refused(step, monkeypatch):
    _posts(monkeypatch, lambda _url: _Reply(422))
    _says(await step(422, **SPO), r"^step 's1': status=422 reason=request_refused ", SHA)


@pytest.mark.asyncio
async def test_a_direct_call_refused_by_its_endpoint(step, monkeypatch):
    _posts(monkeypatch, lambda _url: _Reply(409))
    _says(await step(409, **CALL), r"^step 's1': status=409 reason=request_refused ", SHA)


@pytest.mark.asyncio
async def test_a_direct_call_whose_credential_could_not_be_minted(step, monkeypatch):
    """The login service's address, the client's id and its reply are in the error underneath."""
    def refuse():
        raise ex.ServiceTokenError(f"client iagent-zq-host-88ac refused by {PLANTED}")
    monkeypatch.setattr(ex, "mint_case_runner_token", refuse)
    _says(await step(503, **CALL),
          r"^step 's1': status=503 reason=no_credential type=ServiceTokenError ", SHA)


@pytest.mark.asyncio
async def test_a_declared_query_that_was_refused(step, monkeypatch):
    class Declared:
        verb, capability, domain = SPO["verb"], "mesh:look", "D"
        params: dict = {}  # noqa: RUF012
    monkeypatch.setattr(wd, "load_query_verbs", lambda: {SPO["verb"]: Declared})

    def refuse(*_a):
        raise ex.StepFailAndRelease(f"declared query -> {PLANTED}", status_code=422, reason="request_refused")
    monkeypatch.setattr(ex, "execute_declared_query", refuse)
    _says(await step(422, **SPO), r"^step 's1': status=422 reason=request_refused ", SHA)


@pytest.mark.asyncio
async def test_a_verb_registry_that_does_not_load(step, monkeypatch):
    def broken():
        raise wd.WorkflowDefinitionError(PLANTED)
    monkeypatch.setattr(wd, "load_stub_verbs", broken)
    _says(await step(500, **SPO), r"^stub verb registry: reason=error type=WorkflowDefinitionError ", SHA)


@pytest.mark.asyncio
async def test_a_writers_answer_without_its_outcome(step, monkeypatch):
    _posts(monkeypatch, lambda _url: _Reply(200))
    _says(await step(502, **CALL, outcome_from="status"),
          r"outcome_from 'status'", r"reason=no_outcome type=dict ", SHA)


@pytest.mark.asyncio
@pytest.mark.parametrize("who, shown", [("zq-planted-71f3@x", SHA), ("svc:pipeline", "'svc:pipeline'")])
async def test_the_gate_names_a_service_and_hashes_a_person(step, monkeypatch, who, shown):
    _stub_can_invoke(monkeypatch, lambda *_a, **_k: False)
    text = await step(403, {"authz_id": who, "approver": who}, kind="dispatch_fanout",
                      capability="mesh:dispatch")
    _says(text, rf"^caller {shown} is not authorized \(can_invoke\) for capability 'mesh:dispatch'")


def _task():
    return {"id": "t1", "agent_endpoint": "http://zq-host-88ac:7687/run"}


def test_a_service_task_that_timed_out(monkeypatch):
    _posts(monkeypatch, lambda _url: requests.exceptions.ReadTimeout(PLANTED))
    with pytest.raises(restate.TerminalError) as exc:
        main._execute_service_task(_task())
    _says(str(exc.value), r"^service task 't1': status=504 reason=timed_out_not_started_again type=ReadTimeout ", SHA)


@pytest.mark.parametrize("call, name", [
    (lambda: main._execute_service_task(_task()), "service task 't1'"),
    (lambda: main._register_human_task("wf", {"id": "t1", "audience": "a:b"}), "CORTEX_BFF_URL"),
    (lambda: dispatch_driver._mint_dispatch_task({"task_key": "k", "audience": "a:b"}), "CORTEX_BFF_URL"),
])
def test_a_denial_does_not_name_the_address(monkeypatch, call, name):
    monkeypatch.setattr(main, "CORTEX_BFF_URL", "http://zq-host-88ac:8090")
    monkeypatch.setattr(main, "mint_service_token", lambda **_: "stub")
    monkeypatch.setattr(dispatch_driver, "CORTEX_BFF_URL", "http://zq-host-88ac:8090")
    _posts(monkeypatch, lambda _url: _Reply(403))
    with pytest.raises(restate.TerminalError) as exc:
        call()
    _says(str(exc.value), r"access denied \(403\)", name)


# ── THE DISPATCH AND ITS TRIAGE ROW ─────────────────────────────────────────────────────────

class _FreshErrors:
    """Restate hands the handler a new error with the message and the status code only."""
    def __init__(self, ctx):
        self._ctx = ctx

    def __getattr__(self, name):
        return getattr(self._ctx, name)

    async def run(self, name, fn):
        try:
            return await self._ctx.run(name, fn)
        except restate.TerminalError as exc:
            raise restate.TerminalError(str(exc), status_code=exc.status_code) from None


@pytest.fixture
def dispatch(monkeypatch):
    """Runs one dispatch with `answers` by route, and returns (the error's message, the triage rows)."""
    import tests.test_dispatch_driver as td
    monkeypatch.setattr(dispatch_driver, "CORTEX_BFF_URL", "http://zq-host-88ac:8090")
    real = td._DISPATCH
    monkeypatch.setattr(td, "_DISPATCH", lambda ctx, payload: real(_FreshErrors(ctx), payload))

    async def run(status, **answers):
        rows: list = []

        def post(url, json=None, **_kw):
            route = url.rsplit("/", 1)[-1]
            if route == "triage_tasks":
                rows.append(json)
            got = answers.get(route) or _Reply(200, {"task_id": "t", "ok": True, "recipients": 1})
            if isinstance(got, BaseException):
                raise got
            return got
        monkeypatch.setattr(dispatch_driver.requests, "post", post)
        return await _refused(_invoke(_payload("dispatchQualification"), {}), status), rows
    return run


@pytest.mark.asyncio
@pytest.mark.parametrize("body, reason", [
    ({"detail": PLANTED}, "request_refused"),
    ({"detail": {"error": "no_entitled_recipients", "audience": PLANTED}}, "no_entitled_recipients"),
    ({"detail": {"error": "zq-planted-71f3"}}, "request_refused"),
])
async def test_a_refused_register(dispatch, body, reason):
    text, [row] = await dispatch(422, register=_Reply(422, body))
    _says(text, r"\(422\)", rf"reason={reason} status=422 ", SHA)
    _says(json.dumps(row), rf"step=mint_task status=422 reason={reason} ", SHA)


@pytest.mark.asyncio
async def test_a_refused_state_write(dispatch):
    text, [row] = await dispatch(409, write_item_state=_Reply(409))
    _says(text, r"engine-o disposition-state write", r"reason=request_refused status=409 ", SHA)
    assert "http://internal/components" not in text, text
    _says(json.dumps(row), r"step=write_state status=409 reason=request_refused ", SHA)


@pytest.mark.asyncio
async def test_a_denied_register_says_so_in_the_row(dispatch):
    _, [row] = await dispatch(403, register=_Reply(403))
    _says(json.dumps(row), r"step=mint_task status=403 reason=access_denied ", SHA)


@pytest.mark.asyncio
@pytest.mark.parametrize("answer, parts", [
    (requests.exceptions.ConnectionError(PLANTED),
     (r"/triage_tasks unreachable \(reason=\w+ type=ConnectionError ", "setting=CORTEX_BFF_URL")),
    (_Reply(403), (r"/triage_tasks answered 403 ", r"reason=request_refused status=403 ")),
])
async def test_a_row_that_could_not_be_filed(dispatch, answer, parts):
    text, _ = await dispatch(500, register=_Reply(422), triage_tasks=answer)
    _says(text, r"\(step=mint_task status=422 reason=request_refused ", *parts, SHA)


# ── REVIEWS, ACCEPTANCES AND CASES ──────────────────────────────────────────────────────────

@pytest.mark.asyncio
async def test_a_review_whose_artifact_cannot_be_read(monkeypatch):
    _wire(monkeypatch)

    def unreadable(_uri):
        raise ArtifactUnreadable(PLANTED, reason="store_unreachable") from OSError(PLANTED)
    monkeypatch.setattr(starter, "derive_provenance", unreadable)
    text = await _refused(_START(_FakeContext(), _request()), 422)
    _says(text, r"reason=store_unreachable type=OSError ", SHA)


ACCEPT = {"level": "Medium", "level_slug": "medium", "kind": "risk_acceptance_medium"}


@pytest.mark.asyncio
async def test_a_level_no_table_selects_for(monkeypatch):
    sel = saw._selection()

    def none(_level):
        raise sel.AcceptanceSelectionError(PLANTED)
    monkeypatch.setattr(sel, "select", none)
    _says(await _refused(saw.run.__wrapped__(_Ctx(), ACCEPT), 422),
          r"^no acceptance definition selected for this level: reason=error ", SHA)


@pytest.mark.asyncio
async def test_a_selected_definition_that_does_not_load(monkeypatch):
    def broken(_id):
        raise wd.WorkflowDefinitionError(PLANTED)
    monkeypatch.setattr(wd, "get_workflow_definition", broken)
    _says(await _refused(saw.run.__wrapped__(_Ctx(), ACCEPT), 500),
          r"cannot load it: reason=error type=WorkflowDefinitionError ", SHA)


@pytest.mark.asyncio
async def test_a_case_whose_definition_does_not_load(policy, registered, monkeypatch):  # noqa: F811
    def broken(_id):
        raise wd.WorkflowDefinitionError(PLANTED)
    monkeypatch.setattr(wd, "get_workflow_definition", broken)
    _says(await _refused(_Cluster().start("E-1", "fault", _facts()), 500),
          r"cannot load it: reason=error type=WorkflowDefinitionError ", SHA)


@pytest.mark.asyncio
async def test_a_case_opened_with_a_bad_provenance_block(policy, registered):  # noqa: F811
    """pydantic repeats the value it refused."""
    text = await _refused(
        _Cluster().start("E-1", "fault", _facts(), provenance={"source": {"zq": PLANTED}}), 400)
    _says(text, r"carries a `provenance` block: reason=error type=ValidationError ", SHA)


@pytest.mark.asyncio
@pytest.mark.parametrize("where, held, says", [
    ("triggers", yaml.safe_dump([{"zq": PLANTED}]), "could not compose triggers"),
    ("decisions", yaml.safe_dump([{"zq": PLANTED}]), "could not compose decision tables"),
    ("overlay", f"a: [{PLANTED}", "could not read decision tables"),
])
async def test_a_case_whose_tables_do_not_compose(policy, registered, monkeypatch, where, held, says):  # noqa: F811
    """The composer repeats what the row held, and the parser prints the line it stopped at."""
    if where == "overlay":
        (policy / where).mkdir()
        (policy / where / "one.yaml").touch()
        monkeypatch.setenv("DECISION_TABLE_DIR", f"{policy / 'decisions'}{os.pathsep}{policy / where}")
    for f in (policy / where).glob("*.yaml"):
        f.write_text(held, encoding="utf-8")
    c = _Cluster()
    with pytest.raises(restate.TerminalError) as exc:
        await c.start("E-1", "fault", _facts())
    _says(str(exc.value), says, r"reason=\w+ type=\w+ ", SHA)


@pytest.mark.parametrize("call, says", [
    (lambda r: r.next_revision({"rev": PLANTED}, "2026-12-24T00:00:00Z", None), "the chain's head is not"),
    (lambda r: r.newer_revision(1, {"revision": {"rev": PLANTED}, "facts": {}}), "a kept revision is not"),
])
def test_a_revision_that_is_not_one(call, says):
    r = wr._routing()
    with pytest.raises(restate.TerminalError) as exc:
        wr._terminal(lambda: call(r), 400)()
    _says(str(exc.value), says, r"reason=error type=ValidationError ", SHA)
