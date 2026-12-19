"""engine-docs reads pages AS THE PERSON: the bearer goes to engine O, byte for byte, or nowhere.

  1. RELAY     the outbound Authorization equals the inbound one (equality, not a prefix).
  2. NO SESSION no / empty / "Bearer " header: NO call, and explain answers 401 (not an abstain).
  3. EXPIRED   a 401 from engine O is a 401 here, never an abstain or an empty page list.
  4. SCOPE     the bearer goes only to ONTOLOGY_SERVICE_URL and only on /page_for_subject.
  5. SILENCE   a distinctive exception message is absent from the detail and from the log; the
               bearer is in no log record.
  6. THE APP   through engine-docs' own app: the received header reaches engine O byte-equal,
               and no header is the 401 refusal with no call (the capture dependency is live).
"""
from __future__ import annotations

import logging
import pathlib
import sys

import httpx
import pytest
from fastapi import HTTPException

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from agent_fleet.docs_agent import main as m  # noqa: E402
from agent_fleet.docs_agent import ontology_reader as orr  # noqa: E402

URL = "http://engine-o.test:8084"
AUTH = "Bearer eyJ-distinctive-token.part2.part3"
SUBJECT = "http://invincible-agent/mesh#seedCanvas"
OK_BODY = {"pages": []}


class _Post:
    def __init__(self, status=200, body=None, raises=None):
        self.calls, self.status, self.body, self.raises = [], status, body if body is not None else OK_BODY, raises

    def __call__(self, url, json=None, timeout=None, headers=None, **_kw):
        self.calls.append((url, dict(headers or {})))
        if self.raises:
            raise self.raises
        return httpx.Response(self.status, json=self.body, request=httpx.Request("POST", url))


@pytest.fixture
def world(monkeypatch):
    monkeypatch.setenv("ONTOLOGY_SERVICE_URL", URL)

    def _go(header, **kw):
        post = _Post(**kw)
        monkeypatch.setattr(httpx, "post", post)
        tok = orr._INBOUND_AUTHORIZATION.set(header)
        return post, tok
    return _go


def _reader():
    return orr.OntologyDocPageReader(base_url=URL)


def test_1_the_outbound_authorization_equals_the_inbound(world):
    post, tok = world(AUTH)
    try:
        _reader().page_for_subject(SUBJECT)
    finally:
        orr._INBOUND_AUTHORIZATION.reset(tok)
    assert [c[0] for c in post.calls] == [f"{URL}/page_for_subject"]
    assert post.calls[0][1]["Authorization"] == AUTH


@pytest.mark.parametrize("header", ["", "Bearer ", "Bearer    "])
def test_2_no_session_means_no_call_and_a_401(world, header, monkeypatch):
    post, tok = world(header)
    try:
        with pytest.raises(orr.ReaderSessionRefused):
            _reader().page_for_subject(SUBJECT)
        monkeypatch.setattr(m, "READER", _reader())
        monkeypatch.setattr(m, "STORE", object())
        with pytest.raises(HTTPException) as ei:
            m.explain_endpoint(m.ExplainRequest(params={"subject": SUBJECT}), caller=None)
    finally:
        orr._INBOUND_AUTHORIZATION.reset(tok)
    assert post.calls == []
    assert ei.value.status_code == 401 and ei.value.detail["error"] == "session_unavailable"


def test_3_an_expired_session_at_engine_o_is_a_401_not_an_abstain(world, monkeypatch):
    post, tok = world(AUTH, status=401, body={"error": "x"})
    try:
        monkeypatch.setattr(m, "READER", _reader())
        monkeypatch.setattr(m, "STORE", object())
        with pytest.raises(HTTPException) as ei:
            m.explain_endpoint(m.ExplainRequest(params={"subject": SUBJECT}), caller=None)
    finally:
        orr._INBOUND_AUTHORIZATION.reset(tok)
    assert ei.value.status_code == 401 and "expired" in ei.value.detail["message"]
    assert len(post.calls) == 1


def test_3_control_a_200_is_not_refused(world):
    _post, tok = world(AUTH)
    try:
        assert _reader().page_for_subject(SUBJECT) == []
    finally:
        orr._INBOUND_AUTHORIZATION.reset(tok)


def test_4_the_bearer_goes_nowhere_else(world, monkeypatch):
    post, tok = world(AUTH)
    try:
        orr.OntologyDocPageReader(base_url="http://other.test:1")._post("/page_for_subject", {})
        _reader()._post("/instances_by_property", {})
    finally:
        orr._INBOUND_AUTHORIZATION.reset(tok)
    assert len(post.calls) == 2 and all(h == {} for _u, h in post.calls)


def test_5_the_failure_names_the_class_only_and_logs_no_secret(world, caplog, monkeypatch):
    secret = "distinctive-upstream-text-9f3a"
    post, tok = world(AUTH, raises=RuntimeError(f"{secret} {AUTH}"))
    caplog.set_level(logging.DEBUG)
    try:
        monkeypatch.setattr(m, "READER", _reader())
        monkeypatch.setattr(m, "STORE", object())
        with pytest.raises(HTTPException) as ei:
            m.explain_endpoint(m.ExplainRequest(params={"subject": SUBJECT}), caller=None)
    finally:
        orr._INBOUND_AUTHORIZATION.reset(tok)
    text = str(ei.value.detail) + caplog.text
    assert secret not in text and AUTH not in text and "eyJ-distinctive" not in text
    assert "RuntimeError" in text


def test_5_control_the_class_name_reaches_the_log(world, caplog):
    _post, tok = world(AUTH, raises=RuntimeError("boom"))
    caplog.set_level(logging.DEBUG)
    try:
        with pytest.raises(orr.ReaderUnavailable):
            _reader().page_for_subject(SUBJECT)
    finally:
        orr._INBOUND_AUTHORIZATION.reset(tok)
    assert "RuntimeError" in caplog.text


# ---- 6. THROUGH THE APP: the header the app received is the header engine-o gets -------------
# Every test above sets the ContextVar by hand, so none of them would notice if the app stopped
# capturing it. These drive engine-docs' own app, so the app-level
# Depends(capture_docs_inbound_authorization) is the only thing that can put the header there.

@pytest.fixture
def app_client(monkeypatch):
    import iagent_mesh.transport_auth as ta
    from fastapi.testclient import TestClient

    monkeypatch.setenv("ONTOLOGY_SERVICE_URL", URL)
    monkeypatch.setattr(ta, "resolve_posture", lambda: ta.POSTURE_OBSERVE)
    monkeypatch.setattr(m, "READER", _reader())
    monkeypatch.setattr(m, "STORE", object())
    post = _Post()
    monkeypatch.setattr(httpx, "post", post)
    tok = orr._INBOUND_AUTHORIZATION.set("")  # nothing inherited from this thread
    try:
        yield TestClient(m.app), post
    finally:
        orr._INBOUND_AUTHORIZATION.reset(tok)


EXPLAIN = {"fn": "explain", "params": {"subject": SUBJECT}}


def test_6_the_apps_inbound_header_reaches_engine_o_byte_equal(app_client):
    client, post = app_client
    header = "Bearer tok-6.relayed_AS-is"
    r = client.post("/explain", json=EXPLAIN, headers={"Authorization": header})
    assert r.status_code == 200, r.text                       # an empty corpus abstains
    assert [c[0] for c in post.calls] == [f"{URL}/page_for_subject"], post.calls
    assert post.calls[0][1].get("Authorization") == header, post.calls


def test_6_no_header_at_the_app_is_the_401_refusal_and_no_call(app_client):
    client, post = app_client
    r = client.post("/explain", json=EXPLAIN)
    assert r.status_code == 401, r.text
    assert r.json()["detail"]["error"] == "session_unavailable", r.json()
    assert post.calls == []
