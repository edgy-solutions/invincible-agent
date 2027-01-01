"""The seed (THE one pruner) refuses an unset approved-grant ledger.

A sync without the ledger writes revoked grants back (a revocation is a ledger row and outranks a
committed grant only when the ledger is read) and prunes approvals not yet committed. So an unset
PROJECTOR_POSTGRES_DSN exits 5, applying and pruning nothing, unless the deployment declares
GRANT_SYNC_LEDGER=absent. Doubles only: a fake directory and a stubbed ledger read.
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
from topaz_sync import DirObject  # noqa: E402
from tests.test_grant_sync import _FakeTopaz  # noqa: E402

C = "urn:li:dataset:(a,asset-c,PROD)"
COMMITTED = {"grants": [{"subject": "carol", "asset": C, "granted_by": "cnogradi", "reason": "seed"}]}
DUMMY_DSN = "postgresql://x.invalid/db"


class _Ctx:
    def __init__(self, fake): self.fake = fake
    def __call__(self, url): return self
    def __enter__(self): return self.fake
    def __exit__(self, *a): return False


@pytest.fixture
def seed(tmp_path, monkeypatch):
    import topaz_sync

    fake = _FakeTopaz()
    fake.objects |= {DirObject("dataset", C)}
    f = tmp_path / "asset_grants.yaml"
    f.write_text(yaml.safe_dump(COMMITTED), encoding="utf-8")
    monkeypatch.setenv("ASSET_GRANTS_FILE", str(f))
    (tmp_path / gs.DOCPAGE_READERS_FILENAME).write_text(
        yaml.safe_dump({"pages": {"urn:x:page": ["carol"]}}), encoding="utf-8")
    page_calls = []
    monkeypatch.setattr(
        gs, "run_page_readers", lambda grants, url, **kw: page_calls.append(url) or 0)
    monkeypatch.delenv("PROJECTOR_POSTGRES_DSN", raising=False)
    monkeypatch.delenv("GRANT_SYNC_LEDGER", raising=False)
    constructed = []
    ctx = _Ctx(fake)
    monkeypatch.setattr(topaz_sync, "TopazClient", lambda url: constructed.append(url) or ctx)
    monkeypatch.setattr(gs, "read_ledger", lambda dsn: pytest.fail("the ledger was read"))
    return constructed, monkeypatch, page_calls


def test_an_unset_ledger_refuses_and_touches_no_directory(seed, capsys):
    constructed, _mp, page_calls = seed
    assert gs.main() == gs.EXIT_LEDGER_UNREADABLE == 5
    assert constructed == []
    assert page_calls == []  # page readers are access too
    assert "no approved-grant ledger is configured" in capsys.readouterr().err


def test_a_blank_declaration_refuses_like_an_unset_one(seed, capsys):
    constructed, mp, page_calls = seed
    mp.setenv("GRANT_SYNC_LEDGER", "  ")
    mp.setenv("PROJECTOR_POSTGRES_DSN", "   ")
    assert gs.main() == 5
    assert constructed == []
    assert page_calls == []  # page readers are access too
    assert "no approved-grant ledger is configured" in capsys.readouterr().err


def test_a_declared_ledgerless_deployment_syncs_committed_policy(seed, capsys):
    constructed, mp, page_calls = seed
    mp.setenv("GRANT_SYNC_LEDGER", "absent")
    assert gs.main() == 0
    assert constructed != []
    assert len(page_calls) == 1
    assert "ledger: declared absent" in capsys.readouterr().out


def test_absent_with_a_ledger_configured_refuses(seed, capsys):
    constructed, mp, page_calls = seed
    mp.setenv("GRANT_SYNC_LEDGER", "absent")
    mp.setenv("PROJECTOR_POSTGRES_DSN", DUMMY_DSN)
    assert gs.main() == 5
    assert constructed == []
    assert page_calls == []  # page readers are access too
    err = capsys.readouterr().err
    assert "GRANT_SYNC_LEDGER=absent but a ledger is configured" in err
    assert DUMMY_DSN not in err


def test_an_unknown_declaration_refuses(seed, capsys):
    constructed, mp, page_calls = seed
    mp.setenv("GRANT_SYNC_LEDGER", "none")
    assert gs.main() == 5
    assert constructed == []
    assert page_calls == []  # page readers are access too
    assert "unknown GRANT_SYNC_LEDGER value" in capsys.readouterr().err


def test_a_configured_ledger_is_unchanged(seed):
    constructed, mp, page_calls = seed
    mp.setenv("PROJECTOR_POSTGRES_DSN", DUMMY_DSN)
    mp.setattr(gs, "read_ledger", lambda dsn: [])
    assert gs.main() == 0
    assert constructed != []
