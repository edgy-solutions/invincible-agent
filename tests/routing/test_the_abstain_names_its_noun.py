"""An arity abstain names the thing it needed, and claims nothing it did not look for.

D-6 of the eighteen: "analyse sensor_readings_hourly" routed to `mesh:analyzeDataset`, a verb
that works on ONE dataset and declares no spoken-mandatory slot. The arity precondition at
`decide_subtask_disposition` abstained, correctly, but built the abstain with no `slot`, so
`ask_message` printed

    I need a  and there are none to choose from yet. Nothing was run.

Two faults in one sentence: the noun is blank, and "none to choose from" is a claim about a
list nobody enumerated. The precondition fires because there was NOTHING TO ASK, not because
an enumeration came back empty.

The noun is the verb's own input class -- `predicate["input_uri"]`, which both predicate
shapes carry (Engine O's search row and `predicate_from_compat_record`). It rides in `slot`,
so the card's prose, its structured data and the answer's account all name it.

Run: uv run pytest tests/routing/test_the_abstain_names_its_noun.py -q
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

_REPO = Path(__file__).resolve().parents[2]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from src.iagent.defs import dynamic_supervisor as ds  # noqa: E402
from iagent_pure.slot_disposition import ABSTAIN, ASK, Disposition, ask_message  # noqa: E402

_DATASET = "http://invincible-agent/idp#Dataset"


# -- doubles (the shape of test_the_subtask_result_carries_its_disposition's) ---------------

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
    user_query = "analyse sensor_readings_hourly"
    user_persona = "DATA_ENGINEER"
    user_email = ""
    user_id = "u"
    trace_id = "t"
    session_id = "s"
    thread_id = "th"
    entitled_domains = ["DATA_ENGINEERING"]
    entity_refs = None
    pre_resolved = None
    predicate_fallback_score_threshold = 0.5
    spoken_slot = ""
    spoken_answer = ""
    bound_slots = None
    slots = None


_TASK = {"sub_query": "analyse sensor_readings_hourly"}


def _d6_predicate(**over):
    """analyzeDataset as the compat walk hands it over: flagged, no declarations."""
    return {
        "verb_iri": "mesh:analyzeDataset", "verb_type": "analyzeDataset",
        "input_uri": _DATASET, "score": 0.9, "owner_persona": "DATA_STEWARD",
        "endpoint": "http://engine.invalid/analyze_data", "domains": ["DATA_ENGINEERING"],
        "slots": [], "needs_instance": True, **over,
    }


def _post_must_not_run(*a, **k):
    raise AssertionError("the abstain dispatched")


@pytest.fixture
def drive(monkeypatch):
    def _run(predicate):
        monkeypatch.setattr(
            ds, "_classify_route",
            lambda *a, **k: (ds._ROUTING_MATCHED, predicate, {"subject_uri": _DATASET}),
        )
        monkeypatch.setattr(ds, "_log_subtask_route_assets", lambda *a, **k: None)
        monkeypatch.setattr(ds, "_make_enumerator", lambda *a, **k: (lambda *x, **y: None))
        monkeypatch.setattr(ds, "_raise_if_identity_failed", lambda *a, **k: None)
        monkeypatch.setattr(
            ds, "_fill_slots_from_query",
            lambda *a, **k: SimpleNamespace(slots={}, resolution={}, fill_slots=""),
        )
        monkeypatch.setattr(
            ds, "_call_engine_a_fallback",
            lambda *a, **k: {"route_status": "no_match", "expert_response": {}},
        )
        monkeypatch.setattr(ds, "get_datahub_context", lambda *a, **k: "")
        monkeypatch.setattr(ds.requests, "post", _post_must_not_run)
        return ds.execute_subtask.compute_fn.decorated_fn(_Ctx(), _Cfg(), dict(_TASK))
    return _run


# -- the failing question ---------------------------------------------------------------

def test_D6_the_abstain_is_still_an_abstain(drive):
    """The control: the precondition still refuses to dispatch. Passes before and after."""
    out = drive(_d6_predicate())
    assert out["disposition"] == ABSTAIN


def test_D6_the_reply_names_a_dataset(drive):
    summary = drive(_d6_predicate())["expert_response"]["summary"]
    assert "I need a  " not in summary
    assert "dataset" in summary, summary


def test_D6_the_reply_claims_no_list_it_never_read(drive):
    summary = drive(_d6_predicate())["expert_response"]["summary"]
    assert "none to choose from" not in summary, summary
    assert "Nothing was run." in summary


def test_D6_the_card_and_the_account_carry_the_noun(drive):
    out = drive(_d6_predicate())
    assert out["expert_response"]["structured_data"]["slot"] == "dataset"
    (ask,) = out["account"]["asks"]
    assert ask["slot"] == "dataset"


# -- the noun comes from the class, and only from the class ------------------------------

@pytest.mark.parametrize("iri, noun", [
    (_DATASET, "dataset"),
    ("http://invincible-agent/mesh#DatasetAnalysisRequest", "dataset_analysis_request"),
    ("mesh:ProgramPhase", "program_phase"),
    ("http://example.invalid/onto/Lot", "lot"),
])
def test_the_noun_is_the_input_class_local_name(drive, iri, noun):
    out = drive(_d6_predicate(input_uri=iri))
    assert out["expert_response"]["structured_data"]["slot"] == noun


def test_no_input_class_still_says_something_and_invents_nothing(drive):
    summary = drive(_d6_predicate(input_uri=""))["expert_response"]["summary"]
    assert "I need a  " not in summary
    assert "none to choose from" not in summary
    assert "Nothing was run." in summary


# -- the rest of ask_message is untouched -------------------------------------------------

def test_an_enumerated_empty_abstain_keeps_its_sentence():
    """A slot abstain that DID enumerate and found nothing keeps today's words."""
    msg = ask_message(Disposition(action=ABSTAIN, slot="program_id", reason="empty"))
    assert msg == "I need a program and there are none to choose from yet. Nothing was run."


def test_a_spoken_abstain_keeps_its_sentence():
    msg = ask_message(Disposition(action=ABSTAIN, slot="lot", spoken="Lot 99"))
    assert msg == "I could not find anything called 'Lot 99'. Nothing was run."


def test_an_ask_is_untouched():
    from iagent_pure.slot_disposition import Option
    msg = ask_message(Disposition(action=ASK, slot="lot_id",
                                  options=(Option("3", "Lot 3"), Option("4", "Lot 4"))))
    assert msg == "Which lot did you mean? Options: Lot 3, Lot 4."
