"""No credential has a default in source or in the example compose file.

A credential is read from configuration with no default (the #611 rule). A program that needs it
and finds it unset refuses. This census walks the source for an environment read of a credential
name that carries a non-empty string default, and the compose file for a literal credential.
A hit is reported as `path:line NAME`; the value is never printed.

Run: uv run pytest tests/security/test_no_credential_has_a_default_in_source.py -q
"""
from __future__ import annotations

import ast
import os
import re
from pathlib import Path

_REPO = Path(__file__).resolve().parents[2]
_ROOTS = ("src", "agent_fleet", "setup", "scripts")
_SKIP_PARTS = {".venv", "__pycache__", "baml_client", "tests", "node_modules"}
_NAME = re.compile(r"PASSWORD|SECRET|ACCESS_KEY|API_KEY|TOKEN|LANGGRAPH_POSTGRES_URI")
_URL_WITH_PASSWORD = re.compile(r"[a-z][a-z0-9+]*://[^/\s:@]+:[^/\s@]+@")
#: THE ONE LITERAL AN `*_API_KEY` MAY FALL BACK TO: KEPT, AND PINNED (gov's ruling on #681, the
#: #628 follow-up). "any" is the value `values.yaml` documents for an OpenAI-compatible server that
#: wants no key (LiteLLM, vLLM): it is not a credential, and a server that does want one refuses it
#: at the first call. It is accepted ONLY for an `API_KEY` name, only this exact text, and only
#: where `_PLACEHOLDER_USES` lists it; a new use fails this census and goes back for a ruling.
_NO_KEY_PLACEHOLDER = "any"
#: The methods of `os.environ` that read a variable and can carry a default.
_ENVIRON_READS = ("get", "setdefault")


def _environ_aliases(tree: ast.AST) -> set[str]:
    """Names bound to `os.environ` in this module: `E = os.environ`, `from os import environ as E`."""
    names = {"environ"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and _is_environ(node.value, names):
            names.update(t.id for t in node.targets if isinstance(t, ast.Name))
        elif isinstance(node, ast.ImportFrom) and node.module == "os":
            names.update(a.asname or a.name for a in node.names if a.name == "environ")
    return names


def _is_environ(node: ast.AST, aliases: set[str]) -> bool:
    return (isinstance(node, ast.Attribute) and node.attr == "environ") or (
        isinstance(node, ast.Name) and node.id in aliases)


def _is_env_read(call: ast.Call, aliases: set[str] = frozenset({"environ"})) -> bool:
    f = call.func
    if isinstance(f, ast.Attribute) and f.attr in _ENVIRON_READS:
        return _is_environ(f.value, aliases)
    if isinstance(f, ast.Attribute) and f.attr == "getenv":
        return True
    return isinstance(f, ast.Name) and f.id == "getenv"


def _is_a_default(name: str, text: str) -> bool:
    """A non-empty literal default for a credential name, or one that carries a URL password."""
    if not text.strip():
        return False
    if _URL_WITH_PASSWORD.search(text):
        return True
    if not _NAME.search(name):
        return False
    return not ("API_KEY" in name and text == _NO_KEY_PLACEHOLDER)


def _const_str(node: ast.AST) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _literal_text(node: ast.AST) -> str:
    """The constant text of a string or f-string default (its literal parts)."""
    s = _const_str(node)
    if s is not None:
        return s
    if isinstance(node, ast.JoinedStr):
        return "".join(p.value for p in node.values if isinstance(p, ast.Constant))
    return ""


def find_credential_defaults(source: str) -> list[tuple[int, str]]:
    """(line, variable name) of every credential read that carries a non-empty default."""
    hits: list[tuple[int, str]] = []
    tree = ast.parse(source)
    aliases = _environ_aliases(tree)
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and _is_env_read(node, aliases) and node.args:
            name = _const_str(node.args[0])
            if name is None:
                continue
            default = None
            if len(node.args) > 1:
                default = node.args[1]
            for kw in node.keywords:
                if kw.arg == "default":
                    default = kw.value
            if default is None:
                continue
            if _is_a_default(name, _literal_text(default)):
                hits.append((node.lineno, name))
        elif isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
            first, rest = node.values[0], node.values[1:]
            if isinstance(first, ast.Call) and _is_env_read(first, aliases) and first.args:
                name = _const_str(first.args[0])
                if name and _NAME.search(name) and any(_is_a_default(name, _literal_text(r)) for r in rest):
                    hits.append((node.lineno, name))
    return hits


def _source_files():
    for root in _ROOTS:
        for dirpath, dirnames, filenames in os.walk(_REPO / root):
            dirnames[:] = [d for d in dirnames if d not in _SKIP_PARTS and not d.startswith(".venv")]
            for f in filenames:
                if f.endswith(".py"):
                    yield Path(dirpath) / f


def test_no_credential_read_has_a_default_in_source():
    found = []
    for p in _source_files():
        for line, name in find_credential_defaults(p.read_text(encoding="utf-8", errors="replace")):
            found.append(f"{p.relative_to(_REPO).as_posix()}:{line} {name}")
    assert not found, "credential reads with a default (no default is allowed):\n" + "\n".join(found)


def test_control_the_detector_flags_a_literal_default_and_not_an_empty_one():
    flagged = find_credential_defaults('import os\nx = os.getenv("DB_PASSWORD", "abc")\n')
    assert flagged == [(2, "DB_PASSWORD")]
    assert find_credential_defaults('import os\nx = os.environ.get("API_TOKEN") or "abc"\n') == [(2, "API_TOKEN")]
    assert find_credential_defaults('import os\nx = os.getenv("DSN", "postgresql://user:pw@h/db")\n') == [(2, "DSN")]
    assert find_credential_defaults('import os\nx = os.getenv("DB_PASSWORD", "")\n') == []
    assert find_credential_defaults('import os\nx = os.getenv("DB_PASSWORD")\n') == []
    assert find_credential_defaults('import os\nx = os.getenv("DB_HOST", "localhost")\n') == []


# The three forms gov planted in the mesh registrar on #628, which the census then missed. One
# planted fixture per form; each was 0 hits before this widening.

def test_control_an_api_key_with_a_literal_default_is_flagged():
    assert find_credential_defaults('import os\nk = os.getenv("REGISTRY_API_KEY", "abc")\n') == [(2, "REGISTRY_API_KEY")]
    assert find_credential_defaults('import os\nk = os.environ.get("REGISTRY_API_KEY") or "abc"\n') == [
        (2, "REGISTRY_API_KEY")]
    assert find_credential_defaults('import os\nk = os.getenv("REGISTRY_API_KEY")\n') == []


def test_control_a_read_through_an_alias_of_environ_is_flagged():
    assert find_credential_defaults('import os\n_E = os.environ\nk = _E.get("DB_PASSWORD", "abc")\n') == [
        (3, "DB_PASSWORD")]
    assert find_credential_defaults('from os import environ as _E\nk = _E.get("DB_PASSWORD", "abc")\n') == [
        (2, "DB_PASSWORD")]
    assert find_credential_defaults('from os import environ\nk = environ.get("DB_PASSWORD", "abc")\n') == [
        (2, "DB_PASSWORD")]
    # the alias is what makes it a read: the same call on any other mapping is not one
    assert find_credential_defaults('_E = {}\nk = _E.get("DB_PASSWORD", "abc")\n') == []
    assert find_credential_defaults('import os\n_E = os.environ\nk = _E.get("DB_PASSWORD")\n') == []


def test_control_setdefault_on_environ_is_flagged():
    assert find_credential_defaults('import os\nos.environ.setdefault("DB_PASSWORD", "abc")\n') == [
        (2, "DB_PASSWORD")]
    assert find_credential_defaults('import os\n_E = os.environ\n_E.setdefault("DB_PASSWORD", "abc")\n') == [
        (3, "DB_PASSWORD")]
    assert find_credential_defaults('import os\nos.environ.setdefault("DB_PASSWORD", value)\n') == []
    assert find_credential_defaults('import os\nos.environ.setdefault("DB_HOST", "localhost")\n') == []


def test_control_the_no_key_placeholder_is_accepted_only_for_an_api_key():
    assert find_credential_defaults('import os\nk = os.getenv("OPENAI_API_KEY") or "any"\n') == []
    assert find_credential_defaults('import os\nk = os.getenv("OPENAI_API_KEY", "any")\n') == []
    assert find_credential_defaults('import os\nk = os.getenv("DB_PASSWORD") or "any"\n') == [(2, "DB_PASSWORD")]
    assert find_credential_defaults('import os\nk = os.getenv("API_TOKEN", "any")\n') == [(2, "API_TOKEN")]
    assert find_credential_defaults('import os\nk = os.getenv("OPENAI_API_KEY") or "anything"\n') == [
        (2, "OPENAI_API_KEY")]


#: Where the placeholder stands, by file and variable. gov ruled it is kept at these reads, with
#: this pin as the guard (#681): a NEW use, or one more read in a listed file, fails here.
_PLACEHOLDER_USES = {
    ("agent_fleet/llm_utils.py", "OPENAI_API_KEY"): 2,
    ("agent_fleet/utils/embed.py", "LLM_API_KEY"): 1,
    ("agent_fleet/utils/mem0_utils.py", "MEM0_OPENAI_API_KEY"): 1,
}


def _placeholder_uses(source: str) -> list[str]:
    tree = ast.parse(source)
    aliases = _environ_aliases(tree)
    out = []
    for node in ast.walk(tree):
        if isinstance(node, ast.BoolOp) and isinstance(node.op, ast.Or):
            first = node.values[0]
            if (isinstance(first, ast.Call) and _is_env_read(first, aliases) and first.args
                    and any(_const_str(r) == _NO_KEY_PLACEHOLDER for r in node.values[1:])):
                out.append(_const_str(first.args[0]) or "")
        elif isinstance(node, ast.Call) and _is_env_read(node, aliases) and len(node.args) > 1:
            if _const_str(node.args[1]) == _NO_KEY_PLACEHOLDER:
                out.append(_const_str(node.args[0]) or "")
    return out


def test_the_no_key_placeholder_stands_only_where_it_stood():
    found: dict[tuple[str, str], int] = {}
    for p in _source_files():
        rel = p.relative_to(_REPO).as_posix()
        for name in _placeholder_uses(p.read_text(encoding="utf-8", errors="replace")):
            found[(rel, name)] = found.get((rel, name), 0) + 1
    assert found == _PLACEHOLDER_USES


# ---- the example compose file ------------------------------------------------------------------

_COMPOSE_NAME = re.compile(r"(PASSWORD|SECRET|ACCESS_KEY|TOKEN|NEO4J_AUTH)", re.I)


def compose_literal_credentials(text: str) -> list[tuple[int, str]]:
    """(line, key) of every compose line whose credential value is a literal or a `${X:-literal}`."""
    out = []
    for i, line in enumerate(text.splitlines(), 1):
        code = line.split(" #")[0]
        if code.lstrip().startswith("#"):
            continue
        if _URL_WITH_PASSWORD.search(code):
            m = re.search(r"://[^/\s:@]+:([^/\s@]+)@", code)
            if m and not re.fullmatch(r"\$\{[A-Z0-9_]+:\?[^}]*\}", m.group(1)):
                out.append((i, "URL"))
                continue
        m = re.match(r"\s*-?\s*([A-Za-z0-9_]*(?:PASSWORD|SECRET|ACCESS_KEY|TOKEN|NEO4J_AUTH)[A-Za-z0-9_]*)\s*[:=]\s*(.*)$",
                     code, re.I)
        if not m:
            continue
        key, val = m.group(1), m.group(2).strip().strip("\"'")
        if not val:
            continue
        if key.upper() == "NEO4J_AUTH" and val.startswith("neo4j/"):
            val = val[len("neo4j/"):]  # `user/password`: only the password half is the credential
        if re.fullmatch(r"\$\{[A-Z0-9_]+(:\?[^}]*|\?[^}]*)?\}", val):
            continue
        if re.fullmatch(r"\$\{[A-Z0-9_]+:-\}", val):
            continue
        if re.fullmatch(r"[A-Z0-9_]+", val) and key.upper().endswith("_FILE"):
            continue
        out.append((i, key))
    return out


def test_the_example_compose_file_holds_no_literal_credential():
    text = (_REPO / "examples" / "docker-compose.yml").read_text(encoding="utf-8")
    found = [f"examples/docker-compose.yml:{i} {k}" for i, k in compose_literal_credentials(text)]
    assert not found, "literal credentials in the compose file:\n" + "\n".join(found)


# ---- a password passed on a command line ---------------------------------------------------------
# A client handed its password as an argument (a healthcheck's exec list, a probe script's shell
# line) carries a literal no `NAME=` scan sees. Its value must be a variable.

_PASSWORD_ARG = re.compile(
    r'(?:"(?:-p|--password)"\s*,\s*"(?P<exec>[^"]*)")'       # exec form: "-p", "<value>"
    r'|(?:cypher-shell\b[^\n]*?\s(?:-p|--password)[ =](?P<sh>[^\s"\],]+))'  # shell form
    r'|(?:\s--password[ =](?P<long>[^\s"\],]+))'
)
_A_VARIABLE = re.compile(r"\$\$?\{?[A-Za-z_][A-Za-z0-9_]*(?::\?[^}]*)?\}?")


def password_arguments(text: str) -> list[int]:
    """Lines where a password argument is a literal rather than a variable (numbers are ports)."""
    out = []
    for i, line in enumerate(text.splitlines(), 1):
        if line.lstrip().startswith("#"):
            continue
        for m in _PASSWORD_ARG.finditer(line):
            val = next(v for v in m.groups() if v is not None)
            if val.isdigit() or _A_VARIABLE.fullmatch(val):
                continue
            out.append(i)
            break
    return out


def _tracked_command_files() -> list[Path]:
    files = [_REPO / "examples" / "docker-compose.yml"]
    files += sorted(p for p in (_REPO / "scripts").rglob("*.sh") if "__pycache__" not in p.parts)
    return files


def test_no_password_is_passed_as_a_literal_argument():
    found = []
    for path in _tracked_command_files():
        for i in password_arguments(path.read_text(encoding="utf-8", errors="replace")):
            found.append(f"{path.relative_to(_REPO).as_posix()}:{i}")
    assert not found, "a literal password argument:\n" + "\n".join(found)


def test_control_the_argument_detector_flags_literals_and_passes_variables():
    assert password_arguments('  test: ["CMD", "cypher-shell", "-u", "neo4j", "-p", "abc", "RETURN 1"]\n') == [1]
    assert password_arguments('CS="kubectl exec x -- cypher-shell -u neo4j -p abc --format plain"\n') == [1]
    assert password_arguments("tool --password=abc\n") == [1]
    assert password_arguments(
        '  test: ["CMD", "cypher-shell", "-u", "neo4j", "-p", "${NEO4J_PASSWORD:?must be set}", "RETURN 1"]\n'
    ) == []
    assert password_arguments('CS="kubectl exec x -- cypher-shell -u neo4j -p ${NEO4J_PASSWORD} --format plain"\n') == []
    assert password_arguments("    command: uv run dagster-webserver -h host -p 3000\n") == []
    assert password_arguments("mkdir -p out\n") == []


def test_control_the_compose_detector_flags_literals_and_passes_required_variables():
    assert compose_literal_credentials("  - DB_PASSWORD=abc\n") == [(1, "DB_PASSWORD")]
    assert compose_literal_credentials("  FUSEKI_PASSWORD: ${FUSEKI_PASSWORD:-abc}\n") == [(1, "FUSEKI_PASSWORD")]
    assert compose_literal_credentials("  - NEO4J_AUTH=neo4j/abc\n") == [(1, "NEO4J_AUTH")]
    assert compose_literal_credentials("  - NEO4J_AUTH=neo4j/${NEO4J_PASSWORD:?NEO4J_PASSWORD must be set}\n") == []
    assert compose_literal_credentials("  - D=postgresql://user:abc@db/x\n") == [(1, "URL")]
    assert compose_literal_credentials("  - DB_PASSWORD=${DB_PASSWORD:?DB_PASSWORD must be set in .env}\n") == []
    assert compose_literal_credentials("  - D=postgresql://user:${P:?P must be set}@db/x\n") == []
