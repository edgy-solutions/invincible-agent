"""WHEN THE ROUTER HAS NO ROUTE, IT SAYS WHY — IN ITS OWN WORDS, WITHOUT A MODEL.

Fault i, part b, ruled 2026-12-28. Rows X-2, X-5, X-6, K-2 and K-5 each ended at the generalist,
and each reply explained the miss as a missing DATA_ENGINEERING entitlement: the generalist's own
catalog search was refused, and that true refusal — for a read nobody asked for — became the
answer. The router had held the real reason all along.

The ruling: "the router writes the first sentence without a model. Keep the generalist only for
no_compatible_verbs; for subject_unknown, instance_not_found and domain_scope_excluded, abstain
with the router's sentence and its candidates. An entitlement reason appears only when the
refused read is the one the question routed to."

This file seals:
1. THE FOUR SENTENCES, verbatim — saf reads these before merge, and a change to one is a change
   to what the system tells a person it did;
2. the three abstains: no generalist call, the sentence and the candidates on the card, and
   `domain_scope_excluded` naming no candidate;
3. `no_compatible_verbs`: the generalist runs, the sentence leads, and a generalist whose only
   reads were refused catalog searches is replaced by the note;
4. the refusal signal: Engine D's `access_denied:` marker and the prefix Engine A reads match;
5. rev-c's four changes on 84043874: Engine F shows the abstain as written, an unreachable
   resolver is an outage, Engine O's own `domain_scope_excluded` keeps its message, and the
   generalist's branch neither names `UNKNOWN` nor drops an answer from a tool with no source.

Run: uv run --frozen pytest tests/routing/test_the_router_says_why.py -q
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

_REPO = Path(__file__).resolve().parents[2]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from src.iagent.defs import dynamic_supervisor as ds  # noqa: E402
from iagent_pure import router_sentence as rs  # noqa: E402

_ANALYST = _REPO / "agent_fleet" / "restate_analyst" / "main.py"
_ENGINE_D = _REPO / "agent_fleet" / "datahub_wrapper" / "main.py"


# ── 1. the four sentences, verbatim ─────────────────────────────────────────

_SENTENCES = {
    "subject_unknown":
        "I could not tell what this question is about, so nothing was looked up.",
    "instance_not_found":
        "I read 'F-123' as the name of one thing, and nothing here can find a thing by that "
        "name. Nothing else was run.",
    "no_compatible_verbs":
        "I took this as a question about Widget, and nothing here answers questions of that "
        "kind yet.",
    "domain_scope_excluded":
        "Nothing within your access answers this.",
}


@pytest.mark.parametrize("reason", sorted(_SENTENCES))
def test_the_four_sentences_are_the_ones_saf_read(reason):
    got = rs.first_sentence(reason, identifier="F-123", subject="Widget")
    assert got == _SENTENCES[reason]


def test_the_four_sentences_cover_exactly_the_ruled_reasons():
    assert rs.REASONS == set(_SENTENCES)
    assert rs.ROUTER_ABSTAINS == {"subject_unknown", "instance_not_found", "domain_scope_excluded"}
    assert rs.ROUTER_LEADS == {"no_compatible_verbs"}


def test_no_sentence_is_guessed_for_an_unknown_reason():
    with pytest.raises(ValueError):
        rs.first_sentence("no_predicate_matched")


def test_an_instance_with_no_identifier_says_so_rather_than_quoting_nothing():
    got = rs.first_sentence("instance_not_found", identifier="  ")
    assert got.startswith("I read part of this question as the name of one thing")
    assert "''" not in got


def test_an_abstain_names_at_most_five_candidates():
    names = [f"Thing {n}" for n in range(1, 9)]
    msg = rs.abstain_message("S.", names)
    assert msg == ("S. The closest things I know of: Thing 1, Thing 2, Thing 3, Thing 4, "
                   "Thing 5. Naming one may route.")
    assert "Thing 6" not in msg


@pytest.mark.parametrize("reason", sorted(_SENTENCES))
def test_no_sentence_gives_an_entitlement_or_names_a_domain(reason):
    """The headline is the router's reason. Only `domain_scope_excluded` mentions access at
    all — it is the routed read that was out of scope — and even it names no domain and does
    not say that anything exists beyond the person's access."""
    got = rs.first_sentence(reason, identifier="F-123", subject="Widget").lower()
    for word in ("entitle", "data_engineering", "request access", "domain"):
        assert word not in got, f"{reason}: {got!r} carries {word!r}"


# ── doubles for execute_subtask ─────────────────────────────────────────────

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
    user_query = "what does fault F-123 mean"
    user_persona = "MAINTAINER"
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


_CANDS = [
    {"uri": "http://x/idp#FaultCode", "label": "Fault code", "score": 0.61},
    {"uri": "http://x/idp#Widget", "label": "", "score": 0.55},
    {"uri": "http://x/idp#FaultCode", "label": "Fault code", "score": 0.40},
]


@pytest.fixture
def drive(monkeypatch):
    calls: list = []

    def _run(telemetry, generalist=None):
        calls.clear()
        monkeypatch.setattr(
            ds, "_classify_route", lambda *a, **k: (ds._ROUTING_NO_MATCH, None, telemetry),
        )
        monkeypatch.setattr(ds, "_log_subtask_route_assets", lambda *a, **k: None)
        monkeypatch.setattr(ds, "_make_enumerator", lambda *a, **k: (lambda *x, **y: None))
        monkeypatch.setattr(ds, "_raise_if_identity_failed", lambda *a, **k: None)
        monkeypatch.setattr(
            ds, "_fill_slots_from_query",
            lambda *a, **k: SimpleNamespace(slots={}, resolution={}, fill_slots=""),
        )

        def _fallback(*a, **k):
            calls.append(k)
            return {
                "route_status": "no_match", "fallback_reason": k.get("fallback_reason"),
                "expert_response": dict(generalist or {"summary": "generalist text"}),
            }

        monkeypatch.setattr(ds, "_call_engine_a_fallback", _fallback)
        out = ds.execute_subtask.compute_fn.decorated_fn(
            _Ctx(), _Cfg(), {"sub_query": _Cfg.user_query},
        )
        return out, list(calls)

    return _run


# ── 2. three reasons abstain ────────────────────────────────────────────────

@pytest.mark.parametrize("reason", sorted(rs.ROUTER_ABSTAINS))
def test_the_three_reasons_abstain_without_the_generalist(drive, reason):
    out, calls = drive({
        "subject_uri": "UNKNOWN", "fallback_reason": reason,
        "subject_extracted_identifier": "F-123", "subject_candidates": _CANDS,
    })
    assert calls == [], f"{reason} still called the generalist"
    assert (out["route_status"], out["disposition"]) == ("abstained", "abstain")
    er = out["expert_response"]
    assert er["status"] == er["reason"] == reason
    assert er["message"].startswith(rs.first_sentence(reason, identifier="F-123"))
    assert out["fallback_reason"] == reason


@pytest.mark.parametrize("reason", ["subject_unknown", "instance_not_found"])
def test_the_abstain_carries_the_routers_candidates(drive, reason):
    out, _ = drive({
        "subject_uri": "UNKNOWN", "fallback_reason": reason,
        "subject_extracted_identifier": "F-123", "subject_candidates": _CANDS,
    })
    er = out["expert_response"]
    assert er["candidates"] == ["Fault code", "Widget"], (
        "candidates are the resolver's labels (local name when blank), deduplicated, in order"
    )
    assert "The closest things I know of: Fault code, Widget." in er["message"]


class _Said:
    """The run log, as the lines the supervisor wrote."""

    def __init__(self):
        self.lines = []

    def __getattr__(self, _level):
        return lambda msg, *a, **k: self.lines.append(msg % a if a else msg)


def test_a_candidate_found_only_outside_the_candidates_is_never_named_nor_logged(drive, monkeypatch):
    """saf, 12-31: the abstain names candidates from `subject_candidates` only. A class the
    eligibility gate took out, or one the reasoning text mentions, is never rendered or logged."""
    said = _Said()
    monkeypatch.setattr(_Ctx, "log", said)
    out, _ = drive({
        "subject_uri": "UNKNOWN", "fallback_reason": "subject_unknown",
        "subject_candidates": [{"uri": "http://x/idp#Widget", "label": "Widget", "score": 0.5}],
        "eligibility_excluded": [{"uri": "http://x/idp#Payroll", "label": "Payroll ledger",
                                  "reason": "no_verb_in_scope"}],
        "subject_reasoning": "It may be about the Payroll ledger.",
    })
    er = out["expert_response"]
    assert er["candidates"] == ["Widget"] and "Widget" in er["message"]
    [line] = [x for x in said.lines if x.startswith("routing_abstain_rendered")]
    assert "Widget" in line and _Cfg.user_query not in line
    for shown in (er["message"], repr(er["candidates"]), line):
        assert "Payroll" not in shown and "no_verb_in_scope" not in shown


def test_the_abstain_line_gives_what_was_typed_as_a_hash_and_a_length(drive, monkeypatch):
    """saf, 12-31 correction: words a person typed reach a log as sha8 and length only. The
    reason and the candidates stay, because they are catalog labels the person may see."""
    import hashlib
    said = _Said()
    monkeypatch.setattr(_Ctx, "log", said)
    drive({
        "subject_uri": "UNKNOWN", "fallback_reason": "subject_unknown",
        "subject_candidates": [{"uri": "http://x/idp#Widget", "label": "Widget", "score": 0.5}],
    })
    [line] = [x for x in said.lines if x.startswith("routing_abstain_rendered")]
    typed = _Cfg.user_query
    sha8 = hashlib.sha256(typed.encode("utf-8")).hexdigest()[:8]
    assert f"sha8={sha8}" in line and f"len={len(typed)}" in line, line
    assert "reason=subject_unknown" in line and "Widget" in line, line
    for word in typed.split():
        if len(word) > 3:
            assert word not in line, f"{word!r} of the typed question is in the log: {line!r}"


def test_domain_scope_excluded_names_no_candidate(drive):
    """Any candidate here points at what lies outside the person's access (the 12-19 rule)."""
    out, _ = drive({
        "subject_uri": "http://x/idp#Widget", "fallback_reason": "domain_scope_excluded",
        "subject_candidates": _CANDS,
    })
    er = out["expert_response"]
    assert er["candidates"] == []
    assert er["message"] == "Nothing within your access answers this."


def test_an_abstain_with_no_candidates_is_the_sentence_alone(drive):
    out, _ = drive({"subject_uri": "UNKNOWN", "fallback_reason": "subject_unknown",
                    "subject_candidates": []})
    assert out["expert_response"]["message"] == _SENTENCES["subject_unknown"]


# ── 3. no_compatible_verbs keeps the generalist, behind the sentence ─────────

_NCV = {
    "subject_uri": "http://x/idp#Widget", "fallback_reason": "no_compatible_verbs",
    "subject_candidates": [{"uri": "http://x/idp#Widget", "label": "widget", "score": 0.9}],
}
_LEAD = ("I took this as a question about widget, and nothing here answers questions of that "
         "kind yet.")


def test_no_compatible_verbs_still_reaches_the_generalist_and_the_sentence_leads(drive):
    out, calls = drive(_NCV, generalist={"summary": "Here is what I found.",
                                         "sources": [{"uri": "u"}]})
    assert len(calls) == 1 and calls[0]["fallback_reason"] == "no_predicate_matched"
    assert out["disposition"] == "fallback"
    assert out["expert_response"]["summary"] == f"{_LEAD}\n\nHere is what I found."


def test_a_generalist_whose_only_reads_were_refused_is_replaced_by_the_note(drive):
    """THE LIVE FAULT. The refusal is true, but it is not the read this question routed to:
    it never becomes the headline, and no domain or 'request access' advice reaches the reply."""
    refusal = ("Not entitled: this catalog serves the DATA_ENGINEERING domain ... Request "
               "DATA_ENGINEERING entitlement to query it.")
    out, _ = drive(_NCV, generalist={
        "summary": refusal, "sources": [],
        "refused_reads": [{"tool": "search_datahub", "warning": "access_denied: x"}],
        "tools_called": ["search_datahub"],
    })
    summary = out["expert_response"]["summary"]
    assert summary == f"{_LEAD} {rs.REFUSED_SEARCH_NOTE}"
    assert "DATA_ENGINEERING" not in summary


def test_a_refusal_beside_a_real_find_keeps_the_generalists_text(drive):
    """CONTROL on the arm above: a refused search beside a source that was read is not an
    empty answer, and dropping the text would throw away what the generalist found."""
    out, _ = drive(_NCV, generalist={
        "summary": "Found the widget manual.", "sources": [{"uri": "u"}],
        "refused_reads": [{"tool": "search_datahub", "warning": "access_denied: x"}],
    })
    assert out["expert_response"]["summary"] == f"{_LEAD}\n\nFound the widget manual."


def test_a_coverage_gap_without_a_router_reason_is_unchanged(drive):
    """CONTROL. A no-match with no reason the ruling names keeps today's fallback, text
    untouched: part b changes the four reasons and nothing else."""
    out, calls = drive({"subject_uri": "http://x/idp#Widget", "fallback_reason": None},
                       generalist={"summary": "generalist text"})
    assert len(calls) == 1
    assert out["expert_response"]["summary"] == "generalist text"


# ── 4. the refusal signal: producer and consumer spell it the same way ──────

def _str_constants(path: Path) -> list:
    out = []
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Constant) and isinstance(node.value, str):
            out.append(node.value)
    return out


def test_engine_d_marks_its_refusal_with_the_prefix_engine_a_reads():
    produced = [s for s in _str_constants(_ENGINE_D) if s.startswith("access_denied:")]
    assert produced, "Engine D no longer writes an access_denied: marker"
    read = [s for s in _str_constants(_ANALYST) if s == "access_denied:"]
    assert read, "Engine A no longer reads the access_denied: prefix"


def test_engine_a_returns_refused_reads_beside_its_sources():
    src = _ANALYST.read_text(encoding="utf-8")
    assert 'result_dict["refused_reads"] = refused_reads' in src


# ── 5. rev-c's four changes on 84043874 ─────────────────────────────────────

# 5.1 Engine F shows the router's abstain as written; no model is called.

_F_MAIN = "agent_fleet.presentation_agent.main"
_F_STUBS = ("baml_client", "baml_client.types", "baml_client.type_builder")


@pytest.fixture(scope="module")
def engine_f():
    import importlib
    from unittest.mock import MagicMock

    mp = pytest.MonkeyPatch()
    for n in _F_STUBS:
        mp.setitem(sys.modules, n, MagicMock())
    mp.delitem(sys.modules, _F_MAIN, raising=False)
    mod = importlib.import_module(_F_MAIN)
    mp.setitem(sys.modules, _F_MAIN, mod)
    try:
        yield mod
    finally:
        mp.undo()


class _NoModel:
    """Engine F's client. Any call on it is a model call, and fails the arm."""

    def __init__(self):
        self.asked: list = []

    def __getattr__(self, name):
        self.asked.append(name)
        raise AssertionError(f"Engine F asked a model ({name}) to draw the router's abstain")


def test_engine_f_mirrors_the_routers_abstains(engine_f):
    assert engine_f.ROUTER_ABSTAIN_STATUSES == rs.ROUTER_ABSTAINS


@pytest.mark.asyncio
@pytest.mark.parametrize("reason", sorted(rs.ROUTER_ABSTAINS))
async def test_engine_f_shows_the_routers_abstain_as_written(drive, engine_f, monkeypatch, reason):
    """rev-c measured all three cards on `fallback-no-output-uri` with one DesignUI call each.
    The card here is the supervisor's own output, passed through the real `render_ui`."""
    from fastapi import Response

    out, _ = drive({
        "subject_uri": "UNKNOWN" if reason != "domain_scope_excluded" else "http://x/idp#Widget",
        "fallback_reason": reason,
        "subject_extracted_identifier": "F-123", "subject_candidates": _CANDS,
    })
    client = _NoModel()
    monkeypatch.setattr(engine_f, "b", client)
    resp = Response()
    card = await engine_f.render_ui(
        engine_f.RenderRequest(raw_data=[out], user_persona="MAINTAINER"), resp)
    assert client.asked == []
    assert resp.headers["X-Presentation-Path"] == engine_f.PRESENTATION_PATH_ROUTER_ABSTAIN
    (comp,) = card["components"]
    assert comp["archetype"] == "KNOWLEDGE_DOCUMENT"
    assert comp["markdown_content"] == out["expert_response"]["message"]


@pytest.mark.asyncio
async def test_control_an_abstain_with_no_message_is_not_drawn_blank(engine_f, monkeypatch):
    """CONTROL on the branch above: it takes only a card that carries the router's sentence."""
    from fastapi import Response

    monkeypatch.setattr(engine_f, "b", _NoModel())
    resp = Response()
    with pytest.raises(AssertionError, match="asked a model"):
        await engine_f.render_ui(engine_f.RenderRequest(
            raw_data=[{"expert_response": {"status": "subject_unknown", "message": ""}}],
            user_persona="MAINTAINER"), resp)


# 5.2 An unreachable resolver is an outage, not a question nobody understood.

def test_an_unreachable_resolver_surfaces_as_an_outage(drive):
    out, calls = drive({
        "subject_uri": "UNKNOWN", "fallback_reason": "subject_unknown",
        "subject_reasoning": ds._RESOLVE_UNREACHABLE_PREFIX + "ConnectError: refused",
        "subject_candidates": [],
    })
    assert calls == [], "an outage must not be masked by the generalist"
    assert (out["route_status"], out["disposition"]) == ("infra_error", "infra_error")
    assert out["expert_response"]["status"] == "INFRA_ERROR"
    assert rs.first_sentence("subject_unknown") not in str(out["expert_response"])
    # saf, 12-31: the infra reply that exists today, and nothing claims the lookup was not made.
    assert out["expert_response"]["summary"] == ds._OUTAGE_SUMMARY
    assert "nothing was looked up" not in out["expert_response"]["summary"]


def test_the_outage_line_gives_what_was_typed_as_a_hash_and_a_length(drive, monkeypatch):
    """saf, 12-31: the outage line is new in this PR, so the question reaches it as sha8 and
    length only, in the same form as the abstain line."""
    import hashlib
    said = _Said()
    monkeypatch.setattr(_Ctx, "log", said)
    drive({
        "subject_uri": "UNKNOWN", "fallback_reason": "subject_unknown",
        "subject_reasoning": ds._RESOLVE_UNREACHABLE_PREFIX + "ConnectError: refused",
        "subject_candidates": [],
    })
    [line] = [x for x in said.lines if x.startswith("Aborting subtask: Engine O /resolve")]
    typed = _Cfg.user_query
    sha8 = hashlib.sha256(typed.encode("utf-8")).hexdigest()[:8]
    assert f"sha8={sha8}" in line and f"len={len(typed)}" in line, line
    assert typed not in line
    for word in typed.split():
        if len(word) > 3:
            assert word not in line, f"{word!r} of the typed question is in the log: {line!r}"


def test_control_engine_o_answering_unknown_still_abstains(drive):
    out, _ = drive({
        "subject_uri": "UNKNOWN", "fallback_reason": "subject_unknown",
        "subject_reasoning": "No class in the ontology matched this question.",
        "subject_candidates": [],
    })
    assert (out["route_status"], out["disposition"]) == ("abstained", "abstain")
    assert out["expert_response"]["message"] == _SENTENCES["subject_unknown"]


# 5.3 Engine O's own domain_scope_excluded keeps Engine O's message.

def test_engine_os_scope_exclusion_keeps_its_own_message(drive):
    """Engine O sets it after checking what the person holds, and names a domain they hold but
    have not made active (2026-11-16). The router's sentence would be untrue for them."""
    said = "This is answered in FINANCE, which you hold; make it active to ask here."
    out, calls = drive({
        "subject_uri": "UNKNOWN", "fallback_reason": "domain_scope_excluded",
        "subject_reasoning": said, "subject_candidates": _CANDS,
    })
    assert calls == []
    er = out["expert_response"]
    assert er["message"] == said
    assert er["candidates"] == []


def test_the_routers_own_scope_exclusion_keeps_the_routers_sentence(drive):
    out, _ = drive({
        "subject_uri": "http://x/idp#Widget", "fallback_reason": "domain_scope_excluded",
        "subject_reasoning": "Resolved widget from the phrase.", "subject_candidates": _CANDS,
    })
    assert out["expert_response"]["message"] == _SENTENCES["domain_scope_excluded"]


# 5.4 The generalist's branch: no UNKNOWN, and no answer dropped.

def test_no_compatible_verbs_on_an_unknown_subject_says_this_subject(drive):
    out, _ = drive({"subject_uri": "UNKNOWN", "fallback_reason": "no_compatible_verbs",
                    "subject_candidates": []},
                   generalist={"summary": "x", "sources": [{"uri": "u"}]})
    summary = out["expert_response"]["summary"]
    assert summary.startswith("I took this as a question about this subject,")
    assert "UNKNOWN" not in summary


def test_unknown_counts_as_a_blank_subject():
    assert rs.subject_label("UNKNOWN", _CANDS) == ""
    assert rs.first_sentence("no_compatible_verbs", subject="UNKNOWN") == \
        rs.first_sentence("no_compatible_verbs", subject="")


def test_an_answer_from_a_tool_with_no_source_is_kept_beside_a_refused_search(drive):
    """rev-c's case: Superset collects no source. Its result must not be lost to the note."""
    out, _ = drive(_NCV, generalist={
        "summary": "The query returned 42 open lots.", "sources": [],
        "refused_reads": [{"tool": "search_datahub", "warning": "access_denied: x"}],
        "tools_called": ["search_datahub", "superset_analytics_manager"],
    })
    assert out["expert_response"]["summary"] == f"{_LEAD}\n\nThe query returned 42 open lots."


def test_a_search_that_was_not_refused_keeps_the_text(drive):
    out, _ = drive(_NCV, generalist={
        "summary": "Two catalog entries match.", "sources": [],
        "refused_reads": [{"tool": "search_datahub", "warning": "access_denied: x"}],
        "tools_called": ["search_datahub", "search_datahub"],
    })
    assert out["expert_response"]["summary"] == f"{_LEAD}\n\nTwo catalog entries match."


def test_a_call_that_was_not_a_search_keeps_the_text_whatever_the_counts():
    """The type check alone, with as many refusals as calls: one call was Superset, so something
    besides a refused search ran, and the text is not replaced."""
    refused = [{"tool": "search_datahub", "warning": "access_denied: x"}] * 2
    assert rs.only_refused_searches(refused, ["search_datahub", "superset_analytics_manager"]) is False
    assert rs.only_refused_searches(refused, ["search_datahub", "search_datahub"]) is True


def test_unknown_tools_keep_the_text(drive):
    """No `tools_called` (an older Engine A, or a replayed run): what ran is unknown, so the
    text is kept rather than replaced on a guess."""
    out, _ = drive(_NCV, generalist={
        "summary": "Something real.", "sources": [],
        "refused_reads": [{"tool": "search_datahub", "warning": "access_denied: x"}],
    })
    assert out["expert_response"]["summary"] == f"{_LEAD}\n\nSomething real."


# Engine A's side: one name per call, read from the agent's own memory.

def test_tools_called_reads_every_call_from_the_agents_memory():
    from agent_fleet.restate_analyst.tools_called import tools_called_by

    def step(*names):
        return SimpleNamespace(tool_calls=[SimpleNamespace(name=n) for n in names])

    agent = SimpleNamespace(memory=SimpleNamespace(steps=[
        SimpleNamespace(),  # a task step carries no tool_calls
        step("search_datahub"), step("superset_analytics_manager", "search_datahub"),
        step("final_answer"),
    ]))
    assert tools_called_by(agent) == [
        "search_datahub", "superset_analytics_manager", "search_datahub"]
    assert tools_called_by(SimpleNamespace()) is None


def test_engine_a_returns_tools_called_and_one_refusal_per_call():
    src = _ANALYST.read_text(encoding="utf-8")
    assert 'result_dict["tools_called"] = tools_called' in src
    assert "tools_called = tools_called_by(agent)" in src
    assert "refused_reads.append({\"tool\": \"search_datahub\", \"warning\": _denied[0]})" in src
