"""Read every registration the repo declares, and the ontology, into the co-offer map.

    uv run python -I scripts/offered_palette.py --out palette.json [--repo .]

Written for `tests/routing/test_co_offered_actions_share_no_phrasing.py`, which runs it in a child
process: it imports every registering engine and sets the sandbox's overlay variables, and neither
may leak into the rest of a test session. The JSON also serves anyone who needs the offered set of
one (domain, class) cell without asking a store.

HOW A REGISTRATION IS READ. `iagent_pure.registration_sites` finds every call to the helper (aliases
included) by AST, as every other seal over the population does. This script then EVALUATES the
call's `verb`, `input_uri`, `domains`, `verb_synonyms`, `slots` and `offered` keywords, once per
iteration of each enclosing `for` loop. A name is looked up in this order: the loop's bindings,
the latest assignment or import of it in an enclosing function above the call, then the module.
The module is imported when it can be. When it cannot (its generated client is not built here),
its module-level assignments and imports are evaluated instead, reading a `try:` arm's body.

TWO THINGS ARE SET, BECAUSE THE SANDBOX SETS THEM:

- the finance overlays: the sample and sandbox `measure_verbs` rows and the overlays they need,
  as the sandbox's values point engine-fin at them;
- graph_host's rows: it fills `_LOADED` at boot. Here it is filled from the composed manifests
  under `policy/graphs/`, without compiling a graph.

NOTHING IS DROPPED. A call that cannot be evaluated, or a loop that yields no registration, is
written to `unread`. The test reds on it, because a registration nobody read is a verb that
passes by being absent.
"""
from __future__ import annotations

import argparse
import ast
import builtins
import importlib
import json
import os
import sys
from pathlib import Path

FIELDS = ("verb", "input_uri", "domains", "verb_synonyms", "slots", "offered")
NAMESPACES = {"mesh:": "http://invincible-agent/mesh#", "fin:": "http://invincible-agent/fin#"}
UNIVERSAL = "http://invincible-agent/mesh#universalReferent"
#: The ontology narrowing walks: every module the prime loads, plus engine O's own MRO module.
ONTOLOGY = ("setup/ontologies/*.ttl", "agent_fleet/ontology_service/iof_mro.ttl")


def sandbox_environment(repo: Path) -> None:
    ov = repo / "policy" / "overlays"
    os.environ.setdefault("MESH_REGISTER_ON_STARTUP", "false")
    os.environ["GRAPH_POLICY_DIR"] = str(repo / "policy" / "graphs")
    os.environ["MEASURE_VERB_OVERLAY_DIRS"] = os.pathsep.join(
        str(ov / d / "measure_verbs") for d in ("sample", "sandbox"))
    os.environ["FIN_CALENDAR_OVERLAY_DIRS"] = str(ov / "sample" / "fin_calendar")
    os.environ["FIN_EXPORT_PROFILE_OVERLAY_DIRS"] = str(ov / "sample" / "fin_export_profiles")
    os.environ["FIN_VARIANCE_SELECTION_OVERLAY_DIRS"] = str(ov / "sample" / "fin_variance_selection")
    os.environ["FIN_INSTANCE_OVERLAY_DIRS"] = str(ov / "sandbox" / "fin_instances")


def full(iri: str) -> str:
    for prefix, ns in NAMESPACES.items():
        if iri.startswith(prefix):
            return ns + iri[len(prefix):]
    return iri


def local(iri: str) -> str:
    return iri.split(":", 1)[-1].split("#")[-1].split("/")[-1]


def module_name(rel: str) -> str:
    m = rel[:-3].replace("/", ".")
    return m[4:] if m.startswith("src.") else m


def _flat(stmts):
    for s in stmts:
        if isinstance(s, ast.Try):
            yield from _flat(s.body)          # the package-first arm
        elif isinstance(s, ast.If):
            yield from _flat(s.body)
        else:
            yield s


def _binds(node: ast.AST, name: str) -> bool:
    if isinstance(node, ast.Assign):
        return any(isinstance(t, ast.Name) and t.id == name for tg in node.targets for t in ast.walk(tg))
    if isinstance(node, ast.AnnAssign):
        return isinstance(node.target, ast.Name) and node.target.id == name and node.value is not None
    if isinstance(node, (ast.Import, ast.ImportFrom)):
        return any((a.asname or a.name.split(".")[0]) == name for a in node.names)
    return False


class Scope(dict):
    """Name lookup for one evaluation; see the module docstring for the order."""

    def __init__(self, binds, funcs, line, tree, module_globals, package):
        super().__init__(binds)
        self.funcs, self.line, self.tree, self.g, self.package = funcs, line, tree, module_globals, package

    def __missing__(self, name):
        for fn in reversed(self.funcs):
            node = self._latest(list(ast.walk(fn)), name, self.line)
            if node is not None:
                return self._value(node, name)
        if self.g is not None and name in self.g:
            return self.g[name]
        if hasattr(builtins, name):
            return getattr(builtins, name)
        if self.g is None:
            node = self._latest(list(_flat(self.tree.body)), name, 10**9)
            if node is not None:
                return self._value(node, name)
        raise KeyError(name)

    @staticmethod
    def _latest(nodes, name, line):
        best = None
        for n in nodes:
            if getattr(n, "lineno", 10**9) < line and _binds(n, name):
                best = n
        return best

    def _value(self, node, name):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            for a in node.names:
                if (a.asname or a.name.split(".")[0]) != name:
                    continue
                if isinstance(node, ast.Import):
                    return importlib.import_module(a.name)
                m = (importlib.import_module("." * node.level + (node.module or ""), self.package)
                     if node.level else importlib.import_module(node.module))
                return getattr(m, a.name) if hasattr(m, a.name) else importlib.import_module(f"{m.__name__}.{a.name}")
        value = evaluate(node.value, self)
        target = node.targets[0] if isinstance(node, ast.Assign) else node.target
        if isinstance(target, ast.Name):
            return value
        for t, v in zip(target.elts, value):
            if isinstance(t, ast.Name) and t.id == name:
                return v
        raise KeyError(name)


def evaluate(node: ast.AST, scope: Scope):
    glob = scope.g if scope.g is not None else {"__builtins__": builtins}
    return eval(compile(ast.Expression(node), "<declaration>", "eval"), glob, scope)  # noqa: S307


def _fill_graph_rows(g: dict) -> None:
    """graph_host: `_LOADED` holds (manifest, compiled graph) per ratified row, filled at boot."""
    g["_LOADED"] = {m.graph_id: (m, None) for m in g["compose"](g["GRAPH_POLICY_DIR"], g["GRAPH_OVERLAY_DIRS"])}


#: A module whose registrations iterate state its boot fills. Named per file, and the test reds
#: if a named file stops registering, so a stale entry cannot linger.
BOOT_STATE = {"agent_fleet/graph_host/main.py": _fill_graph_rows}


def read_registrations(repo: Path) -> "tuple[list[dict], list[dict]]":
    from iagent_pure import registration_sites as rs

    rows: "list[dict]" = []
    unread: "list[dict]" = []
    for path in rs.python_files(repo / "agent_fleet", repo / "src"):
        text = path.read_text(encoding="utf-8", errors="replace")
        if rs._HELPER not in text:
            continue
        rel = path.relative_to(repo).as_posix()
        tree = ast.parse(text)
        names = rs._local_names(tree)
        calls = [n for n in ast.walk(tree) if isinstance(n, ast.Call) and n.keywords
                 and (getattr(n.func, "id", None) or getattr(n.func, "attr", None)) in names]
        if not calls:
            continue
        parents = {c: n for n in ast.walk(tree) for c in ast.iter_child_nodes(n)}
        try:
            g = vars(importlib.import_module(module_name(rel)))
            mode = "import"
        except Exception as e:  # noqa: BLE001 - the reason is reported, and the static read follows
            g, mode = None, f"static ({type(e).__name__})"
        if rel in BOOT_STATE:
            try:
                BOOT_STATE[rel](g)
            except Exception as e:  # noqa: BLE001
                unread.append({"site": rel, "mode": mode, "why": f"boot state: {type(e).__name__}: {e}"[:300]})
                continue
        package = module_name(rel).rsplit(".", 1)[0]
        for call in calls:
            loops, funcs, p = [], [], parents.get(call)
            while p is not None:
                if isinstance(p, ast.For):
                    loops.insert(0, p)
                if isinstance(p, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    funcs.insert(0, p)
                p = parents.get(p)
            kw = {k.arg: k.value for k in call.keywords if k.arg in FIELDS}

            def bindings(i, env, loops=loops, funcs=funcs, tree=tree, g=g, package=package):
                if i == len(loops):
                    yield dict(env)
                    return
                lp = loops[i]
                for item in list(evaluate(lp.iter, Scope(env, funcs, lp.lineno, tree, g, package))):
                    nxt = dict(env)

                    def bind(t, v):
                        if isinstance(t, ast.Name):
                            nxt[t.id] = v
                        else:
                            for tt, vv in zip(t.elts, v):
                                bind(tt, vv)
                    bind(lp.target, item)
                    yield from bindings(i + 1, nxt)

            site = f"{rel}:{call.lineno}"
            try:
                n = 0
                for env in bindings(0, {}):
                    scope = Scope(env, funcs, call.lineno, tree, g, package)
                    rec = {"site": site, "mode": mode}
                    for f, node in kw.items():
                        rec[f] = evaluate(node, scope)
                    rows.append(rec)
                    n += 1
                if n == 0:
                    unread.append({"site": site, "mode": mode, "why": "its loop yielded no registration"})
            except Exception as e:  # noqa: BLE001
                unread.append({"site": site, "mode": mode, "why": f"{type(e).__name__}: {e}"[:300]})
    return rows, unread


def read_ontology(repo: Path) -> "tuple[dict[str, list[str]], list[str], list[str]]":
    import rdflib
    from rdflib.namespace import OWL, RDF, RDFS

    graph = rdflib.Graph()
    files = sorted(p for pattern in ONTOLOGY for p in repo.glob(pattern))
    for ttl in files:
        graph.parse(ttl, format="turtle")
    parents: "dict[str, set[str]]" = {}
    for s, o in graph.subject_objects(RDFS.subClassOf):
        if isinstance(o, rdflib.URIRef):
            parents.setdefault(str(s), set()).add(str(o))
    classes = {str(s) for s in graph.subjects(RDF.type, OWL.Class)}
    universal = {str(s) for s in graph.subjects(rdflib.URIRef(UNIVERSAL), rdflib.Literal(True))}
    return {k: sorted(v) for k, v in parents.items()}, sorted(classes), sorted(universal)


def declarations(rows: "list[dict]"):
    from iagent_pure.offered_together import Declaration

    out = []
    for r in rows:
        slots = r.get("slots") or []
        out.append(Declaration(
            verb=local(r["verb"]),
            input_uri=full(r["input_uri"]),
            domains=tuple(r.get("domains") or ()),
            referents=tuple(full(s["referent"]) for s in slots
                            if isinstance(s, dict) and s.get("referent") and s.get("required")),
            phrasings=frozenset(r.get("verb_synonyms") or ()),
            offered=r.get("offered") is not False,
            source=r["site"],
        ))
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    repo = args.repo.resolve()
    sys.path[:0] = [str(repo), str(repo / "src")]
    sandbox_environment(repo)

    from iagent_pure.offered_together import palette

    rows, unread = read_registrations(repo)
    parents, classes, universal = read_ontology(repo)
    decls = declarations(rows)
    pal = palette(decls, parents, universal, classes)
    key = "~".join
    args.out.write_text(json.dumps({
        "declarations": [dict(verb=d.verb, input_uri=d.input_uri, domains=list(d.domains),
                              referents=list(d.referents), phrasings=sorted(d.phrasings),
                              offered=d.offered, source=d.source) for d in decls],
        "unread": unread,
        "universal": universal,
        "co_offered": {key(p): sorted(map(list, cells)) for p, cells in sorted(pal.co_offered.items())},
        "shared": {key(p): sorted(words) for p, words in sorted(pal.shared.items())},
    }, indent=1), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
