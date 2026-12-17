"""The sandbox turns re-runs on and off together with cortex's `answerControls`, and never turns re-runs on without it.

#765 set two values in `values-sandbox.yaml`: `cortexBff.rerun.enabled: true`, and
`answerControls` in `cortexUi.env.VITE_FEATURES`. They went on together, in one roll. The re-run is
the server half of the controls that cortex draws, and the values file says it is "never ahead of"
`answerControls`.

2026-12-14 (Chris, with the architect): for 0.4.102 both went off together (#817), because cortex
found the controls were not connected. 2026-12-17 (the architect's 0.4.103 order): both come back
on together with cortex-ui 0.4.12, which connects them. Test 1 is the state ordered for 0.4.103.

This file renders `templates/frontend.yaml` with the chart's committed values files and reads
the two env values the pods actually receive. It does not read the values literals. It asserts:

1. In the sandbox render, cortex-bff's `IAGENT_RERUN_ENABLED` is "true", and cortex-ui's
   `VITE_FEATURES` has `answerControls`: the state ordered for 0.4.103.
2. In every committed values profile, re-runs are never on without `answerControls`.
   Showing the controls with re-runs off is allowed; it is the safe direction.
3. A control: the sandbox rendered with `answerControls` dropped (re-runs left on) is exactly the
   combination test 2 refuses, so test 2 is not passing because it never sees re-runs on.

Mutants, each of which this file fails:
- M1: the sandbox's `rerun.enabled` true -> false fails tests 1 and 3.
- M2: `answerControls` dropped from the sandbox's `VITE_FEATURES` alone fails tests 1 and 2.
"""
from __future__ import annotations

import pathlib
import shutil
import subprocess

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
CHART = ROOT / "helm" / "invincible-agent"
SANDBOX = CHART / "values-sandbox.yaml"
REHEARSAL = CHART / "values-sandbox-litellm-rehearsal.yaml"

#: Every committed values profile, as the files that are layered to make it. The rehearsal
#: overlay is layered on top of the sandbox file, as its own header says.
PROFILES = {
    "base": (),
    "sandbox": (SANDBOX,),
    "sandbox+litellm-rehearsal": (SANDBOX, REHEARSAL),
}


def _envs(files: tuple, extra: tuple = ()) -> dict:
    """{container name: {env name: value}} for the two frontend Deployments, as rendered."""
    if shutil.which("helm") is None:
        pytest.skip("helm not installed")
    cmd = ["helm", "template", "t", str(CHART), "--show-only", "templates/frontend.yaml"]
    for f in files:
        cmd += ["-f", str(f)]
    cmd += list(extra)
    r = subprocess.run(cmd, capture_output=True, text=True, cwd=str(ROOT), timeout=300)
    assert r.returncode == 0, f"helm template failed: {r.stderr[-300:]}"
    out: dict = {}
    for doc in yaml.safe_load_all(r.stdout):
        if not doc or doc.get("kind") != "Deployment":
            continue
        for c in doc["spec"]["template"]["spec"]["containers"]:
            out[c["name"]] = {e["name"]: str(e.get("value", "")) for e in c.get("env") or []}
    return out


def _features(envs: dict) -> list:
    return [f.strip() for f in envs.get("cortex-ui", {}).get("VITE_FEATURES", "").split(",") if f.strip()]


def _rerun_on(envs: dict) -> bool:
    return envs.get("cortex-bff", {}).get("IAGENT_RERUN_ENABLED") == "true"


def test_the_sandbox_renders_re_runs_and_answer_controls_on():
    envs = _envs((SANDBOX,))
    assert "cortex-bff" in envs, "the sandbox render has no cortex-bff container"
    assert "cortex-ui" in envs, "the sandbox render has no cortex-ui container"
    assert _rerun_on(envs), "re-runs are off in the sandbox render; 0.4.103 has them on"
    assert "answerControls" in _features(envs), (
        "answerControls is not in the sandbox's VITE_FEATURES; 0.4.103 has it on")


@pytest.mark.parametrize("profile", sorted(PROFILES))
def test_re_runs_are_never_on_without_answer_controls(profile):
    envs = _envs(PROFILES[profile])
    if _rerun_on(envs):
        assert "answerControls" in _features(envs), (
            f"{profile}: re-runs are on but cortex-ui has no answerControls")


def test_control_the_rule_fails_when_answer_controls_is_dropped():
    """Without this control, test 2 could pass because it never sees re-runs on without the
    controls. Render the sandbox with `answerControls` dropped: re-runs must still read as on, and
    the features must lack it, which is exactly the combination test 2 refuses."""
    envs = _envs((SANDBOX,))
    kept = [f for f in _features(envs) if f != "answerControls"]
    mutated = _envs((SANDBOX,), ("--set-string", "cortexUi.env.VITE_FEATURES=" + "\\,".join(kept)))
    assert _rerun_on(mutated)
    assert "answerControls" not in _features(mutated)
