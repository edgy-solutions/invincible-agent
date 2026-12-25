"""grant_sync main() writes the docs-page readers to their own relation, `document#page_reader`.

  1. LOADED    readers beside the grants file become `page_reader` relations (never `reader`),
               applied by run_page_readers after run() returns 0; a stale one is pruned.
  2. ADD-ONLY  run(prune=False) never loads or writes page readers.
  3. ABSENT    no file: main() returns 6 with a REFUSED line, before the ledger, run() or Topaz.
  3b. EMPTY    `pages: {}` names no page: main() returns 2, nothing called.
  4. BESIDE    ASSET_GRANTS_FILE in a temp dir: THAT dir's file is read, not the repo's.
  5. MALFORMED exit 2 before any write.
  6. SPLIT     run() receives the committed grants only; run_page_readers receives the readers.
  7. FAIL CLOSED run() non-zero is returned as is, and run_page_readers is not called.
  8. STALE TREE a `reader` prune from a tree that does not name the page never deletes `page_reader`.
  9. READBACK  a page grant that does not resolve can_read returns 4.
  10. MANIFEST the chart's `document` type declares `page_reader` and can_read includes it; dataset is unchanged.
  11. PAGE ONLY the page sync deletes `page_reader` rows only: a `document#reader` row survives,
               whether or not the readers file names its person or page.
  12. OBJECTS the page sync sets a `user` object for every grantee and a `document` object per page.
"""
from __future__ import annotations

import re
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


class _PageFake(_FakeTopaz):
    """The fake, with the manifest's `document` can_read = reader | owner | page_reader."""

    def check(self, object_type, object_id, relation, subject_id, subject_type="user"):
        return any(
            r.object_type == object_type and r.object_id == object_id
            and r.relation in ("reader", "owner", "page_reader") and r.subject_id == subject_id
            for r in self.relations
        )


class _Ctx:
    def __init__(self, fake): self.fake = fake
    def __call__(self, url): return self
    def __enter__(self): return self.fake
    def __exit__(self, *a): return False


@pytest.fixture
def seed(tmp_path, monkeypatch):
    import topaz_sync

    fake = _PageFake()
    (tmp_path / "asset_grants.yaml").write_text(yaml.safe_dump({"grants": []}), encoding="utf-8")
    monkeypatch.setenv("ASSET_GRANTS_FILE", str(tmp_path / "asset_grants.yaml"))
    monkeypatch.delenv("PROJECTOR_POSTGRES_DSN", raising=False)
    # a ledger-less run must now be declared (grant sync refuses an unset ledger)
    monkeypatch.setenv("GRANT_SYNC_LEDGER", "absent")
    monkeypatch.setattr(topaz_sync, "TopazClient", _Ctx(fake))
    return fake, tmp_path


def _write(d, body):
    (d / "docpage_readers.yaml").write_text(yaml.safe_dump(body), encoding="utf-8")


def _page(who, relation="page_reader"):
    return DirRelation("document", PAGE, relation, "user", who)


def test_1_readers_become_page_reader_relations_after_run_returns_0(seed, monkeypatch):
    fake, d = seed
    _write(d, {"pages": {PAGE: ["a@x", "b@x"]}})
    order: list[str] = []
    real_run, real_prr = gs.run, gs.run_page_readers
    monkeypatch.setattr(gs, "run", lambda *a, **k: order.append("run") or real_run(*a, **k))
    monkeypatch.setattr(gs, "run_page_readers",
                        lambda *a, **k: order.append("page") or real_prr(*a, **k))
    assert gs.main() == 0
    assert order == ["run", "page"]
    assert {_page("a@x"), _page("b@x")} <= fake.relations
    assert not any(r.relation == "reader" and r.object_type == "document" for r in fake.relations)
    assert DirObject("document", PAGE) in fake.objects


def test_1_control_a_stale_page_reader_is_pruned_when_the_file_drops_it(seed):
    fake, d = seed
    _write(d, {"pages": {PAGE: ["a@x", "b@x"]}})
    assert gs.main() == 0
    _write(d, {"pages": {PAGE: ["a@x"]}})
    assert gs.main() == 0
    assert _page("a@x") in fake.relations and _page("b@x") not in fake.relations


def test_2_the_add_only_path_never_loads_or_writes_them(seed):
    fake, d = seed
    _write(d, {"pages": {PAGE: ["a@x"]}})
    assert gs.run({"grants": []}, "http://topaz.invalid", prune=False) == 0
    assert _page("a@x") not in fake.relations


def test_3_an_absent_file_returns_6_before_the_ledger_run_or_topaz(seed, monkeypatch, capsys):
    import topaz_sync

    fake, _d = seed
    monkeypatch.setenv("PROJECTOR_POSTGRES_DSN", "postgresql://unused")
    called: list[str] = []

    def _boom(*a, **k):
        called.append("called")
        raise AssertionError("must not be reached")

    monkeypatch.setattr(gs, "read_ledger", _boom)
    monkeypatch.setattr(gs, "run", _boom)
    monkeypatch.setattr(topaz_sync, "TopazClient", _boom)
    assert gs.main() == gs.EXIT_DOCPAGE_READERS_ABSENT == 6
    err = capsys.readouterr().err
    assert "REFUSED" in err and "docpage_readers.yaml" in err and "Nothing applied" in err
    assert not called and not fake.relations and not fake.objects


def test_3b_a_file_naming_no_page_returns_2_and_calls_nothing(seed, monkeypatch, capsys):
    fake, d = seed
    _write(d, {"pages": {}})
    monkeypatch.setattr(gs, "run", lambda *a, **k: pytest.fail("run called"))
    monkeypatch.setattr(gs, "run_page_readers", lambda *a, **k: pytest.fail("page readers called"))
    assert gs.main() == 2
    assert "names no page" in capsys.readouterr().err
    assert not fake.relations and not fake.objects


def test_4_the_file_beside_the_used_grants_file_wins_over_the_repos(seed):
    fake, d = seed
    _write(d, {"pages": {"http://t/docs#only-here": ["t@x"]}})
    assert gs.main() == 0
    assert DirRelation("document", "http://t/docs#only-here", "page_reader", "user", "t@x") in fake.relations
    assert not any(r.object_id == PAGE for r in fake.relations)


@pytest.mark.parametrize("body", [{"pages": ["not-a-mapping"]}, {"pages": {PAGE: "a@x"}},
                                  {"pages": {PAGE: [""]}}])
def test_5_a_malformed_file_exits_2_before_any_write(seed, body, capsys):
    fake, d = seed
    _write(d, body)
    assert gs.main() == 2
    assert not fake.relations and not fake.objects
    assert "REFUSED" in capsys.readouterr().err


def test_6_run_receives_the_committed_grants_only_and_page_readers_the_readers(seed, monkeypatch):
    _fake, d = seed
    committed = {"subject": "a@x", "asset": "urn:x:asset", "granted_by": "t", "reason": "t"}
    (d / "asset_grants.yaml").write_text(yaml.safe_dump({"grants": [committed]}), encoding="utf-8")
    _write(d, {"pages": {PAGE: ["b@x"]}})
    seen: list[dict] = []
    pages: list = []
    monkeypatch.setattr(gs, "run", lambda raw, url, **kw: seen.append(raw) or 0)
    monkeypatch.setattr(gs, "run_page_readers", lambda grants, url, **kw: pages.append(grants) or 0)
    assert gs.main() == 0
    assert seen[0]["grants"] == [committed], seen            # no docpage row among them
    assert [(g.subject, g.asset, g.kind) for g in pages[0]] == [("b@x", PAGE, "document")]


def test_7_a_non_zero_run_is_returned_and_page_readers_are_not_applied(seed, monkeypatch):
    fake, d = seed
    _write(d, {"pages": {PAGE: ["a@x"]}})
    monkeypatch.setattr(gs, "run", lambda *a, **k: 3)
    monkeypatch.setattr(gs, "run_page_readers", lambda *a, **k: pytest.fail("page readers called"))
    assert gs.main() == 3
    assert not fake.relations


def test_8_a_reader_prune_from_a_tree_without_the_page_never_deletes_page_reader():
    assert ("document", "page_reader") not in gs.MANAGED_GRANT_RELATIONS
    fake = _PageFake()
    fake.relations |= {_page("a@x"), _page("a@x", "reader")}
    other = gs.GrantRecord("z@x", "urn:x:other", "t", "t")
    gs.sync_grants(fake, [other], prune=True)
    assert _page("a@x", "reader") not in fake.relations      # the reader prune did run
    assert _page("a@x") in fake.relations                    # and left the page grant alone


def test_9_a_page_grant_that_does_not_resolve_returns_4(seed, monkeypatch, capsys):
    fake, _d = seed
    monkeypatch.setattr(fake, "check", lambda *a, **k: False)
    grants = [gs.GrantRecord("a@x", PAGE, "seed", "t", kind="document")]
    assert gs.run_page_readers(grants, "http://topaz.invalid") == 4
    cap = capsys.readouterr()
    assert "[FAIL]" in cap.out and "FAIL" in cap.err


def _document_type() -> tuple[dict, dict]:
    path = ROOT / "helm" / "invincible-agent" / "templates" / "topaz-configmap.yaml"
    lines = path.read_text(encoding="utf-8").splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"^(\s*)manifest\.yaml:\s*\|", line)
        if not m:
            continue
        ind = len(m.group(1))
        body = []
        for nxt in lines[i + 1:]:
            if nxt.strip() and len(nxt) - len(nxt.lstrip(" ")) <= ind:
                break
            body.append(nxt[ind + 2:] if nxt.strip() else "")
        types = yaml.safe_load("\n".join(body))["types"]
        return types["document"], types["dataset"]
    raise AssertionError("no manifest.yaml block in the configmap")


def test_10_the_manifest_declares_page_reader_and_dataset_is_unchanged():
    document, dataset = _document_type()
    assert document["relations"]["page_reader"] == "user"
    assert "page_reader" in document["permissions"]["can_read"]
    assert dataset["permissions"]["can_read"] == "reader | owner"


class _DeleteLog(_PageFake):
    """The fake, recording every relation the sync deletes."""

    def __init__(self):
        super().__init__()
        self.deleted: list = []

    def delete_relation(self, rel):
        self.deleted.append(rel)
        super().delete_relation(rel)


def test_11_the_page_sync_deletes_page_reader_rows_only():
    fake = _DeleteLog()
    other = "http://invincible-agent/docs#other"
    readers = {
        _page("a@x", "reader"),                                  # the file names the person and page
        _page("r@x", "reader"),                                  # the file names neither the person nor the grant
        DirRelation("document", other, "reader", "user", "r@x"), # a page the file does not name
    }
    fake.relations |= readers | {_page("old@x")}
    grants = [gs.GrantRecord("a@x", PAGE, "seed", "t", kind="document")]
    gs.sync_page_readers(fake, grants)
    assert readers <= fake.relations                             # every reader row survives
    assert fake.deleted == [_page("old@x")]                      # control: the stale page grant is pruned
    assert _page("a@x") in fake.relations


def test_12_the_page_sync_sets_a_user_object_per_grantee_and_a_document_per_page():
    fake = _PageFake()
    two = "http://invincible-agent/docs#runbook-y"
    grants = [gs.GrantRecord("a@x", PAGE, "seed", "t", kind="document"),
              gs.GrantRecord("b@x", PAGE, "seed", "t", kind="document"),
              gs.GrantRecord("a@x", two, "seed", "t", kind="document")]
    gs.sync_page_readers(fake, grants)
    assert {o for o in fake.objects if o.type == "user"} == {DirObject("user", "a@x"),
                                                             DirObject("user", "b@x")}
    assert {o for o in fake.objects if o.type == "document"} == {DirObject("document", PAGE),
                                                                 DirObject("document", two)}
