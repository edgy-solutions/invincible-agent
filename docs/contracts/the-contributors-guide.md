# The contributor's guide: what a deployment brings to the finance service

Status: describes the code as of b01e690f. FIRST DRAFT. Synthetic examples only.

For a deployment's own team: the finance analysts, and the engineer who keeps the private policy repo.
It says what your team can bring to the finance service without changing the product, in the order you
will meet it. Every name below is invented (`NP-MERIDIAN`, `alice@example.com`).

**Read this first: built and proposed.** Part of this guide describes a design that is not built. A
section that is not built starts with a line like this:

> **Proposed, not built** (design: note section N).

"The note" is the joint proposal "a deployment brings its own algorithms, and an answer is interactive",
open as PR #666 and not yet on master. Its path is added here when it merges.
Nothing under a "Proposed" line ships today, and nothing in this guide should be read as a promise of a
date. A section with no such line describes what the code does now. Where a chapter is part built, the
built part comes first.

| chapter | status |
|---|---|
| 1. Bringing a real dataset | built |
| 2. The repository's layout | partly built |
| 3. Dimensions, labels and what each output declares | partly built |
| 4. Selection rows | partly built |
| 5. Writing an algorithm | proposed (the module rules for the platform's own modules are built) |
| 6. Cases and the kit | proposed |
| 7. Pinning and delivering | partly built |
| 8. When it refuses | partly built |
| 9. Upgrading | proposed |
| 10. Before review | proposed |

**Terms.** **BAC** is budget at completion. **BCWS, BCWP, ACWP** are planned value, earned value and
actual cost. **CPI** and **SPI** are the cost and schedule performance indices. **EAC** is estimate at
completion. **A grain** is the set of columns that makes one row unique. **A role** is the job a column
does (budget, planned, earned, actual). **The finance service** (engine-fin) computes these figures.
**The gateway** is the web front door people use. **A measure row** is a small YAML file that declares
one measure people can ask for. **The policy repo** is your team's private repository of declarations.

**The three rules of every chapter.** Each chapter ends with the refusals you can meet, each with its
cause and its fix. Every example uses an invented dataset. Every example is meant to be loaded by a test
as written; the last section ("Which examples a test loads") says which tests exist and which are still
owed.

**A refusal is quoted only when it was copied from the code.** The file, and the definition (the function,
class, constant or template) that holds each quote, are named in an HTML comment beside it, which is invisible
when the page is rendered. A line number is never used, because lines move. A refusal described in words,
without a quote, is not an exact message.

---

## 1. Bringing a real dataset

Status: built.

The guide for this is [bringing-a-real-finance-dataset.md](bringing-a-real-finance-dataset.md). It walks
from "I have a table of earned-value figures" to "the finance service answers over it": the table, the
roles, the contract, the calendar, the versions, the extra keys, and delivery. It ends with a table of
refusals (its section 10). Read it before going on. This guide does not repeat it.

Two things to know when you move on to chapter 3:

- That guide's sample contract is written in the **old form** (`scope: prog_code`, a `period` block with
  no label). The old form is still accepted, and loading it logs one warning per contract. It is
  accepted for one release. New contracts are written in the **new form**, which chapter 3 shows.
- That guide says an extra key can only be summed away. That is still true for the built-in measures. It
  is no longer true for a series or state row that opts in to grouping (chapter 3, section 3.4). The note
  (section 6) says this sentence of the real-dataset guide is to be replaced by chapter 3; that edit is
  not made in this draft.

### When it refuses

See section 10 of the real-dataset guide. Its table is loaded by
`tests/finance/test_the_real_dataset_guide_loads_as_written.py`.

---

## 2. The repository's layout

Status: partly built. The four directories below are built. The algorithms package and the kit are not.

### 2.1 What a policy repo holds today

The chart's `policyOverlay` copies named directories of your policy repo into the pods, and the engine
reads each through an environment variable. These are the directories this guide is about:

| directory | what it holds | read through | built |
|---|---|---|---|
| `contracts/` | dataset contracts (chapter 3) | `DATASET_CONTRACT_DIR` | yes, with `policyOverlay.deliversContracts: true` |
| `fin_calendar/` | fiscal calendars | `FIN_CALENDAR_OVERLAY_DIRS` | yes |
| `measure_verbs/` | measure rows | `MEASURE_VERB_OVERLAY_DIRS` | yes |
| `fin_variance_selection/` | one file per program: which variances it reviews (chapter 4) | `FIN_VARIANCE_SELECTION_OVERLAY_DIRS` | yes |

The real-dataset guide (its section 8) lists the rows of `policyOverlay.components`, which also carry
`fin_export_profiles/` and `fin_instances/`. Those are covered in [finance-overlays.md](finance-overlays.md).

Each directory is read when the engine starts. For the variance-selection directory, a directory that
does not exist is treated as empty and logged as a warning, not refused (`agent_fleet/finance_agent/variance_selection.py::load_selections`,
in code), several directories in one variable are separated by `os.pathsep` (`:` in the pods), and a later directory's row for the
same program replaces the earlier one. The other directories follow the rules in
[finance-overlays.md](finance-overlays.md); this guide has not re-checked each of them.

### 2.2 `measures/` is not yours to deliver

The platform's own repository has a `policy/measures/` directory of "method rows" (one per EAC method).
A deployment does not deliver these. The engine does not read them at start: the registry that loads
them (`method_registry.py`) is checked by a test and is not imported by the engine, and its own header
says so. Do not create a `measures/` directory in your policy repo expecting it to change which method
the service uses.

### 2.3 The algorithms package, its `pyproject.toml`, `cases/`, and the kit

**Proposed, not built** (design: note section 7).

The design is that a deployment's algorithms live in a Python package inside the policy repo, with its
own `pyproject.toml` and a `cases/` directory of worked examples, and that a development tool called
`measure-kit` is a development-only dependency that a CI job runs. None of this exists in the code at
b01e690f. There is no `measure-kit`, no algorithms package that the chart delivers, and the chart copies
YAML only. Until it is built, a deployment's measure rows can name only modules that are already in the
engine's image.

```text
your-policy-repo/
  contracts/                  built
  fin_calendar/               built
  measure_verbs/              built
  fin_variance_selection/     built
  algorithms/                 PROPOSED: a package with its own pyproject.toml
    cases/                    PROPOSED: worked examples, one file per algorithm
```

### When it refuses

- **A directory a row marks required is missing from the repo.** The pod does not start; the init step
  fails. The fix is to add the directory, or to mark the row `optional: true`. This is described in the
  real-dataset guide, section 8.
- **A delivered `contracts/` directory holds no contract.** The engine refuses at start with the reason
  (same place).

---

## 3. Dimensions, labels and what each output declares

Status: partly built. Declared dimensions, the new contract form, `additive_over` and grouping on a
dataset series row or a state row are built. Everything about an algorithm's outputs is proposed.

### 3.1 The dimensions a person may group and filter by

**A dimension** is a column a person can group by ("by control account") or filter on ("only labour").
The contract declares which columns are dimensions; the engine never decides.

A series or state row that opts in (section 3.4) offers these columns, in this order
(`agent_fleet/finance_agent/grouping.py::declared_dimensions`, in code):

1. the `hierarchy` levels;
2. the columns in the contract's `dimensions`;
3. the grain columns that are not the scope, the period or the version (the extra keys);
4. the version column, when the contract declares one and the row takes no version of its own.

Never offered: the scope (the program), the period, a column marked `personal_data`, and any column the
contract does not declare. So **a column you leave out of the contract's `dimensions`, and that is not a
hierarchy level or a grain column, cannot be grouped by or filtered on.** That is how you hide an
attribute from the controls. This guide does not claim anything about whether such a column is read from
the asset: the code checked here says only that it is not offered.

### 3.2 The new contract form: a label and what each column refers to

The new form declares, for each dimension, a `label` and what it `refers_to`: a class, written
`{class: <absolute http(s) URI>}`, or the word `attribute` for a column that belongs to no class. The
scope, the period and the version each declare a label and a `refers_to` too. `refers_to` never defaults
to `attribute`; leaving it out is refused. Every hierarchy level and every extra key must have a
`dimensions` entry. A contract is new when any piece is written in the new form, and then every piece
must be: a mix is refused. The old form is accepted for one release (chapter 1).

A dimension entry may also carry `label_column`: the column whose value is the display name of the
member (for example a work-package title). It must be a declared column, not personal data, and
determined by the dimension's column.

This invented contract has one extra key, `cost_element`, a personal column `owner_email` that is left
out of every control, and amounts that are additive over the work package, the cost element and the
period:

```yaml
# loads-as: dataset_contract
contract_id: np_meridian_costs

grain: [work_package, cost_element, period]
scope: {column: program_id, refers_to: {class: "http://invincible-agent/fin#Program"}}

dependencies:
  - {by: program_id, determines: [program_name, program_bac, status_period]}
  - {by: work_package, determines: [control_account]}

period:
  column: period
  label: "Period"
  refers_to: {class: "http://invincible-agent/fin#FiscalPeriod"}
  calendar: np_meridian_fy

status_period: status_period
hierarchy: [control_account, work_package]

dimensions:
  control_account: {label: "Control account", refers_to: {class: "http://invincible-agent/fin#ControlAccount"}}
  work_package: {label: "Work package", refers_to: {class: "http://invincible-agent/fin#WorkPackage"}}
  cost_element: {label: "Cost element", refers_to: attribute}

columns:
  - {name: program_id, type: string, required: true, nullable: false}
  - {name: program_name, type: string, required: true, nullable: false}
  - {name: program_bac, type: numeric, unit: USD, required: true, nullable: false, additive_over: []}
  - {name: control_account, type: string, required: true, nullable: false}
  - {name: work_package, type: string, required: true, nullable: false}
  - {name: cost_element, type: string, required: true, nullable: false}
  - {name: period, type: string, required: true, nullable: false}
  - {name: bcws, type: numeric, unit: USD, required: true, nullable: false, additive_over: [work_package, cost_element, period]}
  - {name: bcwp, type: numeric, unit: USD, required: true, nullable: false, additive_over: [work_package, cost_element, period]}
  - {name: acwp, type: numeric, unit: USD, required: true, nullable: false, additive_over: [work_package, cost_element, period]}
  - {name: status_period, type: string, required: false, nullable: false}
  - {name: owner_email, type: string, required: false, personal_data: true}
```

Its calendar, saved in `fin_calendar/`:

```yaml
# loads-as: calendar
calendar_id: np_meridian_fy
periods:
  - {label: FY27-M01, start: 2026-10-01, end: 2026-10-31, fiscal_year: FY27, quarter: FY27-Q1, half: FY27-H1}
  - {label: FY27-M02, start: 2026-11-01, end: 2026-11-30, fiscal_year: FY27, quarter: FY27-Q1, half: FY27-H1}
  - {label: FY27-M03, start: 2026-12-01, end: 2026-12-31, fiscal_year: FY27, quarter: FY27-Q1, half: FY27-H1}
```

### 3.3 `additive_over`: when a total is meaningful

`additive_over` on a numeric column lists the grain columns along which adding that column up means
something. A cost for one cost element can be added across cost elements, work packages and periods, so
it lists all three. Grouping adds up (collapses) every grain column you did not group by, so **a column is
refused for a grouping if it is not additive over a column that grouping collapses.** A column with no
`additive_over` is additive over nothing (`agent_fleet/finance_agent/grouping.py::check_additive`, in code). A state read
is of one version, so its grouping collapses nothing over the version column; the amounts need not list it.

Worked, with the contract above, for a series row that sums `bcwp` per period:

- *Works.* Group by nothing, or by `control_account`. The grouping collapses `work_package` and
  `cost_element`, and `bcwp` lists both. The figures are summed to one row per group and period.
- *Refused.* Change `bcwp` to `additive_over: [work_package, period]`, so it no longer lists
  `cost_element`. The same request is refused, `not_additive`, naming the keyword, the column and the
  alphabetically first column it is not additive over. The fix is to add `cost_element` if it is really a period amount
  you may add across cost elements, or to group by `cost_element` so it is not collapsed.

The built-in measures use the budget differently: the budget is one number for a whole work package, so
the contract declares it determined by the work package and never lists the extra key (real-dataset
guide, section 6). Do not give a budget column an `additive_over` that names an extra key.

**Proposed, not built** (design: note sections 3.2 and 3.3): a budget-at-completion column that cannot
be summed over periods is a refusal of a different kind. In the built code the period is never
collapsed by a series row (the series is over periods), so the check above never asks whether a column
is additive over the period. The note's design adds grouping by a period and a shape that collapses
periods; until it is built, there is no such case to work.

### 3.4 Opting a series row or a state row in to grouping and filtering

Grouping and filtering are built for two kinds of row: **a dataset row drawn as a series over the
periods** (`render.shape: MULTI_SERIES`), and **a state row** that reads the program's asset (an
earned-value quantity such as CPI or TCPI, named under `inputs.state`). Neither control is on by default. A row opts in under
`inputs.params`. The mechanics, the request shape and the refusals are in
[adding-a-measure-by-declaration.md](adding-a-measure-by-declaration.md) section 6, and are not repeated
here. This row reads the contract above, with the platform's cumulative earned-value module:

```yaml
# loads-as: measure_verb
# SAMPLE -- invented for this guide.
measure_id: fin_np_cumulative_by
verb: finNpCumulativeBy
name: Cumulative earned value, grouped
description: >-
  Planned value, earned value and actual cost summed from the first period, with the budget at
  completion beside them, by the dimensions the contract declares.
synonyms:
  - cumulative earned value by dimension
anti_synonyms:
  - estimate at completion
inputs:
  params: {program_id: {required: true}, group_by: {dimensions: declared, max: 2}, filter: {dimensions: declared}}
  dataset:
    urn: "urn:li:dataset:(urn:li:dataPlatform:s3,np_meridian_costs,PROD)"
    banner: "NOTIONAL Meridian costs, not a real program."
    contract: np_meridian_costs
    scope: program_id
    period: period
    status: status_period
    per_period: {bcws: bcws, bcwp: bcwp, acwp: acwp}
    per_program: {bac: program_bac}
computation:
  module: agent_fleet.finance_agent.measure_modules.ev_series
  function: cumulative
  version: "1.0.0"
  derived_from:
    authority: Notional example, no external method
    clause: A running sum of period amounts
    citation: name-only
    transcription: PV, EV and AC at t are BCWS, BCWP and ACWP summed over periods 1..t
render:
  shape: MULTI_SERIES
  value_label: Cumulative cost
  series:
    - {key: pv, label: Planned value, unit: USD, cumulative: true, evidence: through}
    - {key: ev, label: Earned value, unit: USD, cumulative: true, evidence: through}
    - {key: ac, label: Actual cost, unit: USD, cumulative: true, evidence: through}
    - {key: bac, label: Budget at completion, unit: USD, evidence: program}
  target: {series: bac, label: BAC}
menu:
  subject: "fin:DeclaredMeasureSeries"
  archetype: "mesh:MultiSeries"
  persona_fit: [PROGRAM_FINANCE_ANALYST]
  domain_fit: [PROGRAM_FINANCE]
policy:
  status: sample
  cells: [PROGRAM_FINANCE]
  granted_by: seed
  reason: a sample row for the contributor's guide
```

With that row and contract, `cost_element` is offered by `group_by` and by `filter`; `owner_email` and
`program_id` are not.

**Opting in can turn an answered request into a refusal.** The additivity check also runs on a request
that names neither control, because that request collapses every grain column. Before you add `group_by`
or `filter` to a row, check the `additive_over` of every column the row sums per period
(adding-a-measure-by-declaration.md, section 6).

**A state row** opts in the same way, under `inputs.params`, and the answer holds one state per group:
each answer row carries its `group`, and a verdict is given only when the answer has one part. Two more
rules hold for a state row:

- **The budget is refused over a dimension it does not split along** (`not_additive`). A program-form
  budget is one value, so it is refused over any named dimension. A work-package budget is summed per
  package, so it is refused over a dimension that varies within a package. That check runs before the
  filter, so a filter cannot hide the variation.
- **A `source: seed` state row cannot opt in.** The seed has no dimensions, so a seed row that names
  `group_by` or `filter` is refused at load.

**The built-in `fin_performance_indices`** opts in through its own row, the same way (`inputs.params`, with
only the two controls). Its function already takes one amount per keyword, so CPI and SPI by any dimension
need no new algorithm. A request naming neither control is answered exactly as before (it has shipped
answers, and the export profiles read it), so it is not held to additivity; the envelope only adds
`controls` (and `grain` over the asset). Grouped, it reads no budget, so the budget rules above do not apply.

**Not built.** Grouping and filtering on anything but a dataset series row, a state row or the built-in
`fin_performance_indices`. The other built-ins do not opt in: a row naming one with `inputs` is refused at
load. A flow row
groups along its declared path only; a variance-candidates row groups at one level, set in the selection
file (chapter 4); the built-in `fin_variance_drivers` takes a `level`. Controls on a canvas, and the interactive re-run route, are not built either
(design: note sections 9, 10 and 17).

### 3.5 Labels and value labels

Built: each dimension's `label` and, for a class dimension, `label_column` (section 3.2); the version's
labels come from the contract's `version_dimension`.

**Proposed, not built** (design: note sections 1.5 and 1.7): a label on every parameter and on every
declared value of an algorithm's output, so a card can be drawn in your own words. There is no field for
it today.

### 3.6 What each output declares about a row

**Proposed, not built** (design: note section 18.2 and 18.3).

The design is that each output of an algorithm declares three things about a row: what it refers to
(`refers_to`, as for a dimension), its period (`calendar: dataset`), and its unit (a literal, compared
exactly; no unit means dimensionless). Today an output has none of these keys; a measure row's series
entries declare a `unit` for drawing only. Do not write `refers_to` or `calendar: dataset` in a measure
row: the loader's keys for a row do not include them.

An output row's money measure may say `unit: contract` instead of a literal: the dataset contract's
declared currency (ruled 2026-12-06; dollars, with a warning, for one release where none is declared).

### When it refuses

Each quote below was copied from the code; its place is in the comment beside it.

| the refusal | when | the cause | the fix |
|---|---|---|---|
| `` the contract mixes the old and the new form: `` <!-- agent_fleet/utils/dataset_contracts.py::_refuse_mixed.mixed --> | load | one piece is old form, another new | write every piece in the new form |
| `` declares no refers_to; it never defaults to `attribute` `` <!-- agent_fleet/utils/dataset_contracts.py::_parse_dimensions_new --> | load | a `dimensions` entry has no `refers_to` | write `refers_to: attribute` or `{class: ...}` |
| `` declares no label `` <!-- agent_fleet/utils/dataset_contracts.py::_labelled,_parse_dimensions_new --> | load | a `dimensions` entry, or the period or version block, has no `label` | add a label |
| `` dimensions has no entry for column(s) `` <!-- agent_fleet/utils/dataset_contracts.py::_parse_fields --> | load | a hierarchy level or an extra key has no `dimensions` entry | add an entry for it |
| `` is personal data; a dimension's values are `` <!-- agent_fleet/utils/dataset_contracts.py::_parse_dimensions_new --> | load | a `personal_data` column is listed as a dimension | take it out of `dimensions` |
| `` is neither `{class: <URI>}` nor `attribute` `` <!-- agent_fleet/utils/dataset_contracts.py::parse_refers_to --> | load | `refers_to` is some other word, or a CURIE | write a full URI or `attribute` |
| `` is additive over `` ... `` which no column declares `` <!-- agent_fleet/utils/dataset_contracts.py::_parse_fields --> | load | `additive_over` names a column the contract has not declared | name a declared column |
| `` row {mid!r}: group_by/filter: only a dataset series row or a state row `` <!-- agent_fleet/finance_agent/measure_verbs.py::_check_controls --> | load | `group_by` or `filter` on a row that is neither a dataset series row nor a state row | remove the control, or draw the row as a series |
| `` inputs.params.group_by.max is `` ... `` it is an integer from 1 to 3 `` <!-- agent_fleet/finance_agent/measure_verbs.py::_check_controls --> | load | `max` is missing, zero, above 3 or not an integer | an integer from 1 to 3 |
| `{"refused": "bad_control", ...}` <!-- agent_fleet/finance_agent/grouping.py::_bad --> | request | a control has the wrong shape (a duplicate, a non-list, an empty `in`) | send the shape in adding-a-measure-by-declaration.md section 6 |
| `{"refused": "dimension_not_offered", ...}` <!-- agent_fleet/finance_agent/grouping.py::check_dimensions --> | request | the dimension is not offered (unknown, personal, the scope, the period, or undeclared) | name a dimension the contract declares |
| `{"refused": "value_not_offered", ...}` <!-- agent_fleet/finance_agent/grouping.py::check_values --> | request | a filter value is not one the person can read | pick a value from the person's own |
| `{"refused": "not_additive", ...}` <!-- agent_fleet/finance_agent/grouping.py::check_additive --> | request | a summed column is not additive over a collapsed grain column | section 3.3 |
| `{"refused": "overlay_input_too_large"}` <!-- agent_fleet/finance_agent/grouping.py::check_cap --> | request | more than 500 groups | add a filter or group by fewer dimensions |

---

## 4. Selection rows

Status: partly built. Per-program variance selection is built. Choosing among methods per program, and a
per-program materiality floor, are not.

### 4.1 Which variances a program reviews (built)

A variance-candidates measure row ranks every variance of a program by size and chooses none. Which
candidates the program reviews is the program's own declaration: one file per program in
`fin_variance_selection/`, with `form` one of `standard`, `count`, `named` or `threshold`. The shape,
the keys and the refusals of the route are in [finance-overlays.md](finance-overlays.md) section 9.
This invented file asks for the control-account variances over two thresholds:

```yaml
# loads-as: variance_selection
program_id: NP-MERIDIAN
form: threshold
level: control_account
thresholds:
  cv_current: {amount: "50000"}
  sv_cumulative: {amount: "100000", percent: "10", rule: either}
```

The `level` is a column of the row's hierarchy at or above the control account; with no `level` the
selection reads at the control account. A bound is a decimal **string** above zero; a YAML number is
refused. `rule` is required when both an `amount` and a `percent` are given, and refused when only one is.
A program with no file is refused when the question is asked, `selection_not_declared`.

### 4.2 The default version (built, per deployment)

A measure row over a versioned contract may declare `default_version`, so a question that names no
version still has one (real-dataset guide, section 5). It is declared on the measure row, so it is the
deployment's default for that row, **not a per-program choice**.

### 4.3 What is not built

**Proposed, not built** (design: note section 6, chapter 4; ADR-0053 and ruling R-017).

- **Choosing among methods per program.** R-017 rules that a deployment has its own registry of methods
  and that the choice is made per program. The method registry (`method_registry.py`) is not read by the
  engine at start (section 2.2), so no per-program method choice exists. The three EAC methods are
  chosen by what the measure's verb asks for.
- **A per-program materiality floor.** The selection file has no key for one. `threshold` bounds choose
  which variances are listed; they are not a floor on how deeply a variance is explained.
- **A per-program default version.** See section 4.2.

### When it refuses

The start refusals are copied from `agent_fleet/finance_agent/variance_selection.py`, and a bad file stops
the engine from starting, naming the file. The two ask refusals at the end are names the variance route
returns under `detail.error`, with status 422; the engine keeps running.

| the refusal | when | the cause | the fix |
|---|---|---|---|
| `` unknown key(s) `` <!-- agent_fleet/finance_agent/variance_selection.py::_parse --> | start | the file has a key no form uses | remove it |
| `` is not allowed with form `` <!-- agent_fleet/finance_agent/variance_selection.py::_parse --> | start | a key belongs to another form (for example `count` with `form: threshold`) | use the keys of the form you chose |
| `` form 'count' requires `count` `` <!-- agent_fleet/finance_agent/variance_selection.py::_parse --> | start | `form: count` with no `count` | add an integer of at least 1 |
| `` must be a decimal STRING (a YAML number is refused) `` <!-- agent_fleet/finance_agent/variance_selection.py::_decimal --> | start | a bound written as a number | quote it: `"50000"` |
| `` unknown category `` <!-- agent_fleet/finance_agent/variance_selection.py::_parse --> | start | a threshold key is not `cv_current`, `cv_cumulative`, `sv_current`, `sv_cumulative` or `vac` | use one of the five |
| `` holds both bounds and needs `rule` `` <!-- agent_fleet/finance_agent/variance_selection.py::_parse --> | start | `amount` and `percent` with no `rule` | add `rule: both` or `rule: either` |
| `` holds one bound, and `rule` combines two `` <!-- agent_fleet/finance_agent/variance_selection.py::_parse --> | start | a `rule` with one bound | remove the `rule` |
| `` declare the same program_id `` <!-- agent_fleet/finance_agent/variance_selection.py::load_selections --> | start | two files in one directory for one program | keep one file per program per directory |
| `selection_not_declared` <!-- agent_fleet/finance_agent/main.py::_variance_envelope --> | ask | no file for the program | add the program's file |
| `selection_level_not_held` <!-- agent_fleet/finance_agent/main.py::_variance_envelope --> | ask | `level` is not a level of the row, or is below the control account | name a level at or above the control account |

---

## 5. Writing an algorithm

Status: **Proposed, not built** (design: note section 1). What is built is the set of rules the loader
applies to the platform's own measure modules, which are the rules the design would extend to yours.

No deployment can bring its own algorithm today. The chart delivers YAML only (chapter 7), and there is
no overlay package. What follows is the design, with the built rules marked.

### 5.1 What exists today: the rules a measure module already meets

A measure row names a module and a function (`computation.module`, `computation.function`). When the
engine loads the row, it checks (`agent_fleet/finance_agent/measure_verbs.py`, in `_build`):

- the module's source imports only `decimal`, `typing`, `__future__`, `math` and `fractions`. The check
  reads the import statements and nothing else;
- the module declares a `VERSION` string and the row's `computation.version` equals it;
- the function takes only the keyword-only arguments its kind of row requires (a dataset series row's
  function takes exactly `periods`);
- for a series row, the module declares `READS` and `SERIES`, and they match the row's `per_period`,
  `per_program` and `render.series`.

Money is `Decimal` in the platform's modules. The EAC module's own header says "pure and Decimal".

### 5.2 The design (proposed)

**Proposed, not built** (design: note sections 1, 1.2, 1.3, 1.7, 9.2, 13.2 and 13.5).

- **Two forms**, `per_group` and `over_periods`. `per_group` is a function of one group's totals;
  `over_periods` is a function of one group's periods. A state row's function (CPI, SPI) is already a
  `per_group` function in this sense.
- **Roles, not columns.** The function reads the roles the contract declares, never a column name.
- **Typed parameters with bounds.** These are what a person can change on a card, so a bound also limits
  what a person can ask.
- **Outputs and presentations.** A card is drawn from the declaration alone, never by a model, so an
  output the declaration cannot draw is refused.
- **Imports.** The list is a review aid that refuses an import statement not on it. **It claims no
  isolation.** The trust is the reviewed, pinned commit.

### When it refuses

Quoted from `agent_fleet/finance_agent/measure_verbs.py`, for the built rules of section 5.1:

| the refusal | when | the cause | the fix |
|---|---|---|---|
| `` imports `` ... `` ; a measure module imports only `` <!-- agent_fleet/finance_agent/measure_verbs.py::_build --> | start | the module imports something off the list | remove the import; compute with `Decimal` and the standard library only |
| `` declares no VERSION, so it has no manifest `` <!-- agent_fleet/finance_agent/measure_verbs.py::_build --> | start | no `VERSION` in the module | add `VERSION = "1.0.0"` |
| `` row says version `` ... `` the two must agree `` <!-- agent_fleet/finance_agent/measure_verbs.py::_build --> | start | the row's `computation.version` differs from `VERSION` | make them equal |
| `` has no function `` <!-- agent_fleet/finance_agent/measure_verbs.py::_build --> | start | the row names a function the module lacks | fix the name |

There are no refusals to list for the proposed parts, because they are not in the code.

---

## 6. Cases and the kit

Status: **Proposed, not built** (design: note section 4).

There is no `measure-kit`, no `cases/` format and no `measure-kit check` command in the code at
b01e690f. The design is that you transcribe a clause of your contract or method into worked cases (inputs,
expected output), that `measure-kit check` runs your function against them and against mutated copies of
it, and that its report lists mutants that survived (a sign a case is missing). Adding the sample rows of
this guide as a first case would be the first test. Until the kit exists, the only check a deployment has
over a measure row is the load-time check of section 5.1 and the tests the platform repo runs.

### When it refuses

No refusal of the kit exists to quote.

---

## 7. Pinning and delivering

Status: partly built. Pinning a commit for YAML is built. Carrying Python, recording a digest and the kit
report are not.

### 7.1 What is built

`policyOverlay` clones your policy repo at one pinned ref and copies the named directories into the pods
(real-dataset guide, section 8). The chart's own comment says the ref is "a full commit sha or a tag (a
branch name is refused at clone)", and a missing ref is refused at render
(`helm/invincible-agent/templates/_helpers.tpl::invincible-agent.policyOverlayActive`). A full 40-character sha is compared after checkout
and a mismatch stops the pod's start. A changed ref changes the pod template and rolls the pods that use
it. The pods mount the copied directories read-only.

The values to turn it on are in the real-dataset guide, section 8; its `overlay_values` example is
loaded by `test_the_real_dataset_guide_loads_as_written.py`. This guide adds nothing to it.

Before any roll, show the values diff, as the real-dataset guide says, and roll from the release tag.

### 7.2 What is proposed

**Proposed, not built** (design: note section 7.2 to 7.5, and 13.5).

The design adds to the copy: only `.py` source, the cases files and `measure-kit-report.json` are copied;
the engine records a digest of what it copied and the answer carries the commit and the digest; a tag is
refused for code (a full sha only); and nothing loads after start. None of these is in the chart or the
engine now.

### When it refuses

| the refusal | when | the cause | the fix |
|---|---|---|---|
| `` policyOverlay.ref is required when policyOverlay.enabled: a full commit sha or a tag (a branch name is refused at clone) `` <!-- helm/invincible-agent/templates/_helpers.tpl::invincible-agent.policyOverlayActive --> | render | `policyOverlay.enabled` with no `ref` | set a full sha or a tag |

Other delivery refusals (a required directory missing, an empty contract directory, a `ref` that is a
branch) are described in the real-dataset guide's section 8 and are not repeated here.

---

## 8. When it refuses

Status: partly built. Refusals at start, and the grouping refusals, are built. The run-time table for a
deployment's own algorithms is proposed.

This chapter gathers the kinds of refusal. The causes and fixes are in the "When it refuses" section of
each chapter.

### 8.1 At start

The engine does not become ready when a contract, a calendar, a measure row or a variance-selection file
is refused. The message is in the pod's log. The tables to read are:

- the real-dataset guide, section 10 (contract, calendar, versions, extra keys);
- chapter 3 above (the new contract form, the controls on a row);
- chapter 4 above (selection files);
- chapter 5 above (module rules).

### 8.2 At request time: the grouping refusals (built)

For a series or state row that opts in (section 3.4), a request is refused with a 422 body whose `detail.refused`
is one of: a control of the wrong shape (`bad_control`), a dimension that is not offered
(`dimension_not_offered`), a filter value that is not in the rows the caller may read
(`value_not_offered`), a column not additive over what the grouping sums away (`not_additive`), and
too many groups (`overlay_input_too_large`). The body never echoes a value the
caller named. The cap is **500 groups** for these rows. The fix for too many groups is "add a
filter or group by fewer dimensions".

### 8.3 Proposed, not built

**Proposed, not built** (design: note sections 4.2, 8.5 and 9.2).

- **A cap of 2,000 groups for a `per_group` algorithm.** Only the 500 for series and state rows exists.
- **The run-time table of an overlay's refusals.** The note's table of checks (a value refused, an input
  refused, a time limit, a busy slot, a failed function, an invalid output) and the words `value_refused`
  and `measure_refused` are not in the code. Nothing in the engine, the gateway or the chart carries
  those names at b01e690f. In particular, **do not rely on a statement here about which refusals keep the
  last figures on screen**: that rule is part of the design. It is the design's aim that a withdrawn
  grant never keeps figures; that is not claimed for the built code by this guide.
- **A run that ends before the engine gives a verdict (`failed`).** What a person would see is a design
  question; there is no deployment algorithm to run today, so no such run exists.

### When it refuses

See the tables of chapters 1, 3, 4 and 5.

---

## 9. Upgrading

Status: **Proposed, not built** (design: note sections 1.4 and 4).

The design gives an algorithm an **interface version**. A platform release that changes the interface
raises it, and you run the kit against the next release before you upgrade. There is no interface
version in the code, so there is nothing to upgrade against yet.

What you can do today when you upgrade the platform:

- read the chart's CHANGELOG for each release between yours and the target; it names every directory and
  environment variable a release adds, and says what a policy repo needs before the roll;
- load your contract, calendar, measure rows and selection files against the target's code (the
  engine refuses at start, chapter 8.1);
- roll as the real-dataset guide and the deployment checklist say.

A measure row that names a platform module is held to that module's `VERSION` (section 5.1). If a
release changes the module's version, a row that still names the old one is refused at start.

### When it refuses

Quoted: see chapter 5, `row says version`. There is no other upgrade refusal in the code.

---

## 10. Before review

Status: **Proposed, not built** as a deployment practice (design: note sections 12 and 13). The
engine does not enforce these checks, so a human reader must make each one.

This is a list the deployment's own reviewer can run before a change to the policy repo is merged. The
two parts that touch code apply once a deployment can deliver code (chapter 5). The first part applies
to YAML today.

**For contracts, calendars, measure rows and selection files (today):**

- the contract's `dimensions` lists every column you want people to group or filter by, and no column
  marked `personal_data`;
- every numeric column a series row sums has an `additive_over` that names every grain column a
  grouping collapses (section 3.3);
- every row that opts in to `group_by` or `filter` was checked for the "opting in can turn an answered
  request into a refusal" case (section 3.4);
- the `fin_calendar` covers every period in the data;
- nothing in the repo names a real person, a host, an address, a cluster or where a credential is kept.

**For an algorithm (proposed):** check by reading the code, for each of these:

- no store, no credentials, no network, and nothing kept between calls (note 13.3 and section 12);
- no file reads or writes (the "no I/O" of ADR-0053 section 3, which the loader's check names in its
  refusal, section 5.1);
- no use of the four ways code can load a module that the import check does not see: `__import__`,
  `eval`, `exec`, and the `__builtins__` route (note 13.2). **A green import check says nothing about
  them.** The import check reads import statements; it does not stop code that loads a module by
  another route.

The import check is a review aid. It is not isolation, and nothing in this guide says the engine runs a
deployment's code in a sandbox.

### When it refuses

The engine refuses an import off the list (chapter 5). It does not refuse the four routes above. They are
a reviewer's job.

---

## Which examples a test loads

| example | where | a test that already loads it | owed |
|---|---|---|---|
| the contract, calendar, measure row and overlay values of chapter 1 | the real-dataset guide | `tests/finance/test_the_real_dataset_guide_loads_as_written.py` | none |
| `np_meridian_costs` contract (`dataset_contract`) | section 3.2 | `tests/finance/test_the_contributors_guide_loads_as_written.py` | a control for each refusal of the section 3 table (the quotes are checked in place, but not yet provoked) |
| `np_meridian_fy` calendar (`calendar`) | section 3.2 | `tests/finance/test_the_contributors_guide_loads_as_written.py` | none |
| `fin_np_cumulative_by` measure row (`measure_verb`) | section 3.4 | `tests/finance/test_the_contributors_guide_loads_as_written.py` (loads it, asks a grouped question, breaks `bcwp`'s `additive_over` and expects `not_additive`) | none |
| `NP-MERIDIAN` selection (`variance_selection`) | section 4.1 | `tests/finance/test_the_contributors_guide_loads_as_written.py` | a control for each row of the section 4 table (the quotes are checked in place, but not yet provoked) |
| the directory tree of section 2.3 | section 2.3 | not a loadable example (`text`) | none |
| the refusals quoted in chapters 2 to 8 | HTML comments | `tests/finance/test_the_contributors_guide_loads_as_written.py` | none |
| the sentences about the 500-group cap, the offered dimensions and the order of checks | sections 3.1 and 8.2 | `test_group_by_declared_dimensions.py` covers the behaviour; `tests/finance/test_the_contributors_guide_loads_as_written.py` pins the numbers | none |
