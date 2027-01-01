"""The graphs a policy-rules read names — PURE.

Born generic per the generic-at-birth rule (AGENTS.md): the route ``/policy_rules`` knows nothing about
any one domain. The caller's domain arrives as a graph name, and the rule VOCABULARY (the rule-type IRI,
the change-class predicate) is config. engine-o is a thin typed-triples reader: `MeshOntology.
construct_where` serves the rule subgraph as Turtle, and the loading/validation lives with the loader
(restate_analyst), so there is no second copy of the ingest-gate validator.
"""
from __future__ import annotations

OWL_ONTOLOGY = "http://www.w3.org/2002/07/owl#Ontology"


def names_a_graph(domain: str) -> bool:
    """False for a name with no letter or digit in it: it names no graph, and nothing is read for it."""
    return any(c.isalnum() for c in domain or "")


def _san(domain: str) -> str:
    """Graph names are internal + controlled; keep only alnum/underscore (no injection surface). A name
    that names no graph is refused here and never replaced by another (saf, 2026-12-25)."""
    if not names_a_graph(domain):
        raise ValueError("the name given names no graph")
    return "".join(c for c in domain if c.isalnum() or c == "_")


def graphs_of(domain: str) -> tuple[str, str]:
    """The read-union a domain's triples live in: vocabulary graph + instances graph (mirrors
    engine-o's execute_sparql scoping so this reader sees the same content any consumer would)."""
    vocab = f"http://internal/{_san(domain)}"
    return vocab, f"{vocab}_INSTANCES"
