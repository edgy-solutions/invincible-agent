"""What each of the six aspects is cued by, declared as data. A pure module: no I/O, no model.

Ruled 2026-12-31 (architect, question 3): the cue lists belong in each aspect's declaration, as
data, and not in the walk's module (`fixed_walks.py`). This is that declaration. The walk does not
read it; `neo4j_expert/manual_routing.py` does, to pick the aspect of a question by rule before any
model is asked.

THE PHRASES ARE THE RULED ONES, one group per aspect, as the one-action page lists them
(`docs/proposals/one-manuals-action-with-an-aspect-the-registration-lines.md` §2). No phrase is in
two groups, and "what is" and "explain" are in none (ruled). Adding a phrase belongs to that ruled
list first, and then here.

A cue matches a question when its words appear in it as whole words, in order and next to each
other, whatever the case and the spacing.
"""
from __future__ import annotations

CUES: dict[str, tuple[str, ...]] = {
    "meaning": ("what does it mean", "meaning of", "definition of"),
    "difference": ("difference between", "how does it differ from"),
    "steps": ("how do I", "how to", "walk me through", "steps for"),
    "tools": ("what tools", "what do I need for"),
    "warnings": ("what warnings", "what should I watch out for"),
    "contents": ("what does it contain", "what is in"),
}

#: Ruled to sit under no aspect: a question that has only these is not cued.
UNCUED = ("what is", "explain")
