"""Whether a question is explain-type, decided by rule on its wording. No model is asked.

THE RULING (architect, 2026-12-31, replacing the noon ruling on #1014): "the universal verb takes no
part in narrowing classes. It counts in the served-class query only when the question is an
explain-type question, decided by rule on its wording ("what is", "explain", "what does ... mean",
"describe"), and is left out otherwise. For every other question the offered list must be
byte-identical to today's."

THE WORDINGS ARE DATA, AND ONLY THE RULED FOUR. Each is matched as whole words, case ignored, anywhere
in the question. "what's", "what are", "define", "meaning of" and "difference between" are not ruled
and do not count. A question that uses a ruled wording about a figure ("what is the cost of lot 4")
counts as explain-type: the rule reads wording, not intent, and what that costs is perf's to measure.

Pure and dependency-free, so Engine O imports it under either path and a test imports it bare.
"""
from __future__ import annotations

import re

#: (the ruled wording, its whole-word pattern). Order is the ruling's.
EXPLAIN_WORDINGS: tuple[tuple[str, str], ...] = (
    ("what is", r"\bwhat\s+is\b"),
    ("explain", r"\bexplain\b"),
    ("what does ... mean", r"\bwhat\s+does\b.*\bmean\b"),
    ("describe", r"\bdescribe\b"),
)

_RULES = tuple(re.compile(p, re.IGNORECASE | re.DOTALL) for _, p in EXPLAIN_WORDINGS)


def is_explain_question(text: object) -> bool:
    """True when the question carries one of the ruled explain wordings."""
    s = str(text or "")
    return any(rule.search(s) for rule in _RULES)
