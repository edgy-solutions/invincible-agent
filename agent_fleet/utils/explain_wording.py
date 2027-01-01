"""Whether a question is explain-type, decided by rule on its wording. No model is asked.

THE RULING (architect, 2026-12-31, replacing the noon ruling on #1014): "the universal verb takes no
part in narrowing classes. It counts in the served-class query only when the question is an
explain-type question, decided by rule on its wording ("what is", "explain", "what does ... mean",
"describe"), and is left out otherwise. For every other question the offered list must be
byte-identical to today's."

THE WORDINGS ARE DATA, AND ONLY THE RULED FOUR. Each is matched as whole words, case ignored, anywhere
in the question. "what's", "what are", "define", "meaning of" and "difference between" are not ruled
and do not count.

THE WORDING IS NOT ENOUGH (architect, 2026-12-31, evening, refining the ruling above after perf's
comparison at ee24f78e): "the universal verb counts only when the question has an explain cue AND
names no specific instance (no program, lot, dataset or other resolved thing)." F-3 ("what is the
funding status on" a program) carried the wording, and its list grew from 3 classes to 10. So
`nobody_knows` is the second half of the rule: it reads what the instance providers said about
each name the question carries, and is true only when every one of them came back as a plain "nobody
knows this". A name that resolved, matched more than one thing, or is known in a domain the caller
holds names an instance. A name known only in a domain the caller does not hold is a "no", exactly
as a name nobody knows is, so the offered list cannot tell the two apart. A lookup that timed out,
erred, raised, was refused or found no registry is not a "no": the universal verb does not count,
and the offered list stays today's. An authorizer outage (an `HTTPException` from the lookup) is not
caught at all: it is a 503 at every site (ruled 2026-11-02), this check included. A question that names nothing
(`entity_refs` empty) names no instance.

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


#: The key Engine O's resolver sets when a name is known outside the asked domains, in a domain the
#: caller holds. It means the name is a resolved thing, even though the subject is `None` here. A
#: name known only in a domain the caller does not hold sets `instance_out_of_domain_unnamed`
#: instead, and that is deliberately not here: such a name reads as one nobody knows.
KNOWN_ELSEWHERE_KEYS: tuple[str, ...] = ("instance_resolves_out_of_domain",)


def nobody_knows(subject: object, provenance: object) -> bool:
    """True only when one name's lookup is a clean "nobody knows this": no subject, every provider
    answered with nothing (`instance_match == "empty"`), and the name is not known in a domain the
    caller holds."""
    prov = provenance if isinstance(provenance, dict) else {}
    return (subject is None and prov.get("instance_match") == "empty"
            and not any(prov.get(k) for k in KNOWN_ELSEWHERE_KEYS))
