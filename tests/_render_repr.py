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
