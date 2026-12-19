"""grant_sync main() adds the derived docs-page readers to the desired state (the one pruner).

  1. LOADED   readers beside the grants file become `reader` relations on `document <iri>`.
  2. ADD-ONLY run(prune=False) never loads them.
  3. ABSENT   no file: one WARN on stderr, nothing added, exit 0.
  4. BESIDE   ASSET_GRANTS_FILE in a temp dir: THAT dir's file is read, not the repo's.
  5. MALFORMED exit 2 before any write.
  6. ADDED     run() receives the committed grants PLUS the readers, never the readers alone.
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "policy" / "sync"))
sys.path.insert(0, str(ROOT))

import grant_sync as gs  # noqa: E402
from topaz_sync import DirObject, DirRelation  # noqa: E402
from tests.test_grant_sync import _FakeTopaz  # noqa: E402

PAGE = "http://invincible-agent/docs#runbook-x"


class _Ctx:
    def __init__(self, fake): self.fake = fake
    def __call__(self, url): return self
    def __enter__(self): return self.fake
    def __exit__(self, *a): return False


@pytest.fixture
def seed(tmp_path, monkeypatch):
    import topaz_sync

    fake = _FakeTopaz()
    (tmp_path / "asset_grants.yaml").write_text(yaml.safe_dump({"grants": []}), encoding="utf-8")
    monkeypatch.setenv("ASSET_GRANTS_FILE", str(tmp_path / "asset_grants.yaml"))
    monkeypatch.delenv("PROJECTOR_POSTGRES_DSN", raising=False)
    monkeypatch.setattr(topaz_sync, "TopazClient", _Ctx(fake))
    return fake, tmp_path


def _write(d, body):
    (d / "docpage_readers.yaml").write_text(yaml.safe_dump(body), encoding="utf-8")


def _rel(who):
    return DirRelation("document", PAGE, "reader", "user", who)


def test_1_readers_beside_the_grants_file_are_desired_state(seed):
    fake, d = seed
    _write(d, {"pages": {PAGE: ["a@x", "b@x"]}})
    assert gs.main() == 0
    assert {_rel("a@x"), _rel("b@x")} <= fake.relations
    assert DirObject("document", PAGE) in fake.objects


def test_1_control_a_stale_reader_is_pruned_when_the_file_drops_it(seed):
    fake, d = seed
    _write(d, {"pages": {PAGE: ["a@x", "b@x"]}})
    assert gs.main() == 0
    _write(d, {"pages": {PAGE: ["a@x"]}})
    assert gs.main() == 0
    assert _rel("a@x") in fake.relations and _rel("b@x") not in fake.relations


def test_2_the_add_only_path_never_loads_them(seed):
    fake, d = seed
    _write(d, {"pages": {PAGE: ["a@x"]}})
    assert gs.run({"grants": []}, "http://topaz.invalid", prune=False) == 0
    assert _rel("a@x") not in fake.relations


def test_3_absent_file_warns_once_and_adds_nothing(seed, capsys):
    fake, _d = seed
    assert gs.main() == 0
    err = capsys.readouterr().err
    assert err.count("WARN") == 1 and "docpage_readers" in err
    assert not any(r.object_type == "document" for r in fake.relations)


def test_4_the_file_beside_the_used_grants_file_wins_over_the_repos(seed):
    fake, d = seed
    _write(d, {"pages": {"http://t/docs#only-here": ["t@x"]}})
    assert gs.main() == 0
    assert DirRelation("document", "http://t/docs#only-here", "reader", "user", "t@x") in fake.relations
    assert not any(r.object_id == PAGE for r in fake.relations)


@pytest.mark.parametrize("body", [{"pages": ["not-a-mapping"]}, {"pages": {PAGE: "a@x"}},
                                  {"pages": {PAGE: [""]}}])
def test_5_a_malformed_file_exits_2_before_any_write(seed, body, capsys):
    fake, d = seed
    _write(d, body)
    assert gs.main() == 2
    assert not fake.relations and not fake.objects
    assert "REFUSED" in capsys.readouterr().err


def test_6_run_receives_the_committed_grants_plus_the_readers(seed, monkeypatch):
    """main() is THE PRUNING sync: whatever it hands run() is the whole desired state, so the
    readers are ADDED to the committed grants, never put in their place."""
    _fake, d = seed
    committed = {"subject": "a@x", "asset": "urn:x:asset", "granted_by": "t", "reason": "t"}
    (d / "asset_grants.yaml").write_text(yaml.safe_dump({"grants": [committed]}), encoding="utf-8")
    _write(d, {"pages": {PAGE: ["b@x"]}})
    seen: list[dict] = []
    monkeypatch.setattr(gs, "run", lambda raw, url, **kw: seen.append(raw) or 0)
    assert gs.main() == 0
    grants = seen[0]["grants"]
    assert grants[0] == committed, grants                    # the committed grant survives
    assert [(g["subject"], g["asset"], g["kind"]) for g in grants[1:]] == [("b@x", PAGE, "document")]
