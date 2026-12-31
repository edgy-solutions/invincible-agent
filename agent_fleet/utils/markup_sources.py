"""The sources whose pieces are a document's own text, read from its markup by a fixed parser.

A review asks whether a model wrote a piece correctly. No model wrote these, so a walk may show them
without one. That is DECLARED HERE AND NOWHERE ELSE (saf's ruling, 2026-12-28): a reader never works
it out from a node's label, and a source that is not listed stays withheld until it is reviewed.

What an entry covers is narrow:

* the root itself, and the pieces reached from it along `edges`. The same kind of node reached any
  other way is not covered;
* no piece that carries a stored sign of a model or of a missing review. The stored sign wins.

It lifts nothing else. Each root is still asked about as its own document, and nothing may call a
piece reviewed or approved because of it.

ADDING AN ENTRY IS SAF'S TO RULE. `tests/docs/test_the_data_module_reader.py` pins this list.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MarkupSource:
    name: str
    root_label: str
    root_prefix: str  # what a root's id begins with, in full: the id a document grant names
    edges: frozenset[str]
    writer: str  # the one path that may write these nodes


MARKUP_SOURCES: tuple[MarkupSource, ...] = (
    MarkupSource(
        name="S1000D data modules",
        root_label="DataModule",
        root_prefix="http://edgy-solutions.com/ontology/mil#dmc-",
        edges=frozenset({"hasProcedureSteps", "hasWarningNode", "requiresTool"}),
        writer="doc-tools: parsers/s1000d_rdf.py, by sync_jena_to_neo4j",
    ),
)


def markup_source(root_id: str) -> MarkupSource | None:
    """The declared source a root's id belongs to, or None."""
    for source in MARKUP_SOURCES:
        if root_id.startswith(source.root_prefix) and len(root_id) > len(source.root_prefix):
            return source
    return None
