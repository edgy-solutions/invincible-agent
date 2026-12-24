"""`Neo4jExplore`: the SDK's `MeshGraphExplore` over Neo4j.

The four graph reads a model may combine at run time: find by label, step one hop, read content, and
count. Every entity is checked against the person who asked before it is returned, counted, followed
or read, and what was withheld goes to the audit sink only.

It imports the SDK, the standard library and its sibling `mesh_route_reads`. The driver, the gates
and the audit sink are passed in.

**There is no default gate.** The owner declares a gate for each label and one gate over the labels
themselves. A node is returned only when every label it carries is declared, the person may read
that label, and that label's gate passes the node. The model picks the label it asks about, and that may only narrow a read: it must equal a declared label exactly, or the
call is refused before the store is asked. A node with no identity cannot be put to a gate, so it is
hidden.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Collection, Mapping, Sequence
from typing import Any

from iagent_mesh.interfaces import (
    EXPLORE_OPERATIONS,
    EntityContent,
    EntityIdentity,
    ExplorePage,
    Initiator,
    RedactionRecord,
)
from iagent_mesh.results import MeshResult

from .mesh_route_reads import Call, Gate, one_read

DISCOVER, TRAVERSE, FETCH_CONTENT, COUNT_ACCESSIBLE = EXPLORE_OPERATIONS

#: Names go into the Cypher text, where a parameter cannot stand, so only plain ones are accepted.
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")

#: The whole message of the `ValueError` for a label nobody declared. It does not repeat the label.
LABEL_NOT_DECLARED = "label_not_declared"


class Neo4jExplore:
    """`MeshGraphExplore` over an injected Neo4j driver."""

    MODES: tuple[str, ...] = ()

    def __init__(
        self,
        *,
        driver: Any,
        gates: Mapping[str, Gate],
        label_gate: Gate,
        audit: Callable[[RedactionRecord], None],
        result_cap: int,
        key: str = "uri",
        name_property: str = "label",
        scope_label: str | None = None,
    ) -> None:
        """`gates` is the gate of each label. Labels that share one function are asked about once.
        `label_gate` says which of those labels the person may read. Every read asks it first, so it
        has to put a real question to the authorizer the other gates use. One that answers by itself
        would let an authorizer outage show which identities exist.

        `key` is the property that names a node, and `name_property` the one `name_contains`
        searches. `scope_label` narrows `discover` and `count_accessible` to nodes that carry it
        too. It is not a gate: `traverse` and `fetch_content` may leave the scope, and the gates
        decide there as they do everywhere. It needs a gate of its own, as every label does."""
        if not gates:
            raise ValueError("gates: declare at least one label")
        if scope_label is not None and scope_label not in gates:
            raise ValueError(f"scope_label: no gate is declared for {scope_label!r}")
        if not isinstance(result_cap, int) or isinstance(result_cap, bool) or result_cap < 1:
            raise ValueError("result_cap: must be an int of 1 or more")
        for name in (key, name_property, *gates):
            _plain(name)
        self.RESULT_CAP = result_cap
        self._driver = driver
        self._declared = frozenset(gates)
        self._gates = {gate: {la for la in gates if gates[la] == gate} for gate in gates.values()}
        self._label_gate = label_gate
        self._audit = audit
        self._key = key
        self._name_property = name_property
        self._scope_label = scope_label

    # ── the four reads ──────────────────────────────────────────────────────────────────────

    def discover(
        self, initiator: Initiator, *, label: str, name_contains: str | None = None
    ) -> MeshResult:
        """See the SDK. A `label` nobody declared raises `ValueError(LABEL_NOT_DECLARED)`.

        Every match is put to the gate before the page is cut, so a common label costs many asks.
        There is no limit on the matches read: stopping at one would tell the person that more
        exist than they may see."""
        initiator.require_person(DISCOVER)
        cypher, params = self._matching(label, name_contains)

        def read(tx: Any, call: Call) -> MeshResult:
            passed = self._gate(initiator, self._rows(tx, cypher, **params), call)
            return self._page([EntityIdentity(uri=u, label=label) for u in sorted(passed)])

        return self._answer(initiator, DISCOVER, read, needs=self._scoped(label))

    def traverse(
        self,
        initiator: Initiator,
        *,
        from_identity: str,
        relationship: str | None = None,
        to_label: str | None = None,
    ) -> MeshResult:
        """See the SDK. Relationships are followed both ways. The neighbours of a hidden start are
        never read. A `to_label` nobody declared is refused as `discover` refuses one."""
        initiator.require_person(TRAVERSE)
        if to_label is not None:
            self._asked(to_label)
        cypher = (
            "MATCH (n)-[r]-(m) WHERE elementId(n) IN $eids "
            "AND ($relationship IS NULL OR type(r) = $relationship) "
            "AND ($to_label IS NULL OR $to_label IN labels(m)) "
            f"RETURN DISTINCT elementId(m) AS eid, m.{self._key} AS uri, labels(m) AS labels"
        )

        def read(tx: Any, call: Call) -> MeshResult:
            start = self._gate(initiator, self._named(tx, [from_identity]), call)
            if not start:
                return MeshResult.empty()
            near = self._gate(initiator, self._rows(
                tx, cypher, relationship=relationship, to_label=to_label,
                eids=sorted(row["eid"] for row in start[from_identity])), call)
            return self._page([EntityIdentity(uri=u, label=to_label or self._kind(near[u]))
                               for u in sorted(near)])

        return self._answer(initiator, TRAVERSE, read, needs=[to_label] if to_label else [])

    def fetch_content(self, initiator: Initiator, *, identities: Sequence[str]) -> MeshResult:
        """See the SDK. Identities come back in the order asked, each once. Properties are read only
        for what passed the gate and fits the page. If two nodes share an identity, one of them is
        read, always the same one."""
        initiator.require_person(FETCH_CONTENT)
        if isinstance(identities, str):
            raise ValueError(  # noqa: TRY004 (the SDK's error for a bad batch)
                "identities is one string; pass a sequence of identities")
        asked = list(dict.fromkeys(identities))
        cypher = ("MATCH (n) WHERE elementId(n) IN $eids "
                  "RETURN elementId(n) AS eid, properties(n) AS properties")

        def read(tx: Any, call: Call) -> MeshResult:
            passed = self._gate(initiator, self._named(tx, asked), call)
            eids = {u: min(row["eid"] for row in passed[u]) for u in asked if u in passed}
            kept = list(eids)[:self.RESULT_CAP]
            if not kept:
                return MeshResult.empty()
            rows = self._rows(tx, cypher, eids=[eids[u] for u in kept])
            properties = {row["eid"]: row["properties"] for row in rows}
            return self._page([EntityContent(uri=u, properties=properties[eids[u]]) for u in kept],
                              cut_short_by=len(eids) - len(kept))

        return self._answer(initiator, FETCH_CONTENT, read)

    def count_accessible(
        self, initiator: Initiator, *, label: str, name_contains: str | None = None
    ) -> MeshResult:
        """See the SDK. It counts identities, as `discover` returns them, and costs and refuses the
        same."""
        initiator.require_person(COUNT_ACCESSIBLE)
        cypher, params = self._matching(label, name_contains)

        def read(tx: Any, call: Call) -> MeshResult:
            return MeshResult.answered(
                [len(self._gate(initiator, self._rows(tx, cypher, **params), call))])

        return self._answer(initiator, COUNT_ACCESSIBLE, read, needs=self._scoped(label),
                            if_refused=MeshResult.answered([0]))

    # ── the gate ────────────────────────────────────────────────────────────────────────────

    def _gate(self, who: Initiator, rows: list[dict], call: Call) -> dict[str, list[dict]]:
        """The rows this person may read, by identity. A row with no identity is hidden. An identity
        is hidden unless every label of every row that carries it may be read and passes its gate,
        and it counts once however many rows carry it."""
        by_uri: dict[str, list[dict]] = {}
        for row in rows:
            if isinstance(row["uri"], str) and row["uri"]:
                by_uri.setdefault(row["uri"], []).append(row)
            else:
                call.withheld.add(row["eid"])
        labels = {u: {la for r in rs for la in r["labels"]} for u, rs in by_uri.items()}
        readable = {u for u, rs in by_uri.items()
                    if labels[u] <= call.labels and all(r["labels"] for r in rs)}
        for may_read, gated in self._gates.items():
            asked = sorted(u for u in readable if labels[u] & gated)
            if asked:
                readable -= set(asked) - set(may_read(who, asked))
        call.withheld |= {min(r["eid"] for r in rs) for u, rs in by_uri.items() if u not in readable}
        return {u: rs for u, rs in by_uri.items() if u in readable}

    # ── reading the store ───────────────────────────────────────────────────────────────────

    def _answer(self, who: Initiator, op: str, read: Callable[[Any, Call], MeshResult],
                needs: Collection[str] = (), if_refused: MeshResult | None = None) -> MeshResult:
        return one_read(self._driver, self._audit, who, op, read, label_gate=self._label_gate,
                        declared=self._declared, needs=needs, if_refused=if_refused)

    def _asked(self, label: str) -> str:
        """The label the model chose, if it is a declared one, letter for letter."""
        if not isinstance(label, str) or label not in self._declared:
            raise ValueError(LABEL_NOT_DECLARED)
        return label

    def _scoped(self, label: str) -> list[str]:
        """The labels a node must carry to match a read by `label`."""
        return [label, *([self._scope_label] if self._scope_label else [])]

    def _matching(self, label: str, name_contains: str | None) -> tuple[str, dict[str, Any]]:
        labels = ":".join(self._scoped(self._asked(label)))
        # toStringOrNull: a name that is not text must not fail the read, which would show it exists
        where = "" if name_contains is None else (
            f"WHERE toLower(coalesce(toStringOrNull(n.{self._name_property}), '')) "
            "CONTAINS toLower($name) ")
        cypher = (f"MATCH (n:{labels}) {where}RETURN elementId(n) AS eid, "
                  f"n.{self._key} AS uri, labels(n) AS labels")
        return cypher, {} if name_contains is None else {"name": name_contains}

    def _named(self, tx: Any, uris: Sequence[str]) -> list[dict]:
        return self._rows(tx, f"MATCH (n) WHERE n.{self._key} IN $uris "
                              "RETURN elementId(n) AS eid, "
                              f"n.{self._key} AS uri, labels(n) AS labels", uris=list(uris))

    @staticmethod
    def _rows(tx: Any, cypher: str, **params: Any) -> list[dict]:
        return [dict(row) for row in tx.run(cypher, **params)]

    def _kind(self, rows: list[dict]) -> str:
        """The label a neighbour is reported under: the first by name that is not the scope."""
        labels = sorted({label for row in rows for label in row["labels"]})
        return next((la for la in labels if la != self._scope_label), self._scope_label or "")

    def _page(self, items: list, *, cut_short_by: int | None = None) -> MeshResult:
        if not items:
            return MeshResult.empty()
        kept = tuple(items[:self.RESULT_CAP])
        cut = len(items) - len(kept) if cut_short_by is None else cut_short_by
        return MeshResult.answered([ExplorePage(items=kept, cap=self.RESULT_CAP, cut_short_by=cut)])


def _plain(name: str) -> str:
    if not isinstance(name, str) or not _NAME.fullmatch(name):
        raise ValueError(f"{name!r} is not a plain label or property name")
    return name
