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


def _patch_embed_document(monkeypatch, fn):
    """Put ``fn`` in place of embed_document under BOTH names the registrar may import.

    v2_substrate tries ``utils.embed`` first (the container layout) and falls back to
    ``agent_fleet.utils.embed``. When ``agent_fleet/`` is on sys.path (tests/test_llm_utils.py
    puts it there at collection), ``utils.embed`` imports as a second module object, and a patch
    on the ``agent_fleet`` name alone never reaches the code under test.
    """
    import importlib

    for name in ("agent_fleet.utils.embed", "utils.embed"):
        try:
            mod = importlib.import_module(name)
        except ImportError:
            continue
        monkeypatch.setattr(mod, "embed_document", fn)


@pytest.fixture
def embed(monkeypatch):
    calls = []

    def fake(text, timeout=30.0):
        calls.append(text)
        return [9.0, 9.0]

    _patch_embed_document(monkeypatch, fake)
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
    _patch_embed_document(monkeypatch, boom)
    op, kw = _run(Coll(_stored(key=None)))
    assert "vector" not in kw and "embed_key" not in kw["properties"]


def test_g_new_row_embeds_and_stores_key(embed):
    op, kw = _run(Coll(None))
    assert op == "insert" and len(embed) == 1
    assert kw["properties"]["embed_key"] == _key()
    assert kw["vector"] == {VECTOR_SPACE: [9.0, 9.0]}


def test_h_control_agent_fleet_on_sys_path_still_hits_the_fake(monkeypatch, request):
    """The suite's case, alone: agent_fleet/ on sys.path makes utils.embed a second module object."""
    import importlib
    import sys
    from pathlib import Path

    fleet = Path(sub.__file__).resolve().parents[1]
    before = {k for k in sys.modules if k == "utils" or k.startswith("utils.")}

    def drop_new_utils_modules():
        for k in [k for k in sys.modules if (k == "utils" or k.startswith("utils.")) and k not in before]:
            del sys.modules[k]

    request.addfinalizer(drop_new_utils_modules)
    monkeypatch.syspath_prepend(str(fleet))
    second = importlib.import_module("utils.embed")
    assert second is not importlib.import_module("agent_fleet.utils.embed")  # the case is reproduced

    calls = []

    def fake(text, timeout=30.0):
        calls.append(text)
        return [9.0, 9.0]

    _patch_embed_document(monkeypatch, fake)
    monkeypatch.setattr(sub, "_ensure_predicate_collection", lambda c: None)
    monkeypatch.delenv("LLM_EMBED_MODEL", raising=False)
    op, kw = _run(Coll(_stored()), description="changed")
    assert len(calls) == 1 and kw["vector"] == {VECTOR_SPACE: [9.0, 9.0]}


# --- the reuse count, and where it is shown --------------------------------


def test_i_reuse_counts_once_and_an_embed_does_not(embed, monkeypatch):
    monkeypatch.setitem(sub._EMBED_REUSED, "n", 0)
    _run(Coll(_stored()))
    assert embed == [] and sub._EMBED_REUSED["n"] == 1
    _run(Coll(_stored()), description="changed")
    _run(Coll(None))
    assert len(embed) == 2 and sub._EMBED_REUSED["n"] == 1


def test_j_health_reports_the_reuse_count(monkeypatch):
    """/health reads the counter itself, not a constant: a distinctive value must come back."""
    import importlib.util
    import sys
    import types
    from pathlib import Path

    name = "mesh_registrar_main__embed_reuse_seal"
    reg = sys.modules.get(name)
    if reg is None:
        path = Path(sub.__file__).resolve().parent / "main.py"
        spec = importlib.util.spec_from_file_location(name, path)
        reg = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, name, reg)
        spec.loader.exec_module(reg)

    class Driver:
        def verify_connectivity(self):
            return None

    monkeypatch.setattr(reg, "_get_neo4j_driver", lambda: Driver())
    monkeypatch.setattr(reg, "_vector_coverage", lambda: {})
    monkeypatch.setattr(reg, "emit_misses", lambda: 0)
    monkeypatch.setitem(reg._v2substrate._EMBED_REUSED, "n", 7)
    body = reg.health(types.SimpleNamespace(status_code=200))
    assert body["embeds_reused"] == 7


# --- the embed_key property in the collection schema -----------------------


class SchemaColl:
    def __init__(self, names):
        self.names, self.added = names, []
        self.config = self

    def get(self):
        import types
        return types.SimpleNamespace(properties=[types.SimpleNamespace(name=n) for n in self.names])

    def add_property(self, prop):
        self.added.append(prop.name)


class SchemaClient:
    def __init__(self, coll=None):
        self.coll, self.created = coll, None
        self.collections = self

    def exists(self, name):
        return self.coll is not None

    def get(self, name):
        return self.coll

    def create(self, **kw):
        self.created = kw


def test_k_a_new_collection_declares_embed_key():
    c = SchemaClient()
    sub._ensure_predicate_collection(c)
    assert "embed_key" in [p.name for p in c.created["properties"]]


def test_l_an_old_collection_gets_embed_key_added_once():
    old = SchemaColl(["verb_iri", "search_text"])
    sub._ensure_predicate_collection(SchemaClient(old))
    assert old.added == ["embed_key"]
    current = SchemaColl(["verb_iri", "embed_key"])
    sub._ensure_predicate_collection(SchemaClient(current))
    assert current.added == []
