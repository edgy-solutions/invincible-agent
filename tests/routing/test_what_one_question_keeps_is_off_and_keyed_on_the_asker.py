"""THE LOOKUP REUSED AND THE KNOWN SLOT SKIPPED: each off unless set, each keyed on who asks what.

The architect's order (via Chris, 2026-12-03): "Build now, each behind its own setting that is off:
[...] the lookup reused; the slots call skipped when its one slot is known. Gov reviews the lookup's
key: the person, their token, their domains, the question and the name."

* `IAGENT_ROUTING_LOOKUP_REUSE_S`: a `mesh:resolveInstance` provider's reply is kept for N seconds.
* `IAGENT_ROUTING_SKIP_KNOWN_SLOT`: /fill_slots makes no model call when the verb has ONE spoken
  slot and /resolve found the ONE thing the question names.

Provider calls go through an `httpx.MockTransport`; the model client is a recorder.

Run: uv run pytest tests/routing/test_what_one_question_keeps_is_off_and_keyed_on_the_asker.py -q
"""
from __future__ import annotations

import asyncio
import json
import time

import httpx
import pytest

pytest.importorskip("rdflib")

from iagent_mesh.transport_auth import CallerIdentity  # noqa: E402

from agent_fleet.ontology_service import main as eo  # noqa: E402
from agent_fleet.ontology_service import short_reuse  # noqa: E402

REUSE, SKIP = "IAGENT_ROUTING_LOOKUP_REUSE_S", "IAGENT_ROUTING_SKIP_KNOWN_SLOT"
ALICE, BOB = "alice@example.com", "bob@example.com"
TOKEN = "tok-one-0123456789"
URL = "http://provider-x.invalid/resolve_instance"
ROW = {"provider": "provider_x", "endpoint_url": URL, "timeout_s": 2.0, "domains": []}
LOT, PART = "http://x/Lot", "http://x/Part"
VERB = "mesh:costOfLot"
REAL_CLIENT = httpx.AsyncClient


def _person(who=ALICE):
    return CallerIdentity(who, True, "verified", {"exp": time.time() + 86400})


class _Clock:
    now = 100.0

    def __call__(self):
        return self.now


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    c = _Clock()
    monkeypatch.setattr(eo, "_LOOKUP_REPLIES", short_reuse.ShortStore(clock=c))
    monkeypatch.setattr(eo, "_NAMED_THINGS", short_reuse.ShortStore(clock=c))
    monkeypatch.delenv(REUSE, raising=False)
    monkeypatch.delenv(SKIP, raising=False)
    return c


@pytest.fixture()
def ask(monkeypatch):
    """`ask(**overrides)` makes one lookup; `ask.seen` is every request a provider received."""
    seen: list = []
    reply = {"status": 200, "candidates": [
        {"instance_id": "http://x/i1", "class_uri": LOT, "label": "Lot 4", "score": 1.0}]}

    def handler(request):
        seen.append(request)
        if reply["status"] == "timeout":
            raise httpx.ReadTimeout("slow", request=request)
        return httpx.Response(reply["status"], json={"candidates": reply["candidates"]})

    class _Httpx:
        AsyncClient = staticmethod(
            lambda *a, timeout=None, **kw: REAL_CLIENT(transport=httpx.MockTransport(handler), timeout=timeout))

        def __getattr__(self, name):
            return getattr(httpx, name)

    monkeypatch.setattr(eo, "httpx", _Httpx())

    def go(*, who=ALICE, email=None, token=TOKEN, domains=("COST",), query="q", name="lot 4", row=ROW,
           identity="person"):
        monkeypatch.setattr(eo, "_current_caller",
                            lambda: _person(who) if identity == "person" else identity)

        async def one():
            eo._INBOUND_BEARER.set(token)
            return await eo._call_or_reuse_resolver(row, name, query, user_email=email or who,
                                           entitled_domains=list(domains))
        return asyncio.run(one())
    go.seen, go.reply = seen, reply
    return go


# == the lookup ====================================================================================

@pytest.mark.parametrize("value", [None, "", "0", "soon", "-5", "nan", "inf"])
def test_off_every_lookup_asks_the_provider_and_nothing_is_kept(ask, monkeypatch, value):
    if value is not None:
        monkeypatch.setenv(REUSE, value)
    ask(), ask()
    assert len(ask.seen) == 2
    assert len(eo._LOOKUP_REPLIES) == 0


def test_on_the_same_asker_question_and_name_ask_once_and_get_the_same_reply(ask, monkeypatch):
    monkeypatch.setenv(REUSE, "30")
    first = ask()
    for _, kept in eo._LOOKUP_REPLIES._items.values():
        kept.elapsed_s = 1.5  # the stub answers within a clock tick, which can read as 0.0
    second = ask()
    assert len(ask.seen) == 1
    assert (first.status, first.provider, first.endpoint_url) == (second.status, second.provider, second.endpoint_url)
    assert first.candidates == second.candidates and first.candidates
    # EVERY FIELD, so one added to the outcome later is kept too; only the time taken is this call's.
    for field in eo._ResolverOutcome.__slots__:
        if field != "elapsed_s":
            assert repr(getattr(first, field)) == repr(getattr(second, field)), field
    assert second.elapsed_s == 0.0


@pytest.mark.parametrize("which", ["the-first-reply", "the-reused-reply"])
def test_on_a_callers_edit_of_its_own_reply_never_reaches_the_next_caller(ask, monkeypatch, which):
    monkeypatch.setenv(REUSE, "30")
    mine = ask()
    if which == "the-reused-reply":
        mine = ask()
    mine.provider = "edited"
    mine.candidates.clear()
    again = ask()
    assert len(ask.seen) == 1
    assert again.provider == "provider_x"
    assert [c.class_uri for c in again.candidates] == [LOT]


def _stepped_outcomes(monkeypatch):
    """Every provider outcome engine O builds gets its own `elapsed_s` (0.25 s, 0.5 s, ...),
    whatever the box's load. The clock itself is left alone: `_call_resolver` imports `time` in
    the function, and a patched `time.monotonic` would move the event loop's clock too."""
    real, made = eo._ResolverOutcome, [0]

    class _Stepped(real):
        __slots__ = ()

        def __init__(self, **kw):
            made[0] += 1
            super().__init__(**{**kw, "elapsed_s": made[0] * 0.25})

    monkeypatch.setattr(eo, "_ResolverOutcome", _Stepped)
    return made


def _without_timing(value):
    """The result with every `elapsed_s` taken out: how long a provider took is not the answer."""
    if isinstance(value, dict):
        return {k: _without_timing(v) for k, v in value.items() if k != "elapsed_s"}
    if isinstance(value, (list, tuple)):
        return type(value)(_without_timing(v) for v in value)
    return value


@pytest.mark.parametrize("value,calls", [(None, 2), ("30", 1)])
def test_the_subject_steps_own_fan_out_is_what_reuses(ask, monkeypatch, value, calls):
    """The wiring: `_resolve_instance`, the one fan-out both steps call, goes through the reuse.

    The two answers are compared without `elapsed_s`. That field is a measured time, and a reused
    reply's is 0.0, so comparing it made this test fail now and then under load (both arms, seen
    2026-12-04 at 8ac5bfe4). Here each outcome's time is stepped, so the field always differs and
    the comparison must leave it out."""
    if value:
        monkeypatch.setenv(REUSE, value)
    monkeypatch.setattr(eo, "_discover_instance_resolvers",
                        lambda refresh=False: eo.MeshResult.answered([ROW]))
    made = _stepped_outcomes(monkeypatch)
    ask.reply["candidates"] = []
    monkeypatch.setattr(eo, "_current_caller", lambda: _person())

    async def one():
        eo._INBOUND_BEARER.set(TOKEN)
        return await eo._resolve_instance("alpha", "q", ["COST"], user_email=ALICE,
                                          entitled_domains=["COST"])
    first, second = asyncio.run(one()), asyncio.run(one())
    assert len(ask.seen) == calls
    assert made[0] == calls  # an outcome is built per provider call; a kept one is copied
    assert first != second  # the control: the measured time is in the answer, and it moved
    assert _without_timing(first) == _without_timing(second)
    took = [o["elapsed_s"] for o in second[1]["instance_provider_outcomes"]]
    assert took == ([0.0] if calls == 1 else [0.5])  # a reused reply took no time


@pytest.mark.parametrize("change", [
    {"who": BOB}, {"email": BOB}, {"token": "tok-two-0123456789"}, {"domains": ("COST", "SAFETY")},
    {"domains": ("SAFETY",)}, {"domains": ()}, {"query": "another q"}, {"query": "Q"}, {"name": "lot 5"},
    {"row": {**ROW, "provider": "provider_y"}}, {"row": {**ROW, "endpoint_url": URL + "2"}},
], ids=lambda c: next(iter(c)))
def test_on_any_other_person_token_domains_question_name_or_provider_is_asked_again(ask, monkeypatch, change):
    monkeypatch.setenv(REUSE, "30")
    ask()
    ask(**change)
    assert len(ask.seen) == 2


@pytest.mark.parametrize("identity", [
    None, CallerIdentity("svc:engine-a", True, "verified"), CallerIdentity(ALICE, False, "no-verification-key")],
    ids=["nobody", "a-service", "a-claimed-person"])
def test_on_a_caller_who_is_not_a_verified_person_keeps_and_reads_nothing(ask, monkeypatch, identity):
    monkeypatch.setenv(REUSE, "30")
    ask()
    ask(identity=identity), ask(identity=identity)
    assert len(ask.seen) == 3
    assert len(eo._LOOKUP_REPLIES) == 1


def test_on_an_expired_token_is_refused_though_its_reply_is_still_kept(ask, monkeypatch):
    monkeypatch.setenv(REUSE, "30")
    ask()
    out = ask(identity=CallerIdentity(ALICE, True, "verified", {"exp": time.time() - 3600}))
    assert out.status == "session_expired" and not out.candidates


@pytest.mark.parametrize("bad", [500, 403, 401, "timeout"])
def test_on_a_failure_is_not_kept(ask, monkeypatch, bad):
    monkeypatch.setenv(REUSE, "30")
    ask.reply["status"] = bad
    assert ask().status != "ok"
    ask.reply["status"] = 200
    assert ask().candidates
    assert len(ask.seen) == 2


def test_on_an_empty_answer_is_an_answer(ask, monkeypatch):
    monkeypatch.setenv(REUSE, "30")
    ask.reply["candidates"] = []
    ask(), ask()
    assert len(ask.seen) == 1


@pytest.mark.parametrize("value, kept, gone", [("30", 29, 31), ("9999", 59, 61)])
def test_on_a_reply_lives_for_the_setting_and_never_over_a_minute(ask, monkeypatch, clock, value, kept, gone):
    monkeypatch.setenv(REUSE, value)
    ask()
    clock.now = 100.0 + kept
    ask()
    assert len(ask.seen) == 1
    clock.now = 100.0 + gone
    ask()
    assert len(ask.seen) == 2


def test_the_key_holds_no_token(ask, monkeypatch):
    monkeypatch.setenv(REUSE, "30")
    ask()
    assert len(eo._LOOKUP_REPLIES) == 1
    assert TOKEN not in repr(list(eo._LOOKUP_REPLIES._items.items()))


def test_the_store_is_bounded_and_drops_the_oldest():
    s = short_reuse.ShortStore(maxsize=2, clock=lambda: 0.0)
    for k in "abc":
        s.put(k, k, 10)
    assert [s.get(k) for k in "abc"] == [None, "b", "c"]


# == the known slot ================================================================================

ONE = [{"name": "lot", "type": "str", "kind": "spoken-mandatory", "referent": LOT}]


class _Model:
    def __init__(self):
        self.calls = 0

    async def FillVerbSlots(self, **kw):  # noqa: N802
        self.calls += 1

        class _R:
            slots_json = json.dumps({"lot": "from the model"})
            confidence = 0.8
            reasoning = "model"
        return _R()


@pytest.fixture()
def two_steps(monkeypatch):
    """`two_steps(...)`: what /resolve keeps, then the real /fill_slots. Returns (response, model
    calls, the names the slots step looked up)."""
    async def _resolve_instance(identifier, *args, **kw):
        looked_up.append(identifier)
        return LOT, {"instance_resolved": True, "instance_match": "exact", "instance_n": 1,
                     "instance_id": "http://x/i1", "instance_label": "Lot 4", "instance_score": 1.0}

    async def _bound(request, **kw):
        return request, None

    async def _chains(uris, *, caller):
        return {u: {PART: [PART], LOT: [LOT], "http://x/SubLot": ["http://x/SubLot", LOT]}.get(u, [u])
                for u in uris}, "ok"

    looked_up: list = []
    monkeypatch.setattr(eo, "_resolve_instance", _resolve_instance)
    monkeypatch.setattr(eo, "_bound", _bound)
    monkeypatch.setattr(eo, "_read_class_chains", _chains)
    monkeypatch.setattr(eo, "_NEO4J_DRIVER", object())

    def go(*, name="lot 4", refs=("Lot 4",), class_uri=LOT, decls=ONE, keep=True, who=ALICE,
           token=TOKEN, domains=("COST",), query="what did lot 4 cost"):
        model = _Model()
        looked_up.clear()
        monkeypatch.setattr(eo, "b", model)

        async def run():
            monkeypatch.setattr(eo, "_current_caller", lambda: _person(ALICE))
            eo._INBOUND_BEARER.set(TOKEN)
            if keep:
                eo._remember_named_thing(eo.ResolveRequest(
                    query="what did lot 4 cost", domains=["COST"], entity_refs=list(refs),
                    user_email=ALICE), name, class_uri)
            monkeypatch.setattr(eo, "_current_caller", lambda: _person(who))
            eo._INBOUND_BEARER.set(token)
            return await eo.fill_slots(eo.FillSlotsRequest(
                query=query, verb_iri=VERB, declarations=json.dumps(decls), user_email=who,
                acting_domains=list(domains)))
        return asyncio.run(run()), model.calls, list(looked_up)
    return go


@pytest.mark.parametrize("value", [None, "", "0", "off", "maybe"])
def test_off_the_model_is_asked_and_nothing_is_kept(two_steps, monkeypatch, value):
    if value is not None:
        monkeypatch.setenv(SKIP, value)
    _, calls, names = two_steps()
    assert (calls, names) == (1, ["from the model"])
    assert len(eo._NAMED_THINGS) == 0


def test_turned_off_the_model_is_asked_though_a_thing_is_still_kept(two_steps, monkeypatch):
    monkeypatch.setenv(SKIP, "1")
    assert two_steps()[1] == 0
    monkeypatch.delenv(SKIP)
    assert len(eo._NAMED_THINGS) == 1
    assert two_steps(keep=False)[1] == 1


@pytest.mark.parametrize("class_uri", [LOT, "http://x/SubLot"], ids=["same-kind", "a-subclass"])
def test_on_the_one_named_thing_fills_the_one_slot_without_the_model(two_steps, monkeypatch, class_uri):
    monkeypatch.setenv(SKIP, "1")
    out, calls, names = two_steps(class_uri=class_uri)
    assert calls == 0
    assert names == ["lot 4"], "the slots step must still resolve the name itself"
    asked = eo.FillSlotsResponse(**out.model_dump())
    monkeypatch.delenv(SKIP)
    from_model, _, _ = two_steps()
    assert asked.slots == from_model.slots and asked.slots, "the filled value has the same form either way"


LIST = [{**ONE[0], "type": "list[str]"}]
TWO = [*ONE, {"name": "fy", "type": "str", "kind": "spoken-optional"}]


@pytest.mark.parametrize("case", [
    {"refs": ("lot 4", "lot 5")},                    # two names: which one is the model's to say
    {"refs": ("estimate",)},                         # intent and the subject call heard two names
    {"class_uri": PART},                             # the thing is not the slot's kind
    {"decls": LIST}, {"decls": TWO},
    {"decls": [{**ONE[0], "referent": None}]},
    {"decls": [{**ONE[0], "referent": None}], "class_uri": None},   # no kind on either side is no match
    {"decls": [{**ONE[0], "values": ["lot 4"]}]},
    {"decls": [{**ONE[0], "narrowed_by": ["program"]}]},
    {"keep": False},
    {"who": BOB}, {"token": "tok-two-0123456789"}, {"domains": ("SAFETY",)}, {"query": "what did lot 5 cost"},
], ids=["two-refs", "two-names", "other-kind", "list-slot", "two-slots", "no-kind", "no-kind-at-all", "values", "narrowed",
        "nothing-kept", "other-person", "other-token", "other-domains", "other-question"])
def test_on_every_other_case_asks_the_model(two_steps, monkeypatch, case):
    monkeypatch.setenv(SKIP, "1")
    _, calls, _ = two_steps(**case)
    assert calls == 1


def test_on_a_question_about_a_docs_page_asks_the_model(two_steps, monkeypatch):
    monkeypatch.setenv(SKIP, "1")
    monkeypatch.setattr(eo, "_docs_pool_applies", lambda domains, subject_uri: True)
    monkeypatch.setattr(eo, "_docs_pool_accepts", lambda referent: False)
    _, calls, _ = two_steps()
    assert calls == 1


def test_on_the_named_thing_is_gone_after_two_minutes(two_steps, monkeypatch, clock):
    monkeypatch.setenv(SKIP, "1")
    assert two_steps()[1] == 0
    clock.now += 119
    assert two_steps(keep=False)[1] == 0
    clock.now += 2
    assert two_steps(keep=False)[1] == 1


@pytest.fixture()
def real_steps(two_steps, monkeypatch):
    """`real_steps(pool, intent_refs, heard)`: the real /resolve, then the real /fill_slots, for the
    same asker and words. Returns (the subject, model calls across both)."""
    now: dict = {}

    async def _none(request):
        return None

    async def _pool(**kw):
        return list(now["pool"]), "hybrid"

    async def _served(domains, include_referents=False):
        return frozenset({PART, LOT})

    async def _no_rows(*a, **kw):
        return []

    async def _answerable(uri, domains):
        return False

    class _Subject(_Model):
        async def ClassifyDomainIntent(self, **kw):  # noqa: N802
            class _R:
                resolved_uri = PART
                confidence_score = 0.9
                reasoning = ""
                instance_identifier = now["heard"]
            return _R()

    monkeypatch.setattr(eo, "_resolve_docs_subject", _none)
    monkeypatch.setattr(eo, "execute_sparql", _no_rows)
    monkeypatch.setattr(eo, "_preempted_subject_is_unanswerable", _answerable)
    monkeypatch.setattr(eo, "class_pool_with_mode", _pool)
    monkeypatch.setattr(eo, "_served_class_uris", _served)
    monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", False)
    monkeypatch.setattr(eo, "_can_view_class", lambda email, uri: True)
    monkeypatch.setattr(eo, "_current_caller", _person)

    def steps(pool, intent_refs, heard):
        now.update(pool=pool, heard=heard)
        model = _Subject()
        monkeypatch.setattr(eo, "b", model)

        async def run():
            eo._INBOUND_BEARER.set(TOKEN)
            got = await eo.resolve(eo.ResolveRequest(
                query="what did lot 4 cost", domain="COST", domains=["COST"], entity_refs=intent_refs,
                user_email=ALICE))
            await eo.fill_slots(eo.FillSlotsRequest(
                query="what did lot 4 cost", verb_iri=VERB, declarations=json.dumps(ONE),
                user_email=ALICE, acting_domains=["COST"]))
            return got
        return asyncio.run(run()).resolved_uri, model.calls

    return steps


A_CLASS = [{"uri": PART, "label": "Part", "description": "d", "score": None}]
ONE_THING = [
    # The subject's model call names it, and the lookup wins (step 4).
    (A_CLASS, [], "lot 4"),
    # No class is found, so the lookup on intent's one name answers first (step 1.6).
    ([], ["lot 4"], None),
]


@pytest.mark.parametrize("ask_", ONE_THING, ids=["the-subject-call-named-it", "the-lookup-answered-first"])
def test_on_the_real_resolve_keeps_the_thing_for_the_real_fill_slots(real_steps, monkeypatch, ask_):
    """The wiring: both places /resolve answers with one named thing."""
    assert real_steps(*ask_) == (LOT, 1)
    monkeypatch.setenv(SKIP, "1")
    assert real_steps(*ask_) == (LOT, 0)


@pytest.mark.parametrize("first", ONE_THING, ids=["the-subject-call-named-it", "the-lookup-answered-first"])
@pytest.mark.parametrize("second, subject", [
    ((A_CLASS, ["lot 4", "lot 5"], "lot 4"), LOT),      # two names heard this time
    ((A_CLASS, [], None), PART),                        # the subject call names nothing this time
], ids=["two-names", "no-name"])
def test_on_the_same_words_again_never_use_the_first_asks_thing(real_steps, monkeypatch, first, second,
                                                                subject):
    """The model is not the same twice. What counts is what THIS ask heard."""
    monkeypatch.setenv(SKIP, "1")
    assert real_steps(*first) == (LOT, 0)               # the control: the thing is kept and used
    assert real_steps(*second) == (subject, 1)
    assert len(eo._NAMED_THINGS) == 0
    assert real_steps(*first) == (LOT, 0)               # and it is kept again when heard alone


def test_on_a_docs_page_answer_also_drops_the_first_asks_thing(real_steps, monkeypatch):
    """The earliest way out of /resolve."""
    monkeypatch.setenv(SKIP, "1")
    assert real_steps(*ONE_THING[0]) == (LOT, 0)

    async def _page(request):
        return eo.SemanticResolutionResponse(resolved_uri=PART, confidence_score=0.9, reasoning="")

    monkeypatch.setattr(eo, "_resolve_docs_subject", _page)
    assert real_steps(*ONE_THING[0]) == (PART, 1)
