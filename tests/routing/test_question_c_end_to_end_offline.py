"""Question C, end to end, offline: "Which parts does PCN26-184 affect, and where is each of those
parts used?" (order of 2026-12-08: the reducers on follow-on results, behind a setting that is off,
from recorded fixtures only).

The chain is code only, as it will run in the answer path (ADR-0011, revision 2026-12-07; R-125):

    V  notice_parts.read_notice_parts over the recorded statement row  -> NoticePartSet, the parts
    -  follow_ons.offer_follow_ons with a recorded walk                -> W = whereIsThisPartUsed
    -  follow_ons.accept([V, W])
    W  follow_ons.for_each(V rows, "instance", where_used over the fixture BOM, cap from policy)
    R  follow_ons.reduce_follow_on(..., WhereUsedSet, "count")         -> distinct end items

Nothing here reaches a network or a model: a socket guard refuses every connection for the module.
Fixtures: tests/fixtures/question_c/ (synthetic; the shipped sample BOM is not changed).
"""
from __future__ import annotations

import asyncio
import socket
import sys
from pathlib import Path

import pytest
import yaml

_REPO = Path(__file__).resolve().parents[2]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from agent_fleet.ontology_service import notice_parts, where_used  # noqa: E402
from agent_fleet.utils import follow_ons as fo  # noqa: E402
from agent_fleet.utils import reducers  # noqa: E402
from agent_fleet.utils.output_rows import load_output_rows  # noqa: E402
from agent_fleet.utils.reducers import Counted, Member, Offer, Refused, count  # noqa: E402

FIX = _REPO / "tests" / "fixtures" / "question_c"
PCN = "http://internal/sustainment/pcn#Component"
PRODUCT = "http://internal/sustainment/product#EndItem"
E1 = "urn:uuid:01930000-0000-7000-8000-000000000001"
E2 = "urn:uuid:01930000-0000-7000-8000-000000000002"
P184 = notice_parts.COMPONENT_IRI_PREFIX + "5530-184"
P185 = notice_parts.COMPONENT_IRI_PREFIX + "5530-185"
BRAVO = "SANDBOX_PROGRAM_BRAVO"
RECORDED = yaml.safe_load((FIX / "notice_parts_pcn26_184.yaml").read_text(encoding="utf-8"))
DS = where_used.load_dataset(FIX / "where_used_pcn26_184.yaml")


@pytest.fixture(scope="module", autouse=True)
def _offline():
    """No flat `utils.*` left by another test (as tests/routing/test_follow_on_offers.py), and no
    socket may connect off the loopback: a model call or any live read fails the test rather than
    passing silently. Loopback stays open because asyncio on Windows builds its self-pipe with one."""
    real_connect, real_connect_ex = socket.socket.connect, socket.socket.connect_ex

    def _loopback(address) -> bool:
        return isinstance(address, tuple) and str(address[0]) in ("127.0.0.1", "::1")

    def connect(self, address):
        if not _loopback(address):
            raise AssertionError(f"question C offline tried to connect to {address!r}")
        return real_connect(self, address)

    def connect_ex(self, address):
        if not _loopback(address):
            raise AssertionError(f"question C offline tried to connect to {address!r}")
        return real_connect_ex(self, address)

    with pytest.MonkeyPatch.context() as mp:
        for name in [n for n in sys.modules if n == "utils" or n.startswith("utils.")]:
            mp.delitem(sys.modules, name)
        mp.setattr(socket.socket, "connect", connect)
        mp.setattr(socket.socket, "connect_ex", connect_ex)
        yield


@pytest.fixture
def on(monkeypatch):
    monkeypatch.setenv(fo.REDUCTIONS_ENV, "true")
    monkeypatch.setenv(fo.OFFERS_ENV, "true")


@pytest.fixture(scope="module")
def rows():
    return load_output_rows()


# ---- recorded doubles -------------------------------------------------------------------------

class _Record:
    def __init__(self, d):
        self._d = d

    def data(self):
        return dict(self._d)


class _Driver:
    """Answers every statement with the recorded rows; it reads nothing live."""

    def __init__(self, recorded):
        self.recorded = recorded

    def session(self, **kw):
        recorded = self.recorded

        class _S:
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def run(self, cypher, params):
                return [_Record(r) for r in recorded]
        return _S()


def _recorded(mpns=None):
    row = dict(RECORDED)
    if mpns is not None:
        row = {**row, "mpns": list(mpns), "total": len(mpns)}
    return [row]


WHERE_W = {"verb_iri": where_used.VERB, "verb_local": "whereIsThisPartUsed",
           "input_uri": where_used.COMPONENT_INPUT_URI, "output_uri": where_used.OUTPUT_URI,
           "compatibility": "subject"}


def _walk(klass):
    return [dict(WHERE_W)] if klass == PCN else []


def _v_answer(mpns=None):
    return notice_parts.read_notice_parts(_Driver(_recorded(mpns)), RECORDED["notice"]["id"],
                                          caller_id=RECORDED["dropped_by"])


def _run_as(can_view=lambda program, who: True):
    async def run(member):
        return where_used.where_used(DS, member, caller_id="person", can_view_program=can_view)
    return run


def _w_results(v_rows, run=None, cap=None):
    cap = fo.load_follow_on_policy().cap if cap is None else cap
    return asyncio.run(fo.for_each(v_rows, "instance", run or _run_as(), cap))


def _w_row(rows):
    return rows[where_used.OUTPUT_URI]


# ---- the chain --------------------------------------------------------------------------------

def test_v_answers_the_notices_two_parts_and_its_row_class_is_component(rows):
    v = _v_answer()
    assert v["status"] == "ok" and v["output_uri"] == notice_parts.OUTPUT_URI
    assert [r["instance"] for r in v["rows"]] == [P184, P185]
    assert fo.row_class(rows[notice_parts.OUTPUT_URI]) == ("instance", PCN)


def test_question_c_end_to_end_offline(rows, on):
    # V: the notice's parts
    v = _v_answer()
    # the walk offers W from V, and W is accepted with V
    v_verb = {"verb_iri": notice_parts.VERB, "output_uri": v["output_uri"], "input_uri": "x"}
    offered = fo.offer_follow_ons([v_verb], rows, _walk)
    assert [(o["verb_iri"], o["follows"], o["follow_on_key"]) for o in offered] == [
        (where_used.VERB, notice_parts.VERB, "instance")]
    chosen = fo.accept([notice_parts.VERB, where_used.VERB], {where_used.VERB: notice_parts.VERB})
    assert chosen.accepted == [notice_parts.VERB, where_used.VERB] and chosen.refused == []
    # W: where-used for each part, under the shipped cap
    res = _w_results(v["rows"])
    assert (res.total, res.run, res.not_run, res.cap) == (2, 2, 0, 20)
    used_in = {i["member"]: sorted(r["end_item"] for r in i["answer"]["rows"]) for i in res.items}
    assert used_in == {P184: ["E1", "E2"], P185: ["E1"]}, "E3 has no sustained_under row: never served"
    # R: the reduction offered over W's row, and the count of end items without duplicates
    assert fo.follow_on_reductions(_w_row(rows)) == [Offer("count", "instance", "Count of distinct End item")]
    got = fo.reduce_follow_on(res, _w_row(rows), "count")
    assert isinstance(got, Counted), got
    assert (got.value, got.unit, got.count_before, got.count_after) == (2, "count", 3, 2)
    assert got.members == (E1, E2) and got.additive_over == ()
    assert got.label == "2 distinct End item (3 before 1 duplicate removed)"


def test_with_the_setting_off_nothing_is_offered_and_the_reduction_is_refused(rows, monkeypatch):
    monkeypatch.delenv(fo.REDUCTIONS_ENV, raising=False)
    res = _w_results(_v_answer()["rows"])
    assert [i["status"] for i in res.items] == ["ok", "ok"], "the for-each itself does not depend on it"
    assert fo.follow_on_reductions(_w_row(rows)) == []
    got = fo.reduce_follow_on(res, _w_row(rows))
    assert got == Refused("off", "FOLLOW_ON_REDUCTIONS is off")


def test_a_set_over_the_cap_is_refused_never_counted_in_part(rows, on):
    res = _w_results(_v_answer()["rows"], cap=1)
    assert (res.run, res.not_run) == (1, 1)
    got = fo.reduce_follow_on(res, _w_row(rows))
    assert isinstance(got, Refused) and got.rule == "over_cap"


def test_one_part_that_answers_no_refuses_the_count_and_the_others_still_show(rows, on):
    v = _v_answer(["5530-184", "5530-185", "5530-186"])
    res = _w_results(v["rows"])
    assert [i["status"] for i in res.items] == ["ok", "ok", "refused"]
    got = fo.reduce_follow_on(res, _w_row(rows))
    assert isinstance(got, Refused) and got.rule == "member_failed"
    assert notice_parts.COMPONENT_IRI_PREFIX + "5530-186" in got.detail
    assert P184 not in got.detail and P185 not in got.detail


def test_a_program_the_person_cannot_see_is_not_counted(rows, on):
    res = _w_results(_v_answer()["rows"], run=_run_as(lambda program, who: program != BRAVO))
    got = fo.reduce_follow_on(res, _w_row(rows))
    assert isinstance(got, Counted), got
    assert (got.value, got.count_before, got.members) == (1, 2, (E1,))


def test_an_answer_that_is_not_ws_output_is_refused(rows, on):
    res = _w_results(_v_answer()["rows"])
    res.items[0]["answer"] = {**res.items[0]["answer"], "output_uri": notice_parts.OUTPUT_URI}
    got = fo.reduce_follow_on(res, _w_row(rows))
    assert isinstance(got, Refused) and got.rule == "wrong_output"


def test_a_row_without_a_member_iri_is_refused_as_no_identity_not_as_a_failure(rows, on):
    """fin, 2026-12-08: nothing failed; the row is not a member (a remainder or summary row)."""
    res = _w_results(_v_answer()["rows"])
    answer = res.items[1]["answer"]
    res.items[1]["answer"] = {**answer, "rows": [{k: v for k, v in r.items() if k != "instance"}
                                                 for r in answer["rows"]]}
    got = fo.reduce_follow_on(res, _w_row(rows))
    assert got == Refused("no_member_identity",
                          f"row 0 of {P185} has no member IRI (a remainder or summary row)")


def test_only_count_is_built_for_follow_on_results(rows, on):
    res = _w_results(_v_answer()["rows"])
    got = fo.reduce_follow_on(res, _w_row(rows), "sum")
    assert isinstance(got, Refused) and got.rule == "not_built"


def test_a_w_row_with_no_row_class_offers_and_reduces_nothing(rows, on):
    matrix = next(r for u, r in rows.items() if u.endswith("#MaturityMatrix"))
    assert fo.row_class(matrix) is None
    assert fo.follow_on_reductions(matrix) == []
    got = fo.reduce_follow_on(_w_results(_v_answer()["rows"]), matrix)
    assert isinstance(got, Refused) and got.rule == "no_row_class"


# ---- the count reducer (C1-C3) ----------------------------------------------------------------

def test_count_dedupes_by_iri_and_states_both_counts():
    got = count([Member("a", None), Member("b", 5), Member("a", 7)], label="things")
    assert (got.value, got.unit, got.count_before, got.count_after, got.members) == (2, "count", 3, 2, ("a", "b"))
    assert got.label == "2 distinct things (3 before 1 duplicate removed)"
    two = count([Member("a", None)] * 3, label="things")
    assert two.label == "1 distinct things (3 before 2 duplicates removed)"
    assert count([Member("a", None)], label="things").label == "1 distinct things"


def test_count_reads_no_figure_and_is_additive_over_nothing():
    got = count([Member("a", "not a number", "USD"), Member("b", None)])
    assert isinstance(got, Counted) and got.value == 2 and got.additive_over == ()


def test_count_refuses_an_empty_set_and_a_failed_member():
    assert count([]) == Refused("empty", "no members to count")
    got = count([Member("a", None), Member("b", None, failure="refused: unknown_part"), Member("", None)])
    assert got == Refused("member_failed", "b: refused: unknown_part")


def test_count_refuses_a_row_with_no_member_iri_and_never_drops_it():
    got = count([Member("a", None), Member("", None), Member("b", None)])
    assert got == Refused("no_member_identity", "row 1 has no member IRI (a remainder or summary row)")


def test_count_is_offered_for_every_row_measures_or_none(rows):
    assert all(isinstance(reducers.count_offer(r), Offer) for r in rows.values())
    assert reducers.count_offer(_w_row(rows), "instance").text == "Count of distinct End item"
    assert reducers.count_offer(_w_row(rows)).text == "Count of distinct members"


def test_count_is_not_offered_over_a_member_that_has_no_iri(rows):
    """fin, 2026-12-08: a count dedupes by IRI, so an attribute dimension is refused, never guessed."""
    parts = rows[notice_parts.OUTPUT_URI]
    assert parts.dimensions["mpn"].refers_to[0] == "attribute"
    got = reducers.count_offer(parts, "mpn")
    assert isinstance(got, reducers.NotOffered) and "has no IRI" in got.reason
    assert isinstance(reducers.count_offer(parts, "no_such"), reducers.NotOffered)
    assert isinstance(reducers.count_offer(parts, "instance"), Offer)
