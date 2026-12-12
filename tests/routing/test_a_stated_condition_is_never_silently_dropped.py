"""A condition the person stated, but which did not reach the verb, is recorded on the answer.

Four seams: engine O's structured `refusals`, the supervisor carrying them, the pure
`unplaced_phrases`, and `refused_slots` on the slots-decision materialization (stages).

Run: uv run pytest tests/routing/test_a_stated_condition_is_never_silently_dropped.py -q
"""
from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

_REPO = Path(__file__).resolve().parents[2]
for _p in (str(_REPO), str(_REPO / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from src.iagent.defs import dynamic_supervisor as ds  # noqa: E402
from iagent_pure.unplaced_phrases import unplaced_phrases  # noqa: E402

_DECL = [{"name": "window", "kind": "spoken-optional", "type": "list[str]",
          "values": ["last quarter", "FY26-06"]}]


# -- 1. engine O ------------------------------------------------------------------------

def test_engine_o_not_on_list_is_structured_and_never_reveals_the_values(monkeypatch):
    pytest.importorskip("rdflib")
    from agent_fleet.ontology_service import main as eo
    from tests._helpers.verified_caller import install as _install_caller
    _install_caller(monkeypatch, eo, "tester@example.com", ["SUSTAINMENT"])

    class _Filled:
        slots_json = '{"group_by": "by_vibes"}'
        confidence = 0.9
        reasoning = "stub"

    async def _fake(**kw):
        return _Filled()

    monkeypatch.setattr(eo.b, "FillVerbSlots", _fake)
    decl = [{"name": "group_by", "kind": "spoken-optional", "type": "str",
             "values": ["initiative", "org"]}]
    req = eo.FillSlotsRequest(query="q", verb_iri="mesh:planFundingGap",
                              declarations=json.dumps(decl), user_email="tester@example.com")
    r = asyncio.run(eo.fill_slots(req))
    assert r.slots == {} and any("by_vibes" in x for x in r.refused)
    assert r.refusals == [{"name": "group_by", "reason": "not_on_list", "spoken": "by_vibes"}]
    blob = json.dumps(r.refusals)
    assert "initiative" not in blob and "org" not in blob and "values" not in blob


def _eo_fill(monkeypatch, raw, decl, resolve=None):
    pytest.importorskip("rdflib")
    from agent_fleet.ontology_service import main as eo
    from tests._helpers.verified_caller import install as _install_caller
    _install_caller(monkeypatch, eo, "tester@example.com", ["SUSTAINMENT"])

    class _Filled:
        slots_json = json.dumps(raw)
        confidence = 0.9
        reasoning = "stub"

    async def _fake(**kw):
        return _Filled()

    monkeypatch.setattr(eo.b, "FillVerbSlots", _fake)
    if resolve is not None:
        monkeypatch.setattr(eo, "_resolve_instance", resolve)
    req = eo.FillSlotsRequest(query="q", verb_iri="mesh:v", declarations=json.dumps(decl),
                              user_email="tester@example.com")
    return asyncio.run(eo.fill_slots(req))


def test_engine_o_undeclared_is_structured(monkeypatch):
    r = _eo_fill(monkeypatch, {"sort": "desc"}, [{"name": "a", "kind": "spoken-optional", "type": "str"}])
    assert r.refusals == [{"name": "sort", "reason": "undeclared", "spoken": "desc"}]


def test_engine_o_required_empty_is_structured(monkeypatch):
    r = _eo_fill(monkeypatch, {"must": ""}, [{"name": "must", "kind": "spoken-mandatory", "type": "str"}])
    assert r.refusals == [{"name": "must", "reason": "required_empty", "spoken": ""}]


def test_engine_o_bare_string_for_list_is_structured(monkeypatch):
    r = _eo_fill(monkeypatch, {"window": "last quarter"},
                 [{"name": "window", "kind": "spoken-optional", "type": "list[str]"}])
    assert r.refusals == [{"name": "window", "reason": "bare_string_for_list", "spoken": "last quarter"}]


def test_engine_o_unresolved_referent_is_structured(monkeypatch):
    async def _none(*a, **k):
        return "", {"instance_match": "empty"}

    r = _eo_fill(monkeypatch, {"site": "Aurora"},
                 [{"name": "site", "kind": "spoken-optional", "type": "str", "referent": "mesh:Site"}],
                 resolve=_none)
    assert r.refusals == [{"name": "site", "reason": "unresolved:empty", "spoken": "Aurora"}]


# -- 2. supervisor carries them ---------------------------------------------------------

class _Log:
    def __getattr__(self, name):
        return lambda *a, **k: None


class _Context:
    log = _Log()


def _fill_with(monkeypatch, body):
    class _Resp:
        status_code = 200

        def json(self):
            return body

    monkeypatch.setattr(ds.requests, "post", lambda url, json=None, timeout=None: _Resp())
    return ds._fill_slots_from_query(_Context(), query="q", verb_iri="mesh:v", declarations=[])


def test_the_supervisor_carries_engine_refusals_and_drops_malformed(monkeypatch):
    good = {"name": "window", "reason": "not_on_list", "spoken": "lastish"}
    out = _fill_with(monkeypatch, {"slots": {}, "resolution": {}, "refusals": [
        good, "junk", {"reason": "x"}, {"name": "", "reason": "x"}, {"name": 5}, None]})
    assert list(out.refusals) == [good]


def test_no_refusals_key_is_an_empty_tuple(monkeypatch):
    assert _fill_with(monkeypatch, {"slots": {}, "resolution": {}}).refusals == ()
    assert ds._FillResult({}, {}).refusals == ()


# -- 3/4. the pure function, with its control -------------------------------------------

_Q = "top three accounts last quarter"


def test_a_spoken_list_value_nobody_placed_is_named():
    assert unplaced_phrases(_Q, _DECL, {}, []) == [
        {"name": "window", "reason": "not_extracted", "spoken": "last quarter"}]


def test_CONTROL_the_same_question_with_the_slot_accepted_names_nothing():
    assert unplaced_phrases(_Q, _DECL, {"window": ["last quarter"]}, []) == []
    assert len(unplaced_phrases(_Q, _DECL, {}, [])) == 1


def test_an_already_refused_slot_is_not_named_twice():
    assert unplaced_phrases(_Q, _DECL, {}, ["window"]) == []


def test_no_match_inside_a_word_before():
    assert unplaced_phrases("top accounts xlast quarter", _DECL, {}, []) == []


def test_no_match_inside_a_word_after():
    assert unplaced_phrases("top accounts last quarterly", _DECL, {}, []) == []


def test_the_longest_match_wins_and_is_spelled_as_in_the_query():
    decl = [{"name": "window", "values": ["last", "Last Quarter", "quarter"]}]
    assert unplaced_phrases("show LAST QUARTER please", decl, {}, [])[0]["spoken"] == "LAST QUARTER"


def test_short_values_and_open_slots_are_ignored_and_order_is_by_name():
    decl = [{"name": "zeta", "values": ["red"]}, {"name": "alpha", "values": ["red", "ab"]},
            {"name": "open"}]
    got = unplaced_phrases("the red one", decl, {}, [])
    assert [r["name"] for r in got] == ["alpha", "zeta"]
    assert unplaced_phrases("ab", [{"name": "x", "values": ["ab"]}], {}, []) == []


# -- 5. through execute_subtask ---------------------------------------------------------

_ASSET = "subtask_slots_decision"


class _Stop(BaseException):
    pass


class _Ctx:
    run_id = "run-1"
    log = _Log()

    def __init__(self):
        self.events = []

    def get_mapping_key(self):
        return "task_0"

    def log_event(self, ev):
        key = list(ev.asset_key.path)
        self.events.append((key, {k: v.value for k, v in ev.metadata.items()}))
        if key == [_ASSET]:
            raise _Stop()


def _cfg(label=False):
    return SimpleNamespace(
        user_query=_Q, user_persona="DATA_ENGINEER", user_email="alice@example.com",
        trace_id="t", session_id="s", thread_id="th", entitled_domains=["MAINTENANCE"],
        entity_refs=None, pre_resolved=None, predicate_fallback_score_threshold=0.5,
        slots=None, spoken_slot="", spoken_answer="", bound_slots=None, message_is_label=label)


_PRED = {"verb_iri": "mesh:goodVerb", "score": 0.9, "endpoint": "http://x",
         "owner_persona": "DATA_ENGINEER",
         "slots": [
             {"name": "window", "kind": "spoken-optional", "type": "list[str]",
              "values": ["last quarter", "FY26-06"]},
             {"name": "group_by", "kind": "spoken-optional", "type": "str"},
             {"name": "region", "kind": "spoken-optional", "type": "str",
              "values": ["emea", "apac"]},
         ]}
_TEL = {"fallback_reason": "", "subject_uri": "mesh:Lot", "subject_instance_id": "",
        "subject_instance_label": ""}


def _drive(monkeypatch, filled, label=False):
    monkeypatch.setattr(ds, "_fill_slots_from_query", lambda *a, **k: filled)
    monkeypatch.setattr(ds, "_classify_route",
                        lambda *a, **k: (ds._ROUTING_MATCHED, dict(_PRED), dict(_TEL)))
    monkeypatch.setattr(ds, "_log_subtask_route_assets", lambda *a, **k: None)
    ctx = _Ctx()
    with pytest.raises(_Stop):
        ds.execute_subtask.compute_fn.decorated_fn(ctx, _cfg(label), {"sub_query": _Q + " emea"})
    return json.loads(ctx.events[-1][1]["refused_slots"])


def test_refused_slots_carries_all_three_stages_without_duplicates(monkeypatch):
    filled = SimpleNamespace(
        slots={"sort": "desc", "region": "mars"}, resolution={}, fill_slots="",
        refusals=({"name": "region", "reason": "not_on_list", "spoken": "mars"},
                  {"name": "sort", "reason": "undeclared", "spoken": "desc"}))
    recs = _drive(monkeypatch, filled)
    by = {r["name"]: r for r in recs}
    assert len(recs) == len(by), recs
    assert by["sort"]["stage"] == "acceptance"       # earliest stage wins, no second row
    assert by["window"] == {"name": "window", "reason": "not_extracted",
                            "spoken": "last quarter", "stage": "not_extracted"}
    assert by["region"]["stage"] == "acceptance"


def test_extraction_stage_appears_when_acceptance_did_not_refuse(monkeypatch):
    filled = SimpleNamespace(
        slots={}, resolution={}, fill_slots="",
        refusals=({"name": "region", "reason": "not_on_list", "spoken": "mars"},))
    by = {r["name"]: r for r in _drive(monkeypatch, filled)}
    assert by["region"]["stage"] == "extraction"
    assert by["window"]["stage"] == "not_extracted"


def test_a_label_records_no_not_extracted(monkeypatch):
    filled = SimpleNamespace(slots={}, resolution={}, fill_slots="", refusals=())
    assert _drive(monkeypatch, filled, label=True) == []


def test_the_stages_are_ordered_acceptance_extraction_not_extracted():
    acc = [SimpleNamespace(name="a", reason="undeclared", spoken="x")]
    ext = [{"name": "b", "reason": "not_on_list", "spoken": "y"}]
    unp = [{"name": "c", "reason": "not_extracted", "spoken": "z"}]
    recs = ds._refused_slot_records(acc, ext, unp)
    assert [r["stage"] for r in recs] == ["acceptance", "extraction", "not_extracted"]
    assert [r["name"] for r in recs] == ["a", "b", "c"]


def test_an_extraction_refused_slot_is_not_also_logged_as_not_extracted(monkeypatch):
    logged = []

    class _RecLog:
        def __getattr__(self, name):
            return lambda *a, **k: logged.append((name, a))

    filled = SimpleNamespace(
        slots={}, resolution={}, fill_slots="",
        refusals=({"name": "window", "reason": "not_on_list", "spoken": "last quarter"},))
    monkeypatch.setattr(_Ctx, "log", _RecLog())
    recs = _drive(monkeypatch, filled)
    assert [r for r in recs if r["name"] == "window"] == [
        {"name": "window", "reason": "not_on_list", "spoken": "last quarter", "stage": "extraction"}]
    assert not any(a and a[0].startswith("slot_not_extracted") and "window" in str(a)
                   for n, a in logged)
