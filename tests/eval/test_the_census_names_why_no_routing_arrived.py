"""A census row with no `route_decision` event says what was seen, and why if the answer says why.

The runner reads the saved answer back (scripts/walk_census.py `_read_record`), and the gateway
writes `resolved_intent.failure_cause` on it. `judge` used to return before reading either, and
called the row an INSTRUMENT failure, which it has no way to know.

Run: uv run pytest tests/eval/test_the_census_names_why_no_routing_arrived.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_REPO / "src"))

from iagent_pure.walk_census import FAIL, PASS, CensusRow, judge  # noqa: E402

_CAUSE = {"exception": "answer_run_stalled", "message": "free text from the failing side",
          "where": "orchestrate_poll", "step": "dagster"}
_ROUTE = {"event": "route_decision", "data": {
    "action": {"iri": "mesh:whatFailedOnThisPart"},
    "handled_by": {"endpoint_url": "http://e/measure/what_failed_on_this_part"},
    "route_status": "matched", "fallback": False}}


def _row():
    return CensusRow(
        id="fixture-row", sheet="fixture", sheet_index=1, question="q", user="bob",
        persona="SAFETY_ENGINEER", domains=("SUSTAINMENT",), frontend_id="fx",
        expect_verb=None, expect_archetype=None, min_rows=0, dispositions=("drawn",),
    )


def _judge(*, events=("status", "status", "error", "stream_end"), **record):
    result = {"final": None, "events": [{"event": e, "data": {}} for e in events], **record}
    state, why = judge(_row(), result)
    assert state == FAIL
    assert "NO route_decision EVENT" in why[0]
    return "\n".join(why)


def test_a_failure_cause_on_the_saved_answer_is_printed():
    text = _judge(resolved_intent={"failure_cause": _CAUSE})
    for k in ("exception", "where", "step"):
        assert f"{k}={_CAUSE[k]!r}" in text
    assert _CAUSE["message"] not in text, "census output is committed; the free text stays out"


def test_the_events_that_did_arrive_are_named():
    assert "events seen: status x2, error, stream_end" in _judge(resolved_intent={})
    assert "events seen: none" in _judge(events=(), resolved_intent={})


def test_a_read_answer_with_no_cause_and_an_unread_one_are_told_apart():
    no_cause = _judge(resolved_intent={"subject_uri": "x"})
    unread = _judge(resolved_intent_error="HTTP 404")
    never = _judge()
    assert "records no failure_cause" in no_cause and "not read" not in no_cause
    assert "not read: HTTP 404" in unread and "records no failure_cause" not in unread
    assert "neither it nor an error" not in unread
    assert "not read" in never and "records no failure_cause" not in never


@pytest.mark.parametrize("record", [{}, {"resolved_intent": {"failure_cause": _CAUSE}},
                                    {"resolved_intent_error": "HTTP 404"}])
def test_the_row_does_not_say_which_side_is_at_fault(record):
    assert "INSTRUMENT" not in _judge(**record).upper()


def test_a_routed_answer_is_judged_and_prints_none_of_this():
    """The control: same cause on the record, but routing arrived, so the branch must not fire."""
    result = {"final": {"components": [{"archetype": "KNOWLEDGE_DOCUMENT"}]}, "events": [_ROUTE],
              "resolved_intent": {"failure_cause": _CAUSE}}
    assert judge(_row(), result) == (PASS, [])
