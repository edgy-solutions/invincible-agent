"""The mirror never copies or writes `:latest` (issue #500).

`scripts/mirror-to-artifactory.ps1` once copied `:latest` for every iagent row, so a deployment
ran a stale mirrored `dagster-control-plane:latest`. The rule now: `-Release` is mandatory, the
iagent table carries bare repos, every copy is by release digest tagged with the chart version,
and a row the release lacks is refused (or dropped with `-SkipUnpinned`).

The static half always runs. The behavioural half runs the script with `-PlanOnly` (no network,
no docker) under pwsh or powershell.exe, and skips with a reason when neither exists.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = _ROOT / "scripts" / "mirror-to-artifactory.ps1"
_VERSION = "9.9.9"
_UNPINNED_NAME = "doc-tools"


def _text() -> str:
    return _SCRIPT.read_text(encoding="utf-8")


def _iagent_block() -> str:
    m = re.search(r"\$IagentImages = @\((.*?)\n\)\n", _text(), re.S)
    assert m, "could not find the $IagentImages block"
    return m.group(1)


def _rows() -> list[tuple[str, str]]:
    rows = re.findall(r"src='([^']*)';\s*dst='([^']*)'", _iagent_block())
    assert len(rows) >= 10, f"the iagent table parsed to {len(rows)} rows; regex is wrong"
    return rows


def test_iagent_rows_carry_no_tag():
    for src, dst in _rows():
        assert ":" not in src and ":" not in dst, f"row carries a tag: {src} -> {dst}"


def test_no_row_anywhere_is_latest():
    assert not re.search(r"(src|dst)='[^']*:latest'", _text())


def _external_rows() -> list[tuple[str, str]]:
    m = re.search(r"\$ExternalImages = @\((.*?)\n\)\n", _text(), re.S)
    assert m, "could not find the $ExternalImages block"
    code = "\n".join(ln for ln in m.group(1).splitlines() if not ln.lstrip().startswith("#"))
    rows = re.findall(r"src='([^']*)';\s*dst='([^']*)'", code)
    assert len(rows) >= 5, f"the external table parsed to {len(rows)} rows; regex is wrong"
    assert len(rows) == code.count("src="), "an external row is written in a form the regex misses"
    return rows


def _pinned(ref: str) -> bool:
    if re.search(r"@sha256:[0-9a-f]{64}$", ref):
        return True
    tag = re.search(r":([^:/@]+)$", ref)
    return bool(tag) and tag.group(1) != "latest"


def test_every_external_row_carries_a_tag_or_a_digest():
    """The release file does not cover these, so a bare row is pulled as the moving tag."""
    assert not _pinned("alpine/git") and not _pinned("localhost:5000/x")  # the control
    for src, dst in _external_rows():
        assert _pinned(src), f"external source pins nothing: {src}"
        assert _pinned(dst), f"external destination pins nothing: {dst}"


# --------------------------------------------------------------------- behavioural

_PS = shutil.which("pwsh") or shutil.which("powershell")


def _fixture(tmp_path: Path, repos: list[str], name: str) -> Path:
    lines = [f"# Chart version {_VERSION}, release file", "global:", "  imageDigests:"]
    for i, r in enumerate(repos):
        lines.append(f'    "{r}": "sha256:{i:064x}"')
    p = tmp_path / name
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


def _run(*args: str):
    cmd = [_PS, "-NoProfile", "-NonInteractive"]
    if Path(_PS).stem.lower() == "powershell":
        cmd += ["-ExecutionPolicy", "Bypass"]
    cmd += ["-File", str(_SCRIPT), *args]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)


def _plan(out: str) -> list[dict]:
    return [json.loads(ln) for ln in out.splitlines() if ln.strip().startswith("{")]


needs_ps = pytest.mark.skipif(_PS is None, reason="neither pwsh nor powershell on PATH")


def _args(fixture: Path, *extra: str) -> list[str]:
    return ["-PlanOnly", "-RepoBase", "example.invalid/base", "-Release", _VERSION,
            "-ReleaseValues", str(fixture), *extra]


def _repos_except_unpinned() -> tuple[list[str], list[str]]:
    all_repos = [src for src, _ in _rows()]
    kept = [r for r in all_repos if not r.endswith("/" + _UNPINNED_NAME)]
    assert len(kept) == len(all_repos) - 1, "expected exactly one doc-tools row"
    return all_repos, kept


@needs_ps
def test_a_row_without_a_release_digest_is_refused(tmp_path):
    _, kept = _repos_except_unpinned()
    r = _run(*_args(_fixture(tmp_path, kept, "r.yaml")))
    assert r.returncode == 1, (r.returncode, r.stdout, r.stderr)
    assert _UNPINNED_NAME in r.stdout + r.stderr
    assert not _plan(r.stdout)


@needs_ps
def test_skip_unpinned_drops_it_and_everything_else_is_by_digest(tmp_path):
    _, kept = _repos_except_unpinned()
    r = _run(*_args(_fixture(tmp_path, kept, "r.yaml"), "-SkipUnpinned"))
    assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
    plan = _plan(r.stdout)
    assert len(plan) == len(kept)
    for p in plan:
        assert p["release"] is True
        assert re.fullmatch(r"[^@:]+@sha256:[0-9a-f]{64}", p["src"]), p
        assert p["dst"].endswith(f":{_VERSION}"), p
        assert _UNPINNED_NAME not in p["src"]
    assert "latest" not in (r.stdout + r.stderr).lower()


@needs_ps
def test_a_release_with_every_repo_plans_every_row(tmp_path):
    all_repos, _ = _repos_except_unpinned()
    r = _run(*_args(_fixture(tmp_path, all_repos, "r.yaml")))
    assert r.returncode == 0, (r.returncode, r.stdout, r.stderr)
    assert len(_plan(r.stdout)) == len(_rows())


@needs_ps
def test_release_is_mandatory(tmp_path):
    r = _run("-PlanOnly", "-RepoBase", "example.invalid/base")
    assert r.returncode != 0
    assert not _plan(r.stdout)


def _plan_with_external(tmp_path: Path, script: Path):
    _, kept = _repos_except_unpinned()
    fixture = _fixture(tmp_path, kept, "r.yaml")
    cmd = [_PS, "-NoProfile", "-NonInteractive"]
    if Path(_PS).stem.lower() == "powershell":
        cmd += ["-ExecutionPolicy", "Bypass"]
    cmd += ["-File", str(script), *_args(fixture, "-SkipUnpinned", "-IncludeExternal")]
    return subprocess.run(cmd, capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)


@needs_ps
@pytest.mark.parametrize("tail", ["", ":latest"])
@pytest.mark.parametrize("side", ["src", "dst"])
def test_the_script_refuses_an_external_row_that_pins_nothing(tmp_path, side, tail):
    ref = dict(zip(("src", "dst"), next(r for r in _external_rows() if "@" not in r[0])))[side]
    bare = re.sub(r":[^:/]+$", "", ref) + tail
    raw = _SCRIPT.read_bytes()
    old, new = f"{side}='{ref}'".encode(), f"{side}='{bare}'".encode()
    assert raw.count(old) == 1, (ref, raw.count(old))

    control = tmp_path / "control.ps1"
    control.write_bytes(raw)
    ok = _plan_with_external(tmp_path, control)
    assert ok.returncode == 0, (ok.returncode, ok.stdout[-800:], ok.stderr[-800:])

    broken = tmp_path / "broken.ps1"
    broken.write_bytes(raw.replace(old, new))
    r = _plan_with_external(tmp_path, broken)
    assert r.returncode == 1, (r.returncode, r.stdout[-800:], r.stderr[-800:])
    assert re.search(rf"{side} (\S*/)?{re.escape(bare)}\s*$", r.stdout, re.M), r.stdout[-800:]
    assert not _plan(r.stdout)
