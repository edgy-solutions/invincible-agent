"""A graph node's labels and properties go only to a caller who may read every source of it.

The gate on `get_node_details` (`/graph/node/{id}` and `/node_details/{id}`): the node's attributable
sources are its `source_url` and `doc_id`, else its own `uri` (`_graph_node_sources`); each is asked of
the PDP as `can_read` on a `document` (`_can_read_graph_source`). A node with no source, or with one the
caller may not read, answers exactly as a missing node does: the same 404 status and the same body, so
the answer does not tell "withheld" from "absent". A PDP that cannot answer or answers malformed is a
503, never a 404.

The real helpers and the real route run; only the Neo4j session and `httpx.post` are doubled. Offline.

Run:  uv run python -m pytest tests/security/test_a_graph_node_is_read_only_through_its_sources.py -q
"""
from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from src.iagent import gateway

SENTINEL = "SENTINEL-graph-node-7f3a91"
READER = "reader@example.test"
# The caller's email and id differ from its authz_id, so the gate is shown to ask as the authz_id.
READER_EMAIL = "reader-mail@example.test"
READER_ID = "sub-reader"
DOC_A = "doc:test-a"
DOC_B = "doc:test-b"
TOPAZ = "http://topaz.test"


class _Resp:
    def __init__(self, body, status=200):
        self._body, self.status_code = body, status
        self.request = httpx.Request("POST", TOPAZ)

    def json(self):
        return self._body

    @property
    def content(self):
        import json
        return json.dumps(self._body).encode()

    @property
    def text(self):
        return self.content.decode()

    def raise_for_status(self):
        if self.status_code >= 400:
            raise httpx.HTTPStatusError("status", request=self.request,
                                        response=httpx.Response(self.status_code, request=self.request))


class _Pdp:
    """`httpx.post` double: answers per document id; records every question."""

    def __init__(self, readable=(), answer=None, error=None):
        self.readable, self.answer, self.error, self.asked = set(readable), answer, error, []

    def __call__(self, url, json=None, timeout=None, **kw):
        assert url == f"{TOPAZ}/api/v3/directory/check", url
        assert json["object_type"] == "document" and json["relation"] == "can_read"
        assert json["subject_type"] == "user" and json["subject_id"] == READER
        assert timeout == 5.0
        self.asked.append(json["object_id"])
        if self.error is not None:
            raise self.error
        if self.answer is not None:
            return _Resp(self.answer)
        return _Resp({"check": json["object_id"] in self.readable})


def _driver(record=None, raises=None):
    class _Res:
        def single(self):
            if raises:
                raise raises
            return record

    class _Sess:
        def run(self, cypher, **params):
            return _Res()

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class _Drv:
        def session(self):
            return _Sess()

    return _Drv()


def _node(**props):
    return {"labels": ["Thing"], "properties": {"note": SENTINEL, **props}}


def _user(authz_id=READER):
    return type("U", (), {"authz_id": authz_id, "id": READER_ID, "email": READER_EMAIL,
                          "roles": [], "persona": None, "entitled_domains": [],
                          "is_authenticated": True})()


@pytest.fixture
def client(monkeypatch):
    user = _user()
    monkeypatch.setenv("TOPAZ_DIRECTORY_URL", TOPAZ)
    gateway.app.dependency_overrides[gateway.get_current_user] = lambda: user
    with TestClient(gateway.app, raise_server_exceptions=False) as c:
        yield c
    gateway.app.dependency_overrides.clear()


def _arrange(monkeypatch, record, pdp=None, raises=None):
    pdp = pdp or _Pdp()
    monkeypatch.setattr(gateway, "neo4j_driver", _driver(record, raises))
    monkeypatch.setattr(httpx, "post", pdp)
    return pdp


def _refused(r, status, pdp_asked=None, pdp=None):
    assert r.status_code == status, r.text
    assert SENTINEL not in r.text
    assert '"properties"' not in r.text and '"labels"' not in r.text


def _returned_unchanged(r, node, node_id="x"):
    """A readable node comes back whole: every label and every property, nothing dropped."""
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["labels"] == node["labels"] and body["properties"] == node["properties"]
    assert body["_metadata"]["uri"] == node_id and body["_metadata"]["type"] == "Neo4j Node"


def _missing(client, monkeypatch, path="/graph/node/x"):
    """The route's own answer for a node that is not in the graph at all."""
    monkeypatch.setattr(gateway, "neo4j_driver", _driver(None))
    r = client.get(path)
    return r.status_code, r.json()


def _withheld(r, missing):
    """A withheld node answers exactly as a missing one: same status, same body."""
    _refused(r, 404)
    assert (r.status_code, r.json()) == missing


def test_a_node_with_a_readable_source_is_returned(client, monkeypatch):
    pdp = _arrange(monkeypatch, _node(source_url=DOC_A), _Pdp(readable={DOC_A}))
    r = client.get("/graph/node/x")
    _returned_unchanged(r, _node(source_url=DOC_A))
    assert pdp.asked == [DOC_A]


@pytest.mark.parametrize("props", [{}, {"source_url": "  ", "doc_id": "", "uri": " "},
                                   {"source_url": 7, "doc_id": None}])
def test_a_node_with_no_source_is_refused_without_asking(client, monkeypatch, props):
    missing = _missing(client, monkeypatch)
    pdp = _arrange(monkeypatch, _node(**props), _Pdp(readable={DOC_A}))
    _withheld(client.get("/graph/node/x"), missing)
    assert pdp.asked == []


def test_a_reader_without_access_is_refused(client, monkeypatch):
    missing = _missing(client, monkeypatch)
    pdp = _arrange(monkeypatch, _node(source_url=DOC_A), _Pdp(answer={"check": False}))
    _withheld(client.get("/graph/node/x"), missing)
    assert pdp.asked == [DOC_A]


def test_a_pdp_404_is_a_no(client, monkeypatch):
    missing = _missing(client, monkeypatch)
    pdp = _Pdp()
    pdp_404 = lambda url, json=None, timeout=None, **kw: (pdp.asked.append(json["object_id"]),
                                                          _Resp({"check": True}, status=404))[1]
    _arrange(monkeypatch, _node(source_url=DOC_A), pdp_404)
    _withheld(client.get("/graph/node/x"), missing)
    assert pdp.asked == [DOC_A]


def test_every_source_must_be_readable(client, monkeypatch):
    missing = _missing(client, monkeypatch)
    pdp = _arrange(monkeypatch, _node(source_url=DOC_A, doc_id=DOC_B), _Pdp(readable={DOC_A}))
    _withheld(client.get("/graph/node/x"), missing)
    assert pdp.asked == [DOC_A, DOC_B]


def test_both_sources_readable_is_a_200(client, monkeypatch):
    pdp = _arrange(monkeypatch, _node(source_url=DOC_A, doc_id=DOC_B),
                   _Pdp(readable={DOC_A, DOC_B}))
    _returned_unchanged(client.get("/graph/node/x"), _node(source_url=DOC_A, doc_id=DOC_B))
    assert pdp.asked == [DOC_A, DOC_B]


def test_a_node_with_only_its_own_uri_is_asked_as_a_document(client, monkeypatch):
    pdp = _arrange(monkeypatch, _node(uri=DOC_A), _Pdp(readable={DOC_A}))
    _returned_unchanged(client.get("/graph/node/x"), _node(uri=DOC_A))
    assert pdp.asked == [DOC_A]


def test_unknown_document_is_no_source(client, monkeypatch):
    missing = _missing(client, monkeypatch)
    pdp = _arrange(monkeypatch, _node(source_url="Unknown Document"), _Pdp(readable={DOC_A}))
    _withheld(client.get("/graph/node/x"), missing)
    assert pdp.asked == []


@pytest.mark.parametrize("pdp", [
    _Pdp(error=httpx.ConnectError("down")),
    _Pdp(answer={"check": "false"}),
], ids=["unreachable", "malformed"])
def test_a_pdp_that_cannot_answer_is_a_503_never_a_404(client, monkeypatch, pdp):
    _arrange(monkeypatch, _node(source_url=DOC_A), pdp)
    r = client.get("/graph/node/x")
    _refused(r, 503)


def test_an_unset_directory_url_is_a_503(client, monkeypatch):
    _arrange(monkeypatch, _node(source_url=DOC_A))
    monkeypatch.delenv("TOPAZ_DIRECTORY_URL")
    _refused(client.get("/graph/node/x"), 503)


@pytest.mark.parametrize("path", ["/graph/node/x", "/node_details/x"])
def test_both_routes_refuse_a_reader_without_access(client, monkeypatch, path):
    missing = _missing(client, monkeypatch, path)
    pdp = _arrange(monkeypatch, _node(source_url=DOC_A), _Pdp())
    _withheld(client.get(path), missing)
    assert pdp.asked == [DOC_A]


@pytest.mark.parametrize("path", ["/graph/node/x", "/node_details/x"])
def test_both_routes_return_a_readable_node(client, monkeypatch, path):
    _arrange(monkeypatch, _node(source_url=DOC_A), _Pdp(readable={DOC_A}))
    _returned_unchanged(client.get(path), _node(source_url=DOC_A))


@pytest.mark.parametrize("authz_id", ["", "   ", None])
def test_a_caller_with_a_blank_authz_id_is_refused_without_asking(client, monkeypatch, authz_id):
    missing = _missing(client, monkeypatch)
    asked = []
    yes_to_anyone = lambda url, json=None, timeout=None, **kw: (asked.append(json["subject_id"]),
                                                                _Resp({"check": True}))[1]
    _arrange(monkeypatch, _node(source_url=DOC_A), yes_to_anyone)
    gateway.app.dependency_overrides[gateway.get_current_user] = lambda: _user(authz_id)
    _withheld(client.get("/graph/node/x"), missing)
    assert asked == []


def test_a_missing_node_is_a_404_with_its_body(client, monkeypatch):
    pdp = _arrange(monkeypatch, None)
    r = client.get("/graph/node/x")
    assert r.status_code == 404
    assert r.json() == {"_metadata": {"uri": "x", "status": "NOT_FOUND"},
                        "error": "No matching node found in the graph database for this identifier."}
    assert pdp.asked == []


def test_a_query_error_does_not_echo_its_message(client, monkeypatch):
    _arrange(monkeypatch, None, raises=RuntimeError(f"boom {SENTINEL}"))
    r = client.get("/graph/node/x")
    assert SENTINEL not in r.text
    assert r.json()["_metadata"]["status"] == "ERROR"


def test_the_sources_are_ordered_and_deduplicated():
    f = gateway._graph_node_sources
    assert f({"source_url": DOC_A, "doc_id": DOC_B, "uri": "doc:test-c"}) == [DOC_A, DOC_B]
    assert f({"source_url": DOC_A, "doc_id": DOC_A}) == [DOC_A]
    assert f({"doc_id": DOC_B}) == [DOC_B]
    assert f({"source_url": "Unknown Document", "doc_id": DOC_B}) == [DOC_B]
    assert f({"source_url": "Unknown Document", "uri": DOC_A}) == [DOC_A]
    assert f({"uri": "Unknown Document"}) == []
    assert f({"source_url": " ", "uri": DOC_A}) == [DOC_A]
    assert f({}) == []
