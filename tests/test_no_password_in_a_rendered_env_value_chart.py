"""No rendered env `value:` of three workloads holds a password; the pod reads it by reference.

Three env entries used to carry a password in the pod spec itself: the ClickHouse password of the
domain broker, the Keycloak admin password of the realm-reconcile job, and engine B's checkpoint DSN
(a literal in values.yaml). They now read a Secret key, as Electric's `DATABASE_URL` already did
(`$(ELECTRIC_DB_PASSWORD)` over a `secretKeyRef`).

How the seal reads: render the chart with sentinel passwords (engine B enabled), walk the container
and init-container env of the three workloads this change touches, and fail on any `value:` that
contains a sentinel, or that is a URL with a password part that is not a `$(VAR)` reference.
Controls: each changed entry is a `secretKeyRef` and the Secret holds the sentinel; and a test
asserts that every touched workload was in fact walked, so dropping one from the selection fails.

The walk widens to the whole chart in a later change.

Run: uv run --frozen pytest tests/test_no_password_in_a_rendered_env_value_chart.py -v
"""
from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from tests._render_repr import Docs

_REPO = Path(__file__).resolve().parents[1]
_CHART = "helm/invincible-agent"

pytestmark = pytest.mark.skipif(shutil.which("helm") is None, reason="helm not installed")

_CH = "SENTINEL-CH-b1e0"
_KC = "SENTINEL-KC-4f7a"
_SENTINELS = (_CH, _KC)

# The workloads this change touches: (workload name part, kind).
_TOUCHED = (("domain-broker", "Deployment"), ("realm-reconcile", "Job"), ("engine-b", "Deployment"))

_URL_PASSWORD = re.compile(r"://[^/\s:@$]+:(?!\$\()[^@\s]+@")


@pytest.fixture(scope="module")
def docs() -> list[dict]:
    cmd = [
        "helm", "template", "t", _CHART,
        "--set", f"domainBroker.chPassword={_CH}",
        "--set", f"keycloak.auth.adminPassword={_KC}",
        "--set", "engineB.enabled=true",
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=str(_REPO), timeout=300)
    rc, stderr_tail = r.returncode, r.stderr[-600:]
    assert rc == 0, stderr_tail
    out = [d for d in yaml.safe_load_all(r.stdout) if isinstance(d, dict)]
    n_docs = len(out)
    assert n_docs, "the render was empty"
    return Docs(out)


def _pod_spec(doc: dict) -> dict:
    spec = doc.get("spec") or {}
    return ((spec.get("template") or {}).get("spec")) or {}


def _touched_part(doc: dict) -> str | None:
    for part, kind in _TOUCHED:
        if doc.get("kind") == kind and part in doc["metadata"]["name"]:
            return part
    return None


def _env_entries(docs: list[dict]):
    """Yield (part, container name, env entry) for each container env of a touched workload."""
    for d in docs:
        part = _touched_part(d)
        if part is None:
            continue
        ps = _pod_spec(d)
        for c in list(ps.get("containers") or []) + list(ps.get("initContainers") or []):
            for e in c.get("env") or []:
                yield part, c.get("name", ""), e


def _secret(docs: list[dict], suffix: str) -> dict:
    for d in docs:
        if d.get("kind") == "Secret" and d["metadata"]["name"].endswith(suffix):
            return d.get("stringData") or {}
    raise AssertionError(f"no Secret ending {suffix}")


def _env(docs: list[dict], part: str, name: str) -> dict:
    hits = [e for p, _c, e in _env_entries(docs) if p == part and e["name"] == name]
    n_hits = len(hits)
    assert n_hits == 1, (part, name, n_hits)
    return hits[0]


def test_every_touched_workload_is_walked(docs):
    walked = {p for p, _c, _e in _env_entries(docs)}
    assert walked == {"domain-broker", "engine-b", "realm-reconcile"}, sorted(walked)


def test_no_env_value_of_a_touched_workload_holds_a_password(docs):
    bad = []
    for part, cname, e in _env_entries(docs):
        v = e.get("value")
        if isinstance(v, str) and (any(s in v for s in _SENTINELS) or _URL_PASSWORD.search(v)):
            bad.append((part, cname, e["name"]))
    assert not bad, bad


def test_the_domain_broker_reads_its_password_by_reference(docs):
    e = _env(docs, "domain-broker", "CH_PASSWORD")
    keys = sorted(e)
    assert "value" not in keys, keys
    ref = e["valueFrom"]["secretKeyRef"]
    assert ref["name"] == "t-secrets" and ref["key"] == "DOMAIN_BROKER_CH_PASSWORD"
    same = _secret(docs, "-secrets")[ref["key"]] == _CH
    assert same


def test_the_realm_reconcile_job_reads_the_admin_password_by_reference(docs):
    e = _env(docs, "realm-reconcile", "KC_ADMIN_PASSWORD")
    keys = sorted(e)
    assert "value" not in keys, keys
    ref = e["valueFrom"]["secretKeyRef"]
    assert ref["name"] == "t-realm-reconcile-bodies" and ref["key"] == "admin-password"
    same = _secret(docs, "-realm-reconcile-bodies")[ref["key"]] == _KC
    assert same


def test_engine_b_sets_no_checkpoint_dsn_and_reads_the_secret(docs):
    names = [e["name"] for p, _c, e in _env_entries(docs) if p == "engine-b"]
    assert "LANGGRAPH_POSTGRES_URI" not in names
    held = sorted(_secret(docs, "-secrets"))
    assert "LANGGRAPH_POSTGRES_URI" in held, held
    dep = next(d for d in docs if d.get("kind") == "Deployment" and d["metadata"]["name"].endswith("engine-b"))
    refs = [x.get("secretRef", {}).get("name") for x in _pod_spec(dep)["containers"][0].get("envFrom") or []]
    assert "t-secrets" in refs


def test_the_url_check_fires_on_a_literal_and_not_on_a_reference():
    assert _URL_PASSWORD.search("postgresql://user:literal@host:5432/db")
    assert not _URL_PASSWORD.search("postgresql://user:$(PASSWORD)@host:5432/db")
    assert not _URL_PASSWORD.search("http://host:8080/path")
