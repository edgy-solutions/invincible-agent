"""THE OVERLAY SEED DERIVES docpage_readers.yaml; IT NEVER COPIES THE IMAGE'S.

grant_sync's CLI reads docpage_readers.yaml beside the asset-grants file. In the overlay policy
modes (topazSeed.policySource.type configMap or git) the seed CronJob composes /work/policy, and
the image's copy of the file names the image's users, so it must not be used. The readers are
derived data (docs corpus x capability_grants.yaml x users.yaml): the Job runs
`scripts/generate_docpage_readers.py --policy-dir /work/policy` over the overlay's own files.

Tests:
  t1  configMap mode: the FATAL guard and the derive command are rendered, the derive after the
      data-file copy loop and before the sync legs.
  t2  git mode: the same.
  t3  image mode: no derive line (the committed file is used).
  t4  generator --policy-dir: derives from the dir's own users and capability grants, and leaves
      the repo's policy/docpage_readers.yaml untouched.
  t5  --policy-dir --check: a drifted file exits 1 and is left alone; a fresh one exits 0.
  t6  a missing capability_grants.yaml under --policy-dir exits 2 and writes nothing.

Run: uv run pytest tests/test_the_overlay_seed_derives_the_docpage_readers.py -q
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from agent_fleet.docs_agent.entitlement import capability_id, gated_capabilities
from tests._render_repr import shown
from tests.test_task_grant_startup_sync_renders import _sandbox_values_args

_REPO = Path(__file__).resolve().parents[1]
_CHART = "helm/invincible-agent"
sys.path.insert(0, str(_REPO / "scripts"))
import generate_docpage_readers as gen  # noqa: E402

_needs_helm = pytest.mark.skipif(shutil.which("helm") is None, reason="helm not installed")

_DERIVE = "generate_docpage_readers.py --policy-dir /work/policy"
_GUARD = 'if [ -f "$OVERLAY/docpage_readers.yaml" ]; then'


def _render(*extra: str) -> str:
    r = subprocess.run(
        ["helm", "template", "t", _CHART, *_sandbox_values_args(), "--set", "topazSeed.enabled=true", *extra],
        capture_output=True, text=True, cwd=str(_REPO), timeout=300,
    )
    assert r.returncode == 0, f"helm template failed:\n{r.stderr[-700:]}"
    assert r.stdout.strip(), "helm rendered nothing and reported success"
    return shown(r.stdout)


def _seed_script(out: str) -> str:
    assert "name: t-topaz-seed\n" in out, "the seed CronJob did not render"
    return out[out.index("name: t-topaz-seed\n"):]


def _assert_derives_between_copy_and_sync(script: str) -> None:
    assert _GUARD in script
    assert "FATAL: overlay contains docpage_readers.yaml" in script
    assert _DERIVE in script
    loop = script.index("for f in users.yaml")
    derive = script.index(_DERIVE)
    sync = script.index("python policy/sync/grant_sync.py")
    assert loop < script.index(_GUARD) < derive < sync, "derive is not between the copy loop and grant_sync"
    assert script.index("capability_grants.yaml", loop) < derive


@_needs_helm
def test_t1_configmap_mode_derives_the_readers():
    out = _render("--set", "topazSeed.policySource.type=configMap",
                  "--set", "topazSeed.policySource.configMap.name=iagent-policy-overlay")
    _assert_derives_between_copy_and_sync(_seed_script(out))


@_needs_helm
def test_t2_git_mode_derives_the_readers():
    out = _render("--set", "topazSeed.policySource.type=git",
                  "--set", "topazSeed.policySource.git.repoUrl=https://git.example.com/org/iagent-policy.git")
    _assert_derives_between_copy_and_sync(_seed_script(out))


@_needs_helm
def test_t3_image_mode_has_no_derive_line():
    script = _seed_script(_render())
    assert "python policy/sync/grant_sync.py" in script, "control: the seed script rendered"
    assert "--policy-dir /work/policy" not in script
    assert "generate_docpage_readers" not in script


def _corpus_gated_case():
    """The first corpus page with gated verbs, and those verbs: derived from the real corpus.
    (No corpus page has exactly one gated verb, so the case grants ALL of this page's verbs.)"""
    pages = gen.corpus_pages(gen.CORPUS.read_text(encoding="utf-8"))
    for iri in sorted(pages):
        verbs = gated_capabilities(pages[iri])
        if verbs:
            return pages, iri, list(verbs)
    pytest.fail("no corpus page has a gated verb")


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _policy_dir(tmp_path: Path, with_caps: bool = True) -> tuple[Path, dict, str, str]:
    pages, gated_iri, cap = _corpus_gated_case()
    d = tmp_path / "policy"
    d.mkdir()
    users = {"users": [{"id": "a@x"}, {"id": "b@x"}, {"id": "svc:bot"}],
             "retired_users": [{"id": "gone@x", "reason": "test"}]}
    (d / "users.yaml").write_text(yaml.safe_dump(users), encoding="utf-8")
    if with_caps:
        caps = {"capabilities": {capability_id(c): {"grant_to": ["a@x"]} for c in cap}}
        (d / "capability_grants.yaml").write_text(yaml.safe_dump(caps), encoding="utf-8")
    return d, pages, gated_iri, next(i for i in sorted(pages) if not gated_capabilities(pages[i]))


def test_t4_policy_dir_derives_from_the_dirs_own_files(tmp_path):
    repo_file = _REPO / "policy" / "docpage_readers.yaml"
    before = _sha(repo_file)
    d, pages, gated_iri, open_iri = _policy_dir(tmp_path)
    assert gen.main(["--policy-dir", str(d)]) == 0
    out = d / "docpage_readers.yaml"
    assert out.exists()
    got = yaml.safe_load(out.read_text(encoding="utf-8"))["pages"]
    assert set(got) == set(pages)
    assert {r for v in got.values() for r in v} <= {"a@x", "b@x"}
    assert got[open_iri] == ["a@x", "b@x"]
    assert got[gated_iri] == ["a@x"]
    assert _sha(repo_file) == before


def test_t5_policy_dir_check_flags_drift_and_never_writes(tmp_path):
    d, *_ = _policy_dir(tmp_path)
    out = d / "docpage_readers.yaml"
    out.write_text("pages: {}\n", encoding="utf-8")
    assert gen.main(["--policy-dir", str(d), "--check"]) == 1
    assert out.read_text(encoding="utf-8") == "pages: {}\n"
    assert gen.main(["--policy-dir", str(d)]) == 0
    assert gen.main(["--policy-dir", str(d), "--check"]) == 0   # control: a fresh file passes


def test_t6_a_missing_input_exits_2_and_writes_nothing(tmp_path, capsys):
    d, *_ = _policy_dir(tmp_path, with_caps=False)
    assert gen.main(["--policy-dir", str(d)]) == 2
    assert not (d / "docpage_readers.yaml").exists()
    assert "capability_grants.yaml" in capsys.readouterr().err
