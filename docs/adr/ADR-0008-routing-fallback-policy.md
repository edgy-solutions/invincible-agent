# ADR-0008 — Routing fallback policy (LLM as generalist fallback)

**Status:** Accepted
**Date:** 2026-05-30
**Deciders:** Platform team
**Related:**
  - [ADR-0004](ADR-0004-predicate-graph-routing.md) — the predicate
    graph is the routing mechanism; this ADR decides what to do when
    it returns nothing useful.
  - [ADR-0009](ADR-0009-sunset-classification-axes.md) — the cleanup
    that made `/search_predicates`'s signal trustworthy (no silent
    degradation), which is the precondition for a fallback policy to
    fire on real misses instead of false negatives.

## Context

ADR-0009 Step F'.6 made Engine O's `/search_predicates` honest:

- It returns ranked candidates with Weaviate hybrid scores when there
  is a match.
- It returns `found=false` when no predicate matched the user's NL
  under the caller's entitled domains.
- It returns 503 when Weaviate (the routing accelerator) is
  unavailable.

The Cypher exact-match fallback was deliberately removed so the
supervisor sees the *real* routing signal, not a silently-degraded
proxy.

That decision exposed a question we deferred when ADR-0009 was first
written: **what does the supervisor do when routing legitimately
fails?** Today, `dynamic_supervisor.py:execute_subtask` aborts the
subtask with a "no registered predicate matches" response. That's a
correct failure mode for true misses, but it's also a brittle UX —
the user gets a hard error for any query that happens to fall outside
the registry's verb coverage, even when a free-form analyst could have
done something useful.

ADR-0009's claim that this question was "folded into Step F'" was
premature. Step F'.6 answered "what does Engine O return on a match?"
It did not answer "what does the supervisor do on a miss?" That's
this ADR's scope.

The user direction during ADR-0009 implementation was:
> "off the top of my head I am tempted to say use the LLM"

— meaning a generalist agent should pick up where the predicate-graph
left off. The remainder of this ADR is the design of *which* misses
trigger the fallback, *what* the fallback does, and *how* operators
see when it's firing.

## Decision

When `/search_predicates` does not produce a confidently-matched
predicate, the supervisor routes the subtask to **Engine A as a
generalist fallback** — instead of aborting. The fallback is
**flagged** (Engine A knows it is the fallback path) and **observable**
(a counter exposes the fallback rate as a first-class signal).

### When the fallback fires

| Engine O response | Fallback? | Why |
|---|---|---|
| `found=true`, top score ≥ threshold | **No** | Confident match — use it. |
| `found=true`, top score < threshold | **Yes** | Routing is guessing; Engine A may do better than a low-confidence specialist. |
| `found=false` (no match) | **Yes** | Query is outside registry coverage; Engine A is the only honest answer. |
| HTTP 503 (Weaviate unavailable) | **No** | Infrastructure outage. Fail loud; do **not** mask with the fallback. Same reasoning that drove ADR-0009's Cypher-fallback removal — silent degradation hides the real signal. |
| HTTP 5xx (Engine O bug) | **No** | Bug in the registry layer. Fail loud. |
| Routing succeeded but the matched engine returned an error | **No** | The matched engine had its chance. Re-routing through the fallback would mask engine-specific failures (mem0 errors, BAML schema mismatches) as generic "no specialist" misses. |

### What the fallback does

The supervisor calls Engine A's `/analyze` endpoint with the original
`sub_query` as `task_description` plus four fallback-context fields
in the JSON body:

```json
POST {ENGINE_A_URL}/analyze
{
  "task_description": "<original sub_query>",
  "dataset_id":        "generalist_fallback",
  "user_persona":      "<JWT-derived>",
  "fallback_reason":   "no_predicate_matched" | "low_confidence",
  "fallback_score":    <float | null>,
  "fallback_query":    "<verbatim user phrasing>",
  "rejected_verb_iri": "<verb_iri> | null"
}
```

JSON fields rather than HTTP headers because Engine A's existing
`/analyze` proxy already forwards the JSON body through to Restate
unchanged — header parsing would have been a second translation layer
for no benefit. The fields are namespaced under `fallback_*` to stay
visually distinct from routine request fields.

Engine A's smolagent system prompt prepends a single
"ROUTING CONTEXT: You are operating as the GENERALIST FALLBACK …"
paragraph when `fallback_reason` is set. The prompt shift is small but
matters for tone and uncertainty calibration — a fallback response
should say "I am answering as a generalist because no registered tool
matched your request" rather than presenting as authoritative.

### Where the threshold lives

The score threshold is **a supervisor-side policy**, not a registry
concern. Engine O always returns the raw Weaviate hybrid score; the
supervisor decides whether the top hit is "good enough" via an
environment variable:

```
PREDICATE_FALLBACK_SCORE_THRESHOLD=0.40   # default; operator-tunable
```

Engine O does not interpret the threshold. Rationale: keeps Engine O's
job pure (retrieval over the registry) and keeps routing policy
together (the supervisor already owns "which predicate, which engine,
what payload").

### Telemetry

The fallback is a first-class signal, not a hidden behavior. The
implementation emits structured `INFO`-level log lines on every
routing decision:

```
predicate_fallback_total reason=no_predicate_matched score=none query='…'
predicate_fallback_total reason=low_confidence       score=0.22 query='…'
predicate_routing_score  score=0.81 threshold=0.40 verb_iri=mesh:queryKnowledgeGraph
```

Scrape these with your log-based metrics pipeline (Loki / Datadog /
GCP logging / Promtail → Prometheus) on the leading token. The shape
is deliberately grep-friendly so the metric can be reconstructed
without a structured-logging library dependency.

Logical metrics (whatever scraper materializes them as):

```
predicate_fallback_total{reason="no_predicate_matched"}     counter
predicate_fallback_total{reason="low_confidence"}           counter
predicate_routing_score                                      histogram
```

Operators looking at the dashboard can answer:

- "What fraction of user queries are hitting the generalist fallback?"
- "Is the score distribution drifting down (registry coverage shrinking)?"
- "Is the fallback rate spiking (telemetry signal of a misregistered
  engine or a vocabulary gap)?"

If `predicate_fallback_total` ratio drifts above ~30% sustained, the
registry has a coverage problem and the response is to register more
predicates or expand existing synonym lists, **not** to lower the
threshold to mask the signal.

## Consequences

**Wins:**

- Real failure modes (Weaviate outage, registry bug, engine error)
  surface loud — the fallback only catches the *registry-coverage*
  miss case, which is exactly what an LLM is good at.
- Users get useful responses for queries outside the registry's verb
  coverage instead of a hard "no match" error.
- Fallback rate becomes a coverage-quality signal we can act on.
- Engine A's existing smolagent loop already handles "no specialist
  tool available" gracefully — the change is a prompt shift, not a
  new code path.
- Threshold is operator-tunable without a deploy; we can A/B different
  thresholds against the fallback-rate counter to calibrate.

**Costs:**

- Engine A becomes load-bearing for the fallback path. If Engine A is
  down, fallback queries fail; specialist routing still works. Engine
  A's reliability is already a hard requirement (it serves the
  `mesh:analyzeWithCodeAgent` predicate too), so this doesn't add a
  new SPOF.
- The threshold is a calibration knob that needs initial tuning. The
  0.40 default is a starting guess; the histogram will inform a real
  number in the first week of operation.
- Engine A's prompt now has two modes (specialist vs generalist
  fallback). Keep the divergence to a single conditional block — a
  full prompt fork is over-engineering.

## Alternatives considered

- **Abort the subtask on every miss (current behavior).** Rejected.
  Treats "vocabulary gap" the same as "user asked for something
  genuinely impossible." Users have no way to tell which they hit, and
  ops has no signal to act on coverage gaps.
- **Constrained generation: feed the LLM the list of registered verbs
  and force it to pick one.** Rejected during ADR-0009 Step F'.6
  drafting in favor of Weaviate hybrid; revisiting it as the *fallback*
  mechanism would re-introduce the constraint problem (LLM forced to
  pick from a list of misfits) without the Weaviate signal that proved
  it was a misfit in the first place. The verb is already gone; the
  user needs a useful answer, not a forced-match.
- **Fall back to the second-best Weaviate hit if the top is below
  threshold.** Rejected. If the top hit is low-confidence, the
  second-best is even lower; "shop down the list" buys nothing.
- **LLM disambiguation pass: ask the LLM "given these N low-score
  candidates, which is most relevant?"** Considered — could be added
  later as a refinement when fallback rate is high and the operator
  team wants finer-grained recovery. Out of scope for the initial
  policy decision; capture as a follow-up after we see real data.
- **Silently widen the entitled-domains filter (drop the scope check
  on miss).** Rejected. Scope is an authorization decision, not a
  fuzzy hint. Silently dropping scope on a miss is a security
  regression.

## Migration plan

Status: **implemented** as of the same commit that flips this ADR to
Accepted. Reference the dynamic_supervisor and restate_analyst diffs
in that commit for the exact code shape.

1. ✅ `PREDICATE_FALLBACK_SCORE_THRESHOLD` env var read at module
   import; `SupervisorQueryConfig.predicate_fallback_score_threshold`
   defaults to it. Operators can override per-launch by passing the
   field in the Dagster runConfig.
2. ✅ `_resolve_predicate_endpoint` returns a `(status, predicate)`
   tuple distinguishing `matched` / `no_match` / `infra_error`. The
   load-bearing decision is that `infra_error` (Engine O / Weaviate
   outage) bypasses the LLM fallback entirely — that would mask the
   outage signal, same logic that drove ADR-0009 Step F'.6's
   Cypher-fallback removal.
3. ✅ `execute_subtask` branches as the decision table above:
   `infra_error` → INFRA_ERROR signal returned to the supervisor;
   `no_match` → `_call_engine_a_fallback(reason="no_predicate_matched")`;
   `matched` with `score < threshold` → `_call_engine_a_fallback(reason="low_confidence")`;
   else → existing specialist route.
4. ✅ `_call_engine_a_fallback` posts to `RESTATE_ANALYST_URL/analyze`
   with the JSON payload shape above (not headers; Engine A's proxy
   forwards the body unchanged so headers added nothing).
5. ✅ Engine A's `analyze` handler reads `fallback_reason`,
   `fallback_score`, and `rejected_verb_iri` from the request dict
   and, when `fallback_reason` is set, prepends a generalist-fallback
   preamble to the smolagent system prompt.
6. ✅ Structured-log telemetry: `predicate_fallback_total reason=… score=…`
   and `predicate_routing_score score=… threshold=… verb_iri=…` lines
   emitted on every routing decision.
7. 🔜 Operator-facing doc: the supervisor readme is still to be
   updated with the env-var name and the score-distribution dashboard
   panel queries. Tracked separately from this ADR.

## Indicators for revisiting

- **`predicate_fallback_total` ratio sustained above ~30%** of all
  routed subtasks. That's a registry-coverage problem masquerading as
  a working system; the response is to expand coverage, but the
  observation should also prompt a re-read of this ADR to see whether
  the threshold or the fallback target is part of the issue.
- **Engine A becomes the dominant routing target** (more fallback
  traffic than specialist traffic). At that point either the registry
  is grossly under-populated or the threshold is too high.
- **A specialist engine's domain gets perpetually preempted by the
  fallback** because its synonyms / description don't score well
  against typical user phrasings. Indicates the embedding text
  composition (humanized verb + synonyms + description) needs a
  contribution from the engine team rather than a threshold change.
- **PingSSO claims expand** (per [ADR-0009](ADR-0009-sunset-classification-axes.md))
  and `entitled_domains` becomes a real scope. The current ADR
  assumes domain scope rarely makes a confident match fall below
  threshold; if domain-shaped queries reliably bottom out, the
  threshold-versus-scope interaction needs a new look.

## Amendment 2026-12-28 — the router answers three of the coverage gaps itself (draft)

**Status of this amendment:** draft. The architect ruled the behaviour on 2026-12-28 (fault i,
part b). This text records it, and saf reads the four sentences below before the code merges.

**What changed in practice.** The table under "When the fallback fires" has one row for
`found=false`: "Query is outside registry coverage; Engine A is the only honest answer." Since
then the router has learned to say *why* it found nothing, in a closed vocabulary:
`subject_unknown`, `instance_not_found`, `no_compatible_verbs` and `domain_scope_excluded`.
Every one of them still went to Engine A as `no_predicate_matched`. In the thirty-run binning,
five rows (X-2, X-5, X-6, K-2, K-5) ended there. Each reply explained the miss as a missing
DATA_ENGINEERING entitlement, including the replies to a docs question and a fault-code
question. Engine A's only general tool is the catalog search. Engine D refused it, correctly,
and the model reported that refusal as the answer. The refusal was true, but it belonged to a
read the person never asked for. The router's real reason had already been dropped.

**1. Three reasons abstain; the generalist is not called.**

| router reason | what happens | why |
|---|---|---|
| `subject_unknown` | abstain | No subject grounded. The generalist has nothing to stand on, and the catalog search is what fills the gap. |
| `instance_not_found` | abstain | The name lookup was made and came back empty. A timeout or an error never gives this reason, so the lookup ran and nothing after it did. |
| `domain_scope_excluded` | abstain | Every verb that answers this subject is outside the caller's access. A generalist search would be a way around that scope. When Engine O reports it (a named item in a domain the person holds but has not made active), Engine O's own message is the reply, because it names that domain under the 2026-11-16 ruling. The router's sentence is used only where the router found the verbs out of scope itself. |
| `no_compatible_verbs` | generalist, behind the router's sentence | The subject is known, so a best effort can help. |

The abstain has the same shape as the `no_verb_classified` abstain: `route_status="abstained"`,
`disposition="abstain"`, and an `expert_response` carrying `status`, `reason`, `message` and
`candidates`. The router's candidates travel as data. `domain_scope_excluded` names none,
because any candidate would point at what lies outside the person's access (the 12-19 rule:
withheld without notice). The `low_confidence` row and the bare `no_predicate_matched` gap are
unchanged.

**An unreachable resolver is an outage, not `subject_unknown`.** When `/resolve` cannot be
reached, the subject comes back UNKNOWN with the reasoning prefix `/resolve unreachable: `, which
reads as `subject_unknown`. That case returns `infra_error`, as a routing outage does, and the
person is told the service could not be reached. It is never told that nobody could tell what
the question was about.

**Engine F shows the abstain as written.** The card for these three statuses has no
`output_uri`. Engine F shows its `message` as written (path `router-abstain`) and calls no model,
so the sentences saf read are the sentences shown.

**2. The router writes the first sentence, without a model.** These come from
`iagent_pure.router_sentence`:

| reason | first sentence |
|---|---|
| `subject_unknown` | "I could not tell what this question is about, so nothing was looked up." |
| `instance_not_found` | "I read '⟨identifier⟩' as the name of one thing, and nothing here can find a thing by that name. Nothing else was run." |
| `no_compatible_verbs` | "I took this as a question about ⟨subject label⟩, and nothing here answers questions of that kind yet." An ungrounded subject (`UNKNOWN`) reads "this subject". |
| `domain_scope_excluded` | "Nothing within your access answers this." |

When the router has candidates, the abstain adds "The closest things I know of: A, B. Naming one
may route." On `no_compatible_verbs`, the sentence leads and the generalist's text follows it.

**3. An entitlement reason appears only when the refused read is the one the question routed
to.** A refusal from a search the generalist chose for itself is never the headline. Engine A
records each catalog search that Engine D refused (Engine D's `access_denied:` safety warning)
as `refused_reads` on its response, one entry per refused call, and every tool it called as
`tools_called`, read from the agent's memory after the run. The text the model sees is
unchanged. The generalist's text is replaced by a note that names no domain ("A catalog search
tried along the way was outside your access; it is not what this question asked for.") only when
every tool it called was a refused catalog search and no source was collected. A tool that
collects no source, such as Superset, still ran, so its result is kept. When `tools_called` is
absent, what ran is unknown, and the text is kept.

**4. The reason travels to the generalist as it was written.** This is fault i, part a, a
separate PR. The fallback payload gains `router_reason` and `router_message` beside
`fallback_reason`. `fallback_reason` stays this ADR's category, so the preamble and
`predicate_fallback_total` are unchanged.

**Consequences.**
- On these three reasons, a miss no longer gets a best effort. That is the cost, and it is
  deliberate: the best effort was a catalog search that could only come back refused or
  unrelated.
- `predicate_fallback_total` drops by the share of those three reasons. Read the drop as the
  amendment, not as better coverage.
- The `subtask_slots_decision` record carries `disposition=abstain` with the router's reason, so
  the count is not lost.
- The gateway's routing card still labels every non-specialist route "Engine A (generalist
  fallback)", including an abstain. That was already true of `no_verb_classified`, and it is a
  follow-on, not part of this amendment.
