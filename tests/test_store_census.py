"""ADR-0054 slice 1: the store census derives its population and reads one declaration file.

Each backend rule has a planted-write control, and a computed-name control that must NOT get an id
(a constant is not a derivation). Nothing here asserts exact counts of the real repo: that would be a
hardcoded list by another name.
"""

from __future__ import annotations

import subprocess
import textwrap
from pathlib import Path

import pytest

from iagent import store_census as sc

ROOT = Path(__file__).resolve().parents[1]


def make_repo(tmp_path: Path, files: dict[str, str], track: bool = True) -> Path:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    for rel, body in files.items():
        f = tmp_path / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(textwrap.dedent(body), encoding="utf-8")
        if track:
            subprocess.run(["git", "-C", str(tmp_path), "add", rel], check=True)
    return tmp_path


def stores(root: Path) -> set[str]:
    return sc.derive_population(sc.derive_sites(root))


# ------------------------------------------------------------------ 1. rule controls


def test_postgres_literal(tmp_path):
    root = make_repo(tmp_path, {"a.py": 'def f(cur):\n    cur.execute("INSERT INTO ledger.rows (a) VALUES (1)")\n'})
    assert stores(root) == {"postgres:ledger.rows"}


def test_postgres_computed_gets_no_id(tmp_path):
    root = make_repo(tmp_path, {"a.py": 'def f(cur, t):\n    cur.execute(f"INSERT INTO {t} (a) VALUES (1)")\n'})
    sites = sc.derive_sites(root)
    assert sc.derive_population(sites) == set()
    assert [(s.store, s.reason) for s in sc.underivable(sites)] == [(None, "computed")]


def test_duckdb_and_sqlite_backends(tmp_path):
    root = make_repo(tmp_path, {
        "d.py": 'import duckdb\ndef f(c):\n    c.execute("CREATE TABLE IF NOT EXISTS lots (a int)")\n',
        "s.py": 'import sqlite3\ndef f(c):\n    c.execute("DELETE FROM panels WHERE a = 1")\n',
    })
    assert stores(root) == {"duckdb:lots", "sqlite:panels"}


def test_module_constant_resolves(tmp_path):
    root = make_repo(tmp_path, {"w.py": textwrap.dedent('''
        COLL = "Manuals"
        def f(client):
            col = client.collections.get(COLL)
            col.data.insert({"a": 1})
    ''')})
    assert stores(root) == {"weaviate:Manuals"}


def test_neo4j_labels_and_rels(tmp_path):
    root = make_repo(tmp_path, {"n.py": textwrap.dedent('''
        def f(s):
            s.run("MERGE (a:Person:Admin {id: $i}) MERGE (a)-[:KNOWS]->(b:Thing) ON CREATE SET a.x = 1")
            s.run("MATCH (n) SET n:Flagged")
    ''')})
    assert stores(root) == {"neo4j:Person", "neo4j:Admin", "neo4j:Thing", "neo4j:rel:KNOWS", "neo4j:Flagged"}


def test_neo4j_interpolated_label_is_computed(tmp_path):
    root = make_repo(tmp_path, {"n.py": 'def f(s, label):\n    s.run(f"MERGE (a:{label} {{id: $i}})")\n'})
    sites = sc.derive_sites(root)
    assert sc.derive_population(sites) == set()
    assert {s.reason for s in sc.underivable(sites)} == {"computed"}


def test_weaviate_literal_chain_and_create_and_computed(tmp_path):
    root = make_repo(tmp_path, {"w.py": textwrap.dedent('''
        def a(client):
            client.collections.get("Alpha").data.insert_many([])
        def b(client):
            client.collections.create("Beta", properties=[])
        def c(client, name):
            col = client.collections.get(name)
            with col.batch.dynamic() as b:
                pass
        def read_only(client):
            client.collections.get("Gamma").query.fetch_objects()
    ''')})
    sites = sc.derive_sites(root)
    assert sc.derive_population(sites) == {"weaviate:Alpha", "weaviate:Beta"}
    assert [(s.store, s.reason) for s in sc.underivable(sites)] == [(None, "computed")]


def test_datahub_two_platforms_two_stores_and_computed(tmp_path):
    root = make_repo(tmp_path, {"d.py": textwrap.dedent('''
        from datahub.emitter.mce_builder import make_dataset_urn, make_ml_model_urn
        def f(em, plat):
            em.emit(MetadataChangeProposalWrapper(entityUrn=make_ml_model_urn(platform="mesh", model_name="m", env="PROD"), aspect=1))
            em.emit(MetadataChangeProposalWrapper(entityUrn=make_dataset_urn("pg", "t", "PROD"), aspect=1))
            em.emit(MetadataChangeProposalWrapper(entityUrn=make_dataset_urn(plat, "t", "PROD"), aspect=1))
            em.emit(MetadataChangeProposalWrapper(entityUrn="urn:li:dataset:(urn:li:dataPlatform:s3,x,PROD)", aspect=1))
    ''')})
    sites = sc.derive_sites(root)
    assert sc.derive_population(sites) == {"datahub:mlModel@mesh", "datahub:dataset@pg", "datahub:dataset@s3"}
    assert len(sc.underivable(sites)) == 1 and "datahub:catalog" not in sc.derive_population(sites)


def test_restate_literal_and_computed_key(tmp_path):
    root = make_repo(tmp_path, {"r.py": textwrap.dedent('''
        import restate
        svc = restate.Service("billing")
        @svc.handler()
        async def h(ctx, k):
            ctx.set("total", 1)
            ctx.set(k, 2)
    ''')})
    sites = sc.derive_sites(root)
    assert sc.derive_population(sites) == {"restate:billing/total", "restate:billing/*"}
    assert {s.reason for s in sites if s.store == "restate:billing/*"} == {"computed-key"}


def test_restate_helper_takes_the_services_that_reach_it(tmp_path):
    """Two services in one module: a helper reached from one handler writes that service's state,
    a helper reached from both writes both, and a helper no handler reaches stays underivable."""
    root = make_repo(tmp_path, {"r.py": textwrap.dedent('''
        import restate
        a = restate.Service("alpha")
        b = restate.VirtualObject("beta")
        async def only_a(ctx):
            ctx.set("x", 1)
        async def shared(ctx):
            ctx.set("y", 1)
        async def deeper(ctx):
            await shared(ctx)
        async def orphan(ctx):
            ctx.set("z", 1)
        @a.handler()
        async def ha(ctx):
            await only_a(ctx)
            await deeper(ctx)
        @b.handler()
        async def hb(ctx):
            await shared(ctx)
    ''')})
    sites = sc.derive_sites(root)
    assert sc.derive_population(sites) == {"restate:alpha/x", "restate:alpha/y", "restate:beta/y"}
    assert [(s.function, s.reason) for s in sc.underivable(sites)] == [("orphan", "unknown-service")]


def test_sparql_graph_and_default(tmp_path):
    root = make_repo(tmp_path, {"q.py": textwrap.dedent('''
        def f(c):
            c.update("INSERT DATA { GRAPH <http://x/g1> { <a> <b> <c> } }")
            c.update("DELETE DATA { <a> <b> <c> }")
    ''')})
    assert stores(root) == {"sparql:http://x/g1", "sparql:default"}


def test_objectstore_bucket(tmp_path):
    root = make_repo(tmp_path, {"o.py": 'def f(s3, k):\n    s3.put_object(Bucket="lake", Key=k, Body=b"")\n'})
    assert stores(root) == {"objectstore:lake"}


def test_sql_and_cypher_files(tmp_path):
    root = make_repo(tmp_path, {
        "sql/a.sql": "CREATE TABLE audit_log (id int);\n",
        "sql/b.cypher": "MERGE (n:Seed {id: 1});\n",
    })
    assert stores(root) == {"postgres:audit_log", "neo4j:Seed"}


# ------------------------------------------------------------------ 2. scope controls


def test_scope_controls(tmp_path):
    root = make_repo(tmp_path, {
        "tests/t.py": 'def f(c):\n    c.execute("INSERT INTO in_tests VALUES (1)")\n',
        "docs/x.py": 'def f(c):\n    c.execute("INSERT INTO in_docs VALUES (1)")\n',
        "notes.txt": "INSERT INTO in_txt VALUES (1)\n",
        "w.py": 'def f():\n    open("out.txt", "w").write("x")\n',
    })
    (root / "untracked.py").write_text('def f(c):\n    c.execute("INSERT INTO ghost VALUES (1)")\n')
    assert stores(root) == set()
    cands = {(c.path, c.reason) for c in sc.out_of_scope_candidates(root)}
    assert ("notes.txt", "write-keyword") in cands
    assert ("w.py", "file-write") in cands
    assert not any(p == "untracked.py" for p, _ in cands)


# ------------------------------------------------------------------ 3. declaration loader

GOOD = """
version: 1
stores:
  - store: neo4j:Thing
    reproducibility: rebuildable
    authority: here
    sync: none
    producer:
      external: other-repo/assets/make.py
"""


def decl(tmp_path: Path, body: str, files: dict[str, str] | None = None) -> list[sc.Declaration]:
    (tmp_path / "policy").mkdir(exist_ok=True)
    for rel, text in (files or {}).items():
        (tmp_path / rel).write_text(text, encoding="utf-8")
    p = tmp_path / "policy" / "store_classes.yaml"
    p.write_text(textwrap.dedent(body), encoding="utf-8")
    return sc.load_declarations(p, tmp_path)


def row(extra: str = "", store: str = "neo4j:Thing", repro: str = "stateful", authority: str = "here",
        sync: str = "none") -> str:
    return (f"version: 1\nstores:\n  - store: {store}\n    reproducibility: {repro}\n"
            f"    authority: {authority}\n    sync: {sync}\n{extra}")


def test_loader_accepts_valid_rows(tmp_path):
    rows = decl(tmp_path, GOOD)
    assert rows[0].store == "neo4j:Thing" and rows[0].external
    assert decl(tmp_path, row())[0].producer is None


def test_loader_here_producer_exists(tmp_path):
    body = row("    producer:\n      here: m.py::make\n", repro="rebuildable")
    assert decl(tmp_path, body, {"m.py": "def make():\n    pass\n"})[0].producer == {"here": "m.py::make"}


@pytest.mark.parametrize("name,body,needle", [
    ("releasability", row("    releasability: public\n"), "RESERVED"),
    ("shape name", row(repro="of-record-elsewhere"), "shape name"),
    ("rebuildable without producer", row(repro="rebuildable"), "requires a producer"),
    ("both doors", row("    producer:\n      here: m.py::make\n      external: r/p.py\n", repro="rebuildable"),
     "exactly one"),
    ("missing function", row("    producer:\n      here: m.py::nope\n", repro="rebuildable"), "names no function"),
    ("write-back without cite", row(sync="write-back"), "requires a `cite`"),
    ("bad id", row(store="catalog"), "store id"),
    ("bad authority", row(authority="mine"), "`authority` must be"),
    ("bad external form", row("    producer:\n      external: nopath\n", repro="rebuildable"), "<repo>/<path>"),
])
def test_loader_refusals(tmp_path, name, body, needle):
    with pytest.raises(sc.DeclarationError, match=needle):
        decl(tmp_path, body, {"m.py": "def make():\n    pass\n"})


def test_loader_refuses_duplicate_store(tmp_path):
    body = row() + "  - store: neo4j:Thing\n    reproducibility: stateful\n    authority: here\n    sync: none\n"
    with pytest.raises(sc.DeclarationError, match="duplicate"):
        decl(tmp_path, body)


# ------------------------------------------------------------------ 4. census arithmetic


def test_census_arithmetic(tmp_path):
    root = make_repo(tmp_path, {"a.py": textwrap.dedent('''
        def f(c, s):
            c.execute("INSERT INTO known (a) VALUES (1)")
            c.execute("INSERT INTO stray (a) VALUES (1)")
    ''')})
    mk = lambda store, producer: sc.Declaration(store, "rebuildable", "here", "none", producer, None)  # noqa: E731
    decls = [
        mk("postgres:known", {"here": "a.py::f"}),
        mk("postgres:ghost", {"here": "a.py::f"}),
        mk("neo4j:Elsewhere", {"external": "other/p.py"}),
    ]
    rep = sc.census(root, decls)
    assert rep.population == {"postgres:known", "postgres:stray"}
    assert rep.classified == {"postgres:known"}
    assert set(rep.unclassified) == {"postgres:stray"} and rep.unclassified["postgres:stray"][0].line == 4
    assert rep.phantoms == ["postgres:ghost"]
    assert rep.external_only == ["neo4j:Elsewhere"]
    assert "neo4j:Elsewhere" not in rep.phantoms


def test_census_refuses_stateful_with_no_producer(tmp_path):
    root = make_repo(tmp_path, {"a.py": "x = 1\n"})
    rep = sc.census(root, [sc.Declaration("postgres:t", "stateful", "here", "none", None, None)])
    assert [s for s, _ in rep.refused] == ["postgres:t"]


# ------------------------------------------------------------------ 5/6. the real repo


def test_shipped_declarations_load_and_have_no_phantoms():
    decls = sc.load_declarations(ROOT / sc.DECLARATIONS, ROOT)
    assert decls
    pop = sc.derive_population(sc.derive_sites(ROOT))
    rep = sc.census(ROOT, decls)
    for d in decls:
        assert d.store in pop or d.store in rep.external_only, f"{d.store} is a phantom"
    assert rep.phantoms == []


def test_real_repo_census_finds_each_backend():
    pop = sc.derive_population(sc.derive_sites(ROOT))
    assert pop
    backends = {s.split(":", 1)[0] for s in pop}
    for b in ("postgres", "neo4j", "weaviate", "restate"):
        assert b in backends, f"the scan found no {b} store: a silent empty scan"
