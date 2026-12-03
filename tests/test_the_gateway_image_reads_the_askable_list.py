"""The cortex-bff image must be able to import engine-fin's `main`, or three of its answers fail.

`GET /askable_measures` and `GET /menu_blocks` load the declared measures through engine-fin's own
loader, and the board export splits its answers by engine-fin's `VERB_TO_FN`. All three import
`agent_fleet.finance_agent.main`, which loads the CDRL export profiles at import, and a profile opens
its .xlsx and .docx template. The image installs the root `[project].dependencies` and no extras
(`tests/perf/test_root_images_ship_the_leaf.py` holds that premise), while a development venv has the
extras. So the probe here runs in a subprocess that may import only what the root package's plain
dependencies reach in `uv.lock`, with the overlay directories `values-sandbox.yaml` sets.

No network, no cluster.
"""
from __future__ import annotations

import importlib.metadata as md
import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

import pytest
import yaml
from packaging.markers import Marker
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[1]
VALUES = ROOT / "helm" / "invincible-agent" / "values-sandbox.yaml"
MEASURES = "MEASURE_VERB_OVERLAY_DIRS"
PROFILES = "FIN_EXPORT_PROFILE_OVERLAY_DIRS"


def _image_closure() -> set[str]:
    """The distributions the image installs: the root's plain dependencies, and all they reach. Markers
    are read for this host, so a package only Windows needs is not blocked on Windows."""
    lock = tomllib.loads((ROOT / "uv.lock").read_text(encoding="utf-8"))
    packages: dict[str, list[dict]] = {}
    for p in lock["package"]:
        packages.setdefault(canonicalize_name(p["name"]), []).append(p)
    name = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["name"]
    root = canonicalize_name(name)
    seen: set[tuple[str, str]] = set()
    todo = [(root, "")]
    while todo:
        item = todo.pop()
        if item in seen:
            continue
        seen.add(item)
        dist, extra = item
        for p in packages.get(dist, []):
            deps = p.get("optional-dependencies", {}).get(extra, []) if extra else p.get("dependencies", [])
            for d in deps:
                if "marker" in d and not Marker(d["marker"]).evaluate():
                    continue
                child = canonicalize_name(d["name"])
                todo += [(child, "")] + [(child, e) for e in d.get("extra", [])]
    return {dist for dist, _ in seen} - {root}


def _not_in_the_image(closure: set[str]) -> list[str]:
    """The top-level modules of this venv that only distributions outside the image's closure ship."""
    installed = md.packages_distributions()
    return sorted(m for m, dists in installed.items()
                  if m.isidentifier() and m not in ("iagent", "agent_fleet", "src")
                  and not {canonicalize_name(d) for d in dists} & closure)


def _overlay_env() -> dict[str, str]:
    """Every `*_OVERLAY_DIRS` of the sandbox's shared env, with the image's `/app` read as this tree."""
    env = yaml.safe_load(VALUES.read_text(encoding="utf-8"))["agentFleet"]["env"]
    out = {}
    for key, value in env.items():
        if key.endswith("_OVERLAY_DIRS") and value:
            dirs = [ROOT / d.removeprefix("/app/") for d in str(value).split(":")]
            out[key] = os.pathsep.join(str(d) for d in dirs)
    return out


_PROBE = r"""
import importlib.abc, json, sys
root, blocked = {root!r}, frozenset({blocked!r})
sys.path[:0] = [root, root + "/src", root + "/baml_shared"]
class _B(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name.partition(".")[0] in blocked:
            raise ModuleNotFoundError(f"No module named {{name!r}}", name=name)
sys.meta_path.insert(0, _B())
from src.iagent import menu_blocks
a, b = menu_blocks.askable(), menu_blocks.compose()
out = {{"askable": [a.composed, len(a.measures), a.invalid], "blocks": [b.composed, len(b.blocks), b.invalid]}}
try:
    from agent_fleet.finance_agent.main import VERB_TO_FN
    out["main"] = len(VERB_TO_FN)
except Exception as exc:
    out["main"] = f"{{type(exc).__name__}}: {{exc}}"
print("PROBE " + json.dumps(out))
"""


def _probe(blocked: list[str]) -> dict:
    code = _PROBE.format(root=ROOT.as_posix(), blocked=blocked)
    env = {**_overlay_env(), "SYSTEMROOT": os.environ.get("SYSTEMROOT", ""),
           "PATH": os.environ.get("PATH", ""), "TEMP": os.environ.get("TEMP", "")}
    p = subprocess.run([sys.executable, "-I", "-c", code], env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=300)
    lines = [ln for ln in p.stdout.splitlines() if ln.startswith("PROBE ")]
    assert len(lines) == 1, f"the probe did not report (rc {p.returncode}): {p.stderr[-1500:]}"
    return json.loads(lines[0][len("PROBE "):])


def test_the_sandbox_sets_the_two_directories_the_probe_needs():
    env = _overlay_env()
    for key in (MEASURES, PROFILES):
        dirs = [Path(d) for d in env[key].split(os.pathsep)]
        assert dirs and all(any(d.glob("*.yaml")) for d in dirs), f"{key}: a directory holds no row"


def test_what_the_image_installs_reads_the_list_the_menu_and_the_export_split():
    out = _probe(_not_in_the_image(_image_closure()))
    assert out["askable"][0] is True and out["askable"][1] > 0 and out["askable"][2] == [], out
    assert out["blocks"][0] is True and out["blocks"][1] > 0 and out["blocks"][2] == [], out
    assert isinstance(out["main"], int) and out["main"] > 0, out


@pytest.mark.parametrize("module", ["openpyxl", "docx"])
def test_control_the_probe_fails_without_either_template_library(module):
    out = _probe([*_not_in_the_image(_image_closure()), module])
    assert out["askable"][0] is False and out["blocks"][0] is False, out
    assert module in out["main"], out


def test_control_the_closure_leaves_out_what_only_an_extra_or_the_dev_group_declares():
    closure = _image_closure()
    assert {"dagster", "fastapi", "pydantic", "polars"} <= closure
    assert not {"pytest", "smolagents", "swarms"} & closure
    assert {"pytest", "smolagents"} <= set(_not_in_the_image(closure)), (
        "this venv lacks the extras or the closure is too wide: the probe would block nothing")
