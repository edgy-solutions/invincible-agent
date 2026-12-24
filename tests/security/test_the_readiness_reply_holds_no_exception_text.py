"""`/readyz` answers without a credential, so it says why an engine is not ready without repeating an
exception's message.

Ruled by saf on 2026-12-24, for every engine that mounts it: `last_error` records the component, a
reason from a closed list, the exception's type and the sha8 of its text, and never the text. The same
holds for the 503 body, the line the deadline logs and the termination message, which are all built
from it, and for every line logged while a registration fails, the SDK transport's own included.
Engine LG adds its checkpointer to that body and to `/health`, so it is held here too.

Each failure below names a host and an account. The names of silent stores stay: they are written in
our own source.

Run: uv run --frozen --extra agent-fleet python -m pytest tests/security/test_the_readiness_reply_holds_no_exception_text.py -q
"""
from __future__ import annotations

import ast
import asyncio
import json
import logging
import re
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel

import agent_fleet.utils.mesh_registration as mr

_REPO = Path(__file__).resolve().parents[2]
_HELPER = _REPO / "agent_fleet" / "utils" / "mesh_registration.py"

HOST = "db-7.plant.internal"
TEXT = f'connection to server at "{HOST}", port 5432 failed: password authentication failed for user "svc_lg"'
#: sha256 of TEXT, first 8 hex, as a literal: a helper that hashes something else is caught.
TEXT_SHA8 = "ca5dd9a6"
#: Pieces of TEXT, so that a cut-down copy of it is caught too.
PIECES = (HOST, "plant.internal", "5432", "svc_lg", "password", "connection to server")


class OperationalError(Exception):
    """Named like a driver's, to check that the type is kept."""


def _clean(where: str, said: str) -> None:
    held = [p for p in PIECES if p in said]
    assert not held, f"{where} repeats the exception's message ({held}): {said}"


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(mr, "_REG_STATE", {"status": mr._REG_PENDING, "components": {}, "last_error": None})
    monkeypatch.setattr(mr, "_STARTED_AT", mr.time.monotonic())
    monkeypatch.setattr(mr, "_DEADLINE_S", 900.0)
    monkeypatch.setattr(mr, "_DEADLINE_EXITED", False)
    monkeypatch.delenv("MESH_REGISTER_DEADLINE_S", raising=False)


def _ready(expect: int) -> str:
    app = FastAPI()
    mr.mount_readiness(app)
    r = TestClient(app).get("/readyz")
    assert r.status_code == expect, r.text
    return r.text


def _everything_said(monkeypatch, tmp_path, caplog) -> dict[str, str]:
    """The 503 before the deadline and after it, the deadline's log line and the termination message."""
    said = {"503 body": _ready(503)}
    monkeypatch.setattr(mr, "_STARTED_AT", mr.time.monotonic() - 901.0)
    said["503 body past the deadline"] = _ready(503)
    end = tmp_path / "termination-log"
    caplog.clear()
    with caplog.at_level(logging.ERROR, logger=mr.logger.name):
        assert mr.check_registration_deadline(exit_fn=lambda code: None, termination_log=str(end))
    said["deadline log line"] = "\n".join(r.getMessage() for r in caplog.records)
    said["termination message"] = end.read_text(encoding="utf-8")
    return said


def _an_attempt_raises(monkeypatch) -> None:
    """The real retry loop, over one attempt that raises and one that stops it."""
    class _Stop(BaseException):
        pass

    turns = iter([OperationalError(TEXT), _Stop()])

    def attempt():
        raise next(turns)

    monkeypatch.setattr(mr.time, "sleep", lambda s: None)
    with pytest.raises(_Stop):
        mr._retry_forever("engine-x", attempt)


def _the_registrar_refuses(monkeypatch) -> None:
    """A registration the real helper sends, refused for good by a registrar that quotes its graph."""
    from iagent_mesh import registration_transport

    monkeypatch.setattr(registration_transport, "register_with_mesh",
                        lambda *a, **k: SimpleNamespace(registered=False, status_code=422, reason=TEXT))
    monkeypatch.setenv("MESH_REGISTER_ON_STARTUP", "true")
    monkeypatch.setenv("MESH_REGISTRAR_URL", "http://registrar.test")
    mr.register_presentation_to_mesh(
        name="engine-x", description="d", subject_uri="mesh:OwnershipFact",
        object_uri="mesh:KnowledgeDocument", archetype="KNOWLEDGE_DOCUMENT")


def _a_store_is_silent(monkeypatch) -> None:
    def probe():
        raise OperationalError(TEXT)

    monkeypatch.setattr(mr, "_start_retry", lambda component, attempt: None)
    assert mr.when_stores_answer("engine-x", {"neo4j": probe}, lambda: None) is False


@pytest.mark.parametrize("fails, last_error", [
    (_an_attempt_raises, f"engine-x: an attempt failed (OperationalError sha8={TEXT_SHA8})"),
    (_the_registrar_refuses, None),
    (_a_store_is_silent, "engine-x: no answer from neo4j"),
], ids=["an-attempt-raises", "the-registrar-refuses", "a-store-is-silent"])
def test_no_readiness_text_repeats_the_message(monkeypatch, tmp_path, caplog, fails, last_error):
    fails(monkeypatch)
    recorded = mr.registration_status()["last_error"]
    if last_error is None:  # the text hashed is the helper's sentence around the registrar's words
        assert re.fullmatch(r"engine-x: the registrar did not take it \(status=422 sha8=[0-9a-f]{8}\)", recorded), recorded
    else:
        assert recorded == last_error
    for where, said in _everything_said(monkeypatch, tmp_path, caplog).items():
        _clean(where, said)
        # The control: each of them does say why, so an empty text cannot pass.
        assert "engine-x" in said and recorded in said, (where, said)
    mr._record("engine-x", mr._REG_OK)
    _clean("200 body", _ready(200))


def test_a_reason_that_is_not_on_the_list_is_not_repeated():
    mr._record("engine-x", mr._REG_RETRYING, TEXT)
    assert mr.registration_status()["last_error"] == "engine-x: failed"
    _clean("503 body", _ready(503))


def test_every_record_names_a_reason_from_the_list():
    """Read from the source: the reason is one of the module's own names, never a built string."""
    tree = ast.parse(_HELPER.read_text(encoding="utf-8"))
    listed = {"_NO_ANSWER", "_REFUSED", "_MALFORMED", "_ATTEMPT_FAILED", "_NO_TOKEN", "_NOT_REACHED", "_NOT_TAKEN", "_UNLISTED"}
    assert {getattr(mr, n) for n in listed} == set(mr._REG_REASONS)
    calls = [c for c in ast.walk(tree)
             if isinstance(c, ast.Call) and isinstance(c.func, ast.Name) and c.func.id == "_record"]
    given = [c.args[2] for c in calls if len(c.args) > 2] + [
        k.value for c in calls for k in c.keywords if k.arg == "reason"]
    assert len(calls) >= 7 and len(given) >= 3, (len(calls), len(given))
    # `why` is what `_why_unregistered` returned, and every reason it returns is on the list too.
    assert [ast.unparse(a) for a in given if not (isinstance(a, ast.Name) and a.id in listed | {"why"})] == []
    for status, said, kind in ((422, TEXT, "status=422"), (422, f"mint failed: {TEXT}", "status=422"),
                               (422, 'registrar rejected 422 (Contract D): {"detail":{"status":"rejected"', ""),
                               (422, 'registrar rejected 422 (Contract D): {"detail":[{"type":"missing"', ""),
                               (None, TEXT, ""), (None, "", ""), (503, TEXT, "status=503"),
                               (None, f"mint failed: OSError: {TEXT}", "OSError"),
                               (None, "registrar unreachable: OSError", "OSError"),
                               # The number is the answer's own, and never one read out of the words.
                               (401, "registrar 503 after 1 attempt(s)", "status=401"),
                               (None, "registrar 503 after 1 attempt(s)", "")):
        why, got = mr._why_unregistered(status, said)
        assert why in mr._REG_REASONS and got == kind, (status, said, why, got)


# ── the lines logged while a registration fails ─────────────────────────────────────────────
# The SDK's own transport runs here, over a stand-in for the HTTP client, and so does the retry loop.

def _engine():
    return mr.register_engine_to_mesh(
        name="engine-x", description="d", verb="mesh:probe", input_uri="mesh:A", output_uri="mesh:B",
        endpoint_url="http://engine-x.test", capability="none", capability_reason="a test's verb",
        mint=_token)


def _presentation():
    return mr.register_presentation_to_mesh(
        name="engine-x", description="d", subject_uri="mesh:OwnershipFact",
        object_uri="mesh:KnowledgeDocument", archetype="KNOWLEDGE_DOCUMENT", mint=_token)


_MINT = {"fails": 0}


def _token() -> str:
    if _MINT["fails"]:
        _MINT["fails"] -= 1
        raise OperationalError(TEXT)
    return "a-token"


@pytest.fixture
def startup(monkeypatch, caplog):
    """`startup(register, *answers)` registers through the real transport, runs the real retry loop
    until it lands, and returns every line logged. An answer is an exception to raise or a status
    whose body is TEXT, or a status and its body; after the last one the registrar accepts."""
    import httpx

    def run(register, *answers, mint_fails=0):
        left, retries = list(answers), []
        _MINT["fails"] = mint_fails

        class _Client:
            def __init__(self, **_k):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return None

            def post(self, *_a, **_k):
                answer = left.pop(0) if left else 200
                if isinstance(answer, Exception):
                    raise answer
                status, body = answer if isinstance(answer, tuple) else (answer, TEXT)
                return SimpleNamespace(status_code=status, text=body)

        class _Thread:
            def __init__(self, target, args, **_k):
                self.start = lambda: retries.append((target, args))

        monkeypatch.setattr(httpx, "Client", _Client)
        monkeypatch.setattr(mr, "threading", SimpleNamespace(Thread=_Thread))
        monkeypatch.setattr(mr.time, "sleep", lambda s: None)
        monkeypatch.setenv("MESH_REGISTRAR_SDK_MAX_ATTEMPTS", "2")
        monkeypatch.setenv("MESH_REGISTER_ON_STARTUP", "true")
        monkeypatch.setenv("MESH_REGISTRAR_URL", "http://registrar.test")
        with caplog.at_level(logging.DEBUG):
            result = register()
            recorded = mr.registration_status()["last_error"]
            for target, args in retries:
                assert target is mr._retry_forever
                target(*args)
        lines = [r.getMessage() for r in caplog.records]
        return SimpleNamespace(result=result, recorded=recorded, lines=lines, retried=len(retries))

    return run


@pytest.mark.parametrize("register", [_engine, _presentation], ids=["an-engine", "a-presentation"])
@pytest.mark.parametrize("answers, mint_fails, why, sdk_lines", [
    ([], 3, r"no token from the login service \(OperationalError sha8=[0-9a-f]{8}\)", 3),
    ([OperationalError(TEXT)] * 3, 0, r"the registrar could not be reached \(OperationalError sha8=[0-9a-f]{8}\)", 3),
    ([503] * 3, 0, r"the registrar did not take it \(status=503 sha8=[0-9a-f]{8}\)", 0),
    ([401], 0, r"the registrar did not take it \(status=401 sha8=[0-9a-f]{8}\)", 0),
    ([403], 0, r"the registrar did not take it \(status=403 sha8=[0-9a-f]{8}\)", 0),
    ([422], 0, r"the registrar did not take it \(status=422 sha8=[0-9a-f]{8}\)", 0),
], ids=["no-token", "unreachable", "a-503", "a-401", "a-403", "a-422-of-neither-shape"])
def test_no_line_of_a_failed_registration_repeats_the_message(startup, register, answers, mint_fails, why, sdk_lines):
    said = startup(register, *answers, mint_fails=mint_fails)
    assert said.lines
    for line in said.lines:
        _clean("a startup line", line)
    # The line that reports the failure prints the value `/readyz` gives, and that value says why.
    name = "engine-x" if register is _presentation else re.escape("urn:li:mlModel:(urn:li:dataPlatform:mesh,engine-x,PROD)")
    assert re.fullmatch(f"{name}: {why}", said.recorded), said.recorded
    outcome = [line for line in said.lines if "UNREGISTERED" in line or "NOT registered" in line]
    assert len(outcome) == 1 and said.recorded in outcome[0], said.lines
    # The SDK's line for each attempt is still there, with the type and the hash of the exception itself.
    attempts = [line for line in said.lines if "(attempt " in line and "OperationalError" in line]
    assert len(attempts) == sdk_lines and all(line.endswith(f"OperationalError sha8={TEXT_SHA8}") for line in attempts), said.lines
    # The retries are what they were: a presentation refused for good is not retried, all else is.
    assert said.retried == (0 if (register is _presentation and answers == [422]) else 1)
    assert any("RECOVERED" in line for line in said.lines) is bool(said.retried)
    if register is _engine:
        _clean("the returned reason", said.result.reason)
        assert said.result.succeeded is False and said.result.reason == said.recorded


class _Manifest(BaseModel):
    verb_iri: int


def _a_malformed_answer() -> str:
    """The body FastAPI, the registrar's own framework, sends for a field it does not take. The field
    holds TEXT, so the body repeats it."""
    app = FastAPI()

    @app.post("/register")
    def register(manifest: _Manifest):
        return {}

    answer = TestClient(app).post("/register", json={"verb_iri": TEXT})
    assert answer.status_code == 422 and json.dumps(TEXT)[1:-1] in answer.text
    return answer.text


@pytest.mark.parametrize("register", [_engine, _presentation], ids=["an-engine", "a-presentation"])
def test_a_malformed_registration_and_a_refusal_do_not_share_a_reason(startup, register):
    refusal = json.dumps({"detail": {"status": "rejected", "missing": [TEXT]}}, separators=(",", ":"))
    said = {}
    for case, body in (("malformed", _a_malformed_answer()), ("refused", refusal)):
        ran = startup(register, (422, body))
        for line in ran.lines:
            _clean("a startup line", line)
        outcome = [x for x in ran.lines if "UNREGISTERED" in x or "NOT registered" in x]
        assert len(outcome) >= 1 and ran.recorded in outcome[-1], ran.lines
        said[case] = ran.recorded
    assert mr._MALFORMED in said["malformed"] and mr._REFUSED not in said["malformed"]
    assert mr._REFUSED in said["refused"] and mr._MALFORMED not in said["refused"]
    assert "may be older than this engine" in said["malformed"], "the hint an operator needs"


def test_a_text_that_is_not_valid_utf8_is_still_marked():
    """Raising here would end the retry thread: the mark is made in the retry loop's own `except` arm."""
    assert mr.failure_mark(ValueError(f"{TEXT} \ud800")).startswith("ValueError sha8=")


@pytest.mark.parametrize("answer, repair", [
    (422, "gateway-rejected-REFUSED. REPAIR: fix the registration."),
    ((422, f"output_uri required {TEXT}"), "gateway-rejected-STALE-IMAGE. REPAIR: ship the registrar image."),
    (503, "gateway-unreachable. REPAIR: network or mint."),
], ids=["refused", "stale-image", "unreachable"])
def test_a_presentations_line_names_the_repair(startup, answer, repair):
    answers = [answer] * (2 if answer == 503 else 1)
    line = next(x for x in startup(_presentation, *answers).lines if "NOT registered" in x)
    assert repair in line, line
    _clean("a startup line", line)


def test_a_presentation_whose_transport_raises_is_named_by_type(startup, monkeypatch):
    """The transport reports its failures and does not raise them. If it does, our helper puts the
    exception's own text behind its type, and only the type is read back."""
    from iagent_mesh import registration_transport

    real, turns = registration_transport.register_with_mesh, iter([ValueError(TEXT)])

    def raises_once(*a, **k):
        for error in turns:
            raise error
        return real(*a, **k)

    monkeypatch.setattr(registration_transport, "register_with_mesh", raises_once)
    said = startup(_presentation)
    for line in said.lines:
        _clean("a startup line", line)
    assert re.fullmatch(r"engine-x: the registrar could not be reached \(ValueError sha8=[0-9a-f]{8}\)",
                        said.recorded), said.recorded
    assert any(said.recorded in x for x in said.lines) and any("RECOVERED" in x for x in said.lines)


def test_a_termination_message_that_cannot_be_written_is_logged_without_the_error(monkeypatch, caplog, tmp_path):
    mr._record("engine-x", mr._REG_RETRYING, mr._NO_ANSWER)
    monkeypatch.setattr(mr, "_STARTED_AT", mr.time.monotonic() - 901.0)

    def refuse(*_a, **_k):
        raise OperationalError(TEXT)

    monkeypatch.setattr(mr, "open", refuse, raising=False)
    with caplog.at_level(logging.ERROR, logger=mr.logger.name):
        assert mr.check_registration_deadline(exit_fn=lambda code: None, termination_log=str(tmp_path / "t"))
    line = next(r.getMessage() for r in caplog.records if "could not write" in r.getMessage())
    _clean("the line", line)
    assert line.endswith(f"(OperationalError sha8={TEXT_SHA8})"), line


def test_every_engine_answers_readyz_through_the_helper():
    """A `/readyz` of an engine's own is outside this file. Engine LG has one, and is held below."""
    own = {p.relative_to(_REPO).as_posix() for p in (_REPO / "agent_fleet").rglob("*.py")
           if ".venv" not in p.parts and re.search(r"""\.get\(\s*["']/readyz["']""", p.read_text(encoding="utf-8"))}
    assert own == {"agent_fleet/utils/mesh_registration.py", "agent_fleet/graph_host/main.py"}


# ── engine LG's checkpointer ────────────────────────────────────────────────────────────────

@pytest.fixture
def host(monkeypatch):
    from agent_fleet.graph_host import main as h

    class _Saver:
        @classmethod
        def from_conn_string(cls, dsn):
            raise OperationalError(TEXT)

    # The engine's own dependency, which the repo's environment does not have to hold.
    for name in ("langgraph", "langgraph.checkpoint", "langgraph.checkpoint.postgres",
                 "langgraph.checkpoint.postgres.aio"):
        monkeypatch.setitem(sys.modules, name, types.ModuleType(name))
    sys.modules["langgraph.checkpoint.postgres.aio"].AsyncPostgresSaver = _Saver
    monkeypatch.setattr(h._scrub, "scrubbing_saver_class", lambda base: base)
    monkeypatch.setattr(h, "_SAVER", None)
    monkeypatch.setattr(h, "_SAVER_STATUS", dict(h._SAVER_STATUS))
    monkeypatch.setattr(h, "_LOADED", {"fin_brief": (SimpleNamespace(checkpointer=True), None)})
    monkeypatch.setattr(h, "registration_readiness", lambda: (True, {"status": "registered"}))
    monkeypatch.setenv(h._CHECKPOINT_DSN_ENV, "postgresql://seal")
    asyncio.run(h._open_saver(SimpleNamespace(enter_async_context=None)))  # the open raises first
    return h


@pytest.mark.parametrize("path, status", [("/ready", 503), ("/readyz", 503), ("/health", 200)])
def test_engine_lgs_checkpointer_failure_is_named_without_its_message(host, path, status):
    r = TestClient(host.app).get(path)  # no `with`: the lifespan stays off
    assert r.status_code == status, r.text
    _clean(path, r.text)
    assert f"OperationalError sha8={TEXT_SHA8}" in r.text, r.text
    assert host._CHECKPOINT_DSN_ENV in r.text, r.text
