"""A property graph in memory that runs the statements `Neo4jGraphWriter` sends for links and records.

It is a driver: `session().run(cypher, **params)`, and `session().execute_write(work)`, which puts
everything back when `work` raises. Each statement is read by its whole text and
carried out on `nodes` and `links`; a statement it does not know fails the test rather than getting
an answer, so a clause dropped from a statement is seen here and not passed over.
"""
from __future__ import annotations

import copy
import re
from collections.abc import Callable
from typing import Any

_L = r"([A-Za-z_]\w*(?::[A-Za-z_]\w*)*)"
_TERM = re.compile(r"([st])\.(\w+) (=|IN) \$(\w+)")


def _same(a: Any, b: Any) -> bool:
    return isinstance(a, bool) == isinstance(b, bool) and a == b


class _Answer:
    def __init__(self, row: dict | None):
        self._row = row

    def single(self) -> dict | None:
        return self._row


class LinkGraph:
    """`nodes`: `{"labels": set, "props": dict}`. `links`: `{"from", "verb", "to", "props"}`."""

    def __init__(self, raises: BaseException | None = None):
        self.nodes: list[dict] = []
        self.links: list[dict] = []
        self.queries: list[tuple[str, dict]] = []
        self.raises = raises

    # -- the driver ------------------------------------------------------------------------------
    def session(self, **_kw: Any) -> LinkGraph:
        return self

    def __enter__(self) -> LinkGraph:
        return self

    def __exit__(self, *exc: object) -> bool:
        return False

    def execute_write(self, work: Callable[[Any], Any]) -> Any:
        before = copy.deepcopy((self.nodes, self.links))
        try:
            return work(self)
        except BaseException:
            self.nodes, self.links = before
            raise

    def run(self, cypher: str, **params: Any) -> _Answer:
        text = " ".join(cypher.split())
        self.queries.append((text, params))
        if self.raises is not None:
            raise self.raises
        for pattern, act in self._STATEMENTS:
            if m := re.fullmatch(pattern, text):
                return _Answer(act(self, params, *m.groups()))
        raise AssertionError(f"this graph does not know the statement: {text}")

    # -- filling and reading it --------------------------------------------------------------------
    def add(self, *labels: str, **props: Any) -> dict:
        self.nodes.append({"labels": set(labels), "props": props})
        return self.nodes[-1]

    def link(self, source: dict, verb: str, target: dict, **props: Any) -> dict:
        self.links.append({"from": source, "verb": verb, "to": target, "props": props})
        return self.links[-1]

    def find(self, labels: str, test: Callable[[dict], bool]) -> list[dict]:
        return [n for n in self.nodes if set(labels.split(":")) <= n["labels"] and test(n["props"])]

    # -- the statements ----------------------------------------------------------------------------
    @staticmethod
    def _where(text: str, params: dict) -> dict[str, Callable[[dict], bool]]:
        terms: dict[str, list] = {"s": [], "t": []}
        for part in text.split(" AND "):
            m = _TERM.fullmatch(part)
            assert m, f"a condition this graph does not know: {part}"
            terms[m[1]].append((m[2], params[m[4]] if m[3] == "IN" else [params[m[4]]]))

        def test(var: str) -> Callable[[dict], bool]:
            return lambda props: all(any(_same(props.get(name), v) for v in values)
                                     for name, values in terms[var])
        return {"s": test("s"), "t": test("t")}

    def _write_node(self, params: dict, labels: str, key: str) -> dict:
        got = self.find(labels, lambda p: p.get(key) == params["id"])
        for node in got or [self.add(*labels.split(":"), **{key: params["id"]})]:
            node["props"].update(params["props"])
        return {"n": max(len(got), 1)}

    def _count(self, params: dict, labels: str, key: str, param: str) -> dict:
        return {"n": len(self.find(labels, lambda p: p.get(key) == params[param]))}

    def _delete_unlinked(self, params: dict, labels: str, key: str) -> dict:
        gone = [n for n in self.find(labels, lambda p: p.get(key) == params["id"])
                if not any(n is link["from"] or n is link["to"] for link in self.links)]
        self.nodes = [n for n in self.nodes if not any(n is g for g in gone)]
        return {"n": len(gone)}

    def _delete_links(self, params: dict, source: str, verb: str, target: str, where: str) -> dict:
        ok = self._where(where, params)
        ends = self.find(source, ok["s"]), self.find(target, ok["t"])
        keep = [link for link in self.links if not (
            link["verb"] == verb and any(link["from"] is n for n in ends[0])
            and any(link["to"] is n for n in ends[1]))]
        gone, self.links = len(self.links) - len(keep), keep
        return {"n": gone}

    def _merge_links(self, params: dict, target: str, where: str, source: str, key: str,
                     verb: str) -> dict:
        wanted = {name: params[p] for name, p in re.findall(r"(\w+): \$(\w+)", key)}
        targets = self.find(target, self._where(where, params)["t"])
        for t in targets:
            sources = self.find(source, lambda p: all(_same(p.get(k), v) for k, v in wanted.items()))
            for s in sources or [self.add(*source.split(":"), **wanted)]:
                found = [link for link in self.links
                         if link["from"] is s and link["verb"] == verb and link["to"] is t]
                for link in found or [self.link(s, verb, t)]:
                    for name, value in params["props"].items():
                        if value is None:
                            link["props"].pop(name, None)
                        else:
                            link["props"][name] = value
        return {"n": len(targets)}

    def _linked_sources(self, params: dict, target: str, where: str, source: str, verb: str,
                        key: str) -> dict:
        targets = self.find(target, self._where(where, params)["t"])
        keys: list = []
        for link in self.links:
            value = link["from"]["props"].get(key)
            if (link["verb"] == verb and set(source.split(":")) <= link["from"]["labels"]
                    and any(link["to"] is t for t in targets) and value is not None
                    and value not in keys):
                keys.append(value)
        return {"targets": len(targets), "sources": keys}

    def _update_records(self, params: dict, label: str, where: str, appends: str) -> dict:
        tests = []
        for part in where.split(" AND "):
            m = re.fullmatch(r"n\.(\w+) (?:= \$(\w+)|IS (NOT )?NULL)", part)
            assert m, f"a condition this graph does not know: {part}"
            name, param, is_set = m.groups()
            tests.append((lambda p, n=name, v=params[param]: _same(p.get(n), v)) if param else
                         (lambda p, n=name, s=bool(is_set): (p.get(n) is not None) == s))
        counters = self.find("WatermarkSequence", lambda p: p.get("key") == params["sequence"])
        counter = (counters or [self.add("WatermarkSequence", key=params["sequence"], value=0)])[0]
        counter["props"]["value"] += 1
        got = self.find(label, lambda p: all(test(p) for test in tests))
        for props in (n["props"] for n in got):
            for name, value in params["set"].items():
                if value is None:
                    props.pop(name, None)
                else:
                    props[name] = value
            for name, same, param in re.findall(
                    r"n\.(\w+) = coalesce\(n\.(\w+), \[\]\) \+ \[\$(\w+)\], ", appends):
                assert name == same, f"the list {name} is made from {same}"
                props[name] = [*(props.get(name) or []), params[param]]
            props["watermark"] = counter["props"]["value"]
        return {"n": len(got), "watermark": counter["props"]["value"] if got else None}

    _STATEMENTS = (
        ((r"MERGE \(c:WatermarkSequence \{key: \$sequence\}\) ON CREATE SET c\.value = 0 "
          rf"SET c\.value = c\.value \+ 1 WITH c MATCH \(n:{_L}\) WHERE (.+?) "
          r"SET n \+= \$set, ((?:n\.\w+ = coalesce\(n\.\w+, \[\]\) \+ \[\$\w+\], )*)"
          r"n\.watermark = c\.value RETURN count\(n\) AS n, max\(c\.value\) AS watermark"),
         _update_records),
        (rf"MERGE \(n:{_L} \{{(\w+): \$id\}}\) SET n \+= \$props RETURN count\(n\) AS n",
         _write_node),
        (rf"MATCH \(n:{_L} \{{(\w+): \$(\w+)\}}\) RETURN count\(n\) AS n", _count),
        (rf"MATCH \(n:{_L} \{{(\w+): \$id\}}\) WHERE NOT \(n\)--\(\) DELETE n "
         r"RETURN count\(\*\) AS n", _delete_unlinked),
        (rf"MATCH \(s:{_L}\)-\[r:(\w+)\]->\(t:{_L}\) WHERE (.+) DELETE r RETURN count\(\*\) AS n",
         _delete_links),
        (rf"MATCH \(t:{_L}\) WHERE (.+) MERGE \(s:{_L} \{{(.+)\}}\) MERGE \(s\)-\[r:(\w+)\]->\(t\) "
         r"SET r \+= \$props RETURN count\(DISTINCT t\) AS n", _merge_links),
        (rf"MATCH \(t:{_L}\) WHERE (.+) OPTIONAL MATCH \(s:{_L}\)-\[:(\w+)\]->\(t\) "
         r"RETURN count\(DISTINCT t\) AS targets, collect\(DISTINCT s\.(\w+)\) AS sources",
         _linked_sources),
    )
