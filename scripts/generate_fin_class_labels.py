#!/usr/bin/env python
"""Generate `agent_fleet/finance_agent/class_labels.json` from the finance ontology.

The file is GENERATED: `{class URI: rdfs:label}` for every `owl:Class` in
`setup/ontologies/finance_extension.ttl` that carries an `rdfs:label`. Do not edit it by hand.
It cannot hold a header comment (it is JSON), so this docstring is where that is said.

    python scripts/generate_fin_class_labels.py            # (re)write the file
    python scripts/generate_fin_class_labels.py --check    # exit 1 if it has drifted; writes nothing

Engine F reads it as `slots.CLASS_LABELS`, so a parameter that names a class shows the class's
own words, and the engine keeps no second list of them.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from rdflib import OWL, RDF, RDFS, Graph

ROOT = Path(__file__).resolve().parent.parent
ONTOLOGY = ROOT / "setup" / "ontologies" / "finance_extension.ttl"
OUTPUT = ROOT / "agent_fleet" / "finance_agent" / "class_labels.json"


def class_labels(ontology: Path = ONTOLOGY) -> dict[str, str]:
    g = Graph()
    g.parse(str(ontology), format="turtle")
    out: dict[str, str] = {}
    for s in g.subjects(RDF.type, OWL.Class):
        label = g.value(s, RDFS.label)
        if label is not None and str(label).strip():
            out[str(s)] = str(label)
    return out


def render(ontology: Path = ONTOLOGY) -> str:
    return json.dumps(class_labels(ontology), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def check(output: Path = OUTPUT, ontology: Path = ONTOLOGY) -> bool:
    """True when `output` is byte-for-byte what the generator would write."""
    try:
        have = Path(output).read_bytes()
    except FileNotFoundError:
        return False
    return have == render(ontology).encode("utf-8")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--check", action="store_true",
                    help="exit 1 if the committed file differs from what would be written; write nothing")
    args = ap.parse_args(argv)
    if args.check:
        if check():
            return 0
        print(f"{OUTPUT} is stale against {ONTOLOGY}. Re-run without --check.", file=sys.stderr)
        return 1
    OUTPUT.write_bytes(render().encode("utf-8"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
