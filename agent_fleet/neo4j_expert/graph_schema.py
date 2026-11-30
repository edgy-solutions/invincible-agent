"""What engine E tells its model about the graph: labels and relationship types, and no more.

Architect, 2026-11-29: "It sends the whole graph schema on every step. Send only what the question's
subject and domain need." The agent writes no Cypher, and none of its tools takes a property name,
so properties, types, counts and indexes were never usable. Its discovery tools reach only nodes in
the question's domain, so neither was any other domain's part of the graph.

A run that has a subject gets the subject's label, its neighbours one hop away, and the
relationships among those. One without gets the domain. `get_graph_schema` answers for any other
label of the domain.
"""
import re
from typing import Any, Callable, Iterable, NamedTuple, Optional

_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
#: The label the RDF import puts on every node it makes. It names no type.
_IMPORT_LABEL = "Resource"

#: `(cypher, params) -> rows`
Read = Callable[[str, dict], list]


class GraphSchema(NamedTuple):
    labels: frozenset          # of str
    edges: frozenset           # of (from label, relationship type, to label)


def is_identifier(name: Any) -> bool:
    return isinstance(name, str) and bool(_IDENT.fullmatch(name))


def _types(labels: Any, domain_label: str) -> list:
    """The labels that name a type and that the agent's tools accept."""
    return [x for x in labels or [] if is_identifier(x) and x not in (domain_label, _IMPORT_LABEL)]


def _edges(rows: Iterable[dict], domain_label: str) -> frozenset:
    return frozenset(
        (a, row["rel"], b) for row in rows if is_identifier(row["rel"])
        for a in _types(row["from_labels"], domain_label)
        for b in _types(row["to_labels"], domain_label))


_EDGE_COLUMNS = "RETURN DISTINCT labels(a) AS from_labels, type(r) AS rel, labels(b) AS to_labels"


def read_domain(read: Read, domain_label: str) -> GraphSchema:
    """The domain's labels, and the relationships whose two ends are both in it."""
    if not is_identifier(domain_label):
        raise ValueError(f"{domain_label!r} is not a domain label")
    d = domain_label
    nodes = read(f"MATCH (n:`{d}`) RETURN DISTINCT labels(n) AS labels", {})
    rels = read(f"MATCH (a:`{d}`)-[r]->(b:`{d}`) {_EDGE_COLUMNS}", {})
    return GraphSchema(frozenset(x for row in nodes for x in _types(row["labels"], d)), _edges(rels, d))


def read_one_hop(read: Read, domain_label: str, label: str) -> GraphSchema:
    """One label of the domain and what is one relationship away from it."""
    if not is_identifier(domain_label) or not is_identifier(label):
        raise ValueError(f"{label!r} in {domain_label!r} is not a label")
    d, n = domain_label, label
    rels = [*read(f"MATCH (a:`{n}`:`{d}`)-[r]->(b:`{d}`) {_EDGE_COLUMNS}", {}),
            *read(f"MATCH (a:`{d}`)-[r]->(b:`{n}`:`{d}`) {_EDGE_COLUMNS}", {})]
    edges = frozenset(e for e in _edges(rels, d) if n in (e[0], e[2]))
    return GraphSchema(frozenset({n}) | {x for e in edges for x in (e[0], e[2])}, edges)


def instance_labels(read: Read, domain_label: str, instance_id: str) -> list:
    rows = read(f"MATCH (n:`{domain_label}` {{uri: $uri}}) RETURN DISTINCT labels(n) AS labels",
                {"uri": instance_id})
    return [x for row in rows for x in _types(row["labels"], domain_label)]


def class_label(schema: GraphSchema, class_uri: str) -> list:
    """The label of the domain that has the class's own name, whatever its case."""
    name = re.split(r"[#/:]", class_uri)[-1].lower()
    return [x for x in schema.labels if x.lower() == name]


def around(schema: GraphSchema, subjects: list) -> GraphSchema:
    """The subjects, their neighbours one hop away, and the relationships among those."""
    near = set(subjects)
    near |= {x for e in schema.edges if e[0] in subjects or e[2] in subjects for x in (e[0], e[2])}
    return GraphSchema(frozenset(near),
                       frozenset(e for e in schema.edges if e[0] in near and e[2] in near))


def compact(schema: GraphSchema) -> str:
    """One line of labels, then one line for each label and relationship type."""
    ends: dict = {}
    for a, rel, b in schema.edges:
        ends.setdefault((a, rel), set()).add(b)
    lines = ["Labels: " + ", ".join(sorted(schema.labels))]
    lines += [f"{a} -[{rel}]-> {', '.join(sorted(to))}" for (a, rel), to in sorted(ends.items())]
    return "\n".join(lines)


def for_question(read: Read, domain_label: str, instance_id: Optional[str] = None,
                 class_uri: Optional[str] = None) -> str:
    """The schema text of one question. `instance_id` and `class_uri` are the resolved subject's."""
    schema = read_domain(read, domain_label)
    subjects = instance_labels(read, domain_label, instance_id) if instance_id else []
    if not subjects and class_uri:
        subjects = class_label(schema, class_uri)
    subjects = sorted(set(subjects) & schema.labels)
    if not subjects:
        return compact(schema)
    return ("The part of the graph around " + ", ".join(subjects)
            + ". For any other label, call get_graph_schema(label).\n"
            + compact(around(schema, subjects)))
