"""FAULT a OF THE THIRTY-RUN BINS, UNDER THE ARCHITECT'S 2026-12-31 RULING ON #1014.

THE FAILING QUESTIONS. X-1, X-2 and X-3 asked `mesh:explain` about a class (X-1 and X-2 a schema
description). The resolver grounded the class, and the productive-option gate then dropped it,
because no verb was found on it. `mesh:explain` answers any class, but it says so through a
declared flag, not through a verb edge on the class. Its REQUIRED slot's referent, `mesh:Thing`,
carries the node property `universal_referent`. The verb query reads that flag (LEG 3 of
`_FIND_COMPAT_VERBS_CYPHER`), and `CLASSES_WITH_A_VERB_CYPHER` does not.

THE RULING (architect, 2026-12-31; the noon ruling is withdrawn): "the universal verb takes no part
in narrowing classes. It counts in the served-class query only when the question is an explain-type
question, decided by rule on its wording ("what is", "explain", "what does ... mean", "describe"),
and is left out otherwise. For every other question the offered list must be byte-identical to
today's; perf's comparison is the test."

SO THIS FILE PINS FOUR THINGS:
  * the wording rule: each ruled wording has a question it must catch and one it must not;
  * today's statement, by hash: every question that is not explain-worded is sent exactly it;
  * the explain statement: today's plus one leg, and what that leg serves;
  * the call site: the explain read is asked only for an explain-worded question, only after
    today's lookup answered, and it can only widen today's served set.

WHAT THIS FILE CANNOT PROVE. The store double evaluates each leg by its TEXT (the convention of
`test_the_pool_reaches_the_universal_referent.py`). The join conditions are pinned by text arms
and are never EXECUTED here. A live Neo4j run, and perf's comparison over the thirty saved class
lists, close the rest.

Run: uv run --frozen --extra agent-fleet pytest tests/routing/test_explain_serves_every_class.py -v
"""
from __future__ import annotations

import asyncio
import hashlib
import sys
from pathlib import Path

import pytest
from fastapi import HTTPException

_REPO = Path(__file__).resolve().parents[2]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from agent_fleet.utils.explain_wording import (  # noqa: E402
    EXPLAIN_WORDINGS, KNOWN_ELSEWHERE_KEYS, is_explain_question, nobody_knows,
)
from agent_fleet.utils.mesh_graph import (  # noqa: E402
    CLASSES_WITH_A_VERB_CYPHER,
    CLASSES_WITH_A_VERB_FOR_EXPLAIN_CYPHER,
    RESOLVABLE_REFERENT_ROOT,
    UNIVERSAL_VERB_LEG_CYPHER,
)
# The master rig of the productive-option gate, reused so the call-site arms run the real route.
from tests.routing.test_a_class_enters_the_pool_only_as_a_verbs_input import (  # noqa: E402,F401
    COMPONENT,
    FAILURE_RECORD,
    NAPOLEON,
    PLATFORM,
    Q4,
    Q4_POOL,
    Q4_ROWS,
    S3KL,
    SCI,
    _assert_pool_emptied,
    _removed,
    _the_caller_is_verified,
    rig,
)

#: sha256 of `CLASSES_WITH_A_VERB_CYPHER` on master 30fe138e. The ruling: "For every other question
#: the offered list must be byte-identical to today's". Today's list comes from today's statement.
TODAYS_STATEMENT_SHA256 = "8c7408a7c99ac715170efb72b91118972bb7a790716e0ed287d931388c6f12b6"

FLAG_TEST = "coalesce(ref.universal_referent, false) = true"
OFFER_SWITCH = "$referent_root IS NOT NULL"
DOMAIN_RULE = "WHERE size($domains) = 0 OR registered = [] OR any(d IN registered WHERE d IN $domains)"

MESH = "http://invincible-agent/mesh#"
DOCPAGE = MESH + "DocPage"                        # explain's own registered subject
SCHEMA_DESCRIPTION = MESH + "SchemaDescription"   # X-1 / X-2: carries no verb of its own
DATASET = MESH + "Dataset"                        # X-3: a second verbless class
WBS = "http://invincible-agent/fin#WBSElement"    # verbless, NOT a declared referent
LOT = "http://invincible-agent/cost#Lot"          # a declared mesh:ResolvableReferent

_ALL_CLASSES = frozenset({DOCPAGE, SCHEMA_DESCRIPTION, DATASET, WBS, LOT})
_ASKED = ["DATA_ENGINEERING"]


def _legs(cypher: str) -> list[str]:
    return cypher.split("\nUNION\n")


# ── 1. the wording rule ─────────────────────────────────────────────────────────────────────


def test_the_rule_carries_the_ruled_four_wordings_and_no_others():
    assert [w for w, _ in EXPLAIN_WORDINGS] == ["what is", "explain", "what does ... mean", "describe"]


@pytest.mark.parametrize("question", [
    "What is a schema description?",
    "explain the failure record",
    "What does MTBF mean on this part?",
    "Describe the dataset",
    "so WHAT   IS lot 4",
], ids=["what-is", "explain", "what-does-mean", "describe", "case-and-spacing"])
def test_an_explain_worded_question_is_caught(question):
    assert is_explain_question(question)


@pytest.mark.parametrize("question", [
    "what does lot 4 cost?",                     # "what does" without "mean"
    "which parts are described as obsolete",     # "described" is not "describe"
    "what isolates the pump",                    # "isolates" is not "is"
    "the explanation of the fault",              # "explanation" is not "explain"
    "how much did lot 4 cost",
    Q4,
    NAPOLEON,
    "",
    None,
], ids=["what-does-no-mean", "described", "isolates", "explanation", "cost", "Q4", "napoleon",
        "empty", "none"])
def test_a_question_without_a_ruled_wording_is_not_caught(question):
    assert not is_explain_question(question)


# ── 2. today's statement is today's, and the explain statement is today's plus one leg ─────


def test_todays_statement_is_byte_identical_to_master():
    assert hashlib.sha256(CLASSES_WITH_A_VERB_CYPHER.encode()).hexdigest() == TODAYS_STATEMENT_SHA256
    assert FLAG_TEST not in CLASSES_WITH_A_VERB_CYPHER


def test_the_explain_statement_is_todays_with_the_universal_leg_appended():
    assert CLASSES_WITH_A_VERB_FOR_EXPLAIN_CYPHER == (
        CLASSES_WITH_A_VERB_CYPHER + "UNION" + UNIVERSAL_VERB_LEG_CYPHER)
    legs = _legs(CLASSES_WITH_A_VERB_FOR_EXPLAIN_CYPHER)
    assert len(legs) == 3
    assert [FLAG_TEST in leg for leg in legs] == [False, False, True]


def test_the_universal_leg_has_no_aggregate():
    # The `count(r)` form returned one row holding 0 when nothing matched (rev-c, 12-28).
    assert "count(" not in UNIVERSAL_VERB_LEG_CYPHER.lower()


def test_the_universal_leg_joins_the_verbs_own_edge_with_an_endpoint():
    text = " ".join(UNIVERSAL_VERB_LEG_CYPHER.split())
    assert "r.iri = p.verb_iri AND r._tool_urn = p._tool_urn" in text
    assert "coalesce(r.endpoint_url, '') <> ''" in text
    assert "coalesce(p.required, false) = true" in text


def test_the_universal_leg_is_switched_off_by_the_null_root():
    assert OFFER_SWITCH in " ".join(UNIVERSAL_VERB_LEG_CYPHER.split())


def test_the_universal_leg_reads_the_same_flag_as_the_verb_query():
    from agent_fleet.ontology_service import main as eo
    assert FLAG_TEST in eo._FIND_COMPAT_VERBS_CYPHER
    assert FLAG_TEST in UNIVERSAL_VERB_LEG_CYPHER


def test_the_universal_leg_counts_a_verb_only_where_the_first_leg_would():
    assert DOMAIN_RULE in " ".join(UNIVERSAL_VERB_LEG_CYPHER.split())


# ── the store double: answers each leg only when the statement carries it ───────────────────


class _Store:
    """explain (subject DocPage, required slot -> a flagged mesh:Thing), three verbless classes
    and one declared referent. `explain_domains` is explain's registration: `[]` is today's."""

    def __init__(self, *, flags_thing: bool = True, explain_domains: list | None = None,
                 fail: bool = False):
        self.flags_thing = flags_thing
        self.explain_domains = [] if explain_domains is None else explain_domains
        self.fail = fail
        self.calls: list[tuple[str, dict]] = []

    def rows(self, cypher: str, params: dict) -> list[dict]:
        if self.fail:
            raise RuntimeError("the store is down")
        out: set[str] = set()
        legs = _legs(cypher)
        asked = params.get("domains") or []
        verb = self.explain_domains
        counts_here = not asked or not verb or any(d in asked for d in verb)
        # LEG 1: a verb edge of the class's own: only DocPage has one.
        if "MATCH (anc)-[r]->" in legs[0] and counts_here:
            out.add(DOCPAGE)
        # LEG 2: the referent leg, switched off by a null root.
        if any("m.uri = $referent_root" in leg for leg in legs) and \
                params.get("referent_root") == RESOLVABLE_REFERENT_ROOT:
            out.add(LOT)
        # LEG 3, as the statement spells it. A rule whose text is not there exactly is read as
        # its looser neighbour: without the domain rule any verb row serves every class.
        uni = [leg for leg in legs if FLAG_TEST in leg]
        if uni and self.flags_thing:
            text = " ".join(uni[0].split())
            switched_on = OFFER_SWITCH not in text or params.get("referent_root") is not None
            if switched_on and (DOMAIN_RULE not in text or counts_here):
                out.update(_ALL_CLASSES)
        return [{"uri": u} for u in sorted(out)]


class _Session:
    def __init__(self, store: _Store):
        self._store = store

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def run(self, cypher: str, **params):
        self._store.calls.append((cypher, params))
        return self._store.rows(cypher, params)


class _Driver:
    def __init__(self, store: _Store):
        self.store = store

    def session(self, *a, **kw):
        return _Session(self.store)


@pytest.fixture
def eo(monkeypatch):
    from agent_fleet.ontology_service import main as _eo
    monkeypatch.setattr(_eo, "_SERVED_CACHE", {})
    return _eo


def _with(eo, monkeypatch, store: _Store):
    monkeypatch.setattr(eo, "_NEO4J_DRIVER", _Driver(store))
    return store


# ── 3. what each read sends ─────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("include_referents", [True, False], ids=["offer", "answer"])
def test_todays_lookup_sends_todays_statement_and_todays_parameters(eo, monkeypatch, include_referents):
    store = _with(eo, monkeypatch, _Store())
    asyncio.run(eo._served_class_uris(_ASKED, include_referents=include_referents))
    [(cypher, params)] = store.calls
    assert cypher == CLASSES_WITH_A_VERB_CYPHER
    assert set(params) == {"domains", "referent_root"}


def test_the_protocols_operation_is_unchanged():
    # A parameter on `classes_with_a_verb` is an SDK release; the explain read is its own method.
    import inspect
    from agent_fleet.utils.mesh_graph import Neo4jGraph
    assert set(inspect.signature(Neo4jGraph.classes_with_a_verb).parameters) == {
        "self", "initiator", "domains", "include_referents"}


@pytest.mark.parametrize("reads", [("classes_with_a_verb",), ()], ids=["admitted", "not-admitted"])
def test_the_explain_read_is_admitted_exactly_as_the_offer_question(eo, reads):
    # A service may ask it where it may ask `classes_with_a_verb`, and nowhere else.
    from agent_fleet.utils.mesh_graph import Neo4jGraph
    store = _Store()
    graph = Neo4jGraph(driver=_Driver(store), service_reads=reads)
    if reads:
        assert graph.classes_with_a_verb_for_explain(eo._SCHEMA_READER, _ASKED).outcome == "answered"
        assert [c for c, _ in store.calls] == [CLASSES_WITH_A_VERB_FOR_EXPLAIN_CYPHER]
    else:
        with pytest.raises(Exception):
            graph.classes_with_a_verb_for_explain(eo._SCHEMA_READER, _ASKED)
        assert store.calls == []


def test_the_explain_lookup_sends_the_explain_statement(eo, monkeypatch):
    store = _with(eo, monkeypatch, _Store())
    asyncio.run(eo._served_class_uris(_ASKED, include_referents=True))
    asyncio.run(eo._served_class_uris_for_explain(_ASKED))
    assert [c for c, _ in store.calls] == [CLASSES_WITH_A_VERB_CYPHER, CLASSES_WITH_A_VERB_FOR_EXPLAIN_CYPHER]
    assert set(store.calls[1][1]) == {"domains", "referent_root"}
    assert store.calls[1][1]["referent_root"] == RESOLVABLE_REFERENT_ROOT


# ── 4. what the explain read serves ─────────────────────────────────────────────────────────


def test_today_a_verbless_class_is_not_served(eo, monkeypatch):
    _with(eo, monkeypatch, _Store())
    served = asyncio.run(eo._served_class_uris(_ASKED, include_referents=True))
    assert SCHEMA_DESCRIPTION not in served and DATASET not in served


def test_an_agnostic_universal_verb_serves_every_class_for_an_explain_question(eo, monkeypatch):
    _with(eo, monkeypatch, _Store(explain_domains=[]))
    assert asyncio.run(eo._served_class_uris_for_explain(_ASKED)) == _ALL_CLASSES


def test_a_universal_verb_registered_here_serves_every_class(eo, monkeypatch):
    _with(eo, monkeypatch, _Store(explain_domains=list(_ASKED)))
    assert asyncio.run(eo._served_class_uris_for_explain(_ASKED)) == _ALL_CLASSES


def test_a_universal_verb_registered_elsewhere_adds_nothing(eo, monkeypatch):
    _with(eo, monkeypatch, _Store(explain_domains=["FINANCE"]))
    today = asyncio.run(eo._served_class_uris(_ASKED, include_referents=True))
    assert asyncio.run(eo._served_class_uris_for_explain(_ASKED)) == today == {LOT}


def test_with_no_flagged_referent_the_explain_read_adds_nothing(eo, monkeypatch):
    _with(eo, monkeypatch, _Store(flags_thing=False))
    today = asyncio.run(eo._served_class_uris(_ASKED, include_referents=True))
    assert asyncio.run(eo._served_class_uris_for_explain(_ASKED)) == today
    assert SCHEMA_DESCRIPTION not in today


def test_a_failed_explain_read_gives_nothing_and_is_not_cached(eo, monkeypatch):
    store = _with(eo, monkeypatch, _Store(fail=True))
    assert asyncio.run(eo._served_class_uris_for_explain(_ASKED)) == frozenset()
    store.fail = False
    assert asyncio.run(eo._served_class_uris_for_explain(_ASKED)) == _ALL_CLASSES


def test_with_no_driver_the_explain_read_gives_nothing(eo, monkeypatch):
    monkeypatch.setattr(eo, "_NEO4J_DRIVER", None)
    assert asyncio.run(eo._served_class_uris_for_explain(_ASKED)) == frozenset()


def test_the_answer_question_is_unchanged_by_the_universal_verb(eo, monkeypatch):
    store = _with(eo, monkeypatch, _Store(explain_domains=[]))
    assert asyncio.run(eo._preempted_subject_is_unanswerable(SCHEMA_DESCRIPTION, _ASKED)) is True
    assert store.calls and not any(FLAG_TEST in c for c, _ in store.calls)


# ── 5. the call site: only an explain-worded question asks, and it only widens ──────────────


@pytest.fixture
def explain_reads(rig, monkeypatch):
    rig.explain_served = frozenset({FAILURE_RECORD})
    asked: list = []

    async def _for_explain(domains):
        asked.append(list(domains))
        return rig.explain_served
    monkeypatch.setattr(rig.eo, "_served_class_uris_for_explain", _for_explain)
    return asked


@pytest.mark.asyncio
async def test_an_explain_question_offers_the_class_the_universal_verb_serves(rig, explain_reads):
    await rig.run("what is a failure record?")
    assert explain_reads == [["SUSTAINMENT"]]
    assert rig.baml.offered == [FAILURE_RECORD]


@pytest.mark.asyncio
@pytest.mark.parametrize("question", [Q4, NAPOLEON], ids=["Q4", "napoleon"])
async def test_a_question_that_is_not_explain_worded_never_asks(rig, explain_reads, question):
    await rig.run(question)
    assert explain_reads == []


@pytest.mark.asyncio
async def test_a_question_that_is_not_explain_worded_is_gated_as_today(rig, explain_reads):
    resp = await rig.run(NAPOLEON)
    _assert_pool_emptied(rig, resp)


@pytest.mark.asyncio
async def test_an_empty_served_set_is_not_widened_and_still_degrades_open(rig, explain_reads):
    rig.served_for = lambda include_referents: frozenset()
    await rig.run("what is a failure record?")
    assert explain_reads == []
    assert set(rig.baml.offered) == set(Q4_POOL)


@pytest.mark.asyncio
async def test_an_explain_read_that_gives_nothing_leaves_todays_gate(rig, explain_reads):
    rig.explain_served = frozenset()
    resp = await rig.run("what is a failure record?")
    assert explain_reads == [["SUSTAINMENT"]]
    _assert_pool_emptied(rig, resp)


# ── 6. a dead-end pool keeps today's declared inputs (rev-c, #1014 at 1d1477f8) ─────────────────

#: rev-c's question: explain-worded, and no recalled class is served today.
WHAT_IS_THE_FAILURE = "what is the failure on this part"


@pytest.mark.asyncio
async def test_control_today_a_dead_end_pool_offers_the_declared_inputs(rig, explain_reads):
    """The question is explain-worded, so the universal verb is asked. It serves nothing here, and
    the declared inputs of the best verb are offered exactly as today."""
    rig.rows = Q4_ROWS
    rig.explain_served = frozenset()
    resp = await rig.run(WHAT_IS_THE_FAILURE)
    assert explain_reads == [["SUSTAINMENT"]]
    assert set(rig.baml.offered) == {SCI, COMPONENT}
    assert _removed(resp) == {u: ("removed", "input_declared_preferred") for u in Q4_POOL}


@pytest.mark.asyncio
async def test_an_explain_question_keeps_todays_declared_inputs_and_adds_the_universal_verbs(rig, explain_reads):
    """rev-c: without this, the question was offered the ten recalled classes and neither declared
    input. Today's offer comes first and is whole; the universal verb's classes follow, in recall
    order, and nothing is removed, because every recalled class is now served."""
    rig.rows = Q4_ROWS
    rig.explain_served = frozenset(Q4_POOL)
    resp = await rig.run(WHAT_IS_THE_FAILURE)
    assert set(rig.baml.offered[:2]) == {SCI, COMPONENT}
    assert rig.baml.offered[2:] == Q4_POOL
    assert not any(e.get("gate") == "productive_option" for e in resp.excluded)


@pytest.mark.asyncio
async def test_a_recalled_class_neither_serves_is_still_removed_as_today(rig, explain_reads):
    rig.rows = Q4_ROWS
    rig.explain_served = frozenset({FAILURE_RECORD})
    resp = await rig.run(WHAT_IS_THE_FAILURE)
    assert set(rig.baml.offered[:2]) == {SCI, COMPONENT}
    assert rig.baml.offered[2:] == [FAILURE_RECORD]
    assert _removed(resp) == {u: ("removed", "input_declared_preferred") for u in Q4_POOL if u != FAILURE_RECORD}


@pytest.mark.asyncio
async def test_with_no_declared_input_the_universal_verbs_classes_are_offered_alone(rig, explain_reads):
    """No verb declares an input (the Napoleon rows), so today's pool would be emptied. The classes
    the universal verb serves are offered; the rest are removed as having no verb in scope."""
    rig.explain_served = frozenset({FAILURE_RECORD})
    resp = await rig.run("what is a failure record?")
    assert rig.baml.offered == [FAILURE_RECORD]
    assert _removed(resp) == {u: ("removed", "no_verb_in_scope") for u in Q4_POOL if u != FAILURE_RECORD}
    assert "admission" not in (resp.provenance or {})


# ── 7. the universal verb puts no request shape back (#1035, merged in) ─────────────────────────

KNOWLEDGE_QUERY = MESH + "KnowledgeQuery"   # a request shape: purely retrieveKnowledge's old input
AGENT_TASK = MESH + "AgentTask"             # kept: analyzeWithCodeAgent takes it (ruled 12-31)


@pytest.mark.asyncio
async def test_the_universal_verb_does_not_put_a_request_shape_back(rig, explain_reads):
    """The universal verb serves every class in the graph, request shapes included. The request-shape
    rule holds for its set too: the shape is removed and recorded as one, and the rest is offered."""
    rig.pool = [KNOWLEDGE_QUERY, FAILURE_RECORD]
    rig.explain_served = frozenset({KNOWLEDGE_QUERY, FAILURE_RECORD})
    resp = await rig.run("what is a failure record?")
    assert rig.baml.offered == [FAILURE_RECORD]
    assert [(e["gate"], e["reason"]) for e in resp.excluded if e["uri"] == KNOWLEDGE_QUERY] == [
        ("request_shape", "input_shape_not_a_subject")]


@pytest.mark.asyncio
async def test_control_a_kept_class_the_universal_verb_serves_is_offered(rig, explain_reads):
    rig.pool = [AGENT_TASK, FAILURE_RECORD]
    rig.explain_served = frozenset({AGENT_TASK, FAILURE_RECORD})
    await rig.run("what is a failure record?")
    assert rig.baml.offered == [AGENT_TASK, FAILURE_RECORD]


@pytest.mark.asyncio
async def test_a_lookup_that_serves_request_shapes_alone_still_asks_the_universal_verb(rig, explain_reads):
    """Whether the lookup answered is read before the request shapes are taken out (#1035). A lookup
    that served only a request shape answered, so an explain-worded question asks the universal verb,
    and the class it serves is offered."""
    rig.served_for = lambda include_referents: frozenset({KNOWLEDGE_QUERY})
    rig.pool = [FAILURE_RECORD]
    rig.explain_served = frozenset({FAILURE_RECORD})
    await rig.run("what is a failure record?")
    assert explain_reads == [["SUSTAINMENT"]]
    assert rig.baml.offered == [FAILURE_RECORD]


# ── 8. today's classes come first, and a mixed pool (rev-c, #1014 at 9b6f8b39) ──────────────────
#
# The step after the gate reads the FIRST offered class. One with no verb in the asked domains sends
# the question to the instance providers before the model is asked, and their answer becomes the
# subject. A class that only the universal verb serves carries no such verb, so it must never come
# before a class served today. In this rig `_served_class_uris` answers SERVED to "can it be
# answered?", so COMPONENT is answerable and FAILURE_RECORD is not.

OTHER = S3KL + "FailureMode"   # recalled, served by nothing (PLATFORM is served today, as COMPONENT is)
LOOM_EXPLAIN = "what is the cost of the wiring loom"
LOOM_PLAIN = "how much did the wiring loom cost"


@pytest.fixture
def phone_book(rig, monkeypatch):
    """A provider that answers SafetyCriticalItem for any name, as rev-c's stub did."""
    seen: list = []

    async def _resolve_instance(identifier, **kw):
        seen.append(identifier)
        return SCI, {}
    monkeypatch.setattr(rig.eo, "_resolve_instance", _resolve_instance)
    return seen


@pytest.mark.asyncio
async def test_a_mixed_pool_offers_todays_class_first_then_the_universal_verbs(rig, explain_reads):
    """rev-c's pool: one class served today, one only the universal verb serves, one neither serves.
    Today's comes first, the added one follows, and the third is removed as having no verb."""
    rig.pool = [FAILURE_RECORD, OTHER, COMPONENT]
    rig.explain_served = frozenset({FAILURE_RECORD})
    resp = await rig.run("what is a failure record?")
    assert rig.baml.offered == [COMPONENT, FAILURE_RECORD]
    assert _removed(resp) == {OTHER: ("removed", "no_verb_in_scope")}


@pytest.fixture
def nobody(rig, monkeypatch):
    """A provider that knows no name: every lookup is a clean "nobody knows this"."""
    seen: list = []

    async def _resolve_instance(identifier, **kw):
        seen.append(identifier)
        return None, {"instance_match": "empty"}
    monkeypatch.setattr(rig.eo, "_resolve_instance", _resolve_instance)
    return seen


@pytest.mark.asyncio
@pytest.mark.parametrize("pool", [
    [FAILURE_RECORD, OTHER, COMPONENT],
    [FAILURE_RECORD, COMPONENT],
], ids=["a-class-dropped", "none-dropped"])
async def test_an_added_class_recalled_first_does_not_let_a_provider_decide(rig, explain_reads, nobody, pool):
    """rev-c's rig run: at 9b6f8b39 this question never reached the model and its subject was the
    provider's SafetyCriticalItem. Here nobody knows the loom, so the universal verb counts and its
    class is added after today's. The model is asked, as it is today. The provider is asked once, by
    the instance check, and its "no" decides nothing."""
    rig.pool = pool
    rig.explain_served = frozenset({FAILURE_RECORD})
    resp = await rig.run(LOOM_EXPLAIN, entity_refs=["wiring loom"])
    assert nobody == ["wiring loom"]
    assert explain_reads == [["SUSTAINMENT"]]
    assert rig.baml.offered == [COMPONENT, FAILURE_RECORD]
    assert resp.resolved_uri == COMPONENT


@pytest.mark.asyncio
@pytest.mark.parametrize("pool", [
    [FAILURE_RECORD, OTHER, COMPONENT],
    [FAILURE_RECORD, COMPONENT],
], ids=["a-class-dropped", "none-dropped"])
async def test_an_explain_question_that_names_a_resolved_thing_gets_todays_list(rig, explain_reads, phone_book, pool):
    """F-3's shape (architect, 2026-12-31, evening): the wording is explain-type, but the loom
    resolves, so the question names a specific instance. The universal verb is never asked, and the
    list is today's. The model still chooses the subject."""
    rig.pool = pool
    rig.explain_served = frozenset({FAILURE_RECORD})
    resp = await rig.run(LOOM_EXPLAIN, entity_refs=["wiring loom"])
    assert phone_book == ["wiring loom"]
    assert explain_reads == []
    assert rig.baml.offered == [COMPONENT]
    assert resp.resolved_uri == COMPONENT


_NOT_A_NO = [
    ("resolved", SCI, {"instance_match": "exact"}),
    ("ambiguous", None, {"instance_match": "ambiguous_in_domain"}),
    ("ambiguous-in-class", None, {"instance_match": "ambiguous_in_class"}),
    ("mixed", None, {"instance_match": "mixed"}),
    ("not-specific", None, {"instance_match": "not_specific"}),
    ("known-elsewhere-named", None, {"instance_match": "empty", "instance_resolves_out_of_domain": True}),
    ("timeout", None, {"instance_match": "timeout"}),
    ("error", None, {"instance_match": "error"}),
    ("no-registry", None, {"instance_match": "registry_unavailable"}),
    ("no-providers", None, {"instance_match": "no_providers"}),
    ("session-expired", None, {"instance_match": "session_expired"}),
    ("no-outcome", None, {}),
]

#: A name known only in a domain the caller does not hold. Engine O answers it as one nobody knows,
#: for each reason it can have, so it is a "no" here too.
_UNHELD = [
    (f"known-only-unheld-{reason.replace('_', '-')}", None,
     {"instance_match": "empty", "instance_out_of_domain_unnamed": reason})
    for reason in ("not_entitled", "no_person", "directory_unavailable")
]


@pytest.mark.asyncio
@pytest.mark.parametrize("subject,prov", [(s, p) for _, s, p in _NOT_A_NO], ids=[i for i, _, _ in _NOT_A_NO])
async def test_only_a_clean_nobody_knows_lets_the_universal_verb_count(rig, explain_reads, monkeypatch, subject, prov):
    """Anything but a clean "no" keeps today's list: a name that resolved, is ambiguous or is known in
    another domain names an instance, and a lookup that failed has not said it names none."""
    async def _resolve_instance(identifier, **kw):
        return subject, dict(prov)
    monkeypatch.setattr(rig.eo, "_resolve_instance", _resolve_instance)
    rig.pool = [FAILURE_RECORD, COMPONENT]
    rig.explain_served = frozenset({FAILURE_RECORD})
    await rig.run(LOOM_EXPLAIN, entity_refs=["wiring loom"])
    assert explain_reads == []
    assert rig.baml.offered == [COMPONENT]


@pytest.mark.asyncio
@pytest.mark.parametrize("names,resolves,asked,widened", [
    (["pump 7", "wiring loom"], {"wiring loom"}, ["pump 7", "wiring loom"], False),
    (["wiring loom", "pump 7"], {"wiring loom"}, ["wiring loom"], False),
    (["pump 7", "valve 3"], set(), ["pump 7", "valve 3"], True),
], ids=["the-second-resolves", "the-first-resolves-and-ends-the-check", "neither-resolves"])
async def test_every_name_must_be_a_no(rig, explain_reads, monkeypatch, names, resolves, asked, widened):
    seen: list = []

    async def _resolve_instance(identifier, **kw):
        seen.append(identifier)
        return (SCI, {"instance_match": "exact"}) if identifier in resolves else (None, {"instance_match": "empty"})
    monkeypatch.setattr(rig.eo, "_resolve_instance", _resolve_instance)
    rig.pool = [FAILURE_RECORD, COMPONENT]
    rig.explain_served = frozenset({FAILURE_RECORD})
    await rig.run(LOOM_EXPLAIN, entity_refs=names)
    assert seen == asked
    assert rig.baml.offered == ([COMPONENT, FAILURE_RECORD] if widened else [COMPONENT])


@pytest.mark.asyncio
async def test_a_question_that_names_nothing_asks_no_provider(rig, explain_reads, phone_book):
    """X-1's and X-3's shape with no name at all: nothing to look up, so the universal verb counts."""
    rig.pool = [FAILURE_RECORD, COMPONENT]
    rig.explain_served = frozenset({FAILURE_RECORD})
    await rig.run("what is a failure record?")
    assert phone_book == []
    assert rig.baml.offered == [COMPONENT, FAILURE_RECORD]


@pytest.mark.parametrize("subject,prov,expected", [
    (None, {"instance_match": "empty"}, True),
    (None, {"instance_match": "empty", "instance_out_of_domain_demoted": [{"n_candidates": 1}]}, True),
    *[(s, p, False) for _, s, p in _NOT_A_NO],
    *[(s, p, True) for _, s, p in _UNHELD],
    (None, None, False),
], ids=["a-clean-no", "demoted-but-resolving-nowhere", *[i for i, _, _ in _NOT_A_NO],
        *[i for i, _, _ in _UNHELD], "no-provenance"])
def test_nobody_knows_is_true_only_for_a_clean_no(subject, prov, expected):
    """A weak hit demoted from another domain that resolves nowhere is still a "no": only the shadow
    decision's keys say the name is known elsewhere."""
    assert nobody_knows(subject, prov) is expected


def test_the_known_elsewhere_keys_are_the_ones_engine_o_sets():
    src = (_REPO / "agent_fleet" / "ontology_service" / "main.py").read_text(encoding="utf-8")
    for key in KNOWN_ELSEWHERE_KEYS:
        assert f'provenance["{key}"]' in src, key
    assert KNOWN_ELSEWHERE_KEYS == ("instance_resolves_out_of_domain",)


@pytest.mark.asyncio
@pytest.mark.parametrize("prov", [p for _, _, p in _UNHELD], ids=[i for i, _, _ in _UNHELD])
async def test_a_name_known_only_in_an_unheld_domain_reads_as_one_nobody_knows(rig, explain_reads, monkeypatch, prov):
    """The offered list must not tell a name known only in a domain the caller does not hold from a
    name nobody knows: the same list, the same reads and the same provider calls, for each reason."""
    runs = []
    for answer in ({"instance_match": "empty"}, prov):
        seen: list = []

        async def _resolve_instance(identifier, _answer=answer, _seen=seen, **kw):
            _seen.append((identifier, tuple(sorted(kw))))
            return None, dict(_answer)
        monkeypatch.setattr(rig.eo, "_resolve_instance", _resolve_instance)
        explain_reads.clear()
        rig.baml.offered = None
        rig.pool = [FAILURE_RECORD, COMPONENT]
        rig.explain_served = frozenset({FAILURE_RECORD})
        await rig.run(LOOM_EXPLAIN, entity_refs=["wiring loom"])
        runs.append((list(rig.baml.offered), list(explain_reads), seen))
    assert runs[0] == runs[1]
    assert runs[0][0] == [COMPONENT, FAILURE_RECORD]


class _Outage(RuntimeError):
    """A raise that is not an HTTPException: a provider's transport failure or a defect. An
    authorizer outage is an HTTPException(503), and it is re-raised (see `_authorizer` below)."""


def _provider_down(rig, monkeypatch, *, clears_after: int | None = None):
    seen: list = []

    async def _resolve_instance(identifier, **kw):
        seen.append(identifier)
        if clears_after is None or len(seen) <= clears_after:
            raise _Outage("provider answered 503")
        return SCI, {"instance_match": "exact"}
    monkeypatch.setattr(rig.eo, "_resolve_instance", _resolve_instance)
    return seen


@pytest.mark.asyncio
@pytest.mark.parametrize("question,asked", [
    (LOOM_PLAIN, []),
    (LOOM_EXPLAIN, ["wiring loom"]),
], ids=["plain", "explain"])
async def test_a_lookup_that_raises_is_not_a_no_and_the_list_is_todays(rig, explain_reads, monkeypatch, question, asked):
    """rev-c, #1014 at f55171ac: a raise that is not an HTTPException is not a "no". The explain question asks once, the raise
    ends the check, the universal verb is not asked, and the list is the plain question's."""
    seen = _provider_down(rig, monkeypatch)
    rig.pool = [FAILURE_RECORD, COMPONENT]
    rig.explain_served = frozenset({FAILURE_RECORD})
    resp = await rig.run(question, entity_refs=["wiring loom"])
    assert seen == asked
    assert explain_reads == []
    assert rig.baml.offered == [COMPONENT]
    assert resp.resolved_uri == COMPONENT


@pytest.mark.asyncio
@pytest.mark.parametrize("question,asked", [
    (LOOM_PLAIN, ["wiring loom"]),
    (LOOM_EXPLAIN, ["wiring loom", "wiring loom"]),
], ids=["plain", "explain"])
async def test_a_lookup_that_raises_stores_nothing_and_the_fan_out_still_reports_it(rig, explain_reads, monkeypatch, question, asked):
    """When the step after the gate needs the lookup, it asks again, because nothing was stored for
    the name, and the outage reaches the caller as it does for the plain question today."""
    seen = _provider_down(rig, monkeypatch)
    rig.pool = [FAILURE_RECORD]
    rig.explain_served = frozenset({FAILURE_RECORD})
    with pytest.raises(_Outage):
        await rig.run(question, entity_refs=["wiring loom"])
    assert seen == asked
    assert explain_reads == []


def _authorizer(rig, monkeypatch, *, answers: str):
    """The lookup as the authorizer leaves it. `outage` is what Engine O's own provider raises when
    the directory answers 5xx: an HTTPException(503). `no` is the authorizer's real "no", a 200 with
    `check: false`, which withholds every row, so the lookup reads as a name nobody knows."""
    seen: list = []

    async def _resolve_instance(identifier, **kw):
        seen.append(identifier)
        if answers == "outage":
            raise HTTPException(status_code=503, detail="authorizer unavailable")
        return None, {"instance_match": "empty"}
    monkeypatch.setattr(rig.eo, "_resolve_instance", _resolve_instance)
    return seen


@pytest.mark.asyncio
@pytest.mark.parametrize("pool", [
    [FAILURE_RECORD, COMPONENT],
    [FAILURE_RECORD],
], ids=["no-fan-out", "fan-out"])
async def test_an_authorizer_outage_in_the_name_check_is_a_503(rig, explain_reads, monkeypatch, pool):
    """rev-c and saf, #1014 at 8223e80b: an authorizer outage is a 503 at every site (ruled
    2026-11-02). The name check re-raises it, whether or not the fan-out would run after the gate.
    It is asked once, and the universal verb is never asked."""
    seen = _authorizer(rig, monkeypatch, answers="outage")
    rig.pool = pool
    rig.explain_served = frozenset({FAILURE_RECORD})
    with pytest.raises(HTTPException) as caught:
        await rig.run(LOOM_EXPLAIN, entity_refs=["wiring loom"])
    assert caught.value.status_code == 503
    assert seen == ["wiring loom"]
    assert explain_reads == []


@pytest.mark.asyncio
async def test_control_the_same_authorizer_saying_no_reads_as_nobody_knows(rig, explain_reads, monkeypatch):
    """The same double with a real "no": no raise, the name reads as one nobody knows, and the list
    is the one a name nobody knows gets."""
    seen = _authorizer(rig, monkeypatch, answers="no")
    rig.pool = [FAILURE_RECORD, COMPONENT]
    rig.explain_served = frozenset({FAILURE_RECORD})
    resp = await rig.run(LOOM_EXPLAIN, entity_refs=["wiring loom"])
    assert seen == ["wiring loom"]
    assert explain_reads == [["SUSTAINMENT"]]
    assert rig.baml.offered == [COMPONENT, FAILURE_RECORD]
    assert resp.resolved_uri == COMPONENT


@pytest.mark.asyncio
async def test_control_the_plain_wording_asks_nobody_and_raises_nothing(rig, explain_reads, monkeypatch):
    """Today's plain wording, with no fan-out: the authorizer is not asked, so its outage is not met."""
    seen = _authorizer(rig, monkeypatch, answers="outage")
    rig.pool = [FAILURE_RECORD, COMPONENT]
    rig.explain_served = frozenset({FAILURE_RECORD})
    resp = await rig.run(LOOM_PLAIN, entity_refs=["wiring loom"])
    assert seen == []
    assert rig.baml.offered == [COMPONENT]
    assert resp.resolved_uri == COMPONENT


@pytest.mark.asyncio
async def test_after_a_raise_the_fan_out_answer_is_its_own(rig, explain_reads, monkeypatch):
    """The provider raises once and then answers. The fan-out's own answer is the subject, so the
    raise was not stored as a "no" or as anything else."""
    seen = _provider_down(rig, monkeypatch, clears_after=1)
    rig.pool = [FAILURE_RECORD]
    rig.explain_served = frozenset({FAILURE_RECORD})
    resp = await rig.run(LOOM_EXPLAIN, entity_refs=["wiring loom"])
    assert seen == ["wiring loom", "wiring loom"]
    assert explain_reads == []
    assert resp.resolved_uri == SCI


@pytest.mark.asyncio
async def test_control_the_plain_wording_reaches_the_model_as_today(rig, explain_reads, phone_book):
    """rev-c's first row: not explain-worded, so the universal verb is not asked and the list is
    today's. The model is asked and chooses Component."""
    rig.pool = [FAILURE_RECORD, OTHER, COMPONENT]
    rig.explain_served = frozenset({FAILURE_RECORD})
    resp = await rig.run(LOOM_PLAIN, entity_refs=["wiring loom"])
    assert explain_reads == []
    assert phone_book == []
    assert rig.baml.offered == [COMPONENT]
    assert resp.resolved_uri == COMPONENT


@pytest.mark.asyncio
async def test_control_a_verbless_class_first_lets_the_provider_decide(rig, explain_reads, phone_book):
    """The instrument can see the difference: when no class in the pool is served today and no verb
    declares an input, the provider's answer is the subject and the model is never asked. The loom
    resolves, so the universal verb does not count. The provider is asked ONCE: the fan-out after
    the gate reads the instance check's answer rather than asking about the same name again."""
    rig.pool = [FAILURE_RECORD]
    rig.explain_served = frozenset({FAILURE_RECORD})
    resp = await rig.run(LOOM_EXPLAIN, entity_refs=["wiring loom"])
    assert phone_book == ["wiring loom"]
    assert explain_reads == []
    assert rig.baml.offered is None
    assert resp.resolved_uri == SCI


@pytest.mark.asyncio
async def test_when_nothing_is_dropped_nothing_is_recorded_or_logged_as_dropped(rig, explain_reads, capsys):
    """The list is rebuilt for its order alone. That is not a removal, so the gate records none and
    its DROPPED line stays quiet."""
    rig.pool = [FAILURE_RECORD, COMPONENT]
    rig.explain_served = frozenset({FAILURE_RECORD})
    resp = await rig.run("what is a failure record?")
    assert rig.baml.offered == [COMPONENT, FAILURE_RECORD]
    assert not any(e.get("gate") == "productive_option" for e in resp.excluded)
    assert "productive-option gate DROPPED" not in capsys.readouterr().out


@pytest.mark.asyncio
@pytest.mark.parametrize("question", ["what is a failure record?", Q4], ids=["explain", "plain"])
async def test_classes_served_today_keep_recall_order(rig, explain_reads, question):
    """Only an added class moves. Two classes both served today are offered in recall order, with the
    explain wording and without it."""
    rig.pool = [PLATFORM, COMPONENT]
    rig.explain_served = frozenset({PLATFORM, COMPONENT})
    await rig.run(question)
    assert rig.baml.offered == [PLATFORM, COMPONENT]
