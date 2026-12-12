"""THE SDK ADOPTION CENSUS IS A RATCHET: direct store clients per engine may only fall.

ca measured how many engines reach Weaviate / Neo4j with the vendor client instead of the SDK
protocols (`MeshVectors`, `MeshGraph`). This seal counts them (ast, not grep) and compares with
`direct_store_baseline.json`: a rise fails, a new engine/surface fails, and a FALL fails too until
the baseline is lowered, so a gain is locked in.
"""

from __future__ import annotations

import json
from pathlib import Path

from iagent_pure.store_client_census import PROVIDER_ADAPTER_EXCLUSIONS, census, findings

ROOT = Path(__file__).resolve().parents[2]
BASELINE = json.loads((Path(__file__).parent / "direct_store_baseline.json").read_text("utf-8"))
KINDS = ("imports", "constructions")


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
    """Ruled 2026-12-11: these three patterns -- and only these -- are provider adapters, not
    bypasses. Growing this dict changes what "zero" means, so a new entry must change this literal
    copy too, which means it was deliberate and reviewed, not a quiet side effect of some other
    PR."""
    assert PROVIDER_ADAPTER_EXCLUSIONS == {
        "agent_fleet/utils/mesh_writers/": (
            "directory of SDK writer-protocol implementations (MeshGraphWriter, "
            "MeshVectorsWriter) -- required to construct the vendor client by design"
        ),
        "agent_fleet/ontology_service/mesh_graph.py": (
            "implements MeshGraph by wrapping the vendor graph driver directly"
        ),
        "agent_fleet/utils/mesh_vectors.py": (
            "implements MeshVectors by wrapping the vendor vector client directly"
        ),
    }


def test_each_exclusion_matches_a_file_on_this_tree():
    """A stale entry (its file moved or gone) would exclude nothing today and something
    unintended tomorrow; it fails here instead."""
    stale = []
    for key in PROVIDER_ADAPTER_EXCLUSIONS:
        p = ROOT / key
        hit = any(p.rglob("*.py")) if key.endswith("/") else p.is_file()
        if not hit:
            stale.append(key)
    assert not stale, f"exclusions that match no file: {stale}"


def test_provider_adapters_are_excluded_from_the_census(tmp_path):
    fleet = tmp_path / "agent_fleet"
    writers = fleet / "utils" / "mesh_writers"
    writers.mkdir(parents=True)
    (writers / "neo4j_graph.py").write_text("import neo4j\n", "utf-8")
    (fleet / "utils" / "mesh_vectors.py").write_text("import weaviate\n", "utf-8")
    (fleet / "ontology_service").mkdir()
    (fleet / "ontology_service" / "mesh_graph.py").write_text("import neo4j\n", "utf-8")
    (fleet / "ontology_service" / "main.py").write_text("import neo4j\n", "utf-8")
    assert census(tmp_path) == {
        "ontology_service": {"graph": {"imports": 1, "constructions": 0}}}


def test_an_adapters_file_name_in_another_engine_is_still_counted(tmp_path):
    """The exclusions name paths, not file names: a mesh_graph.py, mesh_vectors.py or
    mesh_writers/ in any other engine is an ordinary direct client and is counted."""
    eng = tmp_path / "agent_fleet" / "eng"
    writers = eng / "mesh_writers"
    writers.mkdir(parents=True)
    (writers / "neo4j_graph.py").write_text("import neo4j\n", "utf-8")
    (eng / "mesh_graph.py").write_text("import neo4j\n", "utf-8")
    (eng / "mesh_vectors.py").write_text("import weaviate\n", "utf-8")
    assert census(tmp_path) == {"eng": {"graph": {"imports": 2, "constructions": 0},
                                        "vector": {"imports": 1, "constructions": 0}}}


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
        "bff-orchestrator": {"graph": {"imports": 1, "constructions": 0}},
        "eng": {
            # c.py: g.GraphDatabase.driver is not a constructor name; AsyncGraphDatabase is.
            "graph": {"imports": 1, "constructions": 1},
            "vector": {"imports": 2, "constructions": 1},
        },
    }
