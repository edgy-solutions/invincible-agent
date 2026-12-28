"""FAULT a OF THE THIRTY-RUN BINS: THE SERVED-CLASS QUERY NEVER READ THE UNIVERSAL REFERENT.

THE FAILING QUESTIONS. X-1, X-2 and X-3 asked `mesh:explain` about a class (X-1 and X-2 a schema
description): the resolver grounded the class, and the productive-option gate then
dropped it because no verb was found on it. `mesh:explain` serves EVERY class, but it says so
through a declared flag, not through a verb edge on the class: its REQUIRED slot's referent,
`mesh:Thing`, carries the Neo4j node property `universal_referent`. The verb query reads that
flag (LEG 3 of `_FIND_COMPAT_VERBS_CYPHER`); `CLASSES_WITH_A_VERB_CYPHER` did not. So the two
answers disagreed: one said "explain answers this class" and the other said "no verb serves it".

THE FIX. `CLASSES_WITH_A_VERB_CYPHER` carries a third UNION leg that reads the flag the way LEG 3
does: a flagged referent, a verb whose REQUIRED slot names it, and that verb's own edge with an
endpoint, in the asked domains. When one such verb exists, every class counts as served,
for BOTH questions (offer and answer).

WHAT THE NEW LEG DOES NOT ADMIT. A declared `mesh:ResolvableReferent` ("lot 4") is a class that
grounds and cannot be answered. The universal leg leaves those out, so the answer question
(`include_referents=False`) still abstains on one; the referent leg still offers them when it is
asked to. Without that, the flag would switch off the post-preemption check for every referent.

WHAT THIS FILE CAN AND CANNOT PROVE. The store double evaluates each leg by its TEXT (the
convention of `test_the_pool_reaches_the_universal_referent.py`): it answers a leg only when the
statement carries that leg. The join conditions are pinned by text arms and are never EXECUTED
here. Only a live Neo4j run closes the rest.

Run: uv run --frozen --extra agent-fleet pytest tests/routing/test_explain_serves_every_class.py -v
"""
from __future__ import annotations

import asyncio
import sys
from pathlib import Path
from unittest.mock import MagicMock

import pytest

_REPO = Path(__file__).resolve().parents[2]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from agent_fleet.utils.mesh_graph import (  # noqa: E402
    CLASSES_WITH_A_VERB_CYPHER,
    RESOLVABLE_REFERENT_ROOT,
)

_MOD_NAME = "engine_o_main__explain_serves_every_class_test"

FLAG_TEST = "coalesce(ref.universal_referent, false) = true"
REFERENT_EXEMPTION = "NOT (c)-[:subClassOf*1..5]->(:OntologyClass {uri: $referent_marker})"

MESH = "http://invincible-agent/mesh#"
DOCPAGE = MESH + "DocPage"                 # explain's own registered subject
SCHEMA_DESCRIPTION = MESH + "SchemaDescription"   # X-1 / X-2: carries no verb of its own
DATASET = MESH + "Dataset"         # a second verbless class (X-3 dropped nine)
LOT = "http://invincible-agent/cost#Lot"          # a declared mesh:ResolvableReferent

_ALL_CLASSES = (DOCPAGE, SCHEMA_DESCRIPTION, DATASET, LOT)
_REFERENTS = (LOT,)


def _legs(cypher: str) -> list[str]:
    return cypher.split("\nUNION\n")


def _universal_leg(cypher: str) -> str:
    hits = [leg for leg in _legs(cypher) if FLAG_TEST in leg]
    assert len(hits) == 1, (
        f"expected exactly one UNION leg reading the universal-referent flag, found {len(hits)}"
    )
    return hits[0]


# ── the store double: answers each leg only when the statement carries it ───────────────────


class _Store:
    """A store holding explain (subject DocPage, required slot -> a flagged mesh:Thing),
    two verbless classes and one declared referent.

    `flags_thing` is whether the store's `mesh:Thing` node carries `universal_referent`.
    `explain_domains` is explain's registration (`[]` = declared agnostic, the real one)."""

    def __init__(self, *, flags_thing: bool = True, explain_domains: list | None = None):
        self.flags_thing = flags_thing
        self.explain_domains = [] if explain_domains is None else explain_domains
        self.calls: list[tuple[str, dict]] = []

    def _in_domains(self, asked: list) -> bool:
        verb = self.explain_domains
        return not asked or not verb or any(d in asked for d in verb)

    def rows(self, cypher: str, params: dict) -> list[dict]:
        out: set[str] = set()
        legs = _legs(cypher)
        # LEG 1: the class carries (or inherits) a verb edge of its own: only DocPage does.
        if "MATCH (anc)-[r]->" in legs[0] and self._in_domains(params.get("domains") or []):
            out.add(DOCPAGE)
        # LEG 2: the referent leg, switched off by a null root.
        if any("m.uri = $referent_root" in leg for leg in legs) and \
                params.get("referent_root") == RESOLVABLE_REFERENT_ROOT:
            out.update(_REFERENTS)
        # LEG 3: the universal leg, only if the statement carries it.
        uni = [leg for leg in legs if FLAG_TEST in leg]
        if uni and self.flags_thing and self._in_domains(params.get("domains") or []):
            exempt = REFERENT_EXEMPTION in uni[0] and \
                params.get("referent_marker") == RESOLVABLE_REFERENT_ROOT
            out.update(c for c in _ALL_CLASSES if not (exempt and c in _REFERENTS))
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


# ── Engine O, loaded under a unique name (the convention of the LEG 3 file) ─────────────────


def _neo4j_double() -> MagicMock:
    import types
    neo = MagicMock()
    neo.exceptions = types.ModuleType("neo4j.exceptions")
    for _x in ("ServiceUnavailable", "SessionExpired", "TransientError"):
        setattr(neo.exceptions, _x, type(_x, (Exception,), {}))
    return neo


@pytest.fixture(scope="module")
def m():
    svc_dir = _REPO / "agent_fleet" / "ontology_service"
    for _p in (str(svc_dir), str(_REPO)):
        if _p not in sys.path:
            sys.path.insert(0, _p)
    for name in [
        "weaviate", "weaviate.classes", "weaviate.classes.query",
        "neo4j", "baml_client", "baml_client.types", "baml_client.type_builder",
        "llm_utils", "utils", "utils.weaviate_utils",
    ]:
        sys.modules.setdefault(name, _neo4j_double() if name == "neo4j" else MagicMock())
    sys.modules.setdefault("neo4j.exceptions", sys.modules["neo4j"].exceptions)

    import importlib.util

    cached = sys.modules.get(_MOD_NAME)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(_MOD_NAME, svc_dir / "main.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[_MOD_NAME] = mod
    try:
        spec.loader.exec_module(mod)
    except Exception:
        sys.modules.pop(_MOD_NAME, None)
        raise
    return mod


@pytest.fixture(scope="module", autouse=True)
def _put_the_loaded_module_back():
    saved = (_MOD_NAME in sys.modules, sys.modules.get(_MOD_NAME))
    yield
    if saved[0]:
        sys.modules[_MOD_NAME] = saved[1]
    else:
        sys.modules.pop(_MOD_NAME, None)


def _served(m, monkeypatch, store: _Store, domains: list, include_referents: bool) -> frozenset:
    monkeypatch.setattr(m, "_NEO4J_DRIVER", _Driver(store))
    monkeypatch.setattr(m, "_SERVED_CACHE", {})
    return asyncio.run(m._served_class_uris(domains, include_referents=include_referents))


# ── the failing questions, reproduced ──────────────────────────────────────────────────────


@pytest.mark.parametrize("subject", [SCHEMA_DESCRIPTION, DATASET], ids=["X-1_X-2", "X-3"])
def test_the_offer_question_serves_a_class_explain_can_answer(m, monkeypatch, subject):
    """X-1/X-2/X-3: the gate asked "may the resolver offer this class?" and said no."""
    served = _served(m, monkeypatch, _Store(), ["DATA_ENGINEERING"], include_referents=True)
    assert subject in served, (
        f"{subject} is not in the served set although mesh:explain, whose required slot names a "
        f"flagged universal referent, answers every class: {sorted(served)}"
    )


def test_the_answer_question_serves_it_too_and_preemption_does_not_abstain(m, monkeypatch):
    """The post-preemption check asks "can this class be answered?". explain can."""
    store = _Store()
    served = _served(m, monkeypatch, store, ["DATA_ENGINEERING"], include_referents=False)
    assert SCHEMA_DESCRIPTION in served
    monkeypatch.setattr(m, "_SERVED_CACHE", {})
    assert asyncio.run(
        m._preempted_subject_is_unanswerable(SCHEMA_DESCRIPTION, ["DATA_ENGINEERING"])
    ) is False


# ── the protections that must hold ─────────────────────────────────────────────────────────


def test_control_with_no_flagged_referent_a_verbless_class_is_not_served(m, monkeypatch):
    """The gate still drops a class no verb serves when nothing declares itself universal."""
    served = _served(m, monkeypatch, _Store(flags_thing=False), ["DATA_ENGINEERING"], True)
    assert served == frozenset({DOCPAGE, LOT})
    assert SCHEMA_DESCRIPTION not in served


def test_a_universal_verb_outside_the_asked_domains_serves_nothing(m, monkeypatch):
    """A universal verb registered in other domains does not make a class served here."""
    store = _Store(explain_domains=["DOCS"])
    served = _served(m, monkeypatch, store, ["FINANCE"], include_referents=True)
    assert SCHEMA_DESCRIPTION not in served


def test_a_declared_referent_is_still_unanswerable(m, monkeypatch):
    """"lot 4" grounds and cannot be answered. The universal leg must not change that."""
    served = _served(m, monkeypatch, _Store(), ["DATA_ENGINEERING"], include_referents=False)
    assert LOT not in served
    monkeypatch.setattr(m, "_SERVED_CACHE", {})
    assert asyncio.run(m._preempted_subject_is_unanswerable(LOT, ["DATA_ENGINEERING"])) is True


def test_a_declared_referent_is_still_offered(m, monkeypatch):
    served = _served(m, monkeypatch, _Store(), ["DATA_ENGINEERING"], include_referents=True)
    assert LOT in served


def test_the_exemption_marker_is_sent_for_both_questions(m, monkeypatch):
    store = _Store()
    _served(m, monkeypatch, store, ["D"], include_referents=True)
    _served(m, monkeypatch, store, ["D"], include_referents=False)
    assert [p.get("referent_marker") for _, p in store.calls] == [RESOLVABLE_REFERENT_ROOT] * 2


# ── the statement text: the leg reads the flag as LEG 3 does ───────────────────────────────


def _flat(text: str) -> str:
    return " ".join(text.split())


def test_the_universal_leg_joins_the_verb_on_its_required_slot():
    leg = _flat(_universal_leg(CLASSES_WITH_A_VERB_CYPHER))
    assert "MATCH (vsubj:OntologyClass)-[p:PARAMETERISED_BY]->(ref)" in leg
    assert "coalesce(p.required, false) = true" in leg
    assert "r.iri = p.verb_iri AND r._tool_urn = p._tool_urn" in leg


def test_the_universal_leg_requires_an_endpoint_and_the_asked_domains():
    leg = _flat(_universal_leg(CLASSES_WITH_A_VERB_CYPHER))
    assert "coalesce(r.endpoint_url, '') <> ''" in leg
    assert "any(d IN r.domains WHERE d IN $domains)" in leg


def test_the_universal_leg_leaves_declared_referents_out():
    assert REFERENT_EXEMPTION in _universal_leg(CLASSES_WITH_A_VERB_CYPHER)


def test_the_universal_leg_is_not_switched_by_the_referent_root():
    """Both questions get it: the leg must not depend on `$referent_root`, whose null is the
    referent leg's switch."""
    assert "$referent_root" not in _universal_leg(CLASSES_WITH_A_VERB_CYPHER)


def test_the_leg_reads_the_same_flag_as_the_verb_query():
    onto = (_REPO / "agent_fleet" / "ontology_service" / "main.py").read_text(encoding="utf-8")
    assert FLAG_TEST in onto, "LEG 3 of the verb query no longer reads this flag; re-derive both"
