"""The store census (ADR-0054 slice 1): derive the written-store population, read one declaration file.

WHAT THIS IS. A static detector over the tracked tree (`git ls-files`, nothing imported, no network)
that finds the WRITE SITES of each backend and names the store each one lands in, plus a loader for
`policy/store_classes.yaml` (one row per store) and a census that compares the two.

THE POPULATION IS DERIVED, NEVER LISTED (ADR-0054 s5). A rule that cannot derive a name returns
`store=None` with a reason. It never returns a constant standing in for the name (the DataHub
correction in "Three corrections": a constant is not a derivation).

LABEL FIRST (ADR-0054 s5). Nothing here gates on the unclassified count. What fails is a malformed
declaration, and the report carries the counts. A single-repo census must not call an `external:`
producer absent (2026-09-17 amendment s6), so those rows are `external_only`, not phantoms.

SCOPE IS PRINTED, NOT ASSUMED. In scope: tracked `*.py`, `*.sql`, `*.cypher` outside `tests/`, `docs/`
and `baml_shared/baml_client/`. `out_of_scope_candidates` lists everything else that looks like a
write (other suffixes, and file writes), so a narrowed scope stays visible.
"""

from __future__ import annotations

import argparse
import ast
import json
import re
import subprocess
import sys
from collections import Counter
from dataclasses import asdict, dataclass, field
from pathlib import Path

import yaml

IN_SCOPE_SUFFIXES = (".py", ".sql", ".cypher")
BACKENDS = ("postgres", "duckdb", "sqlite", "neo4j", "weaviate", "datahub", "restate", "sparql", "objectstore")
STORE_ID = re.compile(r"^(" + "|".join(BACKENDS) + r"):\S+$")
MAX_BYTES = 1_500_000
SKIP_SUFFIXES = (".fos", ".lock", ".duckdb", ".db", ".png", ".jpg", ".jpeg", ".svg", ".gif", ".ico",
                 ".pdf", ".zip", ".gz", ".whl", ".parquet", ".pyc")
DECLARATIONS = Path("policy") / "store_classes.yaml"


# --------------------------------------------------------------------------------------- data


@dataclass(frozen=True)
class WriteSite:
    path: str
    function: str
    line: int
    backend: str
    store: str | None
    reason: str


@dataclass(frozen=True)
class Candidate:
    path: str
    reason: str
    line: int = 0


# ------------------------------------------------------------------------------------- git/scope


def tracked_files(root: Path) -> list[str]:
    out = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, check=True)
    return [p for p in out.stdout.decode("utf-8", "replace").split("\0") if p]


def _skipped_by_path(p: str) -> bool:
    low = p.lower()
    parts = low.split("/")
    return (low.endswith(SKIP_SUFFIXES) or parts[-1] == "uv.lock" or parts[0] in ("dist", "assets")
            or "uv.lock" in parts[-1])


def _in_scope(p: str) -> bool:
    parts = p.split("/")
    if not p.endswith(IN_SCOPE_SUFFIXES) or _skipped_by_path(p):
        return False
    if parts[0] == "docs" or "tests" in parts[:-1] or p.startswith("baml_shared/baml_client/"):
        return False
    return True


def _read_checked(root: Path, p: str) -> tuple[str | None, str | None]:
    """(text, None) or (None, reason). The reason is one of `unreadable`, `oversize`, `binary`."""
    f = root / p
    try:
        if not f.is_file():
            return None, "unreadable"
        if f.stat().st_size > MAX_BYTES:
            return None, "oversize"
        data = f.read_bytes()
    except OSError:
        return None, "unreadable"
    if b"\0" in data[:4096]:
        return None, "binary"
    return data.decode("utf-8", "replace"), None


def _read(root: Path, p: str) -> str | None:
    return _read_checked(root, p)[0]


# --------------------------------------------------------------------------------- text rules

# A name is a run of pieces, so `audit_%s` / `audit_{}` stays one (computed) token, never `audit_`.
_PIECES = r'(?:\{\w*\}|%\(\w+\)s|%s|[\w\x00])+'
_NAME = (r'((?:"[^"]+"|' + _PIECES + r')'
         r'(?:\.(?:"[^"]+"|' + _PIECES + r'))?)')
_PG = [
    r"\bINSERT\s+INTO\s+" + _NAME,
    r"\bUPDATE\s+(?:ONLY\s+)?" + _NAME + r"\s+SET\b",
    r"\bDELETE\s+FROM\s+(?:ONLY\s+)?" + _NAME,
    r"\bCREATE\s+(?:UNLOGGED\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?" + _NAME,
    r"\bCOPY\s+" + _NAME + r"(?=\s*(?:\(|FROM\b|TO\b))",
    r"\bALTER\s+TABLE\s+(?:IF\s+EXISTS\s+)?(?:ONLY\s+)?" + _NAME,
    r"\bTRUNCATE\s+(?:TABLE\s+)?(?:ONLY\s+)?" + _NAME,
    r"\bDROP\s+TABLE\s+(?:IF\s+EXISTS\s+)?" + _NAME,
]
_PG_RE = [re.compile(r, re.I) for r in _PG]
_SQLISH_AFTER = re.compile(r"\s*(?:\(|VALUES\b|WHERE\b|SET\b|SELECT\b|;|$|RETURNING\b|ON\s+CONFLICT\b|USING\b|ADD\b|DROP\b)", re.I)


def _clean_table(tok: str) -> tuple[str | None, str]:
    if "\x00" in tok or "{" in tok or "%" in tok:
        return None, "computed"
    parts = [(x[1:-1] if x.startswith('"') else x.lower()) for x in re.findall(r'"[^"]+"|[^.]+', tok)]
    return ".".join(parts), "literal"


def sql_sites(text: str, backend: str = "postgres") -> list[tuple[str | None, str]]:
    found: list[tuple[str | None, str]] = []
    for rx in _PG_RE:
        for m in rx.finditer(text):
            first = m.group(0).split()[0]
            if not first.isupper() and not _SQLISH_AFTER.match(text, m.end()):
                continue  # lowercase prose ("delete from the list"), not a statement
            name, why = _clean_table(m.group(1))
            found.append((f"{backend}:{name}" if name else None, why))
    return found


_CY_CLAUSE = re.compile(r"\b(MERGE|CREATE)\b\s*(?:\w+\s*=\s*)?(?=\()", re.I)
_CY_END = re.compile(r"\b(MATCH|OPTIONAL|WITH|RETURN|SET|WHERE|UNWIND|MERGE|CREATE|DELETE|DETACH|CALL|ON|ORDER|"
                     r"LIMIT|REMOVE|FOREACH|USING|UNION)\b", re.I)
_CY_LAB = r"(?:\{\w*\}|%\(\w+\)s|%s|[\w`\x00])+"  # a run of pieces, as _PIECES
_CY_NODE = re.compile(r"\(\s*[\w\x00]*\s*((?::\s*" + _CY_LAB + r"\s*)+)")
_CY_REL = re.compile(r"\[\s*[\w\x00]*\s*:\s*(" + _CY_LAB + r"(?:\s*\|\s*:?" + _CY_LAB + r")*)")
_CY_SETLABEL = re.compile(r"\bSET\s+(\w+)\s*((?::\s*" + _CY_LAB + r")+)(?!\s*=)", re.I)
_CY_BIND = re.compile(r"\(\s*(\w+)\s*((?::\s*" + _CY_LAB + r"\s*)*)")
_CY_RELBIND = re.compile(r"\[\s*(\w+)\s*:\s*(" + _CY_LAB + r"(?:\s*\|\s*:?" + _CY_LAB + r")*)")
_CY_MARKER = re.compile(r"\b(?:MATCH|MERGE|UNWIND)\b")  # case-sensitive: lowercase prose is not a query
_CY_SETPROP = re.compile(r"\bSET\b")
_CY_SETVAR = re.compile(r"(?:^|,)\s*(\w+)\s*(?:\.[\w`]+\s*)?\+?=(?!=)")
_CY_DELETE = re.compile(r"\bDELETE\s+(\w+(?:\s*,\s*\w+)*)")
_CY_REMOVE = re.compile(r"\bREMOVE\b")
_CY_REMOVEVAR = re.compile(r"(?:^|,)\s*(\w+)\s*[.:]")
_CY_NOT_VARS = {"FROM", "WHERE", "DATA"}  # `DELETE FROM` is SQL, `DELETE WHERE/DATA` is SPARQL


def _label_site(tok: str, prefix: str) -> tuple[str | None, str]:
    tok = tok.strip().strip("`")
    if "\x00" in tok or "{" in tok or "%" in tok or not tok:
        return None, "computed"
    return f"neo4j:{prefix}{tok}", "literal"


def _cy_bindings(text: str) -> dict[str, list[tuple[str, str]]]:
    """Variable -> the (label token, prefix) pairs its node and relationship patterns bind."""
    bound: dict[str, list[tuple[str, str]]] = {}
    for m in _CY_BIND.finditer(text):
        labs = bound.setdefault(m.group(1), [])
        for lab in re.findall(r":\s*(" + _CY_LAB + r")", m.group(2)):
            if (lab, "") not in labs:
                labs.append((lab, ""))
    for m in _CY_RELBIND.finditer(text):
        labs = bound.setdefault(m.group(1), [])
        for t in re.split(r"\s*\|\s*:?", m.group(2)):
            if (t, "rel:") not in labs:
                labs.append((t, "rel:"))
    return bound


def _cy_segment(text: str, start: int) -> str:
    end = _CY_END.search(text, start)
    return text[start: end.start() if end else len(text)]


def _cy_var_sites(var: str, bound: dict[str, list[tuple[str, str]]]) -> list[tuple[str | None, str]]:
    labs = bound.get(var)
    if not labs:
        return [(None, "unbound-variable")]
    return [_label_site(lab, pre) for lab, pre in labs]


def cypher_sites(text: str) -> list[tuple[str | None, str]]:
    found: list[tuple[str | None, str]] = []
    for m in _CY_CLAUSE.finditer(text):
        end = _CY_END.search(text, m.end())
        clause = text[m.end(): end.start() if end else len(text)]
        for nm in _CY_NODE.finditer(clause):
            for lab in re.findall(r":\s*(" + _CY_LAB + r")", nm.group(1)):
                found.append(_label_site(lab, ""))
        for rm in _CY_REL.finditer(clause):
            for t in re.split(r"\s*\|\s*:?", rm.group(1)):
                found.append(_label_site(t, "rel:"))
    bound = _cy_bindings(text)
    for m in _CY_SETLABEL.finditer(text):
        if m.group(1) not in bound:
            continue  # `set whole: decision` in prose binds nothing: no node pattern names `whole`
        for lab in re.findall(r":\s*(" + _CY_LAB + r")", m.group(2)):
            found.append(_label_site(lab, ""))
    if _CY_MARKER.search(text):
        # A write through a variable lands in the labels that variable is bound to in this query.
        for m in _CY_SETPROP.finditer(text):
            for v in _CY_SETVAR.findall(_cy_segment(text, m.end())):
                found.extend(_cy_var_sites(v, bound))
        for m in _CY_DELETE.finditer(text):
            for v in re.split(r"\s*,\s*", m.group(1)):
                if v not in _CY_NOT_VARS:
                    found.extend(_cy_var_sites(v, bound))
        for m in _CY_REMOVE.finditer(text):
            for v in _CY_REMOVEVAR.findall(_cy_segment(text, m.end())):
                found.extend(_cy_var_sites(v, bound))
    uniq: list[tuple[str | None, str]] = []
    for f in found:
        if f not in uniq:
            uniq.append(f)
    return uniq


_SP_WRITE = re.compile(r"\b(?:INSERT\s+DATA|DELETE\s+DATA|INSERT\s*\{)", re.I)
_SP_GRAPH = re.compile(r"\bGRAPH\s*<([^>]*)>", re.I)
# Case-sensitive on purpose: `clear all the rows` in prose is not a graph update.
_SP_DELETE = re.compile(r"\bDELETE\s*\{|\bDELETE\s+WHERE\s*\{")
_SP_DROP = re.compile(r"\b(?:DROP|CLEAR)\s+(?:SILENT\s+)?(?:GRAPH\s*<([^>]*)>|(ALL|DEFAULT|NAMED)\b)")


def _graph_site(g: str) -> tuple[str | None, str]:
    return (None, "computed") if ("\x00" in g or "{" in g or "%" in g) else (f"sparql:{g}", "literal")


def sparql_sites(text: str) -> list[tuple[str | None, str]]:
    found: list[tuple[str | None, str]] = []
    graphs = _SP_GRAPH.findall(text)
    if _SP_WRITE.search(text):
        found += [_graph_site(g) for g in graphs] if graphs else [("sparql:default", "literal")]
    if _SP_DELETE.search(text):
        found += [_graph_site(g) for g in graphs] if graphs else [(None, "unscoped-graph")]
    for m in _SP_DROP.finditer(text):
        found.append(_graph_site(m.group(1)) if m.group(1) is not None else (None, "unscoped-graph"))
    uniq: list[tuple[str | None, str]] = []
    for f in found:
        if f not in uniq:
            uniq.append(f)
    return uniq


# ------------------------------------------------------------------------------------ AST rules


def _const_str(node: ast.AST | None, consts: dict[str, str]) -> str | None:
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        return consts.get(node.id)
    return None


def _joined_text(node: ast.JoinedStr) -> str:
    return "".join(v.value if isinstance(v, ast.Constant) and isinstance(v.value, str) else "\x00"
                   for v in node.values)


@dataclass
class _Scope:
    qual: str
    node: ast.AST
    cls: str | None
    nodes: list[ast.AST] = field(default_factory=list)


def _scopes(tree: ast.Module) -> list[_Scope]:
    out: list[_Scope] = []

    def visit(node: ast.AST, qual: str, cls: str | None) -> None:
        sc = _Scope(qual, node, cls)
        out.append(sc)
        stack = list(ast.iter_child_nodes(node))
        while stack:
            n = stack.pop()
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                visit(n, n.name if qual == "<module>" else f"{qual}.{n.name}", cls)
                continue
            if isinstance(n, ast.ClassDef):
                visit(n, n.name if qual == "<module>" else f"{qual}.{n.name}", n.name)
                continue
            sc.nodes.append(n)
            if not isinstance(n, ast.JoinedStr):
                stack.extend(ast.iter_child_nodes(n))

    visit(tree, "<module>", None)
    return out


def _callee(call: ast.Call) -> str:
    f = call.func
    return f.attr if isinstance(f, ast.Attribute) else f.id if isinstance(f, ast.Name) else ""


def _kw(call: ast.Call, name: str) -> ast.AST | None:
    return next((k.value for k in call.keywords if k.arg == name), None)


def _chain(node: ast.AST) -> tuple[ast.AST, list[str]]:
    """Root expression and the attribute names applied to it, innermost first."""
    attrs: list[str] = []
    while True:
        if isinstance(node, ast.Attribute):
            attrs.append(node.attr)
            node = node.value
        elif isinstance(node, ast.Call):
            node = node.func
        else:
            return node, attrs[::-1]


def _module_consts(tree: ast.Module) -> dict[str, str]:
    consts: dict[str, str] = {}
    for st in tree.body:
        if isinstance(st, ast.Assign) and isinstance(st.value, ast.Constant) and isinstance(st.value.value, str):
            for t in st.targets:
                if isinstance(t, ast.Name):
                    consts[t.id] = st.value.value
        elif (isinstance(st, ast.AnnAssign) and isinstance(st.target, ast.Name)
              and isinstance(st.value, ast.Constant) and isinstance(st.value.value, str)):
            consts[st.target.id] = st.value.value
    return consts


def _docstring_ids(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for n in ast.walk(tree):
        if isinstance(n, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            b = n.body
            if b and isinstance(b[0], ast.Expr) and isinstance(b[0].value, ast.Constant):
                ids.add(id(b[0].value))
    return ids


def _imports(tree: ast.AST) -> set[str]:
    mods: set[str] = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.Import):
            mods.update(a.name.split(".")[0] for a in n.names)
        elif isinstance(n, ast.ImportFrom) and n.module:
            mods.add(n.module.split(".")[0])
    return mods


def _site(path, fn, line, backend, res) -> WriteSite:
    return WriteSite(path, fn, line, backend, res[0], res[1])


def rule_sql(ctx: "_Ctx", sc: _Scope) -> list[WriteSite]:
    out: list[WriteSite] = []
    for n in sc.nodes:
        text = _text_of(n, ctx)
        if text is None or len(text) < 10:
            continue
        for res in sql_sites(text, ctx.sql_backend):
            out.append(_site(ctx.path, sc.qual, n.lineno, ctx.sql_backend, res))
    return out


def rule_cypher(ctx: "_Ctx", sc: _Scope) -> list[WriteSite]:
    out: list[WriteSite] = []
    for n in sc.nodes:
        text = _text_of(n, ctx)
        if text is None or len(text) < 8:
            continue
        for res in cypher_sites(text):
            out.append(_site(ctx.path, sc.qual, n.lineno, "neo4j", res))
    return out


def rule_sparql(ctx: "_Ctx", sc: _Scope) -> list[WriteSite]:
    out: list[WriteSite] = []
    for n in sc.nodes:
        text = _text_of(n, ctx)
        if text is None or len(text) < 8:  # `CLEAR ALL` is 9 characters
            continue
        for res in sparql_sites(text):
            out.append(_site(ctx.path, sc.qual, n.lineno, "sparql", res))
    return out


_WV_WRITES = {"insert", "insert_many", "update", "replace", "delete_by_id", "delete_many"}


def _is_collections_call(n: ast.AST, verb: str) -> bool:
    return (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == verb
            and isinstance(n.func.value, ast.Attribute) and n.func.value.attr == "collections")


def _wv_name(arg: ast.AST | None, ctx: "_Ctx") -> tuple[str | None, str]:
    s = _const_str(arg, ctx.consts)
    return (f"weaviate:{s}", "literal") if s else (None, "computed")


def rule_weaviate(ctx: "_Ctx", sc: _Scope) -> list[WriteSite]:
    out: list[WriteSite] = []
    bound: dict[str, ast.Call] = {}
    for n in sc.nodes:
        if isinstance(n, ast.Assign) and _is_collections_call(n.value, "get"):
            for t in n.targets:
                if isinstance(t, ast.Name):
                    bound[t.id] = n.value
        elif isinstance(n, ast.withitem) and _is_collections_call(n.context_expr, "get") and \
                isinstance(n.optional_vars, ast.Name):
            bound[n.optional_vars.id] = n.context_expr
    for n in sc.nodes:
        for verb in ("create", "delete"):  # delete empties a whole collection, as create makes one
            if _is_collections_call(n, verb) and (n.args or _kw(n, "name")):
                out.append(_site(ctx.path, sc.qual, n.lineno, "weaviate",
                                 _wv_name(n.args[0] if n.args else _kw(n, "name"), ctx)))
        if _is_collections_call(n, "delete_all"):
            out.append(WriteSite(ctx.path, sc.qual, n.lineno, "weaviate", None, "clear-all"))
        if not isinstance(n, ast.Attribute):
            continue
        if n.attr == "batch":
            base = n.value
        elif n.attr in _WV_WRITES and isinstance(n.value, ast.Attribute) \
                and n.value.attr == "data":
            base = n.value.value
        else:
            continue
        src = base if _is_collections_call(base, "get") else bound.get(base.id) if isinstance(base, ast.Name) else None
        if src is not None:
            out.append(_site(ctx.path, sc.qual, n.lineno, "weaviate",
                             _wv_name(src.args[0] if src.args else None, ctx)))
        elif n.attr != "batch" and ctx.weaviate_file:
            # A handle a function returned, a parameter, or `self.<attr>`: no collections.get(<name>)
            # to read, so the write is reported, not dropped, and no name is guessed.
            out.append(WriteSite(ctx.path, sc.qual, n.lineno, "weaviate", None, "untraced-handle"))
    return out


_URN_TYPE = re.compile(r"^urn:li:(\w+):")
_URN_PLATFORM = re.compile(r"dataPlatform:([\w-]+)")
_PLATFORM_FIRST = {"dataset", "mlModel", "mlModelGroup", "mlFeatureTable", "dataFlow"}


def _camel(snake: str) -> str:
    p = snake.split("_")
    return p[0] + "".join(x.capitalize() for x in p[1:])


def _urn_store(expr: ast.AST | None, ctx: "_Ctx", local: dict[str, ast.AST]) -> tuple[str | None, str]:
    if isinstance(expr, ast.Name) and expr.id in local:
        expr = local[expr.id]
    s = _const_str(expr, ctx.consts)
    if s is not None:
        t, p = _URN_TYPE.match(s), _URN_PLATFORM.search(s)
        if t and p:
            return f"datahub:{t.group(1)}@{p.group(1)}", "literal"
        return None, "computed"
    if isinstance(expr, ast.Call):
        m = re.fullmatch(r"make_(\w+)_urn", _callee(expr))
        if m:
            etype = _camel(m.group(1))
            plat = _kw(expr, "platform")
            if plat is None and etype in _PLATFORM_FIRST and expr.args:
                plat = expr.args[0]
            ps = _const_str(plat, ctx.consts)
            if ps:
                return f"datahub:{etype}@{ps}", "literal"
    return None, "computed"


def rule_datahub(ctx: "_Ctx", sc: _Scope) -> list[WriteSite]:
    out: list[WriteSite] = []
    local = {t.id: n.value for n in sc.nodes if isinstance(n, ast.Assign) for t in n.targets
             if isinstance(t, ast.Name)}
    for n in sc.nodes:
        if not isinstance(n, ast.Call):
            continue
        name = _callee(n)
        if name == "MetadataChangeProposalWrapper":
            urn = _kw(n, "entityUrn") or (n.args[0] if n.args else None)
            out.append(_site(ctx.path, sc.qual, n.lineno, "datahub", _urn_store(urn, ctx, local)))
        elif name in ("emit", "emit_mcp"):
            for a in n.args:
                direct = (isinstance(a, ast.Constant) and isinstance(a.value, str) and a.value.startswith("urn:li:")) \
                    or (isinstance(a, ast.Call) and re.fullmatch(r"make_\w+_urn", _callee(a)))
                if direct:
                    out.append(_site(ctx.path, sc.qual, n.lineno, "datahub", _urn_store(a, ctx, local)))
    return out


_RESTATE_KINDS = {"Service", "VirtualObject", "Workflow"}
_RESTATE_WRITES = ("set", "clear", "clear_all")


def _restate_services(tree: ast.Module) -> dict[str, str]:
    """Module variable -> service name, for `X = restate.Service("name")`-shaped assignments."""
    svc: dict[str, str] = {}
    for st in tree.body:
        if isinstance(st, ast.Assign) and isinstance(st.value, ast.Call) and _callee(st.value) in _RESTATE_KINDS:
            arg = st.value.args[0] if st.value.args else _kw(st.value, "name")
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                for t in st.targets:
                    if isinstance(t, ast.Name):
                        svc[t.id] = arg.value
    return svc


def _decorated_service(node: ast.AST, svcs: dict[str, str]) -> str | None:
    for d in getattr(node, "decorator_list", []):
        root, _ = _chain(d)
        if isinstance(root, ast.Name) and root.id in svcs:
            return svcs[root.id]
    return None


def _restate_reach(scopes: list[_Scope], svcs: dict[str, str]) -> dict[str, frozenset[str]]:
    """Scope -> the services whose handlers reach it, by calls within the module.

    A handler decorated by a service variable reaches its own body. A module-level function called
    by bare name from a scope that some services reach is reached by those services too, to a fixed
    point. A helper reached from two services writes both services' state, so it yields a site for
    each; a helper no handler reaches stays `unknown-service`. Calls through attributes, arguments
    or other modules are not followed: what is not followed is not derived."""
    top = {s.qual for s in scopes if isinstance(s.node, (ast.FunctionDef, ast.AsyncFunctionDef)) and "." not in s.qual}
    reach: dict[str, set[str]] = {}
    calls: dict[str, set[str]] = {}
    for s in scopes:
        own = _decorated_service(s.node, svcs)
        if own:
            reach.setdefault(s.qual, set()).add(own)
        calls[s.qual] = {n.func.id for n in s.nodes
                         if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in top}
    changed = True
    while changed:
        changed = False
        for caller, callees in calls.items():
            got = reach.get(caller)
            if not got:
                continue
            for callee in callees:
                have = reach.setdefault(callee, set())
                if not got <= have:
                    have |= got
                    changed = True
    return {k: frozenset(v) for k, v in reach.items() if v}


def rule_restate(ctx: "_Ctx", sc: _Scope) -> list[WriteSite]:
    out: list[WriteSite] = []
    svcs = sorted(ctx.reach.get(sc.qual, ()))
    for n in sc.nodes:
        if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                and n.func.attr in _RESTATE_WRITES
                and isinstance(n.func.value, ast.Name) and "ctx" in n.func.value.id.lower()
                and (n.args or _kw(n, "name") is not None or n.func.attr == "clear_all")):
            continue
        if not ctx.services:
            out.append(WriteSite(ctx.path, sc.qual, n.lineno, "restate", None, "no-service"))
            continue
        if not svcs:  # no handler reaches this scope: unknown-service, whatever the module holds
            out.append(WriteSite(ctx.path, sc.qual, n.lineno, "restate", None, "unknown-service"))
            continue
        if n.func.attr == "clear_all":
            for svc in svcs:
                out.append(WriteSite(ctx.path, sc.qual, n.lineno, "restate", f"restate:{svc}/*", "clear-all"))
            continue
        key = _const_str(n.args[0] if n.args else _kw(n, "name"), ctx.consts)
        for svc in svcs:
            if key:
                out.append(WriteSite(ctx.path, sc.qual, n.lineno, "restate", f"restate:{svc}/{key}", "literal"))
            else:
                out.append(WriteSite(ctx.path, sc.qual, n.lineno, "restate", f"restate:{svc}/*", "computed-key"))
    return out


def rule_objectstore(ctx: "_Ctx", sc: _Scope) -> list[WriteSite]:
    out: list[WriteSite] = []
    for n in sc.nodes:
        if isinstance(n, ast.Call) and _callee(n) == "put_object":
            b = _const_str(_kw(n, "Bucket"), ctx.consts)
            res = (f"objectstore:{b}", "literal") if b else (None, "computed")
            out.append(_site(ctx.path, sc.qual, n.lineno, "objectstore", res))
    return out


RULES = (rule_sql, rule_cypher, rule_sparql, rule_weaviate, rule_datahub, rule_restate, rule_objectstore)


@dataclass
class _Ctx:
    path: str
    consts: dict[str, str]
    docs: set[int]
    sql_backend: str
    services: dict[str, str]
    reach: dict[str, frozenset[str]] = field(default_factory=dict)
    weaviate_file: bool = False
    parts: set[int] = field(default_factory=set)


def _text_of(n: ast.AST, ctx: _Ctx) -> str | None:
    if id(n) in ctx.parts:
        return None  # an operand of `+`, `%` or `.format`: read as part of the whole build, never alone
    if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in ctx.docs:
        return n.value
    if isinstance(n, ast.JoinedStr):
        return _joined_text(n)
    if (isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Mod))) or _is_format(n):
        flat = _flatten(n)
        if flat is not None and flat.strip("\x00"):
            return flat
    return None


def _is_format(n: ast.AST) -> bool:
    return isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "format"


def _build_parts(tree: ast.AST) -> set[int]:
    """Ids of the operands of a string build (both sides of `+`, the template of `%`, the receiver of
    `.format`). Each is read only as part of its build, so `"INSERT INTO audit_" + t` is one computed
    site, never also a literal `audit_` from its left operand."""
    ids: set[int] = set()
    for n in ast.walk(tree):
        if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
            ids.update((id(n.left), id(n.right)))
        elif isinstance(n, ast.BinOp) and isinstance(n.op, ast.Mod):
            ids.add(id(n.left))
        elif _is_format(n):
            ids.add(id(n.func.value))
    return ids


def _flatten(n: ast.AST) -> str | None:
    """Text of a string built with `+`, `%` or `.format`, an unknown piece standing as NUL; None if the
    expression is not a string build. The unknown piece makes a table name computed, never a constant."""
    if isinstance(n, ast.Constant):
        return n.value if isinstance(n.value, str) else None
    if isinstance(n, ast.JoinedStr):
        return _joined_text(n)
    if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Add):
        left, right = _flatten(n.left), _flatten(n.right)
        if left is None and right is None:
            return None
        return (left if left is not None else "\x00") + (right if right is not None else "\x00")
    if isinstance(n, ast.BinOp) and isinstance(n.op, ast.Mod):
        return _flatten(n.left)
    if _is_format(n):
        return _flatten(n.func.value)
    return None


def _file_write_candidates(path: str, scopes: list[_Scope]) -> list[Candidate]:
    out: list[Candidate] = []
    for sc in scopes:
        for n in sc.nodes:
            if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "open":
                mode = n.args[1] if len(n.args) > 1 else _kw(n, "mode")
                if isinstance(mode, ast.Constant) and isinstance(mode.value, str) and set(mode.value) & set("wax"):
                    out.append(Candidate(path, "file-write", n.lineno))
    return out


def _analyse_py(path: str, text: str) -> tuple[list[WriteSite], list[Candidate]]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return [], [Candidate(path, "unparseable")]
    mods = _imports(tree)
    backend = "duckdb" if "duckdb" in mods else "sqlite" if "sqlite3" in mods else "postgres"
    scopes = _scopes(tree)
    services = _restate_services(tree)
    wv = "weaviate" in mods or any(isinstance(n, ast.Attribute) and n.attr == "collections"
                                   for sc in scopes for n in sc.nodes)
    ctx = _Ctx(path, _module_consts(tree), _docstring_ids(tree), backend, services,
               _restate_reach(scopes, services) if services else {}, wv, _build_parts(tree))
    sites: list[WriteSite] = []
    for sc in scopes:
        for rule in RULES:
            sites.extend(rule(ctx, sc))
    return sites, _file_write_candidates(path, scopes)


def _analyse_text(path: str, text: str) -> list[WriteSite]:
    backend = "postgres"
    out = [WriteSite(path, path, _line(text, 0), backend, s, why) for s, why in sql_sites(text, backend)]
    out += [WriteSite(path, path, 1, "neo4j", s, why) for s, why in cypher_sites(text)]
    return out


def _line(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


_CANDIDATE_KEYWORDS = re.compile(
    r"\bINSERT\s+INTO\b|\bUPDATE\s+\S+\s+SET\b|\bDELETE\s+FROM\b|\bCREATE\s+TABLE\b|\bINSERT\s+DATA\b|"
    r"\bTRUNCATE\s+(?:TABLE\s+)?\w|\bDROP\s+TABLE\b|"
    r"\bMERGE\s*\(|\bCREATE\s*\(|collections\.(?:create|get|delete|delete_all)\(|put_object\(|MetadataChangeProposal|"
    r"\bctx\.(?:set|clear|clear_all)\(|\b(?:DROP|CLEAR)\s+(?:SILENT\s+)?(?:GRAPH|ALL|DEFAULT|NAMED)\b")


def _analyse(root: Path) -> tuple[list[WriteSite], list[Candidate]]:
    sites: list[WriteSite] = []
    cands: list[Candidate] = []
    for p in tracked_files(root):
        if _skipped_by_path(p):
            continue
        if _in_scope(p):
            text, why = _read_checked(root, p)
            if text is None:
                cands.append(Candidate(p, why or "unreadable"))  # a skipped file is listed, never dropped
                continue
            if p.endswith(".py"):
                s, c = _analyse_py(p, text)
                sites += s
                cands += c
            else:
                sites += _analyse_text(p, text)
        elif p.split("/")[0] != "docs" and not p.endswith(IN_SCOPE_SUFFIXES):
            text = _read(root, p)
            if text is not None and _CANDIDATE_KEYWORDS.search(text):
                cands.append(Candidate(p, "write-keyword"))
    seen: set[tuple] = set()
    uniq: list[WriteSite] = []
    for s in sites:
        k = (s.path, s.function, s.line, s.store, s.reason)
        if k not in seen:
            seen.add(k)
            uniq.append(s)
    return uniq, cands


def derive_sites(root: Path) -> list[WriteSite]:
    return _analyse(Path(root))[0]


def out_of_scope_candidates(root: Path) -> list[Candidate]:
    return _analyse(Path(root))[1]


def derive_population(sites: list[WriteSite]) -> set[str]:
    return {s.store for s in sites if s.store is not None}


def underivable(sites: list[WriteSite]) -> list[WriteSite]:
    return [s for s in sites if s.store is None]


# ------------------------------------------------------------------------------- declarations

REPRODUCIBILITY = ("rebuildable", "stateful")
AUTHORITY = ("here", "upstream", "external system of record")
SYNC = ("none", "flush-up", "mirror-down", "write-back")
SHAPE_NAMES = {"of-record-elsewhere", "stateful-iagent-authored", "iagent-authored", "projection", "mirror"}
_ROW_KEYS = {"store", "reproducibility", "authority", "sync", "producer", "cite"}


class DeclarationError(ValueError):
    """A malformed declaration file. The CLI exits 2 on this and on nothing else."""


@dataclass(frozen=True)
class Declaration:
    store: str
    reproducibility: str
    authority: str
    sync: str
    producer: dict | None
    cite: str | None

    @property
    def external(self) -> bool:
        return bool(self.producer and "external" in self.producer)


def _function_exists(root: Path, spec: str) -> bool:
    if "::" not in spec:
        return False
    rel, fn = spec.split("::", 1)
    f = root / rel
    if not f.is_file():
        return False
    try:
        tree = ast.parse(f.read_text(encoding="utf-8", errors="replace"))
    except SyntaxError:
        return False
    body: list[ast.stmt] = tree.body
    node = None
    for part in fn.split("."):
        node = next((n for n in body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                     and n.name == part), None)
        if node is None:
            return False
        body = node.body
    return isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))


def load_declarations(path: Path, root: Path | None = None) -> list[Declaration]:
    path = Path(path)
    root = Path(root) if root else path.resolve().parent.parent
    try:
        doc = yaml.safe_load(path.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as e:
        raise DeclarationError(f"{path}: cannot read ({type(e).__name__})") from e
    if not isinstance(doc, dict) or doc.get("version") != 1 or not isinstance(doc.get("stores"), list):
        raise DeclarationError(f"{path}: want a mapping with `version: 1` and a `stores:` list")
    errors: list[str] = []
    rows: list[Declaration] = []
    seen: set[str] = set()
    for i, row in enumerate(doc["stores"]):
        before = len(errors)
        if not isinstance(row, dict):
            errors.append(f"row {i}: not a mapping")
            continue
        sid = row.get("store")
        tag = f"row {i} ({sid})"
        if "releasability" in row:
            errors.append(f"{tag}: `releasability` is RESERVED (ADR-0054 s6); a row may not set it")
        for k in row:
            if k not in _ROW_KEYS and k != "releasability":
                errors.append(f"{tag}: unknown key `{k}`")
        if not isinstance(sid, str) or not STORE_ID.match(sid):
            errors.append(f"{tag}: store id must be `<backend>:<name>` with backend in {list(BACKENDS)}")
        elif sid in seen:
            errors.append(f"{tag}: duplicate store")
        else:
            seen.add(sid)
        for fld, allowed in (("reproducibility", REPRODUCIBILITY), ("authority", AUTHORITY), ("sync", SYNC)):
            v = row.get(fld)
            if v in SHAPE_NAMES:
                errors.append(f"{tag}: `{v}` is a shape name, not a value of `{fld}` (ADR-0054 s2)")
            elif v not in allowed:
                errors.append(f"{tag}: `{fld}` must be one of {list(allowed)}, got {v!r}")
        prod = row.get("producer")
        if prod in (None, "none"):
            prod = None
        elif not isinstance(prod, dict) or set(prod) not in ({"here"}, {"external"}):
            errors.append(f"{tag}: `producer` must be exactly one of `here:` or `external:`")
            prod = None
        elif "here" in prod and not _function_exists(root, str(prod["here"])):
            errors.append(f"{tag}: producer `here: {prod['here']}` names no function in the tree")
        elif "external" in prod and not re.match(r"^[\w.-]+/\S+$", str(prod["external"])):
            errors.append(f"{tag}: `external:` must be `<repo>/<path>`")
        if row.get("reproducibility") == "rebuildable" and prod is None:
            errors.append(f"{tag}: `rebuildable` requires a producer (2026-09-16 amendment s2)")
        if row.get("sync") == "write-back" and not row.get("cite"):
            errors.append(f"{tag}: `write-back` requires a `cite` (ADR-0054 s3)")
        if len(errors) == before:
            rows.append(Declaration(sid, row["reproducibility"], row["authority"], row["sync"], prod,
                                    row.get("cite")))
    if errors:
        raise DeclarationError("; ".join(errors))
    return rows


# --------------------------------------------------------------------------------------- census


@dataclass
class CensusReport:
    population: set[str]
    classified: set[str]
    unclassified: dict[str, list[WriteSite]]
    phantoms: list[str]
    external_only: list[str]
    refused: list[tuple[str, str]]
    underivable: list[WriteSite]
    out_of_scope_candidates: list[Candidate]
    sites: list[WriteSite] = field(default_factory=list)


def census(root: Path, declarations: list[Declaration]) -> CensusReport:
    sites, cands = _analyse(Path(root))
    pop = derive_population(sites)
    declared = {d.store: d for d in declarations}
    unclassified: dict[str, list[WriteSite]] = {}
    for s in sites:
        if s.store is not None and s.store not in declared:
            unclassified.setdefault(s.store, []).append(s)
    phantoms, external_only, refused = [], [], []
    for sid, d in sorted(declared.items()):
        if sid not in pop:
            (external_only if d.external else phantoms).append(sid)
        if d.reproducibility == "rebuildable" and d.producer is None:
            refused.append((sid, "rebuildable with no producer"))
        if d.reproducibility == "stateful" and d.producer is None:
            refused.append((sid, "stateful with `producer: none`"))
    return CensusReport(pop, pop & set(declared), unclassified, phantoms, external_only, refused,
                        underivable(sites), cands, sites)


# ------------------------------------------------------------------------------------------ CLI


def _by_backend(stores) -> Counter:
    return Counter(s.split(":", 1)[0] for s in stores)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m iagent.store_census")
    ap.add_argument("--root", default=".")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)
    root = Path(args.root).resolve()
    try:
        decls = load_declarations(root / DECLARATIONS, root)
    except DeclarationError as e:
        print(f"MALFORMED DECLARATION: {e}", file=sys.stderr)
        return 2
    rep = census(root, decls)
    reasons = Counter(s.reason for s in rep.underivable)
    if args.json:
        print(json.dumps({
            "population": sorted(rep.population), "classified": sorted(rep.classified),
            "unclassified": {k: [asdict(s) for s in v] for k, v in sorted(rep.unclassified.items())},
            "phantoms": rep.phantoms, "external_only": rep.external_only, "refused": rep.refused,
            "underivable": [asdict(s) for s in rep.underivable],
            "out_of_scope_candidates": [asdict(c) for c in rep.out_of_scope_candidates],
        }, indent=1))
        return 0
    print(f"population: {len(rep.population)} stores; by backend: {dict(sorted(_by_backend(rep.population).items()))}")
    print(f"classified: {len(rep.classified)}; unclassified: {len(rep.unclassified)} (label first: reported, not gated)")
    print(f"phantoms: {len(rep.phantoms)} {rep.phantoms}")
    print(f"declared external door, not checkable here: {len(rep.external_only)} {rep.external_only}")
    print(f"refused: {len(rep.refused)} {rep.refused}")
    print(f"underivable sites: {len(rep.underivable)}; reasons: {dict(reasons.most_common())}")
    print(f"out-of-scope candidates: {len(rep.out_of_scope_candidates)}")
    for st in sorted(rep.unclassified):
        print(f"  unclassified {st}  ({len(rep.unclassified[st])} sites)")
    for s in rep.underivable:
        print(f"  underivable {s.path}:{s.line} {s.function} [{s.backend}] {s.reason}")
    for c in rep.out_of_scope_candidates:
        print(f"  candidate {c.path}:{c.line} {c.reason}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
