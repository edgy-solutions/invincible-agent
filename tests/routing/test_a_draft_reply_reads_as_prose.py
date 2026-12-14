"""A draft-shaped reply reads as prose, not as a JSON fence.

THE CAUSE: engine E can answer with BAML `AuthoringResponse`
(`{"draft_content": "<markdown>", "missing_info_flags": [...]}`). That has none of the envelope
keys, so presentation's flat-reply branch fenced the whole dict and the user saw raw JSON
(B2/B3 on 0.4.100). `_draft_reply_markdown` now renders it as prose.

WHAT EACH CASE PROVES:
- B2-shaped: the draft appears verbatim, flags become a `### Missing information` bullet list,
  no fence, no key names leak, not the placeholder.
- no flags: draft only, no heading.
- empty draft: falls back to the fenced JSON (never silence).
- control, envelope wins: `summary` + `draft_content` composes exactly as on master.
- control, flat measure: a reply with no draft is still fenced JSON.
"""
import json

import pytest

# Importing the supervisor first is what makes `baml_client` importable here, exactly as in
# tests/routing/test_no_empty_answers.py (whose C3 join loads presentation the same way).
from src.iagent.defs import dynamic_supervisor as _ds  # noqa: F401


def _presentation():
    return pytest.importorskip("agent_fleet.presentation_agent.main")


def _md(er):
    pm = _presentation()
    raw = [{"persona": "p", "sub_query": "q?", "predicate_verb_iri": "v",
            "route_status": "matched", "expert_response": er}]
    return pm._render_document_deterministic(raw, "p", None)["components"][0]["markdown_content"]


DRAFT = "## Receiver-transmitter\n\nThe manual holds no removal procedure for this unit."


def test_b2_shaped_draft_reads_as_prose_with_flags_listed():
    md = _md({"draft_content": DRAFT,
              "missing_info_flags": ["removal procedure", "torque values"]})
    assert DRAFT in md
    assert "```" not in md
    assert "### Missing information" in md
    assert "- removal procedure" in md and "- torque values" in md
    assert "draft_content" not in md and "missing_info_flags" not in md
    assert md != "No content available."


def test_no_flags_means_no_heading():
    md = _md({"draft_content": DRAFT, "missing_info_flags": []})
    assert md == DRAFT
    assert "Missing information" not in md and "```" not in md


def test_empty_draft_falls_back_to_the_fenced_json():
    er = {"draft_content": "   ", "missing_info_flags": ["x"]}
    md = _md(er)
    assert md == "```json\n" + json.dumps(er, indent=2, default=str) + "\n```"


def test_control_envelope_wins_over_a_draft():
    assert _md({"summary": "Three NCRs.", "draft_content": "x"}) == "Three NCRs."


def test_control_flat_measure_is_still_fenced_json():
    er = {"risk": "high", "score": 3}
    assert _md(er) == "```json\n" + json.dumps(er, indent=2, default=str) + "\n```"
