"""The dispatch feeds the answer's account: execute_subtask driven with a stubbed engine.

The kit `test_the_answer_states_what_it_did_not_answer.py` builds results by hand; these tests
go through `execute_subtask` itself, so the wiring (refused slots in, 422 window refusal in,
account out on the success result) is under test.

Run: uv run pytest tests/routing/test_the_dispatch_feeds_the_account.py -q
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

_REPO = Path(__file__).resolve().parents[2]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from src.iagent.defs import dynamic_supervisor as ds  # noqa: E402
from iagent_pure.answer_account import conditions_from_refused_slots  # noqa: E402


class _Log:
    def __getattr__(self, name):
        return lambda *a, **k: None


class _Ctx:
    run_id = "run-1"
    log = _Log()

    def get_mapping_key(self):
        return "task_0"

    def log_event(self, ev):
        pass

    def add_output_metadata(self, md):
        pass


class _Cfg:
    user_query = "how many on lot 4"
    user_persona = "PORTFOLIO_LEAD"
    user_email = ""
    user_id = "u"
    trace_id = "t"
    session_id = "s"
    thread_id = "th"
    entitled_domains = ["MAINTENANCE"]
    entity_refs = None
    pre_resolved = None
    predicate_fallback_score_threshold = 0.5
    spoken_slot = ""
    spoken_answer = ""
    bound_slots = None
    slots = None


_TASK = {"sub_query": "how many on lot 4"}
_WINDOW_DECL = {"name": "window", "type": "list[str]", "required": False,
                "kind": "spoken-optional", "values": ["last quarter", "FY26-06"]}
_MSG = "That window is after the data's cut-off."
_BAD_SLOT = {"name": "window", "reason": "not_on_list", "spoken": "lastish"}


class _Resp:
    headers: dict = {}

    def __init__(self, status=200, body=None):
        self.status_code = status
        self._body = {"summary": "answered", "components": [{"rows": []}], "status": "ok"} if body is None else body
        self.text = ""

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise ds.requests.exceptions.HTTPError(f"{self.status_code}", response=self)


@pytest.fixture
def drive(monkeypatch):
    seen: dict = {}

    def _run(*, response, refusals=()):
        pred = {
            "verb_iri": "mesh:aVerb", "score": 0.9, "owner_persona": "DATA_ENGINEER",
            "endpoint": "http://engine.invalid/measure/x", "domains": ["MAINTENANCE"],
            "slots": json.dumps([_WINDOW_DECL]),
        }
        monkeypatch.setattr(ds, "_classify_route", lambda *a, **k: (
            ds._ROUTING_MATCHED, pred, {"subject_uri": "mesh:Lot"}))
        monkeypatch.setattr(ds, "_log_subtask_route_assets", lambda *a, **k: None)
        monkeypatch.setattr(ds, "_make_enumerator", lambda *a, **k: (lambda *x, **y: None))
        monkeypatch.setattr(ds, "_raise_if_identity_failed", lambda *a, **k: None)
        monkeypatch.setattr(ds, "_fill_slots_from_query", lambda *a, **k: SimpleNamespace(
            slots={}, resolution={}, fill_slots="", refusals=tuple(refusals)))
        monkeypatch.setattr(ds, "_call_engine_a_fallback",
                            lambda *a, **k: {"route_status": "no_match", "expert_response": {}})
        real = ds._refused_slot_records

        def _spy(*a, **k):
            seen["records"] = real(*a, **k)
            return seen["records"]

        monkeypatch.setattr(ds, "_refused_slot_records", _spy)
        monkeypatch.setattr(ds.requests, "post", lambda *a, **k: response)
        out = ds.execute_subtask.compute_fn.decorated_fn(_Ctx(), _Cfg(), dict(_TASK))
        return out, seen.get("records")
    return _run


def test_a_refused_slot_on_a_route_that_answers_reaches_the_accounts_conditions(drive):
    out, records = drive(response=_Resp(), refusals=[_BAD_SLOT])
    assert out["disposition"] == "route"
    assert records, "the dispatch produced no refused-slot record, so the test proves nothing"
    assert out["account"] is not None
    expected = conditions_from_refused_slots(records)
    assert expected
    assert out["account"]["conditions"] == expected
    assert expected[0]["slot"] == "window" and expected[0]["spoken"] == "lastish"


def _refusal_body_nested():
    return {"detail": {"window_refused": "window_after_cutoff",
                       "asked": ["next quarter"], "message": _MSG}}


def _refusal_body_flat():
    return {"window_refused": "window_after_cutoff", "asked": ["next quarter"], "message": _MSG}


@pytest.mark.parametrize("body", [_refusal_body_nested(), _refusal_body_flat()],
                         ids=["detail-wrapped", "body-level (no top-level detail)"])
def test_a_422_window_refusal_is_a_refusal_not_an_outage(drive, body):
    out, _ = drive(response=_Resp(422, body))
    er = out["expert_response"]
    assert er.get("status") != "engine_unreachable"
    assert "transport_failure" not in json.dumps(out, default=str)
    assert er["window_refused"] == "window_after_cutoff"
    assert er["message"] == _MSG
    acct = out["account"]
    assert acct is not None
    cond = [c for c in acct["conditions"] if c["status"] == "not_applied"]
    assert len(cond) == 1 and cond[0]["reason"] == "refused"
    assert cond[0]["detail"] == _MSG
    assert (acct["asks"][0]["status"], acct["asks"][0]["reason"]) == ("not_answered", "refused")
