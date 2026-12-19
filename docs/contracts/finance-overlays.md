# Finance overlays: the contract your deployment's rows must meet

Status: describes the code as of 86673740. Synthetic examples only.

For finance analysts and the engineer who maintains your private policy repo: what you can add to
the finance service without changing the product, what each addition must contain, and what makes
the service refuse it. Everything below is invented (`NP-MERIDIAN`, `alice@example.com`, CDRL
`A001` / `DI-NOTIONAL-0001`).

Terms: **BAC** is budget at completion; **BCWS, BCWP, ACWP** are planned value, earned value and
actual cost; **CDRL** is a contract data requirements list item, the deliverable; **the finance
service** computes these figures; **the gateway** is the web front door users and downloads go
through; **the platform team** is us.

## 1. What an overlay is

Our repo ships a small set of seed rows plus clearly labelled samples (`# SAMPLE` on the first line).
Your deployment adds its own rows from a private policy repo that is never committed here. The
platform team arranges for that repo's directories to be present where the finance service can read
them, and sets one variable per kind of row to point at them.

The rules, the same for every kind:

- **Replace, whole.** A row in your overlay replaces a seed row with the same key. Nothing is merged
  field by field; your row must carry its complete definition.
- **Delete with a tombstone.** A file holding the key and `deleted: true` removes that row. A
  tombstone for a key that no earlier layer ships is an error, not a no-op. One exception: the measure
  row of a built-in that answers in money cannot be tombstoned, because it declares the `unit`. Replace
  it with a full row that declares `unit`.
- **Unset means no overlay.** If the variable is not set, only seed rows load. A variable pointing at
  an existing empty directory also means "none". A path that does not exist is read as empty with
  no error, so a misspelt path silently adds nothing. Check the spelling.
- **One variable per kind.** Several directories can be listed, separated by `:` in the service, and
  later ones win.
- **One row per file** (`*.yaml`). Two files declaring the same key is an error.
- **A bad row stops the service starting**, naming the file and the reason, so a catalogue never
  loads half.

| kind | seed directory | overlay variable | key that identifies a row |
|---|---|---|---|
| measure row | `policy/measure_verbs/` (ships none) | `MEASURE_VERB_OVERLAY_DIRS` | `measure_id` |
| method row | `policy/measures/` (three EAC rows) | `MEASURE_OVERLAY_DIRS` | `method_id` |
| export profile | `policy/fin_export_profiles/` (ships none) | `FIN_EXPORT_PROFILE_OVERLAY_DIRS` | `name` |
| declared instance | none (the seed holds one program) | `FIN_INSTANCE_OVERLAY_DIRS` | `class` and `instance_id` (section 7) |
| fiscal calendar | none (the engine holds no calendar) | `FIN_CALENDAR_OVERLAY_DIRS` | `calendar_id` (section 8) |
| variance selection | none (the engine holds no default) | `FIN_VARIANCE_SELECTION_OVERLAY_DIRS` | `program_id` (section 9) |

**Two variables with "measure" in the name.** `MEASURE_VERB_OVERLAY_DIRS` carries measure rows: the
measures people can ask for and see charted (section 2). `MEASURE_OVERLAY_DIRS` carries method rows:
the registry of alternative estimate-at-completion formulas (CPI-based and similar). Today the
running finance service reads the first and does not read the second at all; method rows are checked
only by the platform team's test suite. Do not plan on adding a method row and seeing it take effect.

## 2. Measure rows: adding a measure people can ask for

A measure row declares a number computed per month from a program's earned-value data. After it
loads, a user can ask for it in chat ("What is the to-complete performance index for NP-MERIDIAN?")
and it can be a source for an export profile (section 3). The row declares; it never calculates.

**Check the folder before a roll.** `scripts/check_measure_verbs.py <policy-repo>/measure_verbs` builds every row file in the
folder with the engine's own loader and prints `REFUSED <path>: <message>` for each row the release would refuse at boot
(a module version that does not match, a bad `depth`, a duplicate id), not only the first. Run it from the checkout of the
release you are about to roll to, before the roll; it needs no cluster and no secret. It exits 0 when every row loads, 1 when
any is refused, and 2 for a usage error (a directory that is not there). It checks rows, not data: a rule the engine applies to the
frame it reads, such as a `minus` row's `varies_within_path` under `per_path: once`, refuses when the row is asked,
and the check cannot see it.

Top-level keys. Required unless marked optional. A key not in this table is refused at load (a
`formula`, for example), so nothing you put there can look as if it took effect.

| key | what it holds |
|---|---|
| `measure_id` | The row's key. Must be `fin_` then lower-case letters, digits or `_`. Cannot be a built-in measure's id, except in a source-only row (below). |
| `verb` | The name the question is routed by. Cannot be a built-in verb's name. A row carries `verb` OR `figures` with `aspect`, never both. |
| `figures` | A cell row's figures (with `aspect`, in place of `verb`): one of `cost_to_date`, `schedule_to_date`, `at_completion`, `versions`, `eac_methods`. The row is then one cell of the compare action, which registers once for all cell rows. |
| `aspect` | A cell row's aspect (with `figures`): one of `where`, `who`, `why`, `bridge`, `over_time`, `all`. Two rows may not claim one (`figures`, `aspect`). |
| `name` | The title shown above the figure. |
| `description` | Optional. Plain words telling the router when this measure is the right one, and when it is not (name the neighbours). |
| `synonyms` | Optional. Phrases a user might say for this measure. |
| `anti_synonyms` | Optional. Phrases that mean a different measure, so the router does not pick this one. |
| `inputs` | Which program quantities the measure uses. Holds `params` and `state` only. |
| `computation` | The reviewed module that calculates it, and where the formula comes from. |
| `outputs` | What "undefined" means. It names no result type: every declared measure is a `fin:DeclaredMeasureSeries`. |
| `render` | How the result is drawn: the shape, the one series (and its unit), the value label, and a target line. |
| `policy` | Who may see it, who approved it, and why. |
| `menu` | Optional. Where the card sits on the menu: what it places, the card it draws as, and who it fits. |
| `example_ask` | Optional. A non-empty string: one question a person could ask that this measure answers. It must route to this measure's own verb; the check that it does is a sandbox eval still to come, so none is written yet. |
| `group_label` | Optional. A non-empty string: the heading the measure is listed under. |
| `default_version` | Optional, on a variance-candidates row only (section 9): the one of its contract's versions it reads when none is spoken. |
| `offered` | Optional. `true` (the default) or `false`, unquoted; anything else is refused at load. `false` leaves the measure off the list the model picks from when a question is typed. It stays registered, callable and authorized, so this is not a permission: use `policy` for who may see it. |
| `source` | Optional. Where the measure reads when `FIN_DATASET_URN` is set (section 5a): `asset` (the default) or `seed`, the notional model. A dataset row reads its own asset and is refused if it carries one. |
| `reason` | Required with `source: seed`, refused otherwise. Why the measure stays on the seed under the flag. |
| `ratified_by` | Required with `source: seed`, refused otherwise. Who ratified that. |

**A source-only row for a built-in measure.** A row whose `measure_id` is a built-in's may carry
`measure_id`, `source`, `reason` and `ratified_by`, and nothing else; any other key is refused at
load, so a row can say where a built-in reads but cannot replace it. The platform seeds one, in
`policy/measure_verbs/fin_funding_status.yaml`:

```yaml
measure_id: fin_funding_status
source: seed
reason: contract carries no funding lines yet
ratified_by: owner
```

A deployment whose asset carries funding lines replaces it with an overlay row of the same id
saying `source: asset`.

**A built-in's row may also declare `explanations`** (the architect's Q6 ruling: "The engine never names
a cause and never chooses the selection. It may write a sentence restating its own computed ranking,
filled from the numbers ... The narrative of why stays a person's."). Only a built-in's row carries it; a
declared measure row naming it is refused as an unknown key. Form: `explanations: [{id, template}]`, `id`
matching `^[a-z0-9_]+$`. The platform ships one, on `fin_variance_drivers`:
`{kind} is {total}; {top_label} contributes {top_share}.`

- **Vocabulary, closed, per built-in.** `fin_variance_drivers` offers `{kind}`, `{unit}`, `{total}`,
  `{rank1_label}` to `{rank10_label}` (and `_contribution`, `_share`), and `{top_label}`,
  `{top_contribution}`, `{top_share}` (aliases of `rank1_*`). Each reads a field the answer already
  serves, from the ranked rows in SERVED order; the fill never sorts, filters, maxes or picks. A built-in
  with no vocabulary refuses the key at load, naming the verbs that have one.
- **Load checks** (the row is refused, naming the row and the explanation id): an unknown placeholder, an
  unbalanced or nested brace, a format spec or conversion (`{total:.0f}`, `{x!r}`), an empty template, a
  duplicate id, a list that is not exactly `{id, template}` mappings.
- **Cause tripwire.** The literal text (outside placeholders, case-insensitive, whole words) is refused if
  it holds `because`, `due to`, `caused`, `causes`, `driven by`, `owing to`, `as a result of`, `reason`,
  `attributable to` or `on account of`. A tripwire, not a proof.
- **Served** beside `rows`, absent when the row declares none: `explanations: [{id, text, filled_from}]`,
  with `filled_from` the exact served string of each placeholder, and `explanations_withheld: [{id,
  reason}]` for a sentence whose placeholder has no field (fewer ranked rows than named, no rows, no
  share): never a partly filled sentence. Money reads `-1.2M`, `350K`, `2.5B` (U+2212 for a minus, one
  decimal, half up); a share reads as a whole percent.
- **An overlay row that replaces a measure's row replaces its `explanations` too.** Restate them in the overlay, or the
  measure serves none.

**A second kind of row: a dataset row.** A row whose `inputs` holds `dataset` instead of `state` is
drawn one of two ways. Drawn as `FLOW_DECOMPOSITION`, it reads named columns of one asset and answers once,
with an edge table (below); drawn as `MULTI_SERIES`, it answers with a row per period (the next part).
Design: `docs/plans/fin-variance-decomposition.md`. It uses the same top-level keys, with these
differences under `inputs` and `render`:

- `inputs.params` is `program_id` (`window` is refused: this kind has no period axis), plus
  `version`, or `version_a` and `version_b`, when the row's contract declares a version dimension (below),
  plus, on a flow row, `period` and `basis` (below).
- `inputs.dataset` holds `urn` (a `urn:li:dataset:...` URN, read as the caller; `FIN_DATASET_URN` is
  not consulted), `banner` (required, shown beside every answer), `contract` (required, below),
  `levels` (at least two distinct column names, root first; the root column is selected by
  `program_id`), `value` and optionally `per_path` and `depth`. `value` is a numeric column that is not one of the levels, or exactly
  `{minus: [a, b]}`: two distinct numeric columns, neither a level, whose difference `a - b` is the
  row's amount (computed per row in exact Decimal), or exactly
  `{compare: {column: <amount>, by: <version column>}}`: the amount summed (or taken once, per
  `per_path`) per path in each of two versions, the paths joined on the full path, and the second
  version subtracted from the first. A path in one version only counts as zero in the other, and the
  verdict counts such paths. The served `compare` block also holds `difference_exact` (a less b, an exact
  Decimal string) and `difference_percent_of_b` (that difference over `abs(b's total)`, a string holding a
  FRACTION: 0.25 is 25%, as `percent_complete` is). The `abs` keeps the percent's sign equal to the
  difference's when b's total is negative; it is null, never 0, where b's total is zero, and the verdict
  then says it is undefined. Both are plain decimals, never in exponent form. `by` is the contract's version column and neither it nor `column` is a
  level; the row lists `version_a` and `version_b` (never `version`) in `inputs.params`, and the
  person chooses them as slots. `per_path` is `sum` (the default: every row of
  the asset adds) or `once` (rows are grouped by the full level tuple, the amount is taken once per
  group, and a group whose rows disagree is a 502 `asset_contract_violation` with rule
  `varies_within_path`, naming the column(s) and never a value). Anything else is refused at load.
  The row cap counts rows read, before any reduction. `depth` is optional: an integer from 1 to the
  number of levels below the root (`len(levels) - 1`), never a bool, refused at load otherwise. The
  paths are cut to their first `depth` levels after `per_path` has been applied, so totals are
  unchanged, and the verdict says `over k of n levels`; absent, the flow is drawn at full depth.
  The depth is the row's, not the caller's: `program_id` stays the dataset kind's only parameter.
  A compare row (`value: {compare: …}`) may not declare `depth`, refused at load: its only-in-A and only-in-B counts are taken over the full paths, so a cut table would disagree with its own verdict.
  A person choosing the level of detail when asking is a later step, part of parity with how
  finance teams work, and it needs its own slot, census and refusal (ruled 2026-11-24).
- **A flow row reads one period, or the program through it.** A flow row that lists neither reads every
  period of the program. A row may list `period` and `basis` in `inputs.params`, both or neither
  (a period with no basis would not say whether it is the one period or the program through it; a basis with
  no period has nothing to read through), and the person chooses them as slots. `basis` is `period` (the
  rows of that period alone) or `cumulative` (every period of the row's calendar up to and including it).
  The row's contract must name its period column (`period.column`, a declared string column with
  `nullable: false`), else the row is refused at load. Under `per_path: sum`, a cumulative read adds a column
  across periods, so every value column must declare the period column in its `additive_over` (the axes
  along which summing the column is meaningful); a row over a column that does not is refused at load, with
  the message that a cumulative read would sum a column the contract does not declare additive over its
  periods. `per_path: once` takes a path's amount once, and is exempt. The slot `period` lists the labels of
  the ROW'S calendar, in calendar order; `basis` lists `period` and `cumulative`. The cut is by position in
  that calendar, never by comparing labels as strings (`P10` sorts before `P2` as a string, and not in a 4-4-5
  year). A period that is not in the row's calendar, or a basis that is neither value, is a 422 before the
  asset is read; a row whose period is outside the calendar is a 502 `period_outside_calendar`; a period the
  asset holds no rows for is a 422 naming the period. A comparison reads both versions over the same periods.
  The answer names what it read: the envelope carries `period` and `basis`, and the verdict and the data
  provenance say "period P7 alone" or "period P7, cumulative", so a period total is never read as the whole
  program's. A series row refuses `period` and `basis` at load.
- **A version is a declared dimension.** A contract may carry `version_dimension: {column: <string column>,
  values: [<string>, ...]}`: the versions (baselines, estimates) its rows carry in `column`, in
  declared order. The column must be in `grain` (each version's rows are one grain apart, so the key holds it). The values are strings; quote a number. A row whose version is not in the list is
  a 502 `asset_contract_violation` with rule `version_outside_list`, naming the column and never a
  value; a null version is `null_value`, so the version column is declared `nullable: false` (a
  contract that leaves it nullable refuses every row over it at load). Over such a contract, a row whose value is a column or
  `minus` lists `version` in `inputs.params` (else it would sum every version together, and the row
  is refused at load), and a compare row lists `version_a` and `version_b`. A row over a contract
  with no version lists none of them, and a `MULTI_SERIES` dataset row cannot read a versioned
  contract (a series by version is a later step). The slot values are the declared list; a value
  outside it, or `version_a` equal to `version_b`, is a 422.
- `contract` names the dataset contract the asset is read under: `contracts/<contract>.yaml`
  (`contracts/ev_fixture.yaml` is the worked example; the engine reads that directory, or
  `DATASET_CONTRACT_DIR`). At load, every column the row names must be one the contract declares,
  and declares `nullable: false`; a level must be a string column and a value column a numeric one;
  and the root level must be the contract's `scope`. Anything else is refused naming the file. On
  every read the WHOLE contract is enforced, not only the columns the row names, each as a 502
  `asset_contract_violation` whose message names the column(s) and never a value:
  - a required column, or one the row names, absent is `missing_column`;
  - a column not of its declared type is `wrong_type`;
  - a null in a column declared `nullable: false` is `null_value`;
  - a NaN or infinity in a column declared `numeric` or `float` is `non_finite`;
  - two rows for one value of the contract's `grain` is `duplicate_key`;
  - a `dependencies` entry (`by` determines each of `determines`) broken by one `by` value
    carrying two values of such a column, within one version when the contract declares versions, is
    `not_determined_by`, naming both columns.
- `inputs.other_threshold` is a Decimal string, 0 up to but not including 1: the share below which
  two or more siblings collapse into an "All other" sink. `0` collapses nothing.
- `inputs.state` is refused, and the module's function takes exactly the keyword-only `root`,
  `paths` and `other_threshold`.
- `render.shape` is `FLOW_DECOMPOSITION` or `WATERFALL` (a state row is always `MULTI_SERIES`, and a state
  row drawn as a flow is refused); `render.series` is not required. A `WATERFALL` row takes the same flow
  form, and is refused at load unless `inputs.dataset.value` is `{minus: [a, b]}` or a `compare`, the two
  forms that serve a `walk` (a waterfall is drawn between the walk's start and end).
- Each edge carries `sign`, one of `"positive"`, `"negative"` or `"zero"` (the sign of the child's
  signed net), and `value`, its absolute value. A child that nets to exactly zero IS emitted
  (`value` 0, `sign` `"zero"`, `node_kind` `"item"`) and its subtree is walked, so every level
  reconciles: the signed children, sinks included, sum to the parent. A renderer draws no band for
  a zero edge. Zero children are outside the collapse (not in the share total, never "below", not
  counted toward "two or more"); a sink whose members net to zero is emitted with `sign` `"zero"`.
- One edge carries the root: `source` null, `target` `[root]`, `level` 0, `node_kind` `"item"`, and
  the root's absolute net with its `sign`. It is the only edge with a null `source`, and it sorts
  first. A read with no rows has no edges, never a root at zero.
- Each edge carries `node_kind`, `item` or `other` (the "All other" sink the collapse makes).
  `render.other_label` is served by the engine from the module's `OTHER_LABEL`; a row does not
  declare it (a row that does is refused at load). A consumer marks the sink by `node_kind`, never
  by matching the label.
- The sink edge, and only the sink edge, also carries `members`: one `{target, value, value_exact,
  sign}` per collapsed child, ordered by value descending then target. Their signed values sum to
  the sink's signed value exactly. A member is terminal; an `item` edge has no `members` key.
- A flow row whose value is `{minus: [a, b]}` or `{compare: ...}` also serves the envelope key `walk`:
  `{start: {label, value, value_exact}, end: {label, value, value_exact}}`; a row of a single column
  has no `walk` key. For `minus` the `start` is the program's total of column `b` and the `end` that
  of column `a`, labelled by the two column names unless the row declares `render.walk_labels`. For `compare`
  the `start` is version `b`'s total and the `end` version `a`'s, labelled by the two versions chosen;
  `compare` does not change, and its totals equal `compare.total_b_exact` and `total_a_exact`.
  `value_exact` is the exact total as a plain decimal string, never in exponent form and not
  quantized; `value` is the cent-quantized float. Both are read in the same pass as the paths.
  The invariant: `start` plus the signed sum of the level-1 edges equals `end`, exactly. Under
  `per_path: once` a `minus` row's `(a, b)` PAIR must not vary within a path (rule
  `varies_within_path`, naming both columns), since a constant `a - b` would otherwise leave the two
  totals ambiguous. The card does not carry `walk` until the projector's declared tuple does.
- `render.walk_labels` is optional: `{start: <label>, end: <label>}`, on a `{minus: [a, b]}` row only.
  Both keys are required and no other key is allowed; each value is a non-empty string. When declared,
  the `start` end is labelled with `start` and the `end` end with `end`, in place of the column names
  (use it when a column name is not something a person reads). A row without it keeps the column
  names. It is refused at load on a column row (which serves no walk) and on a `compare` row (whose
  ends are the two versions the caller names, so a fixed label would be wrong for any other pair).
  Nothing else in the envelope changes; `render` still travels whole to the card.
- A level value named "All other" under a parent that gets a sink is a 502 `asset_contract_violation`
  with rule `refused_by_module`; the message names no row value.

**A dataset row drawn as series.** A dataset row whose `render.shape` is `MULTI_SERIES` reads its
asset the same way (as the caller, its own URN, `program_id` only, `window` refused) but answers
with one row per period instead of an edge table. The samples
`policy/overlays/sample/measure_verbs/fin_ev_cumulative.yaml` and `fin_eac_trend.yaml` are the
worked examples. The differences from a flow row:

- `inputs.dataset` holds `urn`, `banner`, `contract` (as for a flow row), `scope` (the column the
  read filters to `program_id`, and the contract's `scope`),
  `period` (the x axis), optionally `status` (the column naming the period the program is reported
  through), `per_period` and `per_program`. `levels`, `value`, `per_path`, `depth` and
  `inputs.other_threshold` are refused.
- `per_period` maps a function keyword to a numeric column, summed exactly over the program's rows
  at each period. It must have at least one entry. `per_program` maps a keyword to a numeric column
  that holds one value across the program's rows. A keyword is a lower-case identifier other than
  `period`, it appears in one map only, and no column is named twice.
- The contract is joined and enforced as for a flow row (`period` and `status` are string columns,
  the `per_period` and `per_program` ones numeric). A `per_program` column, and the `status`
  column, must be declared determined by the scope in the contract's `dependencies` (else the row
  is refused at load), so one that differs between the program's rows is a 502
  `asset_contract_violation` with rule `not_determined_by`. A period or a status outside the
  fiscal calendar is `period_outside_calendar`. A message names the rule and the column, never a
  value.
- The function takes exactly the keyword-only `periods`: a list, in calendar order, of one mapping
  per period holding `period` and each keyword's Decimal. It returns one mapping per period whose
  keys are exactly the series keys, each a Decimal. The module declares `READS[function]` (the
  keywords it reads) and `SERIES[function]` (the keys it returns). The row's keywords must equal
  `READS`, and its `render.series` keys must equal `SERIES`, or the row is refused at load. A
  running sum is the module's: the reader sums only within a period.
- `render.series` is required, and each entry is the SDK's `MeasureSeries` (`key`, `label`,
  optional `unit`, `cumulative`). The series share one unit. `cumulative: true` says the module
  served a running total, so a renderer must not sum it again. A key is refused at load when it is
  a field the engine writes on the same row: `period`, `inputs`, `evidence` or another series'
  `<key>_exact` (on a state row: `period`, `scope_label`, `inputs` or `undefined`). `render.target`
  is the SDK's `MeasureSeriesReference`: a constant `value`, or `series` naming a declared key (a state row's
  target is always a value).
- Each served row carries `period`, each series key (money as a cent float with `<key>_exact`
  beside it when the series has a unit, a ratio when it has none) and `inputs`. The envelope adds
  `series`, `reference` and, when the row names a status column, `status_period` from the data.

The worked example, copied from the sample file. TCPI (to-complete performance index) is the
efficiency the remaining work must achieve to finish on budget.

```yaml
# loads-as: measure_verb
# SAMPLE -- invented in this repo to prove the measure-row contract end to end. A deployment
# replaces it with its own. Overlay layer: policy/overlays/sample/. Proposal:
# docs/proposals/a-measure-is-an-overlay-row-and-a-cdrl-is-an-export-profile.md
measure_id: fin_tcpi
verb: finToCompletePerformanceIndex
name: To-complete performance index (BAC)
description: >-
  The efficiency the remaining work must achieve for the program to finish on its budget at
  completion, reported period by period. Above 1.00 the rest of the work must be done more
  efficiently than budgeted; below 1.00, less. Undefined once the budget is spent. A dimensionless
  ratio, never an amount. NOT how efficiently the work has been done so far - that is
  finPerformanceIndices (CPI and SPI). NOT a forecast of the final cost - that is
  finEacCalculation. OWNS the phrasings: TCPI, to-complete performance index, what efficiency do we
  need to finish on budget.
synonyms:
  - to-complete performance index
  - TCPI
  - efficiency needed to finish on budget
anti_synonyms:
  - cost performance index
  - CPI
  - estimate at completion
inputs:
  params: {program_id: {required: true}, window: {required: false}}
  state: {bac: program.bac, bcwp: cumulative.bcwp, acwp: cumulative.acwp}
computation:
  module: agent_fleet.finance_agent.measure_modules.tcpi
  function: tcpi_bac
  version: "1.0.0"
  derived_from:
    authority: Public EVM methodology (DoD/DAU EVM Gold Card formulation)
    clause: TCPI (BAC)
    citation: name-only
    transcription: TCPI = (BAC - BCWP) / (BAC - ACWP)
outputs:
  undefined: {reason: budget_spent, when: BAC <= cumulative ACWP (the budget is spent; no efficiency completes the work within it)}
render:
  shape: MULTI_SERIES
  value_label: TCPI
  series: [{key: tcpi, label: TCPI}]          # dimensionless: no unit key
  target: {value: 1.0, label: at budgeted efficiency}
policy:
  status: sample
  cells: [PROGRAM_FINANCE]
  granted_by: <accountable approver>
  reason: proves the measure-row contract end to end on synthetic NP-MERIDIAN data
```

**Inputs.** `params` lists what the question supplies: `program_id` is required, `window` (a period
range) is optional; nothing else is accepted. `state` maps each argument of the calculating function
to a program quantity. The quantities are a closed list: `program.bac`; `period.bcws`, `period.bcwp`,
`period.acwp` (that month alone); `cumulative.bcws`, `cumulative.bcwp`, `cumulative.acwp` (summed
from the program's first month, whatever window was asked, skipping months with nothing reported; the
answer names that month as `to_date_from`). Adding a quantity is a
product change. A row cannot carry its own query or formula.

**Computation.**

| computation key | meaning |
|---|---|
| `module`, `function` | The calculating code. It is a small reviewed module shipped with the product, takes exactly the `state` names as keyword arguments, and may import only `decimal`, `typing`, `math`, `fractions`. A module that reads files or the network is refused. Code specific to your organisation is not covered yet (section 6). |
| `version` | Must equal the version the module declares. It is printed beside every figure ("TCPI (BAC) v1.0.0") on screen and in exports. |
| `derived_from.authority` | The standard the formula is taken from. |
| `derived_from.clause` | The clause or formula name in that standard. |
| `derived_from.citation` | Optional, default `unstated`. Write `name-only` where you can name the formula but have no numbered clause. Do not invent a clause number: a precise-looking number nobody checked is worse than an honest "name-only". |
| `derived_from.transcription` | The formula as the standard writes it. The platform team's tests run it against the module, so the two cannot disagree silently. |

**Outputs.** A row names no result type, and a deployment adds no ontology: every declared measure is a
`fin:DeclaredMeasureSeries`, told apart by its measure id (carried on the wire as the envelope's `measure`
and `method.measure_id`) and routed by its verb, description and synonyms. A row that carries
`outputs.output_uri` is refused at load. `undefined` is optional; if the function can return nothing for a month, it must give a
`reason`, which is shown instead of a number.

**Render.** `shape` is the name of the archetype the board draws; this engine computes only
`MULTI_SERIES` (one declared series per period). `series` holds exactly one series (`key`, `label`,
optional `unit`; leave `unit` out for a ratio). `value_label` names what the values mean. `target` is
an optional line with a meaning (1.0 here). The engine serves this block with the result, and the
board draws the declared shape even though the shared class is on no menu. A row with no `render`
is refused at load; a result that is served with none is shown to the viewer as its raw fields.
`outputs.archetype`, `outputs.series` and `outputs.reference` were the old layout and are refused,
with a message naming `render.shape`, `render.series` and `render.target`.

**Menu.** Optional. A row with a `menu:` block declares its own menu placement, which the BFF serves
and the board reads; no menu entry is written anywhere else. It holds exactly four keys:

| key | what it holds |
|---|---|
| `subject` | `fin:DeclaredMeasureSeries`, the class the row produces. Any other value is refused. |
| `archetype` | The mesh class of `render.shape`: `mesh:FlowDecomposition` for `FLOW_DECOMPOSITION`, `mesh:MultiSeries` for `MULTI_SERIES`, `mesh:Waterfall` for `WATERFALL`. Any other value is refused. |
| `persona_fit` | A non-empty list of personas the card suits. It ranks; it grants nothing. |
| `domain_fit` | A non-empty list of domains the card suits, each one of `policy.cells` (a domain outside them is refused: its callers cannot open the measure). |

The sample rows `fin_flow_acwp` and `fin_flow_eac_variance` declare one, for `PROGRAM_FINANCE_ANALYST` in `PROGRAM_FINANCE`.

**Policy.** `status` is `sample`, `proposed` or `ratified`. `cells` is a non-empty list of access
DOMAINS (the entitlement matrix is persona by domain; the sample uses `PROGRAM_FINANCE`), and it is
enforced: it is what the verb registers under, and the engine refuses, 403 `measure_not_in_cell`, a
caller who holds none of them (503 when the directory cannot be asked). That holds on every path:
`/measure/{fn}`, a package with a panel of this measure, a CDRL whose profile sources it, and the file
that CDRL build wrote. A program member with no grant in these cells loses this measure, and any CDRL
sourcing it, and keeps the built-ins. A misspelt cell denies everyone. `granted_by` is the
person who approved it and `reason` is why. Replace the examples' `<accountable approver>` with a
real name before you send a row. The rows shipped in the sample overlay say `granted_by: seed`,
because the repo grants them; a deployment's row names its own approver, as the examples here do.
There is no visibility key: a measure is only ever shown for a program the user has been granted,
and nothing in a row can widen that.

A second example, a cost amount, shows what changes when the measure is money. This row is in
the sample overlay too. It is shown for its shape, and this doc's own
test loads it through the real loader. VAC (variance at completion) is the budget less the
estimate at completion, with the estimate worked out by the CPI method.

```yaml
# loads-as: measure_verb
# SAMPLE -- invented in this repo to show the shape of a measure that is an amount. Also shipped
# in the sample overlay (policy/overlays/sample/); a deployment replaces it with its own.
measure_id: fin_vac_cpi
verb: finVarianceAtCompletion
name: Variance at completion (CPI method)
description: >-
  The budget at completion less the estimate at completion, with the estimate worked out as BAC
  divided by the cost performance index, reported period by period. An amount of money. Negative
  means the program is forecast to overrun its budget; positive, to underrun it. Undefined while
  no work has been performed, because the cost performance index has no value then. NOT the cost
  variance to date - that is finVarianceAnalysis. NOT the forecast final cost itself - that is
  finEacCalculation. NOT the efficiency needed to finish on budget - that is TCPI. OWNS the
  phrasings: variance at completion, VAC, how far over or under budget will we finish.
synonyms:
  - variance at completion
  - VAC
  - forecast overrun at completion
anti_synonyms:
  - cost variance
  - estimate at completion
  - to-complete performance index
inputs:
  params: {program_id: {required: true}, window: {required: false}}
  state: {bac: program.bac, bcwp: cumulative.bcwp, acwp: cumulative.acwp}
computation:
  module: agent_fleet.finance_agent.measure_modules.vac
  function: vac_cpi
  version: "1.0.0"
  derived_from:
    authority: Public EVM methodology (DoD/DAU EVM Gold Card formulation)
    clause: VAC, with EAC = BAC / CPI
    citation: name-only
    transcription: VAC = BAC - BAC * ACWP / BCWP
outputs:
  undefined: {reason: no_work_performed, when: cumulative BCWP <= 0 (no work performed, so the cost performance index has no value)}
render:
  shape: MULTI_SERIES
  value_label: VAC
  series: [{key: vac, label: VAC, unit: USD}]          # an amount: a unit
  target: {value: 0, label: on budget}
policy:
  status: sample
  cells: [PROGRAM_FINANCE]
  granted_by: <accountable approver>
  reason: shows the measure-row contract for an amount on synthetic NP-MERIDIAN data
```

**A sample for every form.** `policy/overlays/sample/measure_verbs/` ships one row per form, so each form
has a question that answers. The question is the row's own `# ASK:` line:

| form | sample row | question |
| --- | --- | --- |
| a total by dimension | `fin_flow_acwp` | its own phrases |
| one amount less another | `fin_flow_cost_variance`, `fin_flow_eac_variance` | their own phrases |
| for a period, or through it | `fin_flow_acwp_for_period` | Show the actual cost flow for a period on NP-MERIDIAN: FY26-06, cumulative |
| for one declared version | `fin_flow_version_amount` | Show the version amount flow for NP-BOREAL, version EAC-GOV |
| the difference between two versions | `fin_flow_version_difference` | Show the version difference flow for NP-BOREAL, EAC-GOV against PMB |
| drawn as a waterfall | `fin_waterfall_cost_variance` | Show the cost variance waterfall for NP-MERIDIAN |

The two version rows read `ev_versions`, a notional program (`NP-BOREAL`) with three declared versions:
`contracts/ev_versions.yaml` is its contract and `tests/fixtures/ev_versions/ev_versions.csv` its 162 rows. They
answer where that dataset is materialized and the caller holds the reader grant on it. A caller without the grant
gets 403 `access_denied`; where the dataset cannot be read at all, the answer is the engine's unavailable one.
Grant a dataset only once it is in the directory: the grant sync refuses the whole file while one row names a
dataset that is not there. The waterfall row answers wherever its siblings do; its card is on a menu only where the
frontend offers `mesh:Waterfall`.

What differs from TCPI:

- `unit` is present (`USD`), because this is an amount; TCPI is a ratio and leaves it out.
- The reference line is 0, "on budget", not 1.0.
- The `undefined` reason is `no_work_performed`, where TCPI's is `budget_spent`.
- One row, one unit: an index and an amount are two rows, not two series on one row. A row whose
  series mix units, or that lists more than one series, is refused at load (see the refusal list below).

**What is refused at load.** The file is named in each message.

- You gave a `measure_id` that does not start `fin_`, or that is a built-in measure's id, or a
  `verb` that is a built-in's name.
- You left out a required key (including `derived_from.authority`, `clause`, `transcription`).
- You added a top-level key the table does not list (a `formula`, an `expression`, a note field).
- You put anything but `params` and `state` under `inputs` (a formula, an expression, a query).
- You asked for a quantity outside the closed list, or a parameter other than `program_id`/`window`.
- You pointed at a module that imports outside the allowed four, declares no `VERSION`, or declares
  one that differs from the row's `version`; or at a function whose keyword arguments are not
  exactly your `state` names.
- You set `render.shape` to anything but a shape this engine computes (`MULTI_SERIES`), used the old `outputs.archetype`, `outputs.series` or `outputs.reference`, wrote an `outputs.output_uri` (no row names a class), listed
  more than one series, or gave an `undefined` with no `reason`.
- You set a `status` outside the three, left `cells` empty, or added a `visibility` key.
- You wrote a tombstone for a key no earlier layer ships, or two files with the same `measure_id`.

## 3. Export profiles: producing a CDRL deliverable

A profile declares one deliverable per program: which measures fill it, where each figure goes, and
(for Word and Excel) the template it fills. Every number in the file is a figure a measure returned;
an undefined month is written as `undefined: <reason>`. A profile cannot calculate: a `formula`,
`compute` or `expression` key is refused like any other unknown key. The file is named
`fin-cdrl-<name>-<program_id>.<format>`.

Top-level keys. The first four are the shared header.

| key | what it holds |
|---|---|
| `name` | The row's key, and part of the file name. |
| `format` | `xlsx`, `docx`, `csv` or `json` (table below). |
| `scope` | Always `program`: one file per program. |
| `label` | The title shown in the download list. |
| `audience` | Optional. Free text. |
| `cdrl` | `item` (required), and optional `title`, `data_item`, `frequency`. These are the facts a title-block cell can show. |
| `template` | `file` (a file beside this row, no path) and `sha256`. xlsx and docx only. |
| `sheet` | The template sheet to fill. xlsx only. |
| `cells` | Title block: coordinate to fact. Facts: `program.name`, `program.id`, `as_of` (the DATA's as-of, from the source's own receipt; `as-of unavailable` with the reason when the source has none), `generated_on` (the server's clock; a request carrying `as_of` is refused with a 422); a seed-sourced export reads `sample data (notional seed): no as-of` for the as-of, `cdrl.item`, `cdrl.title`, `cdrl.data_item`, `cdrl.frequency`. Not for csv. |
| `sources` | List of `{fn: <measure>}`, built-in measures (for example `fin_performance_indices`) or your own `measure_id`s. |
| `table` | `key` (the field rows are joined on, usually `period`), `columns`, and `start` or `at` (below). |
| `methods_sheet` | Optional name for the methods sheet. Default `Methods`. xlsx only. |
| `manifest_sheet` | Optional name for the hidden record sheet. Default `_manifest`. xlsx only. |
| `provenance_sheets` | Optional true or false, default true. xlsx only. |

Each column is `{from: <source>.<field>}`, or `{from: period}` for the key. A column may take only
a field its source returns: for your own measure that is `period` plus its series `key`; for a built-in,
a fixed list (`fin_performance_indices` returns, among others, `cum_bcws`, `cum_bcwp`, `cum_acwp`,
`cum_cpi`, `cum_spi`).

| format | template? | how cells are addressed | how the table is written | provenance sheets |
|---|---|---|---|---|
| `xlsx` | required, plus `sheet` | `B2`; `table.start` is a cell such as `A8`; column `format` is an Excel number format | rows down from `start`, one column per `from` | optional (default on) |
| `docx` | required | `T1!B2` (first body table, cell B2); `table.start` is `T1!A2`; rows are added if the table is short | same, column `format` from the text list below | not allowed |
| `csv` | none | no title block (`cells` refused); every column needs `as`, the header text | a header row then one row per period | not allowed |
| `json` | none | `cells` keys are object paths such as `/header/as_of`; `table.at` is the path of the row array; every column needs `as`; no `format` | an object in declaration order; an absent value is an omitted key, never `null` | not allowed |

Text formats for docx and csv (numbers are written as text): `#,##0` `#,##0.00` `0` `0.0` `0.00`
`0.000` `0.0%`. Paths use object keys only: no array indexes, no `~`, no empty segment, and no two
paths may be equal or nested.

**The template's sha pin.** `template.sha256` fixes the exact bytes the profile was reviewed
against. If anyone edits the template, the profile is refused until the pin is updated and
re-approved. Compute it on the final file, after every layout edit:

    certutil -hashfile cdrl_a001_ev_summary.xlsx SHA256        (Windows)
    sha256sum cdrl_a001_ev_summary.xlsx                        (Linux, macOS)

**`provenance_sheets`.** With true (the default) an xlsx gets a `Methods` sheet (each source's
measure id, name, version and code fingerprint) and a hidden `_manifest` sheet holding the record
of what produced the file. Set it to `false` when the customer's form accepts no extra sheets: the
file then has exactly the template's sheets. The provenance still travels outside the file, in the
JSON `envelope` the service returns and in the `X-Cells-Sha256` response header the gateway sets.
A false row that also names `methods_sheet` or `manifest_sheet` is refused.

**The cells hash.** `cells_sha256` is a SHA-256 over every cell the service wrote (container,
coordinate, value, in a fixed order): the title block, the table and, when provenance sheets are on,
the Methods sheet; not the hidden manifest, not formatting. The same CDRL from the same data gives
the same hash, and a reader can recompute it from the delivered file's cells. The file's own bytes
are not claimed reproducible: an Excel or Word file records when it was written.

The xlsx sample (its template, `cdrl_a001_ev_summary.xlsx`, sits beside it):

```yaml
# loads-as: export_profile
# SAMPLE -- a notional CDRL. A001 / DI-NOTIONAL-0001 name no real contract or data item.
name: cdrl_a001_ev_summary
format: xlsx
scope: program                       # one file per program
label: CDRL A001 - Notional EV summary (synthetic)
audience: program_office
cdrl: {item: A001, title: Notional Earned Value Summary, data_item: DI-NOTIONAL-0001, frequency: monthly}
template: {file: cdrl_a001_ev_summary.xlsx, sha256: eb3708c4d72b03b3089cd412adb634ff95fbfa0f22f475f1018f176819d7e78c}
sheet: EV Summary
cells: {B2: program.name, B3: program.id, B4: as_of, B5: generated_on, B6: cdrl.item}
sources:
  - fn: fin_performance_indices
  - fn: fin_tcpi
table:
  start: A8                          # row 7 is the template's own header row
  key: period
  columns:
    - {from: period}
    - {from: fin_performance_indices.cum_bcws, format: "#,##0"}
    - {from: fin_performance_indices.cum_bcwp, format: "#,##0"}
    - {from: fin_performance_indices.cum_acwp, format: "#,##0"}
    - {from: fin_performance_indices.cum_cpi, format: "0.000"}
    - {from: fin_performance_indices.cum_spi, format: "0.000"}
    - {from: fin_tcpi.tcpi, format: "0.000"}
methods_sheet: Methods               # every source's method name, version, module sha256
manifest_sheet: _manifest            # hidden; the ADR-0053 section 4 envelope as JSON
provenance_sheets: true            # false = deliver exactly the template sheets (no Methods/_manifest)
```

The json sample, which needs no template:

```yaml
# loads-as: export_profile
# SAMPLE -- a notional CDRL as JSON. A001 / DI-NOTIONAL-0001 name no real contract or data item.
# Same sources and fields as cdrl_a001_ev_summary.yaml; NO template: a profile alone is a deliverable.
name: cdrl_a001_ev_summary_json
format: json
scope: program                       # one file per program
label: CDRL A001 - Notional EV summary, JSON (synthetic)
audience: program_office
cdrl: {item: A001, title: Notional Earned Value Summary, data_item: DI-NOTIONAL-0001, frequency: monthly}
cells:                               # /a/b pointers, object keys only; written in this order
  /header/program_name: program.name
  /header/program_id: program.id
  /header/as_of: as_of
  /header/cdrl_item: cdrl.item
sources:
  - fn: fin_performance_indices
  - fn: fin_tcpi
table:
  at: /summary/periods               # the row array: one object per period
  key: period
  columns:
    - {from: period, as: period}
    - {from: fin_performance_indices.cum_bcws, as: cum_bcws}
    - {from: fin_performance_indices.cum_bcwp, as: cum_bcwp}
    - {from: fin_performance_indices.cum_acwp, as: cum_acwp}
    - {from: fin_performance_indices.cum_cpi, as: cum_cpi}
    - {from: fin_performance_indices.cum_spi, as: cum_spi}
    - {from: fin_tcpi.tcpi, as: tcpi}
```

**What is refused at load.**

- You used a key not in the tables above, including `formula`, `compute` or `expression`.
- You named a `format` other than the four, or a `scope` other than `program`.
- You gave a key the format does not have (a template on csv or json, `sheet` or provenance keys
  outside xlsx, `cells` on csv, `table.start` on csv or json, `table.at` on xlsx or docx), or left out
  one it needs.
- Your template file is missing, is a path rather than a file beside the row, or its bytes do not
  match `template.sha256` (which must be 64 lowercase hex digits).
- You named a `sheet` the template lacks, a docx coordinate outside the template's tables, or a
  `methods_sheet` or `manifest_sheet` that collides with a template sheet or with each other.
- You gave `provenance_sheets` as anything but a YAML true or false.
- A `cells` key is not a valid coordinate for the format, its fact is not in the list above, or it
  uses a `cdrl.*` fact the `cdrl` block does not give.
- A source is neither a built-in measure nor a loaded measure row, or a column names a source not in
  `sources`, or a field that source does not return, or `table.key` is not a field of every source.
- A docx or csv column `format` is outside the text list, a json column has a `format`, a csv or json
  column lacks `as` (or repeats one), or an xlsx or docx column has `as`.
- A docx table's columns run off the template's table.

## 4. What a work overlay looks like

A synthetic private policy repo:

```
finance-policy/
  measure_verbs/
    fin_tcpi.yaml                       one measure row per file
  fin_export_profiles/
    cdrl_a001_ev_summary.yaml           the profile
    cdrl_a001_ev_summary.xlsx           its template, beside it
  contracts/                            only if `policyOverlay.deliversContracts`: the dataset contracts
  fin_calendar/                         only if `deliversContracts`: the calendars those contracts name
```

There is no `measures/` directory: method rows are not read by the running service (section 1).

The deployment sets, under the finance service's environment in the chart values (placeholder path;
the platform team fills in the real one):

```yaml
agentFleet:
  env:
    MEASURE_VERB_OVERLAY_DIRS: "/path/to/finance-policy/measure_verbs"
    FIN_EXPORT_PROFILE_OVERLAY_DIRS: "/path/to/finance-policy/fin_export_profiles"
```

**How a deployment delivers the directories to the pods.** The chart can fetch them from your
private policy repo itself, so nothing is baked into an image. In the chart values:

```yaml
policyOverlay:
  enabled: true
  ref: "<a full 40-character commit sha, or a tag>"
  path: ""            # the repo subdirectory holding the directories above; "" is the repo root
```

- The repository, its credential and its CA are the ones already given under
  `topazSeed.policySource.git` (`repoUrl`, `authSecretName`, `caSecretName`). There is one repo and
  one credential. `repoUrl` must be set.
- An init container clones the repo at `ref` and copies only the directories each service is
  named for: `measure_verbs` and `fin_export_profiles` to the finance service, `canvases` to
  cortex-bff. The repo's other directories, users and grants among them, never reach those pods.
- The chart sets `MEASURE_VERB_OVERLAY_DIRS`, `FIN_EXPORT_PROFILE_OVERLAY_DIRS` and
  `CANVAS_OVERLAY_DIRS` to the in-pod paths (`/policy-overlay/<dir>`). Do not set them by hand when
  this is on; the chart's value wins. `fin_export_profiles` and `canvases` may be absent from the
  repo; `measure_verbs` may not.
- `ref` is a sha or a tag, never a branch: a branch name is refused when the pod starts. To change a
  row, commit it, tag or note the new sha, and change `ref`. The new `ref` rolls the pods; a row
  edited in place under the same `ref` is not picked up.
- Prefer a sha. A tag is only as fixed as your git host keeps it: if a tag moves, a pod that restarts
  gets the new rows while its neighbours keep the old ones. Some git servers refuse a fetch by bare
  sha (the error names an unadvertised object); on those, use a tag and protect it.
- A clone that fails (bad credential, unknown ref, a required directory missing) stops the new pod
  from starting. A rollout then holds on the old pod, which keeps serving the previous rows.
- **Every pod start clones, not only a rollout.** While the git host is down, a pod that restarts or
  moves to another node stays down until the host returns. This covers cortex-bff, which serves
  everything, even though its `canvases` directory is optional. If you ship no boards, set
  `policyOverlay.components.cortex-bff: null` so cortex-bff does not clone at all.
- Where `networkPolicy.enabled` is on, the git host must be listed in `networkPolicy.extraEgress`.
  The finance service has a default-deny egress, and without the entry the init container times
  out with no message about policy.
- **Dataset contracts are an opt-in: `policyOverlay.deliversContracts` (default false).** Set it true
  only when the repo at `ref` carries `contracts/` and the calendars those contracts name in
  `fin_calendar/`. With it false, nothing about contracts renders: no pod gets `DATASET_CONTRACT_DIR`
  and every pod reads the image's contracts, as before. With it true, the finance service and cortex-bff
  get `contracts/` (and cortex-bff `fin_calendar/`) as REQUIRED directories, so the init step exits 1 if
  the repo lacks one, and `DATASET_CONTRACT_DIR` names the copy. A delivered `contracts/` REPLACES the
  image's for that pod; it does not sit beside them, so it must hold every contract the pod reads
  (Lane 1, 2026-12-02: replace, no fallback). The only fallback to the image's contracts is
  `DATASET_CONTRACT_DIR` unset. Set and naming a missing directory, or one with no `*.yaml`, refuses:
  the reader raises, naming the variable and the path.
- **A delivered contract's calendar must also be delivered.** A contract names its calendar
  (`period.calendar`); ship that calendar in `fin_calendar/`, which cortex-bff receives too when
  `deliversContracts` is true (`FIN_CALENDAR_OVERLAY_DIRS`). The calendar is not carried by the contract, and a pod without it
  refuses the contract at load.
- It is off by default.

**Before you send it.**

1. Validate each kind locally, from a checkout of the platform repo. These commands load the sample
   overlay; point them at `finance-policy` instead. Each prints the loaded names, or ends with a
   line containing `MeasureVerbError` or `ExportProfileError` naming the file and the reason.

   Measure rows:

       uv run --no-sync python -c "import sys; from pathlib import Path; from agent_fleet.finance_agent import measure_verbs as m; print([r.measure_id for r in m.load_measure_verbs(overlay_dirs=[Path(sys.argv[1])])])" policy/overlays/sample/measure_verbs

   Export profiles (measure rows are loaded first, because a profile may use them):

       uv run --no-sync python -c "import sys; from pathlib import Path; from agent_fleet.finance_agent import measure_verbs as m, export_profiles as e; d = Path(sys.argv[1]); v = {r.measure_id: r for r in m.load_measure_verbs(overlay_dirs=[d / 'measure_verbs'])}; print([p.name for p in e.load_export_profiles(overlay_dirs=[d / 'fin_export_profiles'], declared=v)])" policy/overlays/sample

   (Lines such as `api docs: DISABLED` printed before the result are normal.)
2. Recompute the template's sha256 after the last edit to the template and paste it into the profile.
3. Fill in `granted_by` and `reason` on every measure row with the real approver and the real reason.
   Do not leave `<accountable approver>`.

## 5. What we need from you

1. **For a measure:** the formula exactly as your standard states it, and the document and clause
   number. If you have no clause number, say so and we write `name-only`.
2. **For a deliverable:**
   - the data item's layout (the Excel or Word template);
   - a map from each column to the measure (and field) that supplies it;
   - which cells hold the title-block facts, and which table row the data starts on.
3. **An approver** for each measure and each profile: the person whose name goes in `granted_by`.
4. **Which format the customer's data item requires:** xlsx, docx, csv or json.

## 5a. Computing a declared measure over a catalogued asset

By default a declared measure computes over the engine's built-in notional model. Setting
`FIN_DATASET_URN` makes it compute over rows read, as the caller, from one catalogued asset.
Design: `docs/plans/fin-inputs-resolver.md`. Nothing here has run on a cluster.

**Environment** (on `engineFinance.env`):

| variable | meaning |
| --- | --- |
| `FIN_DATASET_URN` | the asset, `urn:li:dataset:...`. Unset: the notional model answers, as before. |
| `FIN_DATASET_BANNER` | required with the URN. It is shown beside every answer, so a synthetic asset cannot read as real. |
| `FIN_DATASET_CONTRACT` | required with the URN: the id of the contract, in the contract directory, the read is held to. |
| `CENTRAL_GATEWAY_URL` | required with the URN: the gateway that issues the read ticket. |
| `FIN_ASSET_MAX_ROWS` | optional, default 100000. |
| `FIN_DRILL_MAX_ROWS` | optional, default 10000 (the read cap when that is lower); a positive integer no larger than `FIN_ASSET_MAX_ROWS`. Binds the drill download only. |

With the URN set, the engine refuses to start if the banner or gateway is missing, the URN is not
of the `urn:li:dataset:` form, the mesh client cannot be imported, the contract is unset or cannot
be loaded, or it does not declare engine-fin's roles (the nine columns below, each required and of
its type and declared `nullable: false`, the scope, the grain and the dependencies).

**Columns.** File-backed assets only. These are the roles the named contract must declare, as
required columns of these types, each declared `nullable: false`. It must be scoped by
`program_id`, hold one row per (`work_package`, `period`) at most (a contract with `roles` may declare extra keys finer
than that, each `additive_over`-declared on planned, earned and actual, which the built-ins sum over: see the
deployment checklist), and declare `program_name` and
`program_bac` determined by `program_id` and `control_account` determined by `work_package`. The
read selects every column the contract declares that the asset carries. It refuses with the shared
reader's ids: a broken key or dependency as `duplicate_key` and `not_determined_by`, and a null or
a NaN or infinity as `null_value` and `non_finite`:

| column | type | rule |
| --- | --- | --- |
| `program_id`, `program_name` | string | one name per program |
| `program_bac` | number | one value per program, repeated on every row |
| `control_account`, `work_package` | string | one account per work package |
| `period` | string | a fiscal period the engine knows; one row per work package and period |
| `bcws`, `bcwp`, `acwp` | number | the period's amounts, not cumulative |

**Outcomes.** A failed read never falls back to the notional figures.

| outcome | status |
| --- | --- |
| the caller holds no grant on the asset | 403 `access_denied` |
| the gateway or the asset cannot be reached | 503 `asset_unavailable` |
| a column, null, duplicate or period rule is broken | 502 `asset_contract_violation`, naming the rule |
| more rows than `FIN_ASSET_MAX_ROWS` | 422 `asset_too_large` |
| no rows for the program or window | 422 `not_in_model` |
| no user identity on the request | 401 |

Answers carry `data_source: {kind: "asset", urn}` and the banner in place of the notional text.
A CDRL sourcing a declared measure reads it the same way, as the caller who asks for the CDRL. A
caller without the grant gets 403 `access_denied` before anything is written. Each source in the
envelope carries its `data_provenance` and `data_source`. Fetching the file checks the fetcher's
grant too. A package export runs the same way, as the caller, with the grant on each asset checked
before anything is measured, and its manifest and page name the asset. `recipient_readers` governs
who may fetch the package, not who reads the asset, so fetching one asks no asset grant. A package's
page recomputes every panel with its embedded `measures.py`, so a package naming a declared or
dataset-kind measure (section 2) is a 503 from the builder, naming the panel, with nothing written.
A CDRL sourcing one reads it.

**A row can keep a measure on the seed.** The flag moves every measure to the asset except one whose
row says `source: seed` (section 2). That measure answers from the notional model as it did before,
with the notional text and `data_source: {kind: "seed", reason, ratified_by}`, and no grant is asked
for it. Funding is seeded this way, because the contract above carries no funding lines. An export
mixing the two reads the asset for its program and the seed only for what the asset does not carry.
A package page names each seed-sourced panel, with its reason, beside the asset.

## 6. Not covered yet

- **Where organisation-specific measure code lives.** A measure's calculating module ships inside
  the product today. A private module needs a packaging decision that has not been made.
- **Narrative sections and multiple tabs.** A profile covers one table plus a title block.
- **Answer exports** (plan and review exports under `policy/exports/`). They are a separate kind of
  row, with their own variable, and are not documented here.
- **Boards.** A measure can also be a panel on a board; boards are a separate overlay kind.

## 7. Declared instances: a name the question can use

The finance service resolves a spoken name to an instance, and only knows the invented seed
(`NP-MERIDIAN` and its accounts). A deployment adds a name the seed lacks as a row, and the service
needs no code change to answer it. A declared instance is a NAME ONLY: it is listed and resolved, it
is never added to the seed's figures, and no measure computes over it.

The variable is `FIN_INSTANCE_OVERLAY_DIRS` (unset means none). A file holds one top key,
`instances`, a list of rows. Unlike the other kinds, a file may hold several rows and there is no
tombstone: delete the row.

```yaml
# loads-as: instance
instances:
  - class: Program
    instance_id: NP-EXAMPLE-ONE
    label: "Example program one"
    granted_by: seed
    ratified_by: owner
    reason: >-
      Invented example showing the row shape. Not a real program.
```

| key | what it holds |
|---|---|
| `class` | The local name of a class the service resolves, for example `Program`. |
| `instance_id` | The id a question can name. |
| `label` | The name shown in a menu. |
| `granted_by` | Who declared the row (`seed` for a platform-shipped one). |
| `ratified_by` | The seat that ratified it. |
| `reason` | One or two sentences saying why the row exists. |

Every key is required, none may be empty, and a key not in this table is refused. The service refuses
to start, naming the file, when: a key is missing, unknown or empty; `class` is not one the service
resolves; the same `class` and `instance_id` appear twice; or an `instance_id` or `label` equals,
ignoring case, the id or label of a seed entity or of another declared row. The last rule is because
the resolver scores an exact match 1.0 across every class and the router abstains on a tie.

A declared `Program` is visible only to the callers its `program_id` lists in
`policy/program_members.yaml` (`grant_to`). A program with no row there is listed to no one.
A declared row of any other class (a `ControlAccount`, say) may name the program it belongs to with
the optional key `program` (a non-empty string; a `Program` row may not carry one, a program is its own
program). It is then listed and resolved to the callers who may view that program, and to no one else.
Without `program` there is no program to check: it is listed and resolved to no one, not even a caller
who may view every program.

### 7a. When resolve or a listing comes back empty

The engine's empty answer looks the same for every cause, so each empty answer writes one line
saying why, at INFO for the normal case and WARNING for a fault (the architect, 2026-11-25). `/resolve_instance` writes `fin.resolve_empty` when `candidates` is empty. `/enumerate_instances`
writes `fin.enumerate_empty` when the outcome is `unsupported`, or `members` with none. A non-empty answer,
`too_many` write nothing. A directory outage writes the line too (`directory_unreachable`), then answers its 503 as before.

The engine makes these reason lines visible at INFO on stdout itself, and only when the deployment's logging would otherwise drop them; set `FIN_REASON_LOG_AUTOCONFIG=0` to turn that off.

```
fin.resolve_empty reason=<code> class=<name|-> matched=<n> withheld=<code:n,...|-> bearer=<none|user|svc> verified=<true|false|-> body_caller=<empty|matches_bearer|differs_from_bearer|no_bearer> dataset_urn_set=<true|false> declared_instances=<n>
fin.enumerate_empty reason=<code> class=<name> members=<n> withheld=... bearer=... verified=... body_caller=... dataset_urn_set=... declared_instances=<n>
```

| reason | level | when |
|---|---|---|
| `empty_identifier` | INFO | resolve: the identifier is empty |
| `bare_number_unscoped` | INFO | resolve: the identifier is all digits and no class was given |
| `class_not_held` | INFO | a class was given that the engine does not resolve (a listing answers `unsupported`) |
| `class_has_no_members` | INFO | a held class has no members |
| `no_match` | INFO | resolve: nothing scored at or above the floor |
| `no_identity` | WARNING | every match was withheld: the body `user_email` is empty |
| `service_caller` | WARNING | every match was withheld: the caller is `svc:...` |
| `directory_unconfigured` | WARNING | every match was withheld: `TOPAZ_DIRECTORY_URL` is unset |
| `not_a_member` | INFO | every match was withheld: the directory says the caller may not view the program |
| `program_undecidable` | INFO | every match was withheld: its program cannot be decided |
| `withheld_mixed` | WARNING if any withheld code is a fault, else INFO | withheld for more than one reason; `withheld` says which |
| `directory_unreachable` | WARNING | the directory could not be asked; the caller gets a 503, and the line is written |

The fields: `class` is the class's local name (`-` when none was given), with any character outside letters, digits, `_`, `.` and `-` written as `?`, since the URI is the caller's text. `matched` (resolve) and `members`
(listing) count before the visibility filter. `withheld` is the per-reason tally of members withheld, sorted
by code. `bearer`, `verified` and `body_caller` report the verified bearer next to the body `user_email`
the routes act on, so a verified person whose body arrives empty shows as `no_identity` with `bearer=user`
and `body_caller=empty`. `dataset_urn_set` is whether `FIN_DATASET_URN` is set, and `declared_instances` is
the count of declared instances of that class (all classes when none was given). The line never carries the
identifier, an email or authz id, a program or instance id, or the dataset URN.

**Who the caller is.** `/resolve_instance` and `/enumerate_instances` decide for the verified bearer's person
(the architect, 2026-11-25: "the person is the verified token's subject"). A body `user_email` alone names nobody.
The rule runs before any membership lookup:

| inbound | result |
|---|---|
| no bearer | the caller is empty; the body is never used; everything is withheld as `no_identity` (WARNING) |
| a bearer that is present but not verified | 401 `session_expired` (an expired token) or `bearer_not_verified` |
| a verified `svc:` bearer | the service id, so the answer is empty with `service_caller`; the body is never used |
| a verified person, body empty or the same person (compared after trim and case-fold) | the token's subject |
| a verified person, body names someone else | 403 `caller_mismatch` |

A 401 or 403 writes one WARNING line, `fin.listing_refused route=<resolve|enumerate> reason=<code>`, with no email,
authz id or token text. The detail is `{"error": <code>, "message": ...}`. A directory outage is still a 503, decided
after the caller. `/measure` and `/package_export` are unchanged: a service bearer still acts for the body's person.

Resolve reads the seed and the declared instances, never the `FIN_DATASET_URN` asset, so
`dataset_urn_set=true` with `declared_instances=0` means the deployment's own programs cannot resolve until
they are declared.

## 8. The fiscal calendar: declared by the deployment

The finance service holds no fiscal calendar. A deployment declares its periods (their labels, their
order, their start and end dates, and the fiscal year, quarter and half each belongs to) and the
service reads that declaration. The variable is `FIN_CALENDAR_OVERLAY_DIRS`: directories separated
by `:` in the service. The repo ships one SAMPLE under `policy/overlays/sample/fin_calendar/`, the
US federal fiscal year 2026. It is the sample's choice, not a default.

A file holds exactly two keys:

```yaml
calendar_id: example_fy
periods:
  - {label: P-01, start: 2025-10-01, end: 2025-10-31, fiscal_year: FY-A, quarter: Q-1, half: H-1}
  - {label: P-02, start: 2025-11-01, end: 2025-11-30, fiscal_year: FY-A, quarter: Q-1, half: H-1}
```

- **`calendar_id`** is a non-empty string.
- **`periods`** is a non-empty list, and **the list order is the calendar's order.**
- **Each period has exactly six keys:** `label`, `start`, `end`, `fiscal_year`, `quarter`, `half`.
  The label, fiscal year, quarter and half are non-empty strings. `start` and `end` are a YAML date
  or an ISO `YYYY-MM-DD` string; anything else is refused.

The service refuses to start, naming the file and the reason, when:
- a key is missing or unknown, at the top or in a period;
- a label appears twice;
- a period starts after it ends;
- the periods are not contiguous: each must start the day after the previous one ends, with no gap
  and no overlap;
- the periods of one quarter, one half or one fiscal year are not adjacent in the list;
- a quarter's periods do not all share one half and one fiscal year, or a half's periods do not all
  share one fiscal year.

**Composition.** A file with the same `calendar_id` in a later directory replaces the earlier one
whole; nothing is merged. Calendars are named: several `calendar_id`s may be declared, and a
contract names the one it uses in `period.calendar`. One declared calendar is the default, so a
contract may omit `period.calendar`; with several declared, every contract names one. The same
`calendar_id` in two files of one directory is refused, naming both files. With several declared,
the built-in measures read the calendar the dataset's contract names (`FIN_DATASET_CONTRACT`), and
so do their period names. A configured dataset with no calendar declared, or whose contract names
a calendar that is not declared (or names none when several are), fails at boot (not ready), not on
each answer.

**No calendar means every period is refused.** With the variable unset, or pointing at no file, the
calendar is empty. A read of a dataset refuses with the rule id `period_outside_calendar`, and a
question over a period window is refused as not in the model. An empty answer is never given. A
period outside a declared calendar is refused with the same rule id.

**The template names this kind.** `contracts/ev_fixture.yaml` gives `period.calendar`: the
`calendar_id` of the declared `fin_calendar` the dataset's periods are drawn from.

## 9. The variance selection: declared by the program, never chosen by the engine

A variance-candidates measure row (`render.shape: INSTANCES_BY_PROPERTY`, `inputs.dataset.value: {variances: {...}}`)
RANKS every variance of a program by size and chooses none: which candidates the program reviews is the
program's own declaration, and the engine holds no default. The declaration is one file per program in a
directory named by `FIN_VARIANCE_SELECTION_OVERLAY_DIRS` (separated by `:`). The repo ships one SAMPLE under
`policy/overlays/sample/fin_variance_selection/`, the standard form for the synthetic EV program.

The row reads ONE version. Over a contract that declares versions it says which: it lists `version` in `inputs.params` (spoken, required) or declares `default_version` (one of the contract's versions; optional, the answer says `version_source: default`), as a built-in does; a versioned contract with a row that names neither is refused at load. A row that declares `default_version` and `version: {required: true}` is refused at load too: a required version is spoken and a defaulted one is optional. `version_a` and `version_b` are refused: comparing versions is the compare row's and the walk's job.

The row's contract may declare extra keys (a `roles` contract's key columns finer than the work package and the period): planned, earned and actual are then summed over them, and each must be declared `additive_over` each one, or the row is refused at load. A candidate opens to the finer rows. A row that also names `budget` and `estimate` is refused over such a contract: its completion figure takes each work package's latest rows, and a budget is one value per package.

```yaml
program_id: PROG-X
form: threshold            # standard | count | named | threshold
level: wbs_3               # optional (not with `standard`): a column of the row's `levels` at or above the control account
thresholds:
  cv_current: {amount: "50000"}
  sv_cumulative: {amount: "100000", percent: "10", rule: either}
```

- **`standard`** carries no other key: the standard's own selection, 15 candidates in total, at the control
  account. The number and the level are the standard's, in code once.
- **`count`** takes `count` (an integer of at least 1; a boolean is refused) and an optional `level`.
- **`named`** takes `elements`, a non-empty list of paths (from the first hierarchy column down to the level, no
  duplicates) and an optional `level`.
- **`threshold`** takes `thresholds`: a non-empty mapping from a category to a bound, and an optional `level`.
  The categories are `cv_current`, `cv_cumulative`, `sv_current`, `sv_cumulative` and `vac`. A bound holds
  `amount`, `percent` or both: each a decimal STRING above zero (a YAML number is refused, and so is a bound
  of more than 30 digits on one side of the point). `rule` (`both` or
  `either`) is required when both bounds are given and refused when only one is.
- A key the form does not allow is refused naming the key and the form. A key given twice is refused.

**What the answer holds.** One row per element at the level and category whose amount is not exactly zero, ranked
together by absolute amount (equal amounts share a rank: 1, 2, 2, 4), with `amount` and `percent` (exact beside
rounded; null, never 0, where the base is zero), `favourable`, and for `named` and `threshold` a `meets` flag
(a threshold compares at or above, either sign; `either` and `both` combine three-valued, a null percent being
unknown). Nothing is truncated, for any form and any count, and nothing is marked selected. The `selection` block
restates the declaration, the title says how many candidates are listed (all of them) and then what is
declared, and the verdict says that choosing among the candidates is left to the people
responsible for the program.

**Refusals** (HTTP 422, an `error` code): `selection_not_declared` (the program has no file), then, after the
calendar period is checked, `selection_level_not_held` (the level is not one of the row's levels below the
scope, or is below the control account) and `selection_elements_not_paths` (a named path of the wrong length).
Program visibility and the cell are checked first, as for every measure.

**Composition and boot.** As the fiscal calendar's: a later directory's row for a program replaces the earlier
one whole; one `program_id` twice in a directory is refused naming both files; a bad file stops boot, naming it.
A directory that does not exist is an empty one, and is logged: the overlay is optional.

## The two built-in lookups, and the contract keys they read

`fin_calendar_periods` lists the periods of the declared fiscal calendar in the calendar's own order
(never sorted by label) and marks the period the data reports through. `fin_hierarchy_children` takes
`element` and an optional `depth` (an integer of at least 1, default 1) and lists the element's
children down that many levels, no further than the work package. Both answer an
`INSTANCES_BY_PROPERTY` table with no amount, unit or verdict, are asset-only (with no dataset
configured they refuse, and never answer from the seed), and read the asset as the caller.

They read two optional keys of the dataset contract (ADR-0066):

- `status_period`: one declared string column, `nullable: false`, determined by the contract's scope.
  Its value in the program's rows names the status period. A value outside the declared calendar is
  refused (`period_outside_calendar`). With no key, nothing is marked.
- `hierarchy`: two or more distinct declared string columns, `nullable: false`, outermost first; the
  last must determine the rest. The last two are the shipped levels (control account, work package);
  any column above them is a WBS level, declared by the contract and never by the engine. With no key
  the lookup refuses `hierarchy_not_declared`.

With a `roles` key (checklist section 2) the engine reads the contract's own columns for the program,
the period, the budget, the planned, earned and actual amounts, and the hierarchy; the lookups name
a level by its column in the contract, whatever it is called.

An element named at more than one level is refused (`element_ambiguous`), naming the levels; a depth
that is not an integer of at least 1 is refused (`bad_depth`) before anything is read.

## Dimensions: the values a contract declares, resolved for their program's members

A dimension is a column whose distinct values are members of a class: a control account, a work
package, an organisation unit. The service resolves and lists them without a seed row for each.
Two things declare one, and both are the contract's (ADR-0066), never the engine's:

- the `hierarchy` columns: the control account and work package levels are shipped terms
  (`fin:ControlAccount`, `fin:WorkPackage`), and any level above them is a `fin:WBSElement`;
- the optional top-level key `dimensions`, a mapping `{column: class}` (for example
  `obs: fin:OBSElement`). Each column must be declared in `columns`, and each class must be one the
  service resolves; a class it does not resolve is refused at load, naming the column and the class.
  A `personal_data` column is refused as a dimension: its values would be offered as members.
  A column named by both `hierarchy` and `dimensions` with two different classes is refused.

A contract that declares `dimensions`, `hierarchy` or `version_dimension` must name a scope. Under
`scope: none` the service refuses the contract (`dimension_without_scope`, naming the keys): a
dimension's members belong to programs, and with no scope there is no program to place them in.

Each listing request (`/resolve_instance`, `/enumerate_instances`) reads the asset ONCE, as the caller,
selecting only the scope column and the dimension columns, distinct rows, capped by the same row limit
as the other reads. A value becomes one member per (class, id, program), and the caller sees it only
if they may view that program. A member carries its `program` and a `provenance`
(`dataset`, `column`, `as_of` of the read's ticket). A hierarchy level's member is its PATH, the
identity `fin_hierarchy_children` writes: its `instance_id` is the JSON array of the row's hierarchy
values from the top level down to this level (`["B-1", "B-1.1", "B-1.1.1"]`, no program in it) and its
`label` is the name. So a name that stands under two parents, or at two levels, is two members, and the
resolver offers two candidates where the lookup refuses it as `element_ambiguous`; a row with a null or
empty value at or above a level gives no member for that level. A measure that takes a control account
(`fin_performance_indices`, `ca_id`) accepts that path and answers for the rows under it only; a path that
names no control account of the read is refused. A bare name is accepted as before. Any other dimension
column's member has
its value for `instance_id` and `label`. The response carries one entry per (class, id): an asset or
declared member comes back with `programs`, the sorted list of every program the caller may view it in,
and no `program`; its `provenance` is the first member's, in program order. Null and empty values are
skipped, and a seed or declared id wins over an asset member of the same id (a seed id is a bare id, so it
no longer collides with an asset hierarchy member, whose id is a path). With no dataset configured nothing is read. When
the read is refused or fails (no bearer, no grant on the asset, a contract violation, the broker down)
the asset adds no members, the seed and the declared instances still answer, the response is 200, and
one `asset_unread` line names the refusal's code and never a value.

A **version** and a **fiscal period** are never searched in the data. `fin:Version` has one member per
label of the version lists declared by the dataset rows' contracts (`version_dimension.values` of each
declared row's contract), not the deployment contract, which is one row per work package and period and
holds no version column; a label two of them declare names the first in `contract_id` order.
`fin:FiscalPeriod` has one per label of the
declared calendar (`period.calendar`, section 8). Each is offered once per program present in the
asset, so a caller sees them exactly when they may view at least one of the dataset's programs. A
version or period the data carries and no declaration lists resolves to nothing. They are filters a
question names, so no verb takes either as its subject.

## The drill: the rows an amount was computed from

Every edge and every sink member of a dataset FLOW answer carries `row_count` (the dataset rows under
it, counted from the one frame the amounts were reduced from; under `per_path: once` still rows, not
groups) and, when the read's receipt has an as-of, an opaque `drill` value. The answer carries
`limits.max_rows` (`FIN_DRILL_MAX_ROWS`), and `drill_unavailable: "as_of_unavailable"` with no `drill`
anywhere when the receipt has no as-of.

`fin_drill_rows` (`POST /measure/fin_drill_rows`, params `drill`, `offset`, `limit` 1 to 500) pages the
rows under one edge, or under the members of a sink, in the contract's grain order, read as the caller.
`POST /drill_rows/download` (params `drill`, `format: csv`) serves all of them as a file; more than
`FIN_DRILL_MAX_ROWS` is 422 `download_too_large`. The value names no column, URN or caller: the engine
rebuilds the predicate from its own row declaration. `drill` is a `handle` slot: the caller hands back the
value the answer served, and the router never fills it from a question; a call without one is 422 with the
engine's own question. A value it did not serve is 400 `drill_invalid`; one
for a measure that has changed is 409 `drill_stale`. The read cannot be pinned to an as-of, so it is made
now and refused, with no rows, as 409 `as_of_moved` when its as-of is not the one inside the value.
State-kind answers serve no drill, and a series answer serves one only where a series declares
`evidence`. Besides a flow's edges, these amounts open:

**A walk's two totals.** `walk.start` and `walk.end` of a dataset flow answer each carry `row_count` and,
with an as-of, a `drill`. On a `minus` row both ends carry the root's count and the root's value (path
`[]`): each end was summed over every row. On a `compare` row the value adds the param `walk_end`
(`"start"` or `"end"`); start is `version_b`, end is `version_a`, and the rows are those of that version
(`contract.version_column`), so a third held version is in neither end. `walk_end` is taken only by a row
that takes `version_a` and `version_b`, only as exactly `start` or `end`, and only with path `[]` and no
members. A param set the row does not take is 409 `drill_stale`; a bad value or path is 400
`drill_invalid`; both before any read. An end's rows, summed with the row's op, equal that end's
`value_exact`.

**A series point.** An entry of `render.series` on a dataset `MULTI_SERIES` row may declare `evidence`:
`period` (the rows of the point's own period), `through` (every row up to and including it, in the
declared calendar's order; the series must say `cumulative: true`) or `program` (every row of the
program, for a constant such as BAC). A series that declares none opens nothing. A state row or a flow
row refuses `evidence` at load, as does a word outside the three, `through` without `cumulative: true`,
and `period` or `program` with it; each refusal names the file. Each served row then carries
`evidence: {<series key>: {row_count, drill}}` (no `drill` with no as-of), the answer carries
`limits.max_rows`, and `drill_unavailable` when there is no as-of; a row that declares none serves none
of these, byte for byte as before. The served `series` entries carry `evidence` as declared. The value
names `program_id`, `period`, `series` and `evidence`, path `[]`, no members; the series is checked to
be declared with that word (else 409 `drill_stale`), the period to be one of the row's calendar, and the
counts come from the one read the points were reduced from.

**A variance candidate.** Every candidate of a variance-candidates answer (`value: {variances: ...}`) carries
`row_count` and, with an as-of, a `drill`; the answer carries `limits.max_rows`, and `drill_unavailable:
"as_of_unavailable"` when there is no as-of (the counts stay). The value names `program_id`, `period` and
`category`, and the candidate's element as its path (no members). A category's rows are its RANGE's, in the
declared calendar's order, never the label's spelling: `current` the period's own, `cumulative` every row at or
before it, `completion` each work package's latest row at or before it (the rows `vac` is summed over);
the count and the rows are read off the one frame the amount was reduced from. The drill is held to the
selection the program declares WHEN IT COMES BACK: a category the selection no longer ranks, or an element
read at another level, is 409 `drill_stale`, as is a changed module, a param set the row does not take, or a
`completion` category on a row with no `budget`. An unknown category, members or an empty path are 400
`drill_invalid`; a period outside the calendar is 422, a program the caller may not see 403, and a caller
outside the row's cells is 403 `measure_not_in_cell`, as the measure itself refuses. Every one of these is
refused before any read (the cell before the selection is consulted). One refusal follows the read: an element
that holds no row in the category's range, as when the asset's rows changed under the same as-of, is 422
`not_in_model`, and nothing is served.

Over the dataset, every RANKED row of `fin_variance_drivers` carries `row_count` and `drill`, and the
answer carries `limits.max_rows`: the rows are those whose `control_account` (or `work_package`, by
`level`) is the row's `entity_id`, in the answer's window, counted from the one frame the amounts were
reduced from. The value names the function, the level and the window, never a column; a changed
`variance_driver_ranking` module makes it 409 `drill_stale`. The ranking's remainder is ONE row: when
`top_n` truncates, the answer's rows are the ranked rows (each `node_kind: "item"`) and then exactly one
`node_kind: "other"` row, last, named `All other` (the tree's own sink label), carrying `contribution`
(the signed sum of the withheld contributors), `share_of_total`, `favourable`, `variance_kind`,
`value_unit`, `scope_label` and `members`: `{entity_id, entity_name, contribution}` each (with the
`_exact` strings), in the ranking's order, zero contributors not among them. It has no `rank`, no
`entity_id`, and none of a ranked row's `bcws`/`bcwp`/`acwp`. Nothing marks an answer that was not
truncated: it has no other row. No row carries `withheld_contributors` or `withheld_contribution`. The
other row and each member carry `row_count` and `drill`: a member's is a ranked row's (path
`[entity_id]`, no members); the other row's names path `[]` and `members` (one one-element path per
member, in order), so it opens to the union of its members' rows and its `row_count` is the sum of
theirs. A drill value is read in exactly those two forms; any other is 400 `drill_invalid` before a read.
A value minted before the module's 2.0.0 is 409 `drill_stale`.
On the seed (no dataset, or a `source: seed` row) the answer is as it was, with none of the three.
