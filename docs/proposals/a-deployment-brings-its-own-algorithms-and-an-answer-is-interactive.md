---
status: draft; joint note, ready for Chris to read (a one-page summary is at the top). Nothing is built until Chris has read it, except what Chris has already ordered: step 1, and section 3's grouping behind tests (14.1)
owner: invincible-agent/lane/fin (holds the pen)
contributors: invincible-agent/lane/01, cortex-ui (cortex lane), invincible-agent/lane/perf
reviewers: invincible-agent/lane/gov, invincible-agent/lane/saf
date: 2026-12-04
directive: >-
  architect, 2026-12-04, via Chris: "New top finance item after 0.4.96: deployments bring their
  own algorithms, and answers become interactive. Design first, in one joint note that fin holds
  the pen on. Nothing is built until Chris has read it."
builds-on: ADR-0053 (measure modules) and its ruling R-017; the series-operations proposal (#522);
  the real-dataset guide (docs/contracts/bringing-a-real-finance-dataset.md)
ratifies: nothing. No code, no row, no chart change ships with this page.
---

# A deployment brings its own algorithms, and an answer is interactive

## In one page, for Chris

**What it proposes.** One design meets Chris's three requirements (below):
1. **A deployment's own algorithms come as an overlay.** An overlay is a measure module kept in
   the deployment's own repository, pinned to a full commit sha and loaded once at start. Version
   1 runs it inside the finance engine as trusted code: trust, not a sandbox (1.6, ruled). Each
   overlay declares its parameters, its outputs, and what each of its dimensions refers to in
   the ontology. A row that declares any of these wrongly is refused at load (1.2, 18.2–18.3).
   Delivery and refusal are Lane 1's sections 7 and 8.
2. **A person can group a measure by any dimensions the dataset declares,** several at once, with
   filters. The platform does the grouping and the filtering, for built-in measures and overlays
   alike. A function sees only totals built from rows already filtered by the person's grants
   (3.2, 3.4).
3. **An answer is interactive.** Its settings are controls on the card. A change is a re-run: a
   new stored answer linked to the one before by `rerun_of`, sent straight to the measure's
   engine, with no model call (sections 9, 10 and 16). A canvas-wide setting matches cards by
   what a parameter refers to and its kind, never by its name (17).

**Need-to-know** is checked on every run, every re-run and every read of a control's options. A
control can never widen what a person sees, and each claim has a test with its control (3.4,
section 12). One window remains, and it is named in section 15. Until a person's token expires
(3600 s in the chart's identity realm), the gateway's own choices on a turn, such as which cell
and which domains it runs under, can still reflect a grant that has been withdrawn. The finance
engine's own checks are not cached. gov made a final read of the whole note before Chris reads it. Its five wording
fixes are applied, and none changed the design.

**Already ruled (14.1):**
- 17.4 and section 13 are accepted, and so is section 16.
- The eight card decisions stand.
- There is one mechanism: a re-run is a new stored answer.
- The build order is:
  1. the read-only panel;
  2. controls and the re-run, on one card;
  3. several dimensions and filters;
  4. refresh on changed data;
  5. a canvas-wide setting.
- A re-run is refused when the measure's version or module hash has changed.
- On 12-05, Chris accepted about 2 s for a filled pick, for now, with no optimisation work on the
  pick path. fin builds section 3's grouping behind tests, for step 3.

**What it costs in time (section 11, perf's measurements on 0.4.96):**
- A filled pick takes 1.82 s end to end alone (median of five) and makes 0 model calls.
- Four, five or seven picks sent at once take 8.1–12.3 s. They share a resource and finish
  together, so concurrency buys no throughput.
- perf recommends one admission per canvas change, with its cards run one or two at a time. The
  first card then shows in about 1.8 s instead of about 10 s (11.13).

**For Chris and the architect to decide (14.2):**

| item | the question | recommended |
| --- | --- | --- |
| 1 | a `GROUPED` shape open to overlays | yes (fin) |
| 2 | typed parameters from a closed list | yes (fin) |
| 3 | labels on the contract | yes (fin) |
| 4 | the kit warns or fails on a surviving mutant | warn first, fail from the second version (fin) |
| 5 | a refused overlay stops the whole engine or only its own rows | the whole engine (Lane 1) |
| 6 | where the live phase reports go in the order | last (cortex) |
| 7 | three questions on refresh | — |
| 8 | an overlay's `applies_to` must be the contract's scope class, in version 1 | yes (fin) |
| 9 | Lane 1's two canvas questions | — |
| 10 | numbering of steps 4 and 5 | fin and Lane 1 agree on a reading |
| 12 | does opening a stored answer re-check the person's current grants? | gov leans yes, and asks for the architect's call |
| 13 | can an archived answer be re-run? | yes (Lane 1) |
| 11.13 | how a canvas change is admitted | option (i), as above (perf) |

Also open:
- the time limit and the memory bound for a running overlay function (4.3, 4.3.1);
- the name of a fourth re-run outcome, `failed`, for a run that ends before the engine gives a
  verdict (9.2 step 10, Lane 1; fin agrees);
- the rest of section 15.

**What is built.** Step 1 is being built by Lane 1 and cortex, with fin's labels in draft PR #671.
Section 3's grouping is being built by fin, behind 3.4's tests, for step 3. Nothing else is built.
Section 6 is the outline of the contributor's guide; the guide is written once the decisions above
are taken.

## The three requirements

From Chris, as the architect relayed them:

1. **A deployment supplies its own algorithms as an overlay.** The code lives in the deployment's
   own git repository and never enters this one.
2. **A person can aggregate a measure across any dimensions the dataset declares,** several at
   once, with filters.
3. **An answer is interactive.** The person asks once in words, then changes the answer's settings
   on the card, and the result updates in place with no model call.

Speed is the point of the third: only the first question pays for the model.

Three rules apply to all of it:
- Nothing hard-codes a customer's shape.
- Need-to-know is checked on every run, including a re-run from a changed control.
- No file names a customer.

## Who writes which section

| section | owner | state |
| --- | --- | --- |
| 1. The overlay interface | fin | done 2026-12-04: section 18's declarations folded into 1.2, and labels for step 1 (1.7) |
| 2. History: what the algorithms directory was for | fin | first draft below |
| 3. Group by any declared dimensions | fin | done 2026-12-04, with gov's tests in 3.4 |
| 4. The test kit, and what a person sees when an overlay fails | fin | first draft below |
| 5. One worked example, end to end | fin, with cortex's card | done 2026-12-04: referents and labels in the payloads, a filter on an attribute (5.5), the card on a canvas (5.6) |
| 6. An outline for a contributor's guide | fin | outline below, ready for review |
| 7. Delivery from the deployment's repository | Lane 1 | in, 2026-12-04 (Lane 1's packet, word for word, revised with saf's read of 7 and 8, then with gov's); gov's read (gov's PR comment 7414506126) is applied, and gov confirmed it at `037148f7` (gov's PR comment 7416078618) |
| 8. How the engine refuses an overlay | Lane 1 | in, 2026-12-04 (Lane 1's packet, word for word, revised with saf's read of 7 and 8, then with gov's); gov's read (gov's PR comment 7414506126) is applied, and gov confirmed it at `037148f7` (gov's PR comment 7416078618); example corrected 2026-12-08, from gov's read of #741 |
| 9. The re-run route | Lane 1 | in, 2026-12-04 (Lane 1's packet, word for word, revised with gov's read); gov's read (gov's PR comment 7414506126) is applied, and gov confirmed it at `037148f7` (gov's PR comment 7416078618); revised again with cortex's read of 9 and gov's read of that revision: a left-out param keeps its stored value, a list is checked element by element, the 50 is settled; open items in 9.7 |
| 10. Controls on the card, folded into the phase display | cortex | in, 2026-12-04, with the addendum 10.11 |
| 11. The cost of the direct path, by stage | perf | part 1 in, 2026-12-04: the six picks on 0.4.96 (perf's packet, word for word); part 2 in, 2026-12-04: the picks on a healthy cluster (they meet 2 s) and the side-by-side test at N=4 (perf's packet, word for word); part 3 in, 2026-12-05: picks alone and at 4, 5 and 7 at once (perf's report to Chris and the architect, word for word), replacing part 2's N=4 test; perf recommends (i), one admission per canvas change with its cards run 1 or 2 at a time (11.13); the per-step split, limits and target are in perf's joint report to Chris and the architect of 2026-12-05 (sha256 prefix 827305001113, cited in 11.12); the architect's ruling of 12-05 accepts about 2 s for a filled pick for now, with no optimisation on the pick path (14.1) |
| 12. Review: need-to-know, controls, authorised rows | gov | reviewed: gov's final read before Chris reads (gov's PR comment 7432155475, at `3cd7e5dc`); its five fixes are applied |
| 13. Review: loading a deployment's code | saf | in, 2026-12-04 (saf's packet, word for word); accepted 2026-12-04 (14.1); limits for a running function: fin's proposal in 4.3, saf's answer in 4.4, reconciled in 4.3.1; perf to measure on the pod |
| 16. The card update that already exists, and the re-run | cortex and Lane 1 | answered and accepted 2026-12-04 (14.1) |
| 16.7 Refresh when the data underneath changes | Lane 1 and cortex | answered 2026-12-04; three asks for the architect (16.7.5, 14.2) |
| 17. Controls on a canvas | cortex, Lane 1 and fin | asked 2026-12-04; fin's draft, cortex's and Lane 1's parts in (17.4); fin's summary, for cortex to confirm (17.6); 17.4 accepted (14.1); the five starting positions agreed by all three lanes (17.7); cortex confirms 17.6; the architect's rulings on cortex's three questions, 2026-12-06, placed as 17.8 with Lane 1's reading, and 17.8.1, the card list and the route's names |
| 18. How the ontology mapping is preserved | fin | done 2026-12-04; gov's review in (18.4); one ask for the architect (14.2, item 8) |

Sections from other lanes arrive as placed packets, and fin copies them in under the owner's name.

## 1. The overlay interface

(fin.) Read from `origin/master` at `4aebadde`.

### 1.1 What is already built

Most of the interface exists, for algorithms that live in this repository. A measure is a declared
row that points at a function in a module, and the engine checks the pair when it loads it
(`agent_fleet/finance_agent/measure_verbs.py`, from about line 1132):

- **The row names its function:** `computation: {module, function, version, derived_from}`.
- **The module is checked for purity at load.** Its source is parsed, and any import outside
  `PURE_IMPORTS` (`decimal`, `typing`, `__future__`, `math`, `fractions`, line 142) refuses the row.
- **The module declares `VERSION`, and it must equal the row's `computation.version`.**
- **The function's keyword-only signature is fixed by the row's shape**, and a mismatch refuses
  the row at load.
- **The function never reads data.** The engine reads the asset as the caller and reduces the
  frame, then hands the function plain values: Decimals, lists of dicts, or path tuples.
- **Every answer carries `method: {measure_id, name, version, module_sha256}`** (main.py,
  line 1477), and the drill annotations carry the same hash.
- **Rows load once, at start** (main.py, lines 556–563). A malformed row stops the engine from
  booting, and the refusal names the file.

Three things stop this from being the overlay Chris asks for:

1. **The module must be importable from this repository's package.** Nothing loads a module from
   a deployment's repository.
2. **The shapes are closed, and each one fixes the function's signature.** There are four:
   - a state row (one Decimal per keyword);
   - a flow or waterfall (path tuples);
   - a dataset series (`periods`);
   - variance candidates (`elements`).

   None of them takes a grouping, filters or typed parameters.
3. **Parameters are a closed set of names, each declared only as `{required: bool}`** (lines
   149, 185 and 1024–1037). A deployment cannot declare a threshold, a choice or a label.

### 1.2 The proposal: one more shape, `GROUPED`, open to overlays

An overlay is a row, plus a function in a package from the deployment's repository. The row is
YAML, in the same directory as the deployment's other measure rows. The function is Python, in a
package beside them.

```yaml
measure_id: cost_performance_by
verb: fin_cost_performance_by
name: Cost performance
description: Earned against actual cost, grouped by any of the dataset's dimensions.
applies_to: "http://invincible-agent/fin#Program"     # the class the answer is about (18.2)
inputs:
  dataset: {contract: notional_harbor}
  roles: [earned, actual]                  # the roles the function reads; the contract maps them to columns
  params:
    program_id: {required: true, refers_to: {class: "http://invincible-agent/fin#Program"}}   # label from the class: "Program" (1.7)
    period: {required: true, range: through, label: "Through period", refers_to: {class: "http://invincible-agent/fin#FiscalPeriod"}}
    version: {required: false, label: "Plan version", refers_to: {class: "http://invincible-agent/fin#Version"}}
    group_by: {dimensions: declared, max: 3}      # the platform's label, "Group by"; each dimension declares its own (18.3)
    filter: {dimensions: declared}                # the platform's label, "Filter"
    floor: {type: decimal, default: "0.90", min: "0", max: "2", label: "CPI floor", refers_to: value}
computation:
  package: harbor_measures                 # a package in the deployment's repository
  module: harbor_measures.cost
  function: cost_performance
  version: "1.0.0"
  interface: 1                             # the overlay interface this function is written to
  form: per_group
  derived_from: {authority: "ANSI/EIA-748", clause: "CPI = BCWP / ACWP", transcription: cases/cost.yaml}
outputs:
  columns:
    - {key: cv, type: money, label: Cost variance, additive: true}
    - {key: cpi, type: ratio, label: CPI, additive: false}
    - {key: below_floor, type: flag, label: Below floor}
render:
  shape: GROUPED
  presentations:
    - {kind: table}
    - {kind: bar, value: cv, max_group_by: 2}
policy: {status: ratified, cells: [...], granted_by: ..., reason: ...}
```

The function:

```python
from decimal import Decimal

VERSION = "1.0.0"
INTERFACE = 1


def cost_performance(*, totals: dict[str, Decimal], params: dict) -> dict:
    earned, actual = totals["earned"], totals["actual"]
    cpi = earned / actual if actual else None
    return {"cv": earned - actual, "cpi": cpi,
            "below_floor": cpi is not None and cpi < params["floor"]}
```

*(fin, 2026-12-04: the row now carries section 18's `applies_to` and `refers_to`, and 1.7's labels.
`program_id` takes its label from its class.)*

**What each part declares:**

- **Inputs, by role.** The function reads roles, never column names. The contract's `roles` block
  maps each role to a column, so one function serves any dataset whose contract maps those roles.
  Nothing in the function names a customer's column.
- **Parameters.** The fixed names stay (`program_id`, `period`, `version`). The platform owns two
  new ones, `group_by` and `filter` (section 3). A deployment may declare its own, with a type
  from a closed list: `decimal`, `integer`, `choice` (a declared list of values), `boolean`.
  Each takes a `default`, optional bounds, a `label` and a `refers_to` (1.7,
  18.2). A `choice` labels each of its values (1.7.2). These are ADR-0053 §3's "ratified
  parameters": a value a person sets, never a formula.
- **Output shape.** Each output column has a key, a type (`money`, `ratio`, `count`, `flag`,
  `text`), a label, and whether it is additive. The engine checks the function's return against
  these on every call. An undeclared key, a missing key or a wrong type refuses the answer
  (section 4).
- **Presentation.** A list of presentations the card may draw. Each presentation says which
  output it plots and how many group-by dimensions it takes (`max_group_by`), which is cortex's
  second ask in 10.6.1. A table takes as many as the parameter's `max`.

**Two function forms, both pure:**

- **`per_group`** is called once for each group, with that group's role totals. Totals are
  summed by the platform, only over dimensions the contract says each role is additive over
  (section 3). Most earned-value measures have this form, ratios and variances included, and so
  do today's state rows, which already take one Decimal per keyword.
- **`over_periods`** is called once for each group, with that group's periods in calendar order,
  for running and trend measures. It is today's dataset-series form, with the grouping added.

A form that needs the whole set at once, such as a ranking, stays a platform shape (variance
candidates, flow) until a case shows it is needed. Section 15 lists this as an open question.

### 1.3 What the platform supplies, and what the function never sees

| the platform supplies | how |
| --- | --- |
| authorised rows | read as the person, through the mesh ticket and the gateway's `/authorize`, as today. The function receives totals or period lists built from them, never the frame. |
| only declared columns | the read keeps the roles the row names and the dimensions the contract declares. Any other column is never read, so it cannot be grouped, filtered or returned. |
| the as-of | from the read receipt, on the answer, as today. |
| evidence and drill | built by the platform from each group's key and input rows. The function never returns an id, so it cannot invent one (gov 12.3). |
| method and provenance | `method: {measure_id, name, version, module_sha256, package, commit, interface, overlay_digest}` on every answer from an overlay measure. A built-in measure's carries no `package`, `commit` or `overlay_digest` (8.3). |

The engine hands the function no client, no credentials, no URN and no clock (in version 1 that
is what it is handed, not what it can reach: 1.6). Its return is checked
against the declared outputs on every call.

### 1.4 The interface version

The platform publishes the overlay interface as a number: `interface: 1`. A module declares
`INTERFACE`, and its row declares `computation.interface`. The engine supports a stated set of
interface versions. A row or module outside that set is refused at start, and so is a row and
module that disagree. Section 8 (Lane 1) says how that refusal reads.

A platform release that changes the interface adds a number and keeps the old one for at least one
release. The test kit (section 4) is versioned with the interface, so a deployment can find out in
its own repository, before the upgrade, whether its algorithms still load.

### 1.5 Labels, for cortex

Cortex needs a label for each dimension and for its values (10.2). Proposed:

- **A dimension's label goes on the contract:**
  `dimensions: {cost_elem: {label: "Cost element"}, cam_code: {label: "Control account"}}`.
- **A value's label is either a column the contract names** (`label_column: cam_title`) **or
  absent.** If it is absent, the value is its own label. A value label is read from the same
  authorised rows, so it is shown only to someone who can already see the value.

Parameter labels are on the row (1.2), and output labels are on `outputs.columns`. Each dimension
also declares what it refers to, an ontology class or a plain attribute (18.3).

*(fin, 2026-12-04: a dimension that refers to a class and declares no label takes the class's label,
as a parameter does. 1.7 gives the rule for every label: a parameter's and a value's.)*

### 1.6 Containment: version 1 trusts the deployment's code

**Ruled 2026-12-04 (the architect, via Chris, relayed by gov):**
- Version 1 runs an overlay inside the engine's process, as trusted code. It is the deployment's
  own reviewed code, pinned to a full commit sha and loaded once at start.
- **This is trust, not a sandbox.** Nothing in version 1 stops an overlay's function from doing
  whatever the engine's process can do.

**The import check is a lint.** It parses the module's source and refuses an import outside the
allowed list (1.1). Python reaches modules and code without an import statement:
- `importlib`;
- `__import__`;
- `eval` and `exec`;
- attributes reached through objects the function is handed.

saf measured this (13.2). `__import__`, `eval`, `exec` and a `__builtins__` route all load and run
past the check. An `import importlib` statement is refused. Attributes of objects the function is
handed were not measured. So the check catches mistakes; it does not stop a determined author.

**What follows from the ruling:**

| rule | who holds it in version 1 |
| --- | --- |
| the overlay is handed only totals built from rows already filtered by the person's grants on this run | **the engine, tested** (gov 12, item 3) |
| any drill or evidence id the overlay returns that was not in its input is refused; in this design the overlay returns no ids at all, and an undeclared output key refuses the answer | **the engine, tested** (gov 12, item 3) |
| the overlay opens no store, uses no credentials, makes no network call, and **keeps nothing between calls**: no module-level state, and no memo, such as `functools.lru_cache` on a helper, since one process serves everyone the engine serves | **the deployment's reviewers**, who hold the code to it. The engine does not enforce it. |
| the overlay's output matches its declaration | **the engine, on every call** (1.2) |

So "the function receives no client, no credentials, no URN and no clock" (1.3) describes what the
engine hands it. In version 1 it does not describe what the function could reach.

**The stronger option, for a later version.** A separate runner would give "no store, no
credentials, no network" by construction rather than by review:
- its own Deployment;
- no service-account token and no Secrets;
- a read-only file system;
- a network policy that refuses all egress.

The engine would send it totals and receive outputs. That costs:
- one more network hop on every run, first question and re-run alike. perf's section 11 is where
  its time would be measured against the direct path's 2-second budget (10.8, decision 6);
- one more Deployment to roll with every overlay commit;
- serialising Decimals across the hop.

A child process inside the engine's pod would be cheaper. But the pod's network and file system
are shared, so it would not give the same guarantee.

### 1.7 Labels on every parameter and every declared value, from step 1

(fin. Asked by the architect, via Chris, 2026-12-04: "Add labels to parameter and value
declarations, for step 1.")

**Why step 1.** Step 1 draws a finished answer's settings, read-only, with where each came from
(10.9). A panel that shows `program_id: NTL-HARBOR` shows the code's words, not the person's. So
the labels must be declared before step 1, not added in step 2 with the controls.

**What exists today** (read at `4aa4648a`). A slot declaration
(`agent_fleet/utils/slot_declarations.py`, about line 190) carries `name`, `kind`, `type`,
`required`, an optional `referent`, `values` and `default`. It carries no label. Nor does a value:
the period list `with_live_vocabularies` attaches is a list of bare strings. The only labels a row
declares today are for the menu (`example_ask`, `group_label`) and a walk's two ends
(`render.walk_labels`).

#### 1.7.1 A parameter's label

- **Every parameter declares `label` on its row** (1.2), or takes its class's label.
  - A parameter whose `refers_to` is a class (18.2) and which declares no `label` takes the class's
    `rdfs:label` from the loaded ontology. The finance classes carry one today: "Program",
    "Control Account", "Fiscal Period", "Version".
  - A declared `label` wins over the class's. 5.2's "Through period" is declared, because the
    class's "Fiscal Period" doesn't say that the run reads through it.
  - A parameter declared `refers_to: value` has no class to take a label from, so it must declare
    one.
  - The platform's `group_by` and `filter` take the platform's own labels, "Group by" and
    "Filter", unless the row declares others.
- **Refused at load:** a parameter with neither a declared label nor a class label. The refusal
  names the row, the parameter and the fix, through the same loader as 18.2's refusals, so the kit
  shows it in the deployment's own CI.
- **A label is never made from a parameter's name.** Title-casing `program_id` into "Program id"
  would be a match by name in another form, and it would hide a missing declaration. That is the
  rule 18.2 applies to `refers_to`: an absent declaration is not a yes.
- **Built-ins follow the same rule.** Their labels go on their rows with their referents (18.2),
  and the refusal can't be switched on until every built-in row declares one or refers to a
  class.

#### 1.7.2 A value's label

What a value's label is depends on where its list of values is declared.

| the values come from | the value's label | declared where |
| --- | --- | --- |
| a `choice` parameter's declared list | declared with each value: `values: [{value, label}]`. **Required**: a `choice` is new, so nothing older breaks | the measure row |
| the contract's `version_dimension.values` | declared with each value, `{value: REV-A, label: "Revision A"}`. A bare string still loads, and is its own label | the contract |
| a dimension column, the scope included | the contract's `label_column` for that dimension (1.5), read from the same rows. If none is named, the value is its own label | the contract |
| the calendar's periods | the period's `label` in the calendar, which is already its value ("FY27-M03") | the calendar |
| a `decimal`, `integer` or `boolean` parameter | none. The parameter's label and the value are shown | – |

- **The scope's label column already exists.** The contract's `program_name` role names the column
  that labels the program (`prog_label` in the sample), so it serves as the scope's
  `label_column`. Nothing new is declared for it.
- **A `label_column` must be determined by its dimension column,** in the contract's
  `dependencies` (the sample already says `prog_code` determines `prog_label`). Otherwise two rows
  could give one value two labels. The contract loader refuses a `label_column` that no dependency
  says is determined by its dimension.
- **A value label is read from the person's authorised rows,** in the same read as the values
  (1.5). It is never looked up anywhere else, so a label is shown only to someone who can already
  see the value. For a value whose class carries an instance grant (18.4), the label is filtered
  with the value.
- **A label is text to show, and never matched.** The server checks a re-run's values, never their
  labels (3.4), so two values may share a label without either being reachable through the other.
  A spoken value is checked against the authorised values and their labels exactly (18.5), and a
  label that matches two values is refused as ambiguous and the card shows the list.

#### 1.7.3 What step 1 stores and draws

The stored settings (10.11) gain two fields beside `name`, `label`, `kind`, `value` and `source`:
- **`value_label`**: the label of the value the run used. For `kind: many` it is a list beside
  `value`. For a filter, each dimension carries its `label`, and each value its own label.
- **`referent`**, for a parameter that refers to a class (17.4.5, 18.2).

*(Lane 1, 2026-12-04: stored as `resolved_intent.settings`, `{param: {value, source, kind, label?,
value_label?, referent?}}`, beside the resolver's `slot_resolution`, which is unchanged; 17.7.)*

They are stored with the answer because they are what the run used and showed. The answer's table
already shows the same labels, from the same read. They are not options: options are still read
when the card is drawn, never stored (10.11). The field names are proposals, for Lane 1 and cortex
to agree, as the rest of 10.6 is. 5.2's payload 1 shows them.

*(fin, 2026-12-04: cortex points out that the block must be served on `GET /answers/{id}/body`,
which today returns `{id, rendered_output, routing, resolved_intent}`, or it never reaches the
card. Lane 1 to say whether it sits inside `resolved_intent` or beside it (17.7).)* *(Lane 1: step 1 stores the settings
in `resolved_intent.settings`, and step 2's `controls` go beside `resolved_intent`; 17.7.)*

**Tests for step 1**, each with a control:

| rule | the test removes it and expects red | the control |
| --- | --- | --- |
| a parameter with no label and no class is refused at load | the loader makes a label from the parameter's name | the same row with the label declared, which loads |
| a class parameter with no declared label takes the class's label | the class label not read | a declared label, which wins over the class's |
| a `choice` value with no label is refused | the loader takes the value as its label | the same list with labels, which loads |
| a `label_column` not determined by its dimension is refused | the dependency check removed | a column the contract says is determined, which loads |
| a value label comes from the person's authorised read | the label read from an unscoped lookup | a person who may see the value, who is shown its label |
| step 1 stores the label of the value the run used | `value_label` left out of the stored settings | a re-read of the stored answer, which shows the same label as the table |
| a refused canvas card shows the value as the bar holds it, and never looks up its own label for it (gov) | the card looks the refused value's label up through its own read | a card that applied the value, which shows the label from its authorised read |

The fifth is a need-to-know rule, so it is also a row of 3.4's table.

## 2. History: what the algorithms directory was for

(fin.)

**It was built so that a deployment could bring its own algorithms.** The directory is
`agent_fleet/finance_agent/measure_modules/`. Moving the finance algorithms there was the first
step of ADR-0053, "Measure modules: computation as a declared, versioned, pluggable unit". A
customer's method was one of the cases that ADR set out to make possible.

- **The ADR.** It was drafted on 2026-09-11 (`92901aed`), revised after review the same day
  (`2024d655`), and accepted the same day as ruling **R-017**: "registry per-deployment, selection
  per-program; external modules under sha-pinned resolution". Its reasons:
  - The three EAC methods were inline branches in one function, so a fourth method meant editing
    that function.
  - A customer's method could not be represented at all.
  - Nothing said which version of "CPI" produced a figure.
- **What R-017 decided for this note.** Its section 2 reads: "A customer module MAY live outside
  the platform repo — on the condition that makes it a ruling." The condition has two parts:
  - the row carries the module's sha;
  - the purity and resolution checks run against the customer's package at registration, and the
    boot check refuses a module that fails them.
- **The extractions.** Six algorithms were moved into the directory between 2026-09-12 and
  2026-09-15 on `lane/91`, each in two separate steps, behaviour first and Decimal second. The
  first was `7360138a` (the variance-driver ranking), and the last was `4378043e` (the funding
  grid). The EAC methods became declared rows in `6f188581` (`policy/measures/`).
- **PR: none.** Lanes then merged straight into master, and no PR carries this work.
  - ADR-0053 and the first extraction reached master in merge `5856674a`, 2026-09-12: "Merge
    lane/91 into master: the cost price walk, ADR-0053 steps 1-2, and the pairs principle".
  - The last extraction and the method rows reached master in merge `5f8c25bf`, 2026-09-26.
- **What followed, by PR:**
  - **#513** (merged 2026-11-23): a measure added by declaration alone, with no engine code.
    This is the row-and-module check of 1.1.
  - **#522** (merged 2026-11-24): the series-operations proposal. Its ruling (architect,
    2026-11-23) is "yes, a closed set of operations chosen by a row satisfies the ADR".

**What was never built is the half of R-017 this note needs:** loading a module from outside this
repository, pinned by sha, checked at registration. The directory, the module checks and the
`module_sha256` on every answer are the half that was built. This note proposes building the other
half, with the delivery that Lane 1's sections 7 and 8 describe.

**One line this note keeps from #522.** #522 drew a line between a row and code: a row may only
choose among a closed set of operations, and anything outside that set is a reviewed module
version. Under this proposal, a deployment's algorithms sit on the module side of that line. They
are code, reviewed and pinned in the deployment's repository, and checked by the test kit. A row
still never carries a formula, and nothing a person types becomes code.

## 3. Group by any declared dimensions

(fin.)

### 3.1 Today

- **A flow row groups along one declared path**, `inputs.dataset.levels`, cut at a `depth`.
- **A variance-candidates row groups at one level**, set per program in the selection file.
- **The built-in `fin_variance_drivers` takes `level`**, which is `control_account` or
  `work_package`.
- **Extra keys** (grain columns that are not a level, the period or the version) can only be summed
  away, never grouped by.
- **The contract may declare `dimensions`, but no row groups by them.**
- **Filters are fixed:** the program (the scope), the version, and the period.

So a person can't ask "by cost element", or "by control account and cost element", or "only
labour". In the guide's own sample, `cost_elem` is an extra key and can't be grouped by.

### 3.2 The proposal: the platform does the grouping, for built-ins and overlays alike

On every run, in this order:

1. **Read the authorised rows.** This is unchanged: read as the person, at the program scope, the
   version and the period range, and keep only the declared columns (1.3).
   **If any input the measure reads is refused or unavailable for this person, the run is refused
   whole.** It never totals what remains, which would give a plausible but wrong figure (gov's
   review, item 8).
2. **Check every control value** against what this read declares and holds (3.4). An unknown
   parameter or value is refused, never ignored.
3. **Filter.** Each filter is "dimension is one of these values". Filters on different dimensions
   all apply (AND).
4. **Group** by the ordered `group_by` list. An empty list means one group: the total.
5. **Total each role within each group,** but only where the contract says that role is additive
   over every grain column the group collapses. `additive_over` already says this per column, so
   the contract already holds the rule. A role that isn't additive over a collapsed column refuses
   that grouping, and the refusal names the role and the column.
6. **Call the function** once per group (`per_group`), or once per group with its periods
   (`over_periods`).
7. **Check the outputs** against the declaration, then attach the group's key, evidence and drill.

**Built-ins use the same path.** A state row's function already takes one Decimal per keyword,
which is a `per_group` function, so CPI, SPI, CV, SV, TCPI and VAC by any dimension need no new
algorithm. Only their rows gain `group_by` and `filter`. Variance candidates and flow keep their own
shapes, and gain `filter` where it fits.

### 3.3 Which dimensions are "declared"

A dimension can be grouped by or filtered on if it is one of:

- a `hierarchy` level;
- a column listed in the contract's `dimensions`;
- an extra key;
- the period or the version.

Nothing else can be. A column the contract doesn't name as a dimension is never read for grouping
(1.3). So a deployment that wants an attribute hidden leaves it out of `dimensions`, and nothing in
this design can reach it. Each declared dimension also says what it refers to, an ontology class or a
plain attribute, and what that means for need-to-know is section 18.

**Several at once.** `group_by` is an ordered list, up to the parameter's `max`. The order is the
order of the columns on a table, and of the axes on a chart (cortex's 10.4).

**Grouping by the period** gives a series, so a line chart is a presentation of the same measure
rather than another row. For `over_periods` functions the period is always the inner axis.

### 3.4 What stops a control from widening what a person sees (gov 12.2)

- **The program scope is applied in the read, before any grouping**, as it is today. No control
  reaches it. Changing the subject is a new read with its own grant check, and it is offered only
  where the server serves that person's choices (ruled, 10.8).
- **A filter value must be among the values in this person's authorised read.** A value that
  doesn't exist and a value the person can't see get the same refusal, "not one of the values you
  can choose", so the refusal can't be used to probe for values.
- **Another person's answer looks like no answer.** A re-run or an options read `of` an answer the
  caller does not own gets the same refusal as an id that does not exist, so neither can be used to
  probe for answers.
- **A re-run body that names a measure or a verb is refused, not ignored,** like a `message` or an
  `askable_pick` sent alongside (10.6.2). The measure comes only from the stored answer.
- **The search route for long lists** (Lane 1's section 9) is written to three rules:
  - it searches only this person's authorised values;
  - it returns no count or hint of values the person cannot see;
  - an absent value and an unseen value get the same reply.
- **The options are worked out when the card is read, never stored with the answer** (ruled,
  10.11). They come from a read made for this person at that time, so a value whose grant has been
  withdrawn is no longer offered. That read only decides what is offered and never authorises:
  the re-run checks every value again in full (3.2, step 2).
- **Inference by aggregation.** Today a grant covers a whole asset, within the program scope.
  Inside a granted asset, every declared dimension and its rows are already visible to the person
  through drill, so grouping or filtering reveals nothing they couldn't already open.
  **This claim is sealed, not assumed** (gov's review, item 5): for each dimension that `group_by`
  or `filter` accepts, the same person's drill rows for the same answer carry that dimension. A
  dimension that fails the test is not covered by this argument.
  - The risk would come from a hidden attribute. That is handled by 3.3: an undeclared column is
    never read.
  - **Small cells.** Suppressing them adds nothing while drill shows the rows themselves. If a
    deployment ever has rows a person may total but not open, it needs a column-level or row-level
    grant, which doesn't exist today. That would be its own design, and section 15 lists it.

**The tests gov asks for**, each paired with a control:

| rule | the test removes it and expects red | the control |
| --- | --- | --- |
| scope before grouping | the program filter applied after grouping | the same query by a person granted both programs, which must still differ from the cross-program total |
| filter value checked | the value check removed | a value in the person's read, which must still answer |
| unknown parameter refused | unknown keys ignored | a known parameter, which must answer |
| undeclared column unreadable | the projection keeps every column | grouping by a declared dimension, which must answer |
| same refusal for absent and unseen | the two messages differ | – (compared with each other) |
| every grouped or filtered dimension is in drill | a dimension accepted by `group_by` but absent from the same person's drill rows | a dimension present in both, which must pass |
| a grant withdrawn within one token is honoured at once | engine-fin's check answered from a cache. Within one token, a grant is withdrawn between the answer and the re-run; the re-run must be refused, and the options read must stop offering the value | the same two calls with no withdrawal, which both answer |
| another person's answer looks absent | the ownership refusal differs from the not-found refusal, for both the re-run and the options read | the caller's own answer, which must answer |
| a measure or verb in a re-run body is refused | `measure` or `verb` in the body ignored | the same body without them, which must answer |
| an overlay keeps nothing between calls | the kit property removed (4.1, step 4) | a function with a memo keyed on the parameters, which must fail the property |
| a failed overlay logs its type, not its message | the exception's message logged | an overlay that raises with a value in its message: the value is absent from the log, and the type is present |
| a read refused in part refuses the run | the run totals what remains | the same run with every input granted, which must answer |
| in a `deny` deployment, an unreleased attribute is not offered, with the same refusal as an undeclared dimension (gov, 18.4) | the release check removed | the same dimension released, which is offered |
| a value's label is read from the person's authorised rows (1.7.2) | the label read from an unscoped lookup | a person who may see the value, who is shown its label |
| an input refused or unavailable for this person on a canvas re-run gives `value_refused` and no figures, never `measure_refused` (17.7; gov) | the input refusal mapped to `measure_refused`, which keeps the figures | the same re-run with every input granted, which gives `applied` |
| a refused canvas card's payload is the same for an absent value and an unseen one (17.7, (2); gov) | the payload, or the card's outcome, differs between the two | a value refused by a different check (a type, a declared list, the measure), whose payload may differ |
| a refusal that keeps the figures (`measure_refused`) is given only after this person's checks have passed: 3.4's value checks and 3.2 step 1's read (gov, 4.3.1) | a full pool, or a changed module hash, checked before the person's read, so a withdrawn grant comes out as `measure_refused` | the same full pool, or changed hash, with the grant in place, which gives `measure_refused` |

## 4. The test kit, and what a person sees when an overlay fails

(fin.)

### 4.1 The kit

The kit is a Python package that this repository publishes, versioned with the overlay interface
(1.4). A deployment adds it as a development dependency in its own repository and runs it in its
own CI before it pins a commit for deployment. **The kit runs the engine's own loader and runner
code at the pinned platform version**, so "passes the kit" and "loads in the engine" are the same
check, not two.

`measure-kit check <repo>` runs, in order:

1. **Load.** Every contract, calendar, selection row and measure row in the repository, with the
   same loader and the same refusals the engine uses at start (the guide's section 10).
2. **Module checks.** For every module a row names, check that:
   - its imports are from the allowed list (section 13 settles that list);
   - its `VERSION` and `INTERFACE` match the row;
   - its signature fits the form;
   - every declared output is returned.
3. **Transcription cases.** Each function ships a cases file of inputs and expected outputs,
   written by hand from the clause in `derived_from` (ADR-0053 §2a). The kit runs every case. A
   function with no cases is refused, since a figure whose formula nobody checked is the sign-flip
   case §2a was written for.
4. **Properties.** On the kit's synthetic rows and on the repository's own sample rows, if it
   ships any:
   - Running twice, and running on shuffled rows, gives the same outputs.
   - For every output declared `additive`, the groups sum to the total.
   - Filtering then grouping equals grouping and keeping the filtered groups.
   - The function never sees a column outside its declared roles.
   - **It keeps nothing between calls.** Two different row sets with the same parameters, run
     interleaved: each output must follow its own input. The kit's own control is a function with a
     memo keyed on the parameters, which must fail this property, so the property is known to fire.
5. **Mutants.** For each function, the kit swaps operands, drops a term and flips a comparison, and
   reports which cases each change failed. A change that no case catches is reported by name, as a
   warning in this version of the kit. Whether it should fail the run is asked in 14.2.
6. **Report.** It writes `measure-kit-report.json`, holding:
   - the repository commit;
   - the kit and interface versions;
   - a hash of every module and every cases file;
   - the result of each step.

   The engine reads this report at start (Lane 1, section 8). A report for a different commit, or
   with any step failed, refuses the overlay.

The kit ships the guide's synthetic sample contract and rows, so a deployment's team can write and
test an algorithm before it connects any real data.

### 4.2 What a person sees when an overlay fails

| when | what happens | what the person sees |
| --- | --- | --- |
| at start: the commit, the interface version, the report or a module check doesn't match | the engine refuses the overlay. Lane 1 recommends that the whole engine refuses to start (8.2); that is asked in 14.2, item 5 | the new pin never serves: the pod at the previous pin keeps serving (8.2), so the measure isn't on the menu, or stays at its previous version. An administrator sees the reason in the log, naming the file and the check. |
| at run time: the function raises an error, exceeds its time limit, or returns an undeclared key, a missing key or a wrong type | the run is refused whole | a refusal card: "*Cost performance* (1.0.0) could not be computed for these settings. Nothing from it is shown." With the trace id. **Never a partial table, and never the unchecked output.** |
| on a re-run from a control | the same refusal | the previous result stays, labelled "still showing the previous settings", with the reason beside the control (cortex's 10.5) |
| a control value is refused (3.4) | nothing runs | the reason beside the control, and the previous result stays |

Every refusal is logged with:
- the measure, its version and its `module_sha256`;
- the commit;
- the step that refused;
- the person's trace id;
- for an exception, its type, **never its message.** The message is text the overlay's author wrote,
  and it can carry values, for example `raise ValueError(f"bad {totals}")`.

The rows and the computed values are never logged, and 3.4's table holds a test for the message.

**How a time limit stops a function already running in the engine's process** is saf's to settle
(section 13). Until then, "exceeds its time limit" above names a refusal without a mechanism.
*(fin, 2026-12-04: the values are proposed in 4.3.)*

### 4.3 Proposed limits for a running overlay function (fin, for saf and perf)

(fin, 2026-12-04. The architect: "The time limit and memory bound for a running overlay function are
open; propose values in the note." These are proposals. saf settles the mechanism (13.7), and perf's
section 11 says whether the time values fit.) *(Revised twice: at perf's review, below, and at
saf's answer, 4.3.1, which is the current proposal where they differ.)*

**Time.** The direct path's budget is about 2 seconds for the whole re-run (decision 6). The function
is arithmetic over totals that the platform has already read and summed, so it should be the
smallest part of that.

*(fin, 2026-12-04, revised at perf's review, relayed by Lane 1. fin's first values were 250 ms a
run, 50 ms a call and 5 ms a kit case. perf showed they didn't fit together: over 2,000 groups,
250 ms leaves 125 µs a call, so a function passing the kit at 4.9 ms a case would be refused at
51 groups; the kit timed on another machine than the pod; and 50 ms a call would bite only below
5 groups. The limits below are derived from one another, so the kit refuses exactly what a run
would.)*

| limit | proposed value | how it is held in version 1 |
| --- | --- | --- |
| all of one run's calls to the function together | **250 ms on the engine pod**, until section 11 says how much of the 2 s budget the rest of the direct path already uses | the platform calls the function once per group (3.2, step 6), reads the clock between calls, and refuses the run whole once the total passes the limit (4.2). This also catches one slow call, as soon as it returns, so there is no separate limit per call. A call that never returns can't be stopped from inside the process in version 1: that is saf's mechanism to settle (13.7) |
| groups in one run | **2,000** (also under Memory, below) | refused before the function is called |
| time per group, on the pod | the run limit divided by the group cap: **125 µs** | not checked on its own. It is what the kit checks for, below |
| one case in the kit | **no slower than 10 times the reference built-in** on the same machine, in the same run of the kit | the kit times every transcription case, and times a reference built-in (the platform's own cost-performance arithmetic, 1.2) on the same inputs. A ratio, not a time, so it holds on any machine. The 10 is a placeholder until perf's (a) and (d) below set it so that a passing function stays under 125 µs a group on the pod |

**What sets the numbers** (perf's list, on the same engine pod):
- (a) the time per group of a built-in the engine already ships: the floor, and the reference
  the kit's ratio is measured against;
- (b) the group counts of real measures under real filters, which say whether 2,000 is the right
  cap;
- (c) the platform's own cost per call with an empty function, which comes off the 125 µs;
- (d) one kit case timed on the dev box and on the pod, which checks the ratio holds across the
  two.

Section 11, after the roll, gives how much of the 2 s is already used, and the run limit is set
against it.

**Memory.** Nothing in the engine can bound one function's memory while it runs in the engine's
process: the pod's own limit is the only bound, and passing it restarts the engine for everyone it
serves. **So version 1 has no memory bound on a function.** The proposed bound is **256 MiB for one
run's calls**, and only the separate runner (1.6) can hold it, as an operating-system limit on its
own process. perf measures it against the engine pod's limit before it is promised.

Until then, version 1 bounds what the function is handed and what it returns. **These are bounds on
size, not on memory.** The cap on groups is the proxy, and it assumes that one group's input is at
most the declared roles' totals for each of its periods: for example, 10 roles over 60 periods, at
roughly 100 bytes a decimal, is about 60 KB a group, so about 120 MB for 2,000 groups held by the
platform at once. A group-by over a single period is about 1 KB a group. These figures are
estimates, not measured; perf measures them.

| limit | proposed value | why |
| --- | --- | --- |
| groups in one run | **2,000** | a table or chart of more groups can't be read on a card. Past it, the run is refused before the function is called, with "too many groups for one card: add a filter or group by fewer dimensions" |
| periods in one `over_periods` call | the calendar's length, which the contract already bounds | the function is handed one group's periods, never the frame |
| what a call returns | the declared outputs only, one value each (1.2) | an undeclared key refuses the answer, so a call can't return a large structure |

What a function allocates inside one call is bounded only by the pod. That is the same trust as the
rest of 1.6, and the separate runner in 1.6 would bound it by construction.

#### 4.3.1 After saf's answer (fin, 2026-12-04)

saf's answer is 4.4, word for word. It was written against fin's first values (as at `526aaa74`), so
this part sets it against the revision above. **Where this part and the tables above differ, this
part is the current proposal.** Every figure below is saf's, from the dev box, not the pod.

| item | in 4.3 above | now | why |
| --- | --- | --- | --- |
| groups in one run, `per_group` | 2,000 | **2,000** | saf's totals-only stand-ins took 3.61 and 4.34 ms over 2,000 groups |
| groups in one run, `over_periods` | 2,000 | **500** | a cumulative-sized stand-in over 120 periods took 209.66 ms over 2,000 groups, 84% of the run limit before any pod factor, and saf judges the pod could read 300 to 420 ms. 500 groups is about 52 ms on the dev box. 500 is saf's example, and perf's (b) sets it |
| the run limit | 250 ms, clock read between calls | **250 ms, held by one deadline wait around the whole run**, with the clock also read between calls and after the last call | saf measured the wait at 1.82 ms around a run against 103.53 ms around each call |
| one call | dropped at perf's review | **stays dropped** | saf agreed with 50 ms only as a check after the call returns. With the deadline around the run, a slow call is abandoned at about the run limit anyway, and perf showed 50 ms would add something only below 5 groups. saf's test 2 goes with it |
| one case in the kit | 10 times the reference built-in | **unchanged** | saf agreed with 5 ms as a CI check. The ratio is the same check, and holds on any machine |
| overlay runs at once, per engine pod | not capped | **4**. A fifth waits in arrival order, and is refused `overlay_busy` only if it can't start within the rest of the direct path's 2 s | saf: the pod's 512Mi is the real memory bound, and nothing caps how many runs share it. 4 is fin's judgement, for perf to measure against the pod |

*(fin, 2026-12-06. Read from the code at `b01e690f` by Lane 1, building step 2; not yet measured, and slice 3's PR pins it with a test. A direct-path pick takes no admission reservation and no answer slot. It agrees with 11.8, where perf's run at N=7 met no "busy" refusal. So the deployment's answer limits (`answerLimit`, `queueMax`) don't bound a burst of picks, and all of a burst runs at once. perf's consequence: once overlays are built, the cap of 4 in the last row is the only bound on a burst of overlay picks on one pod. It isn't built yet, and built-in measures have no bound. Whether admission should be measured with the fallback rows is perf's question for Chris, once the burst is approved.)*

**What "refused" means while a call is still running** (saf, 4.4, section 3). The deadline wait
abandons the run and refuses it. It does not stop the call: the thread runs on, holding its memory,
until the call ends. A long native call holds the rest of the engine back for its whole length
(597.7 ms in saf's take). Only the separate runner (1.6) can stop a call, so "refused" in version 1
means "the person is answered at about the run limit, or late by one GIL-holding native call", not
"the work stopped". 4.2 and 1.6 already
say the trust is the pinned, reviewed commit, and this is part of that trust. *(saf, after 4.3.1 was
first written: "about the run limit" holds when the call is pure Python or releases the GIL. A native
call that holds the GIL kept another thread from running for 597.7 ms on the dev box, so the deadline
wait wakes late by up to that call's length. That is inferred from the gap figure; no deadline wait
against such a call was measured.)*

**An abandoned run keeps its slot** (saf, after 4.3.1 was first written). A run refused at the
deadline holds its place among the 4 until its call actually returns. If the slot were freed at
refusal, abandoned threads would pile up past 4, each running on and holding its memory, and the cap
would bound neither memory nor cpu. The cost, stated: four runaway calls make every overlay run on
that pod `overlay_busy` until they end or the pod restarts. Only the separate runner (1.6) fixes that.

**Refused whole, as 4.2 says, holds on two conditions** (saf), each a test in 4.4's section 6:
- no group's output is shown, stored or cached until every group has passed every check;
- the clock is read after the last call too, so the last call can't overrun unseen.

**Which outcome each refusal is on a canvas** (17.7). gov's rule is that `measure_refused`, which
keeps the old figures, is only for a check that reads nothing about the person, and any doubt is
`value_refused`.
- `overlay_busy` depends on other people's load, not this person's rows: `measure_refused`.
- `overlay_input_too_large` counts the groups in this person's authorised rows, and
  `overlay_time_limit` depends on that count: by the doubt rule, both are `value_refused`.

*(gov, 2026-12-04, PR comment on `85064443`: confirmed, on one condition.)* The condition applies to
every cause of `measure_refused`, not only `overlay_busy`. A refusal that keeps the figures is given
only after this person's checks have passed: 3.4's value checks and 3.2 step 1's read. Otherwise a
full pool or a changed module hash, if checked first, would keep figures for a person whose grant has
been withdrawn. So either the person's checks run first, or a refusal that comes before them is
`value_refused`. It is a new row of 3.4's table. gov adds that the two `value_refused` causes may be
worded differently from a refused value, because the group count is about rows the person can already
see.

**An abandoned call's late return goes nowhere** (gov's ask). A call refused at the deadline runs on
(above), and what it returns, or raises, can carry the person's figures. So:
- it is never shown, stored or cached;
- it is never handed to the next run in that slot, whoever that run is for;
- an exception is logged by its type and step only, as for a call that fails in time (4.2).

**The canvas and `overlay_busy`.** A canvas change runs one re-run per card (17.7, (4)). With 4 at
once, a seven-card change runs four, and three wait about one run limit. Lane 1's "one canvas
change is never refused by its own queue" holds while the wait fits in the 2 s, which it does at
250 ms a run, so long as the four running end at the deadline. Abandoned runs don't (above), so
while any are running the wait can be longer than that. perf measures this with section 11.

*(perf, 2026-12-04, read from the chart, not measured: today the answer queue binds first. Every pick
goes through the answer service's admission, which the sandbox sets to 2 running and 4 queued. So
seven cards run two, queue four, and the seventh is refused "busy" by the answer queue before
`overlay_busy` could matter. The overlay cap is the queue a canvas change meets only once one of two
things is built: (i) one canvas change takes one answer slot for all its cards, or (ii) a direct-path
re-run takes no answer slot (Lane 1's proposal in 17.7, (4)). perf will say which, after its burst of
4, 5 and 7 picks at once. The burst measures today's admission and how the engine pod's 500m cpu is
shared among picks; no overlay exists yet to measure. perf's (b) reads the over_periods-shaped
measures' group counts from the 0.4.96 run, on the sample dataset, so they set a floor for 500, not a
deployment's figure.)*

**Step names** (saf, judgement): `overlay_time_limit`, `overlay_busy`, `overlay_input_too_large`.
8.5 gives each its outcome and status code, which agree with the outcomes above, and adds
`measure_gone`, `input_refused`, `measure_changed`, `overlay_failed` and `overlay_output_invalid`.

**Tests.** 4.4's section 6, with three changes:
- test 2 goes, with the per-call limit;
- test 6 runs once for each call kind, at 2,001 `per_group` groups and 501 `over_periods` groups;
- test 9 asserts that a fifth run waits, and is refused only after its wait;
- a new test (saf's): a call blocked on an event the test controls, refused at the deadline. While
  the event is unset, the slot is still held: a fifth run waits, and is refused `overlay_busy` after its
  wait. Then the event is set, the call returns, and the slot is free: a new run starts. The mutant
  frees the slot at refusal, and fails exactly the held-while-unset assertion;
- gov's extension of that test: set the event after a second run has taken the slot, with the
  abandoned call returning a marked value. The second run's output follows its own input, and the
  marked value appears nowhere: not in the response, the stored answer or the log. The mutant hands a
  late result to the slot's next run; the control is the same two runs with no abandoned call. A
  second case: the late call raises with the marked value in its message. The value is absent from
  the log, and the type is present.

Test 10's ceiling is written beside the measured figure once perf has measured it on the pod.

### 4.4 saf's answer to 4.3

(saf's packet of 2026-12-04, placed by Lane 1, word for word from its title to its end. Only the
heading levels are changed. It answers 4.3 as at `526aaa74`; 4.3.1 sets it against the revision.)

#### saf's answer to 4.3, value by value

Every figure below is from the dev box at full cpu, not the engine pod (cpu 500m, memory 512Mi, one replica: read from values.yaml). Next to every time, "dev box, not the pod". I did not measure the pod and I give no pod figure. Where I scale for the pod, it is a judgement and is marked so.

##### 0. What my figures are, and are not

- My earlier figures (bounds take) are today's built-ins run over row-level inputs up to the 100,000-row cap. 4.3's overlay is a different input: called once per group on totals the platform already summed. Those earlier figures do not describe an overlay. In particular variance_candidates at 3.79 s and 167.28 MiB (100,000 rows, dev box) is a reference for what a built-in costs at the row cap, NOT an overlay figure. The earlier values I proposed (10 s, 200 MiB) are withdrawn.
- For this answer I ran one new take with built-ins as stand-ins in the 4.3 shape: one call per group, clock read between calls, 2,000 groups. per_group stand-ins are tcpi_bac and vac_cpi (state-row shape). over_periods stand-ins are ev_series.cumulative and eac_trend on 120 periods per group. These are stand-ins for the size and shape of the call, not fin's overlay code. An overlay that does more work per group than cumulative will cost more.
- Process note: my first (bounds) take's pass ("1 passed in 80.65s") was read from the log, not from rc, because its run.sh masked the exit code with `| tail`. A run-shape take of mine was voided for the same reason plus a harness unpack bug; nothing from it is cited. Both run.sh files now exit with pytest's own code.

##### 1. What I read versus what I ran

Read (code): every route that runs a measure function is a plain sync `def` (run_measure main.py:2029, package_export :2449, cdrl_export :2699), so FastAPI runs it in a worker thread (pool size about 40 is inferred, not read). Existing bounds: FIN_ASSET_MAX_ROWS default 100,000 (asset_inputs.py:69-70), refused 422 asset_too_large (main.py:1560-1564). The loader's import check is an ast scan of import statements only (measured earlier).

Ran (the take): the lock line is below. Figures in section 2 to 4.

Take and release lines, quoted:

    2026-12-04T04:59:47Z invincible-agent/lane/saf take 01796360084089982700-25952 expect=90s stop=270s waited=303s what="per-group call loop and thread wait facts"
    2026-12-04T05:00:16Z invincible-agent/lane/saf release 01796360084089982700-25952 rc=0 ran=29s what="per-group call loop and thread wait facts"

pytest line in the same log: "1 passed in 26.60s". rc=0 is now pytest's own code.

Results (dev box, not the pod; best of 3; heap peak is tracemalloc over inputs and retained outputs, not RSS):

| stand-in, 2,000 groups | total | per call avg | slowest call | heap peak |
| --- | --- | --- | --- | --- |
| per_group tcpi_bac | 4.34 ms | 2.2 us | 29.0 us | 0.21 MiB |
| per_group vac_cpi | 3.61 ms | 1.8 us | 18.5 us | 0.21 MiB |
| over_periods ev_series.cumulative, 120 periods | 209.66 ms | 104.8 us | 653.0 us | 115.60 MiB |
| over_periods ev_series.eac_trend, 120 periods | 58.36 ms | 29.2 us | 225.4 us | 44.19 MiB |

Note the heap figure for the over_periods rows includes the built-ins' full series outputs retained across 2,000 groups. 4.3 says declared outputs only, one value each, so retained output would be far smaller than these; the figure does not say what a call allocates inside.

##### 2. Time

**250 ms over all of one run's calls: OPEN, leaning disagree at 2,000 groups.**
- Measured (dev box, not the pod): a cumulative-sized call over 120 periods costs 104.8 us on average, 209.66 ms for 2,000 groups, which is already 84 percent of 250 ms on the dev box. eac_trend-sized: 58.36 ms. per_group totals-only calls: under 5 ms.
- Judgement, not measured: the pod has 500m cpu. If the pod core is no faster than the dev core and is throttled, 209.66 ms could read as 300 to 420 ms. I have no pod measurement and will not claim one.
- So 250 ms and 2,000 groups are comfortable for per_group overlays and not for an over_periods overlay doing cumulative-sized work. Either the group cap is lower for over_periods (for example 500: judgement), or the total is larger, or the total is per call-kind. This is fin's and perf's choice; I do not pick.
- Whether 250 ms fits the roughly 2 s direct path is perf's, in section 11. I do not settle it.

**50 ms per call, measured after the call returns: AGREE as a post-hoc check, with one limit stated plainly.**
- Measured: slowest single call 653.0 us for cumulative-sized work. 50 ms is about 75 times that, so a correct overlay does not trip it.
- It is after the fact. It tells you a call was slow once it has returned. It cannot stop a call that does not return. See section 3.

**5 ms per kit case (kit's machine, kit times every transcription case): AGREE, as a CI check, not a runtime bound.** Our slowest stand-in call was 0.653 ms; 5 ms leaves a wide margin on the kit's machine.

##### 3. Mechanism: "a call that never returns can't be stopped from inside the process"

I agree with that sentence for the Python function itself, and here is what a thread-based watchdog can and cannot do.

Read/known (not all run by me): signals reach only the main thread, and the route runs in a worker thread; a Python thread cannot be killed from outside.

Ran (the take, dev box, not the pod):
- A worker-thread deadline wait of 50 ms on a call that blocks: outcome=refused after 61.1 ms, and the thread was STILL RUNNING afterwards (thread_still_running_after=True). So it can abandon the call and refuse; it cannot stop it. The overshoot was about 11 ms on a 50 ms limit, so a 50 ms limit is a 50-to-60 ms limit in practice.
- While an abandoned or runaway thread runs, other threads still get the GIL:
  - pure-Python busy loop (0.56 s): worst gap for another thread asked to run every 1 ms = 26.9 ms (the GIL switch interval is 5 ms; the gap was larger than it);
  - one native call, `sum(range(3*10**7))` (0.60 s): worst gap = 597.7 ms, i.e. the other thread did not run for the whole call.
  A long native call therefore starves the rest of the engine for its whole length, and a deadline wait on another thread cannot interrupt it. An abandoned thread also keeps its memory until it ends. (A runaway that never ends is an engine thread lost for ever; that is the case a separate process handles and a thread cannot.)
- Cost of the mechanism around tcpi_bac x2,000: one deadline-wait hop per call = 103.53 ms total (about 52 us per call, which is about 40 percent of the 250 ms run budget spent on the wait alone); one hop per run = 1.82 ms. So the deadline wait belongs around the whole run, not each call, with the run limit as the abandonment deadline. That gives an abandon-and-refuse at about the run limit, with the same caveat that the thread keeps running.

What this means for 50 ms per call: with the check after the call returns, a 50 ms limit is honest only as "refuse a run after the fact"; a call that takes 5 s still takes 5 s of a pod thread. With a run-level deadline wait it becomes "refuse at about the run limit plus a few ms", still with the thread running on. Neither is a stop.

**Does 4.3's between-call clock give a refusal and not a partial answer (4.2: the run is refused whole)? Only on a condition.** It does if no group's output is shown, stored or cached until every group has passed every check. Also: the clock must be read after the LAST call too (otherwise the last call can overrun unseen); and a single call can overrun by its own length before the clock is read. I read 4.2 and 4.3 and I did not read fin's code, so this is a condition on the design, not a finding about code. The test in section 6 pins it.

**Separate-process delta (no cost figure; I did not measure it):** a runner process can be killed at the deadline, can carry its own memory and cpu limit, and a runaway costs one runner restart instead of a lost engine thread and its memory. It is the only form in which "stopped" is true. I give no latency or memory cost for it.

##### 4. Memory

**"no in-process bound; instead 2,000 groups per run, one group's periods per over_periods call, declared outputs only: AGREE that no in-process bound exists; and the cap is an input and output size cap, not a memory bound.**
- Answer to Lane 1's question to fin ("is the group cap meant to be the memory bound?"): from my side, NO, it should not be called one. 2,000 groups and declared outputs (one value each) bound the size of the input and of what is kept. They do not bound what one call allocates while it runs: the output check runs after the call returns, and an abandoned thread keeps allocating. 4.3 says as much ("allocations inside one call remain bounded only by the pod"), and I agree with that sentence.
- What the take shows: the stand-in over_periods rows retained 115.60 MiB (cumulative) and 44.19 MiB (eac_trend) over 2,000 groups when outputs are full series, dev box, tracemalloc. With one value each the retained part shrinks to about the per_group rows (0.21 MiB), but the call's own transient allocation is unmeasured and unbounded by the cap.
- The real bound is the pod limit (512Mi). Against that, one run's input at 2,000 groups of 120 periods is small, but the number of runs at once is not capped by anything I read. Judgement: a cap on concurrent overlay runs, with a refusal when full, is what keeps a pod from being filled by several runs at once. This is the test in section 6 ("busy").

##### 5. Refusal and wording

4.2's card and log fields apply to all three. Step names I propose (judgement): `overlay_time_limit`, `overlay_busy`, `overlay_input_too_large`. Wording and status codes are left to Lane 1's section 8.

##### 6. A test per value (each green on a correct design, red on a mutant)

Method for each: save the test, make the mutant as a byte copy of the correct code, apply the single change, `cmp` shows they differ, run the same test on both, report the exact N-failed count. Correct design: N failed = 0. Mutant: N failed = 1 (exactly), except test 11, where it is the exact number of kit cases the mutant is called on.

1. Run limit (250 ms or its chosen value): test with a small test limit (for example 20 ms) and an overlay that sleeps; expect refusal whole. Mutant: no deadline wait / clock never read.
2. Per-call limit (50 ms): test with an overlay that returns after 2x the test limit; expect refusal after return. Mutant: the check is dropped.
3. Between-call clock refusal is whole: test with 3 groups, the second over the limit; assert the response carries NO group output. Mutant: return the groups finished so far.
4. Clock read after the last call: last group slow; expect refusal. Mutant: clock read only before each call.
5. Deadline wait wraps the run, not each call: test counts thread hops (one per run). Mutant: one hop per call (measured cost 103.53 ms vs 1.82 ms above).
6. Group cap: 2,001 groups refused before any call (assert zero calls made). Mutant: cap checked after the loop.
7. Periods per call: over-length calendar refused before the call. Mutant: no check.
8. Declared outputs only: an overlay returning an extra key or a list fails the output check. Mutant: pass extras through.
9. Busy (concurrent overlay runs capped): N+1th concurrent run refused. Mutant: no cap.
10. Heap seal: tracemalloc peak over a maximal run (2,000 groups x 120 periods) under a stated ceiling, with the ceiling written beside the measured figure. Mutant: an overlay that keeps a copy of its input per group.
11. Kit 5 ms per case: every transcription case timed in the kit; green with the correct overlay. Mutant: an overlay that sleeps 10 ms, expect exactly the cases it is called on to fail.

##### 7. What I did not do

I did not read fin's overlay code, did not measure the pod, did not measure a separate process, and did not run any of the section 6 tests (they are specified, not run). No packet placed, no push, no comment.

---
Placed by the main session, 2026-12-04, from saf's draft 531543b6. Two corrections: in section 3, "half the 250 ms run budget" now reads "about 40 percent" (103.53 / 250); in section 6, the N-failed rule names test 11's count. The draft's status line was removed. Figures were checked against the take's results.txt.

## 5. One worked example, end to end

(fin, with cortex's card.)

**The data.** The real-dataset guide's sample, section 7:
- the program "Notional Harbor Works" (`NTL-HARBOR`);
- two control accounts, `CAM-HULL` and `CAM-FITOUT`;
- three charge codes;
- periods `FY27-M01` to `FY27-M04`;
- plan versions `REV-A` and `REV-B`;
- two cost elements, `LABOR` and `MATL`.

The measure is the `cost_performance_by` row and function from 1.2. Every figure below is computed
from those 48 rows. The overall cost variance, −12,600.00, is the figure the guide's own test
checks.

The field names below are the proposals of 10.6. Lane 1 and cortex agree the final names (ruled,
10.11). The layout is what this example shows.

### 5.1 The question, once, in words

> How is Notional Harbor Works doing on cost, by control account, through FY27-M04?

This is the one step that pays for the model, to choose the measure and read the settings from the
words. The engine then:
1. reads the authorised rows as the person;
2. groups by `cam_code` (3.2);
3. calls the function once per control account, and once for the total.

### 5.2 The first answer

| Control account | Cost variance | CPI | Below floor |
| --- | ---: | ---: | --- |
| CAM-FITOUT | −2,100.00 | 0.953 | no |
| CAM-HULL | −10,500.00 | 0.926 | no |
| **Total** | **−12,600.00** | **0.932** | no |

The total row is the function called on the ungrouped totals. For the additive output, cost
variance, it equals the sum of the groups; the kit checks that (4.1, step 4). CPI is not additive,
so its total is not an average of the rows.

**Payload 1: what the stored answer keeps.** These are the settings the run used. Per the ruling,
it holds no options (10.11).

```json
"controls": {
  "of": "<answer 1>",
  "measure": "fin_cost_performance_by",
  "measure_version": "1.0.0",
  "params": [
    { "name": "program_id", "label": "Program", "kind": "one",
      "referent": "http://invincible-agent/fin#Program",
      "value": "NTL-HARBOR", "value_label": "Notional Harbor Works", "source": "spoken" },
    { "name": "period", "label": "Through period", "kind": "one",
      "referent": "http://invincible-agent/fin#FiscalPeriod",
      "value": "FY27-M04", "value_label": "FY27-M04", "source": "spoken" },
    { "name": "version", "label": "Plan version", "kind": "one",
      "referent": "http://invincible-agent/fin#Version",
      "value": "REV-A", "value_label": "REV-A", "source": "default" },
    { "name": "group_by", "label": "Group by", "kind": "many",
      "value": ["cam_code"], "value_label": ["Control account"], "source": "spoken" },
    { "name": "filter", "label": "Filter", "kind": "filter",
      "value": [], "source": "default" },
    { "name": "floor", "label": "CPI floor", "kind": "number",
      "value": "0.90", "source": "default" }
  ],
  "rerun": "allowed"
}
```

*(fin, 2026-12-04: `referent` (18.2, 17.4.5) and `value_label` (1.7.3) added. Both are stored from
step 1. A plain attribute, and the floor, carry no `referent`.)*

**Payload 2: the options, read when the card is drawn.** This is a separate read, made for this
person at that moment and keyed by the stored answer: "what may I choose for answer 1". Lane 1
names the route in section 9.

```json
{
  "of": "<answer 1>",
  "params": [
    { "name": "program_id", "options": [{ "value": "NTL-HARBOR", "label": "Notional Harbor Works" }] },
    { "name": "period", "options": [{ "value": "FY27-M01" }, { "value": "FY27-M02" },
                                    { "value": "FY27-M03" }, { "value": "FY27-M04" }] },
    { "name": "version", "options": [{ "value": "REV-A" }, { "value": "REV-B" }] },
    { "name": "group_by", "ordered": true, "max": 3,
      "options": [{ "value": "cam_code", "label": "Control account",
                    "referent": "http://invincible-agent/fin#ControlAccount" },
                  { "value": "charge_code", "label": "Charge code" },
                  { "value": "cost_elem", "label": "Cost element" },
                  { "value": "dept", "label": "Department" },
                  { "value": "fiscal_period", "label": "Period",
                    "referent": "http://invincible-agent/fin#FiscalPeriod" }] },
    { "name": "filter",
      "dimensions": [{ "name": "cost_elem", "label": "Cost element",
                       "options": [{ "value": "LABOR" }, { "value": "MATL" }] },
                     { "name": "dept", "label": "Department",
                       "options": [{ "value": "FITOUT-SHOP" }, { "value": "HULL-SHOP" }] }] },
    { "name": "floor", "min": "0", "max": "2" }
  ]
}
```

Notes on payload 2:
- **The values come from this person's authorised read** (3.4). A value with no label is its own
  label (1.5).
- **The dimension labels come from the contract's `dimensions` block,** which 1.5 proposes. The
  guide's contract has no labels today.
- **A class dimension carries its `referent`, and a plain attribute none** (18.2). Here `cam_code`
  and `fiscal_period` carry one, and `charge_code`, `cost_elem` and `dept` don't. Each value's label
  follows 1.7.2. The sample names no `label_column` beyond the program's and declares no version
  labels, so every other value is its own label.
- **The person can see one program,** so the subject has one option (decision 8).
- **Every list here is short, so it is inline.** A long one would name the search route instead
  (10.11; Lane 1 proposes it in section 9).

Until payload 2 arrives, or if it fails, cortex shows each setting as text (10.11).

### 5.3 One change

The person adds "Cost element" to the group-by. Cortex sends the whole set, with no measure (10.6.2,
approved):

```json
"rerun": {
  "of": "<answer 1>",
  "bindings": { "program_id": "NTL-HARBOR", "period": "FY27-M04", "version": "REV-A",
                "group_by": ["cam_code", "cost_elem"], "floor": "0.90" },
  "filters": []
}
```

The server then works through these steps, with no model call:
1. Check that answer 1 is this person's, and read the measure from it. Another person's answer gets
   the same refusal as an id that does not exist (3.4).
2. Check every value afresh against this person's read (3.4).
3. Read the authorised rows as the person, a new read, with nothing reused (gov 12, item 1).
4. Group by control account, then cost element. `cost_elem` is an extra key, and both roles are
   additive over every column collapsed (3.2, step 5).
5. Call the function for each of the four groups, and for the total.
6. Store the result as answer 2, with `rerun_of: "<answer 1>"` and the `accepted_at` stamped at
   admission (16.4).

### 5.4 The new result

| Control account | Cost element | Cost variance | CPI | Below floor |
| --- | --- | ---: | ---: | --- |
| CAM-FITOUT | LABOR | −1,470.00 | 0.953 | no |
| CAM-FITOUT | MATL | −630.00 | 0.953 | no |
| CAM-HULL | LABOR | −7,350.00 | 0.926 | no |
| CAM-HULL | MATL | −3,150.00 | 0.926 | no |
| **Total** | | **−12,600.00** | **0.932** | no |

- **The total is unchanged, and the four variances sum to it.** Within each control account, CPI
  is the same for both cost elements, because the sample splits every amount 70/30 between labour
  and material. Real data would differ.
- **Answer 2 replaces answer 1 on the card, in place** (10.6.3). Its own `controls` block has
  `group_by: ["cam_code", "cost_elem"]` with `source: "picked"`.
- **The answers list shows one entry for the chain: answer 2** (ruled, decision 5). Answer 1 is
  still stored, with its controls read-only (decision 7).
- **The re-run's time is the direct path's,** which perf measures in section 11. Decision 6 rests
  on that measurement: under about 2 seconds, a change runs as it is made. Otherwise filters get
  "Apply".

### 5.5 A filter on a plain attribute

(fin, 2026-12-04.) The person takes "Cost element" back out of the group-by, and filters to
labour. Cortex sends the whole set again:

```json
"rerun": {
  "of": "<answer 2>",
  "bindings": { "program_id": "NTL-HARBOR", "period": "FY27-M04", "version": "REV-A",
                "group_by": ["cam_code"], "floor": "0.90" },
  "filters": [{ "dimension": "cost_elem", "in": ["LABOR"] }]
}
```

- `cost_elem` is declared `refers_to: attribute` (18.3). So the check is the one 18.5 gives:
  `LABOR` must be one of the distinct values in this person's authorised read. It is. A value that
  is absent and a value the person can't see would get the same refusal (3.4).
- The filter is applied before grouping (3.2, step 3), and both roles are additive over
  `cost_elem`, so the totals are sums of labour rows only.

Answer 3, with `rerun_of: "<answer 2>"`:

| Control account | Cost variance | CPI | Below floor |
| --- | ---: | ---: | --- |
| CAM-FITOUT | −1,470.00 | 0.953 | no |
| CAM-HULL | −7,350.00 | 0.926 | no |
| **Total** | **−8,820.00** | **0.932** | no |

The labour variances are 5.4's labour rows, and they sum to the total. In its stored settings,
the filter is `{ "dimension": "cost_elem", "label": "Cost element", "in": ["LABOR"] }` with
`source: "picked"`. It has no `referent`, because a plain attribute has none (18.2).

### 5.6 The same card on a canvas

(fin, 2026-12-04. The rules are 17.2 and cortex's and Lane 1's parts in 17.4. Field names are
proposals, as in 10.6.)

The person puts answer 3 on a canvas beside a second card, "Schedule performance by control
account", through FY27-M04. That card is a second overlay row, built like 1.2's: roles
`[earned, planned]`, outputs schedule variance and SPI. Its parameters are `program_id`,
`period` (through), `version` and `group_by`, with the same `refers_to` as 1.2's. It has no
floor and no filter.

**What the bar offers, derived from the two answers' stored settings** (17.2):

| parameter | card A (answer 3) | card B | in the bar? |
| --- | --- | --- | --- |
| Program | `one`, `fin#Program` | `one`, `fin#Program` | yes |
| Through period | `one`, `fin#FiscalPeriod` | `one`, `fin#FiscalPeriod` | yes |
| Plan version | `one`, `fin#Version` | `one`, `fin#Version` | yes |
| Group by | `many` | `many` | no: never global in version 1 |
| Filter: Cost element | an attribute, no referent | – | no: an attribute is never global (18.5) |
| CPI floor | `value`, no referent | – | no |

So the bar shows Program, Through period and Plan version. None is set yet, so each shows "varies"
and takes over nothing (cortex's item 2). On card A, the floor and the labour filter sit behind
"Settings" (requirement 3).

**One change in the bar.** The person sets "Through period" to FY27-M03. Cortex sends one request
(Lane 1's 17.4.3):

```json
{
  "canvas_id": "<canvas>",
  "setting_version": 0,
  "settings": [{ "referent": "http://invincible-agent/fin#FiscalPeriod", "kind": "one",
                 "value": "FY27-M03" }],
  "answers": ["<answer 3>", "<answer B1>"]
}
```

The server then:
1. Compare-and-sets the canvas's settings at version 0, and stamps `set_at`.
2. Finds the answers that declare a parameter with that referent and kind. Both do: card A calls it
   `period`, and so does card B, but the match is by referent and kind, so a card that called it
   `through` would match too.
3. Admits two re-runs, each exactly a single-card re-run (5.3), each checked in full as this person,
   each with its own `accepted_at` and `rerun_of`, and `source: "canvas"` on the period. Card A's
   re-run keeps its own floor and labour filter.
4. Answers at once that both were admitted. The bar then says "applied to 2 of 2 cards".

*(Superseded at 17.8, 2026-12-06: the request carries no `answers`, and the server reads the canvas's cards from the stored layout (17.8.1). Step 2 also matches a card that declares a filterable dimension of the class, as "is one of" on that dimension (17.8, point 2). The re-runs share one admission per change (11.13).)*

The two new answers:

| Card A, labour only | Cost variance | CPI |
| --- | ---: | ---: |
| CAM-FITOUT | −630.00 | 0.970 |
| CAM-HULL | −5,950.00 | 0.924 |
| **Total** | **−6,580.00** | **0.934** |

| Card B | Schedule variance | SPI |
| --- | ---: | ---: |
| CAM-FITOUT | −2,700.00 | 0.916 |
| CAM-HULL | −6,500.00 | 0.941 |
| **Total** | **−9,200.00** | **0.935** |

- On each card, "Through period: FY27-M03" is read-only and marked "from canvas".
- **Need-to-know is per card.** Had this person been refused FY27-M03 on one of the two cards, that
  card would show the refusal in place of its figures (its previous answer stays in its chain,
  17.7 (2)), the other would still run, and the bar would say "applied to 1 of 2" and name the card
  (cortex's item 5).
- **No model call.** Each re-run is the direct path, so the change costs two measure calls (perf
  measures that in section 11).

### 5.7 What today's code can't do yet, in this example

- No row takes `group_by` or `filter`, and `cost_elem`, an extra key, can only be summed away (3.1).
- The contract carries no dimension labels (1.5).
- No answer carries a `controls` block. Today the one live control on any card is the drill
  picker, which opens rows and doesn't recompute.
- A menu pick sends `askable_pick` with empty bindings. So the re-run route, and the widening of
  `bindings` to lists, are new (Lane 1's section 9).
- **Today's direct path is not yet free of other services' work:**
  - it still asks engine O for compatible verbs before calling the engine;
  - the card is drawn by `/render_ui`, which can fall back to a model call.

  For a re-run to pay no model call, it must take neither (section 15).
- No parameter or value declares a label (1.7), and no period or version parameter declares a
  referent (18.1).
- The server can't hold a canvas's settings: there is no `canvas_setting` table (17.4.1).

## 6. An outline for a contributor's guide

(fin.) For a deployment's own team, working in their own repository. The guide is written once this
note's decisions are taken; this is its outline, chapter by chapter, with the section of this note
each chapter draws from.

Three rules hold for every chapter:
- **It ends with the refusals the reader can meet**, each with its cause and its fix, as the
  real-dataset guide's section 10 does.
- **Every example uses an invented dataset**, as chapter 1 does.
- **Every example is loaded by a test as written**, as chapter 1's is, so a guide that drifts from
  the code goes red.

1. **Bringing a real dataset.** The existing guide,
   [`bringing-a-real-finance-dataset.md`](../contracts/bringing-a-real-finance-dataset.md): the
   table, the roles, the contract, the calendar, the versions, the extra keys, and delivery.
   Unchanged, except that its statement that an extra key can only be summed away is replaced by
   chapter 3.
2. **The repository's layout.** (Section 7.)
   - `contracts/`, `fin_calendar/`, `measure_verbs/`, `fin_variance_selection/`, `measures/`
     (method rows).
   - The algorithms package, its `pyproject.toml`, and its `cases/`.
   - The kit as a development dependency, and the CI job that runs it.
3. **Dimensions, labels and what each output declares.** (Sections 3.3 and 18, and lane 74's and
   fin's joint page.)
   - The dimensions a person may group and filter by: the hierarchy levels, the contract's
     `dimensions`, the extra keys and, where no version is asked for, the version. Never the
     program scope, the period or a column marked personal.
   - What leaving a column out does: it is never read, so it can't be grouped, filtered or shown.
   - Labels and value labels for each dimension.
   - `additive_over` on every numeric column. Grouping sums away every grain column not grouped by,
     so a column that isn't additive over one of them is refused for that grouping. The chapter
     works one example of each: a cost summed over work packages, and a budget-at-completion figure
     that can't be summed over periods.
   - What each output declares about a row: what it refers to (`refers_to`, in section 18.3's
     form), its period (`calendar: dataset`), and its unit (a literal, compared exactly; absent
     means dimensionless).
4. **Selection rows.**
   - Choosing among methods per program (R-017's "selection per program").
   - Choosing the variance level, the materiality floor and the default version per program.
5. **Writing an algorithm.** (Section 1.)
   - The two forms, `per_group` and `over_periods`, and when each fits.
   - Reading roles, never columns.
   - Typed parameters and their bounds: these are what a person can change on the card
     (section 10), so a bound is also a limit on what a person can ask.
   - Declaring outputs and presentations. A card is drawn only from the declaration, never by a
     model (9.2), so an output the declaration can't draw is refused.
   - Money in `Decimal`.
   - What the function may import. The list is a review aid that refuses an import statement off
     the list, and nothing else (13.2). The guide says so plainly and claims no isolation: the trust
     is the reviewed, pinned commit (13.5, point 4).
6. **Cases and the kit.** (Section 4.)
   - Transcribing a clause into cases.
   - Running `measure-kit check`.
   - Reading its report and its mutant warnings.
   - Adding the guide's sample rows as a first test.
7. **Pinning and delivering.** (Section 7.) Pinning a commit in the values, the files that are
   copied (only `.py` source, the cases files and `measure-kit-report.json`), what loads at start,
   and rolling it.
8. **When it refuses.** (Sections 4.2, 8.5 and 9.2.)
   - At start: every refusal of the loader, with its cause and its fix.
   - At run time: 8.5's table in the reader's terms. Which refusals hide the figures
     (`value_refused`), which keep the last applied figures dimmed (`measure_refused`), and why
     the order of the checks guarantees that a withdrawn grant never keeps figures.
   - The grouping refusals: a dimension not offered, a value not among the person's own, a column
     not additive over what the grouping sums away, and too many groups (500 for `over_periods`,
     2,000 for `per_group`), with "add a filter or group by fewer dimensions" as the fix.
   - A run that ends before the engine gives a verdict (`failed`): what the person sees, and that
     it is not the algorithm's fault.
9. **Upgrading.** What an interface version change means, and running the kit for the next
   platform release before upgrading.
10. **Before review.** (Sections 12 and 13.) The checks gov and saf apply, written as a list the
    deployment's own reviewer can run. The engine does not enforce these, so the reviewer must
    read the code for each:
    - no store, no credentials, no network, and nothing kept between calls (13.3; section 12, point 3);
    - no file reads or writes (the "no I/O" of ADR-0053 section 3, which the check names in its refusal);
    - the four ways code can load a module that the import check doesn't see: `__import__`,
      `eval`, `exec` and the `__builtins__` route (13.2). A green import check says nothing
      about them.

## 7. Delivery from the deployment's repository

(Lane 1.)

### 7.1 What exists

The chart's `policyOverlay` already delivers YAML from a deployment's private repository (`_helpers.tpl` 668 to 827):
- An init container fetches the repository at `policyOverlay.ref`. A full 40-hex sha is fetched as itself and compared after checkout, and a mismatch exits the pod's start (757 to 759). Anything else is fetched as a tag. A branch has no tag ref, so it fails at the fetch.
- It copies the named directories, each a plain name, into an `emptyDir` that the main container mounts **read-only**. The clone itself is mounted only in the init container.
- One environment variable per row points the engine at its directory.
- `GIT_REF` is in the pod template, so a changed ref rolls the pods that use it.
- The repository and its read credential are the policy seed's: one repository, one credential, with TLS verification kept on.

What it does not do: carry Python, record a digest of what it copied, refuse a tag for code, or refuse packaging files. Each of those is added below. Nothing here installs anything, and nothing below adds an install.

### 7.2 What carrying code adds

1. **A code row, for the finance engine only.** A new values block beside `components`:
   ```yaml
   policyOverlay:
     ref: <40-hex commit sha>
     code:
       finance-agent:
         dir: measures            # a plain directory name in the repository
         package: deploy_measures # the one importable package the overlay provides
   ```
   The render fails if `code` names any component other than the finance engine, the one engine with the measure loader. So the gateway's pod and every other pod never receive overlay code. This is half of closing the late load in the gateway's `/menu_blocks` (13.5 point 2); 8.4 is the other half.
2. **A full commit sha only, when `code` is set.** The render fails on a tag, with "policyOverlay.ref must be a full 40-hex commit sha when policyOverlay.code is set: a tag can move". There is no default. YAML-only overlays keep accepting a tag, as today. One `ref` pins both, so one reviewed commit is one state: the kit (4.1) checks the rows and the code together, and they can't drift apart.
3. **The copy refuses what isn't source.** For the code directory, the init container exits non-zero, naming the file, if the directory holds, at any depth:
   - `pyproject.toml`, `setup.py`, `setup.cfg`, any `requirements*.txt`, or a `.pth` file (13.5 point 3: refused, not run);
   - a native or compiled file (`.so`, `.pyd`, `.dll`, `.pyc`);
   - a symbolic link, which could point outside the copy.

   Only `.py` source, the cases files and `measure-kit-report.json` are copied. The guide (section 6, chapter 7) states that list.
4. **A digest of what was delivered.** After the copy, the init container writes a marker beside the code: the commit it checked out, and a sha256 over the sorted list of each copied file's path and sha256. That is the **overlay digest**. The engine recomputes it at start and compares (8.2, step 1).
5. **The engine imports the package from the copy, once, at start.**
   - The package name must be a plain identifier, and it must not already be importable from the image. A package named `decimal` or `agent_fleet` would otherwise shadow the platform's own.
   - At its top level, the copy holds only the package's directory, the cases files and `measure-kit-report.json`. Every `.py` at the top level would be importable once the directory is on the path, so the copy refuses any other top-level entry, and the start check refuses it again (8.2, step 3). A `json.py` there would otherwise shadow the library's `json`.
   - The copy's directory is appended last to the import path, once, at start, and only after that check. The image's own modules always come first.
   - Every code row's module must be `<package>.<name>`, and the file it resolves to must lie inside the copy (8.2, step 4). Built-in rows are unchanged.
6. **No installing.** The init image is the git image and runs only `git` and `cp`. The overlay's libraries are the engine image's, and section 13's list (`PURE_IMPORTS`) is what it may import. A seal greps the rendered engine and init templates for an install command (`pip`, `uv`, `easy_install`, a package manager), and a mutant that adds one goes red.

### 7.3 The order, for a deployment

1. The deployment's team writes the algorithm and its cases in their own repository, and runs the kit in their own CI (4.1). The kit writes `measure-kit-report.json` for that commit.
2. Their reviewers apply sections 12 and 13's checks, including the four routes past the lint (13.2).
3. They merge, and pin that commit's full sha in **their own** values file. The code and the pin never enter this repository.
4. They render with `--dry-run` and read the diff: the ref and the code block, and nothing else, should change.
5. They roll. The finance engine restarts, and so does every pod that takes YAML from the same ref.
6. They read back the engine's start line (8.2): commit, digest and the number of overlay rows loaded. Then they check that the measures are on the menu.

To undo, pin the previous sha and roll again. A commit is never re-tagged and never moves, so the previous pin brings back exactly the previous code.

### 7.4 What this section does not change

- The repository credential, how it is configured, and TLS verification: unchanged from the policy overlay.
- YAML overlays: unchanged. They keep tags, and they gain no copy rules.
- This repository carries the kit, the guide and the guide's invented example, never a deployment's code.

### 7.5 Tests, each with its control

| rule | the test removes it and expects red | the control |
| --- | --- | --- |
| code needs a full sha | a tag with `code` set renders (a second case: a branch name with `code` set) | the same tag without `code`, which renders |
| code goes to the finance engine only | `code` under another component renders | `code` under the finance engine, which renders |
| the fetched commit is the pin | the compare deleted, so a different commit starts the pod | the pinned commit, which starts |
| no packaging or native files | a code directory holding `pyproject.toml` is delivered (one case each for `setup.py`, `setup.cfg`, `requirements.txt`, a `.pth`, a `.pyc`, a `.so` and a symbolic link, plus one with the file in a subdirectory) | the same directory without it, delivered |
| no install anywhere | an install command added to an engine or init template, and the seal stays green | the templates as rendered, which pass |
| the answer names what ran | an overlay answer's `method` without `commit` or `overlay_digest`, or with values other than the marker's | a built-in measure's answer, whose `method` carries neither |
| a package can't shadow the platform | an overlay package named `decimal` loads | an unused name, which loads |
| nothing at the top level but the package, the cases and the report | a top-level `json.py` in the copy is delivered, and `import json` in the engine resolves to it | the same `json.py` inside the package, which is delivered, and `import json` is the library's |

## 8. How the engine refuses an overlay

(Lane 1.) This answers 13.6, 14.2 item 5 and 1.4's "Section 8 says how that refusal reads". It also gives the step names and status codes asked in 4.3.1, gov's late-output ask, and gov's condition on `measure_refused`.

### 8.1 Two places, two behaviours

- **At start**, a refused overlay stops the engine from starting (8.2). It never reaches a question.
- **At run time**, a refused run refuses that one run whole (8.5). The engine keeps serving everyone else.

### 8.2 At start: the engine does not start

**For 14.2 item 5, Lane 1 recommends the whole engine, not only the overlay's rows.** It is how a malformed built-in row behaves today, and it is what saf's 13.5 point 2 asks: "a malformed overlay refuses the boot".
- **A bad pin never reaches anyone.** The engine's Deployment sets no strategy, so it takes Kubernetes's default rolling update. With one replica, that never takes the old pod down before the new one is Ready. The new pod exits before it is Ready, so the old pod, at the previous pin, keeps serving everyone. The roll doesn't complete, and the post-roll Deployment count shows it.
- **Refusing only the rows would roll "successfully" and quietly empty the menu.** Every person would lose those measures, and every stored answer from them would stop re-running. That is a silent change for everyone, made by the people least placed to see it.
- **A pod that has started once starts again.** The pin can't move under a running deployment, so a restart reads the same bytes that already passed.
- **The cost, stated:** on a fresh install, or on the first roll after a node loss with no old pod left, a bad pin leaves the finance engine down until the pin is fixed. The kit (4.1) exists so that this is found in the deployment's CI, not here.

**The checks, in order.** Each runs before the rows join the engine's table, and each refuses the start:

| step | refuses when | step name |
| --- | --- | --- |
| 1 | the delivery marker is missing, its commit isn't the pinned sha, or the recomputed digest differs from the marker's | `overlay_not_delivered`, `overlay_commit_mismatch`, `overlay_digest_mismatch` |
| 2 | `measure-kit-report.json` is missing, names another commit, records a failed step, or its module and cases hashes differ from the delivered files' | `overlay_kit_report_mismatch` |
| 3 | the package name isn't a plain identifier, or is already importable from the image, or the copy's top level holds anything besides the package, the cases files and the kit report | `overlay_package_shadows` |
| 4 | a code row names a module outside the pinned package, or its file resolves outside the copy (13.6) | `overlay_module_outside_package` |
| 5 | a row's `computation.interface` isn't in the engine's supported set, or the row and the module disagree (1.4) | `overlay_interface_unsupported` |
| 6 | any of today's row checks: the import lint, `VERSION`, the signature, the outputs, a slot with no label (1.7) | `overlay_row_invalid`, with today's loader message |

**What the refusal says.** One log line, then the process exits with a non-zero code kept for this case, so it is never mistaken for a crash:
```
overlay_refused step=overlay_module_outside_package file=measures/cpi.py check="module other_measures.cpi is outside package deploy_measures" commit=<40-hex> digest=<first 12 hex>
```
- It names the file, the check, and what was expected and found: names and hashes only.
- It never logs file contents, row values or an exception's message, for the reason 4.2 gives.
- On the cluster this shows as a pod that never becomes Ready, with that line as its last log.

**What a person sees:** nothing new. The old pod answers as before. With no old pod, the finance measures are not on the menu, and a question that needs them gets today's "engine unavailable" refusal.

**When the start passes**, the engine logs one line: `overlay loaded commit=<40-hex> digest=<12 hex> package=<name> rows=<N> interface=<n>`. The deployment's read-back in 7.3 step 6 reads that line.

### 8.3 Where the answer carries the commit and digest (13.5 point 1)

On every answer from an overlay measure, the stored answer's `method` block carries the values the engine checked at start:
`method: {measure_id, name, version, module_sha256, package, commit, interface, overlay_digest}`.
That is 1.3's block plus `overlay_digest`. A built-in measure's `method` carries no `commit`, `package` or `overlay_digest`. So "which code produced this figure" is read from the answer itself, and the digest ties it to the exact files delivered.

### 8.4 Nothing loads after start (13.5 points 2 and 5)

- **In the engine.** Today each answer's `import_module` is a lookup of a module already loaded at start (13.5 point 2, inferred). This design states it as a rule: **after start, no module is imported that wasn't imported at start.** Call-time lookups go through the start table, by the row's id, and never by a name from a request, a control value or a model's output. No environment read at call time selects code: the import path is set once, at start. An id that contains a dot or a path separator is refused before any lookup.
- **In the gateway: the late load is removed, not guarded.** `/menu_blocks` calls `load_measure_verbs()` on its first request for each environment key (`src/iagent/menu_blocks.py` 147 to 153). That imports measure modules inside the gateway's process, at request time.
  - Instead, the gateway reads the rows **as data** from the finance engine's start table, through a read route on the engine (proposed name `GET /measure_rows`: each row's verb, menu, cells, labels and method, and no code). It caches them per engine start, keyed by the engine's overlay digest.
  - The route takes no parameter that selects a row by module or path. The gateway uses its reply as data only and never imports anything named in it.
  - **Who may call it:** the gateway's service identity only. It accepts no person's bearer, and the gateway does not pass it through to anyone. It returns declarations only, never a figure or a person's data. The gateway still filters the menu by each person's cells and grants, as today. Its gating-manifest row records it as service-only.
  - As a new route, it adds its row to the gating manifest and to the regenerated OpenAPI in the same PR.
  - With 7.2 item 1, the gateway's pod has no overlay code at all, so even a regression couldn't import it there.
  - Spec D (the parameters served on `/askable_measures`) reads from the same place, so step 1's server side and this change don't diverge.

### 8.5 At run time: the order of the checks, and what each refusal is

gov's condition (4.3.1) settles the order: a refusal that keeps the figures (`measure_refused`) comes only after this person's checks have passed. So the engine runs every check that reads the person first, then the checks that don't:

| order | check | step name | outcome | engine status |
| --- | --- | --- | --- | --- |
| 0 | re-run only: the stored measure is no longer in the engine's start table. With it gone, steps 1 to 3 can't run, so the condition's second branch applies (gov) | `measure_gone` | `value_refused` | 410 |
| 1 | each value against the declarations and the person's options (3.4) | `value_refused` | `value_refused` | 422 |
| 2 | the person's read of every input (3.2 step 1): refused or unavailable | `input_refused` | `value_refused` | 422 |
| 3 | groups in this run over the cap (2,000 `per_group`, 500 `over_periods`; 4.3.1), counted over step 2's authorised rows only | `overlay_input_too_large` | `value_refused` | 422 |
| 4 | re-run only: the measure's `version` or `module_sha256` differs from the stored answer's (section 15) | `measure_changed` | `measure_refused` | 409 |
| 5 | no slot among the 4 within the rest of the 2 s (4.3.1) | `overlay_busy` | `measure_refused` | 503 |
| 6 | the run passes 250 ms, read by the deadline wait and after the last call (4.3.1); the refusal comes at about the limit, or late by one native call that holds the interpreter lock | `overlay_time_limit` | `value_refused` | 422 |
| 7 | the function raised, on rows read in full | `overlay_failed` | `measure_refused` | 500 |
| 8 | a call returned an undeclared key, a missing key or a wrong type (1.2) | `overlay_output_invalid` | `measure_refused` | 500 |

- **The body is the same for every refusal:** `{"refused": "<step name>", "outcome": "value_refused" | "measure_refused", "trace_id": "<id>"}`. The gateway decides from `outcome` alone, never from the status code or the reason text. A missing or unknown `outcome` is `value_refused`, the doubt rule. A status code is there for logs and for a caller that only reads status.
- **The gateway never retries an overlay refusal.** `overlay_busy` is marked retryable for the person ("try again in a moment"), and the person decides.
- **On the stream**, each refusal is today's `pipeline_error` event, with `cause` set to the step name and a new `outcome` field. As every refusal does today, it is written onto the stored answer, so a reload draws the same refusal. The card's wording is 4.2's. `overlay_input_too_large` keeps its own sentence ("too many groups for one card: add a filter or group by fewer dimensions"), which gov allowed, because the count is of rows the person can already see.
- **Steps 1 to 3 run for a first question and a re-run alike.** Steps 0 and 4 are a re-run's only. Steps 5 to 8 run only for an overlay measure; a built-in has no slot cap and no deadline in this design.

### 8.6 A late result goes nowhere (gov's ask)

- A run that refuses at its deadline drops its reference to the abandoned call. The call's result, or its exception, is never read into any run, stored or cached.
- The slot is freed by the call's own completion, not by the refusal (saf, 4.3.1). The completion handler frees the slot and does nothing else with the result. If the call raised, the handler logs the exception's type and the step, never its message.
- Each run builds its output only from its own list, after every group has passed every check (saf's two conditions). So a value that arrives late can't reach the next run in the same slot.
- The tests are 4.3.1's:
  - saf's held-slot test, as drafted: a call blocked on an event is refused at the deadline, and its slot stays held until the call returns. The mutant frees the slot at the refusal.
  - gov's marked value, which must appear nowhere.

### 8.7 Tests, each with its control (beyond 4.3.1 and 3.4)

| rule | the test removes it and expects red | the control |
| --- | --- | --- |
| a refused overlay stops the start | the refusal turned into "skip the row", so the engine starts and the measure is missing | a valid overlay, which starts |
| each start check fires (one case per row of 8.2's table) | that check deleted | the same overlay with the defect removed |
| the refusal line holds no content | the module's exception message, or a row value, logged | a refusal from a module that raises with a value in its message: the value is absent from the log, and the step name is present |
| nothing imports after start | the loader re-run per answer: after start, a full answer and a re-run add a key to `sys.modules` | the same two calls with the start table, which add none |
| the gateway imports no measure module | `/menu_blocks` calling `load_measure_verbs()` again: its first request adds an overlay key to `sys.modules` (red on master today, with an overlay set) | the gateway reading `/measure_rows`, which adds none |
| an id outside the start set is refused (13.5 point 5) | an id reaching `import_module` | an id in the start set, which answers |
| a dotted or path-like id is refused before any lookup (13.5 point 5) | an id holding `.` or a path separator reaching `import_module` | a plain id in the start set, which answers |
| `import_module` is called only where it is today (13.5 point 5, the optional seal) | a new `import_module` call site in the loader or the engine, and the seal stays green | the four sites listed in the seal, which pass |
| `measure_refused` comes after the person's checks | step 4 or 5 moved before step 2: a withdrawn grant with a changed hash, or a full pool, gives `measure_refused` | the same changed hash, or full pool, with the grant in place, which gives `measure_refused` (3.4's row) |
| a measure that is gone is `value_refused` (gov) | a re-run of a removed measure returning `measure_refused`, with the old figures shown as current | a measure still present with a changed `module_sha256`, which gives `measure_refused` |
| the gateway reads only `outcome` | the outcome taken from the status code (a 503 meaning `measure_refused`) | a body with `outcome: value_refused` and status 503, drawn as `value_refused` |

## 9. The re-run route

(Lane 1.) This answers 10.6's open questions for Lane 1: the field names, long lists (14.1: "Long lists get a search route. Lane 1 proposes it in section 9"), and section 15's two calls a re-run must not make. It builds on 10.6.2's approved layout and on the ruled build order (14.1).

### 9.1 Where it goes

**A re-run is a new field on the turn cortex already sends, `POST /orchestrate`,** beside `askable_pick` and `seed_panel`, not a new route. That way it comes back on the same stream as a pick (10.6.3), with the same cell fields (`active_persona`, `active_domains`) and the same need-to-know entry as every turn. The field names below are Lane 1's proposal for cortex to confirm:

```json
"rerun": {
  "of": "<the stored answer's id>",
  "bindings": { "period": "FY26-Q3", "group_by": ["org", "cost_type"], "cpi_floor": "0.95" },
  "filters": [{ "dimension": "org", "in": ["N", "S"] }]
}
```
- `bindings` is `Record<string, string | string[]>` for this field only. A number is a decimal string, never a JSON number (section 15). `askable_pick` keeps its own type.
- `filters` is a list of "is one of" per dimension. Each entry's `dimension` is the `name` of a `kind: "filter"` param in `controls` (9.3), so the two can't drift apart. A filter param is never sent in `bindings`; one sent there is refused before the stream opens, with 422 `rerun_body_refused` (9.2 step 6, the shape check).
- **Unknown keys inside `rerun` are refused, not ignored.** That includes `measure` and `verb` (3.4).
- Step 5's canvas change is its own request (17.4.3), and this field doesn't carry `canvas_id`. The server stamps `canvas_id` on the answers that request fans out (9.2 step 10).

### 9.2 What the server does, in order

1. **The bearer is verified**, as on every turn.
2. **The body is refused before the stream opens** (status 422, `rerun_body_refused`) if a `rerun` comes with a non-empty `message`, `askable_pick`, `answering_artifact_id`, `seed_panel`, `spoken_slot` or `spoken_answer`, or with an unknown key inside it.
3. **`of` is loaded, for its owner only.** Not found, and not the caller's own, get **one** refusal: 404 with the same detail, byte for byte ("no such answer"). The archive route already refuses a non-owner with 404 (`gateway.py`, `_set_archive`). Re-running is owner-only even where the caller may read the answer.
4. **`of` must be the newest answer in its fold** (17.7 (5): the chain with no `canvas_id`, or the chain of one canvas). Otherwise the refusal is 409 `rerun_not_newest`, naming the newest id. That id is in the caller's own chain, so naming it shows them nothing new. This holds decision 7 (controls only on the newest) on the server, not only on the card.
5. **The measure comes from the stored answer:** its verb, its subject, and its `method` (`version`, `module_sha256`). Nothing in the body can change them.
6. **Every value is checked, every time** (3.4, gov's 12.1).
   - **The shape is checked first, before the stream opens.** Step 5 has the declarations, so a name in `bindings` that the measure doesn't declare, or that names a `kind: "filter"` param, is refused 422 `rerun_body_refused`. So is a `filters` entry whose `dimension` is not a filter param. Nothing runs, no slot is taken and no answer is stored.
   - **Then the values, on the stream.** Each binding, and each filter, must have a value in this person's options worked out now.
   - **A list value (`filter` or `many`), sent or kept, is checked element by element** (gov). One element outside the options refuses the whole run as `value_refused`. The list is never narrowed to the elements that pass, because that would silently answer a different question. **A parameter left out keeps the stored answer's value and its source** (cortex). An older cortex can't send a kind it doesn't know, and leaving it out must not silently reset a setting the person never touched. To go back to a default, cortex sends the default value itself, which `controls` serves. Only a parameter the stored answer never had takes its declared default when left out, recorded as `default`; a required one is refused (`value_refused`). A kept value is checked like a sent one: if it is no longer in this person's options, the run is `value_refused`. The run's own read (3.2 step 1) then authorises the rows, whatever the options read said.
7. **`accepted_at` is stamped at admission:** epoch ms on the server's clock, before dispatch, never by the client (17.7, confirmed).
8. **Admission.** Lane 1's proposal stands: a direct-path re-run takes no answer slot, because it makes no model call (17.7 (4)). **It isn't promised until perf's burst** (4.3.1) shows a filled re-run calls no model. Until then, a re-run is admitted like a pick and takes a slot.
9. **Dispatch goes straight to the measure's engine**, with the stored subject, the checked bindings and filters, and the stored `method` as `expect_method`. The engine runs 8.5's checks in order; step 4 compares `expect_method` with what it loaded.
   - **No `/route_intent` and no `/find_compatible_verbs`.** The verb is the stored answer's. Whether the verb still exists is the engine's own start table. A measure that is gone is `measure_gone`, refused as `value_refused` (8.5 step 0).
   - **No `/render_ui` model fallback.** The card is drawn from the measure's declared presentation (1.2). If the declaration can't draw it, the re-run is refused (`measure_refused`); it never falls back to a model.
10. **A new stored answer is written, refused or not,** with:
    - `rerun_of: <of>`, `accepted_at`, `canvas_id` (empty for a single card), and `rerun_cause`: `control`, `data_changed` (9.4) or `canvas` (step 5);
    - `resolved_intent.settings` in step 1's shape. A value equal to the stored answer's keeps its stored `source`. A value changed on the card is `picked`. A value left out keeps its stored value and source. A value the stored answer never had, left out, is `default`;
    - `outcome`: `applied`, `value_refused`, `measure_refused` or `failed`. A refused re-run has no figures. The card draws `measure_refused` with the figures of the newest `applied` answer in the chain, dimmed and marked "not applied" (17.7 (2)). `failed` (Lane 1, step 2) means the run ended before the engine gave a verdict: the re-run's `deadline_ms` or the stall watch fired, a worker was lost, or the launch or routing failed. It draws the ordinary failure card with its trace id and no figures, under the doubt rule, because nothing about the person was checked. Any body from 8.5's table is a verdict and keeps its own outcome, so a failure of the measure's own function stays `measure_refused` (rows 7 and 8) and the engine's 250 ms limit stays `value_refused` (row 6). cortex draws `failed` as the failure card; any other unknown value is still `value_refused`.
11. **The stream** sends the same events as a pick. Its last event carries the new answer's id, `rerun_of` and `outcome`, and cortex replaces the card's content in place (10.6.3).

### 9.3 The options read, and the search route for long lists

**The options are served on the body route cortex already reads,** `GET /answers/{id}/body`, as the top-level `controls` key beside `resolved_intent` (17.7, Lane 1's answers). They are worked out for this person at read time and never stored (10.11).
```json
"controls": {
  "of": "<id>",
  "measure": "<verb>",
  "measure_version": "<method.version>",
  "params": [
    { "name": "period", "label": "Period", "kind": "one", "required": true,
      "value": "FY26-Q3", "value_label": "FY26 Q3", "source": "spoken",
      "options": [{ "value": "FY26-Q3", "label": "FY26 Q3" }] },
    { "name": "org", "label": "Organisation", "kind": "filter",
      "value": [], "source": "default", "search": true }
  ],
  "rerun": "allowed"
}
```
- `controls` is served only to the answer's owner, and only on the newest answer of its fold. Anywhere else the key is absent, and cortex draws the settings read-only from `resolved_intent.settings`.
- `rerun` is `"allowed"`, or a reason sentence when it isn't (for example, the measure changed since this answer). Cortex draws the sentence and no controls (10.6.1).
- **A parameter with more than 50 values for this person** carries `"search": true` and no `options`. 50 is the server's number; cortex holds none and counts nothing (cortex confirmed). **Exactly one of `options` and `search` is served** on a control param. A param with both, or neither, is drawn by cortex as text with no control.
- **When `value` is a list** (`kind: "filter"` or `"many"`), `value_label` is a list beside it, of the same length, with `null` where the server knows no label. Cortex shows the raw value for a `null`. The same applies to `resolved_intent.settings`. The labels follow step 1's rule: they come from the resolver, the subject or the declaration, and are never made from the value.

**The search route:** `GET /answers/{id}/controls/{param}/values?q=<text>&after=<cursor>&limit=<1..50>` returns `{"values": [{"value", "label"}], "next": "<cursor>"?}`. It follows 3.4's three rules:
- **It searches only this person's authorised values.** It is the same read as the options, for this person, now. `q` matches a value or its label, case-insensitively, within that read.
- **No count or hint of anything unseen.** There is no total, and `next` is present only if more *authorised* matches exist. The cursor is opaque and is tied to the person and the answer.
- **An absent value and an unseen one get the same reply:** an empty `values`, the same status, and the same shape.

Not the owner, or no such answer: the same 404 as 9.2 step 3. An unknown `param`: 404 with one detail for all unknown names.

### 9.4 Refresh on changed data takes the same route (16.7)

Refresh is step 4 in the ruled order, and it is this route with three differences:
- **What starts it:** a scenario write that names `canvas_id` and `answer_id` (16.7.1), not a control.
- **What changes:** nothing in the settings except the canvas's `state_ref`. Every other value is the stored answer's, with its stored source.
- **What is recorded:** `rerun_cause: data_changed`.

Everything else is 9.2 steps 3 to 11. It runs as the person who made the write (the 11-19 ruling), checks every value again, gets an `outcome` per answer, and stores a new answer and never overwrites one (16.7.3). Once this covers the plan case, the unused plan refresh routes go (16.7.4).

### 9.5 Refusals of the route itself

| when | status | `cause` / detail | outcome |
| --- | --- | --- | --- |
| a forbidden companion, or an unknown key in `rerun` (incl. `measure`, `verb`) | 422, before the stream | `rerun_body_refused` | none: nothing ran |
| a binding the measure doesn't declare, a filter param in `bindings`, or a `filters` dimension that isn't a filter param (checked once `of` is loaded) | 422, before the stream | `rerun_body_refused` | none: nothing ran |
| `of` not found, or not the caller's | 404, before the stream | "no such answer", one text for both | none |
| `of` not the newest in its fold | 409, before the stream | `rerun_not_newest`, with the newest id | none |
| a value refused, or an input refused or unavailable | on the stream | 8.5 steps 1 to 3 | `value_refused` |
| the measure is gone | on the stream | `measure_gone` | `value_refused` |
| the measure changed | on the stream | `measure_changed` | `measure_refused` |
| an overlay refusal | on the stream | 8.5 steps 5 to 8 | as 8.5 |

The four refusals before the stream run before admission, so they take no slot and store no answer.

### 9.6 Tests, each with its control (beyond 3.4's rows)

| rule | the test removes it and expects red | the control |
| --- | --- | --- |
| a re-run makes no model call and no routing call | `/find_compatible_verbs`, `/route_intent` or the model client called (doubles that fail if called) | a first question, which still calls them |
| a forbidden companion is refused | `askable_pick` beside `rerun` ignored (one case each for the six fields) | `rerun` alone, which answers |
| only the newest is re-run | an older answer in the chain re-run | the newest, which re-runs |
| a param left out keeps its stored value (cortex) | an unknown kind left out reset to its default and recorded `default` | a known kind that is changed, which is `picked` |
| a kept value is still checked | a stored value no longer in the person's options, left out, runs | the same value still in the options, which runs |
| a filter param in `bindings` is refused before the stream, 422 `rerun_body_refused` | `org` sent in `bindings` accepted (or refused on the stream as `value_refused`, storing an answer) | `org` sent in `filters`, which runs |
| a list is checked element by element, never narrowed (gov) | a kept `[a, x]`, with `x` no longer in the options, runs on `[a]` | `[a, b]`, both in the options, which runs on `[a, b]` |
| exactly one of `options` and `search` | a param served with both, or neither | a 3-value param (options only) and a 60-value param (search only) |
| an unchanged value keeps its source | every re-run value recorded `picked` | a changed value, which is `picked` |
| `accepted_at` is the admission time | stamped when the run finishes (a run held by a double past admission) | a run that isn't held: the two stamps are equal to within the hold |
| a refused re-run is stored with its outcome | the refused re-run stores nothing, so a reload loses the refusal | an applied re-run, stored with `applied` |
| the search reply is the same for absent and unseen | the two replies differ in status, shape or `next` | a value the person can see, which is returned |
| the search shows no count | a total, or `next` when no more authorised matches exist | `next` when more authorised matches exist |
| `controls` only for the owner, on the newest | `controls` served to a reader who isn't the owner, or on an older answer | the owner, on the newest |

### 9.7 Still open

- **The answer-slot exemption** (9.2 step 8): waits for perf's burst.
- **The inline limit of 50** (9.3): settled. It is the server's number, and cortex draws whichever of the two it is served.
- **Can an archived answer be re-run?** Lane 1 proposes yes: archive hides and never revokes (the body route's own rule), and the re-run is checked in full regardless. gov has no need-to-know objection. It is the architect's call.

## 10. Controls on the card

(cortex, 2026-12-04, copied in as cortex sent it; its sections 1 to 10 are 10.1 to 10.10 here.)
It replaces cortex's proposal of 2026-12-03, "what each phase mapped to", whose four decisions are carried
into 10.8. Read from cortex-ui `b67a513` and invincible-agent `origin/master` at `4aebadde`, by reading code;
no server was called.

### 10.1 In short

The answer card gets one panel, "How this was read", with a row for each phase: **Subject**, **Action**, **Settings**.

- **The Settings row is where the controls are.** Every parameter the measure declares is drawn as a control, set to
  the value the run used: period, version, group by, filters, the subject. The row says where each value came from:
  you said it, you picked it, or it was a default.
- **Changing a control re-runs the same measure down the direct path with the new settings.** There is no model call
  and no new question. The result is replaced in place on the same card.
- The concepts list ("Ontology Map") is removed, as in the 12-03 proposal.

Cortex lists no measures, parameters or values of its own. **Every control is drawn from what the server declares for
that answer**, and every option offered is one the server says this person may choose.

### 10.2 What exists today, and what is missing

Most of the route already exists:

- **A pick from the menu already skips the model.** `askable_pick: {verb, bindings}` goes down the direct path
  (`gateway.py` at `4aebadde`, about lines 9147 and 10939). The server takes the verb from its own list, and the cell
  is checked again on dispatch.
- **Measures declare their parameters.** Each is declared as `{name, kind, type, required, referent?, values?,
  default?}`, derived from the function's signature, and period values come from the loaded data
  (`with_live_vocabularies`).
- **The finished answer records the values used.** These are `resolved_intent`, `bound_slot_sources` and
  `slot_resolution`.
- **An answer already replaces its question in place, as a new stored answer linked by `derived_from_artifact_id`
  (`askFold.ts`).** *(Added at cortex's correction, 2026-12-04, section 16.)*
- **Every stored change reaches every open screen through Electric and redraws by id.** *(The same correction.)*
- **A plan refresh loop exists on the server** (`GET /plan/state_version`, `POST /plan/measure/{fn}`), **but stores
  nothing and has no client on master.** *(Added from 16.5, 2026-12-04.)*

What is missing:

| Missing | Why it matters | Whose |
|---|---|---|
| Cortex is never sent a measure's parameter declarations. `/askable_measures` has no slots | Nothing to draw a control from | Lane 1 / fin |
| No labels on parameters or values | Controls would show `program_id`, `org` | fin (declaration) |
| A parameter takes one string. `bindings` is `Record<string, string>` | Several dimensions at once, and filters, don't fit | Lane 1 + fin |
| No record says which values were defaulted | A default can't be shown, and so can't be changed knowingly | Lane 1 |
| A pick can't say which answer it changes. The server refuses `askable_pick` beside `answering_artifact_id` | A re-run has no link to the answer it replaces | Lane 1 |
| `slot_resolution` on the direct path is an unparsed string, and the picked label is lost (12-03 ask 6) | The controls read that record. Lane 1's item 4 | Lane 1 |
| No server route recomputes a stored answer. ADR-0042's `/artifacts/reevaluate` was never built; the client trigger was deleted in cortex-ui PR #31 (cortex's correction, 2026-12-04) | Only needed for a live view whose state moves with the same settings (ADR-0042). A re-run with new settings doesn't use it; it is a new stored answer | No one: the overwrite case is withdrawn (16.7.3), and a refresh on moved data is a new answer down the re-run route (updated at cortex's request, 2026-12-04) |

### 10.3 The sketch: a table

Composed values. The dimension names are made up for the sketch, and none is a declared one.

```
┌ Burn rate · Notional Program Meridian ───────────────────────────────┐
│ HOW THIS WAS READ                                          details ▸ │
│ ✓ Subject   Notional Program Meridian          [ change ▾ ]          │
│ ✓ Action    Burn rate                                                │
│ ✓ Settings                                                           │
│    Period     [ FY26-Q3 ▾ ]                     you said "Q3"        │
│    Version    [ Actuals ▾ ]                     default              │
│    Group by   [ Organisation × ] [ Cost type × ] [ + ]               │
│    Filter     Organisation is [ North × ] [ South × ] [ + ]          │
│                                                                      │
│  Organisation  Cost type    Spend      Budget     Burn               │
│  North         Labour       1.20M      1.50M      80%                │
│  North         Material     0.40M      0.35M      114%               │
│  South         Labour       0.90M      1.00M      90%                │
│                                                                      │
│  as of 2026-11-30 · 3 rows · ran in 1.4 s (no model call)            │
└──────────────────────────────────────────────────────────────────────┘
```

- **Group by** is an ordered list. Each dimension adds a column at the left, in order. `+` offers only the dimensions
  the measure declares that aren't already chosen. `×` removes one.
- **Filter** has one line per dimension, "is one of". The `+` on a line offers that dimension's values this person may
  see. A filter on a dimension not grouped by still narrows the total.
- **The rows keep the drill, the as-of and the evidence they have today**; the platform still supplies them (fin's
  section 1).

### 10.4 The sketch: a chart

```
┌ Burn rate · Notional Program Meridian ───────────────────────────────┐
│ ✓ Settings                                                           │
│    Period     [ FY26-Q1 → FY26-Q3 ▾ ]                                │
│    Group by   [ Organisation × ]  as bars                            │
│               [ Cost type × ]     as colour       (a chart takes 2)  │
│    Filter     —  [ + ]                                               │
│                                                                      │
│     ▇▇            ▇▇                                                 │
│     ▇▇ ▆▆         ▇▇ ▆▆        ■ Labour   ■ Material                 │
│     North         South                                              │
│  as of 2026-11-30 · ran in 1.2 s (no model call)                     │
└──────────────────────────────────────────────────────────────────────┘
```

- **A chart takes as many group-by dimensions as its presentation declares,** here two: bars, then colour. Cortex
  doesn't decide the limit. The presentation's declaration states it (fin's section 1), and the control shows it.
- A third dimension can't be added to this chart. The `+` says why and offers "show as a table", but only if the
  measure declares a table presentation.
- A period range is drawn only where the parameter declares a range. Otherwise it is a single choice.

### 10.5 While it re-runs, and when it can't

```
│ ✓ Settings   Group by [ Organisation × ] [ Cost type × ]  updating…  │
│  (the old result stays, dimmed, until the new one arrives)           │
```

- **The old result stays on screen, dimmed, and is replaced only when the new one arrives.** It never blanks.
- **A newer change supersedes an older one in flight.** Cortex keeps only the result of the latest change (by its run
  id). A late answer from an earlier setting is never drawn.
- **On a re-run, Subject and Action show as carried** ("– not chosen again: same question"). This is the "already
  known" row C of the 12-03 sketch. Only Settings changes.
- **A refused value:** the control shows the server's reason beside it and goes back to the last value that ran. The
  result stays as it was, labelled "still showing the previous settings".

```
│    Filter   Organisation is [ East ⚠ ]  not available to you         │
│    (still showing the previous settings)                             │
```

- **A failed re-run** uses the same failure card as any other answer, inside the card, with its trace id.
- **A parameter with no options served is drawn as text, not as a control.** Cortex never offers a value the server
  didn't.

### 10.6 The wire

This is the part to agree with Lane 1's re-run section. **Field names are proposals**; the layout is what matters.

#### 10.6.1 What the server sends, on the stored answer

**Amended 2026-12-04 (10.11):** the stored answer holds no `options`. They are worked out for the person when the card
is read, and long lists use a search route.

A `controls` block on the stored answer, not only on the stream, so a reload draws the same controls:

```json
"controls": {
  "of": "<this answer's artifact id>",
  "measure": "<verb, as /askable_measures lists it>",
  "interface_version": "<the measure's declared version>",
  "params": [
    { "name": "period", "label": "Period", "kind": "one",
      "options": [{ "value": "FY26-Q3", "label": "FY26 Q3" }],
      "value": "FY26-Q3", "source": "spoken", "required": true },
    { "name": "group_by", "label": "Group by", "kind": "many", "ordered": true, "max": 2,
      "options": [{ "value": "org", "label": "Organisation" }],
      "value": ["org"], "source": "default" },
    { "name": "filter", "label": "Filter", "kind": "filter",
      "dimensions": [{ "name": "org", "label": "Organisation",
                       "options": [{ "value": "N", "label": "North" }] }],
      "value": [{ "dimension": "org", "in": ["N"] }], "source": "picked" }
  ],
  "rerun": "allowed"
}
```

- **`options` are the values this person may choose, worked out by the server for this person.** A control can only
  offer what the person is already entitled to see, which is gov's check. Cortex filters nothing itself.
- **`value` is what the run actually used,** defaults included, with `source` set to one of `spoken`, `picked`,
  `supplied` or `default`. This is 12-03 ask 5.
- **`kind`:**
  - `one`: one value.
  - `many`: several, with `ordered` and `max`.
  - `filter`: "is one of", per dimension.
  - `range`: from and to.

  An unknown `kind` is drawn as text and not offered as a control, so a newer server doesn't break an older cortex.
- **`rerun`:** `allowed`, or a reason sentence when it isn't. Cortex draws that sentence and no controls.
- **Absent, `null` and empty differ.** No `controls` means "an older server", so the card is as today. `params: []`
  means the measure takes no settings.
- **Long lists.** A dimension with thousands of values needs a search route instead of an inline list. That is an open
  question for Lane 1.

#### 10.6.2 What cortex sends on a change

```json
"rerun": {
  "of": "<the artifact id shown>",
  "bindings": { "period": "FY26-Q3", "group_by": ["org", "cost_type"] },
  "filters": [{ "dimension": "org", "in": ["N", "S"] }]
}
```

- **The whole set, not the change.** Each request stands alone, so the server checks every value every time, and a
  lost earlier request can't leave a half-applied state.
- **There is no measure in the body.** The server reads the measure from the stored answer `of`, after checking that
  answer belongs to the caller. A re-run can change settings but never the measure.
- **Sent with the same cell** (`active_persona`, `active_domains`) as every turn. The need-to-know check runs on this
  request as on any other.
- No `message`, no `askable_pick`, no `answering_artifact_id` and no `seed_panel` go beside it. The server refuses any
  of them alongside it.
  *(Added at gov's review, 2026-12-04, with cortex told: a `measure` or a `verb` in the body is refused too. See
  3.4.)*
- `bindings` widens from `string` to `string | string[]` for this field only. `askable_pick` keeps its own type.

#### 10.6.3 What comes back

The same stream as a pick today. A new stored answer carries `rerun_of: "<of>"` and its own `controls`. Cortex
replaces the card's content with it, in place.

**A question for the architect: is a re-run a new stored answer, or does it overwrite the old one?** I recommend a new
one linked by `rerun_of`, which is decision 5 in 10.8. Overwriting loses the record of what was shown before. A new one
keeps an audit, and the card still shows only the latest.

### 10.7 Speed

The point of the design is that only the first question pays for the model. A re-run's cost is the direct path's:
verify the route, then call the engine. **perf's measurement of that path after the sandbox roll is the number this
design rests on.** Under about 2 s, a change can run as soon as it is made. Much slower than that, and filters need an
"Apply" button. Cortex shows each re-run's time on the card, as in the sketches.

### 10.8 Decisions for the architect and Chris

**Ruled 2026-12-04:** the architect's answers to all eight are in 10.11.

From the 12-03 proposal, unchanged:
1. **Draw the panel on finished answers first, before the live phase reports exist?** Recommend yes.
2. **The new panel replaces the Routing card?** Recommend yes.
3. **Keep the strip at the foot of the answer?** Recommend yes.
4. **Confidence numbers only in details mode?** Recommend yes.

New:

5. **A re-run is a new stored answer linked by `rerun_of`, not an overwrite.** Recommend a new answer.
6. **A change runs as soon as it is made, or after "Apply"?** Recommend as soon as made, if perf's number allows it.
7. **Are controls always shown, or behind a "change" toggle?** Recommend always shown on the newest answer, and read
   only on older answers in the chain. An old card that changes when touched would be confusing.
8. **The subject as a control** (switch to another program). Recommend yes, but only when the server serves that
   person's choices of subject. Otherwise it is text.

### 10.9 Steps, if approved

| Step | What a person gets | Needs |
|---|---|---|
| 1 | The panel on every finished answer, read only, with settings and where each came from. The concepts list is removed | The `slot_resolution` fix. A stored answer to test against |
| 2 | Settings become controls. A change re-runs in place | `controls` (10.6.1), the re-run route (10.6.2), labels |
| 3 | Several dimensions and filters | fin's group-by, `bindings` widened |
| 4 | Live phase reports while the first question runs | 12-03 asks 1 and 2 |

*(fin, 2026-12-04: the architect has ruled a build order (14.1). Steps 1 to 3 here are its first three. Its fourth is refresh when the data underneath changes (16.7), and its fifth a canvas-wide setting. The live phase reports, row 4 above, are not in the ruled order. It is kept, held as unordered: placement awaits the architect; cortex recommends step 6, after the canvas-wide setting (14.2).)*

*(fin, 2026-12-04: labels move to step 1, at the architect's ask (1.7). Step 2 still needs them, and finds them there.)*

**Checks for each step:**
- Tests against a captured stored answer, not a composed one.
- For step 2, a seal that cortex sends back only values the server offered.
- A sandbox look before the step is called done.

### 10.10 What this does not do

- It adds no model call and changes no prompt. A re-run never asks the model anything.
- A control can't change the measure, and can't offer a value the server didn't serve for this person.
- Cortex holds no list of dimensions, measures or customers. Everything drawn is declared by the deployment and
  served by the server.

### 10.11 Addendum 2026-12-04 (cortex): the architect's answers, via Chris, and what they change in 10.6 and 10.8

**Decisions (10.8):**
1. Yes.
2. Yes.
3. Yes.
4. Yes.
5. A re-run is a new stored answer linked by `rerun_of`. **The answers list shows one entry per chain, the latest,** so
   ten changes don't make ten entries. That is new cortex work, in step 2.
6. A change runs as soon as it is made if perf measures the direct path under about 2 s. Otherwise filters get an
   "Apply" button. Chris may overrule.
7. Controls are always shown on the newest answer, and read-only on older ones. Chris may overrule.
8. Yes, where the server serves that person's choices.

**The wire layout (10.6.2) is approved:** the whole set each time, no measure in the body, and the server reads the
measure from the stored answer. Field names are to be agreed between Lane 1 and cortex.

**10.6.1 changes: options are worked out when the card is read, never stored.** A stored list would keep offering
values after a grant is withdrawn. So:
- The stored answer keeps what the run used: per parameter `name`, `label`, `kind`, `value` and `source`, plus
  `measure`, `interface_version` and `rerun`. It holds no `options`.
- The options come from a read the card makes for this person at the time, keyed by the stored answer: "what may I
  choose for answer X". A long list is a search route, not an inline list; Lane 1 proposes it in the note.
- Cortex draws a parameter as a control only once that read has answered. Until then, and if it fails, the value is
  shown as text with the read's reason. A setting the person can no longer choose still shows the value the old run
  used, marked as no longer offered.
- The re-run request is checked again in full regardless. The read only decides what is offered; it never authorises.


**Cortex, after gov's review (2026-12-04): two consequences for the card.**
- **"Not yours" and "no such answer" get one refusal, so the card says one thing for both.** It reads "This answer
  can't be changed from here", shows the server's reason, and makes the controls read-only. Cortex never words it as
  "deleted" or "not permitted", since either would tell the person which of the two it was.
- **No count of unseen values.** The search control shows only what the route returns. It shows "more…" only if the
  route itself says more authorised values exist. Cortex never shows "N hidden", and never infers a total from the
  page size.

## 11. The cost of the direct path, by stage

**Part 1: the six picks on 0.4.96** (perf's packet of 2026-12-04, sha256 prefix ad6ff932ef5b, word for word; its headings numbered here). Part 2, the picks on a healthy cluster and the side-by-side test at N=4, follows in 11.5 to 11.7 and replaces part 1's times. Part 3, the picks at 4, 5 and 7 at once, follows in 11.8 to 11.13 and replaces part 2's side-by-side test at N=4.

**Source:** perf's harness run `run-0496-pick5`, 16:37:23–16:46:59Z. The person is alice (cell PROGRAM_FINANCE_ANALYST / PROGRAM_FINANCE), the measure mesh:finVarianceDrivers, the program NP-MERIDIAN. The ticket figures are from fin's packet of 12-04 (`...the-empty-bindings-pick-was-a-timed-out-read-ticket.md`).

### 11.1 Times against the 2 s target

| pick | total | door | route decision at | locating ≈ rendering |
| --- | --- | --- | --- | --- |
| 1 (the first) | 53.1 s | 8.5 s | 21.8 s | 31.3 s |
| 2 | 47.0 s | 8.6 s | 19.8 s | 27.3 s |
| 3 | 36.8 s | 10.5 s | 26.5 s | 10.3 s |
| 4 | 37.0 s | 6.5 s | 23.6 s | 13.3 s |
| 5 | 60.0 s | 13.5 s | 30.7 s | 29.3 s |
| 6, UI form (`bindings: {}`) | 222.1 s | 8.5 s | 83.2 s | 138.9 s (after 67.4 s of "waiting") |

**The filled picks (1–5):** p50 **47.0 s** and worst **60.0 s**, against 2 s, about 24–30× over.
- The door alone, median 8.6 s, is more than 4× the target.
- Each of the five returned the same 5,465-character KNOWLEDGE_DOCUMENT.

**Stage to read first: the read ticket.** engine-fin's six reads in this window waited 2.4–8.4 s for the ticket (mean 5.1 s) and scanned in under 0.2 s. The ticket is inside "locating". perf can't split it further from outside.

### 11.2 The UI form: what a person sees

- **The card:** a "which one" with **0 options**, after 222 s.
  - ELICITATION, slot_elicitation / ask, slot-unfilled.
  - free_text_reason no_provider, option_source none.
  - Trace 71542428124f43328d950b969f0c54c3.
- **Cause (fin's read):** engine O's enumerate for fin#Program gave up at engine-fin's 5.0 s `timeout_s`, and the ticket took 6.4 s.
- **Consequence:** while tickets take this long, **every** empty-bindings finance pick shows 0 options.
- **This is the form the UI actually sends** (`AskableMeasures.tsx:290` → `useInterviewAgent.ts:687`; popover `InputBar.tsx:268`). The filled-pick figures above describe a form the UI doesn't send today.

*(fin, 2026-12-04: the three UI files cited in 11.2 are in the cortex-ui repo.)*

### 11.3 Does a filled pick call the model? (for §9.2 step 8 / §9.7)

- **Langfuse:** no evidence. It holds no record for any trace sent after about 16:19Z, the picks included.
  - Control: the same read of this morning's traces returns 22 records, 5 of them model calls, each.
  - So the records are missing and the read is not what failed. perf's "model_calls=0" from the harness is an empty read, not a count.
- **Pod logs** (Lane 1's read, 16:37:20–16:47:00Z): **0** model-call lines in every iagent pod.
  - Control: engine O logged its 4 calls in that form during the risk pair.
  - Limit: the control proves the log form for engine O only.
- **perf's statement for §9.7:** on the pod-log read, with that limit, the five filled picks made no model call. It is not confirmed by traces.

### 11.4 Not yet measured: the side-by-side test

The side-by-side test **didn't run**, and Chris is holding it. A lookup fault from about 16:20Z failed every engine A question, and the window was stopped at 17:11Z. Until it runs, perf has:
- no N=4, 5 and 7 times;
- no admitted or queued times;
- no figure for how long the 5th–7th wait;
- no busy refusal.

So the choice between (i) one slot per canvas change and (ii) direct re-runs bypassing admission is **not yet recommended**. Part 2 of §11 follows when the test runs.

The over_periods group still counts as a sample-data floor (4.3.1 b), as agreed.

**Part 2: the picks on a healthy cluster, and N=4** (perf's packet of 2026-12-04, sha256 prefix 074d719ab1ae, word for word; its headings numbered here).

**This replaces part 1's times.** Part 1 measured 37–60 s during the lookup fault. These runs are on the same release (0.4.96) and the same person, measure and program as part 1, after the fault cleared:
- the six picks: `run-0496-r2-pick6`, 22:25–22:27Z;
- the side-by-side test: `run-0496-r2-burst4`, 22:45–22:47Z.

### 11.5 Times against the 2 s target

| pick | total | door | door → route decision | rendering |
| --- | --- | --- | --- | --- |
| 1 (the first) | 1.87 s | 0.50 s | 1.13 s | 0.23 s |
| 2 | 1.52 s | 0.53 s | 0.81 s | 0.18 s |
| 3 | 1.99 s | 0.43 s | 1.33 s | 0.23 s |
| 4 | 1.53 s | 0.44 s | 0.88 s | 0.21 s |
| 5 | 1.82 s | 0.47 s | 1.09 s | 0.26 s |
| **median of 1–5** | **1.82 s** | 0.47 s | 1.09 s | 0.23 s |

- Within the door → route decision time, the locating stage alone has a median of 0.23 s. The gateway's own span, `bff.orchestrate`, has a median of 1.50 s.

- **The filled picks meet 2 s.** All five are at or under 2.0 s.
- Each returned the same 5,465-character answer as in part 1.
- **The read ticket is no longer the story.** Locating, which holds the ticket, now takes 0.23 s against part 1's 10–31 s.

### 11.6 The UI form (`bindings: {}`)

- **5.74 s**, with 0 model calls.
- Stages: door 0.47 s; waiting 0.45 s; locating 4.70 s (retrieving 3.93 s within it); composing 0.92 s.
- Spans: `bff.orchestrate` 5.44 s; `supervisor.execute_subtask` 2.79 s; `generate_ui_payload` 0.69 s; `synthesize_stateful` 0.30 s.
- **The card:** a "which one" with **5 options**, option_source `enumeration`.
  - Part 1 had 0 options, with free_text_reason `no_provider`.
  - The enumerate for fin#Program now answers inside engine-fin's 5 s `timeout_s`.
- **The form the UI sends today is about 3× the 2 s target.** Most of it is retrieving.

### 11.7 Does a filled pick call the model? (for §9.2 step 8 / §9.7)

**No. It's now counted.**
- Langfuse holds records again. The warm-up returned 23 records, 4 of them model calls.
- Each filled pick has 1 record (`bff.orchestrate`) and **0 model calls**. The UI form also has 0.
- **Lane 1's pod-log read for 22:25–22:28Z:**
  - engine A: nothing but health checks;
  - engine O: clean;
  - engine-fin: 18 lines, no ReadTimeout.

Part 1's caveat no longer applies: this is a count, not an empty read.

**Part 3: picks alone and at 4, 5 and 7 at once** (perf's report to Chris and the architect of 2026-12-05, sha256 prefix f31a613c4883, word for word from "In short" to its section 4; its headings numbered here; the placed files it names are cited by author, date and sha256 prefix, as elsewhere in this note). It replaces part 2's sections 4 and 5, which were 11.8 and 11.9 here. Section numbers inside its text are the report's own: its 1 to 4 are 11.10 to 11.13 here. Its section 5, "Next", is perf's working list and is left out.

### 11.8 In short

- **The extra time is one stage: the pick's direct dispatch.** It takes 1.08 s alone, 6.75 s at 4, 6.70 s at 5 and 9.88 s at 7 (medians). The door adds another 0.6–1.4 s. Nothing else moves by more than 0.75 s.
- **The picks in a run finished together, not in sequence.** All picks in a run finished within 1.3–2.2 s of each other. At N=7, four of them finished in the same 10 ms.
- **Running them at once bought no throughput.** The last pick finished at about the time that one-at-a-time handling would have reached anyway. Meanwhile it delayed the first result from about 1.8 s to 7–10 s.
- **Picks never reach admission.** A pick with its program already chosen skips the admission reserve, so N=7 gave no "busy" refusal and can't give one. Option (ii), "bypass admission", is already how picks run today.
- **The finance engine's read ticket** took a median of 0.36 s alone, 1.39 s at 4, 1.00 s at 5 and 1.27 s at 7 (fin's read of engine-fin's logs, section 3). It is about a fifth of the extra time. Most of the ticket's growth comes before the central gateway sees the request.

### 11.9 The runs

All on chart 0.4.96, as alice (PROGRAM_FINANCE_ANALYST) asking mesh:finVarianceDrivers for NP-MERIDIAN, with the program already filled. Every pick returned HTTP 200, made 0 model calls (1 Langfuse record each) and showed no stall or retry. Every gate before and after read Restate 0, engine E 0 and Dagster 0. The host A ledger is unchanged at 1731 of 2,000.

| run | sent (UTC) | picks | harness dir |
| --- | --- | --- | --- |
| alone | 12-04 22:25:12–22:25:39 (one every ~6 s) | 5 | `run-0496-r2-pick6` |
| 4 at once | 12-04 22:45:49 | 4 | `run-0496-r2-burst4` |
| 5 at once | 12-05 04:18:45 | 5 | `run-0496-r3-burst5` |
| 7 at once | 12-05 04:21:10 | 7 | `run-0496-r3-burst7` |

### 11.10 Stage by stage, side by side (medians, seconds)

| stage | alone | 4 at once | 5 at once | 7 at once |
| --- | --- | --- | --- | --- |
| door (send → first event) | 0.47 | 1.91 | 1.07 | 1.40 |
| **direct dispatch** ("understanding" done → "locating" starts) | **1.08** | **6.75** | **6.70** | **9.88** |
| locating → route decision | 0.00 | 0.00 | 0.01 | 0.01 |
| route decision → answer (rendering) | 0.23 | 0.31 | 0.36 | 0.98 |
| **total** | **1.82** | **8.94** | **8.14** | **12.27** |
| range of totals | 1.52–1.99 | 8.06–9.33 | 7.12–8.51 | 10.05–12.28 |

**Which stage holds the extra time:** the direct dispatch. It adds +5.7 s at 4, +5.6 s at 5 and +8.8 s at 7. The door adds +0.6 to +1.4 s. Rendering adds up to +0.75 s, at 7 only.

**What the direct dispatch is** (read from the 0.4.96 code, `src/iagent/gateway.py` at tag `invincible-agent-0.4.96`):
- It is one synchronous call, `dispatch_pre_resolved`, run in a worker thread.
- It covers the route check, the call to the finance engine (and with it the engine's read ticket and data access) and the answer it returns.
- Its own stage events ("locating", "verifying_route", "calling_engine") are sent only after the whole call returns. That is why locating and calling_engine read about 0 s from outside.
- The events carry their real elapsed times (`elapsed_ms`), but perf's harness doesn't keep that field. So perf can't split the 6–10 s between the route check, the ticket and the engine from these runs. That is a harness fix on perf's side; the product needs no change.

**The door** is everything before the first event. On a pick that includes the lookup of the chosen program, which now runs ahead of the stream. It grows under concurrency too, but by about a sixth as much.

### 11.11 Together or in sequence

Finish times, in seconds after the burst was sent:

| run | finishes | spread |
| --- | --- | --- |
| 4 at once | 8.06, 8.55, 9.33, 9.33 | 1.27 s |
| 5 at once | 7.12, 8.14, 8.14, 8.51, 8.51 | 1.39 s |
| 7 at once | 10.05, 10.84, 11.02, 12.27, 12.28, 12.28, 12.28 | 2.22 s |

**They finished together.** If the picks had been handled one after another at the single-pick time, the finishes would have spread by about 5.5 s at 4 and about 11 s at 7, each about 1.8 s after the last. Instead each run finishes in a cluster, with pairs and a group of four on the same instant. That pattern fits a resource the picks share and wait on side by side, such as processor time in the gateway or the finance engine. It doesn't fit a queue. Section 3 and the architect's newer order (section 5) are how that gets named.

**Throughput:**

| run | last finish | one-at-a-time at 1.82 s each |
| --- | --- | --- |
| 4 | 9.33 s | 7.3 s |
| 5 | 8.51 s | 9.1 s |
| 7 | 12.28 s | 12.7 s |

Concurrency did no better than one at a time; the work is effectively shared.

**This corrects perf's 12-04 reading.** The window report §4 and the fin packet §4–§5 said the four "fit being handled one after another". They weren't: they ran side by side and slowed each other.

### 11.12 The finance engine's read ticket, in each run

**Filled 12-05 from fin's and Lane 1's reads of the pod logs** (perf can't read them):
- fin: fin's packet to perf of 2026-12-05, sha256 prefix aefe65e09d13;
- Lane 1: Lane 1's report to Chris and the architect of 2026-12-05, sha256 prefix 17f9d7b19f66.

The figures are engine-fin's own `ticket_ms` and `scan_ms`, as median (range), in seconds:

| run | window (UTC) | ticket | the central gateway's handler | scan (5.7 KB) |
| --- | --- | --- | --- | --- |
| alone | 12-04 22:25:12–22:25:39 | 0.36 (0.36–0.49) | 0.23 | 0.09 |
| 4 at once | 12-04 22:45:49–22:46:00 | 1.39 (1.25–2.10) | 0.22–0.28 | 0.22 (0.15–0.88) |
| 5 at once | 12-05 04:18:45–04:18:55 | 1.00 (0.81–1.58) | 0.18–0.49 | 0.93 (0.32–1.10) |
| 7 at once | 12-05 04:21:10–04:21:23 | 1.27 (1.01–2.73) | 0.15–0.24 | 1.22 (0.63–1.52) |

**What it shows:**
- **The ticket's growth isn't inside the central gateway.** Its handler (Topaz, then the broker) stays at about 0.2 s in every run. The added time comes before the gateway sees the request: 0.95–1.77 s at N=4, against 0.13 s alone. Reading, not measured: that span is `ticket_ms` minus the handler, and fin and Lane 1 read it as engine-fin's client build and connect; nothing times those steps directly.
- **The broker handled the tickets one at a time; the scans overlapped.** At N=5 the broker's responses came about 80 ms apart, which fits one-at-a-time handling on its event loop (fin's reading), yet each ticket's handler still stayed near 0.2 s. The scan of the same 5.7 KB frame grew tenfold, which fits work done side by side in engine-fin. Both are readings of log timing, not measurements of the cause.
- **Before reading, requests waited in engine-fin.** At N=4, reads 2–4 started 2.6–3.2 s after their requests arrived, around when read 1 finished.
- **Engine-fin's share of the dispatch.** The ticket and the scan together are about 0.5 s alone and about 2–2.5 s under load. The rest of the 6.7–9.9 s is the hand-off to engine-fin (0.1 s alone; 1.7–3.3 s under load), the wait before the read, and the time after the read (Lane 1).

perf's joint report to Chris and the architect of 2026-12-05 (sha256 prefix 827305001113) covers why, with the limits and the proposed changes.

For scale: on 12-04, during the lookup fault, engine-fin's reads waited 2.4–8.4 s for the ticket (fin's packet). After the fault cleared, a single pick's whole direct dispatch took 0.81–1.33 s.

### 11.13 How a canvas change should be admitted (perf's recommendation)

**What the data say:**
- Picks bypass admission today.
- Running K picks at once makes every card wait about K × 1.5 s, and finishes no sooner than running them one at a time.
- Admission's queue is built for model-call answers, which take 40–70 s. A pick makes no model call.

**Recommendation.** Option (i), with two conditions:
1. **One admission per canvas change, not per card.** It takes no place in the model-answer queue, so a change never waits behind a 50 s answer. That keeps Decision 6, "a change runs as soon as it's made".
2. **Within the change, run the cards with a small fixed concurrency** (1 or 2), and stream each card as it finishes.

At the measured rates, a change that re-runs 7 cards would show:

| | first card | last card |
| --- | --- | --- |
| today (all 7 at once) | about 10 s | about 12.3 s |
| one at a time | about 1.8 s | about 12.7 s |

The cap loses nothing measured and gives the person a first card about five times sooner.

**Limits of this recommendation:**
- It rests on one person, one measure and one program, on a quiet cluster.
- It doesn't cover a change that re-runs cards needing the model.
- It doesn't cover two people changing canvases at once. Then the cap would need to be across the gateway, not per change.
- If the cause of the sharing is removed (section 5), the per-card cost falls and the cap matters less. The ordering argument still holds.

**Not measured:** what happens when a newer change arrives while an older one's cards are still running (cancel or finish).

## 12. Review: need-to-know, controls, authorised rows

(gov.) gov's checklist, sent before the first draft so that the draft can answer it. For each
point, gov asks for a test that fails if the rule is removed, paired with a control.

1. **Need-to-know on every re-run.**
   - A re-run carries the person's verified bearer, and the grants are asked again, every time.
   - The card's state and its control values are untrusted input. They are never proof of a
     grant.
   - No authorised row set is reused across runs. If one is cached at all, the note gives the key
     (person, grants, question) and the expiry.
   - A re-run cannot change the measure or the verb. That would be a new question, and it goes
     through the full path.
2. **A control can never widen what the person sees.**
   - Each control value is checked against the dataset's declared dimensions and against the
     person's grants.
   - An unknown parameter or value is refused, never ignored.
   - Grouping and filtering are allowed only on dimensions the person could see.
   - The note says what stops inference by aggregation: a group-by or a filter on an attribute
     hidden from the person, and small cells if they matter.
3. **An overlay gets only authorised rows.**
   - **Enforced by the engine, and tested:** the engine passes the overlay only rows that are
     already filtered by the person's grants on this run.
   - **Enforced by the engine, and tested:** any drill or evidence id the overlay returns that was
     not in its input is refused.
   - **Held by the overlay's reviewers, and not enforced by the engine** (version 1, ruled
     2026-12-04; 1.6): the overlay opens no store, uses no credentials and makes no network call.
   - A failed overlay shows a refusal card, never a partial or unfiltered result.

## 13. Review: loading a deployment's code

(saf.) The architect's brief gave five points: the pinned commit; loading at start only; no installing libraries at run time; which libraries an overlay may rely on; and that nothing a user types can cause code to load. 1.6 holds the ruling and the rule table. This section gives what was measured, what the reviewers enforce, and what each point needs the design to say and what would test it.

**13.1 What version 1 is.** The overlay is the deployment's own reviewed code, run inside the engine's process at a full commit sha, loaded once at start. That is trust, not a sandbox. The import check is a lint.

**13.2 What the import check does, measured.** On master 4aebadde, seven modules were each loaded through the engine's real loader, by two routes: `load_measure_verbs` alone, and the engine's own import that fills its table of declared measures. Each module differs from the control only in the stated construct. The results were the same in both routes.

| module source | result | did its body run |
| --- | --- | --- |
| `import math` (the control) | loaded | yes |
| `import os` | refused: "module imports ['os']; a measure module imports only ['__future__', 'decimal', 'fractions', 'math', 'typing'] (no I/O, ADR-0053 section 3)" | not run |
| `import importlib`, then `importlib.import_module('os')` | refused, same message naming ['importlib'] | not run |
| `__import__('os')`, no import statement | loaded | yes, `os.getcwd` returned |
| `eval("__import__('os')")` | loaded | yes |
| `exec('import os; ...')` | loaded | yes |
| `__builtins__['__import__']('os')` | loaded | yes |

So 1.6's "probably get past the check" is now a fact for four routes: `__import__`, `eval`, `exec` and a `__builtins__` route all load and run. The check refuses an import statement of a module off the list, and nothing else. Reaching `importlib` without an import statement was not measured on its own; the string-built imports above already show that route. Not measured: `open`, a network call, attributes of objects the function is handed, a side effect reached through an allowed module. The calls only read the working directory; nothing tried a network, a store or a credential. The refusal is the `raise` in `measure_verbs.py` at lines 1143 to 1145, after `_impure_imports`. The probe was one lock take on the shared box (2026-12-04T04:13:24Z to 04:13:50Z).

**13.3 What the reviewers enforce, since the engine does not.** "No store, no credentials, no network", and "keeps nothing between calls", are held by the deployment's reviewers reading the code (1.6, the third row). Reviewers must also read for the four routes above, since a green lint says nothing about them. The design should say this in the contributor's guide (section 6), not leave it to be found.

**13.4 The stronger option, for Chris to choose later.** A separate process with no credentials and no network gives those rules by construction (1.6 lists what it needs). Its time cost is perf's, in section 11; this section gives no figure.

**13.5 The five points: what the design must say, and what tests it.**

1. **Pinned commit.** Say: a full 40-hex sha only, never a tag or a branch for code (a tag can move); no default; a changed pin rolls the pod; the fetched commit is compared to the pin and the digest of what was copied is recorded in the answer's evidence. The policy overlay already fetches a sha as itself and exits on a mismatch (`_helpers.tpl` 755 for the fetch, 757 to 759 for the compare and exit) but accepts a tag; code must not. Tests: a branch or tag refused at render for a code row; a fetch whose sha differs exits non-zero (mutant: delete the compare, expect red); the evidence names the commit.
2. **Load at start only.** What is true today (all read, none run): the engine builds its table of declared measures once, at import (`main.py` 550 to 557), and that build is where each row's module is imported (`measure_verbs.py` 1146). After boot the engine imports by name again on every answer, but only a module the boot already imported: `MeasureVerbRow.resolve` (334) is called per answer by the executors (1356, 1419, 1470, 1493) and `main.py` 1648 per answer in `_dataset_envelope`; both take `row.resolved_module`, a field of a boot row, so each is a lookup of a module already in `sys.modules` (inferred from how Python caches imports; not measured). `MethodRow.resolve` (`method_registry.py` 98) has no caller in `agent_fleet/` or `src/` (grep; tests not searched). One site loads late: the BFF's `/menu_blocks` (`src/iagent/menu_blocks.py` 147 to 153) calls `load_measure_verbs()` on the first request for each environment key, in the gateway's process, which runs the same import at request time. The design must say: no module is imported after boot that was not loaded at boot, in the engine and in any other process that reads the rows; call-time lookups go through the boot table or `sys.modules`; the BFF either reads the engine's table or loads at its own start. Call-time env reads, as the row loaders do for data (`measure_verbs.py` 129), are not acceptable for code. Tests, green on a correct design and red on a mutant: after boot, a full answer and a control re-run add no key to `sys.modules`; after boot, change the env var and the dir contents and the answers do not change (mutant: re-run the loader per call, expect red); a malformed overlay refuses the boot. For the BFF: its first `/menu_blocks` request adds no overlay module to `sys.modules` (red on master today, if the overlay env is set there; the design must make it green).
3. **No installing libraries at run time.** Say: nothing in the engine pod runs `pip`, `uv` or a fetch; the overlay is copied, never built; its dependencies are the image's; a `pyproject`, `requirements` or `setup` file in the overlay is refused, not run. The one run-time install in the chart today (the domain broker's start command) is not a model. Tests: a seal that greps the rendered engine and init templates for an install command (mutant: add one); an overlay carrying `pyproject.toml` refused at the copy step.
4. **Which libraries an overlay may rely on.** Say one of two things, plainly: "the allowlist is `PURE_IMPORTS` (`measure_verbs.py` 142), a review aid that refuses mistakes, and the trust is the pinned reviewed commit"; or name a restricted builtins namespace and test it. Version 1 per the ruling is the first. It must not claim isolation, given 13.2. Any wider list (numeric libraries) must be named with its reason, and every name must be installed in the image, tested by a coverage check. Tests: the seven probe modules, kept as a regression table, each asserting the measured outcome in 13.2, so a later change to the check shows as a diff to this table; if a stricter scan is adopted, the four passing modules become the mutants it must kill.
5. **Nothing a user types can cause code to load.** Say: module and function names come only from the pinned overlay's own rows, never from a request, a control value or a model's output; a control selects among functions loaded at boot, by id. The four `import_module` calls in the finance engine, each read at its site: `measure_verbs.py` 334 (per answer, name from a boot row, a cached lookup; inferred), 1146 (at boot in the engine; also at the BFF's first `/menu_blocks`, see point 2), `main.py` 1648 (per answer, same name source and same cached lookup), `method_registry.py` 98 (no caller found). Not traced: that nothing upstream of the row loaders lets a request choose the row. Tests: an id outside the boot set is refused and `sys.modules` gains no key (red if a mutant lets the id reach `import_module`); a dotted or path-like id is refused. A grep seal on `import_module`, `__import__`, `exec` and `eval` is possible only as an allowlist of these four sites by file and line, with `__import__`, `exec` and `eval` allowed nowhere in the engine; a grep of `agent_fleet/finance_agent/*.py` on master 4aebadde finds none of those three, so that part is green today (other engines not searched).

**13.6 Needed from Lane 1's section 8.** Lane 1's section 8 to state: that the engine refuses a boot when an overlay row names a module outside the pinned package; what the refusal says and where the answer's evidence carries the commit and digest (point 1); and that a malformed overlay stops the boot, not the first question (point 2). saf does not write those.

*(fin, 2026-12-04: Lane 1's 8.2 to 8.4 answer 13.6, and saf confirmed that they meet it once the gaps saf named were closed, in Lane 1's revision of 14:33Z.)*

**13.7 Still open, not answered here.** The time limit for a running function (4.2). A memory bound has no mechanism in the engine today; the design must say whether one exists.

*(fin, 2026-12-04: section 13 is accepted (14.1). The late module load in the BFF's `/menu_blocks` (point 2) is closed as part of this design, in Lane 1's section 8. fin proposes values for the time limit and the memory bound in 4.3, for saf to settle the mechanism and perf the values.)*

## 14. Decisions

### 14.1 Ruled, 2026-12-04 and 2026-12-05 (the architect, via Chris)

**Ruled, 2026-12-05 (the architect, via Chris):**
- **About two seconds is accepted for a filled pick, for now.** Reliability and need-to-know come
  first, and no lane does optimisation work on the pick path. The two measurements already asked
  for are kept as a record:
  - a pick makes 3 + G Topaz calls with the caches warm, where G is the number of groups the
    person belongs to (20 for the sandbox's analyst, who is in 17);
  - whether the finance engine was held back by its processor limit waits on one read by Chris.

  "Access-check time against group count" is on the board's list for later, with the group count
  at which a pick would pass 3 s.
- **fin builds "group by any declared dimensions" (section 3) behind tests, for step 3.**
- **One way to declare what an output's rows are about, its period and its units** is to be agreed
  by lane 74 and fin on one page, in the terms of section 18.

**Ruled, 2026-12-04, latest (the architect, via Chris), on 17.4 and section 13:**
- **Lane 1's 17.4 is accepted as the design.**
  - A server-owned table holds canvas settings. A setting that drives what several cards show must
    be known to the server, so need-to-know is checked there and a second screen sees the same.
  - A canvas change is one ordinary re-run per matching card, with the server filling in the
    canvas values.
  - Matching is by what a parameter refers to and its kind. The fixed lookup list goes.
  - It stays "step 4, after single-card controls". *(fin: read as its place in the order above,
    which is unchanged; see 17.7 and 14.2, item 10.)*
- **saf's section 13 is accepted.** The late module load in the gateway's `/menu_blocks` is closed
  as part of this design, and Lane 1's section 8 covers it.
- **The time limit and the memory bound for a running overlay function are open.** Values are to
  be proposed in the note: fin's are in 4.3.
- **Five starting positions for controls on a canvas** are given, for each lane to say where it
  disagrees (17.7).
- **perf:** six picks is right, and the sixth, with nothing filled in, is the fair baseline for
  what the menu does today.

**Ruled, 2026-12-04, later (the architect, via Chris), on section 16:**
- **Section 16 is accepted.** Chris confirms the Gantt refresh was the intended feature and was
  never completed. Nobody needs to check the sandbox.
- **The eight card decisions are no longer provisional.** They stand as ruled.
- **One mechanism.** A re-run is a new stored answer, delivered through the existing path, with
  the newest in its chain shown.
  - Decision 5 holds.
  - `accepted_at` decides which result is drawn.
  - The two new fields go into the server's table before cortex reads them (16.6).
- **Refresh when the data underneath changes is a step of its own** (16.7, asked). It goes down the
  same re-run route.
- **Nothing is built on the unused plan refresh route.** Once the re-run route covers its case, the
  note proposes removing it (16.7).
- **The build order:**
  1. the read-only panel;
  2. controls and the re-run, on one card;
  3. several dimensions and filters;
  4. refresh when the data underneath changes;
  5. a canvas-wide setting.

- **The eight card decisions** (10.8): panel first, replacing the Routing card, strip kept,
  confidence in details mode only; a re-run is a new stored answer linked by `rerun_of`, with one
  list entry per chain; a change runs at once if the direct path is under about 2 seconds,
  otherwise "Apply"; controls live on the newest answer only; the subject is a control where
  served. Chris may overrule 6 and 7. The wording is cortex's, in 10.11.
- **Options are worked out when the card is read, never stored** (10.11).
- **The wire's layout is approved** (10.6.2). Lane 1 and cortex agree the field names.
- **Long lists get a search route.** Lane 1 proposes it in section 9.
- **A re-run is refused when the measure's version or module hash has changed;** the card shows
  `measure_version` (settled by Lane 1 and fin, section 15).
- **Version 1 runs an overlay in the engine, as trusted code,** pinned to a full commit sha and
  loaded once at start. This is trust, not a sandbox (1.6).

### 14.2 Asked of the architect and Chris

1. **A `GROUPED` shape open to overlays, with two forms,** `per_group` and `over_periods`, with the
   platform doing all grouping and filtering (1.2, 3.2). fin recommends yes.
2. **Typed parameters from a closed list** (`decimal`, `integer`, `choice`, `boolean`), each with
   a default, bounds and a label (1.2). fin recommends yes.
3. **Dimension and value labels on the contract** (1.5). fin recommends yes.
4. **The kit fails a run when a mutant survives, or only warns** (4.1, step 5). fin recommends a
   warning in the kit's first version and failing from the second, once deployments have had one
   release to add cases.
5. **A refused overlay at start takes out only its own rows, or the whole engine** (4.2, Lane 1's
   section 8). Today a malformed built-in row stops the engine from booting. Lane 1 recommends the
   whole engine (8.2): with one replica, a bad pin never takes down the pod that is serving, and
   refusing only the rows would quietly empty the menu for everyone.
6. **Where the live phase reports go** (10.9, row 4), since they are not in the ruled order. Cortex
   recommends step 6, last: they need server work nobody has planned yet (12-03 asks 1 and 2), and no
   other step depends on them, because step 1's panel draws from the finished answer.
7. **Three questions from the refresh step** (16.7.5):
   - On the first drag, does the canvas move to the scenario as a whole? Cortex and Lane 1 recommend yes.
   - Do other people's answers on a scenario that moved get a stale mark, or nothing?
   - What does a commit do to open canvases on that scenario? It is outside step 4 unless the
     architect says otherwise.
8. **In version 1, an overlay's `applies_to` must be the class of the contract's `scope`** (18.2,
   refusal 4). fin recommends yes: a grant reaches an answer through its program scope, so a
   measure about another class has no grant path yet.
9. **Lane 1's two canvas questions** (17.4.6): does a change request name the canvas's answers, or
   does the server read the cards from the layout value; and does `REFERENT_CELLS` move to the
   declaration with `SHARED_SLOT_REFERENTS`?
   *(The first is answered at 17.8, 2026-12-06: the server reads the cards from the layout value.)*
10. **Numbering** (17.7). The note reads "step 4, after single-card controls" as the canvas design's
    place in 14.1's order, which is unchanged: step 4 creates the `canvas_setting` table for the
    plan a canvas shows, and step 5 adds the bar. Is that right, or does the bar move before
    refresh on changed data? *(fin and Lane 1 agree with this reading.)*
11. **(2) in 17.7: agreed by fin and Lane 1 on 2026-12-04, so no longer asked.** A canvas value
    refused for one card, whether it isn't valid or the person isn't entitled, hides the card's
    previous figures and shows the same refusal, so the card doesn't say which case it was (3.4).
    Kept here because it settles a need-to-know question. gov confirms it (gov's PR comment 7401726287, at `526aaa74`).
12. **Does opening a stored answer re-check the person's current grants?** (gov, gov's PR comment 7401726287, at `526aaa74`.) A grant
    withdrawn after an answer was computed leaves its figures reopenable in the chain and the
    answers list today. gov leans to a re-check on open, but asks that it be the architect's call.
    fin agrees it is the real question behind Lane 1's withdrawn-grant point, and that it belongs
    to every stored answer, not to the canvas alone.
13. **Can an archived answer be re-run?** (9.7.) Lane 1 proposes yes: archiving hides an answer
    and never revokes it, and the re-run is checked in full. gov sees no need-to-know objection
    (gov's PR comment 7414506126). The architect may say no.

## 15. Open questions

- **A ranking form.** A function that needs the whole set at once stays a platform shape until a
  deployment shows a case (1.2).
- **Column-level or row-level grants.** Without them, small-cell suppression adds nothing, since
  drill already shows the rows (3.4). Rows a person may total but not open would need their own
  design.
- **Settled: a menu pick skips the model on the deployed build (11.7).** On 0.4.96, each filled
  pick, and the UI form (`askable_pick` with empty bindings), made 0 model calls, counted in
  traces. Cortex's line (2026-12-04) on what the screen sends stands: "On cortex-ui 0.4.7 (and
  master), the input bar always draws 'What can I ask?'. Its 'Ask' sends askable_pick {verb,
  bindings: {}} (InputBar.tsx:268 → AskableMeasures.tsx:290 → useInterviewAgent.ts:687). … With
  empty bindings, a required parameter comes back as an ask card."
- **Two calls a re-run must not make.** Today's direct path:
  - asks engine O's `/find_compatible_verbs` before calling the engine;
  - draws the card through `/render_ui`, which can fall back to a model call (chart choice is
    still a model call: `docs/plans/chart-type-is-a-model-call-over-the-rows.md`).

  For "only the first question pays for the model" to hold, the re-run route needs neither (Lane
  1's section 9). It reads the measure from the stored answer, and the card is drawn from the
  measure's declared presentations (1.2). perf's section 11 times each stage.
- **A cached grant at the gateway.** The gateway's entitlement cache is keyed by the token (`sub`,
  `jti`) and holds until the token expires, with nothing to drop an entry when a grant is
  withdrawn. Engine-fin's program and cell checks are not cached.
  - Engine-fin's checks don't use that cache. Each ticketed read asks the asset gateway's
    authorize route, which asks the directory on every request, and `_require_cell` reads the
    directory with no cache.
  - **The window.** Until a person's token expires, the gateway's own decisions on a turn (which
    cell and which domains it runs under) can still reflect a grant that has been withdrawn. The
    chart's identity realm sets the access token's lifetime to **3600 s**
    (`helm/invincible-agent/templates/keycloak-configmap.yaml`). A deployment with its own identity
    provider states its own.
  - **gov's call (review of 2026-12-04): engine-fin needs nothing shorter, on three conditions:**
    1. The re-run and the options read both go through engine-fin's uncached checks on every
       call. A test holds this (3.4's table, with its control).
    2. The note names the window and the token lifetime, as above.
    3. Any other engine that later takes controls brings its own uncached check, or the note
       states that engine's delay as the token's life.
- **Which version a re-run is refused on.** Cortex needs, in 10.6.1, the number the server refuses a
  re-run on when it has changed. Cortex only shows it and sends it back. There are two numbers:
  - `computation.interface`, the overlay interface (1.4). It is checked once, at start (section 8).
    A change refuses the overlay at boot, never one answer.
  - `computation.version`, the measure's own version, already on every answer as
    `method.version`, beside `module_sha256`.

  **Settled by Lane 1 and fin, 2026-12-04: two numbers, two jobs.**
  - A mismatch of `computation.interface` refuses the overlay at boot and never reaches a single
    answer. Section 8 says what the log and the card say then.
  - A re-run is refused when `method.version` or `module_sha256` differs from the stored answer's,
    since the new figures would come from a different method. The server decides this and sends
    `rerun` with a reason sentence. The card never compares versions itself.
  - The card's field is **`measure_version`**. It carries `method.version`, for display only.
    `module_sha256` stays on the server, which holds the stored one.
  - So 10.6.1's `interface_version` becomes `measure_version`. Cortex agreed either way.
- **A kind for a number: agreed with cortex, 2026-12-04.** A typed decimal parameter (the CPI floor
  in 5.2) is `kind: "number"`, with `min`, `max`, and optionally `step` and `unit`.
  - Cortex draws a number input clamped to the bounds, and shows out-of-range typing as refused
    before anything is sent.
  - The value goes in `bindings` as a decimal string (`"0.95"`), never a JSON number, so it is not
    rounded on the way.
  - The server checks the range again regardless.
  - An older cortex draws an unknown kind as text, so adding it is safe.
- **Delivery builds on what exists.** The chart's `policyOverlay` already:
  - pins a full sha or a tag;
  - copies named folders from the deployment's policy repository into a read-only directory, at
    pod start only;
  - restarts the pods when the ref changes.

  It carries YAML, not a Python package. Lane 1's section 7 says what carrying a package adds.

## 16. The card update that already exists, and the re-run

(cortex and Lane 1; asked 2026-12-04.)

**The architect, via Chris, 2026-12-04:**
- The portfolio dashboard and its cards are already synchronised. A card's content is updated in
  place; the Gantt chart is one example. The interactive-answer design must account for it.
- **The default is one mechanism for updating a card in place.** A second one needs a stated
  reason.
- **Nothing already approved is built until this section is answered.** The eight decisions stand
  provisionally (14.1).

**Asked of cortex and Lane 1: half a page on the existing mechanism.**
- What triggers an update.
- What travels between cortex and the server.
- How a card's content is replaced.
- How several cards on one canvas stay in step.
- Whether each update is stored as a new answer or changes the old one.
- The files, and the PRs that added it.

**Then the choice for the re-run, with the reason:** reuse it, extend it, or keep them separate.

**Three of today's decisions to revisit in its light:**
1. **Decision 5:** a re-run is a new stored answer linked by `rerun_of`. If the existing mechanism
   does it differently, say which is right for both.
2. **A late result from an earlier change:** how it is discarded.
3. **The other cards on the same canvas** when one card's settings change. A person who changes
   the period on one finance card may expect the cards beside it to follow.

Cortex also corrects 10.2, "What exists today", to include the mechanism.

**The answer, from cortex and Lane 1 together (copied word for word from Lane 1's packet):**

By cortex (the cortex-ui half) and Lane 1 (the server half), joined by Lane 1. Read from code at cortex-ui
`76d5b58` and invincible-agent `origin/master` `4aebadde`. **Nothing here was seen on screen.**

### 16.1 What exists: cortex-ui

cortex's half stands as written in its proposal's "Addendum 2026-12-04 (2)", under "What exists". In short:

1. **Electric** (`src/lib/electric.ts`, `src/lib/electricApply.ts`, `edbea7c`; batching `1264081`).
   - One subscription per app to `answer_artifact_projection`. Every server write to an answer row reaches every open screen, and the store merges it by artifact id.
   - This is how a pending card becomes its finished answer in place, and how cards stay in step: they all read one store.
2. **The slot fold** (`src/lib/askFold.ts`, `GlobalCanvasStage.tsx:247-262`, `AnswersPanel.tsx:121`).
   - An answer to a question is a new stored artifact linked by `derived_from_artifact_id`, drawn at the question's position and size, and listed as one entry. The first answer wins.
3. **The Gantt drag and the ADR-0042 refresh, half built and cut back.**
   - The drag (`src/lib/planDrag.ts`, `658f4ff`) calls `POST /plan/scenario/{id}/reschedule` and announces the new version (`src/lib/planVersion.ts`, `faf8217`).
   - The trigger that recomputed live views, `useLiveViewRefresh.ts` calling `POST /artifacts/reevaluate`, was deleted in cortex-ui PR #31 (`93b5052`): that route never existed on the server.
   - On master, nothing subscribes to the announcement.

### 16.2 What exists: the server

There is a refresh loop on the server, but no client drives it.

| question | the server today |
| --- | --- |
| what triggers an update | A poll. `GET /plan/state_version` (`src/iagent/gateway.py:3313`) returns `{state_ref, state_version}`. A plan write bumps the version: an op, a reschedule, a baseline op or a commit (`gateway.py:4963-5040`, forwarded to engine P through `_engine_p_write`). Engine P bumps the version in `agent_fleet/planning_agent/state.py:243-276`. No push, SSE, websocket, Restate or Dagster event is involved. |
| what travels | `POST /plan/measure/{fn}` (`gateway.py:3181`), body `{state_ref, params}`, returns `{measure, output_uri, state_ref, state_version, rows, ...}`. Engine P serves it at `agent_fleet/planning_agent/main.py:436-529`. The Gantt's measure is `plan_schedule`. |
| how a card's content is replaced | The server knows no card, slot or artifact id here. It sends the whole row set each time ("replaces them wholesale", ADR-0042 §4). |
| how cards stay in step | Only by a shared `state_ref` (the baseline or a scenario) and its version. There is no canvas id and no fan-out. `/canvas/seed` (`gateway.py:5719`) composes a canvas once. |
| stored? | No. A measure result is not stored. Plan state is engine P's in-memory `PlanStore` (`state.py:187`). |
| late results | Nothing discards one. The only thing to compare is the `state_version` echoed in each measure response. |

**cortex's three questions:**
- **Does a reschedule rewrite an answer row?** No. `plan_reschedule` (`gateway.py:4993`) forwards to engine P's `/scenario/{id}/reschedule` (`main.py:862`), which appends ops in memory. Nothing is written to `answer_artifact_projection` or the graph.
- **Does anything on the server re-evaluate a stored answer?** No. There is no reevaluate route and no job that rewrites stored answers.
- **Is `created_at` the accepted time?** No. It is set once, when the artifact node is first written to the graph (`ON CREATE SET a.created_at = $now_ms`, `answer_artifact_writer.py:456,488-490`). So it is the time the result was written. The projector copies it (`projector/apply_loop.py:605`).

**Who calls the loop.** In cortex-ui master, `fetchPlanStateVersion` is called only by `planVersion.ts`, whose announcement has no subscriber. Nothing outside the generated types calls `POST /plan/measure/{fn}`. So the two halves agree: **on master, nothing redraws the Gantt after a drop.** Chris's account of an in-place Gantt update may come from an earlier build or a different screen. Naming the screen and build, or a sandbox look, settles it.

**Where it came from.** `e64670d68` (engine P's verbs and versioned store), `3b6631cc1` (`/plan/measure`), `3b72000f0` (the `state_version` poll) and `254264793` (the plan write routes), all 2026-08-21 to 08-26. They went straight to master with no PR, as did cortex's `faf8217`, `658f4ff` and `edbea7c`.

*(Corrected 2026-12-04 by Lane 1: the gateway line numbers in 16.2 were first read from an older tree, `55c720ef`. They are now the lines at `4aebadde`, where Lane 1 rechecked each fact and found it holds. The other files' lines were already at `4aebadde`.)*

### 16.3 Reuse, extend or separate

**One mechanism: extend the stored-answer path (pieces 1 and 2), and don't build re-runs on the plan refresh loop.**

- A re-run is a stored answer written by the server. Electric delivers it, and the slot draws the newest answer in its chain. The fold changes in two ways: it follows a chain of re-runs, and the latest wins.
- **Why not reuse `/plan/measure` and the version poll.** Four reasons:
  - it stores nothing, so a reload or a second viewer never sees the re-run;
  - it has no card or answer id, so it cannot be tied to the answer it changes;
  - it carries no `measure_version` or method hash, so §8's refusal has nothing to check;
  - it would be a second way to draw a card in place, which needs a stated reason, and there isn't one.
- **The case it does answer is a different one:** the same settings over plan state that moved. If that case is ever built (ADR-0042's re-evaluation), it should also write through the stored answer, by the rule in 16.4, so there is still one way to draw.
  *(Withdrawn at 16.7.3, 2026-12-04, by cortex and Lane 1: a stored answer is never overwritten. A refresh on moved data adds a new answer to the chain.)*

### 16.4 The three decisions, revisited

- **Decision 5 holds, and it matches what exists.** An answer to a question is already a new stored artifact, linked and drawn in the old slot. One rule covers both:
  - a new stored answer whenever what was asked changes (a question answered, or settings changed);
  - an overwrite only when nothing asked changed and only the state underneath moved (ADR-0042's case, which has no server route today).
    *(Withdrawn at 16.7.3, 2026-12-04, by cortex and Lane 1: a stored answer is never overwritten. A refresh on moved data adds a new answer to the chain.)*
- **A late result from an earlier change is never drawn over a newer one.** The order is stored, so a reload or a second viewer sees the same thing:
  - The gateway stamps every re-run with a new field, **`accepted_at`**, at admission. It's epoch milliseconds like `created_at`, set in the same place the gateway admits the request.
  - `created_at` can't serve, because it is the time the result was written. A slow earlier run would be written later and win.
  - `valid_as_of` can't serve either. It is stamped at admission today, but it means "the data as of", and the as-of reader may set it from the data. Ordering must not depend on it.
  - The fold draws the chain's largest `accepted_at`, with ties broken by id. A late earlier result is stored and listed in the chain's history, but not drawn.
- **Other cards on the canvas: changing one card changes only that card.**
  - Nothing ties cards' settings together today. ADR-0042 shared a plan, not settings.
  - A card that silently follows its neighbour changes an answer the person didn't touch, and runs need-to-know against a request they didn't make.
  - A canvas-level setting (for example "period, for every card that declares a period") can be a separate, visible control. It sends one re-run per card that declares the parameter. Each is a new answer, checked in full, under the same rules. Cards that don't declare it are left alone and say so.
  - cortex proposes this as step 5, for the architect to decide. Lane 1 agrees.

### 16.5 Correction to §2, "What exists today"

Add:
- An answer already replaces its question in place, as a new stored answer linked by `derived_from_artifact_id`.
- Every stored change reaches every open screen through Electric and redraws by id.
- A plan refresh loop exists on the server (`GET /plan/state_version`, `POST /plan/measure/{fn}`), but stores nothing and has no client on master.
- No server route recomputes a stored answer. ADR-0042's `/artifacts/reevaluate` was never built.

*(fin: §2 above is 10.2 in this note. Its first, second and fourth items were already added to 10.2 at cortex's correction. The third, the plan refresh loop, is added there now.)*

### 16.6 Build order (cortex, agreed by Lane 1)

The answers list and the canvas fold read Electric's summary columns (`ANSWER_SUMMARY_COLUMNS` in `electric.ts`), not the answer body. Electric refuses the whole shape if it names a column that doesn't exist. So `accepted_at` and `rerun_of` land first as `answer_artifact_projection` columns, and cortex adds them to its column list after. This is the same order `intent_ms` took.

cortex has read the joined text and agrees with 16.1, 16.3 and 16.4 as written.

### 16.7 Refresh when the data underneath changes (asked and answered, 2026-12-04)

**The architect, via Chris:** add a step. After a Gantt drop, or any change to a working scenario,
the server re-runs the cards that depend on it:
- with their settings unchanged;
- down the same re-run route.

This completes the feature that was half built (16.1, 16.2). It is step 4 of the ruled order
(14.1).

**Asked of Lane 1 and cortex:**
1. **Which cards count as dependent, and how the server knows.**
2. **For this case only, does the result overwrite the answer or add a new one?** 16.4 keeps
   ADR-0042's rule that the same settings over moved data may overwrite. Confirm that is still
   right, given a person may want to see what the plan looked like before the drag.
3. **Removing the plan refresh route.** Once the re-run route covers this case, propose removing
   `GET /plan/state_version` and `POST /plan/measure/{fn}`, and say what else calls them.

*(fin's view on question 2, add, and fin's note on question 1, that the server knows only what the
answer records, are both confirmed in the answer below.)*

**The answer, from cortex and Lane 1, joined by Lane 1 (copied word for word from Lane 1's packet):**

By cortex (what the card shows) and Lane 1 (the server and the names), joined by Lane 1. cortex's full text is its proposal's "Addendum 2026-12-04 (3)". This joins it, and corrects it where the server differs. Read from code at cortex-ui `76d5b58` and invincible-agent `origin/master` `4aebadde`. **Proposed, not built.**

#### 16.7.1 Which answers count as dependent, and how the server knows

The unit is the answer. An answer is refreshed after a change to a working scenario when all four of these hold:

1. **It is the newest answer in its chain.** Older answers are history.
2. **Its presentation declares `recomputes: true`.** A presentation that declares `false` (the decision record, a source ledger, an ask) or nothing at all is never refreshed: an absent declaration is not a yes.
   - *How the server knows:* the presentation contract's `recomputes` goes to the registrar when the presentation registers (`gateway.py:13242-13288`). It is stored on the verb's registry row (`agent_fleet/mesh_registrar/v2_substrate.py:535`), and is left out, never written as false, when the contract doesn't declare it.
   - A stored answer records its verb, in `resolved_intent.verb_iri` or else the routing action (`_resolve_export_record`, `gateway.py:3740`). So at refresh time the server goes from the answer, to its verb, to that registry row. This reads the contract as it is now, not as it was when the answer was made, which is the right one for a re-run.
3. **It was computed against the scenario that changed.**
   - *How the server knows:* a stored answer already records both values today. Engine P echoes `state_ref` and `state_version`, and the presentation agent copies both onto every component (`agent_fleet/presentation_agent/main.py:1266`; baseline's version is legitimately `0`). The gateway reads `state_ref` back from `rendered_output.components[*]` in `_answer_state_refs` (`gateway.py:3771`), and the plan export already refuses scenario answers with it.
   - They are not projection columns. Step 4 doesn't need them to be, because the set it searches is one canvas, so reading a handful of stored outputs is cheap.
4. **It is on the canvas where the change was made.** Canvases are stored on the server (ADR-0028), so the server folds each slot to its newest answer by the same chain rule cortex uses. Answers on other canvases are not re-run.
   *(fin, 2026-12-04: Lane 1's 17.4.1 corrects this item. The server can't read a canvas today, so the
   request names the canvas's answers instead (17.4.2).)*

**The request must name the canvas and the answer.** Today `PlanRescheduleBody` (`gateway.py:4944`) carries neither. Lane 1 names two new optional fields, `canvas_id` and `answer_id`, on `reschedule` and on `POST /plan/scenario/{id}/op`. Both are "a change to a working scenario".
- Without them, the write still succeeds and nothing is refreshed, which is today's behaviour.
- A baseline op and a commit refresh nothing in this step. The baseline moves only by the commit ceremony, and what a commit does to open canvases is a question for the architect, not part of this step.

**As whom.** The refresh runs as the person who made the change, under their own request, with the need-to-know check applied to each answer, exactly as for a changed control. That follows the 11-19 ruling: a service acts for a person only by declared delegation, so nothing re-runs another person's answer. If a grant was withdrawn, that answer's refresh is a refusal card, never a figure.

**Other people's answers on the same scenario are not re-run.** Lane 1 proposes they show a computed stale mark when read: "the plan moved to version N after this was computed". It compares the answer's `state_version` with engine P's current one, and nothing stored is rewritten. Opening the card and pressing refresh is that person's own re-run. cortex's text leaves these answers alone, and the mark is the only addition. The architect may drop it.

#### 16.7.2 The first drag (for the architect)

cortex's recommendation stands, with the server's part added. A seeded canvas is on baseline, and the first drag forks a working scenario. So the canvas moves to the scenario as a whole, visibly, and its dependent answers re-run against it. `state_ref` is the one setting that changes, and it changes for the whole canvas.

The server's part: the canvas records the plan it shows, in a new canvas field `state_ref`, set by the server when the drag forks. Each refresh then runs with its stored settings and the canvas's `state_ref`. Moving back to baseline is the same move in reverse.

*(fin, 2026-12-04: corrected by Lane 1's 17.4.1 and 17.4.2. There is no canvas record the server can
read today. Step 4 creates the `canvas_setting` table, and `state_ref` is a row in it.)*

#### 16.7.3 Overwrite or add: add, always

**A stored answer is never overwritten.** cortex withdraws the ADR-0042 citation, and Lane 1 agrees. This also withdraws the overwrite case in §16.4. Reasons:
- **The before-picture.** Engine P keeps plan state in memory (`PlanStore`, `agent_fleet/planning_agent/state.py:187`). Once a drag moves the scenario, nothing can recompute what was shown before it, so the stored answer is its only record.
- **Decisions cite answers.** The decision record refuses to recompute so it doesn't drift from the state it was decided against. Overwriting an answer it cites would break that one step removed (cortex).
- **Need-to-know.** Every figure shown keeps the record of its own check.
- **One rule.** A question, a changed control and moved data all produce a new stored answer in the chain. The fold, the one-entry-per-chain list and `accepted_at` ordering are unchanged.

**Names.** Each re-run records `rerun_cause`, either `"settings"` or `"state"`. For `"state"`, the version it read is the `state_version` the answer already records. Like `accepted_at` and `rerun_of`, `rerun_cause` is a projection column, added before cortex reads it (§16.6).

**Superseded versions.** A refresh that is queued but not started is dropped when a newer version arrives for the same answer, and the latest version always runs. A run that never started stores nothing. One that started finishes and is stored, but is not drawn over a newer one.

**Cap or retention.** No cap in step 4. Rows grow by the number of drops times the dependent answers on one canvas, which is the price of keeping the before. If that proves too much, old chain entries are archived through the existing `archived_at` column, which hides them and never rewrites them. That is a later rule, decided from measured growth, and never an overwrite.

#### 16.7.4 Removing the unused plan-refresh route

Once step 4 runs through the re-run route, `GET /plan/state_version` (`gateway.py:3313`) and `POST /plan/measure/{fn}` (`gateway.py:3181`) go.

What else names them at `4aebadde`:

| where | what |
| --- | --- |
| `tests/planning/test_gateway_plan_routes.py` | 12 references; their tests go with them |
| `docs/architecture/endpoint_gating_manifest.yaml` | the two rows, at about lines 2467 and 2574. Other rows' notes cite `/plan/measure`, about 817, 2486 and 2501, and are reworded. |
| `docs/api/cortex-bff.openapi.json` | regenerated |
| `helm/invincible-agent/values-sandbox.yaml:484` | a comment that names the route; reworded |
| `agent_fleet/planning_agent/number_check.py:7` | a docstring that names the route; reworded |
| five `docs/plans/` files and `docs/BOARD.md` | history; left as written |
| the MCP door | not exposed (`docs/api/mcp.openapi.json` doesn't carry either route) |

Engine P's own `/measure/{fn}` and `/state/{state_ref}/version` stay. The re-run route calls the first, and the stale mark reads the second.

In the same step cortex removes `src/lib/planVersion.ts`, `fetchPlanStateVersion`, the `announcePlanChanged` call, their tests and the regenerated types. The server's removal PR carries both route censuses: the gating-manifest rows and the regenerated OpenAPI.

#### 16.7.5 Asked of the architect

- The first drag: does the canvas move to the scenario as a whole? (cortex's recommendation; Lane 1 agrees.)
- Do other people's answers on a scenario that moved get the stale mark, or nothing?
- What does a commit do to open canvases on that scenario? Out of step 4 unless you say otherwise.

#### 16.7.6 Two notes from cortex, agreed by Lane 1

- **The server computes the stale mark, not cortex.** Cortex could only compute it with the version poll that 16.7.4 removes. If the architect keeps the mark, the server attaches it on the same per-answer read that serves the options (10.11): `stale: {state_version_now}`, absent when the answer is current. Cortex draws it as a line on the card with a "refresh" button, and that button is the person's own re-run.
- **A state refresh can be refused for a reason that isn't the plan.** A refresh reads the measure's registry row as it is now. If the measure's `measure_version` or module hash has changed since the stored answer, §8 refuses the re-run.
  - The refused refresh stores nothing, and the old answer stays drawn.
  - The card says "not refreshed: the measure changed since this was computed; ask again". The server sends that reason.
  - Lane 1's call: it is live only, and stored nowhere the person sees after a reload. The server's log records it, as every refusal is logged. After a reload, the read that serves the options also says "re-run not allowed" with the same reason (the `rerun` field in §6.1), so the person is never left without it.

*(fin: §6.1 above is 10.6.1 in this note.)*

## 17. Controls on a canvas

(Asked of cortex, Lane 1 and fin, 2026-12-04. fin's first draft of its own part is below. Cortex
and Lane 1 write theirs.)

**Chris's requirements, from the architect, via Chris:**
1. A card on its own has its own controls.
2. On a canvas, settings global to the canvas are set in a canvas bar and take over. On each card
   they show read-only, marked as from the canvas.
3. A card's own particular controls are hidden by default on a canvas, and shown when the person
   opens that card's settings.
4. Which settings are global is derived from what the cards declare, matched by the kind of
   parameter and what it refers to. Never by name alone, and never from a fixed list.
5. Take the five suggestions in the architect's table as the starting position, and say where
   you disagree. *(fin: the table did not come with the paste. It is asked of Chris, and goes here
   when it arrives.)* *(fin, 2026-12-04: it arrived; 17.7.)*
6. The build order is unchanged: a single card first. **The wire for a single card must not rule any
   of this out, and the note says so explicitly** (17.3).

### 17.1 What exists today (fin, read at `4aebadde`)

- **A canvas template already shares a setting across its panels** (ADR-0050 §3, `SharedSlot` in
  `src/iagent/canvas_template.py`). One ask binds the value into every panel that declares the
  slot. `program` is the worked case.
  - **It matches by name.** A panel shares the slot when it names it, and `param` maps the ask's
    name to the verb's parameter.
  - **Its referent comes from a fixed list,** `SHARED_SLOT_REFERENTS`, with one row:
    `program_id` → the finance `Program` class. The code calls it a stop-gap "until `SharedSlot`
    carries a class".
  - So today's canvas-wide setting is the two things requirement 4 rules out. 17.2 replaces it, and
    the template case goes through the same rule, so there is one way to decide what is global.
- **Engine-fin declares a referent for some parameters** (`agent_fleet/finance_agent/slots.py`,
  `_REFERENT_KIND`): `program_id` → `Program`, `ca_id` → `ControlAccount`. The value is a class
  URI, so a consumer compares classes, not names.
- **A period parameter declares no referent.** Engine-fin knows `window` holds periods from a
  name set, `_PERIOD_SLOTS = {"window"}`, and attaches the live period list as its values. So the
  setting a person is most likely to want across a canvas can't be matched by what it refers to
  yet. Giving periods a declared referent is fin's work, in step 1 (step 2 in fin's first draft;
  moved at cortex's correction, 17.4; see 18.2).

### 17.2 Which settings are global: the rule (fin's proposal)

A parameter on two or more cards on one canvas is **one canvas setting** when all of these hold:
- the parameters declare the **same referent**, the same class URI. A parameter with no referent is
  never global: an absent declaration is not a yes, as for `recomputes` (16.7.1);
- they have the **same kind** (`one`, `many`, `range`, `filter`, `number`) and the same type. A
  "through period" (`one`) and a period window (`range`) refer to the same class but aren't the
  same setting. Whether the bar can drive both is a question for the architect's table;
- **the names play no part.** `program_id` on one card and `program` on another are one setting if
  they refer to the same class with the same kind. Two parameters both called `period` are not,
  if they refer to different classes.

The set is derived each time the canvas is read, from the newest answer on each slot, so adding or
removing a card changes the bar. Nothing is kept as a list.

**Need-to-know is unchanged.** The bar's change sends one re-run per card that declares the setting
(16.4), each checked as that person, in full. A card for which the value is refused shows the
refusal beside the read-only setting and keeps its previous result. The other cards still run.
Which values the bar offers when cards' options differ is for the architect's table.

*(Bracket, 2026-12-06: 17.8 point 2 adds one case. Where a card has no parameter of the class but declares a filterable dimension of it, the canvas setting becomes "is one of" on that dimension. That is the one place a canvas setting meets a dimension and not a parameter of the same kind. Matching parameters by referent and kind is unchanged.)*

### 17.3 The single-card wire rules none of this out (fin's check, for Lane 1 and cortex to confirm)

| the canvas needs | the single-card wire (10.6) | what keeps it open |
| --- | --- | --- |
| each setting's referent, to match settings across cards | `controls.params[*]` carries name, label, kind, value and source. **No referent** | **add `referent` to each param in step 1** (step 2 in fin's first draft; moved at cortex's correction, 17.4), from the declaration. It costs one field. Without it, the canvas would have to re-read every measure's declaration |
| to show a setting as "from the canvas" | `source` is `spoken`, `default` or `picked` | **a fourth value, `canvas`.** Cortex to confirm that an older card draws an unknown `source` as plain text |
| one change applied to several cards | a re-run carries one answer's whole set (10.6.2) | nothing new: a canvas change is N re-runs, each the whole set with the canvas value in it |
| the canvas to hold its settings | the canvas record (ADR-0028) gets `state_ref` in step 4 (16.7.2) | the same record holds the canvas's settings. `state_ref` is itself a canvas-wide setting, so one field shape can serve both (Lane 1) |
| a card's own controls hidden by default | cortex only | nothing on the wire |

With `referent` carried from step 1 and the `canvas` source value added when step 5 needs it, fin
finds nothing in the single-card wire that a canvas would have to break. Lane 1 and cortex say
whether they agree. *(Both agree, each with additions: 17.4.)*

### 17.4 Cortex's and Lane 1's parts

(Copied in word for word, 2026-12-04. Only the heading levels are changed.)

#### Cortex's part: from cortex's Addendum 2026-12-04 (4), controls on a canvas, the section the architect added

These are Chris's requirements, via the architect, and cortex's design for them. **The architect's paste referred to "the five
suggestions in the table above". That table did not reach cortex.** It was not in the paste, in either sessions dir, or in
#666 at `1a1a47f7`. So where cortex agrees or disagrees with it is left open until the table is pasted, and the rules
below stand on their own. Read from code; nothing is built.

##### How it works

1. **A card on its own has its own controls,** as in 10.3 to 10.6. Nothing changes.
2. **On a canvas, a canvas bar holds the settings that are global to the canvas.**
   - Once one is set in the bar, it takes over every card that declares a matching parameter.
   - Each of those cards shows the value read-only, marked **"from canvas"**. Clicking the mark opens the bar.
   - A global setting that has not been set shows "varies" in the bar, and takes over nothing.
3. **A card's own settings are hidden by default on a canvas.** "Settings" on the card opens them. They are the
   parameters that matched nothing global.
4. **Changing a canvas setting re-runs each matching card,** one whole-set re-run per card (10.6.2).
   - Each result is a new stored answer under the same rules: `accepted_at` decides what is drawn, and nothing is
     overwritten (16.7.3).
   - Cards that don't declare the parameter are not re-run. Their settings show "period: not used by this card".
5. **A card the canvas value doesn't fit keeps its previous answer and says why.** For example, a value this person may
   not choose for that card, or that card's measure refuses.
   *(fin, 2026-12-04: superseded by 17.7 (2), agreed by fin and Lane 1. A refused value, whether it
   isn't valid or the person isn't entitled, hides the card's previous figures and shows the refusal.
   Only a failure of the measure itself keeps them, marked "not applied". Cortex agrees: 17.7.)*
   - The bar says "applied to 4 of 5 cards", and names the fifth.
   - The bar offers only values every matching card's options read allows. If no value would fit them all, the setting
     is not offered as global.
6. **A card added to a canvas that has global settings is re-run under them.** The re-run is visible and is a new answer.
   - A card taken off the canvas, or opened on its own, gets its own controls back. They are set to the values its
     newest answer ran with.

##### Which settings are global: derived, never listed

A parameter is a candidate for the canvas bar when **two or more cards on the canvas declare a parameter with the same
`kind` and the same `referent`.**

- `referent` is what the parameter refers to: **the class URI from its `refers_to`** (#666 18.2). Slot declarations
  already carry an optional `referent`. *(Corrected 2026-12-04, after #666 section 18. The first text said "concept or
  dimension IRI". A plain attribute has no IRI, and matching it would be a match by name. So an attribute is never
  global in version 1, as 18.5 says.)*
- **For a `filter`, the match is per dimension, not per parameter.** A canvas filter "Control account is X" reaches
  each card whose filter offers a dimension with the class `fin#ControlAccount`, whatever that card calls it.
- **Group-by is never global in version 1.** It is how one card is drawn, and a chart and a table take different
  numbers of dimensions (section 4). A canvas-wide group-by waits for the architect's table.
  *(fin: cortex's section 4 is 10.4 here.)*
- **The name is never enough.** Two `period` parameters that refer to different calendars don't match. A `fy` and a
  `period` that refer to the same fiscal-period concept do.
- **A parameter with no `referent` is never global.** It stays on its card. That keeps the derivation from falling back
  to names.
- **Cortex holds no list** of global parameters, measures or dimensions. The derivation is one function over what the
  cards' answers declare, and it is tested with invented referents.
- **The plan a canvas shows is the first canvas-global setting.** That is the first-drag case (16.7.2): a `state_ref`
  on the canvas, which every planning card declares by referring to the plan.

##### Where the canvas setting is stored

- **On the canvas.** Canvases are stored on the server (ADR-0028), so a reload and a second device show the same bar.
- The canvas setting holds the parameter's referent, its kind and the chosen value. Card answers do not store it.
- Each card's re-run stores `source: "canvas"` for that value. So a card opened later shows where the value came from,
  even off the canvas.

##### The single-card wire does not rule any of this out

Stated explicitly, as the architect asked. The single-card wire (10.6, 10.11, 16.6, 16.7) needs **no change of shape**
for this section. It needs three things carried from step 1, all additive:

1. **Each parameter's `referent`** in the stored settings and in the options read. Without it, step 5 could only match
   by name, which is ruled out. This is the one thing step 1 must not skip.
2. **`source` is an open set.** No cortex release reads `source` today: a grep of `src/` at `76d5b58` finds no
   reader of `bound_slot_sources` or of any `controls` block. So today's cortex ignores the field, and the card looks as
   it does now. The rule "an unknown `source` is drawn as plain text" is a commitment for step 1, which is the first
   step to draw `source`. It gets a seal with an invented value. With it, `"canvas"` can be added in step 5 without
   breaking a step-1 cortex.
3. **The re-run body (10.6.2) stays per card and whole-set.** A canvas change is N ordinary re-runs, so no new route is
   needed.
   - An optional `canvas_id` beside `of` lets the server record that a canvas setting caused the re-run. Lane 1 names
     it; it may share 16.7's `canvas_id`.

Nothing else is needed from the single-card steps. The bar's options can be worked out from each card's options read.
If that proves too many reads, a canvas-level options read is a later addition, not a change.

##### Step

This is step 5 of the ruled order, "a canvas-wide setting", now with this content. The build order is unchanged:
the single card comes first.

#### Lane 1's part: where canvas settings live, the fan-out, the template's shared slot, and 17.3

Read from code at invincible-agent `origin/master` `4aa4648a` and cortex-ui `76d5b58`. **Proposed, not built.** The architect's table of five suggestions hasn't reached Lane 1 either. This part stands on its own until it does.

##### 17.4.1 A correction first: the server can't read a canvas today

- Canvases are stored on the server (ADR-0028), but as one opaque value per person:
  - `user_canvas` (`src/iagent/user_canvas.py:22`) has one row per person, holding `canvases jsonb`. That is the client's `CustomCanvas[]` stored "verbatim".
  - `PUT /me/canvases` (`gateway.py:6335`) replaces the person's whole set, and the last write wins.
  - Nothing on the server parses it.
- So two things in 16.7 assume a record the server can read and write, and no such record exists:
  - 16.7.1 item 4 says the server folds each slot to its newest answer;
  - 16.7.2 says the server sets the canvas's `state_ref` when a drag forks.
- A server write into that value would also be lost. The client's next `PUT` sends the whole set from its own older copy and overwrites it.
- A canvas belongs to one person (keyed by `authz_id`). So a canvas fan-out always runs as the canvas's owner, who is also the person who made the change. That fits the 11-19 ruling with nothing added.

##### 17.4.2 Where the canvas settings are stored

**A new server-owned table, `canvas_setting`, kept beside the layout value and never inside it.** It has one row per (person, `canvas_id`, `referent`, `kind`). The columns:
- `value`, the whole value, as in a card's stored settings;
- `set_at`, in epoch ms, stamped by the server at admission on the same clock as `accepted_at`;
- `setting_version`, bumped on every write to that canvas.

How it is written:
- **Only by the server,** through a per-canvas route that carries the canvas's whole settings set. That matches the way a re-run carries a card's whole set.
- **With a compare-and-set on `setting_version`,** so two devices can't overwrite each other silently. The later write gets a 409 and the current set.

The layout value keeps the cards, their positions and their sizes, and holds no setting.

**16.7.2's `state_ref` is a row in this table:** the referent is the plan, and the kind is `one`. Step 4 is the first to need the table, so step 4 creates it. That is fin's point in 17.3's fourth row, with the store named.

**Which answers are on a canvas.** The fan-out in 16.7 and in this section both need the canvas's newest answers. Lane 1 proposes that **the request names them**: a change carries the canvas id and the answer ids the screen shows.
- The server checks that each named answer belongs to the person and is the newest in its chain, and skips any that isn't.
- That keeps the layout value opaque, and keeps cortex's layout type out of the server.
- The cost: a card added on another device and not yet on this screen isn't re-run by this change. The next read shows it as not yet applied (17.4.3 item 4), with a button that re-runs it.
- The alternative is for the server to read `items` out of the layout value at fan-out time. That would be a read only, but it ties the server to cortex's type. Asked of the architect.

*(Superseded at 17.8, 2026-12-06: the architect ruled the alternative. The request names no answers, and the server reads the card list from the layout value (17.8.1), with a test pinned to cortex's type.)*

##### 17.4.3 How the fan-out is admitted and ordered

1. **One bar change is one request.** It carries the canvas's whole settings set, the `setting_version` it was read at, and the newest answer ids on the canvas.
   *(Superseded at 17.8, 2026-12-06: the request carries the canvas id, the `setting_version` and the one changed setting with its value. It names no answers.)*
2. **Admission, in order:**
   1. Compare-and-set the canvas's setting rows, and stamp `set_at`. If the version is stale, the server answers 409 with the current set, and nothing runs.
   2. Find which named answers declare a parameter that matches each setting by referent and kind (17.2). The server reads that from each answer's stored settings, never from a name.
      *(At 17.8, 2026-12-06: the server finds the cards itself (17.8.1), and the match covers a filterable dimension of the class too (17.8, point 2).)*
   3. Admit one re-run per matching answer, each exactly as a single-card re-run (10.6.2): the person's own request, the need-to-know check in full, and its own `accepted_at`, `rerun_of` and `rerun_cause: "settings"`. Each value set from the canvas has `source: "canvas"`. The stored answer records `canvas_id` and the `setting_version` it ran with.
      *(At 17.8, 2026-12-06: this now reads "run one re-run per affected card inside the change's one admission" (11.13).)*
   4. Answer at once with the list: each card admitted, or refused at admission with its reason. The bar's "applied to 4 of 5" is built from that list and from the results that follow through Electric.
3. **Ordering is the single-card rule, unchanged.** Each chain draws its largest `accepted_at`.
   - Two bar changes in quick succession: the second's re-runs are admitted later, so they win on every card, even if the first finishes last.
   - A re-run queued but not started is dropped when a newer one is admitted for the same chain (16.7.3).
4. **The server fills the canvas values. It doesn't take them from the client.**
   - Any re-run that names a `canvas_id`, including a change to one of that card's own controls, gets the canvas's current values for its global parameters, read from `canvas_setting` at admission.
   - So a card change made just before a bar change can't put the old canvas value back. Whichever is admitted later carries the current canvas values, and wins.
   - A re-run that names no canvas is a single card with its own values (requirement 1).
   - On read, a card whose newest answer ran with an older `setting_version` than the canvas's is marked "not yet applied". The server computes the mark, as for 16.7.6's stale mark.
5. **No cap beyond the cards on one canvas,** as in 16.7.3. The fan-out goes down the direct path with no model call (§9), so a change costs N measure calls. perf measures that before a large canvas is promised.
6. **Cards are independent.** A refused card keeps its previous answer and says why (cortex's item 5), and the other cards still run. The setting isn't rolled back: the bar holds what the person chose, and names the cards that didn't take it.
   *(fin, 2026-12-04, at Lane 1's request: aligned with 17.7 (2). A refused card hides its previous
   figures and shows the refusal. Only a measure failure keeps them, marked "not applied". The
   previous answer stays in its chain.)*

##### 17.4.4 The template's shared slot moves to the 17.2 rule

Yes, in two steps.

**Step a, the declaration (any time).**
- `SharedSlot` gains a declared `referent` (a class URI) and `kind`, as its own code comment already expects ("until `SharedSlot` carries a class").
- `SHARED_SLOT_REFERENTS` (`canvas_template.py:416`) and its one row go.
- `REFERENT_CELLS` (line 423) is keyed by referent, so it still works afterwards. But it is also a one-row fixed map in code that names a finance cell, which the 10-30 ruling (config names the case) puts in the template's declaration. Lane 1 proposes that it moves with the referent, and the architect may rule on it separately.

**Step b, the behaviour (with step 5).** A template's shared slot becomes the canvas's first bar setting.
- The single ask at load still fires (ADR-0050 §3, through ADR-0033's ask).
- Its answer is written as a `canvas_setting` row.
- It binds into the panels whose parameter matches by referent and kind. The name mapping `param` goes.
- A panel that names the slot but declares no referent no longer receives it. That is a visible change, so the ratified templates are checked before the switch. Today only `program_id` has a referent.
- §3.4's rule stays: a shared slot is the board's subject, so a caller not entitled to it refuses the template, not the panel. A template may mark a setting `required`. A hand-built canvas has no required setting.

**Two meanings of `kind`.** In 17.2, `kind` is the parameter's shape: `one`, `many`, `range`, `filter` or `number`. The slot declaration's `kind` today (`"spoken-mandatory"`, `canvas_template.py:549`) is how the value is asked for. Matching uses the shape. The step-2 wire should say so, so nothing matches on the wrong field.

##### 17.4.5 17.3: Lane 1 agrees, with three additions

1. **Referent and kind on every parameter of the stored settings,** not only on the options read. The server matches from the stored answer (17.4.3 item 2.2). Answers stored before step 2 have no referent, so they are never global, and nothing is backfilled. *(fin: step 1 per 17.5, confirmed by Lane 1, 2026-12-04.)*
2. **`canvas_id` on the re-run body,** optional and beside `of`, with the same name as 16.7's `canvas_id`. The server records `setting_version` on the stored answer and fills it itself; the client doesn't send it. Both are additions.
3. **17.3's fourth row holds only with 17.4.2's table.** Today the canvas record is the client's layout value. The table is new, but it is added beside the wire, and nothing in the single-card wire changes for it.

**With those three, Lane 1 confirms that the single-card wire (10.6, 10.11, 16.6, 16.7) rules none of section 17 out.** The single card goes first. The one thing step 2 must not skip is referent and kind on each stored parameter. *(fin: step 1 per 17.5, confirmed by Lane 1, 2026-12-04.)*

##### 17.4.6 Asked of the architect

- Does the change request name the canvas's answers (Lane 1's proposal), or does the server read the cards from the layout value?
  *(Answered at 17.8, 2026-12-06: the server reads the cards from the layout value. The second question is still open.)*
- Does `REFERENT_CELLS` move to the declaration with `SHARED_SLOT_REFERENTS`?
- 16.7.1 item 4 and 16.7.2 are corrected by 17.4.1 and 17.4.2. Step 4 now creates `canvas_setting`, and its drag request names the canvas's answers.

### 17.5 Still to write, and points to reconcile (fin)

- **All three lanes: the five suggestions in the architect's table,** with where each lane
  disagrees. Neither cortex nor Lane 1 has the table either. It is asked of Chris, again on
  2026-12-04 with the architect's order to finish the note. *(Arrived 2026-12-04: 17.7.)*
- **Step 1 or step 2 for the referent.** Cortex says a parameter's referent is carried from step 1,
  because the read-only panel is where settings are first stored and drawn. Lane 1's 17.4.5 says
  step 2 must not skip it. fin follows cortex: step 1 is the earlier of the two, so it meets both.
  17.1, 17.3 and 18.2 now say step 1. **Lane 1 confirmed, 2026-12-04:** the read-only panel already
  stores each answer's settings, so referent and kind are stored with each parameter from step 1.
  Its two "step 2"s in 17.4.5 carry a bracket. Lane 1's `kind` beside it is already on
  every parameter in 5.2's payload 1.
- **The canvas record.** Lane 1's 17.4.1 corrects 16.7.1 item 4 and 16.7.2: the server can't read a
  canvas today, and step 4 creates `canvas_setting` (17.4.2). 16.7 stays word for word, with a
  bracket at each of the two places pointing here.
- **What a referent is: settled with cortex, 2026-12-04.** Only a class gives a referent, so a plain
  attribute is never global in version 1 (18.5). Cortex corrected its wording, and 17.4 carries the
  corrected text with two lines it added: a canvas filter matches per dimension, and group-by is
  never global in version 1.

### 17.6 The design in one place (fin; confirmed by cortex, 2026-12-04)

(fin, 2026-12-04. A summary of 17.2 to 17.5 and 18.5, which hold the detail. It adds nothing new.
5.6 works it through on the sample.)

1. **A card on its own** has its own controls (10.3 to 10.6). Nothing changes.
2. **Which settings are global** is derived each time the canvas is read, from the newest answer on
   each card. A parameter declared on two or more cards with the **same referent** (a class URI,
   18.2) and the **same kind** is one canvas setting. Names play no part. Nothing is kept as a
   list.
   *(17.8, 2026-12-06: the setting then applies to each card in order. It fills a matching parameter; otherwise it becomes "is one of" on a filterable dimension of the class; otherwise the card is unaffected.)*
3. **Never global in version 1:**
   - a parameter with no referent: a `value` parameter, or a plain attribute (18.5);
   - group-by.

   A filter matches per dimension, by the dimension's class.
   *(17.8, 2026-12-06: that is case 2 of 17.8's order. A dimension declared as a plain attribute or a value never joins.)*
4. **The bar** holds the global settings. An unset one shows "varies" and takes over nothing. A
   set one takes over every matching card, where it shows read-only and marked "from canvas". A
   card's own settings are hidden until the person opens "Settings" on the card. The bar offers
   only values that every matching card's options read allows. If none fits them all, the setting
   is not offered as global (cortex, 17.4).
5. **A change in the bar** is one request, which the server turns into one whole-set re-run per
   matching card. Each is checked in full as the person, stored as a new answer, and ordered by
   `accepted_at`. A card that refuses the value says why and shows no figures computed with
   another value, its previous answer staying in its chain (17.7, (2)), and the bar says
   "applied to N of M".
   *(17.8, 2026-12-06: the request names no cards. The server finds them (17.8.1), and the change's re-runs share one admission (11.13).)*
6. **Where it is stored:** the server-owned `canvas_setting` table, one row per (person, canvas,
   referent, kind), written by compare-and-set (17.4.2). Step 4 creates it for the plan a canvas
   shows, and step 5 adds the bar's settings.
7. **The template's shared slot** moves to the same rule: it declares a referent and kind, and
   `SHARED_SLOT_REFERENTS` goes (17.4.4).
8. **The single-card wire rules none of this out** (17.3, 17.4). It needs three additive things
   from step 1: each stored parameter's `referent` and `kind`; `source` as an open set, with an
   unknown value drawn as plain text; and an optional `canvas_id` beside `of` on a re-run.
   Value labels (1.7) are also stored from step 1, so a "from canvas" value shows its label.
9. **A card taken off the canvas,** or opened on its own, gets its own controls back, set to the
   values its newest answer ran with (cortex, 17.4).

**Still open:**
- Cortex to confirm the rule for an input refused for the person (17.7).
- Whether opening a stored answer re-checks current grants (14.2, item 12).
- The numbering, for the architect to confirm (14.2, item 10).
- Lane 1's second question for the architect, `REFERENT_CELLS` (17.4.6; 14.2, item 9). The first is answered at 17.8.

### 17.7 The architect's five starting positions, and where each lane stands

(The architect, via Chris, 2026-12-04: "The five starting positions for controls on a canvas. Say
where you disagree." Lane 1's answer is copied in word for word, with only the heading level
changed. Cortex's goes in when it arrives.)

| question | starting position |
| --- | --- |
| A card joins a canvas with a different value for a shared setting | It adopts the canvas's value and re-runs, visibly |
| The canvas value isn't valid for one card, or the person isn't entitled | That card says so and shows nothing misleading; the others update |
| Can one card differ from the canvas? | Not in the first version; a "detach" can come later |
| Changing a canvas setting | Every affected card re-runs at once, side by side |
| The same answer also sits in the answers list | The list keeps it as asked; the canvas holds its own chain |

#### fin's part

| question | fin |
| --- | --- |
| A card joins with a different value | **Agree.** Only for a setting the bar has set: one shown as "varies" takes over nothing (17.6, item 4). If the canvas value is refused for the joining card, the second position applies. |
| The value isn't valid, or the person isn't entitled | **Agree, with one rule: the card behaves the same way for both.** See (2). |
| Can one card differ? | **Agree.** A card refused the canvas value (the second position) is not detached: it shows that it was not updated, and takes the next canvas value it can. |
| Changing a canvas setting | **Agree,** with Lane 1's condition (4): all are admitted at once, and each card is drawn as its answer lands, never held back for the others. |
| The same answer in the answers list | **Agree,** with Lane 1's fold rule (5). It needs `canvas_id` stored on every re-run from step 2, empty for a single card, so the list's fold has something to test. |

**(2) One behaviour for both reasons.** 3.4 gives "not one of the values you can choose" for a value
that doesn't exist and for one the person can't see, so the refusal can't be used to probe. A card
whose behaviour differs by reason would undo that: keeping its figures would say "not valid", and
hiding them would say "not entitled". So, for a value the card refuses, for either reason:
- the card shows the refusal and the canvas value it could not apply, and **hides its previous
  figures.** Under a bar that reads FY27-M03, figures for FY27-M04 would mislead, and Lane 1's point
  holds: a grant may have been withdrawn since they were computed;
- the previous answer stays in the card's chain, unchanged.

A refusal that is about the measure, not the value (its version or module hash has changed, or it
failed at run time, 4.2), says nothing about what the person may see. There the card may keep its
figures, marked "not applied" with the value they were computed with, as Lane 1 proposes.

**On a single card, 4.2's last row keeps the previous result when a value is refused.** Its
settings still show the old value beside the reason, so nothing there misleads. gov to say whether
Lane 1's withdrawn-grant point should change that row too. *(gov, 2026-12-04, gov's PR comment 7401726287, at `526aaa74`: it doesn't.
The refused value is the new one, and the old figures stay reopenable in the chain and the list
anyway. Whether reopening re-checks grants is its own question: 14.2, item 12.)*

#### 17: the five starting positions, Lane 1

Read from code at invincible-agent `origin/master` `4aa4648a`. **Proposed, not built.** Lane 1 agrees with all five, with one condition on 4 and one addition each to 2 and 5.

| question | starting position | Lane 1 |
| --- | --- | --- |
| A card joins a canvas with a different value for a shared setting | It adopts the canvas's value and re-runs, visibly | **Agree.** Adding the card admits one ordinary re-run, and the server fills the canvas values (17.4.3 item 4). |
| The canvas value isn't valid for one card, or the person isn't entitled | That card says so and shows nothing misleading; the others update | **Agree, with an addition on what "nothing misleading" means.** See (2). |
| Can one card differ from the canvas? | Not in the first version; a "detach" can come later | **Agree.** With no detach, the server always fills the canvas values on a canvas card's re-run. A later detach is a per-card exception, which `canvas_setting` can carry later without a change of shape. |
| Changing a canvas setting | Every affected card re-runs at once, side by side | **Agree that every card is admitted at once. On running at once, there's a condition.** See (4). |
| The same answer also sits in the answers list | The list keeps it as asked; the canvas holds its own chain | **Agree, with an addition: the fold rule, and one more column.** See (5). |

**(2) Nothing misleading.**
- **A value that isn't valid for the card, or that the card's measure refuses.** The card keeps its previous figures. Its settings show the value those figures were computed with, marked "not applied", never the canvas's value marked "from canvas". The refusal sentence sits beside it. The server computes the mark (17.4.3 item 4).
- **The person isn't entitled.** The card shows the refusal only, and not its previous figures. A need-to-know refusal can mean a grant was withdrawn since those figures were computed. A card that shows less than it did is safe; one that keeps showing what the person may no longer see is not.

*(fin, 2026-12-04: Lane 1 concedes this split. Both cases now hide the figures; see "Where the lanes
differ" below.)*

**(4) At once.** Every matching card is admitted in one request and drawn as it finishes. Whether they also *run* at once depends on the answer limits:
- A deployment caps concurrent answers. The sandbox runs the supervisor with `answerLimit: 2` and `queueMax: 4`, and a full queue refuses the answer.
- So a seven-card canvas would run two cards, queue four, and refuse the seventh for a reason that has nothing to do with the person or the value.
  *(fin, 2026-12-06. Read from the code at `b01e690f` by Lane 1, building step 2; not yet measured. A direct-path pick takes no reservation and no answer slot, so a burst of seven picks all runs at once, and none is refused busy, as in 11.8's run at N=7. Picks already run the way Lane 1's proposal below says. Whether a re-run should is now an open question for the architect and Chris (Lane 1's decisions packet of 2026-12-06), because a re-run's card can cost a model call until 1.2 is built. 11.13 is a design for canvas changes, not a bound on picks today. Today nothing bounds a pick burst; 4.3.1's cap of 4 per pod will bound overlay picks once overlays are built.)*
- Those limits protect the model host. A re-run goes down the direct path with no model call (§9), so it does not load the model host.
- **Lane 1 proposes:** a direct-path re-run doesn't take an answer slot, and one canvas change is never refused by its own queue.
- perf measures N direct-path re-runs side by side before this is promised. Until then, "at once" means admitted at once.

**(5) Two chains from one answer.** The first canvas re-run of an answer starts the canvas's own chain: `rerun_of` names the listed answer, and the new answer records `canvas_id`. Then:
- **The answers list** draws the newest answer in the chain that has no `canvas_id`, which is the answer as asked, plus any single-card re-runs.
- **Canvas C** draws the newest answer in the chain whose `canvas_id` is C, or the listed answer before the first canvas re-run.
- The same answer on two canvases gets two canvas chains, one each.
- So `canvas_id` is a projection column, read by both folds. It lands in `answer_artifact_projection` before cortex reads it, with `accepted_at` and `rerun_of` (16.6).

**Numbering.** The architect's acceptance calls the canvas step "step 4, after single-card controls". The ruled order (14.1) has refresh on changed data as step 4 and a canvas-wide setting as step 5. Lane 1 reads this as the canvas section's place in the ruled order, unchanged, and asks fin to make the note use one numbering.

#### Cortex's part

(From cortex's Addendum 2026-12-04 (5), read at `526aaa74`, word for word from its "Cortex's
part" to its end. Only the heading levels are changed.)

| question | cortex |
| --- | --- |
| A card joins with a different value | **Agree,** for a setting the bar has set, as fin says. While the card re-runs, its old figures stay dimmed and read "updating to <the bar's value>", as in 10.5. They are replaced only when the new answer lands. If the canvas value is refused, the second position applies. |
| The value isn't valid, or the person isn't entitled | **Agree with fin: one behaviour for both.** See (2). |
| Can one card differ? | **Agree.** The card's own Settings shows each canvas-held setting read-only, marked "from canvas", with no override control. Taking the card off the canvas is the only way to get its own controls back (17.4, item 6). |
| Changing a canvas setting | **Agree,** with Lane 1's condition (4). Each card shows its own "updating…" and draws its answer as it lands. The bar counts "3 of 5 updated". **A newer bar change wins on every card.** A late answer from an earlier change is never drawn over a newer one (10.5). This holds only if `accepted_at` is when the server admitted the request, not when the run finished. Lane 1 to confirm. |
| The same answer in the answers list | **Agree** with Lane 1's fold (5), and with `canvas_id` as a projection column. It lands in `answer_artifact_projection` before cortex names it, because Electric refuses a whole shape that names a missing column (16.6). Cortex's fold becomes two rules over one chain: the list takes the newest answer with no `canvas_id`, and canvas C takes the newest answer with `canvas_id` C. |

**(2) What the card draws when a canvas value is refused.** Cortex agrees with fin: one behaviour for "not valid" and "not entitled".
- **Cortex can't tell the two apart, and shouldn't be able to.** Under 3.4 the server gives one refusal for both. A card that behaved differently would need the server to tell it which case it was, and that is the leak 3.4 closes.
- **So the server sends an outcome per card, and cortex follows it.** Cortex never reads the reason sentence to decide. The outcome has three values; names are proposals for Lane 1:
  - `applied`: the new answer is drawn.
  - `value_refused`: the card shows the refusal and the canvas value it could not apply, marked "not applied to this card". It shows **no figures**. The previous answer stays in the chain, and the canvas card doesn't draw it.
  - `measure_refused`: the measure's version or module hash changed, or it failed at run time (4.2). The card keeps its previous figures, dimmed, with the value they were computed with, marked "not applied", and the server's reason beside them.
- **An outcome cortex doesn't know is drawn as `value_refused`.** Hiding is the safe default: a card that shows less than it might is safe, and one that shows what the person may no longer see is not.
- **The bar** says "applied to N of M" and names each card that didn't take the value.
- **A single card** (4.2's last row) uses the same outcome. If gov rules that a withdrawn grant hides the old figures there too, the same field carries it, and nothing on the wire changes.

**Numbering.** Cortex follows 14.1, as fin does: step 4 is refresh on changed data, and step 5 is the canvas bar.

##### On 17.6

**Confirmed, with two of cortex's 17.4 points to carry into the summary.** Both are already in 17.4, and 17.6 leaves them out:
- **The bar offers only values that every matching card's options read allows.** If no value fits them all, the setting is not offered as global. This keeps (2) rare: a refusal for "not entitled" then arises only when a grant changes between reading the options and the re-run, or when a card joins.
- **A card taken off the canvas, or opened on its own, gets its own controls back,** set to the values its newest answer ran with.

Item 5's single request that the server fans out into one re-run per card (17.4.3) is fine for cortex. It also takes care of 10.6.2's "N requests" from the client.

##### On 1.7, and what step 1 reads

Cortex is building step 1 now, from the architect's word of 2026-12-04. It is built in two parts, so the panel is never drawn from a guess:
- **Part one reads today's record:** `routing`, plus `resolved_intent`'s `accepted_slots`, `refused_slots`, `slot_resolution` and `bound_slot_sources`. A parameter shows its served name until a label is served. **Cortex never makes a label from a name** (1.7.1). A source cortex doesn't know is drawn as the server's word. It is tested against perf's captures after the 0.4.96 roll.
- **Part two reads the stored settings block** (10.11: `name`, `label`, `kind`, `value`, `value_label`, `source`, `referent`) once it is served. Where it is present, it wins over the old fields for the Settings row.
  - **It has to be in the body route cortex reads, `GET /answers/{id}/body`.** That route returns `{id, rendered_output, routing, resolved_intent}` today. A block stored but not served there would never reach the card. Lane 1 to say whether it goes inside `resolved_intent` or beside it. Cortex reads either; it needs only to know which.

#### Where the lanes differ, and what they have agreed

- **(2): agreed, 2026-12-04, not a difference.** Lane 1 proposed keeping the figures for a value
  that isn't valid and hiding them for one the person isn't entitled to. It concedes fin's point:
  two behaviours would tell the person which case it was, which 3.4's single refusal exists to
  prevent. So a refused value, for either reason, hides the previous figures and shows the same
  refusal. Only a failure of the measure itself keeps them, marked "not applied". 17.4.3 item 6 and
  cortex's item 5 carry brackets that align them. Cortex agrees, and proposes the server send each
  card an outcome, `applied`, `value_refused` or `measure_refused`, so that cortex never reads the
  reason sentence to decide, and draws an outcome it doesn't know as `value_refused`. gov confirms
  the need-to-know side (gov's PR comment 7401726287, at `526aaa74`). If the architect wants a difference anywhere, it may follow only
  which check refused (a type, a declared list, the measure), never absent against unseen. That is
  a new row of 3.4's table.
- **All five positions are agreed by all three lanes.** Cortex adds two notes: a joining card's old
  figures stay dimmed and read "updating to …" until the new answer lands; and a newer bar change
  wins on every card.
- **(4), perf's condition** (relayed by Lane 1). Lane 1's exemption from an answer slot assumes a
  re-run makes no model call. If a filled-binding pick calls the model at all, side-by-side re-runs
  would queue on the model host instead, and the exemption would pile them up there. perf counts
  model calls per pick and reports in section 11 before (4) is promised. *(perf, 2026-12-04: with
  the overlay cap, 4.3.1 records which queue binds today and the two ways perf will choose between.)*
- **Lane 1's answers, 2026-12-04** (by message to fin, cc cortex; fin's summary):
  - **The outcome field: agreed,** with (2)'s meaning. `value_refused` covers a value that isn't
    valid and one the person isn't entitled to, with one refusal, the same sentence and no figures,
    so the field can't tell them apart either. `measure_refused` is the measure itself failing, and
    keeps the figures marked "not applied". It is on each entry of the fan-out's admission list,
    and on the stored answer of a re-run that was refused.
  - **`accepted_at` is the admission time: confirmed.** Epoch ms on the server's clock, stamped when
    the gateway admits the request, before dispatch. Never when the run finishes, and never by the
    client.
  - **Where the settings sit on `GET /answers/{id}/body`:** step 1 stores a separate key,
    **`resolved_intent.settings`**: `{param: {value, source, kind, label?, value_label?,
    referent?}}`. `kind` is the shape (`"one"` today) and is always present; `referent` is present
    for every class parameter, from the declaration; `value_label` is present when the server knows
    it, and absent until fin's value labels are served; `source` includes `default`.
    `slot_resolution` stays the resolver's record, unchanged, because cortex's strip reads it.
    Step 2's `controls` block goes **beside**
    `resolved_intent`, as a top-level key: its options are worked out for the person at read time
    and never stored, and `resolved_intent` is the stored record of what the run used. So the body
    is `{id, rendered_output, routing, resolved_intent, controls?}`, and no `controls` key means an
    older server.
  - **Class labels** resolve in the engine at load, through 18.2's loader. `labels=` takes resolved
    strings, and the gateway looks nothing up per request.
- **What step 1 stores per parameter: settled.** `resolved_intent.settings` carries `kind`,
  `referent` and `value_label` as 1.7.3 and 17.4.5 ask, so a step 1 answer can be matched on a
  canvas, and the panel shows a value's label once fin's value labels are served.
- **An input refused for the person (gov, 2026-12-04, by message to fin; fin agrees).** 3.2 step 1
  refuses the whole run when any input the measure reads is refused or unavailable for this person.
  That is the withdrawn-grant case itself, and it isn't one of `measure_refused`'s causes. If it
  came out as `measure_refused`, the card would keep figures the person may no longer see, and the
  two outcomes would differ by something about the person. So:
  - `measure_refused` only for a check that reads nothing about the person: the measure's version
    or module hash changed, or the function failed at run time on rows that were read in full;
  - everything 3.2 step 1 refuses, "refused" and "unavailable" alike, is `value_refused`, with no
    figures. "Unavailable" goes with "refused" so that an outage and a refusal can't be told
    apart.

  A new row of 3.4's table. Lane 1 confirms, and the fan-out's admission list carries it that way:
  if there is any doubt whether a failure touched the person's rows, it is `value_refused`.
  Cortex to confirm.
- **Numbering.** Lane 1 asks for one numbering (its last paragraph). The note keeps 14.1's ruled
  order: step 4 is refresh on changed data, and creates the `canvas_setting` table for the plan a
  canvas shows (17.4.2); step 5 is the canvas-wide setting, the bar. The architect's "step 4, after
  single-card controls" is read as the canvas design's place after step 2, with the order
  unchanged. If the architect meant to move the bar before refresh, 14.1 changes and this section
  follows (14.2, item 10). Lane 1 agrees with this reading.

### 17.8 The agreed rule (the architect, via Chris, 2026-12-06)

(Placed by fin from Lane 1's packet, word for word, read against `12904883`. The rulings are the architect's. Lane 1's reading is marked as such. **Design for step 5; nothing is built.**)

These are rulings on cortex's three questions. Where they differ from 17.2 to 17.6, this section governs.

**1. Where an answer states its dimensions: two places, with different jobs.**
- **The envelope** states the grain the answer actually ran with: each dimension, with its label and what it refers to. fin's slice 2 (#693, merged) builds this. Cortex reads it to know **what a card is showing**.
- **The controls block** states which dimensions the person may group or filter by. Cortex reads it to know **what can be changed**.

**2. A canvas setting for a class K applies to each card in this order:**
1. if the card's measure takes K as a parameter, the setting **fills the parameter**;
2. otherwise, if the card declares a **filterable dimension** of class K, the setting becomes **"is one of"** on that dimension;
3. otherwise the card is **unaffected**.

Never both on one card: case 1 excludes case 2. A dimension declared as a plain attribute or a value never joins (18.5, unchanged). In case 1 and in case 2, the card shows the inherited setting read-only, marked "from the canvas".

*(Lane 1: this widens 17.2's "same kind" for case 2 only. A canvas `one` setting for K now meets a filterable dimension of K, which is not a `one` parameter. Case 1 still matches by referent and kind, as 17.2 says.)*

**3. What the canvas route sends, and who matches.**
- Cortex sends **only the canvas setting and its value**. Cortex computes no matches itself, which keeps the need-to-know check in one place.
- The **server** does the matching. It reads each card's stored controls, and its matching reads dimensions as well as parameters.
- The server fans out one re-run per affected card under perf's rule (11.13): **one admission per change**, and the first card shown first.

**4. Two conditions.**
- **A refusal stays on its own card.** A canvas value the person isn't entitled to on one card is refused on that card only, with its own refusal shown. The other cards update.
- **The case is recorded.** Lane 1's settings table records, for each card, which of the three cases applied. That lets the screen say why a card did or didn't follow the canvas.

**What this means for Lane 1's parts (Lane 1's reading; marked as such):**
- **The request no longer names the canvas's answers.** That answers 17.4.6's first question. With the answer list gone, the server must know which cards are on the canvas, and today it can learn that only from the layout value (17.4.1). So the server reads the cards from the layout value at fan-out time, which is the read-only alternative 17.4.2 named. The cost 17.4.2 gave stands, now accepted: the server depends on cortex's layout type for the card list.
  - Lane 1 proposes one seal: a server-side parse of that list, with a test pinned to cortex's type, so that a change to the type fails a test, not a canvas.
  - *Asked of cortex: confirm the field the server reads.*
- **17.4.3's request** carries the canvas id, the `setting_version` it was read at (so the compare-and-set and its 409 are unchanged), and the one changed setting with its value. The server already holds the other settings in `canvas_setting` and fills them into each re-run (17.4.3 item 4, unchanged).
- **The per-card record.** `canvas_setting` keeps one row per (person, canvas, referent, kind), as 17.4.2 says. Beside it goes **`canvas_setting_card`**: one row per (canvas, referent, kind, card's chain), with:
  - `case`: `parameter`, `dimension` or `unaffected`;
  - the `setting_version` it was decided at;
  - the refusal, if any.

  An unaffected card gets a row too, so the screen can say why it didn't follow. *(Lane 1's proposal for the architect's "settings table … records, for each card".)*
- **The ordering** stays the single-card rule (17.4.3 item 3), with one change: per 11.13, the change's cards share **one admission** and run at a small fixed concurrency, first card first. **17.4.3 item 2.3, "admit one re-run per matching answer", now reads "run one re-run per affected card inside the change's one admission".**

#### 17.8.1 The card list and the route's names

(Lane 1's addendum, from cortex's answer to Lane 1 of 2026-12-06, read at cortex-ui `7c882d5`. Lane 1's answers to cortex's four names. Proposed, not built.)

**How the server finds a canvas's cards.**
1. **Read the stored value.** That is `canvases[]` from `PUT /me/canvases`, stored verbatim (cortex `src/api/client.ts:815`). Pick the canvas whose `id` is the `canvas_id`, then read its `items[].id`.
   - Each id counts once.
   - Unknown keys are tolerated, on a canvas and on an item.
   - `w` and `h` may be absent.
   - "global" never appears, because it is a computed view.
   - The parse has a test pinned to cortex's `CanvasItem` and `CustomCanvas` (`src/store/useStageStore.ts` l.46, l.62).
2. **Fold asks to their answers.** An item may name an ask the system put to the person, not an answer. The card is then the first artifact that names the ask in `derived_from_artifact_id` (a string or a list) and is neither pending nor an ask. "First answer wins", the same rule as cortex's `foldedAskAnswers` (`src/lib/askFold.ts:81`). The server applies the same fold, with a test pinned to cortex's rule. Without it, an answered ask reads as a card with no controls and wrongly lands "unaffected".
3. **Take the head from the server's own record.** The stored id is the root of the chain, and the layout never holds a re-run. The head is the newest re-run of that chain admitted for this canvas, read from the server's admissions, never from the layout value.
4. **Known lag:** saving is debounced. A card dropped just before a change may not yet be stored. It shows "not yet applied", with a re-run button (17.4.2's stated cost).

**Cortex's four names** (step 5, Lane 1's route). These are proposals for the architect to confirm:
1. **What the bar draws from:** `GET /me/canvases/{canvas_id}/settings`, and every change reply carries the same body:
   - `setting_version`;
   - `settings[]`: `{referent, kind, label, value, value_label, offered}`. `offered` is the values that every affected card's options read allows (17.6 item 4);
   - `cards[]`: one per stored item, `{item_id, head, pending, deadline_ms, applied_as, landed_on, outcome, reason, trace_id}`:
     - `head` is the answer to draw now;
     - `pending` is the answer still running, or null. The card moves to it only once its body has landed;
     - `deadline_ms` is set while `pending` is, and cortex bounds its wait by it (the re-run's own deadline, as 17.7's `failed` reads it);
     - `outcome` is absent while the card runs;
     - `trace_id` is set on a `failed` card.

   Cortex draws the head the server names and keeps no second record.
   - **Each `offered` entry is `{value, label}`.** An empty `offered` carries an optional `not_offered` code: `options_not_read`, `search` (the options are drawn as a search, slice 4) or `no_shared_value`. Cortex maps each code to its own sentence. An unknown code, or a missing one, gets the generic sentence.
2. **The change names no cards.** It carries `canvas_id`, `setting_version` and the one changed setting with its value. Step 1 of the list above replaces `answers`.
3. **The per-card case:** `applied_as`, one of `parameter`, `filter` or `unaffected` (cortex's names, which replace the "dimension" in A's `canvas_setting_card.case`). `landed_on` names the parameter or dimension.
   - An entitlement refusal is `outcome: value_refused` with its own `reason`, the same as a single card (step 2). It is not a separate outcome.
   - An unknown `applied_as` reads as `unaffected`.
4. **The controls block's dimensions:** `controls.dimensions[]` uses #693's grain entry exactly, `{dimension, label, refers_to}`, produced by the same `_refers_to_wire` (`finance_agent/main.py:2019`), plus `uses`, a subset of `["filter", "group_by"]`.
   - `refers_to` is `{class: URI}`, `"attribute"`, or null. Null means undeclared, which is the old form, and its label is null too. Absent never means attribute.
   - Only a `{class}` with a full URI joins the canvas.
   - *Asked of fin:* #693 never serves `"value"` for a dimension. Is a value dimension a declaration still to come, or does "value" apply only to parameters such as the CPI floor?
     *(fin, 2026-12-06: `"value"` never reaches this wire today. A dataset contract's `refers_to` is `{class}` or `attribute` only, and its loader refuses anything else; #693's grain and the controls block are both read from the contract. `value` is a parameter kind, such as the CPI floor (17.6 item 3). The output rows of #692 accept `refers_to: value` on a dimension of a result, and no shipped row declares one. If the controls block is ever built from an output row, `_refers_to_wire` gains a `"value"` branch first, because today it writes anything that is not a class as `"attribute"`. Either way a value dimension never joins: only a `{class}` does.)*
5. **The "not yet applied" re-run button** sends the same change request: the same setting and value, at the current `setting_version`.
   - When the value is unchanged, the server doesn't bump the version.
   - It re-reads the layout and runs only the cards whose head didn't run at the current `setting_version`.
   - There is no per-card call, so a change still never names cards.
6. **A stale change** (409 `setting_version_stale`) carries the same body as the settings read, so cortex redraws without a second GET.
7. **How cortex reads a card's state** (cortex's reading, which Lane 1 agrees with). `outcome` refers to the card's re-run at the current `setting_version` only:

   | `pending` | `outcome` | `applied_as` | the card is |
   | --- | --- | --- | --- |
   | set | (absent) | any | running |
   | null | present | any | finished |
   | null | absent | `parameter` or `filter` | **not yet applied**, with the re-run button (item 5) |
   | null | absent | `unaffected` or unknown | unaffected |

   An unknown `outcome` reads as `value_refused`, unchanged.

*(Revised 2026-12-06 at cortex's review against `b01e690f`: item 4 now takes #693's shape exactly, which corrects an earlier draft that wrote `name` and merged attribute into null; item 1 gains `pending`, `deadline_ms`, `trace_id`, `offered` entries and `not_offered`; items 5 and 6 are new. Then at cortex's second note: `not_offered` is a code, and item 7 records cortex's reading of a card's state.)*

## 18. How the ontology mapping is preserved

(fin. Asked by the architect, via Chris, 2026-12-04.)

**The ask:**
- (a) An overlay declares the class it applies to, its inputs by role, and what each parameter
  refers to. It is refused at load without them.
- (b) Every dimension a person can group or filter by declares what it refers to: an ontology class
  or a plain attribute. Say what need-to-know means for each of the two, and what a control offers
  when a dimension is a plain attribute.

**In short.** A deployment's algorithm never names a class or a column in its code. It reaches the
ontology only through declarations on its row and on the contract, and the loader refuses a row or
a contract that leaves one out. So everything that uses the ontology today works the same for an
overlay as for a built-in: routing, resolving a spoken name, the class visibility gate, and the
canvas match in 17.2.

### 18.1 What exists today (fin, read at `4aebadde`)

- **Engine-fin declares referents for two parameters, in code** (`_REFERENT_KIND`,
  `agent_fleet/finance_agent/slots.py`): `program_id` → `fin#Program` and `ca_id` →
  `fin#ControlAccount`. The value is a class URI. Three more (`wp_id`, `wbs_id`, `obs_id`) are
  declared but attached to no parameter.
- **A period is known by its name** (`_PERIOD_SLOTS = {"window"}`), though the finance ontology
  has a `fin#FiscalPeriod` class. The plan version has `fin#Version`. Neither is declared as a
  referent.
- **A measure row** (`policy/measures/*.yaml`) names its module, function, version and
  `derived_from`. It names no class.
- **The contract** (the real-dataset guide) names `scope` (the program column), `roles`,
  `hierarchy`, `period.column` and `version_dimension.column`. It says nothing about what a column
  refers to.
- **A class's visibility is gated per deployment** by `policy/ontology_compartments.yaml`. A
  deployment can set `default_visibility: deny`, so that every class it has not assigned is hidden.
- **One class has an instance grant tied to it today.** `REFERENT_CELLS` in
  `src/iagent/canvas_template.py` maps `fin#Program` to the program-finance cell. Engine-fin's
  program check reads the directory on every call (section 15).

So today the mapping is held partly in code and partly by name. The two rules below move it into
declarations, for built-ins and overlays alike.

### 18.2 (a) What an overlay row declares, and what is refused at load

The row in 1.2 gains `applies_to`, and a `refers_to` on every parameter:

```yaml
applies_to: "http://invincible-agent/fin#Program"     # the class the answer is about
inputs:
  dataset: {contract: notional_harbor}
  roles: [earned, actual]
  params:
    program_id: {required: true, refers_to: {class: "http://invincible-agent/fin#Program"}}
    period: {required: true, range: through, refers_to: {class: "http://invincible-agent/fin#FiscalPeriod"}}
    version: {required: false, refers_to: {class: "http://invincible-agent/fin#Version"}}
    group_by: {dimensions: declared, max: 3}        # each dimension declares its own (18.3)
    filter: {dimensions: declared}
    floor: {type: decimal, default: "0.90", min: "0", max: "2", label: "CPI floor", refers_to: value}
```

*(fin, 2026-12-04: each parameter also declares a `label`, or takes its class's (1.7). 1.2's row shows both.)*

- **`applies_to`** is one class URI: what the answer is about. The parameter whose class is
  `applies_to` is the subject (decision 8). The router joins a verb to the class of what was asked
  about by this field, never by the verb's name.
- **`roles`.** Each must be a role that the contract's `roles` block maps to a column. The function
  reads roles, never columns (1.2).
- **`refers_to` on every parameter**, one of:
  - `{class: <URI>}`: the value is an instance of that class;
  - `value`: a number, flag or choice that refers to nothing in the ontology, such as the CPI
    floor. It is declared, never assumed: a missing `refers_to` doesn't mean `value`;
  - for `group_by` and `filter`, the platform's own declaration: they refer to the dataset's
    declared dimensions, and each dimension says what it refers to (18.3).
- **On the wire** (10.6, 17.3), a parameter whose `refers_to` is a class carries that class URI as
  its `referent`. A parameter declared `value`, and a dimension declared `attribute` (18.3), carry
  no `referent`, so neither is ever global on a canvas (17.2).

**Refused at load,** with the file and the check named in the log (4.2):
1. A row with no `applies_to`, or a parameter with no `refers_to`. An absent declaration is not a
   yes, as for `recomputes` (16.7.1) and in 17.2.
2. A class URI that is not in the ontology the engine loaded. A URI that names no class would pass
   every check and silently match nothing, so it is refused, not carried.
3. A role that the contract doesn't map.
4. An `applies_to` that is not the class of the contract's `scope`. In version 1 a grant reaches an
   answer through its scope, which is the program, so a measure about any other class has no grant
   path yet. This is asked in 14.2, item 8.

The kit runs the same loader (4.1, step 1), so a deployment sees every refusal in its own CI before
it pins a commit.

**Built-in rows follow the same rule.** Their referents move from `_REFERENT_KIND` and
`_PERIOD_SLOTS` onto the rows, and the two maps go once every row declares. Until then the refusal
can't be switched on without refusing the built-ins. Whether a refusal takes out only the row or
the whole engine is 14.2, item 5.

**When.** Cortex's correction in 17.4: a parameter's referent is carried from step 1, the read-only
panel, because that is where settings are first stored and drawn. So these declarations land in
step 1, not step 2.

### 18.3 (b) What each dimension declares

Every dimension that 3.3 lets a person group or filter by declares `refers_to` on the contract,
beside its label (1.5). That covers each hierarchy level, each `dimensions` column, each extra key,
the period and the version. The scope column declares it too.

```yaml
scope: {column: prog_code, refers_to: {class: "http://invincible-agent/fin#Program"}}
dimensions:
  cam_code:    {label: "Control account", refers_to: {class: "http://invincible-agent/fin#ControlAccount"}, label_column: cam_title}
  dept:        {label: "Department", refers_to: attribute}
  charge_code: {label: "Charge code", refers_to: attribute}
  cost_elem:   {label: "Cost element", refers_to: attribute}
period: {column: fiscal_period, label: "Period", refers_to: {class: "http://invincible-agent/fin#FiscalPeriod"}}
version_dimension: {column: plan_rev, label: "Plan version", refers_to: {class: "http://invincible-agent/fin#Version"}}
```

- `{class: <URI>}`: each value in the column is an instance of that class.
- `attribute`: the value is a plain label on the row, with no class. This is declared too, never
  assumed.
- The contract loader refuses a dimension with no `refers_to`, and a class URI that is not in the
  ontology: the same refusals as 18.2.
- **Nothing is inferred from a column's name.** `cam_code` is a control account because the contract
  says so, not because of its name.

### 18.4 Need-to-know for each

| | a class dimension | a plain attribute |
| --- | --- | --- |
| what grants it | the asset grant and the program scope of the rows, as for every read, **plus** the class's own gates: the class's visibility (`ontology_compartments.yaml`), and an instance grant where the class carries one (today only `fin#Program`) | the asset grant and the program scope of the rows it sits on. **It has no grant of its own** |
| whether the dimension is offered at all | only if the person may see the class. A person the class is hidden from isn't offered the dimension, and gets the same refusal as for an undeclared one | inside a granted asset: always where the deployment's vocabulary is `releasable`; only when released where it is `deny` (gov's answer, below). 3.3 decides which columns are dimensions |
| which values are offered | values in the person's authorised read (3.4), less any instance the person holds no grant for, where the class carries one | the distinct values in the person's authorised read, and nothing more |
| on a re-run | each value checked again in full: in the read, the class visible, the instance granted | each value checked again: in the person's authorised read |
| beyond the card | the value can be resolved from words, matched across a canvas (17.2), and drilled to the entity | none of these (18.5) |

- **A class adds checks and never removes one.** The read is always made as the person, and the
  class's gates come on top. So a column declared as a class can only offer fewer values than the
  same column declared as an attribute.
- **Cortex is served only the dimensions a person may see.** It can't tell a hidden dimension from
  an undeclared one, and shouldn't be able to (the table's second row). The card draws what it is
  served, so it needs no change for this (cortex, 2026-12-04).
- **An instance grant is applied in the read, before grouping,** as the program scope is (3.4).
  Otherwise grouping by the dimension would total rows of instances the person can't open, which
  breaks 3.4's drill argument. Today only `fin#Program` carries one, and it is the scope. **If
  another class gains an instance grant later, the read must filter by it before any dimension may
  declare that class.**
- **For an attribute, 3.4's argument is the whole protection.** Its values are visible exactly as
  far as the rows are, and the drill test in 3.4's table holds this. A deployment that needs an
  attribute's values gated has two choices: map it to a class that carries a grant, or leave it out
  of `dimensions` (3.3). There is no per-attribute grant (section 15, column-level grants).
- **Only the declaration says whether a column refers to a hidden class.** If a compartment hides a
  class and the contract declares that column `attribute`, the class gate never sees it, and
  nothing in this design can find that out.
- **gov's answer** (review of 2026-12-04, at `b24bcaa8`): don't try to detect the mislabel. Make it
  fail closed where the deployment has said its vocabulary is secret.
  1. **Under `default_visibility: deny`, an attribute dimension is offered only when the deployment
     releases it.** The release is an explicit entry (contract, column, `granted_by`, `reason`) in
     the same overlay file as the compartments, so whoever hides a class sees every column released
     next to it. An absent release is not a yes.
  2. **Under `releasable`, an attribute is offered as 18.5 says.** A mislabel there is a review
     matter, like 1.6's trust rule.
  3. A test in 3.4's table (and 18.6): in a `deny` deployment, an unreleased attribute is not
     offered, and its refusal is the same as for an undeclared dimension.

### 18.5 What a control offers when a dimension is a plain attribute

- **In group-by:** the dimension, under its contract label (1.5). Grouping by an attribute works
  like grouping by any other dimension (3.2).
- **In a filter:** a choice among its values, matched exactly.
  - The values are the distinct values in this person's authorised read for the answer's scope,
    version and period range, as in 5.2's payload 2 (`cost_elem`, `dept`).
  - Each is labelled by the contract's `label_column` if it names one, and otherwise by the value
    itself (1.5). **The server always sends a `label` on each option,** the value itself when there
    is no `label_column`. Cortex falls back to the value only for an older server that sends none.
  - **The server sends them in label order.** Cortex draws options in the order served and never
    re-sorts, so nobody sorts twice (cortex, 2026-12-04).
  - A long list names the search route instead (Lane 1's section 9), under its three rules (3.4).
  - There is no free text, no pattern and no range. A value is one of the listed values or is
    refused, with the same refusal for an absent value and an unseen one (3.4).
- **What an attribute is not offered:**
  - **As the subject.** The subject is an instance of `applies_to` (18.2), which is a class.
  - **On a canvas bar.** It has no referent, so it is never global (17.2). A deployment that wants a
    canvas-wide filter on it maps it to a class.
    *(fin: cortex's 17.4 speaks of a referent as "the concept or dimension IRI". In fin's reading a
    plain attribute has no IRI, and matching `cost_elem` on two cards over one contract would be a
    match by name. fin proposes that an attribute is never global in version 1. Cortex and the
    architect's table to say.)* *(Cortex agrees, 2026-12-04, and has corrected its wording in 17.4.)*
  - **Resolution from words.** A spoken value for an attribute is checked against the person's
    authorised values and their labels, exactly. Nothing resolves it to an instance. A value that
    matches none is refused like any unlisted value, and the card shows the list to pick from:
    cortex's refused-value line, the reason beside the control and then the list (10.5).
  - **Drill to an entity.** Drill opens the rows, as today. There is no entity to open.

### 18.6 The tests, each with a control (for 3.4's table)

| rule | the test removes it and expects red | the control |
| --- | --- | --- |
| a row with no `applies_to`, or a parameter with no `refers_to`, is refused at load | the loader takes a missing `refers_to` as `value` | the same row declared in full, which loads |
| a contract dimension with no `refers_to` is refused | the loader takes it as `attribute` | the same contract declared in full, which loads |
| a class URI not in the ontology is refused | the loader carries the URI unchecked | a URI in the loaded ontology, which loads |
| a dimension whose class is hidden from a person isn't offered, and its refusal is the same as for an undeclared dimension (gov) | the compartment check removed from the options read, or a refusal that differs from an undeclared dimension's, which would tell the person the hidden class exists | a person who may see the class, who is offered it |
| in a `deny` deployment, an unreleased attribute is not offered, with the same refusal as an undeclared dimension (gov) | the release check removed | the same dimension released, which is offered |
| an instance grant on a dimension's class is applied before grouping | the instance filter applied after grouping | a person granted every instance, whose totals are unchanged |
| an attribute is never global on a canvas | matching by dimension name | two parameters with the same class and kind, which match |
| an attribute filter takes only listed values | a case-folded or substring match | an exact listed value, which answers |

### 18.7 What this changes elsewhere, and what is asked

- 1.2's row and 1.5's contract gain the fields above *(done 2026-12-04: 1.2's row carries them, with
  1.7's labels)*. 3.3's list is unchanged: 3.3 says which
  dimensions exist, and 18.3 says what each refers to.
- 17.1's "giving periods a declared referent is fin's work, in step 2" moves to step 1, at
  cortex's correction (17.4).
- **Asked of the architect** (14.2, item 8): must `applies_to` be the class of the contract's
  `scope` in version 1? fin recommends yes.
- **Answered by gov** (section 12): a column that refers to a hidden class but is declared
  `attribute` isn't detected. Under `deny`, an attribute is offered only when released (18.4).
