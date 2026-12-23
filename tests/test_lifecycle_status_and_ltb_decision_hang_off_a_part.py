"""ADR-0065 slice C, sealed: ``lifecycle_status`` (with ``as_of``) and ``ltb_decision`` hang off
the one ``ps:Part``, and each carries the fields its shipped contract names and no others.

``test_product_structure_vocabulary.py`` already holds the menu rule, the absent-versus-null
wording and the LTB fields' ranges. It does not hold what this file does:

  * each class is declared, with one label, the contract's name as its ``skos:altLabel`` and
    exactly the IOF Core parent it was given;
  * each is linked to a ``ps:Part``, and to nothing else: not by a second property, not by a
    property defined from one of the links, not by a restriction on another class, and not through
    a subclass or an equivalent class;
  * a lifecycle status carries exactly one ``ps:asOf`` (ADR-0065 ruling 3), said as a restriction
    on the class, while ``ps:asOf`` itself keeps no domain because it dates every assertion;
  * the vocabulary's fields and iagent-mesh's ``LifecycleStatus`` and ``LtbDecision`` agree,
    field for field, so a field added on either side turns this red.

Read from ``product_structure_extension.ttl`` directly, as #873's and #881's seals read
``mesh_system.ttl``. No cluster, and no model.

Run:  uv run --frozen --extra agent-fleet python -m pytest tests/test_lifecycle_status_and_ltb_decision_hang_off_a_part.py -q
"""
from __future__ import annotations

from pathlib import Path

import pytest

rdflib = pytest.importorskip("rdflib", reason="ontology parsing needs rdflib")
from rdflib.namespace import OWL, RDF, RDFS, SKOS, XSD  # noqa: E402

_TTL = Path(__file__).resolve().parents[1] / "setup" / "ontologies" / "product_structure_extension.ttl"
_PS = rdflib.Namespace("http://internal/sustainment/product#")
_IOF = rdflib.Namespace("https://spec.industrialontologies.org/ontology/construct/")

#: class -> (the contract's name, its one named parent)
_CLASSES = {
    "LifecycleStatus": ("lifecycle_status", _IOF.DescriptiveInformationContentEntity),
    "LtbDecision": ("ltb_decision", _IOF.PlanSpecification),
}

#: The link between each class and the part: property -> (domain, range).
_PART_LINKS = {
    "lifecycleStatus": ("Part", "LifecycleStatus"),
    "ltbFor": ("LtbDecision", "Part"),
}

#: Every object property between a class and a part. ``ps:successor`` is a field of the status, not
#: its link to the part it is about, but it does run from the class to a ``ps:Part``.
_TO_A_PART = {**_PART_LINKS, "successor": ("LifecycleStatus", "Part")}

#: The axioms that make one property stand for another, so a link could arrive with no range of its own.
_PROPERTY_AXIOMS = (RDFS.subPropertyOf, OWL.inverseOf, OWL.equivalentProperty)

#: Contract field -> the property that carries it. ``as_of`` is ``ps:asOf``, the file's one
#: truth-date property; it has no domain, so the restriction test below is what ties it to the class.
_FIELDS = {
    "LifecycleStatus": {
        "status": "status", "source": "statusSource", "as_of": "asOf", "successor": "successor",
    },
    "LtbDecision": {
        "quantity": "ltbQuantity", "by": "ltbBy", "rationale": "ltbRationale",
        "approved_by": "ltbApprovedBy",
    },
}

#: Properties with the class as domain that are NOT contract fields: the link to the part.
_NOT_A_FIELD = {"LifecycleStatus": set(), "LtbDecision": {"ltbFor"}}


@pytest.fixture(scope="module")
def graph():
    g = rdflib.Graph()
    g.parse(str(_TTL), format="turtle")
    return g


def _restrictions(g, cls):
    """The class's anonymous superclasses, as {property: {predicate: value}}."""
    found = {}
    for parent in g.objects(cls, RDFS.subClassOf):
        if isinstance(parent, rdflib.BNode) and (parent, RDF.type, OWL.Restriction) in g:
            found[g.value(parent, OWL.onProperty)] = {
                p: o for p, o in g.predicate_objects(parent) if p not in (RDF.type, OWL.onProperty)
            }
    return found


@pytest.mark.parametrize("name", sorted(_CLASSES))
def test_the_class_is_declared_with_one_label_and_the_contracts_name(graph, name):
    cls = _PS[name]
    assert (cls, RDF.type, OWL.Class) in graph, f"ps:{name} is not declared"
    labels = list(graph.objects(cls, RDFS.label))
    assert len(labels) == 1, f"ps:{name} has {len(labels)} rdfs:label values, not one"
    alt = {str(a) for a in graph.objects(cls, SKOS.altLabel)}
    assert alt == {_CLASSES[name][0]}, f"ps:{name}'s altLabel is {sorted(alt)}"


@pytest.mark.parametrize("name", sorted(_CLASSES))
def test_the_class_has_exactly_its_one_named_parent(graph, name):
    named = {p for p in graph.objects(_PS[name], RDFS.subClassOf) if isinstance(p, rdflib.URIRef)}
    assert named == {_CLASSES[name][1]}, f"ps:{name}'s named parents are {sorted(map(str, named))}"


@pytest.mark.parametrize("name", sorted(_CLASSES))
def test_the_class_is_not_a_part(graph, name):
    # One Part node (ADR-0065 ruling 1): a status or a decision is ABOUT a part, never one.
    closure = set(graph.transitive_objects(_PS[name], RDFS.subClassOf))
    assert _PS.Part not in closure, f"ps:Part is a superclass of ps:{name}"


@pytest.mark.parametrize("prop", sorted(_PART_LINKS))
def test_the_class_hangs_off_a_part(graph, prop):
    domain, range_ = _PART_LINKS[prop]
    assert (_PS[prop], RDF.type, OWL.ObjectProperty) in graph, f"ps:{prop} is not an object property"
    assert set(graph.objects(_PS[prop], RDFS.domain)) == {_PS[domain]}, prop
    assert set(graph.objects(_PS[prop], RDFS.range)) == {_PS[range_]}, prop


@pytest.mark.parametrize("name", sorted(_CLASSES))
def test_only_a_part_reaches_the_class(graph, name):
    # A second way in (from a usage, a manufacturer part) would be a second owner of the record.
    cls = _PS[name]
    links = {p for p in graph.subjects(RDFS.range, cls)} | {
        p for p in graph.subjects(RDFS.domain, cls)
        if (p, RDF.type, OWL.ObjectProperty) in graph and (p, RDFS.range, _PS.Part) in graph
    }
    expected = {_PS[p] for p, pair in _TO_A_PART.items() if name in pair}
    assert links == expected, f"ps:{name} is linked by {sorted(map(str, links))}"


@pytest.mark.parametrize("prop", sorted(_TO_A_PART))
def test_no_other_property_is_defined_from_the_link(graph, prop):
    # A subproperty or an inverse needs no range of its own to reach the class, so the test above
    # does not see it: ps:usageLifecycle rdfs:subPropertyOf ps:lifecycleStatus is a second way in.
    link = _PS[prop]
    axioms = {(s, p, o) for p in _PROPERTY_AXIOMS for s, o in graph.subject_objects(p) if link in (s, o)}
    assert not axioms, f"ps:{prop} is tied to another property: {sorted(map(str, axioms))}"


@pytest.mark.parametrize("term", sorted({*_CLASSES, *_TO_A_PART}))
def test_no_anonymous_node_names_the_class_or_its_link(graph, term):
    # A restriction on another class (ps:PartUsage must have some ps:lifecycleStatus) reaches the
    # record without declaring a property. Every anonymous node is read, not only owl:Restriction,
    # so a union or an anonymous inverse inside one is seen too. The one as-of restriction passes:
    # it names ps:asOf, and it hangs under ps:LifecycleStatus rather than naming it.
    named = [(p, o) for s, p, o in graph if isinstance(s, rdflib.BNode) and _PS[term] in (p, o)]
    assert not named, f"ps:{term} is named inside an anonymous node, by {sorted(map(str, named))}"


@pytest.mark.parametrize("name", sorted(_CLASSES))
def test_no_other_class_stands_for_the_class(graph, name):
    # A property onto a subclass or an equivalent class reaches the record while naming neither the
    # class nor its link, so every test above would pass it.
    below = set(graph.subjects(RDFS.subClassOf, _PS[name]))
    same = set(graph.subjects(OWL.equivalentClass, _PS[name]))
    same |= set(graph.objects(_PS[name], OWL.equivalentClass))
    assert not below, f"ps:{name} has subclasses: {sorted(map(str, below))}"
    assert not same, f"ps:{name} has equivalent classes: {sorted(map(str, same))}"


def test_a_successor_is_a_part(graph):
    assert (_PS.successor, RDF.type, OWL.ObjectProperty) in graph
    assert set(graph.objects(_PS.successor, RDFS.range)) == {_PS.Part}


def test_a_lifecycle_status_carries_exactly_one_as_of(graph):
    restrictions = _restrictions(graph, _PS.LifecycleStatus)
    assert set(restrictions) == {_PS.asOf}, (
        f"ps:LifecycleStatus restricts {sorted(map(str, restrictions))}, not ps:asOf alone"
    )
    assert restrictions[_PS.asOf] == {
        OWL.cardinality: rdflib.Literal(1, datatype=XSD.nonNegativeInteger)
    }, restrictions[_PS.asOf]


def test_as_of_keeps_no_domain(graph):
    # ps:asOf dates every assertion in the file. A domain of ps:LifecycleStatus on it would make
    # every dated usage a lifecycle status to any reader that infers.
    assert (_PS.asOf, RDF.type, OWL.DatatypeProperty) in graph
    assert not list(graph.objects(_PS.asOf, RDFS.domain)), "ps:asOf gained an rdfs:domain"


def test_the_ltb_decision_restricts_nothing(graph):
    # Its four fields are plain domain declarations; a restriction added here is a new rule and
    # belongs in this seal with its reason.
    assert not _restrictions(graph, _PS.LtbDecision)


@pytest.mark.parametrize("name", sorted(_FIELDS))
def test_every_field_is_a_declared_property(graph, name):
    for field, prop in _FIELDS[name].items():
        kinds = set(graph.objects(_PS[prop], RDF.type)) & {OWL.DatatypeProperty, OWL.ObjectProperty}
        assert len(kinds) == 1, f"{field}: ps:{prop} is declared as {sorted(map(str, kinds))}"


@pytest.mark.parametrize("name", sorted(_FIELDS))
def test_the_class_owns_its_fields_and_no_others(graph, name):
    owned = {str(p).split("#")[1] for p in graph.subjects(RDFS.domain, _PS[name])}
    expected = (set(_FIELDS[name].values()) - {"asOf"}) | _NOT_A_FIELD[name]
    assert owned == expected, (
        f"ps:{name} is the domain of {sorted(owned)}; the contract's fields are {sorted(expected)}"
    )


@pytest.mark.parametrize("name", sorted(_FIELDS))
def test_the_fields_are_the_shipped_contracts(name):
    """Skips on a pin before v0.9.16, which has no lifecycle_status module."""
    mod = pytest.importorskip("iagent_mesh.lifecycle_status")
    shipped = set(getattr(mod, name).model_fields)
    assert shipped == set(_FIELDS[name]), (
        f"iagent-mesh {name} has {sorted(shipped)}; this vocabulary carries {sorted(_FIELDS[name])}"
    )


def test_the_shipped_lifecycle_status_requires_what_the_vocabulary_requires():
    # Required on the wire: source and as_of. Optional: status (null means assessed, none known)
    # and successor. The vocabulary's cardinality on ps:asOf is the same claim about as_of.
    mod = pytest.importorskip("iagent_mesh.lifecycle_status")
    fields = mod.LifecycleStatus.model_fields
    required = {f for f, info in fields.items() if info.is_required()}
    assert required == {"source", "as_of"}, sorted(required)
    assert fields["as_of"].annotation is str
