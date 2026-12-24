"""ADR-0014, Rule 1: no engine source names a complete dataset URN.

The ADR was written after an engine answered catalogue questions from six dataset URNs typed
into its system prompt. The six were removed; nothing stopped the next one. This is the lint the
ADR asks for: a complete literal dataset URN, in any string an engine holds or any prompt
source, is refused. The sources read here carry no dataset's URN; what they need to know of
datasets comes from the catalogue at run time. Helm values, environment variables and other
configuration are not read by this test.

What is read: every string literal (docstrings and f-string text included) in the Python under
`agent_fleet/` and `src/iagent/`, and the whole text of each prompt source under
`baml_shared/baml_src/`. A Python comment is not read: it reaches no model. Literals that Python
joins into one string are joined here too before matching: adjacent literals (across lines and
comments, f-string text included) and literals joined by `+`.

What is not refused: the URN prefix on its own, and a template whose platform or name is filled
in at run time. Parsing a URN needs the first; building one needs the second.

Stricter than the ADR: Rule 1 lets a tool docstring show an example URN marked as an example.
This test refuses that too; an example that must stay is an entry in ALLOWED, with its reason.

Known limits. The scan reads literals, never values:
- a URN assembled from names is not found: an f-string or `+` whose platform, name or
  environment is a module constant, a `.format()` call, or `%` formatting. A constant that holds
  a whole URN is found, at its own literal. Nor is a URN whose parts are joined by anything
  but adjacency or `+` between bare literals: a bracketed part (`("head") + "tail"`),
  `"".join([...])`, or `+=` onto a name.
- the environment part is matched in capitals only (`PROD`, `DEV`, ...), as DataHub writes its
  fabric types; a lowercase environment is not matched.
"""
from __future__ import annotations

import io
import re
import tokenize
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
ADR = REPO / "docs" / "adr" / "ADR-0014-no-hardcoded-urn-hints.md"

PYTHON_ROOTS = ("agent_fleet", "src/iagent")
PROMPT_ROOTS = ("baml_shared/baml_src",)
SKIPPED_DIRS = frozenset({".venv", "__pycache__", "baml_client", "node_modules", "tests"})

# Complete means every part is a literal: a platform, a name and an environment, with no `{…}`
# or `<…>` placeholder anywhere in it.
COMPLETE_DATASET_URN = re.compile(
    r"urn:li:dataset:\(urn:li:dataPlatform:[A-Za-z0-9_-]+,[^,{}<>()\"'\s]+,[A-Z]+\)"
)

# (file, URN) pairs that stay, each with its reason. The list only shrinks:
# test_every_allowed_entry_is_still_in_its_file fails when an entry's URN has gone.
ALLOWED: dict[tuple[str, str], str] = {
    (
        "agent_fleet/restate_analyst/urn_utils.py",
        "urn:li:dataset:(urn:li:dataPlatform:snowflake,gold.sales.revenue_summary,PROD)",
    ): "the URN parser's docstring shows the shape it parses; the function is not a model tool",
}

_STRING_TOKENS = {tokenize.STRING} | (
    {tokenize.FSTRING_MIDDLE} if hasattr(tokenize, "FSTRING_MIDDLE") else set()
)


_FSTRING_START = getattr(tokenize, "FSTRING_START", None)
_FSTRING_END = getattr(tokenize, "FSTRING_END", None)
_FSTRING_MIDDLE = getattr(tokenize, "FSTRING_MIDDLE", None)
# Between two literals these keep them one string: a line break inside brackets, a comment, `+`.
_JOINERS = {tokenize.NL, tokenize.COMMENT}
# Stands for a replacement field inside a joined f-string. The URN pattern excludes `{` and `}`,
# so a joined string with a field in it never reads as complete.
_FIELD = "{}"


def _literal_body(token_text: str) -> str:
    """A STRING token's text without its prefix and quotes."""
    body = token_text.lstrip("rRbBuUfF")
    quote = body[:3] if body[:3] in ('"""', "'''") else body[:1]
    return body[len(quote):len(body) - len(quote)]


def _python_string_text(source: str) -> str:
    """Every string literal's text, comments left out; then each run of literals that Python
    joins into one string, joined."""
    tokens = list(tokenize.generate_tokens(io.StringIO(source).readline))
    single = [t.string for t in tokens if t.type in _STRING_TOKENS]
    joined: list[str] = []
    run: list[str] = []
    depth = 0  # f-string nesting

    def close() -> None:
        if len(run) > 1:
            joined.append("".join(run))
        run.clear()

    for t in tokens:
        if t.type == _FSTRING_START:
            if depth == 0:
                run.append("")
            depth += 1
        elif t.type == _FSTRING_END:
            depth -= 1
        elif depth == 1 and t.type == _FSTRING_MIDDLE:
            run[-1] += t.string
        elif depth > 0:
            if not run[-1].endswith(_FIELD):
                run[-1] += _FIELD
        elif t.type == tokenize.STRING:
            run.append(_literal_body(t.string))
        elif t.type in _JOINERS or (t.type == tokenize.OP and t.string == "+" and run):
            continue
        else:
            close()
    close()
    return "\n".join(single + joined)


def _files(root: Path, roots: tuple[str, ...], suffix: str) -> list[Path]:
    found = []
    for top in roots:
        for path in sorted((root / top).rglob(f"*{suffix}")):
            if not SKIPPED_DIRS.intersection(path.relative_to(root).parts):
                found.append(path)
    return found


def find_complete_dataset_urns(root: Path) -> tuple[set[tuple[str, str]], int]:
    """`{(file, urn)}` over the engine and prompt sources under `root`, and how many files
    were read."""
    found: set[tuple[str, str]] = set()
    read = 0
    for path in _files(root, PYTHON_ROOTS, ".py"):
        text = _python_string_text(path.read_text(encoding="utf-8"))
        read += 1
        found |= {(path.relative_to(root).as_posix(), u) for u in COMPLETE_DATASET_URN.findall(text)}
    for path in _files(root, PROMPT_ROOTS, ".baml"):
        text = path.read_text(encoding="utf-8")
        read += 1
        found |= {(path.relative_to(root).as_posix(), u) for u in COMPLETE_DATASET_URN.findall(text)}
    return found, read


def refused(found: set[tuple[str, str]], allowed=ALLOWED) -> list[tuple[str, str]]:
    """The (file, URN) pairs found that no ALLOWED entry covers. An entry covers its own URN in
    its own file, never the file: a second URN in an allowed file is still refused."""
    return sorted(found - set(allowed))


def test_no_engine_source_names_a_complete_dataset_urn():
    found, _ = find_complete_dataset_urns(REPO)
    new = refused(found)
    assert not new, (
        "ADR-0014 Rule 1: an engine does not carry a dataset's URN; it asks the catalogue. "
        f"Found: {new}"
    )


def test_every_allowed_entry_is_still_in_its_file():
    found, _ = find_complete_dataset_urns(REPO)
    gone = sorted(set(ALLOWED) - found)
    assert not gone, f"remove these entries from ALLOWED; the URN is no longer there: {gone}"


def test_the_scan_reads_the_engines_and_the_prompt_sources():
    """A scan that reads nothing passes. The engine the ADR was written about, and the prompt
    sources, must be among the files read."""
    python = {p.relative_to(REPO).as_posix() for p in _files(REPO, PYTHON_ROOTS, ".py")}
    prompts = _files(REPO, PROMPT_ROOTS, ".baml")
    assert "agent_fleet/data_analyst/main.py" in python
    assert "src/iagent/gateway.py" in python
    assert prompts, "no prompt source was found under baml_shared/baml_src"
    assert not any("baml_client" in p for p in python)
    _, read = find_complete_dataset_urns(REPO)
    assert read == len(python) + len(prompts)


def test_the_six_urns_the_adr_removed_would_be_refused():
    """The control: the pattern is read against the URNs in the ADR's own text, not typed here."""
    in_the_adr = COMPLETE_DATASET_URN.findall(ADR.read_text(encoding="utf-8"))
    assert len(in_the_adr) >= 6
    assert all(u.startswith("urn:li:dataset:(urn:li:dataPlatform:") for u in in_the_adr)


@pytest.mark.parametrize(
    "text",
    [
        "urn:li:dataset:",
        "urn:li:dataset:(",
        "urn:li:dataset:(urn:li:dataPlatform:{platform},{name},{env})",
        "urn:li:dataset:(urn:li:dataPlatform:s3,{name},PROD)",
        "urn:li:dataset:(urn:li:dataPlatform:{platform},gold.a.b,PROD)",
        "urn:li:dataset:(urn:li:dataPlatform:s3,<name>,PROD)",
        "urn:li:dataset:(<platform>,<name>,<env>)",
        "urn:li:dataset:(platform,name,env)",
        "urn:li:mlModel:(urn:li:dataPlatform:mesh,engine_docs,PROD)",
    ],
)
def test_a_prefix_or_a_template_is_not_a_complete_urn(text):
    assert not COMPLETE_DATASET_URN.findall(text)


def test_an_allowed_file_is_refused_a_second_urn():
    """ALLOWED is keyed by (file, URN): the entry keeps its own URN and nothing else in that file."""
    (path, kept), = ALLOWED
    other = COMPLETE_DATASET_URN.findall(ADR.read_text(encoding="utf-8"))[0]
    assert other != kept
    assert refused({(path, kept), (path, other)}) == [(path, other)]


def _tree(tmp_path: Path, files: dict[str, str]) -> Path:
    for top in PYTHON_ROOTS + PROMPT_ROOTS:
        (tmp_path / top).mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return tmp_path


def _a_urn() -> str:
    return COMPLETE_DATASET_URN.findall(ADR.read_text(encoding="utf-8"))[0]


@pytest.mark.parametrize(
    "name, template",
    [
        ("agent_fleet/some_engine/main.py", 'PROMPT = "try {urn} first"\n'),
        ("agent_fleet/some_engine/main.py", 'def f(x):\n    return f"{{x}} is in {urn} today"\n'),
        ("agent_fleet/some_engine/tools.py", 'def tool():\n    """Reads {urn}."""\n'),
        ("src/iagent/defs/thing.py", "HINTS = ['{urn}']\n"),
        ("baml_shared/baml_src/some.baml", 'function F() -> string {{ prompt #"use {urn}"# }}\n'),
    ],
)
def test_a_urn_in_a_string_a_docstring_an_fstring_or_a_prompt_is_found(tmp_path, name, template):
    urn = _a_urn()
    found, read = find_complete_dataset_urns(_tree(tmp_path, {name: template.format(urn=urn)}))
    assert found == {(name, urn)}
    assert read == 1


def test_a_urn_in_a_comment_or_outside_the_engines_is_not_found(tmp_path):
    urn = _a_urn()
    found, read = find_complete_dataset_urns(
        _tree(
            tmp_path,
            {
                "agent_fleet/some_engine/main.py": f"X = 1  # was {urn}\n",
                "agent_fleet/some_engine/tests/test_it.py": f'U = "{urn}"\n',
                "docs/note.py": f'U = "{urn}"\n',
            },
        )
    )
    assert found == set()
    assert read == 1


def _a_urn_in_two() -> tuple[str, str]:
    """The ADR's URN cut after its platform: a head and a tail, neither complete on its own."""
    head, tail = _a_urn().split(",", 1)
    return head + ",", tail


@pytest.mark.parametrize(
    "template",
    [
        'P = "{head}" "{tail}"\n',
        'P = (\n    "{head}"\n    "{tail}"\n)\n',
        'P = (\n    "{head}"  # the platform\n    "{tail}"\n)\n',
        'P = "{head}" + "{tail}"\n',
        "P = ('{head}' +\n     r'{tail}')\n",
        'P = f"{head}" "{tail}"\n',
        'P = "{head}" f"{tail}"\n',
        'def tool():\n    """{head}"""\n    return "{head}" """{tail}"""\n',
    ],
)
def test_a_urn_split_into_literals_python_joins_is_found(tmp_path, template):
    head, tail = _a_urn_in_two()
    name = "agent_fleet/some_engine/main.py"
    found, _ = find_complete_dataset_urns(
        _tree(tmp_path, {name: template.format(head=head, tail=tail)}))
    assert found == {(name, _a_urn())}


@pytest.mark.parametrize(
    "template",
    [
        'P = "{head}" + name + "{tail}"\n',
        'P = f"{head}{{name}}{tail}"\n',
        # A field inside an f-string that IS joined to its neighbour: the field breaks the URN.
        'P = "{head}" f"{{name}}{tail}"\n',
        'P = f"{head}{{name}}" "{tail}"\n',
        'P = ("{head}", "{tail}")\n',
        'P = "{head}"\nQ = "{tail}"\n',
        'P = f"{head}{{d[\'{tail}\']}}"\n',
    ],
)
def test_literals_python_does_not_join_are_not_joined(tmp_path, template):
    head, tail = _a_urn_in_two()
    found, _ = find_complete_dataset_urns(
        _tree(tmp_path, {"agent_fleet/some_engine/main.py": template.format(head=head, tail=tail)}))
    assert found == set()


def test_a_lowercase_environment_is_the_documented_limit():
    """The module docstring says the environment is matched in capitals only. This holds it to
    that: widening the class is a decision to record there, not a silent change."""
    urn = _a_urn()
    head, env = urn[:-1].rsplit(",", 1)
    assert env.isupper()
    assert COMPLETE_DATASET_URN.findall(urn) == [urn]
    assert not COMPLETE_DATASET_URN.findall(f"{head},{env.lower()})")
