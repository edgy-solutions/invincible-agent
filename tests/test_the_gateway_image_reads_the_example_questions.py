"""The cortex-bff image must read the example questions. `GET /example_questions` loads
`agent_fleet/<engine>/examples.yaml` through `iagent.example_questions`, so the probe runs in a
subprocess that may import only what the root package's plain dependencies reach (the same closure
`test_the_gateway_image_reads_the_askable_list.py` holds), and the cortex-bff build context must be
the whole repo so the files are in the image. No network, no cluster.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

import yaml

from tests.test_the_gateway_image_reads_the_askable_list import (
    ROOT, _image_closure, _not_in_the_image)

_PROBE = r"""
import importlib.abc, json, sys
root, blocked = {root!r}, frozenset({blocked!r})
sys.path[:0] = [root, root + "/src", root + "/baml_shared"]
class _B(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name.partition(".")[0] in blocked:
            raise ModuleNotFoundError(f"No module named {{name!r}}", name=name)
sys.meta_path.insert(0, _B())
from src.iagent import example_questions
r = example_questions.load()
print("PROBE " + json.dumps([r.composed, len(r.examples), r.invalid]))
"""


def test_what_the_image_installs_reads_finances_five():
    code = _PROBE.format(root=ROOT.as_posix(), blocked=_not_in_the_image(_image_closure()))
    env = {"SYSTEMROOT": os.environ.get("SYSTEMROOT", ""), "PATH": os.environ.get("PATH", ""),
           "TEMP": os.environ.get("TEMP", "")}
    p = subprocess.run([sys.executable, "-I", "-c", code], env=env, capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=300)
    lines = [ln for ln in p.stdout.splitlines() if ln.startswith("PROBE ")]
    assert len(lines) == 1, f"the probe did not report (rc {p.returncode}): {p.stderr[-1500:]}"
    composed, n, invalid = json.loads(lines[0][len("PROBE "):])
    assert composed is True and n >= 5 and invalid == [], lines[0]


def test_the_cortex_bff_image_is_built_from_the_whole_repo():
    wf = yaml.safe_load((ROOT / ".github" / "workflows" / "build-containers.yml")
                        .read_text(encoding="utf-8"))
    rows = [r for job in wf["jobs"].values()
            for r in job.get("strategy", {}).get("matrix", {}).get("include", [])
            if r.get("service") == "cortex-bff"]
    assert len(rows) == 1 and rows[0]["path"] == ".", rows
