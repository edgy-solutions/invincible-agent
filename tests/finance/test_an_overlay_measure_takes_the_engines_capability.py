"""An overlay measure registers under the engine's capability unless its row declares another.

Ruled by the architect, 2026-12-07: "Finance's overlay measures take program-finance from the
engine by default. A deployment's own measure may declare a different one, but none shipped does."
The optional key is `policy.capability` (`policy.capability_reason` only for `none`).

Arms: a no key -> program-finance; b another listed id -> that id; c an unlisted id is refused at
load, naming the file; d no shipped overlay row declares one.

Run: uv run --no-sync pytest tests/finance/test_an_overlay_measure_takes_the_engines_capability.py -q
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
for _p in (REPO, REPO / "src", REPO / "scripts"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

from agent_fleet.finance_agent import main as engine  # noqa: E402
from agent_fleet.finance_agent import measure_verbs  # noqa: E402

TCPI_ROW = REPO / "policy" / "overlays" / "sample" / "measure_verbs" / "fin_tcpi.yaml"
LISTED = [c["id"] for c in yaml.safe_load(
    (REPO / "policy" / "capabilities.yaml").read_text(encoding="utf-8"))["capabilities"]]
VERB = "finWorkMadeUp"


def _overlay(tmp_path, **policy_extra):
    raw = yaml.safe_load(TCPI_ROW.read_text(encoding="utf-8"))
    raw["measure_id"], raw["verb"] = "fin_work_made_up", VERB
    raw["policy"].update(policy_extra)
    d = tmp_path / "ov"
    d.mkdir(exist_ok=True)
    (d / "fin_work_made_up.yaml").write_text(yaml.safe_dump(raw, sort_keys=False), encoding="utf-8")
    return d


def _registered_capability(tmp_path, monkeypatch, **policy_extra):
    monkeypatch.setenv("MEASURE_VERB_OVERLAY_DIRS", str(_overlay(tmp_path, **policy_extra)))
    monkeypatch.setattr(engine, "DECLARED", engine._load_declared())
    return next(c for c in engine._registration_calls() if c["verb"] == "mesh:" + VERB)["capability"]


def test_a_a_row_with_no_capability_registers_with_the_engines(tmp_path, monkeypatch):
    assert _registered_capability(tmp_path, monkeypatch) == "program-finance"


def test_b_a_row_declaring_another_listed_id_registers_with_it(tmp_path, monkeypatch):
    other = next(i for i in LISTED if i != "program-finance")
    assert _registered_capability(tmp_path, monkeypatch, capability=other) == other


def test_c_a_row_declaring_an_unlisted_id_is_refused_at_load(tmp_path, monkeypatch):
    monkeypatch.setenv("MEASURE_VERB_OVERLAY_DIRS", str(_overlay(tmp_path, capability="no-such-capability")))
    with pytest.raises(measure_verbs.MeasureVerbError) as ei:
        engine._load_declared()
    assert "fin_work_made_up.yaml" in str(ei.value) and "no-such-capability" in str(ei.value)


def test_c_none_needs_a_reason_and_a_reason_needs_none(tmp_path, monkeypatch):
    for extra in ({"capability": "none"}, {"capability_reason": "x"},
                  {"capability": "program-finance", "capability_reason": "x"}, {"capability": ""}):
        monkeypatch.setenv("MEASURE_VERB_OVERLAY_DIRS", str(_overlay(tmp_path, **extra)))
        with pytest.raises(measure_verbs.MeasureVerbError):
            engine._load_declared()


def test_d_no_shipped_overlay_row_declares_a_capability():
    rows = sorted((REPO / "policy").rglob("measure_verbs/*.yaml"))
    assert rows, "the scan found no shipped rows"
    declaring = [str(r.relative_to(REPO)) for r in rows
                 if isinstance((yaml.safe_load(r.read_text(encoding="utf-8")) or {}).get("policy"), dict)
                 and {"capability", "capability_reason"} & set(yaml.safe_load(r.read_text(encoding="utf-8"))["policy"])]
    assert declaring == []


# ── e: a `none` row's reason survives BOTH steps that carry it to the registrar ────────────────

_REASON = "this measure is a plain read with no capability to grant"


def test_e_a_none_row_reaches_the_registration_call_with_its_reason(tmp_path, monkeypatch):
    """`capability: none` + its reason must arrive at `register_engine_to_mesh` intact. Two hops
    carry the reason -- `_registration_calls` (`capability_reason=r.capability_reason`) and the
    lifespan's call (`capability_reason=_call.get("capability_reason")`) -- and dropping it at
    either leaves a `none` with no reason, which the registrar refuses, while every other test
    here (which reads only `capability`) stays green. So both hops are asserted."""
    import asyncio
    import types

    monkeypatch.setenv("MEASURE_VERB_OVERLAY_DIRS",
                       str(_overlay(tmp_path, capability="none", capability_reason=_REASON)))
    monkeypatch.setattr(engine, "DECLARED", engine._load_declared())

    # hop 1: the engine's own list of calls
    mine = [c for c in engine._registration_calls() if c["verb"] == "mesh:" + VERB]
    assert len(mine) == 1
    assert mine[0]["capability"] == "none" and mine[0]["capability_reason"] == _REASON

    # hop 2: what the lifespan actually hands the registration function
    seen: list[dict] = []
    fake = types.ModuleType("utils.mesh_registration")
    fake.engine_mint = lambda **kw: (lambda: "stub-token")
    fake.register_engine_to_mesh = lambda **kw: seen.append(kw)
    pkg = types.ModuleType("utils")
    pkg.__path__ = []
    pkg.mesh_registration = fake
    monkeypatch.setitem(sys.modules, "utils", pkg)
    monkeypatch.setitem(sys.modules, "utils.mesh_registration", fake)

    async def go():
        async with engine.lifespan(engine.app):
            pass

    asyncio.run(go())
    got = [k for k in seen if k.get("verb") == "mesh:" + VERB]
    assert len(got) == 1, "the overlay verb was not registered by the lifespan"
    assert got[0]["capability"] == "none"
    assert got[0].get("capability_reason") == _REASON


def test_f_the_image_ships_the_capability_file():
    """`measure_verbs._listed_capabilities()` reads `policy/capabilities.yaml` at load, walking up
    from the module: in the image that is `/app/policy/capabilities.yaml`, and it exists there only
    if `Dockerfile.agent` COPYs it. Without the COPY a row declaring `policy.capability` is
    refused in the image while every test passes on a checkout."""
    src = (REPO / ".github" / "docker" / "Dockerfile.agent").read_text(encoding="utf-8")
    assert "COPY policy/capabilities.yaml /app/policy/capabilities.yaml" in src
