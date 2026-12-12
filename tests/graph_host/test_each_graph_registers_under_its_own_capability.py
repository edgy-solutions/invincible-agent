"""Each ratified graph registers under ITS OWN manifest's `capability`.

`registration_payload` does not copy `capability` (SDK v0.9.29), so `_register_all` reads it from
the validated manifest: `capability=m.capability`. The two shipped manifests differ
(cost-analysis, program-finance), so a registration that hard-codes one id, or reuses the first
row's, passes any single-row check and mis-gates the other verb. The expected id is read from each
manifest file, not typed here. The register helper is captured, so what is asserted is the
argument the host hands it.
"""
from __future__ import annotations

import sys
from pathlib import Path

import yaml

from tests.graph_host._engine_deps import needs_langgraph

_ROOT = Path(__file__).resolve().parents[2]
_POLICY = _ROOT / "policy" / "graphs"


@needs_langgraph
def test_each_graph_registers_under_its_own_manifests_capability(monkeypatch):
    sys.path.insert(0, str(_ROOT))
    from iagent_mesh.graph_manifest import load_manifests

    from agent_fleet.graph_host import main as host

    manifests = load_manifests(_POLICY)
    files = {yaml.safe_load(f.read_text(encoding="utf-8"))["graph_id"]: yaml.safe_load(
        f.read_text(encoding="utf-8"))["capability"] for f in _POLICY.glob("*.yaml")}
    assert len(manifests) >= 2 and len(set(files.values())) >= 2, \
        "the check needs manifests that differ, or a hard-coded id passes"

    calls: list[dict] = []
    monkeypatch.setattr(host, "engine_mint", lambda **kw: (lambda: "stub-token"))
    monkeypatch.setattr(host, "register_engine_to_mesh", lambda **kw: calls.append(kw))
    monkeypatch.setattr(host, "_LOADED", {m.graph_id: (m, None) for m in manifests})

    host._register_all()

    got = {c["name"]: c["capability"] for c in calls}
    expected = {m.name: files[m.graph_id] for m in manifests}
    assert got == expected
