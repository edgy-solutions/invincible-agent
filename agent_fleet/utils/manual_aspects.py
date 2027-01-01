"""What each of the six aspects is cued by, declared as data. A pure module: no I/O, no model.

Ruled 2026-12-31 (architect, question 3): the cue lists belong in each aspect's declaration, as
data, and not in the walk's module (`fixed_walks.py`). This is that declaration. The walk does not
read it; `neo4j_expert/manual_routing.py` does, to pick the aspect of a question by rule before any
model is asked.

THE PHRASES ARE THE RULED ONES, one group per aspect, as the one-action page lists them
(`docs/proposals/one-manuals-action-with-an-aspect-the-registration-lines.md` §2), WIDENED by the
architect on 2026-12-31 so that plain wordings are caught by rule: the aspect's own noun
("warnings", "cautions", "steps", "tools") as well as the fixed phrases. No phrase is in two
groups, and "what is" and "explain" are in none (ruled). Adding a phrase belongs to a ruling first,
and then here, with its two examples.

EVERY CUE DECLARES TWO EXAMPLES (`EXAMPLES`): a question it must win, which cues its aspect and no
other, and a question it must not steal, which is near it and is not its aspect's. The routing tests
hold every cue to both.

A cue matches a question when its words appear in it as whole words, in order and next to each
other, whatever the case and the spacing.
"""
from __future__ import annotations

CUES: dict[str, tuple[str, ...]] = {
    "meaning": ("what does it mean", "meaning of", "definition of"),
    "difference": ("difference between", "how does it differ from"),
    "steps": ("how do I", "how to", "walk me through", "steps for", "steps"),
    "tools": ("what tools", "what do I need for", "tools"),
    "warnings": ("what warnings", "what should I watch out for", "warnings", "cautions"),
    "contents": ("what does it contain", "what is in"),
}

#: Ruled to sit under no aspect: a question that has only these is not cued.
UNCUED = ("what is", "explain")

#: For every cue: (a question it must win, a question it must not steal).
EXAMPLES: dict[str, tuple[str, str]] = {
    "what does it mean": ("The panel shows HOLD. What does it mean?",
                          "What does it contain?"),
    "meaning of": ("What is the meaning of bleed air?",
                   "What warnings apply to the bleed air valve?"),
    "definition of": ("Give me the definition of a torque stripe.",
                      "What tools set a torque stripe?"),
    "difference between": ("What is the difference between the two filters?",
                           "How do I tell the two filters apart by their part labels?"),
    "how does it differ from": ("How does it differ from the earlier pump?",
                                "How do I replace the earlier pump?"),
    "how do I": ("How do I bleed the brakes?",
                 "How does it differ from the old brakes?"),
    "how to": ("Show me how to bleed the brakes.",
               "What do I need for the brake bleed?"),
    "walk me through": ("Walk me through the engine start.",
                        "What should I watch out for at engine start?"),
    "steps for": ("List the steps for the engine start.",
                  "What warnings come with the engine start?"),
    "steps": ("What are the steps?",
              "What does step 3 of the engine start mean?"),
    "what tools": ("What tools are needed for the wheel change?",
                   "Walk me through the wheel change."),
    "what do I need for": ("What do I need for the wheel change?",
                           "What does the wheel change kit contain?"),
    "tools": ("Which tools does the wheel change take?",
              "Which tool kit is in the wheel change module?"),
    "what warnings": ("What warnings apply to the fuel drain?",
                      "What tools does the fuel drain take?"),
    "what should I watch out for": ("What should I watch out for in the fuel drain?",
                                    "How to drain the fuel?"),
    "warnings": ("Are there any warnings for the fuel drain?",
                 "Is there a warning light on the fuel drain panel?"),
    "cautions": ("List the cautions for the fuel drain.",
                 "What is the meaning of caution amber?"),
    "what does it contain": ("The repair kit, what does it contain?",
                             "What does it mean on the repair kit label?"),
    "what is in": ("What is in the repair kit?",
                   "What is the repair kit for?"),
}
