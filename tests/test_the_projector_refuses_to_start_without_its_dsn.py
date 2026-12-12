"""The projector takes its database's DSN from configuration, and refuses to start without it.

Architect, 2026-11-30: "apply_loop.py:799 still carries the base Postgres literal. It's yours, with
the MinIO PR." A DSN carries the database password, so a default one is a credential in source.

Run: uv run pytest tests/test_the_projector_refuses_to_start_without_its_dsn.py -q
"""
from __future__ import annotations

import ast
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from iagent.projector import app as projector_app
from iagent.projector import apply_loop as al

_NAME = "PROJECTOR_POSTGRES_DSN"
_REPO = Path(__file__).resolve().parents[1]
_PACKAGE = Path(al.__file__).parent
# user:password@host, in any URL. Never printed: a hit is reported by file and line.
_URL_WITH_PASSWORD = re.compile(r"[a-z][a-z0-9+]*://[^/\s:@]+:[^/\s@]+@")


class _Loop:
    """Records what the projector would have connected with. Connects with nothing."""
    built: list[dict] = []

    def __init__(self, **kw):
        type(self).built.append(kw)

    async def run_forever(self):
        return None

    def close(self):
        return None


@pytest.fixture
def built(monkeypatch):
    monkeypatch.setattr(_Loop, "built", [])
    monkeypatch.setattr(al, "ApplyLoop", _Loop)
    return lambda: _Loop.built


def _start(monkeypatch, value):
    if value is None:
        monkeypatch.delenv(_NAME, raising=False)
    else:
        monkeypatch.setenv(_NAME, value)
    with TestClient(projector_app.create_app()):
        pass


@pytest.mark.parametrize("value", [None, "", "  "])
def test_a_start_without_the_dsn_is_refused_by_name(monkeypatch, built, value):
    with pytest.raises(RuntimeError) as caught:
        _start(monkeypatch, value)
    assert str(caught.value).startswith(f"{_NAME} must be set")
    assert built() == []


def test_control_a_start_with_the_dsn_goes_on_with_exactly_that_dsn(monkeypatch, built):
    _start(monkeypatch, " postgresql://db.invalid/x ")
    (kw,) = built()
    assert kw["postgres_dsn"] == "postgresql://db.invalid/x"


def test_the_projector_holds_no_url_with_a_password():
    files = sorted(_PACKAGE.glob("*.py"))
    assert {"app.py", "apply_loop.py"} <= {f.name for f in files}
    hits = [f"{f.name}:{n}" for f in files
            for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1) if _URL_WITH_PASSWORD.search(line)]
    assert hits == []


def test_control_the_detector_sees_one():
    assert _URL_WITH_PASSWORD.search('x = "postgresql://' + "someone:" + 'something@host:5432/db"')
    assert not _URL_WITH_PASSWORD.search('x = "postgresql://host:5432/db"')


def test_the_one_read_of_the_dsn_has_no_default_behind_it():
    """One read, and the bound value is that read: no default in it, no `or "..."` behind it."""
    tree = ast.parse(Path(al.__file__).read_text(encoding="utf-8"))
    (fn,) = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "build_loop_from_env"]
    bound = [n.value for n in ast.walk(fn) if isinstance(n, ast.Assign)
             and [ast.unparse(x) for x in n.targets] == ["postgres_dsn"]]
    assert [ast.unparse(b) for b in bound] == [f"os.getenv({_NAME!r}, '').strip()"]
    reads = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and n.args and ast.unparse(n.args[0]) == repr(_NAME)]
    assert len(reads) == 1


@pytest.mark.skipif(shutil.which("helm") is None, reason="helm not installed")
@pytest.mark.parametrize("env", [None, {"LOG_LEVEL": "debug"}])
def test_the_chart_always_gives_the_projector_its_dsn(tmp_path, monkeypatch, env):
    monkeypatch.setenv("IAGENT_NO_RENDER_OVERLAY", "1")
    cmd = ["helm", "template", "t", str(_REPO / "helm" / "invincible-agent"),
           "-f", str(_REPO / "scripts" / "values-render-placeholders.yaml"), "--show-only", "templates/projector.yaml"]
    if env is not None:
        (tmp_path / "v.yaml").write_text(yaml.safe_dump({"projector": {"env": env}}), encoding="utf-8")
        cmd += ["-f", str(tmp_path / "v.yaml")]
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    assert r.returncode == 0, r.stderr[-400:]
    containers = [c for d in yaml.safe_load_all(r.stdout) if isinstance(d, dict) and d["kind"] == "Deployment"
                  for c in d["spec"]["template"]["spec"]["containers"]]
    (entry,) = [e for c in containers for e in c["env"] if e["name"] == _NAME]
    # Composed from the shared parts, so the password is in one place and not in the template.
    assert "$(BPMN_POSTGRES_PASSWORD)" in entry["value"]
