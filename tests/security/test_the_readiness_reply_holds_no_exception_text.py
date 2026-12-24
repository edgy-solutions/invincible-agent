"""`/readyz` answers without a credential, so it says why an engine is not ready without repeating an
exception's message.

Ruled by saf on 2026-12-24, for every engine that mounts it: `last_error` records the component, a
reason from a closed list, the exception's type and the sha8 of its text, and never the text. The same
holds for the 503 body, the line the deadline logs and the termination message, which are all built
from it. Engine LG adds its checkpointer to that body and to `/health`, so it is held here too.

Each failure below names a host and an account. The names of silent stores stay: they are written in
our own source.

Run: uv run --frozen --extra agent-fleet python -m pytest tests/security/test_the_readiness_reply_holds_no_exception_text.py -q
"""
from __future__ import annotations

import ast
import asyncio
import logging
import re
import sys
import types
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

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
        assert re.fullmatch(r"engine-x: the registrar refused it \(sha8=[0-9a-f]{8}\)", recorded), recorded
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
    listed = {n for n in ("_NO_ANSWER", "_REFUSED", "_ATTEMPT_FAILED", "_UNLISTED")}
    assert {getattr(mr, n) for n in listed} == set(mr._REG_REASONS)
    calls = [c for c in ast.walk(tree)
             if isinstance(c, ast.Call) and isinstance(c.func, ast.Name) and c.func.id == "_record"]
    given = [c.args[2] for c in calls if len(c.args) > 2] + [
        k.value for c in calls for k in c.keywords if k.arg == "reason"]
    assert len(calls) >= 7 and len(given) >= 3, (len(calls), len(given))
    assert [ast.unparse(a) for a in given if not (isinstance(a, ast.Name) and a.id in listed)] == []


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
