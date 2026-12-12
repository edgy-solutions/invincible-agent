#!/usr/bin/env python
"""Generate OpenDDIL's capability file from the registry of declared actions.

    uv run python scripts/generate_capability_file.py            # write policy/generated/...
    uv run python scripts/generate_capability_file.py --check    # diff against the committed file

THE VERB LIST IS NEVER HAND-KEPT (architect, 12-06). Every verb row comes from
`iagent_pure.registration_sites.registered_verbs`, the same registry the route census reads.
Every Protocol row comes from an AST read of the installed `iagent_mesh` package.

EACH ACTION DECLARES ITS CAPABILITY where it is declared (architect, 12-07); the registry reads
it. `policy/capabilities.yaml` holds only the ids, the SDK Protocols' grouping (declared in the
SDK repo) and `not_yet_released`. The generator is the loader that refuses (non-zero exit, no
file written): an action with no capability, two declarations that disagree, an unknown id, a
`none` with no reason, a not-yet-released name the installed package already has, a Protocol the
map omits or invents, a duplicated id, or a registry file whose verbs it could not read.

Nothing in iagent's runtime reads the output; it is for OpenDDIL.
"""
from __future__ import annotations

import argparse
import ast
import difflib
import importlib.metadata
import importlib.util
import sys
from pathlib import Path

import yaml

_REPO = Path(__file__).resolve().parents[1]
if str(_REPO / "src") not in sys.path:
    sys.path.insert(0, str(_REPO / "src"))

from iagent_pure.registration_sites import registered_verbs  # noqa: E402

MAP = _REPO / "policy" / "capabilities.yaml"
OUT = _REPO / "policy" / "generated" / "capabilities.openddil.yaml"
_SDK_MODULES = ("interfaces", "systems_of_record")
NONE = "none"


class GenerationError(Exception):
    """The map and the sources disagree; nothing is written."""


class _UniqueKeyLoader(yaml.SafeLoader):
    """safe_load, except a key given twice in one mapping is refused (plain YAML keeps the last)."""


def _unique_mapping(loader: _UniqueKeyLoader, node: yaml.MappingNode, deep: bool = False):
    seen: "set" = set()
    for key_node, _ in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in seen:
            raise GenerationError(f"key given twice in the map: {key!r} (line {key_node.start_mark.line + 1})")
        seen.add(key)
    return loader.construct_mapping(node, deep)


_UniqueKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _unique_mapping)


def sdk_protocols() -> "dict[str, str]":
    """Protocol class name -> `iagent_mesh/<module>.py`, by AST (the modules are never imported)."""
    spec = importlib.util.find_spec("iagent_mesh")
    if spec is None or not spec.submodule_search_locations:
        raise GenerationError("iagent_mesh is not installed: cannot find its Protocols")
    pkg = Path(next(iter(spec.submodule_search_locations)))
    out: "dict[str, str]" = {}
    for mod in _SDK_MODULES:
        tree = ast.parse((pkg / f"{mod}.py").read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and any(_is_protocol(b) for b in node.bases):
                out[node.name] = f"iagent_mesh/{mod}.py"
    return out


def _is_protocol(base: ast.expr) -> bool:
    if isinstance(base, ast.Subscript):
        base = base.value
    return (isinstance(base, ast.Name) and base.id == "Protocol") or (
        isinstance(base, ast.Attribute) and base.attr == "Protocol")


def build(repo: Path = _REPO, map_path: "Path | None" = None, *, registry=None,
          protocols: "dict[str, str] | None" = None) -> str:
    """The generated file's text, or GenerationError. `registry`/`protocols` are injectable."""
    reg = registry if registry is not None else registered_verbs(repo)
    if reg.unresolved_without_resolver:
        raise GenerationError(
            f"registry files with a computed verb and no resolver: {reg.unresolved_without_resolver}")
    protos = sdk_protocols() if protocols is None else protocols
    m = yaml.load((map_path or repo / "policy" / "capabilities.yaml").read_text(encoding="utf-8"),
                  Loader=_UniqueKeyLoader) or {}
    caps = m.get("capabilities") or []
    ids = [c["id"] for c in caps]
    dup = sorted({i for i in ids if ids.count(i) > 1})
    if dup:
        raise GenerationError(f"capability id declared twice: {dup}")
    pmap = m.get("protocols") or {}
    nyr = m.get("not_yet_released") or []

    if reg.undeclared:
        raise GenerationError("action(s) declared with no capability: " + "; ".join(
            f"{v} ({f})" for v, f in reg.undeclared))
    if reg.conflicting:
        raise GenerationError("verb(s) declared with conflicting capabilities: " + "; ".join(
            f"{v} ({', '.join(fs)})" for v, fs in reg.conflicting))
    vcap = {v: reg.capabilities[v] for v in reg.verbs}
    bad = sorted(v for v, (c, why) in vcap.items() if c == NONE and not (why or "").strip())
    if bad:
        raise GenerationError("verb(s) declared `none` with no reason: " + "; ".join(
            f"{v} ({reg.verbs[v]})" for v in bad))
    bad = sorted(v for v, (c, why) in vcap.items() if c != NONE and why)
    if bad:
        raise GenerationError("verb(s) give a reason for a capability other than `none`: " + "; ".join(
            f"{v} ({reg.verbs[v]})" for v in bad))
    unknown = sorted((v, reg.verbs[v], c) for v, (c, _) in vcap.items() if c != NONE and c not in ids)
    if unknown:
        raise GenerationError("verb(s) declare an unknown capability id: " + "; ".join(
            f"{v} ({f}): {c!r}" for v, f, c in unknown))
    released = sorted(r["name"] for r in nyr if r["name"] in protos)
    if released:
        raise GenerationError(
            f"not_yet_released name(s) now in the installed package: {released}; "
            "move them to `protocols:` in policy/capabilities.yaml")
    missing = sorted(set(protos) - set(pmap))
    if missing:
        raise GenerationError(f"SDK Protocol(s) missing from the map: {missing}")
    extra = sorted(set(pmap) - set(protos))
    if extra:
        raise GenerationError(f"map names Protocol(s) that were not found: {extra}")
    unknown = sorted({c for c in pmap.values() if c != NONE} - set(ids))
    if unknown:
        raise GenerationError(f"capability id(s) used but not declared: {unknown}")
    unknown = sorted({r["capability"] for r in nyr} - set(ids))
    if unknown:
        raise GenerationError(f"capability id(s) used but not declared: {unknown}")

    services = []
    for v in reg.verbs:
        row = {"kind": "verb", "name": v, "capability": vcap[v][0], "source": reg.verbs[v]}
        if vcap[v][0] == NONE:
            row["reason"] = vcap[v][1].strip()
        services.append(row)
    services += [{"kind": "protocol", "name": p, "capability": pmap[p], "source": protos[p]}
                 for p in protos]
    services.sort(key=lambda r: (r["kind"], r["name"]))
    not_yet = sorted(({"kind": "protocol", "name": r["name"], "capability": r["capability"],
                       "source": r["source"]} for r in nyr), key=lambda r: r["name"])
    header = (
        "# GENERATED. DO NOT EDIT.\n"
        "# generated-by: scripts/generate_capability_file.py\n"
        "# source: iagent_pure.registration_sites.registered_verbs\n"
        f"# iagent_mesh: {importlib.metadata.version('iagent_mesh')}\n"
        "# capabilities: declared on each action\n"
        "# ids, SDK Protocols and not-yet-released: policy/capabilities.yaml\n")
    body = yaml.safe_dump({"capabilities": [{"id": c["id"], "title": c["title"]} for c in caps],
                           "services": services}, sort_keys=False, allow_unicode=True, width=1000)
    nbody = yaml.safe_dump({"not_yet_released": not_yet}, sort_keys=False, allow_unicode=True,
                           width=1000)
    return (header + body + "\n# Absent from the pinned release (iagent_mesh above); named by the SDK\n"
            "# source. Not services of this release.\n" + nbody)


def check(repo: Path = _REPO, out_path: "Path | None" = None, **kw) -> "list[str]":
    """Lines that differ between the regenerated text and the committed file (empty = same)."""
    want = build(repo, **kw)
    path = out_path or repo / "policy" / "generated" / "capabilities.openddil.yaml"
    have = path.read_text(encoding="utf-8") if path.exists() else ""
    if want == have:
        return []
    return list(difflib.unified_diff(have.splitlines(), want.splitlines(), "committed", "regenerated",
                                     lineterm="", n=0))[:20]


def main(argv: "list[str] | None" = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--check", action="store_true", help="diff against the committed file")
    args = ap.parse_args(argv)
    try:
        if args.check:
            diff = check(_REPO, OUT)
            if diff:
                print("capability file differs from the registry:\n" + "\n".join(diff), file=sys.stderr)
                return 1
            print("capability file is current")
            return 0
        text = build()
    except GenerationError as e:
        print(f"capability file NOT written: {e}", file=sys.stderr)
        return 1
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text, encoding="utf-8", newline="\n")
    print(f"wrote {OUT.relative_to(_REPO)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
