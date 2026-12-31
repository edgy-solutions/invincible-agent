"""A blank domain name matches nothing in the graph reader. Only a caller that gives no scope reads
every domain (saf, 2026-12-25).

Held to the two reads that take a domain, `classes_with_a_verb` and `operable_subjects`. The blank
cases assert that the store was not asked, not only that nothing came back.
"""
from __future__ import annotations

import pytest
from iagent_mesh.interfaces import DelegateIdentityRefused, Initiator

from agent_fleet.utils.mesh_graph import Neo4jGraph

PERSON = Initiator(subject="alice@example.com", kind="person")
BLANK = ["", " ", "\t\n", "\u00a0"]


class _Store:
    """A driver that records each statement's parameters and always has one row."""

    def __init__(self):
        self.asked = []

    def session(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return False

    def run(self, _cypher, **params):
        self.asked.append(params)
        return [{"uri": "idp:Table", "label": "Table"}]


@pytest.fixture
def graph():
    store, said = _Store(), []
    g = Neo4jGraph(driver=store, report=said.append)
    g.store, g.said = store, said
    return g


@pytest.mark.parametrize("name", BLANK, ids=repr)
def test_operable_subjects_in_a_blank_domain_are_none(graph, name):
    assert graph.operable_subjects(PERSON, name).outcome == "empty"
    assert graph.store.asked == []
    assert graph.said == ["operable_subjects: not read, reason=blank_domains"]


@pytest.mark.parametrize("names", [*([n] for n in BLANK), BLANK, ("", " "), [None], [None, ""]], ids=repr)
def test_classes_with_a_verb_in_only_blank_domains_are_none(graph, names):
    assert graph.classes_with_a_verb(PERSON, names).outcome == "empty"
    assert graph.store.asked == []
    assert graph.said == ["classes_with_a_verb: not read, reason=blank_domains"]



@pytest.mark.parametrize("names", [*([n] for n in BLANK), BLANK, ("", " "), [None], [None, ""]], ids=repr)
def test_the_explain_read_in_only_blank_domains_is_none(graph, names):
    """The second read of an explain-worded question holds the rule by itself (rev-c and saf,
    #1014): a list of only blank domains is never read as "no domains asked", which the universal
    leg's `size($domains) = 0` arm would pass."""
    assert graph.classes_with_a_verb_for_explain(PERSON, names).outcome == "empty"
    assert graph.store.asked == []
    assert graph.said == ["classes_with_a_verb_for_explain: not read, reason=blank_domains"]

def test_control_no_domain_is_every_domain(graph):
    assert graph.operable_subjects(PERSON, None).outcome == "answered"
    assert [p["domain"] for p in graph.store.asked] == [None]


@pytest.mark.parametrize("names", [None, [], ()], ids=repr)
def test_control_no_list_is_every_domain(graph, names):
    assert graph.classes_with_a_verb(PERSON, names).outcome == "answered"
    assert [p["domains"] for p in graph.store.asked] == [[]]


def test_control_a_named_domain_is_read_as_it_was_sent(graph):
    graph.operable_subjects(PERSON, "FINANCE")
    graph.classes_with_a_verb(PERSON, ["finance", "PLANNING"])
    assert graph.store.asked[0]["domain"] == "FINANCE"
    assert graph.store.asked[1]["domains"] == ["FINANCE", "PLANNING"]
    assert graph.said == []


@pytest.mark.parametrize("names", [["", "finance"], ["finance", "  "], [None, "finance"]], ids=repr)
def test_a_blank_name_beside_a_real_one_takes_nothing_and_adds_nothing(graph, names):
    assert graph.classes_with_a_verb(PERSON, names).outcome == "answered"
    assert graph.store.asked[0]["domains"] == ["FINANCE"]


def test_a_refused_caller_is_refused_before_the_blank_name_is_looked_at(graph):
    delegate = Initiator(subject="svc:x", kind="delegate", on_behalf_of="alice@example.com")
    with pytest.raises(DelegateIdentityRefused):
        graph.operable_subjects(delegate, "")
    with pytest.raises(DelegateIdentityRefused):
        graph.classes_with_a_verb(delegate, [""])
    assert graph.store.asked == [] and graph.said == []
