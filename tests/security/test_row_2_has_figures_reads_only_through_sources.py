"""Row 2 of the BFF's caller-less graph reads: the SSE `sources` event's `has_figures`.

`has_figures` is True exactly when `GET /data_module/figures?uri=` would return at least one figure
for the caller: the data module and each figure are read only through their sources, by the same
helper (`_readable_figures`). A directory that cannot answer sets the key on NO source. Offline: the
Neo4j session and the PDP (`httpx.post`) are doubled.

Run:  uv run python -m pytest tests/security/test_row_2_has_figures_reads_only_through_sources.py -q
"""
from __future__ import annotations

import inspect
import re

import httpx
import pytest

from src.iagent import gateway

READER = "reader@example.test"
TOPAZ = "http://topaz.test"
DM = "http://dm.test/one"
DM2 = "http://dm.test/two"
DM_SRC, DM2_SRC = "doc:dm-src", "doc:dm2-src"
BAD_SRC = "doc:fig-unreadable"


class _Resp:
    def __init__(self, body):
        self._body, self.status_code = body, 200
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
        return None


class _Pdp:
    def __init__(self, readable=(), fail_on=None):
        self.readable, self.fail_on, self.asked = set(readable), fail_on, []

    def __call__(self, url, json=None, timeout=None, **kw):
        self.asked.append(json["object_id"])
        if self.fail_on is not None and json["object_id"] == self.fail_on:
            raise httpx.ConnectError("down")
        return _Resp({"check": json["object_id"] in self.readable})


def _driver(graph, raises=None):
    """graph: {dm uri: (dm_props | None, [fig_props])}. Answers both the enrichment's query
    (`uris`) and the route's (`uri`), each in its own row shape."""

    class _Sess:
        def run(self, cypher, params=None, **kw):
            if raises:
                raise raises
            params = params or kw
            if "uris" in params:
                rows = []
                for u in params["uris"]:
                    dm, figs = graph.get(u, (None, []))
                    if not figs:
                        rows.append({"uri": u, "dm_props": dm, "fig_props": None})
                    for fp in figs:
                        rows.append({"uri": u, "dm_props": dm, "fig_props": fp})
                return iter(rows)
            dm, figs = graph.get(params["uri"], (None, []))
            if dm is None:
                return iter([])
            if not figs:
                return iter([{"dm_props": dm, "fig_props": None, "uri": None, "label": None,
                              "url": None, "rendering_origin": ""}])
            return iter([{"dm_props": dm, "fig_props": fp, "uri": fp["uri"], "label": fp["uri"],
                          "url": f"s3://t/{fp['uri']}", "rendering_origin": ""} for fp in figs])

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class _Drv:
        def session(self):
            return _Sess()

    return _Drv()


def _dm(uri=DM, src=DM_SRC):
    return {"uri": uri, "source_url": src}


def _fig(n, **own):
    return {"uri": f"fig:{n}", **own}


def _setup(monkeypatch, graph, pdp, raises=None, topaz=TOPAZ):
    if topaz:
        monkeypatch.setenv("TOPAZ_DIRECTORY_URL", topaz)
    else:
        monkeypatch.delenv("TOPAZ_DIRECTORY_URL", raising=False)
    monkeypatch.setattr(gateway, "neo4j_driver", _driver(graph, raises))
    monkeypatch.setattr(httpx, "post", pdp)


def _enrich(uris, subject=READER):
    sources = [{"label": u} for u in uris]
    gateway._enrich_sources_with_has_figures(sources, subject)
    return sources


def _route(uri, subject=READER):
    user = type("U", (), {"authz_id": subject})()
    return gateway.data_module_figures(uri=uri, current_user=user)


# 1-4 fixture graphs: (name, graph, readable, expected)
CASES = [
    ("readable", {DM: (_dm(), [_fig(1)])}, {DM_SRC}, True),
    ("figure_own_source_unreadable",
     {DM: (_dm(), [_fig(1, source_url=BAD_SRC), _fig(2, source_url=BAD_SRC)])}, {DM_SRC}, False),
    ("one_of_two_readable",
     {DM: (_dm(), [_fig(1, source_url=BAD_SRC), _fig(2)])}, {DM_SRC}, True),
    ("dm_unreadable", {DM: (_dm(), [_fig(1)])}, set(), False),
    ("no_figures", {DM: (_dm(), [])}, {DM_SRC}, False),
    ("not_in_graph", {}, {DM_SRC}, False),
]


@pytest.mark.parametrize("name,graph,readable,expected", CASES, ids=[c[0] for c in CASES])
def test_has_figures_cases_1_to_4(monkeypatch, name, graph, readable, expected):
    _setup(monkeypatch, graph, _Pdp(readable))
    assert _enrich([DM])[0]["has_figures"] is expected


@pytest.mark.parametrize("name,graph,readable,expected", CASES, ids=[c[0] for c in CASES])
def test_join_has_figures_equals_the_route_answer(monkeypatch, name, graph, readable, expected):
    _setup(monkeypatch, graph, _Pdp(readable))
    assert _enrich([DM])[0]["has_figures"] == bool(_route(DM)["figures"])


def test_outage_on_second_source_sets_nothing(monkeypatch):
    graph = {DM: (_dm(), [_fig(1)]), DM2: (_dm(DM2, DM2_SRC), [_fig(1)])}
    _setup(monkeypatch, graph, _Pdp({DM_SRC, DM2_SRC}, fail_on=DM2_SRC))
    out = _enrich([DM, DM2])
    assert all("has_figures" not in s for s in out)


def test_outage_when_directory_unconfigured_sets_nothing(monkeypatch):
    _setup(monkeypatch, {DM: (_dm(), [_fig(1)])}, _Pdp({DM_SRC}), topaz="")
    assert all("has_figures" not in s for s in _enrich([DM]))


def test_neo4j_failure_sets_nothing_and_logs_no_text(monkeypatch, caplog):
    _setup(monkeypatch, {}, _Pdp(), raises=RuntimeError("secret-detail-xyz"))
    with caplog.at_level("WARNING"):
        out = _enrich([DM, DM2])
    assert all("has_figures" not in s for s in out)
    assert "secret-detail-xyz" not in caplog.text and "RuntimeError" in caplog.text


def test_memo_asks_once_per_distinct_source(monkeypatch):
    pdp = _Pdp({DM_SRC})
    _setup(monkeypatch, {DM: (_dm(), [_fig(1), _fig(2), _fig(3)])}, pdp)
    out = _enrich([DM, DM])
    assert [s["has_figures"] for s in out] == [True, True]
    assert pdp.asked == [DM_SRC]


def test_memo_spans_data_modules_that_share_a_source(monkeypatch):
    """The memo is per call, not per data module: a source two data modules share is asked once."""
    pdp = _Pdp({DM_SRC})
    _setup(monkeypatch, {DM: (_dm(), [_fig(1)]), DM2: (_dm(DM2, DM_SRC), [_fig(2)])}, pdp)
    out = _enrich([DM, DM2])
    assert [s["has_figures"] for s in out] == [True, True]
    assert pdp.asked == [DM_SRC]


def test_empty_subject_is_false_for_every_source(monkeypatch):
    _setup(monkeypatch, {DM: (_dm(), [_fig(1)])}, _Pdp({DM_SRC}))
    out = _enrich([DM, DM2], subject="")
    assert [s["has_figures"] for s in out] == [False, False]


def test_sources_event_payload_passes_the_subject(monkeypatch):
    seen = []
    monkeypatch.setattr(gateway, "_project_sources", lambda mat: [{"label": "x"}])
    monkeypatch.setattr(gateway, "_enrich_sources_with_has_figures",
                        lambda sources, subject: seen.append(subject))
    gateway._sources_event_payload({}, READER)
    assert seen == [READER]


def test_stream_caller_passes_the_callers_subject_in_the_threadpool():
    src = inspect.getsource(gateway._generate_dagster_stream_inner)
    m = re.search(r"await run_in_threadpool\(\s*_sources_event_payload,\s*mat,\s*([\w\"']*)\s*,?\s*\)", src)
    assert m, "the sources event is not built in run_in_threadpool"
    assert m.group(1) == "user_email"


def test_the_figures_route_answers_503_on_an_outage(monkeypatch):
    """The door the hint points at: where the enrichment leaves `has_figures` unset, the route asks
    again and answers 503, never an empty list."""
    from fastapi import HTTPException
    _setup(monkeypatch, {DM: (_dm(), [_fig(1)])}, _Pdp({DM_SRC}, fail_on=DM_SRC))
    with pytest.raises(HTTPException) as e:
        _route(DM)
    assert e.value.status_code == 503
