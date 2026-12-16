"""Offline tests for scripts/determinism_bench: every server is a fake behind httpx.MockTransport."""
import asyncio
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
URL = "http://model-host.invalid:11434"
MODEL = "m:1"
DIGEST = "d" * 64


def msha(messages):
    s = json.dumps(messages, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def sha(s):
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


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
        assert path == "/v1/chat/completions"
        body = json.loads(req.content)
        self.chat.append(body)
        if self.fail_n == len(self.chat):
            return httpx.Response(500, text="boom")
        pid = BY_SHA[msha(body["messages"])]
        self.resident = True
        self.prev_at_entry, self.prev = self.prev, pid
        self.conc += 1
        await asyncio.sleep(0.005)
        self.conc_after = self.conc
        self.conc -= 1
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
                           "request": request or {"temperature": 0, "reasoning_effort": "low"}}]}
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
    chat_idx = [i for i, e in enumerate(fake.log) if e[1] == "/v1/chat/completions"]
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


@pytest.mark.parametrize("path,method", [("/v1/chat/completions", "POST"), ("/api/version", "GET"),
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
