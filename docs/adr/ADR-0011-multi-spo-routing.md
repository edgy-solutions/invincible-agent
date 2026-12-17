# ADR-0011 — Multi-SPO routing in NL (design exploration)

**Status:** Proposed. Three revisions are appended at the end: [the revisit](#revision-2026-12-05-the-revisit) of 2026-12-05, [dependent parts](#revision-2026-12-07-dependent-parts-are-follow-on-actions-offered-by-the-graph) of 2026-12-07, and [path-finding](#revision-2026-12-13-path-finding-returns-as-an-sdk-method-bound-to-a-person) of 2026-12-13. All were drafted by lane/74 at the architect's order. The Status stays Proposed until Chris approves.
**On hold:** the 2026-12-05 revision's two prompts were rerun (v2) and read on 2026-12-06. The rerun bundled five fixes, so it could not say which one did what. The architect ruled that the next attempt is the smallest change to today's two routing functions, tested one change at a time. The 2026-12-07 revision records where that stands.
**Date:** 2026-05-30 (revised 2026-12-05, 2026-12-07 and 2026-12-13)
**Deciders:** Platform team
**Related:**
  - [ADR-0004](ADR-0004-predicate-graph-routing.md) — the predicate
    graph already supports multi-hop traversal via `/find_path`; this
    ADR considers how an NL query maps to one.
  - [ADR-0009](ADR-0009-sunset-classification-axes.md) — single-SPO
    routing (Step F'.6) is the foundation this builds on.
  - [ADR-0008](ADR-0008-routing-fallback-policy.md) — the fallback
    policy will need a `"path_break"` reason if multi-SPO lands.

## Context

ADR-0009 Step F'.6 handles **single-SPO** routing well: NL → Weaviate
hybrid → one predicate → one engine call. The supervisor's
`DecomposeQuery` adds **parallel decomposition** — break a query into
N independent subtasks, fan them out, fan in the results.

What neither of those handle is **chained SPOs** — a single NL query
that implies a sequence where step N's output becomes step N+1's
input. Three shapes of multi-SPO query are worth distinguishing:

1. **Parallel independent SPOs** — *"Diagnose the vibration on turbine
   3 **and** list the safety procedures for the maintenance bay."*
   Two SPOs, no data dependency. `DecomposeQuery` already covers
   this.

2. **Sequential, data-dependent** — *"Diagnose the vibration on
   turbine 3 **and then** look up safety procedures for the failed
   component."* Step 2's input mentions something step 1 produces
   (`FaultReport.failed_component`). The supervisor must execute
   step 1 first, extract the field, then route step 2. Today: not
   handled at the supervisor layer.

3. **Discovery-driven** — *"Help me fix the vibration on turbine 3."*
   The user names an end state and an observation; the system has to
   figure out the chain (diagnose → identify part → look up procedure
   → maybe order part). Requires graph traversal from observation
   to artifact. Today: not handled at all.

The capability to traverse multi-hop predicate paths already exists in
Engine O — [`/find_path`](../../agent_fleet/ontology_service/main.py)
takes `(start_uri, end_uri, max_hops, cost_class_filter,
exclude_human_approval)` and returns a chain. Nothing currently calls
it; we built the substrate but the consumer side is empty.

This ADR is a **decision-deferred design exploration**, not an
implementation commitment. The user direction is to focus on testing
what we have (single-SPO + parallel decomposition) before scaling
complexity. The job here is to capture the design space legibly so
the future decision is informed instead of relitigated.

## Decision

**Decision deferred.** The current single-SPO + parallel-fan-out path
covers a substantial fraction of real queries; we want operational
data on it before deciding whether multi-SPO routing earns its
complexity. This ADR documents the design space and pre-commits to
the *shape* of the eventual decision, not the answer.

When we revisit, the question on the table will be:

> **Where does multi-SPO chain awareness live, and which subset of
> the three flavors above is worth building for?**

Pre-committed framing:

- **Intra-domain chains stay in engines.** Engine E's smolagents loop
  already chains `get_graph_schema → execute_cypher →
  search_manual_text`. That's multi-step within one engine on one
  domain's knowledge. The registry sees the *outer* verb
  (`mesh:queryKnowledgeGraph`); internal tool composition is the
  engine's business. No supervisor change is contemplated for this.
- **Cross-engine chains, if we build them, route through `/find_path`.**
  The supervisor — not an LLM, not a hand-coded plan — uses the
  predicate graph to find the chain. Same deterministic-routing
  posture as ADR-0009 Step F'.6.
- **NL → (start_uri, end_uri) resolution is the new piece.** Either
  in Engine O (new endpoint) or in the supervisor (post-process
  `ExtractIntent.entity_refs` through `/resolve`). Open question
  below.

## Design space — where multi-SPO awareness can live

| Layer | What it does | Strengths | Weaknesses |
|---|---|---|---|
| **Inside engines** (smolagents tool loop) | Engine composes tool calls internally; the registry sees only the outer verb | Already works; LLM has full context; no supervisor changes; engine team owns its own composition | Cross-engine chains impossible (Engine A can't call Engine E via a tool); engine-internal composition is opaque to the predicate graph |
| **Supervisor via extended `DecomposeQuery`** | LLM splits into chained subtasks with data-dependency annotations | Familiar; fan-out already exists | LLM has to invent verb assignments without seeing the graph; re-introduces the constraint-loss risk we fixed in ADR-0009 Step F'.6 |
| **Supervisor via `/find_path`** | Graph traversal from start_uri to end_uri | Deterministic; uses the registry as source of truth; substrate already exists | Requires NL → (start, end) resolver; per-step `sub_query` synthesis is its own design question |
| **Engine O extended with `/route_path`** | LLM identifies start/end entity hints, supervisor calls `/find_path` | Bridges NL and graph; constrained by what's registered | One more LLM endpoint to maintain; depends on `/resolve` quality |

The honest verdict the deferral is built on: **engines already
handle intra-domain chains; cross-engine chains are real but
unmeasured.** Building cross-engine chain routing before we know how
often it matters is the kind of speculative complexity ADR-0009 just
finished cleaning up. Wait for the signal.

## Sketch of an implementation (for when we decide)

This is the shape the ADR pre-commits to *if* we build cross-engine
multi-SPO. Captured here so the future code change has a clear
starting point instead of a blank page.

1. **`ExtractIntent` keeps its current `{mode, entity_refs}` output.**
   No new fields. Multi-SPO awareness is added downstream, not in
   the intent extractor.

2. **New supervisor helper `_resolve_predicate_path`**:
   - Call `/resolve` for each `entity_ref` in parallel.
   - If ≥ 2 entities resolve to ontology URIs, attempt
     `/find_path(start_uri=…, end_uri=…)`.
   - If `/find_path` returns a chain, execute it step-by-step.
   - If `/find_path` returns no path OR only 1 entity resolved, fall
     back to single-hop `/search_predicates` (existing F'.6 behavior).

3. **NL → (start, end) disambiguation**:
   - Heuristic first: the entity_ref that anchors the *observation*
     (Symptom, Dataset, Document) is the start; the one that names
     the *desired artifact* (SafetyDocument, FaultReport, Procedure)
     is the end. Built from URI-type metadata on the resolved
     OntologyClass nodes.
   - If the heuristic is ambiguous, ask the LLM to pick — constrained
     by the resolved URIs. New BAML function: `PickPathEndpoints`.

4. **Per-step `sub_query` synthesis**:
   - Template-first: `"{verb} applied to {previous_step.output} for
     {original_user_query}"`. Cheap, deterministic, lossy.
   - LLM-second only if the template doesn't produce good results
     in practice. New BAML function: `SynthesizeStepQuery`.
   - Don't build both at once; ship the template, measure quality,
     escalate to LLM only if needed.

5. **Chain-break fallback (ADR-0008 extension)**:
   - If step K of an N-step chain returns FAILED, the supervisor
     escalates to Engine A with `fallback_reason="path_break"`,
     `fallback_step=K`, `partial_results=[results_0..K-1]`,
     `intended_path=[step descriptions]`.
   - Engine A's prompt preamble grows a third branch: "you are
     completing a partially-failed multi-step chain; here's what's
     been gathered so far."

6. **New Dagster op `execute_chain`** alongside the existing
   `execute_subtask`. The supervisor picks one based on
   `_resolve_predicate_path`'s return: single-hop → `execute_subtask`
   (existing); multi-hop → `execute_chain` (new).

7. **Telemetry**:
   - `predicate_chain_executed_total{hops="N"}` counter.
   - `predicate_chain_break_total{step="K", reason=…}` counter.
   - Same structured-log pattern ADR-0008 uses.

## Consequences (of deferring)

**Wins of waiting:**

- Operational data on single-SPO + parallel decomposition tells us
  which multi-SPO flavor (sequential vs discovery) actually shows up.
  Maybe one of them dominates and the other can be skipped.
- The ADR-0008 fallback already catches multi-SPO queries that
  single-SPO can't handle — they route to Engine A as generalist
  and get a useful (if uncertain) answer. So the failure mode of
  "we don't have multi-SPO" is "the user gets a generalist response"
  rather than a hard error.
- Avoids the trap of building chain routing on speculation and
  having to retrofit it once real queries inform the design.

**Costs of waiting:**

- Sequential multi-SPO queries today get either decomposed into
  parallel (DecomposeQuery may try to fan-out a query that needs
  threading, producing worse results) or fall through to Engine A
  as generalist (which the smolagents loop can sometimes handle
  internally if the tools are right). Neither is great; both are
  acceptable v1 behavior.
- The empty consumer side of `/find_path` is technical debt — code
  that exists but is dead. Tolerable as long as the ADR documents
  the intent.

## Alternatives considered

- **Build chain routing now, pre-empt the demand.** Rejected per the
  deferred-decision posture. Build for what we've measured, not what
  we predict.
- **Push everything to engine-internal smolagents loops.** Rejected
  as a *complete* answer because cross-engine chains genuinely can't
  happen at the engine level — Engine A can't call Engine E via a
  tool. But this is the right answer for intra-domain chains, and
  it's the v1 fallback (Engine A as generalist absorbs what it can).
- **Use `DecomposeQuery` for chained subtasks too — add data-dependency
  annotations to its output.** Rejected as an architectural choice
  because it pushes graph-traversal semantics into an LLM call.
  ADR-0009 Step F'.6 just argued that an embedding model does the
  matching job; the same logic says graph traversal should use the
  graph (`/find_path`), not an LLM.
- **Always try `/find_path` first** (and fall back to single-hop on
  no path) **vs only when ExtractIntent flags a multi-step query**.
  No decision needed for the deferral, but flagged as the load-bearing
  choice when we revisit.

## Open questions to settle when we revisit

1. **Where does the (start_uri, end_uri) picker live?** Engine O with
   a new endpoint vs. supervisor post-processing of `entity_refs`.
2. **Should the supervisor *always* try `/find_path` first** or only
   when an LLM hint says multi-step? The first wastes a Cypher call
   per query; the second adds an LLM-judgment failure mode.
3. **Per-step `sub_query` — template or LLM?** Template is simpler;
   LLM is more natural. Likely a measurement-driven choice.
4. **Chain partial-success policy** — fallback after K successful
   steps vs. hard-fail vs. per-step retries.
5. **Are entity-driven chains common enough in practice** to justify
   the design? The whole reason for deferring is to gather this data.

## Indicators for revisiting

- **Real user queries** that consistently fail single-SPO routing and
  trip ADR-0008's `low_confidence` fallback because they're shaped
  as chains. If `predicate_fallback_total{reason="low_confidence"}`
  has a strong chain-shape signal in the captured query text, that's
  the call to build this.
- **Engine A as generalist starts dominating** specifically on
  multi-noun queries. Same signal, different angle.
- **`/find_path` gets called by something** (a workflow author, a
  manual operator tool, a future ADR's component) — once it has a
  consumer, the question of "should it also serve NL routing"
  becomes natural to revisit.
- **A user-facing requirement explicitly asks for chained reasoning
  visibility** (e.g., "show me the diagnostic chain"). At that point
  the chain becomes a feature, not just a routing optimization.
- **Engine inter-domain coupling becomes operationally common** (one
  engine wants to feed another) — that's the cross-engine chain case
  asking to be promoted to a first-class supervisor capability.

## Non-goals for this ADR

- **Specifying the BAML signature** for any of the speculative
  endpoints (`PickPathEndpoints`, `SynthesizeStepQuery`,
  `/route_path`). Premature; locks in choices before measurement.
- **Picking the chain-execution Dagster topology**. The "new op
  `execute_chain`" framing above is a sketch, not a commitment —
  could be a different shape (e.g. a single op that iterates
  internally).
- **Capturing intra-engine tool composition rules.** Engines own
  that; the registry sees only the outer verb. Not this ADR's
  business.

## Revision 2026-12-05: the revisit

*Proposed. This is the revisit the Decision section above anticipated, not a departure from it. Where this section and the body above differ, this section wins, once approved.*

### Why now: an indicator fired

The first indicator above ("real user queries that consistently fail single-SPO routing … because they're shaped as chains") has now been measured. The measurement also showed that this ADR's starting assumption was wrong.

**Planning never delivered a second half.** In the two-part run of 2026-12-04, read from engine O's routing log, every run of a whole two-part question (9 of 9) routed one verb only: the first half's. It happened in two ways:

- **One task (7 of 9).** The planner (`DecomposeQuery`, run by `create_task_plan`) kept the question as one task, whose wording named both halves. Routing picked one verb, the first half's.
- **Two tasks, each reset (2 of 9).** The planner did split the question, but engine O's `/plan` reset each task to the whole question. So both tasks routed to the first half's verb.

So shape 1 in the Context ("`DecomposeQuery` already covers this") did not hold for these questions. Repairing the reset alone would fix the second way only. The planner itself does not reliably split. (This was read from routing only. Whether a card covered the second half anyway was not read.)

### What this revision retires from the body above

- **Context, shape 1:** "`DecomposeQuery` already covers this." Measured as not true (above).
- **Decision:** "Decision deferred." It is replaced by the three decisions below. The pre-committed framing stands. Intra-domain chains stay in engines, and cross-engine chains route through `/find_path`.
- **Sketch, step 1:** "`ExtractIntent` … No new fields. Multi-SPO awareness is added downstream." The split into parts now comes from a model stage that reads the question (below), not from `ExtractIntent`.
- **Sketch, steps 2–3:** pairing up resolved `entity_refs` as path endpoints, and the observation-versus-artifact heuristic. Both ends of a path now come from declarations (below), not from entities heard in the question.
- **Alternatives, "Always try `/find_path` first … vs only when ExtractIntent flags a multi-step query":** decided as "only when flagged", with the flag set by the parts stage, not by `ExtractIntent`.

### Decision: the parts of a question

A question is split into at most three **parts**, each in the person's own words. Each part is then routed on its own to one (subject, action) pair. The pair is chosen from the actions the graph allows for that subject: one model call to split and shortlist subjects, and one to pair each part with an action. The planner's split is not used for routing. `IAGENT_ROUTING_SKIP_PLAN` (#679) is the switch that takes it out; it defaults to today's behaviour.

- **Independent parts** are routed separately and shown side by side, one card per part in the order asked.
  - Each part is gated on its own, as the person. One part can be refused while the other is answered, and the refused part shows its own refusal card in its place.
- **Parts sharing a subject** ("what has failed on CSI-5001, and where is that part used") are independent parts. They are not a chain.
  - A word that points back to something the person named ("that part", "its budget") is not a dependency. The subject is resolved once, as the person, and both parts take it.
  - A control both parts take is shown once, above the cards. That is only when both actions declare a slot of the same kind and the same value was heard.
  - When one action answers every part about the same subject, the parts collapse into one. Two parts that pair the same subject with the same verb also collapse into one.
- **Dependent parts** keep `/find_path` as the rule (next section).

### Decision: dependent parts go through `/find_path`

A part may be about an earlier part's **answer** ("which parts does PCN26-184 affect, and where is each of those parts used"). The parts stage marks such a part, and **the mark is a hint only**. It triggers a graph check through `/find_path`, and the graph decides whether a chain exists and what it is. Neither model call decides the chain.

1. **The ends of the path come from declarations, with no model call.**
   - The start is K, the class that a dimension of the earlier part's output refers to.
   - That needs output classes to declare `grain` and `refers_to`, in the terms of the finance data contract. **That declaration still has to be added** (Open question 8). Nothing in the tree declares `refers_to` today.
   - K is never a personal-data column. Grouping already follows the same rule (`agent_fleet/finance_agent/grouping.py`, #682).
   - The end is the output class of the later part's chosen action.
   - An output that declares no class-valued dimension has no K. Then there is no check, and rule 3 applies.
2. **A path is found.** The graph's chain runs, whether or not it uses the verb the pairing stage chose.
   - A one-step chain is **for each** (next section).
   - The longest chain that may run is an open question (below). Until it is settled, a longer chain is shown on a card naming its steps, and it is not run.
3. **No path is found.**
   - If the later part's own words name a subject that resolves, it runs on its own, side by side.
   - Otherwise the part is answered with a card. The card says what the part needed, and that no allowed chain takes it. The card is not a guess.
4. **Every step is gated as the person.**
   - `/find_path` searches the whole graph. It filters on cost class and human approval only, not on person or domain.
   - So each step it returns is checked against the person's own allowed actions before it runs. A step the person may not take is never run.
   - **A path with any step the person may not take is handled exactly as no path:** rule 3, with its fallback and the same card. The answer never shows the person whether there is a path they may not take.
   - A later step sees only the earlier step's rows, which were already gated.
   - **The known gap in checking after the search.** `/find_path` returns one path (fewest hops, then lowest latency). So a check after the search can refuse an answer the person is entitled to by another path. Option (b) of Open question 7 has neither problem.
   - **Before step 4 of the order of work:** the gating manifest (`docs/architecture/endpoint_gating_manifest.yaml`) lists `/find_path` as `ungated_by_accident`, with no identity, no gate and no domain filter. That row must be settled first.
5. **`/find_path` is called only when a part is marked.** That answers Open question 2.
   - A missed mark means the part is routed on its own words.
   - A wrong mark costs one graph lookup, and no longer costs an answer.

### Decision, new: combining results

**Code decides which combinations are valid,** from the chosen actions' declared outputs, with no model call:

| combination | valid when | what code does |
| --- | --- | --- |
| side by side | always | one card per part, in the order asked |
| for each | `/find_path` found a one-step chain from K, the class that a dimension of the earlier output's `grain` refers to. That step's action takes K either as its subject (its `input_uri` is K or a superclass of K) or as a slot's referent | asks the later part once per distinct K among the earlier rows, up to a cap, and nests each answer under its row |
| one time axis | both outputs declare the same period (`period`, with its `calendar`) | one chart with one shared period axis. Each series keeps its own unit and axis. Nothing is added across series |

**The combination follows from the graph check, not from a model's pick.**
- If a part is marked and a chain is found, the combination is for each.
- Otherwise it is side by side.
- One time axis is offered only where the declarations allow it.
- The model is not asked to choose a combination. In the replay, the model's own choice of combination added misses and nothing else.

**Rules for every combined answer:**
- **Code combines, and the model never computes.** Every figure on the canvas is one an action returned, or the result of a named, tested combination in code. Any sentence written about the canvas may only quote figures already on it.
- **The cap.** It comes from the action, with a default of 10. The canvas says "10 of 34 shown"; it never drops rows silently.
- **Errors and refusals.** A failure on one row shows on that row and does not fail the others. A row that times out is cancelled, not left running. Each card keeps its own provenance and "as of", and a combined card shows both.
- **An undeclared output is shown side by side only.** That is the safe default.
- **Arithmetic across parts comes later.** That covers a sum over a for-each, or a difference or ratio of two aligned series. It is allowed only where a measure is declared additive over the dimension and the units match. The model can choose such a function and never performs it.

### Where the evidence stands

The decisions above are about where each choice is made. They do not adopt the two prompts. The overnight replay of 2026-12-05, which ran the prompts against today's routing on recorded inputs, says the prompts are not ready to switch on:

- **One-part questions:** the right verb in 244 of 270 runs, against today's 259.
  - The gap is two questions whose misses repeat in every round. On the other 28 questions it was 244 of 252, against 241 of 252.
- **Two-part questions, fully right:**

  | question | runs fully right |
  | --- | --- |
  | A | 22 of 27 |
  | B | 1 of 27 (a wrong "needs" mark. Under the graph check it costs a lookup rather than the answer, but that is not measured) |
  | C | 10 of 27 under the packet's former rule, which the graph check replaces (5 as first scored). Nothing has been measured under the `/find_path` rule |

- **Model time:** about twice today's (median 23.2 s against 10.7 s). The planner was in neither arm, so what removing it saves is not measured.

The prompts stay behind a setting that is off by default. They are switched on only after a replay of their fixes matches today's routing on one-part questions.

### Open questions, revised

1. ~~Where does the (start_uri, end_uri) picker live?~~ Settled: in code, from output-class declarations. There is no new endpoint and no model call.
2. ~~Always try `/find_path` first?~~ Settled: only when a part is marked.
3. **Per-step `sub_query`.**
   - For a one-step for-each, nothing is synthesised. The later part's own words are its query, and code fills its subject or slot with each K.
   - For a longer chain, this is still open.
4. **Chain partial success.**
   - Settled for for-each: a failure stays on its row, and a row that times out is cancelled.
   - For a longer chain, still open. This includes whether the `path_break` fallback in the Sketch's step 5 stands.
5. ~~Are entity-driven chains common enough?~~ Answered for chains that come from two-part questions. Discovery-driven chains (shape 3) are still unmeasured and remain out of scope.
6. **New: the longest chain that may run** (`max_hops` for this use). Until it is set, only one step runs.
7. **New: where the person gate on a chain lives.**
   - (a) A check per returned step against the person's allowed actions. It can refuse an answer the person is entitled to by another path (rule 4).
   - (b) `/find_path` takes the person and filters as it searches. It avoids that gap and never searches steps the person may not take.
   - Either way, the gating manifest's ungated `/find_path` row is settled before step 4 of the order of work.
8. **New: the valid-combination table is provisional** until output classes declare `grain`, `refers_to`, `period` and units. The table is then derived from those declarations and is no longer hand-written.

### Order of work, each step measured before the next

1. Planning can be switched off (#679, merged; off is not the default).
2. The two prompts, behind a setting that is off by default. Their fixes are replayed first.
3. Side by side, with shared controls.
4. The row-key declaration, and for each through `/find_path`. First, the gating manifest's `/find_path` row is settled (Open question 7).
5. The period declaration, and one time axis.
6. Longer chains, after Open questions 3, 4, 6 and 7 are settled.

## Revision 2026-12-07: dependent parts are follow-on actions offered by the graph

*Proposed. It was ruled by the architect on 2026-12-07 as this ADR's section on dependent parts. Where it differs from the 2026-12-05 revision, this section wins, once approved.*

### What this revision retires from the 2026-12-05 revision

- **"Decision: dependent parts go through `/find_path`"**, for a one-step dependent part. That is the only kind this revision runs. `/find_path` is not called on this path.
- **The "for each" row of the combinations table:** it is valid when the walk below offered the follow-on, not when `/find_path` found a chain.
- **"The cap. It comes from the action, with a default of 10."** It is replaced by the cap below.
- **Open question 8, in part.** Output rows now declare `grain`, `dimensions` with `refers_to`, `period` and measures (`policy/outputs/*.yaml`, loaded by `agent_fleet/utils/output_rows.py`). Of the 36 rows, 13 name a class in a `refers_to`: 9 in a dimension and 4 only in the period.
- **Order of work, step 4.** It no longer waits on the gating manifest's `/find_path` row, because one-step for-each does not call `/find_path`. Longer chains still do (step 6).

### Why

"Which parts does PCN26-184 affect, and where is each of those parts used?" names one subject, the notice. The second half's subjects are the rows the first half's action returns. No sentence names them, so they are the graph's to supply, not a model's.

- On 2026-12-06 the subject function was changed to return a list (`ClassifyDomainIntentMany`).
- It returned the notice alone in 5 of 5 repeats on this question.
- The architect closed that change for this question: the subject step is right to return only the subjects the sentence names.

### Decision: the walk offers follow-ons, read from the output rows

1. **A verb's rows have a class, read from its output row.** For an action V whose output row R has a grain dimension whose `refers_to` names a class, that class is K. For example, `whichPartsDoesThisNoticeAffect` outputs `mesh:NoticePartSet`, whose grain `instance` refers to `pcn#Component`.
   - K is read from R. It is never declared a second time.
   - A seal holds R's class equal to the class the answer itself names (`target.class`). For the notice's parts this is `tests/sustainment/test_lane74_output_rows_match_the_verbs.py::test_notice_part_rows_carry_every_grain_and_dimension`. Any row that yields a K gets the same seal before its follow-ons are offered.
   - K is never a personal-data column. This is the rule grouping already follows (`agent_fleet/finance_agent/grouping.py`).
   - **Ruled by the architect on 2026-12-07, recorded as R-126:** a grain dimension that the row also declares as its `period` yields no K, so a row whose only class-valued key is its fiscal period offers no follow-on. A set of periods combines along the time axis and is handled by the period setting, not by for each. Four rows are of this kind. Grouping already never groups by the period (`grouping.py`).
2. **The compatible-verbs walk adds follow-ons.**
   - `find_compatible_verbs` (`agent_fleet/ontology_service/main.py`) keeps today's set S: the actions registered on the subject's class or its ancestors.
   - For each V in S that has a K, it also collects each action W whose `input_uri` covers K, by the same `subClassOf*` rule.
   - W is a **follow-on of V**. It is one hop only, never a follow-on of a follow-on.
   - The graph decides which pairs exist. No model call does.
3. **The action prompt offers W as acting on V's rows.** W enters the `Predicate` enum with its own description and one added clause: for each row of V.
   - Until the bare-keys change has been tested, a follow-on is offered only when W is not already in S. A W that is also offered directly would need two keys in one enum.
4. **The model says only which actions the question asks** (`ClassifyPredicateMany`, which returns a list).
   - Code accepts a follow-on only together with its V.
   - A follow-on returned without its V is not answered. It is never run on a guessed subject.
5. **For each runs in the answer path's code**, as ruled on 2026-12-06. It never runs in an engine and is never decided by a model.
   - V runs. Then W runs once per distinct K among V's rows, with that row's identity as W's subject.
   - No model call is made.
   - Each W call is gated as the person, with the person's own grants. A row the person may not see is refused on that row, and the others still answer.
   - Each answer nests under its row.
6. **The cap.**
   - It is declared in the deployment's policy, default 20 (the architect's ruling of 2026-12-07, recorded as R-125 in `docs/rulings/README.md`).
   - A plain for each that reaches the cap shows the first 20 and says how many were not run.
   - A reduction over the set (a sum, a count or a ranking across the rows) is refused when the set exceeds the cap. It is never computed over part of the set.

### Where the evidence stands (2026-12-06)

Each change was tested alone, through the generated BAML client, against recorded inputs. Both functions are defined on the branch `lane/74-return-many` (`baml_shared/baml_src/routing_many.baml`). Neither is on master, and nothing in the fleet calls them yet.

| change | stage 1 | stage 2 | next |
| --- | --- | --- | --- |
| The action function returns a list (`ClassifyPredicateMany`) | question B: both actions in 5 of 5 (control as recorded) | ten one-action neighbours: none regressed | stage 3: only the changed call, over the 563 committed questions (`tests/eval/question_sets/baseline-563.yaml`), on Chris's word |
| The subject function returns a list (`ClassifyDomainIntentMany`) | question C: not fixed, 0 of 5 | not run | closed for C; this revision replaces it |

This revision's own prompt change is step 3: the follow-on offered, with its clause.
- **Stage 1:** question C, run after stage 3 of the action-function change, with up to 60 calls, as the prompt-change protocol of 2026-12-06 caps stage 1. This change has its own budget of 300 calls for stages 1 and 2 together (Chris, 2026-12-06).
- **Fixed means:** in 5 of 5 repeats, exactly `whichPartsDoesThisNoticeAffect` and the follow-on `whereIsThisPartUsed`.
- **Steps 1, 2, 4, 5 and 6** are code. They are sealed by tests that make no model call.

### Open questions

1. A follow-on that is also offered directly. This waits until the bare-keys change has been tested.
2. Longer chains are unchanged from the 2026-12-05 revision's open questions 3, 4, 6 and 7. They still go through `/find_path`, and that is still not built.

## Revision 2026-12-13: path-finding returns as an SDK method bound to a person

*Ordered by Chris on 2026-12-12 and by the architect on 2026-12-13. Where it differs from the text above, this section wins, once approved.*

### What is retired

Engine O's `/find_path` is retired, together with `/find_tool` and `/get_physical_assets`. Lane/sdk removes the three endpoints and their tests in its own pull request.

- **Nothing was using them.** Lane 1 read engine O's complete log from 16:09Z on 2026-12-12 to 01:58Z on 2026-12-13 and found no call to any of the three. Traffic in that window was light (110 calls other than health checks), but the code search agrees: nothing in this repo, cortex-ui, doc-tools or the SDK calls them.
- **`/find_path` did not know who was asking.** It took no identity and had no gate, so it could return a step the person may not take.

### Decision

**When path-finding is needed again, it returns as an SDK method bound to a person, not as an endpoint.** The person is part of the call, and the search follows only the steps that person may take.

- **Nothing is built now.** No question that is answered today needs a chain of more than one step.
- **One-step dependent parts don't change.** They are follow-ons offered by the graph (the 2026-12-07 revision), and they never called `/find_path`.

### What this changes in the text above

- **Every rule that sends a longer chain through `/find_path`** now means the SDK method. This covers the pre-committed framing in the Decision section, step 6 of the order of work, and open question 2 of the 2026-12-07 revision. The graph still finds the chain, not a model.
- **Open question 7 of the 2026-12-05 revision is settled as (b):** the search takes the person and filters as it goes. Option (a), searching without the person and checking each step afterwards, is dropped as a way to search. Rule 4 of that revision stands: every step is still gated as the person when it runs, and (b) adds to that check.
- **The gating manifest's `/find_path` row** is no longer something to settle first. It goes when the endpoint goes.

### Still open

For chains of more than one step, open questions 3, 4 and 6 of the 2026-12-05 revision stand: the words each step is asked with, what happens when a later step fails, and the longest chain that may run.
