"""Engine self-registration for the predicate-graph routing layer
(iagent ADR-0004 Step D.1).

Hardcoded fleet engines (Engine A, E, DA, W, etc.) are FastAPI apps with their
own business logic, and they are peers in the predicate graph all the same.
This helper posts their registration manifests to the mesh-registrar gateway,
which validates them, writes the predicate edges and records them in DataHub.

THE GATEWAY IS THE ONLY WRITER (the architect via Chris, 2026-12-18). This
module used to emit straight to DataHub when no registrar was configured or the
registrar did not accept a presentation. Both emits are deleted: with no
``MESH_REGISTRAR_URL`` a registration returns the named "unregistered" failure.

Per ADR-0006: runtime serving is independent of registration. A registration
failure is logged and reported; the engine keeps serving requests regardless.

Usage from an engine's FastAPI lifespan::

    from utils.mesh_registration import register_engine_to_mesh

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        register_engine_to_mesh(
            name="engine_a_restate_analyst",
            description="Durable analyst engine ...",
            verb="mesh:analyzeWithCodeAgent",
            input_uri="http://invincible-agent/mesh#AgentTask",
            output_uri="http://invincible-agent/mesh#AgentResponse",
            endpoint_url=os.getenv("ENGINE_A_PUBLIC_URL", "..."),
            owner_persona="DATA_STEWARD",
            cost_class="slow",
        )
        yield
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import random
import re
import threading
import time

# The ONE authenticated registration transport (SDK v0.3.0). Carries the retry semantics
# that used to live in this file — see the note at the call site for why the move went this
# direction and not the other.
from iagent_mesh.registration_transport import register_with_mesh
from typing import Iterable, Optional

# NOT a bare getLogger. uvicorn replaces the root handler at startup, so a logger
# that relies on propagation is silently DROPPED — and this module is the one that
# announces whether a registration reached the gateway. On 2026-08-21 engine-f registered ten presentations through the gateway and
# printed nothing at all: the three-way refusal classification, built so an
# operator could tell "ship the image" from "fix the registration" from "check the
# network", discriminated perfectly into a log nobody could read.
#
# The engines had each hand-rolled this repair on their OWN named logger and
# neither reached here, the shared module they both delegate to.
try:
    from agent_fleet.utils.uvicorn_safe_logging import ensure_stdout_logger
except ImportError:  # flattened image layout (/app/utils/...)
    from utils.uvicorn_safe_logging import ensure_stdout_logger  # type: ignore

logger = ensure_stdout_logger("mesh_registration")

#: Scope stamp for capabilities that are the SYSTEM DEFAULTS rather than any one
#: surface's menu. Shared with capability_registry.menu_for(), which refuses it
#: as a caller identity — a provider is not a frontend.
SYSTEM_DEFAULT_FRONTEND_ID = "__system_default__"

#: Same opt-in env var semantics as the SDK. Set to one of these (case
#: insensitive) to actually register; anything else and the helper logs that
#: it's skipping and returns.
_TRUTHY = {"true", "1", "yes", "on"}

def _gms_server_base(url: str) -> str:
    """Normalize DATAHUB_GMS_URL for the REST emitter.

    The env var is OVERLOADED across consumers: the GraphQL readers
    (datahub_wrapper, policy/sync/datahub_topaz_sync) use it VERBATIM as
    the GraphQL endpoint (``…/api/graphql``), while DatahubRestEmitter
    wants the bare GMS server base and appends its own paths
    (``/aspects``). Feeding the graphql-shaped value to the emitter
    404s at ``/api/graphql/aspects`` — seen live at work-deploy, where
    the shared agentFleet.env value is (correctly, for the readers) the
    graphql form, and where MESH_REGISTRAR_URL wasn't set so this
    module's direct emit ran (sandbox always took the registrar path,
    which is why the collision stayed invisible). That direct emit is
    deleted; the mesh-registrar, which does the emitting, still calls
    this. Normalizing here lets ONE env value serve both consumers."""
    return url.rstrip("/").removesuffix("/api/graphql").rstrip("/")


#: The predicate IRI for every presentation registration. Per ADR-0017,
#: presentation capabilities are SPO triples of shape
#: ``(output_shape, mesh:rendersAs, archetype)``.
_PREDICATE_RENDERS_AS = "mesh:rendersAs"



def engine_mint(*, client_id: str, secret_env: str):
    """Return a mint callable for ONE engine's registration identity.

    IDENTITY IS AN ARGUMENT. Both the client id and the env var holding its secret are named
    BY THE CALLER, at the caller's own site. A shared helper that resolved the identity itself —
    from the component name, or from a conventional env var — would be a general name over
    specific behaviour, which is exactly how `mint_service_token()` came to read
    REVIEW_STARTER_CLIENT_ID and made the supervisor dispatch as the review starter.

    Returned lazily, not minted here: the token is obtained per registration ATTEMPT, so a
    Keycloak blip at boot is retried by the transport rather than baked into a dead closure.
    """
    def _mint() -> str:
        from iagent_mesh.service_identity import mint_token
        return mint_token(client_id=client_id, client_secret=os.environ[secret_env])
    return _mint


# ── REGISTRATION STATE, AND A RETRY THAT OUTLIVES STARTUP ───────────────────────────────
#
# MEASURED 2026-09-08: seven engines served UNREGISTERED for four hours. A helm upgrade
# restarted the release; every engine came up inside an eleven-second window and Keycloak came
# up 47-58 seconds later. The SDK transport's retry is BOUNDED, so each engine exhausted its
# attempts against a Keycloak that was not yet answering and then never tried again.
#
# TWO SEPARATE FAULTS, and this addresses both:
#
#   1. registration was effectively startup-only. An engine that cannot mint a token at
#      second five is not permanently unable to; it simply asked too early. The bounded retry
#      inside one call is the right shape for a flaky registrar and the wrong shape for a
#      dependency that has not booted yet.
#
#   2. the state was invisible to Kubernetes. The pods were Ready, healthy and answering, and
#      silently unroutable for anything they would have registered. The only evidence was a
#      log line nobody greps. `registration_is_ready()` exists so a readiness probe can see
#      what the log already knew.
#
# READINESS, NOT LIVENESS. A failing readiness probe removes the pod from Service endpoints;
# it does NOT restart it. So reporting not-ready while still retrying is correct and costs
# exactly what it should — Keycloak a minute late costs a minute of Not Ready. Wiring this to
# a LIVENESS probe would turn a slow dependency into a crash-loop, which is worse than the
# outage it fixes. That distinction is the whole reason this returns a status rather than a
# bare bool.
#
# READINESS NOW HAS A DEADLINE (14 Dec 2026, the 0.4.100 roll). The login service was slow for
# minutes; engines P, cost and O registered nothing, retried quietly, and sat Ready while
# unregistered until a hook restarted them 12 minutes later. The architect approved readiness
# waiting for registration ON CONDITION that the wait has a time limit and a loud failure: a
# pod must end up clearly failed, reason in its log and events, not waiting forever with a roll
# stuck behind it. So after MESH_REGISTER_DEADLINE_S (default 900s) with anything still
# unregistered, the process logs the reason, writes it to the termination message and EXITS;
# the container restarts visibly (CrashLoopBackOff with the message) instead of hiding. This
# does not change `_retry_forever`, and the probe is still READINESS (`/readyz`), not liveness.
_REG_PENDING = "pending"
_REG_OK = "registered"
_REG_RETRYING = "retrying"
# A PERMANENTLY refused registration is not "retrying" -- nothing about waiting makes a
# Contract-D-malformed manifest acceptable -- and it must not roll up as "pending", which
# reads as "not started yet".
_REG_FAILED = "failed"

_REG_LOCK = threading.Lock()
_REG_STATE: dict = {"status": _REG_PENDING, "components": {}, "last_error": None}

#: Backoff for the supervising retry. Capped rather than unbounded: an engine that has been
#: retrying for an hour has a problem a faster loop will not fix, and the log should not fill.
_RETRY_BASE_S = float(os.getenv("MESH_REGISTER_RETRY_BASE_S", "5"))
_RETRY_MAX_S = float(os.getenv("MESH_REGISTER_RETRY_MAX_S", "300"))


def registration_status() -> dict:
    """A snapshot of what this process knows about its own registration.

    Returned as a copy: a caller mutating the live dict would silently change what every
    readiness probe reports afterwards.
    """
    with _REG_LOCK:
        return {
            "status": _REG_STATE["status"],
            "components": dict(_REG_STATE["components"]),
            "last_error": _REG_STATE["last_error"],
        }


def registration_is_ready() -> bool:
    """True only when every component this process tried to register has succeeded.

    An engine with nothing to register is ready — `components` is empty and the status stays
    at its initial value, which is the correct answer for a service that registers no verbs
    (engine-f's presentation capabilities DO record here, so an engine-f holding an
    unregistered presentation is visible in `registration_status()` rather than only in a log
    line; so does engine-o's store gate, `when_stores_answer`).
    """
    with _REG_LOCK:
        if not _REG_STATE["components"]:
            return True
        return all(v == _REG_OK for v in _REG_STATE["components"].values())


# ── WHAT `last_error` MAY SAY (saf's ruling, 2026-12-24) ────────────────────────────────────
# `/readyz` answers without a credential, and the same words go to the log and the termination
# message. So `last_error` is built here from fixed parts: the component, one reason out of this
# list, the exception's type and the sha8 of its text. The text itself (a driver, a login service
# or the registrar wrote it, and it can name a host) is never kept. The lines this module logs
# when a registration fails print that same value.
_NO_ANSWER = "no answer"
_REFUSED = "the registrar refused it"
_MALFORMED = "the registrar rejected it as malformed; the registrar may be older than this engine"
_ATTEMPT_FAILED = "an attempt failed"
_NO_TOKEN = "no token from the login service"
_NOT_REACHED = "the registrar could not be reached"
_NOT_TAKEN = "the registrar did not take it"
_UNLISTED = "failed"
_REG_REASONS = (_NO_ANSWER, _REFUSED, _MALFORMED, _ATTEMPT_FAILED, _NO_TOKEN, _NOT_REACHED, _NOT_TAKEN,
                _UNLISTED)


def failure_mark(cause: BaseException | str, kind: str = "") -> str:
    """The exception's type and the first 8 hex of the sha256 of its text, never the text.
    A cause that is already text has no type of its own; ``kind`` is what it reports instead."""
    text = str(cause)
    sha8 = hashlib.sha256(text.encode("utf-8", "backslashreplace")).hexdigest()[:8]
    if isinstance(cause, BaseException):
        kind = type(cause).__name__
    return f"{kind} sha8={sha8}".lstrip()


#: The results whose words the SDK transport opens with its own phrase and then the exception's type.
#: Nothing after the type is read.
_TRANSPORT_SAID = (
    (re.compile(r"mint failed: ([A-Za-z_]\w*)"), _NO_TOKEN),
    (re.compile(r"registrar unreachable: ([A-Za-z_]\w*)"), _NOT_REACHED),
)


#: How a 422 opens: with a list of fields when the registrar could not read the registration (its web
#: framework answers), with an object when it read it and refused it. Nothing after the bracket is read.
_REJECTED = (
    (re.compile(r'registrar rejected 422 \(Contract D\): \{"detail":\s*\['), _MALFORMED),
    (re.compile(r'registrar rejected 422 \(Contract D\): \{"detail":\s*\{'), _REFUSED),
)


def _why_unregistered(status_code: int | None, said: str) -> tuple[str, str]:
    """(a reason from the list; the exception's type, `status=<code>` or "") for a registration the
    transport reports as not done. The code is the answer's own number, never read out of `said`: it
    tells a refused credential (401, 403), of which no other line says anything, from a registrar in
    trouble. Of a 422 only its shape is read: the words in it are the registrar's."""
    if status_code == 422:
        for opening, reason in _REJECTED:
            if opening.match(said):
                return reason, ""
    if status_code is not None:
        return _NOT_TAKEN, f"status={int(status_code)}"
    for opening, reason in _TRANSPORT_SAID:
        found = opening.match(said)
        if found:
            return reason, found[1]
    return _NOT_TAKEN, ""


class _NoExceptionText(logging.Filter):
    """The SDK transport logs each failed attempt with the exception itself. The attempt keeps
    its line, with the type and the sha8 in the exception's place.

    INTERIM: it goes when the pin moves to an SDK whose `registration_transport` prints a reason,
    the type and the sha8 in its "(attempt n/m)" lines itself (lane sdk's, saf's ruling)."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                failure_mark(a) if isinstance(a, BaseException) else a for a in record.args)
        return True


logging.getLogger("iagent_mesh.registration").addFilter(_NoExceptionText())


def _record(component: str, status: str, reason: str | None = None, *,
            stores: Iterable[str] = (), cause: BaseException | str | None = None,
            kind: str = "") -> str:
    """Record one component's status and, given a ``reason`` out of ``_REG_REASONS``, why. A
    reason that is not in the list is recorded as "failed" and not repeated. ``stores`` are names
    written in our own source. Returns what was recorded as the reason, for the log line."""
    recorded = ""
    with _REG_LOCK:
        _REG_STATE["components"][component] = status
        if reason is not None:
            said = reason if reason in _REG_REASONS else _UNLISTED
            named = ", ".join(stores)
            recorded = (
                f"{component}: {said}" + (f" from {named}" if named else "")
                + (f" ({failure_mark(cause, kind)})" if cause is not None else ""))
            _REG_STATE["last_error"] = recorded
        vals = list(_REG_STATE["components"].values())
        _REG_STATE["status"] = _REG_OK if all(v == _REG_OK for v in vals) else (
            _REG_FAILED if _REG_FAILED in vals else
            _REG_RETRYING if _REG_RETRYING in vals else _REG_PENDING
        )
    return recorded


# ── THE DEADLINE ─────────────────────────────────────────────────────────────────────────────
# Incident: see the comment above. The deadline must be SHORTER than the helm upgrade timeout
# (scripts/upgrade-sandbox.sh, HELM_TIMEOUT default 100m) so a dead login service fails pods
# before helm gives up. A deadline plus exit, rather than waiting forever, because a pod that
# waits forever is indistinguishable from a healthy one that is merely slow, and holds a roll
# stuck behind it. A permanently refused (`failed`) component is not allowed to wait either.
_DEADLINE_S = float(os.getenv("MESH_REGISTER_DEADLINE_S", "900"))
#: Captured ONCE at import (process start, as far as this module is concerned), so the clock
#: covers the whole boot including a slow lifespan, and a late first call cannot restart it.
_STARTED_AT = time.monotonic()
_DEADLINE_LOCK = threading.Lock()
_DEADLINE_EXITED = False
_WATCHDOG_STARTED = False


def _deadline_passed(now: float | None) -> tuple[bool, float]:
    t = time.monotonic() if now is None else now
    elapsed = t - _STARTED_AT
    return elapsed >= _DEADLINE_S, elapsed  # AT the deadline counts as passed


def _deadline_reason() -> str:
    st = registration_status()
    bad = ", ".join(
        f"{c}={v}" for c, v in sorted(st["components"].items()) if v != _REG_OK
    ) or "unknown"
    return (
        f"mesh registration deadline of {_DEADLINE_S:g}s passed; not registered: {bad}; "
        f"last error: {st['last_error']}"
    )


def registration_readiness(now: float | None = None) -> tuple[bool, dict]:
    """(ready, detail). Not ready past the deadline is reported as status "failed" + reason."""
    st = registration_status()
    if registration_is_ready():
        return True, st
    passed, elapsed = _deadline_passed(now)
    if passed:
        return False, {**st, "status": "failed", "reason": _deadline_reason()}
    return False, {**st, "deadline_s": _DEADLINE_S, "elapsed_s": round(elapsed, 3)}


def check_registration_deadline(
    now: float | None = None, *, exit_fn=os._exit, termination_log: str | None = None,
) -> bool:
    """One watchdog step. True when the deadline has passed with registration incomplete (the
    process is told to exit, once); False otherwise."""
    global _DEADLINE_EXITED
    if registration_is_ready():
        return False
    if not _deadline_passed(now)[0]:
        return False
    reason = _deadline_reason()
    with _DEADLINE_LOCK:
        if _DEADLINE_EXITED:
            return True
        _DEADLINE_EXITED = True
    with _REG_LOCK:
        _REG_STATE["status"] = _REG_FAILED  # components keep their own detail
    logger.error("mesh registration FAILED, exiting so the pod fails visibly: %s", reason)
    path = termination_log or os.getenv("MESH_REGISTER_TERMINATION_LOG", "/dev/termination-log")
    try:
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(reason)
    except Exception as exc:  # noqa: BLE001 -- the message is a courtesy, the exit is the point
        logger.error("could not write the termination message to %s (%s)", path,
                     failure_mark(exc))
    exit_fn(1)
    return True


def start_registration_watchdog(*, poll_s: float = 5.0, exit_fn=os._exit, clock=time.monotonic) -> None:
    """Start ONE daemon thread that enforces the deadline. Idempotent. Stops once ready."""
    global _WATCHDOG_STARTED
    with _DEADLINE_LOCK:
        if _WATCHDOG_STARTED:
            return
        _WATCHDOG_STARTED = True

    def _run() -> None:
        while True:
            if check_registration_deadline(clock(), exit_fn=exit_fn):
                return
            if registration_is_ready() and _REG_STATE["components"]:
                return  # registered: a registered engine never exits
            time.sleep(poll_s)

    threading.Thread(target=_run, name="mesh-register-deadline", daemon=True).start()


def start_registration_watchdog_if_configured() -> bool:
    """Start the watchdog only where the deployment SET `MESH_REGISTER_DEADLINE_S`.

    The chart sets it on every engine (templates/engines.yaml). An import anywhere else (a test
    process, a local `uvicorn`) starts no thread, because the watchdog's exit is `os._exit`: a
    test that leaves a failed registration recorded would otherwise kill the whole pytest run
    once it had lasted longer than the deadline. Readiness still reports the deadline without it.
    """
    if not os.getenv("MESH_REGISTER_DEADLINE_S"):
        return False
    start_registration_watchdog()
    return True


def mount_readiness(app) -> None:
    """Add `GET /readyz` (a kubelet path the transport auth exempts by default) and start the
    deadline watchdog. Idempotent per app."""
    from fastapi import HTTPException

    if getattr(app.state, "_mesh_readiness_mounted", False):
        return
    app.state._mesh_readiness_mounted = True

    @app.get("/readyz")
    async def _readyz() -> dict:
        ok, detail = registration_readiness()
        if not ok:
            raise HTTPException(status_code=503, detail=detail)
        return {"status": "ready", **detail}

    start_registration_watchdog_if_configured()


def _retry_forever(component: str, attempt_once) -> None:
    """Re-attempt one component's registration until it succeeds.

    DAEMON THREAD, deliberately: an engine must not be held open by a retry that may never
    succeed, and this has no work to finish on shutdown. Jittered so a fleet restarted
    together does not re-converge into the same eleven-second window that caused the incident
    this exists to prevent.
    """
    delay = _RETRY_BASE_S
    while True:
        time.sleep(delay + random.uniform(0, delay * 0.25))
        try:
            if attempt_once():
                _record(component, _REG_OK)
                logger.info(
                    "✅ mesh registration RECOVERED for %s after retrying — the engine's "
                    "verbs are routable again without a restart", component,
                )
                return
        except Exception as exc:  # noqa: BLE001 -- a retry loop must not die on one attempt
            _record(component, _REG_RETRYING, _ATTEMPT_FAILED, cause=exc)
        delay = min(delay * 2, _RETRY_MAX_S)


def _start_retry(component: str, attempt_once) -> None:
    _record(component, _REG_RETRYING)
    threading.Thread(
        target=_retry_forever, args=(component, attempt_once),
        name=f"mesh-register-retry:{component}", daemon=True,
    ).start()


# ── ACT ONLY ONCE THE STORES ANSWER (2026-10-03, for roll #17) ──────────────────────────────
# An engine that registers while a store its verb reads is down advertises a provider that
# cannot answer -- or, worse, answers from a fallback as if it had. Engine-o's lifespan logged a
# failed store connection and registered anyway, so the pod's first boot decided its routing for
# its whole life. This is the same supervised retry a refused registration takes (`_start_retry`
# above, from 2c7b85cf), keyed on whether the STORES answer rather than the registrar.
def when_stores_answer(gate: str, stores: dict, then) -> bool:
    """Run ``then()`` once every probe in ``stores`` answers; until then, retry on the
    registration backoff and say so in ``registration_status()``.

    ``stores`` maps a store's name to a zero-argument probe. A probe answers by returning truthy;
    a falsy return or any exception is "no answer", and the names of the stores that gave none
    are the recorded error. An empty ``stores`` acts at once.

    ``gate`` is a component of its own in the readiness state, deliberately not the name the
    registration records under: one says whether the STORES answered, the other whether the
    REGISTRAR accepted, and one key would let the second overwrite the first.

    Returns True when ``then`` ran now, False when it was handed to the retry thread. ``then``
    runs once the stores answer and is not run again after it returns; a ``then`` that raises on
    the retry thread is retried like a silent store, and one that raises at boot raises here.
    """
    silent: list = []

    def attempt_once() -> bool:
        silent[:] = _no_answer(stores)
        if silent:
            _record(gate, _REG_RETRYING, _NO_ANSWER, stores=silent)
            return False
        then()
        return True

    if attempt_once():
        _record(gate, _REG_OK)
        return True
    logger.warning("%s: no answer from %s; retrying on the registration backoff",
                   gate, ", ".join(silent))
    _start_retry(gate, attempt_once)
    return False


def _no_answer(stores: dict) -> list:
    silent = []
    for name, probe in stores.items():
        try:
            answered = bool(probe())
        except Exception:  # noqa: BLE001 -- an unreachable store raises; that IS no answer
            answered = False
        if not answered:
            silent.append(name)
    return silent


def _offered_flag(offered: object) -> bool:
    """``offered`` as a bool. Anything else is a caller error, refused loudly: the string
    "false" is truthy, so it would silently leave the action on the model's list."""
    if not isinstance(offered, bool):
        raise TypeError(f"offered must be a bool, not {offered!r}")
    return offered


def _namespace_list(id_namespaces: Optional[Iterable[str]]) -> list[str]:
    """``id_namespaces`` as a list of prefixes. A bare string is a caller error, refused loudly:
    iterating ``"HAZ-"`` registers ``H``, ``A``, ``Z`` and ``-``, which would claim every
    identifier starting with any of them."""
    if isinstance(id_namespaces, str):
        raise TypeError(
            f"id_namespaces must be a list of prefixes, not the string {id_namespaces!r}")
    return [str(p) for p in (id_namespaces or [])]


def _emit_to_registrar(
    *,
    mint=None,
    registrar_url: str,
    name: str,
    description: str,
    verb: str,
    input_uri: str,
    output_uri: str,
    endpoint_url: str,
    verb_synonyms: Optional[Iterable[str]],
    verb_anti_synonyms: Optional[Iterable[str]],
    owner_persona: Optional[str],
    domains: Optional[Iterable[str]],
    cost_class: str,
    requires_human_approval: bool,
    version: str,
    openapi_schema: Optional[dict],
    provider: Optional[str] = None,
    timeout_s: Optional[float] = None,
    slots: Optional[list] = None,
    arity: Optional[str] = None,
    required_args: Optional[Iterable[str]] = None,
    id_namespaces: Optional[Iterable[str]] = None,
    offered: bool = True,
) -> "RegistrationResult":
    """POST a structured manifest to the mesh-registrar gateway.

    The gateway validates Contract D (input_uri/output_uri must resolve
    to real :OntologyClass nodes in Neo4j), emits the DataHub MCP, and
    handles idempotency by tool_urn. Engines that go through this path
    don't need ``acryl-datahub`` or DataHub protocol knowledge — that
    cost lives once in the gateway image instead of in every engine.

    Manifest shape mirrors mesh-registrar's ``RegistrationManifest``
    pydantic model (``agent_fleet/mesh_registrar/main.py``).

    On Contract D rejection (HTTP 422) or DataHub failure (HTTP 502),
    logs the gateway's reason and returns. Per ADR-0006, registration
    failure must not crash the engine — serving keeps working;
    routing for this engine resumes after the next successful
    registration cycle.
    """
    try:
        import httpx
    except ImportError:
        logger.warning(
            "httpx is not installed; engine %s cannot reach the mesh-registrar "
            "and is unregistered. Install httpx to use the gateway path.",
            name,
        )
        return RegistrationResult(verb, False, "unregistered (httpx is not installed)")

    urn = f"urn:li:mlModel:(urn:li:dataPlatform:mesh,{name},PROD)"
    manifest = {
        "name": name,
        "verb_iri": verb,
        "input_uri": input_uri,
        "output_uri": output_uri,
        "endpoint_url": endpoint_url,
        "owner_persona": owner_persona or "",
        "domains": list(domains or []),
        "description": description,
        "verb_synonyms": list(verb_synonyms or []),
        "verb_anti_synonyms": list(verb_anti_synonyms or []),
        "cost_class": cost_class,
        "requires_human_approval": requires_human_approval,
        "version": version,
        "openapi_schema": json.dumps(openapi_schema) if openapi_schema else None,
        "provider": provider,
        "timeout_s": timeout_s,
        # WHAT THE VERB TAKES. Sent as a typed LIST, not a JSON string: this is an API
        # boundary and the gateway should be able to validate what it is handed. The
        # string form is a NEO4J storage constraint (a property may hold primitives or
        # arrays of primitives, never maps) and belongs at the Neo4j write, not smeared
        # up into every engine that registers. `openapi_schema` above stringifies at the
        # client, which is the older habit and the reason nothing can validate it.
        "slots": list(slots or []),
        # QUERY-SHAPE AND ARGUMENT-FIT ELIGIBILITY — both DECLARED facts, never
        # inferred, and until 2026-08-31 neither could be declared at all.
        #
        # The READ half of this carry was complete and had been for months: the compat
        # walk's Cypher RETURNs `r.arity` and `r.required_args`, `CompatibleVerb`
        # declares both, its constructor passes both, and `_filter_verbs_by_arity`
        # gates on the result. The WRITE half existed nowhere — not in this helper, not
        # in the manifest, not in the property bag that reaches Neo4j. So every verb
        # read back null, every null was treated as "never exclude", and the arity gate
        # was INERT on a live cluster while its unit tests stayed green, because those
        # tests build their verb dicts by hand.
        #
        # Measured on sandbox before the fix: 0 of 10 verbs on idp#Portfolio carried
        # either property, and Neo4j said so out loud — the compat walk logs
        # `the missing property name is: arity` on every call.
        "arity": arity,
        "required_args": [str(a) for a in (required_args or [])],
        # THE IDENTIFIER NAMESPACES THIS PROVIDER CLAIMS (ruled 2026-10-12): prefix patterns
        # such as "HAZ-". Engine-o's resolveInstance fan-out refuses another provider's FUZZY
        # match on an identifier in a declared namespace. Empty = claims none, today's behaviour.
        "id_namespaces": _namespace_list(id_namespaces),
        # False leaves the action out of the model's list of actions; it stays registered,
        # callable and authorized. Only a real bool is accepted.
        "offered": _offered_flag(offered),
    }

    # v0.2 SDK retry semantics per ADR-0006 §Addendum §SDK side:
    #   - 200 → success, return immediately.
    #   - 422 (Contract D) → permanent rejection, return without retry
    #     (the ontology has to be fixed first; retrying won't help).
    #   - 5xx (saga compensated) → retry-safe; the substrate is clean,
    #     a fresh attempt will run cleanly. Bounded retry within
    #     lifespan startup budget.
    #   - exhausted retries / unreachable → log loudly and return
    #     without re-raising. The engine keeps serving; the existing
    #     probe discipline (tests/routing/test_resolve_instance_probes.py)
    #     catches "engine up but unregistered" as a named alarm so the
    #     failure mode has a name and a runbook, not a mystery.
    # ONE AUTHENTICATED TRANSPORT (2026-08-10, SDK v0.3.0).
    #
    # The retry machinery that stood here — 422 permanent (Contract D), 5xx bounded
    # exponential backoff, env-tunable — was NOT deleted. It MOVED to
    # `iagent_mesh.registration_transport` and this call consumes it.
    #
    # THE DIRECTION WAS NEARLY REVERSED, and the enumeration is what caught it: the SDK's own
    # registration had NO retry at all (one POST, raise on any non-200), so the natural-sounding
    # "platform binds the SDK" would have DELETED ADR-0006's ruled semantics in the name of
    # having one implementation. The richer implementation moved; the poorer one retired.
    #
    # ONE SEAM FOR AUTH, N BODIES FOR CONTENT. The manifest above is this module's own; the
    # SDK lifespan builds a different one. Only the POST — where the credential attaches and a
    # divergence would be invisible — is shared.
    #
    # IDENTITY IS AN ARGUMENT: `mint` comes from the caller and is never read from ambient env
    # here. A helper with a general name reading one service's credentials is exactly how the
    # supervisor came to dispatch as the review starter.
    result = register_with_mesh(
        registrar_url, manifest, component=(urn or name), mint=mint, timeout=30.0,
    )
    if result.registered:
        logger.info("✅ %s", result.announcement(urn or name))
        _record(urn or name, _REG_OK)
        return RegistrationResult(verb, True)

    # LOUD UNREGISTERED, WITH THE CAUSE NAMED. "mint failed" and "registrar refused" produce
    # ONE symptom — the engine's verbs absent from routing — so the message is the only thing
    # that can separate them, and an operator who cannot spends an incident's first hour
    # learning which side of the call broke.
    #
    # Running unregistered is safe by a ROUTING-LAYER FACT, not optimism: routing is
    # conjunctive, so a verb that never registered simply never routes. The engine is degraded
    # and VISIBLE, never corrupt.
    why, kind = _why_unregistered(result.status_code, result.reason)
    recorded = _record(urn or name, _REG_RETRYING, why, cause=result.reason, kind=kind)
    logger.error(
        "❌ mesh registration: UNREGISTERED (%s) — engine keeps serving but its verbs will NOT "
        "route until a successful re-registration. This is a named alarm; see "
        "tests/routing/test_resolve_instance_probes.py for the postcondition test.",
        recorded,
    )
    # AND KEEP TRYING. The bounded retry inside `register_with_mesh` has already given up;
    # this one outlives startup, so a dependency that boots late costs minutes of Not Ready
    # instead of hours of silent unroutability. `registration_is_ready()` reports False
    # throughout, which is what makes the state visible to Kubernetes rather than only to
    # this log line.
    _start_retry(
        urn or name,
        lambda: register_with_mesh(
            registrar_url, manifest, component=(urn or name), mint=mint, timeout=30.0,
        ).registered,
    )
    # REPORTED, NOT RAISED, AND NOT `None`. This was a bare return on BOTH outcomes of the live
    # path, so every caller that counted its calls counted this one as a registration. Measured
    # 2026-10-01: after the 03:33Z roll every engine logged UNREGISTERED here, and engine-docs
    # still printed `registered 1/1 verbs`. The retry above may land it later; the caller learns
    # that from `registration_status()`, which the retry updates.
    return RegistrationResult(verb, False, recorded)


class RegistrationResult:
    """What a registration attempt actually achieved — ATTEMPTED, SUCCEEDED, or FAILED with why.

    ⛔ THIS HELPER RETURNED `None` AND CAUGHT ITS OWN EMIT FAILURE, so eleven engines counted
    every call that did not RAISE as a registration that LANDED. Measured 2026-09-14 on
    engine-safety against a dead mint: five failed attempts, `registered 3/3` in the log,
    `registration_incomplete: None` on `/health`, pod **1/1 Ready**, and ZERO verbs in the mesh.

    **The try/except is correct about the code and false about the outcome** — which is exactly
    how it survived review. ADR-0006 is right that a registration failure must not crash the
    engine; it does not follow that the engine may then claim it registered.

    So the failure is REPORTED rather than raised: callers count `succeeded`, and readiness fails
    on a `failed` registration (R-011) — **a pod that could not register is not participating**,
    and saying so is the difference between a fleet that degrades and one that lies.
    """

    __slots__ = ("verb", "succeeded", "reason")

    def __init__(self, verb: str, succeeded: bool, reason: "str | None" = None):
        self.verb = verb
        self.succeeded = succeeded
        self.reason = reason

    def __bool__(self) -> bool:
        return self.succeeded

    def __repr__(self) -> str:
        return (f"RegistrationResult({self.verb!r}, succeeded={self.succeeded!r}, "
                f"reason={self.reason!r})")


#: Why a registration is unregistered when registration is on and no registrar is
#: configured. The gateway is the only writer, so there is nowhere else to send it.
NO_REGISTRAR_REASON = "MESH_REGISTRAR_URL is not set"


def _no_registrar(verb: str, component: str) -> RegistrationResult:
    """The named "unregistered" failure for a registration with no registrar to take it.

    Announced in the SDK transport's own words (`mesh registration: UNREGISTERED (...)`), so
    this reads in a log exactly like a registrar that could not be reached. Reported, not
    raised, and not recorded as a component: a deployment with no registrar had no readiness
    entry for these before the direct emit was deleted, and it has none now.
    """
    # Imported here, not at the top: this module's import needs only `register_with_mesh`,
    # as it did before, and callers that stub the transport stub that one name.
    from iagent_mesh.registration_transport import (
        RegistrationResult as _TransportResult,
    )

    announced = _TransportResult(registered=False, reason=NO_REGISTRAR_REASON)
    logger.error(
        "❌ %s — registration is on (MESH_REGISTER_ON_STARTUP) and nothing was written "
        "anywhere. Set MESH_REGISTRAR_URL; until then /search_predicates cannot find this.",
        announced.announcement(component),
    )
    return RegistrationResult(verb, False, f"unregistered ({NO_REGISTRAR_REASON})")


def _capability_refusal(capability, reason) -> "Optional[str]":
    """Why this capability declaration is refused, or None when it is well formed."""
    if not isinstance(capability, str) or not capability.strip():
        return "capability is required: a non-empty string naming the capability this verb serves"
    if capability == "none":
        if not isinstance(reason, str) or not reason.strip():
            return 'capability "none" needs a non-empty capability_reason'
    elif reason is not None:
        return 'capability_reason is only for capability "none"'
    return None


def register_engine_to_mesh(
    *,
    mint=None,
    name: str,
    description: str,
    verb: str,
    input_uri: str,
    output_uri: str,
    endpoint_url: str,
    verb_synonyms: Optional[Iterable[str]] = None,
    verb_anti_synonyms: Optional[Iterable[str]] = None,
    owner_persona: Optional[str] = None,
    domains: Optional[Iterable[str]] = None,
    cost_class: str = "medium",
    requires_human_approval: bool = False,
    version: str = "0.1.0",
    openapi_schema: Optional[dict] = None,
    provider: Optional[str] = None,
    timeout_s: Optional[float] = None,
    slots: Optional[list] = None,
    arity: Optional[str] = None,
    required_args: Optional[Iterable[str]] = None,
    id_namespaces: Optional[Iterable[str]] = None,
    offered: bool = True,
    capability: str,
    capability_reason: Optional[str] = None,
) -> "RegistrationResult":
    """Register this engine as a predicate edge, through the mesh-registrar.

    Registration is opt-in via ``MESH_REGISTER_ON_STARTUP``.
    ``capability`` (and, for ``"none"``, ``capability_reason``) is the capability this action
    serves, declared where the action is declared. It is validated FIRST, before the enabled
    check, so a declaration without one is refused whether or not registration is on. Neither
    value goes on the wire: they are declared for the generated capability file
    (`scripts/generate_capability_file.py`) and nothing in the runtime reads them.

    The helper performs two checks in order; a failure leaves a clear log line and
    returns a failed ``RegistrationResult`` without raising:

    1. Is registration enabled?
    2. Is ``MESH_REGISTRAR_URL`` configured? If not, the result is the named
       "unregistered" failure (`NO_REGISTRAR_REASON`). Nothing is emitted anywhere.

    An engine that fails a check keeps serving requests; its verbs are not
    discoverable by ``/search_predicates`` until a registration lands.
    """
    refusal = _capability_refusal(capability, capability_reason)
    if refusal:
        logger.error("Refusing to register verb %s: %s", verb, refusal)
        return RegistrationResult(verb, False, refusal)

    if os.getenv("MESH_REGISTER_ON_STARTUP", "false").lower() not in _TRUTHY:
        logger.info(
            "Skipping mesh registration for engine %s "
            "(set MESH_REGISTER_ON_STARTUP=true to enable)",
            name,
        )
        # NOT a failure: registration was DISABLED, which is a deployment choice rather than a
        # defect. Still a RegistrationResult so every exit returns the type -- a bare `None` here
        # would crash any caller that read `.reason`, and "every path returns the shape" is the
        # half that makes the result safe to count on.
        return RegistrationResult(verb, False, "MESH_REGISTER_ON_STARTUP is not true")

    # mesh-registrar gateway dispatch. The engine POSTs a small manifest to the
    # gateway and the gateway handles Contract D validation + DataHub emit +
    # idempotency centrally. Engine doesn't need acryl-datahub or DataHub protocol
    # knowledge. With no MESH_REGISTRAR_URL there is no other writer: the result
    # below is the named "unregistered" failure.
    registrar_url = os.getenv("MESH_REGISTRAR_URL", "").rstrip("/")
    if registrar_url:
        return _emit_to_registrar(
            mint=mint,
            registrar_url=registrar_url,
            name=name, description=description,
            verb=verb, input_uri=input_uri, output_uri=output_uri,
            endpoint_url=endpoint_url,
            verb_synonyms=verb_synonyms, verb_anti_synonyms=verb_anti_synonyms,
            owner_persona=owner_persona, domains=domains,
            cost_class=cost_class,
            requires_human_approval=requires_human_approval,
            version=version, openapi_schema=openapi_schema,
            provider=provider, timeout_s=timeout_s,
            # THE GATEWAY IS THE ONLY PATH. A property left out here reaches no edge
            # and no reader. The defect was measured once, when a direct-to-DataHub emit
            # still existed: presentations went there while the DataHub->substrate
            # materialiser was RETIRED, so 11 URNs reached 0 rows.
            slots=slots,
            # Same reasoning as `slots` above, and the same failure if omitted.
            arity=arity,
            required_args=required_args,
            id_namespaces=id_namespaces,
            offered=offered,
        )

    return _no_registrar(verb, name)


#: Namespaces the compact `prefix:Local` forms expand against. Kept beside the registration
#: helpers because THIS is where the wire form is decided; the read side folds both forms via
#: `capabilities.canonical_iri_for_lookup`, but a producer must pick one and it must be the
#: one the graph stores.
_IRI_PREFIXES = {
    "mesh:": "http://invincible-agent/mesh#",
    "idp:": "http://invincible-agent/idp#",
    # fin: (Engine F finance, ADR-0045) -- the FIRST non-platform namespace to register a
    # presentation, and the entry without which its six rendersAs rows are never created.
    # This is the 2026-08-21 compact-vs-full bug recurring for a new namespace rather than
    # a new one: the linker MATCHes both triple ends against :OntologyClass nodes holding
    # FULL IRIs, an unknown prefix is deliberately passed through VERBATIM (see below), so
    # `fin:BurnRateSeries` misses on both ends and the row is silently absent. Same symptom
    # as having no binding at all -- a finance card drawn as KNOWLEDGE_DOCUMENT,
    # "No content available", on an answer that routed perfectly.
    "fin:": "http://invincible-agent/fin#",
    # cost: (engine-cost) -- THE THIRD SHIPPING OF THIS DEFECT, and the first where the two
    # tables had already diverged before anyone looked. `cost:` was added to the READ side
    # (capabilities.canonical_iri_for_lookup) when the seven cost bindings landed, and not
    # here. The read side folds both forms, so every local check passed; the WRITE side is
    # what decides the stored form, so the seven rows would have gone onto the wire compact,
    # missed the linker's MATCH against full-IRI :OntologyClass nodes, and registered as
    # accepted-and-unreachable.
    #
    # The measured cost of that miss is not only a blank card: the hardened path is ~0.12s
    # and the BAML-designed fallback it drops to is ~16.4s, and the fallback looks plausible.
    "cost:": "http://invincible-agent/cost#",
    # docs: (ADR-0037 doc pages) -- ENTERED BEFORE THE FIRST PAGE IS INGESTED, WHICH IS THE
    # WHOLE POINT. The three entries above were each added AFTER a namespace had already
    # registered and silently missed; this one is added while the population is still zero,
    # so there is no window in which `docs:runbook-adding-an-engine` goes onto the wire
    # compact, misses the linker's MATCH against full-IRI :OntologyClass nodes, and reports
    # accepted-and-unreachable. Five pages in `docs/runbooks/` already declare `docs:` IRIs
    # in frontmatter, so the population becomes five the moment ingest exists -- the cost of
    # being late here would have been five invisible rows rather than one.
    "docs:": "http://invincible-agent/docs#",
    # safety: (Engine S, ADR-0051). The WRITE side, and it must agree with the read table in
    # `presentation_agent/capabilities.py` — the read side folds both forms, so a compact IRI
    # that never expands here still passes every local check while going onto the wire compact,
    # missing the linker's MATCH against full-IRI :OntologyClass nodes, and registering as
    # accepted-and-unreachable.
    #
    # NOT `invincible-agent/...` LIKE ITS THREE NEIGHBOURS. Safety extends the SUSTAINMENT plane,
    # so the authority and path differ: `internal/sustainment/safety#`. Every other entry in this
    # table shares a shape, which is precisely what makes copying one of them the likely error.
    #
    # ENTERED WHILE ENGINE S'S VERBS ALREADY REGISTER WITH FULL IRIs, so nothing is retroactively
    # broken — this covers the compact forms the BINDING ROWS use.
    "safety:": "http://internal/sustainment/safety#",
    # pcn: (SUSTAINMENT parts/change). Same authority and shape as `safety:` above, and missing
    # from every table in the repo until 2026-09-17 while `pcn:Component` was already being
    # named on a live dashboard path. The classes load through n10s as FULL IRIs, so the compact
    # form has never matched anything; expanding it here is what puts the row on the wire in the
    # form the graph stores.
    "pcn:": "http://internal/sustainment/pcn#",
    # training_extension.ttl (2026-10-24): doc-tools' own namespace, NOT `internal/...`.
    "training:": "http://edgy-solutions.com/ontology/training#",
}


def _expand_mesh_iri(iri: str) -> str:
    """`mesh:ChartWidget` -> `http://invincible-agent/mesh#ChartWidget`.

    Idempotent: an already-full IRI is returned unchanged, so a caller that already passes
    full form (every engine registration does) is unaffected. An unknown prefix is left
    alone rather than guessed at — inventing a namespace would fabricate the same phantom
    class Contract D exists to refuse.
    """
    s = (iri or "").strip()
    for pfx, ns in _IRI_PREFIXES.items():
        if s.startswith(pfx):
            return ns + s[len(pfx):]
    return s



# Field names an OLD registrar (one that predates the Presentation species) will
# report as missing: it ignores the unknown presentation fields, then refuses
# because the verb-shaped fields it still requires are absent. This is the
# SIGNATURE that separates "ship the image" from "fix the registration" — the
# two 422 futures whose repairs are opposite.
_STALE_REGISTRAR_FIELDS = ("verb_iri", "input_uri", "output_uri", "endpoint_url")


#: What to do about each class, for the line that reports it.
_REPAIRS = {
    "gateway-rejected-STALE-IMAGE": "ship the registrar image",
    "gateway-rejected-REFUSED": "fix the registration",
    "gateway-unreachable": "network or mint",
}


class _NotRegistered(tuple):
    """``(reason_class, detail)``, with what the transport answered beside it: the status code as a
    number and its words. A caller that unpacks the pair sees no difference."""
    status_code: int | None = None
    said: str = ""


def _classify_gateway_refusal(status_code, reason: str):
    """`_reason_class`'s pair, carrying the status code and the words it was made from."""
    outcome = _NotRegistered(_reason_class(status_code, reason))
    outcome.status_code, outcome.said = status_code, reason or ""
    return outcome


def _reason_class(status_code, reason: str) -> tuple[str, str]:
    """Name the reason CLASS for a failed gateway registration.

    Returns ``(reason_class, detail)``. One symptom — rendersAs stays 0 — with
    three different repairs, so the class is the only thing that tells an
    operator which one they are in.
    """
    text = (reason or "").lower()
    if status_code == 422:
        # THE SIGNATURE IS "REQUIRED", NOT "MENTIONED". A Contract D refusal
        # naming output_uri ("output_uri not found as :OntologyClass") contains a
        # stale-image field name while being the OPPOSITE diagnosis -- matching on
        # the name alone sends an operator to ship an image when the registration
        # is malformed. Caught by this classifier's own test before it shipped.
        _missing_marker = ("required" in text or "missing" in text)
        if _missing_marker and any(f in text for f in _STALE_REGISTRAR_FIELDS):
            return ("gateway-rejected-STALE-IMAGE",
                    f"the deployed registrar asked for verb-shaped fields "
                    f"({', '.join(_STALE_REGISTRAR_FIELDS)}), so it predates the "
                    f"Presentation species. REPAIR: ship the registrar image. "
                    f"Gateway said: {reason}")
        return ("gateway-rejected-REFUSED",
                f"a current gateway REFUSED this manifest (Contract D, or a malformed "
                f"presentation). REPAIR: fix the registration. Gateway said: {reason}")
    return ("gateway-unreachable",
            f"transport or credential failure (status={status_code}). REPAIR: network or "
            f"mint. Detail: {reason}")


def _emit_presentation_to_registrar(
    *,
    registrar_url: str,
    name: str,
    description: str,
    subject_uri: str,
    object_uri: str,
    archetype: str,
    expected_fields: list,
    persona_fit: list,
    domain_fit: list,
    version: str,
    mint=None,
    frontend_id: Optional[str] = None,
    recomputes: Optional[bool] = None,
):
    """POST a Presentation manifest to the mesh-registrar gateway.

    Returns ``True`` on success, else ``(reason_class, detail)``.

    Mirrors ``_emit_to_registrar`` and shares the SAME transport seam
    (``register_with_mesh``) so the credential attaches in exactly one place.
    The manifest carries the SPO triple; the gateway normalises it onto the
    verb-edge shape and Contract-D-checks both ends.

    NOTE the IRI positions, which are inherited and not invented: the predicate
    stays COMPACT and subject/object stay FULL, matching every existing row.
    """
    try:
        from iagent_mesh.registration_transport import register_with_mesh  # noqa: PLC0415
    except ImportError as exc:
        return ("gateway-unreachable",
                f"iagent_mesh transport not importable: {exc}")

    manifest = {
        "name": name,
        "tool_kind": "Presentation",
        "subject_uri": _expand_mesh_iri(subject_uri),
        "predicate_iri": _PREDICATE_RENDERS_AS,
        "object_uri": _expand_mesh_iri(object_uri),
        "archetype": archetype,
        "expected_fields": list(expected_fields),
        # THE SYSTEM DEFAULTS ARE NOT A FRONTEND'S MENU. Engine F advertises the
        # UNIVERSAL FALLBACK -- the population `default-menu` provenance refers to
        # -- not one surface's private capabilities. Stamping these "engine-f"
        # made a PROVIDER look like a registered SURFACE, and left a small
        # honesty hole: a caller sending frontend_id="engine-f" would get
        # `presentation_source: "registered"` against defaults it never
        # registered, upgrading its own provenance by naming a provider.
        #
        # The sentinel is deliberately un-typeable as a real frontend id and is
        # REFUSED by menu_for(), so these rows reach callers only through the
        # union, labelled `default-menu`, which is what they are.
        # IDENTITY IS AN ARGUMENT. A caller that HAS a declared identity passes it;
        # only the system-default provider falls through to the sentinel. Reading
        # this from ambient env for every caller is how a provider's name ended up
        # in a frontend's field, and how cortex-bff would have stamped its own
        # process identity onto every UI behind it.
        "frontend_id": (frontend_id or "").strip()
                       or os.getenv("MESH_FRONTEND_ID", SYSTEM_DEFAULT_FRONTEND_ID),
        "owner_persona": (persona_fit[0] if persona_fit else "ANY"),
        "domains": list(domain_fit),
        "description": description,
        "version": version,
    }
    # TRI-STATE, END TO END. Only a DECLARED value travels; None never becomes
    # False on the wire, or the manifest would assert "not a live view" about a
    # component that never said (ADR-0042 Ruling 9's honest default).
    if recomputes is not None:
        manifest["recomputes"] = bool(recomputes)
    try:
        result = register_with_mesh(
            registrar_url, manifest, component=name, mint=mint, timeout=30.0,
        )
    except Exception as exc:  # noqa: BLE001
        return _classify_gateway_refusal(None, f"registrar unreachable: {type(exc).__name__}: {exc}")

    if getattr(result, "registered", False):
        return True
    return _classify_gateway_refusal(
        getattr(result, "status_code", None), getattr(result, "reason", "")
    )


def register_presentation_to_mesh(
    *,
    name: str,
    description: str,
    subject_uri: str,
    object_uri: str,
    archetype: str,
    expected_fields: Optional[Iterable[str]] = None,
    persona_fit: Optional[Iterable[str]] = None,
    domain_fit: Optional[Iterable[str]] = None,
    version: str = "0.1.0",
    mint=None,
) -> RegistrationResult | None:
    """Register a presentation capability, through the mesh-registrar, as a
    ``(subject_uri, mesh:rendersAs, object_uri)`` triple.

    Per ADR-0017, Engine F (and any other component that knows how to
    render a shape) advertises its capabilities through this helper.
    The triple flows into the same Weaviate Predicate collection as
    engine verbs (ADR-0004) and is found by ``/search_predicates``
    when ``cortex-bff`` calls ``/render_ui`` with an ``output_uri``.

    The wire shape matches ``register_engine_to_mesh`` byte-for-byte
    except:

    - ``mesh_tool_kind`` is ``"Presentation"`` instead of ``"Engine"``.
    - The semantic fields name an SPO triple, not a verb edge:
      ``mesh_subject_uri``, ``mesh_predicate_iri`` (always
      ``mesh:rendersAs``), ``mesh_object_uri``.
    - ``mesh_archetype`` carries the BAML archetype enum string the
      renderer expects (e.g. ``"KNOWLEDGE_DOCUMENT"``).
    - ``mesh_expected_fields`` is a JSON-encoded list of fields the
      archetype expects to find in ``structured_data``.
    - There is no ``endpoint_url`` — the presentation isn't a callable
      peer, it's a capability advertised by Engine F.

    Same opt-in env var (``MESH_REGISTER_ON_STARTUP``) and same
    no-crash failure mode as the engine helper. If registration is
    skipped, Engine F's ``/render_ui`` falls back to the legacy
    BAML ``DesignUI`` path automatically (per ADR-0017 §6) and the
    presentation is simply not discoverable via the predicate graph
    until the next successful emit.

    Parameters
    ----------
    name : str
        Unique slug for the URN. Convention:
        ``presentation_<archetype_lower>_for_<subject_slug>``.
    description : str
        Free-form, written to the DataHub aspect ``description`` field.
    subject_uri : str
        The output-shape IRI this presentation can render
        (e.g. ``mesh:OwnershipFact``). Must be one of the IRIs declared
        by an engine's ``output_uri`` for the lookup to fire.
    object_uri : str
        The archetype IRI (e.g. ``mesh:KnowledgeDocument``). See
        :class:`iagent_mesh.shapes.Archetypes`.
    archetype : str
        The BAML archetype enum string Engine F's renderer uses
        (e.g. ``"KNOWLEDGE_DOCUMENT"``). Resolves ``object_uri`` back
        to the BAML-side identifier.
    expected_fields : Iterable[str], optional
        Field names the archetype expects to find in
        ``structured_data``. Used by Engine F's strict-validation mode
        (ADR-0017 open item) and by future schema validators.
    persona_fit : Iterable[str], optional
        User personas this presentation is well-suited for. Ranks higher
        when ``/search_predicates`` is called with a matching
        ``persona_hint``.
    domain_fit : Iterable[str], optional
        Domains this presentation is well-suited for. Ranks higher when
        ``/search_predicates`` is called with a matching ``domain_hint``.
    version : str
        Tool-version stamp; same field as engine registrations.
    """
    if os.getenv("MESH_REGISTER_ON_STARTUP", "false").lower() not in _TRUTHY:
        logger.info(
            "Skipping mesh registration for presentation %s "
            "(set MESH_REGISTER_ON_STARTUP=true to enable)",
            name,
        )
        return

    # ── THE GATEWAY IS THE ONLY WRITER ───────────────────────────────────────
    #
    # RegistrationManifest learned the Presentation species (tool_kind
    # discriminant, SPO triple normalised onto the verb-edge shape), so this
    # mirrors the engine dispatch above. Per ADR-0006 §Addendum the gateway is
    # SOLE WRITER of predicate edges into Neo4j + Weaviate: a presentation that
    # goes through it lands a rendersAs row.
    #
    # THERE WAS A FALLBACK HERE, AND IT IS DELETED (the architect via Chris,
    # 2026-12-18). A presentation the gateway did not accept, or one registered
    # with no gateway configured, was emitted straight to DataHub as an audit
    # record that no reader could route by. Now a refusal is recorded and, where
    # time can cure it, retried; and no MESH_REGISTRAR_URL is the named
    # "unregistered" failure.
    registrar_url = os.getenv("MESH_REGISTRAR_URL")
    if registrar_url:
        outcome = _emit_presentation_to_registrar(
            registrar_url=registrar_url,
            name=name,
            description=description,
            subject_uri=subject_uri,
            object_uri=object_uri,
            archetype=archetype,
            expected_fields=list(expected_fields or []),
            persona_fit=list(persona_fit or []),
            domain_fit=list(domain_fit or []),
            version=version,
            mint=mint,
        )
        if outcome is True:
            logger.info(
                "✅ presentation %s registered VIA GATEWAY — rendersAs row is the "
                "gateway's to write.", name,
            )
            _record(name, _REG_OK)
            return
        # NOT REGISTERED. Loud, and with the REASON CLASS named, because the
        # classes have OPPOSITE repairs and one symptom (rendersAs stays 0):
        #
        #   gateway-rejected-STALE-IMAGE : the deployed registrar predates the
        #       Presentation species and is asking for verb-shaped fields.
        #       REPAIR: ship the registrar image.
        #   gateway-rejected-REFUSED     : a current gateway refused this
        #       manifest — Contract D, or a genuinely malformed presentation.
        #       REPAIR: fix the registration.
        #   gateway-unreachable          : transport/mint failure. REPAIR: the
        #       network or the credential.
        reason_class, detail = outcome
        refused = reason_class == "gateway-rejected-REFUSED"
        why, kind = _why_unregistered(getattr(outcome, "status_code", None), getattr(outcome, "said", ""))
        recorded = _record(name, _REG_FAILED if refused else _REG_RETRYING, why, cause=detail, kind=kind)
        logger.warning(
            "⚠️  presentation %s was NOT registered — reason class: %s. REPAIR: %s. "
            "No rendersAs row reaches Weaviate, so this presentation stays "
            "undiscoverable via /search_predicates until the gateway accepts it. "
            "Recorded: %s",
            name, reason_class, _REPAIRS[reason_class], recorded,
        )
        # THE RETRY WAITS ON THE GRAPH WRITE, NOT ON A LOG LINE. Per ADR-0006 §Addendum the
        # gateway is SOLE WRITER of the rendersAs row, so only a gateway acceptance is the
        # thing being waited for, and nothing else satisfies the retry or marks the
        # component registered.
        #
        # WHY REFUSED IS NOT RETRIED: the three reason classes have opposite repairs.
        # gateway-unreachable is a network or credential fault and
        # gateway-rejected-STALE-IMAGE is a deploy ordering fault — both are cured by time,
        # and retrying is exactly the remedy. gateway-rejected-REFUSED means a CURRENT
        # gateway rejected THIS manifest; no amount of waiting makes it acceptable, so a
        # retry loop there is a busy loop that hides a real defect behind a permanent
        # "retrying".
        if not refused:
            def attempt_once():
                return _emit_presentation_to_registrar(
                    registrar_url=registrar_url,
                    name=name,
                    description=description,
                    subject_uri=subject_uri,
                    object_uri=object_uri,
                    archetype=archetype,
                    expected_fields=list(expected_fields or []),
                    persona_fit=list(persona_fit or []),
                    domain_fit=list(domain_fit or []),
                    version=version,
                    mint=mint,
                ) is True

            _start_retry(name, attempt_once)
        # The registrar did not accept it, and nothing else writes a registration: the
        # outcome is the status recorded above, which the retry updates if it lands.
        return None

    return _no_registrar(_PREDICATE_RENDERS_AS, name)

