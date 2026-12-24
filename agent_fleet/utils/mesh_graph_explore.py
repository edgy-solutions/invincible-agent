"""`Neo4jExplore`: the SDK's `MeshGraphExplore` over Neo4j.

The four graph reads a model may combine at run time: find by label, step one hop, read content, and
count. Every entity is checked against the person who asked before it is returned, counted, followed
or read, and what was withheld goes to the audit sink only.

It imports the SDK, the standard library and its sibling `mesh_route_reads`. The driver, the gate
and the audit sink are passed in.

**There is no default gate.** One gate covers every node, whatever its label, because the model picks
the labels. A node with no identity cannot be put to the gate, so it is hidden.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Sequence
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

from .mesh_route_reads import Gate, Withheld, one_read

DISCOVER, TRAVERSE, FETCH_CONTENT, COUNT_ACCESSIBLE = EXPLORE_OPERATIONS

#: Names go into the Cypher text, where a parameter cannot stand, so only plain ones are accepted.
_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class Neo4jExplore:
    """`MeshGraphExplore` over an injected Neo4j driver."""

    MODES: tuple[str, ...] = ()

    def __init__(
        self,
        *,
        driver: Any,
        may_read: Gate,
        audit: Callable[[RedactionRecord], None],
        result_cap: int,
        key: str = "uri",
        name_property: str = "label",
        scope_label: str | None = None,
    ) -> None:
        """`key` is the property that names a node, and `name_property` the one `name_contains`
        searches. `scope_label` narrows `discover` and `count_accessible` to nodes that carry it
        too. It is not a gate: `traverse` and `fetch_content` may leave the scope, and the gate
        decides there as it does everywhere."""
        if not isinstance(result_cap, int) or isinstance(result_cap, bool) or result_cap < 1:
            raise ValueError("result_cap: must be an int of 1 or more")
        for name in (key, name_property, *([] if scope_label is None else [scope_label])):
            _plain(name)
        self.RESULT_CAP = result_cap
        self._driver = driver
        self._may_read = may_read
        self._audit = audit
        self._key = key
        self._name_property = name_property
        self._scope_label = scope_label

    # ── the four reads ──────────────────────────────────────────────────────────────────────

    def discover(
        self, initiator: Initiator, *, label: str, name_contains: str | None = None
    ) -> MeshResult:
        """See the SDK. A `label` that is not a plain name raises `ValueError`.

        Every match is put to the gate before the page is cut, so a common label costs many asks.
        There is no limit on the matches read: stopping at one would tell the person that more
        exist than they may see."""
        initiator.require_person(DISCOVER)
        cypher, params = self._matching(label, name_contains)

        def read(tx: Any, withheld: Withheld) -> MeshResult:
            passed = self._gate(initiator, self._rows(tx, cypher, **params), withheld)
            return self._page([EntityIdentity(uri=u, label=label) for u in sorted(passed)])

        return one_read(self._driver, self._audit, initiator, DISCOVER, read)

    def traverse(
        self,
        initiator: Initiator,
        *,
        from_identity: str,
        relationship: str | None = None,
        to_label: str | None = None,
    ) -> MeshResult:
        """See the SDK. Relationships are followed both ways. The neighbours of a hidden start are
        never read."""
        initiator.require_person(TRAVERSE)
        cypher = (
            "MATCH (n)-[r]-(m) WHERE elementId(n) IN $eids "
            "AND ($relationship IS NULL OR type(r) = $relationship) "
            "AND ($to_label IS NULL OR $to_label IN labels(m)) "
            f"RETURN DISTINCT elementId(m) AS eid, m.{self._key} AS uri, labels(m) AS labels"
        )

        def read(tx: Any, withheld: Withheld) -> MeshResult:
            start = self._gate(initiator, self._named(tx, [from_identity]), withheld)
            if not start:
                return MeshResult.empty()
            near = self._gate(initiator, self._rows(
                tx, cypher, relationship=relationship, to_label=to_label,
                eids=sorted(row["eid"] for row in start[from_identity])), withheld)
            return self._page([EntityIdentity(uri=u, label=to_label or self._kind(near[u]))
                               for u in sorted(near)])

        return one_read(self._driver, self._audit, initiator, TRAVERSE, read)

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

        def read(tx: Any, withheld: Withheld) -> MeshResult:
            passed = self._gate(initiator, self._named(tx, asked), withheld)
            eids = {u: min(row["eid"] for row in passed[u]) for u in asked if u in passed}
            kept = list(eids)[:self.RESULT_CAP]
            if not kept:
                return MeshResult.empty()
            rows = self._rows(tx, cypher, eids=[eids[u] for u in kept])
            properties = {row["eid"]: row["properties"] for row in rows}
            return self._page([EntityContent(uri=u, properties=properties[eids[u]]) for u in kept],
                              cut_short_by=len(eids) - len(kept))

        return one_read(self._driver, self._audit, initiator, FETCH_CONTENT, read)

    def count_accessible(
        self, initiator: Initiator, *, label: str, name_contains: str | None = None
    ) -> MeshResult:
        """See the SDK. It counts identities, as `discover` returns them, and costs the same."""
        initiator.require_person(COUNT_ACCESSIBLE)
        cypher, params = self._matching(label, name_contains)

        def read(tx: Any, withheld: Withheld) -> MeshResult:
            return MeshResult.answered(
                [len(self._gate(initiator, self._rows(tx, cypher, **params), withheld))])

        return one_read(self._driver, self._audit, initiator, COUNT_ACCESSIBLE, read)

    # ── the gate ────────────────────────────────────────────────────────────────────────────

    def _gate(self, who: Initiator, rows: list[dict], withheld: Withheld) -> dict[str, list[dict]]:
        """The rows this person may read, by identity. A row with no identity is hidden. Each
        identity withheld counts once, however many nodes carry it."""
        by_uri: dict[str, list[dict]] = {}
        for row in rows:
            if isinstance(row["uri"], str) and row["uri"]:
                by_uri.setdefault(row["uri"], []).append(row)
            else:
                withheld.eids.add(row["eid"])
        readable = set(self._may_read(who, sorted(by_uri)))
        withheld.eids |= {min(r["eid"] for r in rs) for u, rs in by_uri.items() if u not in readable}
        return {u: rs for u, rs in by_uri.items() if u in readable}

    # ── reading the store ───────────────────────────────────────────────────────────────────

    def _matching(self, label: str, name_contains: str | None) -> tuple[str, dict[str, Any]]:
        labels = ":".join([_plain(label), *([self._scope_label] if self._scope_label else [])])
        # toStringOrNull: a name that is not text must not fail the read, which would show it exists
        where = "" if name_contains is None else (
            f"WHERE toLower(coalesce(toStringOrNull(n.{self._name_property}), '')) "
            "CONTAINS toLower($name) ")
        return (f"MATCH (n:{labels}) {where}RETURN elementId(n) AS eid, n.{self._key} AS uri",
                {} if name_contains is None else {"name": name_contains})

    def _named(self, tx: Any, uris: Sequence[str]) -> list[dict]:
        return self._rows(tx, f"MATCH (n) WHERE n.{self._key} IN $uris "
                              f"RETURN elementId(n) AS eid, n.{self._key} AS uri", uris=list(uris))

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
