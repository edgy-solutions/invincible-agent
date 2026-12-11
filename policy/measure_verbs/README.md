# `policy/measure_verbs/` -- a measure is an overlay row

A row here declares a finance MEASURE: the verb a user can ask for, the pure module that computes
it, the series it returns and the policy it ships under. The proposal is
[`docs/proposals/a-measure-is-an-overlay-row-and-a-cdrl-is-an-export-profile.md`](../../docs/proposals/a-measure-is-an-overlay-row-and-a-cdrl-is-an-export-profile.md)
(Part 1); the loader is `agent_fleet/finance_agent/measure_verbs.py`.

**The platform seeds no measure.** The seven built-in finance verbs are code (`VERBS` in
`agent_fleet/finance_agent/main.py`); this directory exists so the seed layer of ADR-0036 has a
place, and so the image carries the path. Its row `fin_funding_status.yaml` is also a
**source-only row** for a built-in, besides its listing: with `FIN_DATASET_URN` set, funding keeps reading the notional
seed (`source: seed`, `reason: contract carries no funding lines yet`, `ratified_by: owner`)
until the EV contract carries funding lines (ruled 2026-11-09). A row naming a built-in may carry
only `measure_id`, `source`, `reason`, `ratified_by`, `name` and `description` (together) and, with them,
`example_ask`, `group_label` and `default_version`, and `inputs` for `fin_performance_indices` only, carrying only
the two controls (`group_by`, `filter`) under `params` (refused on a `source: seed` row);
anything else is refused at load. `source` stays required on every such row (an overlay row replaces
the seed row whole, so a row that left it out would move funding off `seed`). `name` and
`description` list the built-in in the askable list (each a non-empty string, both or neither; a row
with no `name` is source-only and is not listed). `example_ask` and `group_label` are optional, each a
non-empty string (stripped), and only on a row that also carries `name`; a declared row may carry them
too. `example_ask` is one question that answers with this measure, and `group_label` the heading it is
listed under. An `example_ask` must route to its own verb; the seal for that is a sandbox eval still
to come, so no row in this tree carries either field yet. A built-in's listing also serves its `unit`
when its row declares one, never a shape. The row declares it with `unit`, on a built-in's row only: a
`source: seed` row says exactly `USD` (the seed's figures are in dollars), a `source: asset` row says exactly
`contract` (the dataset's currency, which the dataset contract declares and a row never writes). A verb whose
answer is not money (a ratio, a lookup) declares none, and the boot check refuses a unit on it. `cells` and `synonyms` stay refused on a built-in's
row: it is not cell-gated, its listed cells are the engine's own `DOMAINS`, and its listed phrasings
are its routing synonyms (`VERBS`), so every phrasing offered routes to its own verb. This directory
carries one row per built-in. Under
the flag every other measure reads the asset (`source: asset` is the default). A deployment adds
rows in an overlay:

    MEASURE_VERB_OVERLAY_DIRS=/app/policy/overlays/sample/measure_verbs

(`os.pathsep`-separated, default empty). `MEASURE_VERB_POLICY_DIR` moves the seed. An overlay row
replaces a row of the same `measure_id` whole; `deleted: true` tombstones one, except a built-in that
answers in money: its row declares the `unit`, so boot refuses a tombstone of it. Overlay a full row
that declares `unit` instead. A malformed row set
refuses to boot the engine, naming the file.

`default_version` is the one version the built-in reads when its caller names none, over a dataset
whose contract declares versions (`version_dimension`). It is a non-empty string, stripped; a number, a
boolean or a date is refused at load ("a version is a string, so quote it": `1.0` is the float 1.0). It
is refused on a `source: seed` row (the seed has no versions) and on a declared row (which names its
version itself). With no `default_version` the built-in's `version` slot is mandatory: a question that
names no version is asked which. At boot, with the deployment contract in hand, a `default_version` that
is not one of the contract's declared versions, or that sits on a deployment whose contract declares
none, refuses to start the engine, naming the measure, the file, the default and the versions; no
request is ever refused for it.

A declared STATE row (`kind: state`, e.g. `fin_tcpi`) may list `version` among its params. It is then
required (a state row takes no `default_version`): over a versioned dataset the row reads one version,
the answer carries `version` and `version_source`, and boot refuses a state row that lists none.

A param in `inputs.params` may declare `label`, the words a person sees for it (a non-empty string)
beside `required`; nothing else is read. The engine declares labels for the params it fills, and a
param naming a class takes the class's `rdfs:label`; a row's own `label` wins. A label is never made
from the param's name, and a param left with no label refuses to boot the engine. Each value of a
closed list carries a label too: a version's comes from the contract, where `version_dimension.values`
items are a string (its own label) or `{value: EAC-GOV, label: "Government estimate"}`; a label is
text to show and is never matched, so two values may share one.

A row cannot loosen program visibility: every finance measure is `can_view_program(program_id)`,
deny by default, and a `policy.visibility` key is refused at load.
