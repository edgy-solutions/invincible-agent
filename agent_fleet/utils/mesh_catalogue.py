"""`DataHubCatalogue`: the SDK's `MeshCatalogue` over DataHub's GraphQL API.

Every read names a person, asks whether that person may see this catalogue, and only then asks
DataHub. **There is no default gate**: the owner passes in the function that decides. A person who
may not see the catalogue gets `empty`; a check that cannot be answered is `failed`, and DataHub is
not asked.

A read that could not be completed is `failed` or `unreachable`, never `empty`. DataHub answers a
refused query with HTTP 200 and `errors[]`, so that is a failure here too, and so is an answer that
does not have the shape the query asks for. A result's detail holds a type, a status, a count or a
hash, and never DataHub's own message.

The queries and the reading of the answers are in `agent_fleet/datahub_wrapper/`, shared with the
wrapper's own routes. The HTTP client, the address and the token are passed in.
"""
from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from concurrent.futures import FIRST_EXCEPTION, ThreadPoolExecutor, wait
from typing import Any

import httpx
from iagent_mesh.catalogue import CatalogueAsset, CatalogueInstance, CatalogueTool, LineageEdge, LineageNode
from iagent_mesh.interfaces import Initiator, MeshCatalogue
from iagent_mesh.results import MeshResult

try:  # pragma: no cover - import path differs by runtime
    from utils.failure_text import sha8  # type: ignore[no-redef]
except ImportError:  # pragma: no cover
    from agent_fleet.utils.failure_text import sha8
try:  # pragma: no cover - the wrapper's image puts these beside main.py
    import datahub_answers as answers  # type: ignore[no-redef]
    import lineage_filter as lineage  # type: ignore[no-redef]
except ImportError:  # pragma: no cover
    from agent_fleet.datahub_wrapper import datahub_answers as answers, lineage_filter as lineage

COMPLETE, TRUNCATED = MeshCatalogue.MODES

_UNREACHABLE_STATUSES = (502, 503, 504)
#: A whole dataset's id. A column's is that and `.<field>`, and has no upstreams of its own here.
_DATASET = re.compile(r"urn:li:dataset:\(.*,[^,()]+\)")
#: How many direct upstreams one lineage question asks for. A full page may have more behind it.
_UPSTREAM_PAGE = 50
#: How many datasets are asked about at the same time.
_AT_ONCE = 16
_MAX_LIMIT = 100

_UPSTREAM_QUERY = """
query Up($urn: String!, $count: Int!) {
  dataset(urn: $urn) {
    upstream: relationships(input: {types: ["DownstreamOf"], direction: OUTGOING, count: $count, start: 0}) {
      relationships { entity { urn } }
    }
  }
}
"""

_SCROLL_LINEAGE_QUERY = """
query ScrollLineage($input: ScrollAcrossLineageInput!) {
  scrollAcrossLineage(input: $input) {
    nextScrollId
    searchResults { degree entity { urn } }
  }
}
"""


class _Fault(Exception):
    """A read that could not be completed. `said` is this module's own words."""

    def __init__(self, kind: str, said: str, *, unreachable: bool = False) -> None:
        super().__init__(said)
        self.kind, self.said, self.unreachable = kind, said, unreachable


def _unreadable(what: str) -> _Fault:
    return _Fault("UnreadableAnswer", f"DataHub's answer has no readable {what}")


def _part(of: dict[str, Any], key: str, kind: type) -> Any:
    """`of[key]`, which the query asked for: a `kind`, or None where DataHub answered null."""
    if key not in of or not isinstance(of[key], (kind, type(None))):
        raise _unreadable(key)
    return of[key]


def _platform_or_filters(platforms: Sequence[str]) -> list | None:
    """DataHub orFilters selecting the given platforms, or None for all.

    Accepts bare slugs or full platform URNs; emits the URN form DataHub matches on. Empty means NO
    filter: an absent constraint must never become an everything-excluded one."""
    wanted = [str(p).strip() for p in platforms if str(p).strip()]
    if not wanted:
        return None
    return [{"and": [{"field": "platform", "values": [
        p if p.startswith("urn:li:dataPlatform:") else f"urn:li:dataPlatform:{p}" for p in wanted
    ]}]}]


def _filter(argument: str, names: Sequence[str]) -> list[str]:
    """A search filter's names, trimmed. A bare str, a blank name or a repeated one is refused."""
    if isinstance(names, str):
        raise ValueError(f"{argument} is one string, not a sequence of names")
    out = list(names)
    if any(not isinstance(n, str) or not n.strip() for n in out):
        raise ValueError(f"{argument} holds a blank name")
    out = [n.strip() for n in out]
    if len(set(out)) != len(out):
        raise ValueError(f"{argument} names one twice")
    return out


class DataHubCatalogue:
    """`MeshCatalogue` over one DataHub."""

    MODES = MeshCatalogue.MODES

    def __init__(
        self,
        *,
        address: str,
        token: str,
        client: httpx.Client,
        may_view: Callable[[Initiator], bool],
        min_score: float,
        frontend_url: str = "",
    ) -> None:
        self._address = address
        self._token = token
        self._client = client
        self._may_view = may_view
        self._min_score = min_score
        self._frontend_url = frontend_url.rstrip("/")

    # -- the five reads ---------------------------------------------------------------------------

    def resolve_instance(self, initiator: Initiator, identifier: str, *, query: str = "") -> MeshResult:
        """`query` is accepted and not used: the wrapper's route has never narrowed by it."""
        def read() -> MeshResult:
            hits: list[dict[str, Any]] = []
            cut = False
            for text in answers.resolve_queries(identifier)[0]:
                page = self._search({"query": text, "start": 0,
                                     "count": answers.RESOLVE_INSTANCE_SEARCH_COUNT})
                cut = cut or len(page) >= answers.RESOLVE_INSTANCE_SEARCH_COUNT
                hits += page
            found, dropped = answers.instance_candidates(identifier, hits, self._min_score)
            return _rows([CatalogueInstance(**c) for c in found], cut or dropped)

        return self._read("resolve_instance", initiator, read)

    def lineage_edges(self, initiator: Initiator, urns: Sequence[str]) -> MeshResult:
        """One dataset that cannot be read fails the whole read (ruled 2026-12-31): a list with one
        part missing looks the same as a list with nothing there."""
        asked = list(dict.fromkeys(u for u in urns if u))

        def read() -> MeshResult:
            if len(asked) < 2:
                return MeshResult.empty()
            # Only a whole dataset has direct upstreams in this query, so nothing else is asked about.
            datasets = [u for u in asked if _DATASET.fullmatch(u)]
            upstreams = self._all_upstreams(datasets)
            edges = [
                LineageEdge(upstream=up, downstream=down)
                for down in datasets
                for up in asked
                if up != down and up in upstreams[down]
            ]
            return _rows(edges, any(len(found) >= _UPSTREAM_PAGE for found in upstreams.values()))

        return self._read("lineage_edges", initiator, read)

    def lineage_by_platform(
        self, initiator: Initiator, urn: str, *, platforms: Sequence[str] = ()
    ) -> MeshResult:
        """DataHub does the traversal and the platform filter, so name-search hits are never taken
        for lineage. The walk is paged to its end, within two ceilings from `lineage_filter`: how
        many entities, and how many hops. Reaching either makes the result `truncated`."""
        def read() -> MeshResult:
            nodes, cut = self._scroll_upstream(urn, platforms)
            if cut and not nodes:
                raise _Fault("CutShort", "the walk stopped at its limit before it found anything")
            return _rows(nodes, cut)

        return self._read("lineage_by_platform", initiator, read)

    def search(
        self, initiator: Initiator, text: str, *, limit: int = 10,
        platforms: Sequence[str] = (), types: Sequence[str] = (),
    ) -> MeshResult:
        """DataHub applies both filters. A type it does not know is an error there, so the read is
        `failed` and never `empty`. Its message stays out of the detail (saf, 2026-12-31)."""
        initiator.require_person("MeshCatalogue.search")
        if not 1 <= limit <= _MAX_LIMIT:
            raise ValueError(f"limit must be from 1 to {_MAX_LIMIT}, got {limit}")
        on, of = _filter("platforms", platforms), _filter("types", types)
        asked: dict[str, Any] = {"query": text, "start": 0, "count": limit + 1}
        if of:
            asked["types"] = [t.upper() for t in of]
        if on:
            asked["orFilters"] = _platform_or_filters(on)

        def read() -> MeshResult:
            hits = self._search(asked)
            return _rows([self._asset(h["entity"]) for h in hits[:limit]], len(hits) > limit)

        return self._read("search", initiator, read)

    def tools_for(self, initiator: Initiator, class_uri: str) -> MeshResult:
        def read() -> MeshResult:
            variables = answers.find_tools_variables(class_uri)
            hits = self._hits(self._post(answers.build_find_tools_query(self._schema()), variables))
            tools = [
                CatalogueTool(**{**t, "endpoint_url": t["endpoint_url"] or None,
                                 "openapi_schema": t["openapi_schema"] or None})
                for t in answers.tools_found(hits)
            ]
            return _rows(tools, len(hits) >= variables["input"]["count"])

        return self._read("tools_for", initiator, read)

    # -- shared -----------------------------------------------------------------------------------

    def _read(self, op: str, who: Initiator, read: Callable[[], MeshResult]) -> MeshResult:
        who.require_person(f"MeshCatalogue.{op}")
        try:
            allowed = self._may_view(who)
        except Exception as exc:  # noqa: BLE001 - a check that cannot be answered allows nothing
            return MeshResult.failed(
                f"{op}: {type(exc).__name__}: the entitlement check could not be answered")
        if allowed is not True:
            return MeshResult.empty()
        try:
            return read()
        except _Fault as fault:
            ends = MeshResult.unreachable if fault.unreachable else MeshResult.failed
            return ends(f"{op}: {fault.kind}: {fault.said}")
        except Exception as exc:  # noqa: BLE001 - an answer that cannot be read is a failure
            return MeshResult.failed(f"{op}: {type(exc).__name__}: sha8={sha8(str(exc))}")

    def _post(self, query: str, variables: dict[str, Any] | None = None) -> dict[str, Any]:
        """The `data` of one GraphQL answer. Anything less than a full answer raises `_Fault`."""
        headers = {"Content-Type": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        try:
            response = self._client.post(
                self._address, json={"query": query, "variables": variables or {}}, headers=headers)
        except httpx.RequestError as exc:
            raise _Fault(type(exc).__name__, f"sha8={sha8(str(exc))}", unreachable=True) from None
        if not response.is_success:
            raise _Fault("HTTPStatusError", f"status={response.status_code}",
                         unreachable=response.status_code in _UNREACHABLE_STATUSES)
        try:
            body = response.json()
        except ValueError:
            raise _unreadable("JSON body") from None
        if not isinstance(body, dict):
            raise _unreadable("JSON body")
        errors = body.get("errors")
        if errors:
            count = len(errors) if isinstance(errors, list) else 1
            raise _Fault("GraphQLError", f"errors={count} sha8={sha8(str(errors))}")
        if not isinstance(body.get("data"), dict):
            raise _unreadable("data")
        return body["data"]

    def _search(self, search: dict[str, Any]) -> list[dict[str, Any]]:
        return self._hits(self._post(answers.GENERIC_SEARCH_QUERY, {"input": search}))

    @staticmethod
    def _hits(data: dict[str, Any]) -> list[dict[str, Any]]:
        found = data.get("searchAcrossEntities") or data.get("search")
        if not isinstance(found, dict) or not isinstance(found.get("searchResults"), list):
            raise _unreadable("searchResults")
        return found["searchResults"]

    def _schema(self) -> dict[str, bool]:
        """Where this DataHub keeps `customProperties`. One that will not say gets the older shape;
        one that cannot be reached fails the read."""
        try:
            return answers.schema_features({"data": self._post(answers.INTROSPECTION_QUERY)})
        except _Fault as fault:
            if fault.unreachable:
                raise
            return answers.LEGACY_SCHEMA

    def _all_upstreams(self, datasets: list[str]) -> dict[str, set[str]]:
        """Each dataset's direct upstreams. The first failure stops the rest and is raised."""
        if not datasets:
            return {}
        with ThreadPoolExecutor(max_workers=min(_AT_ONCE, len(datasets))) as pool:
            asked = {urn: pool.submit(self._direct_upstreams, urn) for urn in datasets}
            done, waiting = wait(asked.values(), return_when=FIRST_EXCEPTION)
            for future in waiting:
                future.cancel()
            for future in done:
                future.result()
            return {urn: future.result() for urn, future in asked.items()}

    def _direct_upstreams(self, urn: str) -> set[str]:
        data = self._post(_UPSTREAM_QUERY, {"urn": urn, "count": _UPSTREAM_PAGE})
        dataset = _part(data, "dataset", dict)
        if dataset is None:  # DataHub does not hold it, so it has no upstreams there
            return set()
        upstream = _part(dataset, "upstream", dict)
        related = _part(upstream, "relationships", list) if upstream is not None else None
        entities = [_part(r, "entity", dict) for r in related or []]
        # DataHub answers null for a related entity it no longer holds.
        return {e["urn"] for e in entities if e and e.get("urn")}

    def _scroll_upstream(self, urn: str, platforms: Sequence[str]) -> tuple[list[LineageNode], bool]:
        """The upstream nodes, and whether a ceiling cut the walk short."""
        or_filters = _platform_or_filters(platforms)
        nodes: list[LineageNode] = []
        cut = False
        scroll_id: str | None = None
        # A server that always returns a nextScrollId must not loop this for ever. Derived from the
        # entity ceiling so it can only bind after that one would have.
        pages = (lineage.LINEAGE_SCROLL_MAX_ENTITIES // max(1, lineage.LINEAGE_SCROLL_PAGE_SIZE)) + 2
        for _ in range(pages):
            asks: dict[str, Any] = {
                "urn": urn, "direction": "UPSTREAM", "count": lineage.LINEAGE_SCROLL_PAGE_SIZE}
            if or_filters:
                asks["orFilters"] = or_filters
            if scroll_id:
                asks["scrollId"] = scroll_id
            page = _part(self._post(_SCROLL_LINEAGE_QUERY, {"input": asks}), "scrollAcrossLineage", dict)
            if page is None:
                raise _unreadable("scrollAcrossLineage")
            for hit in _part(page, "searchResults", list) or []:
                degree = hit.get("degree")
                if not isinstance(degree, int) or isinstance(degree, bool) or degree < 1:
                    raise _unreadable("degree")
                if degree > lineage.LINEAGE_MAX_HOP_DEPTH:
                    cut = True  # beyond the hop ceiling: left out, and the result says so
                    continue
                found = (hit.get("entity") or {}).get("urn")
                if found:
                    nodes.append(LineageNode(
                        urn=found, degree=degree, platform=lineage.platform_of(found) or None))
                if len(nodes) >= lineage.LINEAGE_SCROLL_MAX_ENTITIES:
                    return nodes, True
            scroll_id = page.get("nextScrollId")
            if not scroll_id:
                return nodes, cut
        return nodes, True

    def _asset(self, entity: dict[str, Any]) -> CatalogueAsset:
        urn, kind = entity["urn"], entity.get("type") or "UNKNOWN"
        label, description = answers.name_and_description(entity)
        owners = answers.owners(entity)
        return CatalogueAsset(
            urn=urn,
            type=kind.lower(),
            label=label,
            owner=owners[0] if owners else None,
            last_updated=answers.last_updated(entity),
            description=description or None,
            tags=tuple(answers.tags(entity)),
            upstream=tuple(answers.lineage_names(entity, "upstream")),
            downstream=tuple(answers.lineage_names(entity, "downstream")),
            columns=answers.columns(entity),
            open_url=answers.open_url(self._frontend_url, urn, kind),
        )


def _rows(rows: list[Any], cut: bool) -> MeshResult:
    """`answered` with what was found. Nothing found is `empty`, which has no way to say `cut`: a
    caller for whom that matters raises before it gets here."""
    return MeshResult.answered(rows, mode=TRUNCATED if cut else COMPLETE) if rows else MeshResult.empty()
