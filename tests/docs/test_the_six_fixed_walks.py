"""The six fixed walks (page B: docs/architecture/manuals-and-playbooks-read-side.md).

No network, no model, no store: an in-memory PieceGraph double over an invented, generic fixture.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from agent_fleet.utils.fixed_walks import ASPECTS, Gate, Piece, walk


class Graph:
    def __init__(self, pieces, edges):
        self.pieces = {p.id: p for p in pieces}
        self.edges = list(edges)
        for s, r, d in list(self.edges):
            if r == "conflicts_with":
                self.edges.append((d, r, s))

    def get(self, pid):
        return self.pieces.get(pid)

    def out(self, pid, relation):
        return [self.pieces[d] for s, r, d in self.edges if s == pid and r == relation]

    def into(self, pid, relation):
        return [self.pieces[s] for s, r, d in self.edges if d == pid and r == relation]


def P(id, kind, source, **kw):
    kw.setdefault("review_status", "approved")
    return Piece(id=id, kind=kind, source=source, **kw)


def fixture(**override):
    """override: piece id -> dict of Piece fields to replace."""
    pieces = [
        P("sec", "section", "pb-a", title="Restore the build cache"),
        P("chunk", "chunk", "pb-a"),
        P("proc", "procedure", "pb-a", title="Procedure"),
        P("s1", "step", "pb-a", position=1, text="one"),
        P("s2", "step", "pb-a", position=2, text="two"),
        P("s3", "step", "pb-a", position=3, text="three"),
        P("w-proc", "warning", "pb-a", position=1, warning_type="warning"),
        P("c-proc", "warning", "pb-a", position=2, warning_type="caution"),
        P("n-s2", "warning", "pb-a", position=1, warning_type="note"),
        P("w-sec", "warning", "pb-a", position=1, warning_type="warning"),
        P("tool-a", "tool_mention", "pb-a", text="cachesync restore"),
        P("tool-b", "tool_mention", "pb-b", text="cachesync restore --force"),
        P("term-a", "term_mention", "pb-a", text="Warm copy"),
        P("term-b", "term_mention", "pb-b", text="Warm copy, other definition"),
        P("term-m", "term_mention", "man-1", text="Warm copy, manual"),
        P("canon-tool", "canonical_tool", None, title="cachesync"),
        P("canon-term", "canonical_term", None, title="warm copy"),
    ]
    pieces = [replace(p, **override[p.id]) if p.id in override else p for p in pieces]
    edges = [
        ("sec", "has_procedure", "proc"),
        ("chunk", "chunk_of", "sec"),
        ("proc", "contains_step", "s1"),
        ("proc", "contains_step", "s2"),
        ("proc", "contains_step", "s3"),
        ("w-proc", "attaches_to", "proc"),
        ("c-proc", "attaches_to", "proc"),
        ("n-s2", "attaches_to", "s2"),
        ("w-sec", "attaches_to", "sec"),
        ("s3", "requires_tool", "tool-a"),
        ("tool-a", "aligns_to", "canon-tool"),
        ("tool-b", "aligns_to", "canon-tool"),
        ("term-a", "aligns_to", "canon-term"),
        ("term-b", "aligns_to", "canon-term"),
        ("term-m", "aligns_to", "canon-term"),
        ("term-a", "conflicts_with", "term-b"),
    ]
    return Graph(pieces, edges)


def open_gate(**kw):
    return Gate(can_read=lambda s: True, **kw)


def ids(ps):
    return [p.id for p in ps]


CANON = {"canon-tool", "canon-term"}


def test_aspects_and_unknown_aspect():
    assert ASPECTS == ("meaning", "difference", "steps", "tools", "warnings", "contents")
    with pytest.raises(ValueError, match="meaning"):
        walk("nonsense", ["proc"], fixture(), open_gate())


def test_steps_in_order_with_their_warnings():
    r = walk("steps", ["proc"], fixture(), open_gate())
    assert [v.step.id for v in r.steps] == ["s1", "s2", "s3"]
    by = {v.step.id: ids(v.warnings) for v in r.steps}
    assert by["s2"] == ["n-s2", "w-proc", "c-proc", "w-sec"]
    assert "n-s2" not in by["s1"]  # control: step 2 has it
    assert by["s1"] == ["w-proc", "c-proc", "w-sec"]


def test_tools_and_no_canonical_piece_anywhere():
    g = fixture()
    assert "canon-tool" in g.pieces  # control: it is in the graph
    r = walk("tools", ["proc"], g, open_gate())
    views = {v.step.id: v for v in r.steps}
    assert ids(views["s3"].tools) == ["tool-a"]
    assert views["s1"].tools == ()
    seen = set(ids(r.pieces))
    for v in r.steps:
        seen |= {v.step.id, *ids(v.warnings), *ids(v.tools)}
    for pair in r.conflicts:
        seen |= set(pair)
    assert not seen & CANON
    assert not set(r.marks) & CANON
    assert "tool-b" not in seen  # a different source's mention is not this procedure's tool


def test_warnings_from_procedure_and_from_section():
    g = fixture()
    r = walk("warnings", ["proc"], g, open_gate())
    assert set(ids(r.pieces)) == {"w-proc", "c-proc", "n-s2", "w-sec"}
    r = walk("warnings", ["sec"], g, open_gate())
    assert set(ids(r.pieces)) == {"w-proc", "c-proc", "n-s2", "w-sec"}
    assert r.steps == ()


def under(*pairs, **override):
    """The fixture, with sections `a`, `b`, `c` put where `pairs` says."""
    g = fixture(**override)
    for n, i in enumerate("cab"):
        g.pieces[i] = replace(P(i, "section", "pb-a", position=10 - n), **override.get(i, {}))
    g.edges += [(s, "has_section", d) for s, d in pairs]
    return g


def test_contents_goes_into_the_sections_under_a_section_in_file_order():
    g = under(("sec", "a"), ("sec", "b"), ("a", "c"))
    for entry in ("chunk", "sec"):
        assert ids(walk("contents", [entry], g, open_gate()).pieces) == ["sec", "proc", "b", "a", "c"]
    assert ids(walk("contents", ["a"], g, open_gate()).pieces) == ["a", "c"]


@pytest.mark.parametrize("withheld", [{"source": "pb-b"}, {"source": None}, {"review_status": "rejected"}], ids=str)
def test_nothing_under_a_withheld_section_is_served(withheld):
    g = under(("sec", "a"), ("sec", "b"), ("a", "c"), a=withheld)
    r = walk("contents", ["sec"], g, Gate(can_read=lambda s: s == "pb-a"))
    assert ids(r.pieces) == ["sec", "proc", "b"]


def test_sections_in_a_circle_are_each_served_once():
    g = under(("sec", "a"), ("a", "c"), ("c", "sec"), ("c", "a"))
    assert ids(walk("contents", ["sec"], g, open_gate()).pieces) == ["sec", "proc", "a", "c"]


def test_contents_serves_no_step_and_no_warning():
    g = fixture()
    for entry in ("chunk", "sec"):
        r = walk("contents", [entry], g, open_gate())
        assert set(ids(r.pieces)) == {"sec", "proc"}
        assert not {"s1", "s2", "s3", "w-proc", "n-s2", "w-sec"} & set(ids(r.pieces))
        assert r.steps == ()
    steps = walk("steps", ["proc"], g, open_gate())  # control: the steps walk does serve them
    assert {"s1", "s2", "s3", "n-s2"} <= set(ids(steps.pieces))


def test_meaning_serves_aligned_mentions_entry_first():
    r = walk("meaning", ["term-a"], fixture(), open_gate())
    assert ids(r.pieces) == ["term-a", "term-m", "term-b"]  # then by (source, id)
    assert r.conflicts == (("term-a", "term-b"),)
    assert not set(ids(r.pieces)) & CANON
    assert r.notice.value_contested is False and r.notice.withheld_sources == 0


def test_gate_applies_on_every_hop():
    r = walk("meaning", ["term-a"], fixture(), Gate(can_read=lambda s: s != "pb-b"))
    assert "term-b" not in ids(r.pieces) and "pb-b" not in repr(r) and "term-b" not in repr(r)
    assert r.notice.value_contested is True
    assert r.notice.withheld_sources == 1
    assert r.conflicts == ()


def test_a_conflict_stored_one_way_is_read_from_either_end():
    # The double above stores every conflict both ways; a store may keep it one way only,
    # here from the withheld mention to the served one.
    def one_way():
        g = fixture()
        g.edges = [e for e in g.edges if e != ("term-a", "conflicts_with", "term-b")]
        assert ("term-b", "conflicts_with", "term-a") in g.edges
        return g

    r = walk("meaning", ["term-a"], one_way(), Gate(can_read=lambda s: s != "pb-b"))
    assert r.notice.value_contested is True and "term-b" not in repr(r)
    r2 = walk("meaning", ["term-a"], one_way(), open_gate())
    assert r2.conflicts == (("term-a", "term-b"),)


@pytest.mark.parametrize(
    "aspect, entry",
    [("warnings", "sec"), ("warnings", "proc"), ("contents", "chunk"), ("contents", "sec")],
)
def test_a_withheld_entry_hands_back_nothing_it_leads_to(aspect, entry):
    # Neither out nor into may traverse from a withheld piece, and contents may not serve a
    # withheld section entry itself: the entry's neighbours are all readable here.
    gate = Gate(can_read=lambda s: s != "pb-x")
    r = walk(aspect, [entry], fixture(**{entry: {"source": "pb-x"}}), gate)
    assert r.pieces == () and r.steps == () and r.entries == ()
    assert r.notice.withheld_sources == 1
    # control: the same entry, readable, leads somewhere
    assert walk(aspect, [entry], fixture(), gate).pieces != ()


def test_a_withheld_whole_document_hands_back_nothing_not_even_its_title():
    module = Graph([Piece(id="m", kind="procedure", source="m", title="T",
                          review_status="not_required", whole_document=True)], [])
    r = walk("contents", ["m"], module, Gate(can_read=lambda s: False))
    assert (r.entries, r.pieces, r.steps) == ((), (), ())
    # control: readable, it is served
    assert [p.id for p in walk("contents", ["m"], module, Gate(can_read=lambda s: True)).pieces] == ["m"]


def test_meaning_neither_counts_nor_serves_an_aligned_mention_of_another_kind():
    def with_aligned(kind, source):
        g = fixture()
        g.pieces["x"] = P("x", kind, source, text="cachesync, as a tool")
        g.edges.append(("x", "aligns_to", "canon-term"))
        return g

    gate = Gate(can_read=lambda s: s != "pb-x")
    withheld = walk("meaning", ["term-a"], with_aligned("tool_mention", "pb-x"), gate)
    assert withheld.notice.withheld_sources == 0
    readable = walk("meaning", ["term-a"], with_aligned("tool_mention", "pb-a"), gate)
    assert "x" not in ids(readable.pieces)
    # control: a term mention aligned the same way is counted when withheld, served when readable
    assert walk("meaning", ["term-a"], with_aligned("term_mention", "pb-x"), gate).notice.withheld_sources == 1
    assert "x" in ids(walk("meaning", ["term-a"], with_aligned("term_mention", "pb-a"), gate).pieces)


def test_a_conflict_names_only_served_mentions():
    # term-z is readable and conflicts with the entry, but aligns to nothing the walk reaches.
    g = fixture()
    g.pieces["term-z"] = P("term-z", "term_mention", "pb-a", text="Warm copy, unaligned")
    g.edges += [("term-a", "conflicts_with", "term-z"), ("term-z", "conflicts_with", "term-a")]
    r = walk("meaning", ["term-a"], g, open_gate())
    assert "term-z" not in ids(r.pieces)
    assert r.conflicts == (("term-a", "term-b"),)  # control: the in-walk pair is named
    assert r.notice.value_contested is False


def test_a_withheld_entry_is_never_kind_checked():
    # A withheld entry of the wrong kind answers exactly as one of the right kind: no error that
    # names a kind, nothing walked, one source counted.
    g = fixture(s1={"source": "pb-x"}, proc={"source": "pb-x"})
    gate = Gate(can_read=lambda s: s != "pb-x")
    wrong = walk("steps", ["s1"], g, gate)
    right = walk("steps", ["proc"], g, gate)
    for r in (wrong, right):
        assert r.entries == () and r.pieces == () and r.steps == ()
        assert r.notice.withheld_sources == 1
        assert "pb-x" not in repr(r) and "step" not in repr(r.notice)
    # control: the same wrong-kind entry, readable, is refused
    with pytest.raises(ValueError):
        walk("steps", ["s1"], g, open_gate())


def test_a_withheld_neighbour_of_a_kind_never_served_is_not_counted():
    def with_attachment():
        g = fixture()
        g.pieces["odd"] = P("odd", "chunk", "pb-x")
        g.edges.append(("odd", "attaches_to", "sec"))
        return g

    gate = Gate(can_read=lambda s: s != "pb-x")
    r = walk("warnings", ["sec"], with_attachment(), gate)
    assert r.notice.withheld_sources == 0 and r.notice.warning_withheld is False
    assert "odd" not in repr(r)
    # control: a withheld WARNING on the same section is counted
    g = with_attachment()
    g.pieces["odd"] = P("odd", "warning", "pb-x")
    r2 = walk("warnings", ["sec"], g, gate)
    assert r2.notice.withheld_sources == 1 and r2.notice.warning_withheld is True

    # the same on an outgoing edge: a withheld chunk hung under the procedure is not a step
    def with_child(kind):
        g = fixture()
        g.pieces["odd"] = P("odd", kind, "pb-x", position=4)
        g.edges.append(("proc", "contains_step", "odd"))
        return g

    r3 = walk("steps", ["proc"], with_child("chunk"), gate)
    assert r3.notice.withheld_sources == 0 and [v.step.id for v in r3.steps] == ["s1", "s2", "s3"]
    # control: a withheld STEP there is counted
    r4 = walk("steps", ["proc"], with_child("step"), gate)
    assert r4.notice.withheld_sources == 1 and [v.step.id for v in r4.steps] == ["s1", "s2", "s3"]


def test_a_raising_can_read_withholds_and_a_raising_notice_class_counts():
    g = fixture(s2={"source": "pb-x"})

    def can_read(s):
        if s == "pb-x":
            raise RuntimeError("access service down")
        return True

    r = walk("steps", ["proc"], g, Gate(can_read=can_read))
    assert [v.step.id for v in r.steps] == ["s1", "s3"] and r.notice.withheld_sources == 1

    def notice_class(s):
        raise RuntimeError("no class")

    r2 = walk("steps", ["proc"], g, Gate(can_read=lambda s: s != "pb-x", notice_class=notice_class))
    assert r2.notice.withheld_sources == 1


def test_a_withheld_step_is_nowhere_in_the_result():
    g = fixture(s2={"source": "pb-x"})
    r = walk("steps", ["proc"], g, Gate(can_read=lambda s: s != "pb-x"))
    assert [v.step.id for v in r.steps] == ["s1", "s3"]
    assert "s2" not in repr(r) and "n-s2" not in repr(r) and "pb-x" not in repr(r)
    ok = walk("steps", ["proc"], g, open_gate())  # control
    assert "n-s2" in ids(ok.pieces) and "s2" in ids(ok.pieces)


def test_several_withheld_pieces_of_one_source_count_once():
    g = fixture(s1={"source": "pb-x"}, s2={"source": "pb-x"})
    r = walk("steps", ["proc"], g, Gate(can_read=lambda s: s != "pb-x"))
    assert r.notice.withheld_sources == 1


def test_nothing_class_adds_nothing():
    g = fixture(s2={"source": "pb-x"})
    gate = Gate(can_read=lambda s: s != "pb-x", notice_class=lambda s: "nothing")
    r = walk("steps", ["proc"], g, gate)
    assert "s2" not in ids(r.pieces) and r.notice.withheld_sources == 0
    g2 = fixture()
    gate2 = Gate(can_read=lambda s: s != "pb-b", notice_class=lambda s: "nothing")
    r2 = walk("meaning", ["term-a"], g2, gate2)
    assert "term-b" not in ids(r2.pieces)
    assert r2.notice.value_contested is False and r2.notice.withheld_sources == 0
    g3 = fixture(**{"n-s2": {"source": "pb-x"}})
    r3 = walk("steps", ["proc"], g3, Gate(can_read=lambda s: s != "pb-x", notice_class=lambda s: "nothing"))
    assert r3.notice.warning_withheld is False
    # control: the same withheld warning under "count" sets the bit
    r4 = walk("steps", ["proc"], g3, Gate(can_read=lambda s: s != "pb-x"))
    assert r4.notice.warning_withheld is True and r4.notice.withheld_sources == 1


def test_withheld_warning_sets_the_bit_and_readable_does_not():
    g = fixture(**{"w-proc": {"source": "pb-x"}})
    r = walk("steps", ["proc"], g, Gate(can_read=lambda s: s != "pb-x"))
    assert r.notice.warning_withheld is True
    assert "w-proc" not in repr(r)
    ok = walk("steps", ["proc"], g, open_gate())
    assert ok.notice.warning_withheld is False


def test_rejected_and_ledger_failure():
    g = fixture()

    def rejects(p):
        return "rejected" if p.id == "s2" else None

    r = walk("steps", ["proc"], g, open_gate(ledger_status=rejects))
    assert [v.step.id for v in r.steps] == ["s1", "s3"]
    assert "s2" not in repr(r) and r.notice.withheld_sources == 0
    assert r.notice.warning_withheld is False

    def broken(p):
        if p.id == "s2":
            raise RuntimeError("ledger down")

    r = walk("steps", ["proc"], g, open_gate(ledger_status=broken))
    assert "s2" not in repr(r) and r.notice.withheld_sources == 1

    stamped = fixture(s2={"review_status": "rejected"})
    assert "s2" not in repr(walk("steps", ["proc"], stamped, open_gate()))
    # control: no ledger uses the stamped status, and an approved stamp serves
    ctl = walk("steps", ["proc"], g, open_gate(ledger_status=None))
    assert "s2" in ids(ctl.pieces)


def test_no_source_is_withheld_and_can_read_called_once_per_source():
    g = fixture(s2={"source": None})
    calls = []

    def can_read(s):
        calls.append(s)
        return True

    r = walk("steps", ["proc"], g, Gate(can_read=can_read))
    assert "s2" not in repr(r)
    assert None not in calls
    assert len(calls) == len(set(calls))
    assert r.notice.withheld_sources == 0


def test_marks():
    g = fixture(s1={"review_status": None}, **{"c-proc": {"warning_type": "proposed"}})
    r = walk("steps", ["proc"], g, open_gate())
    assert r.marks["s1"] == ("unreviewed",)
    assert r.marks["c-proc"] == ("proposed",)
    assert "s2" not in r.marks  # approved


def test_difference():
    g = fixture()
    r = walk("difference", ["term-a", "term-m"], g, open_gate())
    assert {"term-a", "term-b", "term-m"} == set(ids(r.pieces))
    assert r.conflicts == (("term-a", "term-b"),)
    assert r.notice.withheld_sources == 0
    r = walk("difference", ["term-a", "term-m"], g, Gate(can_read=lambda s: s != "man-1"))
    assert set(ids(r.pieces)) == {"term-a", "term-b"}
    assert r.notice.withheld_sources == 1
    assert "term-m" not in repr(r)


def test_wrong_count_and_wrong_kind():
    g = fixture()
    with pytest.raises(ValueError):
        walk("steps", ["proc", "sec"], g, open_gate())
    with pytest.raises(ValueError):
        walk("difference", ["term-a"], g, open_gate())
    with pytest.raises(ValueError):
        walk("steps", ["s1"], g, open_gate())
    with pytest.raises(ValueError):
        walk("meaning", ["proc"], g, open_gate())
    with pytest.raises(ValueError):
        walk("contents", ["proc"], g, open_gate())
    with pytest.raises(ValueError):
        walk("warnings", ["s1"], g, open_gate())
