"""Precedence (page B section 3, section 5 step 4), tested against the vendored conflict fixtures.

No network, no model, no store: ``order`` is a pure function. The twelve case files under
``tests/fixtures/playbook_conflicts/`` are sealed by git blob id against their README.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import replace
from pathlib import Path

import pytest

from agent_fleet.utils.precedence import Contender, order

FIX = Path(__file__).resolve().parents[1] / "fixtures" / "playbook_conflicts"
CASES = sorted(FIX.glob("c*.json"))
KIND = {
    "term": "term_mention",
    "procedure": "procedure",
    "warning": "warning",
    "tool": "tool_mention",
}


def _blob12(path: Path) -> str:
    data = path.read_bytes()
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()[:12]


def _build(path: Path):
    case = json.loads(path.read_text(encoding="utf-8"))
    sources = {s["id"]: s for s in case["sources"]}
    status: dict[str, str] = {}
    for entry in case["ledger"]:
        status[entry["piece"]] = entry["status"]
    stored = set(case["expected"]["stored"])
    pieces = []
    for p in case["pieces"]:
        if p["id"] not in stored:
            continue
        src = sources[p["source"]]
        pieces.append(
            Contender(
                id=p["id"],
                kind=KIND[p["kind"]],
                source=p["source"],
                found_by=p["found_by"],
                aligns_to=p.get("aligns_to"),
                review_status=status.get(p["id"]),
                rank=src.get("rank"),
                names_system=p.get("names_system"),
                commit_date=src.get("commit_date"),
                attached_to=p.get("attached_to"),
                warning_type=p.get("type"),
            )
        )
    edges = [tuple(e) for e in case["expected"]["edges"]]
    return pieces, edges, case["expected"]["read"]


def test_fixture_seal():
    assert len(CASES) == 12
    readme = (FIX / "README.md").read_text(encoding="utf-8")
    table = dict(re.findall(r"^\| (c\d+_\w+) \| ([0-9a-f]{12}) \|$", readme, re.M))
    assert len(table) == 12
    for path in CASES:
        assert _blob12(path) == table[path.stem], path.name


@pytest.mark.parametrize("path", CASES, ids=lambda p: p.stem)
def test_case(path):
    pieces, edges, read = _build(path)
    res = order(pieces, edges)
    assert list(res.shown) == sorted(read["shown"])
    assert list(res.hidden) == sorted(read["hidden"])
    assert len(res.groups) <= 1
    disagreeing = sorted(i for g in res.groups for i in g.disagreeing)
    assert disagreeing == sorted(read["disagreeing"])
    assert sorted(res.marks) == disagreeing
    if res.groups:
        g = res.groups[0]
        got = (
            g.decided_by,
            list(g.order) if g.order else None,
            g.reported,
            list(g.warnings_with_winner),
        )
    else:
        got = (None, None, False, [])
    want_order = read["order"]
    if not res.groups and want_order is not None:
        # No group means nothing was ordered. The fixture writes a lone shown piece (c7) as a
        # one-item order; accept only that form, so any other expected order still fails here.
        assert want_order == list(res.shown) and len(want_order) == 1
        want_order = None
    assert got == (read["decided_by"], want_order, read["reported"], read["warnings_with_first"])


def _c(id, **kw):
    base = dict(
        kind="term_mention", source=id, found_by="structure", aligns_to="term:x"
    )
    base.update(kw)
    return Contender(id=id, **base)


def _case(name):
    return _build(FIX / f"{name}.json")


def test_rank_missing_falls_to_recency():
    pieces, edges, _ = _case("c1_authority")
    res = order([replace(p, rank=None) for p in pieces], edges)
    g = res.groups[0]
    assert g.decided_by == "recency"
    assert g.winner == "team-term"


def test_names_system_missing_falls_to_recency():
    pieces, edges, _ = _case("c3_specificity")
    res = order([replace(p, names_system=None) for p in pieces], edges)
    g = res.groups[0]
    assert g.decided_by == "recency"
    assert g.winner == "general-proc"


def test_one_rank_missing_authority_not_applicable():
    a = _c("a", rank=1, commit_date="2026-01-01T00:00:00Z")
    b = _c("b", commit_date="2026-02-01T00:00:00Z")
    g = order([a, b], [("a", "b")]).groups[0]
    assert g.decided_by == "recency"
    assert g.winner == "b"


def test_three_members_tie_pairs():
    kw = dict(found_by="model", review_status="unreviewed", commit_date="2026-01-01T00:00:00Z")
    a = _c("a", rank=1, **kw)
    b = _c("b", rank=2, **kw)
    c = _c("c", rank=2, **kw)
    g = order([a, b, c], [("a", "b"), ("a", "c")]).groups[0]
    assert g.winner == "a" and g.decided_by == "authority"
    assert g.unresolved_pairs == () and not g.reported
    g = order([a, b, c], [("a", "b"), ("a", "c"), ("b", "c")]).groups[0]
    assert g.unresolved_pairs == (("b", "c"),) and g.reported


def test_edge_to_absent_piece_ignored():
    res = order([_c("a")], [("a", "ghost")])
    assert res.groups == () and res.shown == ("a",)


def test_edge_different_alignment_ignored():
    res = order([_c("a"), _c("b", aligns_to="term:y")], [("a", "b")])
    assert res.groups == ()


def test_edge_between_warnings_ignored():
    w1 = _c("w1", kind="warning", aligns_to="term:x")
    w2 = _c("w2", kind="warning", aligns_to="term:x")
    res = order([w1, w2], [("w1", "w2")])
    assert res.groups == () and res.shown == ("w1", "w2")


def test_review_rejection_only_hits_model_pieces():
    s = _c("s", review_status="rejected")
    m = _c("m", found_by="model", review_status="rejected")
    res = order([s, m], [("s", "m")])
    assert res.shown == ("s",) and res.hidden == ("m",)
    assert res.groups == ()


@pytest.mark.parametrize("path", CASES, ids=lambda p: p.stem)
def test_warnings_never_removed(path):
    pieces, edges, _ = _build(path)
    res = order(pieces, edges)
    for p in pieces:
        if p.kind == "warning" and not (p.found_by == "model" and p.review_status == "rejected"):
            assert p.id in res.shown
    # Precedence orders and marks; it never drops. Only review hides a piece.
    kept = {p.id for p in pieces if not (p.found_by == "model" and p.review_status == "rejected")}
    assert set(res.shown) == kept


@pytest.mark.parametrize(
    "bad",
    [
        lambda: [_c("a"), _c("a")],
        lambda: [_c("a", found_by="guess")],
        lambda: [_c("a", review_status="maybe")],
        lambda: [_c("a", rank=0)],
        lambda: [_c("a", rank=True)],
        lambda: [_c("a", commit_date="2026-01-01T00:00:00")],
        lambda: [_c("a", commit_date="not a date")],
    ],
)
def test_validation(bad):
    with pytest.raises(ValueError):
        order(bad(), [])


@pytest.mark.parametrize("name", ["c2_review_status", "c6_warning_kept"])
def test_input_order_independent(name):
    pieces, edges, _ = _case(name)
    assert order(pieces, edges) == order(pieces[::-1], [(b, a) for a, b in edges[::-1]])


def test_one_names_system_missing_specificity_not_applicable():
    # One piece names the system and the other was never measured: the level decides nothing
    # (page B section 3.3), so the newer piece wins on recency instead.
    a = _c("a", names_system=True, commit_date="2026-01-01T00:00:00Z")
    b = _c("b", commit_date="2026-02-01T00:00:00Z")
    g = order([a, b], [("a", "b")]).groups[0]
    assert g.decided_by == "recency"
    assert g.winner == "b"
