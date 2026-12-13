"""The walk census: sheet questions, their expectations, and what a live run must assert.

PURE. No network, no cluster, no clock. `scripts/walk_census.py` is the runner that fires these
rows at a deployed fleet; everything here can be sealed without one, which is what lets the
derivation be checked on a laptop and the *answers* be checked against a sha.

── THE DERIVATION, AND WHY IT IS TWO-DIRECTIONAL ───────────────────────────────────────────────
`docs/measurements/walk-census.yaml` stores each question's text. The sheet also stores it. That
makes the census a MIRROR of the sheet, and a mirror is the shape this tree has been bitten by:
both sides complete and correct on their own terms, with the relation between them asserted
nowhere. A row present in one and absent from the other is invisible to every per-side check.

So `reconcile` quantifies BOTH ways:

    sheet prompt with no census row   -> MISSING_ROW      (a question nobody runs)
    census row whose text has drifted -> DRIFTED          (running text nobody asks)
    census row pointing past the end  -> INDEX_OUT_OF_RANGE

and a sheet that does not exist yet yields neither — its rows are BLOCKED, which is a red with a
named reason rather than an absence. That distinction is the whole point: a skip is a test that
did not run, its reason is a claim, and the tell is a skip count that never moves.

── THE PARTITION ───────────────────────────────────────────────────────────────────────────────
Every row is in exactly one state: RUNNABLE, or BLOCKED with a reason. There is no third bucket
and nothing is dropped. `partition` raises on a row that is neither, rather than letting an
undecided row fall out of both lists and out of the census.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from iagent_pure.engine_abstain import ABSTAINED
from iagent_pure.generalist_fallback import (
    FALLBACK, FALLBACK_FIELD, REASON_FIELD, answered_by_generalist, missing_disclosure,
)

#: The prompt form a walk sheet uses, and the ONE place it is written down.
#:
#: Identical to the regex in `tests/cost/test_the_walk_sheet_resolves_to_cost_lots.py`, which has
#: parsed the cost sheet since 2026-09-11. Sharing the FORM rather than copying a list is the
#: difference between deriving a population and sampling it — and the sheets 74, 91 and 5f are
#: writing tonight are being written to this shape precisely so one parser reaches all four.
PROMPT_RE = re.compile(r'^> \*\*"(?P<q>[^"]+)"\*\*', re.MULTILINE)

#: Every disposition a row may accept. A row's `dispositions` must be a non-empty PROPER subset:
#: a row accepting all four asserts nothing about what happened and would stay green through
#: any behaviour change at all.
#:
#: ⚠ WIDENING THIS TUPLE DEMOTES THE PROPER-SUBSET GUARD BELOW IT, AND THAT GUARD'S SEAL CANNOT
#: SEE IT. `test_a_row_accepting_every_disposition_is_refused` builds its catch-all row by calling
#: `list(DISPOSITIONS)`, so it keeps passing after a widening — correctly: the guard does still
#: refuse a true catch-all. What it cannot notice is that the guard's REACH shrank. Before
#: `abstained` existed, a row accepting `[drawn, slot_required, task_requested]` was refused as
#: vacuous; those three are now a proper subset and load fine, asserting only "not an abstain".
#: That is a weaker assertion rather than a false one, so this is recorded and not patched — but
#: whoever adds the fifth member should know the guard gets cheaper every time, because a derived
#: seal reports its guard's RULE and never its reach. (Every row in the sheet accepts exactly one
#: disposition today, so nothing is currently leaning on the slack.)
#:
#: THE FIFTH MEMBER ARRIVED THE SAME DAY: `fallback`, below. The paragraph above was written as a
#: warning and is now a measurement, so it gets a number rather than a caution — a warning about a
#: hazard is a claim that the hazard is refused, and this one was not. The proper-subset guard's
#: reach is now: it refuses a row accepting all FIVE, and accepts the 30 four-member subsets that
#: were refused when the tuple had four. Still not false, still weaker. The seal asserts the count
#: of rows leaning on the slack is ZERO, which is the part that would actually bite.
#:
#: `task_requested` IS NOT `task_created`, AND THE NAME IS THE WHOLE POINT.
#:
#: The engine's payload carries a `review_request` block — kind, task_id, audience, title. That is
#: the engine ASKING for a task. The row in `human_tasks` is what the workflow engine CREATES when
#: the definition triggers on that output. They are different acts by different components, and
#: the architect split them deliberately on 2026-09-19: the card is cortex's, the task row is 74's.
#:
#: This runner reads the ARTIFACT, so it can see the request and cannot see the row. Calling the
#: observable half `task_created` would make the census assert what the WRITER decided and report
#: it as what the STORE did — a recording double, and the most confident kind of wrong. So the
#: disposition is named for what is actually observed, and the database row stays out of scope
#: rather than being faked into it.
#:
#: `abstained` — ADDED 2026-09-26, and it is the disposition this instrument was MISSING rather
#: than one the fleet gained. An engine that declines to answer (docs_agent's `explain` when no
#: page explains the subject) returns `abstained: True`, and nothing read it: the supervisor
#: stamped `route_status: "matched"` and this runner, seeing a component with no rows, scored a
#: correct refusal as `drawn`. Row `docs-how-do-i-roll-a-service-abstains` says in words that
#: `drawn` "would be the defect here" — so the sheet named the defect before the vocabulary could
#: express it. See `iagent_pure.engine_abstain`, which both sides now call.
#:
#: `fallback` — ADDED 2026-09-26, ruled the same day. The generalist answering because nothing
#: matched is CORRECT routing (ADR-0008), and it draws a card, so it scored `drawn` — a verdict
#: that is true, passing, and says nothing. Three of the four docs rows reported as passing on
#: disposition while being answered from the maintenance ontology. This is the sibling of
#: `abstained` in every respect: a fact the wire already carried (`fallback: true`, a structured
#: `fallback_reason`, `provider: engine_a_fallback`) that no consumer read. See
#: `iagent_pure.generalist_fallback`.
#:
#: `refused` -- ADDED 2026-10-09, ruled. The VERB returned a NAMED refusal: a payload carrying
#: `refused: true` and an `outcome` word (`hazard_closed`, `not_assessed`, `source_unavailable`).
#: It is not `abstained` (the engine declined to answer a question no page explains) and not
#: `slot_required` (a mandatory input was missing, which is an ELICITATION). The first two rows
#: to need it were safety Q9 and Q11, which had been filed under `abstained` as the nearest word.
REFUSED = "refused"

#: The key a refused card carries its envelope under. THE NAME IS PRESENTATION'S
#: (`agent_fleet.presentation_agent.main.REFUSAL_FIELD`); this package may not import agent_fleet,
#: so the two are tied by `tests/test_the_refused_disposition_is_read_not_assumed.py`, which reads
#: the producer's source as text. The client never sees an engine's verb body, only the card, so
#: this is the one place a refusal can be read from.
REFUSAL_FIELD = "refusal"

DISPOSITIONS = ("drawn", "slot_required", "task_requested", ABSTAINED, FALLBACK, REFUSED)

#: Where a card's rows live, per archetype. `DELTA_SET` calls them `effects` — its contract's
#: word, not a synonym chosen here. Sealed against engine-cost's own table so the two cannot
#: drift; see `tests/test_the_walk_census_is_derived_from_the_sheets.py`.
#:
#: ⚠ THE THREE FINANCE ARCHETYPES BELOW WERE MISSING, AND THEIR ABSENCE SCORED AS A FLEET
#: DEFECT. Added 2026-09-19 (lane 91) after the lexical baseline filed three finance rows under
#: "0 row(s) under None" and a partition headed "FOUR finance rows fail on payload shape or row
#: count". They did not. `judge` looked the archetype up here, got `None`, counted zero, and
#: printed a floor failure — and `None` in that message is the KEY it never found, not an
#: archetype the fleet failed to produce.
#:
#: MEASURED AGAINST THE LIVE FLEET at `c0005142`, all three drawn with the right archetype and
#: exactly their floor: VARIANCE_TREE 1 row, SHORTFALL_GRID 18, COMPETING_MEASURES 3 (the last
#: carrying `lowest_value`/`highest_value`, the pair its contract reads). Engine-fin's own wire
#: returns the same counts from a deterministic offline seed, so both ends agree and the gap
#: was only ever here.
#:
#: HOW IT SURVIVED A SEAL THAT EXISTS FOR EXACTLY THIS. `test_the_row_key_map_agrees_with_
#: engine_costs_own_table` compares `set(theirs) & set(ROW_KEY)` — the OVERLAP. It asserts the
#: shared archetypes agree and is SILENT about an archetype missing from this table altogether,
#: which is the only way the bug could happen. The guard ran, its premise held, and it answered
#: a weaker question than the one it was written for. The new seal beside it asks the question
#: this table actually has to satisfy: every archetype any census row puts a floor on is keyed.
ROW_KEY = {
    "CONTRIBUTION_RANKING": "rows",
    "MULTI_SERIES": "rows",
    "DELTA_SET": "effects",
    "STEP_LADDER": "steps",
    # Only the DOCS rows carry this archetype (confirmed against walk-census.yaml). Engine-docs'
    # card carries `pages`, not `sections` — presentation passthrough, ab9b2a4e.
    "KNOWLEDGE_DOCUMENT": "pages",
    # ── ENGINE F (FINANCE). Keys confirmed twice over: against the live post-projector
    # payloads, and against the projector's own `_PROJECTED_ARCHETYPES`, which is the
    # authority on which key a projected card carries.
    "VARIANCE_TREE": "rows",
    "SHORTFALL_GRID": "rows",
    "COMPETING_MEASURES": "rows",
}

MISSING_ROW = "MISSING_ROW"
DRIFTED = "DRIFTED"
INDEX_OUT_OF_RANGE = "INDEX_OUT_OF_RANGE"


#: WHICH FRONTEND ASKS, and it is part of the question's identity rather than transport detail.
#:
#: MEASURED 2026-09-19, after this census spent a run reporting a healthy fleet as broken. The
#: same question, same persona, same domains, differing ONLY in this field:
#:
#:     frontend_id=None                -> KNOWLEDGE_DOCUMENT  source=refused
#:     frontend_id='cortex'            -> KNOWLEDGE_DOCUMENT  source=refused
#:     frontend_id='cortex-ui-desktop' -> CONTRIBUTION_RANKING  source=registered
#:
#: `live_view_requires_registration` — "the archetype decision is valid only against the render
#: menu of the client that will render it" (ADR-0017 amendment, on `InterviewRequest`). A caller
#: that registered no menu gets the labelled default, and a live view is REFUSED there. That
#: refusal is correct; asking without a frontend and then scoring the archetype is not.
#:
#: A walk sheet describes what a PERSON SEES IN THE BROWSER, so the census must ask as the
#: browser does or it is not walking the sheet. Declared in the census file, never defaulted
#: silently here — a row asserting an archetype against an unstated menu asserts nothing.
DEFAULT_FRONTEND = "cortex-ui-desktop"


@dataclass(frozen=True)
class CensusRow:
    id: str
    sheet: str
    sheet_index: int
    question: str
    user: str
    persona: str
    domains: tuple[str, ...]
    frontend_id: str
    expect_verb: str | None
    expect_archetype: str | None
    min_rows: int
    dispositions: tuple[str, ...]
    expect_task: dict[str, Any] | None = None
    #: How many option chips the refusal must offer. The sheet's expectation for a
    #: mandatory-slot ask is a MENU, not a text box — an ask with an empty menu is a
    #: refusal the walker cannot answer, which is a worse outcome than a wrong card.
    expect_options: int = 0
    blocked: str = ""
    #: The `outcome` word a `refused` row expects (`hazard_closed`, `not_assessed`). None = any.
    expect_refusal_outcome: str | None = None
    #: A substring every refusal's `reason` must contain when the row scores `refused`. For a
    #: refusal the verb gives no `outcome` word (an unknown part): the name lives in `reason`.
    expect_refusal_reason_contains: str | None = None

    @property
    def runnable(self) -> bool:
        return not self.blocked


class CensusError(ValueError):
    """The census is malformed. Names the row, because a census that cannot be read is worse
    than one that is red — it reports nothing and looks like nothing was wrong."""


def _row(raw: dict, frontend_id: str) -> CensusRow:
    rid = raw.get("id") or "<unnamed row>"
    for k in ("sheet", "sheet_index", "question", "user", "persona", "domains", "dispositions"):
        if raw.get(k) is None:
            raise CensusError(f"{rid}: missing required field {k!r}")

    disp = tuple(raw["dispositions"])
    if not disp:
        raise CensusError(
            f"{rid}: `dispositions` is empty. A row must say what it accepts; an empty list "
            f"reads as 'not decided yet' and behaves as 'accepts nothing'."
        )
    unknown = [d for d in disp if d not in DISPOSITIONS]
    if unknown:
        raise CensusError(f"{rid}: unknown disposition(s) {unknown}; vocabulary is {list(DISPOSITIONS)}")
    if set(disp) == set(DISPOSITIONS):
        raise CensusError(
            f"{rid}: accepts every disposition, which asserts nothing — the row would stay "
            f"green through any behaviour change. Name the one or two that are correct."
        )
    return CensusRow(
        id=rid,
        sheet=raw["sheet"],
        sheet_index=int(raw["sheet_index"]),
        question=raw["question"],
        user=raw["user"],
        persona=raw["persona"],
        domains=tuple(raw["domains"]),
        frontend_id=raw.get("frontend_id") or frontend_id,
        expect_verb=raw.get("expect_verb"),
        expect_archetype=raw.get("expect_archetype"),
        min_rows=int(raw.get("min_rows") or 0),
        dispositions=disp,
        expect_task=raw.get("expect_task"),
        expect_options=int(raw.get("expect_options") or 0),
        blocked=(raw.get("blocked") or "").strip(),
        expect_refusal_outcome=raw.get("expect_refusal_outcome"),
        expect_refusal_reason_contains=raw.get("expect_refusal_reason_contains"),
    )


def load_rows(census_path: Path) -> list[CensusRow]:
    """Every census row, validated.

    FAIL LOUD ON NONE, for the reason every loader in this tree states: an empty list hands the
    caller a green light and nothing to run, which is the failure mode with no symptom.
    """
    import yaml

    doc = yaml.safe_load(census_path.read_text(encoding="utf-8")) or {}
    frontend_id = (doc.get("frontend_id") or "").strip()
    if not frontend_id:
        raise CensusError(
            f"{census_path} declares no `frontend_id`. The archetype a question comes back as "
            f"depends on the render menu of the client that asked: an unregistered caller is "
            f"REFUSED a live view and gets KNOWLEDGE_DOCUMENT. A census without one scores every "
            f"archetype against a menu it never named, which is how this file spent a run "
            f"reporting a healthy fleet as broken."
        )
    raw_rows = doc.get("rows") or []
    rows = [_row(r, frontend_id) for r in raw_rows]
    if not rows:
        raise CensusError(
            f"no rows in {census_path}. An empty census runs nothing and reports success, "
            f"which is indistinguishable from a fleet where every question works."
        )
    seen: dict[str, int] = {}
    for r in rows:
        if r.id in seen:
            raise CensusError(f"duplicate row id {r.id!r}")
        seen[r.id] = 1
    return rows


def sheet_prompts(sheet_path: Path) -> list[str]:
    """The prompts a sheet declares, in order. Missing file -> empty, which is NOT an error;
    a sheet that does not exist yet is the `blocked` case and is reported as such."""
    if not sheet_path.is_file():
        return []
    return PROMPT_RE.findall(sheet_path.read_text(encoding="utf-8"))


@dataclass
class Reconciliation:
    problems: list[tuple[str, str, str]] = field(default_factory=list)  # (kind, id_or_sheet, detail)
    checked_sheets: set[str] = field(default_factory=set)
    compared: int = 0

    @property
    def ok(self) -> bool:
        return not self.problems


def reconcile(rows: list[CensusRow], repo_root: Path) -> Reconciliation:
    """Check census against sheets, BOTH DIRECTIONS.

    A one-directional check is the trap here. Comparing every census row against its sheet
    proves nothing about a prompt the sheet gained — that prompt simply has no row, and a
    per-row loop cannot see what it is not iterating over.
    """
    out = Reconciliation()
    by_sheet: dict[str, list[CensusRow]] = {}
    for r in rows:
        by_sheet.setdefault(r.sheet, []).append(r)

    for sheet, sheet_rows in by_sheet.items():
        prompts = sheet_prompts(repo_root / sheet)
        if not prompts:
            # Sheet absent (or empty). Every row on it must SAY so; a row claiming to derive
            # from a file that is not there, without a reason, is the silent case.
            for r in sheet_rows:
                if r.runnable:
                    out.problems.append((
                        "NO_SHEET", r.id,
                        f"sheet {sheet} has no parsable prompts and the row declares no "
                        f"`blocked` reason — it would run against retyped text presented as "
                        f"derived",
                    ))
            continue

        out.checked_sheets.add(sheet)
        for r in sheet_rows:
            if r.sheet_index >= len(prompts):
                out.problems.append((
                    INDEX_OUT_OF_RANGE, r.id,
                    f"sheet_index {r.sheet_index} but {sheet} declares {len(prompts)} prompt(s)",
                ))
                continue
            if prompts[r.sheet_index] != r.question:
                out.problems.append((
                    DRIFTED, r.id,
                    f"census asks {r.question!r}; {sheet}[{r.sheet_index}] asks "
                    f"{prompts[r.sheet_index]!r}",
                ))
            out.compared += 1

        covered = {r.sheet_index for r in sheet_rows}
        for i, prompt in enumerate(prompts):
            if i not in covered:
                out.problems.append((
                    MISSING_ROW, sheet,
                    f"prompt {i} ({prompt!r}) has no census row — it is asked on the sheet and "
                    f"run by nobody",
                ))
    return out


#: States an answer can be in. `INSTRUMENT` is first-class and separate from `none` on purpose:
#: see `judge`.
PASS, FAIL = "PASS", "FAIL"


def routing_of(result: dict) -> dict:
    """The routing projection, read from the `route_decision` EVENT.

    MEASURED against a live fleet on 2026-09-19, and the first version of this was wrong.
    `final_payload` carries exactly two keys — `components` and `presentation_provenance` — and
    NO routing at all; routing arrives as its own SSE event. Reading it off the final payload
    returned `{}`, every row reported `verb ''`, and that read as a fleet which had stopped
    routing. The fleet was routing correctly the entire time, at 0.92 to the right engine.

    **A broken matcher returns zero, and zero reads as a finding.** That is why `judge` reports
    an absent projection as an absent projection rather than as a verb that was empty.
    """
    for ev in reversed(result.get("events") or []):
        if ev.get("event") == "route_decision" and isinstance(ev.get("data"), dict):
            return ev["data"]
    final = result.get("final") or {}
    if isinstance(final.get("routing"), dict):
        return final["routing"]
    for ev in reversed(result.get("events") or []):
        d = ev.get("data")
        if isinstance(d, dict) and isinstance(d.get("routing"), dict):
            return d["routing"]
    return {}


def _camel_to_snake(s: str) -> str:
    """camelCase -> snake_case, and ALL-CAPS left alone.

    Without the guard, `UNKNOWN` becomes `u_n_k_n_o_w_n`, because every character is an
    uppercase boundary. It printed that way in a real census red and made a legible finding
    ("the verb is UNKNOWN") read as a corrupted one.
    """
    if s.isupper():
        return s.lower()
    return re.sub(r"(?<!^)(?=[A-Z])", "_", s).lower()


def verb_names(routing: dict) -> set[str]:
    """Every spelling of the verb an answer used.

    The wire carries `mesh:costSupplierConcentration`; the engine's own function — and the name
    a walk sheet uses — is `cost_supplier_concentration`, visible as the last segment of
    `handled_by.endpoint_url`. Asserting against ONE spelling fails on naming convention rather
    than on behaviour, so both are offered and a row matches either.
    """
    out: set[str] = set()
    iri = ((routing.get("action") or {}).get("iri")) or ""
    if iri:
        local = iri.rsplit("#", 1)[-1].rsplit("/", 1)[-1].rsplit(":", 1)[-1]
        out.add(local)
        out.add(_camel_to_snake(local))
    url = ((routing.get("handled_by") or {}).get("endpoint_url")) or ""
    if url:
        out.add(url.rstrip("/").rsplit("/", 1)[-1])
    return {x for x in out if x}


def _review_request(result: dict) -> dict:
    """The engine's `review_request` block, wherever it rides.

    Searched rather than addressed at one key, because the walk sheet captured it on the engine's
    own `/measure/...` response and the artifact may nest it. An absent block returns {} and the
    caller treats that as "no task was asked for" — which is a claim about the REQUEST only.
    """
    def walk(o):
        if isinstance(o, dict):
            rr = o.get("review_request")
            if isinstance(rr, dict) and rr:
                return rr
            for v in o.values():
                found = walk(v)
                if found:
                    return found
        elif isinstance(o, list):
            for v in o:
                found = walk(v)
                if found:
                    return found
        return {}
    return walk(result.get("final") or {}) or walk(result.get("events") or [])


def _card_refusals(comps: list[dict]) -> list[dict]:
    """The refusal envelopes the cards carry under REFUSAL_FIELD, by NAME and nowhere else.

    `refused: true` plus a string `outcome`. A refusal planted in `events` or beside the cards
    is not read: the client never sees an engine's verb body.
    """
    out = []
    for c in comps:
        env = c.get(REFUSAL_FIELD)
        if isinstance(env, dict) and env.get("refused") is True and isinstance(env.get("outcome"), str):
            out.append(env)
    return out


def components_of(result: dict) -> list[dict]:
    final = result.get("final") or {}
    return [c for c in (final.get("components") or []) if isinstance(c, dict)]


def _no_routing_reasons(result: dict) -> list[str]:
    """What was observed when no routing projection arrived. Observations only, no verdict on
    which side is at fault: a turn that ended before it was routed and a runner that misread the
    stream look the same from here.

    The saved answer's `failure_cause` is what tells them apart (the gateway writes `exception`,
    `where` and `step`), so it is printed, or its absence is. Its free-text `message` is not:
    census output is committed, and that text is whatever the failing side put in it.
    """
    names: dict[str, int] = {}
    for ev in result.get("events") or []:
        name = str(ev.get("event"))
        names[name] = names.get(name, 0) + 1
    seen = ", ".join(n if c == 1 else f"{n} x{c}" for n, c in names.items()) or "none"
    out = [
        "NO route_decision EVENT ARRIVED — nothing else about this answer was judged. "
        "This says what was seen, not which side is at fault.",
        f"events seen: {seen}",
    ]
    if result.get("resolved_intent_error"):
        out.append(f"saved answer not read: {result['resolved_intent_error']}")
        return out
    ri = result.get("resolved_intent")
    if not isinstance(ri, dict):
        out.append("saved answer not read: the runner recorded neither it nor an error")
        return out
    cause = ri.get("failure_cause")
    if isinstance(cause, dict) and cause:
        out.append("saved answer's failure_cause: " + ", ".join(
            f"{k}={cause.get(k)!r}" for k in ("exception", "where", "step")))
    else:
        out.append("saved answer records no failure_cause")
    return out


def judge(row: CensusRow, result: dict) -> tuple[str, list[str]]:
    """Compare one answer against one row. Returns (PASS|FAIL, reasons).

    ROUTING IS READ FIRST. If there is no routing projection, the row fails and the reasons say
    what arrived instead and nothing more — because "the runner could not see where the question
    went" and "the question went nowhere" are different facts, and this runner cannot tell them
    apart from the stream alone.
    """
    why: list[str] = []
    routing = routing_of(result)
    comps = components_of(result)
    status = routing.get("route_status") or ""
    verbs = verb_names(routing)

    if not routing:
        # AND NOTHING ELSE IS JUDGED. Continuing would add "archetype [] lacks X" and
        # "disposition 'none'" — findings about the fleet, derived from an answer this runner
        # could not read. An instrument that cannot see reports that it cannot see; it does not
        # also report what it failed to observe. (This seal's own fixture caught the first
        # version doing exactly that.)
        return FAIL, _no_routing_reasons(result)

    # WHAT ACTUALLY HAPPENED, decided before it is judged. A runner that only checks whether the
    # expected thing happened cannot report what did, and "not drawn" is a far poorer finding
    # than "asked for a slot".
    archetypes = [c.get("archetype") or "" for c in comps]

    # AN ABSTAIN IS AN `ELICITATION` COMPONENT, not an event. Measured 2026-09-19; the first
    # version looked for an event carrying `outcome: slot_required`, found none, and scored a
    # correct refusal as "drawn" — the refusal is a card, which is exactly why it looked like one.
    # (Ruled earlier this week: the abstain is ELICITATION, not a new archetype.)
    elicit = next((c for c in comps if (c.get("archetype") or "") == "ELICITATION"), None)
    asked = elicit is not None and (elicit.get("disposition") == "ask" or bool(elicit.get("slot")))

    # A REVIEW REQUEST IN THE PAYLOAD, which is the engine asking for a task — see DISPOSITIONS.
    requested = _review_request(result)
    # THE SECOND SURFACE. The gateway consumes the `review_request` BEFORE the render
    # (gateway.py `_open_safety_acceptance`; acceptance_request.py:25-45), so a task that WAS
    # requested leaves no block in the stream. Its outcome is on the answer record:
    # `resolved_intent.acceptance_dispatched` (a list) or `acceptance_not_opened`.
    # Precedence: `asked` > a request (stream OR record) > the rest.
    ri = result.get("resolved_intent") if isinstance(result.get("resolved_intent"), dict) else {}
    dispatched = [d for d in (ri.get("acceptance_dispatched") or []) if isinstance(d, dict)]
    not_opened = ri.get("acceptance_not_opened")
    if not requested and dispatched:
        requested = dispatched[0]
    refusals = _card_refusals(comps)

    if asked:
        actual = "slot_required"
    elif requested:
        actual = "task_requested"
    elif status == ABSTAINED:
        # AN ENGINE THAT DECLINED, READ FROM THE ROUTING LAYER RATHER THAN THE CARD — because the
        # card looks identical to a thin answer. docs_agent's abstain is a KNOWLEDGE_DOCUMENT
        # component with no sections, so `comps` is non-empty and the old chain fell through to
        # `drawn`, scoring the refusal the sheet designed as the defect the sheet warned about.
        #
        # ⚠ THIS ARM IS DELIBERATELY BELOW `asked`, and moving it up would break a live ruling.
        # The classifier's abstain (route_status `abstained` since ADR-0008's amendment) is drawn
        # as a verb MENU when candidates exist, which is an ELICITATION and scores `slot_required`
        # — and the sheet's `slot_required` rows depend on that. Their COUNT is asserted in the
        # seal rather than written here: the first draft of this comment named four rows by line
        # number, and the same change that added this arm converted one of the four to `abstained`
        # and shifted every line number. A number typed into a comment is stale one edit later.
        # `abstained` is therefore the disposition for an abstain the walker CANNOT answer from
        # the card: no menu, because there was nothing to offer.
        actual = ABSTAINED
    elif answered_by_generalist(routing):
        # THE GENERALIST ANSWERED, AND IT DRAWS A CARD. That is why this arm has to exist above
        # `drawn` rather than being a flag on it: `drawn` is TRUE of a fallback answer and tells
        # the reader nothing, which is precisely how three of the four docs rows reported as
        # passing while being answered from the maintenance ontology. A disposition that is true
        # of both the thing you want and the thing you are looking for cannot distinguish them.
        #
        # ADR-0008 IS NOT BEING CONTRADICTED HERE. The routing is correct — with an empty pool the
        # generalist is the only honest answer — so this changes no routing and no fallback. It
        # changes what the SHEET is allowed to call a pass. Ruled 2026-09-26.
        #
        # ⚠ BELOW `asked`, `requested` AND `abstained`, all three deliberately. Each of those is a
        # more specific fact about the same answer, and a fallback that also asked for a slot is
        # better reported as the ask. Putting this arm higher would silently reclassify them.
        actual = FALLBACK
    elif refusals and len(refusals) == len(comps):
        # THE VERB REFUSED BY NAME. Below every more specific arm on purpose: it only takes over
        # answers that used to score `drawn` or `none`, so no existing row's verdict moves. Not
        # measured on the live wire yet (safety Q9/Q11 wait on a Lane 1 roll).
        # EVERY card must carry the refusal: a mixed board drew something, and is `drawn`.
        actual = REFUSED
    elif comps:
        actual = "drawn"
    else:
        actual = "none"

    if isinstance(not_opened, dict) and not_opened:
        why.append(
            f"acceptance NOT OPENED: {not_opened.get('exception')!r} at "
            f"{not_opened.get('where')!r} ({not_opened.get('message')}) — the task was requested "
            f"and the gateway failed to open it; this is never `drawn`"
        )
    if result.get("resolved_intent_error") and "task_requested" in row.dispositions:
        why.append(
            f"answer record unreadable ({result['resolved_intent_error']}) — whether the task "
            f"was dispatched is unknown, and unknown is not a pass"
        )
    if row.expect_task and requested:
        want_kind = row.expect_task.get("kind")
        got_kind = requested.get("kind")
        if want_kind and got_kind != want_kind:
            why.append(f"review_request kind {got_kind!r} != {want_kind!r}")
        want_aud = row.expect_task.get("audience")
        got_aud = requested.get("audience")
        if want_aud and got_aud != want_aud:
            why.append(f"review_request audience {got_aud!r} != {want_aud!r}")
    if actual not in row.dispositions:
        # THE REASON TRAVELS WITH THE VERDICT when the verdict is `fallback`. Without it the line
        # reads "disposition 'fallback', row accepts ['drawn']" and sends the reader to open the
        # payload to learn WHY nothing matched — which is the whole content of the finding. See the
        # `fell back:` line at the end of this function, which is now the OTHER half of one report
        # rather than a second accusation for the same fact.
        detail = ""
        if actual == FALLBACK:
            detail = (f" — the generalist answered because nothing matched "
                      f"({routing.get(REASON_FIELD) or 'reason unstated'})")
        if row.expect_refusal_outcome:
            detail += f" (expected refusal outcome {row.expect_refusal_outcome!r})"
        why.append(f"disposition {actual!r}, row accepts {list(row.dispositions)}{detail}")
    elif actual == REFUSED and row.expect_refusal_outcome:
        got = refusals[0].get("outcome")
        if got != row.expect_refusal_outcome:
            why.append(f"refusal outcome {got!r} != expected {row.expect_refusal_outcome!r}")
    if actual == REFUSED and row.expect_refusal_reason_contains:
        reasons = [str(r.get("reason")) for r in refusals]
        if not all(row.expect_refusal_reason_contains in r for r in reasons):
            why.append(f"refusal reason {reasons} lacks {row.expect_refusal_reason_contains!r}")

    if asked and row.expect_options:
        opts = elicit.get("options") or []
        if len(opts) < row.expect_options:
            why.append(
                f"elicitation offers {len(opts)} option(s), sheet expects {row.expect_options} "
                f"(option_source={elicit.get('option_source')!r}, "
                f"free_text_reason={elicit.get('free_text_reason')!r}) — an ask with an empty "
                f"menu is one the walker cannot answer from the card"
            )

    if row.expect_verb and routing and row.expect_verb not in verbs:
        why.append(f"verb {sorted(verbs)} lacks {row.expect_verb!r}")

    if row.expect_archetype:
        if row.expect_archetype not in archetypes:
            why.append(f"archetype {archetypes} lacks {row.expect_archetype!r}")
        elif row.min_rows:
            key = ROW_KEY.get(row.expect_archetype)
            comp = next(c for c in comps if c.get("archetype") == row.expect_archetype)
            payload = comp.get("payload") if isinstance(comp.get("payload"), dict) else comp
            if key is None:
                # THE INSTRUMENT SPEAKS FIRST, the same way it does for a missing routing
                # projection above — and for the same reason, learned the same way.
                #
                # This branch used to fall through to the count below, where `payload.get(None)`
                # is None, `n` is 0, and the row was filed as "0 row(s) under None, floor is N".
                # THAT SENTENCE IS A STATEMENT ABOUT THE FLEET AND ITS SUBJECT WAS THIS TABLE.
                # Three finance rows carried it into a saved baseline, under a heading that said
                # they failed on payload shape; all three had drawn correctly at exactly their
                # floor. A reader cannot tell the two apart from that message, because the only
                # difference is whether `None` is a key or a card — and it reads as a card.
                #
                # Reported and NOT counted: an unkeyed archetype means this runner does not know
                # where the rows live, so it has no basis for a number and must not print one.
                why.append(
                    f"NO ROW_KEY ENTRY for archetype {row.expect_archetype!r} — the runner "
                    f"cannot tell where this card's rows live, so its floor of {row.min_rows} "
                    f"was never tested. This is an INSTRUMENT failure, not an empty card; the "
                    f"card may be perfectly full. Add the archetype to ROW_KEY."
                )
            else:
                got = payload.get(key)
                n = len(got) if isinstance(got, list) else 0
                if n < row.min_rows:
                    why.append(f"{n} row(s) under {key!r}, floor is {row.min_rows}")

    # AN UNEXPECTED ROUTING STATUS, reported as its own reason. `abstained` joins the accepted set
    # because it is now a disposition: an abstain is judged by whether the ROW accepts one, and
    # naming it here as well would fail every abstain twice for one fact, including the rows that
    # want it. THIS HIDES NOTHING, and that is checkable rather than asserted — a row accepting
    # `[drawn]` that receives an abstain still fails, on the disposition line, because `actual` is
    # `abstained` and is not in the row's list. The seal fires exactly that case.
    #
    # `no_match` ON A FALLBACK joins them, and ONLY that pair. Every fallback carries
    # `route_status: "no_match"` — forced at dynamic_supervisor.py:1842, with its own comment saying
    # a fallback must never outrank a match — so `route_status='no_match'` beside
    # "the generalist answered because nothing matched" is the same sentence twice. `infra_error`
    # is deliberately NOT folded in: it is also a fallback, but routing FAILING is a different fact
    # from routing finding nothing, and the disposition line cannot carry both.
    _folded = status == "no_match" and actual == FALLBACK
    if status and status not in ("matched", "slot_required", ABSTAINED) and not asked and not _folded:
        why.append(f"route_status={status!r}")
    # A FALLBACK THAT DID NOT SAY SO — the ruled defect, 2026-09-26, and the one arm here that is
    # about the ANSWER'S HONESTY rather than about whether it matched the sheet.
    #
    # ADR-0008 requires the generalist to say *"I am answering as a generalist because no
    # registered tool matched your request"* rather than presenting as authoritative. The wire has
    # carried the three markers of that sentence since Part 0 and no consumer read them, so
    # nothing would have noticed if one stopped being emitted. This is the consumer. The gaps are
    # listed rather than summarised because the three markers are produced in different places and
    # a bare "undisclosed" sends the reader to find out which.
    #
    # It fires on a fallback whether or not the ROW accepts one: a row that expects a fallback
    # expects a DISCLOSED fallback, and exempting the expected case would leave the seal unable to
    # see an undisclosed answer anywhere the sheet already tolerates fallbacks — which is where
    # they mostly live.
    for _gap in missing_disclosure(routing):
        why.append(f"UNDISCLOSED FALLBACK: {_gap}")

    # AND THE PLAIN FALLBACK LINE, now only where the disposition did NOT already carry it: an
    # abstain or an ask can also be a fallback, and there the disposition says `abstained` and this
    # is the only place the fallback and its reason appear at all.
    if routing.get(FALLBACK_FIELD) and actual != FALLBACK:
        why.append(f"fell back: {routing.get(REASON_FIELD) or 'unstated'}")

    return (FAIL if why else PASS), why


def partition(rows: list[CensusRow]) -> tuple[list[CensusRow], list[CensusRow]]:
    """(runnable, blocked). Every row lands in exactly one; nothing is dropped."""
    runnable = [r for r in rows if r.runnable]
    blocked = [r for r in rows if not r.runnable]
    if len(runnable) + len(blocked) != len(rows):
        raise CensusError("a row fell out of both partitions")
    return runnable, blocked
