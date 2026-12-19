"""Slot declarations for Engine F's six verbs, DERIVED from the measure signatures.

BORN DECLARING. Every engine before this one registered what a verb is ABOUT (`input_uri`)
and what it PRODUCES (`output_uri`) and never what it TAKES — so the router could not know a
slot was missing, only that nothing cleared threshold, which is why a slot-shaped question
surfaced as `NO_VERB_CLASSIFIED` (an INFORMATION gap wearing a threshold gap's clothes) and
why a spoken parameter was dropped in silence on every verb that had a default for it.

Engine F is the first engine to declare from its first registration. Nothing here is
retrofitted, and `fin_eac_calculation` is the reason it had to be: its mandatory `method`
slot IS the engine's designed refusal (ADR-0045), and a refusal the router cannot see is a
refusal that never fires.

── DERIVED, NOT HAND-KEPT ──────────────────────────────────────────────────────────────────
Names, types, enum values, defaults and mandatory-ness are read from `inspect.signature`.
The three EAC method names CANNOT drift from `EACMethod` because they are read out of the
`Literal`, in the same edit that would add a fourth formula. This repo has paid five times
for lists someone remembered instead of enumerated; this is not the sixth.

── ON THE DUPLICATION WITH `planning_agent/slots.py`, WHICH IS REAL ─────────────────────────
Lane 1 landed the same derivation for Engine P. This module is a SECOND implementation of it,
and that is a deliberate cost paid for two reasons: the extraction target would be
`agent_fleet/utils/`, which is shared code another lane is currently in; and the flat image
layout (`/app` IS the engine directory) means a cross-engine import does not survive
containerisation — `tests/test_agent_modules_survive_flat_layout.py` seals exactly that.

**FILED, NOT FIXED:** the derivation belongs in `agent_fleet/utils/slot_declarations.py`,
imported by both engines under the same flat/packaged idiom the mesh helpers already use.
Two copies of a derivation is precisely the shape both copies exist to remove, and a third
engine is the point at which it stops being a cost and becomes the defect.

── THE ONE FACT NO TYPE SYSTEM CARRIES ─────────────────────────────────────────────────────
Lane 1's finding, and it holds here: two `str` parameters can have opposite provenance —
one supplied by the route from context, the other necessarily spoken — and a type system
cannot tell them apart. So the KIND is declared by hand wherever mandatory-ness does not
already imply it.

**ENGINE F HAS ONE HANDLE SLOT AND NO CEREMONY VERBS, and that is a FACT rather than an
omission.** Engine P has both because it owns state a room creates: `baseline_state` is
resolved by the route, and the commit ceremony's rationale arrives through a governed UI
flow. Engine F owns no such state — ADR-0045 Decision 1 is that finance analysis is governed
READING, so there is no scenario handle to inject and no ceremony to supply. Its one handle is
`fin_drill_rows`' `drill`: an opaque value the engine served on an amount and the caller hands
back, so no question holds one and no model may write one. The empty kind is declared below as
empty rather than left out, so that a reader can tell it was considered.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, List, Optional

try:  # flat in the image (/app), packaged in the repo — see §5 of the engine runbook
    import measures
    import period_phrases
    from entities import fiscal_periods
    from utils.slot_declarations import NOT_A_SLOT, SLOT_KINDS, derive_slots
except ImportError:
    from agent_fleet.finance_agent import measures
    from agent_fleet.finance_agent import period_phrases
    from agent_fleet.finance_agent.entities import fiscal_periods
    from agent_fleet.utils.slot_declarations import NOT_A_SLOT, SLOT_KINDS, derive_slots

# `SLOT_KINDS` is now IMPORTED rather than reproduced. This module's note said it was
# "reproduced verbatim, in order, so a consumer reading declarations from either engine sees one
# vocabulary rather than two that agree" — two that agree is exactly what an extraction removes,
# and the re-export keeps every `from slots import SLOT_KINDS` working.

#: Supplied by the caller's own request, never spoken: `{verb: {parameter}}`. The router leaves
#: these out of what it asks the model to fill — see the module docstring.
HANDLE_SLOTS: Dict[str, set] = {"fin_drill_rows": {"drill"}}

#: Verbs whose parameters arrive through a governed UI flow. EMPTY FOR THIS ENGINE: no
#: finance verb mutates anything, so there is no ceremony to supply.
CEREMONY_VERBS: set = set()

#: The measure's own state handle. Never a parameter in any sense a caller would recognise.
#: The shared default says the same thing; bound here so the engine still names its own fact.
_NOT_A_SLOT = NOT_A_SLOT

_FIN = "http://invincible-agent/fin#"

#: A spoken slot whose value is an OPAQUE ID, mapped to the CLASS URI of the thing it names.
#:
#: WHY DECLARED RATHER THAN SNIFFED FROM THE `_id` SUFFIX. Lane 1 measured the cost of not
#: declaring it: the filler emitted `site_id="Aurora"` at 0.92 confidence and the engine
#: answered `422 unknown site 'Aurora'` — an honest refusal to a perfectly answerable
#: question. Guessing from the suffix would re-derive a naming convention downstream, which
#: is the hand-maintained shape this module exists to remove.
#:
#: THE VALUE IS THE CLASS URI, NOT A KIND NAME, so a consumer filtering resolver candidates
#: compares `class_uri == referent` and needs no second map of its own.
_REFERENT_KIND = {
    "program_id": _FIN + "Program",
    "ca_id":      _FIN + "ControlAccount",
    # ── NOT ATTACHED TO ANY SLOT TODAY, and that is stated rather than left to be noticed.
    # No verb declares `wp_id`, `wbs_id` or `obs_id`, so these three entries are INERT:
    # `slots_for` only attaches a referent to a parameter that actually exists. Found
    # 2026-08-30 while measuring the resolvable-vs-routable asymmetry — the same measurement
    # that found the dead-end classes, looked at from the slot side.
    #
    # KEPT rather than deleted, because the drill-down is where they become live: the variance
    # tree already reaches work packages, and a verb that takes one is the obvious next step.
    # `test_referent_map_entries_are_attached_or_declared` asserts this set stays HONEST — an
    # entry here that neither attaches nor appears below is a claim about a slot that does not
    # exist, which is the remembered-list shape this module was written to remove.
    "wp_id":      _FIN + "WorkPackage",
    "wbs_id":     _FIN + "WBSElement",
    "obs_id":     _FIN + "OBSElement",
}

#: The `_REFERENT_KIND` keys that intentionally have no slot yet (see the note above).
UNATTACHED_REFERENTS = {"wp_id", "wbs_id", "obs_id"}

def _load_class_labels() -> Dict[str, str]:
    path = Path(__file__).with_name("class_labels.json")
    hint = "regenerate it with `python scripts/generate_fin_class_labels.py`"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise RuntimeError(f"{path} is missing or not valid JSON ({exc}); {hint}") from exc
    if (not isinstance(data, dict) or not data
            or not all(isinstance(k, str) and isinstance(v, str) and v.strip() for k, v in data.items())):
        raise RuntimeError(f"{path} is not a non-empty mapping of class URI to label; {hint}")
    return data


#: `{class URI: rdfs:label}`, GENERATED from `setup/ontologies/finance_extension.ttl` by
#: `scripts/generate_fin_class_labels.py` (its `--check` is the seal). Loaded once, beside this
#: module, so it resolves in the repo and in the flat image alike.
CLASS_LABELS: Dict[str, str] = _load_class_labels()

#: The engine's declared words for each parameter it fills, `program_id` and `ca_id` excepted
#: (those take their class's label). A label is DECLARED, never made from the name.
PARAM_LABELS: Dict[str, str] = {
    "window": "Periods",
    "period": "Period",
    "basis": "Basis",
    "version": "Version",
    "version_a": "Version",
    "version_b": "Compared with",   # `version_b` is subtracted from `version_a` (measure_verbs.py)
    "method": "EAC method",
    "figures": "Figures",
    "aspect": "Aspect",
    "level": "Level",
    "variance_kind": "Variance",
    "element": "Hierarchy element",
    "depth": "Depth",
    "max_depth": "Maximum depth",
    "materiality": "Materiality threshold",
    "top_n": "Number of drivers",
    "limit": "Rows per page",
    "offset": "Starting row",
    "drill": "Drilled amount",
}

#: The words for each value of a CODE enum (a `Literal`), `{parameter: {value: label}}`. A value
#: with no entry is refused at load by `check_labelled`.
VALUE_LABELS: Dict[str, Dict[str, str]] = {
    "method": {
        "CPI": "Cost efficiency (CPI)",
        "CPI_SPI": "Cost and schedule efficiency (CPI and SPI)",
        "REMAINING_AT_BUDGET": "Remaining work at budget",
    },
    "level": {"control_account": "Control account", "work_package": "Work package"},
    "variance_kind": {"cost": "Cost", "schedule": "Schedule"},
    "basis": {"period": "This period only", "cumulative": "Cumulative to date"},
    "figures": {
        "cost_to_date": "Cost to date",
        "schedule_to_date": "Schedule to date",
        "at_completion": "At completion",
        "versions": "Between two versions",
        "eac_methods": "Across EAC methods",
    },
    "aspect": {
        "where": "Where it sits",
        "who": "Who owns it",
        "why": "What drove it",
        "bridge": "A bridge",
        "over_time": "Over time",
        "all": "Everything",
    },
}

#: The words that DECIDE each value of a compare argument, `{argument: {value: [phrase]}}`, declared
#: once (step 5a, ruling 3: a phrasing sits under the value it decides). The registration carries
#: them on the argument's slot as `value_phrases`; no per-value vocabulary existed to carry them.
#: `tests/routing/test_no_two_values_of_one_argument_share_a_phrase.py` seals that no phrase sits
#: under two values of one argument. Keys are the `Figures` / `Aspect` values; a value may be absent.
VALUE_PHRASES: Dict[str, Dict[str, List[str]]] = {
    "figures": {
        "at_completion": ["eac variance", "estimate at completion less budget",
                          "variance at completion flow"],
        "versions": ["version difference", "difference between two versions",
                     "compare two versions"],
    },
    "aspect": {
        "where": ["where does it sit", "by work breakdown structure", "which branches"],
        "who": ["by owner"],
        "why": ["what drove it"],
        "bridge": ["bridge"],
        "over_time": ["each month", "over time"],
        "all": ["everything"],
    },
}


def fin_compare(program_id: str, figures: measures.Figures, aspect: measures.Aspect = "all") -> None:
    """THE SIGNATURE the compare action's slots are derived from (never called). `figures` has no
    default, so it is spoken-mandatory with its values read out of the `Literal`; `aspect`'s default
    is the declared `all`. The version slots are the served row's, added at registration."""
    raise NotImplementedError("a signature for `slots_for`; `main._compare_envelope` serves it")


#: Slot-derivation stubs: a name `slots_for` derives from though `measures` has no such function.
_STUBS = {"fin_compare": fin_compare}


def resolve_label(name: str, referent: Optional[str] = None,
                  declared: Optional[str] = None) -> Optional[str]:
    """THE ONE RESOLUTION RULE for a parameter's label, in order: the label the overlay row
    declares for it; `PARAM_LABELS[name]`; the `rdfs:label` of the slot's referent class; none.
    NEVER derived from the name: title-casing `program_id` would hide a missing declaration."""
    if declared:
        return declared
    if name in PARAM_LABELS:
        return PARAM_LABELS[name]
    if referent and referent in CLASS_LABELS:
        return CLASS_LABELS[referent]
    return None


def apply_label(slot: dict, declared: Optional[str] = None) -> dict:
    """`slot` with its `label` resolved by `resolve_label`, and no `label` key when none resolves
    (a copied record never keeps the label of the record it was copied from)."""
    out = {k: v for k, v in slot.items() if k != "label"}
    label = resolve_label(slot["name"], slot.get("referent"), declared)
    if label is not None:
        out["label"] = label
    return out


def copy_slot(template: dict, name: str, values: List[str], value_labels: Optional[Dict[str, str]],
              declared: Optional[str] = None) -> dict:
    """`template`'s shape under another name: its own `values`, its own `value_labels` and its own
    label, never the template's (`method`'s "EAC method" and its three value labels)."""
    rec = apply_label({**template, "name": name, "values": list(values)}, declared)
    rec.pop("value_labels", None)
    if value_labels is not None:
        rec["value_labels"] = dict(value_labels)
    return rec


def check_labelled(verb: str, slots: List[dict]) -> None:
    """Refuse, at load, the first slot (any kind) with no non-empty `label`, or with `values` that
    `value_labels` does not cover with non-empty strings."""
    for s in slots:
        label = s.get("label")
        if not isinstance(label, str) or not label.strip():
            raise ValueError(
                f"{verb}: parameter {s['name']!r} has no label; declare `label` on the row's param, "
                f"or add it to PARAM_LABELS, or give it a referent whose class has an rdfs:label")
        if s.get("values"):
            vl = s.get("value_labels") or {}
            missing = [v for v in s["values"]
                       if not isinstance(vl.get(v), str) or not vl[v].strip()]
            if missing:
                raise ValueError(
                    f"{verb}: parameter {s['name']!r} has values with no label: {missing}; "
                    f"`value_labels` must cover every value with a non-empty string")


#: Slots whose value is a fiscal period. Their vocabulary is DATA, not a `Literal`, so it
#: cannot come from the signature — `window: Optional[list[str]]` states the shape and
#: nothing about which strings are periods. Attached by `with_live_vocabularies` below.
_PERIOD_SLOTS = {"window"}


# `_is_union` and `_type_of` MOVED 2026-09-11 to `agent_fleet/utils/slot_declarations.py`, at
# the third consumer (Engine S, ADR-0051 §4) — the trigger this module's own FILED-NOT-FIXED
# note named. The container-is-part-of-the-contract evidence moved with them, because the
# knowledge is what makes the rule survive an edit.
#
# ONE LOCAL NOTE DID NOT MOVE, because it is Engine F's rather than the derivation's: this
# engine's `periods_in` also wraps a bare string defensively, so a wrong container declaration
# would be survivable here. It is still declared correctly — a runtime that tolerates a wrong
# declaration does not make the declaration right, and the tolerance is a second line rather
# than a licence.


def _window_values(periods: List[str], calendar: Any) -> tuple[List[str], dict[str, str]]:
    """The values the `window` slot offers, in this order and without repeats: the calendar's period labels, then
    its quarter, half and fiscal-year labels, then the listed phrases. Each maps to itself; a phrase carries a
    short gloss. With no calendar object, the period labels alone and the phrases."""
    values = list(periods)
    phrases = period_phrases.settings()
    if not phrases.declared:   # the file is missing or broken: the period labels alone (the answer says so)
        return values, {v: v for v in values}
    if calendar is not None:
        for attr in ("quarter", "half", "fiscal_year"):
            values += [getattr(r, attr) for r in calendar.periods if getattr(r, attr)]
    values += list(phrases.phrases)
    values = list(dict.fromkeys(values))
    glosses = {"most_recent_complete": "most recent complete", "before_current": "before the current"}
    labels = {v: v for v in values}
    for key, ph in phrases.phrases.items():
        if ph.which == "last" and ph.n == 1 and ph.unit != "all":
            labels[key] = f"{key} ({glosses[phrases.last_means]} {period_phrases._SINGULAR[ph.unit]})"
    return values, labels


def with_live_vocabularies(
    records: List[dict], *, periods: List[str] | None = None, calendar: Any = None, phrases: bool = True
) -> List[dict]:
    """Attach data-dependent vocabularies to declarations that cannot carry their own.

    WHY THIS IS SEPARATE FROM `slots_for`. Enum values come from a `Literal` and are a fact
    about the CODE; fiscal periods come from the loaded model and are a fact about the DATA.
    Folding the second into the first would make `slots_for` depend on a store, and a pure
    signature-derivation is worth keeping pure. Registration calls both, because registration
    is the moment both are in hand.

    MEASURED CONSEQUENCE OF NOT DOING THIS, on the planning side: the filler answered "what
    does spend look like this quarter" with `window: ["this quarter"]` — not an invented
    period, the raw words — which reached the measure and raised `unknown fiscal period(s)`.
    THE WINDOW SLOT NOW OFFERS THE PHRASES: that same filler sends "this quarter" and it is on the list
    (`policy/fin_period_phrases.yaml`), so the engine reads it (`period_phrases.resolve`) instead of refusing
    it. The slot offers the calendar's period labels, its quarter, half and fiscal-year labels, then the
    phrases; anything else the router still refuses with the enum check it already has.
    """
    values = list(periods) if periods else list(fiscal_periods())
    window_labels = {v: v for v in values}
    if phrases:  # the built-ins resolve phrases and calendar labels; a declared measure reads periods only
        values, window_labels = _window_values(values, calendar)
    out = []
    for r in records:
        if r["name"] in _PERIOD_SLOTS and not r.get("values"):
            r = {**r, "values": values, "value_labels": dict(window_labels)}  # a label IS its value; a phrase has a gloss
        out.append(r)
    return out


def slots_for(fn_name: str) -> List[dict]:
    """The slot declarations for one verb, derived from its signature.

    The derivation lives in `utils/slot_declarations.py`. What stays here is Engine F's own:
    its handles (one) and its ceremonies (none: ADR-0045 Decision 1 makes this governed
    reading), and which names are referents and to what class URIs.

    No `decorate` hook: this engine's one data-dependent vocabulary is attached by
    `with_live_vocabularies` at registration, deliberately kept out of the pure derivation.
    """
    fn = getattr(measures, fn_name, None) or _STUBS.get(fn_name)
    if fn is None:
        return []
    labels = {n: lab for n in {*_REFERENT_KIND, *PARAM_LABELS}
              if (lab := resolve_label(n, _REFERENT_KIND.get(n))) is not None}
    recs = derive_slots(
        fn,
        handles=HANDLE_SLOTS.get(fn_name, set()),
        ceremony=fn_name in CEREMONY_VERBS,
        referents=_REFERENT_KIND,
        not_a_slot=_NOT_A_SLOT,
        labels=labels,
    )
    # A code enum's value labels: the ones declared, for the values the `Literal` has. A value with
    # none is left uncovered, and `check_labelled` refuses the registration.
    # `labels` covers the names this engine knows; `apply_label` runs the one rule over EVERY slot,
    # so a parameter nobody declared a label for is left with none and refused at registration.
    return [
        {**apply_label(r), "value_labels": {v: VALUE_LABELS.get(r["name"], {})[v]
                                            for v in r["values"] if v in VALUE_LABELS.get(r["name"], {})}}
        if r.get("values") else apply_label(r)
        for r in recs
    ]


def missing_mandatory(fn_name: str, params: dict) -> List[dict]:
    """The spoken-mandatory slots this call did not supply. The refusal's source of truth.

    THE REFUSAL IS BUILT FROM THE DECLARATION, WHICH IS THE POINT. `fin_eac_calculation`
    refuses a bare "what's the EAC" by naming the three methods — and those three names come
    out of the `Literal` through `slots_for`, not out of a message someone typed. A fourth
    formula added to `EACMethod` therefore appears in the refusal on the same edit that adds
    it, and a message and a signature that cannot disagree is the only kind that stays true.

    A value of `None` counts as NOT SUPPLIED. A router that fills a slot it could not
    resolve with an explicit null is reporting a gap, not answering one, and treating the
    key's presence as sufficient would convert that report into a `TypeError` three frames
    down — which is the same class of failure as the empty-result-means-absent one the
    measures refuse.
    """
    return [
        s for s in slots_for(fn_name)
        if s["kind"] == "spoken-mandatory" and params.get(s["name"]) is None
    ]


def refusal_for(fn_name: str, missing: List[dict]) -> str:
    """The message a missing-slot refusal carries. Names the CHOICE, never the field.

    "missing required parameter: method" is a dead end wearing a gate's clothes — it tells
    the asker they were wrong without telling them what would be right. Where the slot has a
    closed vocabulary, the options are named; where it names a thing in the model, the class
    is named so the asker knows what KIND of thing to say.
    """
    parts: List[str] = []
    for slot in missing:
        if slot.get("values"):
            parts.append(f"which {slot['name']} — " + ", ".join(slot["values"]) + "?")
        elif slot.get("referent"):
            kind = slot["referent"].rsplit("#", 1)[-1]
            parts.append(f"which {kind}?")
        else:
            parts.append(f"what {slot['name']}?")
    return " ".join(parts)
