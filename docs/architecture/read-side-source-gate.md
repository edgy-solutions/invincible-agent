# The read side: a piece is read through its sources

Status: design, 2026-12-18. The rule this page applies is ADR-0025's amendment of 2026-12-17
(`docs/adr/ADR-0025-instance-plane-access-control-as-provenance.md`, "Amendment 2026-12-17 — access in a
merged store"). This page says how a read applies that rule. Where the two differ, the ADR wins.

## 1. The per-piece source gate

A piece is anything a read returns from the store: a chunk, a graph node, a figure, a row. A piece is
returned only to a reader who may read **every** source the piece is attributed to.

**Which sources a piece names.** In order:

1. Its explicit source fields: `source_url` and `doc_id`. Each one present as a non-blank string
   counts, duplicates are dropped, and the literal `"Unknown Document"` is not a source.
2. If it has neither, the piece's own `uri`. The piece is then the document, as engine E already
   treats a node.
3. Otherwise the piece has **no attributable source** (§3).

In the BFF this is `_graph_node_sources` in `src/iagent/gateway.py`. Engine W gates a hit on one
source, the first present of `source_url`, `uri` and `doc_id` (`_gate_hits` in
`agent_fleet/weaviate_expert/service.py`), and engine E gates a node on its own uri (`fetch_content`
in `agent_fleet/neo4j_expert/service.py`). The BFF's order differs from both: it asks every
`source_url` and `doc_id`, not the first, and reads the `uri` only when neither is present. So a
piece with a `uri` and a `doc_id` but no `source_url` is gated on its `uri` by engine W and on its
`doc_id` by the BFF. This section governs the BFF's reads. An engine keeps its
own order until its gate is on (§5).

**A declared access label is not a second gate.** A store may declare an access scope on each piece
as a label; the playbook structure contract does (`doc-tools/docs/contracts/playbook-structure.md`).
The gate on this page is `can_read` on the source document, and nothing else decides a read. A
declared label is a pre-filter only: it may drop a piece early, it never admits one, and mapping a
label to what it allows is the PDP's (ruled 12-18). `can_read` on the source still decides.

**The check.** Each source is asked of the PDP as `can_read` on a `document`, for the reader's
`authz_id`:

- the directory's `check` call, the same as engine W's `_can_read_document`;
- a 404 from the PDP is a no;
- the answer is read strictly with `check_answer` (`agent_fleet/utils/pdp_answer.py`).

In the BFF this is `_can_read_graph_source`.

**An authorizer that cannot answer is not a deny.** These cases are an outage, a 503, never a refusal
(rulings of 10-31 and 11-02):

- an unset directory URL;
- an unreachable PDP;
- a non-2xx answer;
- a malformed answer.

A read never turns an outage into "withheld", and it never returns a partial result because the PDP
was down.

**Where the gate is on.** On the BFF's direct graph reads the gate is always on (ruled 12-17); it does
not read `ENABLE_AGENTIC_AUTH`. So are two of engine O's reads (§5). The other engines' retrieval
gates are still behind that flag. Until they are on, a source reaching an answer does not show that
the reader passed `can_read` on it, so a BFF read never relies on an engine having checked.

## 2. Pieces with several sources

The ingest never synthesizes (ADR-0025 amendment §2). A stored piece that is owned by one document
(its id begins with that document's id) has one source: the owning document. Several sources then
arise only when an answer is composed, for example a step from one document with a warning kept from
another by precedence. The composed result needs all of them, under the first rule below.

A piece with several sources is one of the following:

- **A derived or composed piece:** anything built at read time from several pieces, or a node whose
  `source_url` and `doc_id` differ. It needs **all** its sources. One unreadable source withholds the
  whole piece; the reader never gets the readable part of it.
- **A dependent piece:** a figure of a data module. It is attributed to its parent's sources plus any
  explicit `source_url`/`doc_id` of its own, and all must pass. A figure with no source fields of its
  own stands or falls with its data module. It is never checked on its own IRI, because no document
  grant names a figure. In the BFF these are `_figure_sources` and `_all_sources_readable`.
  A node counts as a figure only if it is labelled `Figure`, has no label of a data module, and links
  to no figure itself. That is read each time (`src/iagent/figure_reads.py`). Any other node that a
  data module links to as a figure must pass by its own sources, as a data module does.
- **The same passage or value held by several sources:** it is readable through ANY one of them,
  and the answer cites the source it was read through (amendment §2; ruled 12-18). The text is in a
  document the reader holds. This is the one exception to "all", and it covers only a passage or
  value held whole by each source, never one built from them.

## 3. A piece with no attributable source is refused

A piece that names no source is not read. The PDP is not asked, because there is nothing to ask
about. This is fail-closed by construction. Most graph nodes today carry no source field, so the BFF's
direct graph reads withhold most nodes until the ingest attributes them (amendment §1). That is the
intended state, not a defect of the reads.

## 4. One withheld-content behaviour

What a reader sees in place of a withheld piece depends on the kind of read:

- **A lookup by id** (`/graph/node/{id}`, `/node_details/{id}`): a withheld piece answers exactly as a
  missing one, with the same status and the same body (ruled 12-17; `_graph_node_not_found`). A
  lookup has no answer to be partial, so withheld reads as absent.
- **A list or a set** (a figure list, a dashboard's rows): a withheld member is left out, as if it were
  not in the set. The set carries no count of what was left out.
- **A composed answer** (an answer built from retrieved pieces): no content and no identity of a
  withheld piece reaches the model. The reader is told the answer is partial, in the way the source
  asset's catalog classification allows:
  - the title is shown;
  - **a count only (the default)**;
  - nothing.

  A source not yet cataloged takes the default. Under "nothing" there is no count and no partial
  notice on that source's account (ruled 12-18). The notice goes to the reader with the answer and
  never into the model's input.

  **One bit more, except under "nothing"** (ruled 12-18). The notice may also say that at least one
  withheld piece is a warning, or that a withheld source speaks to a value the answer gives, so that
  the value may be contested. It gives no text, no source, and nothing more about the piece. Under
  "nothing" it says neither.

The by-id rule and the count-only rule do not conflict (ruled 12-18). The count notice belongs to a
composed answer. A lookup, or a member of a list, is withheld as absent.

A reader asks for access per source asset, through the existing HITL grant flow (07-06).

## 5. Inventory — which reads apply this, and where

**The BFF's direct graph reads.** These are the BFF's reads of the graph that carry no caller of
their own: the BFF asks the graph itself instead of an engine that would gate on the reader. Each
one is gated by one of three things: the rule on this page; the route's own check, keyed on the same
id the read uses; or a service caller only. A row is listed here once the PR that applies its gate
has landed; a fixing PR adds its own row.

| Read (`src/iagent/gateway.py`) | Gate |
| --- | --- |
| `GET /graph/node/{node_id}`, `GET /node_details/{node_id}` (`get_node_details`) | this page, §1–§4: every source passes `can_read`; withheld answers as missing |
| `GET /instances_by_property`, `GET /data_module/figures` | this page; a part through `_graph_node_sources`; figures through `_readable_figures`: the data module's own sources (`_graph_node_sources`) first, and none is shown if it has no source or any is unreadable, then each figure's `_figure_sources`, each through `_all_sources_readable`, a figure with no source or an unreadable one left out. The walk from a data module to its figures is `src/iagent/figure_reads.py` |
| `_enrich_sources_with_has_figures` (the answer's sources) | `_readable_figures`, as above, with the caller's own subject; an outage sets nothing |
| `POST /decision_subgraph` (`_decision_layer`) | the class check engine O's `_can_view_class` makes, asked of the PDP by the BFF itself, once per class per request (`_can_view_ontology_class`); a withheld class is left out as missing: its row is dropped, a kept row loses its edge to a withheld neighbour, and a chain stops at its first withheld node; an outage is 503 `authorization_unavailable`, and the ids sent are asked about before the store is read, so a withheld class and an absent one both answer it. A caller with no identity gets what the check allows with no grants. Always on: the BFF does not read `ENABLE_AGENTIC_AUTH`. Engine O's own `_can_view_class` still does, so engine O's reads of a class stay open while the flag is off |
| `_answer_is_newest`, `_rerun_newest_id` | the answer's own check (`_entitled_artifact_rec`, and ownership for a re-run), then ownership of each re-run read (`src/iagent/answer_fold.py`): one the caller does not own counts as missing, and the walk stops there |
| `GET /cases/{id}` (`_read_action_records`), `GET /cases/{id}/action` | the case's own check (`can_view_case`; the delegate check), keyed on the same case id |
| `_read_accepted_origin` (retry, stage, origin write) | the route's caller check; the origin never reaches the response |
| `POST /internal/cases/{id}/summary`, `POST /internal/cases/{id}/action-record` | a service caller only; keyed on the case id; ids only |

**Engine O's two instance reads are always on.** `POST /instances_by_property` and
`POST /page_for_subject` (`agent_fleet/ontology_service/main.py`) keep only the parts and pages the
caller may read (`_keep_documents_caller_may_read`): `can_read` on each one's own IRI as a document,
asked once per IRI per request, with the caller's own bearer, relayed by the BFF and by engine docs.
A withheld part or page is left out with no count; a caller with no verified subject gets none; an
outage is a 503, never a "no".

**The other engines' retrieval gates are still dark.** Each one is behind `ENABLE_AGENTIC_AUTH`, which
defaults to off:

| Engine | Read | Gate |
| --- | --- | --- |
| W (`agent_fleet/weaviate_expert/service.py`) | `retrieve_gated_chunks` | `_gate_hits`, per source document (`source_url`, else `uri`, else `doc_id`) |
| E (`agent_fleet/neo4j_expert/service.py`) | `fetch_content`, `search_manual_text` | `_may_read`, per document uri or source id |
| ontology (`agent_fleet/ontology_service/main.py`) | class reads | `_can_view_class`, per class, not per document |
| docs (`agent_fleet/docs_agent/entitlement.py`) | reviewed doc pages | per page |

Until these are on, §1's last paragraph holds: a BFF read never relies on an engine having checked.
