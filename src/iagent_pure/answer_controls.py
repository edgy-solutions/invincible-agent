"""Step 2, slice 2: the `controls` block of an answer body. Pure: no I/O.

The params are the measure's spoken declarations, each with the value the answer ran with.
`options` is served only for a plain declared list: a declaration that also names a
`referent`, `referent_by` or `binds` takes its choices from elsewhere, so no list is served.
`search` is never served in this slice.
"""
from __future__ import annotations

from typing import Any, Mapping

_SPOKEN = ("spoken-mandatory", "spoken-optional")
_NOT_A_PLAIN_LIST = ("referent", "referent_by", "binds")
GONE = "This measure is no longer offered, so this answer can't be re-run."


def _options(decl: Mapping[str, Any]) -> list | None:
    values = decl.get("values")
    if not values or any(k in decl for k in _NOT_A_PLAIN_LIST):
        return None
    labels = decl.get("value_labels")
    labels = labels if isinstance(labels, Mapping) else {}
    out = []
    for v in values:
        lab = labels.get(str(v))
        out.append({"value": v, "label": lab if isinstance(lab, str) else str(v)})
    return out


options_for = _options


def value_allowed(decl: Mapping[str, Any], value: Any) -> bool:
    """THE value check, shared by the controls read and the re-run: is `value` in this
    declaration's options? A declaration with no plain list offers no options, so nothing is
    checked here (the run's own acceptance still is). A list value is checked element by
    element and never narrowed: one element outside the options refuses the whole value."""
    opts = options_for(decl)
    if opts is None:
        return True
    offered = {str(o["value"]) for o in opts}
    items = value if isinstance(value, (list, tuple)) else [value]
    return all(str(v) in offered for v in items)


def build_controls(answer_id: str, resolved_intent: Mapping[str, Any],
                   declarations: list, found: bool) -> dict:
    settings = resolved_intent.get("settings") or {}
    params: list = []
    if found:
        for decl in declarations or []:
            if decl.get("kind") not in _SPOKEN:
                continue
            name = decl["name"]
            p: dict[str, Any] = {
                "name": name,
                "label": decl.get("label") or name,
                "kind": "one",
                "required": bool(decl.get("required")),
            }
            s = settings.get(name)
            if isinstance(s, Mapping):
                p["value"] = s.get("value")
                p["source"] = s.get("source")
                if "value_label" in s:
                    p["value_label"] = s["value_label"]
            else:
                p["value"] = decl.get("default")
                p["source"] = "default"
            opts = options_for(decl)
            if opts is not None:
                p["options"] = opts
            params.append(p)
    return {
        "of": answer_id,
        "measure": resolved_intent.get("verb_iri"),
        "measure_version": None,
        "params": params,
        "rerun": "allowed" if found else GONE,
    }
