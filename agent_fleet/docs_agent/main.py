"""engine-docs — `mesh:explain`, the smallest engine in the fleet.

ONE VERB. It answers *"how do I do X"* and *"what is X"* by returning the reviewed write-up that
covers X, whole, with the persona it was written for and the checks it names.

BUILT FROM `docs/runbooks/adding-an-engine.md`, BY THAT PAGE'S OWN LANE, WHICH IS THE POINT. The
first question this engine answers is *"how do I add an engine"* and the page it returns is the
one that was followed to build it. If the runbook is wrong, the engine that would prove it does
not come up.

  §0  name claimed. Four namespaces, all verified free before a line was written:
      service `engine-docs` · values key `engineDocs` · image `docs-agent` · Keycloak
      `iagent-docs-agent`. They differ, which is normal, and is why grepping any one of them
      finds only part of the wiring.
  §1  both ends of Contract D exist BEFORE registration. Input `mesh:DocPage` is platform
      vocabulary in `mesh_system.ttl`; output `docs:DocExplanation` is this engine's own, in its
      own namespace and its own file (`setup/ontologies/docs_extension.ttl`).
  §4  slots DERIVED, in `slots.py`, from the shared `utils/slot_declarations.py`.
  §5  every intra-engine and utils import written twice, FLAT FIRST.
  §7  `/version` from the first commit, reporting the sha baked into the image.
  §8  registration checks its own success, and readiness FAILS ON GAVE UP.

HALF THE READ PATH IS WIRED AND THE HEADER SAYS WHICH HALF — a degradation must name itself, and
naming it vaguely is how a header goes stale while still reading as true.

* **BODIES: WIRED.** Ruled 2026-09-15 — fetching a fixed object by a locator the graph handed you
  is not a substrate read (no query, no language, no choice of what to read), so it sits outside
  the one-client rule rather than being an exception to it. `body_store.py` holds that client.
* **THE CORPUS READ: WIRED, 2026-09-17.** `ontology_reader.py` calls engine-o's
  `POST /page_for_subject` — a named operation over one `httpx` call, no query and no store
  connection — which is what keeps this the first engine born without a driver.

**THREE CLAIMS THAT STOOD HERE WERE WRONG, AND THEY WERE IN THE SENTENCE AN OPERATOR ONLY EVER
READS WHEN SOMETHING IS ALREADY BROKEN.** Corrected by `invincible-agent-28`, who built the door:

* **`MeshGraph` → `MeshOntology`.** Wrong interface.
* **Neo4j → JENA.** Wrong store, **and I had established this myself and then written the
  opposite.** `DocPage` individuals declare zero `owl:Class`, so doc-tools' sync takes its
  class-less third case and skips the Neo4j write — which is the argument I put in
  `prime_databases.py` for why the manifest row is safe: *"the Jena named-graph load — which is
  where the doc route reads — still succeeds."* **There are no `DocPage` rows in Neo4j by design**,
  so the implementation I kept naming would have had nothing to read.
* **`page_for_subject` is not in the SDK at v0.9.1.** It is declared in this engine's own
  `reads.py`. I later verified that `order_pages` was absent from that tag and reported it — and
  did not go back and check the neighbouring claim I had repeated from the same sentence.
"""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional

from fastapi import Depends, FastAPI
from pydantic import BaseModel

# `app_docs_kwargs()` turns /docs, /redoc and /openapi.json off in deployment: they are the
# Starlette-bypass class of route, reachable without passing the transport dependency.
from iagent_mesh.transport_auth import announce as _announce_transport_auth
from iagent_mesh.transport_auth import app_docs_kwargs as _docs_kwargs
from iagent_mesh.transport_auth import make_transport_auth_dependency as _transport_auth

try:  # flat in the image (/app), packaged in the repo — runbook §5, FLAT FIRST.
    import entitlement as entitlement_mod
    import explain as explain_mod
    import slots as slots_mod
    from body_store import BodyUnavailable, MinioBodyStore
    from ontology_reader import (
        OntologyDocPageReader, ReaderSessionRefused, ReaderUnavailable,
        capture_docs_inbound_authorization,
    )
    from reads import BodyStore, DocPageReader
except ImportError:  # pragma: no cover — exercised by the flat-layout seal
    from agent_fleet.docs_agent import entitlement as entitlement_mod
    from agent_fleet.docs_agent import explain as explain_mod
    from agent_fleet.docs_agent import slots as slots_mod
    from agent_fleet.docs_agent.body_store import BodyUnavailable, MinioBodyStore
    from agent_fleet.docs_agent.ontology_reader import (
        OntologyDocPageReader, ReaderSessionRefused, ReaderUnavailable,
        capture_docs_inbound_authorization,
    )
    from agent_fleet.docs_agent.reads import BodyStore, DocPageReader

COMPONENT = "engine-docs"

MESH = "http://invincible-agent/mesh#"
DOCS = "http://invincible-agent/docs#"

#: ONE ROW, READ TWICE — as the registration source and as the catalogue. Two hand-kept tables
#: for one verb is how a verb lands in one and not the other: servable by direct call, invisible
#: to the mesh, healthy on every probe and never routed to.
#:
#: THE DESCRIPTION IS THE ROUTING SIGNAL AND THE NOT-CLAUSE IS LOAD-BEARING. Without it this verb
#: competes for every question containing the word "how", including ones that want a computed
#: answer rather than a written one.
VERBS: List[Dict[str, Any]] = [
    {
        "fn": "explain",
        # COMPACT, like every other verb in the fleet. `f"{MESH}explain"` is a FULL IRI, and
        # subject/object URIs are full while VERBS are compact — the convention the
        # registration helpers state and the graph enforces in two places at once:
        #
        #   * the relationship type landed as `//invincible-agent/mesh#explain` (the
        #     registrar strips through the first colon, which for `http://…` removes only
        #     `http:`) — the ONLY IRI-shaped type among 60-odd bare camelCase ones, so it
        #     matched nothing and this verb was unreachable while registering cleanly.
        #   * `namespace_authority = "platform" if verb.startswith("mesh:") else "domain"`
        #     (ADR-0005) quietly classified the platform docs verb as a DOMAIN verb.
        #
        # One wrong form, two wrong outcomes, no error anywhere.
        "verb": "mesh:explain",
        "capability": "knowledge-lookup",
        "input_uri": f"{MESH}DocPage",
        "output_uri": f"{DOCS}DocExplanation",
        # OWNERSHIP (the architect, 2026-12-17, ruling explain against the knowledge graph):
        # the graph owns what a procedure module contains or tells you to do (steps, tools,
        # warnings, "how do I", "walk me through"); explain owns what a term or concept means
        # and the difference between two concepts, for a subject of any class. A subject's
        # class decides which subjects an action accepts, never which action wins.
        # So this line claims no procedure ("how do I", "how to", "walk me through", "runbook
        # for" are gone), no "what is ... about parts of this system", and not "documentation
        # for" (finding which document covers something is a NOT below). "what is" went too:
        # it was the phrasing explain shared word for word with describeAsset and
        # retrieveKnowledge (the shared-phrasing census of 2026-12-16).
        "desc": (
            "Return the reviewed write-up that says what a term or concept means, or how two "
            "terms or concepts differ, as the text an author wrote and a reviewer approved, "
            "with the persona it addresses and the checks it names. Takes a subject of any "
            "class. NOT for what a procedure contains or tells you to do — its steps, tools "
            "or warnings. NOT for computing a figure, retrieving a record, or reporting "
            "current state: those are answered from data, and "
            "this returns prose. NOT a summary or a rewrite — the writing is carried whole. "
            "Returns nothing and says so when no write-up covers what was asked."
        ),
        "synonyms": ["explain", "what does it mean", "meaning of", "definition of",
                     "difference between"],
        "anti_synonyms": ["compute", "calculate", "current value", "how many", "how much",
                          "status of", "latest"],
    },
]


def _catalogue_agrees() -> None:
    """THE BOOT GUARD (runbook §8). It raises; it is not softened to a warning.

    One verb makes this look decorative, and it is not: the check is over the JOIN between what
    this engine registers and what it can actually serve, and the failure it refuses — a verb in
    one table and absent from another — is invisible from outside. An engine that boots, reports
    healthy, and answers when addressed by name while never being routed to is the shape this
    fleet has paid for more than once.
    """
    for v in VERBS:
        if not hasattr(explain_mod, v["fn"]):
            raise RuntimeError(
                f"{COMPONENT}: VERBS declares {v['fn']!r} and the module cannot serve it. "
                f"Registering it would advertise a verb this engine answers 404 for.")
        for end in ("input_uri", "output_uri"):
            uri = v[end]
            if not uri.startswith(("http://", "https://")):
                raise RuntimeError(
                    f"{COMPONENT}: {end}={uri!r} is not a full IRI. Contract D matches both ends "
                    f"against :OntologyClass nodes holding FULL IRIs, so a compact form misses "
                    f"and the row registers accepted-and-unreachable.")
    declared = slots_mod.slots_for("explain")
    if not declared:
        raise RuntimeError(
            f"{COMPONENT}: the slot derivation returned nothing. Without declarations the router "
            f"cannot know a slot is MISSING — only that nothing cleared threshold, which surfaces "
            f"as NO_VERB_CLASSIFIED: an information gap wearing a threshold gap's clothes.")


#: WIRED 2026-09-17 to engine-o's named operation. Declared-and-never-assigned is what kept this
#: engine permanently 503 while reading as ready-when-the-client-lands, which is the
#: declaration-with-no-witness shape appearing in a module global instead of a Protocol.
READER: Optional[DocPageReader] = OntologyDocPageReader()

#: RULED 2026-09-15: the engine fetches the body itself. Fetching a fixed object by a locator the
#: graph handed you is not a substrate read — no query, no language, no choice of what to read —
#: so it is outside the one-client rule rather than an exception to it.
STORE: Optional[BodyStore] = MinioBodyStore()

_NO_READER = (
    "engine-docs cannot reach the corpus read. The verb is registered, the pages are primed into "
    "Jena and the bodies are readable; what is missing is a route to engine-o's "
    "POST /page_for_subject. Check ONTOLOGY_SERVICE_URL and that engine-o is serving. This engine "
    "holds no driver, so it refuses rather than reading the store itself."
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    _catalogue_agrees()

    if not os.getenv("MESH_REGISTER_ON_STARTUP"):
        print(f"[{COMPONENT}] MESH_REGISTER_ON_STARTUP not set — NO verbs registered")
        yield
        return

    register_engine_to_mesh = None
    engine_mint = None
    try:  # FLAT FIRST — see the module header.
        from utils.mesh_registration import (engine_mint, register_engine_to_mesh,
                                             registration_status)
    except ImportError:
        try:
            from agent_fleet.utils.mesh_registration import (engine_mint, register_engine_to_mesh,
                                                             registration_status)
        except ImportError:  # pragma: no cover — local runs without the fleet extra
            register_engine_to_mesh = None

    if register_engine_to_mesh is None:
        # SAY SO. A registration that silently does not happen leaves an engine that passes every
        # probe and answers nothing — the failure mode with no symptom.
        print(f"[{COMPONENT}] mesh registration helper unavailable — NO verbs registered")
        yield
        return

    base = os.getenv("ENGINE_DOCS_PUBLIC_URL", "http://iagent-engine-docs:8100").rstrip("/")

    # IDENTITY IS AN ARGUMENT, NEVER DERIVED FROM THE COMPONENT NAME (runbook §6). The client id
    # and the env var holding its secret are both named HERE, at the call site.
    _mint = engine_mint(client_id="iagent-docs-agent", secret_env="ENGINE_DOCS_CLIENT_SECRET")

    registered, failed, pending = [], [], {}
    for v in VERBS:
        try:
            # THE KEYWORD NAMES ARE THE HELPER'S, CHECKED AGAINST ITS SIGNATURE RATHER THAN COPIED
            # FROM A NEIGHBOUR. `endpoint_url`, `verb_synonyms`, `verb_anti_synonyms` — a sibling
            # engine on master passes `endpoint`, `synonyms`, `anti_synonyms`, which raises
            # TypeError on every verb and registers none of them. Copying the newest engine is
            # how a defect propagates by being exemplary.
            result = register_engine_to_mesh(
                name=f"engine_docs_{v['fn']}",
                verb=v["verb"],
                capability=v["capability"],
                input_uri=v["input_uri"],
                output_uri=v["output_uri"],
                # DERIVED FROM THE LOOP VARIABLE, and the value is identical today because
                # there is exactly one verb. That is precisely why the literal was
                # indistinguishable from the bug: the registrar bakes ONE URL PER VERB, so a
                # hardcoded path sends every future verb to the same address, and the second
                # verb is the one that would have found it -- in production, as a verb that
                # registers, reports accepted, and answers with its sibling's handler.
                endpoint_url=f"{base}/{v['fn']}",
                description=v["desc"],
                verb_synonyms=v["synonyms"],
                verb_anti_synonyms=v["anti_synonyms"],
                # DECLARED AGNOSTIC, never reached by leaving the argument off. An engine
                # that passes no `domains` is visible to every caller regardless of
                # entitlement — so the SHORTER CALL IS THE WIDER GRANT, and the gate is
                # inverted by an omission. `[]` says a person decided; absent says nobody
                # was asked, and the two must not look the same in the census.
                #
                # WHY AGNOSTIC IS RIGHT HERE: the corpus answers ABOUT the system
                # (ADR-0037) — runbooks, ADRs, how-do-I prose — not about a domain's
                # subjects. Same category as neo4j_expert and weaviate_expert.
                #
                # AND THE CONDITION THAT RETIRES THIS: if the corpus ever carries a page
                # whose CONTENT is domain-sensitive, this stops being true and the answer
                # is a per-page gate, not a verb domain. Written here rather than left to
                # be noticed, because an agnostic verb serving a sensitive page is the
                # failure this declaration exists to make visible.
                domains=[],
                slots=slots_mod.slots_for(v["fn"]),
                mint=_mint,
            )
        except Exception as exc:  # noqa: BLE001
            # NO SUCCESS LINE THAT DOES NOT CHECK SUCCESS (runbook §8).
            failed.append((v["verb"], str(exc)))
            print(f"[{COMPONENT}] REGISTRATION FAILED {v['verb']}: {exc}")
            continue
        # A CALL THAT RETURNED IS NOT A VERB THAT REGISTERED. The helper reports an
        # unregistered outcome rather than raising (ADR-0006), so the `except` above never sees
        # the failure that matters. Measured 2026-10-01: after the 03:33Z roll the helper logged
        # UNREGISTERED and this line still printed `registered 1/1 verbs`. Count the RESULT; a
        # helper that reports nothing (`None`) has not said it landed, so it counts as not landed.
        if result:
            registered.append(v["verb"])
        else:
            pending[v["verb"]] = f"urn:li:mlModel:(urn:li:dataPlatform:mesh,engine_docs_{v['fn']},PROD)"
            reason = getattr(result, "reason", None) or "the helper reported no outcome"
            print(f"[{COMPONENT}] NOT REGISTERED {v['verb']}: {reason} "
                  "-- the helper keeps retrying; /health says when it lands")

    print(f"[{COMPONENT}] registered {len(registered)}/{len(VERBS)} verbs")
    app.state.registration_failed = [v for v, _ in failed]
    app.state.registration_pending = pending
    app.state.registration_status = registration_status
    yield


_announce_transport_auth(component=COMPONENT)

app = FastAPI(
    lifespan=lifespan,
    **_docs_kwargs(),
    dependencies=[Depends(_transport_auth(COMPONENT)), Depends(capture_docs_inbound_authorization)],
    title="engine-docs — the corpus answers for itself",
    description=(
        "One verb. `mesh:explain` returns the reviewed write-up covering a named thing, carried "
        "whole rather than summarised, refused outright if the text is not what was indexed."
    ),
)

# Readiness waits for registration, with a deadline and a loud failure (see utils.mesh_registration).
try:  # pragma: no cover - import path differs by runtime
    from utils.mesh_registration import mount_readiness as _mount_readiness
except ImportError:  # pragma: no cover
    from agent_fleet.utils.mesh_registration import mount_readiness as _mount_readiness
_mount_readiness(app)

# ONE IMPLEMENTATION, MOUNTED PER SERVICE. Reports the sha BAKED INTO THE IMAGE, never one a
# chart injected. REQUIRED from the first commit (runbook §7).
try:  # pragma: no cover - import path differs by runtime
    from utils.version_endpoint import mount_version as _mount_version
except ImportError:  # pragma: no cover
    from agent_fleet.utils.version_endpoint import mount_version as _mount_version
_mount_version(app, COMPONENT)


class ExplainRequest(BaseModel):
    """The envelope. `params` carries the slots; there is no state ref — engine-docs reads."""

    fn: str = "explain"
    params: Dict[str, Any] = {}


def _registration_incomplete() -> Optional[List[str]]:
    """The verbs that are not registered NOW, or None.

    READ LIVE, NOT FROZEN AT STARTUP. An unregistered verb is retried in the background by the
    helper, which records the outcome in `registration_status()` under the verb's URN. A
    snapshot taken at startup would keep reporting a verb incomplete after it landed, which is
    the startup lie turned around. A call that RAISED is not retried, so it stays incomplete.
    """
    failed = list(getattr(app.state, "registration_failed", None) or [])
    pending = getattr(app.state, "registration_pending", None) or {}
    status = getattr(app.state, "registration_status", None)
    components = status()["components"] if (pending and status) else {}
    still = [verb for verb, urn in pending.items() if components.get(urn) != "registered"]
    return (failed + still) or None


# Telemetry census: /health reports spans the leaf lost. telemetry.py sits at /app in the
# fleet image; guarded so a missing shim never breaks startup (None = nothing emitted).
try:
    from telemetry import emit_misses, observed_trace, MAPPING, build_trace_values
except Exception:  # pragma: no cover -- telemetry never load-bearing
    from contextlib import contextmanager as _cm

    @_cm
    def observed_trace(*_a, **_k):  # type: ignore[misc]
        yield

    def emit_misses():  # type: ignore[misc]
        return None

    def build_trace_values(**_k):  # type: ignore[misc]
        return {}

    MAPPING = None


# This is the binding, not the core. `explain.py` and `reads.py` still import no langfuse
# (sealed in `tests/docs`).
@app.middleware("http")
async def _telemetry_join(request, call_next):
    tid = request.headers.get("X-Trace-Id")
    if not tid or request.url.path != "/explain":
        return await call_next(request)
    with observed_trace(MAPPING, build_trace_values(
            trace_id=tid, session_id=request.headers.get("X-Session-Id") or None,
            engine="engine-docs", verb="/explain"),
            name="engine-docs.explain",
            parent_span_id=request.headers.get("X-Parent-Span-Id") or None):
        return await call_next(request)

try:  # pragma: no cover - import path differs by runtime
    from utils.process_log import ProcessLog  # type: ignore[no-redef]
except ImportError:  # pragma: no cover
    from agent_fleet.utils.process_log import ProcessLog
app.add_middleware(ProcessLog)  # last, so outermost


@app.get("/health", tags=["ops"])
def health() -> Dict[str, Any]:
    """Liveness, and it reports the read path's absence rather than hiding it.

    `ready` is False without a reader ON PURPOSE. An engine that reported ready while unable to
    answer would be discovered by a user, and the whole point of carrying this state as a field
    is that an operator finds it first.
    """
    incomplete = _registration_incomplete()
    return {
        "status": "ok",
        "component": COMPONENT,
        "verbs": [v["verb"] for v in VERBS],
        "reader_wired": READER is not None,
        "body_store_wired": STORE is not None,
        "ready": READER is not None and STORE is not None and not incomplete,
        "registration_incomplete": incomplete,
        "degraded_reason": None if READER and STORE else _NO_READER,
        "telemetry_misses": emit_misses(),
    }


@app.post("/explain", tags=["mesh"])
def explain_endpoint(req: ExplainRequest,
                     caller: Any = Depends(_transport_auth(COMPONENT))) -> Dict[str, Any]:
    """Resolve the subject to a page, read its body, assert the sha, return the page.

    THE ORDER IS THE CONTRACT: resolve, ENTITLE, read, ASSERT, render. Nothing reaches a caller
    that has not been checked against the sha the graph indexed, and no body is read for a page
    the asker may not see (`entitlement.py`; dark until ENABLE_AGENTIC_AUTH).
    """
    from fastapi import HTTPException

    if req.fn != "explain":
        raise HTTPException(status_code=422, detail=f"engine-docs serves one verb; {req.fn!r} is not it")

    subject = (req.params or {}).get("subject")
    if not subject:
        # THE SLOT IS DECLARED MANDATORY, so a missing one is a legible refusal naming the slot
        # rather than a threshold miss the router has to guess at.
        raise HTTPException(status_code=422, detail="slot 'subject' is required and was not supplied")

    if READER is None or STORE is None:
        raise HTTPException(status_code=503, detail=_NO_READER)

    try:
        rows = READER.page_for_subject(subject)
    except ReaderSessionRefused as exc:
        # NOT AN ABSTAIN, NOT EMPTY, NOT ANONYMOUS: no session arrived, or engine-o says it has
        # expired. A fixed message; no upstream text reaches the detail.
        raise HTTPException(status_code=401, detail={"error": "session_unavailable",
                                                     "message": exc.message}) from None
    except ReaderUnavailable as exc:
        # NOT AN ABSTAIN. "The corpus could not be consulted" and "nothing explains this" must not
        # render alike: the first is a reader who should come back, the second is a gap in the
        # writing. Collapsing them is how an outage reads as an empty corpus.
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if not rows:
        # A gap in the writing, not a failure of the question — and the corpus's normal state,
        # because nobody writes a page for a task nobody has done.
        return explain_mod.abstain(subject)

    # SERVE-TIME ENTITLEMENT, BEFORE ANY BODY IS READ. Off -> not consulted, and the response
    # below is exactly what it was. On -> the verified asker must hold `can_invoke` on every
    # verb a page explains; a withheld page is NAMED, never silently dropped, because a list
    # quietly one page shorter is the silently-shorter-board failure again.
    gate_on = entitlement_mod.ENABLE_AGENTIC_AUTH
    withheld: List[dict] = []
    if gate_on:
        rows, withheld = entitlement_mod.partition(rows, entitlement_mod.asker_of(caller))
        if not rows:
            # NOT AN ABSTAIN. Pages explain this subject and the asker may read none of them;
            # rendering that as "nothing explains it" would tell the asker the corpus is empty.
            return {
                "archetype": explain_mod.ARCHETYPE,
                "subject": subject,
                "refused": True,
                "outcome": entitlement_mod.UNENTITLED,
                "reason": entitlement_mod.WITHHELD_REASON,
                "pages": [],
                "page_count": 0,
                "withheld": withheld,
            }

    # EVERY SURVIVING ROW IS RENDERED. This took `rows[0]` and that was the defect: the reader
    # orders, and anything still tied after ordering is a tie the engine must SHOW rather than
    # break. Picking the first of several is a winner chosen on no evidence and indistinguishable
    # from a confident answer — the `banana 4` failure, applied to documents.
    #
    # ONE SHAPE, ALWAYS A LIST, even for the overwhelmingly common single-page answer. A response
    # that is a card sometimes and a list other times makes every consumer branch, and the branch
    # nobody writes is the plural one.
    pages = []
    for row in rows:
        try:
            body = STORE.read(row.source)
        except BodyUnavailable as exc:
            # DISTINCT FROM A MISMATCH ON PURPOSE. Missing means the prime did not put it there;
            # mismatched means something wrote over it. One error for both sends the next reader
            # to the wrong half of the system.
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        try:
            pages.append(explain_mod.explain(row, body))
        except explain_mod.BodyShaMismatch as exc:
            # REFUSED, NOT ANNOTATED, AND THE WHOLE ANSWER FAILS rather than the one page being
            # dropped. A list quietly one page shorter is the silently-shorter-board failure:
            # the reader cannot see what is missing, and the remaining pages look complete.
            raise HTTPException(status_code=409, detail=str(exc)) from exc

    out = {
        "archetype": explain_mod.ARCHETYPE,
        "subject": subject,
        "pages": pages,
        "page_count": len(pages),
    }
    if gate_on:
        out["withheld"] = withheld
    return out
