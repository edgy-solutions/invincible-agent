# invincible-agent helm chart — changelog

## 0.4.109 — not yet cut

**Opened after the 0.4.108 cut (`52a494b4`).** Any PR that changes `helm/**` puts its bullet in this section, never in the dated 0.4.108 section. `Chart.yaml` stays at 0.4.108 until the cut, and the chart seal reads this heading as the bump that is owed (`pending`).

- **A new routing switch, off: `IAGENT_ROUTING_MODEL_CLASS_FOR_ITS_VERB` (Lane 74, #1051).** It is declared commented out in `values.yaml`, and no values file sets it. When on, and only when engine O's name lookup replaced the subject model call's class, the supervisor makes the model's class the subject if the chosen verb is registered on it and takes the named thing in a slot; otherwise the lookup's class stands. A verb registered on a parent of the lookup's class keeps the lookup's class, so a named table or dashboard is not moved to Dataset. It changes answers: on perf's saved thirty, C-2, F-2 and F-3 move to the model's class and F-4 does not. The verb, its endpoint and the named thing are unchanged.

## 0.4.108 — 2027-01-01

**0.4.108 is 0.4.107 (`5ed55665`) plus the 14 merges below, `5ed55665..21bc6f6c`, in the order they landed.** The architect, via Chris, ordered it on 2027-01-01: drafted from current master, and cut once the seals pass, master's CI is green and this list matches the merges. It is the release for the manual-walks trial, and carries the four PRs the trial needs: #938, #1036, #1038 and #1042.

| order | PR | merge | lane | what |
| --- | --- | --- | --- | --- |
| 1 | #1042 | `b635f2c4` | Lane 74 | Engine O resolves a fault code to the MAINTENANCE modules that state it (switch off) |
| 2 | #1039 | `54a0e761` | sdk-linux | Pin iagent-mesh 0.9.38, and define the reads it requires |
| 3 | #1036 | `8025be16` | build-linux | Engine E reads the pieces doc-tools stores, behind their own switch (switch off) |
| 4 | #1038 | `fc404bac` | saf | The trial caller's grants for the two data modules the manual-walks trial reads (access change) |
| 5 | #1014 | `13c22c64` | Lane 74 | The served-class query reads the universal referent, so explain serves a class (behaviour change) |
| 6 | #1043 | `6cdbbb85` | build-linux | Engine E: contents and meaning over stored pieces (switch off) |
| 7 | #1040 | `230e3467` | sdk-linux | Engine O's policy rules are read through MeshOntology (changes a reply; roll condition below) |
| 8 | #1041 | `549b512b` | sdk-linux | Engine E reads the graph's schema through the SDK, as the person asking (changes a reply) |
| 9 | #1044 | `0c8f02bb` | sdk-linux | Promotion: the steward's row edits go through the SDK graph writer (changes a reply) |
| 10 | #938 | `df42c4d4` | Lane 74 | The fixed walks reach sub-steps one hop at a time through their admitted parent (switch off) |
| 11 | #1045 | `fd2c4f45` | build-linux | Engine E: stored pieces stop on a lost link, hold pages' steps and warnings, and cut long contents (switch off) |
| 12 | #1046 | `348ba915` | sdk-linux | A person's recent answer times are read through the SDK (changes one reply) |
| 13 | #1048 | `3ba594fb` | sdk-linux | Archive and unarchive an answer through the SDK (changes one reply; not run on a real Neo4j) |
| 14 | #1047 | `21bc6f6c` | Lane 74 | The class lookup may decide the subject before the model (switch off) |

**Cortex:** unchanged from 0.4.107: cortex-ui master at `25728b8f` (#92), index `05528f43`.

**Every new switch ships off, and no values file sets any of them.** New in this release: `PIECE_STORE_WALKS_ENABLED` on engine E (#1036, #1043, #1045), which does nothing without `MANUAL_WALKS_ENABLED`, and `IAGENT_ROUTING_LOOKUP_BEFORE_SUBJECT` on engine O (#1047), declared commented out in `values.yaml`. Already in 0.4.107 and still off: `MANUAL_WALKS_ENABLED`, `MANUAL_QUESTIONS_ROUTED`, `MANUAL_SEARCH_VIA_MESH` and `PREDICATE_NARROWING`. Two of those change meaning in this release: #938 lifts the code's own hold on `/manual_walk`, so turning `MANUAL_WALKS_ENABLED` on now opens the route, and #1042 makes engine O read `MANUAL_QUESTIONS_ROUTED`, registering its fault-code resolver only when it is on. `MANUAL_CONTENTS_LIMIT_CHARS` (#1045) is a limit, not a switch; unset, a contents answer over 20,000 characters is cut, and says so. Turning any switch on is its own decision.

**Before the roll:** the rendered diff against the live release goes to Chris, and the roll waits on his yes. 0.4.108 changes no chart template. Of the 14 merges, only #1039 (the broker's `meshSdkVersion`) and #1047 (a commented-out entry in `values.yaml`) touch `helm/`, with this file. #1038's grant rows take effect through the grant sync, which Chris runs. **#1040 rolls only when engine O's token check is confirmed on.** Both of these must be seen on the release it goes to, before the roll; otherwise policy rules stop loading:
1. Engine O's pod has `MESH_JWT_JWKS_URL`, `MESH_JWT_ACCEPTED_ISSUERS` and `MESH_JWT_ACCEPTED_AUDIENCES`, none of them empty. The chart fills the two lists from `acceptedIssuers` and `acceptedAudiences`, whose defaults are empty.
2. Engine O's log has a line `caller: svc:engine-a (verified) ... path=/policy_rules`. The image that runs today prints it too, so it can be read before the roll. Any other word in the brackets, or no such line, means do not roll. `REQUIRE_TRANSPORT_AUTH` is not the check: it decides whether an unverified caller is refused, not whether a token can be verified.

**After the roll:** the six-leg check; the legs should show mesh SDK 0.9.38. Engine O's log shows the same `(verified)` line for `/policy_rules`, and engine A has a loaded ruleset (#1040).

**Upgrade notes:** every pod restarts on the chart bump. `iagent-mesh` moves from v0.9.37 to v0.9.38 across the fleet, the broker's `meshSdkVersion` with it (#1039). Engine O now checks `POLICY_RULE_TYPE_IRI` and `POLICY_CHANGE_CLASS_PRED` when it starts, so a blank or malformed one stops it at start (#1040); the chart sets neither.

**Not in 0.4.108:** #1020 (the central gateway mounts the delegates file for dag-tools #260), a chart change that waits on Chris's word.

- **The broker installs SDK v0.9.38 (#1039).** `domainBroker.meshSdkVersion` moves from `v0.9.37` to `v0.9.38` with every engine's pin. It is one value by construction: `tests/test_lock_coherence.py` refuses a broker on another version. No other chart value changes.
- **A new routing switch, off: `IAGENT_ROUTING_LOOKUP_BEFORE_SUBJECT` (Lane 74, #1047).** It is declared commented out in `values.yaml`, and no values file sets it. When on, engine O decides the subject from the name lookup, with no subject model call, when the question names one thing, the lookup places it in one class that can be answered, and no other offered class has a verb that takes that class as a required parameter. Turning it on is its own decision.

- **The manual-walks trial** (Lane 74, build-linux and saf; #938, #1036, #1038, #1042, #1043, #1045). All behind switches that stay off. The fixed walks reach sub-steps one hop at a time, only through steps the caller may read (#938). Engine E can read the pieces doc-tools stores, asking `can_read` about the piece's own document (#1036), with contents and meaning over them (#1043). A walk over stored pieces stops on a lost link, steps and warnings over documentation pages are held off in code, and a long contents answer is cut and says so (#1045). Engine O resolves a fault code to the MAINTENANCE modules that state it, behind `MANUAL_QUESTIONS_ROUTED` (#1042). #1038 adds the trial caller's two document grants to `policy/asset_grants.yaml` (access change).

- **Engine O's policy rules are read through `MeshOntology`** (sdk-linux, #1040). CHANGES A REPLY. `/policy_rules` reads as the caller the token check verified, never as a name from the request. A caller the check did not verify gets a 500 and no store is asked; unreadable Turtle from the store is a 500; a graph with no rules answers `"turtle": ""`. **Roll only under the condition above.**

- **Explain serves a class** (Lane 74, #1014). BEHAVIOUR CHANGE. The universal verb counts only on an explain question that names no resolved thing. An explain question that names something answers 503 when engine O's own lookup answers 5xx.

- **Engine E reads the graph's schema through the SDK, as the person asking** (sdk-linux, #1041). CHANGES A REPLY. A request that names no person, or names a service, reads no schema; `get_graph_schema` answers `CallerRequired`, or `SchemaNotRead` when the store fails. A short Neo4j outage is no longer retried.

- **Promotion's row edits go through the SDK graph writer** (sdk-linux, #1044). CHANGES A REPLY. When one of the four converted steps fails, its 503 keeps its status and error name, and its text names `IngestGraphUnreachable` or `IngestGraphFailed`.

- **The gateway's answer reads and writes go through the SDK** (sdk-linux, #1046, #1048). Each changes one reply, for a service caller only: recent answer times give a service `expected_ms: null` (#1046), and archive or unarchive gives a service that owns an answer a 404 (#1048). Replies to a person are unchanged. **#1048's archive write has not run on a real Neo4j, and it has no switch:** every run used the store double, and it is live once rolled. The gateway's direct graph calls go from 16 to 14.

## 0.4.107 — 2026-12-31

**0.4.107 is 0.4.106 (`cbaa2ec9`) plus the 76 merges below, `cbaa2ec9..91377f93`, in the order they landed.** Each merged at a head that carried its reviewer's approval or carry. The architect, via Chris, ordered this cut PR prepared as a draft on 2026-12-28, and ordered the cut on 2026-12-31, once #1035 had merged and master's CI was green there.

| order | PR | merge | lane | what |
| --- | --- | --- | --- | --- |
| 1 | #933 | `112f82e0` | sdk-linux | The newest answer in a fold is read through the SDK, for its owner (behaviour change) |
| 2 | #937 | `248d8018` | sdk-linux | Engine E drops the tool that ran any Cypher it was given |
| 3 | #944 | `f012a4ec` | Lane 1 | ADR-0055: the two 2026-12-22 amendments, and the indicator measured at four |
| 4 | #946 | `eb9daa50` | Lane 1 | Keycloak: declare hostname v2 only, and seal against v1 options |
| 5 | #940 | `2df22d84` | sdk | Registrar read-back probe asks the edge through the SDK writer |
| 6 | #992 | `102c9802` | build-linux | Retry the spaCy model download in the engine image build |
| 7 | #989 | `74ec5f99` | sdk-linux | The live asset seal reads the ticket gateway's own line |
| 8 | #982 | `578ba694` | build-linux | The registrar's health and refusal log carry a reason, a type and a hash |
| 9 | #959 | `03ba8e6f` | build-linux | ADR-0009 cites its code by name, not by line number |
| 10 | #960 | `426448d5` | build-linux | ADR-0037 cites its code by name, not by line number |
| 11 | #961 | `267afd84` | build-linux | ADR-0040 cites its code by name, not by line number |
| 12 | #962 | `e2367bf5` | build-linux | ADR-0051 cites its code by name, not by line number |
| 13 | #963 | `9e7bac24` | build-linux | ADR-0063 cites its code by name, not by line number |
| 14 | #964 | `ce2c762d` | build-linux | ADR-0002 cites files in another repository without line numbers |
| 15 | #965 | `eb5ea6fe` | build-linux | ADR-0025 cites its code by name, not by line number |
| 16 | #986 | `afd172fb` | build-linux | ADR-0046 cites its code by name, not by line number |
| 17 | #994 | `13e53288` | sdk-linux | A blank domain matches nothing instead of widening a read |
| 18 | #995 | `f2ea38c9` | sdk-linux | A grant list of only blank names gives no grant |
| 19 | #991 | `59c230fc` | sdk-linux | fix(engine-o): check the form of the address and the graph's name before writing |
| 20 | #993 | `40d6338a` | sdk-linux | Engine E: search the manual text through the mesh reader, behind a switch (off by default) |
| 21 | #967 | `26b83e68` | sdk-linux | The model library's own diagnostics are in no log (BAML_LOG=off in code) |
| 22 | #968 | `3553199c` | sdk-linux | The DataHub wrapper logs one line per answer: status, result count, entity type |
| 23 | #969 | `ea46733e` | sdk-linux | /readyz and a failed registration say a reason, not an exception's text |
| 24 | #970 | `5111bc12` | sdk-linux | Engine O's route errors say a reason, not an exception's text |
| 25 | #980 | `82519f90` | sdk-linux | /search_predicates asks the fleet's reader whether the collection is there (behaviour change) |
| 26 | #996 | `0dc462e3` | sdk-linux | /search_predicates returns only actions on classes the caller may see |
| 27 | #966 | `b55a87c7` | build-linux | ADR-0044 cites files in another repository without line numbers |
| 28 | #929 | `90cb63be` | sdk-linux | The decision map reads its classes through class_edges (behaviour change: reply order and edge cases) |
| 29 | #920 | `2279ac2c` | sdk-linux | Engine O reads the subject's chain and the pool's labels as itself |
| 30 | #971 | `9eea3dd0` | sdk-linux | Engine O logs an uncaught exception by kind and place, not by its text |
| 31 | #972 | `f7a4bcf2` | sdk-linux | Engine O's log refers to what the caller typed by a hash |
| 32 | #973 | `4ef9d9ea` | sdk-linux | Engine E's log lines hold counts, reasons and hashes |
| 33 | #975 | `a4f495e9` | sdk-linux | The version mount and the BFF's menu line log a type and a hash |
| 34 | #977 | `630e4e0f` | sdk-linux | Four connection lines name the setting, not the store's address |
| 35 | #987 | `1c8d1819` | sdk-linux | fix(datahub-wrapper): a failed call logs a reason, a type and a hash |
| 36 | #990 | `1d4460d2` | sdk-linux | test: no launch file starts a service at debug or trace |
| 37 | #997 | `f7e18ac9` | sdk-linux | The graph reader treats a blank domain as matching nothing |
| 38 | #1005 | `8b17165d` | sdk-linux | Actions are put to the model only on classes the caller may see |
| 39 | #1006 | `ac672b87` | sdk-linux | A domain name a request sends is never replaced by a default |
| 40 | #1007 | `bcbccbe8` | sdk-linux | A blank policy graph name reads nothing |
| 41 | #923 | `c552ee6c` | sdk-linux | Neo4jExplore: the SDK's explore reads over Neo4j |
| 42 | #1000 | `768fbae2` | build-linux | ADR-0021 cites files in another repository without line numbers |
| 43 | #1002 | `7a3a17ec` | build-linux | ADR-0038 cites its code by name, not by line number |
| 44 | #1003 | `fdcc13ea` | build-linux | ADR-0056 cites its code by name, not by line number |
| 45 | #985 | `5f61d698` | build-linux | The registration saga says a reason, a type and a hash |
| 46 | #999 | `051df768` | build-linux | ADR-0068 cites its code by name, not by line number |
| 47 | #1001 | `8ba8418c` | build-linux | ADR-0026 cites its code by name, not by line number |
| 48 | #998 | `fcff9b49` | build-linux | ADR-0050 cites its code by name, not by line number |
| 49 | #1012 | `10b646cd` | build-linux | The gateway says when every stage happened, on every path |
| 50 | #1015 | `9eb52860` | Lane 74 | The scope bind keeps the lot's list when the spoken value is not in it |
| 51 | #1013 | `fa18fad9` | build-linux | CHANGELOG: #1012 must not roll before cortex-ui #89 is live |
| 52 | #1008 | `1ce71f36` | sdk-linux | /find_compatible_verbs reads all three legs through MeshGraph.verbs_for |
| 53 | #1009 | `e80e592c` | sdk-linux | Engine W's prompt list of filters is read through the SDK, for the caller |
| 54 | #988 | `090dde38` | sdk-linux | A process's log gives a failure's place and hash, not its text |
| 55 | #1011 | `af7d8e0f` | build-linux | Engine E can run the fixed manual walks, behind a switch that is off |
| 56 | #1017 | `eef89c38` | build-linux | Engine E's walks read an S1000D data module, behind the same switch |
| 57 | #1018 | `39d77a9e` | sdk-linux | The process-log test looks for the long path as twenty digits, not three (test only) |
| 58 | #918 | `377f74ef` | sdk-linux | The slot chain is walked through the artifact adapter |
| 59 | #1016 | `4a6bdf55` | Lane 74 | The arity abstain names its noun, and claims no list it never read |
| 60 | #1021 | `3cf64118` | build-linux | Engine E: a fixed walk's answer is written from its rows by code |
| 61 | #1024 | `8bca4ff6` | build-linux | Engine E: a manual question is answered, asked back, shown passages, or told nothing was found |
| 62 | #932 | `4365f2de` | sdk-linux | A verb on a class the caller may not see is not offered (behaviour change) |
| 63 | #1019 | `4de8eac6` | sdk-linux | The data analyst reads as a named person only when the caller may name them (behaviour change; roll only with no analyst run in progress) |
| 64 | #1023 | `3f74ee97` | Lane 74 | The generalist fallback hears the router's reason, verbatim |
| 65 | #1026 | `30fe138e` | sdk-linux | Pin iagent-mesh v0.9.37 across the fleet, the broker's `meshSdkVersion` with it |
| 66 | #1028 | `4b07ada8` | sdk-linux | The DataHub wrapper's two lineage routes read through the SDK's MeshCatalogue (behaviour change; rolls only with cortex-ui #92) |
| 67 | #1027 | `8122299a` | Lane 1 | Known reds: the 19 Windows-only reds get a file that CI never reads (tests only) |
| 68 | #1030 | `7d4ca617` | build-linux | Engine E: passages searched within what the person may read, and warnings held to a stored count |
| 69 | #1025 | `042ea4a7` | Lane 74 | The router says why: three coverage gaps abstain, one leads the generalist (behaviour change) |
| 70 | #1033 | `203c793a` | sdk-linux | The real-clients deadline test no longer depends on what ran before it (tests only) |
| 71 | #1032 | `c7e8e03a` | sdk-linux | Engine O's two graph writes go through the SDK's JenaOntologyWriter (behaviour change) |
| 72 | #1029 | `6f06db59` | fin | The finance actions can be narrowed before the model picks one, behind a switch that is off |
| 73 | #1034 | `2d9346fe` | sdk-linux | The gateway's two figure reads go through the SDK (behaviour change) |
| 74 | #1035 | `0800a4de` | Lane 74 | A request shape is never offered as a subject class (fault d; behaviour change) |
| 75 | #1031 | `9ba4c0f2` | Lane 74 | Engine E: a manual question reaches the manual routes when the switch is on (switch off) |
| 76 | #1037 | `91377f93` | fin | Engine O's action narrowing reads its four lists from configuration (no behaviour change; switch off) |

**Cortex:** cortex-ui master at `25728b8f` (#92), index `05528f43` (0.4.106 had `e8d9aed1` (#85), index `3e8533e0`). Chris, via the architect, ordered the pin moved twice: first to the image built from `ae822caa` (#89), so #1012 and its cortex-ui counterpart go out in the same roll, and then, on his yes of 2026-12-31, to the image built from `25728b8f` (#92), so #1028 and its cortex-ui counterpart go out in the same roll. `e8d9aed1..ae822caa` adds #86, #87, #73, #74, #75, #76, #88, #80, #78, #90 and #89; `ae822caa..25728b8f` adds #91 and #92 (20 files, all under `src/`). Neither range changes a Dockerfile, entrypoint, `package.json` or lock file, or an `import.meta.env` read; the one workflow change, in the first range, moves the contract check's `PRODUCER_REF`. Measured anonymously on 2026-12-31: the full sha `25728b8f` resolves to `05528f43`, an OCI index (linux/amd64, linux/arm64), and `latest` resolves to the same index; `ae822caa` still resolves to `7019a72e`.

**Before the roll:** the rendered diff against the live release goes to Chris, and the roll waits on his yes. 0.4.107 changes no chart template. Of the 76 merges, only #946 (a comment in `values-sandbox.yaml`), #1013 (this file) and #1026 (the broker's `meshSdkVersion`, below) touch `helm/`; the cut itself moves the cortex-ui pin (above), so the rendered diff shows the frontend image change. No Topaz manifest changes. **Roll only when no data analyst run is in progress** (#1019, below). **#1028 rolls only together with cortex-ui #92** (below): this cut pins the image built from cortex-ui `25728b8f` (#92, above), so the two go out in the same roll; do not roll #1028 with an older cortex-ui.

**After the roll:** the six-leg check. Ask one question through the gateway and read the `elapsed_ms` of each `pipeline_stage` event (#1012), and check that the thinking card's counter for the running step keeps counting (cortex-ui #89).

**Upgrade notes:** every pod restarts on the chart bump. `iagent-mesh` moves from v0.9.35 to v0.9.37 across the fleet, the broker's `meshSdkVersion` with it (#1026). `setup/ontologies/docs_corpus.ttl` changes (#944, the docs corpus regenerated); the change reaches the cluster with the next ontology refresh. Two new switches ship **off**: `MANUAL_SEARCH_VIA_MESH` (#993) and `MANUAL_WALKS_ENABLED` (#1011, which also holds the route off until #938). Turning either on is its own decision.

**Not in 0.4.107:** #1020 (the central gateway mounts the delegates file for dag-tools #260), a chart change that waits on Chris's word.

- **Every progress stage carries its time** (build-linux, #1012, #1013). BEHAVIOUR CHANGE. **This cut pins the cortex-ui image from `25728b8f` (#92), which contains #89, so the two go out in the same roll; do not roll #1012 with a cortex-ui older than #89.** Each `pipeline_stage` event the gateway sends now has `elapsed_ms`, counted from the start of its stream. Before, only the direct path set it. The thinking card shows a served `elapsed_ms` as a fixed number, so without cortex-ui #89 the running step's counter stands still. On the direct path `locating` is sent before the direct stages but carries a later time, so the numbers do not always rise in the order the events arrive.

- **A blank domain never widens a read** (sdk-linux, #994, #995, #997, #1006, #1007; saf's ruling of 2026-12-25). BEHAVIOUR CHANGES. A blank domain name matches nothing; only a caller that gives no scope at all searches every domain (#994). A grant list of only blank names gives no grant (#995). The graph reader treats a blank domain as matching nothing (#997). A domain name a request sends is never replaced by `MAINTENANCE` (#1006), and a blank `/policy_rules` graph name is never replaced by another graph (#1007).

- **Actions are offered only on classes the caller may see** (sdk-linux, #996, #1005, #932; saf's ruling of 2026-12-25). BEHAVIOUR CHANGES, with `ENABLE_AGENTIC_AUTH` on. `/search_predicates` returns an action, and `/classify_predicate` puts it to the model, only when the caller may see both the class it takes and the class it returns. Engine O offers a verb only on a class the caller may see (#932, behaviour change).

- **Engine O's reads go through the SDK** (sdk-linux, #933, #929, #920, #923, #1008, #980). The newest answer in a fold is read through the SDK, for its owner (#933, behaviour change). The decision map reads its classes through `class_edges` (#929, behaviour change in reply order and edge cases). The subject's chain and the pool's labels are read as engine O itself, with replies unchanged (#920). `Neo4jExplore` gives the SDK's explore reads over Neo4j (#923). `/find_compatible_verbs` reads all three legs through `MeshGraph.verbs_for` (#1008; one error's wording and one trace field change). `/search_predicates` asks the fleet's reader whether the collection is there (#980): a store that raises is now the documented 503, not an uncaught 500.

- **Engine W's prompt list of filters is read through the SDK, for the caller** (sdk-linux, #1009). BEHAVIOUR CHANGE only when the list cannot be read or no caller is named.

- **The data analyst reads as a named person only when the caller may name them** (sdk-linux, #1019). BEHAVIOUR CHANGE: replies change. **Roll the data analyst only when none of its runs is in progress.** #1019 adds a first step to every run, and Restate replays a run by its list of steps, so a run that started before the roll will not match the new code; it fails and is asked again.

- **The slot chain and the arity abstain** (sdk-linux #918, Lane 74 #1016). The slot chain is walked through the artifact adapter (#918). The arity abstain names its noun, and claims no list it never read (#1016).

- **The broker installs SDK v0.9.37 (#1026).** `domainBroker.meshSdkVersion` moves from `v0.9.35` to `v0.9.37` with every engine's pin. It is one value by construction: `tests/test_lock_coherence.py` refuses a broker on another version. No other chart value changes.

- **The generalist fallback hears the router's reason, verbatim** (Lane 74, #1023). The reason is logged as a hash prefix and a length only.

- **The router says why** (Lane 74, #1025; fault i, part b). BEHAVIOUR CHANGE. When the router finds no match, code writes the reply's first sentence; no model is called for it. `subject_unknown` and `instance_not_found` now abstain with that sentence and the router's candidates, and `domain_scope_excluded` abstains naming no candidates; before, all three went to the generalist. `no_compatible_verbs` still goes to the generalist, with the router's sentence first. An unreachable Engine O `/resolve` is now an `INFRA_ERROR` with the routing-infra reply. Engine F shows an abstain's message as written. The ADR-0008 amendment draft is in the same PR.

- **The canvas's lineage read goes through the SDK** (sdk-linux, #1028; saf's rulings of 2026-12-31). BEHAVIOUR CHANGE. `/lineage_by_platform` and `/lineage_edges` read through the SDK's `MeshCatalogue`. A failed lineage read now answers with an `error` (`lineage_unavailable`) instead of an empty list, and a no on the gate's second ask gives the route's own denied reply. **Roll only together with cortex-ui #92** (`25728b8f`, the pin this cut carries), which shows such an `error` to the person as a failure; without it the canvas cannot tell a failed read from "no lineage".

- **The scope bind keeps the lot's list when the spoken value is not in it** (Lane 74, #1015). BEHAVIOUR CHANGE. It decides row C-5 of the thirty-run bins.

- **A request shape is never offered as a subject class** (Lane 74, #1035; fault d, the architect's ruling of 2026-12-31). BEHAVIOUR CHANGE. Engine O no longer offers a class that only describes a verb's input as a subject class: six of the nine classes under `mesh:Request` are removed from the class list (`Request`, `KnowledgeQuery`, `GraphQuery`, `CatalogAssetQuery`, `CatalogScopeQuery`, `DatasetAnalysisRequest`). `AgentTask`, `InstanceClass` and `InstanceIdentifier` stay, each the input of a working verb. It decides rows D-1, D-3 and D-6 of the thirty.

- **Engine O checks an address before it writes** (sdk-linux, #991). `/write_item_state` and `/write_decision_record` refuse a malformed address or graph name with 400.

- **Engine O's two graph writes go through the SDK's writer** (sdk-linux, #1032). BEHAVIOUR CHANGE. `/write_item_state` and `/write_decision_record` write through `JenaOntologyWriter`, which asks for the same capability again right before it writes; the PR adds no policy row. A write taken or refused before gets the same reply as before. Four new cases stop a write: a no on the writer's ask (403), an authorizer it cannot reach (503), a write record that cannot be written (503 `write_not_recorded`), and a `JENA_UPDATE_ENDPOINT` not of the form `<base>/<dataset>/update` (503). No chart or values change.

- **Engine E** (sdk-linux, build-linux and Lane 74, #937, #993, #1011, #1017, #1021, #1024, #1030, #1031). The tool that ran any Cypher it was given is gone; nothing used it (#937). The manual search can go through the mesh reader, behind `MANUAL_SEARCH_VIA_MESH`, off (#993). `POST /manual_walk` runs the fixed walks, behind `MANUAL_WALKS_ENABLED`, off; while off it answers 404 (#1011). Its walks can read an S1000D data module, behind the same switch (#1017). A fixed walk's answer is written from its rows by code (#1021). A manual question is answered, asked back, shown passages, or told nothing was found (#1024). Behind the same switch, passages are searched within what the person may read, and a data module's warnings are checked against its stored count (#1030). A person's question sent to `/query_graph` can go to the `/manual_question` order instead of the agent loop, behind `MANUAL_QUESTIONS_ROUTED`, off, which also needs `MANUAL_WALKS_ENABLED`; only a run launched for a person is routed, never a workflow step (Lane 74, #1031).

- **Logs name a reason, a type and a hash, never a message's text** (sdk-linux and build-linux, #967, #968, #969, #970, #971, #972, #973, #975, #977, #982, #985, #987, #988, #990). The model library's diagnostics are off in code (#967), and no launch file starts a service at debug or trace (#990).

- **Keycloak hostname v2 only** (Lane 1, #946). Keycloak 26 logs and ignores the hostname v1 options (`KC_HOSTNAME_STRICT_BACKCHANNEL`, `_URL`, `_ADMIN_URL`, `_PATH`, `_PORT`, `_STRICT_HTTPS`). A comment above `keycloak.env` in `values-sandbox.yaml` now says the chart declares v2 only, and that back-channel behaviour is `KC_HOSTNAME_BACKCHANNEL_DYNAMIC`. A new seal, `tests/security/test_keycloak_declares_no_hostname_v1_option.py`, refuses a v1 key under `keycloak.env` in any committed values file, and a `KC_` v1 env entry in any template. Rendered effect: none, because the values edit is a comment.

- **The registrar** (sdk and build-linux, #940, #982, #985). The read-back probe asks the edge through the SDK writer (#940).

- **The gateway's two figure reads go through the SDK** (sdk-linux, #1034; saf's figures rulings of 12-24 and 12-25). BEHAVIOUR CHANGE. `GET /data_module/figures` and the `has_figures` hint on an answer's sources walk from a data module to its figures through the SDK; who may see which figure is decided as before. Figures come back in the order of their uris. While the directory cannot answer, a data module not in the graph gets a 503 and no `has_figures` hint, as one in the graph does. A node is treated as a figure only when it is labelled `Figure`, has no data module label and links to no figure itself; `MAINTENANCE` may be among its labels. The gateway's direct graph calls go from 21 to 20.

- **Finance actions can be narrowed before the model picks one** (fin, #1029, #1037). Behind `PREDICATE_NARROWING`, which no values file or chart sets; with it unset, the action list, the response and the model call are unchanged. Its four lists (the domains, the stop words, the declared neighbours and the action that never narrows alone) then moved from code to `policy/predicate_narrowing.yaml`, which the agent image carries; the file is checked strictly, and a missing or invalid one gives every question the full list. `PREDICATE_NARROWING_DOMAINS` is removed; nothing set it (#1037).

- **Docs and seals.** Fifteen ADRs cite their code by name, not by line number (build-linux). ADR-0055's two 2026-12-22 amendments (Lane 1, #944). The live asset seal reads the ticket gateway's own line (#989). The engine image build retries the spaCy model download (#992). The real-clients deadline test no longer depends on what ran before it (sdk-linux, #1033).

**Known issues:**
- **A question with several parts is routed to one action**, as in 0.4.106.

## 0.4.106 — 2026-12-24

**0.4.106 is 0.4.105 (`a6a1d81f`) plus the 56 merges below, `a6a1d81f..78dc9367`, in the order they landed.** Each merged at a head that carried its reviewer's approval or carry. The architect, via Chris, ordered the cut on 2026-12-24 to carry the registrar fix (#956): on 0.4.104 the registrar refused every presentation registration, so engine-f could not start on that release.

| order | PR | merge | lane | what |
| --- | --- | --- | --- | --- |
| 1 | #885 | `981f1e71` | fin | A built-in names the module that computed it, at its version (ADR-0053 §5) |
| 2 | #890 | `a7b26ab7` | fin | ADR-0052's status table and ADR-0045's header, re-read from the code |
| 3 | #907 | `9e0695eb` | fin | A built-in with no module, a lookup and a drill page send no method_module |
| 4 | #893 | `ae5e832d` | sdk | Registrar: one plain line when a registration re-embedded rows after a served-model swap |
| 5 | #886 | `35d829b6` | Lane 74 | ADR-0038 stage 2's missing seal: the trace shape refuses an unknown slot |
| 6 | #899 | `d525b590` | sdk | Census: list the registrar's catalogue emit as a ruled direct call |
| 7 | #887 | `5cf8aa71` | sdk | ADR-0014: refuse a complete dataset URN in engine source |
| 8 | #904 | `309a9396` | Lane 1 | Register the two Linux lanes under the ids they committed as |
| 9 | #905 | `60b77de3` | Lane 1 | Make the pre-push hook executable in the index |
| 10 | #908 | `41326de9` | sdk-linux | The graph adapter moves to agent_fleet/utils |
| 11 | #910 | `b1bff425` | sdk-linux | engine-o asks Neo4j whether it is up through the SDK |
| 12 | #914 | `709828b8` | build-linux | The contributors guide refuses a prose cite outside backticks |
| 13 | #917 | `8e0a0c28` | build-linux | The PDP-503 seal loads the executor by path, not as main |
| 14 | #889 | `657d31f9` | build-linux | ADR-0065 C: a lifecycle status carries exactly one as-of; seal both records to the Part |
| 15 | #901 | `2d43a431` | build-linux | Correct three stale ADR headers: 0057, 0062 and 0004 |
| 16 | #895 | `39bbbde7` | saf | ADR-0035: section 6 is contingent on ADR-0034; sections 5 and 7 stand |
| 17 | #913 | `22b148e8` | sdk-linux | The enumerate provider lookup reads through the SDK |
| 18 | #902 | `27e17871` | build-linux | Amend ADR-0003, 0005 and 0015 to what master does (draft for ruling) |
| 19 | #915 | `a60d288e` | sdk-linux | Neo4jGraph answers class_edges ahead of the SDK pin |
| 20 | #891 | `42ec00b9` | saf | ADR-0027: the Rollout describes approvals through the decision ledger |
| 21 | #896 | `e0884f62` | saf | ADR-0036: composition moved to load time; the ADR follows on the site |
| 22 | #897 | `12efa9ec` | saf | ADR-0054 slice 1: derive the store population and read one declaration file |
| 23 | #930 | `b45d7875` | sdk | Pin iagent-mesh v0.9.35 across the fleet (`meshSdkVersion: "v0.9.35"`) |
| 24 | #924 | `a952c8aa` | build-linux | An ADR's code cite resolves, and names a definition, not a line |
| 25 | #925 | `e0149cc0` | build-linux | A graph reader for the fixed walks, wired to nothing (page B step 3) |
| 26 | #926 | `01dd2594` | build-linux | Tests that run the finance engine over its seed take the program from the seed |
| 27 | #927 | `2e354797` | build-linux | The workflow interview's core can author a two-person decision (ADR-0029 slice 2, not reachable yet) |
| 28 | #931 | `998f6af6` | build-linux | An observer's view and its audit record are two objects (ADR-0029 slice 3) |
| 29 | #928 | `e42ec2b2` | build-linux | BEHAVIOUR CHANGE: a re-run is held when the method behind the stored answer changed |
| 30 | #934 | `6ac0bf2d` | build-linux | A step whose exclusion cannot be filled in fails (BEHAVIOUR CHANGE) |
| 31 | #936 | `c12721c5` | build-linux | An exclusion written without its braces fails the step (BEHAVIOUR CHANGE) |
| 32 | #921 | `7bd4cd56` | fin | BEHAVIOUR CHANGE: a CDRL names the version of the module that computed a built-in |
| 33 | #935 | `aa4cd1ae` | sdk | Registrar /health asks the graph through MeshGraph.store_answers |
| 34 | #916 | `8a9c3b5d` | Lane 74 | Precedence, page B step 4: a pure function over readable pieces |
| 35 | #939 | `15b5ffbc` | build-linux | Every cost answer names its method and that method's version |
| 36 | #945 | `fd165606` | build-linux | The malformed-cursor test no longer races the ingest watchdog |
| 37 | #947 | `70b31889` | build-linux | A derived episode serves the id CM gives the same fault (ADR-0067 ruling 2, era 1) |
| 38 | #948 | `1f4b95cf` | build-linux | ADR-0006 cites its code by name, not by line number |
| 39 | #949 | `575a25c8` | build-linux | ADR-0029 cites its code by name, not by line number |
| 40 | #906 | `a27d3d75` | saf | BEHAVIOUR CHANGE: grant sync refuses a run with no approved-grant ledger unless declared absent |
| 41 | #950 | `2c4a1f5e` | build-linux | ADR-0054 cites its code by name, not by line number |
| 42 | #952 | `ba2d3aaa` | build-linux | ADR-0039 cites its code by name, not by line number |
| 43 | #953 | `3be43c8c` | build-linux | ADR-0060 cites its code by name, not by line number |
| 44 | #955 | `1e6cd167` | build-linux | ADR-0016 cites its code by name, not by line number |
| 45 | #956 | `aeb539ed` | sdk-linux | Registrar: a presentation registers again (no endpoint_url in its row, instead of a None the SDK writer refuses) |
| 46 | #911 | `0aca7674` | sdk-linux | Neo4jRouteReads: the SDK's route reads over Neo4j |
| 47 | #912 | `d238a1fc` | sdk-linux | The ask's two owner checks go through the SDK's MeshArtifacts |
| 48 | #909 | `d0f37645` | sdk-linux | The export read goes through the SDK's MeshArtifacts, owner only |
| 49 | #919 | `14930c2c` | sdk-linux | Engine O reads its own schema as itself: three reads through MeshGraph |
| 50 | #922 | `cd3f1892` | sdk-linux | An ancestor the caller may not see leaves every class chain (behaviour change) |
| 51 | #957 | `8db8fe31` | sdk-linux | Class map: run the SDK's own class_edges check on Neo4jGraph |
| 52 | #943 | `cfa004d8` | sdk-linux | A verb on a class the caller may not see leaves /resolve's input pool before ranking (behaviour change) |
| 53 | #942 | `682aeefb` | Lane 1 | Prime: count triples at the service the dataset serves queries at (the 405) |
| 54 | #958 | `e38e53eb` | fin | ADR-0052 row 5 reads met in part (docs only) |
| 55 | #954 | `0172aae4` | build-linux | ADR-0067 says what is built, as of today |
| 56 | #951 | `78dc9367` | build-linux | ADR-0055 cites its code by name, not by line number |

**Cortex:** unchanged from 0.4.105: cortex-ui master at `e8d9aed1` (#85), index `3e8533e0`.

**Before the roll:** roll-linux shows Chris the rendered diff against the live release (chart 0.4.104) and rolls only on his yes. Just before the roll, the sandbox holder checks for Restate invocations suspended on or past an `excludes` step from a definition the repo does not ship (#934, #936); that read needs Chris's word. 0.4.106 adds no chart template change and no Topaz manifest change, and #930's capability row needs no Topaz load. A grant sync run from a tree that contains #906 needs the approved-grant ledger, or a declared `GRANT_SYNC_LEDGER=absent`; without either it exits 5 and applies nothing.

**After the roll:** the six-leg check; engine-f ready; no refused `mesh:rendersAs` writes in the registrar's log; the nine presentations whose `rendersAs` edge 0.4.104's failed registrations left out register again. The after-roll work left over from 0.4.104 runs on this release: perf's six asks, fin's #796 list, the #932 and #929 runs, and saf's figures query. Then word to perf, cortex, fin, saf and OpenDDIL lane 02.

**Upgrade notes:** every pod restarts on the chart bump. `domainBroker.meshSdkVersion` and seventeen pyprojects move to iagent-mesh v0.9.35 (#930). #889 changes the product-structure ontology. The first prime after the roll still reloads every domain, because no domain's record has a count yet (#942); the skip takes effect from the second prime. With the skip working, a domain whose files and loader are unchanged is no longer reloaded, so a roll no longer refills a lost or stale Weaviate `OntologyClass` collection. Cost answers stored before #939 name no method version, so they re-run unchecked; after a version bump, a stored answer computed by the older version is held (#928). Engine O answers a caller who may not see a class differently: the class leaves class chains (#922) and `/resolve`'s input pool (#943).

**Not in 0.4.106:** #946 (a seal that Keycloak declares no hostname v1 option), which waits on Chris.

- **A presentation registers again** (sdk-linux, #956). A presentation has no endpoint, so the registrar held `None` for its `endpoint_url` and put it in the Weaviate `Predicate` row. The SDK's vectors writer, in use there since #852, refuses `None`, so every presentation registration answered 503 and engine-f never became ready. `upsert_weaviate_predicate_row` now adds `endpoint_url` only when there is one, which is what the old insert stored and what the Neo4j edge already does. Engine rows are unchanged.

- **Grant sync refuses a run with no approved-grant ledger** (saf, #906). BEHAVIOUR CHANGE. A run without the ledger wrote revoked committed grants back and pruned approvals not yet committed. `policy/sync/grant_sync.py` now exits 5, applying and pruning nothing, when the ledger connection is unset, unless `GRANT_SYNC_LEDGER=absent` declares the committed-policy-only run; the run then says so.

- **Engine O keeps what a caller may not see out of its class reads** (sdk-linux, #922 and #943). BEHAVIOUR CHANGES. An ancestor the caller may not see leaves every class chain: the `/classify_predicate` prompt, the `class_chain` that `/resolve_instance` and `/fill_slots` read, and the most-specific-class step (#922). A verb whose input class the caller may not see leaves `/resolve`'s input pool before ranking, so it is not named, counted or scored, and the next verb above the floor may ground the question instead (#943). When the authorizer cannot answer, more requests to these routes get a 503: a chain read gets a 503, not a shorter chain (#922), and `/resolve` gets a 503 even when no verb reaches the floor (#943).

- **Engine O's reads go through the SDK** (sdk-linux, #908, #910, #911, #912, #909, #913, #915, #919, #957). The graph adapter moves to `agent_fleet/utils`; Neo4j health, the enumerate provider lookup, the route reads, the ask's two owner checks, the export read (owner only) and engine O's own schema reads go through the SDK's interfaces. `Neo4jGraph.class_edges` answers ahead of the pin and now runs the SDK's own contract check (#957).

- **A re-run is held when the method behind the stored answer changed** (build-linux, #928). BEHAVIOUR CHANGE. After a hold the person has to ask the question again: the held re-run is stored as a re-run of the original, so the original can no longer be re-run. With **every cost answer names its method and that method's version** (build-linux, #939) and **a built-in names the module that computed it** (fin, #885).

- **A CDRL names the version of the module that computed a built-in** (fin, #921). BEHAVIOUR CHANGE to what an export contains: CDRL file content and `cells_sha256` change. A built-in's method carries its module's version and, under a new `module` key, the module's name; the Methods sheet gains a sixth column, `module`, at the end. A built-in that sends no `method_module` stays at `builtin`.

- **A step whose exclusion cannot be filled in fails** (build-linux, #934), and **an exclusion written without its braces fails the step** (build-linux, #936). BEHAVIOUR CHANGES: the step fails where it used to go on. A definition that names a person outright also fails if the id starts with one of the run's own words and a dot (`trigger.`, `outputs.`, `case.`, `definition.`, `input.`).

- **A derived episode serves the id CM gives the same fault** (build-linux, #947). BEHAVIOUR CHANGE to a served value. A case opened by an event that carries no episode id now serves a uuid5 over the trigger's `episode` facts in order, instead of an `ep-` key. Origin confirmations move to the new form too. **New refusals:** an event that would open a case, carries no id, and has a value the id cannot be derived from is refused (422 `payload_refused_by_trigger` at the door, 400 from the runner), and no case opens. A repeat that attaches to an open case is not refused.

- **The prime counts triples at the service the dataset serves queries at** (Lane 1, #942). `setup/prime_databases.py` posted its count to `/{ds}/query`, which the deployed dataset refuses (405), so every count read None, no domain was attestable and every prime reloaded all ten domains. It now posts to `/{ds}/sparql`, the service the chart's `JENA_SPARQL_ENDPOINT` names.

- **The fleet pins `iagent-mesh` v0.9.35** (sdk, #930). Seventeen pyprojects, their locks and `domainBroker.meshSdkVersion` move from v0.9.34. The capability map gains one row under `protocols:`.

- **The registrar's /health asks the graph through the SDK** (sdk, #935), and **one plain line when a registration re-embedded rows after a served-model swap** (sdk, #893).

- **ADR-0065 C: a lifecycle status carries exactly one as-of** (build-linux, #889). Changes `setup/ontologies/product_structure_extension.ttl`, which reaches the cluster with the next ontology refresh.

**Known issues:**
- **A question with several parts is routed to one action**, as in 0.4.105.

## 0.4.105 — 2026-12-23

**0.4.105 is 0.4.104 (`acceab4e`) plus the 12 merges below, `acceab4e..8a083a20`, in the order they landed.** Each merged at a head that carried gov's approval, except #877, which changes only this file and merged on gov's read. The architect set the order, via Chris.

| order | PR | merge | lane | what |
| --- | --- | --- | --- | --- |
| 1 | #877 | `eb91db70` | Lane 1 | This file only: 0.4.105 opens as not yet cut |
| 2 | #878 | `0793f4d2` | Lane 1 | Publish RouteDecision as a named component in the BFF OpenAPI document |
| 3 | #836 | `1fcd65d2` | fin | period_count counts the periods read, not the calendar |
| 4 | #873 | `377fa413` | Lane 1 | The ontology declares `mesh:PlaybookArtifact` |
| 5 | #872 | `203f4b49` | sdk | One record of what the embedding endpoint served |
| 6 | #874 | `3b3cb780` | sdk | Registration refusal test: the fake transport has a result type |
| 7 | #881 | `a26e8956` | Lane 1 | The ontology declares the document, STEP AP242 and DXF kinds' output classes |
| 8 | #880 | `46db629d` | fin | An empty window is refused over the seed, as over the asset |
| 9 | #882 | `06f6ba72` | Lane 1 | cortex-ui re-pinned to master at e8d9aed1 (#85) |
| 10 | #879 | `ed278f4a` | sdk | The registrar makes one embedding request at start |
| 11 | #884 | `365c5e8a` | sdk | The fleet pins iagent-mesh v0.9.34 |
| 12 | #888 | `8a083a20` | Lane 74 | The six fixed walks of the explain-and-graph action, as a pure module |

**Cortex:** cortex-ui master at `e8d9aed1` (#85), index `3e8533e0` (0.4.104 had master `0b348076`, index `48ba7cd8`).

**Before the roll:** Lane 1 shows Chris the rendered diff against the live release and rolls only on his yes. 0.4.105 adds no Topaz manifest change and no seed step. 0.4.104's Topaz hand steps (#868: the manifest that declares `page_reader`, then grant_sync from a tree that contains #868) were not finished when this was cut. They are owed before whichever of 0.4.104 and 0.4.105 rolls first, in the same order. Lane 1 tells OpenDDIL lane 02 when the roll starts and ends.

**After the roll:** the six-leg check, and word to perf, cortex, fin and saf that the release is live.

**Upgrade notes:** every pod restarts on the chart bump. The frontend pod rolls to the `3e8533e0` digest (#882). `domainBroker.meshSdkVersion` moves to v0.9.34 with the fleet (#884). Each registrar start now sends one short embedding request, and the first registration after the endpoint's served model changes re-embeds the rows that record a different one (#879). The classes #873 and #881 declare reach the cluster only with the next ontology refresh, which waits for its own authorization.

**Not in 0.4.105:** the S1000D rename (#883), which waits for a doc-tools release that carries the rename on both of its rows and pairs with a later cut. Also out: fin's #885, the SDK's #887, #893 and #899, the lane-rows PR #894, and #847 and #848, which wait for perf's measurements.

- **The ontology declares `mesh:PlaybookArtifact`** (Lane 1, #873; the architect via Chris, U6 2026-12-18, ordered 2026-12-20). `setup/ontologies/mesh_system.ttl` declares the class doc-tools' `playbook` row names as its output, as a subclass of `prov:Entity`, outside the ContentKind tree, because a playbook arrives by clone, not at the ingestion door. Ontology only, and no chart values change. The class reaches the cluster with the next ontology refresh, which waits for its own authorization. It does not lift the playbook kind's hold, and it does not add the kind's overlay row.

- **One record of what the embedding endpoint served** (sdk, #872; ordered by the architect via Chris; the SDK lane's two review nits on #863). `agent_fleet/utils/embed.py` keeps the served model, the served dimension and the model that was requested in one record written in one assignment, where it kept two globals. `last_served_identity()` answers nothing once the requested model differs from the one the record was made under, until the next reply. No chart values change, and no stored row changes.

- **Registration refusal test: the fake transport has a result type** (sdk, #874; ordered by the architect via Chris; gov's non-blocking nit on #853). The fake registration transport in `tests/test_presentation_gateway_dispatch.py` had no result type, so a call that wrongly fell through to the no-registrar ending died on a missing name in the fake and the test's assertions never ran. The fake now carries one, so the assertions catch that call. Test only; no engine code and no chart values change.

- **The ontology declares the document, STEP AP242 and DXF kinds' output classes** (Lane 1, #881; the architect via Chris, ordered 2026-12-22). `setup/ontologies/mesh_system.ttl` declares `mesh:GeneralDocumentArtifact` under `mesh:PDFArtifact`, beside its two siblings, and `mesh:StepAp242Artifact` and `mesh:DxfArtifact` under `mesh:CADArtifact`: the three classes doc-tools' `document`, `step-ap242` and `dxf` rows name as outputs. The CAD placement follows the file format and was not measured: no sensor reads CAD drops today, so neither kind has a running path. Ontology only, and no chart values change. The classes reach the cluster with the next ontology refresh, which waits for its own authorization.

- **cortex-ui re-pinned to master at `e8d9aed1`** (Lane 1, #882; the architect via Chris, ordered 2026-12-22, ninth of twelve in 0.4.105). `global.imageDigests` pins `ghcr.io/edgy-solutions/cortex-ui/frontend` to `sha256:3e8533e0…` (was `48ba7cd8…` at `0b348076`), and the tag row records the full sha. It brings cortex-ui #84 (a task's state is the wire's `HumanTask.status`) and #85 (a settled task stores the verb that settled it). The range changes no Dockerfile, entrypoint, package or workflow file, and no `import.meta.env` read. The cortexUi pod restarts on the roll that carries it.

- **The registrar makes one embedding request at start** (sdk, #879; the architect via Chris, 2026-12-21 and 2026-12-22; the SDK lane's third review nit on #863). A registration that reuses every stored vector never embeds, so the process never learned which model the endpoint serves and reused on the key alone. The registrar now sends one short embedding request when it starts, off the event loop, with a five-second timeout on each phase of the request (httpx applies it per phase, so the whole wait can be longer; #893 corrected the code comment), and never stops the start if the endpoint does not answer; a failure is logged by its class name only. **What changes for an operator:** each registrar start costs one embedding request, and after the endpoint's served model changes, the next registration re-embeds every row that records a different served model. Rows that record none are untouched; the one-time re-embed for those is not built and waits for its own word. No chart values change.

- **The fleet pins `iagent-mesh` v0.9.34** (sdk, #884; the architect via Chris, 2026-12-22, third in the 0.4.105 order). Seventeen pyprojects, their locks and `domainBroker.meshSdkVersion` move from v0.9.33; every lock resolves to the commit the tag names. The graph adapter defines the three reads 0.9.34 adds (`ancestors_batch`, `not_offered`, `labels_for`), person-only, and no route calls them yet. The capability map lists the three interfaces 0.9.34 adds. No engine returns anything different.

**Known issues:**
- **A question with several parts is routed to one action**, as in 0.4.104.

## 0.4.104 — 2026-12-21

**0.4.104 is 0.4.103 (`8ea4abf8`) plus the 25 merges below, `8ea4abf8..b87f9ba7`, in the order they landed.** Each merged at a head that carried gov's approval, except #845, which changes only this file and merged on gov's read. The architect set the order, via Chris. #822 and #827, skipped at their turn in 0.4.103, are in this release.

| order | PR | merge | lane | what |
| --- | --- | --- | --- | --- |
| 1 | #845 | `0d0ea722` | Lane 1 | This file only: 0.4.104 opens as not yet cut |
| 2 | #851 | `2ccbff78` | saf | The graph-node route is gated on the read grants of the node's sources |
| 3 | #854 | `8050583d` | saf | The parts-by-state and data-module figure reads are gated on their sources |
| 4 | #822 | `3819f417` | sdk | The store census counts calls, and has SPARQL and catalogue rows |
| 5 | #827 | `8889f9a7` | Lane 74 | The finance calibration rows join the multi-part set, marked from the code |
| 6 | #850 | `116a3a1f` | sdk | The fleet pins iagent-mesh SDK v0.9.33 |
| 7 | #855 | `6d34f1e2` | sdk | The direct-store census is a ratchet that CI runs on every PR that can move it |
| 8 | #860 | `b7c7ffab` | Lane 1 | `has_figures` is gated on the caller's sources (row 2) |
| 9 | #861 | `53dc1348` | Lane 1 | `/decision_subgraph` is gated per ontology class (row 7) |
| 10 | #852 | `adbdb35c` | sdk | The registrar writes its Predicate row through the SDK's vectors writer |
| 11 | #853 | `56693fbb` | sdk | Engines register through the registrar only; the two direct DataHub emits are deleted |
| 12 | #864 | `acb04e56` | saf | Engine O's SELECT reads pass the per-piece source gate |
| 13 | #849 | `25ef04d7` | fin | The contributors' guide cites a definition by name, never a line number |
| 14 | #862 | `61a78c9c` | Lane 1 | The release job compares each own cross-repo pin with its tag |
| 15 | #866 | `28f42c41` | Lane 1 | The sandbox pins cortex-ui master 0b348076 |
| 16 | #863 | `dc0b8334` | sdk | The vectors writer stores what was served beside the embed key |
| 17 | #867 | `42a85283` | saf | Overlay-mode seeds derive the docs-page readers from the overlay's own users and capability grants |
| 18 | #846 | `26aa5c06` | saf | ADR-0025: access in a merged store; open question 5 is closed |
| 19 | #869 | `10c4fa49` | saf | Read-side page A: a piece is read through its sources |
| 20 | #871 | `2ce18ed7` | saf | Page A: a declared label is a pre-filter, and section 1 says whose source order it gives |
| 21 | #868 | `36b74ee4` | saf | Docs-page read grants get their own relation; the seed refuses a tree without the readers file |
| 22 | #865 | `a6ddc49f` | Lane 1 | Row 7's decision-subgraph class gate is always on |
| 23 | #870 | `f8163b97` | Lane 1 | Page B: the manuals-and-playbooks read side, with its rulings |
| 24 | #875 | `e372210e` | saf | Page A: the BFF's source order differs from the engines' |
| 25 | #830 | `b87f9ba7` | Lane 74 | explain's universal row stops saying it operates on DocPage |

**Cortex:** cortex-ui master at `0b348076` (#83), index `48ba7cd8` (0.4.103 had `cortex-ui-0.4.12`, index `eecfe00c`).

**Before the roll:** Lane 1 shows Chris the rendered diff against the live release and rolls only on his yes. The Topaz steps are Chris's, by hand, in this order: load the manifest that declares `page_reader` (#868), then run grant_sync from a tree that contains #868, then roll. The seed must not write `page_reader` before the manifest declares it. saf's two conditions on #864, the sync fix (#868) and the overlay chart change (#867), are both in this release. Lane 1 tells OpenDDIL lane 02 when the roll starts and ends.

**After the roll:** the six-leg check, and word to perf and cortex that the release is live.

**Upgrade notes:** every pod restarts on the chart bump. The frontend pod rolls to the `48ba7cd8` digest (#866). In configMap and git policy modes the Topaz seed CronJob gains the step that derives the docs-page readers (#867), and the Topaz manifest gains `page_reader` (#868). #851, #854, #860, #861, #864 and #865 gate reads on the caller's grants, so a caller without a grant sees less than before.

**Not in 0.4.104:** the `mesh:PlaybookArtifact` class (#873), the SDK follow-ups #872 and #874, and #847 and #848, which wait for perf's measurements.

- **The fleet pins iagent-mesh SDK v0.9.33** (sdk, #850; the architect via Chris, 2026-12-17). The root and all 16 engine `pyproject.toml` files move from v0.9.32 to v0.9.33, and each lock is regenerated with `uv lock --upgrade-package iagent-mesh`. `domainBroker.meshSdkVersion` moves with the fleet, v0.9.32 -> v0.9.33, and so does the generated capability file's header. 0.9.33 adds to the vectors writer: a write that carries a payload, a presence read, a key rule for rows whose id is already a UUID, and reuse of a stored vector when the embedded text is unchanged. This PR changes no engine code and no adapter; the registrar conversion that uses the new calls is its own PR. Until it lands, the direct-store census lists `write_with_payload` beside `has` as a method the fleet's vectors writer owes the interface; the conversion defines both and must clear the list.
- **The release job compares each own cross-repo pin with its tag** (Lane 1, #862; the architect via Chris, 2026-12-19). `global.imageDigestTags` records the tag each `ghcr.io/edgy-solutions/` row of `imageDigests` was read at, and `scripts/check_own_pins_against_tags.py` resolves each tag anonymously and read-only, before the login step, and fails the release on a mismatch. Own images only; third-party pins are out of scope. No template reads the key.
- **The sandbox pins cortex-ui master 0b348076** (Lane 1, #866; the architect via Chris, 2026-12-20). `global.imageDigests` moves the cortex-ui frontend from 0.4.12 (eecfe00c) to master at `0b348076` (#83), index digest 48ba7cd8, and its `imageDigestTags` row records the full sha, because no release tag is cut at that commit. The image words the figures and node-inspector statuses (a 503 reads "authorization unavailable"), moves hand-written types to the generated ones, and drops three unused AWS SDK packages. Its Dockerfile, entrypoint and `import.meta.env` reads are unchanged since 0.4.12; it switches no flag on by itself.
- **Overlay-mode seeds derive the docs-page readers from the overlay's own users and capability grants** (saf, #867; the architect via Chris, 2026-12-19). In configMap and git policy modes the seed CronJob runs `scripts/generate_docpage_readers.py --policy-dir /work/policy` after composing the policy dir. So `docpage_readers.yaml` comes from the overlay's users.yaml and capability_grants.yaml and the image's docs corpus, never from the image's copy, which names the image's users. An overlay that ships its own `docpage_readers.yaml` is fatal. Image mode is unchanged.
- **Docs-page read grants get their own relation; the seed refuses a tree without the readers file** (saf, #868; the architect via Chris, 2026-12-19). The Topaz manifest's `document` type gains `page_reader`, and `can_read` becomes `reader | owner | page_reader`. grant_sync's CLI writes the docs-page read grants from `docpage_readers.yaml` to `page_reader` and prunes them only against a present, well-formed file. The `reader` prune never lists `page_reader`, so a run from any tree leaves them alone. An absent readers file exits 6 and one naming no page exits 2, both before any write. Roll note: the manifest must declare `page_reader` before the seed writes it.

**Known issues:**
- **A question with several parts is routed to one action**, as in 0.4.103.

## 0.4.103 — 2026-12-17

**0.4.103 is 0.4.102 (`8687b96f`) plus the 28 merges below, `8687b96f..5506cba9`, in the order they landed.** Each merged at a head that carried gov's approval, except #808: it changes only this file and merged on gov's read. The architect set the order, via Chris. #822 and #827 were skipped at their turn and are not in 0.4.103: #822 went red once master was merged in, and #827 had changes requested. #821 waits for its routing test.

| order | PR | merge | lane | what |
| --- | --- | --- | --- | --- |
| 1 | #808 | `ca8d644c` | Lane 1 | This file only: 0.4.103 opens as not yet cut |
| 2 | #825 | `5c58f5f5` | Lane 1 | Known reds carry an expiry; the three network-policy reds are known through 2026-12-22 |
| 3 | #802 | `4efb3e2b` | sdk | The graph-host registration test's fixture no longer depends on import order |
| 4 | #812 | `5f6834e8` | sdk | The fleet pins iagent-mesh SDK v0.9.31, and the two read adapters gain the methods it adds |
| 5 | #799 | `34b74442` | fin | A finance figure "to date" counts from the first period, not from the window |
| 6 | #800 | `474cb51e` | fin | Finance: "this period", "last N periods", and a range that starts before the data says so |
| 7 | #813 | `20af6ef6` | fin | An answer names only the periods it read |
| 8 | #842 | `90673120` | Lane 1 | CI only: the suite advisory gets 75 minutes, not 45 |
| 9 | #820 | `e7caf58c` | fin | A month with no data inside the reported span is named and left out of the periods used |
| 10 | #828 | `ae06bf23` | fin | The seed refuses like the asset: a window with nothing read, and a missing measure |
| 11 | #796 | `2efc82eb` | fin | A measure can be left off the model's list, and the four probes are |
| 12 | #794 | `b5f475fb` | sdk | Engine O retires `/get_physical_assets`, `/find_tool` and `/find_path` |
| 13 | #793 | `55bf2584` | 74 | Docs only: ADR-0011, path-finding returns as an SDK method bound to a person |
| 14 | #797 | `9c2f5c9a` | 74 | Ten more multi-part questions for the evaluation set |
| 15 | #798 | `29064446` | 74 | Sum, rank and top-N reducers, each behind a setting that is off |
| 16 | #804 | `4fb8e7c6` | Lane 1 | Dataset grants by group: a revoke never reports success while access remains |
| 17 | #805 | `1bc79b29` | 74 | The cost price trend refuses a category instead of ignoring it |
| 18 | #806 | `54f03af7` | 74 | Twenty maintenance and manufacturing questions, expected results first |
| 19 | #809 | `d2fb7452` | Lane 1 | A draft-shaped reply reads as prose, not as a JSON block |
| 20 | #819 | `033cc1c0` | fin | `finPerformanceIndices` is offered on a control account, under its own registration name |
| 21 | #810 | `c1e8a169` | Lane 1 | Engine registration has a deadline: readiness waits for it, and a pod that cannot register fails loudly |
| 22 | #818 | `d6f91f1f` | 74 | F2 and F5 expect the child class, as the baseline does |
| 23 | #829 | `0737f961` | 74 | Co-offered actions share no phrasing: a static rule that fails the build |
| 24 | #834 | `e253103b` | sdk | The fleet pins iagent-mesh SDK v0.9.32, and the vector adapter reads a gateway's 502, 503 or 504 as unreachable |
| 25 | #826 | `7516d106` | saf | Failures with no recorded mode are listed apart instead of ranked |
| 26 | #823 | `76e74539` | saf | The network-policy exceptions that expired on 2026-12-14 are renewed to 2027-03-14 or retired (cortex-ui's keycloak entry), and each is checked against the render; the gate stays off in the sandbox |
| 27 | #843 | `855aa84a` | Lane 1 | The cortex pin moves to cortex-ui 0.4.12, and the sandbox turns answer controls and re-runs back on together |
| 28 | #814 | `5506cba9` | saf | The policy check refuses a service identity that holds a group |

**Cortex:** `cortex-ui-0.4.12` at `f28add2e`, index `eecfe00c` (0.4.102 had `cortex-ui-0.4.11`, index `c5ce635e`).

**Before the roll:** Lane 1 shows Chris the rendered diff against the live release and rolls only on his yes. Lane 1 tells OpenDDIL lane 02 when the roll starts and ends.

**After the roll:** the six-leg check, and word to perf and cortex that the release is live.

**Upgrade notes:** every pod restarts on the chart bump. #810 also changes the engine pod spec: the readiness path, the startup probe and the registration deadline. The frontend pod rolls to the 0.4.12 digest, and cortex-bff restarts with re-runs enabled (#843).

- **The fleet pins iagent-mesh SDK v0.9.31** (sdk, #812; the architect via Chris, 2026-12-13). The root and all 16 engine `pyproject.toml` files move from v0.9.29 to v0.9.31, and each lock is regenerated with `uv lock --upgrade-package iagent-mesh`. `domainBroker.meshSdkVersion` moves with the fleet, v0.9.29 -> v0.9.31, and so does the generated capability file's header. 0.9.30 is skipped: its text promised outcomes its result type refuses. The fleet's graph and vector adapters gain the store operations 0.9.30 added (`store_answers`, `close`, and `fields` on vectors), built to the 0.9.31 outcomes. No engine calls them yet.
- **Engine registration has a deadline** (Lane 1, #810). An engine that registers with the mesh now reports ready on `/readyz`, which answers 503 until every registration has succeeded, so an unregistered pod stays out of its Service instead of sitting Ready and unroutable. Past `agentFleet.registrationDeadlineSeconds` (default 900; an engine entry may set its own), an engine still unregistered logs the reason, writes it as its termination message and exits, so the pod ends in CrashLoopBackOff with the reason in its events. The deadline must stay shorter than the upgrade timeout. Every engine gains a TCP startup probe with 600 seconds of room. Entries that register nothing (engine-b, engine-c and central-gateway) keep `/health` through `readinessPath`.
- **The fleet pins iagent-mesh SDK v0.9.32** (sdk, #834; the architect via Chris, 2026-12-16). The root and all 16 engine `pyproject.toml` files move from v0.9.31 to v0.9.32, and each lock is regenerated with `uv lock --upgrade-package iagent-mesh`. `domainBroker.meshSdkVersion` moves with the fleet, v0.9.31 -> v0.9.32, and so does the generated capability file's header. 0.9.32 changes one row of the contract: a gateway in front of the store that answers 502, 503 or 504 is `unreachable`, not `failed`, in `collection_present` and `fields`. The fleet's vector adapter follows it. No engine calls either method yet.
- **The expired network-policy exceptions are renewed or retired** (saf, #823). The direct-caller exceptions and the presentation engine's exception in `values-sandbox.yaml` move their backstop from 2026-12-14 to 2027-03-14, cortex-ui's keycloak entry is retired, and each remaining exception is checked against the render. The three network-policy reds that 0.4.102 listed as known now pass, and their known-red entries are removed. The gate stays off in the sandbox, so nothing changes at runtime.
- **The cortex pin moves to cortex-ui 0.4.12** (Lane 1, #843). The frontend digest moves `c5ce635e` → `eecfe00c` (`cortex-ui-0.4.12` at `f28add2e`, two commits after 0.4.11's `233b4e06`). 0.4.12 connects a card's settings controls: a changed setting sends one re-run request and draws the new answer. With it, the sandbox reverses #817: `answerControls` goes back into `cortexUi.env.VITE_FEATURES`, and `cortexBff.rerun.enabled` goes back to `true`, in the same change, because re-runs are never on without the controls. The seal `tests/test_the_sandbox_rerun_rides_with_answer_controls.py` asserts the on state again. The re-run request and the stream's end data are unchanged since 0.4.101. Upgrade note: the frontend pod rolls to the new digest, and cortex-bff restarts with re-runs enabled.

**Known issues:**
- **A question with several parts is routed to one action**, as in 0.4.102. #797 and #806 add evaluation questions, and #798's reducers are behind a setting that is off.

## 0.4.102 — 2026-12-15

**0.4.102 is 0.4.101 (`24ed5d2c`) plus two changes: the revert of #807's two lines of wording (#815), and answer controls switched off in the sandbox with re-runs off with them (#817).** By Chris's decision with the architect of 2026-12-14, it is a small release cut from master, and nothing else is in it. #811, which was already on master, records a ruling in `docs/` and changes nothing that runs.

| order | PR | merge | lane | what |
| --- | --- | --- | --- | --- |
| 1 | #811 | `10481124` | gov | Docs only: the ruling that a revoke never reports success while access remains |
| 2 | #815 | `80265a59` | Lane 1 | Revert #807: the explain action's line and the knowledge-graph query's description go back to their 0.4.100 text |
| 3 | #817 | `79fa2b0d` | Lane 1 | Answer controls off in the sandbox, and re-runs off with them |

**Cortex:** `cortex-ui-0.4.11` at `233b4e06`, index `c5ce635e`, as in 0.4.100 and 0.4.101.

**Before the roll:** Lane 1 shows Chris the rendered diff against the live release and rolls only on his yes, which covers the prime. Lane 1 tells OpenDDIL lane 02 when the roll starts and ends.

**After the roll:** the six-leg check; the six asks, once each, reported whatever they say; and word to perf and cortex that the release is live.

- **#807's wording is taken out again** (Lane 1, #815). 0.4.101's entry describes two lines: the explain action takes "a subject of any class as its topic", and the knowledge-graph query says what it answers. Both go back to their 0.4.100 text, and the test that sealed the new text is removed. 0.4.101 was never rolled, so the live prompts do not change. A corrected explain line was tested in three stages on 2026-12-15 and failed the third: of 408 calls, 5 questions moved down. It is not in this release.
- **Answer controls are off in the sandbox, and re-runs with them** (Lane 1, #817). Cortex found that the controls are not connected: a changed setting snaps back and sends nothing. `answerControls` leaves the frontend's feature list, and `cortexBff.rerun.enabled` goes to `false`, because re-runs are never on without the controls. Both come back together with cortex-ui 0.4.12, in a later release. The seal now checks that the sandbox renders both off, and that re-runs are never on without the controls.

**Known issues:**
- **Three network-policy expiry tests are red on master.** The direct-caller exceptions and the presentation engine's exception in `values-sandbox.yaml` carry a backstop of 2026-12-14. The gate is off in the sandbox, so nothing changes at runtime. By Chris's decision, they are recorded as known reds that expire on 2026-12-22, and saf and gov propose, in #823 for 0.4.103, renewing or retiring each exception.
- **A question with several parts is routed to one action**, as in 0.4.100.
- **A finance figure "to date" counts only the window that was asked for**, as in 0.4.101. #799 repairs it in 0.4.103.
- **Re-runs and answer controls are unavailable** until cortex-ui 0.4.12.

## 0.4.101 — 2026-12-14

**0.4.101 is 0.4.100 (`39f34c04`) plus the 16 merges below, `39f34c04..5f243a12`, in the order they landed.** Each merged at a head that carried gov's approval; #790 changes only this file and needed none. The architect accepted the list as it stands on 2026-12-14, and ruled the same day that #807's two-line wording goes into this cut. The cortex pin does not move. 0.4.100 is the live release.

| order | PR | merge | lane | what |
| --- | --- | --- | --- | --- |
| 1 | #784 | `c0294673` | Lane 1 | Engine O reads a garbled confidence in a list reply, item by item; no call returns a list yet |
| 2 | #783 | `4e4efb23` | 74 | Picks, canvas panels and re-runs state what they did not answer |
| 3 | #785 | `38c64916` | 74 | Five multi-part finance questions with their expected actions (test data only) |
| 4 | #769 | `f0bc0f3f` | fin | A relative period is picked from a fixed list, and every built-in states the periods it used |
| 5 | #787 | `4cb1a35f` | Lane 1 | An action can be registered and not offered to the model; no action sets it yet |
| 6 | #789 | `52069167` | Lane 1 | A hidden action cannot pick the subject, and is not named through a follow-on |
| 7 | #773 | `61930a6e` | fin | A finance question's relative period is picked from that list by the model; planning keeps its anchor |
| 8 | #767 | `cdbe7a0e` | fin | Finance cards declare where a figure came from; the two EAC-named summary fields and the stray verdict are gone |
| 9 | #790 | `f005ec00` | Lane 1 | CHANGELOG: open 0.4.101 as not yet cut |
| 10 | #741 | `218a65bf` | fin | Engine F checks an overlay's code at start, only where a setting names one; a first measure kit |
| 11 | #514 | `69a3cbcc` | 74 | On the older resolution path, a lineage question walks from the asset that was resolved |
| 12 | #788 | `83c986d9` | 74 | The multi-part question tests check slot values, not only their names |
| 13 | #791 | `d73c21bc` | saf | Report-only check: each member of a task audience holds the cell the case's label names |
| 14 | #795 | `86f1b132` | Lane 1 | The settings that existed only on the cluster are in the chart; the gateway waits for a stop longer than Dagster does |
| 15 | #792 | `12199627` | Lane 1 | The shared test lock runs on Windows and Linux |
| 16 | #807 | `5f243a12` | perf | Two lines of wording: what explain takes as its topic, and what the knowledge-graph query answers |

**Cortex:** `cortex-ui-0.4.11` at `233b4e06`, index `c5ce635e`, as in 0.4.100.

**Not in 0.4.101:** finance figures "to date" counted from the first period (#799); the four finance probes left off the model's list (#796); the retired engine O routes (#794); the sum, rank and top-N reducers (#798); the maintenance audiences (#801); and the dataset-grant feature that #524 proposes.

**Before the roll:** Lane 1 shows Chris the rendered diff against the live release and rolls only on his yes, which covers the prime. Lane 1 tells OpenDDIL lane 02 when the roll starts and ends.

**After the roll:** the six-leg check; the six asks, once each, reported whatever they say; and word to cortex that the release is live, so it can check the decided card, the account sentence and the re-run controls.

**Known issues:**
- **The two-line wording has not been run on the full question set.** It was tested on the problem question and its neighbours (stages one and two), not on the whole suite (stage three). The explain line appears wherever explain is offered, so most of the 563 questions see it. Only the pair was tested, and neither line ships alone. The gain on question A itself is small on the night it was measured, because the unchanged prompt also scored 19 of 20 that night; the stronger evidence is three questions that failed every run without the wording and passed every run with it. Where an offered line sits in a maintenance prompt follows search rank, so the knowledge-graph line's position can move once engine E re-registers on the roll.
- **A question with several parts is routed to one action**, as in 0.4.100.
- **A finance figure "to date" counts only the window that was asked for.** On the sample program, the cost index to date for the last three periods reads 0.780 where all spending gives 0.848. None of the 563 baseline questions is affected. #799 repairs it and is not in this release.
- **The wording of a finance period has not been run on the full question set.** #773 changes the slot prompt for finance questions that take a period. It was tested with 140 model calls and no regression; planning's prompt is byte-identical.

- **Two lines of wording for routing** (perf, #807). The explain action's line says it takes a subject of any class as its topic, and the knowledge-graph query's description says what it answers. Nothing else in either prompt moves. In perf's combined test (192 calls, 0 errors), question A reached the knowledge graph 20 of 20 times with the wording against 19 of 20 without it on the same night, three questions moved from failing every run to passing every run, and none moved down. The new text reaches the model only after the roll: engine O builds the explain line when it starts, and engine E's description is read when engine E registers again.
- **Finance: a relative period is picked from a fixed list, and the answer states it** (fin, #769 and #773). "Last quarter", "year to date" and similar are worked out by code from the program's own reporting periods. A period that is not on the list ("since March", "recently") is refused and the answer says so; before, it was dropped silently. Every built-in finance answer states the periods it used, and periods that all fall after the reporting cut-off are refused.
- **Finance cards declare where a figure came from** (fin, #767). The comparison card loses a stray verdict and two duplicate summary fields.
- **A picked choice, a canvas panel and a re-run say what they did not answer** (74, #783). A re-run keeps the original answer's record of the conditions that were refused. This closes 0.4.100's known issue.
- **A lineage question on the older resolution path walks from the asset it found** (74, #514). Before, that path always ended with no instance. It has tests and no live run.
- **An action can be registered and not offered to the model** (Lane 1, #787 and #789). No action sets this yet, so the choice is the same as before. It adds one or two small graph reads to a question; if a read fails, every action is offered.
- **A garbled confidence in a list reply is repaired item by item** (Lane 1, #784). No call returns a list yet.
- **Engine F can check an overlay's code at start** (fin, #741). Nothing changes unless `FIN_OVERLAY_CODE_DIR` is set, and the chart does not set it.
- **Settings that existed only on the cluster are now in `values-sandbox.yaml`.** Ten environment entries, on four Deployments and three StatefulSets, had been set by hand. No live value changes: each rendered value equals the one running today. They are `KEYCLOAK_TOKEN_URL` (data analyst), `ENABLE_DISPOSITION_AUTHZ` (engine A), `DAGSTER_GRPC_TIMEOUT_SECONDS` (Dagster webserver and daemon), `ENABLE_MODULES` (Weaviate), `ENABLE_DATA_WRITE` and `ENABLE_UPDATE` (Fuseki), and `KC_HOSTNAME`, `KC_HOSTNAME_STRICT` and `KC_HOSTNAME_BACKCHANNEL_DYNAMIC` (Keycloak). `weaviate.env`, `fuseki.env`, `keycloak.env` and `dagster.grpcTimeoutSeconds` are new keys for them; unset, they render nothing, so another site's render does not change. The gateway now waits 195 s, not 75, for Dagster to stop a run: Dagster's own wait in the sandbox is 180 s, and giving up before it reported a run that had not stopped as stopped.
- **Policy check, tests and tooling only** (#791, #785, #788, #790, #792). #791 reports and refuses nothing.

## 0.4.100 — 2026-12-12

**0.4.100 is 0.4.99 (`6433a875`) plus the 21 merges below, `6433a875..ede599cf`, in the order they landed, and the cortex pin in this cut's first commit.** By Chris's decision of 2026-12-12 it is cut from master with everything on it. It was opened as a small release and is no longer one: it turns two settings on in the sandbox (re-runs and no planning call), changes what an answer says about itself, and moves the fleet's SDK. None of it is rolled.

| order | PR | merge | lane | what |
| --- | --- | --- | --- | --- |
| 1 | #763 | `35a7a10c` | Lane 1 | CHANGELOG: open 0.4.100 as not yet cut |
| 2 | #764 | `12ab62c3` | Lane 1 | Add one brokered OpenDDIL operator to the edge-02 choice group |
| 3 | #766 | `4026f109` | 74 | A stated condition is never silently dropped: carry it into refused_slots |
| 4 | #765 | `c920d00d` | Lane 1 | Re-runs on in the sandbox: cortexBff.rerun.enabled and answerControls |
| 5 | #768 | `0467a821` | Lane 1 | Pin cortex-ui 0.4.10 to ride with the re-run switch-on |
| 6 | #770 | `5ec2e31b` | Lane 1 | Register lane/sdk; the store-client census excludes the SDK's provider adapters |
| 7 | #771 | `43b5d26f` | saf | Add the safety domain's example questions |
| 8 | #711 | `749fdc81` | Lane 1 | Generate OpenDDIL's capability file from the registry of declared actions |
| 9 | #772 | `c20812ff` | Lane 1 | One test lock for every project on this machine |
| 10 | #775 | `26aefd95` | Lane 1 | Wire test: exempt cortex-proposed archetypes and two unbound fin lookups |
| 11 | #761 | `893fa095` | gov | Rulings R-147 and R-148: R-132 withdrawn; the memory address fix rolled at revision 251 |
| 12 | #776 | `1f4f930a` | 74 | The answer states what it did not answer: one account, one renderer |
| 13 | #777 | `fb6c9f26` | Lane 1 | No empty answers: a slot abstain and an empty engine reply each say what was not answered |
| 14 | #774 | `3abc76b0` | sdk | weaviate_expert: delete the dead search tool and two unused driver imports (direct vector imports 3 to 1) |
| 15 | #781 | `4c2cfd75` | Lane 1 | Planning off in the sandbox for 0.4.100 |
| 16 | #524 | `ae52b1ad` | Lane 1 | Proposal: dataset grants by group |
| 17 | #503 | `eec3dd40` | Lane 1 | The Artifactory mirror never copies :latest (#500) |
| 18 | #678 | `3f97e024` | fin | Board: access-check time against group count (later) |
| 19 | #778 | `d941160e` | gov | Rulings: R-151's three conditions, and R-153 on the task-audience check |
| 20 | #779 | `a0b73100` | perf | Walk census: say what was seen when no routing arrived, not whose fault it was |
| 21 | #639 | `ede599cf` | fin | Perf's 28 questions' routes are a recorded expectation |

**Cortex:** `cortex-ui-0.4.11` at `233b4e06`, index `c5ce635e`. The running release has `cortex-ui-0.4.9`; 0.4.10 was pinned on master and never rolled.

**Not in 0.4.100:** a fix for question A (three wordings were tested and none passed; below), the repair for a garbled confidence in a list reply (#784; no call returns a list yet), the card fields (#767), the overlay check and first measure kit for engine F (#741), the relative-period changes (#769, #773), the account on picks, canvas panels and re-runs (#783), and the dataset-grant feature that #524 only proposes.

**Before the roll:** Lane 1 shows Chris the rendered diff against the live release, with planning off, re-runs on, answer controls on and the cortex pin each listed, and rolls only on his yes. Lane 1 tells OpenDDIL lane 02 when the roll starts and ends.

**After the roll:**
- The six-leg check.
- The six asks. A failure is reported as a failure, not asked again until it passes.
- Lane 1 tells cortex the release is live, so it can check the decided card, the account sentence and the re-run controls.

**Known issues:**
- **Question A fails about two times in five.** "Which data module covers removing the array module?" reached the knowledge graph in 22 of 38 identical asks with the prompt this release ships (5 of 6, 6 of 6, 3 of 6 and 8 of 20 in four runs, perf, 2026-12-12); the others went to the explain action. A reworded line for the knowledge-graph action got 20 of 20, but it failed the rule fixed before the run: "what is a task card" fell from 5 of 6 to 3 of 6, and one "which document" question got 5 of 6 where 6 was required. It is not in this release.
- **A picked choice, a canvas panel and a re-run do not yet say what they did not answer.** Only an answer the supervisor renders carries the account. A re-run also loses the original answer's record of the settings that were refused. #783 repairs both and is not in this release.
- **A question with several parts is routed to one action.** The prompt that could return several was tested and returned one action in 5 of 5 replies (perf, 2026-12-12). It does not ship, so the other parts go unanswered.

- **Planning off in the sandbox** (`values-sandbox.yaml`; Chris, 2026-12-12). `agentFleet.env.IAGENT_ROUTING_SKIP_PLAN: "1"`: the supervisor makes no planning model call, and the plan is one task, the person's whole question unreworded. While it is on, the HUD shows no concepts or persona for the plan step. The chart default stays unset. The rendered difference is one line of the shared config map; the supervisor picks it up when the release restarts it.
- **Re-runs on in the sandbox** (`values-sandbox.yaml`; architect via Chris, 2026-12-12). `cortexBff.rerun.enabled: true` and cortex's `answerControls` go on together. The per-person limit stays at 2. The rendered difference is two pod templates: cortex-bff (`IAGENT_RERUN_ENABLED` `false` -> `true`) and cortex-ui (`VITE_FEATURES` gains `answerControls`). The re-run's label and display value fix (#742) has been in since 0.4.99.
- **cortex-ui pinned to cortex-ui-0.4.11** (`values.yaml`; Chris, 2026-12-12). `233b4e06`, index digest `c5ce635e`. It shows the answer's account of what was not answered (#776) under any kind of card. It also carries 0.4.10's decided-card checks, at 2, 5 and 10 s after the viewer's own act, which ride with the re-run switch-on above. 0.4.9 and 0.4.10 are its ancestors; 0.4.10 was pinned on master and never rolled.
- **The fleet pins iagent-mesh SDK v0.9.29** (Lane 1; the architect via Chris, 2026-12-12). The root and all 16 engine `pyproject.toml` files move from v0.9.26 to v0.9.29, and each lock is regenerated with `uv lock --upgrade-package iagent-mesh`. `domainBroker.meshSdkVersion` moves with the fleet, as `tests/test_lock_coherence.py` requires. v0.9.29 adds `GraphManifest.capability`, the field the two graph manifests declare.
- **OpenDDIL's capability file is generated from the registry of declared actions** (Lane 1; the architect's ruling of 2026-12-06: "OpenDDIL's capability file is generated from the registry of declared actions, the same source the route census reads. Never a hand-kept list."). `scripts/generate_capability_file.py` writes `policy/generated/capabilities.openddil.yaml`: one row per registered verb, read from `registered_verbs`, and one row per SDK Protocol, found in the installed `iagent_mesh` package, each naming its capability or `none`. Only the grouping is hand-written, in `policy/capabilities.yaml`. The generator refuses when the grouping and the registry disagree, and `--check` fails when the committed file is out of date. Nothing in iagent's runtime reads the file. No chart change.
- **A stated condition is never silently dropped** (74, #766; the architect's order after F1). `/fill_slots` returns its refusals as structured rows next to the prose, and the supervisor carries them into `refused_slots`. A phrase from a slot's fixed list that the person said and the filler did not place is recorded too, by plain code with no model call. A refusal never carries the vocabulary.
- **The answer states what it did not answer** (74, #776). Each answer carries one account: which parts of the question were answered, which stated conditions were not applied, and how much of a ranked list was shown. One function writes the sentences. A refused period no longer reads as an outage.
- **No empty answers** (Lane 1, #777). When a spoken name matches nothing, or an engine returns nothing to show, the answer says which part was not answered. A name that matched nothing and a name the person may not see read exactly the same. This closes 0.4.99's known issue about an abstain reading as an empty answer.
- **One more operator holds the edge-02 maintenance choice** (Lane 1, #764). A membership change in `policy/`, which the topaz sync applies; no roll is needed for it.
- **Five example questions for the safety domain** (saf, #771). They are shown to a person in the sustainment domain only.
- **`weaviate_expert` drops a dead search tool and two unused imports** (sdk, #774). Nothing reachable changes.
- **The Artifactory mirror never copies `:latest`** (Lane 1, #503; issue #500). **Operator change:** `scripts/mirror-to-artifactory.ps1` now requires `-Release`, and copies every image of ours by that release's digest, tagged with the chart version. A run that also mirrored doc-tools needs `-SkipUnpinned`, because doc-tools has no digest in a release; the destination then keeps whatever doc-tools copy it already has. `-PlanOnly` prints the plan and copies nothing.
- **Docs, tests and session tooling only** (#763, #770, #772, #775, #761, #524, #678, #778, #779, #639). The CHANGELOG's opening (#763); the sdk lane's registration, and the store-client census leaving out the SDK's own adapters (#770); one test lock for every lane on the machine (#772); recorded exemptions in the wire test (#775); rulings R-147 and R-148 (#761); a board item on access-check time against group count (#678); the rulings of 2026-12-12 (#778); the walk census naming what it saw (#779); the expected routes of perf's 28 questions (#639); and the proposal for dataset grants by group (#524).

## 0.4.99 — 2026-12-11

**0.4.99 is 0.4.98 (`77a6b421`) plus the 36 merges below, `77a6b421..5f895d1a`, in the order they landed, and the cortex pin in this cut's first commit.** The architect's decisions of 2026-12-11: cut 0.4.99 now, without the question A fix; pin the cortex release named in cortex's packet before the cut. None of it is rolled. Each merge landed at a head that carried gov's approval.

| order | PR | merge | lane | what |
| --- | --- | --- | --- | --- |
| 1 | #723 | `60bc83d3` | 74 | Offer dependent-part follow-ons from the graph, behind a setting that is off |
| 2 | #726 | `9d8e9ff2` | fin | The flatten test puts sys.modules back as it found it |
| 3 | #719 | `f667dbc2` | Lane 1 | The registrar skips the embed when a verb row's text and model are unchanged |
| 4 | #725 | `22850481` | fin | Built-in measures declare a literal unit in their rows |
| 5 | #727 | `40825377` | fin | A ratio measure rolls up from its additive components |
| 6 | #730 | `ee4aae60` | fin | The average reducer: one declared row, offered exactly where sum applies |
| 7 | #731 | `2244849c` | Lane 1 | CHANGELOG: open 0.4.99 as not yet cut, with the six merges since 0.4.98 |
| 8 | #732 | `16d32848` | fin | Copy policy/reducers/ into the agent image |
| 9 | #735 | `6039aa7e` | Lane 1 | Rulings register: R-130 to R-132, the rulings of 2026-12-08 |
| 10 | #733 | `1ec22138` | fin | Estimate at completion has one name: the comparison row declares eac only |
| 11 | #740 | `99fdc9b1` | Lane 1 | Rulings register: R-133 to R-136, the reducer rulings of 2026-12-08 |
| 12 | #737 | `b1d0be5c` | fin | Engine F caches a person's groups for 30 seconds |
| 13 | #736 | `6e83fef1` | 74 | Output rows take subject and max_n; one golden file holds the six reducers' offers |
| 14 | #739 | `985cfbaa` | saf | Chart tests: no assert in the OIDC or seal files prints a render |
| 15 | #734 | `1e16eb78` | fin | Roll-up is sum the components, then apply the measure's own formula: shortfall in engine code, the ratios in the grammar |
| 16 | #738 | `7c9ad210` | Lane 1 | 0.4.99 entry: #732 lands, and the reducers known issue closes |
| 17 | #743 | `f4488f88` | 74 | Question C offline: count reducer on follow-on results, behind FOLLOW_ON_REDUCTIONS (off) |
| 18 | #742 | `5a46daaf` | Lane 1 | A re-run keeps a setting's label and display value |
| 19 | #744 | `df522308` | saf | Chart tests: a render fixture prints as a short label in a failure |
| 20 | #745 | `44191006` | Lane 1 | Tests: a flat engine package does not outlive its test |
| 21 | #746 | `ea9225d2` | 74 | A part used nowhere counts as zero in a follow-on count; unknown or hidden still refuses |
| 22 | #749 | `0d5aad82` | Lane 1 | Where-used: say a zero and a not-found only among the parts the person can read |
| 23 | #747 | `a583181e` | Lane 1 | roll-litany takes its cluster from HELM_KUBECONTEXT, as the upgrade and the lock do |
| 24 | #750 | `a09ff33e` | saf | Chart tests: a failed subprocess assert prints its exit code only |
| 25 | #751 | `21af30b1` | Lane 1 | The role label is not a check; the releaser is the last approver |
| 26 | #748 | `9d0743aa` | Lane 1 | roll-litany checks the gateway at its front door, not for a transport-auth line |
| 27 | #752 | `30dfb47e` | gov | Rulings register: R-139 to R-141 (releaser, filer default, citations survive re-ingest) |
| 28 | #754 | `c37bcab3` | Lane 1 | Example questions: a per-engine form and a filtered route, finance first |
| 29 | #753 | `309e026b` | Lane 1 | Retire the unused tier-ack grants, with a seal that keeps them retired |
| 30 | #755 | `dae054f7` | 74 | Example questions: five for production cost, reviewed by fin |
| 31 | #756 | `90725a6c` | gov | Rulings: R-142 to R-146, the rulings of 10 December (#666 approved; max_n) |
| 32 | #757 | `e8bc5110` | 74 | max_n: 10 on the four ruled rows (R-143) |
| 33 | #758 | `44da7ed6` | Lane 1 | Memory's embedder is called at the second model host's current address |
| 34 | #759 | `4b6fbc85` | perf | Census: the populated what-failed row expects KNOWLEDGE_DOCUMENT, the binding since 10-21 |
| 35 | #760 | `3bf9ae68` | Lane 1 | values-sandbox.yaml carries the answer path and the as-of reader |
| 36 | #666 | `5f895d1a` | fin | Proposal: a deployment brings its own algorithms, and an answer is interactive (joint note) |

**Cortex:** `cortex-ui-0.4.9` at `2490ea58`, index `056d7583`, replacing `cortex-ui-0.4.8` (`d2510f00`). Pinned in this cut's first commit; see the bullet.

**Not in 0.4.99:** the question A routing fix and the empty-answer change (an empty result says plainly what was looked for and that nothing matched). They continue and ship as the next small release, which must be rolled with the six asks passing by 2026-12-16.

**Before the roll:** Lane 1 shows Chris the values diff against the live release and what will restart, and rolls only on his yes. Every setting that lived only in the release history is carried by `values-sandbox.yaml` (#760). Lane 1 tells OpenDDIL lane 02 when the roll starts and ends.

**After the roll:**
- The six-leg check.
- Then OpenDDIL files one proof fault (health line, watch, proof-case read).
- Then perf's start word for the post-roll 28 with planning on.

**Later, each as its own values diff for Chris, one at a time, each with a check before the next:**
- Planning off, with the supervisor restart, after the 28 have run with planning on. Planning goes back on when perf's planning-off run of the 28 ends.
- Re-runs.
- Follow-on offers and reductions.

The "How this was read" panel and the "Example questions" section are shown by cortex-ui-0.4.9 with no flag, so they arrive with this roll rather than as a later switch-on.

**Known issues:**
- Question A still misroutes: two of its asks were matched to the explain action and refused before any engine ran ("I could not find anything called 'data module'"). The fix is in the next small release.
- When the supervisor abstains, the card reads as an empty answer. The empty-answer change is in the next small release.
- ~~The agent image has no `/app/policy/reducers/`, so #730's `average` row is not in it.~~ **Closed by #732**: `Dockerfile.agent` now copies `policy/reducers/`, and a test asserts the line.

**The changes:**
- **A dependent part's action is offered as a follow-on, behind `FOLLOW_ON_OFFERS` (off)** (74; the architect's packet of 2026-12-07, item 2, and ADR-0011's dependent-parts revision, #723). No chart change; nothing sets the setting, so runs are unchanged. Off, `find_compatible_verbs` still makes one walk and loads no output rows. Each verb in the response gains `follows`, `follow_on_class` and `follow_on_key`, all null, and the supervisor's classify payload gains an empty `follow_on_of`, which leaves the enum text as it is. On, engine O reads the row class from the output row's grain `refers_to` in `policy/outputs` (never the period; ruled 2026-12-07), then walks that class once, one hop, as the same person, and offers each verb not already in the set as "for each row of" the verb it follows. A failure in that walk is logged and returns the set alone. The model's pick of a follow-on is refused as `UNKNOWN` until returning-many lands. `for_each` and `check_reduction` (cap from the new `policy/follow_ons.yaml`, `cap: 20`; `FOLLOW_ONS_FILE` overrides it, and a named file that is missing is refused) are built and tested but not yet called from the answer path. `Dockerfile.agent` copies `policy/follow_ons.yaml`, and a test asserts that line. 33 tests in `tests/routing/test_follow_on_offers.py`, from recorded fixtures with no model calls.
- **The flatten test puts `sys.modules` back as it found it** (fin, #726). Test only: the finance loaders' flattened-image test no longer leaves a module behind for the tests that run after it.
- **The registrar skips the embed when a verb row's text and model are unchanged** (Lane 1, #719). A re-registration whose embed text and model name match the stored row reuses the stored vector instead of calling the embedder; a change in the text or in the model's name embeds again. The key holds the model's name only, so a different model served under the same name is not seen, and its vectors must then be re-embedded by hand. No chart change.
- **engine-fin: a built-in money measure's row declares its unit** (fin, #725): `USD` on a seed row, `contract` on an asset row. An overlay row that replaces a money built-in must now declare `unit`, and a money built-in cannot be tombstoned. The engine refuses boot in either case and names the remedy. **Before the roll:** check that every finance overlay row that replaces a money built-in declares `unit` and that no overlay tombstones one.
- **Output rows: a ratio measure (CPI, SPI, percent complete) declares `rolls_up`** (fin, #727): a formula over its additive components, on the eight ratio measures of `EstimateAtCompletion`, `EstimateAtCompletionComparison` and `PerformanceIndexSeries`. The output-row loader checks each declaration (its names, its division, its units and `undefined_when`). A row that fails does not load, and engine F refuses boot. `roll_up` computes a set's figure from the summed components, never the mean of its members' ratios, and a zero divisor gives an undefined result, not a number. It is built and tested, but no answer path calls it yet.
- **The average reducer** (fin, #730): one declared row, `policy/reducers/average.yaml`, offered exactly where sum applies, and refused where it cannot average. It is built and tested, but nothing calls it yet, so no answer changes. The image carries the row from #732 on.
- **The agent image carries `policy/reducers/`** (fin, #732; the architect's order of 2026-12-08). `Dockerfile.agent` gains one `COPY policy/reducers/ /app/policy/reducers/` line, after the follow-on cap's, so the `average` row from #730 is in the image at `/app/policy/reducers/`. A test asserts the line, the same form as the follow-on cap's. No chart change.
- **Estimate at completion has one name: `EstimateAtCompletionComparison` declares `eac` only** (fin, #733; the architect's order of 2026-12-08, item 5). The row declared one figure twice, as `eac` and as `value`, under the same label; it now declares it once, as `eac`. The wire is unchanged: `fin_eac_comparison` still emits `value`, `lowest_value` and `highest_value`, which the cortex card reads, so `value` stays a key on the wire, not a second measure. `PRIMARY_MEASURE["fin_eac_comparison"]` is now `eac`. The output-row loader now refuses two measures in one row that share a label, naming the file, the label and both keys. **Before the roll:** an overlay output row with two measures sharing a label now refuses engine F's boot. The chart sets no `OUTPUT_ROWS_DIR` today, so no shipped deployment carries such a row; check any overlay that adds output rows before it is turned on.
- **Engine F caches the domains a person holds for 30 seconds** (fin, #737; the architect's order of 2026-12-08, item 3). Before this, every filled pick walked the caller's grants in the directory: one call for the groups, plus one per group. Engine F now keeps each person's holding for `ENGINE_F_GRANT_TTL_S` seconds, default 30, as engine O does; 0 or below turns the cache off, and an unparsable value falls back to 30. An empty holding is cached; a failed walk is not, so a directory error is retried on the next call. Service callers and empty callers never reach the cache. No chart change: the chart does not set `ENGINE_F_GRANT_TTL_S`, so the default applies. **What changes for a person:** a withdrawn grant takes up to 30 s to apply, and a grant already cached stands through a directory outage for the rest of its 30 s; after that the outage is a 503, as before.
- **Output rows take `subject` in `additive_over`, and `max_n`; one golden file holds the six reducers' offers; OrphanedHazardSet's days unattended are no longer offered as a sum** (74, #736; the architect's rulings of 2026-12-08, R-133, R-135 and R-136). A measure may list the reserved name `subject` to be summable across the subjects an answer was asked about. When no grain dimension refers to the set's class, `member_dimension` now names `subject` instead of refusing. `max_n` is an optional positive integer on a row with measures, and without it `top_n` is refused. No shipped row declares either key yet. OrphanedHazardSet's `contribution` declares `additive_over: []`, so sum and average are refused on it and rank stays; saf may reverse this. The safety engine's own share of the total is unchanged. `tests/policy/goldens/reducer_offers.txt` pins every offer and refusal over the 36 rows.
- **A set's CPI, SPI and percent complete are recomputed from its summed components, and shortfall and at_risk roll up as the measure's own clamp over the sums** (fin, #734; item 2 of the architect's order of 2026-12-08, and R-134). A measure's `rolls_up` now holds either a `formula`, which is arithmetic over its components with no function and no `max`, or `engine_formula: true`, where the engine registers the measure's own function. The four shortfall and at_risk measures on FundingGapSet and FundingStatusGrid declare `engine_formula`, so a set's shortfall is max(0, Σrequired − Σcommitted) and never a sum of per-record clamps. Sum and average now refuse those measures ("rolls up from its components"), and 16 lines move in `tests/policy/goldens/reducer_offers.txt`. Planning's and the funding grid's per-row shortfall and at_risk now call those registered functions. One behaviour change: a NaN float component now gives NaN, where it gave 0.0 before. Nothing calls `roll_up_set` at run time yet. Two notes for its first caller: shortfall and at_risk are not offered over `subject`, and `member_dimension` does not check a class against the set's member class.
- **Question C offline: a count reducer on follow-on results, behind `FOLLOW_ON_REDUCTIONS` (off)** (74, #743). Code and policy only: `policy/reducers/count.yaml` and `reduce_follow_on` in `follow_ons.py`. The count takes distinct members by IRI, states the count before and after removing duplicates, and refuses an empty set, a member with a failure, and a row with no member identity. The setting is off, nothing in the answer path calls the reduction yet, and the chart does not change.
- **A re-run keeps a setting's label and display value** (Lane 1, #742). `_rerun_settings` in the gateway now writes each setting with the same writer the pick path uses, so a row drawn as a program's name no longer comes back as its bare key after a re-run. A stored value whose origin was never recorded no longer claims `default`. Re-runs stay off.
- **A part used nowhere counts as zero in a follow-on count; unknown or hidden still refuses** (74, #746; the architect's ruling of 2026-12-09). `WhereUsedSet` declares `empty_when: [no_usage]`, and the output-row loader checks the new key. An unknown part and a hidden part read the same, so a hidden part is never revealed. The setting stays off, so no answer changes.
- **Where-used says a zero and a not-found only among the parts the person can read** (Lane 1, #749). `WhereUsedSet` declares the two ruled sentences word for word, and the loader refuses a text without exactly one `{part}` or with an overlap between the two reason lists. The zero sentence and the not-found sentence are the only two a person can see, and the follow-on setting is still off.
- **`roll-litany.sh` takes its cluster from `HELM_KUBECONTEXT`, as the upgrade and the lock do** (Lane 1, #747). Before, its kubectl calls ignored the variable and used the machine's current context. All sixteen calls now go through one array, and the roll runbook says to set the variable on the command line. No chart change.
- **`roll-litany.sh` checks the gateway at its front door, not for a transport-auth line** (Lane 1, #748). The gateway is the user plane and never logs that line, so leg 4 failed on every gateway roll. For it, legs 4 and 5 now probe a user route from inside the pod: no bearer must answer 401, and a forged RS256 bearer must answer 401. Other services' legs are unchanged.
- **The retired tier-ack grants are removed** (Lane 1, #753; the architect's order of 2026-12-10). `policy/task_grants.yaml`, `groups.yaml` and `users.yaml` drop the three acknowledgement grants and two groups that no workflow has named since 2026-10-29. A new test fails if a step names a tier ack again. The topaz sync reads these files, so it carries the removal.
- **`max_n: 10` on the four ruled rows** (74, #757; R-143). `EstimateAtCompletion`, `FailureRecordSet`, `OrphanedHazardSet` and `ConstraintViolationSet` declare it, so `top_n` is offered on their measures, up to 10, and still refused on every other row. The reducer golden moves by exactly those lines.
- **Memory's embedder is called at the second model host's current address** (Lane 1; the architect's order of 2026-12-10). The host moved on 2026-12-06, and `MEM0_OLLAMA_BASE_URL` in `values-sandbox.yaml` still named the old one, so engines E and A could not set up memory after the 0.4.98 roll restarted them. The same address is corrected in `values.yaml` (the LiteLLM embedder entry, which renders only when `litellm.enabled` is true; it is false for the sandbox) and in `values-sandbox-litellm-rehearsal.yaml` (not one of the files the sandbox roll applies). Rendered for the sandbox, the one changed line is `MEM0_OLLAMA_BASE_URL` in `iagent-config`. Same port. No chart template changes.
- **`values-sandbox.yaml` carries the two settings that lived only in the release history** (Lane 1; the architect's order of 2026-12-11). `cortexBff.answerPath: durable` and `userDeployments.dag-tools.broker.asOf.readers: [s3_parquet]` were set with `--set` at earlier rolls, so every roll had to retype them, and one that did not would have moved the sandbox back to the Dagster answer path and turned the as-of reader off without saying so. Both now sit in the file, beside the memory address that #758 corrected. Nothing that is running changes: revision 251 already has both values. The base `values.yaml` still leaves both unset; only its comment on `answerPath`, which said no shipped values file would set it, is reworded. The as-of seal (`tests/test_broker_as_of_readers_chart.py`) rendered over the sandbox file and took it to set no reader; it now puts the chart default back for the seals about the chart, and one new test asserts the sandbox file renders `s3_parquet`.
- **Docs, tests, data and session tooling only** (#731, #735, #738, #739, #740, #744, #745, #750, #751, #752, #755, #756, #759, #666). The CHANGELOG's opening and update (#731, #738); the rulings register (#735, #740, #752, #756); chart tests that no longer print a render or a bare exit code (#739, #744, #750); a test that a flat engine package does not outlive its test (#745); comments, docstrings and one test saying the role label is not a check and the releaser is the last approver (#751); five example questions for production cost (#755); the census row for what failed (#759); and the deployment-algorithms proposal (#666).
- **Cortex is pinned to `cortex-ui-0.4.9`** (Lane 1; the architect's decisions of 2026-12-11: pin the cortex release named in cortex's packet before the cut). The frontend digest moves from `d2510f00` (`cortex-ui-0.4.8`) to `056d7583` at cortex `2490ea58`; 0.4.8's commit is its ancestor. Measured anonymously before pinning: `0.4.9` and the full sha resolve to `056d7583`, `0.4.10` answers 404, and `0.4.8` still resolves to `d2510f00`. The 18 commits change no Dockerfile, `package.json`, entrypoint or workflow, and no `import.meta.env` read. With no flag, the new image shows the "How this was read" panel and the "Example questions" section, which reads `GET /example_questions` (#754, in this release). `answerControls` (re-runs), `canvasSettings`, `livePhases` and `caseFailures` stay hidden: no values file names them in `VITE_FEATURES`.

## 0.4.98 — 2026-12-08

**0.4.98 is 0.4.97 (`f41a260c`) plus the 44 merges below, `f41a260c..ed1b30bf`, in the order they landed.** The architect's order of 2026-12-07 (Lane 1, item 3): cut 0.4.98 when master is ready; cutting is not rolling. Nothing rolls with this cut; the values diff goes to Chris first.

| order | PR | merge | lane | what |
| --- | --- | --- | --- | --- |
| 1 | #679 | `72d7fa21` | 74 | Planning off: the supervisor may skip its planning call, off by default |
| 2 | #680 | `5f134348` | Lane 1 | The domain broker caps opentelemetry-api below 1.46 |
| 3 | #681 | `81fe93a7` | 74 | #628 follow-up: seal the script guards, widen the census, name the catalog's cause |
| 4 | #671 | `3d2eb483` | fin | engine-fin: every setting carries its words (step 1 labels) |
| 5 | #682 | `df0219a1` | fin | Group by and filter on declared dimensions: a series row that opts in (step 3, slice 1) |
| 6 | #683 | `746d432a` | 74 | ADR-0011: draft the revisit (parts, /find_path for dependent parts, combining results) |
| 7 | #687 | `67190fb5` | Lane 1 | Commit the 563-question baseline set under tests/eval/question_sets |
| 8 | #685 | `44d956c1` | saf | Chart: move `LANGGRAPH_POSTGRES_URI` and `DATABASE_URL` from `configmap.yaml` to `secrets.yaml` |
| 9 | #686 | `17cac014` | Lane 1 | Step 2, slice 1: groundwork for re-running one card, behind an off setting |
| 10 | #684 | `42d7b369` | Lane 1 | The two unroutable turns leave a card |
| 11 | #688 | `75fbfaf2` | saf | Test: every template comment closes, and a helper file holds nothing outside a define |
| 12 | #690 | `1949c33e` | Lane 1 | Step 2, slice 2: the controls block on an answer's body, behind the off setting |
| 13 | #667 | `b69fbc4f` | fin | A declared dependency is held within each version |
| 14 | #689 | `14decbd5` | fin | The dataset contract moves to the new form; the old form is accepted for one release |
| 15 | #692 | `07652380` | fin | Output rows for the finance classes, and the shared loader |
| 16 | #693 | `5f2934b2` | fin | The answer states its grain, its calendar and each series' declaration (group-by slice 2) |
| 17 | #694 | `b01e690f` | saf | Safety declares what its five output classes carry |
| 18 | #695 | `ae3c55d4` | 74 | ADR-0011: mark the 2026-12-05 revision as on hold |
| 19 | #696 | `505eebe5` | 74 | 74's four outputs declare their grain, dimensions and measures |
| 20 | #697 | `8809bfc5` | 74 | The two shared shapes declare their rows: resolving a name, listing a class |
| 21 | #698 | `da9d3f54` | fin | The contributor's guide, first full draft, and a test that loads it as written |
| 22 | #700 | `d5c2d1b4` | Lane 1 | The planning engine's fourteen output classes declare their rows |
| 23 | #699 | `c5513bd2` | fin | Group-by and filter on state rows: one answer per group of the program |
| 24 | #701 | `f2badf39` | Lane 1 | Re-run one card from its stored answer, behind cortexBff.rerun.enabled (off) |
| 25 | #702 | `3c76d0c7` | fin | Group-by and filter on the built-in performance indices |
| 26 | #703 | `519d269b` | fin | Every fin output measure's additive_over is pinned beside the code's reason |
| 27 | #704 | `0e704331` | fin | A dataset's contract declares its currency, and the built-ins read it |
| 28 | #706 | `aa4af098` | fin | One name, one declaration: the funding grid leaves planning's names undeclared |
| 29 | #705 | `194fd3fb` | Lane 1 | Declare FundingGapSet's shortfall and at_risk, not additive over anything |
| 30 | #707 | `13dade82` | Lane 1 | A re-run reuses the original presentation and never asks a model (re-run stays off) |
| 31 | #710 | `fb2b70b5` | fin | The one-name seal keys a row by its whole output URI |
| 32 | #709 | `921c8cd0` | fin | A money row's unit is the dataset contract's (currency ruling, PR 2) |
| 33 | #708 | `f6897952` | Lane 1 | One registry of declared actions, shared by the docs seal and the census (capability file, step 1) |
| 34 | #712 | `857a4653` | fin | One rule for the unit a money verb answers in, for the menu and the engine |
| 35 | #713 | `fdab47db` | Lane 1 | The question menu shows the unit the deployment declares |
| 36 | #714 | `aad5d481` | 74 | ADR-0011: dependent parts are follow-on actions offered by the graph |
| 37 | #715 | `0814291a` | 74 | ADR-0011: a period-only row offers no follow-on (ruled) |
| 38 | #716 | `fa2fcd6a` | gov | Rulings register: R-125 to R-129, the rulings of 2026-12-07 |
| 39 | #721 | `3d218ef2` | Lane 1 | Proposal: spread stateless pods and lengthen the node-loss tolerance (nothing applied) |
| 40 | #720 | `bbfe37f2` | fin | Finance tests: a fixture never collects the params it would skip |
| 41 | #724 | `6f2915d3` | saf | Runbook: losing the network gear while the cluster stays powered |
| 42 | #728 | `9d83ec2c` | Lane 1 | Proposal: cite saf's runbook by path now that it is merged |
| 43 | #718 | `17905ef9` | Lane 1 | The question menu re-reads an unreadable dataset contract |
| 44 | #722 | `ed1b30bf` | saf | Three pod env entries read a Secret key instead of carrying a value |

**Cortex in 0.4.98:** unchanged. The chart still pins cortex-ui 0.4.8, index digest `d2510f00`.

**Not in 0.4.98** (open at the cut; each goes in a later release once it is approved and current):
- **Approved or in review, after the cut:** #719, #723, #725, #726, #727.
- **Held:** #717 (draft, pending the architect's decision); #630 (by the architect's order).
- **Step 2's slices 4 and 5:** not yet opened. Until they land, the re-run stays behind `cortexBff.rerun.enabled`, off.
- **Drafts with no release named:** #514, #524, #639, #666, #711. **Not current:** #503, #678.

**Before the roll:**
- **A deployment that has not yet crossed 0.4.97** does that release's "Before the roll" first, and 0.4.96's before that if it has not crossed 0.4.96. The Postgres passwords (#606) and every credential a program reads (#628) must be set.
- **Two keys move from the ConfigMap to the Secret** (#685). The values diff shows `LANGGRAPH_POSTGRES_URI` and `DATABASE_URL` leaving `<release>-config` and entering `<release>-secrets`. The variable names and every consumer are unchanged.
- **Engine F checks its rows at boot** (#671, #692, #709). A param left with no label, a built-in verb whose class has no output row, a series that is not a measure of its row in that unit, or `unit: contract` in a row that no money verb outputs stops boot and names it. A deployment with its own overlay rows checks them before the roll.
- **Two contract forms are accepted for one release, with a warning** (#689, #704): a dataset contract in the old form, and one that declares no currency (labelled USD).
- **The projection gains two columns** (#686), added by the database init after the upgrade with `ADD COLUMN IF NOT EXISTS`. The projector holds its cursor until the schema has them; it skips nothing.
- **Rendered changes:** the domain broker's start command (#680), so the broker restarts; three env entries become Secret key references, in the domain broker, the realm-reconcile job and engine B, with every variable name the same (#722); the cortex-bff container gains `IAGENT_RERUN_PER_PERSON_LIMIT` (#707), and `FIN_DATASET_URN` and `FIN_DATASET_CONTRACT` when engine F is enabled and sets them (#713).
- **Every switch added in this release is off.** `IAGENT_ROUTING_SKIP_PLAN` (#679, a comment only) and `cortexBff.rerun.enabled` (#686, #690, #701, #707) change nothing until a deployment sets them. Each is its own values change, approved on its own.
- **The values diff.** Chris sees the diff against the live release, rendered from this release's tag, and approves it.
- **Every pod restarts.** The chart version moves, so every pod template changes, including the stateful pods. List STARTED Dagster runs first: a dead worker holds a slot.

**Known issues at 0.4.98:**
- **The two version rows of the sample refuse** (`fin_flow_version_amount`, `fin_flow_version_difference`, carried from 0.4.95) until their dataset, `ev_versions`, exists and a reader is granted it.
- **The suspended `opened_task` calls left before 0.4.96 are not cleared** (carried from 0.4.96).
- **A stopped question is shown to the person as a timeout they can retry** (carried from 0.4.95).
- **A decided task cannot be read back through cortex-bff** (carried from 0.4.95).
- **One word of a safety label shorter than 8 letters finds nothing** (carried from 0.4.97).
- **`IAGENT_ROUTING_LOOKUP_REUSE_S` stays off until #640 is fixed** (carried from 0.4.97).
- **Questions asking which tables an asset uses are still misrouted** (carried from 0.4.93).
- **Short-lived tokens** (carried from 0.4.93): the UI's full-page sign-in drops a typed question when the issuer gives the UI's client no refresh token.
- **No card draws the fault walk's `tools` or `ipd_items`** (carried from 0.4.94).
- **Neo4j does not hold the manual's references between documents** (carried from 0.4.95), so engine E cannot follow them. The fault walk's declared queries can.

**Closed since 0.4.97's known issues:**
- **A question with no route from a seeded panel, or from a pick of an askable measure, now leaves a card** (#684): `seed_panel_unroutable` and `askable_pick_unroutable`, each stored as a failed artifact.

**After the roll:**
- **The domain broker** is Ready, and its opentelemetry-api reads 1.45.x (#680).
- **The two moved keys** are listed by name in `<release>-secrets` (#685); their absence from `<release>-config` is read from the render diff.
- **Engine F booted.** Its boot checks passed (#671, #692, #709), and it logs one warning for each old-form or currency-less contract (#689, #704).
- **The engines' registrations.** Read back the engines in Restate's deployment list, with the approval every Restate read needs.
- **The menu's units** (#713, #718): each money measure shows the deployment's declared unit.
- **The cortex image.** The frontend pod's image digest is still `d2510f00`.
- **Each engine's baseline, and the routing baseline.**

**The changes:**

- **Planning off: the supervisor may skip its planning call, off unless a deployment sets it** (74; Lane 1's order for 0.4.98, after the architect's "planning off goes ahead regardless"). **Chart change: a comment only** in `values.yaml` beside the routing settings; nothing is set, so runs are unchanged from 0.4.97. `IAGENT_ROUTING_SKIP_PLAN` (`1`) makes the supervisor's `create_task_plan` skip engine O's `/plan` (the DecomposeQuery model call), and the plan is one task: the person's whole question, unreworded. The person, their token and their domains travel on the run's config, so every later leg is the same. A plan the gateway already built (an answered ask) is used as before. **Absent while on:** the HUD's concepts and persona for the plan step are empty, and an engine O outage surfaces at the subtask's `/resolve` and verb legs (`infra_error`), not at the plan step. **Before switching it on:** the routing baseline re-run with it off and on, and Chris's approval of the values change.

- **The domain broker caps opentelemetry-api below 1.46** (Lane 1; the architect's order for 0.4.98). The broker installs its Python dependencies when it starts, and fastapi sets only a floor, so every restart took the newest opentelemetry-api; 1.46 has not been tried in the broker. The start command in `templates/domain-broker.yaml` now asks for `"opentelemetry-api<1.46"` on the same pip line. Lifting the cap is a chart change with a test. **Chart change:** the broker's start command, so the broker pod restarts on the roll. Test: `test_the_broker_caps_opentelemetry_api_below_1_46`, for both `meshSdkSource` renders.

- **#628's follow-up: the graph scripts' password guards are tested, the no-default census is wider, and the BPMN catalog says why it is empty** (74, #681; the three items #628's review left open). No chart change. `scripts/merge_compact_into_canonical.py` and `scripts/seed_sandbox_predicates.py` refuse with `NEO4J_PASSWORD must be set` before any driver is built; a test now covers the variable unset, empty and whitespace only. The no-default census (`test_no_credential_has_a_default_in_source.py`) now matches names ending in `API_KEY`, follows a read through an alias of `os.environ`, and flags `os.environ.setdefault(NAME, literal)`; each form has a control. `fetch_active_bpmn_models` now logs `BPMN catalog: not configured` or `BPMN catalog: Postgres unreachable`, where it logged "unreachable" in both cases.

- **Each setting a finance answer asks for carries the words a person sees** (fin, #671; step 1 labels). A measure row may declare a `label` per param, and a row's own label beats the engine's. A param that names a class takes the class's label, and each value of a closed list carries its own. A param left with no label stops boot and names it, so a deployment whose overlay rows add params checks them before the roll. A dimension's label may not come from a personal-data column. No chart change.

- **Group by and filter on declared dimensions, for a series row that opts in** (fin; the architect's step 3, slice 1, #682). A dataset row drawn as a series over the periods may declare `group_by` and/or `filter` under `inputs.params`; a row that declares neither answers as before. The dimensions are those its contract declares, never the scope, the period or a personal_data column. The rows are read as the person, and only the named dimensions are added to the read. Refusals (422): `bad_control`, `dimension_not_offered`, `value_not_offered` (one body whether a value is elsewhere or nowhere), `not_additive` (also on an opted-in row asked with no control) and `overlay_input_too_large` (over 500 groups, never truncated). A point's drill opens its group's rows. **No chart change.** Tests: `tests/finance/test_group_by_declared_dimensions.py`.

- **`LANGGRAPH_POSTGRES_URI` and `DATABASE_URL` move from `templates/configmap.yaml` to `templates/secrets.yaml`** (saf; the architect's order, via Chris). Same includes, no consumer template change, and every environment variable name is the same. A new seal fails if any rendered ConfigMap holds either key.

- **Groundwork for re-running one card, behind `cortexBff.rerun.enabled` (off).** Each stored answer can record the answer it re-ran (`rerun_of`), when the re-run was admitted (`accepted_at`) and how it ended (`outcome`). `GET /answers/{id}/body` serves `rerun_of` and `outcome`, which are null on any answer that isn't a re-run, and so on every answer today. The projection gains two columns, added with `ADD COLUMN IF NOT EXISTS`. Nothing writes them yet.

- **A template panel with no subject, and a pick that is no longer on the list, each leave a card** (Lane 1; the 2026-12-03 ruling: "every failure a person can hit should leave a card"). No chart change. Both turns ended the stream with an error and stored nothing, so a reload showed an empty turn. Each now sends the failure card before the stream ends, and stores one failed artifact whose `failure_cause` holds the sentence the stream sent: `seed_panel_unroutable` with `where: seed_panel`, and `askable_pick_unroutable` with `where: askable_pick`. `trace_id` is there when the turn has one. The sentences are unchanged. With these two, every early failure that 0.4.96 listed leaves a card.

- **An answer's owner is served the controls to re-run it, behind `cortexBff.rerun.enabled` (off)** (Lane 1; the architect's step 2, slice 2). With the setting on, `GET /answers/{id}/body` adds a `controls` block for the answer's owner, on the newest answer in its fold. The block names the measure, and each spoken parameter with the value the answer ran with and where that value came from. A parameter whose declaration is a plain list of values carries that list as its options, read from the registered declaration and never from data. A measure the owner can no longer reach says so in place of `"allowed"`. The declarations are read from the ontology with the owner's own bearer. If that read fails, the block is left out and the body is served as before. With the setting off, or for anyone but the owner, the body is unchanged byte for byte. No chart change; the OpenAPI snapshot does not change.

- **A declared dependency is held within each version** (fin; the architect's ruling of 2026-12-03, "Within each version, as fin recommends", #667). Over a contract that declares `version_dimension`, a dependency such as a budget or a control account's parent is checked within each version instead of over the whole frame. A value that differs between two versions no longer refuses `not_determined_by`: flow, compare and walk rows, the hierarchy lookup and the dimension search now answer. Within one version the rule is unchanged. A break in a version nobody asked for still refuses a dataset row. The calendar lookup carries no version, so a status that differs by version is still refused. No chart change and no wire change.

- **A dataset contract declares what each dimension refers to** (fin; the architect's order of 2026-12-05, "The contract moves to the new form, with the old form accepted for one release", #689). A contract's `scope`, `dimensions`, `period` and `version_dimension` now each give a `label` and a `refers_to`: either `{class: <full URI>}` or `attribute`. Every hierarchy level and every extra grain key needs a `dimensions` entry. Every class a contract names, for the scope, the period, the version or a dimension, must be one engine-fin resolves, and a hierarchy level cannot be declared `attribute`. A contract that mixes the two forms is refused, and so is one with an absent `refers_to` or a CURIE where a URI is due. A contract in the old form still loads exactly as before, with one warning per contract; it is accepted for one release. The shipped `ev_fixture` and `ev_versions` contracts move to the new form. No chart change and no wire change.

- **Each finance output declares its grain, dimensions, period and measures** (fin; the architect's ratified output-declaration page, changes 1 to 7, and the order of 2026-12-05, "Output rows for the finance classes", #692). Each output class has one row at `policy/outputs/<class local name>.yaml`, in the contract's new-form terms; a shared loader reads it, and refuses an `additive_over` that names no grain entry, `per_row` measures on an empty grain, and a malformed calendar id. engine-fin ships eleven rows for its classes and checks its built-in verbs against them at boot: every verb's class has a row, and each series is a measure of that row in that unit. A disagreement stops boot and names it. A measure row's series may declare `additive_over: [period]`; no shipped row does. The agent image now carries `policy/outputs/`. No chart change and no wire change.

- **A series answer states its grain, its calendar and what each series is** (fin; the architect's order of 2026-12-05, "Group-by slice 2 is unblocked", #693). The envelope of a declared dataset series answer now carries a `grain`: the period first, then each `group_by` column in the order the request named it, each with the `label` and `refers_to` its contract declares (null for a contract still in the old form, which declares none). It states the resolved `calendar_id` at top level on every answer whose row resolves one, grouped or not (slice 1 stated it on an opted-in answer only, and stated it even when empty; now it is absent when none is resolved), and each series states its `label`, its `unit` (absent when the row declares none) and its `additive_over` (`[]` when the row declares none). The envelope copies what the contract and the row declare and adds nothing of its own. `grain` and each series' three fields are additions. No chart change.

- **Safety's five output classes declare their grain, period and measures** (saf; the order of 2026-12-05, item 1, #694). One row each at `policy/outputs/<class>.yaml` for FailureTrend, FailureRecordSet, OrphanedHazardSet, DeferralRiskCard and RiskAssessmentDraft, in the new-form terms #692 introduced, with each measure's unit. The two ranked sets use `entity_id` as their grain, the field their records carry. Tests hold the rows to the classes safety's verbs output and to what each verb emits. engine-safety does not read the rows at boot; no verb, chart or wire change.

- **74's four outputs declare their grain, dimensions and measures** (74; the order of 2026-12-05, "Output rows for the mesh and sustainment classes, with each owning lane's agreement"). One row each at `policy/outputs/NoticePartSet.yaml`, `WhereUsedSet.yaml`, `DispositionReview.yaml` and `CanvasSeedResult.yaml`, held to what their verbs emit by `tests/sustainment/test_lane74_output_rows_match_the_verbs.py`. Every measure of DispositionReview and CanvasSeedResult is also held to be a number: a value of `len(...)` or an `int` field of the composer, and a response field annotated `int` or `float`. A non-numeric key added as a measure, and a measure emitted or annotated as text, are each caught.

- **The two shared shapes, resolving a name and listing a class's members, declare their rows** (74; Chris's ruling of 2026-12-05 that the three shared shapes are 74's, reviewed by Lane 1). `policy/outputs/InstanceResolution.yaml`: one record per candidate, keyed by `instance_id`, with `class_uri` as a value and `score` as a measure that is never summed. `policy/outputs/InstanceEnumeration.yaml`: one record per member, keyed by `instance_id`, with no measures; `count` describes the list and is left out. A row's class comes from the candidate's own `class_uri`, or from the class the request named; each file says so in a comment until `class_from` is ratified, as fin's rows do. **No chart change.** Test: `tests/routing/test_lane74_shared_shape_rows_match_the_providers.py` reads each provider's source (seven for resolution, four for enumeration) and holds that every name a row declares is a key the provider emits, with a fabricated name as the control. It also seals `score` as never summed (a copy declaring `[instance_id]` is caught), and runs two controls on each real provider source: with `score` renamed it is reported missing, and with `class_uri` renamed exactly `class_uri` is reported. Each listed provider's registration of the verb is read as code, not searched as text, and its `output_uri` must resolve to the row's URI; a changed URI and a renamed verb are the controls. Each resolution provider's `score` must be a number wherever it is set; each site made text is the control.

- **The planning engine's fourteen output classes declare their grain, period and measures** (Lane 1; the architect's order of 2026-12-06, "The 14 planning output rows"). One row each at `policy/outputs/<class>.yaml`, written from what the planning verbs emit: ChangeLog, ConstraintViolationSet, ContributionSequence, CoverageGapSet, DecisionArtifact, DependencyNeighborhoodSet, EffectSet, FootprintSet, FundingGapSet, IntervalSchedule, LoadThresholdGrid, MaturityMatrix, PeriodCostSeries and PlateauTimeline. A class a verb emits as one record declares `grain: []`, as safety's rows do. Where 74's proposed rows and the code differ, the rows follow the code. Tests hold the rows to the classes the planning verbs output and to what each verb emits. A `mesh#` row that no engine produces now fails the test, whichever lane added it. The planning engine does not read the rows at boot; no verb, chart or wire change.

- **Group by and filter on state rows** (fin, #699). A declared state row can opt in to `group_by` and `filter`: one answer per group of the program, a verdict only when one group answers, and a budget the grouping would split refused as `not_additive`. No chart change.

- **An answer's owner can re-run its card with new settings, behind `cortexBff.rerun.enabled` (off)** (Lane 1; the architect's step 2, slice 3). A turn may carry `rerun: {of, bindings}` in place of a message. The re-run takes the stored answer's measure, never one from the body, and dispatches it on the direct path under the cell the verb is offered in, with no planning or routing call (the card's render is the direct path's own, as for a pick). Before admission it is refused when the body carries another turn field, when the answer is not the caller's own (the same 404 as a missing answer), when the answer is not the newest in its line (409, naming the newest), or when a binding is not one of the answer's parameters. A value outside the offered options ends as `value_refused`, and a changed method as `measure_refused`. Neither puts a figure on the stream or in the store. A fall-back, an ask or a raise ends as `failed` with a card, and none reaches the supervisor. The new answer records `rerun_of` and its outcome, and they ride on the stream's own `stream_end`. With the setting off, a turn that carries `rerun` is refused before the stream; a turn without one is unchanged either way. The request schema gains the `rerun` field (`docs/api/cortex-bff.openapi.json`).

- **Group by and filter on the built-in performance indices** (fin, #702). `fin_performance_indices` takes `group_by` and `filter` over declared dimensions: one answer per group. Its plain request is unchanged. No chart change.

- **A dataset's contract may declare its currency** (fin, #704). The currency is a three-letter code, and the finance built-ins label their amounts with it. A contract that declares none is labelled USD for one release, with a warning at boot. No chart change.

- **The funding status grid stops declaring planning's names, and no card totals a shortfall** (fin, #706; the ruling of 2026-12-06). The grid no longer declares `required`, `committed`, `secured` or `gap` (planning's names, which add over periods), and no card totals its `shortfall` or `at_risk`: a shortfall total is the clamp of summed components. A new seal keeps a shared measure name agreeing on the period across every dated row. No chart change.

- **A funding shortfall is declared, and is not summed across groups or periods** (Lane 1, with fin; the architect's ruling of 2026-12-06, "It isn't summable across groups or periods. It rolls up from its summed components and is then clamped"). `policy/outputs/FundingGapSet.yaml` declares `shortfall` and `at_risk` with `additive_over: []`. Today that is a declaration only: no runtime path reads an output row's `additive_over` (the boot check compares units), and the planning row seal holds the value. It is what a grouping over these rows must honour when one is built. Each record is floored at zero, so the figure for a set is `max(0, Σrequired − Σcommitted)` (`Σsecured` for `at_risk`), never a sum of floors. A seal holds the floor per record under both groupings, by org and by initiative, on a fixture where the two readings differ. No chart change.

- **A re-run reuses the original answer's presentation and never asks a model, behind `cortexBff.rerun.enabled` (off)** (Lane 1; the architect's ruling of 2026-12-06: "A re-run reuses the presentation chosen for the original answer and never asks a model"). A re-run draws the original card's archetype, and the presentation engine refuses every model call on that path. A card that cannot be drawn without a model (a chart widget) fails with `presentation_needs_model`; it is not retried and keeps no figure. An answer with no single archetype is refused with 422 `presentation_not_reusable`. A re-run takes no answer slot. Each person may have at most `cortexBff.rerun.perPersonLimit` re-runs in flight (default 2), and one more is refused with 429 `rerun_busy`. The count is kept in each cortex-bff process, so with more than one replica a person could hold the limit once per replica; the chart runs one (`cortexBff.replicas: 1`). Chart: the cortex-bff container gains `IAGENT_RERUN_PER_PERSON_LIMIT`.

- **A money row's unit is the dataset contract's** (fin, #709; the currency ruling, PR 2). The finance output rows declare their money measures in the dataset contract's currency (`unit: contract`), and an answer's `value_unit` is that contract's code, also when the answer is empty. Engine F refuses to boot on `unit: contract` in a row that no money verb outputs. No chart change.

- **One registry of declared actions, read by the docs seal and the route census alike** (Lane 1; the architect's ruling of 2026-12-06: "OpenDDIL's capability file is generated from the registry of declared actions, the same source the route census reads. Never a hand-kept list"; step 1). `src/iagent_pure/registration_sites.py` now holds the resolvers for engines that register computed verb names, and one `registered_verbs(repo)` that every reader shares. The census attributes four verbs to their registration, not only to a mention in the ontology: `costLotCostingReview`, `finProgramBrief`, `whereIsThisPartUsed` and `whichPartsDoesThisNoticeAffect`. A file whose verbs cannot be resolved is reported by the census, never dropped. A new seal requires every registered verb to reach the census through a declaration. No chart change.

- **One rule for the unit a money verb answers in** (fin, #712; the currency ruling, PR 3, fin's half). `measure_verbs.declared_unit(fn, row)` is the unit a verb answers in under this deployment: none for a ratio; over the asset, the dataset contract's currency (USD, with the boot warning, for one release where none is declared); over the seed, or with no dataset set, the seed's USD. Where the named contract cannot be read it raises and never guesses. The engine's own choice of source now follows the same function, so the menu and the engine cannot disagree. No chart change; answers are unchanged.

- **The question menu shows each money measure in the unit the deployment declares** (Lane 1, with fin; the architect's ruling of 2026-12-07: "The gateway gets the two dataset settings and calls fin's shared function. If the menu can't read the contract, it shows no unit and logs why. It never guesses dollars"). The menu's built-in measures took the undeclared currency for every money verb; each now takes `declared_unit`'s answer, the same rule engine F answers with: the seed's currency with no dataset set, or for a row read from the seed, and otherwise the dataset contract's. When the contract cannot be read, the entry carries no unit and cortex-bff logs a warning naming the measure; the rest of the list loads. **Chart change:** the cortex-bff container gains `FIN_DATASET_URN` and `FIN_DATASET_CONTRACT`, copied from `engineFinance.env` when engine F is enabled and the key is set there, and placed after `cortexBff.env`, so the menu and engine F read one setting. The shipped `ev_fixture` contract declares no currency, so the sandbox menu shows USD (the one-release default). Tests: `tests/finance/test_the_menu_shows_the_declared_unit.py`.

- **The question menu re-reads an unreadable dataset contract** (fin; follow-up to #713). A menu build in which a money measure's unit could not be read (the contract was unavailable) was cached until cortex-bff restarted, so the menu stayed unit-less. It is now held for 60 s at most (`BUILTINS_REREAD_SECONDS` in `src/iagent/menu_blocks.py`, monotonic clock): the next request after that re-reads the contract, at most once per interval, and once readable the units appear with no restart (one info line says so). A build where every unit was readable is cached as before. **No chart change.** Tests: `tests/finance/test_the_menu_rereads_an_unreadable_contract.py`.

- **Three pod env entries read a Secret key instead of carrying a value** (saf; the architect's order, via Chris). The domain broker's `CH_PASSWORD` and the realm-reconcile job's `KC_ADMIN_PASSWORD` are now `secretKeyRef` entries, and engine B reads `LANGGRAPH_POSTGRES_URI` from the chart Secret it loads, with no entry for it in its values. The broker's key is a new entry in `templates/secrets.yaml` (rendered only when the broker is on); the job's key is a new entry in the job's own hook Secret, so it exists before the job runs. The broker's and the job's values come from the same values keys as before; engine B now gets the checkpoints address the chart renders (the checkpoints database when the database split is on, the shared database otherwise) in place of the default in its values. Every environment variable name is the same. A new seal, `tests/test_no_password_in_a_rendered_env_value_chart.py`, renders the chart and checks the container env `value:` entries of those three workloads for a configured password or a URL with a literal password part, with a control for each changed entry.

- **Docs, data and tests, with no runtime change.** ADR-0011's revisit, its on-hold line, and its dependent-parts revision with the period-only ruling (74; #683, #695, #714, #715; the ADR's status is Chris's). The 563-question baseline set under `tests/eval/question_sets` (Lane 1, #687). A seal that every chart template comment closes and a helper file holds nothing outside a `define` (saf, #688). The contributor's guide, with a test that loads its examples as written (fin, #698). A seal pinning each finance output measure's `additive_over` beside the code's reason (fin, #703). The one-name seal keys a row by its whole output URI (fin, #710). The rulings register, R-125 to R-129 (gov, #716). A proposal to spread stateless pods and lengthen the node-loss tolerance, nothing applied (Lane 1; #721, #728). A runbook for losing the network gear while the cluster stays powered (saf, #724). The finance fixtures never collect a parameter they would skip (fin, #720), which un-skips 177 finance cases.

## 0.4.97 — 2026-12-05

**0.4.97 is 0.4.96 (`42588c99`) plus the 17 merges below, `42588c99..be9e1b20`, merged by sha in this order.** The architect's order (2026-12-03, via Chris): "Open 0.4.97: saf's stack in its order without #630 …, then #660, #662, #661, #656, the one-word rule and the slot_resolution fix." The `slot_resolution` fix rides in #669, the server side of step 1, which the architect approved.

| order | PR | merge | lane | what |
| --- | --- | --- | --- | --- |
| 1 | #670 | `61c7da09` | Lane 1 | CHANGELOG: open 0.4.97 as not yet cut |
| 2 | #583 | `baa98e36` | saf | Confine Electric's role to the projections database in pg_hba (off by default) |
| 3 | #582 | `e3f22adf` | saf | engine-lg's checkpoints in their own database, behind Electric's own role (off by default) |
| 4 | #565 | `b064bdef` | saf | Dagster and checkpoints in their own databases (`databaseSplit`, off by default) |
| 5 | #606 | `eb59cf03` | saf | The chart ships no default for a Postgres password |
| 6 | #622 | `1c6c2569` | 74 | Every engine records its model calls with their tokens and stops at a prompt ceiling |
| 7 | #631 | `d43cf302` | fin | The policy overlay delivers dataset contracts, on opt-in |
| 8 | #628 | `c5e1b739` | 74 | The remaining credentials come from configuration, or the program refuses to start |
| 9 | #660 | `8d29078e` | 74 | Engine O: three speed settings for the routing calls, each off by default |
| 10 | #672 | `0dc4fa5f` | saf | The domain broker follows an external Postgres |
| 11 | #673 | `4c29bc0f` | saf | Seal: the database-split and checkpoints-database Jobs in the Postgres census |
| 12 | #662 | `098f9c1a` | 74 | Engine O: the subject's model call may start beside intent, off by default |
| 13 | #661 | `2c5b682d` | 74 | Engine O reads a confidence written in words |
| 14 | #656 | `6da45dc0` | Lane 1 | Test that every registration call in both restate-init Jobs sends force |
| 15 | #674 | `8dbc505f` | Lane 1 | One whole word of a label names a lone thing; on a cut list, ask |
| 16 | #669 | `cb1eed6b` | Lane 1 | Step 1 server side: each answer records the settings it used, with labels and defaults |
| 17 | #675 | `be9e1b20` | Lane 1 | Pin cortex-ui 0.4.8 for chart 0.4.97 |

**Cortex in 0.4.97:** the chart pins cortex-ui 0.4.8, index digest `d2510f00` (#675). It moves from 0.4.7 (`bd480331`). What it adds is in the pin's bullet below.

**Not in 0.4.97** (open at the cut; each goes in a later release once it is approved and current):
- **Held by the architect's order:** #630.
- **Step 1's next parts:** fin's labels for the finance measures (#671, draft), and serving each measure's parameters on `/askable_measures` (part D, specified separately). Until they land, an answer's `settings` carries no finance labels.
- **Drafts with no release named:** #514, #524, #639, #666, #667. **Not current:** #503.

**Before the roll:**
- **A deployment that has not yet crossed 0.4.96** does that release's "Before the roll" first.
- **The Postgres passwords must be set** (#606). The chart ships none, and the render stops and names the key. A deployment on an existing database sets `postgresql.auth.password` and `postgresql.auth.postgresPassword` to the passwords its roles already have; the chart changes no role's password. An external Postgres sets `externalPostgresql.password` only. An application password must be letters and digits only.
- **Every credential a program reads must be set** (#628). A program that finds one unset or blank now refuses to start, naming the variable. Check the deployment's own values and overlays, not only the chart's.
- **Every switch added in this release is off.** `postgresql.electricHba.enabled`, `graphHost.checkpointsDatabase.enabled`, `databaseSplit.enabled`, `policyOverlay.deliversContracts` and engine O's four routing settings (#660, #662) render nothing new until a deployment sets them. Each bullet says what turning it on needs; each is its own values change, approved on its own.
- **The prompt ceilings are on** (#622). Engines F, W, A, DA, C and O refuse a prompt over 120000 characters unless their `*_PROMPT_CEILING_CHARS` is set, as engine E already did.
- **The values diff.** Chris sees the diff against the live release, rendered from this release's tag, and approves it.
- **Every pod restarts.** The chart version moves, so every pod template changes, including the stateful pods. List STARTED Dagster runs first: a dead worker holds a slot.
- **The durable path stays a deployment's own choice.** `cortexBff.answerPath` is unset in every shipped values file.
- **Drills need an as-of reader.** The chart selects none (`userDeployments.dag-tools.broker.asOf.readers`). Selecting one is the deployment's decision, and it applies to every asset of that type.

**Known issues at 0.4.97:**
- **The two version rows of the sample refuse** (`fin_flow_version_amount`, `fin_flow_version_difference`, carried from 0.4.95) until their dataset, `ev_versions`, exists and a reader is granted it.
- **A question with no route from a seeded panel, or from a pick of an askable measure, stores no card** (`seed_panel_unroutable`, `askable_pick_unroutable`; carried from 0.4.96).
- **The suspended `opened_task` calls left before 0.4.96 are not cleared** (carried from 0.4.96).
- **A stopped question is shown to the person as a timeout they can retry** (carried from 0.4.95).
- **A decided task cannot be read back through cortex-bff** (carried from 0.4.95).
- **One word of a safety label shorter than 8 letters finds nothing** (#674). The safety provider answers one word of a label only from 8 letters, so the one-word rule has no effect on its things for a shorter word.
- **`IAGENT_ROUTING_LOOKUP_REUSE_S` stays off until #640 is fixed** (#660): until then two providers answer a swallowed failure as an empty `ok`, which would be kept.
- **Questions asking which tables an asset uses are still misrouted** (carried from 0.4.93).
- **Short-lived tokens** (carried from 0.4.93): the UI's full-page sign-in drops a typed question when the issuer gives the UI's client no refresh token.
- **No card draws the fault walk's `tools` or `ipd_items`** (carried from 0.4.94).
- **Neo4j does not hold the manual's references between documents** (carried from 0.4.95), so engine E cannot follow them. The fault walk's declared queries can.

**Closed since 0.4.96's known issues:**
- **A short name matches a longer label when it picks out one thing** (#674). One whole word of a label names that thing when it picks out exactly one of the things the person can see; when it picks out more than one, or a provider cut its list short, the person is asked which.

**After the roll:**
- **The engines' registrations.** Read back the engines in Restate's deployment list, with the approval every Restate read needs. #656 seals that every registration call in both restate-init Jobs sends `force`.
- **The cortex image.** The frontend pod's image digest is `d2510f00`.
- **Each engine's baseline, and the routing baseline** (#622, #661, #674). Engines F, W, DA and C now record their model calls with token counts: read one trace of each.
- **One new answer's body carries `resolved_intent.settings`** (#669). An answer stored before the roll has none, and cortex reads that as absent.
- **One answer on the durable path, if the deployment selects it:** a finished answer, and a card that names its cause when one fails.
- **One finance drill, if an as-of reader was selected.**
- **Dagster's terminate ends the engine's run** (#607, #619): still not measured.

**The changes:**

- **Electric's role confined to the projections database in pg_hba** (saf; the architect's order after the Electric exposure fix). **Chart change:** new `postgresql.electricHba.enabled` (default off; off renders the same StatefulSet as before). On: a ConfigMap `<release>-postgresql-hba` with `pg_hba.conf`; its rules admit `electric.db.role` on the projections database only (the normal line and the `replication` line both refuse it elsewhere, plus the local socket), and every other role keeps the assumed image default lines. Library image: mounted read-only and named by `-c hba_file=`. Bitnami (the chart default style): mounted in `/bitnami/postgresql/conf`, where its scripts are documented to copy a custom pg_hba from (inferred, not measured); its default lines are inferred too, so the render REFUSES until `postgresql.electricHba.bitnamiDefaultsConfirmed` is set after a live read of `pg_hba_file_rules`, and `postgresql.electricHba.defaultLines` takes the rows read when they differ. Also refuses unless `electric.enabled`, `electric.db.enabled` and the in-cluster Postgres are on. The pg_hba file is read at server start, so turning it on restarts Postgres once. Seals: `tests/test_postgres_electric_hba_chart.py` (a first-match matcher over the whole grid of connection kind, database, user and address, both image styles). `scripts/values-every-workload.yaml` carries the flag (and `electric.db.enabled`), adding no pod.

- **engine-lg's checkpoints can live in their own database, one Electric's login cannot connect to** (saf; the architect, 2026-11-26: "Separating the checkpoints from the human tasks: accepted"). **Chart change, off by default:** `graphHost.checkpointsDatabase.enabled` adds a hook Job (post-install,post-upgrade, weight -4) that creates `iagent_checkpoints` owned by the chart's pg user and revokes CONNECT from PUBLIC, and `GRAPH_HOST_POSTGRES_DSN` then names it instead of the shared projections database. **It is a control only alongside Electric's own role:** the render refuses unless `electric.enabled` and `electric.db.enabled` are on, because with them off Electric logs in as the main user, who owns the database. A deployment that leaves it off keeps the checkpoints in the projections database. The new database starts empty: in-flight checkpoints (start empty, or copy the tables inside the window) are Chris's decision, and the old tables stay until one graph has resumed. The 2026-11-26 census found no transaction, join, trigger or foreign key shared between the checkpoint tables and the human-task tables, which supersedes the co-location ruling at `values.yaml` for deployments that turn this on.

- **Dagster's database and the LangGraph checkpoint URI can move out of the projections database; this does NOT by itself keep Electric's replication role from engine-lg's checkpoints** (saf; step 4 of the sync-service exposure plan). New switch `databaseSplit.enabled` (default false; renders nothing and changes nothing when off; requires `electric.enabled`). When on, a post-install/post-upgrade hook Job creates `databaseSplit.databases.dagster` and `.checkpoints` if absent and revokes PUBLIC connect on them, and Dagster (webserver, daemon, user code, the supervisor, user deployments) and the LangGraph checkpoint URI name those databases. The checkpoint URI is read only by Engine B, which is disabled; engine-lg's checkpoints stay in the projections database under this switch, which does not cover them. They are covered by the separate `graphHost.checkpointsDatabase` switch (#582), which is a control only alongside Electric's own role (`electric.db.enabled`). The new databases start empty: Dagster run history restarts, and the old tables must be dropped or moved from the projections database (a data move, awaiting a ruling). Not in the ruled 0.4.92 list; rides the release after unless ruled.

- **The chart ships no default for a Postgres password; an unset one stops the render and names itself** (saf; the second PR of the credential-default ruling, stacked on the client-secrets PR). **Chart change: three values emptied.** `postgresql.auth.password`, `postgresql.auth.postgresPassword` and `externalPostgresql.password` are `""` in `values.yaml` and `values-sandbox.yaml`. Every template read now goes through two helpers: `pgAuthPassword` (the application password, `required`, naming `postgresql.auth.password`) and `pgSuperPassword` (the superuser password, `required`, naming `postgresql.auth.postgresPassword`). **The superuser password does not fall back to the application password**: an unset superuser key stops the render, and never hands the `postgres` role the application password in the `db-init` and `electric-role` hooks, which connect as that role. `externalPostgresql.password` is required when `postgresql.enabled` is false. The three keys leave the class seal's pending list, and `postgresql.auth.password` and `postgresql.auth.postgresPassword` join the render overlay (`scripts/values-render-placeholders.yaml`). The retired literals are added to the hash seal by (length, sha8). **Upgrade note:** a deployment on an existing database sets `postgresql.auth.password` and `postgresql.auth.postgresPassword` to the passwords its roles already have, because the chart changes no role's password inside the database. A deployment that relied on the base `values.yaml` now refuses at render until the key is set in its own values; the render names the key. **An external Postgres needs no `postgresql.auth.*` key.** With `postgresql.enabled=false` only `externalPostgresql.password` is required. The `db-init` hook (non-bitnami branch), Electric's two superuser hooks (`grant-replication`, `electric-role`) and the `database-split` and `checkpoints-database` hooks take their user and password as a PAIR from the helpers `pgInitUser`/`pgInitPassword` and `pgAdminUser`/`pgAdminPassword`. If `postgresql.auth.password` is set, `db-init` keeps the pair it always had (`auth.username`, `auth.password`), and the superuser hooks keep `postgres` with `auth.postgresPassword` (bitnami style) or `auth.password`, so a deployment that followed the old comment renders unchanged; if not, all of them use `externalPostgresql.username` with `externalPostgresql.password`. Granting REPLICATION needs a superuser at the remote database, so that last case can still fail at run time if the external user is not one. The bundled database is unchanged: both `auth` keys stay required, with no fallback. **An application password must be letters and digits only**: `pgUri` and the five `$(BPMN_POSTGRES_PASSWORD)` DSNs do not encode it, so an `@`, `/`, `#` or `%` renders and then fails at connect. `tests/test_hop2_projector_apply.py` skips when `PROBE_PG_DSN` is unset instead of defaulting it.

- **Every engine records its model calls with token counts, and refuses a prompt over a ceiling** (74; the architect's order, via Chris, 2026-11-30: "Every engine records its model calls in Langfuse with token counts, as engine O and A do … The prompt ceiling then covers every engine, F first"). No chart change. Engines F, W, DA and C recorded nothing of their calls. Engine O's recorder and engine E's ceiling are shared modules now (`agent_fleet/utils/`), used by all seven engines; a call's text is recorded by engine O only, as before. A failed agent call's record holds the error's type and no longer its message. **New settings:** `ENGINE_F_PROMPT_CEILING_CHARS`, and the same for `W`, `A`, `DA`, `C` and `O`, beside engine E's (default 120000 characters each; a bad value stops the engine at start-up). A prompt over it is not sent. Engine F shows the answer as text with the cause in front and answers `X-Presentation-Path: prompt-over-ceiling`; W, A, DA and E answer with the refusal `prompt_over_ceiling`; C's run answers FAILED; O's call sites keep their own failure answers. Re-run each engine's baseline after the roll.

- **The policy overlay delivers dataset contracts, on opt-in** (fin; the architect's order, 2026-12-01). **Chart change:** new `policyOverlay.deliversContracts` (default `false`) renders the rows marked `when: deliversContracts`: `contracts` (`DATASET_CONTRACT_DIR`) on engine-fin and cortex-bff, and `fin_calendar` on cortex-bff. With it false, nothing renders and every pod reads the image's contracts, as today. With it true, the repo at `ref` must carry `contracts/` and cortex-bff's `fin_calendar/`, or the init step refuses (the rows are required). A delivered directory REPLACES the image's (Lane 1, 2026-12-02); the only fallback is `DATASET_CONTRACT_DIR` unset, and a set variable naming a missing or empty directory refuses. A row's `when:` key is checked: an unknown key fails the render. No change where the overlay is off (the sandbox).

- **A program that needs a credential and finds it unset or blank refuses, naming the variable and never a value** (74, #628; the credential-default ruling, after #611). **No chart change:** every chart workload that reads one of these variables is already given it by the chart. **Before the roll:** a deployment whose values leave one of them unset used to run on a built-in value, and now refuses to start; a blank value is refused too. Two programs keep a softer contract: Dagster's workflow-model factory loads its code location with no dynamic jobs and a warning, and the answer-artifact writer stays best-effort and logs why. Whoever runs the two probe scripts or the example compose file now sets the variables first.

- **Engine O's routing calls get three settings, each off unless a deployment sets it** (74; Chris, through the architect, 2026-12-03). **Chart change: comments only** in `values.yaml` beside the routing-effort settings; nothing is set, so requests are byte-identical to 0.4.96's. `IAGENT_ROUTING_EFFORT_INTENT` (`low`) puts reasoning effort on intent, as the subject, verb and slots calls already allow. `IAGENT_ROUTING_LOOKUP_REUSE_S` (seconds, 60 at most) keeps a name-lookup reply in memory so the slots step reuses the subject step's lookup; it is kept only for the same verified person, token hash, domains, question, name and provider, and only an answer is kept. `IAGENT_ROUTING_SKIP_KNOWN_SLOT` (`1`) skips the slots model call when the verb has one spoken slot and this ask heard exactly one name, of the slot's kind. **Before switching one on:** a re-run against the routing baseline, and Chris's approval of the values change. `IAGENT_ROUTING_LOOKUP_REUSE_S` stays off until #640 is fixed: until then two providers answer a swallowed failure as an empty `ok`, which would be kept.

- **With an external Postgres, the domain broker connects where the rest of the chart does** (saf; the follow-up to #606). **Chart change, external Postgres only:** when `postgresql.enabled` is false and the per-key `domainBroker.pgHost`, `pgPort`, `pgUser` and `pgDatabase` overrides are unset, the broker's host, port, user and database now come from `externalPostgresql.host`, `port`, `username` and `database`, through the same helpers as every other Postgres client in the chart. Before, they fell back to the bundled database's service name, port 5432 and `iagent`, so an external deployment had to set all four overrides by hand. With `postgresql.enabled` true, the broker renders as before, and a set override still wins. The new chart tests render the broker on an external and on the bundled database, pin the four values each way, and check that a set override still wins.

- **Engine O's subject call may start beside the intent call, off unless a deployment sets it** (74, #662; Chris, 2026-12-03: "intent and subject sent together"). **Chart change: a comment only** in `values.yaml` beside the routing settings; nothing is set, so requests are byte-identical to 0.4.96's. `IAGENT_ROUTING_SUBJECT_WITH_INTENT` (`1`) makes `/route_intent` start the subject step, as the same person, beside the intent call; `/resolve` uses that early reply only when its own model request would be the same one, for the same verified person, token hash, domains and question, and otherwise asks the model as today. It is for a model host that answers requests concurrently; on one that takes a call at a time it saves nothing. **Costs when on:** a wasted model call on a conversational question or when the class lists differ, a call outside the one-`/resolve`-per-process wait, the class search and permission checks run twice, and the early call recorded under the `/route_intent` trace; the store is per process (64 entries), so a second replica is a miss. **Before switching it on:** perf's off-then-on run on a concurrent host, and Chris's approval of the values change.

- **Engine O reads a confidence the model wrote in words or with stray spaces; one it cannot read stands at 0.5, is marked, logged, and never seeds a step** (74; the architect, 2026-12-03 and 2026-12-04). **No chart change and no setting: always on.** `0. nine`, `zero point nine`, `0 . 9 5` and a quoted `"0,9"` are read as numbers, where before a verb fell to 0.0 and lost its operation, and a confidence with no digits made engine O answer 502. A value that still cannot be read, or lies outside [0, 1], becomes 0.5. Its reply carries `confidence_unread: true` (a new field on `/route_intent`, `/fill_slots`, `/classify_predicate` and `/classify_legacy_table`; inside `provenance` on `/resolve`; on the decision of `/route_and_plan`), and engine O logs one WARNING. The seeding core refuses a marked subject or verb at any floor; nothing calls it yet. No model call is added.

- **One whole word of a label names a thing when it picks out exactly one of the things the person can see; when it picks out more than one, or a provider cut its list short, the person is asked which** (Lane 1; the architect, via Chris, 2026-12-03: "A number is not a word." and "Where a list was cut short, a one-word match is not treated as unique and the person is asked. Add the 'list was cut' field."). **No chart change and no setting: always on.** The step runs in the ontology service's decide, only when the specificity gate refused every candidate, and counts everything the providers returned. A unique match is reported as `unique_word`, never `exact`. Only spaces split a label, and punctuation at either end of a word (and a possessive 's) is trimmed, so "Revenue, Q3" carries "revenue"; the kind word and any word with a digit in it never match by this step. Planning, the graph engine and the catalog wrapper now set `truncated` on `/resolve_instance` when they cut their list; a one-word match in a domain whose list was cut asks the person, the ask carries `instance_list_truncated: true`, and `/fill_slots` does not bind the slot from it. Whole-name matches are unchanged. The catalog's scores are unchanged too: a label that ends with the word scores 0.9 (unless the word is a descriptor such as "pipeline"), and any other label falls to a similarity ratio that is usually under its 0.7 floor. When the floor drops a label that carries the word, the catalog now reports its list cut, so the person is asked. The safety provider answers one word of a label only when the word is at least 8 characters long; it then returns every label that carries the word, so the rule applies. For a shorter word it finds nothing, so the rule has no effect on its things.

- **Each finished answer records the settings it ran with, where each came from, and which were defaults** (Lane 1, #669, written at the cut; the architect approved step 1's server side: "serve each measure's parameter declarations with labels, and record which values were defaults"). No chart change and no setting. A new response field, `resolved_intent.settings` on `GET /answers/{id}/body`, holds one entry per accepted parameter and one per default used: `{param: {value, source, kind, label?, value_label?, referent?}}`. A new source, `default`, is recorded there only; defaults never enter `params`, `accepted_slots` or `bound_slot_sources`, which the next hop binds. A label comes only from a declaration, never from the parameter's name, and `value_label` only from a label the path already knows or the declaration's own `value_labels`. No engine declares labels yet (fin's #671 does, for finance). `slot_resolution` keeps its shape; on the direct path it is now an object instead of the string `"{}"`. Upgrade note: none. An answer stored before the roll has no `settings`, and cortex reads that as absent.

- **The cortex pin moves to cortex-ui 0.4.8** (Lane 1; part of the 0.4.97 queue). The frontend digest moves `bd480331` → `d2510f00` (`b67a5130`, which contains 0.4.7's `0ce6b50e`). A failure card says its step and trace id on every kind of cause, not only a cause the server recorded about its own run, so #659's early cards carry their trace id. No value changes except the digest. Upgrade note: none; the frontend pod rolls to the new digest.

## 0.4.96 — 2026-12-04

**0.4.96 is 0.4.95 (`a951e7be`) plus the 20 merges below, `a951e7be..6592cae5`, merged by sha in this order.** The architect's order (2026-12-03, via Chris): "Sandbox rolls 0.4.96, not 0.4.95: cut it after #659 and #663", and later, "Merge #663 and #665 when clean, then cut 0.4.96."

| order | PR | merge | lane | what |
| --- | --- | --- | --- | --- |
| 1 | #653 | `8e326908` | Lane 1 | CHANGELOG: open 0.4.96 as not yet cut |
| 2 | #642 | `ec8fae69` | fin | A contract may declare extra keys its amounts are additive over |
| 3 | #641 | `9a12153b` | fin | A variance-candidates row reads one version of a versioned contract |
| 4 | #627 | `02b8002c` | 74 | Engine O checks the person who asks for a declared query, and each module the answer reads |
| 5 | #632 | `d2a20d30` | 74 | Declared queries: the select check, and its seal fails closed |
| 6 | #645 | `f7b216b7` | Lane 1 | A status read of a durable answer has a retry limit |
| 7 | #626 | `5ba267f9` | Lane 1 | restate-init registers an engine only after its rollout has completed |
| 8 | #651 | `c90f9e62` | Lane 1 | A list source that can't be read logs why |
| 9 | #644 | `30cccb5a` | Lane 1 | The door never leaves a waiter on a case |
| 10 | #657 | `a482f8db` | Lane 1 | Pin cortex-ui 0.4.7 for chart 0.4.96 |
| 11 | #649 | `84aa1470` | Lane 1 | A failed answer's card keeps the cause its stream sent |
| 12 | #650 | `87f11dbf` | Lane 1 | The stall bound holds in wall time when every read is failing |
| 13 | #648 | `c74ad91f` | Lane 1 | The route decision says what the router read as a name |
| 14 | #655 | `2b0af3a8` | fin | A candidates row that requires the version and defaults it is refused at load |
| 15 | #654 | `411cda48` | fin | A guide for bringing a real finance dataset, with a sample a test loads |
| 16 | #658 | `d8c21c72` | fin | Adding an engine: update the values example |
| 17 | #659 | `d2a6075e` | Lane 1 | Two early failures leave a card: the unread question and the failed launch |
| 18 | #664 | `4aebadde` | fin | The real-dataset guide says when each refusal comes, and tests it |
| 19 | #663 | `4aa4648a` | Lane 1 | The early cards are sealed: order, read timeout, trace id, owner |
| 20 | #665 | `6592cae5` | Lane 1 | The tracker says why Dagster refused a launch |

**Cortex in 0.4.96:** the chart pins cortex-ui 0.4.7, index digest `bd480331` (#657). It moves from 0.4.6 (`f5412de8`). What it adds is in the pin's bullet below.

**Not in 0.4.96** (open at the cut; each goes in a later release once it is approved and current):
- **For 0.4.97, in the architect's order:** #583, #582, #565, #606 (saf), #631 (fin), #628 and #622 (74); then #660, #662 and #661 (74) and #656 (Lane 1); then the one-word rule and the `slot_resolution` fix.
- **Held by the architect's order:** #630.
- **Drafts with no release named:** #514, #524, #639, #667. **Not current:** #503.

**Before the roll:**
- **A deployment that has not yet crossed 0.4.95** does that release's "Before the roll" first. Its topaz sync is a person's step, and runs before the roll (NP-BOREAL joins `program_members.yaml`, and `persona:ANALYST` is deleted).
- **A deployment's own declared-query verbs** must name, in every select, the variables that hold a module (`documents`), or they don't load (#627). Check the overlay before upgrading.
- **Re-run the fault walk against its baseline** before the roll (#627). The person check on a declared query is live from this roll. Nothing switches the module check on.
- **A deployment that may not create RBAC** sets `restateInit.waitForRollout: false` (#626). Otherwise the restate-init Job renders a ServiceAccount, a Role that may only `get` Deployments in the release namespace, and a RoleBinding.
- **The values diff.** Chris sees the diff against the live release, rendered from this release's tag, and approves it.
- **Every pod restarts.** The chart version moves, so every pod template changes, including the stateful pods. List STARTED Dagster runs first: a dead worker holds a slot.
- **The durable path stays a deployment's own choice.** `cortexBff.answerPath` is unset in every shipped values file.
- **Drills need an as-of reader.** The chart selects none (`userDeployments.dag-tools.broker.asOf.readers`). Selecting one is the deployment's decision, and it applies to every asset of that type.

**Known issues at 0.4.96:**
- **The two version rows of the sample refuse** (`fin_flow_version_amount`, `fin_flow_version_difference`, carried from 0.4.95) until their dataset, `ev_versions`, exists and a reader is granted it.
- **A question with no route from a seeded panel, or from a pick of an askable measure, stores no card** (`seed_panel_unroutable`, `askable_pick_unroutable`). #659 covers the two other early failures. These two are for the next release.
- **The suspended `opened_task` calls left before this release are not cleared.** #644 stops new ones.
- **A stopped question is shown to the person as a timeout they can retry** (carried from 0.4.95).
- **A decided task cannot be read back through cortex-bff** (carried from 0.4.95). A read of one task is not in 0.4.96.
- **A short name does not match a longer label** (carried from 0.4.95). It was ruled on 2026-12-03 and is for 0.4.97.
- **Questions asking which tables an asset uses are still misrouted** (carried from 0.4.93).
- **Short-lived tokens** (carried from 0.4.93): the UI's full-page sign-in drops a typed question when the issuer gives the UI's client no refresh token.
- **No card draws the fault walk's `tools` or `ipd_items`** (carried from 0.4.94).
- **Neo4j does not hold the manual's references between documents** (carried from 0.4.95), so engine E cannot follow them. The fault walk's declared queries can.

**Closed since 0.4.95's known issues:**
- **restate-init no longer registers an engine's old pod during a chart upgrade** (#626). It waits for each engine's rollout, and registers again after engine-reregister.
- **On the durable path, with the supervisor down:** a stalled answer ends at about five minutes, not eight (#650). Its stored card names the cause (#649). The status reads the BFF gave up on stop retrying after three attempts (#645).
- **No new suspended `opened_task` call per ask** (#644).
- **An unread question and a failed launch each leave a card** (#659), and the tracker's log says why Dagster refused a launch (#665).

**After the roll:**
- **The engines' registrations.** Read back engine-a, engine-e, data-analyst, engine-w and the supervisor in Restate's deployment list, with the approval every Restate read needs. Each is now registered from its new pod by `restate-init-final` (#626). Engine W and the supervisor have new handler definitions (#644, #645).
- **The cortex image.** The frontend pod's image digest is `bd480331`.
- **One answer on the durable path, if the deployment selects it:** a finished answer, and a card that names its cause when one fails.
- **One finance drill, if an as-of reader was selected.**
- **Dagster's terminate ends the engine's run** (#607, #619): still not measured.

**The changes:**

- **Engine O checks the person who asks for a declared query, and, with the fleet flag on, each module the answer reads** (74, #627 and #632, with gov; the architect's order, 2026-12-01). **Chart change:** `files/policy/gateway_delegates.yaml` gains one `door: engine-o` row, `svc:case-runner` on `declared_query`, the same row as the policy file. `/declared_query` answers only a verified caller (401 otherwise). The person it binds must hold `can_invoke` on the verb's declared capability, asked on every call with `ENABLE_AGENTIC_AUTH` on or off (403 otherwise). With the flag on, each data module a row reads is asked `can_read` once, and one the person may not read refuses the whole answer (403, and the module is not named). A directory outage at either check is a 503. The case runner, calling over its own credential, states the person (`on_behalf_of`); the row above is what lets engine O check that person. **Every select of a declared-query verb now names the variables that hold a module (`documents`), and a select without them does not load:** a deployment's own overlay verbs need the field before upgrading. **Before the roll that carries this,** re-run the fault walk against its baseline; the person check is live from that roll, and nothing switches the module check on.
- **A contract may declare extra keys its amounts are additive over; the built-ins sum over them** (fin; the architect's order, 2026-12-02). No chart change, no wire change. A `roles` contract whose key holds a column that is not a hierarchy level, the period or the version column (a cost element, say) is accepted when that column is required, `nullable: false`, a string, and listed in `additive_over` on each of planned, earned and actual; one that is not is refused at boot, naming the amount column and the key. The state read sums planned, earned and actual over the extra keys to one row per (hierarchy path, period) before any measure sees them, exactly (decimal addition, rounded once); the budget is never summed over them, and a package whose budget differs between its rows is refused as `not_determined_by`. A drill and its row counts open to the finer rows. A contract with no `roles` key is unchanged.
- **A variance-candidates row may read a versioned contract when it names its version** (fin; the architect's ruling, 2026-12-02). No chart change. The row reads ONE version: it lists `version` in `inputs.params` (spoken, required) or declares `default_version` (optional, defaulted), as a built-in does, and a versioned contract with a row that names neither is refused at load. The answer carries `version` and `version_source`, and its address includes the version. `version_a`/`version_b` stay refused: comparing versions is the compare row's and the walk's job. Over a `roles` contract with extra keys, planned, earned and actual are summed over them and a candidate opens to the finer rows; an amount not declared `additive_over` an extra key is refused at load, and so is a row that names `budget` and `estimate`.
- **When Dagster refuses to start an answer, the logs now say why** (Lane 1). No chart change. The run tracker threw away Dagster's reason, and Restate sent the empty result back as an empty reply, so the BFF logged "Expecting value: line 1 column 1", which pointed at the BFF. The tracker now logs one warning with the refusal's type and its reason. A config refusal logs only the error's kind, never its message or field path (Dagster quotes the value, and the config carries the person's question and email); any other reason is logged with every value from the run config removed (including its escaped and nested forms); it is cut to 300 characters and never includes the stack, a run config that cannot be read (not JSON, or nested past 64 levels) withholds the reason, and the logging cannot fail the launch, and the BFF logs "Dagster refused the launch" in place of the decode error. The launch request also asks for the message of a not-found refusal. The answer still fails with the same card as before. **The restate_analyst image must roll for the warning to appear.**
- **A status read of a durable answer has a retry limit** (Lane 1). No chart change. The supervisor's `snapshot` handler now declares an invocation retry policy: three attempts, 200 ms doubling to at most 1 s, then the invocation is killed, never paused. Before, when the supervisor was down, the BFF gave up on each poll but Restate kept that invocation and retried it without limit, and the open ones piled up. A poll is repeated by its caller and writes nothing, so a killed one loses nothing. `run`, `reserve`, `release` and `withdraw` declare no policy, so `run` still replays after a restart. **The supervisor must be registered again with Restate for this to take effect** (the policy travels in discovery, protocol version 4, which the SDK serves only to a Restate that asks for it).
- **restate-init registers an engine only after that engine's rollout has completed** (Lane 1). **Chart change:** on the 0.4.94 roll (revision 246) the hook registered engines A and E from OLD pods, because Helm does not wait for rollouts before a post-upgrade hook and the old pod answered `/health` and Restate's discovery; the new service definitions were not in effect until a hand re-registration. The Job's init container now runs `files/restate-init/wait-rollout.sh` for each engine it registers (engine-a, engine-e, data-analyst, engine-w, supervisor, each under its `enabled` flag) before the `/health` waits, with the semantics of `kubectl rollout status`: observed generation current, updated, total and available replicas all equal to the desired count. It reads the Deployment from the in-cluster API, so the chart renders a ServiceAccount, a Role (`get` on `deployments` in the release namespace only), a RoleBinding and a ConfigMap holding the script. **Upgrade note:** a deployment that may not create RBAC sets `restateInit.waitForRollout: false`; the Job then renders exactly as before. The wait has no timeout of its own: Helm's `--timeout` bounds the hook. **Second registration:** engine-reregister restarts the engine pods after restate-init, so Restate held registrations made against pods that were then replaced. When engine-reregister renders and `restateInit.waitForRollout` is true, the same Job renders again as `<release>-restate-init-final` at hook weight `primeSubstrate.hook.weight + 15`, above engine-reregister's, and registers the engines once they have rolled. The Job body is one template rendered twice. No values change; a deployment with `waitForRollout: false` or without engine-reregister renders no second Job.
- **The door no longer leaves a waiter on a case** (Lane 1). The acceptance door asked an open case for its task id with a call that waits (`opened_task`); a case that never resolved it left that call suspended for ever after the door's own timeout, one more per ask. The door now polls the new non-waiting `opened_task_now` within `ACCEPTANCE_TASK_WAIT_S` (pause `ACCEPTANCE_TASK_POLL_S`, default 0.5 s) and, if the case has answered nothing, takes the one open task the human-task register holds for that case (none or several: the card carries no id, as before). No chart values change. **Engine W must be re-registered** for the new handler.
- **The cortex pin moves to cortex-ui 0.4.7** (Lane 1; the architect's order, 2026-12-03). The frontend digest moves `f5412de8` → `bd480331` (`0ce6b50e`, which contains 0.4.6's `f5069770`). A failure card says the recorded cause, and no longer "the engine did not answer" for a cause that names no endpoint. A warning names its data module beside its label. The waiting line says the served stall bound when the server sends one. No value changes except the digest. Upgrade note: none; the frontend pod rolls to the new digest. #649 must not roll without this pin.
- **A failed answer's card keeps the cause its stream sent** (Lane 1). No chart change. The answer stream sent a `cause` in its `pipeline_error` but wrote none onto the artifact, so a card reloaded after a stall, a failed run, a full queue, a restarted wait or a payload error said no cause was recorded. The stream now records the same cause and message on the artifact (with the step, trace id and seconds waited where it has them); a more exact cause written earlier is kept. **Deploy order:** cortex-ui 0.4.6 draws any named cause with no `status_code` as "the engine did not answer", which is wrong for a full queue, a restarted wait or a failed run. Roll this with, or after, a cortex-ui release that reads these causes.
- **The stall bound holds in wall time when every read is failing, and the answer says what it is** (Lane 1). No chart change, no new setting. A durable answer's poll read now has its own 5 s timeout (the calls that change something, and the fresh payload read, keep 30 s), and a failed read is remembered for 0.2 s, so the four reads of one tick make one. With every read failing, the 300 s bound was first seen passed at 390 s and the failure card went out at 480 s; it now goes out within about 310 s. After a stall whose last read failed, the run's own card is not asked for (that read could only wait out its timeout), and the stall card is sent. **For the UI's author:** the `answer_timing` event now carries `stall_ms`, the milliseconds without movement after which the run is ended, or null when none applies (the Dagster path). It is always present; `deadline_ms` is unchanged. **Upgrade note:** an old cortex ignores the new key.
- **The route decision says what the router read as a name, and how the match ended** (Lane 1). No chart change; additive. `about` on the route decision, on both the matched and the fallback arm, gains `extracted_identifier` (the text the model took as a name), `instance_match` (`exact`, `fuzzy`, `mixed`, `not_specific`, `empty` and the other values engine O reports) and `instance_detail` (as engine O gave it, except that when the resolver registry could not be read it is one fixed sentence, and the record keeps the detail), each `null` when nothing was recorded, which is not the same as `empty` (the resolver asked and found nothing). A pre-resolved route calls no resolver and carries `null` for all three. `about.instance_identifier` is still the resolved id and means what it did. The three are display and measurement only: no routing, fallback or authorization decision reads them. The same three keys ride on the `subtask_routing_decision` record as `subject_extracted_identifier`, `subject_instance_match` and `subject_instance_detail`.
- **A variance-candidates row that requires the version and defaults it is refused at load** (fin; agreed with gov in the review of #641). No chart change, no wire change. A row that declared `version: {required: true}` and `default_version` loaded, and the default won. Remove one of the two; no shipped row declares both. Four tests gov asked for in that review come with it.
- **A question that could not be read, and an answer that could not be started, each leave a card** (Lane 1; the architect's order, 2026-12-03). No chart change. Both failures ended the stream with an error and stored nothing, so a reload showed an empty turn. Each now sends the failure card before the stream ends, and stores one failed artifact whose `failure_cause` holds the sentence the stream sent: `route_intent_failed` with `where: route_intent`, and `dagster_launch_failed` with `where: launch` (the same name on the durable path). `trace_id` is there when the turn has one, and `endpoint` only when the route call got no response at all. The two sentences changed: "The question could not be read, so no answer was started. Ask it again." and "The answer could not be started. Ask it again." `seed_panel_unroutable` and `askable_pick_unroutable` still store no artifact; they are listed for the next release.

## 0.4.95 — 2026-12-03

**0.4.95 is 0.4.94 (`8c63f83a`) plus the 25 merges below, `8c63f83a..e314b660`, merged by sha in this order.** The architect's order (2026-12-03, via Chris): "Cut 0.4.95 when the first three bullets are in. Don't wait for the rest; they go in 0.4.96." The three bullets are #638, #624, and fin's #629, #633 and #634 with their follow-ups.

| order | PR | merge | lane | what |
| --- | --- | --- | --- | --- |
| 1 | #618 | `f17981a9` | Lane 1 | CHANGELOG: open 0.4.95 as not yet cut |
| 2 | #609 | `acd04c70` | fin | A program declares its variance selection; the engine ranks and never chooses |
| 3 | #616 | `fd8ca4c9` | fin | fin: the two-program seal loads every flow row of both directories |
| 4 | #515 | `9f72c65d` | 74 | A declared measure param is required when its row says so: a bare question asks which program |
| 5 | #601 | `0ba51406` | fin | A ranked driver opens to the rows its amount was computed from |
| 6 | #613 | `d2e3acc0` | Lane 1 | The walk's warnings say what they hold, and an unlabelled module keeps its warning |
| 7 | #611 | `25d0f1d6` | 74 | The BFF and the projector take their store credentials from configuration, or refuse to start |
| 8 | #587 | `fc441602` | Lane 1 | Retire the ANALYST persona: policy/personas.yaml no longer lists it |
| 9 | #619 | `20dad632` | 74 | A stalled read does not restart an engine run; a run still starting at its ceiling is stopped |
| 10 | #610 | `8d5993d4` | fin | A series point and a walk's two totals open to their rows |
| 11 | #623 | `56a466af` | fin | Refuse a series key the engine writes on a row itself, and cover a point whose period holds no rows (fin) |
| 12 | #621 | `098abc29` | Lane 1 | The 0.4.94 upgrade note leads with the keys it makes required |
| 13 | #562 | `74b48f66` | fin | The suite advisory's log names every skip, failures last: -rfE becomes -rsEf |
| 14 | #625 | `62b4f52c` | Lane 1 | The projector carries the drill keys and the suggested sentence |
| 15 | #638 | `f0bbc7da` | Lane 1 | A leading kind word is dropped from the instance name |
| 16 | #624 | `6aaa494c` | fin | Every flow function has a sample row, and a versioned sample dataset ships |
| 17 | #629 | `e76a1e77` | fin | A dataset contract maps the standard roles to its own columns |
| 18 | #633 | `35217305` | fin | A variance candidate opens to its rows |
| 19 | #647 | `8a31897b` | Lane 1 | A test's person outlives the suite |
| 20 | #643 | `0b80e47b` | fin | cortex-bff ships openpyxl and python-docx: the askable list and the menu load |
| 21 | #634 | `9a884337` | fin | The ranking serves its remainder as one row |
| 22 | #635 | `4b5dd59f` | fin | What gov's #629 approval asked to follow: two tests, two checklist lines |
| 23 | #636 | `2123f82c` | fin | What gov's #633 approval asked to follow: four drill tests, one sentence |
| 24 | #637 | `4a27c192` | fin | What gov's #634 approval asked to follow: two remainder tests |
| 25 | #646 | `e314b660` | Lane 1 | Pin cortex-ui 0.4.6 for chart 0.4.95 |

**Cortex in 0.4.95:** the chart pins cortex-ui `f5069770`, which is cortex release `cortex-ui-0.4.6` (index digest `f5412de8`). It moves from `15666695` (`cortex-ui-0.4.5`, `fb41d2c2`). What it adds is in the pin's bullet below.

**Not in 0.4.95** (open at the cut; each goes in a later release once it is approved and current):
- **Next to merge, for 0.4.96:** #642 and then #641 (fin, a contract's extra keys; a candidates row names its version), #627 and #632 (74, declared queries), #645 (Lane 1, a retry limit on a durable answer's status reads) and #626 (Lane 1, restate-init waits for the rollout).
- **For 0.4.96, in their own order:** #644, #648, #649, #650 and #651 (Lane 1). #649 rolls with, or after, a cortex release that contains cortex-ui #68. #650 merges after #645.
- **Held for 0.4.96 by the architect's order:** #606, #583, #582, #565 (saf), #622, #628, #630 (74). #631 (fin) is a draft.
- **Drafts with no release named:** #514, #524, #639. **Not current:** #503.

**Before the roll:**
- **A deployment that has not yet crossed 0.4.94** must set that release's required keys first, or it stops rendering. They are in 0.4.94's "Before the roll".
- **Run the topaz sync first, then roll.** A person runs it. Two policy changes take effect only there: `policy/program_members.yaml` gains NP-BOREAL (#624), and `persona:ANALYST` is deleted (#587).
- **An overlay that still grants ANALYST must drop it before the roll** (#587). Otherwise the seed CronJob exits 2 and applies nothing.
- **A release that gives cortex-bff its document-store keys outside the chart** must move them to `agentFleet.secrets` (#611). cortex-bff and the projector now refuse to start without their configuration, and name what is missing.
- **The values diff.** Chris sees the diff against the live release, rendered from this release's tag, and approves it.
- **Every pod restarts.** The chart version moves, so every pod template changes, including the stateful pods. List STARTED Dagster runs first: a dead worker holds a slot.
- **The order of cortex and the engines.** The same upgrade moves both, so for a short time an old frontend can meet a new engine-fin.
- **A drill opened before the roll goes stale.** A built-in's drill value served by 0.4.94 is answered 409 `drill_stale` (#629, #634), and the person asks again.
- **Drills need an as-of reader.** The chart selects none (`userDeployments.dag-tools.broker.asOf.readers`), and without one an answer says `drill_unavailable: as_of_unavailable`. Selecting one is the deployment's decision, and it applies to every asset of that type.
- **engine-fin registers four more verbs** (#624) and more slots (#629), so it re-registers at the roll, and the new finance rows reach the graph only at a prime. Prime, then roll, then read the edges.
- **The durable path stays a deployment's own choice.** `cortexBff.answerPath` is unset in every shipped values file.

**Known issues at 0.4.95:**
- **The two version rows of the sample refuse** (`fin_flow_version_amount`, `fin_flow_version_difference`, #624) until their dataset, `ev_versions`, exists and a reader is granted it. dag-tools materializes it in a later release, and this chart does not pin that release.
- **restate-init can register an engine's old pod during a chart upgrade.** #626 fixes it. Until then, register engines A, DA, E and W again after the roll and read them back.
- **On the durable path, with the supervisor down:** a stalled answer takes about eight minutes to end and not five (#650), its stored card names no cause (#649), and the reads the BFF gave up on keep retrying until the supervisor is back (#645).
- **A stopped question is shown to the person as a timeout they can retry.**
- **Each risk-assessment ask about a case that has not answered which task it opened leaves one more suspended `opened_task` call behind.** #644 stops that and clears none of the existing ones.
- **A decided task cannot be read back through cortex-bff.** Its lists hold open tasks only, by design. A read of one task is being written, for 0.4.96.
- **A short name does not match a longer label.** Ruled on 2026-12-03 and not built yet: one whole word of a label will name a thing when it picks out exactly one. An abbreviation of a kind word ("CA 1.1") stays refused.
- **Questions asking which tables an asset uses are still misrouted** (carried from 0.4.93).
- **Short-lived tokens** (carried from 0.4.93): the UI's full-page sign-in drops a typed question when the issuer gives the UI's client no refresh token.
- **No card draws the fault walk's `tools` or `ipd_items`** (carried from 0.4.94). `warnings` covers a module's required-safety section only, and since #613 a warning's `dmc` is null when its module has no label.
- **Neo4j does not hold the manual's references between documents,** so engine E cannot follow them. The fault walk's declared queries can, because they read Fuseki.

**Closed since 0.4.94's known issues:**
- **A refused drill's reason and limits, and the suggested sentence, now reach the card** (#625).
- **WATERFALL is drawn from the served menu block** (cortex 0.4.6).
- **A kind word before a name no longer stops the match** (#638): "production lot 9" and "control account 1.1" resolve again. They resolved in 0.4.93 and not in 0.4.94.
- **A decided task offers no options and names the decision made** (cortex 0.4.6).
- **The list of askable measures and the finance menu load again** (#643). The list was unreadable since 0.4.92.

**After the roll:**
- **Engines A, DA, E and W are registered again and read back.** Restate's deployment list is read with Chris's approval, as every Restate read needs.
- **The cortex image.** The frontend pod's image digest is `f5412de8`.
- **`GET /askable_measures` and `GET /menu_blocks`, as a person:** neither reports a source it could not read (#643).
- **One finance drill, if an as-of reader was selected.**
- **Dagster's terminate ends the engine's run** (#607, #619): still not measured.

**The changes:**

- **The ranking serves its remainder as one row** (fin). No chart change. Wire, breaking for a reader of `withheld_*`: `fin_variance_drivers` no longer puts `withheld_contributors`/`withheld_contribution` on each row; when `top_n` truncates it serves one last `node_kind: "other"` row (`All other`, no `rank`, no `entity_id`) with `members` and their summed contribution, and every ranked row carries `node_kind: "item"`; the other row and each member carry `row_count` and `drill` (the other row's drill names its members and opens their union). An answer that is not truncated has no other row. cortex's card already reads this shape. The ranking module is 2.0.0, so a drill value minted before is 409 `drill_stale`.

- **A variance candidate opens to its rows** (fin). No chart change. Wire: each candidate row of a variance-candidates answer carries `row_count` and, with an as-of, an opaque `drill`; the envelope carries `limits.max_rows` (and `drill_unavailable: "as_of_unavailable"` without an as-of). `fin_drill_rows` opens the rows of the candidate's category range (current, cumulative or each work package's latest) under its element; the drill is held to the selection the program declares when it comes back, so a changed selection makes an old drill stale (409). Amounts and order are unchanged; the answer's `artifact_id` now covers the new row keys, as every drillable shape's does, so it differs from 0.4.94's.
- **A dataset contract maps the standard roles to its own columns** (fin; the architect's order, 2026-12-01). No chart change, no wire change. A contract may declare `roles` (budget, planned, earned, actual, optionally program_name) naming its own columns, and engine-fin's built-ins, the state read and the drill read them by role instead of by the nine fixed names; a contract without `roles` reads as today. Where a dataset is configured, the built-ins' `window` slot now registers the labels of the calendar its contract names (with several calendars declared it registered none); without a dataset it registers the seed's periods, as before. A built-in drill value served before this release opens as stale (409 `drill_stale`): it carries no mapping, so the caller asks again.
- **A built-in reads one version of a versioned dataset** (fin). No chart change. Wire: a built-in answer over a dataset whose contract declares versions carries `version` and `version_source` and its provenance names the version; the built-in registers a `version` slot (mandatory, or optional with the row's `default_version`). Declared state rows (TCPI and VAC in the sample) take a mandatory `version` over a versioned dataset, and boot refuses one that lists none. Unversioned deployments are unchanged.
- **A program declares its variance selection; the engine ranks candidates and never chooses** (fin). **Chart change:** `policyOverlay.components.engine-fin` gains the row `{dir: fin_variance_selection, env: FIN_VARIANCE_SELECTION_OVERLAY_DIRS, optional: true}`, and the sandbox sets the variable to the sample standard selection. A new measure-row form (`render.shape: INSTANCES_BY_PROPERTY`, `value: {variances: {...}}`) lists every variance of a program ranked by size under the program's declared selection (`standard`, `count`, `named` or `threshold`); nothing is truncated or marked chosen, and a program with no declaration is refused `selection_not_declared`. **A private policy repo needs no directory unless it declares such a row.** Shape and rules: `docs/contracts/finance-overlays.md` section 9.
- **A declared measure param is required when its row says so, and a bare question asks which one** (74; the architect's order). No chart change. Whether a declared row's param must be named is now the row's own `inputs.params.<name>.required`, and no longer the name `program_id`; the registered slot and the route's 422 `needs_slots` read the same rule. A version, `period` or `basis` the row lists stays required whatever it declares. A param declared with anything but `required: true` or `required: false` is now refused at load, naming the row's file and the param. No shipped row changes behaviour.
- **A ranked driver opens to its rows: the drill read, phase 2** (fin). No chart change. Over the dataset, every ranked row of `fin_variance_drivers` now carries a `row_count` and an opaque `drill` value, and the answer carries `limits.max_rows`; `fin_drill_rows` and `POST /drill_rows/download` accept the value, with the same refusals as phase 1. The withheld tail does not open yet. On the seed the answer is unchanged. **Not deployed before cortex 0.4.5**: an earlier cortex prints the `drill` value as a column of the ranked table.
- **cortex-bff takes its document-store key pair from configuration, or refuses to start** (74; the architect's order, 2026-11-28). `gateway.py` held a literal default for `MINIO_ACCESS_KEY` and `MINIO_SECRET_KEY`; it holds none now, and a start without both is refused by name. The base `cortexBff.env` declares the two names empty, so they come from `minioBucketInit.accessKey` / `.secretKey`; a value of that name set in `agentFleet.secrets` or `agentFleet.env` is used instead, and one set in `cortexBff.env` wins over all of them. **Upgrade:** a release that gives cortex-bff the pair outside the chart (a Secret or ConfigMap edited by hand) must move it to `agentFleet.secrets`, because a container env beats `envFrom`. The sandbox renders as before. The projector is the same for its database: `apply_loop.py` held a literal `PROJECTOR_POSTGRES_DSN`, and a start without the DSN is now refused by name (the architect's order, 2026-11-30). The chart has always composed that DSN, so a chart deployment changes nothing; a projector run by hand must set it.
- **The ANALYST persona is retired** (Lane 1; the architect's order, via Chris). **Policy change, no chart values change.** `ANALYST` is removed from `policy/personas.yaml`. No group in this repo's policy grants it. Six tests that used it as a generic persona now use `DATA_ENGINEER`. Three docs that copied the persona list (`docs/architecture/personas-and-domains.md`, `docs/runbooks/README.md`, `docs/runbooks/rolling-a-service.md`) now point at the file. **Upgrade note:** (1) The next topaz_sync deletes the `persona:ANALYST` object: `persona` is a managed type and not ensure-only. (2) An overlay deployment that takes `personas.yaml` from the image (it is not in `policySource.overlayEnums`) and whose `groups.yaml` still grants `ANALYST` is refused at validation. The seed CronJob exits 2 with "grants persona 'ANALYST' which is not in personas.yaml", and nothing is applied. Remove the grant from the overlay before the roll. (3) cortex-ui's `usePersonaStore.newPersonas` test uses `ANALYST` as fixture data. It still passes, but it names a retired persona, so that is a cortex row.
- **An engine read that stalls after the headers does not restart the run, and a run still starting at its ceiling is stopped** (74; gov's notes on #607, ordered by the architect via Chris, 2026-11-30). No chart change, no new setting. A stalled read reached engine A as a connection error and started a second run; it ends the step now. Dagster refuses to stop a run between QUEUED and STARTED, so the BFF asks again every 5 s for 660 s (the wait lives in the BFF's process: a BFF that restarts drops it and the run goes on). A run that is already over is logged as a warning with its status and no longer as "NOT stopped"; one that is already being cancelled is logged as asked to stop, not confirmed. An agent's model call is no longer repeated by smolagents, which read a timeout whose digits held "429" as a rate limit, slept for minutes past the deadline and called again; a real 429 now fails the step and the run's own attempts repeat it. Read Dagster's stop after the roll: that it ends the engine's own run is not measured yet.
- **A series point and a walk's two totals open to their rows** (fin). No chart change. `walk.start` and `walk.end` each carry `row_count` and a `drill`; on a compare row the value adds `walk_end` (`start` is `version_b`, `end` is `version_a`) and pages that version's rows. A `render.series` entry on a dataset `MULTI_SERIES` row may declare `evidence` (`period`, `through` or `program`); its points then carry `row_count` and `drill`, and the answer carries `limits.max_rows`. A row that declares none is served as before. The sample rows `fin_ev_cumulative` and `fin_eac_trend` declare it. **Upgrade note:** none; a deployment's own series rows opt in by declaring `evidence`.
- **A series key the engine writes itself is refused at load** (fin; gov's note on #610). No chart change. A series key is a field of the row it is served on, beside the fields the engine writes: `period`, `inputs` and `evidence` on a dataset row, `period`, `scope_label`, `inputs` and `undefined` on a state row, and each key's `<key>_exact`. A row declaring one of those names as a key loaded, and one of the two values was lost. It is now refused naming the file and the key. No shipped row is affected. A test holds the list to the fields the served rows carry. A second test covers a drill value naming a period of the calendar the asset holds no rows for (422 after the read, on the page and the download), which nothing exercised.

- **Every flow function has a sample row, and a versioned sample dataset ships** (fin; the architect's order, 2026-12-01). No chart change. **Policy change:** `policy/program_members.yaml` gains the notional program NP-BOREAL (alice, erin), which takes effect at the topaz sync, before the roll. No reader grant on `ev_versions` ships: the grant sync refuses the whole grant file (exit 3) while one row names a dataset that is not in the directory, so that row is a PR of its own, merged after dag-tools has materialized the dataset and the catalog sync has given it a directory object. Four sample measure rows: `fin_flow_acwp_for_period` (a period, or through it), `fin_flow_version_amount` (one declared version), `fin_flow_version_difference` (two), `fin_waterfall_cost_variance` (the waterfall). The two version rows read `ev_versions` (`contracts/ev_versions.yaml`, 162 rows of `tests/fixtures/ev_versions/ev_versions.csv`), and refuse until that dataset and that grant exist; the URN they name is by analogy with `ev_fixture` and is confirmed when the broker registers it. The engine registers four more verbs, so it re-registers at the roll. A test now also refuses a reserved series key on the LAST series of a row (gov's N8 on #610).

- **The 0.4.94 upgrade note now leads with the keys that release makes required** (Lane 1; documentation only, nothing in the chart renders differently). It lists the 22 keys, says that a deployment upgrading across 0.4.94 stops rendering until they are set, and says that the upgrade itself rotates no credential. The copy of this file inside the published 0.4.94 chart keeps the earlier wording, because a pushed tag is never rewritten.
- **The list of askable measures and the menu load again: cortex-bff ships the two template libraries** (fin; the architect's order, via Chris). No chart change. cortex-bff reads both through engine-fin's own loader, which opens the CDRL export profiles' .xlsx and .docx templates at import. The image had neither `openpyxl` nor `python-docx`, so wherever `FIN_EXPORT_PROFILE_OVERLAY_DIRS` names a profile with a template, `GET /askable_measures` answered `unreadable: ExportProfileError` for both its sources and `GET /menu_blocks` served no placements. Both libraries are now main dependencies. The board export's split by engine makes the same import. Affected: the list since 0.4.92, the menu since 0.4.92. A test imports engine-fin with only what the image installs, under the sandbox's overlay directories. **Upgrade note:** none.

- **The cortex pin moves to cortex-ui 0.4.6** (Lane 1; the architect's order, 2026-12-03). The frontend digest moves `fb41d2c2` → `f5412de8` (`f5069770`, which contains 0.4.5's `15666695`). The finance cards open a drill panel, and a ranking shows its "other" row. WATERFALL is drawn from the served menu block. A question list that could not be read now says so, and no longer says that none is configured. A failure card says what failed in words. A decided task offers no options and names the decision made. No value changes except the digest. Upgrade note: none; the frontend pod rolls to the new digest.

## 0.4.94 — 2026-11-30

**REQUIRED KEYS: READ THIS BEFORE UPGRADING ACROSS 0.4.94.** A deployment that moves from any version before 0.4.94 to 0.4.94 or to any later version STOPS RENDERING until 22 credential keys are set in a values file kept out of git. The chart no longer ships a default for them (#586). The refusal is at render, before anything in the cluster moves, and it names the first unset key only, so set them all:

- `minioBucketInit.accessKey`, `minioBucketInit.secretKey`
- `neo4j.auth.password`; when `neo4j.enabled` is false, `externalNeo4j.password` in its place
- `fuseki.auth.adminPassword`
- `domainBroker.chPassword`, unless `domainBroker.enabled` is false
- `keycloak.auth.adminPassword`, unless `keycloak.enabled` is false
- sixteen under `keycloak.`: `caseRunnerClientSecret`, `costAgentClientSecret`, `dataAnalystClientSecret`, `docToolsClientSecret`, `docsAgentClientSecret`, `engineAClientSecret`, `engineDClientSecret`, `engineEClientSecret`, `engineOClientSecret`, `engineWClientSecret`, `financeAgentClientSecret`, `graphHostClientSecret`, `planningAgentClientSecret`, `reviewStarterClientSecret`, `safetyAgentClientSecret`, `supervisorClientSecret`

**Set each key to the value its store holds today.** A running deployment that relied on the defaults is using them, so its own live values are the ones to carry. A new value in the file does not change the store: reconcile never rotates a client secret in an existing realm, and a file that differs from its store locks that service out. Changing a credential is a separate piece of work.

**The upgrade itself rotates no credential.**

**0.4.94 is 0.4.93 (`44b59c14`) plus the 29 merges below, `44b59c14..ceeaf6b7`, merged by sha in this order.** The architect's order (2026-11-30, via Chris): "tag 0.4.94 on Chris's go with what's merged."

| order | PR | merge | lane | what |
| --- | --- | --- | --- | --- |
| 1 | #592 | `6f00c676` | Lane 1 | CHANGELOG: open 0.4.94 as not yet cut |
| 2 | #569 | `14743a38` | fin | A flow total reads one fiscal period, or cumulative through it, in calendar order |
| 3 | #584 | `98e01fc8` | Lane 1 | The waterfall card receives its fields: the WATERFALL projector row |
| 4 | #422 | `fbca0bfa` | perf | Durable answers wait in order behind an admission limit, with a bounded queue |
| 5 | #594 | `dd4e90ab` | 74 | A durable answer that stops moving ends in the failure card, within a bound |
| 6 | #506 | `21d19c50` | 74 | An instance name is the whole phrase the person gave; a refused match is recorded with why |
| 7 | #581 | `58e626e9` | Lane 1 | dag-tools moves from 0.17.0 to 0.20.0: pins, image digests, as-of set |
| 8 | #593 | `fc7c5076` | Lane 1 | The cortex pin moves to cortex-ui 0.4.3 for 0.4.94 |
| 9 | #595 | `37d2990b` | 74 | The answer stage says when it is waiting, and how long it will wait |
| 10 | #596 | `33e1b045` | 74 | The audit says when an ask failed; routing's inner limit is shorter than its outer |
| 11 | #576 | `7b21a517` | fin | Two built-in lookups: the declared calendar's periods, and a WBS element's children |
| 12 | #597 | `ae12f994` | Lane 1 | mem0 never calls its own model: record the 14 GB rule and seal it |
| 13 | #598 | `83d00d20` | Lane 1 | Importing a test module contacts no host and starts no tool |
| 14 | #599 | `3c5fc99e` | Lane 1 | Name the retired access key in the broker plan, not its value |
| 15 | #577 | `7154d98f` | fin | A declared dimension's values resolve for the members of their program (fin) |
| 16 | #600 | `daadf387` | 74 | An engine run ends with its caller: a retry limit, a deadline and a cancel |
| 17 | #603 | `45766ea4` | 74 | The drill's BFF routes: the page through the measure relay, the download through a new one |
| 18 | #604 | `205b4c3d` | fin | The built-ins read the calendar the dataset's contract names |
| 19 | #586 | `c6496fae` | saf | Chart: no default for a credential; an unset one stops the render and names itself |
| 20 | #602 | `3f2c8ddd` | fin | One engine build answers Program B and the sample (a seal, test only) |
| 21 | #590 | `c58420ca` | fin | An amount opens to the rows it was computed from: the drill read, phase 1 |
| 22 | #589 | `69462b93` | fin | A finance row may declare the waterfall over the walk's edges |
| 23 | #607 | `7f86224a` | 74 | An answer at its ceiling stops its Dagster run, and engine A does not restart a timed-out call |
| 24 | #608 | `14c5c1ce` | 74 | Engine E sends a bounded prompt, and a cancelled run stops inside the engine |
| 25 | #605 | `87fda2a2` | Lane 1 | The fault walk returns the tools and the parts list, over the regenerated MRAD fixture |
| 26 | #612 | `d4dc09c0` | Lane 1 | The cortex pin moves to cortex-ui 0.4.4 for 0.4.94 |
| 27 | #591 | `48fffda9` | fin | A built-in's row declares restatements of its own ranking (Q6) |
| 28 | #614 | `9d47d644` | Lane 1 | Cortex pin 0.4.4 -> 0.4.5, on the architect's word (2026-11-30, via Chris): the order naming 0.4.4 was written before cortex was asked to make the safety warning draw properly, and 0.4.5 is the result. |
| 29 | #615 | `ceeaf6b7` | Lane 1 | The fault walk's warnings ride on the four options |

**Cortex in 0.4.94:** the chart pins cortex-ui `15666695`, which is cortex release `cortex-ui-0.4.5` (index digest `fb41d2c2`). It moves from `e65409b` (`cortex-ui-0.4.2`, `9e1d6573`). It adds these:
- from 0.4.3 (`0ff8a4d`), the sign-in sentence on every card that meets a 401;
- from 0.4.4 (`08ac484`), the `waiting` stage (#595) labelled "Waiting to start", the elapsed time on the answers strip, and the "longer than usual" and "may be stuck" lines, drawn only for the limits the server serves;
- from 0.4.5, a red block above a case's options for the warnings they serve, `drill` drawn nowhere, and `row_count` labelled.
- **The pin moved from 0.4.4 to 0.4.5 on the architect's word** (2026-11-30, via Chris; #614). The order naming 0.4.4 was written before cortex was asked to make the safety warning draw properly, and 0.4.5 is the result.

**Not in 0.4.94** (open at the cut; each goes in a later release once it is approved and current):
- **Approved, and waiting for a turn to merge on the current master, which starts at this release's tag:** #587 (Lane 1, the ANALYST persona's retirement), #515 (74), #613 (Lane 1, the text of #605's `warnings`), #611 (74), and #609 and #601 (fin; they conflict with each other, and #601 must not deploy before cortex-ui 0.4.5, which this release pins).
- **Waiting for gov:** #616 (fin, a test file).
- **Approved, and held:** #606 (saf, the Postgres literals). By the architect's word of 2026-11-30 it goes in the first release after the 9 December take and merges only after the freeze release is tagged, because a deployment must have its current Postgres passwords in its secret file before that roll.
- **Conflict with #586, or not current:** #565, #582, #583 (saf), #562 (fin), #503 (Lane 1).
- **Drafts:** #514, #524, #610.

**Before the roll:**
- **Render first.** 22 keys have lost their default (#586). A deployment that has not set all of them in a values file kept out of git STOPS RENDERING, and the error names the first one unset. The list and a check that reads key names only are in that bullet.
- **The upgrade itself rotates no credential.** Reconcile never rotates a client secret in an existing realm.
- **The values diff.** Chris sees the diff against the live release, re-run on this cut's tree with the release's digests, and approves it.
- **Every pod restarts.** The chart version moves, so every pod template changes, including the stateful pods on the node that holds the stateful volumes. List STARTED Dagster runs first: a dead worker holds a slot.
- **List the running invocations of the four services of #600** (A, DA, E, W; a Restate read, which needs Chris's approval). One started on the old code keeps the old retry policy, and when the new code retries it, it ends at its next step with a 504 and no model call. The policy takes effect only when the upgrade's registration job re-registers the deployments; an image roll alone does not do it. The same holds for the five workflows' `abort_timeout` (#607).
- **Two new keys in the shared ConfigMap** (#596): `ROUTE_INTENT_TIMEOUT_S` (180) and `ROUTE_INTENT_MODEL_TIMEOUT_S` (150). The render refuses a pair in the wrong order. Overrides go in `agentFleet.env` only.
- **engine-fin can refuse to boot (new in 0.4.94).** When `FIN_DATASET_URN` is set and the contract named by `FIN_DATASET_CONTRACT` names a calendar (`period.calendar`) that no `fin_calendar` file declares, engine-fin stops at boot and names the contract and the calendar. Until now it read the only declared calendar instead. Before the roll, check that the contract's calendar is one of the `calendar_id`s under `FIN_CALENDAR_OVERLAY_DIRS`. (#604; sandbox's `ev_fixture` names `us_federal_fy26`, which is declared.)
- **Load each dataset contract file with the checker** (#569). A file that declares `period.column` without a declared, non-null `string` column of that name is refused, and engine-fin does not start on it.
- **dag-tools 0.17.0 to 0.20.0** (#581). A broker 403 is now a refusal and not an outage; a dlt asset-group config refuses an unknown key; `assets.list` has its own delegate route id.
- **A prime window.** Five new finance classes (`fin:Version`, `fin:FiscalPeriod`, `fin:FiscalCalendarPeriods`, `fin:HierarchyChildren`, `fin:DrillRowPage`) and three new verb files (`fin_calendar_periods`, `fin_hierarchy_children`, `fin_drill_rows`) reach the graph only at a prime. Prime, then roll, then read the edges.
- **The admission limit (#422) acts on the durable path only.** `cortexBff.answerPath` stays unset at this roll, so no answer uses it. The chart sets both limits from `supervisorService` (`answerLimit` and `queueMax`; sandbox has 2 and 4).
- **Engine O does not roll during a perf run.**
- **The fault walk's three new selects (#605).** Engines O and A both change. A deployment that delivers its own policy tree rolls both before it takes the new verb file, because the older engines refuse `added_later`. **Re-ingest the manual before relying on `warnings`:** a graph ingested before doc-tools #170 says `[]`, which reads as "none".

**Known issues at 0.4.94:**
- **Questions asking which tables an asset uses are still misrouted** (carried from 0.4.93).
- **Short-lived tokens** (carried from 0.4.93): the UI's full-page sign-in drops a typed question when the issuer gives the UI's client no refresh token, and whether the issuer exchanges an expired held token is not measured.
- **A refused drill's reason and limits do not reach the card.** The flow projector's field list has no `limits` or `drill_unavailable`, and the ranking projector's has no `explanations` or `explanations_withheld` (#591). Lane 1 widens both in a later release.
- **The WATERFALL card is not on cortex's menu.** The engine serves the shape (#589) and the projector carries it (#584), but a person cannot pick it there yet.
- **A cancelled run's engine work.** #607 asks Dagster to terminate the run; that Dagster's terminate also ends the engine's run has not been measured.
- **No card draws the fault walk's `tools` or `ipd_items` (#605).** The walk returns them. `warnings` is drawn (#615), and covers the warnings in a module's required-safety section only.
- **A case already open when #615 ships** keeps the options it was opened with, so it shows no warning until it returns to proposed. One whose walk is already in its journal carries `null`, "not asked", for the three selects.

**After the roll:**
- **Read that Dagster's terminate ends the engine's run:** the first leg after the roll (#607).
- **Re-run engine E's baseline** (#608).
- **The registration job ran, and the services it names are re-registered** (#600, #607). Restate's deployment list is read with Chris's approval, as every Restate read needs.
- **engine-fin is up and names its calendar** (#604).
- **The cortex image.** The frontend pod's image digest is `fb41d2c2`.
- **The `outcome=` audit lines.** A reader that matches `outcome=completed` exactly stops counting failures as completions (#596).

**The changes:**

- **A flow row can read one fiscal period, or the program through it** (fin). No chart change. A dataset-kind flow row may list `period` and `basis` (`period` or `cumulative`) in `inputs.params`, both or neither; the cut follows the row's declared calendar, never string order, and the answer names its period and basis. The contract now reads `period.column` and `additive_over`; a cumulative row over a column not declared additive over its periods is refused at load. No shipped row lists them yet. **Upgrade note:** a deployment's own dataset contract that declares `period.column` must name a declared `string` column with `nullable: false`, and every name in a column's `additive_over` must be a declared column. Otherwise the contract file is refused, and engine-fin does not start when that file holds its `FIN_DATASET_CONTRACT`. Before the roll, load each of the deployment's contract files with `agent_fleet.utils.dataset_contracts.load_contracts`. Every contract in this repo passes.
- **The waterfall card receives its fields** (Lane 1; the architect's order, via Chris, 2026-11-26: "Cortex reports #553 doesn't add the mapping that carries a WATERFALL component's fields to the frontend"). **Code only, no chart values change.** engine-p's projector has a `WATERFALL` row: `rows` plus cortex-ui's `WATERFALL_ENVELOPE_FIELDS` (`walk`, `value_label`, `render`, `verdict`, `data_provenance`). Before it, a WATERFALL answer degraded to `KNOWLEDGE_DOCUMENT`. Each field is carried only when the producer sends it, so an envelope with no `walk` reaches the card without one, and the card draws its `walk_missing` refusal. The seal is `tests/finance/test_the_waterfall_reaches_the_card.py`. Two censuses name the new archetype: the producer census exempts it (no planning producer emits it), and the wire census excuses it by name (it is selected only by a served `render.shape`, so no backend row claims it). No engine declares the shape yet; fin's `COMPUTED_SHAPES` entry will. **This corrects the 0.4.93 note on #553's waterfall bullet,** which said the projector tuple would ship with fin's `COMPUTED_SHAPES` entry: the projector row ships here, ahead of that entry. **Upgrade note:** none; engine-p's image carries the row.
- **A durable answer that stops moving ends in the failure card, within a bound** (74). No chart change. On the durable path, a run that shows no new status, step status or event for `IAGENT_DURABLE_STALL_S` seconds of wall time (default 300) ends the stream with the failure card, naming the step it is in and the trace id; the cause is `answer_run_stalled`. A refused or failed progress read counts as no movement, so a question whose every read is refused no longer spins without end. A run paused for its person is waiting, not stalled, and so is a run waiting its turn in the admission queue. The Dagster path is unchanged. The stream stops waiting; the workflow itself is not cancelled.
- **Engine O matches an instance by the whole name the person gave, not its last word** (Lane 74, #506; the architect, 2026-11-21: "A name is the whole phrase the person gave, not its last word … record the rejected match and why"). `Revenue by Region dashboard` now matches the claimant labelled `Revenue by Region`: a trailing word equal to the candidate's own kind word may be dropped. `Fleet Readiness` no longer passes `Crew Readiness`. The architect's two rulings of 2026-11-26 are applied: an identifier and a candidate's label or id are compared with case folded and spaces, underscores and hyphens as one separator, on both sides, so `PN 9001` and `PN_9001` both name the label `pn_9001` (until now the label `pn 9001` was refused for `PN_9001`). And one word of a longer name is not the named thing: `Fleet Readiness` does not name a candidate called `Readiness` unless the candidate spells `fleet`. That candidate is recorded as a refused match, never the subject. A refused match is recorded in the `not_specific` provenance as `instance_rejected_top`, with each candidate's id, label and why. Also, gov's comment nit on #564 is fixed (comment only). No chart change; the roll is Chris's.
- **dag-tools moves from 0.17.0 to 0.20.0** (Lane 1; the architect's order). **Chart change:** the `global.imageDigests` rows for `dag-tools/central-gateway` and `dag-tools/user-deployment` move to the v0.20.0 release's digests (`:sha-3c245d4`, read from that release's `image.json`). The Python pins move with them: the root `edgy-dag-tools==0.20.0`, and engine-fin and engine-da at `@v0.20.0`. Only `edgy-dag-tools` moved in the three locks. The chart's as-of registered set (`$asOfRegistered`) becomes `postgres` and `s3_parquet`, the set v0.20.0 ships (`AVAILABLE_AS_OF_READERS`). `asOf.readers` still defaults to `[]`, so the broker selects none. **Upgrade note, from the dag-tools changelog for 0.18.0 to 0.20.0:**
  - **Changed default (0.18.0): a broker 403 is now a refusal.** Until 0.17.0, the gateway turned a broker 403 into a 502, which reached the reader as `MeshUnavailable`. It now forwards a 403, classified as `NotEntitled`. In engine-fin, a broker refusal of an asset read now answers `AssetDenied` instead of `AssetUnavailable` (`agent_fleet/finance_agent/asset_inputs.py`, `_raise_for_read_failure`). So a caller sees a refusal instead of a retry.
  - **New route (0.19.0): `assets.list` has its own delegate route id.** Under `GATEWAY_IDENTITY_POSTURE=enforce` (the sandbox's setting), a service that `policy/gateway_delegates.yaml` delegates only for `assets.authorize` is refused `not_a_delegate` on `assets.list`. Nothing in this repo calls `assets.list`, so nothing is refused at this roll. This PR adds no row for it: whether a delegate may list is a policy decision for governance, and the code doesn't infer it.
  - **New setting (0.18.0): `BROKER_UNMINTED_POSTURE`.** It decides whether the broker refuses a ticket it did not mint. The default is `observe` (today's behaviour, plus counts in `/health`), and the chart doesn't set it.
  - **As-of readers ship (0.19.0), and none is selected.** `DAG_TOOLS_AS_OF_READERS` stays unset unless a deployment names a type in `asOf.readers`.
  - **Breaking change (0.20.0): a dlt asset-group config now refuses an unknown key.** dag-tools is now 0.20.0. An unknown key in a dlt asset-group config (`DltAssetGroupConfig`) is refused at load rather than ignored, so a config with a stale or misspelt key fails where it used to pass silently. This repo ships no dlt pipeline config, so nothing here carries such a key; a deployment that supplies its own config must check its keys before it rolls. 0.20.0 also lets a legal default no longer take out a node name or an asset group, gives each unit its own destination credentials, declares pydantic, and allows only https for clickhouse.
- **The cortex pin moves to cortex-ui 0.4.5** (Lane 1; the architect's order, 2026-11-27, named 0.4.4, and 0.4.5 contains it). The frontend digest moves `9e1d6573` → `fb41d2c2` (`15666695`, which contains 0.4.4's `08ac484` and 0.4.3's `0ff8a4d`). From 0.4.3, every card shows the sign-in sentence on a 401. From 0.4.4, the `waiting` stage (#595) shows as "Waiting to start", and the answers strip shows the elapsed time and the server's own "longer than usual" and "may be stuck" limits where they are served. From 0.4.5, a case draws the warnings its options serve in a red block above them, `drill` is drawn nowhere, and `row_count` is labelled. #601 and #610 do not deploy on an older cortex. No contract change. Upgrade note: none; the frontend pod rolls to the new digest. #595's `waiting` label and this pin ship in the same chart, as its deploy note requires.
- **The answer says when it is waiting, and how long it will wait** (74; the architect's order, via Chris, 2026-11-27). No chart change. The `locating` stage no longer starts before the run is launched: a new first stage, `waiting`, covers the queue and the run's start, and `locating` starts when the first step shows. A new event, `answer_timing` (`run_id`, `elapsed_ms`, `expected_ms`, `deadline_ms`), is sent once after the launch and again each time counting resumes after queued or paused time. `deadline_ms` is when the server stops waiting. The 15-minute limit is now also counted in wall time (900 s of counted time), because a tick lasts as long as its reads and the tick count alone stretched to twice that. `expected_ms` is the 90th percentile (ruled 2026-11-28) of the caller's own last `IAGENT_EXPECTED_SAMPLE` (default 50) complete answers, or null with fewer than `IAGENT_EXPECTED_MIN` (default 5); both are optional settings. Every end before the first step (a failed launch, a full queue, a failure, a stall, the limit) marks `waiting` failed, and its error is bound to `waiting`, the stage it ended. Before, these errors named `locating`, `understanding`, `retrieving` or `composing`. The same ends after a step keep the stage they named. On the durable path, `understanding` starts only after admission, so an answer waiting its turn shows `waiting` and nothing else loading; the two queue refusals (`answer_admission_lost`, `answer_admission_unreadable`) are bound to `waiting`, the stage they end in. On the direct path, `locating` starts once, when the dispatch answers, and no `answer_timing` is sent. A direct dispatch that falls back to the run path no longer shows `locating` before `waiting`; `locating` starts once, at the first step. **Upgrade note:** an old cortex ignores `answer_timing` and labels the unknown stage kind `waiting` "Composing the answer"; cortex's label for `waiting` should ship before, or with, the chart that carries this.
- **Routing an ask has two limits, in order, and the audit line says when an ask failed** (74; the architect's order, via Chris, 2026-11-28, from perf's step 7 run). **Chart change: two keys in the shared ConfigMap.** `ROUTE_INTENT_TIMEOUT_S` (180 s) is the OUTER limit: how long cortex-bff waits for engine O's `/route_intent` before it fails the ask with `route_intent_failed`. It was a fixed 180 s. `ROUTE_INTENT_MODEL_TIMEOUT_S` (150 s) is the INNER limit: how long engine O lets the routing model call run before it stops the request. It had no limit of its own, so BAML's 300 s applied, and a call could finish after the BFF had given up (perf measured one at 204 s). The inner must be shorter. The chart refuses to render a pair in the wrong order, or a value that is not a positive number, and each service refuses to start on a value that is not a positive number. Overrides go in `agentFleet.env`, and only there: the chart refuses either key in `cortexBff.env` or `engineO.env`, which render as a container's own env and would escape the order check. Separately, the `orchestrate_access` audit line now records `outcome=failed:<cause>`, the cause of the first `pipeline_error`, for an ask that failed. It said `completed`, because the stream reports a failure as an event and then ends normally. A reader that matches `outcome=completed` exactly stops counting failures as completions.
- **Two built-in lookups: the fiscal calendar's periods and a work element's children** (fin). No chart change. `fin_calendar_periods` (`mesh:finCalendarPeriods`) lists the declared calendar's periods in the calendar's own order and marks the one the data reports through; `fin_hierarchy_children` (`mesh:finHierarchyChildren`) lists an element's children down `depth` levels (default 1). Both are asset-only: with no dataset configured they refuse, never answering from the seed, and they read as the caller. They carry no amount, unit or verdict. The dataset contract may now declare `status_period` (a declared non-null string column determined by the scope) and `hierarchy` (two or more declared non-null string columns, outermost first, the last determining the rest); the shipped `ev_fixture` declares both. Control account and work package are the shipped levels, and any WBS depth above them is declared by the contract. **Upgrade note:** a deployment contract with neither key loads as before; a lookup that needs a missing key refuses by name (`hierarchy_not_declared`). A name that stands under more than one parent is refused `element_ambiguous`, naming every parent, and never answered as one node; the table's identity is the node's path from the outermost level, so no two nodes share it.
- **A model of 14 GB or more is not called on the mem0 host without Chris's word** (Lane 1; the architect, via Chris, 2026-11-28). No chart change: a comment in `values-sandbox.yaml` beside the mem0 settings, and a seal. Sandbox configures mem0's LLM (`MEM0_LLM_MODEL: "phi4-16k:14b"`) on a shared server, and a model that size evicts another project's model there. It is configured but never called, because every fleet `m.add` passes `infer=False` (mem0's default is `True`) and no `m.search` reranks. `tests/test_mem0_never_calls_its_llm.py` fails if a call site could reach that model.
- **A declared dimension's values resolve for the members of their program** (fin). No chart change. A contract may declare `dimensions` (`{column: class}`), and the hierarchy's columns are dimensions too; `/resolve_instance` and `/enumerate_instances` now offer each distinct value of one as a member, one entry per (class, id) whose `programs` lists every program the caller may view it in, read once per request from the asset as the caller (a refused or failed read adds no members and logs `asset_unread`). A hierarchy level's member is its path: its id the JSON array of names from the top level down, its label the name, so a name under two parents is two members, the two paths the children lookup names when it refuses. `fin_performance_indices` accepts that id as its `ca_id` and answers for that account's rows only; a path that names no account is refused, and a bare name is accepted as before. `fin:Version` and `fin:FiscalPeriod` are classes whose members are the version lists declared by the dataset rows' contracts (a label two of them declare names the first in `contract_id` order) and the declared calendar's labels, never the data's; a declared instance row may name its `program`; a contract under `scope: none` that declares a dimension is refused (`dimension_without_scope`).
- **An engine run ends with its caller** (74; the architect's order, via Chris, 2026-11-28: "A caller that gives up must stop the work behind it"). No chart change. Four engines hand a run to Restate: A (`/analyze`), DA (`/analyze_data`), E (`/query_graph`) and W (`/query_knowledge`). None declared a retry policy, so the server's default applied, and a run outlived its caller by hours. Each service now declares one: at most `ENGINE_RUN_MAX_ATTEMPTS` attempts (default 3), then the invocation is killed, and an attempt may stay quiet for the run's whole limit, so a slow attempt is no longer aborted and run again. A run also has a deadline, carried in its input, so every attempt has the same one and no journal changes: the engine's own limit (`ENGINE_RUN_LIMIT_S`; default A and DA 1800 s, E 900 s, W 300 s, the waits they had), or less when the caller sends `X-Run-Deadline-S`. The run ends before the proxy stops waiting, and the proxy before its caller. No step or model call starts after the deadline, and a call in flight is cut there. The proxy cancels the invocation when its wait ends, when its caller hangs up, or when the ingress call breaks midway: a new `cancel_run` handler on each of the four services. The four engines' callers send the timeout they wait for. **Upgrade note:** the policy takes effect when the upgrade's registration job re-registers the deployments (`force: true`); an image roll alone does not. **List the running invocations of the four services before the roll:** one started on the old code keeps the old policy, and when the new code retries it, it carries no deadline and ends at its next step with a 504, with no model call. A direct call to one of the four handlers through the ingress, past its engine's own route, is refused the same way. Needs a Restate server of 1.5 or later (the chart's is 1.6.2). Both settings are optional; one set in the shared ConfigMap applies to all four engines.
- **The drill's two BFF routes** (74; the architect's order, via Chris, 2026-11-28). No chart change. The page is `fin_drill_rows` through the existing `POST /finance/measure/{fn}`. New: `POST /finance/drill_rows/download`, a thin relay of finance_agent's `/drill_rows/download` that hands over the engine's bytes, content type and file name, and answers 502 `fin_download_not_a_file` for a 200 that is not a file. Both ask as the person and pass the engine's refusals through with their own status and body. Not an MCP door. Dark until a release carries finance_agent's drill engine.
- **A deployment with a dataset may declare several fiscal calendars** (fin). No chart change. Until now engine-fin refused to boot when `FIN_DATASET_URN` was set and more than one calendar was declared. The built-in measures over the dataset, their period names and the seed's periods now read the calendar the dataset's contract names (`period.calendar`). With one calendar declared, nothing changes, with one exception: **engine-fin now refuses to boot when the contract of `FIN_DATASET_CONTRACT` names a calendar that is not declared**; until now it read the only declared one instead. With several declared, a contract that names none is refused at boot. A state read holds its periods to the contract's calendar (`period_outside_calendar`).
- **The chart ships no default for a credential; an unset one stops the render and names itself** (saf; the architect's ruling on the finding that the chart carried literal client secrets). Not in the ruled 0.4.92 or 0.4.93 lists; rides the release after unless ruled. **Chart change:** 22 keys lose their default and are `required` where they are read. The 16 client secrets: `keycloak.caseRunnerClientSecret`, `graphHostClientSecret`, `engineDClientSecret`, `engineEClientSecret`, `engineOClientSecret`, `engineWClientSecret`, `reviewStarterClientSecret`, `planningAgentClientSecret`, `financeAgentClientSecret`, `safetyAgentClientSecret`, `docsAgentClientSecret`, `costAgentClientSecret`, `dataAnalystClientSecret`, `supervisorClientSecret`, `engineAClientSecret`, `docToolsClientSecret`. The others: `keycloak.auth.adminPassword`, `neo4j.auth.password`, `fuseki.auth.adminPassword`, `domainBroker.chPassword`, `minioBucketInit.accessKey`, `minioBucketInit.secretKey`. The realm import and the `-secrets` Secret read the same key, so they cannot disagree. `values-sandbox.yaml` no longer tracks `keycloak.caseRunnerClientSecret`, `neo4j.auth.password` or `fuseki.auth.adminPassword`. The upgrade itself rotates no credential. **Upgrade note:** a deployment that relied on the defaults STOPS RENDERING until it sets all 22 keys in a values file kept out of git; the error names the first one unset. **Existing realms keep the secrets they were imported with:** reconcile never rotates a client secret. **A read-only check, key names only, before the roll:** `grep -c 'ClientSecret:' helm/invincible-agent/values-sandbox.secret.yaml` should read 16 and `grep -c -E '^ +(adminPassword|chPassword|accessKey|secretKey|password):' helm/invincible-agent/values-sandbox.secret.yaml` should read at least 6 (neo4j, fuseki, keycloak admin, broker chPassword, the two minio keys), key names only, and `helm template` of the release must exit 0; print no value. Test and release renders layer `scripts/values-render-placeholders.yaml`, which is render-only and never deployed; `tests/test_no_credential_default_chart.py` seals the refusals. **The MinIO pair has one home.** The same two literals were also carried at seven other sites, and they now resolve from `minioBucketInit.accessKey` and `minioBucketInit.secretKey`, so the MinIO rotation changes those two values and nothing else: `userDeployments.pub-tools.codeLocation.env` and `.broker.env` and `userDeployments.dag-tools.codeLocation.env` and `.broker.env` (`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, written empty in `values.yaml`), `agentFleet.env` and `cortexBff.env` in `values-sandbox.yaml` (`MINIO_ACCESS_KEY`, `MINIO_SECRET_KEY`, written empty), and `domainBroker.s3AccessKey` in `templates/domain-broker.yaml` (its template default now takes `minioBucketInit.accessKey`, then `required`). An env entry with one of those four names and an empty value is filled from the pair; a non-empty value still wins. **`externalNeo4j.password` is empty** and `required` when `neo4j.enabled` is false. **A class seal** (`tests/test_no_credential_default_chart.py`) reads every tracked values file and template, independent of the overlay: no non-empty value under a credential-like key, and no `default "<literal>"` on one. The three Postgres keys are exempt by name until the Postgres-literals PR. `domainBroker.s3SecretKey` now defaults to `minioBucketInit.secretKey`, as its access key does, so a rotation cannot split the pair; an explicit value still wins. A seal hashes the tracked text under `helm/`, `scripts/` and `tests/` against the two retired MinIO literals, so a comment cannot bring them back, and the class seal now reads api-key and token leaves.
- **An amount opens to the rows it was computed from: the drill read, phase 1** (fin; the drill proposal, accepted 2026-11-24). No chart change. Each edge, and each member of a dataset flow answer's "All other" sink, now carries a `row_count` and an opaque `drill` value that holds the parent answer's as-of. `fin_drill_rows` pages those rows. It refuses with 409 `as_of_moved` when the asset has moved since the answer, and with 409 `drill_stale` when the declaration has changed. `POST /drill_rows/download` serves the same rows as CSV, up to `FIN_DRILL_MAX_ROWS`. `drill` is declared a `handle` slot, so the router never fills it from a question. The BFF's routes are a separate change.
- **A finance row may declare `render.shape: WATERFALL` over the walk's edges** (fin; the architect, 2026-11-26: "A finance row may declare render.shape: WATERFALL over the walk's edges"). No chart change. A dataset-kind flow row may name `WATERFALL`, and the engine serves it with the same edges, `walk` and provenance as its `FLOW_DECOMPOSITION` twin, under the class `mesh:Waterfall`. The row is refused at load unless its value is `{minus: [a, b]}` or a `compare`, the two forms that serve a walk. A state row cannot declare it. The projector's `WATERFALL` tuple is Lane 1's, in #584 (`presentation_agent/main.py`), and is not part of this change.
- **An answer that hits its 900 s ceiling stops its Dagster run, and engine A does not start a timed-out engine call again** (74; the architect's order, via Chris, 2026-11-30: "when the caller gives up, the work stops"). No chart change. The BFF now asks Dagster to terminate the run and closes its token; the person's error is unchanged. A read timeout, or a 504, from an engine now ends engine A's step instead of starting a second run; a failed connection, 500, 502 and 503 are retried as before. The five workflows declare an `abort_timeout` longer than the wait, so Restate does not start the step again either: it takes effect when the services re-register at the roll.
- **Engine E sends only the part of the graph a question needs, refuses a prompt over a ceiling, and a cancelled run stops inside the engine** (74; the architect's order, via Chris, 2026-11-30). No chart change. It sent the whole graph's schema on every step. It now sends labels and relationship types, inside the question's domain, and around the resolved subject when there is one. **New setting:** `ENGINE_E_PROMPT_CEILING_CHARS` (default 120000 characters) is checked in front of every model call; a prompt over it is not sent, and the answer is a refusal with outcome `prompt_over_ceiling`. A cancelled or dropped attempt now closes its model call, and a running tool stops at its next permission check; engines A, DA and W share that part. Re-run engine E's baseline after the roll.
- **The manual's fault walk returns the tools, the parts list and the safety warnings** (Lane 1; the architect's order, for 2026-11-30). No chart change. `s1000d_fault_walk` (the `openddil-lab` overlay) has three more selects: `tools`, the support equipment each cited procedure requires; `ipd_items`, every catalog item of the illustrated parts module with its figure's title and its quantity as the manual's own text; and `warnings`, every warning in the required-safety section of the isolation module and of the modules it refers to. They're keys of their own beside `citations`, which is unchanged. **Replay:** a run reads its walk back from its journal and renders `returns` again, so a case suspended before this ships has no answer for them, and would have been refused at its next resume. A select may now declare `added_later`, and all three do: a missing answer is `null` ("not asked"), never an empty list. A missing answer for any other select is still refused, as today. **Deploy note:** the query runs in engine O and the render in engine A, so both images change; with one ahead of the other for a moment, the walk carries `null` for all three. A deployment that delivers its own policy tree rolls engines A and O before it takes the new verb file, because the older engines refuse `added_later`. **Re-ingest the manual before relying on `warnings`:** a graph ingested before doc-tools #170 holds no warning, and the walk over it says `[]`. No card draws `tools` or `ipd_items` yet; `warnings` is in the next bullet.
- **The fault walk's warnings ride on the four options** (Lane 1; cortex's report of 2026-11-30: the walk returned them and nothing sent them to a screen). No chart change. Each option of `maint_fault_propose` (the `openddil-lab` overlay) carries `warnings`, the walk's list whole, so it reaches `GET /cases/{id}` and the task row. `null` is "not asked" and `[]` is "the graph holds none". The ActionRecord is unchanged. **A case already open keeps the options it was opened with**, because its definition is in its journal; it shows no warning until it returns to proposed. **Deploy note:** it needs #605 in the same engine A image. A deployment that delivers its own policy tree takes this file with #605's verb file or after it, never before: the render refuses a path that is absent. A red block on screen needs cortex-ui 0.4.5.
- **A built-in's row may declare restatements of its own ranking** (fin; the architect's Q6 ruling: "The engine never names a cause and never chooses the selection. It may write a sentence restating its own computed ranking, filled from the numbers ... Each such sentence is a template a row declares. The narrative of why stays a person's."). **Code and policy row, no chart values change.** `fin_variance_drivers` now serves `variance_total` (and `variance_total_exact`) on every ranked row, and its row ships one `explanations` template, `{kind} is {total}; {top_label} contributes {top_share}.`, so the answer carries `explanations: [{id, text, filled_from}]` beside `rows` (`explanations_withheld` when the rows cannot fill one). Placeholders are a closed list per built-in, read from the served rows in served order; a cause word in the literal text, a format spec or an unknown placeholder refuses the row at load. Contract: `docs/contracts/finance-overlays.md` section 2. **Upgrade note:** a consumer that renders unknown envelope keys sees two new ones; none reads them yet.

## 0.4.93 — 2026-11-26

**0.4.93 is 0.4.92 (`f7c3f5e6`) plus the 13 merges below, `f7c3f5e6..ac56bc40`, merged by sha in this order.** The architect moved it up (2026-11-26, via Chris): it is cut as soon as its three gates are merged. The gates are:
- the supervisor fix, #574;
- #580;
- the cortex 0.4.2 pin, #585, the last of the three, merged at 22:43Z on 2026-11-26.

Everything else approved by then rides along, and nothing else holds the cut. At the cut, no other PR was both approved and mergeable: #565 is approved, but its head does not contain master.

| order | PR | merge | lane | what |
| --- | --- | --- | --- | --- |
| 1 | #572 | `b6ce5dfc` | Lane 1 | CHANGELOG: open 0.4.93 as not yet cut |
| 2 | #570 | `0c0e8765` | 74 | Seal the action record's wire shape for every option, strictly |
| 3 | #573 | `de1de61c` | Lane 1 | 0.4.93 notes: the cortex pin is owed a move to a release containing 29661a0 |
| 4 | #574 | `2442bada` | Lane 1 | The supervisor registers with Restate over HTTP/1.1 |
| 5 | #561 | `0a8f270d` | fin | engine-fin says why an empty resolve or listing came back empty |
| 6 | #575 | `cd6d0314` | fin | The bare-digit seal puts finance's import state back after loading it |
| 7 | #578 | `28900bfb` | Lane 1 | Docs name the deployment's overlay folder, not the folder's name |
| 8 | #568 | `89890f49` | fin | A finance listing is the verified bearer's person; a body email alone lists nothing |
| 9 | #564 | `f1c5fb67` | 74 | Engine O's program listing carries the person, as /resolve does |
| 10 | #553 | `c77b6ecc` | Lane 1 | Admit WATERFALL and declare mesh:Waterfall; fin's walk line follows #552 |
| 11 | #579 | `575660ff` | Lane 1 | The seed CronJob applies program_members.yaml, before the grant sync |
| 12 | #580 | `73fe3393` | 74 | Engine O's generation records name the model and its parameters (#544's body is a bytearray) |
| 13 | #585 | `ac56bc40` | Lane 1 | The cortex pin moves to cortex-ui 0.4.2 (e65409b, sha256:9e1d6573) |

**Cortex in 0.4.93:** the chart pins cortex-ui `e65409b`, which is cortex release `cortex-ui-0.4.2` (index digest `9e1d6573`). It moves from `1660b84` (`cortex-ui-0.4.0`, `cf64568d`). It adds these:
- `29661a0`, a truncated ranking draws the tail the producer declares;
- the askable list follows the active persona, with `askable_pick` on a pick;
- the served menu blocks are merged over the hand menu;
- five finance cards draw the served source sentence.

**Not in 0.4.93** (open at the cut; each goes in a later release once it is approved and current):
- **Approved, but its head does not contain master:**
  - #565 (saf), Dagster and checkpoints in their own databases (`databaseSplit`, default off).
- **Lane 1, in gov's review:**
  - #584, the WATERFALL projector row;
  - #587, the ANALYST persona's retirement;
  - #503, the mirror never copies `:latest`.
- **fin:**
  - #562, the advisory's log names every skip (its head does not contain master);
  - #569, a flow total over one period or through it (changes requested, held);
  - #576, the calendar and WBS lookups;
  - #577, a declared dimension's members.
- **74:**
  - #506, an instance name is the whole phrase.
- **saf:**
  - #582, engine-lg's checkpoints database;
  - #583, Electric's role in pg_hba.
- **Lane 1:**
  - #581, dag-tools 0.19.0.
- **perf:**
  - #422, the admission limit (changes requested).
- **Drafts:** #491, #492, #493, #514, #515, #524, #586.

**Before the roll:**
- **The values diff.** Chris sees the diff against the live release, re-run on this cut's tree with the release's digests, and approves it.
  - Measured before the cut, at `73fe3393` with the sandbox overlay: no non-digest key changes. The 37 differing keys are all image digests, which come from the release file.
  - The cortex digest moves `cf64568d` → `9e1d6573`.
- **Every pod restarts.** The chart version moves, so every pod template changes, including the stateful pods on the node that holds the stateful volumes. List STARTED Dagster runs first: a dead worker holds a slot.
- **A prime window.** #553 declares `mesh:Waterfall`, and a new class reaches the graph only at a prime. Prime, then roll, then read the edges.
- **The finance listing pair rolls together.** Engine O relays the person's bearer on `/enumerate_instances` (#564), and engine-fin takes the listing's person from the verified bearer (#568). Both images come from this one release, so one roll carries both.
- **The supervisor.** The `restate-init` hook registers `SupervisorAnswer` over HTTP/1.1 (#574). `cortexBff.answerPath` stays unset at this roll. Perf's window sets it afterwards, in its own one-key roll.
- **Engine O does not roll during a perf run.**

**Known issues at 0.4.93:**
- **Questions asking which tables an asset uses are still misrouted.** A fix was measured and did not help (carried from 0.4.92).
- **Short-lived tokens.** Two things are still open:
  - the UI's full-page sign-in drops a typed question when the identity provider issues the UI's client no refresh token. That is cortex's fix, and it has not been re-measured on cortex-ui 0.4.2;
  - whether the issuer exchanges a held token that has already expired (not measured).
- **No engine serves `render.shape: WATERFALL` yet.** The card and its archetype ship, but a waterfall draws only once fin's `COMPUTED_SHAPES` entry declares the shape.

Two of 0.4.92's known issues are fixed here:
- the seed CronJob now applies `program_members.yaml` (#579);
- the finance listing now takes the person from the verified bearer (#564, #568).

**After the roll:**
- **The supervisor is registered.** Restate's log names no `META0014` for the supervisor. Restate's deployment list shows `SupervisorAnswer` over HTTP/1.1, read with Chris's approval, as every Restate read needs.
- **The cortex image.** The frontend pod's image digest is `9e1d6573`.
- **The seed CronJob.** The next scheduled run's log shows `PROGRAM MEMBER SYNC` before `GRANT SYNC`, and ends with `eight syncs applied` (#579).
- **Program membership.** One member of one program resolves `can_view_program`, and a non-member doesn't (the 0.4.92 read, unchanged).
- **The finance listing.** A verified person's program list comes back non-empty. Its `fin.enumerate_empty` line, if there is one, names a reason.
- **Then perf's window opens.** It runs the two one-key `cortexBff.answerPath` rolls (durable, then unset), each on Chris's approval.

**The changes:**

- **The cortex pin moves to cortex-ui 0.4.2** (the architect's orders, 2026-11-25 and 2026-11-26: "0.4.93's cortex pin moves to cortex-ui 0.4.2, not 0.4.1"). **Chart values change:** `global.imageDigests["ghcr.io/edgy-solutions/cortex-ui/frontend"]` moves from `cf64568d` (`1660b84`, `cortex-ui-0.4.0`) to `9e1d6573` (`cortex-ui-0.4.2`, `e65409b`). It carries `29661a0`, "a truncated ranking draws the tail the producer declares", which 0.4.93 owed. It also brings the askable list that follows the active persona, `askable_pick` on a pick, the menu blocks merged over the hand menu, and the served source sentence on five finance cards. **Upgrade note:** cortex's contract snapshots were taken at 0.4.92, so this frontend needs the BFF to serve `GET /askable_measures` (with `persona`, `domains` and `cell_source`), `GET /menu_blocks`, and `askable_pick` on `InterviewRequest`. If any of these changes shape in 0.4.93, cortex re-checks before the cut. In 0.4.2 only the export dialog has the sign-in sentence; another card may show "Refused (401)" briefly before the sign-in redirect.
- **The supervisor registers with Restate over HTTP/1.1** (Lane 1; a defect found on the 0.4.92 roll). **Chart change:** the `restate-init` hook's `SupervisorAnswer` registration adds `"use_http_11": true`. The supervisor runs under uvicorn, which serves HTTP/1.1 only, while the engines run hypercorn. On the 0.4.92 roll, Restate's discovery spoke HTTP/2 to it and failed (`META0014`), and the hook's curl, having no `-f`, still exited 0. **So on 0.4.92, `SupervisorAnswer` is not registered,** although the 0.4.92 notes say the roll registers it. No answer used the durable path, because `cortexBff.answerPath` is unset. A deployment that enables `supervisorService` and sets `answerPath` before this fix gets Restate's 404 on every durable answer. **After the roll:** Restate's log names no `META0014` for the supervisor.
- **engine-fin says why an empty resolve or listing came back empty** (fin; the architect, 2026-11-24: "every condition under which /resolve_instance returns nothing for a verified person, one log line with the reason for each, and the same for a listing call that arrives with no identity"). **Code only, no chart change.** An empty `/resolve_instance` answer writes one line, `fin.resolve_empty`, and an empty `/enumerate_instances` answer (`unsupported`, or `members` with none) writes `fin.enumerate_empty`. **Faults log at WARNING** (`no_identity`, `service_caller`, `directory_unconfigured`, `directory_unreachable`, and a mixed tally holding one of them); **the normal case logs at INFO** (the architect, 2026-11-25). **A directory outage is logged** (`directory_unreachable`) and still answers its 503. **The lines reach the pod's log:** the engine makes them visible at INFO on stdout itself, and only when the deployment's logging would otherwise drop them (switch: `FIN_REASON_LOG_AUTOCONFIG=0`). Each carries a reason code (`empty_identifier`, `bare_number_unscoped`, `class_not_held`, `class_has_no_members`, `no_match`, `no_identity`, `service_caller`, `directory_unconfigured`, `directory_unreachable`, `not_a_member`, `program_undecidable`, `withheld_mixed`), the class's local name, the count before the visibility filter, the withheld tally, the bearer next to the body caller (`bearer`, `verified`, `body_caller`), whether `FIN_DATASET_URN` is set, and the number of declared instances. They carry no identifier, query text, email, authz id, program id, instance id or dataset URN. A verified person whose body `user_email` arrives empty now reads `reason=no_identity bearer=user verified=true body_caller=empty`. **No decision changes:** which caller the routes use, and every answer, are as before. Contract: `docs/contracts/finance-overlays.md` section 7a.
- **A finance listing is the verified bearer's person; a body email alone lists nothing** (fin; the architect, 2026-11-25: "On /enumerate_instances and /resolve_instance, the person is the verified token's subject. A body email with no verified bearer lists nothing and logs no_identity. If the two disagree, refuse."). **Code only, no chart change.** `/resolve_instance` and `/enumerate_instances` take the caller from the verified bearer: no bearer lists nothing (`no_identity`); a verified `svc:` bearer lists nothing (`service_caller`); a verified person whose body is empty, or the same person after trim and case-fold, lists as the token's subject. **Two refusals, before any membership lookup:** a bearer that is present but not verified answers 401 (`session_expired` or `bearer_not_verified`), and a verified person whose body names someone else answers 403 `caller_mismatch`. Each writes one WARNING line `fin.listing_refused route=<resolve|enumerate> reason=<code>`, with no email or authz id. `/measure` and `/package_export` are unchanged. **Upgrade note:** Roll with engine-o's change that relays the person's bearer on its `/enumerate_instances` fan-out, in the same roll. Without it, the canvas dialog's program list is empty. Contract: `docs/contracts/finance-overlays.md` section 7a.

- **Engine O's program listing carries the person, as `/resolve` does** (74; the architect, 11-25: "Engine O passes the person's bearer to finance on the listing call, and a provider's 401 or 403 comes back as a refusal with its reason, never as an empty answer"). `/enumerate_instances` now sends each registered provider the person's own verified bearer, as `/resolve`'s fan-out does under ruling 2026-11-19 Q2. Until now it sent the body's email and no token, so a provider could not tell who was asking. A service caller relays nothing. An expired session makes no provider call and answers 401 `session_expired`. A provider's 401 or 403 to the relayed token halts the listing and answers 401 `session_expired` or `caller_refused`, never `no_provider` or `empty`. The BFF is unchanged, so the create-canvas dialog still shows that 401 as its free-text ask. This is half of a pair: fin's bearer-first read lands after it, in the same roll. **No chart change**: engine O's image.
- **The flow card can draw a waterfall** (Lane 1; the architect accepted the waterfall proposal on 2026-11-23, and R3 was ruled on 2026-11-24). **Code and ontology, no chart values change.** engine-p admits the `WATERFALL` archetype (`capability_admission.KNOWN_ARCHETYPES`), and `setup/ontologies/mesh_system.ttl` declares `mesh:Waterfall` under `mesh:Archetype`. The `FLOW_DECOMPOSITION` card now carries `walk`, a minus or compare row's `{start, end}` totals, when the producer supplies one; a column card is unchanged. A ratchet in `tests/test_archetypes_are_declared.py` now runs both ways: an admitted name has its class, and a declared archetype class has its admitted name (one class, mesh:AskCard, is pinned as an exception). **Upgrade note:** the new class reaches the graph only at a prime, so the roll that ships it needs a prime window ("Prime, then roll, then read the edges"). Cortex adds its `mesh:Waterfall` capability row only after this is in a deployed release. The `WATERFALL` projector tuple ships with fin's `COMPUTED_SHAPES` entry, not here, because no row can declare the shape before that.
- **The seed CronJob applies `program_members.yaml`** (Lane 1; closes the 0.4.92 known issue "The seed CronJob does not apply `program_members.yaml`"). **Chart change:** the hourly `topaz-seed` run now applies eight syncs, not six. After the asset sync and before the reader-grant sync, it runs `program_member_sync`, then `recipient_reader_sync`, with the same invocation as the `taskGrantSync` hook. So a membership change in the policy repo reaches Topaz at the next scheduled run, not at the next `helm upgrade`. `recipient_readers.yaml` is optional, as in the hook: when the overlay has none, the leg is skipped with a WARN, and every recipient check denies. The hook is unchanged. Both read the same full file, and each prunes only its own relation (`program` `member`, `recipient_scope` `reader`). **Precondition:** the `program` type must exist in Topaz. The run's own manifest load provides it (`topazSeed.loadManifest`, default `true`). A deployment that turns that off must load the manifest another way, or the run fails at the program-member leg. **After the roll:** the next scheduled run's log shows `PROGRAM MEMBER SYNC` before `GRANT SYNC`, and ends with `eight syncs applied`.

- **Engine O's generation records name the model and its parameters again** (Lane 74; the architect, 2026-11-26: "#544 records no model name or parameters … Find why from the code and fix it"). baml_py 0.219.0's request body `raw()` returns a `bytearray` (its stub says `bytes`). `_body_bytes` accepted only `bytes`, so it parsed the text `bytearray(b'...')`, which yields nothing: every record had no `model` and empty `model_parameters`, and `prompt_sha256` hashed that text. Token counts and `model_version` were unaffected. The reader now takes the bytes; the coalescer's key reads them the same way. A new seal drives one real baml_py call against a loopback stub and was red (5 failed) on the old reader. **Every `prompt_sha256` value changes** from the roll that carries this: hashes from before and after are not comparable. No chart change; the roll is Chris's.

## 0.4.92 — 2026-11-25

**0.4.92 is 0.4.91 (`950b3eb9`) plus the 59 merges below, `950b3eb9..cad87001`, merged by sha in this order. The set closed on 2026-11-25 with Chris's "go".**

| order | PR | merge | lane | what |
| --- | --- | --- | --- | --- |
| 1 | #510 | `0e58ed44` | Lane 1 | CHANGELOG: open 0.4.92 as not yet cut |
| 2 | #495 | `a790009f` | 74 | Engine A's log loses three noise lines; no library calls home |
| 3 | #512 | `d3b19881` | Lane 1 | BFF: send no as_of to engine-fin; refuse one on the template path |
| 4 | #508 | `7f9ad1ad` | fin | An export labels its two dates: the data's as-of and when it was generated |
| 5 | #444 | `070c9b82` | 74 | Engine O's registration arms read where-used's rows instead of restating one |
| 6 | #436 | `313cecd0` | saf | ingest-v1 1.9.2: HumanTask.task_id is a required string |
| 7 | #410 | `82471d4c` | fin | ADR-0066 draft: contracts are data; one reader enforces what a contract declares |
| 8 | #511 | `92410237` | Lane 1 | Identity prefix: record Q2-Q6 as ruled; the build starts as drafts |
| 9 | #513 | `991b852b` | fin | A finance measure added by declaration alone, with its guide and the deployment checklist |
| 10 | #518 | `c105ed21` | Lane 1 | Engine O's caller-binding line arrives on its own handler |
| 11 | #489 | `9377b8ae` | saf | Chart: only the cortex-bff reaches Electric (NetworkPolicy, own switch, default off) |
| 12 | #519 | `9b6f4c9f` | Lane 1 | FLOW_DECOMPOSITION: the projector row for declared finance measures |
| 13 | #521 | `c8d5d897` | 74 | /menu_blocks is keyed by verb, and serves the declared measures' menu blocks |
| 14 | #533 | `64fef422` | fin | The built-in finance measures get rows, so they appear in the askable list |
| 15 | #527 | `f8fe6100` | fin | The xlsx and docx CDRL samples gain a Generated cell through profile rows |
| 16 | #532 | `bc0f5eed` | fin | The BFF sends engine-cost no as_of, and refuses a caller's on every export path |
| 17 | #526 | `5cad74f8` | fin | Engine-cost's package page labels its two dates, and engine-cost refuses a caller's as_of |
| 18 | #523 | `76520ef1` | Lane 1 | Rulings register: R-120 to R-124 (identity prefix, as-of, export dates, readiness latch, scoring) |
| 19 | #528 | `80dcbbae` | Lane 1 | The finance source reaches every finance card |
| 20 | #525 | `ba70c92a` | 74 | Serve GET /askable_measures: the declared and built-in measures a caller can ask |
| 21 | #529 | `d78250bd` | Lane 1 | The as-of setting, chart half (draft) |
| 22 | #534 | `6645a07a` | fin | The fiscal calendar is declared by the deployment; the EV template marks format from instance; the guide answers two questions |
| 23 | #537 | `322a3875` | 74 | List built-in measures whatever the overlay env; seal A4/A6 (contains #525) |
| 24 | #535 | `360e5115` | Lane 1 | The suite advisory fetches the pinned Pyodide runtime, so the package seals run |
| 25 | #505 | `745f4243` | 74 | acryl-datahub and huggingface_hub stop calling home: two more settings, proven at the wire |
| 26 | #531 | `d6a12299` | 74 | Engine O writes its routing_decision row on the live path: /classify_predicate, every exit |
| 27 | #540 | `babc5825` | 74 | Seal that the routing row names the bound caller, not the body (#531 follow-up) |
| 28 | #536 | `09b1fcad` | Lane 1 | An engine's flat sibling module no longer outlives the test that imported it |
| 29 | #486 | `74eda578` | saf | Electric: API secret, insecure off, proxy parameter allow-list (step 1) |
| 30 | #538 | `81e4b3ef` | fin | A version is a declared dimension; a flow row compares two |
| 31 | #541 | `d518fd11` | 74 | The /search_predicates routing row records the verified caller, not the body's user_id |
| 32 | #543 | `33332b0a` | Lane 1 | The flat-module seal's inner pytest gets its own ini and rootdir |
| 33 | #547 | `0324a52f` | Lane 1 | Sandbox values run engine O's routing calls at low reasoning effort |
| 34 | #520 | `18b1e257` | fin | Guide: a step-by-step section for a finance team member |
| 35 | #522 | `5bf9fb08` | fin | Proposal: a series measure by declaration, the series-operations module |
| 36 | #544 | `21131feb` | 74 | Record every routing model call as a Langfuse generation; join three legs to the trace |
| 37 | #539 | `d6a268ae` | fin | A comparison serves the difference and its percent of b |
| 38 | #530 | `a93ddbfd` | fin | A finance answer cites the dataset it came from, with its as-of |
| 39 | #497 | `a9185acc` | fin | Seal gov's two #468 follow-ups: a real seed name, a declared non-Program |
| 40 | #420 | `83a6bba6` | Lane 1 | Chart: the supervisor Deployment, with the admission limit and queue length as values |
| 41 | #496 | `7c07dbeb` | fin | Say an unavailable as-of; label an as-of advertised at load |
| 42 | #556 | `7a8b7209` | Lane 1 | Known issue at 0.4.91: a near-expiry token stalls an answer; answers in flight during a roll |
| 43 | #559 | `a88e8b0e` | Lane 1 | The release-tag test's helm and gh stubs are executable, so they run on Linux |
| 44 | #560 | `3ddc2682` | Lane 1 | The 0.4.92 notes list what finance needs that is off by default at 0.4.91 |
| 45 | #558 | `7120c16e` | Lane 1 | The answer path gets a chart key and refuses any value but its two names (ADR-0072 §4) |
| 46 | #542 | `b54fe9bb` | Lane 1 | Chart: IAGENT_TRACE_MODEL_TEXT, off by default, on in the sandbox |
| 47 | #426 | `0b702089` | fin | The shared reader refuses null_value and non_finite for every contract |
| 48 | #549 | `5442cd15` | fin | Step 3: a flow row draws to a declared depth; program B grows its breakdown |
| 49 | #551 | `1cd24543` | fin | Step 4: the All other edge keeps its members (variance_decomposition 1.4.0) |
| 50 | #545 | `c3a626f3` | 74 | Ask a measure picked from the askable list the way a board ask is asked |
| 51 | #555 | `1dfc5c7e` | 74 | A failed answer run ends with a card naming the failed step and the trace id |
| 52 | #546 | `3efcba1d` | saf | Electric connects as its own database role (step 3, off by default) |
| 53 | #566 | `2c67bb92` | fin | Program B's contract declares its columns nullable: false (master's finance reds) |
| 54 | #567 | `f68e5810` | Lane 1 | ci: give master its own suite advisory, on every push |
| 55 | #552 | `bca027df` | fin | Step 5: the walk has a start and an end total |
| 56 | #557 | `71f2bffc` | 74 | A token that cannot be refreshed is released while valid; a paused run waits a bounded time and ends with a card |
| 57 | #548 | `149f62e8` | 74 | Every subtask result says how it was disposed of |
| 58 | #554 | `7509ca7d` | 74 | The gateway, the supervisor and engine O name no domain a caller was not given |
| 59 | #563 | `cad87001` | Lane 1 | The 0.4.92 notes carry the finance listing's identity as a known issue |

**Cortex in 0.4.92** (added after the tag, 2026-11-25): the chart pins cortex-ui `1660b84`, which is cortex release `cortex-ui-0.4.0` (digest `cf64568d`). The pin is unchanged since 0.4.91.

**Not in 0.4.92:**
- **#506**, an instance name is the whole phrase (74). It is a draft and unreviewed. It goes into the next release, in gov's queue after the pair.
- **#561, #564 and #568**, the finance listing's identity fix (fin and 74). It comes in the next release; its known issue is below.
- **#504**, the classifier's subject and result (74). It was measured and did not help, and was closed unmerged with its branch kept. Its known issue is below.
- **#565**, the database split (saf). It was approved after the set closed.
- **#569** (fin), **#562** (fin, CI only), **#422** (perf) and the drafts.

**Before the roll:**
- **The values diff.** Show Chris the diff against the live release, re-run on this cut's tree with the release's digests, and wait for his approval.
  - The three routing-effort keys, `engineO.env.IAGENT_ROUTING_EFFORT_SUBJECT`, `_VERB` and `_SLOTS`, stay `low`.
  - Measured before the cut, at `f68e5810`: 7 effective values change, besides the digests:
    - `IAGENT_TRACE_MODEL_TEXT`;
    - `FIN_CALENDAR_OVERLAY_DIRS`;
    - `FIN_DATASET_CONTRACT`;
    - the three `supervisorService` keys;
    - engine O's perf pin giving way to the release's digest.
- **Every pod restarts.** The chart version moves, so every pod template changes. List STARTED Dagster runs first: a dead worker holds a slot.
- **Finance needs two hook switches on: `taskGrantSync.enabled: true` (chart default `false`) and `topazManifestLoad.enabled: true` (chart default `false`).**
  - The manifest Job (hook weight 2) creates the `program` type.
  - The task-grant-sync Job (weight 3) then writes the program members. Nothing else in the chart writes them.
  - The sandbox sets both. A deployment with either off has no program member, so finance refuses every program question.
  - The full list is in "What finance needs that is off by default", below.
- **Electric and the BFF roll together.** They read one API secret, and between the two rolls a shape read answers 401 or 502. A deployment that renders without cluster access (GitOps, `helm template | kubectl apply`) sets `electric.apiSecret.name` to a Secret made beforehand. Otherwise the secret rotates on every sync.
- **engine-fin and `FIN_DATASET_CONTRACT`.** A deployment that sets `FIN_DATASET_URN` must set `FIN_DATASET_CONTRACT` in the same values change, or engine-fin refuses to start.
- **`fin_calendar` in the policy repo.** A policy repo delivered by `policyOverlay` adds a `fin_calendar` directory before the roll. Without it, every period is refused (`period_outside_calendar`).
- **`variance_decomposition` 1.4.0.** A deployment's own flow row that names `variance_decomposition` changes `version: "1.3.0"` to `"1.4.0"`, or engine-fin refuses the row and does not boot. First run `scripts/check_measure_verbs.py <policy-repo>/measure_verbs` from the release's checkout: it names every row the release would refuse, and exits 1.
- **The supervisor Deployment (sandbox only).** The roll adds one Deployment and one Service, and registers the Restate deployment `SupervisorAnswer`. `cortexBff.answerPath` is unset, so no answer takes the durable path until a measurement window sets it.
- **Engine O does not roll during a perf run.**

**Known issues at 0.4.92:**
- **The seed CronJob does not apply `program_members.yaml`** (nor `recipient_readers.yaml`).
  - Its hourly run applies six syncs: personas and users, assets, reader grants, ontology compartments, task grants and capability grants.
  - Program membership is written only by the `taskGrantSync` hook, at install and upgrade. So a membership change in the policy repo reaches Topaz at the next `helm upgrade`, not at the next scheduled run.
  - The fix comes in the next release.
- **Short-lived tokens: fixed in 0.4.92 by #557.** A token that cannot be refreshed is released while it is valid, a paused run waits a bounded time, and an expired session ends with a card saying to ask again. Still open:
  - the UI's full-page sign-in, which drops a typed question when the identity provider issues the UI's client no refresh token (cortex's fix);
  - whether the issuer exchanges a held token that has already expired (not measured).
- **The finance listing route takes the person's identity from an unverified email.** The bullet is below; the fix comes in the next release.
- **Questions asking which tables an asset uses are still misrouted. A fix was measured and did not help.**

**After the roll:**
- **One member of one program resolves `can_view_program`.**
  - The program-member sync's own readback runs inside the `task-grant-sync` hook Job. That Job is deleted when it succeeds (`hook-succeeded`), so its log is gone after a good roll. Read the relation directly instead.
  - Run this in the cortex-bff image's working directory, where the seed job runs `python policy/sync/…`:
    ```
    cd policy/sync && python -c "from topaz_sync import TopazClient; c = TopazClient('<topazSeed.topazDirectoryUrl>'); print(c.check('program', '<program key>', 'can_view_program', '<member id>'))"
    ```
  - It must print `True` for one person whom `program_members.yaml` lists under that program.
  - **The control:** the same call for a person not listed must print `False`.
  - A `False` for the member means finance refuses that person's questions about that program.

**The changes:**

- **The sandbox runs engine O's routing calls at low reasoning effort** (Lane 1; the architect, 2026-11-24: "The speed setting passed and stays on. … Put the three routing-effort keys at low in the sandbox values for 0.4.92"). **Values change, sandbox only:** `values-sandbox.yaml` sets `engineO.env.IAGENT_ROUTING_EFFORT_SUBJECT`, `_VERB` and `_SLOTS` to `"low"`. Perf's run 2 measured this setting on the sandbox, and the sandbox has run with it since that roll; this makes the release carry what is live. The chart default is unchanged: unset, which is off. A deployment that wants it sets the same three keys in its own values.
- **The supervisor Deployment, off by default** (Lane 1; invincible-agent ADR-0072 §3). **Chart change:** `supervisorService.enabled` renders `<release>-supervisor`: one replica, the cortex-bff image, Dagster user-code's env, and registration with the Restate admin; the default is `false`, and with it off the render is unchanged. `supervisorService.answerLimit` (default 2) and `supervisorService.queueMax` (no default; an enabled render fails without it) reach the process as `IAGENT_ANSWER_LIMIT` and `IAGENT_ANSWER_QUEUE_MAX`; each overlay sets them from its model-server measurement. **The sandbox turns it on** with `answerLimit: 2` and `queueMax: 4`, from perf's 11-16 sizing. **The roll** adds one Deployment and one Service and registers a new Restate deployment, `SupervisorAnswer`. The BFF's `IAGENT_ANSWER_PATH` is unchanged, so no answer takes this path until it is switched. The semaphore that reads the two envs is perf's #422; until it merges, the envs are set but nothing reads them. **Not yet ready for `networkPolicy.enabled: true`** (gov's review, 2026-11-24; the gate is off in every overlay): with it on, 12 of the supervisor's flows are denied. User-code is already denied 8 of them (fuseki, weaviate, keycloak, neo4j, restate ingress, topaz). Postgres (4 keys) is new, since user-code is allowed it. Before the gate goes on anywhere, the supervisor needs user-code's store ingress rows, postgres first.

- **The BFF's answer path gets a chart key** (Lane 1; the architect, 2026-11-24: "a chart key for the flag on the BFF, unset by default; any value other than the two accepted names refuses at start; and the chart refuses durable unless the supervisor service is enabled"). **Values change, unset by default:** `cortexBff.answerPath` renders `IAGENT_ANSWER_PATH` on the cortex-bff container only when set, and unset answers on Dagster as before. A value other than `dagster` or `durable` refuses at render and refuses the BFF's start; `durable` refuses at render unless `supervisorService.enabled`; and `IAGENT_ANSWER_PATH` hand-set in `cortexBff.env` or `agentFleet.env` refuses, so the chart's checks always apply. A measurement window's overlay sets the key; no shipped values file does.

- **engine-fin reads its fiscal calendar from the deployment, never from a constant** (fin; the architect's ruling, 2026-11-23). **Chart change:** engine-fin reads `FIN_CALENDAR_OVERLAY_DIRS`, and `policyOverlay.components.engine-fin` gains the row `{dir: fin_calendar, env: FIN_CALENDAR_OVERLAY_DIRS, optional: true}`. The sandbox sets the variable to the sample FY26 calendar (`policy/overlays/sample/fin_calendar`), so nothing changes there. **A deployment that sets no calendar has every period refused** (`period_outside_calendar`), and a question over a period window is refused as not in the model. **A private policy repo delivered by `policyOverlay` needs a `fin_calendar` directory BEFORE it rolls a chart carrying this.** Shape and rules: `docs/contracts/finance-overlays.md` section 8.

- **No pod's libraries call the public internet on their own account; engine A's log loses three noise lines** (74; seen on a deployment with no route out). **Chart change:** the release ConfigMap gains `MEM0_TELEMETRY: "False"` (mem0 sent usage events to its vendor's analytics service from every engine using it) and `LITELLM_LOCAL_MODEL_COST_MAP: "True"` (LiteLLM fetched its cost map from GitHub at import and, with no egress, waited out the handshake timeout before using the copy it ships with; no fleet code reads the cost map). A workload's own `env` still overrides either. **Code:** the mem0 Weaviate adapter copies as itself, so mem0's config copy no longer fails and logs `'ConnectionSync' object has no attribute '_client'` (mem0's fallback already returned this same adapter: no behaviour change); the mem0 lookup on engines A and E is recorded as a Langfuse `retriever`, not a span with an `Invalid as_type` warning. Seals render the chart and let each library read the rendered value.

- **Only the BFF can reach Electric** (saf; step 2 of the sync-service exposure plan). A NetworkPolicy `<release>-electric-ingress` admits ingress to the Electric pods from the cortex-bff pods only, on `electric.port`. It has its own switch, `electric.networkPolicy.enabled` (default false: enabling a perimeter is the operator's decision, and the CNI is unmeasured), so it does not wait on the fleet gate `networkPolicy.enabled`. The selectors come from two helpers (`electricComponent`, `cortexBffComponent`) that the Electric and BFF templates also label themselves with; a seal renders both and compares, and a census fails when any other pod names Electric. **Whether this cluster's CNI enforces NetworkPolicy is unmeasured**: the roll has two checks (a call to Electric from a non-BFF pod must fail; the BFF's shape read must answer), each needing approval. Not in the ruled 0.4.91 list; rides the release after unless ruled.

- **`/menu_blocks` is keyed by verb, and serves the declared measures' menu blocks** (74; the architect, 2026-11-22: "/menu_blocks is keyed by verb. Serve finance's menu blocks from the BFF for declared measures."). A placement is keyed by its declaring verb, so distinct verbs may share a subject and archetype; only a verb declared twice is left out and named. When `MEASURE_VERB_OVERLAY_DIRS` is set, the BFF also serves each declared measure row's in-row `menu:` block, declared by the verb engine-fin registers. **Chart change:** with `policyOverlay` on, `components.cortex-bff` gains `{dir: measure_verbs, env: MEASURE_VERB_OVERLAY_DIRS, optional: true}`, so the BFF reads the same measure rows as engine-fin. `values-sandbox.yaml` changes a comment only: the sandbox already gives both pods the env through the shared configmap. With the overlay off and no env set, nothing changes. **Before the roll:** nothing. The response shape is unchanged.

- **The finance source reaches five more cards.** The finance source (`data_provenance`) now reaches the CONTRIBUTION_RANKING, VARIANCE_TREE, SHORTFALL_GRID, COMPETING_MEASURES and FORECAST_MEASURE cards; before, the projector dropped it for every finance tuple but MULTI_SERIES and FLOW_DECOMPOSITION.

- **`/askable_measures` serves the list of askable measures** (74; the architect, 2026-11-22: "A served list of askable measures, through the same mechanism, so a person can discover them", and 2026-11-23: "The askable list names nothing finance-specific and is filtered by the caller's cells"). It is a new BFF route with the same gate and overlay switch as `/menu_blocks`. It lists each declared measure row the caller's cells hold, and each built-in measure from its listing row, through the measure engine's own loader. Each entry carries its verb, name, phrasings and cells, plus `shape`, `unit`, `example_ask` and `group_label` exactly as declared. A built-in declares no shape, and nothing is defaulted. A verb declared on both sides is left out and named in `invalid`, and an unreadable built-in listing is named there too, while the declared rows are still served. Built-in measures are listed whatever `MEASURE_VERB_OVERLAY_DIRS` says; declared rows are read only when it is set. **No chart change**: the BFF's image only. **Before the roll:** nothing.

- **The as-of setting (chart half).** New key `userDeployments.dag-tools.broker.asOf.readers`, default `[]`: the source types the broker reads a data as-of for. The chart refuses a type the pinned broker does not register, and at this pin it registers none. A non-empty list renders `DAG_TOOLS_AS_OF_READERS`, which dag-tools' broker is to read. **The roll:** nothing renders differently; the default is today's 'as-of unavailable'.

- **Two more libraries stop calling home** (74; follow-up to the "No pod's libraries call the public internet" bullet above). **Chart change:** the release ConfigMap gains `DATAHUB_TELEMETRY_ENABLED: "false"` (the DataHub client library uploaded a usage event with an anonymous client id to its vendor's analytics service) and `HF_HUB_DISABLE_TELEMETRY: "1"` (the Hugging Face client library pinged its hub and added installed-framework versions to its user agent). Seals replace the HTTP send and show no request with the rendered value and a request to the host each library names without it.

- **Engine O writes its `routing_decision` row on the live path** (74; the architect, 11-23: "The audit row on the live path"). `/classify_predicate`, the route that picks the verb for a supervisor-routed question, now writes exactly one row per request on every exit: a pick, an UNKNOWN, the Contract B short-circuit, no candidate, a search error and a classifier error. Each refusal or fallback sets its own `fallback_reason`. `user_id` and `entitled_domains` come from the verified binding. Every row, `/search_predicates`' included, gains `endpoint` (the route that wrote it) and `classifier_confidence`/`classifier_reasoning`; on an error exit the reasoning is the exception's type, never its message. `source` keeps its ADR-0015 meaning (the population). The supervisor sends the run id as `request_id`, and an Engine O that has not been rolled ignores it. **No chart change**: engine O's and the supervisor's images. Do not roll it during perf's runs.

- **Electric answers only a request that carries its API secret, and the BFF proxy forwards an allow-list of parameters** (saf; step 1 of the sync-service exposure plan). `electric.insecure` now defaults `false`; Electric reads `ELECTRIC_SECRET` and the BFF reads `ELECTRIC_SHAPE_SECRET` from ONE Secret (`<release>-electric-api`, key `secret`, generated on first install and kept on upgrade by `lookup`; `electric.apiSecret.name` names a pre-made one instead), both by `secretKeyRef`, never a literal. `/electric/shape` forwards only the parameters in `_ELECTRIC_FORWARD_PARAMS` (what `@electric-sql/client` sends); `where`, `replica`, `secret`, `api_secret` and any unknown key are dropped, and the BFF's own `secret=` is added. Roll note: the BFF and Electric must roll together (the chart bump restarts both); between the two, a shape read answers 401/502. Not in the ruled 0.4.91 list; rides the release after unless ruled.

- **A deploy that renders without cluster access must name a pre-made Electric secret** (saf, with Lane 1). The generated `<release>-electric-api` Secret is kept on upgrade by `lookup`, which needs `get` on Secrets in the release namespace for the identity running `helm install`/`upgrade`. A deploy that renders without cluster access (GitOps, ArgoCD, `helm template | kubectl apply`) has no `lookup`, so it must set `electric.apiSecret.name` to a pre-made Secret, or the secret rotates on every sync and Electric and the BFF can roll onto different values. How the work deployment renders is not visible from this repo: an open question for Chris. With `name` set the chart renders no Secret (sealed).

- **Neither Electric nor the BFF writes the Electric secret to a log** (saf, found by the coordinator and gov on #486). Electric 1.0.13 takes the secret only as `?secret=` and logs the query string at `info` (its default), so the chart now sets `ELECTRIC_LOG_LEVEL` from `electric.logLevel` (default `warning`). On the BFF, httpx logs the full upstream URL at INFO; nothing leaked only because boot's `basicConfig()` leaves the root at WARNING, so the `httpx` and `httpcore` loggers are pinned to WARNING explicitly, and the proxy's upstream-error line logs the exception class only. `electric.insecure: true` crashloops Electric by design (insecure plus a secret refuses to boot); do not make the secret conditional on it. Sealed, each with a mutant.

- **`/search_predicates`' routing row records the verified caller** (74; the architect, 11-24: "a routing row records the verified caller, never a user_id from the request body"). Both of its rows, the no-match row and the picked row, now write `user_id` from the verified binding, as `/classify_predicate`'s row already does. Until now they wrote the request body's `user_id`, a label nothing verified. The request keeps that field, but it is no longer written to the row. **No chart change**: engine O's image.
- **Every routing model call is a Langfuse generation, and the subject, verb and slots calls join the run's trace** (74; the architect, 11-24: "Capture the prompts"). Engine O records each of its model calls as one generation: the model and the version the reply names, the sent parameters (temperature, effort, token limits), the token counts, the latency, and the sha256 of the request body sent and of the reply (the text the model returned, not the response envelope, whose per-call id and time would keep two identical replies from comparing). This is always on. The prompt and reply text are added only when `IAGENT_TRACE_MODEL_TEXT` is `on`. Unset means off, and any value other than `on` or `off` refuses engine O's start. A call that joins one already in flight records nothing. The supervisor now sends the run's trace and session ids on `/resolve`, `/classify_predicate` and `/fill_slots`, as it already did on `/plan`. A leg with no person behind it still sends no credential. **Chart change:** none in this PR; the setting is Lane 1's chart PR. **Before the roll:** nothing; with the setting unset no text reaches a trace.
- **`IAGENT_TRACE_MODEL_TEXT`, a deployment setting for model text in traces** (the architect, 11-24). `"off"` by default in the shared configmap; `values-sandbox.yaml` sets `"on"`. Engine O reads it (74's change) to decide whether its Langfuse generations carry the rendered prompt and the reply as text; the hashes and call parameters are recorded either way.
- **Known issue at 0.4.91: an answer stalls when the person's token is near expiry and the deployment cannot refresh it** (Lane 1; the architect, 2026-11-24, from a deployment with an external identity provider and a 10-minute access token). Engines did not refuse the token; the identity vault did.
  - **The margin.** The vault hands an engine the person's token only while the token has more than 60 s left. The setting is `IDENTITY_VAULT_REFRESH_MARGIN_SECONDS` on cortex-bff, default 60; the chart has no key for it.
  - **What makes a token refreshable.** Inside the margin, the BFF asks the issuer for a fresh token by the standard token exchange, presenting the held token. It needs all three of `IDENTITY_EXCHANGE_TOKEN_URL`, `IDENTITY_EXCHANGE_CLIENT_ID` and `IDENTITY_EXCHANGE_CLIENT_SECRET` on cortex-bff. No values file sets them and the chart has no key for them, so a deployment sets them through `cortexBff.env`, with the client secret in its `*.secret.yaml`. The BFF holds no refresh token; the exchange is the only refresh.
  - **Without the exchange,** the run pauses as `awaiting_reauth` and asks again every 10 s (`IDENTITY_REAUTH_POLL_SECONDS`). It fails only when the vault evicts the run's entry at the end of its life, which is `IDENTITY_VAULT_TTL_SECONDS`, rendered from `dagster.runMonitoring.maxRuntimeSeconds` (default 3600 s). The BFF's stream does not count the paused time against its 15-minute ceiling, so it stays open with the run. What the person sees is the UI reloading and dropping the question, not the stream ending.
  - **The minimum workable token lifetime, without the exchange: none is safe at 0.4.91.** A question stalls when the token it was sent with has less life left than the time to the answer's last engine call plus the 60 s margin. The UI renews its token only when 60 s remain (74's read of cortex-ui), so a question can carry a token with about 60 s left, whatever the lifetime. A longer lifetime makes a stall rarer. 74's estimate of the share of answers that pause is D / (L − 60), where L is the lifetime and D the time from question to last engine call. With D ≈ 80 s, the median answer measured on 2026-11-15, that is about 15% at 10 minutes and about 2% at an hour. Use an hour or more; the chart's own realm default is 3600 s.
  - **The reload that drops the question is the UI's, not the vault's** (74's read of cortex-ui's code; not confirmed from a log). When the identity provider issues the UI's client no refresh token, the browser's silent renewal fails about a minute before each expiry, and the UI signs in again by a full-page redirect. A question typed into the chat is lost, with or without an answer running. The provider issuing a refresh token to the UI's client stops it. That fix is cortex's.
  - **With the exchange set,** a run whose engine call falls inside the margin gets a fresh token. Not measured: whether the issuer exchanges a held token that has already expired. If it does not, a run whose next engine call comes after the token's expiry still pauses.
  - **The fix is 74's** (#557, merged for 0.4.92; the architect's proposed ruling, 2026-11-24): release a still-valid token, less a clock-skew allowance, and let the callee check expiry; bound the re-authentication wait, then fail with a card that says the session expired; fail a vault `not_found` at once. The supervisor's redeem loop already fails a `not_found` at once, at 0.4.91 and now; it polls only on `awaiting_reauth`. The endless polling seen after a BFF restart is not that loop, and is not yet explained. Rolling with answers in flight: `docs/runbooks/rolling-a-service.md`.

- **What finance needs that is off by default** (Lane 1; the architect, 2026-11-24 and 11-25).
  - **How it was read:** at the tag `invincible-agent-0.4.91`, and confirmed by rendering the chart in a second configuration: an external identity provider (`keycloak.enabled: false`), a git policy source (`topazSeed.policySource.type: git`), and every other switch at its chart default.
  - **What the render shows:** with those values, engine-fin has no measure-verb directory, and no Job loads the Topaz manifest or writes a program member. With the switches below, each of those renders.
  - Finance has not answered on a deployment other than the sandbox since about 0.4.84. Every release check rendered the sandbox overlay, which sets all of these. **Read this before loading real data.**
  1. **The engine.** `engineFinance.enabled`, default `false`.
  2. **The measure verbs.** `policyOverlay.enabled` (default `false`) with `policyOverlay.ref` (no default: a full sha or a tag).
     - Without it, engine-fin has no `MEASURE_VERB_OVERLAY_DIRS`. It declares no measure and refuses every finance question.
     - With it, engine-fin gets `MEASURE_VERB_OVERLAY_DIRS`, `FIN_INSTANCE_OVERLAY_DIRS`, `FIN_EXPORT_PROFILE_OVERLAY_DIRS`, and `FIN_CALENDAR_OVERLAY_DIRS` (new at 0.4.92). The BFF gets `MEASURE_VERB_OVERLAY_DIRS`.
     - The sandbox sets these variables by hand, to the sample baked into the image.
     - With `networkPolicy.enabled: true`, the git host goes in `networkPolicy.extraEgress`.
  3. **The `program` type in Topaz: `topazManifestLoad.enabled: true`** (default `false`).
     - It loads the chart's manifest at install and upgrade, at hook weight 2, before the program-member sync at weight 3.
     - The seed CronJob also loads the manifest (`topazSeed.loadManifest`, default `true`), but only on its hourly schedule. On a first install, the hook's program-member sync would run before the type exists.
  4. **Program membership: `taskGrantSync.enabled: true`** (default `false`).
     - Its hook Job is the only part of the chart that applies `program_members.yaml`. It runs `program_member_sync`, then `task_grant_sync` and `recipient_reader_sync`, at install and upgrade, and reads back that each member resolves `can_view_program`.
     - The seed CronJob does not apply `program_members.yaml` (a known issue at 0.4.92). A membership change reaches Topaz at the next helm upgrade.
     - *Corrected at the cut: the list read at 0.4.91 said the CronJob writes the program member relations. It does not.*
  5. **The people and their grants.** `topazSeed.enabled`, default `false`.
     - Its hourly run applies six syncs: personas and users, assets, reader grants, ontology compartments, task grants and capability grants.
     - With a git source, set `policySource.type: git` and `git.repoUrl`. Both hook Jobs read the same source.
  6. **The engine's client at the identity provider.** With an external provider, no Job creates `iagent-finance-agent` or the other engine clients. The provider's operator creates them.
  - **Fleet-wide, not finance's alone:** `meshRegistrar`, `primeSubstrate`, `ontologySeed` and `graphHost` are also off by default. What finance loses without each is not yet measured.
  - **Next:** the release checks gain this configuration as a second render, and the operator readiness check (a proposal) reports each link for one person and one program.
- **Electric can run as its own database role, reading only the tables the shapes policy names** (saf; step 3 of the sync-service exposure plan). New switch `electric.db.enabled`, **default off**: a bare render is unchanged. When on, a hook Job (as `postgres`, idempotent) creates `electric.db.role` with a password from the generated-and-kept Secret `<release>-electric-db`, grants `SELECT` on exactly the tables in `policy/electric_shapes.yaml` and revokes every table privilege the role holds elsewhere (one transaction, so the grants follow the list down as well as up) (the chart carries a byte-equal copy, `files/policy/electric_shapes.yaml`, read at render time: an empty list fails the render), makes the publication over them with `REPLICA IDENTITY FULL`, and can revoke `REPLICATION` from the main user (`electric.db.revokeReplicationFromMainUser`, off). The Electric pod then has no `envFrom` and no init container. The role holds `REPLICATION`, which reaches past its `SELECT` grants: it can stream any publication in the database (the Job FAILS if one other than `electric.db.publication` exists) and a physical stream wherever `pg_hba` has a matching `replication` line. The Job keeps the role password out of psql argv and the server log (psql 15+, read from the chart: the render fails below it). Its pod carries component `electric-role`; with `networkPolicy.enabled` the roll needs a `networkPolicy.directCallers` row for it to `postgresql` (none by default). **Roll blockers, unanswered:** step-0 item 2 (does 1.0.13 have a manual-publishing mode) and item 3 (a: publications; b: the `pg_hba` `replication` lines; and what else relies on the main user's `REPLICATION`). Turning it on resets Electric's slot and publication, so clients refetch once. Not in the ruled 0.4.91 list; rides the release after unless ruled.

- **engine-fin: `FIN_DATASET_CONTRACT` is now required whenever `FIN_DATASET_URN` is set** (fin; #426, carrying #409). The finance read of that dataset is held to the contract the key names. The shared contract reader refuses `null_value` (a column declared `nullable: false`) and `non_finite` (a `numeric` or `float` column) for every contract, and engine-fin's own two checks retire into them. A contract's `version_dimension` column is held the same way: a row over a contract that leaves it nullable is refused at load. `values-sandbox.yaml` sets `FIN_DATASET_CONTRACT: "ev_fixture"`. **Before the roll:** engine-fin refuses to start (lifespan `RuntimeError`, "FIN_DATASET_URN is set but the deployment cannot honour it: FIN_DATASET_CONTRACT is required …") on any deployment that sets `FIN_DATASET_URN` without `FIN_DATASET_CONTRACT`; set the contract key in the same values change.

- **A flow row may declare `inputs.dataset.depth`** (fin; step 3). An integer from 1 to the number of levels below the root cuts each path to its first k levels after `per_path` is applied, so totals are unchanged; the verdict states `over k of n levels`. Absent, the flow is drawn at full depth as before. A compare row may not declare `depth` (refused at load): its only-in-A and only-in-B counts are taken over the full paths, so a cut table would disagree with its own verdict. **No chart change.**

- **The "All other" edge of a flow decomposition carries its `members`** (fin; step 4). The sink edge (`node_kind: "other"`) now carries `members`: one `{target, value, value_exact, sign}` per collapsed child, each child's path and absolute signed net, ordered by value descending then target. Their signed values sum to the sink's signed value exactly; an `item` edge has no `members` key, and the rows reach the card verbatim, so no gateway change. `variance_decomposition` goes to 1.4.0. **Upgrade:** a deployment's own flow row that names `variance_decomposition` must change `version: "1.3.0"` to `"1.4.0"`. Otherwise the engine refuses the row at load, naming both versions, and does not boot. Before rolling, run `scripts/check_measure_verbs.py <policy-repo>/measure_verbs` from the release's checkout: it names every row the release would refuse at boot, this one included, and exits 1. It checks rows, not data: step 5's stricter rule refuses data when a row is asked, and the check cannot see it.

- **A flow row that subtracts serves the walk's two ends** (fin; step 5). A `{minus: [a, b]}` row, and a `{compare: ...}` row, gain an envelope key `walk: {start, end}`, each end `{label, value, value_exact}`: for `minus` the start is column `b`'s total and the end column `a`'s; for `compare` the start is version `b`'s and the end version `a`'s. `value_exact` is a plain decimal, and start plus the signed level-1 edges equals end exactly. A column row has no `walk`. A `minus` row may declare `render.walk_labels: {start, end}` (both required, non-empty strings) to label the two ends in place of the column names; it is refused at load on a column or `compare` row. **Stricter rule:** under `per_path: once` a `minus` row's `(a, b)` pair must not vary within a path (before, only `a - b` had to hold). A row that loaded before can now be refused: a frame whose `a` and `b` both vary within a path while `a - b` holds is a 502 `varies_within_path`. **Upgrade:** `scripts/check_measure_verbs.py` cannot see this. It checks rows at load, and this rule refuses data at read, so a folder the check passes can still hit it. After the roll, ask each `once` minus row once and read for a 502 `varies_within_path`. The card does not show `walk` until the projector carries it. No chart change.

- **A measure picked from the askable list is asked the way a board ask is, without the routing calls** (74; the architect, 11-24: "a measure picked from the askable list is asked the way a board ask is, skipping the routing calls"). `/orchestrate` takes a new optional field, `askable_pick: {"verb", "bindings"}`. Before the stream opens, the verb must be on the caller's own `/askable_measures` list as served for the cell this ask runs under, so a pick shown under one persona cannot run under another. A verb that is unknown and one that is withheld get the same 422, and the field sent with `seed_panel` or `answering_artifact_id` is also a 422. The subject comes from the server's list, never from the request. The turn then skips `/route_intent`, `/plan`, `/resolve` and `/classify_predicate` and goes to `dispatch_pre_resolved`, as a board ask does. A fall-back is a visible failure (`askable_pick_fell_back`, `askable_pick_verb_not_visible`), never a route of the label. An ask for an unbound parameter goes to the run with the pick pre-resolved, and the supervisor does not slot-fill the label (new config field `message_is_label`). The list and the ask resolve the persona the same way (the architect, 11-24: "The list and the ask must agree, so both resolve the persona the same way"): `/askable_measures` takes `active_persona` and `active_domains` and resolves them by the ask's own rule (`_resolve_ask_cell`, one derivation shared with `/orchestrate`). With neither, it is the caller's default cell, then the first cell, then none. With either, both are required (400 `incomplete_override`), and a domain not held under the persona refuses the request (403 `cell_not_entitled`), never ignored. The response gains `persona`, `domains` and `cell_source` (`picker`, `default`, `first-cell` or `none`), naming the cell the list is for. **No chart change**: the BFF's and the supervisor's images.

- **A failed answer run ends with a card naming the step that failed and the trace id, on both paths** (74; ADR-0072 §8.1, ruled 2026-11-15: "On a failed run the BFF delivers a failure card naming the step and the trace id; it never stays silent." The architect assigned it on 2026-11-24.) **No chart change.** When a run fails, the stream's `pipeline_error` now carries `failed_step` and `trace_id`, and the stream ends with a card. That is the run's own card when it made one: the final engine check fails after the card exists. Otherwise it is a failure card naming the step and the trace id, and saying so when either is absent. The cause stays `dagster_run_failed` on Dagster and is `answer_run_failed` on the durable path, classified with the other `pipeline_error` causes as a pipeline fault, not an entitlement. A failed run no longer also emits `ui_payload_timeout`.

- **Every subtask result says how it was disposed of** (74; the architect, 2026-11-24: "An ask for a missing program counts as 'did not route'. Add the disposition to what the supervisor returns, so perf can score it."). `execute_subtask` now returns `disposition` beside `route_status` on every path: `route` (dispatched to a specialist), `ask` (an ask card: `route_status` stays `matched`), `abstain`, `fallback` (engine A's fallback) or `infra_error`. The decision point is extracted unchanged into `decide_subtask_disposition`, which a routing-only harness can call after `accept_slots`. No chart change.
- **A token that cannot be refreshed is released while it is valid, a paused run waits a bounded time, and an expired session ends with a card saying to ask again** (74; the architect's ruling of 2026-11-24). The 60 s refresh margin now applies only where the exchange is configured; otherwise the vault releases the token until `exp` minus `IDENTITY_VAULT_CLOCK_SKEW_SECONDS` (default 5), and the callee checks expiry itself. A run paused for re-authentication waits at most `IDENTITY_REAUTH_WAIT_SECONDS` (default 180, read by the BFF; settable through `cortexBff.env`); past it every redemption of the run answers `session_expired` (HTTP 410), the run fails at once, and the card says the sign-in expired and to ask again. An engine's 401 for a token that has itself expired is named as the session, not as an outage. A `not_found` from the vault still fails the run at once. **No chart change.**

- **The gateway, the supervisor and engine O name no domain a caller was not given** (74; the architect, 11-24: "remove the legacy 'maintenance' default from the gateway's run config, the supervisor's fallback and engine O's request default. A caller with no domain gets no domain named, never one they may not hold. Fix the log line that prints it."). The gateway's run config carries no `domain` unless one is given. The supervisor sends `/plan`, `/resolve`, `/classify_predicate` and the specialist dispatch no `domain` when the caller has no entitled domain, where it sent a fixed literal before. Engine O's `PlanRequest`, `ResolveRequest` and `ClassifyPredicateRequest` default `domain` to none. The subject and predicate prompts name no domain when none is given. When a domain is given, both prompts render byte-identically to before (sealed against a golden), so every measured question is unchanged. The supervisor's fan-out log now prints the run's entitled domains, the ones routing reads, in place of the echoed legacy value, and tasks no longer carry an unread `domain`. Not covered here: engines N and W still apply their own default when no domain is sent, and there it is a graph label and search filter as well as prompt text, so removing it is a design change and is recorded as a follow-up, with engine O's `/classes` graph read and the interview path's defaults. No chart change.

- **Known issue, at 0.4.91 and still in 0.4.92: engine-fin's program listing takes the person from an email in the request, not from a verified token** (Lane 1; the architect, 2026-11-25: "the finance listing route takes identity from an unverified email").
  - **What happens.** `/enumerate_instances` and `/resolve_instance` choose the programs to show from the request body's `user_email`. Neither route reads the caller's bearer. So any workload that can reach the engine-fin Service can name another person's email and get back the programs that person may see, by name and identifier.
  - **Nothing in the chart limits who reaches engine-fin.** The engines' NetworkPolicy is egress-only, and `networkPolicy.enabled` defaults to `false`.
  - **The fix for the finance listing route comes in the next release.** It is a pair of PRs that land together: fin's, which makes engine-fin's two routes take the person from the verified bearer, and 74's in engine O.

## 0.4.91 — 2026-11-21

**0.4.91 is 0.4.90 (`36393237`) plus the 64 merges below, `36393237..bee9cbb6`, merged by sha in this order. The set was closed on 2026-11-20; #498 (a dev dependency, no runtime change) joined it on the architect's order of 2026-11-21.**

| order | PR | merge | lane | what |
| --- | --- | --- | --- | --- |
| 1 | #430 | `638cdffc` | Lane 1 | The three citation checks pass: qualify cross-repo cites, scan tracked files only |
| 2 | #443 | `171e53ff` | saf | Store the review domain on the receipt; put the range scope in the query (supersedes #407) |
| 3 | #400 | `03eb71db` | gov | Docs gate: name the defect test for what it tests (a defect is a deny) |
| 4 | #432 | `4b04940b` | saf | Declare GET /me/queue and /me/needs_you in the endpoint-gating manifest |
| 5 | #441 | `147bda29` | 74 | A promotion starts its kind's declared review workflow, once (B2; dormant until the SDK pin) |
| 6 | #375 | `136793de` | fin | An asset answer cites the as-of and ticket id of the read it computed over |
| 7 | #434 | `20a18158` | 74 | The NetworkPolicy seal reads accepted-issuer lists as compared strings, not destinations |
| 8 | #438 | `6b3e8efd` | Lane 1 | pre-push reads the Lane trailer from git's trailer parse, not the whole message |
| 9 | #433 | `d3b4654a` | Lane 1 | Routing reds A, B and C: give the fakes a run, read the right emit, exempt one re-raise |
| 10 | #435 | `18b8ac46` | 74 | An advisory suite job on every PR splits the reds into known and new |
| 11 | #408 | `e7c79e73` | saf | Record an approved access grant in a ledger, not in a file in the pod |
| 12 | #412 | `329a5533` | saf | The seed reads the approved-grant ledger: the one pruner keeps approved grants |
| 13 | #414 | `7f341e38` | saf | engine-r grant path: exclusion set, two-approver quorum, ledger backfill, add-only apply |
| 14 | #446 | `1f22907f` | Lane 1 | 0.4.90 notes: who engine O believes; the CHANGELOG opens 0.4.91 as not yet cut |
| 15 | #437 | `9f4ec2b7` | Lane 1 | canvas/seed refuses a domain the caller does not hold, as /orchestrate does |
| 16 | #447 | `861d3c5e` | 74 | known_reds: drop the entry for a parametrized id that no longer exists |
| 17 | #439 | `b876e5ac` | saf | A re-grant is its own approved act: the latest act on a grant wins (DRAFT) |
| 18 | #440 | `8924ebc0` | saf | A revocation is effective at once: the BFF removes the one revoked reader (DRAFT) |
| 19 | #427 | `47548f46` | 74 | Serve the menu: GET /menu_blocks, with where-used's block as its first row |
| 20 | #442 | `4ef6e3ae` | Lane 1 | Tests that call a live cluster are marked live and leave the default run |
| 21 | #448 | `b1e42ff5` | 74 | Where-used serves the "no source" reason for a column it cannot fill |
| 22 | #450 | `d2bd3b42` | 74 | The review serves an abstention's reason and its candidate dispositions |
| 23 | #451 | `097c59a9` | 74 | The contract pin asserts on the payload the builder builds |
| 24 | #449 | `fb2c7905` | 74 | The review keeps its source reference; its evidence resolves from it |
| 25 | #452 | `c4e88dea` | 74 | Engine O binds the verified caller, never the request body |
| 26 | #453 | `020eb089` | saf | Declare POST /access_grants/revoke in the gating manifest |
| 27 | #454 | `a0811d24` | saf | Clear a stale receipt domain where a task is filed, not where one is found |
| 28 | #456 | `0f6945a5` | 74 | Drop the netpol known reds fixed by #434; advisory flags merged-PR citations as stale |
| 29 | #457 | `d566f030` | saf | The viewer double imports the case projection instead of borrowing it (q2b) |
| 30 | #455 | `d6375304` | saf | A backfill proposes the row of a key's latest act |
| 31 | #459 | `2ee1e731` | saf | The domain-key census declares its one read by function, with a reason |
| 32 | #460 | `9dca8494` | 74 | Q6's fill_slots arms call engine O as a verified caller, as #452 requires |
| 33 | #458 | `2c83d64d` | 74 | Engine O honours a declared delegation: a service acts for a person only with a policy row |
| 34 | #461 | `601361ac` | saf | The case-runner census decides POST /access_grants/revoke subject |
| 35 | #462 | `84e5592a` | saf | The census sorts hits by line and seals the path in its key |
| 36 | #463 | `a1696ce7` | 74 | The tests #452 left red now call engine O as a verified caller |
| 37 | #464 | `5f19b5bb` | saf | The census seals its stale arm: the message names the entry and both counts |
| 38 | #465 | `1654dcc4` | 74 | Engine O /plan: an unparseable planner answer degrades; no 502 leaks the prompt |
| 39 | #466 | `44909336` | Lane 1 | 0.4.91 pins: fleet to dag-tools 0.17.0 and iagent-mesh SDK v0.9.25 |
| 40 | #467 | `332fa062` | Lane 1 | Pin data_analyst to dag-tools v0.17.0, on its own |
| 41 | #470 | `7c79a6c1` | 74 | The refusal envelope forwards the producer's plain-language message |
| 42 | #471 | `8673deb2` | 74 | A review suspended under the live release replays its artifact_uri write |
| 43 | #468 | `f6a017ce` | fin | engine-fin: a program is an instance row a deployment declares |
| 44 | #469 | `36f3451a` | perf | init_baml_client returns the client unconfigured when with_options fails (the #431 reds) |
| 45 | #472 | `addc97ed` | Lane 1 | The root's dag-tools note names the pins the two engines carry today |
| 46 | #474 | `e5ee97df` | Lane 1 | The SDK contract tests read the installed iagent_mesh, not a sibling checkout |
| 47 | #473 | `28e4b691` | 74 | Three seals catch up with 74's merged #470, #458 and #427 |
| 48 | #476 | `384b4810` | perf | Declare packaging in the dev dependency group (fixes the import-census red from #425) |
| 49 | #475 | `77dd101f` | saf | The person-guard census declares its one identity comparison by function |
| 50 | #480 | `141eed43` | Lane 1 | known_reds: name every site in three causes; retire the self-sustaining anchor red |
| 51 | #478 | `0d6aef85` | 74 | The input-declared pool upper-cases its scope, and the caller census names it |
| 52 | #479 | `fc9ebaf9` | 74 | Neo4jGraph declares is_safety_critical and never answers it |
| 53 | #481 | `91305a37` | Lane 1 | Re-issue a grouped review from its own source reference |
| 54 | #482 | `9a2e555f` | Lane 1 | Propose the identity prefix: one realm, many instances (PROPOSED) |
| 55 | #483 | `a925b320` | Lane 1 | Fold gov's notes into the identity-prefix proposal (still PROPOSED) |
| 56 | #477 | `77222c6b` | 74 | A renderer is never a routing candidate, and dispatch abstains if one arrives |
| 57 | #484 | `ea32374d` | Lane 1 | Record the architect's ruling on identity-prefix question 1 |
| 58 | #393 | `06f8ac8d` | fin | The shared reader withholds personal_data columns by default |
| 59 | #485 | `0c97936e` | Lane 1 | Pin cortex to 1660b84 for 0.4.91 |
| 60 | #487 | `08ce14f9` | Lane 1 | The fleet on SDK v0.9.26, and where_used serves its row (0.4.91) |
| 61 | #488 | `8e5e3655` | fin | Pin the contract reader's template copy to dag-tools v0.17.0 |
| 62 | #498 | `97944822` | fin | Declare polars as a dev dependency: the import census is green again |
| 63 | #490 | `81f5035a` | 74 | Engine O's resolve fan-out carries the person as themselves (Q2) |
| 64 | #499 | `bee9cbb6` | Lane 1 | CHANGELOG 0.4.91: bullets for #478, #481 and #393 |

**Before the roll:**
- Show Chris the values diff against the live release, re-run on this cut's tree, and wait for his approval. Measured before the cut (`8e5e3655`): 7 effective values change: the frontend, central-gateway and user-deployment digests; `domainBroker.meshSdkVersion` v0.9.20 -> v0.9.26; the `menu_blocks` (cortex-bff) and `fin_instances` (engine-fin) overlay directories; and the sandbox's `FIN_INSTANCE_OVERLAY_DIRS`. pub-tools is unchanged.
- The chart version moves, so every pod template changes and every pod restarts. List STARTED Dagster runs first (a dead worker holds a slot).
- #477: Predicate rows with an empty `endpoint_url` that are not `rendersAs` must count 0. Lane 1 read the Weaviate `Predicate` collection from engine O's pod at 2026-11-21 05:02Z: 0 (170 rows; 86 with an empty `endpoint_url`, all `rendersAs`).
- The `access-revokers` group (revocation, `policy/groups.yaml`) is live in the sandbox directory: Chris synced it before the roll, as a new group requires.
- **Roll order: the BFF before the Topaz seed job.**
- #481: the roll re-issues nothing. A grouped review is re-issued only by a later call that names `reissue_of`.

- **The person-guard census declares its one identity comparison** (saf; master was red since #414). `grant_flow.backfill_ledger` compares the repository identity's `Auth-Via` header with `"service"`; it is not an Initiator kind and is already allowlist-shaped. The matcher stays broad (a copy written as `initiator.role == "service"` is still caught); the row is declared by (path, function) with a count and a reason, checked both ways. Test only.

- **The case-runner census decides `POST /access_grants/revoke`** (saf; master was red since #408 added the route). The census flagged `subject` as a person-shaped field. It is the OWNER of the grant being revoked, not a principal the caller acts for; the actor is the caller, asked `can_invoke mesh:revokeAccessGrant`, and no service identity is in the `access-revokers` group. The field is EXCLUDED with that reason, backed by a seal that the case runner is refused at the gate (403 `not_entitled_to_revoke_access`, nothing recorded) and a control that a revoker records. The exclusion is agreed by gov 11-19 (#461, comment 7014541192); architect's agreement pending. Test only; no chart change.

- **engine-o: the input-declared pool upper-cases its scope like its two siblings** (74; #478). `_input_declared_pool`, resolve's input-declared grounding, is the third caller of `predicate_hybrid_search`. It handed the bound grant over as-is, while `/search_predicates` and `/classify_predicate` upper-case it first. The incumbent's domain filter is case-sensitive and the mesh arm's is not, so a lower-case scope made the two arms return different rows. The census in `test_the_migrated_predicate_route_returns_the_same_rows` now names all three callers. Both of 74's known_reds lines leave in the same PR. No chart change.

- **A grouped review can be re-issued from its own source reference** (Lane 1; #481). Restate workflow keys are single-use, so a review that fails when decided cannot be driven again under its old key. `POST /reviews` takes an optional `reissue_of`. The BFF re-composes the workflow id from the request and **the token's** approver. It refuses 422 `reissue_source_mismatch` unless that id equals `reissue_of`, and it refuses 409 at the two conflict sites, classified `CONFLICT` in the refusal ratchet. `human_tasks.supersede_open_task` records `superseded_by` on the old task. The OpenAPI is regenerated. **Without `reissue_of`, nothing changes:** the forwarded body and the idempotency key are as before. The roll re-issues nothing. Re-issuing the sandbox's failing reviews is a separate, sandbox-only act after the roll, touching only the reviews a journal read confirms.

- **engine-fin: the shared contract reader withholds columns a contract marks personal_data by default, and refuses a finance row that names one (#393).**

#443 changed chart content after the 0.4.90 cut, with no pending entry, so master's chart seal refused it (build `171e53ff`, "Refuse to publish a chart whose version did not move"). This entry declares the owed bump.

- **The topaz-seed CronJob reads the approved-grant ledger, so the one pruner keeps approved grants**
  (saf; the architect, 11-16: "one pruner, the seed"; ships with the access-ledger PR #408 in this
  release, so no deployment gets one without the other). The seed's `grant_sync` input is now
  committed policy UNION the `access_grant_ledger` rows that policy does not yet name; without it
  every tick would revoke each grant approved at runtime. The seed reads `entry` and applies the
  ledger's REVOCATION rows through the same `union_grants` as the BFF: a revoked grant (ledger or
  committed) is absent from what the seed syncs and the seed prunes the reader; a ledger grant whose
  asset has gone is skipped alone and reported. This PR must merge after #408 (its diff includes
  #408 until then): a seed that read a revoke row as a grant would restore revoked access. The ledger read FAILS CLOSED: if the store
  cannot be read grant_sync exits 5 having applied and pruned nothing; the other syncs still run that tick (they do not depend on the ledger) and the Job then exits 5 at the end, so it fails visibly.
  A ledger table that does not exist yet is an empty ledger. **Chart change:** the Job gains
  `PROJECTOR_POSTGRES_DSN` (host, port, db and user from the chart's pg helpers; the password by a
  `secretKeyRef` to `BPMN_POSTGRES_PASSWORD`, never the whole secret) and the seed image, which is the
  cortex-bff image, already carries `psycopg2-binary` (root `dependencies`). The seed is off by default
  and in sandbox; at work (`policySource.type: git`) it is on, so this is the roll that matters there.
  **Not rendered by this PR:** with `networkPolicy.enabled`, Postgres ingress admits only the
  listed components; the seed would need a `directCallers` entry for `postgresql` (the gate is off
  today).


- **An approved access request no longer writes a file in the pod** (saf; the architect, 11-15).
  `POST /human_tasks/{id}/act` with `approved` on an `access_request` now records the grant in a new
  Postgres table `access_grant_ledger` (subject, asset, kind, entry, requested_by, granted_by,
  reason, task_id, granted_at; `entry` is `grant` or `revoke`; primary key subject+asset+kind+entry,
  so a second approval keeps the first approver and a second revocation the first revoker),
  then applies committed policy plus the ledger to the directory through the same `grant_sync`
  (validate, prove the negative, sync, readback), called in process as `grant_sync.run`. The BFF
  re-applies the ledger at startup, so a restarted pod keeps every approved grant. The table is created
  by the BFF's existing startup migration (`CREATE TABLE IF NOT EXISTS`). **Upgrade note:** grants
  written to a pod's `asset_grants.yaml` before this roll were lost with the pod (or live only in the
  directory); they are not in the ledger. `scripts/report_access_grants.py` lists ledger grants and
  directory `reader` relations that committed policy does not name; run it after the roll with the
  directory URL set and decide each hand-written one (re-approve it, or commit it). Until ADR-0062's
  engine-r path commits a grant, the ledger row and the `iagent.audit.grant_write` line are its record.
  **The BFF only ADDS readers; the seed is the one pruner** (ruled 11-16): both the approval apply
  and the startup re-apply call `grant_sync.run(..., prune=False)`, so a restart never revokes a reader
  that the policy source asserts and the image copy lacks. **Removing a grant from committed policy
  revokes a COMMITTED grant at the seed's next tick, and does NOT revoke a ledger grant: a ledger
  grant is revoked by a revocation row** (below). **Ships with the seed-reads-the-ledger PR in the same release:**
  the seed CronJob (the pruner) must read the ledger too, or it revokes an approved grant at its next
  tick; no deployment gets one without the other. Chart values are unchanged here.
- **Revocation is a row in the same ledger, never a deletion** (saf; the architect, 11-16). New
  `POST /access_grants/revoke` `{subject, asset, kind, reason}` appends an `entry = revoke` row naming
  the grant, who revoked it, when and why; the grant's own row is untouched. Effective access is
  committed policy + ledger grants - ledger revocations, computed by one function
  (`grant_sync.union_grants`) that the BFF and the seed both call; a revocation removes a committed
  grant too. A revocation is in force until a re-grant act, not for ever: approving an access request
  for a revoked grant is a new act and is recorded (the latest act on a key wins; see 0.4.90, which
  replaces #412's 409 `grant_revoked` refusal). The route refuses 403 unless the caller holds `can_invoke(mesh:revokeAccessGrant)`: a
  new row in `capability_grants.yaml` granted to a new capability-only group, `access-revokers`
  (sandbox member: alice, as a fixture). **Upgrade note:** the membership is a `users.yaml` change, so
  it needs a hand-run `topaz_sync` before anyone can revoke; until then the route answers 403 to
  everyone. The directory loses the reader at the seed's next sync (the BFF never prunes), and the
  route says so (`effective: at the next seed sync`). A database that already holds a
  `access_grant_ledger` from an earlier build of this PR (no `entry` column) needs the table
  dropped before the roll; no release carried it.
- **A re-grant is its own approved act; the latest act on a grant wins** (saf; the architect, 11-16;
  DRAFT, ships after #408 and #412 and replaces #412's 409 `grant_revoked`). Each grant and each
  revocation is a row of its own in `access_grant_ledger`, ordered by a server sequence (`seq`), never
  by clock time. The latest act per (subject, asset, kind) is the state: revoked then approved again is
  in effect again, and the approval is the full approval (the same rail as any access request). A
  second grant of a granted key, or a second revoke of a revoked one, adds no row (the first approver
  stays). The seed and the BFF read the ledger through one `union_grants`. **Schema note and upgrade
  path:** the table's key changes from (subject, asset, kind, entry) to `seq BIGSERIAL`. The BFF
  migration upgrades an existing table in place, once and idempotently, at its first start: it adds
  `seq`, numbers every existing row with grants BEFORE revokes (so every key a #408/#412 build had
  revoked is still revoked), then drops the old key. No data is lost and nothing is applied by the
  migration. **Order the roll:** the seed selects `seq`, so a seed that runs before the BFF has
  migrated reads an unreadable ledger and exits 5 (nothing applied, nothing pruned: the safe
  refusal) until the BFF is up; roll the BFF first. Not run against a live Postgres in this PR
  (tests use a fake of the table); the upgrade block should be rehearsed on a copy first. Two
  concurrent approvals of one key can both append (harmless: the latest act is the same).
- **A revocation is effective at once** (saf; the architect, 11-16; DRAFT, on top of the re-grant
  PR). `POST /access_grants/revoke` records the act, then the BFF removes that ONE reader relation from
  the directory (a single delete of `dataset:<asset>#reader@user:<subject>`; it lists nothing and
  prunes nothing, the seed stays the one pruner of everything else). Removed: 200 `effective: now`.
  The directory could not remove it: **202** `effective: not yet`, `removed: false`, the act still
  recorded and never shown as done; the removal is retried three times in the call, again at every BFF
  start (for each key whose latest act is a revocation), whenever the request is repeated, and by the
  seed's next sync. A re-grant that lands between the record and the removal keeps its reader (the latest
  act is re-read before each attempt and again AFTER the delete; if it is now a grant, the one reader
  is put back and the answer is `superseded` with `restored: true`; if the put-back fails the answer
  says `restored: false` and the startup re-apply and the seed's next sync restore it). The
  response codes of the route change (202 is new); `cortex-bff.openapi.json` is regenerated (the
  description only). No schema change, no values change.
- **Roll overlap: an access request approved on the old BFF pod after the migration is not recorded**
  (saf; gov's review of #439). While the old and the new BFF pods both run, the new pod has migrated
  `access_grant_ledger` to the `seq` key; an approval that lands on the OLD pod after that finds a
  table its build cannot write, so the task is closed and the grant is NOT recorded
  (`grant_written: false` in the answer). Nothing is applied for it. Re-approve any request whose
  answer says `grant_written: false`; to avoid the window, roll the BFF in one step (scale the old
  pod down before the new one migrates) or hold approvals during the roll.
- **An approval names an asset that exists, and a stale ledger row stops nothing** (saf; the
  architect, 11-16). Approving an access request whose asset is not in the directory is refused 422
  `asset_not_in_directory` before the task is resolved or anything is recorded (503
  `directory_unavailable` when the directory cannot be asked); the task stays pending, so it can be
  rejected. A ledger grant whose asset has since disappeared is skipped alone and reported (a
  `SKIPPED ledger grant` line, and a warning in the BFF log); every other grant, and every revocation,
  still applies. A dangling COMMITTED grant still refuses the whole run (exit 3), as before.
- **The BFF's grant-apply report no longer redirects the process streams** (saf; gov's finding).
  `grant_sync.run` takes `out` / `err`, so two approvals at once each keep their own output (the
  redirect was process-global and gave one of them a dead buffer). Found on the way: the BFF loaded
  `grant_sync.py` from its file without registering the module, which fails at the module's dataclass;
  the loader now registers it first.

- **A backfill proposes the row of a key's latest act** (saf; #414's follow-up now that #439 is in).
  `backfill_ledger` chose, for each key, the last grant row in the order the caller listed them, so a
  re-grant after a revocation could be proposed under the earlier approver's name. It now takes each
  key's latest act through `grant_sync.latest_acts` (the ledger's `seq` order, the function the seed and
  the BFF already use). The `grant_flow` and `human_tasks.desired_grants` docstrings say "resolved by
  the latest act" instead of "minus the ledger's revocations". Engine code only; no chart change.

- **A call that finds a promotion task already open is no longer refused by the stale-domain clear**
  (saf; gov's should-fix on #443). The 0.4.90 entry says the clear runs before filing and a clear
  that cannot land answers 503 `receipt_domain_unwritten`. That held for a call that FILES a task,
  but the clear also ran before the find, so a call for an already-open task could be refused
  "nothing was filed" when it files nothing. The clear now runs immediately before the task is
  registered: a find answers `ALREADY_FILED` (the post-filing note repairs the stored domain or
  logs, and never refuses), and a filing still fails closed with the same 503 and nothing registered.
  Behaviour change in the BFF only; no chart change.

## 0.4.90 — 2026-11-18

**Who engine O believes (the architect, 11-19):**
- Engine O trusts the identity named in a request that reaches it from inside the cluster.
- The BFF always overwrites that identity from the verified token, both on its direct calls and in the supervisor run config it launches.
- **A deployment must keep the Dagster web page behind sign-in**, since a run launched there names any identity it likes. It **should run with `networkPolicy` on**, so only the BFF and the supervisor reach the engines.
- Lane 74's fix, which makes engine O take the identity from the verified caller, leads 0.4.91.

**0.4.90 is 0.4.89 (`029166db`) plus the ruled 11-17 train, `029166db..e6d0224a`, and the cortex re-pin to `be1d177` in this cut. The train is #415, #416, #417, #418, #419, #423, #424, #425 and #431, and nothing else; #421 and #429 are docs. The roll waits for Chris's approval of the values diff against the live release.**

| order | PR | merge | what |
| --- | --- | --- | --- |
| 1 | #415 | `85a29b75` | perf: W3C Trace Context at the door, no model text in spans, provenance-telemetry 0.2.2 |
| 2 | #421 | `02657a1e` | Lane 1: the 0.4.89 notes name the run-limit default change (docs only) |
| 3 | #423 | `7d242b87` | Lane 1: pub-tools gets the variable names its code reads |
| 4 | #424 | `f6653b00` | Lane 1: AGENTS.md, the sessions rule names pub-tools (docs only) |
| 5 | #429 | `74e26cce` | Lane 1: the 0.4.88 and 0.4.89 notes name tracing client 5 at work (docs only) |
| 6 | #416 | `9d8fb58d` | 74: `/fill_slots` reads a stringified slots reply, so an as-built where-used question is refused |
| 7 | #417 | `39372e75` | 74: a probe that names any backend render row a served frontend menu lacks (no runtime change) |
| 8 | #418 | `b7a7c512` | 74: a name known only in another domain abstains as `domain_scope_excluded`, named only to a caller entitled to that domain |
| 9 | #419 | `e620f675` | 74: obsolescence deciders hold a SUSTAINMENT_ENGINEER cell in SUSTAINMENT (policy) |
| 10 | #425 | `fe197c9b` | perf: the Langfuse client is capped below 5 in every lock |
| 11 | #431 | `e6d0224a` | perf: reasoning effort on the subject, verb and slots calls, read from configuration and off by default |
| — | this cut | — | cortex `52cc9a6` -> `be1d177`, frontend digest `d02e6481` (see `values.yaml`) |

#418 rides at `1e3841b5`, not the `f1ab4744` first ruled. It carries the same code plus two commits: its seal imports engine O in the package form (`204a4599`), and engine O imports `notice_parts` and `where_used` package-first (`1e3841b5`). The second removed the two Q8 reds that `f1ab4744` added by test order. Chris's go of 11-18 took #418 once lane 74 reported it green with its entitlement guard. The merged tree is identical to the trial tree that failed only master's own 59 reds.

**Before the roll:**
- **At work:** confirm that the Dagster web page is behind sign-in before upgrading, and prefer `networkPolicy` on (see "Who engine O believes" above). #418 adds one more identity-named lookup in engine O, so a request from inside the cluster that skips the BFF can learn which domains a named person holds.
- Show the values diff against the live release (the cortex digest, the pub-tools variable names from #423) and wait for Chris's approval. #431 adds a commented-out block only.
- The chart version moves, so every pod template changes and every pod restarts. List STARTED Dagster runs first (a dead worker holds a slot).
- #425: the docs engine image installs a Langfuse client below 5 again, which work's self-hosted server (3.165.0) accepts.
- #418: engine O reads the caller's full entitlement from the directory (`TOPAZ_DIRECTORY_URL`, from the shared configmap) on the out-of-domain path only. A directory it cannot reach fails closed to a plain not-found. A deployment that turns on `networkPolicy` must give engine O egress to the directory port, or the out-of-domain answer never names a domain.

**After the roll:**
- #419 (ruled 11-17; this supersedes the PR body's "sync, then roll"): Chris hand-runs `topaz_sync` from the NEW cortex-bff pod, `--dry-run` first. The group `obsolescence-deciders` already exists and `task_grants` is unchanged, so no roll hook depends on the sync. Until it runs, the picker does not offer SUSTAINMENT_ENGINEER, and "Acting as" on a notice or where-used question reads SAFETY_ENGINEER, as on 0.4.89.
- #417: run `scripts/probes/served_render_menus.py` inside the presentation engine's pod. Exit 0 is no gap, 1 a gap, 3 unreachable.
- #415: perf checks that a `traceparent` sent at the door is the trace the BFF's spans join.
- #431: every setting stays off. Switching one on is a separate values change, made with the routing baseline's before-and-after in hand.
- Cortex: no question is sent until the entitlement list has loaded; the Tasks badge needs #386, which 0.4.89 carries.

### The 0.4.89 upgrade notes name the run-limit default change
- 0.4.89's "Before the roll" note for #391 now says that the chart default for Dagster's run limit changed from 2 to 6. A user-values diff does not show this change. Docs only; the render is unchanged.

### The 0.4.88 and 0.4.89 upgrade notes name tracing client 5 at work
- Both notes now say that docs_agent carries the Langfuse client 5.2.0, which work's self-hosted Langfuse server (3.165.0) does not support. Client 5 needs a server on v4.59.0 or later. #425 caps the client below 5 in every lock for 0.4.90. Docs only; the render is unchanged.

### pub-tools gets the variable names its code reads
- The pub-tools code location and broker set `PUBLOG_S3_BUCKET_URL: "s3://publog-lake"` instead of `PUBLOG_S3_BUCKET`, and the code location sets `DATAHUB_GMS_URL` instead of `DATAHUB_SERVER`. pub-tools reads only the new names, so the old ones were ignored, and pub-tools ran on code defaults equal to these values. Behaviour is unchanged; the two pub-tools pods restart because their env changed.
- `tests/test_pub_tools_chart_env_is_read_by_its_code.py` renders the chart and fails on any variable set on pub-tools that its code does not read. It names each variable's reader by pub-tools or dag-tools commit.

### The receipt carries its review domain (#407)
- **The receipt carries its review domain, so a range export's scope sits in the query** (saf; the
  architect, 11-15: "store the domain on the receipt so the scope sits in the query, with a bound on
  pages read"). `ingest_status_projection` gains a nullable `domain TEXT` and the index
  `idx_isp_domain_created (domain, created_at, id)`; the migration is `ADD COLUMN IF NOT EXISTS` /
  `CREATE INDEX IF NOT EXISTS`, applied by the BFF at startup (log line
  `ingest_status_projection migration applied`), so a re-run changes nothing. The column is written
  when a document-promotion task is filed against `document_promotion:<DOMAIN>`, and back-written by
  the first range that meets an old row. **Upgrade note for existing rows:** every row that exists
  at the roll has a NULL `domain`. NULL means "no task has said", and the range query always returns
  NULL rows, which are resolved the old way (decision record, else the open task's audience) and
  written back. No backfill job is required, and no notice is dropped while rows are NULL; the first
  range over old receipts is as slow as before, the second is not. **On the first wide range after the
  roll, a 422 `export_range_scan_bound` is possible while old rows are being written back; a retry
  makes progress** (each row read is written before the bound is checked). A receipt that resolves to
  no domain (no decision record, no task) is marked `<none>`, a value that is not a domain: `set_domain`
  refuses it and the query strips it from the caller's domains, so no cell can match it. Such a row
  leaves every later scan, and a promotion task filed later overwrites the marker. The range derives
  every receipt's domain with the one function the preflight uses and treats the stored column only as
  a query filter, so a notice whose task was superseded or expired without a decision is dropped alone
  and never fails the export. The filer retries a failed domain write three times, then repairs the
  row to NULL (resolved again next time), and only then logs it: that write runs AFTER the task is filed and never fails the call. The strict step is the clear BEFORE filing: a stored domain that differs from the task's is cleared first, and if the clear cannot land nothing is filed and the call answers 503 `receipt_domain_unwritten`. The
  page bound (40 pages) caps one range at about 20,000 receipts read. `POST /ingest/export/notices`
  by `range` reads at most `_EXPORT_RANGE_MAX_PAGES` (40) pages of receipts, then answers 422
  `export_range_scan_bound` stating the bound and no count. Chart values and endpoints are unchanged.
  `ingest_status_projection`'s Electric shape serves the same rows (identity-scoped) and now carries
  `domain` as one more field; its filter does not use it.

## 0.4.89 — 2026-11-16

**0.4.89 is 0.4.88 (`4525a1cf`) plus the 11-15/11-16 train, `4525a1cf..36968d59`. The roll waits for Chris's approval of the values diff against the live release, after lane 74's hand-back.**

| order | PR | merge | what |
| --- | --- | --- | --- |
| 1 | #376 | `f5e58d23` | Lane 1: engine-r refuses a commit under `sessions/` (`review: closed`); the lane census dates packets by filename |
| 2 | #374 | `4fe860a3` | 74: the provenance tripwire pins v0.9.19's shape; master green again (no runtime change) |
| 3 | #385 | `d5ebdfde` | Lane 1: `topaz_sync` deletes a user declared retired in `users.yaml`, with its relations |
| 4 | #380 | `32838458` | Lane 1: board item, TI page 2 invisible to `find_tables` (no runtime change) |
| 5 | #382 | `0c9b3389` | perf: spans for engine-o's `/route_intent` and the analyst's model calls |
| 6 | #378 | `efdbc1b2` | fin: the dataset-contract reader moves to `agent_fleet/utils`, shared and unchanged |
| 7 | #347 | `01f87610` | Lane 1: ADR-0068, the edge tier (Proposed; no runtime change) |
| 8 | #381 | `9d6d8902` | gov: the docs gate's Topaz test doubles answer with a real `httpx.Response` (no runtime change) |
| 9 | #383 | `b94a3e62` | fin: the shared reader reads the multi-document form, `scope: none`, and holds rules once |
| 10 | #379 | `c39be1e4` | Lane 1: ADR-0070, manufacturing traceability (no runtime change) |
| 11 | #387 | `f7c3cf2a` | fin: the reader accepts producer-checked rule names it never raises |
| 12 | #386 | `2c69d256` | saf: per-viewer tasks, `/me/queue`, `/me/needs_you`, delegated queue reads (ADR-0068 s6) |
| 13 | #388 | `fb5f3312` | Lane 1: board item, a failed answer run never delivers its card (no runtime change) |
| 14 | #389 | `f431cb99` | Lane 1: `ORDER BY ?dmc ?dm` in the fault-walk verb; the node-to-DMC join sealed |
| 15 | #391 | `3485d3bb` | Lane 1: each Dagster code location gets its own run slots |
| 16 | #392 | `2d27e27d` | Lane 1: the review-start gate (`ENABLE_DISPOSITION_AUTHZ`) is on by default |
| 17 | #397 | `6762c005` | Lane 1: the BFF retries a signing-key fetch once, then answers an outage as 503 |
| 18 | #398 | `e25c7709` | perf: the operator probes read Langfuse v2 observations |
| 19 | #360 | `b94dac99` | gov: the SDK pin moves from v0.9.19 to v0.9.20 |
| 20 | #401 | `9538c180` | Lane 1: cortex pin `312064b`; `exportRange` on in sandbox |
| 21 | #404 | `3d876a34` | Lane 1: cortex re-pinned to `52cc9a6` (supersedes `312064b`) |
| 22 | #402 | `b63ee44b` | gov: one directory HTTP client per process (ADR-0071 step 1) |
| 23 | #403 | `250dd38b` | gov: `/me/entitlements` asks the directory twice, one list and one batched check (ADR-0071 step 2) |
| 24 | #390 | `ec6a69d1` | perf: the telemetry leaf ships in the root images |
| 25 | #394 | `036783a9` | 74: the prime skips an ontology domain whose inputs did not change |
| 26 | #406 | `0f70aa55` | Lane 1: board items for engine-r's first slice and the interim grant fix (no runtime change) |
| 27 | #395 | `5dac9d4b` | saf: `/electric/shape` serves only an allow-list (ADR-0068 s8) |
| 28 | #405 | `0f497918` | saf: the holder test names the 404 and adds the entitled-viewer control (no runtime change) |
| 29 | #399 | `0c457271` | Lane 1: ADR-0072, a live answer is one durable workflow (Proposed; no runtime change) |
| 30 | #396 | `a13345d0` | perf: answers off Dagster behind `IAGENT_ANSWER_PATH` (default unchanged) |
| 31 | #384 | `36968d59` | Lane 1: ADR-0071, a directory client is built once per process (Proposed; no runtime change) |

#347, #379, #384 and #399 are ADRs, #374, #381 and #405 are tests, and #380, #388 and #406 are board files. None of the ten changes anything at runtime.

**Rolls together.** #386, #395 and the cortex pin (#401, #404) go in this one cut. The pinned cortex reads tasks only from `/me/queue` and `/me/needs_you`, so it needs a BFF that carries #386. #395 closes the task stream, so it must not roll ahead of the pin.

**Before the roll:**
- Show the values diff against the live release (sandbox `exportRange` in `VITE_FEATURES`, the removed `VITE_ELECTRIC_URL`, the cortex digest, the Dagster run limits) and wait for Chris's approval.
- #392: a deploy that never set `ENABLE_DISPOSITION_AUTHZ` now enforces the gate. Its `policy/capability_grants.yaml` must grant `mesh:startReview` to the review-starter service identity, or notices refuse `NOT_ENTITLED_TO_INITIATE`. After the grant is synced, bump `REVIEW_REQUEST_KEY_EPOCH` (runbook section B). Sandbox already runs the gate on, with the grant synced.
- #391: **the chart default for Dagster's run limit changed from 2 to 6.** The global `max_concurrent_runs` is now 6, the sum of four per-location rows. A deploy that never set it gets 6 on this roll, and a user-values diff does not show it. Any code location the daemon loads needs its own row. List STARTED runs first (a dead worker holds a slot).
- #395: the allow-list file reaches the BFF pod inside the BFF image (`/app/policy/electric_shapes.yaml`), not through a chart mount. A deployment with its own policy replaces it by pointing `ELECTRIC_SHAPES_FILE` at its own file. An absent or empty file serves no stream, and an unreadable one answers 503.
- **At work: docs_agent carries tracing client 5, which work's tracing server does not support.** The docs engine image installs Langfuse client 5.2.0 (read from sandbox's 0.4.89 docs engine), as in 0.4.88. Client 5 needs a Langfuse server on v4.59.0 or later. Work's server is self-hosted 3.165.0. 0.4.90 caps the client below 5 in every lock (#425).

**After the roll:**
- #385: Chris hand-runs `topaz_sync` in the cortex-bff pod, `--dry-run` first. It deletes the retired seed twins `alice@company.com` and `bob@company.com`. `topazSeed` is off on sandbox and the roll hook does not run `topaz_sync`. Expect `retired_still_present=0`, then `SYNC OK`; a retired user still present exits 4.
- #360: a BFF-issued call to a person-scoped verb answers as the person, as before the roll.
- #391: the orphan ConfigMap `iagent-dagster-instance` on sandbox has no helm labels and nothing mounts it. The chart does not touch it. Deleting it is a separate hand step.
- #390: perf re-runs the ten answers; `bff.orchestrate` and `supervisor.*` spans should now arrive in Langfuse.
- #394: the first prime has no load records, so every domain loads whole. Read the second prime's totals line: it should show 0 loaded.
- #403: perf reads `cpu.stat` and wall time on `/me/entitlements`. If it is still CPU-bound, the per-user cache is a separate PR.
- Cortex: Tasks badge reads "unavailable" if the BFF does not carry #386.


### engine-r refuses a commit under `sessions/` (#376)
- engine-r check 6 takes the longest matching path row. A path under a `review: closed` row is refused with 403 `path_closed`, for a new file, a delete or a mixed diff. An ungoverned path still gets `path_not_governed`.
- `policy/repository_paths.yaml`: the `sessions/` row is now `review: closed`. `validate_policy` allows `closed` on path rows only; a closed row carries no approvers and still needs `granted_by` and `reason`.
- `repo_review:SESSIONS` stays defined in task_grants but nothing reads it. Removing it is a separate two-approver change.
- `scripts/_lane_census.py` dates a packet by the date in its filename; an undated name prints `?`.

### A retired user is deleted by the sync (#385)
- `policy/users.yaml` gains `retired_users:` (each row: `id`, `reason`, `ruled`). The first two rows are `alice@company.com` and `bob@company.com`, the old DataHub seed owners that 0.4.80 left as a hand step.
- `topaz_sync` deletes a live retired user with all its relations, including the dataset `owner` relations outside its managed scope. It looks each id up by exact key as well as by listing, and reads each back after the apply. A retired user still present exits 4.
- The loader refuses a retired id that `users` also asserts, one listed twice, and one any other policy file still names. `validate_policy` runs the same refusal.
- The other four syncs can still never delete a user.
- **Upgrade note:** the seed CronJob's git and configMap modes copy `users.yaml` from the overlay, so this retires nothing there. Its `image` mode would delete the two twins on its next tick. Sandbox has no CronJob; see "After the roll".

### Spans for engine-o's first call and the analyst's model calls (#382)
- `/route_intent` (ExtractIntent, about 7 s of an answer) joins the answer's trace. The BFF sends `X-Trace-Id`, `X-Parent-Span-Id` and `X-Session-Id` on that post, and never a parent without a trace id.
- engine-o spans nest under the caller's `X-Parent-Span-Id`. The span name is unchanged.
- Each analyst model call is one `analyst.model` generation with the model id and token usage. It records no prompt or completion text. A telemetry failure never breaks the call.
- Not fixed here: `configure_litellm` sets `LITELLM_SUCCESS_CALLBACKS`, which litellm 1.82.6 never reads.

### The dataset-contract reader is shared (#378)
- `agent_fleet/utils/dataset_contracts.py` now holds the reader and its checks, moved out of engine-fin. One exception class, one set of checks.
- No behaviour, value or wire change. The image copies the module to `/app/utils/`; the Dockerfile's COPY lines are unchanged.

### The shared reader reads the multi-document form (#383)
- `load_contracts(path)` is the one parser for a `<set>.yaml` file of documents, ids `<set>` or `<set>.<table>`. One bad document refuses the whole file.
- Every contract declares its scope column or `scope: none`. A missing scope is refused. engine-fin refuses a `scope: none` contract at load.
- New types: `float`, `boolean`, `timestamp` (UTC-aware only), `date`, `array<string>`.
- Refusal rules live once, in the reader. A contract's `rules` block carries messages; leaving a rule out disables nothing. engine-fin refuses a block that names a rule no reader raises.
- No deployed contract changes. `ev_fixture` reads as before.

### Producer-checked rule names (#387)
- The reader accepts `interval_overlap` and `orphan_reference` in a contract's block, as the producer's checks, and never raises them. The duplicate rule has one name, `duplicate_key`; dag-tools renames `key_not_unique`.
- engine-fin's join takes a contract that names them. No deployed contract changes.

### Per-viewer tasks (#386)
- A task is matched to the viewer at read time. Own rows are re-checked against current policy and capability holders are added, so a revoked recipient disappears on the next read.
- The label dimension applies at the queue list, case admission, `approvals[].task`, act and review batch, the named-on-case holder and the settled-task fallback. A task the viewer cannot see is withheld, not redacted, and recorded as a `routing_fault`.
- Notice status reads the same gate as the other notice reads (`_ingest_review_access`).
- New routes `GET /me/queue` and `GET /me/needs_you` (counts equal the list). `on_behalf_of` needs a live row of the new `policy/queue_delegates.yaml` (expiry, grantor, reason and `ratified_by` required; deny by default; the read is marked and audited). Neither route is on the MCP surface. `/me/human_tasks` is unchanged.
- **Upgrade note:** a reader of `human_task_projection` through `/electric/shape` is not label-scoped. #395 closes that stream in the same cut.
- Not built: the s7 journal. `dimensions.yaml` is empty, so only the label dimension is applied. Built against ADR-0068 as Proposed.

### The fault walk breaks a DMC tie (#389)
- `remove_install` and `remove_install_nodes` in the `openddil-lab` overlay now `ORDER BY ?dmc ?dm`. Two issues of one DMC no longer tie, so `task_refs[n].graph_uri` cannot cite the other row's node. With distinct labels the output is unchanged.
- The action-record seal now checks the graph holds `<graph_uri> rdfs:label "<data_module_code>"` for every task_ref. The tie case itself is not measured.

### Each Dagster code location gets its own run slots (#391)
- `QueuedRunCoordinator` renders `tag_concurrency_limits` on `dagster/code_location`: iagent 2, doc-tools 2, pub-tools 1, dag-tools 1. The global `max_concurrent_runs` is 6, the sum.
- Answers (`supervisor_query_job`, in iagent) no longer wait behind prime's ingest wave (doc-tools). Prime ingest concurrency stays 2, now the doc-tools row.
- **Upgrade note:** a tag limit caps and cannot reserve. The slots stay separate only while the global equals the sum and every loaded code location has a row. Seals check both. The orphan ConfigMap `iagent-dagster-instance` is untouched; see "After the roll".
- Run behaviour on the cluster is not measured.

### The review-start gate is on by default (#392)
- `ENABLE_DISPOSITION_AUTHZ` defaulted to `"false"`, so a deploy that forgot it ran the gate as a no-op. The default is now `"true"`. Only an explicit `false`, `0` or `no` turns it off, and off still admits.
- The chart renders the variable nowhere; sandbox's engine-a had it set by hand to `true`, so sandbox is unchanged.
- **Upgrade note:** a deploy that never set it now enforces. Grant `mesh:startReview` to the review-starter service identity and sync it, or notices refuse `NOT_ENTITLED_TO_INITIATE`. Then bump `REVIEW_REQUEST_KEY_EPOCH`.

### The BFF retries a signing-key fetch (#397)
- `verified_claims` fetched the realm's JWKS once. A connection failure (realm restarting, a timeout, a 5xx) answered 401 "Token validation failed".
- Now it retries a connection failure once, after 0.5 s. If both fail, `get_current_user` answers 503 `authorization_unavailable`, `retryable: true`, the ADR-0026 outage body.
- An unknown `kid` is still one attempt and 401. A key endpoint that answers with something other than a key set still falls to 401.
- `docs/api/ingest-v1.md` names the second cause of the 503. Not measured against a live realm restart.

### Probes read Langfuse v2 observations (#398)
- Five operator probes under `scripts/probes` move their reads to `/api/public/v2/observations`, because Langfuse Cloud removes the v1 reads on 2026-11-16. A shared `_lf_v2.py` pages them 2.5 s apart.
- `probe_sameid` keeps its legacy-ingestion write leg as a record and no longer runs on Cloud.
- Operator tools only. Nothing in the fleet, chart or CI references them.

### The fleet's SDK pin moves to v0.9.20 (#360)
- **The fleet's SDK pin moves from v0.9.19 to v0.9.20** (gov; the architect, 11-13: "#360 stays a
  draft for 0.4.89", and 11-14: "Prepare #360 for 0.4.89"; these supersede 11-11's "the v0.9.20 pin
  moves to 0.4.86"). v0.9.20 changes `iagent_mesh/transport_auth.py` alone: `verify_bearer` is RS256-only, checks
  `iss` and `aud` against `MESH_JWT_ACCEPTED_ISSUERS` / `MESH_JWT_ACCEPTED_AUDIENCES` (an empty or unset
  list refuses every token), and resolves the key from `MESH_JWT_JWKS_URL` when it is set, one cached client
  per URL. Its dependency moves from `pyjwt` to `pyjwt[crypto]>=2.9.0,!=2.10.0`. The 17 pyprojects and
  their locks move (`ef7a6f35` → `1aa64239`); in each lock only iagent-mesh changes, plus its `pyjwt`
  dependency gaining the `crypto` extra. No package version moves: every lock already holds pyjwt 2.12.1
  or later and cryptography. `meshSdkVersion` and the `option_deciders.yaml` measured note name v0.9.20.
  **The roll:** every engine image changes. The chart already serves the three variables to all 16 engine
  Deployments and mesh-registrar (the "Every engine is served the BFF's token lists" entry in 0.4.85), and
  `agentFleet.transportAuth.require` stays `false` (OBSERVE). In OBSERVE the dependency never raises, but
  a token that fails the new checks resolves to a caller with no `authz_id`, and a person-scoped read
  fails closed on that. So a list that does not match the BFF's tokens shows up as refusals on
  person-scoped verbs even in OBSERVE. **Post-roll check:** a BFF-issued call to a person-scoped verb
  answers as the person, as before the roll.

### Cortex `6a441d9` → `52cc9a6` (`sha256:be1360d7448baab07e3ee4d7a4215176301b7d76559c1cb702ddb22bf43ac324`) (#401, #404)
- #401 pins `312064b` (`sha256:cf5596bb…`); #404 re-pins to `52cc9a6`, which includes `312064b`. Only the second digest ships.
- Tasks are read only from `GET /me/queue` and `GET /me/needs_you`. The Electric `human_task_projection` subscription is gone. Entitlements are read once per session, then refreshed on a timer or after a 403. The `/task/{task_id}` deep link is new.
- "Select by range" returns in the Export as… dialog behind `exportRange`. `values-sandbox.yaml` adds `exportRange` to `VITE_FEATURES`; the BFF's range form (#364) is already live.
- `312064b..52cc9a6` adds multi-select in the answers list and a zoom floor on the canvas stage (Zoom in, Zoom out, Fit).
- **Upgrade note:** this image needs a BFF that carries #386. Behind an older BFF both task routes 404 and every Tasks badge reads "unavailable". Roll it with #386 and #395.
- Pin measured: the full tag resolves to this digest (OCI index, amd64 and arm64); the abbreviated tag and the digest with its last hex altered both answer 404. The tag tests do not check the digest.

### One directory client per process (#402)
- The BFF's directory calls (ADR-0071 step 1) share one pooled `httpx.Client` per URL and process, instead of building one per call. A forked child builds its own.
- On a stub directory over real HTTP: 37 client builds per request become 0, and BFF CPU per request falls from about 9 s to about 20 ms. Directory hits are unchanged at 37. Sandbox was about 2.6 s per request.
- An `http://` directory gets a bare TLS context that loads no trust store and still requires a certificate. An `https://` directory keeps httpx's default verification, which honours `SSL_CERT_FILE`.
- No chart value or image contract changes.

### `/me/entitlements` asks the directory twice (#403)
- ADR-0071 step 2: one list and one batched `/checks`, in place of 37 requests. On the stub, CPU per request falls from about 20 ms to about 4 ms, with the same answer digest.
- `pdp_answer.checks_answer` reads the batch strictly: an item is a boolean, E20025 with `check: false` is a no, any other reason code is malformed, and a wrong count is malformed. Malformed is the outage class, a 503. A non-2xx, a 404 included, is also a 503.
- The per-user cache is not built, because most grant writers run outside the BFF and any invalidation costs a directory read. If `/me/entitlements` is still CPU-bound after this rolls, it follows as its own PR.
- The batch size limit in Topaz is unmeasured. An over-limit refusal reads as a 503, never as a partial list.

### The telemetry leaf ships in the root images (#390)
- `bff.orchestrate` and the `supervisor.*` spans of #327 never emitted from a deployed image: `provenance-telemetry` was pinned only in the root `dev` group, and both root images install with `--no-dev`. The pin moves to `[project].dependencies`. No package version changes; `langfuse>=4.7.0` was already locked.
- `trace_spans` warns once at import when the Langfuse keys are set but the leaf is not importable. It never raises.
- Both cortex-bff and dagster-control-plane images change. See "After the roll".

### The prime skips an ontology domain whose inputs did not change (#394)
- The prime skips an ontology domain whose inputs did not change (a digest over the loader identity and each file's ETag, plus live Jena and Neo4j counts). Any doubt reloads; `--reload-ontologies` forces a reload. A domain with any changed file reloads whole.
- The record is a `PrimeOntologyLoad` node in Neo4j. The prime prints `SKIP <domain>` or `LOAD <domain>: <reason>` and a totals line.
- Reason: the last roll's prime took 976 s of 19.5 minutes. The target is under 15 minutes on a roll with no ontology change. Not measured yet.
- Hazard, neither caused nor fixed: doc-tools' ontology sensor appends to a graph without dropping it when an ETag changes.

### `/electric/shape` serves only an allow-list (#395)
- New `policy/electric_shapes.yaml`, read on every call: `answer_artifact_projection` and `ingest_status_projection` only. Any other table is 403 `policy_refusal`, `policy_id: electric_shapes`. A listed table with no per-caller WHERE branch is 403 `electric_shape_filter(<table>)`.
- The task table's branch is removed, so `human_task_projection` is no longer served. This closes the label bypass left by #386.
- Deny by default. An absent file, an empty list or no row serves nothing; an unreadable file is 503 `authorization_unavailable`. Matching is exact.
- `ELECTRIC_SHAPES_FILE` defaults to `/app/policy/electric_shapes.yaml`. The file comes with the BFF image, not a chart mount; a deployment replaces it through that variable.
- `values-sandbox.yaml` drops the stale `VITE_ELECTRIC_URL`; the pinned cortex does not read it.
- **Upgrade note:** it must not roll ahead of the cortex pin. A UI older than that build loses its live task layer (the shape returns 403), though its REST seed still loads.

### Answers off Dagster behind `IAGENT_ANSWER_PATH` (#396)
- A second answer path, flag `IAGENT_ANSWER_PATH`: `dagster` (default) or `durable`. Read per request; any other value logs a warning and falls back to `dagster`. With the default, nothing changes.
- On `durable`, one answer is one Restate workflow, `SupervisorAnswer`, running the same five supervisor ops with the same spans.
- `restate-sdk==0.14.0` moves from the `agent-fleet` extra into the main dependencies, because the control-plane image installs no extras.
- **Upgrade note:** no chart Deployment ships in 0.4.89. The `iagent-supervisor` Deployment is later work, so `durable` is not usable on this release. Nothing ran against a real Restate; the workflow is tested with fakes.

## 0.4.88 — 2026-11-13

**0.4.88 is 0.4.87 (`e29f7442`) plus the architect's train (via Chris, 2026-11-13), merged in
this order, `e29f7442..d4e50dac`.** The roll waits for Chris's approval of the values diff
against the live release. #372 also falls in the range: it untracks `sessions/` and changes
nothing at runtime.

| order | PR | merge | what |
| --- | --- | --- | --- |
| 1 | #373 | `fe9cb34a` | cortex `6a441d9` (`sha256:c4048781`): the export dialog names the notice; the reviewer sees "Export as…" on Promote |
| 2 | #365 | `322ccd32` | fin: the CDRL export reads the `can_export` rail, deny by default |
| 3 | #357 | `79afb42d` | fin: a dataset row is read under its contract; the three gaps refuse |
| 4 | #362 | `70abe679` | fin: the overlay test's git fixture no longer fails on a long temp folder |
| 5 | #364 | `47263e51` | saf: select export notices by a receipt-date range (gov approved at `df5e484b`) |
| 6 | #327 | `d4e50dac` | perf: trace one answer on provenance-telemetry 0.2.1 |

**Not on 0.4.88:** #360 (SDK pin) and the engines' refusal-or-NetworkPolicy decision. Both go
to 0.4.89, one token change per roll.

**After the roll:** dagster-user-code must be Ready (#327).

**At work: docs_agent carries tracing client 5, which work's tracing server does not support.** #327 brings
provenance-telemetry 0.2.1 into docs_agent, and docs_agent's lock resolves the Langfuse client 5.2.0 through it.
Client 5 needs a Langfuse server on v4.59.0 or later. Work's server is self-hosted 3.165.0. 0.4.89 carries the same
client. 0.4.90 caps the client below 5 in every lock (#425).

**Grants for the export path.** The export grants go to the reviewing group. The Promote
reviewers' group needs `ingest:exportBatch` and the work profile's `can_export`, or the button
stays hidden.

### Cortex `fb3162a` → `6a441d9` (`sha256:c40487815f41…abf2ab`)
- The "Export as…" dialog names the notice by its number (e.g. `PCN-2683`), else `drop <12 hex>`,
  never the sha. Request bodies and `data-unexportable` still carry ingest ids.
- A reviewer sees "Export as…" on the Promote review of a notice they did not drop, while Promote
  is held. `GET /ingest/{id}/status` answers only the dropper (anyone else gets 404), so cortex
  asks `POST /ingest/export/notices` with `check_only` once per profile the viewer holds. That
  workaround goes when the status read answers every permitted reader (0.4.89, the per-viewer PR).
- Pin measured: the full tag resolves to this digest (OCI index, amd64 and arm64); the
  abbreviated tag and the digest with its last hex altered both answer 404. `fb3162a..6a441d9`
  changes `src/` only. `0d5a59d` is sessions-only and builds no image.

### The CDRL export reads the `can_export` rail (#365)
- engine-fin's `/cdrl_export` and `/cdrl_profiles` read `capability_grants.yaml`'s
  `can_export:<profile>` rows, as engine-cost already does: deny by default. A caller without the
  grant gets 403 `not_entitled_to_export` with `policy_id: capability_grants:can_export:<profile>`,
  and the picker offers only the profiles the caller holds.
- The three CDRL rows (`cdrl_a001_ev_summary`, `cdrl_a001_ev_summary_json`,
  `cdrl_a002_cost_performance_docx`) are granted to `finance-analysts`. They have been on the rail
  since 10-29, and this is the first release that reads them.

### A dataset row is read under its contract (#357)
- **Upgrade note:** every dataset measure row must name `inputs.dataset.contract`. A row without
  it is refused at load. The eight shipped rows (four sample, four sandbox probes) name
  `ev_fixture`. A work overlay's dataset rows need the same key before this release rolls there.
- engine-fin reads `contracts/<id>.yaml` by name, from the repo, from `/app/contracts` in the image
  (the agent Dockerfile now copies it), or from `DATASET_CONTRACT_DIR`. A row's columns are
  joined to the contract at load. A duplicate key, a wrong column type and the three gap cases
  each refuse.

### The overlay test on a long temp folder (#362)
- Test-only. The git fixture in `test_the_policy_overlay_reaches_only_the_named_pods.py` no longer
  fails when the temp folder's path is long.

### Export notices by receipt-date range (#364, merged `47263e51`)
- `POST /ingest/export/notices` accepts `range: {from, to}` instead of `notice_ids`. The range is
  in YYYY-MM-DD UTC days, both ends inclusive, at most 92 days, and is matched on the receipt's
  `created_at`. Sending both selectors, or neither, is 422 `export_selection_invalid`.
- A range resolves to ids and then runs the same gates as the id form: the preflight, 422/503,
  the file and the audit record. `check_only` works on a range.
- The GET batch route and this route now share one range parser.
- Sandbox's cortex does not offer the range in this release, because its `VITE_FEATURES` does not
  name it. Cortex unhides it against this merge, in a later pin.

### One answer traced on provenance-telemetry 0.2.1 (#327)
- The BFF mints a trace id when the caller sends none, and returns it as `X-Trace-Id` on
  `/interview/stream`.
- Three spans are emitted:
  - `bff.orchestrate`, over the whole stream;
  - `supervisor.<op>`, over the four supervisor steps, each flushed;
  - `engine-docs.explain`, only when a trace id is present.
- The parent travels as `parent_span_id` at every hop.
- The pin moves to `provenance-telemetry==0.2.1` in the root and six engine projects.
- **After the roll:** dagster-user-code must be Ready, because the supervisor steps it runs import
  the new span code.

## 0.4.87 — 2026-11-12

**0.4.87 is 0.4.86 (`cc4104d4`) plus three PRs**, the whole of Chris's pre-approved overnight train
(2026-11-12). Nothing else merged. The sandbox goes from 0.4.86 (revision 233) to 0.4.87.

| order | PR | what |
| --- | --- | --- |
| 1 | #369 | engine-f `/health` answers 200 again, with a seal that calls every health route |
| 2 | #368 | bob's three sample export grants, through the add-only `capability_grants` overlay |
| 3 | #370 | cortex `fb3162a` (`sha256:37d6e016`): "Export as…" on every notice card, plus three display fixes |

**Chris's values condition for the roll.** The diff against live revision 233 may hold only:
- image digests matching this release's `image-digests.json`;
- the cortex frontend digest;
- `agentFleet.env.CAPABILITY_GRANT_OVERLAY_DIRS`.

Anything more stops the roll.

**The sync, predicted offline on `b10068fd`** with the sandbox overlay env: `can_export rows: 8 applied, 0
refused`, and 52 invoker grants.
- bob holds the three ruled grants plus the seed's own two `mesh:` verbs.
- Without the sample overlay there are 49 grants, and bob has only the two `mesh:` verbs.

**Post-roll checks (Chris's conditions).** Any failure rolls back to revision 233.
- realm reconcile OK;
- task-grant-sync refuses 0, including bob's new rows;
- every `/health` answers 200, engine-f's on the new image included;
- the gateway reports `enforce_ready=yes`;
- `telemetry_misses` reads 0.

**Moved to 0.4.88 (architect, 2026-11-12):** everything else that was queued for 0.4.87.
- the per-viewer PR, which goes first;
- the drift order;
- #327, #357, #360, #362 and #365;
- saf's export-by-range.

### engine-f answers `/health` again

- **What broke.** On 0.4.86 engine-f's `/health` returned 500, so its new pod never became Ready, and the 0.4.84 pod kept serving.
  - `agent_fleet/presentation_agent/main.py` declared `-> Dict[str, str]`.
  - Since `30d36560` the body carries `telemetry_misses`, which is an int.
  - FastAPI builds the response model from the annotation, so validation failed.
- **The fix.** `-> Dict[str, Any]`, in line with the other engines.
- **The seal: `tests/perf/test_health_routes_answer_200.py` calls the route.** The census before it only checked that the key is named.
  - A: engine-f's real `main`, imported through the shared `stub_modules` harness, answers 200 with an int.
  - B: every `/health` handler in the tree is rebuilt on a fresh app with its own annotation and `response_model=`, and called.
    - An annotation the probe cannot evaluate fails the test.
    - There is a floor of 17 handlers.
  - The positive control: `Dict[str, str]` gives 500 and `Dict[str, Any]` gives 200.
  - On the unfixed tree, A and B both fail, naming presentation_agent.

### bob's sample export grants (sandbox only)

- Sandbox sample user bob holds `can_export:part-list`, `can_export:part-list-reviewed` and
  `ingest:exportBatch`, as a user grant, through the new overlay
  `policy/overlays/sample/capability_grants.yaml`; the shared seed still names no sample user. The
  loader rule is add-only (`capability_grant_sync.py` merges the overlay in memory before the sync):
  an overlay row for a capability the seed lacks, or carrying any field beyond `granted_by`, `reason`,
  `grant_to`, `grant_to_groups`, or a listed directory without the file, is refused, exit 2, nothing
  written. Switched on by `agentFleet.env.CAPABILITY_GRANT_OVERLAY_DIRS` in `values-sandbox.yaml` only.
  Seal: `tests/security/test_bobs_sample_grants_apply_only_with_the_sample_overlay.py`.

### The cortex UI moves to `fb3162a` (`sha256:37d6e016`)

- `global.imageDigests."ghcr.io/edgy-solutions/cortex-ui/frontend"` changes from `cb902ea0` (cortex `a255a8e`) to
  `37d6e016` (cortex `fb3162a`, CI run 43158821177, PRODUCER_REF `8c3eb9af` unchanged). No other value changes:
  `reviewExport` is already on in sandbox.
- **What it adds:**
  - one export path;
  - "Export as…" on every notice card, shown to a viewer who:
    - holds `ingest:exportBatch`;
    - may read the notice;
    - holds a profile whose `exportable_states` include the notice's state.

    No review task is needed, as the architect ruled.
  - three display fixes: a focused card is alone on the stage; the disposition table splits on the card's width; and
    "sent today: nothing; Promote is held" while Promote is held.
- **Cortex's seals:** the ruled notice-card seal is 6/6, with the same user with and without the grant as its control.
  Their gate was 4915 passed.
- **Measured before pinning:**
  - the full tag resolves to this digest, an OCI index with amd64 and arm64;
  - the abbreviated tag and an altered digest both answer 404;
  - `a255a8e..fb3162a` touches `src/`, `sessions/` and `e2e/` only.

## 0.4.86 — 2026-11-12

**0.4.86 replaces 0.4.85.** It is 0.4.85 (`b2cb6b8c`) plus one fix PR. Master is frozen to everything
else until 0.4.86 rolls (Chris, architect ruling, 2026-11-12). Every entry in the 0.4.85 section below
ships to the sandbox in this version. The sandbox goes from 0.4.84 (revision 232, the rollback to
230) to 0.4.86.

### Why 0.4.85 never rolls

- The 0.4.85 roll failed in its `post-upgrade` hook. The `realm-reconcile` Job's script was one
  inline `sh -c` argument of 153,266 bytes. Linux refuses any single argument over 131,072 bytes
  (`MAX_ARG_STRLEN`), so the container never started. 0.4.84's argument was 123,363 bytes.
- The hook ran **after** the new workloads were applied. The BFF then required a token audience that
  realm reconcile had not yet created.
- The sandbox was rolled back to revision 230 (now revision 232). 0.4.85 stays tagged and is never
  rolled.
- No database migration had to be reversed: 0.4.85's were additive.

### The fix

- **The script is a mounted file.** It ships as ConfigMap `<release>-realm-reconcile-script`
  (`reconcile.sh`, mounted at `/scripts`, mode 0555). The Job runs `sh /scripts/reconcile.sh` and
  passes no argument.
- **Credential-bearing bodies are files too.** The request bodies that carry a credential are in Secret
  `<release>-realm-reconcile-bodies`, mounted at `/run/realm-reconcile`, mode 0400. These are the
  service-client creates, the local-user creates and the broker client secret. The script sends them
  with `curl -d @file`. With the bodies re-inlined, the script is byte-identical to 0.4.85's argument.
- **Realm reconcile runs before anything changes.**
  - **On upgrade** the ConfigMap, the Secret (weight 1) and the Job (weight 2) are `pre-upgrade`
    hooks. The new audience exists before the new BFF requires it, and a failed reconcile stops the
    roll before any workload changes.
  - **On a fresh install** Keycloak does not exist yet, so the same objects stay `post-install`.
  - `invincible-agent.realmReconcileHookPhase` chooses by `.Release.IsInstall`.
  - All three use `before-hook-creation,hook-succeeded`. helm deletes `hook-succeeded` objects only
    once the whole phase has succeeded, so the Job's mounts exist while it runs.
- **The broker client secret comes from the bodies Secret**, not the release's `<release>-secrets`.
  During `pre-upgrade`, `-secrets` is still the old object and would lack a newly added key.
- **Two new seals.**
  - `tests/test_chart_no_oversized_argument.py`: fails when any rendered container `command`/`args`
    entry or env `value` exceeds 128 KiB. It has a control that renders an over-limit value through a
    values file.
  - `tests/test_realm_reconcile_runs_before_workloads.py`: renders the hook phases. On upgrade, realm
    reconcile is `pre-upgrade`, ahead of every workload. On install it is `post-install`.
- **Sandbox render.** The largest container argument is 3,363 bytes and the largest env value is 173
  bytes.

### Values change

**cortex-bff CPU limit `2` in `values-sandbox.yaml`; base stays 500m.**
- After the rollback, `GET /me/entitlements` never finished within the UI's 15 s timeout. Each call
  costs about 2.6 s of CPU: `human_tasks.py` builds one `httpx.Client` per Topaz directory call, about
  37 per request.
- At 500m the BFF was throttled in 40% of CPU periods. At 2 it is 4%.
- Chris set the limit by hand on the live Deployment on 2026-11-12. This carries it, so the roll does
  not reset it.

### Before the roll

- **The values diff** against live revision 232 goes to Chris, with the drift list: the
  hand-set fields that the roll leaves in place and the one it would revert.
- **`policy/` is unchanged** since `b2cb6b8c`, so no Topaz sync is needed.

### After the roll

The post-roll checks are the 0.4.85 list below:
- the realm job succeeded;
- task-grant-sync refused 0 rows, including the three `can_export:cdrl_*` rows;
- `telemetry_misses` is 0;
- the gateway reports `enforce_ready=yes`;
- `dagster-user-code` is Ready;
- alice's sign-in returns non-empty entitlements.

**Any sign-in failure rolls back to 230.**

## 0.4.85 — 2026-11-12 (tagged, never rolled; 0.4.86 replaces it)

Entries merged after the 0.4.84 tag (`f9fa4d7b`), through `3049ef62`. The architect, via Chris,
2026-11-11: "0.4.85 is cut and rolled to sandbox tonight. The train closes at 01:30Z. Whatever has
merged by then is 0.4.85; everything else is 0.4.86." The sandbox goes from 0.4.84 to this version.

**What merged, and where each one is** (merge order):

| item | where |
| --- | --- |
| #330 the ticket's id, issue time and as-of are sealed | merged at `a91eb7dc`; a seal only |
| #335 0.4.85 opens; the chart-version test reads git output as UTF-8 | merged at `00099a7d`; a test; below |
| #338 the root lock takes langfuse >= 4.7.0 | merged at `d665658d`; the root lock; below |
| #334 the attestation split is sealed | merged at `6f5bb97d`; a seal only |
| #316 fin: a dataset row drawn as `MULTI_SERIES`; the EV rows coded to the contract | merged at `7f1a782b`; through the images; below |
| #336 gov: the walkers join `obsolescence-deciders` | merged at `622bcb7f`; policy, needs a Topaz sync; below |
| #329 gov: the fleet onto iagent-mesh v0.9.17 | merged at `431d57bc`; through the images; below |
| #337 the SDK's `ImpactRow` cannot carry a served row; the tripwire says why | merged at `bc5e87c2`; a comment and a tripwire |
| #319 fin: `data_provenance` says its ticket is pending | merged at `82f70fd0`; through the images; below |
| #344 the runner's action record meets the pinned `ActionRecord` | merged at `6860aaa8`; through the images; below |
| #331 fin: measures read the asset under the flag; `source: asset \| seed` | merged at `cf92efc6`; through the images; below |
| #346 two master reds | merged at `82824722`; tests only |
| #340 the fleet onto provenance-telemetry 0.2.0; `telemetry_misses` on every `/health` | merged at `4a1e1b5a`; through the images; below |
| #348 board: a task holder sees a case without the label check | merged at `2d131cdb`; the board only |
| #349 SECURITY: cortex-bff checks a token's audience and issuer | merged at `3c85f53d`; images, chart, realm job; upgrade notes and below |
| #350 the upgrade notes for the BFF's issuers and audiences | merged at `03c0b1c1`; the upgrade notes |
| #345 fin's live leg: time-phased rows, sandbox refusal probes | merged at `e9d00785`; policy overlays, needs a Topaz sync; below |
| #339 PCN26-182's two parts in the synthetic BOM | merged at `a02cfda3`; a fixture; below |
| #343 the SDK pin to v0.9.18; `pcn` and `pdn` declare `attestation: self` | merged at `8987d487`; through the images; below |
| #351 `course` mirrors the doc-tools commit the sandbox runs | merged at `a74b927a`; the policy overlay; below |
| #342 engine-fin's dag-tools pin to v0.13.0 | merged at `c46c38e0`; engine-fin's image; below |
| #352 every engine is served the BFF's token lists, the realm JWKS and one posture switch | merged at `ea439e88`; the chart; below |
| #341 where-used registered on the notice graph's Component | merged at `0496d895`; through the images; below |
| #353 the SDK pin to v0.9.19 | merged at `2f978413`; through the images; below |
| #355 the sandbox tags every span with its environment | merged at `c4a572b9`; `values-sandbox.yaml`; upgrade notes and below |
| #358 SECURITY: dag-tools v0.14.0; the sandbox gateway enforces | merged at `a766d62b`; two digests, the chart; upgrade notes and below |
| #354 promotion reads its attestation from the content-kind row | merged at `6c98cb14`; through the images; below |
| #356 the export profile server | merged at `8c3eb9af`; images, chart, policy, needs a Topaz sync; below |
| #359 the manufacturing-traceability dispatch, committed for lanes to cite | merged at `7e8987bf`; `sessions/` only |
| #363 cortex-ui a255a8e; the sandbox turns `reviewExport` on | merged at `3a54cc36`; one digest, `values-sandbox.yaml`; below |
| #361 an unknown `can_export` row is refused alone; no grant is not an error | merged at `3049ef62`; the sync Jobs, chart, policy; below |

**Before this version rolls:**

1. Chris syncs Topaz from the cut's merge: the walkers' group (#336), fin's live-leg rows (#345), and
   `can_export:part-list` and `can_export:part-list-reviewed` (#356). Offline, on `3049ef62` with the
   sandbox's overlay env, `capability_grant_sync` reports `can_export rows: 8 applied, 0 refused`; the
   same run without the sample overlay refuses exactly those two rows. The live check is the
   task-grant-sync Job's log line after the roll, which must read 0 refused.
2. Chris checks the realm for hand-made clients that call cortex-bff (the chart manages cortex-ui,
   15 service clients and the sandbox's two extra ones, and gives each the `audience-bff` mapper). The
   gateway enforces in this roll (#358), so a client managed elsewhere without the audience is refused.
3. The values diff against the live release goes in front of Chris, and the roll waits for his word.

**After the roll:**

- `telemetry_misses` reads 0 on the six engines and on cortex-bff.
- The gateway's startup line reads `posture=enforce … enforce_ready=yes`, and a token for another
  audience is refused.
- `dagster-user-code` is Ready.
- A real sign-in returns a non-empty `/me/entitlements`. **If sign-in fails, roll back to revision 230
  and report.**
- The review-export check in #363's entry below.

**Not in this version** (they lead 0.4.86):

- **Engine refusal.** The engines stay `observe`, and the Thursday decision moves to 0.4.86.
  `INTERNAL_DOOR_POSTURE` stays observe; it goes to enforce on the train after 24 hours of
  `principal_gauge` reading zero unnamed and zero divergent.
- **gov's iagent-mesh v0.9.20 pin** (#360).
- **perf's tracing PR** (#327).
- **fin's contract refusals** (#357), and fin's long-path test fix (#362).
- **Select-by-range** on the review card.
- **Master's known reds**, with owners. On `8c3eb9af`, `tests/docs` has six reds: gov's `54522645`
  reads `status_code`, which 74's doubles lack. The fix is gov's, and 74 approves the test edit. The
  seventh red is `test_specialist_dispatch_trace_headers.py::test_engine_a_leg_uses_the_same_source`,
  which counts a call form that `00dcf15e` changed; it is Lane 1's. Lane 74 owns its tripwire red.

### Upgrade notes: set these before an environment takes 0.4.85

**`cortexBff.auth`**, or the BFF admits nobody. Its two lists are empty in `values.yaml`, and an empty
list refuses every token. This is intended.

```yaml
cortexBff:
  auth:
    acceptedIssuers:      # every URL a token for this environment can be minted at
      - <the realm URL the browser signs in at>
      - <the realm URL services mint at, if it differs>
    acceptedAudiences: [cortex-bff]
    realmAudience: cortex-bff   # only if this chart's realm import or reconcile owns the clients; else ""
```

- **Issuers.** `iss` is the URL a token was minted at. With Keycloak on no fixed hostname, a browser token
  and an in-cluster service token differ, so list both. Entries go through `tpl`; the sandbox quotes
  `centralGateway.env.GATEWAY_JWT_ISSUER` and `agentFleet.env.KEYCLOAK_REALM_URL`.
- **What the pod gets.** `BFF_JWT_ACCEPTED_ISSUERS` and `BFF_JWT_ACCEPTED_AUDIENCES`, comma-joined and
  rendered after `cortexBff.env`, so a hand-set entry cannot widen them. The render fails if `realmAudience`
  is set and is not one of `acceptedAudiences`.
- **The realm mapper.** Every client that calls the BFF needs the audience in its access token: cortex-ui and
  every service client, delegates included. If this chart owns the realm's clients, `realmAudience` adds the
  mapper and the reconcile repairs it. Otherwise add this mapper by hand:

  ```json
  {"name": "audience-bff", "protocol": "openid-connect", "protocolMapper": "oidc-audience-mapper",
   "config": {"included.custom.audience": "cortex-bff", "access.token.claim": "true",
              "id.token.claim": "false"}}
  ```

  The reconcile recognises a mapper by what it emits, not by its name. Leave the mapper off clients that
  must not call the BFF.
- **Check before upgrading.** Mint a fresh token for one browser user and one service client, and read only
  their `iss` and `aud` claims.
- **On the upgrade.** A token minted before the mapper existed gets 401. Users sign in again, and
  client-credentials callers mint a fresh token.

**`agentFleet.env.LANGFUSE_TRACING_ENVIRONMENT`**, set to the same value as `DEPLOY_ENV`, or the spans the
Langfuse SDK builds land in Langfuse's `default` environment. In the sandbox it is now set, so new sandbox
spans move from `default` to `sandbox`: a Langfuse view or query filtered on `default` stops showing them.

**The central gateway (dag-tools v0.14.0) accepts only the BFF's issuers and audiences.** The chart renders
`GATEWAY_JWT_ISSUERS` and `GATEWAY_JWT_AUDIENCES` from `cortexBff.auth.acceptedIssuers` /
`acceptedAudiences` (the BFF's one copy). **An empty list refuses every token** once the gateway enforces.
- Do not set `GATEWAY_JWT_ISSUERS`, `GATEWAY_JWT_AUDIENCES` or `GATEWAY_JWT_AUDIENCE` in
  `centralGateway.env` or `agentFleet.env`: the render fails, because the gateway would add them to its list.
- A `GATEWAY_JWT_ISSUER` you already set stays valid only if it is one of `cortexBff.auth.acceptedIssuers`;
  otherwise the render fails.
- `GATEWAY_IDENTITY_POSTURE` is unchanged by the chart. An environment that moves it to `enforce` should
  read the gateway's startup line first: `identity: posture=… issuers=N audiences=N enforce_ready=yes`.
  `enforce_ready=no unset=…` names what is missing. Every service client this chart manages carries the
  BFF audience (the realm job's `audience-bff` mapper); a client managed elsewhere must carry it too, or
  the gateway refuses its tokens under `enforce`.

- **SECURITY: cortex-bff checks a token's audience and issuer** (`src/iagent/auth.py`,
  `templates/frontend.yaml`, `templates/keycloak-configmap.yaml`, `templates/realm-reconcile-job.yaml`,
  `values.yaml`, `values-sandbox.yaml`; the architect, 2026-11-11, on OpenDDIL's report). Through 0.4.84,
  `verified_claims` decoded with `options={"verify_aud": False}` and no `issuer=`: any RS256 token the
  realm signed, for any client, was admitted at every BFF route, the ingest door and the MCP door
  included. Now `iss` must be one of `cortexBff.auth.acceptedIssuers` and `aud` must name one of
  `cortexBff.auth.acceptedAudiences`, served to the pod as `BFF_JWT_ACCEPTED_ISSUERS` /
  `BFF_JWT_ACCEPTED_AUDIENCES`; `exp`, `iss` and `aud` are required. **An empty list refuses every
  token**; the base values ship both lists empty, so an environment that sets neither admits nobody.
  The sandbox accepts the public realm URL and the in-cluster one (`KEYCLOAK_REALM_URL`, which service
  mints carry), and the audience `cortex-bff`, stamped by a new `audience-bff` realm mapper on
  cortex-ui and on every service client (delegates included); the reconcile job creates and repairs it.
  **Roll consequence:** a token minted before the mapper exists carries no `cortex-bff` audience and is
  refused with 401; sign in again, and a client-credentials caller mints a fresh token. **Every other
  deployment** must set `cortexBff.auth` (both lists, and `realmAudience` if this chart's realm import or
  reconcile owns its clients) before it takes 0.4.85, or its BFF admits nobody; that is the intended
  failure, not a regression. The existing realm seals that compare a client with a base sha
  (`tests/test_openddil_delegate_client.py`, `tests/test_cortex_ui_redirects_chart.py`,
  `tests/test_oidc_broker_chart.py`) now check that the one added mapper is exactly `audience-bff` and
  compare the rest unchanged; the reconcile's two per-client audience regions carry begin/end markers for
  that. Two executed arms in `test_oidc_broker_chart.py` prove the repair adds the mapper when absent and
  leaves one emitting the audience alone, whatever its name. Seals:
  `tests/security/test_gateway_jwt_verification.py` (wrong audience, wrong issuer, either missing, an
  empty served list: each refused, each against the admitted control),
  `tests/mcp_seals/test_the_delegate_path_checks_audience_and_issuer.py` (every delegate in the sandbox
  values, on both `on_behalf_of` routes), and
  `tests/security/test_the_bff_accepts_only_served_issuers_and_audiences_chart.py` (the render).
- **The chart-version test reads git output as UTF-8** (`tests/test_chart_version_tracks_chart_content.py`;
  fin's finding). Its two text-mode `git` calls now pass `encoding="utf-8"`. Without it, Python decodes
  `git show` of this file with the locale's code page; on a Windows cp1252 box the em-dashes in these
  headings come back as mojibake or raise, and the seal reads the wrong text. The test is the only
  change; nothing in the chart, the values or the pod templates moves.
- **The root lock takes langfuse >= 4.7.0** (`pyproject.toml`, `uv.lock`; the architect, 2026-11-10).
  langfuse moves 4.0.6 → 4.15.6. SDKs below 4.7.0 lag the v2 observations read by about 15 minutes.
  The `<5` cap is Lane 1's: unbounded, the lock resolves 5.2.0 and moves opentelemetry with it. The
  lock change is langfuse alone. Engine images that build from the root lock pick it up on the next
  build; nothing in the chart moves.
- **The walkers join `obsolescence-deciders`** (`policy/users.yaml`, `policy/groups.yaml`,
  `tests/test_oidc_broker_chart.py`; gov). The architect ruled on 2026-11-10: "the walkers mirror alice, so
  erin and chris join obsolescence-deciders in the same PR that fixes it". #314 gave the group to alice
  only. The group has no persona.domain cell and no capability row grants it, so the walker seal counts it
  as part of the persona set the walkers mirror. Its arms were therefore red on master and on 0.4.84. The
  seal now counts 12 mirrored groups, citing the ruling. These are fixture grants, not a claim about who
  chooses a resolution in production. **Before this version rolls,** Chris runs topaz_sync by hand for
  erin's and chris's membership (the architect, 11-10). The realm import carries no groups, so nothing
  else needs syncing.

- **A dataset row can be drawn as `MULTI_SERIES`: several series over periods, read from the
  row's own asset.** Its `inputs.dataset` names `scope`, `period`, an optional `status` column,
  `per_period` (columns summed over the program's rows at each period) and `per_program` (columns
  holding one value across the program). The module declares `READS` and `SERIES`, and the loader
  holds the row to both. `render.series` and `render.target` are validated on the SDK's
  `MeasureSeries` and `MeasureSeriesReference` (iagent-mesh v0.9.15, which the fleet already
  pins); a target may name a series (`target: {series: bac}`). The envelope serves
  `status_period` from the data. The kind is still `dataset`, so the grant check, the CDRL
  refusal and the package refusal cover these rows unchanged. A column or status that varies
  within the program is a 502 with the new rule `varies_within_scope`.
- **Two rows, `fin_ev_cumulative` and `fin_eac_trend`, are coded to the EV contract,** whose
  `status_period` and `eac_reported` now say `produced_since: "0.12.0"`. They ship as **test
  fixtures** (`tests/finance/fixtures/measure_verbs/`), not samples: the live asset has neither
  column until dag-tools 0.12.0 materializes, and a shipped row would answer 502 `missing_column`.
  They move to `policy/overlays/sample/` with that pin.
- **The roll:** engine-fin's image changes; nothing in the values or pod templates does. The
  two EV rows register no verb until they ship as samples.
- **The fleet moves to iagent-mesh v0.9.17** (17 pyprojects, 17 locks, `domainBroker.meshSdkVersion`;
  gov; the architect, 11-08: "the v0.9.16 fleet pin is gov's (same as 0.9.15; one PR)"; 11-10: "v0.9.17
  fleet pin PR when the tag exists").
  - **What moves:** the root pyproject changes two lines. Every lock names the tag's commit (`8d1ee304`),
    and none still names v0.9.15's. Sixteen locks change 3 lines and the root lock 4, the same shape as
    the v0.9.15 move; the root lock keeps the langfuse floor above. `meshSdkVersion`'s closed-network
    comment and `option_deciders.yaml`'s measured note name the pin.
  - **Why:** ADR-0065 D (Lane 1's `obsolescence_resolution` row) puts `options` on its decide step. v0.9.15's
    step model forbids unknown fields and has no `options`. v0.9.16 added `HumanAwaitStep.options` and
    `lifecycle_status`, and v0.9.17 reshapes `ImpactRow` to the ruled nine fields (ADR-0065 §4). The fleet
    skips v0.9.16, whose three-field `ImpactRow` is superseded.
  - **What the SDK changes:** only additions; between the two tags nothing under `iagent_mesh/` is deleted,
    and its dependencies are unchanged. engine-o's `where_used.py` keeps its local `ImpactRow`; moving it
    onto the SDK's is lane 74's.
  - **Closed network:** the package calls itself 0.9.17, so `meshSdkSource: index` serves this pin.
  - **Not in this pin: `attestation` on the content-kind row.** v0.9.17 was tagged without it, so the
    field rides v0.9.18, and so do the `attestation: self` rows on `pcn` and `pdn`: an overlay row that
    declares the field does not load on an SDK without it.
- **The maintenance action record the runner writes at `released` now meets the SDK's `ActionRecord` on the
  writer side (architect ruling, 2026-11-10).** Every `work_order.task_refs[].graph_uri` carries the graph URI
  of the cited data-module node (fault-isolation, remove and install procedure, planning-interval), read off
  the declared `s1000d_fault_walk` by two new selects (and the planning module's node on its existing one), returned under `node_uris`, so `citations` keeps
  the shape the cross-repo contract pins; it is never null and never invented, and a walk that finds no node
  refuses the render. `provenance.manual_nodes_consulted` is a flat list of strings (the two remove/install
  modules rendered as `.0` and `.1`, as `task_refs` already did). The stored `9418f245` record is not
  rewritten. `work_order.option`, `work_order.readiness`, `provenance.case_definition`, `provenance.case_id`
  and `provenance.emitted_by` are unchanged and wait on SDK v0.9.19; the new seal
  `tests/test_the_written_action_record_meets_the_pinned_schema.py` tolerates `extra_forbidden` on exactly
  those fields only while the pinned model does not declare them.

- **fin's `data_provenance` says its ticket is pending** (#319). Ruled 2026-11-08: ADR-0065:133
  (URN, as-of and ticket id) stands and is marked unmet. The broker's ticket has carried
  `ticket_id`, `issued_at` and `as_of` since dag-tools 0.13.0 (#31; saf's seal in #330), but
  engine-fin pins its own dag-tools (v0.10.0) and its client discards the ticket. So an asset
  answer now reads `<banner> (ticket: pending) Source: <urn>` and claims no as-of. The URN stays
  last, so the live variance leg's suffix check is unchanged. The as-of/ticket-id seal stays a
  strict xfail, and its ticket pattern now refuses `pending`. The roll: engine-fin's image
  changes; nothing in the values or pod templates does.

- **engine-fin: with `FIN_DATASET_URN` set, the built-in measures read the asset as the caller**
  (ruled 2026-11-08 (fin): that is what the flag means). They now carry the asset's provenance and
  `data_source`, and a CDRL that sources one no longer refuses a program only the asset holds
  with a 422. A CA's `bac`, `wbs_id` and `obs_id`, and a work package's `bac` and `technique`,
  are absent rather than placeholders. With it unset nothing changes.
- **A measure's row declares where it reads under the flag: `source: asset | seed`** (ruled
  2026-11-09 (fin): per row, not per flag, because the funding 422 regressed the shipped canvas).
  The default is `asset`. `source: seed` needs a `reason` and a `ratified_by`, and its answer
  carries the notional banner and `data_source: {kind: seed, reason, ratified_by}`. A built-in is
  named only by a source-only row (`measure_id`, `source`, `reason`, `ratified_by`; any other key
  is refused). The seed layer ships `policy/measure_verbs/fin_funding_status.yaml`: `source: seed`,
  `reason: contract carries no funding lines yet`, `ratified_by: owner`, until the EV contract
  gains funding lines. So `fin_funding_status` keeps answering from the seed under the flag; an
  overlay row saying `source: asset` puts it on the asset, where it is a 422 `not_in_model`, never
  zero rows. A dataset-kind row reads its own asset and is refused if it carries `source`.
- **engine-fin: under `FIN_DATASET_URN`, `/package_export` runs as the caller over the asset,
  grant-checked like a CDRL**, in place of the 409 `asset_export_unsupported`. A caller without the
  grant is a 403 `access_denied` before anything is measured or written. `state_sha256` hashes the
  asset state the panels computed from, and the manifest and page name the asset. `recipient_readers`
  still governs who may receive the file, and its fetch asks no asset grant. **`program_finance`
  builds under the flag:** its funding panel is seed-sourced by its row, so the package computes
  over one state, the asset's facts with the seed's copy of the program's funding lines; the
  manifest's `program_source.seeded` and the page's provenance name the seeded panel with its
  reason, and a seed-sourced panel asks no asset grant.
  A declared or dataset-kind panel is a 503 from the builder, naming the
  panel, with nothing written, because the page's embedded `measures.py` cannot recompute it. A
  dataset-kind panel was a 409 with the flag unset too and is now that 503.
- **The roll (built-ins, #331):** engine-fin's image carries the seed layer's new
  `policy/measure_verbs/fin_funding_status.yaml` (Dockerfile.agent copies `policy/measure_verbs/`);
  nothing in the values or pod templates changes. The sandbox has `FIN_DATASET_URN` set, so at the
  roll its built-ins, packages and CDRLs read the asset as the caller, except funding, which stays
  on the seed by its row.
- **The where-used fixture carries PCN26-182's two parts, so a notice and where-used join on a part**
  (`policy/overlays/sample/product_structure/where_used.yaml`, `tests/test_where_used_joins_the_notice_parts.py`;
  74, #339). PCN26-182 is a synthetic notice OpenDDIL built (Chris, 2026-11-10). Its parts, 5530-182 and
  5530-183, are now two identities in the synthetic BOM, marked synthetic like the rest. Each resolves by
  the number the notice prints and by the component IRI the notice graph carries. 5530-182 sits under
  SUB-B: qty per E1 12 (ALPHA), E2 6 (BRAVO), and E3 is never served. 5530-183 is E1 only, at 2. The
  existing part's rows (26, 12) do not move. **The roll:** the fixture ships in every agent image
  (`Dockerfile.agent` copies `policy/overlays/`); nothing in the values or pod templates changes. Through
  0.4.84 the demo's where-used beat asks about the fixture part `0SYN1:PN-1001`; from this version it can
  ask about 5530-182. Whether a question grounded on the notice's Component reaches the verb is #341's.

- **fin's live leg: the time-phased rows ship, and the sandbox carries refusal probes** (approved
  2026-11-10 as one PR). `fin_ev_cumulative` and `fin_eac_trend` move from the test fixtures to
  `policy/overlays/sample/measure_verbs/`, menus included. Four probe rows go in a new sandbox-only
  overlay, `policy/overlays/sandbox/measure_verbs/`, each reading one of dag-tools 0.13.0's
  planted-refusal assets (`ev_refusal_fixture`, `ev_refusal_missing_column`,
  `ev_refusal_wrong_type`); they carry no menu. Their rail is all `granted_by: seed`,
  `ratified_by: owner`: alice reads the three assets, the eleven `NP-PLANT-*` programs are
  members-only for alice, and erin joins `NP-PLANT-NONE` as the asset gate's refusal control. The
  offline seal `tests/finance/test_the_refusal_probes_refuse_as_derived.py` runs every planted case
  through the real route; the live leg `tests/sandbox_e2e/test_the_refusal_fixture_refuses_live.py`
  skips, naming what is missing, until the roll. Four planted cases answer 200 today and are owed a
  refusal declared in the dataset contract (ruled 2026-11-10, a follow-up PR); until it lands each
  of their legs is a strict xfail asserting the refusal, offline and live, never a pass.
  `wrong_type`: dataset readers cast level and scope columns to String.
  `duplicate_work_package_period`: no reader checks a key, so the duplicated row is summed twice.
  `program_name_not_unique` and `work_package_in_two_accounts` repeat no row; no reader reads the
  column that varies.
- **The roll (live leg):** engine-fin's image changes (the new overlay directories ride the
  `policy/overlays/` COPY). `values-sandbox.yaml` changes: engine-fin's `MEASURE_VERB_OVERLAY_DIRS`
  gains `/app/policy/overlays/sandbox/measure_verbs`. Before the live leg can pass: Lane 1
  materialises the `mesh_demo_refusal` group and the catalog sync gives the three assets directory
  objects (until then grant_sync refuses the file, exit 3, as it did for ev_fixture); Chris syncs the
  three grants and eleven programs to Topaz. The asset URNs are by analogy with ev_fixture and are
  unverified until the live leg's FIRST leg passes.
- **The fleet's SDK pin moves from v0.9.17 to v0.9.18; `pcn` and `pdn` declare `attestation: self`** (gov;
  the architect, 11-10: "The pcn/pdn 'attestation: self' rows ride that PR"). All 17 pyprojects, their locks
  (`8d1ee304` → `2f47e9ee`, iagent-mesh alone in each) and `meshSdkVersion` move together.
  - **What v0.9.18 carries:** one field, `ContentKindRegistration.attestation: "self" | "second_party" | None`.
    `extra="forbid"` is why the two overlay rows ship in the same commit as the pin. Between the tags only
    `iagent_mesh/ingest.py` changes, and the dependencies do not.
  - **Not in v0.9.18:** the ActionRecord schema corrections and ImpactRow provenance the dispatch expected.
    Neither is in the tag nor on any SDK branch; ca's packet says the DataProvenance reshape waits on an
    architect ruling. They need a later SDK release and their own pin.
  - **Not yet read:** `promotion._declared_attestation` still returns `None`, so every kind gets the ruled
    default (`self`) whatever the row says. Wiring it to the row is Lane 1's.
  - **Closed network:** the package calls itself 0.9.18, so `meshSdkSource: index` serves this pin.
  - **The roll:** every engine image changes (the lock), and `meshSdkVersion` changes in values.
- **The `course` overlay row mirrors the doc-tools commit the sandbox runs; `.github/doc-tools.ref` moves
  to it** (gov; the architect, 11-10: "Bump .github/doc-tools.ref to the doc-tools commit that sandbox
  actually runs, read from helm ... not to doc-tools main"). The `doc-tools` release pins its image by
  digest, and that image's `org.opencontainers.image.revision` is `728afaf5`, doc-tools #195's merge. The
  ref moves `3f797294` → `728afaf5`. In the same commit, `course`'s passes replace
  `training.baml::ExtractConcepts` with `training.baml::ExtractSectionConcepts` and `concepts.normalise`,
  matching that commit's registry row.
  - **Drift:** both legs are green locally, the pinned leg at `728afaf5` and the main leg at `0f0e3db`
    (17 passed each). As a control, master's row against the pin fails the passes arm.
  - **The roll:** nothing changes. This is the platform's mirror of what doc-tools already serves.
- **engine-fin's dag-tools pin moves from v0.10.0 to v0.13.0** (`agent_fleet/finance_agent/pyproject.toml`
  and its lock; gov; the architect, 11-10: "engine-fin's dag-tools pin from v0.10.0 to v0.13.0, so fin can
  read the ticket through"). v0.13.0 is the release the root already takes from PyPI (`edgy-dag-tools==0.13.0`).
  At that tag the broker stamps each ticket with its id, issued-at and as-of (`ticket_identity`), and the
  client adds `get_dataframe_with_ticket` beside `get_dataframe`. Those are steps 1 and 2 of fin's 11-07
  plan. Step 3, rendering the as-of and ticket id on fin's provenance line and dropping its strict xfail,
  is fin's own PR on this pin. The lock change is edgy-dag-tools alone (`d8a23d3e` → `bed53b9c`). Between
  the tags, dag-tools' base dependencies are unchanged; the one addition is `s3fs` on the `broker` extra,
  which engine-fin does not install. The root pyproject's note on the two pins names the new tag.
  **The roll:** engine-fin's image changes; nothing in the values or pod templates does.
- **Every engine is served the BFF's token lists (chart half).** All 16 engine Deployments and
  mesh-registrar get `MESH_JWT_ACCEPTED_ISSUERS` and `MESH_JWT_ACCEPTED_AUDIENCES` (the same lists as
  `cortexBff.auth`, one copy in values; empty stays empty and refuses everything) and `MESH_JWT_JWKS_URL`
  (the effective `KEYCLOAK_REALM_URL` + `/protocol/openid-connect/certs`), rendered last in the container env
  so `agentFleet.env` cannot widen them. New key `agentFleet.transportAuth.require`, default `false`
  (OBSERVE): true adds `REQUIRE_TRANSPORT_AUTH=true`. The SDK reads these variables from v0.9.20; until
  an engine image carries it they are inert. Probe paths need no change: `/health` and
  mesh-registrar's `/v1/healthz` are already exempt.

- **Where-used is registered a second time, on the notice graph's Component** (`agent_fleet/ontology_service/where_used.py`,
  `agent_fleet/ontology_service/main.py`, `tests/test_where_used_takes_the_notice_graphs_component.py`; 74, #341;
  ruled by Chris, 2026-11-10). The router walks `rdfs:subClassOf*` from an instance's class to a verb's input. No
  path is declared from `pcn:Component` to `ps:Part`, so a question grounded on a notice's part was never offered
  where-used. The read already resolves that IRI through #339's alias row. engine-o now registers the verb on
  both inputs, under two names (one name registered twice deletes the first edge). Every other field is shared,
  so the verb keeps one description. As ruled, Component is not put under `ps:Part`, because that over-claims; a
  seal fails if a subClassOf path lands. Whether Component sits under `ps:ManufacturerPart` is board item
  `01M74258XJ8AWRV68MFA49YW9V`, open and parked. Seals: alice reads E1 12 and E2 6 from the Component's IRI, and
  bob reads E1 only; deleting the alias rows turns them red with `unknown_part`. **The roll:** engine-o's image
  changes; nothing in the values or pod templates moves. Engines register only at startup, so the new edge
  appears only after engine-o restarts. The existing edge is kept, so there is nothing to delete. After the roll,
  read the new edge, then ask "where is part 5530-182 used" as alice and as bob.
- **The fleet's SDK pin moves from v0.9.18 to v0.9.19** (gov; the architect, 11-10: "gov: once the tag is
  pushed, open the v0.9.19 pin move on the 0.4.85 train"). The 17 pyprojects, their locks (`2f47e9ee` →
  `ef7a6f35`, iagent-mesh alone in each) and `meshSdkVersion` move together. This pin unblocks the OpenDDIL
  sample packet.
  - **What v0.9.19 carries:**
    - `ActionRecord`: `WorkOrder.option`, `WorkOrder.readiness`, `ActionProvenance.case_definition`,
      `ActionProvenance.case_id` and `ActionProvenance.emitted_by`. All five are optional strings with
      no enum, and `extra="forbid"` stays.
    - `ACTION_CONTRACT_VERSION = "2"`.
    - `DataProvenance.dataset_urn` and `.ticket_id` become optional (absent rather than a placeholder);
      `as_of` stays required.
    - Between the tags, the SDK's dependencies are unchanged.
  - **Not in v0.9.19:** more than one provenance entry per `ImpactRow` (lane 74's other #337 ask). It is
    still unruled.
  - **Seals:** `tests/test_the_written_action_record_meets_the_pinned_schema.py` reads its allowance for the
    five fields from the pinned `model_fields`, so it tightens with no edit.
  - **Closed network:** the package calls itself 0.9.19, so `meshSdkSource: index` serves this pin.
  - **The roll:** every engine image changes (the lock), and `meshSdkVersion` changes in values.
- **Langfuse v4: the replay-safe boundary moves to provenance-telemetry 0.2.0, and every `/health`
  reports `telemetry_misses`** (#340; `pyproject.toml` and the data_analyst, weaviate_expert,
  presentation_agent, neo4j_expert, ontology_service and restate_analyst pyprojects with their
  `uv.lock`s, `baml_shared/telemetry.py`, the three boundary callers, every health route,
  `.githooks/lanes`, ADR-0038; perf, the architect, 2026-11-10). Langfuse Cloud stops accepting legacy
  ingestion trace and span events on 2026-11-16. Through 0.4.84, the shim's `emit_boundary` used that
  path (restate_analyst, data_analyst, neo4j_expert). The root and those six engines now pin
  `provenance-telemetry==0.2.0` (PyPI; tag `v0.2.0` = `d73347d3`). The shim re-exports the leaf's
  boundary primitives, which export over OTLP. The callers pass `mapping=`/`values=`, so a boundary's
  children carry the trace attributes v4 filters on. Each lock moves that one package and nothing else.
  On v4 a re-exported span id is a duplicate, not an upsert. One boundary span per execution therefore
  rests on the replay journal (ADR-0038, *Amendment 2026-11-10*). `telemetry_misses` is on every serving
  health body (17 services and mesh_registrar's `/v1/healthz`). It is an int where the leaf is installed
  and `null` where it is not. graph_host's and ontology_service's early 503s stay without it (ruled).
  **Roll consequence:** the pins take effect only on a roll. After the roll, `telemetry_misses` reads
  `0` on the six leaf engines and cortex-bff and `null` on the rest. A non-zero value means Langfuse is
  refusing the exports (a stale key, for example), so read it before calling the roll done. Nothing in
  the chart moves. Seals: `tests/perf/test_health_reports_telemetry_misses.py` (a census of every health
  route, floor 17, with a positive control) and `tests/test_replay_safe_boundary.py` (rewritten to an
  in-memory OTLP exporter; "re-emit upserts" became "emitted once across a replay").
- **The sandbox sets `LANGFUSE_TRACING_ENVIRONMENT: "sandbox"`** (`values-sandbox.yaml`, beside
  `DEPLOY_ENV` in `agentFleet.env`; the architect, 2026-11-10: "set per deployment in helm values
  (sandbox: "sandbox")"). On provenance-telemetry 0.2.0 the boundary span takes its environment from
  `DEPLOY_ENV`, and the spans the Langfuse SDK builds under it take theirs from
  `LANGFUSE_TRACING_ENVIRONMENT`. That was unset, so a boundary and its children landed in different
  environments (`sandbox` and `default`). From 0.2.1 the boundary reads the SDK's setting too, so the key
  must land no later than the 0.2.1 pin. The key reaches every pod that emits spans through the release's
  ConfigMap: in the sandbox render, cortex-bff, every engine, central-gateway, mesh-registrar, the
  projector and the Dagster pods mount it, and no container `env` overrides it. The live `iagent-secrets` carries no key of that name, so the ConfigMap's
  value is the one a pod sees. **Roll consequence:** new sandbox spans move from Langfuse environment
  `default` to `sandbox`; a view or query filtered on `default` stops showing them. Spans already written
  keep `default`. A pod reads the key at start. Nothing checksums the ConfigMap, so the change takes
  effect because 0.4.85's chart version restarts every pod. No image changes.
- **SECURITY: dag-tools v0.14.0; the sandbox gateway enforces with the BFF's lists** (`pyproject.toml`,
  `agent_fleet/finance_agent/pyproject.toml`, both locks, `values.yaml` `global.imageDigests`,
  `templates/_helpers.tpl` `gatewayTokenEnv`, `templates/engines.yaml`, `values-sandbox.yaml`; the
  architect, 2026-11-11). The pin moves from 0.13.0 to 0.14.0: the library (root, from PyPI; engine-fin,
  tag `v0.14.0`) and both images by digest (`central-gateway`
  `sha256:deedd6c9…`, `user-deployment` `sha256:f8cbcad8…`, each an index with linux/arm64, `= :sha-33a0262`).
  engine-data-analyst's pre-rename SHA pin is unchanged. v0.14.0's gateway checks a token's issuer against
  a list and its audience against a list, and reads the principal once (an unverified token names nobody).
  The chart serves it the BFF's lists, last in the container env, and refuses a hand-set name that would
  widen them. **The sandbox moves `GATEWAY_IDENTITY_POSTURE` from `observe` to `enforce` in the same roll**;
  the internal doors' `INTERNAL_DOOR_POSTURE` stays unset (observe). **Post-roll check:** the gateway's
  startup line reads `posture=enforce … enforce_ready=yes`, and a token for another audience is refused.
  Seal: `tests/security/test_the_gateway_is_served_the_bff_token_lists_chart.py` (12 tests) runs dag-tools'
  own `accepted_issuers`, `accepted_audiences` and `announce` over the rendered env; dropping the include
  turns 11 red, and the posture back to `observe` turns 1 red.
- **Promotion reads its attestation from the content-kind row** (`src/iagent/promotion.py`; saf).
  `_declared_attestation` returns the registered kind's `attestation` (SDK v0.9.18,
  `ContentKindRegistration.attestation`). A kind that is not registered, or that declares none, keeps
  `ATTESTATION_DEFAULT`. A value outside `ATTESTATION_MODES` is a 503 `attestation_undeclarable`.
  Seal: `tests/test_the_attestation_is_read_from_the_kind_row.py`.
- **The export profile server** (`src/iagent/export_profiles.py`, `src/iagent/gateway.py`,
  `src/iagent/ingest_api.py`, `values.yaml` policy overlay, `policy/exports/`,
  `policy/overlays/sample/exports/`, `policy/capability_grants.yaml`; saf):
  - Profiles load from `INGEST_EXPORT_PROFILE_OVERLAY_DIRS` as well as the image.
  - A profile declares `accepts`, `grain`, `version` and `exportable_states`.
  - The listing is filtered by the caller's `can_export:<profile>`.
  - `POST /ingest/export/notices` exports by notice ids, with `check_only`. Every call writes the audit
    line `iagent.audit.ingest_export`.
  - It refuses with `not_entitled_to_export_batch`, `not_entitled_to_export`,
    `export_profile_unknown` (422), `export_notice_ids_invalid` and `export_notices_unexportable`.

  It also ships two sample profiles, `part-list` and `part-list-reviewed`. Each has a grant row to
  `alert-processors`, which Topaz needs before the roll. Seal:
  `tests/routing/test_the_export_profile_server_is_sealed.py`.
- **cortex-ui moves from db45763 to a255a8e, and the sandbox turns `reviewExport` on** (`values.yaml`
  `global.imageDigests`, `values-sandbox.yaml` `cortexUi.env.VITE_FEATURES`). The image is
  `sha256:cb902ea0…`, an index with linux/arm64, built against `8c3eb9af` (the merge of #356). It is the
  review-export pairing:
  - "Export as…" on the review card offers only the granted profiles whose `exportable_states` hold the
    notice's stage, so a `review` notice gets `part-list-reviewed` only.
  - The lasso bar shows `check_only`'s `state_not_exportable` rows and downloads only the notices that
    cleared.
  - Select-by-range stays hidden until 0.4.86.

  The flag is read at container start, so no rebuild is needed.

  **Post-roll check:** a viewer holding `ingest:exportBatch` and the `part-list-reviewed` grant sees "Export as…"
  on a `review` notice, offering `part-list-reviewed` alone. That needs the BFF to load the sample export overlay,
  which saf's seed-job fix sets in sandbox. Without it, a `review` notice is offered nothing and a `promoted`
  one is offered `default-csv` and `default-json`.
- **An unknown `can_export` row is refused alone; no grant is not an error** (`policy/sync/capability_grant_sync.py`,
  `policy/sync/validate_policy.py`, `templates/_helpers.tpl` `podOverlayEnv`, `templates/topaz-seed-cronjob.yaml`,
  `templates/task-grant-sync-job.yaml`, `values-sandbox.yaml`, `policy/capability_grants.yaml`; saf, the
  architect 2026-11-11). "Known" means the image's base profiles plus the overlay directories this
  deployment loads.
  - `capability_grant_sync` refuses a row naming an unknown profile on its own. It logs
    `REFUSED ROW capability[can_export:<name>]…` on stderr, applies the rest, prints
    `can_export rows: N applied, M refused`, and exits 0.
  - If the known set cannot be composed, it refuses nothing and warns.
  - `validate_policy` no longer errors on an unknown name or on a profile with no row. It still refuses
    a name that appears in two kinds.
  - The topaz-seed CronJob and the task-grant-sync Job get the same overlay env as the pods
    (`podOverlayEnv`). The sandbox sets `INGEST_EXPORT_PROFILE_OVERLAY_DIRS` to the sample overlay, so
    the two sample rows apply there.

  A deployment without the sample overlay refuses those two rows by name, and its Job stays green.
  Seal: `tests/security/test_an_export_grant_names_a_known_profile_or_that_row_is_refused.py`.

## 0.4.84 — 2026-11-10

Entries merged after the 0.4.83 tag (`3a23fce4`), through `27d59a39`. The architect, 2026-11-10:
"0.4.83 stands where the automation put it (3a23fce4) and never rolls; it lacks the hotfix.
Everything after it ships as 0.4.84." This is the version the sandbox rolls next.

**What merged, and where each one is:**

| item | where |
| --- | --- |
| #310 engine-fin registers the verb in its `endpoint_url` path | merged at `57f16df2`; through the images; below |
| #322 the 503 seals find their sites by what they call | merged at `5fa0f3e4`; through the images |
| #323 gov: `arrives_as` and `label` on the nine kinds that have a row | merged at `8095d651`; policy overlay |
| #328 dag-tools 0.13.0 | merged at `af87f0c0`; root pin, two digests; below |
| #312 fin: a measure row declares its menu placement | merged at `7a9b19e4`; through the images; below |
| #332 the walk hotfix: a case at its terminal frees its episode | merged at `27d59a39`; through the images; below |

0.4.84 also carries everything in 0.4.83, which never rolled. The sandbox goes from 0.4.82 to this
version.

**Before this version rolls:**

1. Chris syncs Topaz for `obsolescence-deciders` (#314, in 0.4.83). task-grant-sync exits 5 on a
   group Topaz does not hold, so the sync comes before the roll.
2. The values diff against the live release goes in front of whoever approves the roll.
3. After the roll, `release` is sent on `9062f943`'s episode (the hotfix entry below), and the
   episode is read free.
4. After the roll, re-materialise `ev_fixture` and the three refusal assets.

**Not in this version:**

- **gov's walker fix** (erin and chris join `obsolescence-deciders`, mirroring alice). No PR had
  merged at the cut. Until it does, `test_oidc_broker_chart`'s walker arms stay red, and erin and
  chris are not obsolescence deciders on this version.
- **iagent-mesh v0.9.17** (gov's pin PR #329, not merged at the cut). The fleet stays on v0.9.15.
- **fin's #316, #319 and #331**, not merged at the cut.
- **perf's tracing PR #327** (Chris, 11-10: perf is re-basing on provenance-telemetry).
- **ADR-0065 D, Lane 1's half** (the `obsolescence_resolution` workflow row and the runner-side
  trigger) is not built. #314 ships the deciders' rail it will read.

**A case at its terminal frees its episode; a disposing emit ends its definition** (#332, the walk
hotfix; architect, 2026-11-10: "'open' means the case has not reached a terminal stage
(released/closed/rejected), never that a workflow is alive").

- **What failed:** at 16:33Z on the walk, OpenDDIL's occurrence `62b9e840` attached to case
  `9062f943`, which was released on 10-29. That case's last instance started on the pre-0.4.72
  `maint_release`, which emitted `released` and then waited on a `tier_ack` nobody sends. Its
  workflow never returned, so its episode never released, and the door answered with October's
  case.
- **Open is now the stage, not the run.** `_run_case` sends `CaseEpisode.release` as soon as a
  chaining table names a terminal, before the action-record writes, the stamp and the summary.
  It is no longer sent after the loop. A failure after the terminal sends it again, and `release`
  from a case that no longer holds the episode is a no-op. The terminals are the tables'
  `terminals:`, so no case word enters code.
- **A disposing emit ends its definition.** In `_run_definition`, an `emit` with `disposes` returns
  the instance's outcome at once. Steps after it never run. No shipped definition has a step after
  a disposing emit (census of the 14 under `policy/`), so nothing current changes.
- **The seal:** `tests/test_an_occurrence_attaches_to_its_open_episode.py` gains two arms:
  - A decided case whose definition still has an await after its disposing emit closes, and a new
    occurrence opens a new case naming it as `predecessor`. Without the break, it never closes.
  - A case whose run is still writing after its terminal frees its episode. With the release
    after the loop, the new occurrence attaches.
  - The control is the existing open-case arm: a case parked before its decision still holds.
- **Already-stuck cases are not repaired by this code.** `9062f943`'s run and its instance `~5`
  stay suspended, and the episode stays held, until a live action frees them. Ruled (architect,
  2026-11-10): after the roll, `release` is sent on its episode. The case was released in October;
  that is its true history, and it becomes the next case's predecessor. It is never cancelled into
  "failed". Instance `~5` is never resumed on this code: its journal holds the old trailing step.
  `62b9e840` stays recorded as attached to `9062f943`; the re-walk uses a new occurrence.
- **The roll:** the restate_analyst engine's image changes; nothing in its values or pod template does.

- **A measure row may declare its menu placement in a `menu:` block** (#312), and the two sample
  flow rows (`fin_flow_acwp`, `fin_flow_eac_variance`) do: subject `fin:DeclaredMeasureSeries`,
  archetype `mesh:FlowDecomposition`, `persona_fit` `[PROGRAM_FINANCE_ANALYST]`, `domain_fit`
  `[PROGRAM_FINANCE]` (architect, 2026-11-07: the menu row is a registry row, not a cortex
  constant). The loader holds exactly those four keys. It refuses a `subject` other than the
  declared class, an `archetype` other than the class of `render.shape`, and a `domain_fit`
  outside `policy.cells`. Nothing serves the block yet; the BFF serving it is the next step.
- **The roll:** engine-fin's image and the sample overlay change; nothing in the values or pod
  templates does.

- **engine-fin registers each verb with the verb in its `endpoint_url` path, at the call** (#310).
  `_registration_calls()` now carries each measure's `fn`, and the lifespan builds
  `endpoint_url=f"{base}/measure/{_call['fn']}"`. Before, the list carried the finished URL and the
  call passed `_call["endpoint_url"]`, which hid the verb from safety's
  `test_THE_VERB_IS_IN_THE_PATH_not_in_the_body` and turned it red. The registered URLs are the
  same strings as before, so the mesh sees no change.
- **The roll:** engine-fin's image changes; nothing in its values or pod template does.

**dag-tools 0.13.0 (tag at `bed53b9`)** (#328; the architect, via Chris: "dag-tools pin for 0.4.83
is 0.13.0". It merged after the 0.4.83 tag, so it ships here.)

- **What moves:**
  - the root `pyproject.toml` pin, `edgy-dag-tools==0.13.0`; the lock moves that one package only;
  - `central-gateway` → `sha256:9c9a99ee…`;
  - `user-deployment` → `sha256:d385757d…`;
  - the brokered-read seal (below).
- **The digests were read 11-10 by Docker-Content-Digest:**
  - `:0.13.0`, `:0.13` and `:sha-bed53b9` resolve to the same index for both images, with
    linux/amd64 and linux/arm64. This is the first release since dag-tools #16 in which the tag and
    the commit build are one artifact.
  - A tag that does not exist gives 404.
- **What 0.13.0 adds over 0.11.0:**
  - #31: a broker ticket names which read it is and over what version of the data.
  - #32: the `ev_fixture` demo rows a governed read is supposed to refuse, one per contract rule.
  - From 0.12.0, which this repo never pinned:
    - the `ev_fixture` status period and reported estimate;
    - the query tag (`dag_tools.audit.tag`, the tagged warehouse resource that refuses to send a
      read with no principal) and the read audit;
    - classification label propagation through column lineage;
    - the otel-api-sync concurrency cap;
    - contract-mapping;
    - the qual probe work.
  - No owner packet for 0.13.0 has reached Lane 1, so which of these are inert for this chart is
    not measured here.
- **The brokered-read seal turns on.** `tests/test_every_brokered_read_carries_a_principal.py` held
  its arms behind xfail markers conditioned on `dag_tools.audit.tag`, the tagged warehouse resource
  and the gateway identity module being absent. 0.13.0 ships all three.
  - A marker like that switches itself off when the pin moves and never reports an XPASS, so the
    markers are removed. The arms now run unconditionally: five pass.
  - The observe-posture arm (an authorize naming nobody hands the broker `subject=None`) stays a
    strict xfail on the code.
- **Not moved:** `agent_fleet/finance_agent` (v0.10.0) and `agent_fleet/data_analyst` (the pre-rename
  SHA) pin dag-tools in their own projects.
- **The roll:** after it, re-materialise `ev_fixture` and the three refusal assets (the list above).

## 0.4.83 — 2026-11-10 (tagged, never rolled)

Entries merged after the 0.4.82 cut (`98c824aa`), through the cut merge `3a23fce4`. Cut on Chris's
11-09 word: "cut 0.4.83 tonight, do not roll". The cortex pin is the architect's ("0.4.83 cortex
pin = db45763"), and the attestation change is ruled 2026-11-09. chart-releaser tagged
`invincible-agent-0.4.83` at `3a23fce4` on the version bump's merge. The architect, 2026-11-10:
it "stands where the automation put it (3a23fce4) and never rolls; it lacks the hotfix." Everything
here ships to the sandbox in 0.4.84.

**What merged, and where each one is:**

| item | where |
| --- | --- |
| #324 attestation is declared, not constant (ingest-v1 1.9.0) | merged at `de1873c2`; through the images; below |
| #325 the act refuses on the served `excluded`; `Attestation` declared (ingest-v1 1.9.1) | merged at `4f2dac35`; through the images; below |
| #309, #311, #313 `delegate_not_seeder`; the draft card's `task_id` comes from the runner | through the images; below |
| #321 the case serves its `intake` label | merged at `17007300`; through the images; below |
| #320 fin serves the CDRL a program only the asset holds | merged at `236d0311`; through the images; below |
| #314 gov: lifecycle vocabulary, SKOS export, the obsolescence option deciders | merged at `3ebfd706`; policy; **names the new Topaz group `obsolescence-deciders`** |
| #317 ADR-0065 C, the obsolescence slice of the product vocabulary | merged at `74a0ccca`; ontology |
| #315 engine-o: where is this part used (ADR-0065 §4, item E) | merged at `1691a290`; through the images |
| #306 the engine reads the workflow DSL from the SDK | merged at `f7e7d1da`; through the images |
| #288 gov: #282's two missed commits | merged at `319b3af4`; policy |
| #307, #308, #318 | docs and board only; nothing to carry |
| cortex db45763 | below |

**The dropper may promote under `self`; the task serves who may not** (#324, #325; architect,
2026-11-09). Separation of duties on a promotion is a declared property,
`attestation: self | second_party`, default `self`. At work the person who drops a notice
validates, promotes and exports it.

- **Filing** stamps `payload.attestation = {mode, excluded}` on a `document_promotion` task.
  `excluded` is empty under `self`; under `second_party` it holds the dropper's `authz_id` and
  `on_behalf_of`.
- **The act** refuses 403 `dropper_cannot_attest_origin` only under `second_party`, and only for the
  ids in the served `excluded`. It never recomputes them from `dropped_by`. A declaration that is
  neither mode, or a malformed block, is 503 `attestation_undeclarable`, and nothing is written.
- **The record** names who attested: `attestation {mode, attested_by, self_attested}` on the
  human_review check, plus `origin_attested_by` and `origin_self_attested` on the origin write.
- **The declaration seam** `promotion._declared_attestation` returns nothing until gov names the
  row, so every task is `self` on this cut.
- **ingest-v1 1.9.1** declares `HumanTask.payload` as `TaskPayload` with
  `attestation: Attestation`.

**cortex-ui frontend db45763 (`sha256:b320303c…`)**

- It adds to 01fa313: the dropper hold reads `payload.attestation.excluded` and derives nothing from
  `dropped_by`. A malformed block holds Promote (fail closed). A structural 403 shows the server's
  `message` inline.
- Build Containers run 42743511504. The full tag resolves to the digest, an OCI index for amd64
  and arm64. The short tag and an altered digest give 404.
- Until 0.4.84 rolls, the live card still hides Promote from the dropper.

- **A foreign delegate's attach is refused as `delegate_not_seeder`.** Chris, 2026-11-07 (saf):
  the code is `delegate_not_seeder`, in `detail["error"]`. #289 refused it as
  `not_the_seeding_delegate`; the behaviour is unchanged (403, nothing written), only the code
  is renamed, at its one home (`workflow_runner.NOT_THE_SEEDER`) and the door's 403. saf's seal
  `tests/test_a_delegate_attaches_only_to_a_case_it_seeded.py` loses its strict xfail.
- The case answers the task it opened (`WorkflowRunner/<case>/opened_task`): the instance tells its
  case the id it minted (`task_opened`, the first task wins), the gateway asks the case for it and
  fills the draft card's `task_id` from the answer (absent when unanswered, never null), and saf's
  strict xfail is removed. Chris, 2026-11-07 (saf).
- The case serves its `intake` label: the label of its `received` row, as the trigger declares it
  (`intake:`). The runner stamps it on the case at open, and the case read serves it. The key is
  absent when the trigger declares none, or for a case opened before the stamp. The architect,
  2026-11-08: "served by the runner from the workflow declaration ... No word in code on either
  side." Cortex reads it.

- **fin serves the CDRL a program only the asset holds.** `/cdrl_export` exported such a program
  (a profile sourcing only declared measures computes over the asset), and the BFF's fetch of the
  file it had just written was a 404: `/artifact`'s closed set is the composed profiles crossed
  with the seed's programs. The engine now records what it wrote for a program outside the seed
  (`.fin-cdrl-origins.json`, beside the files) and the fetch reads that record only when the
  derived set misses, re-deriving the name through `cdrl.artifact_filename` (a planted entry
  serves nothing). Visibility, cells and grants are checked as before, except that a non-member
  gets 404 rather than 403, because a 403 would confirm that the program exists. A profile with a
  built-in source still refuses such a program with a 422 `not_in_model` at export: the built-in
  reads the seed.

## 0.4.82 — 2026-11-08

Entries merged after the 0.4.81 tag (`f08217b2`), cut by Chris's 11-07 train: "#290, #298, #300,
#287 → #291 → #295, #294, #285, #271; then cut 0.4.82 (01fa313, the class mesh:FlowDecomposition,
the seal change above)".

**What the train names, and where each one is:**

| item | where |
| --- | --- |
| #290 `/me/entitlements` serves the caller's capabilities (G6, ingest-v1 1.7.0) | merged at `c3b51ed7`; through the images |
| #298 G5, every MCP route declares its 401 and 403 | merged at `fbe7b3e7`; through the images |
| #303 master's PDP-503 red from #290, and G5's structural 403 member (ingest-v1 1.8.1) | merged at `71401055`; through the images |
| #287 every brokered read carries a principal; a delegate attaches only to its own case | merged at `c9e676e9`; seal only |
| #291 the foreign-delegate refusal names `delegate_not_seeder` | merged at `ee56706f`; seal only |
| #295 the draft card task_id against the minted long form (strict xfail) | merged at `0d9d33b1`; seal only |
| #285 a placeholder held in a tuple binds | merged at `3949ade8`; through the images |
| #271 | already in 0.4.81; nothing to carry |
| #300 the fleet on iagent-mesh v0.9.15 | merged into this cut; below |
| #294 #255's two flow rows ship as samples | merged into this cut; below |
| the chart-version seal | below |
| `mesh:FlowDecomposition` | below |
| `data_provenance` on MULTI_SERIES | below |
| cortex 01fa313 | below |

**Also in the range, docs and board only:** #292, #297, #302 and #304 (the board), #293 (ADR-0064
signed), #296 (ADR-0067 references openddil ADR-0056), and #299 (ADR-0065 Proposed).

**A pending bump is not drift: the chart-version seal (the architect, via Chris, 11-08).**

- **What changed:** the release guard accepts a `## <next> — not yet cut` CHANGELOG entry as the
  pending bump. It fails only when `helm/**` changes with neither a bump nor that entry. Before,
  every `helm/**` PR merged between cuts turned master red (#277, #262, #300, #294).
- **How:** `scripts/chart_version_seal.py` decides one of three verdicts.
  - `release`: Chart.yaml's version is unpublished.
  - `pending`: the version is published, and the CHANGELOG opens `## X — not yet cut` for an
    unpublished X above it. The run publishes nothing and is green.
  - `refuse`: neither a bump nor that entry. The 0.3.36 failure stays refused. A release whose
    own heading still says `not yet cut` is also refused: the cut dates the heading.
- `release-helm-charts.yml` runs it as step `version_seal` and gates every later step on
  `pending != 'true'`. `tests/test_chart_version_seal.py` seals the verdicts, five near-miss
  headings, the real files and the wiring.
- **For lanes:** a PR that changes `helm/**` between cuts opens or extends the
  `## <next> — not yet cut` entry at the top of this file.

**The mcp-chart reference seal searches the chart, not the directory.** The test that the main
chart does not reference `iagent-mesh-mcp` walked every file under `helm/invincible-agent`. So the
prose in this file's 0.4.74 entry turned it red. It now applies the chart's own `.helmignore`, so
`*.md` is out. A control shows that the same words in a CHANGELOG are not a hit and a planted
template line is.

**`mesh:FlowDecomposition`, a generic archetype (Chris, 11-07: "the archetype is not finance's").**

- One total split into the parts it flows into, as a flat edge table, root edge first. It sits
  beside `mesh:MultiSeries` in `setup/ontologies/mesh_system.ttl`.
- It is step 1 of the flow order: this class, then fin's `menu:` block on the overlay rows, then
  the projector row, then cortex's menu. No binding names it yet, so the flow card still draws
  nothing on this cut. The projector row stays held on `lane/01-flow-decomposition-is-projected`
  until fin's `menu:` block exists.
- It reaches the graph at the next prime.

**`data_provenance` arrives on the MULTI_SERIES card.**

- The projector's MULTI_SERIES tuple gains `data_provenance`. fin sent it, and no card received it.
  The target is `("rows", ("series", "reference", "verdict", "value_label", "scope_label",
  "data_provenance"))`. cost's and safety's MULTI_SERIES producers do not send it, and an absent
  key is not carried.
- `tests/finance/test_provenance_arrives_whole.py` drives fin_burn_rate and
  fin_performance_indices through their real routes and the real projector. The field arrives
  verbatim, and a control watches it drop without the tuple entry.
- **Still owed, by fin:** the ruled content is "dataset URN, as-of, ticket id". An asset answer
  names its URN. It carries no as-of and no ticket id, because `asset_inputs.provenance` emits the
  banner and ` Source: <urn>` only. That arm is a strict xfail and turns red when fin adds them.

**cortex-ui frontend 01fa313 (`sha256:2b625433…`)**

- It adds to 93d76e8: the flow card reads the served `render` block (0dc5366) and draws the
  `data_provenance` banner (01fa313). Cortex's MULTI_SERIES card does not read `data_provenance`
  yet; its validator ignores the extra key.
- The flow card still draws nothing on this cut, for the reason above.

**The fleet moves to iagent-mesh v0.9.15 (gov, ruled by Chris 11-07: "Pin moves are gov's rail").**

- **What moves:** 17 pyprojects (the root has two lines), `domainBroker.meshSdkVersion`, and the 17 locks that pin the SDK. In each lock the only lines that change are the SDK's `rev`, its commit (`5a526b67`) and its `version`. `__all__` only grows between v0.9.13 and v0.9.15.
- **Why:** lane 74's migration onto the SDK's DSL classes needs v0.9.15. v0.9.13's frozen `steps` tuple reported a phantom `too_short`; v0.9.15 replaces it with a model-level `_steps_are_present` check.
- **Closed network:** v0.9.15's package calls itself 0.9.15. The v0.9.13 exception, where it built as 0.9.12, is gone, so `meshSdkSource: index` can serve this pin from an internal PyPI that holds the tag's sdist or wheel.

- **engine-fin: the two flow-decomposition rows ship as samples** (#255's rows, architect dispatch
  2026-11-06). `fin_flow_acwp` (verb `finFlowActualCost`) and `fin_flow_eac_variance` (verb
  `finFlowEacVariance`) move from `tests/finance/overlays/` to `policy/overlays/sample/measure_verbs/`, which the sandbox
  loads (`MEASURE_VERB_OVERLAY_DIRS`). So both verbs register at engine-fin's next start. Each row
  reads the `ev_fixture` asset as the caller: a caller holding the reader grant on its URN gets the
  edge table, and anyone else gets 403 `access_denied`. A caller with no bearer gets 401.
  - **No new reader rows** (Chris, 2026-11-06). alice, an NP-MERIDIAN member, already holds the
    `ev_fixture` grant. erin, also a member, stays the asset-gate refusal control. bob, who is not
    a member, stays the program-gate control. Every persona who should see the rows already can.
  - **Nothing here restarts a pod**: no chart template or values change. The verbs appear when
    engine-fin next starts, which is at the next roll.

## 0.4.81 — 2026-11-07

Entries merged after the 0.4.80 tag (`73d18c23`), cut by the architect's 11-07 list.

**This cut fixes master's red Build.** #277 (`9bb11c97`) changed `helm/**` while `Chart.yaml` still
said 0.4.80, already published as `invincible-agent-0.4.80`, so the release guard failed the Build.
Master's later Builds were green only because their release job skipped (no `helm/**` change). The
bump to 0.4.81 is the fix.

**What the architect's list names, and where each one is:**

| item | where |
| --- | --- |
| #277 the sandbox fin dataset flag | below |
| #276 the `can_decide:<workflow_id>.<option>` rail, validator only (ADR-0065 provisional) | in this range |
| #281 ADR-0064 aligned to openddil ADR-0055 | in this range |
| #283 an occurrence attaches to its open episode; the case read's new fields | below |
| #289 a delegate attaches only to a case it seeded (saf's finding on #283; not on the architect's list, Chris's ruling for #283's security half) | merged at `2ebb91d0`; in the #283 entry below |
| #280 fin: an asset-backed CDRL measure is read as the caller | merged at `b71a6aa2`; in the engine-fin entry below |
| cortex 93d76e8 | below |
| #260, the digest map, the pub-tools `ed93f7b1` pin, dag-tools v0.11.0, the acryl-datahub fix (#267) | already in 0.4.80; nothing to carry |

The acryl-datahub pin is the lock: since #267, the control-plane image installs the version
`uv.lock` names, and nothing re-resolves it (see 0.4.80's entry).

Forks 1 and 3 of #251 (item `01M6KF81WMJJXVKQAP12M0QTMY`) are not built, so they are not in this
cut.

**Also in the range, all shipped through the images:** #257 and #271 (socratic v3, ADR-0061), #266
(ADR-0064 Proposed), #268 and #282 (the `cleared_for:<level>` and `holds:<dimension>:<value>`
rails, validator only), #270 (validate_policy reads dag-tools' `gateway_routes.json`), #272 (the
course overlay pin), #273 and #274 (`mirror-to-artifactory.ps1 -Release`), #206 (the drift gate
carries pytest's exit), #275 (`contracts/ev_fixture.yaml`), and #278 and #279 (board only).

**An occurrence attaches to its open episode, and the case read serves its stage (#283)**

- **`POST /ingest/events`:** a new occurrence while a case is open on its episode is recorded on
  that case, and no run starts (`attached: true`). After the case closes, the next occurrence opens a
  new case whose `predecessor` is the closed case. The same occurrence with the same bytes is
  idempotent. If `CaseEpisode/attach` answers empty, the door returns 503 `runner_unavailable`.
- **`GET /cases/{id}`** serves:
  - the top-level `stage`;
  - `output_artifact.artifact_id` and the record's own `label`;
  - `options_declaration`, as `{definition_id, version}`;
  - the options on a closed case;
  - `episode_id` and `episode_id_source`, which is `event` when the detector carried the id
    (OpenDDIL's `openddil_episode_id`) and `derived` when it did not;
  - `predecessor`.
- **A delegate attaches only to a case it seeded (#289).** Chris, 2026-11-06: "a delegate cannot
  attach to a case it didn't seed". The episode records who seeded its open case: the caller's
  `authz_id` when the caller is a declared delegate, nobody for a person. A delegate attaching to an
  open case it did not seed gets 403 `not_the_seeding_delegate`, and nothing is written. Three
  design calls:
  - A delegate cannot attach to a case a person seeded.
  - An episode opened before this change is compared on the seeder its case record names.
  - If a foreign delegate's run loses the attach race, the run fails rather than attaching.
  The ratchet classifies the new refusal site (`SEEDER`). The same PR fixes four tests that had been red
  on master since #283: their doubles answered `attach` with an empty body.
- **The roll:** the gateway and the runner change code only, with no chart value. In-flight runs
  replay unchanged, because nothing new is journalled. A case opened before the roll has no
  recorded seeder until the runner reads it once from the case record.

**cortex-ui frontend 93d76e8 (`sha256:13e8dd5a…`)**

- It adds to 26a2049: a refused seed panel says so, not only in colour; front matter draws as body
  text; and the FLOW_DECOMPOSITION card.
- **The flow card draws nothing on this cut.** The backend projector row for FLOW_DECOMPOSITION
  (Chris, 2026-11-05) is built and sealed, but it is held off this cut on
  `lane/01-flow-decomposition-is-projected`. No registered menu carries a FLOW_DECOMPOSITION
  capability, so a served flow table is refused as "on no registered menu" with or without the row.
  It waits on a menu row or a ruling.
- The case-panel work that reads #283's fields (the artifact link, the options on a closed case,
  `received` as "intake") comes after 93d76e8, so it is not in this cut.
- **The roll:** the frontend restarts.

**Sandbox: engine-fin reads its declared measures from the EV fixture (`FIN_DATASET_URN` is on)**

- **The 0.4.80 line "Don't set it yet" is withdrawn** (architect, 2026-11-05). It was written before
  the per-asset grant path existed. `engineFinance.env` in `values-sandbox.yaml` now sets
  `FIN_DATASET_URN` and `FIN_DATASET_BANNER` to `contracts/ev_fixture.yaml`'s URN and banner, and
  `tests/finance/test_the_ev_contract_agrees_with_the_reader.py` holds them equal.
- **What it was measured on.** The live leg ran on 0.4.80 (rev 227) with the flag set by hand on
  `deploy/iagent-engine-fin` and reverted afterwards. `tests/sandbox_e2e/test_variance_set_reads_the_ev_fixture.py`
  passed 3 of 3: `fin_tcpi` and `fin_vac_cpi` over two windows, the allowed subject read the asset
  (`data_source.kind: asset`, 12 `asset read` lines), and the denied subject got 403 `access_denied`
  naming the asset.
- **What changes for a sandbox caller:**
  - A declared measure needs a grant on the asset. Without one, the answer is 403 `access_denied`,
    never the seed.
  - **A CDRL sourcing a declared measure reads the asset, as the caller** (architect, 2026-11-05:
    the 409 was a defect, not a consequence; profiles unchanged). All three sample profiles source
    `fin_tcpi` beside the built-in `fin_performance_indices`. Each source runs through
    `_measure_envelope`, the function `/measure/{fn}` serves, so a CDRL holds the figures the canvas
    shows. The caller's grant on the asset is checked before anything is measured or written (403
    `access_denied`, as `/measure` answers). The program's name and id come from the asset. Each
    entry in the envelope's `sources` carries `data_provenance`, plus `data_source` for an asset
    read, and the envelope gains `program_source`.
  - **`GET /artifact/{filename}` checks the fetcher's grant** for a CDRL whose profile sources an
    asset-backed measure, so a fetcher without the grant cannot read the figures out of another
    caller's file.
  - **A package export naming a declared measure is still refused with 409
    `asset_export_unsupported`.** `state_sha256` cannot describe a package with two sources, and what
    a recipient reader without the grant may read is a separate, unruled question.
  - Built-in verbs keep answering from the seed. With the flag on, a subject without the asset grant
    still gets the same program's built-in figures from the seed.
- **The roll:** engine-fin's pod template gains two `env` entries, so engine-fin restarts. Nothing
  else in this entry restarts a pod.
- **The live check runs right after the roll** (Chris, 2026-11-06, replacing the architect's
  11-05 "does not roll until CDRL export works on `fin_tcpi` with the flag on"). The flag is on
  through the values. A granted and a denied caller run three times each, plus one CDRL export
  each, and fin runs it. If either caller fails, the sandbox rolls back to rev 227 under the same
  lock, and #280 is fixed forward.

## 0.4.80 — 2026-11-05

Released from `73d18c23` (tag `invincible-agent-0.4.80`). Entries merged after the 0.4.79 cut
(`758811d7`). Forks 1 and 3 of the delegate ruling (#251), which
were to land here, move to 0.4.81 (architect 11-05).

**Every image the chart runs is pinned by digest (architect 11-04)**

- **One map holds the digests, and the release carries the file.** `global.imageDigests` is keyed
  `<registry>/<repository>`; a row renders the image as `<registry>/<repository>@sha256:...`, and a
  `digest:` at a call site still wins. The prefix test the helper used to run (2026-09-09) is gone: a
  map lookup pins an image or does not. The release workflow now writes
  `values-release-<version>.yaml` (ours from `image-digests.json`, third party from the digests
  `values.yaml` pins, each confirmed in its registry by digest) and attaches it to the chart release.
  It renders the chart with that file, and again with every optional workload on, and fails the
  release before publish if any container or initContainer image is not `@sha256:`.
- **The roll reads that file and resolves nothing.** `scripts/upgrade-sandbox.sh` downloads
  `values-release-<version>.yaml` from `invincible-agent-<version>`, renders it last, seals the
  render, and stops on any tag-only image. A release without the file (0.4.79 and earlier) can't be
  rolled by it. `--set global.imageTag=...` is refused; a roll is of a released version.
- **Base moves to what sandbox ran.** `postgresql.image` is `bitnamilegacy/postgresql` and
  `utilImages.mc` is `ghcr.io/edgy-solutions/mirror/mc`, at today's tags; `dagster.userCode` defaults to
  the control-plane image, because the old default, `dagster-user-code`, has never been built (GHCR
  answers 403 at every tag) and could never have had a digest. The sandbox rows that became identical to
  base are deleted.
- **Sandbox moves two images.** dag-tools goes from `4096a11`'s digests to v0.11.0's (tag `0.11.0` in
  base), and pub-tools is pinned at `ed93f7b1` (`master` build of 1aa2cbe, reviewed 09-23); sandbox ran
  `1555b341` ("not reviewed") until now, so the roll moves it back. **What sandbox loses:** `1555b341` is
  source `e5612fa`, one commit past `1aa2cbe`, and that commit carries two changes: the PUB LOG CP1252
  byte repair and the V_CHARACTERISTICS overflow fold. Because it is more than the CP1252 fix, the
  architect ruled on 11-05 to keep `ed93f7b1` and carry both forward on a reviewed build (board
  01M6P5ZAJ382FBHEQDA23941EA).
- **`values-roll-frontend-digest.yaml` is retired.** It was the 09-23 order's file: pub-tools `ed93f7b1`
  reviewed and `1555b341` not, and the four digests it carried. The frontend digest it fed now lives in
  `global.imageDigests` with its pin history, and the dag-tools and pub-tools pins are above.

**acryl-datahub comes from the lock in the control-plane image (Chris 11-05, board 01M6MZ6HK5PMK9VQ2PM95DC7E2)**

- **The unversioned install after the locked sync is gone** (`.github/docker/Dockerfile.dagster`). The root
  `pyproject.toml` declares `acryl-datahub>=1.7.0`, so `uv sync --locked` already installs the version
  `uv.lock` names. The old line re-resolved it from PyPI at build time, and its transitive pins with it.
- **A seal holds the line:** `tests/test_no_unversioned_install_after_a_locked_sync.py` reads every
  `.github/docker/Dockerfile*`. Its one remainder is the agent image's `packaging setuptools wheel`, which
  isn't changed here because that would change every engine image (board 01M6N07ZJJ37W9NQ7KGRE1VRW9).

**The demoSeed's DataHub owners are the canonical users (G3 note, the two alice objects)**

- **`scripts/seed_datahub_catalog.py` names `alice@example.com` and `bob@example.com`,** the
  `policy/users.yaml` rows. Before this it named `@company.com`, and `datahub_topaz_sync` created a second
  Topaz user from each owner.
- **charlie@company.com and dave@company.com are unchanged.** They have no canonical row to move to.
- **Operator steps, not done by the chart, in this order:**
  1. Re-run `scripts/seed_datahub_catalog.py` against the cluster's DataHub, or edit the owners there.
     A roll doesn't do this unless `demoSeed.enabled` is set, and sandbox doesn't set it. Until then,
     DataHub keeps the `@company.com` owners.
  2. Run `datahub_topaz_sync`. It moves each owner relation to the `@example.com` user and prunes the
     old one.
  3. Delete the Topaz users `alice@company.com` and `bob@company.com` by hand (live write). The sync
     ensures owner users and never prunes one, so a delete before step 1 is undone by the next sync.

**Every Job and CronJob pod names its component.** The `restate-init` and `db-init` pods now carry
`app.kubernetes.io/component`, and the NetworkPolicy join seal reads pod-template labels across
Deployments, StatefulSets, Jobs and CronJobs. This is preconditions 1 and 2 of the NetworkPolicy gate-on
(board item `01M6MCV3QR2YEBC6WQFAMQ52M1`). No NetworkPolicy is enabled. Both Jobs are hooks, so the changed
pod template is recreated, not patched.

**`validate_policy` composes export profiles with the SDK (architect 10-30, fork 7)**

- **The composition is `iagent_mesh.compose_export_profiles`,** with one row per kind in the new
  `policy/export_profile_sources.yaml`. The validator's own copy and its kind-label table are gone. The
  three engine loaders still read their own constants, so the file restates them, and a seal goes red
  when a loader renames one. Moving the engines onto the file is 01M6A9QDN1GQ20347W16EM0D3X.
- **A profile file the old copy skipped is now refused:** an empty or nameless file, two files of one
  name in one directory, and a tombstone for a name nothing before it ships. Every profile in this
  repo passes. A refusal stops the seed job before any write, so check a deployment's own
  export-profile overlays before its next sync.
- **Refusals name the kinds `review-export`, `answer-export` and `fin-cdrl`** ("fin CDRL" before).
- **The validator imports the SDK.** The seed job and the documented policy-repo CI form
  (`policy/README.md`) both run it from the cortex-bff image, which carries it. A CI that runs it
  from a bare Python with `policy/sync/requirements.txt` fails at the import.

## 0.4.79 — 2026-11-04

Entries merged after the 0.4.78 cut (`8a2717e0`). Released at 21:35Z on 11-04 from `758811d7`, the #251
merge. Chart.yaml was already at 0.4.79 (`988a0e14`), and the master-push build releases any version that
isn't published yet. Until 0.4.80's PR this header said "not yet cut", which was wrong from 21:35Z on.
The release carries `image-digests.json` and the chart, and no `values-release-0.4.79.yaml`: that file
arrives in 0.4.80, so `scripts/upgrade-sandbox.sh` as of 0.4.80 can't roll 0.4.79. Sandbox never ran it.

**The fleet moves to iagent-mesh v0.9.13, and the BFF's refusal goes through its `PartialRefusal`
(architect 10-31, fork 2)**

- **Every engine image re-resolves one package, and the broker takes the new tag.** The lock diff is the
  SDK's own lines. Don't split the fleet: the pin is one value by construction.
- **v0.9.13's package calls itself 0.9.12.** A pod reports 0.9.12 from `importlib.metadata`, and that's
  the tag's defect, not a failed roll. Import `PartialRefusal` in the pod to tell them apart.
- **Closed network: `meshSdkSource: index` can't serve this pin.** It installs `iagent-mesh==0.9.13`, which
  isn't on PyPI and can't be built from this tag. The default `url` source isn't affected. A deployment on
  `index` waits for the SDK's patch release.
- **A review-shape row that sets `item_kind` and leaves out `rules` is now invalid.** It's logged and left out
  of `GET /review-shapes`, and `validate_policy` refuses it. Say `rules: []`. Every row in this repo already
  does; check a deployment's own overlay before the roll.
- **`docs/api/cortex-bff.openapi.json` moved.** `ReviewShapeRow`'s `item_kind`, `rules_version` and `rules` are
  now optional and nullable, for card-only rows. No such row is seeded, so what's served
  doesn't change, but cortex's generated types will when it next moves its producer pin.
- **A well-formed refusal is unchanged.** What changes is the malformed case. An engine's refusal that can't
  be completed, or a grantor map that won't load, relays the deny without its `refusal` object and logs an
  error; it was a 500 or an odd envelope. A blank or non-string candidate at a BFF site is omitted and
  logged.

**The case-runner routes bound the person they name.** `POST /internal/origin/write`,
`/internal/cases/{id}/action-record`, `/summary` and `/seeded-by` check the name they are given against what
can vouch for it: the caller's declared delegate list, the case's seeding delegate, or a person who holds a
task on that case. Each admit and refusal logs one line on `iagent.audit.delegate_named`. A missing `program`
(and `owner_domain`, `obtained_via`) on an origin body is now a `write_refused`, not a 500. The runner's
action-record write retries on a 503.

**⚠ A case in flight at the roll has no `case_id` on its `written` step and will be refused** (422): the
`origin_record` definition now sends `case_id`, and `origin/write` requires it. List the in-flight
`origin_record` cases first, and let them finish or re-run them after the roll.

**`/internal/human_tasks/register` is gated on a service identity.** The caller must be `requested_by`
itself, a service listed for `human_tasks.register` on a `door: bff` row of `policy/gateway_delegates.yaml`
(seed rows: `svc:review-starter`, `svc:case-runner`), or a declared delegate naming a principal declared for
it; anyone else is 403 `not_a_delegate` or `principal_not_declared_for_delegate`, logged on
`iagent.audit.delegate_named`. A deployment that registers tasks from another service needs a `door: bff` row
for it before this roll (in its policy repository, or a file mounted at `GATEWAY_DELEGATES_FILE`).

**`cortex-bff` and the code location must roll together.** The route needs the field the new definition sends,
and the definition sends it to the route.

**A gateway delegate row says who ratified it (architect 11-04, on #224)**

- **Every row in `policy/gateway_delegates.yaml` carries `reason` and `ratified_by`,** and
  `ratified_by` names a seat such as `owner`, never a person. `validate_policy` refuses a row
  without either. Nothing reads the file yet, so no answer changes; a deployment's own overlay
  rows need the field before their next sync.
- **A `pipeline:<name>` service gets its own refusal:** a run with no person acts as itself and is
  never a delegate row.
- **`GATEWAY_ROUTES` records the dag-tools commit and gateway image it was copied from,** and a seal
  goes red when the chart pins another gateway image without the list being re-read. It stays a
  copy until dag-tools publishes `gateway_routes.json` (01M6KF821P2C3KRQN86FF0N61N).

## 0.4.78 — 2026-11-04

**0.4.77 stands as cut at `8fc02746` and rolls nowhere. The sandbox goes from 0.4.75 to this chart.** This
section holds everything merged after that commit. 0.4.77's section is unchanged, and its rows, images and
notes all reach the sandbox with this chart, as 0.4.76's do.

**⚠ This chart carries the identity vault (#229), and by the architect's ruling of 2026-11-03 it does not
roll until cortex's paused-run card ships or the Keycloak exchange is configured.** Neither is true at this
cut. No values file sets `IDENTITY_EXCHANGE_*`, and the card (spec: `run-reauth-card.md` in cortex-ui)
is not in the cortex pin below. Without one of them, a run whose token nears expiry pauses with nothing to
show the person, and it holds one of the two run slots until its budget ends.

**So this chart can't meet that ruling as cut, on either branch.** The card takes a later chart: this one pins
cortex by digest to an image without it, and `paused_call`, `instruction` and `GET /me/paused-runs`, which the
card reads, aren't in this tree. The exchange needs a Keycloak client with token exchange switched on, and
`realm-reconcile-job` sets no per-client attributes, so it takes a chart change too unless that client is made
by hand. Rolling this chart anyway takes a new ruling.

**⚠ Once that is settled, in this order:**

1. **Make the release tree.** `scripts/upgrade-sandbox.sh` now refuses (exit 4) unless HEAD is the tag named
   by `Chart.yaml` and the tree is clean. The recipe is in `docs/runbooks/rolling-a-service.md`.
2. **One `topaz_sync`, from this tag's policy.** It is the sync 0.4.77 names: `training-admins`,
   `alignment-reviewers` and the `safety_finding_review:SUSTAINMENT` audience. `recipient_reader_sync` is not
   owed. Nothing merged since adds a group; the `task_grants.yaml` changes are `granted_by` only.
3. **`grant_sync`, only after the catalog holds the `s3` object.** 0.4.77's note applies unchanged: until
   then it exits 3 and applies nothing, and no hook runs it, so it cannot stop a roll.
4. **Roll.** `cortex-bff` and the code location move together, which one helm upgrade does.

**The `training-workbench` bucket and its grant are already on the sandbox**, made and applied by hand on
2026-11-04. The hook finds the bucket there. Nothing is owed for it.

**Images: cortex-ui stays at `26a2049`** (`sha256:3077dfa6…`), as 0.4.77 pinned it.

**Images: the central gateway is pinned to `sha-4096a11`** (`sha256:ac93ba19…`). It ran `latest` with
`pullPolicy: Always`, so the image it restarted on was whatever that tag named. This delivers dag-tools #6
(the gateway verifies a token before deciding who a request reads as) and #8 (a service token on the two
internal doors).

- **Both stay in `observe`, so no call is refused for this.** `GATEWAY_IDENTITY_POSTURE: "observe"` is now
  set in `values-sandbox.yaml`, because any value the gateway doesn't recognise means `enforce`.
  `INTERNAL_DOOR_POSTURE` stays unset, which means `observe` on both doors.
- **`iagent-domain-broker` (`python:3.12-slim`) and `iagent-pub-tools-broker` (`pub-tools:latest`) don't
  move.** They are not dag-tools images.
- **To roll back, pin the digest it runs today** (`sha256:eee15c15…`). Deleting the line falls through to
  `latest`, which is now this image.

**Images: the dag-tools user deployment moves to `sha-4096a11`** (`sha256:44c54e5a…`, from `sha-6609fe6`).
Its two pods roll with the chart: the code location and the broker. This is what delivers `ev_fixture`,
dag-tools #6 and #8 (both from their PR bodies default to `observe`) and the commits since the old pin.

- **The image re-resolves, so 59 of its 156 packages changed,** including polars 1.44 -> 2.1 and protobuf
  6 -> 7. `values-sandbox.yaml` has the list and what was measured off-cluster.
- **After the roll, read the pod:** `sqlalchemy.__version__` should be 2.0.57 with the psycopg2 dialect, and a
  sensor tick shouldn't raise. No sensor has run on these versions, and neither has a write to the object store.
- **`ev_fixture` is materialized by hand, afterwards.** Nothing reads it until `FIN_DATASET_URN` is set, and
  that stays unset.
- **To roll back, restore the old digest.** Deleting the line falls through to `latest`.

**Engine changes (engine-fin can read a declared measure's rows from an asset, off by default)**

- **`FIN_DATASET_URN` unset changes no answer.** There is no read, the client isn't imported, and the
  envelope is today's. Set, a declared measure computes over rows read as the caller, and a failed
  read never falls back to the seed. Don't set it yet: `docs/plans/fin-inputs-resolver.md` lists what
  has to be true first, and nothing here has run on a cluster.
- **The engine-fin image grows by about 242 MB with the flag on or off** (`polars` and
  `edgy-dag-tools`, +30 packages). They're imported only when the flag is set.
- **A chat-dispatched denial now reaches request-access.** `_refusal_from_engine_4xx` carries `status`,
  `denied_assets`, `subject` and `message` when, and only when, the engine says `access_denied`.
- **`docs/runbooks/adding-an-engine.md` changed, so its row in `setup/ontologies/docs_corpus.ttl` moved
  with it.** The next prime re-reads that one page.

**Policy changes (the grantor a shipped row names)**

- **Every row this rail added says `granted_by: seed`**, as a shipped row must (ruled 2026-10-31).
  18 rows had reached master naming a person: 12 in `repository_paths.yaml` and 5 in `task_grants.yaml`
  from #149, and `safety_finding_review:SUSTAINMENT` from #141. 0.4.76 carries them. The field is a
  record; no answer changes.

**Policy changes (who may configure: `can_configure:<subject>`, architect ruling 2026-11-02)**

- **New file `policy/configure_subjects.yaml`**, the registry of configure subjects (ruled
  2026-11-02): `validate_policy` refuses a `can_configure:<S>` key whose S is not in it, so a misspelt
  key fails the seed before any write. It ships in the cortex-bff image and is not a data file: a
  deployment's policy repository does not carry it. An overlay's `can_configure:` row names a subject
  registered here.

**Policy changes (which service may name a person on a central-gateway route)**

- **`policy/gateway_delegates.yaml` and `policy/grantors/gateway_delegates.yaml` are new.** No reader
  yet: the gateway's `is_delegate` seam still answers no, so this release changes no answer.
  `validate_policy` checks the rail when present. A row's `service` must be a seeded `svc:` identity
  and each route a known one. First row: `svc:data-analyst` on `assets.authorize`.

**An authorizer outage (architect ruling, the transport half of 2026-11-02's malformed-answer class)**

- **A Topaz that cannot be reached, or answers a non-2xx, is a 503 at the sites 0.4.76 lists under
  "A malformed PDP answer"**: 0.4.76 says it is still a deny, and it no longer is. **This changes what
  callers see during a Topaz blip:** a 503 where it was a 403, and neo4j and weaviate fail the run
  terminally with a 503 where they gave a partial answer. A deny was terminal too, so terminality does
  not change. Still a no: a 404 from a directory check, an unset directory URL, an empty identity, and
  a defect in the asking code. A 404 from a decision (`/api/v2/authz/is`) is a 503. The sandbox's Topaz
  answers an ungranted or unknown subject 200 `check: false`, read live, so an ordinary "no" does not
  become a 503. weaviate's retrieval failures stay the tool's own error. No values change.

**The identity vault is one reference per run, redeemed per call (architect ruling 2026-11-03)**

- **Redemption is per call, not per fan-out slot.** The supervisor sends a `call_id` with each
  outbound call; two calls with two ids both get the person's token, one id twice is a 409 and an
  ERROR audit line. Every leg that speaks for the person redeems: `/plan`, `/resolve`,
  `/classify_predicate`, the analyze call, the enumerator, `/fill_slots`, the dispatch, `/support`
  and `/render_ui`. A vault refusal fails the step and is never absorbed into a fallback answer.
- **The 600 s bound is gone.** The reference lives as long as the run's budget:
  `IDENTITY_VAULT_TTL_SECONDS` on `cortex-bff` renders from `dagster.runMonitoring.maxRuntimeSeconds`
  (one source). Near the token's expiry the gateway asks Keycloak for a fresh token through
  `identity_exchange`; if that fails the step pauses as `awaiting_reauth`.
- **New SSE events** `run_awaiting_reauth` and `run_reauth_resumed`, on the run stream; the status
  union is unchanged, so an older cortex ignores them.
- **New door** `POST /orchestrate/{run_id}/reauth`: the person presents their own fresh token. An
  absent run and another person's run answer the same 404.
- **`cortex-bff` and the code location roll together.** An old supervisor's redeem sends no `call_id`
  and gets 422.
- **The Keycloak exchange is unset by default.** `IDENTITY_EXCHANGE_TOKEN_URL`,
  `IDENTITY_EXCHANGE_CLIENT_ID` and `IDENTITY_EXCHANGE_CLIENT_SECRET` are set by no values file, so
  near-expiry goes straight to `awaiting_reauth` until a deployment sets them.
- **A subtask dispatched for a person always carries that person's token, on every verb (#213).** Before,
  five verbs forwarded it. An engine that checked the service's grants now checks the person's, so **an engine
  answer can change** for a person who lacks a grant the service holds. Cost and ontology did not answer the
  packet that asked about this. A run with no person keeps today's service token until the pipeline principal
  is built.

**The upgrade script rolls from the release tag (architect ruling 2026-11-03).** See step 1 above.
`--dry-run` still renders from any tree and says when that tree could not roll, so the values diff can be
taken anywhere. `docs/runbooks/rolling-a-service.md` changed, so its row in
`setup/ontologies/docs_corpus.ttl` moved with it, and the next prime re-reads that page.

**No deploy effect:** #236, #239 and #241 (seals, with six strict xfails that the identity fix removes), and
#234 (`board/`).

## 0.4.77 — 2026-11-04

Entries merged after the 0.4.76 cut (`ce589473`), up to `ee07dfe8`. **Roll this chart, not 0.4.76.**

**What was wrong with 0.4.76**

- **Its post-upgrade prime would refuse where `primeSubstrate.enabled` is true, as it is on the sandbox.**
  #212 edited `docs/runbooks/rolling-a-service.md` and left `setup/ontologies/docs_corpus.ttl` stale, so
  `upload_doc_pages` raises `REFUSED: docs_corpus.ttl has drifted`. The job has `backoffLimit: 0`, and
  the later hooks would not be created. Measured with the prime's own predicate against the tag, which
  named that one page; 0.4.76 was never rolled. #230 regenerated the corpus. The tag stays where it is.
- **Its note said there was no prime step.** The prime hook runs on every upgrade where it is enabled.
- **17 shipped rows carry a person as grantor** (`policy/repository_paths.yaml`, `policy/task_grants.yaml`),
  and this chart still carries them, with saf's one row, until gov's #221 lands. The seal
  `test_a_shipped_grantor_is_the_seed` is red on both params.

**The sandbox reaches this chart from 0.4.75, so the 0.4.76 section's rows and images come with it.**

**Sync: one `topaz_sync` before the roll**, covering `training-admins`, `alignment-reviewers` and the
`safety_finding_review:SUSTAINMENT` audience. `recipient_reader_sync` is not owed.

**The `mesh_demo_customers` grant moves to the `s3` form** (Chris, 2026-11-03), the form of the live route
key. **The `s3` object is not in the sandbox directory**: a lookup answers 404, with `p_cage` as the
positive control at 200, and the `dagster` object still answers 200. So `grant_sync` run on this file
would refuse the whole file (exit 3, nothing applied) until the catalog sync has added it. No hook runs
`grant_sync` on the sandbox, so this cannot stop a roll. Whether the catalog holds the `s3` form is not
measured: the search answered 401, and no token was fetched to get past it. Until it is applied, alice's
`dagster`-form relation stays in the directory and the demo read stays as it is.

**A bucket for the training workbench.** `minioBucketInit.buckets` gains `training-workbench`. The grant is
**not in this chart**: the workbench's MinIO user is hand-provisioned and interim (ADR-0060 pending), so a
hook could not attach to it on a fresh install. `setup/minio/wb-deck-templates.policy.json` holds the
policy (read, write and delete on `templates/*`, list on that prefix only), and it is applied by hand
after the bucket exists. Work needs the same bucket, policy and store value.

**Images.** A chart bump restarts every pod. **cortex-ui** is pinned to `26a2049` (`sha256:3077dfa6…`): on
top of `e06e08a`, a payload that claims the document shape and cannot be read says why; k of n holds the
first total and names refused panels; a card the answer declared no longer reads NOT declared.

**Policy changes (a course is reviewed as a document: `review_shape: document`)**

- **The `course` content kind now declares `review_shape: document`** (it declared `course`, a shape
  no card keys on). A course's promotion task payload carries `review_shape` and `sections[]`
  (`{section_id, title, page, page_end?}`), read from the `extraction.json` beside the manifest, ids
  derived by the training contract (`{ingest_id}_s{i}`, nested `{parent}_s{i}`). A promote's
  `review_coverage` with `item_kind: section` is verified against exactly that stored list. One bad
  row, or no readable outline, leaves `sections` absent (never partial, never empty): the card shows
  its reason line and a coverage answers 503 `review_coverage_unverifiable`. A `notice` task's payload
  is unchanged. The `course` row in `policy/review_shapes/` stays.
- **Dormant until doc-tools #172 is deployed**: no course extraction carries the outline before it,
  so until then every course task files without `sections`.

## 0.4.76 — 2026-11-03

Entries merged after the 0.4.75 cut (`aac9900b`), up to `121272dc`.

**A malformed PDP answer (architect ruling 2026-11-02, the same class as 2026-10-31's non-boolean `check`)**

- **A malformed answer is a 503 at every site** (ruling 2026-11-02), including the ones where every
  other failure is a deny: docs, neo4j, weaviate, ontology, datahub, the SPO executor, the review
  starter and the BFF's `check_can_act` / `check_can_invoke`. At a Restate engine it is a terminal
  failure carrying 503, and neo4j and weaviate discard the model's answer. A transport outage at
  those sites is still a deny. No values change.
- **`POST /internal/origin/write` answers 503 when program membership cannot be checked** (Topaz down or a
  malformed answer); it answered 500.
- **The autonomous run's `can_invoke` gate now fails terminally on a deny, as its comment said.** It
  raised inside `ctx.run` and translated outside it, so Restate retried a deny as transient.

**Policy changes (ADR-0062 section 5: the repository-paths rail)**

- **Five new `task_grants.yaml` audiences**: `repo_review:POLICY`, `repo_review:ADR`,
  `repo_review:FIXTURES`, `repo_review:SESSIONS` and `repo_release:invincible-agent`, each
  `grant_to` alice and bob; `repo_review:POLICY` and `repo_release:invincible-agent` also carol
  (ruled 2026-10-29: a two-approver change or release tag keeps two eligible approvers after the
  proposer).
- **`access_grant:DATA_ENGINEERING` gains bob** (ruled 2026-10-29), so the rail's
  `policy/asset_grants.yaml` row (`access_grant:<DOMAIN>`, per changed row, at 2; fallback
  `repo_review:POLICY`) can be satisfied. bob can now approve DATA_ENGINEERING access requests; the
  sandbox grantor overlay names alice or bob.
- **No new group or user, so no `topaz_sync` precondition**: alice, bob and carol already exist in
  `users.yaml`. The audience changes ride the next planned fleet release.
- **`policy/repository_paths.yaml` and `policy/grantors/repository_paths.yaml` are new**, consumed
  by engine-r only (it reads its baked copy; there is no sync). `validate_policy` checks the rail
  when present.

**Policy changes (who may configure: `can_configure:<subject>`, architect ruling 2026-11-02)**

- **New group `training-admins`** (capability-only, no persona.domain cell); sandbox member alice.
- **Row `can_configure:deck_template`**, `granted_by: seed`, `grant_to_groups: [training-admins]`.
  Deny-by-default: the surface that changes a configuration asks `can_invoke` on
  `can_configure:<S>`, so a subject with no row is configurable by nobody. **Inert in this chart**:
  the check belongs to the workbench, which does not ask yet.
- **`alignment-reviewers`' sandbox member moves from bob to alice** (#204, architect ruling
  2026-11-02). 0.4.75's policy still names bob.

**⚠ Before installing, in this order:**

1. **`topaz_sync`, by a human, in the form that reads this release's policy** (the command is in
   0.4.75's entry). It adds `training-admins` with alice, and moves `alignment-reviewers` to alice.
   Without the group, the hook's capability leg exits 5 and the release fails. Run on an older image
   with `--policy-dir policy/`, `topaz_sync` deletes the group, because that image's policy does not
   name it.
2. **This chart's roll.** Its hook's `capability_grant_sync` writes the row. Until it runs, `can_invoke`
   is false for everyone, alice included.
3. **The workbench roll that carries the check.** Before steps 1 and 2, that check refuses everyone.

**Policy changes that ride this chart, with no entry of their own above**

- **`safety_finding_review:SUSTAINMENT`** (#141, ADR-0063 section 2): a new `task_grants.yaml` audience
  granted to the existing `safety-engineers` group, plus its workflow and task-kind rows. No new group
  or membership. The row's own comment gives the order: merge, `topaz_sync`, roll.
- **The `course` overlay row** names `training.baml::ExtractSectionConcepts` and `concepts.normalise`
  (#209).

**The sync above is the only one owed.** One `topaz_sync` covers `training-admins`,
`alignment-reviewers` and the new audience. `recipient_reader_sync` is not owed, because its file has
not changed since 0.4.75. No ontology file changed either, so there is no prime step and no edge to read.

**Images.** A chart bump restarts every pod.

- **cortex-ui** is pinned to `e06e08a` (`sha256:2ed53946…`): #62 on top of `8afc0e7`, the document
  review card, chosen from the served review-shape list. **Dormant here:** no kind declares
  `review_shape: document` and no task serves `sections[]` in this chart, so no card changes.
- **cortex-bff** and every engine the malformed-answer entry names carry that change.
- **restate-analyst** (#208): the Socratic elicitation's confirm and structural-error rules (ADR-0061).
  The module still ships with no route, verb or canvas.

**The central gateway's verified identity is configured here, and not yet in force.** Sandbox values
now set `GATEWAY_JWKS_URL` and `GATEWAY_JWT_ISSUER` on `centralGateway`. **Neither does anything until
a dag-tools image carrying PR #6 is deployed.** That PR is open for Chris to merge, and this chart does
not change the gateway's image. When it lands, the posture defaults to `observe`: requests are still
served and a would-be refusal is logged. Do not set `enforce` before that log reads clean and the
delegate rail exists.

**Merges with no deploy effect:** #203 and #195 (tests), #212 (tests and a runbook section), #211 and
#216 (board), #123 (ADR-0062), #214 (docs). **Not in this release:** #206, whose drift gate is still
red, and #213, which changes who engines are asked as and waits on the owners' replies.

## 0.4.75 — 2026-11-02

Cut from master `caf560d9`. It carries every master merge since 0.4.74 (`ab339ceb`): #198, #194,
#190, #191, #196, #193, #201, #199, #200, #202, #192, #187 and #205. Not in it: #203 (saf, open),
#204 (gov, open), #206 (the drift workflow's exit code, open, CI only), #195, #149, #141 and #123.

**Images.** A chart bump restarts every pod.

- **cortex-ui** is pinned to `8afc0e7` (`sha256:8c60760d…`). That is #61, where `review_coverage` is
  sent in the **item** form, plus `6c2f0cc` (New Canvas seeds once). Nothing changed in the Dockerfile
  or `package.json`, `build.yml` changed only at its `PRODUCER_REF` contract pin, and no new
  `import.meta.env` read was added.
- **The legacy `review_coverage` parts form is still accepted.** Fork 3, which deletes it, lands only
  after this pin has rolled, because the cortex in 0.4.74 still sends parts behind `promotionRuns`.
  #173's "for 0.4.73 only" is extended by one more release.
- **cortex-bff** (#187, with #192): the MCP door. A service token on an MCP-tagged route gets 403
  `service_token_refused`. A declared delegate passes only where the body has `on_behalf_of`.
  `/interview/stream` and `/seed/portfolio_canvas` are not behind the door yet; that is with the
  architect.
- **engine-fin** (#193, #202):
  - One shared class for every declared measure, `fin:DeclaredMeasureSeries`, with the measure id as
    a property. A row can no longer name a class: `outputs.output_uri` is refused at load.
  - VAC ships as the second sample measure.
  - `policy.cells` is enforced on `/measure/{fn}`, `/package_export`, `/cdrl_export` and
    `/artifact/{filename}`: 403 `measure_not_in_cell`, 503 on a directory outage.
    **A program member with no grant in a row's cells loses that measure** and any CDRL sourcing it,
    and keeps the built-ins. On sandbox the sample rows' cell is `PROGRAM_FINANCE`, granted by
    `finance-analysts`.
- **restate-analyst** (#201): `socratic_elicitation.py` ships inert, with no route, verb or canvas.
  ADR-0061 stands at Proposed.

**⚠ Before installing:** three hand syncs, by a human, **in the form that reads this release's
policy.**

1. **`topaz_sync`** for `mcp-callers` (if the 0.4.74 sync has not landed it) and for
   `alignment-reviewers` (#196). Without them, the hook's capability leg exits 5 and the release fails.
2. **`recipient_reader_sync`**, run the same way.

**Run in a live pod with `--policy-dir policy/`, these read the OLD image's `/app/policy`.** There,
"(no changes)" and "SYNC OK" say nothing about a group only this release names. **`topaz_sync` also
prunes groups, so that form deletes a group only a newer release names.** Stream the release's policy
into the pod instead, and read the group back from the directory before rolling:

```
git archive <release sha> policy | kubectl exec -i deploy/iagent-cortex-bff -- sh -c \
  'rm -rf /tmp/p && mkdir /tmp/p && tar -xf - -C /tmp/p && cd /tmp/p \
   && python policy/sync/topaz_sync.py --topaz-url "$TOPAZ_DIRECTORY_URL" --policy-dir policy/ \
   && RECIPIENT_READERS_FILE=policy/recipient_readers.yaml python policy/sync/recipient_reader_sync.py; \
   echo rc=$?; rm -rf /tmp/p'
```

**⚠ The ontology changed (#202): prime, then restart engine-fin, then read the edges.** Registration
needs the class ingested. Without it the declared verbs get a 422 that is never retried, and the pod
still reads healthy.

- **Where `primeSubstrate.enabled` is true (sandbox):** the chart does this order itself. The prime is
  a post-upgrade hook that reads the TTL baked into this release's image, and the re-register hook then
  restarts `iagent-engine-fin`. A prime run by hand before the roll cannot help, because the old image
  does not hold the new class. This order is from reading the chart. It has not run on a cluster.
- **Where it is false (the bare default):** prime from this release's TTLs yourself, then restart
  engine-fin.
- **Then read the edges, not the pod status.** On a cluster that has served a declared measure, run
  this once, because re-registering does not retire an edge whose output class changed:

```
MATCH ()-[r]->(o:OntologyClass)
WHERE o.uri ENDS WITH '#ToCompletePerformanceIndexSeries'
   OR o.uri ENDS WITH '#VarianceAtCompletionSeries'
DELETE r
```

**Values.** `cortexUi.image.digest` changes (`values.yaml` and `values-sandbox.yaml`). New block
`policyOverlay` (#200) is off by default and in sandbox; fin measured renders byte-identical with it
off. When on, every pod start clones the policy repository at a pinned `ref`, so a restarted pod stays
down while the git host is down.

**No deploy effect:** #191 and #194 (tests), #198 and #199 (`board/`), and #205 (the `course` row in the
`openddil-lab` overlay, which `values-sandbox.yaml` does not name, and its doc-tools pin).

**A Topaz answer is a JSON boolean or an outage (every Topaz reader)**

- Ruled 2026-10-31: a non-boolean `check` is a malformed PDP answer, the outage class: 503, never
  a 403. Sixteen readers of `/api/v3/directory/check` and `/api/v2/authz/is` read the field with
  `bool(...)`, which admitted `"false"`, `"no"` and `"0"` as a yes. They now read it through
  `agent_fleet/utils/pdp_answer.py` (`topaz_sync` inline). An absent field is still a no.
- **Where an outage is a 503** (finance's program door, the BFF's task checks, the three rail
  checks): a malformed answer is a 503. **Where every failure is a deny** (docs, neo4j, weaviate,
  ontology, datahub, the SPO executor, the review starter): it is a deny. No values change.

**Policy changes (who may review: `can_review:<subject>`, 2026-10-31 directive)**

- **New group `alignment-reviewers`** (capability-only, no persona.domain cell); sandbox member bob,
  the stand-in TRAINING reviewer. **`topaz_sync` precondition**: sync the new group before the roll
  that carries the row (else the capability leg names an unknown group).
- **Row `can_review:alignment`**, `grant_to_groups: [alignment-reviewers]`. Deny-by-default: the
  surface that writes a review asks `can_invoke` on `can_review:<S>`, so a subject with no row is
  reviewable by nobody. **Inert in this chart**: the check belongs to the workbench, which today
  gates `POST /alignment/proposals/review` only by login and `WB_STORE_WRITES`.
- **New file `policy/review_subjects.yaml`**, the registry of review subjects (ruled 2026-11-02):
  `validate_policy` refuses a `can_review:<S>` key whose S is not in it, so a misspelt key fails the
  seed before any write. It ships in the cortex-bff image and is not a data file: a deployment's
  policy repository does not carry it. An overlay's `can_review:` row names a subject registered here.

## 0.4.74 — 2026-10-31

Cut from master `0e6e6862`. It carries every master merge since 0.4.73 (`41230a7e`): #147, #176,
#177, #178, #180, #182, #175, #179, #183, #184, #181, #185, #186, #188 and #189. Not in it: #149
(gov, open), #187 (seal 1, waiting on saf), and #195 (the identity-census hop 23, opened after the
train).

**Images.** A chart bump restarts every pod.

- **cortex-ui** is pinned to `c27e6d3` (`sha256:fa7e51ff…`). That is #59, where an export
  profile's format is read verbatim, plus everything since `fe4d787`. Nothing changed in
  `build.yml`, the Dockerfile or `package.json`, and no new `import.meta.env` read was added.
  This cortex still sends `review_coverage` in the **parts** form. Its item form is cortex-ui #61,
  which is open.
- **cortex-bff** (`src/iagent`):
  - #182: an `evidence_ref` follows the SDK's rule. A ref with page fractions passes; any other
    is a 422 `evidence_ref_invalid` naming the failed check. ingest-v1 goes to 1.6.0. On sandbox
    the stored population has no `evidence_ref` at all (fork 1, measured 10-31), so the rule
    refuses no stored row.
  - #181: the recipient readers for finance and cost come from the rail, through Topaz
    `can_read_recipient`, not from code. A Topaz outage at a door answers 503
    `recipient_readers_unavailable`.
  - #179: the `can_call:<tag>` door. It does nothing until the chart sets
    `CAN_CALL_DOOR_CLIENTS`, which no values file does yet.
  - #184: a seed the persona cannot see is a policy refusal. It names the persona and the
    missing domain.
  - #186: an engine's 409 or 422 is relayed with its status and keys intact. An empty answer is
    a named 502.
  - #188: the BFF and the runner refuse a pixel box the same way.
- **restate-analyst** (#188): `normalize_evidence_ref` applies the SDK's `EvidenceRef`.
- **engine-fin** (#181, #185):
  - its `/artifact` door asks the rail;
  - a measure row declares its render shape, and the engine serves it.
- **engine-cost** (#181): its `/artifact` door asks the rail.
- **presentation-agent** (#185): it selects the archetype from the declared render, before the
  output class.
- **The legacy `review_coverage` parts form is still accepted.** Fork 3, which deletes it, is held
  until cortex-ui #61 is on master. #173's "for 0.4.73 only" is extended by one release.

**⚠ Before installing:** two hand syncs, both by a human, before the roll.

1. **`topaz_sync` for the new group `mcp-callers`** (#179, below). Without it, the hook's
   capability leg exits 5 and the release fails.
2. **`recipient_reader_sync`, run once by hand from the 0.4.74 cortex-bff image** (#181). The
   hook runs it at weight 3, which is after the engines roll. Until then, every finance and cost
   download and export is refused (fail-closed). Sandbox is in image mode, so the rows come from
   the 0.4.74 image's `policy/recipient_readers.yaml`.

**Values.** No values change since 0.4.73 apart from the cortex-ui digest
(`values.yaml` and `values-sandbox.yaml`).

**No deploy effect:** #147 (the finance overlay contract doc and its key seal), #176 (a docx CDRL
sample under `policy/`), #177 (the `iagent-mesh-mcp` chart, which is a separate chart and is not
rolled with this one), #178 (the SDK-adoption seal), #180 (ingest-v1 1.5.0 docs), #175 (the MCP
seals), #183 (`granted_by: seed`, an audit field; see below) and #189 (`board/`).

**Policy changes (the MCP surface's call policy: `can_call:<tag>`)**

- **New group `mcp-callers`** (capability-only, no persona.domain cell); sandbox members alice and
  bob only (ruled 2026-10-31). **`topaz_sync` precondition**: a new group must be synced before the
  roll that carries the rows (else the capability leg names an unknown group).
- **The walker seal exempts capability-only groups** (ruled 2026-10-31): a walker mirrors alice's
  persona groups, not her capability fixtures (`alert-processors`, `mcp-callers`). The exempt set is
  derived from the rail (an empty group that a capability row grants to), never listed. This
  repairs the seal, red on master since the 10-28 `can_drop` grant.
- **Rows `can_call:ingest-export`, `can_call:ingest-v1`, `can_call:mcp`**, each `grant_to_groups:
  [mcp-callers]`. Inert until the chart sets `CAN_CALL_DOOR_CLIENTS` (lane/01's).
- **The door (BFF):** a token whose `azp` is in `CAN_CALL_DOOR_CLIENTS` reaches only the MCP
  surface, and on it needs `can_call:<t>` for every tag of the route; everything else is 403
  `not_entitled_to_call`, app-wide. Other callers are untouched; unset env, no-op.

**Policy changes (a shipped row's grantor is `seed`, ruled 2026-10-31)**

- **71 shipped rows** across seven rail files now say `granted_by: seed` instead of a person:
  `asset_grants` 6, `capability_grants` 20, `domain_consumption` 11, `ontology_compartments` 1,
  `program_members` 3, `recipient_readers` 1, `task_grants` 29. No other field changed.
- **No live effect.** `granted_by` is an audit field; no sync writes it to Topaz, so no
  `topaz_sync` is owed for this.
- **A deployment's own rows still name their approver**: its policy repository, an overlay, and
  the reader grant an approval writes at runtime. So the rule is a repo seal
  (`tests/security/test_a_shipped_grantor_is_the_seed.py`), not a `validate_policy` row, which
  runs on the deployed policy. The rail files are derived from `policy/grantors/*.yaml`.

## 0.4.73 — 2026-10-30

Cut from master `e2c03799`. It carries every master merge since 0.4.72 (`77fb1d73`): #148, #151,
#159, #144, #166, #161, #164, #167, #168, #162, #163, #171, #172, #169, #170 and #173. #149 (gov)
and #147 (fin) are not in it; they go to 0.4.74 once their lanes act. The three policy blocks
below were written into the 0.4.72 section by the PRs that landed after that cut; they are moved
here, where they ship.

**Images.** A chart bump restarts every pod.

- **Every Python image pins iagent-mesh v0.9.12** (#172). The domain broker's
  `meshSdkVersion` moves `v0.9.10` → `v0.9.12` with it; that is the one values change in this
  release.
- **cortex-bff** (`src/iagent`):
  - #163: the export door checks `can_export:<profile>`, on single and batch exports alike. It is
    deny-by-default, so a profile with no row cannot be exported by anyone.
  - #148: the BFF reads the answer-export profiles that engine-cost serves, not its own copy.
  - #172: `GET /review-shapes` serves one registry (`policy/review_shapes`). The review shapes
    notice, document, course and finding are rows there, not code.
  - #173: a promotion's `review_coverage` is accepted in both the legacy and the registry form
    for this one release. A legacy body is converted on read, and ingest-v1 goes to 1.5.0. The
    `document_promotion` literals become `promotion.KIND`.
  - #169: thirteen BFF operations carry the `mcp` tag, the wrapping surface for the MCP server.
    `docs/api/mcp.openapi.json` is generated and sealed, and ingest-v1 went to 1.4.1. `/orchestrate`
    leaves one `orchestrate_access` audit line per call.
  - #170: `POST /finance/measure/{fn}` is a thin relay to finance-agent that forwards the real
    caller, declared `delegates` in the endpoint-gating manifest.
  - #167: the minted acceptance case key is stamped where the engine response is read.
  - #144: the BFF side of the CDRL format change.
- **Dagster code location**: #167 also changes `dynamic_supervisor.py`. #168 records
  `human_task_projection.on_behalf_of` apart from `requested_by`. The column is added by the
  module's own `ADD COLUMN IF NOT EXISTS ... DEFAULT ''`, so no migration Job is needed.
- **finance-agent**: #144. A CDRL profile names its format: docx tables, csv and json under the
  xlsx contract. `cdrl_a001_ev_summary_json` ships in the sample overlay.
- **cost-agent**: #148. It serves the answer-export profiles, including `plan-answers`.
- **safety-agent**: #166. The draft card reads its task kind and reason verbs from the served
  declarations.
- **Policy baked into the images:**
  - #151, #159 and #171 are described in the policy blocks below.
  - #161: `mesh:s1000dFaultWalk` grants operator.regioneast, a user that is already in
    `policy/users.yaml` (since 2026-10-20).
  - #172 adds `policy/review_shapes/` and the openddil-lab content kinds' `review_shape`.

**⚠ Before installing:** no human `topaz_sync` is expected.
- `policy/groups.yaml`, `users.yaml`, `task_grants.yaml` and `program_members.yaml` are unchanged
  since 0.4.72 (`git diff --quiet 77fb1d73 e2c03799` on the four files).
- Every group a new `can_export:` row names already exists in `policy/groups.yaml`:
  alert-processors (synced at rev 222), portfolio-leads and finance-analysts.
- The capability leg of the task-grant-sync hook writes the new rows at the roll.

At work, an overlay that sets `EXPORT_PROFILE_OVERLAY_DIRS` or carries fin CDRL profiles needs a
`can_export:` row for each profile it adds, or `validate_policy` refuses it.

**No deploy effect:** #162 (an ADR). #164 changes the walk census (`scripts/` and
`src/iagent_pure/walk_census.py`); it is tooling, and no service reads it.

**Policy changes (2026-10-29/30 rulings: who may export a profile)**

- **The `can_export:<profile>` convention** (header comment in `policy/capability_grants.yaml`):
  who may export export profile `<profile>`, deny-by-default (no row, nobody). `validate_policy`
  gains three refusals: a `can_export:` key naming an unknown profile; a profile name in two of the
  review-export, answer-export and fin CDRL sets; ANY known profile with no row. That refusal's
  advice is derived from the rows deciding other profiles of the same kind; no group is named in
  code (architect's standing rule, 2026-10-30). The ruled grantees are rows: review-export
  `[alert-processors]`, fin CDRL `[finance-analysts]` (ruled 2026-10-29), and `plan-answers`
  `[portfolio-leads]` (ruled 2026-10-29/30; alice, erin and chris hold it already, so no
  `topaz_sync` precondition). That row shipped in #171.
  One row gates a single export and a batch alike. Each kind is read where its own loader reads it:
  `INGEST_EXPORT_PROFILE_DIR` or `policy/exports`; `EXPORT_PROFILE_POLICY_DIR` or
  `policy/exports/answers`, plus `EXPORT_PROFILE_OVERLAY_DIRS`; fin's CDRL seed and overlays.
  Answer-export profiles (fin's #148) need a row too (ruled 2026-10-30).
- **Five rows ship**, one per profile the seed knows:
  - `can_export:default-csv` and `can_export:default-json` (Lane 1's `policy/exports`),
    `grant_to_groups: [alert-processors]`;
  - `can_export:plan-answers` (#171), `[portfolio-leads]`;
  - `can_export:cdrl_a001_ev_summary` and, from #171, `can_export:cdrl_a001_ev_summary_json`,
    `[finance-analysts]`.

  Every group already exists, so there is no `topaz_sync` precondition. The capability leg writes
  the rows at the roll. They gate from this release on: #163's export door checks
  `can_export:<P>`, on single and batch exports alike.

**Policy changes (2026-10-29 ruling: a `plan` owner on the recipient_readers rail)**

- **`recipient_readers` gains the owner `plan`** (`policy/recipient_readers.yaml`). It is the owner fin's #148 asks for plan recipients
  (`can_read_recipient("plan", scope, caller)`). One row ships (ruled 2026-10-30): alice reads
  `plan:notional-plan-office`, the recipient #148's `plan-answers` profile names. Any other plan
  scope is refused. No sync precondition: the `recipient_scope` type exists and alice is a seeded
  user; the recipient-readers leg writes the object and its one relation at the next roll.
- **The owners are configuration, not code** (architect's standing rule, 2026-10-30). The rail's
  owners are the keys the file declares; `recipient_reader_sync.OWNERS`, a closed set that made a new
  owner a code edit, is gone. A deployment's overlay may declare its own owner. An owner key must be
  a name (`OWNER_NAME_RE`, no `:`, which would make `<owner>:<scope>` ambiguous) or the overlay is
  refused whole.

## 0.4.72 — 2026-10-30

Cut from master `3ff2235f` for the 2026-10-30 rehearsal, so that the work cluster installs
a version and never a master sha. It carries every master merge since 0.4.71 (`23db2006`): #114,
#115, #116, #119, #16, #17, #128, #125, #124, #129, #131, #132, #130, #133, #134, #126, #44, #135,
#138, #136, #137, #139, #140, #127, #152, #146, #153, #155, #154, #156, #145, #150, #157, #158
and #143. The release branch also regenerates `docs/api/cortex-bff.openapi.json`: #157 changed
the docstring of `POST /cases/{case_id}/signals/{signal}` without regenerating it, which left
`tests/test_bff_openapi_is_current.py` red on master. The fix is one line of generator output.

**Policy changes (2026-10-28 ruling: pcn and pdn droppable by the alert-processors group only)**

- **`capability_grant_sync` learns `grant_to_groups`** and prunes orphan `can_drop:` objects. A
  group is written as `group:<G>#member` on `invoker`; the sync never creates the group and exits 5,
  before any write, when it is absent from live Topaz. With prune on, it deletes live `capability`
  objects named `can_drop:*` that no row names (never any other capability object).
- **Two `can_drop:` rows** in `policy/capability_grants.yaml`: `can_drop:pcn` and `can_drop:pdn`,
  both `grant_to_groups: [alert-processors]`. A kind is gated iff `capability:can_drop:<kind>`
  exists, so deleting a row reopens the kind to every caller.
- **The door landed in #153**, so these rows now gate a drop: the ingest door refuses a caller
  outside the group.
- **The sync runs in the task-grant-sync hook Job** (#153,
  `templates/task-grant-sync-job.yaml:258`), and in the overlay modes the Job FATALs, exit 2, when
  the overlay lacks `capability_grants.yaml`.
- **Before that roll, a human `topaz_sync` must create `group:alert-processors`** (new group in
  `policy/groups.yaml`, alice in `policy/users.yaml`), or the capability leg exits 5.

**Chart changes**

- **A `recipient_readers` policy rail.** Who may download a recipient's disclosure package, from
  the engine that owns the scope, becomes a git-asserted Topaz relation (architect, 2026-10-27
  ruling 4, refined 2026-10-28). The Topaz manifest gains a `recipient_scope` type
  (`reader: user`, `can_read_recipient`; object id `<owner>:<scope>`, owner `finance` | `cost`),
  and the `task-grant-sync` Job gains a last leg, `recipient_reader_sync`. In the configMap/git
  overlay modes `recipient_readers.yaml` is optional: absent logs a `WARN:` and skips the leg
  (no reader asserted, every recipient check denies); whether absence becomes FATAL is open.
  `policy/recipient_readers.yaml` ships with both owners empty; the finance and cost lanes move
  their own rows. No engine reads the rail yet. Loading the new manifest type is done by the
  existing `topaz-manifest-load` Job.
- **The frontend pin** in `values.yaml` and `values-sandbox.yaml`: `cortexUi.image.digest` →
  `sha256:4d6dd208…` (cortex-ui `fe4d787`), the case-panel fix the rehearsal lands on
  (architect, 2026-10-30). It descends from `42c470c`, the image that sends `review_coverage`.
- **Sandbox values.** `VITE_FEATURES` gains `promotionRuns`, in the same roll that first stores
  `review_coverage` (architect, 2026-10-30). Four overlay-dir keys arrive with their merges:
  `MEASURE_VERB_OVERLAY_DIRS` and `CANVAS_OVERLAY_DIRS` (#135), `FIN_EXPORT_PROFILE_OVERLAY_DIRS`
  (#136), and `GRANTOR_OVERLAY_DIRS` (#126).

**Images.** A chart bump restarts every pod.
- **cortex-bff (`src/iagent`):**
  - The case panel reads `current_stage`, `options` and `output_artifact` from the workflow
    definition and the case projection (#155).
  - A choice card says what each choice leads to, read from the chaining table (#140).
  - A timed-out task leaves the queue, and the REST route and the feed read one predicate (#146).
  - A Topaz outage at the ingest door is a 503 with `Retry-After`, not a 403 (#153). The door reads
    `capability:can_drop:<kind>`; with the rows in `policy/capability_grants.yaml` it gates `pcn`
    and `pdn` to the alert-processors group.
  - `GET /ingest/export` (the batch) and the export of a notice the caller did not drop need the
    domain-scoped `ingest:exportBatch` capability: a notice is admitted only when its promotion
    domain is one of the caller's entitlement-cell domains (#154). New `src/iagent/export_profiles.py`
    and two default profiles, `policy/exports/default-csv.yaml` and `default-json.yaml`.
  - `POST /human_tasks/{id}/act` on a `document_promotion` takes `review_coverage`: the parts
    opened and the named groups. The server checks that every part is one or the other (422
    `review_coverage_invalid`) and stores it on the provenance record. ingest-v1 1.4.0
    (#156).
  - An early exit records "no verb" and its reason (#152); an engine's refusal-bearing 401/403/409
    is relayed as a refusal, not an outage (#131); a relayed refusal parses the same on both sides
    (#119).
  - The canvas seed's enumerator and the two engine-fin export posts forward the caller's own
    edge identity, and are registered as hops 18–21 of the person chain; the enumerator's
    parameters are keyword-only and required (#145).
  - `/canvas/seed` derives the cell a persona names, and a panel's caller error is a 4xx naming
    the field (#132); the export offer names what each recipient takes (#137); an answer routed
    before the intent hop exports its verb (#139); an ask's program options name `program_members`
    (#116).
  - A reference per fan-out slot in the identity vault (#44); `write_grant_and_sync` writes an audit
    line (#124).
- **restate-analyst / workflow runner:**
  - Approvals wait 72 h in the sandbox workflows (#152); a timed-out task leaves the queue (#146).
  - The case routing reads the chaining table for card text (#140); the workflow definition
    carries the stage and options the panel reads (#155).
  - #157 — the supervisor's approval is the release (maint_release drops tier_ack).
- **finance-agent:**
  - The finance verbs refuse a program the caller cannot view, with the refusal envelope (#130).
  - A measure is an overlay row (the TCPI verb) and a CDRL is an export profile (#135, #136); a
    lotless answer on a refused cost board is named, not dropped (#137).
  - A CDRL profile may set `provenance_sheets: false`, so the delivered file is exactly the
    customer form. The envelope and `X-Cells-Sha256` still carry the provenance (#143).
- **safety-agent:**
  - One rule for `safety_critical`, a domain-scoped seed, and unmatched rows reported on the
    PrimeRun row (#125, #115). No automated path clears `safety_critical` (#128).
- **repository-agent (engine-r):** the repository-of-record core: propose, merge by sha, tag and
  audit notes (#133); its 19 refusal keys are classified (#138). The chart has no template for
  it; this is image content only.
- **presentation-agent:** `MODEL_EXPLANATION` is admitted by name (#129).
- **ontology_service:** an empty required slot is asked, and the parts answer holds (#16, #17).
- **Policy baked into the images:**
  - `can_drop:pcn`, `can_drop:pdn` and `ingest:exportBatch` rows, the `alert-processors` group and
    alice's membership (#134, #154);
  - `policy/recipient_readers.yaml` (both owners empty) and its grantor seed (#127);
  - the maintenance workflows' card text, 72 h approvals and case-panel fields (#140, #152, #155);
  - the sandbox grantor overlay and the sample TCPI, CDRL and canvas overlays (#126, #135, #136).

**⚠ Before installing:**
- **A human `topaz_sync` first.** `policy/groups.yaml:143` adds `alert-processors`, and
  `policy/users.yaml:64` adds alice to it. `capability_grant_sync` never creates a group and exits
  5 when it is absent from live Topaz, which fails the `task-grant-sync` Job (the leg is
  `helm/invincible-agent/templates/task-grant-sync-job.yaml:258`). `ingest:exportBatch`
  (`policy/capability_grants.yaml:315`) grants the same group, so one sync covers all three rows.
- **The capability rows are written by the `task-grant-sync` Job** (`can_drop:pcn` at
  `policy/capability_grants.yaml:297`, `can_drop:pdn` at `:305`, `ingest:exportBatch` at `:315`).
  In the overlay modes the Job now FATALs, exit 2, if the overlay has no `capability_grants.yaml`.
  `topaz-seed-cronjob.yaml` runs the same script.
- **The `recipient_scope` manifest type** is declared at
  `helm/invincible-agent/templates/topaz-configmap.yaml:269` and loaded by the existing
  `topaz-manifest-load` Job (`templates/topaz-manifest-load-job.yaml`). A manifest SET replaces
  the whole schema, so let that Job run before the `recipient_reader_sync` leg.

**No deploy effect:** #114, #128, #150 and #158 (tests only). No merge in this range is docs-only.

## 0.4.71 — 2026-10-28

Cut from master `4a5ff6b6` (architect, 2026-10-28), so that the work cluster installs a version
and never a master sha. Sandbox has run these images since roll 221, by `global.imageTag`. It
carries every master merge since 0.4.70 (`b59e4a0f`): #112, #95, #108, #101, #107, #113, #118,
#120 and #121.

**Chart changes**

- **The default values pin the frontend.** `cortexUi.image.digest` in `values.yaml` →
  `sha256:57e40789…`, cortex-ui `e09e2ac`, which re-pins its producer to `4a5ff6b6`'s published
  contract. Until 0.4.70 the default was empty and fell through to `:latest`. An environment's
  own values still override it. `values-sandbox.yaml` moves to the same digest, from `c02ee0d2…`
  (cortex-ui `e0c3c6d`).

**Images.** A chart bump restarts every pod.
- **cortex-bff (`src/iagent`):**
  - `GET /ingest/{id}/extraction` serves doc-tools' `wire_evidence_ref` unchanged, and the
    published `EvidenceRef` is exactly `{page, bbox, note?}` with `additionalProperties: false`
    (#121, PCN-2683). A row with no ref, or with a ref that fails the contract, is served
    `evidence_ref: null` and counted. A failing ref also logs one WARNING naming the check. The
    old synthesized keys (`page_dims`, `bboxes`, `units`, `quality`) are gone; a review.json
    written before doc-tools v0.2.2 now reads `null` on every row.
  - a 409 that asks is declared as a refusal, with its grantor (#107).
- **finance-agent:** program enumeration and resolve return only the programs the caller
  `can_view_program` (#113).
- **Policy baked into the images:**
  - edge-02 task audiences mirror edge-01's, and the OpenDDIL maintenance-fault event kind's
    domain is MAINTENANCE (#118);
  - the openddil-lab course row mirrors doc-tools' third pass, `render.pages` (#120).

**⚠ Before installing on a cluster that has not synced Topaz since #118:** `task_grants.yaml`
names three new groups (`maint-approvers-edge-02`, `maint-tier-ack-edge-02`,
`maint-supervisors-edge-02`). Sync Topaz first, or `task-grant-sync` exits 5 and the release
reads failed. Sandbox was synced before roll 220.

**No deploy effect:** #95 (tests), #101, #108 and #112 (docs and sessions).

## 0.4.70 — 2026-10-26

Roll 208. It carries every master merge since 0.4.69 (`7a45a3cb`): #93, #100, #97, #99, #96,
#106, #105, #104, #109, #102, #103 and #110.

**Chart changes**

- **A public client puts itself in its access token's `aud` (#110).** The architect ruled on
  2026-10-26 that the `training-workbench` client emits `authz_id` and `aud`. wb's api accepts a
  token only when `aud` names `training-workbench`.
  - Every `keycloak.publicClients` entry gets an `audience-self` mapper: `oidc-audience-mapper`,
    with `included.client.audience` set to the client's own id, on the access token only.
  - It ships in the realm import, in the reconcile's create, and in the reconcile's repair of a
    live client. The repair keys on what a mapper emits, not on its name, and never rewrites an
    existing mapper.
  - The readback judges the audience and its access-token flag on one mapper's config, in any
    key order. The ok line becomes
    `ok   training-workbench public, pkce S256, emits authz_id, aud training-workbench`.
- **cortex-ui's redirect readback compares sets (#100).** 0.4.69's readback compared the
  redirect lists in order. Keycloak serves them in its own order, so revision 217 failed a
  correct realm. The readback now compares them as sets.

**Release pipeline (#93).** The chart release now needs the image build, and a missing image is
fatal. 0.4.66, 0.4.68 and 0.4.69 each published a manifest with 0 of 19 images tagged, because
the retag ran before the build finished.

**Images.** A chart bump restarts every pod, so all of these land on this roll.
- **cortex-bff (`src/iagent`):**
  - a seeded canvas answer names its template, and a finance canvas asks which program (#97);
  - ingest-v1, a published contract with a shape lock, and the status row that names the task a
    steward acts on; a zero-row notice is asked about, not failed (#99);
  - a has-parts defect filing with no requester is a terminal 422 (#104);
  - `/canvas/seed` declares its 200 and 409 bodies (#103);
  - a policy refusal names its policy, the missing binding, and who can grant it (#96).
  - **One schema change:** `ingest_status_projection` gains `force_text_fallback BOOLEAN NOT NULL
    DEFAULT FALSE` (#99). cortex-bff adds it on startup with `ADD COLUMN IF NOT EXISTS` and logs
    `ingest_status_projection migration applied`; a failure logs a warning and leaves the
    ingestion seam dormant.
- **presentation-agent:** `safety:FailureRecordSet` binds `KNOWLEDGE_DOCUMENT`, matching cortex
  (#105).

**No deploy effect:** the lane-trailer hook (#106), and the test-only #109 and #102.

## 0.4.69 — 2026-10-25

**Finding: the `cortex-ui` client accepted any redirect.** Its realm import carried
`redirectUris: ["*"]` and `webOrigins: ["*"]`. cortex-ui is a public client. Anyone who got a
signed-in user to click a crafted login link could name their own redirect and collect the user's
authorization code, and with it a token. The architect raised it on 2026-10-24 (PR #91). It is the
shape `keycloak.publicClients` already refuses.

**The fix: the redirect set is cortex-ui's literal origin.**
- cortex-ui sends one redirect, `window.location.origin`. Its `/case/<id>` and `/ask` deep links
  ride in OIDC state, never in the redirect. So the set is `https://<host>` and
  `https://<host>/`, with no paths.
- The web origin is `https://<host>`, and the post-logout redirect is `https://<host>/`, held
  separately.
- **New `keycloak.cortexUiClient` keys:** `redirectUris`, `webOrigins` and
  `postLogoutRedirectUris`. When they are empty, the set derives from the TLS hosts of
  `cortexUi.ingress`.
- **When there is no set**, neither declared nor derivable:
  - the import emits no redirect, so it fails closed;
  - the reconcile job leaves the live client alone, and prints
    `WARN cortex-ui: live redirectUris holds a wildcard` when it has one.
- The render fails on any `*`, on a non-https URI, and on a web origin with a path.

**The realm reconcile job converges a live realm.** This is the job's one declared exception to
additive-only.
- It reads the full client and replaces exactly those three fields. It PUTs the client back only
  when they differ.
- The readback fails unless all three are the rendered literals and the client is still public.
- The success line is `ok   cortex-ui redirects <n> literal, no wildcard`.

**Every deployment's realm has the same hole.**
- A deployment whose `cortexUi.ingress` lists its TLS hosts is fixed by this roll.
- **Work's realm needs the same fix.** If work serves cortex-ui through its own ingress, or through
  none of the chart's, it must declare `keycloak.cortexUiClient`. Until then the job only warns,
  and the wildcard stays.

**Related, unchanged: cortex-ui keeps `directAccessGrantsEnabled: true`.** The sandbox walks and
the e2e harness sign in with the password grant. A public client with the password grant takes a
user's password directly. It is recorded here and is not changed by this release.


## 0.4.68 — 2026-10-24

A declared list of public PKCE clients, `keycloak.publicClients` (PR #90, on the architect's 10-24
ruling). Its first member is `training-workbench`, the training workbench's login.
- Each client is public, standard flow with PKCE S256 required, no implicit flow, no password
  grant, no service account, `fullScopeAllowed`. When the identity claim is not `email`, it gets
  the `authz-id-user` mapper.
- The render fails on an empty or duplicate clientId, a clientId that collides with a client the
  chart already defines, an empty redirect set, a redirect that is not https with a literal host,
  and a `*` web origin.
- The realm reconcile job creates a missing client and repairs a missing mapper. It never rewrites
  an existing client. Its readback fails unless the live client is public, PKCE S256, has no
  password grant, carries every declared redirect, and emits the claim.
- The default is `[]`, which renders nothing new. `values-sandbox.yaml` declares
  `training-workbench`.
- The version also moves past 0.4.67, whose roll (rev 216) failed in its post-upgrade hooks.

## 0.4.67 — 2026-10-24

The supervisor's `/classify_predicate` budget goes from a literal 30 s to `CLASSIFY_PREDICATE_TIMEOUT_S = 60`.
This is an interim, on the architect's 10-24 ruling, on the same terms as the resolve budget.
- No template, `values.yaml` default or `values-sandbox.yaml` key changed.
- The only code change is `src/iagent/defs/dynamic_supervisor.py`, which is Dagster user code. Every
  image is still re-tagged at the merge sha.
- cortex-ui stays `e0c3c6d`.

## 0.4.66 — 2026-10-24

Roll 207. No template or `values.yaml` default changed. The release carries 207's engines and one
sandbox-only change: `values-sandbox.yaml` `cortexUi.image.digest` → `sha256:c02ee0d2…`
(cortex-ui e0c3c6d, PR #29, kind at drop). It must roll with 207's BFF, whose `POST /ingest`
takes the `leaf` cortex now sends.

## 0.4.65 — 2026-10-22

The domain broker can install from a mirror, for a deployment with no route to github.com or
pypi.org. Before this, its start-time pip install always fetched the SDK tarball from GitHub and
everything else from PyPI, and in a closed network it retried until the startup probe gave up.
New `domainBroker` keys:

- `meshSdkSource`: `url` (the default; the GitHub tag tarball, as before) or `index`, which
  installs `iagent-mesh==<meshSdkVersion without the v>` from the pip index.
- `meshSdkBaseUrl`: replaces the GitHub tags URL. The file name stays `<meshSdkVersion>.tar.gz`.
- `pip.indexUrl` becomes `PIP_INDEX_URL`.
- `pip.caSecretName` names a Secret holding `ca.crt`; it is mounted and passed as `PIP_CERT`.

There is no skip-verify option. Defaults render as before. Sealed by
`tests/test_domain_broker_installs_from_a_mirror.py`.

## 0.4.64 — 2026-10-22

The topaz-seed CronJob, in `configMap` and `git` mode, copies all eight data files that
`validate_policy.py` requires. It copied six: `domain_consumption.yaml` and `program_members.yaml`
were missing from the copy loop. So from 10-02 every run in those modes was refused `MISSING`.
Sealed by `tests/test_topaz_seed_compose_copies_every_validated_file.py`.

## 0.4.62, 0.4.63 — 2026-10-22

No template or `values.yaml` default changed. Both carry sandbox-only changes in
`values-sandbox.yaml`, and 0.4.62 also adds a `values.yaml` comment on the promotion row-edit flags.

## 0.4.61 — 2026-10-20

Sandbox only, for roll 198. `cortexUi.image.digest` pins cortex-ui `3d2f7a3` (`sha256:7b51701c`,
refusal reasons in the toast), and `cortexBff.env.IAGENT_PROMOTION_ROW_EDITS` is `"true"`. cortex's
`VITE_REVIEW_ROW_EDITS` stays `"false"`, so the server takes row_edits on a promotion and no UI sends
them yet.

## 0.4.60 — 2026-10-19

`primeSubstrate.reregisterEngines.deployments` gains `cortex-bff`. The BFF now persists each
frontend's render menu in Postgres (`frontend_menu`) and replays it into the graph at startup
(architect ruling Q9), so the post-prime restart is what puts cortex's menu back after a wipe.
The list entry is the only chart change; the BFF's login-time post becomes a no-op when the
stored menu matches and the graph still holds it.

## 0.4.59 — 2026-10-19

`cortexBff.env.IAGENT_PROMOTION_ROW_EDITS: "false"` in `values-sandbox.yaml`. The BFF can now take
steward corrections (`row_edits`) on a `document_promotion`, behind this flag. It ships off and goes
on together with `cortexUi.env.VITE_REVIEW_ROW_EDITS` once one live correction is proven. Values
only; no template changed.

## 0.4.58 — 2026-10-19

cortex-ui pinned to 3bd3e80 (`sha256:2b61d76f…`), from 1f5482f (`1f3ae4ed`). The pdf.js worker
`.mjs` is served as JavaScript, so the source pane draws; the pane names the real failure.
Frontend image only; no template changed.

## 0.4.57 — 2026-10-18

cortex-ui pinned to 1f5482f (`sha256:1f3ae4ed…`), from b3bdab7 (`94599a96…`). Promote is
held when there are no rows or no drawn source page; Reject offers the four ruled codes; a
`?idp=openddil` deep link starts the brokered login. Build stage, entrypoint and nginx
config unchanged. Frontend image only; no template changed.

## 0.4.56 — 2026-10-18

cortex-ui pinned to b3bdab7 (`sha256:94599a96…`), from 9b23135 (`5c411756…`). Carries the
`/case/{id}` and `/ask?q=` deep links. Only the build stage moved (node 22); the runtime
entrypoint and nginx config are unchanged. Frontend image only; no template changed.

## 0.4.55 — 2026-10-17

cortex-ui pinned to 9b23135 (`sha256:5c411756…`), from 68f56bb (`5d5b5dbb…`). Adds the
MODEL_EXPLANATION card behind the `modelCanvas` feature flag. The image's entrypoint reads
`VITE_FEATURES` at runtime (default empty) and the chart sets none, so the card stays off. Frontend image only; no template changed.

## 0.4.54 — 2026-10-17

cortex-ui pinned to 68f56bb (`sha256:5d5b5dbb…`), from 8fe23fc (`cc2ad9cc…`). Carries the review
card to the 10-17 standard, xml drops accepted, and /ingest/mine paging past 50. Frontend image
only; no template changed.

## 0.4.53 — 2026-10-17

cortex-ui pinned to 8fe23fc (`sha256:cc2ad9cc…`), from e1b94e2 (`8d0234ab`). The rail reads
GET /ingest/mine on load, and a retried drop sits at its latest activity. Frontend image only;
no template changed.

## 0.4.52 — 2026-10-16

Renumbered again, to 0.4.52: roll 190 took 0.4.51. Before that it was 0.4.51 (rev 189 rolled as
0.4.49 and #41 merged as 0.4.50), and before that 0.4.49, renumbered from 0.4.41 when master was
at 0.4.46, lane/01-broker-flip (#41) held 0.4.47 and lane/01-rev189 held 0.4.48. On 2026-10-10 it
was renumbered from 0.4.40, when rev 186 took 0.4.39 and lane/01-oidc-roundtrip moved to 0.4.40.
Content is unchanged by any renumber.

NetworkPolicy gate: the cuts a dry-run evaluator found in cortex-bff and engine-o. The gate stays
OFF in the sandbox; nothing rolled.

### Added

- **`invincible-agent.networkPolicyEgressOnlyTargets`** (`_helpers.tpl`): components an engine may name
  in `directCallers` that are neither stores nor engines (`dagster-webserver`, 3000). Renders the
  engine's egress rule and no ingress policy. Needed for `DAGSTER_WEBSERVER_URL`, a flow no other
  table could express.

### Changed

- Sandbox `networkPolicy.directCallers`: engine-o gains postgresql, keycloak, central-gateway,
  dagster-webserver; cortex-bff gains weaviate, fuseki, topaz. Each carries its `via` key and the
  2026-12-14 expiry. See docs/measurements/2026-10-10-the-gate-keeps-cortex-bff-and-engine-o.md.

## 0.4.51 — 2026-10-16

A finished case's Restate workflow is kept 30 days, not Restate's default 1.

### Added

- **`restate.caseWorkflowRetentionDays`** (default `30`). `templates/engines.yaml` renders it into the
  engine-a Deployment as `CASE_WORKFLOW_RETENTION_DAYS`; the runner puts it on its `run` handler as
  `workflowCompletionRetention` in discovery. The runner refuses to import below 1 day. Retention is
  fixed when the handler registers: restate-init re-registers engine-a with `force`, so a roll applies it.

## 0.4.50 — 2026-10-16

(Written as 0.4.44 on 2026-10-12; renumbered to 0.4.46 when master reached 0.4.45, to 0.4.47 when
rev 188b took 0.4.46, and to 0.4.50 when rev 189 merged first as 0.4.49.)

The OpenDDIL broker flip, now ON in `values-sandbox.yaml`. The client secret is the only secret, by
reference: Secret `openddil-broker-client`, key `client-secret`. Keycloak trusts OpenDDIL's issuer
through their lab CA ("OpenDDIL Lab Internal CA", CA:TRUE, pathlen:0), whose PEM is in Secret
`keycloak-openddil-trust` key `ca.pem`. Both Secrets are created out of band. Sits on PR #29
(lane/01-oidc-roundtrip).

Correction: the 0.4.47 text of this entry said "pinning exactly its self-signed leaf. There is no lab
CA." That was wrong. OpenDDIL's issuer chains to a lab CA, and the CA is what is trusted.

### Added

- **`keycloak.brokers.<name>.clientSecret`** (default `""`; set ONLY in a gitignored `*.secret.yaml`).
  `templates/secrets.yaml` renders it into `<release>-secrets` key `broker-<name>-client-secret`, and
  the reconcile job reads it by `secretKeyRef`. `brokerActive` is now enabled AND (existingSecret OR
  clientSecret). Never in a ConfigMap, the job script or an env literal.
- **`keycloak.truststore`** (`enabled`, `existingSecret`, `existingConfigMap`, `key`, `mountPath`): extra
  PEM trust for Keycloak's JVM (`KC_TRUSTSTORE_PATHS`) from a Secret (or, alternatively, a ConfigMap)
  created out of band, mounted read-only. Exactly one source must be set; zero or both fails the render.
  The chart cannot see the content of an existing Secret: the `checksum/truststore` annotation hashes
  source kind + name + key, so a rotation means replacing the Secret AND restarting Keycloak.
  The `caPem` value was removed (setting it fails the render): the cert is not a secret and does not go
  in the secret values file.
- **Guard:** an enabled broker with an `https:` issuer fails the render unless `keycloak.truststore` is
  enabled or `brokers.<name>.publicCA: true`, so a self-signed issuer cannot flip on silently untrusted.
- `values-sandbox.yaml`: OpenDDIL's real issuer and `iagent-broker`; both switches `true`;
  `brokers.openddil.existingSecret: openddil-broker-client`;
  `truststore.existingSecret: keycloak-openddil-trust`, `key: ca.pem`. The lab CA's PEM is in that
  Secret, created out of band (`kubectl create secret generic keycloak-openddil-trust
  --from-file=ca.pem=<lab-ca.pem>`). No secret value is in any values file.

### Tests

- `tests/test_oidc_broker_flip_dry_run.py`: six arms (flip is the switches, secret by reference only,
  CA reaches Keycloak, untrusted issuer refused, reconcile against the fake Keycloak, committed values
  enable the broker by reference only).
- `tests/test_oidc_broker_chart.py`: truststore arms for existingSecret, neither/both sources, caPem
  removal, disabled, and the committed sandbox values.
- Existing broker tests now set `publicCA` where they enable the broker.

### Also in this release: written as 0.4.40 on 2026-10-10, a number master then released as rev 186b (tag invincible-agent-0.4.40) without this content

Renumbered from 0.4.39: rev 186 takes 0.4.39 (architect directive 2026-10-10).

Retired users leave the live realm; the OpenDDIL broker segment is tested by round trip.

#### Added

- **`keycloak.retiredUsers`** (base `[]`; sandbox: `operator.atlantia`, `operator.borduria`,
  `liaison`). Chart 0.4.36 removed these mirrored email users from `nonInteractiveUsers`, but the
  reconcile job is additive, so they survive in any Keycloak first booted earlier. Per name: exact
  username lookup; DELETE only when `federated-identity` is `[]` (a linked user is a brokered
  shadow, kept and logged); the readback FAILS if the name still exists without a link. The render
  fails for a name also in `nonInteractiveUsers`/`localHumanUsers` or not a plain username.

#### Tests

- `tests/test_oidc_broker_realm_roundtrip.py`: round trip against a stateful Keycloak admin-API
  double seeded from a realm export, assertions on the exported JSON, retired-user behaviour, and
  join seals binding policy grants to the brokered sub.

## 0.4.49 — 2026-10-16

Rev 189, the label it rolls under. The door-read flag below is chart content added after 0.4.48's
bump, so the version moves (`tests/test_chart_version_tracks_chart_content.py`). 0.4.48 was never
published or deployed. 189 merges before #41 (`lane/01-broker-flip`, 0.4.47), so #41 renumbers
above this (0.4.50), and #28 after it.

### Added

- **`cortexBff.env` `INGEST_DOOR_READS_PROCESSABLE_KINDS: "false"`.** `POST /ingest` can refuse a
  registered kind that doc-tools does not process, using the list doc-tools publishes to the new
  service-only `PUT /ingest/processable-kinds` (persisted in Postgres, cached per pod). The flag
  ships OFF, so registry behaviour is unchanged; it is flipped ON in 190 after doc-tools
  publishes. ON is deny-by-default: 503 `processable_kinds_unknown` before the first publish,
  400 `kind_unprocessable` after.

## 0.4.48 — 2026-10-16

Rev 189's first label, never published: the iagent-mesh `v0.9.10` pin. Rolled as 0.4.49, above.

### Changed

- **`domainBroker.meshSdkVersion` `v0.9.8` → `v0.9.10`.** The broker takes the same inbound
  transport-auth dependency as the fleet, and `tests/test_lock_coherence.py` asserts the two are
  equal. The fleet's 0.9.10 pin left it at 0.9.8.

## 0.4.46 — 2026-10-15

Rev 188b. The fleet image carries #46 (saf), #47 (gov's caller census at bb0b5190, with #52's
test persona), #51 (one identifier namespace, one claimant) and the walk's capability check asked
as the run's acting identity rather than the case runner. The fleet imageTag is set at roll time,
not here. #41 (lane/01-broker-flip) renumbers to 0.4.47 when it merges.

### Changed

- **`values-sandbox.yaml` `cortexUi.image.digest` → `sha256:8d0234ab…` (cortex-ui e1b94e2).**
  cad and xml are drawn "not yet accepted" and only pdf sends, a door 4xx draws as a refusal,
  every walk row names its persona, and `npm audit` is at zero. The tag-to-digest binding was
  measured before pinning; the values comment records how.
- **`values-sandbox.yaml` `cortexUi.env.VITE_REVIEW_ROW_EDITS: "false"`.** Steward row edits are
  off on the sandbox. The architect's condition for keeping them on was one confirmed live
  correction, and none exists: no grouped review has been acted on since 2026-10-10. Removing the
  key turns them back on.

## 0.4.45 — 2026-10-13

Rev 188. The 188 image carries the structured `failure` field, `GET /ingest/retries` (the
service-only listing doc-tools polls to relaunch retried drops) and the door 400 on `POST /ingest`
(a drop with no registered content kind is refused before anything is written). The fleet
imageTag is set at roll time, not here. #41 (lane/01-broker-flip) renumbers to 0.4.46 when it
merges.

### Added

- **`cortexBff.env` `INGEST_RECEIVED_TIMEOUT_SECONDS: "600"` and
  `INGEST_WATCHDOG_INTERVAL_SECONDS: "30"`.** The ingest watchdog's two knobs, now tunable from the
  chart. 600 s is the architect's 2026-10-12 bound, deliberately longer than doc-tools' 30 s
  sensor tick, because a run queued behind max_concurrent_runs sits at `received` legitimately; a
  timeout failure is provisional until a run starts. A value <= 0 disables the watchdog.

### Changed

- **`values-sandbox.yaml` `cortexUi.image.digest` → `sha256:7b2b6129…` (cortex-ui 88a65d4).**
  The upload now sends `content_kind`, a failed drop draws its `failure` and offers Retry,
  `row_edits` is on by default, and the walk fixes (#19–#22) are in. The tag-to-digest binding was
  measured before pinning; the values comment records how.

## 0.4.44 — 2026-10-12

Rev 187c, a frontend-only pin, rolled ahead of 188 on the architect's direction. The fleet image
is unchanged (49aa5e28). #41 (lane/01-broker-flip) also claims 0.4.44 on its branch and
renumbers when it merges.

### Changed

- **`values-sandbox.yaml` `cortexUi.image.digest` → `sha256:facdc367…` (cortex-ui f3617a9).**
  A drop is now an ingest entry on the answers rail, and "My drops" is gone. The build also
  carries the walk login fix and `WALK_SPKI_PIN` (#17). The tag-to-digest binding was measured
  before pinning; the values comment records how.

## 0.4.43 — 2026-10-12

Rev 187b, a frontend-only pin. #41 (lane/01-oidc-broker) also claims 0.4.43 on its branch and
renumbers when it merges.

### Changed

- **`values-sandbox.yaml` `cortexUi.image.digest` → `sha256:2556cf5b…` (cortex-ui b566192).**
  This build includes cortex #10 (3fa6fcb, the answers perf merge), and pinning it was
  conditional on that. It also carries #4, the composer: rev 187 rolled on 865c080, which lacks
  it. The tag-to-digest binding was measured before pinning; the values comment records how.

## 0.4.42 — 2026-10-11

Rev 187, second chart change: answers at scale (#42, lane/01-answers-at-scale, numbered 0.4.44 on
its branch) and the group-audience exit code (#35, lane/01-group-audiences). Renumbered at merge;
0.4.41 below is the rev's first.

### Added

- **`answer_artifact_projection` gains `archived_at`, `archived_by`, `archive_reason`** and two
  indexes (`files/sql/create_answer_artifact_projection.sql`): `idx_aap_user_created`
  (newest-first paging per user) and `idx_aap_search_tsv`, an EXPRESSION GIN index over
  question_text + summary. Not a generated column, because Electric refuses to replicate one.
  Every statement is idempotent (`IF NOT EXISTS`), so the existing schema job applies it to a
  live table.

### Changed

- **`task-grant-sync-job.yaml` documents exit code 5:** a `grant_to_groups` entry names a group
  object absent from live Topaz (REFUSED, nothing applied). `set -e` already fails the Job on it;
  the change is to the header comment only.

## 0.4.41 — 2026-10-11

Rev 187. Two walkers, and the reconcile creates a local human the live realm lacks (6c93b1c2).
Numbered here because the release guard refused 0.4.40 for 6c93b1c2's helm change. Open
branches that also claimed 0.4.41-0.4.44 (netpol, prep-next, #41, #42) renumber at merge.

### Added

- **`erin` and `chris`** in `keycloak-configmap.yaml` and `values.yaml` `localHumanUsers`.
- **`realm-reconcile-job.yaml` creates any `localHumanUsers` entry the live realm lacks.** The realm
  import applies only to a fresh realm, so a user added later otherwise never exists. The loop is
  create-if-absent and never touches an existing user.

## 0.4.39 — 2026-10-10

Rev 186. The Dagster instance config is in the chart, and it bounds how long a run may stay
STARTED (lane/74-dagster-max-runtime, PR #23; numbered 0.4.37 on its branch, renumbered here).

### Fixed

- **A STARTED run whose code-location pod died is failed after `maxRuntimeSeconds`**
  (`templates/dagster-instance.yaml`, `values.yaml` `dagster.runMonitoring`). Under
  `DefaultRunLauncher` the run monitor cannot check a worker's health. It still applies the
  runtime bound, but the instance config set none, so a zombie held one of the two
  `max_concurrent_runs` slots for ever, and two of them hung every question. The bound is 3600s,
  about 1.9x the longest finished run measured on the sandbox (1930s, from 2742 runs, 2026-10-09).
- **The instance config is chart-owned.** Before this it was a ConfigMap made by hand and
  patched by hand into the webserver, daemon and user-code Deployments, so no install from the
  chart could reproduce it. The new ConfigMap is `<release>-dagster-home`, a name helm can own.
  The volume keeps the live name `dagster-instance` and the same mountPath, so the upgrade
  re-points the hand-patched volume rather than adding a second one. A `checksum/dagster-instance`
  annotation rolls the three pods when the config changes. The hand-made ConfigMap is left
  orphaned, and deleting it is a human's call after the roll.
- The "production would use K8sRunLauncher" comment is corrected. A dead worker under
  `DefaultRunLauncher` IS caught, by the runtime bound.

## 0.4.38 — 2026-10-10

Rev 185 (rev 184 was the rollback to 182). Realm-reconcile repairs its own stale mappers.

### Fixed

- **`realm-reconcile` no longer fails the release on chart-written `authz-id-svc` mappers.** Rev 183
  (0.4.36 flipped sandbox `keycloak.authzClaim` `email` -> `authz_id`) failed at realm-reconcile:
  all 17 service clients still carried the mapper the chart itself wrote at 0.4.35 (`claim.name`
  `email`), the Job only ever created a MISSING mapper, and the readback then refused every one.
  Ownership rule: a mapper whose `claim.value` is the chart's declared `authzId` is the chart's, and
  its stale `claim.name` is now migrated in place (PUT on the same mapper id, value unchanged); a
  mapper with any other value is the operator's, is never touched, and still fails the readback
  (now worded "operator-owned mapper, not migrated"). The `cortex-ui` `authz-id-user` mapper is not
  migrated (it passed readback live).

## 0.4.37 — 2026-10-10

Rev 183.

### Added

- **`engineSafety.failureSourceConnectors`** (default `""`) renders `FAILURE_SOURCE_CONNECTORS` into
  the shared `-config` ConfigMap only when non-empty; an explicit `agentFleet.env` entry wins. The
  sandbox leaves it empty (the FRACAS fixture): no connector module ships in any image yet.

### Changed

- Sandbox `cortexUi.image.digest` -> `1985ce7f` (cortex-ui 9bf8063: the `refusal` reader, the
  stale-tab guard, the FRACAS bindings). Replaces the 182a hand-set image (`e06fbeb2`, 415e5e6).

## 0.4.36 — 2026-10-08

OIDC brokering to the OpenDDIL realm, and one identity claim for every species. Not rolled.

### Added

- **`keycloak.brokers.openddil`** (default disabled; the sandbox keeps it off, with a placeholder
  issuer, until OpenDDIL supplies issuer + client + secret). The realm-reconcile job upserts the `oidc` IdP (discovery, syncMode FORCE, trustEmail
  false, storeToken false, PKCE), a sub -> `authz_id` mapper, a username mapper, and the
  `openddil-first-login` flow: a copy of "first broker login" with review-profile and every
  link-existing-account execution DISABLED. Every step is read back. The client secret reaches the
  job only through `existingSecret`/`secretKey` (secretKeyRef); the broker renders only when enabled AND existingSecret is set.
- **`USER_ENTITLEMENT_CLAIM`** is rendered in the shared `-config` ConfigMap from
  `keycloak.authzClaim` (base default `email`; the base render differs from 0.4.35 by this one
  line). `keycloak.localHumanUsers` lists the local humans that get the claim as a user attribute.

### Changed

- The sandbox sets `authzClaim: authz_id`. Local humans carry the attribute (realm import and
  reconcile); the `cortex-ui` client gets an attribute mapper; the reconcile job sets the realm
  user-profile `unmanagedAttributePolicy` to ADMIN_EDIT. A service client created before the flip
  keeps its old `authz-id-svc` claim name: the reconcile readback FAILS it (exit 4); the repair is
  to delete the stale mapper and re-run.
- `operator.atlantia`, `operator.borduria` and `liaison` leave the sandbox `nonInteractiveUsers`;
  `iagent-openddil` acts on behalf of the brokered principals. The onBehalfOf check accepts a
  principal of an enabled broker, and `DELEGATE_ON_BEHALF_OF` carries the principal's `sub`.

## 0.4.30 — 2026-10-04

engine-o is restarted by the re-register hook like every other engine that registers on boot.

### Fixed

- **`primeSubstrate.reregisterEngines.deployments` gains `engine-o`** (`values.yaml`). Its
  lifespan registers the SUSTAINMENT `mesh:resolveInstance` provider, so it has the property the
  list exists for. It was excluded as the registry consumer, and the comment saying so is
  corrected. At roll #16 the hook restarted every listed engine at 00:59, after the stores came
  up. engine-o was not listed, booted without Weaviate, and stayed cold until a hand roll at
  02:26.
- **The coverage seal has no waiver list** (`tests/test_reregister_covers_every_registering_engine.py`).
  `WAIVED_BY_DESIGN` held only engine-o, and is deleted. Excluding a registering engine now
  means changing the seal, not appending a line to it.
- The other half is in engine-o's own lifespan (store-gate): Weaviate is retried until it
  answers, so a pod booted during an outage recovers without any restart.

## 0.4.29 — 2026-10-03

The reserved set is every StatefulSet that claims a volume, not a list of three.

### Fixed

- **PostgreSQL, Neo4j and Fuseki join the stateful core** (`templates/infrastructure.yaml`).
  They now carry `statefulSpreadLabel` and `statefulSpreadAffinity` in place of
  `avoidStatefulNodes`, as Keycloak, Restate and Weaviate already did. Before this, all three
  claimed a `local-path` volume and still carried the REQUIRED avoid rule. Roll #16 left Neo4j
  Pending once the node holding its volume was labelled. The first roll with the spread chart
  found one stateful workload missing from its own reserved set.
- **The seal derives the set** (`tests/test_stateful_core_resources_and_spread.py`). The
  stateful-core pod templates must equal the rendered StatefulSets that have
  `volumeClaimTemplates`, which replaces a hard-coded count of 3. Mutant: Neo4j reverted to
  `avoidStatefulNodes` makes `test_stateful_core_pod_templates_do_not_avoid_stateful_nodes` red
  ("claim a volume").
- The comments in `_helpers.tpl` and `values.yaml` no longer name three members.

## 0.4.28 — 2026-10-03

Patch bump for the ingest/origin seam (SDK lane/ca-0.9.7), which adds two env keys to the
agent-fleet ConfigMap.

### Changed

- **`templates/configmap.yaml` gains `CONTENT_KIND_OVERLAY_DIRS`** (default
  `/app/policy/overlays/openddil-lab/content_kinds`), parallel to `TASK_KIND_OVERLAY_DIRS`.
  `src/iagent/content_kinds.py` reads it and FAILS CLOSED on an unreadable registry, so it names
  only a directory that exists in the image.
- **`templates/configmap.yaml` gains `SYSTEMS_OF_RECORD_OVERLAY_DIRS`** (default
  `/app/policy/overlays/sample/systems_of_record`, an existing EMPTY directory), read by
  `src/iagent/origin_resolver.py`, which fails closed in the same way. The sandbox declares no
  system of record, so every drop's origin resolves to a miss: dropper/owner-only visibility,
  unchanged.
- Both keys yield to an explicit `agentFleet.env` entry (`hasKey` guard), as the neighbouring
  overlay keys do.

## 0.4.27 — 2026-10-03

Patch bump. Both halves of the 2026-10-02 architect ruling ("Topaz manifest hook +
program_member hook, both before grant sync") now ship: the schema load and the audience fold.

### Changed

- **New `templates/topaz-manifest-load-job.yaml`**, gated by `topazManifestLoad.enabled`
  (off in base, on in sandbox), a post-install/post-upgrade helm hook Job at weight "2" —
  strictly before the task-grant Job's weight "3" — that loads the chart-shipped Topaz ReBAC
  manifest (`topaz-configmap.yaml`'s `manifest.yaml`) via the new `policy/sync/load_manifest.py`.
  A manifest `set` REPLACES THE WHOLE SCHEMA, so the script fail-closed PRE-CHECKS (via the new
  `TopazClient.get_manifest()`) that the live directory declares no type the file does not
  (else nothing loads), then loads, then READS BACK that every file type is present. Closes the
  gap where `templates/task-grant-sync-job.yaml`'s `program_member_sync` leg (below) could die
  E20026 "unknown type" on a cluster where nobody had hand-run `topaz ds set manifest` for a
  recently-added type.
- **`templates/task-grant-sync-job.yaml` now runs `policy/sync/program_member_sync.py` as its
  FIRST leg, before `task_grant_sync.py`**, in the same Job/container. `program_member_sync`
  writes the `program` `member` relations the origin-entitlement ruling reads and was, until
  now, hand-run against every cluster. configMap/git overlay modes copy `program_members.yaml`
  beside `task_grants.yaml` with the same fail-closed FATAL if missing (no fallback to the
  image's sandbox copy); image mode reads it from `/app/policy/program_members.yaml`. No new
  values key — it shares `taskGrantSync.enabled`.

## 0.4.26 — 2026-10-02

Patch bump for chart content that merged without one.

### Changed

- **`TASK_KIND_OVERLAY_DIRS` default gains `/app/policy/overlays/openddil-lab/task_kinds`**
  (`templates/configmap.yaml`, lane/74 `fc3098f2`, merged in `57ae5cab`). The maintenance fault
  workflow's task kinds load from the openddil-lab overlay beside the sample overlay. The change
  merged after 0.4.25 was cut, so two chart contents shared one version number until this bump.
  As before, an explicit `agentFleet.env.TASK_KIND_OVERLAY_DIRS` still overrides the default.

## 0.4.23 — 2026-10-02

Patch bump, chart item before roll #16. Resource limits + a spread preference for the
stateful-core group.

### Added / Changed

- **Resource requests/limits on Keycloak, Restate, Weaviate** (Chart item before roll #16).
  Numbers are set from ONE `kubectl top` sample taken during a substrate prime on 2026-10-02,
  not a sustained profile:
  - `keycloak`: was running with NO resources block at all (17m CPU / 805Mi observed). The
    `keycloak.resources` key already existed in values.yaml but `templates/keycloak.yaml`'s
    container never read it, so it was dead config; now requests cpu 100m / memory 1Gi, limits
    cpu 1 / memory 1536Mi, and the container actually consumes it. No `JAVA_OPTS` / `-Xmx` /
    `MaxRAMPercentage` is set anywhere for keycloak in this chart, so there is no fixed heap
    bound to compare against the new memory limit.
  - `weaviate`: was running with NO resources block at all (96m CPU / 184Mi observed); now
    requests cpu 100m / memory 256Mi, limits cpu 1 / memory 1Gi.
  - `restate`: requests unchanged (250m / 256Mi); memory limit raised 512Mi -> 1Gi (it was
    observed at 114m / 372Mi, 73% of the old limit).
  - `minio` (`iagent-minio`) is **deployed externally to this chart** — a separate manifest, not
    a chart dependency (see the `minioBucketInit` comment block in values.yaml) — so it has no
    pod template here to carry limits or affinity. Its numbers are unchanged because this chart
    does not set them at all; out of scope for this change.
- **`iagent.io/spread-group: stateful-core` pod-template label + a preferred pod anti-affinity**
  on Keycloak, Restate and Weaviate (MinIO excluded for the reason above), toggled by
  `global.statefulSpread.enabled` (default `true`) with weight `global.statefulSpread.weight`
  (default `100`). **Deliberately `preferredDuringSchedulingIgnoredDuringExecution`, never
  `requiredDuringSchedulingIgnoredDuringExecution`**: all four of these components' PVCs are
  `storageClass: local-path`, and all four observed PVs are pinned to the SAME node — `local-path`
  has no cross-node migration, so a REQUIRED anti-affinity on this label would leave every pod
  after the first permanently `Pending`, asking the scheduler to avoid the only node any of them
  can actually run on. This changes **nothing about where pods land today** while every PV stays
  pinned to that one node; it only takes effect once those volumes are migrated off `local-path`
  onto something that isn't node-pinned — a separate decision, not made here. The label is added
  to pod template metadata only, never to a StatefulSet's `spec.selector.matchLabels` (selectors
  are immutable; changing one breaks `helm upgrade` on an existing release).

## 0.4.22 — 2026-10-02

Minor bump. The Topaz manifest gains a seventh namespace for the origin-entitlement
ruling (architect, 2026-10-02): program membership.

### Added

- **`program` object type** (`relations: member: user | group#member`,
  `permissions: can_view_program: member`). A viewer may read an artifact by its
  recorded ORIGIN — never by audience — iff their domain role can_consume the
  origin's owner_domain (`policy/domain_consumption.yaml`, evaluated in-process) AND
  they can_view_program the origin's recorded program (this new relation,
  git-asserted in `policy/program_members.yaml`, synced by
  `policy/sync/program_member_sync.py`). The resolver that SETS an artifact's origin
  is a separate, not-yet-shipped piece; an artifact with no recorded origin is
  unaffected and stays visible to its dropper/owner only, today's behaviour.

## 0.3.22 — 2026-07-20

Patch bump. In-cluster service URLs default to the FQDN form so a
corporate proxy can't intercept them.

### Fix

- **`svcDomain` defaults to `.<release-ns>.svc.cluster.local` instead of
  empty.** The helper returned `global.clusterDomain | default ""`, so
  whenever that value was unset every service URL rendered BARE
  (`<release>-engine-a:8081`). A bare name has no dots and therefore does
  NOT suffix-match a `NO_PROXY` entry of `.svc` / `.svc.cluster.local`, so
  under a corporate proxy the in-cluster call is handed to the proxy and
  fails (`ProxyError: Unable to connect to proxy`). This broke the
  supervisor's verb dispatch: engines registered a bare `endpoint_url`, so
  the specialist call was proxied, `execute_subtask` failed, and the
  cascade left no UI payload and a blank answer card — while routing
  itself looked perfectly healthy. The `dagsterUrl` helper already
  hardcoded the FQDN for this exact reason; `svcDomain` now matches it.
  `global.clusterDomain` remains an override for non-`cluster.local`
  domains.

  **Operators must rollout-restart the engines after upgrading** —
  `endpoint_url` is baked into the verb edge at registration time, so
  existing edges keep the bare form until re-registration overwrites them.

## 0.3.21 — 2026-07-18

Minor bump. The substrate wipe no longer breaks answer delivery, and a
consistent scorched-earth option is added.

### Fix

- **Default `--wipe` is routing-substrate only; preserves user data.**
  The prime wipe was a blanket `MATCH (n) DETACH DELETE n` that deleted
  the answer-durability graph including `WatermarkSequence` — resetting
  the monotonic answer-watermark sequence to 1 while the projector's
  Postgres cursor stayed parked at its old high value. Every new answer
  then landed *below* the cursor and never projected to the UI: the run
  completed, the progress card showed, but no answer appeared and it
  vanished on refresh (observed at work 2026-07-18). The default wipe now
  clears only `OntologyClass` (+ its verb/subClassOf edges), Weaviate
  collections, Jena graphs, and MinIO TTLs — the reproducible routing
  substrate — and **preserves** `AnswerArtifact`/`Actor`/`Source`/
  `WatermarkSequence` plus the Postgres projections. A wipe+reprime can no
  longer strand the projector or delete answer history.

### Add

- **`primeSubstrate.nuclear`** (default `false`). When set with `wipe`,
  escalates to a full scorched-earth: blanket Neo4j `DETACH DELETE` AND a
  reset of the derived Postgres stores (`answer_artifact_projection` /
  `human_task_projection` truncated, `projector_cursor` rewound to 0) in
  the same pass — source and projection reset *together*, so even a
  nuclear wipe never leaves a stranded cursor. The Job wires
  `PROJECTOR_POSTGRES_DSN` (same template the projector uses) so the reset
  can reach Postgres; the script RAISES if it can't, refusing to report a
  partial nuclear as clean.

## 0.3.20 — 2026-07-18

Patch bump. The self-healing reregister hook now restarts the Data
Analyst engine too.

### Fix

- **Data Analyst added to the reregister restart set.** The
  `primeSubstrate.reregisterEngines.deployments` list restarted
  `engine-a/d/e/w/f` but omitted `data-analyst`, which self-registers
  `mesh:analyzeDataset` on startup. After a wipe+reprime the other
  catalog verbs came back (their engines were in the list) but
  `analyzeDataset` did not — the class graph showed 8 of 9 verbs on
  `idp:Dataset`. Now restarted with the rest so re-registration is
  complete. Verb edges are runtime state; only an engine restart
  rebuilds them.

## 0.3.19 — 2026-07-18

Patch bump. Engines now advertise REACHABLE self-endpoints at any
release name.

### Fix

- **Engine self-advertisement URLs are release-aware.** Each engine
  bakes an endpoint into its own verb registration, read from
  `ENGINE_A_PUBLIC_URL` / `DATAHUB_WRAPPER_SVC_URL` /
  `ENGINE_E_PUBLIC_URL` / `ENGINE_E_RESOLVE_INSTANCE_URL` /
  `ENGINE_E_RESOLVE_DMC_URL` / `ENGINE_W_PUBLIC_URL` /
  `ENGINE_DA_PUBLIC_URL` — env vars the chart never set, so they fell
  to hardcoded SANDBOX defaults (`http://iagent-engine-*`). At a
  release NOT named `iagent` (e.g. work's `invincible-agent`) those
  hosts don't resolve, so every registered verb / `mesh:resolveInstance`
  provider endpoint pointed at a nonexistent host (`Name or service not
  known`): routing resolved the subject and found the verb, then
  couldn't call it. These are a DISTINCT var set from the `*_SVC_URL`
  vars (how OTHER services reach each engine, already release-aware) —
  the self-advertisement half was missing. Now published release-aware
  in the shared ConfigMap. **Rollout-restart the engines after upgrade**
  so they re-register with the corrected URLs (the sandbox-named
  endpoints are baked into existing Neo4j edges / Weaviate rows until
  re-registration overwrites them).

## 0.3.18 — 2026-07-17

Patch bump. Wipe+reprime becomes self-healing: `primeSubstrate.wipe`
clears both TTL-owned state (OntologyClass nodes + subClassOf edges) and
runtime-owned state (engine verb edges), but only the ingest rebuilt the
former — the verb edges stayed gone until someone manually restarted the
engines, and a class graph with zero verbs routes silently to the
generalist with no error.

### Add

- **`primeSubstrate.reregisterEngines`** (default `enabled: true`) — a
  companion post-hook (weight = `primeSubstrate.hook.weight` + 10, so it
  runs after prime completes) that WAITS for the ingest sentinel node in
  Neo4j (`idp:Dataset` by default — prime fire-and-forgets the async
  ingest, so a naive restart would race an empty graph and the
  re-registering engines would Contract-D-reject), then rolling-restarts
  the registering engine deployments (A/D/E/W/F; Engine O excluded as the
  registry consumer) via the in-cluster K8s API — the same mechanism as
  `kubectl rollout restart`. Reuses the prime image (has `neo4j` +
  `requests`), so no new image to mirror; ships minimal namespaced RBAC
  (patch deployments in the release namespace only). Sentinel timeout is
  best-effort, not fatal — the DataHub→doc-tools sensor path self-heals
  registration via retries once the classes land. Set `enabled: false`
  to opt out.

## 0.3.17 — 2026-07-17

Patch bump. mesh-registrar gets the release Secret.

### Fix

- **mesh-registrar `envFrom` the full `<release>-secrets`**, like every
  engine pod. It previously received ONLY a lone `DATAHUB_TOKEN`
  secretKeyRef, so: (a) Predicate-row EMBEDDINGS ran keyless —
  `utils/embed.py` (`LLM_API_KEY`/`OPENAI_API_KEY`) fell back to
  `"any"`, and against an auth-enforcing gateway the embed call failed,
  which the registrar fail-softs by writing rows WITHOUT vectors:
  registration looked green while semantic verb search silently
  degraded; (b) Neo4j writes fell back to `main.py`'s hardcoded
  sandbox-default password — auth failure on any deployment with a
  real password (e.g. an external neo4j at work), now that 0.3.16
  derives the fleet `NEO4J_PASSWORD` into the Secret. Embedding config
  is the same fleet-wide trio everything else uses:
  `secrets.openaiApiKey` (or `agentFleet.secrets.LLM_API_KEY`) +
  `agentFleet.env.OPENAI_BASE_URL`/`LLM_BASE_URL` +
  `agentFleet.env.LLM_EMBED_MODEL` (default `nomic-embed-text`).

## 0.3.16 — 2026-07-17

Patch bump. Neo4j wiring becomes single-truth: set `neo4j.auth.password`
once and both the server and the fleet use it.

### Fix

- **Fleet NEO4J_PASSWORD derives from `neo4j.auth.password`** (or
  `externalNeo4j.password`) via the previously-DEAD `neo4jPassword`
  helper. Before: engines read `agentFleet.secrets.NEO4J_PASSWORD`,
  whose chart default was the literal placeholder `"xxxxx"` — a second
  truth that silently diverged from what the server booted with; the
  operator set `neo4j.auth.password` and the fleet kept sending
  `xxxxx`. An explicit `agentFleet.secrets.NEO4J_PASSWORD` still wins
  (split-topology escape hatch). NOTE: neo4j only applies `NEO4J_AUTH`
  on FIRST boot with an empty data dir — changing the password on an
  initialized PVC needs `ALTER USER` in cypher-shell or a PVC reset.
- **Duplicate `NEO4J_URI` key eliminated** — the shared ConfigMap
  carried it twice (helper-derived + a stale `agentFleet.env` default
  `"bolt://neo4j"`), and YAML last-wins pointed FRESH deploys at a
  hostname that doesn't exist; sandbox survived only because its
  overlay overrode the stale default. The stale env defaults are
  removed; the helper-derived entries now carry `hasKey` guards so an
  explicit `agentFleet.env` override never produces duplicates.
- **`NEO4J_USER` alias derived too** — most of the fleet reads
  `NEO4J_USERNAME`, `ontology_service` prefers `NEO4J_USER`; both now
  come from the same helper.

## 0.3.15 — 2026-07-17

Patch bump. `meshRegistrar.enabled` now wires the fleet, not just the
deployment.

### Fix

- **Registrar auto-wiring** — enabling mesh-registrar previously only
  DEPLOYED the gateway; engines choose the registration path per-pod
  from `MESH_REGISTRAR_URL`, which no committed file set (sandbox
  carried it only in hand-supplied release values, while its overlay
  comment claimed configmap.yaml pinned it — committed≠deployed drift).
  Seen live at work-deploy: `enabled: true`, container running, zero
  traffic — every engine silently took the legacy direct-GMS fallback.
  The shared ConfigMap now auto-sets
  `MESH_REGISTRAR_URL=http://<release>-mesh-registrar:8090` when
  `meshRegistrar.enabled`; an explicit `agentFleet.env` value always
  wins. Engines read it via ConfigMap — rollout-restart the fleet after
  flipping it on.

## 0.3.14 — 2026-07-15

Patch bump. Internal-CA/self-signed git hosts for the policy overlay.

### Add

- **`topazSeed.policySource.git.caSecretName`** — a Secret (key
  `ca.crt`) holding the CA bundle that signed the git host's TLS cert,
  mounted read-only into the clone initContainer and passed via
  `GIT_SSL_CAINFO`. Verification stays ON against YOUR CA. There is
  deliberately NO skip-TLS-verify knob: this channel delivers the
  authorization policy itself — an unverified clone would let a MITM
  serve attacker-authored grants that the sync's readback would then
  faithfully confirm (channel integrity is load-bearing for a policy
  source in a way it isn't for ordinary artifact pulls).

## 0.3.13 — 2026-07-15

Patch bump whose FIRST job is honesty about packaging: two helm changes
landed on master WITHOUT a version bump after the 0.3.12 package was
cut, and the release workflow's `skip_existing: true` silently kept the
stale package (its documented behavior — chart-releaser targeted
`a8e12f1`). The PUBLISHED 0.3.12 therefore lacks both items below even
though the repo's 0.3.12 tree has them. This release carries them; if
you pulled 0.3.12 from the chart repo, upgrade to 0.3.13.

### Add

- **Capability grant sync in the seed CronJob (ADR-0029 sixth
  namespace)** — `capability_grant_sync.py` runs as the sixth
  readback-gated sync (`capability` `invoker` relations,
  `can_invoke`); `capability_grants.yaml` is now the SIXTH REQUIRED
  overlay data file (explicit-empty `capabilities: {}` is valid;
  absence FATALs the compose — the same anti-spill posture as the
  other five, since falling back to the image copy would leak the
  sandbox's alice-grant into another cluster). Landed in the repo as
  607dabb; first PACKAGED here.
- **Seed images honor `global.imageRegistry`** — `topazSeed.image` and
  `topazSeed.policySource.git.image` accept the chart's structured form
  (`name/registry/repository/tag`, resolved via the
  `invincible-agent.image` helper), so an airgapped/Artifactory cluster
  needs only its existing `global.imageRegistry` override + a pinned
  tag (and `git.image.registry` for the docker.io-sourced alpine/git,
  which deliberately does NOT inherit the global registry — it isn't on
  ghcr). Plain-string values (the 0.3.11 form) are honored verbatim.
  The pod-level `imagePullSecrets` already covers both containers.
  `alpine/git` added to `scripts/mirror-to-artifactory.ps1`'s external
  inventory. Landed in the repo as d2f01b2; first PACKAGED here.

## 0.3.12 — 2026-07-15

Patch bump. Persona de-hardcode **phase 2**: `catalog_domain_view.rego`
drops its hardcoded persona list for a single `ds.check` on
`domain…can_view` — the walkable edge 0.3.11 seeds, prunes, and
readback-verifies. The enumeration is GONE, not parameterized: the
persona vocabulary now lives only in the directory, seeded from the
EFFECTIVE `personas.yaml`, so a deployment-overlay persona
(`overlayEnums: [personas.yaml]`) entitles identically to a shipped one
— including personas the product never shipped. With this, BOTH
vocabularies (domains 0.3.11, personas 0.3.12) are deployment-owned
data with loud-refusal validation.

### Change

- **`catalog_domain_view.rego`** — persona-enumerating loop → one
  `ds.check({object_type: "domain", …, relation: "can_view"})`.
  Fail-closed default unchanged. PRECONDITION (release-ordered): the
  0.3.11 seed must have run against the directory before this rego
  serves — the sync's `can_view` readback going green on a cluster is
  the evidence its walk has edges to find.

### Add

- **`tests/sandbox_e2e/_seal_walkable_domain_view.py`** — the
  discriminating live seal, runnable in BOTH worlds: `--expect-novel
  denied` pre-swap (proves the half-works bug: novel persona's grant +
  directory walk TRUE, authorizer FALSE) and `--expect-novel allowed`
  post-swap (entitled allows / unentitled denies / NOVEL persona
  entitles through the walk — the case the hardcoded list could never
  pass). Seeds its novel-persona overlay through the real sync and
  reverts by diff-prune.

### Migration

Upgrade normally; the seed CronJob (or a manual sync) MUST have run at
least once on chart ≥ 0.3.11 before/with this upgrade — orderly helm
upgrades satisfy this automatically since the same release carries
manifest-before-sync ordering. A cluster whose directory never received
the 0.3.11 manifest+edges would fail-closed deny catalog domain-view
until its first seed run (loud, not silent).

## 0.3.11 — 2026-07-15

Patch bump. Private-deployment policy overlays: the topaz-seed CronJob
can now source the five policy DATA files from a private git repo (or a
ConfigMap) instead of the baked-in `/app/policy`, so an org's
entitlements live in its own PR-reviewed repo (ADR-0026 git-assertion,
org-side audit trail) while the sync scripts + canonical enums keep
versioning with the product image. Merging to the tracked ref converges
the cluster on the next schedule tick — the CronJob is the reconcile
loop; no extra GitOps controllers.

### Add

- **`topazSeed.policySource`** (`type: image | configMap | git`) — where
  `users/groups/asset_grants/task_grants/ontology_compartments.yaml`
  come from. Non-image modes COMPOSE the working policy dir: all five
  data files must come from the overlay — a missing file is FATAL
  (falling back to the image's sandbox copy would silently seed sandbox
  users into a real cluster). `git` mode clones via an initContainer
  (optional PAT auth through `GIT_ASKPASS`; a failed clone fails the Job
  before any write, so an unreachable repo can never prune).
- **`topazSeed.policySource.overlayEnums`** — enum files the overlay
  ASSERTS instead of the image (default `[]` = image-canonical).
  `domains.yaml` is a deployment's classification vocabulary (labels
  must match its data tagging at ingest — the shipped set is sandbox
  demo labels, so private deployments are EXPECTED to assert it);
  `personas.yaml` is code-coupled (`catalog_domain_view.rego` hardcodes
  the persona list) — subset-safe, ADDING a persona remains a product
  change. Fail-loud both ways: asserted-but-missing FATAL,
  present-but-unasserted FATAL (two-truths guard). Mirrored in
  `validate_policy.py --overlay-enums` for overlay-repo PR CI.
- **`topazSeed.loadManifest`** (default `true`) — the seed run now
  passes `--load-manifest` with the chart-shipped
  `<release>-topaz-config` manifest on every run (idempotent). Retires
  the fresh-cluster manual extract-and-port-forward step from the
  runbook.
- **`policy/sync/validate_policy.py`** — network-free validation of all
  five data files, reusing each sync's own loaders (one definition of
  "valid"). Runs as a fail-closed gate at the top of the seed script
  (a malformed overlay refuses the WHOLE run instead of applying four
  syncs and dying on the fifth) and in a private policy repo's PR CI
  via `--policy-dir <overlay> --enums-from /app/policy`.
- **`DATAHUB_TOKEN` on the asset sync** — `datahub_topaz_sync.py` sends
  `Authorization: Bearer` when the env var is set (wired from
  `<release>-secrets`, `optional: true`). Work clusters run DataHub
  with a PAT; without this the seed job 401s. Tokenless sandbox
  DataHub is unchanged.
- **`imagePullSecrets` on the seed pod** — was missing; a private
  registry (work posture) would have ImagePullBackOff'd the CronJob.
- **Walkable vocabulary edge (persona de-hardcode, phase 1 of 2)** —
  `catalog_domain_view.rego` hardcodes the persona list because rego
  cannot LIST objects of a type: "holds ANY (persona, D) cell" required
  CONSTRUCTING candidate cell IDs, hence enumerating personas. This rev
  makes the question walkable instead: the manifest gives `domain` a
  `cell` relation + `can_view: cell->can_assume`, and `topaz_sync.py`
  seeds `domain:<D> #cell @cell:<P>:<D>` per granted cell — in prune
  scope (revoking the last grant for a cell prunes its edge) and
  readback-verified (`can_view` per entitled (user, domain), HTTP
  errors counted as loud failures, never a mid-readback crash). The
  rego is deliberately UNTOUCHED — zero behavior change; its allow
  path is proven while the old list still carries traffic. Phase 2
  (next rev) swaps the rego's persona loop for a single `ds.check` on
  `domain…can_view` and re-runs the catalog seal discriminating
  (entitled allows / unentitled denies / a novel work-overlay persona
  entitles through the walk) — after which `overlayEnums:
  [personas.yaml]` becomes fully safe including ADDING personas.

## 0.3.10 — 2026-07-02

Patch bump. Coupled-interim retirement: the `topaz.seed` values path
and `topaz-seed-job.yaml` template are removed. `policy/` + the
Python sync tool are now the single writer to topaz's Directory,
per `[[coupled-interim-mechanisms-retire-together]]`. Ships two
morning-inspection hardenings alongside: richer 403
`cell_not_entitled` context on `/orchestrate`, and a
distinguishable "no entitlements" state in the picker (both
provisioned as capture-or-lose-forever surfaces for the future
HITL access-request flow — see below).

### Remove

- **`templates/topaz-seed-job.yaml`** — deleted. Was step-1
  scaffolding whose only remaining function post-sync-tool was
  writing entitlements from `Values.topaz.seed`. Two writers to
  one authz substrate is the two-truths shape ADR-0026 kills
  everywhere else; leaving both "until the org standardizes" was
  how divergence would re-enter via our own chart.
- **`topaz.seed` values block** — removed from `values.yaml`.
  Overlays that set `topaz.seed.users` (like the previous
  sandbox overlay) should be migrated to `policy/users.yaml` in
  the repo root; both are asserted-in-git named-human decisions,
  but only `policy/users.yaml` is the durable single-truth path.

### Add

- **Richer 403 `cell_not_entitled` body** on `/orchestrate`
  (`src/iagent/gateway.py`). Per the morning-inspection review:
  every denial now records
    - `denied_at` (ISO timestamp)
    - `subject` (JWT sub) + `subject_email`
    - `session_id`
    - `requested` (persona + domains)
    - `requested_missing` (the specific domains not entitled)
    - `entitled_cells` (what the caller CAN assume)
    - `entitlement_source` (JWT-claim provenance flag)
    - `entitlements_provenance` (topaz | cache | jwt-legacy)
  Emitted at WARN level so denials aggregate to the ops dashboard.
  Same shape for 400 `incomplete_override`. This is the
  capture-or-lose-forever context the future HITL access-request
  flow will bind to; provisioning now avoids retrofit.

### Migration

To populate entitlements in a NEW cluster (existing clusters keep
their current state — the sync tool is idempotent):

```bash
# Extract manifest from the chart-shipped ConfigMap:
kubectl get cm <release>-topaz-config -n <ns> \
    -o jsonpath='{.data.manifest\.yaml}' \
    > /tmp/topaz-manifest.yaml

# Port-forward + run the sync tool WITH manifest load:
kubectl port-forward -n <ns> svc/topaz-svc 9393:9393 &
python policy/sync/topaz_sync.py \
    --topaz-url http://localhost:9393 \
    --policy-dir policy/ \
    --load-manifest /tmp/topaz-manifest.yaml
```

The `--load-manifest` flag is new in this bump — sync tool now
handles both manifest-schema-load AND entitlement-writes in one
command. Idempotent both ways.

### Discipline notes

- Coupled-interim retirement per
  `[[coupled-interim-mechanisms-retire-together]]`: seed Job's
  cause (no-way-to-write-entitlements-from-git) was fixed by the
  sync tool; keeping both writers active is precisely the
  divergence the ADR spent its whole design killing.
- Distinguishable-not-hidden empty-matrix per the morning review:
  the picker's `source==topaz && cells==0` state now renders a
  visible "no entitlements — request access" block instead of
  silently hiding, so a user whose seed silently failed sees
  SOMETHING on screen instead of "picker doesn't apply." Absent-
  vs-empty applied to the picker surface.
- 403 context is the capture-or-lose-forever seam for the coming
  HITL access-request flow. Denials without a rich structured
  body are impossible to bind a workflow to after the fact.

## 0.3.9 — 2026-07-01

Minor bump. ADR-0026 step 1 rollout: topaz Directory/Authorizer
services actually serve (were misconfigured); manifest, groups,
cells, and seed users get loaded; the `ALLOW_MOCK_AUTH` fail-open
in `dag-tools/central_gateway` is removed. This is the substrate
step for persona/entitlement authorization — no cortex-bff or
engine changes ship in this PR (those are steps 3+ of the ADR-0026
rollout, scope-held).

### Sandbox behavior change — READ THIS BEFORE UPGRADING

Before 0.3.9, DA data-access authz has been effectively fail-open
in sandbox for months, silently:

- The topaz `config.yaml` declared reader/writer/model on 8282/8383
  but omitted the `needs:` / `remote_directory` / `auth` blocks
  required to actually start those services. Topaz logged
  "disabling local directory services" and served nothing but
  the console.
- `dag-tools/central_gateway.check_topaz_authz` POSTed to
  `topaz-svc:8383/api/v2/authz/is` and got an exception (nothing
  listening at that port on the Service).
- The `except` branch fell through to
  `if os.getenv("ALLOW_MOCK_AUTH")` → `return True, None, None` —
  allow everything.
- Nobody chose "sandbox is open"; that behavior fell out of a
  misconfigured service meeting a mock flag.

After 0.3.9, topaz serves for real, the mock branch is removed
from `dag-tools/central_gateway`, and DA data-access is gated by
REAL topaz decisions. **Any DA query by a user not in
`topaz.seed.users` (in this chart's values or the overlay) will
get an honest 403.** The prior allows were a fail-open mock, not
real access; the 403 is the correct behavior. If a tester is
denied and believes they should be entitled, the fix is a one-line
addition to `topaz.seed.users` — PR-reviewed like any other
asserted entitlement per ADR-0026's "no inferred entitlements"
rule.

### Add

- **Topaz `config.yaml` rewritten with proper wiring** in
  `topaz-configmap.yaml`. Directory services (model/reader/writer/
  importer/exporter) now serve on 9292 (grpc) / 9393 (gateway);
  authorizer serves on 8282 (grpc) / 8383 (gateway — the port
  `TOPAZ_AUTHORIZER_URL` already targets, so no consumer change).
  `needs:` blocks establish startup ordering; `auth.options.default.enable_anonymous: true`
  permits intra-cluster gRPC without API keys; `remote_directory`
  points the authorizer at the local reader for identity
  resolution. Metrics moved from 9292 → 9696 to free the directory
  port; the Prometheus scrape target changes accordingly.
- **`topaz-service.yaml` exposes the new ports**: console
  (8080/8081), authorizer (8282/8383), directory (9292/9393),
  metrics (9696), health (9494). Prior version only exposed
  8282/8383/9292, which is why nothing could reach topaz's real
  APIs.
- **`topaz-deployment.yaml` container ports match** the new listen
  addresses, with descriptive port names (`console-http`,
  `authz-grpc`, `dir-grpc`, etc.) so `kubectl port-forward` is
  legible.
- **New `topaz-seed-job.yaml`** — post-install/post-upgrade Job
  that loads the ReBAC manifest into topaz's Directory and inserts
  the initial set of vocabulary objects (persona/domain enums),
  group + cell objects, and user + group-membership relations from
  `.Values.topaz.seed`. Idempotent (`topaz ds set` = upsert). Runs
  a positive control after seeding: for each user, asserts TRUE on
  every cell they're entitled to. Any red assertion fails the Job
  → fails the hook → fails the upgrade. Complies with
  `[[verification-must-fail]]`.
- **New `persona_entitlement.rego`** at `data.invincible_agent.persona.can_assume`
  — the policy cortex-bff will POST to in step 3 of the ADR-0026
  rollout. Uses `check_permission` so Topaz walks the userset
  rewrite `assumable_by: user | group#member` — group-based grants
  work through one call. Landed here (not step 3) so step 3 is
  pure client-side work.
- **`topaz.seed` values structure** — chart defaults ship
  canonical persona/domain vocabulary + a stock group taxonomy
  (aviation-stewards / aviation-engineers / defense-engineers /
  aviation-mechanics / enterprise-architects); `topaz.seed.users`
  defaults to `[]` because ADR-0026's Alternative D rejects
  chart-default-seeded entitlements as confabulation-as-authorization.
  Operators supply per-cluster.

### Remove

- **`ALLOW_MOCK_AUTH` fail-open in `dag-tools/central_gateway/main.py`**.
  Both exception and non-200 branches now `return False, None, None`
  with a loud `logger.error("TOPAZ AUTHZ DENIED: ...")` naming the
  URL, subject, URN, and cause. There is no runtime override to
  relax authz to allow-by-default. Per
  `[[coupled-interim-mechanisms-retire-together]]`: the mock's
  only remaining function post-config-fix was hiding the next
  outage.
- `ALLOW_MOCK_AUTH` documentation comment in `dag-tools/helm/dag-tools/values.yaml`
  replaced with a note explaining the removal + how to debug 403
  storms (grep logs for "TOPAZ AUTHZ DENIED").

### Verify

Post-deploy, the topaz-seed Job's built-in positive control asserts
TRUE for every seeded user's entitled cells. For the manual
TRUE→FALSE transition per `[[verification-must-fail]]`:

```bash
# Confirm TRUE for a seeded cell
kubectl exec -n <ns> deploy/<release>-topaz -- /app/topaz ds check \
  '{"object_type":"cell","object_id":"DATA_ENGINEER:AVIATION","relation":"can_assume","subject_type":"user","subject_id":"<seeded-user-id>"}' \
  -N -P -H localhost:9292

# Delete the group membership relation
kubectl exec -n <ns> deploy/<release>-topaz -- /app/topaz ds delete relation \
  '{"object_type":"group","object_id":"aviation-engineers","relation":"member","subject_type":"user","subject_id":"<seeded-user-id>"}' \
  -N -P -H localhost:9292

# Confirm FALSE for the same cell
kubectl exec -n <ns> deploy/<release>-topaz -- /app/topaz ds check \
  '{"object_type":"cell","object_id":"DATA_ENGINEER:AVIATION","relation":"can_assume","subject_type":"user","subject_id":"<seeded-user-id>"}' \
  -N -P -H localhost:9292

# Restore for continued use
kubectl exec -n <ns> deploy/<release>-topaz -- /app/topaz ds set relation \
  '{"relation":{"object_type":"group","object_id":"aviation-engineers","relation":"member","subject_type":"user","subject_id":"<seeded-user-id>"}}' \
  -N -P -H localhost:9292
```

The TRUE→FALSE transition is the `[[verification-must-fail]]` gate
that the ADR-0026 step-1 rollout requires. Delete → check-FALSE →
restore is idempotent-safe.

### Scope stop (deliberate — noted for the next PR)

Per the second-agent review of the ADR-0026 step-1 plan, this PR
STOPS at "step 1's TRUE→FALSE positive control green against real
topaz." Not shipped:

- No cortex-bff Topaz client — that's step 3, its own PR with its
  own positive controls.
- No engine `ENABLE_AGENTIC_AUTH` flip — that's ADR-0025's
  enforcement session, still fenced.
- No `policy/` YAML + CI sync tool — that's step 2, a separate
  PR where the sync tool talks to the writer API this PR wires up.

### Discipline notes

- **Why the mock got removed in the same PR as the config fix**:
  `[[coupled-interim-mechanisms-retire-together]]`. The mock's
  cause (topaz doesn't serve) is exactly what this PR fixes;
  leaving the mock would silently hide the next topaz outage.
- **Why chart-default seeds are empty**: `[[optimistic-defaults-are-dishonest]]`.
  A permissive default seed would be the confabulation-as-authorization
  pattern rejected in ADR-0026 Alternative D. Operators assert
  per-cluster.
- **Why the seed Job runs positive controls in-line**: any
  regression that broke topaz's permission evaluation would leave
  the chart deploy "green" (Job exits 0 despite no permission
  working) — the in-Job CHECK is what makes the deploy fail loudly
  when the substrate is silently broken.

## 0.3.8 — 2026-07-01

Patch bump. db-init hook now connects as the effective superuser
per imageStyle, not always as `postgres`. Fixes a CrashLoopBackOff
that surfaced only on the official-image + non-standard
auth.username path (sandbox).

### Fix

- **db-init hook branches PGUSER/PGPASSWORD on imageStyle**:
  - **Bitnami** → PGUSER=`postgres`, PGPASSWORD=`postgresPassword`
    (Bitnami's separate superuser role). Unchanged from 0.3.6.
  - **Official (`postgres` style)** → PGUSER=`auth.username`,
    PGPASSWORD=`auth.password`. On the official image, initdb runs
    with `--username=<POSTGRES_USER>` and creates that user as THE
    superuser — there is no separate `postgres` role unless
    `auth.username="postgres"` (which sandbox does NOT set;
    sandbox uses `auth.username="iagent"` per the values default).
- Bug shape: the 0.3.6 comment said "just always connect as the
  postgres superuser — the official image happens to make
  POSTGRES_USER a superuser." That's true — but only reachable as
  `postgres` if `POSTGRES_USER` was set to `postgres`. When the
  operator uses the values default (`auth.username: iagent`), the
  sole superuser IS `iagent`, and `PGUSER=postgres` fails with
  `password authentication failed for user "postgres"`. This is
  the `[[optimistic-defaults-are-dishonest]]` pattern applied to
  a template default — the previous fix was correct for the work
  cluster (Bitnami) and for any operator who happened to set
  `auth.username=postgres`, but silently wrong for the values
  default. The drift wasn't caught until sandbox got its first
  fresh chart-driven upgrade on 2026-07-01.
- No values-schema change; existing overlays continue to work.

### Discipline

- **This bug is the reason the "test the whole chart in sandbox
  first" discipline exists.** Sandbox has a different
  `auth.username` shape than work; the db-init hook design was
  correct for work but wrong for the values default. `[[integration-positive-controls]]`:
  every schema-apply migration needs a positive control that runs
  on both imageStyle paths. Not landed as part of this fix, but
  called out for the ADR-0026 rollout to build alongside the CI
  sync tool.

## 0.3.7 — 2026-07-01

Minor bump. Topaz manifest extended with ADR-0026 types (persona,
domain, group, cell) for persona/entitlement authorization. No
runtime consumer yet — this is rollout step 1 of the ADR-0026 arc
(landing the manifest ahead of the CI sync tool and cortex-bff
Topaz client so the substrate exists when the wiring lands).

### Add

- **Topaz `manifest.yaml` gains four new object types** in
  `topaz-configmap.yaml`:
  - `persona` — bare type; canonical vocabulary object (DATA_STEWARD,
    MECHANIC, DATA_ENGINEER, ARCHITECT, ANALYST from ADR-0009).
  - `domain` — bare type; canonical vocabulary object (AVIATION,
    DEFENSE, ENTERPRISE, DATA_ENGINEERING, MAINTENANCE from ADR-0009).
  - `group` — org-defined grouping with `member: user` relation.
  - `cell` — synthetic (persona × domain) object with
    `assumable_by: user | group#member` relation and
    `can_assume: assumable_by` permission.
- **Cell reification pattern** — a granted `(persona, domain)` pair
  becomes a `cell:<PERSONA>:<DOMAIN>` object. cortex-bff will
  authorize per-prompt persona/domain overrides via
  `is(user:<sub>, "can_assume", cell:<PERSONA>:<DOMAIN>)` — a native
  Topaz permission check, not a client-side graph walk.
- **ADR-0025 substrate (user + dataset types) is UNCHANGED.** Both
  ADRs share one Topaz store per ADR-0026's "single authz truth"
  decision.

### Not yet

- No CI sync tool yet — cells and grants are populated by hand for
  step-1 verification, via `topaz directory` CLI or the Directory
  gRPC API. The `policy/` YAML + sync tool land in rollout step 2.
- No cortex-bff Topaz client yet — the schema is present but no
  code path calls `can_assume`. That lands in rollout step 3.
- Retirement of the Keycloak `persona`-attribute mapper (Tier 3a
  interim) is rollout step 6; not this change.

### Verify

Apply the chart, then from a shell with `topaz` CLI:

```bash
# Confirm the new types are registered.
topaz directory get-manifest --host <TOPAZ_READER_HOST>:8282 | grep -E "persona:|domain:|group:|cell:"

# Insert a test seed by hand: user, group, cell, membership,
# grant. Confirm the permission check returns TRUE.
topaz directory set object --type user --id test@example.com
topaz directory set object --type group --id aviation-engineers
topaz directory set object --type cell --id DATA_ENGINEER:AVIATION
topaz directory set relation \
  --subject-type user --subject-id test@example.com \
  --relation member \
  --object-type group --object-id aviation-engineers
topaz directory set relation \
  --subject-type group --subject-id aviation-engineers --subject-relation member \
  --relation assumable_by \
  --object-type cell --object-id DATA_ENGINEER:AVIATION

topaz authorizer is \
  --subject-type user --subject-id test@example.com \
  --permission can_assume \
  --object-type cell --object-id DATA_ENGINEER:AVIATION
# → true

# Remove the group membership; re-run; expect false.
topaz directory delete relation \
  --subject-type user --subject-id test@example.com \
  --relation member \
  --object-type group --object-id aviation-engineers

topaz authorizer is \
  --subject-type user --subject-id test@example.com \
  --permission can_assume \
  --object-type cell --object-id DATA_ENGINEER:AVIATION
# → false
```

The TRUE-then-FALSE transition is the positive control per
`[[verification-must-fail]]` — the check must be able to return
FALSE, not just always return TRUE.

## 0.3.6 — 2026-07-01

Patch bump. db-init hook transfers table ownership to the app user
so Electric can publish.

### Fix

- **db-init hook now transfers ownership of all created tables
  (bpmn_catalog, answer_artifact_projection, projector_cursor,
  projector_skip_log) to the app user.** Electric's shape
  subscriber runs `CREATE PUBLICATION FOR TABLE ...` for each
  shape's underlying table; PG requires the caller to be the
  OWNER of the table (or a superuser). Electric connects with the
  app-user DSN, not superuser.
- 0.3.3 fixed the PG15+ public-schema privilege trap by creating
  tables as postgres superuser. That put ownership on postgres.
  0.3.6 finishes the pattern: transfer ownership back to the app
  user after schema apply. Electric can now configure publications.
- Symptom on fresh Bitnami PG17 deploy pre-fix:
    ```
    Failed to configure publication:
      42501 (insufficient_privilege)
      must be owner of table answer_artifact_projection
    ```
  cortex-bff proxy then returned 500 on every /electric/shape.

## 0.3.5 — 2026-07-01

Patch bump. cortex-bff Electric proxy default URL now uses release name.

### Fix

- **`ELECTRIC_UPSTREAM_URL` env now defaults to
  `http://{{ .Release.Name }}-electric:{{ .Values.electric.port }}`
  when unset by the operator.** Previously it fell back to the
  gateway.py source-level default of `http://iagent-electric:3000` —
  which only works if the release is named `iagent`. At work with
  release name `invincible-agent`, cortex-bff hit
  `[Errno -2] Name or service not known` on every proxied Electric
  shape request and returned 502.
- Operator overrides via `cortexBff.env.ELECTRIC_UPSTREAM_URL`
  still win over this default.
- Only emitted when `electric.enabled` is true.

## 0.3.4 — 2026-07-01

Patch bump. Fixes chart-package silent-empty SQL bug that was making
0.3.2 and 0.3.3 look like the wrong fix.

### Fix

- **`db-configmap.yaml` reads SQL from `files/sql/` (chart-relative),
  not from `sql/` (repo root).** Helm's `.Files.Get` cannot reach
  files outside the chart directory. The previous templates
  referenced `.Files.Get "sql/create_bpmn_catalog.sql"` — outside
  the chart — so `.Files.Get` silently returned `""` and the
  ConfigMap shipped with EMPTY SQL fields. The db-init hook then
  ran `psql -f` on empty files (exit 0, no output, no CREATE
  TABLE), silently completed, helm reported "hook succeeded," and
  every fresh install ended up with NO tables.
- Symptom the architect finally caught by watching the pod live:
    ```
    Applying BPMN catalog schema (as postgres superuser)...
    Applying projector schema ...
    Granting runtime privileges to app user 'iagent'...
    GRANT
    GRANT
    ...
    DB init complete.
    ```
  The GRANT block ran (its SQL is inline in the shell script). The
  two `psql -f` commands printed NOTHING because the SQL files were
  empty — no `CREATE TABLE`, no `NOTICE relation ... already
  exists`, nothing.
- Sandbox happened to work because someone applied the SQL manually
  during Hop 2 rollout (the tables have been there since); every
  fresh install elsewhere has been broken since day one.
- Fix: chart-scoped `helm/invincible-agent/files/sql/` is now the
  authoritative source. Repo-root `sql/` stays for manual `psql`
  reference and dev use. Both are kept in sync manually until a
  future consolidation.

## 0.3.3 — 2026-07-01

Patch bump. Fixes db-init on PG15+ / PG17 (Bitnami-flavored deploys).

### Fix

- **db-init hook connects as `postgres` superuser** for schema apply.
  PG15+ removed the default `PUBLIC → CREATE` grant on the `public`
  schema. Even a database OWNER (which Bitnami's `POSTGRESQL_USERNAME`
  becomes for its `POSTGRESQL_DATABASE`) can't `CREATE TABLE` in
  public without an explicit grant. PG17 continues that posture.
  Symptom on fresh Bitnami PG17 deploys: `helm upgrade` reports
  "Upgrade complete" but tables are silently missing; cortex-bff /
  projector then crash on first request with `relation "bpmn_catalog"
  does not exist` / `relation "projector_cursor" does not exist`.
- Fix: hook now uses `PGUSER=postgres` + password from
  `postgresql.auth.postgresPassword` (falls back to `.auth.password`
  for the Docker-library image where POSTGRES_USER IS a superuser).
  Schema DDL is privileged; superuser is the right actor.
- Then grants runtime privileges to the app user so cortex-bff /
  engine-a / projector can INSERT/UPDATE/DELETE:
    ```sql
    GRANT USAGE ON SCHEMA public TO iagent;
    GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES ...;
    GRANT USAGE, SELECT ON ALL SEQUENCES ...;
    ALTER DEFAULT PRIVILEGES IN SCHEMA public GRANT ... TO iagent;
    ```
  `ALTER DEFAULT PRIVILEGES` covers tables created LATER by future
  schema migrations without needing to re-grant each time.
- Docker library postgres deploys are unaffected — its `POSTGRES_USER`
  is implicit superuser so grants are no-ops but harmless.

## 0.3.2 — 2026-07-01

Patch bump. Fixes a latent-since-Hop-2 schema migration gap.

### Fix

- **`db-init` helm hook now applies BOTH schemas** — bpmn_catalog AND
  the projector's answer_artifact_projection + projector_cursor +
  projector_skip_log. Previously only bpmn was applied; the projector
  template comment falsely claimed the projector "applies
  sql/create_answer_artifact_projection.sql idempotently on startup"
  but the code never did — it only READS `projector_cursor` and
  hard-fails if the row is missing. Fresh installs (including the
  work Bitnami deploy 2026-07-01) crashed with:
    - `relation "bpmn_catalog" does not exist` (cortex-bff)
    - `relation "projector_cursor" does not exist` (projector)
- Both schemas use `CREATE TABLE IF NOT EXISTS` — safe to re-run on
  every helm upgrade.
- Added `psql -v ON_ERROR_STOP=1` + `set -e` so a schema-apply
  failure fails the hook loudly instead of silently continuing.
- Projector template comment corrected to describe reality.

## 0.3.1 — 2026-07-01

Patch bump. Electric now works against Bitnami Postgres out of the box.

### Fix

- **Electric pod gets an `initContainer` that grants REPLICATION to
  the connection role.** Root cause: Bitnami's `POSTGRESQL_USERNAME`
  creates a NON-superuser role by default, so `iagent` couldn't
  create logical replication slots. Electric crashed with
  `FATAL 42501 (insufficient_privilege) permission denied to start
  WAL sender`. The official `postgres` image happens to make its
  `POSTGRES_USER` a superuser (REPLICATION implicit), so this bug
  only surfaced on Bitnami.
- Fix: `grant-replication` initContainer connects as the `postgres`
  superuser (using `POSTGRESQL_POSTGRES_PASSWORD` on Bitnami, or the
  same as the app password on the official image where user IS
  superuser) and issues `ALTER ROLE <app-user> WITH REPLICATION`.
  Idempotent — subsequent boots re-run the ALTER as a no-op.

## 0.3.0 — 2026-07-01

**Minor bump. Overlay migration required for private-registry deploys.**

Every third-party image reference now flows through the
`invincible-agent.image` helper. Single override point:
`global.imageRegistry` redirects everything (or override per-image
via `<component>.image.registry`). The `global.images.*` map (curl,
mc, postgresClient) is retired in favor of top-level `utilImages.*`
with the same registry/repository/tag shape.

### Overlay migration guide

**Before (0.2.x)**:

```yaml
global:
  images:
    curl: "artifactory.corp.example.com/curlimages/curl:latest"
    mc: "artifactory.corp.example.com/minio/mc:RELEASE.2025-08-13T08-35-41Z"
    postgresClient: "artifactory.corp.example.com/postgres:15-alpine"

# and every third-party component needed the registry baked in
postgresql:
  image:
    repository: "artifactory.corp.example.com/library/postgres"
    tag: "16"
neo4j:
  image:
    repository: "artifactory.corp.example.com/library/neo4j"
    tag: "5.26.0"
# ... etc for weaviate, fuseki, keycloak, topaz, restate, litellm,
#     electric, plus userDeployments.<name>.image (as a full string)
```

**After (0.3.0)** — one blanket override:

```yaml
global:
  imageRegistry: "artifactory.corp.example.com"

# Then EITHER clear each component's registry so it inherits global:
postgresql:
  image:
    registry: ""       # clears so global.imageRegistry wins
# ...
utilImages:
  curl:
    registry: ""
  mc:
    registry: ""
  postgresClient:
    registry: ""

# OR override selectively per component if some live elsewhere:
keycloak:
  image:
    registry: "artifactory.corp.example.com"
    repository: "keycloak/keycloak"
    tag: "latest"
```

### What was refactored

**Templates now use `invincible-agent.image` helper**:
- `infrastructure.yaml`: postgresql, neo4j, weaviate, fuseki
- `keycloak.yaml`, `litellm.yaml`, `restate.yaml`, `topaz-deployment.yaml`
- `user-deployments.yaml`: pub-tools + dag-tools brokers/code-locations
- `domain-broker.yaml`: python:slim broker (previously hardcoded)
- `jobs.yaml`: restate-init curl + db-init postgresClient hooks
- `minio-bucket-init-job.yaml`: mc hook

**values.yaml split for each component**:
- Every third-party `image:` block gets `registry:` + `repository:` +
  `tag:` fields
- `global.images.*` retired; new `utilImages.*` block at bottom of
  file with same three-field shape

**User-deployments shape change** (breaking):
- `userDeployments.<name>.image: "string"` → split into
  `userDeployments.<name>.image.{registry,repository,tag}`

### Also in this bump

- **Topaz Deployment strategy: Recreate** — architect reported every
  `helm upgrade` was leaving a stuck-in-ContainerCreating topaz pod
  with a Multi-Attach error. Root cause: RollingUpdate strategy with
  a ReadWriteOnce PVC. The new pod couldn't mount the PVC while the
  old one still held it; RollingUpdate expects overlap between old
  and new pods. Fixed by switching to `strategy.type: Recreate` —
  kills the old pod first, brief availability gap during upgrade,
  no PVC conflict. Safe because topaz is single-replica with a local
  BoltDB store; no state loss.

## 0.2.4 — 2026-07-01

Patch bump. Postgres template supports Bitnami image variant.

### Behavior

- **`postgresql.imageStyle`** toggle. Two variants:
    - `postgres` (default) — Docker library `postgres` image or
      downstream mirrors. Config via `-c` args + `POSTGRES_*` env
      vars. Data at `/var/lib/postgresql/data/pgdata`. Unchanged.
    - `bitnami` — `bitnami/postgresql` image or downstream mirrors.
      Ignores command args entirely; config via `POSTGRESQL_*` env
      vars. Data at `/bitnami/postgresql`. `wal_level=logical` +
      slot/sender bumps still applied but via
      `POSTGRESQL_WAL_LEVEL` / `POSTGRESQL_MAX_REPLICATION_SLOTS` /
      `POSTGRESQL_MAX_WAL_SENDERS`.
- Overlay example (Bitnami mirror):
    ```yaml
    postgresql:
      imageStyle: "bitnami"
      image:
        repository: "artifactory.corp.example.com/bitnami/postgresql"
        tag: "16"
      auth:
        postgresPassword: "<superuser-password>"
        username: "iagent"
        password: "<iagent-app-password>"
        database: "iagent"
    ```
- Root cause: previous chart hardcoded `-c wal_level=logical` in the
  container's `args:`, which the Docker library postgres entrypoint
  passes through to the postgres binary but Bitnami's entrypoint
  script treats as a command to `exec`, failing with
  `exec: wal_level=logical: not found`.

## 0.2.3 — 2026-07-01

Patch bump. Electric image now honors `global.imageRegistry` /
per-component `registry` overrides.

### Chart mechanics

- **Electric template refactored to use `invincible-agent.image`
  helper.** Previously the image line was a direct-string
  concatenation (`{{ .Values.electric.image.repository }}:{{ tag }}`),
  which meant `global.imageRegistry` didn't apply. Private-registry
  deploys had to bake the registry into `repository`, e.g.
  `repository: "artifactory.corp.example.com/electricsql/electric"`.
- Now uses the same helper that dagster, projector, cortex-bff,
  cortex-ui, etc. use:
    ```yaml
    # Option A: consolidate under global
    global:
      imageRegistry: "artifactory.corp.example.com"
    electric:
      image:
        registry: ""      # explicit clear so global wins

    # Option B: per-component
    electric:
      image:
        registry: "artifactory.corp.example.com"
    ```
- Default in values.yaml pins `registry: "docker.io"` explicitly so
  the shipped default still renders `docker.io/electricsql/electric:1.0.13`
  for stock deploys.

Postgres + user-deployments (pub-tools / dag-tools images) still
use the direct-string shape — a separate refactor. Their overlays
still work via the bake-into-repository pattern.

## 0.2.2 — 2026-07-01

Patch bump. Per-pod toggles for user-deployments.

### Behavior

- **User-deployment code-location and broker are now independently
  togglable.** Previously `userDeployments.<name>.enabled: true`
  always rendered both the Dagster code-location pod AND the mesh
  broker pod as a fixed pair. Some deploys want only one:
    - broker-only: URN resolution works, no local materializations
      (assets live on another Dagster instance)
    - code-location-only: assets materialize via the daemon, but the
      mesh doesn't know about them (integration testing, hidden
      internal pipeline)
  Override:
    ```yaml
    userDeployments:
      pub-tools:
        enabled: true
        codeLocation:
          enabled: false   # skip the code-location pod
        broker:
          enabled: true    # broker still runs
    ```
  Backward compat: existing overlays that don't set the per-pod
  `enabled` keep rendering both pods.

## 0.2.1 — 2026-07-01

Patch bump. Pull for private-registry deploys that need the new
`mc` image path.

### Chart mechanics

- **`mc` image consolidated under `global.images.mc`.** Follows the
  same override pattern operators already use for `global.images.curl`
  and `global.images.postgresClient`. One place to redirect utility
  images at your artifactory for private-registry deploys.
    ```yaml
    global:
      images:
        mc: "artifactory.corp.example.com/minio/mc:RELEASE.2025-08-13T08-35-41Z"
    ```
  Legacy `.Values.minioBucketInit.image` still falls back gracefully;
  no forced overlay migration.

- **`minio/mc` added to `scripts/mirror-to-artifactory.ps1`.** Private
  registries that mirror via that script now get `mc` pulled alongside
  `minio/minio`. Pinned to `RELEASE.2025-08-13T08-35-41Z` for
  reproducibility (was implicitly `:latest`).

## 0.2.0 — 2026-06-30

Minor bump. Two behavior changes worth flagging for operators; four
correctness fixes that had accumulated without a version bump.

### Behavior changes (opt-out possible but not default)

- **Per-user artifact isolation via cortex-bff Electric proxy.** The
  cortex-ui browser client no longer connects to Electric directly.
  All shape subscriptions flow through `cortex-bff /electric/shape`,
  which validates the JWT, extracts `sub`, and injects a
  server-verified `WHERE produced_for_user_id = '<sub>'` into every
  upstream Electric shape request. Each authenticated user sees only
  their own artifacts. Not access control — that's the ADR-0025 arc;
  this is under-share-by-ownership as a demo-safe interim.
  - Requires Keycloak users to have distinct `sub` values. The
    seeded `agent-user` account remains; three demo tester accounts
    (`alice`, `bob`, `carol` — passwords match usernames) added.
  - New Postgres column `produced_for_user_id TEXT` on
    `answer_artifact_projection` (regular column, populated by the
    projector on every INSERT/UPDATE). Migration is idempotent
    `ADD COLUMN IF NOT EXISTS` in
    `sql/create_answer_artifact_projection.sql`.

- **Direct Electric ingress closed.** The public
  `electric.edgy-solutions.com` ingress is removed
  (`values-sandbox.yaml: electric.ingress.enabled=false`). Exposing
  Electric directly would let a browser bypass the proxy with a
  self-supplied `where` clause. In-cluster Electric service is
  unchanged; cortex-bff reaches it via the DNS name
  `iagent-electric:3000` (env `ELECTRIC_UPSTREAM_URL`).

### Correctness fixes (were latent but not previously chart-bumped)

- **AnswerArtifact `graph_trace` now persists through Hop 1 + Hop 2.**
  The writer's Cypher MERGE was missing
  `a.graph_trace_json = $graph_trace_json`; the projector was
  hardcoded to `graph_trace = []`. Pre-Hop-3, the cortex-ui SSE
  handler shoved trace nodes directly into the canvas store, so the
  Detailed-HUD's Subject Graph card rendered even though the
  substrate path was broken. Hop 3 cut the SSE handler off and made
  Electric sole-source; the card silently disappeared. Both halves
  fixed; the card renders again for Engine W routes.

- **Engine W sources_collected survives Restate replay.** The
  smolagent's `sources_collected` was a closure variable mutated
  inside `ctx.run("run-smolagent", ...)`. On journal replay, cached
  ctx.run result returned without re-executing the function; closure
  mutations didn't replay; the response ended up with `sources: []`.
  Fixed by returning `{agent_response, sources}` from run_smolagent
  as a single dict that Restate journal-captures.

- **Engine W's BAML editor no longer narrates figure availability.**
  Rules 3+4 added to `FormatKnowledgeResponse` explicitly forbid
  paraphrasing "available via structural panel links" / "not
  rendered inline" / "accessed through the source system." Figure
  placement is the renderer's job, not the LLM's.

- **cortex-bff `/electric/shape` proxy** — strips client-supplied
  `where`, injects verified user_id, forwards Electric protocol
  headers (`electric-handle`, `electric-offset`, `electric-up-to-date`,
  `electric-schema`, `electric-cursor`) via CORS
  `expose_headers` so ShapeStream's incremental sync works.

### Chart mechanics

- `appVersion` updated to `2026.06.30` (previously `"0.1.1"`, which
  was stale and caused the projector template's default tag fallback
  to point at a non-existent GHCR tag when `projector.image.tag` was
  empty; that's fixed independently in `values.yaml` where the
  projector now pins `tag: "latest"` explicitly).

## 0.1.32 through 0.1.41 — pre-per-user-isolation

See git log; no CHANGELOG was maintained in this range. Highlights:

- 0.1.41 — LiteLLM env / envFromSecrets / envFromConfigMaps
- 0.1.40 — LiteLLM api_key on every model_list entry
- 0.1.39 and earlier — LiteLLM chart, doc-tools code-location,
  DataHub sensor, Restate service, etc. Bumps came in bursts;
  not every substantive change bumped.
