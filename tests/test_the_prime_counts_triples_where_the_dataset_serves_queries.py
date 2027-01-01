"""The prime's triple count asks the service the dataset actually serves queries at.

WHY. `_jena_triple_count` attests a domain's load and decides whether the next prime may skip it.
It posted to `/{ds}/query`, a service the deployed dataset does not serve (it serves `sparql`,
`update` and `data`), so every count read None, no domain was ever skipped, and every roll's
prime reloaded all ten ontology domains. The skip seal (test_prime_skips_unchanged_ontologies)
replaces `_jena_triple_count` with a fake, so it could not see this.

WHAT THIS SEALS. The REAL `_jena_triple_count`, against a fake Fuseki that serves exactly one query
service, the one the chart's `JENA_SPARQL_ENDPOINT` names (read from the configmap template, not
typed here), and refuses every other service name with 405 as Fuseki does:
  * the count reads the number the store returns;
  * CONTROL: the same fake, asked at the old `/query`, makes the count read None, so this test
    can tell the two URLs apart.
"""
from __future__ import annotations

import importlib.util
import re
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[1]
_SRC = _REPO / "setup" / "prime_databases.py"
_CONFIGMAP = _REPO / "helm" / "invincible-agent" / "templates" / "configmap.yaml"
_MOD_NAME = "prime_databases__triple_count_service_test"

_TRIPLES = 4242


def _mod():
    cached = sys.modules.get(_MOD_NAME)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(_MOD_NAME, _SRC)
    m = importlib.util.module_from_spec(spec)
    sys.modules[_MOD_NAME] = m
    try:
        spec.loader.exec_module(m)
    except Exception as exc:  # noqa: BLE001
        sys.modules.pop(_MOD_NAME, None)
        pytest.skip(f"prime_databases not importable here: {type(exc).__name__}: {exc}")
    return m


@pytest.fixture(scope="module", autouse=True)
def _put_the_loaded_module_back():
    had, prior = _MOD_NAME in sys.modules, sys.modules.get(_MOD_NAME)
    yield
    if had:
        sys.modules[_MOD_NAME] = prior
    else:
        sys.modules.pop(_MOD_NAME, None)


def _served_query_service() -> tuple[str, str]:
    """(dataset, service) from the chart's JENA_SPARQL_ENDPOINT line."""
    text = _CONFIGMAP.read_text(encoding="utf-8")
    hit = re.search(r'^\s*JENA_SPARQL_ENDPOINT:\s*".*\}\}/([^/"]+)/([^/"]+)"\s*$', text, re.M)
    assert hit, "configmap.yaml no longer sets JENA_SPARQL_ENDPOINT as <url>/<ds>/<service>"
    return hit.group(1), hit.group(2)


class _Resp:
    def __init__(self, status: int, body: dict | None = None):
        self.status_code = status
        self._body = body or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def json(self):
        return self._body


@pytest.fixture
def fuseki(monkeypatch):
    m = _mod()
    ds, service = _served_query_service()
    monkeypatch.setenv("JENA_URL", "http://fuseki.invalid:3030")
    monkeypatch.setenv("JENA_DS", ds)
    monkeypatch.setenv("FUSEKI_PASSWORD", "not-a-secret")
    asked: list[str] = []

    def _post(url, data=None, **_kw):
        asked.append(url)
        if url == f"http://fuseki.invalid:3030/{ds}/{service}" and "COUNT" in (data or {}).get("query", ""):
            return _Resp(200, {"results": {"bindings": [{"n": {"value": str(_TRIPLES)}}]}})
        return _Resp(405)

    monkeypatch.setattr(m.requests, "post", _post)
    return m, ds, service, asked


def test_the_count_reads_the_number_at_the_served_service(fuseki):
    m, ds, service, asked = fuseki
    assert m._jena_triple_count("any-domain") == _TRIPLES
    assert asked == [f"http://fuseki.invalid:3030/{ds}/{service}"]


def test_control_the_old_query_url_reads_none(fuseki, monkeypatch):
    m, ds, service, asked = fuseki
    assert service != "query", "the chart now serves 'query'; this control no longer discriminates"
    real_post = m.requests.post

    def _old_url(url, **kw):
        return real_post(url.rsplit("/", 1)[0] + "/query", **kw)

    monkeypatch.setattr(m.requests, "post", _old_url)
    assert m._jena_triple_count("any-domain") is None
    assert asked == [f"http://fuseki.invalid:3030/{ds}/query"]
