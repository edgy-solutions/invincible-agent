"""Engine S's verbs. Governed READING over the sustainment plane — nothing here mutates.

ADR-0051 §3. Two verbs in this increment; the rest wake as their increments land. Every
answer is drafted, cited, and refusable, and NO verb in this module can set an acceptance —
that act is a HumanTask disposition by an entitled authority (§5, §7).

── WHY EACH ANSWER CARRIES ITS OWN GAPS ────────────────────────────────────────────────────
A safety answer that omits what it could not determine is worse than no answer, because the
omission reads as a negative. So `findOrphanedHazards` reports WHY each hazard is orphaned
rather than just that it is, and `assessDeferralRisk` states explicitly when a deferral's
hazard cannot be resolved instead of returning a clean "no hazard".
"""
from __future__ import annotations

import re

import os as _os
from datetime import date as _date
from pathlib import Path as _Path
from typing import Any, Dict, List, Optional

try:  # flat in the image (/app), packaged in the repo — runbook §5, flat FIRST
    from entities import (
        BY_HAZARD_ID,
        SAFETY_ITEMS,
        PLATFORM_IDS,
        HAZARDS,
        WORK_ORDERS,
        Hazard,
        Probability,
        Scope,
        Severity,
    )
    import failure_source
    import served_kinds
    from matrix import resolve_risk_level
except ImportError:
    from agent_fleet.safety_agent.entities import (  # type: ignore[no-redef]
        BY_HAZARD_ID,
        SAFETY_ITEMS,
        PLATFORM_IDS,
        HAZARDS,
        WORK_ORDERS,
        Hazard,
        Probability,
        Scope,
        Severity,
    )
    from agent_fleet.safety_agent import failure_source  # type: ignore[no-redef]
    from agent_fleet.safety_agent import served_kinds  # type: ignore[no-redef]
    from agent_fleet.safety_agent.matrix import resolve_risk_level  # type: ignore[no-redef]


#: A hazard is LIVE if it is open or mitigated. `not_assessed` is neither, and
#: that is the whole point of the third state: it is not evidence of safety and
#: it is not evidence of danger, so it is reported separately rather than
#: folded into either. `closed` is done.
_LIVE_STATUSES = frozenset({"open", "mitigated"})


def _orphan_reason(h: Hazard) -> Optional[str]:
    """WHY this hazard is orphaned, or None if it is not.

    THREE DISTINCT MECHANISMS, and the reason is returned rather than a boolean because
    "unowned" and "never verified in the field" need different people to do different things.
    A caller handed `True` has to go and re-derive which one it was.
    """
    if h.status not in _LIVE_STATUSES:
        return None
    if not h.mitigations:
        return "no mitigation recorded"
    if all(m.owner is None for m in h.mitigations):
        return "mitigation recorded but no owner"
    # An owned mitigation that nobody has confirmed in the field. THE PAPER-CLOSED
    # CASE: `verified_in_field` is three-state, so `not_verified` means nobody has
    # been to look, and `false` would mean somebody looked and it had not been done.
    # Both leave the hazard live; they are reported distinctly because the second
    # is a finding and the first is an absence.
    owned = [m for m in h.mitigations if m.owner is not None]
    if all(m.verified_in_field == "not_verified" for m in owned):
        return "mitigation owned but never verified in the field"
    if all(m.verified_in_field == "false" for m in owned):
        return "mitigation owned and verification FAILED in the field"
    return None


def _in_scope(h: Hazard, scope: Scope, scope_value: Optional[str]) -> bool:
    """Scope is referent-bound: `tail` and `platform` name a thing, `fleet` names everything.

    A scope of `tail` with no value is NOT silently widened to the fleet — that would answer
    a different question than the one asked and report it as the same. The caller-facing
    refusal for that lives in the verb.
    """
    if scope == "fleet":
        return True
    if scope == "platform":
        return h.platform == scope_value
    return h.tail == scope_value


def find_orphaned_hazards(
    state: Any = None,
    *,
    scope: Scope = "fleet",
    scope_value: Optional[str] = None,
) -> Dict[str, Any]:
    """Live hazards with no owned, field-verified mitigation — ranked by severity, then age.

    ADR-0051's first failure. A hazard is orphaned when it is still live and one of three
    things is true: no mitigation was recorded, a mitigation was recorded but nobody owns it,
    or an owner exists and nobody has confirmed the work in the field.

    THE THIRD IS THE ONE THAT HIDES. A mitigation that exists and is owned reads as handled in
    any view that checks only for its presence, which is why `verified_in_field` is three-state
    and why the reason travels with the row.

    NOT-ASSESSED HAZARDS ARE REPORTED SEPARATELY AND ARE NEVER COUNTED AS ORPHANS. A hazard
    nobody has characterised is not a hazard with a missing mitigation; it is a hazard with a
    missing assessment, and a different person fixes it. Folding the two together inflates the
    orphan count and buries the assessment gap.
    """
    if scope != "fleet" and not scope_value:
        return {
            "refused": True,
            "reason": f"scope '{scope}' names a thing; supply which {scope}",
            "orphans": [],
        }

    orphans: List[dict] = []
    not_assessed: List[dict] = []
    for h in HAZARDS:
        if not _in_scope(h, scope, scope_value):
            continue
        if h.status == "not_assessed":
            not_assessed.append({"hazard_id": h.hazard_id, "description": h.description,
                                 "tail": h.tail, "opened_on": h.opened_on})
            continue
        reason = _orphan_reason(h)
        if reason is None:
            continue
        orphans.append({
            "hazard_id": h.hazard_id,
            "description": h.description,
            "status": h.status,
            "severity": h.severity,
            "probability": h.probability,
            "tail": h.tail,
            "platform": h.platform,
            "opened_on": h.opened_on,
            "orphan_reason": reason,
        })

    # Severity first, then age. A severity of None sorts LAST rather than first:
    # an unassessed severity is not a severe one, and ranking it top would put the
    # least-known hazard above the worst-known one.
    orphans.sort(key=lambda r: (
        {"I": 1, "II": 2, "III": 3, "IV": 4}.get(r["severity"] or "", 99),
        r["opened_on"],
    ))
    # ── THE CONTRIBUTION_RANKING AXIS KEYS, AND WHAT THE BAR ACTUALLY MEANS ─────────────────
    #
    # `_PROJECTED_ARCHETYPES` carries the `rows` key plus the declared envelope fields
    # `value_label`/`value_unit`/`scope_label`; ROW fields pass through VERBATIM. Without these
    # the binding matches and the card still draws nothing — the same blank surface as having
    # no binding at all, which is the defect this whole arc started from.
    #
    # ⚠️ RANK AND MAGNITUDE ARE DIFFERENT QUANTITIES HERE, AND `value_label` IS WHAT KEEPS THAT
    # HONEST. The ORDER is severity first then age — the verb's claim about which hazard matters
    # most. The BAR is days open, because a ranking archetype draws a magnitude and severity is
    # an ORDINAL WITH NO LENGTH. So the bars are deliberately NOT monotonic with rank: a
    # Catastrophic hazard opened last week outranks a Marginal one open for a year and has the
    # shorter bar. A reader who takes the bar for severity has been misled BY THE CARD, and
    # naming the axis is the only defence a producer has.
    #
    # Days open is a real quantity rather than filler to satisfy a renderer: it sums, its shares
    # mean something ("a fifth of the fleet's unattended-hazard-days"), and it is already this
    # verb's secondary sort key.
    today = _date.today()
    for r in orphans:
        r["days_open"] = max((today - _date.fromisoformat(r["opened_on"])).days, 0)
    total_days = sum(r["days_open"] for r in orphans) or 1
    rows = [
        {
            **r,
            "rank": i,
            "entity_id": r["hazard_id"],
            "entity_name": r["description"],
            "contribution": r["days_open"],
            "share_of_total": round(r["days_open"] / total_days, 4),
            # NO `favourable` KEY, DELIBERATELY. It carries the good/bad direction on a cost or
            # variance ranking; an unattended hazard has no favourable direction — every row is
            # bad and the ordering is severity, not sentiment. Omitting it makes the card show
            # "no direction stated" instead of colouring rows against a claim nobody made.
        }
        for i, r in enumerate(orphans, start=1)
    ]

    return {
        "refused": False,
        "scope": scope,
        "scope_value": scope_value,
        # THE ARCHETYPE'S KEY. `orphans` stays beside it because the seals and the drafting path
        # read it by name; renaming a payload key that other code reads in order to satisfy a
        # renderer would be the renderer deciding the engine's vocabulary.
        "rows": rows,
        "value_label": "days open",
        "value_unit": "days",
        "scope_label": scope_value or "fleet",
        "orphans": orphans,
        "orphan_count": len(orphans),
        # Reported, never merged into the count above.
        "not_assessed": not_assessed,
        "not_assessed_count": len(not_assessed),
    }


def assess_deferral_risk(state: Any = None, *, work_order_id: str) -> Dict[str, Any]:
    """Is this deferred work order's item safety-critical, and which hazard does it re-open?

    ADR-0051's third failure. The answer a person currently gives from memory: a work order is
    deferred, and whether that deferral re-opens a hazard depends on whether the item is on the
    critical items list — which nobody checks at fleet scale.

    EVERY BRANCH IS NAMED, INCLUDING THE UNEVENTFUL ONES. A deferral on a non-critical item
    returns `critical: false` with the list it was checked against, not an empty answer: the
    caller needs to know the check RAN. An unknown work order refuses rather than returning
    "not critical", because those two are the same shape and opposite facts.

    THE DRAFTED RISK IS DRAFTED. Severity and probability are carried from the hazard the
    deferral re-opens; this verb resolves neither a risk level nor an acceptance, and cannot
    set one.
    """
    if not work_order_id:
        return {"refused": True, "reason": "which work order?"}

    wo = next((w for w in WORK_ORDERS if w.work_order_id == work_order_id), None)
    if wo is None:
        # NOT the same as "not critical", and reported differently on purpose.
        return {"refused": True, "reason": f"unknown work order '{work_order_id}'"}

    csi = next((c for c in SAFETY_ITEMS if c.part_number == wo.part_number), None)
    out: Dict[str, Any] = {
        "refused": False,
        "work_order_id": wo.work_order_id,
        "part_number": wo.part_number,
        "deferred": wo.deferred,
        "deferred_reason": wo.deferred_reason,
        "tail": wo.tail,
        "safety_critical": csi is not None,
        "critical_items_checked": len(SAFETY_ITEMS),
    }
    if csi is None:
        out["assessment"] = "not_applicable"
        out["note"] = "Item is not on the critical items list; no hazard is re-opened by this deferral."
        return out

    out["csi_id"] = csi.csi_id
    hazard = BY_HAZARD_ID.get(csi.opens_hazard_id)
    if hazard is None:
        # The critical item names a hazard the plane does not hold. NAMED, not
        # swallowed: an unresolvable reference is a data defect somebody must fix,
        # and returning a clean "no hazard" would hide it.
        # A decided, NAMED refusal in the hazard_closed shape: no `assessment`, no task.
        return {
            "refused": True,
            "outcome": "unknown_hazard",
            "hazard_id": csi.opens_hazard_id,
            "reason": (
                f"Critical item {csi.csi_id} names hazard {csi.opens_hazard_id}, "
                "which is not held by this engine; no assessment is drafted."
            ),
        }

    out["reopens_hazard_id"] = hazard.hazard_id
    out["reopens_hazard"] = hazard.description
    out["hazard_status"] = hazard.status
    out["severity"] = hazard.severity
    out["probability"] = hazard.probability
    out["assessment"] = "drafted" if wo.deferred else "not_applicable"
    if not wo.deferred:
        out["note"] = "Work order is not deferred; the hazard is not re-opened by a deferral."
    else:
        out["note"] = (
            f"Deferring {wo.work_order_id} leaves {hazard.hazard_id} live. "
            "Severity and probability are carried from the hazard; the risk level and its "
            "acceptance authority are resolved from the ratified matrix, and neither is set here."
        )
    return out


def _mitigations_clause(h) -> str:
    """The mitigations this hazard holds, as held (id, owner, verified_in_field), or the plain
    statement that none are recorded. Never a default owner, never an inferred verification."""
    if not h.mitigations:
        return "no mitigations recorded"
    parts = [f"{m.mitigation_id} (owner {m.owner if m.owner is not None else 'none recorded'}, "
             f"verified_in_field {m.verified_in_field})" for m in h.mitigations]
    return "mitigations " + ", ".join(parts)


def _hazard_evidence(h) -> Dict[str, Any]:
    """The record pointers behind a decided refusal: ids and held values, nothing else."""
    return {
        "hazard_id": h.hazard_id,
        "status": h.status,
        "severity": h.severity,
        "probability": h.probability,
        "opened_on": h.opened_on,
        "mitigations": [{"mitigation_id": m.mitigation_id, "owner": m.owner,
                         "verified_in_field": m.verified_in_field} for m in h.mitigations],
        "closure_record": "not held",
    }


def draft_risk_assessment(state: Any = None, *, hazard_id: str) -> Dict[str, Any]:
    """Draft a risk assessment for one hazard: severity, probability, level, authority, citations.

    THE VERB THIS WHOLE ADR IS ABOUT, AND THE ONE IT MOST CAREFULLY LIMITS.

    It drafts. `acceptance_status` is `drafted` and this function contains no path that writes
    anything else — asserted by seal 2's AST half, not by this sentence. Acceptance is a HumanTask
    disposition by an authority entitled at the level the draft IMPLIES (ADR-0051 §5, §7).

    THE RISK LEVEL COMES FROM THE RATIFIED MATRIX, NOT FROM HERE. `resolve_risk_level` reads
    `safety_risk_matrix.ttl`; this function only carries what it is told. That is §2's whole claim
    and seal 4 is what makes it true of the build rather than of the ADR: change one row in the TTL
    and the drafted level changes with no code edit.

    CITE-OR-OMIT (seal 11). Every figure in the draft names the source object it came from. A
    severity this engine cannot source is reported as `not_assessed` with the gap named — never
    inferred from a neighbouring hazard, never defaulted to the bottom of the matrix, which reads as
    assessed-and-negligible.
    """
    if not hazard_id:
        return {"refused": True, "reason": "which hazard?"}

    h = BY_HAZARD_ID.get(hazard_id)
    if h is None:
        # An unknown hazard REFUSES. Returning an empty draft would be a risk assessment
        # asserting nothing about a hazard that does not exist, which is worse than a refusal
        # because it renders as a completed assessment.
        return {"refused": True, "reason": f"unknown hazard '{hazard_id}'"}

    if h.status == "closed":
        # A CLOSED HAZARD HAS NOTHING LEFT TO ACCEPT (ruled 2026-10-09). Drafting would hand the
        # gateway a review_request, and the gateway would open a risk-acceptance task against a
        # condition the programme has already closed. Named so a caller can tell this decided
        # refusal from an unknown id; carries no review_request, so no task is created.
        # THE REFUSAL CITES WHAT THIS ENGINE HOLDS, AND SAYS WHAT IT DOES NOT (ruled 2026-10-17):
        # status, severity/probability and each mitigation (id, owner, verified_in_field) as
        # held. The hazard model has NO closure record (date, closer), so the prose says so
        # rather than imply one. Ids and held values only; nothing here widens visibility.
        evidence = _hazard_evidence(h)
        held = "; ".join([
            f"status {h.status}",
            f"severity {h.severity or 'not recorded'}, probability {h.probability or 'not recorded'}",
            _mitigations_clause(h),
        ])
        return {
            "refused": True,
            "outcome": "hazard_closed",
            "hazard_id": h.hazard_id,
            "evidence": evidence,
            "reason": (f"hazard '{h.hazard_id}' is closed; there is no open risk to accept. "
                       f"Held: {held}. No closure record (date, closer) is held."),
        }

    # DERIVED_FROM: every source object this draft actually read. Seal 10 asserts each one
    # resolves; a fabricated entry must go red, which is why they are collected as they are used
    # rather than declared up front from a list someone remembered.
    derived_from: List[str] = [h.hazard_id]
    citations: Dict[str, str] = {}

    out: Dict[str, Any] = {
        "refused": False,
        "hazard_id": h.hazard_id,
        "hazard": h.description,
        "tail": h.tail,
        "platform": h.platform,
        # THE ONE VALUE THIS VERB MAY WRITE.
        "acceptance_status": "drafted",
    }

    if h.severity is None or h.probability is None:
        # NOT ASSESSED IS REFUSED, NOT DRAFTED (ruled 2026-10-09). Nobody can draft an acceptance
        # for a hazard nobody has assessed. The matrix is not consulted, no level is invented,
        # and the gap names which half is missing so the reader knows what to go and get. This
        # used to return a draft carrying `assessment: not_assessed`; it carries no
        # review_request either way, so no task is created. Named, so a caller can tell this
        # decided refusal from an unknown id (which has no `outcome`).
        both = h.severity is None and h.probability is None
        gap = (
            "severity and probability are" if both
            else ("severity" if h.severity is None else "probability") + " is"
        ) + " not assessed on this hazard; no risk level is resolved and no authority is implied"
        missing = "severity" if h.severity is None else "probability"
        held_other = (
            f"probability {h.probability}" if h.severity is None and h.probability is not None
            else f"severity {h.severity}" if h.probability is None and h.severity is not None
            else "neither severity nor probability"
        )
        if h.severity is None and h.probability is None:
            missing = "severity and probability"
        evidence = _hazard_evidence(h)
        return {
            "refused": True,
            "outcome": "not_assessed",
            "hazard_id": h.hazard_id,
            "gap": gap,
            "evidence": evidence,
            "reason": (f"hazard '{h.hazard_id}' has not been assessed: {gap}. "
                       f"Held: status {h.status}; {held_other} held; opened {h.opened_on}. "
                       f"To proceed, obtain a {missing} assessment for {h.hazard_id}."),
        }

    out["severity"] = h.severity
    out["probability"] = h.probability
    citations["severity"] = f"hazard {h.hazard_id}"
    citations["probability"] = f"hazard {h.hazard_id}"

    level, audience, source = resolve_risk_level(h.severity, h.probability)
    if level is None:
        # An unrecognized pair REFUSES LOUDLY, naming the vocabulary and its file (seal 5).
        return {
            "refused": True,
            "reason": (
                f"severity '{h.severity}' / probability '{h.probability}' is not a cell in the "
                f"ratified matrix ({source})"
            ),
        }
    out["risk_level"] = level
    out["acceptance_audience"] = audience
    citations["risk_level"] = source
    citations["acceptance_audience"] = source
    derived_from.append(source)

    # The mitigation picture, cited per mitigation rather than summarised — a summary cannot be
    # traced back to which mitigation it described.
    mitigations = []
    for m in h.mitigations:
        mitigations.append({
            "mitigation_id": m.mitigation_id,
            "owner": m.owner,
            "verified_in_field": m.verified_in_field,
        })
        derived_from.append(m.mitigation_id)
    out["mitigations"] = mitigations
    out["orphan_reason"] = _orphan_reason(h)

    out["derived_from"] = derived_from
    out["citations"] = citations
    out["note"] = (
        f"DRAFTED. Accepting this risk requires an authority in '{audience}'. "
        "This engine cannot accept it; the acceptance is a task disposition with a required reason."
    )

    # ── THE REVIEW REQUEST — everything the gateway needs to open the acceptance,
    # and NOTHING THIS ENGINE MAY DO ITSELF.
    #
    # THE ENGINE DOES NOT CALL `register_task`, AND THAT IS THE ARCHITECTURE RATHER THAN
    # AN OMISSION. `register_task` is the gateway's (`gateway.py:644`); it resolves the
    # audience's actors from Topaz and materializes the queue rows. An engine that wrote
    # tasks would be mutating the plane it reads — the two-planes violation ADR-0035
    # rules on — and would put the acceptance substrate behind an engine's availability.
    #
    # So the draft carries a request the gateway can hand to `register_task` VERBATIM.
    # The keys are that function's keyword arguments deliberately: a shape that needs
    # translating is a shape that can be translated wrongly, and the translation would
    # live in whichever caller happened to write it first.
    #
    # THE PAYLOAD IS CLEARANCE-BOUNDED (§5): a reference and a clearance-safe summary,
    # never compartmented content, because the queue itself must not become the leak. The
    # citations travel because an acceptance without its evidence is the signature this
    # ADR exists to prevent; the hazard's full narrative does not.
    # ── THE ENGINE EMITS THE LEVEL AND STOPS. IT DOES NOT KNOW THE WORD "CONCURRENCE". ──
    #
    # This function used to hold `_CONCURRENCE_LEVELS` and branch on it, and an
    # `acceptance_request_after_concurrence` gate refused until a `concurred` record existed.
    # Both are GONE, and their removal is the ADR-0039 amendment applied to its own first
    # consumer: **an engine computes facts and never chooses what happens next.**
    #
    # Which levels need a user representative's concurrence is a PROGRAMME'S TAILORING — an
    # SSPP edits a decision-table row, not a constant in an engine nobody outside this repo can
    # rebuild. The selection table routes Serious and High to `safety_concurrence`; the chaining
    # table carries its verb onward. MIL-STD-882E §4.3.7's "before" is enforced by the ROUTE:
    # the acceptance definition is not reachable for those levels except through the concurrence
    # chain.
    #
    # REMOVED ONLY AFTER `policy/decisions/` COMPOSED, per the rule in that amendment. Removing
    # it first would have turned every Serious/High acceptance into a direct one, silently.

    # NEITHER THE CASE KEY NOR THE TASK ID IS BUILT HERE (ruled 2026-11-07). The owner stamps
    # `case_id` where the engine's response is read (`acceptance_request.with_minted_ids`), and the
    # `task_id` is the one the runner mints for the task: this card OMITS the key (absent, never
    # null) until the task exists, then is filled from the runner's answer. This engine copies no
    # id format. The slug below is the payload's `risk_level_slug`, a fact the owner reads back.
    level_slug = level.lower()
    # THE KIND AND THE REASON VERBS ARE THE DEPLOYMENT'S DECLARATIONS, READ HERE, NOT RESTATED
    # (standing rule 2026-10-30). The kind is the head of the matrix's own `acceptanceAudience`;
    # `reason_required` is that kind's composed task-kind row. See `served_kinds`.
    try:
        card_kind = served_kinds.kind_of_audience(audience)
        reason_required = served_kinds.reason_required_of(card_kind)
    except served_kinds.ServedDeclarationUnavailable as exc:
        return {"refused": True, "reason": str(exc)}
    out["review_request"] = {
        "kind": card_kind,
        "audience": audience,
        "title": f"Accept {level} risk — {h.hazard_id}",
        "summary": (
            f"{h.description} Severity {h.severity}, probability {h.probability}, "
            f"resolved {level} from the ratified matrix. "
            f"{'No owned, field-verified mitigation.' if out.get('orphan_reason') else ''}"
        ).strip(),
        "requested_by": "engine-safety",
        "subject_ref": h.hazard_id,
        "payload": {
            "hazard_id": h.hazard_id,
            "severity": h.severity,
            "probability": h.probability,
            "risk_level": level,
            "risk_level_slug": level_slug,
            "citations": citations,
            "derived_from": derived_from,
            # STATED IN THE PAYLOAD, not only in this ADR: the disposer must see that a
            # reason is required before they act, not discover it from a refusal.
            "reason_required": reason_required,
        },
    }
    return out


# ─────────────────────────────────────────────────────────────────────────────
# PER-CALLER PROGRAM FILTER (ADR-0056 open question 2, accepted by the architect)
# ─────────────────────────────────────────────────────────────────────────────
class ProgramAuthorizationUnavailable(Exception):
    """Topaz could not answer the program-membership question. main.measure turns this into a
    503, NEVER an empty result: on a safety history, "could not tell" must not read as "no
    failures"."""


class NoPerson(Exception):
    """The request carries no PERSON: the service identity (`svc:supervisor`, minted when a turn
    has no redeemed user token) or no resolved caller. Program membership is a property of a
    person (ADR-0047 5.1: a `svc:` principal is never a member), so there is nothing to filter FOR.
    main.measure turns this into a 422 `no_person`, NEVER an empty answer: an empty answer to a
    caller who cannot be asked reads as "this part has no failures"."""


def platform_programs() -> Dict[str, str]:
    """platform -> program key, merged from every `platform_programs.yaml` in
    PLATFORM_PROGRAM_OVERLAY_DIRS (os.pathsep-separated). Unset or unreadable means NO mapping,
    which denies every record (deny-by-default). Read per call: the file is tiny and the seal
    swaps the env var. PyYAML arrives transitively with iagent-mesh (v0.9.5 declares it)."""
    import yaml  # noqa: PLC0415

    out: Dict[str, str] = {}
    for d in (_os.getenv("PLATFORM_PROGRAM_OVERLAY_DIRS", "") or "").split(_os.pathsep):
        if not d.strip():
            continue
        f = _Path(d.strip()) / "platform_programs.yaml"
        if not f.is_file():
            continue
        rows = (yaml.safe_load(f.read_text(encoding="utf-8")) or {}).get("platform_programs") or {}
        for platform, program in rows.items():
            if platform and program:
                out[str(platform)] = str(program)
    return out


def _caller_authz_id() -> str:
    """The caller of THIS request, from the mesh transport layer (the same source engine-cost
    reads, `current_caller()`), never from a request parameter -- `params` is caller-supplied and
    a spoofable identity would be no gate. Empty when no request is in scope or the caller did
    not resolve, which denies."""
    try:
        from iagent_mesh.transport_auth import current_caller  # noqa: PLC0415
    except ImportError:  # pragma: no cover
        return ""
    c = current_caller()
    return (getattr(c, "authz_id", None) or "") if c else ""


def _can_view_program(program: str, caller_id: str) -> bool:
    try:
        from utils.program_membership import can_view_program  # noqa: PLC0415
    except ImportError:
        from agent_fleet.utils.program_membership import can_view_program  # type: ignore[no-redef]
    return can_view_program(program, caller_id)


def _visible_records(records: List[Any]) -> List[Any]:
    """Drop every record whose platform the caller may not view, BEFORE any grouping or counting
    (gate-then-aggregate, the posture of neo4j_expert/service.py). Deny-by-default: no person (service identity or
    no caller) REFUSES via NoPerson; an unmapped platform, or a non-member drops the record. A Topaz failure raises."""
    caller = _caller_authz_id()
    if not caller or caller.startswith("svc:"):
        raise NoPerson(caller or "no resolved caller")
    mapping = platform_programs()
    verdicts: Dict[str, bool] = {}
    kept = []
    for r in records:
        program = mapping.get(r.platform)
        if not program:
            continue
        if program not in verdicts:
            try:
                verdicts[program] = _can_view_program(program, caller)
            except Exception as exc:  # noqa: BLE001
                raise ProgramAuthorizationUnavailable(
                    f"program membership for {program!r} could not be verified: "
                    f"{type(exc).__name__}"
                ) from exc
        if verdicts[program]:
            kept.append(r)
    return kept


#: A part number: one token of letters, digits and the separators real part numbers carry.
_PART_NUMBER_SHAPE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._#/\-]*")


def what_failed_on_this_part(state: Any = None, *, part_number: str) -> Dict[str, Any]:
    """What failed on this part, across every program and every system of record FRACAS cites.

    ADR-0056 Phase 1's first verb. READ-ONLY, exactly like its two siblings above: this function
    opens no task, sets no acceptance, and writes nothing to any system of record. It answers one
    question — "what failed on this part" — by citing every `FailureRecord` the fixture holds for
    it, from EVERY platform (FRACAS's "program") and EVERY system of record, not just the one the
    caller happened to ask from.
    Failures with no recorded mode are not ranked: they are listed apart in `no_recorded_mode`.

    THE INPUT IS ANY COMPONENT (RULED 2026-10-15/16). The verb is registered on pcn:Component and
    on safety:SafetyCriticalItem; the critical list is not a gate. A part with visible records
    gets them. A well-formed part with none REFUSES `no_failures_recorded` (listed or not), and a
    string that is not shaped like a part number refuses `unknown_part` (a SHAPE check: whether a
    well-formed string is a known component is engine-o's resolver's fact, not this engine's).
    Neither refusal is a clean bill, and neither opens a task.

    CITATIONS, NOT NARRATIVE (ADR-0051 §5's CLEARANCE-BOUNDED discipline, carried over from
    `draft_risk_assessment`). Every record names the system of record it came from and a citation
    into that system; this verb invents no account of what happened beyond the failure mode the
    source itself recorded.

    TWO OPEN QUESTIONS THIS VERB DOES NOT ANSWER, NAMED RATHER THAN SILENTLY DECIDED — see
    ADR-0056: (1) [ANSWERED, SDK 0.9.9] the records now come through
    `failure_source.gather`, which calls each connector's `SystemOfRecordQuery.query` (the
    many-record sibling of `lookup`) and cites `<connector>:<record_id>`; the engine fixture is
    just the sandbox's connectors; (2) this verb returns
    every record the CALLER MAY VIEW (answered and accepted: `_visible_records`, a per-record
    program-membership gate applied before grouping and counting). A person who may view none
    gets the same well-formed "no failure recorded" answer a clean part gets; an unmapped
    platform is dropped; Topaz down raises `ProgramAuthorizationUnavailable` (a 503); no person
    (service identity or no caller) raises `NoPerson` (a 422).
    """
    if not part_number:
        return {"refused": True, "reason": "which part?"}

    # RULED 2026-10-15: THE LISTING IS NOT A GATE. Any component with failure records gets them;
    # being on the critical list decides which class is most specific, not whether failures exist.
    # Two NAMED refusals, each chosen by its own check, in the hazard_closed / unknown_hazard shape
    # (`refused`, `outcome`, the id field, `reason`, no task). The census reader reads a refusal
    # ONLY as `refused: true` plus a string `outcome`.
    #
    #   unknown_part         the string is not shaped like a part number. THIS IS A SHAPE CHECK, not
    #                        "resolves to nothing": whether a well-formed string is a known component
    #                        is engine-o's resolver's fact, not this engine's (only listed critical
    #                        items and parts a failure source holds are known here).
    #   no_failures_recorded the part is well-formed and no source holds a visible failure for it,
    #                        whether it is a listed critical item or a plain component.
    part_number = part_number.strip()
    # MEASURED LIVE 2026-10-16 (rev 193): when the router binds this verb through pcn:Component it
    # hands over the component's INSTANCE IRI ('http://internal/components/5530-184'), not the bare
    # part number, and the shape check below refused it as unknown_part. The part number is the
    # IRI's last segment; a bare number is unchanged.
    if "://" in part_number:
        part_number = re.split(r"[/#]", part_number.rstrip("/#"))[-1]
    if not _PART_NUMBER_SHAPE.fullmatch(part_number):
        return {
            "refused": True,
            "outcome": "unknown_part",
            "part_number": part_number,
            "reason": f"unknown part '{part_number}': not a part number this engine can look up",
        }

    records = _visible_records(
        sorted(failure_source.gather(failure_source.BY_PART, part_number),
               key=lambda r: r.record_id))
    platforms = sorted({r.platform for r in records})
    systems = sorted({r.system_of_record for r in records})

    # ── THE CONTRIBUTION_RANKING ROWS: ONE ROW PER REAL FAILURE MODE, THE BAR IS HOW MANY ────
    #
    # The archetype ranks CONTRIBUTORS to a total, so the contributor here is the failure MODE
    # and the magnitude is its occurrence count across everything the caller may view. One row
    # per RECORD would make every contribution 1 and the "ranking" a list; one row per platform
    # would answer a different question than the verb's name. Order and magnitude are the SAME
    # quantity this time (count, descending), unlike `find_orphaned_hazards`, so the bars ARE
    # monotonic with rank. Ties break on the mode's name so the order is deterministic.
    #
    # ONLY REAL MODES ARE RANKED (RULED 2026-12-14, architect). A failure whose source recorded
    # no mode (None, empty, or blank) is not a mode: "nobody recorded why" is not a cause, and it
    # can be the LARGEST group, so ranking it would put it first among "the top failure modes".
    # Those failures are listed apart, with their count and records, in `no_recorded_mode`. Shares
    # stay out of ALL failures, the ones with no mode included, so a mode's share is not
    # inflated by dropping them, and the rows' shares plus `no_recorded_mode.share_of_total`
    # sum to 1.
    #
    # ROW FIELDS PASS THROUGH THE PROJECTOR VERBATIM, so the provenance rides inside each row:
    # `record_ids` and `citations` are what keep the card CITATIONS-NOT-NARRATIVE (ADR-0051 §5).
    # No `favourable` key, for the reason `find_orphaned_hazards` gives: a failure has no good
    # direction. A part with no VISIBLE failure yields `rows: []` and the card says "no
    # contributors recorded" - the same truth the `note` states, drawn by the renderer's own
    # refusal vocabulary rather than a fabricated zero-row.
    by_mode: Dict[str, List[Any]] = {}
    no_mode: List[Any] = []
    for r in records:
        if (r.failure_mode or "").strip():
            by_mode.setdefault(r.failure_mode, []).append(r)
        else:
            no_mode.append(r)
    total = len(records) or 1
    ordered = sorted(by_mode.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    rows = [
        {
            "rank": i,
            "entity_id": mode,
            "entity_name": mode,
            "contribution": len(rs),
            "share_of_total": round(len(rs) / total, 4),
            "platforms": sorted({r.platform for r in rs}),
            "record_ids": [r.record_id for r in rs],
            "citations": [r.citation for r in rs],
        }
        for i, (mode, rs) in enumerate(ordered, start=1)
    ]

    if not records:
        return {
            "refused": True,
            "outcome": "no_failures_recorded",
            "part_number": part_number,
            "reason": (
                f"no failures recorded for part '{part_number}': no source this engine reads "
                "holds a failure for it"
            ),
        }

    out: Dict[str, Any] = {
        "refused": False,
        # THE ARCHETYPE'S KEY AND ENVELOPE. `failures` stays beside `rows` because the seals and
        # the one-record-per-failure reading consumers use read it by name.
        "rows": rows,
        "no_recorded_mode": {
            "count": len(no_mode),
            "share_of_total": round(len(no_mode) / total, 4),
            "platforms": sorted({r.platform for r in no_mode}),
            "record_ids": [r.record_id for r in no_mode],
            "citations": [r.citation for r in no_mode],
        },
        "value_label": "failures",
        "value_unit": "failures",
        "scope_label": part_number,
        "part_number": part_number,
        "critical_items_checked": len(SAFETY_ITEMS),
        "failure_count": len(records),
        "platforms": platforms,
        "systems_of_record_cited": systems,
        "failures": [
            {
                "record_id": r.record_id,
                "platform": r.platform,
                "system_of_record": r.system_of_record,
                "failure_mode": r.failure_mode,
                "observed_on": r.observed_on,
                "citation": r.citation,
            }
            for r in records
        ],
    }
    out["note"] = (
        f"No failure is recorded for {part_number} across the systems of record this engine "
        "reads; the check ran and found none."
        if not records
        else (
            f"{len(records)} failure(s) for {part_number} across {len(platforms)} program(s) "
            f"and {len(systems)} system(s) of record."
            + (
                f" {len(no_mode)} of {len(records)} failure(s) have no recorded mode and are "
                "not ranked."
                if no_mode
                else ""
            )
        )
    )
    return out


def _month(observed_on: str) -> Optional[str]:
    """Calendar month `YYYY-MM` of an ISO date string, or None when it is not one."""
    try:
        d = _date.fromisoformat(observed_on)
    except (TypeError, ValueError):
        return None
    return f"{d.year:04d}-{d.month:02d}"


def _months_between(first: str, last: str) -> List[str]:
    y, m = int(first[:4]), int(first[5:])
    ly, lm = int(last[:4]), int(last[5:])
    out = []
    while (y, m) <= (ly, lm):
        out.append(f"{y:04d}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return out


def failure_trend_for_this_platform_by_month(state: Any = None, *, platform_id: str) -> Dict[str, Any]:
    """Failures on one platform, counted by month (ADR-0056 Phase 1, second verb). READ-ONLY.

    DECISIONS, STATED:
      * BUCKET FIELD: `observed_on`, the only date a failure record carries (the date the failure
        was observed). Not a filing date: the source does not give one.
      * TIMEZONE: NONE. `observed_on` is a calendar DATE, not an instant, so the month is read off
        the date as written; converting a date through a zone would invent a shift.
      * EMPTY MONTHS APPEAR, zero-filled, across the contiguous range from the first to the last
        month the CALLER MAY SEE. A gap is a fact (none that month), and a series with holes
        cannot be charted honestly. The range comes from the VISIBLE records only, so it cannot
        leak that a hidden record exists.
      * A record whose date does not parse is NOT dropped and NOT bucketed: it is counted under
        `undated` with its citation.

    THE PROGRAM FILTER IS THE FIRST VERB'S, per record, BEFORE grouping (`_visible_records`), so a
    non-member person gets the same empty well-formed answer a platform with no failures gets, an
    unmapped platform is denied, no person raises `NoPerson` (422), Topaz down raises
    `ProgramAuthorizationUnavailable` (503). Records come from the same `SystemOfRecordQuery`
    connectors as `what_failed_on_this_part`, cited `<connector>:<record_id>`.

    A platform nobody knows refuses (unknown platform), distinct from a known platform that
    shows nothing.
    """
    if not platform_id:
        return {"refused": True, "reason": "which platform?"}
    if platform_id not in PLATFORM_IDS:
        return {"refused": True, "reason": f"unknown platform '{platform_id}'"}

    records = _visible_records(
        sorted(failure_source.gather(failure_source.BY_PLATFORM, platform_id),
               key=lambda r: r.record_id))
    by_month: Dict[str, List[Any]] = {}
    undated: List[Any] = []
    for r in records:
        mo = _month(r.observed_on)
        (by_month.setdefault(mo, []) if mo else undated).append(r)
    months = []
    if by_month:
        for mo in _months_between(min(by_month), max(by_month)):
            rs = by_month.get(mo, [])
            months.append({
                "month": mo,
                "failure_count": len(rs),
                "failure_record_ids": [r.record_id for r in rs],
                "citations": [r.citation for r in rs],
            })
    systems = sorted({r.system_of_record for r in records})
    # ── THE MULTI_SERIES AXIS KEYS: `rows` KEYED BY `period`, `series` DECLARING THE NUMBER ──
    #
    # Same convention as cost_unit_price_trend: the domain list (`months`) keeps its name and the
    # archetype gets its own keys beside it, because one word meaning two things in one payload is
    # how a renderer draws the wrong half. `failure_count` is the single declared series; zero-
    # filled months stay as real zeros (a gap is a fact), which the renderer's "a declared series
    # appears in no row" test treats as present because 0 is a number. The unit is the noun
    # "failures" - a count, not a currency - and the renderer prints an unknown unit bare.
    rows = [
        {
            "period": m["month"],
            "failure_count": m["failure_count"],
            "failure_record_ids": m["failure_record_ids"],
            "citations": m["citations"],
        }
        for m in months
    ]
    return {
        "refused": False,
        "rows": rows,
        "series": [{"key": "failure_count", "label": "Failures", "unit": "failures"}],
        "value_label": "Failures per month",
        "scope_label": platform_id,
        "platform_id": platform_id,
        "bucket": "observed_on, calendar month (YYYY-MM), no timezone; empty months included",
        "failure_count": len(records),
        "months": months,
        "undated": {"count": len(undated), "citations": [r.citation for r in undated]},
        "systems_of_record_cited": systems,
        "note": (
            f"No failure is recorded for {platform_id} across the systems of record this engine "
            "reads; the check ran and found none."
            if not records
            else f"{len(records)} failure(s) on {platform_id} over {len(months)} month(s)."
        ),
    }
