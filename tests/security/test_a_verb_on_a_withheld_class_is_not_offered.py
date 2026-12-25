"""A VERB THAT NAMES A CLASS THE CALLER MAY NOT SEE IS NOT OFFERED TO THAT CALLER (saf, 2026-12-24).

A verb's description, its `input_uri` and its `output_uri` name classes. Engine O offers verbs on three
routes (`/find_compatible_verbs`, `/classify_predicate`, `/search_predicates`) and checked them
on none, so a compartmented class reached the model's list and the reply through any verb that works on
it or returns it. `/resolve` reads the same search when no recalled class is served. Checking the subject's class does not help: the caller can see the subject.

A registration is offered only when both classes are viewable, and a follow-on only when its row class
is too. The cut is per registration, so a verb also registered on visible classes stays, on those. The
reply is the one the caller would get if nobody had registered the verb: the same verbs under the same
limit, with the same scores. An authorizer outage is a 503.

No model call, no network, no graph.
"""
from __future__ import annotations

import asyncio
import json
import logging
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException

_REPO = Path(__file__).resolve().parents[2]
for _p in (str(_REPO), str(_REPO / "tests")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from agent_fleet.ontology_service import main as eo  # noqa: E402
from agent_fleet.utils import follow_ons as fo  # noqa: E402
from tests.routing import test_a_compatible_verb_is_not_crowded_out_of_recall as _crowd  # noqa: E402
from tests.routing import test_find_compatible_verbs_via_mesh_graph as _route  # noqa: E402
from tests.routing import test_follow_on_offers as _follow  # noqa: E402
from tests.routing.test_find_compatible_verbs_via_mesh_graph import engine_o  # noqa: E402,F401
from tests.routing.test_the_classifier_writes_its_routing_decision import rows  # noqa: E402,F401
from tests.security.test_a_withheld_ancestor_leaves_every_chain import (  # noqa: E402,F401
    ANA,
    OTHER,
    PART,
    SECRET,
    TOP,
    _outage,
    asked,
)

OPEN, HIDDEN = "mesh:openVerb", "mesh:hiddenVerb"
RENDERS = "mesh:rendersAs"  #: a renderer: no endpoint, so not a verb, but the search returns it


def _hit(verb, cls, score=0.9, domains=(), endpoint="http://x", out=""):
    """One registration, as the store holds it. `score` is how well it matches the question."""
    o = _crowd._row(verb, cls, list(domains), score)
    o.properties.update(endpoint_url=endpoint, output_uri=out)
    o.uuid = uuid.uuid5(uuid.NAMESPACE_URL, f"{verb}|{cls}|{out}")
    return o


#: The two ways a registration names the withheld class: it works on it, or it returns it.
NAMES_IT = [pytest.param({"cls": SECRET}, id="input"), pytest.param({"cls": PART, "out": SECRET}, id="output")]


def _admits(o, f) -> bool:
    """Whether the real client's filter `f` admits `o`. Text matches word by word, as in the store."""
    if f is None:
        return True
    if hasattr(f, "filters"):
        return (all if f.operator.name == "AND" else any)(_admits(o, g) for g in f.filters)
    op, value = f.operator.name, f.value
    if f.target == "_id":
        assert op == "NOT_EQUAL"
        return str(o.uuid) != str(value)
    if f.target == "len(domains)":
        return len(o.properties["domains"]) == value
    if f.target == "domains":
        assert op == "CONTAINS_ANY"
        return bool(set(value) & set(o.properties["domains"]))
    assert op == "EQUAL", f"a filter this store does not know: {f!r}"
    return _crowd._tokens(value) <= _crowd._tokens(o.properties[f.target])


class _Store:
    """The Predicate collection: the filter, the ranking, the scores, then the limit.

    A score is relative to the best row ranked, and the first row past the limit moves it too. So a row
    that is ranked shapes what the caller gets, whether or not the reply holds it."""

    def __init__(self, box):
        self.box = box
        self.query = self
        self.collections = SimpleNamespace(exists=lambda _n: True, get=lambda _n: self)

    def hybrid(self, *, limit, filters, vector=None, **kw):
        self.box.questions.append(kw.get("query"))
        self.box.runs.append("bm25" if vector is None else "hybrid")
        if len(self.box.runs) == self.box.down_at:
            raise self.box.fault(f"http://store/{HIDDEN}")
        ranked = sorted((o for o in self.box.hits if _admits(o, filters)
                         and (vector is not None or o.properties["verb_iri"] not in self.box.wordless)),
                        key=lambda o: -o.metadata.score)
        found, past = ranked[:limit], ranked[limit:limit + 1]
        best = max((o.metadata.score for o in found), default=1)
        moved = past[0].metadata.score / 100 if past else 0
        return SimpleNamespace(objects=[
            SimpleNamespace(uuid=o.uuid, properties=dict(o.properties),
                            metadata=SimpleNamespace(score=o.metadata.score / best - moved)) for o in found])

    bm25 = hybrid


def _embeds(monkeypatch, fails=lambda n: False):
    """Embed every question, but let the n-th call fail when `fails(n)`. Returns the calls made."""
    calls = []

    def _embed(*_a, **_k):
        calls.append(1)
        if fails(len(calls)):
            raise ConnectionError("the gateway is down")
        return [0.0]

    monkeypatch.setattr(eo, "embed_query", _embed)
    monkeypatch.setattr(eo, "observe_query_embedding", lambda *_a, **_k: SimpleNamespace(
        vector=_embed(), served="m", requested="m", dimension=1))
    return calls


@pytest.fixture(params=[True, False], ids=["mesh", "incumbent"])
def via_mesh(request):
    """The switch between the two search arms. With agentic auth on it must make no difference."""
    return request.param


@pytest.fixture()
def engine(asked, monkeypatch, via_mesh):  # noqa: F811
    """Engine O over a small Predicate collection: `box.hits`."""
    # `engine_o` below leaves `weaviate` mocked until this file ends. Then no filter works, every reply
    # is empty, and two empty replies are equal. A test that needs this store must come before it.
    assert not isinstance(sys.modules.get("weaviate"), Mock), "weaviate is mocked: move this test up"
    box = SimpleNamespace(hits=[], enums=[], pick="UNKNOWN", unoffered=frozenset(),
                          runs=[], questions=[], down_at=0, fault=ConnectionError,
                          wordless=set())  #: verbs that match the question by meaning only

    class _Recorder(_crowd._Enum):
        def __init__(self):
            super().__init__()
            box.enums.append(self.values)

    class _B:
        async def ClassifyPredicate(self, **_kw):
            return SimpleNamespace(resolved_verb_iri=box.pick, confidence_score=0.9, reasoning="stub")

    async def _same(request, **_k):
        return request, None

    async def _unoffered(*_a, **_k):
        return box.unoffered

    monkeypatch.setattr(eo, "ONTOLOGY_CLASS_POOL_VIA_MESH", via_mesh)
    _embeds(monkeypatch)
    monkeypatch.setattr(eo, "b", _B())
    monkeypatch.setattr(eo, "TypeBuilder", _Recorder)
    monkeypatch.setattr(eo, "_bound", _same)
    monkeypatch.setattr(eo, "_read_unoffered", _unoffered)
    monkeypatch.setattr(eo, "_WEAVIATE_CLIENT", _Store(box))
    return box


def _classify(verbs=(OPEN, HIDDEN), *, subject=PART, caller=ANA, **over):
    kw = {"query": "q", "subject_uri": subject, "entitled_domains": ["D"], "domain": "D",
          "user_email": caller, "compatible_verb_iris": list(verbs), "request_id": "r"}
    return asyncio.run(eo.classify_predicate(eo.ClassifyPredicateRequest(**{**kw, **over})))


def _search(caller=ANA, **over):
    return asyncio.run(eo.search_predicates(eo.SearchPredicatesRequest(**{
        "query": "q", "entitled_domains": ["D"], "user_email": caller, "request_id": "r", **over})))


def _untimed(rows):  # noqa: F811
    return [{k: v for k, v in r.items() if k not in ("occurred_at", "search_ms", "total_ms")} for r in rows]


# -- /classify_predicate ----------------------------------------------------------------------

@pytest.mark.parametrize("caller", [ANA, ""])
@pytest.mark.parametrize("subject, verbs", [(PART, (OPEN, HIDDEN)), ("UNKNOWN", ())],
                         ids=["compatible", "unknown-subject"])
def test_a_verb_on_a_withheld_class_leaves_the_prompt_the_pool_and_the_audit_row(
        engine, asked, rows, caller, subject, verbs, via_mesh):  # noqa: F811
    engine.hits, engine.pick = [_hit(HIDDEN, SECRET), _hit(OPEN, PART, 0.8)], OPEN
    if via_mesh and not caller and not verbs:
        with pytest.raises(HTTPException) as refused:  # the mesh arm refuses a blank caller
            _classify(verbs, subject=subject, caller=caller)
        assert refused.value.status_code == 400
        return
    reply = _classify(verbs, subject=subject, caller=caller)
    assert set(engine.enums[-1]) == {OPEN, "UNKNOWN"}, "the control: a releasable class still offers its verb"
    assert reply.candidate_verb_iris == [OPEN] and reply.resolved_verb_iri == OPEN
    for told in (json.dumps(engine.enums[-1]), reply.model_dump_json(), json.dumps(rows)):
        assert HIDDEN not in told and SECRET not in told
    assert {who for who, _ in asked} == {caller}


def test_a_verb_also_registered_on_a_visible_class_stays_on_that_class(engine):
    """SECRET is the nearer ancestor of PART, so without the cut its registration would be chosen."""
    engine.hits, engine.pick = [_hit(OPEN, SECRET), _hit(OPEN, TOP, 0.8)], OPEN
    reply = _classify((OPEN,))
    assert reply.predicate["input_uri"] == TOP
    assert SECRET not in json.dumps(engine.enums[-1])


@pytest.mark.parametrize("names", NAMES_IT)
@pytest.mark.parametrize("subject, verbs", [(PART, (HIDDEN,)), ("UNKNOWN", ())],
                         ids=["compatible", "unknown-subject"])
def test_a_withheld_verb_reads_as_one_nobody_registered(engine, subject, verbs, names):
    engine.hits = [_hit(HIDDEN, **names)]
    withheld = _classify(verbs, subject=subject)
    engine.hits = []
    assert withheld == _classify(verbs, subject=subject)
    assert not withheld.classify_called and engine.enums == []


def test_a_withheld_verb_is_not_named_among_the_actions_not_offered(engine):
    engine.hits, engine.unoffered = [_hit(HIDDEN, SECRET), _hit(OPEN, PART)], frozenset({HIDDEN, OPEN})
    reply = _classify((), subject="UNKNOWN")
    assert reply.not_offered_verb_iris == [OPEN]
    assert HIDDEN not in reply.model_dump_json()


@pytest.mark.parametrize("names", NAMES_IT)
@pytest.mark.parametrize("domains", [(), ("ELSEWHERE",)], ids=["in-scope", "another-domain"])
@pytest.mark.parametrize("over", [
    {}, {"verb_compatibility": {OPEN: "follow_on"}, "follow_on_of": {OPEN: HIDDEN}},
], ids=["alone", "with-a-follow-on"])
@pytest.mark.parametrize("verbs", [(HIDDEN,), (HIDDEN, OPEN)])
def test_a_verb_withheld_and_not_offered_reads_as_one_nobody_registered(
        engine, verbs, over, domains, names):
    """The caller sends the IRI, so naming it back would confirm that the verb exists."""
    engine.hits = [_hit(HIDDEN, domains=domains, **names), _hit(OPEN, PART)]
    engine.unoffered = frozenset({HIDDEN})
    withheld = _classify(verbs, **over)
    enums = [set(e) for e in engine.enums]
    engine.hits, engine.unoffered, engine.enums[:] = [_hit(OPEN, PART)], frozenset(), []
    assert withheld == _classify(verbs, **over)
    assert enums == [set(e) for e in engine.enums]


def test_a_verb_not_offered_is_named_from_another_domain_too(engine):
    """As before this check: the name is only what the caller sent, and its class is visible."""
    engine.hits = [_hit(HIDDEN, PART, domains=["ELSEWHERE"]), _hit(OPEN, PART)]
    engine.unoffered = frozenset({HIDDEN})
    assert _classify().not_offered_verb_iris == [HIDDEN]


def test_a_verb_not_offered_is_still_named_when_one_of_its_registrations_is_visible(engine):
    engine.hits, engine.unoffered = [_hit(HIDDEN, SECRET), _hit(HIDDEN, PART)], frozenset({HIDDEN})
    assert _classify((HIDDEN,)).not_offered_verb_iris == [HIDDEN]


def test_a_withheld_follow_on_of_a_verb_not_offered_is_not_named(engine):
    engine.hits, engine.unoffered = [_hit(OPEN, PART), _hit(HIDDEN, SECRET)], frozenset({OPEN})
    follows = {"verb_compatibility": {HIDDEN: "follow_on"}, "follow_on_of": {HIDDEN: OPEN}}
    withheld = _classify(**follows)
    engine.hits = [_hit(OPEN, PART)]
    assert withheld == _classify(**follows) and withheld.not_offered_verb_iris == [OPEN]


@pytest.mark.parametrize("unoffered, down_at", [(set(), 1), (set(), 2), ({HIDDEN}, 1)],
                         ids=["the-listing", "the-search", "the-listing-of-the-actions-not-offered"])
def test_a_store_that_fails_later_is_a_503_that_names_no_verb(engine, rows, caplog, unoffered, down_at):  # noqa: F811
    engine.hits, engine.unoffered = [_hit(HIDDEN, SECRET), _hit(OPEN, PART)], frozenset(unoffered)
    engine.down_at = down_at
    with pytest.raises(HTTPException) as refused:
        _classify()
    assert refused.value.status_code == 503 and HIDDEN not in refused.value.detail
    assert [r["fallback_reason"] for r in rows] == ["search_error"]
    assert HIDDEN not in caplog.text and engine.enums == []


@pytest.mark.parametrize("unoffered", [frozenset(), frozenset({HIDDEN})], ids=["offered", "not-offered"])
@pytest.mark.parametrize("domains", [(), ("ELSEWHERE",)], ids=["in-scope", "another-domain"])
@pytest.mark.parametrize("names", NAMES_IT)
@pytest.mark.parametrize("subject, verbs", [
    (PART, (OPEN, "mesh:third")), (PART, (HIDDEN, OPEN, "mesh:third")), ("UNKNOWN", ()),
], ids=["parent-not-sent", "parent-sent", "unknown-subject"])
def test_a_follow_on_does_not_tell_whether_its_parent_is_withheld_or_was_never_registered(
        engine, rows, subject, verbs, names, domains, unoffered):  # noqa: F811
    """The caller sends the parent's IRI. If the follow-on left with a withheld parent and stayed with
    one nobody registered, a guessed IRI would be confirmed. Only the parent differs between the two."""
    follows = {"subject": subject, "verb_compatibility": {OPEN: "follow_on"}, "follow_on_of": {OPEN: HIDDEN}}
    others = [_hit(OPEN, OTHER), _hit("mesh:third", PART, 0.7)]
    engine.hits, engine.unoffered = [_hit(HIDDEN, domains=domains, **names), *others], unoffered
    withheld, drawer = _classify(verbs, **follows), _untimed(rows)
    rows.clear()
    engine.hits, engine.unoffered = others, frozenset()
    assert withheld == _classify(verbs, **follows) and drawer == _untimed(rows)
    assert HIDDEN not in withheld.model_dump_json()
    assert [set(e) for e in engine.enums] == [{"mesh:third", "UNKNOWN"}] * 2


@pytest.mark.parametrize("hidden_too", [False, True], ids=["visible", "one-of-two-registrations-visible"])
@pytest.mark.parametrize("domains", [(), ("ELSEWHERE",)], ids=["in-scope", "another-domain"])
def test_a_follow_on_is_offered_with_a_parent_the_caller_may_see(engine, domains, hidden_too):
    engine.hits = [_hit(HIDDEN, PART, domains=domains), _hit(OPEN, OTHER),
                   *([_hit(HIDDEN, SECRET)] if hidden_too else [])]
    _classify(verb_compatibility={OPEN: "follow_on"}, follow_on_of={OPEN: HIDDEN})
    assert OPEN in engine.enums[-1]


def test_only_a_follow_on_needs_its_parent(engine):
    """`follow_on_of` may name a parent for a verb that is compatible in its own right."""
    engine.hits = [_hit(OPEN, PART)]
    _classify(verb_compatibility={OPEN: "subject"}, follow_on_of={OPEN: HIDDEN})
    assert OPEN in engine.enums[-1]


def test_a_parent_deep_in_the_listing_is_found(engine):
    follows = {f"mesh:v{i:02}": "follow_on" for i in range(21)}
    engine.hits = [*(_hit(v, OTHER, 0.9) for v in follows), _hit(HIDDEN, PART, 0.1)]
    _classify([*follows, HIDDEN], verb_compatibility=follows, follow_on_of=dict.fromkeys(follows, HIDDEN))
    assert "mesh:v00" in engine.enums[-1]


def test_with_agentic_auth_off_a_follow_on_does_not_need_its_parent(engine, monkeypatch):
    monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", False)
    engine.hits = [_hit(OPEN, OTHER)]
    _classify(verb_compatibility={OPEN: "follow_on"}, follow_on_of={OPEN: HIDDEN})
    assert OPEN in engine.enums[-1] and len(engine.runs) == 1


def test_a_follow_on_still_leaves_with_a_visible_parent_that_is_not_offered(engine):
    engine.hits, engine.unoffered = [_hit(HIDDEN, PART), _hit(OPEN, OTHER)], frozenset({HIDDEN})
    reply = _classify(verb_compatibility={OPEN: "follow_on"}, follow_on_of={OPEN: HIDDEN})
    assert reply.not_offered_verb_iris == sorted([HIDDEN, OPEN]) and engine.enums == []


def test_an_input_class_that_is_also_an_ancestor_is_asked_once(engine, asked):  # noqa: F811
    engine.hits = [_hit(OPEN, TOP), _hit("mesh:part", PART), _hit(HIDDEN, SECRET)]
    _classify((OPEN, "mesh:part", HIDDEN))
    assert sorted(asked) == sorted({(ANA, PART), (ANA, SECRET), (ANA, TOP)})


@pytest.mark.parametrize("silent_on", [{PART}, {SECRET}], ids=["input-class", "ancestor"])
def test_an_outage_is_a_503_with_its_audit_row(engine, rows, monkeypatch, silent_on):  # noqa: F811
    engine.hits = [_hit(OPEN, PART)]
    monkeypatch.setattr(eo, "_can_view_class",
                        lambda who, uri: _outage(who, uri) if uri in silent_on else True)
    with pytest.raises(HTTPException) as refused:
        _classify((OPEN,))
    assert refused.value.status_code == 503
    assert refused.value.detail == eo._AUTHORIZER_UNAVAILABLE
    assert [r["fallback_reason"] for r in rows] == ["authorizer_unavailable"]
    assert engine.enums == [], "no prompt was built"


def test_with_agentic_auth_off_nothing_is_asked_and_every_verb_is_offered(
        engine, asked, monkeypatch):  # noqa: F811
    monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", False)
    engine.hits = [_hit(HIDDEN, SECRET), _hit(OPEN, PART)]
    _classify()
    assert {HIDDEN, OPEN} <= set(engine.enums[-1])
    assert [c.verb_iri for c in _search().candidates] == [HIDDEN, OPEN]
    engine.unoffered = frozenset({HIDDEN})
    assert _classify().not_offered_verb_iris == [HIDDEN]
    assert asked == [] and len(engine.runs) == 3, "one search a call, no listing"


# -- /search_predicates -----------------------------------------------------------------------

@pytest.mark.parametrize("caller", [ANA, ""])
def test_the_search_names_no_verb_on_a_withheld_class(engine, asked, rows, caller, via_mesh):  # noqa: F811
    engine.hits = [_hit(HIDDEN, SECRET), _hit(OPEN, PART, 0.8)]
    if via_mesh and not caller:
        with pytest.raises(HTTPException) as refused:
            _search(caller)
        assert refused.value.status_code == 400 and engine.runs == []
        return
    reply = _search(caller)
    assert [(c.verb_iri, c.subject_uri) for c in reply.candidates] == [(OPEN, PART)]
    assert HIDDEN not in json.dumps(rows) and rows[-1]["picked_verb"] == OPEN
    assert {who for who, _ in asked} == {caller}


def test_a_search_that_finds_only_withheld_verbs_reads_as_no_match(engine):
    engine.hits = [_hit(HIDDEN, SECRET)]
    withheld = _search()
    engine.hits = []
    assert withheld == _search() and not withheld.found


NEAR = SECRET + "-list"  #: visible, and its IRI holds every word of the withheld one's


@pytest.mark.parametrize("names", NAMES_IT)
@pytest.mark.parametrize("limit", [1, 2, 3, 10])
@pytest.mark.parametrize("route", [_search, lambda **k: _classify((), subject="UNKNOWN")],
                         ids=["search", "classify"])
def test_the_reply_is_the_one_without_the_withheld_verbs(engine, rows, route, limit, names):  # noqa: F811
    """Places under the limit, order and scores included, wherever the withheld verbs rank: first, in
    the middle, and past the limit, where the reply would not hold them and they still move its scores."""
    seen = [_hit(OPEN, PART, 0.8), _hit("mesh:near", NEAR, 0.7), _hit("mesh:top", TOP, 0.5),
            _hit("mesh:other", OTHER, 0.4)]
    withheld = [_hit(v, score=n, **names) for v, n in ((HIDDEN, 0.9), (OPEN, 0.85), ("mesh:hiddenToo", 0.6))]
    engine.hits = withheld + seen
    told = route(limit=limit)
    drawer = _untimed(rows)
    rows.clear()
    engine.hits = seen
    assert told == route(limit=limit)
    assert drawer == _untimed(rows)


def test_the_listing_and_the_search_have_the_callers_scope(engine):
    """The routes upper-case the caller's domains, for both."""
    engine.hits = [_hit(HIDDEN, SECRET, domains=["D"]), _hit(OPEN, PART, 0.8, domains=["D"]),
                   _hit("mesh:far", PART, 0.7, domains=["ELSEWHERE"])]
    assert [c.verb_iri for c in _search(entitled_domains=["d"]).candidates] == [OPEN]
    assert _classify((), subject="UNKNOWN", entitled_domains=["d"]).candidate_verb_iris == [OPEN]


def test_the_search_is_among_the_compatible_verbs(engine):
    """Better matches that are not compatible must not crowd out the one that is."""
    engine.hits = [_hit(HIDDEN, SECRET, 0.9), _hit(OPEN, PART, 0.1),
                   *(_hit(f"mesh:rival{i}", PART, 0.5) for i in range(30))]
    assert _classify().candidate_verb_iris == [OPEN]


def test_a_withheld_verb_that_the_word_match_lets_in_shifts_no_score(engine, rows):  # noqa: F811
    """The store matches a verb's IRI word by word, so a search among the compatible verbs also meets
    one whose IRI holds their words. Nobody asked for it, but it would still set the top score."""
    engine.hits = [_hit(OPEN + "-more", SECRET, 0.9), _hit(OPEN, PART, 0.6), _hit("mesh:near", PART, 0.3)]
    told, drawer = _classify((OPEN, "mesh:near")), _untimed(rows)
    rows.clear()
    del engine.hits[0]
    assert told == _classify((OPEN, "mesh:near")) and drawer == _untimed(rows)


@pytest.mark.parametrize("fails", [False, True], ids=["embedded", "bm25"])
def test_the_listing_and_the_search_rank_by_one_embedding(engine, monkeypatch, fails):
    """A gateway that fails between the two would list only the rows that match by word."""
    calls = _embeds(monkeypatch, lambda n: fails or n > 1)
    engine.hits = [_hit(HIDDEN, SECRET), _hit(OPEN, PART, 0.8)]
    assert [c.verb_iri for c in _search().candidates] == [OPEN]
    assert engine.runs == ["bm25" if fails else "hybrid"] * 2 and len(calls) == 1


@pytest.mark.parametrize("names", NAMES_IT)
@pytest.mark.parametrize("route", [_search, lambda **k: _classify((), subject="UNKNOWN")],
                         ids=["search", "classify"])
@pytest.mark.parametrize("fails", [lambda n: n == 1, lambda n: n > 1, lambda n: True],
                         ids=["fails-once", "works-once", "is-down"])
def test_a_withheld_verb_shifts_nothing_while_the_embedding_fails(engine, rows, monkeypatch, fails, route, names):  # noqa: F811
    """The listing may match by word and miss the row; a search embedded again would rank it."""
    seen = [_hit(OPEN, PART, 0.8), _hit("mesh:two", OTHER, 0.6)]
    engine.wordless = {HIDDEN}

    def _told(hits):
        _embeds(monkeypatch, fails)
        engine.hits, engine.enums[:] = hits, []
        rows.clear()
        got = route(limit=2) if route is _search else route()
        return got, _untimed(rows), [list(e) for e in engine.enums]

    withheld = _told([_hit(HIDDEN, score=0.95, **names), *seen])
    assert withheld == _told(seen)
    assert OPEN in json.dumps(withheld[1])


@pytest.mark.parametrize("names", NAMES_IT)
@pytest.mark.parametrize("subject, verbs", [("UNKNOWN", ()), (PART, (OPEN, HIDDEN))],
                         ids=["unknown-subject", "compatible"])
def test_the_picked_action_is_whole_and_the_same_whether_or_not_one_was_withheld(engine, subject, verbs, names):
    engine.hits, engine.pick = [_hit(HIDDEN, score=0.95, **names), _hit(OPEN, PART, 0.8)], OPEN
    withheld = _classify(verbs, subject=subject)
    del engine.hits[0]
    assert withheld == _classify(verbs, subject=subject)
    assert withheld.predicate["verb_iri"] == OPEN and "id" not in withheld.predicate


def test_the_listing_is_among_the_compatible_verbs(engine, rows):  # noqa: F811
    """A listing of every verb in scope fills up and misses a withheld one that the search ranks."""
    crowd = [_hit(f"mesh:v{i:04}", PART, 0.9) for i in range(1100)]
    engine.hits = [_hit(HIDDEN, SECRET, 0.5), _hit(OPEN, PART, 0.4), *crowd]
    told, drawer = _classify(), _untimed(rows)
    rows.clear()
    del engine.hits[0]
    assert told == _classify() and drawer == _untimed(rows)


def test_a_withheld_verb_deep_in_the_listing_takes_no_place(engine):
    """Below its limit the listing holds every row in scope, so rank does not matter in it."""
    seen = [_hit(f"mesh:v{i:02}", PART, 0.8 - i / 100) for i in range(21)]
    engine.hits = [_hit(HIDDEN, SECRET, 0.9), _hit("mesh:hiddenToo", SECRET, 0.605), *seen]
    told = _search(limit=21)
    engine.hits = seen
    assert told == _search(limit=21) and len(told.candidates) == 21


def test_an_action_not_offered_stays_out_when_the_embedding_fails_once(engine, monkeypatch):
    """The listing then matches by word only and misses it; the search, embedded again, returns it."""
    listing = eo._predicate_registrations_sync
    monkeypatch.setattr(eo, "_predicate_registrations_sync",
                        lambda *a, **k: [r for r in listing(*a, **k) if r["verb_iri"] != HIDDEN])
    engine.hits, engine.unoffered = [_hit(HIDDEN, PART), _hit(OPEN, PART, 0.8)], frozenset({HIDDEN})
    assert _classify().candidate_verb_iris == [OPEN]
    assert set(engine.enums[-1]) == {OPEN, "UNKNOWN"}


def test_a_verb_whose_two_classes_are_visible_is_offered_with_both(engine, asked):  # noqa: F811
    engine.hits = [_hit(OPEN, PART, out=OTHER)]
    assert [(c.verb_iri, c.subject_uri, c.output_uri) for c in _search().candidates] == [(OPEN, PART, OTHER)]
    assert sorted(asked) == sorted([(ANA, PART), (ANA, OTHER)])


@pytest.mark.parametrize("beside", [[], [_hit(HIDDEN, SECRET, 0.95)]], ids=["alone", "beside-a-withheld-verb"])
@pytest.mark.parametrize("names", NAMES_IT)
@pytest.mark.parametrize("limit", [1, 2, 10])
@pytest.mark.parametrize("route", [_search, lambda **k: _classify((), subject="UNKNOWN"), lambda **k: _classify(
    (OPEN, "mesh:two", RENDERS))], ids=["search", "classify", "classify-compatible"])
def test_a_renderer_on_a_withheld_class_takes_no_place_and_shifts_no_score(
        engine, rows, route, limit, names, beside):  # noqa: F811
    seen = [_hit(OPEN, PART, 0.8), _hit("mesh:two", PART, 0.6)]
    engine.hits = [_hit(RENDERS, score=0.9, endpoint="", **names), *beside, *seen]
    told, drawer = route(limit=limit), _untimed(rows)
    rows.clear()
    engine.hits = seen
    assert told == route(limit=limit) and drawer == _untimed(rows)
    assert engine.enums or told.candidates


@pytest.mark.parametrize("beside", [[], [_hit(HIDDEN, SECRET, 2.0)]], ids=["alone", "beside-a-withheld-verb"])
def test_a_renderer_on_a_visible_class_keeps_its_place_and_is_not_a_verb(engine, beside):
    """As before. The floors that read these scores were measured with renderers among the rows."""
    engine.hits = [_hit(RENDERS, PART, 1.0, endpoint="", out=OTHER), _hit(OPEN, PART, 0.8), *beside]
    assert [(c.verb_iri, c.score) for c in _search(limit=2).candidates] == [(OPEN, 0.8)]
    assert not _search(limit=1).found


@pytest.mark.parametrize("route", [_search, lambda **k: _classify((), subject="UNKNOWN"), lambda **k: _classify(
    (OPEN,))], ids=["search", "classify", "classify-compatible"])
@pytest.mark.parametrize("beside", [[], [_hit(HIDDEN, SECRET)]], ids=["nothing-withheld", "one-withheld"])
def test_every_search_is_one_listing_and_one_search(engine, asked, route, beside):  # noqa: F811
    engine.hits = [_hit(OPEN, PART), _hit("mesh:far", OTHER, domains=["ELSEWHERE"]), *beside]
    route()
    assert len(engine.runs) == 2 and set(engine.questions) == {"q"}
    assert (ANA, OTHER) not in asked, "a class outside the caller's domains is not asked about"


OPEN_ROUTES = pytest.mark.parametrize(
    "route", [_search, lambda **k: _classify((), subject="UNKNOWN")], ids=["search", "classify"])


@pytest.fixture()
def by_mesh(monkeypatch):
    """The callers whom the mesh arm served."""
    served, arm = [], eo._predicate_pool_via_mesh_sync
    monkeypatch.setattr(eo, "_predicate_pool_via_mesh_sync", lambda *a: served.append(a[3]) or arm(*a))
    return served


@OPEN_ROUTES
@pytest.mark.parametrize("beside", [[], [_hit(HIDDEN, SECRET)]], ids=["nothing-withheld", "one-withheld"])
def test_with_agentic_auth_on_one_arm_serves_every_search(engine, by_mesh, route, beside):
    """The arm is never chosen by what was withheld (saf, 2026-12-25). Where the arms differ, that
    choice would show in the reply."""
    engine.hits = [_hit(OPEN, PART, 0.8), *beside]
    route()
    assert engine.runs == ["hybrid", "hybrid"] and by_mesh == []


@OPEN_ROUTES
def test_with_agentic_auth_off_the_switch_still_chooses_the_arm(engine, by_mesh, monkeypatch, via_mesh, route):
    monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", False)
    engine.hits = [_hit(OPEN, PART)]
    route()
    assert engine.runs == ["hybrid"] and by_mesh == [ANA] * via_mesh


@OPEN_ROUTES
@pytest.mark.parametrize("names", NAMES_IT)
@pytest.mark.parametrize("fault", [ConnectionError, TimeoutError, ValueError])
def test_a_search_that_fails_after_the_listing_is_the_same_503(engine, rows, caplog, route, names, fault):  # noqa: F811
    """The status, the reason in its text, the audit row and the error lines."""
    def _told(hits):
        engine.hits, engine.fault, engine.runs[:] = hits, fault, []
        engine.down_at = 2
        rows.clear()
        caplog.clear()
        with pytest.raises(HTTPException) as refused:
            route()
        return (refused.value.status_code, refused.value.detail, _untimed(rows),
                [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR])

    withheld = _told([_hit(HIDDEN, score=0.95, **names), _hit(OPEN, PART, 0.8)])
    assert withheld == _told([_hit(OPEN, PART, 0.8)])
    assert withheld[0] == 503 and withheld[3]


@pytest.mark.parametrize("agentic_auth", [False, True])
def test_a_search_among_compatible_verbs_is_never_the_mesh_arms(engine, by_mesh, monkeypatch, agentic_auth):
    """That arm takes no list of verbs, so it would answer with ones that were not asked for."""
    monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", agentic_auth)
    engine.hits = [_hit("mesh:rival", PART, 0.9), _hit(OPEN, PART, 0.1)]
    assert _classify((OPEN,)).candidate_verb_iris == [OPEN]
    assert by_mesh == []


def test_a_registration_the_listing_missed_is_still_cut(engine, monkeypatch, caplog):
    engine.hits = [_hit(HIDDEN, SECRET), _hit(OPEN, PART, 0.8)]
    monkeypatch.setattr(eo, "_predicate_registrations_sync", lambda *_a: [])
    with caplog.at_level(logging.INFO):
        assert [c.verb_iri for c in _search().candidates] == [OPEN]
    assert "search_predicates: 1 registration(s) not offered, class withheld" in caplog.text
    assert HIDDEN not in caplog.text and SECRET not in caplog.text


def test_a_search_during_an_outage_is_a_503(engine, monkeypatch):
    engine.hits = [_hit(OPEN, PART)]
    monkeypatch.setattr(eo, "_can_view_class", _outage)
    with pytest.raises(HTTPException) as refused:
        _search()
    assert refused.value.status_code == 503


@pytest.mark.parametrize("blank", ["", None])
@pytest.mark.parametrize("route", [_search, lambda: _classify((), subject="UNKNOWN")], ids=["search", "classify"])
def test_a_registration_that_names_no_input_class_is_not_offered(engine, rows, route, blank):  # noqa: F811
    """It cannot be checked (saf, 2026-12-25). It leaves as a withheld one does: no place, no score."""
    engine.hits = [_hit(HIDDEN, blank), _hit(OPEN, PART, 0.8)]
    told, drawer = route(), _untimed(rows)
    rows.clear()
    del engine.hits[0]
    assert told == route() and drawer == _untimed(rows)
    engine.hits = [_hit(HIDDEN, blank)]
    assert not _search().found


@pytest.mark.parametrize("blank", ["", None])
def test_a_registration_that_names_no_output_class_stays(engine, asked, blank):  # noqa: F811
    engine.hits = [_hit(OPEN, PART, out=blank)]
    assert [c.verb_iri for c in _search().candidates] == [OPEN]
    assert asked == [(ANA, PART)]


def test_with_the_flag_off_a_registration_with_no_input_class_stays(engine, monkeypatch):
    monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", False)
    engine.hits = [_hit(OPEN, "")]
    assert [c.verb_iri for c in _search().candidates] == [OPEN] and len(engine.runs) == 1


@pytest.mark.parametrize("beyond, told_of", [(5, {OPEN}), (1100, set())], ids=["short", "empty"])
@pytest.mark.parametrize("route", [_search, lambda **k: _classify((), subject="UNKNOWN", **k), lambda **k: _classify(
    (OPEN, HIDDEN), **k)], ids=["search", "classify", "classify-compatible"])
def test_past_the_listings_limit_the_reply_may_be_short_and_holds_nothing_withheld(
        engine, rows, caplog, route, beyond, told_of):  # noqa: F811
    """More withheld registrations than the listing holds, all ranked first. The search cannot
    leave out the ones past the limit, so they take places and the last check cuts them. The caller
    gets fewer verbs than the store holds for them, or none. The log says so, by count."""
    limit = eo._COMPAT_RECALL_CEILING
    engine.hits = [*(_hit(HIDDEN, f"mesh:c{i}", 0.9, out=SECRET) for i in range(limit + beyond)),
                   *(_hit(OPEN, f"mesh:d{i}", 0.5) for i in range(10))]
    with caplog.at_level(logging.WARNING):
        told = route(limit=10)
    everything = repr(told) + repr(rows) + repr(engine.enums)
    assert SECRET not in everything
    assert set(getattr(told, "candidate_verb_iris", None)
               or [c.verb_iri for c in getattr(told, "candidates", [])]) == told_of
    assert len(engine.runs) == 2
    assert [r.getMessage() for r in caplog.records if "listing" in r.getMessage()] == [
        f"[ontology-service] the Predicate listing is full: {limit} row(s) at a limit of {limit}"]
    if told_of:
        assert HIDDEN not in everything
    else:  # an empty reply repeats the verbs the request named, whatever the store holds
        engine.hits = []
        assert told == route(limit=10)


def test_the_log_counts_what_was_withheld_and_names_nothing(engine, caplog):
    engine.hits = [_hit(HIDDEN, SECRET), _hit(OPEN, PART)]
    with caplog.at_level(logging.INFO):
        _search()
    assert "search_predicates: 1 registration(s) left out of the search, class withheld" in caplog.text
    assert HIDDEN not in caplog.text and SECRET not in caplog.text


# -- /resolve, when it grounds on the class that the question's top verb takes ----------------------

DEAD_END = "http://x#NothingTakesThis"


@pytest.fixture()
def resolve(engine, monkeypatch):
    """`/resolve` with one recalled class that no verb takes, so it reads the verb search."""
    async def _docs(_request):
        return None

    async def _pool(**_k):
        return [{"uri": DEAD_END, "label": "l", "description": "d", "score": None}], "hybrid"

    async def _served(_domains, include_referents=False):
        return engine.served

    class _Types:
        def __init__(self):
            offered = engine.prompt = {}

            def add_value(uri):
                return SimpleNamespace(description=lambda text: offered.__setitem__(uri, text))
            self.OntologyClass = SimpleNamespace(add_value=add_value)

    class _B:
        async def ClassifyDomainIntent(self, **_kw):
            return SimpleNamespace(resolved_uri=next(iter(engine.prompt)), confidence_score=0.9,
                                   reasoning="", instance_identifier=None)

    engine.served, engine.prompt = frozenset({PART, OTHER, SECRET}), {}
    for name, value in (("_resolve_docs_subject", _docs), ("class_pool_with_mode", _pool),
                        ("_served_class_uris", _served), ("_NEO4J_DRIVER", None),
                        ("TypeBuilder", _Types), ("b", _B())):
        monkeypatch.setattr(eo, name, value)

    def _run(hits):
        """The reply and the prompt, over a store that holds `hits`."""
        engine.hits, engine.prompt = hits, {}
        reply = asyncio.run(eo.resolve(eo.ResolveRequest(
            query="q", domain="D", domains=["D"], user_email=ANA)))
        return reply, dict(engine.prompt)
    return _run


@pytest.mark.parametrize("served", [True, False], ids=["served", "not-served"])
@pytest.mark.parametrize("unoffered", [frozenset(), frozenset({HIDDEN})], ids=["offered", "not-offered"])
@pytest.mark.parametrize("endpoint", ["http://x", ""], ids=["verb", "renderer"])
@pytest.mark.parametrize("names", NAMES_IT)
@pytest.mark.parametrize("others", [[(OPEN, PART, 0.8), ("mesh:two", OTHER, 0.6)], [(OPEN, PART, 0.8)], []],
                         ids=["two-others", "one-other", "alone"])
@pytest.mark.parametrize("score", [0.95, 0.7], ids=["on-top", "below"])
def test_the_grounding_is_the_one_without_the_withheld_verb(
        engine, resolve, names, endpoint, others, score, unoffered, served):
    engine.unoffered = unoffered
    if not served:
        engine.served -= {SECRET}
    others = [_hit(*o) for o in others]
    told, prompt = resolve([_hit(HIDDEN, score=score, endpoint=endpoint, **names), *others])
    assert (told, prompt) == resolve(others)
    assert told.resolved_uri == (PART if others else "UNKNOWN"), "the control: a visible verb still grounds"
    assert SECRET not in told.model_dump_json() and HIDDEN not in told.model_dump_json()


def test_a_top_verb_grounds_on_its_visible_input_only(resolve):
    reply, prompt = resolve([_hit(OPEN, PART, 0.9), _hit(OPEN, SECRET, 0.95)])
    assert set(prompt) == {PART} and reply.resolved_uri == PART
    assert reply.provenance["input_declared"]["dropped"] == []


@pytest.mark.parametrize("score, grounds", [(0.79, "UNKNOWN"), (0.81, PART)])
def test_a_visible_renderer_still_sets_the_scale_for_the_floor(resolve, score, grounds):
    reply, _ = resolve([_hit(RENDERS, OTHER, 1.0, endpoint=""), _hit(OPEN, PART, score)])
    assert reply.resolved_uri == grounds


def test_grounding_reads_ten_rows_of_the_callers_domains_after_a_cut_as_before_it(resolve):
    """The second input is the eleventh visible row, and the top verb is one of another domain."""
    ten = [_hit(OPEN, PART, 0.99), *(_hit(f"mesh:v{i}", PART, 0.98 - i / 100) for i in range(9))]
    others = [_hit("mesh:far", OTHER, 1.0, domains=["ELSEWHERE"]), *ten, _hit(OPEN, OTHER, 0.85)]
    told, prompt = resolve([_hit(HIDDEN, SECRET, 0.995), *others])
    assert set(prompt) == {PART}
    assert (told, prompt) == resolve(others)


def test_grounding_after_a_cut_offers_every_visible_input_of_the_top_verb(engine, resolve):
    """The search still returns ten rows and asks the caller's question. The top verb's
    second input is the tenth row, the last one there is room for."""
    between = [_hit(f"mesh:v{i}", PART, 0.79) for i in range(8)]
    _, prompt = resolve([_hit(HIDDEN, SECRET), _hit(OPEN, PART, 0.8), *between, _hit(OPEN, OTHER, 0.78)])
    assert set(prompt) == {PART, OTHER}
    assert engine.questions == ["q"] * 2, "the listing and the search"


def test_a_withheld_verb_past_the_ten_rows_does_not_move_the_floor(resolve):
    """The next input is just above the floor. A row ranked eleventh would move it below."""
    ten = [_hit(OPEN, PART, 1.0), *(_hit(OPEN, OTHER, 0.801) for _ in range(9))]
    told, prompt = resolve([*ten, _hit(HIDDEN, SECRET, 0.5)])
    assert (told, prompt) == resolve(ten) and set(prompt) == {PART, OTHER}


def test_grounding_asks_about_a_class_once_and_for_the_caller(resolve, asked):  # noqa: F811
    resolve([_hit(OPEN, PART, 0.9), _hit("mesh:two", PART, 0.8), _hit(HIDDEN, SECRET)])
    pool = [a for a in asked if a[1] != DEAD_END]
    assert sorted(pool) == sorted([(ANA, PART), (ANA, SECRET)])


@pytest.mark.parametrize("beside", [[], [_hit(HIDDEN, SECRET)]], ids=["nothing-withheld", "one-withheld"])
def test_grounding_is_served_by_that_one_arm_too(engine, resolve, by_mesh, beside):
    resolve([_hit(OPEN, PART, 0.8), *beside])
    assert engine.runs == ["hybrid", "hybrid"] and by_mesh == []


def test_grounding_with_agentic_auth_off_still_follows_the_switch(engine, resolve, by_mesh, monkeypatch, via_mesh):
    monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", False)
    resolve([_hit(OPEN, PART, 0.8)])
    assert engine.runs == ["hybrid"] and by_mesh == [ANA] * via_mesh


@pytest.mark.parametrize("fault", [ConnectionError, TimeoutError, ValueError])
def test_a_grounding_search_that_fails_after_the_listing_says_the_same(engine, resolve, caplog, capsys, fault):
    """The reply, the prompt, the printed line and the error lines."""
    def _told(hits):
        engine.fault, engine.runs[:] = fault, []
        engine.down_at = 2
        caplog.clear()
        capsys.readouterr()
        told = resolve(hits)
        assert engine.runs == ["hybrid", "hybrid"]
        return told, capsys.readouterr().out, [
            r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR]

    withheld = _told([_hit(HIDDEN, SECRET, 0.95), _hit(OPEN, PART, 0.8)])
    assert withheld == _told([_hit(OPEN, PART, 0.8)]) and withheld[2]


def test_an_outage_while_grounding_is_a_503(resolve, monkeypatch):
    monkeypatch.setattr(eo, "_can_view_class", lambda who, uri: uri == DEAD_END or _outage(who, uri))
    with pytest.raises(HTTPException) as refused:
        resolve([_hit(OPEN, PART)])
    assert refused.value.status_code == 503


@pytest.mark.parametrize("down_at", [1, 2], ids=["the-listing", "the-search"])
def test_a_store_that_fails_while_grounding_admits_no_class(engine, resolve, via_mesh, down_at, caplog):
    engine.down_at = down_at
    reply, prompt = resolve([_hit(HIDDEN, SECRET), _hit(OPEN, PART, 0.8)])
    assert reply.resolved_uri == "UNKNOWN" and prompt == {}
    assert reply.provenance["input_declared"] == {"reason": "verb_recall_failed", "error": "HTTPException"}
    assert HIDDEN not in caplog.text


# -- /find_compatible_verbs -------------------------------------------------------------------

@pytest.fixture()
def walked(engine_o, monkeypatch):  # noqa: F811
    """The route over its leg double, with SECRET compartmented. `walked.view` may be replaced."""
    box = SimpleNamespace(asked=[], view=lambda _who, uri: uri != SECRET)

    def _ask(who, uri):
        box.asked.append((who, uri))
        return box.view(who, uri)

    def _run(legs, *, via_mesh=True, **more):
        empty = {"subject": [], "referent": [], "universal": []}
        for subject, of in {_route.SUBJECT: legs, **more.get("walks", {})}.items():
            monkeypatch.setitem(_route._ROWS_BY_SUBJECT, subject, {**empty, **of})
        return _route._Stage(engine_o, monkeypatch, flag=via_mesh).ask(on_behalf_of=_route.PERSON)

    monkeypatch.setattr(engine_o, "ENABLE_AGENTIC_AUTH", True)
    monkeypatch.setattr(engine_o, "_can_view_class", _ask)
    monkeypatch.delenv(fo.OFFERS_ENV, raising=False)
    box.run = _run
    return box


def _on(verb, compatibility, input_uri, **over):
    return {**_route._row(verb, compatibility), "input_uri": input_uri, **over}


@pytest.mark.parametrize("via_mesh", [True, False], ids=["mesh", "one-statement"])
def test_no_leg_returns_a_verb_on_a_withheld_class(walked, via_mesh):
    reply = walked.run({
        "subject": [_on("covers", "subject", _route.SUBJECT), _on("hiddenCovers", "subject", SECRET)],
        "referent": [_on("takes", "referent", OTHER), _on("hiddenTakes", "referent", SECRET)],
        "universal": [_on("hiddenTopic", "universal", SECRET),
                      _on("hiddenReturns", "universal", OTHER, output_uri=SECRET)],
    }, via_mesh=via_mesh)
    assert [v["verb_local"] for v in _route._verbs(reply)] == ["covers", "takes"]
    assert SECRET not in reply.text and "hidden" not in reply.text
    assert sorted(walked.asked) == sorted(
        (_route.PERSON, u) for u in (_route.SUBJECT, OTHER, SECRET)), "each class once, as the person"


def test_a_withheld_registration_does_not_displace_a_visible_one(walked):
    """One verb and one endpoint, admitted on SECRET as a subject and on OTHER as a referent. The
    subject row wins the dedupe, so a cut made after it would lose the verb."""
    reply = walked.run({"subject": [_on("both", "subject", SECRET)],
                        "referent": [_on("both", "referent", OTHER)]})
    assert [(v["verb_local"], v["input_uri"], v["compatibility"]) for v in _route._verbs(reply)] == [
        ("both", OTHER, "referent")]


@pytest.mark.parametrize("auth, offered", [(False, ["covers"]), (True, [])], ids=["off", "on"])
def test_a_walked_verb_with_no_input_class_is_offered_only_with_agentic_auth_off(
    engine_o, walked, monkeypatch, auth, offered  # noqa: F811
):
    monkeypatch.setattr(engine_o, "ENABLE_AGENTIC_AUTH", auth)
    # What `_can_view_class` answers with the flag off, and one that would let the blank pass with it on.
    walked.view = lambda _who, _uri: True
    reply = walked.run({"subject": [_on("covers", "subject", "")]})
    assert [v["verb_local"] for v in _route._verbs(reply)] == offered


def _follow_on_walk(walked, monkeypatch, **child):
    """The verb on SUBJECT returns the notice's rows, whose row class is PCN. One verb works on those."""
    monkeypatch.setenv(fo.OFFERS_ENV, "true")
    parent = _on("noticeParts", "subject", _route.SUBJECT, output_uri=NOTICE)
    child = {**_follow._w_row(), "output_uri": OTHER, **child}
    return walked.run({"subject": [parent]}, walks={_follow.PCN: {"subject": [child]}})


NOTICE = _follow.notice_parts.OUTPUT_URI


@pytest.mark.parametrize("child", [{"input_uri": SECRET}, {"output_uri": SECRET}], ids=["input", "output"])
def test_a_follow_on_that_names_a_withheld_class_is_cut(walked, monkeypatch, child):
    reply = _follow_on_walk(walked, monkeypatch, **child)
    assert [v["verb_local"] for v in _route._verbs(reply)] == ["noticeParts"]


@pytest.mark.parametrize("hidden, offered", [(_follow.PCN, []), (None, ["mesh:fanOut"])],
                         ids=["withheld", "control"])
def test_a_follow_on_whose_row_class_is_withheld_is_not_offered(walked, monkeypatch, hidden, offered):
    """The child names PCN only as its `follow_on_class`: its own two classes are visible."""
    walked.view = lambda _who, uri: uri != hidden
    reply = _follow_on_walk(walked, monkeypatch, input_uri=_route.SUBJECT)
    assert [v["verb_iri"] for v in _route._verbs(reply)][1:] == offered
    assert (_follow.PCN in reply.text) is bool(offered)
    of_child = [(_route.PERSON, OTHER)] if offered else []  # a withheld row class is not walked
    assert sorted(walked.asked) == sorted(
        [(_route.PERSON, u) for u in (_route.SUBJECT, NOTICE, _follow.PCN)] + of_child), "each class once"


def test_an_outage_is_a_503_in_the_first_walk_and_in_a_follow_on_walk(walked, monkeypatch):
    """The follow-on offers are skipped when their walk fails. An outage must not be read that way."""
    walked.view = _outage
    assert walked.run({"subject": [_on("covers", "subject", _route.SUBJECT)]}).status_code == 503
    walked.view = lambda who, uri: _outage(who, uri) if uri == OTHER else True
    reply = _follow_on_walk(walked, monkeypatch)
    assert reply.status_code == 503
    assert reply.json()["detail"] == eo._AUTHORIZER_UNAVAILABLE
    walked.view = lambda who, uri: _outage(who, uri) if uri == _follow.PCN else True
    assert _follow_on_walk(walked, monkeypatch).status_code == 503, "the row class's own question"
