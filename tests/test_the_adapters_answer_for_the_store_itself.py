"""SDK 0.9.30 added, and 0.9.31 gave their outcomes, three operations to the store protocols. Each fleet adapter implements them
for real: none refuses, and none silently does nothing.

- `store_answers()` on `MeshGraph` and `MeshVectors`: a probe with no initiator that never
  raises and answers only `answered` or `unreachable`, with one acknowledgement row.
- `close()` on both: never raises, and a second call does nothing.
- `MeshVectors.fields(initiator, collection=...)`: the properties a collection declares.

Every arm that asserts "did not ask" or "did not raise" has a control beside it that asks or
raises, so a double that could not have failed is not what passes.
"""
from __future__ import annotations

import enum
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[1]
if str(_REPO) not in sys.path:
    sys.path.insert(0, str(_REPO))

from iagent_mesh import VectorField  # noqa: E402
from iagent_mesh.interfaces import (  # noqa: E402
    Initiator,
    MeshGraph,
    MeshVectors,
    ServiceIdentityRefused,
)

from agent_fleet.ontology_service.mesh_graph import Neo4jGraph  # noqa: E402
from agent_fleet.utils.mesh_vectors import _NOT_ASKED as _NOT_ASKED_NAMES  # noqa: E402
from agent_fleet.utils.mesh_vectors import WeaviateVectors  # noqa: E402

PERSON = Initiator(subject="alice@example.com", kind="person")
SERVICE = Initiator(subject="svc:indexer", kind="service")


class _Boom(RuntimeError):
    pass


# ── the doubles ──────────────────────────────────────────────────────────────────────────────


class _Driver:
    def __init__(self, *, verify_raises=False, close_raises=False):
        self.verified = 0
        self.closed = 0
        self._verify_raises, self._close_raises = verify_raises, close_raises

    def verify_connectivity(self):
        self.verified += 1
        if self._verify_raises:
            raise _Boom("bolt refused")

    def close(self):
        self.closed += 1
        if self._close_raises:
            raise _Boom("pool already gone")


class _Type(enum.Enum):
    TEXT = "text"
    TEXT_ARRAY = "text[]"


class _Prop:
    def __init__(self, name, data_type):
        self.name, self.data_type = name, data_type


class _Collections:
    def __init__(self, c: _Client):
        self._c = c

    def exists(self, name):
        self._c.exists_asked.append(name)
        if self._c.exists_raises:
            raise self._c.exists_raises("no route to store")
        return self._c.present

    def get(self, name):
        client = self._c

        class _Config:
            def get(self):
                client.config_read.append(name)
                if client.config_raises:
                    kind = _Boom if client.config_raises is True else client.config_raises
                    raise kind("schema read refused")
                return type("C", (), {"properties": client.props})

        return type("H", (), {"config": _Config()})


class _Client:
    def __init__(self, *, ready=True, ready_raises=False, close_raises=False, present=True,
                 props=(), exists_raises=None, config_raises=False):
        self.ready, self.ready_raises, self.close_raises = ready, ready_raises, close_raises
        self.present, self.props = present, props
        self.exists_raises, self.config_raises = exists_raises, config_raises
        self.ready_asked = 0
        self.closed = 0
        self.exists_asked: list[str] = []
        self.config_read: list[str] = []
        self.collections = _Collections(self)

    def is_ready(self):
        self.ready_asked += 1
        if self.ready_raises:
            raise _Boom("connection reset")
        return self.ready

    def close(self):
        self.closed += 1
        if self.close_raises:
            raise _Boom("already closed")


def _graph(driver, report=None) -> Neo4jGraph:
    return Neo4jGraph(driver=driver, report=report)


def _vectors(client, report=None) -> WeaviateVectors:
    return WeaviateVectors(client=client, embed=lambda _t: None, filters=object(),
                           metadata=lambda **_k: None, report=report)


def _graph_case(**kw):
    d = _Driver(verify_raises=kw.get("probe_raises", False), close_raises=kw.get("close_raises", False))
    return d, (lambda report=None: _graph(d, report)), (lambda: d.verified), (lambda: d.closed)


def _vectors_case(**kw):
    c = _Client(ready_raises=kw.get("probe_raises", False), close_raises=kw.get("close_raises", False))
    return c, (lambda report=None: _vectors(c, report)), (lambda: c.ready_asked), (lambda: c.closed)


_CASES = pytest.mark.parametrize("case", [_graph_case, _vectors_case], ids=["graph", "vectors"])
_NO_STORE = pytest.mark.parametrize(
    "build", [lambda: _graph(None), lambda: _vectors(None)], ids=["graph", "vectors"])


# ── the protocols are satisfied whole ────────────────────────────────────────────────────────


def test_BOTH_ADAPTERS_SATISFY_THE_PINNED_PROTOCOLS():
    assert isinstance(_graph(_Driver()), MeshGraph)
    assert isinstance(_vectors(_Client()), MeshVectors)
    for proto, names in ((MeshGraph, ("store_answers", "close")),
                         (MeshVectors, ("store_answers", "close", "fields"))):
        for name in names:
            assert callable(getattr(proto, name)), f"the pinned SDK's {proto.__name__} has no {name}"


# ── store_answers ────────────────────────────────────────────────────────────────────────────


@_CASES
def test_store_answers_ASKS_THE_STORE_AND_ANSWERS_WITH_ONE_ACKNOWLEDGEMENT_ROW(case):
    _store, build, asked, _closed = case()
    r = build().store_answers()
    assert (r.outcome, list(r.rows)) == ("answered", [{"answers": True}])
    assert asked() == 1, "answered without asking the store"


@_CASES
def test_store_answers_A_RAISING_PROBE_IS_unreachable_AND_DOES_NOT_RAISE(case):
    _store, build, asked, _closed = case(probe_raises=True)
    r = build().store_answers()  # a raise here is the defect
    assert asked() == 1  # CONTROL: the probe ran and raised inside
    assert (r.outcome, tuple(r.rows)) == ("unreachable", ())
    assert "_Boom" in r.detail


def test_store_answers_A_STORE_THAT_SAYS_NOT_READY_IS_unreachable():
    c = _Client(ready=False)
    r = _vectors(c).store_answers()
    assert c.ready_asked == 1
    assert (r.outcome, tuple(r.rows)) == ("unreachable", ())


@_NO_STORE
def test_store_answers_WITH_NO_STORE_CONFIGURED_IS_unreachable(build):
    r = build().store_answers()
    assert (r.outcome, tuple(r.rows)) == ("unreachable", ())
    assert "configured" in r.detail


# ── close ────────────────────────────────────────────────────────────────────────────────────


@_CASES
def test_close_CLOSES_THE_STORE_ONCE_HOWEVER_OFTEN_IT_IS_CALLED(case):
    _store, build, _asked, closed = case()
    impl = build()
    assert closed() == 0
    assert impl.close() is None
    assert closed() == 1, "close() did nothing"
    impl.close()
    assert closed() == 1, "a second close() reached the store again"


@_CASES
def test_close_A_RAISING_STORE_IS_REPORTED_NOT_RAISED(case):
    said: list[str] = []
    _store, build, _asked, closed = case(close_raises=True)
    build(said.append).close()  # a raise here is the defect
    assert closed() == 1  # CONTROL: the store's close ran and raised inside
    assert len(said) == 1 and "_Boom" in said[0]


@_NO_STORE
def test_close_WITH_NO_STORE_CONFIGURED_DOES_NOT_RAISE(build):
    impl = build()
    impl.close()
    impl.close()


@_CASES
def test_store_answers_AFTER_close_IS_unreachable_WITHOUT_ASKING(case):
    _store, build, asked, _closed = case()
    impl = build()
    assert impl.store_answers().outcome == "answered"  # CONTROL: it answers before the close
    impl.close()
    r = impl.store_answers()
    assert r.outcome == "unreachable" and "closed" in r.detail
    assert asked() == 1, "a closed instance probed its store again"


# ── fields ───────────────────────────────────────────────────────────────────────────────────


def test_fields_ROWS_ARE_VectorField_WITH_THE_STORES_OWN_TYPE_NAME():
    c = _Client(props=[_Prop("site", _Type.TEXT), _Prop("tags", _Type.TEXT_ARRAY),
                       _Prop("raw", "blob")])
    r = _vectors(c).fields(PERSON, collection="DocumentChunks")
    assert r.outcome == "answered"
    assert list(r.rows) == [
        VectorField(name="site", data_type="TEXT"),
        VectorField(name="tags", data_type="TEXT_ARRAY"),
        VectorField(name="raw", data_type="blob"),
    ]
    assert c.config_read == ["DocumentChunks"] == c.exists_asked


def test_fields_A_COLLECTION_WITH_NO_PROPERTIES_IS_empty():
    c = _Client(props=[])
    r = _vectors(c).fields(PERSON, collection="Fresh")
    assert c.config_read == ["Fresh"]  # CONTROL: it is there, and its configuration was read
    assert (r.outcome, tuple(r.rows)) == ("empty", ())


def test_fields_AN_ABSENT_COLLECTION_IS_failed_NAMES_IT_AND_NEVER_READS_ITS_CONFIGURATION():
    c = _Client(present=False, props=[_Prop("site", _Type.TEXT)])
    r = _vectors(c).fields(PERSON, collection="Nope")
    assert c.exists_asked == ["Nope"]
    assert r.outcome == "failed" and r.detail == "fields(Nope): no such collection"
    assert c.config_read == []


def _named(name: str) -> type:
    """Stands for the vector client's own class, which the adapter knows by NAME."""
    return type(name, (Exception,), {})


#: The names the adapter sorts by, WRITTEN HERE and not read from the adapter: a name dropped
#: there leaves its case here coming back `failed`. The two built-ins are matched by type.
_NAMES = ("WeaviateClosedClientError", "WeaviateConnectionError", "WeaviateGRPCUnavailableError",
          "WeaviateStartUpError", "WeaviateTimeoutError")
#: The HTTP library's own two, which the vector client re-raises raw (see the adapter's comment).
_HTTP_NAMES = ("ConnectTimeout", "PoolTimeout")
_COULD_NOT_BE_ASKED = [*(_named(n) for n in (*_NAMES, *_HTTP_NAMES)),
                       ConnectionRefusedError, TimeoutError]


def test_EVERY_NAME_THE_ADAPTER_SORTS_BY_HAS_A_CASE_HERE():
    """A name added to the adapter's set, or taken from it, must change the cases above too."""
    assert set(_NOT_ASKED_NAMES) == {*_NAMES, *_HTTP_NAMES}


@pytest.mark.parametrize("raised", _COULD_NOT_BE_ASKED, ids=lambda c: c.__name__)
@pytest.mark.parametrize("method", ["fields", "collection_present"])
def test_A_STORE_THAT_COULD_NOT_BE_ASKED_IS_unreachable(method, raised):
    r = getattr(_vectors(_Client(exists_raises=raised)), method)(PERSON, collection="DocumentChunks")
    assert r.outcome == "unreachable" and "no route to store" in r.detail


@pytest.mark.parametrize("method", ["fields", "collection_present"])
def test_A_STORE_THAT_WAS_ASKED_AND_RAISED_IS_failed(method):
    r = getattr(_vectors(_Client(exists_raises=_Boom)), method)(PERSON, collection="DocumentChunks")
    assert r.outcome == "failed" and "no route to store" in r.detail


@pytest.mark.parametrize("method", ["fields", "collection_present"])
def test_A_READ_WITH_NO_STORE_CONFIGURED_IS_unreachable_AND_SAYS_SO(method):
    r = getattr(_vectors(None), method)(PERSON, collection="DocumentChunks")
    assert r.outcome == "unreachable" and "no Weaviate client is configured" in r.detail


def test_A_GRAPH_READ_AFTER_close_IS_unreachable_WITHOUT_ASKING():
    """A closed driver raises on a read, and any raise in a read is `failed`. It could not be
    asked, so the adapter answers before it reaches the driver."""
    class _Asked(_Driver):
        sessions = 0

        def session(self):
            self.sessions += 1
            raise _Boom("driver closed")

    driver = _Asked()
    graph = _graph(driver)
    assert graph._read("probe", "RETURN 1").outcome == "failed"  # the control: open, it asks
    graph.close()
    r = graph._read("probe", "RETURN 1")
    assert r.outcome == "unreachable" and "closed" in r.detail and driver.sessions == 1


def test_THE_NAMES_THE_ADAPTER_SORTS_BY_ARE_THE_VECTOR_CLIENTS_OWN():
    """The adapter knows the client's exceptions by name, and a name that the client does not
    have would sort nothing. Skips where the client is not installed."""
    exceptions = pytest.importorskip("weaviate.exceptions")
    from agent_fleet.utils.mesh_vectors import _NOT_ASKED

    theirs = _NOT_ASKED - set(_HTTP_NAMES)
    missing = sorted(n for n in theirs if not isinstance(getattr(exceptions, n, None), type))
    assert not missing, f"the vector client has no exception named {missing}"


def test_THE_TWO_HTTP_NAMES_ARE_THE_HTTP_LIBRARYS_OWN_AND_NOT_BUILT_IN_TIMEOUTS():
    """The two raw transport errors are matched by name, so the names must be real ones; and
    they must NOT be built-in timeouts, or the name match would be doing nothing."""
    httpx = pytest.importorskip("httpx")
    for name in _HTTP_NAMES:
        cls = getattr(httpx, name, None)
        assert isinstance(cls, type), f"the HTTP library has no exception named {name}"
        assert not issubclass(cls, (ConnectionError, TimeoutError))


def _status(code: int, name: str = "UnexpectedStatusCodeError") -> type:
    """Stands for the vector client's status error: known by NAME, read by `status_code`."""
    return type(name, (Exception,), {"status_code": code})


#: WRITTEN HERE and not read from the adapter, like the names above.
_GATEWAY = (502, 503, 504)
_THE_STORES_OWN = (400, 401, 403, 404, 422, 429, 500, 501, 505)


@pytest.mark.parametrize("code", _GATEWAY)
@pytest.mark.parametrize("method", ["fields", "collection_present"])
def test_A_GATEWAY_THAT_DID_NOT_REACH_THE_STORE_IS_unreachable(method, code):
    c = _Client(exists_raises=_status(code))
    r = getattr(_vectors(c), method)(PERSON, collection="DocumentChunks")
    assert r.outcome == "unreachable" and "no route to store" in r.detail


@pytest.mark.parametrize("code", _THE_STORES_OWN)
@pytest.mark.parametrize("method", ["fields", "collection_present"])
def test_ANY_OTHER_STATUS_IS_THE_STORES_OWN_ANSWER_AND_IS_failed(method, code):
    c = _Client(exists_raises=_status(code))
    r = getattr(_vectors(c), method)(PERSON, collection="DocumentChunks")
    assert r.outcome == "failed"


def test_THE_ADAPTER_SORTS_EXACTLY_THE_THREE_GATEWAY_STATUSES():
    from agent_fleet.utils.mesh_vectors import _GATEWAY_STATUSES

    assert set(_GATEWAY_STATUSES) == set(_GATEWAY)


@pytest.mark.parametrize("method", ["fields", "collection_present"])
def test_A_GATEWAY_STATUS_ON_SOME_OTHER_ERROR_IS_NOT_READ(method):
    """Only the client's status error is read for its status. Another exception that happens
    to carry `status_code = 503` was raised by something the adapter does not know."""
    c = _Client(exists_raises=_status(503, name="SomethingElseError"))
    assert getattr(_vectors(c), method)(PERSON, collection="DocumentChunks").outcome == "failed"


@pytest.mark.parametrize("method", ["fields", "collection_present"])
def test_A_STATUS_ERROR_WITH_NO_READABLE_STATUS_IS_failed(method):
    c = _Client(exists_raises=_status("503"))
    assert getattr(_vectors(c), method)(PERSON, collection="DocumentChunks").outcome == "failed"


@pytest.mark.parametrize("code", _GATEWAY)
def test_fields_A_GATEWAY_STATUS_ON_THE_CONFIGURATION_READ_IS_unreachable(code):
    c = _Client(config_raises=_status(code), props=[_Prop("site", _Type.TEXT)])
    r = _vectors(c).fields(PERSON, collection="DocumentChunks")
    assert c.config_read == ["DocumentChunks"]  # CONTROL: the read was made and raised
    assert r.outcome == "unreachable"


def test_THE_STATUS_ERROR_IS_THE_VECTOR_CLIENTS_OWN_AND_CARRIES_ITS_STATUS_AS_AN_INT():
    """The adapter knows the status error by name and reads `status_code` from it. Both must be
    what the real client has. Skips where the client is not installed."""
    exceptions = pytest.importorskip("weaviate.exceptions")
    httpx = pytest.importorskip("httpx")
    from agent_fleet.utils.mesh_vectors import _STATUS_ERROR, _could_not_be_asked

    cls = getattr(exceptions, _STATUS_ERROR, None)
    assert isinstance(cls, type), f"the vector client has no exception named {_STATUS_ERROR}"
    assert not issubclass(cls, (ConnectionError, TimeoutError))
    for code, expected in ((503, True), (500, False)):
        exc = cls("collection exists", httpx.Response(code))
        assert exc.status_code == code and isinstance(exc.status_code, int)
        assert _could_not_be_asked(exc) is expected


def test_fields_A_CONFIGURATION_READ_THAT_RAISES_IS_failed():
    c = _Client(config_raises=True, props=[_Prop("site", _Type.TEXT)])
    r = _vectors(c).fields(PERSON, collection="DocumentChunks")
    assert c.config_read == ["DocumentChunks"]  # CONTROL: the read was made and raised
    assert r.outcome == "failed" and "_Boom" in r.detail


@pytest.mark.parametrize("raised", _COULD_NOT_BE_ASKED, ids=lambda c: c.__name__)
def test_fields_A_STORE_LOST_BETWEEN_exists_AND_THE_CONFIGURATION_READ_IS_unreachable(raised):
    c = _Client(config_raises=raised, props=[_Prop("site", _Type.TEXT)])
    r = _vectors(c).fields(PERSON, collection="DocumentChunks")
    assert c.exists_asked == ["DocumentChunks"] and c.config_read == ["DocumentChunks"]  # CONTROL
    assert r.outcome == "unreachable" and "schema read refused" in r.detail


def test_fields_REFUSES_A_SERVICE_IDENTITY_BEFORE_ASKING_THE_STORE():
    c = _Client(props=[_Prop("site", _Type.TEXT)])
    with pytest.raises(ServiceIdentityRefused):
        _vectors(c).fields(SERVICE, collection="DocumentChunks")
    assert c.exists_asked == [] == c.config_read
    assert _vectors(c).fields(PERSON, collection="DocumentChunks").outcome == "answered"  # CONTROL
