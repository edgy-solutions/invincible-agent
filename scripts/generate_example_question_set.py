"""Write (or check) tests/eval/question_sets/examples.yaml: one regression row per shipped example.

Each `agent_fleet/<engine>/examples.yaml` example becomes a `kind: route` row in the shape of
`baseline-563.yaml`. `user`, `persona` and `domains` are DERIVED, never typed: the most common
(user, persona, domains) among the baseline rows whose `expect.verb_iri` is the example's verb
(ties: first in file order). A verb with no baseline row, or whose derived domains do not intersect
the example's cells, refuses the write. `slots` is `{}`: a shipped example binds nothing, so after
routing the engine asks for the subject.

    uv run python scripts/generate_example_question_set.py          # write
    uv run python scripts/generate_example_question_set.py --check  # exit 1 if the file is stale
"""
from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
SETS = ROOT / "tests" / "eval" / "question_sets"
BASELINE = SETS / "baseline-563.yaml"
OUT = SETS / "examples.yaml"


def build() -> list[dict]:
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from src.iagent import example_questions

    result = example_questions.load()
    if result.invalid:
        raise SystemExit(f"refusing to write: invalid example files: {result.invalid}")
    baseline = yaml.safe_load(BASELINE.read_text(encoding="utf-8"))
    by_verb: dict[str, list[tuple]] = {}
    for row in baseline:
        verb = (row.get("expect") or {}).get("verb_iri")
        if verb:
            by_verb.setdefault(verb, []).append(
                (row["user"], row["persona"], tuple(row["domains"])))
    rows, position = [], {}
    for ex in result.examples:
        n = position[ex["engine"]] = position.get(ex["engine"], 0) + 1
        cands = by_verb.get(ex["verb"])
        if not cands:
            raise SystemExit(f"no baseline row for {ex['verb']}: cannot derive its user and cell")
        counts = Counter(cands)
        best = max(counts.values())
        user, persona, domains = next(c for c in cands if counts[c] == best)
        if not {d.upper() for d in domains} & {c.strip().upper() for c in ex["cells"]}:
            raise SystemExit(f"{ex['verb']}: derived domains {list(domains)} miss cells {ex['cells']}")
        rows.append({
            "id": f"example-{ex['engine']}-{n}", "tier": 1, "kind": "route", "snr_reason": None,
            "phrasing": "example", "question": ex["question"], "user": user, "persona": persona,
            "domains": list(domains),
            "expect": {"subject_uri": None, "verb_iri": ex["verb"], "slots": {},
                       "cell": [persona, *domains]},
            "source": f"examples:{ex['engine']}",
        })
    return rows


def render(rows: list[dict]) -> str:
    return yaml.safe_dump(rows, sort_keys=False, allow_unicode=True)


def main(argv: list[str]) -> int:
    text = render(build())
    if "--check" in argv:
        have = OUT.read_bytes().decode("utf-8") if OUT.exists() else None
        if have == text:
            return 0
        n_have = 0 if have is None else have.count("\n- id:") + have.startswith("- id:")
        print(f"{OUT.name} is stale: committed {n_have} rows, generated {text.count(chr(10) + '- id:') + 1}")
        return 1
    with open(OUT, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
