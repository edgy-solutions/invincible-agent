"""`/search_predicates` asks the SDK reader whether the Predicate collection is there.

ADR-0009: with no collection there is nothing to route against, and the route says 503 rather than
"no predicate matched". The question was put to the Weaviate driver by the route itself; it now goes
through `MeshVectors.collection_present`, on the caller's behalf, and off the event loop.

For a named caller the two answers that question had are unchanged (there: search; missing, or no
client: the same 503 and the same words). One reply changes: a store that RAISES was an uncaught
500 and is now the 503 the route documents.

A caller who names NOBODY is asked for directly, as before, because the reader takes a person. No
reply of theirs changes (saf, 2026-12-24).

Driven through the app with signed tokens, over the real reader; only the driver is a double.
"""
from __future__ import annotations

import threading

import pytest
from weaviate.exceptions import WeaviateConnectionError

from tests.routing.test_engine_o_binds_the_verified_caller import (  # noqa: F401 -- fixtures
    BOB,
    _bearer,
    _forged,
    client,
    eo,
    mesh,
)

UNAVAILABLE = ("Weaviate Predicate collection is unavailable. Routing cannot proceed until "
               "doc-tools has synced at least one registered engine.")


class _Store:
    def __init__(self, present=True, raises=None):
        self.present, self.raises, self.asked, self.threads = present, raises, [], []
        self.collections = self

    def exists(self, name):
        self.asked.append(name)
        self.threads.append(threading.current_thread())
        if self.raises:
            raise self.raises
        return self.present


@pytest.fixture
def ask(client, mesh, monkeypatch):  # noqa: F811
    """`ask(store, headers)`: the route's status and body, and whether it went on to search."""
    def _ask(store, headers):
        searched: list = []

        async def _search(**kw):
            searched.append(kw["user_email"])
            return []

        monkeypatch.setattr(eo, "_WEAVIATE_CLIENT", store)
        monkeypatch.setattr(eo, "predicate_hybrid_search", _search)
        monkeypatch.setattr(eo, "_emit_routing_decision", lambda **k: _ask.decisions.append(k))
        r = client.post("/search_predicates", headers=headers,
                        json={"query": "q", "entitled_domains": ["SUSTAINMENT"]})
        return r.status_code, r.json(), searched
    _ask.decisions = []
    return _ask


def test_a_collection_that_is_there_is_searched(ask):
    store = _Store()
    status, body, searched = ask(store, _bearer(BOB))
    assert (status, body["found"], searched) == (200, False, [BOB])
    assert store.asked == [eo._PREDICATE_COLLECTION]


@pytest.mark.parametrize("store", [_Store(present=False), None], ids=["missing", "no-client"])
def test_no_collection_is_the_same_503_and_no_search(ask, store):
    assert ask(store, _bearer(BOB)) == (503, {"detail": UNAVAILABLE}, [])


@pytest.mark.parametrize("raised", [RuntimeError("SECRET-HOST"), WeaviateConnectionError("SECRET-HOST")],
                         ids=["failed", "unreachable"])
def test_a_store_that_raises_is_that_503_without_its_message(ask, caplog, raised):
    assert ask(_Store(raises=raised), _bearer(BOB)) == (503, {"detail": UNAVAILABLE}, [])
    assert "could not be asked for" in caplog.text and "SECRET-HOST" not in caplog.text


@pytest.fixture(params=["no-name", "signed-spaces", "bound-spaces", "bound-tab"])
def nobody(request, monkeypatch):
    """Headers of a caller who names nobody: by a token that does not verify, by a signed name that
    is only spaces, and by such a name reaching the route's body past the binding, which strips it
    today. Counted as a name, it would make an `Initiator` whose subject is blank."""
    if request.param == "no-name":
        return _forged()
    if request.param == "signed-spaces":
        return _bearer("  ")
    real, blank = eo._bound, {"bound-spaces": "  ", "bound-tab": "\t "}[request.param]

    async def _bound(req, **kw):
        req, binding = await real(req, **kw)
        return req.model_copy(update={"user_email": blank}), binding
    monkeypatch.setattr(eo, "_bound", _bound)
    return _forged()


def test_a_caller_who_names_nobody_is_searched_for_when_the_collection_is_there(ask, nobody):
    store = _Store()
    status, body, searched = ask(store, nobody)
    assert (status, body["found"], [who.strip() for who in searched]) == (200, False, [""])
    assert store.asked == [eo._PREDICATE_COLLECTION]


@pytest.mark.parametrize("via_mesh", [True, False])
@pytest.mark.parametrize("store", [_Store(present=False), None], ids=["missing", "no-client"])
def test_a_caller_who_names_nobody_keeps_the_503(ask, monkeypatch, nobody, store, via_mesh):
    """Never a 200 with nothing found, and never a decision row that says nothing matched."""
    monkeypatch.setattr(eo, "ONTOLOGY_CLASS_POOL_VIA_MESH", via_mesh)
    monkeypatch.setattr(eo, "Initiator", lambda **kw: pytest.fail(f"minted {kw}"))
    assert ask(store, nobody) == (503, {"detail": UNAVAILABLE}, [])
    assert ask.decisions == []


def test_no_identity_is_minted_for_nobody(ask, monkeypatch, nobody):
    monkeypatch.setattr(eo, "Initiator", lambda **kw: pytest.fail(f"minted {kw}"))
    assert ask(_Store(), nobody)[0] == 200


def test_the_question_is_not_put_on_the_event_loop(monkeypatch):
    import asyncio

    from agent_fleet.ontology_service import caller_binding as cb

    store = _Store(present=False)
    monkeypatch.setattr(eo, "_WEAVIATE_CLIENT", store)

    async def _bound(request, *, route):
        return request.model_copy(update={"user_email": BOB}), cb
    monkeypatch.setattr(eo, "_bound", _bound)

    async def call():
        with pytest.raises(eo.HTTPException):
            await eo.search_predicates(eo.SearchPredicatesRequest(query="q"))
        return threading.current_thread()

    the_loops = asyncio.run(call())
    assert len(store.threads) == 1 and store.threads[0] is not the_loops
