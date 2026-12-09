"""The render types read as str / list / dict and print as a short label."""
from __future__ import annotations

import json
import re

import yaml

from tests._render_repr import Docs, Render, RenderMap, shown

_TEXT = "a: 1\nb:\n  - x\n---\nc: 2\n"


def test_render_is_a_str_with_a_label_repr():
    r = Render(_TEXT)
    assert isinstance(r, str) and r == _TEXT
    assert repr(r) == f"<render {len(_TEXT)} chars>"
    assert "b:" in r and r.split("\n")[0] == "a: 1" and r[0:4] == "a: 1"
    assert re.search(r"c: (\d)", r).group(1) == "2"
    assert [d for d in yaml.safe_load_all(r)] == [{"a": 1, "b": ["x"]}, {"c": 2}]
    assert json.loads(Render('{"k": 1}')) == {"k": 1}


def test_docs_is_a_list_with_a_label_repr():
    d = Docs([{"a": 1}, {"b": 2}])
    assert isinstance(d, list) and d == [{"a": 1}, {"b": 2}]
    assert repr(d) == "<render docs: 2 documents>"
    assert json.dumps(d) == '[{"a": 1}, {"b": 2}]' and {"a": 1} in d


def test_render_map_is_a_dict_with_a_label_repr():
    m = RenderMap({"a": {1, 2}, "b": 2})
    assert isinstance(m, dict) and m == {"a": {1, 2}, "b": 2}
    assert repr(m) == "<render map: 2 keys>"
    assert "a" in m and dict(m.items()) == {"a": {1, 2}, "b": 2}
    assert json.dumps(RenderMap({"k": [1]})) == '{"k": [1]}'


def test_shown_picks_the_type_and_leaves_the_rest():
    assert type(shown("x")) is Render and type(shown([1])) is Docs and type(shown({"a": 1})) is RenderMap
    o = object()
    assert shown(o) is o and shown(3) == 3
    r = Render("x")
    assert shown(r) is r
