"""A rendered chart prints as a short label, never as its text.

pytest's traceback prints a failing test's ARGUMENTS with saferepr, so a test that takes a
render fixture would print the start and end of the render. These types are the render (or
the documents parsed from it) with a __repr__ that carries a length and nothing else.
They are a str / list underneath: slicing, split, `in`, re.search, yaml and json read them
unchanged. A slice of a Render is a plain str (str.__getitem__ returns str); that is fine,
because a slice is a local, not a fixture argument.
"""
from __future__ import annotations


class Render(str):
    __slots__ = ()

    def __repr__(self) -> str:
        return f"<render {len(self)} chars>"


class Docs(list):
    """The documents parsed from a render, as a list of dicts."""

    def __repr__(self) -> str:
        return f"<render docs: {len(self)} documents>"


class RenderMap(dict):
    """A dict cut from a render (an env map, the StatefulSets by name, a parsed config)."""

    def __repr__(self) -> str:
        return f"<render map: {len(self)} keys>"


def shown(x):
    """The same value, as the type whose repr is a label. Anything else is returned as it is."""
    if isinstance(x, (Render, Docs, RenderMap)):
        return x
    if isinstance(x, str):
        return Render(x)
    if isinstance(x, dict):
        return RenderMap(x)
    if isinstance(x, list):
        return Docs(x)
    return x


def _label(x) -> str:
    """A count for any operand. A render type prints its own label; a plain value prints no text."""
    if isinstance(x, (Render, Docs, RenderMap)):
        return repr(x)
    if isinstance(x, str):
        return f"<str {len(x)} chars>"
    if isinstance(x, dict):
        return f"<dict {len(x)} keys>"
    if isinstance(x, (list, tuple, set, frozenset)):
        return f"<{type(x).__name__} {len(x)} items>"
    return f"<{type(x).__name__}>"


def explain(op, left, right):
    """pytest_assertrepr_compare: the explanation of a failed `in` / `==` prints both operands in
    full and never calls __repr__, so a comparison with a render prints the render. When either
    side is a render type, say it with counts only. Otherwise None: pytest keeps its own diff."""
    if isinstance(left, (Render, Docs, RenderMap)) or isinstance(right, (Render, Docs, RenderMap)):
        return [f"{_label(left)} {op} {_label(right)}"]
    return None
