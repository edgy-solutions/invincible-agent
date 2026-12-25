"""EVERY KIND OF REGISTRATION GOES THROUGH THE REAL SDK WRITERS ONCE.

THE DEFECT (0.4.104, 2026-12-24). A presentation has no endpoint, so its manifest must not carry
`endpoint_url` and the registrar holds None for it. The registrar put that None into the Weaviate
Predicate row. The old raw insert stored None as no property; the SDK's vectors writer refuses it.
So every presentation answered 503 and engine-f never became ready. The tests before this one gave
the row writer an empty string, or replaced the whole substrate, and saw nothing.

HERE ONLY THE TWO STORES AND THE EMBEDDING CALL ARE DOUBLES. The manifest goes through `register()`,
the saga and both real writers, and the doubles keep what the writers send. Presentation manifests
are the ones engine-f sends: its own capability table through its own registration helper.

Run: uv run --frozen --extra agent-fleet python -m pytest tests/routing/test_every_registration_passes_the_real_writers.py -q
"""
from __future__ import annotations

import types

import pytest
from fastapi import HTTPException

from agent_fleet.mesh_registrar import main as reg
from agent_fleet.mesh_registrar import v2_saga, v2_substrate
from agent_fleet.presentation_agent.capabilities import (
    PRESENTATION_CAPABILITIES,
    capability_slug,
)
from agent_fleet.utils import embed
from agent_fleet.utils import mesh_registration as mr
from agent_fleet.utils.mesh_writers import weaviate_vectors

MESH = "http://invincible-agent/mesh#"


# ── the two stores ──────────────────────────────────────────────────────────────────────────────

class _Weaviate:
    """The Predicate collection: created by the registrar, rows kept whole under their uuid."""

    def __init__(self):
        self.rows: dict = {}
        self.properties = None
        self.collections = self.data = self.query = self.config = self

    # collections
    def exists(self, name=None, *, uuid=None):
        return self.properties is not None if uuid is None else str(uuid) in self.rows

    def create(self, name, *, properties, **_):
        assert name == "Predicate", name
        self.properties = properties

    # collections.get(name), and collection.config.get()
    def get(self, name="Predicate"):
        assert name == "Predicate" and self.properties is not None, name
        return self

    # collection.data
    def insert(self, *, uuid, properties, vector=None):
        self.rows[str(uuid)] = types.SimpleNamespace(uuid=uuid, properties=properties, vector=vector)

    replace = insert

    def delete_by_id(self, uuid):
        self.rows.pop(str(uuid))

    # collection.query
    def fetch_object_by_id(self, uuid, **_):
        return self.rows.get(str(uuid))

    def fetch_objects(self, *, filters, limit):
        wanted = [(f.target, f.value) for f in filters.filters]
        return types.SimpleNamespace(objects=[
            r for r in self.rows.values() if all(r.properties.get(k) == v for k, v in wanted)])


class _Result(list):
    def single(self):
        return self[0] if self else None


class _Graph:
    """Neo4j: every class exists; an edge is what the writer's MERGE was given."""

    def __init__(self):
        self.edges: list[dict] = []

    def session(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def run(self, cypher, **p):
        if "AS missing" in cypher:
            return _Result([{"missing": []}])
        if "apoc.merge.relationship" in cypher:
            identity = {"type": p["rel_type"], "subject": p["subject"], "object": p["object"],
                        **p["identity"]}
            self.edges = [e for e in self.edges if not identity.items() <= e.items()]
            self.edges.append({**identity, **p["props"]})
            return _Result([{"n": 1}])
        if "properties(mesh_r) AS props" in cypher:  # the saga's read-back: edge_payloads
            rows = []
            for e in self.edges:
                wanted = {"subject": e["subject"], "object": e["object"],
                          "verb": e.get("iri"), "edge_key": e.get("_tool_urn")}
                if p["rel_type"] is not None and e["type"] != p["rel_type"]:
                    continue
                if any(p[n] is not None and p[n] != v for n, v in wanted.items()):
                    continue
                props = {k: v for k, v in e.items() if k not in ("type", "subject", "object")}
                rows.append({"subject": e["subject"], "verb": e.get("iri"),
                             "object": e["object"], "key": e.get("_tool_urn"), "props": props})
            return _Result(rows)
        return _Result()  # a count or a delete of edges that are not there


@pytest.fixture
def stores(monkeypatch):
    graph, weaviate = _Graph(), _Weaviate()
    monkeypatch.setenv("MESH_REGISTRAR_ON_BEHALF_OF", "registrar-owner")
    monkeypatch.setattr(reg, "_get_neo4j_driver", lambda: graph)
    monkeypatch.setattr(reg, "_get_weaviate_client", lambda: weaviate)
    monkeypatch.setattr(reg, "_emit_to_datahub", lambda *_: {})
    monkeypatch.setattr(embed, "embed_document", lambda _text, **_k: [0.5] * 768)
    # The saga retries for its whole budget. Its clock moves only when it sleeps, so a refusal
    # ends at once and a slow machine cannot use the budget up.
    clock = [0.0]
    monkeypatch.setattr(v2_saga, "time", types.SimpleNamespace(
        monotonic=lambda: clock[0], sleep=lambda s: clock.__setitem__(0, clock[0] + s)))
    return types.SimpleNamespace(graph=graph, rows=weaviate.rows)


# ── the manifests, as the engines send them ─────────────────────────────────────────────────────

@pytest.fixture
def sent(monkeypatch):
    """What the engine-side helpers POST, captured at the one shared transport."""
    from iagent_mesh import registration_transport

    posted: list[dict] = []

    def capture(_url, manifest, **_):
        posted.append(manifest)
        return types.SimpleNamespace(registered=True, reason=None, announcement=str)

    # Both names: the engine helper bound it at import, the presentation helper imports it per call.
    monkeypatch.setattr(mr, "register_with_mesh", capture)
    monkeypatch.setattr(registration_transport, "register_with_mesh", capture)
    monkeypatch.setattr(mr, "_REG_STATE", {"status": mr._REG_PENDING, "components": {},
                                           "last_error": None})
    monkeypatch.setenv("MESH_REGISTER_ON_STARTUP", "true")
    monkeypatch.setenv("MESH_REGISTRAR_URL", "http://registrar.test")
    monkeypatch.delenv("MESH_FRONTEND_ID", raising=False)
    return posted


def _engine_f(cap):
    """engine-f's own lifespan call, argument for argument."""
    mr.register_presentation_to_mesh(
        name=f"presentation_{cap['archetype'].lower()}_for_{capability_slug(cap['subject_uri'])}",
        description=cap["description"], subject_uri=cap["subject_uri"],
        object_uri=cap["object_uri"], archetype=cap["archetype"],
        expected_fields=cap["expected_fields"], version="")


FRONTEND = {
    "registrar_url": "http://registrar.test", "name": "presentation_cortex_kd", "description": "d",
    "subject_uri": f"{MESH}OwnershipFact", "object_uri": f"{MESH}KnowledgeDocument",
    "archetype": "KNOWLEDGE_DOCUMENT", "expected_fields": ["owner"],
    "persona_fit": ["DATA_STEWARD"], "domain_fit": ["MAINTENANCE"], "version": "abc123",
    "frontend_id": "cortex-ui-desktop"}

ENGINE = {
    "name": "engine_x", "description": "d", "verb": "mesh:doThing", "input_uri": f"{MESH}Query",
    "output_uri": f"{MESH}OwnershipFact", "endpoint_url": "http://engine-x:8000/run",
    "capability": "none", "capability_reason": "a test double"}

FULL = {
    "verb_synonyms": ["do it"], "verb_anti_synonyms": ["undo it"], "owner_persona": "ANALYST",
    "domains": ["COST", "FINANCE"], "cost_class": "high", "requires_human_approval": True,
    "version": "1.2.0", "openapi_schema": {"type": "object"}, "provider": "engine-x",
    "timeout_s": 30, "arity": "one", "required_args": ["program_id"], "id_namespaces": ["WBS"],
    "offered": False,
    "slots": [{"name": "program_id", "kind": "spoken-mandatory", "type": "string",
               "required": True, "referent": f"{MESH}Program"},
              {"name": "period", "kind": "spoken-optional", "type": "string", "required": False,
               "values": ["month", "year"], "default": None}]}


def _frontend(**over):
    """A frontend's menu row, as cortex-bff emits it."""
    mr._emit_presentation_to_registrar(**{**FRONTEND, **over})


def _engine(**over):
    mr.register_engine_to_mesh(**{**ENGINE, **over})


KINDS = {
    "engine-only-what-is-required": lambda: _engine(),
    "engine-every-optional-field": lambda: _engine(**FULL),
    "frontend-menu-row": lambda: _frontend(),
    "frontend-menu-row-that-recomputes": lambda: _frontend(recomputes=True),
    "frontend-menu-row-that-does-not-recompute": lambda: _frontend(recomputes=False),
    "frontend-menu-row-with-nothing-optional": lambda: _frontend(
        expected_fields=[], persona_fit=[], domain_fit=[], version="", description=""),
    **{f"engine-f-{c['archetype']}-for-{capability_slug(c['subject_uri'])}":
       (lambda c=c: _engine_f(c)) for c in PRESENTATION_CAPABILITIES},
}


@pytest.mark.parametrize("kind", KINDS)
def test_the_registration_lands_in_both_stores(stores, sent, kind):
    KINDS[kind]()
    (wire,) = sent
    manifest = reg.RegistrationManifest(**wire)
    # Twice: an engine registers again at every boot, over the row and the edge it left before.
    for _boot in (1, 2):
        try:
            assert reg.register(manifest).status == "registered"
        except HTTPException as refused:
            pytest.fail(f"boot {_boot}: {refused.status_code}: {refused.detail['reason']}")

    (row,) = stores.rows.values()
    (edge,) = [e for e in stores.graph.edges if e["type"] != "PARAMETERISED_BY"]
    assert row.properties["registration_complete"] is True
    assert row.properties["tool_urn"] == edge["_tool_urn"]
    for stored in (row.properties, edge):
        if manifest.tool_kind == "Presentation":
            # ABSENT, not empty: what the old writer stored, and what the edge already did.
            assert "endpoint_url" not in stored
        else:
            assert stored["endpoint_url"] == wire["endpoint_url"]
    assert ("recomputes" in row.properties) == (manifest.recomputes is not None)
    referents = {e["object"] for e in stores.graph.edges if e["type"] == "PARAMETERISED_BY"}
    assert referents == {s["referent"] for s in manifest.slots if s.get("referent")}


def test_the_writer_under_test_is_the_sdk_writer_and_it_still_refuses_none(stores):
    """CONTROL. If the writer began to accept None, the arms above would pass with the defect."""
    writer = v2_substrate._predicate_writer(reg._get_weaviate_client())
    assert type(writer) is weaviate_vectors.WeaviateVectorsWriter
    result = writer.write_with_payload(
        v2_substrate.registrar_initiator(), collection="Predicate", id="x", text="t",
        payload={"endpoint_url": None}, domains=[], vector_required=False)
    assert result.outcome == "refused" and "'endpoint_url' holds a NoneType" in result.detail
    assert not stores.rows
