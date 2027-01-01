# The store census

Status: slice 1 of ADR-0054 (`docs/adr/ADR-0054-data-classes-every-write-declares-what-it-is.md`).
Where this page and the ADR differ, the ADR wins.

## What it does

`src/iagent/store_census.py` derives the set of stores this repo writes to, and compares it with the
one declaration file, `policy/store_classes.yaml` (one row per store: reproducibility, authority,
sync, and a producer for a `rebuildable` store).

    .venv/Scripts/python.exe -m iagent.store_census --root . [--json]

## The population is derived

The detector reads tracked files only (`git ls-files`) and never imports the code it scans. A store id
is `<backend>:<name>`. Every write of the kinds below is either a derived site or an underivable site
with a reason; none of those is dropped silently. The forms the rules do not see are listed under
"Not seen by the rules". The kinds covered:

- SQL on Postgres, DuckDB and sqlite: `INSERT INTO`, `UPDATE`, `DELETE FROM`, `CREATE TABLE`, `COPY`,
  `ALTER TABLE`, `TRUNCATE` and `DROP TABLE`. A table name joined in with `+`, `%`, `%s` or `.format(...)` is computed, also when
  only part of it is joined in: `"INSERT INTO audit_" + t` is one computed site, never `audit_`. The
  same holds for a Cypher label and a SPARQL graph. A piece of a string build is read only as part of
  the whole build.
- Neo4j Cypher: one id per label and relationship type for `MERGE`/`CREATE` and `SET n:Label`. A write
  through a variable (`SET n.p = ...`, `SET n += {...}`, `REMOVE n.p`, `DELETE n`, `DETACH DELETE n`)
  lands in the labels that variable is bound to in the same query. A variable with no bound label is
  `unbound-variable`. `SET n:Label` counts only when `n` appears in a node pattern of the same text.
- Weaviate: `collections.create` and `collections.delete(<name>)`, and `.data.insert/insert_many/update/replace/delete_by_id/delete_many`
  and `.batch` on a handle traced to `collections.get(<name>)`. The same data write on a handle that a
  function returned, a parameter or `self.<attr>`, in a file that uses Weaviate, is `untraced-handle`.
  `collections.delete_all()` names no collection, so it is `clear-all` with no store.
- DataHub urns (`datahub:<entityType>@<platform>`, one id per platform).
- Restate `ctx.set`, `ctx.clear` and `ctx.clear_all`. The key is the first argument or `name=`.
- SPARQL: `INSERT DATA`, `DELETE DATA`, `INSERT {`, `DELETE {`, `DELETE WHERE`, `DROP` and `CLEAR`
  (`GRAPH <g>`, `ALL`, `DEFAULT`, `NAMED`). A named graph is `sparql:<g>`. No graph, or `ALL`/`DEFAULT`/
  `NAMED`, is `unscoped-graph`.
- Object-store `put_object`.

A rule that cannot derive a name returns no store and a reason (`computed`, `unknown-service`,
`no-service`, `unscoped-graph`, `unbound-variable`, `untraced-handle`, `clear-all`). It never returns a stand-in
constant. Those sites are reported as underivable.

## Restate

A key that is not a literal still has a derived service, so it counts as `restate:<service>/*` with
reason `computed-key`; `ctx.clear_all()` is `restate:<service>/*` with reason `clear-all`.

A handler decorated by a service variable writes that service's state. A module-level helper takes the
services whose handlers reach it by bare-name calls within the same module, to a fixed point. A helper
reached from two services writes both, so it has a site for each. A helper that no handler reaches is
`unknown-service`, even when the module holds exactly one service: there is no single-service guess.
A write in a module with no Restate service is `no-service`. Calls through attributes, arguments or
other modules are not followed.

## Scope is printed

In scope: tracked `*.py`, `*.sql`, `*.cypher` outside `tests/`, `docs/` and `baml_shared/baml_client/`.
Everything else that looks like a write, and file writes (`open(..., "w")`), is listed as an
out-of-scope candidate, so a narrowed scope stays visible.

A file in scope that cannot be read is also a candidate, never dropped: `oversize` (over `MAX_BYTES`),
`unreadable`, `binary`, or `unparseable` (Python that does not parse).

## Not seen by the rules

These forms are writes, but no rule reports them. None of them occurred in the tree when this page
was written:

- SPARQL `LOAD`, `MOVE`, `COPY` and `ADD`.
- A query assembled with `+=` or `" ".join([...])`, where the write keyword and the pattern it writes
  through are in different pieces.
- Lowercase Cypher (`match (a:Box) set a.p = 1`). The query marker is case-sensitive on purpose, so
  lowercase prose is not read as a query.
- The second and later tables of a multi-table `TRUNCATE a, b`. Only the first is reported.

## Still out of scope

- Writes made over HTTP: DataHub's GraphQL and the Topaz directory. The detector sees calls and query
  text in Python, SQL and Cypher, not requests to a service that owns its own store.
- The SQL backend is guessed per file from its imports (`duckdb`, then `sqlite3`, else Postgres). A file
  that imports duckdb and also writes Postgres is labelled duckdb throughout.

## Label first

Slice 1 gates on nothing about the unclassified count. The report carries it. The CLI exits 2 only for
a malformed declaration: a row that sets `releasability` (reserved), a shape name as a field value, a
`rebuildable` row with no producer (or both `here:` and `external:`), a `here:` producer naming no
function in the tree, `write-back` with no `cite`, a duplicate store, or a bad id.

## Phantoms and external doors

A declared store with no write in this tree is a phantom, unless its producer is `external:`. A
single-repo census cannot see another repo, so it lists those as `external_only` and does not call
them absent (ADR-0054, 2026-09-17 amendment, section 6).
