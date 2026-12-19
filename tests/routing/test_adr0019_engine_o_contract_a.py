"""ADR-0019 Contract A — Engine O ``/classify_predicate`` soundness gate.

Companion to ``test_adr0019_contracts.py``. That file tests the *supervisor's*
contracts (routing decisions assuming Engine O behaves correctly). This file
tests Engine O's ``/classify_predicate`` directly: it asserts the N=1 branch
calls the LLM with the constrained two-value enum ``{verb_iri, UNKNOWN}``,
rather than short-circuiting and returning the lone verb at 0.99.

Why split this out
------------------
The N=1 shortcut bug lives inside Engine O's endpoint (currently at
``agent_fleet/ontology_service/main.py`` lines ~1803-1825), not in the
supervisor's HTTP call. Stubbing the supervisor's ``requests.post`` cannot
catch it — the stub returns whatever it's told. The only way to assert the
contract is to load Engine O's module and observe whether BAML
(``b.ClassifyPredicate``) was invoked.

Contract A (from ADR-0019 §2):

> At N=1, **still call the LLM**, constrained to a two-value enum
> ``{the_verb, UNKNOWN}``. The graph supplies the candidate *set*; the LLM
> validates *fit*.

Until the shortcut is replaced, ``test_n1_calls_baml_with_two_value_enum``
goes red. That red **is** the punch-list entry for the Engine O fix.
"""
from __future__ import annotations

import importlib.util
import sys
import types
from pathlib import Path

import pytest

from tests.conftest import stub_modules

# NOT an integration test: every dependency is stubbed and Engine O runs in-process (see
# `ontology_main` fixture below). Measured 2026-10-07 (lane/gov): at baseline it PASSED with
# no Engine O present, so `requires_engine_o` was always the wrong marker for this file — it
# only made the new responder-identity probe VOID two tests that never needed the service.


_REPO = Path(__file__).resolve().parents[2]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))


# ---------------------------------------------------------------------------
# Stubs — duplicated from test_predicate_hybrid_search.py for self-containment.
# Changes there must not silently affect this file's assertions; same logic.
# ---------------------------------------------------------------------------
def _stub_doubles() -> dict[str, object]:
    doubles: dict[str, object] = {}
    if "rdflib" not in sys.modules:
        rdflib = types.ModuleType("rdflib")

        class _NS:
            def __init__(self, *_a, **_kw):
                pass
        rdflib.Namespace = _NS
        rdflib.Graph = type("Graph", (), {})
        doubles["rdflib"] = rdflib

    # Always overwrite weaviate + weaviate.classes; other test modules
    # install MagicMocks for those that confuse the imports.
    wv = types.ModuleType("weaviate")
    doubles["weaviate"] = wv
    wvc = types.ModuleType("weaviate.classes")

    class _Q:
        class Filter:
            @staticmethod
            def any_of(parts):
                return ("any_of", parts)

            @staticmethod
            def by_property(name, length=False):
                class _P:
                    def contains_any(self, vals):
                        return ("contains_any", name, vals)

                    def equal(self, val):
                        return ("equal", name, val)
                return _P()

        class MetadataQuery:
            def __init__(self, **kw):
                self.kw = kw
    wvc.query = _Q

    class _CCfg:
        class DataType:
            TEXT = "TEXT"
            TEXT_ARRAY = "TEXT_ARRAY"
            BOOL = "BOOL"

        class Property:
            def __init__(self, *a, **kw):
                pass
    wvc.config = _CCfg
    doubles["weaviate.classes"] = wvc
    wv.classes = wvc

    if "neo4j" not in sys.modules:
        n = types.ModuleType("neo4j")
        n.GraphDatabase = type(
            "GraphDatabase", (),
            {"driver": staticmethod(lambda *a, **k: None)},
        )
        doubles["neo4j"] = n
        # `neo4j.exceptions`: main.py imports the outage classes from it (16aa5450, #54) and puts
        # them in `except` tuples, so they are REAL Exception subclasses, not MagicMock attributes.
        n.exceptions = types.ModuleType("neo4j.exceptions")
        for _x in ("ServiceUnavailable", "SessionExpired", "TransientError"):
            setattr(n.exceptions, _x, type(_x, (Exception,), {}))
        doubles["neo4j.exceptions"] = n.exceptions

    if "baml_client" not in sys.modules:
        bc = types.ModuleType("baml_client")
        bc.b = object()
        doubles["baml_client"] = bc
    if "baml_client.types" not in sys.modules:
        t = types.ModuleType("baml_client.types")

        class _R:
            pass
        t.SemanticResolution = _R
        doubles["baml_client.types"] = t
    # ALWAYS OVERWRITE baml_client.type_builder. THIS DOUBLE IS A RECORDER, NOT A SHIM: the two
    # `n1` arms read `kwargs["baml_options"]["tb"].values` to assert what enum the LLM was shown,
    # so an install that yields to whatever got there first makes those assertions a claim about
    # somebody else's object. It was guarded by `if ... not in sys.modules` and that is the
    # MEASURED cause of this file's two order-dependent reds: 2/2 green alone, 2/2 red in the
    # suite with `'TypeBuilder' object has no attribute 'values'`, because
    # `test_an_out_of_domain_hit_is_a_candidate_not_an_authority` loads engine-o's `main.py` at
    # module level and pulls in the REAL, file-backed type_builder during COLLECTION. The guard
    # loses to a legitimate import as readily as to another test's stub.
    #
    # The `rdflib` / `neo4j` / `utils*` guards above and below are left deferring on purpose:
    # nothing asserts on what they recorded, so they are absence shims and the real module is
    # strictly better than a fake of it. See `tests/conftest.py`'s header for the rule, and
    # `tests/test_the_stub_harness_puts_sys_modules_back.py` for the seal and the ratchet.
    #
    # Setting `sys.modules` alone is enough HERE only because engine-o spells it
    # `from baml_client.type_builder import TypeBuilder`; `import baml_client.type_builder` would
    # read the real parent's attribute and never see this. `stub_modules` handles both forms.
    tb_mod = types.ModuleType("baml_client.type_builder")

    # The real TypeBuilder is opaque; for this test the only thing
    # we need is for ``tb.Predicate.add_value(iri).description(text)``
    # to record every value so we can assert what enum the LLM saw.
    class _ValueBuilder:
        def __init__(self, iri, registry):
            self._iri = iri
            self._registry = registry
            registry[iri] = ""

        def description(self, text):
            self._registry[self._iri] = text
            return self

    class _PredicateEnumBuilder:
        def __init__(self, registry):
            self._registry = registry

        def add_value(self, iri):
            return _ValueBuilder(iri, self._registry)

    class _TB:
        def __init__(self):
            self.values: dict[str, str] = {}
            self.Predicate = _PredicateEnumBuilder(self.values)
    tb_mod.TypeBuilder = _TB
    doubles["baml_client.type_builder"] = tb_mod

    if "utils" not in sys.modules:
        doubles["utils"] = types.ModuleType("utils")
    if "utils.weaviate_utils" not in sys.modules:
        m = types.ModuleType("utils.weaviate_utils")
        m.create_weaviate_client = lambda *a, **k: None
        doubles["utils.weaviate_utils"] = m
    return doubles


@pytest.fixture(scope="module")
def ontology_main():
    with stub_modules(_stub_doubles()):
        spec = importlib.util.spec_from_file_location(
            "ontology_main_contract_a_test",
            str(_REPO / "agent_fleet" / "ontology_service" / "main.py"),
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        yield mod


# ---------------------------------------------------------------------------
# BAML call recorder — what the LLM was asked, if anything
# ---------------------------------------------------------------------------
class _BAMLRecorder:
    """Records calls to ``b.ClassifyPredicate``. Returns a canned response so
    the endpoint continues past the LLM step."""

    def __init__(self, response_iri: str = "UNKNOWN",
                 response_confidence: float = 0.10,
                 response_reasoning: str = "stub: declined"):
        self.calls: list[dict] = []
        self.response_iri = response_iri
        self.response_confidence = response_confidence
        self.response_reasoning = response_reasoning

    async def ClassifyPredicate(self, **kwargs):
        self.calls.append({
            "query": kwargs.get("query"),
            "subject_uri": kwargs.get("subject_uri"),
            "subject_reasoning": kwargs.get("subject_reasoning"),
            "domain": kwargs.get("domain"),
            "tb_values": (
                # The TypeBuilder stub records add_value calls; pull the
                # enum the LLM was offered out of baml_options.
                dict(kwargs["baml_options"]["tb"].values)
                if "baml_options" in kwargs else None
            ),
        })

        class _R:
            resolved_verb_iri = self.response_iri
            confidence_score = self.response_confidence
            reasoning = self.response_reasoning
        return _R()


# ---------------------------------------------------------------------------
# The contract-critical test
# ---------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_n1_calls_baml_with_two_value_enum(ontology_main, monkeypatch):
    """**Contract A teeth.** When the supervisor passes a single
    ``compatible_verb_iri`` (Neo4j said N=1), Engine O's
    ``/classify_predicate`` MUST still call BAML and MUST offer a
    constrained enum that contains both the verb AND ``UNKNOWN`` — so the
    LLM can decline if the lone verb does not fit the query.

    **History — read before editing this test.** This test was authored
    when an N=1 cardinality shortcut existed at
    ``agent_fleet/ontology_service/main.py:1803-1825``, which returned
    the lone verb at confidence 0.99 without invoking BAML. The
    original setup stubbed ``predicate_hybrid_search`` to return ``[]``
    and relied on a "synthesize-stub-from-bare-IRIs" fallback so the
    BAML call still happened — that's what made the assertion teeth
    bite the shortcut.

    The shortcut WAS removed (see the post-fix comment at
    ``main.py:2183-2198``). Separately, the synthesize-stub fallback
    was removed 2026-06-13 in service of ADR-0006 §Addendum's
    conjunctive-read invariant (no Weaviate match → unregistered →
    UNKNOWN without LLM). That second change invalidated the original
    setup: empty-Weaviate now short-circuits to UNKNOWN at
    ``main.py:2200-2230`` *before* reaching BAML, so the test was
    failing on a stale setup path rather than on a contract violation.

    The setup below makes ``predicate_hybrid_search`` RETURN the verb
    as a real Weaviate candidate — that's the production path for an
    N=1 query whose verb is registered in both stores. The assertion
    teeth are unchanged because the contract is unchanged: BAML must
    be called with ``{verb, UNKNOWN}``. The test now catches a
    re-introduction of the N=1 shortcut INDEPENDENTLY of the
    conjunctive-read tightening, restoring a safety assertion that
    was inert from 2026-06-13 until this rewrite (2026-06-13 late).
    """
    # Recorder injected as the module-level ``b`` (BAML client). Real
    # production binds ``b.ClassifyPredicate`` to the LLM; we swap it
    # out so the test observes whether the endpoint even tried.
    recorder = _BAMLRecorder(response_iri="UNKNOWN", response_confidence=0.05)
    monkeypatch.setattr(ontology_main, "b", recorder)

    # Stub predicate_hybrid_search to RETURN the verb as a Weaviate
    # candidate (production path for an N=1 query whose verb is
    # registered in both Cypher AND Weaviate — the conjunctive-read
    # invariant requires both for the verb to enter the enum). The
    # candidate dict shape matches what real predicate_hybrid_search
    # returns; see main.py:2286-2337 for the field accesses.
    async def _hybrid_returns_verb(*_args, **_kwargs):
        return [{
            "verb_iri": "mesh:queryKnowledgeGraph",
            "input_uri": "mro:WorkInstruction",
            "description": "Knowledge graph expert (test stub).",
            "verb_type": "ObjectProperty",
            "owner_persona": "AUDITOR",
        }]
    monkeypatch.setattr(ontology_main, "predicate_hybrid_search", _hybrid_returns_verb)

    request = ontology_main.ClassifyPredicateRequest(
        query="what color was Napoleon's horse?",  # off-topic by design
        subject_uri="mro:WorkInstruction",
        subject_reasoning="A WorkInstruction matches the user's query.",
        entitled_domains=[],
        domain="MAINTENANCE",
        compatible_verb_iris=["mesh:queryKnowledgeGraph"],  # N=1
    )

    response = await ontology_main.classify_predicate(request)

    # ----- Teeth (1): BAML MUST have been called. -----
    assert len(recorder.calls) >= 1, (
        "Contract A: at N=1, /classify_predicate must call BAML with a "
        "constrained two-value enum ({verb, UNKNOWN}). If this fails, "
        "either an N=1 cardinality shortcut has been re-introduced "
        "(the original bug this test was written to catch) or the "
        "setup short-circuited before BAML — read the docstring for "
        "the conjunctive-read trace before assuming the latter."
    )

    # ----- Teeth (2): the enum must contain BOTH the verb AND UNKNOWN. -----
    # The LLM must have an escape hatch; cardinality cannot be presented
    # as fit. The TypeBuilder stub records every add_value call, so we
    # can inspect exactly what the LLM was offered.
    call = recorder.calls[0]
    offered = call["tb_values"] or {}
    assert "mesh:queryKnowledgeGraph" in offered, (
        f"Contract A: the constrained enum at N=1 must include the lone "
        f"verb. Got enum members: {list(offered)}"
    )
    assert "UNKNOWN" in offered, (
        f"Contract A: the constrained enum at N=1 must include UNKNOWN as "
        f"an escape so the LLM can decline when the lone verb does not "
        f"fit. Without UNKNOWN, cardinality silently coerces to fit. "
        f"Got enum members: {list(offered)}"
    )
    assert len(offered) == 2, (
        f"Contract A: the constrained enum at N=1 must be exactly two-"
        f"valued (the verb + UNKNOWN). Got {len(offered)} members: "
        f"{list(offered)}"
    )

    # ----- Teeth (3): the off-topic LLM verdict must propagate. -----
    # When BAML returns UNKNOWN (as our recorder simulates), the endpoint
    # must return UNKNOWN — not coerce back to the lone verb.
    assert response.resolved_verb_iri == "UNKNOWN", (
        f"Contract A: when the LLM declines within the constrained enum, "
        f"/classify_predicate must propagate UNKNOWN. Got "
        f"{response.resolved_verb_iri!r}. If the endpoint is rewriting "
        f"UNKNOWN to the verb because N=1 still 'looks decisive', the "
        f"shortcut has only moved later in the function."
    )


@pytest.mark.asyncio
async def test_n1_on_topic_still_dispatches(ontology_main, monkeypatch):
    """The Contract-A fix must not over-correct. When BAML confirms the
    lone verb at N=1 (on-topic query), the endpoint dispatches it.

    Companion to ``test_n1_calls_baml_with_two_value_enum`` — that one
    asserts BAML is *called* and *can decline*; this one asserts the
    happy path (LLM confirms within the two-value enum → endpoint
    returns the confirmed verb). Both share the same conjunctive-read
    pre-condition: the verb must be present in BOTH Cypher AND
    Weaviate for execution to reach BAML at all (ADR-0006 §Addendum,
    2026-06-13). Same setup-rewrite history as the sibling test —
    see its docstring for the trace.

    Now load-bearing in both directions: it confirms the LLM was
    actually invoked AND that its verb verdict propagates. Before the
    rewrite this was vacuously green when the shortcut existed AND
    silently red after the conjunctive-read tightening removed the
    setup's reach to BAML.
    """
    recorder = _BAMLRecorder(
        response_iri="mesh:queryKnowledgeGraph",
        response_confidence=0.85,
        response_reasoning="stub: lone verb fits on-topic query",
    )
    monkeypatch.setattr(ontology_main, "b", recorder)

    async def _hybrid_returns_verb(*_args, **_kwargs):
        return [{
            "verb_iri": "mesh:queryKnowledgeGraph",
            "input_uri": "mro:WorkInstruction",
            "description": "Knowledge graph expert (test stub).",
            "verb_type": "ObjectProperty",
            "owner_persona": "AUDITOR",
        }]
    monkeypatch.setattr(ontology_main, "predicate_hybrid_search", _hybrid_returns_verb)

    request = ontology_main.ClassifyPredicateRequest(
        query="What is the work instruction for procedure 1234?",
        subject_uri="mro:WorkInstruction",
        subject_reasoning="WorkInstruction matches.",
        entitled_domains=[],
        domain="MAINTENANCE",
        compatible_verb_iris=["mesh:queryKnowledgeGraph"],
    )

    response = await ontology_main.classify_predicate(request)

    # Teeth (1): BAML was actually called (no over-correction skipping
    # the LLM on cardinality alone).
    assert len(recorder.calls) >= 1, (
        "Contract A: even on the on-topic happy path, /classify_predicate "
        "must call BAML at N=1 — the LLM validates fit, the graph just "
        "supplies the candidate set. If this fails the shortcut was "
        "re-introduced as a 'fast path for confident routes' or similar."
    )

    # Teeth (2): the confirmed verb propagates back.
    assert response.resolved_verb_iri == "mesh:queryKnowledgeGraph"


_NO_REQUEST = (
    "A question that names nothing and asks for nothing in particular — look "
    "at this, is it ok, do the usual, sort it out — is this, whatever subject "
    "was resolved for it."
)


@pytest.mark.asyncio
async def test_unknown_owns_a_question_that_asks_for_nothing(ontology_main, monkeypatch):
    """UNKNOWN's offered line owns a question that requests nothing (architect, via Chris,
    2026-12-17, fix 4 of the confusion fixes).

    Read from the enum the model is OFFERED, not from the source: the line is one sentence of
    the UNKNOWN value's description, after the quantity clause it already carried. It holds no
    "; " (the separator between a value's description elements), and no other value carries it.
    """
    recorder = _BAMLRecorder()
    monkeypatch.setattr(ontology_main, "b", recorder)

    async def _hybrid_returns_verb(*_args, **_kwargs):
        return [{
            "verb_iri": "mesh:describeAsset",
            "input_uri": "idp:Column",
            "description": "Catalog profile of a named asset (test stub).",
            "verb_type": "ObjectProperty",
            "owner_persona": "AUDITOR",
        }]
    monkeypatch.setattr(ontology_main, "predicate_hybrid_search", _hybrid_returns_verb)

    request = ontology_main.ClassifyPredicateRequest(
        query="check it for me",
        subject_uri="idp:Column",
        subject_reasoning="selected by default with low confidence",
        entitled_domains=[],
        domain="DATA",
        compatible_verb_iris=["mesh:describeAsset"],
    )
    await ontology_main.classify_predicate(request)

    offered = recorder.calls[0]["tb_values"] or {}
    unknown = offered.get("UNKNOWN", "")
    assert unknown.endswith(_NO_REQUEST), unknown
    assert unknown.count(_NO_REQUEST) == 1
    assert "QUANTITY OR JUDGEMENT THIS SYSTEM DOES NOT COMPUTE" in unknown  # the old clause stays
    assert "; " not in unknown
    # Control: the sentence belongs to UNKNOWN alone.
    assert [v for v, d in offered.items() if v != "UNKNOWN" and _NO_REQUEST in d] == []
