---
iri: docs:runbook-adding-an-engine
# Every target must exist in the graph — the invented-IRI rule (ADR-0037 §1). This list is
# therefore DELIBERATELY SHORT. There is NO `mesh:registerEngine` or equivalent verb for the
# task this page is named after: registration is Contract D, an API call, and minting an IRI to
# make the edge look tidy is precisely what the gate exists to refuse. So the edges point at the
# two things this runbook genuinely explains at contract depth, both confirmed present.
explains:
  # The two provider verbs every mesh-registered engine must implement. §9 step 4 is their
  # field-by-field contract — the section that exists because Engine F registered both and
  # neither was callable while every graph check passed.
  - mesh:resolveInstance
  - mesh:enumerateInstances
  # Their output shapes, declared in setup/ontologies/mesh_system.ttl and verified BY NAME in §9.
  - mesh:InstanceResolution
  - mesh:InstanceEnumeration
doc_kind: how-to
# From policy/personas.yaml (lowercased) — the canonical enum, and the vocabulary the Topaz sync
# tool refuses a grant against. NOT one of ADR-0037 §1's original three (data-engineer |
# reviewer | leader): two of those are not personas in this system and none is a platform
# builder. That list is superseded — see the ⛔ CORRECTED 2026-08-30 block in ADR-0037 §1.
audience_hint: ARCHITECT
---

# Runbook — adding an engine

**Written 2026-08-29, while building Engine F (finance) per ADR-0045.** Every step below is one
I actually took. Where a step is marked **DISCOVERED**, it was not written down anywhere and I
found it by reading source, inspecting a running pod, or hitting an error. That is the whole
reason this file exists: the last engine's additions were lost, and the lane after it paid again.

> ## THE RULE THIS RUNBOOK IS BUILT ON
>
> **Every instrument that failed in this fleet reported success at the resolution of "I ran",
> not "I did the thing."** Three of them in one night, each hiding the next
> (`docs/plans/prime-preregistration-canvas-seed-classes.md`). So every verification step below
> asks the GRAPH, by NAME. None of them asks a component about itself.

**Scope.** This covers a *deterministic, typed, mesh-registered* engine — the template ADR-0045
Decision 6 names: **domain ontology extension + typed deterministic verbs + existing archetypes
+ mesh reads**. Engine P proved it, Engine F copied it, sprint planning is next.

**Order of work.** Authoring (§1–§4) needs no cluster and no seed window. Deployment (§5–§9)
does. Do all the authoring first; it is where the expensive mistakes are cheap.

---

## §0 — Before you write a line: claim the name

**DISCOVERED, and it cost the first hour.** ADR-0045 calls the finance engine "Engine F". The
component name `engine-f` was **already taken** — it is the presentation agent (UX proxy):

| where | what it says |
|---|---|
| `helm/invincible-agent/values.yaml:435` | `engineF:` → image `presentation-agent`, port 8087 |
| `helm/.../templates/configmap.yaml:74` | `PRESENTATION_AGENT_SVC_URL: ...-engine-f...` |
| `helm/.../templates/NOTES.txt:53` | `Engine F (UX Proxy)` |
| `agent_fleet/presentation_agent/main.py:167` | `_announce_transport_auth(component="engine-f")` |
| `tests/test_engine_names.py:26` | `("http://iagent-engine-f:8087/render_ui", "Engine F")` |
| `values.yaml:1025` | `engine-f` in `primeSubstrate.reregisterEngines.deployments` |
| `scripts/roll-litany.sh:44` | `iagent-engine-f) echo "POST /render_ui"` |

**An ADR names an engine in prose. It does not allocate a component name.** Reusing `engine-f`
would have pointed `PRESENTATION_AGENT_SVC_URL` at a finance engine and taken `/render_ui` down
fleet-wide — and the first symptom would have been cards failing to draw, three layers away from
the change.

### The check, before you pick anything

```bash
# Every place a component name can already be spoken for. Run it for YOUR candidate.
grep -rn "engine-x\|engineX\|ENGINE_X" \
  --include=*.yaml --include=*.py --include=*.tpl --include=*.txt --include=*.sh \
  helm/ agent_fleet/ src/ scripts/ tests/
```

Four distinct namespaces have to be free, and they are **not** the same string:

| namespace | Engine P's value | Engine F's value | set where |
|---|---|---|---|
| helm values key | `enginePlanning` | `engineFinance` | `values.yaml` |
| component / service / deployment | `engine-p` | `engine-fin` | `templates/engines.yaml` `$engines` list |
| image name | `planning-agent` | `finance-agent` | `values.yaml` `image.name` |
| Keycloak client id | `iagent-planning-agent` | `iagent-finance-agent` | `keycloak.serviceClients` |

**These four differing is normal, not a smell** — but it is why one engine's wiring gets missed
three times. `secrets.yaml` says it outright for Engine P: the values key is
`planningAgentClientSecret` (after the **image**) while the env var is `ENGINE_P_CLIENT_SECRET`
(after the **service**), so *"grepping either name finds only half the wiring."* Write your four
names down before you start, and grep all four when you think you are done.

**Engine F's ruling:** the deployment is **`engine-fin`**, values key **`engineFinance`**, image
**`finance-agent`**. "Engine F" survives as the prose name in the ADR and the docs. Prose names
and component names are different registries.

---

## §1 — The ontology extension

**File:** `setup/ontologies/<domain>_extension.ttl` (Engine F: `finance_extension.ttl`).
**Pattern to copy:** `setup/ontologies/portfolio_planning_extension.ttl`.

### What has to be in it

**BOTH ENDS OF CONTRACT D.** ADR-0019's Contract D requires `input_uri` **and** `output_uri` to
resolve to real `:OntologyClass` nodes in Neo4j before the registrar will accept a verb.

> **The failure this prevents, measured 2026-08-22:** the planning extension authored only the
> **input** end; the output end lived in `mesh_system.ttl`. Only one of the two was ever written,
> so **twelve registrations earned twelve 422s** naming five URIs — *while the engine served
> `/health` normally throughout.*

Engine F's file therefore carries all fourteen classes — 8 subject nouns + 6 response shapes — in
one file, so there is one thing to seed and one thing to verify.

### Namespace for your response shapes

Engine P's outputs are `mesh:*` because they were authored into `mesh_system.ttl`. **Do not copy
that.** A domain extension writing into the platform namespace is a domain file claiming platform
terms, and practically it is an edit to a shared file that other lanes are queued on. Engine F
declares `fin:VarianceDecomposition` and friends in its own namespace, in its own file, still
rooted at `mesh:Response`. **Contract D checks that the URI resolves to an `:OntologyClass` node;
it does not care which namespace supplied it.**

### The three conventions that are not stylistic

Inherited from `idp_extension.ttl`, and each has a measured cost behind it:

1. **`rdfs:comment` ONLY — never `skos:definition`.** The Jena→Weaviate sync UNIONs the two and
   *the last row wins*, so a `skos:definition` silently clobbers the comment. `rdfs:comment` is
   what lands in `Weaviate.OntologyClass.definition`.
2. **The definition IS the recall signal**, written for the CLASS, never for a query.
3. **No sibling-name bleed.** A definition naming a neighbouring class competes for that class's
   traffic — measured on `idp:Pipeline`, which ranked top for a question squarely about
   `idp:Dataset` purely because it said "datasets" twice.

**DISCOVERED — convention 3 is hardest for a standards-derived vocabulary.** IPMDAR defines
control account, work package and WBS element *by reference to each other*; transcribing the
standard's own wording would have every definition naming its two neighbours. The way through:
**define each class by its DISTINGUISHING QUESTION, not by its position in the hierarchy.**
`fin:WBSElement` says "organises the effort by WHAT IS BEING BUILT"; `fin:OBSElement` says
"organises the effort by WHO IS DOING IT". Neither names the other.

### Standard vocabularies: reference, do not redeclare

**DISCOVERED.** ADR-0045 says use FIBO for money primitives. The naive read is "add FIBO's classes
to the TTL". Do not — `setup/prime_databases.py` records why PROV-O itself is *deliberately not
ingested*: W3C-quality generic definitions **vector-outcompete domain classes with weaker
definitions** in the routable pool ("a user asking *who authorized this?* would route to
`prov:Bundle` before `AuthorizationDecision`"), and the meta-ontology filter in
`doc_tools/assets/ontology_assets.py` (`_META_ONTOLOGY_IRI_PREFIXES`) drops every one of them
anyway — which once made `sync_jena_ontologies_to_neo4j` fail with a confusing "zero classes
extracted".

So the FIBO binding is an **`owl:ObjectProperty` whose `rdfs:range` points out of the file**:

```turtle
fin:hasMonetaryAmount a owl:ObjectProperty ;
    rdfs:range <https://spec.edmcouncil.org/fibo/ontology/FND/Accounting/CurrencyAmount/MonetaryAmount> .
```

Costs nothing at routing time, states the mapping for anyone reading the model, adds no class to
the pool.

### `prov:Entity` parents will NOT appear as graph edges — this is expected

ADR-0045 carries the implementer's note and it is worth repeating here because it looks exactly
like a broken ingest: **the ingest does not materialise a `subClassOf` edge to a `prov:` target.**
No such edge exists anywhere in the graph today, including under `mesh:Archetype` and
`mesh:Response`. Your domain classes will be **flat** in Neo4j, precisely as the planning classes
are. Do not "fix" it, and do not verify a parent that is a `prov:` term.

### Verify the file before it goes anywhere near a cluster

```bash
.venv/Scripts/python.exe -c "
import rdflib
from rdflib.namespace import RDF, OWL, RDFS
g = rdflib.Graph(); g.parse('setup/ontologies/finance_extension.ttl', format='turtle')
cs = sorted(str(s) for s in g.subjects(RDF.type, OWL.Class))
print('classes:', len(cs))
for c in cs: print(' ', c)
bad = []
for c in g.subjects(RDF.type, OWL.Class):
    if len(list(g.objects(c, RDFS.comment))) != 1: bad.append(('comment', str(c)))
    if len(list(g.objects(c, RDFS.label)))   != 1: bad.append(('label', str(c)))
    if len(list(g.objects(c, RDFS.subClassOf))) != 1: bad.append(('parent', str(c)))
print('defects:', bad)"
```

**DISCOVERED — `python` is not on PATH in this repo's shell.** Use `.venv/Scripts/python.exe`;
the bare `py` launcher resolves to an interpreter without `rdflib`.

**This is a pre-flight check on the FILE.** It is not a post-condition on the graph — see §8.

---

## §2 — Register the TTL with the prime

The ontology-seed hook (`templates/ontology-seed-job.yaml`) is **not** a generic seeder:
`command: ["python", "scripts/seed_mro_extension_runtime.py"]`. It seeds exactly the MRO
extension. **Your TTL rides the PRIME ingest instead**, and the manifest is a Python list:

`setup/prime_databases.py` → `ONTOLOGIES`, one dict per file:

```python
{
    "domain":  "PROGRAM_FINANCE",
    "name":    "finance_extension",
    "s3_key":  "finance/finance_extension.ttl",
    "path":    "ontologies/finance_extension.ttl",
},
```

**`domain` must match what your verbs register under.** Not cosmetic — the resolver queries by
semantic domain name, and a class whose domain does not match what the resolver asks for gives a
**silent UNKNOWN cascade**. The planning entry carries this warning in-line; it is repeated here
because the symptom is nothing at all.

**Adding to this list is an edit to a SHARED file.** If another lane is queued on the same prime
window, coordinate rather than requesting your own run — the prime ingests every TTL in the list
together, so all the affected files ride the same window whether or not you asked.

---

## §3 — The verbs

**Files:** `agent_fleet/<engine>_agent/{entities,measures,seed,slots,main}.py`.
**Pattern:** `agent_fleet/planning_agent/`.

### The catalogue is ONE table, read twice

`VERBS` in `main.py` is read by the routes and by the registration, so the mesh and the
served surface cannot disagree about which verbs exist. `measures.OUTPUT_URI` is the other
half — one verb, one fixed output type (ADR-0030).

### Descriptions are the routing signal, and the not-clauses are load-bearing

The same rules as the ontology definitions: written for the VERB, never for a query, and no
sibling-name bleed. Say what the verb **OWNS** and what it is **NOT**.

**DISCOVERED — this is harder for a second engine than for the first.** Engine P's twelve
verbs span money, schedule, capability and process. Engine F's six are all about money, and
the words "variance", "spend" and "cost" appear in the natural phrasing of at least four of
them. Every Engine F description therefore carries explicit not-clauses *and* an
`anti_synonyms` list — a field the registration surface already accepts and which nothing in
the planning engine populates.

### Refuse, don't guess — and name the alternative

Three refusals, all of which return an ANSWER rather than an empty set:

| condition | shape | why not the alternative |
|---|---|---|
| subject absent from the model | `422 {"not_in_model": ...}` | an empty row set renders as "none found", a false statement about something that does not exist |
| a mandatory slot missing | `422 {"needs_slots": [...], "question": ...}` | `400 bad params` tells the asker they were wrong without telling them what would be right |
| a ratio with a zero denominator | `None` | `1.0` and `0.0` are both assertions about performance nobody made, and both get charted as real points |

**Build the missing-slot question FROM THE DECLARATION**, never from a typed string —
`slots.refusal_for()` reads the enum values out of the `Literal`, so a fourth EAC formula
appears in the refusal on the same edit that adds it.

---

## §4 — Slot declarations, from day one

**File:** `agent_fleet/<engine>_agent/slots.py`. **Pattern:** `planning_agent/slots.py`
(Lane 1).

A registration has always declared what a verb is ABOUT (`input_uri`) and what it PRODUCES
(`output_uri`) and never what it TAKES. Without declarations the router cannot know a slot is
*missing* — only that nothing cleared threshold — which is why a slot-shaped question surfaces
as `NO_VERB_CLASSIFIED`, an **information** gap wearing a **threshold** gap's clothes.

**DERIVE FROM `inspect.signature`. Never hand-transcribe.** Enum values read out of a
`Literal` cannot drift from it.

### The four kinds, and declaring the ones you don't use

`("spoken-mandatory", "spoken-optional", "handle", "ceremony")`. Engine F uses two.
**Declare `HANDLE_SLOTS = {}` and `CEREMONY_VERBS = set()` explicitly** rather than omitting
them: a reader who finds two of four kinds used cannot otherwise tell whether the other two
were considered or forgotten. Engine F has neither because ADR-0045 Decision 1 makes it
governed *reading* — no scenario handle to inject, no ceremony to supply.

### Three details that each cost somebody a measured failure

1. **`eval_str=True` on `inspect.signature`.** With `from __future__ import annotations`
   every annotation is a STRING, and `Literal["CPI", ...]` arrives as the literal text
   `"Literal['CPI', ...]"` — the enum values reduced to prose.
2. **Unwrap `Optional[X]`, but STOP at a real container.** Lane 1's first rule unwrapped
   `Optional[list[str]]` twice and declared a multi-valued slot a scalar. A router then sent
   the bare string, the measure iterated it, and the engine refused with
   `422 unknown fiscal period(s): F, Y, 2, 6, -, Q, 4` — a message naming CHARACTERS and
   blaming the engine for the declaration's lie.
3. **Declare a `referent` class URI on every spoken `*_id` slot.** Without it the filler
   emits the NAME into an id slot — `site_id="Aurora"` at 0.92 confidence, answered
   `422 unknown site 'Aurora'`, the largest single failure class in the planning corpus.
   The value is the **class URI**, not a kind name, so a consumer compares
   `class_uri == referent` and needs no second map.

### Vocabularies that are DATA, not code

`window` takes fiscal periods, which come from the loaded model. Keep `slots_for` a pure
signature derivation and attach data vocabularies in a separate `with_live_vocabularies()`
that registration calls — registration is the moment both are in hand.

> **FILED, NOT FIXED:** Engine F's `slots.py` is a **second implementation** of Lane 1's
> derivation. The extraction target is `agent_fleet/utils/slot_declarations.py`, imported by
> both under the flat/packaged idiom. It was not done here because `utils/` is shared code
> another lane is in, and because a cross-engine import does not survive containerisation
> (see §5). **A third engine is where this stops being a cost and becomes the defect.**

---

## §5 — The flat/packaged import idiom, and why it is not optional

In the built image **`/app` IS the engine directory**. `agent_fleet` does not exist there;
`utils` is a sibling *top-level* module. In the repo it is the opposite. So every
intra-engine and utils import is written twice, flat first:

```python
try:      # flat in the image (/app)
    import measures
    from slots import slots_for
except ImportError:   # packaged in the repo
    from agent_fleet.finance_agent import measures
    from agent_fleet.finance_agent.slots import slots_for
```

**Getting the order backwards cost Engine P a full roll:** the import failed, the
registration helper became `None`, and **twelve registrations were skipped while the engine
reported perfectly healthy.** `tests/test_agent_modules_survive_flat_layout.py` seals it.

**Check it before you build the image**, because CI will not:

```bash
cd agent_fleet/<engine>_agent && PYTHONPATH= python -c "import main; print(len(main.VERBS))"
```

> **FILED DEFECT 2026-09-11 — THE COMMAND ABOVE FAILS ON UNMODIFIED MASTER. Do not read its first
> failure as yours.** Measured on `73e308e`: it dies at `agent_fleet/planning_agent/main.py:316`
> (`from agent_fleet.utils.version_endpoint import mount_version`) before reaching anything a lane
> changed. With `PYTHONPATH` cleared, a checkout can resolve **neither** the flat name `utils` nor
> the packaged `agent_fleet.utils` — `utils` is only a flat sibling *inside the image*
> (`build-containers.yml:356`). So the check cannot pass here for any engine that imports `utils` at
> module level, and it fails identically whether the import order is right or wrong.
>
> Until it is fixed, reproduce the image's `sys.path` instead — this discriminates correctly and was
> used to verify the slot-declarations extraction:
>
> ```bash
> cd agent_fleet/<engine>_agent && PYTHONPATH=../../agent_fleet python -c "import main; print(len(main.VERBS))"
> ```
>
> Packet: [`runbook-5s-pre-build-check-fails-on-the-baseline`](../plans/runbook-5s-pre-build-check-fails-on-the-baseline.md).
> **The replacement must be shown RED against a deliberately inverted try/except order before it is
> trusted**, or a red that means nothing has been swapped for a green that means nothing.

---

## §6 — Keycloak: the identity, and the law that costs a silent 401

**Realm:** `invincible-agent` (`keycloak.realm`). **You never run `kcadm`.** Adding a service
identity is an edit to `keycloak.serviceClients` in `values.yaml`, in **every** environment —
that ONE list drives both the first-boot realm import (`keycloak-configmap.yaml`) *and* the
realm-reconcile job that runs on every upgrade (a realm import applies at **first boot only**;
before the reconcile job existed, a client added after a realm was imported existed in git and
not in the running Keycloak).

### Three edits, and the third is the one that gets missed

```yaml
# 1. values.yaml -- keycloak.serviceClients
- clientId: "iagent-finance-agent"     # after the IMAGE
  authzId: "svc:finance-agent"         # the entitlement subject
  secretRef: "financeAgentClientSecret"

# 2. values.yaml -- the secret value itself (placeholder in the tracked file)
financeAgentClientSecret: "<placeholder>"

# 3. templates/secrets.yaml -- PROJECT IT TO AN ENV VAR   <-- MISSED TWICE BEFORE
#    (hasKey-guarded, so a deployment can override without editing the chart)
ENGINE_FIN_CLIENT_SECRET: {{ .Values.keycloak.financeAgentClientSecret | quote }}
```

> **Step 3 has been omitted twice, for engine-a and then for engine-p, with the identical
> shape both times:** the client existed in the realm, was reconciled on every upgrade, and
> was **unusable by the only workload that needed it**, because the secret reached no env
> var. *Nothing fails at deploy time* — minting is lazy and OBSERVE tolerates a token-less
> caller — so the first symptom is a 401 at registration, or a registration that silently
> never happens while `/health` stays green.

### THE LAW: identity is an ARGUMENT, never derived from the component name

```python
_mint = engine_mint(client_id="iagent-finance-agent",
                    secret_env="ENGINE_FIN_CLIENT_SECRET")
```

Both the client id and the env var are named **by the caller, at the caller's own site**.

**What deriving it costs.** Engine P's provider registration was first written with the
DEPLOYMENT name copied from a neighbour's block; minting failed **401 silently** while the
fourteen verb registrations beside it succeeded — a half-registered engine whose verbs route
and whose resolver does not. The general form of the same mistake is `mint_service_token()`
reading `REVIEW_STARTER_CLIENT_ID`, which made the **supervisor dispatch as the review
starter**: a general name over specific behaviour.

**Hoist the mint to ONE variable per engine** so there is one place to be wrong rather than
five.

### Registration is routing authority — hence per-engine, not one shared credential

The manifest names the endpoint URL a verb resolves to. Under a shared credential the
registrar learns only that *some* legitimate mesh component called, while *which engine* stays
an unauthenticated payload claim. Sharper: the payload `name=` is **verb-scoped**, so a shared
credential leaves the registrar checking a self-asserted string *finer-grained than any
identity it could verify*.

**Give the identity even when the engine is default-off.** A service that appears later
without one is a service that flips `REQUIRE_TRANSPORT_AUTH` from working to broken.

### Transport auth is a birth rule

```python
_announce_transport_auth(component="engine-fin")
app = FastAPI(**_docs_kwargs(), dependencies=[Depends(_transport_auth("engine-fin"))], ...)
```

Validate what arrives, log the caller posture, **refuse nothing** until
`REQUIRE_TRANSPORT_AUTH` flips. The **announcement string is load-bearing** — the fresh-deploy
gauge reads it, so an engine that takes the dependency but drops the announcement has a real
posture nothing can observe. `_docs_kwargs()` turns `/docs`, `/redoc` and `/openapi.json` off
in deployment (the Starlette-bypass class).

#### REQUIRED — and here is the seal that will catch you

    tests/test_transport_auth_applied_everywhere.py

Three of its checks go red on a new engine that omits any part of the two lines above, and each
names your engine in the failure id:

| check | what a miss looks like |
|---|---|
| `test_inbound_every_engine_carries_the_transport_auth_dependency` | the `Depends(_transport_auth(...))` is absent — nothing validates what arrives |
| `test_announced_every_engine_emits_its_posture` | the dependency is taken and the announcement dropped — **a real posture nothing can observe**, and the fresh-deploy gauge reads that string |
| `test_outbound_no_engine_reimplements_the_mint` | the engine hand-rolls a token instead of using the SDK's |

**THIS IS THE ONE REGISTRY THAT DOES NOT NEED YOU TO REGISTER IN IT.** `_APPS` is built by
GLOBBING `agent_fleet/*/main.py`, so a new engine enters the population by existing. Compare the
ten hand-kept sites in §0, every one of which fails by SILENCE when you forget it: this one fails
by NAME, on the first run, without a row being added anywhere.

**Measured on engine-safety, 2026-09-12.** The engine was born without transport auth and it was
these three checks that said so — not review, and not this runbook. That is the correct order and
it is why this section names the seal rather than merely repeating the rule: **"read the runbook"
was never the guard.** What the prose is for is telling you WHICH red you are about to see, so
you recognise it as your omission instead of debugging it as someone else's breakage.

---

## §7 — Environment variables

Everything reaches the pod through **`envFrom`** — the shared ConfigMap and the shared Secret.
The per-engine `env:` map in `values.yaml` is for exceptions only.

### A container's `env:` OVERRIDES `envFrom` — leave it `{}`

A URL literal in a per-engine `env:` block does not *reinforce* the ConfigMap's templated
FQDN, it **REPLACES** it with whatever you typed. Measured on the live sandbox 2026-08-27:

```
ConfigMap : http://iagent-engine-w.sandbox.svc.cluster.local:8088/query_knowledge
pod env   : http://iagent-engine-w:8088/query_knowledge          <- the literal won
```

The intent was "make the deployment's intent explicit so drift surfaces at review time"; the
effect was silently disabling the `svcDomain` protection for **every engine that had one**.
The ConfigMap is the single source; change the suffix via `global.clusterDomain`.

*(Also watch for a duplicate `env: {}` **after** a populated `env:` in the same block — in
YAML the later key wins, and Engine P's `ENGINE_P_PUBLIC_URL` was silently discarded that
way.)*

### Engine F's full variable list

| variable | source | required? | degraded behaviour if absent |
|---|---|---|---|
| `ENGINE_FIN_PUBLIC_URL` | ConfigMap (templated FQDN) | **effectively required** | falls back to `http://iagent-engine-fin:8096` — a **BARE NAME**, which registers a non-FQDN endpoint into the mesh. Works in-namespace, breaks across, and is invisible until a cross-namespace caller fails |
| `ENGINE_FIN_CLIENT_SECRET` | Secret (§6 step 3) | **required to register** | `engine_mint` raises `KeyError` per attempt → **every verb unregistered, engine healthy** |
| `MESH_REGISTER_ON_STARTUP` | ConfigMap | **required to register** | default `"false"` → registration **skipped entirely**, with one log line. Serving is unaffected, so nothing else notices |
| `MESH_REGISTRAR_URL` | ConfigMap | **required when registration is on** | unset → every registration returns the named failure `unregistered (MESH_REGISTRAR_URL is not set)` and logs `mesh registration: UNREGISTERED`. Nothing is written anywhere: the legacy direct-to-DataHub path is deleted (it reached a RETIRED materialiser — 11 URNs, 0 rows) |
| `REQUIRE_TRANSPORT_AUTH` | ConfigMap | no | unset → **OBSERVE**: inbound callers logged, none refused. This is the intended posture today |
| `CENTRAL_GATEWAY_URL` | ConfigMap | only when `FIN_DATASET_URN` is set | the gateway the mesh client asks for a ticket. Unset with the flag set, engine-fin refuses to boot. It is **not** consulted on the notional path |
| `FIN_DATASET_CONTRACT` | ConfigMap | only when `FIN_DATASET_URN` is set | the id of the contract the read is held to. Unset with the flag set, engine-fin refuses to boot |
| `NEO4J_*` | ConfigMap / Secret | **not read by this engine** | listed so the next reader does not add a driver it does not need |

### The degraded-default law

> `LLM_BASE_URL` was unset for **67 days** and degraded **silently**. The A/B afterwards
> showed it cost zero accuracy — *by luck*, because retrieval was over-provisioned against a
> 27-row pool. The lesson is not "degraded defaults are fine".

**Every degraded default in the table above SAYS SO IN A LOG LINE**, and the two that must
never degrade — the caller's identity on a governed read, and the registration credential —
**raise instead**. A data read that degrades to "unscoped" costs more than an LLM that
degrades to "unused". There is nowhere in `main.py` a standing secret could be read from, so
the degraded mode cannot silently become the privileged one.

### REQUIRED — `/version`, from your FIRST commit

**Not after the demo. The census names a service that does not serve it, and "the fourteenth
service is missing" is a worse first impression than a missing feature.**

One line, next to where you announce transport auth:

```python
try:      # flat in the image (/app)
    from utils.version_endpoint import mount_version as _mount_version
except ImportError:   # packaged in the repo
    from agent_fleet.utils.version_endpoint import mount_version as _mount_version

_mount_version(app, "engine-x")     # the same component name you announce with
```

**ONE HELPER, MOUNTED N TIMES — do not write your own.** A per-service copy is how fourteen
services come to report eleven shapes, and the aggregator then needs a special case per
engine. The payload is fixed: `component`, `repo`, `git_sha`, `built_at`, `image_tag`,
`uptime_s`.

**The sha is BAKED INTO THE IMAGE**, not injected by the chart — `ARG GIT_SHA` in the
Dockerfile, read from `IAGENT_GIT_SHA`. A chart-supplied tag is a claim about what was
REQUESTED; under `:latest` it is not even that. Both are reported, separately, because a
disagreement between them is the finding.

**`unknown` is reported as `null`.** An image built before the stamp existed cannot say what
it is, and a string a consumer would read as a commit is worse than an absence.

Then declare it in `docs/architecture/endpoint_gating_manifest.yaml` — `mount_version` is not
`@app`-decorated in your file, so the manifest entry is the only record a reader has.

---

## §8 — Registration, Contract D, and the ontology seed

### The call

One `register_engine_to_mesh(...)` per verb — the helper takes a single verb, and eight calls
is the honest shape. Plus, for any engine with instance-kind slots, **two provider
registrations**:

* **`mesh:resolveInstance`** — a speaker says "Meridian", not `NP-MERIDIAN`. Without a
  provider the filler emits the name into the id slot.
* **`mesh:enumerateInstances`** — `resolveInstance` scores against something the speaker
  *said*. A slot the phrase never filled has no such string, so **no number of resolve
  providers builds a menu for it.**

### REQUIRED — retry with backoff, and readiness that fails on GAVE UP

**Registration is best-effort by default: the helper catches, logs a warning, and the engine
boots healthy.** So "I rolled it" and "the edge moved" are different claims and only the
second matters. Three things, and the third is the one usually missing:

1. **Retry with jittered backoff** on a background daemon thread. A registrar that is
   starting at the same moment as you is the normal case, not the exception.
2. **Track the state** — `registration_is_ready()` — rather than inferring it from anything.
   The layer that knows is the layer that records.
3. **READINESS FAILS ON "GAVE UP", NOT ON "STILL TRYING".** Those are different states with
   different meanings to a scheduler: still-trying is a pod that will become useful, gave-up
   is a pod that never will. A readiness probe that cannot tell them apart either
   crash-loops a healthy pod or admits a permanently unregistered one.

**A 422 from Contract D is PERMANENT and is not retried** — your classes are not in the graph
yet. Retrying it forever hides a seed-ordering bug behind a busy log.

### REQUIRED — no success line that does not check success

**`✅ Registered` printed on a path that did not register is the single most expensive line
this repo has shipped.** It appeared on the fallback branch, so an engine that failed every
registration logged fourteen ticks and booted green, and the failure was found days later by
counting edges in the graph.

The rule is mechanical: **a log line asserting an outcome must be inside the branch that
CHECKED that outcome.** If you cannot see the check from the line, the line is a wish. This
is the same law as `classify_called` being recorded rather than derived, and as a status
that is `pending` until something flips it — see [[optimistic-defaults-are-dishonest]].

### REQUIRED — every URI in a manifest goes through the prefix helper

**A CURIE in a manifest is a LINT FAILURE, not a runtime tolerance.** `cost:LotCostBreakdown`
does not expand: an unknown prefix passes through verbatim, so the row registers, reports
accepted, and never matches. Nothing errors — the verb is simply never reachable.

Expand on the DECLARING side, through the shared helper, and lint it there. Do not
hand-expand: a second expansion is a second prefix table, and the two agree until someone
adds a namespace to one of them. **This is the third time this defect has shipped**, which
is why it is a gate and not advice.

### REQUIRED — the boot guard: does every class you make findable lead to a verb?

**Two engines shipped without this and both were wrong in the same way. Add it before your
first registration, not after your first demo.**

```python
from agent_fleet.utils.subject_coverage import assert_subject_coverage   # or utils.… in-image

@asynccontextmanager
async def lifespan(app):
    assert_subject_coverage(
        component="engine-x",
        resolvable=_RESOLVABLE,          # classes THIS engine can resolve or enumerate
        verb_subjects=_all_subjects(),   # EVERY subject a verb registers on, primary and secondary
        no_verb_by_design=_NO_VERB_BY_DESIGN,
        not_enumerable=_NOT_ENUMERABLE,
    )
```

It asks two questions that fail in opposite directions and are invisible from each other:

| | the gap | what a person sees |
|---|---|---|
| **dead end** | a class you can RESOLVE that no verb ROUTES on | the resolver succeeds, the router sets a subject, the question dies one hop later — and the answer arrives **from the generalist, wearing the caller's persona** |
| **unroutable** | a class a verb routes on that you can neither resolve nor enumerate | the elicitation offers **free text** where it should offer a menu, because the provider said `unsupported` and the ask read that as a considered refusal |

**Measured 2026-09-04 on an engine that lacked it:** a cost question grounded to
`cost#CostCategory` at 0.96, that class had zero verbs, and the answer came back as the caller's
persona from the catalog — three weeks after the class shipped. Two of five groundable classes
were unserved. **Engine P has no such check either, and it predates the engine that does**, so
this is not one team forgetting.

#### ⛔ IT RAISES. Do not soften it to a warning.

Both failures produce a **working system that answers wrongly.** Every probe is green, `/health`
is green, and the only symptom is three layers away. A warning in a startup log is
indistinguishable from the hundred lines around it and nothing downstream goes red — which is
how a class sits in the grounding pool for weeks.

**And the choice it forces is a real one, not a bug report.** A class that exists only to be
drilled *into* is legitimate — Engine F declares three that way. The check does not demand a
verb; it demands that you say which case you are in, at build time, where it costs a line.

#### The one way to get it wrong

`verb_subjects` must be **every** subject, including any additional ones a verb registers
against (`also_askable_of` and its kin). Pass only the primaries and the guard reports a class
as a dead end while a verb routes on it — **a false red on a check that RAISES stops an engine
that was fine**, which is worse than the gap it guards. Pinned in
`tests/test_subject_coverage.py`.

> **A runbook step is the weaker half of this and is written down as such.** Both engines that
> needed the check had this runbook available. What makes it stick is that the logic is one
> import away in `agent_fleet/utils/subject_coverage.py` rather than something to re-derive —
> and if a third engine ships without it, the honest conclusion is that the step needs to be a
> derived seal over the engine population, not a louder paragraph here.

### CONTRACT D: both ends must PRE-EXIST, and rejection is ATOMIC

The registrar validates that `input_uri` **and** `output_uri` resolve to real
`:OntologyClass` nodes in Neo4j. **A 422 is PERMANENT — the transport does not retry it**,
because the ontology has to be fixed first.

> **The batch is refused WHOLE.** When `mesh#DecisionArtifact` was missing, **all fourteen of
> Engine P's verbs were refused together — and the engine kept serving, healthy, while none
> of its verbs routed.** That failure is invisible to `kubectl get pods` and looks exactly
> like a working cluster until someone asks a question.

The provider registrations need `mesh:InstanceClass`, `mesh:InstanceEnumeration`,
`mesh:InstanceIdentifier` and `mesh:InstanceResolution` to exist too.

**Check before you deploy** — this is what `tests/finance/test_engine_f_contracts.py`'s
`test_every_verb_has_both_ends_of_contract_d_declared_in_the_ttl` does, and it is the only
check available before a prime runs.

### The seed window

Hook order is **`prime(10) → ontologySeed(15) → reregister(20)`**.

```bash
helm upgrade iagent ./helm/invincible-agent \
  --namespace sandbox \
  -f helm/invincible-agent/values-sandbox.yaml \
  --set primeSubstrate.enabled=true \
  --set primeSubstrate.wipe=false \
  --set primeSubstrate.triggerIngest=true \
  --timeout 90m
```

> ### PRECONDITION — the chart AND the image must both carry your change
>
> The prime job runs from the **`dagster-control-plane` image, which bakes the repo**, so your
> TTL and its `ONTOLOGIES` manifest entry ride the IMAGE. Your deployment, secret and
> reregister entry ride the **CHART**. They are two different artifacts on two different
> workflows and **they fail independently**:
>
> ```bash
> gh run list --limit 5   # BOTH must read `completed success` for your commit:
>                         #   Build & Push Container Images   -> the image the prime runs from
>                         #   Release Helm Charts             -> the chart the upgrade installs
> ```
>
> **Engine F's first push had a green image build and a RED chart release** (no `Chart.yaml`
> bump, §10 row 11). Priming on that state would have ingested the finance classes from the
> image while the engine itself was never deployed — the ontology half landing and the runtime
> half silently absent, which is the same split that cost the planning engine twelve 422s,
> arriving from the other direction.

Five things about this command, every one of which has bitten someone:

1. **`--timeout 90m`. NOT 40m — AND 40m IS THE TRAP, not 15m.**

   Dagster's `QueuedRunCoordinator` caps at **2 concurrent runs**, so the wall-clock scales
   with the manifest. **Engine F's run: 17 ingests, Job duration 44 MINUTES.**

   > ⛔ **The inherited advice was "use `--timeout 40m`" — and its own measurement in the
   > same paragraph was 43 minutes.** The recommendation contradicted its evidence and sat
   > uncorrected in the prime playbook and in the first draft of this runbook. **40m sits
   > INSIDE the range that times out.** Adding one TTL to the manifest made it worse: 16
   > ingests → 17.

   **What under-waiting costs:** helm times out, the Kubernetes Job **keeps running and
   finishes**, and the release is left `failed` with the **hook chain CUT** — so
   `reregister(20)` never fires. Concretely, on this run that would have meant: engine-fin
   never registered, engine-p stuck at 15 with its `enumerateInstances` still refused, and
   **helm reporting failure over a prime that had actually succeeded.** Two lanes blocked by a
   timeout, with the substrate half-applied and every component healthy.

   **Over-waiting costs nothing** — helm simply returns when the chain completes. Set it high.
   `90m` leaves headroom for a manifest that grows again, which it will: every new engine adds
   an ingest.
2. **Fast path when the ontology is already ingested:**
   `--set primeSubstrate.triggerIngest=false` → the prime completes in ~40 **seconds** and
   reregister still fires.
3. **`primeSubstrate.enabled=false` DOES NOT "skip the prime and keep the chain".** The
   reregister hook renders under
   `{{ if and .Values.primeSubstrate.enabled .Values.primeSubstrate.reregisterEngines.enabled }}`
   — turning the prime off removes **the tree the hook hangs from**, and helm exits **0
   having done nothing**. To fire reregister you need `enabled=TRUE` with
   `triggerIngest=false`.
4. **`--reuse-values` cannot deliver a chart-default DELETION.** It reuses the last release's
   *merged* values, so a key you DELETE is carried forward and re-applied. Measured cost: a
   fix removing three shadowing `ENGINE_*_PUBLIC_URL` literals was committed, built and
   deployed **three times with zero effect** — the ConfigMap showed the new FQDN, the pod env
   showed the old bare name, every signal said the fix had landed. Either drop
   `--reuse-values` and re-supply the values files (done above), or null the KEY explicitly
   (`--set engineFinance.env.ENGINE_FIN_PUBLIC_URL=null`). **Null the key, never the block** —
   sibling blocks carry other env.
5. **`wipe=false` is load-bearing** and is the default. The wipe path clears Neo4j
   `OntologyClass`, every Weaviate collection, the Jena graphs and the MinIO TTLs. Adding an
   engine is additive and needs none of it. Flip `primeSubstrate.enabled` back to `false`
   afterwards so a later unrelated upgrade does not re-run it.

**Add your deployment to `primeSubstrate.reregisterEngines.deployments`** in the same change
that adds the engine. It was omitted for data-analyst and then again for engine-p, and both
times a wipe+reprime left the engine present and unrouted while **every hook reported
success — the only visible evidence was the pod name not changing.**

### B4a GATE — reregister RESTARTS the engines it covers

Engine P's `PlanStore` is in-memory: a restart destroys every scenario **silently**. Engine F
holds no session state, so it is safe — but the gate is about the whole list, not your entry.
Verify Engine P is empty (`0 scenarios, baseline v0`) before any reregister that covers it,
because "should be empty" and "is empty" are different claims.

### Networking: the endpoint URL is BAKED AT REGISTRATION TIME

`endpoint_url` is written into the mesh as the address a verb resolves to. **A ConfigMap
change is INERT until the engine re-registers.** Use the FQDN via the `svcDomain` helper,
never a bare service name: a bare name resolves differently depending on where the reader
stands, and an endpoint — like a ticket — is consumed somewhere else. The same defect appeared
on the data plane, where a ticket relayed a namespace-local `aws_endpoint_url` resolvable only
where the producer ran.

---

## §9 — Verification: the sequence that actually proves an engine is live

> ### DO NOT VERIFY REGISTRATION BY ASKING THE ENGINE ABOUT ITSELF
>
> `/health`'s `verbs` count reads the engine's **own in-process table**. It returns the full
> number when the mesh holds bare endpoints, when the engine never re-registered at all, and
> when the reregister job was never created — **all three measured.** It would green-light
> exactly the failure it looks like it detects. Engine P's `verbs: 14` was written into a prep
> doc as "the signature that matters most" and struck out the next day for precisely this.
> Engine F's `/health` carries the warning in its own payload.
>
> **DO NOT VERIFY BY COUNTING CLASSES EITHER.** The graph holds every seeded TTL, so a file's
> class count is a pre-flight check on the EDIT, never a post-condition on the GRAPH. And a
> count cannot see misclassification: the right names under the wrong parents counts
> identically and is wrong — which Contract D also cannot see, because it checks existence,
> not classification.

### 1. Verb edges in the graph, BY HOST — is it registered at all, and at the right address?

```bash
kubectl --context edge exec -n sandbox deploy/iagent-engine-e -- python -c "
import os
from neo4j import GraphDatabase
drv = GraphDatabase.driver(os.environ.get('NEO4J_URI','bolt://iagent-neo4j:7687'),
                           auth=(os.environ.get('NEO4J_USER','neo4j'), os.environ['NEO4J_PASSWORD']))
q='''MATCH ()-[e]->() WHERE e.endpoint_url IS NOT NULL AND e.endpoint_url CONTAINS 'iagent-'
RETURN DISTINCT split(split(e.endpoint_url,'//')[1],'/')[0] AS host, count(*) AS edges ORDER BY host'''
with drv.session() as s:
    for r in s.run(q): print(' ', r['host'], 'edges=', r['edges'])
drv.close()"
```

Engine F must show **8 edges** (6 verbs + 2 providers) at the **FQDN** host
`iagent-engine-fin.sandbox.svc.cluster.local:8096`. A **bare** host means it registered before
the URL fix reached it; a **missing** host means it did not register. The credentials are the
pod's own, read from its env by the code it runs — **do not fetch the secret yourself.**

### 2. The verbs BY NAME — Contract D refuses atomically, so a partial set is the shape to watch

```bash
kubectl --context edge exec -n sandbox deploy/iagent-engine-e -- python -c "
import os
from neo4j import GraphDatabase
drv = GraphDatabase.driver(os.environ.get('NEO4J_URI','bolt://iagent-neo4j:7687'),
                           auth=(os.environ.get('NEO4J_USER','neo4j'), os.environ['NEO4J_PASSWORD']))
q='''MATCH ()-[e]->() WHERE e.endpoint_url CONTAINS 'engine-fin'
RETURN e.verb AS verb, e.endpoint_url AS url ORDER BY verb'''
with drv.session() as s:
    for r in s.run(q): print(' ', r['verb'], '->', r['url'])
drv.close()"
```

> ### ⛔ THE VERB IS THE RELATIONSHIP **TYPE**, NOT A PROPERTY — and getting this wrong
> ### produces a by-COUNT check wearing a by-NAME check's clothes
>
> **Measured on this run.** The first version of this query selected `e.verb`. There is no such
> property; the verb name is `type(e)`. Neo4j returned a warning and **eight rows of `None`**:
>
> ```
> count = 8
>   None   None   None   None   None   None   None   None
> ```
>
> **The count was right.** A check that asserted only "eight rows returned" would have passed
> — while verifying nothing about which verbs those were, which is the entire thing the
> by-name rule exists to establish. It was caught only because the `None`s printed; a summary
> line would have hidden it completely.
>
> **THE ASSERTION SHAPE, and it generalises past this query:** a by-name check must assert the
> **names are non-null and match an expected set**, never that rows came back. Rows returning
> is liveness; names matching is identity, and the whole discipline in this section is that
> the two are different claims.
>
> ```cypher
> MATCH (a)-[e]->(b) WHERE e.endpoint_url CONTAINS 'engine-fin'
> RETURN type(e) AS verb, e._input_uri AS input, e._output_uri AS output, e.slots AS slots
> ORDER BY verb
> ```
>
> `_input_uri` / `_output_uri` are underscore-prefixed; `slots` is a JSON string (a Neo4j
> property holds primitives or arrays of primitives, never maps).

**Verified live 2026-08-30** — Engine F's eight, each with both Contract D ends and its
declared slot count:

```
enumerateInstances     InstanceClass                  -> InstanceEnumeration     slots=0
finBurnRate            PerformanceMeasurementBaseline -> BurnRateSeries          slots=2
finEacCalculation      Program                        -> EstimateAtCompletion    slots=3
finFundingStatus       FundingLine                    -> FundingStatusGrid       slots=2
finPerformanceIndices  PerformanceMeasurementBaseline -> PerformanceIndexSeries  slots=3
finVarianceAnalysis    Program                        -> VarianceDecomposition   slots=5
finVarianceDrivers     ControlAccount                 -> VarianceDriverRanking   slots=5
resolveInstance        InstanceIdentifier             -> InstanceResolution      slots=0
```

**Fewer than eight means the batch was refused; go read the registrar's 422.** A `slots=0` on
a *finance* verb would mean the declarations never reached the mesh — the engine would route
and never elicit.

**The providers' `slots=0` is CORRECT and not a gap:** they take a typed request body rather
than declared slots.

### 3. The classes BY NAME AND PARENT — never by count

```cypher
MATCH (c:OntologyClass) WHERE c.uri STARTS WITH 'http://invincible-agent/fin#'
OPTIONAL MATCH (c)-[:SUBCLASS_OF]->(p:OntologyClass)
RETURN c.uri, c.label, p.uri ORDER BY c.uri
```

Fourteen `fin:` classes. **The `prov:Entity` parents will be ABSENT and that is expected** —
no `subClassOf` edge to a `prov:` target materialises anywhere in this graph (ADR-0045's
implementer note). Verify the **names**; verify a parent only where the parent is a `mesh:`
term.

### 4. THE PROVIDER CONTRACT — send the payload the CONSUMER sends, not the one you designed

> **REGISTERED IS NOT PARTICIPATING, and every check above passes while a provider is
> uncallable.** Engine F registered `mesh:resolveInstance` and `mesh:enumerateInstances`,
> showed **8 edges by name, non-null, at the right FQDN endpoint**, answered `/health` green
> and served all six verbs — and **neither provider could be called**:
>
> * the resolver required `text`; Engine O's fan-out sends `{"identifier", "query"}` → **422
>   on every real call**;
> * both providers emitted `identity`; every consumer reads `instance_id`.
>
> **The enumerate half was the SILENT one and it is the one to fear.** The disposition builds
> options from `m.get("instance_id")` and *filters out members lacking it* — so the engine
> answered "here are 5 members" and the consumer built **zero options, with no error
> anywhere.** A perfectly good menu sat one field name away while the ask fell to free text.
> **The louder half was the lucky half:** had only the resolver been wrong, fixing it would
> have looked complete while every menu stayed empty.
>
> **So: exercise each provider with the payload its consumer actually sends, read from the
> consumer's source rather than remembered**, and assert the response keys the consumer
> parses. Better still, drive the real consumer — `decide_disposition` is pure and takes an
> injected enumerator, so a test can feed it your real output and require a populated menu.

### 4b. Declarations spot-checked against signatures — no cluster needed

```bash
curl -s http://localhost:8096/verbs | python -m json.tool | head -60
```

Confirm `method` on `fin_eac_calculation` is `spoken-mandatory`, has three `values`, and has
**no `default`**. This endpoint is *only* good for this; it is not a registration check.

### 5. A routed question, end to end — the only check that covers the whole chain

Ask through the front door, not the engine:

* **"what's the EAC on Meridian"** → must **REFUSE**, naming CPI / CPI_SPI /
  REMAINING_AT_BUDGET. *(This is the demo beat. A number here is a FAILURE.)*
* **"what's the EAC on Meridian using CPI"** → 14,152,381 USD.
* **"why are we over budget on Meridian"** → a decomposition reaching WP-3101.
* **"funding status for Meridian"** → a three-state grid.

### 6. THE PAGE LOAD — presentation bindings do not reach the graph from a deploy

**A named step, because skipping it produces a symptom that looks exactly like a binding bug.**

Verb edges reach the graph when an **engine** starts. `output_uri → archetype` bindings do not:
they are posted by **cortex-ui**, from `assembleCapabilities()`, through a `useEffect` **gated
on `auth.isAuthenticated`** (`cortex-ui src/App.tsx:103` via `src/api/client.ts:635`) — so they
land on an **authenticated browser page load, once per load**, and never from a helm upgrade, a
pod restart, or the reregister hook.

> **Measured, and it is `docs/principles/a-registration-is-not-a-reachable-call.md` row 3:**
> `CANVAS_SEED` shipped in the bundle and sat **registered-in-source and unregistered-in-fact
> for days**, because *nobody had loaded the page.* Every deploy signal was green.

**So: after a correct cortex ship, LOAD THE PAGE AS AN AUTHENTICATED USER BEFORE CONCLUDING
ANYTHING.** A finance card that does not draw is this until proven otherwise.

```bash
# The binding rows, AFTER an authenticated page load. Absent before it, by design.
kubectl --context edge exec -n sandbox deploy/iagent-engine-e -- python -c "
import os
from neo4j import GraphDatabase
drv = GraphDatabase.driver(os.environ.get('NEO4J_URI','bolt://iagent-neo4j:7687'),
                           auth=(os.environ.get('NEO4J_USER','neo4j'), os.environ['NEO4J_PASSWORD']))
q='''MATCH (o)-[r]->(a) WHERE type(r) CONTAINS 'RENDERS' OR r.predicate CONTAINS 'rendersAs'
RETURN o.uri AS output, a.uri AS archetype ORDER BY output'''
with drv.session() as s:
    for x in s.run(q): print(' ', x['output'], '->', x['archetype'])
drv.close()"
```

**The ordering trap, stated because it is the one that wastes an afternoon:** a browser reload
is the trigger, and the BFF log carries the admitted/rejected split from `capability_admission`.
An archetype the backend has no name for is **refused at the door** — so a new archetype must be
in `KNOWN_ARCHETYPES` *before* the frontend advertises it, not after. Four live-view archetypes
were refused on their first registration for exactly that, and that registry was the one nobody
enumerated.

**For Engine F specifically:** only two of six verbs are binding rows today
(`fin:BurnRateSeries → PERIOD_SERIES`, `fin:FundingStatusGrid → SHORTFALL_GRID`); three need
cortex builds and one carries an open question. Until those land, finance answers **route and
return rows correctly and do not draw as their intended cards** — which is a known state, not a
regression. See `[[engine-f-archetype-bindings]]`.

### 6b. THE 200 THAT MEANS NOTHING — and the headless way to trigger a registration

**Measured 2026-09-01. A page load posted 29 capabilities and got this back:**

```
200 OK   {"accepted": 29, "frontend_id": "cortex-ui-desktop", "rejected": []}
```

**Six of them were not in the graph.** All six were Engine F's.

`rejected` counts **admission** refusals only — an archetype the backend has no vocabulary for
(§6's ordering trap). The row then goes on to a real graph registration, and THAT failure is
logged loudly and **never reaches the response body.** So the field named `rejected` reports one
of the two ways a capability can be refused, under a name that reads like both.

**⛔ NEVER conclude a registration landed from the HTTP response. Read the log, then the rows.**

```bash
# THE CHECK THAT ACTUALLY READS. Absent = good; present = named failures, per capability.
kubectl --context edge -n sandbox logs deploy/iagent-cortex-bff --tail=4000 \
  | grep frontend_capabilities_graph_registration_failed | tail -1
```

Each failure names a `reason_class` — `gateway-rejected-REFUSED` is Contract D, and the repair is
the registration, never a direct emit (which only records the same bad claim as audit).

#### The two menus — and why fixing the backend table is not enough

```bash
# rendersAs rows BY frontend_id. Two menus exist and they are not interchangeable.
kubectl --context edge -n sandbox exec -i deploy/iagent-mesh-registrar -- python - <<'EOF'
import json,urllib.request
Q={"query":"{ Get { Predicate(limit:500){ input_uri archetype frontend_id tool_kind } } }"}
r=urllib.request.Request("http://iagent-weaviate:8080/v1/graphql",data=json.dumps(Q).encode(),
                         headers={"content-type":"application/json"})
rows=json.loads(urllib.request.urlopen(r,timeout=60).read())["data"]["Get"]["Predicate"]
by={}
for x in rows:
    if x.get("archetype"): by.setdefault(x.get("frontend_id") or "<none>",[]).append(x)
for fid,v in sorted(by.items(),key=lambda kv:-len(kv[1])):
    print("%-26s rows=%-3d" % (fid,len(v)), sorted((x["input_uri"] or "").rsplit("#",1)[-1] for x in v))
EOF
```

| menu | written by | who reads it |
|---|---|---|
| `cortex-ui-desktop` | the browser POST, converted by the gateway handler | the card selector, for cortex |
| `__system_default__` | `PRESENTATION_CAPABILITIES`, on the presentation agent's OWN startup | the universal fallback for a client with no menu |

A new engine needs rows in **both**, and they come from different places. Getting only the backend
table right leaves cortex on the labelled floor — `KNOWLEDGE_DOCUMENT`, "No content available" —
which is indistinguishable from having no binding at all.

#### ⛔ A NEW NAMESPACE MUST BE IN THE PREFIX MAPS BEFORE ANY BINDING CAN LAND

**This is the one that cost Engine F its cards, and it is invisible.** Both registration paths
expand a compact CURIE to a full IRI before emitting, because the linker MATCHes `:OntologyClass`
nodes that hold FULL IRIs. **An unknown prefix is passed through VERBATIM by deliberate design** —
inventing a namespace would fabricate the phantom class Contract D exists to refuse — so a missing
entry produces no error, no warning, and a Contract D refusal that reads as *"your class is not
declared"* when the class is declared and the LOOKUP is spelled wrong.

Measured for `fin:`: **11/11** endpoints present at their full IRIs, **0** nodes under compact
`fin:`. Add the entry to `agent_fleet/utils/mesh_registration.py` `_IRI_PREFIXES` and
`agent_fleet/presentation_agent/capabilities.py` `_IRI_PREFIXES_FOR_LOOKUP` — and see
`[[a-namespace-is-declared-in-four-places]]` for the other two, one of which is a DELETING path.

#### Registering headlessly — no browser

**Work needs this and a page load is not always available.** The payload must be the frontend's
REAL one, not one written by hand — generate it from the frontend repo so it is what the browser
would send (`npx vitest run src/dump_caps.test.ts` in `cortex-ui` emits exactly the POST body).
Then, from inside the cluster:

```bash
kubectl --context edge -n sandbox exec -i deploy/iagent-mesh-registrar -- python - <<'EOF'
import json,urllib.request,urllib.parse
KC="http://iagent-keycloak:8080/realms/invincible-agent/protocol/openid-connect/token"
tok=json.loads(urllib.request.urlopen(urllib.request.Request(KC,
    data=urllib.parse.urlencode({"grant_type":"password","client_id":"cortex-ui",
        "username":"alice","password":"alice"}).encode(),
    headers={"content-type":"application/x-www-form-urlencoded"}),timeout=30).read())["access_token"]
PAYLOAD=json.load(open("/tmp/caps_dump.json"))   # the generated body, copied in
req=urllib.request.Request("http://iagent-cortex-bff:8090/register_frontend_capabilities",
    data=json.dumps(PAYLOAD).encode(),
    headers={"content-type":"application/json","authorization":"Bearer "+tok})
print(urllib.request.urlopen(req,timeout=90).read()[:300])
EOF
```

**Then ignore what it printed and run the two checks above.** That is the whole lesson of this
section.

### 7. The pod name across a reregister

> **The one check that has caught something twice.** `values.yaml`'s `reregisterEngines`
> comment records a run where *"every hook reported success; the only visible evidence was
> the pod name not changing"* — and it caught the same thing again five days later. **Read
> that comment before running.** It is the shortest true thing written about this hook.

> #### ⛔ POD AGE IS NOT A SORTABLE STRING — and this produces a CONFIDENT READING OF THE
> #### WRONG CONTAINER
>
> **Measured 2026-08-30, verifying engine-fin's roll.** Both pods are up for a moment during a
> rollout, and picking the new one by piping `kubectl get pods` through `sort`/`head` reads the
> AGE column as TEXT:
>
> ```
> iagent-engine-fin-6bc75bf89c-2q49p   1/1   22h    <- sorts FIRST as a string
> iagent-engine-fin-68b5c6fb7f-m2dm7   1/1   52s    <- the one you actually want
> ```
>
> `"22h" < "52s"` lexically, so the probe hit the **old** pod and reported the engine's
> pre-fix behaviour — a green-looking run of a verification that had verified nothing, and a
> reading confident enough to send someone chasing a fix that had already landed.
>
> **The tell was that the result matched the OLD behaviour EXACTLY**, field for field, rather
> than being partly right. A genuinely failed deploy is usually ragged; a perfect reproduction
> of the previous state means you are talking to the previous state.
>
> **Sort by the field that is actually ordered**, and take the last:
>
> ```bash
> POD=$(kubectl --context edge get pods -n sandbox --sort-by=.metadata.creationTimestamp >         --no-headers | grep <component> | tail -1 | awk '{print $1}')
> ```
>
> Or wait for the old pod to terminate before probing at all. **Never `exec` into
> `deploy/<name>` to verify a roll** — it picks an arbitrary ready pod, and during a rollout
> that is a coin flip between the thing you changed and the thing you replaced.

### 8. THE ENTITLEMENT CELL — the step that decides whether a human can reach any of this

**MEASURED TWICE, ON TWO CONSECUTIVE ENGINES, AND THE SENTENCE IS THE SAME BOTH TIMES:**

> *fully deployed and verified — edges by name at the FQDN endpoint, every verb answering —
> and unreachable by every user, because the cell did not exist.*

`policy/groups.yaml` records it for **engine-fin, 2026-08-31**. **engine-cost repeated it
exactly on 2026-09-02**: eleven classes by name, six verb edges by name, all six verbs
answering the consumer's payload, the designed refusal firing — and no human able to ask a
single question, because `PRODUCTION_COST` was in no group.

**REGISTRATION IS NOT ENTITLEMENT.** Steps 1–7 verify the engine joined the mesh. They say
**nothing** about whether anyone can invoke it, and they pass identically in both worlds. An
engine that nobody can reach is Engine B's shape with better paperwork
([ADR-0046](../adr/ADR-0046-langgraph-graphs-as-registered-mesh-verbs.md)).

**So the bar is not met until a persona·domain cell exists in Topaz, readback-gated, for at
least one test user.** Three files on the git rail, and the live write:

| what | where | trap |
|---|---|---|
| the persona | `policy/personas.yaml` | the sync tool **refuses** a grant naming a persona not listed — a positive control against typos. engine-cost's `COST_ANALYST` was caught by exactly this, not by review |
| the domain | `policy/domains.yaml` | **a domain in no group grants nobody anything.** Adding the line alone changes nothing observable |
| the cell | `policy/groups.yaml` + a user in `policy/users.yaml` | the grant is the GROUP; `get_entitlements` walks group→cell |

**The live Topaz write is the human's action** — the agent prepares and validates the rail
(`policy/sync/validate_policy.py`), the human executes and readback-gates it.

**Verify it the way everything else here is verified: by asking whether a routed question
reaches the engine as an entitled caller** — not by re-reading the YAML you just wrote.

---

### On any failure: PASTE, DO NOT RETRY

A blind second run cannot distinguish "transient" from "the thing is wrong", and it destroys
the first run's evidence. On a refused binding the recovery is **not** another prime — read
the rejection: `capability_admission` names the row, the archetype and the reason,
per-capability rather than per-batch.

---

## §10 — Errors hit while building Engine F, and what each one teaches

Recorded because the next engine will meet most of them.

| # | what happened | the general lesson |
|---|---|---|
| 1 | **`engine-f` was already the presentation agent.** Reusing it would have taken `/render_ui` down fleet-wide. | An ADR names an engine in prose; it does not allocate a component name. **§0.** |
| 2 | **`python` is not on PATH** in this repo's shell; the bare `py` launcher has no `rdflib`. | Use `.venv/Scripts/python.exe`. |
| 3 | **The seed's own roundness guard refused 36 rows of a perfectly round seed** — it asserted `% 50_000`, transcribed from the phrase "round multiple of $50,000" in the docstring above it. $75,000 and $80,000 are round and are not multiples of fifty thousand. | **The DATA was right and the ASSERTION was wrong.** A guard transcribed from prose inherits the prose's imprecision. |
| 4 | **Every period returned CPI 0.8367, identical to four decimals, six times** — constant seed factors cannot produce a trend, and the series verb exists *because* the trend is the question. | **A uniform extreme result is the tell.** A flat line is also what a broken instrument returns, so a demo over that data would have been indistinguishable from a bug. Fixed in the SEED, not the verb. |
| 5 | **`resolve_instance("Integration and Test")` returned two exact matches in different classes** — the seed gave one name to a control account, a WBS element and an OBS element. The router abstains on mixed-class ties. | A duplicate label makes a question **unroutable while every component reports healthy**. Now refused by `check_consistency`. |
| 6 | **`fin:FundingLine` — the `input_uri` of a registered verb — answered `unsupported` to enumeration.** | The enumerable set must be **DERIVED FROM WHAT THE ENGINE ROUTES ON**, not from what looked worth listing. `unsupported` is a *legitimate-looking* answer, so an ask falls back to free text believing a provider considered the question. Now asserted at boot from `VERBS`. |
| 7 | **Widening a seed table from 5 columns to 7 moved the BAC out from under `a[4]`.** It raised only because summing a string onto an int throws; two numeric columns would have made the program's budget quietly wrong. | Destructure from the END (`for *_, bac in ...`) or by name. |
| 8 | **`#` is not a comment inside a Go template action.** A per-entry note inside `{{- $engines := list ... }}` breaks the parse. | Notes go in a `{{/* */}}` block above the action. |
| 9 | **`helm template` against bare `values.yaml` fails** on an unrelated pre-existing nil (`dagster.daemon.image.registry`). | Always render with `-f values-sandbox.yaml`. Not your bug; don't chase it. |
| 10 | **A test assertion compared a string to a list and asserted nothing** while passing as "checked". | **Assert on the claim, not its neighbour.** The fix was to hoist `DOMAINS` to a constant so the test compares the registration's own value against the prime manifest, instead of a literal typed twice. |
| 13 | **The inherited `--timeout 40m` was below the measured runtime it cited.** Its own paragraph said the job took 43 minutes. This run took **44** over 17 ingests. | **A recommendation that contradicts the measurement printed beside it survives because nobody re-reads the paragraph.** Under-waiting cuts the hook chain and leaves the substrate half-applied with everything reporting healthy; over-waiting costs nothing. Now 90m. |
| 18 | **The new engine's image was built by CI and absent from the Artifactory mirror** — 15 built, 14 mirrored. Invisible at home; an ImagePullBackOff at work the moment the chart flag is enabled. | **A lesson written beside a list does not maintain the list.** The `planning-agent` entry already carried a comment explaining that engine-p was missed for exactly this reason — and the next engine was missed anyway. Only something DERIVED maintains a list: `tests/test_mirror_covers_the_build_matrix.py` now takes the required set from the build matrix. |
| 17 | **A verification probe hit the OLD pod during a rollout**, because `sort` read the AGE column as text and put `22h` before `52s`. It reported pre-fix behaviour over a working engine. | **Pod age is not a sortable string.** Sort by `.metadata.creationTimestamp` and take the last, and never `exec` into `deploy/<name>` to verify a roll. The tell: the result reproduced the old behaviour EXACTLY rather than raggedly. |
| 16 | **A provider was registered and uncallable.** Wrong request field (`text` vs `identifier`) and wrong response key (`identity` vs `instance_id`) on BOTH providers. Every graph check passed. | **A provider is tested by the payload its consumer sends, not by its registration.** And prefer the failure that shouts: the resolver's 422 was findable, the enumerator's empty menu was not. |
| 15 | **A `yaml.safe_dump` round-trip on a shared manifest destroyed 188 comment lines** while adding 5 rows. | **Edit config-as-documentation as TEXT.** A structural rewrite that preserves semantics can still delete the reasoning, and the diff (1346 ins / 1339 del) hides the loss in its own size. |
| 14 | **A verification query selected `e.verb`, which does not exist** — the verb is `type(e)`. It returned **8 rows of `None`**, and the COUNT was right. | **A by-name check must assert the names are non-null and match an expected set**, not that rows returned. Otherwise it is a by-count check wearing a by-name check's clothes — the exact instrument class this whole runbook is written against, produced by the person writing the section that warns about it. |
| 12 | **The engine image failed to build: no `uv.lock`.** `Dockerfile.agent` runs `uv sync --locked`, which refuses to generate one. Every other matrix job — including `dagster-control-plane`, the prime's image — went green, so the prime could have run against a correct ontology while the engine image did not exist. | **A new engine directory needs the lockfile, not just the manifest.** And note the shape: ONE red job in a 16-job matrix, with the workflow's overall status the only summary. Read WHICH job failed, not whether the run did. |
| 19 | **An OUTER timeout killed a correctly-configured helm client.** `upgrade-sandbox.sh` already defaults `--timeout 75m`; it was invoked as `timeout 600 bash scripts/upgrade-sandbox.sh` and SIGTERMed at ten minutes against a 51-minute prime. | **A CORRECT INTERNAL DEFAULT DOES NOT SURVIVE AN EXTERNAL KILL, and the script cannot defend itself.** The cost is not the lost wait: the hooks complete in-cluster so the substrate looks fine, while (a) the release is left `pending-upgrade` and the NEXT upgrade is refused, and (b) **every hook scheduled after the long one is never CREATED** — the post-prime reregister job simply did not exist, so the engine held six failed registrations with the only evidence being a pod age that never changed. **An under-set timeout is not "waiting less"; it silently drops the tail of the hook chain.** Do not wrap this script in a shorter budget; a trap now names both consequences at the moment of the kill. |
| 20 | **The stuck `pending-upgrade` lock, and what NOT to do about it.** The next upgrade is refused: *"another operation (install/upgrade/rollback) is in progress"*. | **THE FIX IS THE RELEASE SECRET'S STATUS FIELD, NOT A ROLLBACK.** `helm rollback` to the prior revision deletes any resource the new one added — for engine-cost that meant deleting a working, verified engine — and re-runs the hook chain twice more to repair bookkeeping. Patch `sh.helm.release.v1.<release>.v<N>`: set BOTH `.metadata.labels.status` and the `status` inside the gzipped `.data.release` blob, or `helm list` and `helm history` disagree. `failed` is the honest value — helm's operation genuinely did not complete. **Justified only when the state is KNOWN wrong**: resources verified by name, and the lock proven stale (no jobs running). Blob is ~370KB, so `kubectl patch --patch-file`, never `-p`. |
| 11 | **Pushed a `helm/**` change without bumping `Chart.yaml`.** `Release Helm Charts` failed in 10 seconds; the container build was unaffected and green, so a reader watching only the build would have proceeded. | **A chart change that does not move the version publishes NOTHING and reports success at the resolution of "I ran".** The seal exists because this exact omission once shipped engines with no client secret. Watch BOTH workflows on a push, not just the image build. |

---

## Appendix — the complete Engine F change list

Copy this shape. The count is the point: **seventeen** places, of which the four outside the
engine's own directory are the ones that get forgotten.

**New files**

1. `setup/ontologies/finance_extension.ttl` — 14 classes, both Contract D ends
2. `agent_fleet/finance_agent/entities.py` — model + refusal types
3. `agent_fleet/finance_agent/seed.py` — notional data + `check_consistency`
4. `agent_fleet/finance_agent/measures.py` — 6 verbs + `OUTPUT_URI` / `VALUE_LABEL` (the unit is declared in the measure rows: `policy/measure_verbs/*.yaml` say `unit: USD` on a seed row and `unit: contract` on an asset row; boot refuses a money row without one)
5. `agent_fleet/finance_agent/slots.py` — declarations + the declaration-built refusal
6. `agent_fleet/finance_agent/main.py` — app, catalogue, registration, 2 providers
7. `agent_fleet/finance_agent/{Procfile,pyproject.toml,project.toml}` — port 8096 in all three
7b. **`agent_fleet/<engine>_agent/uv.lock` — GENERATE IT, or the image will not build.**
    `Dockerfile.agent` runs `uv sync --locked`, which **requires** a lockfile and refuses to
    create one: *"Unable to find lockfile at `uv.lock`, but `--locked` was provided."* Copying
    a neighbour's `pyproject.toml` does not copy its lock. Run `uv lock` in the engine
    directory, and check the resolved SDK commit matches the other engines' — the pin exists
    so one SDK commit cannot change every engine's auth behaviour at rebuild, and
    `tests/test_lock_coherence.py` polices the drift:
    ```bash
    cd agent_fleet/<engine>_agent && uv lock
    grep -A2 '^name = "iagent-mesh"' agent_fleet/*/uv.lock | grep source   # all must match
    ```
8. `tests/finance/test_engine_f_contracts.py` — the seals
9. `docs/runbooks/adding-an-engine.md` — this file

**Edits to shared files** — 12, 13, 15 and 16 are the ones that get forgotten

10. `setup/prime_databases.py` — `ONTOLOGIES` manifest entry, domain `PROGRAM_FINANCE`
11. `helm/.../values.yaml` — the `engineFinance` block
12. `helm/.../values.yaml` — `keycloak.serviceClients` + `financeAgentClientSecret`
13. `helm/.../values.yaml` — `primeSubstrate.reregisterEngines.deployments`
14. `helm/.../templates/engines.yaml` — the `$engines` list
15. `helm/.../templates/configmap.yaml` — `ENGINE_FIN_PUBLIC_URL` (FQDN via `svcDomain`)
16. `helm/.../templates/secrets.yaml` — `ENGINE_FIN_CLIENT_SECRET` projection
17. `helm/.../templates/NOTES.txt`, `values-sandbox.yaml`, `.github/workflows/build-containers.yml`
17b. **`tests/test_endpoint_gating_manifest.py` `SERVICE_FILES` + `docs/architecture/endpoint_gating_manifest.yaml`.**
    A new engine's routes are **not gate-checked at all** until it is in that hand-kept dict.
    Engine F shipped absent from it, so five routes had no declared gating posture.
    `tests/test_service_enumerations_agree.py` — which exists precisely to cover that dict's
    blindness — **caught it by name**, so the layered guard worked; add the entry and the
    manifest rows it asks for. **Edit the YAML as TEXT**: a `yaml.safe_dump` round-trip
    destroyed 188 comment lines on the first attempt, and in that file the comments are the
    reasoning.
17c. **`scripts/mirror-to-artifactory.ps1` — ADD THE IMAGE, or the work cluster cannot pull it.**
    CI publishes to ghcr; an air-gapped work cluster pulls from Artifactory and **cannot fall
    back to ghcr**. An engine built but unmirrored is an **ImagePullBackOff the moment its
    chart flag is turned on** — on a pod unrelated to whatever the operator is diagnosing.
    **DEFAULT-OFF IS NOT PROTECTION.** `engineFinance.enabled` is `false` in `values.yaml`
    (only `values-sandbox.yaml` sets it true), so a work upgrade renders no pod and the gap
    stays invisible — right up until someone enables it. Mirror first, enable second.
    Add the row as a BARE repo with no tag — `@{ src='ghcr.io/edgy-solutions/invincible-agent/<name>'; dst='edgy-solutions/invincible-agent/<name>' }` — the
    mirror copies only by release digest (`-Release` is mandatory) and tags the copy with the chart
    version; a `:latest` row is refused by `tests/test_mirror_never_copies_latest.py`.
    Also update the inventory comment's engine count, which states a number that drifts.
18. **`helm/invincible-agent/Chart.yaml` — BUMP THE VERSION.** Missed on Engine F's first
    push and caught by the release workflow, which fails loudly on exactly this. **Any change
    under `helm/**` needs it**, and the reason is in Chart.yaml's own comment: eight
    chart-changing commits once landed on 0.3.36 without a bump, `skip_existing: true`
    published none of them **while reporting green**, and a deployment installing "the latest
    chart" got frozen contents with **no `ENGINE_*_CLIENT_SECRET` — so every engine died on
    `KeyError` at mint and registered zero verbs.** An engine addition adds exactly that kind
    of secret, so this is the same failure mode, not a neighbouring one. Check the tag is free
    (`git tag -l "invincible-agent-0.3.*"`) — a bump to an already-published version fails the
    same gate.

**Known gap, FILED not fixed:** the `output_uri → archetype` bindings (`DERIVED_BINDINGS`)
live in the **cortex-ui** repo, outside this one, and land on an authenticated page load (§9
step 6) rather than from a deploy.

> ⛔ **CORRECTED 2026-08-29.** This paragraph originally said Engine F's rows satisfy the
> `PERIOD_SERIES` / `SHORTFALL_GRID` / `INSTANCES_BY_PROPERTY` contracts *"so each binding is a
> one-line addition there."* **That was asserted, not demonstrated, and doing the demonstration
> disproved it for half the engine.** Only **two** of six are binding rows
> (`fin:BurnRateSeries → PERIOD_SERIES`, `fin:FundingStatusGrid → SHORTFALL_GRID`). One fits at
> a cost, and **three are cortex BUILDS**: a tree with no flat archetype, a single measure whose
> method no archetype carries, and a ranking assigned to `INSTANCES_BY_PROPERTY` — an archetype
> that is **not in the projection arm at all** and is semantically a *filtered instance table*.
> The full field-by-field table is `[[engine-f-archetype-bindings]]`.
>
> **The lesson generalises, which is why the error is kept rather than edited away:** an
> archetype's NAME sounding right is not a fit. Read the arm (`_PLANNING_ARCHETYPES`) for
> whether a projection exists at all, then read the contract's fields against your payload's.
> Both checks are ten minutes and one of them is the difference between a binding row and a
> quarter of frontend work.

`fin:VarianceDecomposition`'s archetype is deliberately unchosen — ADR-0045 defers it pending a
payload read, and that read is now done: it confirms the deferral.
