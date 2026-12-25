"""A dead-end class pool grounds on the class the question's verb takes as input.

THE DEFECT (live walk on 201, caller bob / SAFETY_ENGINEER / [SUSTAINMENT]). Safety Q4 "what failed
on this part" and Q3 "risk of deferring this work order": `/resolve` recalled 10 classes for each
and NONE is served, so the productive-option gate stood down and recorded every candidate
`retained / no_verb_in_scope_but_pool_would_empty`. The LLM picked a dead end (safety#FailureRecord,
safety#RiskAssessment) and the router fell to the generalist. The verbs the questions name are
declared on classes that were never recalled: whatFailedOnThisPart on safety#SafetyCriticalItem and
pcn#Component, assessDeferralRisk on the MaintenanceWorkOrderRecord class.

THE RULING (architect, 2026-10-20): "the resolver prefers input-declared classes; seal with saf's two
phrasings." Built to fire ONLY when the served set is non-empty and no recalled class is served.
SUPERSEDED IN PART 2026-10-20: when the input-declared pool is empty too, the pool is now EMPTY (tests/routing/test_a_class_enters_the_pool_only_as_a_verbs_input.py).

THE LIVE NUMBERS (predicate_hybrid_search, SUSTAINMENT, as bob): Q4 whatFailedOnThisPart 0.923/0.910,
failureTrendForThisPlatformByMonth 0.834 (input Platform), rendersAs 0.523; Q3 assessDeferralRisk
0.893, rendersAs 0.618, draftRiskAssessment 0.519 (input Hazard); off-topic control rendersAs 0.763,
0.710, 0.700, traceLineage 0.692. The floor is 0.80, a sample of one negative.

Drives the REAL `eo.resolve`.
Run: uv run --frozen pytest tests/routing/test_a_dead_end_pool_grounds_on_the_input_the_question_names.py -v
"""
from __future__ import annotations

import random
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

_REPO = Path(__file__).resolve().parents[2]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from agent_fleet.ontology_service.input_declared import input_declared_classes  # noqa: E402

SAFETY = "http://internal/sustainment/safety#"
PCN = "http://internal/sustainment/pcn#"
PRODUCT = "http://internal/sustainment/product#"
S3KL = "http://www.lksoft.com/s3kl#"
MESH = "http://invincible-agent/mesh#"
MRO = "https://spec.industrialontologies.org/ontology/construct/"

SCI = SAFETY + "SafetyCriticalItem"
COMPONENT = PCN + "Component"
PLATFORM = SAFETY + "Platform"
HAZARD = SAFETY + "Hazard"
WORK_ORDER = MRO + "MaintenanceWorkOrderRecord"
FAILURE_RECORD = SAFETY + "FailureRecord"

Q4 = "what failed on this part"
Q3 = "risk of deferring this work order"
NAPOLEON = "what color was Napoleon's horse"

Q4_POOL = [
    FAILURE_RECORD, S3KL + "FailureMode", PRODUCT + "Part", S3KL + "LSAFailureMode",
    S3KL + "LSACandidateFailureModeAndEffectAnalysisActivity", S3KL + "FunctionalFailure",
    S3KL + "PartAsDesigned", S3KL + "FailureModeLocalizationAbilityRating",
    S3KL + "HardwarePartRepairabilityStrategy", S3KL + "FailureModeDetection",
]
Q3_POOL = [
    S3KL + "TaskRequirementDecision_Deferred", S3KL + "TaskRevisionStatus_inWork",
    S3KL + "BreakdownRevisionStatus_inWork", SAFETY + "RiskAssessment",
    SAFETY + "AcceptanceAuthority", PRODUCT + "ApprovedSourceRelationship",
    S3KL + "BreakdownElementRevisionStatus_inWork", S3KL + "TaskRevisionWarningCautionNote",
    MESH + "ResolvableReferent", FAILURE_RECORD,
]

# What is actually served (include_referents=False): the verbs' inputs, none of the recalled pool.
SERVED = frozenset({SCI, COMPONENT, PLATFORM, HAZARD, WORK_ORDER})
# A declared referent outside the recalled pools (measured: the gate stood down, so no pooled class was served).
SERVED_WITH_REFERENT = SERVED | {MESH + "SomeOtherReferent"}


def _verb(verb, input_uri, score, desc="a verb"):
    return {"verb_iri": MESH + verb, "input_uri": input_uri, "output_uri": "", "endpoint": "http://e/x",
            "score": score, "description": desc}


def _renderer(score):
    return {"verb_iri": MESH + "rendersAs", "input_uri": SAFETY + "Rendered", "output_uri": "",
            "endpoint": "", "score": score, "description": ""}


Q4_ROWS = [
    _verb("whatFailedOnThisPart", SCI, 0.923, "failures for one part"),
    _verb("whatFailedOnThisPart", COMPONENT, 0.910, "failures for one part"),
    _verb("failureTrendForThisPlatformByMonth", PLATFORM, 0.834),
    _renderer(0.523),
]
Q3_ROWS = [
    _verb("assessDeferralRisk", WORK_ORDER, 0.893, "cost of deferring"),
    _renderer(0.618),
    _verb("draftRiskAssessment", HAZARD, 0.519),
]
NAPOLEON_ROWS = [_renderer(0.763), _renderer(0.710), _renderer(0.700),
                 _verb("traceLineage", SAFETY + "Thing", 0.692)]


class _Tb:
    def __init__(self):
        self.values = {}
        tb = self

        class _OC:
            @staticmethod
            def add_value(uri):
                class _V:
                    @staticmethod
                    def description(d):
                        tb.values[uri] = d
                        return _V
                return _V
        self.OntologyClass = _OC


class _Baml:
    def __init__(self):
        self.offered = None

    async def ClassifyDomainIntent(self, **kw):
        self.offered = list(kw["baml_options"]["tb"].values)
        first = self.offered[0]

        class _R:
            resolved_uri = first
            confidence_score = 0.9
            reasoning = ""
            instance_identifier = None
        return _R()


@pytest.fixture
def rig(monkeypatch):
    from agent_fleet.ontology_service import main as eo

    class R:
        pass

    r = R()
    r.eo = eo
    r.baml = _Baml()
    r.served_calls = []
    r.verb_calls = []
    r.pool = Q4_POOL
    r.rows = Q4_ROWS
    r.verb_exc = None
    r.served_for = lambda include_referents: SERVED_WITH_REFERENT if include_referents else SERVED

    async def _docs(request):
        return None

    async def _pool(**kw):
        return [{"uri": u, "label": u.rsplit("#", 1)[-1], "description": "d", "score": None}
                for u in r.pool], "hybrid"

    async def _served(domains, include_referents=False):
        r.served_calls.append(include_referents)
        return r.served_for(include_referents)

    async def _verbs(query, entitled_domains, limit=10, user_email="", verb_iris=None, without=None, embedded=()):
        r.verb_calls.append(query)
        if r.verb_exc is not None:
            raise r.verb_exc
        return [row for i, row in enumerate(r.rows) if i not in (without or ())]

    def _store(query, domains, limit, verb_iris=None, without=None, vector=(), renderers=False):
        return [{**row, "id": i} for i, row in enumerate(r.rows)]

    monkeypatch.setattr(eo, "_resolve_docs_subject", _docs)
    monkeypatch.setattr(eo, "class_pool_with_mode", _pool)
    monkeypatch.setattr(eo, "_served_class_uris", _served)
    monkeypatch.setattr(eo, "predicate_hybrid_search", _verbs)
    monkeypatch.setattr(eo, "_predicate_hybrid_search_sync", _store)
    monkeypatch.setattr(eo, "_question_vector", lambda _q: None)
    monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", False)
    monkeypatch.setattr(eo, "_can_view_class", lambda email, uri: True)
    monkeypatch.setattr(eo, "_NEO4J_DRIVER", None)
    monkeypatch.setattr(eo, "TypeBuilder", _Tb)
    monkeypatch.setattr(eo, "b", r.baml)

    async def run(query):
        return await eo.resolve(eo.ResolveRequest(
            query=query, domain="SUSTAINMENT", domains=["SUSTAINMENT"], user_email="bob@example.com"))
    r.run = run
    return r


def _removed(resp):
    return {e["uri"]: (e["disposal"], e["reason"]) for e in resp.excluded}


REMOVED = {("removed", "no_verb_in_scope")}


# 1
@pytest.mark.asyncio
async def test_q4_phrasing_offers_the_two_declared_inputs_and_not_platform(rig):
    resp = await rig.run(Q4)
    assert set(rig.baml.offered) == {SCI, COMPONENT}
    assert PLATFORM not in rig.baml.offered
    assert not any("Rendered" in u for u in rig.baml.offered)
    assert _removed(resp) == {u: ("removed", "input_declared_preferred") for u in Q4_POOL}
    assert len(resp.excluded) == 10


# 2
@pytest.mark.asyncio
async def test_the_fixture_rejects_re_ranking_the_recalled_pool(rig):
    await rig.run(Q4)
    assert set(rig.baml.offered) & set(Q4_POOL) == set()


# 3
@pytest.mark.asyncio
async def test_q3_phrasing_offers_the_work_order_record(rig):
    rig.pool, rig.rows = Q3_POOL, Q3_ROWS
    await rig.run(Q3)
    assert set(rig.baml.offered) == {WORK_ORDER}


# 4
@pytest.mark.asyncio
async def test_control_a_served_recalled_class_means_no_verb_search(rig):
    rig.pool = [COMPONENT, FAILURE_RECORD]
    resp = await rig.run("tell me about this component")
    assert rig.verb_calls == []
    assert set(rig.baml.offered) == {COMPONENT}
    assert _removed(resp) == {FAILURE_RECORD: ("removed", "no_verb_in_scope")}
    assert "input_declared" not in resp.provenance


# 5
@pytest.mark.asyncio
async def test_control_off_topic_the_floor_holds_and_the_pool_empties(rig):
    rig.rows = NAPOLEON_ROWS
    resp = await rig.run(NAPOLEON)
    assert rig.baml.offered is None
    assert set(_removed(resp).values()) == REMOVED
    assert resp.provenance["input_declared"]["reason"] == "no_verb_above_floor"


# 6
@pytest.mark.asyncio
async def test_a_renderer_on_top_is_not_offered_and_the_next_real_verb_is(rig):
    rig.rows = [_renderer(0.95)] + Q3_ROWS
    rig.pool = Q3_POOL
    await rig.run(Q3)
    assert set(rig.baml.offered) == {WORK_ORDER}


# 7
@pytest.mark.asyncio
async def test_visibility_gate_holds_for_an_injected_class(rig, monkeypatch):
    eo = rig.eo
    monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", True)
    monkeypatch.setattr(eo, "_can_view_class", lambda email, uri: uri != COMPONENT)
    await rig.run(Q4)
    assert set(rig.baml.offered) == {SCI}


@pytest.mark.asyncio
async def test_visibility_denying_every_input_above_the_floor_empties_the_pool(rig, monkeypatch):
    eo = rig.eo
    monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", True)
    monkeypatch.setattr(eo, "_can_view_class", lambda email, uri: uri not in (SCI, COMPONENT, PLATFORM))
    resp = await rig.run(Q4)
    assert rig.baml.offered is None
    assert set(_removed(resp).values()) == REMOVED


@pytest.mark.asyncio
async def test_a_top_verb_with_no_visible_input_leaves_the_answer_it_would_leave_unregistered(rig, monkeypatch):
    """The next verb above the floor grounds the question, exactly as when nobody registered the first."""
    eo = rig.eo
    monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", True)
    monkeypatch.setattr(eo, "_can_view_class", lambda email, uri: uri not in (SCI, COMPONENT))
    withheld = await rig.run(Q4)
    offered = rig.baml.offered
    rig.rows = [r for r in rig.rows if r["input_uri"] not in (SCI, COMPONENT)]
    assert (withheld, offered) == (await rig.run(Q4), rig.baml.offered)
    assert set(offered) == {PLATFORM}


# 8
@pytest.mark.asyncio
async def test_served_is_asked_without_referents_and_an_unserved_input_is_not_offered(rig):
    rig.served_for = lambda include_referents: (
        SERVED_WITH_REFERENT if include_referents else frozenset({SCI, PLATFORM}))
    # the gate's own question (with referents) must still find no recalled class served
    await rig.run(Q4)
    assert False in rig.served_calls and True in rig.served_calls
    assert set(rig.baml.offered) == {SCI}


# 9
@pytest.mark.asyncio
@pytest.mark.parametrize("exc", [HTTPException(status_code=503, detail="down"), RuntimeError("boom")])
async def test_verb_recall_failure_does_not_admit_the_dead_ends(rig, exc):
    rig.verb_exc = exc
    resp = await rig.run(Q4)
    assert rig.baml.offered is None
    assert set(_removed(resp).values()) == REMOVED
    assert resp.provenance["input_declared"]["reason"] == "verb_recall_failed"


# 10
def _pure(rows, floor=0.80, served=SERVED):
    return input_declared_classes(rows, served=served, floor=floor)


def test_pure_floor_boundary():
    kept, _ = _pure([_verb("v", SCI, 0.80)])
    assert [c["uri"] for c in kept] == [SCI]
    dropped, trace = _pure([_verb("v", SCI, 0.799)])
    assert dropped == [] and trace["reason"] == "no_verb_above_floor"


def test_pure_dedups_keeping_first():
    kept, _ = _pure([_verb("v", SCI, 0.9), _verb("v", SCI, 0.85)])
    assert [(c["uri"], c["score"]) for c in kept] == [(SCI, 0.9)]


def test_pure_top_verb_only():
    kept, _ = _pure(Q4_ROWS)
    assert {c["uri"] for c in kept} == {SCI, COMPONENT}


def test_pure_drops_none_scores_and_endpointless_rows():
    kept, trace = _pure([_verb("v", SCI, None), _renderer(0.99)])
    assert kept == [] and trace["reason"] == "no_verb_above_floor"


def test_pure_an_unserved_class_is_listed():
    kept, trace = _pure([_verb("v", SCI, 0.9), _verb("v", COMPONENT, 0.9)], served={SCI})
    assert [c["uri"] for c in kept] == [SCI]
    assert trace["dropped"] == [{"uri": COMPONENT, "check": "not_served"}]


# A row on a class the caller may not see: the reply is the one of a store without that row.
@pytest.fixture
def gated(rig, monkeypatch):
    """`await gated(rows)`: the whole reply and what the model was offered, for a caller who may not
    see `gated.hidden`. `gated.unoffered` are the actions registered and not offered."""
    rig.hidden, rig.unoffered, rig.asked = {SCI}, frozenset(), []

    def _view(email, uri):
        rig.asked.append((email, uri))
        return uri not in rig.hidden

    async def _unoffered(*_a):
        return rig.unoffered

    monkeypatch.setattr(rig.eo, "ENABLE_AGENTIC_AUTH", True)
    monkeypatch.setattr(rig.eo, "_can_view_class", _view)
    monkeypatch.setattr(rig.eo, "_read_unoffered", _unoffered)

    async def go(rows):
        rig.rows, rig.baml.offered = rows, None
        reply = await rig.run(Q4)
        return reply.model_dump(), rig.baml.offered
    go.rig = rig
    return go


def _without(rows, hidden):
    return [r for r in rows if r["input_uri"] not in hidden]


@pytest.mark.asyncio
@pytest.mark.parametrize("served", [True, False], ids=["served", "not-served"])
@pytest.mark.parametrize("rows, top_score, offered", [
    ([_verb("v", SCI, 0.95), _verb("v", COMPONENT, 0.90)], 0.90, [COMPONENT]),
    ([_verb("v", SCI, 0.95), _verb("v", COMPONENT, 0.70)], 0.70, None),
    ([_verb("top", SCI, 0.95), _verb("next", PLATFORM, 0.85)], 0.85, [PLATFORM]),
    ([_verb("v", SCI, 0.95)], None, None),
], ids=["it-sets-no-score", "it-passes-no-floor", "it-hides-no-other-verb", "alone"])
async def test_a_withheld_row_moves_nothing(gated, rows, top_score, offered, served):
    if not served:
        gated.rig.served_for = lambda _referents: frozenset({COMPONENT, PLATFORM, HAZARD})
    reply, prompt = await gated(rows)
    assert (reply, prompt) == await gated(_without(rows, {SCI}))
    assert reply["provenance"]["input_declared"]["top_score"] == top_score and prompt == offered
    assert SCI not in repr((reply, prompt))


@pytest.mark.asyncio
@pytest.mark.parametrize("others", [[_verb("v", COMPONENT, 0.90)], []], ids=["beside-another", "alone"])
async def test_a_withheld_row_of_an_action_that_is_not_offered_is_not_counted(gated, others):
    gated.rig.unoffered = frozenset({MESH + "quiet"})
    assert await gated([_verb("quiet", SCI, 0.95), *others]) == await gated(others)
    reply, _ = await gated([_verb("quiet", PLATFORM, 0.95), _verb("v", COMPONENT, 0.90)])
    assert reply["provenance"]["input_declared"]["not_offered_dropped"] == 1, "the control: a visible one is"


@pytest.mark.asyncio
async def test_a_top_verb_that_names_no_input_class_leaves_like_a_withheld_one(gated):
    """Nobody can be asked whether the caller may see a class that is not named."""
    others = [_verb("v", COMPONENT, 0.85)]
    reply = await gated([_verb("top", "", 0.9), *others])
    assert not [uri for _, uri in gated.rig.asked if not uri], "a blank name is not asked about"
    assert reply == await gated(others)
    assert reply[0]["provenance"]["input_declared"]["verb_iri"] == MESH + "v"


@pytest.mark.asyncio
async def test_with_the_class_check_off_a_verb_that_names_no_input_is_still_named(gated, monkeypatch):
    monkeypatch.setattr(gated.rig.eo, "ENABLE_AGENTIC_AUTH", False)
    reply, _ = await gated([_verb("top", "", 0.9), _verb("v", COMPONENT, 0.85)])
    trace = reply["provenance"]["input_declared"]
    assert (trace["verb_iri"], trace["top_score"]) == (MESH + "top", 0.9)


@pytest.mark.asyncio
async def test_on_random_stores_the_reply_is_the_one_without_the_withheld_rows(gated):
    """The control is inside: with the check answering yes to all, many of the same stores differ."""
    rng, differ = random.Random(1), 0
    classes = [SCI, COMPONENT, PLATFORM, HAZARD, WORK_ORDER, ""]
    for _ in range(300):
        rows = [_verb(rng.choice("abc"), rng.choice(classes), round(rng.uniform(0.6, 1), 2))
                for _ in range(rng.randint(0, 6))]
        hidden = set(rng.sample(classes[:-1], rng.randint(1, 3)))
        served = frozenset(rng.sample(classes[:-1], 3))
        gated.rig.served_for = lambda referents, s=served: s | {MESH + "Other"} if referents else s
        gated.rig.unoffered = frozenset(MESH + v for v in "abc" if rng.random() < 0.2)
        gated.rig.hidden = hidden
        told = await gated(rows)
        alone = await gated(_without(rows, hidden))
        assert told == alone, rows
        gated.rig.hidden = set()
        differ += await gated(rows) != alone
    assert differ > 100


# Withheld rows would fill the search's places. The search leaves them out, so a visible match below
# them is not lost.
@pytest.mark.asyncio
@pytest.mark.parametrize("above, below, offered", [
    ([_verb(f"h{i}", SCI, 0.99) for i in range(10)], [_verb("v", COMPONENT, 0.90)], [COMPONENT]),
    ([_verb("v", COMPONENT, 0.99), *(_verb(f"h{i}", SCI, 0.95) for i in range(9))], [_verb("v", PLATFORM, 0.90)],
     [COMPONENT, PLATFORM]),
], ids=["the-only-match", "one-class-of-two"])
async def test_a_search_full_of_withheld_rows_loses_no_match(gated, monkeypatch, above, below, offered):
    async def _search(query, entitled_domains=None, limit=10, without=None, **_kw):
        ranked = [r for i, r in enumerate(gated.rig.rows) if i not in (without or ())]
        return sorted(ranked, key=lambda r: -r["score"])[:limit]

    monkeypatch.setattr(gated.rig.eo, "predicate_hybrid_search", _search)
    reply, prompt = await gated(above + below)
    assert (reply, prompt) == await gated(_without(above + below, {SCI}))
    assert SCI not in repr((reply, prompt)) and prompt == offered


@pytest.mark.asyncio
async def test_an_authorizer_that_cannot_answer_is_a_503(gated, monkeypatch):
    real = gated.rig.eo._can_view_class

    def _down(email, uri):
        if uri == COMPONENT:
            raise HTTPException(status_code=503, detail="authorization_unavailable")
        return real(email, uri)

    monkeypatch.setattr(gated.rig.eo, "_can_view_class", _down)
    with pytest.raises(HTTPException) as refused:
        await gated([_verb("v", SCI, 0.95), _verb("v", COMPONENT, 0.9)])
    assert refused.value.status_code == 503


# 11
@pytest.mark.asyncio
async def test_injected_classes_carry_label_description_and_the_trace(rig):
    resp = await rig.run(Q4)
    assert all(c["label"] and c["description"] for c in resp.candidates)
    assert {c["label"] for c in resp.candidates} == {"SafetyCriticalItem", "Component"}
    assert resp.provenance["input_declared"]["reason"] == "declared_input"


@pytest.fixture(autouse=True)
def _the_caller_is_verified(monkeypatch):
    """The engine binds the VERIFIED caller, never the body's identity (lane 74); this file's
    requests name bob@example.com, so that is who the token says they are."""
    from agent_fleet.ontology_service import main as _eo_main
    from tests._helpers.verified_caller import install as _install_caller
    return _install_caller(monkeypatch, _eo_main, "bob@example.com", ["SUSTAINMENT"])
