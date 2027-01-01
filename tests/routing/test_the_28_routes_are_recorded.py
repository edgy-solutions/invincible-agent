"""PERF'S 28 QUESTIONS' ROUTES, A RECORDED EXPECTATION.

On 0.4.94 a deterministic change to `instance_resolution.decide` (#506) moved "cost categories
for production lot 9" from engine cost to engine A's fallback, and nothing in the suite noticed.
This file drives each of perf's 28 questions through the real deterministic layer (engine O's
`resolve()` with the real `instance_resolution`, the supervisor's `_classify_route`, the real
`execute_subtask` disposition, and the gateway's route projection) and asserts the route perf
recorded (`fixtures/the_28_routes.yaml`).

WHICH RUN: one run, chart 0.4.99, 2026-12-11, through the durable answer path. The route and the model's readings (the class and
instance identifier ClassifyDomainIntent returned, the classes and verbs its prompts offered, the
verb ClassifyPredicate resolved) were recorded together, so every one of the 28 rows is asserted.
The instances a provider answered with, the served classes and the registered verbs were not
recorded; they stay derived in the fixture, each with a derivation line.

WHAT IT CANNOT SEE: a change in a prompt or in the model's reading (ExtractIntent,
DecomposeQuery, ClassifyDomainIntent, ClassifyPredicate) or in the live graph is not seen,
because those are INPUTS here (the fixture's `recorded_inputs`), not things the test runs.
21 of the 28 rows offer more than one class and 20 offer more than one verb, but the classifier
is stubbed to return the recorded choice. So a change that makes the wrong class or verb win
among several is still not seen; what the test sees is a change in what happens after the choice.

THE STUB CHOOSES ONLY FROM WHAT IT WAS OFFERED (rev-c, 12-31). It records the classes engine O put
in the class enum, and a row whose recorded class was not offered fails. Before, it returned the
recorded class whatever the list held, so a change that took the recorded class off the list could
not be seen. A row the request-shape rule (#1035) changes on purpose is a declared change
(`DECLARED_CHANGES`): its own check says what is offered instead and which rule removed what.

Each row also asserts `instance_match`, whether the name matched: the route alone hides a lost
instance wherever the model's class is already the recorded subject.

Run: uv run pytest tests/routing/test_the_28_routes_are_recorded.py -v
"""
from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import json
import os
import re
import socket
import sys
from pathlib import Path

import pytest
import yaml

_REPO = Path(__file__).resolve().parents[2]
_SRC = _REPO / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

_FIXTURE = Path(__file__).resolve().parent / "fixtures" / "the_28_routes.yaml"
# perf's set28.yaml is a local file, never committed: point IAGENT_SET28_YAML at it to check the hash.
_SET28 = Path(os.environ.get("IAGENT_SET28_YAML", "")) if os.environ.get("IAGENT_SET28_YAML") else None
_SUP_PATH = _REPO / "src" / "iagent" / "defs" / "dynamic_supervisor.py"

_DOC = yaml.safe_load(_FIXTURE.read_text(encoding="utf-8"))
ROWS = _DOC["rows"]
_FALLBACK_ENGINE = "Engine A (generalist fallback)"


# ── the small tests: the fixture is what it says it is ───────────────────────────────────

def test_the_fixture_has_set28s_ids_in_order_and_its_hash():
    assert len(ROWS) == 28
    assert len({r["id"] for r in ROWS}) == 28
    if _SET28 is None or not _SET28.exists():
        # set28.yaml is a local file (CI has none): only the count half can run without it.
        pytest.skip("IAGENT_SET28_YAML is unset or absent; the ids-and-hash half cannot be checked")
    raw = _SET28.read_bytes()
    assert _DOC["set28_sha8"] == hashlib.sha256(raw).hexdigest()[:8]
    assert [r["id"] for r in ROWS] == [e["id"] for e in yaml.safe_load(raw.decode("utf-8"))]


def test_every_identifier_is_words_of_its_question():
    for r in ROWS:
        ident = r["recorded_inputs"]["instance_identifier"]
        if ident is not None:
            # Part by part: the model wrote "effectivity_date in parts_master" as parts_master.effectivity_date.
            parts = [p for p in re.split(r"[.\s]+", ident.lower()) if p]
            assert parts and all(p in r["question"].lower() for p in parts), (r["id"], ident)


def test_every_row_has_recorded_and_every_derived_value_a_derivation():
    for r in ROWS:
        assert r.get("recorded"), r["id"]
        assert "recorded_inputs" in r, r["id"]
        for k in ("subject_uri", "verb_iri", "engine", "route_status", "reason_code", "fallback", "instance_match"):
            assert k in r["recorded"], (r["id"], k)
        for name, v in r["derived"].items():
            assert (v.get("derivation") or "").strip(), (r["id"], name)


def test_no_row_is_skipped():
    params = _params()
    assert len(params) == 28
    assert all(not p.marks for p in params)
    assert not any("model_dependent" in r for r in ROWS)


def test_the_recorded_class_is_in_the_recorded_pool_and_the_verb_among_the_candidates():
    for r in ROWS:
        ri = r["recorded_inputs"]
        if not ri["class_pool"]:
            continue
        # The class the model chose, not the route's subject: a matched instance replaces that class with its own.
        assert ri["class_uri"] in ri["class_pool"], (r["id"], "class")
        if ri["predicate"]["classify_called"]:
            assert r["recorded"]["verb_iri"] in [v["verb_iri"] for v in ri["verb_candidates"]], (r["id"], "verb")


def test_the_recorded_verb_is_the_one_the_recorded_classifier_resolved():
    for r in ROWS:
        ri = r["recorded_inputs"]
        if ri["predicate"]["classify_called"] and r["recorded"]["route_status"] == "matched":
            assert r["recorded"]["verb_iri"] == ri["predicate"]["resolved_verb_iri"], r["id"]


# ── the harness ──────────────────────────────────────────────────────────────────────────

@pytest.fixture(scope="session")
def sup():
    for mod in list(sys.modules.values()):
        f = getattr(mod, "__file__", None)
        if f and Path(f).resolve() == _SUP_PATH.resolve():
            yield mod
            return
    spec = importlib.util.spec_from_file_location("dynamic_supervisor_28_routes", str(_SUP_PATH))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    try:
        spec.loader.exec_module(mod)
        yield mod
    finally:
        sys.modules.pop(spec.name, None)


def _main():
    """No skip on an import failure, unlike the other routing tests: a skip here would skip every asserted
    row, and the file would read as passing. Its whole job is to go red."""
    from agent_fleet.ontology_service import main
    return main


class _Tb:
    """A TypeBuilder double: the class enum records the values it is offered, in order."""
    def __init__(self):
        values = self.values = []

        class _OC:
            @staticmethod
            def add_value(uri):
                values.append(uri)

                class _V:
                    @staticmethod
                    def description(d):
                        return _V
                return _V
        self.OntologyClass = _OC


class _Outcome:
    def __init__(self, provider, candidates):
        self.provider, self.candidates = provider, candidates
        self.status, self.endpoint_url, self.elapsed_s = "ok", "http://stub", 0.01


class _Resp:
    def __init__(self, payload):
        self._p = payload

    def raise_for_status(self):
        return None

    def json(self):
        return self._p


class _Log:
    def __getattr__(self, name):
        return lambda *a, **k: None


class _Ctx:
    def __init__(self):
        self.log = _Log()
        self.run_id = "28-routes"
        self.events = []

    def log_event(self, ev):
        self.events.append(ev)

    def add_output_metadata(self, *a, **k):
        return None


def _entry(label, value):
    n = type(value).__name__
    if n == "BoolMetadataValue":
        return {"label": label, "boolValue": value.value}
    if n == "IntMetadataValue":
        return {"label": label, "intValue": value.value}
    if n == "FloatMetadataValue":
        return {"label": label, "floatValue": value.value}
    return {"label": label, "text": value.text}


def _routing_mat(events):
    for ev in events:
        if getattr(ev, "asset_key", None) is not None and ev.asset_key.to_user_string() == "subtask_routing_decision":
            return {"metadataEntries": [_entry(k, v) for k, v in ev.metadata.items()]}
    raise AssertionError("no subtask_routing_decision was logged")


_PROVIDER_STATE: dict = {}


def _provider(row):
    """The instance provider for a row: the engine's own code where the fixture says so, the
    row's derived list otherwise. It returns a list or raises; it never turns a failure into an
    empty list."""
    from agent_fleet.ontology_service.instance_resolution import InstanceCandidate
    spec = row["derived"]["instances"]
    name = spec["provider"] or "derived"

    def _mk(c):
        return InstanceCandidate(instance_id=str(c["instance_id"]), class_uri=c["class_uri"],
                                 label=c["label"], score=float(c["score"]), provider=name)

    if spec["source"] == "engine_code" and name == "cost_agent":
        from agent_fleet.cost_agent import instances as ci
        from agent_fleet.cost_agent.seed import build_state
        state = _PROVIDER_STATE.setdefault("cost_state", build_state())
        return lambda term: [_mk(c) for c in ci.resolve(state, term)]
    if spec["source"] == "engine_code" and name == "finance_agent":
        from agent_fleet.finance_agent import main as fm
        mbc = _PROVIDER_STATE.setdefault(
            "fin_members", {u: fm._members_of(u, {}) for u in fm._RESOLVABLE})
        return lambda term: [_mk(c) for c in fm._candidates(term, None, mbc)
                             if c["score"] >= fm._RESOLVE_FLOOR]
    derived = list(spec["value"] or [])
    return lambda term: [_mk(c) for c in derived]


def _inputs(row):
    """The model's readings for a row: recorded, except on the one row where no classifier call ran."""
    d, ri = row["derived"], row["recorded_inputs"]
    if "class_uri" in d:
        return (d["class_uri"]["value"], d["instance_identifier"]["value"], d["class_pool"]["value"],
                d["predicate"]["value"])
    pr = ri["predicate"]
    body = {"resolved_verb_iri": pr["resolved_verb_iri"], "confidence_score": pr["confidence_score"],
            "classify_called": pr["classify_called"],
            "candidate_verb_iris": [v["verb_iri"] for v in ri["verb_candidates"]],
            "reasoning": "recorded"}
    return ri["class_uri"], ri["instance_identifier"], ri["class_pool"], body


def _drive(row, sup, main, monkeypatch):
    d = row["derived"]
    class_uri, ident, pool_uris, predicate_body = _inputs(row)
    served = frozenset(d["served_classes"]["value"])
    domains = list(row["domains"] or [])
    ispec = d["instances"]
    find = _provider(row) if ident is not None else None
    resolvers = [{"provider": ispec["provider"] or "derived", "endpoint_url": "http://stub",
                  "timeout_s": None, "domains": [ispec["provider_domain"]] if ispec["provider_domain"] else domains}]

    sent = {"urls": [], "resolved": [], "asked": []}

    class _Baml:
        async def ClassifyDomainIntent(self, **kw):
            # What the model would read: the classes engine O put in the enum. The choice is
            # recorded beside it, and the row's check fails a choice that was not offered.
            choice = pool_uris[0] if class_uri == "UNKNOWN" else class_uri
            sent["asked"].append((choice, list(kw["baml_options"]["tb"].values)))

            class _R:
                resolved_uri = choice
                confidence_score = 0.9
                reasoning = "derived: the class as the model read it"
                instance_identifier = ident
            return _R()

    async def _call(resolver, term, query, **_caller):
        return _Outcome(resolver["provider"], find(term))

    async def _no_chains(uris, *, caller):
        return {}, "unavailable"

    async def _docs(request):
        return None

    async def _pool(**kw):
        return [{"uri": u, "label": u.rsplit("#", 1)[-1], "description": "d", "score": None}
                for u in pool_uris], "hybrid"

    async def _served(domains_, include_referents=False):
        return served

    async def _no_input_pool(*a, **k):
        return [], {}

    async def _verbs(*a, **k):
        return []

    async def _bound_as_sent(request, **kw):
        return request, None

    monkeypatch.setattr(main, "_bound", _bound_as_sent)
    monkeypatch.setattr(main, "_discover_instance_resolvers",
                        lambda *a, **k: main.MeshResult.answered(resolvers))
    monkeypatch.setattr(main, "_call_resolver", _call)
    monkeypatch.setattr(main, "_read_class_chains", _no_chains)
    monkeypatch.setattr(main, "_resolve_docs_subject", _docs)
    monkeypatch.setattr(main, "_input_declared_pool", _no_input_pool)
    monkeypatch.setattr(main, "class_pool_with_mode", _pool)
    monkeypatch.setattr(main, "_served_class_uris", _served)
    monkeypatch.setattr(main, "predicate_hybrid_search", _verbs)
    monkeypatch.setattr(main, "ENABLE_AGENTIC_AUTH", False)
    monkeypatch.setattr(main, "_can_view_class", lambda email, uri: True)
    monkeypatch.setattr(main, "_NEO4J_DRIVER", None)
    monkeypatch.setattr(main, "TypeBuilder", _Tb)
    monkeypatch.setattr(main, "b", _Baml())

    verbs = d["verbs"]["value"]["verbs"]

    def _post(url, *a, json=None, **k):
        sent["urls"].append(url)
        suffix = url.rsplit("/", 1)[-1]
        if suffix == "resolve":
            req = main.ResolveRequest(**{kk: vv for kk, vv in (json or {}).items()
                                         if kk in main.ResolveRequest.model_fields})
            resp = asyncio.run(main.resolve(req))
            sent["resolved"].append(resp)
            return _Resp(__import__("json").loads(resp.model_dump_json()))
        if suffix == "find_compatible_verbs":
            # The list is what engine O offered for the recorded subject in the recorded run, referent verbs included.
            subj = (json or {}).get("subject_uri")
            return _Resp({"verbs": verbs if subj == row["recorded"]["subject_uri"] else []})
        if suffix == "classify_predicate":
            return _Resp(predicate_body)
        if suffix == "analyze":
            sent["fallback_called"] = True
            return _Resp({"status": "ok", "summary": "fallback", "expert_response": {"status": "ok"}})
        sent["dispatched_to"] = url
        return _Resp({"status": "ok", "summary": "specialist", "data": "", "sources": []})

    monkeypatch.setattr(sup.requests, "post", _post)
    monkeypatch.setattr(sup, "get_datahub_context", lambda *a, **k: "")

    real_connect = socket.socket.connect

    def _no_network(self, address):
        host = address[0] if isinstance(address, tuple) else address
        if host not in ("127.0.0.1", "::1", "localhost"):
            raise AssertionError(f"network attempted: {address!r}")
        return real_connect(self, address)

    monkeypatch.setattr(socket.socket, "connect", _no_network)

    cfg = sup.SupervisorQueryConfig(
        user_query=row["question"], thread_id="28-routes", user_persona=row["persona"] or "",
        entitled_domains=domains, user_email="")
    ctx = _Ctx()
    result = sup.execute_subtask.compute_fn.decorated_fn(ctx, cfg, {"sub_query": row["question"]})
    return ctx, result, sent


_MESH = "http://invincible-agent/mesh#"

#: Rows the request-shape rule (#1035, fault d) changes on purpose, with the request shape the model
#: was recorded choosing. That class is no longer offered, so what the model would choose instead is
#: not a recorded reading and is not asserted; perf's measurement decides it. The question's declared
#: input is mil#FaultIsolationDataModule (retrieveKnowledge's input), which recall did not return.
DECLARED_CHANGES = {
    "t4-retrieveKnowledge-mil-FaultIsolationDataModule-3": _MESH + "KnowledgeQuery",
}


def _check_declared_change(row, sent):
    """The recorded choice is not offered, the rest of the recorded pool is, in order, and the
    request-shape rule is what removed it."""
    shape = DECLARED_CHANGES[row["id"]]
    pool = _inputs(row)[2]
    (resolved,) = sent["resolved"]
    assert sent["asked"], "the model was never asked"
    for choice, offered in sent["asked"]:
        assert choice == shape and shape not in offered, (choice, offered)
        assert offered == [u for u in pool if u != shape], offered
    removed = [e for e in (resolved.excluded or []) if e["gate"] == "request_shape"]
    assert [e["uri"] for e in removed] == [shape]
    assert {e["reason"] for e in removed} == {"input_shape_not_a_subject"}


def _check_row(row, sup, monkeypatch):
    main = _main()
    from iagent.gateway import _project_route_decision
    ctx, result, sent = _drive(row, sup, main, monkeypatch)
    if row["id"] in DECLARED_CHANGES:
        _check_declared_change(row, sent)
        return
    # The model chose from what it was offered. A recorded class that is no longer offered is a
    # changed route, whatever happens after the choice.
    not_offered = [(c, o) for c, o in sent["asked"] if c not in o]
    assert not not_offered, f"the recorded class was not offered: {not_offered}"
    proj = _project_route_decision(_routing_mat(ctx.events))
    rec = row["recorded"]
    # Whether the name matched. The route alone cannot say: a lookup that loses the instance keeps the model's
    # class, which is the recorded subject in most rows.
    (resolved,) = sent["resolved"]
    assert (resolved.provenance or {}).get("instance_match") == rec["instance_match"]
    assert proj["about"]["uri"] == rec["subject_uri"]
    assert proj["action"]["iri"] == rec["verb_iri"]
    assert proj["route_status"] == rec["route_status"]
    assert proj["reason_code"] == rec["reason_code"]
    assert proj["fallback"] == rec["fallback"]
    assert proj["handled_by"]["engine_name"] == rec["engine"]
    if rec["fallback"]:
        assert result["disposition"] != "route"
    else:
        assert result["disposition"] == "route"
        assert sent.get("dispatched_to", "").startswith(f"http://{rec['engine']}:")


def _params():
    return [pytest.param(r, id=r["id"]) for r in ROWS]


@pytest.mark.parametrize("row", _params())
def test_the_route_is_the_one_perf_recorded(row, sup, monkeypatch):
    _check_row(row, sup, monkeypatch)


def test_the_declared_changes_are_the_rows_whose_recorded_subject_is_a_request_shape():
    """Every row whose recorded subject the request-shape rule removes is declared, and no other."""
    from agent_fleet.ontology_service import request_shapes as rs
    found = {r["id"]: r["recorded"]["subject_uri"] for r in ROWS
             if rs.is_request_shape(r["recorded"]["subject_uri"])}
    assert found == DECLARED_CHANGES


@pytest.mark.parametrize("row", [pytest.param(r, id=r["id"]) for r in ROWS if r["id"] in DECLARED_CHANGES])
def test_control_with_the_rule_off_a_declared_row_routes_as_recorded(row, sup, monkeypatch):
    """The declared change is the request-shape rule's alone: with the rule switched off in engine O,
    the row's recorded class is offered and the row routes as perf recorded it."""
    main = _main()
    monkeypatch.setattr(main, "_is_request_shape", lambda uri: False)
    monkeypatch.setattr(main, "_without_request_shapes", lambda cs: (list(cs), []))
    monkeypatch.setattr(main, "_as_request_shape_record", lambda e: e)
    monkeypatch.delitem(DECLARED_CHANGES, row["id"])
    _check_row(row, sup, monkeypatch)
