"""A request shape is never offered as a subject class (fault d, architect 2026-12-31).

THE MEASURED DEFECT. On D-1, D-3 and D-6 of the thirty, `/resolve` offered
`mesh:DatasetAnalysisRequest` beside `idp#Dataset` for "analyze the dataset X", and the classifier
took it. The class's own comment says what it is: "Input shape for analyzeDataset — names a dataset
and the analytical question" (`setup/ontologies/mesh_system.ttl`). A request shape describes what an
engine accepts, not a kind of thing a person asks about. Its words echo the question's wording by
construction, so any model will pick it.

THE RULE. `mesh:Request` ("anything an engine accepts as input") and every class under it is never a
served option, whatever verb edge it carries, so the productive-option gate never keeps it. A leftover
edge on such a class (rev-c's inference for D-1) cannot keep it on the list. The input-declared pool
drops it too. When the served lookup gives nothing and the gate stands down, it is still removed.

WHY THROUGH THE GATE AND NOT BEFORE IT. The gate's branches decide what an emptied pool means. A pool
that held only a request shape then goes on as any pool of dead ends does: to the question's declared
input, and failing that to the admission rule's `no_compatible_verbs`, which reaches the generalist.
Dropping the shape before the gate would turn that pool into an empty recall, `subject_unknown`, which
abstains without the generalist. The 28-routes row `e2e-anchor-fuel-pump` (a pool of
`mesh:KnowledgeQuery` alone) is the case.

THE DATA IS THE ONTOLOGY. `REQUEST_SHAPES` is the closure of `rdfs:subClassOf mesh:Request` in
`setup/ontologies/mesh_system.ttl`. It is copied here because Engine O's image does not carry
`setup/`. `tests/routing/test_a_request_shape_is_never_a_subject.py` fails when the two differ, so a
new request shape in the ontology cannot be missed here.

WHAT IT DOES NOT CHANGE. A verb declared on a request shape still runs where it is called by name:
`resolveInstance` is the phone-book pre-step, `enumerateInstances` the option source of a menu, and
`analyzeWithCodeAgent` the generalist an empty pool reaches anyway. Only the class contest stops
offering the shape as the subject.

Pure: no I/O, no import from main.
"""
from __future__ import annotations

from typing import Iterable

MESH = "http://invincible-agent/mesh#"

#: The closure of rdfs:subClassOf mesh:Request in setup/ontologies/mesh_system.ttl, root included.
REQUEST_SHAPES: frozenset[str] = frozenset(MESH + name for name in (
    "Request",
    "AgentTask",
    "KnowledgeQuery",
    "GraphQuery",
    "CatalogAssetQuery",
    "CatalogScopeQuery",
    "DatasetAnalysisRequest",
    "InstanceIdentifier",
    "InstanceClass",
))

GATE = "request_shape"
REASON = "input_shape_not_a_subject"


def is_request_shape(uri: object) -> bool:
    return str(uri or "") in REQUEST_SHAPES


def without_request_shapes(candidates: Iterable[dict]) -> tuple[list[dict], list[dict]]:
    """The candidates that are not request shapes, and one exclusion record per one that was.

    The record has the form of the productive-option gate's, so a reader of the route record sees
    which gate removed the class and why.
    """
    kept: list[dict] = []
    excluded: list[dict] = []
    for c in candidates:
        if is_request_shape(c.get("uri")):
            excluded.append({
                "kind": "class",
                "uri": str(c.get("uri") or ""),
                "gate": GATE,
                "disposal": "removed",
                "reason": REASON,
            })
        else:
            kept.append(c)
    return kept, excluded


def as_request_shape_record(record: dict) -> dict:
    """A gate's removal record, relabelled when the class it removed is a request shape.

    The gate removes such a class because it is never served, and would say `no_verb_in_scope`.
    The class was removed for being a request shape, so the record says that.
    """
    if record.get("kind") == "class" and is_request_shape(record.get("uri")):
        return {**record, "gate": GATE, "reason": REASON}
    return record
