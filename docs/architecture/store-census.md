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
is `<backend>:<name>`. Rules cover Postgres/DuckDB/sqlite SQL, Neo4j Cypher (one id per label and
relationship type), Weaviate collections, DataHub urns (`datahub:<entityType>@<platform>`, one id per
platform), Restate `ctx.set`/`ctx.clear` keys, SPARQL updates and object-store puts.

A rule that cannot derive a name returns no store and a reason (`computed`, `unknown-service`). It
never returns a stand-in constant. Those sites are reported as underivable. A Restate key that is not
a literal still has a derived service, so it counts as `restate:<service>/*` with reason `computed-key`.

A Restate write outside a handler takes the services whose handlers reach it by calls within the same
module. A helper reached from two services writes both, so it has a site for each. A helper that no
handler reaches is `unknown-service`. Calls through attributes, arguments or other modules are not
followed.

## Scope is printed

In scope: tracked `*.py`, `*.sql`, `*.cypher` outside `tests/`, `docs/` and `baml_shared/baml_client/`.
Everything else that looks like a write, and file writes (`open(..., "w")`), is listed as an
out-of-scope candidate, so a narrowed scope stays visible.

## Label first

Slice 1 gates on nothing about the unclassified count. The report carries it. The CLI exits 2 only for
a malformed declaration: a row that sets `releasability` (reserved), a shape name as a field value, a
`rebuildable` row with no producer (or both `here:` and `external:`), a `here:` producer naming no
function in the tree, `write-back` with no `cite`, a duplicate store, or a bad id.

## Phantoms and external doors

A declared store with no write in this tree is a phantom, unless its producer is `external:`. A
single-repo census cannot see another repo, so it lists those as `external_only` and does not call
them absent (ADR-0054, 2026-09-17 amendment, section 6).
