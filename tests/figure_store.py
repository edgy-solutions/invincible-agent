"""A graph of data modules and their figures, for the tests of `src/iagent/figure_reads.py`.

It answers the facts read and the SDK adapter's own statements, by their shape. It does not show that
Neo4j accepts them.
"""
from __future__ import annotations

from src.iagent.figure_reads import FACTS_CYPHER
from tests.test_mesh_route_reads_conforms import _Store

#: What an imported data module and figure carry: the types, and the label doc-tools adds afterwards.
MODULE = ("Resource", "DataModule", "ProcedureDataModule", "MAINTENANCE")
FIGURE = ("Resource", "Figure", "MAINTENANCE")


def node(uri, labels=FIGURE, **props):
    return tuple(labels), {"uri": uri, **props}


class FigureStore(_Store):
    """`nodes` is `{name: node(...)}`; `links` is the `hasFigure` pairs, by name."""

    def __init__(self, nodes, links, **kw):
        super().__init__(nodes=nodes, edges=[(a, "hasFigure", b) for a, b in links], **kw)
        self.facts_read: list[list[str]] = []

    def run(self, cypher, **params):
        if cypher != FACTS_CYPHER or self.run_raises:
            return super().run(cypher, **params)
        self.facts_read.append(list(params["uris"]))
        return [{"uri": p["uri"], "source_url": p.get("source_url"), "doc_id": p.get("doc_id"),
                 "labels": list(labels), "links_a_figure": any(a == n for a, _, _ in self.edges)}
                for n, (labels, p) in self.nodes.items() if "Resource" in labels and p["uri"] in params["uris"]]


def store_of(modules, **kw) -> FigureStore:
    """From `{data module uri: (its properties or None, [each figure's properties])}`. A figure two
    data modules link to is one node."""
    nodes, links = {}, []
    for uri, (props, figures) in modules.items():
        if props is None:
            continue
        nodes[uri] = (MODULE, {**props, "uri": uri})
        for figure in figures:
            nodes[figure["uri"]] = (FIGURE, figure)
            links.append((uri, figure["uri"]))
    return FigureStore(nodes, links, **kw)
