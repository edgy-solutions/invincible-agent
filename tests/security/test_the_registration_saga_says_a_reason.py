"""A registration that fails says a reason, a type and a hash: in its reply, in what Restate stores
and in every line it logs or prints.

saf's rulings of 2026-12-24. The replies and lines keep the registrar's own words, which name the step
and the store. The behaviour tests plant one text in each step that can fail and look for it in the
reply, the stored step result, the log and stdout.

THE SEAL reads the syntax tree of every module in `agent_fleet/mesh_registrar/`. An exception caught
`as e`, or a name that is assigned it, also by way of another name or at module level, may be read
only inside `failure(...)`, `type(...)` or `isinstance(...)`, in a plain `raise e`, in
`raise ... from e`, or to assign it to a name. `_told(...)` is allowed too, and its own parameter is
followed in the same way: it may also look up `store` and `answered` in our table of sentences. Any `.exception(...)` call, `exc_info` and the calls that hand out a traceback are not
allowed.

WHAT THE SEAL DOES NOT FOLLOW: an exception's text put on an attribute or in a container and read
elsewhere, a result's `.detail`, `sys.exc_info` under another name, an exception nobody catches, and
other modules. The registrar's shared helpers are not read here.
"""
from __future__ import annotations

import ast
import asyncio
import logging
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from iagent_mesh.write_results import MeshWriteResult

from agent_fleet.mesh_registrar import main as mr
from agent_fleet.mesh_registrar import v2_restate, v2_saga
from agent_fleet.mesh_registrar import v2_substrate as substrate

ROOT = Path(__file__).resolve().parents[2]
HOST, VALUE = "store.planted.example", "planted-value-7f3a"
TEXT = f"could not reach {HOST}:7687 as {VALUE}"
MARK = re.compile(r"reason=[a-z_]+ type=_StoreDown sha8=[0-9a-f]{8}")
TOLD = re.compile(MARK.pattern + r"\. ")  # a reply's sentence ends at the hash: no setting is named there
PROBE = substrate.probe_both_stores  # the real one: the `steps` fixture replaces it
MANIFEST = {"name": "engine_x", "verb_iri": "mesh:x", "input_uri": "mesh:In", "output_uri": "mesh:Out",
            "endpoint_url": "http://engine-x:8000/x", "owner_persona": "AUDITOR"}


class _StoreDown(Exception):
    pass


def _raise(*_a, **_k):
    raise _StoreDown(TEXT)


def _clean(said: str) -> None:
    assert not any(part in said for part in (HOST, VALUE, "could not reach")), said


@pytest.fixture()
def steps(monkeypatch):
    """Every step of the saga answers unless a test breaks one; nothing leaves the process."""
    answers = {
        "merge_neo4j_predicate_edge": None,
        "sync_parameterised_by_edges": {"written": [], "unresolved": [], "deleted": 0},
        "upsert_weaviate_predicate_row": "2026-12-24T00:00:00Z",
        "sweep_stale_weaviate_predicate_rows": [],
        "probe_both_stores": {"neo4j": {}, "weaviate_uuid": "u"},
        "mark_registration_complete": True,
        "evict_undeployed_frontend_versions": [],
        "compensate_neo4j_predicate_edge": 1,
        "compensate_weaviate_predicate_row": True,
    }
    for name, answer in answers.items():
        monkeypatch.setattr(substrate, name, lambda _answer=answer, **_kw: _answer)
    monkeypatch.setattr(v2_saga, "REGISTER_SAGA_BUDGET_S", 0.12)
    monkeypatch.setattr(v2_saga, "REGISTER_SAGA_STEP_INITIAL_BACKOFF_S", 0.02)
    monkeypatch.setattr(mr, "_get_neo4j_driver", object)
    monkeypatch.setattr(mr, "_get_weaviate_client", object)
    monkeypatch.setattr(mr, "_emit_to_datahub", lambda *_a: {})
    monkeypatch.setattr(mr, "_contract_d_check", lambda *_a: {"ok": True, "missing": []})
    return lambda *names: [monkeypatch.setattr(substrate, n, _raise) for n in names]


@pytest.fixture()
def register(steps, caplog, capsys):
    """POST a registration; the reply, and everything the process logged or printed for it."""
    def post(**over):
        with caplog.at_level(logging.DEBUG):
            reply = TestClient(mr.app).post("/v1/register", json={**MANIFEST, **over})
        # `caplog.text` is the formatted record, so a traceback would be in it.
        return reply, caplog.text + capsys.readouterr().out
    return post


FAILS = [
    ("merge_neo4j_predicate_edge", "Neo4j merge failed: "),
    ("upsert_weaviate_predicate_row", "Weaviate upsert failed after Neo4j merge succeeded: "),
    ("probe_both_stores", "Read-back probe failed after both writes claimed success: "),
]


@pytest.mark.parametrize("step, words", FAILS, ids=[s for s, _ in FAILS])
def test_a_failed_step_is_told_without_its_text(steps, register, step, words):
    steps(step)
    reply, said = register()
    assert reply.status_code == 503
    detail = reply.json()["detail"]
    assert detail["status"] == "compensated"
    assert detail["reason"].startswith(words) and TOLD.match(detail["reason"], len(words)), detail["reason"]
    assert "caller can retry" in detail["reason"]
    _clean(reply.text + said)
    assert re.search(rf"attempt 1 failed \({MARK.pattern}\); retrying in [\d.]+s \(remaining budget", said)
    assert re.search(rf"EXHAUSTED retries after [1-9]\d* attempts: {MARK.pattern}", said)


class ServiceUnavailable(Exception):
    """Named as the graph driver's own: the reason is read from the name."""


class Neo4jError(Exception):
    """The same, for a store that answered with an error."""


SILENT, REFUSED = ServiceUnavailable(TEXT), Neo4jError(TEXT)
assert "reason=unreachable type=ServiceUnavailable" in v2_saga.failure(SILENT)
assert "reason=store_error type=Neo4jError" in v2_saga.failure(REFUSED)
LACKS = "reason=error type=RegistrationNotReadBack sha8=[0-9a-f]{8}"
READ_BACK = {  # the store, what its read does, and what every line says
    "graph lacks it": ("graph", "empty", f"the graph store has no edge for the new verb: {LACKS}"),
    "vector lacks it": ("vector", "empty", f"the vector store has no Predicate row for the new verb: {LACKS}"),
    "graph is silent": ("graph", "unreachable", "the graph store could not be read back: "
                        "reason=unreachable type=RegistrarStoreRefused sha8=[0-9a-f]{8}"),
    "graph refuses": ("graph", "failed", "the graph store could not be read back: "
                      "reason=error type=RegistrarStoreRefused sha8=[0-9a-f]{8}"),
    "graph raises": ("graph", SILENT, f"the graph store could not be read back: {re.escape(v2_saga.failure(SILENT))}"),
    "graph answers an error": ("graph", REFUSED,
                               f"the graph store could not be read back: {re.escape(v2_saga.failure(REFUSED))}"),
    "vector raises": ("vector", SILENT, f"the vector store could not be read back: {re.escape(v2_saga.failure(SILENT))}"),
    "vector is silent": ("vector", "unreachable", "the vector store could not be read back: "
                         "reason=unreachable type=RegistrarStoreRefused sha8=[0-9a-f]{8}"),
    "vector answers an error": ("vector", "failed", "the vector store could not be read back: "
                                "reason=error type=RegistrarStoreRefused sha8=[0-9a-f]{8}"),
}


@pytest.fixture()
def read_back(steps, monkeypatch):
    """The real read-back, over two stand-in stores of which one fails."""
    def failing(store, how):
        def read(which, fine):
            if which != store:
                return fine
            if isinstance(how, Exception):
                raise how
            return how

        def edge_payloads(*_a, **_k):
            return SimpleNamespace(outcome=read("graph", "answered"), detail=TEXT,
                                   rows=[{"payload": {"provider": "x"}}])

        edges = SimpleNamespace(edge_payloads=edge_payloads)
        writer = SimpleNamespace(
            has=lambda *_a, **_k: SimpleNamespace(outcome=read("vector", "answered"), detail=TEXT))
        monkeypatch.setattr(substrate, "registrar_initiator", object)
        monkeypatch.setattr(substrate, "_predicate_writer", lambda _c: writer)
        monkeypatch.setattr(substrate, "_writer", lambda _driver, _family: edges)
        monkeypatch.setattr(substrate, "probe_both_stores", PROBE)
    return failing


@pytest.mark.parametrize("store, how, told", READ_BACK.values(), ids=READ_BACK)
def test_a_read_back_that_fails_names_its_store(read_back, register, monkeypatch, store, how, told):
    """In the reply, the stored result and both log lines; the verb, the classes and the ids are hashed.
    A store that did not answer keeps its client's own reason and type."""
    read_back(store, how)
    whole = (rf"Read-back probe failed after both writes claimed success: {told}\. "
             r"Both stores compensated; caller can retry\.")
    reply, said = register()
    assert reply.status_code == 503
    assert re.fullmatch(whole, reply.json()["detail"]["reason"]), reply.text
    assert re.search(rf"'probe_both_stores' attempt 1 failed \({told}\); retrying in", said), said
    assert re.search(rf"'probe_both_stores' EXHAUSTED retries after [1-9]\d* attempts: {told}$", said, re.M), said
    _clean(reply.text + said)
    _, stored = _through_restate(monkeypatch)
    assert re.fullmatch(whole, stored["reason"]), stored


@pytest.mark.parametrize("store", ["graph", "vector"])
def test_the_hash_tells_two_missing_writes_apart(read_back, register, store):
    """And the same missing write has the same hash."""
    read_back(store, "empty")
    first, again, other = [register(verb_iri=verb)[0].json()["detail"]["reason"]
                           for verb in ("mesh:x", "mesh:x", "mesh:y")]
    assert first == again != other


def test_a_saga_that_crashes_is_told_without_its_text(steps, register, monkeypatch):
    monkeypatch.setattr(mr, "_run_saga", _raise)
    reply, said = register()
    assert reply.status_code == 503
    detail = reply.json()["detail"]
    assert detail["status"] == "rejected"
    assert re.fullmatch(rf"v0\.2 saga crashed \(not a step failure\): {MARK.pattern}\. "
                        r"Substrate state is undefined; retry will converge\.", detail["reason"])
    _clean(reply.text + said)
    assert re.search(rf"ERROR .*v0\.2 saga crashed for \S+: {MARK.pattern}", said)
    assert "Traceback" not in said


AROUND = [
    (("sync_parameterised_by_edges",), "parameterised_by: sync FAILED for mesh:x (", "NEO4J_URI", 200),
    (("sweep_stale_weaviate_predicate_rows",), "sweep_stale_weaviate_predicate_rows failed",
     "WEAVIATE_HTTP_HOST|WEAVIATE_GRPC_HOST", 200),
    (("mark_registration_complete",), "registration completed but marking failed (",
     "WEAVIATE_HTTP_HOST|WEAVIATE_GRPC_HOST", 200),
    (("evict_undeployed_frontend_versions",), "frontend version eviction failed for",
     "WEAVIATE_HTTP_HOST|WEAVIATE_GRPC_HOST", 200),
    (("probe_both_stores", "compensate_neo4j_predicate_edge"), "saga compensation FAILED to DELETE Neo4j edge",
     "NEO4J_URI", 503),
    (("probe_both_stores", "compensate_weaviate_predicate_row"), "saga compensation FAILED to DELETE Weaviate Predicate row",
     "WEAVIATE_HTTP_HOST|WEAVIATE_GRPC_HOST", 503),
]


@pytest.mark.parametrize("broken, words, setting, status", AROUND, ids=[a[0][-1] for a in AROUND])
def test_a_best_effort_step_that_fails_is_logged_without_its_text(steps, register, broken, words, setting, status):
    """These never decide the reply. Each line names the store by its setting."""
    steps(*broken)
    reply, said = register(tool_kind="Presentation", frontend_id="ui", archetype="card", version="1",
                           endpoint_url="", subject_uri="mesh:In", predicate_iri="mesh:x", object_uri="mesh:Out")
    assert reply.status_code == status, reply.text
    _clean(reply.text + said)
    assert re.search(rf"{re.escape(words)}.*{MARK.pattern} setting={re.escape(setting)}(?![A-Z|])", said, re.S), said


def test_the_governance_record_and_the_curie_lookup_are_logged_without_their_text(steps, register, monkeypatch):
    monkeypatch.setattr(mr, "_emit_to_datahub", _raise)
    monkeypatch.setattr(mr, "_get_neo4j_driver", _raise)
    monkeypatch.setattr(mr, "_run_saga", lambda **_k: SimpleNamespace(
        http_code=200, forward_retry_attempts=3, elapsed_s=0.0))
    reply, said = register()
    assert reply.status_code == 200, reply.text
    _clean(reply.text + said)
    assert re.search(rf"DataHub emit failed .*{MARK.pattern} setting=DATAHUB_GMS_URL", said)
    assert re.search(rf"CURIE expansion failed for mesh:In: {MARK.pattern} setting=NEO4J_URI", said)


# ── what Restate stores ──────────────────────────────────────────────────────────────────────

class _Journal:
    """Restate's context, down to what the handler uses. `run` keeps what a real step would store."""

    def __init__(self, key):
        self._key, self.stored = key, {}

    def key(self):
        return self._key

    async def run(self, name, action, **_options):
        self.stored[name] = action()
        return self.stored[name]


def _through_restate(monkeypatch):
    """One registration through the Restate handler: every stored step, and the saga's."""
    monkeypatch.setitem(sys.modules, "main", mr)  # the image's flat layout, and the handler's first try
    request = {k: MANIFEST[k] for k in ("verb_iri", "input_uri", "output_uri", "endpoint_url")}
    request["tool_urn"] = "urn:x"
    journal = _Journal(v2_restate._make_registration_key("mesh:x", "urn:x"))
    handler = v2_restate.registration_saga_object.handlers[v2_restate.SAGA_HANDLER_NAME].fn
    returned = asyncio.run(handler(journal, request))
    stored = journal.stored[v2_restate.SAGA_STEP_NAME]
    assert stored == returned and stored["http_code"] == 503
    return journal.stored, stored


@pytest.mark.parametrize("step, words", FAILS, ids=[s for s, _ in FAILS])
def test_the_step_restate_stores_holds_no_text(steps, monkeypatch, step, words):
    """The saga's failure is the RESULT of a step that succeeded, so Restate keeps it."""
    steps(step)
    kept, stored = _through_restate(monkeypatch)
    assert stored["reason"].startswith(words) and TOLD.match(stored["reason"], len(words))
    _clean(repr(kept))


# ── the substrate's own lines ────────────────────────────────────────────────────────────────

def test_a_row_written_without_its_vector_is_told_without_the_embedders_text(monkeypatch, capsys):
    result = MeshWriteResult.written_without_vector(f"embed: _StoreDown: {TEXT}")
    writer = SimpleNamespace(write_with_payload=lambda *_a, **_k: result, embeds_after_swap=0, embeds_reused=0)
    monkeypatch.setattr(substrate, "_ensure_predicate_collection", lambda _c: None)
    monkeypatch.setattr(substrate, "_predicate_writer", lambda _c: writer)
    monkeypatch.setattr(substrate, "registrar_initiator", object)
    substrate.upsert_weaviate_predicate_row(
        weaviate_client=object(), verb_iri="mesh:x", input_uri="mesh:In", output_uri="mesh:Out",
        description="d", endpoint_url="http://x", owner_persona="AUDITOR", domains=[], cost_class="fast",
        requires_human_approval=False, synonyms=[], anti_synonyms=[], tool_urn="urn:x")
    said = capsys.readouterr().out
    _clean(said)
    assert re.search(rf"writing without vector .*{MARK.pattern} setting=LLM_BASE_URL", said)


def test_a_property_check_that_fails_is_told_without_its_text(capsys):
    client = SimpleNamespace(collections=SimpleNamespace(exists=lambda _n: True, get=_raise))
    substrate._ensure_predicate_collection(client)
    said = capsys.readouterr().out
    _clean(said)
    assert re.search(rf"embed property check skipped: {MARK.pattern} setting=WEAVIATE_HTTP_HOST", said)


@pytest.mark.parametrize("outcome, reason", [("unreachable", "unreachable"), ("failed", "error"), ("refused", "error")])
def test_a_store_that_did_not_answer_keeps_that_reason(outcome, reason):
    """The registrar turns a write result into an exception; the reason comes from the result."""
    refused = substrate.RegistrarStoreRefused("a write", outcome=outcome, detail=TEXT)
    assert v2_saga.failure(refused).startswith(f"reason={reason} type=RegistrarStoreRefused sha8=")


# ── the seal ─────────────────────────────────────────────────────────────────────────────────

MODULES = sorted((ROOT / "agent_fleet" / "mesh_registrar").glob("*.py"))
TELLER = "_told"
ALLOWED = {"failure", "type", "isinstance", TELLER}
TRACEBACKS = {"print_exc", "format_exc", "print_exception", "format_exception", "exc_info"}


def _tail(node: ast.AST) -> str:
    return node.attr if isinstance(node, ast.Attribute) else getattr(node, "id", "")


def _called(node: ast.Call) -> str:
    return _tail(node.func)


def _reads(node: ast.AST, names: set[str]):
    """Lines under `node` that read one of `names` where its text could come out."""
    if isinstance(node, ast.Call) and _called(node) in ALLOWED:
        return
    if isinstance(node, ast.Subscript) and _tail(node.value) == "NOT_READ_BACK" \
            and [_tail(key) for key in getattr(node.slice, "elts", ())] == ["store", "answered"]:
        return  # a key into our own sentences
    if isinstance(node, ast.Raise):
        if node.exc is not None and not isinstance(node.exc, ast.Name):
            yield from _reads(node.exc, names)
        return
    if isinstance(node, ast.Assign) and isinstance(node.value, ast.Name) \
            and all(isinstance(t, ast.Name) for t in node.targets):
        return  # a local: `text_sites` reads it too
    if isinstance(node, ast.Compare) and all(isinstance(op, (ast.Is, ast.IsNot)) for op in node.ops):
        return
    if isinstance(node, ast.Name) and node.id in names and isinstance(node.ctx, ast.Load):
        yield node.lineno
    for child in ast.iter_child_nodes(node):
        yield from _reads(child, names)


def _own(scope: ast.AST):
    """Every node of a function, closures included; of a module, only what runs at import."""
    for node in ast.iter_child_nodes(scope):
        if isinstance(scope, ast.Module) or getattr(scope, "at_import", False):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                continue
            node.at_import = True
        yield node
        yield from _own(node)


def _names_given(nodes: list[ast.AST], names: set[str]) -> set[str]:
    """`names`, and every name assigned one of them, however many steps away."""
    while True:
        more = {t.id for n in nodes if isinstance(n, ast.Assign) and isinstance(n.value, ast.Name)
                and n.value.id in names for t in n.targets if isinstance(t, ast.Name)}
        if more <= names:
            return names
        names = names | more


def text_sites(source: str) -> list[int]:
    found: set[int] = set()
    for kind in (ast.Module, (ast.FunctionDef, ast.AsyncFunctionDef)):
        tree = ast.parse(source)
        for scope in [n for n in ast.walk(tree) if isinstance(n, kind)]:
            nodes = list(_own(scope))
            if getattr(scope, "name", "") == TELLER:
                given = _names_given(nodes, {a.arg for a in ast.walk(scope.args) if isinstance(a, ast.arg)})
                found.update(line for stmt in scope.body for line in _reads(stmt, given))
            for arm in [n for n in nodes if isinstance(n, ast.ExceptHandler) and n.name]:
                found.update(line for stmt in arm.body for line in _reads(stmt, {arm.name}))
                held = _names_given(list(ast.walk(arm)), {arm.name}) - {arm.name}
                held = _names_given(nodes, held)
                # A module's name can be read by any function in it.
                found.update(line for stmt in scope.body for line in _reads(stmt, held))
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Call):
            if (_called(node) == "exception" and isinstance(node.func, ast.Attribute)) \
                    or _called(node) in TRACEBACKS or any(k.arg == "exc_info" for k in node.keywords):
                found.add(node.lineno)
    return sorted(found)


@pytest.mark.parametrize("module", MODULES, ids=[m.name for m in MODULES])
def test_no_line_of_the_registrar_can_repeat_a_failures_text(module):
    assert not text_sites(module.read_text(encoding="utf-8")), (
        f"{module.name}: say `failure(exc)`, not the exception")


def test_the_seal_reads_the_whole_registrar():
    assert {"main.py", "v2_saga.py", "v2_substrate.py", "v2_restate.py"} <= {m.name for m in MODULES}


ARM = "def f():\n  try:\n    g()\n  except Exception as e:\n    "
PLANTED = {
    "str": "return str(e)",
    "f-string": "return f'failed: {e}'",
    "log argument": "logger.error('failed: %s', e)",
    "print": "print('failed', e)",
    "args": "return e.args[0]",
    "a local": "last = e\n  return str(last)",
    "format_exc": "return traceback.format_exc()",
    "print_exc": "traceback.print_exc()",
    "logger.exception": "logger.exception('failed')",
    "exc_info": "logger.error('failed', exc_info=True)",
    "in a new exception": "raise RuntimeError(f'failed: {e}') from e",
    "a second local": "a = e\n  b = a\n  print(b)",
    "a third local": "a = e\n  b = a\n  c = b\n  print(c)",
    "another logger's exception": "audit.exception('failed')",
}
AT_IMPORT = "why = None\ntry:\n  g()\nexcept Exception as e:\n  why = e\n"


@pytest.mark.parametrize("planted", PLANTED.values(), ids=PLANTED)
def test_control_a_planted_line_is_seen(planted):
    assert text_sites(ARM + planted)


@pytest.mark.parametrize("read", ["print(why)", "def f():\n  return str(why)"], ids=["at import", "in a function"])
def test_control_a_name_kept_at_import_is_seen(read):
    assert text_sites(AT_IMPORT + read)
    assert not text_sites(AT_IMPORT + read.replace("print", "failure").replace("str", "failure"))


@pytest.mark.parametrize("line, seen", [
    ("return failure(x)", False), ("return f'{ours.NOT_READ_BACK[x.store, x.answered]}: {failure(x)}'", False),
    ("return str(x)", True), ("return f'{x.store}'", True), ("y = x\n  return f'{y}'", True),
    ("return OTHER[x.store, x.answered]", True), ("return NOT_READ_BACK[x.args]", True)])
def test_control_the_seal_reads_the_function_that_tells(line, seen):
    assert bool(text_sites(f"def {TELLER}(x):\n  {line}")) is seen


@pytest.mark.parametrize("fine", [
    "logger.error('failed: %s', failure(e, 'NEO4J_URI'))", "logger.error(type(e).__name__)",
    "raise RuntimeError('our words') from e", "last = e\n  assert last is not None\n  raise last"])
def test_control_the_allowed_forms_are_not_seen(fine):
    assert not text_sites(ARM + fine)
