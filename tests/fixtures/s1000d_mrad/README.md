# s1000d_mrad fixture

Three files, three separate provenances. Do not hand-edit the first two; regenerate each from its own
source. The third is authored, and changes only by ruling.

## `mrad.ttl`

Six sample S1000D data modules for the array-module fault (`MRAD-ARR-0417`), turned into `mil:`
triples by doc-tools' parser at main `ee377e0a` (`doc_tools/parsers/s1000d_rdf.py`, last changed by
`5027cc8f`, doc-tools #170; `5027cc8f` gives the same file). This is a SAMPLE corpus over six sample
MRAD XML data modules, not the whole MRAD manual.

Regenerate it from the parser's output when its rules change, and never edit the triples by hand. For
each of the six XML files in doc-tools `tests/fixtures/s1000d/mrad/`, in name order, run
`S1000dGraphBuilder(doc_id=<the file's name>).parse_data_module(<its bytes>)` (it returns the module's
URI), parse that builder's `serialize()` turtle into one `rdflib.Graph` with `mil` bound, serialize the
whole graph as turtle, and put the provenance comment on top.
Run over doc-tools `4a6df088`, those steps give a graph isomorphic to the copy this one replaced
(99 triples). This copy has 209. Only two old triples are gone: the tool's label on 520A and 720A was
its part number, and is now its name.

## `GROUND-TRUTH.json`

Copied unchanged from `dt63/tests/fixtures/s1000d/mrad/GROUND-TRUTH.json` (the doc-tools PR #63
branch). Its own `status` field says what this README repeats: it is a **DRAFT** — "ground truth
when both sides confirm it" (ADR-0046 v2 §9) — not yet a ratified cross-repo contract. Treat
disagreements between this file and what the declared-query verb actually returns as findings to
report, not defects to silently patch over in either file.

## `walk-MRAD-ARR-0417.json`

THE CONTRACT 7f BUILDS TO (architect, 2026-10-16): the expected rendered walk for `MRAD-ARR-0417`,
options and all. `mrad.ttl` stays the per-module drift check. Ruled shape: an option's DMC became
`procedures[]` (ordered; RULED 2026-10-17: min 0, the field always present), and an option may
carry cited values `{value, evidence_ref}`.

- `citations` is the real `s1000d_fault_walk` rendered over `mrad.ttl`, not a transcription.
  DMCs are canonical labels, with no `DMC-` prefix. `bit_text` is the module's own text.
- `tools`, `ipd_items` and `warnings` (ordered by the architect, 2026-11-30) are the same walk's, beside
  `citations` so that `citations` stays what `GROUND-TRUTH.json` pins: the support equipment each cited
  procedure requires; every catalog item of the illustrated parts module with its figure's title, its
  quantity as the manual's own text; and every warning in the required-safety section of the isolation
  module and of the modules it refers to, with its place in the module. A warning inside a procedure's step
  is not in the graph, so the walk does not return it.
- `options` are `GROUND-TRUTH.json`'s four. Each one's `dmcs` is split by what it is
  (OVERRULED, architect 2026-10-17: 421A is the module an option comes FROM, not a procedure):
  - `procedures[]` holds only the procedural modules: `520A` then `720A` for the two replace
    options, and `[]` for options 1 and 2. An option with no procedures is an inspect/observe
    option, and its `action` text carries it (architect, 2026-10-17: min 0, field required);
  - 421A stays in `citations.fault_isolation`, and each `action` cites it: the values are 421A's
    `isolationAction` text, verbatim;
  - the IPD module (941A) is the `evidence_ref` of the part values it supplies;
  - option 4 cites the 320A interval, `{value: "180 days", evidence_ref: 320A}`, the same shape
    (the value is the label of 320A's `Periodic_Array_Inspection` planning interval).

`tests/test_the_mrad_walk_contract_agrees_with_its_fixture.py` seals it against `mrad.ttl`. The
order of the PROCEDURES is not in `mrad.ttl` (`refersToDataModule` is a set), so no arm checks it. The
steps within each procedure are an `rdf:List` since the regeneration of 2026-11-30.
