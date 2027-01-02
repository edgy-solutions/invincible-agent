"""THE GIVE-WAY: the model's class wins over the lookup's only when the chosen verb is registered on it.

Ruled (the architect, via Chris, 2027-01-01): "PR 3, ruled: the model's class wins over the lookup
only when the chosen verb is registered on that class. F-4 must come out unchanged. Folding the
slot change into PR 3 is accepted." The switch is `IAGENT_ROUTING_MODEL_CLASS_FOR_ITS_VERB`, off.

When engine O's lookup places the question's one name in a class L, `/resolve` answers L and
records the subject model call's class M as `provenance.llm_guess`. The verb V is then chosen with
L as the subject. With the switch on, the subject becomes M when V's record in the compatibility
walk is registered on M and reaches L through a slot (`compatibility == "referent"`); otherwise L
stands. A "subject" or "universal" record already accepts L, so a named Dashboard does not move to
Dataset (rev-c on #1051). The rows are perf's saved thirty, by shape:

* C-2: L Production Lot, M Cost Category, V registered on Cost Category -> M (fixed);
* F-2: L Program, M PMB, V registered on PMB -> M (still accepted);
* F-4: L Program, M PMB, V registered on Program -> L (unchanged).

THE SLOT HALF. V's parameter of class L takes the named thing. `/resolve` kept it when the lookup
placed it, so `/fill_slots` fills that one slot with no model call under the existing
`IAGENT_ROUTING_SKIP_KNOWN_SLOT`, with M as the routed subject. That is the follow-on folded in:
it needs no line of its own, and the last tests here pin it on the real `/resolve` and
`/fill_slots`.

Run: uv run pytest tests/routing/test_the_models_class_wins_for_its_own_verb.py -q
"""
from __future__ import annotations

import asyncio
import ast
import json
import re
import sys
from pathlib import Path

import pytest

_SRC = Path(__file__).resolve().parents[2] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from iagent.defs import dynamic_supervisor as ds  # noqa: E402

FLAG = "IAGENT_ROUTING_MODEL_CLASS_FOR_ITS_VERB"
LOT, CATEGORY = "http://x/ProductionLot", "http://x/CostCategory"
PROGRAM, PMB, OTHER = "http://x/Program", "http://x/PMB", "http://x/Other"
DOMAINS = ["PRODUCTION_COST"]


class _Log:
    def __init__(self):
        self.lines = []

    def info(self, msg, *a, **k):
        self.lines.append(msg % a if a else msg)

    def warning(self, msg, *a, **k):
        self.lines.append(msg % a if a else msg)

    def error(self, *a, **k):
        pass


class _Ctx:
    def __init__(self):
        self.log = _Log()
        self.events = []

    def log_event(self, ev):
        self.events.append(ev)


class _Resp:
    status_code = 200

    def __init__(self, body):
        self._b = body

    def raise_for_status(self):
        pass

    def json(self):
        return self._b


def _row(verb, input_uri, compatibility):
    return {"verb_iri": verb, "verb_local": verb.rsplit(":", 1)[-1], "input_uri": input_uri,
            "compatibility": compatibility, "required_args": [], "domains": DOMAINS,
            "endpoint_url": "http://engine-cost.example.svc/x", "owner_persona": "PRODUCTION_COST"}


def _route(monkeypatch, *, lookup, model, verb, rows, instance="urn:lot:4", prov_extra=None):
    """The real `_classify_route`: /resolve answers `lookup`, recording `model` as the model's
    class ("" = no model class recorded); the walk returns `rows`; the classifier picks `verb`."""
    def post(url, json=None, **kw):
        if url.endswith("/resolve"):
            prov = {"instance_resolved": bool(instance), "instance_id": instance,
                    "instance_identifier": "lot 4", "instance_match": "exact"}
            if model is not None:
                prov["llm_guess"] = model
            prov.update(prov_extra or {})
            return _Resp({"resolved_uri": lookup, "confidence_score": 0.9, "reasoning": "r",
                          "provenance": prov})
        assert url.endswith("/classify_predicate"), url
        return _Resp({"resolved_verb_iri": verb, "confidence_score": 0.9, "reasoning": "r",
                      "predicate": None, "candidate_verb_iris": [r["verb_iri"] for r in rows],
                      "classify_called": True})

    monkeypatch.setattr(ds.requests, "post", post)
    monkeypatch.setattr(ds, "_caller_token_for", lambda *_a, **_k: "")
    monkeypatch.setattr(ds, "_find_compatible_verbs", lambda *_a, **_k: ([dict(r) for r in rows], None))
    ctx = _Ctx()
    status, predicate, tel = ds._classify_route(ctx, "what are the cost categories on lot 4",
                                                DOMAINS, "PRODUCTION_COST")
    return status, predicate, tel, ctx


C2 = dict(lookup=LOT, model=CATEGORY, verb="cost:costCategoryBreakdown",
          rows=[_row("cost:costCategoryBreakdown", CATEGORY, "referent"),
                _row("cost:lotCost", LOT, "subject")])
F2 = dict(lookup=PROGRAM, model=PMB, verb="fin:finPerformanceIndices",
          rows=[_row("fin:finPerformanceIndices", PMB, "referent"),
                _row("fin:finVarianceAnalysis", PROGRAM, "subject")])
F4 = dict(lookup=PROGRAM, model=PMB, verb="fin:finVarianceAnalysis",
          rows=[_row("fin:finPerformanceIndices", PMB, "referent"),
                _row("fin:finVarianceAnalysis", PROGRAM, "subject")])


@pytest.fixture(autouse=True)
def _off(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)


# -- off: today's route ---------------------------------------------------------------------------

@pytest.mark.parametrize("value", [None, "", "0", "off", "maybe"])
@pytest.mark.parametrize("row", [C2, F2, F4], ids=["C-2", "F-2", "F-4"])
def test_off_the_lookups_class_is_the_subject_as_today(monkeypatch, value, row):
    if value is not None:
        monkeypatch.setenv(FLAG, value)
    status, predicate, tel, _ = _route(monkeypatch, **row)
    assert status == ds._ROUTING_MATCHED and predicate["verb_iri"] == row["verb"]
    assert tel["subject_uri"] == row["lookup"]
    assert tel["subject_gave_way_from"] == ""


# -- on: perf's three rows ------------------------------------------------------------------------

def test_on_c2_the_verb_is_registered_on_the_models_class_so_it_is_the_subject(monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    _, predicate, tel, ctx = _route(monkeypatch, **C2)
    assert tel["subject_uri"] == CATEGORY
    assert tel["subject_gave_way_from"] == LOT
    assert any(line.startswith("subject_gave_way ") for line in ctx.log.lines)


def test_on_f2_moves_too(monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    _, _, tel, _ = _route(monkeypatch, **F2)
    assert (tel["subject_uri"], tel["subject_gave_way_from"]) == (PMB, PROGRAM)


def test_on_f4_the_verb_is_registered_on_the_lookups_class_so_f4_is_unchanged(monkeypatch):
    """The ruling's own bar: "F-4 must come out unchanged"."""
    monkeypatch.setenv(FLAG, "1")
    _, predicate, tel, _ = _route(monkeypatch, **F4)
    assert tel["subject_uri"] == PROGRAM
    assert tel["subject_gave_way_from"] == ""


# -- on: every other case leaves L ------------------------------------------------------------------

_V = "cost:v"
OTHERS = {
    # the verb is registered on neither class
    "a_third_class": dict(lookup=LOT, model=CATEGORY, verb=_V, rows=[_row(_V, OTHER, "referent")]),
    # no model class recorded: the lookup decided before the model (#1047's path), or no name
    "no_model_class": dict(lookup=LOT, model=None, verb=_V, rows=[_row(_V, CATEGORY, "referent")]),
    "blank_model_class": dict(lookup=LOT, model="", verb=_V, rows=[_row(_V, CATEGORY, "referent")]),
    # the model's class stood: nothing was replaced
    "the_model_class_stood": dict(lookup=CATEGORY, model=CATEGORY, verb=_V,
                                  rows=[_row(_V, CATEGORY, "subject")]),
    # no verb was chosen
    "no_verb": dict(lookup=LOT, model=CATEGORY, verb="UNKNOWN", rows=[_row(_V, CATEGORY, "referent")]),
    # the verb is registered on the model's class, but that record already accepts L
    "a_subject_record_on_the_models_class": dict(lookup=LOT, model=CATEGORY, verb=_V,
                                                 rows=[_row(_V, CATEGORY, "subject")]),
    "a_universal_record_on_the_models_class": dict(lookup=LOT, model=CATEGORY, verb=_V,
                                                   rows=[_row(_V, CATEGORY, "universal")]),
    "a_record_with_no_compatibility": dict(lookup=LOT, model=CATEGORY, verb=_V,
                                           rows=[_row(_V, CATEGORY, None)]),
}


@pytest.mark.parametrize("case", sorted(OTHERS))
def test_on_every_other_case_leaves_the_subject(monkeypatch, case):
    monkeypatch.setenv(FLAG, "1")
    row = OTHERS[case]
    _, _, tel, _ = _route(monkeypatch, **row)
    assert tel["subject_uri"] == row["lookup"], case
    assert tel["subject_gave_way_from"] == "", case


# -- on: a named table or dashboard keeps its class (rev-c on #1051) --------------------------------

_IDP = "http://invincible-agent/idp#"


@pytest.mark.parametrize("named, hint", [("Dashboard", "DASHBOARD"), ("Table", "DATASET")])
def test_on_a_named_table_or_dashboard_keeps_its_class_and_engine_as_hint(monkeypatch, named, hint):
    """The catalog verbs are registered on Dataset, a parent of Table and Dashboard, so their
    records for a named Table or Dashboard are "subject" records. The model may say Dataset. With
    the switch on, the subject stays the lookup's class, and Engine A's search hint, which it builds
    from that class, is the one it gets with the switch off."""
    from agent_fleet.restate_analyst.entity_type_mapping import recommended_entity_type

    verb = "mesh:whoOwnsThis"
    case = dict(lookup=_IDP + named, model=_IDP + "Dataset", verb=verb,
                rows=[_row(verb, _IDP + "Dataset", "subject")], instance="urn:li:dataset:x")
    _, off_pred, off_tel, _ = _route(monkeypatch, **case)
    monkeypatch.setenv(FLAG, "1")
    _, on_pred, on_tel, _ = _route(monkeypatch, **case)
    assert on_pred == off_pred
    assert on_tel["subject_uri"] == off_tel["subject_uri"] == _IDP + named
    assert on_tel["subject_gave_way_from"] == ""
    assert recommended_entity_type(on_tel["subject_uri"]) == hint
    assert recommended_entity_type(_IDP + "Dataset") is None, "CONTROL: the parent has no hint"


def test_on_a_verb_on_both_classes_is_decided_by_its_chosen_record(monkeypatch):
    """One verb, two records: on L as the subject (first, the one chosen) and on M through a slot.
    The chosen record decides, so L stands. (Engine O's dedupe keeps the subject record of a verb
    reached both ways at one endpoint; this pins the supervisor's own rule, whatever it is sent.)"""
    monkeypatch.setenv(FLAG, "1")
    rows = [_row(_V, LOT, "subject"), _row(_V, CATEGORY, "referent")]
    _, _, tel, _ = _route(monkeypatch, lookup=LOT, model=CATEGORY, verb=_V, rows=rows)
    assert (tel["subject_uri"], tel["subject_gave_way_from"]) == (LOT, "")
    # CONTROL: with the slot record first, the same verb moves.
    _, _, tel, _ = _route(monkeypatch, lookup=LOT, model=CATEGORY, verb=_V, rows=rows[::-1])
    assert (tel["subject_uri"], tel["subject_gave_way_from"]) == (CATEGORY, LOT)


# -- on: a name the lookup did not place in the asker's domains moves nothing (saf on #1051) --------

@pytest.mark.parametrize("reason", ["domain_scope_excluded", "instance_not_found"])
def test_on_a_name_known_only_elsewhere_or_nowhere_routes_as_with_the_switch_off(monkeypatch, reason):
    """The give-way acts only when the lookup replaced the model's class in the asker's own domains.
    A name known only in another domain, or by nobody, ends as `resolved_uri` UNKNOWN with engine O's
    reason, and the model's class is still recorded. The subject and the route are the same with
    the switch on and off."""
    case = dict(lookup="UNKNOWN", model=CATEGORY, verb=_V, rows=[_row(_V, CATEGORY, "referent")],
                instance="", prov_extra={"abstention_reason": reason})
    off = _route(monkeypatch, **case)[:3]
    monkeypatch.setenv(FLAG, "1")
    on = _route(monkeypatch, **case)[:3]
    assert on == off
    status, predicate, tel = on
    assert (status, predicate) == (ds._ROUTING_NO_MATCH, None)
    assert tel["fallback_reason"] == reason
    assert tel.get("subject_gave_way_from", "") == ""


def test_on_the_dispatch_is_the_same_verb_at_the_same_place_with_the_same_named_thing(monkeypatch):
    """Only the subject class moves. The verb, its endpoint, its declarations and the instance the
    question named are what the route carried with the switch off."""
    _, off_pred, off_tel, _ = _route(monkeypatch, **C2)
    monkeypatch.setenv(FLAG, "1")
    _, on_pred, on_tel, _ = _route(monkeypatch, **C2)
    assert on_pred == off_pred
    for key in ("verb_iri", "subject_instance_id", "subject_instance_label", "compatible_verbs",
                "subject_extracted_identifier", "subject_instance_match"):
        assert on_tel[key] == off_tel[key], key
    assert on_tel["subject_instance_id"] == "urn:lot:4"


def _reads_model_class(node):
    return any(isinstance(m, ast.Name) and m.id == "model_class" for m in ast.walk(node))


def test_the_model_class_is_read_only_inside_the_give_way():
    """`model_class` decides nothing but the give-way: every condition that reads it is the
    give-way's own `if`, which reads the switch, or sits inside that `if`."""
    tree = ast.parse(Path(ds.__file__).read_text(encoding="utf-8"))
    conds = [n for n in ast.walk(tree) if isinstance(n, (ast.If, ast.While, ast.IfExp))]
    outer = [n for n in conds if isinstance(n, ast.If) and _reads_model_class(n.test)
             and "GIVE_WAY_FLAG" in ast.unparse(n.test)]
    assert len(outer) == 1
    inside = {id(m) for m in ast.walk(outer[0])}
    stray = [n.lineno for n in conds if _reads_model_class(n.test) and id(n) not in inside]
    assert stray == []


def test_the_chart_declares_the_switch_off():
    chart = Path(__file__).resolve().parents[2] / "helm" / "invincible-agent"
    assert re.search(rf"^\s*#\s*{FLAG}:", (chart / "values.yaml").read_text(encoding="utf-8"), re.M)
    setting = [p.name for p in sorted(chart.glob("values*.yaml")) + sorted((chart / "templates").glob("*"))
               if re.search(rf"^\s*{FLAG}\s*:", p.read_text(encoding="utf-8"), re.M)]
    assert setting == []


# -- the slot half, on engine O's real /resolve and /fill_slots --------------------------------------

pytest.importorskip("rdflib")

from agent_fleet.ontology_service import main as eo  # noqa: E402
from tests.routing.test_the_lookup_decides_the_subject_before_the_model import (  # noqa: E402,F401
    ALICE, CATEGORY as EO_CATEGORY, LOT as EO_LOT, ONE, QUESTION, SKIP, TOKEN, VERB, ask, clock,
)


def _fill(subject_uri):
    async def run():
        eo._INBOUND_BEARER.set(TOKEN)
        return await eo.fill_slots(eo.FillSlotsRequest(
            query=QUESTION, verb_iri=VERB, declarations=json.dumps(ONE), user_email=ALICE,
            acting_domains=["COST"], subject_uri=subject_uri))
    return asyncio.run(run())


@pytest.mark.parametrize("skip", [False, True])
def test_after_the_give_way_the_named_thing_fills_the_verbs_lot_slot(ask, monkeypatch, skip):
    """The lookup overrode the model's Cost Category with the lot's class, as today, and kept the
    name. The supervisor then gives way, so `/fill_slots` is asked with Cost Category as the
    subject: the verb's one slot, of the lot's class, is filled with no slots model call when the
    slot switch is on, and by the model when it is off."""
    if skip:
        monkeypatch.setenv(SKIP, "1")
    got, model, _ = ask(pool=(EO_CATEGORY,), pick=EO_CATEGORY)
    assert (got.resolved_uri, got.provenance["llm_guess"]) == (EO_LOT, EO_CATEGORY)
    _fill(EO_CATEGORY)
    assert model.slot_calls == (0 if skip else 1)
