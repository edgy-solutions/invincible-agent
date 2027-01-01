"""Two cortex-bff reads go only through the sources of what they return.

Row 12, `GET /data_module/figures?uri=`: the data module is read only through its attributable
sources (`_graph_node_sources`), each figure through those plus its OWN `source_url` / `doc_id`
(`_figure_sources`, never the figure's IRI). A withheld data module answers exactly as a missing one;
a withheld figure is dropped as if unlinked. Row 1, `GET /instances_by_property?state=`: each part is
read through its own IRI; a withheld part is dropped with no count and no marker. A PDP that cannot
answer or answers malformed is a 503 on both, never a partial list.

The real helpers and routes run; the Neo4j session, engine O's HTTP client and `httpx.post` (the PDP)
are doubled. Offline.

Run:  uv run python -m pytest tests/security/test_rows_1_and_12_read_only_through_sources.py -q
"""
from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from src.iagent import gateway
from tests.figure_store import store_of

SENTINEL = "SENTINEL-rows-1-12-5c2e08"
READER = "reader@example.test"
# The caller's email and id differ from its authz_id, so the gate is shown to ask as the authz_id.
READER_EMAIL = "reader-mail@example.test"
READER_ID = "sub-reader"
TOPAZ = "http://topaz.test"
DM_URI = "doc:test-dm"
DM_SRC = "doc:test-dm-src"
FIG_A, FIG_B, FIG_C = "fig:test-a", "fig:test-b", "fig:test-c"
SRC_B = "doc:test-fig-b-src"
PART_1, PART_2 = "part:test-1", "part:test-2"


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
        assert json["subject_id"] == READER
        self.asked.append(json["object_id"])
        if self.error is not None:
            raise self.error
        if self.answer is not None:
            return _Resp(self.answer)
        return _Resp({"check": json["object_id"] in self.readable})


def _driver(rows=(), raises=None):
    """The store from `_row`s: one data module and its figures."""
    if not rows:
        return store_of({}, run_raises=raises)
    [uri] = {row["module"]["uri"] for row in rows}
    return store_of({uri: (rows[0]["module"], [r["figure"] for r in rows if r["figure"]])},
                    run_raises=raises)


def _row(fig_uri, fig_props=None, dm_props=None):
    figure = {"uri": fig_uri, "label": f"label-{fig_uri}", "hasURL": f"s3://test/{fig_uri}.bmp",
              "renderingOrigin": "pipeline", "note": SENTINEL, **(fig_props or {})}
    return {"module": {"uri": DM_URI, **(dm_props or {})}, "figure": figure if fig_uri else None}


def _body(*figs):
    return {"uri": DM_URI, "figures": [
        {"uri": f, "label": f"label-{f}", "url": f"s3://test/{f}.bmp", "rendering_origin": "pipeline"}
        for f in figs]}


class _EngineO:
    """Double for `httpx.AsyncClient` as row 1 uses it: `.post(url, json=...)` of engine O."""

    parts: list = []
    error: Exception | None = None

    def __init__(self, *a, **kw):
        pass

    async def __aenter__(self):
        return self

    async def __aexit__(self, *a):
        return False

    async def post(self, url, json=None, **kw):
        if type(self).error is not None:
            raise type(self).error
        parts = type(self).parts

        class _R:
            def raise_for_status(self):
                return None

            def json(self):
                return {"parts": parts}

        return _R()


def _user(authz_id=READER):
    return type("U", (), {"authz_id": authz_id, "id": READER_ID, "email": READER_EMAIL,
                          "roles": [], "persona": None, "entitled_domains": [],
                          "is_authenticated": True})()


def _yes_to_anyone(asked):
    """A PDP that says yes to every subject, recording who was asked about."""
    return lambda url, json=None, timeout=None, **kw: (asked.append(json["subject_id"]),
                                                       _Resp({"check": True}))[1]


@pytest.fixture
def client(monkeypatch):
    user = _user()
    monkeypatch.setenv("TOPAZ_DIRECTORY_URL", TOPAZ)
    gateway.app.dependency_overrides[gateway.get_current_user] = lambda: user
    with TestClient(gateway.app, raise_server_exceptions=False) as c:
        yield c
    gateway.app.dependency_overrides.clear()


def _figs(monkeypatch, rows, pdp=None, raises=None):
    pdp = pdp or _Pdp()
    monkeypatch.setattr(gateway, "neo4j_driver", _driver(rows, raises))
    monkeypatch.setattr(httpx, "post", pdp)
    return pdp


def _parts(monkeypatch, parts, pdp=None, error=None):
    pdp = pdp or _Pdp()

    class _E(_EngineO):
        pass

    _E.parts, _E.error = parts, error
    monkeypatch.setattr(gateway.httpx, "AsyncClient", _E)
    monkeypatch.setattr(httpx, "post", pdp)
    return pdp


def _get_figs(client, uri=DM_URI):
    return client.get("/data_module/figures", params={"uri": uri})


def _missing(client, monkeypatch):
    """The route's own answer for a data module that is not in the graph at all."""
    _figs(monkeypatch, [])
    r = _get_figs(client)
    assert r.status_code == 200 and r.json() == {"uri": DM_URI, "figures": []}
    return r.status_code, r.json()


def _part(iri, **kw):
    return {"part": iri, "ref": f"ref-{iri}", "ruleset": f"rs-{iri}", **kw}


def _instances(client):
    return client.get("/instances_by_property", params={"state": "archive"})


# ── row 12 ─────────────────────────────────────────────────────────────────────────────────────

def test_a_readable_data_module_returns_every_figure_unchanged(client, monkeypatch):
    pdp = _figs(monkeypatch, [_row(FIG_A), _row(FIG_B), _row(FIG_C)], _Pdp(readable={DM_URI}))
    r = _get_figs(client)
    assert r.status_code == 200 and r.json() == _body(FIG_A, FIG_B, FIG_C)
    assert SENTINEL not in r.text
    assert FIG_A not in pdp.asked and FIG_B not in pdp.asked and FIG_C not in pdp.asked


def test_a_data_module_source_is_asked_once_for_all_its_figures(client, monkeypatch):
    rows = [_row(FIG_A), _row(FIG_B, {"source_url": SRC_B}), _row(FIG_C)]
    pdp = _figs(monkeypatch, rows, _Pdp(readable={DM_URI, SRC_B}))
    assert _get_figs(client).json() == _body(FIG_A, FIG_B, FIG_C)
    assert pdp.asked == [DM_URI, SRC_B]


def test_a_remembered_no_drops_every_figure_that_names_the_same_unreadable_source(client, monkeypatch):
    """The memo keeps a refusal as well as a grant: a second figure naming a document already
    refused in this request is dropped without asking again."""
    rows = [_row(FIG_A), _row(FIG_B, {"source_url": SRC_B}), _row(FIG_C, {"doc_id": SRC_B})]
    pdp = _figs(monkeypatch, rows, _Pdp(readable={DM_URI}))
    r = _get_figs(client)
    assert r.status_code == 200 and r.json() == _body(FIG_A)
    assert pdp.asked == [DM_URI, SRC_B]


def test_an_unreadable_data_module_answers_as_a_missing_one(client, monkeypatch):
    missing = _missing(client, monkeypatch)
    pdp = _figs(monkeypatch, [_row(FIG_A)], _Pdp())
    r = _get_figs(client)
    assert (r.status_code, r.json()) == missing
    assert pdp.asked == [DM_URI]


@pytest.mark.parametrize("uri", ["Unknown Document", " "])
def test_a_data_module_with_no_source_is_withheld_without_asking(client, monkeypatch, uri):
    """A data module is found by its uri, so it lacks a source only when that uri is none."""
    pdp = _figs(monkeypatch, [_row(FIG_A, dm_props={"uri": uri, "doc_id": ""})],
                _Pdp(readable={DM_URI, FIG_A, uri}))
    r = _get_figs(client, uri)
    assert (r.status_code, r.json()) == (200, {"uri": uri, "figures": []})
    assert pdp.asked == []


@pytest.mark.parametrize("dm_props", [{}, {"source_url": " ", "doc_id": "", "uri": " "},
                                      {"source_url": 7, "doc_id": None}])
def test_the_decider_withholds_a_data_module_with_no_source_without_asking(monkeypatch, dm_props):
    pdp = _figs(monkeypatch, [], _Pdp(readable={DM_URI, FIG_A}))
    assert gateway._readable_figures(READER, dm_props, [{"uri": FIG_A}], {}) is None
    assert pdp.asked == []


def test_a_readable_figure_source_does_not_open_a_data_module_with_none(client, monkeypatch):
    """A figure's own source adds to its data module's; it never stands in for a data module that
    has no source of its own."""
    uri = "Unknown Document"
    rows = [_row(FIG_A, {"source_url": SRC_B}, dm_props={"uri": uri, "note": SENTINEL})]
    pdp = _figs(monkeypatch, rows, _Pdp(readable={SRC_B}))
    r = _get_figs(client, uri)
    assert (r.status_code, r.json()) == (200, {"uri": uri, "figures": []})
    assert pdp.asked == []


def test_every_data_module_source_must_be_readable(client, monkeypatch):
    missing = _missing(client, monkeypatch)
    dm = {"source_url": DM_SRC, "doc_id": DM_URI}
    pdp = _figs(monkeypatch, [_row(FIG_A, dm_props=dm)], _Pdp(readable={DM_SRC}))
    r = _get_figs(client)
    assert (r.status_code, r.json()) == missing
    assert pdp.asked == [DM_SRC, DM_URI]


def test_an_unreadable_figure_is_dropped_and_the_others_keep_their_order(client, monkeypatch):
    rows = [_row(FIG_A), _row(FIG_B, {"source_url": SRC_B}), _row(FIG_C)]
    pdp = _figs(monkeypatch, rows, _Pdp(readable={DM_URI}))
    r = _get_figs(client)
    assert r.status_code == 200 and r.json() == _body(FIG_A, FIG_C)
    assert SRC_B in pdp.asked


def test_a_readable_figure_source_keeps_the_figure(client, monkeypatch):
    rows = [_row(FIG_A), _row(FIG_B, {"doc_id": SRC_B})]
    _figs(monkeypatch, rows, _Pdp(readable={DM_URI, SRC_B}))
    assert _get_figs(client).json() == _body(FIG_A, FIG_B)


def test_a_figure_with_no_own_source_is_covered_by_the_data_module(client, monkeypatch):
    pdp = _figs(monkeypatch, [_row(FIG_A, {"uri": FIG_A})], _Pdp(readable={DM_URI}))
    assert _get_figs(client).json() == _body(FIG_A)
    assert FIG_A not in pdp.asked and set(pdp.asked) == {DM_URI}


def test_a_data_module_with_no_figure_answers_with_none(client, monkeypatch):
    _figs(monkeypatch, [_row(None)], _Pdp(readable={DM_URI}))
    assert _get_figs(client).json() == {"uri": DM_URI, "figures": []}


@pytest.mark.parametrize("pdp", [_Pdp(error=httpx.ConnectError("down")),
                                 _Pdp(answer={"check": "false"})], ids=["unreachable", "malformed"])
def test_figures_a_pdp_that_cannot_answer_is_a_503(client, monkeypatch, pdp):
    _figs(monkeypatch, [_row(FIG_A)], pdp)
    r = _get_figs(client)
    assert r.status_code == 503 and SENTINEL not in r.text and FIG_A not in r.text


def test_figures_an_unset_directory_url_is_a_503(client, monkeypatch):
    _figs(monkeypatch, [_row(FIG_A)])
    monkeypatch.delenv("TOPAZ_DIRECTORY_URL")
    assert _get_figs(client).status_code == 503


def test_a_neo4j_error_does_not_echo_its_message(client, monkeypatch):
    _figs(monkeypatch, [], raises=RuntimeError(f"boom {SENTINEL}"))
    r = _get_figs(client)
    assert r.status_code == 502 and SENTINEL not in r.text


# ── row 1 ──────────────────────────────────────────────────────────────────────────────────────

def test_readable_parts_come_back_unchanged(client, monkeypatch):
    pdp = _parts(monkeypatch, [_part(PART_1), _part(PART_2)], _Pdp(readable={PART_1, PART_2}))
    r = _instances(client)
    assert r.status_code == 200
    assert r.json()["rows"] == [
        {"instance": p, "state": "archive", "ref": f"ref-{p}", "ruleset": f"rs-{p}"}
        for p in (PART_1, PART_2)]
    assert pdp.asked == [PART_1, PART_2]


def test_an_unreadable_part_is_dropped(client, monkeypatch):
    _parts(monkeypatch, [_part(PART_1)], _Pdp())
    r = _instances(client)
    assert r.status_code == 200 and r.json()["rows"] == []
    assert PART_1 not in r.text


def test_only_the_readable_part_is_kept(client, monkeypatch):
    _parts(monkeypatch, [_part(PART_1), _part(PART_2)], _Pdp(readable={PART_2}))
    r = _instances(client)
    assert [x["instance"] for x in r.json()["rows"]] == [PART_2]
    assert PART_1 not in r.text and set(r.json()) >= {"archetype", "columns", "target"}


@pytest.mark.parametrize("part", [None, "", "  ", "Unknown Document"])
def test_a_part_with_no_iri_is_dropped_without_asking(client, monkeypatch, part):
    pdp = _parts(monkeypatch, [_part(part)], _Pdp(readable={PART_1}))
    assert _instances(client).json()["rows"] == []
    assert pdp.asked == []


@pytest.mark.parametrize("pdp", [_Pdp(error=httpx.ConnectError("down")),
                                 _Pdp(answer={"check": "false"})], ids=["unreachable", "malformed"])
def test_parts_a_pdp_that_cannot_answer_is_a_503_never_a_partial_list(client, monkeypatch, pdp):
    _parts(monkeypatch, [_part(PART_1), _part(PART_2)], pdp)
    r = _instances(client)
    assert r.status_code == 503 and PART_1 not in r.text and "rows" not in r.text


def test_engine_o_unreachable_is_a_502_without_the_exception_text(client, monkeypatch):
    _parts(monkeypatch, [], error=RuntimeError(f"boom {SENTINEL}"))
    r = _instances(client)
    assert r.status_code == 502 and SENTINEL not in r.text
    assert r.json()["detail"]["error"] == "parts_by_state_unreachable"


def test_an_unknown_state_is_still_a_400(client, monkeypatch):
    _parts(monkeypatch, [])
    assert client.get("/instances_by_property", params={"state": "nope"}).status_code == 400


# ── the shared callables ───────────────────────────────────────────────────────────────────────

def test_figure_sources_never_include_the_figure_iri_and_dedupe():
    f = gateway._figure_sources
    assert f({"source_url": DM_SRC}, {"uri": FIG_A}) == [DM_SRC]
    assert f({"uri": DM_URI}, {"uri": FIG_A}) == [DM_URI]
    assert f({"source_url": DM_SRC}, {"source_url": DM_SRC, "doc_id": SRC_B}) == [DM_SRC, SRC_B]
    assert f({"uri": DM_URI}, {"doc_id": "Unknown Document", "uri": FIG_A}) == [DM_URI]
    assert f({}, {"uri": FIG_A}) == []
    assert f({}, {"source_url": SRC_B}) == [SRC_B]
    assert f({"uri": DM_URI}, None) == [DM_URI]


def test_all_sources_readable_is_false_for_none_without_asking(monkeypatch):
    pdp = _Pdp(readable={DM_URI})
    monkeypatch.setenv("TOPAZ_DIRECTORY_URL", TOPAZ)
    monkeypatch.setattr(httpx, "post", pdp)
    assert gateway._all_sources_readable(READER, []) is False
    assert pdp.asked == []
    assert gateway._all_sources_readable(READER, [DM_URI]) is True
    assert gateway._all_sources_readable(READER, [DM_URI, SRC_B]) is False


def test_the_outage_is_a_503_http_exception():
    exc = gateway.GraphSourceUnavailable("authorization_unavailable")
    assert isinstance(exc, gateway.HTTPException) and exc.status_code == 503
    assert exc.detail == {"error": "authorization_unavailable"}


# ── a caller with no authz_id ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("authz_id", ["", "   ", None])
def test_figures_for_a_blank_authz_id_answer_as_missing_without_asking(client, monkeypatch, authz_id):
    missing = _missing(client, monkeypatch)
    asked = []
    _figs(monkeypatch, [_row(FIG_A)], _yes_to_anyone(asked))
    gateway.app.dependency_overrides[gateway.get_current_user] = lambda: _user(authz_id)
    r = _get_figs(client)
    assert (r.status_code, r.json()) == missing
    assert asked == []


@pytest.mark.parametrize("authz_id", ["", "   ", None])
def test_parts_for_a_blank_authz_id_are_dropped_without_asking(client, monkeypatch, authz_id):
    asked = []
    _parts(monkeypatch, [_part(PART_1)], _yes_to_anyone(asked))
    gateway.app.dependency_overrides[gateway.get_current_user] = lambda: _user(authz_id)
    r = _instances(client)
    assert r.status_code == 200 and r.json()["rows"] == []
    assert asked == []
