"""The declaration check: which descriptions claim question wordings, and which wordings are claimed twice.

REPORT ONLY (the architect, via Chris, 2027-01-02): "it lists descriptions that claim question
phrasings and phrases claimed twice, and fails nothing." The report is printed; see it with
`pytest -rP tests/routing/test_declared_phrasings_are_reported.py`.

The test reds only if the READER does not run, or reads nothing. That is not a content check: a
report that was never made is not a report of zero claims. The pure tests below check that each
form is recognised, and that the three choices hold, on planted text. What counts as a claim, and
the choices, are in `iagent_pure.declared_phrasings`.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
if str(_REPO / "src") not in sys.path:
    sys.path.insert(0, str(_REPO / "src"))

from iagent_pure.declared_phrasings import (  # noqa: E402
    C1, V1, V2, V3, claimed_twice, claims, class_claim, contained, markdown, verb_claim)


# ── the report, on the registrations and ontology in this tree ───────────────────────────────────

def test_the_report_is_made_and_printed(tmp_path):
    pytest.importorskip("rdflib", reason="the agent-fleet extra carries rdflib")
    out, md = tmp_path / "declared.json", tmp_path / "declared.md"
    # A child process: the reader imports every registering engine and sets the sandbox's overlay
    # variables, and neither may leak into the rest of the session.
    proc = subprocess.run(
        [sys.executable, "-I", str(_REPO / "scripts" / "declared_phrasings.py"), "--repo", str(_REPO),
         "--out", str(out), "--md", str(md)],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900,
        stdin=subprocess.DEVNULL, cwd=_REPO)
    assert proc.returncode == 0, f"the declaration reader failed:\n{proc.stderr[-4000:]}"
    report = json.loads(out.read_text(encoding="utf-8"))
    # The reader read something. This says nothing about how many claims there are.
    assert report["registrations"] > 0 and report["class_texts"] > 0, report
    print(md.read_text(encoding="utf-8"))


# ── each form, on planted text ───────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("sentence, form, phrases", [
    ("This verb OWNS the phrasings: burn rate, spend rate, or run rate.", V1,
     ["burn rate", "spend rate", "run rate"]),
    ("Use this for questions like 'what is our burn rate' and \"how fast are we spending\".", V2,
     ["what is our burn rate", "how fast are we spending"]),
    ("Answers 'what's the cost to date' for a program.", V2, ["what's the cost to date"]),
    ("Answers ONLY questions about money against plan: over budget, under budget.", V3,
     ["over budget", "under budget"]),
])
def test_each_verb_form_is_recognised(sentence, form, phrases):
    assert verb_claim(sentence) == (form, phrases)


@pytest.mark.parametrize("sentence, phrases", [
    ("Questions asking about open work orders target this class.", ["about open work orders"]),
    ("Queries naming a tail number, or an airframe, target this shape.", ["a tail number", "an airframe"]),
])
def test_the_class_form_is_recognised(sentence, phrases):
    assert class_claim(sentence) == (C1, phrases)


# ── the three choices ────────────────────────────────────────────────────────────────────────────

_FIN = "https://example.test/fin#finBurnRate"
_COST = "https://example.test/cost#costRunRate"


def test_a_phrase_two_claimants_claim_is_listed_whoever_came_first():
    """Choice 1: every claim is listed, with no baseline. A planted repeat ("burn rate") is found."""
    found = claims(
        [{"verb": _FIN, "site": "fin", "description": "OWNS the phrasings: burn rate, spend rate."},
         {"verb": _COST, "site": "cost", "description": "OWNS the phrasings: burn rate."}], [])
    assert claimed_twice(found) == {"burn rate": sorted([_FIN, _COST])}


def test_one_verb_registered_twice_claims_once():
    """The claimant is the verb, not the registration."""
    row = {"verb": _FIN, "site": "fin", "description": "OWNS the phrasings: burn rate."}
    found = claims([row, dict(row, site="fin-again")], [])
    assert [(c.claimant, c.registrations) for c in found] == [(_FIN, 2)]
    assert claimed_twice(found) == {}


def test_containment_is_listed_apart_from_claimed_twice():
    """Choice 2: a whole phrase inside another claimant's phrase is contained, not claimed twice."""
    found = claims(
        [{"verb": _FIN, "site": "fin", "description": "OWNS the phrasings: burn rate."},
         {"verb": _COST, "site": "cost", "description": "OWNS the phrasings: monthly burn rate."}], [])
    assert claimed_twice(found) == {}
    assert contained(found) == [("burn rate", _FIN, "monthly burn rate", _COST)]
    page = markdown(found)
    assert "0 phrases claimed by more than one claimant; 1 containments" in page


def test_a_one_word_phrase_is_not_contained():
    found = claims(
        [{"verb": _FIN, "site": "fin", "description": "OWNS the phrasings: burn."},
         {"verb": _COST, "site": "cost", "description": "OWNS the phrasings: burn rate."}], [])
    assert contained(found) == []


@pytest.mark.parametrize("sentence", [
    # Choice 3: sending a question to a different verb is not a claim.
    "NOT a new question about cost - that is finVarianceAnalysis.",
    "A question about money versus target is planCostCurve.",
    # Saying what a verb answers is content, not a wording.
    "Answers how fast money is going out.",
])
def test_a_send_elsewhere_or_content_sentence_is_not_a_claim(sentence):
    assert verb_claim(sentence) is None
    assert claims([{"verb": _FIN, "site": "fin", "description": sentence}], []) == []


def test_an_unread_registration_is_listed_not_failed():
    page = markdown([], unread=[{"site": "x.py:1", "reason": "not evaluable"}])
    assert "1 registrations could not be read" in page
