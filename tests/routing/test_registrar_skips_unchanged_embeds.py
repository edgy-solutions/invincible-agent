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


@pytest.fixture(autouse=True)
def _the_registrar_writes_as_a_delegate(monkeypatch):
    """The row is written through the SDK writer, which admits a person or a delegate only."""
    monkeypatch.setenv(sub.REGISTRAR_ON_BEHALF_OF_ENV, "registrar-owner")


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


def test_i2_the_registrars_embedder_reports_the_served_identity_under_its_import_path(monkeypatch):
    """What the process last observed reaches the writer through the registrar's embedder, under
    BOTH names the registrar may import the embed module by. ``None`` here would store no
    ``embed_served`` on any Predicate row."""
    import importlib

    seen = ("served-x", 3)
    patched = 0
    for name in ("agent_fleet.utils.embed", "utils.embed"):
        try:
            mod = importlib.import_module(name)
        except ImportError:
            continue
        monkeypatch.setattr(mod, "last_served_identity", lambda: seen)
        patched += 1
    assert patched, "control: at least one name the registrar imports was patched"
    assert sub._RegistrarEmbedder().served_identity() == seen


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


# --- the second (mark-complete) write --------------------------------------

_STAMP = "2026-12-01T00:00:00.000000Z"


def test_m_the_mark_write_reuses_the_vector_carries_the_stamp_and_is_not_counted(embed, monkeypatch):
    monkeypatch.setitem(sub._EMBED_REUSED, "n", 0)
    coll = Coll(_stored())
    assert sub.mark_registration_complete(
        weaviate_client=Client(coll), registered_at=_STAMP, **KW) is True
    (op, kw), = coll.writes
    assert embed == [] and op == "replace"
    assert kw["vector"] == {VECTOR_SPACE: [1.0, 2.0]}
    assert kw["properties"]["registered_at"] == _STAMP
    assert kw["properties"]["registration_complete"] is True
    assert sub._EMBED_REUSED["n"] == 0, "the mark write's reuse was counted as a skipped embed"


def test_m_control_the_first_write_stamps_its_own_time_and_no_completion(embed):
    coll = Coll(_stored())
    stamp = sub.upsert_weaviate_predicate_row(weaviate_client=Client(coll), **KW)
    (_op, kw), = coll.writes
    assert kw["properties"]["registered_at"] == stamp != _STAMP
    assert "registration_complete" not in kw["properties"]


def test_n_the_mark_write_on_an_absent_row_writes_nothing(embed):
    coll = Coll(None)
    assert sub.mark_registration_complete(
        weaviate_client=Client(coll), registered_at=_STAMP, **KW) is False
    assert coll.writes == [] and embed == []


def test_o_the_text_and_the_domains_are_stored_once_under_the_names_the_reader_reads(embed):
    _op, kw = _run(Coll(None))
    props = kw["properties"]
    assert props["search_text"] == sub._build_search_text(
        verb_iri=KW["verb_iri"], verb_local=sub._get_verb_local_name(KW["verb_iri"]),
        synonyms=KW["synonyms"], description=KW["description"])
    assert "text" not in props, "the text was stored a second time under the writer's default name"
    assert props["domains"] == ["a"] and props["synonyms"] == ["s"]
    assert kw["uuid"] == sub._deterministic_predicate_uuid(KW["verb_iri"], KW["input_uri"])


def test_p_a_store_that_refuses_the_write_raises(embed):
    class Refusing(Coll):
        def insert(self, **kw):
            raise ValueError("the store said no")

    with pytest.raises(sub.RegistrarStoreRefused, match="the store said no") as refused:
        _run(Refusing(None))
    # The writer's own word travels on the exception: a caller reads it, never parses the message.
    assert refused.value.outcome == "failed", refused.value.outcome
    assert "the store said no" in (refused.value.detail or "")
    assert refused.value.what and refused.value.context
    # Still a RuntimeError: the saga's compensation catches that, as it did before.
    assert isinstance(refused.value, RuntimeError)


def _start_the_registrar(monkeypatch):
    """Run the registrar app's startup, as the server does, and return once it has started."""
    import asyncio
    import importlib.util
    import sys
    from pathlib import Path

    name = "mesh_registrar_main__embed_reuse_seal"
    reg = sys.modules.get(name)
    if reg is None:
        path = Path(sub.__file__).resolve().parent / "main.py"
        spec = importlib.util.spec_from_file_location(name, path)
        reg = importlib.util.module_from_spec(spec)
        monkeypatch.setitem(sys.modules, name, reg)
        spec.loader.exec_module(reg)

    async def start():
        async with reg.app.router.lifespan_context(reg.app):
            return "started"

    return asyncio.run(start())


def test_r_the_registrar_refuses_to_start_with_no_delegate(monkeypatch):
    monkeypatch.delenv(sub.REGISTRAR_ON_BEHALF_OF_ENV, raising=False)
    with pytest.raises(sub.RegistrarIdentityUnset, match=sub.REGISTRAR_ON_BEHALF_OF_ENV):
        _start_the_registrar(monkeypatch)


def test_s_the_registrar_starts_when_the_delegate_is_named(embed, monkeypatch):
    """The control for test_r: the same startup, with the value set, completes."""
    monkeypatch.setenv(sub.REGISTRAR_ON_BEHALF_OF_ENV, "someone@example.test")
    assert _start_the_registrar(monkeypatch) == "started"


def test_s2_the_start_asks_the_embedding_endpoint_once(embed, monkeypatch):
    """A run of reuses never embeds, so the start does: one request, and its vector is not kept."""
    monkeypatch.setenv(sub.REGISTRAR_ON_BEHALF_OF_ENV, "someone@example.test")
    assert _start_the_registrar(monkeypatch) == "started"
    assert embed == [sub._START_OBSERVATION_TEXT]


def test_s2b_the_start_request_waits_no_longer_than_its_own_bound(embed, monkeypatch):
    """The start passes its own short wait, never the embed call's default."""
    waits = []

    def fake(text, timeout=30.0):
        waits.append(timeout)
        return [9.0, 9.0]

    _patch_embed_document(monkeypatch, fake)
    monkeypatch.setenv(sub.REGISTRAR_ON_BEHALF_OF_ENV, "someone@example.test")
    assert _start_the_registrar(monkeypatch) == "started"
    assert waits == [sub._START_OBSERVATION_TIMEOUT_S]
    assert sub._START_OBSERVATION_TIMEOUT_S < 30.0


def test_s3_the_start_does_not_ask_when_the_delegate_is_missing(embed, monkeypatch):
    monkeypatch.delenv(sub.REGISTRAR_ON_BEHALF_OF_ENV, raising=False)
    with pytest.raises(sub.RegistrarIdentityUnset):
        _start_the_registrar(monkeypatch)
    assert embed == []


def _ways_the_start_request_fails():
    """What the real client raises: transport errors that are not OSErrors, and the embed
    module's own RuntimeError for a reply with no embedding in it."""
    import httpx

    text = "refused by a-host-name-that-must-not-be-logged"
    return [
        ConnectionError(text),
        httpx.ConnectError(text),
        httpx.ReadTimeout(text),
        RuntimeError(text),
    ]


@pytest.mark.parametrize("failure", _ways_the_start_request_fails(), ids=lambda e: type(e).__name__)
def test_s4_an_endpoint_that_does_not_answer_never_stops_the_start(failure, monkeypatch, caplog):
    """Best effort: the failure is logged by its class, never by its text, and the start completes."""
    def down(text, timeout=30.0):
        raise failure

    _patch_embed_document(monkeypatch, down)
    monkeypatch.setenv(sub.REGISTRAR_ON_BEHALF_OF_ENV, "someone@example.test")
    with caplog.at_level("WARNING"):
        assert _start_the_registrar(monkeypatch) == "started"
        assert sub.observe_embed_endpoint_at_start() is None
    assert type(failure).__name__ in caplog.text
    assert "a-host-name-that-must-not-be-logged" not in caplog.text


def test_s5_the_start_observation_returns_what_the_reply_recorded(embed, monkeypatch):
    """After the request, the observation is the embed module's record, under either import name."""
    import importlib

    seen = ("served-x", 3)
    for name in ("agent_fleet.utils.embed", "utils.embed"):
        try:
            mod = importlib.import_module(name)
        except ImportError:
            continue
        monkeypatch.setattr(mod, "last_served_identity", lambda: seen)
    assert sub.observe_embed_endpoint_at_start() == seen
    assert embed == [sub._START_OBSERVATION_TEXT]


def test_q_with_no_delegate_configured_nothing_is_written(embed, monkeypatch):
    monkeypatch.delenv(sub.REGISTRAR_ON_BEHALF_OF_ENV)
    coll = Coll(None)
    with pytest.raises(sub.RegistrarIdentityUnset):
        sub.upsert_weaviate_predicate_row(weaviate_client=Client(coll), **KW)
    assert coll.writes == [] and embed == []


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
    names = [p.name for p in c.created["properties"]]
    assert "embed_key" in names and "embed_served" in names


def test_l_an_old_collection_gets_embed_key_added_once():
    old = SchemaColl(["verb_iri", "search_text"])
    sub._ensure_predicate_collection(SchemaClient(old))
    assert old.added == ["embed_key", "embed_served"]
    keyed = SchemaColl(["verb_iri", "embed_key"])
    sub._ensure_predicate_collection(SchemaClient(keyed))
    assert keyed.added == ["embed_served"], "a collection that has the key gains only the new one"
    current = SchemaColl(["verb_iri", "embed_key", "embed_served"])
    sub._ensure_predicate_collection(SchemaClient(current))
    assert current.added == []


def test_t_a_presence_check_the_store_cannot_answer_raises_the_named_refusal(monkeypatch):
    """`has` could not say: that is the named refusal with the writer's outcome, never 'absent'."""
    monkeypatch.setenv(sub.REGISTRAR_ON_BEHALF_OF_ENV, "someone@example.test")

    class CannotSay(Coll):
        def exists(self, uuid):
            raise ValueError("the store could not say")

    with pytest.raises(sub.RegistrarStoreRefused) as refused:
        sub._predicate_row_exists(Client(CannotSay(None)), "row-1")
    assert refused.value.what == "predicate row check failed"
    assert refused.value.outcome == "failed", refused.value.outcome
    assert "the store could not say" in (refused.value.detail or "")
    assert refused.value.context == {"row_id": "row-1"}


def test_u_an_edge_count_the_graph_cannot_answer_raises_the_named_refusal(monkeypatch):
    import types

    answer = types.SimpleNamespace(outcome="unreachable", detail="the graph is away", rows=[])
    monkeypatch.setattr(
        sub, "_writer",
        lambda driver, family: types.SimpleNamespace(has_edges=lambda i, identity_filter: answer),
    )
    with pytest.raises(sub.RegistrarStoreRefused) as refused:
        sub._count(None, sub.PREDICATE_EDGE_FAMILY, None, None)
    assert refused.value.what == "edge count failed"
    assert refused.value.outcome == "unreachable"
    assert refused.value.detail == "the graph is away"


def _serve(monkeypatch, identity):
    """Make ``identity`` what this process last observed, under both names the registrar imports."""
    import importlib

    for name in ("agent_fleet.utils.embed", "utils.embed"):
        try:
            mod = importlib.import_module(name)
        except ImportError:
            continue
        monkeypatch.setattr(mod, "last_served_identity", lambda: identity)


def _stored_under(identity):
    return Obj({"embed_key": _key(), "embed_served": identity}, {VECTOR_SPACE: [1.0, 2.0]})


def test_v_a_registration_after_a_swap_logs_one_line_with_the_count(embed, monkeypatch, caplog):
    """The row was made under served-a; the process now observes served-b."""
    _serve(monkeypatch, ("served-b", 2))
    with caplog.at_level("WARNING"):
        _run(Coll(_stored_under("served-a|2")))
    lines = [r.getMessage() for r in caplog.records if "now serves" in r.getMessage()]
    assert len(embed) == 1 and len(lines) == 1
    # The served model now, then the one the rows were made under: the order is the meaning.
    assert "served-b|2, not served-a|2" in lines[0] and "re-embedded 1" in lines[0]


def test_v_control_no_swap_logs_no_line(embed, monkeypatch, caplog):
    """The same registration with the same served identity reuses the vector and says nothing."""
    _serve(monkeypatch, ("served-a", 2))
    with caplog.at_level("WARNING"):
        _run(Coll(_stored_under("served-a|2")))
    assert embed == [] and not [r for r in caplog.records if "now serves" in r.getMessage()]
