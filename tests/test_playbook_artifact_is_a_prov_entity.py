"""U6 (the architect via Chris, 2026-12-18): a playbook is ``mesh:PlaybookArtifact``, a
``prov:Entity`` and not a file-kind ``mesh:Artifact``.

No overlay row names the class yet, so ``test_content_kind_outputs_are_declared_classes`` cannot
see it, and the ContentKind tree seal pins only the direct children of ``mesh:Artifact``. This
seal reads ``mesh_system.ttl`` directly: the class is declared, ``prov:Entity`` is in its
superclass closure, and ``mesh:Artifact`` is not, at any depth.
"""
from __future__ import annotations

from pathlib import Path

import pytest

rdflib = pytest.importorskip("rdflib", reason="ontology parsing needs rdflib")
from rdflib.namespace import OWL, PROV, RDF, RDFS  # noqa: E402

_TTL = Path(__file__).resolve().parents[1] / "setup" / "ontologies" / "mesh_system.ttl"
_MESH = rdflib.Namespace("http://invincible-agent/mesh#")
_CLASS = _MESH.PlaybookArtifact


@pytest.fixture(scope="module")
def graph():
    g = rdflib.Graph()
    g.parse(str(_TTL), format="turtle")
    return g


def _closure(g, cls):
    return set(g.transitive_objects(cls, RDFS.subClassOf)) - {cls}


def test_playbook_artifact_is_declared(graph):
    assert (_CLASS, RDF.type, OWL.Class) in graph, "mesh:PlaybookArtifact is not declared"


def test_playbook_artifact_is_a_prov_entity(graph):
    assert PROV.Entity in _closure(graph, _CLASS), (
        "prov:Entity is not a superclass of mesh:PlaybookArtifact"
    )


def test_playbook_artifact_is_not_a_file_kind_artifact(graph):
    closure = _closure(graph, _CLASS)
    assert _MESH.Artifact not in closure, (
        f"mesh:Artifact is in mesh:PlaybookArtifact's superclass closure: {sorted(map(str, closure))}"
    )
