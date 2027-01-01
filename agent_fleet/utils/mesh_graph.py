"""The fleet's `MeshGraph` implementation — named reads over Neo4j.

**THIS MODULE IMPORTS NO DRIVER.** The Neo4j driver is INJECTED, the same shape as `mesh_vectors.py`
beside it and engine-o's `state_sparql.py` — which is why this file can be exercised by a test where
engine-o's `main.py` needs a stub harness. Engine-o's driver stays in its `main.py`, the one place
that engine is entitled to hold one.

**READ-ONLY, AND THAT IS RULED RATHER THAN OMITTED.** The SDK's Protocol says it outright: the
substrate-read inventory found *zero* Neo4j writes in engine-o — the registrar writes, and state
writes go through the mesh writer with `DERIVED_FROM`. A write half added "for symmetry" would mint
a surface whose only caller does not exist. The fleet write census agrees from the other side: of
88 write sites, none in engine-o.

WHAT THE CONTRACT ASKS FOR, and where each part lives:

    identity is an argument         every operation takes `Initiator` and REFUSES `kind="service"`,
                                    except a schema read the instance was built to admit
                                    (`service_reads`, empty by default)
    the return says WHETHER         MeshResult: answered | empty | failed | unreachable
    a refusal is not a zero         a substrate that could not be asked NEVER renders as `empty`
    the caller owns its disposition an operation reports `failed`; degrading open is the CALLER's
                                    decision, written at the call site

**SOME OF THE CYPHER HERE IS ALSO IN ENGINE-O'S `main.py`, A DUPLICATE UNTIL THAT ROUTE MIGRATES.**
Duplicate only where a wrong copy FAILS LOUDLY: `tests/test_mesh_graph_conforms.py` reads
`main.py`'s constants by AST and asserts they still match these, so drift reds instead of producing
two engines that answer the same question differently.
"""
from __future__ import annotations

import re
from typing import Any, Callable, Optional, Sequence

from iagent_mesh.interfaces import (
    LABEL_NAME_PATTERN,
    MESH_GRAPH_SERVICE_READS,
    Initiator,
)
from iagent_mesh.results import MeshResult

#: The hop bound for `path`, which the Protocol signature does not carry — so the implementation
#: must choose one, and **a default invented locally becomes a contract**. Not invented: taken from
#: `FindPathRequest.max_hops = Field(4, ge=1, le=8)`, the declaration of engine O's `/find_path`.
#: That route is retired, so THIS is now the fleet's one declaration of the bound; the conformance
#: test pins the values.
#: Cypher cannot parameterise a hop range, so it is templated after bounding.
PATH_MAX_HOPS = 4
PATH_HOP_BOUNDS = (1, 8)

#: Taken from `main.py`'s `_VALID_COST_CLASSES`, which went with `/find_path`; the declaration now.
VALID_COST_CLASSES = ("fast", "medium", "slow")

#: Seconds `shape` and `labels_of` may take, all their statements together.
SCHEMA_TIME_LIMIT_S = 30.0

#: The ancestor-walk bound, from `_get_subject_ancestor_chain(subject_uri, max_hops: int = 5)`.
ANCESTOR_MAX_HOPS = 5

# ── the queries ─────────────────────────────────────────────────────────────────────────────

ANCESTORS_CYPHER = """
MATCH (start:OntologyClass {uri: $subject_uri})
MATCH path = (start)-[:subClassOf*0..$MAXHOPS$]->(scope:OntologyClass)
WITH scope, length(path) AS hops
ORDER BY hops ASC
RETURN scope.uri AS uri, scope.label AS label, hops
"""

#: `ancestors_batch`'s one statement, with the hop bound templated.
ANCESTORS_BATCH_CYPHER = """
MATCH (c:OntologyClass)
WHERE c.uri IN $uris
OPTIONAL MATCH (c)-[:subClassOf*0..$MAXHOPS$]->(a:OntologyClass)
RETURN c.uri AS uri, collect(DISTINCT a.uri) AS chain
"""

#: `class_edges`' one statement, so nodes and edges come from the same read. Both halves return the
#: same five columns, a node with at most one of its edges. In the walk every prefix of a path is
#: itself a matched path, so each path's LAST edge is enough to return every edge on every path.
#: A null `$ancestors_of` matches nothing, which is what leaves the walk out.
CLASS_EDGES_CYPHER = """
MATCH (n:OntologyClass) WHERE n.uri IN $uris
OPTIONAL MATCH (n)-[r]-(m:OntologyClass)
RETURN n.uri AS uri, labels(n) AS labels,
       startNode(r).uri AS source, endNode(r).uri AS target, type(r) AS relationship
UNION
MATCH p = (s:OntologyClass {uri: $ancestors_of})-[:subClassOf*0..$MAXHOPS$]->(n:OntologyClass)
WHERE all(c IN nodes(p) WHERE c:OntologyClass)
WITH n, last(relationships(p)) AS r
RETURN n.uri AS uri, labels(n) AS labels,
       startNode(r).uri AS source, endNode(r).uri AS target, type(r) AS relationship
"""

#: `not_offered`'s one statement. One registration saying false is enough to leave the action out.
NOT_OFFERED_CYPHER = (
    "MATCH (:OntologyClass)-[r]->(:OntologyClass) "
    "WHERE r.iri IS NOT NULL AND r.offered = false "
    "RETURN DISTINCT r.iri AS verb_iri"
)

#: `labels_for`'s one statement.
LABELS_FOR_CYPHER = (
    "MATCH (c:OntologyClass) WHERE c.uri IN $uris RETURN c.uri AS uri, c.label AS label"
)

#: The one statement of `classes_named`: one row per name, the class label on the pattern so that nothing but
#: a class is ever a candidate. `suffix` is null for a name that matches by equality only, and
#: `ENDS WITH null` is null, which matches nothing.
CLASSES_NAMED_CYPHER = (
    "UNWIND $asked AS ask "
    "OPTIONAL MATCH (c:OntologyClass) WHERE c.uri = ask.name OR c.uri ENDS WITH ask.suffix "
    "RETURN ask.name AS name, collect(DISTINCT c.uri) AS uris"
)

#: `verbs_for`'s first leg: LEG 1 (coverage) of `main.py`'s `_FIND_COMPAT_VERBS_CYPHER`, the
#: route's own rule. The conformance test holds the two equal with comments stripped; `main.py`
#: keeps the commentary. Returns the row SDK 0.9.8 declares for `verbs_for`, all fourteen fields,
#: `verb_local` not `verb_type`.
VERBS_FOR_CYPHER = """
MATCH (start:OntologyClass {uri: $subject_uri})
MATCH (start)-[:subClassOf*0..$MAXHOPS$]->(scope:OntologyClass)
WITH start, collect(DISTINCT scope) AS scopes
UNWIND scopes AS scope
MATCH (scope)-[r]->(o:OntologyClass)
WHERE r.iri IS NOT NULL
  AND coalesce(r.endpoint_url, '') <> ''
RETURN DISTINCT
    r.iri                         AS verb_iri,
    type(r)                       AS verb_local,
    scope.uri                     AS input_uri,
    o.uri                         AS output_uri,
    r.endpoint_url                AS endpoint_url,
    r.owner_persona               AS owner_persona,
    coalesce(r.domains, [])       AS domains,
    r.cost_class                  AS cost_class,
    coalesce(r.requires_human_approval, false) AS requires_human_approval,
    r.arity                       AS arity,
    r.required_args               AS required_args,
    coalesce(r.slots, '[]')       AS slots,
    length(shortestPath((start)-[:subClassOf*0..$MAXHOPS$]->(scope))) AS hops,
    'subject'                     AS compatibility
"""

#: LEGs 2 (parameterisation) and 3 (universal referent) of `main.py`'s `_FIND_COMPAT_VERBS_CYPHER`,
#: comments stripped. `verbs_for` runs LEG 1 and these as ONE statement, which is the statement
#: the route runs with its switch off, BUT FOR ONE DECLARED LINE: LEG 3 admits a verb on the
#: referent's flag, with no walk from the subject, so there is no distance to report and its
#: `hops` is `null` here (ruled 2026-12-12). The route's own text writes its ranking sentinel on
#: that line, and the route maps this method's `None` to that sentinel where it takes the rows.
#: The conformance test holds the rest equal to the route's text and names the one difference;
#: `main.py` keeps the commentary and the measurements behind each leg.
VERBS_FOR_LEGS_AFTER_COVERAGE_CYPHER = """
MATCH (start:OntologyClass {uri: $subject_uri})
MATCH (start)-[:subClassOf*0..$MAXHOPS$]->(ref:OntologyClass)
MATCH (vsubj:OntologyClass)-[p:PARAMETERISED_BY]->(ref)
WHERE coalesce(p.required, false) = true
  AND p.verb_iri IS NOT NULL AND p._tool_urn IS NOT NULL
MATCH (vsubj)-[r]->(o:OntologyClass)
WHERE r.iri = p.verb_iri AND r._tool_urn = p._tool_urn
  AND coalesce(r.endpoint_url, '') <> ''
RETURN DISTINCT
    r.iri                         AS verb_iri,
    type(r)                       AS verb_local,
    vsubj.uri                     AS input_uri,
    o.uri                         AS output_uri,
    r.endpoint_url                AS endpoint_url,
    r.owner_persona               AS owner_persona,
    coalesce(r.domains, [])       AS domains,
    r.cost_class                  AS cost_class,
    coalesce(r.requires_human_approval, false) AS requires_human_approval,
    r.arity                       AS arity,
    r.required_args               AS required_args,
    coalesce(r.slots, '[]')       AS slots,
    length(shortestPath((start)-[:subClassOf*0..$MAXHOPS$]->(ref))) AS hops,
    'referent'                    AS compatibility
UNION ALL
MATCH (start:OntologyClass {uri: $subject_uri})
MATCH (ref:OntologyClass)
WHERE coalesce(ref.universal_referent, false) = true
MATCH (vsubj:OntologyClass)-[p:PARAMETERISED_BY]->(ref)
WHERE coalesce(p.required, false) = true
  AND p.verb_iri IS NOT NULL AND p._tool_urn IS NOT NULL
MATCH (vsubj)-[r]->(o:OntologyClass)
WHERE r.iri = p.verb_iri AND r._tool_urn = p._tool_urn
  AND coalesce(r.endpoint_url, '') <> ''
RETURN DISTINCT
    r.iri                         AS verb_iri,
    type(r)                       AS verb_local,
    vsubj.uri                     AS input_uri,
    o.uri                         AS output_uri,
    r.endpoint_url                AS endpoint_url,
    r.owner_persona               AS owner_persona,
    coalesce(r.domains, [])       AS domains,
    r.cost_class                  AS cost_class,
    coalesce(r.requires_human_approval, false) AS requires_human_approval,
    r.arity                       AS arity,
    r.required_args               AS required_args,
    coalesce(r.slots, '[]')       AS slots,
    null                          AS hops,
    'universal'                   AS compatibility
"""

OPERABLE_SUBJECTS_CYPHER = """
MATCH (s:OntologyClass)-[r]->()
WHERE r.iri IS NOT NULL
  AND coalesce(r.endpoint_url, '') <> ''
  AND ($domain IS NULL OR s.domain = $domain)
RETURN DISTINCT s.uri AS uri, s.label AS label
ORDER BY label
"""

#: ONE CYPHER FOR BOTH QUESTIONS, with the referent UNION switched off by a NULL root — so the two
#: reaches cannot drift the way two copies would. `main.py` states the reasoning and it is the
#: reason this constant carries a UNION that looks unconditional: passing `referent_root=None`
#: makes `m.uri = $referent_root` match nothing, which is the whole switch.
CLASSES_WITH_A_VERB_CYPHER = """
MATCH (c:OntologyClass)-[:subClassOf*0..5]->(anc:OntologyClass)
MATCH (anc)-[r]->(:OntologyClass)
WHERE r.iri IS NOT NULL
  AND coalesce(r.endpoint_url, '') <> ''
  AND (
    size($domains) = 0
    OR coalesce(r.domains, []) = []
    OR any(d IN r.domains WHERE d IN $domains)
  )
RETURN DISTINCT c.uri AS uri
UNION
MATCH (c:OntologyClass)-[:subClassOf*1..5]->(m:OntologyClass)
WHERE m.uri = $referent_root
RETURN DISTINCT c.uri AS uri
"""

#: THE UNIVERSAL VERB'S LEG, SENT ONLY FOR AN EXPLAIN-WORDED QUESTION (architect, 2026-12-31,
#: replacing the noon ruling): "the universal verb takes no part in narrowing classes. It counts in
#: the served-class query only when the question is an explain-type question, decided by rule on its
#: wording [...] and is left out otherwise. For every other question the offered list must be
#: byte-identical to today's." So `CLASSES_WITH_A_VERB_CYPHER` above is today's statement, unchanged,
#: and every other question is sent exactly it. An explain-worded question is sent it with this leg
#: appended, `CLASSES_WITH_A_VERB_FOR_EXPLAIN_CYPHER`. The wording rule is `explain_wording.py`.
#:
#: The leg reads the flag as LEG 3 of Engine O's `_FIND_COMPAT_VERBS_CYPHER` reads it: a referent
#: flagged `universal_referent`, a verb whose REQUIRED slot names it, and that verb's own edge with an
#: endpoint. Such a verb serves EVERY class wherever the first leg would count the verb: a verb naming
#: no domains everywhere (the first leg's `r.domains = []`, and `mesh:explain`'s registration today),
#: a verb naming domains only where it names an asked one (architect, 2026-12-28).
#:
#: THERE IS NO AGGREGATE, AND THAT IS THE GUARD. Each verb row fans out to every class, so no verb
#: row is no class row. The `count(r)` form returned one row holding 0 when nothing matched, and only
#: a `> 0` guard kept it from serving every class (rev-c, 12-28).
#:
#: IT ANSWERS THE OFFER QUESTION ONLY. `classes_with_a_verb_for_explain` sends it, always with the
#: referent root; `classes_with_a_verb` never does. The null root would switch it off as it switches
#: the second leg.
UNIVERSAL_VERB_LEG_CYPHER = """
MATCH (ref:OntologyClass)
WHERE $referent_root IS NOT NULL
  AND coalesce(ref.universal_referent, false) = true
MATCH (vsubj:OntologyClass)-[p:PARAMETERISED_BY]->(ref)
WHERE coalesce(p.required, false) = true
  AND p.verb_iri IS NOT NULL AND p._tool_urn IS NOT NULL
MATCH (vsubj)-[r]->(:OntologyClass)
WHERE r.iri = p.verb_iri AND r._tool_urn = p._tool_urn
  AND coalesce(r.endpoint_url, '') <> ''
WITH DISTINCT coalesce(r.domains, []) AS registered
WHERE size($domains) = 0 OR registered = [] OR any(d IN registered WHERE d IN $domains)
MATCH (c:OntologyClass)
RETURN DISTINCT c.uri AS uri
"""

#: Today's statement with the universal leg appended. Sent for an explain-worded question only.
CLASSES_WITH_A_VERB_FOR_EXPLAIN_CYPHER = CLASSES_WITH_A_VERB_CYPHER + "UNION" + UNIVERSAL_VERB_LEG_CYPHER

#: The declared referent marker: a class that grounds on purpose and is served by no verb. See
#: mesh:ResolvableReferent in mesh_system.ttl for why it is a subClassOf edge.
RESOLVABLE_REFERENT_ROOT = "http://invincible-agent/mesh#ResolvableReferent"

DATA_ASSETS_CYPHER = (
    "MATCH (o:OntologyClass {uri: $uri})-[:HAS_DATA]->(d:DataAsset) RETURN d.urn as urn"
)

# `type(r)` names an edge registered without a provider.
PROVIDERS_FOR_CYPHER = """
MATCH (:OntologyClass)-[r]->(:OntologyClass)
WHERE r.iri = $verb
RETURN DISTINCT r.endpoint_url AS endpoint_url,
                coalesce(r.provider, type(r)) AS provider,
                r.timeout_s    AS timeout_s,
                coalesce(r.domains, []) AS domains
"""

# The same read from ONE class. Its own statement, not an optional predicate on the one above:
# `$subject_uri IS NULL OR ...` would scan every class where this seeks the one by its uri.
PROVIDERS_FOR_SUBJECT_CYPHER = PROVIDERS_FOR_CYPHER.replace(
    "MATCH (:OntologyClass)-[r]->", "MATCH (:OntologyClass {uri: $subject_uri})-[r]->")


def _curie_suffix(name: str) -> str | None:
    """What a class uri ends in when `name` is a `prefix:Local` name, else None. The `/` keeps
    `cost:X` from matching a namespace that only ends in those letters."""
    prefix, colon, local = name.partition(":")
    if "://" in name or not colon or not prefix.strip() or not local.strip():
        return None
    return f"/{prefix}#{local}"


def build_path_cypher(max_hops: int) -> str:
    """The hop range is TEMPLATED, not parameterised — Cypher does not allow it as a parameter.

    Bounded first, because a templated value is string-interpolated into a query and a bound is the
    only thing standing between that and an injected clause. `main.py` bounds it with Pydantic
    (`ge=1, le=8`); this module has no Pydantic, so it bounds it here — **the same bound, asserted
    equal in the conformance test**, rather than a second opinion about what is safe.
    """
    lo, hi = PATH_HOP_BOUNDS
    if not isinstance(max_hops, int) or isinstance(max_hops, bool) or not lo <= max_hops <= hi:
        raise ValueError(
            f"max_hops must be an int in [{lo}, {hi}] — a hop range is templated into the Cypher, "
            f"so it is bounded before it is interpolated, never after"
        )
    return f"""
    MATCH path = (start:OntologyClass {{uri: $start_uri}})
                 -[rs*1..{max_hops}]->
                 (end:OntologyClass {{uri: $end_uri}})
    WHERE all(r IN relationships(path)
              WHERE coalesce(r.cost_class, 'slow') IN $allowed_cost_classes)
    WITH path, relationships(path) AS rels, length(path) AS hops
    RETURN [r IN rels | {{verb_type: type(r), verb_iri: r.iri}}] AS edges, hops
    ORDER BY hops ASC
    LIMIT 1
    """


def _label(name: Any, argument: str) -> str:
    """A label, which Cypher cannot take as a parameter, checked before it goes into a statement."""
    if not isinstance(name, str) or not re.fullmatch(LABEL_NAME_PATTERN, name):
        raise ValueError(f"{argument} is not a label name: {name!r}")
    return name


def _label_set(labels: Sequence[str]) -> tuple[str, ...]:
    return tuple(sorted(labels))


class Neo4jGraph:
    """`MeshGraph` over an injected Neo4j driver."""

    #: **EMPTY ON PURPOSE, AND DECLARED RATHER THAN OMITTED.** `MeshVectors` carries
    #: `("hybrid", "bm25")` because retrieval has a degraded path worth marking — the fleet ran
    #: sixty-seven days BM25-only with nothing in any result saying so. A graph read has no such
    #: second path: the query either ran against Neo4j or it did not, and *that* distinction is
    #: already carried by `outcome`. An invented mode here would be a vocabulary with no second
    #: member, which reads as a choice the implementation never makes.
    MODES: tuple[str, ...] = ()

    def __init__(
        self,
        *,
        driver: Any,
        report: Optional[Callable[[str], None]] = None,
        persona_registry_cypher: Optional[str] = None,
        domain_registry_cypher: Optional[str] = None,
        service_reads: Sequence[str] = (),
        providers_subject_uri: str | None = None,
        schema_time_limit_s: float = SCHEMA_TIME_LIMIT_S,
    ) -> None:
        # The schema reads THIS instance lets a service make as itself. Empty by default, so an
        # instance built without it refuses a service everywhere. Only names the SDK lists as
        # service-readable are accepted; every construction that passes this is declared in
        # `tests/security/test_only_declared_graphs_admit_a_service.py`.
        if isinstance(service_reads, str):
            raise TypeError("service_reads is a sequence of operation names, not one string")
        unknown = sorted(set(service_reads) - set(MESH_GRAPH_SERVICE_READS))
        if unknown:
            raise ValueError(f"service_reads names reads the SDK does not admit a service to: {unknown}")
        self._service_reads = frozenset(service_reads)
        self._driver = driver
        self._report = report or (lambda _m: None)
        # `registry` reads two views that live in `registry_views.py`. INJECTED rather than
        # imported so this module keeps one dependency rule ("nothing but the SDK"), and so a test
        # can drive `registry` without the flatten-aware import dance.
        self._persona_cypher = persona_registry_cypher
        self._domain_cypher = domain_registry_cypher
        # The one class `providers_for` reads from. Set here, not on the call: the Protocol's
        # signature has no place for it. Engine O relays the person's token to every provider
        # it finds, so it asks for the class its capability is registered on and no other.
        self._providers_subject_uri = providers_subject_uri
        self._schema_time_limit_s = schema_time_limit_s
        self._closed = False

    # ── identity ────────────────────────────────────────────────────────────────────────────

    @staticmethod
    def _require_person(initiator: Initiator, operation: str) -> None:
        """Refuse every kind that is not a person: the SDK's allowlist, called once.

        Until 2026-10-01 this was a fleet COPY of the guard, flipped from ``== "service"`` to
        ``!= "person"`` on 2026-09-27 because a comparison that names what it refuses admits a
        kind nobody named (``delegate``). The copy existed only because the pin
        (``iagent-mesh @ v0.9.3``) still shipped the denylist. At v0.9.5 the SDK's
        ``Initiator.require_person`` is the allowlist and raises ``DelegateIdentityRefused`` for a
        delegate, so this is now that one call (ca's packet of 2026-09-27), and the allowlist is
        written once. Kept as a static so the call sites and the seal keep one name to drive:
        ``tests/test_the_person_guard_is_an_allowlist_everywhere.py``.
        """
        initiator.require_person(operation)

    def _admit(self, initiator: Initiator, operation: str) -> None:
        """The guard of the eight schema reads: a person, or a service where this instance says so.

        A delegate is refused either way. Every other operation calls `_require_person` directly,
        so no `service_reads` value can open an instance-data read to a service.
        """
        if operation in self._service_reads:
            initiator.require_person_or_service(operation)
        else:
            self._require_person(initiator, operation)

    # ── the one place a query meets the driver ──────────────────────────────────────────────

    def _read(self, what: str, cypher: str, **params: Any) -> MeshResult:
        """Run one read and say WHICH of the four things happened.

        **`unreachable` AND `failed` ARE DIFFERENT AND NEITHER IS `empty`.** No driver is a
        deployment that never configured one; an exception mid-query is an outage. `[]` was the
        answer to both for years, and a caller holding it read a dead substrate as a confident zero.
        """
        if self._driver is None:
            return MeshResult.unreachable(f"{what}: no Neo4j driver is configured")
        if self._closed:
            # Could not be asked, as in `store_answers`: a read on a closed driver raises, and
            # that raise would otherwise be sorted as `failed`.
            return MeshResult.unreachable(f"{what}: this instance closed its Neo4j driver")
        try:
            with self._driver.session() as session:
                rows = [dict(r) for r in session.run(cypher, **params)]
        except Exception as exc:  # noqa: BLE001 — the substrate's failure, whatever shape it takes
            return MeshResult.failed(f"{what}: {type(exc).__name__}: {exc}")
        return MeshResult.answered(rows) if rows else MeshResult.empty()

    def _read_in_time(
        self, what: str, statements: Sequence[tuple[str, dict[str, Any]]]
    ) -> tuple[Optional[MeshResult], list[list[dict[str, Any]]]]:
        """The rows of each statement, read in one transaction that the database stops at the
        limit; or the result that says why there are none. The detail names the error's type and
        never its text, which can quote the statement and its values."""
        if self._driver is None:
            return MeshResult.unreachable(f"{what}: no Neo4j driver is configured"), []
        if self._closed:
            return MeshResult.unreachable(f"{what}: this instance closed its Neo4j driver"), []
        try:
            with self._driver.session(default_access_mode="READ") as session:
                with session.begin_transaction(timeout=self._schema_time_limit_s) as tx:
                    return None, [[dict(r) for r in tx.run(cypher, **params)]
                                  for cypher, params in statements]
        except Exception as exc:  # noqa: BLE001 — the substrate's failure, whatever shape it takes
            # Neo4j has two codes for this: the limit the client set, and the server's own.
            if "TransactionTimedOut" in str(getattr(exc, "code", "")):
                return MeshResult.unreachable(
                    f"{what}: stopped at its limit of {self._schema_time_limit_s:g} seconds"), []
            return MeshResult.failed(f"{what}: {type(exc).__name__}"), []

    # ── the store itself: no initiator, never raises (SDK 0.9.30) ───────────────────────────

    def store_answers(self) -> MeshResult:
        """Does Neo4j answer right now? `answered` or `unreachable`.

        `answered` carries the one acknowledgement row the SDK's text names, `{"answers": True}`.

        The driver's own `verify_connectivity()`, with its exception caught HERE: the Protocol
        says this never raises, and a probe that cannot be asked is `unreachable`, never `failed`.
        No driver, or a driver this instance has closed, is `unreachable` without asking.
        """
        if self._driver is None:
            return MeshResult.unreachable("store_answers: no Neo4j driver is configured")
        if self._closed:
            return MeshResult.unreachable("store_answers: this instance closed its Neo4j driver")
        try:
            self._driver.verify_connectivity()
        except Exception as exc:  # noqa: BLE001 — whatever the driver raises, the store did not answer
            return MeshResult.unreachable(f"store_answers: {type(exc).__name__}: {exc}")
        return MeshResult.answered([{"answers": True}])

    def close(self) -> None:
        """Close the driver this instance was handed. Never raises; a second call does nothing.

        THE DRIVER IS THE INJECTED ONE, so closing here closes it for whoever else holds it:
        call this where the process owns the driver's lifetime (app shutdown), not per request.
        A close that raises is reported through `report` and swallowed, as the Protocol requires.
        """
        if self._driver is None or self._closed:
            return
        self._closed = True
        try:
            self._driver.close()
        except Exception as exc:  # noqa: BLE001 — shutdown must not become a second failure
            self._report(f"close: the Neo4j driver raised on close: {type(exc).__name__}: {exc}")

    # ── operations, in the order the read inventory shows them called ───────────────────────

    def ancestors(self, initiator: Initiator, iri: str, *, max_hops: int) -> MeshResult:
        """The `subClassOf` chain.

        **REFUSES RATHER THAN DEGRADING**, and this operation is why the whole result type exists:
        a failed ancestor walk silently narrows verb compatibility and returns classification to
        pre-ADR-0018 behaviour — validating a verb against the raw `input_uri` string. A degraded
        answer there is indistinguishable from a considered one, and the ADR still reads as
        satisfied because all the code is present.
        """
        self._admit(initiator, "ancestors")
        lo, hi = PATH_HOP_BOUNDS
        if not isinstance(max_hops, int) or isinstance(max_hops, bool) or not lo <= max_hops <= hi:
            return MeshResult.failed(f"ancestors: max_hops must be an int in [{lo}, {hi}]")
        cypher = ANCESTORS_CYPHER.replace("$MAXHOPS$", str(max_hops))
        return self._read("ancestors", cypher, subject_uri=iri)

    def ancestors_batch(
        self, initiator: Initiator, iris: Sequence[str], *, max_hops: int
    ) -> MeshResult:
        """The `subClassOf` chain for many IRIs in one read (SDK 0.9.34).

        Rows are `{"iri", "chain"}`: the class itself first, then its ancestors. An IRI with no
        `OntologyClass` node yields no row and is never echoed. An empty `iris` is a caller bug
        and raises `ValueError` before any read.
        """
        self._admit(initiator, "ancestors_batch")
        asked = [str(i) for i in iris if i]
        if not asked:
            raise ValueError("ancestors_batch: iris is empty")
        lo, hi = PATH_HOP_BOUNDS
        if not isinstance(max_hops, int) or isinstance(max_hops, bool) or not lo <= max_hops <= hi:
            return MeshResult.failed(f"ancestors_batch: max_hops must be an int in [{lo}, {hi}]")
        cypher = ANCESTORS_BATCH_CYPHER.replace("$MAXHOPS$", str(max_hops))
        read = self._read("ancestors_batch", cypher, uris=asked)
        if read.outcome != "answered":
            return read
        rows = []
        for r in read.rows:
            own = r.get("uri")
            if not own:
                continue
            own = str(own)
            rest = [str(u) for u in (r.get("chain") or []) if u and str(u) != own]
            rows.append({"iri": own, "chain": [own] + rest})
        return MeshResult.answered(rows) if rows else MeshResult.empty()

    def classes_named(self, initiator: Initiator, names: Sequence[str]) -> MeshResult:
        """Does a class exist by this name? (SDK 0.9.36)

        Rows are `{"name", "uris"}`, one per distinct name in the order first asked, and `uris` is
        `[]` when no class matches. A `prefix:Local` name also matches a class whose uri ends in
        `/prefix#Local`; every other name matches by equality only. Nothing is cut.

        A bad argument raises `ValueError` after the identity check and before any read.
        """
        self._admit(initiator, "classes_named")
        if isinstance(names, (str, bytes)):
            raise ValueError(  # noqa: TRY004 (the SDK's error for a bad argument)
                "classes_named: names is one string; pass a sequence of names")
        asked = list(names)
        if not asked:
            raise ValueError("classes_named: names is empty")
        if not all(isinstance(n, str) and n.strip() for n in asked):
            raise ValueError("classes_named: every name must be a string that is not blank")
        asked = list(dict.fromkeys(asked))
        read = self._read("classes_named", CLASSES_NAMED_CYPHER,
                          asked=[{"name": n, "suffix": _curie_suffix(n)} for n in asked])
        if read.outcome not in ("answered", "empty"):
            return read
        uris = {r["name"]: sorted(set(r["uris"])) for r in read.rows}
        return MeshResult.answered([{"name": n, "uris": uris.get(n, [])} for n in asked])

    def class_edges(
        self,
        initiator: Initiator,
        uris: Sequence[str],
        *,
        ancestors_of: str | None = None,
        max_hops: int = 8,
    ) -> MeshResult:
        """The class map in one read: the classes asked for, the `subClassOf` walk up from
        `ancestors_of`, and their edges.

        Rows are `{"kind": "node", "uri", "labels"}` sorted by uri, then `{"kind": "edge",
        "source", "target", "relationship"}` sorted by those three. A neighbour outside `uris`
        appears only in an edge. Nothing is ever cut, and what is not a class is never echoed.

        **NO PER-CLASS GATE.** A caller that shows these rows to a person applies its own.

        A bad argument raises `ValueError` before any read. This is iagent-mesh-sdk #41's contract.
        """
        self._require_person(initiator, "graph.class_edges")
        return self.class_edges_for_nobody(uris, ancestors_of=ancestors_of, max_hops=max_hops)

    def class_edges_for_nobody(
        self, uris: Sequence[str], *, ancestors_of: str | None = None, max_hops: int = 8,
    ) -> MeshResult:
        """`class_edges` for a caller who has no identity: the fleet's own read, for a route that
        answers an anonymous caller.

        saf's gate ruling 1: no `Initiator` is ever built for nobody, and there is no sentinel
        subject. The read runs as the fleet, and the ROUTE asks `can_view` with no grants about
        every class before it leaves. The SDK admits no service to `class_edges`, so this takes no
        identity and is not part of `MeshGraph`. Its callers are a closed list, held by
        `tests/test_decision_subgraph.py`.
        """
        if isinstance(uris, str):
            # The SDK's contract names ValueError for this too.
            raise ValueError("class_edges: uris must be a sequence of uris, not one str")  # noqa: TRY004
        asked = list(uris)
        if not asked:
            raise ValueError("class_edges: uris is empty")
        if any(not isinstance(u, str) or not u.strip() for u in asked):
            raise ValueError("class_edges: uris holds a blank entry")
        if ancestors_of is not None and (
                not isinstance(ancestors_of, str) or not ancestors_of.strip()):
            raise ValueError("class_edges: ancestors_of is blank")
        lo, hi = PATH_HOP_BOUNDS
        if not isinstance(max_hops, int) or isinstance(max_hops, bool) or not lo <= max_hops <= hi:
            raise ValueError(f"class_edges: max_hops must be an int in [{lo}, {hi}]")
        read = self._read("class_edges", CLASS_EDGES_CYPHER.replace("$MAXHOPS$", str(max_hops)),
                          uris=sorted(set(asked)), ancestors_of=ancestors_of)
        if read.outcome != "answered":
            return read
        nodes: dict[str, list[str]] = {}
        edges: set[tuple[str, str, str]] = set()
        for r in read.rows:
            if r.get("uri"):
                nodes[r["uri"]] = sorted(r.get("labels") or [])
            edge = (r.get("source"), r.get("target"), r.get("relationship"))
            if all(edge):
                edges.add(edge)
        rows = [{"kind": "node", "uri": u, "labels": nodes[u]} for u in sorted(nodes)]
        rows += [{"kind": "edge", "source": s, "target": t, "relationship": rel}
                 for s, t, rel in sorted(edges)]
        return MeshResult.answered(rows) if rows else MeshResult.empty()

    def not_offered(self, initiator: Initiator) -> MeshResult:
        """The verb IRIs registered with `offered = false` (SDK 0.9.34). Rows are `{"verb_iri"}`.

        `empty` is checked-and-nothing-withheld; `failed` and `unreachable` are unread, and what
        to do then is the caller's decision.
        """
        self._admit(initiator, "not_offered")
        read = self._read("not_offered", NOT_OFFERED_CYPHER)
        if read.outcome != "answered":
            return read
        rows = [{"verb_iri": str(r["verb_iri"])} for r in read.rows if r.get("verb_iri")]
        return MeshResult.answered(rows) if rows else MeshResult.empty()

    def labels_for(self, initiator: Initiator, uris: Sequence[str]) -> MeshResult:
        """Labels of `OntologyClass` nodes (SDK 0.9.34). Rows are `{"uri", "label"}`.

        A URI that is not a class, or a class with no label, yields no row and is never echoed.
        An empty `uris` raises `ValueError` before any read.
        """
        self._admit(initiator, "labels_for")
        asked = [str(u) for u in uris if u]
        if not asked:
            raise ValueError("labels_for: uris is empty")
        read = self._read("labels_for", LABELS_FOR_CYPHER, uris=asked)
        if read.outcome != "answered":
            return read
        rows = [
            {"uri": str(r["uri"]), "label": str(r["label"])}
            for r in read.rows
            if r.get("uri") and r.get("label")
        ]
        return MeshResult.answered(rows) if rows else MeshResult.empty()

    def verbs_for(self, initiator: Initiator, subject: str, *, max_hops: int) -> MeshResult:
        """Predicates that can operate on `subject`, walking the ancestor chain.

        **THE ROUTE'S ROW, AND THE ROUTE'S WALK.** SDK 0.9.8 widened this method's row to the
        fourteen fields `/find_compatible_verbs` returns. `VERBS_FOR_CYPHER` is that route's LEG 1,
        so `hops` is the same shortest-path distance. One statement, so the walk failing
        and the edge read failing are one `failed`, never an empty list: the silent narrowing the
        `ancestors` docstring refuses is still refused.

        **ALL THREE LEGS, ONE STATEMENT.** LEG 1 (coverage, `compatibility` `'subject'`), LEG 2
        (parameterisation, `'referent'`) and LEG 3 (universal referent, `'universal'`) are joined
        with `UNION ALL` and sent once, as the route sends them with its switch off. A LEG 3 row was
        admitted by the referent's flag, with no walk, and reports `hops` as `None`: absence, never
        a number a caller could sort or compare. The caller dedupes across legs; this method
        returns the rows as the store gives them, in leg order.

        **AS THE STORE HOLDS IT.** `required_args` comes back as the relationship carries it, which
        for some registrars is a comma-joined string; the route folds that into a list, as it
        always has. `domains` and `slots` are coalesced in the statement.
        """
        self._require_person(initiator, "verbs_for")
        lo, hi = PATH_HOP_BOUNDS
        if not isinstance(max_hops, int) or isinstance(max_hops, bool) or not lo <= max_hops <= hi:
            return MeshResult.failed(f"verbs_for: max_hops must be an int in [{lo}, {hi}]")
        cypher = (
            VERBS_FOR_CYPHER.rstrip("\n") + "\nUNION ALL" + VERBS_FOR_LEGS_AFTER_COVERAGE_CYPHER
        ).replace("$MAXHOPS$", str(max_hops))
        return self._read("verbs_for", cypher, subject_uri=subject)

    def classes_with_a_verb(
        self, initiator: Initiator, domains: Sequence[str], *, include_referents: bool = False
    ) -> MeshResult:
        """Classes carrying a verb in these domains — the productive-option gate.

        **ITS CALLER DEGRADES OPEN AND THIS OPERATION DOES NOT.** An empty means *do not filter*,
        because failing closed empties the candidate pool and takes routing down globally. That
        disposition belongs to the caller and is written at the call site; reporting `failed`
        honestly here is what lets the caller make it. An exemption from the result type would hide
        the one decision worth showing.

        **`include_referents` SELECTS BETWEEN TWO DIFFERENT QUESTIONS AND THE DEFAULTS DISAGREE.**

            True   *may the resolver OFFER this class?* — a declared `mesh:ResolvableReferent` is
                   groundable on purpose ("lot 4" is a real thing a caller names), so it belongs in
                   the candidate pool. This is the productive-option gate's question.
            False  *can this class be ANSWERED?* — a referent is precisely a class that grounds and
                   cannot be answered, so it must not count as served. The post-preemption check.

        The Protocol declares `include_referents: bool = False`; `main.py`'s `_served_class_uris`
        declares `= True`. **This implementation takes the Protocol's**, because the Protocol is the
        contract — but the two disagree, and the operation's own one-line summary calls it *"the
        productive-option gate"*, which is the `True` question. One of the three is wrong and it is
        not this lane's to rule.

        **THE TRAP IS DELAYED, WHICH IS WHY IT IS FLAGGED RATHER THAN LEFT.** Measured 2026-09-04:
        the referent set is EMPTY in the live graph, so today both questions return the same answer
        and a caller taking the wrong default looks correct. The day someone declares a referent —
        which the ruling says is the RIGHT thing to do — the wrong default silently stops abstaining,
        and nothing goes red. Doing the correct thing would disable the protection.

        **A BLANK DOMAIN MATCHES NOTHING.** A list of only blank names is `empty`, and the store is
        not asked. No list, or an empty one, is every domain (saf, 2026-12-25).
        """
        self._admit(initiator, "classes_with_a_verb")
        sent = list(domains or [])
        scoped = [d.upper() for d in sent if d and d.strip()]
        if sent and not scoped:
            # Only blank names. `[]` means every domain, so this list is never sent on as `[]`.
            self._report("classes_with_a_verb: not read, reason=blank_domains")
            return MeshResult.empty()
        return self._read(
            "classes_with_a_verb",
            CLASSES_WITH_A_VERB_CYPHER,
            domains=scoped,
            # THE NULL ROOT IS THE SWITCH. `False` must not merely omit referents from a
            # post-filter; it must ask a different question of the graph.
            referent_root=RESOLVABLE_REFERENT_ROOT if include_referents else None,
        )

    def classes_with_a_verb_for_explain(self, initiator: Initiator, domains: Sequence[str]) -> MeshResult:
        """The OFFER question for an explain-worded question: `classes_with_a_verb` with
        `include_referents=True`, plus every class the universal verb serves (architect, 2026-12-31).

        **A METHOD OF ITS OWN, SO THE PROTOCOL'S OPERATION IS UNCHANGED.** The SDK's `MeshGraph`
        declares `classes_with_a_verb` and its signature, and a new parameter there is an SDK
        release. This is the same read, admitted under the same name, so a service that may ask
        the offer question may ask this one and no other may.

        **ONLY THE OFFER QUESTION HAS THIS FORM.** "Can this class be answered?" never counts the
        universal verb, so there is no `include_referents` here. Blank domains are read as above.
        """
        self._admit(initiator, "classes_with_a_verb")
        sent = list(domains or [])
        scoped = [d.upper() for d in sent if d and d.strip()]
        if sent and not scoped:
            self._report("classes_with_a_verb_for_explain: not read, reason=blank_domains")
            return MeshResult.empty()
        return self._read(
            "classes_with_a_verb_for_explain",
            CLASSES_WITH_A_VERB_FOR_EXPLAIN_CYPHER,
            domains=scoped,
            referent_root=RESOLVABLE_REFERENT_ROOT,
        )

    def operable_subjects(self, initiator: Initiator, domain: Optional[str]) -> MeshResult:
        """Classes carrying at least one registered verb, domain-scoped.

        Filtered for THIS initiator — which is why identity is an argument rather than ambient.

        `None` is every domain. A blank name matches nothing, and the store is not asked.
        """
        self._require_person(initiator, "operable_subjects")
        if domain is not None and not domain.strip():
            self._report("operable_subjects: not read, reason=blank_domains")
            return MeshResult.empty()
        return self._read("operable_subjects", OPERABLE_SUBJECTS_CYPHER, domain=domain)

    def edge(self, initiator: Initiator, subject: str, verb: str) -> MeshResult:
        """Resolve one predicate edge, cheapest by cost class."""
        self._require_person(initiator, "edge")
        return self._read(
            "edge",
            """
            MATCH (s:OntologyClass {uri: $subject})-[r]->(o:OntologyClass)
            WHERE r.iri = $verb
            RETURN r.iri AS verb_iri, type(r) AS verb_type, o.uri AS output_uri,
                   coalesce(r.cost_class, 'slow') AS cost_class,
                   r.endpoint_url AS endpoint_url
            ORDER BY CASE coalesce(r.cost_class, 'slow')
                       WHEN 'fast' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END ASC
            LIMIT 1
            """,
            subject=subject,
            verb=verb,
        )

    def path(
        self, initiator: Initiator, start: str, end: str, *, cost_classes: Sequence[str]
    ) -> MeshResult:
        """Shortest composition from `start` to `end` within the allowed cost classes."""
        self._require_person(initiator, "path")
        allowed = [c for c in (cost_classes or ()) if c in VALID_COST_CLASSES]
        if not allowed:
            # AN UNKNOWN COST CLASS IS NOT A SILENT WIDENING. Falling back to "all of them" would
            # answer a question nobody asked, using a permission the caller did not give.
            return MeshResult.failed(
                f"path: no recognised cost class in {list(cost_classes or ())!r}; "
                f"valid are {list(VALID_COST_CLASSES)!r}"
            )
        return self._read(
            "path",
            build_path_cypher(PATH_MAX_HOPS),
            start_uri=start,
            end_uri=end,
            allowed_cost_classes=allowed,
        )

    def providers_for(self, initiator: Initiator, verb: str) -> MeshResult:
        """Engines registered as providers of `verb`.

        Built with `providers_subject_uri`, only the edges leaving that class; without it, every
        class counts.

        **THREE STATES, OF WHICH ONLY TWO ARE CACHEABLE** — and this implementation holds no cache
        at all, which is the cheapest way to obey that. `registered` and `none-registered` are
        checked answers; `unreachable` is not an answer. Caching it would silence enumeration for a
        whole TTL, which is exactly how a failed lookup came to render as *"no provider is
        registered"*. Any cache layered above this MUST read `outcome` before storing.
        """
        self._admit(initiator, "providers_for")
        if self._providers_subject_uri is None:
            return self._read("providers_for", PROVIDERS_FOR_CYPHER, verb=verb)
        return self._read("providers_for", PROVIDERS_FOR_SUBJECT_CYPHER,
                          verb=verb, subject_uri=self._providers_subject_uri)

    def data_assets_for(self, initiator: Initiator, iri: str) -> MeshResult:
        """Physical dataset URNs behind an ontology IRI."""
        self._require_person(initiator, "data_assets_for")
        return self._read("data_assets_for", DATA_ASSETS_CYPHER, uri=iri)

    def registry(self, initiator: Initiator) -> MeshResult:
        """Which personas and domains are active.

        TWO VIEWS, ONE RESULT, and a partial answer is a FAILURE rather than half a registry: a
        caller told which personas exist but not which domains would filter against a set it
        cannot see.
        """
        self._admit(initiator, "registry")
        if not (self._persona_cypher and self._domain_cypher):
            return MeshResult.unreachable(
                "registry: the persona/domain views were not supplied to this implementation"
            )
        personas = self._read("registry(personas)", self._persona_cypher)
        if personas.outcome in ("failed", "unreachable"):
            return personas
        domains = self._read("registry(domains)", self._domain_cypher)
        if domains.outcome in ("failed", "unreachable"):
            return domains
        rows = [{"kind": "persona", **r} for r in personas.rows]
        rows += [{"kind": "domain", **r} for r in domains.rows]
        return MeshResult.answered(rows) if rows else MeshResult.empty()

    def is_safety_critical(self, initiator: Initiator, *, mpn: str, domain: str) -> MeshResult:
        """Declared, and DELIBERATELY NOT ANSWERED: always `unreachable`, never a verdict.

        TYPE NOW, ROUTE LATER (architect ruling 2026-10-30, quoted in the SDK Protocol's
        docstring). The one decision-maker is `agent_fleet/safety_agent/safety_critical.py`, and
        `tests/safety/test_the_safety_critical_rule_is_the_only_decision.py` reds on a second one.
        Answering here, from the graph or from that rule, would be that second decision or a
        producer wiring that nobody has ruled. `unreachable` is the SDK's "not an answer", the
        same refusal `registry` gives when it lacks its views, and the SDK's offline conformance
        accepts it where it refuses `NotImplementedError`.
        """
        self._require_person(initiator, "is_safety_critical")
        return MeshResult.unreachable(
            "is_safety_critical: declared but not routed (type now, route later); "
            "ask the safety engine's rule"
        )

    # ── the shape of a domain: a person only, within a time limit (SDK 0.9.38) ──────────────

    def shape(
        self, initiator: Initiator, *, within: str, touching: Optional[str] = None
    ) -> MeshResult:
        """The label sets and links whose nodes all carry `within`; with `touching`, only those
        around that label. One row, or `empty` when no node carries the labels asked for."""
        self._require_person(initiator, "graph.shape")
        w = _label(within, "within")
        links = "RETURN DISTINCT labels(a) AS source, type(r) AS verb, labels(b) AS target"
        if touching is None:
            asked = f"n:`{w}`"
            around = [f"MATCH (a:`{w}`)-[r]->(b:`{w}`) {links}"]
        else:
            t = _label(touching, "touching")
            asked = f"n:`{w}`:`{t}`"
            around = [f"MATCH (a:`{w}`:`{t}`)-[r]->(b:`{w}`) {links}",
                      f"MATCH (a:`{w}`)-[r]->(b:`{w}`:`{t}`) {links}"]
        ended, read = self._read_in_time("graph.shape", [
            (f"MATCH ({asked}) RETURN DISTINCT labels(n) AS labels", {}), *((c, {}) for c in around)])
        if ended is not None:
            return ended
        nodes, *found = read
        if not nodes:
            return MeshResult.empty()
        edges = {(_label_set(row["source"]), row["verb"], _label_set(row["target"]))
                 for rows in found for row in rows}
        sets = {_label_set(row["labels"]) for row in nodes}
        sets |= {end for a, _verb, b in edges for end in (a, b)}
        return MeshResult.answered([{"labels": tuple(sorted(sets)), "links": tuple(sorted(edges))}])

    def labels_of(self, initiator: Initiator, *, within: str, uri: str) -> MeshResult:
        """The label set of each node in `within` whose `uri` is the one given."""
        self._require_person(initiator, "graph.labels_of")
        w = _label(within, "within")
        if not isinstance(uri, str) or not uri.strip():
            raise ValueError("uri is blank")
        ended, read = self._read_in_time("graph.labels_of", [
            (f"MATCH (n:`{w}` {{uri: $uri}}) RETURN labels(n) AS labels", {"uri": uri})])
        if ended is not None:
            return ended
        rows = [{"labels": _label_set(row["labels"])} for row in read[0]]
        return MeshResult.answered(rows) if rows else MeshResult.empty()
