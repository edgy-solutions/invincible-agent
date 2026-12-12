# Bringing a real finance dataset to engine-fin

This is the walkthrough from "I have a table of earned-value figures" to "engine-fin answers over it". The
checklist, [finance-deployment-checklist.md](finance-deployment-checklist.md), stays the list of what must be
set; this page says what to write, in what order, and what a wrong step looks like. Every name in the sample
in section 7 is invented. The test `tests/finance/test_the_real_dataset_guide_loads_as_written.py` loads the
sample as written below, asks the engine the questions in section 7, and breaks the sample once for each
refusal in section 10. A sentence here that stops being true turns that test red.

You write three things: a **dataset contract** (which columns, what they mean, what is unique), a **fiscal
calendar** (the periods your data uses), and, if you want a built-in to answer without being asked which
version, one small **measure row**. You change no code and no column in your extract.

## 1. What you start with

engine-fin reads one table. The table needs:

- **One row per work package and period.** Work package is the lowest level of your hierarchy; period is the
  fiscal month (or week, or four-week period) your figures are reported in. Several rows for one work package
  and period are fine only when something finer tells them apart: a version, or an extra key (section 6).
- **Period amounts: planned, earned and actual.** The amount reported in that period, not the running total.
  There is no form for a cumulative column: the built-ins sum an amount over periods, and a running total
  summed over periods counts the early periods again and again. Boot refuses an amount column that is not
  declared additive over the work package and the period (section 10). If your extract holds only running
  totals, difference them upstream, in the dataset, before the engine reads it.
- **A budget.** One number per work package (summed to the budget at completion), or one per program. It
  repeats on every row of its package. It is never summed over rows of one package.
- **The hierarchy above the work package.** At least the control account, then any levels above it, then the
  program. Each is a column.
- **The program** as a column, so one table can hold several programs: a read keeps only the caller's
  program.

It does not need: columns the engine never reads. They may be in the table; a column the contract does not
declare is never read.

## 2. Map your columns to roles

Fill this in first, with your column names in the last column. The sample's answers are there as the
example.

| role | what it means | declared where | the sample's column |
|---|---|---|---|
| program (the scope) | the column the read filters on: the caller's program | `scope` | `prog_code` |
| program name (optional) | a readable name, determined by the program | `roles: program_name` | `prog_label` |
| wbs level (any number) | a hierarchy column above the control account | `hierarchy`, any column before the last two | `dept` |
| control account | the second-to-last `hierarchy` column | `hierarchy` | `cam_code` |
| work package | the last `hierarchy` column; also in the grain | `hierarchy` | `charge_code` |
| period | the fiscal period of the row; a label from your calendar | `period.column` | `fiscal_period` |
| version | which version of the figures the row belongs to | `version_dimension.column` | `plan_rev` |
| extra key | a finer key that is none of the above (section 6) | in `grain` only | `cost_elem` |
| budget | the work package's (or program's) budget; if it differs by version, read section 6 first | `roles: budget` | `wp_budget` |
| planned | the amount planned for the period | `roles: planned` | `plan_amt` |
| earned | the amount earned in the period | `roles: earned` | `earn_amt` |
| actual | the actual cost in the period | `roles: actual` | `cost_amt` |

The role words under `roles` are exactly `budget`, `planned`, `earned`, `actual` (all four required) and
`program_name` (optional). The program, the period, the hierarchy and the version are not role words: they
come from `scope`, `period.column`, `hierarchy` and `version_dimension.column`.

## 3. Write the contract

The contract is one yaml file, `<contract_id>.yaml`, and its `contract_id` must equal the file's stem. The
whole file for the sample is in section 7. These are its blocks, in the order to write them. A contract that
fails one of these checks stops the engine at boot, with the message quoted here (engine-fin is then not
ready: it never serves a figure from a contract it has refused). The messages begin `contract '<id>'`; the
quote is the part that names the fault.

| block | what it is, and why | refused at boot with |
|---|---|---|
| `columns` | Every column the engine reads: its `type` (`string` or `numeric`), `required: true`, and `nullable: false`. The built-ins build their figures from these columns, so a null in one would be a hole in a sum. A column you do not declare is never read. | `` does not declare column(s) nullable: false, which the state is built from: cost_elem `` |
| `grain` | The key: the columns that make a row unique. It holds the work package and the period, the version column, and each extra key. | `` grain is not one row per (charge_code, fiscal_period): it does not hold the work package 'charge_code' and the period 'fiscal_period' `` |
| `additive_over` | Declared on each amount column: the columns it may be summed across. Planned, earned and actual list the work package and the period, and each extra key. It is how you tell the engine that the column is a period amount. | `` planned column 'plan_amt' is not declared `additive_over` 'charge_code' and 'fiscal_period'; a cumulative column would be summed twice `` |
| `dependencies` | "One value of `by` carries one value of each column it determines." The program determines its name; the work package determines its control account, its department and its budget. Over a contract that declares versions it holds within each version. The read enforces it on your rows. | at read time, `` wp_budget is not determined by charge_code: one charge_code carries more than one wp_budget `` |
| `scope` | The program column. A read keeps only the rows of the program the caller asked about. | `` declares no scope: a contract names its scope column, or `none` when it has none ``, when the key is missing; `` is `scope: none`; a program is the scope, so the contract declares `scope` ``, when it says `none` (or, when a dataset row you declare names the contract, `` declares scope: none; a fin dataset row filters each read to one program ``) |
| `hierarchy` | The levels, top down, ending in the control account and the work package. | `` declares no `hierarchy`; the control account and the work package are its last two levels `` |
| `roles` | Which column plays budget, planned, earned, actual and, if you have one, program name. | `` `roles` does not name the required role(s): actual `` and `` `roles` names 'period'; its column is declared by `period.column` `` |
| budget | The budget must be determined by the scope (one per program) or by the work package (one per package, summed). Declare it in `dependencies`. | `` does not declare the budget column 'wp_budget' determined by the scope 'prog_code' or by the work package 'charge_code' `` |
| `period` | `column` is the period column; `calendar` names a declared fiscal calendar (section 4). | `` fiscal calendar 'notional_harbor_fiscal' is not declared; the declared calendars are `` |
| `version_dimension` | `column` and the declared `values`. The column is in the grain. Its values are strings (section 5). | see section 5 |

An extra key (section 6) adds one more refusal, for an amount that is not additive over it:
`` actual column 'cost_amt' is not declared `additive_over` the extra key 'cost_elem' ``. Section 10 lists each
quoted refusal again with its cause and its fix; the test holds that every string quoted on this page is
produced by the real checks.

**The currency.** A contract may declare, at the top level, `currency: EUR`: the currency its amounts are in. The
built-ins label every amount, and the unit of every series, with it. It is exactly three capital letters, an ISO
4217 code. A scaled unit (`kUSD`), lowercase (`usd`), a word (`hours`), a number, `null` and an empty string are
refused when the contract loads. Declare no currency and the amounts are labelled USD for one release; the engine
says so in one warning at boot.

## 4. Declare the calendar

A period in your rows is a label ("FY27-M03"). The calendar says which labels exist, in what order, and which
quarter, half and fiscal year each belongs to. A row whose period is not in the calendar is refused when the
rows are read (`` a period outside the fiscal calendar ``), and the window a person gives ("through FY27-M02")
is held to the same list.

A calendar is a yaml file with a `calendar_id` and a `periods` list. Each period has `label`, `start`, `end`,
`fiscal_year`, `quarter` and `half`, and the periods run without a gap. The contract's `period.calendar` names
the `calendar_id`. The engine finds the files in the directories named by `FIN_CALENDAR_OVERLAY_DIRS`; a
deployment delivers them from its private policy repo in the `fin_calendar` directory of `policyOverlay`
(checklist section 8). The calendar of the sample is in section 7. The full form, and what each rule refuses,
is in [finance-overlays.md](finance-overlays.md), section 8.

Name the calendar in `period.calendar` even when you declare only one: with exactly one calendar declared the
engine would use it for a contract that names none, but the moment a second is declared a contract that names
none has no calendar.

## 5. Versions

If your figures come in versions (a baseline and a forecast, revision A and revision B), put the version in
the rows. Declare `version_dimension` with the column and the values, and put the column in the grain. The
values are strings, and a row whose version is not in the list is refused when the rows are read.

**One answer reads one version.** A built-in sums nothing across versions: it reads the rows of one. Which one:

- the version the person spoke; or
- failing that, the `default_version` of the built-in's measure row, if it has one (the answer then says
  `version_source: default`); or
- failing that, the engine asks: a 422 `needs_slots` whose question is `` which version — REV-A, REV-B? ``.

A version the contract does not declare is a 422 `not_in_model`: `` version is not one of the declared versions ['REV-A', 'REV-B'] ``.

Comparing versions is the job of a compare or walk row that you declare, not of a built-in's answer.

A default is a measure row that sits beside the built-in's own and adds one key. The sample's is in section 7:
it names `fin_variance_analysis`, `source: asset`, `unit: contract`, and `default_version: REV-A`. The row declares the unit of an amount (a `source: seed` row says `unit: USD`, a `source: asset` row says `contract`, the currency your dataset contract declares); boot refuses a money row without one. The rows are delivered like
the calendar, in the `measure_verbs` directory of `policyOverlay`. Boot refuses a default that is not one of
the declared versions: `` declares default_version 'REV-C', but contract 'notional_harbor' declares the versions ['REV-A', 'REV-B'] ``.

A measure row you declare that computes from the cumulative state (a to-complete performance index, a variance
at completion) reads one version too, so over a versioned contract it must list `version` among its
`inputs.params`, or boot refuses it: `` lists no `version`, but contract 'notional_harbor' declares the versions ['REV-A', 'REV-B'] ``.
Such a row takes no `default_version`; the person speaks the version.

A **variance-candidates** row (the measure that ranks every cost and schedule variance of a program and
chooses none; [finance-overlays.md](finance-overlays.md), section 9) reads one version as well. Over a versioned
contract it does one of two things: it lists `version` among its `inputs.params`, and the person speaks the
version; or it declares `default_version`, and the version is optional. A row that does neither is refused at
boot: `` a variance-candidates row reads one version, so it must say which: list `version` in inputs.params ``.
A row may list `version` beside its default, but a row that requires the version beside a default contradicts
itself, and is refused at boot too:
`` inputs.params declares `version: {required: true}` and the row declares `default_version: REV-A`; a required version is spoken and a defaulted one is optional, so remove one: the default, or `required: true` ``.

## 6. Extra keys

When your rows are finer than work package by period (one row per cost element, per charge line, per
subcontractor), the finer column is an **extra key**. Declare it like this:

- put it in the `grain`, with the work package, the period and the version column;
- declare it `type: string`, `required: true`, `nullable: false`;
- list it in `additive_over` on planned, earned and actual, next to the work package and the period.

A grain column that is not a hierarchy level, the period or the version is an extra key; you do not name it
anywhere else. The built-ins then sum planned, earned and actual over it, to one row per work package and
period (and version), before any figure is computed. The result is the same as if your extract had come
summed.

**The budget is never summed over an extra key.** It is one number per work package (or per program), so it
must be the same on every row of its package: the contract declares it determined by the work package (or the
scope), and the read refuses a package whose rows disagree (`wp_budget is not determined by charge_code`,
section 10). If your budget is split by cost element, the extra key is not the way to carry it: put the
budget of the package, whole, on every row, or leave the split out of this table.

**A budget that differs by version** (a re-baselined forecast, say) is answered, with the budget of the version
read. Every dependency is held within each version, so a work package may carry one budget in the baseline and
another in the forecast, and it may sit under another control account in a later version. The built-ins, the
TCPI, VAC and variance-candidates rows, and the flow, compare and walk rows you declare all answer. A compare row
over a package that moved shows it under both accounts, because each version's amounts stay where that version
put them. The hierarchy lookup has no version, so it lists both places, and an element that stands under two
parents is refused as ambiguous.

Within one version the rule is as strict as before: two budgets for one package are refused,
`` wp_budget is not determined by charge_code: one charge_code carries more than one wp_budget ``. A flow, compare
or walk row checks every version of the program before it keeps its own, so a split budget in a version nobody
asked for refuses it too. A built-in checks only the version it reads. No declaration turns the check off.

A drill opens to the finer rows. A person looking at a ranked work package can open the rows beneath it, and
the rows are the extra key's: the amounts of the opened rows add up to the amount of the work package.

A variance-candidates row sums planned, earned and actual over the extra keys too, and each must be additive
over each key, or the row is refused at boot: `` ['cost_amt'] are summed over the extra key 'cost_elem'; contract 'notional_harbor' does not declare them additive over it ``.
Such a row names planned, earned and actual only. One that also names `budget` and `estimate` is refused over a
contract with an extra key, because the budget is one value per package and would count once per row:
`` a variance-candidates row does not read a budget and an estimate over an extra key ``.

## 7. The worked sample

A notional program, "Notional Harbor Works" (`NTL-HARBOR`): two control accounts (`CAM-HULL`, `CAM-FITOUT`)
holding three work packages, four fiscal months, two versions of the figures, and one extra key (`cost_elem`:
`LABOR` and `MATL`). 48 rows. The column names are the sample's own, and not any other fixture's.

**The contract**, saved as `notional_harbor.yaml`:

```yaml
# loads-as: dataset_contract
contract_id: notional_harbor
version: "1.0.0"
status: sample
ratified_by: owner

grain: [charge_code, fiscal_period, plan_rev, cost_elem]
scope: prog_code

dependencies:
  - {by: prog_code, determines: [prog_label]}
  - {by: charge_code, determines: [dept, cam_code, wp_budget]}

period:
  column: fiscal_period
  calendar: notional_harbor_fy

hierarchy: [dept, cam_code, charge_code]

version_dimension:
  column: plan_rev
  values: [REV-A, REV-B]

roles:
  budget: wp_budget
  planned: plan_amt
  earned: earn_amt
  actual: cost_amt
  program_name: prog_label

columns:
  - {name: prog_code, type: string, required: true, nullable: false}
  - {name: prog_label, type: string, required: true, nullable: false}
  - {name: dept, type: string, required: true, nullable: false}
  - {name: cam_code, type: string, required: true, nullable: false}
  - {name: charge_code, type: string, required: true, nullable: false}
  - {name: fiscal_period, type: string, required: true, nullable: false}
  - {name: plan_rev, type: string, required: true, nullable: false}
  - {name: cost_elem, type: string, required: true, nullable: false}
  - {name: plan_amt, type: numeric, unit: USD, required: true, nullable: false, additive_over: [charge_code, fiscal_period, cost_elem]}
  - {name: earn_amt, type: numeric, unit: USD, required: true, nullable: false, additive_over: [charge_code, fiscal_period, cost_elem]}
  - {name: cost_amt, type: numeric, unit: USD, required: true, nullable: false, additive_over: [charge_code, fiscal_period, cost_elem]}
  - {name: wp_budget, type: numeric, unit: USD, required: true, nullable: false}
```

**The calendar**, saved as `notional_harbor_fy.yaml` in a `fin_calendar` directory:

```yaml
# loads-as: calendar
calendar_id: notional_harbor_fy
periods:
  - {label: FY27-M01, start: 2026-10-01, end: 2026-10-31, fiscal_year: FY27, quarter: FY27-Q1, half: FY27-H1}
  - {label: FY27-M02, start: 2026-11-01, end: 2026-11-30, fiscal_year: FY27, quarter: FY27-Q1, half: FY27-H1}
  - {label: FY27-M03, start: 2026-12-01, end: 2026-12-31, fiscal_year: FY27, quarter: FY27-Q1, half: FY27-H1}
  - {label: FY27-M04, start: 2027-01-01, end: 2027-01-31, fiscal_year: FY27, quarter: FY27-Q2, half: FY27-H1}
```

**The default version**, saved in a `measure_verbs` directory. It is the built-in's own row with one more key:

```yaml
# loads-as: measure_verb
measure_id: fin_variance_analysis
source: asset
unit: contract
name: Variance analysis
description: A cost or schedule variance broken into the parts that produced it, each explained down to a materiality floor.
default_version: REV-A
```

**The rows**, the asset the dataset URN names. The work package, the period and the version repeat on two
rows, one for each `cost_elem`; `wp_budget` is the same on both:

```csv
# loads-as: dataset_rows
prog_code,prog_label,dept,cam_code,charge_code,fiscal_period,plan_rev,cost_elem,plan_amt,earn_amt,cost_amt,wp_budget
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-1,FY27-M01,REV-A,LABOR,14000,13300,14700,120000
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-1,FY27-M01,REV-A,MATL,6000,5700,6300,120000
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-1,FY27-M01,REV-B,LABOR,14000,13300,14700,120000
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-1,FY27-M01,REV-B,MATL,6000,5700,6300,120000
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-1,FY27-M02,REV-A,LABOR,16800,16100,17850,120000
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-1,FY27-M02,REV-A,MATL,7200,6900,7650,120000
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-1,FY27-M02,REV-B,LABOR,16800,16100,17850,120000
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-1,FY27-M02,REV-B,MATL,7200,6900,7650,120000
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-1,FY27-M03,REV-A,LABOR,16800,15400,16800,120000
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-1,FY27-M03,REV-A,MATL,7200,6600,7200,120000
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-1,FY27-M03,REV-B,LABOR,16800,13860,18480,120000
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-1,FY27-M03,REV-B,MATL,7200,5940,7920,120000
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-1,FY27-M04,REV-A,LABOR,12600,11550,12600,120000
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-1,FY27-M04,REV-A,MATL,5400,4950,5400,120000
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-1,FY27-M04,REV-B,LABOR,12600,10360,13860,120000
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-1,FY27-M04,REV-B,MATL,5400,4440,5940,120000
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-2,FY27-M01,REV-A,LABOR,8400,8400,8050,80000
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-2,FY27-M01,REV-A,MATL,3600,3600,3450,80000
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-2,FY27-M01,REV-B,LABOR,8400,8400,8050,80000
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-2,FY27-M01,REV-B,MATL,3600,3600,3450,80000
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-2,FY27-M02,REV-A,LABOR,10500,9800,10500,80000
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-2,FY27-M02,REV-A,MATL,4500,4200,4500,80000
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-2,FY27-M02,REV-B,LABOR,10500,9800,10500,80000
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-2,FY27-M02,REV-B,MATL,4500,4200,4500,80000
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-2,FY27-M03,REV-A,LABOR,10500,9450,10500,80000
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-2,FY27-M03,REV-A,MATL,4500,4050,4500,80000
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-2,FY27-M03,REV-B,LABOR,10500,8540,11550,80000
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-2,FY27-M03,REV-B,MATL,4500,3660,4950,80000
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-2,FY27-M04,REV-A,LABOR,8400,7350,7700,80000
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-2,FY27-M04,REV-A,MATL,3600,3150,3300,80000
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-2,FY27-M04,REV-B,LABOR,8400,6580,8470,80000
NTL-HARBOR,Notional Harbor Works,HULL-SHOP,CAM-HULL,WP-HULL-2,FY27-M04,REV-B,MATL,3600,2820,3630,80000
NTL-HARBOR,Notional Harbor Works,FITOUT-SHOP,CAM-FITOUT,WP-FITOUT-1,FY27-M01,REV-A,LABOR,5600,5600,5040,70000
NTL-HARBOR,Notional Harbor Works,FITOUT-SHOP,CAM-FITOUT,WP-FITOUT-1,FY27-M01,REV-A,MATL,2400,2400,2160,70000
NTL-HARBOR,Notional Harbor Works,FITOUT-SHOP,CAM-FITOUT,WP-FITOUT-1,FY27-M01,REV-B,LABOR,5600,5600,5040,70000
NTL-HARBOR,Notional Harbor Works,FITOUT-SHOP,CAM-FITOUT,WP-FITOUT-1,FY27-M01,REV-B,MATL,2400,2400,2160,70000
NTL-HARBOR,Notional Harbor Works,FITOUT-SHOP,CAM-FITOUT,WP-FITOUT-1,FY27-M02,REV-A,LABOR,7000,6510,7000,70000
NTL-HARBOR,Notional Harbor Works,FITOUT-SHOP,CAM-FITOUT,WP-FITOUT-1,FY27-M02,REV-A,MATL,3000,2790,3000,70000
NTL-HARBOR,Notional Harbor Works,FITOUT-SHOP,CAM-FITOUT,WP-FITOUT-1,FY27-M02,REV-B,LABOR,7000,6510,7000,70000
NTL-HARBOR,Notional Harbor Works,FITOUT-SHOP,CAM-FITOUT,WP-FITOUT-1,FY27-M02,REV-B,MATL,3000,2790,3000,70000
NTL-HARBOR,Notional Harbor Works,FITOUT-SHOP,CAM-FITOUT,WP-FITOUT-1,FY27-M03,REV-A,LABOR,9800,8400,9100,70000
NTL-HARBOR,Notional Harbor Works,FITOUT-SHOP,CAM-FITOUT,WP-FITOUT-1,FY27-M03,REV-A,MATL,4200,3600,3900,70000
NTL-HARBOR,Notional Harbor Works,FITOUT-SHOP,CAM-FITOUT,WP-FITOUT-1,FY27-M03,REV-B,LABOR,9800,7560,10010,70000
NTL-HARBOR,Notional Harbor Works,FITOUT-SHOP,CAM-FITOUT,WP-FITOUT-1,FY27-M03,REV-B,MATL,4200,3240,4290,70000
NTL-HARBOR,Notional Harbor Works,FITOUT-SHOP,CAM-FITOUT,WP-FITOUT-1,FY27-M04,REV-A,LABOR,11200,9100,9940,70000
NTL-HARBOR,Notional Harbor Works,FITOUT-SHOP,CAM-FITOUT,WP-FITOUT-1,FY27-M04,REV-A,MATL,4800,3900,4260,70000
NTL-HARBOR,Notional Harbor Works,FITOUT-SHOP,CAM-FITOUT,WP-FITOUT-1,FY27-M04,REV-B,LABOR,11200,8190,10920,70000
NTL-HARBOR,Notional Harbor Works,FITOUT-SHOP,CAM-FITOUT,WP-FITOUT-1,FY27-M04,REV-B,MATL,4800,3510,4680,70000
```

The program's budget at completion is the three package budgets added once each: 120000 + 80000 + 70000 =
270000. REV-B differs from REV-A only in the last two months, where it reports less earned and more actual.

**Questions, and the figures the engine answers.** Each row is one function asked of `NTL-HARBOR`. The
version is the one spoken; `(none)` is a question asked with no version, which the default row answers as
REV-A. The test asks every row and compares the figure with the table. Amounts are in USD.

| ask | version | figure | answer |
|---|---|---|---|
| `fin_variance_analysis` | REV-A | `cost_variance` | -12600.00 |
| `fin_variance_analysis` | REV-A | `schedule_variance` | -15200.00 |
| `fin_variance_analysis` | REV-A | `cost_variance_through_FY27-M02` | -4900.00 |
| `fin_variance_analysis` | (none) | `cost_variance` | -12600.00 |
| `fin_variance_analysis` | REV-B | `cost_variance` | -30900.00 |
| `fin_variance_analysis` | REV-B | `schedule_variance` | -24000.00 |
| `fin_variance_analysis` | REV-B | `cost_variance_through_FY27-M02` | -4900.00 |
| `fin_eac_calculation` | REV-A | `eac_cpi` | 289687.50 |
| `fin_eac_calculation` | REV-A | `vac_cpi` | -19687.50 |
| `fin_eac_calculation` | REV-B | `eac_cpi` | 320871.95 |
| `fin_eac_calculation` | REV-B | `vac_cpi` | -50871.95 |
| `fin_variance_drivers` | REV-A | `top_cost_driver` | WP-HULL-1 -8000.00 |
| `fin_variance_drivers` | REV-B | `top_cost_driver` | WP-HULL-1 -16100.00 |

In words: over the whole four months, REV-A has earned 15200 less than it planned and spent 12600 more than it
earned. At completion the CPI method forecasts 289687.50 against a budget of 270000, an overrun of 19687.50.
`WP-HULL-1` is the work package that drives the cost variance. The same questions asked of REV-B give the
larger overrun of its later months. Through `FY27-M02` the two versions agree, because they agree in the
first two months.

## 8. Deliver it

The three files of section 7 live in your private policy repo, with your other policy files. How each reaches
the engine today:

- **The calendar** and **the measure row** are delivered by `policyOverlay`: the `fin_calendar` and
  `measure_verbs` directories of your policy repo reach engine-fin's pods, and the engine reads them through
  `FIN_CALENDAR_OVERLAY_DIRS` and `MEASURE_VERB_OVERLAY_DIRS`. The chart sets those two.
- **The contract** is read from the contract directory: `/app/contracts` in the image (built from the
  repository's `contracts/`), or the directory `DATASET_CONTRACT_DIR` names. By default it comes from the
  image. To deliver it from your policy repo, set `policyOverlay.deliversContracts: true`. The chart's default
  rows marked `when: deliversContracts` then render: `{dir: contracts, env: DATASET_CONTRACT_DIR}` on both
  `engine-fin` and `cortex-bff`, and `{dir: fin_calendar, env: FIN_CALENDAR_OVERLAY_DIRS}` on `cortex-bff`
  (`engine-fin` has the calendar row by default, marked optional). With the flag false, those rows do not
  render and every pod reads the image's contracts.

Helm replaces a list whole, so values that set `policyOverlay.components` must carry the COMPLETE list for
each component: the chart's default rows, the `when` rows included, plus the added ones.
`policyOverlay.enabled` and `policyOverlay.ref` must be set too.

```yaml
# loads-as: overlay_values
policyOverlay:
  enabled: true
  ref: "<a full commit sha or a tag of your policy repo>"
  deliversContracts: true
  components:
    engine-fin:
      - {dir: measure_verbs, env: MEASURE_VERB_OVERLAY_DIRS}
      - {dir: fin_export_profiles, env: FIN_EXPORT_PROFILE_OVERLAY_DIRS, optional: true}
      - {dir: fin_instances, env: FIN_INSTANCE_OVERLAY_DIRS, optional: true}
      - {dir: fin_calendar, env: FIN_CALENDAR_OVERLAY_DIRS, optional: true}
      - {dir: fin_variance_selection, env: FIN_VARIANCE_SELECTION_OVERLAY_DIRS, optional: true}
      - {dir: contracts, env: DATASET_CONTRACT_DIR, when: deliversContracts}
    cortex-bff:
      - {dir: canvases, env: CANVAS_OVERLAY_DIRS, optional: true}
      - {dir: exports, env: INGEST_EXPORT_PROFILE_OVERLAY_DIRS, optional: true}
      - {dir: menu_blocks, env: MENU_BLOCK_OVERLAY_DIRS, optional: true}
      - {dir: measure_verbs, env: MEASURE_VERB_OVERLAY_DIRS, optional: true}
      - {dir: contracts, env: DATASET_CONTRACT_DIR, when: deliversContracts}
      - {dir: fin_calendar, env: FIN_CALENDAR_OVERLAY_DIRS, when: deliversContracts}
```

A delivered directory **replaces** the image's, so it must hold every contract that the measure rows name. A
row without `optional: true` whose directory is missing from the repo stops the pod from starting (the init
step fails), and a delivered contract directory that holds no contract is refused at boot with the reason.

Then the rest of the checklist, which this page does not repeat: the dataset env (checklist section 1: the
URN, the banner, the contract id), the grants (section 3), the route to the bytes (section 4), the tags
(section 5), and the as-of source (section 6). The calendar is section 8 of the checklist and section 8 of
[finance-overlays.md](finance-overlays.md). The contract's own checks are section 2 of the checklist for the
fixed-name form and section 3 of this page for the form with `roles`.

**Before any roll, show the values diff.** Render with your deploy script's dry run (for sandbox, `scripts/upgrade-sandbox.sh --dry-run`), diff the
effective values against the live release (`helm get values`), and give whoever approves the roll the diff,
not a statement that nothing should change. A secret-bearing key appears in the diff by length and the first
eight hex of its hash, never by value.

## 9. Check it worked

Ask these, in this order. Each one rules out a cause the next would hide.

1. **The calendar lookup** (`fin_calendar_periods`). It lists your periods in the calendar's order, and the
   `calendar_id` your contract names. For the sample: `FY27-M01` to `FY27-M04` under `notional_harbor_fy`.
   A calendar that is not declared fails at boot, not here.
2. **The hierarchy lookup** (`fin_hierarchy_children`, asked of your program with a depth of 3). It lists the
   levels you declared, each member once, read from your rows. For the sample: `FITOUT-SHOP` and
   `HULL-SHOP`, their control accounts and their work packages. A level missing here is a column the rows do
   not carry for that program.
3. **One built-in answer with its version.** Ask `fin_variance_analysis` with a version, and with none. The
   answer says which version it read (`version`, and `version_source` of `spoken` or `default`). The sample's
   figures are in section 7: compare yours with a sum you do by hand from the extract, for one version, over
   the whole calendar.

If the engine is not ready after a roll, read section 10 first: every contract and calendar fault is a boot
message.

## 10. When it refuses

Every quoted string below is a substring of the message the engine gives. The test builds the fault named in
the cause from the sample, and holds that the engine's refusal contains the string. A fault found at boot
stops the engine from becoming ready, and the message is in the pod's log; a fault found at read time is the
answer to the question that read the rows (a 502 `asset_contract_violation`, or a 422 for the version).

A measure row you declare over the dataset is read before the contract is checked for the built-ins. If you have
such a row, a contract fault may be told in the row's words, not in the words quoted here; the fix is the same.

| the refusal | when | the cause | the fix |
|---|---|---|---|
| `` actual column 'cost_amt' is not declared `additive_over` the extra key 'cost_elem' `` | boot | the grain holds an extra key and an amount does not list it | add the key to that amount's `additive_over` |
| `` does not declare column(s) nullable: false, which the state is built from: cost_elem `` | boot | a column the figures are built from may be null; the extra key most often | `nullable: false` on it |
| `` grain is not one row per (charge_code, fiscal_period): it does not hold the work package 'charge_code' and the period 'fiscal_period' `` | boot | the grain lacks the work package or the period | put both in `grain` |
| `` declares no scope: a contract names its scope column, or `none` when it has none `` | boot | the contract has no `scope` key | `scope:` with the program column |
| `` is `scope: none`; a program is the scope, so the contract declares `scope` `` | boot | the contract says `scope: none` | name the program column |
| `` declares scope: none; a fin dataset row filters each read to one program `` | boot | the same, and a flow, compare or walk row names the contract; the row is read first | name the program column |
| `` declares no `hierarchy`; the control account and the work package are its last two levels `` | boot | the contract has no `hierarchy` | list the levels, top down |
| `` `roles` does not name the required role(s): actual `` | boot | `roles` omits budget, planned, earned or actual | name all four |
| `` `roles` names 'period'; its column is declared by `period.column` `` | boot | the period, the scope, the hierarchy or the version was given as a role | declare it where the message says |
| `` planned column 'plan_amt' is not declared `additive_over` 'charge_code' and 'fiscal_period'; a cumulative column would be summed twice `` | boot | an amount is not declared additive over the work package and the period | declare it, but only if it is a period amount |
| `` does not declare the budget column 'wp_budget' determined by the scope 'prog_code' or by the work package 'charge_code' `` | boot | the budget is determined by neither | add it to the `determines` of the scope or of the work package |
| `` fiscal calendar 'notional_harbor_fiscal' is not declared; the declared calendars are `` | boot | `period.calendar` names a calendar no declared file has | fix the name, or deliver the calendar |
| `` declares default_version 'REV-C', but contract 'notional_harbor' declares the versions ['REV-A', 'REV-B'] `` | boot | a built-in's default is not a declared version | use a declared version |
| `` lists no `version`, but contract 'notional_harbor' declares the versions ['REV-A', 'REV-B'] `` | boot | a declared state row over a versioned contract does not list `version` | add `version` to `inputs.params` |
| `` a variance-candidates row reads one version, so it must say which: list `version` in inputs.params `` | boot | a variance-candidates row over a versioned contract names no version | list `version`, or declare `default_version` (section 5) |
| `` inputs.params declares `version: {required: true}` and the row declares `default_version: REV-A`; a required version is spoken and a defaulted one is optional, so remove one: the default, or `required: true` `` | boot | a variance-candidates row both requires the version and defaults it | remove `default_version`, or remove `required: true` (section 5) |
| `` ['cost_amt'] are summed over the extra key 'cost_elem'; contract 'notional_harbor' does not declare them additive over it `` | boot | a variance-candidates row sums an amount that does not list the extra key | add the key to that amount's `additive_over` |
| `` a variance-candidates row does not read a budget and an estimate over an extra key `` | boot | a variance-candidates row names `budget` and `estimate`, and the contract has an extra key | name planned, earned and actual only |
| `` which version — REV-A, REV-B? `` | read | no version was spoken and no default is declared | speak a version, or declare `default_version` (section 5) |
| `` version is not one of the declared versions ['REV-A', 'REV-B'] `` | read | the version spoken is not declared | speak a declared one, or add it to `version_dimension.values` |
| `` wp_budget is not determined by charge_code: one charge_code carries more than one wp_budget `` | read | rows of one work package carry different budgets | make the budget one value per package; the extract has a split budget or an error, in the version read or, for a flow, compare or walk row, in any version (section 6) |
| `` a period outside the fiscal calendar `` | read | a row's period is not in the calendar | add the period to the calendar or correct the row |
| `` missing column(s): earn_amt `` | read | the asset lacks a declared column | the extract must carry it, or the contract must not declare it |
| `` null value(s) in column cost_amt `` | read | a declared `nullable: false` column carries a null | fix the extract |
| `` more than one row for one (charge_code, fiscal_period, plan_rev, cost_elem) `` | read | two rows share the grain | the grain is missing a column that tells them apart, or the extract holds a duplicate |
