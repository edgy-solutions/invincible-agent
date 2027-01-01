# ADR-0036 — Config layering: seed, overlay, composition

**Status:** Accepted (pattern + composition site). Written before the first overlay, so the pattern is doctrine rather than whatever the first deployment improvised.
**Amended 2026-12-22:** overlays exist and compose at load time; §2's site is restated to load time through one shared composer per shape, and §3's properties bind the code. See the amendment.
**Date:** 2026-08-03
**Deciders:** Platform team
**Related:**
  - The **Topaz policy repo** — the precedent. Git-asserted grants, sync tools with disjoint prune
    scopes, validate → reconcile → readback, revocation-by-removal. This ADR generalizes it.
  - [ADR-0034](ADR-0034-trust-lifecycle-admission-policy-decision-records-autonomous-path.md) — the trust
    table is ratifiable config; its rungs are exactly the kind of content work must own differently.
  - [ADR-0035](ADR-0035-two-planes-process-and-data-with-embedded-provenance.md) — source mappings are
    config too, and the restricted-boundary rule that makes overlays necessary is stated there.
  - [ADR-0029](ADR-0029-process-workflow-model-spo-steps-restate.md) — workflow definitions are
    git-asserted config; they inherit this pattern when work authors its own processes.

## Context

The Topaz repo answered this once, for authorization: **structure syncs, content overlays, the
mechanism is identical on both sides.** That answer was scoped to one artifact class and it held.

The surface has since grown well past it. Every one of these is ratifiable data that the open repo
seeds and work must own differently:

| surface | seeded here | work owns |
|---|---|---|
| qualification statuses | five, `qualifying` flagged as doubtful | the states engineers actually use |
| disposition rules | demo ruleset | rules citing real process docs |
| trust table | empty, born-supervised | actual rungs per vendor-format |
| source mappings | an empty template | filled contracts against real sheets |
| workflow definitions | the grouped review | work's own processes |
| audience / capability grants | example identities | real identities, non-email claims |

Without a stated pattern, each of these acquires a different answer at deploy time — and the answers
will be worse than the Topaz one because they will be improvised under delivery pressure. The
constraint that forces this is already standing and permanent: **internal process detail cannot cross
the fence**, so "just put the real values in the seed repo" was never available.

## Decision

### 1. Three layers, and the open repo ships the first two

- **Mechanism** — schema, validation, loaders. `validate_ruleset`, the status vocabulary's
  loud-refusal loader, the mapping template's shape. **Ships once, runs identically on both sides.**
- **Seed** — honest starting content, flagged where weak (`qualifying` carries its own
  delete-me-if-wrong note in-file). Never a placeholder pretending to be a decision.
- **Overlay** — work's deltas, in a work-side repo. Never syncs outward.

### 2. Composition happens AT THE REPO, not at ingest

Work's repo composes seed + overlay in CI into the artifacts the **unchanged** ingest consumes.

Rejected, with reasons:

- **Overlay-at-ingest** (the ingest job composes before landing). Rejected primarily because it
  breaks a property this codebase already depends on: **`ruleset_ref` / `trust_table_ref` are content
  hashes of an artifact you can open and read.** Composing at ingest makes the hash cover something
  that never existed as a file, so "what exactly was this decision made under?" becomes
  unanswerable by inspection — and that question is the entire point of those refs.
- **Per-mechanism overlays** (each loader learns layering). Rejected outright: N implementations of
  one law, which is the two-escapers problem at config scale. They will disagree, once, in
  production.

Composition **emits the composed artifact** as a readable file. Debugging a config question must
never require mentally replaying a merge.

### 3. Three properties, each inherited from the Topaz arc rather than invented

**a. The composed result passes the SAME validation.** Work's overlay + seed runs the identical
`validate_*` gate the seed passes alone. A work-side typo minting a phantom status fails at work's
ingest exactly as it would here — because the mechanism ships with the seed, the overlay inherits
its guards for free. This is the property that makes overlays safe rather than merely convenient.

**b. Provenance carries the LAYER.** The composed artifact's hash covers the merged content, and each
entry records which layer asserted it. An auditor asking *"who decided `ltb_only` exists — us or the
platform?"* gets an answer. Without this, an overlay silently launders a work decision into something
that looks like an upstream default, which is the same laundering ADR-0035 refuses for data sources.

**c. DELETION MUST BE EXPRESSIBLE.** Work must be able to say *"no `qualifying` state here"* as an
overlay **statement**, not by forking the seed file. This is the clause most likely to be skipped and
the one that decides whether the pattern survives: without it, the first unwanted seed entry forces a
fork, and a fork means work stops inheriting mechanism updates — the overlay becomes a copy, and the
whole layering collapses into two divergent repos.

The Topaz precedent already has the shape: **revocation-by-removal**, where absence in the composed
result is a first-class, auditable outcome rather than an accident.

### 4. The restricted boundary holds BY CONSTRUCTION

The overlay repo lives at work and never syncs outward. Nothing in the seed repo learns an internal
fact. The reverse channel is the established structural-summary protocol: shape described, content
withheld — *"eleven statuses, three seed entries deleted"* is reviewable and names nothing.

## Consequences

- **The team-contribution model gets its enabling infrastructure.** The overlay repo is where a
  funded team's domain content lives — their statuses, rules, mappings — inside the extension
  contract's legal zone by construction.
- Work gains a **CI composition step**: a real new build dependency, and the honest cost of this
  decision. Mitigated by composition emitting a readable artifact.
- **Seed quality now matters differently.** A seed entry is a suggestion work must actively delete,
  so a bad seed is friction rather than a bug — which is why `qualifying` ships flagged.
- Every future config surface inherits the pattern instead of inventing one.

## Non-goals

- **Building the composition tool.** This ADR fixes the *site* and the properties; the tool is work.
- **Migrating existing config.** The Topaz repo already works; it is the precedent, not a customer.
- **A merge algebra.** Start with the simplest rule that satisfies §3c — overlay entries replace or
  delete by key, seed applies where the overlay is silent. Anything richer waits for a case.

## Open questions

1. **Overlay granularity** — per-file, per-entry, or per-field? Per-entry is the lean (it makes
   deletion natural), but a real overlay will show whether field-level merge is ever wanted.
2. **Does the composed artifact get committed, or built fresh each time?** Committing makes the
   deployed state readable in git; building keeps one source of truth. Lean: build, but publish the
   composed artifact alongside the deployment so it is inspectable.
3. **Do workflow definitions overlay at all,** or does work simply author its own? A process is
   arguably not a delta on someone else's process — unlike a vocabulary, where deltas are natural.
   Deferred to the first work-authored workflow.

## Amendment 2026-12-22: composition moved to load time; the ADR follows on the site, the code follows on the properties

**What exists.** Overlays exist now. The count below was taken on master at `39bbbde7`
(2026-12-24), correcting the first count of 2026-12-22.

**The counting rule.** A *loader* is one config shape that a deployment can overlay at load
time, from a directory search path named by an environment variable. A shape counts once, however
many modules read it. Two kinds of reader are not loaders:

- a reader that only collects names from the overlays to check them, such as
  `policy/sync/validate_policy.py`'s content-kind names;
- a startup guard, such as finance's `overlay_start.py`.

By that rule there are **21 loaders**. None composes at the repo. Eighteen compose over a shipped
seed. Three have no seed and read only their overlay directories: the fiscal calendar, the
variance selection and the menu blocks.

**Eleven** of them compose through the SDK's five shared composers, at 14 call sites:

- `iagent_mesh.declarations.compose_rows`: seven shapes, one call site each:
  - finance export profiles (`agent_fleet/finance_agent/export_profiles.py`)
  - measure verbs (`measure_verbs.py`)
  - measure methods (`method_registry.py`)
  - case-routing triggers (`agent_fleet/restate_analyst/case_routing.py`)
  - decision tables (`decision_table.py`)
  - answer export profiles (`agent_fleet/utils/answer_exports.py`)
  - refusal grantor families (`src/iagent/authz/refusal.py`)
- `iagent_mesh.graph_manifest.compose`: the graph policy (`agent_fleet/graph_host/main.py`)
- `iagent_mesh.ingest.compose`: content kinds (`src/iagent/content_kinds.py`)
- `iagent_mesh.systems_of_record.compose`: systems of record (`src/iagent/origin_resolver.py`)
- `iagent_mesh.task_kinds.compose`: task kinds, one shape read at four sites:
  - `src/iagent/human_tasks.py`
  - `agent_fleet/restate_analyst/main.py`
  - `agent_fleet/restate_analyst/socratic_elicitation.py`
  - `agent_fleet/safety_agent/served_kinds.py`

The other **ten** carry merge code of their own:

- `agent_fleet/finance_agent/fiscal_calendar.py` (`load_calendars`): no seed. A later directory's
  row replaces an earlier one whole.
- `agent_fleet/finance_agent/variance_selection.py` (`load_selections`): no seed, and the same
  rule.
- `agent_fleet/finance_agent/instance_overlays.py` (`load_instances`): adds only, and refuses a
  row that collides with the seed.
- `src/iagent/export_profiles.py`: replaces a row whole, and has its own `deleted: true`
  tombstone.
- `src/iagent/canvas_template.py`: an overlay template replaces the seed template of that id
  whole.
- `agent_fleet/safety_agent/measures.py` (`platform_programs`)
- `policy/sync/capability_grant_sync.py` (`apply_capability_overlays`): adds only.
- `agent_fleet/restate_analyst/workflow_definition.py` (`definition_dirs`): a search path. A
  deployment's definition replaces the platform's of the same id whole.
- `src/iagent/review_shapes.py` (`load_review_shapes`): an overlay row replaces the seed row of
  the same `review_shape`, with no tombstone.
- `src/iagent/menu_blocks.py` (`compose`): no seed. A later directory's file replaces an earlier
  one's.

**Not counted:** `agent_fleet/planning_agent/seed.py` (`PLANNING_SEED_OVERLAY`). It overlays a
seed, but it is one file, not a search path, and it can only rename. It swaps the display names
of rows the seed already has, and it refuses an unknown collection or id. It cannot add or delete
a row, so §3c does not apply to it. It falls under §3b, recording which layer named a row, only if
a decision record ever cites a planning label by reference. It is not in step 2 below.

The status line's "No overlay exists yet" no longer holds, and §2's site was not followed.

**The question: which moves, the ADR or the code? Both, on different clauses.**

**The ADR moves on §2, the site.** §2 rejected composition at ingest for two reasons. Today's
practice answers one of them and leaves the other owed:

- *"N implementations of one law."* This was the stronger reason, and a shared composer answers
  it. A loader that calls `compose_rows` has not learned layering; it is handed it. The objection
  is to the ten loaders that compose for themselves, not to load time.
- *"The ref must hash an artifact you can open."* This is still owed, and it is now a requirement
  on the loader, not on CI. Where a decision record cites composed config by reference (as
  `ruleset_ref` and `trust_table_ref` do), the reference is a content hash **of the composed
  result**, and the composed result can be written out as a readable file on request. Graph host
  does the first half: each composed graph has a content ref
  (`iagent_mesh.graph_manifest.manifest_ref`). Its own comment says composition happens at the
  repo, and so does the matching comment in finance's `method_registry.py`. Both predate this
  amendment and are corrected when next touched. Config that no record cites by reference owes
  neither.

So §2 is restated: **composition happens at load time, through one shared composer per config
shape, owned by the SDK. CI composition is no longer required.** The CI composition step listed in
Consequences is withdrawn with it.

**The code moves on §3, the properties.** §3's three properties are what made overlays safe, and
they bind wherever composition happens:

- **§3a, the same validation.** The first count read eight self-composing loaders, and it holds
  at all of them but two. `platform_programs` checks only that a value is non-empty, and a later
  overlay silently overwrites an earlier one. The capability-grant overlay validates only in part.
  `review_shapes` and `menu_blocks`, added by this count, have not yet been read for it; step 2
  reads them.
- **§3b, provenance carries the layer.** It holds at **none** of the shared composers. A composed
  entry does not record which layer asserted it; the source survives only in error messages or a
  side map. This is the property most worth building, and it is built once, in the SDK composer,
  not once per loader.
- **§3c, deletion is expressible.** It holds in the shared composers, where `deleted: true`
  tombstones a seed row, and in `src/iagent/export_profiles.py`, which has its own tombstone. It
  does not hold in the canvas-template, review-shape or platform-program loaders. There an overlay
  can replace a seed row but not remove one, so removing a seed entry means forking the seed. It
  does not arise in the three loaders with no seed (the calendar, the variance selection and the
  menu blocks): every row they hold comes from an overlay, and a row is removed by editing the
  overlay that ships it. Two loaders are add-only: `load_instances` and the capability-grant
  overlay. The capability grants govern access, so whether a grant overlay may delete is decided
  under access review and not assumed here.

**The order of work this implies** (not built by this amendment):

1. Layer provenance in the SDK composers (§3b). This is an SDK change, reviewed there.
2. Move the ten self-composing loaders onto a shared composer, or have each record why it can't.
   `platform_programs` goes first, because it is the one that fails §3a.
3. A composed-result hash wherever a decision record cites composed config (§2's second reason).

**Open questions, answered by practice.**
1. Granularity is **per row**: an overlay row replaces a seed row whole, keyed by name or id.
   The exception is `load_instances`, which only adds and refuses a row that collides with the
   seed. Nothing has asked for field-level merge.
2. The composed artifact is **built fresh at each load, not committed**. The lean holds, and the
   inspectable form is the readable output required above.
3. Workflow definitions **overlay by id, with full replacement**, under answer 1's per-row rule.
   A deployment's definition replaces the platform's definition of the same id whole, as the
   loader's own docstring says (`workflow_definition.definition_dirs`). No definition is
   merged into another, so the question's point holds: a process is not a delta on someone
   else's process. But a definition is still overlaid, and step 2 covers it.
