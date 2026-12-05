"""Every template comment opens and closes, and a `_*.tpl` holds nothing outside a define.

Helm discards the text outside a `define` in a `_*.tpl`, so a merge that drops a `{{/*` leaves the render and every
chart test green while the comment's prose sits loose in the file. This check parses the files rather than counting
openers and closers: it walks the tokens in order.

Rules, per template file:
  1. A comment opener `{{/*` or `{{- /*` closes with `*/}}` (or `*/ -}}`) before the next opener, and before the end.
  2. No literal text anywhere contains a comment closer `*/}}` or `*/ -}}` (a closer whose opener is gone).
  3. In a `_*.tpl`, no non-whitespace text sits outside a `define ... end`, and no action other than `define` does.
Rules 1 and 2 hold for every template; rule 3 is for the underscore files, whose outside text Helm silently drops.
(In a rendered template, a dropped opener usually breaks the render, but not always: prose that is valid YAML, or a
comment whose body holds an action, renders on. So rules 1 and 2 cover those files too.)
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

_TEMPLATES = Path(__file__).resolve().parents[1] / "helm" / "invincible-agent" / "templates"
_CLOSER = re.compile(r"\*/\s*-?\}\}")  # `*/}}`, as a comment ends; a bare `*/` is shell text (sed s/.*/x/)
_BLOCKS = {"if", "range", "with", "define", "block"}


def check(src: str, underscore: bool) -> list[str]:
    """The problems in one template source, each prefixed with its line number."""
    out: list[str] = []
    line = lambda i: src.count("\n", 0, i) + 1
    i, depth, n = 0, 0, len(src)
    while i < n:
        j = src.find("{{", i)
        text = src[i:] if j < 0 else src[i:j]
        t0 = i
        stray = _CLOSER.search(text)
        if stray:
            at = t0 + stray.start()
            out.append(f"line {line(at)}: stray closer in text (its opener is missing)")
        if underscore and depth == 0 and text.strip():
            at = t0 + len(text) - len(text.lstrip())
            out.append(f"line {line(at)}: text outside a define")
        if j < 0:
            break
        m = re.compile(r"\{\{-?\s*/\*").match(src, j)
        if m:
            k = src.find("*/", m.end())
            end = re.compile(r"\*/\s*-?\}\}").match(src, k) if k >= 0 else None
            if end is None:
                out.append(f"line {line(j)}: comment opened here is not closed by `*/}}`")
                break
            if "{{/*" in src[m.end():k] or "{{- /*" in src[m.end():k]:
                out.append(f"line {line(j)}: comment opened here holds another opener (a closer is missing)")
            i = end.end()
            continue
        # an action: scan to its `}}`, skipping string literals
        k, quote = j + 2, None
        while k < n:
            ch = src[k]
            if quote:
                if ch == "\\" and quote == '"':
                    k += 1
                elif ch == quote:
                    quote = None
            elif ch in "\"`'":
                quote = ch
            elif src.startswith("}}", k):
                break
            k += 1
        if k >= n:
            out.append(f"line {line(j)}: action opened here is never closed")
            break
        body = src[j + 2:k].strip().lstrip("-").strip().rstrip("-").strip()
        word = body.split(None, 1)[0] if body else ""
        if underscore and depth == 0 and word != "define":
            out.append(f"line {line(j)}: action `{word}` outside a define")
        if word in _BLOCKS:
            depth += 1
        elif word == "end":
            depth -= 1
        i = k + 2
    return out


def _files():
    return sorted(p for p in _TEMPLATES.iterdir() if p.suffix in (".tpl", ".yaml", ".txt"))


@pytest.mark.parametrize("path", _files(), ids=lambda p: p.name)
def test_every_comment_in_a_template_is_closed_and_a_helper_file_holds_nothing_loose(path):
    problems = check(path.read_text(encoding="utf-8"), path.name.startswith("_") and path.suffix == ".tpl")
    assert not problems, f"{path.name}: {problems}"


def test_the_helper_file_is_among_the_checked_files_and_has_comments_to_check():
    assert "_helpers.tpl" in {p.name for p in _files()}, "control: the population includes the helper file"
    assert (_TEMPLATES / "_helpers.tpl").read_text(encoding="utf-8").count("{{/*") > 10, "control"


_GOOD = '{{/*\nnote\n*/}}\n{{- define "x" -}}\n{{- /* in */ -}}\nv\n{{- end }}\n'


def test_the_checker_passes_a_well_formed_helper_source():
    assert check(_GOOD, True) == []


@pytest.mark.parametrize("name,mutant", [
    ("M1 opener dropped", _GOOD.replace("{{/*\nnote", "note", 1)),
    ("M2 closer dropped", _GOOD.replace("note\n*/}}", "note", 1)),
    ("M3 stray line between defines", _GOOD + "stray text\n" + '{{- define "y" -}}z{{- end }}\n'),
    ("opener dropped inside a define", _GOOD.replace("{{- /* in */ -}}", " in */ -}}", 1)),
    ("stray action outside a define", _GOOD + '{{ include "x" . }}\n'),
])
def test_the_checker_fails_each_boundary_mutant(name, mutant):
    assert check(mutant, True), name


def test_the_checker_reports_a_lost_closer_before_a_later_comment_in_an_ordinary_template():
    src = (
        "{{/* first comment, its closer was lost\n"
        "apiVersion: v1\n"
        "kind: ConfigMap\n"
        "{{/* second comment, complete */}}\n"
        "data: {}\n"
    )
    problems = check(src, underscore=False)
    assert any(p.startswith("line 1:") and "holds another opener" in p for p in problems), problems
