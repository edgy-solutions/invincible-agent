"""Readiness waits for registration, with a deadline and a loud failure (0.4.102).

The 14 Dec roll of 0.4.100: the login service was slow, engines P, cost and O registered nothing,
kept retrying quietly and sat Ready and unroutable until a hook restarted them 12 minutes later.
The architect's condition for making readiness wait: a time limit and a loud failure. A pod must
end up clearly failed, reason in its log and termination message, not waiting forever.
"""
from __future__ import annotations

import logging
import re
import shutil
import threading
import time
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import agent_fleet.utils.mesh_registration as mr

_REPO = Path(__file__).resolve().parents[2]
_DL = 900.0
#: Why a registration failed, and what of it may be said: test_the_readiness_reply_holds_no_exception_text.py.
_WHY = RuntimeError("mint refused")
_SAID = "an attempt failed (RuntimeError sha8="


class _Exit:
    def __init__(self):
        self.calls = []

    def __call__(self, code):
        self.calls.append(code)


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(mr, "_REG_STATE", {"status": mr._REG_PENDING, "components": {}, "last_error": None})
    monkeypatch.setattr(mr, "_STARTED_AT", 1000.0)
    monkeypatch.setattr(mr, "_DEADLINE_S", _DL)
    monkeypatch.setattr(mr, "_DEADLINE_EXITED", False)
    monkeypatch.setattr(mr, "_WATCHDOG_STARTED", False)
    monkeypatch.delenv("MESH_REGISTER_DEADLINE_S", raising=False)
    yield


def _at(offset: float) -> float:
    return 1000.0 + offset


def test_nothing_to_register_is_ready_and_never_exits(tmp_path):
    ex = _Exit()
    ok, _ = mr.registration_readiness(_at(_DL + 100))
    assert ok
    assert mr.check_registration_deadline(_at(_DL + 100), exit_fn=ex, termination_log=str(tmp_path / "t")) is False
    assert ex.calls == []
    app = FastAPI()
    mr.mount_readiness(app)
    assert TestClient(app).get("/readyz").status_code == 200


def test_registered_before_the_deadline_never_exits(tmp_path):
    ex = _Exit()
    mr._record("engine-x", mr._REG_RETRYING, mr._ATTEMPT_FAILED)
    mr._record("engine-x", mr._REG_OK)
    assert mr.registration_readiness(_at(1))[0] is True
    assert mr.check_registration_deadline(_at(_DL + 50), exit_fn=ex, termination_log=str(tmp_path / "t")) is False
    assert ex.calls == []


def test_retrying_just_before_the_deadline_is_not_ready_and_does_not_exit(tmp_path):
    ex = _Exit()
    mr._record("engine-x", mr._REG_RETRYING, mr._ATTEMPT_FAILED, cause=_WHY)
    now = _at(_DL - 0.001)
    ok, detail = mr.registration_readiness(now)
    assert ok is False
    assert detail["components"]["engine-x"] == "retrying"
    assert detail["status"] == "retrying" and detail["deadline_s"] == _DL and "elapsed_s" in detail
    assert mr.check_registration_deadline(now, exit_fn=ex, termination_log=str(tmp_path / "t")) is False
    assert ex.calls == []


def test_at_exactly_the_deadline_it_fails_loudly_once(tmp_path, caplog):
    ex = _Exit()
    log = tmp_path / "termination-log"
    mr._record("engine-x", mr._REG_RETRYING, mr._ATTEMPT_FAILED, cause=_WHY)
    assert mr.registration_status()["status"] != "failed"  # control: not failed before the deadline
    with caplog.at_level(logging.ERROR, logger="mesh_registration"):
        assert mr.check_registration_deadline(_at(_DL), exit_fn=ex, termination_log=str(log)) is True
    assert ex.calls == [1]
    # The shared status itself reads failed, not only the readiness view laid over it
    # (registration_readiness reports "failed" past the deadline whatever the status says).
    assert mr.registration_status()["status"] == "failed"
    errs = [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]
    assert any("engine-x" in m and _SAID in m for m in errs), errs
    text = log.read_text(encoding="utf-8")
    assert "engine-x=retrying" in text and _SAID in text and "900" in text
    ok, detail = mr.registration_readiness(_at(_DL))
    assert ok is False and detail["status"] == "failed"
    assert detail["reason"] == text
    assert detail["components"]["engine-x"] == "retrying"  # component detail not lost
    assert mr.check_registration_deadline(_at(_DL + 5), exit_fn=ex, termination_log=str(log)) is True
    assert ex.calls == [1]  # not twice


def test_a_termination_log_write_failure_is_logged_not_raised(tmp_path, caplog):
    ex = _Exit()
    mr._record("engine-x", mr._REG_RETRYING, mr._ATTEMPT_FAILED, cause=_WHY)
    with caplog.at_level(logging.ERROR, logger="mesh_registration"):
        assert mr.check_registration_deadline(
            _at(_DL), exit_fn=ex, termination_log=str(tmp_path / "no" / "such" / "dir" / "t")) is True
    assert ex.calls == [1]


def test_a_permanent_refusal_does_not_wait_forever_either(tmp_path, caplog):
    ex = _Exit()
    mr._record("engine-y", mr._REG_FAILED, mr._REFUSED, cause="manifest refused")
    mr._record("engine-z", mr._REG_OK)
    assert mr.registration_readiness(_at(10))[0] is False
    with caplog.at_level(logging.ERROR, logger="mesh_registration"):
        assert mr.check_registration_deadline(_at(_DL + 1), exit_fn=ex, termination_log=str(tmp_path / "t")) is True
    assert ex.calls == [1]
    msg = " ".join(r.getMessage() for r in caplog.records)
    assert "engine-y=failed" in msg and "the registrar refused it" in msg and "engine-z" not in msg


def test_the_route_503_while_retrying_503_after_deadline_200_once_registered():
    clock = {"t": _at(1)}
    real = mr._deadline_passed
    mr._deadline_passed = lambda now: real(clock["t"] if now is None else now)
    try:
        ex = _Exit()
        app = FastAPI()
        mr.mount_readiness(app)
        mr.mount_readiness(app)  # idempotent
        assert len([r for r in app.routes if getattr(r, "path", "") == "/readyz"]) == 1
        c = TestClient(app)
        mr._record("engine-x", mr._REG_RETRYING, mr._ATTEMPT_FAILED, cause=_WHY)
        r = c.get("/readyz")
        assert r.status_code == 503 and r.json()["detail"]["components"]["engine-x"] == "retrying"
        clock["t"] = _at(_DL + 1)
        r = c.get("/readyz")
        assert r.status_code == 503 and r.json()["detail"]["status"] == "failed"
        assert _SAID in r.json()["detail"]["reason"]
        mr._record("engine-x", mr._REG_OK)
        assert c.get("/readyz").status_code == 200
        assert ex.calls == []
    finally:
        mr._deadline_passed = real


def test_the_watchdog_thread_fires_on_its_own(tmp_path, monkeypatch):
    monkeypatch.setenv("MESH_REGISTER_TERMINATION_LOG", str(tmp_path / "t"))
    mr._record("engine-x", mr._REG_RETRYING, mr._ATTEMPT_FAILED, cause=_WHY)
    fired = threading.Event()
    calls = []

    def fake(code):
        calls.append(code)
        fired.set()

    mr.start_registration_watchdog(poll_s=0.01, exit_fn=fake, clock=lambda: _at(_DL + 1))
    mr.start_registration_watchdog(poll_s=0.01, exit_fn=fake, clock=lambda: _at(_DL + 1))  # idempotent
    assert fired.wait(1.0), "the watchdog never fired"
    time.sleep(0.05)
    assert calls == [1]


def test_a_watchdog_started_before_registration_begins_still_fires(tmp_path, monkeypatch):
    """Engines start the watchdog at startup, before their first register call records anything.
    Empty components read as ready, so a watchdog that stopped on "ready" alone would quit at once
    and never enforce the deadline on a registration that starts and then hangs."""
    monkeypatch.setenv("MESH_REGISTER_TERMINATION_LOG", str(tmp_path / "t"))
    now = [_at(1.0)]
    fired = threading.Event()
    calls = []

    def fake(code):
        calls.append(code)
        fired.set()

    assert mr.registration_is_ready() is True  # the state the watchdog starts in: nothing recorded
    mr.start_registration_watchdog(poll_s=0.01, exit_fn=fake, clock=lambda: now[0])
    time.sleep(0.1)  # several polls with nothing recorded, before the deadline
    assert calls == []
    mr._record("engine-x", mr._REG_RETRYING, mr._ATTEMPT_FAILED, cause=_WHY)
    now[0] = _at(_DL + 1)
    assert fired.wait(1.0), "the watchdog quit before registration began and never fired"
    assert calls == [1]


def test_readyz_is_exempt_from_transport_auth_in_the_installed_sdk():
    from iagent_mesh import transport_auth
    assert "/readyz" in transport_auth.DEFAULT_EXEMPT_PATHS, (
        "the kubelet's readiness path would be 401'd under REQUIRE_TRANSPORT_AUTH")
    app = FastAPI()
    mr.mount_readiness(app)
    paths = {r.path for r in app.routes if hasattr(r, "path")}
    assert "/readyz" in paths and "/ready" not in paths


# ── census ──────────────────────────────────────────────────────────────────────────────────
_REG_CALLS = re.compile(r"\b(register_engine_to_mesh|register_presentation_to_mesh|when_stores_answer)\b")


def _registering_mains() -> list[Path]:
    out = []
    for p in sorted((_REPO / "agent_fleet").glob("*/main.py")):
        if p.parent.name == "mesh_registrar":
            continue
        t = p.read_text(encoding="utf-8")
        if _REG_CALLS.search(t):
            out.append(p)
    return out


def test_census_finds_the_registering_engines():
    assert len(_registering_mains()) >= 12


def test_every_registering_engine_mounts_readiness():
    missing = []
    for p in _registering_mains():
        t = p.read_text(encoding="utf-8")
        needle = "registration_readiness(" if p.parent.name == "graph_host" else "mount_readiness"
        if needle not in t or (p.parent.name != "graph_host" and not re.search(r"\b_?mount_readiness\(\s*(?:app=)?app\s*\)", t)):
            missing.append(p.parent.name)
        if p.parent.name == "graph_host" and "start_registration_watchdog_if_configured()" not in t:
            missing.append("graph_host:watchdog")
    assert not missing, missing


# ── chart ───────────────────────────────────────────────────────────────────────────────────
_NOT_REGISTERING = {"engine-c", "central-gateway"}  # engine B is retired: not named here (removal list)


def _helm_seconds(text: str) -> float:
    total = 0.0
    for n, u in re.findall(r"(\d+(?:\.\d+)?)([hms])", text):
        total += float(n) * {"h": 3600, "m": 60, "s": 1}[u]
    return total


@pytest.mark.skipif(shutil.which("helm") is None, reason="helm not installed")
def test_chart_probes_deadline_and_helm_timeout():
    from tests.test_oidc_broker_chart import _BROKER_OFF, _SANDBOX, _docs, _render
    docs = _docs(_render(*_SANDBOX, *_BROKER_OFF,
                         "--set-json", "graphHost.enabled=true",
                         "--set-json", "engineC.enabled=true"))  # a /health engine; off in sandbox
    script = (_REPO / "scripts" / "upgrade-sandbox.sh").read_text(encoding="utf-8")
    m = re.search(r'^HELM_TIMEOUT="\$\{HELM_TIMEOUT:-([0-9hms]+)\}"', script, re.M)
    assert m, "HELM_TIMEOUT default not found in the upgrade script"
    helm_s = _helm_seconds(m.group(1))
    deps = [d for d in docs if d["kind"] == "Deployment"]
    seen = []
    for d in deps:
        c = d["spec"]["template"]["spec"]["containers"][0]
        comp = c["name"]
        if "startupProbe" not in c and "readinessProbe" not in c:
            continue
        env = {e["name"]: e.get("value") for e in c.get("env", [])}
        if "MESH_REGISTER_DEADLINE_S" not in env:
            continue  # not an engine of engines.yaml
        seen.append(comp)
        want = "/health" if comp in _NOT_REGISTERING else "/readyz"
        assert c["readinessProbe"]["httpGet"]["path"] == want, comp
        sp = c["startupProbe"]
        assert sp["periodSeconds"] * sp["failureThreshold"] >= 600, comp
        assert c["terminationMessagePolicy"] == "FallbackToLogsOnError", comp
        assert float(env["MESH_REGISTER_DEADLINE_S"]) < helm_s, (comp, env["MESH_REGISTER_DEADLINE_S"], helm_s)
    assert len(seen) >= 12, seen
    assert "engine-lg" in seen  # graph_host takes /readyz, not /health
    assert "engine-fin" in seen and "engine-c" in seen  # a registering engine and one on /health


def test_the_watchdog_starts_only_where_the_deployment_sets_the_deadline(monkeypatch):
    """The exit is `os._exit`, so an import outside a deployment (a test process, a local
    uvicorn) must start no watchdog: one left behind by a test would kill the pytest run once it
    outlived the deadline. The chart sets MESH_REGISTER_DEADLINE_S on every engine."""
    started = []
    monkeypatch.setattr(mr, "start_registration_watchdog", lambda **kw: started.append(kw))
    mr.mount_readiness(FastAPI())
    assert started == []
    assert mr.start_registration_watchdog_if_configured() is False
    monkeypatch.setenv("MESH_REGISTER_DEADLINE_S", "900")
    mr.mount_readiness(FastAPI())
    assert started == [{}]
    assert mr.start_registration_watchdog_if_configured() is True


# ── the /readyz rows of the gating manifest ─────────────────────────────────────────────────
# The services that serve /readyz, NAMED HERE and not derived from the route scanner. A scanner
# gone blind to one mount shrinks its own expectation with it, and a row-per-found-service check
# then passes on a shrunken set. So the set is anchored three ways: this literal, a plain-text
# census of the sources, and the scanner, and all three must agree with the manifest.
_READYZ_SERVICES = frozenset({
    "ontology_service", "datahub_wrapper", "neo4j_expert", "weaviate_expert",
    "restate_analyst", "data_analyst", "planning_agent", "cost_agent", "finance_agent",
    "docs_agent", "safety_agent", "presentation_agent", "graph_host",
})
_READYZ_ROW = ("GET", "none", "none", "releasable_by_design", ["kubelet"])


def test_readyz_is_served_and_declared_alike_by_the_same_thirteen():
    from tests.test_endpoint_gating_manifest import SERVICE_FILES, _extract_routes, _load_manifest
    # 1. the source text, read without the scanner
    census = set()
    for p in sorted((_REPO / "agent_fleet").glob("*/main.py")):
        t = p.read_text(encoding="utf-8")
        if re.search(r"\b_?mount_readiness\(", t) or '@app.get("/readyz")' in t:
            census.add(p.parent.name)
    assert census == _READYZ_SERVICES, ("source census", sorted(census ^ _READYZ_SERVICES))
    # 2. the scanner the manifest check relies on
    scanned = {s for s, rel in SERVICE_FILES.items()
               if ("GET", "/readyz") in _extract_routes(_REPO / rel)}
    assert scanned == _READYZ_SERVICES, ("scanner", sorted(scanned ^ _READYZ_SERVICES))
    # 3. the manifest: one row per service, every one the same unauthenticated kubelet probe
    services = _load_manifest().get("services") or {}
    rows = {s: [r for r in ((v or {}).get("routes") or []) if r.get("path") == "/readyz"]
            for s, v in services.items()}
    declared = {s for s, rs in rows.items() if rs}
    assert declared == _READYZ_SERVICES, ("manifest", sorted(declared ^ _READYZ_SERVICES))
    for s in sorted(declared):
        assert len(rows[s]) == 1, (s, len(rows[s]))
        r = rows[s][0]
        got = (str(r.get("method", "")).upper(), r.get("identity"), r.get("gate"),
               r.get("class"), r.get("consumers"))
        assert got == _READYZ_ROW, (s, got)
        assert str(r.get("justification") or "").strip(), s


# ── graph_host's own readiness handler ──────────────────────────────────────────────────────
# The twelve engines take /readyz from mount_readiness (covered above). graph_host declares its
# own handler, which also checks the checkpointer, so ITS registration branch needs its own test:
# a handler that answered 200 while retrying would put an unregistered host in the Service.
def test_graph_host_ready_and_readyz_503_until_registered_and_failed_past_the_deadline(monkeypatch):
    pytest.importorskip("langgraph")
    from agent_fleet.graph_host import main as h

    # Each path binds to the handler named for it; both are driven over HTTP below, so a fault in
    # either handler (or the body they share) is caught.
    eps = {getattr(r, "path", ""): getattr(r, "endpoint", None) for r in h.app.routes}
    assert eps.get("/ready") is h.ready and eps.get("/readyz") is h.readyz, eps
    # Drive the namespace graph_host's functions actually close over (flat or packaged layout).
    # NOT sys.modules by name: other routing tests evict `utils.*` from sys.modules, and the
    # module graph_host imported stays alive (and in use) under no name at all.
    g = h.registration_readiness.__globals__
    monkeypatch.setitem(g, "_REG_STATE", {"status": g["_REG_PENDING"], "components": {}, "last_error": None})
    monkeypatch.setitem(g, "_STARTED_AT", 1000.0)
    monkeypatch.setitem(g, "_DEADLINE_S", _DL)
    clock = {"t": _at(1)}
    real = g["_deadline_passed"]
    monkeypatch.setitem(g, "_deadline_passed", lambda now: real(clock["t"] if now is None else now))
    monkeypatch.setattr(h, "checkpointer_readiness", lambda: (True, {"checkpointing": "memory"}))
    c = TestClient(h.app)  # no `with`: the host's lifespan (graph loading, registration) stays off

    g["_record"]("engine-lg", g["_REG_RETRYING"], g["_ATTEMPT_FAILED"], cause=_WHY)
    for path in ("/ready", "/readyz"):
        r = c.get(path)
        assert r.status_code == 503 and r.json()["detail"]["components"]["engine-lg"] == "retrying", (path, r.status_code, r.text)
    clock["t"] = _at(_DL + 1)
    for path in ("/ready", "/readyz"):
        r = c.get(path)
        d = r.json().get("detail") or {}
        assert r.status_code == 503 and d.get("status") == "failed" and _SAID in d.get("reason", ""), (path, r.status_code, r.text)
    g["_record"]("engine-lg", g["_REG_OK"])
    for path in ("/ready", "/readyz"):
        r = c.get(path)
        assert r.status_code == 200 and r.json()["components"]["engine-lg"] == g["_REG_OK"], (path, r.status_code, r.text)
    # Registered but the checkpointer is not ready: still 503, and the reason says which half.
    monkeypatch.setattr(h, "checkpointer_readiness", lambda: (False, {"reason": "GRAPH_CHECKPOINT_DSN unset"}))
    for path in ("/ready", "/readyz"):
        r = c.get(path)
        d = r.json().get("detail") or {}
        assert r.status_code == 503 and d.get("status") == "checkpointer-not-ready", (path, r.status_code, r.text)
        assert d.get("reason") == "GRAPH_CHECKPOINT_DSN unset", (path, d)
