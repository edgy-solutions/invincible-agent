"""Which registered actions are left out of the model's list of actions.

An action registers `offered: false` to stay registered, callable and authorized while the
classifier's enum omits it. This is a tidy-up, not a permission: a failed read returns None and
the caller offers everything, so the setting can never stop routing.

Not used by `/find_compatible_verbs`: workflow steps and the interview check eligibility there,
and an unoffered action must stay eligible.
"""
from __future__ import annotations

# One registration saying false is enough to leave the action out.
NOT_OFFERED_CYPHER = (
    "MATCH (:OntologyClass)-[r]->(:OntologyClass) "
    "WHERE r.iri IS NOT NULL AND r.offered = false "
    "RETURN DISTINCT r.iri AS verb_iri"
)


def read_not_offered(driver) -> frozenset[str] | None:
    """The IRIs not offered, or None when the read could not be made.

    None is a failure, never an empty set: an empty set says "checked, nothing is withheld"."""
    if driver is None:
        return None
    try:
        with driver.session() as session:
            return frozenset(
                str(r["verb_iri"]) for r in session.run(NOT_OFFERED_CYPHER) if r["verb_iri"]
            )
    except Exception:  # noqa: BLE001 - any failure means "unread"
        return None
