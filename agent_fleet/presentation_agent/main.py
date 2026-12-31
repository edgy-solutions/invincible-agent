import json
import logging
from contextlib import asynccontextmanager
from enum import Enum
from typing import Dict, Any, Optional, Tuple, Union, List
from fastapi import FastAPI, Request, Response
from pydantic import BaseModel
import uvicorn

# ADR-0017 follow-up: presentation-path labels emitted on
# X-Presentation-Path response header and recorded by cortex-bff /
# the ADR-0015 audit table when it lands. Keep these strings stable —
# they are the values an alert/canary would match on.
PRESENTATION_PATH_DETERMINISTIC = "deterministic-document"
PRESENTATION_PATH_ARCHETYPE_HARDENED = "archetype-hardened"
PRESENTATION_PATH_FALLBACK_DESIGNUI = "fallback-designui"
PRESENTATION_PATH_FALLBACK_NO_OUTPUT_URI = "fallback-no-output-uri"
# A DECLARED non-answer, rendered on purpose (2026-08-15). Deliberately a DIFFERENT path from
# the CHART_WIDGET honest fallback, which INFERS a non-answer from an empty payload. Both end
# in a document, so collapsing them would be tempting and would destroy the one measurement
# that matters here: this path firing means the engine DECLARED it could not ground, while the
# fallback firing means nobody declared anything and the shape had to be guessed at. If the
# inference path keeps firing after the engines declare, something upstream is still silent.
PRESENTATION_PATH_DECLARED_UNGROUNDED = "declared-ungrounded"
PRESENTATION_PATH_REFUSAL_ENVELOPE = "refusal-envelope"
# The card's prompt was over the engine's ceiling, so no model was asked to draw it: the answer is
# shown as text.
PRESENTATION_PATH_PROMPT_OVER_CEILING = "prompt-over-ceiling"
# A caller that sent `no_model` (a RE-RUN, which reuses the original's archetype and never asks a
# model) reached a render that WOULD have asked one: a hardened archetype that falls through to
# RenderAs*, or a fall-back to DesignUI. The answer is a refusal body, not a drawn card, and no model
# was called. A distinct path so a canary can tell this from a model failure.
PRESENTATION_PATH_NO_MODEL_REFUSED = "no-model-refused"
# The router abstained by itself (fault i, part b): its sentence is the reply, shown as written.
PRESENTATION_PATH_ROUTER_ABSTAIN = "router-abstain"

#: The statuses of the router's own abstains. Mirrors `iagent_pure.router_sentence.ROUTER_ABSTAINS`
#: (this engine does not import iagent_pure); tests/routing/test_the_router_says_why.py asserts the
#: two are equal. saf reads these sentences before they ship, so no model may rewrite them here.
ROUTER_ABSTAIN_STATUSES = frozenset({"subject_unknown", "instance_not_found", "domain_scope_excluded"})

# Statuses that mean "no answer was produced, and the producer SAYS SO". Rendered deliberately
# rather than inferred from an empty payload.
#
# `ungrounded` and `engine_unreachable` are kept DISTINCT upstream even though both land here,
# because they are different facts about the world: one is a working system honestly declining,
# the other is an outage. The renderer treats them alike TODAY — both produce a document
# explaining what happened — and the vocabulary is preserved so a consumer that should treat
# them differently (an alert, a retry, a status page) can, without re-deriving the difference
# from prose. Flattening at the boundary would be the one-field-for-two-outcomes defect that
# caused this work, committed a second time.
#
# NOT included: `access_denied`, which has its own richer path (request-access affordance), and
# `error`, which is an agent-loop fault rather than a declared non-answer.
DECLARED_NON_ANSWER_STATUSES = frozenset({"ungrounded", "engine_unreachable"})

# Before the generated client: BAML prints every prompt and reply to the service log unless this runs first.
try:
    from utils import model_library_log  # noqa: F401
except ImportError:
    from agent_fleet.utils import model_library_log  # noqa: F401

from baml_client import b

# Initialize runtime BAML configuration logic
try:
    from llm_utils import init_baml_client
    b = init_baml_client(b)
except ImportError:
    try:
        from agent_fleet.llm_utils import init_baml_client
        b = init_baml_client(b)
    except ImportError:
        pass

try:  # pragma: no cover - import path differs by runtime
    from utils.prompt_ceiling import CeilingClient, PromptOverCeiling, ceiling_from_env
    from utils.model_generations import GenerationRecordingClient
except ImportError:  # pragma: no cover
    from agent_fleet.utils.prompt_ceiling import CeilingClient, PromptOverCeiling, ceiling_from_env
    from agent_fleet.utils.model_generations import GenerationRecordingClient

#: Read once, so a bad value stops the engine here rather than a card later.
PROMPT_CEILING_CHARS = ceiling_from_env("F")
b = CeilingClient(GenerationRecordingClient(b, text_enabled=False), PROMPT_CEILING_CHARS, "F")


class NoModelRefused(Exception):
    """A `no_model` render reached a point that would ask a model."""


class _NoModelClient:
    """Stands where `b` stands for a `no_model` request: every model function is refused, so the
    ONE place a request chooses its client (`_model_client`) is the only guard the six `b.` call
    sites need."""

    def __getattr__(self, name: str):
        raise NoModelRefused(name)


_NO_MODEL = _NoModelClient()


def _model_client(no_model: bool):
    """`b` is read here, at call time, so it is the module's live client."""
    return _NO_MODEL if no_model else b


def _no_model_refused(response) -> Dict[str, Any]:
    response.headers["X-Presentation-Path"] = PRESENTATION_PATH_NO_MODEL_REFUSED
    return {"components": [], "refused": "presentation_needs_model"}

# Mesh-registration helper — Engine F advertises its presentation
# capabilities as (output_uri, mesh:rendersAs, archetype) triples in
# the predicate graph (ADR-0017 §5). The Dockerfile flattens the
# fleet directory differently in image vs dev, so try both paths.
try:
    from utils.mesh_registration import register_presentation_to_mesh
except ImportError:
    from agent_fleet.utils.mesh_registration import register_presentation_to_mesh

# Give THIS module's logger its own stdout handler so its INFO records survive
# uvicorn's logging reconfiguration at startup. A bare logging.basicConfig here
# emits nothing under uvicorn: uvicorn replaces the root handler basicConfig
# installs, so every logger.info was dropped — including the ADR-0030
# edgeless-topology degrade line, leaving only uvicorn's own access logs. A
# handler attached to the NAMED "presentation_agent" logger (with propagate off
# so it doesn't also hit uvicorn's root) is untouched by that reconfig and
# always emits.
logger = logging.getLogger("presentation_agent")
if not logger.handlers:
    _log_handler = logging.StreamHandler()
    _log_handler.setFormatter(logging.Formatter("%(levelname)s:%(name)s:%(message)s"))
    logger.addHandler(_log_handler)
logger.setLevel(logging.INFO)
logger.propagate = False

# ---------------------------------------------------------------------------
# Presentation capability table (ADR-0017 §5)
# ---------------------------------------------------------------------------
# Each entry advertises a (subject, mesh:rendersAs, object) triple for
# the predicate graph, plus the BAML archetype enum string and the
# fields Engine F expects to find in structured_data when populating
# the archetype.
#
# persona_fit and domain_fit are left empty in this initial table —
# the lookup ranks on subject+predicate match first. Persona-scoped
# competing triples (e.g. mesh:OwnershipFact → KNOWLEDGE_DOCUMENT for
# DATA_STEWARD vs → some-contact-card for OPS_OPERATOR) can be added
# as additional registrations without code changes here.

# Capability table + lookup helpers extracted to capabilities.py (dep-
# free) so pure-unit tests can pin them without dragging the FastAPI /
# BAML / uvicorn import chain. Re-exported under the legacy underscore
# names so the lifespan / render_ui code below does not change.
#
# Three import shapes, same as utils.mesh_registration above: the
# container's Dockerfile flattens agent_fleet/presentation_agent/
# into /app/ and runs main.py as a flat script (no package context),
# so the FIRST fallback must be the flat ``capabilities`` import; dev
# checkout uses the agent_fleet.* path.
try:
    from capabilities import (  # type: ignore[no-redef]
        PRESENTATION_CAPABILITIES as _PRESENTATION_CAPABILITIES,
        capability_slug as _capability_slug,
        _with_selection_provenance,
    )
except ImportError:
    from agent_fleet.presentation_agent.capabilities import (
        PRESENTATION_CAPABILITIES as _PRESENTATION_CAPABILITIES,
        capability_slug as _capability_slug,
        _with_selection_provenance,
    )


@asynccontextmanager
async def lifespan(fastapi_app: FastAPI):
    logger.info("Engine F: registering presentation capabilities (ADR-0017).")
    for cap in _PRESENTATION_CAPABILITIES:
        try:
            register_presentation_to_mesh(
                name=f"presentation_{cap['archetype'].lower()}_for_{_capability_slug(cap['subject_uri'])}",
                description=cap["description"],
                subject_uri=cap["subject_uri"],
                object_uri=cap["object_uri"],
                archetype=cap["archetype"],
                expected_fields=cap["expected_fields"],
                # UNVERSIONED. A presentation's manifest version keys its menu row by frontend
                # bundle version; the system defaults are not a bundle, and the helper's "0.1.0"
                # default would re-key every one of them to a version nobody ships. Empty keeps
                # their uuids byte-identical and outside eviction.
                version="",
            )
        except Exception as e:  # noqa: BLE001  -- ADR-0006: never crash on registration
            logger.warning(
                "Failed to register presentation capability %s: %s. "
                "/render_ui will fall back to legacy BAML DesignUI for "
                "this shape until the next successful registration cycle.",
                cap["subject_uri"], e,
            )
    yield
    logger.info("Engine F: shutting down.")


# Telemetry (ADR-0038): join Engine F's work to the caller's trace. telemetry.py is at /app
# in the fleet image; guarded so the engine runs identically when the shim/leaf is absent.
try:
    from telemetry import observed_trace, MAPPING, build_trace_values, emit_misses
except Exception:  # pragma: no cover — telemetry never load-bearing
    from contextlib import contextmanager as _cm

    @_cm
    def observed_trace(*_a, **_k):
        yield

    def emit_misses():  # None = no telemetry leaf here, so nothing emitted, nothing missed
        return None

    def build_trace_values(**_k):
        return {}

    MAPPING = None

from fastapi import Depends
# TRANSPORT AUTH (OBSERVE). One implementation, from the mesh membership package: validate
# whatever arrives, log the caller posture per request, REFUSE NOTHING until
# REQUIRE_TRANSPORT_AUTH flips. The announcement is the pre-positioned string the contract
# phase's fresh-deploy test asserts against — an engine that takes the dependency but loses
# the announcement has a real posture the gauge cannot read.
from iagent_mesh.transport_auth import announce as _announce_transport_auth
from iagent_mesh.transport_auth import app_docs_kwargs as _docs_kwargs
from iagent_mesh.transport_auth import make_transport_auth_dependency as _transport_auth
_announce_transport_auth(component="engine-f")
app = FastAPI(
    **_docs_kwargs(),  # /docs,/redoc,/openapi.json OFF in deployment (Starlette-bypass class)
    dependencies=[Depends(_transport_auth("engine-f"))], title="Engine F - Presentation Agent", lifespan=lifespan)

# Readiness waits for registration, with a deadline and a loud failure (see utils.mesh_registration).
try:  # pragma: no cover - import path differs by runtime
    from utils.mesh_registration import mount_readiness as _mount_readiness
except ImportError:  # pragma: no cover
    from agent_fleet.utils.mesh_registration import mount_readiness as _mount_readiness
_mount_readiness(app)

# ── /version ────────────────────────────────────────────────────────────────────────
# ONE IMPLEMENTATION, MOUNTED PER SERVICE. The import dance matches the other utils:
# engine images flatten `agent_fleet/utils` -> `/app/utils`, the bff image keeps the
# package path. Reports the sha BAKED INTO THE IMAGE, never one a chart injected.
try:  # pragma: no cover - import path differs by runtime
    from utils.version_endpoint import mount_version as _mount_version
except ImportError:  # pragma: no cover
    from agent_fleet.utils.version_endpoint import mount_version as _mount_version
_mount_version(app, "engine-f")



@app.middleware("http")
async def _telemetry_join(request: Request, call_next):
    # ADR-0038: join this engine to the CALLER's trace (X-Trace-Id from discovery.py) so every
    # endpoint nests under it. Fail-soft; no-op without a trace id / when disabled.
    tid = request.headers.get("X-Trace-Id")
    if not tid:
        return await call_next(request)
    with observed_trace(MAPPING, build_trace_values(
        trace_id=tid, engine="presentation_agent", verb=request.url.path,
    ), name="engine-f " + request.url.path):
        return await call_next(request)

try:  # pragma: no cover - import path differs by runtime
    from utils.process_log import ProcessLog  # type: ignore[no-redef]
except ImportError:  # pragma: no cover
    from agent_fleet.utils.process_log import ProcessLog
app.add_middleware(ProcessLog)  # last, so outermost

class RenderRequest(BaseModel):
    raw_data: Union[Dict[str, Any], List[Dict[str, Any]], str]
    # Per ADR-0009 persona split: UI archetype is a *user-side* concern
    # ("what chrome should I render for this caller?"), distinct from the
    # *answerer* persona that lives on each subtask's response. We accept
    # both fields and prefer user_persona; fall back to legacy `persona`
    # for callers that haven't migrated.
    user_persona: Optional[str] = None
    persona: Optional[str] = None
    # ADR-0017: cortex-bff forwards the agent's declared output_uri so
    # Engine F can do a deterministic predicate-graph lookup instead of
    # asking the BAML LLM to classify the data shape. When this is
    # missing or no capability triple matches, fall back to legacy
    # BAML.DesignUI.
    output_uri: Optional[str] = None
    domain: Optional[str] = None
    # ADR-0017 amendment: which frontend will render this. Present -> select from THAT
    # client's registered menu. Absent -> the global capability table, i.e. today's
    # behaviour, so unidentified callers do not regress while the callers migrate.
    frontend_id: Optional[str] = None
    # Menus are per (frontend_id, frontend_version): a stale tab's bundle names its own version.
    # Absent -> the newest registered version, i.e. today's behaviour.
    frontend_version: Optional[str] = None
    # A RE-RUN reuses the presentation chosen for the original answer. `archetype` fixes the
    # choice (it is not re-made); `no_model` forbids every model call on every path, answering
    # `no-model-refused` where a render would need one. Both absent: behaviour is unchanged.
    archetype: Optional[str] = None
    no_model: bool = False


# Canonicalizer + lookup live in capabilities.py — see the import at
# the top of this file. Re-exported under the legacy underscore names.
try:
    from capabilities import (  # type: ignore[no-redef]
        canonical_iri_for_lookup as _canonical_iri_for_lookup,
    )
except ImportError:
    from agent_fleet.presentation_agent.capabilities import (
        canonical_iri_for_lookup as _canonical_iri_for_lookup,
    )


def _extract_agent_response(raw_data: Any) -> Optional[Dict[str, Any]]:
    """Extract the agent's response dict from the shape cortex-bff sends.

    cortex-bff's supervisor wraps each subtask's result in
    ``{persona, user_persona, answerer_persona, predicate_verb_iri,
    sub_query, expert_response}`` and passes the LIST of those wrappers
    as ``raw_data``. The agent's actual response (summary,
    structured_data, output_uri, etc.) is inside ``expert_response``
    of the first entry whose output_uri matches.

    Test callers (e.g. ``trigger_presentation_agent``) pass a plain
    dict instead. Handle both: if raw_data is already the response
    shape (has ``summary`` or ``structured_data`` keys), use it
    directly.
    """
    if isinstance(raw_data, list) and raw_data:
        first = raw_data[0]
        if isinstance(first, dict):
            expert = first.get("expert_response")
            if isinstance(expert, dict):
                return expert
            # Bare dict at the top level (legacy/test shape).
            if "summary" in first or "structured_data" in first:
                return first
    if isinstance(raw_data, dict):
        if "expert_response" in raw_data:
            expert = raw_data["expert_response"]
            return expert if isinstance(expert, dict) else None
        return raw_data
    return None


def _wrapper_field(raw_data: Any, key: str) -> Any:
    """Read a key off the SUPERVISOR'S WRAPPER, not off the expert's response.

    `_extract_agent_response` deliberately descends into `expert_response`; these fields live
    one level ABOVE it, on the wrapper cortex-bff builds
    (`{persona, user_persona, answerer_persona, predicate_verb_iri, sub_query, route_status,
    expert_response}` — gateway.py's `_results`). An ELICITATION needs the wrapper's
    `sub_query`: the question as the user asked it, which the refusal payload itself never
    carries because an engine refusing a verb was never handed the phrase.

    Returns None rather than "" for absent, so a caller can tell *not on the wrapper* from
    *empty string on the wrapper*. Say WRAPPER and not "wire": absent here means absent from the
    wrapper only, and a field this returns `None` for may still be present in the ENVELOPE
    (`expert_response`) that `_project_flat_archetype` reads — `accepted_slots` is exactly that
    case. That distinction is the whole point for `accepted_slots` — see `_reroute_fields`.
    """
    if isinstance(raw_data, list) and raw_data:
        first = raw_data[0]
        if isinstance(first, dict) and key in first:
            return first[key]
    if isinstance(raw_data, dict) and key in raw_data:
        return raw_data[key]
    return None


# engine-docs' own KNOWLEDGE_DOCUMENT payload shape -- passed BESIDE the markdown, not
# through it. See `_docs_explanation_passthrough` just below for why these live outside
# `_render_document_deterministic`.
_DOCS_PASSTHROUGH_KEYS = ("subject", "pages", "page_count", "abstained", "reason", "body")


def _docs_explanation_passthrough(agent_response: Any) -> Dict[str, Any]:
    """Carry engine-docs' own fields onto the component, BESIDE the markdown the composer
    builds -- never through it.

    THE SEAL THIS RESPECTS: `tests/routing/test_slot_disposition.py
    ::test_the_fallback_renders_the_ask_rather_than_silence` AST-walks
    `_render_document_deterministic` (the function whose dump contains "No content
    available.") and treats every `agent_response.get(<literal>)` found INSIDE IT as a key the
    MARKDOWN reads, then requires an ask card to carry each one so the fallback never renders
    silence. These six keys do not feed the markdown -- with or without them the composed text
    is byte-identical -- so they are not members of that population, and reading them inside
    the composer would misstate what it reads. `tests/docs/test_the_doc_explanation_passes_its
    _structure_through.py` pins the composer's read-set so the two stay separate.

    THE DISCRIMINATOR mirrors cortex-ui's `knowledgeDocumentView.ts` (contract owner, commit
    a425186) exactly: cortex draws structure when `pages` is a non-empty list, or when
    `abstained` is literally `True`; anything else falls back to `markdown_content`. This is a
    separation of what feeds the markdown from what rides beside it -- not a way around the
    seal above.
    """
    if not isinstance(agent_response, dict):
        return {}
    pages = agent_response.get("pages")
    if not (isinstance(pages, list) and pages) and agent_response.get("abstained") is not True:
        return {}
    return {k: agent_response[k] for k in _DOCS_PASSTHROUGH_KEYS if k in agent_response}


def _draft_reply_markdown(agent_response: Any) -> Optional[str]:
    """Render engine E's `AuthoringResponse` (`draft_content` + `missing_info_flags`) as prose.

    WHY THIS LIVES OUTSIDE THE COMPOSER: two seals extract `_render_document_deterministic`'s
    `agent_response.get(<literal>)` calls as the ENVELOPE keys every ask card must carry, so
    the fallback never renders silence
    (`tests/docs/test_the_doc_explanation_passes_its_structure_through.py` and
    `tests/routing/test_slot_disposition.py`). `draft_content` is not an envelope key and no
    ask card should carry it: it is one shape of the FLAT reply, which that branch already
    reads whole (it fenced the entire dict). So the shape is read here, beside the
    passthrough helper above, and the envelope population those seals protect is unchanged.

    THE CAUSE (B2/B3 on 0.4.100): an authoring reply has none of the envelope keys, so it fell
    into the flat-reply branch and the user saw the whole dict as a ```json fence. This refines
    that branch ONLY: envelope keys and the docs passthrough still win, and a reply with no
    usable draft keeps the fenced JSON (never silence).

    WHERE THE DRAFT SITS: engine E returns `FormatGraphResponse(...).model_dump()`, a
    `GraphExpertResponse` (`baml_src/contracts.baml`): `{confidence_score, referenced_uris,
    data: <AuthoringResponse | ...>, execution_trace}`, plus `sources`. Nothing between engine E
    and this function lifts `data`, so on the wire the draft is at `["data"]["draft_content"]`.
    That nested shape is read first; a top-level draft is also accepted. Reading only the top
    level passed every test and fixed nothing live (gov's question on #809).

    Returns None unless `draft_content` is a str with non-whitespace text. Otherwise the draft
    (stripped, text passed through unchanged) plus, when flags survive, a `### Missing
    information` heading and one bullet per flag. Introduces no code fence.
    """
    if not isinstance(agent_response, dict):
        return None
    holder = agent_response
    nested = agent_response.get("data")
    if isinstance(nested, dict) and "draft_content" in nested:
        holder = nested
    draft = holder.get("draft_content")
    if not isinstance(draft, str) or not draft.strip():
        return None
    out = draft.strip()
    flags = holder.get("missing_info_flags")
    if isinstance(flags, str):
        flags = [flags]
    if isinstance(flags, list):
        items = [str(f).strip() for f in flags if f is not None and str(f).strip()]
        if items:
            out += "\n\n### Missing information\n\n" + "\n".join("- " + i for i in items)
    return out


def _render_document_deterministic(
    raw_data: Any,
    persona: str,
    subject_concept: Optional[str],
) -> Dict[str, Any]:
    """Hand-construct a DashboardUI with a single DocumentUI.

    Skips BAML entirely when the chosen archetype is KNOWLEDGE_DOCUMENT
    (5 of 9 capabilities). markdown_content is composed from the
    agent's summary text plus a fenced JSON block of the structured
    data, so all the answer content is preserved regardless of shape.
    The LLM's choice of archetype is gone — the predicate lookup is
    the choice.
    """
    summary_text = ""
    structured: Any = None

    agent_response = _extract_agent_response(raw_data)
    if agent_response is not None:
        summary_text = (
            agent_response.get("summary")
            or agent_response.get("summary_text")
            or ""
        )
        structured = agent_response.get("structured_data")
        if isinstance(structured, str):
            try:
                structured = json.loads(structured)
            except (ValueError, TypeError):
                pass

    parts: List[str] = []
    if summary_text:
        parts.append(str(summary_text))
    if structured is not None:
        parts.append("```json\n" + json.dumps(structured, indent=2) + "\n```")
    if not parts and agent_response and not _docs_explanation_passthrough(agent_response):
        # A FLAT MEASURE REPLY IS THE CONTENT. `/measure/{fn}` engines (safety, cost, finance)
        # return their answer as top-level fields with no `summary`/`structured_data` envelope,
        # and the gateway hands that dict over as `expert_response` unchanged. Reading only the
        # two envelope keys dropped every such answer and wrote the placeholder -- measured on
        # HAZ-1003's RiskAssessmentDraft at rev 161, whose binding's `expected_fields` were all
        # present one level up. The whole reply is fenced, as structured_data would be.
        # NOT for a docs answer: its structure rides BESIDE the markdown via the passthrough
        # (`tests/docs/...passes_its_structure_through.py`), and the read-set above stays the
        # three envelope keys, which `test_slot_disposition` extracts from this function.
        # A DRAFT-SHAPED reply (engine E's AuthoringResponse) is rendered as prose by
        # `_draft_reply_markdown`, not fenced: B2/B3 on 0.4.100 showed the raw JSON. Envelope
        # keys and the docs passthrough already won above; only then the draft, then the fence.
        draft_md = _draft_reply_markdown(agent_response)
        if draft_md is not None:
            parts.append(draft_md)
        else:
            parts.append("```json\n" + json.dumps(agent_response, indent=2, default=str) + "\n```")
    markdown_content = "\n\n".join(parts) if parts else "No content available."

    component = {
        "archetype": "KNOWLEDGE_DOCUMENT",
        "source_persona": persona,
        "subject_concept": subject_concept,
        "markdown_content": markdown_content,
    }
    if agent_response is not None:
        component.update(_docs_explanation_passthrough(agent_response))

    return {"components": [component]}


def _with_document_refusal(card: Dict[str, Any], raw_data: Any) -> Dict[str, Any]:
    """Name a refused body's refusal on its KNOWLEDGE_DOCUMENT card, at every document site.

    The document path rendered before any refusal check, so a refused draft (safety's
    RiskAssessmentDraft on a closed hazard) reached cortex as a document and the census as
    `drawn`. It lives outside `_render_document_deterministic` because that composer's read-set
    is sealed to the envelope keys; the refusal is the card's envelope, not the composer's input.
    All three document fallbacks use it: the KNOWLEDGE_DOCUMENT archetype, the menu that cannot
    draw the output_uri, and the chart whose rows fail the chart contract.
    """
    body = _extract_agent_response(raw_data)
    if isinstance(body, dict) and body.get("refused") is True:
        for c in card.get("components") or []:
            if isinstance(c, dict) and c.get("archetype") == "KNOWLEDGE_DOCUMENT":
                c[REFUSAL_FIELD] = _refusal_envelope(body)
    return card


def _over_the_ceiling_document(
    raw_data: Any, persona: str, subject_concept: Optional[str], cause: str
) -> Dict[str, Any]:
    """The answer as text, when the prompt for its card was refused.

    The answer is already computed and a failed render loses it, so it is shown whole, with the cause
    in front. Not as a refusal envelope: the card draws an envelope in place of its text. In front,
    because the card reads the fenced answer only when the fence is last.
    """
    card = _with_document_refusal(
        _render_document_deterministic(raw_data, persona, subject_concept=subject_concept), raw_data)
    component = card["components"][0]
    # Beside a summary the composer reads only `structured_data`; a chart's rows are in neither.
    body = _extract_agent_response(raw_data) or {}
    rest = {k: v for k, v in body.items()
            if v and k not in ("summary", "summary_text", "structured_data", "status")}
    if rest and body.get("structured_data") is None and (
            body.get("summary") or body.get("summary_text")) and not _docs_explanation_passthrough(body):
        component["markdown_content"] += (
            "\n\n```json\n" + json.dumps(rest, indent=2, default=str) + "\n```")
    component["markdown_content"] = (
        f"This answer is shown as text because no card was drawn. {cause}\n\n"
        f"{component['markdown_content']}")
    return card


def _degrade_edgeless_topology_to_document(
    raw_data: Any, persona: str
) -> Optional[Dict[str, Any]]:
    """ADR-0030 rule 2: a deterministic ``LineageTopology`` is EDGELESS BY
    DESIGN and must render as a document, not a graph.

    The deterministic traceLineage branch (Engine A, ADR-0030 / D4) computes
    the selected upstream set in code and writes the summary FROM it, then
    emits a ``LineageTopology`` whose ``structured_data`` carries an explicit
    ``outcome`` discriminant and (because a platform filter crosses
    intermediate hops) usually no edges. Forcing that through
    ``RenderAsTopology`` is the ORIGINAL bug: the renderer is asked to draw a
    graph from data with no edges, so the model INVENTS edges and the
    oversized prompt times out (a list is not a graph).

    Key on the DISCRIMINANT, never on "edges happens to be empty" — a genuine
    but sparse graph would also be edgeless. When ``outcome`` is present the
    answer already decided its own honest shape (list / none / couldnt_locate
    / ambiguous / unrecognized_platform / lineage_error), all of which read
    correctly as the already-written summary. When it is absent, this is a
    real topology graph and belongs to ``RenderAsTopology`` — return None.
    """
    resp = _extract_agent_response(raw_data)
    if not isinstance(resp, dict):
        return None
    sd = resp.get("structured_data")
    if isinstance(sd, str):
        try:
            sd = json.loads(sd)
        except (ValueError, TypeError):
            sd = None
    summary = resp.get("summary") or resp.get("summary_text") or ""
    doc = _edgeless_lineage_document(sd, summary, persona)
    if doc is not None:
        logger.info(
            "render_ui: edgeless LineageTopology outcome=%s matched=%s -> "
            "KNOWLEDGE_DOCUMENT (ADR-0030 rule 2; renderer bypassed, no "
            "invented edges, no graph-of-a-list timeout).",
            (sd or {}).get("outcome"), (sd or {}).get("match_count"),
        )
    return doc


# ADR-0017 follow-up: archetype-hardened renderers. Each maps a BAML
# archetype enum string to the matching RenderAs* function that
# RETURNS the specific archetype class (not the union). The LLM has
# no way to pick a different shape — the return type is constrained.
# DIGITAL_TWIN_3D is intentionally absent because it's not in the
# current capability table; if it lands, add RenderAsDigitalTwin
# alongside.
# SLICE 2c: chart_normalizer.py is GONE. Its coercion was dead compensation for a widget
# behaviour that no longer exists; its renderable/not decision is now contract validation;
# and its honest-text extractor -- correct code in the wrong file -- moved to
# honest_fallback.py. Flatten-aware imports, same shape as before.
try:
    from capability_registry import select_presentation as _select_presentation  # type: ignore[no-redef]
    from capability_registry import select_by_declared_shape as _select_by_declared_shape  # type: ignore[no-redef]
    from capability_validator import validate_chart_payload as _validate_chart_payload  # type: ignore[no-redef]
    from honest_fallback import honest_text_from_response as _honest_text_from_response  # type: ignore[no-redef]
except ImportError:
    from agent_fleet.presentation_agent.capability_registry import (
        select_presentation as _select_presentation,
        select_by_declared_shape as _select_by_declared_shape,
    )
    from agent_fleet.presentation_agent.capability_validator import (
        validate_chart_payload as _validate_chart_payload,
    )
    from agent_fleet.presentation_agent.honest_fallback import (
        honest_text_from_response as _honest_text_from_response,
    )


def _render_declared_ungrounded(
    agent_response: Dict[str, Any],
    persona: str,
    subject_concept: Optional[str],
) -> Dict[str, Any]:
    """Render a run whose producer DECLARED it could not answer — a state, not a failure.

    Three things this deliberately does NOT do:

    * **It does not re-derive the explanation.** The engine's own prose is usually the better
      sentence ("I couldn't locate a URN for the publog p_cage dataset"), so it renders
      verbatim and the typed `message` is a prefix, not a replacement. Same
      synthesis-is-theater rule the honest fallback already follows.
    * **It does not call BAML.** There is nothing to shape. An LLM asked to present a
      non-answer will improvise one, which is the failure this whole item is about.
    * **It does not pretend to be an error.** An ungrounded run is a correct, honest outcome
      of a working system; the user needs to know the answer is not backed by data, not that
      something broke. (`engine_unreachable` IS a fault, and says so in its own message.)

    The `reason` is surfaced because the cases have different user actions: an unresolved URN
    may mean the asset is absent or the phrasing was ambiguous (rephrasing helps); a resolved
    URN whose query never completed is an infrastructure problem (rephrasing does not).
    """
    engine_text = _honest_text_from_response(agent_response) or ""
    typed_message = agent_response.get("message") or "This question could not be grounded to data."
    reason = agent_response.get("reason") or ""

    parts: List[str] = [f"**{typed_message}**"]
    # Only append the engine's own words when they add something beyond the typed line.
    if engine_text and engine_text.strip() != str(typed_message).strip():
        parts.append(str(engine_text))
    if reason == "query_never_succeeded":
        parts.append(
            "_The dataset was identified but no query completed against it, so this is a "
            "data-access problem rather than a phrasing one._"
        )
    elif reason == "no_urn_resolved":
        parts.append(
            "_No dataset was matched for this question — it may not be in the catalog, or "
            "the question may need to name the asset more specifically._"
        )

    return {
        "components": [
            {
                "archetype": "KNOWLEDGE_DOCUMENT",
                "source_persona": persona,
                "subject_concept": subject_concept,
                "markdown_content": "\n\n".join(parts),
            }
        ]
    }


# ADR-0030 rule 2: the edgeless-LineageTopology → document decision, kept in a
# dep-free sibling so it unit-tests without the FastAPI/BAML chain (same split
# as chart_normalizer above). Flatten-aware import.
try:
    from topology_degrade import (  # type: ignore[no-redef]
        edgeless_lineage_document as _edgeless_lineage_document,
    )
except ImportError:
    from agent_fleet.presentation_agent.topology_degrade import (
        edgeless_lineage_document as _edgeless_lineage_document,
    )



# ── PLANNING ARCHETYPES: DETERMINISTIC HARDENED RENDERERS (ADR-0042) ─────────
#
# These five archetypes are projected, NOT generated. The rows arrive from
# Engine P already typed against a declared output_uri, and every cortex-ui
# contract for them explicitly forbids interpretation ("NOT re-derive
# risk_flag", "NOT infer grouping from the ids", "NOT treat '(none)' as missing
# data"). A model in this path has nothing to decide and one thing to get wrong.
#
# MEASURED, 2026-08-24, which is why this is deterministic rather than a fifth
# RenderAs* call: the DesignUI fallback rendered plan_schedule's 14 rows as
# "CHART DATA NOT RENDERABLE - no numeric column" on one request and drew them
# cleanly on the next. Same measure, same rows, opposite outcomes, because the
# chart shape was being guessed per request. A beat that worked in rehearsal can
# fail in the room, with no change anywhere -- a nondeterministic component on
# the demo's critical path, in a project that pre-registers every other number.
#
# The precedent for a model-free hardened arm is in-repo: ADR-0030 rule 2
# intercepts an edgeless LineageTopology BEFORE RenderAsTopology and returns
# (component, handled=True) with no BAML call, because the model could only
# invent edges the payload already answered. Same argument, wider blast radius.
#
# Free consequences, both measured today: the DesignUI call cost 31-59s per card
# (~14% of a 280s question), and it sent portfolio funding figures to whatever
# `client MainAgent` resolved to -- a fallback chain whose FIRST entry is
# OpenRouter. Projection deletes both.
#: output_uri -> (archetype, payload key, extra passthrough fields)
# THE PROJECTED SET — archetypes drawn by DETERMINISTIC PASSTHROUGH rather than by a model.
#
# Renamed from `_PLANNING_ARCHETYPES` 2026-09-02. The old name was accurate while planning was
# the only producer, and became a false claim the moment Engine F's three finance archetypes
# were projected here — a reader checking "is my archetype rendered deterministically?" would
# have found a planning-shaped list and reasonably concluded no.
#
# WHAT DECIDES MEMBERSHIP IS THE RENDERING GUARANTEE, NOT THE DOMAIN. fin:ForecastMeasure is
# here because its own rdfs:comment says "DETERMINISTIC BY REQUIREMENT — a forecast must not
# be routed through a generative renderer", and absence from this dict is exactly how it got
# routed through one. The name now says the property the membership test actually uses.
#
# Two tests under tests/planning/ parse this constant BY NAME out of the source, so the name
# is load-bearing in four places rather than one.
#: ARCHETYPES WHOSE PAYLOAD IS THE ENVELOPE ITSELF — no list, so no list to be empty.
#:
#: ⛔ THIS IS A SECOND TABLE AND NOT A ROW IN THE ONE BELOW, and the reason is structural
#: rather than stylistic. `_project_planning_archetype` reads a LIST under a payload key and
#: returns None when it is absent or empty — which is correct for a grid or a series, where no
#: rows IS a refusal.
#:
#: An ELICITATION has no list. Its nearest candidate, `options`, is LEGITIMATELY EMPTY whenever
#: there is no menu to offer — the producer says why in `free_text_reason`, and "which program?
#: I could not enumerate them" is a complete and correct ask. Routing it through the list
#: projector would reject exactly the asks that most need to render, and the failure would look
#: like the archetype not being wired at all.
#:
#: Measured 2026-09-05: a `program_id` ask with an empty menu drew as KNOWLEDGE_DOCUMENT. The
#: door had admitted ELICITATION and the class was primed; the projector had no path for it.
#:
#: Value is (required_fields, optional_fields). A component needs its required fields or it
#: cannot draw; the optional ones travel only when the producer supplied them, same
#: absent-means-silent rule as the passthrough below.
#: THE DISPOSITION VOCABULARY, AND WHICH OF THEM MAY DRAW A HOLE.
#:
#: Mirrors cortex-ui/src/components/registry/NamedHole.contract.ts, which refuses anything but
#: `unentitled` BY NAME. Declared here because the comment on NAMED_HOLE below described that
#: refusal for months while THIS FILE PERFORMED NONE OF IT — the projector checked that
#: `disposition` was PRESENT and never what it SAID. A producer emitting
#: `disposition: "unsummarised"` would have drawn a named hole, and the only thing that would
#: have caught it is a validator in another repo at the far end of the wire.
#:
#: That is R-072's third kind: a sentence describing a guard, sitting beside code that does not
#: implement it, inheriting the authority of every green run in the file.
#:
#: WHY ONLY `unentitled` DRAWS A HOLE (ADR-0050 §5 via ADR-0049 Ruling 4):
#:   unentitled    the caller may not invoke this panel's verb        -> NAMED_HOLE
#:   unavailable   the verb failed, timed out, or was refused         -> whole-board refusal
#:   empty         the verb answered and legitimately has nothing     -> the panel's rowless card
#:   unsummarised  content exists, verdict absent (R-073)             -> the FINDING row
#:
#: Drawing any of the other three as a hole tells a reader they lack access they HOLD, which is
#: the one error on this surface that cannot be taken back.
_DISPOSITIONS: frozenset = frozenset(
    {"unentitled", "unavailable", "empty", "unsummarised"}
)

#: The subset a NAMED_HOLE may carry. A frozenset of one, deliberately: the next disposition to
#: be added must be a decision about THIS line rather than a value that arrives and is drawn.
_HOLE_DISPOSITIONS: frozenset = frozenset({"unentitled"})

#: ELICITATION's two levers: the wire `disposition` and the `status` that must agree with it.
#: Mirrors `iagent_pure.slot_disposition.STATUS_BY_DISPOSITION` (this engine does not import
#: iagent_pure); tests/test_elicitation_carries_both_levers.py asserts the two are equal.
_ELICITATION_STATUS_BY_DISPOSITION: Dict[str, str] = {
    "ask": "slot_elicitation", "abstain": "slot_abstain",
}

#: A REFUSAL IS A BODY WITH A REFUSAL ENVELOPE, NOT ZERO ROWS (architect ruling).
#: An engine that refuses answers `200 {refused: true, outcome, reason, ...}` with no rows. The
#: planning projector used to read that as "no rows" and degrade, so nothing rows-less reached
#: cortex. Now the selected component goes over with its payload list EMPTY and this envelope
#: under REFUSAL_FIELD. ONE definition: producer (`_refusal_envelope`) and seal both read it.
#: `refused`/`outcome`/`reason` are always present; the OPTIONAL keys travel only when the
#: producer supplied them (absent means silent, same as the passthroughs).
#: `message` is the producer's plain-language reason, drawn as the card's line; `reason` stays the code.
REFUSAL_FIELD = "refusal"
REFUSAL_ENVELOPE_REQUIRED: tuple = ("refused", "outcome", "reason")
REFUSAL_ENVELOPE_OPTIONAL: tuple = ("connector", "fn", "hazard_id", "gap", "message")


def _refusal_envelope(resp: Dict[str, Any]) -> Dict[str, Any]:
    env: Dict[str, Any] = {
        "refused": True,
        "outcome": str(resp.get("outcome") or "refused"),
        "reason": None if resp.get("reason") is None else str(resp.get("reason")),
    }
    for k in REFUSAL_ENVELOPE_OPTIONAL:
        if resp.get(k) is not None:
            env[k] = resp[k]
    return env


_FLAT_ARCHETYPES: Dict[str, tuple] = {
    # Fields read from cortex-ui/src/components/elicitation/Elicitation.contract.ts, not
    # invented here. `slot` (which declaration is missing) and `disposition` are required.
    # `disposition` is required because a card that lost the abstain/ask lever is drawn as a
    # question, even when it was an abstain. `status` travels so cortex's second lever is not
    # stripped by this row (cortex packet 2026-10-08, "elicitation status is dropped by its
    # own row").
    "ELICITATION": (
        ("slot", "disposition"),
        ("options", "option_source", "free_text_reason", "spoken", "found", "sub_query",
         "accepted_slots", "message", "truncated_from", "total_count",
         "verb_iri", "reason", "status"),
    ),
    # NAMED_HOLE, 2026-09-06. Fields read from
    # cortex-ui/src/components/registry/NamedHole.contract.ts, not invented here.
    #
    # IT BELONGS IN THIS TABLE AND NOT IN _PROJECTED_ARCHETYPES, for the same reason
    # ELICITATION does and the test above states: that projector requires a NON-EMPTY LIST
    # under its payload key, and a hole has no rows at all — it is four scalars. An entry
    # there would return None on every hole and degrade the card to KNOWLEDGE_DOCUMENT, which
    # is the exact failure both tables exist to prevent, arriving through the door built to
    # stop it.
    #
    # ONLY `disposition` IS REQUIRED, and the card refuses anything but `unentitled`: an
    # unavailable verb refuses the whole board and an empty result draws its own rowless card,
    # so drawing a hole for those would erase the distinction between three different answers.
    # THE OTHER THREE ARE OPTIONAL BY POLICY RATHER THAN BY OVERSIGHT — naming the panel, the
    # reason or the verb discloses that the panel exists and that this caller lacks it, which
    # in a compartmented context may be the protected fact. The producer decides per
    # classification by which of them it populates; the card renders what it is given and
    # derives nothing.
    "NAMED_HOLE": (
        ("disposition",),
        ("reason", "panel_label", "verb_iri"),
    ),
    # ILLUSTRATION and WORKFLOW_CASE, 2026-10-07. Fields read from
    # cortex-ui/src/archetypes/illustration/contract.ts and .../workflow-case/contract.ts, not
    # invented here. Each declares ONE required field, an object (`illustration`, `case`), and no
    # optional ones, so the optional tuples are empty on purpose: the object travels whole, and
    # its inner shape is the card's contract to check, not this table's.
    #
    # THIS TABLE, NOT _PROJECTED_ARCHETYPES, for NAMED_HOLE's reason: there is no list under a
    # payload key, so the list projector would return None on every one and the card would
    # degrade to KNOWLEDGE_DOCUMENT -- which is what they did until these rows existed.
    #
    # NO PRODUCER EMITS EITHER TODAY. Both contracts say so ("cortex-proposed; no producer route
    # serves this yet"). These rows are the path, not a claim that anything walks it.
    "ILLUSTRATION": (
        ("illustration",),
        (),
    ),
    "WORKFLOW_CASE": (
        ("case",),
        (),
    ),
}


def _project_flat_archetype(
    archetype: str, raw_data: Any, persona: str,
) -> Optional[Dict[str, Any]]:
    """Project an archetype whose payload is the envelope. Deterministic, no model call.

    Returns None when a REQUIRED field is missing, which is the only honest refusal available:
    a card that cannot say which slot it is asking about is not an ask. Optional fields travel
    only when present — an absent `options` is a menu-less ask and a meaningful state, not a
    gap to fill with an empty list.
    """
    spec = _FLAT_ARCHETYPES.get(archetype)
    if spec is None:
        return None
    required, optional = spec

    resp = _extract_agent_response(raw_data) or {}
    missing = [f for f in required if resp.get(f) in (None, "")]
    if missing:
        logger.warning(
            "render_ui: %s is missing required field(s) %s; refusing to draw a card that "
            "cannot say what it is asking for.", archetype, missing,
        )
        return None

    # THE VALUE, NOT ONLY THE PRESENCE — and THREE OUTCOMES NEED THREE MESSAGES.
    #
    # `cortex-ui-60` found the collapse on their side while adding `unsummarised`: two refusal
    # reasons were sharing one message, and the middle one is NOT A MISTAKE AT ALL —
    #
    #   absent         a required field was omitted           -> fix the producer
    #   NOT A HOLE     understood, another surface draws it    -> NOTHING IS WRONG
    #   unrecognised   means nothing to this vocabulary        -> fix the producer
    #
    # A correct routing decision reported in the words of a parse failure sends someone to fix
    # something that is not broken. So the middle case logs at INFO and names where the value
    # belongs, and only the outer two are warnings.
    if archetype == "NAMED_HOLE":
        disposition = str(resp.get("disposition") or "")
        if disposition not in _DISPOSITIONS:
            logger.warning(
                "render_ui: NAMED_HOLE carries disposition %r, which is not in the declared "
                "vocabulary %s; refusing. Fix the producer — an undeclared disposition cannot "
                "be routed to any surface.", disposition, sorted(_DISPOSITIONS),
            )
            return None
        if disposition not in _HOLE_DISPOSITIONS:
            logger.info(
                "render_ui: disposition %r is understood and does NOT draw a hole; another "
                "surface owns it. This is a routing decision, not a defect — nothing to fix.",
                disposition,
            )
            return None

    if archetype == "ELICITATION":
        disposition = str(resp.get("disposition") or "")
        expected = _ELICITATION_STATUS_BY_DISPOSITION.get(disposition)
        if expected is None:
            logger.warning(
                "render_ui: ELICITATION carries disposition %r, which is not in %s; refusing. "
                "Unrecognised; fix the producer.",
                disposition, sorted(_ELICITATION_STATUS_BY_DISPOSITION),
            )
            return None
        status = resp.get("status")
        if status not in (None, "") and status != expected:
            logger.warning(
                "render_ui: ELICITATION status %r disagrees with disposition %r (expected "
                "%r); refusing. The two levers disagree; fix the producer.",
                status, disposition, expected,
            )
            return None

    component: Dict[str, Any] = {
        "archetype": archetype,
        "source_persona": persona,
    }
    for field in required + optional:
        if field in resp:
            component[field] = resp[field]

    # ── THE RE-ROUTE FIELDS, FILLED FROM THE WRAPPER ONLY WHERE THE ENVELOPE IS SILENT ──
    #
    # THIS PRODUCER INHERITED THE FIELDS INSTEAD OF INJECTING THEM, and was correct only by
    # luck. Roll #5 (revision 153) measured the live docs asks: they come through HERE, not
    # through `_render_refusal_menu`, and they carried `sub_query` only because their one
    # upstream — `slot_disposition.py:619` — happens to set it. An envelope that carries
    # `options` and no phrase produces a card with a menu and nothing to re-route with, which
    # is the precise lot-3 defect, on a path the fix for lot 3 never touched. `cost_agent`'s
    # refusals carry `slot` and `available` and no `sub_query` at all; they reach a card
    # through the refusal menu today, and nothing but today's routing keeps them out of here.
    #
    # `setdefault`, SO THE ENVELOPE WINS. The producer that computed the ask knows more than
    # the wrapper does: where both carry a field the envelope's value stands, and the wrapper
    # only fills a hole. Scoped to ELICITATION because these two fields are declared on that
    # archetype and nowhere else — a NAMED_HOLE must not acquire an `accepted_slots`.
    #
    # `_reroute_fields` is defined below this function; the name resolves at call time.
    if archetype == "ELICITATION":
        for _field, _value in _reroute_fields(raw_data).items():
            component.setdefault(_field, _value)
    return component


_PROJECTED_ARCHETYPES: Dict[str, tuple] = {
    # `milestones` joined the passthrough on 2026-08-25, when mesh:ContributionSequence
    # bound to this archetype. WITHOUT IT the projector silently drops the markers and the
    # capability path renders as a plain schedule — the bars are all correct and the ANSWER
    # ("does this land before the plateau date?") is simply absent, which is the hardest
    # shape of failure to notice because nothing looks broken.
    "INTERVAL_TIMELINE": ("rows", ("group_kind", "scope_label", "milestones")),
    "PERIOD_SERIES": ("rows", ("scope_label", "value_unit")),
    # STEP_LADDER, 2026-09-06. Rows live under `steps` rather than `structured_data`, and the
    # passthrough is exactly what the card READS — nothing more. `lot` and `fiscal_year` are on
    # the producer envelope and are deliberately NOT carried: no consumer reads them, and a
    # field advertised to a renderer that never looks at it is the same defect as one a
    # renderer needs and never gets, pointing the other way.
    #
    # `sums` IS LOAD-BEARING AND MUST NOT BE DROPPED. It is the producer's report of the
    # reconciliation invariant, and the card refuses to draw on false — a build-up that does not
    # reconcile is something that should not have reached a renderer at all. Dropping it here
    # would leave the card unable to tell a checked walk from an unchecked one, and it would
    # draw a confident-looking table either way.
    # COMPETING_MEASURES, 2026-09-11. Rows are the methods; the PASSTHROUGH IS WHERE THE
    # FINDING LIVES. R-001 says pinning one estimate hides the divergence that IS the finding,
    # so `spread` and `spread_percent_of_bac` are not decoration — a card that receives three
    # figures and no spread renders three numbers the reader must subtract, which is the
    # failure the ruling names.
    #
    # `methods_compared` / `methods_answered` / `all_methods_answered` travel for the sibling
    # reason: an undefined method KEEPS ITS ROW, and without these the card cannot say that
    # three rows are not three answers. Dropping a row would turn a comparison of three into a
    # comparison of two without appearing to.
    #
    # These are ENVELOPE facts, not per-row ones — a per-row copy of an envelope fact is a
    # fact that can disagree with itself, and the card would have to choose a row to believe.
    # ⚠ WIDENED 2026-09-15, AND THE FOUR DAYS IT SAT WRONG ARE THE POINT. This tuple was
    # written the same day the archetype was, from the engine's summary keys — and the engine
    # emits the low/high pair under TWO names, saying beside them that `lowest_eac` is a
    # coined summary name with "no claim to stay" and the structural one "should be
    # preferred". This allowlist kept the one the contract does NOT read.
    #
    # Nothing was red. The engine emitted `lowest_value`, the contract declared it, and the
    # list between them dropped it — so binding the capability row without this edit would
    # have drawn a card with a blank high and low and every layer's own tests green.
    # `reference_value` is the same shape one step worse: declared by the contract and, until
    # today, emitted by nobody at all.
    #
    # THE DOMAIN-NAMED PAIR (`lowest_eac` / `highest_eac`) WAS RETIRED by the architect's ruling
    # of 2026-12-11: the engine no longer emits it and this tuple no longer carries it. Only the
    # structural pair above remains.
    # `verdict` STOPPED for this card by the same ruling, after its readers were checked: the card's
    # contract never reads it; its only draw was the generic disclosure of undeclared keys, the
    # surface the ruling cleans up. The engine still emits it for its other readers.
    # `data_provenance` ADDED 2026-11-23 (cortex, under the architect's 11-23 order 'show the source and
    # as-of on a finance answer'): an envelope field, carried only when the producer sends it.
    "COMPETING_MEASURES": ("rows", ("spread", "spread_percent_of_bac",
                                    "lowest_value", "highest_value", "reference_value",
                                    "methods_compared", "methods_answered",
                                    "all_methods_answered", "value_unit",
                                    "value_label", "scope_label", "data_provenance")),
    "STEP_LADDER": ("steps", ("price", "unit_price", "value_unit", "sums", "quantity", "rate_vintage", "scope_label")),
    "THRESHOLD_GRID": ("rows", ("value_label", "scope_label")),
    "MATRIX_GRID": ("rows", ("level_label", "scope_label", "as_of")),
    "DELTA_SET": ("effects", ("scope_label", "baseline_label", "headline")),
    # CANVAS_SEED is the odd one and deliberately so: its payload is a list of
    # ARTIFACT IDS (strings), not a list of row objects. cortex's recogniser —
    # canvasSeedFromArtifact in src/lib/canvasSeedFromAnswer.ts — declares the
    # shape and is the single edit point if it ever changes:
    #
    #     { archetype: "CANVAS_SEED", template_id?: string, canvas_type?: string,
    #       name?: string, artifact_ids: string[] }
    #
    # ORDER IS THE DECLARATION. Position 0 lands in the full-width anchor and
    # the client never sorts, so the projection must not reorder or dedupe.
    #
    # THE OPTIONAL FIELDS ARE CARRIERS, passthrough of what a producer actually wrote.
    # `template_id` now ARRIVES: cortex's canvasSeedFromArtifact prefers it and /canvas/seed
    # states it on a full success. `canvas_type` is the legacy spelling, still carried but not
    # sent. `name` has a real reader but no producer fact (the phrase path has no spoken name,
    # and defaulting one here would invent it).
    "CANVAS_SEED": ("artifact_ids", ("template_id", "canvas_type", "name")),
    # Landed by Lane 1 the same night as this build (SHORTFALL_GRID — "funding
    # gap needs three quantities, not two"). It is the binding for
    # mesh:FundingGapSet, whose absence made "where is funding short by
    # initiative" fall through to KNOWLEDGE_DOCUMENT and answer
    # "No content available." Picked up here because the arm is mechanical
    # once the contract exists.
    # `data_provenance` ADDED 2026-11-23 (cortex, under the architect's 11-23 order 'show the source and
    # as-of on a finance answer'): an envelope field, carried only when the producer sends it.
    "SHORTFALL_GRID": ("rows", ("value_label", "value_unit", "scope_label", "verdict", "data_provenance")),

    # ── ENGINE F (FINANCE), ADR-0045. Added 2026-09-02, MEASURED FIRST. ────────────────
    #
    # These three were minted, declared in the ontology, admitted by capability_admission,
    # bound in PRESENTATION_CAPABILITIES and registered in cortex's menu — and then fell
    # through to legacy BAML DesignUI, because NOTHING PROJECTED THEM. The selector chose
    # correctly every time; there was simply no renderer on the other side:
    #
    #   render_ui: no hardened renderer for archetype=FORECAST_MEASURE;
    #              falling back to legacy DesignUI.
    #
    # ⛔ AND THE FALLBACK IS A RULING VIOLATION, not a cosmetic miss. fin:ForecastMeasure's
    # own rdfs:comment says "DETERMINISTIC BY REQUIREMENT — a forecast must not be routed
    # through a generative renderer", and ADR-0045's amendment rejected ASSET_STATE_METRIC
    # for exactly that reason. Measured 2026-09-02: an EAC of $14,152,380.95 went through
    # DesignUI and came back as a CHART_WIDGET of label/value pairs. The number survived
    # the trip, which is the problem — nothing looked broken.
    #
    # Projected rather than hardened-rendered because the payloads are already row-shaped
    # and the passthrough fields match cortex's declared contracts exactly. VARIANCE_TREE
    # is RECURSIVE — rows[0] carries a nested `contributors` — and rows pass through
    # VERBATIM here, so the nesting survives, which is what ADR-0045 required when it
    # ruled the verb returns the tree and refused flattening.
    # `data_provenance` ADDED 2026-11-23 (cortex, under the architect's 11-23 order 'show the source and
    # as-of on a finance answer'): an envelope field, carried only when the producer sends it.
    "VARIANCE_TREE": ("rows", ("value_label", "value_unit", "scope_label", "verdict", "data_provenance")),
    # `threshold` and `threshold_defaulted` ADDED 2026-09-19, and this is the THIRD time this
    # tuple has silently dropped a field the producer emitted correctly — see the `reference` and
    # `verdict` note below, which describes the identical mechanism. cost_agent/measures.py:788-789
    # puts both at the top level of the cost_supplier_concentration payload, under the comment "THE
    # BOUND TRAVELS WITH THE VERDICT, always, and says whether the caller chose it". The projector
    # carries the payload key plus the fields declared here and NOTHING ELSE, so the bound never
    # reached the card: lot 4 could show which rows were above the threshold and not the threshold
    # itself. Measured by cortex against the running fleet, not inferred.
    #
    # `suppliers_above_threshold` is DELIBERATELY NOT HERE. It is a count the card derives from the
    # rows it already has, and adding it would put two sources of the same fact on the wire — the
    # kind of pair that goes out of agreement silently. The bound is a DECLARATION the card cannot
    # reconstruct; the count is not.
    # `method` ADDED 2026-09-24 — the FOURTH field this tuple would otherwise have dropped, by
    # the mechanism the notes above describe. The four cost producers put a `method` block at the
    # ENVELOPE level (formula, inputs by name with values, the bound and whether it was defaulted,
    # producer sha), and cortex's `CardExportButton` already reads `method` off the component
    # first and the `rendered_output` envelope second. Without this entry the component never
    # carries it and the export renders "method not supplied" about four producers that supply
    # one — green on both sides and blank on the card.
    # `data_provenance` ADDED 2026-11-23 (cortex, under the architect's 11-23 order 'show the source and
    # as-of on a finance answer'): an envelope field, carried only when the producer sends it.
    # `explanations`, `explanations_withheld`, `limits`, `drill_unavailable` ADDED 2026-12-02 (the architect's order via Chris: the drill and the suggested sentence reach
    # cortex). cortex-ui's packet asked for the two explanation keys here; fin's parity table named `limits` and `drill_unavailable` missing from the projector. Envelope fields, carried only when the producer sends them.
    "CONTRIBUTION_RANKING": ("rows",
                            ("value_label", "value_unit", "scope_label", "verdict",
                             "threshold", "threshold_defaulted", "method", "data_provenance",
                             "explanations", "explanations_withheld", "limits", "drill_unavailable")),
    # `data_provenance` ADDED 2026-11-23 (cortex, under the architect's 11-23 order 'show the source and
    # as-of on a finance answer'): an envelope field, carried only when the producer sends it.
    "FORECAST_MEASURE": ("rows", ("value_unit", "scope_label", "verdict", "data_provenance")),
    # MULTI_SERIES (ADR-0045 follow-on, 2026-09-02). `series` is in the PASSTHROUGH and the
    # archetype REQUIRES it — the projector carries only what the producer supplied, so a verb
    # that forgets to declare its series produces a card that refuses by name rather than one
    # that plots whatever numbers it can find.
    # `verdict` ADDED TO THREE MORE ARCHETYPES 2026-09-15, and the 2026-09-03 note below is
    # exactly why it was needed again. Three finance verbs gained a VERDICT entry to retire the
    # brief's "reported (see artifact)" fallback, and the seal caught the same silent drop one
    # archetype along: the BRIEF reads the payload directly and got the line, while every CARD
    # was handed a payload with the field removed. **The same addition, visible on one wire and
    # silent on the other**, which is the contrast the note already describes.
    #
    # `reference` and `verdict` ADDED 2026-09-03, and their absence is the reason this comment
    # is long. THE ENGINE EMITTED BOTH CORRECTLY THE WHOLE TIME — verified at its own wire:
    # /measure/fin_performance_indices returns them at the top level. THIS ALLOWLIST DROPPED
    # THEM, because the projector carries the payload key plus these declared fields and
    # NOTHING ELSE, and this tuple was written before either field existed.
    #
    # `favourable` survived the same trip and that contrast is the diagnosis: it rides inside
    # `rows`, which pass through VERBATIM, so a row-level addition needs no declaration here
    # and an ENVELOPE-level one needs exactly this edit. Two additions in one commit, one
    # visible and one silent, and nothing reported the difference.
    #
    # The reporting lane read it as a producer bug — "report says emitted, wire says absent" —
    # and it was, at the wire that matters to a card. Both wires were telling the truth about
    # different hops.
    #
    # `data_provenance` ADDED 2026-11-08 (the architect, via Chris: it "arrives whole: dataset
    # URN, as-of, ticket id"). It is an ENVELOPE field, so it rides only by being named here. A
    # producer that does not send it (cost, safety) is unchanged: an absent key is not carried.
    # Sealed by tests/finance/test_provenance_arrives_whole.py.
    # `limits`, `drill_unavailable` ADDED 2026-12-02 (the architect's order via Chris: the drill and the suggested sentence reach
    # cortex). fin's parity table named them missing from the projector; series points open to rows. Envelope fields, carried only when the producer sends them.
    "MULTI_SERIES": ("rows", ("series", "reference", "verdict", "value_label", "scope_label",
                              "data_provenance", "limits", "drill_unavailable")),

    # ── SOURCE_LEDGER (lane 32, 2026-09-19). Runbook site 2. ──────────────────────────────
    #
    # The passthrough is ONE field and that is not an oversight: cortex's
    # `SOURCE_LEDGER_CONTRACT.fields` declares exactly `rows` (required) and `summary`
    # (optional string), and the site-4 row in capabilities.py declares the same pair. Read
    # from the contract rather than chosen — the seal in
    # tests/graph_host/test_the_projector_carries_the_ledger.py derives this tuple from
    # cortex-ui's own file when the sibling repo is on disk, so widening the contract without
    # widening this line is a red rather than a blank field.
    #
    # `summary` is ENVELOPE-level, which is the whole reason it needs declaring here. Rows pass
    # through verbatim, so a row-level addition needs no edit; an envelope-level one needs
    # exactly this line. That seam has silently dropped envelope fields on this table three
    # times (`reference`/`verdict` 2026-09-03, the EAC low/high pair 2026-09-15, and W4-2's
    # bound 2026-09-19), and each time every layer's own tests stayed green.
    #
    # ⛔ WHAT IS DELIBERATELY NOT CARRIED, because for this archetype one of them is a
    #    CREDENTIAL and the omission has to be a decision rather than an accident:
    #
    #   identity  the graph threads the INITIATOR'S BEARER TOKEN through state and returns it.
    #             MEASURED 2026-09-19 against the rolled fleet: the live NP-MERIDIAN response
    #             carries a real JWT at `identity.authorization`. This projector builds the
    #             component from scratch and copies only the fields named above, so the token
    #             cannot reach a browser today — and the seal asserts that, because the way it
    #             WOULD reach one is somebody widening this tuple in good faith.
    #   holes     a PROJECTION of rows (filter on the hole dispositions). A card reading both
    #             would hold one fact in two places, and the derived copy is the one that goes
    #             on passing after someone edits the source. capabilities.py's site-4 row
    #             excludes it for the same reason, in the same words.
    #   findings  the pre-rows accumulation. `rows` supersedes it; carrying both is the same
    #             two-copies defect pointing the other way.
    #   program_id  nothing in the contract reads it. A field advertised to a renderer that
    #             never looks at it is the same defect as one a renderer needs and never gets.
    #
    # TWO PRODUCING CONTEXTS, and this row is blind to both by construction (ADR-0055's third
    # amendment): `fin_program_brief` is `refusal: named-hole` and reaches all five
    # dispositions, `cost_lot_costing_review` is `refusal: fail` and reaches three, because a
    # refused inner call RAISES there and the two hole terms are unreachable BY CONTRACT.
    # Nothing here may key on which dispositions are present.
    "SOURCE_LEDGER": ("rows", ("summary",)),

    # ── INSTANCES_BY_PROPERTY (Lane 1, roll #23, 2026-10-08). Runbook site 2. ─────────────
    #
    # Bound for `mesh:NoticePartSet` ("which parts does PCN26-184 affect"). Before this line
    # the archetype had NO server path at all: it sat in the projector seal's "hardened" set,
    # but no BAML renderer serves it either, so the only INSTANCES_BY_PROPERTY a card ever drew
    # was one a gateway feeder hand-built. A verb bound to it degraded to KNOWLEDGE_DOCUMENT
    # and drew its own JSON in a code block (rev 181, measured).
    #
    # THE PASSTHROUGH IS THE VIEW'S DESTRUCTURE, read from cortex-ui's InstancesByPropertyView
    # (`{ title, columns, rows, target, row_identity, state_vocabulary }`) and types.ts, not
    # chosen. `columns` is required by the view (it maps over it), so a producer that omits it
    # is a card that throws. The producer's conformance case is
    # tests/test_notice_parts_renders_as_instances_by_property.py.
    #
    # `group_by` (mesh:WhereUsedSet, ADR-0065 section 4): the column key the rows group by,
    # named by the producer so the card never guesses one. Envelope-level, so it is carried
    # only because it is declared here (tests/finance/test_the_wire_carries_what_the_engine_declares.py).
    #
    # `absent_reason` ({column key: short phrase}): envelope-level, served so cortex draws the
    # producer's words in a null cell instead of "-". Ruled by Chris 11-19; never a 0.
    #
    # `data_provenance` (2026-11-25): the two fin lookups (fin:FiscalCalendarPeriods,
    # fin:HierarchyChildren) read a declared asset as the caller, and the card must say which one
    # (ADR-0065:133; tests/finance/test_provenance_arrives_whole.py). Verbatim, like the series
    # archetypes'. A producer that sends none carries none.
    #
    # `selection` (variance candidates): the declaration the ranking was made under, verbatim, so the
    # card states which selection it shows; the engine ranks and never chooses.
    "INSTANCES_BY_PROPERTY": ("rows", ("title", "target", "columns", "row_identity",
                                       "state_vocabulary", "group_by", "absent_reason",
                                       "data_provenance", "selection")),

    # ── FLOW_DECOMPOSITION (Lane 1; held from 0.4.81, opened 2026-11-23). Runbook site 2. ──
    #
    # Bound for a dataset-kind measure row (#255): `rows` is the edge table, root edge first,
    # passed through verbatim. Cortex proposed the tuple and Chris accepted it (2026-11-05:
    # "Projector row accepted as proposed"). It was ruled for 0.4.80 and missed that cut; it
    # was held until a menu carried the shape (#513: each dataset row declares its own `menu:`).
    #
    # `render` travels WHOLE because `unit` and `other_label` live only inside it; the card
    # reads `render.value_label` first and the top-level `value_label` only as a fallback.
    # `data_provenance` IS carried. It was not in the accepted three-field tuple, but the 11-08
    # ruling (it "arrives whole: dataset URN, as-of, ticket id") answered cortex's 11-06 question
    # for every served table, as MULTI_SERIES above already carries it; cortex's row reads it.
    # `walk` IS carried (ruled 2026-11-24, R3): a minus or compare row's start and end totals,
    # `{start, end}` each `{label, value, value_exact}`. A column row sends none, and the loop below
    # carries a passthrough key only when the producer supplied it, so a column card is unchanged.
    # The seal is tests/finance/test_the_flow_table_reaches_the_card.py.
    # `limits`, `drill_unavailable` ADDED 2026-12-02 (the architect's order via Chris: the drill and the suggested sentence reach
    # cortex). fin's parity table named them missing from the flow projector. Envelope fields, carried only when the producer sends them.
    "FLOW_DECOMPOSITION": ("rows", ("value_label", "render", "verdict", "data_provenance", "walk",
                            "limits", "drill_unavailable")),

    # ── WATERFALL (Lane 1; the architect's order, via Chris, 2026-11-26). Runbook site 2. ──
    #
    # The walk over a flow decomposition's level-1 edges. #553 admitted the archetype and declared
    # `mesh:Waterfall` but left this row out, so a WATERFALL answer degraded to KNOWLEDGE_DOCUMENT
    # and cortex's Waterfall card never received its fields. The passthrough is cortex-ui's
    # `WATERFALL_ENVELOPE_FIELDS` (src/archetypes/waterfall/contract.ts), in its order. `walk` is
    # REQUIRED by that contract (a missing walk is the card's `walk_missing` refusal), but it is
    # carried here like every passthrough key: only when the producer supplied it. The card draws
    # the refusal; the projector does not invent a walk. The seal is
    # tests/finance/test_the_waterfall_reaches_the_card.py.
    # `limits`, `drill_unavailable` ADDED 2026-12-02 (the architect's order via Chris: the drill and the suggested sentence reach
    # cortex). fin's parity table named them missing from the flow projector; a walk total opens to rows. Envelope fields, carried only when the producer sends them.
    "WATERFALL": ("rows", ("walk", "value_label", "render", "verdict", "data_provenance",
                          "limits", "drill_unavailable")),
}


#: THE TAG RULING 1 CREATED, and the vocabulary is THE SDK'S rather than a new one. A key in a
#: `_PROJECTED_ARCHETYPES` passthrough that is COMPLETENESS-BEARING names which field of
#: `iagent_mesh.enumeration.EnumerateInstancesResponse` it stands in for, so this fleet has one
#: vocabulary for the fact instead of two:
#:
#:   total_available  a count of the PRODUCER'S set. Not re-derivable from the rows that arrive,
#:                    because a truncated payload reproduces every derivation over itself and
#:                    agrees with whatever survived.
#:   completeness     the tri-state claim proper. Per ruling 6 it is ABSENT when the producer did
#:                    not evaluate it -- never `None`, and never inferred from a count.
#:
#: THE SDK SAYS THE SAME THING FIRST, and this tag is deliberately a restatement of it rather
#: than a second opinion: `enumeration.py:57-59` names inferring completeness from
#: `len(instances) < limit` as the defect, and `:199-202` says the field is a three-value
#: `Literal` and not a boolean precisely so "the provider said complete" stays distinguishable
#: from "the provider never said".
#:
#: WHY A TAG AND NOT A LIST OF NAMES. cortex's parity seal pinned these three BY NAME
#: (`projectedTupleParity.test.ts:423`, "The three completeness-bearing counts travel, BY NAME"),
#: so a FOURTH completeness count was invisible to it. That is the per-member-predicate defect
#: this fleet has now met three times, and it is what a floor by name always is: it covers
#: exactly the names in it. A tag makes the POPULATION derivable, so the count of
#: completeness-bearing keys comes from the tags rather than from a floor someone must remember
#: to widen.
#:
#: `methods_answered` EARNS ITS PLACE FOR A REASON THE COMMENT ABOVE NEVER STATED, and the reason
#: is checkable rather than argued. The producer derives it as
#: `len([Decimal(r["eac_exact"]) for r in rows if r.get("eac_exact") is not None])`
#: (`finance_agent/measures.py:79`, used at `:90`) -- and `eac_exact` IS NOT IN THE CARD'S ROW
#: CONTRACT. The discriminating field is withheld from the row, so the card cannot run the
#: producer's predicate over the rows it holds, truncated or not. Were it derivable it would be
#: the `suppliers_above_threshold` shape and would have to be WITHHELD. So the day `eac_exact`
#: joins `CompetingMeasures.contract.ts` this tag becomes wrong; the seal asserts that absence,
#: so the change cannot pass quietly.
#:
#: RULING 2's EXEMPTION IS KEYED ON THE OBSTACLE, NOT ON A VERSION. These keys keep their
#: engine-specific names -- rather than migrating to the SDK's `completeness`/`total_available`
#: -- for exactly as long as those fields are UNAVAILABLE on this envelope surface. Measured,
#: not assumed: both names exist at SDK 0.9.3, on `EnumerateInstancesResponse` and on no other
#: type, in neither the Python nor the TS surface, and nowhere in `cortex-ui/src`; and this
#: module imports only `iagent_mesh.transport_auth`, so the projected envelope is a plain dict
#: with no field to migrate TO. "Until v0.9.4 lands" was this trigger's first form and was
#: withdrawn: a version number is a NAME, 0.9.4 can land carrying nothing relevant, and an
#: exemption keyed on a name excuses whatever is given that name. The seal asserts the premise
#: itself, so the exemption reds the day a completeness field becomes available envelope-side.
_COMPLETENESS_BEARING: Dict[str, str] = {
    "methods_compared": "total_available",
    "methods_answered": "total_available",
    "all_methods_answered": "completeness",
}


def _project_planning_archetype(
    archetype: str,
    raw_data: Any,
    persona: str,
    subject_concept: Optional[str],
) -> Optional[Dict[str, Any]]:
    """Project Engine P rows into a planning archetype's declared shape.

    Returns None when the payload carries no rows -- the caller then degrades,
    because an EMPTY planning card is a refusal, not an answer (the
    IntervalTimeline contract says so explicitly: "A schedule with no rows is a
    refusal, not an empty answer -- a plan with nothing in it is a broken scope
    filter").

    Rows pass through VERBATIM. Every field the contract declares beyond `rows`
    is carried only if the producer supplied it; nothing is defaulted, inferred
    or invented, because each of those is a named prohibition in the contracts.
    """
    spec = _PROJECTED_ARCHETYPES.get(archetype)
    if spec is None:
        return None
    payload_key, passthrough = spec

    resp = _extract_agent_response(raw_data) or {}
    # LOOK FOR THE ARCHETYPE'S OWN KEY FIRST. Measure verbs answer under
    # `structured_data`; an ORCHESTRATION answers under its own name — the seed
    # returns {"artifact_ids": [...]} at the top level, and looking only for
    # structured_data would read that as an empty answer and degrade a
    # perfectly good seed into "nothing to draw".
    rows = resp.get(payload_key)
    if rows is None:
        rows = resp.get("structured_data")
    if rows is None:
        rows = resp.get("rows")
    if isinstance(rows, dict):
        # Some producers wrap rows beside their framing fields.
        for k in (payload_key, "rows", "structured_data"):
            if isinstance(rows.get(k), list):
                resp = {**resp, **rows}
                rows = rows[k]
                break
    # A REFUSED BODY (`refused is True`, identity -- as the ELICITATION arm) is not "no rows":
    # it keeps the card with an EMPTY ARRAY and the envelope. A non-refused empty body still
    # returns None below -- an empty planning card is a refusal of the scope.
    refused = resp.get("refused") is True
    if refused and (rows is None or rows == []):
        rows = []
    elif not isinstance(rows, list) or not rows:
        return None

    # ROWS GO OVER AS AN ARRAY, NOT A JSON STRING.
    #
    # Every planning contract declares `encoding: "array", parsesTo:
    # "array-of-objects"`. CHART_WIDGET is the ONE EXCEPTION — its contract says
    # of chart_data: "NOT an array. A STRING containing JSON that parses to an
    # array of objects... the single most surprising fact in the whole
    # contract." That warning exists precisely so nobody generalises from it.
    #
    # The first version of this arm did generalise from it, and shipped
    # json.dumps(rows). The component then hit `!Array.isArray(rows)` in
    # validateIntervalTimeline and drew its contract refusal — "nothing to draw
    # / no scheduled work in scope" — over fourteen perfectly good rows. The
    # component was right and the payload was wrong: a schedule with no rows IS
    # a refusal, and a JSON string is, to that check, no rows.
    component: Dict[str, Any] = {
        "archetype": archetype,
        "source_persona": persona,
        "subject_concept": subject_concept,
        payload_key: rows,
    }
    for field in passthrough:
        val = resp.get(field)
        if val is None and rows and isinstance(rows[0], dict):
            # `group_kind` rides the ROWS for the timeline (the verb stamps it
            # per row); the contract says it is stated, never inferred, so we
            # only lift a value the producer actually wrote.
            val = rows[0].get(field)
        if val is not None:
            component[field] = val

    # THE FRESHNESS PAIR, CARRIED FOR EVERY ARCHETYPE — deliberately not a per-archetype
    # passthrough entry. `state_ref`/`state_version` are properties of the EVALUATION, not of
    # any one card's shape, so putting them in the per-archetype lists would mean remembering
    # to add them five times and forgetting once. That is the exact mistake this morning's
    # producer seal was written to stop, twelve hours ago.
    #
    # `SemanticInterpreter.tsx` has been reading `comp.state_version` and handing it to six
    # components this whole time. It was `undefined` for every planning card, because the
    # producer emitted it on the envelope and this function never carried it across. Same
    # seam that swallowed the axis keys today.
    #
    # `is not None`, NEVER a truthiness test. Baseline's version is legitimately `0`, and
    # `if val:` would drop it — every baseline card would report no version at all while
    # scenario cards worked, which reads as "the feature is broken for some cards" rather
    # than as the one-character bug it is.
    for field in ("state_ref", "state_version"):
        val = resp.get(field)
        if val is not None:
            component[field] = val

    if refused and not rows:
        component[REFUSAL_FIELD] = _refusal_envelope(resp)

    return component


async def _render_archetype_hardened(
    archetype: str,
    str_raw_data: str,
    persona: str,
    raw_data: Any = None,
    no_model: bool = False,
) -> Tuple[Optional[Dict[str, Any]], bool]:
    """Dispatch to the right RenderAs* BAML function for the chosen
    archetype. Returns (components_dict, handled). handled=False means
    no hardened function exists for this archetype and the caller
    should fall back to legacy DesignUI.

    For CHART_WIDGET, the chart_data field is conformed
    deterministically AFTER the BAML call (overrides whatever keys the
    LLM produced with the widget's required ``{name, value}`` shape).
    The LLM is still responsible for chart_type inference and
    sql_query pass-through — what it can't be trusted to do reliably
    is rename keys to match a hardcoded React contract.
    """
    # A renderer FAILURE takes the same path as a renderer ABSENCE:
    # `handled=False` -> the caller degrades to legacy DesignUI.
    #
    # WHY THIS TRY/EXCEPT EXISTS. "hardened" in this function's name means
    # SHAPE-hardened (the CHART_WIDGET key conformance below), not
    # FAILURE-hardened. Without this guard any exception from the BAML
    # call propagates out of /render_ui as a 500, the supervisor's
    # generate_ui_payload does raise_for_status(), the Dagster step FAILS,
    # and the user gets a BLANK CARD -- even though the answer was already
    # fully computed by the specialist. Observed live (work 2026-07-20): a
    # lineage answer was retrieved correctly, then RenderAsTopology hit a
    # 60s LLM timeout (408 from the gateway) and destroyed the completed
    # answer on the way out.
    #
    # The presentation layer is COSMETIC. It must never be able to lose a
    # computed answer. Degrading to a plainer rendering is always better
    # than returning nothing, so every failure mode here -- timeout,
    # gateway 5xx, parse/validation error -- degrades instead of raising.
    #
    # Deliberately NOT retried here: the archetype renderers are large
    # structured generations, so a retry doubles worst-case latency before
    # the user sees anything, and the fallback is both faster and
    # guaranteed to produce output. A repeated warning here is the signal
    # that the renderer's timeout budget is too tight for this archetype.
    # ADR-0030 rule 2: intercept a deterministic (edgeless) LineageTopology
    # BEFORE the graph renderer runs. Keyed on the outcome discriminant, this
    # never reaches RenderAsTopology — so the model can't invent edges from an
    # edgeless payload and the oversized-prompt timeout can't fire. A genuine
    # graph (no discriminant, or real edges) falls through to the renderer.
    if archetype == "PROCESS_TOPOLOGY":
        degraded = _degrade_edgeless_topology_to_document(raw_data, persona)
        if degraded is not None:
            return degraded, True

    # PLANNING ARCHETYPES ARE PROJECTED, NOT GENERATED. Before any model call:
    # these five have structured rows and contracts that forbid interpretation,
    # so a deterministic projection is both correct and the only way the card
    # renders the same way twice. See _project_planning_archetype.
    # FLAT FIRST — an archetype whose payload IS the envelope has no list to check, and the
    # planning projector's emptiness test would reject it before it was ever tried.
    if archetype in _FLAT_ARCHETYPES:
        flat = _project_flat_archetype(archetype, raw_data, persona)
        if flat is not None:
            return {"components": [flat]}, True
        logger.warning(
            "render_ui: %s carried none of its required fields; degrading.", archetype,
        )
        return None, False

    if archetype in _PROJECTED_ARCHETYPES:
        projected = _project_planning_archetype(
            archetype, raw_data, persona, subject_concept=None,
        )
        if projected is not None:
            # WRAP IT. Every other return from this function hands back
            # {"components": [...]} — the DashboardUI envelope the projection
            # writer and the client both read. Returning the bare component
            # here shipped `{rows, archetype, group_kind, ...}` into
            # rendered_output, so `rendered_output?.components` was undefined,
            # `components` became [], `hasRendered` went false, and StageCard
            # drew its honest empty summary over a payload that was completely
            # correct. The selector had chosen INTERVAL_TIMELINE, the rows were
            # verbatim and intact — the ENVELOPE was lost, not the content.
            # Caught 2026-08-25 by comparing a working artifact's top-level
            # keys (`components`) against a failing one's (`rows, archetype,
            # group_kind, ...`).
            return {"components": [projected]}, True
        logger.warning(
            "render_ui: %s carried no rows; degrading. An empty planning card "
            "is a refusal, not an answer.", archetype,
        )
        return None, False

    _m = _model_client(no_model)
    try:
        if archetype == "PROCESS_TOPOLOGY":
            ui = await _m.RenderAsTopology(str_raw_data, persona)
        elif archetype == "HAZARD_DECLARATION":
            ui = await _m.RenderAsHazard(str_raw_data, persona)
        elif archetype == "ASSET_STATE_METRIC":
            ui = await _m.RenderAsMetric(str_raw_data, persona)
        elif archetype == "CHART_WIDGET":
            ui = await _m.RenderAsChart(str_raw_data, persona)
        else:
            return None, False
    except PromptOverCeiling:
        raise  # DesignUI's prompt holds the same answer, so it would be refused too
    except NoModelRefused:
        raise  # a `no_model` render never degrades to DesignUI: the caller answers the refusal
    except Exception as exc:  # noqa: BLE001 - cosmetic layer, never fatal
        logger.warning(
            "render_ui: hardened renderer for archetype=%s FAILED "
            "(%s: %s). Degrading to legacy DesignUI so the already-computed "
            "answer still reaches the user. If this repeats for the same "
            "archetype, the renderer's LLM timeout budget is too tight for "
            "the payload size -- raise it rather than letting every such "
            "query fall back.",
            archetype, type(exc).__name__, exc,
        )
        return None, False

    component = ui.model_dump()

    # Deterministic shape conformance for CHART_WIDGET. The widget's
    # required keys (``name`` / ``value``) are hardcoded in
    # ChartWidget.tsx's dataKey props; this normalization lives at
    # the source-of-truth boundary the LLM cannot drift from.
    #
    # We normalize the BAML-emitted ``chart_data`` (which the LLM
    # already extracted from the wrapped supervisor payload into a
    # list of records) — NOT the raw_data the caller passed in. The
    # raw_data may be the supervisor's full ``results`` list (one
    # entry per subtask, ``expert_response`` nested), and the
    # normalizer can't find chart-shaped data inside that wrapper.
    # The LLM does the extraction; we conform the keys.
    if archetype == "CHART_WIDGET":
        baml_chart_data = component.get("chart_data")
        # UNRENDERABLE IS NOT THE SAME AS EMPTY, and only one of them had a branch.
        # `chart_data_is_empty` catches `[]` — the query returned nothing. It does NOT
        # catch a payload with rows the widget cannot draw: CAGE codes are identifiers,
        # so `[{"name":"cage","value":"00000"}]` is non-empty AND has no measure. The
        # normalizer declines it (returns None), the empty-check says "not empty", no
        # fallback fires, and a CORRECT ANSWER sitting in the payload is discarded while
        # the UI shows "CHART DATA NOT RENDERABLE". Witnessed at work 2026-08-15: the
        # data path worked end to end and the presentation layer threw the values away.
        #
        # So both conditions route to the same honest degradation below — the rule this
        # system runs on everywhere else, which was simply missing a branch.
        # SLICE 2c: VALIDATE against the component's published contract; never COERCE.
        # The normalizer reshaped chart_data into {name, value} because the widget was
        # believed to hardcode those dataKeys. It infers them, so the coercion was
        # information-destroying -- multi-series and scatter payloads were flattened
        # before they arrived, and nothing failed, which is why it went unnoticed.
        # The question is no longer "can I reshape this?" (whose "no" discarded payloads
        # the COMPONENT could draw -- witnessed at work 2026-08-15) but "does this satisfy
        # the contract the component published?". chart_data is passed through untouched.
        chart_unrenderable = False
        _refusal = _validate_chart_payload(
            baml_chart_data, component.get("chart_type")
        )
        if _refusal is not None:
            chart_unrenderable = True
            logger.info(
                "render_ui: CHART_WIDGET payload does not satisfy the contract "
                "(%s) -> honest fallback rather than an undrawable widget",
                _refusal,
            )

        # HONEST FALLBACK (structural, not inference). When the chart came back
        # with NO renderable rows (the query produced nothing, or the SQL errored
        # and the agent recovered) AND the agent already wrote an honest text
        # answer, render THAT text as a KNOWLEDGE_DOCUMENT — so the honesty the
        # pipeline already computed reaches the user, instead of an empty widget
        # that reads as a malfunction ("CHART DATA NOT RENDERABLE"). Keyed on the
        # payload's SHAPE (empty chart_data + a present final_answer/summary),
        # never an LLM "does this look like a refusal". _render_document_
        # deterministic carries the agent's `summary` VERBATIM and drops the
        # failed sql_query — so the failure-path payload is coherent (it doesn't
        # ship a failed query as if it had executed).
        # "no rows" is now one of the contract's refusal reasons, so the separate
        # empty-check is subsumed by the validation above.
        if chart_unrenderable:
            honest_text = _honest_text_from_response(_extract_agent_response(raw_data))
            if honest_text:
                logger.info(
                    "render_ui: CHART_WIDGET empty + agent text present -> "
                    "KNOWLEDGE_DOCUMENT honest fallback (subject=%s)",
                    component.get("subject_concept"),
                )
                return (
                    {
                        "components": [
                            {
                                "archetype": "KNOWLEDGE_DOCUMENT",
                                "source_persona": persona,
                                "subject_concept": component.get("subject_concept"),
                                # DA's final_answer VERBATIM (synthesis-is-theater —
                                # the honest text exists; render it, don't re-derive).
                                # No sql_query -> the failure-path payload is coherent.
                                "markdown_content": honest_text,
                            }
                        ]
                    },
                    True,
                )

    return {"components": [component]}, True


def _as_options(values: "list") -> "list[Dict[str, Any]]":
    """`[v]` or `[{value,label}]` -> the card's option shape. A producer may send either."""
    return [
        v if isinstance(v, dict) else {"value": str(v), "label": str(v)}
        for v in values
    ]


def _reroute_fields(raw_data: Any) -> Dict[str, Any]:
    """The two fields an option-bearing ELICITATION needs to be ANSWERABLE, and no others.

    A menu whose options cannot be turned back into a routed request is a menu that renders
    and then dead-ends. `answer_ask` (src/iagent_pure/slot_disposition.py) reconstructs the
    re-route from the CARD:

        slot     = card["slot"]                       # already emitted
        accepted = card["accepted_slots"]             # and this
        return Reroute(BIND, {**accepted, slot: value})

    `sub_query` is the phrase as asked, for the free-text arm and for a surface that must show
    which question the menu belongs to. It rides on the supervisor's WRAPPER rather than in the
    refusal payload, because an engine refusing a verb was never handed the phrase.

    ⛔ `accepted_slots` IS OMITTED WHEN IT IS NOT ON THE WIRE, AND THAT IS DELIBERATE — IT MUST
    NOT BE DEFAULTED TO `{}`.

    ⚠️ THE SCOPE OF THAT CLAIM IS THE **WRAPPER**, WHICH IS THE ONLY THING THIS FUNCTION READS.
    Corrected 2026-09-27 (roll #5): the 2026-09-26 measurement below is a claim about the
    supervisor wrapper, and was read for a while as a claim about the wire. It is not one.

        the WRAPPER   gateway.py's `_results`, dynamic_supervisor.py's POST body
                      -> `sub_query`, and NO `accepted_slots`          <- what `_wrapper_field`
                                                                          sees; the gap is HERE
        the ENVELOPE  src/iagent_pure/slot_disposition.py:634
                      `"accepted_slots": dict(accepted or {})`         -> ALWAYS present

    So `accepted_slots` IS on the wire, inside `expert_response`, on every ask that engine builds
    — and `_project_flat_archetype` reads the envelope, so the live ELICITATION cards carry it.
    A `{}` arriving from :634 is the INFORMED report of a producer that holds `accepted` as a
    parameter and is saying nothing was bound yet, which is true on a first ask. The `{}` this
    docstring forbids is the UNINFORMED one — a default invented by a producer that cannot know.
    The rule is about a producer's KNOWLEDGE, not about the value.

    Neither caller of `/render_ui` sends it in the WRAPPER today (measured 2026-09-26:
    gateway.py's `_results` wrapper and dynamic_supervisor.py's POST body both carry `sub_query`
    and NOT `accepted_slots`; the accepted set exists in `direct_dispatch` only as a Dagster
    materialization). Emitting `{}` to satisfy a schema would be strictly worse than omitting
    it, and this is the one place that can be said: `answer_ask` does `{**accepted, slot: value}`,
    so an empty dict does not mean "no slots were bound" — it re-routes having DROPPED every
    slot the first turn got right, with no error anywhere, which is precisely the failure
    `slot_disposition`'s own docstring says the field exists to prevent ("a re-route pre-binding
    ONLY the answered slot would suppress filling of every other slot the first turn already got
    right"). A defaulted `{}` would manufacture that bug and make the seal green over it.

    So: ABSENT means "this producer could not know", which a consumer can refuse. `{}` would
    mean "nothing was bound", which is a false claim — false FROM HERE, where nothing knows. The
    WRAPPER gap is the blocker and is reported as one; when a caller starts sending the field in
    the wrapper, it appears here with no change. The envelope path never needed this fix.
    """
    out: Dict[str, Any] = {}
    _sq = _wrapper_field(raw_data, "sub_query")
    if _sq is not None:
        out["sub_query"] = str(_sq)
    _acc = _wrapper_field(raw_data, "accepted_slots")
    if isinstance(_acc, dict):
        out["accepted_slots"] = dict(_acc)
    return out


def _render_refusal_menu(ref: Dict[str, Any], opts: "list", slot: str,
                         persona: str, raw_data: Any = None) -> Dict[str, Any]:
    """A refusal that names what you may say instead, drawn as the ask it is.

    NAMED RATHER THAN INLINE so the provenance seal can see it: that seal enumerates
    `render_ui`'s returns and requires each to stamp selection provenance or be declared
    pre-selection WITH A REASON. Two anonymous `return {"components": ...}` are
    indistinguishable to it — and an allowlist keyed on a shapeless string would have to be
    loosened to admit them, which is how an allowlist of FACTS becomes one of preferences.

    `raw_data` is threaded in for `_reroute_fields` only — see its docstring for why the
    re-route fields cannot come from `ref`.
    """
    return {"components": [{
        "archetype": "ELICITATION",
        "source_persona": persona,
        "slot": slot,
        "disposition": "ask",
        "status": "slot_elicitation",
        "options": _as_options(opts),
        **_reroute_fields(raw_data),
        # NAMES THE MECHANISM HONESTLY. Not `enumeration` — no enumerate provider was asked;
        # the engine recomputed the legal values while refusing. A consumer that needs to tell
        # "the class was listed" from "the engine said what it accepts" can, and one that does
        # not care reads `options` either way.
        "option_source": "refusal",
        "reason": str(ref.get("outcome") or "refused"),
        "message": str(ref.get("reason") or ""),
    }]}


def _render_abstain_menu(abst: Dict[str, Any], cands: "list",
                         persona: str, raw_data: Any = None) -> Dict[str, Any]:
    """An abstain drawn as an ask whose options are VERBS. See the ruling at the call site.

    CARRIES THE RE-ROUTE FIELDS FOR THE SAME REASON THE REFUSAL MENU DOES. The dispatch named
    `_render_refusal_menu`, but the defect is a property of PUTTING OPTIONS ON THE WIRE, not of
    which producer did it — and the seal is written against that population ("an option on the
    wire without both"), so this producer is in it. An abstain menu that cannot be answered
    dead-ends exactly as a refusal menu does.
    """
    return {"components": [{
        "archetype": "ELICITATION",
        "source_persona": persona,
        "slot": "verb",
        # A ROUTING abstain (no verb classified, with candidates) is drawn as an ASK by the
        # 2026-09-17 ruling, so its wire disposition is `ask`. That is not
        # `slot_disposition.ABSTAIN` (a slot abstain: nothing was run, nothing to choose).
        "disposition": "ask",
        "status": "slot_elicitation",
        "options": _as_options(cands),
        **_reroute_fields(raw_data),
        "option_source": "candidates",
        "reason": "no_verb_classified",
        "message": str(abst.get("message") or ""),
    }]}


def _render_router_abstain(message: str, persona: str, output_uri: Any) -> Dict[str, Any]:
    """The router's own abstain, its sentence shown as written (fault i, part b; rev-c on #1025).
    No model is called and no capability selection runs, so the card carries no provenance."""
    return {"components": [{
        "archetype": "KNOWLEDGE_DOCUMENT",
        "source_persona": persona,
        "subject_concept": output_uri,
        "markdown_content": message,
    }]}


# THE DECORATOR BELONGS TO `render_ui` BELOW, and for a while it was not on it.
# Two helpers were inserted BETWEEN this line and the handler it decorates, so FastAPI
# registered `_as_options(values: list)` as POST /render_ui. Every real payload then failed
# request validation with 422 Unprocessable Entity -- the supervisor's `generate_ui_payload`
# raised on it and the whole turn failed, with the engine healthy and the handler intact and
# simply never reached. A decorator binds to THE NEXT DEFINITION, so inserting a function
# under one silently re-points a route; nothing errors, and the symptom is a 422 that reads
# like a producer sending the wrong shape.
def _over_the_ceiling(request, response, persona: str, exc: Exception) -> Dict[str, Any]:
    logger.warning("render_ui: output_uri=%s is shown as text: %s", request.output_uri, exc)
    response.headers["X-Presentation-Path"] = PRESENTATION_PATH_PROMPT_OVER_CEILING
    return _over_the_ceiling_document(request.raw_data, persona, request.output_uri, str(exc))


@app.post("/render_ui")
async def render_ui(request: RenderRequest, response: Response) -> Any:
    """Render the agent's response into a UI shape.

    Three paths, chosen deterministically by the predicate-graph
    capability table (see ADR-0017) and the agent's declared
    output_uri:

    - **deterministic-document**: KNOWLEDGE_DOCUMENT capabilities.
      Hand-constructed; no LLM at all.
    - **archetype-hardened**: PROCESS_TOPOLOGY / HAZARD_DECLARATION /
      ASSET_STATE_METRIC / CHART_WIDGET capabilities. Dispatched to
      the matching RenderAs* BAML function whose return type is the
      specific archetype class — the LLM populates fields but cannot
      pick a different shape.
    - **fallback-designui** / **fallback-no-output-uri**: legacy
      DesignUI runs free archetype choice. This is the path that
      ADR-0017 is replacing; alerting on its hit-rate is the point of
      the X-Presentation-Path header below.

    Every response carries an `X-Presentation-Path` header naming
    which of the four paths served the request, so cortex-bff (or
    the ADR-0015 audit table when it lands) can record it and a
    canary can alert when fallback-* exceeds threshold.
    """
    # 1. Stringify raw data safely.
    if isinstance(request.raw_data, (dict, list)):
        str_raw_data = json.dumps(request.raw_data)
    else:
        str_raw_data = str(request.raw_data)

    # 2. Resolve persona — user_persona drives UI archetype selection.
    effective_persona = (request.user_persona or request.persona or "MECHANIC").upper()

    # 2b. A DECLARED NON-ANSWER IS RENDERED ON PURPOSE, BEFORE ANY ARCHETYPE QUESTION.
    #
    # Upstream of the capability lookup deliberately: "which shape should this answer take" is
    # the wrong question about a run that produced no answer. Previously an ungrounded run
    # arrived wearing `status: "success"`, matched CHART_WIDGET on its `output_uri`, produced no
    # rows (correctly), and reached a document only by FALLBACK — so the honest outcome was
    # reconstructed from an empty payload three layers after the engine already knew it.
    #
    # Now the producer says so and this reads it. The inference path below is retained as a
    # safety net for producers that have not adopted the vocabulary, but it is no longer the
    # mechanism.
    # ── AN ABSTAIN IS AN ASK WHOSE OPTIONS ARE VERBS ───────────────────────────────────
    #
    # RULED 2026-09-17: ELICITATION, not a new archetype. "No verb fit - which did you mean?"
    # is an ask whose options happen to be VERBS instead of instance values, and a second
    # archetype for a menu of a different noun is another contract to keep in parity for no
    # gain.
    #
    # THE OBJECTION THAT WAS CONSIDERED AND OVERRULED, recorded because it is a good one and a
    # later reader will raise it again: `cortex-ui-60` argued that ELICITATION's `slot` is
    # required and means WHICH DECLARATION IS MISSING, so filling it with a verb puts a
    # non-slot in a field whose name says slot. The ruling is that an abstain DOES have a
    # missing declaration and it is the verb itself - `slot: "verb"` names what is absent
    # rather than borrowing a name for something else.
    #
    # `option_source: "candidates"` is what keeps the two asks distinguishable on the wire, so
    # a card that wants to draw verbs differently from values can, and one that does not care
    # reads `options` either way.
    _abst = _extract_agent_response(request.raw_data)
    if isinstance(_abst, dict) and _abst.get("status") == "no_verb_classified":
        _cands = _abst.get("candidates")
        if isinstance(_cands, list) and _cands:
            response.headers["X-Presentation-Path"] = "abstain-with-candidates"
            logger.info(
                "render_ui: abstain carries %d candidate verb(s) -> ELICITATION", len(_cands),
            )
            return _render_abstain_menu(_abst, _cands, effective_persona, request.raw_data)
        # NO CANDIDATES IS A DIFFERENT ANSWER and must not draw an empty menu: it means the
        # registry held nothing comparable for this subject, which the ordinary refusal path
        # says in words. Same absent-versus-empty rule as the refusal below.

    # ── THE ROUTER'S OWN ABSTAIN IS SHOWN AS WRITTEN (rev-c on #1025) ──────────────────
    #
    # The card has no `output_uri`, so without this branch it reached DesignUI, and a model
    # wrote the reply from the whole card, every candidate included. The sentence is the
    # router's, read by saf; it is shown as it is, and no model is called.
    if (isinstance(_abst, dict) and _abst.get("status") in ROUTER_ABSTAIN_STATUSES
            and isinstance(_abst.get("message"), str) and _abst["message"].strip()):
        response.headers["X-Presentation-Path"] = PRESENTATION_PATH_ROUTER_ABSTAIN
        logger.info(
            "render_ui: the router abstained (status=%s) -> its sentence as written, no model",
            _abst.get("status"),
        )
        return _render_router_abstain(_abst["message"], effective_persona, request.output_uri)

    # ── A REFUSAL THAT NAMES WHAT YOU MAY SAY INSTEAD IS AN ASK ────────────────────────
    #
    # THE FIELD WAS CORRECT AND HAD NO READER. `cost_agent` has emitted
    # `{"refused": true, "outcome": ..., "reason": ..., "available": [...]}` since the day the
    # vintage refusal was written, with a comment saying "a consumer reads one field for what
    # may I say instead". Measured 2026-09-17 by `cortex-ui-60`: `"available"` had ZERO readers
    # in `src/iagent`, none here, and therefore nothing in cortex. It was never flattened into
    # prose downstream — THE CONSUMER WAS NEVER WRITTEN. Both ends correct, the wire empty.
    #
    # So a refusal carrying a slot and a menu projects as an ELICITATION: "no rate set for
    # FY2022 at vintage 2021-02-01" plus the two dates that ARE accepted, drawn as choices
    # rather than read out of a paragraph. The reader who guessed wrong is the one person
    # certain to want the list.
    #
    # ⛔ ABSENT IS NOT EMPTY, AND THE ENGINE KEEPS THEM APART. `not_in_model` arrives BOTH WITH
    # and WITHOUT `available`: computable for this lot, or not computable from what was
    # supplied. An omitted list must NOT render as an empty menu — that says "this lot accepts
    # nothing", which is a different and false answer. No list means no ELICITATION from here;
    # the refusal renders by its ordinary path with its reason intact.
    _ref = _extract_agent_response(request.raw_data)
    if isinstance(_ref, dict) and _ref.get("refused") is True:
        _opts = _ref.get("available")
        _slot = _ref.get("slot")
        if _slot and isinstance(_opts, list) and _opts:
            response.headers["X-Presentation-Path"] = "refusal-with-menu"
            logger.info(
                "render_ui: refusal outcome=%s carries %d option(s) for slot %r -> ELICITATION",
                _ref.get("outcome"), len(_opts), _slot,
            )
            return _render_refusal_menu(_ref, _opts, _slot, effective_persona, request.raw_data)
        if _slot and _opts == []:
            # THE OTHER TRUE STATE: the engine computed the list and it is genuinely empty.
            # Rendered as an ask with NO menu and the reason said, never as a menu of nothing.
            logger.info(
                "render_ui: refusal outcome=%s computed an EMPTY option set for slot %r — "
                "rendering the reason, not an empty menu",
                _ref.get("outcome"), _slot,
            )

    _declared = _extract_agent_response(request.raw_data)
    if isinstance(_declared, dict) and _declared.get("status") in DECLARED_NON_ANSWER_STATUSES:
        response.headers["X-Presentation-Path"] = PRESENTATION_PATH_DECLARED_UNGROUNDED
        logger.info(
            "render_ui: producer DECLARED a non-answer (status=%s reason=%s) -> rendered "
            "deliberately, no archetype selected",
            _declared.get("status"), _declared.get("reason") or "unspecified",
        )
        return _render_declared_ungrounded(_declared, effective_persona, request.output_uri)

    # 3. ADR-0017: predicate-graph lookup. When the upstream agent
    # declared an output_uri (Engine A post-ADR-0017, Engine DA,
    # Engine W), look up the registered presentation capability and
    # dispatch deterministically.
    if request.output_uri or request.archetype:
        # ── THE SEAM: select from the CALLER'S registered menu when it names itself ─────
        # An identified frontend gets menu-scoped selection (filter by output_uri, keep
        # only what the payload satisfies, rank by the published affinities). An
        # unidentified one keeps the global table -- today's behaviour -- so nothing
        # regresses while callers migrate. Wiring this with frontend_id=None instead would
        # resolve EVERY caller to the labelled default menu and turn every answer into a
        # KNOWLEDGE_DOCUMENT: a regression that looks like completion.
        # THE REGISTRY IS THE SINGLE SOURCE FOR EVERY PATH. An identified caller selects
        # from its own menu; an anonymous one selects from the DERIVED UNION of registered
        # menus (labelled `default-menu`). capabilities.py -- the hand-maintained backend
        # copy that used to serve this fallback -- is deleted: every row it held is now
        # derived from a component contract on the UI side, so keeping it meant the
        # fallback drifted the day a contract changed with nothing pinning them equal.
        cap = None
        if True:
            _agent_resp = _extract_agent_response(request.raw_data) or {}
            _sel_payload = {
                "chart_data": _agent_resp.get("data"),
                "chart_type": None,
            }
            # A SERVED `render.shape` is the producer's declaration of how this answer is
            # drawn, and it is tried BEFORE the output class: a class an overlay added is on no
            # menu. With none, or when nothing fits, `select_presentation` runs unchanged.
            if request.archetype:
                # A RE-RUN: the presentation chosen for the original answer is rendered, the
                # choice is not re-made (no selection, no declared-shape pass).
                cap = {"archetype": request.archetype}
                _sel_prov = {"presentation_source": "rerun", "selection_basis": "fixed-archetype"}
            _render = _agent_resp.get("render")
            _declared_shape = _render.get("shape") if isinstance(_render, dict) else None
            _declared_prov: Dict[str, Any] = {}
            if cap is None and isinstance(_declared_shape, str) and _declared_shape:
                cap, _sel_prov = _select_by_declared_shape(
                    request.frontend_id, _declared_shape, _sel_payload,
                    frontend_version=request.frontend_version,
                    output_uri=request.output_uri,
                )
                if cap is None:
                    _declared_prov = {"declared_shape": _declared_shape,
                                      "declared_unfit": _sel_prov.get("declared_unfit")}
                    logger.info(
                        "render_ui: declared render shape %s did not fit (%s); falling "
                        "through to output_uri selection", _declared_shape,
                        _declared_prov["declared_unfit"],
                    )
            if cap is None:
                cap, _sel_prov = _select_presentation(
                    request.frontend_id, request.output_uri, _sel_payload,
                    persona=effective_persona, domain=request.domain,
                    frontend_version=request.frontend_version,
                )
                _sel_prov.update(_declared_prov)
            logger.info(
                "render_ui: menu-scoped selection frontend_id=%s source=%s basis=%s -> %s",
                request.frontend_id,
                _sel_prov.get("presentation_source"),
                _sel_prov.get("selection_basis"),
                (cap or {}).get("archetype") or _sel_prov.get("reason"),
            )
            if cap is None:
                # The caller's menu cannot draw this. Honest text beats a widget it never
                # advertised -- and the provenance above says WHICH refusal produced it.
                response.headers["X-Presentation-Path"] = PRESENTATION_PATH_DETERMINISTIC
                return _with_selection_provenance(_with_document_refusal(_render_document_deterministic(
                    request.raw_data, effective_persona,
                    subject_concept=request.output_uri,
                ), request.raw_data), _sel_prov)
        if cap:
            archetype = cap["archetype"]
            # ── SLICE 4: THE DATA GETS A VOTE ─────────────────────────────────────────
            # `output_uri` is a candidate FILTER, not a verdict. Chosen from the output
            # type alone, every analyzeDataset result became a CHART_WIDGET -- including a
            # list of CAGE codes, which are IDENTIFIERS and can never be plotted. The
            # honest-degradation half shipped 2026-08-15, so the viewer saw the text; the
            # system still CHOSE WRONG and then recovered. This is the half that stops the
            # wrong choice being made.
            #
            # Checked against the payload ALREADY IN HAND (the agent's rows), before the
            # BAML render -- which is the whole point, since the previous code decided the
            # shape and only then produced data to put in it.
            if archetype == "CHART_WIDGET":
                _agent_resp = _extract_agent_response(request.raw_data) or {}
                _rows = _agent_resp.get("data")
                _refusal = _validate_chart_payload(_rows, None, cap.get("contract"))
                if _refusal is not None:
                    logger.info(
                        "render_ui: output_uri=%s maps to CHART_WIDGET but the payload "
                        "does not satisfy its contract (%s) -> KNOWLEDGE_DOCUMENT. The "
                        "data decides the shape; output_uri is a hint.",
                        request.output_uri, _refusal,
                    )
                    response.headers["X-Presentation-Path"] = PRESENTATION_PATH_DETERMINISTIC
                    return _with_selection_provenance(_with_document_refusal(_render_document_deterministic(
                        request.raw_data,
                        effective_persona,
                        subject_concept=request.output_uri,
                    ), request.raw_data), _sel_prov)
            logger.info(
                "render_ui: output_uri=%s matched capability archetype=%s",
                request.output_uri, archetype,
            )
            if archetype == "KNOWLEDGE_DOCUMENT":
                response.headers["X-Presentation-Path"] = PRESENTATION_PATH_DETERMINISTIC
                return _with_selection_provenance(_with_document_refusal(_render_document_deterministic(
                    request.raw_data,
                    effective_persona,
                    subject_concept=request.output_uri,
                ), request.raw_data), _sel_prov)
            try:
                hardened, handled = await _render_archetype_hardened(
                    archetype, str_raw_data, effective_persona,
                    raw_data=request.raw_data, no_model=request.no_model,
                )
            except NoModelRefused:
                return _no_model_refused(response)
            except PromptOverCeiling as exc:
                return _with_selection_provenance(
                    _over_the_ceiling(request, response, effective_persona, exc), _sel_prov)
            if handled:
                _comps = (hardened or {}).get("components") or [{}]
                if isinstance(_comps[0], dict) and REFUSAL_FIELD in _comps[0]:
                    response.headers["X-Presentation-Path"] = PRESENTATION_PATH_REFUSAL_ENVELOPE
                    logger.info(
                        "render_ui: refused body (outcome=%s) -> %s with empty payload + %s envelope",
                        _comps[0][REFUSAL_FIELD].get("outcome"), archetype, REFUSAL_FIELD,
                    )
                else:
                    response.headers["X-Presentation-Path"] = PRESENTATION_PATH_ARCHETYPE_HARDENED
                return _with_selection_provenance(hardened, _sel_prov)
            logger.warning(
                "render_ui: no hardened renderer for archetype=%s; "
                "falling back to legacy DesignUI. Add RenderAs<X> to "
                "contracts.baml + _render_archetype_hardened dispatch.",
                archetype,
            )
        else:
            logger.info(
                "render_ui: output_uri=%s did not match any capability; "
                "falling back to legacy BAML DesignUI",
                request.output_uri,
            )
        response.headers["X-Presentation-Path"] = PRESENTATION_PATH_FALLBACK_DESIGNUI
        try:
            baml_response = await _model_client(request.no_model).DesignUI(str_raw_data, effective_persona)
        except NoModelRefused:
            return _no_model_refused(response)
        except PromptOverCeiling as exc:
            return _with_selection_provenance(
                _over_the_ceiling(request, response, effective_persona, exc), _sel_prov)
        return _with_selection_provenance(baml_response.model_dump(), _sel_prov)

    # 4. No output_uri at all. Legacy callers; LLM decides archetype.
    response.headers["X-Presentation-Path"] = PRESENTATION_PATH_FALLBACK_NO_OUTPUT_URI
    try:
        baml_response = await _model_client(request.no_model).DesignUI(str_raw_data, effective_persona)
    except NoModelRefused:
        return _no_model_refused(response)
    except PromptOverCeiling as exc:
        return _with_selection_provenance(  # no selection ran
            _over_the_ceiling(request, response, effective_persona, exc), None)
    return baml_response.model_dump()

@app.get("/health")
def health() -> Dict[str, Any]:
    return {"status": "ok", "engine": "F", "telemetry_misses": emit_misses()}

if __name__ == "__main__":
    import os
    port = int(os.environ.get("PORT", 8087))
    uvicorn.run(app, host="0.0.0.0", port=port)
