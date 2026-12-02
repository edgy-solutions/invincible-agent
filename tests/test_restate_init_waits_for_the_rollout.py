"""restate-init registers an engine only after that engine's rollout has COMPLETED.

On the 0.4.94 roll (revision 246) the hook registered engines A and E from OLD pods: Helm does not wait
for rollouts before a post-upgrade hook, so the old pod answered /health and Restate's discovery, and
was killed seconds later. The new service definitions were not in effect until a hand re-registration.

Two halves: the rendered Job (every registered engine is waited for, under a minimal Role), and the
shell file that does the waiting (kubectl-rollout-status semantics, run here against fixture JSON).
"""
from __future__ import annotations

import json
import os
import re
import shutil
import stat
import subprocess
from pathlib import Path

import pytest
import yaml

_REPO = Path(__file__).resolve().parents[1]
_CHART = _REPO / "helm" / "invincible-agent"
_SANDBOX = _CHART / "values-sandbox.yaml"
_SCRIPT = _CHART / "files" / "restate-init" / "wait-rollout.sh"

_needs_helm = pytest.mark.skipif(shutil.which("helm") is None, reason="helm not installed")


def _render(*extra: str) -> list[dict]:
    # never a *.secret.yaml: only the committed sandbox values (conftest adds the render placeholders)
    cmd = ["helm", "template", "t", str(_CHART), "-f", str(_SANDBOX), *extra]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert r.returncode == 0, f"helm template failed:\n{r.stderr[-1500:]}"
    return [d for d in yaml.safe_load_all(r.stdout) if isinstance(d, dict)]


def _job(docs: list[dict]) -> dict:
    jobs = [d for d in docs if d["kind"] == "Job" and d["metadata"]["name"] == "t-restate-init"]
    assert len(jobs) == 1
    return jobs[0]


def _pod(job: dict) -> dict:
    return job["spec"]["template"]["spec"]


def _waited(job: dict) -> list[str]:
    script = _pod(job)["initContainers"][0]["command"][2]
    return re.findall(r"wait-rollout\.sh (\S+)", script)


def _registered(job: dict) -> list[str]:
    script = _pod(job)["containers"][0]["command"][2]
    # the host's first label is the Service name, which is also the Deployment's name
    return re.findall(r'"uri": "http://([^.:]+)[.:]', script)


@pytest.fixture(scope="module")
def on() -> list[dict]:
    return _render()


@pytest.fixture(scope="module")
def off() -> list[dict]:
    return _render("--set", "restateInit.waitForRollout=false")


# ── the rendered Job ─────────────────────────────────────────────────────────────────────────
@_needs_helm
def test_the_job_waits_for_every_engine_it_registers(on):
    job = _job(on)
    registered = _registered(job)
    assert len(registered) >= 5, registered  # a population of five: a, e, data-analyst, w, supervisor
    assert sorted(_waited(job)) == sorted(registered)


@_needs_helm
def test_every_waited_name_is_a_rendered_deployment(on):
    deployments = {d["metadata"]["name"] for d in on if d["kind"] == "Deployment"}
    missing = set(_waited(_job(on))) - deployments
    assert not missing, f"waits for a Deployment the chart does not render: {sorted(missing)}"


@_needs_helm
def test_the_job_pod_uses_the_new_service_account_and_mounts_the_script(on):
    pod = _pod(_job(on))
    assert pod["serviceAccountName"] == "t-restate-init"
    assert {d["metadata"]["name"] for d in on if d["kind"] == "ServiceAccount"} >= {"t-restate-init"}
    init = pod["initContainers"][0]
    assert init["volumeMounts"][0]["mountPath"] == "/restate-init"
    vol = pod["volumes"][0]
    cm = {d["metadata"]["name"]: d for d in on if d["kind"] == "ConfigMap"}[vol["configMap"]["name"]]
    assert cm["data"]["wait-rollout.sh"] == _SCRIPT.read_text(encoding="utf-8")
    assert {"name": "NAMESPACE", "value": "default"} in init["env"]


@_needs_helm
def test_the_role_grants_get_on_deployments_and_nothing_else(on):
    role = next(d for d in on if d["kind"] == "Role" and d["metadata"]["name"] == "t-restate-init")
    assert role["rules"] == [{"apiGroups": ["apps"], "resources": ["deployments"], "verbs": ["get"]}]
    rb = next(d for d in on if d["kind"] == "RoleBinding" and d["metadata"]["name"] == "t-restate-init")
    assert rb["roleRef"]["name"] == "t-restate-init"
    assert [s["name"] for s in rb["subjects"]] == ["t-restate-init"]
    # normal resources: not hooks
    for d in (role, rb):
        assert "helm.sh/hook" not in (d["metadata"].get("annotations") or {})


@_needs_helm
def test_a_disabled_engine_is_neither_waited_for_nor_registered_by_a_wait(on):
    docs = _render("--set", "engineW.enabled=false")
    assert "t-engine-w" not in _waited(_job(docs))
    assert "t-engine-a" in _waited(_job(docs))


@_needs_helm
def test_switched_off_the_job_is_what_it_was(off):
    job = _job(off)
    pod = _pod(job)
    assert "serviceAccountName" not in pod
    assert "volumes" not in pod
    for c in pod["initContainers"] + pod["containers"]:
        assert "volumeMounts" not in c and "env" not in c
    assert _waited(job) == []
    names = {(d["kind"], d["metadata"]["name"]) for d in off}
    assert not {n for n in names if n[1] in ("t-restate-init", "t-restate-init-scripts") and n[0] != "Job"}


# ── the shell file ───────────────────────────────────────────────────────────────────────────
def _sh() -> str:
    for cand in (shutil.which("sh"), r"C:\Program Files\Git\usr\bin\sh.exe", r"C:\Program Files\Git\bin\sh.exe"):
        if cand and Path(cand).exists():
            return cand
    pytest.skip("no sh")


def _deployment(gen=3, obs=3, spec=2, upd=2, rep=2, avail=2) -> dict:
    status = {"observedGeneration": obs, "replicas": rep, "updatedReplicas": upd,
              "conditions": [{"type": "Available", "status": "True"}]}
    if avail is not None:
        status["availableReplicas"] = avail
    return {"apiVersion": "apps/v1", "kind": "Deployment",
            "metadata": {"name": "t-engine-a", "generation": gen, "annotations": {"note": "a b"}},
            "spec": {"replicas": spec, "strategy": {"rollingUpdate": {"maxSurge": 1}}},
            "status": status}


_CASES = {
    "mid_rollout": (_deployment(upd=1, rep=3, avail=2), False),
    "old_pods_still_present": (_deployment(upd=2, rep=3, avail=2), False),
    "stale_observed_generation": (_deployment(gen=4, obs=3), False),
    "no_available_replicas_key": (_deployment(avail=None), False),
    "complete_compact": (_deployment(), True),
    "complete_pretty": (_deployment(), True),
}


def _run_once(tmp_path: Path, name: str, doc: dict, pretty: bool) -> subprocess.CompletedProcess:
    fx = tmp_path / f"{name}.json"
    fx.write_text(json.dumps(doc, indent=2) if pretty else json.dumps(doc, separators=(",", ":")), encoding="utf-8")
    bin_dir = tmp_path / f"bin-{name}"
    bin_dir.mkdir()
    stub = bin_dir / "curl"
    stub.write_text(f'#!/bin/sh\ncat "{fx.as_posix()}"\n', encoding="utf-8", newline="\n")
    stub.chmod(stub.stat().st_mode | stat.S_IEXEC)
    sa = tmp_path / f"sa-{name}"
    sa.mkdir()
    (sa / "token").write_text("not-a-real-token-zzz", encoding="utf-8")
    (sa / "ca.crt").write_text("x", encoding="utf-8")
    env = {**os.environ, "PATH": f"{bin_dir.as_posix()}{os.pathsep}{os.environ['PATH']}",
           "SA_DIR": sa.as_posix(), "NAMESPACE": "default"}
    return subprocess.run([_sh(), _SCRIPT.as_posix(), "--once", "t-engine-a"], env=env,
                          capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize("name", sorted(_CASES))
def test_the_script_returns_done_only_for_a_completed_rollout(tmp_path, name):
    doc, done = _CASES[name]
    r = _run_once(tmp_path, name, doc, pretty=name.endswith("pretty"))
    assert (r.returncode == 0) == done, (name, r.returncode, r.stdout, r.stderr)
    assert "t-engine-a" in r.stdout
    assert "not-a-real-token" not in r.stdout + r.stderr  # the token is never printed


def test_the_script_names_the_four_numbers(tmp_path):
    doc, _ = _CASES["old_pods_still_present"]
    r = _run_once(tmp_path, "numbers", doc, pretty=False)
    assert "generation=3 observed=3 desired=2 updated=2 total=3 available=2" in r.stdout
