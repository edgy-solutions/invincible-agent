"""Engine O's SELECT instance reads are shown only to a caller who may read every source.

THE RULE (ruled by the architect). A piece is shown only if the VERIFIED caller holds `can_read` on
`document <the piece's own IRI>`, asked of the directory: a part's source is its `?part` IRI, a
DocPage's is its `iri`. Always on (no ENABLE_AGENTIC_AUTH read), a blank subject is withheld without
asking, withheld means left out with no count or notice, and an authorizer that cannot be asked or
answers malformed is a 503, never a "no".

Sites: `POST /instances_by_property`, `POST /page_for_subject`, and the DocPage pool that
`_match_docs_subject` scores (reached from `/fill_slots` by `_bind_docs_slot` and from `/resolve` by
`_resolve_docs_subject`). WHAT IS REAL: the route / helper bodies, `_directory_check` down to
`httpx.post`, the real `check_answer`. WHAT IS A DOUBLE: the verified caller (`_current_caller`), the
SPARQL executor and Topaz.

Run: uv run pytest tests/security/test_ontology_select_reads_pass_the_source_gate.py
"""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import httpx
import pytest
from fastapi import HTTPException

from agent_fleet.ontology_service import main as eo

TOPAZ = "http://topaz.invalid"
DOCS = "http://invincible-agent/docs#"
PARTS = "http://example.test/parts#"


class _Topaz:
    """`httpx.post` for `/api/v3/directory/check`. Records every question; answers from `allow`
    ({(iri, subject)}). `mode`: "ok", "down" (transport error), "malformed" (non-boolean answer)."""

    def __init__(self, allow=(), mode="ok"):
        self.allow, self.mode = set(allow), mode
        self.asked: list[tuple[str, str, str, str]] = []

    def __call__(self, url, json=None, **kw):
        assert url == f"{TOPAZ}/api/v3/directory/check", url
        assert json["subject_type"] == "user", json
        self.asked.append((json["object_type"], json["object_id"], json["relation"], json["subject_id"]))
        req = httpx.Request("POST", url)
        if self.mode == "down":
            raise httpx.ConnectError("refused", request=req)
        if self.mode == "malformed":
            return httpx.Response(200, json={"check": "yes"}, request=req)
        ok = (json["object_id"], json["subject_id"]) in self.allow
        return httpx.Response(200, json={"check": ok}, request=req)


def _caller(monkeypatch, authz_id, verified=True):
    who = None if authz_id is None else SimpleNamespace(
        verified=verified, authz_id=authz_id, raw={}, reason="")
    monkeypatch.setattr(eo, "_current_caller", lambda: who)


@pytest.fixture()
def topaz(monkeypatch):
    t = _Topaz()
    monkeypatch.setattr(eo, "TOPAZ_DIRECTORY_URL", TOPAZ)
    monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", False)  # the gate does not read the flag
    monkeypatch.delenv("ENABLE_AGENTIC_AUTH", raising=False)
    monkeypatch.setattr(eo.httpx, "post", t)
    return t


def _rows(monkeypatch, rows):
    async def _sparql(query, *a, **k):
        return list(rows)
    monkeypatch.setattr(eo, "execute_sparql", _sparql)


def _part(n, ref="r"):
    return {"part": f"{PARTS}p{n}", "ref": f"{ref}{n}", "ruleset": "rs"}


def _page_rows(*names, titles=None):
    out = []
    for n in names:
        out.append({"iri": DOCS + n, "title": (titles or {}).get(n, n.replace("-", " ")),
                    "doc_kind": "how-to", "audience_hint": "ARCHITECT", "source": f"s/{n}.md",
                    "body_sha": "aa", "committed": "", "ex": "http://invincible-agent/mesh#x"})
    return out


def _by_property():
    return asyncio.run(eo.instances_by_property(eo.InstancesByPropertyRequest(disposition_state="s")))


def _page_for_subject():
    return asyncio.run(eo.page_for_subject_route(eo.PageForSubjectRequest(subject="mesh:x")))


# ── /instances_by_property ─────────────────────────────────────────────────────────────────────

def test_a_readable_part_is_kept_and_a_withheld_one_is_left_out_and_the_count_drops(topaz, monkeypatch):
    _caller(monkeypatch, "emp-1")
    _rows(monkeypatch, [_part(1), _part(2), _part(3)])
    topaz.allow = {(f"{PARTS}p1", "emp-1"), (f"{PARTS}p3", "emp-1")}
    out = _by_property()
    assert [p["part"] for p in out["parts"]] == [f"{PARTS}p1", f"{PARTS}p3"], "kept parts keep their order"
    assert out["count"] == 2 and out["disposition_state"] == "s"
    assert out["parts"][0]["ref"] == "r1", "the other fields keep their shape"
    assert all(q[:3] == ("document", q[1], "can_read") for q in topaz.asked)


@pytest.mark.parametrize("who", [None, "", "   "])
def test_a_blank_subject_gets_no_part_and_the_directory_is_not_asked(topaz, monkeypatch, who):
    _caller(monkeypatch, who)
    _rows(monkeypatch, [_part(1)])
    out = _by_property()
    assert out["parts"] == [] and out["count"] == 0 and topaz.asked == []


def test_an_unverified_caller_gets_no_part_and_the_directory_is_not_asked(topaz, monkeypatch):
    _caller(monkeypatch, "emp-1", verified=False)
    _rows(monkeypatch, [_part(1)])
    assert _by_property()["parts"] == [] and topaz.asked == []


@pytest.mark.parametrize("mode", ["down", "malformed"])
def test_an_outage_or_a_malformed_answer_is_a_503_never_a_no(topaz, monkeypatch, mode):
    _caller(monkeypatch, "emp-1")
    _rows(monkeypatch, [_part(1)])
    topaz.mode = mode
    with pytest.raises(HTTPException) as raised:
        _by_property()
    assert raised.value.status_code == 503


def test_a_clean_deny_is_withheld_and_is_never_a_503(topaz, monkeypatch):
    _caller(monkeypatch, "emp-1")
    _rows(monkeypatch, [_part(1)])
    out = _by_property()  # raises nothing
    assert out["parts"] == [] and out["count"] == 0 and len(topaz.asked) == 1


def test_a_repeated_part_iri_is_asked_once_and_each_request_asks_afresh(topaz, monkeypatch):
    _caller(monkeypatch, "emp-1")
    _rows(monkeypatch, [_part(1, "a"), _part(1, "b"), _part(2)])
    topaz.allow = {(f"{PARTS}p1", "emp-1")}
    out = _by_property()
    assert out["count"] == 2, "both rows of the readable IRI are kept"
    assert sorted(q[1] for q in topaz.asked) == [f"{PARTS}p1", f"{PARTS}p2"], "one check per distinct IRI"
    # a second request, a different person: asks again, and gets ITS OWN answer, never the first's
    _caller(monkeypatch, "emp-2")
    topaz.asked.clear()
    second = _by_property()
    assert second["parts"] == [] and len(topaz.asked) == 2
    assert {q[3] for q in topaz.asked} == {"emp-2"}


def test_the_check_is_keyed_on_the_authz_id_never_the_email(topaz, monkeypatch):
    _caller(monkeypatch, "emp-77")
    _rows(monkeypatch, [_part(1)])
    topaz.allow = {(f"{PARTS}p1", "emp-77")}
    request = eo.InstancesByPropertyRequest(disposition_state="s")
    assert asyncio.run(eo.instances_by_property(request))["count"] == 1
    assert {q[3] for q in topaz.asked} == {"emp-77"}


# ── /page_for_subject ──────────────────────────────────────────────────────────────────────────

def test_page_for_subject_keeps_a_readable_page_and_leaves_a_withheld_one_out(topaz, monkeypatch):
    _caller(monkeypatch, "emp-1")
    _rows(monkeypatch, _page_rows("runbook-a", "runbook-b", "runbook-c"))
    names = ("runbook-a", "runbook-b", "runbook-c")
    topaz.allow = {(DOCS + n, "emp-1") for n in names}
    reference = [p["iri"] for p in _page_for_subject()["pages"]]
    assert len(reference) == 3
    topaz.allow = {(DOCS + "runbook-a", "emp-1"), (DOCS + "runbook-c", "emp-1")}
    out = _page_for_subject()
    kept = [p["iri"] for p in out["pages"]]
    assert kept == [i for i in reference if i != DOCS + "runbook-b"], "relative order is unchanged"
    assert out["count"] == 2


@pytest.mark.parametrize("who", [None, ""])
def test_page_for_subject_blank_subject_gets_nothing_and_asks_nothing(topaz, monkeypatch, who):
    _caller(monkeypatch, who)
    _rows(monkeypatch, _page_rows("runbook-a"))
    out = _page_for_subject()
    assert out["pages"] == [] and out["count"] == 0 and topaz.asked == []


@pytest.mark.parametrize("mode", ["down", "malformed"])
def test_page_for_subject_outage_is_a_503(topaz, monkeypatch, mode):
    _caller(monkeypatch, "emp-1")
    _rows(monkeypatch, _page_rows("runbook-a"))
    topaz.mode = mode
    with pytest.raises(HTTPException) as raised:
        _page_for_subject()
    assert raised.value.status_code == 503


def test_page_for_subject_a_clean_deny_is_withheld_not_a_503(topaz, monkeypatch):
    _caller(monkeypatch, "emp-1")
    _rows(monkeypatch, _page_rows("runbook-a"))
    assert _page_for_subject()["pages"] == []


def test_page_for_subject_asks_once_per_distinct_iri_and_afresh_per_request(topaz, monkeypatch):
    _caller(monkeypatch, "emp-1")
    rows = _page_rows("runbook-a", "runbook-b")
    _rows(monkeypatch, rows + rows)  # the executor repeats a page per explained target
    topaz.allow = {(DOCS + "runbook-a", "emp-1"), (DOCS + "runbook-b", "emp-1")}
    _page_for_subject()
    assert sorted(q[1] for q in topaz.asked) == [DOCS + "runbook-a", DOCS + "runbook-b"]
    _caller(monkeypatch, "emp-2")
    topaz.asked.clear()
    assert _page_for_subject()["pages"] == []
    assert {q[3] for q in topaz.asked} == {"emp-2"}


def test_page_for_subject_keys_the_check_on_the_authz_id(topaz, monkeypatch):
    _caller(monkeypatch, "emp-77")
    _rows(monkeypatch, _page_rows("runbook-a"))
    _page_for_subject()
    assert {q[3] for q in topaz.asked} == {"emp-77"}


# ── _match_docs_subject: the pool is cut BEFORE scoring ────────────────────────────────────────

_TITLES = {"runbook-adding-an-engine": "Adding an engine",
           "runbook-adding-a-canvas-template": "Adding a canvas template",
           "runbook-rolling-a-service": "Rolling a service"}
_QUERY = "adding an engine"


def _pool(monkeypatch, names):
    _rows(monkeypatch, _page_rows(*names, titles=_TITLES))


def _match(query=_QUERY, memo=None):
    return asyncio.run(eo._match_docs_subject(query, memo))


def test_a_withheld_page_that_would_win_does_not_win_and_moves_nothing_else(topaz, monkeypatch):
    _caller(monkeypatch, "emp-1")
    names = list(_TITLES)
    withheld = DOCS + "runbook-adding-an-engine"
    _pool(monkeypatch, names)
    topaz.allow = {(DOCS + n, "emp-1") for n in names}
    control = _match()
    assert (control.get("page") or {}).get("iri") == withheld, "control: readable, it wins"

    topaz.allow = {(DOCS + n, "emp-1") for n in names if DOCS + n != withheld}
    got = _match()
    assert (got.get("page") or {}).get("iri") != withheld
    assert withheld not in [c.get("instance_id") for c in got.get("candidates") or []]
    # exactly what scoring gives with the withheld page absent from the corpus
    _pool(monkeypatch, [n for n in names if DOCS + n != withheld])
    topaz.allow = {(DOCS + n, "emp-1") for n in names}
    assert got == _match(), "kept pages' scores, order and the runner-up are as if it were absent"


def test_a_directory_outage_in_the_pool_is_a_503_never_no_page(topaz, monkeypatch):
    _caller(monkeypatch, "emp-1")
    _pool(monkeypatch, list(_TITLES))
    topaz.mode = "down"
    with pytest.raises(HTTPException) as raised:
        _match()
    assert raised.value.status_code == 503
    topaz.mode = "malformed"
    with pytest.raises(HTTPException) as raised:
        _match()
    assert raised.value.status_code == 503


def test_a_blank_subject_binds_no_page_and_asks_nothing(topaz, monkeypatch):
    _caller(monkeypatch, None)
    _pool(monkeypatch, list(_TITLES))
    assert _match().get("page") is None and topaz.asked == []


def test_one_request_asks_once_per_distinct_page_across_both_lookups(topaz, monkeypatch):
    _caller(monkeypatch, "emp-1")
    _pool(monkeypatch, list(_TITLES))
    topaz.allow = {(DOCS + n, "emp-1") for n in _TITLES}
    memo: dict = {}
    _match(memo=memo)
    _match("rolling a service", memo=memo)
    assert sorted(q[1] for q in topaz.asked) == sorted(DOCS + n for n in _TITLES)


def test_the_pool_check_is_asked_afresh_by_the_next_request_for_its_own_subject(topaz, monkeypatch):
    _pool(monkeypatch, list(_TITLES))
    _caller(monkeypatch, "emp-1")
    topaz.allow = {(DOCS + n, "emp-1") for n in _TITLES}
    assert _match().get("page") is not None
    _caller(monkeypatch, "emp-2")
    assert _match().get("page") is None, "the second person's own answer, not the first's"
    assert {q[3] for q in topaz.asked} == {"emp-1", "emp-2"}


def test_the_fill_slots_site_gets_the_gate(topaz, monkeypatch):
    """`/fill_slots` binds a docs slot through `_bind_docs_slot`."""
    _caller(monkeypatch, "emp-1")
    _pool(monkeypatch, list(_TITLES))
    withheld = DOCS + "runbook-adding-an-engine"
    topaz.allow = {(DOCS + n, "emp-1") for n in _TITLES if DOCS + n != withheld}
    bound = asyncio.run(eo._bind_docs_slot("", _QUERY))
    assert bound is None or bound["instance_id"] != withheld
    assert bound is None or withheld not in [c["instance_id"] for c in bound["candidates"]]
    topaz.mode = "down"
    with pytest.raises(HTTPException) as raised:
        asyncio.run(eo._bind_docs_slot("", _QUERY))
    assert raised.value.status_code == 503


def test_the_resolve_site_gets_the_gate(topaz, monkeypatch):
    """`/resolve` binds a DOCS question through `_resolve_docs_subject`: a page nobody may read
    binds nothing (None, so the class contest runs), and an outage is the 503."""
    _caller(monkeypatch, "emp-1")
    _pool(monkeypatch, ["runbook-adding-an-engine"])
    request = eo.ResolveRequest(query=_QUERY, domains=["DOCS"])
    assert asyncio.run(eo._resolve_docs_subject(request)) is None
    topaz.mode = "down"
    with pytest.raises(HTTPException) as raised:
        asyncio.run(eo._resolve_docs_subject(request))
    assert raised.value.status_code == 503


def test_the_gate_reads_no_flag_and_no_new_refusal_site_is_added():
    import inspect
    for fn in (eo._verified_gate_subject, eo._keep_documents_caller_may_read):
        assert "ENABLE_AGENTIC_AUTH" not in inspect.getsource(fn)
        assert not any(code in inspect.getsource(fn) for code in ("401", "403", "409"))
