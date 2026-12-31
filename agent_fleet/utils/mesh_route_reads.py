"""`Neo4jRouteReads`: the SDK's `MeshGraphRouteReads` over Neo4j.

Route code uses it to look up, order, page and walk instance data. Every entity is checked against
the person who asked before anything is ordered, counted, cut or followed.

The module imports the SDK and the standard library only, so an engine image that carries
`agent_fleet/utils` can import it. The driver, the gates, the audit sink and the cursor key are
passed in.

**There is no default gate.** The owner declares each label it reads together with the property that
names an entity and the function that decides who may read it, and one gate over the labels
themselves. A node is returned only when every label it carries is declared, the person may read
that label, and that label's gate passes the node. One label that fails hides it.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any, Literal

from iagent_mesh.interfaces import (
    ROUTE_READ_OPERATIONS,
    ClosureStep,
    CountedPage,
    CursorRefused,
    EntityFields,
    EntityIdentity,
    Initiator,
    NeighbourCheck,
    RedactionRecord,
    RoutePage,
)
from iagent_mesh.results import MeshResult

FIND, CLOSURE, HAS_NEIGHBOURS, NEIGHBOURS = ROUTE_READ_OPERATIONS

#: Given the person and some identities of one label, returns the ones the person may read. The
#: label gate has the same shape and is given labels instead.
Gate = Callable[[Initiator, Sequence[str]], Collection[str]]

#: Names go into the Cypher text, where a parameter cannot stand, so only plain ones are accepted.
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

#: A cursor is the offset (4 bytes) and its HMAC-SHA256 (32 bytes), in URL-safe base64.
_OFFSET_BYTES = 4
_MIN_CURSOR_KEY_BYTES = 32


@dataclass(frozen=True)
class RouteEntity:
    """One label the adapter may read: the property that names an entity, and its gate."""

    key: str
    may_read: Gate


@dataclass
class _Node:
    """A node the store returned. `names` maps each declared label it has to its identity there.
    It is empty when the node cannot be put to a gate, which hides it."""

    eid: str
    names: dict[str, str]
    sort_value: Any = None
    asked: str | None = None
    fields: Mapping[str, Any] = field(default_factory=dict)

    @property
    def label(self) -> str:
        return next(iter(self.names))

    @property
    def uri(self) -> str:
        return self.names[self.label]


@dataclass
class Call:
    """One read by one person: the labels they may read, and the nodes it gated out. A node counts
    once, however often the read met it."""

    labels: frozenset[str]
    withheld: set[str] = field(default_factory=set)


def one_read(
    driver: Any, audit: Callable[[RedactionRecord], None], who: Initiator, op: str,
    read: Callable[[Any, Call], MeshResult],
    *,
    label_gate: Gate, declared: Collection[str], needs: Collection[str] = (),
    if_refused: MeshResult | None = None,
) -> MeshResult:
    """Ask which declared labels the person may read, run `read` in one read-only transaction, and
    record how many nodes it gated out.

    The label gate is asked first, about every declared label, so what it is asked never depends on
    what the store holds. If it raises, the read is `failed` and the store is never asked: during an
    authorizer outage an identity that exists and one that does not answer the same. The store is
    also never asked when the person may read no declared label, or not every one the read `needs`.
    The answer is then `if_refused`, by default `empty`.

    Every read that ended is recorded, with a count of 0 when nothing was gated out. If the sink
    were called only for a hidden node, then during its outage a hidden node would answer `failed`
    and an absent one `empty`, which would tell the person that the hidden one exists.

    `unreachable` means no transaction could be opened. Anything else that raises is `failed`, a
    gate or an audit sink included, so neither can let an answer through. The detail names only the
    exception's type: its text could quote an identity that was hidden.
    """
    if driver is None:
        return MeshResult.unreachable(f"{op}: no Neo4j driver is configured")
    ends = MeshResult.failed
    try:
        call = Call(labels=frozenset(label_gate(who, sorted(declared))) & frozenset(declared))
        if call.labels and call.labels.issuperset(needs):
            ends = MeshResult.unreachable
            with (driver.session(default_access_mode="READ") as session,
                  session.begin_transaction() as tx):
                ends = MeshResult.failed
                result = read(tx, call)
        else:
            result = MeshResult.empty() if if_refused is None else if_refused
        audit(RedactionRecord(subject=who.subject, operation=op,
                              redacted_count=len(call.withheld)))
        return result
    except Exception as exc:  # noqa: BLE001 (whatever the store, a gate or the sink raises)
        return ends(f"{op}: {type(exc).__name__}")


class Neo4jRouteReads:
    """`MeshGraphRouteReads` over an injected Neo4j driver."""

    MODES: tuple[str, ...] = ()

    def __init__(
        self,
        *,
        driver: Any,
        entities: Mapping[str, RouteEntity],
        label_gate: Gate,
        audit: Callable[[RedactionRecord], None],
        cursor_key: bytes,
        result_cap: int,
        match_properties: Mapping[str, Sequence[str]],
        order_properties: Mapping[str, Sequence[str]],
        closure_depths: Mapping[str, int],
        field_properties: Mapping[str, Sequence[str]] = MappingProxyType({}),
    ) -> None:
        """`label_gate` says which of the declared labels the person may read. Every read asks it
        first, so it has to put a real question to the authorizer the other gates use. One that
        answers by itself would let an authorizer outage show which identities exist.

        `field_properties` names, for each label, the properties `neighbours` may return. With
        none declared it returns identities only.

        `cursor_key` signs cursors. Processes that serve each other's cursors need the same key.
        A key made at start-up is enough for one process, whose cursors then end with it."""
        if not entities:
            raise ValueError("entities: declare at least one label")
        if len(cursor_key) < _MIN_CURSOR_KEY_BYTES:
            raise ValueError(f"cursor_key: needs at least {_MIN_CURSOR_KEY_BYTES} bytes")
        if not _positive_int(result_cap):
            raise ValueError("result_cap: must be an int of 1 or more")
        for name, declared in (("match_properties", match_properties),
                               ("order_properties", order_properties),
                               ("field_properties", field_properties)):
            unknown = sorted(set(declared) - set(entities))
            if unknown:
                raise ValueError(f"{name}: no entity is declared for {unknown}")
        for relationship, depth in closure_depths.items():
            if not _positive_int(depth):
                raise ValueError(f"closure_depths: {relationship!r} must be an int of 1 or more")
        for name in (*entities, *(e.key for e in entities.values()), *closure_depths,
                     *(p for ps in match_properties.values() for p in ps),
                     *(p for ps in order_properties.values() for p in ps),
                     *(p for ps in field_properties.values() for p in ps)):
            if not _NAME.fullmatch(name):
                raise ValueError(f"{name!r} is not a plain label, property or relationship name")

        self.RESULT_CAP = result_cap
        self.MATCH_PROPERTIES = MappingProxyType(
            {k: tuple(v) for k, v in match_properties.items()})
        self.ORDER_PROPERTIES = MappingProxyType(
            {k: tuple(v) for k, v in order_properties.items()})
        self.FIELD_PROPERTIES = MappingProxyType(
            {k: tuple(v) for k, v in field_properties.items()})
        self.CLOSURE_DEPTHS = MappingProxyType(dict(closure_depths))
        self._driver = driver
        self._entities = dict(entities)
        self._label_gate = label_gate
        self._audit = audit
        self._cursor_key = bytes(cursor_key)
        self._keys = ", ".join(f".{k}" for k in sorted({e.key for e in entities.values()}))

    # ── the four reads ──────────────────────────────────────────────────────────────────────

    def find(
        self,
        initiator: Initiator,
        *,
        label: str,
        equals: Mapping[str, object] = MappingProxyType({}),
        absent: Sequence[str] = (),
        order_by: str | None = None,
        descending: bool = False,
        cursor: str | None = None,
    ) -> MeshResult:
        """See the SDK. A `label` that was not declared raises `ValueError`: it has no gate, and
        `empty` would hide the mistake.

        Every match is read and gated before the first page is cut, so match on something narrow.
        """
        initiator.require_person(FIND)
        if label not in self._entities:
            raise ValueError(f"{label!r} is not a label find may read")
        if isinstance(absent, str):
            raise ValueError(  # noqa: TRY004 (the SDK's error for a bad argument)
                "absent is one string; pass a sequence of property names")
        both = sorted(set(equals) & set(absent))
        if both:
            raise ValueError(f"{both} cannot be both equal to a value and absent")
        for name in (*equals, *absent):
            if name not in self.MATCH_PROPERTIES.get(label, ()):
                raise ValueError(f"{name!r} is not a property of {label!r} that find may match on")
        if order_by is not None and order_by not in self.ORDER_PROPERTIES.get(label, ()):
            raise ValueError(f"{order_by!r} is not a property of {label!r} that find may order by")
        wanted = dict(equals)
        missing = sorted(set(absent))
        query = [label, wanted, missing, order_by, bool(descending)]
        offset = self._resume(initiator, FIND, query, cursor)

        where = " AND ".join([*(f"n.{name} = $equals.{name}" for name in sorted(wanted)),
                              *(f"n.{name} IS NULL" for name in missing)])
        cypher = (
            f"MATCH (n:{label}) "
            + (f"WHERE {where} " if where else "")
            + f"RETURN {self._node('n')}, {f'n.{order_by}' if order_by else 'null'} AS sort_value"
        )

        def read(tx: Any, call: Call) -> MeshResult:
            passed = self._gate(initiator, self._nodes(tx, cypher, equals=wanted), call)
            uris = dict.fromkeys(n.names[label] for n in _ordered(passed, label, descending))
            return self._page(initiator, FIND, query, offset,
                              [EntityIdentity(uri=u, label=label) for u in uris])

        return self._answer(initiator, FIND, read, needs=[label])

    def closure(
        self,
        initiator: Initiator,
        *,
        from_identity: str,
        relationship: str,
        cursor: str | None = None,
    ) -> MeshResult:
        """See the SDK. One query per hop, and only nodes that passed the gate are walked from."""
        initiator.require_person(CLOSURE)
        if relationship not in self.CLOSURE_DEPTHS:
            raise ValueError(f"{relationship!r} has no declared closure depth")
        query = [from_identity, relationship]
        offset = self._resume(initiator, CLOSURE, query, cursor)

        cypher = (
            f"MATCH (n)-[:{relationship}]->(m) WHERE elementId(n) IN $eids "
            f"RETURN DISTINCT elementId(n) AS source, {self._node('m')}"
        )

        def read(tx: Any, call: Call) -> MeshResult:
            starts = self._starts(tx, initiator, [from_identity], call)
            frontier = {eid: from_identity for eid in starts.get(from_identity, ())}
            seen = set(frontier)  # every node with the start's identity, so it is never a step
            steps: dict[str, ClosureStep] = {}
            for hops in range(1, self.CLOSURE_DEPTHS[relationship] + 1):
                if not frontier:
                    break
                met: dict[str, _Node] = {}
                via: dict[str, str] = {}
                for source, node in self._edges(tx, cypher, eids=sorted(frontier)):
                    if node.eid in seen:
                        continue
                    met[node.eid] = node
                    came_from = frontier[source]
                    via[node.eid] = min(via.get(node.eid, came_from), came_from)
                seen.update(met)
                frontier = {}
                for node in sorted(self._gate(initiator, met.values(), call),
                                   key=lambda n: (n.uri, via[n.eid])):
                    frontier[node.eid] = node.uri
                    if node.uri not in steps:
                        steps[node.uri] = ClosureStep(uri=node.uri, label=node.label, hops=hops,
                                                      via=via[node.eid])
            return self._page(initiator, CLOSURE, query, offset,
                              sorted(steps.values(), key=lambda s: (s.hops, s.uri)))

        return self._answer(initiator, CLOSURE, read)

    def has_neighbours(
        self,
        initiator: Initiator,
        *,
        from_identities: Sequence[str],
        relationship: str | None = None,
        to_label: str | None = None,
    ) -> MeshResult:
        """See the SDK. The neighbours of a hidden start are never read."""
        initiator.require_person(HAS_NEIGHBOURS)
        if isinstance(from_identities, str):
            raise ValueError(  # noqa: TRY004 (the SDK's error for a bad batch)
                "from_identities is one string; pass a sequence of identities")
        if not from_identities:
            raise ValueError("has_neighbours needs at least one start")
        if len(from_identities) > self.RESULT_CAP:
            raise ValueError(
                f"{len(from_identities)} starts is more than RESULT_CAP ({self.RESULT_CAP})")
        asked = list(dict.fromkeys(from_identities))

        cypher = (
            "MATCH (n)-[r]->(m) WHERE elementId(n) IN $eids "
            "AND ($relationship IS NULL OR type(r) = $relationship) "
            "AND ($to_label IS NULL OR $to_label IN labels(m)) "
            f"RETURN DISTINCT elementId(n) AS source, {self._node('m')}"
        )

        def read(tx: Any, call: Call) -> MeshResult:
            starts = self._starts(tx, initiator, asked, call)
            if not starts:
                return MeshResult.empty()
            edges = self._edges(tx, cypher, relationship=relationship, to_label=to_label,
                                eids=sorted(eid for eids in starts.values() for eid in eids))
            near = {node.eid: node for _, node in edges}
            readable = {n.eid for n in self._gate(initiator, near.values(), call)}
            with_one = {source for source, node in edges if node.eid in readable}
            return MeshResult.answered([
                NeighbourCheck(uri=u, has_neighbour=bool(with_one & starts[u]))
                for u in asked if u in starts
            ])

        return self._answer(initiator, HAS_NEIGHBOURS, read)

    def neighbours(
        self,
        initiator: Initiator,
        *,
        of_identity: str,
        relationship: str,
        direction: Literal["out", "in"],
        label: str,
        order_by: str | None = None,
        descending: bool = False,
        offset: int = 0,
        fields: Sequence[str] = (),
    ) -> MeshResult:
        """See the SDK. The neighbours of a hidden start are never read. A `label` that was not
        declared raises `ValueError`, as in `find`.

        Every neighbour is read and gated before the page is cut, so the total is exact.
        """
        initiator.require_person(NEIGHBOURS)
        for name, value in (("of_identity", of_identity), ("relationship", relationship),
                            ("label", label)):
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"neighbours: {name} is blank")
        if direction not in ("out", "in"):
            raise ValueError("neighbours: direction is 'out' or 'in'")
        if label not in self._entities:
            raise ValueError(f"{label!r} is not a label neighbours may read")
        if order_by is not None and order_by not in self.ORDER_PROPERTIES.get(label, ()):
            raise ValueError(
                f"{order_by!r} is not a property of {label!r} that neighbours may order by")
        if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
            raise ValueError("neighbours: offset must be an int of 0 or more")
        if isinstance(fields, str):
            raise ValueError(  # noqa: TRY004 (the SDK's error for a bad argument)
                "fields is one string; pass a sequence of property names")
        asked = list(fields)
        for name in asked:
            if name not in self.FIELD_PROPERTIES.get(label, ()):
                raise ValueError(f"{name!r} is not a field of {label!r} that neighbours may return")
        if len(set(asked)) != len(asked):
            raise ValueError("neighbours: a field is named twice")

        left, right = ("-", "->") if direction == "out" else ("<-", "-")
        cypher = (
            f"MATCH (n){left}[r]{right}(m:{label}) WHERE elementId(n) IN $eids "
            "AND type(r) = $relationship "
            f"RETURN DISTINCT elementId(n) AS source, {self._node('m')}, "
            f"{f'm.{order_by}' if order_by else 'null'} AS sort_value"
            + (f", m {{{', '.join(f'.{name}' for name in asked)}}} AS fields" if asked else "")
        )

        def read(tx: Any, call: Call) -> MeshResult:
            starts = self._starts(tx, initiator, [of_identity], call).get(of_identity)
            if not starts:
                return MeshResult.empty()
            near = {node.eid: node for _, node in self._edges(
                tx, cypher, eids=sorted(starts), relationship=relationship)}
            found: dict[str, _Node] = {}
            for node in _ordered(self._gate(initiator, near.values(), call), label, descending):
                found.setdefault(node.names[label], node)
            page = list(found.items())[offset:offset + self.RESULT_CAP]
            items = [
                EntityFields(uri=uri, label=label, fields={f: node.fields.get(f) for f in asked})
                if asked else EntityIdentity(uri=uri, label=label) for uri, node in page]
            return MeshResult.answered([CountedPage(
                items=tuple(items), cap=self.RESULT_CAP, offset=offset, total=len(found))])

        return self._answer(initiator, NEIGHBOURS, read)

    # ── reading the store ───────────────────────────────────────────────────────────────────

    def _answer(
        self, who: Initiator, op: str, read: Callable[[Any, Call], MeshResult],
        needs: Collection[str] = (),
    ) -> MeshResult:
        return one_read(self._driver, self._audit, who, op, read, label_gate=self._label_gate,
                        declared=self._entities, needs=needs)

    def _node(self, var: str) -> str:
        """The columns that identify the node `var`."""
        return (f"elementId({var}) AS eid, labels({var}) AS labels, "
                f"{var} {{{self._keys}}} AS keys")

    def _read_node(self, row: Mapping[str, Any]) -> _Node:
        names = {
            label: row["keys"].get(entity.key)
            for label, entity in self._entities.items() if label in row["labels"]
        }
        if (set(row["labels"]) - set(names)
                or not all(isinstance(uri, str) for uri in names.values())):
            names = {}  # a label with no gate, or no identity to ask one about, hides the node
        return _Node(eid=row["eid"], names=names, sort_value=row.get("sort_value"),
                     asked=row.get("asked"), fields=row.get("fields") or {})

    def _nodes(self, tx: Any, cypher: str, **params: Any) -> list[_Node]:
        return [self._read_node(dict(row)) for row in tx.run(cypher, **params)]

    def _edges(self, tx: Any, cypher: str, **params: Any) -> list[tuple[str, _Node]]:
        rows = [dict(row) for row in tx.run(cypher, **params)]
        return [(row["source"], self._read_node(row)) for row in rows]

    def _starts(
        self, tx: Any, who: Initiator, uris: Sequence[str], call: Call
    ) -> dict[str, set[str]]:
        """The element ids behind each identity in `uris` that exists and may be read. If two nodes
        share an identity, both have to pass."""
        cypher = " UNION ".join(
            f"MATCH (n:{label}) WHERE n.{entity.key} IN $uris "
            f"RETURN n.{entity.key} AS asked, {self._node('n')}"
            for label, entity in self._entities.items()
        )
        nodes = self._nodes(tx, cypher, uris=list(uris))
        readable = {n.eid for n in self._gate(who, nodes, call)}
        found: dict[str, set[str]] = {}
        for node in nodes:
            found.setdefault(node.asked, set()).add(node.eid)
        return {uri: eids for uri, eids in found.items() if eids <= readable}

    # ── the gate ────────────────────────────────────────────────────────────────────────────

    def _gate(self, who: Initiator, nodes: Iterable[_Node], call: Call) -> list[_Node]:
        """The nodes this person may read. A node with several labels has to pass for each of them.
        One with no `names` is hidden."""
        nodes = list(nodes)
        passed = [n for n in nodes if n.names and call.labels.issuperset(n.names)]
        for label, entity in self._entities.items():
            uris = sorted({n.names[label] for n in passed if label in n.names})
            if uris:
                readable = set(entity.may_read(who, uris))
                passed = [n for n in passed
                          if label not in n.names or n.names[label] in readable]
        call.withheld |= {n.eid for n in nodes} - {n.eid for n in passed}
        return passed

    # ── pages and cursors ───────────────────────────────────────────────────────────────────

    def _page(self, who: Initiator, op: str, query: list, offset: int, items: list) -> MeshResult:
        kept = tuple(items[offset:offset + self.RESULT_CAP])
        if not kept:
            return MeshResult.empty()
        end = offset + len(kept)
        cut = len(items) - end
        return MeshResult.answered([RoutePage(
            items=kept, cap=self.RESULT_CAP, cut_short_by=cut,
            next_cursor=self._issue(who, op, query, end) if cut else None)])

    def _issue(self, who: Initiator, op: str, query: list, offset: int) -> str:
        position = offset.to_bytes(_OFFSET_BYTES, "big")
        bound = json.dumps([who.subject, op, query], sort_keys=True,
                           default=lambda v: [type(v).__name__, repr(v)])
        mac = hmac.new(self._cursor_key, position + bound.encode("utf-8"), hashlib.sha256)
        return base64.urlsafe_b64encode(position + mac.digest()).decode("ascii")

    def _resume(self, who: Initiator, op: str, query: list, cursor: str | None) -> int:
        """The offset a cursor stands for. The cursor for that offset is issued again and compared
        whole, so a change anywhere in it is refused."""
        if cursor is None:
            return 0
        try:
            offset = int.from_bytes(base64.urlsafe_b64decode(cursor)[:_OFFSET_BYTES], "big")
            ours = self._issue(who, op, query, offset)
            if hmac.compare_digest(ours.encode("ascii"), cursor.encode("utf-8")):
                return offset
        except (ValueError, TypeError, AttributeError):
            pass
        raise CursorRefused(f"{op}: this cursor was not issued to you for this query")


def _positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _ordered(nodes: list[_Node], label: str, descending: bool) -> list[_Node]:
    """By `sort_value`, ties by identity ascending, and nodes without a value last either way."""
    nodes = sorted(nodes, key=lambda n: n.names[label])
    have = [n for n in nodes if n.sort_value is not None]
    lack = [n for n in nodes if n.sort_value is None]
    # sorted() with reverse=True keeps equal values in the order they came in: by identity
    return sorted(have, key=lambda n: n.sort_value, reverse=descending) + lack
