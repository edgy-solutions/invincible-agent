"""Report the descriptions that claim question wordings, and the wordings two claimants both claim.

    uv run python -I scripts/declared_phrasings.py --out report.json [--md report.md] [--repo .]

REPORT ONLY. Written for `tests/routing/test_declared_phrasings_are_reported.py`, which runs it in
a child process, because the reader imports every registering engine and sets the sandbox's overlay
variables. What counts as a claim, and the three choices, are in `iagent_pure.declared_phrasings`.

HOW IT READS. Registrations are read the way `scripts/offered_palette.py` reads them, by that
script's own `read_registrations`, with `description` added to the evaluated keywords. So a
description built in a loop or read from policy YAML is read as the engine would register it.
Classes are read from every `owl:Class`'s `rdfs:comment` and `skos:definition` in the files that
script reads (`ONTOLOGY`).

A registration that cannot be read goes to `unread` and is listed in the report. It does not fail
here: the co-offer seal already reds on it.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--repo", type=Path, default=Path(__file__).resolve().parents[1])
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--md", type=Path)
    args = ap.parse_args(argv)
    repo = args.repo.resolve()
    sys.path[:0] = [str(repo), str(repo / "src"), str(repo / "scripts")]

    import offered_palette as op
    import rdflib
    from rdflib.namespace import OWL, RDF, RDFS, SKOS

    from iagent_pure.declared_phrasings import claimed_twice, claims, contained, markdown

    op.sandbox_environment(repo)
    # This process only: the palette reader evaluates the keywords FIELDS names.
    op.FIELDS = tuple(op.FIELDS) + ("description",)
    rows, unread = op.read_registrations(repo)

    classes = []
    for pattern in op.ONTOLOGY:
        for ttl in sorted(repo.glob(pattern)):
            g = rdflib.Graph()
            g.parse(ttl, format="turtle")
            for s in sorted(set(g.subjects(RDF.type, OWL.Class)), key=str):
                for pred in (RDFS.comment, SKOS.definition):
                    classes += [{"file": ttl.relative_to(repo).as_posix(), "class": str(s),
                                 "text": str(o)} for o in g.objects(s, pred)]

    found = claims(rows, classes)
    args.out.write_text(json.dumps({
        "registrations": len(rows),
        "class_texts": len(classes),
        "unread": unread,
        "claims": [dict(side=c.side, claimant=c.claimant, where=c.where, form=c.form,
                        sentence=c.sentence, phrases=list(c.phrases),
                        registrations=c.registrations) for c in found],
        "claimed_twice": claimed_twice(found),
        "contained": [dict(inner=a, inner_claimant=wa, outer=b, outer_claimant=wb)
                      for a, wa, b, wb in contained(found)],
    }, indent=1, default=str), encoding="utf-8")
    if args.md:
        args.md.write_text(markdown(found, unread), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
