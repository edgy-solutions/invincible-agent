"""ENGINE O SAYS A REASON, NEVER AN EXCEPTION'S OWN TEXT.

saf's rulings of 2026-12-24. A reply that reports a failed read or model call carries a fixed reason,
which for a store that could not be reached is the kind of failure. A log line adds the exception's
type, the first 8 hex of the sha256 of its message, and the NAME of the setting that holds the store's
address. The message goes to neither, and the setting's value to neither.

THE SEAL reads the syntax tree of every engine O module. In an `except ... as e` arm, `e` may be used
only inside a call that cannot repeat its text (`ALLOWED`), in `raise ... from e`, or to build one of
the CARRIERS: results and exceptions that move inside the engine and whose own reader is held to the
same rule. A result's `.detail` may be read only by those calls. `logging.exception`, `exc_info` and
the calls that hand out a traceback (`TRACEBACKS`) give the message, so none is allowed. The settings a log line names must be string literals out of
`SETTINGS`, so no variable that holds an address can be printed there.

IT READS ENGINE O'S OWN FOLDER ONLY. A shared helper that writes to engine O's log is held by a behaviour
test: `tests/routing/test_a_failed_read_or_call_answers_a_reason.py` has the one for `mesh_vectors.py`.

An exception that no route catches is not in the source to be read here. The middleware that logs it is
held by `test_engine_o_logs_an_uncaught_failure_without_its_text.py`.

KNOWN LIMITS, each for a change of its own. The seal does not see: a result printed whole
(`f"{read}"`), `getattr(read, "detail")`, `asdict(read)`, an `except*` arm, or a store's `resp.text`
put in a reply. Engine O has none of these.

Run: uv run --frozen --extra agent-fleet python -m pytest tests/security/test_engine_o_says_a_reason_not_an_exceptions_text.py -q
"""
from __future__ import annotations

import ast
import socket
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tests" / "routing"))
sys.path.insert(0, str(ROOT / "tests"))
from agent_fleet.utils import failure_text as ft  # noqa: E402
from agent_fleet.utils.mesh_graph import Neo4jGraph  # noqa: E402
from iagent_mesh import Initiator  # noqa: E402
from iagent_mesh.results import MeshResult  # noqa: E402

ENGINE = ROOT / "agent_fleet" / "ontology_service"

#: Calls that take an exception or a result and cannot repeat its message.
ALLOWED = {"failure", "failure_reason", "read_failure", "read_reason", "type", "isinstance"}
#: Built from an exception's text, and read inside the engine only: (module, name).
CARRIERS = {
    ("main.py", "failed"), ("mesh_ontology.py", "failed"), ("mesh_ontology.py", "unreachable"),
    ("mesh_ontology.py", "_Unreachable"), ("where_used.py", "DatasetRefused"),
    ("graph_writes.py", "stop"),  # kept as it is, and raised again by `write`
}
#: `rows_or_refuse` moves a result's detail into the exception its callers catch.
#: `_status_code` takes three digits out of it and nothing else.
DETAIL_CARRIERS = {("read_outcome.py", "rows_or_refuse"), ("graph_writes.py", "_status_code")}
#: THE ONE REPLY that repeats an exception's text: what is wrong with the caller's own parameters,
#: which the caller needs to correct the request. Held below to say nothing read from a store or file.
PARAMETER_REPLY = "build_selects"
#: Calls that print or return a traceback, and with it the message, whatever module they are read from.
TRACEBACKS = {"print_exc", "format_exc", "print_exception", "format_exception", "exc_info"}
#: What a handler may read off an exception by attribute: none of these is its message.
#: `call` and `top_uri` are what `_SubjectCallReady` carries, a signal and not a failure.
SAFE_ATTRIBUTES = {"raw_output", "status_code", "call", "top_uri"}


def _name(call: ast.Call) -> str:
    return call.func.attr if isinstance(call.func, ast.Attribute) else getattr(call.func, "id", "?")


def _uses(node: ast.AST, var: str, module: str):
    """Every place under `node` where the exception named `var` could give up its text."""
    if isinstance(node, ast.Call):
        if _name(node) in ALLOWED or (module, _name(node)) in CARRIERS:
            return
        if _name(node) == "getattr" and len(node.args) > 1 and isinstance(node.args[1], ast.Constant) \
                and node.args[1].value in SAFE_ATTRIBUTES:
            return
    if isinstance(node, ast.Raise):
        if node.exc is not None and not isinstance(node.exc, ast.Name):
            yield from _uses(node.exc, var, module)
        return
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == var:
        # Setting one gives nothing up: what is put there is read as an expression of its own.
        if isinstance(node.ctx, ast.Load) and node.attr not in SAFE_ATTRIBUTES:
            yield node.lineno
        return
    if isinstance(node, ast.Name) and node.id == var and isinstance(node.ctx, ast.Load):
        yield node.lineno
        return
    for child in ast.iter_child_nodes(node):
        yield from _uses(child, var, module)


def _details(node: ast.AST, module: str, inside: str = ""):
    if isinstance(node, ast.Call) and _name(node) in ALLOWED:
        return
    if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
        inside = node.name
    if isinstance(node, ast.Attribute) and node.attr == "detail" and isinstance(node.ctx, ast.Load) \
            and (module, inside) not in DETAIL_CARRIERS:
        yield node.lineno
    for child in ast.iter_child_nodes(node):
        yield from _details(child, module, inside)


def text_sites(source: str, module: str) -> list[int]:
    """Lines of `source` that could put a failure's own text somewhere it can be read."""
    tree, found = ast.parse(source), set(_details(ast.parse(source), module))
    for node in ast.walk(tree):
        if isinstance(node, ast.Try):
            parameters = [_name(s.value) for s in node.body
                          if isinstance(s, ast.Assign) and isinstance(s.value, ast.Call)]
            for arm in node.handlers:
                if arm.name and not (module == "main.py" and parameters == [PARAMETER_REPLY]
                                     and len(node.body) == 1
                                     and ast.unparse(arm.type) == "DeclaredQueryError"):
                    for stmt in arm.body:
                        found.update(_uses(stmt, arm.name, module))
        if isinstance(node, ast.Call):
            on_a_logger = isinstance(node.func, ast.Attribute) and "log" in ast.unparse(node.func.value).lower()
            if (_name(node) == "exception" and on_a_logger) or _name(node) in TRACEBACKS or any(
                    k.arg == "exc_info" for k in node.keywords):
                found.add(node.lineno)
    return sorted(found)


def silent_context_raises(source: str) -> list[int]:
    """Lines in an `except` arm that raise another exception and do not say `from`. The caught one
    stays behind it, and the web server prints both. Raising the caught one again is not flagged."""
    found = []

    def walk(node: ast.AST, arm: ast.ExceptHandler | None) -> None:
        if isinstance(node, ast.ExceptHandler):
            arm = node
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
            arm = None                      # its body runs later, or not at all
        if isinstance(node, ast.Raise) and arm and node.exc is not None and node.cause is None \
                and not (isinstance(node.exc, ast.Name) and node.exc.id == arm.name):
            found.append(node.lineno)
        for child in ast.iter_child_nodes(node):
            walk(child, arm)

    walk(ast.parse(source), None)
    return found


#: Where engine O's stores are set. A log line names one, or each store the read could have failed on.
SETTINGS = {"NEO4J_URI", "JENA_SPARQL_ENDPOINT", "TOPAZ_AUTHORIZER_URL", "TOPAZ_DIRECTORY_URL",
            "LLM_BASE_URL", "WEAVIATE_HTTP_HOST", "WEAVIATE_GRPC_HOST"}
#: THE LOG LINES THAT NAME NO SETTING, by the function they are in, with why.
NO_SETTING = {
    ("caller_binding.py", "load_delegates"): "a file, and the line names it",
    ("action_narrowing.py", "narrow"): "a file, and the line names it",
    ("main.py", "_load_domain_consumption_for_notice_parts"): "a file, and the line names it",
    ("main.py", "where_used_route"): "a file",
    ("main.py", "declared_query_route"): "a file, and rows that do not fit their declared shape",
    ("main.py", "execute_sparql"): "the local rdflib graph, which has no address",
    ("main.py", "lifespan"): "building a registration; the registrar's own client logs its calls",
    ("main.py", "_call_resolver"): "a provider: its address is a registry row, and the line names it",
    ("main.py", "find_compatible_verbs"): "follow-on offers: shaping in process and more than one read",
    ("inflight.py", "_key"): "rendering a request in process",
    # A model call goes through a fallback list of clients, each with an address of its own.
    **{("main.py", f): "a model call" for f in (
        "resolve", "classify_legacy_table", "fill_slots", "route_intent", "route_and_plan",
        "classify_predicate")},
}


def setting_sites(source: str, module: str) -> tuple[list[int], set[tuple[str, str]]]:
    """(lines that hand a log helper anything but a known setting's literal name, who names none)."""
    wrong, without = [], set()

    def walk(node: ast.AST, inside: str) -> None:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            inside = node.name
        if isinstance(node, ast.Call) and _name(node) in ("failure", "read_failure"):
            if node.keywords or not all(isinstance(a, ast.Constant) and a.value in SETTINGS
                                        for a in node.args[1:]):
                wrong.append(node.lineno)
            if len(node.args) == 1:
                without.add((module, inside))
        for child in ast.iter_child_nodes(node):
            walk(child, inside)

    walk(ast.parse(source), "")
    return wrong, without


MODULES = sorted(p.name for p in ENGINE.glob("*.py"))


@pytest.mark.parametrize("module", MODULES)
def test_no_line_can_repeat_a_failures_text(module):
    source = (ENGINE / module).read_text(encoding="utf-8")
    lines = source.splitlines()
    assert not [f"{module}:{n}: {lines[n - 1].strip()}" for n in text_sites(source, module)]


@pytest.mark.parametrize("module", MODULES)
def test_a_raise_in_an_except_arm_says_what_it_came_from(module):
    lines = silent_context_raises((ENGINE / module).read_text(encoding="utf-8"))
    assert not [f"{module}:{n}" for n in lines]


@pytest.mark.parametrize("raised, flagged", [
    ("raise ValueError('x')", True), ("if True:\n        raise ValueError('x')", True),
    ("raise other", True), ("raise ValueError('x') from None", False),
    ("raise ValueError('x') from e", False), ("raise", False), ("raise e", False)])
def test_control_a_raise_without_from_is_seen(raised, flagged):
    assert bool(silent_context_raises(ARM + raised)) is flagged


def test_a_log_line_names_the_setting_and_never_holds_its_value():
    wrong, without = [], set()
    for module in MODULES:
        lines, names = setting_sites((ENGINE / module).read_text(encoding="utf-8"), module)
        wrong += [f"{module}:{n}" for n in lines]
        without |= names
    assert not wrong
    assert without == set(NO_SETTING), without ^ set(NO_SETTING)


def test_every_setting_named_is_one_the_fleet_reads():
    """A name nothing reads would send the person looking to a setting that does not exist."""
    read = "".join((ROOT / f).read_text(encoding="utf-8") for f in (
        "agent_fleet/ontology_service/substrate_posture.py", "agent_fleet/utils/weaviate_utils.py",
        "agent_fleet/utils/embed.py")) + "".join(
        line for line in (ENGINE / "main.py").read_text(encoding="utf-8").splitlines(True)
        if "os.getenv(" in line)
    assert not [s for s in SETTINGS if s not in read]


@pytest.mark.parametrize("handed", [
    "_NEO4J_URI", "os.getenv('NEO4J_URI')", "f'{TOPAZ_DIRECTORY_URL}'", "'bolt://graph.invalid:7687'",
    "'NEO4J_PASSWORD'", "*settings"])
def test_control_a_settings_value_is_seen(handed):
    assert setting_sites(ARM + f"logging.error('failed: %s', failure(e, {handed}))", "main.py")[0]


def test_the_seal_reads_engine_o():
    assert "main.py" in MODULES and len(MODULES) >= 20


ARM = "try:\n    f()\nexcept Exception as e:\n    "
PLANTED = [
    pytest.param(ARM + "raise HTTPException(status_code=503, detail=f'failed: {e}') from e", id="503"),
    pytest.param(ARM + "raise HTTPException(status_code=502, detail=str(e)) from e", id="502"),
    pytest.param(ARM + "return Reply(reasoning=f'unavailable: {e}')", id="field-of-a-200"),
    pytest.param(ARM + "logging.error('failed: %s', e)", id="log"),
    pytest.param(ARM + "logging.error('failed: %r', e.args)", id="log-args"),
    pytest.param(ARM + "print(f'failed: {e}')", id="print"),
    pytest.param(ARM + "why = str(e)\n    print(why)", id="through-a-local"),
    pytest.param(ARM + "note(e)", id="through-a-helper"),
    pytest.param(ARM + "e.failure_reason = str(e)", id="put-on-the-exception"),
    pytest.param(ARM + "logging.exception('failed')", id="log-exception"),
    pytest.param(ARM + "logging.error('failed', exc_info=True)", id="exc-info"),
    *[pytest.param(ARM + f"{call}", id=call) for call in (
        "traceback.print_exc()", "print(traceback.format_exc())", "traceback.print_exception(*seen)",
        "print(traceback.format_exception(*seen))", "print(sys.exc_info()[1])", "print(format_exc())",
        "logger.exception('failed')")],
    pytest.param("return_ = {'detail': read.detail}", id="a-results-detail"),
    pytest.param("logging.error('failed: %s', read.detail)", id="a-results-detail-logged"),
    pytest.param("try:\n    x = shape_selects()\nexcept DeclaredQueryError as e:\n    "
                 "raise HTTPException(status_code=422, detail=str(e)) from e", id="the-rows-shape"),
]


@pytest.mark.parametrize("planted", PLANTED)
def test_control_a_planted_site_is_seen(planted):
    assert text_sites(planted, "main.py")


def test_control_the_allowed_forms_are_not_seen():
    assert not text_sites(
        ARM + "logging.error('failed: %s', failure(e))\n    "
        "raise HTTPException(status_code=503, detail=f'failed: {failure_reason(e)}') from e", "main.py")
    assert not text_sites(ARM + "e.failure_reason = reason\n    raise", "main.py")


# ── the one exception: what is wrong with the caller's own parameters ───────────────────────────

def test_the_parameter_reply_says_only_the_parameters_and_the_declaration():
    """`build_selects` words its refusals from the verb's name, its declared parameter names and what
    the caller sent. It takes no rows, and reads no store and no file."""
    tree = ast.parse((ROOT / "agent_fleet/utils/declared_query.py").read_text(encoding="utf-8"))
    build = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == PARAMETER_REPLY)
    named = {a.arg for a in build.args.args + build.args.kwonlyargs}
    assert named == {"verb", "params", "documents"}
    raised = [n for n in ast.walk(build) if isinstance(n, ast.Raise)]
    assert len(raised) >= 3
    said = {ast.unparse(v.value) for r in raised for v in ast.walk(r)
            if isinstance(v, ast.FormattedValue)}
    assert said <= {"verb.verb", "sorted(verb.params)", "missing", "extra", "k", "v"}, said
    assert not {_name(c) for c in ast.walk(build) if isinstance(c, ast.Call)} & {
        "open", "read_text", "read_bytes", "execute_sparql", "session", "get", "post"}


# ── the helper ──────────────────────────────────────────────────────────────────────────────────

HOST = "graph.invalid:7687"


def _raised(exc, *, cause=None, context=None, suppress=False):
    """`exc` with the links Python sets for `raise exc from cause` and for a raise inside a handler."""
    exc.__cause__, exc.__context__ = cause, context
    exc.__suppress_context__ = suppress or cause is not None
    return exc


def _named(name, *bases, **attrs):
    """A class named as a driver names its own. The helper imports no driver and reads names."""
    return type(name, bases or (Exception,), attrs)


ServiceUnavailable = _named("ServiceUnavailable")
ConnectError = _named("ConnectError", _named("NetworkError"))
QueryError = _named("WeaviateQueryError")


def _rpc(code):
    status = type("Status", (), {"name": code})()
    return _named("AioRpcError", _named("RpcError"), code=lambda self: status)(HOST)


def _refused():
    return ConnectionRefusedError(HOST)


#: One failure of each kind, linked the way the real clients link theirs (neo4j, httpx, weaviate).
CASES = [
    ("neo4j-refused", _raised(ServiceUnavailable(HOST), cause=_raised(
        ServiceUnavailable(HOST), cause=_refused())), "unreachable_refused"),
    ("httpx-refused", _raised(ConnectError(HOST), cause=_raised(ConnectError(HOST), suppress=True,
        context=_raised(OSError(HOST), cause=ExceptionGroup("all", [_refused(), _refused()])))),
     "unreachable_refused"),
    ("bare-refused", _refused(), "unreachable_refused"),
    ("neo4j-name", _raised(ServiceUnavailable(HOST), cause=socket.gaierror(-2, HOST)), "unreachable_name"),
    ("httpx-name", _raised(ConnectError(HOST), cause=_raised(ConnectError(HOST), suppress=True,
        context=socket.gaierror(-2, HOST))), "unreachable_name"),
    ("bare-timeout", TimeoutError(HOST), "unreachable_timeout"),
    ("socket-timeout", socket.timeout(HOST), "unreachable_timeout"),
    ("httpx-timeout", _named("ReadTimeout", _named("TimeoutException"))(HOST), "unreachable_timeout"),
    ("neo4j-timeout", _raised(ServiceUnavailable(HOST), cause=TimeoutError(HOST)), "unreachable_timeout"),
    ("weaviate-deadline", _raised(QueryError(HOST), context=_rpc("DEADLINE_EXCEEDED")), "unreachable_timeout"),
    ("neo4j-says-no-more", ServiceUnavailable(HOST), "unreachable"),
    ("connection-reset", ConnectionResetError(HOST), "unreachable"),
    ("weaviate-unavailable", _raised(QueryError(HOST), context=_rpc("UNAVAILABLE")), "unreachable"),
    ("neo4j-answered", _named("CypherSyntaxError", _named("ClientError", _named("Neo4jError")))(HOST),
     "store_error"),
    ("httpx-status", _named("HTTPStatusError")(HOST), "store_error"),
    ("weaviate-answered", _raised(QueryError(HOST), context=_rpc("INVALID_ARGUMENT")), "store_error"),
    ("model-limit", _named("BamlTimeoutError")(HOST), "timed_out"),
    ("a-defect", ValueError(HOST), "error"),
    # The defect is what failed. That a connection had also failed earlier is not this failure's kind.
    ("defect-while-handling", _raised(KeyError(HOST), context=_refused()), "error"),
    ("answered-from-a-refusal", _raised(_named("Neo4jError")(HOST), cause=_refused()), "store_error"),
]


@pytest.mark.parametrize("exc, says", [pytest.param(e, s, id=i) for i, e, s in CASES])
def test_the_reason_is_read_from_the_types(exc, says):
    assert ft.failure_reason(exc) == says


def test_every_reason_has_a_case():
    assert {s for _, _, s in CASES} == set(ft.REASONS)


@pytest.mark.parametrize("message", [
    "Connection refused", "[Errno 111] Connection refused", "timed out", "Name or service not known",
    "the store answered with an error: 503"])
def test_the_message_never_decides_the_reason(message):
    assert ft.failure_reason(RuntimeError(message)) == "error"
    assert ft.failure_reason(ServiceUnavailable(message)) == "unreachable"


@pytest.mark.parametrize("word", [HOST, "refused", "", None, 503])
def test_a_word_not_on_the_list_is_not_repeated(word):
    """An exception may carry its reason. Only one of the seven is taken from it."""
    exc = RuntimeError("m")
    exc.failure_reason = word
    assert ft.failure_reason(exc) == "error"
    assert ft.failure(exc) == f"reason=error type=RuntimeError sha8={ft.sha8('m')}"


def test_the_reasons_are_these_seven():
    """saf's ruling of 2026-12-24. Another one needs a ruling."""
    assert ft.REASONS == ("unreachable_refused", "unreachable_timeout", "unreachable_name",
                          "unreachable", "store_error", "timed_out", "error")


def test_a_reader_that_failed_does_not_say_the_store_answered():
    """`Neo4jGraph` answers `failed` for a Neo4j it could not reach too, so the reply says `error`.
    It narrows, and this test changes with it, when the adapters give a fixed code for the failure."""
    class _Down:
        def execute_query(self, *_, **__):
            raise ServiceUnavailable(HOST) from ConnectionRefusedError(HOST)

        session = execute_query

    read = Neo4jGraph(driver=_Down()).verbs_for(
        Initiator(subject="ana@x", kind="person"), "urn:x#A", max_hops=3)
    assert read.outcome == "failed"
    assert ft.read_reason(read) == "error" and HOST not in ft.read_failure(read, "NEO4J_URI")


def test_a_cycle_in_the_chain_ends():
    one, two = ServiceUnavailable(HOST), ServiceUnavailable(HOST)
    one.__cause__, two.__cause__ = two, one
    assert ft.failure_reason(one) == "unreachable"


def test_the_hash_is_eight_characters():
    """Against a literal: every other test compares with `sha8` itself."""
    assert ft.sha8("abc") == "ba7816bf"


def test_a_log_line_carries_kind_type_hash_and_the_settings_name():
    said = ft.failure(_raised(ServiceUnavailable(HOST), cause=_refused()), "NEO4J_URI")
    assert said == (f"reason=unreachable_refused type=ServiceUnavailable sha8={ft.sha8(HOST)} "
                    "setting=NEO4J_URI")
    assert ft.failure(ValueError(HOST), "NEO4J_URI", "TOPAZ_DIRECTORY_URL").endswith(
        " setting=NEO4J_URI|TOPAZ_DIRECTORY_URL")
    assert HOST not in said and "graph" not in said


@pytest.mark.parametrize("value", [f"bolt://{HOST}", HOST, "http://topaz-svc:9393", ""])
def test_a_value_handed_in_for_a_name_is_not_printed(value):
    for said in (ft.failure(ValueError("x"), value), ft.read_failure(MeshResult.failed("x"), value)):
        assert said.endswith(" setting=not-a-setting-name")


def test_a_read_and_a_caught_exception_with_one_cause_share_a_hash():
    read = MeshResult.failed(f"verbs_for: ServiceUnavailable: {HOST}")
    assert ft.read_failure(read, "NEO4J_URI") == (
        f"reason=error type=ServiceUnavailable sha8={ft.sha8(HOST)} setting=NEO4J_URI")


def test_a_read_that_leaves_the_message_out_still_gives_its_type():
    detail = "graph.shape: ServiceUnavailable"
    assert ft.read_failure(MeshResult.failed(detail), "NEO4J_URI") == (
        f"reason=error type=ServiceUnavailable sha8={ft.sha8(detail)} setting=NEO4J_URI")


@pytest.mark.parametrize("detail", [
    f"{HOST} refused", f"nominate(C): {HOST} said no", f"C: written with model='{HOST}'; refusing",
    "graph.shape: refused"])
def test_a_detail_of_another_shape_gives_no_text(detail):
    said = ft.read_failure(MeshResult.unreachable(detail))
    assert said == f"reason=unreachable type=- sha8={ft.sha8(detail)}"
