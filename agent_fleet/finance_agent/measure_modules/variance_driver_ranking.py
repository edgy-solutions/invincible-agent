"""Which contributors to a variance are drivers, and in what order. ADR-0053 §1.

2.0.0 (the wire agreed with cortex 2026-11-23): THE REMAINDER IS ONE ROW. When `top_n` truncates, the
ranked rows are followed by exactly ONE row, `node_kind: "other"`, named `OTHER_LABEL`, whose
`contribution` is the signed sum of the withheld contributors and whose `members` are those
contributors, in the ranking's own order. Every ranked row is `node_kind: "item"`. No row carries
`withheld_contributors` or `withheld_contribution` any more. The figures of the ranked rows are
unchanged from 1.0.0; the SHAPE changed, which is why the version is a major one and a drill value
minted under 1.0.0 is stale.

EXTRACTED FROM `measures.fin_variance_drivers` 2026-09-12, BEHAVIOUR-PRESERVING, values
unchanged. ADR-0053 §7 names this verb as the first extraction and gives the reason: it
**ranks by `abs(contribution)`**, so the money ruling's *"producers and any consumer that
subtracts or compares"* clause catches it. **The ranking is the measure**, which is why this
module owns the ordering rules and not the payload shaping.

── WHAT THIS MODULE DELIBERATELY DOES NOT OWN ──────────────────────────────────────────────
The **variance convention** (`_variance`, `_is_favourable`) stays in `measures.py`. Those have
five and three callers respectively across other verbs; they are the engine's vocabulary, not
this measure's, and moving them would widen a behaviour-preserving extraction into a change
touching verbs nobody is checking today.

Nor does it own **state access**. The caller gathers; this computes. That is the seam that
makes "no I/O" true rather than aspirational.

── THE DECIMAL PASS IS NOT THIS COMMIT, AND MAY NOT BE BEHAVIOUR-PRESERVING ────────────────
ADR-0053 §7: *"Decimal can reorder a tie that float resolved arbitrarily, which is a
deliberate value change — exactly the thing that must not be entangled with a refactor."*
`_ordering_is_stable_on_ties` below is where that will show, and it is documented now so the
reader of the Decimal diff knows where to look.
"""
from __future__ import annotations

from typing import Any, Iterable, Optional

#: This module's own version, not the engine's. Bumping it is a claim that figures may change.
#: 1.0.0 was the extracted-unchanged state: the same numbers the inline form produced. 2.0.0 serves
#: the withheld tail as one `other` row instead of a pair of fields on every row.
VERSION = "2.0.0"

#: The field ranked on. Named rather than inlined because the ordering rule and the field it
#: reads are one decision, and a caller passing rows with a different key should fail loudly
#: rather than rank everything at zero.
CONTRIBUTION_FIELD = "contribution"

#: The label of the remainder row: the variance tree's sink label (`variance_decomposition.OTHER_LABEL`),
#: stated again here because a module may not import its siblings; a seal holds the two equal.
OTHER_LABEL = "All other"


def rank_drivers(
    rows: Iterable[dict[str, Any]],
    *,
    top_n: int,
) -> list[dict[str, Any]]:
    """Drop non-contributors, order by absolute contribution, truncate, and serve the tail as one row.

    `rows` are candidate contributor rows already carrying a `contribution`. They are MUTATED
    in place with `rank` and `node_kind: "item"`. When truncation occurs ONE `other` row is
    appended and returned last: `node_kind`, `entity_name`, `contribution` and `members` only; the
    verb fills what it owns (share, favourability, kind, unit, scope).

    FOUR RULES, and each was a decision in the original:

    1. **A contributor of nothing is not a driver.** A zero contribution is dropped rather
       than ranked last. It is not a small driver; it is not one.
    2. **Order by ABSOLUTE contribution, with the sign left on the row.** Favourable
       contributors are ranked too, and that is not a completeness gesture: ranking only the
       unfavourable rows produces a list whose magnitudes sum to MORE than the variance they
       claim to explain, and a reader doing the obvious arithmetic finds the numbers do not
       add up.
    3. **Rank is 1-based and assigned after truncation**, so the visible list reads 1..n.
    4. **The tail is ONE row, served last.** `top_n` hiding contributors without saying so is a
       partial list that looks complete. When contributors are withheld the list ends with a single
       `other` row: no `rank`, no `entity_id`, nothing that lets it be taken for an entity. Its
       `contribution` is the SIGNED sum of the withheld contributions, so it reconciles against
       the total as the ranked rows do, and its `members` are `{entity_id, entity_name,
       contribution}` in the ranking's own order (a zero contributor was dropped by rule 1 and is
       none of them). With nothing withheld there is no such row, and nothing else marks it.
    """
    if top_n < 1:
        # A GUARD ON THE MODULE'S OWN CONTRACT, raised as ValueError rather than the engine's
        # NotInModel: a measure module may not depend on engine exception types (§1, no
        # imports beyond its own needs). The VERB keeps its own NotInModel check with its own
        # message, so the caller-facing refusal is unchanged by this extraction.
        raise ValueError(f"top_n must be at least 1, got {top_n!r}")

    scored = [r for r in rows if r.get(CONTRIBUTION_FIELD)]
    scored.sort(key=lambda r: abs(r[CONTRIBUTION_FIELD]), reverse=True)

    ranked = scored[:top_n]
    for i, row in enumerate(ranked, start=1):
        row["rank"] = i
        row["node_kind"] = "item"

    tail = scored[top_n:]
    if tail:
        ranked.append({
            "node_kind": "other",
            "entity_name": OTHER_LABEL,
            CONTRIBUTION_FIELD: sum(r[CONTRIBUTION_FIELD] for r in tail),
            "members": [{"entity_id": r["entity_id"], "entity_name": r["entity_name"],
                         CONTRIBUTION_FIELD: r[CONTRIBUTION_FIELD]} for r in tail],
        })
    return ranked


def share_of_total(contribution: Any, total: Any) -> Optional[Any]:
    """A contributor's share, or None where the total is zero.

    NONE, NOT ZERO. A variance of zero has no contributors-as-a-proportion — the ratio is
    undefined, not "nobody contributed". Both substitutes are assertions nobody made, and a
    card would draw either as a real share. Same rule as `measures._ratio`, stated here
    because this module cannot import it without taking a dependency the contract forbids.
    """
    return (contribution / total) if total else None


def _ordering_is_stable_on_ties() -> str:
    """Documentation-as-code for the property the Decimal pass will test.

    `list.sort` is stable, so contributors with equal `abs(contribution)` keep the order the
    CALLER built them in — which is the order `state.accounts_of` / `state.work_packages`
    returns. That is deterministic today and it is not a DECLARED ordering: nothing asserts
    what happens between two exact ties.

    ADR-0053 §7 flags that the Decimal pass may REORDER such a tie, which would be a
    deliberate value change. This function exists so that sentence has a named place in the
    code rather than living only in the ADR.
    """
    return "stable; ties keep caller order; not a declared ordering"
