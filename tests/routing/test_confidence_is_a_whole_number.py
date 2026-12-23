"""ClassifyPredicate's fit is a whole number, `fit_percent` 0..100, and Engine O scales it once.

The model sometimes wrote the old `confidence_score float` as `0. nine` (about 5% of replies). The
architect's ruling (2026-12-22): a new field the model fills, `fit_percent int`; Engine O divides it
by 100 into the 0..1 `confidence_score` it already returns; the supervisor and its 0.40 threshold
are unchanged. Three things are held here:

* Engine O's `/classify-predicate` returns `fit_percent / 100`;
* the reader (readable_confidence.py) reads words and digit words as whole numbers in 0..100 and
  MARKS everything else at 50, a decimal included, through the real BAML parser (a local stub
  server stands in for the model: no model call is made);
* the supervisor's cut, fed by that very response: at the default 0.40 a fit of 40 is dispatched and
  one of 39 falls back.
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

_REPO = Path(__file__).resolve().parents[2]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from src.iagent.defs import dynamic_supervisor as ds  # noqa: E402
from tests.routing import test_an_early_exit_records_no_verb_and_its_reason as _exit  # noqa: E402
from tests.routing.test_a_malformed_confidence_is_read_not_refused import ask, server  # noqa: E402,F401
from tests.routing.test_a_malformed_confidence_is_read_not_refused import rc  # noqa: E402
from tests.routing.test_adr0019_engine_o_contract_a import (  # noqa: E402
    _BAMLRecorder,
    ontology_main,  # noqa: F401
)

VERB = "mesh:queryKnowledgeGraph"


async def _classify(ontology_main, monkeypatch, fit_percent: int):
    """Engine O's /classify-predicate with the model's reply doubled: `fit_percent` as the model gave it."""
    monkeypatch.setattr(ontology_main, "b", _BAMLRecorder(
        response_iri=VERB, response_fit_percent=fit_percent, response_reasoning="stub"))

    async def _hybrid(*_a, **_k):
        return [{"verb_iri": VERB, "input_uri": "mro:WorkInstruction", "description": "stub",
                 "verb_type": "ObjectProperty", "owner_persona": "AUDITOR"}]
    monkeypatch.setattr(ontology_main, "predicate_hybrid_search", _hybrid)
    return await ontology_main.classify_predicate(ontology_main.ClassifyPredicateRequest(
        query="q", subject_uri="mro:WorkInstruction", subject_reasoning="r",
        entitled_domains=[], domain="MAINTENANCE", compatible_verb_iris=[VERB]))


@pytest.mark.asyncio
async def test_engine_o_returns_the_fit_percent_over_one_hundred(ontology_main, monkeypatch):
    response = await _classify(ontology_main, monkeypatch, 90)
    assert response.confidence_score == 0.9
    assert response.resolved_verb_iri == VERB


# ---- the reader, on reply text through the real parser -------------------------------------------

@pytest.mark.parametrize("written, read", [
    ("ninety", 90), ("nine zero", 90), ("forty-five", 45), ("forty five", 45), ("one hundred", 100),
    ("hundred", 100), ("four 5", 45), ("nineteen", 19), ("zero", 0)])
def test_a_fit_in_words_is_read_as_a_whole_number(ask, written, read):
    score, out = ask("ClassifyPredicate", written)
    assert score == read and isinstance(score, int)
    assert rc.confidence_unread(out) is False


@pytest.mark.parametrize("written", ["90", "0", "100"])
def test_a_whole_number_is_untouched(ask, written):
    score, out = ask("ClassifyPredicate", written)
    assert score == int(written)
    assert rc.confidence_unread(out) is False


@pytest.mark.parametrize("written", ["high", "0.9", "90.5", "0. nine", "101", "-5", "- 5", "null", ""])
def test_anything_else_is_fifty_and_marked_a_decimal_included(ask, written):
    """The parser rounds a decimal without a word (`0.9` is 1, `90.5` is 91), so the reply's text is
    checked on every call: a decimal is not a whole number, it is marked and not rounded."""
    score, out = ask("ClassifyPredicate", written)
    assert score == rc.FIT_UNREADABLE == 50
    assert rc.confidence_unread(out) is True


def test_control_a_confidence_score_reply_on_another_class_still_reads_a_decimal_in_words(ask):
    score, out = ask("ClassifyDomainIntent", "0. nine")
    assert score == pytest.approx(0.9)
    assert rc.confidence_unread(out) is False


# ---- the supervisor's cut, fed by Engine O's own response ----------------------------------------

async def _routed(ontology_main, monkeypatch, fit_percent: int):
    """The slot record execute_subtask writes: execute_subtask, given the predicate whose score
    is Engine O's confidence_score for this fit, under the supervisor's DEFAULT threshold."""
    response = await _classify(ontology_main, monkeypatch, fit_percent)
    predicate = {"verb_iri": VERB, "score": response.confidence_score, "endpoint": "http://x",
                 "owner_persona": "DATA_ENGINEER"}
    monkeypatch.setattr(ds, "_classify_route", lambda *a, **k: (ds._ROUTING_MATCHED, predicate, dict(
        _exit._TEL, fallback_reason="")))
    monkeypatch.setattr(ds, "_log_subtask_route_assets", lambda *a, **k: None)
    monkeypatch.setattr(ds, "_call_engine_a_fallback", lambda *a, **k: {"route_status": "fallback"})

    class _Cfg(_exit._Cfg):
        predicate_fallback_score_threshold = ds._FALLBACK_SCORE_THRESHOLD_DEFAULT
    ctx = _exit._Ctx(stop_after_slots=True)
    try:
        ds.execute_subtask.compute_fn.decorated_fn(ctx, _Cfg(), dict(_exit._TASK))
    except _exit._Stop:
        pass
    [slots] = ctx.slots()
    return slots


def test_the_default_threshold_is_forty_hundredths():
    assert ds._FALLBACK_SCORE_THRESHOLD_DEFAULT == 0.40


@pytest.mark.asyncio
async def test_a_fit_of_forty_is_dispatched(ontology_main, monkeypatch):
    slots = await _routed(ontology_main, monkeypatch, 40)
    assert (slots["verb_iri"], slots["no_verb_reason"]) == (VERB, "")


@pytest.mark.asyncio
async def test_a_fit_of_thirty_nine_falls_back(ontology_main, monkeypatch):
    slots = await _routed(ontology_main, monkeypatch, 39)
    assert (slots["verb_iri"], slots["no_verb_reason"]) == ("", "low_confidence")


# ---- every key spelling the parser accepts (rev-c, 2026-12-23) ------------------------------------
# The parser reads `fit_percent` with the key bare, in single quotes, or with the value after a line
# break, and rounds a decimal there too. The reader must find the field in each of those spellings,
# or a reply meaning 0.9 becomes 1, falls back, and carries no mark.

_KEY = {"bare": "fit_percent: %s", "single quotes": "'fit_percent': %s",
        "line break": '"fit_percent":\n  %s'}


def _say(server, key: str, value: str):
    """ClassifyPredicate through engine O's client and the real parser, the stub replying with
    `fit_percent` spelled as `key`."""
    from tests.routing.test_a_malformed_confidence_is_read_not_refused import VERB as stub_verb
    from tests.routing.test_a_malformed_confidence_is_read_not_refused import baml_py, eo
    server.said = "{\n  " + ",\n  ".join(
        [f'"resolved_verb_iri": "{stub_verb}"', _KEY[key] % value, '"reasoning": "x, y"']) + "\n}"
    registry = baml_py.ClientRegistry()
    registry.add_llm_client("Stub", "openai-generic", {
        "base_url": f"http://127.0.0.1:{server.port}/v1", "model": "stub"})
    registry.set_primary("Stub")
    tb = eo.TypeBuilder()
    tb.Predicate.add_value(stub_verb)
    out = asyncio.run(eo.b.ClassifyPredicate(
        query="q", subject_uri="s", subject_reasoning="", domain="COST",
        baml_options={"client_registry": registry, "tb": tb}))
    return out.fit_percent, out


@pytest.mark.parametrize("key", list(_KEY))
def test_a_decimal_under_any_key_spelling_is_fifty_and_marked(server, key):
    score, out = _say(server, key, "0.9")
    assert score == rc.FIT_UNREADABLE
    assert rc.confidence_unread(out) is True


def test_a_bare_key_with_one_hundred_and_one_is_fifty_and_marked(server):
    score, out = _say(server, "bare", "101")
    assert score == rc.FIT_UNREADABLE
    assert rc.confidence_unread(out) is True


@pytest.mark.parametrize("key", list(_KEY))
def test_control_a_whole_number_under_any_key_spelling_is_untouched(server, key):
    score, out = _say(server, key, "90")
    assert score == 90
    assert rc.confidence_unread(out) is False


# ---- a fit the reply's text does not show ---------------------------------------------------------

def _fit(reply, fit_percent):
    return rc.ReadableConfidenceClient(object())._fit(
        "ClassifyPredicate", SimpleNamespace(fit_percent=fit_percent), reply, {})


def test_a_fit_whose_text_cannot_be_found_is_fifty_and_marked():
    out = _fit('{\n  "resolved_verb_iri": "v",\n  "reasoning": "x"\n}', 1)
    assert out.fit_percent == rc.FIT_UNREADABLE
    assert rc.confidence_unread(out) is True


def test_a_fit_outside_the_range_with_no_reply_text_is_fifty_and_marked():
    out = _fit(None, 101)
    assert out.fit_percent == rc.FIT_UNREADABLE
    assert rc.confidence_unread(out) is True


def test_control_a_fit_in_range_with_no_reply_text_stands():
    out = _fit(None, 40)
    assert out.fit_percent == 40
    assert rc.confidence_unread(out) is False
