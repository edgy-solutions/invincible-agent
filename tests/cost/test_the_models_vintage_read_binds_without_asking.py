"""Lot 3's vintage: the model's correct read binds, without asking.

THE REGRESSION. The census row `cost-rate-comparison-lot-3-vintage` passed until roll #12 and
asks since. Measured 2026-10-03 (roll #16): the model extracts `rate_vintage="2021-02-01"`
correctly, `/fill_slots` logs `outcome=empty candidates=0`, and the ask then offers two chips,
one of them the value the model had read. bcaf2455 gave `rate_vintage` a referent
(`cost#RateTable`) so its chips could be lot-scoped, which also sent the spoken value through
the UNSCOPED `resolveInstance` fan-out, whose RateTable ids are `<fy>-<vintage>`. A bare
vintage can never equal one.

WHAT IS REAL HERE: the declarations (`slots_for`, so `referent` and `narrowed_by` are what
production sends), and the scoped menu (engine-cost's own `enumerate_class` over its own
STATE). WHAT IS STUBBED: the model's extraction, the provider registry, and the fan-out, which
answers `empty` for the bare vintage as it did live.

Run: uv run --frozen pytest tests/cost/test_the_models_vintage_read_binds_without_asking.py -v
"""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from agent_fleet.cost_agent import instances
from agent_fleet.cost_agent.main import STATE
from agent_fleet.cost_agent.slots import slots_for

COST = "http://invincible-agent/cost#"
RATE_TABLE = COST + "RateTable"
PRODUCTION_LOT = COST + "ProductionLot"
VERB = "mesh:costRateComparison"
FN = "cost_rate_comparison"
LOT_3_VINTAGES = ["2021-02-01", "2021-08-01"]


def _eo():
    from agent_fleet.ontology_service import main as eo
    return eo


@pytest.fixture
def eo(monkeypatch):
    mod = _eo()
    calls = SimpleNamespace(fanout=[], enumerate=[], drop_scoped_by=False)

    async def _fanout(identifier, query, asked_domains=None, **_caller):
        calls.fanout.append(identifier)
        for lot in ("3", "4"):
            if identifier.strip().lower() in (f"lot {lot}", lot):
                return PRODUCTION_LOT, {"instance_resolved": True, "instance_id": lot,
                                        "instance_class_uri": PRODUCTION_LOT,
                                        "instance_match": "exact", "instance_label": f"Lot {lot}"}
        return None, {"instance_match": "empty"}

    monkeypatch.setattr(mod, "_resolve_instance", _fanout)
    monkeypatch.setattr(mod, "_discover_enumerate_providers", lambda user_email, refresh=False: SimpleNamespace(
        outcome="ok", detail=None,
        rows=[{"provider": "engine_cost_production_cost", "endpoint_url": "http://cost/enumerate"}]))

    class _CostClient:
        """engine-cost's enumeration, answered by its own `enumerate_class` over its own STATE."""

        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def post(self, url, json=None, headers=None):  # Engine O relays the person (ruled 11-19 Q2)
            calls.enumerate.append(json)
            body = instances.enumerate_class(STATE, json["class_uri"],
                                             bound_slots=json.get("bound_slots"))
            if calls.drop_scoped_by:
                body = {k: v for k, v in body.items() if k != "scoped_by"}
            return SimpleNamespace(status_code=200, json=lambda: body)

    monkeypatch.setattr(mod.httpx, "AsyncClient", _CostClient)
    mod._test_calls = calls
    return mod


def _fill(eo, monkeypatch, slots: dict):
    filled = SimpleNamespace(slots_json=json.dumps(slots), confidence=0.9, reasoning="stub")

    async def _fake(**kw):
        return filled

    monkeypatch.setattr(eo.b, "FillVerbSlots", _fake)
    req = eo.FillSlotsRequest(
        query="did the rates move against the estimate on lot 3, using the 2021-02-01 vintage",
        verb_iri=VERB, declarations=json.dumps(slots_for(FN)),
        acting_domains=["PRODUCTION_COST"], subject_uri="",
        user_email="tester@example.com")
    return asyncio.run(eo.fill_slots(req))


def test_the_production_declaration_is_the_one_that_regressed():
    """The fixture is the shipped declaration, or every arm below seals a slot nobody sends."""
    decl = next(d for d in slots_for(FN) if d["name"] == "rate_vintage")
    assert decl.get("referent") == RATE_TABLE
    assert decl.get("narrowed_by") == ["lot"]


def test_the_models_correct_read_binds_without_asking(eo, monkeypatch):
    # rate_vintage FIRST: the model's key order must not decide whether `lot` is resolved yet.
    r = _fill(eo, monkeypatch, {"rate_vintage": "2021-02-01", "lot": "lot 3"})
    assert r.slots.get("rate_vintage") == "2021-02-01", (r.slots, r.refused, r.resolution)
    assert r.slots.get("lot") == "3"
    res = r.resolution["rate_vintage"]
    assert res["outcome"] == "exact" and res["bound_from"] == "scope", res
    assert [c["instance_id"] for c in res["candidates"]] == LOT_3_VINTAGES
    assert "2021-02-01" not in eo._test_calls.fanout, "the bind came from the fan-out, not the scope"
    assert eo._test_calls.enumerate[-1]["bound_slots"] == {"lot": "3"}, "scoped by the RESOLVED lot"


def test_a_real_vintage_outside_the_lot_still_asks(eo, monkeypatch):
    """The scope is what binds, not the vintage's existence: another year's vintage is real,
    is in the class-wide list, and is not lot 3's -- so it falls through and is not bound."""
    other = sorted({t["instance_id"].split("-", 1)[1] for t in instances._rate_tables(STATE)}
                   - set(LOT_3_VINTAGES))
    assert other, "the control needs a vintage lot 3 does not accept"
    r = _fill(eo, monkeypatch, {"rate_vintage": other[0], "lot": "lot 3"})
    assert "rate_vintage" not in r.slots, (other[0], r.slots)
    assert other[0] in eo._test_calls.fanout


LOT_4_VINTAGES = ["2022-02-01"]


def test_C5_a_vintage_the_lot_lacks_is_offered_the_lots_own(eo, monkeypatch):
    """THIRTY-RUN ROW C-5 (fault c). "with the 2021-02-01 rate table, compare the rates to the
    estimate for lot 4". Lot 4 is FY2022 and its only vintage is 2022-02-01. The scoped read
    found that one member, the spoken value was not it, and the list was DROPPED: the fan-out
    found nothing (`empty`) and the reply was "I could not find anything called '2021-02-01'",
    with no options. The valid choice was in hand and thrown away. It is kept and offered."""
    from iagent_pure.slot_disposition import ASK, ask_message, decide_disposition

    r = _fill(eo, monkeypatch, {"lot": "lot 4", "rate_vintage": "2021-02-01"})
    assert "rate_vintage" not in r.slots, "a vintage the lot does not have must not bind"
    res = r.resolution["rate_vintage"]
    assert res["outcome"] == "not_in_scope", res
    assert res["spoken"] == "2021-02-01"
    assert [c["instance_id"] for c in res["candidates"]] == LOT_4_VINTAGES, res
    assert res["scoped_by"] == ["lot"], res
    assert "2021-02-01" in eo._test_calls.fanout, "the fan-out still runs first"

    disp = decide_disposition(accepted=r.slots, declared=slots_for(FN), resolution=r.resolution)
    assert disp.action == ASK and disp.slot == "rate_vintage", disp
    assert [o.value for o in disp.options] == LOT_4_VINTAGES, disp
    msg = ask_message(disp)
    assert "2022-02-01" in msg and "2021-02-01" in msg, msg


def test_the_fan_out_still_decides_when_it_finds_something(eo, monkeypatch):
    """The kept list replaces only an `empty` fan-out: anything the old path found, it keeps."""
    async def _found(identifier, query, asked_domains=None, **_caller):
        eo._test_calls.fanout.append(identifier)
        if identifier.strip().lower() in ("lot 4", "4"):
            return PRODUCTION_LOT, {"instance_resolved": True, "instance_id": "4",
                                    "instance_class_uri": PRODUCTION_LOT,
                                    "instance_match": "exact", "instance_label": "Lot 4"}
        return None, {"instance_match": "fuzzy", "instance_top_candidates": [
            {"instance_id": "2022-2022-02-01", "class_uri": RATE_TABLE,
             "label": "FY2022 2022-02-01", "score": 0.7}]}

    monkeypatch.setattr(eo, "_resolve_instance", _found)
    r = _fill(eo, monkeypatch, {"lot": "lot 4", "rate_vintage": "2021-02-01"})
    assert r.resolution["rate_vintage"]["outcome"] == "fuzzy", r.resolution["rate_vintage"]


def test_the_kept_outcome_is_one_the_disposition_asks_on():
    """A new outcome outside both partitions would fall through to "bound" by accident (the
    rule at `/fill_slots`'s referent pass). It is in the ask set, and its empty-menu reason
    is supplied."""
    from iagent_pure import slot_disposition as sd
    assert "not_in_scope" in sd.ASK_WITH_CANDIDATES
    assert "not_in_scope" not in sd.ABSTAIN_OUTCOMES
    assert "not_in_scope" in sd._FT_BY_OUTCOME


def test_a_provider_that_does_not_say_it_scoped_still_binds_and_says_so(eo, monkeypatch):
    """Q4 (ruled 2026-10-12): `scoped_by` is metadata, never a precondition. Same members, same
    value, only the claim differs -- so the bind no longer refuses, and the record carries the
    absent claim as `scoped_by: []` for a consumer to read. The 2026-09-16 form of this arm
    ("binds nothing") asserted the rule the ruling relaxed."""
    eo._test_calls.drop_scoped_by = True
    r = _fill(eo, monkeypatch, {"rate_vintage": "2021-02-01", "lot": "lot 3"})
    assert r.slots.get("rate_vintage") == "2021-02-01", (r.slots, r.refused, r.resolution)
    res = r.resolution["rate_vintage"]
    assert res["bound_from"] == "scope" and res["scoped_by"] == [], res
    assert "2021-02-01" not in eo._test_calls.fanout, "the bind came from the fan-out, not the enumeration"


def test_a_scoped_bind_carries_its_scope(eo, monkeypatch):
    """The other half of the metadata: when the provider DID scope, the record says by what --
    which is the only thing that distinguishes the two binds above."""
    r = _fill(eo, monkeypatch, {"rate_vintage": "2021-02-01", "lot": "lot 3"})
    assert r.resolution["rate_vintage"]["scoped_by"] == ["lot"], r.resolution["rate_vintage"]


@pytest.fixture(autouse=True)
def _the_caller_is_verified(monkeypatch):
    """The engine binds the VERIFIED caller, never the body's identity (lane 74); this file's
    requests name tester@example.com, so that is who the token says they are."""
    from agent_fleet.ontology_service import main as _eo_main
    from tests._helpers.verified_caller import install as _install_caller
    return _install_caller(monkeypatch, _eo_main, "tester@example.com", ["PRODUCTION_COST"])
