"""The declarations must reach the writer that ACTUALLY writes the graph.

WHY THIS FILE EXISTS, and it is the most expensive lesson of the arc. A projection request
was filed against `doc-tools`' `aitool_linker._build_relationship_properties`, the allowlist
where `mesh_slots` was found being silently dropped. That allowlist is real, the drop was
real — and the code path is **RETIRED**. ADR-0006 §Addendum (2026-06-13) made
`agent_fleet/mesh_registrar` the SOLE writer of predicate edges; doc-tools' sensor was
deactivated and kept only for a manual one-off re-sync.

The live edges prove it: every planning verb edge carries `_tool_urn`, `_input_uri` and
`_output_uri`, which only `v2_substrate.merge_neo4j_predicate_edge` sets, and its property
set matches `_build_rel_props_for_saga` exactly.

THIS REPO HAD ALREADY MEASURED THE SAME DEFECT. `RegistrationManifest`'s own comment:
*"presentations could not go through the gateway at all — they emitted direct-to-DataHub
while the DataHub->Weaviate materialiser was RETIRED, making those emissions audit records
that reached nothing. Measured 2026-08-21: 11 presentation URNs in DataHub, 0 rendersAs rows
in Weaviate."* `mesh_slots` was doing exactly that, eight days later.

So these tests pin the chain at the LIVE writer, by reading the actual functions rather than
trusting either allowlist to be the one that runs.
"""
from __future__ import annotations

import inspect
import json

import pytest

from agent_fleet.planning_agent.slots import slots_for
from iagent_pure.slot_acceptance import accept_slots


def _manifest(**over):
    from agent_fleet.mesh_registrar.main import RegistrationManifest
    base = dict(
        name="engine_p_plan_funding_gap",
        verb_iri="mesh:planFundingGap",
        input_uri="mesh:Portfolio",
        output_uri="mesh:ShortfallGrid",
        endpoint_url="http://engine-p:8000",
        owner_persona="PORTFOLIO_LEAD",
        domains=["PORTFOLIO_PLANNING"],
        cost_class="fast",
        requires_human_approval=False,
        version="0.1.0",
    )
    base.update(over)
    return RegistrationManifest(**base)


def test_the_gateway_manifest_accepts_slots():
    """Join 1 of the live chain. Additive and defaulted, so every existing caller is
    byte-identical."""
    pytest.importorskip("pydantic")
    decl = slots_for("plan_funding_gap")
    assert _manifest().slots == [], "the default must be empty"
    assert _manifest(slots=decl).slots == decl


def test_the_LIVE_allowlist_projects_slots_as_a_json_string():
    """Join 2, and THE GATE. `_build_rel_props_for_saga` is what lands on the Neo4j
    relationship — not doc-tools' `_build_relationship_properties`, which is retired.

    A STRING, because a Neo4j property may hold only primitives or arrays of primitives and
    `slots` is a list of maps. Measured against the sandbox graph in a rolled-back
    transaction: the list-of-maps form is rejected with
    `Neo.ClientError.Statement.TypeError`, the string form is accepted, and a list of
    strings (the `domains` control) is accepted."""
    from agent_fleet.mesh_registrar.main import _build_rel_props_for_saga

    decl = slots_for("plan_funding_gap")
    props = _build_rel_props_for_saga(
        manifest=_manifest(slots=decl), provider="engine_p", tool_urn="urn:li:mlModel:(x)"
    )
    assert isinstance(props["slots"], str), (
        "slots is not a string — the Neo4j write will raise TypeError for every verb "
        "that declares one"
    )
    assert json.loads(props["slots"]) == decl

    # Non-vacuity: `domains` next door IS a list, so this is not "everything is a string".
    assert isinstance(props["domains"], list)


def test_absent_slots_still_project_as_empty_rather_than_missing():
    """`[]` is what the guard reads as declare-nothing-accept-nothing. A MISSING key and an
    empty one must mean the same thing to the consumer, so the key is always written."""
    from agent_fleet.mesh_registrar.main import _build_rel_props_for_saga

    props = _build_rel_props_for_saga(
        manifest=_manifest(), provider="engine_p", tool_urn="urn:li:mlModel:(x)"
    )
    assert props["slots"] == "[]"
    assert accept_slots({"group_by": "initiative"}, props["slots"]).params == {}


def test_the_engine_side_manifest_carries_slots_to_the_GATEWAY_not_only_to_datahub():
    """THE DEFECT THIS FILE IS NAMED FOR, asserted structurally.

    `register_engine_to_mesh` used to have two exits: the mesh-registrar gateway (LIVE) and
    a direct-to-DataHub emit (AUDIT-ONLY FALLBACK, whose consumer was retired). Setting
    `mesh_slots` on the fallback while omitting it from the gateway call produced a
    registration that looked complete in DataHub and reached the graph with nothing — the
    exact shape measured on 2026-08-21 as 11 URNs / 0 rows. The fallback is deleted; the
    gateway is the only exit, and it must carry the slots.

    Read out of the source so it cannot pass by a mock agreeing with itself."""
    from agent_fleet.utils import mesh_registration as mr

    sig = inspect.signature(mr._emit_to_registrar)
    assert "slots" in sig.parameters, "the gateway emitter cannot carry declarations at all"

    src = inspect.getsource(mr.register_engine_to_mesh)
    assert "slots=slots" in src, (
        "register_engine_to_mesh does not forward slots to the mesh-registrar gateway — "
        "the declarations reach only the retired DataHub path"
    )
    # ...and there is no second exit left to carry them instead.
    assert "mesh_slots" not in src, (
        "register_engine_to_mesh builds a DataHub property bag again — the direct emit is back"
    )


def test_the_retired_path_is_not_what_anyone_should_be_pinning():
    """A signpost, not a behaviour test. If doc-tools' linker ever becomes live again this
    fails and someone re-reads ADR-0006 §Addendum before assuming which writer runs."""
    from agent_fleet.mesh_registrar.main import _build_rel_props_for_saga

    doc = inspect.getdoc(_build_rel_props_for_saga) or ""
    assert "aitool_linker" in doc, (
        "the live builder no longer records that it MIRRORS the retired doc-tools "
        "allowlist — that note is the only thing connecting the two for a reader"
    )


# ─────────────────────────────────────────────────────────────────────────────
# THE SEVEN ENUMERATIONS — every hop that names properties one at a time
# ─────────────────────────────────────────────────────────────────────────────

def test_every_hop_that_enumerates_properties_names_slots():
    """A property reaches the router only if EVERY hop that lists field names lists this
    one, and a miss at any hop is indistinguishable from a verb that declares nothing.

    Seven hops were found by tracing the key, and four of them were discovered only after
    an earlier one had already been declared "the gate":

        1. doc-tools `_build_relationship_properties`      RETIRED, fixed anyway
        2. `RegistrationManifest`                          the engine->gateway body
        3. `_build_rel_props_for_saga`                     onto the Neo4j relationship
        4. the DataHub audit custom_props                  parity for the audit record
        5. `_FIND_COMPAT_VERBS_CYPHER` RETURN              the compat walk
        6. `CompatibleVerb`                                the response model
        7. the `CompatibleVerb(...)` constructor           row -> model

    Structural by necessity — 5-7 need a live Neo4j to exercise end to end, and the graph
    read that DID exercise them is a probe, not a test. What this pins is the property no
    unit test can: that no hop silently omits the key."""
    import pathlib
    root = pathlib.Path(__file__).resolve().parents[2]

    eo = (root / "agent_fleet/ontology_service/main.py").read_text(encoding="utf-8")
    assert "AS slots" in eo, "hop 5: the compat-walk Cypher does not RETURN slots"
    assert "slots: str" in eo, "hop 6: CompatibleVerb does not declare slots"
    assert "slots=str(row.get(" in eo, "hop 7: the CompatibleVerb constructor drops slots"

    reg = (root / "agent_fleet/mesh_registrar/main.py").read_text(encoding="utf-8")
    assert "slots: List[dict]" in reg, "hop 2: RegistrationManifest does not accept slots"
    assert '"slots": json.dumps' in reg, "hop 3: rel_props does not carry slots to Neo4j"
    assert '"mesh_slots":' in reg, "hop 4: the DataHub audit record omits slots"

    mr = (root / "agent_fleet/utils/mesh_registration.py").read_text(encoding="utf-8")
    assert "slots=slots" in mr, "the engine does not forward slots to the LIVE gateway"


def test_the_response_model_default_is_the_dark_state():
    """An older engine that registers without declaring must produce `"[]"`, which the
    guard reads as declare-nothing-accept-nothing — never `None`, which would crash the
    decode, and never a missing attribute, which would crash the read."""
    # Engine O imports rdflib at module scope; present in its image, not every dev env.
    pytest.importorskip("rdflib")
    from agent_fleet.ontology_service.main import CompatibleVerb

    cv = CompatibleVerb(verb_iri="mesh:x", verb_local="x", input_uri="a", output_uri="b")
    assert cv.slots == "[]"
    assert accept_slots({"group_by": "initiative"}, cv.slots).params == {}


def test_no_cypher_literal_uses_SQL_COMMENT_SYNTAX():
    """A COMMENT TOOK ROUTING DOWN, so the comment style is now asserted.

    Cypher's line comment is `//`. `--` is SQL. A `--` line inside a Cypher literal makes
    Neo4j reject the ENTIRE query with a SyntaxError, and the first version of the slots
    RETURN did exactly that: `/find_compatible_verbs` answered 500 for every caller until
    it was fixed. Verified against the live graph — `RETURN 1 -- c` raises
    CypherSyntaxError, `RETURN 1 // c` returns normally.

    Nothing in Python's syntax objects to it, no test covered it, and the endpoint's own
    error log showed only the 500. Scanned across the Cypher-bearing modules rather than
    the one that broke, because the next one will be somewhere else.

    THE MODULES ARE DERIVED, NOT LISTED. The list this replaced named four files: one
    (`dynamic_supervisor.py`) carried no Cypher at all, and the registrar's statements had just
    moved out of another (`v2_substrate.py`) into the SDK writer, which it did not name. A
    Cypher-bearing file is one with a triple-quoted literal containing a line that OPENS with a
    clause; a docstring that merely mentions MERGE does not open a line with it."""
    import pathlib
    import re

    root = pathlib.Path(__file__).resolve().parents[2]
    clause = re.compile(r"^\s*(MATCH|MERGE|CALL|RETURN)[\s(]", re.M)
    bearing: dict = {}
    for top in ("agent_fleet", "src", "scripts"):
        for path in (root / top).rglob("*.py"):
            if {".venv", "__pycache__", "baml_client"} & set(path.parts):
                continue
            lits = [lit for lit in re.findall(r'"""(.*?)"""', path.read_text(encoding="utf-8"),
                                              re.S) if clause.search(lit)]
            if lits:
                bearing[path.relative_to(root).as_posix()] = lits
    # The floor. A derived population is blind to its subject being deleted or moved out of
    # reach, so the two modules that MUST hold Cypher are named: the reader the 500 came from
    # and the writer every registrar edge now goes through.
    for must in ("agent_fleet/ontology_service/main.py",
                 "agent_fleet/utils/mesh_writers/neo4j_graph.py"):
        assert must in bearing, f"{must} no longer carries a Cypher statement the scan can see"
    offenders = [f"{rel}: {line.strip()[:60]}"
                 for rel, lits in bearing.items() for lit in lits
                 for line in lit.split("\n") if line.lstrip().startswith("--")]
    assert not offenders, (
        "SQL-style `--` comment inside a Cypher literal; Neo4j rejects the whole query:\n  "
        + "\n  ".join(offenders)
    )


def test_the_seven_site_checklist_is_reachable_from_the_code():
    """The checklist only works if a reader finds it FROM WHERE THEY LAND.

    That is the whole lesson of the retired doc-tools path: the retirement was recorded in
    an ADR addendum and a comment one file over, and two agents built against a corpse
    anyway. A document nobody is pointed to is a document nobody reads, so the pointers are
    asserted rather than trusted to survive the next refactor."""
    import pathlib

    root = pathlib.Path(__file__).resolve().parents[2]
    doc = root / "docs/plans/a-registration-property-must-be-enumerated-seven-times.md"
    assert doc.exists(), "the seven-site checklist was deleted; the pointers now dangle"

    body = doc.read_text(encoding="utf-8")
    for site in ("_emit_to_registrar", "RegistrationManifest", "_build_rel_props_for_saga",
                 "custom_props", "_FIND_COMPAT_VERBS_CYPHER", "CompatibleVerb"):
        assert site in body, f"the checklist no longer names {site}"

    for rel in ("agent_fleet/mesh_registrar/main.py",
                "agent_fleet/ontology_service/main.py"):
        assert "a-registration-property-must-be-enumerated-seven-times" in (
            root / rel).read_text(encoding="utf-8"), (
            f"{rel} no longer points at the checklist — a reader landing there is back to "
            f"discovering the seven hops one silent drop at a time"
        )
