"""The figures a data module links to, as the person who asked may see them.

The gateway's two figure reads both go through here: `GET /data_module/figures`, and the
`has_figures` hint on an answer's sources. The walk from a data module to its figures is the SDK's
`MeshGraphRouteReads`.

Who may read what is decided by one function the gateway passes in, `_readable_figures`: a data
module by its own sources, and a figure by its data module's sources and any of its own (saf,
2026-12-24). A figure rarely has a source of its own, so a node passes on its data module's sources
only once it is known to be a figure: it is labelled `Figure`, it has no label of a data module, and
it links to no figure itself. Any other node at the end of the link must pass by its own sources, as
a data module does. The labels are read each time, not assumed.

No figure is ever looked up by itself. `starts` leaves figures out, and the two reads here are the
only ones made.
"""
from __future__ import annotations

import logging
import secrets
from collections.abc import Callable, Collection, Sequence
from typing import Any

from iagent_mesh import Initiator
from iagent_mesh.interfaces import MeshGraphRouteReads, RedactionRecord
from iagent_mesh.results import MeshResult
from iagent_mesh.transport_auth import CallerIdentity, caller_for_log

from agent_fleet.utils.mesh_route_reads import Neo4jRouteReads, RouteEntity

logger = logging.getLogger(__name__)

HAS_FIGURE = "hasFigure"
_NODE = "Resource"  # every node imported from RDF
FIGURE = "Figure"
#: `mil:DataModule` and its subclasses in `setup/ontologies/mil_extension.ttl`.
MODULE_LABELS = ("DataModule", "DescriptiveDataModule", "Diagram", "FaultIsolationDataModule",
                 "IllustratedPartsDataModule", "ProcedureDataModule", "WorkPackage")
#: The other nodes that the document parsers link figures to.
OTHER_PARENTS = ("DitaNode", "IadsNode")
#: doc-tools adds this one to every node of a document after the import. It says nothing about what a
#: node is, and a node may lack it: that step only logs when it fails.
DOMAIN = "MAINTENANCE"
#: The adapter hides a node that carries any other label.
LABELS = (_NODE, FIGURE, *MODULE_LABELS, *OTHER_PARENTS, DOMAIN)

#: What the gate decides on. No SDK read gives these to a gate, so this one asks the store itself.
FACTS_CYPHER = """
MATCH (n:Resource) WHERE n.uri IN $uris
RETURN n.uri AS uri, n.source_url AS source_url, n.doc_id AS doc_id, labels(n) AS labels,
       EXISTS { (n)-[:hasFigure]->() } AS links_a_figure
"""

_PAGE = 500

#: `_readable_figures(subject, data module, figures, answers so far)`: None when the data module may
#: not be read, else one bool for each figure. It raises when the directory cannot answer.
Decide = Callable[[str, dict, list[dict], dict[str, bool]], "list[bool] | None"]


class FiguresNotRead(Exception):
    """The store could not answer. `reason` is safe to log: it quotes no exception's text."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def is_figure(node: dict) -> bool:
    labels = set(node["labels"])
    return FIGURE in labels and labels.isdisjoint(MODULE_LABELS) and not node["links_a_figure"]


def _audit(record: RedactionRecord) -> None:
    # A record does not say whether its subject was verified, so the line always gives the short hash.
    who = caller_for_log(CallerIdentity(record.subject, False, "redaction record"))
    logger.info("redaction operation=%s subject=%s withheld=%d",
                record.operation, who, record.redacted_count)


class FigureReads:
    """One person's figure reads in one request. It remembers what the directory answered, so make a
    new one for each request."""

    def __init__(self, driver: Any, who: Initiator, decide: Decide) -> None:
        self._driver, self._who, self._decide = driver, who, decide
        self._asked: dict[str, bool] = {}
        self._facts: dict[str, list[dict]] = {}
        self._from: list[str] = []         # the data modules the walk starts from
        self._module: dict | None = None   # one of them that this person may read
        self._outage: Exception | None = None

    # -- the two reads ---------------------------------------------------------------------------

    def which_have_figures(self, uris: Sequence[str]) -> dict[str, bool]:
        """For each of `uris`, whether `figures_of` would return at least one figure."""
        answers = dict.fromkeys(uris, False)
        starts = self.starts(list(answers))
        for i in range(0, len(starts), _PAGE):
            read = self._reads().has_neighbours(
                self._who, from_identities=starts[i:i + _PAGE], relationship=HAS_FIGURE, to_label=_NODE)
            answers.update((found.uri, found.has_neighbour) for found in self._rows(read))
        return answers

    def figures_of(self, uri: str) -> list[dict]:
        """The figures `uri` links to, by uri: `uri`, `label`, `url` and `rendering_origin`. It is
        empty for a data module that does not exist and for one this person may not read."""
        figures: list[dict] = []
        for start in self.starts([uri]):
            reads = self._reads()
            while True:
                pages = self._rows(reads.neighbours(
                    self._who, of_identity=start, relationship=HAS_FIGURE, direction="out",
                    label=_NODE, offset=len(figures), fields=("label", "hasURL", "renderingOrigin")))
                items = pages[0].items if pages else ()
                figures += [_figure(item.uri, item.fields) for item in items]
                if not items or len(figures) >= pages[0].total:
                    break
        return figures

    # -- the walk's start and its gates ----------------------------------------------------------

    def starts(self, uris: Sequence[str]) -> list[str]:
        """The `uris` a walk may start from: those in the graph that are not themselves figures.

        When there are none, the directory is still asked about the first. While it cannot answer, a
        uri that is not in the graph then gets the same answer as one that is."""
        try:
            self._learn(uris)
        except Exception as exc:  # noqa: BLE001 - whatever the driver raises
            raise FiguresNotRead(type(exc).__name__) from exc
        self._from = [u for u in uris if u.strip() and self._facts[u]
                      and not any(map(is_figure, self._facts[u]))]
        unknown = {label for u in self._from for n in self._facts[u] for label in n["labels"]} - set(LABELS)
        if unknown:
            logger.warning("figures are not read from a node labelled %s", sorted(unknown))
        if uris and not self._from:
            self._decide(self._who.subject, {"uri": uris[0]}, [], self._asked)
        return self._from

    def _learn(self, uris: Collection[str]) -> None:
        new = [u for u in uris if u not in self._facts]
        if not new:
            return
        facts: dict[str, list[dict]] = {u: [] for u in new}
        with self._driver.session(default_access_mode="READ") as session:
            for row in session.run(FACTS_CYPHER, uris=new):
                facts[row["uri"]].append(dict(row))
        self._facts.update(facts)

    def _passes(self, who: Initiator, node: dict) -> bool:
        try:
            if self._module is not None and is_figure(node):
                # Every data module the walk went out from has passed, so it does not matter which one
                # is named here: only the figure's own sources are still open.
                return self._decide(who.subject, self._module, [node], self._asked) == [True]
            return self._decide(who.subject, node, [], self._asked) is not None
        except Exception as exc:
            self._outage = exc  # the adapter keeps only its type
            raise

    def _may_read(self, who: Initiator, uris: Sequence[str]) -> list[str]:
        self._learn(uris)
        return [u for u in uris if self._facts[u] and all(self._passes(who, n) for n in self._facts[u])]

    def _label_gate(self, who: Initiator, labels: Sequence[str]) -> list[str]:
        """Every label once this person may read a data module the walk starts from, else none."""
        for uri in self._from:
            if self._may_read(who, [uri]):
                self._module = self._facts[uri][0]
                return list(labels)
        return []

    def _reads(self) -> MeshGraphRouteReads:
        return Neo4jRouteReads(
            driver=self._driver,
            entities={label: RouteEntity(key="uri", may_read=self._may_read) for label in LABELS},
            label_gate=self._label_gate,
            audit=_audit,
            cursor_key=secrets.token_bytes(32),  # neither read here has a cursor
            result_cap=_PAGE,
            match_properties={},
            order_properties={},
            closure_depths={},
            field_properties={_NODE: ("label", "hasURL", "renderingOrigin")},
        )

    def _rows(self, read: MeshResult) -> Sequence[Any]:
        if read.answered_ok:
            return read.rows or ()
        if self._outage is not None:
            raise self._outage
        raise FiguresNotRead(str(read.outcome))


def _figure(uri: str, fields: Any) -> dict:
    label = fields["label"]
    return {"uri": uri, "label": uri if label is None else label, "url": fields["hasURL"],
            "rendering_origin": fields["renderingOrigin"] or ""}
