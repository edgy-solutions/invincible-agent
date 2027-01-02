"""
Phase 2: Dynamic Supervisor & Fan-Out

Dagster job that takes a complex multi-domain query, asks Engine O to decompose
it into Persona-specific sub-tasks, fans those out concurrently to Engine E 
(Neo4j Graph Expert), and synthesizes the results.
"""

import os
import hashlib
import json
import re
import requests
import sys
import time
import uuid
import logging
from contextlib import contextmanager
from pathlib import Path
from typing import List, Dict, Any, NamedTuple, Optional

logger = logging.getLogger("iagent.supervisor")

# ---------------------------------------------------------------------------
# Service Discovery — defaults to K8s internal DNS, overridden via env
# ---------------------------------------------------------------------------
ONTOLOGY_SVC_URL = os.getenv("ONTOLOGY_SERVICE_URL", "http://iagent-engine-o:8084")
NEO4J_EXPERT_SVC_URL = os.getenv("NEO4J_EXPERT_SVC_URL", "http://iagent-engine-e:8086")
DATAHUB_WRAPPER_URL = os.getenv("DATAHUB_WRAPPER_URL", "http://iagent-engine-d:8085")
LANGGRAPH_SUPPORT_SVC_URL = os.getenv("LANGGRAPH_SUPPORT_SVC_URL", "http://iagent-langgraph-support:8082")
PRESENTATION_AGENT_SVC_URL = os.getenv("PRESENTATION_AGENT_SVC_URL", "http://iagent-engine-f:8087")
RESTATE_ANALYST_URL = os.getenv("RESTATE_ANALYST_URL", "http://iagent-engine-a:8081")
DATA_ANALYST_URL = os.getenv("DATA_ANALYST_URL", "http://iagent-data-analyst:8089")

# ---------------------------------------------------------------------------
# Add baml_shared to Python path so we can import the generated client
# ---------------------------------------------------------------------------
_REPO_ROOT = Path(__file__).resolve().parents[3]
_BAML_CLIENT_PATH = _REPO_ROOT / "baml_shared" / "baml_client"
if str(_BAML_CLIENT_PATH) not in sys.path:
    sys.path.insert(0, str(_BAML_CLIENT_PATH))

# Note: the supervisor no longer imports the BAML client. The /resolve and
# /classify_predicate endpoints on Engine O handle all LLM calls now; the
# supervisor just orchestrates the HTTP requests. The sys.path hack above
# stays only because other modules in this defs/ directory may still need
# baml_client and rely on this entry being present.

# Must precede the ops: `@step_spanned` decorates them at definition time.
from iagent.trace_spans import current_span_id, step_spanned

from dagster import (
    DynamicOut,
    DynamicOutput,
    Failure,
    In,
    Nothing,
    Out,
    job,
    op,
    Config,
    Output,
    MetadataValue,
    AssetMaterialization,
    in_process_executor,
    multiprocess_executor,
)


#: Default fallback score threshold per ADR-0008. Operator-tunable via the
#: ``PREDICATE_FALLBACK_SCORE_THRESHOLD`` env var; the supervisor's
#: SupervisorQueryConfig uses this as its default so a Dagster run can
#: also override per-launch from the gateway if needed.
_FALLBACK_SCORE_THRESHOLD_DEFAULT = float(
    os.getenv("PREDICATE_FALLBACK_SCORE_THRESHOLD", "0.40")
)

class SupervisorQueryConfig(Config):
    """Configuration for the supervisor job.

    Per ADR-0009 Step F'.3 / F'.6, the routing-relevant fields are:
      * ``user_persona`` — caller-side persona from JWT (auth.User.persona).
        Drives UI prefs and is the answerer-persona fallback when the
        matched predicate is persona-agnostic.
      * ``entitled_domains`` — caller's domain scope from JWT. Scopes the
        predicate-graph lookup in ``execute_subtask``.
      * ``entity_refs`` — output of ExtractIntent, available to subtasks
        for /resolve calls when subject grounding is required.

    Per ADR-0008, the fallback policy is parameterized by:
      * ``predicate_fallback_score_threshold`` — top hit must score at or
        above this to be used as-is; otherwise the supervisor falls back
        to Engine A with reason="low_confidence". Defaults to the
        ``PREDICATE_FALLBACK_SCORE_THRESHOLD`` env var (0.40 default).

    Routing itself uses each subtask's ``sub_query`` as the NL hint into
    Engine O's /search_predicates (Weaviate hybrid). Step F'.6 removed the
    LLM-extracted ``candidate_verb`` — vector search runs against the raw
    NL directly, so an intermediate verb token would just lose signal.

    Legacy fields (``persona``, ``domain``, ``candidate_verb``) are accepted
    for backward compatibility — older Dagster runs may have them in their
    serialized config — but ``execute_subtask`` doesn't branch on them.
    """
    user_query: str
    thread_id: str
    persona: str = "MECHANIC"  # legacy, prefer user_persona
    domain: str | None = None  # legacy, no longer routes; None = no domain named
    task_plan_json: str = ""  # Optional pre-computed plan from BFF
    user_id: str = "default_testing_user"
    # ADR-0025 hop 2: caller's entitlement key (email — what the seeded
    # Topaz `user` objects + policy/users.yaml key on; NOT the sub in
    # user_id). Forwarded to Engine A's generalist fallback so it can hand
    # it to Engine D's query_metadata Topaz can_view ask. Empty → denied.
    user_email: str = ""
    # ADR-0009 Step F'.2 / F'.3 additions:
    # ADR-0026 step 6: honest-empty. None when the caller has zero
    # Topaz entitlements — NOT a fabricated MECHANIC default. Flows
    # through as null so produced_for stays honest; the answerer voice
    # (owner_persona / engine-side) still defaults for the RESPONSE
    # shape, but the CALLER persona recorded in provenance stays None.
    user_persona: Optional[str] = None
    # ADR-0017 amendment: the calling frontend's registration key, threaded so Engine F can
    # resolve THIS caller's menu at decision time. Empty -> Engine F falls back to its
    # global capability table (the pre-seam behaviour), never to a silently smaller menu.
    frontend_id: str = ""
    # Menus are per (frontend_id, frontend_version); empty -> the newest registered version.
    frontend_version: str = ""
    entitled_domains: List[str] = []
    entity_refs: List[str] = []
    # THE SPOKEN SLOTS, argument name -> value, forwarded from /route_intent.
    #
    # NOT the same thing as `entity_refs` one line up, and the difference is the whole
    # finding: entity_refs are untyped VALUES ("FY26-Q4", "Northgate") carrying no argument
    # name, which is why the supervisor can hand them to /resolve but cannot call a verb
    # with them. These carry the name, so they can be splatted - after the acceptance
    # filter, never before.
    #
    # Empty on every request until the slot-filler is called, and empty is exactly today's
    # behaviour, which is what makes this landable ahead of the model work.
    slots: Dict[str, Any] = {}
    #: SLOTS A USER PICKED FROM AN ASK — kept SEPARATE from `slots`, not merged upstream,
    #: because the two have different provenance and earn different treatment. `slots` is what
    #: a caller supplied or the filler extracted; `bound_slots` is what a person chose from a
    #: menu this system offered, and only the second can be validated against that menu.
    #:
    #: Merging them at the gateway would have made the distinction unrecoverable here, and the
    #: consequence is not cosmetic: an API caller may legitimately supply an id for a class
    #: whose menu was `too_many` (no menu was ever offered), while a PICK for that same slot
    #: must be refused precisely because nothing was offered to pick from. One field cannot
    #: carry both rules.
    bound_slots: Dict[str, Any] = {}
    #: The answer to a RESPEAK ask — words a person typed, for a slot no menu could be
    #: offered for. Carried BESIDE the query, never inside it: the phrase the router sees
    #: stays byte-equal to what the user asked. See gateway.InterviewRequest.spoken_answer.
    spoken_slot: str = ""
    spoken_answer: str = ""
    #: THE ROUTE AN EARLIER ASK ALREADY ESTABLISHED - {subject_uri, subject_instance_id,
    #: subject_instance_label, verb_iri}, or `{}` for an ordinary question.
    #:
    #: Read from the graph by the gateway under the caller's own ownership edge, NEVER taken
    #: from the request body: the moment a named ask steers routing it becomes an
    #: authorization surface, and a client that could post a verb could route anywhere.
    pre_resolved: Dict[str, Any] = {}
    #: THE QUERY IS A LABEL, NOT A QUESTION: a measure the person picked from the askable list.
    #: The slot filler must not run on it (it would extract "slots" from a name the system
    #: itself offered). False for every other turn; set only by the gateway for an askable pick.
    message_is_label: bool = False
    # Accepted for legacy-config compatibility (Step F'.6 stopped using it).
    candidate_verb: str = ""
    # ADR-0008 fallback policy (ADR-0018 simplified: single threshold
    # against the LLM's confidence from /classify_predicate, replacing the
    # BM25-era yellow-zone band + VerifyVerbChoice gate).
    predicate_fallback_score_threshold: float = _FALLBACK_SCORE_THRESHOLD_DEFAULT
    # Telemetry (ADR-0038): the request's trace + session ids, threaded from the BFF's
    # runConfig so execute_subtask can forward them to Engine A's /analyze — X-Trace-Id
    # unifies the conversation's spans under one trace, X-Session-Id groups the sitting.
    # Empty for older serialized runs / direct callers.
    trace_id: str = ""
    session_id: str = ""
    # The BFF span's id; empty for older serialized runs and direct callers.
    parent_span_id: str = ""


#: PLANNING OFF. When this is on, `create_task_plan` makes no `/plan` call (the DecomposeQuery
#: model call) and the plan is ONE task: the person's whole question, unreworded. Unset is off,
#: which is today's behaviour. The person, their token and their domains travel on the run's
#: config, not on the plan, so every later leg is unchanged.
#:
#: What only `/plan` supplied, and is absent while this is on:
#:   * the HUD's concepts (`extracted_concepts`) and the task's `target_persona` are empty, as
#:     on the gateway's one-task plan for an answered ask;
#:   * Engine O is no longer reached in this op, so an outage surfaces at the subtask's
#:     `/resolve` and verb legs (unreachable, then `infra_error`), not as a failure here.
PLANNING_OFF_FLAG = "IAGENT_ROUTING_SKIP_PLAN"


def _routing_switch_on(flag: str) -> bool:
    """1, true, yes or on. Unset or empty is off; anything else but a plain "off" warns and is
    off. The same reading as the other `IAGENT_ROUTING_*` switches, read per run."""
    raw = (os.getenv(flag) or "").strip().lower()
    if raw in ("1", "true", "yes", "on"):
        return True
    if raw not in ("", "0", "false", "no", "off"):
        logger.warning("%s=%r is not 1/true/yes/on; it is OFF", flag, raw)
    return False


def _planning_off() -> bool:
    return _routing_switch_on(PLANNING_OFF_FLAG)


#: THE MODEL'S CLASS WINS OVER THE LOOKUP'S WHEN THE CHOSEN VERB IS REGISTERED ON IT. Ruled
#: (the architect, via Chris, 2027-01-01): "the model's class wins over the lookup only when the
#: chosen verb is registered on that class. F-4 must come out unchanged." Unset is off, which is
#: today's behaviour: when engine O's lookup places the question's one name in a class L, L is
#: the subject, whatever class M the subject model call chose.
#:
#: With it on, and only when /resolve's answer replaced the model's class M with L: after the
#: verb V is chosen (with L as the subject, as today), the subject becomes M if V's record in
#: the compatibility walk is registered on M (`input_uri == M`) AND reaches L through a slot
#: (`compatibility == "referent"`). Otherwise L stands.
#:
#: WHY ONLY A SLOT. A "subject" record means V already accepts L, because V is registered on a
#: parent class of L. A "universal" record accepts any subject. Either way the move gains nothing
#: in routing and loses the specific class. rev-c showed the loss on #1051: a named Dashboard,
#: with the model saying Dataset, moved to Dataset, and Engine A lost its `DASHBOARD` search hint.
#:
#: The verb and its endpoint are unchanged, and so is the named thing: it is what V's L-typed
#: slot takes, and `/resolve` already kept it for `/fill_slots` (`IAGENT_ROUTING_SKIP_KNOWN_SLOT`).
#: The SUBJECT is not only a routing value, though. `/fill_slots` pools by it (the docs pages
#: first for `mesh:DocPage`), Engine A reads it as `resolved_subject_uri` and Engine E reads it too,
#: so a slot's value, or an engine's starting point, can differ when the subject moves.
GIVE_WAY_FLAG = "IAGENT_ROUTING_MODEL_CLASS_FOR_ITS_VERB"


def _one_task_plan(user_query: str) -> Dict[str, Any]:
    """The plan without a planner: one task whose `sub_query` is the question VERBATIM. Composing
    anything here would be the rewrite planning off exists to remove."""
    return {
        "tasks": [{"target_persona": "", "sub_query": user_query}],
        "extracted_concepts": [],
    }


@op(out=DynamicOut(Dict[str, Any]))
@step_spanned("supervisor.create_task_plan")
def create_task_plan(context, config: SupervisorQueryConfig):
    """
    Calls Engine O (Ontology Reasoner) to decompose a complex query into a
    SupervisorTaskPlan containing persona-specific sub-tasks.
    Yields each sub-task as a DynamicOutput for downstream fan-out.
    """
    # 1. Ask Engine O for the plan, or use the provided one
    if config.task_plan_json:
        logger.info("Using pre-computed task plan from BFF")
        try:
            plan = json.loads(config.task_plan_json)
        except Exception as e:
            logger.error(f"Failed to parse task_plan_json: {e}")
            raise e
    elif _planning_off():
        logger.info("Planning is off (%s): one task, the question as asked", PLANNING_OFF_FLAG)
        plan = _one_task_plan(config.user_query)
    else:
        logger.info("Calling Engine O for task planning")
        # svc:supervisor via the helper THIS MODULE ALREADY DEFINES and already applies at the two
        # specialist legs. This site was the odd one out — and the reason it was missed is worth
        # keeping: it sits in the `else:` branch, while the `try` a scanner finds nearby guards the
        # `if config.task_plan_json:` branch above. Proximity is not enclosure.
        # The person's own token for this call, or "" when no person is behind the run. A vault
        # refusal raises and fails the op: there is no fallback to the service here.
        _plan_token = _caller_token_for(context, config, "plan")
        _plan_body = {"query": config.user_query}
        if config.domain:
            _plan_body["domain"] = config.domain
        response = requests.post(
            f"{ONTOLOGY_SVC_URL}/plan",
            json=_plan_body,
            timeout=300,
            headers=_telemetry_headers(config, _plan_token),
        )
        response.raise_for_status()
        plan = response.json()

    # 2. Extract personas and broadcast intermediate roster + concepts
    tasks = plan.get("tasks", [])
    personas = [task.get("target_persona") for task in tasks if task.get("target_persona")]
    concepts = plan.get("extracted_concepts", [])
    
    yield AssetMaterialization(
        asset_key=["active_agent_roster"],
        metadata={
            "personas": MetadataValue.text(json.dumps(personas)),
            "extracted_concepts": MetadataValue.text(json.dumps(concepts))
        }
    )

    # 3. Fan-out: yield each task dynamically
    # Nothing downstream reads a task's `domain` (execute_subtask routes by
    # `config.entitled_domains`), so none is stamped and the log names what routing reads.
    logger.info("Fanning out %d task(s) for entitled domains: %s", len(tasks), list(config.entitled_domains or []))

    for idx, task in enumerate(tasks):
        logger.info("Yielding task %d (%s) for entitled domains: %s", idx, task.get("target_persona"), list(config.entitled_domains or []))
        
        # We must provide a valid mapping_key for each dynamic output
        yield DynamicOutput(
            value=task,
            mapping_key=f"task_{idx}"
        )


def get_datahub_context(datahub_wrapper_url: str) -> str:
    """Fetch the dynamic schema map from Engine D."""
    try:
        response = requests.get(f"{datahub_wrapper_url}/dynamic_context", timeout=3.0)
        response.raise_for_status()
        return response.json().get("schema_map", "")
    except Exception as e:
        logger.warning(f"Could not fetch DataHub schema map: {e}")
        return ""

# ADR-0008 routing outcomes. Distinguishing these three is the load-bearing
# decision: "no_match" routes to the LLM fallback (registry coverage gap is
# something an LLM can attempt), while "infra_error" aborts the subtask
# (masking an infrastructure outage by routing through Engine A would hide
# the very signal ops needs to fix it).
#: Abstention reasons Engine O reports for itself, which the router PASSES THROUGH into
#: `fallback_reason` instead of re-deriving. Every member carries an actionable message
#: written where the fact was known; a reason absent from this set degrades to
#: `subject_unknown` with the ADR-0019 Contract-B rationale.
#:
#: ADDING TO ENGINE O'S VOCABULARY MEANS ADDING HERE. That is the whole point of the set:
#: the previous shape was a ternary on one literal, so a new reason flattened silently and
#: both repos' tests stayed green. Members must also exist in the `fallback_reason` enum
#: that `gateway.py` projects and cortex renders — a value neither side knows displays as
#: nothing, which is the same loss wearing a different coat.
_ENGINE_O_ABSTENTION_REASONS = frozenset({
    "instance_not_found",
    "no_compatible_verbs",
    "domain_scope_excluded",
})

_ROUTING_MATCHED = "matched"
_ROUTING_NO_MATCH = "no_match"
_ROUTING_INFRA_ERROR = "infra_error"


#: WHERE THE RESOLVE LOCK LIVES. Dagster's multiprocess executor forks each `execute_subtask`
#: as a subprocess of the SAME pod, so a POSIX file lock is exactly the right scope: it covers
#: the processes that actually contend and nothing further. A pod-local lock also matches the
#: contention domain — every subtask of a run shares one engine-o.
_RESOLVE_LOCK_PATH = os.getenv("RESOLVE_LOCK_PATH", "/tmp/iagent-resolve.lock")
#: How long a subtask will WAIT for its turn before giving up and calling anyway. Generous,
#: because waiting is cheap and a timeout is not: the wait costs seconds, the timeout costs the
#: whole answer (Contract B sends an ungrounded subject to the generalist).
_RESOLVE_LOCK_WAIT_S = float(os.getenv("RESOLVE_LOCK_WAIT_S", "150"))

#: THE SUPERVISOR'S /resolve BUDGET, IN SECONDS. INTERIM, measured against the model's p100
#: rather than guessed. MEASURED 2026-10-20 (sandbox revision 199, Engine O log 03:30-04:16Z):
#: 55 completed `ClassifyDomainIntent` calls, max 52,553 ms; the 30 s budget missed on two runs
#: whose calls took 33.6 s and 34.5 s. Architect ruling 2026-10-20: "Supervisor limit 60s
#: interim, measured against the model's p100, not guessed."
RESOLVE_SUBJECT_TIMEOUT_S = 60

#: THE SUPERVISOR'S /classify_predicate BUDGET, IN SECONDS. INTERIM, on the same terms as
#: RESOLVE_SUBJECT_TIMEOUT_S. MEASURED 2026-10-24 (sandbox revision 215, Engine O log, walks
#: 05:19-05:52Z): 5 `ClassifyPredicate` calls, max 55,196 ms. The 30 s budget missed all five,
#: and each picked the expected verb after the supervisor had given up. Architect ruling
#: 2026-10-24: "raise to 60s now, same interim as resolution. It's a symptom; 74's call-count
#: cut is the cure."
CLASSIFY_PREDICATE_TIMEOUT_S = 60

#: The reasoning prefix `_resolve_subject` writes when /resolve could not be reached. The
#: generalist fallback reads it to tell "unreachable" from "Engine O answered UNKNOWN".
_RESOLVE_UNREACHABLE_PREFIX = "/resolve unreachable: "

#: The one reply for a routing outage. An unreachable /resolve gives it too, under its own reason
#: (saf on #1025, 12-31): the lookup was attempted and failed, so no abstain sentence is true.
#: NOT NAMED `_ROUTING_…`: every `_ROUTING_` string here is read as a route status (rev-c on #1025).
_OUTAGE_SUMMARY = (
    "Routing service is unavailable. The mesh cannot route "
    "this request right now. Please retry shortly; if the "
    "error persists, the operator should check Engine O, "
    "the Weaviate Predicate collection, and the LLM "
    "endpoint backing ClassifyPredicate."
)


@contextmanager
def _resolve_serialized(context):
    """Hold a pod-wide lock across ONE `/resolve` call.

    THE MEASUREMENT THIS EXISTS FOR (2026-09-05, deployed engine-o, 180s client timeout so the
    chain is visible rather than clipped):

        N=1   median 18.4s   max 22.0s    0/3  over the 30s budget
        N=2   median 26.1s   max 27.8s    0/6  over  -- a 2.2s margin
        N=4   median 35.7s   max 46.6s    9/12 over

    A question decomposes into parallel subtasks that each post `/resolve` at the same moment.
    Engine O's BAML calls run against one Ollama path, so concurrency does not add throughput —
    it adds latency to every caller at once. At N=2 the ordinary shape sits 2.2 seconds inside
    the cliff, which is why it passes cleanly on a quiet cluster and dies under any other load.

    THE BUDGET IS NOT RAISED, AND THAT IS THE POINT. Serializing moves the operating point to
    N=1, where 30s has eight seconds of real margin. Raising the budget instead would pick a
    number against a load nobody is holding fixed — at N=4 the max was 46.6s.

    THE WAIT IS OUTSIDE THE TIMED CALL, which is the whole mechanism. Each caller's 30s starts
    when it acquires, so the second subtask sees N=1 latency rather than queue-plus-service.
    Measured cost: about nine seconds of wall clock on a decomposed question.

    DEGRADES OPEN, on the same discipline as every other guard here. A lock that cannot be
    taken — no fcntl, unwritable path, or the wait elapsing — yields anyway. Serialization is
    an optimisation of contention, and failing to obtain it must never be worse than the
    unserialized behaviour it replaces.
    """
    fd = None
    acquired = False
    try:
        import fcntl  # noqa: PLC0415 — POSIX only; absent on dev machines, hence the guard
        fd = os.open(_RESOLVE_LOCK_PATH, os.O_CREAT | os.O_RDWR, 0o666)
        deadline = time.time() + _RESOLVE_LOCK_WAIT_S
        waited_from = time.time()
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except OSError:
                if time.time() >= deadline:
                    context.log.warning(
                        "resolve_lock NOT acquired after %.0fs — calling anyway. The call may "
                        "contend and time out; that is strictly the old behaviour, not a new "
                        "failure.", _RESOLVE_LOCK_WAIT_S,
                    )
                    break
                time.sleep(0.25)
        if acquired:
            waited = time.time() - waited_from
            if waited > 1.0:
                context.log.info(
                    "resolve_lock waited %.1fs for its turn — this is the serialization "
                    "working, not a stall. The 30s budget starts now.", waited,
                )
    except Exception as exc:  # noqa: BLE001
        context.log.info("resolve_lock unavailable (%s) — proceeding unserialized", exc)
    try:
        yield
    finally:
        if fd is not None:
            try:
                if acquired:
                    import fcntl  # noqa: PLC0415
                    fcntl.flock(fd, fcntl.LOCK_UN)
            except Exception:  # noqa: BLE001, S110 — releasing must never mask the call's result
                pass
            try:
                os.close(fd)
            except Exception:  # noqa: BLE001, S110
                pass


def _resolve_subject(
    context,
    user_query: str,
    domain: str | None,
    entity_refs: List[str] | None = None,
    domains: List[str] | None = None,
    user_email: str = "",
    *,
    trace_id: str = "",
    session_id: str = "",
) -> tuple[str, float, str, str, list, str | None, str, list, dict]:
    """Ask Engine O's /resolve for the subject ontology class.

    /resolve does vector-recall (Weaviate hybrid over OntologyClass) +
    LLM-precision (ClassifyDomainIntent via TypeBuilder dynamic enum).
    Returns ``(subject_uri, confidence, reasoning, instance_id)``. On
    failure or UNKNOWN return ``("UNKNOWN", 0.0, "<reason>", "")`` so
    the downstream predicate classifier still runs against the raw query.

    ``entity_refs`` are the named-entity tokens /route_intent's BAML
    ExtractIntent surfaced from the user's query. They're plumbed
    through to /resolve as the over-fire guard for the precedence-fix
    branch there: when Weaviate hybrid + SPARQL fallback BOTH return
    zero class candidates AND entity_refs is non-empty, /resolve fans
    them out to the registered mesh:resolveInstance providers BEFORE
    declaring UNKNOWN. Closes the [[recipe-v2-preemption-gap]] failure
    mode the 2026-06-25 "who owns customer 360" surface exposed:
    engine_d would have returned Customer 360 at score 1.0 if asked,
    but the phone book was gated on class recall succeeding first, so
    it never fired.

    Subject classification was the missing leg of SPO routing for years
    (ADR-0004 proposed it; ADR-0009 Step F'.6 simplified it away). With
    the predicate side now using the same vector-recall + LLM-precision
    pattern (/classify_predicate), restoring this call gives the LLM
    classifier real SPO context — it picks a verb that's a sensible
    operation ON THE RESOLVED SUBJECT, not just lexically adjacent to
    the query text.

    The 4th return value, ``instance_id``, is the URN of the resolved
    instance when /resolve's provenance fan-out succeeded (e.g. Engine D
    matched a catalog dataset, Engine E matched a maintenance instance,
    Engine E's DMC capability matched a data module). Empty string when
    no instance matched (``provenance.instance_resolved=false``) or
    when /resolve was unreachable.

    The instance_id is propagated downstream in the dispatch payload so
    execution-layer engines (specifically Engine DA's data fetch) query
    the SAME URN that /resolve produced, rather than fabricating one
    from training data or `dynamic_schema_map` context. The fabrication
    pathway was the bug this thread closes (see deploy checklist §4 and
    state doc 2026-06-16 Tier-3 fix entry).

    The element before it, ``model_class``, is the class the subject model call chose
    (``provenance.llm_guess``), or ``""`` when no model call's class is recorded. It differs from
    the first element only when the lookup replaced it. Read by the give-way after the verb is
    chosen (``GIVE_WAY_FLAG``), and by nothing else.

    The LAST element, ``instance_read``, is what the resolver READ and how the match ended:
    ``{"identifier", "match", "detail"}`` from ``provenance.instance_identifier`` (the text
    the model took as a name, NOT the resolved id), ``provenance.instance_match``
    (exact|fuzzy|mixed|not_specific|empty|...) and ``provenance.instance_detail``. Each is
    ``""`` when absent, and all three are ``""`` on the unreachable path. DISPLAY AND
    MEASUREMENT ONLY: nothing routes, falls back or authorizes on it.
    """
    try:
        payload: Dict[str, Any] = {
            "query": user_query,
            # `domain` retained for backward-compat with Engine O's
            # ResolveRequest. `domains` (list, NEW 2026-06-28) is the
            # query-driven fix: when populated, Engine O scopes the
            # OntologyClass pool to the UNION of these and lets the
            # LLM pick the best match across them. Routes by query
            # within the entitlement scope instead of locking to
            # entitled_domains[0]. See
            # [[failure-mode-pluralism-in-fixes]] for the
            # diagnose-each-mechanism rationale.
        }
        if domain:
            payload["domain"] = domain
        if domains:
            payload["domains"] = list(domains)
        if entity_refs:
            payload["entity_refs"] = list(entity_refs)
        # ADR-0025 ontology-IRI namespace: thread the caller's entitlement key
        # (email) so Engine O's can_view candidate-filter can discriminate on the
        # subject. Empty is honest-absent → deny-by-default on compartmented
        # classes at the seam. Identity-reaches-enforcement-point prereq.
        if user_email:
            payload["user_email"] = user_email
        # SERIALIZED. The wait happens OUTSIDE this call, so the 30s below starts when this
        # subtask gets its turn rather than while it queues. See _resolve_serialized.
        _tok = _caller_token_for(context, user_email, "resolve")
        with _resolve_serialized(context):
            resp = requests.post(
                f"{ONTOLOGY_SVC_URL}/resolve",
                json=payload,
                **_leg_headers(_tok, trace_id, session_id),
            # 15s was too tight under realistic engine-o load: BAML's
            # ClassifyDomainIntent runs ~5-10s, Recipe v2's
            # instance-resolution fan-out adds 3-5s for engine_d's
            # DataHub call, and a warm-but-busy engine-o can stack
            # these past 15s. Caught 2026-06-24 when an analytical
            # query timed out at this layer and got incorrectly
            # routed through ADR-0019 Contract B to the generalist
            # fallback — verb registry had the correct specialist
            # but never got consulted. 30s gives comfortable
            # headroom while still bounding the worst case well
            # under the supervisor's 1800s per-engine call ceiling.
                # MEASURED 2026-09-05, and the comment above was wrong about "comfortable
                # headroom": at N=1 the median is 18.4s and the max 22.0s, so 30s has about
                # eight seconds of real margin ONCE SERIALIZED. Unserialized at N=2 the median
                # was 26.1s -- a 2.2s margin -- and at N=4, 9 of 12 draws exceeded it. The
                # budget is not raised, because serializing is what makes 30s honest.
                #
                # RAISED TO 60 s 2026-10-20 on the p100 measurement: 55 completed
                # ClassifyDomainIntent calls, max 52,553 ms, and the 30 s budget missed on
                # two runs (33.6 s, 34.5 s). Interim, per the architect ruling.
                timeout=RESOLVE_SUBJECT_TIMEOUT_S,
            )
        resp.raise_for_status()
        data = resp.json()
    except CallerIdentityUnavailable:
        # NEVER ABSORBED. Degrading to subject UNKNOWN would answer the person's question as
        # the service, the silent fallback this exception exists to prevent.
        raise
    except Exception as exc:
        context.log.warning(
            "resolve_subject failed for query=%r: %s — predicate classifier "
            "will see subject_uri=UNKNOWN",
            user_query, exc,
        )
        # 7-tuple: empty candidates on the unreachable path (no pool
        # was computed), abstention_reason=None (an infra reach failure
        # is NOT a structural instance-not-found), instance_label="" (no
        # instance resolved). Keeps arity uniform with the success path —
        # the caller unpacks all of it at once.
        return (
            "UNKNOWN", 0.0, f"{_RESOLVE_UNREACHABLE_PREFIX}{exc}", "", [], None, "", [], "",
            {"identifier": "", "match": "", "detail": ""},
        )

    provenance = data.get("provenance") or {}
    return (
        str(data.get("resolved_uri") or "UNKNOWN"),
        float(data.get("confidence_score") or 0.0),
        str(data.get("reasoning") or ""),
        str(provenance.get("instance_id") or ""),
        # 2026-07-02 (decision-path visualizer Part 0): the full
        # subject-class candidate pool with scores — winner AND losers.
        # /resolve now returns this (previously computed + discarded).
        # Threaded into telemetry so the decision-path resolver stage
        # can render what lost and by how much.
        list(data.get("candidates") or []),
        # 2026-07-03 (abstention-gate arc): Engine O's STRUCTURAL gate
        # sets provenance.abstention_reason="instance_not_found" when the
        # query named a specific individual (form) the phone book was
        # asked about and genuinely doesn't know (fact). Surfaced here so
        # the UNKNOWN branch below distinguishes "you named X, no provider
        # knows it" (instance_not_found) from a plain unresolved subject
        # (subject_unknown) — and carries the actionable message
        # (already in `reasoning`) instead of a bare UNKNOWN.
        str(provenance.get("abstention_reason") or "") or None,
        # 2026-07-10 (answer-first instance headline): the FRIENDLY label
        # of the resolved instance (e.g. "Customer 360"), which the
        # resolver returns in provenance ALONGSIDE the URN but the
        # supervisor previously discarded at this tuple — a
        # [[resolution-discard-pattern]] instance. Threaded so the answer
        # summary can lead with the specific thing (instance · verb) not
        # the category (class · verb). Empty when no instance resolved
        # (set/type-level query) → summary correctly falls back to the
        # class label.
        str(provenance.get("instance_label") or ""),
        # 2026-09-05 (eligibility trace): the CLASSES engine-o's productive-option gate
        # removed from the grounding pool, with the gate and reason. `candidates` above is
        # what survived, and the two are indistinguishable without this — a pool that lost
        # its only answerable class looks exactly like a thin pool. Merged with the
        # supervisor's own verb-level records so both layers render as one list.
        list(data.get("excluded") or []),
        # The subject model call's own class, which the lookup may have replaced.
        str(provenance.get("llm_guess") or ""),
        # What the resolver READ as a name and how the match ended. Passed as engine O gave
        # it; absent is "" (never "empty", which means asked and found nothing).
        {
            "identifier": str(provenance.get("instance_identifier") or ""),
            "match": str(provenance.get("instance_match") or ""),
            "detail": str(provenance.get("instance_detail") or ""),
        },
    )


def _find_compatible_verbs(
    context,
    subject_uri: str,
    entitled_domains: List[str],
    user_email: str = "",
) -> tuple[list[dict] | None, str | None]:
    """ADR-0018 addendum (proper SPO). Ask Engine O which predicates can
    operate on this subject according to Neo4j (the compatibility
    reasoner). Returns ``(verbs, error_or_None)``.

    Empty list = no verb whose registered ``input_uri`` covers this
    subject's class chain (caller routes to generalist fallback).
    ``error`` is a non-fatal message (e.g., Neo4j hiccup) — the caller
    treats it as "couldn't check; fall back to unconstrained classifier".
    """
    # THE CALL MOVED to `iagent.verb_lookup` so the BFF's direct re-ask uses the SAME
    # verifier rather than a second copy. This wrapper keeps the supervisor's own contract:
    # it logs, because a Dagster op's failure is only visible in its log, and the direct path
    # has a different reporting surface. The DECISION about what a failed check means stays
    # here too, because the two callers genuinely differ — this one falls through to
    # unconstrained classification, the direct path falls back to the full run.
    # THE PERSON'S OWN TOKEN, redeemed for this leg like every other engine-O call: engine O binds
    # the person and their grants from the verified token and ignores the body's, so a lookup
    # without it is read as anonymous (no grant). "" for a service run, which then sends none.
    _tok = _caller_token_for(context, user_email, "find_compatible_verbs")
    verbs, err = _lookup_compatible_verbs(
        subject_uri, list(entitled_domains or []), ontology_url=ONTOLOGY_SVC_URL,
        on_behalf_of=user_email, **({"headers": {"Authorization": f"Bearer {_tok}"}} if _tok else {}),
    )
    if err is not None:
        context.log.warning(
            "_find_compatible_verbs failed for subject_uri=%s: %s — "
            "falling through to unconstrained predicate classification",
            subject_uri, err,
        )
    return verbs, err




#: THE DISPOSAL VOCABULARY, written once. Four literals lived at four sites — the writer's
#: default, the arity gate's value, the reader's comparison in `_abstention_note`, and
#: engine-o's own record in another service. Renaming the writer's would leave the reader
#: comparing against a value nobody emits: the note goes permanently empty, every abstention
#: silently loses its explanation, and no test fails, because a test that HAND-WRITES the
#: record writes the old literal too.
#:
#: Found by transfer, 2026-09-05: the engine-cost lane's scenario-identity defect was one
#: literal with two meanings, and its seal passed because it asserted at a value the system
#: never operates at. Same shape, different lane.
DISPOSAL_REMOVED = "removed"
DISPOSAL_FLAGGED = "flagged"


def _abstention_note(trace: list[dict] | None) -> str:
    """The sentence that separates "nothing fit" from "something fit and was excluded".

    THE TWO READ IDENTICALLY TODAY and they are not the same failure. "No verb is compatible
    with this subject" means the system genuinely cannot answer that question about that
    thing — nothing the caller says will help. "One verb fit and a gate removed it" is very
    often a cue the caller can act on: name an instance, ask under the other domain, rephrase
    with the thing the verb needs. Returning the same words for both spends the user's next
    turn on a guess.

    Empty string when nothing was excluded, so the caller concatenates unconditionally and a
    clean abstention keeps exactly the wording it had.
    """
    removed = [r for r in (trace or []) if r.get("disposal") == DISPOSAL_REMOVED]
    if not removed:
        return ""
    parts = []
    for r in removed[:3]:
        name = str(r.get("uri") or "").rsplit("#", 1)[-1].rsplit("/", 1)[-1]
        parts.append(f"{name} (excluded by {r.get('gate')}: {r.get('reason')})")
    more = f" and {len(removed) - 3} more" if len(removed) > 3 else ""
    return (
        " Something DID fit and was removed before the choice was made: "
        + "; ".join(parts) + more + "."
    )


def _eligibility_record(
    uri: str, gate: str, reason: str, *, kind: str = "verb", disposal: str = DISPOSAL_REMOVED
) -> dict:
    """One structured line of the eligibility trace — what a gate did to a candidate.

    WHY THIS EXISTS. Eligibility gates remove candidates SILENTLY, and the record afterwards
    shows only what survived. So an abstention over a pool of one reads as "the classifier
    wasn't sure" when the truth is "the gate deleted the answer before the classifier saw
    it" — two failures needing opposite remedies, and nothing downstream could tell them
    apart. Measured 2026-09-04: `planCapabilityPath` was removed by the arity gate, leaving
    `planMaturityGrid`, which does not answer "what is the capability path". The classifier
    honestly returned UNKNOWN and the HUD said "no confident action".

    DISPOSAL IS TWO-VALUED BECAUSE THE ARITY GATE STOPPED REMOVING. It now marks a
    single-asset verb `needs_instance` and KEEPS it, so a trace with only `removed` could not
    describe the very gate that motivated the trace. `flagged` is a candidate that survived
    carrying a condition — the reason an ask is owed — and it is what lets a surface say
    "needs an instance" rather than inferring it from a slot that happens to be unfilled.

    KIND spans two layers on purpose: engine-o's productive-option gate removes CLASSES from
    the grounding pool, and the supervisor's gates remove VERBS. One vocabulary, because a
    reader asking "why is there no answer" does not know which layer ate the option, and a
    trace that covers one layer sends them to the wrong place with confidence.
    """
    return {
        "kind": kind,
        "uri": uri or "",
        "gate": gate,
        "disposal": disposal,
        "reason": reason,
    }


def _filter_verbs_by_argument_fit(
    compatible_verbs: list[dict], available_args: set[str] | None
) -> tuple[list[dict], list[dict]]:
    """Structural ARGUMENT-FIT gate — the last term of the verb-eligibility
    intersection (domain ∩ arity ∩ argument-fit ∩ permission).

    A verb that POSITIVELY declares ``required_args`` (argument keys it cannot
    run without — e.g. filterByTag needs "tag") is ineligible for a query that
    does not PROVIDE those args: it was never a candidate, so the classifier can
    never pick a verb it can't satisfy. Drop a verb iff its ``required_args`` are
    a NON-empty set NOT ⊆ the query's ``available_args``. Verbs with empty/absent
    ``required_args`` are ALWAYS kept (unconstrained).

    CONSERVATIVE, exactly like the arity gate: ``available_args is None`` means
    "no typed-argument signal for this query" → NEVER exclude (return everything).
    So until (a) verbs declare ``required_args`` AND (b) the query surfaces a
    typed-arg set, this gate is INERT — it can only ever remove a verb we are
    CONFIDENT cannot be satisfied, never over-restrict on a missing signal (the
    same "null = never excluded, incomplete backfill never over-restricts"
    discipline the arity gate uses). PURE — no LLM, no network.

    ``available_args`` is the extension point: today the supervisor has only
    untyped ``entity_refs`` (values, not arg keys), so it passes ``None`` (inert).
    When a typed-argument extraction lands (arg-key → value), pass its key set
    here and the gate activates with zero change to this logic or its callers.
    """
    if available_args is None or not compatible_verbs:
        return compatible_verbs, []
    kept: list[dict] = []
    dropped: list[dict] = []
    for v in compatible_verbs:
        required = {str(a) for a in (v.get("required_args") or []) if str(a).strip()}
        if required and not required.issubset(available_args):
            dropped.append(v)
        else:
            kept.append(v)
    return kept, dropped




def _classify_route(
    context,
    user_query: str,
    entitled_domains: List[str],
    routing_domain: str | None,
    entity_refs: List[str] | None = None,
    user_email: str = "",
    pre_resolved: Dict[str, Any] | None = None,
    *,
    trace_id: str = "",
    session_id: str = "",
) -> tuple[str, Dict[str, Any] | None, dict]:
    """Three-stage SPO routing per ADR-0018 + ADR-0019: /resolve →
    /find_compatible_verbs → /classify_predicate.

    The middle step is the load-bearing addition (ADR-0018 addendum):
    Neo4j returns the verbs whose registered ``input_uri`` covers the
    resolved subject's class chain (via ``subClassOf*``).
    /classify_predicate is then constrained to that subset — the LLM
    cannot pick an incompatible (subject, verb) pair because the
    offending verb never enters its enum.

    ADR-0019 Contract B: when ``/resolve`` returns ``UNKNOWN`` the
    router short-circuits to ``NO_MATCH`` *immediately*, with no LLM
    call. The prior fallthrough-to-unconstrained-classification path
    is the verb-only regression shape that caused the trigger
    incident; with no subject grounding the only sound route is the
    Engine A generalist (ADR-0008). The structural defense is
    "the LLM is not asked to pick a verb for a subject the graph
    didn't recognize" — confirmed by the routing-fallback test that
    asserts ``classify_predicate`` was not called for the
    UNKNOWN-subject branch.

    Returns ``(status, predicate_or_none, telemetry_dict)``.
    """
    # `routing_domain` is the legacy single-string fallback Engine O
    # still accepts for backward-compat. `entitled_domains` is the
    # NEW (2026-06-28) query-driven path: Engine O scopes the
    # OntologyClass pool to the UNION of these and lets the LLM pick
    # across them. Without this, the resolver was locked to
    # entitled_domains[0] regardless of query, funneling every query
    # for a multi-entitlement user through the SAME domain. See
    # [[failure-mode-pluralism-in-fixes]] for the fix-sequencing
    # rationale (this is Bug A; PROV contamination is Bug B,
    # diagnosed separately).
    # -- THE PRE-RESOLVED ROUTE: AN ANSWERED ASK IS NOT A NEW QUESTION -----------------
    #
    # MEASURED 2026-09-07 on a real pair: an ask and the pick that answered it both resolved
    # to `mesh:planCapabilityPath`, and the pick paid /plan + /resolve + /classify_predicate
    # to re-derive the verb the ask had already established. That is the entire cost of
    # answering a menu, and none of it buys anything.
    #
    # WHAT IS SKIPPED AND WHAT IS NOT. /resolve and /classify_predicate are skipped: both are
    # LLM calls that would re-answer settled questions. /find_compatible_verbs is NOT - it is
    # the eligibility verifier, it is a graph read rather than a model call, and it is the
    # authority on dispatch coordinates anyway. Entitlements change, engines are retired, the
    # TTL is re-primed; a verb that was eligible when the ask was posed may not be eligible
    # now, and routing to a remembered verb without re-checking is a cache with no
    # invalidation.
    #
    # EVERY FAILURE FALLS THROUGH TO THE FULL PATH rather than abstaining. The worst outcome
    # of a miss here is a slow answer, which is exactly what the user has today.
    if pre_resolved and pre_resolved.get("subject_uri") and pre_resolved.get("verb_iri"):
        _pre_subject = str(pre_resolved["subject_uri"])
        _pre_verb = str(pre_resolved["verb_iri"])
        _pre_verbs, _pre_err = _find_compatible_verbs(
            context, _pre_subject, list(entitled_domains), user_email=user_email,
        )
        # THE ARITY GATE RUNS HERE TOO, and forgetting it is the enumeration law biting a
        # site I added myself. `needs_instance` is not a property of the verb record as
        # Neo4j returns it - `_filter_verbs_by_arity` puts it there, and the dispatch
        # precondition downstream ABSTAINS on a flagged verb with no askable slot. Reading
        # `_pre_truth.get("needs_instance")` without running the filter first would have
        # found nothing, every time, silently: a single-asset verb would dispatch against a
        # set query on the pre-resolved path while the normal path correctly asked.
        _pre_instance = str(pre_resolved.get("subject_instance_id") or "")
        # ── THE ASK'S EMPTY INSTANCE MUST NOT DECIDE THE ANSWER TURN ────────────────────────
        #
        # `_pre_resolved_from_ask` builds this route from the ASK artifact, where by construction
        # nothing was bound — so `subject_instance_id` is empty there and rides forward onto the
        # turn that finally supplies one. Measured on artifact-2-1789404372153: the pick bound
        # `program_id: NP-MERIDIAN`, `not _pre_instance` still reported SET, the verb was flagged
        # `needs_instance`, and the dispatch abstained FOR THE REASON THE ASK HAD JUST BEEN
        # ANSWERED. `invincible-agent-22`'s finding, and it is every engine's, not graph-host's.
        #
        # THE NAMES ARE DERIVED FROM THE CARRIED SET, not passed as a list. The gateway forwards
        # the provenance-keyed union `_accumulated_slots` walks out of the lineage, so the ask
        # turn and the answer turn share one payload shape.
        from iagent_pure.verb_eligibility import (  # noqa: PLC0415
            promotable_instance_from_slots,
            turn_is_set_shaped,
        )
        _pre_bound = {str(k) for k in (pre_resolved.get("accumulated_slots") or {})}
        _pre_arity_flagged: list = []
        if _pre_verbs:
            # PER VERB, because the gate is a property of the VERB'S DECLARATION rather than of
            # the turn. `turn_is_set_shaped` reads the verb's own slots: one that is both
            # `required` and a `referent` is the slot that makes the verb single-arity AND the
            # slot whose binding supplies the instance.
            #
            # A VERB DECLARING NO SUCH SLOT IS UNAFFECTED BY CONSTRUCTION, and that is the gate
            # rather than a branch someone could later simplify away. It matters because three
            # engines of four never pass `arity` at registration, and `subject_instance_id`
            # reaches the generalist fallback as `resolved_instance_id` — after which Engine A
            # does NOT re-resolve. An ungated promotion would change Engine A's behaviour on
            # every cost, finance and safety verb as a side effect of repairing graph-host.
            # The call is UNCHANGED except for its second argument: `turn_is_set_shaped` is a
            # strict refinement of `not _pre_instance` — with no bound slots known it returns
            # exactly that — so the flagging, the `needs_instance` mutation and the kept-not-
            # excluded disposal all stay the gate they already were.
            _kept, _pre_arity_flagged = [], []
            for _cv in _pre_verbs:
                _one, _flagged = _filter_verbs_by_arity(
                    [_cv], turn_is_set_shaped(_pre_instance, _cv, _pre_bound),
                )
                _kept.extend(_one)
                _pre_arity_flagged.extend(_flagged)
            _pre_verbs = _kept
        _pre_truth = next(
            (cv for cv in (_pre_verbs or []) if cv.get("verb_iri") == _pre_verb),
            None,
        )
        if _pre_truth is not None:
            _pre_predicate = _predicate_from_compat_record(_pre_truth)
            if _pre_truth.get("needs_instance"):
                _pre_predicate["needs_instance"] = True
            # NO CLASSIFIER RAN, so there is no classifier confidence to report. The
            # threshold this feeds guards against a low-confidence LLM verb pick; here the
            # verb was not picked by an LLM at all - it was carried from a decision the user
            # acted on and re-confirmed against the compat-walk one line above. Reporting a
            # fabricated 0.9-ish score would be the worse lie.
            _pre_predicate["score"] = 1.0
            # ── THE RECORD MUST SAY WHAT HAPPENED ───────────────────────────────────────────
            #
            # The gate above now reads the chain's bound slots; without this the RECORD still
            # did not. A turn that bound `program_id` from an offered menu projected
            # `instance_resolved: false` with an empty identifier - a resolved turn reporting as
            # unresolved, which is a self-consistent false record and therefore invisible to any
            # consistency check (R-056: both halves derive from this one field).
            #
            # PROMOTION IS GATED ON PROVENANCE, NOT ON SHAPE, because this field does not stop
            # at the projection - it reaches the generalist fallback as `resolved_instance_id`
            # and Engine A does NOT re-resolve. `picked` and `filled` have been past a validator
            # (a menu this system enumerated; the slot filler resolving against the graph).
            # `supplied` has not, and is refused: promoting it would have an engine act on an
            # unchecked caller string. `spoken` is excluded pending a ruling - see
            # NON_PROMOTABLE_SLOT_SOURCES, where every source carries its reason.
            #
            # AN ALREADY-RESOLVED SUBJECT WINS. If the ask genuinely carried an instance there is
            # nothing to promote, and overwriting it with a slot value would be this defect in
            # the other direction.
            _promoted = None
            if not _pre_instance:
                _promoted = promotable_instance_from_slots(
                    _pre_truth, pre_resolved.get("accumulated_slots") or {},
                )
                if _promoted:
                    context.log.info(
                        "instance_promoted verb_iri=%s slot=%s source=%s - the record now "
                        "reports the instance this turn bound",
                        _pre_verb, _promoted[1], _promoted[2],
                    )
            context.log.info(
                "routing_decision PRE-RESOLVED subject_uri=%s verb_iri=%s "
                "compatible_count=%d - /resolve and /classify_predicate skipped",
                _pre_subject, _pre_verb, len(_pre_verbs or []),
            )
            return _ROUTING_MATCHED, _pre_predicate, {
                "subject_uri": _pre_subject,
                "subject_confidence": 1.0,
                "subject_reasoning": "carried from the ask this turn answers",
                "subject_candidates": [],
                # WHAT THE ARITY GATE FLAGGED, not `[]`. An empty trace beside a
                # confident route reads as "nothing was excluded", which is the
                # plausible-negative shape: indistinguishable from a gate that never ran.
                "eligibility_excluded": [
                    _eligibility_record(
                        str(v.get("verb_iri") or ""), "arity", "needs_instance",
                        disposal=DISPOSAL_FLAGGED,
                    )
                    for v in _pre_arity_flagged
                ],
                "fallback_reason": None,
                # NO /classify_predicate ON THIS PATH, carried from a prior turn's resolution
                # — the same shape `direct_dispatch.py` records for a pre-resolved dispatch.
                "reason_code": "pre_resolved",
                "subject_instance_id": (
                    _pre_instance or (_promoted[0] if _promoted else "")
                ),
                "subject_instance_label": str(
                    pre_resolved.get("subject_instance_label") or ""
                ),
                # No resolver ran on this path, so nothing was read: "" (never "empty").
                "subject_extracted_identifier": "",
                "subject_instance_match": "",
                "subject_instance_detail": "",
                "compatible_verb_iris": [
                    cv.get("verb_iri") for cv in (_pre_verbs or [])
                ],
                "compatible_verbs": _pre_verbs,
                "neo4j_find_error": _pre_err,
                "verb_iri": _pre_verb,
                "verb_confidence": 1.0,
                # No /classify_predicate on this path — recorded rather than inferred.
                "classify_called": False,
                "verb_reasoning": "carried from the ask this turn answers",
                "candidate_verbs": [_pre_verb],
                # SAYS SO IN THE RECORD. Without this the decision panel shows a confident
                # route with an empty candidate pool and no way to tell that from a
                # classifier that considered exactly one option - the reads-as-deliberate
                # shape this repo keeps finding at render seams.
                "pre_resolved": True,
            }
        context.log.info(
            "pre-resolved route REJECTED subject_uri=%s verb_iri=%s (find_err=%s) - "
            "the ask's verb is no longer compatible; routing the full path",
            _pre_subject, _pre_verb, _pre_err,
        )

    (
        subject_uri, subject_conf, subject_reason, subject_instance_id,
        subject_candidates, subject_abstention_reason, subject_instance_label,
        subject_excluded, model_class, instance_read,
    ) = _resolve_subject(
        context,
        user_query,
        routing_domain,
        entity_refs=entity_refs,
        domains=list(entitled_domains) if entitled_domains else None,
        user_email=user_email,
        trace_id=trace_id,
        session_id=session_id,
    )

    # ADR-0019 Contract B — UNKNOWN-subject short-circuit. No
    # /find_compatible_verbs (would be empty), no /classify_predicate
    # (would be unconstrained and could emit a confident wrong verb).
    # The honest answer is the generalist; route there directly.
    if subject_uri == "UNKNOWN":
        # Abstention-gate arc (2026-07-03): Engine O's structural gate may
        # have marked this UNKNOWN as an INSTANCE-NOT-FOUND — the query
        # named a specific individual (form) the phone book was asked
        # about and genuinely doesn't know (fact). That's a distinct,
        # closed-enum fallback_reason from a plain unresolved subject, and
        # it carries an ACTIONABLE message ("you named X; no provider
        # knows it") that Engine O already put in `subject_reason`. A bare
        # UNKNOWN would leave the user nowhere to go; honest-empty is only
        # honest if it says what to do.
        # ENGINE O'S OWN ABSTENTION VOCABULARY, PASSED THROUGH RATHER THAN RE-DERIVED.
        # This was a ternary on a single value, so every other reason Engine O could
        # report flattened to `subject_unknown` — the resolution-discard shape at the
        # routing boundary, which this repo has now removed twice at the render seam and
        # once here. The post-preemption productivity check (a subject that RESOLVED and
        # carries no verb in scope, reported as `no_compatible_verbs`) would have arrived
        # as `subject_unknown` while both sides passed their own tests.
        #
        # A set, not a chain of comparisons, so the next addition is one line in one place
        # instead of a third site that can be missed.
        _engine_o_explained = subject_abstention_reason in _ENGINE_O_ABSTENTION_REASONS
        _fb_reason = (
            subject_abstention_reason if _engine_o_explained else "subject_unknown"
        )
        context.log.info(
            "routing_decision subject_uri=UNKNOWN subject_conf=%s "
            "fallback_reason=%s → generalist fallback (ADR-0019 Contract "
            "B: no LLM call without subject grounding)",
            subject_conf, _fb_reason,
        )
        return _ROUTING_NO_MATCH, None, {
            "subject_uri": "UNKNOWN",
            "subject_confidence": subject_conf,
            "subject_reasoning": subject_reason,
            "subject_candidates": subject_candidates,
            "subject_extracted_identifier": instance_read["identifier"],
            "subject_instance_match": instance_read["match"],
            "subject_instance_detail": instance_read["detail"],
            # ENGINE-O'S CLASS-LEVEL REMOVALS REACH HERE TOO. The verb gates have not run
            # on this path, but the productive-option gate has — and a class it removed is
            # a live reason the subject came back UNKNOWN. Omitting the key on the branch
            # where grounding FAILED would blind the trace on the case it most needs to
            # explain.
            "eligibility_excluded": list(subject_excluded or []),
            # Structured fallback reason (decision-path Part 0): the
            # subject didn't ground at all. Distinct from "grounded but
            # no verb", from "verbs exist but your domain scope excluded
            # them" (domain_scope_excluded, the deny primitive's data
            # shadow), and — new (abstention-gate arc) — from
            # "instance_not_found" (a NAMED individual the registry
            # doesn't know, decided structurally, not by LLM sampling).
            # See the fallback_reason enum vocabulary in the module
            # docstring — this is a closed-enum ADDITION, not a reuse.
            "fallback_reason": _fb_reason,
            # THE ROUTE'S OWN VERDICT, same value as `_fb_reason` — it is already drawn from
            # Engine O's closed abstention vocabulary (or `subject_unknown`), which is the
            # same closed set `ROUTE_REASON_CODES` reuses rather than re-coining.
            "reason_code": _fb_reason,
            "verb_iri": "UNKNOWN",
            "verb_confidence": 0.0,
                # No /classify_predicate on this path — recorded rather than inferred.
                "classify_called": False,
            "verb_reasoning": (
                # Every reason in Engine O's vocabulary carries an ACTIONABLE
                # message and it passes through verbatim — "you named X, no
                # provider knows it", or "I found X and nothing here answers
                # about an X". The generic UNKNOWN has no such message, and only
                # then does the ADR-0019 Contract-B rationale apply. Widening the
                # reason set without widening this would have discarded the new
                # message and shown the boilerplate instead.
                subject_reason
                if _engine_o_explained
                else (
                    "ADR-0019 Contract B: /resolve returned UNKNOWN, so the "
                    "router short-circuits to the generalist without asking "
                    "the LLM to pick a verb. Confident specialist routing "
                    "without subject grounding is the regression shape "
                    "ADR-0019 deletes."
                )
            ) + _abstention_note(subject_excluded),
            "candidate_verbs": [],
            "compatible_verb_iris": [],
        }

    compatible_verbs, find_err = _find_compatible_verbs(
        context, subject_uri, entitled_domains, user_email=user_email,
    )

    # ARITY GATE (query-shape eligibility, ADR-0008 follow-up). Query-arity
    # comes from the abstention arc's own signal: the subject resolved to a
    # CLASS with no specific instance (subject_instance_id empty) → a
    # SET/collection query → single-asset verbs cannot answer it as asked.
    #
    # ⛔ THIS COMMENT SAID "REMOVE ... BEFORE THE CLASSIFIER SEES THEM" AND THE GATE STOPPED
    # REMOVING ON 2026-09-04. It FLAGS `needs_instance` and KEEPS the verb as a candidate —
    # see `filter_verbs_by_arity`, whose docstring carries the H06 ruling: excluding the only
    # verb that fits abstains FOR THE REASON IT WOULD HAVE ASKED ABOUT. The comment survived
    # the change describing the opposite disposal, directly above code doing the new one, and
    # a stale claim is pre-authenticated: it was true when written and reads as true now.
    #
    # Verbs with arity set/any/null are unflagged (null = unclassified → never over-flagged
    # during backfill). Runs only when subject != UNKNOWN (abstention already short-circuited
    # nothing-resolved above), so "no instance" here means class-only/set, NEVER abstention —
    # the two gates read the resolution signal consistently. Deterministic, no LLM; composes
    # with the domain scope into the (domain ∩ arity) eligibility intersection the enforcement
    # arc extends with permission.
    # THE ELIGIBILITY TRACE. Accumulated across every gate, carried on telemetry into the
    # routing materialization, and rendered by the decision path — so a removed candidate
    # leaves evidence instead of a shorter list. Declared here, before the first gate, so a
    # gate added later has somewhere to write and cannot quietly skip it.
    # Seeded with engine-o's CLASS-level removals so the trace spans both layers: a reader
    # asking "why is there no answer" does not know whether a class or a verb was eaten.
    _eligibility_trace: list[dict] = list(subject_excluded or [])
    if compatible_verbs:
        query_is_set = not subject_instance_id
        compatible_verbs, _arity_dropped = _filter_verbs_by_arity(
            compatible_verbs, query_is_set,
        )
        if _arity_dropped:
            context.log.info(
                "arity_gate subject_uri=%s set_query=%s FLAGGED %d single-asset "
                "verb(s) needs_instance (kept as candidates; the disposition "
                "asks rather than the gate excluding): %s",
                subject_uri, query_is_set, len(_arity_dropped),
                [v.get("verb_iri") for v in _arity_dropped],
            )
            _eligibility_trace.extend(
                _eligibility_record(
                    str(v.get("verb_iri") or ""), "arity", "needs_instance",
                    disposal=DISPOSAL_FLAGGED,
                )
                for v in _arity_dropped
            )

        # ARGUMENT-FIT GATE — the last term of the eligibility intersection
        # (domain ∩ arity ∩ argument-fit ∩ permission). Drops verbs whose
        # POSITIVELY-declared required_args the query cannot supply. Composes
        # after arity, same pure-structural discipline.
        #
        # available_args is None TODAY (INERT — proven inert by the routing
        # fixtures): the supervisor has only untyped entity_refs (VALUES), and
        # resolving a value to a typed arg-key ("is this entity_ref a tag?")
        # needs a vocabulary (e.g. the DataHub tag-vocab) that arrives WITH the
        # concrete arg-requiring verb. That resolver is the PLUGGABLE piece — it
        # is NOT baked here as a naive entity_refs string-match (which would be
        # wrong once a real tag-verb registers). The filter takes an already-
        # resolved arg-KEY set; wiring the resolver later populates it with zero
        # change to this call or the filter. Until then: None → excludes nothing.
        available_args = None  # ← resolver (value→arg-key, needs vocab) plugs in here
        compatible_verbs, _argfit_dropped = _filter_verbs_by_argument_fit(
            compatible_verbs, available_args,
        )
        if _argfit_dropped:
            context.log.info(
                "argument_fit_gate subject_uri=%s dropped %d verb(s) lacking "
                "required args: %s",
                subject_uri, len(_argfit_dropped),
                [v.get("verb_iri") for v in _argfit_dropped],
            )
            _eligibility_trace.extend(
                _eligibility_record(
                    str(v.get("verb_iri") or ""), "argument_fit",
                    "missing_required_args:" + ",".join(
                        str(a) for a in (v.get("required_args") or [])
                    ),
                )
                for v in _argfit_dropped
            )

    # compatible_verbs is None on Neo4j error → fall through unconstrained.
    # Empty list with valid Neo4j = subject is genuinely unsupported.
    compatible_verb_iris = (
        [v.get("verb_iri") for v in compatible_verbs if v.get("verb_iri")]
        if compatible_verbs
        else []
    )

    # ── WHICH RULE ADMITTED EACH VERB, CARRIED RATHER THAN DROPPED ──────────────────────────
    #
    # THE POOL NOW HAS TWO LEGS AND THE CLASSIFIER WAS TOLD ABOUT ONE. `/find_compatible_verbs`
    # returns verbs whose `input_uri` covers the subject (`subject`) AND verbs that declare a
    # required slot whose referent covers it (`referent`). The line above flattens both to bare
    # IRIs, and the enum the LLM reads describes every entry with its own "operates on X"
    # clause — true of the first leg, FALSE OF THE SECOND.
    #
    # MEASURED 2026-09-16 on the live fleet, and the classifier was right rather than confused:
    #
    #     "how concentrated is purchasing on lot 4"  -> NO_VERB_CLASSIFIED
    #     "none of the predicates that operate on ProductionLot provide supplier-concentration
    #      information"
    #     costSupplierConcentration scored 0.269, SECOND of seven, and was refused on SUBSTRATE
    #
    # It saw the verb, ranked it, and rejected it because it had been told the enum operates on
    # ProductionLot — and `costSupplierConcentration` operates on Supplier. The framing was
    # uniform and had stopped being true.
    #
    # `ontology_service` already records this failure mode for a different cause: "the last
    # description's `operates on X` clause may be incompatible with the resolved subject. The
    # LLM then refuses on substrate grounds even though a compatible registration exists."
    # The widening reached that trap by a new road.
    #
    # SO THE LABEL TRAVELS. A referent-admitted verb is described as PARAMETERISED BY the
    # subject and answering about its OWN class — "about the suppliers on this lot; the lot goes
    # in the slot" — which is the same binding the pool already encodes and the answer path
    # already honours. It is the LLM that was reasoning on a story nobody had updated.
    verb_compatibility = {
        v.get("verb_iri"): (v.get("compatibility") or "subject")
        for v in (compatible_verbs or [])
        if v.get("verb_iri")
    }
    # follow-on verb -> the verb whose rows it runs on; {} when none was offered.
    follow_on_of = {v["verb_iri"]: v["follows"] for v in compatible_verbs or [] if v.get("follows")}

    # When the subject is resolved AND Neo4j returns ZERO compatible
    # verbs, that's a hard no-match: no engine in the registry can
    # operate on this subject's class chain. Route to generalist
    # fallback without burning an LLM call on /classify_predicate.
    if subject_uri != "UNKNOWN" and compatible_verbs is not None and not compatible_verbs:
        # Structured fallback reason (decision-path Part 0): distinguish
        # "no verb exists for this subject" from "verbs exist but the
        # caller's domain scope excluded them all" — the deny primitive's
        # data shadow (ADR-0025 amendment). We detect it cheaply: only on
        # this empty-fallback path (rare), re-ask Neo4j UNSCOPED. If the
        # unscoped compat-walk returns verbs the scoped one didn't, the
        # emptiness was caused by domain scoping, not by genuine
        # unsupportedness. This is the difference between a relevance-miss
        # (fallback is fine) and a scope-exclusion (which, once the deny
        # primitive lands, must NOT silently fall back).
        fb_reason = "no_compatible_verbs"
        if entitled_domains:
            unscoped_verbs, _unscoped_err = _find_compatible_verbs(
                context, subject_uri, entitled_domains=[], user_email=user_email,
            )
            if unscoped_verbs:
                fb_reason = "domain_scope_excluded"
                context.log.warning(
                    "routing_decision subject_uri=%s domain_scope_excluded: "
                    "%d verb(s) exist unscoped but entitled_domains=%s "
                    "excluded them all. This is the deny-primitive's data "
                    "shadow — relevance-scope exclusion masquerading as "
                    "no-match. (ADR-0025 amendment.)",
                    subject_uri, len(unscoped_verbs), entitled_domains,
                )
        context.log.info(
            "routing_decision subject_uri=%s subject_conf=%s "
            "fallback_reason=%s → generalist fallback",
            subject_uri, subject_conf, fb_reason,
        )
        return _ROUTING_NO_MATCH, None, {
            "subject_uri": subject_uri,
            "subject_confidence": subject_conf,
            "subject_reasoning": subject_reason,
            "subject_candidates": subject_candidates,
            "subject_extracted_identifier": instance_read["identifier"],
            "subject_instance_match": instance_read["match"],
            "subject_instance_detail": instance_read["detail"],
            "eligibility_excluded": _eligibility_trace,
            "fallback_reason": fb_reason,
            # `fb_reason` IS "no_compatible_verbs" OR "domain_scope_excluded" — both are
            # already in the closed vocabulary, reused rather than re-coined.
            "reason_code": fb_reason,
            "verb_iri": "UNKNOWN",
            "verb_confidence": 0.0,
                # No /classify_predicate on this path — recorded rather than inferred.
                "classify_called": False,
            "verb_reasoning": (
                "Neo4j marks zero verbs as compatible with this subject "
                f"(fallback_reason={fb_reason})."
                + _abstention_note(_eligibility_trace)
            ),
            "candidate_verbs": [],
            "neo4j_find_error": find_err,
        }

    try:
        _tok = _caller_token_for(context, user_email, "classify_predicate")
        resp = requests.post(
            f"{ONTOLOGY_SVC_URL}/classify_predicate",
            json={
                "query": user_query,
                "subject_uri": subject_uri,
                "subject_reasoning": subject_reason,
                "entitled_domains": entitled_domains,
                # No routing domain is no key: the legacy hint is never a literal.
                **({"domain": routing_domain} if routing_domain else {}),
                # ADR-0018 addendum: constrain the LLM to graph-
                # compatible verbs. Empty = unconstrained (Weaviate
                # hybrid as before).
                "compatible_verb_iris": compatible_verb_iris,
                # Which leg admitted each verb. Absent => "subject" for every entry,
                # which is exactly the pre-widening behaviour, so an engine-o that has
                # not yet learned the field keeps working and reads the old story.
                "verb_compatibility": verb_compatibility,
                "follow_on_of": follow_on_of,
                # The person the read is attributed to. Engine-o's predicate search is the
                # second route behind ONTOLOGY_CLASS_POOL_VIA_MESH, and with that flag on the
                # mesh arm refuses a blank subject rather than minting an anonymous person --
                # so an unthreaded identity here is a 400 from engine-o, not a quiet
                # attribution loss. Threaded the same way /resolve already receives it.
                "user_email": user_email,
                # The Dagster run id: what joins Engine O's routing_decision audit row to
                # this run's own log and Langfuse trace. None (not "") when there is none,
                # so Engine O mints its own id rather than recording an empty one.
                "request_id": str(getattr(context, "run_id", "") or "") or None,
                "audit_source": "user_request",
            },
            timeout=CLASSIFY_PREDICATE_TIMEOUT_S,  # LLM call inside; see the constant.
            **_leg_headers(_tok, trace_id, session_id),
        )
        resp.raise_for_status()
        data = resp.json()
    except CallerIdentityUnavailable:
        raise  # never degraded to an infra-error route; see `_resolve_subject`
    except Exception as exc:
        context.log.error(
            "classify_predicate infrastructure error for query=%r: %s",
            user_query, exc,
        )
        return _ROUTING_INFRA_ERROR, None, {
            "subject_uri": subject_uri,
            "subject_confidence": subject_conf,
            "subject_candidates": subject_candidates,
            "subject_extracted_identifier": instance_read["identifier"],
            "subject_instance_match": instance_read["match"],
            "subject_instance_detail": instance_read["detail"],
            "eligibility_excluded": _eligibility_trace,
            "fallback_reason": "infra_error",
            "reason_code": "infra_error",
            # EXPLICIT, NOT OMITTED. This branch returns before /classify_predicate's
            # response ever exists, so there is nothing to read `classify_called` off of —
            # and an absent key here is exactly the gap `classify_called` taught this repo
            # not to leave: the supervisor did not observe the classifier, and it says so.
            "classify_called": False,
            "compatible_verb_iris": compatible_verb_iris,
            "error": str(exc),
        }

    verb_iri = str(data.get("resolved_verb_iri") or "UNKNOWN")
    verb_conf = float(data.get("confidence_score") or 0.0)
    verb_reason = str(data.get("reasoning") or "")
    predicate = data.get("predicate")
    candidates = list(data.get("candidate_verb_iris") or [])
    # Actions engine O left out of the model's list for this request (the registered
    # `offered: false` setting). They stay eligible; the trace says they were not offered.
    # An absent key is normal, not a warning: an older engine O is in service during a roll.
    _eligibility_trace.extend(
        _eligibility_record(str(v), "offered", "not_offered")
        for v in (data.get("not_offered_verb_iris") or [])
    )
    # ENGINE-O'S OWN ANSWER, READ RATHER THAN RE-DERIVED. `ClassifyPredicateResponse.
    # classify_called` (agent_fleet/ontology_service/main.py) is the ONLY layer that knows
    # whether it ran — this call got an HTTP 200, which the old code treated as proof the
    # classifier executed, and engine-o's own short-circuits (returning `classify_called:
    # false`) were silently overwritten by that assumption. An ABSENT key is not evidence it
    # ran either, so it is logged, not guessed past.
    classify_called = data.get("classify_called")
    if classify_called is None:
        context.log.warning(
            "classify_predicate response for query=%r omitted classify_called — "
            "recording False; an absent field is not evidence the classifier ran",
            user_query,
        )
        classify_called = False

    # Per-candidate semantic scores (Weaviate hybrid query→verb match) from
    # classify. Merge them into the compatible_verbs records by verb_iri so
    # the decision-path map's alternate fan can SORT and LABEL by score
    # instead of rendering anonymous dashed lines — the verb-leg score
    # counterpart to the subject candidate pool. (Instance-4 lesson: the
    # signal exists upstream; thread it, don't let the consumer go mute.)
    candidate_scores = list(data.get("candidate_scores") or [])
    if compatible_verbs and candidate_scores:
        _score_by_verb = {
            s.get("verb_iri"): s.get("score")
            for s in candidate_scores
            if s.get("verb_iri")
        }
        for cv in compatible_verbs:
            vi = cv.get("verb_iri")
            if vi in _score_by_verb and _score_by_verb[vi] is not None:
                cv["classify_score"] = float(_score_by_verb[vi])

    # When the LLM picked a compatible verb but /classify_predicate
    # couldn't materialize a full predicate dict (Weaviate-vs-Neo4j sync
    # gap), fill it in from the Neo4j-returned compatible_verbs record so
    # the supervisor can still dispatch.
    if predicate is None and verb_iri != "UNKNOWN" and compatible_verbs:
        for cv in compatible_verbs:
            if cv.get("verb_iri") == verb_iri:
                predicate = _predicate_from_compat_record(cv)
                break

    # --------------------------------------------------------------
    # Dispatch-endpoint authority: ALWAYS prefer Neo4j's compat-walk
    # record for the resolved verb_iri over the Weaviate-backed
    # predicate dict's `endpoint` / `domains` / `owner_persona`.
    #
    # Why: classify_predicate's predicate dict comes from Weaviate,
    # whose Predicate collection can carry stale or rename-orphan
    # records (uuid5 keyed on (verb_iri, input_uri); rename + scope
    # change mints a new UUID and leaves the old record orphaned,
    # with no compensate-on-rescope in register_engine_to_mesh). The
    # Neo4j compat-walk is authoritative on dispatch coordinates —
    # /find_compatible_verbs reads the verb edges that Engine O
    # rebuilt deterministically from the TTL + registration sync,
    # not the vector-search-returned blob. The Weaviate predicate
    # stays the source for "which verb the LLM picked"; Neo4j
    # becomes the source for "where to dispatch that verb."
    #
    # The override logs a WARNING when Weaviate and Neo4j disagree —
    # that disagreement is the contamination signal the substrate
    # dedup guard (step 3) and the phrasing-independence test
    # (step 4) will codify. Seeing this log fire is data, not noise.
    if predicate is not None and verb_iri != "UNKNOWN" and compatible_verbs:
        truth = next(
            (cv for cv in compatible_verbs if cv.get("verb_iri") == verb_iri),
            None,
        )
        if truth:
            # ARITY FLAG RIDES WITH THE DISPATCH COORDINATES. `_filter_verbs_by_arity`
            # marks the compat-walk entry, and this is the seam where that entry is
            # already treated as authoritative — so the flag reaches the disposition
            # instead of being lost with the rest of the Weaviate blob's shape.
            if truth.get("needs_instance"):
                predicate["needs_instance"] = True
            neo4j_endpoint = truth.get("endpoint_url") or ""
            neo4j_domains = list(truth.get("domains") or [])
            neo4j_owner = truth.get("owner_persona")
            weav_endpoint = predicate.get("endpoint") or ""
            weav_domains = list(predicate.get("domains") or [])
            weav_owner = predicate.get("owner_persona")
            if (
                neo4j_endpoint != weav_endpoint
                or set(neo4j_domains) != set(weav_domains)
                or neo4j_owner != weav_owner
            ):
                context.log.warning(
                    "predicate_endpoint_skew verb_iri=%s "
                    "weaviate_endpoint=%s neo4j_endpoint=%s "
                    "weaviate_domains=%s neo4j_domains=%s "
                    "weaviate_owner=%s neo4j_owner=%s "
                    "→ overriding with Neo4j (authoritative).",
                    verb_iri,
                    weav_endpoint, neo4j_endpoint,
                    weav_domains, neo4j_domains,
                    weav_owner, neo4j_owner,
                )
            predicate["endpoint"] = neo4j_endpoint
            predicate["domains"] = neo4j_domains
            predicate["owner_persona"] = neo4j_owner
            # Declarations are a DISPATCH FACT - the same argument that makes Neo4j
            # authoritative for `endpoint` makes it authoritative for what the thing at
            # that endpoint accepts. Taking them from Weaviate's predicate dict instead
            # would let a stale copy widen what a verb may be told.
            # DECODED, not list()-ed. The graph carries this as a JSON STRING because a
            # Neo4j property cannot hold a list of maps; `list()` on that string yields one
            # entry PER CHARACTER, which is the same container-for-elements trade that
            # produced "unknown fiscal period(s): F, Y, 2, 6, -, Q, 4".
            predicate["slots"] = decode_declarations(truth.get("slots"))
        else:
            # Neo4j compat-walk doesn't have this verb. That's the
            # conjunctive-read invariant violation — Weaviate picked
            # a verb Neo4j can't confirm. Treat as no-match rather
            # than dispatching to whatever endpoint Weaviate claimed,
            # because the Neo4j absence means the verb-edge typing
            # doesn't actually cover this subject's class chain.
            context.log.warning(
                "predicate_neo4j_absence verb_iri=%s subject_uri=%s "
                "weaviate_endpoint=%s — Weaviate resolved a verb "
                "Neo4j does not include in the compat-walk; "
                "downgrading to NO_MATCH.",
                verb_iri, subject_uri, predicate.get("endpoint"),
            )
            predicate = None
            verb_iri = "UNKNOWN"

    # THE GIVE-WAY (switch, off). The verb was chosen with the lookup's class L as the subject;
    # only now is it known which class that verb is registered on. If it is the class M the
    # subject model call chose, and the chosen record reaches L through a slot ("referent"), M is
    # the subject. A "subject" or "universal" record already accepts L, so L stands (rev-c, #1051:
    # a Dashboard does not move to Dataset). perf's check on the saved thirty (2027-01-02):
    # C-2 moves to Cost Category and is fixed; F-2 and F-3 move and stay accepted; F-4's verb is
    # registered on Program, the lookup's class, so F-4 is unchanged.
    subject_gave_way_from = ""
    if (
        predicate is not None
        and verb_iri != "UNKNOWN"
        and model_class
        and subject_uri not in ("", "UNKNOWN")
        and model_class != subject_uri
        and _routing_switch_on(GIVE_WAY_FLAG)
    ):
        chosen = next(
            (cv for cv in compatible_verbs or [] if cv.get("verb_iri") == verb_iri), None)
        if (
            chosen is not None
            and chosen.get("input_uri") == model_class
            and chosen.get("compatibility") == "referent"
        ):
            context.log.info(
                "subject_gave_way verb_iri=%s from=%s to=%s — the chosen verb is registered "
                "on the subject model call's class and takes the named thing in a slot",
                verb_iri, subject_uri, model_class,
            )
            subject_gave_way_from, subject_uri = subject_uri, model_class

    telemetry = {
        "subject_uri": subject_uri,
        # The lookup's class when the give-way replaced it; "" when it did not run or L stood.
        "subject_gave_way_from": subject_gave_way_from,
        "subject_confidence": subject_conf,
        "subject_reasoning": subject_reason,
        # Resolver candidate pool with scores (decision-path Part 0).
        "subject_candidates": subject_candidates,
        # WHAT THE GATES TOOK OUT, and why. `subject_candidates` is what SURVIVED; without
        # this the two are indistinguishable from "nothing else was ever there". A pool of
        # one that had two is the case that reads as classifier uncertainty and is not.
        "eligibility_excluded": _eligibility_trace,
        # Structured fallback reason. MATCHED path leaves it None (no
        # fallback); classify-returned-UNKNOWN sets no_verb_classified
        # below. subject_unknown / instance_not_found / no_compatible_verbs
        # / domain_scope_excluded / infra_error are set in the earlier
        # short-circuit branches.
        "fallback_reason": (
            None if verb_iri != "UNKNOWN" else "no_verb_classified"
        ),
        # THE ROUTE'S OWN VERDICT. A matched route reports `classified_match` — the LLM
        # picked the verb — and the classify-returned-UNKNOWN case reports the same code
        # `fallback_reason` carries two lines up, so a reader never has to infer the route's
        # answer from an excluded CANDIDATE's reason (`no_verb_in_scope`), which belongs to
        # the gate, not the route.
        "reason_code": (
            # THE SAME CONDITION AS THE NO_MATCH RETURN BELOW (`verb_iri == "UNKNOWN" or not
            # predicate`): a verb with no predicate to dispatch to did not match.
            "classified_match" if (verb_iri != "UNKNOWN" and predicate) else "no_verb_classified"
        ),
        # Resolved instance URN (e.g. urn:li:dataset:... for catalog
        # assets, urn:instance:... for maintenance instances) from
        # /resolve.provenance.instance_id. Empty string when no
        # instance matched. Propagated to dispatch payload as
        # `resolved_instance_id` so execution-layer engines (Engine DA)
        # query the SAME URN that /resolve produced rather than
        # fabricating one. See Tier-3 fix (state doc 2026-06-16).
        "subject_instance_id": subject_instance_id,
        # The friendly instance label (e.g. "Customer 360") alongside the
        # URN — so the answer summary can lead with instance · verb. Empty
        # for set/type-level queries (no specific instance resolved).
        "subject_instance_label": subject_instance_label,
        # What the resolver read as a name and how the match ended (display/measurement only).
        "subject_extracted_identifier": instance_read["identifier"],
        "subject_instance_match": instance_read["match"],
        "subject_instance_detail": instance_read["detail"],
        "compatible_verb_iris": compatible_verb_iris,
        # Full /find_compatible_verbs response (one dict per candidate verb)
        # surfaced for the subtask_graph_trace asset materialization in
        # execute_subtask. The supervisor consumes only `verb_iri` from
        # these for compat filtering; the full records (input_uri,
        # output_uri, hops, owner_persona, endpoint_url) are projected
        # into the typed graph_trace event the cortex-ui consumes. None
        # when /find_compatible_verbs failed; [] when subject was
        # genuinely unsupported.
        "compatible_verbs": compatible_verbs,
        "neo4j_find_error": find_err,
        "verb_iri": verb_iri,
        "verb_confidence": verb_conf,
        # RECORDED, NOT DERIVED. The materialization used to infer this from
        # `status == MATCHED or verb_iri != UNKNOWN`, which cannot separate "the classifier
        # ran and declined" from "the classifier was never asked" — both end no_match with
        # verb_iri UNKNOWN. The note beside that derivation said the classify-returned-
        # UNKNOWN case should be TRUE, and the derivation reported FALSE.
        #
        # MEASURED 2026-09-08 on artifact-1-1788837904248, an honest wrong-persona refusal:
        # `confidence: 0.92, classify_called: false` — a number only the classifier could
        # have produced, recorded next to a claim that it never ran. To a reader, "no verb
        # fits this subject" and "we never checked" are different answers.
        #
        # READ ABOVE FROM `data.get("classify_called")`, not restated as a literal. An
        # HTTP 200 is not engine-o SAYING it ran — only engine-o's own field is.
        "classify_called": bool(classify_called),
        "verb_reasoning": verb_reason,
        "candidate_verbs": candidates,
    }

    if verb_iri == "UNKNOWN" or not predicate:
        context.log.warning(
            "classify_predicate no_match query=%r subject_uri=%s "
            "compatible=%s candidates=%s reasoning=%r",
            user_query, subject_uri, compatible_verb_iris,
            candidates, verb_reason,
        )
        return _ROUTING_NO_MATCH, None, telemetry

    # LLM confidence replaces the BM25 score on the predicate dict so
    # the supervisor's threshold check reads from the same field as
    # before. (Dispatch logic + audit log unchanged from ADR-0018.)
    predicate["score"] = verb_conf

    context.log.info(
        "routing_decision subject_uri=%s subject_conf=%s "
        "compatible_count=%d verb_iri=%s verb_conf=%s "
        "candidates=%s reasoning=%r",
        subject_uri, subject_conf, len(compatible_verb_iris),
        verb_iri, verb_conf, candidates, verb_reason,
    )
    return _ROUTING_MATCHED, predicate, telemetry


#: How long an ask waits for a specialist engine, and for the generalist. An engine run handed to
#: Restate must end before its caller stops waiting (the architect, 2026-11-28), so each is also
#: sent to the engine.
SPECIALIST_TIMEOUT_S = 1800
GENERALIST_TIMEOUT_S = 300


def _run_deadline(headers: Dict[str, str], timeout_s: float) -> Dict[str, str]:
    """`headers` plus this caller's own timeout: the engine stops the run before it."""
    return {**headers, "X-Run-Deadline-S": str(timeout_s)}


def _telemetry_headers(config, caller_token: str = "") -> Dict[str, str]:
    """The ADR-0038 trace/session headers the supervisor puts on every outbound engine call.

    SINGLE SOURCE for the header NAMES. Rename a key here and the receiving engines
    silently fall back to minting their own trace id: no error, just orphaned traces.
    Pinned by tests/test_specialist_dispatch_trace_headers.py.

    WHO ACTUALLY RECEIVES THIS, verified against the live verb registry rather than
    assumed (`MATCH ()-[r]->() WHERE r.endpoint_url IS NOT NULL`):
      * Engine W (`:8088/query_knowledge`) — registered specialist, joins on this header;
      * Engine O (`:8084/resolve_instance`) — registered specialist, same middleware.
    Engine F (presentation_agent) reads the SAME header name in its own middleware but is
    NOT a registered specialist — nothing here ever calls it. Its caller is cortex-bff,
    which is a separate seam and a separate ledger item; do not read F's middleware as
    evidence that this call site feeds it.

    TWO JOIN MECHANISMS, ON PURPOSE — state which one applies before instrumenting a new
    engine, and do not pick by whichever example you read first:
      * HTTP engines (W/O/F, FastAPI middleware) join on these HEADERS;
      * RESTATE engines (E, and D) join on the ``trace_id`` BODY FIELD, because a durable
        handler reads the request body and never sees HTTP headers.
    Engine E's proxy exists precisely to translate the first into the second.

    ``X-Parent-Span-Id`` is the current step span's id. The receiving engine passes it as
    ``parent_span_id=``. engine-docs reads it.
    """
    headers: Dict[str, str] = {}

    # ── THE CALLER'S OWN IDENTITY, WHEN A PERSON IS BEHIND THE RUN ───────────────────────
    # `caller_token` is alice's own Ping-rooted token, redeemed from the BFF's identity
    # vault over the live in-cluster hop (see `_redeem_caller_token`). When present it
    # REPLACES the service identity, because the whole point of the ruled design is that
    # what reaches /canvas/seed is the SAME credential the browser sends on the button
    # path — not a new one minted on some broker's authority.
    #
    # IT IS EXPRESSED HERE RATHER THAN AT THE CALL SITE on purpose. This function's own
    # docstring is the reason: one home for outbound auth, so no call site can ever send
    # trace context without a credential or the reverse. "Which credential" is an
    # argument; "where the header is set" stays a single place.
    #
    # NO X-Auth-Status IS SET on this path. That header is the OBSERVE-phase gauge's
    # discriminant for a FAILED MINT, and nothing was minted here — a redemption failure
    # never reaches this branch because it fails the subtask loudly upstream.
    #
    # ONE EXIT, DELIBERATELY. Returning early from the caller-identity branch is the obvious
    # way to write it and it is wrong twice over: it gives this function a second exit, so
    # the trace headers below would need duplicating — the drift this helper was
    # consolidated to prevent — and it truncates the source slice that
    # tests/test_specialist_dispatch_trace_headers.py takes of this function, silently
    # turning a contract test green against a body it can no longer see. The credential is
    # CHOSEN below and applied once.
    #
    # AND MIND THE PROSE HERE. That neighbouring guard slices this function with a
    # non-greedy match ending at the first occurrence of its anchor phrase, so a COMMENT
    # that quotes the anchor truncates the slice just as effectively as real code does.
    # This comment cost one red run learning that. Do not write the anchor into prose.
    #
    # AUTHORIZATION RIDES THIS SAME HELPER, on purpose. Both outbound legs already share it
    # for the telemetry headers; putting the credential anywhere else guarantees that one day
    # a call site sends trace context without a token, or the reverse. One function, both
    # legs, one thing to verify.
    #
    # OBSERVE-PHASE BEHAVIOUR: engines currently accept unauthenticated callers (the SDK's
    # transport-auth default is OBSERVE), so a mint failure must NOT break dispatch — it is
    # logged and the call proceeds token-less, which the receiving engine records as
    # `caller: none`. That is the migration gauge filling in, not an outage. When
    # REQUIRE_TRANSPORT_AUTH flips, the same failure becomes a hard 401 at the engine, which
    # is the correct time for it to become loud.
    #
    # MINT AT USE — never a stored token (the time-machine rule). Shares the platform mint so
    # there is ONE claim contract to verify.
    if caller_token:
        # THE CALLER'S OWN IDENTITY. Alice's Ping-rooted token, redeemed from the BFF's
        # identity vault over the live in-cluster hop (see `_redeem_caller_token`). It
        # REPLACES the service identity rather than accompanying it: what reaches
        # /canvas/seed is the SAME credential the browser sends on the button path, never a
        # new one minted on some broker's authority.
        #
        # NOTHING IS MINTED HERE, so there is no mint to guard and no X-Auth-Status to set
        # — that header is the OBSERVE-phase gauge's discriminant for a FAILED MINT, and
        # setting it on this path would put a fabricated reading into the gauge. A
        # redemption failure never reaches this function; it fails the subtask loudly
        # upstream, which is the honest place for an identity fault to surface.
        headers["Authorization"] = f"Bearer {caller_token}"
    else:
        try:
            # mint_supervisor_token, NOT mint_service_token. The latter has a GENERAL NAME and
            # REVIEW-STARTER-SPECIFIC behaviour (it reads REVIEW_STARTER_CLIENT_ID/SECRET), so
            # this call site originally authenticated the supervisor as `svc:review-starter` and
            # would have carried that role's can_invoke(mesh:startReview) on EVERY specialist
            # dispatch — a confused deputy introduced while fixing the confused deputy. Inert only
            # because nothing verifies yet.
            from agent_fleet.utils.service_identity import mint_supervisor_token
            headers["Authorization"] = f"Bearer {mint_supervisor_token()}"
        except Exception as exc:  # noqa: BLE001 — see OBSERVE-PHASE note above
            # THE GAUGE NEEDS THE DISCRIMINANT. A token-less dispatch caused by a mint FAILURE and
            # one from a caller that never minted both surface at the engine as `caller: none`.
            # Without a discriminant, a Keycloak blip during the migration reads as caller-readiness
            # REGRESSING, and the gauge the contract flip depends on inherits noise it cannot
            # explain. So the cause travels as a DIAGNOSTIC header.
            #
            # X-Auth-Status IS DIAGNOSTIC ONLY AND MUST NEVER REACH AN AUTHORIZATION DECISION: it is
            # caller-asserted and therefore unverifiable — exactly the property that made the
            # payload-written subject a spoofing surface. It is legal to LOG and illegal to TRUST.
            headers["X-Auth-Status"] = f"mint-failed:{type(exc).__name__}"
            logging.getLogger(__name__).warning(
                "supervisor dispatch minting no token (%s: %s) — proceeding UNAUTHENTICATED; "
                "engines record caller:none (mint failed) until svc:supervisor is configured",
                type(exc).__name__, str(exc)[:120],
            )

    if getattr(config, "trace_id", ""):
        headers["X-Trace-Id"] = config.trace_id
    # Only sent with a trace id: a parent without a seed is a counted miss on the receiver.
    _parent = current_span_id()
    if getattr(config, "trace_id", "") and _parent:
        headers["X-Parent-Span-Id"] = _parent
    if getattr(config, "session_id", ""):
        headers["X-Session-Id"] = config.session_id
    return headers


# ══════════════════════════════════════════════════════════════════════════════════
# Redeeming the caller's identity at dispatch
# ══════════════════════════════════════════════════════════════════════════════════
#
# THE STRUCTURAL FACT THIS EXISTS TO WORK AROUND: this process is not a proxy inside
# alice's HTTP request — it is a JOB LAUNCHED BY IT. The only channel across that
# boundary is Dagster run config, which is durable Postgres readable over GraphQL and
# rendered in the Dagster UI, so alice's token cannot ride along and must not be put
# there. Run config carries her RUN ID, which it already carried and which was never
# secret; the credential itself is fetched here, over the live in-cluster hop this pod
# genuinely has (verified: iagent-cortex-bff:8090 answers 200 from the user-code pod).
#
# Full reasoning, and the six invariants the BFF half enforces:
# docs/plans/identity-propagation-must-not-cross-run-storage.md (1f4d645).

# ONE RESOLVER FOR BOTH LEGS. The registration (in cortex-bff) and this redemption call
# both need the BFF's base URL, and when they were two literals in two repos-worth of
# code they disagreed — the registration used an env name no chart sets. Sharing the
# resolver is what makes "they cannot drift" a property rather than a hope.
from iagent.service_urls import cortex_bff_base_url as _cortex_bff_base_url

_CORTEX_BFF_URL = _cortex_bff_base_url()

# THE DISPATCH FORWARDS THE CALLER — ON EVERY VERB, NOT A LIST OF THEM.
#
# Architect ruling 2026-11-02: "Every engine call the supervisor makes forwards the user's
# token; 'five hard-coded verbs' is a defect: the forwarding is in the dispatch, not per
# verb." This replaces the 2026-10-17 ruling that scoped the forwarding to an allow-list.
#
# A run that has a person behind it redeems that person's own token and dispatches with it,
# whatever the verb. A run with no person (a blank `user_email`, or a service identity such
# as `svc:...`) dispatches as svc:supervisor, as it always did. That arm is INTERIM: the
# architect has ruled a run with no person is a declared `pipeline:<name>` machine principal,
# landing in the next PR. There is no third case, and
# above all no fallback: a person's run whose redemption fails is REFUSED
# (`caller_identity_unavailable`), never sent on as the service. Dispatched as the service the
# engine would decide about the wrong subject, and grant or deny for everyone at once.
#
# Why a list was the defect: every verb added since needed someone to remember to add it, and
# a verb that was not listed silently dropped the asker (the engine saw svc:supervisor, so a
# gate that decides on the asker, e.g. a page gate or a program filter, answered for nobody).
# The canvas seed's inner asks each re-check the caller's Topaz cell, so a seed dispatched
# without the person's token fails as a string of 403s and an empty canvas, which looks like
# an entitlement problem and is not.
#
# THE RULING (2026-11-03): ONE reference per run, redeemed once per outbound call, for as long
# as the run's budget. Every leg that speaks for the person goes through `_caller_token_for`.
# A `pipeline:<name>` principal for runs with no person is NOT here; it is a later change with
# its own rail rows.


def _run_has_a_person(config) -> bool:
    """True when this run was launched for a person: `user_email`, stripped, is non-blank and
    is not a service identity (`svc:` prefix, any case). `user_email` is the gateway's
    `current_user.authz_id` (the entitlement key, not necessarily an email address) and
    defaults to blank on a run launched without one."""
    raw = getattr(config, "user_email", config)
    who = str(raw or "").strip()
    return bool(who) and not who.lower().startswith("svc:")


class CallerIdentityUnavailable(Exception):
    """The caller's identity could not be obtained. The subtask fails LOUDLY, never back.

    THE FALLBACK IS THE TRAP: dispatching as svc:supervisor when this happens would
    reproduce the original `403 cell_not_entitled x5` — the same symptom, now with a
    second cause hidden behind it. A named failure here costs one message of diagnosis;
    the silent fallback costs the afternoon that filed the plan item.

    TWO FIELDS, AND THE SPLIT IS THE POINT (2026-08-31, from a live card).

    A seed failed with `KeyError: 'SUPERVISOR_CLIENT_SECRET'` rendered verbatim on the
    user's answer card, under a message saying the credential reference could not be
    REDEEMED. Both halves were wrong in the same way:

      * a raw Python exception is not a disposition. It is the same species as the
        `400 bad params … missing 1 required keyword-only argument` that leaked a function
        signature to a user;
      * and NO REDEMPTION WAS EVER ATTEMPTED. The supervisor could not authenticate
        ITSELF, so it never reached the vault — yet the message sent the reader to the
        vault, which is where the first diagnosis of this went and it was the wrong lane.

    So `cause` is a stable, user-safe disposition that names WHICH STEP failed, and
    `detail` is the raw text, which goes to the LOG and never to a card.
    """

    def __init__(self, cause: str, detail: str = "") -> None:
        self.cause = cause
        self.detail = detail
        super().__init__(f"{cause}: {detail}" if detail else cause)


#: Disposition -> what the PERSON who asked should be told. Keyed on the cause, so a new
#: cause without a sentence here degrades to the generic line rather than leaking a
#: traceback. The remedy differs per cause and so does the OWNER: a service-identity fault
#: is a deployment matter, an expired reference is "ask again", a replay is a security
#: event. One message that covered all three would misdirect two of them.
_CALLER_IDENTITY_MESSAGES = {
    "service_identity_unconfigured": (
        "This request runs under your own identity, and the service that fetches it is "
        "missing its own credentials, so nothing was attempted. This is a deployment "
        "configuration problem rather than anything about your access — it needs an "
        "operator, not a retry."
    ),
    "not_found": (
        "The credential reference for this request was no longer available, so nothing "
        "was attempted. Asking again creates a fresh one."
    ),
    "already_redeemed": (
        "This call's credential had already been used, so nothing was attempted. Asking "
        "again creates a fresh one."
    ),
    "launcher_mismatch": (
        "The credential reference did not match the request that created it, so nothing "
        "was attempted. This one is worth reporting rather than retrying."
    ),
    "not_the_redeemer": (
        "The service that fetches your identity was refused, so nothing was attempted. "
        "This needs an operator rather than a retry."
    ),
    "session_expired": (
        "Your sign-in expired while this answer was being prepared, so the rest of it was "
        "not attempted. Sign in again if you are asked to, then ask the question again."
    ),
}

_CALLER_IDENTITY_DEFAULT_MESSAGE = (
    "This request needs to run under your own identity, and that identity could not be "
    "obtained, so nothing was attempted. Asking again is safe."
)


def _verb_local_name(verb_iri: str) -> str:
    """Local name of a verb IRI in either the compact or expanded form."""
    v = (verb_iri or "").strip()
    if not v:
        return ""
    for sep in ("#", "/", ":"):
        if sep in v:
            v = v.rsplit(sep, 1)[-1]
    return v


def _step_key(context) -> str:
    """Dagster's own name for this step (never read back from run config)."""
    try:
        return str(context.get_step_execution_context().step.key)
    except Exception:  # noqa: BLE001 -- a context without a step still names its op
        pass
    try:
        _mk = context.get_mapping_key()
        _op = context.op.name
        return f"{_op}[{_mk}]" if _mk else str(_op)
    except Exception:  # noqa: BLE001
        return "step"


def _redeem_caller_token(context, who, leg: str = "call") -> str:
    """Redeem the caller's own token from the BFF's vault for ONE outbound call.

    ``who`` is the run config or the launcher's ``user_email``. ``context.run_id`` is
    DAGSTER'S OWN record of which run this is, not a value read back out of run config,
    which a caller could have written. Each call carries its own ``call_id``
    (``<step>/<leg>/<uuid>``): a call seen twice is the replay tell. The token is returned
    to the one caller and kept nowhere.

    ``awaiting_reauth`` is a pause, not a failure: ask again after
    ``IDENTITY_REAUTH_POLL_SECONDS`` with a fresh call id. There is no timer here; the
    wait is bounded by the BFF's ``IDENTITY_REAUTH_WAIT_SECONDS``, after which the vault
    answers ``session_expired`` and the call fails at once. ``not_found`` fails at once too.
    """
    run_id = str(getattr(context, "run_id", "") or "")
    if not run_id:
        raise CallerIdentityUnavailable(
            "no_run_id", "this op has no run id, so there is no reference to redeem"
        )
    step = _step_key(context)
    launcher = getattr(who, "user_email", who) or ""

    # ── STEP ONE: AUTHENTICATE OURSELVES. A DISTINCT FAILURE FROM A VAULT REFUSAL ──
    #
    # The supervisor authenticates AS ITSELF to redeem — invariant 1 at the far end checks
    # this is svc:supervisor specifically. The service identity still OPENS the vault; it
    # is simply no longer what dispatches.
    #
    # This mint is guarded separately because its failure has a DIFFERENT OWNER and a
    # different remedy. `mint_supervisor_token` reads SUPERVISOR_CLIENT_ID/SECRET straight
    # out of os.environ, so an unconfigured pod raises KeyError here — before any request
    # is made. Reporting that as "the reference could not be redeemed" is false twice: the
    # vault was never contacted, and the fix is a deployment one. That exact conflation
    # sent the first diagnosis of a live failure to the wrong lane.
    #
    # NOTE FOR WHOEVER MEETS THIS IN THE FIELD: the credentials arrive via `envFrom` on
    # the user-code deployment, which injects at POD START. A pod that started while the
    # secret was absent stays broken for its whole life even after the secret is fixed —
    # so the remedy is a RESTART, not only a chart edit.
    while True:
        try:
            from agent_fleet.utils.service_identity import mint_supervisor_token
            _svc_token = mint_supervisor_token()
        except Exception as _mint_exc:  # noqa: BLE001
            raise CallerIdentityUnavailable(
                "service_identity_unconfigured",
                f"{type(_mint_exc).__name__}: {_mint_exc}",
            ) from _mint_exc

        call_id = f"{step}/{leg}/{uuid.uuid4().hex}"
        resp = requests.post(
            f"{_CORTEX_BFF_URL}/internal/identity/redeem",
            json={
                "run_id": run_id,
                "call_id": call_id,
                # Invariant 4: the launcher THIS RUN records, cross-checked at the BFF
                # against the subject of the token that was stashed.
                "claimed_launcher": launcher,
                "leg": leg,
            },
            headers={"Authorization": f"Bearer {_svc_token}"},
            timeout=15,
        )
        if resp.status_code == 200:
            break
        # NAME THE CAUSE. The BFF distinguishes not_found / already_redeemed /
        # launcher_mismatch / awaiting_reauth, and collapsing them into "redemption
        # failed" here would discard exactly the discrimination the vault was built to make.
        try:
            _err = (resp.json() or {}).get("detail") or {}
            _cause = _err.get("error") or f"http_{resp.status_code}"
            _msg = _err.get("message") or ""
        except Exception:  # noqa: BLE001
            _cause, _msg = f"http_{resp.status_code}", (resp.text or "")[:200]
        if _cause == "awaiting_reauth":
            _poll = float(os.getenv("IDENTITY_REAUTH_POLL_SECONDS", "10") or 10)
            context.log.info(
                "%s/%s: the run is awaiting the person's re-authentication; asking again in %ss",
                step, leg, _poll,
            )
            time.sleep(_poll)
            continue
        raise CallerIdentityUnavailable(_cause, _msg)

    token = str((resp.json() or {}).get("token") or "")
    if not token:
        # A 200 with no token is a contract violation, not an empty answer. Checking the
        # transport and THEN the payload, in that order, is the standing lesson from an
        # auth failure that once wore an empty result's clothes.
        raise CallerIdentityUnavailable(
            "malformed_vault_response", "the vault answered 200 with no token"
        )
    return token


def _caller_token_for(context, who, leg: str) -> str:
    """The ONE gate every outbound leg goes through. "" when no person is behind the run
    (unchanged: the call goes as the service); otherwise the person's token, redeemed for
    this call. A refusal raises ``CallerIdentityUnavailable``, which no leg may absorb."""
    if not _run_has_a_person(who):
        return ""
    return _redeem_caller_token(context, who, leg)


def _bearer_kwargs(token: str) -> Dict[str, Any]:
    """``headers=`` for a leg that sent none before; nothing at all when there is no token."""
    return {"headers": {"Authorization": f"Bearer {token}"}} if token else {}


def _trace_join_headers(trace_id: str = "", session_id: str = "") -> Dict[str, str]:
    """The trace and session names ONLY, for a leg that must join the run's trace.

    NEVER A CREDENTIAL. `_telemetry_headers` mints a service token when no caller token is
    given; the subject, verb and slots legs send a bearer only for a person's run, and acting
    as the service when no person is behind the run is what the 2026-11-19 delegation ruling
    forbids. So these legs take the NAMES from here and the Authorization from `_bearer_kwargs`.
    """
    h: Dict[str, str] = {}
    if trace_id:
        h["X-Trace-Id"] = trace_id
    if session_id:
        h["X-Session-Id"] = session_id
    return h


def _leg_headers(token: str, trace_id: str = "", session_id: str = "") -> Dict[str, Any]:
    """``headers=`` for the subject / verb / slots legs: the bearer exactly as `_bearer_kwargs`
    sends it, plus the trace names when known; no ``headers`` at all when both are empty."""
    h = {**_bearer_kwargs(token).get("headers", {}), **_trace_join_headers(trace_id, session_id)}
    return {"headers": h} if h else {}


def _call_engine_a_fallback(
    context,
    sub_query: str,
    config: "SupervisorQueryConfig",
    fallback_reason: str,
    fallback_score: float | None,
    rejected_predicate: Dict[str, Any] | None,
    telemetry: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """Route a subtask to Engine A as the ADR-0008 generalist fallback.

    Engine A's existing ``/analyze`` endpoint is reused unchanged at the
    transport layer — the fallback signals ride as JSON fields so the
    Restate analyst service can pick them up and adapt its smolagent
    system prompt. The fields are namespaced under ``fallback_*`` to
    keep them visually distinct from the routine request fields.

    A structured-log line is emitted for the telemetry counter the ADR
    describes (``predicate_fallback_total{reason=...}``): scrape with
    your log-based metrics pipeline (Loki / Datadog / GCP logging) on
    the key ``predicate_fallback_total``.
    """
    # ADR-0008 telemetry: structured log line scrapable as a counter.
    context.log.info(
        "predicate_fallback_total reason=%s score=%s query=%r",
        fallback_reason,
        fallback_score if fallback_score is not None else "none",
        sub_query,
    )

    # Engine A's /analyze proxy expects the AgentTask shape
    # (task_description / dataset_id), not the supervisor's specialist-path
    # user_query field. Match that contract so the proxy passes payload
    # through cleanly.
    payload = {
        "task_description": sub_query,
        "dataset_id": "generalist_fallback",
        # Persona split: Engine A is the generalist so the answerer
        # persona collapses to whoever asked (no specialist owner_persona
        # to inherit from).
        "user_persona": config.user_persona,
        "answerer_persona": config.user_persona,
        "persona": config.user_persona,
        "domain": "UNKNOWN",  # no scoped domain — generalist fallback
        # 2026-07-02 SECURITY: thread the caller's REAL entitled_domains
        # into the generalist fallback. Previously omitted — so when
        # Engine A's search_datahub queried the catalog, it had no
        # caller scope to forward and (worse) hardcoded DATA_STEWARD.
        # That let the generalist fallback launder catalog metadata the
        # routing layer had domain-scoped away — a confirmed PII-metadata
        # bypass. Engine A now forwards this to Engine D's query_metadata
        # gate; empty scope → Engine D denies (least-privileged). The
        # generalist being domain-AGNOSTIC for ROUTING does NOT make it
        # domain-agnostic for ACCESS. See ADR-0025 "catalog is an
        # enforcement surface".
        "entitled_domains": list(config.entitled_domains),
        # ADR-0025 hop 2: the caller's entitlement key travels WITH
        # entitled_domains so Engine D can ask Topaz can_view about this
        # exact subject (not a re-derived or defaulted identity).
        "user_email": config.user_email,
        "dynamic_schema_map": "",
        "user_id": config.user_id,
        # ADR-0008 fallback context — Engine A's handler reads these to
        # prepend a generalist-fallback preamble to its smolagent prompt.
        "fallback_reason": fallback_reason,           # "no_predicate_matched" | "low_confidence"
        "fallback_score": fallback_score,             # float or null
        "fallback_query": sub_query,                  # verbatim user phrasing
        "rejected_verb_iri": (
            rejected_predicate.get("verb_iri") if rejected_predicate else None
        ),
    }

    # ── THE ROUTER'S OWN REASON TRAVELS, AS IT WAS WRITTEN ─────────────────────────────
    #
    # `fallback_reason` above is ADR-0008's CATEGORY: it says only that this was a coverage
    # gap, and every early exit -- subject_unknown, instance_not_found, no_compatible_verbs,
    # domain_scope_excluded -- arrives here as "no_predicate_matched". The router knew which
    # of the four it was, and Engine O usually said why in a sentence ("you named X, no
    # provider knows it"). Neither reached Engine A, so the fallback could only ever answer
    # as if nothing was known.
    #
    # THEY TRAVEL VERBATIM, BESIDE THE CATEGORY, NOT IN PLACE OF IT (fault i, part a, ruled
    # 2026-12-28: "the router's real reason and Engine O's message travel to the fallback
    # unchanged. No other change."). `fallback_reason` keeps its value, so Engine A's
    # preamble and the `predicate_fallback_total` counter read exactly what they read before.
    # Nothing here is mapped, shortened or defaulted: a value the router did not set is
    # absent, never "", because an empty reason would claim the router gave one.
    #   router_reason  -- telemetry `fallback_reason`, the router's closed-vocabulary code
    #   router_message -- telemetry `subject_reasoning`, Engine O's sentence for the subject
    for _key, _tele_key in (("router_reason", "fallback_reason"),
                            ("router_message", "subject_reasoning")):
        _val = (telemetry or {}).get(_tele_key)
        if _val is not None:
            payload[_key] = _val

    # ── THE RESOLUTION TRAVELS, OR ENGINE A RE-RESOLVES IT WRONG ────────────────────────
    #
    # MEASURED ON THE WORK CLUSTER 2026-09-08. "make me a portfolio canvas" resolved to
    # `idp#Portfolio` at 0.96, `/classify_predicate` honestly returned UNKNOWN (no portfolio
    # verb answers "make a canvas"), and this fallback dropped the subject. Engine A then
    # re-resolved from the raw phrase — and `_resolve_ontology` posts no `domain`, so
    # `ResolveRequest.domain` defaults to None with `domains=[]`, meaning the
    # entitlement filter is a no-op too. A PORTFOLIO_LEAD's question was classified against
    # the maintenance ontology and answered `SellingBusinessProcess` at 0.62.
    #
    # The guard that consumes this already exists — `restate_analyst/main.py`'s
    # `supplied_subject_uri` branch, whose own comment names the failure it prevents as
    # `[[resolution-discard-pattern]]`. It was simply never reachable from here, because the
    # SPECIALIST dispatch threads these three fields and this one did not. The enumeration
    # law: a field named at one dispatch site and not the other is silent by construction.
    #
    # "UNKNOWN" IS NOT A RESOLUTION AND MUST NOT TRAVEL. This fallback also fires when the
    # subject never grounded (Contract B: unknown subject, zero verbs). Sending the literal
    # would make the guard trust a non-answer; absent is the honest value.
    #
    # THE OUTCOME TRAVELS INSTEAD (architect ruling 2026-10-20: "Engine A never re-resolves a
    # subject the supervisor already resolved -- the resolution is passed in, not re-derived.").
    # Engine A re-resolving from the phrase sent the same prompt again and, on the measured
    # runs, cost 4 and 8 model calls. So whenever the supervisor ran /resolve for this subtask,
    # `resolution_outcome` is sent -- "resolved", "unknown" or "unreachable" -- and Engine A
    # re-derives nothing. Absent only when the supervisor never resolved.
    _resolved_subject = str((telemetry or {}).get("subject_uri") or "")
    if "subject_uri" in (telemetry or {}):
        if _resolved_subject and _resolved_subject != "UNKNOWN":
            _resolution_outcome = "resolved"
        elif _resolved_subject == "UNKNOWN" and str(
            (telemetry or {}).get("subject_reasoning") or ""
        ).startswith(_RESOLVE_UNREACHABLE_PREFIX):
            _resolution_outcome = "unreachable"
        else:
            _resolution_outcome = "unknown"
        payload["resolution_outcome"] = _resolution_outcome
    else:
        _resolution_outcome = None
    if _resolved_subject and _resolved_subject != "UNKNOWN":
        payload["resolved_subject_uri"] = _resolved_subject
        # THE THREE MOVE TOGETHER. An instance id without its subject is an identifier with
        # no class to read it against, and the specialist path sends all three.
        payload["resolved_instance_id"] = str(
            (telemetry or {}).get("subject_instance_id") or ""
        )
        payload["resolved_instance_label"] = str(
            (telemetry or {}).get("subject_instance_label") or ""
        )
        context.log.info(
            "generalist fallback carries the resolution: subject=%s instance=%r "
            "— Engine A will NOT re-resolve",
            _resolved_subject,
            (telemetry or {}).get("subject_instance_id") or "",
        )
    else:
        # AUDIBLE, because a reader seeing a maintenance-class answer to a planning
        # question needs to know which path produced it.
        if _resolution_outcome is not None:
            context.log.info(
                "generalist fallback carries resolution_outcome=%s (subject_uri=%r) "
                "— Engine A will NOT re-resolve",
                _resolution_outcome,
                _resolved_subject or None,
            )
        else:
            context.log.info(
                "generalist fallback carries NO resolution (the supervisor never "
                "resolved) — Engine A will re-resolve from the phrase",
            )

    # Forward the request's trace + session ids so Engine A's /analyze proxy adopts them
    # (X-Trace-Id -> the analyst trace's seed; X-Session-Id -> the Langfuse session). The
    # conversation-path leg of ADR-0038: cortex-ui -> BFF -> supervisor -> Engine A.
    _tele_headers = _telemetry_headers(
        config, _caller_token_for(context, config, "analyze"))
    response = requests.post(
        f"{RESTATE_ANALYST_URL}/analyze",
        json=payload,
        headers=_run_deadline(_tele_headers, GENERALIST_TIMEOUT_S),
        timeout=GENERALIST_TIMEOUT_S,
    )
    response.raise_for_status()
    data = response.json()

    trace = data.get("execution_trace")
    if trace:
        context.log.info(f"🧠 Fallback Agent Reasoning Trajectory:\n{trace}")

    return {
        "persona": config.user_persona,
        "user_persona": config.user_persona,
        "answerer_persona": config.user_persona,
        "predicate_verb_iri": None,
        "fallback_reason": fallback_reason,
        "fallback_score": fallback_score,
        "sub_query": sub_query,
        # ROUTING STATUS, carried so the CARD can key on the same thing the RECORD
        # does. generalist fallback -- carries output_uri mesh#AgentResponse and must never outrank a match
        "route_status": "no_match",
        "expert_response": data,
    }


# ──────────────────────────────────────────────────────────────────────
# Phase 1 observability — supervisor-side asset materializations that
# the cortex-bff gateway projects into typed SSE events for the
# grounding panel.
#
# Two assets, both logged from execute_subtask after _classify_route
# returns:
#
#   subtask_routing_decision
#     One materialization per subtask. Metadata fields project the
#     /resolve + /find_compatible_verbs + /classify_predicate outcome
#     into the shape the typed `route_decision` event consumes:
#       subject_uri, subject_confidence, subject_instance_id
#       verb_iri, verb_confidence, classify_called, candidate_count
#       handler_provider, handler_endpoint, owner_persona
#       route_status (matched | no_match | infra_error)
#       sub_query (so multi-subtask runs can be distinguished)
#
#   subtask_graph_trace
#     One materialization per subtask, only when /find_compatible_verbs
#     returned a non-empty list. Surfaces the compat-walk in a form
#     the typed `graph_trace` event renders directly:
#       subject_uri (the resolved subject)
#       compatible_verbs: list of { verb_iri, verb_local, input_uri,
#                                   output_uri, hops, owner_persona,
#                                   endpoint_url, domains, cost_class }
#       picked_verb_iri (the verb /classify_predicate ultimately picked,
#                        for highlighting in the graph)
#
# The gateway projects the FIRST materialization per run into typed
# events (multi-subtask fan-out emits later materializations the
# gateway sees but doesn't re-emit — keeps the RoutingDecision card
# focused on the primary route the user's answer flows through).
#
# Architect's principle locked in: every metadata field below is a
# real pipeline value (from /resolve, /find_compatible_verbs,
# /classify_predicate, or the verb edge). Nothing synthesized.
# ──────────────────────────────────────────────────────────────────────


# THE CONTENT LIVES IN `iagent_pure`; THIS FILE OWNS ONLY THE TRANSPORT. The gateway's
# direct path calls the same two builders and wraps them in the materialization entry
# shape, so a field added to a record reaches both routes or neither.
from iagent_pure.routing_record import (
    routing_record as build_routing_record,
    graph_trace_record as build_graph_trace_record,
)


def _as_metadata_value(value):
    """Wrap one record value in the Dagster MetadataValue its type calls for.

    BY TYPE, NOT BY A PER-FIELD TABLE, because a table is a second place to remember a
    field. The gateway's `_metadata_dict` flattens every one of these back to the same
    label -> value dict, so what a value is wrapped in never reaches a consumer; what it IS
    does. `bool` is tested first: it is a subclass of `int` in Python, and an int-wrapped
    bool reads back as 0/1 where a consumer expects true/false.
    """
    if isinstance(value, bool):
        return MetadataValue.bool(value)
    if isinstance(value, int):
        return MetadataValue.int(value)
    if isinstance(value, float):
        return MetadataValue.float(value)
    return MetadataValue.text(str(value))


def _log_subtask_route_assets(
    context,
    *,
    telemetry: Dict[str, Any],
    predicate: Dict[str, Any] | None,
    status: str,
    sub_query: str,
) -> None:
    """Emit the two route-observability asset materializations."""
    # ── subtask_routing_decision ────────────────────────────────────
    # ONE BUILDER, TWO EXECUTION SHAPES. The content comes from
    # `iagent_pure.routing_record`; this side wraps it in Dagster MetadataValues and the
    # gateway's direct path wraps the SAME content in the materialization entry shape. They
    # used to be two mappings with a test asserting they agreed — a copy with a seal on it,
    # and that seal found three fields missing from the other side the day it was written.
    #
    # WRAPPING BY TYPE, not by a per-field table: the gateway's `_metadata_dict` flattens
    # text / jsonString / floatValue / intValue / boolValue back to one label -> value dict,
    # so the transport is a detail and the content is the thing worth sharing.
    routing_meta: Dict[str, Any] = {
        k: _as_metadata_value(v)
        for k, v in build_routing_record(
            status=status,
            subject_uri=telemetry.get("subject_uri") or "",
            subject_confidence=telemetry.get("subject_confidence") or 0.0,
            subject_instance_id=telemetry.get("subject_instance_id") or "",
            subject_instance_label=telemetry.get("subject_instance_label") or "",
            subject_extracted_identifier=telemetry.get("subject_extracted_identifier") or "",
            subject_instance_match=telemetry.get("subject_instance_match") or "",
            subject_instance_detail=telemetry.get("subject_instance_detail") or "",
            verb_iri=telemetry.get("verb_iri") or "",
            verb_confidence=telemetry.get("verb_confidence") or 0.0,
            classify_called=telemetry.get("classify_called"),
            candidate_count=len(telemetry.get("compatible_verb_iris") or []),
            subject_candidates=telemetry.get("subject_candidates"),
            fallback_reason=telemetry.get("fallback_reason"),
            # REQUIRED, NOT `.get(...)`. Every telemetry site above sets it; a site that
            # forgot would otherwise silently drop the route's own verdict a second time —
            # the exact failure mode this field exists to end. Missing it here is a
            # KeyError at the call, which is the point.
            reason_code=telemetry["reason_code"],
            eligibility_excluded=telemetry.get("eligibility_excluded"),
            acting_persona=telemetry.get("acting_persona"),
            acting_domains=telemetry.get("acting_domains"),
            sub_query=sub_query,
            predicate=predicate,
        ).items()
    }
    context.log_event(
        AssetMaterialization(
            asset_key=["subtask_routing_decision"],
            metadata=routing_meta,
        )
    )

    # ── subtask_graph_trace ─────────────────────────────────────────
    # Only meaningful when the compat-walk returned candidates. Skip
    # the materialization on UNKNOWN subjects (Contract B short-circuit
    # has nothing to graph) and on infra errors.
    compatible_verbs = telemetry.get("compatible_verbs")
    subject_uri = telemetry.get("subject_uri")
    if (
        status != _ROUTING_INFRA_ERROR
        and subject_uri
        and subject_uri != "UNKNOWN"
        and compatible_verbs
    ):
        context.log_event(
            AssetMaterialization(
                asset_key=["subtask_graph_trace"],
                metadata={
                    k: _as_metadata_value(v)
                    for k, v in build_graph_trace_record(
                        status=status,
                        subject_uri=subject_uri,
                        picked_verb_iri=telemetry.get("verb_iri") or "",
                        compatible_verbs=compatible_verbs,
                    ).items()
                },
            )
        )


# Pure helper lives in iagent_pure.predicate_routing — extracted there
# so pure-unit tests can pin its contract without dragging Dagster /
# psycopg2 through iagent/__init__.py. Re-exported under the legacy
# underscore name so this file's call site (and any future caller) is
# unchanged.
from iagent_pure.predicate_routing import (
    inject_predicate_output_uri as _inject_predicate_output_uri,
)
# Same rationale, same package: the acceptance filter is stdlib-only so the BFF, this
# supervisor and the unit tests can each import it without standing up the others.
from iagent_pure.primary_selection import pick_primary
from iagent_pure.engine_abstain import route_status_for
from iagent_pure.unplaced_phrases import unplaced_phrases
from iagent_pure.router_sentence import (
    ROUTER_ABSTAINS,
    ROUTER_LEADS,
    abstain_message,
    candidate_labels,
    first_sentence,
    lead_generalist,
    subject_label,
)
from iagent_pure.answer_account import (
    UNREACHABLE as _ACCT_UNREACHABLE,
    abstain_entry,
    account_entry,
    account_from_results,
    attach_account,
    render_account,
)
# The R-076 reader, shared with the gateway so both paths agree on what a request is.
from iagent_pure import acceptance_request
from iagent_pure.slot_acceptance import (
    SLOT_SOURCE_FILLED,
    SLOT_SOURCE_PICKED,
    SLOT_SOURCE_SPOKEN,
    SLOT_SOURCE_SUPPLIED,
    accept_slots,
    decode_declarations,
    defaults_used,
    settings_record,
)
# EXTRACTED 2026-09-08 so the BFF's direct re-ask calls the SAME two rules rather than a
# second copy. Aliased to their old private names: every call site and seal below reads
# unchanged, and the diff stays about the move rather than about renaming.
from iagent.verb_lookup import find_compatible_verbs as _lookup_compatible_verbs
from iagent.authz.refusal import relay_refusal
from iagent_pure.verb_eligibility import (
    filter_verbs_by_arity as _filter_verbs_by_arity,
    predicate_from_compat_record as _predicate_from_compat_record,
)
from iagent_pure.slot_disposition import (
    ABSTAIN,
    ROUTE,
    ask_card,
    decide_disposition,
    instance_noun,
    validate_bound_slots,
)

#: One model call's budget, CONDITIONAL ON THE ROUTED VERB'S SLOT CENSUS.
#:
#: The short budget's justification used to be stated unconditionally: "a slot REFINES a
#: question that will still be answered without it, so a slow extractor must cost the user a
#: default, never a timeout." THAT IS TRUE FOR spoken-OPTIONAL AND EXACTLY INVERTED FOR
#: spoken-MANDATORY. Without a mandatory slot the verb cannot run at all, so the timeout does
#: not cost a default — it converts a fully-specified question into an elicitation.
#:
#: MEASURED 2026-09-02: "why are we over budget on Notional Program Meridian" routed to
#: finVarianceAnalysis at 0.96; engine-o extracted program_id="Notional Program Meridian" at
#: 0.95 and returned 200 OK; the supervisor had already given up at 20s. The user was then
#: asked "which Program?" about a question that named the program. EVERY Engine F verb has a
#: spoken-mandatory slot, so this converted all six into asks and no card ever drew.
#: See docs/plans/a-mandatory-slot-does-not-refine.md.
#:
#: SO THE BUDGET IS NOT ONE NUMBER. A verb whose slots are all optional keeps the short one —
#: the original reasoning is sound there and waiting is the wrong trade. A verb with any
#: spoken-mandatory slot gets the long one, because the alternative to waiting is not a
#: default, it is asking the user something they already said.
_FILL_SLOTS_TIMEOUT_S = float(os.getenv("FILL_SLOTS_TIMEOUT_S", "20"))

#: The budget when the routed verb cannot run without something the speaker must say.
#: Larger than the observed extraction (which returned correctly AFTER 20s), and bounded:
#: the cost of waiting is one user's patience, the cost of timing out is a wrong question.
_FILL_SLOTS_TIMEOUT_MANDATORY_S = float(
    os.getenv("FILL_SLOTS_TIMEOUT_MANDATORY_S", "75")
)

#: Slot kinds whose ABSENCE the verb cannot run without. `handle` and `ceremony` are
#: route-supplied — the dispatcher resolves them from the store and no speaker names them —
#: so they never make a question un-runnable for want of extraction.
_MUST_BE_SPOKEN_KINDS = frozenset({"spoken-mandatory"})


def _fill_slots_budget(declarations) -> float:
    """The extraction budget for THIS verb, from its own declarations.

    Derived, never configured per-verb: the census is a fact about the signature the verb
    already published, so a verb that gains a mandatory slot gets the longer budget with no
    second place to update. Falls back to the short budget when the declarations are absent
    or unreadable — the conservative direction, matching every other degradation on this path.
    """
    try:
        for d in declarations or []:
            if isinstance(d, dict) and d.get("kind") in _MUST_BE_SPOKEN_KINDS:
                return _FILL_SLOTS_TIMEOUT_MANDATORY_S
    except TypeError:
        pass
    return _FILL_SLOTS_TIMEOUT_S

#: THE OPTION SOURCE FOR AN ELICITATION. **WIRED SINCE THE FAN-OUT LANDED**, and this comment
#: said otherwise for long enough to be worth correcting rather than deleting.
#:
#: It read "IT IS NOT WIRED YET - deliberately, and the gap is named rather than papered over",
#: and went on to explain that Engine P had registered as a provider with no router-side
#: fan-out. That was true when written. `POST /enumerate_instances` on Engine O now fans a class
#: out to every registered provider with its declared budget
#: (`tests/routing/test_enumerate_fans_out.py`), the chart sets this variable, and it is set on
#: the live fleet:
#:
#:     ENUMERATE_INSTANCES_URL: http://iagent-engine-o...:8084/enumerate_instances
#:
#: A PRECISE, CONFIDENT, STALE COMMENT IS READ AS CURRENT — and this one named a missing
#: capability, so anyone diagnosing an empty menu had a ready explanation that had stopped being
#: the cause. `free_text_reason: no_provider` now means the fan-out ASKED and nobody answered,
#: which is a different repair from "nobody is wired".
_ENUMERATE_URL = os.getenv("ENUMERATE_INSTANCES_URL", "")
_ENUMERATE_TIMEOUT_S = float(os.getenv("ENUMERATE_TIMEOUT_S", "5"))


class NoPersonRefused(RuntimeError):
    """engine-o refused `/enumerate_instances` with 422 `no_person`: the caller carried no person.

    Distinct from `HTTPError` so `slot_disposition` files the ask's `detail` as
    `NoPersonRefused` -- a refused person is not "nobody could list this". The supervisor sends
    the token's person, so this is a DEFENCE, not a live case."""


def _make_enumerator(context, *, user_email: str = "",
                     entitled_domains: Optional[List[str]] = None):
    """`(class_uri, bound_slots) -> {outcome, members, count, scoped_by}`, or None when no
    provider is reachable.

    None is NOT the same as an empty menu, and the disposition treats them differently:
    None becomes `no_provider` (nobody was asked), an empty `members` list becomes an
    abstain (the class is enumerable and holds nothing). Collapsing those is exactly how
    free text becomes a default instead of a reported outcome.

    `bound_slots` IS CONTEXT, NOT A FILTER THIS FUNCTION APPLIES. It is handed to the fan-out,
    which hands it to each provider; the provider narrows or does not, and says which via
    `scoped_by`. The ask builder then refuses to draw a scoped menu from a class-wide list —
    `cost#RateTable` enumerates to 12 while lot 3 accepts two, so ten of those twelve picks
    would produce the refusal the menu exists to prevent.

    THE SECOND PARAMETER IS KEYWORD-ONLY WITH A DEFAULT so that every existing caller — and
    every test double written against the one-argument shape — keeps working unchanged. A
    caller that passes nothing offers no context, which is the honest description of what it
    knows, and gets today's class-wide behaviour.

    THE CALLER IS BOUND WHEN THE ENUMERATOR IS MADE, not passed per call, because the two
    consumers (`validate_bound_slots`, `decide_disposition`) call it with a class and nothing
    else. Sent on every POST, empty when nobody was named — the same fields the resolveInstance
    fan-out sends, so one gate reads both verbs.
    """
    if not _ENUMERATE_URL:
        return None
    _caller = {"user_email": user_email,
               "entitled_domains": list(entitled_domains or [])}

    # THE ENUMERATOR'S CONSUMERS (`slot_disposition`) CATCH `Exception` AROUND THIS CALL and
    # turn it into a no-provider ask, which would absorb a vault refusal and carry on as if
    # nothing were wrong. So the refusal is also RECORDED here, on the function, and the
    # step re-raises it after the consumer returns (`_raise_if_identity_failed`).
    _identity_failures: list = []

    def _enumerate(class_uri: str, *, bound_slots: Dict[str, Any] | None = None) -> Dict[str, Any]:
        _bound = {str(k): str(v) for k, v in (bound_slots or {}).items() if v not in (None, "")}
        try:
            _tok = _caller_token_for(context, user_email, "enumerate")
        except CallerIdentityUnavailable as _exc:
            _identity_failures.append(_exc)
            raise
        resp = requests.post(
            _ENUMERATE_URL,
            json={"class_uri": class_uri, "bound_slots": _bound, **_caller},
            timeout=_ENUMERATE_TIMEOUT_S,
            **_bearer_kwargs(_tok),
        )
        if resp.status_code == 422:
            try:
                _refusal = resp.json()
            except ValueError:
                _refusal = None
            if isinstance(_refusal, dict) and _refusal.get("error") == "no_person":
                raise NoPersonRefused(str(_refusal.get("message") or "no_person"))
        resp.raise_for_status()
        body = resp.json() or {}
        context.log.info(
            "enumerate_instances class_uri=%s outcome=%s count=%s offered=%s scoped_by=%s",
            class_uri, body.get("outcome"), body.get("count"),
            sorted(_bound), body.get("scoped_by") or [],
        )
        return body

    _enumerate.identity_failures = _identity_failures  # type: ignore[attr-defined]
    return _enumerate


def _raise_if_identity_failed(enumerator) -> None:
    """Re-raise a vault refusal a consumer swallowed on the enumerator's behalf."""
    _failed = getattr(enumerator, "identity_failures", None)
    if _failed:
        raise _failed[0]


class _FillResult(NamedTuple):
    """What the filler produced, and what it could not resolve. Two fields because the
    disposition needs both: `slots` is what reaches the verb, `resolution` is why a slot
    that names a referent is missing from it."""
    slots: Dict[str, Any]
    resolution: Dict[str, Any]
    # WHY THE FILL WAS EMPTY, when the reason is one a census must count. "" is every other
    # outcome (filled, defaulted, unavailable); `FILL_SLOTS_REFUSED` is engine-o's 422
    # `no_person`. Defaulted so the honest-empty `_FillResult({}, {})` keeps its shape.
    fill_slots: str = ""
    # Engine O's STRUCTURED refusals (`{name, reason, spoken}`): a stated slot value the filler
    # offered and the engine did not accept. Carried so the answer records them, not only a log.
    refusals: tuple = ()


# RULED 2026-10-16 (Chris): keep "never raise" -- routing must not break on a slot extractor;
# log it and mark the run's provenance `fill_slots: refused` so a census row can see it.
FILL_SLOTS_REFUSED = "refused"


def _fill_slots_from_query(
    context,
    *,
    query: str,
    verb_iri: str,
    declarations,
    acting_domains: "List[str] | None" = None,
    subject_uri: str = "",
    user_email: str = "",
    trace_id: str = "",
    session_id: str = "",
) -> "_FillResult":
    """Ask Engine O which parameters the speaker named, for the verb already routed.

    HONEST-EMPTY ON EVERY FAILURE — unreachable, slow, non-200, or a malformed body all
    return `{}`, which is exactly the pre-slot behaviour: the verb runs on its signature
    defaults. This call must not be able to make routing worse than it was before slot
    filling existed, so every failure degrades to the old answer instead of raising.

    Deliberately NOT retried. A slot is a refinement of a question that will still be
    answered without it; spending a second model call and another few seconds of a user's
    wait to maybe refine it is the wrong trade. The generalist fallback next door retries
    because its failure means NO answer at all.

    THAT REASONING IS TRUE OF spoken-OPTIONAL SLOTS ONLY, and the budget above is now
    conditional for exactly that reason — see `_fill_slots_budget`. For a spoken-MANDATORY
    slot the failure DOES mean no answer: the honest-empty return leaves the slot unfilled,
    the ask disposition fires, and a fully-specified question becomes an elicitation.

    THE RESIDUE, NAMED RATHER THAN PAPERED OVER: a longer budget makes the timeout rare, it
    does not make `{}` honest. A genuine failure still returns the same empty dict as a
    successful extraction from a question that named nothing — identical shape, opposite
    meaning — so the ask cannot tell "the speaker did not say" from "we failed to look".
    Distinguishing those is a change to the ask disposition's input, not to this budget, and
    it is deliberately not made here.
    """
    try:
        _tok = _caller_token_for(context, user_email, "fill_slots")
        resp = requests.post(
            f"{ONTOLOGY_SVC_URL}/fill_slots",
            # `acting_domains` FORWARDED so the resolver fan-out can demote providers outside
            # the caller's scope. Engine O's `_resolve_instance` has taken `asked_domains` all
            # along; `/fill_slots` never passed it, so every fan-out ran unscoped and the
            # demotion never fired — the mechanism built and the wire never connected (R-076).
            #
            # MEASURED 2026-09-18: a COST_ANALYST asking about "lot 4" had engine-o's
            # SUSTAINMENT resolver answer beside engine-cost, because nothing told the fan-out
            # the caller was in PRODUCTION_COST. Two claimants, two classes, an ambiguity
            # refusal on a question with one exact match, and the lot slot never bound.
            json={
                "query": query,
                "verb_iri": verb_iri,
                "declarations": declarations,
                "acting_domains": list(acting_domains or []),
                # THE ROUTE'S OWN CLASS, forwarded so engine-o's DOCS pool gate can fire when
                # /resolve already chose mesh:DocPage even though the caller's domain picker
                # sent something else (MESH hides DOCS). See _docs_pool_applies in engine-o.
                "subject_uri": subject_uri,
                # THE PERSON ASKING, so engine-o can hand it, with `acting_domains`, to every
                # resolveInstance provider: a provider holding origin-scoped instances cannot
                # gate on a caller it was never told (gov's origin-at-read report, 2026-10-10).
                # The same body-asserted identity `/resolve` already receives.
                "user_email": user_email,
            },
            timeout=_fill_slots_budget(declarations),
            **_leg_headers(_tok, trace_id, session_id),
        )
        if resp.status_code == 422:
            # A REFUSED PERSON IS NAMED, THEN DEGRADED. engine-o refuses `/fill_slots` with 422
            # `no_person` when the caller carries none (190, lane/74 2026-10-16). It is NOT
            # raised -- RULED 2026-10-16, see `FILL_SLOTS_REFUSED`; tests/planning/
            # test_fill_slots_seam.py seals it. The log names the refusal rather than the
            # generic non-200 below, and the result carries `FILL_SLOTS_REFUSED` to the run's
            # `subtask_slots_decision`. A DEFENCE, not a live case: this function sends the
            # token's person (`user_email`).
            try:
                _refusal = resp.json()
            except ValueError:
                _refusal = None
            if isinstance(_refusal, dict) and _refusal.get("error") == "no_person":
                context.log.warning(
                    "fill_slots refused no_person verb_iri=%s — running on defaults", verb_iri,
                )
                return _FillResult({}, {}, FILL_SLOTS_REFUSED)
        if resp.status_code != 200:
            context.log.warning(
                "fill_slots non-200 verb_iri=%s status=%s — running on defaults",
                verb_iri, resp.status_code,
            )
            return _FillResult({}, {})
        body = resp.json() or {}
    except CallerIdentityUnavailable:
        raise  # never "running on defaults": that is the service's answer to a person's question
    except Exception as exc:  # noqa: BLE001
        context.log.warning(
            "fill_slots unavailable verb_iri=%s (%s) — running on defaults", verb_iri, exc
        )
        return _FillResult({}, {})

    slots = body.get("slots") or {}
    if not isinstance(slots, dict):
        context.log.warning("fill_slots returned a non-object for %s", verb_iri)
        return _FillResult({}, {})

    # THE TRI-STATE, CARRIED. Fix (1) made `/fill_slots` report per-slot resolution and
    # REMOVE an unresolved referent from `slots` rather than passing the spoken name
    # through. Reading only `slots` here would throw that away at the boundary — and it is
    # the difference between an ask that can offer `I1` and one that only knows something
    # is missing. `E05` is exactly this case.
    resolution = body.get("resolution") or {}
    if not isinstance(resolution, dict):
        resolution = {}

    # LOUD BOTH WAYS. The finding this closes was a parameter vanishing in silence, so
    # what was extracted is logged as prominently as what was refused.
    if slots:
        context.log.info(
            "slots_filled verb_iri=%s %s (confidence=%s) %s",
            verb_iri, slots, body.get("confidence"), body.get("reasoning", "")[:160],
        )
    for r in body.get("refused") or []:
        context.log.warning("slot_refused_at_extraction verb_iri=%s %s", verb_iri, r)
    for name, rec in sorted(resolution.items()):
        if isinstance(rec, dict) and rec.get("outcome") not in (None, "", "exact"):
            context.log.info(
                "slot_resolution verb_iri=%s slot=%s outcome=%s spoken=%r candidates=%d",
                verb_iri, name, rec.get("outcome"), rec.get("spoken", ""),
                len(rec.get("candidates") or []),
            )
    refusals = tuple(
        {"name": r["name"], "reason": r.get("reason", ""), "spoken": r.get("spoken")}
        for r in (body.get("refusals") or [])
        if isinstance(r, dict) and isinstance(r.get("name"), str) and r["name"]
    ) if isinstance(body.get("refusals") or [], list) else ()
    return _FillResult(slots, resolution, "", refusals)


def _refused_slot_records(acceptance, extraction, not_extracted) -> list:
    """The `refused_slots` metadata: acceptance, then extraction, then not-extracted records,
    each tagged with its `stage`, one row per slot name (the earliest stage wins)."""
    out: list = []
    seen: set = set()
    for r in acceptance:
        out.append({"name": r.name, "reason": r.reason, "spoken": r.spoken, "stage": "acceptance"})
        seen.add(r.name)
    for stage, recs in (("extraction", extraction), ("not_extracted", not_extracted)):
        for r in recs:
            if r["name"] in seen:
                continue
            seen.add(r["name"])
            out.append({"name": r["name"], "reason": r["reason"], "spoken": r["spoken"],
                        "stage": stage})
    return out


def _log_subtask_sources_asset(
    context,
    *,
    engine_response: Dict[str, Any],
    verb_iri: str | None,
    sub_query: str,
) -> None:
    """Materialize a subtask_sources Dagster asset from the engine's
    response. The gateway projects this into the typed `sources` SSE
    event for the cortex-ui SourcesTrail.

    Engine response contract (Phase 3): if an engine attached the
    `sources` key to its response (top-level list[dict]), each dict
    matches the cortex-ui Source shape — `type`, `label`, `uri`,
    optional `snippet`, `relevance`, `open_url`. Engines that haven't
    been migrated yet (E and A in the first Phase 3 pass) don't
    include the key; the supervisor skips the materialization for
    them. SourcesTrail then renders its empty-state for those turns.

    The materialization metadata includes a JSON-serialized full
    `sources` list (so the gateway can deserialize and project) plus
    a `sources_count` summary scalar for at-a-glance Dagster UI audit.
    """
    sources = engine_response.get("sources") if isinstance(engine_response, dict) else None
    if not sources or not isinstance(sources, list):
        # Engine didn't attach sources (yet). Skip the asset.
        return

    # Defensive: cap at a reasonable max so a runaway engine response
    # can't fill Dagster metadata with megabytes of citations. 50 is
    # well above the 5-hit-per-tool-call default any engine uses today.
    capped = sources[:50]

    context.log_event(
        AssetMaterialization(
            asset_key=["subtask_sources"],
            metadata={
                "sources_count": MetadataValue.int(len(capped)),
                "verb_iri": MetadataValue.text(verb_iri or ""),
                "sub_query": MetadataValue.text(sub_query or ""),
                # Full payload as JSON text — the gateway deserializes.
                "sources_json": MetadataValue.text(json.dumps(capped)),
            },
        )
    )


def _log_subtask_access_denied_asset(
    context,
    *,
    engine_response: Dict[str, Any],
    sub_query: str,
) -> None:
    """Materialize a subtask_access_denied Dagster asset when an engine's
    response is a STRUCTURED access denial (Bug 2). The gateway projects
    this into a typed `access_denied` SSE event so the UI surfaces a
    'request access' state wired to the HITL /access_requests flow — the
    SPECIFIC denial signal, distinct from empty results / fumbles / errors.

    Engine contract: `status == "access_denied"`, with `denied_assets`
    (list[str] URNs) and `subject` (the authz_id the request is filed for).
    Emitted ONLY for that exact status — never for success/error — so the
    UI's request-access prompt fires only for real authorization denials.
    """
    if not isinstance(engine_response, dict):
        return
    if engine_response.get("status") != "access_denied":
        return
    denied = engine_response.get("denied_assets") or []
    context.log_event(
        AssetMaterialization(
            asset_key=["subtask_access_denied"],
            metadata={
                "denied_assets_json": MetadataValue.text(
                    json.dumps(denied[:20] if isinstance(denied, list) else [])
                ),
                "subject": MetadataValue.text(engine_response.get("subject") or ""),
                "sub_query": MetadataValue.text(sub_query or ""),
                "message": MetadataValue.text(engine_response.get("message") or ""),
            },
        )
    )


def _log_subtask_review_request_asset(
    context,
    *,
    engine_response: Dict[str, Any],
    sub_query: str,
) -> bool:
    """Materialize a `subtask_review_request` asset when the engine's answer asks for a human
    review (R-076). Returns whether one was emitted.

    THIS IS THE ORDINARY PATH'S ONLY CARRIER FOR THE REQUEST. Engine F renders a card from the
    results and the block does not survive into it (measured 2026-09-19 and again 2026-09-29 on
    fleet `ec055c49`: engine-safety's `/measure/draft_risk_assessment` answer for HAZ-1003
    carries `review_request` in full; the rendered turn carries none of it). The gateway reads
    this materialization after the run and opens the acceptance through the same body the
    direct path uses (`gateway._open_acceptances_from_run`).

    Emitted HERE, from the engine's own body and before the render, for the reason the direct
    path's consumer sits before its render: downstream of Engine F there is nothing to find.
    The block is read by `acceptance_request.review_request_of`, the gateway's own reader, so
    what counts as a request cannot differ between the two paths.
    """
    rr = acceptance_request.review_request_of(engine_response)
    if not rr:
        return False
    # I3: stamp the minted case key in place, so the asset below AND the engine response the
    # caller goes on to render both carry it.
    rr = acceptance_request.with_minted_ids(rr)
    engine_response["review_request"] = rr
    context.log_event(
        AssetMaterialization(
            asset_key=["subtask_review_request"],
            metadata={
                "review_request_json": MetadataValue.text(
                    json.dumps(rr, sort_keys=True, default=str)
                ),
                "kind": MetadataValue.text(str(rr.get("kind") or "")),
                "subject_ref": MetadataValue.text(str(rr.get("subject_ref") or "")),
                "sub_query": MetadataValue.text(sub_query or ""),
            },
        )
    )
    return True


_RELAYED_REFUSAL_STATUSES = (401, 403, 409)


def _account_of(sub_query, expert_response, refused: list) -> Optional[Dict[str, Any]]:
    """The answer's account for one subtask result. Never raises into the answer."""
    try:
        return account_entry(
            dict(sub_query=sub_query, expert_response=expert_response), refused)
    except Exception:  # noqa: BLE001 -- the account must never break a dispatch
        logger.warning("execute_subtask: could not build the answer's account", exc_info=True)
        return None


def _abstain_account_of(sub_query, disposition, refused: list) -> Optional[Dict[str, Any]]:
    """A slot abstain's account: not answered, no match. Reads only (slot, spoken). Never raises."""
    try:
        return abstain_entry(sub_query, disposition.slot, disposition.spoken, refused)
    except Exception:  # noqa: BLE001 -- the account must never break a dispatch
        logger.warning("execute_subtask: could not build the abstain account", exc_info=True)
        return None


def _without_account(results: List[Dict[str, Any]]) -> List[Any]:
    """The results as the engines downstream knew them: the answer's account is read only by the
    render step and `assert_every_engine_answered`. Engine F's fallback hands `raw_data` to a model,
    so an extra key there would be a prompt change nobody staged."""
    return [{k: v for k, v in r.items() if k != "account"} if isinstance(r, dict) else r
            for r in results]


def _window_refusal_from_422(context, endpoint, response) -> Optional[Dict[str, Any]]:
    """The refusal dict for an engine's 422 that names a refused window, else None. Never raises."""
    try:
        if getattr(response, "status_code", None) != 422:
            return None
        body = response.json()
        detail = body.get("detail") if isinstance(body, dict) else None
        if not isinstance(detail, dict):
            detail = body
        if not isinstance(detail, dict):
            return None
        code = detail.get("window_refused")
        if not isinstance(code, str) or not code:
            return None
        context.log.info("execute_subtask: engine at %s refused the window with 422 %s",
                         endpoint, code)
        return {"refused": True, "outcome": "window_refused", "window_refused": code,
                "asked": list(detail.get("asked") or []),
                "reason": detail.get("message"), "message": detail.get("message"),
                "status_code": 422}
    except Exception:  # noqa: BLE001 -- not a window refusal
        return None


def _refusal_from_engine_4xx(context, endpoint, response) -> Optional[Dict[str, Any]]:
    """The 200-style refusal dict for an engine's refusal-bearing 401/403/409, else None.

    None means "not a refusal": a status outside the three, a body that is not JSON, or JSON
    that carries no refusal. The caller then takes today's `raise_for_status()` path. Never
    raises -- this runs ahead of the transport handler.
    """
    status = getattr(response, "status_code", None)
    if status not in _RELAYED_REFUSAL_STATUSES:
        return None
    try:
        body = response.json()
    except Exception:  # noqa: BLE001 -- not JSON means not a refusal
        return None
    detail = body.get("detail") if isinstance(body, dict) else None
    if not isinstance(detail, dict):
        detail = body
    if not isinstance(detail, dict):
        return None
    r = detail.get("refusal")
    r_ok = isinstance(r, dict) and bool(r.get("policy_id")) and bool(r.get("missing_binding"))
    if not (r_ok or detail.get("refused") is True):
        return None
    err = detail.get("error")
    outcome = err if isinstance(err, str) and err else (detail.get("outcome") or "refused")
    data: Dict[str, Any] = {
        "refused": True,
        "outcome": outcome,
        "reason": detail.get("message") or detail.get("reason"),
        "status_code": status,
    }
    if r_ok:
        # The grantor map is LOADED here, on the deny path, from this image's policy rail. A
        # load failure or a malformed engine field must not turn a refusal back into a crashed
        # op, so it degrades to the engine's two names WITHOUT `grantable_by` -- an engine
        # never speaks for the deployment's grantor, even by default.
        try:
            data["refusal"] = relay_refusal({"refusal": r})["refusal"]
        except Exception:  # noqa: BLE001 -- the refusal still travels
            context.log.error("execute_subtask: could not fill the grantor for %s's refusal",
                              endpoint, exc_info=True)
            data["refusal"] = {"policy_id": str(r["policy_id"]),
                               "missing_binding": str(r["missing_binding"])}
    for k in ("connector", "fn", "hazard_id", "gap", "ask"):
        if k in detail:
            data[k] = detail[k]
    # A TYPED DENIAL KEEPS WHAT OPENS THE REQUEST-ACCESS FLOW. `_log_subtask_access_denied_asset`
    # reads these off this dict; without them the person gets a refusal and no way to ask.
    if detail.get("status") == "access_denied":
        for k in ("status", "denied_assets", "subject", "message"):
            if k in detail:
                data[k] = detail[k]
    context.log.info(
        "execute_subtask: engine at %s refused with %s %s", endpoint, status, outcome
    )
    return data


def _log_no_verb_decision(
    context,
    *,
    disposition: str,
    no_verb_reason: str,
    telemetry,
    rejected_verb_iri: str = "",
) -> None:
    """Record that a subtask ended with NO verb, and why.

    `execute_subtask` returns early at four points before the `subtask_slots_decision`
    materialization, so the gateway's `resolved_intent` kept /route_intent's extraction and an
    answer with no verb carried neither a verb nor any record of why. `verb_iri` is "" here:
    the rejected verb (exit 4) travels in `rejected_verb_iri`, never in `verb_iri`.
    """
    tel = telemetry or {}
    try:
        context.log_event(
            AssetMaterialization(
                asset_key=["subtask_slots_decision"],
                metadata={
                    "verb_iri": MetadataValue.text(""),
                    "disposition": MetadataValue.text(str(disposition or "")),
                    "no_verb_reason": MetadataValue.text(str(no_verb_reason or "")),
                    "fallback_detail": MetadataValue.text(
                        str(tel.get("fallback_reason") or "")
                    ),
                    "rejected_verb_iri": MetadataValue.text(str(rejected_verb_iri or "")),
                    "owner_persona": MetadataValue.text(""),
                    "subject_uri": MetadataValue.text(str(tel.get("subject_uri") or "")),
                    "subject_instance_id": MetadataValue.text(
                        str(tel.get("subject_instance_id") or "")
                    ),
                    "subject_instance_label": MetadataValue.text(
                        str(tel.get("subject_instance_label") or "")
                    ),
                    "accepted_slots": MetadataValue.text("{}"),
                    "bound_slot_sources": MetadataValue.text("{}"),
                    "refused_slots": MetadataValue.text("[]"),
                    "slot_resolution": MetadataValue.text("{}"),
                    "fill_slots": MetadataValue.text(""),
                },
            )
        )
    except Exception as exc:  # noqa: BLE001
        # NON-FATAL: provenance must not take an answer down.
        context.log.warning("subtask_slots_decision (no verb) materialization failed: %s", exc)


def decide_subtask_disposition(context, config, predicate, accepted_params, declared, resolution):
    """ADR-0033's route | ask | abstain for one routed subtask, decided after `accept_slots`.

    Public (no underscore) because it is the entry point a routing-only harness calls after
    `accept_slots`, the way it calls `_classify_route` and `_fill_slots_from_query`.
    """
    _disp_enum = _make_enumerator(
        context, user_email=config.user_email,
        entitled_domains=list(config.entitled_domains or []),
    )
    disposition = decide_disposition(
        accepted=accepted_params,
        declared=declared,
        resolution=resolution,
        enumerate_class=_disp_enum,
    )
    _raise_if_identity_failed(_disp_enum)

    # ── A FLAGGED VERB MAY NOT DISPATCH WITHOUT ITS INSTANCE ────────────────────────────
    #
    # The arity gate now FLAGS a single-asset verb on a set-shaped question rather than
    # excluding it, so the disposition can offer a menu instead of the answer being lost.
    # That is right for planning's verbs, where `arity_for` DERIVES "single" from a slot
    # that is both required and a referent — the very slot `decide_disposition` asks about.
    #
    # IT IS NOT SAFE ON ITS OWN, AND THE GATE'S ORIGINAL DEFECT IS THE PROOF. `arity` is a
    # DECLARED string on a mesh registration for every other engine, carrying no promise
    # that the verb has an askable slot. `describeAsset` is exactly that: declared single,
    # and the case the gate was built for — `show me data about customers` resolved to the
    # class Dataset, routed to a single-asset profiler, and honestly returned `assets: []`.
    # With no spoken-mandatory declaration, `decide_disposition` walks nothing, returns
    # ROUTE, and that zero-asset answer comes straight back.
    #
    # So the flag is a DISPATCH PRECONDITION, not a hint. Asked-and-answered binds the
    # instance and this never fires; nothing-to-ask abstains instead of dispatching. This is
    # the half of the old gate that must survive its own removal — a set-shaped question
    # still may not route to a single-asset verb SILENTLY.
    # `needs_instance` is set when no instance was RESOLVED from the question -- the gate
    # flags on `query_is_set`. That is not "the question named none": D-6 ("analyze the
    # dataset sensor_readings_hourly") named its dataset and still arrived here. So the
    # remaining condition is whether the disposition had anything to ask about. A verb with a spoken-mandatory declaration is already handled:
    # it either asked, or it routed because the slot got filled (a BIND answer arrives here
    # as an accepted param, and abstaining on THAT would refuse a question the user just
    # answered). A verb with no such declaration is the unaskable case.
    _askable = any(
        isinstance(d, dict) and d.get("kind") in _MUST_BE_SPOKEN_KINDS
        for d in (decode_declarations(declared) or [])
    )
    if (
        disposition.action == ROUTE
        and (predicate or {}).get("needs_instance")
        and not _askable
    ):
        context.log.info(
            "arity_precondition verb_iri=%s ABSTAIN — declared single-asset, the question "
            "named no instance, and the verb declares no spoken-mandatory slot, so there "
            "was nothing to ask about. Dispatching would answer a set question with a "
            "single-asset verb — the assets:[] defect the arity gate was built for.",
            (predicate or {}).get("verb_iri"),
        )
        # THE ABSTAIN NAMES WHAT IT NEEDED. Built without a `slot`, this printed
        # "I need a  and there are none to choose from yet" (D-6, `analyzeDataset`): a blank
        # noun, and a claim about a list nobody enumerated. The noun is the verb's own input class --
        # both predicate shapes carry `input_uri` -- so the card, its structured data and
        # the answer's account all say what the verb works on.
        disposition = disposition._replace(
            action=ABSTAIN, reason="needs_instance_no_ask",
            slot=instance_noun((predicate or {}).get("input_uri")) or None,
        )
    return disposition


def _unverified_expiry(token: str) -> Optional[float]:
    """The ``exp`` of a JWT, read WITHOUT verifying it (mirrors
    ``iagent.identity_vault._expiry_of``; mirrored so the supervisor process does not import
    the vault). It only decides how to NAME an engine's 401; it is never trusted as identity."""
    import base64
    try:
        payload = token.split(".")[1]
        exp = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))["exp"]
        return float(exp) if isinstance(exp, (int, float)) else None
    except Exception:  # noqa: BLE001 -- an unreadable token has no exp bound
        return None


def _caller_identity_result(config, predicate, sub_query, answerer_persona,
                            icause: str) -> Dict[str, Any]:
    """The subtask result for a call that was not made because the caller's identity is
    unavailable. One body for the redemption refusal and for an engine's 401 on an expired
    token, so the two cannot drift."""
    return {
        "persona": answerer_persona,
        "user_persona": config.user_persona,
        "answerer_persona": answerer_persona,
        "predicate_verb_iri": predicate.get("verb_iri"),
        "sub_query": sub_query,
        # ROUTING STATUS, carried so the CARD can key on the same thing the RECORD
        # does. routed to a specialist; the caller identity failed, not the routing
        "route_status": "matched",
        "expert_response": {
            # A DISTINCT status, never `engine_unreachable`: the engine is fine.
            # This is an identity fault, and naming it as one is what keeps the
            # next diagnosis from starting at the wrong pod.
            "status": "caller_identity_unavailable",
            # THE REASON NAMES WHICH STEP FAILED. "vault_redemption_failed" was
            # wrong for the most common case: when the supervisor cannot
            # authenticate itself, the vault is never contacted at all.
            "reason": icause,
            "message": _CALLER_IDENTITY_MESSAGES.get(
                icause, _CALLER_IDENTITY_DEFAULT_MESSAGE
            ),
            "data": "",
            "sources": [],
            # NO RAW EXCEPTION ON THE CARD. The detail is in the log and in the
            # op metadata, which is where an operator looks; a person who
            # asked a planning question is not that audience.
            "error": icause,
        },
    }


@op(ins={"task_def": In(Dict[str, Any])}, out=Out(Dict[str, Any]))
@step_spanned("supervisor.execute_subtask")
def execute_subtask(context, config: SupervisorQueryConfig, task_def: Dict[str, Any]) -> Dict[str, Any]:
    """
    Execute a single decomposed sub-task by routing it through the
    predicate graph (ADR-0009 Step F'.3).

    The previous body branched on ``task_def['domain']`` to pick between
    Engine DA / Engine E / Engine A. That `if/elif` is gone — the
    supervisor now asks Engine O's ``/search_predicates`` which predicate
    matches the verb the user wanted, scoped by the caller's entitled
    domains. Engines self-declare both their domains and their answerer
    persona at registration; the supervisor reads them off the matched
    predicate without a code change per engine.

    Notes on persona:
      * ``answerer_persona`` is the matched predicate's ``owner_persona``
        — drives the engine's response shape (BAML union resolution in
        Engine E, UI archetype in Engine F).
      * ``user_persona`` is the caller's identity-derived persona — drives
        UI prefs and is the answerer fallback when the predicate is
        persona-agnostic.
    """
    sub_query = task_def.get("sub_query", "")

    # Symmetric SPO routing: /resolve does subject classification (Weaviate
    # OntologyClass recall + ClassifyDomainIntent precision), then
    # /classify_predicate does the same for the verb side (predicate
    # Weaviate recall + ClassifyPredicate precision) with the resolved
    # subject as context. The yellow-zone band + VerifyVerbChoice gate
    # are gone — the LLM IS the classifier, not a second-guess gate over
    # BM25. The threshold below applies to the LLM's own confidence.
    routing_query = sub_query or config.user_query

    # Legacy single-domain hint. `entitled_domains[0]` is the prior
    # "first entitled wins" lock that funneled every multi-entitlement
    # user's query through the same domain regardless of query content
    # (Bug A confirmed 2026-06-28; full diagnosis in
    # [[ontology-class-pool-prov-contamination]]'s linked memory and
    # [[failure-mode-pluralism-in-fixes]]).
    #
    # The lock is now MITIGATED — _classify_route passes the full
    # `entitled_domains` list to Engine O via the new `domains` field,
    # and Engine O scopes the OntologyClass pool to the UNION of those.
    # The LLM picks the best match query-driven across them. We keep
    # `routing_domain` for the legacy /classify_predicate domain hint
    # (which has the same lock shape but is downstream of subject
    # resolution and a separate question — left for a follow-up if
    # the diagnosis surfaces it as material).
    routing_domain = (
        list(config.entitled_domains)[0]
        if config.entitled_domains else None
    )

    status, predicate, telemetry = _classify_route(
        context,
        routing_query,
        list(config.entitled_domains),
        routing_domain=routing_domain,
        entity_refs=list(config.entity_refs) if config.entity_refs else None,
        user_email=config.user_email,
        pre_resolved=dict(config.pre_resolved or {}),
        trace_id=getattr(config, "trace_id", "") or "",
        session_id=getattr(config, "session_id", "") or "",
    )

    # ------------------------------------------------------------------
    # Phase 1 observability: log AssetMaterialization for the route
    # decision + the compat-walk so the gateway can project them into
    # typed `route_decision` and `graph_trace` SSE events for the
    # cortex-ui grounding panel. The events are derived from REAL
    # Dagster asset materializations — the supervisor remains the
    # audit trail, the gateway never bypasses Dagster to fabricate
    # routing data.
    #
    # Architect's principle (banked at code-site): surface what the
    # pipeline did; never synthesize. Each metadata field below is a
    # value from a real /resolve, /find_compatible_verbs, or
    # /classify_predicate response — projected, not invented.
    # ------------------------------------------------------------------
    # Acting-persona provenance (ADR-0009 / ADR-0025): the CALLER persona +
    # domain the decision was computed under. Persona-driven routing means
    # the same query can pick different verbs under different personas — so
    # this is the missing premise that makes a divergence self-explaining
    # ("describeAsset as DATA_STEWARD" vs "enumerateCatalog as
    # DATA_ENGINEER"). Distinct from owner_persona (the answerer-side).
    # Captured on the decision record, not just the live HUD.
    telemetry["acting_persona"] = config.user_persona or ""
    telemetry["acting_domains"] = list(config.entitled_domains or [])
    try:
        _log_subtask_route_assets(
            context,
            telemetry=telemetry,
            predicate=predicate,
            status=status,
            sub_query=sub_query,
        )
    except Exception as mat_err:  # pragma: no cover — best-effort
        # Observability failure must not break the routing decision —
        # log and continue so a malformed metadata write doesn't kill
        # the user's query.
        context.log.warning(
            "Failed to log subtask route asset materializations "
            "(non-fatal — routing continues): %s", mat_err,
        )

    # Routing decision table (simpler than the prior version: no
    # yellow-zone band):
    #   matched  + confidence ≥ threshold → specialist
    #   matched  + confidence < threshold → Engine A fallback (low_confidence)
    #   no_match                          → Engine A fallback (no_predicate_matched)
    #   infra_error                       → abort with INFRA_ERROR signal
    if status == _ROUTING_INFRA_ERROR:
        _log_no_verb_decision(
            context, disposition="infra_error", no_verb_reason="routing_infra_error",
            telemetry=telemetry,
        )
        # Infrastructure outage — must surface, NOT mask via fallback.
        # Same reasoning that drove the ADR-0009 Cypher-fallback removal:
        # silent degradation hides the signal ops needs to fix the outage.
        context.log.error(
            f"Aborting subtask due to routing infrastructure error "
            f"(query={routing_query!r}). Engine O must recover before "
            f"this subtask can be retried. telemetry={telemetry}"
        )
        return {
            "persona": config.user_persona,
            "user_persona": config.user_persona,
            "answerer_persona": None,
            "sub_query": sub_query,
            # ROUTING STATUS, carried so the CARD can key on the same thing the RECORD
            # does. the subtask could not run
            "route_status": "infra_error",
            "disposition": "infra_error",
            "expert_response": {
                "status": "INFRA_ERROR",
                "summary": _OUTAGE_SUMMARY,
            },
        }

    if status == _ROUTING_NO_MATCH:
        # ── AN ABSTAIN IS NOT A COVERAGE GAP ────────────────────────────────────────────────
        #
        # ADR-0008 sent every registry COVERAGE GAP to the generalist. Since fault i, part b
        # (ruled 2026-12-28, ADR-0008 amendment), only `no_compatible_verbs` still goes there;
        # `subject_unknown`, `instance_not_found` and `domain_scope_excluded` abstain with the
        # router's own sentence — see the block after this one.
        #
        # `no_verb_classified` IS A DIFFERENT FACT. Candidates existed, the classifier read
        # them, and it declined to guess. Sending that to a generalist turns the system's most
        # honest answer into a search: measured 2026-09-16, "how concentrated is purchasing on
        # lot 4" abstained correctly and then rendered as a DATA_ENGINEERING catalog refusal
        # from Engine A — a question about cost answered with an entitlement complaint about
        # DataHub. The user is told they lack access to something they never asked for.
        #
        # SO THE ABSTAIN IS THE ANSWER, AND IT CARRIES ITS CANDIDATES. "No verb fit; these were
        # considered" is actionable — the reader can rephrase toward one of them — where a
        # catalog refusal is not actionable in any direction.
        _fb_reason = (telemetry or {}).get("fallback_reason")
        # `candidate_verbs` IS THE TELEMETRY KEY, not `candidate_verb_iris`. The latter is the
        # field name on classify's RESPONSE; the supervisor reads it into `candidates` and
        # stores it under the shorter name. Reading the response's spelling here returns an
        # empty list on every call — the message would render "No registered capability fit"
        # and never name one, which is the abstain WITHOUT the part that makes it actionable.
        # Caught by checking the key rather than the shape: an empty list is a legal value, so
        # nothing would have failed.
        _considered = [
            c for c in ((telemetry or {}).get("candidate_verbs") or [])
            if c and c != "UNKNOWN"
        ]
        if _fb_reason == "no_verb_classified":
            _log_no_verb_decision(
                context, disposition="abstain", no_verb_reason="no_verb_classified",
                telemetry=telemetry,
            )
            context.log.info(
                "routing_abstain_rendered sub_query=%r considered=%s — NOT falling through to "
                "the generalist; the classifier declined among real candidates.",
                sub_query, _considered,
            )
            return {
                "persona": config.user_persona,
                "user_persona": config.user_persona,
                "answerer_persona": config.user_persona,
                "predicate_verb_iri": None,
                "fallback_reason": "no_verb_classified",
                "fallback_score": None,
                "sub_query": sub_query,
                # NOT `no_match`: the card must be able to tell "nothing covers this" from
                # "something might, and the system would not guess which".
                "route_status": "abstained",
                "disposition": ABSTAIN,
                "expert_response": {
                    "status": "no_verb_classified",
                    "reason": "no_verb_classified",
                    "message": (
                        "No registered capability confidently fit that question. "
                        + (
                            "These were considered: " + ", ".join(_considered) + ". "
                            "Naming one, or rephrasing toward it, will route."
                            if _considered else
                            "Nothing comparable was in scope for this subject."
                        )
                    ),
                    # THE CANDIDATES TRAVEL AS DATA, not only inside the sentence, so a card can
                    # draw them as choices rather than re-parsing prose.
                    "candidates": _considered,
                    "data": "",
                    "sources": [],
                },
            }

        # ── THE ROUTER SAYS WHY, WITHOUT A MODEL (fault i, part b, ruled 2026-12-28) ────────
        #
        # Rows X-2, X-5, X-6, K-2 and K-5 each reached the generalist on one of these reasons,
        # and each reply explained the miss as a missing DATA_ENGINEERING entitlement: the
        # generalist searched the one thing it could, the catalog, and its refusal — true, but
        # for a read nobody asked for — became the answer. The router held the real reason.
        #
        # THREE REASONS ABSTAIN. With no grounded subject, a named thing no resolver can find,
        # or every answering verb outside the caller's access, the generalist has nothing to
        # stand on. The reply is the router's sentence and its candidates, like
        # `no_verb_classified` above. `domain_scope_excluded` names no candidates: any of
        # them would point at what lies outside the person's access (the 12-19 rule).
        #
        # ONE REASON KEEPS THE GENERALIST. On `no_compatible_verbs` the subject is known, so
        # a best effort can help — but the reply LEADS with the router's sentence, and a
        # generalist whose only reads were refused catalog searches is replaced by a note.
        _tel = telemetry or {}
        # AN UNREACHABLE RESOLVER IS AN OUTAGE, NOT A QUESTION NOBODY UNDERSTOOD (rev-c on
        # #1025). `_resolve_subject` reports it as UNKNOWN with `_RESOLVE_UNREACHABLE_PREFIX`,
        # which reads as `subject_unknown`; telling the person "I could not tell what this
        # question is about" would mask the outage, so it surfaces as `infra_error`, the same
        # rule as the routing outage above.
        if (
            _fb_reason == "subject_unknown"
            and str(_tel.get("subject_uri") or "") == "UNKNOWN"
            and str(_tel.get("subject_reasoning") or "").startswith(_RESOLVE_UNREACHABLE_PREFIX)
        ):
            _log_no_verb_decision(
                context, disposition="infra_error", no_verb_reason="resolve_unreachable",
                telemetry=telemetry,
            )
            # The question goes in as sha8 and length, as on the abstain line (saf, 12-31).
            _typed = str(sub_query or "")
            context.log.error(
                "Aborting subtask: Engine O /resolve could not be reached, so the subject "
                "never grounded (query sha8=%s len=%d). This is an outage, not subject_unknown.",
                hashlib.sha256(_typed.encode("utf-8", "backslashreplace")).hexdigest()[:8],
                len(_typed),
            )
            return {
                "persona": config.user_persona,
                "user_persona": config.user_persona,
                "answerer_persona": None,
                "sub_query": sub_query,
                "route_status": "infra_error",
                "disposition": "infra_error",
                "expert_response": {
                    "status": "INFRA_ERROR",
                    "summary": _OUTAGE_SUMMARY,
                },
            }
        if _fb_reason in ROUTER_ABSTAINS:
            _log_no_verb_decision(
                context, disposition="abstain", no_verb_reason=str(_fb_reason),
                telemetry=telemetry,
            )
            # ENGINE O'S OWN `domain_scope_excluded` KEEPS ENGINE O'S MESSAGE (rev-c on #1025).
            # Engine O sets it after checking what the person holds, and names the domain they
            # hold but have not made active (the 2026-11-16 ruling), so "Nothing within your
            # access answers this." would be untrue for them. The router's sentence is used
            # only where the router itself found the verbs out of scope (a grounded subject).
            _engine_o_message = str(_tel.get("subject_reasoning") or "").strip()
            if (
                _fb_reason == "domain_scope_excluded"
                and str(_tel.get("subject_uri") or "") == "UNKNOWN"
                and _engine_o_message
            ):
                _sentence = _engine_o_message
            else:
                _sentence = first_sentence(
                    str(_fb_reason),
                    identifier=str(_tel.get("subject_extracted_identifier") or ""),
                )
            _names = (
                [] if _fb_reason == "domain_scope_excluded"
                else candidate_labels(_tel.get("subject_candidates"))
            )
            # What the person typed reaches this line as its sha8 and length only (saf, 12-31:
            # a new line copies the rule, not its neighbour). The reason and the candidates are
            # catalog labels the person may see, so they stay as built.
            _typed = str(sub_query or "")
            context.log.info(
                "routing_abstain_rendered sub_query sha8=%s len=%d reason=%s candidates=%s — "
                "the router's sentence, NOT the generalist",
                hashlib.sha256(_typed.encode("utf-8", "backslashreplace")).hexdigest()[:8],
                len(_typed), _fb_reason, _names,
            )
            return {
                "persona": config.user_persona,
                "user_persona": config.user_persona,
                "answerer_persona": config.user_persona,
                "predicate_verb_iri": None,
                "fallback_reason": _fb_reason,
                "fallback_score": None,
                "sub_query": sub_query,
                "route_status": "abstained",
                "disposition": ABSTAIN,
                "expert_response": {
                    "status": _fb_reason,
                    "reason": _fb_reason,
                    "message": abstain_message(_sentence, _names),
                    "candidates": _names,
                    "data": "",
                    "sources": [],
                },
            }

        # Per ADR-0008: registry coverage gap → generalist fallback.
        _log_no_verb_decision(
            context, disposition="fallback", no_verb_reason="no_predicate_matched",
            telemetry=telemetry,
        )
        _out = _call_engine_a_fallback(
            context,
            sub_query=sub_query,
            config=config,
            fallback_reason="no_predicate_matched",
            fallback_score=None,
            rejected_predicate=None,
            telemetry=telemetry,
        )
        if _fb_reason in ROUTER_LEADS:
            _er = _out.get("expert_response")
            if isinstance(_er, dict):
                _sentence = first_sentence(
                    str(_fb_reason),
                    subject=subject_label(
                        str(_tel.get("subject_uri") or ""), _tel.get("subject_candidates"),
                    ),
                )
                _out["expert_response"] = {
                    **_er,
                    "summary": lead_generalist(
                        _sentence, _er.get("summary") or "",
                        refused_reads=_er.get("refused_reads"),
                        sources=_er.get("sources"),
                        tools_called=_er.get("tools_called"),
                    ),
                }
        return {**_out, "disposition": "fallback"}

    # status == _ROUTING_MATCHED — apply the threshold against the LLM's
    # confidence (replaces the BM25 + yellow-zone gate machinery).
    assert predicate is not None
    score = predicate.get("score")
    threshold = config.predicate_fallback_score_threshold

    context.log.info(
        "predicate_routing_score score=%s threshold=%s verb_iri=%s "
        "subject_uri=%s subject_conf=%s",
        score if score is not None else "none",
        threshold,
        predicate.get("verb_iri"),
        telemetry.get("subject_uri"),
        telemetry.get("subject_confidence"),
    )

    if score is None or score < threshold:
        _log_no_verb_decision(
            context, disposition="fallback", no_verb_reason="low_confidence",
            telemetry=telemetry,
            rejected_verb_iri=str(predicate.get("verb_iri") or ""),
        )
        return {**_call_engine_a_fallback(
            context,
            sub_query=sub_query,
            config=config,
            fallback_reason="low_confidence",
            fallback_score=score,
            rejected_predicate=predicate,
            telemetry=telemetry,
        ), "disposition": "fallback"}

    if not (predicate.get("endpoint") or "").strip():
        # A renderer (a `mesh:rendersAs` row) has no endpoint: it is a display format, not a
        # routable verb. Routing's candidate set excludes it; if one arrives anyway, abstain with
        # no HTTP call and no generalist fallback.
        _rendered_iri = str(predicate.get("verb_iri") or "")
        _log_no_verb_decision(
            context, disposition="abstain", no_verb_reason="no_endpoint",
            telemetry=telemetry, rejected_verb_iri=_rendered_iri,
        )
        return {
            "persona": config.user_persona,
            "user_persona": config.user_persona,
            "answerer_persona": config.user_persona,
            "predicate_verb_iri": _rendered_iri,
            "fallback_reason": "no_endpoint",
            "fallback_score": None,
            "sub_query": sub_query,
            "route_status": "abstained",
            "disposition": ABSTAIN,
            "expert_response": {
                "status": "no_endpoint",
                "reason": "no_endpoint",
                "message": (
                    f"The matched capability ({_rendered_iri}) is a display format, "
                    "not something that can answer a question."
                ),
                "candidates": [],
                "data": "",
                "sources": [],
            },
        }

    endpoint = predicate["endpoint"]
    answerer_persona = predicate.get("owner_persona") or config.user_persona

    # Domain context is sourced from the predicate's declared scope (first
    # entry if multi-domain) so engines that still segregate data by domain
    # (Engine W, Engine E label filters) keep working.
    predicate_domains = predicate.get("domains") or []
    routing_domain = predicate_domains[0] if predicate_domains else None

    # Engine DA needs a DataHub schema map injected; we ship it for any
    # data-engineering-scoped predicate so the engine doesn't have to
    # round-trip itself.
    dynamic_schema_map = ""
    if "DATA_ENGINEERING" in predicate_domains:
        dynamic_schema_map = get_datahub_context(DATAHUB_WRAPPER_URL)

    # ---------------------------------------------------------------------
    # THE CARRY. docs/plans/slots-are-extracted-then-dropped-at-dispatch.md
    #
    # This is the boundary the finding named: everything above resolves a verb, everything
    # below calls it, and until now no argument the SPEAKER named crossed. A question
    # saying "by initiative" reached a verb whose `group_by` defaulted to `org` and came
    # back with organisations - rendering cleanly, with clean provenance, and with no
    # surface on which a reader could notice.
    #
    # FILTERED against the verb's own declarations before it crosses, because this same
    # line is what would otherwise let a spoken value land on a ROUTE-SUPPLIED argument
    # (`ops`, `baseline_state`) - which is not parameterising a question but supplying the
    # evidence the answer is computed from. See iagent_pure/slot_acceptance.py.
    # THE SLOT-FILLER, called HERE because this is the first moment the phrase and the
    # verb are both known. /route_intent receives only the query (ADR-0009 Step F'.6
    # removed candidate_verb on purpose), so there is nothing to fill against at that hop.
    # See docs/plans/the-slot-filler-belongs-where-the-verb-is-known.md.
    #
    # `config.slots` still wins when present: a caller that supplies slots explicitly is
    # not overridden by a model. Extraction fills the gap, it does not take the wheel.
    spoken = dict(config.slots or {})
    # ── PROVENANCE, TRACKED BESIDE EVERY MERGE INTO `spoken` ────────────────────────────
    #
    # `spoken` is assembled from four distinct origins and then flattened; after the last
    # merge there is no way to tell them apart. The distinction is what decides whether a
    # value may later be promoted to a resolved instance, so it is recorded as it arrives.
    # Config slots came from an API CALLER and no validator has seen them.
    _slot_sources: dict = {k: SLOT_SOURCE_SUPPLIED for k in spoken}
    declared = predicate.get("slots")
    resolution: Dict[str, Any] = {}

    # ── A RESPEAK ANSWER IS A SPOKEN SLOT VALUE, AND NOTHING MORE ───────────────────────
    #
    # The ask had no menu (that is what makes it a RESPEAK), so the answer is WORDS, not an
    # id. Merging it into `spoken` puts it exactly where a value the user said belongs: the
    # acceptance filter and the resolution ladder then run on it identically to a value they
    # had said in the first question. It is never bound directly — binding a person's typing
    # is the fabricated-pick hole with human handwriting on it, and it reaches an engine as
    # a 422.
    #
    # THIS IS WHY THE ANSWER NO LONGER RIDES INSIDE THE QUERY. It used to be concatenated —
    # "<phrase> (<slot>: <answer>)" — so the ONLY way back into resolution was for the filler
    # to re-extract it from a sentence the system had written to itself. Now it arrives named,
    # the phrase stays byte-equal to what the user asked, and nothing has to be parsed back
    # out of prose.
    if config.spoken_slot and config.spoken_answer:
        spoken = {**spoken, config.spoken_slot: config.spoken_answer}
        # Typed against a RESPEAK ask where no menu existed — not `picked`.
        _slot_sources[config.spoken_slot] = SLOT_SOURCE_SPOKEN
        context.log.info(
            "respeak_answer slot=%s carried as a spoken value (not bound: no menu was "
            "offered, so it resolves like any other thing the user said)",
            config.spoken_slot,
        )

    # ── THE ANSWER TO AN ASK, ARRIVING BACK ─────────────────────────────────────────────
    # A pick is validated against a RECOMPUTED menu, never against one the client echoes
    # (self-certifying: a caller that can send the pick can send a menu permitting it) and
    # never against one this process held between turns (the lifetime the stateless re-route
    # exists to avoid). Recomputing also buys freshness: a pick against a menu that has since
    # changed is refused rather than honoured because a stale copy still permits it.
    #
    # It merges OVER `config.slots` because a person choosing from a menu outranks both an
    # extraction and a caller-supplied default — ADR-0033 #5's user-confirmed provenance,
    # applied at the only point that can check it.
    if config.bound_slots and declared:
        _pick_enum = _make_enumerator(
            context, user_email=config.user_email,
            entitled_domains=list(config.entitled_domains or []),
        )
        picked, refusals, bound_resolution = validate_bound_slots(
            config.bound_slots,
            declared=declared,
            enumerate_class=_pick_enum,
        )
        _raise_if_identity_failed(_pick_enum)
        for refusal in refusals:
            # LOUD. A refused pick is the menu-integrity guard doing its job, and it is the
            # one refusal a user can actually see the consequence of.
            context.log.warning(
                "bound_slot_refused verb_iri=%s %s", predicate.get("verb_iri"), refusal
            )
        if picked:
            context.log.info(
                "bound_slots_accepted verb_iri=%s %s", predicate.get("verb_iri"), picked
            )
            spoken = {**spoken, **picked}
            # Chosen from a menu THIS SYSTEM enumerated, validated by `validate_bound_slots`
            # against that menu at this hop. The one human-answer source a validator has seen.
            _slot_sources.update({k: SLOT_SOURCE_PICKED for k in picked})
            # THE PICK GETS A ROW. `slot_resolution` is what the disclosure strip
            # renders, and a slot the user chose from a menu had no entry in it — so
            # the strip drew nothing for the one thing the person did most directly.
            # Merged here rather than in the filler because a BIND never reaches the
            # filler at all; that is what made the row missing rather than wrong.
            resolution = {**resolution, **bound_resolution}

    _fill_slots_outcome = ""
    _extraction_refusals: tuple = ()
    _filler_ran = False
    if getattr(config, "message_is_label", False):
        # THE QUERY IS A LABEL (a measure picked from the askable list): never slot-filled.
        # An unbound mandatory parameter becomes the ask at the disposition point below.
        pass
    elif not spoken and declared:
        filled = _fill_slots_from_query(
            context,
            query=sub_query,
            verb_iri=predicate.get("verb_iri") or "",
            declarations=declared,
            acting_domains=list(config.entitled_domains or []),
            # THE ROUTED SUBJECT CLASS, same `telemetry["subject_uri"]` logged a few lines
            # above as `predicate_routing_score ... subject_uri=%s`; "" when /resolve found
            # nothing (subject_uri == "UNKNOWN" reads as absent to engine-o's gate too).
            subject_uri=str(telemetry.get("subject_uri") or ""),
            user_email=config.user_email,
            trace_id=getattr(config, "trace_id", "") or "",
            session_id=getattr(config, "session_id", "") or "",
        )
        spoken, resolution = filled.slots, filled.resolution
        _fill_slots_outcome = filled.fill_slots
        _extraction_refusals = tuple(getattr(filled, "refusals", ()) or ())
        _filler_ran = True
        # Extracted from the question by the slot filler, which resolves against the graph.
        _slot_sources.update({k: SLOT_SOURCE_FILLED for k in (spoken or {})})

    accepted = accept_slots(spoken, declared, _slot_sources)
    if getattr(accepted, "unsourced", ()):
        context.log.warning(
            "accepted slot(s) %s carry NO source - they will not be carried to the next hop",
            list(accepted.unsourced),
        )
    for refusal in accepted.refusals:
        # LOUD, per the ruling. A dropped slot is a question the system did not answer as
        # asked, and the whole finding is that this used to happen in total silence.
        context.log.warning(
            "slot_refused verb_iri=%s %s", predicate.get("verb_iri"), refusal
        )

    # A phrase from a slot's fixed list that was spoken but placed nowhere: recorded, not dropped.
    _not_extracted: list = []
    if _filler_ran:
        _not_extracted = unplaced_phrases(
            sub_query,
            declared,
            accepted.params,
            [r.name for r in accepted.refusals] + [r["name"] for r in _extraction_refusals],
        )
        for _u in _not_extracted:
            context.log.warning(
                "slot_not_extracted verb_iri=%s %s=%r",
                predicate.get("verb_iri"), _u["name"], _u["spoken"],
            )

    _refused_records = _refused_slot_records(
        accepted.refusals, _extraction_refusals, _not_extracted)

    # -----------------------------------------------------------------------------------
    # THE DISPOSITION POINT - ADR-0033's `route | ask | abstain`, decided here because this
    # is the only line where the phrase, the routed verb, the declarations and the accepted
    # slots are all in hand. Everything above resolves; everything below dispatches.
    #
    # WHAT THIS REPLACES, measured: `plan_dependency_neighborhood` without `project_id`
    # raised TypeError and the caller got
    #   400 bad params ... missing 1 required keyword-only argument: 'project_id'
    # - a Python signature error rendered to a person who asked about phases. The missing
    # thing was one sentence away from them and the system had no way to ask for it.
    #
    # THE TRIGGER CANNOT REACH AN OPTIONAL SLOT. `decide_disposition` walks only
    # spoken-mandatory declarations, so `E04` (misses `direction`) and `C04` (misses
    # `site_id`, `window`) still route on their defaults - both are genuine misses of
    # information the user supplied, and both MUST still route. ADR-0033 #4: a system that
    # asks when it knows is worse than one that guesses when it doesn't.
    # -----------------------------------------------------------------------------------
    disposition = decide_subtask_disposition(
        context, config, predicate, accepted.params, declared, resolution,
    )
    # ── subtask_slots_decision — THE HOP THAT WAS NEVER THERE ────────────────────────
    #
    # `resolved_intent` on the AnswerArtifact has always been populated from
    # /route_intent's ExtractIntent output — mode and entity_refs, captured before any
    # resolution happens — and never updated afterwards. A field named for resolution
    # holding extraction, written once at the start of the run.
    #
    # AND THE DATA COULD NOT HAVE REACHED IT. `_log_subtask_route_assets` fires ~150 lines
    # ABOVE this one, before /fill_slots has run, so the routing materialization carries
    # subject, verb, candidates and fallback_reason and no slots at all. The gateway had
    # nothing to write even if it had wanted to; the capture point preceded the data.
    #
    # THIS IS THE ONLY LINE WHERE THE WHOLE ANSWER TO "WHAT DID THE SYSTEM UNDERSTAND"
    # EXISTS: the phrase, the routed verb, the declarations, the accepted parameters, the
    # ones it REFUSED and why, the per-slot resolution outcomes, and the disposition. The
    # comment above says everything below dispatches — so this is also the last moment
    # before the understanding turns into an action.
    #
    # REFUSALS ARE CARRIED, not just acceptances. A dropped slot is a question the system
    # did not answer as asked, and an artifact recording only what it accepted would be the
    # silent-narrowing shape at the provenance layer: a record that reads as complete
    # because the omission left no trace in it.
    try:
        context.log_event(
            AssetMaterialization(
                asset_key=["subtask_slots_decision"],
                metadata={
                    "verb_iri": MetadataValue.text(str(predicate.get("verb_iri") or "")),
                    "disposition": MetadataValue.text(str(disposition.action or "")),
                    "no_verb_reason": MetadataValue.text(""),
                    "fallback_detail": MetadataValue.text(
                        str((telemetry or {}).get("fallback_reason") or "")
                    ),
                    "rejected_verb_iri": MetadataValue.text(""),
                    # THE SUBJECT, BESIDE THE VERB IT WAS CHOSEN FOR. `resolved_intent`
                    # recorded the verb alone, which makes the pair unreconstructible: an
                    # answered ask carries `mesh:planCapabilityPath` and no record of the
                    # subject that verb was found compatible WITH, so a follow-up has to run
                    # /resolve and /classify_predicate again to get back to a (subject, verb)
                    # the ask had already established. Measured 2026-09-07: the ask and its
                    # pick both resolved to mesh:planCapabilityPath, and the pick paid the
                    # full pipeline to re-derive it.
                    #
                    # Read off the routing telemetry, the one place both halves exist at once.
                    # THE PERSONA THAT OWNS THE VERB, so a re-route can rebuild the
                    # agent roster without asking /plan for it. The roster is what fires the
                    # HUD's plan step (gateway consumes `active_agent_roster`), so skipping
                    # /plan without carrying this would leave the step firing with an empty
                    # cast - a visible regression traded for a latency win, which is not a
                    # trade worth making silently.
                    "owner_persona": MetadataValue.text(
                        str(predicate.get("owner_persona") or "")
                    ),
                    "subject_uri": MetadataValue.text(
                        str(telemetry.get("subject_uri") or "")
                    ),
                    "subject_instance_id": MetadataValue.text(
                        str(telemetry.get("subject_instance_id") or "")
                    ),
                    "subject_instance_label": MetadataValue.text(
                        str(telemetry.get("subject_instance_label") or "")
                    ),
                    "accepted_slots": MetadataValue.text(
                        json.dumps(accepted.params, default=str)
                    ),
                    # THE FIELD THAT WAS READ AND NEVER WRITTEN. Without it every chain-slot
                    # lookup returns {} and the gate's bound-slot read plus the instance
                    # promotion are inert, with their seals green on fabricated input (R-057).
                    "bound_slot_sources": MetadataValue.text(
                        json.dumps(
                            getattr(accepted, "bound_slot_sources", {}) or {}, default=str,
                        )
                    ),
                    # STRUCTURED, NOT PROSE. This was `[str(r) for r in refusals]`, which
                    # renders as "program_id='meridian' refused (undeclared)" — and a surface
                    # wanting the slot NAME had to parse an English sentence to get it. That
                    # is presence-is-not-content in a field, the same defect this repo named
                    # for `too_many`'s count reaching the card only inside message prose.
                    # `Refusal.__str__` stays exactly as it is: it is right for a LOG LINE,
                    # which is a thing a person reads, and wrong for a payload, which is a
                    # thing a renderer reads.
                    "refused_slots": MetadataValue.text(
                        json.dumps(
                            _refused_slot_records(
                                accepted.refusals, _extraction_refusals, _not_extracted
                            ),
                            default=str,
                        )
                    ),
                    "slot_resolution": MetadataValue.text(
                        json.dumps(resolution, default=str)
                    ),
                    # WHAT THE RUN USED: every accepted param plus each declared default nobody
                    # bound. Display only; `bound_slot_sources` above never holds a default.
                    "settings": MetadataValue.text(
                        json.dumps(
                            settings_record(
                                declared, accepted.params,
                                getattr(accepted, "bound_slot_sources", {}) or {},
                                resolution, defaults_used(declared, accepted.params),
                            ),
                            default=str,
                        )
                    ),
                    # `refused` when engine-o refused the fill for want of a person (see
                    # `FILL_SLOTS_REFUSED`), "" otherwise. Carried to `resolved_intent`.
                    "fill_slots": MetadataValue.text(_fill_slots_outcome),
                },
            )
        )
    except Exception as exc:  # noqa: BLE001
        # NON-FATAL, matching every other capture on this path. Provenance that fails must
        # not take an answer down — a run that succeeded and recorded nothing is worse than
        # one that succeeded and recorded less, but both beat one that did not run.
        context.log.warning("subtask_slots_decision materialization failed: %s", exc)

    if disposition.action != "route":
        context.log.info(
            "slot_disposition=%s verb_iri=%s slot=%s reason=%s option_source=%s "
            "options=%d free_text_reason=%s",
            disposition.action, predicate.get("verb_iri"), disposition.slot,
            disposition.reason, disposition.option_source, len(disposition.options),
            disposition.free_text_reason,
        )
        # SEPARATE COUNTERS, because a shrinking ask population must be readable. An ask on
        # a slot the phrase DID carry is a filler regression surfacing as a question; folded
        # into one counter, a degrading filler looks like a feature getting more use. `E04`
        # was such a case two runs ago and is not one now, which is the success mode.
        try:
            context.add_output_metadata({
                "slot_disposition": disposition.action,
                "slot_disposition_slot": disposition.slot or "",
                "slot_disposition_reason": disposition.reason,
                "ask_on_present_in_phrase": bool(disposition.spoken),
                "ask_on_absent_from_phrase": not disposition.spoken,
            })
        except Exception:  # pragma: no cover - metadata must never break a dispatch
            pass
        return {
            "persona": answerer_persona,
            "user_persona": config.user_persona,
            "answerer_persona": answerer_persona,
            "predicate_verb_iri": predicate.get("verb_iri"),
            "sub_query": sub_query,
            # A DISTINCT typed status, never borrowed. The surface for this is deferred by
            # ADR-0033's archetype-unity constraint - it and ADR-0032's goal-shape card are
            # ONE card, designed once with cortex in the room - so until that lands the UI
            # renders `message`, which is written to stand on its own. Per the
            # registered-or-honest-fallback rule an unregistered kind must degrade VISIBLY
            # rather than borrow another species' affordances; that is how the triage card
            # came to offer Approve/Reject on a failure.
            # ROUTING STATUS, carried so the CARD can key on the same thing the RECORD
            # does. an ask IS the answer for a matched route
            "route_status": "matched",
            "disposition": disposition.action,
            "expert_response": (_ask_er := ask_card(
                disposition,
                verb_iri=predicate.get("verb_iri") or "",
                sub_query=sub_query,
                accepted=accepted.params,
            )),
            "account": (
                _abstain_account_of(sub_query, disposition, _refused_records)
                if disposition.action == ABSTAIN
                else _account_of(sub_query, _ask_er, _refused_records)
            ),
        }

    payload = {
        "user_query": sub_query,
        # ADR-0009 persona split: both fields surfaced explicitly.
        "user_persona": config.user_persona,
        "answerer_persona": answerer_persona,
        # Legacy aliases so engines that haven't migrated still work; both
        # point to answerer_persona, which is what the old `persona` field
        # was driving (response shape) in practice.
        "persona": answerer_persona,
        # `domain` is set below the literal, and only when there is one.
        # 2026-07-03 SECURITY-CORRECTNESS: thread the caller's REAL
        # entitled_domains on the SPECIALIST dispatch too. The stopgap
        # (2026-07-02) added this to _call_engine_a_fallback but MISSED
        # this specialist path — so an ENTITLED caller (alice picking
        # DATA_ENGINEER·DATA_ENGINEERING) whose ownership query routes
        # to Engine A via the lookupOwnership verb had her scope
        # dropped, Engine A's search_datahub sent empty entitled_domains
        # to query_metadata, and the gate denied her (empty = fail-
        # closed). Failed CLOSED (no leak) but wrongly denies the
        # entitled. Engines that call the catalog (Engine A's
        # search_datahub) read this to forward the caller's real scope
        # to query_metadata's gate.
        "entitled_domains": list(config.entitled_domains),
        # ADR-0025 hop 2: the caller's ENTITLEMENT KEY travels WITH
        # entitled_domains on the SPECIALIST path too — the EXACT twin of
        # the miss the comment above documents. The email was first added
        # only to the generalist fallback (_call_engine_a_fallback); this
        # specialist dispatch (alice's DATA_ENGINEER ownership queries route
        # here) MUST carry it as well or Engine A's search_datahub sends an
        # empty caller_email to query_metadata's Topaz ask and the entitled
        # caller is fail-CLOSED denied. Caught by the flag-on seal: bob
        # (fallback path) threaded, alice (this path) came through empty.
        "user_email": config.user_email,
        "dynamic_schema_map": dynamic_schema_map,
        "user_id": config.user_id,
        # Hand the matched predicate to the engine for observability /
        # provenance — engines can log which verb_iri served the call.
        "predicate_verb_iri": predicate.get("verb_iri"),
        # ADR-0017: Engine A (post-decomposition) selects a per-verb
        # prompt block keyed on routed_verb_iri. Same value as
        # predicate_verb_iri; surfaced under the name the engine's
        # handler reads. Engines that don't read it ignore it.
        "routed_verb_iri": predicate.get("verb_iri"),
        # THE SLOTS, accepted. Engine P splats this into the measure
        # (`func(state, **params)`); engines that do not read it ignore it, which is why
        # this is additive rather than a version bump on the dispatch contract.
        "params": accepted.params,
        # `thread_id = run id`, THE ROW'S CONTRACT, on the second dispatch site.
        #
        # `direct_dispatch` has sent this since Thursday. THIS is the supervisor's classified
        # path — the other site — and the "pre-resolved site is two sites" finding arriving at
        # the graph host. Measured 2026-09-18: the finance board walk bound `program_id`
        # exactly, routed correctly, and the host refused:
        #
        #   422 "fin_program_brief declares `checkpointer: true`, so it needs a thread_id to
        #        checkpoint under — the row's contract is `thread_id = run id`. Refused rather
        #        than defaulted: the old default was the graph's own name."
        #
        # ON EVERY DISPATCH, not only the ones known to be stateful — the same reasoning the
        # direct path records. Scoping it to endpoints matching "/graphs/" would be a URL-SHAPE
        # PROXY for "does this row checkpoint"; the ROW declares that and the host enforces it.
        # This side supplies the identity and lets the declaration decide.
        #
        # Safe for engines that do not want it: no engine request model in this repo sets
        # `extra="forbid"`, so an unrecognised key is ignored rather than answered with the 422
        # this line exists to prevent.
        "thread_id": getattr(context, "run_id", "") or "",
        # Tier-3 fix (2026-06-16): the resolved instance URN from
        # /resolve.provenance.instance_id. Threaded through so
        # execution-layer engines (specifically Engine DA's data
        # fetch) query the SAME URN that /resolve produced rather
        # than fabricating one from training data or
        # `dynamic_schema_map` context.
        #
        # Empty string when no instance matched upstream
        # (provenance.instance_resolved=false). Engines reading this
        # field must treat empty string as "no URN was resolved —
        # honestly admit not-found rather than invent one."
        #
        # **General observation (banked architectural finding, not
        # fixed in the Tier-3 scope):** the dispatch payload drops
        # the resolved instance_id GENERALLY — Engine A's /analyze
        # handler also reads `request["dataset_id"]`, which the
        # supervisor does not pass. **Engines compensate by
        # re-discovery: Engine A via `search_datahub`, Engine DA via
        # fabrication.** DA was the sharp edge because DA had no
        # search fallback so the re-discovery became invention; A is
        # in the same architectural shape, just with a less-loud
        # mitigation — A *re-resolves* something that was already
        # resolved upstream (wasted work at best; at worst a path
        # where A's search lands on a DIFFERENT asset than
        # resolution picked).
        #
        # **The general fix is to propagate the resolved identifier
        # to all instance-consuming engines and stop the re-discovery
        # pattern.** This Tier-3 fix is the FIRST INSTANCE of that
        # class-fix — the same way the first legacy-DNS source
        # default fix was the first instance of the DNS class-fix
        # closed by the writer-hunt sweep, and the way the first
        # compact-form canonicalization was the first instance of
        # the compact→full-IRI class-fix. The next-session class-fix
        # extends this `resolved_instance_id` consumption to Engine
        # A (and any future instance-consuming engine), retires the
        # search-then-paper-over pattern, and bakes a guard that
        # catches an engine handler reading an identifier-shaped
        # field from request that the supervisor doesn't pass.
        # Banked here so a future engineer reads the elevated
        # framing in the same place they read the dispatch payload
        # code. See state doc 2026-06-16 "Tier-3 four-layer fix" and
        # deploy checklist §4 Tier-3 entry for the full trace.
        "resolved_instance_id": telemetry.get("subject_instance_id", ""),
        # 2026-06-26 — the next-session class-fix the comment above
        # banked: also thread ``resolved_subject_uri`` (the idp:*
        # class URI the router resolved) so engines stop re-resolving
        # what's already known. Engine A's analyze handler historically
        # called Engine O's /resolve again with just task_description,
        # discarding the supervisor's already-resolved class — a
        # textbook [[resolution-discard-pattern]] instance. With this
        # field the engine can skip the redundant call AND surface the
        # deterministic class→entity_type mapping in the smolagent
        # prompt, eliminating the entity_type-selection variance the
        # 2026-06-26 "who owns customer 360" investigation exposed.
        # Engines that don't read this field ignore it (forward-
        # compatible introduction).
        "resolved_subject_uri": telemetry.get("subject_uri", ""),
        # 2026-07-21 — also thread the resolved instance's DISPLAY LABEL
        # alongside its id. `subject_instance_id` is the URN (e.g. a superset
        # dashboard whose URN key is a numeric id); an engine that humanizes the
        # URN for prose then titles the card with that number. The label is the
        # human display name the phone-book already matched. Forward it so
        # Engine A's traceLineage can title the answer with the real name
        # instead of the URN key. Empty when no instance resolved; engines that
        # don't read it ignore it (forward-compatible).
        "resolved_instance_label": telemetry.get("subject_instance_label", ""),
        # ADR-0038 — the DIRECT specialist leg of the E join. When a graph question
        # routes cleanly to its predicate provider, the supervisor dispatches HERE,
        # not via Engine A, so the analyst's discovery tool (which sends X-Trace-Id
        # as a header) never runs — this leg had no trace threading at all and E's
        # graph work orphaned. Carry the id in the BODY instead: Engine E's proxy
        # forwards it to the durable handler, whose observed_trace joins the caller's
        # trace and drops its join:pending-proxy tag. Additive and forward-compatible
        # in the same spirit as resolved_subject_uri above — only Engine E reads this
        # field today; every other specialist ignores it (their own direct-leg join is
        # a separate ledger item, deliberately not entangled with this one).
        "trace_id": config.trace_id or "",
    }
    if routing_domain:
        # No routing domain is no key: the legacy hint is never a literal. Set here, not
        # spread into the literal, so the payload's keys stay one-to-one with its values.
        payload["domain"] = routing_domain
    if _run_has_a_person(config):
        # A PERSON'S QUESTION, said positively (architect, 2026-12-31): only a body that says so
        # may take engine E's manual route. It is set only for a run launched for a person, the
        # same `config` whose `user_email` this body dispatches; a run with no person (a blank
        # `user_email`, or an `svc:` identity) never says it and reaches the agent loop as today
        # (rev-c, #1031 at cf9bc961). A workflow step's dispatch (`dispatch_spo_step`,
        # `execute_direct_call`) never sets it either. Engine E reads it as
        # `manual_routing.QUESTION_SOURCE == manual_routing.PERSON`.
        payload["question_source"] = "person"

    context.log.info(
        f"Routing subtask via predicate {predicate.get('verb_iri')!r} "
        f"(owner_persona={answerer_persona}, domains={predicate_domains}) → {endpoint}"
    )

    # Engine handlers run an LLM agent loop, and slow Ollama backends can
    # take many minutes per multi-step query. Bumped from 300s to 900s for
    # the initial sandbox runs; then to 1800s after ADR-0017's per-verb
    # narrowing pushed Q3 lineage_src and Q8 catalog_superset into deeper
    # recursive walks that exceeded 900s. The cortex-bff polling loop's
    # 300-iteration timeout still prevents this from being truly infinite.
    # Must move in lockstep with restate_analyst/main.py's /analyze
    # proxy timeout, or the inner 900s ceiling defeats this one.
    # ADR-0038 — the DIRECT specialist leg's join for HTTP engines. The body already
    # carried `trace_id` (above) for Engine E, which reads the BODY because a Restate
    # handler never sees HTTP headers. But W, O and F join in FastAPI middleware that
    # reads the X-Trace-Id HEADER — and this POST sent none, so the id was on the wire
    # in a form none of them reads and all three orphaned on the direct leg. One seam,
    # three consumers: the same headers the Engine A leg already sends.
    # A DEAD ENGINE MUST STILL PRODUCE A UI PAYLOAD (2026-08-15).
    #
    # Witnessed, Dagster run a62ab191 (2026-08-14 20:12): routing was perfect, then the DA pod
    # died mid-request and this POST raised `RemoteDisconnected`. The op failed, so
    # `.collect()` never produced, so `generate_ui_payload` and `synthesize_stateful` were both
    # skipped as failed dependencies — and the user got a CARD WITH THEIR QUESTION AND NOTHING
    # ELSE. The failure was loud in Dagster, fully diagnosed in a stack trace, and communicated
    # nothing to the person who asked.
    #
    # So the transport failure becomes a RESULT rather than an exception, exactly as
    # `synthesize_stateful` below already does for Engine B ("a failure here must not poison an
    # otherwise-successful pipeline"). The same argument applies with more force here: this op
    # is fanned out, so one dead engine currently takes down the payload for every OTHER
    # subtask that succeeded.
    #
    # THE TRADE, STATED RATHER THAN HIDDEN: the Dagster run now goes GREEN where it used to go
    # red. That is a real loss of signal and it is the shape this repo distrusts most. It is
    # accepted because the redness was being paid for by rendering NOTHING, and a red run
    # nobody is watching is worth less than an honest card the user is already looking at. The
    # compensating controls are deliberate and all three are load-bearing: an ERROR log, output
    # metadata on the op, and a TYPED `status` in the result that flows to the UI and can be
    # counted. If a run-level red is wanted back, it belongs in a final op that reads the
    # collected results and fails when all of them are `engine_unreachable` — after the payload
    # has been produced, never instead of it.
    # ── REDEEM THE CALLER'S IDENTITY, when a person is behind the run ──────────────
    # This runs BEFORE the POST so a redemption failure never reaches the engine as an
    # under-privileged call. The seed's five inner asks each re-check the caller's Topaz
    # cell, so dispatching without alice's token does not fail open — it fails as five
    # 403s and an empty canvas, which is a WORSE failure than not dispatching, because it
    # looks like an entitlement problem.
    _caller_token = ""
    if not _run_has_a_person(config):
        context.log.info(
            "execute_subtask: no person is behind this run (user_email is blank or a service "
            "identity), so %s is dispatched as the service.",
            predicate.get("verb_iri"),
        )
    else:
        try:
            _caller_token = _caller_token_for(context, config, "dispatch")
            context.log.info(
                "execute_subtask: redeemed the caller's identity for %s — dispatching as "
                "the ORIGINAL caller, exactly as the button path does.",
                predicate.get("verb_iri"),
            )
        except Exception as _ident_exc:  # noqa: BLE001
            # THE CARD GETS THE DISPOSITION; THE LOG GETS THE EXCEPTION. A raw traceback
            # string on an answer card is the same species as leaking a function signature
            # into a 400 — it tells the person who asked nothing they can act on, and tells
            # anyone else more than they should see.
            _icause = getattr(_ident_exc, "cause", "") or "caller_identity_unavailable"
            _idetail = getattr(_ident_exc, "detail", "") or (
                f"{type(_ident_exc).__name__}: {_ident_exc}"
            )
            context.log.error(
                "execute_subtask: could not obtain the caller's identity for %s "
                "[cause=%s] (%s). REFUSING to dispatch under the service identity — that "
                "would reproduce the original 403 cell_not_entitled with a second cause "
                "hidden behind it.",
                predicate.get("verb_iri"), _icause, _idetail,
            )
            try:
                context.add_output_metadata({
                    "caller_identity_unavailable": True,
                    "endpoint": str(endpoint),
                    "cause": _icause,
                    # Dagster metadata is an OPERATOR surface, not a user one, so the raw
                    # exception belongs here as well as in the log.
                    "error": _idetail,
                })
            except Exception:  # pragma: no cover
                pass
            return {**(_idr := _caller_identity_result(
                config, predicate, sub_query, answerer_persona, _icause)),
                "disposition": ROUTE,
                "account": _account_of(
                    sub_query, _idr.get("expert_response"), _refused_records)}

    try:
        response = requests.post(
            endpoint,
            json=payload,
            headers=_run_deadline(
                _telemetry_headers(config, caller_token=_caller_token), SPECIALIST_TIMEOUT_S),
            timeout=SPECIALIST_TIMEOUT_S,
        )
        # A REFUSAL IS AN ANSWER. An engine that says "this caller lacks the grant" has
        # answered correctly; reading its 401/403/409 as an outage tells the user the system
        # is broken when it is the grant that is missing. So a refusal-bearing body travels
        # the success path as the same `{refused: true, ...}` dict a 200-refusal does.
        data = _refusal_from_engine_4xx(context, endpoint, response)
        if data is None:
            data = _window_refusal_from_422(context, endpoint, response)
        if data is None:
            response.raise_for_status()
            data = response.json()
    except (requests.exceptions.RequestException, ValueError) as exc:
        # AN ENGINE'S 401 FOR AN EXPIRED TOKEN IS THE SESSION, NOT AN OUTAGE (ruling
        # 2026-11-24). The engine answered; the caller's token had lapsed in flight. Only when
        # the token this call carried is itself past its `exp` (within 5 s): a 401 with a live
        # token, or with no caller token, is not this and takes the path below.
        _r401 = getattr(exc, "response", None)
        if (isinstance(exc, requests.exceptions.HTTPError)
                and getattr(_r401, "status_code", None) == 401 and _caller_token):
            _exp = _unverified_expiry(_caller_token)
            if _exp is not None and _exp <= time.time() + 5:
                context.log.warning(
                    "execute_subtask: engine at %s answered 401 and the caller's token has "
                    "expired; naming it as the session, not an outage.", endpoint)
                try:
                    context.add_output_metadata({
                        "caller_identity_unavailable": True,
                        "endpoint": str(endpoint),
                        "cause": "session_expired",
                    })
                except Exception:  # pragma: no cover
                    pass
                return {**(_idr := _caller_identity_result(
                    config, predicate, sub_query, answerer_persona, "session_expired")),
                        "disposition": ROUTE,
                        "account": _account_of(
                            sub_query, _idr.get("expert_response"), _refused_records)}
        # ValueError covers a 200 with an unparseable body — the engine answered with
        # something that is not JSON, which is a failure to answer, not a successful answer.
        # THE REFUSAL'S OWN BODY, because it names the fix and this route discarded it.
        #
        # `HTTPError: 422 Client Error` is a status, not a cause. The graph host's body said
        # exactly what was wrong — *"declares `checkpointer: true`, so it needs a thread_id to
        # checkpoint under"* — and nothing on this path read it: the artifact recorded
        # `NoCauseRecorded`, the log carried the status line, and diagnosing it needed the call
        # reproduced by hand under identity. Safety's 500 body is discarded the same way.
        #
        # The cause writer moved to "the one exit every route passes through" on Thursday. This
        # is a route that exits ELSEWHERE, and the fix is the same one: record what the far side
        # said, at the place it was said, rather than a reconstruction of it later.
        _body = ""
        _resp = getattr(exc, "response", None)
        if _resp is not None:
            try:
                _body = (_resp.text or "")[:800]
            except Exception:  # noqa: BLE001 — diagnostics must not raise here
                _body = ""
        _detail = f"{type(exc).__name__}: {exc}" + (f" | body: {_body}" if _body else "")
        context.log.error(
            "execute_subtask: engine at %s did not answer (%s). Returning a TYPED failure so "
            "generate_ui_payload still runs — the user gets a card that says what broke "
            "instead of a blank one.",
            endpoint, _detail,
        )
        try:
            context.add_output_metadata({
                "engine_unreachable": True,
                "endpoint": str(endpoint),
                "error": _detail,
            })
        except Exception:  # pragma: no cover — metadata must never mask the real failure
            pass
        return {
            "persona": answerer_persona,
            "user_persona": config.user_persona,
            "answerer_persona": answerer_persona,
            "predicate_verb_iri": predicate.get("verb_iri"),
            "sub_query": sub_query,
            # ROUTING STATUS, carried so the CARD can key on the same thing the RECORD
            # does. routed to a specialist that was unreachable -- an honest failure beats a fabrication
            "route_status": "matched",
            "disposition": ROUTE,
            "expert_response": {
                # Same vocabulary discipline as Engine DA's envelope: a distinct status, never
                # `success` carrying an explanation. `ungrounded` would be WRONG here — nothing
                # was attempted, so this is not an honest non-answer, it is an outage.
                "status": "engine_unreachable",
                "reason": "transport_failure",
                "message": (
                    "The engine that answers this kind of question could not be reached, so "
                    "no answer was produced. This is a system fault, not a result."
                ),
                "data": "",
                "sources": [],
                "error": _detail,
            },
            "account": _account_of(
                sub_query, {"status": "engine_unreachable"}, _refused_records),
        }

    trace = data.get("execution_trace")
    if trace:
        context.log.info(f"🧠 Agent Reasoning Trajectory:\n{trace}")

    # Phase 3 source attribution: if the engine returned a `sources`
    # list, materialize it as a Dagster asset so the gateway can
    # project it into the typed `sources` SSE event. The asset name
    # `subtask_sources` mirrors the subtask_routing_decision /
    # subtask_graph_trace pattern. Engines that haven't been updated
    # yet (E and A, until follow-up) return responses without a
    # `sources` key — the supervisor just doesn't materialize the
    # asset, gateway doesn't emit, UI shows the empty SourcesTrail
    # state. Safe per-engine rollout.
    try:
        _log_subtask_sources_asset(
            context,
            engine_response=data,
            verb_iri=predicate.get("verb_iri"),
            sub_query=sub_query,
        )
    except Exception as src_err:  # pragma: no cover — best-effort
        context.log.warning(
            "Failed to log subtask_sources materialization "
            "(non-fatal — routing/answer continue): %s", src_err,
        )

    # Bug 2: if the engine reported a STRUCTURED access denial, materialize
    # it so the gateway projects a typed access_denied SSE event → the UI's
    # request-access flow. No-op for any other status.
    try:
        _log_subtask_access_denied_asset(
            context, engine_response=data, sub_query=sub_query,
        )
    except Exception as ad_err:  # pragma: no cover — best-effort
        context.log.warning(
            "Failed to log subtask_access_denied materialization "
            "(non-fatal): %s", ad_err,
        )

    # R-076: the engine asked for a human review — carry the request past the render, which
    # drops it. NOT FATAL TO THE ANSWER, AND LOGGED AT ERROR, because a failure here means a
    # drafted hazard whose accepting authority is never asked.
    try:
        _log_subtask_review_request_asset(
            context, engine_response=data, sub_query=sub_query,
        )
    except Exception as rr_err:  # pragma: no cover — best-effort
        context.log.error(
            "Failed to log subtask_review_request materialization — the acceptance this "
            "answer asked for will NOT be opened: %s", rr_err,
        )

    _inject_predicate_output_uri(data, predicate)

    # THE SPECIALIST WAS REACHED AND REPLIED — BUT REPLYING IS NOT ANSWERING, and the line below
    # said "matched" for both until 2026-09-26.
    #
    # docs_agent's `explain` returns `abstained: True` when no page in the corpus explains the
    # subject. Measured: that field had ZERO readers in `src/` or `agent_fleet/`, so an honest
    # refusal arrived here, was stamped `matched`, and rendered as an ordinary KNOWLEDGE_DOCUMENT
    # card with no sections. The walk census scored it `drawn` — the exact word its own sheet row
    # calls "the defect here".
    #
    # THIS IS THE ONLY SITE THAT NEEDS IT, and that is a census rather than a guess: the three
    # other subtask returns stamping `matched` (the ask card, `caller_identity_unavailable`,
    # `engine_unreachable`) each BUILD their own payload with an explicit `status`, so none can
    # carry a foreign engine's `abstained`. This is the one place a specialist's dict is passed
    # through unexamined.
    #
    # The rule is imported, never restated, so this and `walk_census.judge` cannot drift into two
    # rules that merely agree in a docstring — the failure `pick_primary` was extracted to prevent.
    # NOTE the knock-on, which is wanted: `pick_primary` selects the first MATCHED subtask, so an
    # abstaining subtask now yields primacy to a sibling that answered. A single-subtask turn is
    # unchanged, since with nothing matched the fallback returns that same item.
    #
    # Computed ABOVE the dict deliberately: `test_every_subtask_result_carries_a_routing_status`
    # finds a site by searching back 1400 characters from `"expert_response"` for its `return {`,
    # so a long comment INSIDE the literal pushes the site out of that window and the seal skips
    # it silently. Writing this paragraph in the dict did exactly that, and the seal stayed green.
    route_status = route_status_for(data)

    return {
        "persona": answerer_persona,
        "user_persona": config.user_persona,
        "answerer_persona": answerer_persona,
        "predicate_verb_iri": predicate.get("verb_iri"),
        "sub_query": sub_query,
        # ROUTING STATUS, carried so the CARD can key on the same thing the RECORD
        # does. `matched` unless the specialist said it abstained — see above the return.
        "route_status": route_status,
        "disposition": ROUTE,
        "expert_response": data,
        "account": _account_of(sub_query, data, _refused_records),
    }


@op(ins={"results": In(List[Dict[str, Any]])}, out=Out(Dict[str, Any]))
@step_spanned("supervisor.synthesize_stateful")
def synthesize_stateful(context, config: SupervisorQueryConfig, results: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Fans-in the results from all parallel sub-tasks and forwards them to
    Engine B (LangGraph Support) to maintain conversational memory.

    Engine B is optional in some deployments (e.g. sandbox runs with
    engineB.enabled=false). A failure here must not poison an otherwise-
    successful pipeline — execute_subtask + generate_ui_payload have
    already produced the user-visible payload. Log and return a stub.
    """
    _tok = _caller_token_for(context, config, "support")
    try:
        response = requests.post(
            f"{LANGGRAPH_SUPPORT_SVC_URL}/support",
            json={
                "thread_id": config.thread_id,
                "user_id": config.user_id,
                "user_query": config.user_query,
                "dagster_context": _without_account(results),
            },
            timeout=300,
            **_bearer_kwargs(_tok),
        )
        response.raise_for_status()
        return response.json()
    except requests.exceptions.ConnectionError as exc:
        context.log.warning(
            f"Engine B (LangGraph Support) unreachable at {LANGGRAPH_SUPPORT_SVC_URL}: {exc}. "
            "Skipping conversational-memory synthesis."
        )
        return {"status": "skipped", "reason": "engine_b_unreachable"}
    except requests.exceptions.HTTPError as exc:
        context.log.warning(
            f"Engine B returned {exc.response.status_code if exc.response else '?'}. "
            "Skipping conversational-memory synthesis."
        )
        return {"status": "skipped", "reason": "engine_b_error"}


@op(ins={"results": In(List[Dict[str, Any]])}, out=Out(Any))
@step_spanned("supervisor.generate_ui_payload")
def generate_ui_payload(context, results, config: SupervisorQueryConfig) -> Any:
    """
    Takes the aggregated results array from the Domain Agents and calls
    Engine F (Presentation Agent) to map the structured data to a Server-Driven UI
    Component layout. Returns the result as a raw JSON string to avoid truncation.
    """
    # THE ANSWER'S ACCOUNT, computed before `results` is re-ordered by `_primary`: task
    # indices refer to the plan order.
    try:
        _account = account_from_results(results)
        _account_text = render_account(_account)
    except Exception:  # noqa: BLE001 -- the account must never break the card
        context.log.warning("generate_ui_payload: could not build the answer's account",
                            exc_info=True)
        _account, _account_text = {"asks": [], "conditions": [], "shown": None}, ""

    # Extract referenced URIs from all experts to send back for the Data Bindings HUD
    all_uris = []
    for res in results:
        expert_res = res.get("expert_response", {})
        all_uris.extend(expert_res.get("referenced_uris", []))
    
    # Deduplicate URIs
    unique_uris = list(set(all_uris))
    
    # 1. Check if the graph experts failed to find any data
    data_str = json.dumps(results)
    if "EMPTY_RESULT_SET" in data_str or "No hazards related to" in data_str:
        context.log.warning("Empty graph results detected. Short-circuiting UI generation.")
        
        # Immediately return the grounded Null State payload to the UI
        # Wrapped in DashboardUI format: { components: [...] }
        ui_payload_dict = {
            "components": [{
                "archetype": "KNOWLEDGE_DOCUMENT",
                "subject_concept": "system://mesh/alert",
                "markdown_content": "# ⚠️ SYSTEM ALERT\nNo relevant records or hazards found in the Graph Database for this query. Do not proceed without manual verification."
            }]
        }
        attach_account(ui_payload_dict, _account, _account_text)
        yield Output(
            value=ui_payload_dict,
            metadata={
                "ui_json_payload": MetadataValue.json(ui_payload_dict),
                "referenced_uris": MetadataValue.json(unique_uris),
                "answer_account": MetadataValue.json(_account),
            }
        )
        return

    # 2. If data exists, proceed with calling Engine F (Presentation Agent).
    # Per ADR-0009: Engine F's UI archetype is driven by the *user* persona
    # (what chrome should I render?) — distinct from the *answerer* persona
    # carried inside each subtask's response (what response shape did the
    # engine produce?). We surface both so Engine F can choose.
    #
    # ADR-0017: extract the agent's declared output_uri (echoed in
    # final_answer per the per-verb prompt block) and forward it so
    # Engine F can do a deterministic predicate-graph lookup instead of
    # asking the BAML LLM to classify the data shape. For multi-engine
    # composite responses we take the first non-empty output_uri; full
    # multi-archetype composition is an ADR-0017 open item. When no
    # subtask declared an output_uri (engines pre-ADR-0017), Engine F
    # falls back to legacy BAML DesignUI automatically.
    # THE CARD SELECTS BY THE RECORD'S KEY — literally the same function.
    #
    # THIS USED TO BE "first result carrying an output_uri", on my own stated premise that
    # "only a matched route produces one". THE PREMISE IS FALSE. Engine A's generalist
    # fallback stamps `output_uri: mesh#AgentResponse` on every answer it gives
    # (restate_analyst/main.py:408, :3074), so a `no_match` result qualifies — and when it
    # lands first in `results`, the card rendered the fabrication while the routing record
    # correctly named the specialist. Measured on artifact 12:17, 2026-09-05: record right,
    # card wrong. The exact mirror of 21:55 three nights earlier, where the record was the
    # wrong one.
    #
    # TWO FUNCTIONS THAT AGREE TODAY ARE NOT ONE RULE, which is how these drifted apart while
    # each side's tests passed. `pick_primary` is the rule; the gateway's `_primary_routing_mat`
    # calls the same function with its own accessor.
    _primary = pick_primary(results, lambda r: (r or {}).get("route_status"))
    _expert = (_primary or {}).get("expert_response") or {}
    agent_output_uri = _expert.get("output_uri") if isinstance(_expert, dict) else None
    if _primary is not None and results and _primary is not results[0]:
        context.log.info(
            "card_selection primary subtask is not first in results "
            "(route_status=%s, first=%s) — rendering the MATCHED result rather than the "
            "list order. A fallback carries an output_uri too and must not outrank a match.",
            (_primary or {}).get("route_status"),
            (results[0] or {}).get("route_status"),
        )
    # The primary leads `raw_data` as well: Engine F selects an archetype from `output_uri`
    # but reads the payload from the list, and handing it a matched output_uri over a
    # fallback's body would be a second mismatch in place of the one just fixed.
    if _primary is not None:
        results = [_primary] + [r for r in results if r is not _primary]

    _tok = _caller_token_for(context, config, "render_ui")
    response = requests.post(
        f"{PRESENTATION_AGENT_SVC_URL}/render_ui",
        json={
            "raw_data": _without_account(results),
            "user_persona": config.user_persona,
            # Legacy alias: keep `persona` set to user_persona for engines
            # that haven't migrated. Engine F's current implementation reads
            # `persona` to pick a chrome archetype, which is the user-side
            # concern.
            "persona": config.user_persona,
            "output_uri": agent_output_uri,
            # Names the caller so Engine F can select from ITS registered menu rather than
            # from a global table that answers on behalf of clients which never advertised
            # those capabilities.
            "frontend_id": config.frontend_id or None,
            "frontend_version": config.frontend_version or None,
        },
        timeout=300,
        **_bearer_kwargs(_tok),
    )
    response.raise_for_status()
    ui_payload_dict = response.json()

    # ADR-0017 follow-up: Engine F emits X-Presentation-Path naming
    # which of the four paths served the request — deterministic-
    # document, archetype-hardened, fallback-designui, or
    # fallback-no-output-uri. Surface it in Dagster metadata now so
    # operators can see the path per request, and so the ADR-0015
    # routing_decisions audit table (when it lands) has a single field
    # to record. Alerting target: fallback-* exceeding a threshold
    # indicates capability-coverage drift (engines emitting output URIs
    # Engine F doesn't have a capability triple for).
    presentation_path = response.headers.get("X-Presentation-Path", "unknown")
    context.log.info(
        f"Generated UI Payload for user_persona {config.user_persona} "
        f"via presentation_path={presentation_path}"
    )
    attach_account(ui_payload_dict, _account, _account_text)
    yield Output(
        value=ui_payload_dict,
        metadata={
            "ui_json_payload": MetadataValue.json(ui_payload_dict),
            "referenced_uris": MetadataValue.json(unique_uris),
            "presentation_path": MetadataValue.text(presentation_path),
            "answer_account": MetadataValue.json(_account),
        }
    )


# Check Dagster's built-in dev flag. 
# Defaults to False in production (where dagster dev is not used).
IS_DEV = os.getenv("DAGSTER_IS_DEV_CLI") == "1"

# Use in_process locally to save RAM. Use multiprocess in Prod for parallel speed.
# We limit max_concurrent to 5 to protect cloud resources from fork-bombing.
#
# ── START METHOD: THE STEP SPAWN IS A COLD IMPORT ──────────────────────────────────────
#
# MEASURED 2026-09-08. Dagster SPAWNS step subprocesses, so every step re-imports this
# module graph from nothing before it runs a line. That import is ~3.6s on the fleet (it was
# 15.7s before the host CPU affinity was fixed), and it is paid once per step:
#
#     create_task_plan              spawn 8s
#     execute_subtask[task_0]       spawn 5s   <- then 2s of actual work
#     generate_ui_payload           spawn 7s
#     assert_every_engine_answered  spawn 7s
#
# ~22s of a 29s run, for a pre-resolved pick that does two seconds of thinking.
#
# `forkserver` starts ONE clean server process, preloads the named modules into it, and every
# step forks from that — so the import is paid once per run instead of once per step, and
# parallelism is KEPT (unlike in_process_executor, which serialises the fan-out an ordinary
# question needs).
#
# WHY forkserver AND NOT fork. A plain fork would inherit this process's threads and open
# handles — the Dagster gRPC server, engine HTTP pools — and forking a threaded process is a
# classic deadlock. The forkserver's children descend from a process that has done nothing
# but import, which is the whole reason the mechanism exists.
#
# REVERSIBLE WITHOUT A REDEPLOY. If forkserver misbehaves, set SUPERVISOR_START_METHOD=spawn
# in the chart and roll — no code change. `spawn` is the previous behaviour exactly.
_START_METHOD = os.getenv("SUPERVISOR_START_METHOD", "forkserver").strip().lower()
if _START_METHOD not in ("forkserver", "spawn"):
    logger.warning(
        "SUPERVISOR_START_METHOD=%r is not one of forkserver|spawn — falling back to spawn, "
        "which is the pre-2026-09-08 behaviour",
        _START_METHOD,
    )
    _START_METHOD = "spawn"

_EXECUTOR_CONFIG: Dict[str, Any] = {"max_concurrent": 5}
if _START_METHOD == "forkserver":
    # PRELOAD THE EXPENSIVE HALF, not everything. This module transitively pulls dagster
    # (~2.3s) and the engine routers; naming it here is what makes a fork cheap. A module that
    # fails to import in the forkserver would take every step down with it, so this list stays
    # short and holds only modules the steps already import unconditionally.
    _EXECUTOR_CONFIG["start_method"] = {
        "forkserver": {"preload_modules": ["src.iagent.defs.dynamic_supervisor"]}
    }
else:
    _EXECUTOR_CONFIG["start_method"] = {"spawn": {}}

mesh_executor = (
    in_process_executor if IS_DEV
    else multiprocess_executor.configured(_EXECUTOR_CONFIG)
)

@op(
    ins={"results": In(List[Dict[str, Any]]), "ui_payload": In(Any)},
    out=Out(Nothing),
)
def assert_every_engine_answered(context, results: List[Dict[str, Any]], ui_payload) -> None:
    """TAKE THE RED — fail the run when an engine did not answer, AFTER the card exists.

    `execute_subtask` now returns a typed `engine_unreachable` result instead of raising, so
    `generate_ui_payload` still runs and the user gets a card saying what broke rather than a
    blank one. That repair, on its own, bought the honest card by making the RUN GREEN — and a
    green run over a crashed subtask is the first-failure-direction lie (effects claimed, not
    landed) relocated to the orchestration layer. Exactly the thing the rest of this work
    exists to remove.

    So both, in the only order that yields both:

        execute_subtask returns a typed failure   -> the payload is produced
        generate_ui_payload records its output    -> the user has a card
        THIS op reads the results and fails       -> the run is RED

    THE ORDERING IS THE WHOLE DESIGN, and `ui_payload` is an input for that reason alone — it
    is never read. Taking it as an input is what makes Dagster schedule this op strictly after
    `generate_ui_payload` has emitted and recorded its output, so the gateway (which fetches
    that step's output value from run metadata) still finds the card on a failed run. Fail
    earlier, or in parallel, and you are back to red-with-a-blank-card, which is where this
    started.

    Red-with-honest-card is loud and correct. Green-with-blank-card was the defect.
    """
    acct = account_from_results(results)
    unreachable = [
        results[a["task"]] for a in acct["asks"] if a["reason"] == _ACCT_UNREACHABLE
    ]
    if not unreachable:
        return
    detail = "; ".join(
        f"{(r.get('predicate_verb_iri') or 'unknown-verb')}: "
        f"{(r.get('expert_response') or {}).get('error', 'no detail')}"
        for r in unreachable
    )
    context.log.error(
        "%d of %d subtask(s) did not reach their engine. The UI payload WAS produced and the "
        "user has an honest card; this failure exists so the run is not reported as clean.",
        len(unreachable), len(results),
    )
    raise Failure(
        description=(
            f"{len(unreachable)} of {len(results)} subtask(s) could not reach their engine. "
            f"The UI payload was still produced (see generate_ui_payload) — this op fails "
            f"AFTER it so the run is honest without costing the user their card. {detail}"
        ),
        metadata={
            "unreachable_subtasks": MetadataValue.int(len(unreachable)),
            "total_subtasks": MetadataValue.int(len(results)),
            "detail": MetadataValue.text(detail),
        },
    )


@job(executor_def=mesh_executor)
def supervisor_query_job():
    """
    Dynamic Fan-Out/Fan-In Workflow:
    1. Engine O decomposes the complex query into persona-specific tasks.
    2. Engine E executes each task in parallel.
    3. Results are collected and synthesized.
    """
    # Create the dynamic fan-out paths
    dynamic_tasks = create_task_plan()
    
    # Map each dynamic task to the execution op
    # .map() will spawn N concurrent execute_subtask ops
    executed_results = dynamic_tasks.map(execute_subtask)
    
    # Collect the results
    collected_results = executed_results.collect()
    
    # 1. Statefully save the results into the thread history using Engine B
    synthesize_stateful(results=collected_results)
    
    # 2. Map the domain results to the React UI Component using Engine F
    ui_payload = generate_ui_payload(results=collected_results)

    # 3. THEN, and only then, fail the run if an engine never answered. The dependency on
    #    `ui_payload` is the ordering guarantee, not a data flow — see the op's docstring.
    assert_every_engine_answered(results=collected_results, ui_payload=ui_payload)
