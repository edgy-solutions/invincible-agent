"""Determinism bench: fixed prompt set against one model endpoint, five output-only checks.

Usage: python scripts/determinism_bench/bench.py --config PATH --out DIR [--plan] [--write-references PATH]
Exit: 0 all checks pass / not_testable / not_tested; 1 any check fail; 2 incomplete, aborted,
config error, plan over budget, or a required check (config `require`) not_tested / not_testable. The base URL is never printed or written; only its length and
a sha256 prefix are recorded.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import pathlib
import re
import statistics
import sys
import time
import uuid
from collections import Counter
from datetime import datetime, timezone

import httpx
import yaml

HARD_CAP = 150
CHECK_NAMES = ["fresh", "cache", "history", "load", "reference"]
HERE = pathlib.Path(__file__).resolve().parent
HISTORY_STEPS = (1, 2, 4)
LOAD_WIDTH = 5
REQUEST_DEFAULTS = {"temperature": 0, "reasoning_effort": "low"}


class ConfigError(Exception):
    pass


class Abort(Exception):
    pass


def sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


# ---------------------------------------------------------------- config

def load_config(path: pathlib.Path) -> dict:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001 - type name only
        raise ConfigError(f"cannot read config ({type(e).__name__})") from None
    if not isinstance(raw, dict):
        raise ConfigError("config is not a mapping")
    server = raw.get("server")
    if not isinstance(server, dict):
        raise ConfigError("server section missing")
    if server.get("type") not in ("ollama", "vllm"):
        raise ConfigError("server.type must be ollama or vllm")
    if bool(server.get("base_url")) == bool(server.get("base_url_env")):
        raise ConfigError("exactly one of server.base_url / server.base_url_env is required")
    if not raw.get("model") or not isinstance(raw["model"], str):
        raise ConfigError("model is required")
    request = dict(REQUEST_DEFAULTS)
    extra = raw.get("request") or {}
    if not isinstance(extra, dict):
        raise ConfigError("request must be a mapping")
    request.update(extra)
    max_calls = raw.get("max_calls", HARD_CAP)
    if not isinstance(max_calls, int) or isinstance(max_calls, bool) or max_calls < 1:
        raise ConfigError("max_calls must be a positive integer")
    if max_calls > HARD_CAP:
        raise ConfigError(f"max_calls above the hard cap of {HARD_CAP}")
    checks = raw.get("checks") or list(CHECK_NAMES)
    if not isinstance(checks, list) or not set(checks) <= set(CHECK_NAMES):
        raise ConfigError("checks must be a subset of " + ",".join(CHECK_NAMES))
    declared = raw.get("declared") or {}
    slots = declared.get("parallel_slots")
    if slots is not None and (not isinstance(slots, int) or isinstance(slots, bool) or slots < 1):
        raise ConfigError("declared.parallel_slots must be a positive integer or null")
    require = raw.get("require") or []
    if not isinstance(require, list) or not set(require) <= set(checks):
        raise ConfigError("require must be a list of names from checks")
    vllm = raw.get("vllm") or {}
    salt = vllm.get("cache_salt", "auto")
    if isinstance(salt, str) and salt.lower() in ("true", "false"):
        salt = salt.lower() == "true"
    if salt not in ("auto", True, False):
        raise ConfigError("vllm.cache_salt must be auto, true or false")
    base = path.parent
    return {
        "type": server["type"],
        "base_url": server.get("base_url"),
        "base_url_env": server.get("base_url_env"),
        "api_key_env": server.get("api_key_env"),
        "model": raw["model"],
        "request": request,
        "timeout_s": float(raw.get("timeout_s", 900)),
        "max_calls": max_calls,
        "prompts_path": (base / raw["prompts"]) if raw.get("prompts") else HERE / "prompts.json",
        "references_path": (base / raw["references"]) if raw.get("references") else HERE / "references.json",
        "declared": {k: declared.get(k) for k in ("prefix_caching", "batch_invariant", "model_digest", "parallel_slots")},
        "cache_salt": salt,
        "checks": checks,
        "require": require,
    }


def resolve_base_url(cfg: dict, needed: bool) -> str | None:
    url = cfg["base_url"]
    if not url:
        url = os.environ.get(cfg["base_url_env"] or "")
    if not url:
        if needed:
            raise ConfigError("the address variable named by server.base_url_env is not set")
        return None
    return url.rstrip("/")


def load_prompts(path: pathlib.Path) -> tuple[list[dict], str]:
    data = path.read_bytes()
    return json.loads(data.decode("utf-8"))["prompts"], sha256(data)


def load_references(path: pathlib.Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8")).get("references", [])


# ---------------------------------------------------------------- plan

def history_edges(n: int) -> list[tuple[int, int]]:
    edges = []
    for i in range(n):
        preds = [(i - s) % n for s in HISTORY_STEPS]
        assert len(set(preds)) == len(preds) and i not in preds, "history needs at least 5 prompts"
        edges.extend((q, i) for q in preds)
    return edges


def history_sequence(n: int) -> list[int]:
    """Hierholzer Eulerian circuit from 0, smallest index first; length = edges + 1."""
    out: dict[int, list[int]] = {i: [] for i in range(n)}
    for q, p in history_edges(n):
        out[q].append(p)
    for v in out.values():
        v.sort()
    stack, circuit = [0], []
    while stack:
        v = stack[-1]
        if out[v]:
            stack.append(out[v].pop(0))
        else:
            circuit.append(stack.pop())
    circuit.reverse()
    assert len(circuit) == len(history_edges(n)) + 1
    return circuit


def load_rounds(n: int) -> list[list[int]]:
    w = min(LOAD_WIDTH, n)

    def chunks(order: list[int]) -> list[list[int]]:
        rounds = []
        for s in range(0, n, w):
            chunk = order[s:s + w]
            chunk += order[: w - len(chunk)]
            rounds.append(chunk)
        return rounds
    return chunks(list(range(n))) + chunks(list(range(0, n, 2)) + list(range(1, n, 2)))


def flat(messages: list[dict]) -> str:
    return "".join(f"<{m['role']}>{m['content']}" for m in messages)


def build_plan(prompts: list[dict], checks: list[str], mode: str) -> dict:
    """mode: unload (ollama) | salt (vllm, per-request isolation) | none (vllm, no isolation)."""
    ids = [p["id"] for p in prompts]
    flats = {p["id"]: flat(p["messages"]) for p in prompts}
    n = len(ids)
    steps: list[dict] = []
    counter = [0]

    def call(**kw) -> dict:
        counter[0] += 1
        d = {"kind": "call", "n": counter[0], "check": None, "predecessor": None, "round": None,
             "salt_key": None, "shared_prefix_chars": None}
        d.update(kw)
        return d

    def salt(key: str) -> str | None:
        return key if mode == "salt" else None

    if checks and mode != "none":
        for pid in ids:
            if mode == "unload":
                steps.append({"kind": "unload"})
            steps.append(call(phase=1, check="fresh", role="fresh1", prompt_id=pid, salt_key=salt(f"p1-{pid}-a")))
            if "cache" in checks:
                steps.append(call(phase=1, check="cache", role="cached", prompt_id=pid, salt_key=salt(f"p1-{pid}-a")))
            if "fresh" in checks:
                if mode == "unload":
                    steps.append({"kind": "unload"})
                steps.append(call(phase=1, check="fresh", role="fresh2", prompt_id=pid, salt_key=salt(f"p1-{pid}-b")))
    elif checks:
        for pid in ids:
            steps.append(call(phase=1, check=None, role="baseline", prompt_id=pid))
    if "history" in checks:
        seq = history_sequence(n)
        if mode == "unload":
            steps.append({"kind": "unload"})
        for i, idx in enumerate(seq):
            steps.append(call(phase=2, check=None if i == 0 else "history", role="primer" if i == 0 else "history",
                              prompt_id=ids[idx], predecessor=None if i == 0 else ids[seq[i - 1]],
                              shared_prefix_chars=None if i == 0 else len(
                                  os.path.commonprefix([flats[ids[seq[i - 1]]], flats[ids[idx]]])),
                              salt_key=salt("history")))
    if "load" in checks:
        for r, chunk in enumerate(load_rounds(n), 1):
            if mode == "unload":
                steps.append({"kind": "unload"})
            calls = []
            for idx in chunk:
                calls.append(call(phase=3, check="load", role="load", prompt_id=ids[idx], round=r,
                                  salt_key=salt(f"load-{counter[0] + 1}")))
            steps.append({"kind": "round", "calls": calls})
    return {"steps": steps, "mode": mode}


def plan_calls(plan: dict) -> list[dict]:
    out = []
    for s in plan["steps"]:
        if s["kind"] == "call":
            out.append(s)
        elif s["kind"] == "round":
            out.extend(s["calls"])
    return out


def plan_counts(plan: dict) -> dict:
    cs = plan_calls(plan)
    return {"total": len(cs),
            "by_phase": dict(Counter(f"phase{c['phase']}" for c in cs)),
            "by_check": dict(Counter(c["check"] or "unjudged" for c in cs)),
            "unloads": sum(1 for s in plan["steps"] if s["kind"] == "unload")}


def public_plan(plan: dict) -> dict:
    return {"mode": plan["mode"], "counts": plan_counts(plan),
            "calls": [{k: v for k, v in c.items() if k not in ("kind", "salt_key")} for c in plan_calls(plan)]}


# ---------------------------------------------------------------- run

def version_tuple(v: str | None) -> tuple[int, ...] | None:
    m = re.match(r"v?(\d+)\.(\d+)(?:\.(\d+))?", v or "")
    return tuple(int(x or 0) for x in m.groups()) if m else None


def decide_salt(cfg: dict, version: str | None) -> dict:
    s = cfg["cache_salt"]
    if s is True or s is False:
        return {"setting": s, "supported": s, "how": "set in config"}
    vt = version_tuple(version)
    if vt is None:
        return {"setting": "auto", "supported": False, "how": "server version unparseable; assumed unsupported"}
    return {"setting": "auto", "supported": vt >= (0, 9, 0), "how": "auto: server version >= 0.9.0"}


class Runner:
    def __init__(self, cfg, prompts, plan, out: pathlib.Path, client, base, sleep):
        self.cfg, self.prompts, self.plan, self.out = cfg, prompts, plan, out
        self.client, self.base, self.sleep = client, base, sleep
        self.by_id = {p["id"]: p for p in prompts}
        self.executed: dict[int, dict] = {}
        self.sent = 0
        self.in_flight = 0
        self.salts: dict[str, str] = {}
        self.meta: dict = {}
        self.abort: str | None = None
        self.log = (out / "calls.jsonl").open("w", encoding="utf-8")

    def write(self, rec: dict) -> None:
        self.log.write(json.dumps(rec, ensure_ascii=False) + "\n")
        self.log.flush()

    async def get(self, path: str):
        try:
            r = await self.client.get(self.base + path)
        except Exception as e:  # noqa: BLE001
            raise Abort(f"metadata request failed ({type(e).__name__})") from None
        if r.status_code != 200:
            raise Abort(f"metadata request failed (HTTP {r.status_code})")
        try:
            return r.json()
        except Exception as e:  # noqa: BLE001
            raise Abort(f"metadata not JSON ({type(e).__name__})") from None

    async def metadata(self) -> None:
        cfg, decl, m = self.cfg, self.cfg["declared"], self.meta
        if cfg["type"] == "ollama":
            m["version"] = (await self.get("/api/version")).get("version")
            tags = await self.get("/api/tags")
            hit = [t for t in tags.get("models", []) if t.get("name") == cfg["model"]]
            if not hit:
                raise Abort("model not listed by the server")
            m["model_digest"], m["model_digest_source"] = hit[0].get("digest") or "not reported", "server"
        else:
            m["version"] = (await self.get("/version")).get("version")
            models = await self.get("/v1/models")
            if cfg["model"] not in [d.get("id") for d in models.get("data", [])]:
                raise Abort("model not listed by the server")
            if decl["model_digest"]:
                m["model_digest"], m["model_digest_source"] = decl["model_digest"], "declared"
            else:
                m["model_digest"], m["model_digest_source"] = "not reported", "not reported"
        for k in ("prefix_caching", "batch_invariant"):
            v = decl[k]
            m[k] = {"value": "unknown" if v is None else v, "source": "unknown" if v is None else "declared"}
        ps = decl["parallel_slots"]
        m["parallel_slots"] = {"value": "unknown" if ps is None else ps, "source": "unknown" if ps is None else "declared"}

    async def unload(self) -> None:
        t0 = time.monotonic()
        rec = {"kind": "unload", "sent_utc": utc(), "cleared": False, "seconds": None}
        try:
            r = await self.client.post(self.base + "/api/generate",
                                       json={"model": self.cfg["model"], "keep_alive": 0})
            if r.status_code != 200:
                rec["error_type"] = f"HTTP {r.status_code}"
            else:
                for _ in range(31):
                    ps = await self.get("/api/ps")
                    names = {x.get("name") or x.get("model") for x in ps.get("models", [])}
                    if self.cfg["model"] not in names:
                        rec["cleared"] = True
                        break
                    await self.sleep(1)
        except Abort as e:
            rec["error_type"] = str(e)
        except Exception as e:  # noqa: BLE001
            rec["error_type"] = type(e).__name__
        rec["seconds"] = round(time.monotonic() - t0, 3)
        self.write(rec)
        if not rec["cleared"]:
            raise Abort("model did not unload; fresh calls are not possible")

    async def do_call(self, c: dict, counted: bool = False) -> None:
        # defensive: run_async refuses an over-budget plan before any call
        if self.sent >= self.cfg["max_calls"]:
            raise Abort("max_calls reached")
        self.sent += 1
        if not counted:
            self.in_flight += 1
        body = {"model": self.cfg["model"], "messages": self.by_id[c["prompt_id"]]["messages"],
                "stream": False, **self.cfg["request"]}
        if self.cfg["type"] == "vllm" and c["salt_key"]:
            body["cache_salt"] = self.salts.setdefault(c["salt_key"], uuid.uuid4().hex)
        rec = {"n": c["n"], "phase": c["phase"], "check": c["check"], "role": c["role"],
               "prompt_id": c["prompt_id"], "predecessor": c["predecessor"], "round": c["round"],
               "shared_prefix_chars": c["shared_prefix_chars"], "in_flight_at_send": self.in_flight - 1, "sent_utc": utc(), "http_status": None,
               "error_type": None, "content": None, "content_sha256": None, "reasoning_sha256": None,
               "prompt_tokens": None, "completion_tokens": None, "finish_reason": None}
        t0 = time.monotonic()
        try:
            r = await self.client.post(self.base + "/v1/chat/completions", json=body)
            rec["http_status"] = r.status_code
            if r.status_code != 200:
                rec["error_type"] = f"HTTP {r.status_code}"
            else:
                d = r.json()
                ch = d["choices"][0]
                msg = ch["message"]
                content = msg.get("content")
                reasoning = msg.get("reasoning") or msg.get("reasoning_content")
                usage = d.get("usage") or {}
                rec.update(prompt_tokens=usage.get("prompt_tokens"), completion_tokens=usage.get("completion_tokens"),
                           finish_reason=ch.get("finish_reason"))
                if reasoning:
                    rec["reasoning_sha256"] = sha256(reasoning.encode("utf-8"))
                if content:
                    rec["content"] = content
                    rec["content_sha256"] = sha256(content.encode("utf-8"))
                else:
                    rec["error_type"] = "no_content"
        except Exception as e:  # noqa: BLE001 - type name only
            rec["error_type"] = type(e).__name__
        rec["finished_utc"] = utc()
        rec["wall_s"] = round(time.monotonic() - t0, 4)
        self.in_flight -= 1
        self.executed[c["n"]] = rec
        self.write(rec)

    async def execute(self) -> None:
        """Run the plan from the current state; metadata must already be read."""
        try:
            for s in self.plan["steps"]:
                if s["kind"] == "unload":
                    await self.unload()
                elif s["kind"] == "call":
                    await self.do_call(s)
                else:
                    self.in_flight += len(s["calls"])
                    res = await asyncio.gather(*(self.do_call(c, counted=True) for c in s["calls"]),
                                               return_exceptions=True)
                    for r in res:
                        if isinstance(r, BaseException):
                            raise r
        except Abort as e:
            self.abort = str(e)
        finally:
            self.log.close()


# ---------------------------------------------------------------- judge

def judge(groups: dict[str, list[dict | None]]) -> dict:
    """groups: prompt_id -> [baseline, *others]; None = the call never ran. Compares content hashes."""
    failing, incomplete, details, same, comps = [], [], {}, [], 0
    for pid, recs in groups.items():
        good = [r for r in recs if r and r.get("content_sha256")]
        if len(good) != len(recs):
            incomplete.append(pid)
        if len(good) >= 2:
            comps += len(good) - 1
            fps = Counter(r["content_sha256"] for r in good)
            if len(fps) > 1:
                failing.append(pid)
                shown: Counter = Counter()
                for h, k in fps.items():
                    shown[h[:8]] += k
                details[pid] = dict(shown)
            elif len(good) == len(recs):
                same.append(pid)
    if failing:
        status = "fail"
    elif incomplete:
        status = "incomplete"
    elif comps:
        status = "pass"
    else:
        status = "not_tested"
    return {"status": status, "comparisons": comps, "failing_prompts": failing,
            "incomplete_prompts": incomplete, "fingerprints": details, "same_prompts": same}


def judge_reference(cfg, prompts, f1, meta, refs) -> dict:
    by_id = {p["id"]: p for p in prompts}
    matched, mism, incomplete, skipped = [], [], [], []
    for ref in refs:
        pid = ref.get("prompt_id")
        p = by_id.get(pid)
        if not p:
            skipped.append({"prompt_id": pid, "why": "no such prompt"})
            continue
        differ = [k for k, mine in (("messages_sha256", p["messages_sha256"]), ("model", cfg["model"]),
                                    ("model_digest", meta.get("model_digest")), ("request", cfg["request"]))
                  if ref.get(k) != mine]
        if differ:
            skipped.append({"prompt_id": pid, "why": "not comparable: " + ",".join(differ) + " differ"})
            continue
        rec = f1.get(pid)
        if not rec or not rec.get("content_sha256"):
            incomplete.append(pid)
        elif rec["content_sha256"] == ref["content_sha256"]:
            matched.append(pid)
        else:
            mism.append(pid)
    with_ref = {r.get("prompt_id") for r in refs}
    res = {"comparisons": len(matched) + len(mism), "failing_prompts": mism, "incomplete_prompts": incomplete,
           "matched_prompts": matched, "skipped_references": skipped,
           "prompts_without_reference": [p["id"] for p in prompts if p["id"] not in with_ref]}
    if mism:
        res["status"] = "fail"
    elif incomplete:
        res["status"] = "incomplete"
    elif matched:
        res["status"] = "pass"
    else:
        res["status"] = "not_tested"
        res["reason"] = "no comparable reference" + (
            ": " + "; ".join(f"{s['prompt_id']} {s['why']}" for s in skipped) if skipped else "")
    return res


def load_mode(cfg: dict) -> str:
    if cfg["type"] == "vllm":
        return "concurrent"
    n = cfg["declared"]["parallel_slots"]
    if n is None:
        return "queued (parallel slots not declared)"
    if n == 1:
        return "queued (1 parallel slot declared)"
    return f"concurrent ({n} parallel slots declared)"


def evaluate(cfg, prompts, plan, ex: dict[int, dict], meta: dict, refs: list[dict]) -> dict:
    ids = [p["id"] for p in prompts]
    cs = plan_calls(plan)

    def role(r):
        return {c["prompt_id"]: ex.get(c["n"]) for c in cs if c["role"] == r}
    f1 = {**role("fresh1"), **role("baseline")}
    sel = set(cfg["checks"])
    no_iso = plan["mode"] == "none"
    out: dict[str, dict] = {}
    for name in CHECK_NAMES:
        if name not in sel:
            out[name] = {"status": "not_tested", "reason": "not selected", "comparisons": 0}
    for name, r in (("fresh", "fresh2"), ("cache", "cached")):
        if name in sel:
            if no_iso:
                out[name] = {"status": "not_testable", "reason": "no per-request cache isolation", "comparisons": 0}
            else:
                other = role(r)
                out[name] = judge({p: [f1.get(p), other.get(p)] for p in ids})
    for name in ("history", "load"):
        if name in sel:
            groups = {p: [f1.get(p)] for p in ids}
            for c in cs:
                if c["role"] == name:
                    groups[c["prompt_id"]].append(ex.get(c["n"]))
            out[name] = judge(groups)
            if name == "load":
                out[name]["mode"] = load_mode(cfg)
            if no_iso:
                out[name]["baseline"] = "first call, not verified fresh"
    if "reference" in sel:
        out["reference"] = judge_reference(cfg, prompts, f1, meta, refs)
    for name, r in out.items():
        r.setdefault("failing_prompts", [])
        if name in cfg["require"]:
            r["required"] = True
    return out


def max_overlap(ex: dict[int, dict]) -> int:
    recs = [r for r in ex.values() if r["phase"] == 3 and "finished_utc" in r]
    return max((sum(1 for b in recs if b["sent_utc"] <= a["sent_utc"] <= b["finished_utc"]) for a in recs),
               default=0)


def exit_code(checks: dict, aborted: str | None) -> int:
    if aborted:
        return 2
    st = [c["status"] for c in checks.values()]
    if "fail" in st:
        return 1
    if "incomplete" in st:
        return 2
    required_open = any(c.get("required") and c["status"] in ("not_tested", "not_testable")
                        for c in checks.values())
    return 2 if required_open else 0


def write_report(out, cfg, prompts, prompts_sha, plan, runner, checks, started, finished, base, salt_info, refs_written):
    walls = [r["wall_s"] for r in runner.executed.values()]
    rep = {
        "server_type": cfg["type"], "server_version": runner.meta.get("version"), "model": cfg["model"],
        "model_digest": runner.meta.get("model_digest"), "model_digest_source": runner.meta.get("model_digest_source"),
        "prefix_caching": runner.meta.get("prefix_caching"), "batch_invariant": runner.meta.get("batch_invariant"),
        "parallel_slots": runner.meta.get("parallel_slots"), "require": cfg["require"],
        "cache_salt": salt_info, "base_url_len": len(base), "base_url_sha8": sha256(base.encode())[:8],
        "prompt_set_sha256": prompts_sha,
        "prompts": [{"id": p["id"], "messages_sha8": p["messages_sha256"][:8]} for p in prompts],
        "calls": {"planned": plan_counts(plan)["total"], "used": runner.sent, "max": cfg["max_calls"]},
        "started_utc": started, "finished_utc": finished,
        "median_wall_s_per_call": statistics.median(walls) if walls else None,
        "max_overlap_observed": max_overlap(runner.executed), "aborted": runner.abort,
        "checks": checks, "references_written": refs_written,
    }
    (out / "report.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")
    lines = [f"# Determinism bench: {cfg['type']} {rep['server_version']} / {cfg['model']}", "",
             f"digest {rep['model_digest']} ({rep['model_digest_source']}); calls {rep['calls']['used']}/"
             f"{rep['calls']['planned']} (max {rep['calls']['max']}); max overlap {rep['max_overlap_observed']}"]
    if salt_info:
        lines.append(f"cache_salt: {salt_info['setting']} -> supported {salt_info['supported']} ({salt_info['how']})")
    if runner.abort:
        lines.append(f"ABORTED: {runner.abort}")
    lines += ["", "| check | status | comparisons | failing / note |", "|---|---|---|---|"]
    for n in CHECK_NAMES:
        c = checks[n]
        note = ", ".join(c["failing_prompts"]) or c.get("reason") or c.get("baseline") or "-"
        label = n
        if "mode" in c:
            label += f" ({c['mode'].split(' ')[0]})"
        if c.get("required"):
            label += " [required]"
        lines.append(f"| {label} | {c['status']} | {c.get('comparisons', 0)} | {note} |")
    if refs_written:
        lines += ["", "references written for: " + ", ".join(refs_written)]
    (out / "report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_references(path, cfg, prompts, runner, checks, started) -> list[str]:
    digest = runner.meta.get("model_digest")
    fresh = checks.get("fresh", {})
    if not digest or digest == "not reported" or fresh.get("status") in (None, "not_testable", "not_tested"):
        return []
    ok = set(fresh.get("same_prompts", []))
    f1 = {c["prompt_id"]: runner.executed[c["n"]] for c in plan_calls(runner.plan)
          if c["role"] == "fresh1" and c["n"] in runner.executed}
    rows = [{"prompt_id": p["id"], "messages_sha256": p["messages_sha256"],
             "content_sha256": f1[p["id"]]["content_sha256"],
             "server": {"type": cfg["type"], "version": runner.meta.get("version")},
             "model": cfg["model"], "model_digest": digest, "request": cfg["request"],
             "evidence": f"determinism bench run {started}: fresh1 and fresh2 byte-identical"}
            for p in prompts if p["id"] in ok]
    doc = {"about": "Reference fingerprints for check 5: sha256 of choices[0].message.content from fresh computations. "
                    "A reference applies only when the prompt's messages_sha256, the model, the model digest and the "
                    "request parameters all match.", "references": rows}
    pathlib.Path(path).write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    return [r["prompt_id"] for r in rows]


async def run_async(cfg, prompts, prompts_sha, refs, plan, out, base, transport, sleep, ref_path):
    headers = {}
    if cfg["api_key_env"] and os.environ.get(cfg["api_key_env"]):
        headers["Authorization"] = f"Bearer {os.environ[cfg['api_key_env']]}"
    started = utc()
    salt_info = None
    async with httpx.AsyncClient(transport=transport, timeout=cfg["timeout_s"], headers=headers) as client:
        runner = Runner(cfg, prompts, plan, out, client, base, sleep)
        try:
            await runner.metadata()
            if cfg["type"] == "vllm":
                salt_info = decide_salt(cfg, runner.meta["version"])
                mode = "salt" if salt_info["supported"] else "none"
                if mode != plan["mode"]:
                    plan = runner.plan = build_plan(prompts, cfg["checks"], mode)
            if plan_counts(plan)["total"] > cfg["max_calls"]:
                raise Abort("plan over budget")
        except Abort as e:
            runner.abort = str(e)
            runner.log.close()
        else:
            await runner.execute()
    finished = utc()
    checks = evaluate(cfg, prompts, runner.plan, runner.executed, runner.meta, refs)
    written = write_references(ref_path, cfg, prompts, runner, checks, started) if ref_path else []
    write_report(out, cfg, prompts, prompts_sha, runner.plan, runner, checks, started, finished, base, salt_info,
                 written)
    for n in CHECK_NAMES:
        c = checks[n]
        print(f"{n}: {c['status']} ({c.get('comparisons', 0)} comparisons)"
              + (f" failing: {', '.join(c['failing_prompts'])}" if c["failing_prompts"] else ""))
    if runner.abort:
        print(f"aborted: {runner.abort}")
    if ref_path:
        print("references written for: " + (", ".join(written) or "none"))
    return exit_code(checks, runner.abort)


def main(argv=None, transport=None, sleep=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--write-references")
    a = ap.parse_args(argv)
    out = pathlib.Path(a.out)
    try:
        cfg = load_config(pathlib.Path(a.config))
        prompts, prompts_sha = load_prompts(cfg["prompts_path"])
        refs = load_references(cfg["references_path"])
        base = resolve_base_url(cfg, needed=not a.plan)
        mode = "unload" if cfg["type"] == "ollama" else ("none" if cfg["cache_salt"] is False else "salt")
        try:
            plan = build_plan(prompts, cfg["checks"], mode)
        except AssertionError as e:
            raise ConfigError(str(e)) from None
    except ConfigError as e:
        print(f"config error: {e}")
        return 2
    out.mkdir(parents=True, exist_ok=True)
    counts = plan_counts(plan)
    over = counts["total"] > cfg["max_calls"]
    if a.plan or over:
        pj = public_plan(plan)
        pj.update(max_calls=cfg["max_calls"], over_budget=over,
                  note="vllm cache_salt auto: plan assumes salt supported"
                  if cfg["type"] == "vllm" and cfg["cache_salt"] == "auto" else None,
                  base_url_len=len(base) if base else None,
                  base_url_sha8=sha256(base.encode())[:8] if base else None)
        (out / "plan.json").write_text(json.dumps(pj, indent=1), encoding="utf-8")
        print(f"plan: {counts['total']} calls (max {cfg['max_calls']}), unloads {counts['unloads']}")
        print("by phase: " + ", ".join(f"{k}={v}" for k, v in sorted(counts["by_phase"].items())))
        print("by check: " + ", ".join(f"{k}={v}" for k, v in sorted(counts["by_check"].items())))
        if over:
            print("plan over budget; no request made")
            return 2
        return 0
    return asyncio.run(run_async(cfg, prompts, prompts_sha, refs, plan, out, base, transport,
                                 sleep or asyncio.sleep, a.write_references))


if __name__ == "__main__":
    sys.exit(main())
