"""Engine A's terminal errors name a reason, never the text of the failure underneath, and our own
sentences repeat no account and no value from outside a declared list (saf's rulings of 2026-12-24,
invincible-agent/lane/saf). Restate stores a terminal error's message and returns it to whoever
started the invocation; a failed dispatch also copies it into a triage row.

TWO HALVES. The `test_EVERY_…` pair reads the source. Each terminal error built from another error or
from a reply is on `BUILT_FROM_ANOTHER`, marked `reason` or `ours`, and a `reason` one passes what it
was built from through `utils/terminal_text.py`. Every value any of them prints is on `PRINTS`. The
rest drive the real handlers with planted text."""
from __future__ import annotations

import ast
import importlib
import json
import os
import re
from pathlib import Path

import httpx
import pytest
import requests
import yaml

from agent_fleet.restate_analyst import safety_acceptance_workflow as saw
from agent_fleet.utils import terminal_text as tt
from agent_fleet.utils.artifact_provenance import ArtifactUnreadable
from agent_fleet.utils.failure_text import failure_reason
from tests.test_a_case_runs_from_trigger_to_terminal import (  # noqa: F401 -- fixtures
    DOOR_BLOCK,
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
from tests import test_steward_correction as steward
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
CHECK_CAN_INVOKE = ex.check_can_invoke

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
    # The text arrives through an attribute: a refused decision's own sentence can name what was sent.
    ("main.py", "_run_grouped_human_await", "step {}: reason={} type={} sha8={}"): R,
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


#: Every value a terminal error of engine A prints, one string a sentence. What may be here: the name
#: of a step, a trigger, a table, a setting or a key; a value on a declared list; and anything through
#: `account`, `got`, `unlisted`, `said`, `failure`, `refused` or `sha8`.
PRINTS = {
    ("autonomous_review_workflow.py", "run"): {
        "[r.get('step_id') for r in envelope.get('step_results', [])]",
        "str(exc)",
    },
    ("case_routing.py", "load_trigger"): {
        "unlisted(name) | sorted(triggers)",
    },
    ("case_routing.py", "check_intake"): {
        "case_key | CHILD_SEP",
        "case_key | trigger.key | flat[trigger.key]",
        "trigger.trigger | absent",
        "trigger.trigger | clash",
        "trigger.trigger | missing | sorted(flat)",
        "trigger.trigger | trigger.carries",
    },
    ("case_routing.py", "select"): {
        "trigger.selection | d.then",
        "trigger.trigger | exc",
    },
    ("case_routing.py", "chain"): {
        "definition_id",
        "definition_id | exc",
    },
    ("case_routing.py", "check_revision"): {
        "case_key | moved | episode",
        "type(facts).__name__",
    },
    ("case_routing.py", "_instant"): {
        "at",
    },
    ("case_routing.py", "next_revision"): {
        "failure(exc)",
        "received_at | head.rev | head.received_at",
    },
    ("case_routing.py", "newer_revision"): {
        "failure(exc)",
        "wrong",
    },
    ("case_routing.py", "refresh_url"): {
        "key | got(identity_value)",
        "str(exc)",
    },
    ("case_routing.py", "load_triggers"): {
        "exc",
        "key | seen[key] | f",
        "seed | [str(o) for o in overlays] | failure(exc)",
    },
    ("case_routing.py", "chaining_index"): {
        "out[after].get('decision') | name | after",
    },
    ("case_routing.py", "provenance_block"): {
        "failure(exc)",
    },
    ("case_routing.py", "verb_consequences"): {
        "definition_id | exc",
    },
    ("decision_table.py", "load_table"): {
        "decision | str(seed) | [str(o) for o in overlays] | sorted(tables)",
    },
    ("decision_table.py", "decide"): {
        "name",
        "name | attr",
        "name | attr | sorted(facts)",
        "name | attr | unlisted(facts[attr]) | declared",
        "name | hits[0] | inp | then",
        "name | inp",
        "name | len(hits) | inp | [table['rows'][i].get('then') for i in hits]",
    },
    ("decision_table.py", "row_refreshes"): {
        "name | i | refresh",
        "name | i | row.get('then')",
        "name | i | unknown | sorted(ROW_KEYS)",
    },
    ("decision_table.py", "load_tables"): {
        "exc",
        "key | seen[key] | f",
        "str(od) | failure(exc)",
        "str(seed) | [str(o) for o in overlays] | failure(exc)",
    },
    ("dispatch_driver.py", "plan_to_payload"): {
        "plan.resolution.idempotency_key",
    },
    ("dispatch_driver.py", "_fail_terminal_on_4xx"): {
        "what | resp.status_code | refused(resp)",
    },
    ("dispatch_driver.py", "_mint_dispatch_task"): {
        "resp.status_code | task['task_key'] | audience",
        "task.get('task_key')",
    },
    ("dispatch_driver.py", "_file_dispatch_failure_triage"): {
        "idempotency_key | cause | _DISPATCH_FAILURE_AUDIENCE.format(compartment='')",
        "idempotency_key | cause | resp.status_code | audience | refused(resp)",
        "idempotency_key | cause | said(exc, 'CORTEX_BFF_URL')",
    },
    ("grouped_review_workflow.py", "run"): {
        "[r.get('step_id') for r in envelope.get('step_results', [])]",
    },
    ("grouped_review_workflow.py", "submit_decision"): {
        "account(acted_by) | audience",
    },
    ("main.py", "_execute_service_task"): {
        "resp.status_code | task['id']",
        "task['id'] | exc.status_code | said(exc)",
    },
    ("main.py", "_register_human_task"): {
        "resp.status_code | task_id | audience",
        "task_id",
    },
    ("main.py", "_choice_consequence_text"): {
        "step.id | unrouted | definition_id",
    },
    ("main.py", "_bind_placeholders"): {
        "where | sorted(set(missing)) | value",
    },
    ("main.py", "_run_grouped_human_await"): {
        "step.id | INVALID_AFTER_WAKE | submission.refused_as | sha8(submission.reason)",
    },
    ("main.py", "_authorize_resolution"): {
        "account(acted_by) | audience",
        "account(acted_by) | promise_name",
        "account(acted_via) | account(acted_by) | promise_name",
        "promise_name",
    },
    ("main.py", ""): {
        "reason",
    },
    ("main.py", "_resolve_ontology"): {
        "ONTOLOGY_TIMEOUT",
    },
    ("main.py", "_render"): {
        "where | sorted(set(bad)) | template",
        "where | stray | template",
        "where | template | sorted(context)",
    },
    ("main.py", "_run_definition"): {
        "authored | wf.id",
        "said(exc)",
        "step.id",
        "step.id | _bare",
        "step.id | _unread",
        "step.id | _verb",
        "step.id | len(_hits) | _verb",
        "step.id | step.chooses_from",
        "step.id | step.completion.threshold",
        "step.id | step.excludes | _named",
        "step.id | step.outcome_from | type(result).__name__ | sha8(repr(result))",
        "step.id | step.task_kind",
    },
    ("main.py", "_approve_impl"): {
        "account(acted_via) if acted_via else 'a blank string' | account(acted_by) if acted_by else 'absent'",
    },
    ("main.py", "run_smolagent"): {
        "ceiling.refusal",
    },
    ("main.py", "_do_query"): {
        "step_id | e.status_code | said(e)",
    },
    ("main.py", "_do_spo"): {
        "s.id | e.status_code | said(e)",
    },
    ("main.py", "_do_dc"): {
        "s.id | e.status_code | said(e)",
    },
    ("main.py", "_gate"): {
        "str(e)",
    },
    ("review_starter.py", "start_review"): {
        "said(exc)",
    },
    ("safety_acceptance_workflow.py", "run"): {
        "definition_id | request.get('hazard_id') | [r.get('step_id') for r in envelope.get('step_results', [])]",
        "kind | level_slug | level_slug",
        "said(exc)",
        "sel.SELECTION_DECISION | definition_id | said(exc)",
        "sorted(request)",
    },
    ("workflow_runner.py", "_stamp_seeded_by"): {
        "case_id | resp.status_code",
        "exc",
    },
    ("workflow_runner.py", "_write_case_summary"): {
        "case_id | resp.status_code",
        "exc",
    },
    ("workflow_runner.py", "_write_action_record"): {
        "case_id | resp.status_code",
        "exc",
    },
    ("workflow_runner.py", "_run_case"): {
        "case_id",
        "case_id | MAX_INSTANCES",
        "got(predecessor)",
        "got(seeded_by)",
        "type(facts).__name__",
    },
    ("workflow_runner.py", "_refresh"): {
        "case_id | case['trigger']",
    },
    ("workflow_runner.py", "_run_instance"): {
        "case_id | n",
        "ctx.key() | n | case_id",
    },
    ("workflow_runner.py", "signal"): {
        "name | accepts | unlisted(status)",
        "name | status",
        "unlisted(name) | ctx.key()",
    },
    ("workflow_runner.py", "revise"): {
        "case_id",
    },
    ("workflow_runner.py", "attach"): {
        "got(event_id)",
        "got(seeded_by)",
    },
    ("workflow_runner.py", "keep_revision"): {
        "holder",
        "named | holder",
        "type(request.get('facts')).__name__",
    },
    ("workflow_runner.py", "_intake"): {
        "name",
    },
    ("workflow_runner.py", "_load"): {
        "spec['definition_id'] | said(exc)",
        "st['id'] | exc",
        "wf.id | undeclared",
    },
    ("workflow_runner.py", "_go"): {
        "str(exc)",
    },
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


def printed(source: str, name: str) -> dict:
    """{(file, function): the values each of its terminal errors prints, one string a sentence}."""
    tree = ast.parse(source)
    parent = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
    out: dict = {}
    for call in ast.walk(tree):
        if _called(call) not in ERRORS or not call.args:
            continue
        where, node = "", call
        while node in parent and not where:
            node = parent[node]
            where = node.name if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) else ""
        said = call.args[0]
        held = sorted((v for v in ast.walk(said) if isinstance(v, ast.FormattedValue)),
                      key=lambda v: (v.lineno, v.col_offset))
        values = [ast.unparse(v.value) for v in held]
        if not isinstance(said, (ast.Constant, ast.JoinedStr)):
            values = [ast.unparse(said)]
        if values:
            out.setdefault((name, where), set()).add(" | ".join(values))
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


def test_EVERY_VALUE_A_TERMINAL_ERROR_PRINTS_IS_CLASSIFIED():
    found: dict = {}
    for path in sorted(ENGINE_A.rglob("*.py")):
        if "__pycache__" not in path.parts:
            found.update(printed(path.read_text(encoding="utf-8"), path.name))
    new = {k: sorted(v - PRINTS.get(k, set())) for k, v in found.items() if v - PRINTS.get(k, set())}
    gone = {k: sorted(v - found.get(k, set())) for k, v in PRINTS.items() if v - found.get(k, set())}
    assert not new, ("a terminal error prints a value that is not on the list. An account goes through "
                     "`account`, a value from outside a declared list through `unlisted`, one of the "
                     f"wrong kind through `got`; then list it: {new}")
    assert not gone, f"listed and no longer in the source: {gone}"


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
async def test_an_authorizer_that_cannot_be_asked_is_an_outage_and_not_a_refusal(step, monkeypatch):
    """The real check: the `step` fixture answers it with a yes."""
    def nobody(*_a, **_k):
        raise httpx.ConnectError(PLANTED)
    monkeypatch.setattr(ex.httpx, "post", nobody)
    monkeypatch.setattr(ex, "check_can_invoke", lambda *a, **_k: CHECK_CAN_INVOKE(*a, topaz_url="http://zq-host-88ac:9393"))
    _says(await step(503, **CALL),
          r"^step 's1': status=503 reason=authorizer_unavailable type=ConnectError ", SHA)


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


def test_a_call_that_got_no_answer_in_time_is_told_from_one_that_could_not_connect():
    assert failure_reason(requests.exceptions.ReadTimeout(PLANTED)) == "unreachable_timeout"
    assert failure_reason(requests.exceptions.ConnectionError(PLANTED)) == "unreachable"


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


# ── OUR OWN SENTENCES: ACCOUNTS, AND VALUES FROM OUTSIDE A DECLARED LIST ────────────────────

PERSON, SERVICE = "zq-planted-71f3@x", "svc:case-runner"
WHO = [(PERSON, rf"sha8={tt.sha8(PERSON)}"), (SERVICE, rf"'{SERVICE}'")]


class _Shared:
    """A shared handler's context: the state it reads, and a promise that must not be resolved."""
    def __init__(self, state):
        self.state = state

    async def get(self, name, **_kw):
        return self.state.get(name)

    def key(self):
        return "wf"

    def promise(self, name, **_kw):
        raise AssertionError(f"{name} was reached")


@pytest.fixture
def nobody_may_act(monkeypatch):
    for name in ("spo_step_executor", "agent_fleet.restate_analyst.spo_step_executor"):
        monkeypatch.setattr(importlib.import_module(name), "check_can_act", lambda *_a: False)


async def _approve(status, excluded=(), **request):
    state = {main._audience_key("p"): "team:zq", main._excluded_key("p"): list(excluded)}
    return await _refused(main._approve_impl(_Shared(state), {"task_id": "t", "status": "ok",
                                                              "promise_name": "p", **request}), status)


@pytest.mark.asyncio
@pytest.mark.parametrize("who, shown", WHO)
async def test_an_approval_names_a_service_and_hashes_a_person(nobody_may_act, who, shown):
    _says(await _approve(403, acted_by=who), rf"^caller {shown} is not authorized \(can_act\)", "'team:zq'")
    _says(await _approve(403, [who], acted_by=who), rf"^caller {shown} is excluded from deciding")


@pytest.mark.asyncio
@pytest.mark.parametrize("who, shown", WHO)
async def test_each_of_the_two_accounts_is_classified_on_its_own(nobody_may_act, who, shown):
    other, other_shown = WHO[0] if who == SERVICE else WHO[1]
    _says(await _approve(403, [other], acted_by=who, acted_via=other),
          rf"^caller {other_shown}, acting via on behalf of {shown} \(R-089\), is excluded")
    _says(await _approve(400, acted_by=who, acted_via=who), rf"^acted_via \({shown}\) must be .* acted_by \({shown}\)")


@pytest.mark.asyncio
async def test_a_blank_delegate_is_not_a_hash(nobody_may_act):
    _says(await _approve(400, acted_by=PERSON, acted_via="  "), r"^acted_via \(a blank string\) must be", WHO[0][1])
    _says(await _approve(400, acted_via=" "), r"acted_by \(absent\)")


@pytest.mark.asyncio
@pytest.mark.parametrize("who, shown", WHO)
async def test_a_grouped_review_names_a_service_and_hashes_a_person(nobody_may_act, who, shown):
    grw = importlib.import_module("agent_fleet.restate_analyst.grouped_review_workflow")
    ctx = _Shared({grw._audience_key("decision"): "team:zq", "batch_items": []})
    submit = getattr(grw.submit_decision, "__wrapped__", grw.submit_decision)
    _says(await _refused(submit(ctx, {"decision": {}, "acted_by": who}), 403),
          rf"^caller {shown} is not authorized \(can_act\) for audience 'team:zq'")


@pytest.mark.asyncio
@pytest.mark.parametrize("excludes, says", [
    (["{approver}", " "], rf"bound to \['sha8={tt.sha8(PERSON)}', 'a blank string'\]"),
    (["{approver}{outputs.a-b}"], r"excludes \['\{approver\}\{outputs\.a-b\}'\]: not a placeholder"),
])
async def test_an_exclusion_that_binds_nobody_does_not_print_who_it_bound(step, excludes, says):
    _says(await step(422, {"approver": PERSON}, kind="human_await",
                     audience="team:zq", excludes=excludes), says)


@pytest.mark.asyncio
async def test_a_signal_nobody_awaits_and_an_answer_off_its_list():
    signal = getattr(wr.signal, "__wrapped__", wr.signal)
    off_list = rf"a value \(str, length {len(PLANTED)}, sha8={tt.sha8(PLANTED)}\)"
    ctx = _Shared({main._signal_accepts_key("ack"): ["released"]})
    _says(await _refused(signal(ctx, {"signal": PLANTED, "status": "released"}), 403), off_list)
    _says(await _refused(signal(ctx, {"signal": "ack", "status": PLANTED}), 400),
          r"^signal 'ack' accepts \['released'\], not " + off_list)


@pytest.mark.asyncio
async def test_a_case_asked_to_open_on_a_trigger_nobody_declared(caplog):
    caplog.set_level("DEBUG")
    ctx = _Shared({})

    async def _run(_name, action, **_kw):
        return action()

    ctx.run = _run
    refused = await _refused(wr._run_case(ctx, {"trigger": PLANTED, "facts": {}}), 400)
    _says(refused, rf"^no trigger named by a value \(str, length {len(PLANTED)}, sha8={tt.sha8(PLANTED)}\)",
          r" is declared \(have: \['.*A case opens only on a declared trigger -- the route is never the caller's\.$")
    assert PLANTED not in caplog.text


def test_a_fact_outside_the_tables_domain_is_a_hash_and_one_inside_is_named():
    table = {"decision": "sel", "matches": ["level", "size"],
             "domain": {"level": ["hi", "lo"], "size": ["big"]},
             "rows": [{"when": {"level": "hi"}, "then": "review"}]}
    dt = importlib.import_module("agent_fleet.restate_analyst.decision_table")
    with pytest.raises(dt.DecisionError) as exc:
        dt.decide(table, {"level": PLANTED, "size": "big"})
    _says(str(exc.value), rf"^sel: 'level' is a value \(str, length {len(PLANTED)}, sha8={tt.sha8(PLANTED)}\)",
          r"declared domain \['hi', 'lo'\]")
    with pytest.raises(dt.DecisionError) as exc:
        dt.decide(table, {"level": "lo", "size": "big"})
    _says(str(exc.value), r"NO ROW for \{'level': 'lo', 'size': 'big'\}")


@pytest.mark.parametrize("kept, says", [
    (PLANTED, "got str$"),
    ({"facts": PLANTED, "revision": {}}, "got `facts` str$"),
    ({"zq": PLANTED}, "got `revision` missing, `facts` missing$"),
])
def test_a_kept_revision_names_the_key_that_is_wrong(kept, says):
    r = wr._routing()
    with pytest.raises(r.CaseRoutingError) as exc:
        r.newer_revision(1, kept)
    _says(str(exc.value), says)


OBJECT = {"zq": PLANTED}


@pytest.mark.asyncio
@pytest.mark.parametrize("given, says", [(OBJECT, "got dict$"), (" ", "got a blank string$")])
async def test_an_id_of_the_wrong_kind_is_named_by_its_type(policy, registered, given, says):  # noqa: F811
    attach = getattr(wr.attach, "__wrapped__", wr.attach)
    _says(await _refused(attach(_Shared({}), {"event_id": given}), 400), says)
    _says(await _refused(attach(_Shared({}), {"event_id": "E-1", "seeded_by": given}), 400), says)
    run = getattr(wr.run, "__wrapped__", wr.run)
    for field in ("seeded_by", "predecessor"):
        asked = {"trigger": "fault", "facts": _facts(), "provenance": DOOR_BLOCK, field: given}
        _says(await _refused(run(_Cluster().ctx("E-1"), asked), 400), f"^{field} must be", says)


@pytest.mark.asyncio
@pytest.mark.parametrize("given, says", [
    (OBJECT, r"^case \(dict\) does not hold"), ("E-2", r"^case 'E-2' does not hold .*open: 'E-1'")])
async def test_a_revision_for_another_case(given, says):
    keep = getattr(wr.keep_revision, "__wrapped__", wr.keep_revision)
    _says(await _refused(keep(_Shared({"open": "E-1"}), {"case_id": given}), 409), says)


def test_a_pull_for_a_blank_event_names_the_key():
    r = wr._routing()
    spec = r.RefreshSpec(url_template="http://x/{event_id}", method="GET", auth="seeding-delegate")
    with pytest.raises(r.CaseRoutingError) as exc:
        r.refresh_url(spec, "event_id", "  ")
    _says(str(exc.value), "needs the event's 'event_id'; got a blank string$")


OFF_THE_PAGE = 71.0388


def _decided(edits=None, **more):
    return {"verdict": "approved", "overrides": {}, "acted_by": PERSON, **({"row_edits": edits} if edits else {}), **more}


@pytest.mark.asyncio
async def test_the_reply_to_a_box_off_the_page_names_the_field_and_the_kind_of_error(monkeypatch):
    """The SDK's model refuses the box, and its own text is not repeated to the person who sent it."""
    grw = importlib.import_module("agent_fleet.restate_analyst.grouped_review_workflow")
    monkeypatch.setattr(grw, "_check_can_act", lambda *_a: True)
    held = steward._request()
    ctx = _Shared({grw._audience_key("decision"): "team:zq", **held})
    row = {"mpn": held["batch_items"][0]["mpn"], "reason": "not on the page",
           "evidence_ref": {"page": 1, "bbox": [0.1, 0.1, OFF_THE_PAGE, 0.2]}}
    submit = getattr(grw.submit_decision, "__wrapped__", grw.submit_decision)
    reply = await submit(ctx, {"acted_by": PERSON, "decision": _decided({"deleted": [row]})})
    assert (reply["status"], reply["accepted"]) == ("still_pending", False), reply
    assert re.search(r"refused by the SDK model: bbox[.\w]*: [a-z_]+ \(row ", reply["reason"]), reply
    assert str(OFF_THE_PAGE) not in reply["reason"], reply


@pytest.mark.asyncio
async def test_a_grouped_decision_refused_after_the_wake_repeats_no_answer(monkeypatch):
    """The review's own reason repeats the verdict it was given."""
    monkeypatch.setattr(steward.dispatch_driver, "_mint_dispatch_task", lambda _task: {"ok": True})
    text = await _refused(steward.ra_main._run_grouped_human_await(
        steward._Ctx(_decided(verdict=PLANTED)), "wf-1", steward._step(), "decision", steward._request(), {}, ""), 400)
    _says(text, r"^step 's': reason=grouped_decision_invalid_after_wake type=ValueError ", SHA)


@pytest.mark.asyncio
@pytest.mark.parametrize("who", [["zq-planted-71f3@x"], {"id": "zq-planted-71f3@x"}, 713])
async def test_a_caller_that_is_not_a_string_is_still_refused_and_not_tried_again(step, monkeypatch, who):
    """Any other exception out of the step would be retried by Restate."""
    _stub_can_invoke(monkeypatch, lambda *_a, **_k: False)
    _says(await step(403, {"authz_id": who, "approver": "a"}, kind="dispatch_fanout", capability="mesh:dispatch"),
          rf"^caller {SHA} is not authorized \(can_invoke\)")
