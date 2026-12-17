"""Extra environment set in values reaches the one container it names, and nothing is added without it.

Weaviate, Fuseki, Keycloak and the two Dagster processes had settings that existed only on the
cluster, because their templates had no place for one. 0.4.101 gave each a place. These tests hold
both halves: what is set renders on the right container, as a string, and an empty map or an unset
number renders no entry at all.

Run: uv run --frozen pytest tests/test_extra_environment_reaches_its_container_chart.py -v
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

_REPO = Path(__file__).resolve().parents[1]
_CHART = "helm/invincible-agent"

pytestmark = pytest.mark.skipif(shutil.which("helm") is None, reason="helm not installed")


def _env(*args: str) -> dict[tuple[str, str], list[dict]]:
    """Every container's env list, by (workload, container)."""
    r = subprocess.run(
        ["helm", "template", "t", _CHART, *args],
        capture_output=True, text=True, encoding="utf-8", cwd=str(_REPO), timeout=300,
    )
    assert r.returncode == 0, r.stderr[-700:]
    found = {}
    for doc in yaml.safe_load_all(r.stdout):
        if doc and doc["kind"] in ("Deployment", "StatefulSet"):
            for c in doc["spec"]["template"]["spec"]["containers"]:
                found[(doc["metadata"]["name"], c["name"])] = c.get("env") or []
    assert found, "no workload rendered"
    return found


@pytest.fixture(scope="module")
def bare() -> dict[tuple[str, str], list[dict]]:
    return _env()


# (the value to set, the name that must appear, the containers it must appear on)
_PLACES = [
    ("weaviate.env.PROBE_SETTING", "PROBE_SETTING", {("t-weaviate", "weaviate")}),
    ("fuseki.env.PROBE_SETTING", "PROBE_SETTING", {("t-fuseki", "fuseki")}),
    ("keycloak.env.PROBE_SETTING", "PROBE_SETTING", {("t-keycloak", "keycloak")}),
    (
        "dagster.grpcTimeoutSeconds",
        "DAGSTER_GRPC_TIMEOUT_SECONDS",
        {("t-dagster-webserver", "webserver"), ("t-dagster-daemon", "daemon")},
    ),
]


@pytest.mark.parametrize("key, name, where", _PLACES, ids=[p[0] for p in _PLACES])
def test_a_set_value_renders_on_its_container_and_nowhere_else(bare, key, name, where):
    # --set reads 180 as a number, so this also holds the quoting: Kubernetes refuses a bare number.
    rendered = _env("--set", f"{key}=180")
    carrying = {w: [e for e in env if e["name"] == name] for w, env in rendered.items()}
    assert {w for w, entries in carrying.items() if entries} == where
    for w in where:
        assert carrying[w] == [{"name": name, "value": "180"}]
        assert [e for e in rendered[w] if e["name"] != name] == bare[w]


@pytest.mark.parametrize("key, name, where", _PLACES, ids=[p[0] for p in _PLACES])
def test_an_unset_value_renders_no_entry(bare, key, name, where):
    assert where <= set(bare), "the container this is about did not render"
    assert all(e["name"] != name for env in bare.values() for e in env)


def test_no_container_is_given_one_name_twice():
    """A name a template already writes must not be written again from the map: the last one wins."""
    sandbox = _env("-f", f"{_CHART}/values-sandbox.yaml")
    twice = {
        w: sorted({e["name"] for e in env if [x["name"] for x in env].count(e["name"]) > 1})
        for w, env in sandbox.items()
    }
    assert {w: names for w, names in twice.items() if names} == {}
