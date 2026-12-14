"""The twenty maintenance and manufacturing questions are well formed.

These checks read files only. Nothing is routed and no model is called: whether
each question routes as expected is the harness's job, on a budgeted run. What
is checked here is that every expectation names something that exists:
- the action each route row expects is one an engine actually registers for
  that subject;
- the asking person holds the row's cell;
- every row has the baseline's shape and vocabulary, so the harness can score it.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SETS = ROOT / "tests/eval/question_sets"
ROWS = yaml.safe_load((SETS / "maintenance_manufacturing.yaml").read_text(encoding="utf-8"))
BASELINE = yaml.safe_load((SETS / "baseline-563.yaml").read_text(encoding="utf-8"))
ENGINES = ("agent_fleet/weaviate_expert/main.py", "agent_fleet/neo4j_expert/main.py")
DOMAINS = {"MAINTENANCE", "MANUFACTURING"}


def _registered() -> set[tuple[str, str]]:
    """(verb, subject class) for every registration call in engines W and E."""
    pairs = set()
    for engine in ENGINES:
        text = (ROOT / engine).read_text(encoding="utf-8")
        for call in text.split("register_engine_to_mesh(")[1:]:
            verb = re.search(r'\bverb="([^"]+)"', call)
            subject = re.search(r'\binput_uri="([^"]+)"', call)
            if verb and subject:
                pairs.add((verb.group(1), subject.group(1)))
    return pairs


def _cells_of(persona: str) -> set[str]:
    text = (ROOT / "policy/groups.yaml").read_text(encoding="utf-8")
    return set(re.findall(r"\{persona: %s, domain: (\w+)\}" % re.escape(persona), text))


REGISTERED = _registered()
ROUTE = [r for r in ROWS if r["kind"] == "route"]
SNR = [r for r in ROWS if r["kind"] == "should_not_route"]


def test_the_set_is_mm_01_to_mm_20():
    assert [r["id"] for r in ROWS] == [f"mm-{i:02d}" for i in range(1, 21)]
    assert all(r["r2b_id"] == r["id"] for r in ROWS)


def test_the_registrations_were_read():
    # Without this a broken reader would make every route row fail the same way,
    # or, worse, an empty set would pass a test written the other way round.
    verbs = {v for v, _ in REGISTERED}
    assert verbs >= {"mesh:retrieveKnowledge", "mesh:queryKnowledgeGraph"}
    assert len(REGISTERED) >= 8


def test_some_rows_should_not_route_for_each_reason():
    assert len(ROUTE) == 14 and len(SNR) == 6
    assert {r["snr_reason"] for r in SNR} == {"ambiguous", "no_verb", "out_of_domain"}


@pytest.mark.parametrize("row", ROWS, ids=lambda r: r["id"])
def test_every_row_has_the_baselines_shape(row):
    assert set(row) == set(BASELINE[0])
    assert set(row["expect"]) == set(BASELINE[0]["expect"])
    assert row["phrasing"] in {b["phrasing"] for b in BASELINE}
    assert row["tier"] in {b["tier"] for b in BASELINE}


@pytest.mark.parametrize("row", ROWS, ids=lambda r: r["id"])
def test_every_row_asks_one_domain_the_person_holds(row):
    (domain,) = row["domains"]
    assert domain in DOMAINS
    assert row["expect"]["cell"] == [row["persona"], domain]
    assert domain in _cells_of(row["persona"])


@pytest.mark.parametrize("row", ROUTE, ids=lambda r: r["id"])
def test_every_expected_action_is_registered_for_its_subject(row):
    e = row["expect"]
    assert row["snr_reason"] is None
    assert (e["verb_iri"], e["subject_uri"]) in REGISTERED
    assert e["slots"] == {}  # neither verb declares a slot


@pytest.mark.parametrize("row", SNR, ids=lambda r: r["id"])
def test_a_row_that_should_not_route_expects_nothing(row):
    e = row["expect"]
    assert (e["verb_iri"], e["subject_uri"], e["slots"]) == (None, None, {})
    assert row["group"] == "should_not_route"


def test_no_question_repeats_the_baseline():
    seen = {b["question"].casefold().strip() for b in BASELINE}
    assert not [r["id"] for r in ROWS if r["question"].casefold().strip() in seen]
