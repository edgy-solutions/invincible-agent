"""policy/docpage_readers.yaml is DERIVED, never hand-kept (engine O gates page reads on it).

  1. FRESH     the committed file equals a regeneration from today's inputs (red when stale
               against users.yaml, capability_grants.yaml or the corpus).
  2. COVERAGE  every DocPage in the corpus has an entry; no entry names a page that is not there.
  3. EMPTY     a gated page whose invoker intersection is empty gets [] and never the everyone
               default (fixture; control: an ungated page gets everyone).
  3b. PERSONS  a service or retired id in a gated verb's grant_to is never a page reader.
  4. STALE     changing a user or a grant changes the regeneration (the seal can go red).
  5. CHECK     --check exits non-zero on drift and never writes (control: a fresh file passes).
"""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT))

import generate_docpage_readers as gen  # noqa: E402

M = "http://invincible-agent/mesh#"
USERS = {"users": [{"id": "a@x"}, {"id": "b@x"}, {"id": "svc:bot"}, {"id": "gone@x"}],
         "retired_users": [{"id": "gone@x"}]}


def test_1_the_committed_file_equals_a_regeneration():
    assert gen.OUT.read_text(encoding="utf-8") == gen.generate(), \
        "policy/docpage_readers.yaml is stale; run scripts/generate_docpage_readers.py"


def test_2_every_page_has_an_entry_and_no_entry_is_foreign():
    pages = gen.corpus_pages(gen.CORPUS.read_text(encoding="utf-8"))
    committed = yaml.safe_load(gen.OUT.read_text(encoding="utf-8"))["pages"]
    assert pages and set(committed) == set(pages)
    assert all(k.startswith("http://invincible-agent/docs#") for k in committed)


def test_3_a_gated_page_with_an_empty_intersection_is_empty_not_everyone():
    pages = {"http://x/docs#gated": [M + "verbOne", M + "verbTwo"], "http://x/docs#open": []}
    caps = {"capabilities": {"mesh:verbOne": {"grant_to": ["a@x"]},
                             "mesh:verbTwo": {"grant_to": ["b@x"]}}}
    out = gen.derive_readers(pages, caps, USERS)
    assert out["http://x/docs#gated"] == []
    assert out["http://x/docs#open"] == ["a@x", "b@x"]       # control: no svc, no retired


def test_3b_a_service_or_retired_id_in_a_gated_verb_is_never_a_page_reader():
    pages = {"http://x/docs#gated": [M + "verbOne", M + "verbTwo"]}
    caps = {"capabilities": {"mesh:verbOne": {"grant_to": ["a@x", "svc:bot", "gone@x"]},
                             "mesh:verbTwo": {"grant_to": ["a@x", "svc:bot", "gone@x"]}}}
    out = gen.derive_readers(pages, caps, USERS)
    assert out["http://x/docs#gated"] == ["a@x"]             # control: the person stays

def test_4_a_changed_input_changes_the_regeneration():
    pages = {"http://x/docs#g": [M + "verbOne"]}
    caps = {"capabilities": {"mesh:verbOne": {"grant_to": ["a@x"]}}}
    base = gen.derive_readers(pages, caps, USERS)
    caps2 = {"capabilities": {"mesh:verbOne": {"grant_to": ["a@x", "b@x"]}}}
    assert gen.derive_readers(pages, caps2, USERS) != base
    users2 = {"users": USERS["users"] + [{"id": "c@x"}]}
    open_pages = {"http://x/docs#o": []}
    assert gen.derive_readers(open_pages, caps, users2) != gen.derive_readers(open_pages, caps, USERS)


def test_5_check_exits_non_zero_on_drift_and_never_writes(tmp_path, monkeypatch):
    out = tmp_path / "docpage_readers.yaml"
    monkeypatch.setattr(gen, "OUT", out)
    monkeypatch.setattr(gen, "ROOT", tmp_path)
    out.write_text("pages: {}\n", encoding="utf-8")
    assert gen.main(["--check"]) == 1
    assert out.read_text(encoding="utf-8") == "pages: {}\n"   # --check reads, never writes
    out.write_text(gen.generate(), encoding="utf-8", newline="\n")
    assert gen.main(["--check"]) == 0                        # control: a fresh file passes
