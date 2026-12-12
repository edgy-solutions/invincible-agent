"""The BFF's per-person re-run limit is a chart key with a template default of 2.

`cortexBff.rerun.perPersonLimit` is not in values.yaml: the template carries the default, so an
unset key renders "2" and a set one renders as given. Renders stay in memory.
"""
from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

_CHART = Path(__file__).resolve().parent.parent / "helm" / "invincible-agent"
_VAR = "IAGENT_RERUN_PER_PERSON_LIMIT"

pytestmark = pytest.mark.skipif(shutil.which("helm") is None, reason="helm not installed")


def _bff_values(*args: str) -> list:
    r = subprocess.run(["helm", "template", "t", str(_CHART), *args],
                       capture_output=True, text=True, encoding="utf-8", timeout=300)
    assert r.returncode == 0, f"helm template failed:\n{r.stderr[-1500:]}"
    deps = [d for d in yaml.safe_load_all(r.stdout)
            if d and d["kind"] == "Deployment" and d["metadata"]["name"].endswith("-cortex-bff")]
    assert len(deps) == 1
    return [e.get("value") for c in deps[0]["spec"]["template"]["spec"]["containers"]
            for e in (c.get("env") or []) if e["name"] == _VAR]


def test_the_default_is_two_without_a_values_key():
    assert _bff_values() == ["2"]


def test_a_set_limit_is_rendered_as_given():
    assert _bff_values("--set", "cortexBff.rerun.perPersonLimit=5") == ["5"]
