"""Engine E's formatter puts the raw data's warnings into safety_warnings, and never says "None".

MEASURED on 0.4.102 (perf's B1): the answer listed "disconnect power" from the manual text, then
a model-written "Safety Warnings: None identified", with `safety_warnings` empty. No code renders
that label; the formatter (FormatGraphResponse in contracts.baml) wrote it, and its prompt said
nothing about where a warning in the raw data goes.

The rule sealed here is the prompt's rule 7. This file holds only what text can hold: the rule is
in the source, it names the field the persona responses carry, and the field it names exists on
those responses. Whether the model obeys it is measured in three stages after the take, never
here. The generated mirror is held to the source by tests/test_baml_mirror_is_current.py.

Control: the reader finds rules 1 to 6 of the same prompt, so a reader that matched nothing
cannot pass.
"""
from __future__ import annotations

import re
from pathlib import Path

_SRC = Path(__file__).resolve().parents[2] / "baml_shared" / "baml_src" / "contracts.baml"


def _block(head: str) -> str:
    """The text from `head` up to the matching closing brace at column 0."""
    text = _SRC.read_text(encoding="utf-8")
    start = text.index(head)
    end = text.index("\n}\n", start)
    return text[start:end]


def _rules(prompt: str) -> dict[int, str]:
    return {int(n): body for n, body in re.findall(r"^\s{4}(\d)\. ([A-Z][A-Z ]+:.*)$", prompt, re.M)}


def test_the_formatter_has_the_warnings_rule():
    rule = _rules(_block("function FormatGraphResponse("))[7]
    assert "WARNING, CAUTION or NOTE" in rule and "safety_warnings" in rule, rule
    assert '"None"' in rule and "MUST NOT write that there are none" in rule, rule
    assert "Rule 2 still holds" in rule, "the rule must keep the no-invention rule in force"


def test_the_field_the_rule_names_is_on_the_persona_responses():
    union = re.search(r"^\s+data (.+)$", _block("class GraphExpertResponse {"), re.M).group(1)
    members = [m.strip() for m in union.split("|")]
    carrying = [m for m in members if re.search(r"^\s+safety_warnings string\[\]$", _block(f"class {m} {{"), re.M)]
    assert "MechanicResponse" in carrying, carrying


def test_control_the_reader_finds_the_prompts_other_rules():
    rules = _rules(_block("function FormatGraphResponse("))
    assert {1, 2, 3, 4, 5, 6} <= set(rules), sorted(rules)
