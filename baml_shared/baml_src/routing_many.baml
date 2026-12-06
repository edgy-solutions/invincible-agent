// Today's two routing functions (contracts.baml: ClassifyDomainIntent, ClassifyPredicate),
// copied verbatim with the smallest edit that lets each return more than one item.
// Architect's ruling 2026-12-06: written as real BAML and replayed through the generated
// client beside today's functions. Nothing in the fleet calls these yet.
//
// `choices` is optional and unused by default: with it absent, each function renders as
// today apart from the edit. It exists so that "keys shown without descriptions" can be
// tested later as its own change: the caller adds bare enum values and passes the
// descriptions here instead.

function ClassifyDomainIntentMany(query: string, domain: string?, choices: string?) -> SemanticResolution[] {
  client MainAgent
  prompt #"
    You are a semantic classifier{% if domain %} for the {{ domain }} domain{% endif %}.

    You do two jobs in one pass:

    JOB A — Classify the KIND.
    Map each separate thing the user's query asks about to exactly ONE
    ontology URI from the permitted values defined in the output format.
    Most queries ask about one thing: then return one item. Return a
    second item only when the query also asks about a different thing
    (another named individual, or another kind of thing). For each item,
    pick the single best-matching URI and assign a confidence score
    between 0.0 and 1.0.

    JOB B — Extract any NAMED INDIVIDUAL, for each item.
    If the query refers to a specific named individual — a catalog asset,
    a code, a data module code (DMC), a tail number, an equipment serial,
    or a quoted or titled name — copy that EXACT token into the
    instance_identifier field, KEEPING any qualifier the user attached to
    it (a schema, dataset or path prefix). Otherwise leave it null.

    Be RECALL-BIASED on Job B: when in doubt about whether something is
    a name vs. a description, extract it. A miss costs more than a
    spurious extraction — the router can verify with the phone book,
    but it cannot recover from an extraction the model never made. Even
    in awkward conversational prose ("so yesterday someone mentioned
    customers_gold or something"), pull the name out.

    CRITICAL: The shape of an identifier (dots, dashes, capitalization)
    is NOT evidence about its kind. Resolve resolved_uri from the
    query's meaning, NOT from the identifier's shape. The phone book
    decides the kind for named individuals later; your resolved_uri is
    your best guess if the phone book has no answer.

    {% if choices %}PERMITTED VALUES, DESCRIBED:
    {{ choices }}

    {% endif %}User query: {{ query }}

    {{ ctx.output_format }}
  "#
}

function ClassifyPredicateMany(
  query: string,
  subject_uri: string,
  subject_reasoning: string,
  domain: string?,
  choices: string?,
) -> PredicateClassification[] {
  // Same client rationale as /resolve's ClassifyDomainIntent: MainAgent has
  // Ollama as its terminal fallback, so this works on sandbox (no
  // OpenRouter / OpenAI key) and in production (cloud LLM via the
  // configured fallback chain). The constrained-enum return + UNKNOWN
  // value let BAML handle the "nothing fits" case cleanly.
  client MainAgent
  prompt #"
    You are the predicate classifier for an SPO routing layer. The
    upstream subject classifier already placed this query against a
    registered OntologyClass. Your job is to pick, for each separate thing
    the user asks about this subject, the ONE predicate (verb) from the
    permitted list below that best operates on a subject of that class,
    given the user's intent. Most queries ask one thing: then return one
    item. If nothing fits, return one item with UNKNOWN.

    The permitted predicate list is injected as a strict enum in the
    output format. You may NOT invent a verb IRI; select one of the
    given values or "UNKNOWN" if none fit.

    USER QUERY:
    "{{ query }}"

    RESOLVED SUBJECT:
    Class IRI:    {{ subject_uri }}
    Why:          {{ subject_reasoning }}

    {% if choices %}PERMITTED PREDICATES, DESCRIBED:
    {{ choices }}

    {% endif %}{% if domain %}DOMAIN:
    {{ domain }}

    {% endif %}GUIDANCE:
    - The subject is a STRONG signal. A verb whose description says it
      operates on catalog assets does NOT belong on a WorkInstruction,
      even if the verb name and the query share the word "describe".
      Lexical proximity is not correctness; substrate fit is.
    - **Inheritance counts as substrate fit.** A candidate's description
      may include a phrase like "compatible with subject via inheritance
      (idp:Table ⊆ idp:Dataset)". That phrase is a GUARANTEE from the
      ontology graph that the verb's typed input is an ancestor of the
      resolved subject in the subClassOf hierarchy. Treat such a
      candidate as a valid substrate fit — do NOT refuse it just because
      the verb's input_uri string differs from the subject_uri string.
      The graph already validated the relationship; you only need to
      validate intent (does the user's query actually match what this
      verb does).
    - When you do refuse with UNKNOWN, the reasoning must name the
      specific intent mismatch (e.g., "the user asked for cost data,
      not lineage"). Do not refuse on a substrate string mismatch when
      an inheritance phrase is present.
    - If subject_uri is "UNKNOWN", the upstream classifier could not
      place the query — pick the verb that best matches the raw query
      and lower confidence accordingly.
    - confidence_score is your own assessment of how well the verb fits.
      Below ~0.4 the supervisor will fall back to a generalist agent;
      above that, the specialist gets dispatched.
    - reasoning: one sentence. If you reject substrate mismatches, say
      so explicitly so the operator can act on the signal.

    {{ ctx.output_format }}
  "#
}
