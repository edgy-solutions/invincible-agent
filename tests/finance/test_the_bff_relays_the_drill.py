"""The drill through the BFF: the page (`POST /finance/measure/fin_drill_rows`, the measure relay)
and the download (`POST /finance/drill_rows/download`).

Driven through the real routes. The httpx double returns a REAL `httpx.Response`, so the wire's
shape (status, headers, body bytes) is what each route parses. The shapes are Engine F's.
"""
from __future__ import annotations

import json

import httpx
import pytest
from fastapi.testclient import TestClient

from src.iagent import gateway

BEARER = "tok-abc"
AUTHZ = "alice@example.com"
DRILL = "fd1.eyJhIjoiL-_.x=="          # opaque: never parsed, built or changed
PAGE = "/finance/measure/fin_drill_rows"
FILE = "/finance/drill_rows/download"
CSV = "﻿wbs,amount\r\n1.1,12.50\r\n\"a,b\",\"é\"\r\n".encode("utf-8")
CSV_HEADERS = {"content-type": "text/csv; charset=utf-8",
               "content-disposition": 'attachment; filename="variance_flow-P_1-rows.csv"'}
ENVELOPE = {
    "measure": "fin_drill_rows", "data_source": {"kind": "asset", "urn": "urn:x"},
    "data_provenance": {"as_of": "2026-09-30T00:00:00.000000Z"},
    "columns": [{"name": "amount", "label": "amount"}],
    "rows": [{"amount": 12.5, "amount_exact": "12.50"}], "total_count": 1, "offset": 0, "limit": 50,
    "limits": {"max_rows": 5000}, "downloads": [{"label": "CSV", "format": "csv"}],
}
MOVED = "The data was reloaded after this answer. Ask again for current figures."
#: Engine F's refusals, as it sends them: (status, detail)
REFUSALS = [
    (400, {"error": "drill_invalid", "message": "The drill value is not one this engine served."}),
    (409, {"error": "drill_stale",
           "message": "The measure changed after this answer. Ask again for current figures."}),
    (409, {"error": "as_of_moved", "answer_as_of": "2026-09-30T00:00:00.000000Z", "data_as_of": None,
           "message": MOVED}),
    (409, {"error": "as_of_moved", "answer_as_of": "20260930", "data_as_of": "20261031",
           "message": MOVED}),
    (400, {"error": "bad_page", "message": "limit must be an integer from 1 to 500"}),
    (400, {"error": "format_not_declared", "message": "the formats this download declares are ['csv']"}),
    (422, {"error": "download_too_large", "row_count": 9000, "max_rows": 5000, "message": "too many"}),
    (422, {"needs_slots": ["drill"], "question": "Which amount's rows?"}),
]
BOTH = pytest.mark.parametrize("path", [PAGE, FILE], ids=["page", "download"])


class _User:
    id = "a400f096-d252-49cc-9336-5f47a5b9e4cd"
    authz_id = AUTHZ
    email = AUTHZ


@pytest.fixture
def wire(monkeypatch):
    box: dict = {"seen": [], "headers": {"content-type": "application/json"}}

    class _Client:
        def __init__(self, *a, timeout=None, **k):
            box["timeout"] = timeout

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, json=None, headers=None):
            req = httpx.Request("POST", url, json=json, headers=headers)
            box["seen"].append(req)
            if "raise" in box:
                raise box["raise"]
            return httpx.Response(box["status"], content=box["content"], headers=box["headers"],
                                  request=req)

    monkeypatch.setattr(gateway.httpx, "AsyncClient", _Client)
    return box


@pytest.fixture
def client():
    gateway.app.dependency_overrides[gateway.get_current_user] = lambda: _User()
    yield TestClient(gateway.app)                # no lifespan: the route alone
    gateway.app.dependency_overrides.clear()


def _post(c, path, **params):
    return c.post(path, json={"params": {"drill": DRILL, **params}},
                  headers={"Authorization": f"Bearer {BEARER}"})


def _asked(wire):
    (req,) = wire["seen"]
    assert req.headers["authorization"] == f"Bearer {BEARER}"
    return str(req.url), json.loads(req.content)


def test_the_page_is_relayed_byte_for_byte(wire, client):
    compact = json.dumps(ENVELOPE, separators=(",", ":")).encode()
    wire.update(status=200, content=compact)
    r = _post(client, PAGE, offset=50, limit=10)
    assert (r.status_code, r.content) == (200, compact)
    url, body = _asked(wire)
    assert url == f"{gateway._ENGINE_FIN_URL}/measure/fin_drill_rows"
    assert body == {"params": {"drill": DRILL, "offset": 50, "limit": 10}, "user_email": AUTHZ}


def test_the_download_is_the_engines_bytes_and_headers(wire, client):
    wire.update(status=200, content=CSV, headers=CSV_HEADERS)
    r = _post(client, FILE, format="csv")
    assert (r.status_code, r.content) == (200, CSV)
    assert r.headers["content-type"] == CSV_HEADERS["content-type"]
    assert r.headers["content-disposition"] == CSV_HEADERS["content-disposition"]
    assert r.headers["x-content-type-options"] == "nosniff"
    url, body = _asked(wire)
    assert url == f"{gateway._ENGINE_FIN_URL}/drill_rows/download"
    assert body == {"params": {"drill": DRILL, "format": "csv"}, "user_email": AUTHZ}


def test_a_caller_cannot_name_another_person(wire, client):
    wire.update(status=200, content=CSV, headers=CSV_HEADERS)
    client.post(FILE, json={"params": {"drill": DRILL}, "user_email": "bob@example.com"},
                headers={"Authorization": f"Bearer {BEARER}"})
    assert _asked(wire)[1]["user_email"] == AUTHZ


@BOTH
@pytest.mark.parametrize("status,detail", REFUSALS,
                         ids=[f"{i}-{d.get('error', 'needs_slots')}" for i, (_s, d) in enumerate(REFUSALS)])
def test_each_refusal_keeps_its_status_and_every_key(wire, client, path, status, detail):
    wire.update(status=status, content=json.dumps({"detail": detail}).encode())
    r = _post(client, path)
    assert r.status_code == status
    assert r.json()["detail"] == detail          # an as-of stays a string, a null stays a null


@BOTH
def test_a_policy_403_names_its_grantor(wire, client, path):
    refusal = {"policy_id": "program_members", "missing_binding": "can_view_program(program)",
               "candidates": []}
    wire.update(status=403, content=json.dumps({"detail": {
        "error": "program_not_visible", "refusal": refusal, "message": "not a member"}}).encode())
    r = _post(client, path)
    assert r.status_code == 403
    assert r.json()["detail"]["refusal"]["policy_id"] == "program_members"
    assert "grantable_by" in r.json()["detail"]["refusal"]


@BOTH
def test_an_unreachable_engine_is_a_502(wire, client, path):
    wire["raise"] = httpx.ConnectError("refused")
    r = _post(client, path)
    assert (r.status_code, r.json()["detail"]["error"]) == (502, "fin_engine_unreachable")


@BOTH
def test_no_bearer_is_401_and_nothing_reaches_the_engine(wire, path):
    wire.update(status=200, content=CSV, headers=CSV_HEADERS)
    r = TestClient(gateway.app).post(path, json={"params": {"drill": DRILL}})
    assert r.status_code == 401
    assert wire["seen"] == []


@pytest.mark.parametrize("status,headers", [
    (200, {"content-type": "application/json"}),
    (200, {"content-disposition": CSV_HEADERS["content-disposition"]}),
    (200, {**CSV_HEADERS, "content-disposition": 'attachment; filename="../x.csv"'}),
    (200, {**CSV_HEADERS, "content-disposition": 'attachment; filename="a.csv"; filename*=b'}),
    (200, {**CSV_HEADERS, "content-disposition": 'inline; filename="a.csv"'}),
    (204, CSV_HEADERS),
    (307, {**CSV_HEADERS, "location": "/elsewhere"}),
], ids=["json", "no-type", "path-in-name", "second-name", "inline", "204", "redirect"])
def test_an_answer_that_is_not_a_file_is_a_502_and_hands_over_nothing(wire, client, status, headers):
    wire.update(status=status, content=b"" if status == 204 else b"<b>x</b>", headers=headers)
    r = _post(client, FILE)
    assert (r.status_code, r.json()["detail"]["error"]) == (502, "fin_download_not_a_file")
    assert b"<b>" not in r.content


def test_an_empty_file_is_a_file(wire, client):
    wire.update(status=200, content=b"", headers=CSV_HEADERS)
    r = _post(client, FILE)
    assert (r.status_code, r.content) == (200, b"")


def test_a_download_may_take_longer_than_a_page(wire, client):
    wire.update(status=200, content=CSV, headers=CSV_HEADERS)
    _post(client, FILE)
    assert wire["timeout"] == 60.0
    wire.update(content=b"{}", headers={"content-type": "application/json"})
    _post(client, PAGE)
    assert wire["timeout"] == 20.0


def test_the_download_is_not_an_mcp_door():
    (route,) = [r for r in gateway.app.routes if getattr(r, "path", "") == FILE]
    assert gateway.MCP_TAG not in (route.tags or [])
