"""The tools a smolagents run called, read from the agent's own memory after the run.

FAULT I, PART B (rev-c on #1025). The supervisor replaces the generalist's text with a note only
when every tool it called was a refused catalog search. A tool that collects no source, such as
Superset, still ran and may hold the answer, so the supervisor needs every call, not only the
ones that left a source or a refusal behind.

Pure: reads attributes, calls nothing.
"""
from __future__ import annotations

from typing import Any, List, Optional

#: smolagents' own last call, which hands back the answer; it reads nothing.
FINAL_ANSWER_TOOL = "final_answer"


def tools_called_by(agent: Any) -> Optional[List[str]]:
    """One name per tool call the run made, in order, without `final_answer`.

    None when the run's memory cannot be read: what ran is then unknown, and the caller must
    keep the generalist's text rather than guess."""
    steps = getattr(getattr(agent, "memory", None), "steps", None)
    if not isinstance(steps, list):
        return None
    names: List[str] = []
    for step in steps:
        for call in getattr(step, "tool_calls", None) or []:
            name = getattr(call, "name", None)
            if isinstance(name, str) and name and name != FINAL_ANSWER_TOOL:
                names.append(name)
    return names
