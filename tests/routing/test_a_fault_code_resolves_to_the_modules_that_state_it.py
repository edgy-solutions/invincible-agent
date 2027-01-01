"""A fault code resolves to the data modules that state it, in the MAINTENANCE graph (ruled 2026-12-31).

The architect's ruling on Lane 74's page: Option A (engine O resolves it itself, with the P1 key
on both sides); every module that states the code counts; behind #1031's switch.

The store here is a fake Jena that runs the REAL scoped query (engine O's `execute_sparql` wraps
it in the MAINTENANCE graphs) with rdflib, over the record doc-tools writes: one fault-code node
per document, `<module> mil:hasFaultCode <fc>`, `<fc> mil:hasFaultCodeValue "<code>"`. The
directory is a double that answers `can_read` from a set, so the per-document gate is exercised
as engine O calls it.
"""
from __future__ import annotations

import asyncio
import copy
import time
import urllib.parse

import httpx
import pytest
from fastapi import HTTPException
from rdflib import Dataset, Literal, Namespace, URIRef
from rdflib.namespace import RDF, RDFS

from iagent_mesh.transport_auth import CallerIdentity

from agent_fleet.ontology_service import fault_code_provider as fc
from agent_fleet.ontology_service import main as eo

# The signed-token harness (`mesh` is autouse there), and the lifespan harness for registrations.
from tests.routing.test_engine_o_binds_the_verified_caller import mesh  # noqa: F401
from tests.test_engine_o_registers_when_its_stores_answer import boot, mr  # noqa: F401

MIL = Namespace("http://edgy-solutions.com/ontology/mil#")
DOC = "http://edgy-solutions.com/ontology/mil#"
ALICE = "alice@example.com"
PERSON = CallerIdentity(ALICE, True, "verified", {"exp": time.time() + 86400})
INSTANCES = URIRef("http://internal/MAINTENANCE_INSTANCES")
ELSEWHERE = URIRef("http://internal/SUSTAINMENT_INSTANCES")

FI_A, DESC_B, FI_C, FI_D = (URIRef(DOC + n) for n in ("DMC-A", "DMC-B", "DMC-C", "DMC-D"))
#: The modules alice may read. DMC-D is not hers.
HERS = {str(FI_A), str(DESC_B), str(FI_C)}


def _module(g, iri, kind, codes):
    g.add((iri, RDF.type, MIL.DataModule))
    g.add((iri, RDF.type, kind))
    g.add((iri, RDFS.label, Literal(str(iri).rsplit("#", 1)[-1])))
    for i, code in enumerate(codes):
        node = URIRef(f"{iri}-faultcode-{i}")
        g.add((node, RDF.type, MIL.FaultCode))
        g.add((node, RDFS.label, Literal(code)))
        g.add((node, MIL.hasFaultCodeValue, Literal(code)))
        g.add((iri, MIL.hasFaultCode, node))


def _store() -> Dataset:
    ds = Dataset(default_union=False)
    g = ds.graph(INSTANCES)
    _module(g, FI_A, MIL.FaultIsolationDataModule, ["FC 0012-A", "ONLY-A"])
    # A descriptive module that lists the code: it counts too (Q2).
    _module(g, DESC_B, MIL.DescriptiveDataModule, ["FC 0012-A"])
    # Stored with a doubled space inside, as the parser strips only the ends.
    _module(g, FI_C, MIL.FaultIsolationDataModule, ["XY  77"])
    _module(g, FI_D, MIL.FaultIsolationDataModule, ["SECRET-9"])
    # The same code in another domain's graph is not read.
    _module(ds.graph(ELSEWHERE), URIRef(DOC + "DMC-E"), MIL.FaultIsolationDataModule, ["ONLY-E"])
    return ds


@pytest.fixture()
def world(monkeypatch):
    """Engine O with the switch on, a fake Jena over `_store()`, alice verified, and a directory
    that lets her read HERS. `world["asked"]` lists the documents the directory was asked about."""
    ds = _store()
    w = {"queries": [], "asked": [], "hers": set(HERS), "down": False}

    def jena(request: httpx.Request) -> httpx.Response:
        q = urllib.parse.parse_qs(request.content.decode())["query"][0]
        w["queries"].append(q)
        if w["down"]:
            return httpx.Response(500, text="store down")
        rows = ds.query(q)
        bindings = [{str(k): {"type": "literal", "value": str(v)} for k, v in r.asdict().items()}
                    for r in rows]
        return httpx.Response(200, json={"head": {}, "results": {"bindings": bindings}})

    def directory(object_type, object_id, relation, subject_id):
        w["asked"].append((object_type, object_id, relation, subject_id))
        return subject_id == ALICE and object_id in w["hers"]

    monkeypatch.setattr(eo, "FAULT_CODES_RESOLVED", True)
    monkeypatch.setattr(eo, "_JENA_ENDPOINT", "http://jena.test/ds/query")
    monkeypatch.setattr(eo, "_jena_client",
                        lambda: httpx.AsyncClient(transport=httpx.MockTransport(jena)))
    monkeypatch.setattr(eo, "_directory_check", directory)
    monkeypatch.setattr(eo, "_current_caller", lambda: PERSON)
    return w


def _ask(identifier: str) -> dict:
    return asyncio.run(eo.resolve_fault_code(eo.ResolveInstanceRequest(
        identifier=identifier, query=f"what does {identifier} mean", user_email=ALICE,
        entitled_domains=("MAINTENANCE",))))


ROW_FC = {"provider": fc.PROVIDER, "endpoint_url": "http://self.invalid/resolve_fault_code",
          "timeout_s": 2.0, "domains": ["MAINTENANCE"]}


def _fanout(monkeypatch, identifier, rows=(ROW_FC,), domains=("MAINTENANCE",)):
    monkeypatch.setattr(eo, "_discover_instance_resolvers",
                        lambda refresh=False: eo.MeshResult.answered([dict(r) for r in rows]))
    return asyncio.run(eo._resolve_instance(identifier, f"what does {identifier} mean",
                                            list(domains), user_email=ALICE,
                                            entitled_domains=list(domains)))


def _timeless(provenance: dict) -> dict:
    out = copy.deepcopy(provenance)
    for o in out.get("instance_provider_outcomes") or []:
        o.pop("elapsed_s", None)
    return out


# -- one, two, none ------------------------------------------------------------------------------

def test_one_readable_module_is_the_subject(world, monkeypatch):
    subject, prov = _fanout(monkeypatch, "ONLY-A")
    assert subject == fc.MODULE_CLASS
    assert prov["instance_resolved"] is True and prov["instance_match"] == "exact"
    assert prov["instance_id"] == str(FI_A) and prov["instance_label"] == "DMC-A"
    assert prov["instance_matched_on"] == "ONLY-A"
    assert prov["instance_provider"] == fc.PROVIDER


def test_two_readable_modules_are_an_ask_listing_both(world, monkeypatch):
    subject, prov = _fanout(monkeypatch, "FC 0012-A")
    assert prov["instance_resolved"] is False and prov["instance_match"] == "ambiguous_in_class"
    assert [c["instance_id"] for c in prov["instance_top_candidates"]] == [str(FI_A), str(DESC_B)]
    assert [c["label"] for c in prov["instance_top_candidates"]] == ["DMC-A", "DMC-B"]


def test_the_ask_lists_only_the_modules_she_may_read(world, monkeypatch):
    """DMC-B is taken from her: the code is then stated by one module she may read, which binds."""
    world["hers"].discard(str(DESC_B))
    subject, prov = _fanout(monkeypatch, "FC 0012-A")
    assert prov["instance_resolved"] is True and prov["instance_id"] == str(FI_A)
    assert str(DESC_B) not in repr(prov)


def test_a_module_she_may_not_read_answers_as_a_code_nobody_states(world, monkeypatch):
    hidden = _fanout(monkeypatch, "SECRET-9")
    unknown = _fanout(monkeypatch, "NOBODY-1")
    assert hidden[0] is None and hidden[1]["instance_match"] == "empty"
    assert hidden[0] == unknown[0] and _timeless(hidden[1]) == _timeless(unknown[1])
    assert str(FI_D) not in repr(hidden)


def test_the_gate_asks_about_each_module_as_the_verified_person(world):
    _ask("FC 0012-A")
    assert world["asked"] == [("document", str(FI_A), "can_read", ALICE),
                              ("document", str(DESC_B), "can_read", ALICE)]


def test_no_verified_caller_reads_none(world, monkeypatch):
    monkeypatch.setattr(eo, "_current_caller", lambda: None)
    assert _ask("ONLY-A") == {"candidates": []}
    assert world["asked"] == []


def test_a_directory_outage_is_an_outage_never_a_miss(world, monkeypatch):
    def down(*a):
        raise HTTPException(status_code=503, detail="authorization_unavailable")
    monkeypatch.setattr(eo, "_directory_check", down)
    with pytest.raises(HTTPException) as exc:
        _fanout(monkeypatch, "ONLY-A")
    assert exc.value.status_code == 503


def test_a_store_outage_is_a_502_never_a_miss(world):
    world["down"] = True
    with pytest.raises(HTTPException) as exc:
        _ask("ONLY-A")
    assert exc.value.status_code == 502 and world["queries"] and world["asked"] == []
    # CONTROL: the same double with the store answering gives the module.
    world["down"] = False
    assert [c["instance_id"] for c in _ask("ONLY-A")["candidates"]] == [str(FI_A)]


def test_through_the_fan_out_a_store_outage_is_an_outage_never_a_miss(world, monkeypatch):
    world["down"] = True
    with pytest.raises(HTTPException) as exc:
        _fanout(monkeypatch, "ONLY-A")
    assert exc.value.status_code == 502
    # CONTROL: the same fan-out with the store answering binds the module.
    world["down"] = False
    subject, prov = _fanout(monkeypatch, "ONLY-A")
    assert subject == fc.MODULE_CLASS and prov["instance_id"] == str(FI_A)


def test_an_expired_session_on_a_direct_call_is_refused_and_reads_nothing(world, monkeypatch):
    expired = CallerIdentity(ALICE, True, "verified", {"exp": time.time() - 60})
    monkeypatch.setattr(eo, "_current_caller", lambda: expired)
    out = _ask("ONLY-A")
    assert isinstance(out, eo.JSONResponse) and out.status_code == 401
    assert b"session_expired" in out.body
    assert world["queries"] == [] and world["asked"] == []
    # CONTROL: the same person with a live session reads the module.
    monkeypatch.setattr(eo, "_current_caller", lambda: PERSON)
    assert [c["instance_id"] for c in _ask("ONLY-A")["candidates"]] == [str(FI_A)]


def test_the_read_is_the_maintenance_graphs_only(world):
    assert _ask("ONLY-E") == {"candidates": []}
    assert world["queries"] and all("MAINTENANCE_INSTANCES" in q and "SUSTAINMENT" not in q
                                    for q in world["queries"])


def test_the_read_names_its_domain_rather_than_leaning_on_a_default(world, monkeypatch):
    """`execute_sparql` defaults to MAINTENANCE today, so the graph test above cannot tell a call
    that names the domain from one that leans on the default. This one reads the call itself."""
    real, seen = eo.execute_sparql, []

    async def recording(query, *a, **k):
        seen.append((a, k))
        return await real(query, *a, **k)
    monkeypatch.setattr(eo, "execute_sparql", recording)
    _ask("ONLY-A")
    assert seen == [((), {"domain": "MAINTENANCE"})]


# -- the P1 key ----------------------------------------------------------------------------------

@pytest.mark.parametrize("typed", ["XY  77", "XY 77", "  XY 77 ", "XY\t77"])
def test_whitespace_runs_match_on_both_sides(world, typed):
    got = _ask(typed)["candidates"]
    assert [c["instance_id"] for c in got] == [str(FI_C)]
    assert got[0]["matched_on"] == "XY 77"


@pytest.mark.parametrize("typed", ["only-a", "ONLY A", "ONLYA", "ONLY-0A", "0ONLY-A", "FC 012-A",
                                   "FC 0012A", "fc 0012-a"])
def test_case_dashes_and_leading_zeros_do_not_match(world, typed):
    assert _ask(typed) == {"candidates": []}


def test_the_key_is_p1_and_nothing_wider():
    assert fc.p1_key("  FC \t 0012-A\n") == "FC 0012-A"
    assert fc.p1_key("fc-0012") == "fc-0012"
    assert fc.p1_key("007") == "007"
    assert fc.p1_key("") == "" and fc.p1_key(None) == ""


def test_a_blank_or_unscoping_identifier_asks_no_store(world):
    """The SDK's model already refuses a blank identifier; the key refuses one anyway."""
    for typed in ("", "   ", "\t\n", None):
        assert fc.fault_code_query(typed) is None, repr(typed)
    assert fc.fault_code_query("x GRAPH <http://internal/SUSTAINMENT_INSTANCES> y") is None
    assert _ask("x GRAPH <http://internal/SUSTAINMENT_INSTANCES> y") == {"candidates": []}
    assert world["queries"] == []


def test_a_quote_in_the_identifier_stays_inside_the_literal(world):
    assert _ask('ONLY-A" ) } SELECT * WHERE { ?s ?p ?o') == {"candidates": []}
    assert len(world["queries"]) == 1


# -- what it must not move -----------------------------------------------------------------------

@pytest.mark.parametrize("typed", ["DMC-A", "NSR01L30NXT5G", "PCN IPCN25300X"])
def test_a_dmc_a_part_number_and_a_notice_are_unaffected(world, monkeypatch, typed):
    """The provider states no candidate for them, so the other providers' decision stands."""
    assert _ask(typed) == {"candidates": []}
    other = {"provider": eo._SELF_RESOLVE_PROVIDER, "endpoint_url": "http://self.invalid/ri",
             "timeout_s": 2.0, "domains": ["MAINTENANCE"]}
    cand = {"instance_id": "http://x/" + typed, "class_uri": "http://x/Thing", "label": typed,
            "score": 1.0, "matched_on": typed}

    async def theirs(request):
        return {"candidates": [cand]}
    monkeypatch.setattr(eo, "resolve_instance", theirs)
    alone = _fanout(monkeypatch, typed, rows=(other,))
    beside = _fanout(monkeypatch, typed, rows=(other, ROW_FC))
    assert beside[0] == alone[0] == "http://x/Thing"
    strip = lambda p: {k: v for k, v in p.items() if k != "instance_provider_outcomes"}  # noqa: E731
    assert strip(beside[1]) == strip(alone[1])


def test_the_switch_off_reads_nothing(world, monkeypatch):
    monkeypatch.setattr(eo, "FAULT_CODES_RESOLVED", False)
    assert _ask("ONLY-A") == {"candidates": []}
    assert world["queries"] == [] and world["asked"] == []


def test_the_switch_is_off_unless_asked_for():
    for asked in (None, "", "  ", "on", "enabled", "false", "0", "no"):
        assert fc.switched_on(asked) is False, asked
    for asked in ("true", "1", "yes", " TRUE ", "Yes"):
        assert fc.switched_on(asked) is True, asked
    assert fc.SWITCH == "MANUAL_QUESTIONS_ROUTED"


@pytest.mark.asyncio
@pytest.mark.parametrize("on", [False, True])
async def test_the_provider_registers_only_with_the_switch_on(boot, mr, monkeypatch, on):  # noqa: F811
    eo_, world = boot
    names: list = []
    monkeypatch.setattr(mr, "register_engine_to_mesh", lambda **k: names.append(
        (k["name"], k["provider"] if "provider" in k else None, tuple(k.get("domains") or ()))))
    monkeypatch.setattr(eo_, "FAULT_CODES_RESOLVED", on)
    await world["run"]()
    mine = [n for n in names if n[1] == fc.PROVIDER]
    assert mine == ([("engine_o_maintenance_resolve_fault_code", fc.PROVIDER, ("MAINTENANCE",))]
                    if on else [])
    # The SUSTAINMENT provider is registered either way, unchanged.
    assert [n for n in names if n[0] == "engine_o_sustainment_resolve_instance"] == [
        ("engine_o_sustainment_resolve_instance", eo_._SELF_RESOLVE_PROVIDER, ("SUSTAINMENT",))]


def test_the_fault_code_provider_is_answered_in_process(world, monkeypatch):
    seen: list = []

    class _NoHttp:
        def __getattr__(self, name):
            if name == "AsyncClient":
                def refuse(*a, **k):
                    seen.append(a)
                    raise AssertionError("engine O's own provider is not called over HTTP")
                return refuse
            return getattr(httpx, name)
    monkeypatch.setattr(eo, "httpx", _NoHttp())
    out = asyncio.run(eo._call_resolver(ROW_FC, "ONLY-A", "q", user_email=ALICE,
                                        entitled_domains=["MAINTENANCE"]))
    assert out.status == "ok" and [c.instance_id for c in out.candidates] == [str(FI_A)]
    assert out.candidates[0].matched_on == "ONLY-A" and not seen


def test_the_literals_the_static_reader_sees_are_the_providers_own():
    """main.py spells the provider id and the domain as LITERALS, because scripts/offered_palette.py
    reads the registration without importing fault_code_provider. This pins them to the module's."""
    assert eo._FAULT_CODE_PROVIDER == fc.PROVIDER
    assert fc.DOMAIN == "MAINTENANCE"
    src = (eo.__file__ and open(eo.__file__, encoding="utf-8").read()) or ""
    assert src.count('domains=["MAINTENANCE"],  # == _fc.DOMAIN') == 1
