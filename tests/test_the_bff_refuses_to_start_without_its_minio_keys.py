"""The BFF takes its document store's key pair from configuration, and refuses to start without it.

Architect, 2026-11-28: "Remove the retired MinIO pair from `src/iagent/gateway.py` ... A credential
literal in source is the same defect saf is removing from the chart. Take the value from
configuration and refuse to start without it."

Run: uv run pytest tests/test_the_bff_refuses_to_start_without_its_minio_keys.py -q
"""
from __future__ import annotations

import ast
import asyncio
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from iagent import gateway as gw

_NAMES = ("MINIO_ACCESS_KEY", "MINIO_SECRET_KEY")
_SRC = Path(gw.__file__).read_text(encoding="utf-8")


class _PastTheCheck(Exception):
    pass


def _start(monkeypatch, values):
    async def boom():
        raise _PastTheCheck()

    monkeypatch.setattr(gw, "init_db", boom)
    for name, value in zip(_NAMES, values):
        if value is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, value)

    async def go():
        async with gw.lifespan(gw.app):
            pass

    asyncio.run(go())


@pytest.mark.parametrize("values,missing", [
    ((None, None), "MINIO_ACCESS_KEY and MINIO_SECRET_KEY"),
    (("", ""), "MINIO_ACCESS_KEY and MINIO_SECRET_KEY"),
    (("set-access", None), "MINIO_SECRET_KEY"), (("set-access", "  "), "MINIO_SECRET_KEY"),
    ((None, "set-secret"), "MINIO_ACCESS_KEY"), (("", "set-secret"), "MINIO_ACCESS_KEY")])
def test_a_start_without_both_is_refused_by_name(monkeypatch, values, missing):
    with pytest.raises(RuntimeError) as caught:
        _start(monkeypatch, values)
    text = str(caught.value)
    assert text.startswith(f"{missing} must be set")
    assert "set-access" not in text and "set-secret" not in text


def test_control_a_start_with_both_goes_on(monkeypatch):
    with pytest.raises(_PastTheCheck):
        _start(monkeypatch, ("set-access", "set-secret"))


@pytest.mark.parametrize("name", _NAMES)
def test_the_gateway_holds_no_default_for_either_key(name):
    """One read, and the constant is that read and nothing else: no default, no `or "..."` behind it."""
    tree = ast.parse(_SRC)
    reads = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and ast.unparse(n.func) == "os.getenv"
             and ast.unparse(n.args[0]) == repr(name)]
    (bound,) = [n.value for n in tree.body if isinstance(n, ast.Assign)
                and [ast.unparse(x) for x in n.targets] == [f"_{name}"]]
    assert ast.unparse(bound) == f"os.getenv({name!r}, '')"
    assert reads == [bound]


# The chart gives cortex-bff both names without an overlay naming them. Rendered from the BASE values.
_REPO = Path(__file__).resolve().parents[1]
_CHART = _REPO / "helm" / "invincible-agent"
_FROM_PAIR = {"MINIO_ACCESS_KEY": "render-only-minioBucketInit-accessKey",
              "MINIO_SECRET_KEY": "render-only-minioBucketInit-secretKey"}


def _rendered(tmp_path, monkeypatch, *, values=None):
    """cortex-bff's own env for the two names, and the render itself."""
    monkeypatch.setenv("IAGENT_NO_RENDER_OVERLAY", "1")
    cmd = ["helm", "template", "t", str(_CHART), "-f", str(_REPO / "scripts" / "values-render-placeholders.yaml"),
           "--show-only", "templates/frontend.yaml"]
    if values is not None:
        (tmp_path / "v.yaml").write_text(yaml.safe_dump(values), encoding="utf-8")
        cmd += ["-f", str(tmp_path / "v.yaml")]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    pods = [d for d in yaml.safe_load_all(r.stdout) if isinstance(d, dict) and d["kind"] == "Deployment"]
    containers = [c for d in pods for c in d["spec"]["template"]["spec"]["containers"] if c["name"] == "cortex-bff"]
    assert len(containers) == (1 if r.returncode == 0 else 0)
    return r, {e["name"]: e["value"] for c in containers for e in c["env"] if e["name"] in _NAMES}


_helm = pytest.mark.skipif(shutil.which("helm") is None, reason="helm not installed")


@_helm
def test_the_base_chart_gives_the_bff_both_names_from_the_one_pair(tmp_path, monkeypatch):
    r, env = _rendered(tmp_path, monkeypatch)
    assert r.returncode == 0, r.stderr[-400:]
    assert env == _FROM_PAIR


@_helm
def test_the_bffs_own_value_wins(tmp_path, monkeypatch):
    r, env = _rendered(tmp_path, monkeypatch, values={
        "cortexBff": {"env": {"MINIO_ACCESS_KEY": "its-own"}},
        "agentFleet": {"env": {"MINIO_ACCESS_KEY": "the-fleets"}}})
    assert r.returncode == 0, r.stderr[-400:]
    assert env == {**_FROM_PAIR, "MINIO_ACCESS_KEY": "its-own"}


@_helm
@pytest.mark.parametrize("source", ["env", "secrets"])
@pytest.mark.parametrize("name", _NAMES)
def test_a_value_the_fleet_sets_is_not_hidden_by_the_pair(tmp_path, monkeypatch, name, source):
    """It reaches the pod through envFrom (the configmap, the release Secret), which a container env
    would beat."""
    r, env = _rendered(tmp_path, monkeypatch, values={"agentFleet": {source: {name: "the-fleets"}}})
    assert r.returncode == 0, r.stderr[-400:]
    assert env == {n: v for n, v in _FROM_PAIR.items() if n != name}


@_helm
def test_the_fleets_secret_stands_where_its_env_is_left_empty(tmp_path, monkeypatch):
    """The sandbox's shape: agentFleet.env declares both names empty."""
    r, env = _rendered(tmp_path, monkeypatch, values={"agentFleet": {
        "env": {n: "" for n in _NAMES}, "secrets": {n: "the-fleets" for n in _NAMES}}})
    assert r.returncode == 0, r.stderr[-400:]
    assert env == {}


@_helm
def test_an_empty_fleet_secret_beats_the_fleets_env_so_the_pair_is_used(tmp_path, monkeypatch):
    """envFrom takes the Secret last, so the env's value never reaches the pod."""
    r, env = _rendered(tmp_path, monkeypatch, values={"agentFleet": {
        "env": {n: "the-fleets" for n in _NAMES}, "secrets": {n: "" for n in _NAMES}}})
    assert r.returncode == 0, r.stderr[-400:]
    assert env == _FROM_PAIR


@_helm
def test_the_bff_takes_the_fleets_secret_after_its_configmap(tmp_path, monkeypatch):
    r, _ = _rendered(tmp_path, monkeypatch)
    (bff,) = [c for d in yaml.safe_load_all(r.stdout) if isinstance(d, dict) and d["kind"] == "Deployment"
              for c in d["spec"]["template"]["spec"]["containers"] if c["name"] == "cortex-bff"]
    assert [next(iter(s)) for s in bff["envFrom"]] == ["configMapRef", "secretRef"]


@_helm
def test_an_empty_fleet_value_is_not_a_value(tmp_path, monkeypatch):
    r, env = _rendered(tmp_path, monkeypatch, values={"agentFleet": {"env": {n: "" for n in _NAMES}}})
    assert r.returncode == 0, r.stderr[-400:]
    assert env == _FROM_PAIR
