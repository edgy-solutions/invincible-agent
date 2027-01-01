"""A request shape is never offered as a subject class (fault d, architect 2026-12-31).

THE MEASURED DEFECT. On D-1, D-3 and D-6 of the thirty, `/resolve` offered
`mesh:DatasetAnalysisRequest` beside `idp#Dataset` for "analyze the dataset X", and the classifier
took it. The class's own comment says what it is: "Input shape for analyzeDataset — names a dataset
and the analytical question" (`setup/ontologies/mesh_system.ttl`). A request shape describes what an
engine accepts, not a kind of thing a person asks about. Its words echo the question's wording by
construction, so any model will pick it.

THE RULE, AS RULED (architect 2026-12-31). "A class with a working verb of its own stays offered.
Only a class that is purely a verb's input shape is removed." Of the nine classes under
`mesh:Request` in the ontology, six are removed (`REQUEST_SHAPES`) and three stay
(`KEPT_WITH_A_VERB`), each with the verb that takes it as input:

- `mesh:AgentTask`, taken by `analyzeWithCodeAgent`;
- `mesh:InstanceClass`, taken by `enumerateInstances`;
- `mesh:InstanceIdentifier`, taken by `resolveInstance`.

A removed class is never a served option, whatever verb edge it carries, so the productive-option gate
never keeps it. A leftover edge on such a class (rev-c's inference for D-1) cannot keep it on the
list. The input-declared pool drops it too. When the served lookup gives nothing and the gate stands
down, it is still removed, and the reply says which ones were.

WHY THROUGH THE GATE AND NOT BEFORE IT. The gate's branches decide what an emptied pool means. A pool
that held only a request shape then goes on as any pool of dead ends does: to the question's declared
input, and failing that to the admission rule's `no_compatible_verbs`, with the record of what was
removed. Dropping the shape before the gate would turn that pool into an empty recall, whose reply
says no classes were found and records nothing. Both replies reach the generalist in the supervisor
(an UNKNOWN subject goes there whatever its reason, `subject_unknown` included); what differs is the
reason and the record a reader is given. The 28-routes row `e2e-anchor-fuel-pump` (a pool of
`mesh:KnowledgeQuery` alone) is the case.

THE DATA IS THE ONTOLOGY. `REQUEST_CLOSURE` is the closure of `rdfs:subClassOf mesh:Request` in
`setup/ontologies/mesh_system.ttl`. It is copied here because Engine O's image does not carry
`setup/`. `tests/routing/test_a_request_shape_is_never_a_subject.py` fails when the two differ, so a
new class under `mesh:Request` cannot be missed: it must be put on one side of the ruling or the other.

WHAT IT DOES NOT CHANGE. A verb declared on a removed class still runs where it is called by name.
Only the class contest stops offering the class as the subject.

Pure: no I/O, no import from main.
"""
from __future__ import annotations

from typing import Iterable

MESH = "http://invincible-agent/mesh#"

#: The closure of rdfs:subClassOf mesh:Request in setup/ontologies/mesh_system.ttl, root included.
REQUEST_CLOSURE: frozenset[str] = frozenset(MESH + name for name in (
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

#: The classes under mesh:Request that a working verb of their own takes as input, with that verb.
#: Ruled 2026-12-31: these stay offered.
KEPT_WITH_A_VERB: dict[str, str] = {
    MESH + "AgentTask": MESH + "analyzeWithCodeAgent",
    MESH + "InstanceClass": MESH + "enumerateInstances",
    MESH + "InstanceIdentifier": MESH + "resolveInstance",
}

#: The classes that are purely a verb's input shape. Never offered as a subject.
REQUEST_SHAPES: frozenset[str] = REQUEST_CLOSURE - frozenset(KEPT_WITH_A_VERB)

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


def removed_by_this_rule(records: Iterable[dict]) -> list[dict]:
    """The removal records this rule wrote, and no other gate's."""
    return [r for r in records if r.get("gate") == GATE]


def request_shapes_only_msg(records: Iterable[dict]) -> str:
    """The reply when the only classes left to offer were request shapes, and this rule removed them.

    It names what this rule removed and nothing else. A class another gate took out in the same
    pass, the access gate above all, is neither named nor counted (saf, 2026-12-31): the caller is
    told only about classes they could have been offered.
    """
    names = [str(r.get("uri") or "").rsplit("#", 1)[-1] for r in removed_by_this_rule(records)]
    return (
        f"The only classes found for your question describe what an engine accepts as input "
        f"— {', '.join(names)} — not a thing a question is about, so none was offered. "
        f"Name the thing you want to know about."
    )
