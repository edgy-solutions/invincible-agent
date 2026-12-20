# The manuals-and-playbooks read side

Status: design, revised 2026-12-20 with the architect's rulings U1–U6 (2026-12-18) and M1 (a) of
Lane 74's merge design. Nothing on this page is built yet. It builds in the engine order of §5.

- **What is stored.** The store's shape is `doc-tools/docs/contracts/playbook-structure.md`. This
  page calls it "the structure contract" and does not restate it.
- **Who may read what.** That rule is `docs/architecture/read-side-source-gate.md` ("the gate
  page"), which applies ADR-0025's amendment of 2026-12-17.
- **This page** says how the pieces are retrieved, ordered and shown, and which engines change, in
  what order.

## 1. What a read returns

These are the structure contract's pieces: section, procedure, step, warning (typed `warning`,
`caution` or `note`, or `untyped`, or `proposed`), tool mention, term, and chunk.

They are found in two steps:

1. **Search.** A semantic search over the vector rows finds the entry points. There are three kinds
   of row: the section chunk, the procedure row (its steps together with every warning attached to
   them), and the term row.
2. **Expand.** The graph walks out from each hit along the contract's edges: a section has
   procedures, a procedure contains steps, a step requires tool mentions, and a warning attaches to
   its step, procedure or section.

Three rules hold on every read:

- **A step never leaves without its warnings.** The procedure row already carries them. An
  expansion that returns a step also returns every warning attached to that step, to its procedure
  and to its section.
- **Canonical tool and term nodes are never returned as content.** They carry a name and nothing
  else. A read uses them only to find the mentions aligned to them, and the conflicts between those
  mentions.
- **Manuals are read as they are stored today until they move onto the shape** (structure contract,
  ruling 1). The edge names are shared, so a query written for this shape reads a manual once it
  moves. The first build is tested on playbook fixtures: `doc-tools/tests/fixtures/playbook/`, plus
  the structure fixtures with one case per conflict type.

**Reviewed doc pages are one more source in this store** (M1 (a), ruled 2026-12-19). doc-tools
ingests them like any other document. Each page is its own source asset and is gated like any other
source (§2). There is no second store and no second gate for them.

## 2. The gate on each piece

Every piece goes through the gate page, §1–§4.

- **Source.** A piece belongs to exactly one document, so its source is that document's asset: the
  playbook's asset id, the manual's document id, or the doc page's asset id. The check is
  `can_read` on that asset id. A commit or a revision is provenance, not the access object. A grant
  is per asset (ADR-0025 amendment §1), so keying the check on a commit would make every new commit
  read as withheld until a new grant named it.
- **No source, no read.** A piece with no attributable source is refused, and the PDP is not asked
  (gate page §3).
- **Pieces are gated before the model sees them.** The model therefore only ever sees readable
  pieces. An answer the model composes from several pieces needs all of their sources, and that
  holds by construction. Nothing on the read side writes a piece from two sources.
- **The gate is on for these reads from their first build** (U4, ruled). It does not follow
  `ENABLE_AGENTIC_AUTH`.
- **Identities are gated too.** A search or a walk returns no identity of a withheld piece: no id,
  no title, no edge to it. A "conflicts with" edge to a withheld piece is not followed and is not
  reported.

**The access scope** (U1, ruled). The structure contract puts an access-scope label on every piece.
It is declared, never inferred, and only ever narrowed.

- The label may be used only as a pre-filter on the vector search. A pre-filter can drop a row
  early. It never admits a row.
- The PDP maps a label to what it allows. The read side does not interpret a label itself.
- `can_read` on the source asset remains the only thing that decides a read. A row the pre-filter
  keeps is still checked.

**Review status.** doc-tools has built the review ledger
(`doc-tools/docs/contracts/playbook-structure.md` §13). It sits apart from the graph and the vector
store. Its entries are keyed on piece id and text hash, and for one piece and hash the latest
entry (the highest sequence number) wins. When a ledger is configured, the ingest reads it and
stamps `review_status`, `reviewer_role`, `reviewed_at` and `review_chosen_type` on the row of each
piece that needs review. Today none is configured (§13, open item 6). A changed text has a new
hash, so it reads as `unreviewed`.

- `rejected` is removed before precedence. It is a filter, not a rank.
- `unreviewed` is shown, and marked.
- A `proposed` warning is shown, marked as proposed.
- From the first build, the read filters on the stamped row. A row stamped `rejected` is never
  served.
- A stamp is only as new as the last ingest. A rejection recorded after that ingest does not reach
  the row until the document is ingested again. The structure contract leaves this open (its §13,
  open item 2). A rejected piece is never shown, so a stamp alone is not enough. This page therefore
  also keeps a read-time check: before a piece is served, the read asks the ledger for the latest
  entry on that piece id and text hash. doc-tools owes the read interface for this check (§5,
  step 0). It is a read-only lookup by document, like the ingest's hook. If the ledger cannot be
  read, the piece is withheld, never served. An unread entry could be the rejection, which is why
  §13 fails a document on a malformed entry instead of skipping it. Until that interface exists, a
  later rejection takes effect only at the next ingest (R1 in §7).
- No piece needs review yet, because no model extraction exists (structure contract §13, open
  item 1). Today no row is stamped `rejected`.

How a reviewed doc page's status is shown is Lane 74's M2, which is not ruled. Until it is, this
page says nothing about it.

## 3. Precedence, when pieces disagree

Precedence orders pieces that align to the same canonical tool, term or procedure and are joined by
a "conflicts with" edge. It runs **after the gate**, over readable pieces only (structure contract
§4, ruling 5):

1. **Authority of the source.** A manual outranks a playbook on technical values: limits, tools,
   sequences. The rank is declared per source in doc-tools' source configuration, so it must reach
   the reader as a property of each piece. *This is owed by doc-tools.*
2. **Review status.** Approved outranks unreviewed. A rejected piece is never shown (§2).
3. **Specificity.** A piece naming the exact system outranks a general one. The structure contract
   does not yet say how "names the exact system" is measured. Until it does, this step decides
   nothing and the order falls through to recency. *This is owed by doc-tools.*
4. **Recency.** The later commit date.
5. **Otherwise unresolved.** Both pieces are shown, marked as disagreeing, and the conflict is
   reported for a person to rule (doc-tools ADR-0111: a disputed value is a packet, not an edit).

**Precedence never removes a warning.** If a lower-ranked piece carries a warning the winner lacks,
the warning is shown with the winning step. Only review removes a warning: a `proposed` warning that
a reviewer rejects.

**The gate runs before precedence, so a withheld piece cannot outrank a readable one.** A reader who
cannot read the manual sees the playbook's value as the only one, under the partial notice of §4.
That notice may say the value may be contested (U3, ruled), on the terms of §4.

## 4. Withheld pieces and the partial notice

This section applies the gate page §4 ("a composed answer") to this store.

- **No content reaches the model.** A withheld piece contributes no content and no identity to the
  model's input.
- **The reader is told the answer is partial.** The notice travels with the answer to the reader,
  and never into the model's input.
  - By default it gives a count. Per the gate page, the source asset's catalog classification may
    allow the title instead, or nothing.
  - **The count counts withheld sources, once each** (U5, ruled; ADR-0025 amendment §3). Several
    withheld pieces from one source count as one. The count is then stable across chunking. A
    source classified "nothing" adds nothing to the count.
- **One bit more, except under "nothing"** (U2 and U3, ruled; gate page §4). The notice may also
  say:
  - that at least one withheld piece is a warning (U2), so that a reader knows to ask for access
    before acting; and
  - that a withheld source speaks to a value the answer gives, so that the value may be contested
    (U3).

  Either one gives no text, no type and no source. A withheld source classified "nothing" adds
  neither.

## 5. Which engines change, in order

Each step is its own PR, tested on the playbook fixtures, and lands only after the one before it.

| # | Where | Change |
| --- | --- | --- |
| 0 | prerequisites | The gate page and its BFF gates have landed. doc-tools builds the structure ingest on fixtures, ingests the reviewed doc pages as a source (M1 (a)), and owes the rank property (§3.1), the specificity measure (§3.3) and the ledger's read interface: the latest entry for a piece id and text hash, read-only (§2). |
| 1 | ontology (`setup/ontologies/mesh_system.ttl`) | `mesh:PlaybookArtifact`, its own PR (§6). The piece classes and the alignment and conflict edges come with step 3. |
| 2 | engine W (`agent_fleet/weaviate_expert`) | Reads the procedure row and the term row. Gates each row per source with the existing per-document check, always on (U4). Uses the scope label as a pre-filter only (U1). Drops a row stamped `rejected` (§2). |
| 3 | engine E (`agent_fleet/neo4j_expert`) | Walks out from the hits along the contract's edges. Returns warnings with every step. Gates content and identities on every hop, follows no edge to a withheld piece, and drops a piece stamped `rejected`. Once the ledger's read interface exists, it also checks the latest entry at read time (§2). |
| 4 | a pure function in `agent_fleet/utils` | Precedence: readable pieces in; ordered, marked and disagreeing pieces out; warnings kept. Tested alone against the conflict fixtures. Engine E calls it. |
| 5 | BFF (`src/iagent/gateway.py`) | Carries the partial notice to the reader beside the sources event, outside the model's input: the count once per source, and the one bit of §4. |
| 6 | cortex-ui (sibling repo) | Shows typed warnings, the disagreeing, proposed and unreviewed marks, and the partial notice. |
| 7 | docs engine (`agent_fleet/docs_agent`) | Retires once the doc pages are read from this store (M1 (a)). It retires after steps 2–5 serve the doc pages, never before. |

Engines that do not change:

- **The ontology service.** New classes are read through its existing per-class check.

## 6. The playbook class

doc-tools registers the playbook kind with the output `mesh:PlaybookArtifact`. It keeps that output
listed as a phantom, and writes no triples, until a TTL declares the class
(`doc-tools/docs/contracts/playbook-kind.md` §8). The parent class is `prov:Entity` (U6, ruled):

- **Not under `mesh:PDFArtifact`.** A markdown file cloned from git is not PDF-shaped.
- **Not a direct child of `mesh:Artifact`.** That tree is what a user drops at the ingestion door.
  `tests/test_ingest_content_kind_tree.py` pins its direct children to exactly the file kinds the
  door accepts, and a playbook arrives by clone, not at the door.
- **A subclass of `prov:Entity`.** This is how `training:Course` is declared in
  `setup/ontologies/training_extension.ttl`, for a kind that also does not come through the door.

Before the class PR:

- **The IRI.** doc-tools writes its target class under a different namespace from this repo's
  `mesh:` prefix, and it does so for every kind it registers, not only this one. The class PR first
  confirms how a registered output resolves to this TTL, so that the class lands under the IRI the
  row names.
- **What the class does not do.** It does not lift the playbook kind's hold. It also does not add
  the overlay row that `doc-tools/docs/contracts/playbook-kind.md` §8.2 also owes. That row is
  a separate PR.
- **Getting it to the cluster.** The class reaches the cluster only with an ontology refresh, and
  that is a prime, which waits for its own authorization.

## 7. Rulings

| # | Question | Ruled (U1–U6 2026-12-18; M1 2026-12-19) |
| --- | --- | --- |
| U1 | Does the access-scope label take part in a read, and who maps a label to the PDP? | A pre-filter only. It never admits. The PDP maps labels. |
| U2 | Does the partial notice say that a withheld piece is a warning? | Yes, one bit, and not at the "nothing" level. |
| U3 | Is a readable value marked as possibly contested when a withheld source speaks to it? | Yes, on the same terms as U2. |
| U4 | Are these reads gated from their first build, independently of `ENABLE_AGENTIC_AUTH`? | Yes. |
| U5 | Do several withheld pieces from one source count once? | Yes, once per source. |
| U6 | The parent class of `mesh:PlaybookArtifact`. | `prov:Entity`. |
| M1 | Where reviewed doc pages are read from (Lane 74's merge design). | (a): one source in this store, gated like any other. The docs engine retires (§5, step 7). |

Not ruled:

- **R1.** When a review verdict is recorded after the ingest, should it reach readers at read time, through the ledger check above, or only at the next ingest? doc-tools leaves it open (`doc-tools/docs/contracts/playbook-structure.md` §13, open item 2). This page proposes read time, because a rejected piece is never shown.

Lane 74's M2 to M7 are not ruled. M2 (how a reviewed doc page's status is shown) touches §2 and is
taken in a later revision when it is ruled.
