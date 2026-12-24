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
from datetime import datetime, timedelta, timezone

import httpx
import yaml

HARD_CAP = 150
CHECK_NAMES = ["fresh", "cache", "history", "load", "reference"]
ALL_CHECK_NAMES = CHECK_NAMES + ["settings"]   # settings is opt-in: never in the default list
BLOCKS = ("off", "on")
SETTINGS_DEFAULTS = {"num_batch": [512, 1024], "answer_field": "resolved_verb_iri", "log_utc_offset_hours": -6}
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
    if not isinstance(checks, list) or not set(checks) <= set(ALL_CHECK_NAMES):
        raise ConfigError("checks must be a subset of " + ",".join(ALL_CHECK_NAMES))
    ollama = parse_ollama(raw.get("ollama"))
    settings = parse_settings(raw.get("settings"))
    if "settings" in checks and not (server["type"] == "ollama" and ollama["api"] == "native"):
        raise ConfigError("the settings check needs server.type ollama and ollama.api native")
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
        "ollama_api": ollama["api"],
        "ollama_options": ollama["options"],
        "settings": settings,
    }


def parse_ollama(raw) -> dict:
    raw = {} if raw is None else raw
    if not isinstance(raw, dict) or not set(raw) <= {"api", "options"}:
        raise ConfigError("ollama must be a mapping with only api and options")
    api = raw.get("api", "native")
    if api not in ("native", "openai"):
        raise ConfigError("ollama.api must be native or openai")
    options = raw.get("options")
    options = {} if options is None else options
    if not isinstance(options, dict) or not all(
            isinstance(k, str) and isinstance(v, (str, int, float, bool)) for k, v in options.items()):
        raise ConfigError("ollama.options must map names to scalar values")
    return {"api": api, "options": dict(options)}


def parse_settings(raw) -> dict:
    raw = {} if raw is None else raw
    if not isinstance(raw, dict) or not set(raw) <= set(SETTINGS_DEFAULTS):
        raise ConfigError("settings must be a mapping with only " + ",".join(SETTINGS_DEFAULTS))
    s = {**SETTINGS_DEFAULTS, **raw}
    nb = s["num_batch"]
    if not isinstance(nb, list) or not nb or not all(isinstance(x, int) and not isinstance(x, bool) and x > 0 for x in nb) \
            or len(set(nb)) != len(nb):
        raise ConfigError("settings.num_batch must be a non-empty list of distinct positive integers")
    if not isinstance(s["answer_field"], str) or not s["answer_field"]:
        raise ConfigError("settings.answer_field must be a non-empty string")
    off = s["log_utc_offset_hours"]
    if not isinstance(off, (int, float)) or isinstance(off, bool) or not -24 < off < 24:
        raise ConfigError("settings.log_utc_offset_hours must be a number of hours")
    return {"num_batch": list(nb), "answer_field": s["answer_field"], "log_utc_offset_hours": off}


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
    checks = [c for c in checks if c != "settings"]   # the settings check has its own plan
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


def build_settings_plan(prompts: list[dict], batches: list[int], block: str) -> dict:
    """One block of the settings check: per prompt, per num_batch, an unload then one call."""
    steps: list[dict] = []
    n = 0
    for p in prompts:
        for nb in batches:
            n += 1
            steps.append({"kind": "unload"})
            steps.append({"kind": "call", "n": n, "check": "settings", "predecessor": None, "round": None,
                          "salt_key": None, "shared_prefix_chars": None, "phase": 4, "role": "settings",
                          "prompt_id": p["id"], "num_batch": nb, "block": block})
    return {"steps": steps, "mode": f"settings-{block}"}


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


def native_body(cfg: dict, messages: list[dict], per_call: dict) -> dict:
    """Ollama /api/chat body: request keys other than reasoning_effort go into options; effort is `think`."""
    req = cfg["request"]
    flatm = [{"role": m["role"], "content": m["content"] if isinstance(m["content"], str)
              else "".join(x.get("text", "") for x in m["content"] if x.get("type") == "text")} for m in messages]
    body = {"model": cfg["model"], "messages": flatm, "stream": False}
    if "reasoning_effort" in req:
        body["think"] = req["reasoning_effort"]
    body["options"] = {**{k: v for k, v in req.items() if k != "reasoning_effort"},
                       **cfg["ollama_options"], **per_call}
    return body


def parse_answer(content, field: str) -> tuple[str | None, str]:
    """json.loads only: no fallback, no regex, no repair. Returns (answer, ok|malformed|no_field)."""
    try:
        d = json.loads(content)
    except Exception:  # noqa: BLE001
        return None, "malformed"
    if not isinstance(d, dict):
        return None, "malformed"
    v = d.get(field)
    if not isinstance(v, str):
        return None, "no_field"
    return v, "ok"


class Runner:
    def __init__(self, cfg, prompts, plan, out: pathlib.Path, client, base, sleep, ledger=None, block=None, prior=0):
        self.cfg, self.prompts, self.plan, self.out = cfg, prompts, plan, out
        self.block = block
        self.client, self.base, self.sleep = client, base, sleep
        self.by_id = {p["id"]: p for p in prompts}
        self.executed: dict[int, dict] = {}
        self.sent = prior
        self.in_flight = 0
        self.salts: dict[str, str] = {}
        self.meta: dict = {}
        self.abort: str | None = None
        self.log = ledger.open("a", encoding="utf-8") if ledger else (out / "calls.jsonl").open("w", encoding="utf-8")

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
        native = self.cfg["type"] == "ollama" and self.cfg["ollama_api"] == "native"
        if native:
            per_call = {"num_batch": c["num_batch"]} if c.get("num_batch") is not None else {}
            body = native_body(self.cfg, self.by_id[c["prompt_id"]]["messages"], per_call)
        else:
            body = {"model": self.cfg["model"], "messages": self.by_id[c["prompt_id"]]["messages"],
                    "stream": False, **self.cfg["request"]}
        if self.cfg["type"] == "vllm" and c["salt_key"]:
            body["cache_salt"] = self.salts.setdefault(c["salt_key"], uuid.uuid4().hex)
        rec = {"n": c["n"], "phase": c["phase"], "check": c["check"], "role": c["role"],
               "prompt_id": c["prompt_id"], "predecessor": c["predecessor"], "round": c["round"],
               "shared_prefix_chars": c["shared_prefix_chars"], "in_flight_at_send": self.in_flight - 1, "sent_utc": utc(), "http_status": None,
               "error_type": None, "content": None, "content_sha256": None, "reasoning_sha256": None,
               "prompt_tokens": None, "completion_tokens": None, "finish_reason": None}
        if self.block:
            rec.update(block=self.block, num_batch=c["num_batch"])
        t0 = time.monotonic()
        try:
            r = await self.client.post(self.base + ("/api/chat" if native else "/v1/chat/completions"), json=body)
            rec["http_status"] = r.status_code
            if r.status_code != 200:
                rec["error_type"] = f"HTTP {r.status_code}"
            else:
                d = r.json()
                if native:
                    msg = d["message"]
                    content = msg.get("content")
                    reasoning = msg.get("thinking")
                    rec.update(prompt_tokens=d.get("prompt_eval_count"), completion_tokens=d.get("eval_count"),
                               finish_reason=d.get("done_reason"))
                else:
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
        if self.block:
            rec["answer"], rec["parse"] = parse_answer(rec["content"], self.cfg["settings"]["answer_field"])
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


def api_of(cfg: dict) -> str:
    return cfg["ollama_api"] if cfg["type"] == "ollama" else "openai"


def options_of(cfg: dict) -> dict:
    return cfg["ollama_options"] if cfg["type"] == "ollama" and cfg["ollama_api"] == "native" else {}


def judge_reference(cfg, prompts, f1, meta, refs) -> dict:
    by_id = {p["id"]: p for p in prompts}
    matched, mism, incomplete, skipped = [], [], [], []
    for ref in refs:
        pid = ref.get("prompt_id")
        p = by_id.get(pid)
        if not p:
            skipped.append({"prompt_id": pid, "why": "no such prompt"})
            continue
        differ = [k for k, theirs, mine in (
            ("messages_sha256", ref.get("messages_sha256"), p["messages_sha256"]),
            ("model", ref.get("model"), cfg["model"]),
            ("model_digest", ref.get("model_digest"), meta.get("model_digest")),
            ("request", ref.get("request"), cfg["request"]),
            ("ollama_api", ref.get("ollama_api", "openai"), api_of(cfg)),
            ("ollama_options", ref.get("ollama_options", {}), options_of(cfg))) if theirs != mine]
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
    if cfg["type"] == "ollama":
        rep.update(ollama_api=cfg["ollama_api"], ollama_options=cfg["ollama_options"])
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
             "ollama_api": api_of(cfg), "ollama_options": options_of(cfg),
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


# ---------------------------------------------------------------- settings check

LEDGER = "settings-calls.jsonl"


def read_ledger(path: pathlib.Path) -> list[dict]:
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def ledger_calls(recs: list[dict]) -> list[dict]:
    return [r for r in recs if r.get("block") in BLOCKS]


def settings_preflight(recs: list[dict], block: str, n_block: int, max_calls: int) -> str | None:
    """Reason to refuse the block before any request, or None."""
    calls = ledger_calls(recs)
    if any(r["block"] == block for r in calls):
        return f"the ledger already holds calls for block {block}"
    if block == "on":
        off_ok = sum(1 for r in calls if r["block"] == "off" and r.get("http_status") == 200)
        if off_ok != n_block:
            return "block on needs block off complete (every off call with HTTP 200) first"
    if len(calls) + n_block > max_calls:
        return "ledger calls plus this block's calls exceed max_calls"
    return None


def parse_log(paths: list[str], tz: timezone, year: int) -> list[dict]:
    """Port of the sweep checker's log parser: one entry per llama-server start, with its tasks."""
    loads, cur = [], None
    for path in paths:
        for l in open(path, encoding="utf-8", errors="replace"):
            l = l.rstrip("\r\n")
            m = re.match(r"(\w{3} +\d+ \d\d:\d\d:\d\d) \S+ \S+: (.*)", l)
            if not m:
                continue
            t = datetime.strptime(f"{year} " + m.group(1), "%Y %b %d %H:%M:%S").replace(tzinfo=tz).astimezone(timezone.utc)
            msg = m.group(2)
            if 'msg="starting llama-server"' in msg:
                def g(f):
                    mm = re.search(rf" {f} (\S+)", msg)
                    return mm[1] if mm else None
                cur = dict(start=t, b=g("-b"), ub=g("-ub"), flash_attn_arg=g("--flash-attn"), ctx=g("-c"),
                           np=g("-np"), tasks={})
                loads.append(cur)
                continue
            if cur is None:
                continue
            m2 = re.match(r"llama_context: (flash_attn|n_batch|n_ubatch|n_ctx)\s+= (\S+)", msg)
            if m2:
                cur.setdefault("ctx_" + m2.group(1), m2.group(2))
                continue
            m2 = re.match(r"resolve_fused_ops: Flash Attention (enabled|disabled)", msg)
            if m2:
                cur["fa_resolved"] = m2.group(1)
                continue
            m3 = re.search(r"task (\d+) \| (.*)", msg)
            if not m3 or m3.group(1) == "-1":
                continue
            T = cur["tasks"].setdefault(int(m3.group(1)), dict(first_cached=None, n_past_set=None, prompt_tokens=None))
            body = m3.group(2)
            if (x := re.search(r"cached n_tokens = (\d+)", body)) and T["first_cached"] is None:
                T["first_cached"] = int(x.group(1))
            if (x := re.search(r"n_past was set to (\d+)", body)):
                T["n_past_set"] = int(x.group(1))
            if (x := re.search(r"prompt eval time =\s+([0-9.]+) ms /\s+(\d+) tokens", body)):
                T["prompt_tokens"] = int(x.group(2))
    return loads


def validate_calls(calls: list[dict], loads: list[dict], num_ctx) -> list[dict]:
    """Port of the sweep checker's validate: one result per ledger call, in ledger order."""
    res, prev = [], None
    for c in calls:
        s, f = datetime.fromisoformat(c["sent_utc"]), datetime.fromisoformat(c["finished_utc"])
        # A call's window opens 1 s before its own send (log clock margin), never earlier than the previous
        # ledger call's finish. Opening at the previous finish alone swept up every load on the host between
        # two sessions of one ledger (certification part B, 2026-12-19). A model left resident by a stray load
        # still voids the call: its own window then holds 0 loads.
        lo = s.replace(microsecond=0) - timedelta(seconds=1)
        if prev:
            lo = max(lo, prev.replace(microsecond=0))
        prev = f
        cand = [L for L in loads if lo <= L["start"] <= f]
        blk, nb, bad = c["block"], str(c["num_batch"]), []
        r = dict(n=c["n"], block=blk, prompt_id=c["prompt_id"], num_batch=c["num_batch"], loads_matched=len(cand))
        if len(cand) != 1:
            bad.append(f"loads_matched={len(cand)}")
        else:
            L = cand[0]
            ts = list(L["tasks"].values())
            if not (L["b"] == L["ub"] == nb):
                bad.append(f"b/ub={L['b']}/{L['ub']} want {nb}")
            if not (L.get("ctx_n_batch") == L.get("ctx_n_ubatch") == nb):
                bad.append(f"ctx_n_batch/n_ubatch={L.get('ctx_n_batch')}/{L.get('ctx_n_ubatch')} want {nb}")
            if num_ctx is not None and L["ctx"] != str(num_ctx):
                bad.append(f"-c={L['ctx']}")
            if blk == "off":
                if not (L["flash_attn_arg"] == "off" and L.get("ctx_flash_attn") == "disabled"):
                    bad.append(f"fa arg/ctx={L['flash_attn_arg']}/{L.get('ctx_flash_attn')} want off/disabled")
            elif L["flash_attn_arg"] == "off" or not (
                    L.get("ctx_flash_attn") == "enabled"
                    or (L.get("ctx_flash_attn") == "auto" and L.get("fa_resolved") == "enabled")):
                bad.append(f"fa ctx/resolved={L.get('ctx_flash_attn')}/{L.get('fa_resolved')} not enabled")
            if len(ts) != 1:
                bad.append(f"tasks={len(ts)}")
            else:
                T = ts[0]
                if T["first_cached"] != 0:
                    bad.append(f"first_cached={T['first_cached']}")
                if T["n_past_set"] is not None:
                    bad.append(f"n_past={T['n_past_set']}")
                if T["prompt_tokens"] != c.get("prompt_tokens"):
                    bad.append(f"prompt_tokens={T['prompt_tokens']} ledger={c.get('prompt_tokens')}")
        r["valid"], r["void_fields"] = not bad, bad
        res.append(r)
    return res


def prompt_verdict(rows: list[dict], expected) -> dict:
    """rows: this prompt's calls with HTTP 200. Malformed / no_field answers are null and count as wrong."""
    label = lambda r: f"{r['block']}/{r['num_batch']}"
    out = {"calls": len(rows), "same_bytes": len({r["content_sha256"] for r in rows}) == 1
           and all(r["content_sha256"] for r in rows) if rows else False,
           "answers": {label(r): r["answer"] for r in rows}}
    if not rows:
        out["verdict"] = "none"
    elif expected is not None:
        right = [label(r) for r in rows if r["answer"] is not None and r["answer"] == expected]
        wrong = [label(r) for r in rows if label(r) not in right]
        out.update(right=right, wrong=wrong,
                   verdict="right_all" if not wrong else ("wrong_all" if not right else "split"))
    else:
        ans = {r["answer"] for r in rows}
        out["verdict"] = "agree" if len(ans) == 1 and None not in ans else "disagree"
    return out


def settings_score(cfg: dict, prompts: list[dict], recs: list[dict], logs: list[str]) -> dict:
    calls = ledger_calls(recs)
    tz = timezone(timedelta(hours=cfg["settings"]["log_utc_offset_hours"]))
    year = datetime.fromisoformat(calls[0]["sent_utc"]).astimezone(tz).year if calls else 1970
    loads = parse_log(logs, tz, year)
    results = validate_calls(calls, loads, cfg["ollama_options"].get("num_ctx"))
    batches = cfg["settings"]["num_batch"]
    rows = []
    for c, r in zip(calls, results):
        done = c.get("http_status") == 200
        rows.append({**r, "http_status": c.get("http_status"), "state": "INCOMPLETE" if not done else
                     ("VALID" if r["valid"] else "VOID"), "answer": c.get("answer"), "parse": c.get("parse"),
                     "content_sha256": c.get("content_sha256")})
    present = {(c["block"], c["prompt_id"], c["num_batch"]) for c in calls}
    missing = [(b, p["id"], nb) for b in BLOCKS for p in prompts for nb in batches if (b, p["id"], nb) not in present]
    verdicts = {}
    for p in prompts:
        pr = [x for x in rows if x["prompt_id"] == p["id"] and x["http_status"] == 200]
        verdicts[p["id"]] = prompt_verdict(pr, p.get("expected"))
        verdicts[p["id"]]["has_valid_call"] = any(x["state"] == "VALID" for x in pr)
    n = {k: sum(1 for x in rows if x["state"] == k) for k in ("VALID", "VOID", "INCOMPLETE")}
    n["INCOMPLETE"] += len(missing)
    bad = ("wrong_all", "split", "disagree")
    if any(v["has_valid_call"] and v["verdict"] in bad for v in verdicts.values()):
        status = "fail"
    elif n["VOID"]:
        status = "void"
    elif n["INCOMPLETE"]:
        status = "incomplete"
    else:
        status = "pass"
    vf = Counter(re.split(r"[=\s]", f)[0] for x in rows if x["state"] == "VOID" for f in x["void_fields"])
    return {"status": status, "counts": n, "missing_calls": len(missing), "void_fields": dict(vf),
            "calls": {"used": len(calls), "max": cfg["max_calls"]}, "prompts": verdicts,
            "call_rows": [{k: v for k, v in x.items() if k != "content_sha256"} | {"sha8": (x["content_sha256"] or "")[:8]}
                          for x in rows]}


def write_settings_report(out: pathlib.Path, rep: dict, base: str | None) -> None:
    if base:
        rep["base_url_len"], rep["base_url_sha8"] = len(base), sha256(base.encode())[:8]
    (out / "settings-report.json").write_text(json.dumps(rep, indent=1), encoding="utf-8")
    n = rep["counts"]
    vf = ", ".join(f"{k}={v}" for k, v in sorted(rep["void_fields"].items())) or "-"
    lines = [f"# Settings check: {rep['status']}", "",
             f"calls: {n['VALID']} VALID / {n['VOID']} VOID / {n['INCOMPLETE']} INCOMPLETE; void fields: {vf}",
             f"budget: {rep['calls']['used']} calls used / max_calls {rep['calls']['max']}", "",
             "| prompt | verdict | right | wrong | same_bytes |", "|---|---|---|---|---|"]
    for pid, v in rep["prompts"].items():
        right = ", ".join(v.get("right", [])) or "-"
        wrong = ", ".join(v.get("wrong", [])) or "-"
        if "right" not in v:
            right = wrong = "-"
            right = "; ".join(f"{k}={a}" for k, a in v["answers"].items()) or "-"
        lines.append(f"| {pid} | {v['verdict']} | {right} | {wrong} | {v['same_bytes']} |")
    (out / "settings-report.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def settings_exit(status: str) -> int:
    return {"pass": 0, "fail": 1}.get(status, 2)


async def run_settings_async(cfg, prompts, plan, out, base, transport, sleep, ledger, block, prior):
    headers = {}
    if cfg["api_key_env"] and os.environ.get(cfg["api_key_env"]):
        headers["Authorization"] = f"Bearer {os.environ[cfg['api_key_env']]}"
    async with httpx.AsyncClient(transport=transport, timeout=cfg["timeout_s"], headers=headers) as client:
        runner = Runner(cfg, prompts, plan, out, client, base, sleep, ledger=ledger, block=block, prior=prior)
        try:
            await runner.metadata()
        except Abort as e:
            runner.abort = str(e)
            runner.log.close()
        else:
            await runner.execute()
    sent = len(runner.executed)
    ok = sum(1 for r in runner.executed.values() if r["http_status"] == 200)
    print(f"settings block {block}: {sent} calls sent, {ok} with HTTP 200")
    if runner.abort:
        print(f"aborted: {runner.abort}")
    return 2 if runner.abort or ok != len([c for c in plan_calls(plan)]) else 0


def main(argv=None, transport=None, sleep=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--plan", action="store_true")
    ap.add_argument("--write-references")
    ap.add_argument("--settings-block", choices=BLOCKS)
    ap.add_argument("--settings-score", nargs="+", metavar="LOG")
    a = ap.parse_args(argv)
    out = pathlib.Path(a.out)
    try:
        cfg = load_config(pathlib.Path(a.config))
        prompts, prompts_sha = load_prompts(cfg["prompts_path"])
        refs = load_references(cfg["references_path"])
        base = resolve_base_url(cfg, needed=not (a.plan or a.settings_score))
        if (a.settings_block or a.settings_score) and "settings" not in cfg["checks"]:
            raise ConfigError("--settings-block / --settings-score need settings in checks")
        if a.settings_block and a.settings_score:
            raise ConfigError("--settings-block and --settings-score are separate invocations")
        mode = "unload" if cfg["type"] == "ollama" else ("none" if cfg["cache_salt"] is False else "salt")
        try:
            plan = build_plan(prompts, cfg["checks"], mode)
        except AssertionError as e:
            raise ConfigError(str(e)) from None
    except ConfigError as e:
        print(f"config error: {e}")
        return 2
    out.mkdir(parents=True, exist_ok=True)
    if a.settings_score:
        recs = read_ledger(out / LEDGER)
        if not ledger_calls(recs):
            print("no settings ledger calls in the output directory")
            return 2
        try:
            rep = settings_score(cfg, prompts, recs, a.settings_score)
        except OSError as e:
            print(f"cannot read a log file ({type(e).__name__})")
            return 2
        write_settings_report(out, rep, base)
        n = rep["counts"]
        print(f"settings: {rep['status']} ({n['VALID']} VALID, {n['VOID']} VOID, {n['INCOMPLETE']} INCOMPLETE)")
        return settings_exit(rep["status"])
    if a.settings_block:
        plan = build_settings_plan(prompts, cfg["settings"]["num_batch"], a.settings_block)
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
    if a.settings_block:
        why = settings_preflight(read_ledger(out / LEDGER), a.settings_block, counts["total"], cfg["max_calls"])
        if why:
            print(f"refused: {why}; no request made")
            return 2
        prior = len(ledger_calls(read_ledger(out / LEDGER)))
        return asyncio.run(run_settings_async(cfg, prompts, plan, out, base, transport, sleep or asyncio.sleep,
                                              out / LEDGER, a.settings_block, prior))
    return asyncio.run(run_async(cfg, prompts, prompts_sha, refs, plan, out, base, transport,
                                 sleep or asyncio.sleep, a.write_references))


if __name__ == "__main__":
    sys.exit(main())
