"""An action can register `offered: false`: it stays callable and authorized, the model's list omits it.

Ruled 2026-12-12: "A per-action setting leaves an action out of the model's list while it stays
registered, callable and authorized exactly as before."

WHAT IS SEALED, in the order the setting travels:
  1. the engine's emitter sends `offered` (true by default) and refuses the string "false", which is truthy;
  2. the registrar's manifest refuses a string, reads an absent key as offered, and ALWAYS writes the
     property to the edge, so withdrawing the setting clears it;
  3. `/classify_predicate` leaves the action out of the enum AND out of the search filter, and says
     which actions it left out for this request only;
  4. a failed or missing read offers everything: the setting tidies a list, it is not a permission;
  5. `/find_compatible_verbs` and the pre-resolved pick path never read it.

The route functions and the registrar's functions are the real ones. Fakes: Neo4j, the search, BAML.
"""
from __future__ import annotations

import asyncio
import importlib.util
import inspect
import json
import logging
import re
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
for _p in (str(_REPO), str(_REPO / "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tests.routing.test_adr0019_engine_o_contract_a import (  # noqa: E402,F401
    _BAMLRecorder,
    ontology_main,
)
from tests.routing.test_adr0019_contracts import (  # noqa: E402,F401
    ClassifyStub,
    ResolveStub,
    VerbStub,
    _CallCounter,
    _FakeCtx,
    _build_dispatcher,
    supervisor_mod,
)

_AUDIT = "iagent.routing.audit"
# The setting as code names it, not the English word in a comment.
_SETTING = re.compile(r"\.offered\b|\"offered\"|not_offered")


def _cand(iri, score):
    return {"verb_iri": iri, "endpoint": f"http://engine/{iri}", "score": score, "domains": [],
            "cost_class": "cheap", "input_uri": "mro:Thing", "description": f"does {iri}",
            "verb_type": "ObjectProperty", "owner_persona": "AUDITOR"}


OFFERED = _cand("mesh:verbOffered", 0.9)
HIDDEN = _cand("mesh:verbHidden", 0.8)
CONTROL = _cand("mesh:verbControl", 0.5)
ALL = [OFFERED, HIDDEN, CONTROL]
ELSEWHERE = "mesh:verbInAnotherDomain"  # unoffered, but nothing in the request reaches it


# ── fakes: Neo4j, the search, BAML ────────────────────────────────────────────────────────────

class _Driver:
    """Answers the not-offered statement from `rows`; every other statement (the ancestor chain) with []."""

    def __init__(self, eo, rows=(), fail=False):
        self._cypher = eo._not_offered.NOT_OFFERED_CYPHER
        self.rows, self.fail, self.statements = list(rows), fail, []

    def session(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def run(self, cypher, **kw):
        self.statements.append(cypher)
        if cypher == self._cypher:
            if self.fail:
                raise RuntimeError("neo4j down")
            return [{"verb_iri": r} for r in self.rows]
        return []


class _Capture(logging.Handler):
    def __init__(self):
        super().__init__(level=logging.INFO)
        self.rows: list[dict] = []

    def emit(self, record):
        self.rows.append(json.loads(record.getMessage()))


@pytest.fixture
def audit():
    h = _Capture()
    lg = logging.getLogger(_AUDIT)
    lg.addHandler(h)
    try:
        yield h.rows
    finally:
        lg.removeHandler(h)


class _World:
    def __init__(self, eo, monkeypatch, *, driver, pick="UNKNOWN", cands=ALL):
        self.eo, self.searches = eo, []
        self.baml = _BAMLRecorder(response_iri=pick, response_confidence=0.8, response_reasoning="r")
        monkeypatch.setattr(eo, "b", self.baml)
        monkeypatch.setattr(eo, "_NEO4J_DRIVER", driver)

        async def _search(*a, **k):
            self.searches.append(k)
            return [dict(c) for c in cands]
        monkeypatch.setattr(eo, "predicate_hybrid_search", _search)

        async def _bound(request, **kw):
            return request, None
        monkeypatch.setattr(eo, "_bound", _bound)

    def run(self, **over):
        kw = dict(query="what feeds this table", subject_uri="mro:Thing",
                  compatible_verb_iris=[c["verb_iri"] for c in ALL],
                  user_email="alice@example.invalid", entitled_domains=["maintenance"],
                  request_id="req-1", audit_source="canary")
        kw.update(over)
        return asyncio.run(self.eo.classify_predicate(self.eo.ClassifyPredicateRequest(**kw)))

    @property
    def enum(self) -> dict:
        assert self.baml.calls, "the model was never asked"
        return {k: v for k, v in self.baml.calls[-1]["tb_values"].items() if k != "UNKNOWN"}

    @property
    def full_enum(self) -> dict:
        return dict(self.baml.calls[-1]["tb_values"])  # UNKNOWN and its text included


def _world(eo, monkeypatch, unoffered=(), **kw):
    return _World(eo, monkeypatch, driver=_Driver(eo, unoffered), **kw)


# ── 1. the engine's emitter ───────────────────────────────────────────────────────────────────

def _emitted(monkeypatch, **kw) -> dict:
    from agent_fleet.utils import mesh_registration as mr  # noqa: PLC0415

    sent: dict = {}

    class _Ok:
        registered = True

        def announcement(self, component):
            return f"registered {component}"

    def _capture(url, manifest, **_k):
        sent.update(manifest)
        return _Ok()

    monkeypatch.setenv("MESH_REGISTER_ON_STARTUP", "true")
    monkeypatch.setenv("MESH_REGISTRAR_URL", "http://stub-registrar")
    monkeypatch.setattr(mr, "register_with_mesh", _capture)
    mr.register_engine_to_mesh(
        name="engine_x_thing", description="d", verb="mesh:doThing", capability="none",
        capability_reason="a test action", input_uri="mesh:In", output_uri="mesh:Out",
        endpoint_url="http://stub/x", owner_persona="AUDITOR", domains=["MAINTENANCE"], **kw)
    return sent


def test_the_emitter_sends_offered_true_by_default(monkeypatch):
    assert _emitted(monkeypatch)["offered"] is True


def test_the_emitter_sends_offered_false_when_set(monkeypatch):
    assert _emitted(monkeypatch, offered=False)["offered"] is False


@pytest.mark.parametrize("bad", ["false", "False", 0, None, "true"])
def test_the_emitter_refuses_anything_but_a_bool(monkeypatch, bad):
    with pytest.raises(TypeError, match="offered"):
        _emitted(monkeypatch, offered=bad)


# ── 2. the registrar ──────────────────────────────────────────────────────────────────────────

_REG_MOD = "mesh_registrar_main__not_offered_test"


@pytest.fixture(scope="module", autouse=True)
def _the_registrar_double_is_put_back():
    prior = sys.modules.get(_REG_MOD)
    yield
    if prior is None:
        sys.modules.pop(_REG_MOD, None)
    else:
        sys.modules[_REG_MOD] = prior


def _registrar():
    cached = sys.modules.get(_REG_MOD)
    if cached is not None:
        return cached
    spec = importlib.util.spec_from_file_location(
        _REG_MOD, _REPO / "agent_fleet" / "mesh_registrar" / "main.py")
    m = importlib.util.module_from_spec(spec)
    sys.modules[_REG_MOD] = m
    try:
        spec.loader.exec_module(m)
    except Exception as exc:  # noqa: BLE001
        sys.modules.pop(_REG_MOD, None)
        pytest.fail(f"mesh_registrar must be importable for this suite: {exc!r}")
    return m


_MANIFEST = dict(
    name="engine_x_thing", verb_iri="mesh:doThing", input_uri="mesh:In", output_uri="mesh:Out",
    endpoint_url="http://stub/x", owner_persona="AUDITOR", domains=["MAINTENANCE"],
)


def _bag(**over) -> dict:
    m = _registrar()
    return m._build_rel_props_for_saga(
        manifest=m.RegistrationManifest(**{**_MANIFEST, **over}), provider="engine_x",
        tool_urn="urn:li:mlModel:(urn:li:dataPlatform:mesh,engine_x,PROD)")


@pytest.mark.parametrize("bad", ["false", "true", "False", 0, 1])
def test_the_manifest_refuses_anything_but_a_bool(bad):
    with pytest.raises(Exception, match="offered"):
        _registrar().RegistrationManifest(**{**_MANIFEST, "offered": bad})


def test_a_manifest_without_the_key_is_offered():
    """An older engine omits it and must keep appearing in the model's list."""
    assert _registrar().RegistrationManifest(**_MANIFEST).offered is True


def test_the_bag_ALWAYS_carries_the_property_so_a_withdrawal_clears_the_edge():
    assert _bag()["offered"] is True
    assert _bag(offered=True)["offered"] is True
    assert _bag(offered=False)["offered"] is False


def test_the_audit_record_says_what_the_edge_was_told():
    m = _registrar()
    for flag, text in ((True, "true"), (False, "false")):
        props = m._build_custom_properties(m.RegistrationManifest(**{**_MANIFEST, "offered": flag}))
        assert props["mesh_offered"] == text


def test_the_datahub_fallback_mirrors_it(monkeypatch):
    from agent_fleet.utils import mesh_registration as mr  # noqa: PLC0415
    src = inspect.getsource(mr.register_engine_to_mesh)
    assert '"mesh_offered"' in src and "_offered_flag(offered)" in src


def test_the_write_side_and_the_cypher_name_the_same_property():
    """Read the name off the statement and look for it on every write site: not typed twice."""
    from agent_fleet.ontology_service import not_offered  # noqa: PLC0415
    m = re.search(r"r\.(\w+) = false", not_offered.NOT_OFFERED_CYPHER)
    assert m, not_offered.NOT_OFFERED_CYPHER
    name = m.group(1)
    assert name in _bag()
    assert name in _registrar().RegistrationManifest.model_fields
    sent = _emitted_default()
    assert name in sent


def _emitted_default() -> dict:
    mp = pytest.MonkeyPatch()
    try:
        return _emitted(mp)
    finally:
        mp.undo()


# ── 3. /classify_predicate ────────────────────────────────────────────────────────────────────

def test_an_unoffered_action_leaves_the_enum_and_the_search_but_is_named(ontology_main, monkeypatch):
    w = _world(ontology_main, monkeypatch, unoffered={HIDDEN["verb_iri"]}, pick=OFFERED["verb_iri"])
    r = w.run()
    assert HIDDEN["verb_iri"] not in w.enum
    assert set(w.enum) == {OFFERED["verb_iri"], CONTROL["verb_iri"]}          # the control stays
    assert w.searches[0]["verb_iris"] == sorted([OFFERED["verb_iri"], CONTROL["verb_iri"]])
    assert r.not_offered_verb_iris == [HIDDEN["verb_iri"]]
    assert r.resolved_verb_iri == OFFERED["verb_iri"] and r.classify_called is True
    assert HIDDEN["verb_iri"] not in r.candidate_verb_iris


def test_the_response_names_only_what_this_request_reached(ontology_main, monkeypatch):
    """The graph's whole list would tell a caller the name of an action outside its domains."""
    w = _world(ontology_main, monkeypatch, unoffered={HIDDEN["verb_iri"], ELSEWHERE})
    assert w.run().not_offered_verb_iris == [HIDDEN["verb_iri"]]


def test_the_UNKNOWN_subject_path_drops_through_the_candidates(ontology_main, monkeypatch):
    w = _world(ontology_main, monkeypatch, unoffered={HIDDEN["verb_iri"], ELSEWHERE})
    r = w.run(subject_uri="UNKNOWN", compatible_verb_iris=[])
    assert set(w.enum) == {OFFERED["verb_iri"], CONTROL["verb_iri"]}
    assert w.searches[0]["verb_iris"] is None
    assert r.not_offered_verb_iris == [HIDDEN["verb_iri"]]


def test_every_compatible_action_unoffered_skips_the_search_and_the_model(ontology_main, monkeypatch, audit):
    w = _world(ontology_main, monkeypatch, unoffered={a["verb_iri"] for a in ALL})
    r = w.run()
    assert w.searches == [] and w.baml.calls == []
    assert r.resolved_verb_iri == "UNKNOWN" and r.classify_called is False
    assert r.not_offered_verb_iris == sorted(a["verb_iri"] for a in ALL)
    assert "not offered" in (r.reasoning or "")
    assert [row["fallback_reason"] for row in audit] == ["only_not_offered_actions"]


def test_the_UNKNOWN_subject_with_only_unoffered_matches_is_its_own_outcome(ontology_main, monkeypatch, audit):
    w = _world(ontology_main, monkeypatch, unoffered={a["verb_iri"] for a in ALL})
    r = w.run(subject_uri="UNKNOWN", compatible_verb_iris=[])
    assert len(w.searches) == 1 and w.baml.calls == []
    assert r.classify_called is False and r.resolved_verb_iri == "UNKNOWN"
    assert r.not_offered_verb_iris == sorted(a["verb_iri"] for a in ALL)
    assert [row["fallback_reason"] for row in audit] == ["only_not_offered_actions"]


def test_an_offered_action_missing_from_the_search_stays_a_conjunctive_read_failure(
        ontology_main, monkeypatch, audit):
    """The unoffered action was removed, but the one left is genuinely absent: say that, not "not offered"."""
    w = _world(ontology_main, monkeypatch, unoffered={HIDDEN["verb_iri"]}, cands=[])
    r = w.run(compatible_verb_iris=[OFFERED["verb_iri"], HIDDEN["verb_iri"]])
    assert [row["fallback_reason"] for row in audit] == ["conjunctive_read_invariant"]
    assert r.not_offered_verb_iris == [HIDDEN["verb_iri"]]


def test_no_setting_anywhere_changes_nothing(ontology_main, monkeypatch):
    """Prompt text and search filter are identical to a run whose read returned empty."""
    eo = ontology_main
    a = _world(eo, monkeypatch, unoffered=(), pick=OFFERED["verb_iri"])
    ra = a.run()
    b = _World(eo, monkeypatch, driver=None, pick=OFFERED["verb_iri"])
    rb = b.run()
    assert a.full_enum == b.full_enum and set(a.enum) == {c["verb_iri"] for c in ALL}
    assert all(a.enum[k] for k in a.enum)                      # descriptions are there to compare
    assert a.searches[0]["verb_iris"] == b.searches[0]["verb_iris"] == sorted(c["verb_iri"] for c in ALL)
    assert ra.model_dump() == rb.model_dump()
    assert ra.not_offered_verb_iris == []


def test_a_failed_read_offers_everything_and_warns_once(ontology_main, monkeypatch, caplog):
    w = _World(ontology_main, monkeypatch, driver=_Driver(ontology_main, [HIDDEN["verb_iri"]], fail=True))
    with caplog.at_level(logging.WARNING):
        r = w.run()
    assert set(w.enum) == {c["verb_iri"] for c in ALL}
    assert r.not_offered_verb_iris == []
    assert len([x for x in caplog.records if "not-offered" in x.getMessage()]) == 1


def test_no_driver_offers_everything_and_warns_once(ontology_main, monkeypatch, caplog):
    w = _World(ontology_main, monkeypatch, driver=None)
    with caplog.at_level(logging.WARNING):
        r = w.run()
    assert set(w.enum) == {c["verb_iri"] for c in ALL} and r.not_offered_verb_iris == []
    assert len([x for x in caplog.records if "not-offered" in x.getMessage()]) == 1


def test_a_failed_read_is_None_never_an_empty_set(ontology_main):
    eo = ontology_main
    assert eo._not_offered.read_not_offered(_Driver(eo, fail=True)) is None
    assert eo._not_offered.read_not_offered(None) is None
    assert eo._not_offered.read_not_offered(_Driver(eo, ["a", "a", "b"])) == frozenset({"a", "b"})


def test_the_contract_B_short_circuit_still_comes_first(ontology_main, monkeypatch):
    w = _world(ontology_main, monkeypatch, unoffered={HIDDEN["verb_iri"]})
    r = w.run(compatible_verb_iris=[])
    assert r.classify_called is False and r.not_offered_verb_iris == []
    assert w.searches == [] and w.baml.calls == []


# ── 5. the other readers never see it ─────────────────────────────────────────────────────────

def test_find_compatible_verbs_never_mentions_the_setting(ontology_main):
    eo = ontology_main
    assert not _SETTING.search(eo._FIND_COMPAT_VERBS_CYPHER)
    assert not _SETTING.search((_REPO / "agent_fleet" / "ontology_service" / "mesh_graph.py").read_text(
        encoding="utf-8"))
    assert not [f for f in eo.CompatibleVerb.model_fields if "offered" in f]
    assert not _SETTING.search(inspect.getsource(eo.find_compatible_verbs))


def _only_classify_reads_it(eo):
    users = [n for n, f in vars(eo).items()
             if inspect.iscoroutinefunction(f) and "_not_offered" in inspect.getsource(f)]
    assert users == ["classify_predicate"], users


def test_only_classify_predicate_reads_it(ontology_main):
    _only_classify_reads_it(ontology_main)


# ── 6. the supervisor ─────────────────────────────────────────────────────────────────────────

def _route(supervisor_mod, monkeypatch, extra: dict):
    counter = _CallCounter()
    inner = _build_dispatcher(
        ResolveStub("mro:Thing"), [VerbStub("mesh:verbOffered", input_uri="mro:Thing",
                                            output_uri="mro:Out", domains=["MAINTENANCE"])],
        ClassifyStub("UNKNOWN", 0.1), counter)

    def _post(url, *a, **k):
        resp = inner(url, *a, **k)
        if "/classify_predicate" in url:
            resp._json.update(extra)
        return resp
    monkeypatch.setattr(supervisor_mod.requests, "post", _post)
    ctx = _FakeCtx()
    _status, _pred, telemetry = supervisor_mod._classify_route(ctx, "q", ["MAINTENANCE"], "MAINTENANCE")
    return telemetry, ctx


def test_the_supervisor_records_each_unoffered_action_in_the_trace(supervisor_mod, monkeypatch):
    tel, _ = _route(supervisor_mod, monkeypatch, {"not_offered_verb_iris": ["mesh:b", "mesh:a"]})
    rows = [r for r in tel["eligibility_excluded"] if r["gate"] == "offered"]
    assert [r["uri"] for r in rows] == ["mesh:b", "mesh:a"]
    assert all(r["reason"] == "not_offered" and r["disposal"] == supervisor_mod.DISPOSAL_REMOVED
               and r["kind"] == "verb" for r in rows)


def test_an_older_engine_without_the_key_adds_nothing_and_warns_of_nothing(supervisor_mod, monkeypatch):
    tel, ctx = _route(supervisor_mod, monkeypatch, {})
    assert not [r for r in tel["eligibility_excluded"] if r["gate"] == "offered"]
    assert not [m for lvl, m in ctx.log.lines if "not_offered" in m or "offered" in m]


_VERB = "mesh:costCategoryBreakdown"
_SUBJ = "http://invincible-agent/cost#CostCategory"
_ENDPOINT = "http://engine-cost.invalid/measure/cost_category_breakdown"
_LOT = {"name": "lot", "type": "integer", "required": True, "kind": "spoken-mandatory",
        "referent": "http://invincible-agent/cost#ProductionLot"}


def test_the_pick_path_still_runs_an_unoffered_action(monkeypatch):
    """The pre-resolved pick skips /classify_predicate, so the setting cannot reach it."""
    dd = pytest.importorskip("iagent.direct_dispatch", reason="direct_dispatch not importable here")
    posted: dict = {}

    class _Resp:
        def raise_for_status(self): return None
        def json(self): return {"components": [{"rows": []}]}

    monkeypatch.setattr(
        dd, "find_compatible_verbs",
        lambda s, d, *, ontology_url, **k: ([{
            "verb_iri": _VERB, "verb_local": "costCategoryBreakdown", "input_uri": _SUBJ,
            "output_uri": "http://invincible-agent/cost#CategoryBreakdown", "endpoint_url": _ENDPOINT,
            "owner_persona": "COST_ANALYST", "domains": ["PRODUCTION_COST"], "arity": "single",
            "slots": json.dumps([_LOT]), "offered": False,
        }], None))

    def _post(url, json=None, headers=None, timeout=None):
        posted.update(url=url, body=json)
        return _Resp()

    from iagent_pure.slot_acceptance import accept_slots
    out = dd.dispatch_pre_resolved(
        pre_resolved={"subject_uri": _SUBJ, "verb_iri": _VERB, "subject_instance_id": "",
                      "subject_instance_label": ""},
        bound_slots={"lot": "4"}, chain_slots={}, spoken_answer="", user_query="where did the money go",
        entitled_domains=["PRODUCTION_COST"], run_id="run-test-offered",
        acting_persona="COST_ANALYST", ontology_url="http://engine-o",
        accept_slots=accept_slots, post=_post, on_stage=lambda *a: None)
    assert posted, f"the engine was never called: {out.reason}"
    assert posted["url"] == _ENDPOINT
    assert not _SETTING.search(inspect.getsource(dd.dispatch_pre_resolved))
