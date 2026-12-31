# One manuals action with an aspect: the registration lines

Status: **draft, for perf to measure in stages. Nothing here is applied.** Lane 74, 2026-12-25.
Base: `master` at `5f61d6987`. Design: the explain-and-graph one-action page, ruled M1(a) and
M2 to M7 on 2026-12-22.

This page holds the exact lines that change when two actions become one action with an
`aspect` argument. The two actions are `mesh:explain` (engine-docs) and `mesh:queryKnowledgeGraph`
(engine E). This PR changes no code. The lines are quoted old → new, so that perf can build the
changed arm from them and the build can apply them as written once page B steps 0 to 4 land.

The name `mesh:readManuals` and the output class `mesh:ManualAnswer` are **provisional**.
Neither is used on master today. Both still need the registry checks before the build (§7).

## 1. What the classifier sees, before and after

| subject the question names | candidates today | candidates after |
| --- | --- | --- |
| a procedure (WorkInstruction, ProcedureStep, ProcedureDataModule) | 2: `queryKnowledgeGraph` by class chain, `explain` by the universal referent | 1: `readManuals` by the universal referent |
| any other subject | 1: `explain` by the universal referent | 1: `readManuals` |

The classifier picks the action only. The aspect is chosen afterwards by the slot filler, and
a missing aspect gets the ask that names the six choices (ruled). This is why the action
choice and the aspect choice are measured at separate stages (§6).

## 2. Engine E: three registrations become one

**File:** `agent_fleet/neo4j_expert/main.py`.

**Old:** lines 71–259. These are the three `register_engine_to_mesh` calls for
`mesh:queryKnowledgeGraph` and their comment blocks:

| lines | name | input_uri |
| --- | --- | --- |
| 78–127 | `engine_e_neo4j_expert` | `…/maintenance/MaintenanceReferenceOntology/WorkInstruction` |
| 144–195 | the ProcedureStep registration | `…ProcedureStep` |
| 218–259 | `engine_e_neo4j_expert_procedure_data_module` | `http://edgy-solutions.com/ontology/mil#ProcedureDataModule` |

All three calls carry one shared description, quoted in full here because it is removed:

> Knowledge graph expert for the maintenance manuals. Answers what a procedure contains or
> tells you to do: its steps, tools, warnings and figures, and questions of the form 'how do
> I …', 'how to …' and 'walk me through …' a maintenance task. Runs a smolagents CodeAgent over
> Neo4j (execute_cypher, get_graph_schema, search_manual_text) with Restate-durable execution
> and mem0 long-term memory.

The resolveInstance registrations at lines 260–366 are **not touched**.

**New:** one call, put where line 71 is now.

```python
    # ONE ACTION, SIX ASPECTS (the one-action design, ruled M1(a), M2-M7 2026-12-22).
    # Replaces mesh:queryKnowledgeGraph (three rows, one per procedure class) and
    # mesh:explain (engine-docs). It is admitted for a subject of any class by the
    # universal referent on `subject` (LEG 3), as explain is admitted today, so this
    # call needs no row per class. The asker names the aspect; a question that names
    # none gets the ask with the six choices and no default.
    register_engine_to_mesh(
        mint=engine_mint(client_id="iagent-engine-e", secret_env="ENGINE_E_CLIENT_SECRET"),
        name="engine_e_read_manuals",
        description=(
            "Answers from the reviewed manuals and write-ups, about a subject of any "
            "class, in the one aspect the asker names: what it means, how it differs "
            "from a second term, the steps a procedure gives, the tools it needs, the "
            "warnings it carries, or what it contains. The writing is carried whole, "
            "reviewed pieces first and unreviewed pieces marked. NOT for computing a "
            "figure, retrieving a record, or reporting current state: those are "
            "answered from data, and this returns prose. Returns nothing and says so "
            "when nothing covers what was asked."
        ),
        verb="mesh:readManuals",
        capability="knowledge-lookup",
        input_uri="http://invincible-agent/mesh#DocPage",
        output_uri="http://invincible-agent/mesh#ManualAnswer",
        verb_synonyms=[
            # The ruled phrasings, one group per aspect. No phrase appears in two
            # groups, and "what is" and "explain" appear in none (ruled).
            "what does it mean", "meaning of", "definition of",            # meaning
            "difference between", "how does it differ from",               # difference
            "how do I", "how to", "walk me through", "steps for",          # steps
            "what tools", "what do I need for",                            # tools
            "what warnings", "what should I watch out for",                # warnings
            "what does it contain", "what is in",                          # contents
            # The subject words, carried over from the three engine E rows. These
            # name things, not aspects.
            "procedure", "work instruction", "maintenance procedure",
            "maintenance steps", "data module", "procedure data module",
            "S1000D", "TM procedure", "install procedure",
            "removal and installation", "removal installation",
            "diagram", "schematic", "figure",
            "rotor assembly", "equipment", "assembly",
        ],
        verb_anti_synonyms=["compute", "calculate", "current value", "how many",
                            "how much", "status of", "latest"],
        endpoint_url=os.getenv(
            "ENGINE_E_READ_MANUALS_URL",
            "http://iagent-engine-e:8086/read_manuals",
        ),
        owner_persona="AUDITOR",
        domains=DECISION_D1,   # see §7 D1: not decided on this page
        cost_class="slow",
        slots=manuals_slots.slots_for("read_manuals"),
    )
```

These synonyms of the old rows are **not** carried over. A synonym row in the measurement
should show each drop.

| dropped | why |
| --- | --- |
| "query graph", "graph lookup", "cypher query", "find in graph", "knowledge graph search" | They name the mechanism that M5 retires: the six fixed walks replace model-written Cypher. |
| "explain", "what is the work instruction" | They carry "explain" or "what is", which are ruled to sit under no aspect. |
| "describe procedure", "find procedure", "tell me about procedure", "look up procedure", "show me the diagram" | These are verbs of asking that name no aspect. Kept, they would give the action a match that the aspect ask then has to undo. |
| "steps to install", "data module covers" | Each is an aspect phrasing (steps, contents) that is not in the ruled list. Adding one belongs to the ruled list, not to this page. |

The third row's "how do I" is kept, in the steps group.

## 3. Slots: a new declaration source for engine E

**New file:** `agent_fleet/neo4j_expert/manuals_slots.py`. It moves from
`agent_fleet/docs_agent/slots.py`, keeping that file's comments on the universal referent.

```python
Aspect = Literal["meaning", "difference", "steps", "tools", "warnings", "contents"]

REFERENTS: Dict[str, str] = {
    "subject": "http://invincible-agent/mesh#Thing",
    "other": "http://invincible-agent/mesh#Thing",
}

def read_manuals_handler(subject: str, aspect: Aspect,
                         other: Optional[str] = None) -> Dict[str, Any]:
    """Declaration source only. `difference` with no `other` asks for the second term (M4)."""
    raise NotImplementedError("declaration source only")

def slots_for(fn: str) -> List[dict]:
    if fn != "read_manuals":
        raise KeyError(f"engine E declares slots for one action; {fn!r} is not it")
    return derive_slots(read_manuals_handler, handles=HANDLE_SLOTS,
                        ceremony="read_manuals" in CEREMONY_VERBS, referents=REFERENTS)
```

`derive_slots` turns the `Literal` into an enum slot whose values are the six names. The slot
is required because it has no default, so its absence leads to the ask. `other` has a default
of `None`, so it is not required. The rule that `difference` asks for `other` belongs to the
handler and the disposition, not to the slot list.

## 4. Engine-docs: the explain row goes

**File:** `agent_fleet/docs_agent/main.py`. **Old:** lines 95–137, the single `VERBS` row
(`"fn": "explain"`, `"verb": "mesh:explain"`, input `mesh:DocPage`, output
`DocExplanation`). **New:** the row is deleted. `VERBS` is then empty, so the registration
loop (lines 217–262) registers nothing.

Retiring the engine itself (chart values, image, Keycloak client) is a **chart change**. That
asks Chris separately and is not in this slice. Until it happens, engine-docs runs and offers
no action.

`agent_fleet/docs_agent/slots.py` is deleted because §3 replaces it.

## 5. Engine O: the universal-referent line in the classifier prompt

This is the change that is easiest to miss. It is the one line here that is prompt text, not
registry data.

**File:** `agent_fleet/ontology_service/main.py`, the `_compat == "universal"` branch.

**Old:** lines 8137–8142.

```python
                f"takes a subject of any class as its topic when the question asks what a term "
                f"or concept means, or how two terms or concepts differ. It answers only from "
                f"reviewed write-ups, and says so when none covers the subject. NOT for what a "
                f"procedure contains or tells you to do, a what-if "
                f"question, comparing figures or values, or finding which document covers something"
```

Left as it is, this line tells the classifier that the merged action is **not** for what a
procedure contains. Every procedure question would then be declined for the one action that
now answers it.

**New:**

```python
                f"takes a subject of any class as its topic, and answers from reviewed manuals "
                f"and write-ups in the aspect the question names: what it means, how it differs "
                f"from a second term, or the steps, tools, warnings or contents a procedure "
                f"gives. It says so when nothing covers the subject. NOT for a what-if "
                f"question, comparing figures or values, or finding which document covers something"
```

The comment above it (lines 8120–8135) is rewritten to match. Today it names `mesh:explain`
as "the one verb this reaches", and after this change that is `mesh:readManuals`.

## 6. What perf measures, by stage (RULED 12-06)

Every stage runs the unchanged prompt as an arm, uses real BAML, and stays inside its own
300-call budget.

1. **Stage 1, the action pick alone.** The changed arm uses §2's registration row and §5's line.
   The unchanged arm uses master's three engine E rows and the explain row. Run #830's problem
   question five times, at most 60 calls. The changed arm passes when all five runs pick
   `readManuals`. The unchanged arm's pick, which is one of the two old actions, is recorded
   beside each run.
2. **Stage 2, the aspect fill (`FillVerbSlots`) on about ten neighbours, at most 200 calls.**
   The neighbours include:
   - one question per aspect;
   - a "what is X" row and an "explain X" row, each expecting the ask with six choices;
   - a `difference` row with no second term, expecting the ask for `other`;
   - a figure or diagram row (D3).

   Under the step-5 rule, a row passes only if the action and the aspect are both right under
   all four settings on D.
3. **Stage 3, on Chris's word only.** Replay only the changed call over
   `tests/eval/question_sets/baseline-563.yaml`. This needs the relabelled sets (§8).

## 7. Decisions this page does not make

- **D1, domains.**
  - explain is `[]` (every caller). Its comment says that is right only while the corpus is
    about the system, and that a domain-sensitive page calls for a per-page gate.
  - Engine E is `["MAINTENANCE", "MANUFACTURING"]`.
  - Merging the two as `[]` would widen manual content to every caller. Taking engine E's
    list would remove the docs answers from DOCS callers.
  - **Proposed:** `["MAINTENANCE", "MANUFACTURING", "DOCS"]`, with the per-source filter in the
    handler (manual pieces need the caller's MAINTENANCE or MANUFACTURING grant) as a
    precondition of the build. This is the content gate this system exists for.
  - This is the architect's call.
- **D2, the name.** The provisional names `mesh:readManuals` and `mesh:ManualAnswer` need two
  checks: the prefix registries and the compact-verb seal (`tests/test_every_registered_verb_is_compact.py`).
  `mesh:ManualAnswer` is declared in page B's ontology step, not here.
- **D3, figures.** The old description promised figures. The six aspects do not name one.
  "show me the diagram" is either `contents`, or it has no action and is logged (M5). Stage 2
  carries one such row so the answer comes from measurement.
- **D4, the phrasings do not reach the filler.** `_slot_spec`
  (`agent_fleet/ontology_service/main.py:5511`) renders a slot's name, type, REQUIRED, "one of:
  <values>", the referent and the default. A per-value phrasing has nowhere to go, so the
  aspect fill reads the six value names alone. Stage 2 measures exactly that. If it fails, the
  remedy is a `_slot_spec` rendering change, which is its own code slice with its own three
  stages.
- **D5, the input class.** `input_uri` keeps explain's `mesh:DocPage`, so admission works the
  same way it does today (LEG 3). Moving it to `mesh:Thing` is not part of this slice.

## 8. Riders: no behaviour, same PR as the build

Outside `docs/`, 65 tracked files name one of the two actions, and 31 files do under `docs/`
(`git grep` at `5f61d6987`). The ones that must move with the build are these.

**Generated**
- `policy/generated/capabilities.openddil.yaml` lines 167 and 299. Re-run
  `scripts/generate_capability_file.py` right before `git add`.

**Eval sets (relabelled under M6)**
- `tests/eval/question_sets/baseline-563.yaml` (233 occurrences).
- `tests/eval/question_sets/maintenance_manufacturing.yaml` (3).
- `tests/routing/fixtures/the_28_routes.yaml` (82).

**Seals and tests that name a verb**
- `tests/docs/test_every_registered_verb_has_a_page.py` (lines 108, 143, 177).
- `tests/docs/test_explain_is_dispatched_as_the_asker.py`.
- `tests/docs/test_the_docs_subject_pool_binds_the_page.py`.
- `tests/routing/test_the_pool_reaches_the_universal_referent.py`.
- `tests/routing/test_a_universal_verb_is_not_said_to_operate_on_its_input.py`. It reads §5's
  line.
- The routing tests in the `git grep` census.
- The co-offered seal `tests/routing/test_co_offered_actions_share_no_phrasing.py` has no rows
  for either action today. It gains a row for `readManuals`' per-aspect groups.

**Docstrings and comments**
- `agent_fleet/mesh_registrar/main.py` lines 188–189, 415 and 476. Line 476 is the
  `_derive_provider` example.
- The `mesh:explain` comments in `agent_fleet/ontology_service/main.py` (13 lines).
- `src/iagent/direct_dispatch.py` lines 704 and 710.
- The comments in `setup/ontologies/*.ttl` that name either verb.

**What the change does not need**
- Aliases. The PR retires both names with no alias (ruled).
- A registrar change. The registrar stores what the engines send.
