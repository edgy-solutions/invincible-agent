"""Engine E's filter list for the manual search is read through the SDK's `MeshVectors.fields`.

The list goes into the prompt: which metadata properties `search_manual_text` may filter by. It was
read off the Weaviate driver; it is now read on the caller's behalf through the fleet's reader.

A list that is read is the same text, character for character: `_before` below is the replaced
function, kept here as the control. Three things differ, all where there was no list to give or
nobody to give it to, and each has its test:

  1. a request that names no caller gets no list (the reader takes a person);
  2. a list that cannot be read says so without the store's own message, in the prompt and in the log;
  3. a collection that is missing is that same case, found by asking first.
"""
from __future__ import annotations

import logging
import re
import types

import pytest
from weaviate.exceptions import WeaviateConnectionError

from tests.test_engine_e_sends_a_bounded_prompt import (  # noqa: F401 -- `engine` is a fixture
    ANSWER,
    _engine,
    _model,
    _Past,
    engine,
)

MANUAL = "DocumentChunks"
PERSON = "a@x"


class _Store:
    """The two driver calls either version makes, over one collection's properties."""

    def __init__(self, props=(), *, present=True, raises=None):
        self.props, self.present, self.raises, self.asked = props, present, raises, []
        self.collections = self

    def exists(self, name):
        self.asked.append(("exists", name))
        if self.raises:
            raise self.raises
        return self.present

    def get(self, name):
        def config():
            self.asked.append(("config", name))
            if self.raises:
                raise self.raises
            if not self.present:
                raise RuntimeError("no such class SECRET-HOST")
            return types.SimpleNamespace(properties=self.props)

        return types.SimpleNamespace(config=types.SimpleNamespace(get=config))


def _before(weaviate_client, collection_name):
    """The function this replaced, as it stood."""
    try:
        config = weaviate_client.collections.get(collection_name).config.get()
        properties = []
        for prop in config.properties:
            properties.append(f"- {prop.name} (Type: {prop.data_type.name})")
        return f"Available Metadata Filters for {collection_name}:\n" + "\n".join(properties)
    except Exception as e:  # noqa: BLE001
        return f"Could not fetch Weaviate schema: {e!s}"


def _every_type():
    from weaviate.classes.config import DataType

    return [types.SimpleNamespace(name=f"p{i}", data_type=t) for i, t in enumerate(DataType)]


@pytest.fixture
def real():
    """The engine's own function, taken before the prompt harness replaces it."""
    return _engine().fetch_weaviate_schema


@pytest.mark.parametrize("some", [slice(None), slice(1), slice(0)], ids=["every-type", "one", "none"])
def test_a_list_that_is_read_is_the_same_text(real, some):
    props = _every_type()[some]
    got = real(_Store(props), MANUAL, PERSON)
    assert got == _before(_Store(props), MANUAL)
    assert got.startswith(f"Available Metadata Filters for {MANUAL}:\n")
    assert got.count("\n- ") == len(props)


def test_the_read_is_made_as_the_caller_and_the_caller_cannot_be_left_out(real, monkeypatch):
    """The store's answer is the same whoever asks, so who asked has to be looked at here."""
    asked_as, fields = [], real.__globals__["WeaviateVectors"].fields

    def _fields(self, initiator, **kw):
        asked_as.append((initiator.subject, initiator.kind))
        return fields(self, initiator, **kw)

    monkeypatch.setattr(real.__globals__["WeaviateVectors"], "fields", _fields)
    real(_Store(_every_type()), MANUAL, PERSON)
    assert asked_as == [(PERSON, "person")]
    with pytest.raises(TypeError):
        real(_Store(), MANUAL)


@pytest.mark.parametrize("nobody", ["", "  "])
def test_a_request_that_names_no_caller_gets_no_list_and_no_read(real, nobody):
    store = _Store(_every_type())
    assert real(store, MANUAL, nobody) == "Could not fetch Weaviate schema: the request names no caller"
    assert store.asked == []


@pytest.mark.parametrize("store, why, outcome", [
    (_Store(present=False), "could not give the list", "failed"),
    (_Store(raises=RuntimeError("SECRET-HOST said no")), "could not give the list", "failed"),
    (_Store(raises=WeaviateConnectionError("SECRET-HOST refused")), "did not answer", "unreachable"),
    (None, "did not answer", "unreachable"),
], ids=["missing", "raised", "unreachable", "no-client"])
def test_a_list_that_cannot_be_read_says_so_without_the_stores_message(real, caplog, store, why, outcome):
    with caplog.at_level(logging.WARNING):
        got = real(store, MANUAL, PERSON)
    assert got == f"Could not fetch Weaviate schema: the store {why}"
    assert _before(store, MANUAL).startswith("Could not fetch Weaviate schema: ")   # as it opened before
    (line,) = [r.getMessage() for r in caplog.records if "filter fields" in r.getMessage()]
    assert re.fullmatch(rf"the manual's filter fields could not be read: outcome={outcome} "
                        rf"collection={MANUAL} sha=[0-9a-f]{{8}}", line)


def test_the_logs_hash_tells_one_failure_from_another(real, caplog):
    for said in ("one", "one", "two"):
        real(_Store(raises=RuntimeError(said)), MANUAL, PERSON)
    shas = [r.getMessage()[-8:] for r in caplog.records if "filter fields" in r.getMessage()]
    assert shas[0] == shas[1] != shas[2]


def test_the_list_reaches_the_prompt_for_the_caller_the_request_names(real, engine, monkeypatch):  # noqa: F811
    store = _Store(_every_type()[:1])
    monkeypatch.setattr(engine.e, "fetch_weaviate_schema", real)
    monkeypatch.setattr(engine.e, "get_weaviate_client", lambda: store)

    named, unnamed = _model([ANSWER]), _model([ANSWER])
    with pytest.raises(_Past):
        engine.run(named)
    assert engine.ctx.values["fetch-weaviate-schema"] == _before(store, MANUAL)
    assert "- p0 (Type: " in named.sent[0]

    with pytest.raises(_Past):
        engine.run(unnamed, user_email="")
    assert "- p0 (Type: " not in unnamed.sent[0]
    assert "the request names no caller" in unnamed.sent[0]
