"""NO EMPTY ANSWERS, parts a and c, on the answer account (Lane 1, on 74's record).

a: a slot abstain is not_answered / no_match, from (slot, spoken) alone.
c: an engine reply presentation would render as "No content available." is not_answered /
   engine_empty; zero rows is an answer.

Run:  uv run pytest tests/routing/test_no_empty_answers.py -q
"""
from __future__ import annotations

import copy
import inspect
import json
import re

import pytest

from iagent_pure import answer_account as aa
from iagent_pure.answer_account import (
    abstain_entry, account_entry, account_from_results, render_account, reply_is_empty,
)
from iagent_pure.slot_disposition import ABSTAIN, ASK, ROUTE, Disposition
from src.iagent.defs import dynamic_supervisor as ds

PLACEHOLDER = "No content available."


def _text(entry) -> str:
    return render_account(account_from_results([{"account": entry}]))


def _no_task(entry) -> dict:
    e = copy.deepcopy(entry)
    for a in e["asks"]:
        a.pop("task", None)
    return e


def _dump(x) -> str:
    return json.dumps(x, sort_keys=True)


# ---- part a ---------------------------------------------------------------------------------

def test_A1_abstain_with_spoken_is_no_match_and_says_nothing_was_searched():
    e = abstain_entry("How many NCRs on Apollo?", "project_id", "Apollo")
    a = e["asks"][0]
    assert (a["status"], a["reason"], a["slot"], a["spoken"]) == (
        "not_answered", "no_match", "project_id", "Apollo")
    t = _text(e)
    assert "'Apollo'" in t and "nothing was searched" in t and "No project matched" in t


def test_A2_abstain_without_spoken_uses_the_no_spoken_sentence_and_the_display_slot():
    e = abstain_entry("How many NCRs?", "project_id", None)
    assert e["asks"][0]["reason"] == "no_match" and e["asks"][0]["spoken"] is None
    assert _text(e) == (
        "Not answered: How many NCRs. No project was named that could be matched; nothing was "
        "searched, so this says nothing about what the documents contain.")
    assert "project_id" not in _text(abstain_entry("q?", "plant_site_id", ""))
    assert "plant site" in _text(abstain_entry("q?", "plant_site_id", ""))


def test_A2b_no_slot_at_all_falls_to_the_generic_line():
    assert _text(abstain_entry("Which?", None, None)) == "Not answered: Which."


def _d(action, **over):
    base = dict(action=action, slot="project_id", spoken="Apollo")
    base.update(over)
    return Disposition(**base)


def test_A3_ask_and_route_are_not_no_match():
    # the supervisor only builds an abstain entry for ABSTAIN; the other two keep _account_of
    src = inspect.getsource(ds.execute_subtask)
    for action in (ASK, ROUTE):
        d = _d(action)
        assert d.action != ABSTAIN
    ask_er = {"status": "ask", "message": "Which project?", "slot": "project_id"}
    for er in (ask_er, {"summary": "ok"}):
        e = ds._account_of("q?", er, [])
        assert e["asks"][0]["reason"] != "no_match" and e["asks"][0]["status"] == "answered"
    assert "if disposition.action == ABSTAIN" in src


_OTHER = dict(
    found=[{"id": "P1", "name": "Apollo Two"}], options=["P1", "P2"], total_count=7,
    scoped_by={"domain": "d"}, reason="no_candidate", detail="x", option_source="entitled",
    truncated_from=50, free_text_reason="r", bound_slots_offered=["a"],
)


def test_A4_nothing_but_slot_and_spoken_reaches_the_entry_or_its_words():
    fields = set(Disposition.__dataclass_fields__) if hasattr(Disposition, "__dataclass_fields__") else set()
    for k in _OTHER:
        if fields:
            assert k in fields, k
    plain = _d(ABSTAIN)
    loaded = _d(ABSTAIN, **_OTHER)
    refused = [{"name": "window", "reason": "not_extracted", "spoken": "last quarter",
                "stage": "not_extracted"}]
    for spoken in ("Apollo", None):
        p = _d(ABSTAIN, spoken=spoken)
        l = _d(ABSTAIN, spoken=spoken, **_OTHER)
        ep = ds._abstain_account_of("q?", p, refused)
        el = ds._abstain_account_of("q?", l, refused)
        assert _dump(_no_task(ep)) == _dump(_no_task(el))
        assert _text(ep) == _text(el)
    assert plain.found != loaded.found


# One record per mapping of conditions_from_refused_slots (not extracted, not on the list, any
# other refusal), so an entry that drops, empties or re-derives its conditions cannot match.
_REFUSED_RECORDS = [
    {"name": "window", "reason": "not_extracted", "spoken": "last quarter", "stage": "not_extracted"},
    {"name": "program_id", "reason": "not_on_list", "spoken": "Apollo", "stage": "resolve"},
    {"name": "plant_site_id", "reason": "ambiguous", "spoken": "North", "stage": "resolve"},
]


def test_A4b_an_abstain_carries_the_conditions_of_its_refused_slots():
    want = aa.conditions_from_refused_slots(_REFUSED_RECORDS)
    assert len(want) == len(_REFUSED_RECORDS)
    assert abstain_entry("q?", "project_id", "Apollo", _REFUSED_RECORDS)["conditions"] == want
    for spoken in ("Apollo", None):
        e = ds._abstain_account_of("q?", _d(ABSTAIN, spoken=spoken), _REFUSED_RECORDS)
        assert e["conditions"] == want


def test_A5_the_supervisors_abstain_return_carries_the_no_match_account():
    """Source-window seal (a real execute_subtask drive needs the whole routing stack): the
    ask-card return's account is the abstain entry exactly when the action is ABSTAIN, else
    the inline `_account_of`; and the helper itself, run for real, gives the no_match entry."""
    src = inspect.getsource(ds.execute_subtask)
    i = src.index("ask_card(")
    window = src[i:i + 900]
    assert '"account": (' in window
    assert "_abstain_account_of(sub_query, disposition, _refused_records)" in window
    assert "if disposition.action == ABSTAIN" in window
    assert "else _account_of(sub_query, _ask_er, _refused_records)" in window
    e = ds._abstain_account_of("q?", _d(ABSTAIN), [])
    assert e["asks"][0]["reason"] == "no_match"


# ---- part c ---------------------------------------------------------------------------------

# presentation fences ANY non-empty dict as flat content, so `{"summary": "", "structured_data":
# None}` is not placeholder there and is not empty here: only {} and None are.
EMPTY = [{}, None]
FENCED_NULLS = [{"summary": "", "structured_data": None}, {"summary_text": ""},
                {"structured_data": "null"}]
ANSWERS = FENCED_NULLS + [{"structured_data": []}, {"structured_data": {"rows": []}},
           {"summary": "Three NCRs."}, {"summary_text": "Three."},
           {"structured_data": "[]"}, {"ncr_count": 0, "unit": "each"}]


@pytest.mark.parametrize("er", EMPTY)
def test_C1_an_empty_reply_is_engine_empty(er):
    e = account_entry({"sub_query": "How many NCRs?", "expert_response": er})
    a = e["asks"][0]
    assert (a["status"], a["reason"], a["detail"], a["slot"]) == (
        "not_answered", "engine_empty", None, None)
    assert _text(e) == (
        "Not answered: How many NCRs. The search ran but returned nothing to show; this does "
        "not mean there is nothing to find.")


@pytest.mark.parametrize("er", ANSWERS)
def test_C2_zero_rows_a_summary_or_a_flat_measure_is_answered(er):
    e = account_entry({"sub_query": "q?", "expert_response": er})
    assert e["asks"][0]["status"] == "answered"
    assert _text(e) == ""


def test_C2b_refusal_and_unreachable_keep_their_reasons_over_empty():
    assert account_entry({"sub_query": "q", "expert_response": {"refused": True}})[
        "asks"][0]["reason"] == "refused"
    assert account_entry({"sub_query": "q", "expert_response": {"status": "engine_unreachable"}})[
        "asks"][0]["reason"] == "unreachable"


def _presentation():
    return pytest.importorskip("agent_fleet.presentation_agent.main")


_JOIN_CASES = EMPTY + ANSWERS + [
    {"pages": [{"n": 1}], "subject": "s"},          # docs passthrough: structure beside markdown
    {"abstained": True, "reason": "none"},
]


@pytest.mark.parametrize("er", _JOIN_CASES, ids=lambda e: json.dumps(e, default=str)[:60])
def test_C3_join_empty_iff_presentation_writes_the_placeholder(er):
    pm = _presentation()
    # raw_data as the supervisor hands it: the LIST of subtask wrappers
    raw = [{"persona": "p", "sub_query": "q?", "predicate_verb_iri": "v",
            "route_status": "matched", "expert_response": er}]
    md = pm._render_document_deterministic(raw, "p", None)["components"][0]["markdown_content"]
    docs_structure = bool(pm._docs_explanation_passthrough(er))
    if docs_structure:
        # the placeholder is the markdown, but the engine's own structure is drawn beside it:
        # an answer, so deliberately NOT empty (the one departure from the iff)
        assert md == PLACEHOLDER and reply_is_empty(er) is False
    else:
        assert (md == PLACEHOLDER) == reply_is_empty(er)


# gate metadata engines really attach: docs_agent/main.py `withheld`, docs_agent/entitlement.py
# `withheld: True`, the gateway's `denied_*`. `filtered_count` and `redacted` are INVENTED keys,
# no engine sends them; they stand for any other gate field.
# Any such key makes the reply a non-empty dict, which presentation fences as content, so the
# reply is answered; the seal is that no count or flag changes the entry or the words.
_GATE = [{"withheld": True}, {"withheld": 4, "filtered_count": 9, "redacted": True},
         {"denied_assets": ["a"], "denied_n": 2},
         {"summary": "", "structured_data": None, "withheld": 3, "hidden": 1, "filtered": 5},
         {"withheld": 0}]


def test_C4_withheld_and_absent_are_one_entry_and_one_text():
    bare_none = account_entry({"sub_query": "q?", "expert_response": None})
    bare_dict = account_entry({"sub_query": "q?", "expert_response": {}})
    assert _dump(bare_none) == _dump(bare_dict)
    flat = account_entry({"sub_query": "q?", "expert_response": {"x": 1}})
    for gate in _GATE:
        g = account_entry({"sub_query": "q?", "expert_response": dict(gate)})
        assert reply_is_empty(gate) is False
        assert _dump(g) == _dump(flat) and _text(g) == _text(flat) == ""
    # and an empty reply stays one entry whatever sits outside the reply
    for outer in ({"withheld": 3}, {"filtered_count": 9}, {"redacted": True}):
        e = account_entry({"sub_query": "q?", "expert_response": {}, **outer})
        assert _dump(e) == _dump(bare_dict) and _text(e) == _text(bare_dict)


def test_the_source_of_the_entry_reads_no_gate_field():
    src = inspect.getsource(aa.account_entry) + inspect.getsource(aa.reply_is_empty)
    for word in ("withheld", "filtered", "redacted", "denied", "hidden", "found", "total_count"):
        assert word not in src, word
    rsrc = inspect.getsource(aa.reply_is_empty)
    body = rsrc.split('"""', 2)[2]  # code only, not the docstring
    for word in ("withheld", "denied", "filtered_count", "redacted"):
        assert word not in body, word
