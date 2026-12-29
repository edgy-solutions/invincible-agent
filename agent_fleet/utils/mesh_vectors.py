"""The fleet's `MeshVectors` implementation — the reader half of the marker contract.

**IT LIVES IN `utils` BECAUSE A SECOND ENGINE READS THROUGH IT** (moved from
`ontology_service/` 2026-10-04). Every engine image copies `agent_fleet/utils/` to `/app/utils/`
(`Dockerfile.agent`) and copies only its OWN engine directory besides, so a reader under
`ontology_service/` was importable by engine-o alone. Engine W's knowledge search is the second
caller, behind `KNOWLEDGE_SEARCH_VIA_MESH`. One implementation, so both engines get the marker
check, the person guard and the marked degradation from the same lines.

**THIS MODULE IMPORTS NO DRIVER.** The Weaviate client, the filter factory and the metadata-query
factory are INJECTED, the same shape `state_sparql` and `sustainment_instance_provider` already use
here — which is why this file can be exercised by a test where `main.py` needs a stub harness. The
driver stays in `main.py`, which is the one place engine-o is entitled to hold one.

WHAT THE CONTRACT ASKS FOR, and where each part lives:

    identity is an argument         every operation takes `Initiator` and REFUSES `kind="service"`
    the return says WHETHER         MeshResult: answered | empty | failed | unreachable
    the return says HOW             `mode`: "hybrid" when the vector was used, "bm25" when the
                                    embedding endpoint failed and we degraded — never silent
    the request says WHICH SEARCH   `mode=` "vector_only" (near_vector) or "hybrid" (vector + BM25
                                    in one ranking); a different axis from the result's `mode`
    the request may RESTRICT        `metadata_filters`: scalar = equal, set/sequence = membership,
                                    AND-ed with the domain filter and with each other
    the implementation owns embed   `embedding_model` is the SERVED identity from the response,
                                    never `DEFAULT_EMBED_MODEL`
    the marker is checked AT OPEN   once per collection, before the first search

**MOVED TO `marker_predates_collection` AT `v0.9.2`**, the release that renamed it. (The
fleet pin moved on past it — v0.9.3 on 2026-09-19 — so this line says WHERE THE RENAME
HAPPENED and no longer claims to name the current pin; the appositive was true when
written and the next pin falsified it without touching this file.) It was
`marker_is_stale` — a name asserting a CONCLUSION the predicate cannot reach, since what it
computes is *absent-or-older-than-the-oldest-object*. The old name survives as a deprecating alias
**only until this caller moved**, which is now: expand/contract with a live consumer, and this lane
was the consumer. The alias can contract in the next release.

**WHAT THIS READER CANNOT PROVE, stated because a populated field invites the opposite inference:**
a non-stale verdict is UNPROVEN, never freshness. doc-tools replaces objects on deterministic
UUIDs and Weaviate preserves `creationTimeUnix` across a replace — measured 2026-09-15, 132 of 132
`Predicate` rows carried an update later than their creation, the widest gap 81 days. So the
oldest-object proxy does not move while the vectors underneath are rewritten.
"""
from __future__ import annotations

from collections.abc import Mapping, Set
from types import MappingProxyType
from typing import Any, Callable, Optional, Sequence

from iagent_mesh.interfaces import (  # noqa: F401 — CollectionMarker is part of the surface
    CollectionMarker,
    CorruptCollectionMarker,
    Initiator,
    MESH_COLLECTION_META,
    VectorField,
    marker_predates_collection,
    read_collection_marker,
)
from iagent_mesh.results import MeshResult

from .failure_text import failure

#: The vocabulary THIS interface declares. Conformance asserts an implementation emits only these,
#: which is why the pair lives here rather than in a central enum nobody owns.
MODES = ("hybrid", "bm25")

#: What a CALLER may ask for (SDK 0.9.8). A different axis from `MODES`, which is what HAPPENED.
#:
#: ⚠ THE REPORT HAS NO WORD FOR A HEALTHY `vector_only` SEARCH, and that is the interface's, not
#: this file's to fix: `MODES` is ("hybrid", "bm25") and conformance refuses any other value. So a
#: `vector_only` search that used its vector reports "hybrid" — read it as "the vector was used,
#: nothing degraded", never as "a lexical signal was blended in". "bm25" keeps its one meaning on
#: both requests: the embed failed and the search fell back.
REQUEST_MODES = ("vector_only", "hybrid")

#: The settings a failed Weaviate call is reported against. An engine passes these on and names none.
ADDRESS_SETTINGS = ("WEAVIATE_HTTP_HOST", "WEAVIATE_GRPC_HOST")


class MarkerMismatch(RuntimeError):
    """The collection was written by a different model than this reader embeds with.

    A REFUSAL NAMING BOTH, at open, before a single search. Opening anyway would search a space
    the query vector does not live in and return plausible neighbours — the failure this whole
    mechanism exists to end, and the one that looks like a working system.
    """


def _only_blank(domains: Sequence[str]) -> bool:
    """True for a list that names at least one domain and in which every name is blank once
    trimmed. False for an empty list, which is a caller that gave no scope."""
    return bool(domains) and not any((d or "").strip() for d in domains)


class WeaviateVectors:
    """`MeshVectors` over an injected Weaviate client."""

    MODES = MODES

    def __init__(
        self,
        *,
        client: Any,
        embed: Callable[[str], Any],
        filters: Any,
        metadata: Callable[..., Any],
        fetch_marker: Optional[Callable[[str], Optional[dict]]] = None,
        oldest_object_unix_ms: Optional[Callable[[str], Optional[int]]] = None,
        report: Optional[Callable[[str], None]] = None,
    ) -> None:
        #: `metadata` IS REQUIRED AND DELIBERATELY HAS NO DEFAULT — the driver's
        #: `MetadataQuery`-alike, injected like `filters` so this module still imports no driver.
        #: A default of None would let a caller omit it and get rows that look complete and carry
        #: no ranking: the omission would be invisible at construction, invisible in the row shape
        #: (the `score` key is present either way), and visible only as an empty column in a
        #: decision-path panel nobody is reading at the time. Required makes it a TypeError at the
        #: construction site instead — the one place that can still fix it.
        self._client = client
        self._embed = embed
        self._filters = filters
        self._metadata = metadata
        self._fetch_marker = fetch_marker
        self._oldest = oldest_object_unix_ms
        self._report = report or (lambda _m: None)
        self._opened: dict[str, None] = {}
        self._embedding_model: Optional[str] = None
        self._closed = False

    @classmethod
    def for_client(
        cls,
        *,
        client: Any,
        embed: Callable[[str], Any],
        fetch_marker: Callable[[str], dict | None] | None = None,
        oldest_object_unix_ms: Callable[[str], int | None] | None = None,
        report: Callable[[str], None] | None = None,
    ) -> WeaviateVectors:
        """Construct against a REAL Weaviate client, resolving `filters`/`metadata` from the
        driver itself. The one place in this file that imports `weaviate.classes` — named for it,
        so the import is visible at its call site rather than hidden behind a default.

        **ASKED FOR BY NAME, 2026-12-11** — `invincible-agent/lane/sdk`'s packet: three engine
        call sites (`weaviate_expert/service.py`, `ontology_service/main.py` x2) import
        `weaviate.classes` for no reason other than to hand `wvc.query.Filter` and
        `wvc.query.MetadataQuery` through to `__init__` unevaluated — this collapses all three to
        a call here instead.

        `__init__` itself is UNCHANGED: `filters`/`metadata` stay required there, with no default,
        for exactly the reason its own comment gives — a caller constructing directly and testing
        with fakes should still get a `TypeError` for omitting either, not a silent scoreless
        result. This method is a second, additional entry point, not a relaxation of the first.
        """
        import weaviate.classes as wvc  # the one import in this file -- see docstring above

        return cls(
            client=client,
            embed=embed,
            filters=wvc.query.Filter,
            metadata=wvc.query.MetadataQuery,
            fetch_marker=fetch_marker,
            oldest_object_unix_ms=oldest_object_unix_ms,
            report=report,
        )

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

    # ── the embedding contract ──────────────────────────────────────────────────────────────

    @property
    def embedding_model(self) -> str:
        """The model this implementation ACTUALLY embeds with, observed rather than declared.

        `None` until the first observation: a reader that answers before it has embedded anything
        would be reporting its constant, which is the whole defect.
        """
        return self._embedding_model or ""

    # ── open ────────────────────────────────────────────────────────────────────────────────

    def _ensure_opened(self, collection: str, observed_model: str, observed_dim: int) -> None:
        """Verify the marker ONCE per collection, before the first search.

        THREE STATES, and the third is the one that bites:

            matching      open
            mismatching   REFUSE, naming both
            absent        open, and REPORT THE GAP ONCE

        Absent must never be silently treated as matching. Readers land before writers, so absent
        is the normal early state — and a tolerance that says nothing is indistinguishable from a
        check that passed.
        """
        if collection in self._opened:
            return

        raw = self._fetch_marker(collection) if self._fetch_marker else None
        try:
            marker = read_collection_marker(raw)
        except CorruptCollectionMarker as exc:
            # OURS AND UNREADABLE is a FAILURE, not a gap. Nobody-wrote-one and
            # something-wrote-ours-badly want opposite behaviours.
            raise MarkerMismatch(
                f"{collection}: the collection marker is present and unreadable ({exc}). "
                f"A malformed marker is not an absent one."
            ) from exc

        if marker is None:
            self._report(
                f"{collection}: no {MESH_COLLECTION_META} marker — the collection cannot say which "
                f"model produced its vectors. Opening with model={observed_model!r}; this is a GAP, "
                f"not agreement."
            )
        else:
            if marker.model != observed_model:
                raise MarkerMismatch(
                    f"{collection}: written with model={marker.model!r} "
                    f"(version={marker.version!r}, by={marker.written_by!r}); this reader embeds "
                    f"with model={observed_model!r}. Refusing before the first search."
                )
            if marker.dimension != observed_dim:
                raise MarkerMismatch(
                    f"{collection}: marker declares dimension={marker.dimension}, this reader "
                    f"produced {observed_dim}. The vectors and the query do not share a space."
                )
            oldest = self._oldest(collection) if self._oldest else None
            if marker_predates_collection(marker, oldest):
                self._report(
                    f"{collection}: the marker predates the collection's oldest object — it may "
                    f"describe vectors that no longer exist. Treating as ABSENT."
                )
        self._opened[collection] = None

    # ── operations ──────────────────────────────────────────────────────────────────────────

    def collection_present(self, initiator: Initiator, *, collection: str) -> MeshResult:
        """Is the collection there at all — the guard that separates *nothing matched* from
        *nothing to match against*.

        No client configured is `unreachable`, as in `fields` and `store_answers`: nothing was
        asked. A 502, 503 or 504 is `unreachable` too, here and in `fields` (SDK 0.9.32):
        a gateway in front of the store gives those three, and it gives them because it did not
        reach the store. Every other status is the store's own answer and stays `failed`.
        """
        self._require_person(initiator, "collection_present")
        if self._client is None:
            return MeshResult.unreachable(
                f"collection_present({collection}): no Weaviate client is configured"
            )
        try:
            present = bool(self._client.collections.exists(collection))
        except Exception as exc:
            # ASKED AND RAISED is `failed`; COULD NOT BE ASKED is `unreachable` (SDK 0.9.31).
            outcome = MeshResult.unreachable if _could_not_be_asked(exc) else MeshResult.failed
            return outcome(f"collection_present({collection}): {type(exc).__name__}: {exc}")
        return (
            MeshResult.answered([{"collection": collection, "present": True}])
            if present
            else MeshResult.empty()
        )

    def fields(self, initiator: Initiator, *, collection: str) -> MeshResult:
        """The properties the collection declares, as `VectorField(name, data_type)` rows.

        `data_type` is Weaviate's own name for the type (`TEXT`, `TEXT_ARRAY`, ...): the enum
        member's name, which is what the direct `config.get()` walk this replaces printed.

        FOUR OUTCOMES, the SDK's 0.9.31 table. `answered` with the rows. `empty` for a collection
        that exists and declares none. `failed` when there is no such collection, with a detail
        that names it: the caller asked about the wrong thing, and one that must branch on absence
        asks `collection_present`. `failed` too when the store was asked and raised.
        `unreachable` with no client, or when the store could not be asked at all; that includes
        a gateway's 502, 503 or 504 (the SDK's 0.9.32 table).
        """
        self._require_person(initiator, "fields")
        if self._client is None:
            return MeshResult.unreachable(f"fields({collection}): no Weaviate client is configured")
        try:
            present = bool(self._client.collections.exists(collection))
        except Exception as exc:  # noqa: BLE001 — sorted below into the two outcomes
            outcome = MeshResult.unreachable if _could_not_be_asked(exc) else MeshResult.failed
            return outcome(f"fields({collection}): {type(exc).__name__}: {exc}")
        if not present:
            return MeshResult.failed(f"fields({collection}): no such collection")
        try:
            config = self._client.collections.get(collection).config.get()
            rows = [
                VectorField(name=str(p.name), data_type=_data_type_name(p.data_type))
                for p in (config.properties or ())
            ]
        except Exception as exc:  # noqa: BLE001 — sorted below into the two outcomes
            outcome = MeshResult.unreachable if _could_not_be_asked(exc) else MeshResult.failed
            return outcome(f"fields({collection}): {type(exc).__name__}: {exc}")
        return MeshResult.answered(rows) if rows else MeshResult.empty()

    # ── the store itself: no initiator, never raises (SDK 0.9.30) ───────────────────────────

    def store_answers(self) -> MeshResult:
        """Does Weaviate answer right now? `answered` or `unreachable`.

        `answered` carries the one acknowledgement row the SDK's text names, `{"answers": True}`.

        The client's own `is_ready()`. A false reading and a raise are both `unreachable`: the
        Protocol has no `failed` for a probe, and this never raises.
        """
        if self._client is None:
            return MeshResult.unreachable("store_answers: no Weaviate client is configured")
        if self._closed:
            return MeshResult.unreachable("store_answers: this instance closed its Weaviate client")
        try:
            ready = bool(self._client.is_ready())
        except Exception as exc:  # noqa: BLE001 — whatever the client raises, the store did not answer
            return MeshResult.unreachable(f"store_answers: {type(exc).__name__}: {exc}")
        if not ready:
            return MeshResult.unreachable("store_answers: Weaviate reports it is not ready")
        return MeshResult.answered([{"answers": True}])

    def close(self) -> None:
        """Close the client this instance was handed. Never raises; a second call does nothing.

        THE CLIENT IS THE INJECTED ONE, so closing here closes it for whoever else holds it:
        call this where the process owns the client's lifetime (app shutdown), not per request.
        A close that raises is reported through `report` and swallowed, as the Protocol requires.
        """
        if self._client is None or self._closed:
            return
        self._closed = True
        try:
            self._client.close()
        except Exception as exc:  # noqa: BLE001 — shutdown must not become a second failure
            said = failure(exc, *ADDRESS_SETTINGS)
            self._report(f"close: the Weaviate client raised on close: {said}")

    def nominate(
        self,
        initiator: Initiator,
        *,
        collection: str,
        text: str,
        domains: Sequence[str] = (),
        limit: int = 10,
        mode: str = "vector_only",
        metadata_filters: Mapping[str, object] = MappingProxyType({}),
    ) -> MeshResult:
        """Candidate rows for a phrase, within one collection and across the given domains.

        `domains` IS A SEQUENCE and the singular form would be a regression: both live call sites
        scope by an entitlement LIST, and a per-domain loop would return separately-ranked results
        whose scores are not comparable across calls.

        `mode` IS A REQUEST and the default is the SDK's, `"vector_only"`. ⚠ The SDK calls that
        "today's only behaviour", and FOR THIS IMPLEMENTATION IT WAS NOT: until 0.9.8 this method
        ran `hybrid` whenever it had a vector. Engine-o's class pool therefore passes
        `mode="hybrid"` explicitly; a caller that took the new default would change its ranking
        without changing a line.
        """
        self._require_person(initiator, "nominate")
        if mode not in REQUEST_MODES:
            # A REQUEST OUTSIDE THE VOCABULARY IS THE CALLER'S DEFECT, not a substrate outcome, so
            # it raises rather than returning `failed` — a 503 would send someone to the store.
            raise ValueError(f"nominate: mode={mode!r} is not one of {REQUEST_MODES}")
        restrict = self._metadata_parts(metadata_filters)

        if _only_blank(domains):
            # A BLANK DOMAIN NEVER WIDENS A READ (saf, 2026-12-25). A list whose every name is blank
            # is a scope that matches nothing, not a missing scope: answered without asking the
            # store. `domains=()` keeps its meaning, a caller that gave no scope.
            self._report(f"nominate({collection}): not searched, reason=blank_domains")
            return MeshResult.empty()

        try:
            if not self._client.collections.exists(collection):
                return MeshResult.empty()
        except Exception as exc:
            return MeshResult.unreachable(f"nominate({collection}): {type(exc).__name__}: {exc}")

        if restrict is None:
            # A MEMBERSHIP IN THE EMPTY SET MATCHES NOTHING, which is an answer and not an error:
            # a computed set can legitimately come out empty, and querying with `contains_any([])`
            # is a shape the driver need not accept. Empty without a search, so no `mode`.
            return MeshResult.empty()

        # ── the embedding, and the identity that came with it ──
        # `reported`, NOT `mode`: the request parameter shares the SDK's name, and reusing it for the
        # report overwrote the request before the search read it (caught 2026-10-04, every
        # `vector_only` call ran hybrid while the old score arms stayed green).
        reported = "hybrid"
        try:
            obs = self._embed(text)
            vector = list(obs.vector)
            self._embedding_model = obs.served or obs.requested
            observed_dim = obs.dimension
        except Exception as exc:
            # A DEGRADED RETRIEVAL IS A MARKED SUCCESS, NEVER AN UNMARKED ONE. The fleet ran
            # sixty-seven days BM25-only with nothing in any result saying so.
            reported, vector, observed_dim = "bm25", None, 0
            self._report(f"nominate({collection}): embedding failed, degrading to bm25 ({failure(exc, 'LLM_BASE_URL')})")

        if vector is not None:
            try:
                self._ensure_opened(collection, self._embedding_model or "", observed_dim)
            except MarkerMismatch as exc:
                return MeshResult.failed(str(exc), mode=reported)

        try:
            rows = self._search(collection, text, vector, domains, limit, mode, restrict)
        except Exception as exc:
            # A MID-QUERY FAILURE IS A REFUSAL, NEVER AN EMPTY SUCCESS — an empty list here means
            # "nothing matched", and a caller that cannot tell the two apart reads a substrate
            # outage as a confident zero.
            return MeshResult.failed(
                f"nominate({collection}): {type(exc).__name__}: {exc}", mode=reported)

        return MeshResult.answered(rows, mode=reported) if rows else MeshResult.empty(mode=reported)

    # ── the query itself ────────────────────────────────────────────────────────────────────

    def _domain_filter(self, collection: str, domains: Sequence[str]) -> Any:
        """One rule, expressed per collection's own property shape.

        ADR-0009 keeps domain-agnostic predicates visible to scoped callers — the OR of
        `domains contains_any [entitled]` and `domains == []` — and that branch is load-bearing:
        27 of 129 predicates carry no domains (measured 2026-09-14), a fifth of the routing table.
        The class collection has no such branch and needs none: all 21,547 rows carry a domain.

        A list of only blank names never gets here: `nominate` answers it empty. In a mixed list
        the blank names are dropped and the others trimmed.
        """
        scoped = [d.strip().upper() for d in domains if d and d.strip()]
        if not scoped:
            return None
        if collection == "Predicate":
            return self._filters.any_of(
                [
                    self._filters.by_property("domains").contains_any(scoped),
                    self._filters.by_property("domains", length=True).equal(0),
                ]
            )
        prop = self._filters.by_property("domain")
        return prop.equal(scoped[0]) if len(scoped) == 1 else prop.contains_any(scoped)

    def _metadata_parts(self, metadata_filters: Mapping[str, object]) -> Optional[list]:
        """One filter part per key, or None when a membership set is EMPTY (nothing can match).

        A scalar is exact-match; a `Set` or a non-string `Sequence` is membership. A string is a
        scalar: it is a Sequence to Python, and treating it as one would turn `{"doc_id": "TM-1"}`
        into membership in its characters. A `None` or a `Mapping` value has no filter meaning and
        is refused naming the key, rather than sent to the store as `equal(None)`.
        """
        parts: list = []
        for key, value in dict(metadata_filters or {}).items():
            if value is None or isinstance(value, Mapping):
                raise ValueError(
                    f"nominate: metadata_filters[{key!r}] is {type(value).__name__}; a filter "
                    "value is a scalar (equal) or a set/sequence (membership)"
                )
            prop = self._filters.by_property(key)
            if isinstance(value, (Set, Sequence)) and not isinstance(value, (str, bytes)):
                members = list(value)
                if not members:
                    return None
                parts.append(prop.contains_any(members))
            else:
                parts.append(prop.equal(value))
        return parts

    def _search(
        self,
        collection: str,
        text: str,
        vector: Optional[list],
        domains: Sequence[str],
        limit: int,
        mode: str = "vector_only",
        restrict: Sequence[Any] = (),
    ) -> list[dict]:
        handle = self._client.collections.get(collection)
        # FILTERS AND TOGETHER: the domain scope, then each metadata key. `all_of` only when there
        # is more than one part, so an unrestricted call builds exactly the filter it always did.
        parts = [p for p in (self._domain_filter(collection, domains),) if p is not None]
        parts.extend(restrict)
        filters = None if not parts else parts[0] if len(parts) == 1 else self._filters.all_of(parts)
        # THE SCORE IS ASKED FOR, or it does not arrive. Weaviate returns no ranking metadata
        # unless the query requests it, and this method used to return `o.properties` alone — so
        # every row came back scoreless while looking complete. The interface docstring calls the
        # two incumbent call sites "same fields, SAME SCORE KEY", so a scoreless row is not a
        # thinner row, it is a row that does not meet the contract it was written against.
        #
        # WHAT THE LOSS ACTUALLY COSTS, since a missing key reads as a missing nicety: the losers'
        # scores are the PROV-contamination diagnosis (prov#Bundle at 0.66 beating idp#Pipeline),
        # which had to be fished out of a hand-written Weaviate query because the pipeline threw
        # them away. `/resolve` carries the whole pool for exactly that reason.
        nearest = vector is not None and mode == "vector_only"
        if nearest:
            # A NEAR_VECTOR SEARCH RANKS BY DISTANCE, AND ITS `score` IS 0.0, NOT None — Engine W
            # banked that on 2026-06-28 when real hits showed MATCH=0%. So the similarity is asked
            # for as certainty and distance, and lands under the same `score` key below.
            resp = handle.query.near_vector(
                near_vector=vector, limit=limit, filters=filters,
                return_metadata=self._metadata(certainty=True, distance=True),
            )
        elif vector is None:
            resp = handle.query.bm25(
                query=text, limit=limit, filters=filters, return_metadata=self._metadata(score=True)
            )
        else:
            resp = handle.query.hybrid(
                query=text, vector=vector, limit=limit, filters=filters,
                return_metadata=self._metadata(score=True),
            )
        rows: list[dict] = []
        for o in getattr(resp, "objects", []):
            row = dict(getattr(o, "properties", {}) or {})
            md = getattr(o, "metadata", None)
            if nearest:
                retrieved = _similarity(md)
            else:
                retrieved = getattr(md, "score", None) if md is not None else None
            if "score" in row:
                # A STORED PROPERTY WINS, AND THE COLLISION IS REPORTED. `score` is a name a
                # collection is free to own, and overwriting it would replace the store's own
                # datum with a ranking artifact of this one query — silently, in a field whose
                # name gives the reader no way to tell which of the two they are holding.
                #
                # REPORTED RATHER THAN RAISED, because refusing would take routing down over a
                # schema this reader does not control, and the ranking is still available to the
                # caller that wants it. The two branches are sealed separately: an
                # accepting-side-only seal is the defect class this file's own pairs exist for.
                self._report(
                    f"_search({collection}): row carries its own 'score' property "
                    f"({row['score']!r}); the retrieval score ({retrieved!r}) is DROPPED "
                    f"rather than overwriting it"
                )
            else:
                # The key is present even when None — a pure-BM25 path on a scoreless config
                # populates no metadata, and a missing key would make "not ranked" and "not
                # asked for" the same shape to every consumer downstream.
                row["score"] = float(retrieved) if retrieved is not None else None
            rows.append(row)
        return rows


#: The exceptions that mean the request never reached a store that could answer it. Named, not
#: imported: this module takes its client by injection and imports no driver.
#: Any other exception means the store was asked and the call raised.
#:
#: The last two are the HTTP library's names, not the vector client's. The client maps only
#: three transport errors to its own classes and re-raises every other one raw; of those, a
#: connection that timed out before it opened and a pool with no connection to give are the two
#: where nothing was sent. A read error, a write timeout or a protocol error may have reached
#: the store, so they stay `failed`.
_NOT_ASKED = frozenset({
    "WeaviateConnectionError",
    "WeaviateClosedClientError",
    "WeaviateStartUpError",
    "WeaviateGRPCUnavailableError",
    "WeaviateTimeoutError",
    "ConnectTimeout",
    "PoolTimeout",
})


#: The client's own error for an HTTP status it did not expect, and the three statuses of it
#: that a gateway in front of the store gives when it did not reach the store. Named, like the
#: set above. With any other status the store was asked and answered, so the call is `failed`.
_STATUS_ERROR = "UnexpectedStatusCodeError"
_GATEWAY_STATUSES = frozenset({502, 503, 504})


def _could_not_be_asked(exc: BaseException) -> bool:
    """`unreachable` (true) or `failed` (false) for an exception the client raised."""
    if isinstance(exc, (ConnectionError, TimeoutError)):
        return True
    names = {c.__name__ for c in type(exc).__mro__}
    if _STATUS_ERROR in names:
        status = getattr(exc, "status_code", None)
        return isinstance(status, int) and status in _GATEWAY_STATUSES
    return bool(names & _NOT_ASKED)


def _data_type_name(data_type: Any) -> str:
    """The store's own name for a property's type: the enum member's name, else its text."""
    name = getattr(data_type, "name", None)
    return name if isinstance(name, str) and name else str(data_type)


def _similarity(md: Any) -> Optional[float]:
    """A near_vector hit's similarity on the 0..1 scale `score` carries: certainty, else 1 - distance.

    Certainty is reported only for cosine; distance is the fallback (cosine distance 0 = identical,
    2 = opposite), floored at 0. None when the object carries neither, so "not ranked" keeps its
    shape. Engine W's source projection used the same order before this reader served it.
    """
    if md is None:
        return None
    certainty = getattr(md, "certainty", None)
    if certainty is not None:
        return float(certainty)
    distance = getattr(md, "distance", None)
    if distance is not None:
        return max(0.0, 1.0 - float(distance))
    return None
