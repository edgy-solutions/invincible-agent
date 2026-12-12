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


# ---- pytest's own explanation of a failed `in` / `==` ---------------------------------------
# The explanation prints both operands in full and never calls __repr__, so the conftest hook
# (tests/conftest.py -> _render_repr.explain) says a comparison with a render by counts only.
# These run pytest in a subprocess, with that conftest as a plugin, under CI=true and -vv.

import os
import subprocess
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]

_CASE = '''
from tests._render_repr import Docs, Render, RenderMap

def test_not_in():
    needle = "ZQN" + "EEDLE"
    big = Render(("ZQM" + "ARK") * 400 + needle)
    assert needle not in big

def test_in():
    big = Render(("ZQM" + "ARK") * 400)
    assert ("ZQN" + "EEDLE") in big

def test_map_eq():
    m = RenderMap({"k": "ZQV" + "AL", "j": 1})
    assert m == {"k": "other"}

def test_docs_eq():
    assert Docs([{"k": "ZQV" + "AL"}]) == [{"k": "other"}]

def test_plain_str_eq():
    assert "a" * 3 == "b" * 3

def test_plain_dict_eq():
    assert {"k": 1, "j": 2} == {"k": 1, "j": 3}
'''


def _run_case(tmp_path, *flags):
    (tmp_path / "test_case.py").write_text(_CASE, encoding="utf-8")
    env = dict(os.environ, CI="true", PYTHONPATH=str(_REPO))
    r = subprocess.run(
        [sys.executable, "-m", "pytest", "test_case.py", "-p", "tests.conftest", "-p", "no:cacheprovider",
         "--rootdir", str(tmp_path), *flags],
        cwd=str(tmp_path), env=env, capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    return r.stdout + r.stderr


def test_a_failed_in_or_eq_on_a_render_prints_counts_only(tmp_path):
    for flags in (("-q", "-rsEf"), ("-vv", "--tb=long")):
        out = _run_case(tmp_path, *flags)
        assert "6 failed" in out, flags
        for marker in ("ZQMARK", "ZQNEEDLE", "ZQVAL"):
            assert marker not in out, (flags, marker)
        assert "<str 8 chars> not in <render 2408 chars>" in out, flags
        assert "<str 8 chars> in <render 2400 chars>" in out, flags
        assert "<render map: 2 keys> == <dict 1 keys>" in out, flags
        assert "<render docs: 1 documents> == <list 1 items>" in out, flags
        assert sum(1 for line in out.splitlines() if line.startswith("E ")) < 80, flags


def test_a_comparison_with_no_render_keeps_pytests_own_diff(tmp_path):
    out = _run_case(tmp_path, "-vv", "--tb=long")
    assert "Differing items" in out
    assert "- bbb" in out and "+ aaa" in out
