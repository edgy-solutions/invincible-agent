"""INTENT AND SUBJECT SENT TOGETHER: off unless set, and the early reply counts only when it answers
exactly the request /resolve would have sent.

Chris's order (2026-12-03): 'build "intent and subject sent together" behind its own setting, off by
default and off on sandbox, where the host runs them one after the other.'

The requests are rendered by the real client, offline; the model is a recorder.

Run: uv run pytest tests/routing/test_the_subject_call_may_start_beside_intent.py -q
"""
from __future__ import annotations

import asyncio
import re
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

pytest.importorskip("rdflib")

from iagent_mesh.transport_auth import CallerIdentity  # noqa: E402

from agent_fleet.ontology_service import main as eo  # noqa: E402
from agent_fleet.ontology_service import short_reuse  # noqa: E402
from agent_fleet.ontology_service.inflight import CoalescingClient  # noqa: E402

SETTING = "IAGENT_ROUTING_SUBJECT_WITH_INTENT"
ALICE, BOB = "alice@example.com", "bob@example.com"
TOKEN = "tok-one-0123456789"
LOT, PART = "http://x/Lot", "http://x/Part"
Q = "what did lot 4 cost"
ROOT = Path(__file__).resolve().parents[2]


class _Model:
    """The real client's request rendering, and no model: `log` is what was sent, in order."""

    def __init__(self, rendering):
        self.request = rendering.request
        self.log: list[str] = []
        self.fail: list[Exception] = []
        self.intent_waits_for_subject = False
        self.mode = "ONE_SHOT"
        self.subject_started = None

    async def ExtractIntent(self, **kw):  # noqa: N802
        self.log.append("intent")
        if self.intent_waits_for_subject:
            await asyncio.wait_for(self.subject_started.wait(), 5)
        self.log.append("intent answered")
        return SimpleNamespace(mode=self.mode, entity_refs=["lot 4"], confidence=0.9, reasoning="r")

    async def ClassifyDomainIntent(self, **kw):  # noqa: N802
        self.log.append("subject")
        self.subject_started.set()
        if self.fail:
            raise self.fail.pop()
        return SimpleNamespace(resolved_uri=LOT, confidence_score=0.9, reasoning="", instance_identifier=None)


@pytest.fixture()
def steps(monkeypatch, capsys):
    """`steps(...)`: the real /route_intent, then the real /resolve, as the gateway and the
    supervisor call them. Returns (what the model was sent, engine O's early-call lines)."""
    world = SimpleNamespace(pool=[LOT, PART], unanswerable=False, docs=None, resolves=1, after=None,
                            domains=["COST"], resolve_domain="COST", resolve_query=Q, resolve_who=ALICE,
                            resolve_token=TOKEN, identity=None, settle=True, two_loops=False,
                            linger=0.0, intents=1)

    async def _docs(request):
        return world.docs

    async def _pool(**kw):
        return [{"uri": u, "label": u[-4:], "description": ""} for u in world.pool], "hybrid"

    async def _served(domains, include_referents=False):
        return frozenset({PART, LOT})

    async def _unanswerable(uri, domains):
        return world.unanswerable

    async def _no_rows(*a, **kw):
        return []

    async def _nothing(*a, **kw):
        return None, {"instance_resolved": False, "instance_match": "empty", "instance_n": 0}

    async def _bound(request, *, email_field="user_email", grant_field="entitled_domains", **kw):
        who = eo._current_caller().authz_id
        update = {email_field: who} if email_field else {}
        if grant_field:  # as the real one: the caller's own domains, in its own order
            update[grant_field] = sorted(getattr(request, grant_field))
        return (request.model_copy(update=update),
                SimpleNamespace(subject=who))

    monkeypatch.delenv(SETTING, raising=False)
    monkeypatch.setattr(eo, "_EARLY_SUBJECTS", short_reuse.ShortStore())
    monkeypatch.setattr(eo, "_resolve_docs_subject", _docs)
    monkeypatch.setattr(eo, "class_pool_with_mode", _pool)
    monkeypatch.setattr(eo, "_served_class_uris", _served)
    monkeypatch.setattr(eo, "_preempted_subject_is_unanswerable", _unanswerable)
    monkeypatch.setattr(eo, "execute_sparql", _no_rows)
    monkeypatch.setattr(eo, "_resolve_instance", _nothing)
    monkeypatch.setattr(eo, "_bound", _bound)
    monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", False)
    monkeypatch.setattr(eo, "_can_view_class", lambda email, uri: True)

    from agent_fleet.llm_utils import init_baml_client  # noqa: PLC0415
    from baml_client.async_client import b as raw  # noqa: PLC0415
    model = _Model(init_baml_client(raw))
    monkeypatch.setattr(eo, "b", CoalescingClient(model))

    def person(who):
        return world.identity or CallerIdentity(who, True, "verified", {"exp": time.time() + 86400})

    def go():
        async def intent():
            model.subject_started = asyncio.Event()
            model.log.clear()
            monkeypatch.setattr(eo, "_current_caller", lambda: person(ALICE))
            eo._INBOUND_BEARER.set(TOKEN)
            for _ in range(world.intents):
                await eo.route_intent(eo.RouteIntentRequest(query=Q, entitled_domains=list(world.domains)))
                if world.settle:
                    await asyncio.sleep(0.2)
            if world.after:
                world.after()

        async def subject():
            monkeypatch.setattr(eo, "_current_caller", lambda: person(world.resolve_who))
            eo._INBOUND_BEARER.set(world.resolve_token)
            got = None
            for _ in range(world.resolves):
                got = await eo.resolve(eo.ResolveRequest(
                    query=world.resolve_query, domain=world.resolve_domain, domains=list(world.domains),
                    user_email=ALICE))
            return got

        async def both():
            await intent()
            got = await subject()
            await asyncio.sleep(world.linger)  # the loop stays up for a task still running
            return got

        if world.two_loops:
            asyncio.run(intent())
            got = asyncio.run(subject())
        else:
            got = asyncio.run(both())
        return got, list(model.log), re.findall(r"early subject call: (.*)", capsys.readouterr().out)
    go.world, go.model = world, model
    return go


ORDINARY = ["intent", "intent answered", "subject"]


@pytest.mark.parametrize("value", [None, "", "0", "off", "maybe"])
def test_off_the_subject_is_asked_only_by_resolve(steps, monkeypatch, value):
    if value is not None:
        monkeypatch.setenv(SETTING, value)
    got, sent, lines = steps()
    assert got.resolved_uri == LOT
    assert sent == ORDINARY and lines == []
    assert len(eo._EARLY_SUBJECTS) == 0


def test_on_the_two_calls_run_at_the_same_time_and_resolve_makes_none(steps, monkeypatch):
    monkeypatch.setenv(SETTING, "1")
    steps.model.intent_waits_for_subject = True  # intent can't answer until the subject call is out
    got, sent, lines = steps()
    assert sent == ["intent", "subject", "intent answered"]
    assert got.resolved_uri == LOT and got.confidence_score == 0.9
    assert lines == ["started", "used"]


def test_on_one_early_reply_is_used_once(steps, monkeypatch):
    monkeypatch.setenv(SETTING, "1")
    steps.world.resolves = 2
    _, sent, lines = steps()
    assert sent.count("subject") == 2 and lines == ["started", "used"]


def test_turned_off_the_model_is_asked_though_an_early_call_is_still_kept(steps, monkeypatch):
    monkeypatch.setenv(SETTING, "1")
    steps.world.after = lambda: monkeypatch.delenv(SETTING)
    _, sent, lines = steps()
    assert sent.count("subject") == 2 and lines == ["started"]
    assert len(eo._EARLY_SUBJECTS) == 1


@pytest.mark.parametrize("change", ["the class list", "the domain"])
def test_on_a_different_request_is_asked(steps, monkeypatch, change):
    monkeypatch.setenv(SETTING, "1")
    if change == "the domain":
        steps.world.resolve_domain = "SAFETY"
    else:
        steps.world.after = lambda: steps.world.pool.append("http://x/New")

        async def _served(domains, include_referents=False):
            return frozenset({PART, LOT, "http://x/New"})
        monkeypatch.setattr(eo, "_served_class_uris", _served)
    _, sent, lines = steps()
    assert sent.count("subject") == 2
    assert lines == ["started", "not used (the request is different)"]


@pytest.mark.parametrize("change", [{"resolve_who": BOB}, {"resolve_token": "tok-two-0123456789"},
                                    {"resolve_query": Q + "?"}], ids=lambda c: next(iter(c)))
def test_on_another_asker_or_question_does_not_take_it(steps, monkeypatch, change):
    monkeypatch.setenv(SETTING, "1")
    vars(steps.world).update(change)
    _, sent, lines = steps()
    assert sent.count("subject") == 2 and lines == ["started"]
    assert len(eo._EARLY_SUBJECTS) == 1


@pytest.mark.parametrize("identity", [
    CallerIdentity("svc:engine-a", True, "verified"),
    CallerIdentity(ALICE, False, "no-verification-key")], ids=["a-service", "a-claimed-person"])
def test_on_a_caller_who_is_not_a_verified_person_starts_nothing(steps, monkeypatch, identity):
    monkeypatch.setenv(SETTING, "1")
    steps.world.identity = identity
    _, sent, lines = steps()
    assert sent == ORDINARY and lines == []


def test_on_a_failed_early_call_is_asked_again(steps, monkeypatch):
    monkeypatch.setenv(SETTING, "1")
    steps.model.fail = [RuntimeError("model down")]
    got, sent, lines = steps()
    assert got.resolved_uri == LOT
    assert sent.count("subject") == 2
    assert lines == ["started", "failed (RuntimeError), asking again"]


def test_on_a_conversational_question_drops_it(steps, monkeypatch):
    monkeypatch.setenv(SETTING, "1")
    steps.model.mode = "CONVERSATIONAL"
    steps.model.intent_waits_for_subject = True
    steps.world.resolves = 0
    _, sent, lines = steps()
    assert lines == ["started", "not used (the question is conversational)"]
    assert len(eo._EARLY_SUBJECTS) == 0


@pytest.mark.parametrize("why", ["a docs page answers", "no class", "the top class has no verb"])
def test_on_no_call_is_made_where_resolve_may_need_none(steps, monkeypatch, why):
    monkeypatch.setenv(SETTING, "1")
    if why == "a docs page answers":
        steps.world.docs = eo.SemanticResolutionResponse(resolved_uri=LOT, confidence_score=0.9, reasoning="")
    elif why == "no class":
        steps.world.pool = []
    else:
        steps.world.unanswerable = True
    steps.world.resolves = 0
    _, sent, lines = steps()
    assert "subject" not in sent and "started" not in lines


def test_on_a_search_that_fails_early_changes_nothing(steps, monkeypatch):
    monkeypatch.setenv(SETTING, "1")
    real, calls = eo.class_pool_with_mode, []

    async def _once_broken(**kw):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("search down")
        return await real(**kw)
    monkeypatch.setattr(eo, "class_pool_with_mode", _once_broken)
    got, sent, lines = steps()
    assert got.resolved_uri == LOT and sent == ORDINARY
    assert lines == ["not started (RuntimeError)", "not used (it had not started)"]


@pytest.mark.parametrize("down", ["throughout", "after the early call"])
def test_on_an_outage_is_still_resolves_503(steps, monkeypatch, down):
    """The early step swallows an outage, as it has nobody to answer. /resolve checks again."""
    monkeypatch.setenv(SETTING, "1")
    monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", True)
    broken = {"now": down == "throughout"}

    def _check(email, uri):
        if broken["now"]:
            raise HTTPException(status_code=503, detail="the permission service is down")
        return True
    monkeypatch.setattr(eo, "_can_view_class", _check)
    steps.world.after = lambda: broken.update(now=True)
    with pytest.raises(HTTPException) as failed:
        steps()
    assert failed.value.status_code == 503
    assert steps.model.log.count("subject") == (0 if down == "throughout" else 1)


def test_on_an_early_call_still_searching_is_not_waited_for(steps, monkeypatch):
    monkeypatch.setenv(SETTING, "1")
    real, calls = eo.class_pool_with_mode, []

    async def _slow_first(**kw):
        calls.append(1)
        if len(calls) == 1:
            await asyncio.sleep(30)
        return await real(**kw)
    monkeypatch.setattr(eo, "class_pool_with_mode", _slow_first)
    started = time.monotonic()
    _, sent, lines = steps()
    assert time.monotonic() - started < 20
    assert sent == ORDINARY and lines == ["not used (it had not started)"]


def _early_search_takes(monkeypatch, seconds):
    """The early step's class search (the first) takes `seconds` longer."""
    real, calls = eo.class_pool_with_mode, []

    async def _slow_first(**kw):
        calls.append(1)
        if len(calls) == 1:
            await asyncio.sleep(seconds)
        return await real(**kw)
    monkeypatch.setattr(eo, "class_pool_with_mode", _slow_first)


def _early_key_takes(monkeypatch, seconds):
    """The early step's request key (the first one asked for the subject call) takes `seconds` longer."""
    real, calls = eo.b._key, []

    async def _slow_first(name, *a, **kw):
        if name == "ClassifyDomainIntent":
            calls.append(1)
            if len(calls) == 1:
                await asyncio.sleep(seconds)
        return await real(name, *a, **kw)
    monkeypatch.setattr(eo.b, "_key", _slow_first)


@pytest.mark.parametrize("slow", [_early_search_takes, _early_key_takes], ids=["the-search", "the-key"])
def test_on_an_early_call_resolve_gave_up_on_never_starts(steps, monkeypatch, slow):
    """Gov's first probe: /resolve took the entry while the early step was still searching, or
    still working out its key, the last await before the call."""
    monkeypatch.setenv(SETTING, "1")
    slow(monkeypatch, 0.5)
    steps.world.resolves, steps.world.linger = 2, 1.0
    _, sent, lines = steps()
    assert lines == ["not used (it had not started)"]
    assert sent.count("subject") == 2, "each /resolve asks once, and nothing else does"


def test_on_an_early_call_a_later_ask_replaced_never_starts(steps, monkeypatch):
    """Gov's third probe: the same person asked the same words again while the first early step was
    still searching. The entry is the later ask's now, so only the later ask's call starts."""
    monkeypatch.setenv(SETTING, "1")
    _early_search_takes(monkeypatch, 0.5)
    steps.world.intents, steps.world.resolves, steps.world.linger = 2, 0, 1.0
    _, sent, _ = steps()
    assert sent.count("intent") == 2
    assert sent.count("subject") == 1, "the first ask's early step found its entry replaced"


def test_on_a_conversational_question_still_searching_never_starts(steps, monkeypatch):
    """Gov's second probe: intent dropped the entry while the early step was still searching."""
    monkeypatch.setenv(SETTING, "1")
    _early_search_takes(monkeypatch, 0.5)
    steps.model.mode = "CONVERSATIONAL"
    steps.world.resolves, steps.world.linger = 0, 1.0
    _, sent, lines = steps()
    assert lines == ["not used (the question is conversational)"]
    assert "subject" not in sent


def test_on_the_early_call_is_for_the_first_domain_the_caller_sent(steps, monkeypatch):
    """The supervisor sends /resolve the first domain as the caller ordered them; `_bound` may
    put the same domains in another order."""
    monkeypatch.setenv(SETTING, "1")
    steps.world.domains, steps.world.resolve_domain = ["SAFETY", "COST"], "SAFETY"
    _, sent, lines = steps()
    assert sent.count("subject") == 1 and lines == ["started", "used"]


def test_on_a_call_made_on_another_event_loop_is_not_awaited(steps, monkeypatch):
    monkeypatch.setenv(SETTING, "1")
    steps.world.two_loops = True
    got, sent, lines = steps()
    assert got.resolved_uri == LOT and sent.count("subject") == 2
    assert lines == ["started", "not used (it had not started)"]


def test_no_chart_values_file_turns_it_on():
    on = [p.name for p in (ROOT / "helm" / "invincible-agent").glob("values*.yaml")
          for line in p.read_text(encoding="utf-8").splitlines()
          if SETTING in line and not line.lstrip().startswith("#")]
    assert on == []
