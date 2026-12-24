"""Build the determinism bench's fixed prompt set from recorded synthetic prompts. No model call.

Every prompt is a request the deployed engine actually rendered, copied byte for byte from a
record of it; nothing is re-rendered here, so the set cannot drift with the BAML client. The
sources are local records (not committed); each is named in prompts.json by file name and sha256.

    python scripts/determinism_bench/build_prompts.py \
        --question-a <bodies.json>            # the question-A body measured on host D (key "C")
        --ask-trace B1=<B1-trace.jsonl> --ask-trace B2=<...> --ask-trace B3=<...>
        --capture <inputs-capture.json>       # stage-3 capture holding the NP-MERIDIAN prompts
        --out scripts/determinism_bench/prompts.json

The set is question A, asks B1-B3 (the three of the six asks that are not question A), and five
NP-MERIDIAN questions. All are the predicate classifier (ClassifyPredicate), the call question A
is measured on.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import pathlib
import re

# The five NP-MERIDIAN prompts: one per intent, both plain (t1) questions, and the one capture
# whose candidate list is short (a different prompt length).
NP_MERIDIAN = {
    "npm-eac-comparison": "t1-finance-eac-comparison",
    "npm-performance-indices": "t1-finance-performance-indices",
    "npm-variance-drivers": "t2-finVarianceDrivers-fin-Program-1-fx",
    "npm-funding-status": "t4-finFundingStatus-fin-Program-3-fx",
    "npm-variance-analysis": "t4-finVarianceAnalysis-fin-Program-3-fx",
}
CALL = "ClassifyPredicate"
QUERY = re.compile(r'USER QUERY:\n"([^"]*)"')


def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def messages_sha(messages: list) -> str:
    return sha256(json.dumps(messages, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8"))


def question_of(messages: list) -> str:
    text = "".join(p["text"] for m in messages for p in m["content"] if p.get("type") == "text")
    m = QUERY.search(text)
    assert m, "no USER QUERY line in the prompt"
    return m.group(1)


def source(path: pathlib.Path, locator: str, kind: str) -> dict:
    return {"kind": kind, "file": path.name, "file_sha256": sha256(path.read_bytes()), "locator": locator}


def entry(pid: str, messages: list, src: dict) -> dict:
    assert isinstance(messages, list) and messages and all({"role", "content"} <= set(m) for m in messages)
    return {"id": pid, "call": CALL, "question": question_of(messages), "source": src,
            "messages": messages, "messages_sha256": messages_sha(messages)}


def from_bodies(path: pathlib.Path) -> dict:
    body = json.loads(path.read_text(encoding="utf-8"))["C"]
    return entry("question-a", body["messages"], source(path, 'key "C" .messages', "request-body"))


def from_trace(label: str, path: pathlib.Path) -> dict:
    rows = [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]
    hits = [r for r in rows if r.get("name") == CALL]
    assert len(hits) == 1, f"{label}: {len(hits)} {CALL} observations, want 1"
    return entry(f"ask-{label}", json.loads(hits[0]["input"]),
                 source(path, f'observation name "{CALL}" .input', "langfuse-observation"))


def from_capture(path: pathlib.Path) -> list[dict]:
    rows = {r["id"]: r for r in json.loads(path.read_text(encoding="utf-8"))}
    out = []
    for pid, cid in NP_MERIDIAN.items():
        calls = [c for c in rows[cid]["calls"] if c["call"] == CALL]
        assert len(calls) == 1, f"{cid}: {len(calls)} {CALL} calls, want 1"
        e = entry(pid, calls[0]["messages"], source(path, f'id "{cid}" call "{CALL}" .messages', "baml-collector-capture"))
        assert "NP-MERIDIAN" in e["question"], cid
        out.append(e)
    return out


def main(argv=None) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--question-a", type=pathlib.Path, required=True)
    ap.add_argument("--ask-trace", action="append", required=True, help="LABEL=path, e.g. B1=B1-trace.jsonl")
    ap.add_argument("--capture", type=pathlib.Path, required=True)
    ap.add_argument("--out", type=pathlib.Path, required=True)
    a = ap.parse_args(argv)
    prompts = [from_bodies(a.question_a)]
    for spec in sorted(a.ask_trace):
        label, _, p = spec.partition("=")
        prompts.append(from_trace(label, pathlib.Path(p)))
    prompts += from_capture(a.capture)
    ids = [p["id"] for p in prompts]
    assert len(set(ids)) == len(ids) == 9, ids
    assert len({p["messages_sha256"] for p in prompts}) == len(prompts), "two prompts are identical"
    doc = {"about": "determinism bench prompt set: recorded synthetic prompts, copied byte for byte",
           "prompts": prompts}
    a.out.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n")
    for p in prompts:
        print(p["id"], p["messages_sha256"][:8], len(json.dumps(p["messages"])), repr(p["question"]))


if __name__ == "__main__":
    main()
