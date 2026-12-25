"""git-asserted per-asset READ grants → Topaz directory sync.

WHY THIS EXISTS. Deny-by-default (the classification governing invariant:
`[[access-regulates-persona-domain]]`) means a subject reads an asset ONLY via
an EXPLICIT, AUDITABLE, per-asset grant. The DA-read gate (`data_broker.rego`)
is sealed and grants `can_read = reader | owner`. Owner relations come from
DataHub (`datahub_topaz_sync.py`). READER grants are the *human decision* —
"this subject may read this asset" — and at TS/SCI/proprietary/PII an
UNAUDITABLE grant is a grant that shouldn't exist. A manual `ds` directory
write has no git-blame, no PR, no named human on record. This module makes the
grant auditable: `policy/asset_grants.yaml` is the assertion, git-blame is the
audit trail, and this sync flows it into Topaz. It is the durable successor to
the manual-directory-write rehearsal (alice→reader→customers_gold).

THREE SYNCS, ONE DIRECTORY, DISJOINT SCOPE (no two prune the same relation):
  - topaz_sync.py         — persona/cell/group/member/user (git entitlements)
  - datahub_topaz_sync.py — dataset `owner` (DataHub resource facts)
  - grant_sync.py (THIS)  — dataset `reader` (git-asserted human grants)

ONE PRUNER, THE SEED (ruled 2026-11-16). Of every caller of `run()`, exactly one prunes `reader`
relations: the topaz-seed CronJob's CLI (`main()`), from the full input (committed policy plus
the approved-grant ledger rows not yet committed). Every other caller (the BFF's approval and
startup apply, engine-r's merge-time sync) is ADD-ONLY: `run(..., prune=False)`. An add-only
caller never holds the full input, and a pruner fed a partial input revokes what it did not see.
Reader is this tool's alone; it ensures grantee `user` objects exist
(idempotent, never pruned — the ADR-0026 sync owns `user`) and it PRUNES reader
relations not asserted in git (removing a grant from the file REVOKES it — the
deny-by-default direction).

The CLI also owns `document#page_reader`, the docs-page read grants written from
docpage_readers.yaml. It prunes that relation only against a present, well-formed readers file,
and the `reader` prune never lists it, so a run from any tree leaves it alone.

PROVE-THE-NEGATIVE ON THE GRANT PATH (the grant mechanism CREATES access, so a
bug that grants too broadly is a spill-generator — it gets the same fail-closed
discipline as the gate). A grant is REFUSED, not silently applied, when it is:
  - MALFORMED (missing subject / asset / granted_by) — the accountable-human
    field is REQUIRED; an anonymous grant is not a grant.
  - DANGLING (asset not present in the directory) — you cannot grant read on an
    asset that isn't there (deny-on-dangling, ADR-0025's orphan-scrub seam).
Any error → the sync applies NOTHING and exits non-zero, naming the offenders.
A malformed/dangling grant file does not partially apply.

TESTED CORE = the pure transforms (`load_grants`, `derive_grant_desired`) — no
network. The driver (validate-against-live, diff, apply, readback) is the I/O
shell; the allow-side-through-the-sealed-gate proof is an integration probe.
"""
from __future__ import annotations

import os
import sys
from dataclasses import dataclass

# Reuse the directory primitives verbatim (same object/relation/desired-state
# vocabulary as the other two syncs — one definition).
from topaz_sync import DirObject, DirRelation, DesiredState  # noqa: E402


# THIS sync's prune scope: dataset and document `reader` relations only. Excludes `user`
# (ensured-present, never pruned — ADR-0026 sync owns it) and `owner` (DataHub
# sync owns it). Disjoint from the other two tools' managed sets.
MANAGED_GRANT_OBJECT_TYPES: list[str] = []          # owns no object type outright
MANAGED_GRANT_RELATIONS = [("dataset", "reader"), ("document", "reader")]

# The docs-page read grants live on their own relation, which no `reader` prune lists. Only the
# CLI (`run_page_readers`) writes and prunes it.
PAGE_READER_RELATION = "page_reader"
MANAGED_PAGE_READER_RELATIONS = [("document", PAGE_READER_RELATION)]

#: The object types a grant may name. `dataset` is the default (an absent `kind:`).
GRANT_KINDS = ("dataset", "document")


@dataclass(frozen=True)
class GrantRecord:
    """One git-asserted read grant: <subject> may READ <asset>, asserted by a
    named human with a reason. subject = entitlement key (email); asset =
    dataset URN (the Topaz object id); granted_by/reason = the audit trail
    that git-blame anchors."""
    subject: str
    asset: str
    granted_by: str
    reason: str = ""
    kind: str = "dataset"      # Topaz object type of `asset`: dataset (URN) | document (doc_id)


def load_grants(raw: dict) -> tuple[list[GrantRecord], list[str]]:
    """PURE: a parsed asset_grants.yaml dict → (valid grants, errors).

    prove-the-negative: an entry missing subject / asset / granted_by is an
    ERROR (collected, not silently dropped) — the accountable-human field is
    required, so an anonymous or targetless grant is refused. Returns errors so
    the caller can refuse the whole apply if any exist (fail-closed: a broken
    grant file does not partially apply)."""
    grants: list[GrantRecord] = []
    errors: list[str] = []
    for i, entry in enumerate((raw or {}).get("grants") or []):
        subject = (entry or {}).get("subject") or ""
        asset = (entry or {}).get("asset") or ""
        granted_by = (entry or {}).get("granted_by") or ""
        kind = (entry or {}).get("kind", "dataset")
        if kind not in GRANT_KINDS:
            errors.append(f"grant[{i}] MALFORMED: kind {kind!r} is not one of "
                          f"{', '.join(GRANT_KINDS)} — {entry!r}")
            continue
        missing = [
            k for k, v in (("subject", subject), ("asset", asset), ("granted_by", granted_by))
            if not str(v).strip()
        ]
        if missing:
            errors.append(f"grant[{i}] MALFORMED: missing {', '.join(missing)} — {entry!r}")
            continue
        if kind == "document" and str(asset).startswith("urn:li:"):
            errors.append(f"grant[{i}] MALFORMED: a document grant's asset is a doc_id, not a "
                          f"DataHub URN (that is a dataset; drop `kind: document`) — {entry!r}")
            continue
        grants.append(GrantRecord(subject=subject, asset=asset, granted_by=granted_by,
                                  reason=(entry or {}).get("reason") or "", kind=kind))
    return grants, errors


def derive_grant_desired(grants: list[GrantRecord]) -> DesiredState:
    """PURE: valid grants → the DesiredState this sync seeds. One `reader`
    relation `dataset:<asset>#reader@user:<subject>` per grant, plus the
    grantee `user` object (ENSURE-present, never pruned here). Mirrors
    derive_asset_desired; the relation is `reader` (human grant) not `owner`
    (DataHub fact)."""
    state = DesiredState()
    for g in grants:
        state.objects.add(DirObject("user", g.subject))
        state.relations.add(
            DirRelation(
                object_type=g.kind,
                object_id=g.asset,
                relation="reader",
                subject_type="user",
                subject_id=g.subject,
            )
        )
    return state


def find_dangling(client, grants: list[GrantRecord], *, forgive: frozenset = frozenset(),
                  skipped: "list | None" = None) -> list[str]:
    """prove-the-negative (deny-on-dangling): a grant whose ASSET is not a
    `dataset` object in the directory is REFUSED — you cannot grant read on an
    asset that isn't there. Returns the offending grant descriptions. The live
    dataset objects are the reference (seeded by datahub_topaz_sync).

    POINT LOOKUPS, deliberately not a listing: the question is "does THIS
    granted asset exist", so each unique asset is checked by exact key
    (object_exists) — O(granted assets), not O(all datasets), and immune to
    the store-iterator failure that a full list walks into at catalog scale
    (live E00000 list-500 at 9k+ datasets; this call sitting on list_objects
    was the domino that starved the ontology/task/capability syncs after the
    asset sync had already survived the same 500 via its degraded mode).

    `forgive` is the set of `(subject, asset, kind)` keys that came from the decision ledger, and
    `skipped` is the list the caller passes to receive those that dangle (the same rule as an
    unknown export grant: skipped alone, reported). Both default to off: every dangling grant
    refuses, which is the seed CLI's behaviour for committed policy."""
    exists: dict[str, bool] = {}
    dangling: list[str] = []
    for g in grants:
        if g.kind == "document":
            # Topaz has no authority over which documents exist: a document's existence
            # is attested by the corpus, so it is ENSURED by sync_grants, never refused
            # here. The Engine W identity census is what measures whether a grant reaches
            # a retrievable source.
            continue
        if g.asset not in exists:
            exists[g.asset] = client.object_exists("dataset", g.asset)
        if not exists[g.asset]:
            if skipped is not None and (g.subject, g.asset, g.kind) in forgive:
                # A LEDGER grant whose asset has since disappeared is skipped ALONE and reported
                # by the caller: one stale approved row must not stop every other grant (and every
                # revocation) from applying. A COMMITTED grant is never forgiven here.
                skipped.append(g)
                continue
            dangling.append(
                f"DANGLING: {g.subject} → reader on {g.asset} (asset not in directory; "
                f"granted_by={g.granted_by})"
            )
    return dangling


def snapshot_grants(client) -> DesiredState:
    """This sync's managed live state: dataset and document `reader` relations ONLY.
    Excludes `user` (ensure-not-prune) and `owner` (other sync's). The
    exclusion is what makes plan_diff never emit a user or owner deletion."""
    live = DesiredState()
    for obj_type, rel in MANAGED_GRANT_RELATIONS:
        live.relations.update(client.list_relations(object_type=obj_type, relation=rel))
    return live


def sync_grants(client, grants: list[GrantRecord], *, prune: bool = True):
    """Apply git-asserted reader grants. Ensures grantee `user` objects exist
    (idempotent, NEVER pruned), then diffs+applies the managed `reader`
    relations. With prune=True, reader relations NOT in git are REVOKED (git is
    the source of truth for grants). Returns the applied Plan."""
    from topaz_sync import plan_diff, apply_plan

    desired = derive_grant_desired(grants)

    # Ensure grantee users exist (the reader relation's subject). Never pruned.
    for u in {o for o in desired.objects if o.type == "user"}:
        client.set_object(u)

    # Ensure granted DOCUMENT objects exist (idempotent, never pruned): the corpus attests
    # a document exists; Topaz holds no authority over it, so there is nothing to dangle.
    for d in sorted({g.asset for g in grants if g.kind == "document"}):
        client.set_object(DirObject("document", d))

    # Managed diff over reader relations only (no objects managed here — the
    # dataset objects belong to the DataHub sync; users to the ADR-0026 sync).
    desired_managed = DesiredState(objects=set(), relations=set(desired.relations))
    live = snapshot_grants(client)
    plan = plan_diff(desired_managed, live.objects, live.relations)
    if not prune:
        plan.del_objects = []
        plan.del_relations = []
    apply_plan(client, plan, {})
    return plan


def readback_grants(client, grants: list[GrantRecord]) -> tuple[int, int]:
    """Positive control: every git-asserted grant must resolve `can_read` TRUE
    through the sealed gate's permission (`reader | owner`). A missing relation
    FAILS LOUD (`[[verification-must-fail]]`). This is the sync's OWN reference
    (the relations it wrote resolve — catches an inert apply); the reference-
    INDEPENDENT proof (a real token through central_gateway → data_broker) is
    the composed-path seal (`[[composed-path-seal]]`)."""
    checked = failures = 0
    for g in grants:
        checked += 1
        if not client.check(g.kind, g.asset, "can_read", g.subject):
            print(f"  [FAIL] {g.subject} can_read {g.asset}")
            failures += 1
    return checked, failures


#: Exit code: the approved-grant ledger is configured but cannot be read. Nothing is applied and
#: nothing is pruned: an unreachable store must never revoke a grant it holds.
EXIT_LEDGER_UNREADABLE = 5

#: Exit code: the docs-page readers file is absent beside the asset grants. Nothing is applied and
#: nothing is pruned: a tree without the file must never revoke page grants it does not know.
EXIT_DOCPAGE_READERS_ABSENT = 6

#: GRANT_SYNC_LEDGER value that declares a deployment with no approved-grant ledger. Without the
#: ledger the seed writes revoked grants back and prunes approvals not yet committed, so an unset
#: ledger is refused unless the deployment says, in so many words, that it has none.
LEDGER_DECLARED_ABSENT = "absent"

_LEDGER_SELECT = ("SELECT seq, subject, asset, kind, entry, granted_by, reason "
                  "FROM access_grant_ledger ORDER BY seq")


def read_ledger(dsn: str) -> list:
    """Every row of `access_grant_ledger`: grants AND revocations (`entry`). A table that does not exist yet is an EMPTY
    ledger (no BFF has recorded a grant); any other failure (connect, auth, query) RAISES, so the
    caller can refuse to prune."""
    import psycopg2

    conn = psycopg2.connect(dsn, connect_timeout=10)
    try:
        with conn.cursor() as cur:
            try:
                cur.execute(_LEDGER_SELECT)
            except psycopg2.errors.UndefinedTable:
                return []
            cols = ("seq", "subject", "asset", "kind", "entry", "granted_by", "reason")
            return [dict(zip(cols, r)) for r in cur.fetchall()]
    finally:
        conn.close()


DOCPAGE_READERS_FILENAME = "docpage_readers.yaml"
DOCPAGE_READERS_GRANTED_BY = "seed"
DOCPAGE_READERS_REASON = ("derived read grant for an existing DocPage "
                          "(scripts/generate_docpage_readers.py)")


def docpage_reader_grants(raw: dict) -> tuple[list[GrantRecord], list[str]]:
    """PURE: a parsed docpage_readers.yaml (`pages: {<page IRI>: [<authz_id>, ...]}`) ->
    (one document grant per (page, reader), errors). The page IRI is the Topaz `document`
    object id as is; a page mapped to an empty list is read by nobody and adds nothing. A
    `pages` mapping that names no page is an error."""
    pages = (raw or {}).get("pages")
    if not isinstance(pages, dict):
        return [], ["docpage_readers MALFORMED: `pages` is not a mapping of page IRI -> readers"]
    if not pages:
        return [], ["docpage_readers MALFORMED: names no page"]
    grants: list[GrantRecord] = []
    errors: list[str] = []
    for iri in sorted(pages, key=str):
        readers = pages[iri]
        if not isinstance(iri, str) or not iri.strip() or not isinstance(readers, list) \
                or not all(isinstance(r, str) and r.strip() for r in readers):
            errors.append(f"docpage_readers[{iri!r}] MALFORMED: a page IRI maps to a list of "
                          "non-empty reader ids")
            continue
        for reader in sorted(set(readers)):
            grants.append(GrantRecord(subject=reader, asset=iri, kind="document",
                                      granted_by=DOCPAGE_READERS_GRANTED_BY,
                                      reason=DOCPAGE_READERS_REASON))
    return grants, errors


def load_docpage_reader_grants(grants_file: str) -> tuple["list[GrantRecord] | None", list[str]]:
    """The docs-page readers in the SAME directory as the asset-grants file in use. Absent:
    (None, []), for the caller to refuse. Present but malformed or unreadable: ([], errors), for
    the caller to refuse before any write."""
    import yaml

    path = os.path.join(os.path.dirname(os.path.abspath(grants_file)), DOCPAGE_READERS_FILENAME)
    if not os.path.isfile(path):
        return None, []
    try:
        with open(path, encoding="utf-8") as f:
            raw = yaml.safe_load(f) or {}
    except (OSError, yaml.YAMLError) as exc:
        return [], [f"docpage_readers MALFORMED: unreadable ({type(exc).__name__})"]
    return docpage_reader_grants(raw)


def derive_page_reader_desired(grants: list[GrantRecord]) -> DesiredState:
    """PURE: docs-page grants -> the grantee `user` objects plus one `page_reader` relation per grant."""
    state = DesiredState()
    for g in grants:
        state.objects.add(DirObject("user", g.subject))
        state.relations.add(
            DirRelation(
                object_type="document",
                object_id=g.asset,
                relation=PAGE_READER_RELATION,
                subject_type="user",
                subject_id=g.subject,
            )
        )
    return state


def snapshot_page_readers(client) -> DesiredState:
    """The live `document#page_reader` relations, and nothing else."""
    live = DesiredState()
    for obj_type, rel in MANAGED_PAGE_READER_RELATIONS:
        live.relations.update(client.list_relations(object_type=obj_type, relation=rel))
    return live


def sync_page_readers(client, grants: list[GrantRecord]):
    """Apply the docs-page grants. Ensures grantee `user` objects and granted `document` objects
    exist (never pruned), then diffs and applies `page_reader` relations only. Always prunes: only
    the CLI calls it, and only with a present, well-formed readers file. Returns the Plan."""
    from topaz_sync import plan_diff, apply_plan

    desired = derive_page_reader_desired(grants)
    for u in sorted({o.id for o in desired.objects if o.type == "user"}):
        client.set_object(DirObject("user", u))
    for d in sorted({g.asset for g in grants}):
        client.set_object(DirObject("document", d))
    live = snapshot_page_readers(client)
    plan = plan_diff(DesiredState(objects=set(), relations=set(desired.relations)),
                     live.objects, live.relations)
    apply_plan(client, plan, {})
    return plan


def run_page_readers(grants: list[GrantRecord], topaz_url: str, *, out=None, err=None) -> int:
    """Sync the docs-page readers, then read every grant back through `can_read`. Exit 0 ok;
    4 when a grant does not resolve."""
    from topaz_sync import TopazClient

    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err
    with TopazClient(topaz_url) as client:
        plan = sync_page_readers(client, grants)
        print(f"synced: +{len(plan.add_relations)} page reader grants, "
              f"-{len(plan.del_relations)} revoked", file=out)
        failures = 0
        for g in grants:
            if not client.check("document", g.asset, "can_read", g.subject):
                print(f"  [FAIL] {g.subject} can_read {g.asset}", file=out)
                failures += 1
    if failures:
        print(f"FAIL: {failures} docs-page grant(s) did not resolve can_read", file=err)
        return 4
    return 0


def main() -> int:
    """CLI (the seed CronJob, THE one pruner): sync git-asserted reader grants into Topaz.
    The input is committed policy UNION the approved-grant ledger rows not yet committed, when
    PROJECTOR_POSTGRES_DSN is set. A ledger that is configured but unreadable exits 5 having
    applied and pruned NOTHING. The docs-page readers (docpage_readers.yaml beside the grants
    file) are applied only after the reader grants succeed, to `document#page_reader`.
    Env: ASSET_GRANTS_FILE (default policy/asset_grants.yaml), TOPAZ_DIRECTORY_URL,
    PROJECTOR_POSTGRES_DSN (the ledger; unset = REFUSED unless GRANT_SYNC_LEDGER=absent),
    GRANT_SYNC_LEDGER (only `absent`: this deployment has no ledger; committed policy only).
    Exit: 0 ok · 2 malformed grants · 3 dangling grants · 4 readback failed · 5 ledger unreadable, not configured, or contradicted
    · 6 docs-page readers file absent.
    Malformed/dangling → apply NOTHING (fail-closed: a broken grant file does
    not partially apply)."""
    import yaml

    grants_file = os.getenv("ASSET_GRANTS_FILE", "policy/asset_grants.yaml")
    topaz_url = os.getenv("TOPAZ_DIRECTORY_URL", "http://topaz-svc:9393")

    with open(grants_file) as f:
        raw = yaml.safe_load(f) or {}
    docpage_grants, docpage_errors = load_docpage_reader_grants(grants_file)
    if docpage_grants is None:
        print("REFUSED — the docs-page readers file (docpage_readers.yaml) is absent beside the "
              "asset grants: this policy tree predates it, or the overlay did not supply it. "
              "Nothing applied, nothing pruned.", file=sys.stderr)
        return EXIT_DOCPAGE_READERS_ABSENT
    if docpage_errors:
        print("REFUSED — malformed docs-page readers (fix the file; nothing applied):", file=sys.stderr)
        for e in docpage_errors:
            print(f"  {e}", file=sys.stderr)
        return 2
    rows: list = []
    dsn = os.getenv("PROJECTOR_POSTGRES_DSN", "").strip()
    declared = os.getenv("GRANT_SYNC_LEDGER", "").strip()
    if declared and declared != LEDGER_DECLARED_ABSENT:
        print(f"REFUSED — unknown GRANT_SYNC_LEDGER value {declared!r} (the only declaration is "
              f"{LEDGER_DECLARED_ABSENT!r}); nothing applied, nothing pruned.", file=sys.stderr)
        return EXIT_LEDGER_UNREADABLE
    if dsn and declared:
        print("REFUSED — GRANT_SYNC_LEDGER=absent but a ledger is configured "
              "(PROJECTOR_POSTGRES_DSN is set): the two settings disagree; nothing applied, "
              "nothing pruned.", file=sys.stderr)
        return EXIT_LEDGER_UNREADABLE
    if not dsn and not declared:
        print("REFUSED — no approved-grant ledger is configured: a sync without the ledger writes "
              "revoked grants back and prunes approvals not yet committed. Set the ledger's "
              "connection setting (PROJECTOR_POSTGRES_DSN), or declare a ledger-less deployment "
              "with GRANT_SYNC_LEDGER=absent; nothing applied, nothing pruned.", file=sys.stderr)
        return EXIT_LEDGER_UNREADABLE
    if not dsn:
        print("ledger: declared absent (GRANT_SYNC_LEDGER=absent); committed policy only")
    if dsn:
        try:
            rows = read_ledger(dsn)
        except Exception as exc:  # noqa: BLE001 -- ANY failure reading the ledger refuses the run
            print(f"REFUSED — the approved-grant ledger cannot be read ({type(exc).__name__}); "
                  "nothing applied, nothing pruned.", file=sys.stderr)
            return EXIT_LEDGER_UNREADABLE
        committed = raw.get("grants") or []
        if isinstance(committed, list):      # a non-list is malformed: load_grants refuses it below
            raw = {**raw, "grants": union_grants(committed, rows)}
        print(f"ledger: {len(rows)} row(s) unioned into committed policy")
    rc = run(raw, topaz_url, ledger_keys=ledger_grant_keys(rows))
    if rc != 0:
        return rc          # fail closed: the page readers are left as they are
    print(f"docs-page readers: {len(docpage_grants)} page reader grant(s) desired")
    return run_page_readers(docpage_grants, topaz_url)


def run(raw: dict, topaz_url: str, *, prune: bool = True, ledger_keys: frozenset = frozenset(),
        skipped: "list | None" = None, out=None, err=None) -> int:
    """The apply, from a parsed grants dict (`{"grants": [...]}`), not from a file: the same
    validate / prove-the-negative / sync / readback as the CLI, with the same exit codes. The BFF
    calls it with the committed policy plus the decision ledger, so a grant approved at runtime
    never needs a file in the pod.

    `prune` defaults to True, the seed CLI's behaviour (the one pruner). The BFF and engine-r pass
    `prune=False`: they only ADD readers, and a removal waits for the seed's next tick.

    `out` / `err` are where the report is written (default: the process streams). A caller that
    wants the text passes its own streams: redirecting the PROCESS streams is global, so two
    applies in two threads would capture each other's output (and lose their own).

    `ledger_keys`: keys that came from the ledger. One of those whose asset is gone is skipped
    alone (appended to `skipped` when given, and named in the report); the rest still apply."""
    from topaz_sync import TopazClient

    out = sys.stdout if out is None else out
    err = sys.stderr if err is None else err
    grants, malformed = load_grants(raw)
    if malformed:
        print("REFUSED — malformed grants (fix the grant source; nothing applied):", file=err)
        for e in malformed:
            print(f"  {e}", file=err)
        return 2
    print(f"loaded {len(grants)} well-formed grant(s)", file=out)

    with TopazClient(topaz_url) as client:
        gone: list = []
        dangling = find_dangling(client, grants, forgive=ledger_keys, skipped=gone)
        if dangling:
            print("REFUSED — dangling grants (asset not in directory; nothing applied):", file=err)
            for d in dangling:
                print(f"  {d}", file=err)
            return 3
        if gone:
            drop = {id(g) for g in gone}
            grants = [g for g in grants if id(g) not in drop]
            if skipped is not None:
                skipped.extend(gone)
            for g in gone:
                print(f"SKIPPED ledger grant: {g.subject} → reader on {g.asset} (asset no longer "
                      f"in directory; granted_by={g.granted_by}); every other grant applies",
                      file=out)

        plan = sync_grants(client, grants, prune=prune)
        print(f"synced: +{len(plan.add_relations)} reader grants, "
              f"-{len(plan.del_relations)} revoked", file=out)

        print("===== Readback (positive control — each grant resolves can_read) =====", file=out)
        checked, failures = readback_grants(client, grants)
        print(f"  checked={checked}  failures={failures}", file=out)
        if failures > 0:
            print("FAIL: a git-asserted grant does not resolve can_read — the apply lied.",
                  file=err)
            return 4
    return 0


def _grant_key(g: dict) -> tuple:
    return (g.get("subject"), g.get("asset"), g.get("kind") or "dataset")


def latest_acts(ledger: list) -> dict:
    """The latest act per grant key, in the ledger's order: by `seq` (the server's sequence) when
    the rows carry one, else the order given. Never the clock: `granted_at` is not read."""
    rows = sorted(enumerate(ledger), key=lambda p: (p[1].get("seq") is None, p[1].get("seq") or 0, p[0]))
    latest: dict = {}
    for _, r in rows:
        latest[_grant_key(r)] = r
    return latest


def union_grants(committed: list, ledger: list) -> list:
    """What the directory's readers must be: committed policy and the ledger, resolved by the
    LATEST act on each grant. A grant whose latest act is a revocation is out, whatever its source
    (a committed grant can be revoked without a commit); a grant whose latest act is a grant is
    in, and a later re-grant after a revocation puts it back. Committed policy wins the row's
    content when both name the key (its git history is the stronger record).

    The ledger is append-only: acts are never edited, a re-grant is a later row. A ledger row has
    `entry` 'grant' (the default, for rows that carry none) or 'revoke'."""
    out = {_grant_key(g): dict(g) for g in committed if isinstance(g, dict)}
    rest = [g for g in committed if not isinstance(g, dict)]    # kept: load_grants reports them
    for key, row in latest_acts(ledger).items():
        if (row.get("entry") or "grant") == "revoke":
            out.pop(key, None)
        else:
            out.setdefault(key, {
                "subject": row["subject"], "asset": row["asset"],
                "kind": row.get("kind") or "dataset",
                "granted_by": row["granted_by"], "reason": row.get("reason") or ""})
    return list(out.values()) + rest


def ledger_grant_keys(ledger: list) -> frozenset:
    """The keys of the ledger's GRANT rows: the ones `run` may skip alone when their asset is gone."""
    return frozenset(_grant_key(r) for r in ledger if (r.get("entry") or "grant") == "grant")


if __name__ == "__main__":
    sys.exit(main())
