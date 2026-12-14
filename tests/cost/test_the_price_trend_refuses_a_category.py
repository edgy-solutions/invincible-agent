"""RULED 2026-12-13: the cost price trend refuses a category until a price per category exists,
and a stated condition is never silently dropped.

The verb declared `category`, ignored it, and returned the whole unit price labelled with the
category that was asked for. These tests hold both ways that could come back: the verb ignoring
the value again, and the slot leaving the signature, after which the route drops the value."""
from __future__ import annotations

import inspect
import typing

import pytest
from fastapi.testclient import TestClient

from agent_fleet.cost_agent import main as cost_main
from agent_fleet.cost_agent import measures
from agent_fleet.cost_agent import slots
from agent_fleet.cost_agent.entities import CostCategory, NotInModel

VERB = "cost_unit_price_trend"
#: The five declared values, and one no list holds: the engine refuses both the same way.
CATEGORIES = [*typing.get_args(CostCategory), "fastener"]


@pytest.fixture(scope="module")
def client():
    with TestClient(cost_main.app) as c:
        yield c


def _ask(client, params: dict) -> dict:
    r = client.post(f"/measure/{VERB}", json={"params": params})
    assert r.status_code == 200, r.text
    return r.json()


@pytest.mark.parametrize("category", CATEGORIES)
def test_the_verb_refuses_a_category_and_names_the_slot(category):
    with pytest.raises(NotInModel) as ei:
        measures.VERBS[VERB](cost_main.STATE, category=category)
    assert ei.value.slot == "category"


@pytest.mark.parametrize("category", CATEGORIES)
def test_the_route_refuses_with_a_reason_and_no_figures(client, category):
    body = _ask(client, {"category": category})
    assert body["refused"] is True and body["outcome"] == "not_in_model", body
    assert body["slot"] == "category", body
    assert "no unit price per cost category" in body["reason"], body
    # No figure, no artifact to cite, and no menu: every value on it would be refused too.
    assert not {"rows", "points", "series", "artifact_id", "available"} & set(body), body


def test_the_slot_stays_declared_so_the_route_cannot_drop_it(client):
    """A parameter the verb does not take is dropped by the route, not refused."""
    assert "category" in {d["name"] for d in slots.slots_for(VERB)}
    # Positive control: an undeclared parameter IS dropped, and the answer comes back.
    body = _ask(client, {"not_a_slot": "x"})
    assert body["refused"] is False and body["ignored_params"] == ["not_a_slot"], body


@pytest.mark.parametrize("params", [{}, {"category": None}, {"category": ""}])
def test_with_no_category_stated_every_lot_is_still_priced(client, params):
    body = _ask(client, params)
    assert body["refused"] is False, body
    assert body["category"] == "all"
    assert [p["lot"] for p in body["points"]] == list(cost_main.STATE.lot_numbers)
    assert len(body["rows"]) == len(body["points"]) > 0


def test_the_refusal_points_to_a_verb_that_answers_one_lot_by_category(client):
    """The refusal sends the person to the category breakdown. That pointer is only honest
    while such a verb exists and takes one lot, so both are checked, not just the words."""
    body = _ask(client, {"category": "material"})
    assert "category breakdown" in body["reason"], body
    assert "one lot" in body["reason"], body
    target = measures.VERBS["cost_category_breakdown"]
    assert list(inspect.signature(target).parameters) == ["state", "lot"]
