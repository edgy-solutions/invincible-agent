"""Failures with no recorded mode are listed apart, never ranked (architect, 2026-12-14).

THE RULING. `what_failed_on_this_part` ranks failure MODES. A failure whose source recorded no
mode (None, empty, or blank) used to be filed under a pseudo-mode, "unrecorded failure mode",
and ranked with the real ones. "Nobody recorded why" is not a cause, and it can be the largest
group, so ranking it put it first among "the top failure modes". Now only real modes are ranked;
the rest are listed in `no_recorded_mode` with their count and records, and every share is
taken out of ALL failures, so the rows' shares plus `no_recorded_mode.share_of_total` sum to 1.
"""
from __future__ import annotations

from agent_fleet.safety_agent import measures
from agent_fleet.safety_agent.entities import FailureRecord

PART = "PN-TEST-1"


def _rec(n, mode, platform):
    return FailureRecord(
        record_id=f"FR-{n:04d}",
        part_number=PART,
        platform=platform,
        system_of_record="relyence",
        failure_mode=mode,
        observed_on="2026-01-01",
        citation=f"relyence:R-{n:04d}",
    )


def _run(monkeypatch, modes):
    recs = [
        _rec(i, m, "PLT-ALPHA" if i % 2 else "PLT-BRAVO") for i, m in enumerate(modes, start=1)
    ]
    monkeypatch.setattr(measures.failure_source, "gather", lambda by, value: list(recs))
    monkeypatch.setattr(measures, "_visible_records", lambda rs: rs)
    return recs, measures.what_failed_on_this_part(part_number=PART)


CASE_1 = ["seal leak"] * 3 + ["connector corrosion"] * 2 + [None] * 4 + ["   "]


def test_a_mode_nobody_recorded_is_not_ranked(monkeypatch):
    recs, out = _run(monkeypatch, CASE_1)
    rows = out["rows"]
    assert out["refused"] is False
    assert [r["entity_id"] for r in rows] == ["seal leak", "connector corrosion"]
    assert [r["rank"] for r in rows] == [1, 2]
    assert [r["contribution"] for r in rows] == [3, 2]
    assert [r["share_of_total"] for r in rows] == [0.3, 0.2]
    assert all(r["entity_id"] != "unrecorded failure mode" for r in rows)
    assert all(r["entity_id"].strip() for r in rows)
    nm = [r for r in recs if not (r.failure_mode or "").strip()]
    apart = out["no_recorded_mode"]
    assert apart["count"] == 5
    assert apart["share_of_total"] == 0.5
    assert apart["record_ids"] == [r.record_id for r in nm]
    assert apart["citations"] == [r.citation for r in nm]
    assert apart["platforms"] == sorted({r.platform for r in nm})
    assert abs(sum(r["share_of_total"] for r in rows) + apart["share_of_total"] - 1) < 1e-9
    assert out["failure_count"] == 10
    assert len(out["failures"]) == 10
    assert "5 of 10 failure(s) have no recorded mode and are not ranked." in out["note"]


def test_the_largest_group_having_no_mode_does_not_put_it_first(monkeypatch):
    _, out = _run(monkeypatch, ["seal leak"] + [None] * 6)
    top = out["rows"][0]
    assert top["rank"] == 1 and top["entity_id"] == "seal leak"
    assert top["share_of_total"] == round(1 / 7, 4)
    assert out["no_recorded_mode"]["count"] == 6


def test_a_part_whose_failures_all_lack_a_mode_ranks_nothing_and_lists_them_all(monkeypatch):
    _, out = _run(monkeypatch, [None] * 3)
    assert out["refused"] is False
    assert out["rows"] == []
    assert out["no_recorded_mode"]["count"] == 3
    assert out["no_recorded_mode"]["share_of_total"] == 1.0
    assert "3 of 3" in out["note"]


def test_when_every_failure_has_a_mode_the_apart_list_is_present_and_empty(monkeypatch):
    _, out = _run(monkeypatch, ["a", "a", "b"])
    assert out["no_recorded_mode"] == {
        "count": 0,
        "share_of_total": 0.0,
        "platforms": [],
        "record_ids": [],
        "citations": [],
    }
    assert abs(sum(r["share_of_total"] for r in out["rows"]) - 1) < 0.01
    assert "no recorded mode" not in out["note"]


def test_the_per_record_failures_list_keeps_the_null_mode(monkeypatch):
    _, out = _run(monkeypatch, CASE_1)
    modes = [f["failure_mode"] for f in out["failures"]]
    assert modes.count(None) == 4
    assert modes.count("   ") == 1
    assert modes.count("seal leak") == 3


def test_CONTROL_the_old_ranking_is_what_the_first_test_rejects(monkeypatch):
    recs, out = _run(monkeypatch, CASE_1)
    old: dict = {}
    for r in recs:
        old.setdefault(r.failure_mode or "unrecorded failure mode", []).append(r)
    old_order = sorted(old.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    assert old_order[0][0] == "unrecorded failure mode"
    assert len(old_order[0][1]) == 4
    assert out["rows"][0]["entity_id"] != old_order[0][0]
