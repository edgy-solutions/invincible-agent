"""FAULT a OF THE THIRTY-RUN BINS: THE SERVED-CLASS QUERY NEVER READ THE UNIVERSAL REFERENT.

THE FAILING QUESTIONS. X-1, X-2 and X-3 asked `mesh:explain` about a class (X-1 and X-2 a schema
description): the resolver grounded the class, and the productive-option gate then
dropped it because no verb was found on it. `mesh:explain` answers any class, but it says so
through a declared flag, not through a verb edge on the class: its REQUIRED slot's referent,
`mesh:Thing`, carries the Neo4j node property `universal_referent`. The verb query reads that
flag (LEG 3 of `_FIND_COMPAT_VERBS_CYPHER`); `CLASSES_WITH_A_VERB_CYPHER` did not.

THE RULING (architect, 2026-12-28). A class counts as served only through a verb marked
universal-referent, and only in the domains where that verb is registered. So the third leg:
  * answers the OFFER question only (`include_referents=True`, the gate). "Can this class be
    ANSWERED?" (`include_referents=False`) keeps today's answer, and with it the post-preemption
    abstain on a verbless class such as `fin:WBSElement`;
  * counts a universal verb only where its registration NAMES an asked domain. A verb registered
    with no domains (agnostic) does not count here, or the gate would drop nothing anywhere.
    `mesh:explain` registers `domains=[]` today, so live nothing changes until its registration
    names domains. That is the reading this file pins; the arm that pins it says so.

WHAT THIS FILE CAN AND CANNOT PROVE. The store double evaluates each leg by its TEXT (the
convention of `test_the_pool_reaches_the_universal_referent.py`): it answers a leg only when the
statement carries that leg and the switch the leg reads. The join conditions are pinned by text
arms and are never EXECUTED here. Only a live Neo4j run closes the rest.

Run: uv run --frozen --extra agent-fleet pytest tests/routing/test_explain_serves_every_class.py -v
"""
from __future__ import annotations

import asyncio
import importlib.util
import sys
import types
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
from tests.conftest import stub_modules  # noqa: E402

_MOD_NAME = "engine_o_main__explain_serves_every_class_test"

FLAG_TEST = "coalesce(ref.universal_referent, false) = true"
OFFER_SWITCH = "$referent_root IS NOT NULL"
NAMED_DOMAINS = "any(d IN coalesce(r.domains, []) WHERE size($domains) = 0 OR d IN $domains)"

MESH = "http://invincible-agent/mesh#"
DOCPAGE = MESH + "DocPage"                 # explain's own registered subject
SCHEMA_DESCRIPTION = MESH + "SchemaDescription"   # X-1 / X-2: carries no verb of its own
DATASET = MESH + "Dataset"         # a second verbless class (X-3 dropped nine)
WBS = "http://invincible-agent/fin#WBSElement"    # verbless, NOT a declared referent
LOT = "http://invincible-agent/cost#Lot"          # a declared mesh:ResolvableReferent

_ALL_CLASSES = (DOCPAGE, SCHEMA_DESCRIPTION, DATASET, WBS, LOT)
_REFERENTS = (LOT,)
_ASKED = ["DATA_ENGINEERING"]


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
    """A store holding explain (subject DocPage, required slot -> a flagged mesh:Thing), three
    verbless classes and one declared referent.

    `flags_thing` is whether the store's `mesh:Thing` node carries `universal_referent`.
    `explain_domains` is explain's registration. The default names the asked domain; `[]` is the
    real registration today (declared agnostic)."""

    def __init__(self, *, flags_thing: bool = True, explain_domains: list | None = None):
        self.flags_thing = flags_thing
        self.explain_domains = list(_ASKED) if explain_domains is None else explain_domains
        self.calls: list[tuple[str, dict]] = []

    def rows(self, cypher: str, params: dict) -> list[dict]:
        out: set[str] = set()
        legs = _legs(cypher)
        asked = params.get("domains") or []
        verb = self.explain_domains
        # LEG 1: the class carries (or inherits) a verb edge of its own: only DocPage does, and
        # explain's own edge is agnostic-or-named by the first leg's rule.
        if "MATCH (anc)-[r]->" in legs[0] and (not asked or not verb or any(d in asked for d in verb)):
            out.add(DOCPAGE)
        # LEG 2: the referent leg, switched off by a null root.
        if any("m.uri = $referent_root" in leg for leg in legs) and \
                params.get("referent_root") == RESOLVABLE_REFERENT_ROOT:
            out.update(_REFERENTS)
        # LEG 3: the universal leg, as the statement spells it: its switch and its domain rule.
        uni = [leg for leg in legs if FLAG_TEST in leg]
        if uni and self.flags_thing:
            switched_on = OFFER_SWITCH not in uni[0] or params.get("referent_root") is not None
            named = NAMED_DOMAINS in " ".join(uni[0].split())
            in_scope = any(not asked or d in asked for d in verb) if named else (
                not asked or not verb or any(d in asked for d in verb))
            if switched_on and in_scope:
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


# ── Engine O, loaded under a unique name, its imports doubled unconditionally ──────────────


def _import_doubles() -> dict[str, object]:
    neo = MagicMock()
    neo.exceptions = types.ModuleType("neo4j.exceptions")
    for _x in ("ServiceUnavailable", "SessionExpired", "TransientError"):
        setattr(neo.exceptions, _x, type(_x, (Exception,), {}))
    doubles: dict[str, object] = {
        name: MagicMock() for name in (
            "weaviate", "weaviate.classes", "weaviate.classes.query",
            "baml_client", "baml_client.types", "baml_client.type_builder",
            "llm_utils", "utils", "utils.weaviate_utils",
        )
    }
    doubles["neo4j"] = neo
    doubles["neo4j.exceptions"] = neo.exceptions
    return doubles


@pytest.fixture(scope="module")
def m():
    svc_dir = _REPO / "agent_fleet" / "ontology_service"
    for _p in (str(svc_dir), str(_REPO)):
        if _p not in sys.path:
            sys.path.insert(0, _p)
    with stub_modules(_import_doubles()):
        spec = importlib.util.spec_from_file_location(_MOD_NAME, svc_dir / "main.py")
        mod = importlib.util.module_from_spec(spec)
        try:
            sys.modules[_MOD_NAME] = mod
            spec.loader.exec_module(mod)
            yield mod
        finally:
            sys.modules.pop(_MOD_NAME, None)


def _served(m, monkeypatch, store: _Store, domains: list, include_referents: bool) -> frozenset:
    monkeypatch.setattr(m, "_NEO4J_DRIVER", _Driver(store))
    monkeypatch.setattr(m, "_SERVED_CACHE", {})
    return asyncio.run(m._served_class_uris(domains, include_referents=include_referents))


def _unanswerable(m, monkeypatch, store: _Store, uri: str, domains: list) -> bool:
    monkeypatch.setattr(m, "_NEO4J_DRIVER", _Driver(store))
    monkeypatch.setattr(m, "_SERVED_CACHE", {})
    return asyncio.run(m._preempted_subject_is_unanswerable(uri, domains))


# ── the failing questions: the OFFER question admits them ──────────────────────────────────


@pytest.mark.parametrize("subject", [SCHEMA_DESCRIPTION, DATASET], ids=["X-1_X-2", "X-3"])
def test_the_offer_question_serves_a_class_explain_can_answer(m, monkeypatch, subject):
    """X-1/X-2/X-3: the gate asked "may the resolver offer this class?" and said no. With explain
    registered in the asked domain it says yes, and only the offer question was widened."""
    served = _served(m, monkeypatch, _Store(), _ASKED, include_referents=True)
    assert subject in served, (
        f"{subject} is not in the served set although mesh:explain, registered in {_ASKED} with a "
        f"required slot naming a flagged universal referent, answers any class: {sorted(served)}"
    )


# ── the ANSWER question keeps today's answer ───────────────────────────────────────────────


def test_the_answer_question_is_unchanged_by_the_universal_verb(m, monkeypatch):
    """Strict question, flagged Thing or not: the same set. Only the class's own verbs count."""
    with_flag = _served(m, monkeypatch, _Store(), _ASKED, include_referents=False)
    without = _served(m, monkeypatch, _Store(flags_thing=False), _ASKED, include_referents=False)
    assert with_flag == without == frozenset({DOCPAGE})


@pytest.mark.parametrize("subject", [WBS, SCHEMA_DESCRIPTION], ids=["WBSElement", "SchemaDescription"])
def test_a_verbless_class_nobody_declared_a_referent_still_abstains(m, monkeypatch, subject):
    """The post-preemption check: `fin:WBSElement` carries no verb, so a phone-book match onto it
    still abstains, though explain could say what a WBS element IS."""
    assert _unanswerable(m, monkeypatch, _Store(), subject, _ASKED) is True


def test_a_declared_referent_is_still_unanswerable(m, monkeypatch):
    """"lot 4" grounds and cannot be answered."""
    assert _unanswerable(m, monkeypatch, _Store(), LOT, _ASKED) is True


def test_a_class_with_its_own_verb_is_still_answerable(m, monkeypatch):
    """Control for the two arms above: the check can say no."""
    assert _unanswerable(m, monkeypatch, _Store(), DOCPAGE, _ASKED) is False


# ── the domain clause: only where the verb is registered ───────────────────────────────────


def test_a_universal_verb_registered_elsewhere_serves_nothing_here(m, monkeypatch):
    served = _served(m, monkeypatch, _Store(explain_domains=["DOCS"]), ["FINANCE"], True)
    assert SCHEMA_DESCRIPTION not in served and WBS not in served


def test_a_universal_verb_registered_here_serves_here(m, monkeypatch):
    served = _served(m, monkeypatch, _Store(explain_domains=["DOCS"]), ["DOCS", "FINANCE"], True)
    assert SCHEMA_DESCRIPTION in served


def test_an_agnostic_universal_verb_widens_nothing(m, monkeypatch):
    """THE READING THIS PR TAKES OF "only in the domains where that verb is registered": a verb
    registered with `domains=[]` names no domain, so it serves no class through this leg. This is
    explain's registration today. Under the other reading (agnostic = every domain) this arm
    flips, and the gate drops nothing in any domain."""
    served = _served(m, monkeypatch, _Store(explain_domains=[]), ["FINANCE"], True)
    assert served == frozenset({DOCPAGE, LOT})


def test_control_with_no_flagged_referent_a_verbless_class_is_not_offered(m, monkeypatch):
    served = _served(m, monkeypatch, _Store(flags_thing=False), _ASKED, True)
    assert served == frozenset({DOCPAGE, LOT})


def test_a_declared_referent_is_still_offered(m, monkeypatch):
    served = _served(m, monkeypatch, _Store(flags_thing=False), _ASKED, include_referents=True)
    assert LOT in served


# ── what the caller sends ──────────────────────────────────────────────────────────────────


def test_the_answer_question_sends_the_null_root_that_switches_the_leg_off(m, monkeypatch):
    store = _Store()
    _served(m, monkeypatch, store, ["D"], include_referents=True)
    _served(m, monkeypatch, store, ["D"], include_referents=False)
    assert [p.get("referent_root") for _, p in store.calls] == [RESOLVABLE_REFERENT_ROOT, None]
    assert all("referent_marker" not in p for _, p in store.calls)


# ── the statement text ─────────────────────────────────────────────────────────────────────


def _flat(text: str) -> str:
    return " ".join(text.split())


def test_the_universal_leg_joins_the_verb_on_its_required_slot():
    leg = _flat(_universal_leg(CLASSES_WITH_A_VERB_CYPHER))
    assert "MATCH (vsubj:OntologyClass)-[p:PARAMETERISED_BY]->(ref)" in leg
    assert "coalesce(p.required, false) = true" in leg
    assert "r.iri = p.verb_iri AND r._tool_urn = p._tool_urn" in leg


def test_the_universal_leg_requires_an_endpoint_and_a_named_domain():
    leg = _flat(_universal_leg(CLASSES_WITH_A_VERB_CYPHER))
    assert "coalesce(r.endpoint_url, '') <> ''" in leg
    assert NAMED_DOMAINS in leg
    assert "coalesce(r.domains, []) = []" not in leg, "an agnostic verb must not count here"


def test_the_universal_leg_is_switched_by_the_referent_root():
    assert OFFER_SWITCH in _universal_leg(CLASSES_WITH_A_VERB_CYPHER)


def test_the_universal_leg_serves_nothing_when_no_verb_matched():
    # count(r) with no grouping key returns one row holding 0 when nothing matched, so the
    # guard is what keeps the leg from serving every class where no universal verb is named.
    leg = _flat(_universal_leg(CLASSES_WITH_A_VERB_CYPHER))
    count, guard, serve = (
        "WITH count(r) AS universal_verbs",
        "WHERE universal_verbs > 0",
        "MATCH (c:OntologyClass) RETURN DISTINCT c.uri AS uri",
    )
    for part in (count, guard, serve):
        assert part in leg, part
    assert leg.index(count) < leg.index(guard) < leg.index(serve)


def test_the_leg_reads_the_same_flag_as_the_verb_query():
    onto = (_REPO / "agent_fleet" / "ontology_service" / "main.py").read_text(encoding="utf-8")
    assert FLAG_TEST in onto, "LEG 3 of the verb query no longer reads this flag; re-derive both"
