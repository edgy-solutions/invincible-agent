"""THE ANSWER STATES WHAT IT DID NOT ANSWER: one record, one renderer (PR 2).

Run:  uv run pytest tests/routing/test_the_answer_states_what_it_did_not_answer.py -q
"""
from __future__ import annotations

import copy
import json

import pytest
from dagster import Failure

from iagent_pure import answer_account as aa
from iagent_pure.answer_account import (
    account_entry, account_from_results, make_ask, make_condition, render_account, shown_from,
)
from src.iagent.defs import dynamic_supervisor as ds


class _Log:
    def __getattr__(self, _n):
        return lambda *a, **k: None


class _Ctx:
    log = _Log()

    def add_output_metadata(self, *_a, **_k):
        pass


class _Resp:
    def __init__(self, status, body=None, raises=False):
        self.status_code, self._body, self._raises = status, body, raises
        self.headers = {}

    def json(self):
        if self._raises:
            raise ValueError("not json")
        return self._body

    def raise_for_status(self):
        pass


FELL = {"name": "window", "reason": "not_extracted", "spoken": "last quarter",
        "stage": "not_extracted"}
WINDOW = ["FY26-01", "FY26-02", "FY26-03", "FY26-04", "FY26-05", "FY26-06"]


def _422(code="window_after_cutoff", message="FIN WORDS", asked=("next quarter",)):
    body = {"detail": {"window_refused": code, "asked": list(asked), "message": message}}
    return ds._window_refusal_from_422(_Ctx(), "http://e", _Resp(422, body))


def test_a_misspelt_status_or_a_reason_on_an_applied_entry_is_impossible():
    with pytest.raises(ValueError):
        make_ask("q", "answred")
    with pytest.raises(ValueError):
        make_ask("q", aa.NOT_ANSWERED, "bogus")
    with pytest.raises(ValueError):
        make_condition("w", "x", aa.APPLIED, reason="not_extracted")
    with pytest.raises(ValueError):
        make_condition("w", "x", aa.NOT_APPLIED)


def test_refused_slots_become_conditions_by_stage_and_reason():
    recs = [
        {"name": "a", "reason": "x", "spoken": "s1", "stage": "not_extracted"},
        {"name": "b", "reason": "not_on_list", "spoken": "s2", "stage": "acceptance"},
        {"name": "c", "reason": "bare_string_for_list", "spoken": ["p", "q"], "stage": "extraction"},
        {"name": "d", "reason": "unresolved:foo", "spoken": "s4", "stage": "acceptance"},
        {"name": "e", "reason": "required_empty", "spoken": "", "stage": "acceptance"},
        {"name": "f", "reason": "undeclared", "spoken": None, "stage": "acceptance"},
    ]
    cs = aa.conditions_from_refused_slots(recs)
    assert [(c["slot"], c["reason"], c["code"]) for c in cs] == [
        ("a", "not_extracted", "x"), ("b", "not_on_list", "not_on_list"),
        ("c", "not_on_list", "bare_string_for_list"), ("d", "refused", "unresolved:foo")]
    assert cs[2]["spoken"] == "p, q"
    assert all(c["status"] == "not_applied" and c["periods"] is None for c in cs)


def test_a_default_window_names_its_span_beside_the_phrase_that_was_not_applied():
    res = {"sub_query": "q", "expert_response": {
        "window": WINDOW, "window_source": "default", "rows": [{"node_kind": "x"}]}}
    acct = account_from_results([{**res, "account": account_entry(res, [FELL])}])
    assert render_account(acct) == 'This covers FY26-01 to FY26-06; "last quarter" was not applied.'


def test_a_refused_window_422_is_said_once_with_the_engines_words_and_not_as_not_answered():
    er = _422()
    assert er["window_refused"] == "window_after_cutoff"
    acct = account_from_results([{"sub_query": "How much?", "expert_response": er}])
    assert render_account(acct) == '"next quarter" was not applied: FIN WORDS.'
    assert "Not answered" not in render_account(acct)
    assert (acct["asks"][0]["status"], acct["asks"][0]["reason"]) == ("not_answered", "refused")
    er2 = _422(code="window_zzz", message="Other words.")
    acct2 = account_from_results([{"sub_query": "q", "expert_response": er2}])
    assert render_account(acct2) == '"next quarter" was not applied: Other words.'
    assert acct2["conditions"][0]["code"] == "window_zzz"


def test_only_a_422_naming_window_refused_is_taken_and_it_wins_over_legacy_keys():
    ctx = _Ctx()
    assert ds._window_refusal_from_422(ctx, "e", _Resp(422, {"detail": {"not_in_model": ["x"]}})) is None
    assert ds._window_refusal_from_422(ctx, "e", _Resp(403, {"detail": {"window_refused": "c"}})) is None
    assert ds._window_refusal_from_422(ctx, "e", _Resp(422, raises=True)) is None
    both = _Resp(422, {"detail": {"window_refused": "w1", "not_in_model": ["x"], "message": "m"}})
    assert ds._window_refusal_from_422(ctx, "e", both)["window_refused"] == "w1"


def test_a_withheld_tail_is_counted_and_no_tail_says_nothing():
    rows = [{"node_kind": "k"}] * 3 + [{"node_kind": "other", "members": list(range(7))}]
    assert shown_from({"rows": rows}) == {"count": 3, "of": 10}
    acct = {"asks": [], "conditions": [], "shown": shown_from({"rows": rows})}
    assert render_account(acct) == "Showing 3 of 10."
    assert shown_from({"rows": [{"node_kind": "k"}]}) is None
    assert render_account({"asks": [], "conditions": [], "shown": None}) == ""


def test_the_no_match_wording_is_exact_and_equal_records_are_byte_identical():
    a = make_ask("Which plant?", "not_answered", "no_match", slot="plant", spoken="Atlantis")
    assert render_account({"asks": [a], "conditions": [], "shown": None}) == (
        "Not answered: Which plant. No plant matched 'Atlantis'; nothing was searched, so this "
        "says nothing about what the documents contain.")
    b = make_ask("Which plant?", "not_answered", "no_match", slot="plant", spoken="Atlantis")
    assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)
    assert render_account({"asks": [b], "conditions": [], "shown": None}) == render_account(
        {"asks": [a], "conditions": [], "shown": None})


def test_a_clean_answer_renders_nothing():
    res = {"sub_query": "q", "expert_response": {"rows": [{"node_kind": "k"}]}}
    assert render_account(account_from_results([res])) == ""


def test_the_account_derives_missing_entries_in_plan_order_without_mutating_input():
    results = [{"sub_query": "a", "expert_response": {"summary": "answered"}},
               {"sub_query": "b", "expert_response": {"status": "engine_unreachable"}}]
    before = copy.deepcopy(results)
    acct = account_from_results(results)
    assert results == before
    assert [(a["task"], a["reason"]) for a in acct["asks"]] == [(0, None), (1, "unreachable")]


def test_the_closing_op_fails_on_an_unreachable_engine_and_passes_a_clean_run():
    fn = ds.assert_every_engine_answered.compute_fn.decorated_fn
    bad = [{"sub_query": "a", "expert_response": {"rows": []}},
           {"sub_query": "b", "predicate_verb_iri": "v",
            "expert_response": {"status": "engine_unreachable", "error": "boom"}}]
    with pytest.raises(Failure):
        fn(_Ctx(), bad, None)
    assert fn(_Ctx(), [bad[0]], None) is None


def _drive_render(monkeypatch, results, *, f_payload):
    class _R:
        headers = {}

        def raise_for_status(self):
            pass

        def json(self):
            return copy.deepcopy(f_payload)

    monkeypatch.setattr(ds.requests, "post", lambda *a, **k: _R())
    monkeypatch.setattr(ds, "_caller_token_for", lambda *a, **k: None)
    cfg = ds.SupervisorQueryConfig(user_query="q", user_email="a@example.com",
                                   user_persona="AUDITOR", entitled_domains=[],
                                   thread_id="t", trace_id="tr", session_id="s")
    out = list(ds.generate_ui_payload.compute_fn.decorated_fn(_Ctx(), results, cfg))
    return out[0]


def test_the_account_text_rides_the_first_markdown_component_or_the_top_level_never_a_new_component(
        monkeypatch):
    res = {"sub_query": "q", "expert_response": {"rows": [], "window": WINDOW,
                                                "window_source": "default"}}
    res["account"] = account_entry(res, [FELL])
    sentence = 'This covers FY26-01 to FY26-06; "last quarter" was not applied.'
    # short-circuit exit
    empty = {**res, "expert_response": {**res["expert_response"], "data": "EMPTY_RESULT_SET"}}
    out = _drive_render(monkeypatch, [empty], f_payload={})
    comps = out.value["components"]
    assert len(comps) == 1 and comps[0]["markdown_content"].endswith(sentence)
    assert "answer_account" in out.metadata and out.value["account_text"] == sentence
    # Engine F exit: a document card gets the text, a projected card is byte-identical
    doc = {"components": [{"archetype": "KNOWLEDGE_DOCUMENT", "markdown_content": "# T"},
                          {"archetype": "KNOWLEDGE_DOCUMENT", "markdown_content": "# U"}]}
    out = _drive_render(monkeypatch, [res], f_payload=doc)
    c = out.value["components"]
    assert c[0]["markdown_content"] == "# T\n\n" + sentence and c[1]["markdown_content"] == "# U"
    assert "answer_account" in out.metadata
    rank = {"components": [{"archetype": "CONTRIBUTION_RANKING", "rows": [1]}]}
    out = _drive_render(monkeypatch, [res], f_payload=rank)
    assert out.value["components"] == rank["components"]
    assert out.value["account_text"] == sentence
    assert [x["archetype"] for x in out.value["components"]] == ["CONTRIBUTION_RANKING"]


def test_a_refused_window_with_no_asked_phrase_never_prints_none_or_empty_quotes():
    body = {"detail": {"window_refused": "period_phrases_invalid", "message": "Bad phrases"}}
    er = ds._window_refusal_from_422(_Ctx(), "http://e", _Resp(422, body))
    assert er["asked"] == []
    acct = account_from_results([{"sub_query": "q", "expert_response": er}])
    text = render_account(acct)
    assert text == "The window was not applied: Bad phrases."
    assert "None" not in text and '""' not in text


def test_the_engines_downstream_never_receive_the_account():
    """Engine F's fallback hands `raw_data` to a model and engine B gets `dagster_context`: the
    account reaching either would be an unstaged prompt change. Both posts strip it."""
    import inspect

    res = [{"sub_query": "q", "expert_response": {"rows": []}, "account": {"asks": []}}, "x"]
    before = copy.deepcopy(res)
    assert ds._without_account(res) == [{"sub_query": "q", "expert_response": {"rows": []}}, "x"]
    assert res == before
    for fn, key in ((ds.generate_ui_payload, '"raw_data": _without_account(results)'),
                    (ds.synthesize_stateful, '"dagster_context": _without_account(results)')):
        src = inspect.getsource(getattr(fn, "compute_fn", fn).decorated_fn
                                if hasattr(fn, "compute_fn") else fn)
        assert key in src, fn
