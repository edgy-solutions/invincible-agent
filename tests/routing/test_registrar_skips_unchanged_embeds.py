"""The registrar re-embeds a Predicate row only when its text or the model changed (ruled 2026-12-07).

Fakes only: no Weaviate, no embedding call.
"""
import pytest

from agent_fleet.mesh_registrar import v2_substrate as sub
from agent_fleet.utils.weaviate_utils import VECTOR_SPACE

KW = dict(
    verb_iri="urn:v:x", input_uri="urn:i:x", output_uri="urn:o:x", description="d",
    endpoint_url="http://e", owner_persona="p", domains=["a"], cost_class="low",
    requires_human_approval=False, synonyms=["s"], anti_synonyms=[], tool_urn="urn:t",
)


class Obj:
    def __init__(self, props, vector):
        self.properties, self.vector = props, vector


class Coll:
    def __init__(self, stored=None):
        self.stored, self.writes = stored, []
        self.data, self.query = self, self

    def exists(self, uuid):
        return self.stored is not None

    def fetch_object_by_id(self, uuid, include_vector=False):
        assert include_vector
        return self.stored

    def replace(self, **kw):
        self.writes.append(("replace", kw))

    def insert(self, **kw):
        self.writes.append(("insert", kw))


class Client:
    def __init__(self, coll):
        self.coll = coll
        self.collections = self

    def exists(self, name):
        return True

    def get(self, name):
        return self.coll


@pytest.fixture
def embed(monkeypatch):
    calls = []

    def fake(text, timeout=30.0):
        calls.append(text)
        return [9.0, 9.0]

    monkeypatch.setattr("agent_fleet.utils.embed.embed_document", fake)
    monkeypatch.setattr(sub, "_ensure_predicate_collection", lambda c: None)
    monkeypatch.delenv("LLM_EMBED_MODEL", raising=False)
    return calls


def _key(**over):
    from agent_fleet.utils.embed import DOCUMENT_PREFIX, embed_model_name
    text = sub._build_search_text(
        verb_iri=KW["verb_iri"], verb_local=sub._get_verb_local_name(KW["verb_iri"]),
        synonyms=KW["synonyms"], description=KW["description"])
    return sub._embed_key(text, embed_model_name(), DOCUMENT_PREFIX)


def _run(coll, **over):
    sub.upsert_weaviate_predicate_row(weaviate_client=Client(coll), **{**KW, **over})
    return coll.writes[-1]


def _stored(vec=(1.0, 2.0), key="current"):
    props = {} if key is None else {"embed_key": _key() if key == "current" else key}
    return Obj(props, {VECTOR_SPACE: list(vec)})


def test_a_unchanged_reuses_the_vector_in_the_named_space(embed):
    op, kw = _run(Coll(_stored()))
    assert embed == [] and op == "replace"
    assert kw["vector"] == {VECTOR_SPACE: [1.0, 2.0]}
    assert kw["properties"]["embed_key"] == _key()


def test_b_changed_text_embeds(embed):
    op, kw = _run(Coll(_stored()), description="changed")
    assert len(embed) == 1 and kw["vector"] == {VECTOR_SPACE: [9.0, 9.0]}


def test_c_changed_model_embeds(embed, monkeypatch):
    coll = Coll(_stored())  # key computed under the default model
    monkeypatch.setenv("LLM_EMBED_MODEL", "other-model")
    _run(coll)
    assert len(embed) == 1


def test_d_row_without_key_embeds_and_stores_key(embed):
    op, kw = _run(Coll(_stored(key=None)))
    assert len(embed) == 1 and kw["properties"]["embed_key"] == _key()


def test_e_key_matches_but_no_vector_embeds(embed):
    op, kw = _run(Coll(Obj({"embed_key": _key()}, {VECTOR_SPACE: []})))
    assert len(embed) == 1 and kw["vector"] == {VECTOR_SPACE: [9.0, 9.0]}


def test_f_embed_failure_writes_no_vector_and_no_key(embed, monkeypatch):
    def boom(text, timeout=30.0):
        raise RuntimeError("down")
    monkeypatch.setattr("agent_fleet.utils.embed.embed_document", boom)
    op, kw = _run(Coll(_stored(key=None)))
    assert "vector" not in kw and "embed_key" not in kw["properties"]


def test_g_new_row_embeds_and_stores_key(embed):
    op, kw = _run(Coll(None))
    assert op == "insert" and len(embed) == 1
    assert kw["properties"]["embed_key"] == _key()
    assert kw["vector"] == {VECTOR_SPACE: [9.0, 9.0]}
