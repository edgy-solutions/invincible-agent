"""THE CLASS LOOKUP BEFORE THE SUBJECT CALL: off unless set, and never where the name may be a parameter.

The architect's order (via Chris, 2027-01-01): "Build it as you proposed, three separate switches,
each off and measured alone, as separate PRs. The change that lets the model's class win over the
lookup goes last, since it changes C-2's answer." This is the first: `IAGENT_ROUTING_LOOKUP_BEFORE_SUBJECT`.

With it on, `/resolve` makes no subject model call when the question names ONE thing, the lookup
places it unanimously in a class L that can be answered, and no OTHER offered class has a verb that
takes L as a required parameter (a `referent` row of `verbs_for(L)`). Every failed read asks the model.

perf's C-2 is the guard's case: the lot is a parameter of Cost Category's verb, so the model is asked.

The lookup, the served-class read, the graph and the model are doubles; `/resolve` and
`/fill_slots` are the real ones.

Run: uv run pytest tests/routing/test_the_lookup_decides_the_subject_before_the_model.py -q
"""
from __future__ import annotations

import asyncio
import json
import time

import pytest
from fastapi import HTTPException

pytest.importorskip("rdflib")

from iagent_mesh.results import MeshResult  # noqa: E402
from iagent_mesh.transport_auth import CallerIdentity  # noqa: E402

from agent_fleet.ontology_service import main as eo  # noqa: E402
from agent_fleet.ontology_service import short_reuse  # noqa: E402

FLAG, SKIP = "IAGENT_ROUTING_LOOKUP_BEFORE_SUBJECT", "IAGENT_ROUTING_SKIP_KNOWN_SLOT"
ALICE = "alice@example.com"
TOKEN = "tok-one-0123456789"
LOT, PART, CATEGORY = "http://x/Lot", "http://x/Part", "http://x/CostCategory"
QUESTION = "what did lot 4 cost"
VERB = "mesh:costOfLot"
ONE = [{"name": "lot", "type": "str", "kind": "spoken-mandatory", "referent": LOT}]
FOUND = {"instance_resolved": True, "instance_match": "exact", "instance_n": 1,
         "instance_id": "http://x/i1", "instance_label": "Lot 4", "instance_score": 1.0,
         "instance_provider": "provider_x"}


def _cls(uri):
    return {"uri": uri, "label": uri.rsplit("/", 1)[-1], "description": "d", "score": None}


def _row(input_uri, compatibility="referent"):
    return {"verb_iri": "mesh:v", "input_uri": input_uri, "output_uri": "http://x/Out",
            "compatibility": compatibility}


def _person():
    return CallerIdentity(ALICE, True, "verified", {"exp": time.time() + 86400})


class _Model:
    def __init__(self, pick, heard):
        self.pick, self.heard = pick, heard
        self.subject_calls = self.slot_calls = 0

    async def ClassifyDomainIntent(self, **kw):  # noqa: N802
        self.subject_calls += 1
        pick, heard = self.pick, self.heard

        class _R:
            resolved_uri = pick
            confidence_score = 0.8
            reasoning = "model"
            instance_identifier = heard
        return _R()

    async def FillVerbSlots(self, **kw):  # noqa: N802
        self.slot_calls += 1

        class _R:
            slots_json = json.dumps({"lot": "from the model"})
            confidence = 0.8
            reasoning = "model"
        return _R()


class _Graph:
    """`Neo4jGraph` as the helper builds it. `verbs_for` answers what the test set."""
    answer: object = MeshResult.empty()
    asked: list = []

    def __init__(self, driver=None, **kw):
        pass

    def verbs_for(self, initiator, subject, *, max_hops):
        _Graph.asked.append((initiator.subject, initiator.kind, subject, max_hops))
        if isinstance(_Graph.answer, Exception):
            raise _Graph.answer
        return _Graph.answer


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    monkeypatch.setattr(eo, "_LOOKUP_REPLIES", short_reuse.ShortStore())
    monkeypatch.setattr(eo, "_NAMED_THINGS", short_reuse.ShortStore())
    for name in (FLAG, SKIP, "IAGENT_ROUTING_SUBJECT_WITH_INTENT", "IAGENT_ROUTING_LOOKUP_REUSE_S"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture()
def ask(monkeypatch):
    """`ask(pool=..., refs=..., ...)`: the real /resolve (and /fill_slots when `slots`). Returns
    (response, the model, the names looked up)."""
    world: dict = {}

    async def _resolve_instance(identifier, *a, **kw):
        world["looked_up"].append(identifier)
        if isinstance(world["lookup"], Exception):
            raise world["lookup"]
        subject = world["lookup"]
        return subject, (dict(FOUND) if subject else {"instance_resolved": False, "instance_match": "none"})

    async def _bound(request, **kw):
        return request, None

    async def _none(request):
        return None

    async def _pool(**kw):
        return [_cls(u) for u in world["pool"]], "hybrid"

    async def _served(domains, include_referents=False):
        world["served_reads"].append(include_referents)
        return frozenset({PART, LOT, CATEGORY}) if include_referents else world["answerable"]

    async def _no_rows(*a, **kw):
        return []

    async def _answerable(uri, domains):
        return False

    async def _chains(uris, *, caller):
        return {u: [u] for u in uris}, "ok"

    monkeypatch.setattr(eo, "_resolve_instance", _resolve_instance)
    monkeypatch.setattr(eo, "_bound", _bound)
    monkeypatch.setattr(eo, "_read_class_chains", _chains)
    monkeypatch.setattr(eo, "_NEO4J_DRIVER", object())
    monkeypatch.setattr(eo, "Neo4jGraph", _Graph)
    monkeypatch.setattr(eo, "_resolve_docs_subject", _none)
    monkeypatch.setattr(eo, "execute_sparql", _no_rows)
    monkeypatch.setattr(eo, "_preempted_subject_is_unanswerable", _answerable)
    monkeypatch.setattr(eo, "class_pool_with_mode", _pool)
    monkeypatch.setattr(eo, "_served_class_uris", _served)
    monkeypatch.setattr(eo, "ENABLE_AGENTIC_AUTH", False)
    monkeypatch.setattr(eo, "_can_view_class", lambda email, uri: True)
    monkeypatch.setattr(eo, "_current_caller", _person)

    def go(*, pool=(PART,), refs=("lot 4",), lookup=LOT, pick=PART, heard="lot 4",
           takers=MeshResult.empty(), answerable=frozenset({PART, LOT, CATEGORY}), slots=False,
           user_email=ALICE):
        world.update(pool=pool, lookup=lookup, answerable=answerable, looked_up=[], served_reads=[])
        _Graph.answer, _Graph.asked = takers, []
        model = _Model(pick, heard)
        monkeypatch.setattr(eo, "b", model)

        async def run():
            eo._INBOUND_BEARER.set(TOKEN)
            got = await eo.resolve(eo.ResolveRequest(
                query=QUESTION, domain="COST", domains=["COST"], entity_refs=list(refs),
                user_email=user_email))
            if slots:
                await eo.fill_slots(eo.FillSlotsRequest(
                    query=QUESTION, verb_iri=VERB, declarations=json.dumps(ONE),
                    user_email=ALICE, acting_domains=["COST"]))
            return got
        return asyncio.run(run()), model, list(world["looked_up"])
    return go


# -- off: today's path ---------------------------------------------------------------------------

@pytest.mark.parametrize("value", [None, "", "0", "off", "maybe"])
def test_off_the_model_is_asked_and_the_override_runs_as_today(ask, monkeypatch, value):
    if value is not None:
        monkeypatch.setenv(FLAG, value)
    got, model, looked_up = ask()
    assert model.subject_calls == 1
    assert got.resolved_uri == LOT                       # step 4's override, as today
    assert got.provenance["llm_guess"] == PART
    assert looked_up == ["lot 4"]                        # one lookup: step 4's
    assert _Graph.asked == []


# -- on: the lookup decides ----------------------------------------------------------------------

def test_on_one_answerable_name_no_offered_taker_decides_with_no_model_call(ask, monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    got, model, looked_up = ask(takers=MeshResult.answered([_row("http://x/NotOffered")]))
    assert model.subject_calls == 0
    assert got.resolved_uri == LOT
    assert got.provenance["preemption_path"] == "entity_ref_pre_call"
    assert got.provenance["llm_guess"] is None
    assert got.provenance["instance_identifier"] == "lot 4"
    assert [c["uri"] for c in got.candidates] == [PART]  # the pool is carried, as at step 4
    assert looked_up == ["lot 4"]
    # Read as the person, over the route's default walk.
    assert _Graph.asked == [(ALICE, "person", LOT, 5)]


def test_on_the_decided_class_may_be_in_the_pool_and_take_itself(ask, monkeypatch):
    """A verb of the lot that takes another lot is not another class taking it."""
    monkeypatch.setenv(FLAG, "1")
    got, model, _ = ask(pool=(PART, LOT), takers=MeshResult.answered([_row(LOT)]))
    assert (got.resolved_uri, model.subject_calls) == (LOT, 0)


@pytest.mark.parametrize("compatibility", ["subject", "universal"])
def test_on_only_a_required_parameter_row_is_a_taker(ask, monkeypatch, compatibility):
    """A coverage row is the lot's own verb; a universal row takes every class."""
    monkeypatch.setenv(FLAG, "1")
    got, model, _ = ask(takers=MeshResult.answered([_row(PART, compatibility)]))
    assert (got.resolved_uri, model.subject_calls) == (LOT, 0)


# -- on: C-2, the name is a parameter of an offered class ----------------------------------------

def test_on_c2_an_offered_class_that_takes_the_lot_asks_the_model(ask, monkeypatch):
    """perf's C-2: Cost Category's verb takes the lot as its required `lot`. The model is asked, and
    step 4 then runs as today: this switch alone does not change C-2's answer."""
    monkeypatch.setenv(FLAG, "1")
    got, model, looked_up = ask(pool=(CATEGORY, PART), pick=CATEGORY,
                                takers=MeshResult.answered([_row(CATEGORY)]))
    assert model.subject_calls == 1
    assert got.resolved_uri == LOT                       # today's override, unchanged by this switch
    assert got.provenance["llm_guess"] == CATEGORY
    assert looked_up == ["lot 4", "lot 4"]               # before the call, and step 4's


# -- on: every other case asks the model ---------------------------------------------------------

OTHER = {
    "two-names": dict(refs=("lot 4", "lot 5")),
    "no-name": dict(refs=()),
    "blank-names": dict(refs=(" ", "")),
    "nothing-placed": dict(lookup=None),
    "not-answerable": dict(answerable=frozenset({PART})),
    "served-read-failed": dict(answerable=frozenset()),
    "verbs-read-failed": dict(takers=MeshResult.failed("boom")),
    "verbs-read-unreachable": dict(takers=MeshResult.unreachable("down")),
    "verbs-read-raised": dict(takers=RuntimeError("driver")),
    "no-person": dict(user_email=" "),
}


@pytest.mark.parametrize("case", sorted(OTHER))
def test_on_every_other_case_asks_the_model(ask, monkeypatch, case):
    monkeypatch.setenv(FLAG, "1")
    _, model, _ = ask(**OTHER[case])
    assert model.subject_calls == 1


def test_on_the_preemption_check_at_the_return_gives_way_to_the_model(ask, monkeypatch):
    """Every return that installs a looked-up subject makes the productivity check
    (test_post_preemption_productivity). If it says unanswerable, this path asks the model."""
    monkeypatch.setenv(FLAG, "1")
    checked = []

    async def _unanswerable(uri, domains):
        checked.append((uri, list(domains)))
        return uri == LOT          # the recall guard's question is about PART, and stays no
    monkeypatch.setattr(eo, "_preempted_subject_is_unanswerable", _unanswerable)
    got, model, _ = ask(takers=MeshResult.answered([_row("http://x/NotOffered")]))
    assert model.subject_calls == 1
    assert checked[:2] == [(PART, ["COST"]), (LOT, ["COST"])]   # the guard, then this return
    assert got.provenance.get("preemption_path") != "entity_ref_pre_call"


@pytest.mark.parametrize("value, expected", [(None, PART), ("1", LOT)])
def test_an_answer_the_switch_changes_the_model_hearing_no_identifier(ask, monkeypatch, value,
                                                                      expected):
    """Not only a saved call (rev-c, #1047). Today step 4 looks the name up only when the model
    hears an identifier; hearing none, the model's class stands. On, the name comes from intent,
    so the lookup's class wins."""
    if value is not None:
        monkeypatch.setenv(FLAG, value)
    got, model, looked_up = ask(heard=None, takers=MeshResult.answered([_row("http://x/NotOffered")]))
    assert got.resolved_uri == expected
    assert (model.subject_calls, looked_up) == ((1, []) if value is None else (0, ["lot 4"]))


def test_on_the_same_name_twice_is_one_name(ask, monkeypatch):
    """Intent may hear one name twice; `_remember_named_thing` counts it once too."""
    monkeypatch.setenv(FLAG, "1")
    _, model, _ = ask(refs=("lot 4", " Lot 4 "))
    assert model.subject_calls == 0


def test_on_a_lookup_that_raises_asks_the_model(ask, monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    with pytest.raises(RuntimeError):   # step 4 meets the same failure and reports it, as today
        ask(lookup=RuntimeError("provider"))


def test_on_an_authorizer_outage_is_a_503_before_any_model_call(ask, monkeypatch):
    monkeypatch.setenv(FLAG, "1")
    with pytest.raises(HTTPException) as err:
        ask(lookup=HTTPException(status_code=503, detail="authorizer"))
    assert err.value.status_code == 503


def test_on_an_empty_recall_is_step_1_6s_and_the_name_is_asked_about_once(ask, monkeypatch):
    """Step 1.6 answers first when recall finds nothing; this step does not ask again."""
    monkeypatch.setenv(FLAG, "1")
    got, model, looked_up = ask(pool=())
    assert got.provenance["preemption_path"] == "class_recall_empty_fallback"
    assert (model.subject_calls, looked_up, _Graph.asked) == (0, ["lot 4"], [])


# -- the name is kept for the slots --------------------------------------------------------------

def test_on_with_the_slot_switch_the_decided_name_fills_the_one_slot(ask, monkeypatch):
    """The third switch, already built (12-03): the name the lookup decided is kept, so the verb's
    one slot is filled without the slots call. Each switch still counts alone."""
    monkeypatch.setenv(FLAG, "1")
    _, model, _ = ask(slots=True)
    assert (model.subject_calls, model.slot_calls) == (0, 1)
    monkeypatch.setenv(SKIP, "1")
    _, model, _ = ask(slots=True)
    assert (model.subject_calls, model.slot_calls) == (0, 0)


def test_the_chart_declares_the_switch_off():
    from pathlib import Path
    import re
    chart = Path(__file__).resolve().parents[2] / "helm" / "invincible-agent"
    assert re.search(rf"^\s*#\s*{FLAG}:", (chart / "values.yaml").read_text(encoding="utf-8"), re.M)
    setting = [p.name for p in sorted(chart.glob("values*.yaml")) + sorted((chart / "templates").glob("*"))
               if re.search(rf"^\s*{FLAG}\s*:", p.read_text(encoding="utf-8"), re.M)]
    assert setting == []
