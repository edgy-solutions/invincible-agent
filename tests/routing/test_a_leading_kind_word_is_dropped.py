"""A candidate's own kind word is dropped from the identifier at either end.

MEASURED 2026-12-02: "cost categories for production lot 9" routed on 0.4.93 and fell back on
0.4.94 (#506 dropped the kind word only when it trailed). English puts the kind word first.
"""
from __future__ import annotations

import pytest

from agent_fleet.ontology_service.instance_resolution import (
    InstanceCandidate,
    decide,
    passes_candidate_specificity,
    specificity_refusal,
)


def _lot():
    return InstanceCandidate(instance_id="9", class_uri="http://invincible-agent/cost#ProductionLot",
                             label="Lot 9", score=0.95, provider="engine-cost")


def _ca():
    return InstanceCandidate(instance_id="1.1", class_uri="http://invincible-agent/fin#ControlAccount",
                             label="Systems Engineering", score=0.95, provider="engine-fin")


def _wp():
    return InstanceCandidate(instance_id="WP-1101", class_uri="http://invincible-agent/fin#WorkPackage",
                             label="Requirements Baseline", score=0.95, provider="engine-fin")


@pytest.mark.parametrize("ident", ["production lot 9", "Production Lot 9"])
def test_a_leading_kind_word_passes(ident):
    assert passes_candidate_specificity(ident, _lot())
    assert specificity_refusal(ident, _lot()) == ""


def test_a_leading_kind_word_resolves_through_decide():
    d = decide([_lot()], identifier="production lot 9", exact_threshold=0.95,
               min_score=0.5, class_chains=None)
    assert d.subject_uri is not None
    assert d.provenance["instance_match"] != "not_specific"


@pytest.mark.parametrize("ident", ["lot 9", "9"])
def test_the_old_forms_still_pass(ident):
    assert passes_candidate_specificity(ident, _lot())


def test_a_bare_kind_word_is_refused():
    assert not passes_candidate_specificity("production lot", _lot())


def test_the_wrong_number_never_passes():
    assert not passes_candidate_specificity("production lot 8", _lot())


def test_a_leading_word_that_is_not_the_own_kind_is_refused():
    c = InstanceCandidate(instance_id="urn:x:readiness", class_uri="http://invincible-agent/x#Metric",
                          label="Readiness", score=0.95, provider="engine-x")
    assert not passes_candidate_specificity("fleet readiness", c)


def test_only_the_candidates_own_kind_is_dropped():
    assert not passes_candidate_specificity("control account 9", _lot())


@pytest.mark.parametrize("ident", ["control account 1.1", "1.1"])
def test_control_account_passes(ident):
    assert passes_candidate_specificity(ident, _ca())


def test_work_package_passes():
    assert passes_candidate_specificity("work package WP-1101", _wp())


def test_control_account_alone_is_refused():
    assert not passes_candidate_specificity("control account", _ca())


def _pl_alpha():
    # A LABEL THAT STARTS WITH ITS OWN KIND: the case that tells the chosen rule (drop the
    # leading kind on the IDENTIFIER side only) from the rejected one (drop it on the candidate
    # side too). Review of #638, measured on f06e4b89: with the candidate-side drop, "alpha"
    # passed and every other case here still did.
    return InstanceCandidate(instance_id="PL-A", class_uri="http://invincible-agent/cost#ProductionLot",
                             label="Production Lot Alpha", score=0.95, provider="engine-cost")


def test_the_kind_word_is_not_dropped_from_the_candidate():
    # RULED 2026-12-03 (a whole word of a label names a lone visible thing): the per-candidate
    # gate still refuses "alpha", as it must (it sees one candidate and cannot know the thing
    # is alone). The unique-word step in `decide` is what admits it; see
    # test_one_word_of_a_label_names_a_lone_thing.py.
    assert not passes_candidate_specificity("alpha", _pl_alpha())


@pytest.mark.parametrize("ident", ["production lot alpha", "PL-A"])
def test_the_whole_label_and_the_id_still_pass(ident):
    assert passes_candidate_specificity(ident, _pl_alpha())
