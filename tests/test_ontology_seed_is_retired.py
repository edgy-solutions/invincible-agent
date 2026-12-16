"""The ontologySeed helm Job is retired; the prime loads mro_extension instead.

The seed Job (hook weight 15) rewrote, and re-embedded, three mro_extension classes that the
prime already ingests: ``CANONICAL_TTL_MANIFEST`` carries an ``mro_extension`` entry (domain
MAINTENANCE). Its header said mro_extension "is not in the prime ingest set"; that stopped being
true, so the Job only duplicated the prime's work on every install and upgrade.

THIS SEAL HOLDS FOUR THINGS.
  * The template and the script are gone.
  * Nothing under ``helm/`` or ``scripts/`` (CHANGELOG excepted: it is history) and no runbook
    still names the job -- a chart key nobody renders is a key someone will flip on.
  * The replacement path is real: one manifest entry, and the TTL declares all three classes.
  * ``helm template`` renders no seed Job, with the sandbox overlay and with every workload on.

The needles are built from parts so this file does not name what it forbids.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

_REPO = Path(__file__).resolve().parents[1]
_CHART = _REPO / "helm" / "invincible-agent"

_NEEDLES = ("ontology" + "Seed", "ontology" + "-seed", "seed_mro_extension" + "_runtime")
_CLASSES = ("TechnicalManual", "Diagram", "ProcedureStep")


def mentions_retired_seed(text: str) -> list[str]:
    """The needles found in ``text``; empty means clean. A function so a control can feed it."""
    return [n for n in _NEEDLES if n in text]


def _tracked() -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=_REPO, capture_output=True, text=True, check=True).stdout
    return [p for p in out.split("\0") if p]


def _scanned_files() -> list[str]:
    files = []
    for p in _tracked():
        if p.endswith("CHANGELOG.md"):
            continue
        if p.startswith(("helm/", "scripts/")) or (p.startswith("docs/runbooks/") and p.endswith(".md")):
            if (_REPO / p).is_file():
                files.append(p)
    return files


def test_the_template_and_the_script_are_gone():
    assert not (_CHART / "templates" / ("ontology" + "-seed-job.yaml")).exists()
    assert not (_REPO / "scripts" / ("seed_mro_extension" + "_runtime.py")).exists()


def test_the_scan_population_is_not_empty():
    files = _scanned_files()
    assert "helm/invincible-agent/values.yaml" in files and "scripts/values-every-workload.yaml" in files
    assert any(f.startswith("docs/runbooks/") for f in files)


def test_nothing_in_helm_scripts_or_runbooks_names_the_retired_seed():
    hits = {}
    for f in _scanned_files():
        found = mentions_retired_seed((_REPO / f).read_text(encoding="utf-8", errors="replace"))
        if found:
            hits[f] = found
    assert not hits, f"the retired seed Job is still named: {hits}"


def test_control_the_mention_check_fires_on_a_synthetic_text():
    assert mentions_retired_seed("ontology" + "Seed:\n  enabled: true\n") == ["ontology" + "Seed"]
    assert mentions_retired_seed("templates/ontology" + "-seed-job.yaml")
    assert mentions_retired_seed("python scripts/seed_mro_extension" + "_runtime.py")
    assert mentions_retired_seed("primeSubstrate:\n  enabled: true\n") == []


def test_the_prime_manifest_carries_mro_extension_once_in_maintenance():
    if str(_REPO / "setup") not in sys.path:
        sys.path.insert(0, str(_REPO / "setup"))
    import prime_databases

    entries = [e for e in prime_databases.CANONICAL_TTL_MANIFEST if e.get("name") == "mro_extension"]
    assert len(entries) == 1, entries
    assert entries[0]["domain"] == "MAINTENANCE"
    assert entries[0]["path"] == "ontologies/mro_extension.ttl"


@pytest.mark.parametrize("cls", _CLASSES)
def test_the_ttl_declares_each_class_the_seed_used_to_write(cls):
    ttl = (_REPO / "setup" / "ontologies" / "mro_extension.ttl").read_text(encoding="utf-8")
    assert re.search(rf"^mro:{cls}\s+a\s+owl:Class\b", ttl, re.M), f"mro:{cls} is not declared as owl:Class"


@pytest.mark.skipif(shutil.which("helm") is None, reason="helm not installed")
@pytest.mark.parametrize("values", ["helm/invincible-agent/values-sandbox.yaml", "scripts/values-every-workload.yaml"])
def test_helm_renders_no_seed_job(values):
    r = subprocess.run(["helm", "template", "r", str(_CHART), "-f", str(_REPO / values)],
                       capture_output=True, text=True, cwd=str(_REPO), timeout=300)
    assert r.returncode == 0, f"helm template failed:\n{r.stderr[-700:]}"
    names = [(d.get("kind"), d.get("metadata", {}).get("name", "")) for d in yaml.safe_load_all(r.stdout) if d]
    assert names, "the render was empty"
    bad = [n for n in names if n[0] == "Job" and "ontology" + "-seed" in n[1]]
    assert not bad, bad
