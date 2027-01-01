"""When the graph does not take a frontend's capability, the BFF's log line names the reason class, the
exception's type and a sha8, never the registrar's or the transport's own text (saf's ruling of
2026-12-24). The route, the emitter and the SDK's transport are the real ones; the HTTP client is not.

Run: uv run --frozen --extra agent-fleet python -m pytest tests/security/test_a_menu_the_graph_did_not_take_is_logged_without_its_text.py -q
"""
from __future__ import annotations

import json
import logging
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from agent_fleet.utils import mesh_registration as mr
from agent_fleet.utils.failure_text import sha8
from src.iagent import gateway

TEXT = "cannot reach db-7.plant.internal as svc_probe"
SUBJECT = "mesh:Subject0"
EVENT = "frontend_capabilities_graph_registration_failed"


@pytest.fixture
def register(monkeypatch, caplog):
    """`register(answer)` posts a menu of one to the real route. `answer` is what the registrar's POST
    does: an exception to raise, or a status and a body. Returns the events logged."""
    def run(answer):
        class _Client:
            def __init__(self, **_k):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *_a):
                return None

            def post(self, *_a, **_k):
                if isinstance(answer, Exception):
                    raise answer
                return SimpleNamespace(status_code=answer[0], text=answer[1])

        user = SimpleNamespace(authz_id="ana@x", id="ana@x", sub="ana@x", email="ana@x", persona=None,
                               entitled_domains=[], is_authenticated=True)
        monkeypatch.setitem(gateway.app.dependency_overrides, gateway.get_current_user, lambda: user)
        monkeypatch.setenv("MESH_REGISTRAR_URL", "http://registrar.test")
        client = TestClient(gateway.app)  # built first: it is an httpx client itself
        monkeypatch.setattr(httpx, "Client", _Client)
        with caplog.at_level(logging.INFO, logger="iagent.registry.frontend_capabilities"):
            reply = client.post("/register_frontend_capabilities", json={
                "frontend_id": "ui-test", "frontend_version": "t", "capabilities": [
                    {"archetype": "KNOWLEDGE_DOCUMENT", "subject_uri": SUBJECT,
                     "object_uri": "mesh:KnowledgeDocument"}]})
        assert reply.status_code == 200, reply.text
        assert TEXT not in reply.text
        return [json.loads(r.getMessage()) for r in caplog.records if r.getMessage().startswith("{")]

    monkeypatch.setenv("MESH_REGISTRAR_SDK_MAX_ATTEMPTS", "1")
    return run


def _failure(events: list[dict]) -> dict:
    line = next(e for e in events if e["event"] == EVENT)
    assert "plant.internal" not in json.dumps(events) and "svc_probe" not in json.dumps(events)
    assert line["failed_count"] == 1
    [failure] = line["failures"]
    assert set(failure) == {"subject_uri", "reason_class", "detail"} and failure["subject_uri"] == SUBJECT
    return failure


def _whole(status, reason: str) -> str:
    return mr._classify_gateway_refusal(status, reason)[1]


@pytest.mark.parametrize("body, reason_class", [
    (json.dumps({"detail": {"status": "rejected", "missing": [TEXT]}}), "gateway-rejected-REFUSED"),
    (f"ConnectError: {TEXT}", "gateway-rejected-REFUSED"),
    # Words that look like a failed call are still the registrar's: no type is read out of them.
    (f"Detail: registrar unreachable: svc_probe: {TEXT}", "gateway-rejected-REFUSED"),
    (f"output_uri required {TEXT}", "gateway-rejected-STALE-IMAGE"),
])
def test_a_refusal_keeps_its_class_and_no_word_of_the_registrars(register, body, reason_class):
    whole = _whole(422, f"registrar rejected 422 (Contract D): {body[:200]}")
    assert TEXT in whole, "the text did reach the emitter"
    assert _failure(register((422, body))) == {
        "subject_uri": SUBJECT, "reason_class": reason_class, "detail": f"sha8={sha8(whole)}"}


def test_a_registrar_that_cannot_be_reached_is_named_by_type(register):
    whole = _whole(None, "registrar unreachable: ConnectError")
    assert _failure(register(httpx.ConnectError(TEXT))) == {
        "subject_uri": SUBJECT, "reason_class": "gateway-unreachable",
        "detail": f"type=ConnectError sha8={sha8(whole)}"}


def test_a_call_that_raises_is_named_by_type(register, monkeypatch):
    monkeypatch.setenv("MESH_REGISTRAR_SDK_MAX_ATTEMPTS", TEXT)  # the transport itself raises on it
    whole = _whole(None, f"registrar unreachable: ValueError: invalid literal for int() with base 10: {TEXT!r}")
    assert _failure(register((200, ""))) == {
        "subject_uri": SUBJECT, "reason_class": "gateway-unreachable",
        "detail": f"type=ValueError sha8={sha8(whole)}"}


def test_another_status_has_no_type(register):
    whole = _whole(503, "registrar 503 after 1 attempt(s)")
    assert _failure(register((503, TEXT))) == {
        "subject_uri": SUBJECT, "reason_class": "gateway-unreachable", "detail": f"sha8={sha8(whole)}"}


@pytest.mark.parametrize("detail", [f"svc_probe: {TEXT}", f"ValueError: {TEXT}", "svc_probe"])
def test_a_detail_without_the_prefix_has_no_type(detail):
    assert gateway._registration_failure("gateway-unreachable", detail) == {
        "reason_class": "gateway-unreachable", "detail": f"sha8={sha8(detail)}"}


def test_the_control_a_menu_that_lands_logs_no_failure(register):
    events = register((200, ""))
    assert EVENT not in [e["event"] for e in events]
    assert next(e for e in events if e["event"] == "frontend_capabilities_registered")["graph_registered_count"] == 1
