"""``Neo4jGraphWriter`` — this fleet's ``MeshGraphWriter`` over the property graph (SDK v0.9.38).
The methods it does not define yet are listed as owed in ``src/iagent_pure/store_client_census.py``.

── ONE CLASS, SEVERAL EDGE FAMILIES ─────────────────────────────────────────────────────────
``EdgeIdentity`` is four opaque strings — subject, verb, object, key. The graph spells them
differently per family of edge, and the writer is CONFIGURED with the spelling rather than
guessing it:

    family            node label / key        relationship type        verb prop   key prop
    predicate         OntologyClass / uri     local name of the verb   iri         _tool_urn
    PARAMETERISED_BY  OntologyClass / uri     PARAMETERISED_BY         verb_iri    _tool_urn
    ingest facts      IngestArtifact / ...    fixed                    verb        ingest_id

The predicate row is what ``Neo4jGraph.edge()`` reads (``r.iri = $verb``); the second is what
engine-o's pool reads (``p.verb_iri``/``p._tool_urn``); the third is the promotion family. A
delete or existence check ALWAYS requires both identity properties to be present on the edge
(``r[verb_property] IS NOT NULL AND r[key_property] IS NOT NULL``), and — when the type is fixed —
``type(r) = $rel_type``. That is what keeps a key-only filter from crossing families: a
PARAMETERISED_BY edge carries no ``iri`` and a predicate edge no ``verb_iri``, so neither
family's sweep can reach the other's edges, whatever the filter leaves unbound.

── WHAT REACHES THE QUERY TEXT, AND WHAT NEVER DOES ─────────────────────────────────────────
CONFIG is interpolated: the node label and the three property names. Each is checked ONCE at
construction against ``_SAFE_IDENTIFIER``. REQUEST DATA never is: subject, object, verb and key
are parameters, and the relationship TYPE is passed to ``apoc.merge.relationship`` as an argument
and compared with ``type(r) = $rel_type`` — a Neo4j type cannot be parameterised in a pattern, so
the obvious implementation interpolates it, and this one does not. A verb is therefore never an
injection vector, by construction rather than by a validator.

── MATCH, NEVER CREATE — EXCEPT ``write_node``, WHICH IS THE ONE DOOR THAT DOES ─────────────
Both endpoints must already exist for ``write_edge``. A write that created its own endpoints would
turn a typo in ``subject`` into a node that looks like data. A missing endpoint is discovered BY
asking the store, so it is ``failed`` (SDK: "refused — declined before touching the store"), and
its detail starts with :data:`ENDPOINT_ABSENT` so a caller that treats an absent referent
differently from a store fault — the registrar's ``unresolved`` — can tell the two apart without
parsing prose.

``write_node`` (SDK v0.9.6) is deliberately the opposite: it is the SDK's own node-creation door,
an UPSERT by the Protocol's own contract — ``MERGE ... SET n += $props``, no ``ON CREATE``/``ON
MATCH`` split, because a second write at the same ``(label, id)`` must update the SAME node, never
mint a second one. This is not a second policy competing with MATCH-NEVER-CREATE; it is the one
case the SDK itself names as upsert, kept to exactly the shape the SDK's own conformance arm
(``check_graph_writer_write_node_contract``) proves.

── PAYLOAD: WIDER THAN THE PROTOCOL'S ANNOTATION, REFUSED NOT STRIPPED ──────────────────────
``write_edge`` annotates ``payload: Mapping[str, str]``. The registrar's predicate edge carries
lists (``domains``, ``synonyms``) and a bool (``requires_human_approval``) that engine-o reads as
those types, so this writer accepts what Neo4j itself accepts as a property: a primitive, or a
homogeneous list of one primitive type. Anything else — a map, ``None``, a nested or mixed list —
REFUSES the whole write before the store is touched; nothing is dropped from the payload to make
the rest fit. A payload key equal to the verb or key property is refused too: identity is set
from ``identity`` alone, never overridden by the payload riding beside it.

── ``edge_payloads``: THE READ-BACK, LIMITED TO THE FIELDS ASKED FOR ──────────────────────
SDK v0.9.35 adds ``edge_payloads`` beside ``has_edges``, and it matches through the same
``_MATCH_FILTER``, so the family discriminator holds for it as well. The query returns the
edge's properties; the requested fields are chosen here, in Python. A field name is request data,
so it never reaches the query text. A field the edge does not carry is ABSENT from the row's
payload, never ``None``. The verb and key properties are never payload: ``write_edge`` refuses
them as payload keys, and the row carries them as ``verb`` and ``key``. So a request that names
one gets it back absent.

── LINKS BETWEEN NODES NAMED BY PROPERTY ────────────────────────────────────────────────────
``delete_links``, ``merge_links`` and ``linked_sources`` (SDK v0.9.38) name each end by its
labels and properties, not by this writer's own edge family, so the configured names above play
no part in them. Labels, the verb and the matched property names reach the query text, so each is
checked at every call; a name that does not fit raises ``ValueError`` before the store is asked.
Every VALUE, and every name in ``merge_links``' ``properties``, is a parameter.

These three, ``delete_node_if_unlinked`` and ``update_records`` say why the store failed by the
error's type and a hash of its message, never the message itself.

── UPDATING RECORDS, AND THEIR COUNTER ──────────────────────────────────────────────────────
``update_records`` (SDK v0.9.38) moves the counter, matches and updates in one statement. The
counter moves first, so two calls on one ``sequence`` take turns and the second matches what the
first left. A write that does not move the counter is not held back by it. When nothing matches,
the transaction is rolled back, so the counter keeps its value and a new one is not made.

── THE ROUTE ────────────────────────────────────────────────────────────────────────────────
``driver.session().run(cypher, **params)``. The driver is INJECTED, never built here.
"""

from __future__ import annotations

import re
from typing import Any, Callable, Mapping, Optional, Sequence, Union

from iagent_mesh.interfaces import (
    LABEL_NAME_PATTERN,
    RECORD_RESERVED_PROPERTIES,
    EdgeIdentity,
    EdgeIdentityFilter,
    Initiator,
    NodeMatch,
)
from iagent_mesh.results import MeshResult
from iagent_mesh.write_results import MeshWriteResult

from ..failure_text import sha8

__all__ = ["ENDPOINT_ABSENT", "Neo4jGraphWriter"]

#: A label or property name this class will interpolate. Narrower than Neo4j's own rules on
#: purpose: only shapes that cannot terminate the token they sit in.
_SAFE_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

#: ``neo4j.exceptions`` names meaning WE NEVER GOT TO ASK — the ``unreachable`` half. Matched by
#: name so this module imports where the driver is absent; each is resolved against the real module
#: by a test, because a misspelled entry is a guard that never fires.
_TRANSPORT = frozenset({
    "ServiceUnavailable",
    "SessionExpired",
    "ConnectionAcquisitionTimeoutError",
})

#: The detail prefix of the ``failed`` a write returns when an endpoint node is not in the graph.
ENDPOINT_ABSENT = "endpoint_absent"

_PRIMITIVES = (str, bool, int, float)

_WRITE = """
MATCH (mesh_s:{label} {{{key}: $subject}})
MATCH (mesh_o:{label} {{{key}: $object}})
CALL apoc.merge.relationship(mesh_s, $rel_type, $identity, $props, mesh_o, $props) YIELD rel
RETURN count(rel) AS n
"""

#: Shared by delete and has: every bound filter field narrows, every unbound one is a wildcard,
#: and the family discriminator is unconditional.
_MATCH_FILTER = """
MATCH (mesh_s:{label})-[mesh_r]->(mesh_o:{label})
WHERE mesh_r.{verb_prop} IS NOT NULL AND mesh_r.{key_prop} IS NOT NULL
  AND ($rel_type IS NULL OR type(mesh_r) = $rel_type)
  AND ($subject IS NULL OR mesh_s.{key} = $subject)
  AND ($object IS NULL OR mesh_o.{key} = $object)
  AND ($verb IS NULL OR mesh_r.{verb_prop} = $verb)
  AND ($edge_key IS NULL OR mesh_r.{key_prop} = $edge_key)
"""

_DELETE = _MATCH_FILTER + """
WITH collect(mesh_r) AS rs
FOREACH (r IN rs | DELETE r)
RETURN size(rs) AS n
"""

_HAS = _MATCH_FILTER + """
RETURN mesh_s.{key} AS subject, mesh_r.{verb_prop} AS verb, mesh_o.{key} AS object,
       mesh_r.{key_prop} AS key
"""

#: ``edge_payloads``: the same match, plus the edge's properties. The requested fields are chosen
#: in Python (see the module docstring), and rows are sorted there too.
_PAYLOADS = _MATCH_FILTER + """
RETURN mesh_s.{key} AS subject, mesh_r.{verb_prop} AS verb, mesh_o.{key} AS object,
       mesh_r.{key_prop} AS key, properties(mesh_r) AS props
"""

#: ``write_node``'s own template. UNLIKE every edge template above, ``{label}`` here is NOT one of
#: the four names fixed at construction — the SDK's ``write_node`` keys a node by a caller-supplied
#: ``label`` per call (SDK v0.9.6, ``iagent_mesh.interfaces.MeshGraphWriter.write_node``), the same
#: way ``MeshVectorsWriter.write`` keys an object by a caller-supplied ``collection``. A Neo4j label
#: cannot be parameterised any more than a relationship type can, so this is the one place request
#: data DOES reach the query text — made safe the same way ``node_label`` is made safe at
#: construction: checked against ``_SAFE_IDENTIFIER`` first, at the call, every call, never trusted
#: once and cached. ``{key}`` is this writer's own configured ``node_key`` — fixed at construction,
#: identical to the property every edge template above matches endpoints by.
_WRITE_NODE = """
MERGE (n:{label} {{{key}: $id}})
SET n += $props
RETURN count(n) AS n
"""

#: ``WHERE NOT (n)--()`` names no type and no direction, so a link of any kind keeps the node.
_DELETE_UNLINKED = """
MATCH (n:{label} {{{key}: $id}})
WHERE NOT (n)--()
DELETE n
RETURN count(*) AS n
"""

_DELETE_LINKS = """
MATCH (s:{source})-[r:{verb}]->(t:{target})
WHERE {where}
DELETE r
RETURN count(*) AS n
"""

#: No target, no rows, so nothing after the first line runs and no source is made. ``+=`` removes
#: a property whose value is null.
_MERGE_LINKS = """
MATCH (t:{target}) WHERE {where}
MERGE (s:{source} {{{key}}})
MERGE (s)-[r:{verb}]->(t)
SET r += $props
RETURN count(DISTINCT t) AS n
"""

_LINKED_SOURCES = """
MATCH (t:{target}) WHERE {where}
OPTIONAL MATCH (s:{source})-[:{verb}]->(t)
RETURN count(DISTINCT t) AS targets, collect(DISTINCT s.{key}) AS sources
"""

#: The counter's statement is the answer writer's own, so both move one ``WatermarkSequence`` node.
#: ``max`` and ``count`` give one row whether or not a record matched.
_UPDATE_RECORDS = """
MERGE (c:WatermarkSequence {{key: $sequence}})
ON CREATE SET c.value = 0
SET c.value = c.value + 1
WITH c
MATCH (n:{label}) WHERE {where}
SET n += $set, {append}n.watermark = c.value
RETURN count(n) AS n, max(c.value) AS watermark
"""


class _NothingMatched(Exception):
    """No record matched. Raised only to roll the transaction back."""


def _name(what: str, value: Any) -> str:
    """``value``, once it is a name that can stand in the query text."""
    if not isinstance(value, str) or not re.fullmatch(LABEL_NAME_PATTERN, value):
        raise ValueError(f"{what} {value!r} is not a name this writer can put in a query")
    return value


def _labels(what: str, labels: Any) -> str:
    if isinstance(labels, (str, bytes)) or not isinstance(labels, Sequence) or not labels:
        raise ValueError(f"{what} is not a non-empty sequence of labels: {labels!r}")
    names = [_name(what, label) for label in labels]
    if len(set(names)) != len(names):
        raise ValueError(f"{what} names a label twice: {names!r}")
    return ":".join(names)


def _values(what: str, values: Any, *, none_allowed: bool,
            kept: Sequence[str] = ("watermark",)) -> dict:
    if not isinstance(values, Mapping):
        raise ValueError(f"{what} is {type(values).__name__}, not a mapping")  # noqa: TRY004
    for name, value in values.items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"{what} has a blank property name {name!r}")
        if name in kept:
            raise ValueError(f"{what} names {name!r}, which the writer keeps for itself")
        if value is None and not none_allowed:
            raise ValueError(f"{what}[{name!r}] is None; a missing value names no node")
        if value is not None and not isinstance(value, _PRIMITIVES):
            raise ValueError(f"{what}[{name!r}] is {type(value).__name__}, not a single value")
    return dict(values)


def _names(what: str, names: Any) -> list[str]:
    if isinstance(names, (str, bytes)) or not isinstance(names, Sequence):
        raise ValueError(f"{what} is not a sequence of names: {names!r}")
    return [_name(what, name) for name in names]


def _matching(var: str, match: Any) -> tuple[str, str, dict]:
    """``(labels, condition, parameters)`` for one end of a link. ``var`` names the node in the
    query, and prefixes its parameters so two ends never share one."""
    if not isinstance(match, NodeMatch):
        raise ValueError(f"{type(match).__name__} is not a NodeMatch")  # noqa: TRY004
    labels = _labels("NodeMatch.labels", match.labels)
    terms, params = [], {}
    for op, wanted in (("=", match.equals), ("IN", match.one_of)):
        for name, value in wanted.items():
            param = f"{var}{len(params)}"
            terms.append(f"{var}.{_name('NodeMatch property', name)} {op} ${param}")
            params[param] = list(value) if op == "IN" else value
    if not terms:
        raise ValueError("NodeMatch names no property, so it would match every node of its labels")
    return labels, " AND ".join(terms), params


class Neo4jGraphWriter:
    """Concrete ``MeshGraphWriter``. Structurally satisfies the Protocol; no inheritance."""

    def __init__(
        self,
        *,
        driver: Any,
        node_label: str,
        node_key: str,
        relationship_type: Union[str, Callable[[str], str]],
        verb_property: str,
        key_property: str,
    ) -> None:
        for label, value in (("node_label", node_label), ("node_key", node_key),
                             ("verb_property", verb_property), ("key_property", key_property)):
            if not isinstance(value, str) or not _SAFE_IDENTIFIER.match(value):
                raise ValueError(f"{label}={value!r} is not a safe Cypher identifier")
        if verb_property == key_property:
            raise ValueError("verb_property and key_property are one property — identity would "
                             "collapse from four fields to three")
        if isinstance(relationship_type, str):
            if not relationship_type.strip():
                raise ValueError("relationship_type is empty")
        elif not callable(relationship_type):
            raise ValueError("relationship_type is neither a type name nor a function of the verb")
        self._driver = driver
        self._rel_type = relationship_type
        self._verb_prop = verb_property
        self._key_prop = key_property
        #: ``write_node``'s id property. Fixed at construction, same as every name above — only
        #: the node LABEL it pairs with arrives per call (see ``_WRITE_NODE``).
        self._node_key = node_key
        names = dict(label=node_label, key=node_key, verb_prop=verb_property,
                     key_prop=key_property)
        self._write_cypher = _WRITE.format(**names)
        self._delete_cypher = _DELETE.format(**names)
        self._has_cypher = _HAS.format(**names)
        self._payloads_cypher = _PAYLOADS.format(**names)

    # ── the three operations ────────────────────────────────────────────────────────────────

    def write_edge(
        self,
        initiator: Initiator,
        *,
        identity: EdgeIdentity,
        payload: Mapping[str, Any] = {},
    ) -> MeshWriteResult:
        initiator.require_person_or_delegate("graph.write_edge")
        if not isinstance(identity, EdgeIdentity):
            return MeshWriteResult.refused(
                f"identity is {type(identity).__name__}, not EdgeIdentity")
        props, why = self._payload(payload, identity_props=(self._verb_prop, self._key_prop))
        if why:
            return MeshWriteResult.refused(why)
        rel_type = self._type_for(identity.verb)
        if not rel_type:
            return MeshWriteResult.refused(f"verb {identity.verb!r} names no relationship type")
        props[self._verb_prop] = identity.verb
        props[self._key_prop] = identity.key
        record, failure = self._run(
            self._write_cypher, subject=identity.subject, object=identity.object,
            rel_type=rel_type, identity={self._verb_prop: identity.verb,
                                         self._key_prop: identity.key},
            props=props,
        )
        if failure is not None:
            return failure
        if record is None or not record["n"]:
            return MeshWriteResult.failed(
                f"{ENDPOINT_ABSENT}: MATCH found no node for subject={identity.subject!r} or "
                f"object={identity.object!r}; this writer never creates an endpoint")
        return MeshWriteResult.written()

    def delete_edges(
        self, initiator: Initiator, *, identity_filter: EdgeIdentityFilter
    ) -> MeshWriteResult:
        initiator.require_person_or_delegate("graph.delete_edges")
        if not isinstance(identity_filter, EdgeIdentityFilter):
            return MeshWriteResult.refused(
                f"identity_filter is {type(identity_filter).__name__}, not EdgeIdentityFilter")
        _record, failure = self._run(self._delete_cypher, **self._filter_params(identity_filter))
        return failure if failure is not None else MeshWriteResult.written()

    def has_edges(
        self, initiator: Initiator, *, identity_filter: EdgeIdentityFilter
    ) -> MeshResult:
        initiator.require_person_or_delegate("graph.has_edges")
        if not isinstance(identity_filter, EdgeIdentityFilter):
            return MeshResult.failed(
                f"identity_filter is {type(identity_filter).__name__}, not EdgeIdentityFilter")
        rows, failure = self._read("has_edges", self._has_cypher,
                                   **self._filter_params(identity_filter))
        if failure is not None:
            return failure
        return MeshResult.answered(rows) if rows else MeshResult.empty()

    def edge_payloads(
        self,
        initiator: Initiator,
        *,
        identity_filter: EdgeIdentityFilter,
        fields: Sequence[str],
    ) -> MeshResult:
        """The payload of every edge ``identity_filter`` matches, limited to ``fields`` (SDK
        v0.9.35: ``MeshGraphWriter.edge_payloads``). One row per edge, ``{"subject", "verb",
        "object", "key", "payload"}``, sorted by ``(subject, verb, object, key)``.

        A bad ``fields`` is a ``ValueError`` raised before the store is asked: a bare ``str``,
        an empty list, a name that is not a non-blank string, or a name given twice.
        """
        initiator.require_person_or_delegate("graph.edge_payloads")
        wanted = self._fields(fields)
        if not isinstance(identity_filter, EdgeIdentityFilter):
            return MeshResult.failed(
                f"identity_filter is {type(identity_filter).__name__}, not EdgeIdentityFilter")
        rows, failure = self._read("edge_payloads", self._payloads_cypher,
                                   **self._filter_params(identity_filter))
        if failure is not None:
            return failure
        identity_props = (self._verb_prop, self._key_prop)
        out = []
        for r in rows:
            props = r.get("props") or {}
            out.append({
                "subject": r["subject"], "verb": r["verb"], "object": r["object"],
                "key": r["key"],
                "payload": {f: props[f] for f in wanted
                            if f in props and f not in identity_props},
            })
        out.sort(key=lambda row: tuple("" if row[n] is None else str(row[n])
                                       for n in ("subject", "verb", "object", "key")))
        return MeshResult.answered(out) if out else MeshResult.empty()

    def write_node(
        self,
        initiator: Initiator,
        *,
        label: str,
        id: str,
        payload: Mapping[str, Any] = {},
    ) -> MeshWriteResult:
        """Upsert one node of kind ``label`` at caller-supplied ``id`` (SDK v0.9.6:
        ``MeshGraphWriter.write_node``). A second call at the SAME ``(label, id)`` updates that
        node's payload in place — never a second node — which is what a single ``MERGE ... SET``
        gives for free; there is no ``ON CREATE``/``ON MATCH`` branch to choose between because
        this method makes no distinction the SDK's own contract asks it to keep.

        ``label`` is the one piece of request data this class ever lets reach the query text (see
        ``_WRITE_NODE``), so it is checked against the same ``_SAFE_IDENTIFIER`` construction uses
        for every other interpolated name, at THIS call, before anything is formatted.
        """
        initiator.require_person_or_delegate("graph.write_node")
        if not isinstance(label, str) or not _SAFE_IDENTIFIER.match(label):
            return MeshWriteResult.refused(f"label={label!r} is not a safe Cypher identifier")
        if not (id or "").strip():
            return MeshWriteResult.refused("id is empty")
        props, why = self._payload(payload, identity_props=(self._node_key,))
        if why:
            return MeshWriteResult.refused(why)
        cypher = _WRITE_NODE.format(label=label, key=self._node_key)
        _record, failure = self._run(cypher, id=id, props=props)
        if failure is not None:
            return failure
        return MeshWriteResult.written()

    def delete_node_if_unlinked(
        self, initiator: Initiator, *, label: str, id: str
    ) -> MeshWriteResult:
        """Delete the node at ``(label, id)`` only if no link of any type or direction touches it
        (SDK v0.9.38). The check and the delete are one statement."""
        initiator.require_person_or_delegate("graph.delete_node_if_unlinked")
        if not isinstance(id, str) or not id.strip():
            raise ValueError("id is blank")
        cypher = _DELETE_UNLINKED.format(label=_name("label", label), key=self._node_key)
        return self._counted("delete_node_if_unlinked", cypher, {"id": id})

    def delete_links(
        self, initiator: Initiator, *, verb: str, source: NodeMatch, target: NodeMatch
    ) -> MeshWriteResult:
        """Delete every ``verb`` link from a ``source`` node to a ``target`` node, never a node
        (SDK v0.9.38). ``count`` is the links deleted; 0 is a replay with nothing left to do."""
        initiator.require_person_or_delegate("graph.delete_links")
        s_labels, s_where, s_params = _matching("s", source)
        t_labels, t_where, t_params = _matching("t", target)
        cypher = _DELETE_LINKS.format(source=s_labels, verb=_name("verb", verb), target=t_labels,
                                      where=f"{s_where} AND {t_where}")
        return self._counted("delete_links", cypher, {**s_params, **t_params})

    def merge_links(
        self,
        initiator: Initiator,
        *,
        verb: str,
        source_labels: Sequence[str],
        source_key: Mapping[str, Any],
        target: NodeMatch,
        properties: Mapping[str, Any] = {},
    ) -> MeshWriteResult:
        """Merge one ``verb`` link to every ``target`` node from the node ``source_key`` names,
        making that node if there is none, and set ``properties`` on each link (SDK v0.9.38).
        ``count`` is the targets linked; with no target nothing is made."""
        initiator.require_person_or_delegate("graph.merge_links")
        labels = _labels("source_labels", source_labels)
        key = _values("source_key", source_key, none_allowed=False)
        if not key:
            raise ValueError("source_key is empty: it names no node")
        props = _values("properties", properties, none_allowed=True)
        t_labels, t_where, t_params = _matching("t", target)
        params = {f"k{i}": value for i, value in enumerate(key.values())}
        cypher = _MERGE_LINKS.format(
            target=t_labels, where=t_where, source=labels, verb=_name("verb", verb),
            key=", ".join(f"{_name('source_key', n)}: ${p}" for n, p in zip(key, params)))
        return self._counted("merge_links", cypher, {**t_params, **params, "props": props})

    def linked_sources(
        self,
        initiator: Initiator,
        *,
        verb: str,
        source_labels: Sequence[str],
        source_key: str,
        target: NodeMatch,
    ) -> MeshResult:
        """How many nodes match ``target``, and the ``source_key`` of each source linked to one of
        them (SDK v0.9.38). Always one row, so "no such target" is ``targets`` 0, never empty."""
        initiator.require_person_or_delegate("graph.linked_sources")
        t_labels, t_where, t_params = _matching("t", target)
        cypher = _LINKED_SOURCES.format(
            target=t_labels, where=t_where, source=_labels("source_labels", source_labels),
            verb=_name("verb", verb), key=_name("source_key", source_key))
        row, failure = self._one("linked_sources", MeshResult, cypher, t_params)
        if failure is not None:
            return failure
        return MeshResult.answered([{"targets": row["targets"], "sources": list(row["sources"])}])

    def update_records(
        self,
        initiator: Initiator,
        *,
        label: str,
        equals: Mapping[str, Any],
        set: Mapping[str, Any] = {},
        append: Mapping[str, str] = {},
        only_if_absent: Sequence[str] = (),
        only_if_present: Sequence[str] = (),
        sequence: str,
    ) -> MeshWriteResult:
        """Update every ``label`` record that matches, and move the counter ``sequence`` by one,
        in one transaction (SDK v0.9.38). ``count`` is the records matched and ``watermark`` the
        value each now carries; with ``count`` 0 nothing was written."""
        initiator.require_person_or_delegate("graph.update_records")
        if not isinstance(sequence, str) or not sequence.strip():
            raise ValueError("sequence is blank")
        wanted = _values("equals", equals, none_allowed=False, kept=())
        if not wanted:
            raise ValueError("equals is empty, so it would match every record of the label")
        kept = (*RECORD_RESERVED_PROPERTIES, self._node_key)
        changes = _values("set", set, none_allowed=True, kept=kept)
        entries = _values("append", append, none_allowed=False, kept=kept)
        if not changes and not entries:
            raise ValueError("set and append are both empty: there is nothing to do")
        if both := sorted(changes.keys() & entries.keys()):
            raise ValueError(f"set and append both name {both!r}")
        if odd := sorted(n for n, v in entries.items() if not isinstance(v, str)):
            raise ValueError(f"append gives {odd!r} a value that is not a string")
        absent = _names("only_if_absent", only_if_absent)
        present = _names("only_if_present", only_if_present)
        if both := sorted({*absent} & {*present}):
            raise ValueError(f"only_if_absent and only_if_present both name {both!r}")
        # `id` is the record's id, which this writer keeps under its own key.
        where = [f"n.{self._node_key if n == 'id' else _name('equals', n)} = $e{i}"
                 for i, n in enumerate(wanted)]
        where += [f"n.{n} IS NULL" for n in absent] + [f"n.{n} IS NOT NULL" for n in present]
        cypher = _UPDATE_RECORDS.format(
            label=_name("label", label), where=" AND ".join(where),
            append="".join(f"n.{_name('append', n)} = coalesce(n.{n}, []) + [$a{i}], "
                           for i, n in enumerate(entries)))
        params = {"sequence": sequence, "set": changes,
                  **{f"e{i}": v for i, v in enumerate(wanted.values())},
                  **{f"a{i}": v for i, v in enumerate(entries.values())}}

        def work(tx: Any) -> tuple[int, int]:
            row = tx.run(cypher, **params).single()
            if not row["n"]:
                raise _NothingMatched
            return row["n"], row["watermark"]

        if self._driver is None:
            return MeshWriteResult.unreachable("update_records: no Neo4j driver is configured")
        try:
            with self._driver.session() as session:
                count, watermark = session.execute_write(work)
        except _NothingMatched:
            return MeshWriteResult.written(count=0)
        except Exception as exc:  # noqa: BLE001 — classified, never swallowed
            return self._said("update_records", MeshWriteResult, exc)
        return MeshWriteResult.written(count=count, watermark=watermark)

    # ── helpers ─────────────────────────────────────────────────────────────────────────────

    def _type_for(self, verb: str) -> str:
        if isinstance(self._rel_type, str):
            return self._rel_type
        return self._rel_type(verb) or ""

    def _filter_params(self, f: EdgeIdentityFilter) -> dict:
        # A fixed type always narrows; a type derived from the verb narrows only when the verb is
        # bound — otherwise the family discriminator alone scopes the match.
        if isinstance(self._rel_type, str):
            rel_type: Optional[str] = self._rel_type
        else:
            rel_type = self._rel_type(f.verb) if f.verb is not None else None
        return dict(rel_type=rel_type, subject=f.subject, object=f.object, verb=f.verb,
                    edge_key=f.key)

    @staticmethod
    def _fields(fields: Any) -> list:
        if isinstance(fields, (str, bytes)):
            raise ValueError(  # noqa: TRY004 — the SDK's contract names ValueError
                f"fields={fields!r} is a bare string, not a sequence of field names")
        try:
            names = list(fields)
        except TypeError:
            raise ValueError(f"fields is {type(fields).__name__}, not a sequence of field names")
        if not names:
            raise ValueError("fields is empty; name at least one payload field")
        for name in names:
            if not isinstance(name, str) or not name.strip():
                raise ValueError(f"field name {name!r} is not a non-blank string")
        if len(set(names)) != len(names):
            dupes = sorted({n for n in names if names.count(n) > 1})
            raise ValueError(f"fields names {dupes!r} more than once")
        return names

    def _payload(self, payload: Any, *, identity_props: tuple = ()) -> tuple[dict, str]:
        if not isinstance(payload, Mapping):
            return {}, f"payload is {type(payload).__name__}, not a mapping"
        out: dict = {}
        for name, value in payload.items():
            if not isinstance(name, str) or not name:
                return {}, f"payload key {name!r} is not a non-empty string"
            if name in identity_props:
                return {}, (f"payload key {name!r} is an identity property; identity comes from "
                            f"this call's own identity arguments, never the payload riding "
                            f"beside it")
            if not self._storable(value):
                return {}, (f"payload[{name!r}] is {type(value).__name__}; Neo4j stores a "
                            f"primitive or a homogeneous list of one — refused, not stripped")
            out[name] = list(value) if isinstance(value, (list, tuple)) else value
        return out, ""

    @staticmethod
    def _storable(value: Any) -> bool:
        if isinstance(value, _PRIMITIVES):
            return True
        if isinstance(value, (list, tuple)):
            kinds = {type(v) for v in value}
            return len(kinds) <= 1 and all(k in _PRIMITIVES for k in kinds)
        return False

    def _read(self, op: str, cypher: str, **params: Any) -> tuple[list, MeshResult | None]:
        """Run one read; every store outcome becomes a ``MeshResult``, never a driver exception."""
        if self._driver is None:
            return [], MeshResult.unreachable(f"{op}: no Neo4j driver is configured")
        try:
            with self._driver.session() as session:
                rows = [dict(r) for r in session.run(cypher, **params)]
        except Exception as exc:  # noqa: BLE001 — classified, never swallowed
            detail = f"{op}: {type(exc).__name__}: {exc}"
            if self._is_transport(exc):
                return [], MeshResult.unreachable(detail)
            return [], MeshResult.failed(detail)
        return rows, None

    def _run(self, cypher: str, **params: Any) -> tuple[Any, Optional[MeshWriteResult]]:
        """Execute once; every store outcome becomes a result, never a driver exception."""
        if self._driver is None:
            return None, MeshWriteResult.unreachable("no Neo4j driver is configured")
        try:
            with self._driver.session() as session:
                record = session.run(cypher, **params).single()
        except Exception as exc:  # noqa: BLE001 — classified immediately below, never swallowed
            detail = f"{type(exc).__name__}: {exc}"
            if self._is_transport(exc):
                return None, MeshWriteResult.unreachable(detail)
            return None, MeshWriteResult.failed(detail)
        return record, None

    def _one(self, op: str, result: Any, cypher: str, params: dict) -> tuple[Any, Any]:
        """The one row ``cypher`` returns, or the ``result`` that says why there is none."""
        if self._driver is None:
            return None, result.unreachable(f"{op}: no Neo4j driver is configured")
        try:
            with self._driver.session() as session:
                row = session.run(cypher, **params).single()
        except Exception as exc:  # noqa: BLE001 — classified, never swallowed
            return None, self._said(op, result, exc)
        if row is None:
            return None, result.failed(f"{op}: the store returned no row for a count")
        return row, None

    def _said(self, op: str, result: Any, exc: BaseException) -> Any:
        """Why the store did not answer: the error's type and a hash of its message."""
        detail = f"{op}: {type(exc).__name__}: sha8={sha8(str(exc))}"
        return (result.unreachable if self._is_transport(exc) else result.failed)(detail)

    def _counted(self, op: str, cypher: str, params: dict) -> MeshWriteResult:
        row, failure = self._one(op, MeshWriteResult, cypher, params)
        return failure if failure is not None else MeshWriteResult.written(count=row["n"])

    @staticmethod
    def _is_transport(exc: BaseException) -> bool:
        return isinstance(exc, OSError) or type(exc).__name__ in _TRANSPORT
