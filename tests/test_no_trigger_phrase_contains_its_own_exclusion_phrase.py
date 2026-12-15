"""No shipped verb declaration gives a trigger phrase that contains its own exclusion phrase.

WHAT IT GUARDS. A verb declaration lists trigger phrases (`synonyms`) and exclusion phrases
(`anti_synonyms`). No trigger phrase may contain one of its own exclusion phrases, or be contained
in one, unless the exact (verb, trigger, exclusion) triple is declared in ALLOWLIST below with its
reason.

WHY. Such a declaration claims and disowns the same words. The case found was
`mesh:draftRiskAssessment`, whose trigger phrase "who has to accept this risk" contained its
exclusion phrase "accept this risk". A verb that drafts cannot accept a risk.

WHAT IT DOES NOT DO. The routing penalty is a word-level overlap (`_anti_synonym_overlap` in
`agent_fleet/ontology_service/main.py`), so this seal does not predict routing. It only keeps a
declaration from contradicting itself.

SCOPE. `agent_fleet` sources and `policy` YAML, read statically with `ast` and `yaml`; never
`tests/`, so fixtures are out of scope. It also skips every dotted directory (an engine's own
`.venv`, a tool cache) and every `site-packages` or `node_modules` directory, so installed
packages are out of scope.

Run: uv run --frozen pytest tests/test_no_trigger_phrase_contains_its_own_exclusion_phrase.py -v
"""
from __future__ import annotations

import ast
from pathlib import Path
from typing import NamedTuple

import yaml

REPO = Path(__file__).resolve().parents[1]


class Decl(NamedTuple):
    path: str
    verb: str
    synonyms: list
    anti_synonyms: list


# Each key is an exact (verb, trigger, exclusion) triple; the value names the neighbouring verb
# whose phrasing the exclusion marks.
ALLOWLIST: dict[tuple[str, str, str], str] = {
    ("mesh:finEacComparison", "what is the eac spread", "what is the eac"):
        "the exclusion marks the bare 'what is the eac' question, which belongs to the neighbour "
        "mesh:finEacCalculation; only the 'spread' question is the comparison.",
    ("finFlowActualCost", "actual cost flow", "actual cost flow for a period"):
        "the exclusion marks the per-period question, which belongs to the neighbour "
        "finFlowActualCostForPeriod (fin_flow_acwp_for_period.yaml).",
    ("finToCompletePerformanceIndex", "TCPI", "CPI"):
        "the exclusion marks the plain CPI question, which belongs to the neighbour "
        "mesh:finPerformanceIndices; TCPI is a different index.",
}


def _lits(node):
    if isinstance(node, (ast.List, ast.Tuple)):
        return [e.value for e in node.elts if isinstance(e, ast.Constant) and isinstance(e.value, str)]
    return None


def _shipped(root: Path, p: Path) -> bool:
    # Skips every dotted directory (an engine's own .venv, a tool cache) and every site-packages
    # or node_modules directory: installed packages are not shipped declarations.
    return not any(part.startswith(".") or part in ("site-packages", "node_modules")
                   for part in p.relative_to(root).parts)


def _py_declarations(root: Path) -> list[Decl]:
    out: list[Decl] = []
    for p in sorted((root / "agent_fleet").rglob("*.py")):
        if not _shipped(root, p):
            continue
        try:
            tree = ast.parse(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        rel = p.relative_to(root).as_posix()
        for n in ast.walk(tree):
            pairs: dict = {}
            if isinstance(n, ast.Dict):
                for k, v in zip(n.keys, n.values):
                    if isinstance(k, ast.Constant) and k.value in ("synonyms", "anti_synonyms", "verb"):
                        pairs[k.value] = v.value if isinstance(v, ast.Constant) else _lits(v)
            elif isinstance(n, ast.Call):
                names = {"verb_synonyms": "synonyms", "verb_anti_synonyms": "anti_synonyms",
                         "synonyms": "synonyms", "anti_synonyms": "anti_synonyms",
                         "verb_iri": "verb", "verb": "verb"}
                for kw in n.keywords:
                    if kw.arg in names:
                        key = names[kw.arg]
                        if key == "verb" and "verb" in pairs and kw.arg == "verb":
                            continue  # verb_iri wins over verb
                        pairs[key] = kw.value.value if isinstance(kw.value, ast.Constant) else _lits(kw.value)
            syn, anti = pairs.get("synonyms"), pairs.get("anti_synonyms")
            if isinstance(syn, list) and isinstance(anti, list):
                out.append(Decl(rel, str(pairs.get("verb")), syn, anti))
    return out


def _yaml_declarations(root: Path) -> list[Decl]:
    out: list[Decl] = []
    for p in sorted((root / "policy").rglob("*.yaml")):
        if not _shipped(root, p):
            continue
        try:
            d = yaml.safe_load(p.read_text(encoding="utf-8"))
        except Exception:
            continue
        rel = p.relative_to(root).as_posix()
        for e in (d if isinstance(d, list) else [d]):
            if (isinstance(e, dict) and isinstance(e.get("synonyms"), list)
                    and isinstance(e.get("anti_synonyms"), list)):
                out.append(Decl(rel, str(e.get("verb") or e.get("fn") or e.get("id")),
                                e["synonyms"], e["anti_synonyms"]))
    return out


def declarations(root: Path) -> list[Decl]:
    return _py_declarations(root) + _yaml_declarations(root)


def containments(root: Path) -> list[tuple[str, str, str, str]]:
    rows = []
    for d in declarations(root):
        for s in d.synonyms:
            for a in d.anti_synonyms:
                if isinstance(s, str) and isinstance(a, str) and (
                        a.lower() in s.lower() or s.lower() in a.lower()):
                    rows.append((d.path, d.verb, s, a))
    return rows


def undeclared(root: Path) -> list[tuple[str, str, str, str]]:
    return [r for r in containments(root) if (r[1], r[2], r[3]) not in ALLOWLIST]


def test_NO_SHIPPED_TRIGGER_PHRASE_CONTAINS_ITS_OWN_EXCLUSION_PHRASE():
    bad = undeclared(REPO)
    assert bad == [], (
        f"a trigger phrase contains (or sits inside) its own exclusion phrase: {bad}. Fix the "
        f"declaration, or add the exact (verb, trigger, exclusion) triple to ALLOWLIST with a "
        f"reason naming the neighbouring verb."
    )


def test_THE_CONTROL_THE_OLD_DRAFTRISKASSESSMENT_PHRASE_TRIPS_IT(tmp_path):
    rel = Path("agent_fleet/safety_agent/main.py")
    dst = tmp_path / rel
    dst.parent.mkdir(parents=True)
    text = (REPO / rel).read_text(encoding="utf-8")
    dst.write_text(text, encoding="utf-8", newline="")
    assert undeclared(tmp_path) == []
    assert text.count('"who has to accept this",') == 1
    dst.write_text(text.replace('"who has to accept this",', '"who has to accept this risk",'),
                   encoding="utf-8", newline="")
    assert undeclared(tmp_path) == [(
        rel.as_posix(), "mesh:draftRiskAssessment", "who has to accept this risk", "accept this risk")]


def test_THE_CONTROL_THE_ALLOWLIST_MATCHES_TRIPLES_NOT_VERBS(tmp_path):
    rel = Path("policy/overlays/sample/measure_verbs/fin_tcpi.yaml")
    dst = tmp_path / rel
    dst.parent.mkdir(parents=True)
    dst.write_text((REPO / rel).read_text(encoding="utf-8"), encoding="utf-8", newline="")
    assert ("finToCompletePerformanceIndex", "TCPI", "CPI") in {(v, t, e) for _, v, t, e in containments(tmp_path)}
    assert undeclared(tmp_path) == []
    doc = yaml.safe_load(dst.read_text(encoding="utf-8"))
    doc["synonyms"].append("TCPI to date")
    dst.write_text(yaml.safe_dump(doc), encoding="utf-8", newline="")
    assert [(v, t, e) for _, v, t, e in undeclared(tmp_path)] == [
        ("finToCompletePerformanceIndex", "TCPI to date", "CPI")]


def test_THE_SCAN_READS_THE_REAL_POPULATION():
    decls = declarations(REPO)
    assert len(decls) >= 40
    assert sum(d.path == "agent_fleet/safety_agent/main.py" for d in decls) >= 6
    assert sum(d.path.startswith("policy/overlays/") for d in decls) >= 10
    assert sum(d.path == "agent_fleet/ontology_service/main.py" for d in decls) >= 1


def test_EVERY_ALLOWLIST_ENTRY_IS_STILL_A_REAL_CONTAINMENT():
    real = {(v, t, e) for _, v, t, e in containments(REPO)}
    stale = [k for k in ALLOWLIST if k not in real]
    assert stale == [], f"stale ALLOWLIST entries, remove them: {stale}"


def test_THE_SCAN_NEVER_READS_TESTS():
    assert not [d.path for d in declarations(REPO) if d.path.startswith("tests/")]


def test_THE_COMPARISON_IGNORES_CASE(tmp_path):
    f = tmp_path / "agent_fleet/some_engine/m.py"
    f.parent.mkdir(parents=True)
    f.write_text('X = {"verb": "mesh:planted", "synonyms": ["Who Has To Accept This Risk"], '
                 '"anti_synonyms": ["accept this risk"]}\n', encoding="utf-8")
    assert undeclared(tmp_path) == [("agent_fleet/some_engine/m.py", "mesh:planted",
                                     "Who Has To Accept This Risk", "accept this risk")]


def test_THE_SCAN_SKIPS_DOTTED_AND_PACKAGE_DIRECTORIES_AND_ONLY_THOSE(tmp_path):
    body = 'X = {"verb": "mesh:planted", "synonyms": ["say it again"], "anti_synonyms": ["say it"]}\n'
    for hidden in ("agent_fleet/some_engine/.venv/Lib/pkg/m.py",
                   "agent_fleet/some_engine/.cache/m.py",
                   "agent_fleet/some_engine/lib/site-packages/pkg/m.py",
                   "agent_fleet/some_engine/node_modules/pkg/m.py"):
        f = tmp_path / hidden
        f.parent.mkdir(parents=True)
        f.write_text(body, encoding="utf-8")
    y = tmp_path / "policy/.cache/m.yaml"
    y.parent.mkdir(parents=True)
    y.write_text("verb: planted\nsynonyms: [say it again]\nanti_synonyms: [say it]\n", encoding="utf-8")
    assert undeclared(tmp_path) == []
    shipped = tmp_path / "agent_fleet/some_engine/m.py"
    shipped.write_text(body, encoding="utf-8")
    assert undeclared(tmp_path) == [
        ("agent_fleet/some_engine/m.py", "mesh:planted", "say it again", "say it")]
