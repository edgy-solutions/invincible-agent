"""A code cite in an ADR names a file that exists, and a name in it, not a new line number.

An ADR is read long after it was written, and its cites are how a reader gets from the decision to
the code. Two things rot under them. A file is moved or deleted, and the path goes nowhere. A file
grows, and `gateway.py:5407` points at an unrelated line without anything looking wrong. The second
is the worse one, because nothing can tell a drifted line cite from a good one by reading it.

THE RULES, over `docs/adr/*.md`:

  PATH   a cite rooted at a top-level directory of this repo resolves to a tracked file, or is in
         UNRESOLVED_PATHS with the reason. The list is honest: an entry whose file exists, or which
         no ADR cites any more, fails.
  NAME   `path::Name` names a definition in that file. This is the form to write.
  LINE   `path:123` and `path#L123` are refused. The ones that were there before this test are
         counted in `tests/fixtures/adr_line_cites.txt`, and that count may only fall.

WHAT THIS DOES NOT CHECK, so a green is not read as more than it is:

  * whether a grandfathered line cite still points at what its author meant. It cannot be read off
    the text, which is the reason for the LINE rule;
  * a path not rooted here (`restate_analyst/main.py`, a bare `gateway.py`), a sibling repo's path,
    and TypeScript paths, which are cortex-ui's. Their line numbers are still refused;
  * a path of another type (`.js`, `.md`, a Dockerfile), or written `{a,b}.py` or `./a.py`;
  * a line number written apart from its path ("at `:396`", "line 40");
  * links to other documents, which `test_citation_paths.py` holds for the whole repo.
"""
from __future__ import annotations

import ast
import collections
import functools
import pathlib
import re
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
ADR_DIR = "docs/adr"
BASELINE = ROOT / "tests/fixtures/adr_line_cites.txt"

EXT = r"(?:py|baml|sh|tpl|sql|ttl|toml|ya?ml|tsx?|json)"
CITE = re.compile(
    r"(?<![\w./\-])"
    r"(?P<path>(?:\.\./)*(?:[\w.\-]+/)*[\w.\-]+\." + EXT + r")\b"
    # The marks around a path may close before the `::` or the `:12`, and still be one cite.
    r"(?:[`*\s]*::[`*\s]*(?P<name>[A-Za-z_]\w*(?:(?:\.|::)[A-Za-z_]\w*)*)"
    r"|[`*]*:(?P<line>[~L]?\d+(?:[-–]L?\d+)?(?:[,/]\s?L?\d+(?:[-–]L?\d+)?)*)"
    r"|[`*]*#(?P<anchor>L\d+(?:-L?\d+)?))?"
)

# Paths an ADR cites and this tree does not hold. Accepted ADR text is a record of what was decided
# and is not edited to follow the code, so the reason is written here instead.
UNRESOLVED_PATHS = {
    # The file existed when the ADR cited it.
    "agent_fleet/core/authz.py": "ADR-0025. Retired by 4500f2a9; the gate it held was never adopted.",
    "agent_fleet/graph_host/rows.py":
        "ADR-0055. Deleted by 262fedb0: the ledger vocabulary comes from iagent-mesh.",
    "tests/test_task_kind_declarations_match_code.py": "ADR-0051. Deleted by cada33bd (the m3.3 cutover).",
    # Proposed by the ADR, and not built.
    "contracts/mfg_serial_unit.yaml": "ADR-0070's example of a contract file.",
    "policy/decisions/safety_finding_review_chaining.yaml": "ADR-0063 lists it as missing.",
    "policy/lanes.yaml": "ADR-0062 proposes it.",
    "policy/leak_terms.yaml": "ADR-0062 proposes it.",
    "policy/sync/draft_from_ad.py": "ADR-0026 puts it out of scope.",
    "policy/tiers.yaml": "ADR-0068 proposes it.",
    "setup/ontologies/product_structure.ttl": "ADR-0065 decides against it.",
    "tests/routing/corpus.yaml": "ADR-0015 proposes it.",
    # On a branch, in another repo, or shortened.
    "baml_shared/baml_src/routing_many.baml": "ADR-0011. On the branch lane/74-return-many, as it says.",
    "assets/ontology_assets.py": "ADR-0054. doc-tools' file, as it says.",
    "examples/mfg_trace/contracts/mfg_trace.yaml": "ADR-0070. dag-tools' file, as it says.",
    "helm/.../configmap.yaml": "ADR-0063. A shortened path.",
    "helm/.../values.yaml": "ADR-0047. A shortened path.",
}

# `file::Name` cites whose file is another repo's.
SIBLING_NAMES = {
    "manufacturing.baml::ExtractWorkInstructions": "ADR-0021. doc-tools' BAML source.",
}

Cite = collections.namedtuple("Cite", "adr lineno text path name line")


@functools.cache
def _tracked() -> frozenset[str]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
    return frozenset(p for p in out.decode("utf-8").split("\0") if p)


def _cites(text: str, adr: str) -> list[Cite]:
    found = []
    for n, line in enumerate(text.splitlines(), 1):
        for m in CITE.finditer(line):
            path = m["path"]
            if path.startswith("../"):
                parts = ADR_DIR.split("/")
                while path.startswith("../"):
                    path = path[3:]
                    if not parts:
                        path = ""  # above this repo: a sibling's file
                        break
                    parts.pop()
                if not path:
                    continue
                path = "/".join([*parts, path])
            name = m["name"] and m["name"].replace("::", ".")
            found.append(Cite(adr, n, m[0], path, name, m["line"] or m["anchor"]))
    return found


def _all_cites() -> list[Cite]:
    cites = []
    for rel in sorted(_tracked()):
        p = pathlib.PurePosixPath(rel)
        if str(p.parent) == ADR_DIR and p.suffix == ".md":
            cites += _cites((ROOT / rel).read_text(encoding="utf-8"), p.name)
    return cites


def _rooted_here(path: str, tracked: frozenset[str]) -> bool:
    tops = {t.split("/", 1)[0] for t in tracked if "/" in t}
    return "/" in path and path.split("/", 1)[0] in tops and not path.endswith((".ts", ".tsx"))


def _unresolved(cites: list[Cite], tracked: frozenset[str]) -> dict[str, list[str]]:
    missing: dict[str, list[str]] = {}
    for c in cites:
        if _rooted_here(c.path, tracked) and c.path not in tracked:
            missing.setdefault(c.path, []).append(f"{c.adr}:{c.lineno}")
    return missing


def _defines(source: str, suffix: str, name: str) -> bool:
    """`name` is defined in `source`: a function, class, method or assigned name; `A.b` nests."""
    if suffix != ".py":
        last = re.escape(name.rsplit(".", 1)[-1])
        return bool(re.search(
            rf"^\s*(?:(?:function|class|enum|test|client|template_string|def)\s+{last}\b"
            rf"|{last}\s*(?:\(\)|=|:)|\{{\{{-?\s*define\s+\"{re.escape(name)}\")", source, re.M))
    scope: list[ast.stmt] = ast.parse(source).body
    for part in name.split("."):
        for node in _statements(scope):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                if node.name == part:
                    scope = node.body
                    break
            elif isinstance(node, (ast.Assign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                if any(isinstance(t, ast.Name) and t.id == part for t in targets):
                    scope = []
                    break
        else:
            return False
    return True


def _statements(body: list[ast.stmt]):
    """The statements of one scope, looking inside `if`/`try`/`with` but not into a definition."""
    for node in body:
        yield node
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            for field in ("body", "orelse", "finalbody"):
                yield from _statements(getattr(node, field, []) or [])
            for handler in getattr(node, "handlers", []):
                yield from _statements(handler.body)


def _name_faults(cites: list[Cite], tracked: frozenset[str], read) -> list[str]:
    faults = []
    for c in cites:
        if not c.name or c.text in SIBLING_NAMES:
            continue
        files = [t for t in tracked if t == c.path or t.endswith("/" + c.path)]
        if not files:
            faults.append(f"{c.adr}:{c.lineno} {c.text}: no tracked file has that path")
        elif not any(_defines(read(f), pathlib.PurePosixPath(f).suffix, c.name) for f in files):
            faults.append(f"{c.adr}:{c.lineno} {c.text}: {', '.join(sorted(files))} does not define it")
    return faults


def _line_cites(cites: list[Cite]) -> collections.Counter:
    return collections.Counter((c.adr, c.text) for c in cites if c.line)


def _read_baseline(text: str | None = None) -> collections.Counter:
    counts: collections.Counter = collections.Counter()
    for row in (text or BASELINE.read_text(encoding="utf-8")).splitlines():
        if row and not row.startswith("#"):
            adr, cite, n = row.split("\t")
            assert (adr, cite) not in counts, f"{BASELINE.name} lists {adr} {cite} twice"
            counts[(adr, cite)] = int(n)
    return counts


def _rows(counter: collections.Counter) -> str:
    return "\n".join(f"  {adr}\t{text}\t{n}" for (adr, text), n in sorted(counter.items()))


def test_a_path_in_an_adr_resolves():
    missing = _unresolved(_all_cites(), _tracked())
    new = {p: at for p, at in missing.items() if p not in UNRESOLVED_PATHS}
    assert not new, (
        "An ADR cites a path this repo does not hold. If a move or delete broke it, say so in "
        f"UNRESOLVED_PATHS with the commit; if it is a typo, fix the cite.\n{new}"
    )


def test_the_unresolved_list_is_honest():
    stale = sorted(set(UNRESOLVED_PATHS) - set(_unresolved(_all_cites(), _tracked())))
    assert not stale, f"These now resolve, or no ADR cites them. Delete the entries: {stale}"


def test_a_name_in_an_adr_is_defined_in_the_file_it_names():
    faults = _name_faults(_all_cites(), _tracked(), lambda f: (ROOT / f).read_text(encoding="utf-8"))
    assert not faults, "\n".join(faults)


def test_the_sibling_name_list_is_honest():
    cites = _all_cites()
    uncited = sorted(set(SIBLING_NAMES) - {c.text for c in cites})
    assert not uncited, f"No ADR cites these any more. Delete the entries: {uncited}"
    tracked = _tracked()
    here = [t for t in SIBLING_NAMES for f in tracked if f.endswith("/" + t.split("::")[0])]
    assert not here, f"This repo holds a file of that name, so the cite can be checked: {here}"


def test_no_new_line_number_cite():
    new = _line_cites(_all_cites()) - _read_baseline()
    assert not new, (
        "An ADR cites code by line number, which goes wrong as soon as the file changes. Write "
        f"`path::Name` instead:\n{_rows(new)}"
    )


def test_the_line_cite_count_only_falls():
    gone = _read_baseline() - _line_cites(_all_cites())
    assert not gone, f"These are gone. Lower or delete their rows in {BASELINE.name}:\n{_rows(gone)}"


# ── Controls: each rule goes red on a planted fault ────────────────────────────────────────────

def test_control_the_scan_reads_the_adrs():
    cites = _all_cites()
    assert len({c.adr for c in cites}) > 20
    assert sum(1 for c in cites if c.name) >= 5
    assert sum(1 for c in cites if _rooted_here(c.path, _tracked())) > 100


TREE = frozenset({"src/a/mod.py", "ui/x.ts"})


@pytest.mark.parametrize("text, missing", [
    ("see `src/a/gone.py`", ["src/a/gone.py"]),
    ("see [x](../../src/a/gone.py)", ["src/a/gone.py"]),
    ("see `src/a/gone.py:12`", ["src/a/gone.py"]),
    ("see `src/a/mod.py`", []),
    ("see [x](../../src/a/mod.py#L4)", []),
    ("see `elsewhere/gone.py`", []),
    ("see `gone.py`", []),
    ("see [x](../../../sibling/src/gone.py)", []),
    ("see `ui/gone.ts`", []),
])
def test_control_paths(text, missing):
    assert sorted(_unresolved(_cites(text, "A"), TREE)) == missing


SOURCE = '''
LIMIT = 3
TYPED: int = 4
class Box:
    size = 1
    def open(self):
        inner = 2
try:
    from fast import go
except ImportError:
    def go(): ...
'''


@pytest.mark.parametrize("name, ok", [
    ("LIMIT", True), ("TYPED", True), ("Box", True), ("Box.open", True), ("Box.size", True),
    ("go", True), ("open", False), ("inner", False), ("Box.shut", False), ("Boxes", False),
    ("LIMIT.x", False),
])
def test_control_names(name, ok):
    assert _defines(SOURCE, ".py", name) is ok
    faults = _name_faults(_cites(f"`mod.py::{name}`", "A"), TREE, lambda f: SOURCE)
    assert bool(faults) is not ok


@pytest.mark.parametrize("form", [
    "`mod.py::{}`", "`mod.py`::{}", "`mod.py`::`{}`", "**mod.py**::{}", "`mod.py :: {}`",
    "`mod.py` :: `{}`", "it is in mod.py::{}.", "(`mod.py::{}`)", "`mod.py::{}()`",
])
def test_control_a_name_is_read_in_every_form(form):
    def faults(name):
        return _name_faults(_cites(form.format(name), "A"), TREE, lambda f: SOURCE)
    assert not faults("Box") and not faults("Box.open") and not faults("Box::open")
    assert faults("Gone") and faults("Box.gone") and faults("Box::gone")


def test_control_one_of_several_files_with_the_path_is_enough():
    tree = frozenset({"src/a/mod.py", "src/b/mod.py"})
    assert not _name_faults(_cites("`mod.py::Box`", "A"), tree, lambda f: SOURCE if "/b/" in f else "")
    assert _name_faults(_cites("`mod.py::Box`", "A"), tree, lambda f: "")


def test_control_a_name_in_a_missing_file_is_a_fault():
    assert _name_faults(_cites("`gone.py::Box`", "A"), TREE, lambda f: SOURCE)


def test_control_names_in_other_languages():
    assert _defines("function Extract(x: string) -> Y {", ".baml", "Extract")
    assert not _defines("// calls Extract here\nfunction Other() -> Y {", ".baml", "Extract")
    assert _defines("roll_one() {\n", ".sh", "roll_one")
    assert not _defines("roll_one arg\n", ".sh", "roll_one")
    assert _defines('{{- define "iagent.labels" -}}', ".tpl", "iagent.labels")
    assert not _defines('{{- include "iagent.labels" . }}', ".tpl", "iagent.labels")


@pytest.mark.parametrize("text, line", [
    ("`a/b.py:12`", "12"), ("`b.py:12-40`", "12-40"), ("`b.py:12–40`", "12–40"),
    ("`b.py:12, 40`", "12, 40"), ("`b.py:~12`", "~12"), ("`x.tsx:9`", "9"),
    ("[b](../../a/b.py#L12)", "L12"), ("`b.py:L12`", "L12"), ("`b.py:L12-L15`", "L12-L15"),
    ("`b.py`:12", "12"), ("**b.py**:12", "12"), ("`b.py`#L12", "L12"),
    ("`b.py`: 12 rows", None), ("`b.py::Name`", None),
])
def test_control_line_cites_are_seen(text, line):
    assert [c.line for c in _cites(text, "A")] == [line]


def test_control_a_second_use_of_a_grandfathered_cite_is_new():
    held = collections.Counter({("A", "b.py:12"): 1})
    assert _line_cites(_cites("`b.py:12` and `b.py:12`", "A")) - held
    assert not _line_cites(_cites("`b.py:12`", "A")) - held


def test_control_a_baseline_row_written_twice_is_refused():
    with pytest.raises(AssertionError, match="twice"):
        _read_baseline("A\tb.py:12\t1\nA\tb.py:12\t1\n")
