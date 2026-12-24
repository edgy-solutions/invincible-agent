"""Offline tests for scripts/determinism_bench: every server is a fake behind httpx.MockTransport."""
import asyncio
import datetime
import hashlib
import json
import pathlib
import re
import sys

import httpx
import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import determinism_bench.bench as bench  # noqa: E402

PKG = ROOT / "scripts" / "determinism_bench"
PROMPTS = json.loads((PKG / "prompts.json").read_text(encoding="utf-8"))["prompts"]
IDS = [p["id"] for p in PROMPTS]
BY_SHA = {p["messages_sha256"]: p["id"] for p in PROMPTS}


def flatten(messages):
    return [{"role": m["role"], "content": m["content"] if isinstance(m["content"], str)
             else "".join(x["text"] for x in m["content"] if x.get("type") == "text")} for m in messages]
URL = "http://model-host.invalid:11434"
MODEL = "m:1"
DIGEST = "d" * 64


def msha(messages):
    s = json.dumps(messages, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def sha(s):
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


BY_FLAT = {msha(flatten(p["messages"])): p["id"] for p in PROMPTS}


async def instant(_):
    return None


class Fake:
    """Fake model host. mode: det | cache | history | load."""

    def __init__(self, kind="ollama", mode="det", version=None, never_clear=False, fail_n=None):
        self.kind, self.mode, self.never_clear, self.fail_n = kind, mode, never_clear, fail_n
        self.version = version or ("0.9.2" if kind == "vllm" else "0.1.0")
        self.log, self.chat, self.salts = [], [], []
        self.resident, self.prev, self.conc = False, None, 0

    def content(self, pid):
        base = f"answer::{pid}"
        if self.mode == "cache" and self.prev_at_entry == pid:
            return base + "!cached"
        if self.mode == "history" and self.prev_at_entry is not None and self.prev_at_entry != pid:
            return base + "|" + self.prev_at_entry
        if self.mode == "load" and self.conc_after > 1:
            return base + "|load"
        return base

    async def __call__(self, req: httpx.Request) -> httpx.Response:
        path = req.url.path
        self.log.append((req.method, path))
        if path in ("/api/version", "/version"):
            return httpx.Response(200, json={"version": self.version})
        if path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": MODEL, "digest": DIGEST}]})
        if path == "/v1/models":
            return httpx.Response(200, json={"data": [{"id": MODEL}]})
        if path == "/api/ps":
            return httpx.Response(200, json={"models": [{"name": MODEL}] if self.resident else []})
        if path == "/api/generate":
            if not self.never_clear:
                self.resident, self.prev = False, None
            return httpx.Response(200, json={})
        assert path in ("/v1/chat/completions", "/api/chat")
        native = path == "/api/chat"
        body = json.loads(req.content)
        self.chat.append(body)
        if self.fail_n == len(self.chat):
            return httpx.Response(500, text="boom")
        pid = (BY_FLAT if native else BY_SHA)[msha(body["messages"])]
        self.resident = True
        self.prev_at_entry, self.prev = self.prev, pid
        self.conc += 1
        await asyncio.sleep(0.005)
        self.conc_after = self.conc
        self.conc -= 1
        if native:
            return httpx.Response(200, json={
                "message": {"content": self.content(pid), "thinking": "r"}, "done_reason": "stop",
                "prompt_eval_count": 1, "eval_count": 2})
        return httpx.Response(200, json={
            "choices": [{"message": {"content": self.content(pid), "reasoning": "r"}, "finish_reason": "stop"}],
            "usage": {"prompt_tokens": 1, "completion_tokens": 2}})


def write_cfg(tmp_path, **over):
    cfg = {"server": {"type": "ollama", "base_url": URL}, "model": MODEL, "request": {"temperature": 0, "reasoning_effort": "low"}}
    cfg.update(over)
    p = tmp_path / "config.yaml"
    p.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    return p


def run(tmp_path, fake, *extra, cfg_over=None, capsys=None):
    cfg = write_cfg(tmp_path, **(cfg_over or {}))
    out = tmp_path / "out"
    code = bench.main(["--config", str(cfg), "--out", str(out), *extra],
                      transport=httpx.MockTransport(fake), sleep=instant)
    rep = json.loads((out / "report.json").read_text(encoding="utf-8")) if (out / "report.json").exists() else None
    return code, rep, out


def refs_file(tmp_path, content="answer::question-a", digest=DIGEST, request=None):
    p = next(x for x in PROMPTS if x["id"] == "question-a")
    doc = {"references": [{"prompt_id": "question-a", "messages_sha256": p["messages_sha256"],
                           "content_sha256": sha(content), "model": MODEL, "model_digest": digest,
                           "request": request or {"temperature": 0, "reasoning_effort": "low"},
                           "ollama_api": "native", "ollama_options": {}}]}
    f = tmp_path / "refs.json"
    f.write_text(json.dumps(doc), encoding="utf-8")
    return {"references": "refs.json"}


def statuses(rep):
    return {k: v["status"] for k, v in rep["checks"].items()}


class Boom:
    def __init__(self):
        self.n = 0

    async def __call__(self, req):
        self.n += 1
        return httpx.Response(500)


def test_plan_counts_and_no_network(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("BENCH_BASE_URL", raising=False)
    boom = Boom()
    out = tmp_path / "o"
    code = bench.main(["--config", str(PKG / "config.example.yaml"), "--out", str(out), "--plan"],
                      transport=httpx.MockTransport(boom))
    assert code == 0 and boom.n == 0
    plan = json.loads((out / "plan.json").read_text(encoding="utf-8"))
    assert plan["counts"]["total"] == 75 and plan["counts"]["by_phase"] == {"phase1": 27, "phase2": 28, "phase3": 20}
    assert "plan: 75 calls" in capsys.readouterr().out


def test_budget(tmp_path, capsys):
    boom = Boom()
    cfg = write_cfg(tmp_path, max_calls=74)
    code = bench.main(["--config", str(cfg), "--out", str(tmp_path / "o")], transport=httpx.MockTransport(boom))
    assert code == 2 and boom.n == 0
    cfg = write_cfg(tmp_path, max_calls=151)
    code = bench.main(["--config", str(cfg), "--out", str(tmp_path / "o2")], transport=httpx.MockTransport(boom))
    assert code == 2 and boom.n == 0 and "config error" in capsys.readouterr().out


def test_history_plan():
    n = 9
    edges = bench.history_edges(n)
    assert len(edges) == 27
    for p in range(n):
        preds = [q for q, t in edges if t == p]
        assert len(set(preds)) == 3 and p not in preds
    seq = bench.history_sequence(n)
    assert len(seq) == 28 and seq[0] == 0
    assert sorted(zip(seq, seq[1:])) == sorted(edges)


def test_load_plan():
    rounds = bench.load_rounds(9)
    assert len(rounds) == 4 and all(len(set(r)) == 5 for r in rounds)
    cnt = {i: sum(r.count(i) for r in rounds) for i in range(9)}
    assert min(cnt.values()) >= 2 and sum(cnt.values()) == 20
    assert rounds[1] == [5, 6, 7, 8, 0]


def test_all_pass_ollama(tmp_path, capsys):
    fake = Fake()
    code, rep, out = run(tmp_path, fake, cfg_over=refs_file(tmp_path))
    assert code == 0, statuses(rep)
    assert set(statuses(rep).values()) == {"pass"}
    assert rep["calls"]["used"] == 75
    # every fresh call is preceded by unload then a ps with the model absent
    calls = [json.loads(line) for line in (out / "calls.jsonl").read_text(encoding="utf-8").splitlines()]
    chat_idx = [i for i, e in enumerate(fake.log) if e[1] == "/api/chat"]
    for c in calls:
        if c.get("role") in ("fresh1", "fresh2"):
            i = chat_idx[c["n"] - 1]
            assert fake.log[i - 2][1] == "/api/generate" and fake.log[i - 1][1] == "/api/ps"
    assert rep["max_overlap_observed"] == 5
    assert max(c["in_flight_at_send"] for c in calls if c.get("role") == "load") == 4
    shown = capsys.readouterr().out
    assert URL not in shown
    for f in out.iterdir():
        assert URL not in f.read_text(encoding="utf-8")
    assert rep["base_url_len"] == len(URL) and rep["base_url_sha8"] == sha(URL)[:8]


def test_cache_check_fails(tmp_path):
    code, rep, _ = run(tmp_path, Fake(mode="cache"))
    st = statuses(rep)
    assert code == 1 and st["fresh"] == "pass" and st["cache"] == "fail"
    assert rep["checks"]["cache"]["failing_prompts"] == IDS


def test_history_check_fails(tmp_path):
    code, rep, _ = run(tmp_path, Fake(mode="history"))
    assert code == 1 and statuses(rep)["history"] == "fail"
    assert statuses(rep)["fresh"] == "pass"


def test_load_check_fails(tmp_path):
    code, rep, _ = run(tmp_path, Fake(mode="load"))
    st = statuses(rep)
    assert code == 1 and st["load"] == "fail"
    assert st["fresh"] == st["cache"] == st["history"] == "pass"


def vllm_cfg(**vllm):
    return {"server": {"type": "vllm", "base_url": URL}, "vllm": vllm, "declared": {"model_digest": "x"}}


def test_vllm_salts(tmp_path):
    fake = Fake("vllm")
    code, rep, _ = run(tmp_path, fake, cfg_over=vllm_cfg())
    assert code == 0 and rep["cache_salt"]["supported"] is True
    salts = [b["cache_salt"] for b in fake.chat]
    p1 = salts[:27]
    f1, c, f2 = p1[0::3], p1[1::3], p1[2::3]
    assert c == f1 and len(set(f1 + f2)) == 18
    assert len(set(salts[27:55])) == 1  # history shares one salt
    assert len(set(salts[55:])) == 20


@pytest.mark.parametrize("over", [vllm_cfg(), vllm_cfg(cache_salt=False)])
def test_vllm_no_salt(tmp_path, over):
    fake = Fake("vllm", version="0.8.5" if over["vllm"] == {} else "0.9.2")
    if over["vllm"] == {}:
        over["vllm"] = {"cache_salt": "auto"}
    code, rep, _ = run(tmp_path, fake, cfg_over=over)
    assert all("cache_salt" not in b for b in fake.chat)
    st = statuses(rep)
    assert st["fresh"] == st["cache"] == "not_testable" and code == 0
    assert rep["checks"]["history"]["baseline"] == "first call, not verified fresh"
    assert rep["calls"]["used"] == 9 + 28 + 20


def test_reference(tmp_path):
    code, rep, _ = run(tmp_path, Fake(), cfg_over=refs_file(tmp_path))
    assert rep["checks"]["reference"]["status"] == "pass"
    t2 = tmp_path / "b"
    t2.mkdir()
    code, rep, _ = run(t2, Fake(), cfg_over=refs_file(t2, content="other"))
    assert code == 1 and rep["checks"]["reference"]["failing_prompts"] == ["question-a"]
    t3 = tmp_path / "c"
    t3.mkdir()
    code, rep, _ = run(t3, Fake(), cfg_over=refs_file(t3, digest="e" * 64))
    r = rep["checks"]["reference"]
    assert code == 0 and r["status"] == "not_tested" and "model_digest" in r["reason"]


def test_write_references(tmp_path):
    dest = tmp_path / "new_refs.json"
    code, rep, _ = run(tmp_path, Fake(), "--write-references", str(dest))
    assert code == 0 and rep["references_written"] == IDS
    doc = json.loads(dest.read_text(encoding="utf-8"))
    assert len(doc["references"]) == 9 and doc["references"][0]["content_sha256"] == sha("answer::question-a")


def test_unload_never_clears(tmp_path):
    fake = Fake(never_clear=True)
    fake.resident = True
    code, rep, _ = run(tmp_path, fake)
    assert code == 2 and fake.chat == [] and "unload" in rep["aborted"]
    assert sum(1 for e in fake.log if e[1] == "/api/generate") == 1


def test_http_500_is_incomplete(tmp_path):
    code, rep, _ = run(tmp_path, Fake(fail_n=4))
    assert code == 2
    assert rep["checks"]["fresh"]["status"] == "incomplete"
    assert "ask-B1" in rep["checks"]["fresh"]["incomplete_prompts"]


def test_prompts_integrity():
    assert len(set(IDS)) == len(IDS) == 9
    text = (PKG / "prompts.json").read_text(encoding="utf-8")
    for p in PROMPTS:
        assert msha(p["messages"]) == p["messages_sha256"]
    assert not re.search(r"\b\d{1,3}(\.\d{1,3}){3}\b", text)
    assert not re.search(r"[\w.+-]+@[\w-]+\.[\w.-]+", text)
    assert not re.search(r"(pk|sk)-lf-", text)
    refs = json.loads((PKG / "references.json").read_text(encoding="utf-8"))["references"]
    shas = {p["messages_sha256"] for p in PROMPTS}
    assert all(r["messages_sha256"] in shas for r in refs)


@pytest.mark.parametrize("name", ["config.example.yaml", "job.example.yaml"])
def test_examples_clean(name):
    text = (PKG / name).read_text(encoding="utf-8")
    assert not re.search(r"\b\d{1,3}(\.\d{1,3}){3}\b", text)
    assert not re.search(r"https?://(?!model-host\.invalid)", text)


class Unreachable(Fake):
    """Fake whose one failing route raises a ConnectError that carries the full URL, as a real client would."""

    def __init__(self, fail_path, fail_method, **kw):
        super().__init__(**kw)
        self.fail_path, self.fail_method = fail_path, fail_method

    async def __call__(self, req):
        if req.url.path == self.fail_path and req.method == self.fail_method:
            raise httpx.ConnectError(f"cannot reach {req.url}")
        return await super().__call__(req)


@pytest.mark.parametrize("path,method", [("/api/chat", "POST"), ("/api/version", "GET"),
                                         ("/api/generate", "POST"), ("/api/ps", "GET")])
def test_address_never_leaks_from_errors(tmp_path, capsys, path, method):
    code, rep, out = run(tmp_path, Unreachable(path, method))
    assert code == 2 and rep is not None
    shown = capsys.readouterr()
    texts = [f.read_text(encoding="utf-8") for f in (out / "calls.jsonl", out / "report.json", out / "report.md")]
    texts += [shown.out, shown.err]
    host = "model-host.invalid"
    for t in texts:
        assert URL not in t and host not in t


def test_max_calls_guard_fires_at_runtime(tmp_path):
    cfg = bench.load_config(write_cfg(tmp_path))
    cfg["max_calls"] = 10
    plan = bench.build_plan(PROMPTS, cfg["checks"], "unload")
    assert bench.plan_counts(plan)["total"] > 10
    out = tmp_path / "rt"
    out.mkdir()
    fake = Fake()

    async def go():
        async with httpx.AsyncClient(transport=httpx.MockTransport(fake)) as client:
            runner = bench.Runner(cfg, PROMPTS, plan, out, client, URL, instant)
            await runner.execute()
            return runner
    runner = asyncio.run(go())
    assert runner.abort == "max_calls reached" and len(fake.chat) == 10


def test_history_shared_prefix_chars():
    plan = bench.build_plan(PROMPTS, ["history"], "unload")
    by_id = {p["id"]: bench.flat(p["messages"]) for p in PROMPTS}
    hist = [c for c in bench.plan_calls(plan) if c["phase"] == 2]
    assert hist[0]["role"] == "primer" and hist[0]["shared_prefix_chars"] is None
    assert len(hist) == 28
    for c in hist[1:]:
        a, b = by_id[c["predecessor"]], by_id[c["prompt_id"]]
        k = c["shared_prefix_chars"]
        assert a[:k] == b[:k] and (k == min(len(a), len(b)) or a[k] != b[k])


def test_history_calls_record_shared_prefix(tmp_path):
    code, rep, out = run(tmp_path, Fake())
    calls = [json.loads(x) for x in (out / "calls.jsonl").read_text(encoding="utf-8").splitlines()]
    hist = [c for c in calls if c.get("role") == "history"]
    assert len(hist) == 27 and all(isinstance(c["shared_prefix_chars"], int) for c in hist)
    assert all(c["shared_prefix_chars"] is None for c in calls if c.get("phase") in (1, 3))


@pytest.mark.parametrize("over,kind,label,mode", [
    ({}, "ollama", "load (queued)", "queued (parallel slots not declared)"),
    ({"parallel_slots": 1}, "ollama", "load (queued)", "queued (1 parallel slot declared)"),
    ({"parallel_slots": 4}, "ollama", "load (concurrent)", "concurrent (4 parallel slots declared)"),
])
def test_load_label_ollama(tmp_path, over, kind, label, mode):
    code, rep, out = run(tmp_path, Fake(), cfg_over={"declared": over})
    assert code == 0 and rep["checks"]["load"]["mode"] == mode
    assert f"| {label} |" in (out / "report.md").read_text(encoding="utf-8")
    assert rep["parallel_slots"]["value"] == over.get("parallel_slots", "unknown")


def test_load_label_vllm(tmp_path):
    code, rep, out = run(tmp_path, Fake("vllm"), cfg_over=vllm_cfg())
    assert rep["checks"]["load"]["mode"] == "concurrent"
    assert "| load (concurrent) |" in (out / "report.md").read_text(encoding="utf-8")


def test_parallel_slots_validated(tmp_path, capsys):
    code, rep, _ = run(tmp_path, Boom(), cfg_over={"declared": {"parallel_slots": 0}})
    assert code == 2 and rep is None and "parallel_slots" in capsys.readouterr().out


def test_require_not_tested_exits_2(tmp_path, capsys):
    ref = refs_file(tmp_path, digest="e" * 64)
    code, rep, out = run(tmp_path, Fake(), cfg_over=ref)
    assert code == 0 and "required" not in rep["checks"]["reference"]
    t2 = tmp_path / "req"
    t2.mkdir()
    code, rep, out = run(t2, Fake(), cfg_over={**refs_file(t2, digest="e" * 64), "require": ["reference"]})
    assert code == 2 and rep["checks"]["reference"]["status"] == "not_tested"
    assert rep["checks"]["reference"]["required"] is True and "required" not in rep["checks"]["fresh"]
    assert "reference [required]" in (out / "report.md").read_text(encoding="utf-8")


def test_require_fail_still_exits_1(tmp_path):
    code, rep, _ = run(tmp_path, Fake(mode="cache"), cfg_over={"require": ["reference"]})
    assert code == 1


def test_require_not_testable_exits_2(tmp_path):
    over = vllm_cfg(cache_salt=False)
    over["require"] = ["fresh"]
    code, rep, _ = run(tmp_path, Fake("vllm"), cfg_over=over)
    assert code == 2 and rep["checks"]["fresh"]["status"] == "not_testable"


def test_require_unknown_check_is_config_error(tmp_path, capsys):
    code, rep, _ = run(tmp_path, Boom(), cfg_over={"checks": ["fresh"], "require": ["load"]})
    assert code == 2 and rep is None and "require" in capsys.readouterr().out


def test_judge_compares_full_hash(monkeypatch):
    real = bench.sha256
    monkeypatch.setattr(bench, "sha256", lambda b: "00000000" + real(b)[8:])
    a = {"content_sha256": bench.sha256(b"one")}
    b = {"content_sha256": bench.sha256(b"two")}
    assert a["content_sha256"][:8] == b["content_sha256"][:8] and a != b
    res = bench.judge({"p": [a, b]})
    assert res["status"] == "fail" and res["failing_prompts"] == ["p"]


def test_judge_full_hash_through_run(tmp_path, monkeypatch):
    real = bench.sha256
    monkeypatch.setattr(bench, "sha256", lambda b: "00000000" + real(b)[8:])
    code, rep, _ = run(tmp_path, Fake(mode="cache"))
    assert code == 1 and statuses(rep)["cache"] == "fail"


# ---------------------------------------------------------------- native API

def test_native_body_shape(tmp_path):
    fake = Fake()
    code, rep, _ = run(tmp_path, fake, cfg_over={
        "checks": ["fresh"], "request": {"temperature": 0, "reasoning_effort": "low", "seed": 7},
        "ollama": {"api": "native", "options": {"top_p": 1.0, "num_ctx": 4096}}})
    assert code == 0 and rep["ollama_api"] == "native" and rep["ollama_options"] == {"top_p": 1.0, "num_ctx": 4096}
    b = fake.chat[0]
    assert set(b) == {"model", "messages", "stream", "think", "options"}
    assert b["think"] == "low" and b["stream"] is False
    assert b["options"] == {"temperature": 0, "seed": 7, "top_p": 1.0, "num_ctx": 4096}
    assert all(isinstance(m["content"], str) for m in b["messages"])
    assert [m["role"] for m in b["messages"]] == [m["role"] for m in PROMPTS[0]["messages"]]


def test_native_body_plain_string_and_no_think():
    cfg = {"model": "m", "request": {"temperature": 0}, "ollama_options": {"top_p": 1.0}}
    body = bench.native_body(cfg, [{"role": "user", "content": "hi"}], {"num_batch": 512})
    assert body == {"model": "m", "messages": [{"role": "user", "content": "hi"}], "stream": False,
                    "options": {"temperature": 0, "top_p": 1.0, "num_batch": 512}}


def test_api_openai_keeps_v1_path(tmp_path):
    fake = Fake()
    code, rep, _ = run(tmp_path, fake, cfg_over={"checks": ["fresh"], "ollama": {"api": "openai"}})
    assert code == 0 and rep["ollama_api"] == "openai"
    paths = {p for _, p in fake.log}
    assert "/v1/chat/completions" in paths and "/api/chat" not in paths
    assert fake.chat[0]["reasoning_effort"] == "low" and "options" not in fake.chat[0]


@pytest.mark.parametrize("over", [{"ollama": {"api": "grpc"}}, {"ollama": {"nope": 1}},
                                  {"ollama": {"options": {"a": [1]}}}, {"ollama": {"options": [1]}},
                                  {"settings": {"num_batch": []}}, {"settings": {"zzz": 1}}])
def test_ollama_and_settings_sections_validated(tmp_path, capsys, over):
    code, rep, _ = run(tmp_path, Boom(), cfg_over=over)
    assert code == 2 and "config error" in capsys.readouterr().out


def test_settings_with_vllm_is_config_error(tmp_path, capsys):
    code, rep, _ = run(tmp_path, Boom(), cfg_over={"server": {"type": "vllm", "base_url": URL},
                                                   "checks": ["settings"]})
    assert code == 2 and "settings" in capsys.readouterr().out


def test_settings_with_openai_api_is_config_error(tmp_path, capsys):
    code, rep, _ = run(tmp_path, Boom(), cfg_over={"checks": ["settings"], "ollama": {"api": "openai"}})
    assert code == 2 and "config error" in capsys.readouterr().out


def test_reference_without_ollama_keys_is_not_comparable(tmp_path):
    over = refs_file(tmp_path)
    doc = json.loads((tmp_path / "refs.json").read_text(encoding="utf-8"))
    for r in doc["references"]:
        del r["ollama_api"], r["ollama_options"]
    (tmp_path / "refs.json").write_text(json.dumps(doc), encoding="utf-8")
    code, rep, _ = run(tmp_path, Fake(), cfg_over={**over, "checks": ["reference"],
                                                   "ollama": {"api": "native", "options": {"top_p": 1.0}}})
    ref = rep["checks"]["reference"]
    assert ref["status"] == "not_tested"
    assert "not comparable: ollama_api,ollama_options differ" in ref["reason"]
    # the same reference is comparable to an openai run with no options
    code, rep, _ = run(tmp_path, Fake(), cfg_over={**over, "checks": ["reference"], "ollama": {"api": "openai"}})
    assert rep["checks"]["reference"]["status"] in ("incomplete", "pass", "fail")


def test_write_references_records_api_and_options(tmp_path):
    fake = Fake()
    code, rep, out = run(tmp_path, fake, "--write-references", str(tmp_path / "w.json"),
                         cfg_over={"checks": ["fresh"], "ollama": {"api": "native", "options": {"top_p": 1.0}}})
    rows = json.loads((tmp_path / "w.json").read_text(encoding="utf-8"))["references"]
    assert rows and all(r["ollama_api"] == "native" and r["ollama_options"] == {"top_p": 1.0} for r in rows)


# ---------------------------------------------------------------- settings check

RIGHT = json.dumps({"resolved_verb_iri": "iri:right"})


class SFake(Fake):
    """Native fake whose answers are chosen per (prompt, num_batch, block); the test flips .block."""

    def __init__(self, ans=None, **kw):
        super().__init__(**kw)
        self.block, self.nb, self.ans = "off", None, ans or (lambda pid, nb, blk: RIGHT)

    async def __call__(self, req):
        if req.url.path == "/api/chat":
            self.nb = json.loads(req.content)["options"]["num_batch"]
        return await super().__call__(req)

    def content(self, pid):
        return self.ans(pid, self.nb, self.block)


def sprompts(tmp_path, expected="iri:right"):
    ps = []
    for p in PROMPTS:
        q = dict(p)
        if expected is not None:
            q["expected"] = expected
        ps.append(q)
    (tmp_path / "p2.json").write_text(json.dumps({"prompts": ps}), encoding="utf-8")


def scfg(tmp_path, expected="iri:right", **over):
    sprompts(tmp_path, expected)
    cfg = {"checks": ["settings"], "prompts": "p2.json", "ollama": {"api": "native", "options": {"num_ctx": 131072}}}
    cfg.update(over)
    return write_cfg(tmp_path, **cfg)


def smain(tmp_path, cfgp, transport, *extra):
    return bench.main(["--config", str(cfgp), "--out", str(tmp_path / "out"), *extra],
                      transport=httpx.MockTransport(transport), sleep=instant)


def both_blocks(tmp_path, fake, **over):
    cfgp = scfg(tmp_path, **over)
    assert smain(tmp_path, cfgp, fake, "--settings-block", "off") == 0
    fake.block = "on"
    assert smain(tmp_path, cfgp, fake, "--settings-block", "on") == (2 if fake.fail_n else 0)
    return cfgp


def ledger(tmp_path):
    return [json.loads(l) for l in (tmp_path / "out" / "settings-calls.jsonl").read_text(encoding="utf-8").splitlines()]


T0 = datetime.datetime(2026, 3, 10, 12, 0, 0, tzinfo=datetime.timezone.utc)
LOCAL = datetime.timezone(datetime.timedelta(hours=-6))


def fabricate(tmp_path):
    """Give each call a distinct 20 s slot so the synthetic log can be matched second by second."""
    recs, i = ledger(tmp_path), 0
    for r in recs:
        if r.get("block"):
            s = T0 + datetime.timedelta(seconds=20 * i)
            r["sent_utc"], r["finished_utc"] = s.isoformat(), (s + datetime.timedelta(seconds=5)).isoformat()
            i += 1
    (tmp_path / "out" / "settings-calls.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in recs), encoding="utf-8")


def make_log(tmp_path, name="d.log", fa_arg=None, extra_load=(), ctx=131072, tokens=None):
    lines, calls = [], [r for r in ledger(tmp_path) if r.get("block")]

    def ts(s, add):
        t = (datetime.datetime.fromisoformat(s) + datetime.timedelta(seconds=add)).astimezone(LOCAL)
        return t.strftime("%b %d %H:%M:%S") + " modelhost ollama[1]: "

    for i, r in enumerate(calls):
        nb, on = r["num_batch"], r["block"] == "on"
        fa = (fa_arg or {}).get(r["block"], "auto" if on else "off")
        for k in ([1, 2] if i in extra_load else [1]):
            p = ts(r["sent_utc"], k)
            lines += [p + f'time=x msg="starting llama-server" cmd="llama-server -m x -b {nb} -ub {nb} -c {ctx} --flash-attn {fa} -np 1"',
                      p + f"llama_context: n_ctx       = {ctx}",
                      p + f"llama_context: n_batch     = {nb}",
                      p + f"llama_context: n_ubatch    = {nb}",
                      p + f"llama_context: flash_attn  = {'auto' if on else 'disabled'}"]
            if on:
                lines.append(p + "resolve_fused_ops: Flash Attention enabled")
        T = tokens or r["prompt_tokens"]
        p = ts(r["sent_utc"], 3)
        lines += [p + f"slot launch_slot: id 0 | task {i} | processing task, cached n_tokens = 0, task.n_tokens = {T}",
                  p + f"slot print_timing: id 0 | task {i} | prompt eval time = 12.5 ms / {T} tokens"]
    f = tmp_path / name
    f.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return f


def score(tmp_path, cfgp, *logs):
    return smain(tmp_path, cfgp, Boom(), "--settings-score", *map(str, logs))


def srep(tmp_path):
    return json.loads((tmp_path / "out" / "settings-report.json").read_text(encoding="utf-8"))


def test_settings_plan_counts(tmp_path, capsys):
    plan = bench.build_settings_plan(PROMPTS, [512, 1024], "off")
    steps = plan["steps"]
    assert bench.plan_counts(plan)["total"] == 18 and bench.plan_counts(plan)["unloads"] == 18
    assert all(steps[i]["kind"] == "unload" and steps[i + 1]["kind"] == "call" for i in range(0, 36, 2))
    assert [s["num_batch"] for s in steps[1:5:2]] == [512, 1024]
    boom = Boom()
    cfgp = scfg(tmp_path)
    assert smain(tmp_path, cfgp, boom, "--plan", "--settings-block", "off") == 0 and boom.n == 0
    assert "plan: 18 calls" in capsys.readouterr().out
    assert not (tmp_path / "out" / "settings-calls.jsonl").exists()


def test_settings_run_unloads_before_each_call_and_sets_num_batch(tmp_path):
    fake = SFake()
    cfgp = scfg(tmp_path)
    assert smain(tmp_path, cfgp, fake, "--settings-block", "off") == 0
    seq = [p for _, p in fake.log if p in ("/api/generate", "/api/chat")]
    assert seq == ["/api/generate", "/api/chat"] * 18
    assert [b["options"]["num_batch"] for b in fake.chat] == [512, 1024] * 9
    recs = [r for r in ledger(tmp_path) if r.get("block")]
    assert len(recs) == 18 and all(r["block"] == "off" and r["parse"] == "ok" and r["answer"] == "iri:right" for r in recs)


def test_settings_refusals_make_no_request(tmp_path, capsys):
    boom, cfgp = Boom(), scfg(tmp_path)
    # on before off
    assert smain(tmp_path, cfgp, boom, "--settings-block", "on") == 2 and boom.n == 0
    # repeated block
    fake = SFake()
    assert smain(tmp_path, cfgp, fake, "--settings-block", "off") == 0
    n = len(fake.chat)
    assert smain(tmp_path, cfgp, boom, "--settings-block", "off") == 2 and boom.n == 0 and len(fake.chat) == n
    # off incomplete (one call not 200): on is refused
    recs = ledger(tmp_path)
    next(r for r in recs if r.get("block"))["http_status"] = 500
    (tmp_path / "out" / "settings-calls.jsonl").write_text("".join(json.dumps(r) + "\n" for r in recs), encoding="utf-8")
    assert smain(tmp_path, cfgp, boom, "--settings-block", "on") == 2 and boom.n == 0
    assert "refused" in capsys.readouterr().out


def test_settings_refused_over_max_calls(tmp_path):
    boom, fake = Boom(), SFake()
    cfgp = scfg(tmp_path, max_calls=20)
    assert smain(tmp_path, cfgp, fake, "--settings-block", "off") == 0
    assert smain(tmp_path, cfgp, boom, "--settings-block", "on") == 2 and boom.n == 0


@pytest.mark.parametrize("content,answer,parse", [
    (RIGHT, "iri:right", "ok"),
    ('{"resolved_verb_iri": 0. nine}', None, "malformed"),
    ('["resolved_verb_iri"]', None, "malformed"),
    ('Sure: {"resolved_verb_iri": "iri:right"}', None, "malformed"),
    ('{"other": "iri:right"}', None, "no_field"),
    ('{"resolved_verb_iri": 7}', None, "no_field"),
])
def test_parse_answer(content, answer, parse):
    assert bench.parse_answer(content, "resolved_verb_iri") == (answer, parse)


def test_malformed_and_no_field_count_as_wrong(tmp_path):
    def ans(pid, nb, blk):
        return {"question-a": '{"resolved_verb_iri": 0. nine}'}.get(pid, RIGHT) if pid == "question-a" else (
            '{"other": 1}' if pid == IDS[1] else RIGHT)
    fake = SFake(ans)
    cfgp = both_blocks(tmp_path, fake)
    recs = [r for r in ledger(tmp_path) if r.get("block")]
    assert {r["parse"] for r in recs if r["prompt_id"] == "question-a"} == {"malformed"}
    assert {r["parse"] for r in recs if r["prompt_id"] == IDS[1]} == {"no_field"}
    fabricate(tmp_path)
    assert score(tmp_path, cfgp, make_log(tmp_path)) == 1
    rep = srep(tmp_path)
    assert rep["prompts"]["question-a"]["verdict"] == "wrong_all" and rep["prompts"][IDS[1]]["verdict"] == "wrong_all"
    assert rep["counts"]["VALID"] == 36 and rep["status"] == "fail"


def test_score_pass_and_verdicts(tmp_path, capsys):
    fake = SFake()
    cfgp = both_blocks(tmp_path, fake)
    fabricate(tmp_path)
    assert score(tmp_path, cfgp, make_log(tmp_path)) == 0
    rep = srep(tmp_path)
    assert rep["status"] == "pass" and rep["counts"] == {"VALID": 36, "VOID": 0, "INCOMPLETE": 0}
    assert all(v["verdict"] == "right_all" and v["same_bytes"] for v in rep["prompts"].values())
    md = (tmp_path / "out" / "settings-report.md").read_text(encoding="utf-8")
    assert "36 VALID" in md and "budget: 36 calls used / max_calls 150" in md
    assert sum(1 for l in md.splitlines() if l.startswith("| ") and "right_all" in l) == 9


def test_score_wrong_all_split_and_same_bytes(tmp_path):
    def ans(pid, nb, blk):
        if pid == IDS[0]:
            return json.dumps({"resolved_verb_iri": "iri:wrong"})
        if pid == IDS[1] and blk == "on" and nb == 1024:
            return json.dumps({"resolved_verb_iri": "iri:other"})
        return RIGHT
    cfgp = both_blocks(tmp_path, SFake(ans))
    fabricate(tmp_path)
    assert score(tmp_path, cfgp, make_log(tmp_path)) == 1
    v = srep(tmp_path)["prompts"]
    assert v[IDS[0]]["verdict"] == "wrong_all"
    assert v[IDS[1]]["verdict"] == "split" and v[IDS[1]]["wrong"] == ["on/1024"] and len(v[IDS[1]]["right"]) == 3
    assert v[IDS[1]]["same_bytes"] is False and v[IDS[2]]["verdict"] == "right_all"


def test_score_agree_without_expected(tmp_path):
    cfgp = both_blocks(tmp_path, SFake(), expected=None)
    fabricate(tmp_path)
    assert score(tmp_path, cfgp, make_log(tmp_path)) == 0
    assert {v["verdict"] for v in srep(tmp_path)["prompts"].values()} == {"agree"}


def test_score_disagree_without_expected(tmp_path):
    def ans(pid, nb, blk):
        return json.dumps({"resolved_verb_iri": "iri:a" if nb == 512 else "iri:b"}) if pid == IDS[0] else RIGHT
    cfgp = both_blocks(tmp_path, SFake(ans), expected=None)
    fabricate(tmp_path)
    assert score(tmp_path, cfgp, make_log(tmp_path)) == 1
    assert srep(tmp_path)["prompts"][IDS[0]]["verdict"] == "disagree"


def test_score_void_second_load_in_window(tmp_path):
    cfgp = both_blocks(tmp_path, SFake())
    fabricate(tmp_path)
    assert score(tmp_path, cfgp, make_log(tmp_path, extra_load={3})) == 2
    rep = srep(tmp_path)
    assert rep["status"] == "void" and rep["counts"]["VOID"] == 1
    row = next(r for r in rep["call_rows"] if r["state"] == "VOID")
    assert row["loads_matched"] == 2 and "loads_matched=2" in row["void_fields"]
    assert rep["void_fields"]["loads_matched"] == 1


def test_score_void_flash_attn_off_in_on_block(tmp_path):
    cfgp = both_blocks(tmp_path, SFake())
    fabricate(tmp_path)
    assert score(tmp_path, cfgp, make_log(tmp_path, fa_arg={"on": "off"})) == 2
    rep = srep(tmp_path)
    assert rep["counts"]["VOID"] == 18 and rep["status"] == "void"


def test_score_void_on_ctx_and_prompt_tokens(tmp_path):
    cfgp = both_blocks(tmp_path, SFake())
    fabricate(tmp_path)
    assert score(tmp_path, cfgp, make_log(tmp_path, ctx=4096)) == 2
    assert srep(tmp_path)["void_fields"]["-c"] == 36
    assert score(tmp_path, cfgp, make_log(tmp_path, tokens=99)) == 2
    assert srep(tmp_path)["void_fields"]["prompt_tokens"] == 36


def test_score_precedence(tmp_path):
    def ans(pid, nb, blk):
        return json.dumps({"resolved_verb_iri": "iri:wrong"}) if pid == IDS[0] else RIGHT
    # FAIL > VOID: a wrong prompt with VALID calls, and a void call elsewhere
    cfgp = both_blocks(tmp_path, SFake(ans))
    fabricate(tmp_path)
    assert score(tmp_path, cfgp, make_log(tmp_path, extra_load={20})) == 1
    assert srep(tmp_path)["status"] == "fail"


def test_score_void_beats_incomplete_and_incomplete_alone(tmp_path):
    fake = SFake(fail_n=20)
    cfgp = both_blocks(tmp_path, fake)
    fabricate(tmp_path)
    assert score(tmp_path, cfgp, make_log(tmp_path)) == 2
    rep = srep(tmp_path)
    assert rep["status"] == "incomplete" and rep["counts"] == {"VALID": 35, "VOID": 0, "INCOMPLETE": 1}
    assert score(tmp_path, cfgp, make_log(tmp_path, extra_load={30})) == 2
    assert srep(tmp_path)["status"] == "void"


def test_score_missing_calls_are_incomplete(tmp_path):
    fake = SFake()
    cfgp = scfg(tmp_path)
    assert smain(tmp_path, cfgp, fake, "--settings-block", "off") == 0
    fabricate(tmp_path)
    assert score(tmp_path, cfgp, make_log(tmp_path)) == 2
    rep = srep(tmp_path)
    assert rep["status"] == "incomplete" and rep["missing_calls"] == 18


def test_settings_outputs_never_carry_the_address(tmp_path, capsys):
    cfgp = both_blocks(tmp_path, SFake())
    fabricate(tmp_path)
    assert score(tmp_path, cfgp, make_log(tmp_path)) == 0
    shown = capsys.readouterr()
    out = tmp_path / "out"
    texts = [(out / n).read_text(encoding="utf-8") for n in ("settings-report.json", "settings-report.md", "settings-calls.jsonl")]
    texts += [shown.out, shown.err]
    for t in texts:
        assert URL not in t and "model-host.invalid" not in t
    rep = srep(tmp_path)
    assert rep["base_url_len"] == len(URL) and rep["base_url_sha8"] == sha(URL)[:8]
    assert "answer::" not in texts[1]


# ---------------------------------------------------------------- call windows (validate_calls)
# Each call's window is [max(previous call's finish, own send - 1 s), own finish], both rounded down to the second.


def wload(t, nb=512, tokens=100):
    """One parsed load, as parse_log returns it, with a valid off-block shape."""
    return dict(start=t.replace(microsecond=0), b=str(nb), ub=str(nb), ctx="131072", flash_attn_arg="off",
                ctx_flash_attn="disabled", ctx_n_batch=str(nb), ctx_n_ubatch=str(nb),
                tasks={0: dict(first_cached=0, n_past_set=None, prompt_tokens=tokens)})


def wcall(n, sent, finished, nb=512, tokens=100):
    return dict(n=n, block="off", prompt_id=f"p{n}", num_batch=nb, prompt_tokens=tokens,
                sent_utc=sent.isoformat(), finished_utc=finished.isoformat())


def wvalidate(calls, loads):
    return [(r["loads_matched"], r["valid"]) for r in bench.validate_calls(calls, loads, 131072)]


def test_window_two_sessions_with_foreign_loads_between_are_valid():
    """(a) One ledger, two sessions a day apart, other jobs' loads on the host in between (the part B void).
    The second session's first call matches only its own load, logged 1 s before its send's second (within the margin)."""
    s1 = T0 + datetime.timedelta(milliseconds=300)
    s2 = T0 + datetime.timedelta(days=1, milliseconds=400)
    foreign = [wload(T0 + datetime.timedelta(hours=h)) for h in range(1, 8)]
    loads = [wload(s1), *foreign, wload(s2 - datetime.timedelta(seconds=1))]
    calls = [wcall(1, s1, s1 + datetime.timedelta(seconds=5)), wcall(2, s2, s2 + datetime.timedelta(seconds=5))]
    assert wvalidate(calls, loads) == [(1, True), (1, True)]


def test_window_control_stray_load_before_a_call_still_voids_it():
    """(b) Control. A stray load between two calls leaves the model resident, so the second call starts no load
    of its own: its window holds 0 loads and it voids."""
    s1, s2 = T0, T0 + datetime.timedelta(seconds=20)
    loads = [wload(s1), wload(T0 + datetime.timedelta(seconds=10))]
    calls = [wcall(1, s1, s1 + datetime.timedelta(seconds=5)), wcall(2, s2, s2 + datetime.timedelta(seconds=5))]
    rows = bench.validate_calls(calls, loads, 131072)
    assert (rows[0]["loads_matched"], rows[0]["valid"]) == (1, True)
    assert rows[1]["loads_matched"] == 0 and not rows[1]["valid"] and rows[1]["void_fields"] == ["loads_matched=0"]


def test_window_back_to_back_calls_validate_as_before():
    """(c) Back-to-back calls in one session. The second is sent 0.2 s after the first finishes, so its send - 1 s
    falls inside the first call; the window still opens at the first call's finish and leaves the first call's
    late-logged load out. Each load is logged after its own send. Each call matches exactly its own load."""
    s1 = T0
    f1 = T0 + datetime.timedelta(seconds=5)
    s2 = f1 + datetime.timedelta(milliseconds=200)
    loads = [wload(T0 + datetime.timedelta(seconds=4)), wload(s2 + datetime.timedelta(milliseconds=800))]
    calls = [wcall(1, s1, f1), wcall(2, s2, s2 + datetime.timedelta(seconds=5))]
    assert wvalidate(calls, loads) == [(1, True), (1, True)]


def test_window_margin_is_one_second_not_more():
    """A stray load logged 2 s before a call's send second, after the previous call finished, leaves the model resident.
    It is outside the call's 1 s margin, so the call matches 0 loads and voids; a wider margin would take it as the call's own."""
    s1, s2 = T0, T0 + datetime.timedelta(seconds=20, milliseconds=400)
    loads = [wload(s1), wload(T0 + datetime.timedelta(seconds=18))]
    calls = [wcall(1, s1, s1 + datetime.timedelta(seconds=5)), wcall(2, s2, s2 + datetime.timedelta(seconds=5))]
    rows = bench.validate_calls(calls, loads, 131072)
    assert rows[1]["loads_matched"] == 0 and rows[1]["void_fields"] == ["loads_matched=0"]


def test_window_previous_finish_is_rounded_down_to_the_second():
    """The previous finish is rounded down like the send. Call 1 finishes at T0+5.3 and call 2's own load is logged in
    second T0+5: call 1's window also holds it (2 loads, void), and call 2 still matches it (1 load)."""
    s1, f1 = T0, T0 + datetime.timedelta(seconds=5, milliseconds=300)
    s2 = T0 + datetime.timedelta(seconds=5, milliseconds=500)
    loads = [wload(T0 + datetime.timedelta(seconds=1)), wload(T0 + datetime.timedelta(seconds=5, milliseconds=800))]
    calls = [wcall(1, s1, f1), wcall(2, s2, s2 + datetime.timedelta(seconds=5))]
    assert wvalidate(calls, loads) == [(2, False), (1, True)]
