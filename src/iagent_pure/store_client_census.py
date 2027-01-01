"""Direct store clients per engine: the SDK adoption census, as a detector.

A "direct" store client is an engine reaching a store with the vendor library, or over HTTP by
the store's own endpoint, rather than through the SDK protocols (`MeshVectors`, `MeshGraph`,
`MeshOntology` and the writers). The detector walks a tree with `ast`, so comments, strings and
docstrings never count. It counts three things per file:

* imports: an `Import` / `ImportFrom` whose module root is a store vendor;
* constructions: a `Call` whose dotted name is a store vendor's client constructor;
* calls: a `Call` that sends work to the store (ruled 2026-12-14: the count is of calls, not only
  of imports and constructions -- a function handed a client built elsewhere imports nothing and
  constructs nothing). A call is recognised one of two ways, both DATA in `STORE_VENDORS`:
  - `call_suffixes`: the trailing attribute names of the call target, e.g. `x.collections.get(...)`
    or `x.session()`; `"*"` matches any one name. The receiver's name is not read, except where
    the suffix itself names it (`emitter.emit`).
  - `endpoint_names`: an HTTP-verb call (`.post(...)`, a helper named `..._post(...)`) one of whose
    arguments is a variable named like the store's endpoint. Stores with no vendor library (the
    SPARQL store, the catalogue's HTTP API) are only visible this way.

WHAT `calls` DOES NOT SEE, stated so zero is not over-read: a store reached through a variable whose
name says nothing (`self._endpoint`), and a query run on a session or transaction object (the
session's opening is the counted call, once, however many queries it runs).

The vendor table is DATA (`STORE_VENDORS`); a new store is a row, not a code change.
Grouping: the engine is the first directory under `agent_fleet/` (so `agent_fleet/utils` is the
row `utils`); `src/iagent` is the row `bff-orchestrator`. Files outside those two roots (scripts/,
setup/, tests/) are operator tools or tests and are not counted.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

KINDS = ("imports", "constructions", "calls")
HTTP_VERBS = frozenset({"get", "post", "put", "patch", "delete", "request", "stream"})

STORE_VENDORS: dict[str, dict[str, list]] = {
    "graph": {
        "modules": ["neo4j"],
        "constructors": [
            "GraphDatabase.driver",
            "neo4j.GraphDatabase.driver",
            "AsyncGraphDatabase.driver",
        ],
        # A session opened on a driver, or a driver-level call. `session.run` / `tx.run` are NOT
        # listed: `ctx.run`, `uvicorn.run` and `subprocess.run` share the name, and every query
        # needs a session, which is counted.
        "call_suffixes": [("session",), ("verify_connectivity",), ("execute_query",)],
    },
    "vector": {
        "modules": ["weaviate"],
        "constructors": [
            "weaviate.connect_to_custom",
            "weaviate.connect_to_local",
            "weaviate.connect_to_wcs",
            "weaviate.connect_to_weaviate_cloud",
            "weaviate.Client",
            "weaviate.WeaviateClient",
            "WeaviateClient",
        ],
        "call_suffixes": [
            # A receiver is required: a bare `collections.Counter()` is the standard library.
            ("*", "collections", "*"),
            ("data", "insert"), ("data", "insert_many"), ("data", "replace"), ("data", "update"),
            ("data", "delete_by_id"), ("data", "delete_many"), ("data", "exists"),
            ("query", "hybrid"), ("query", "near_vector"), ("query", "near_text"),
            ("query", "near_object"), ("query", "bm25"), ("query", "fetch_objects"),
            ("query", "fetch_object_by_id"),
            ("aggregate", "*"),
            ("config", "add_property"),
            ("iterator",),
        ],
    },
    # No vendor library: the SPARQL store is reached over HTTP by its endpoint.
    "sparql": {
        "modules": [],
        "constructors": [],
        "endpoint_names": r"(?i)(jena|fuseki|sparql)\w*(endpoint|url)$",
    },
    "catalogue": {
        "modules": ["datahub"],
        "constructors": ["DatahubRestEmitter", "DatahubKafkaEmitter", "DataHubGraph"],
        "call_suffixes": [("emitter", "emit"), ("emitter", "emit_mcp"), ("emitter", "emit_mce")],
        # The catalogue's own endpoint. `DATAHUB_WRAPPER_URL` is another engine, not the store.
        "endpoint_names": r"(?i)^_?(datahub_(gms|frontend)\w*url|gms_url)$",
    },
}

EXCLUDED_DIRS = frozenset(
    {"tests", "__pycache__", "baml_client", ".git", "node_modules", "dist", "tmp", "agent_workspace"}
)
BFF_ROW = "bff-orchestrator"
# Only the engines and the orchestrator side are counted; scripts/ and setup/ are operator tools.
ROOTS = (("agent_fleet",), ("src", "iagent"))

# Ruled 2026-12-11 (architect, via Chris): the adoption-to-zero target excludes the SDK's own
# provider adapters -- a file that implements an SDK interface is required to construct the
# vendor client directly; that is the adapter's job, not a bypass. Growing this list changes what
# "zero" means, so it needs its own ruling each time -- test_the_exclusion_list_needs_a_ruling
# pins it to a literal copy; update that copy together with any change here.
# Ruled 2026-12-14: the list is for files that implement an SDK interface, and each entry names
# the interface beside the file. test_every_excluded_file_implements_the_interface_it_names
# reads the interface from the SDK and the class from the file, so an entry cannot hide a direct
# client. "owed" lists interface methods the adapter does not define yet; the same test fails
# when a listed method is defined, or an unlisted one is missing, so the list only shrinks.
# 2026-12-18: the pin to SDK 0.9.33 widened MeshVectorsWriter with write_with_payload. The pin
# PR (#850) records it as owed; the registrar conversion (#852) defines it and retires the debt.
# #852 defines `has` and write_with_payload on the fleet's vectors writer: its owed list is empty.
# 2026-12-31: the pin to SDK 0.9.38 widened MeshGraphWriter with six methods. They are owed, and each
# conversion that calls one defines it and takes it off the list.
# Keys are files, as paths relative to the repo root, never bare file names: the same name in
# another engine is still counted.
PROVIDER_ADAPTER_EXCLUSIONS: dict[str, dict[str, object]] = {
    "agent_fleet/utils/mesh_writers/neo4j_graph.py": {
        "implements": "MeshGraphWriter", "owed": (
            "delete_links", "delete_node", "delete_node_if_unlinked", "has_node", "linked_sources",
            "merge_links", "update_records", "write_record")},
    "agent_fleet/utils/mesh_writers/weaviate_vectors.py": {
        "implements": "MeshVectorsWriter", "owed": ()},
    "agent_fleet/utils/mesh_graph.py": {"implements": "MeshGraph", "owed": ()},
    "agent_fleet/utils/mesh_vectors.py": {"implements": "MeshVectors", "owed": ()},
    "agent_fleet/utils/mesh_route_reads.py": {"implements": "MeshGraphRouteReads", "owed": ()},
    "agent_fleet/utils/mesh_graph_explore.py": {"implements": "MeshGraphExplore", "owed": ()},
    "agent_fleet/utils/mesh_catalogue.py": {"implements": "MeshCatalogue", "owed": ()},
    "agent_fleet/ontology_service/mesh_ontology.py": {"implements": "MeshOntology", "owed": ()},
}

# Ruled 2026-12-16 (architect, via Chris), for the registrar's conversion to the SDK writer: three
# kinds of direct vector call stay, because no SDK interface offers a read by property, the
# creation of a collection or a walk over stored vectors. Ruled 2026-12-22: its catalogue emit
# stays too, as no SDK interface writes to the catalogue. They are still COUNTED -- the
# registrar's vector and catalogue cells do not reach zero -- and this names the functions
# that hold them.
# test_a_converted_engines_direct_calls_are_only_the_listed_ones fails when a direct call of a
# listed engine and surface sits anywhere else, and when a listed function holds none, so the
# list cannot hide a new call or outlive the last one. Adding an entry needs its own ruling;
# test_the_listed_direct_calls_need_a_ruling pins a literal copy.
# Keys are (engine, surface); values map a file to the functions allowed to call the store.
LISTED_DIRECT_CALLS: dict[tuple[str, str], dict[str, dict[str, str]]] = {
    ("mesh_registrar", "vector"): {
        "agent_fleet/mesh_registrar/v2_substrate.py": {
            "_ensure_predicate_collection": "collection creation",
            "sweep_stale_weaviate_predicate_rows": "property-filtered sweep: stale rows",
            "evict_undeployed_frontend_versions":
                "property-filtered sweep: frontend-version eviction",
        },
        "agent_fleet/mesh_registrar/main.py": {
            "_vector_coverage": "vector-count diagnostic",
        },
    },
    # Ruled 2026-12-22 (architect, via Chris): the registrar's catalogue emit, an aspect upsert
    # on an mlModel, stays direct and is listed until the SDK offers a catalogue writer.
    ("mesh_registrar", "catalogue"): {
        "agent_fleet/mesh_registrar/main.py": {
            "_emit_to_datahub": "aspect upsert: no SDK catalogue writer yet",
        },
    },
    # Ruled 2026-12-31 (saf; the architect, via Chris): the lineage reads go through the SDK, and
    # these five stay. The SDK reads the catalogue for a named person only. Three of the calls
    # carry no person, the start-up list has none to carry, and the last waits for the platform and
    # type filters on the SDK's search.
    ("datahub_wrapper", "catalogue"): {
        "agent_fleet/datahub_wrapper/main.py": {
            "resolve_instance": "no_person_in_request",
            "find_tools": "no_person_in_request",
            "_discover_schema_features": "no_person_in_request",
            "lifespan": "start-up entity-type list: no person, no SDK read",
            "query_metadata": "platform and type filters: not in the SDK's search yet",
        },
    },
}


def enclosing_function(source: str, line: int) -> str | None:
    """The top-level function in ``source`` whose body holds ``line``; None at module level or
    inside a class. A listed exception is a whole top-level function, so that is what is named."""
    for node in ast.parse(source).body:
        if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.lineno <= line <= (node.end_lineno or node.lineno)):
            return node.name
    return None


def _excluded(parts: tuple[str, ...]) -> bool:
    return any(p in EXCLUDED_DIRS or p.startswith(".venv") for p in parts)


def _is_provider_adapter(rel: Path) -> bool:
    return rel.as_posix() in PROVIDER_ADAPTER_EXCLUSIONS


def methods_by_class(source: str) -> dict[str, set[str]]:
    """Each top-level class in ``source`` and the methods its own body defines."""
    return {
        c.name: {n.name for n in c.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        for c in ast.parse(source).body if isinstance(c, ast.ClassDef)
    }


def engine_of(rel: Path) -> str:
    parts = rel.parts
    if parts[0] == "agent_fleet" and len(parts) > 2:
        return parts[1]
    if parts[:2] == ("src", "iagent"):
        return BFF_ROW
    return parts[0]


def _dotted(node: ast.AST) -> str | None:
    bits: list[str] = []
    while isinstance(node, ast.Attribute):
        bits.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        bits.append(node.id)
        return ".".join(reversed(bits))
    return None


def _chain(node: ast.AST) -> tuple[str, ...]:
    """The trailing names of a call target: `a.b.c` -> (a, b, c); `f(x).b.c` -> (b, c)."""
    bits: list[str] = []
    while isinstance(node, ast.Attribute):
        bits.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        bits.append(node.id)
    return tuple(reversed(bits))


def _suffix_matches(chain: tuple[str, ...], suffix: tuple[str, ...]) -> bool:
    n = len(suffix)
    return len(chain) >= n and all(s in ("*", c) for s, c in zip(suffix, chain[-n:]))


def _call_surface(node: ast.Call) -> str | None:
    """The store this call sends work to, or None."""
    chain = _chain(node.func)
    if not chain:
        return None
    if isinstance(node.func, ast.Attribute):
        for surface, v in STORE_VENDORS.items():
            if any(_suffix_matches(chain, tuple(s)) for s in v.get("call_suffixes", ())):
                return surface
    # `client.post(...)` and a helper named `_store_post(...)` are both an HTTP verb.
    if chain[-1].rsplit("_", 1)[-1] in HTTP_VERBS:
        args = [*node.args, *(k.value for k in node.keywords)]
        names = [c[-1] for c in map(_chain, args) if c]
        for surface, v in STORE_VENDORS.items():
            pattern = v.get("endpoint_names")
            if pattern and any(re.search(pattern, name) for name in names):
                return surface
    return None


def scan_file(path: Path) -> list[tuple[str, str, int]]:
    """[(surface, kind, lineno)] with kind in `KINDS`."""
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except (SyntaxError, UnicodeDecodeError, ValueError):
        return []
    mods = {m: s for s, v in STORE_VENDORS.items() for m in v["modules"]}
    ctors = {c: s for s, v in STORE_VENDORS.items() for c in v["constructors"]}
    out: list[tuple[str, str, int]] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] in mods:
                    out.append((mods[a.name.split(".")[0]], "imports", node.lineno))
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0 and node.module and node.module.split(".")[0] in mods:
                out.append((mods[node.module.split(".")[0]], "imports", node.lineno))
        elif isinstance(node, ast.Call):
            name = _dotted(node.func)
            if name in ctors:
                out.append((ctors[name], "constructions", node.lineno))
            elif surface := _call_surface(node):
                out.append((surface, "calls", node.lineno))
    return out


def findings(root: Path) -> list[tuple[str, str, str, str, int]]:
    """[(engine, surface, kind, relpath, lineno)] for every finding under root."""
    root = Path(root)
    res = []
    paths = [p for r in ROOTS if root.joinpath(*r).is_dir() for p in root.joinpath(*r).rglob("*.py")]
    for p in sorted(paths):
        rel = p.relative_to(root)
        if _excluded(rel.parts[:-1]) or _is_provider_adapter(rel):
            continue
        for surface, kind, line in scan_file(p):
            res.append((engine_of(rel), surface, kind, rel.as_posix(), line))
    return res


def census(root: Path) -> dict[str, dict[str, dict[str, int]]]:
    """{engine: {surface: {kind: n for kind in KINDS}}}, zero rows omitted."""
    out: dict[str, dict[str, dict[str, int]]] = {}
    for engine, surface, kind, _f, _l in findings(root):
        cell = out.setdefault(engine, {}).setdefault(surface, dict.fromkeys(KINDS, 0))
        cell[kind] += 1
    return {e: dict(sorted(s.items())) for e, s in sorted(out.items())}
