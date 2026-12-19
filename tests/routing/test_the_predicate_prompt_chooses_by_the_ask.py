"""The predicate prompt tells the model to choose by what the question asks for, not by class.

Architect, via Chris, 2026-12-17, fix 6 of the confusion fixes: replace the GUIDANCE sentence
"The subject is a STRONG signal … substrate fit is" and the task's "best operates on a subject
of that class" with "Every listed predicate accepts this subject; choose by what the question
asks for, and choose UNKNOWN when it asks for nothing a predicate does."

Read from the prompt the generated client RENDERS (no model is called), with and without a
domain. The byte-for-byte golden in tests/fixtures/no_legacy_domain_prompt_golden.json carries
the same text; this file names the claim.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parents[2]
for _p in (str(_REPO), str(_REPO / "baml_shared" / "baml_client")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from tests.routing.test_gateway_supervisor_and_engine_o_name_no_domain_not_given import (  # noqa: E402
    _pred,
)

_NEW = ("Every listed predicate accepts this subject; choose by what the question asks for, "
        "and choose UNKNOWN when it asks for nothing a predicate does.")
_GONE = ("STRONG signal", "substrate fit is", "best operates on a subject")


def _flat(domain) -> str:
    text = "".join(part["text"] for msg in _pred(domain) for part in msg["content"])
    return re.sub(r"\s+", " ", text)


@pytest.mark.parametrize("domain", [None, "A_DOM"])
def test_the_prompt_says_choose_by_the_ask(domain):
    t = _flat(domain)
    assert t.count(_NEW) == 1, t
    for old in _GONE:
        assert old not in t, old


@pytest.mark.parametrize("domain", [None, "A_DOM"])
def test_control_the_rest_of_the_guidance_stays(domain):
    t = _flat(domain)
    assert "Inheritance counts as substrate fit." in t
    assert "Your job is to pick the ONE predicate (verb) from the permitted list below." in t
