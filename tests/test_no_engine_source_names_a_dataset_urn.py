"""ADR-0014, Rule 1: no engine source names a complete dataset URN.

The ADR was written after an engine answered catalogue questions from six dataset URNs typed
into its system prompt. The six were removed; nothing stopped the next one. This is the lint the
ADR asks for: a complete literal dataset URN, in any string an engine holds or any prompt
source, is refused. An engine learns which datasets exist from the catalogue at run time.

What is read: every string literal (docstrings and f-string text included) in the Python under
`agent_fleet/` and `src/iagent/`, and the whole text of each prompt source under
`baml_shared/baml_src/`. A Python comment is not read: it reaches no model.

What is not refused: the URN prefix on its own, and a template whose platform or name is filled
in at run time. Parsing a URN needs the first; building one needs the second.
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


def _python_string_text(source: str) -> str:
    """Every string literal's text, comments left out."""
    tokens = tokenize.generate_tokens(io.StringIO(source).readline)
    return "\n".join(t.string for t in tokens if t.type in _STRING_TOKENS)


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


def test_no_engine_source_names_a_complete_dataset_urn():
    found, _ = find_complete_dataset_urns(REPO)
    new = sorted(found - set(ALLOWED))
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
        "urn:li:dataset:(<platform>,<name>,<env>)",
        "urn:li:dataset:(platform,name,env)",
        "urn:li:mlModel:(urn:li:dataPlatform:mesh,engine_docs,PROD)",
    ],
)
def test_a_prefix_or_a_template_is_not_a_complete_urn(text):
    assert not COMPLETE_DATASET_URN.findall(text)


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
