"""AN ANCESTOR THE CALLER MAY NOT SEE LEAVES EVERY CLASS CHAIN (saf's ruling 1, 2026-12-23).

Engine O reads a class's `subClassOf` ancestors in two places and checked neither against the
caller's `can_view`. The chain goes into the `/classify_predicate` prompt, onto the candidates that
`/resolve_instance` and `/fill_slots` reply with, and into the step that keeps the most specific of
several classes. A compartmented ancestor of a class the caller can see therefore reached the model
and the reply.

The class itself always stays in its own chain: the candidate already names it, and whether it may
be shown is decided where it is chosen. A withheld ancestor is as good as no ancestor, so the
consumer falls back to an exact match. An authorizer that cannot answer is a 503, not a withholding.

No model call, no network, no graph.
"""
from __future__ import annotations

import ast
import asyncio
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

_REPO = Path(__file__).resolve().parents[2]
for _p in (str(_REPO), str(_REPO / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from agent_fleet.ontology_service import main as eo  # noqa: E402
from agent_fleet.ontology_service.instance_resolution import InstanceCandidate  # noqa: E402
from tests.routing import test_a_compatible_verb_is_not_crowded_out_of_recall as _crowd  # noqa: E402

PART, SECRET, TOP = "http://x#Part", "http://x#Secret", "http://x#Top"
OTHER = "http://x#Other"
ANA = "ana@x"
GRAPH = {PART: [SECRET, PART, TOP], OTHER: [OTHER, SECRET, TOP], SECRET: [SECRET, TOP]}


class _Session:
    def __init__(self, graph):
        self.graph = graph

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def run(self, cypher, **params):
        if "subject_uri" in params:
            own = params["subject_uri"]
            chain = [own] + [u for u in self.graph[own] if u != own]
            return [{"uri": u, "label": u, "hops": n} for n, u in enumerate(chain)]
        return [{"uri": u, "chain": self.graph[u]} for u in params["uris"] if u in self.graph]


@pytest.fixture()
def asked(monkeypatch):
    """Agentic auth on, SECRET compartmented, everything else unassigned and releasable."""
    calls: list[tuple[str, str]] = []

    def _view(caller, uri):
        calls.append((caller, uri))
        return uri != SECRET

    monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", True)
    monkeypatch.setattr(eo, "_can_view_class", _view)
    monkeypatch.setattr(eo, "_NEO4J_DRIVER", SimpleNamespace(session=lambda: _Session(GRAPH)))
    return calls


def _outage(caller, uri):
    raise HTTPException(status_code=503, detail={"error": "authorization_unavailable"})


# -- the batched read: replies and narrowing -------------------------------------------------

@pytest.mark.parametrize("caller", [ANA, ""])
def test_a_withheld_ancestor_leaves_and_a_releasable_one_stays(asked, caller):
    chains, status = asyncio.run(eo._read_class_chains([PART, OTHER], caller=caller))
    assert (chains, status) == ({PART: [PART, TOP], OTHER: [OTHER, TOP]}, "read")
    assert sorted(asked) == [(caller, SECRET), (caller, TOP)], "each distinct ancestor is asked once"


def test_the_class_itself_stays_in_its_own_chain(asked):
    chains, _ = asyncio.run(eo._read_class_chains([SECRET], caller=ANA))
    assert chains == {SECRET: [SECRET, TOP]}


def test_the_reply_of_resolve_instance_carries_no_withheld_ancestor(asked, monkeypatch):
    async def _rows(*_a, **_k):
        return []

    async def _filter(candidates, **_k):
        return candidates

    async def _as_ana(request, **_k):
        return request.model_copy(update={"user_email": ANA}), None

    monkeypatch.setattr(eo, "_caller_session_expired", lambda: False)
    monkeypatch.setattr(eo, "_bound", _as_ana)
    monkeypatch.setattr(eo, "execute_sparql", _rows)
    monkeypatch.setattr(eo, "_resolve_sustainment_candidates",
                        lambda *_a, **_k: [{"instance_id": "p1", "class_uri": PART}])
    monkeypatch.setattr(eo, "_filter_sustainment_candidates", _filter)
    reply = asyncio.run(eo.resolve_instance(eo.ResolveInstanceRequest(identifier="p1", query="p1")))
    assert reply == {"candidates": [
        {"instance_id": "p1", "class_uri": PART, "class_chain": [PART, TOP]}]}
    assert {who for who, _ in asked} == {ANA}


def test_two_classes_joined_only_by_a_withheld_ancestor_are_not_narrowed(asked, monkeypatch):
    """PART is a subclass of SECRET. A caller who may see SECRET gets the more specific class; one
    who may not keeps both readings, as for two classes with no known relation."""
    async def _call(resolver, term, query, **_k):
        return eo._ResolverOutcome(
            provider="p", status="ok", endpoint_url="http://p", elapsed_s=0.0,
            candidates=[InstanceCandidate(instance_id="p1", class_uri=cls, label="p1", score=1.0,
                                          provider="p") for cls in (PART, SECRET)])

    monkeypatch.setattr(eo, "_discover_instance_resolvers", lambda *a, **k: eo.MeshResult.answered(
        [{"provider": "p", "endpoint_url": "http://p", "timeout_s": None, "domains": ["D"]}]))
    monkeypatch.setattr(eo, "_call_or_reuse_resolver", _call)

    def _run():
        _, prov = asyncio.run(eo._resolve_instance(
            "p1", "what is p1", ["D"], user_email=ANA, entitled_domains=["D"]))
        return prov.get("instance_class_axis")

    assert _run() is None
    assert {who for who, _ in asked} == {ANA}
    monkeypatch.setattr(eo, "_can_view_class", lambda caller, uri: True)
    assert (_run() or {}).get("kept_class") == PART, "the control: with SECRET visible it narrows"


# -- the prompt of /classify_predicate --------------------------------------------------------

@pytest.fixture()
def prompt(asked, monkeypatch):
    seen: list[dict] = []

    class _Recorder(_crowd._Enum):
        def __init__(self):
            super().__init__()
            seen.append(self.values)

    class _B:
        async def ClassifyPredicate(self, **_kw):
            return SimpleNamespace(resolved_verb_iri="mesh:top", confidence_score=0.9, reasoning="stub")

    async def _search(*_a, **_k):
        return [eo._predicate_row("q", _crowd._row(verb, cls, [], score).properties, score)
                for verb, cls, score in (("mesh:top", TOP, 0.9), ("mesh:part", PART, 0.8))]
    monkeypatch.setattr(eo, "predicate_hybrid_search", _search)
    # The listing and the second search, for a prompt that meets a withheld verb.
    monkeypatch.setattr(eo, "_predicate_registrations_sync", lambda *_a: [])
    monkeypatch.setattr(eo, "_predicate_hybrid_search_sync", lambda *_a: asyncio.run(_search()))
    monkeypatch.setattr(eo, "b", _B())
    monkeypatch.setattr(eo, "TypeBuilder", _Recorder)

    async def _same(request, **_k):
        return request, None
    monkeypatch.setattr(eo, "_bound", _same)

    async def _ask(caller=ANA):
        verbs = ["mesh:top", "mesh:part"]
        await eo.classify_predicate(eo.ClassifyPredicateRequest(
            query="q", subject_uri=PART, entitled_domains=["D"], domain="D", user_email=caller,
            compatible_verb_iris=verbs, verb_compatibility={v: "subject" for v in verbs}))
        return seen[-1]
    return _ask


@pytest.mark.parametrize("caller", [ANA, ""])
def test_the_prompt_names_no_withheld_ancestor(prompt, asked, caller):
    enum = asyncio.run(prompt(caller))
    assert {"mesh:top", "mesh:part"} <= set(enum)
    assert not [d for d in enum.values() if SECRET in d]
    assert f"via inheritance ({PART} ⊆ {TOP})" in enum["mesh:top"], "the visible ancestor still explains it"
    assert (caller, SECRET) in asked and {who for who, _ in asked} == {caller}


def test_a_verb_on_a_withheld_ancestor_is_not_offered(prompt, monkeypatch):
    monkeypatch.setattr(eo, "_can_view_class", lambda caller, uri: uri != TOP)
    enum = asyncio.run(prompt())
    assert "mesh:top" not in enum and not [d for d in enum.values() if TOP in d]
    assert f"operates on {PART}" in enum["mesh:part"], "the subject's own verb is untouched"


# -- outage and flag --------------------------------------------------------------------------

def test_an_authorizer_outage_is_a_503_and_not_a_shorter_chain(prompt, monkeypatch):
    monkeypatch.setattr(eo, "_can_view_class", _outage)
    for call in (lambda: eo._read_class_chains([PART], caller=ANA),
                 lambda: eo._attach_class_chains([{"class_uri": PART}], caller=ANA), prompt):
        with pytest.raises(HTTPException) as refused:
            asyncio.run(call())
        assert refused.value.status_code == 503


def test_with_agentic_auth_off_nothing_is_asked_and_the_chain_is_whole(prompt, asked, monkeypatch):
    monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", False)
    chains, _ = asyncio.run(eo._read_class_chains([PART], caller=ANA))
    assert chains == {PART: [PART, SECRET, TOP]}
    assert f"({PART} ⊆ {SECRET} ⊆ {TOP})" in asyncio.run(prompt())["mesh:top"]
    assert asked == []


# -- every site ------------------------------------------------------------------------------

def test_every_site_names_the_bound_caller():
    """A new site has to say who is asking, and none may say "nobody"."""
    tree = ast.parse(Path(eo.__file__).read_text(encoding="utf-8"))
    named: dict[str, list[str]] = {}
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.AsyncFunctionDef, ast.FunctionDef)):
            for call in ast.walk(fn):
                name = getattr(getattr(call, "func", None), "id", "")
                if name in ("_attach_class_chains", "_read_class_chains"):
                    named.setdefault(fn.name, []).extend(
                        ast.unparse(k.value) for k in call.keywords if k.arg == "caller")
    assert named == {
        "_resolve_instance": ["user_email"],
        "_attach_class_chains": ["caller"],
        "_known_slot": ["request.user_email"],
        "fill_slots": ["request.user_email"],
        "resolve_instance": ["request.user_email"],
    }
    readers = [fn.name for fn in ast.walk(tree) if isinstance(fn, (ast.AsyncFunctionDef, ast.FunctionDef))
               for n in ast.walk(fn) if getattr(getattr(n, "func", None), "id", "") == "_get_subject_ancestor_chain"]
    assert readers == ["classify_predicate"], "a new reader of the subject's chain must filter it too"
