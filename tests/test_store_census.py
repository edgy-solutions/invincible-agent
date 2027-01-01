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


# ------------------------------------------------------------------ 7. every write is a site or a reason


def py(*lines: str) -> str:
    """A planted module from literal lines, so a line number in an assertion is the line written here."""
    return "\n".join(lines) + "\n"


def rows(root: Path) -> list[tuple]:
    """(function, line, backend, store, reason) for every site, in line order."""
    return sorted(((s.function, s.line, s.backend, s.store, s.reason) for s in sc.derive_sites(root)),
                  key=lambda r: (r[1], str(r[3])))


def test_sparql_drops_clears_and_deletes_are_sites(tmp_path):  # fault 1a
    root = make_repo(tmp_path, {"q.py": py(
        "def f(c, g):",
        '    c.update("DROP SILENT GRAPH <http://x/g1>")',
        '    c.update("CLEAR GRAPH <http://x/g2>")',
        '    c.update("CLEAR ALL")',
        '    c.update("DROP DEFAULT")',
        '    c.update("DELETE WHERE { <a> <b> ?c }")',
        '    c.update("DELETE { GRAPH <http://x/g3> { ?a ?b ?c } } WHERE { ?a ?b ?c }")',
        '    c.update(f"DROP SILENT GRAPH <{g}>")',
    )})
    assert rows(root) == [
        ("f", 2, "sparql", "sparql:http://x/g1", "literal"),
        ("f", 3, "sparql", "sparql:http://x/g2", "literal"),
        ("f", 4, "sparql", None, "unscoped-graph"),
        ("f", 5, "sparql", None, "unscoped-graph"),
        ("f", 6, "sparql", None, "unscoped-graph"),
        ("f", 7, "sparql", "sparql:http://x/g3", "literal"),
        ("f", 8, "sparql", None, "computed"),
    ]


def test_weaviate_untraced_handle_is_underivable_not_dropped(tmp_path):  # fault 1b
    root = make_repo(tmp_path, {"w.py": py(
        "class S:",
        "    def a(self):",
        "        self.col.data.insert({})",
        "def b(client):",
        '    return client.collections.get("X")',
        "def c(client):",
        "    h = b(client)",
        '    h.data.delete_by_id("u")',
        '    h.data.update(uuid="1")',
    )})
    assert rows(root) == [
        ("S.a", 3, "weaviate", None, "untraced-handle"),
        ("c", 8, "weaviate", None, "untraced-handle"),
        ("c", 9, "weaviate", None, "untraced-handle"),
    ]


def test_cypher_writes_through_a_variable_land_in_its_labels(tmp_path):  # fault 1c
    root = make_repo(tmp_path, {"n.py": py(
        "def f(tx, lab):",
        '    tx.run("MATCH (a:Box {id: $i}) SET a.x = $x")',
        '    tx.run("MATCH (a:Box) SET a += {y: 1}")',
        '    tx.run("MATCH (a:Box) REMOVE a.z")',
        '    tx.run("MATCH (a:Box) DELETE a")',
        '    tx.run("MATCH (n:Crate) DETACH DELETE n")',
        '    tx.run("MATCH (n) DETACH DELETE n")',
        '    tx.run("MATCH (n) SET n.p = 1")',
        '    tx.run(f"MATCH (r:{lab}) DETACH DELETE r")',
    )})
    assert rows(root) == [
        ("f", 2, "neo4j", "neo4j:Box", "literal"),
        ("f", 3, "neo4j", "neo4j:Box", "literal"),
        ("f", 4, "neo4j", "neo4j:Box", "literal"),
        ("f", 5, "neo4j", "neo4j:Box", "literal"),
        ("f", 6, "neo4j", "neo4j:Crate", "literal"),
        ("f", 7, "neo4j", None, "unbound-variable"),
        ("f", 8, "neo4j", None, "unbound-variable"),
        ("f", 9, "neo4j", None, "computed"),
    ]


def test_sql_table_joined_in_is_computed_never_a_constant(tmp_path):  # fault 1d
    root = make_repo(tmp_path, {"a.py": py(
        "def f(cur, t, s):",
        '    cur.execute("INSERT INTO " + t + " (a) VALUES (1)")',
        '    cur.execute("DELETE FROM " + s + "." + t)',
        '    cur.execute("UPDATE %s SET a = 1" % t)',
        '    cur.execute("INSERT INTO {} (a) VALUES (1)".format(t))',
    )})
    assert rows(root) == [("f", n, "postgres", None, "computed") for n in (2, 3, 4, 5)]


def test_restate_write_outside_any_service_is_underivable(tmp_path):  # fault 1e
    root = make_repo(tmp_path, {"r.py": py(
        "def helper(ctx, k):",
        '    ctx.set("a", 1)',
        "    ctx.clear(k)",
        "    ctx.clear_all()",
    )})
    assert rows(root) == [("helper", n, "restate", None, "no-service") for n in (2, 3, 4)]


def test_restate_clear_and_clear_all_are_writes(tmp_path):  # fault 12 (and 1e, inside a service)
    root = make_repo(tmp_path, {"r.py": py(
        "import restate",
        'svc = restate.Service("billing")',
        "@svc.handler()",
        "async def h(ctx):",
        '    ctx.clear("total")',
        "    ctx.clear_all()",
    )})
    assert rows(root) == [
        ("h", 5, "restate", "restate:billing/total", "literal"),
        ("h", 6, "restate", "restate:billing/*", "clear-all"),
    ]


def test_skipped_in_scope_files_are_candidates(tmp_path, monkeypatch):  # fault 2
    root = make_repo(tmp_path, {
        "big.py": 'def f(c):\n    c.execute("INSERT INTO huge (a) VALUES (1)")\n',
        "gone.py": "x = 1\n",
        "ok.py": "y = 1\n",
    })
    (root / "gone.py").unlink()
    monkeypatch.setattr(sc, "MAX_BYTES", 20)
    assert sc.out_of_scope_candidates(root) == [sc.Candidate("big.py", "oversize"),
                                                sc.Candidate("gone.py", "unreadable")]
    assert sc.derive_sites(root) == []


def test_set_label_needs_a_bound_variable(tmp_path):  # fault 3
    root = make_repo(tmp_path, {
        "p.py": py('PROMPT = "A chaining or selection table is set whole: decision, after (see the rows) it is read."'),
        "n.py": py("def f(s):", '    s.run("MATCH (n:X) SET n:Y")'),
    })
    assert rows(root) == [("f", 2, "neo4j", "neo4j:Y", "literal")]


def test_orphan_helper_in_a_single_service_module_is_unknown_service(tmp_path):  # fault 4 (and 10)
    root = make_repo(tmp_path, {"r.py": py(
        "import restate",
        'svc = restate.Service("billing")',
        "async def orphan(ctx):",
        '    ctx.set("z", 1)',
        "@svc.handler()",
        "async def h(ctx):",
        '    ctx.set("y", 1)',
    )})
    assert rows(root) == [
        ("orphan", 4, "restate", None, "unknown-service"),
        ("h", 7, "restate", "restate:billing/y", "literal"),
    ]


# ------------------------------------------------------------------ 8. faults that survived mutation


@pytest.mark.parametrize("verb", ["update", "replace"])
def test_weaviate_update_and_replace_are_writes(tmp_path, verb):  # fault 7
    root = make_repo(tmp_path, {"w.py": py("def f(client):",
                                           f'    client.collections.get("Alpha").data.{verb}(uuid="1")')})
    assert rows(root) == [("f", 2, "weaviate", "weaviate:Alpha", "literal")]


@pytest.mark.parametrize("verb", ["delete_by_id", "delete_many"])
def test_weaviate_deletes_are_writes(tmp_path, verb):  # fault 8
    root = make_repo(tmp_path, {"w.py": py("def f(client):",
                                           f'    client.collections.get("Alpha").data.{verb}("1")')})
    assert rows(root) == [("f", 2, "weaviate", "weaviate:Alpha", "literal")]


def test_computed_sparql_graph_is_underivable(tmp_path):  # fault 13
    root = make_repo(tmp_path, {"q.py": py(
        "def f(c, g):",
        '    c.update(f"INSERT DATA {{ GRAPH <{g}> {{ <a> <b> <c> }} }}")',
    )})
    assert rows(root) == [("f", 2, "sparql", None, "computed")]


def test_computed_bucket_is_underivable(tmp_path):  # fault 14
    root = make_repo(tmp_path, {"o.py": py("def f(s3, b, k):", "    s3.put_object(Bucket=b, Key=k, Body=b'')")})
    assert rows(root) == [("f", 2, "objectstore", None, "computed")]


def test_unparseable_file_is_a_candidate(tmp_path):  # fault 19
    root = make_repo(tmp_path, {"bad.py": "def (:\n"})
    assert sc.out_of_scope_candidates(root) == [sc.Candidate("bad.py", "unparseable")]


def test_docstring_sql_gives_no_site(tmp_path):  # fault 21
    root = make_repo(tmp_path, {
        "d.py": py('"""INSERT INTO modoc (a) VALUES (1): documented, not run."""',
                   "def f(c):",
                   '    """INSERT INTO foo (a) VALUES (1) is what this would do."""',
                   "    return 1"),
    })
    assert rows(root) == []


def test_lowercase_prose_gives_no_sql_site(tmp_path):  # fault 22
    root = make_repo(tmp_path, {"p.py": py("def f():", '    return "insert into the table the rows that were read"')})
    assert rows(root) == []


def test_merge_on_create_set_is_only_the_merged_label(tmp_path):  # fault 23
    root = make_repo(tmp_path, {"n.py": py("def f(s):", '    s.run("MERGE (n:A) ON CREATE SET n.x = 1")')})
    assert rows(root) == [("f", 2, "neo4j", "neo4j:A", "literal")]


def test_loader_refuses_an_unknown_key(tmp_path):  # fault 27
    with pytest.raises(sc.DeclarationError, match="unknown key `colour`"):
        decl(tmp_path, row("    colour: red\n"))


def test_loader_refuses_another_version(tmp_path):  # fault 34
    with pytest.raises(sc.DeclarationError, match="version: 1"):
        decl(tmp_path, GOOD.replace("version: 1", "version: 2"))


def test_cli_exits_2_on_a_malformed_declaration(tmp_path, capsys):  # fault 31
    root = make_repo(tmp_path, {"a.py": "x = 1\n"})
    decl(tmp_path, row())  # a valid file first, so the next one is the only fault
    (root / "policy" / "store_classes.yaml").write_text(row("    releasability: public\n"), encoding="utf-8")
    assert sc.main(["--root", str(root)]) == 2
    assert "MALFORMED DECLARATION" in capsys.readouterr().err


def test_cli_exits_0_when_stores_are_only_unclassified(tmp_path, capsys):  # fault 32
    root = make_repo(tmp_path, {"a.py": 'def f(c):\n    c.execute("INSERT INTO stray (a) VALUES (1)")\n'})
    decl(tmp_path, GOOD)
    assert sc.main(["--root", str(root)]) == 0
    assert "unclassified: 1" in capsys.readouterr().out


# ------------------------------------------------------------------ constant-prefixed names


_PREFIXED = {
    "sql-add": ('cur.execute("INSERT INTO audit_" + t + " (a) VALUES (1)")', "postgres:audit_"),
    "sql-mod": ('cur.execute("INSERT INTO audit_%s (a) VALUES (1)" % t)', "postgres:audit_"),
    "sql-format": ('cur.execute("INSERT INTO audit_{} (a) VALUES (1)".format(t))', "postgres:audit_"),
    "sql-fstring": ('cur.execute(f"INSERT INTO audit_{t} (a) VALUES (1)")', "postgres:audit_"),
    "cy-add": ('s.run("MERGE (n:Audit_" + t + " {id: 1})")', "neo4j:Audit_"),
    "cy-mod": ('s.run("MERGE (n:Audit_%s {id: 1})" % t)', "neo4j:Audit_"),
    "cy-format": ('s.run("MERGE (n:Audit_{} {{id: 1}})".format(t))', "neo4j:Audit_"),
    "sp-mod": ('g.update("INSERT DATA { GRAPH <urn:audit:%s> { <a> <b> <c> } }" % t)', "sparql:urn:audit:"),
}


@pytest.mark.parametrize("form", sorted(_PREFIXED))
def test_a_constant_prefixed_name_is_computed_never_its_prefix(tmp_path, form):
    line, prefix = _PREFIXED[form]
    root = make_repo(tmp_path, {"a.py": f"def f(cur, s, g, t):\n    {line}\n"})
    sites = sc.derive_sites(root)
    assert [s.reason for s in sites] == ["computed"], sites  # one site: the build, not also its operand
    assert all(s.store is None for s in sites)
    assert prefix not in stores(root)


@pytest.mark.parametrize("line, store", [
    ('cur.execute("INSERT INTO audit_" + "log (a) VALUES (1)")', "postgres:audit_log"),
    ('cur.execute("INSERT INTO audit_log (a) VALUES (%s)" % t)', "postgres:audit_log"),
    ('cur.execute("INSERT INTO audit_log (a) VALUES ({})".format(t))', "postgres:audit_log"),
    ('s.run("MERGE (n:Audit {id: %s})" % t)', "neo4j:Audit"),
])
def test_a_whole_constant_name_stays_literal_through_a_build(tmp_path, line, store):  # control
    root = make_repo(tmp_path, {"a.py": f"def f(cur, s, t):\n    {line}\n"})
    sites = sc.derive_sites(root)
    assert [(s.store, s.reason) for s in sites] == [(store, "literal")], sites


# ------------------------------------------------------------------ rev-c's review at df0ad0ba

def test_truncate_and_drop_table_are_sql_sites(tmp_path):  # item 1: a write that empties a table
    root = make_repo(tmp_path, {"t.py": py(
        "def f(cur, tbl):",
        '    cur.execute("TRUNCATE answer_projection")',
        '    cur.execute("TRUNCATE TABLE ONLY task_projection")',
        '    cur.execute(f"TRUNCATE {tbl}")',
        '    cur.execute("DROP TABLE IF EXISTS old_rows")',
        '    cur.execute(f"DROP TABLE {tbl}")',
        '    note = "truncate the list, for the drop table stakes are high"',
    )})
    assert rows(root) == [
        ("f", 2, "postgres", "postgres:answer_projection", "literal"),
        ("f", 3, "postgres", "postgres:task_projection", "literal"),
        ("f", 4, "postgres", None, "computed"),
        ("f", 5, "postgres", "postgres:old_rows", "literal"),
        ("f", 6, "postgres", None, "computed"),
    ]


def test_weaviate_collection_delete_is_a_site(tmp_path):  # item 1: a write that empties a collection
    root = make_repo(tmp_path, {"w.py": py(
        "COLLECTION = 'Manuals'",
        "def f(client, name):",
        '    client.collections.delete("Predicates")',
        "    client.collections.delete(COLLECTION)",
        "    client.collections.delete(name)",
        "    client.collections.delete_all()",
    )})
    assert rows(root) == [
        ("f", 3, "weaviate", "weaviate:Predicates", "literal"),
        ("f", 4, "weaviate", "weaviate:Manuals", "literal"),
        ("f", 5, "weaviate", None, "computed"),
        ("f", 6, "weaviate", None, "clear-all"),
    ]


def test_restate_key_given_by_keyword_is_a_site(tmp_path):  # item 2: ctx.set(name=..., value=...)
    root = make_repo(tmp_path, {"r.py": py(
        "import restate",
        'svc = restate.Service("billing")',
        "@svc.handler()",
        "async def h(ctx, k):",
        '    ctx.set(name="total", value=1)',
        "    ctx.clear(name=k)",
    )})
    assert rows(root) == [
        ("h", 5, "restate", "restate:billing/total", "literal"),
        ("h", 6, "restate", "restate:billing/*", "computed-key"),
    ]


def test_clear_all_in_a_helper_two_services_reach_clears_both(tmp_path):  # fault 66
    root = make_repo(tmp_path, {"r.py": py(
        "import restate",
        'a = restate.Service("alpha")',
        'b = restate.VirtualObject("beta")',
        "async def wipe(ctx):",
        "    ctx.clear_all()",
        "@a.handler()",
        "async def ha(ctx):",
        "    await wipe(ctx)",
        "@b.handler()",
        "async def hb(ctx):",
        "    await wipe(ctx)",
    )})
    assert rows(root) == [
        ("wipe", 5, "restate", "restate:alpha/*", "clear-all"),
        ("wipe", 5, "restate", "restate:beta/*", "clear-all"),
    ]


def test_a_write_through_a_variable_lands_in_every_label_it_carries(tmp_path):  # fault 67 (and 58)
    root = make_repo(tmp_path, {"n.py": py(
        "def f(tx):",
        '    tx.run("MATCH (a:Box:Crate {id: $i}) SET a.x = $x")',
        '    tx.run("MATCH (a:Box)-[r:HOLDS]->(b:Item) SET r.w = 1")',
    )})
    assert rows(root) == [
        ("f", 2, "neo4j", "neo4j:Box", "literal"),
        ("f", 2, "neo4j", "neo4j:Crate", "literal"),
        ("f", 3, "neo4j", "neo4j:rel:HOLDS", "literal"),
    ]


@pytest.mark.parametrize("text", [
    "DROP GRAPH <http://x/g>",          # fault 63
    "CLEAR SILENT ALL",                 # fault 63
    'ctx.clear("k")',                   # fault 64
    "TRUNCATE answer_projection",       # item 1
    "DROP TABLE old_rows",              # item 1
    'client.collections.delete("A")',   # item 1
])
def test_an_out_of_scope_write_is_a_candidate(tmp_path, text):  # faults 63, 64 and item 1
    root = make_repo(tmp_path, {"notes.txt": text + "\n"})
    assert ("notes.txt", "write-keyword") in {(c.path, c.reason) for c in sc.out_of_scope_candidates(root)}
