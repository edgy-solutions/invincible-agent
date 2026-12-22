"""The three format-kind outputs doc-tools registers and this ontology owed: each is declared, and
each refines the format leaf its file arrives as.

doc-tools' ``document``, ``step-ap242`` and ``dxf`` rows output ``mesh:GeneralDocumentArtifact``,
``mesh:StepAp242Artifact`` and ``mesh:DxfArtifact``. No overlay row names them yet, so
``test_content_kind_outputs_are_declared_classes`` cannot see them, and the ContentKind tree seal
pins only ``mesh:Artifact``'s direct children. This seal reads ``mesh_system.ttl`` directly: each
class is declared with exactly the parent named here, and so sits inside ``mesh:Artifact``'s tree
without being one of its direct children.
"""
from __future__ import annotations

from pathlib import Path

import pytest

rdflib = pytest.importorskip("rdflib", reason="ontology parsing needs rdflib")
from rdflib.namespace import OWL, RDF, RDFS  # noqa: E402

_TTL = Path(__file__).resolve().parents[1] / "setup" / "ontologies" / "mesh_system.ttl"
_MESH = rdflib.Namespace("http://invincible-agent/mesh#")

_PARENT = {
    "GeneralDocumentArtifact": "PDFArtifact",
    "StepAp242Artifact": "CADArtifact",
    "DxfArtifact": "CADArtifact",
}


@pytest.fixture(scope="module")
def graph():
    g = rdflib.Graph()
    g.parse(str(_TTL), format="turtle")
    return g


@pytest.mark.parametrize("name", sorted(_PARENT))
def test_the_class_is_declared(graph, name):
    assert (_MESH[name], RDF.type, OWL.Class) in graph, f"mesh:{name} is not declared"


@pytest.mark.parametrize("name", sorted(_PARENT))
def test_the_class_refines_its_format_leaf_only(graph, name):
    parents = set(graph.objects(_MESH[name], RDFS.subClassOf))
    assert parents == {_MESH[_PARENT[name]]}, (
        f"mesh:{name}'s parents are {sorted(map(str, parents))}, not mesh:{_PARENT[name]} alone"
    )


@pytest.mark.parametrize("name", sorted(_PARENT))
def test_the_class_is_inside_the_artifact_tree_but_not_a_leaf_of_it(graph, name):
    closure = set(graph.transitive_objects(_MESH[name], RDFS.subClassOf)) - {_MESH[name]}
    assert _MESH.Artifact in closure, f"mesh:Artifact is not a superclass of mesh:{name}"
    assert (_MESH[name], RDFS.subClassOf, _MESH.Artifact) not in graph, (
        f"mesh:{name} is a direct child of mesh:Artifact; the door accepts only its file kinds"
    )


@pytest.mark.parametrize("name", sorted(_PARENT))
def test_the_class_has_one_label(graph, name):
    labels = list(graph.objects(_MESH[name], RDFS.label))
    assert len(labels) == 1, f"mesh:{name} has {len(labels)} rdfs:label values, not one"


def test_no_two_classes_share_a_label(graph):
    # A label is what a person reads: two classes under one label are one name for two things.
    owners: dict[str, list[str]] = {}
    for cls in set(graph.subjects(RDF.type, OWL.Class)):
        for label in graph.objects(cls, RDFS.label):
            owners.setdefault(str(label).strip().casefold(), []).append(str(cls))
    shared = {label: sorted(classes) for label, classes in owners.items() if len(classes) > 1}
    assert not shared, f"classes share an rdfs:label: {shared}"
