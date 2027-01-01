"""Engine E's search of the manual text, MANUAL_SEARCH_VIA_MESH off and on: the same chunks reach
the model, and each difference the flag makes stays on its own side.

The flag moves the retrieval onto the fleet's `MeshVectors` reader. The per-chunk `can_read` gate
decides what the model sees either way, so both forms run here against one store double and one
grant table, through the engine's own handler and the real agent loop.

The filters and the metadata request are the driver's own classes, so what is asserted is what the
store would be sent. The store itself is a double: nothing here measures its ranking.

Run: uv run pytest tests/test_engine_e_manual_search_via_mesh.py -q
"""
from __future__ import annotations

import asyncio
import importlib.util
import json
import types
from pathlib import Path

import pytest

from agent_fleet.utils.embed import EmbeddingObservation
from tests.conftest import stub_modules

_ENGINE = Path(__file__).resolve().parents[1] / "agent_fleet" / "neo4j_expert"
_stub = types.ModuleType("baml_client")
_stub.b = types.SimpleNamespace(with_options=lambda **_k: None)
pytest.importorskip("baml_py")
with stub_modules({"baml_client": _stub}):
    import agent_fleet.neo4j_expert.service as e
ms = e.manual_search

VECTOR = [0.1, 0.2, 0.3]
SOME, EVERY, NONE = "some@example.test", "every@example.test", "none@example.test"
GRANTS = {(SOME, "https://docs/A"), (SOME, "TM-C")} | {
    (EVERY, d) for d in ("https://docs/A", "https://docs/B", "TM-C")}


def _chunk(text, similarity, **properties):
    return {"text": text, "domain": "M", **properties}, similarity


#: Ranked by similarity. The last names no document at all, so no grant can cover it.
CHUNKS = [
    _chunk("alpha", 0.91, doc_id="TM-A", page_number=1, source_url="https://docs/A"),
    _chunk("bravo", 0.83, doc_id="TM-B", page_number=2, uri="https://docs/B"),
    _chunk("charlie", 0.72, doc_id="TM-C", page_number=3),
    _chunk("orphan", 0.65),
]


class _Store:
    """The driver's shapes. near_vector gives `score` 0.0 whatever is asked, as the real one does."""

    def __init__(self, chunks=CHUNKS, exists=True, down=None):
        self.chunks, self._exists, self.down, self.sent = chunks, exists, down, []
        self.collections = self.query = self

    def exists(self, _name):
        return self._exists

    def get(self, name):
        if not self._exists:
            raise RuntimeError(f"collection {name} does not exist")
        return self

    def _answer(self, kind, kw):
        self.sent.append({"kind": kind, **kw})
        if self.down:
            raise self.down
        asked, near = kw["return_metadata"], kind == "near_vector"
        return types.SimpleNamespace(objects=[types.SimpleNamespace(
            properties=dict(properties), uuid=f"id-{i}", metadata=types.SimpleNamespace(
                score=0.0 if near else (s if asked.score else None),
                certainty=s if near and asked.certainty else None,
                distance=(1 - s) * 2 if near and asked.distance else None,
            )) for i, (properties, s) in enumerate(self.chunks[:kw["limit"]])])

    def near_vector(self, **kw):
        return self._answer("near_vector", kw)

    def bm25(self, **kw):
        return self._answer("bm25", kw)


class _NoVectors(_Store):
    """A store that refuses the vector search, and answers one by words."""

    def near_vector(self, **kw):
        super().near_vector(**kw)
        raise RuntimeError("PLANTED")


def _rendered(f):
    if hasattr(f, "filters"):
        return frozenset(_rendered(part) for part in f.filters)
    return f.operator.value, f.target, tuple(f.value) if isinstance(f.value, list) else f.value


class _Ctx:
    """`ctx.run` runs its step, except the one that would ask a model to format the answer."""

    async def run(self, name, fn, **_k):
        if name == "format-baml":
            return {}
        out = fn()
        return await out if asyncio.iscoroutine(out) else out

    def key(self):
        return "k"


def _no_embedding(*_a, **_k):
    raise RuntimeError("the gateway is down")


@pytest.fixture
def ask(monkeypatch, capsys):
    """`ask.run(on, store, ...)` is the tool's own answer. `ask.sources` and `ask.out` are the run's
    source cards and its printed lines."""
    monkeypatch.setattr(ms, "embed_query", lambda _t: list(VECTOR))
    monkeypatch.setattr(ms, "observe_query_embedding", lambda _t: EmbeddingObservation(
        served="m", requested="m", dimension=len(VECTOR), vector=tuple(VECTOR)))
    state = types.SimpleNamespace(answer=None, out="", sources=None)

    async def _mem0():
        return types.SimpleNamespace(search=lambda **_k: {"results": []})

    class _Agent:
        def __init__(self, tools, **_k):
            self.tool = {t.name: t for t in tools}["search_manual_text"]

    def run(on, store, caller=SOME, filters=None, auth=True, **request):
        class _Asks(_Agent):
            def run(self, _prompt, **_k):
                state.answer = self.tool(semantic_query="q", metadata_filters=filters)
                return "ok"

        for name, value in {
            "ENABLE_AGENTIC_AUTH": auth, "get_weaviate_client": lambda: store, "get_mem0_memory": _mem0,
            "_can_read_document": lambda who, doc: bool(who) and bool(doc) and (who, doc) in GRANTS,
            "fetch_weaviate_schema": lambda *_a: "", "fetch_dynamic_schema_from_neo4j": lambda *_a: "",
            "emit_boundary": lambda *_a, **_k: None, "get_smolagent_model": lambda *_a, **_k: object(),
            "ToolCallingAgent": _Asks,
        }.items():
            monkeypatch.setattr(e, name, value)
        monkeypatch.setattr(ms, "MANUAL_SEARCH_VIA_MESH", on)
        reply = asyncio.run(e.query_graph(_Ctx(), {
            "user_query": "q", "domain": "M", "run_deadline_epoch_s": 9e12,
            **({} if caller is None else {"user_email": caller}), **request}))
        state.sources = reply["sources"]
        state.out = capsys.readouterr().out
        return state.answer

    state.run = run
    return state


BOTH = pytest.mark.parametrize("on", [False, True], ids=["direct", "mesh"])


# the same chunks, either way -----------------------------------------------------------------------------


@BOTH
@pytest.mark.parametrize("embeds", [True, False], ids=["vector", "bm25"])
@pytest.mark.parametrize("filters", [None, {}, {"doc_id": "TM-A", "page_number": 1}], ids=repr)
@pytest.mark.parametrize("caller,kept", [
    (SOME, ["alpha", "charlie"]), (EVERY, ["alpha", "bravo", "charlie"]), (NONE, [])])
def test_the_model_sees_the_granted_chunks_and_no_other(ask, monkeypatch, on, embeds, filters, caller, kept):
    if not embeds:
        monkeypatch.setattr(ms, "embed_query", _no_embedding)
        monkeypatch.setattr(ms, "observe_query_embedding", _no_embedding)
    store = _Store()
    answer = ask.run(on, store, caller, filters)
    if kept:
        assert answer == "\n\n---\n\n".join(kept)
    else:
        assert answer.startswith("No accessible manual text found")
    (sent,) = store.sent
    domain = ("Equal", "domain", "M")
    assert _rendered(sent["filters"]) == (
        {domain, ("Equal", "doc_id", "TM-A"), ("Equal", "page_number", 1)} if filters else domain)
    assert sent["limit"] == 3
    if embeds:
        assert sent["kind"] == "near_vector" and list(sent["near_vector"]) == VECTOR
    else:
        assert sent["kind"] == "bm25" and sent["query"] == "q"


@BOTH
def test_a_chunk_that_names_no_document_never_reaches_the_model(ask, on):
    assert ask.run(on, _Store(CHUNKS[3:]), EVERY).startswith("No accessible manual text found")


@BOTH
def test_control_with_the_gate_off_every_chunk_is_kept(ask, on):
    assert ask.run(on, _Store(CHUNKS[1:]), NONE, auth=False) == "bravo\n\n---\n\ncharlie\n\n---\n\norphan"


@BOTH
def test_nothing_found_reads_as_nothing_found(ask, on):
    assert ask.run(on, _Store([])) == "No relevant manual text found for this query in the current domain."


@BOTH
@pytest.mark.parametrize("domain,label", [("", ""), ("  ", "__"), ("-", "_"), (" - ", "___")])
def test_a_request_with_a_domain_that_names_nothing_reads_no_domain(ask, on, domain, label):
    """The reader takes an empty domain for every domain. The mesh form asks for none of these; the
    direct one asks for exactly the label it was given."""
    store = _Store()
    answer = ask.run(on, store, EVERY, domain=domain)
    for sent in store.sent:
        assert _rendered(sent["filters"]) == ("Equal", "domain", label)
    assert len(store.sent) == (0 if on else 1)
    if on:
        assert answer == "No relevant manual text found for this query in the current domain."


@pytest.mark.parametrize("domain", ["M", "7", "M-1", "_x_"])
def test_control_a_domain_with_a_letter_or_digit_is_searched(ask, domain):
    store = _Store()
    ask.run(True, store, EVERY, domain=domain)
    assert len(store.sent) == 1


# what the flag changes, each on its own side ---------------------------------------------------------------


@pytest.mark.parametrize("caller", [None, "", "   "], ids=repr)
def test_1_a_request_without_a_caller_is_refused_before_any_search(ask, caller):
    store = _Store()
    assert ask.run(True, store, caller) == ms.CALLER_REQUIRED
    assert store.sent == []
    assert ask.run(False, store, caller).startswith("No accessible manual text found")
    assert len(store.sent) == 1


def test_1_the_search_is_made_for_the_caller_as_a_person(ask, monkeypatch):
    seen, real = [], ms.WeaviateVectors.nominate

    def spy(self, initiator, **kw):
        seen.append((initiator.subject, initiator.kind, kw["mode"], list(kw["domains"])))
        return real(self, initiator, **kw)

    monkeypatch.setattr(ms.WeaviateVectors, "nominate", spy)
    ask.run(True, _Store())
    assert seen == [(SOME, "person", "vector_only", ["M"])]
    ask.run(False, _Store())
    assert len(seen) == 1


def test_2_a_list_means_one_of_these(ask):
    on, off = _Store(), _Store()
    ask.run(True, on, filters={"doc_id": ["A", "C"]})
    ask.run(False, off, filters={"doc_id": ["A", "C"]})
    assert ("ContainsAny", "doc_id", ("A", "C")) in _rendered(on.sent[0]["filters"])
    assert ("Equal", "doc_id", ("A", "C")) in _rendered(off.sent[0]["filters"])


def test_3_a_card_without_an_address_is_named_by_document_and_page(ask):
    page = [_chunk("x", 0.9, doc_id="TM-C", page_number=4), _chunk("y", 0.8, doc_id="TM-C", page_number=4)]
    assert ask.run(True, _Store(page)) == "x\n\n---\n\ny"
    assert [s["uri"] for s in ask.sources] == ["weaviate://DocumentChunks/TM-C/p4"]
    assert ask.run(False, _Store(page)) == "x\n\n---\n\ny"
    assert [s["uri"] for s in ask.sources] == [
        "weaviate://DocumentChunks/id-0", "weaviate://DocumentChunks/id-1"]


def test_4_a_collection_that_is_not_there(ask):
    assert ask.run(True, _Store(exists=False)).startswith("No relevant manual text found")
    assert ask.run(False, _Store(exists=False)).startswith("Error executing semantic search")


def test_5_a_cards_relevance_is_the_similarity(ask):
    ask.run(True, _Store())
    assert [s["relevance"] for s in ask.sources] == [pytest.approx(0.91), pytest.approx(0.72)]
    ask.run(False, _Store())
    assert [s["relevance"] for s in ask.sources] == [0.0, 0.0]


@BOTH
def test_control_a_card_found_without_a_vector_has_the_searchs_own_score(ask, monkeypatch, on):
    monkeypatch.setattr(ms, "embed_query", _no_embedding)
    monkeypatch.setattr(ms, "observe_query_embedding", _no_embedding)
    ask.run(on, _Store())
    assert [s["relevance"] for s in ask.sources] == [pytest.approx(0.91), pytest.approx(0.72)]


@pytest.mark.parametrize("outcome,says", [
    ("failed", "the manual text search failed"),
    ("unreachable", "the manual text store could not be reached")])
def test_6_a_failed_search_says_so_and_repeats_nothing_of_the_stores(ask, monkeypatch, outcome, says):
    from iagent_mesh.results import MeshResult

    monkeypatch.setattr(ms.WeaviateVectors, "nominate",
                        lambda *_a, **_k: getattr(MeshResult, outcome)("PLANTED"))
    assert ask.run(True, _Store()) == f"Error executing semantic search: {says}"
    assert "PLANTED" not in ask.out


def test_6_a_store_that_raises_is_a_failed_search(ask):
    assert ask.run(True, _Store(down=RuntimeError("PLANTED"))) == (
        "Error executing semantic search: the manual text search failed")
    assert "PLANTED" not in ask.out


@BOTH
def test_7_a_refused_vector_search_falls_back_to_words_on_the_direct_form_only(ask, on):
    store = _NoVectors()
    answer = ask.run(on, store, EVERY)
    if on:
        assert answer == "Error executing semantic search: the manual text search failed"
        assert [s["kind"] for s in store.sent] == ["near_vector"]
    else:
        assert answer == ask.run(False, _Store(), EVERY)
        assert [s["kind"] for s in store.sent] == ["near_vector", "bm25"]


@pytest.mark.parametrize("value", [None, {"PLANTED": 1}], ids=["none", "mapping"])
def test_8_a_filter_value_the_reader_does_not_take_is_refused_before_any_search(ask, value):
    """The whole reply is held, so neither the filter's name nor its value's type can be in it."""
    store = _Store()
    assert ask.run(True, store, filters={"PLANTED_KEY": value}) == (
        "Error executing semantic search: the search did not accept these metadata filters (ValueError)")
    assert store.sent == []
    assert "PLANTED" not in ask.out


def test_8_any_refusal_of_the_filters_is_told_by_its_type_alone(ask, monkeypatch):
    def _refuses(self, _filters):
        raise TypeError("PLANTED")

    monkeypatch.setattr(ms.WeaviateVectors, "_metadata_parts", _refuses)
    assert ask.run(True, _Store()) == (
        "Error executing semantic search: the search did not accept these metadata filters (TypeError)")
    assert "PLANTED" not in ask.out


def test_8_the_direct_form_hands_the_value_to_the_stores_client(ask):
    store = _Store()
    ask.run(False, store, filters={"doc_id": None})
    assert _rendered(store.sent[0]["filters"]) == {("Equal", "domain", "M"), ("Equal", "doc_id", None)}


@pytest.mark.parametrize("filters", [{"doc_id": []}, {"page_number": 1, "doc_id": []}], ids=repr)
def test_9_an_empty_list_finds_nothing_and_asks_nothing(ask, filters):
    on, off = _Store(), _Store()
    assert ask.run(True, on, filters=filters).startswith("No relevant manual text found")
    assert on.sent == []
    assert ask.run(False, off, filters=filters).startswith("Error executing semantic search")
    assert off.sent == []


def test_a_search_without_its_vector_says_so(ask, monkeypatch):
    monkeypatch.setattr(ms, "observe_query_embedding", _no_embedding)
    ask.run(True, _Store())
    assert "[Engine E] manual search DEGRADED to bm25" in ask.out


@pytest.mark.parametrize("caller,error", [(SOME, False), ("", True)])
def test_the_calibration_record_counts_a_refusal_as_an_error(ask, caller, error):
    ask.run(True, _Store(), caller)
    (line,) = [x for x in ask.out.splitlines() if x.startswith("[Engine E CALIB] ")]
    (op,) = json.loads(line.split("] ", 1)[1])["ops"]
    assert op["op"] == "search_manual_text" and op.get("error", False) is error


# the flag --------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("raw,on", [(None, False), ("", False), ("false", False), ("0", False), ("on", False),
                                    ("true", True), ("1", True), ("YES", True), (" true ", True)])
def test_the_flag_is_off_unless_it_is_set(monkeypatch, capsys, raw, on):
    if raw is None:
        monkeypatch.delenv("MANUAL_SEARCH_VIA_MESH", raising=False)
    else:
        monkeypatch.setenv("MANUAL_SEARCH_VIA_MESH", raw)
    spec = importlib.util.spec_from_file_location("_manual_search_fresh", _ENGINE / "manual_search.py")
    fresh = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(fresh)
    assert fresh.MANUAL_SEARCH_VIA_MESH is on
    assert f"manual search: {'MESH' if on else 'DIRECT'}" in capsys.readouterr().out


# the ranking that leaves chunks out by id ----------------------------------------------------------------


def _rank(store, domain="M"):
    return ms.ranking(store, collection_name="Chunks", domain_label=domain, query="q")


@BOTH
def test_a_ranking_names_what_it_leaves_out_and_embeds_once(monkeypatch, on):
    asked = []
    monkeypatch.setattr(ms, "embed_query", lambda t: asked.append(t) or list(VECTOR))
    monkeypatch.setattr(ms, "MANUAL_SEARCH_VIA_MESH", on)
    store = _Store()
    rank = _rank(store)
    assert len(rank(2)) == 2
    rank(1000, ["11111111-1111-1111-1111-111111111111", "22222222-2222-2222-2222-222222222222"])
    first, then = store.sent
    domain = ("Equal", "domain", "M")
    assert (first["kind"], first["limit"], _rendered(first["filters"])) == ("near_vector", 2, domain)
    assert (then["kind"], then["limit"]) == ("near_vector", 1000)
    assert _rendered(then["filters"]) == frozenset({
        domain, ("NotEqual", "_id", "11111111-1111-1111-1111-111111111111"),
        ("NotEqual", "_id", "22222222-2222-2222-2222-222222222222")})
    assert asked == ["q"] and first["near_vector"] == then["near_vector"] == list(VECTOR)


def test_a_ranking_whose_question_does_not_embed_is_by_words_each_time(monkeypatch):
    tries = []

    def lost(_t):
        tries.append(1)
        raise RuntimeError("the gateway is down")
    monkeypatch.setattr(ms, "embed_query", lost)
    store = _Store()
    rank = _rank(store)
    rank(3)
    rank(1000, ["11111111-1111-1111-1111-111111111111"])
    assert [(s["kind"], s["limit"]) for s in store.sent] == [("bm25", 3), ("bm25", 1000)] and tries == [1]
    assert ("NotEqual", "_id", "11111111-1111-1111-1111-111111111111") in _rendered(store.sent[1]["filters"])


def test_a_passage_shows_its_similarity_and_one_found_by_words_shows_none(monkeypatch):
    from agent_fleet.neo4j_expert import manual_question as mq

    def shown(store, *kinds):
        """Each hit's id, the relevance its passage shows, and whether it came with the store's
        measures, over two searches; `kinds` is what each search sent."""
        rank = _rank(store)
        hits = [h for limit in (2, 1) for h in rank(limit)]
        assert [s["kind"] for s in store.sent] == list(kinds) * 2
        return [(h.uuid, mq._passage(h, "Chunks")["relevance"], h.metadata is not None) for h in hits]

    monkeypatch.setattr(ms, "embed_query", lambda _t: list(VECTOR))
    assert shown(_Store(), "near_vector") == [
        ("id-0", pytest.approx(0.91), True), ("id-1", pytest.approx(0.83), True), ("id-0", pytest.approx(0.91), True)]
    # By words, for each cause. The ids stay: the next search is told by them what to leave out.
    by_words = [("id-0", None, False), ("id-1", None, False), ("id-0", None, False)]
    assert shown(_NoVectors(), "near_vector", "bm25") == by_words
    monkeypatch.setattr(ms, "embed_query", _no_embedding)
    assert shown(_Store(), "bm25") == by_words


@pytest.mark.parametrize("domain", ["", "_", "__-"])
def test_a_ranking_in_a_domain_with_no_name_asks_nothing(domain):
    store = _Store()
    assert _rank(store, domain)(3) == [] and store.sent == []
