"""SPO interview — the PURE core (ADR-0029 Slice 2, design: docs/reference/slice-2-spo-interview.md).

Re-aims the interrogator PATTERN (mesh-informed select-from-authorized-set) at the
SPO ``WorkflowDefinition`` model, superseding the BPMN-fused machinery. This module is
the enforceable, testable core — the analogue of ``spo_step_executor.py``: no Restate,
no live LLM. A thin BAML/VirtualObject driver (built next) wires the conversation.

What makes this stronger than the old BPMN interview (all three, per the design doc):

* **The verb question** — the old interview asked subject (ontology class) + object
  (data source) but NEVER a verb. Here ``authorized_verbs`` sources the predicate from
  Engine O ``/find_compatible_verbs``, so the offered verbs are structurally eligible
  for the chosen subject BY CONSTRUCTION (Decision A: un-doomable for structural modes).
* **Server-side pick validation** — the old exact-match constraint was prompt-only.
  ``validate_pick`` REFUSES a pick not in the computed authorized set (select-from-
  authorized-set *enforced*, not merely prompted).
* **Termination = the definition VALIDATES** — the old interview ended on an LLM
  ``is_ready_to_compile`` flag. ``try_finalize`` ends when ``WorkflowDefinition``
  validates against its schema (server-side, deterministic — Decision B).

Permission is ADVISORY at authoring (Decision A): each offered verb is annotated with
what the *initiator* will need; the actual check is pre-flight (per-run) + dispatch
(per-step), against the initiator, never the author. A definition is authored ONCE and
run by MANY, so it is never bound to the author's grants.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

import httpx
import yaml

try:  # same lazy-import dance as spo_step_executor / _run_definition
    from workflow_definition import WorkflowDefinition  # type: ignore[no-redef]
except ImportError:  # pragma: no cover - import path differs by runtime
    from agent_fleet.restate_analyst.workflow_definition import WorkflowDefinition

try:  # pragma: no cover - import path differs by runtime
    from workflow_placeholders import SEGMENT_RE  # type: ignore[no-redef]
except ImportError:  # pragma: no cover
    from agent_fleet.restate_analyst.workflow_placeholders import SEGMENT_RE

# Module-level, not function-local: engine-a's image flattens agent_fleet/utils -> /app/utils.
try:  # pragma: no cover - import path differs by runtime
    from utils.service_identity import outbound_auth_headers  # type: ignore[no-redef]
except ImportError:  # pragma: no cover
    from agent_fleet.utils.service_identity import outbound_auth_headers

ENGINE_O_URL_DEFAULT = "http://iagent-engine-o:8084"
_HTTP_TIMEOUT = 15.0


class PickRefused(ValueError):
    """A pick was not in the computed authorized set — select-from-authorized-set is
    ENFORCED server-side, not left to the model's good behavior."""


# ---------------------------------------------------------------------------
# Authorized-set computation (the "keeper" pattern, now with the verb question)
# ---------------------------------------------------------------------------

def _parse_classes(payload: dict) -> list[dict]:
    """PURE: Engine O ``/classes`` response -> the authorized SUBJECT set. Each entry
    keeps ``uri`` (the pick key) + ``label`` (for presentation)."""
    out = []
    for c in (payload or {}).get("classes") or []:
        uri = str(c.get("uri") or "").strip()
        if uri:
            out.append({"uri": uri, "label": str(c.get("label") or "")})
    return out


def _parse_verbs(payload: dict) -> list[dict]:
    """PURE: Engine O ``/find_compatible_verbs`` response -> the authorized VERB set for
    a subject, each annotated with an ADVISORY permission requirement (Decision A). The
    verb set is already structural (domain ∩ arity ∩ argument-fit) — the server filtered
    it; here we surface, per verb, what the eventual INITIATOR will need."""
    out = []
    for v in (payload or {}).get("verbs") or []:
        iri = str(v.get("verb_iri") or "").strip()
        if not iri:
            continue
        out.append({
            "verb_iri": iri,
            "verb_local": str(v.get("verb_local") or ""),
            "output_uri": str(v.get("output_uri") or ""),  # -> expected_output, auto-derived
            "endpoint_url": str(v.get("endpoint_url") or ""),
            # ADVISORY ONLY — never a gate here; the initiator is checked at pre-flight
            # (per-run) and dispatch (per-step). Authoring does not bind the author's grants.
            "requires_advisory": {
                "domains": list(v.get("domains") or []),
                "owner_persona": v.get("owner_persona"),
            },
        })
    return out


def authorized_subjects(
    caller_email: str,
    *,
    engine_o_url: str = ENGINE_O_URL_DEFAULT,
    domain: str = "MAINTENANCE",
) -> list[dict]:
    """Fetch the authorized SUBJECT set (ontology classes) from Engine O, SCOPED TO WHAT
    THE AUTHOR MAY SEE. ``caller_email`` is threaded so Engine O's per-IRI ``can_view``
    compartment filter (the sealed ontology-visibility gate) bounds the menu: an author
    without a compartment grant gets a menu WITHOUT that compartment's classes.

    This threading is LOAD-BEARING for the self-gating property (design §2 Decision A):
    secrecy (compartments) gates the interview's menu automatically via the caller's
    identity — the interview can only author over what the author can SEE — so no separate
    ``can_author`` gate is needed for the compartmented case. Drop the identity and the
    interview would leak compartmented vocabulary into the menu.

    REQUIREMENT ON THE SUBJECT-SOURCE ENDPOINT (design §7): it MUST apply ``can_view`` for
    ``caller_email``. The current ``/classes`` endpoint does NOT — it returns raw SPARQL
    rows ignoring identity, AND returns empty against the un-ingested Fuseki store. So the
    next increment must route the subject menu through a ``can_view``-applying,
    live-ontology-derived source; identity is threaded HERE now so the property holds the
    moment the source is correct. The composed-path seal proves it (author without a
    compartment grant → menu without that compartment's classes — the interview's own
    discriminating seal, same shape as Engine O's)."""
    r = httpx.post(
        f"{engine_o_url}/classes",
        json={"query": "", "domain": domain, "user_email": caller_email},
        timeout=_HTTP_TIMEOUT,
        # svc:engine-a — TRANSPORT identity, named HERE. It is NOT the authorization subject:
        # the can_view gate keys on `user_email` in the BODY, which is the author whose menu
        # this is. Two identities on one request, deliberately, and conflating them is what
        # `[[transport-not-entitlement]]` exists to prevent.
        headers=outbound_auth_headers(
            client_id="iagent-engine-a", secret_env="ENGINE_A_CLIENT_SECRET",
        ),
    )
    r.raise_for_status()
    return _parse_classes(r.json())


def _parse_operation_subjects(payload: dict) -> list[dict]:
    """PURE: Engine O ``/operable_subjects`` response -> the authorized OPERATION-subject
    set. Same ``{uri, label}`` shape the funnel expects, so ``validate_pick`` is unchanged."""
    out = []
    for s in (payload or {}).get("subjects") or []:
        uri = str(s.get("uri") or "").strip()
        if uri:
            out.append({"uri": uri, "label": str(s.get("label") or "")})
    return out


def authorized_operation_subjects(
    caller_email: str,
    *,
    engine_o_url: str = ENGINE_O_URL_DEFAULT,
    domain: str = "MAINTENANCE",
) -> list[dict]:
    """The OPERATION-subject menu (ADR-0029 Slice 2, Decision D — design §8): the subjects
    the mesh can ACT on (the capability graph — OntologyClass nodes carrying >=1 verb edge),
    domain-scoped + can_view-filtered. This is the authorized set for the ``spo_operation``
    subject question — EVERY subject here leads to >=1 compatible verb, so the menu never
    dead-ends.

    Distinct from ``authorized_subjects`` (the full ontology VOCABULARY via ``/classes``,
    which is ~94% verbless and is for NAMEABLE roles — human_await ``subject_ref`` /
    participants / classification). Decision D role rule: *actionable* subjects source HERE;
    *nameable* subjects source from ``authorized_subjects``.

    Sourced from Engine O ``/operable_subjects`` (the inverse of ``/find_compatible_verbs``),
    NOT filtered from ``/classes`` — so the menu GROWS automatically as verbs are registered
    on new classes (consumer-derives-from-producer). ``caller_email`` threads identity for the
    same can_view compartment gate (Ruling A)."""
    r = httpx.post(
        f"{engine_o_url}/operable_subjects",
        json={"domain": domain, "user_email": caller_email},
        timeout=_HTTP_TIMEOUT,
        # svc:engine-a — TRANSPORT identity, named HERE. The can_view subject remains
        # `user_email` in the body (Ruling A); see the note on /classes above.
        headers=outbound_auth_headers(
            client_id="iagent-engine-a", secret_env="ENGINE_A_CLIENT_SECRET",
        ),
    )
    r.raise_for_status()
    return _parse_operation_subjects(r.json())


def authorized_verbs(
    subject_uri: str,
    *,
    workflow_domain: Optional[str] = None,
    engine_o_url: str = ENGINE_O_URL_DEFAULT,
    on_behalf_of: str = "",
) -> list[dict]:
    """Fetch the authorized VERB set for ``subject_uri`` — the predicate question the old
    interview never asked. Domain scope is the WORKFLOW's declared domain (Decision A):
    NOT the author's entitlements. ``workflow_domain=None`` -> structural-only (all domains).

    ``on_behalf_of`` is the person the read is FOR: it ATTRIBUTES the read (with
    ``COMPATIBLE_VERBS_VIA_MESH`` on, engine O refuses an unattributed one). It does not change
    the scope: rows are still the WORKFLOW's domain, because ``verbs_for`` does not scope rows by
    person. Sent only when non-blank, so a caller with no person sends the body it always did."""
    if not subject_uri or subject_uri == "UNKNOWN":
        raise ValueError(f"cannot elicit verbs for an unresolved subject ({subject_uri!r})")
    body: dict[str, Any] = {"subject_uri": subject_uri, "max_hops": 5}
    body["entitled_domains"] = [workflow_domain] if workflow_domain else []
    if (on_behalf_of or "").strip():
        body["on_behalf_of"] = on_behalf_of.strip()
    # svc:engine-a — this process's own identity, named HERE. Structural query; domain scope
    # rides `entitled_domains` in the body and is the WORKFLOW's, not the author's.
    r = httpx.post(
        f"{engine_o_url}/find_compatible_verbs", json=body, timeout=_HTTP_TIMEOUT,
        headers=outbound_auth_headers(
            client_id="iagent-engine-a", secret_env="ENGINE_A_CLIENT_SECRET",
        ),
    )
    r.raise_for_status()
    return _parse_verbs(r.json())


def validate_pick(pick: str, authorized_set: list[dict], *, key: str = "uri") -> str:
    """SERVER-SIDE select-from-authorized-set enforcement (the old constraint was
    prompt-only). Returns the pick if it EXACTLY matches an entry's ``key``; else raises
    ``PickRefused`` naming the closest options (suggest-closest, but the refusal is hard —
    the model cannot smuggle a hallucinated pick past this)."""
    allowed = [str(e.get(key) or "") for e in authorized_set]
    if pick in allowed:
        return pick
    closest = [a for a in allowed if pick and (pick.lower() in a.lower() or a.lower() in pick.lower())]
    raise PickRefused(
        f"{pick!r} is not in the authorized set — pick an exact match. "
        f"{'Closest: ' + ', '.join(closest[:3]) if closest else 'No close match.'}"
    )


# ---------------------------------------------------------------------------
# Interview state + termination-on-validity (Decision B)
# ---------------------------------------------------------------------------

@dataclass
class InterviewState:
    """The accumulating definition. Steps are appended once complete-for-their-kind; the
    WHOLE thing is authoritative only when ``try_finalize`` model_validates it."""
    id: Optional[str] = None
    name: Optional[str] = None
    classification: Optional[str] = None   # the workflow's declared domain -> verb scope
    participants: list[dict] = field(default_factory=list)
    domain_stages: list[str] = field(default_factory=list)
    steps: list[dict] = field(default_factory=list)
    observable_state: Optional[dict] = None
    #: Ids the author gave to a second step, which got another id instead. Not part of the
    #: definition: an exclusion that names one of them could mean either step.
    repeated_step_ids: list[str] = field(default_factory=list)

    def stored(self) -> dict:
        """What the driver keeps between turns: the definition so far, and what the author said
        that the definition cannot hold."""
        d = self._assemble()
        if self.repeated_step_ids:
            d["repeated_step_ids"] = list(self.repeated_step_ids)
        return d

    def _assemble(self) -> dict:
        d: dict[str, Any] = {"id": self.id, "name": self.name, "steps": list(self.steps)}
        if self.classification is not None:
            d["classification"] = self.classification
        if self.participants:
            d["participants"] = self.participants
        if self.domain_stages:
            d["domain_stages"] = self.domain_stages
        if self.observable_state is not None:
            d["observable_state"] = self.observable_state
        return d


def try_finalize(state: InterviewState) -> tuple[Optional[WorkflowDefinition], list[str]]:
    """TERMINATION = the definition VALIDATES (Decision B), server-side. Returns
    ``(definition, [])`` when the accumulated state is a valid ``WorkflowDefinition``;
    otherwise ``(None, gaps)`` where ``gaps`` are human-readable missing/invalid fields
    that drive the next question. The schema's required fields ARE the completeness
    predicate — an LLM cannot declare 'done' past a definition that doesn't validate."""
    from pydantic import ValidationError
    try:
        wf = WorkflowDefinition.model_validate(state._assemble())
        return wf, []
    except ValidationError as exc:
        gaps: list[str] = []
        for e in exc.errors():
            loc = ".".join(str(p) for p in e.get("loc", ()))
            gaps.append(f"{loc or '<root>'}: {e.get('msg', 'invalid')}")
        return None, gaps


# ---------------------------------------------------------------------------
# Pick application — the SERVER-SIDE enforcement funnel (design §2 Decision A)
# ---------------------------------------------------------------------------
# The BAML shell PROPOSES a pick; every pick lands here, where it is validated
# against the computed authorized set BEFORE it touches the definition. The
# LLM's proposal is never trusted — ``validate_pick`` hard-refuses an out-of-set
# subject/verb/audience. These are pure (no Restate, no LLM) so the whole
# enforcement path is unit-testable; the VirtualObject is a thin durable wrapper.


def _fresh_step_id(state: InterviewState, prefix: str, explicit: Optional[str]) -> str:
    """A stable, unique step id. Honors an explicit id if free; else ``<prefix>_<n>``, and an
    explicit id that was taken is remembered as repeated."""
    existing = {str(s.get("id")) for s in state.steps}
    if explicit and explicit not in existing:
        return explicit
    if explicit and explicit not in state.repeated_step_ids:
        state.repeated_step_ids.append(explicit)
    n = 1
    while f"{prefix}_{n}" in existing:
        n += 1
    return f"{prefix}_{n}"


def set_metadata(
    state: InterviewState,
    *,
    id: Optional[str] = None,
    name: Optional[str] = None,
    classification: Optional[str] = None,
    participants: Optional[list[str]] = None,
    domain_stages: Optional[list[str]] = None,
    visible: Optional[list[str]] = None,
) -> None:
    """Record workflow-level fields. ``classification`` is the workflow's declared
    domain — it scopes the verb question (``authorized_verbs``), it is NOT the author's
    entitlement (Decision A: a definition is authored once, run by many).

    ``participants`` are role names. ``visible`` is what an observer may see of a run. Nothing
    checks it against ``domain_stages``: stages it does not list are valid and shown to nobody."""
    if id is not None and id != state.id:
        # An `excludes` names the workflow by id. Renaming under it would leave a bar that binds
        # to nothing, so the rename is refused rather than rewritten behind the author's back.
        if any(s.get("excludes") for s in state.steps):
            raise ValueError("the workflow id cannot change once a step excludes an earlier actor")
        state.id = id
    if participants is not None:
        state.participants = [{"role": role} for role in participants]
    if domain_stages is not None:
        state.domain_stages = list(domain_stages)
    if visible is not None:
        state.observable_state = {"visible": list(visible), "internal": []}
    if name is not None:
        state.name = name
    if classification is not None:
        state.classification = classification


def add_spo_step(
    state: InterviewState,
    *,
    subject_uri: str,
    verb_iri: str,
    authorized_subjects: list[dict],
    authorized_verbs: list[dict],
    step_id: Optional[str] = None,
) -> dict:
    """Append a pre-resolved ``spo_operation`` step, ENFORCING both picks. The subject
    must be in the author's visible menu and the verb must be in the set computed FOR
    THAT SUBJECT (``authorized_verbs`` = ``authorized_verbs(subject_uri)`` — the caller
    recomputes it for the exact proposed subject, so the verb is checked against the
    right subject's eligibility, never a stale set). ``expected_output`` is derived from
    the verb's fixed output type (ADR-0030 — a verb's output is a fixed type, not
    result-dependent), never invented by the model."""
    validate_pick(subject_uri, authorized_subjects, key="uri")
    validate_pick(verb_iri, authorized_verbs, key="verb_iri")
    output = next(
        (v.get("output_uri") for v in authorized_verbs if v.get("verb_iri") == verb_iri),
        "",
    )
    step: dict[str, Any] = {
        "kind": "spo_operation",
        "id": _fresh_step_id(state, "spo", step_id),
        "subject": subject_uri,
        "verb": verb_iri,
    }
    if output:
        step["expected_output"] = output
    state.steps.append(step)
    return step


def add_human_await(
    state: InterviewState,
    *,
    audience: str,
    authorized_audiences: list[dict],
    title: Optional[str] = None,
    summary: Optional[str] = None,
    subject_ref: Optional[str] = None,
    step_id: Optional[str] = None,
    task_kind: Optional[str] = None,
    authorized_task_kinds: Optional[list[dict]] = None,
    options: Optional[list[str]] = None,
    role: Optional[str] = None,
    approves: Optional[list[str]] = None,
    excludes_steps: Optional[list[str]] = None,
) -> dict:
    """Append a ``human_await`` step, ENFORCING the audience against the author's
    allowed set. The audience is the Topaz ``task_audience`` the approval routes to
    (``can_act``); an out-of-set audience is refused (a human_await that routes to a
    non-existent/unauthorized audience would suspend awaiting nobody — DoS/hang).

    ``task_kind`` is a pick from ``authorized_task_kinds`` (``{task_kind, accepts}``). With no set
    there is nothing to pick from, so it is refused: a kind nobody declared registers no task row.
    Every one of ``options`` and ``approves`` must be an answer that kind accepts, and a step that
    lists its ``options`` can only be approved by one of them.

    ``excludes_steps`` are ids of EARLIER ``human_await`` steps whose actor may not act on this
    one. The author names a step and this function writes the placeholder: a mistyped placeholder
    would otherwise be found only when a run reaches the step."""
    validate_pick(audience, authorized_audiences, key="audience")
    if task_kind:
        validate_pick(task_kind, authorized_task_kinds or [], key="task_kind")
    accepts = next((k.get("accepts") or [] for k in authorized_task_kinds or []
                    if task_kind and k.get("task_kind") == task_kind), [])
    for named, answers in (("options", options), ("approves", approves)):
        unknown = [x for x in answers or [] if x not in accepts]
        if unknown:
            raise ValueError(f"{named} {unknown}: not an answer the step's task kind accepts")
    unoffered = [x for x in approves or [] if options and x not in options]
    if unoffered:
        raise ValueError(f"approves {unoffered}: not among the options the step offers")
    excludes = [_actor_of(state, sid) for sid in excludes_steps or []]
    if step_id in (excludes_steps or []):
        raise ValueError(_ambiguous(step_id))
    step: dict[str, Any] = {
        "kind": "human_await",
        "id": _fresh_step_id(state, "approve", step_id),
        "audience": audience,
    }
    if title:
        step["title"] = title
    if summary:
        step["summary"] = summary
    if subject_ref:
        step["subject_ref"] = subject_ref
    if task_kind:
        step["task_kind"] = task_kind
    if options:
        step["options"] = list(options)
    if role:
        step["role"] = role
    if approves:
        step["approves"] = list(approves)
    if excludes:
        step["excludes"] = excludes
    state.steps.append(step)
    return step


def _ambiguous(step_id: str) -> str:
    return (f"two steps were given the id {step_id!r}, so excluding it could mean either one: "
            "give each step its own id")


def _actor_of(state: InterviewState, step_id: str) -> str:
    """The placeholder for whoever acted on an earlier ``human_await`` step of this workflow.

    Refuses an id the runner would not read as part of a placeholder (``part-obsolescence``). The
    runner leaves such text as it is and reports nothing unbound, so the step would exclude a
    string that is no person, and whoever took the first step could approve it.

    Refuses an id the author gave to two steps. Only the first kept it, so the exclusion would
    let whoever acted on the second one through."""
    if not state.id:
        raise ValueError("name the workflow (its id) before excluding an earlier actor")
    if not any(s.get("id") == step_id and s.get("kind") == "human_await" for s in state.steps):
        raise ValueError(f"{step_id!r} is not an earlier step a person acts on, so it has no actor "
                         "to exclude")
    if step_id in state.repeated_step_ids:
        raise ValueError(_ambiguous(step_id))
    for named, value in (("workflow", state.id), ("step", step_id)):
        if not SEGMENT_RE.fullmatch(value):
            raise ValueError(f"the {named} id {value!r} cannot be used in an exclusion: use only "
                             "the letters a to z, digits and underscores, and do not start with a "
                             "digit unless it is all digits")
    return f"{{outputs.{state.id}.{step_id}.acted_by}}"


def add_direct_call(
    state: InterviewState,
    *,
    endpoint: str,
    capability: str,
    authorized_capabilities: Optional[list[dict]] = None,
    step_id: Optional[str] = None,
) -> dict:
    """Append a TRANSITIONAL ``direct_call`` step. ``capability`` is REQUIRED (RULING Q3:
    a permanently-ungated step is inexpressible) and Topaz-gated at run (``can_invoke``).
    If ``authorized_capabilities`` is provided the capability is select-from-authorized-set
    ENFORCED; if ``None`` it is accepted as advisory-until-dispatch (the run-time gate is
    authoritative regardless). ``endpoint`` may carry ``{placeholders}`` bound at trigger."""
    if not endpoint:
        raise ValueError("direct_call requires an endpoint")
    if not capability:
        raise ValueError("direct_call requires a capability (RULING Q3: never ungated)")
    if authorized_capabilities is not None:
        validate_pick(capability, authorized_capabilities, key="capability")
    step: dict[str, Any] = {
        "kind": "direct_call",
        "id": _fresh_step_id(state, "call", step_id),
        "endpoint": endpoint,
        "capability": capability,
    }
    state.steps.append(step)
    return step


def apply_pick(
    state: InterviewState,
    pick: dict,
    *,
    authorized_subjects: list[dict],
    authorized_verbs: list[dict],
    authorized_audiences: list[dict],
    authorized_capabilities: Optional[list[dict]] = None,
    authorized_task_kinds: Optional[list[dict]] = None,
) -> Optional[dict]:
    """The single enforcement funnel: dispatch one validated pick onto ``state``.

    ``pick`` is a plain dict (the VirtualObject translates the BAML ``SPOPick`` into it,
    keeping this core free of the baml_client dependency). Returns the appended step (or
    ``None`` for metadata / focus / no-pick). Raises ``PickRefused`` on an out-of-set pick
    and ``ValueError`` on a malformed one — the caller surfaces the message as the next
    question. ``FocusSubject`` records nothing here; it only tells the VirtualObject WHICH
    subject's verbs to compute for the next turn."""
    action = str(pick.get("action") or "").strip()
    if action in ("NoPick", "FocusSubject", ""):
        return None
    if action == "SetMetadata":
        set_metadata(
            state,
            id=pick.get("workflow_id"),
            name=pick.get("workflow_name"),
            classification=pick.get("classification"),
            participants=pick.get("participants"),
            domain_stages=pick.get("domain_stages"),
            visible=pick.get("visible"),
        )
        return None
    if action == "AddSpoStep":
        return add_spo_step(
            state,
            subject_uri=str(pick.get("subject_uri") or ""),
            verb_iri=str(pick.get("verb_iri") or ""),
            authorized_subjects=authorized_subjects,
            authorized_verbs=authorized_verbs,
            step_id=pick.get("step_id"),
        )
    if action == "AddHumanAwait":
        return add_human_await(
            state,
            audience=str(pick.get("audience") or ""),
            authorized_audiences=authorized_audiences,
            title=pick.get("step_title"),
            summary=pick.get("step_summary"),
            subject_ref=pick.get("subject_uri"),
            step_id=pick.get("step_id"),
            task_kind=pick.get("task_kind"),
            authorized_task_kinds=authorized_task_kinds,
            options=pick.get("options"),
            role=pick.get("role"),
            approves=pick.get("approves"),
            excludes_steps=pick.get("excludes_steps"),
        )
    if action == "AddDirectCall":
        return add_direct_call(
            state,
            endpoint=str(pick.get("endpoint") or ""),
            capability=str(pick.get("capability") or ""),
            authorized_capabilities=authorized_capabilities,
            step_id=pick.get("step_id"),
        )
    raise ValueError(f"unknown pick action {action!r}")


def emit_definition_yaml(definition: WorkflowDefinition) -> str:
    """Produce the ``policy/workflows/<id>.yaml`` content the HUMAN commits (Decision C —
    the interview authors, the human asserts; NO auto-write, NO auto-compile). Round-trips
    through ``load_workflow_definition``. Block style (never flow) so the file reviews
    cleanly and never flattens into an inline map."""
    body = definition.model_dump(exclude_none=True)
    header = (
        f"# SPO-native WorkflowDefinition authored via the SPO interview (ADR-0029 Slice 2).\n"
        f"# The interview AUTHORS; a human ASSERTS by committing this file (git-blame stays\n"
        f"# human). Reviewed like the grant files. Steps execute as the workflow INITIATOR;\n"
        f"# permission is checked at pre-flight (per-run) + dispatch (per-step), NOT baked in.\n"
    )
    return header + yaml.safe_dump(body, default_flow_style=False, sort_keys=False, allow_unicode=True)
