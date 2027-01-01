"""THE SDK ADOPTION CENSUS IS A RATCHET: direct store clients per engine may only fall.

ca measured how many engines reach Weaviate / Neo4j with the vendor client instead of the SDK
protocols (`MeshVectors`, `MeshGraph`). This seal counts them (ast, not grep) and compares with
`direct_store_baseline.json`: a rise fails, a new engine/surface fails, and a FALL fails too until
the baseline is lowered, so a gain is locked in.
"""

from __future__ import annotations

import json
from pathlib import Path

import iagent_mesh.interfaces as sdk_interfaces
import pytest

from iagent_pure.store_client_census import (
    KINDS,
    LISTED_DIRECT_CALLS,
    PROVIDER_ADAPTER_EXCLUSIONS,
    STORE_VENDORS,
    census,
    enclosing_function,
    findings,
    methods_by_class,
)

ROOT = Path(__file__).resolve().parents[2]
BASELINE = json.loads((Path(__file__).parent / "direct_store_baseline.json").read_text("utf-8"))


def _where(engine: str, surface: str) -> str:
    return "; ".join(
        f"{rel}:{line} ({kind})"
        for e, s, kind, rel, line in findings(ROOT)
        if e == engine and s == surface
    )


def _cells(counts):
    return {(e, s, k): c[k] for e, ss in counts.items() for s, c in ss.items() for k in KINDS}


def test_no_engine_gains_a_direct_store_client():
    now, base = _cells(census(ROOT)), _cells(BASELINE["counts"])
    new, rose = [], []
    for (e, s, k), n in sorted(now.items()):
        if n == 0:
            continue
        if not any(be == e and bs == s for (be, bs, _k) in base):
            new.append(f"{e}/{s}: {n} {k}, absent from baseline -- a new direct store client: "
                       + _where(e, s))
        elif n > base.get((e, s, k), 0):
            rose.append(f"{e}/{s} {k}: {n} > baseline {base.get((e, s, k), 0)}: " + _where(e, s))
    assert not new, "\n".join(new)
    assert not rose, "\n".join(rose)


def test_a_fall_lowers_the_baseline():
    now, base = _cells(census(ROOT)), _cells(BASELINE["counts"])
    fell = [f"{e}/{s} {k}: {now.get((e, s, k), 0)} < baseline {n}"
            for (e, s, k), n in sorted(base.items()) if now.get((e, s, k), 0) < n]
    assert not fell, ("lower the baseline: run scripts/store_client_census.py --write\n"
                      + "\n".join(fell))


def test_the_exclusion_list_needs_a_ruling():
    """Ruled 2026-12-11 and 2026-12-14: these files -- and only these -- are provider adapters,
    not bypasses, each for the SDK interface named beside it. Growing this dict changes what
    "zero" means, so a new entry must change this literal copy too, which means it was deliberate
    and reviewed, not a quiet side effect of some other PR."""
    assert PROVIDER_ADAPTER_EXCLUSIONS == {
        "agent_fleet/utils/mesh_writers/neo4j_graph.py": {
            "implements": "MeshGraphWriter", "owed": (
                "delete_links", "delete_node", "delete_node_if_unlinked", "has_node", "linked_sources",
                "merge_links", "update_records", "write_record")},
        "agent_fleet/utils/mesh_writers/weaviate_vectors.py": {
            "implements": "MeshVectorsWriter", "owed": ()},
        "agent_fleet/utils/mesh_graph.py": {"implements": "MeshGraph", "owed": ()},
        "agent_fleet/utils/mesh_vectors.py": {"implements": "MeshVectors", "owed": ()},
        "agent_fleet/utils/mesh_route_reads.py": {
            "implements": "MeshGraphRouteReads", "owed": ()},
        "agent_fleet/utils/mesh_graph_explore.py": {
            "implements": "MeshGraphExplore", "owed": ()},
        "agent_fleet/utils/mesh_catalogue.py": {
            "implements": "MeshCatalogue", "owed": ()},
        "agent_fleet/ontology_service/mesh_ontology.py": {
            "implements": "MeshOntology", "owed": ()},
    }


def test_each_exclusion_matches_a_file_on_this_tree():
    """A stale entry (its file moved or gone) would exclude nothing today and something
    unintended tomorrow; it fails here instead."""
    stale = [key for key in PROVIDER_ADAPTER_EXCLUSIONS if not (ROOT / key).is_file()]
    assert not stale, f"exclusions that match no file: {stale}"


def _interface_methods(name: str) -> set[str]:
    """The methods and properties the SDK interface ``name`` declares, read from the SDK."""
    proto = getattr(sdk_interfaces, name)
    assert getattr(proto, "_is_protocol", False), f"{name} is not an SDK interface"
    return {n for n in proto.__protocol_attrs__
            if callable(getattr(proto, n, None)) or isinstance(getattr(proto, n, None), property)}


def _missing(source: str, interface: str) -> set[str]:
    """What the class in ``source`` nearest to ``interface`` still lacks; everything if no class.
    One class has to carry the methods: two classes holding half each implement nothing."""
    want = _interface_methods(interface)
    return min((want - have for have in methods_by_class(source).values()),
               key=len, default=want)


def test_every_excluded_file_implements_the_interface_it_names():
    """Ruled 2026-12-14: the list cannot be used to hide a direct client. Each excluded file
    defines one class with every method of the interface it names, less exactly the methods it
    declares as owed. An owed method that is now defined fails too, until it leaves the list."""
    wrong = {}
    for key, entry in PROVIDER_ADAPTER_EXCLUSIONS.items():
        missing = _missing((ROOT / key).read_text("utf-8"), entry["implements"])
        if missing != set(entry["owed"]):
            wrong[key] = {"missing": sorted(missing), "owed": sorted(entry["owed"])}
    assert not wrong, f"excluded files that do not implement what they name: {wrong}"


_ONTOLOGY = {"ask", "construct", "construct_where", "holds_triples", "store_answers"}


def test_every_named_interface_declares_something_to_implement():
    """Control for the check above: an interface with no methods would pass any file."""
    for entry in PROVIDER_ADAPTER_EXCLUSIONS.values():
        assert _interface_methods(entry["implements"]), entry["implements"]
    assert _interface_methods("MeshOntology") == _ONTOLOGY


def test_an_interfaces_property_is_asked_of_its_adapter():
    """`MeshVectors` declares a property, `embedding_model`, beside its methods. An adapter that
    lost it must read as missing it, and one that has it as missing nothing."""
    assert "embedding_model" in _interface_methods("MeshVectors")
    methods = sorted(_interface_methods("MeshVectors") - {"embedding_model"})
    body = "".join(f"    def {m}(self): ...\n" for m in methods)
    assert _missing("class V:\n" + body, "MeshVectors") == {"embedding_model"}
    whole = "class V:\n" + body + "    @property\n    def embedding_model(self): ...\n"
    assert _missing(whole, "MeshVectors") == set()


def test_a_file_with_a_client_and_no_implementing_class_does_not_pass():
    def methods(names, indent="    "):
        return "".join(f"{indent}def {n}(self): ...\n" for n in sorted(names))

    rest = _ONTOLOGY - {"construct"}
    assert _missing("import requests\nrequests.post(_JENA_ENDPOINT)\n", "MeshOntology") == _ONTOLOGY
    assert _missing(methods(_ONTOLOGY, indent=""), "MeshOntology") == _ONTOLOGY
    assert _missing("class A:\n" + methods(rest), "MeshOntology") == {"construct"}
    assert _missing("class A:\n" + methods(rest) + "class B:\n" + methods({"construct"}),
                    "MeshOntology") != set()
    assert _missing("class A:\n" + methods(_ONTOLOGY), "MeshOntology") == set()


def test_a_name_that_is_not_an_sdk_interface_is_refused():
    with pytest.raises(AttributeError):
        _missing("class A: ...\n", "MeshNothing")
    with pytest.raises(AssertionError):
        _missing("class A: ...\n", "MeshResult")


def test_provider_adapters_are_excluded_from_the_census(tmp_path):
    fleet = tmp_path / "agent_fleet"
    writers = fleet / "utils" / "mesh_writers"
    writers.mkdir(parents=True)
    (writers / "neo4j_graph.py").write_text("import neo4j\n", "utf-8")
    (fleet / "utils" / "mesh_vectors.py").write_text("import weaviate\n", "utf-8")
    (fleet / "ontology_service").mkdir()
    (fleet / "utils" / "mesh_graph.py").write_text("import neo4j\n", "utf-8")
    (fleet / "ontology_service" / "mesh_ontology.py").write_text(
        "requests.post(_JENA_ENDPOINT)\n", "utf-8")
    (writers / "other.py").write_text("import neo4j\n", "utf-8")
    (fleet / "ontology_service" / "main.py").write_text("import neo4j\n", "utf-8")
    assert census(tmp_path) == {
        "ontology_service": {"graph": {"imports": 1, "constructions": 0, "calls": 0}},
        "utils": {"graph": {"imports": 1, "constructions": 0, "calls": 0}}}


def test_an_adapters_file_name_in_another_engine_is_still_counted(tmp_path):
    """The exclusions name paths, not file names: a mesh_graph.py, mesh_vectors.py or
    mesh_writers/ in any other engine is an ordinary direct client and is counted."""
    eng = tmp_path / "agent_fleet" / "eng"
    writers = eng / "mesh_writers"
    writers.mkdir(parents=True)
    (writers / "neo4j_graph.py").write_text("import neo4j\n", "utf-8")
    (eng / "mesh_graph.py").write_text("import neo4j\n", "utf-8")
    (eng / "mesh_vectors.py").write_text("import weaviate\n", "utf-8")
    assert census(tmp_path) == {"eng": {"graph": {"imports": 2, "constructions": 0, "calls": 0},
                                        "vector": {"imports": 1, "constructions": 0, "calls": 0}}}


def test_the_detector_counts_each_pattern_and_ignores_prose(tmp_path):
    eng = tmp_path / "agent_fleet" / "eng"
    eng.mkdir(parents=True)
    (eng / "a.py").write_text("import neo4j\n", "utf-8")
    (eng / "b.py").write_text("from weaviate.classes import Filter\n", "utf-8")
    (eng / "c.py").write_text(
        "def f(g):\n    return g.GraphDatabase.driver('x')\n"
        "d = AsyncGraphDatabase.driver('y')\n", "utf-8")
    (eng / "d.py").write_text(
        '"""import neo4j; weaviate.connect_to_local()"""\n'
        "# import weaviate\n# GraphDatabase.driver()\n"
        "s = 'import neo4j  GraphDatabase.driver(x)'\n", "utf-8")
    (eng / "e.py").write_text("import weaviate\nc = weaviate.connect_to_local()\n", "utf-8")
    bff = tmp_path / "src" / "iagent"
    bff.mkdir(parents=True)
    (bff / "g.py").write_text("import neo4j\n", "utf-8")
    skipped = tmp_path / "tests"
    skipped.mkdir()
    (skipped / "t.py").write_text("import neo4j\n", "utf-8")
    assert census(tmp_path) == {
        "bff-orchestrator": {"graph": {"imports": 1, "constructions": 0, "calls": 0}},
        "eng": {
            # c.py: g.GraphDatabase.driver is not a constructor name; AsyncGraphDatabase is.
            "graph": {"imports": 1, "constructions": 1, "calls": 0},
            "vector": {"imports": 2, "constructions": 1, "calls": 0},
        },
    }


# --- calls (ruled 2026-12-14: the count is of calls, not only of imports and constructions) ---

def _calls(tmp_path, source: str) -> dict:
    eng = tmp_path / "agent_fleet" / "eng"
    eng.mkdir(parents=True, exist_ok=True)
    (eng / "m.py").write_text(source, "utf-8")
    return {s: c["calls"] for s, c in census(tmp_path).get("eng", {}).items()}


def test_a_function_handed_a_client_is_counted_though_it_imports_nothing(tmp_path):
    """The hole the widening closes: no import, no construction, and a store write."""
    src = ("def f(client, key):\n"
           "    c = client.collections.get('Rows')\n"
           "    c.data.delete_by_id(uuid=key)\n")
    assert census(tmp_path / "x") == {}
    assert _calls(tmp_path, src) == {"vector": 2}


def test_every_call_suffix_in_the_table_is_counted_once(tmp_path):
    """One planted line per suffix, generated FROM the table: a suffix added to the table and
    never matched by the detector fails here, and so does one the detector matches twice."""
    for surface, vendor in STORE_VENDORS.items():
        suffixes = vendor.get("call_suffixes", [])
        lines = ["rx." + ".".join("anything" if part == "*" else part for part in suffix) + "()"
                 for suffix in suffixes]
        # a suffix that names its own receiver (`emitter.emit`) is planted without `rx.`
        lines = [ln[3:] if ln.split(".")[1] in ("emitter",) else ln for ln in lines]
        got = _calls(tmp_path, "\n".join(lines) + "\n")
        assert got == ({surface: len(suffixes)} if suffixes else {}), (surface, got)


def test_an_http_verb_naming_the_stores_endpoint_is_a_call(tmp_path):
    src = ("async def f(client):\n"
           "    await client.post(_JENA_UPDATE_ENDPOINT, data={})\n"
           "    await client.get(url=cfg.SPARQL_URL)\n"
           "    _jena_ontology_post(_JENA_ENDPOINT, data={})\n"
           "    await client.post(\n        DATAHUB_GMS_URL,\n        json={})\n"
           "    httpx.post(gms_url)\n")
    assert _calls(tmp_path, src) == {"sparql": 3, "catalogue": 2}


def test_the_names_a_call_shares_with_something_else_are_not_counted(tmp_path):
    """Each line is a control for one way the detector could over-count."""
    src = ("import collections, subprocess\n"
           "w = collections.Counter()\n"            # the standard library, not a client
           "ctx.run('step', fn)\n"                  # a workflow step
           "session.run('MATCH (n) RETURN n')\n"    # the session's opening is the counted call
           "subprocess.run(['x'])\n"
           "blob.data.decode()\n"                   # `.data.` with a method no store has
           "app.config.get('k')\n"
           "logger.emit(record)\n"                  # not an emitter
           "client.post(DATAHUB_WRAPPER_URL)\n"     # another engine, not the store
           "client.post(url, data={'query': q})\n"  # an endpoint whose name says nothing
           "check(_JENA_ENDPOINT)\n"                # the endpoint named, no HTTP verb
           "session()\n"                           # a bare name: a store call has a receiver
           "iterator(rows)\n"
           "execute_query(q)\n"
           "client.post(url, timeout=JENA_URL_TIMEOUT)\n"  # starts like the endpoint, is not it
           "s = 'client.collections.get(x); driver.session()'\n")
    assert _calls(tmp_path, src) == {}


def test_a_construction_is_not_also_a_call(tmp_path):
    src = "from datahub.emitter.rest_emitter import DatahubRestEmitter\ne = DatahubRestEmitter(gms_server=DATAHUB_GMS_URL)\n"
    eng = tmp_path / "agent_fleet" / "eng"
    eng.mkdir(parents=True)
    (eng / "m.py").write_text(src, "utf-8")
    assert census(tmp_path) == {
        "eng": {"catalogue": {"imports": 1, "constructions": 1, "calls": 0}}}


def test_the_baseline_carries_every_kind():
    """A baseline written before a kind existed would read that kind as zero and call every
    existing call a rise -- or, worse, be read with a default and hide them."""
    for engine, surfaces in BASELINE["counts"].items():
        for surface, cell in surfaces.items():
            assert set(cell) == set(KINDS), (engine, surface, cell)


def test_the_listed_direct_calls_need_a_ruling():
    """Ruled 2026-12-16: the registrar keeps three kinds of direct vector call -- collection
    creation, the two property-filtered sweeps and the vector-count diagnostic. Ruled
    2026-12-22: and its catalogue emit, until the SDK offers a catalogue writer. Ruled
    2026-12-31: five of the DataHub wrapper's, each with its reason. A new entry
    must change this literal copy too, so it is deliberate and reviewed."""
    assert LISTED_DIRECT_CALLS == {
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
        ("mesh_registrar", "catalogue"): {
            "agent_fleet/mesh_registrar/main.py": {
                "_emit_to_datahub": "aspect upsert: no SDK catalogue writer yet",
            },
        },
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


def _calls_by_function(engine: str, surface: str) -> dict[tuple[str, str | None], int]:
    """{(file, enclosing top-level function): direct calls} for one engine and surface."""
    out: dict[tuple[str, str | None], int] = {}
    for e, s, kind, rel, line in findings(ROOT):
        if (e, s, kind) == (engine, surface, "calls"):
            key = (rel, enclosing_function((ROOT / rel).read_text("utf-8"), line))
            out[key] = out.get(key, 0) + 1
    return out


def test_a_converted_engines_direct_calls_are_only_the_listed_ones():
    """Every direct call of a listed engine and surface sits in a listed function, and every
    listed function still holds one. The first half stops the list hiding a new call; the
    second stops an entry outliving the call it was ruled for."""
    for (engine, surface), files in LISTED_DIRECT_CALLS.items():
        held = _calls_by_function(engine, surface)
        listed = {(rel, fn) for rel, fns in files.items() for fn in fns}
        outside = {f"{rel}:{fn}": n for (rel, fn), n in held.items() if (rel, fn) not in listed}
        assert not outside, f"{engine}/{surface}: direct calls outside the listed functions: {outside}"
        empty = sorted(f"{rel}:{fn}" for rel, fn in listed - set(held))
        assert not empty, f"{engine}/{surface}: listed functions that hold no direct call: {empty}"
        assert sum(held.values()) == BASELINE["counts"][engine][surface]["calls"]


def test_the_enclosing_function_is_the_top_level_one():
    """Control for the check above: a call in a nested function belongs to the function that
    holds it, and a call at module level or in a method belongs to none."""
    source = (
        "import x\n"               # 1
        "x.go()\n"                 # 2
        "def outer():\n"           # 3
        "    def inner():\n"       # 4
        "        x.go()\n"         # 5
        "    return inner\n"       # 6
        "class C:\n"               # 7
        "    def m(self):\n"       # 8
        "        x.go()\n"         # 9
        "async def later():\n"     # 10
        "    x.go()\n"             # 11
    )
    assert enclosing_function(source, 2) is None
    assert enclosing_function(source, 5) == "outer"
    assert enclosing_function(source, 9) is None
    assert enclosing_function(source, 11) == "later"
