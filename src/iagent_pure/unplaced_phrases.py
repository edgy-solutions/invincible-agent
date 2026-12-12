"""A phrase the person spoke that belongs to a slot's fixed list, but which no slot carries.

Pure: no I/O, no logging. A declared slot with a `values` list is a closed vocabulary; if the
question contains one of those values and the slot was neither accepted nor refused, the
condition was stated and silently lost. This names it so it can be recorded on the answer.
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Mapping

from iagent_pure.slot_acceptance import decode_declarations

_MIN_LEN = 3


def unplaced_phrases(
    query: str,
    declarations: Any,
    accepted: Mapping[str, Any],
    already_refused: Iterable[str],
) -> list[dict]:
    """One `{name, reason: "not_extracted", spoken}` per declared closed-list slot whose value
    occurs in `query` (case-insensitive, whole words) yet is not accepted or already refused.
    `spoken` is the longest matching value as it appears in the query. Ordered by slot name."""
    text = query or ""
    if not text:
        return []
    placed = set(accepted or {})
    refused = {str(n) for n in (already_refused or ())}
    out: list[dict] = []
    for decl in decode_declarations(declarations):
        name = str(decl.get("name"))
        values = decl.get("values")
        if not values or not isinstance(values, (list, tuple)):
            continue
        if name in placed or name in refused:
            continue
        best = ""
        for v in values:
            if not isinstance(v, str) or len(v) < _MIN_LEN:
                continue
            m = re.search(r"(?<!\w)" + re.escape(v) + r"(?!\w)", text, re.IGNORECASE)
            if m and len(m.group(0)) > len(best):
                best = m.group(0)
        if best:
            out.append({"name": name, "reason": "not_extracted", "spoken": best})
    return sorted(out, key=lambda r: r["name"])
