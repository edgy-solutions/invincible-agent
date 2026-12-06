# engine-fin on a real dataset: the deployment checklist

**Who this is for:** the platform engineer who points engine-fin at a deployment's own earned-value
asset instead of the notional seed.

**What it is:** every key that must be set, and every grant that must exist, for engine-fin to read
that asset as the caller. It lists keys only. It holds no values, and the sandbox's values are not
a template.

**Unset means notional.** With `FIN_DATASET_URN` unset, engine-fin answers from its seed and none of
this applies. Once it is set, engine-fin refuses to start unless sections 1 and 2 hold. The error is
a lifespan `RuntimeError` beginning "FIN_DATASET_URN is set but the deployment cannot honour it:",
followed by each problem (`asset_inputs.check_config`).

Sections 3 and 4 are not checked at startup. They fail at the first read, as a 403 or a 503.

## 1. The dataset (engine-fin's env: `engineFinance.env`)

| key | needed | checked at startup |
|---|---|---|
| `FIN_DATASET_URN` | the switch | must start `urn:li:dataset:` and have more after it |
| `FIN_DATASET_BANNER` | yes, with the URN | must be non-empty. It is the line that stops a synthetic asset from reading as real |
| `FIN_DATASET_CONTRACT` | yes, with the URN | must name a contract that loads and passes section 2 |
| `FIN_ASSET_MAX_ROWS` | no (default 100000) | if set, a positive integer. A larger read is a 422 `asset_too_large` |
| `FIN_DRILL_MAX_ROWS` | no (default 10000, or `FIN_ASSET_MAX_ROWS` when that is lower) | if set, a positive integer no larger than `FIN_ASSET_MAX_ROWS`; boot refuses otherwise. More rows under a drill than this is a 422 `download_too_large` on the download; a page has no cap |
| `CENTRAL_GATEWAY_URL` | yes, with the URN | must be non-empty. It comes from the chart's shared configmap, not from `engineFinance.env` |

The base `values.yaml` sets none of the `FIN_` keys.

## 2. The contract

To bring a dataset whose columns have your own names (`roles`), with its own calendar, versions and extra keys, follow [bringing-a-real-finance-dataset.md](bringing-a-real-finance-dataset.md); the table below is the fixed-name form.

| item | needed |
|---|---|
| `DATASET_CONTRACT_DIR` | no. Default: `/app/contracts` in the image, `<repo>/contracts` in a checkout |
| `<dir>/<contract_id>.yaml` | yes. Its `contract_id` must equal the file's stem |
| `columns`: `program_id`, `program_name`, `control_account`, `work_package`, `period` | each declared, typed `string`, required, `nullable: false` |
| `columns`: `program_bac`, `bcws`, `bcwp`, `acwp` | each declared, typed as a number, required, `nullable: false` |
| `scope` | `program_id` |
| grain (key) | non-empty, and a subset of {`work_package`, `period`} |
| `dependencies` | `program_name` and `program_bac` determined by `program_id`; `control_account` determined by `work_package` |
| `currency` | optional: three capital letters (ISO 4217), e.g. `EUR`. Without it amounts are labelled USD for one release, with one boot warning |

**Or name your own columns: `roles`.** A contract that declares a `roles` key maps the built-ins'
standard roles to its own columns, and then the nine names above are not required. The key is a
mapping of role word to a declared column: `budget`, `planned`, `earned`, `actual` (all four
required, each a numeric column, required, `nullable: false`; `planned`, `earned` and `actual` are
`additive_over` both the work package and the period, so that a cumulative column is refused; the
budget is not, and is read in one of the two forms below) and optionally `program_name` (a string
column the scope determines; without it the program's name is its id). The other roles are not
named here, because the contract already declares them: the program is the `scope` (never `none`),
the period is `period.column`, and the control account and work package are the last two columns of
`hierarchy` (so `period.column` and `hierarchy` are required). The grain must contain the work
package and the period. It may also hold **extra keys**: a key column that is not a hierarchy level,
the period or the version column (a cost element, say). Each must be a required, `nullable: false`
string column, and EACH of planned, earned and actual must list it in `additive_over`; a contract
that does not is refused at boot, naming the amount column and the key, because an amount is never
summed over a key silently. The built-ins sum planned, earned and actual over the extra keys to one
row per (hierarchy path, period[, version]) before any measure sees them; the budget is never
summed over them (it is determined by the program or by the work package, so it is the same on every
row of a package, and a package whose rows disagree is refused). A drill and its row counts open to
the finer rows the amount was computed from. A contract with no `roles` key keeps one row per
(work package, period[, version]). The budget is read in one of two
forms, whichever the dependencies declare: determined by the scope (the program's single budget), or
determined by the work package (the program's budget is the sum of one value per work package, taken
before the window, so a windowed read still sees every package's budget). That form reads every
period before the window, because the budget needs them, so a windowed question over it reaches the
row cap sooner than the same window over the program form; past the cap the read refuses
(`AssetTooLarge`), it never truncates. A budget determined by neither is refused. A column plays one
role. A contract with no `roles` key reads exactly as before.

A drill value (`fin_variance_drivers` rows) carries the fingerprint of the column map it was served
under; changing the mapping makes an older value open as `drill_stale` (409).

**A contract that declares versions: a built-in reads one.** When the contract declares `version_dimension`, every built-in that reads the dataset answers over ONE version, never a sum across versions. The version column may sit in the grain (it is its own dimension, never a role, the scope, the period or a hierarchy level). A built-in's row (and a variance-candidates row, which reads one version and must name it: a `version` param or a `default_version`) may declare `default_version`, one of the contract's versions (the engine refuses to start otherwise, naming the measure, the file, the default and the versions). Without a default the `version` slot is mandatory and a question that omits it is asked for one (422, the versions listed); with a default it is optional and the answer says `version_source: default`. The answer carries `version` and `version_source` and its provenance names the version; a drill value carries it, so a changed version is refused. A contract that declares no versions is unchanged, and a `version` sent to it is refused. Over a versioned contract a declared state row (TCPI and VAC in the sample) must list `version`, which is then required; boot refuses one that lists none.

`tests/fixtures/fin_program_c/` is the worked example of a contract with its own names (a `roles` map), its own 13-period calendar, two declared versions and a work-package budget; `tests/finance/test_program_c_answers_every_function.py` serves the engine over it and checks every function against figures computed from its CSV.

**Every read enforces the whole contract**, not only these columns. A broken rule is a 502
`asset_contract_violation`, which names the rule and the column but never a value.

## 3. The grants (policy files and their syncs)

Two grants, both **per user**. Neither file resolves a group name.

| item | where | needed |
|---|---|---|
| a reader grant on the URN: `subject`, `asset`, `granted_by`, `reason` (`kind` defaults to `dataset`) | `policy/asset_grants.yaml` → `grant_sync` | one entry per person who will ask |
| the `dataset` object for the URN | `datahub_topaz_sync`, from DataHub | yes. The URN must be a DATASET entity in DataHub. Otherwise `grant_sync` refuses the grant as dangling |
| program membership: the program key, `grant_to`, `granted_by`, `reason` | `policy/program_members.yaml` → `program_member_sync` | yes. The program key must equal the asset's `program_id` value. A `svc:` principal is never a member |
| a declared row's `cells` | the row's `policy.cells`, resolved through `groups.yaml` | only for a declared measure that sets `cells` |

The rules behind this:
- **No group path to a dataset read.** In Topaz, `can_read = reader | owner`, and both relations
  take `user` only (`templates/topaz-configmap.yaml`, the `dataset` type).
- **A DataHub owner can read too.** `owner` comes from the DataHub owners that `datahub_topaz_sync`
  copies.
- **What each refusal looks like:**
  - missing program membership: 403 `program_not_visible`, before the asset is asked for;
  - missing reader grant: 403 `access_denied`, with the refusal naming `reader(<urn>)`.
- **Sync before you roll.** Both syncs must have run before the first request. A grant merged
  but not synced is a 403.

## 4. The route to the bytes (domain broker)

| item | needed |
|---|---|
| a domain broker advertising the URN: the gateway reads `mesh_route:<urn>` from Redis after the Topaz check | yes. Without it the gateway answers 404, which engine-fin reports as 503 `asset_unavailable` |
| the broker's own storage credentials, to mint short-lived read credentials | yes. These are broker settings, not engine-fin settings |
| the producing asset's `datahub/urn` tag (Dagster) | no. If set, it replaces the derived URN, and that URN is then the one sections 1 and 3 must name |
| the IO manager's `source_type`, from the broker's known set | yes, at publication |

## 5. Tags

**None are required.** Nothing reads a DataHub tag, domain, classification or platform on the
asset. `datahub_topaz_sync` fetches tags and does not use them, and the gateway checks none of them.
The contract's `tags.required` is empty for the sample asset.

## 6. The as-of source

There is **no deployment key** for this. What engine-fin cites is whatever the routing ticket carries:
- **As of dag-tools 0.20.0, the broker ships as-of readers for `postgres` and `s3_parquet`, and
  selects none by default** (`userDeployments.dag-tools.broker.asOf.readers: []`, so
  `DAG_TOOLS_AS_OF_READERS` is unset). Until a deployment names a type there, nothing reads an
  as-of when the read is authorized.
- **dag-tools is now 0.20.0, and an unknown key in a dlt asset-group config is refused.** A dlt asset-group config (`DltAssetGroupConfig`) with an unknown key is refused at load rather than ignored, so a config with a stale or misspelt key fails where it used to pass silently. Check a deployment's dlt config keys before moving to this pin.
- **When the ticket carries one, it was advertised when the asset was published.** That is, the
  ticket has a top-level `as_of`, `snapshot_id` or `version`, put there by the IO manager's
  `mesh_extra()`. No shipped IO manager adds one.
- **Otherwise the ticket has no as-of,** with the reason `no_reader_for_source_type`. engine-fin
  then cites the ticket alone, as `(ticket: <id>)`, and the broker counts such tickets on
  `/health`.

A deployment that wants a dated citation today must publish through an IO manager that sets one of
those three keys. Neither a DataHub custom property nor a column is read for it.

## 7. Declared measures over the same asset

A dataset row (see [adding-a-measure-by-declaration.md](adding-a-measure-by-declaration.md))
names its own `inputs.dataset.urn`, `banner` and `contract`, and needs the section 3 grants on
*that* URN. The overlay directory is named in `MEASURE_VERB_OVERLAY_DIRS`. A misspelt path loads
nothing, and raises no error.

## 8. Declare your fiscal calendar

| item | needed |
|---|---|
| a `fin_calendar` file: `calendar_id` and the `periods` list, in `FIN_CALENDAR_OVERLAY_DIRS` | yes. With none declared, every period is refused (`period_outside_calendar`); with a dataset configured the engine does not boot either (next row) |
| a `fin_variance_selection` file per program: `program_id`, `form`, and what the form takes, in `FIN_VARIANCE_SELECTION_OVERLAY_DIRS` | only for a deployment that declares a variance-candidates measure row. A program with no file is refused `selection_not_declared` (422) on that row; the engine holds no default. A bad file stops boot |
| a configured dataset needs a declared calendar | with none declared the engine does not boot (not ready). With several declared, every contract names one in `period.calendar` |

A private policy repo delivered by `policyOverlay` needs a `fin_calendar` directory before it rolls
a chart that carries this. The file shape and every rule are in
[finance-overlays.md](finance-overlays.md), section 8.
