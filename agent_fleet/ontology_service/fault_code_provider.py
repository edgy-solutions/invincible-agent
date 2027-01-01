"""A fault code, resolved to the data modules that state it (pure core; the route is a thin wrapper).

RULED 2026-12-31 (the architect, via Chris), on Lane 74's page "a fault code through today's record":

- Q1, Option A. Engine O resolves a fault code itself, in the MAINTENANCE graph, with the P1 key
  on both sides.
- Q2. Every module that states the code counts. There is no rule about module types, because the
  data does not hold one.
- Q3. It sits behind #1031's switch (`MANUAL_QUESTIONS_ROUTED`, default off), not its own.

THE RECORD. doc-tools' RDF parser writes one node per document for each `//faultCode`:
`<module> mil:hasFaultCode <fc>` and `<fc> mil:hasFaultCodeValue "<code>"`. The code is stripped
at both ends only. No node is shared across documents, so two modules "state the same code" only
when their literals have the same key.

THE KEY (7f's P1). Strip both ends, then collapse each run of whitespace to one space. Nothing
wider: case, dashes and leading zeros stay as they are. The key is applied to the question's
identifier here and to the stored literal INSIDE the SPARQL, so a literal whose inner whitespace
was never collapsed still matches. Whitespace is the four XML whitespace characters (space, tab,
line feed, carriage return) on both sides, so Jena's regex and rdflib's cannot disagree about it.

WHAT IT RETURNS. One candidate per module that states the code, each with class `mil:DataModule`
and score 1.0. The route keeps only those the person may read. With one left, the decision table
binds it. With two or more, the same-class tie asks which one. With none left, the list is empty,
so a module the person may not read and a code nobody states give the same answer.
"""
from __future__ import annotations

import re

try:  # flatten-aware import, the same shape as sustainment_instance_provider's
    from utils.declared_query import sparql_literal  # type: ignore[no-redef]
except ImportError:  # pragma: no cover - import path differs by runtime
    from agent_fleet.utils.declared_query import sparql_literal

#: The `provider` this resolver registers under. Engine O answers a row carrying it IN-PROCESS.
PROVIDER = "engine_o_maintenance_fault_code"
#: The graph the record is written to, and the domain the registration declares.
DOMAIN = "MAINTENANCE"
#: #1031's switch (Q3). Engine O reads the same variable, with the same words for "on".
SWITCH = "MANUAL_QUESTIONS_ROUTED"

_MIL = "http://edgy-solutions.com/ontology/mil#"
#: Every module is typed `mil:DataModule` as well as its kind, so one class holds them all, and
#: two modules stating one code tie inside that class (an ask), never across two (Q2).
MODULE_CLASS = _MIL + "DataModule"

_XML_WS = "[ \t\n\r]"
_RUNS = re.compile(_XML_WS + "+")
#: A `GRAPH` keyword inside the key would make `execute_sparql` skip its graph scope.
_GRAPH_KEYWORD = re.compile(r"\bGRAPH\s*[<?$]", re.IGNORECASE)


def switched_on(asked: str | None) -> bool:
    """On only when it is asked for. Unset, blank or anything unrecognised is off (#1031's words)."""
    return (asked or "").strip().lower() in ("true", "1", "yes")


def p1_key(text: str | None) -> str:
    """7f's P1: whitespace runs collapsed to one space, then both ends stripped. Nothing wider."""
    return _RUNS.sub(" ", text or "").strip(" ")


def fault_code_query(identifier: str | None) -> str | None:
    """The SPARQL that finds every module stating `identifier`'s key, or None when there is
    nothing to ask (a blank key, or one that would unscope the read)."""
    key = p1_key(identifier)
    if not key or _GRAPH_KEYWORD.search(key):
        return None
    # SPARQL escapes: `\t` `\n` `\r` in the pattern literal are the three characters themselves.
    stored = 'REPLACE(REPLACE(STR(?value), "[ \\t\\n\\r]+", " "), "^ | $", "")'
    return (
        f"PREFIX mil: <{_MIL}>\n"
        "PREFIX rdfs: <http://www.w3.org/2000/01/rdf-schema#>\n"
        "SELECT DISTINCT ?module ?label ?value WHERE {\n"
        "  ?module mil:hasFaultCode ?fc .\n"
        "  ?fc mil:hasFaultCodeValue ?value .\n"
        "  OPTIONAL { ?module rdfs:label ?label }\n"
        f"  FILTER({stored} = {sparql_literal(key)})\n"
        "}\n"
    )


def _local(iri: str) -> str:
    return iri.rsplit("/", 1)[-1].rsplit("#", 1)[-1]


def modules_stating(rows: list[dict] | None) -> list[dict]:
    """One candidate per module in the rows, in IRI order. The label is the module's own
    `rdfs:label` (its DMC; the record holds no title), and `matched_on` is the code's key."""
    out: dict[str, dict] = {}
    for row in rows or []:
        iri = str((row or {}).get("module") or "")
        if not iri or iri in out:
            continue
        out[iri] = {
            "instance_id": iri,
            "class_uri": MODULE_CLASS,
            "label": str(row.get("label") or "") or _local(iri),
            "matched_on": p1_key(str(row.get("value") or "")),
            "score": 1.0,
        }
    return [out[k] for k in sorted(out)]
