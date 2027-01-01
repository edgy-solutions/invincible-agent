"""The placeholder grammar of a workflow definition, in one place (ADR-0029).

The runner (`main`) binds placeholders with these patterns, and the interview (`spo_interview`)
uses the same segment rule to refuse an id it could not later bind. `main` imports the interview,
so the grammar sits here, where neither depends on the other.

A placeholder is a bare name (a top-level TRIGGER scalar, the original form) or a DOTTED PATH
into the run's context (`trigger.fault.item`, `outputs.<definition>.<step>.chosen`). The dotted
form used to fall outside this pattern and pass through LITERALLY, with no error, strict or not --
an audience declared as `maint:{trigger.owning_tier}` would have registered the braces.

A SEGMENT AFTER THE FIRST MAY ALSO BE PURELY NUMERIC (`[0-9]+`) -- `_resolve_path` reads it as a
LIST INDEX, never a dict key by coincidence of spelling, so a declared query's `values` select
(a list, in order) can be cited per-element (`remove_install.dmc.0`) without the runner computing
an index. The FIRST segment stays a name: a run's context is keyed by name at the top, never by
position.
"""
from __future__ import annotations

import re

_NAME = r"[a-zA-Z_][a-zA-Z0-9_]*"
_SEGMENT = rf"(?:{_NAME}|[0-9]+)"

PLACEHOLDER_RE = re.compile(rf"\{{({_NAME}(?:\.{_SEGMENT})*)\}}")

# A NULL-SAFE STEP, ``?.``, IN A WHOLE PLACEHOLDER ONLY: ``{trigger.picture.nearest_spare?.site}``
# is None where ``nearest_spare`` is PRESENT AND None, so a definition can copy a field per part out
# of a row that may be null (ruled 2026-10-03, the resupply option's parts) without computing.
# ABSENT IS STILL REFUSED: only a producer's stated None short-circuits, never a producer that did
# not say. In an interpolated string it is refused, never passed through as literal braces.
NULL_SAFE_RE = re.compile(rf"\{{({_NAME}(?:\??\.{_SEGMENT})*)\}}")

# One segment after the first, for a caller about to write an id into a placeholder.
SEGMENT_RE = re.compile(_SEGMENT)
