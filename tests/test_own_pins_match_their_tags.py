"""Each own cross-repo pin equals what its recorded tag resolves to (read only, anonymous)."""
from __future__ import annotations

import copy
import importlib.util
import io
import json
import urllib.error
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
VALUES = ROOT / "helm/invincible-agent/values.yaml"
WORKFLOW = ROOT / ".github/workflows/release-helm-charts.yml"
OWN = "ghcr.io/edgy-solutions/"
TOKEN = "fake-token-abc123"
SENTINEL = "SENTINEL-GITHUB-TOKEN-xyz"
STEP = "Compare each own cross-repo pin with its tag (read only, before any login)"

_spec = importlib.util.spec_from_file_location(
    "check_own_pins", ROOT / "scripts/check_own_pins_against_tags.py")
mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(mod)


@pytest.fixture(scope="module")
def real():
    return yaml.safe_load(VALUES.read_text(encoding="utf-8"))["global"]


class Resp:
    def __init__(self, body=b"", headers=None, status=200):
        self._body, self.headers, self.status = body, headers or {}, status

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Fake:
    """Scripted registry: `digests` maps (repo, tag) -> digest; `fail` maps repo -> exception."""

    def __init__(self, digests, fail=None):
        self.digests, self.fail, self.calls = digests, fail or {}, []

    def __call__(self, req):
        self.calls.append((req.get_method(), req.full_url, dict(req.header_items())))
        url = req.full_url
        if "/token?" in url:
            repo = url.split("repository:")[1].split(":pull")[0]
            if repo in self.fail:
                raise self.fail[repo]
            return Resp(json.dumps({"token": TOKEN}).encode())
        repo, tag = url.split("/v2/")[1].split("/manifests/")
        d = self.digests.get((repo, tag))
        if d is None:
            raise urllib.error.HTTPError(url, 404, "nf", {}, io.BytesIO())
        return Resp(headers={"Docker-Content-Digest": d})


def _write(tmp_path, values):
    p = tmp_path / "values.yaml"
    p.write_text(yaml.safe_dump({"global": values}), encoding="utf-8")
    return str(p)


def _scenario(real):
    g = {"imageDigests": copy.deepcopy(real["imageDigests"]),
         "imageDigestTags": copy.deepcopy(real["imageDigestTags"])}
    good = {(k[len("ghcr.io/"):], g["imageDigestTags"][k]): g["imageDigests"][k]
            for k in g["imageDigestTags"]}
    return g, good


def _run(monkeypatch, tmp_path, g, fake):
    monkeypatch.setattr(mod, "_open", fake)
    return mod.main([_write(tmp_path, g)])


def test_census_own_rows_equal_tag_rows(real):
    own = {k for k in real["imageDigests"] if k.startswith(OWN)}
    assert own and own == set(real["imageDigestTags"])
    assert all(k.startswith(OWN) for k in real["imageDigestTags"])


def test_all_match(real, tmp_path, monkeypatch, capsys):
    g, good = _scenario(real)
    fake = Fake(good)
    assert _run(monkeypatch, tmp_path, g, fake) == 0
    out = capsys.readouterr().out
    assert out.count(" ok") == len(g["imageDigestTags"])
    assert all(OWN[len("ghcr.io/"):] in u for _, u, _ in fake.calls)
    assert not any("docker.io" in u or "aserto" in u or "berriai" in u for _, u, _ in fake.calls)


def test_one_mismatch(real, tmp_path, monkeypatch, capsys):
    g, good = _scenario(real)
    key = sorted(g["imageDigestTags"])[0]
    k2 = (key[len("ghcr.io/"):], g["imageDigestTags"][key])
    recorded = good[k2]
    good[k2] = "sha256:" + "ab" * 32
    assert _run(monkeypatch, tmp_path, g, Fake(good)) != 0
    cap = capsys.readouterr()
    line = [l for l in (cap.out + cap.err).splitlines() if key in l and "MISMATCH" in l][0]
    assert recorded[7:19] in line and "abababababab" in line


def test_tag_404(real, tmp_path, monkeypatch):
    g, good = _scenario(real)
    good.pop(next(iter(good)))
    assert _run(monkeypatch, tmp_path, g, Fake(good)) != 0


def test_network_error(real, tmp_path, monkeypatch):
    g, good = _scenario(real)
    repo = next(iter(good))[0]
    fake = Fake(good, fail={repo: urllib.error.URLError("down")})
    assert _run(monkeypatch, tmp_path, g, fake) != 0


def test_missing_tag_row(real, tmp_path, monkeypatch, capsys):
    g, good = _scenario(real)
    key = sorted(g["imageDigestTags"])[0]
    del g["imageDigestTags"][key]
    assert _run(monkeypatch, tmp_path, g, Fake(good)) != 0
    cap = capsys.readouterr()
    assert key in cap.err + cap.out


@pytest.mark.parametrize("extra", ["docker.io/library/python", OWN + "no/such-row"])
def test_extra_or_third_party_tag_row(real, tmp_path, monkeypatch, extra):
    g, good = _scenario(real)
    g["imageDigestTags"][extra] = "1.0"
    assert _run(monkeypatch, tmp_path, g, Fake(good)) != 0


def test_no_own_rows_is_a_failure_not_a_pass(real, tmp_path, monkeypatch, capsys):
    """A values file whose imageDigests holds no own row checked nothing: that is never a pass."""
    g, good = _scenario(real)
    g["imageDigests"] = {k: v for k, v in g["imageDigests"].items()
                         if not k.startswith(mod.OWN_PREFIX)}
    g["imageDigestTags"] = {}
    assert _run(monkeypatch, tmp_path, g, Fake(good)) != 0
    assert "nothing was checked" in capsys.readouterr().err


def test_read_only_and_anonymous(real, tmp_path, monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", SENTINEL)
    g, good = _scenario(real)
    fake = Fake(good)
    assert _run(monkeypatch, tmp_path, g, fake) == 0
    assert fake.calls
    for method, url, headers in fake.calls:
        assert method in ("GET", "HEAD")
        assert SENTINEL not in url and SENTINEL not in json.dumps(headers)
        if "/token?" in url:
            assert not any(h.lower() == "authorization" for h in headers)


def test_token_never_printed(real, tmp_path, monkeypatch, capsys):
    g, good = _scenario(real)
    good.pop(next(iter(good)))
    _run(monkeypatch, tmp_path, g, Fake(good))
    cap = capsys.readouterr()
    assert TOKEN not in cap.out + cap.err


def test_workflow_step_sits_before_login():
    wf = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
    steps = next(j for j in wf["jobs"].values()
                 if any(s.get("id") == "version_seal" for s in j["steps"]))["steps"]
    names = [s.get("name") for s in steps]
    i = names.index(STEP)
    seal = next(n for n, s in enumerate(steps) if s.get("id") == "version_seal")
    login = next(n for n, s in enumerate(steps)
                 if str(s.get("uses", "")).startswith("docker/login-action"))
    assert seal < i < login
    step = steps[i]
    assert "scripts/check_own_pins_against_tags.py" in step["run"]
    assert "env" not in step and "continue-on-error" not in step
    assert "secrets." not in json.dumps(step)
    assert step["if"] == steps[login]["if"] == "steps.version_seal.outputs.pending != 'true'"
