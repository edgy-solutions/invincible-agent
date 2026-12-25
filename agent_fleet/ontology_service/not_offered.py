"""Which registered actions are left out of the model's list of actions.

An action registers `offered: false` to stay registered, callable and authorized while the
classifier's enum omits it. This is a tidy-up, not a permission: a failed read returns None and
the caller offers everything, so an outage can never stop routing.

Not used by `/find_compatible_verbs`: workflow steps and the interview check eligibility there,
and an unoffered action must stay eligible.

The statement is `NOT_OFFERED_CYPHER` in `utils/mesh_graph.py`: one registration saying false is
enough to leave the action out.
"""
from __future__ import annotations


def read_not_offered(graph, initiator) -> frozenset[str] | None:
    """The IRIs not offered, or None when the store did not answer.

    None is a failure, never an empty set: an empty set says "checked, nothing is withheld".

    An initiator the graph REFUSES raises, and is not caught here: that is a wiring fault, and
    None would turn it into "offer every action" on every request, with only a warning to show."""
    read = graph.not_offered(initiator)
    if read.outcome in ("failed", "unreachable"):
        return None
    return frozenset(str(r["verb_iri"]) for r in read.rows)
