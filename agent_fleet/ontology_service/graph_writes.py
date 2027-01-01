"""Engine O's writes to the graph store, through the SDK's `JenaOntologyWriter`.

The writer asks for the capability itself, right before it writes, and passes the write to a record
first. A write that cannot be recorded is not made. Nothing here logs or returns what the store
answered beyond its status code: that text can repeat what was written.
"""
from __future__ import annotations

import re
import sys
from collections.abc import Callable, Sequence

from iagent_mesh.interfaces import Initiator, WriteRecord
from iagent_mesh.results import MeshResult
from iagent_mesh.writers.jena import JenaOntologyWriter

try:
    from write_address import value_sha8  # type: ignore[no-redef]
except ImportError:  # pragma: no cover - import path differs by runtime
    from agent_fleet.ontology_service.write_address import value_sha8

#: As `_jena_client` in main.py.
TIMEOUT_S = 5.0
#: Whom the writer writes as: always engine O, never a name from a request. "service" is the kind it asks
#: the capability for. The ask is made for the CALLER, and the record names the caller: see `write`.
_WRITER = Initiator(subject="svc:engine-o", kind="service")
_UPDATE_ENDPOINT = re.compile(r"(https?://[^/@?#\s]+(?:/[^/@?#\s]+)*)/([^/@?#\s]+)/update")


class NotGranted(Exception):
    """The authorizer said no to the writer's own ask, so nothing was sent to the store."""


class NotRecorded(Exception):
    """The write's record could not be written, so nothing was sent to the store."""


class WriteFailed(RuntimeError):
    """The store did not take the write. Names the outcome and the status code, never the answer."""

    def __init__(self, outcome: str, status_code: int | None) -> None:
        super().__init__(f"outcome={outcome} status={status_code}")
        self.status_code = status_code
        #: Read by `failure_text`: one of its reasons.
        self.failure_reason = "unreachable" if outcome == "unreachable" else "store_error"


def writer_address(endpoint: str) -> tuple[str, str] | None:
    """`(base_url, dataset)` for a declared `<base>/<dataset>/update`, or None for any other form. The
    SDK writer posts to exactly the address it was declared as."""
    m = _UPDATE_ENDPOINT.fullmatch(endpoint)
    return (m[1], m[2]) if m else None


def record_line(record: WriteRecord, caller: str) -> str:
    return (f"graph write operation={record.operation} capability={record.capability} "
            f"graph={record.graph} address_sha8={value_sha8(record.iri)} caller={caller}")


def print_record(line: str) -> None:
    """One line, straight to stderr. `logging` swallows a handler's failure, and this must raise it."""
    sys.stderr.write(line + "\n")
    sys.stderr.flush()


def _status_code(result: MeshResult) -> int | None:
    """The store's status code, or None when it did not answer. All that is read of the SDK's detail."""
    m = re.match(r"\S+ returned (\d{3}):", result.detail or "")
    return int(m[1]) if m else None


def write(
    address: tuple[str, str], auth: tuple[str, str] | None, *, caller: str, capability: str,
    granted: Callable[[], bool], graph: str, iri: str, triples: Sequence[str],
    predicates: Sequence[str] | None = None,
) -> None:
    """Append `triples`, or with `predicates` replace those properties of `iri`.

    `caller` is how the record names who asked for the write. `granted` answers for that caller. It is
    asked once; what it raises is raised from here, and a no is `NotGranted`.
    """
    stopped: list[Exception] = []
    stop = stopped.append  # the SDK turns what these raise into a sentence, so it is kept to raise below

    def ask(_identity: str, _capability: str) -> bool:
        try:
            allowed = granted()
        except Exception as exc:
            stop(exc)
            raise
        if allowed is not True:
            stop(NotGranted(capability))
        return allowed is True

    def record(entry: WriteRecord) -> None:
        try:
            print_record(record_line(entry, caller))
        except Exception:
            stop(NotRecorded())
            raise

    base_url, dataset = address
    operation = "ontology.append" if predicates is None else "ontology.replace_properties"
    writer = JenaOntologyWriter(
        base_url=base_url, dataset=dataset, auth=auth, timeout=TIMEOUT_S,
        service_capabilities={operation: capability}, capability_granted=ask, record_write=record)
    if predicates is None:
        result = writer.append(_WRITER, graph=graph, iri=iri, triples=triples)
    else:
        result = writer.replace_properties(
            _WRITER, graph=graph, iri=iri, predicates=predicates, triples=triples)
    if stopped:
        raise stopped[0]
    if result.outcome != "written":
        raise WriteFailed(result.outcome, _status_code(result))
