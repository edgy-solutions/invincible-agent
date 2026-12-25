"""SPO-step executor — the stage-2 eligibility verifier + dispatch, and the
direct_call capability gate (ADR-0029 Slice 1).

The load-bearing call-shape, DECIDED AGAINST LIVE ENGINE O (not guessed):

* **A step is PRE-RESOLVED.** An ``spo_operation`` declares ``(subject, verb)``. The
  verifier does NOT NL-resolve — it calls Engine O's **structural** seam
  ``POST /find_compatible_verbs {subject_uri, entitled_domains}`` (Neo4j is the (S,P)
  compatibility reasoner) and confirms the declared ``verb_iri`` is in the returned
  set. This is the same structural gate that scopes queries — reusing it is what
  makes enforcement-by-construction "for free".

* **The eligibility intersection composes across two seams, exactly like a query:**
  - ``domain ∩ arity ∩ argument-fit`` — STRUCTURAL, in the verifier here
    (``/find_compatible_verbs`` applies domain; the pure arity filter runs locally;
    argument-fit is inert until typed-arg extraction lands, mirroring the supervisor).
  - ``permission`` — enforced AT DISPATCH by the target engine's OWN gate (can_view /
    can_read / …), which fail-and-releases on 401/403. That is precisely where the
    query path enforces permission too, so a step inherits identical enforcement.
  Net: **a workflow cannot launder access.** A structurally/domain-ineligible verb is
  caught HERE (fail-and-release before dispatch); an unpermitted-but-eligible verb is
  caught at the engine gate (fail-and-release at dispatch). Both release durable state
  (Situation C — a denial is a FAILURE, never a suspend).

* **``direct_call`` is GATED on the single decider (RULING Q3).** Before the POST,
  Topaz ``can_invoke(caller, capability)``; ungranted → fail-and-release (never
  dispatch an unauthorized capability). The escape hatch escapes the verb ontology,
  NOT the gate.

This module is PURE of Restate: it raises :class:`StepFailAndRelease`; the runner maps
that to ``restate.TerminalError`` at the (reviewable) cutover seam. That keeps the
executor unit-testable without the Restate SDK.
"""
import os
from datetime import timedelta
from typing import Any, Optional

import httpx
import requests
from urllib3.exceptions import ReadTimeoutError

# Module-level, not function-local: engine-a's image flattens agent_fleet/utils -> /app/utils.
try:  # pragma: no cover - import path differs by runtime
    from utils.service_identity import (  # type: ignore[no-redef]
        ServiceTokenError,
        forget_case_runner_token,
        mint_case_runner_token,
        outbound_auth_headers,
    )
except ImportError:  # pragma: no cover
    from agent_fleet.utils.service_identity import (
        ServiceTokenError,
        forget_case_runner_token,
        mint_case_runner_token,
        outbound_auth_headers,
    )

try:  # pragma: no cover - import path differs by runtime
    from utils.pdp_answer import check_answer  # type: ignore[no-redef]
except ImportError:  # pragma: no cover
    from agent_fleet.utils.pdp_answer import check_answer
try:  # pragma: no cover - import path differs by runtime
    from utils.declared_query import QueryVerb  # type: ignore[no-redef]
except ImportError:  # pragma: no cover
    from agent_fleet.utils.declared_query import QueryVerb

__all__ = [
    "StepFailAndRelease",
    "verify_spo_step",
    "dispatch_spo_step",
    "check_can_invoke",
    "execute_direct_call",
    "execute_declared_query",
    "INTERNAL_WRITE_CAPABILITIES",
]

ENGINE_O_URL = os.getenv("ONTOLOGY_SERVICE_URL", "http://iagent-engine-o:8084")
TOPAZ_DIRECTORY_URL = os.getenv("TOPAZ_DIRECTORY_URL", "")
STEP_HTTP_TIMEOUT = float(os.getenv("STEP_HTTP_TIMEOUT", "1800"))


def workflow_options(wait_s: float = STEP_HTTP_TIMEOUT) -> dict:
    """What a workflow whose steps wait for an engine declares to Restate.

    Restate aborts an attempt that stays silent past its own default (10 minutes) and starts the step
    again, a NEW engine run, while the first still waits. So it must outlast the wait. The inactivity
    timeout is left alone: a step in flight survives it, and a workflow that waits for a person is
    still suspended at once."""
    return {"abort_timeout": timedelta(seconds=max(600.0, wait_s + 60))}


def _with_deadline(headers: dict) -> dict:
    """The step's headers plus its own timeout: an engine run ends before the step stops waiting
    (utils/restate_run_limit.py). Only for an endpoint that can be an engine run."""
    return {**headers, "X-Run-Deadline-S": str(STEP_HTTP_TIMEOUT)}


def post_engine_run(endpoint: str, *, payload: dict, headers: dict, timeout: float, what: str):
    """POST that starts an engine run. A run that timed out is never started again.

    Restate retries a step that raises, and each retry of this POST is a NEW run. So a timeout, ours
    or the engine's own 504, is terminal: the run had the whole of the time it was given, and the
    engine has already stopped it (utils/restate_run_limit.py). A read that stalls after the headers
    is the same timeout under another name: requests raises ConnectionError around it. Every other
    failure is as before."""
    try:
        resp = requests.post(endpoint, json=payload, headers=headers, timeout=timeout)
    except requests.exceptions.ReadTimeout as exc:
        raise StepFailAndRelease(
            f"{what} -> {endpoint} did not answer within {timeout:g} s; it is not started again.",
            status_code=504, reason="timed_out_not_started_again") from exc
    except requests.exceptions.ConnectionError as exc:
        if not any(isinstance(cause, ReadTimeoutError) for cause in exc.args):
            raise
        raise StepFailAndRelease(
            f"{what} -> {endpoint} began an answer and then sent nothing for {timeout:g} s; it is not "
            "started again.", status_code=504, reason="timed_out_not_started_again") from exc
    if resp.status_code == 504:
        raise StepFailAndRelease(
            f"{what} -> {endpoint} timed out: {resp.text[:300]}; it is not started again.",
            status_code=504, reason="timed_out_not_started_again")
    return resp


# A direct_call step with no human `user_jwt` attached is machine-initiated by construction
# (item B, 2026-10-03). Its credential on the wire is the case runner's OWN minted token
# (TRANSPORT only). Who the GATE asks about depends on the CAPABILITY (ruling 2026-10-16):
# a mesh verb gates on the run's acting identity (person, else the event's `dropped_by`), as a
# declared query does; the runner identity below is the gate subject ONLY for the internal
# writes named in INTERNAL_WRITE_CAPABILITIES. `on_behalf_of` is carried separately, by whoever
# constructs the Initiator at the write boundary.
CASE_RUNNER_AUTHZ_ID = "svc:case-runner"

# The item-B exception, and nothing wider: capabilities that are the case runner's own internal
# writes. Every other capability (every `mesh:*` verb, any undeclared one) is NOT in this set and
# gates on the acting identity. Decided on the capability string only, never on the endpoint.
INTERNAL_WRITE_CAPABILITIES = frozenset({"origin.write"})


class StepFailAndRelease(Exception):
    """A step must FAIL and RELEASE its durable execution state — Situation C
    (a denial is a failure, never a suspend; retrying/parking a denied step is the
    DoS surface). The runner catches this and raises ``restate.TerminalError`` so
    Restate fails the workflow and frees the journal. ``status_code`` carries the
    denial code (403 access, 400 config, 500 infra), or 503 for a malformed PDP
    answer, which is the outage class and asserts nothing about policy. ``reason`` is one of
    ``utils/terminal_text.py``'s STEP_REASONS: it is what the TerminalError says, because the message
    can hold an endpoint, a reply or a login service's words."""

    def __init__(self, message: str, *, status_code: int = 403, reason: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.reason = reason


def _filter_verbs_by_arity(verbs: list[dict], query_is_set: bool) -> list[dict]:
    """Pure arity gate (replicates the supervisor's). When the step's subject is a
    SET (a class, no resolved instance), drop verbs that POSITIVELY declare
    ``arity == "single"``; keep set/any/null. For a PRE-RESOLVED INSTANCE step
    (the common case) ``query_is_set`` is False and every verb is kept — arity does
    not restrict an instance step. No LLM, no network."""
    if not query_is_set:
        return list(verbs)
    return [v for v in verbs if (v.get("arity") or "any") != "single"]


def verify_spo_step(
    subject: str,
    verb_iri: str,
    entitled_domains: list[str],
    *,
    query_is_set: bool = False,
    engine_o_url: str = ENGINE_O_URL,
    on_behalf_of: str = "",
) -> dict:
    """STAGE-2 STRUCTURAL VERIFIER (the enforcement point). Confirms the DECLARED
    ``verb_iri`` is in the caller's eligible set for ``subject`` (domain ∩ arity),
    returning the matched CompatibleVerb dict (carrying ``endpoint_url`` for
    dispatch). Raises :class:`StepFailAndRelease` if the verb is not eligible — a
    workflow cannot execute a verb outside the caller's eligibility set.

    NOT NL: ``subject``/``verb_iri`` are resolved identifiers; this is the structural
    half only. Permission composes downstream at dispatch (the engine's gate).

    ``on_behalf_of`` is the run's authz subject, the person the read is attributed to (engine O
    refuses an unattributed read with ``COMPATIBLE_VERBS_VIA_MESH`` on); sent only when non-blank.
    A 4xx from engine O is about THIS request, so it is terminal; a 5xx is retried."""
    if not subject or subject == "UNKNOWN":
        raise StepFailAndRelease(
            f"spo_operation step has no resolved subject ({subject!r})", status_code=400, reason="no_subject"
        )
    body: dict = {"subject_uri": subject, "max_hops": 5, "entitled_domains": entitled_domains}
    if (on_behalf_of or "").strip():
        body["on_behalf_of"] = on_behalf_of.strip()
    resp = requests.post(
        f"{engine_o_url}/find_compatible_verbs",
        json=body,
        timeout=30,
        # svc:engine-a — this process's own identity, named HERE. Transport only: the
        # ELIGIBILITY subject stays `entitled_domains` in the body, and permission is enforced
        # downstream at dispatch by the target engine's own gate. Do not let this credential be
        # read as the authorization subject.
        headers=outbound_auth_headers(
            client_id="iagent-engine-a", secret_env="ENGINE_A_CLIENT_SECRET",
        ),
    )
    if 400 <= resp.status_code < 500:
        # A 4xx is about THIS REQUEST (e.g. no on_behalf_of with the flag on): retrying re-sends
        # the identical request, so it is terminal rather than retried for ever.
        raise StepFailAndRelease(
            f"engine-o refused the eligibility read for {subject!r} ({resp.status_code}): "
            f"{resp.text[:300]}. A 4xx is about the REQUEST; retrying sends the same one again.",
            status_code=resp.status_code, reason="request_refused",
        )
    resp.raise_for_status()  # a 5xx is transient infra -> retry (NOT a denial)
    verbs = list(resp.json().get("verbs") or [])
    verbs = _filter_verbs_by_arity(verbs, query_is_set)
    match = next((v for v in verbs if v.get("verb_iri") == verb_iri), None)
    if match is None:
        eligible = sorted(v.get("verb_iri") for v in verbs)
        raise StepFailAndRelease(
            f"verb {verb_iri!r} is NOT eligible for subject {subject!r} under domains "
            f"{entitled_domains} (eligible: {eligible}) — a workflow cannot execute a "
            f"verb outside the caller's eligibility set; failing and releasing.",
            status_code=403, reason="not_eligible",
        )
    return match


def dispatch_spo_step(
    verb: dict,
    subject: str,
    identity: dict,
    *,
    subject_instance: str = "",
    rendered_intent: str = "",
) -> dict:
    """Dispatch a VERIFIED spo_operation to its engine. Threads the caller identity
    so the engine's OWN gate enforces the PERMISSION dimension — a 401/403 is a
    denial → fail-and-release (Situation C); a 5xx other than a timeout is transient → raised for retry.
    The step's ``user_query`` is a templated INTENT, not a user's NL question (the
    verb is already chosen — no re-classification)."""
    endpoint = verb.get("endpoint_url")
    if not endpoint:
        raise StepFailAndRelease(
            f"eligible verb {verb.get('verb_iri')!r} has no endpoint_url", status_code=500, reason="no_endpoint"
        )
    payload: dict[str, Any] = {
        "user_query": rendered_intent or f"workflow step: {verb.get('verb_iri')} on {subject}",
        "user_email": identity.get("authz_id", ""),      # authz_id (ADR-0025)
        "entitled_domains": list(identity.get("entitled_domains") or []),
        "user_persona": identity.get("persona"),
        "answerer_persona": verb.get("owner_persona") or identity.get("persona"),
        "predicate_verb_iri": verb.get("verb_iri"),
        "routed_verb_iri": verb.get("verb_iri"),
        "resolved_subject_uri": subject,
        "resolved_instance_id": subject_instance,
    }
    headers = {}
    if identity.get("user_jwt"):
        payload["user_jwt"] = identity["user_jwt"]
        headers["Authorization"] = f"Bearer {identity['user_jwt']}"
    resp = post_engine_run(endpoint, payload=payload, headers=_with_deadline(headers),
                           timeout=STEP_HTTP_TIMEOUT, what=f"verb {verb.get('verb_iri')!r}")
    if resp.status_code in (401, 403):
        raise StepFailAndRelease(
            f"access denied ({resp.status_code}) dispatching {verb.get('verb_iri')!r} to "
            f"{endpoint} — the PERMISSION dimension (engine gate); failing and releasing.",
            status_code=403, reason="access_denied",
        )
    resp.raise_for_status()  # 5xx/network -> retryable
    return resp.json()


def check_can_invoke(
    capability: str, caller_authz_id: str, *, topaz_url: str = TOPAZ_DIRECTORY_URL
) -> bool:
    """RULING Q3: a direct_call is gated on the SINGLE DECIDER. Topaz
    ``can_invoke(caller, capability)`` on the ``capability`` object namespace.
    Deny-by-default: empty identity/capability/URL, a 404 or a defect here → False. A
    Topaz that cannot be reached, answers another non-2xx or answers malformed is the
    outage class: :class:`StepFailAndRelease` with a 503, not a False."""
    if not caller_authz_id or not capability or not topaz_url:
        return False
    payload = {
        "object_type": "capability",
        "object_id": capability,
        "relation": "can_invoke",
        "subject_type": "user",
        "subject_id": caller_authz_id,
    }
    try:
        r = httpx.post(f"{topaz_url}/api/v3/directory/check", json=payload, timeout=5.0)
        if r.status_code == 404:
            return False
        r.raise_for_status()
        return check_answer(r)
    except httpx.HTTPError as exc:  # unreachable, a non-2xx or a malformed answer: the outage class, never a "no"
        raise StepFailAndRelease(
            "the authorizer could not be asked, or its answer could not be read",
            status_code=503, reason="authorizer_unavailable") from exc
    except Exception:
        return False  # fail-closed


def audience_key(promise_name: str) -> str:
    """Workflow-state key holding the AUDIENCE that owns a given durable promise.

    Lives here — in the leaf module that also holds the decider calls — because BOTH
    approval resolvers need it (`main.approve` and `grouped_review_workflow.submit_decision`)
    and neither may import the other. One home for the key means the writer and the two
    readers cannot drift; two homes would be a silent-miss waiting to happen, since a
    reader that computes the wrong key sees `None` and (correctly) fails closed, which
    looks exactly like "no audience journalled".

    THE AUDIENCE MUST COME FROM THE WORKFLOW'S OWN JOURNAL, NEVER FROM THE REQUEST.
    The resolvers gate on ``can_act(caller, audience)``; a caller who could name the
    audience would be choosing the question the gate asks. Writing it at the site that
    derived it from the definition is what makes the later check unspoofable.

    Keyed on the PROMISE NAME rather than the task id, so the gate reuses the identity
    ``test_promise_name_seal`` already pins instead of introducing a second identity
    surface that could drift from it (grouped reviews suspend on ``decision``, not on
    ``approval_{task_id}``).
    """
    return f"audience:{promise_name}"


def check_can_act(
    audience: str, caller_authz_id: str, *, topaz_url: str = TOPAZ_DIRECTORY_URL
) -> bool:
    """Topaz ``can_act(caller, task_audience)`` — the gate for RESOLVING a human
    approval, as opposed to :func:`check_can_invoke` which gates INVOKING an effect.

    Same single decider, same fail-closed posture, different namespace: acting on a
    task is not invoking a capability. This mirrors ``src/iagent/human_tasks.check_can_act``
    deliberately rather than importing it — ``agent_fleet.restate_analyst`` does not
    depend on the ``iagent`` package (which is why ``check_can_invoke`` above is also a
    local twin). If that ever changes, both should collapse into one import.

    Deny-by-default: empty identity/audience/URL, a 404 or a defect here → False. A False
    is a REFUSAL THE CALLER REPORTS, never a reason to proceed quietly — a gate that
    swallows what it guards is broken-closed, not safe. A Topaz that cannot be reached,
    answers another non-2xx or answers malformed is the outage class:
    ``httpx.HTTPError`` propagates, and each caller's wrapper answers it as a terminal 503.
    """
    if not caller_authz_id or not audience or not topaz_url:
        return False
    payload = {
        "object_type": "task_audience",
        "object_id": audience,
        "relation": "can_act",
        "subject_type": "user",
        "subject_id": caller_authz_id,
    }
    try:
        r = httpx.post(f"{topaz_url}/api/v3/directory/check", json=payload, timeout=5.0)
        if r.status_code == 404:
            return False
        r.raise_for_status()
        return check_answer(r)
    except httpx.HTTPError:  # unreachable, a non-2xx or a malformed answer: the outage class, never a "no"
        raise
    except Exception:
        return False  # fail-closed


def execute_direct_call(
    step: dict,
    identity: dict,
    *,
    topaz_url: str = TOPAZ_DIRECTORY_URL,
    extra_payload: Optional[dict] = None,
) -> dict:
    """TRANSITIONAL direct_call. GATE FIRST: Topaz ``can_invoke(caller, capability)``
    BEFORE the POST — ungranted → fail-and-release (never dispatch an unauthorized
    capability). Then POST the declared ``endpoint`` (behavior-identical to today's
    service_task; a 401/403 there also fails-and-releases).

    GATE SUBJECT (ruling 2026-10-16), decided on the capability string alone: with a
    ``user_jwt``, or for any capability outside ``INTERNAL_WRITE_CAPABILITIES`` (every mesh
    verb), it is the run's acting identity, and a blank one is denied, never replaced by the
    runner's; only an internal write with no ``user_jwt`` runs as ``svc:case-runner``.
    The minted case-runner bearer is TRANSPORT only, never the gate subject."""
    capability = step.get("capability") or ""
    user_jwt = identity.get("user_jwt")
    if not user_jwt and capability in INTERNAL_WRITE_CAPABILITIES:
        caller = CASE_RUNNER_AUTHZ_ID  # the 10-03 B exception: internal writes only
    else:
        # A mesh VERB gates on the acting identity (person, or the event's `dropped_by`), with
        # or without a user_jwt; a blank one is denied, never replaced by the runner's.
        caller = (identity.get("authz_id", "") or "").strip()
        if not caller:
            raise StepFailAndRelease(
                f"direct_call {step.get('id')!r}: no acting identity for capability "
                f"{capability!r} — failing and releasing.",
                status_code=403, reason="no_identity",
            )
    if not check_can_invoke(capability, caller, topaz_url=topaz_url):
        raise StepFailAndRelease(
            f"caller {caller!r} is not authorized (can_invoke) for capability "
            f"{capability!r} — failing and releasing.",
            status_code=403, reason="not_authorized",
        )
    endpoint = step.get("endpoint") or ""
    if not endpoint:
        raise StepFailAndRelease(
            f"direct_call step {step.get('id')!r} has no endpoint", status_code=400, reason="no_endpoint"
        )
    payload: dict[str, Any] = {
        "task_id": step.get("id"),
        "task_type": "direct_call",
        "capability": capability,
    }
    if isinstance(extra_payload, dict):
        payload.update(extra_payload)
    headers = {}
    if user_jwt:
        payload["user_jwt"] = user_jwt
        headers["Authorization"] = f"Bearer {user_jwt}"
    else:
        # No human JWT on this step: the case runner's OWN credential, minted at the point of
        # use and cached in memory only to its own expiry — never journaled, never carried across
        # a human wait (agent_fleet/utils/service_identity.py, filed from the notice-A dispatch
        # defect). A missing/failed credential is never papered over by sending the request
        # unauthenticated — it fails and releases, named.
        try:
            case_runner_token = mint_case_runner_token()
        except ServiceTokenError as exc:
            raise StepFailAndRelease(
                f"direct_call {step.get('id')!r}: could not mint the case-runner credential "
                f"({type(exc).__name__}: {exc}) — refusing to send unauthenticated.",
                status_code=503, reason="no_credential",
            ) from exc
        headers["Authorization"] = f"Bearer {case_runner_token}"
    # PERMANENT vs TRANSIENT, second consumer of the taxonomy this module already applies to
    # `spo_operation` (401/403 terminal · 5xx/network retryable). Added 2026-08-09 after a live
    # miss: `{dispatch_endpoint}` reached this line unbound, `requests` raised MissingSchema
    # BEFORE any response, nothing caught it, and Restate retried a PERMANENT error 16 times and
    # counting. A malformed URL is not weather.
    try:
        if capability in INTERNAL_WRITE_CAPABILITIES:  # an internal write is never an engine run
            resp = requests.post(endpoint, json=payload, headers=headers,
                                 timeout=STEP_HTTP_TIMEOUT)
        else:
            resp = post_engine_run(endpoint, payload=payload, headers=_with_deadline(headers),
                                   timeout=STEP_HTTP_TIMEOUT,
                                   what=f"direct_call {step.get('id')!r}")
    except (requests.exceptions.MissingSchema,
            requests.exceptions.InvalidSchema,
            requests.exceptions.InvalidURL) as exc:
        # The REQUEST could not be constructed. No retry can fix a URL — and note what this error
        # looked like from the outside: "Invalid URL '{dispatch_endpoint}': No scheme supplied",
        # three layers from the actual cause (an unbound placeholder). Say the cause here.
        raise StepFailAndRelease(
            f"direct_call {step.get('id')!r} has an UNUSABLE endpoint {endpoint!r}: {exc}. This is "
            f"a DEPLOYMENT defect, not transport — it fails identically on every run and no retry "
            f"can change it. If the value still contains '{{...}}' it is an UNBOUND PLACEHOLDER "
            f"that should have been refused at admission (workflow_definition.bind_placeholders).",
            status_code=500, reason="unusable_endpoint",
        ) from exc
    if resp.status_code in (401, 403):
        if not user_jwt:
            # The cached token was refused before its expiry: the next step mints again.
            forget_case_runner_token()
        raise StepFailAndRelease(
            f"access denied ({resp.status_code}) on direct_call {step.get('id')!r} -> "
            f"{endpoint}; failing and releasing.",
            status_code=403, reason="access_denied",
        )
    if 400 <= resp.status_code < 500:
        # A 4xx is a statement about THIS REQUEST — malformed body, wrong path, unprocessable
        # entity. Retrying re-sends the identical request and re-earns the identical answer, so it
        # burns the journal and delays the real signal. Terminal, like the denials above.
        raise StepFailAndRelease(
            f"direct_call {step.get('id')!r} -> {endpoint} refused permanently "
            f"({resp.status_code}): {resp.text[:300]}. A 4xx is about the REQUEST; retrying sends "
            f"the same one again.",
            status_code=resp.status_code, reason="request_refused",
        )
    # Other 5xx and network errors fall through to raise_for_status / propagate — genuinely transient,
    # genuinely worth retrying. That distinction is the whole point of the branches above.
    resp.raise_for_status()
    return resp.json()


def execute_declared_query(
    decl: QueryVerb,
    params: dict,
    identity: dict,
    *,
    engine_o_url: str = ENGINE_O_URL,
    topaz_url: str = TOPAZ_DIRECTORY_URL,
) -> dict:
    """A declared-query verb (``agent_fleet/utils/declared_query.py``): a mesh READ, gated and
    dispatched exactly like :func:`execute_direct_call` — same capability gate, same identity
    rule, same auth headers, timeouts and error taxonomy — but posting to engine-o's own
    ``/declared_query`` seam rather than a caller-declared endpoint. The query text never
    reaches this module; only the verb's name and its parameter values do."""
    user_jwt = identity.get("user_jwt")
    # A declared query is a mesh VERB, and svc:case-runner is never a verb grantee (ruling
    # 2026-10-11): the CHECK asks for the run's acting identity -- the person, or the event's
    # `dropped_by` -- with or without a user_jwt, and a blank one is denied, never replaced by
    # the runner's. The case-runner credential below is TRANSPORT only, never the gate subject.
    caller = identity.get("authz_id", "")
    if not check_can_invoke(decl.capability, caller, topaz_url=topaz_url):
        raise StepFailAndRelease(
            f"caller {caller!r} is not authorized (can_invoke) for capability "
            f"{decl.capability!r} — failing and releasing.",
            status_code=403, reason="not_authorized",
        )
    endpoint = f"{engine_o_url}/declared_query"
    payload: dict[str, Any] = {"verb": decl.verb, "params": params}
    headers = {}
    if user_jwt:
        headers["Authorization"] = f"Bearer {user_jwt}"
    else:
        # Same as direct_call: the case runner's OWN credential, minted at the point of use and
        # never sent unauthenticated.
        try:
            case_runner_token = mint_case_runner_token()
        except ServiceTokenError as exc:
            raise StepFailAndRelease(
                f"declared query {decl.verb!r}: could not mint the case-runner credential "
                f"({type(exc).__name__}: {exc}) — refusing to send unauthenticated.",
                status_code=503, reason="no_credential",
            ) from exc
        headers["Authorization"] = f"Bearer {case_runner_token}"
        # Engine O checks the person, not the runner: over the runner's own credential the request
        # states whom it is for, the same subject checked above. Engine O honours the statement
        # only by the `door: engine-o` delegate row for svc:case-runner on `declared_query`.
        payload["on_behalf_of"] = caller
    try:
        resp = requests.post(endpoint, json=payload, headers=headers,
                             timeout=STEP_HTTP_TIMEOUT)
    except (requests.exceptions.MissingSchema,
            requests.exceptions.InvalidSchema,
            requests.exceptions.InvalidURL) as exc:
        # Same taxonomy as direct_call's unusable-endpoint case: a malformed ENGINE_O_URL is a
        # DEPLOYMENT defect, not transport, and no retry can fix it.
        raise StepFailAndRelease(
            f"declared query {decl.verb!r} has an UNUSABLE endpoint {endpoint!r}: {exc}. This is "
            f"a DEPLOYMENT defect, not transport — it fails identically on every run and no retry "
            f"can change it.",
            status_code=500, reason="unusable_endpoint",
        ) from exc
    if resp.status_code in (401, 403):
        if not user_jwt:
            forget_case_runner_token()
        raise StepFailAndRelease(
            f"access denied ({resp.status_code}) on declared query {decl.verb!r} -> "
            f"{endpoint}; failing and releasing.",
            status_code=403, reason="access_denied",
        )
    if 400 <= resp.status_code < 500:
        # A 4xx is about THIS REQUEST (an unknown verb, bad params) — terminal, like direct_call's.
        raise StepFailAndRelease(
            f"declared query {decl.verb!r} -> {endpoint} refused permanently "
            f"({resp.status_code}): {resp.text[:300]}. A 4xx is about the REQUEST; retrying sends "
            f"the same one again.",
            status_code=resp.status_code, reason="request_refused",
        )
    # 5xx and network errors fall through to raise_for_status / propagate — genuinely transient,
    # genuinely worth retrying, exactly as in direct_call.
    resp.raise_for_status()
    return resp.json()["selects"]
