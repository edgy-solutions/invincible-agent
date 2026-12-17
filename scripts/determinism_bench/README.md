# Determinism bench

Runs a fixed prompt set against one model endpoint (Ollama or vLLM) and judges five determinism
checks (plus an opt-in sixth, `settings`) by outputs only. A fingerprint is the sha256 of `choices[0].message.content`; "same" means
byte-identical content. The sha256 of the reasoning field is recorded as evidence and never judged.

## Checks

1. **fresh**: two fresh computations of the same prompt (F1, F2) are identical.
2. **cache**: a call that reuses the cached prefix (C) equals the fresh one (F1).
3. **history**: a prompt answered after each of three different predecessors equals F1. The calls
   form one Eulerian circuit over 27 edges (28 calls; the first is an unjudged primer), with no
   unload or new salt inside the phase, so the cache carries across. Predecessor offsets 1, 2 and 4
   in file order. Across the committed set any two prompts share 530-568 characters of opening text,
   and pairs within one family share 530-535, so predecessor family is not what varies. Each
   history call records `shared_prefix_chars`: the length of the common prefix of the predecessor's
   and this prompt's flattened messages (null for the primer).
4. **load**: rounds of 5 distinct prompts sent concurrently equal F1 (4 rounds, 20 calls, each prompt
   judged at least twice). The report states the overlap actually observed.
5. **reference**: F1 equals a committed reference fingerprint, only when prompt hash, model, model
   digest and request parameters all match. No calls.

6. **settings** (opt-in, not in the default `checks`): the same prompt answered fresh under each server
   setting gives the right answer under all of them. See "Settings check" below.

Statuses: pass, fail, incomplete (a compared call errored), not_testable, not_tested.

## Budget

75 calls per run for the committed 9 prompts (27 + 28 + 20); hard cap 150 (`max_calls` above that is a
config error; a plan larger than `max_calls` exits 2 before any request). `--plan` writes
`plan.json` and prints counts with no network.

## What "fresh" means

- **Ollama**: `POST /api/generate {"keep_alive": 0}`, then poll `/api/ps` (1 s, up to 30 s) until the
  model is gone; if it stays resident the run aborts. A cached call is sent with no unload.
- **vLLM**: a new random `cache_salt` per fresh request; a cached call reuses its fresh call's salt.
  Salt support is decided once (`vllm.cache_salt`: auto = server version >= 0.9.0). Without it, checks
  1 and 2 are not_testable, and checks 3/4 use one plain first call per prompt, labelled "first call,
  not verified fresh".

## Exit codes

0 every check pass / not_testable / not_tested; 1 any check fail; 2 incomplete, aborted, config error
or plan over budget, or a required check not_tested / not_testable.

`require:` (config; a list of check names, default empty) makes a check mandatory: if a required
check ends not_tested or not_testable the exit code is 2 (a fail still exits 1), and the check is
marked `required` in `report.json` and `report.md`. A certify run sets `require` to all five checks.

## Running

```
BENCH_BASE_URL=... python scripts/determinism_bench/bench.py --config config.yaml --out DIR [--plan] [--write-references PATH]
```

The address is read from the environment and is never printed or written: only its length and a
sha256 prefix are recorded. `job.example.yaml` runs the same command as a one-off Kubernetes Job.
Output: `calls.jsonl`, `report.json`, `report.md` (and `plan.json` with `--plan`).

## Native Ollama API

For `type: ollama` the default is `ollama.api: native`: `POST /api/chat` with `stream: false`,
`think` set from `request.reasoning_effort`, and `options` = every other `request` key, then
`ollama.options`, then any per-call setting. Message content parts are flattened to one string.
The reply's `message.content`, `message.thinking`, `prompt_eval_count`, `eval_count` and `done_reason`
are what is recorded. `ollama.api: openai` keeps the `/v1/chat/completions` path. `report.json` records
`ollama_api` and `ollama_options`. A reference (check 5) is comparable only when its `ollama_api` and
`ollama_options` match too; a reference with neither key reads as `openai` with no options.

## Settings check

Needs `type: ollama`, `ollama.api: native`, and `settings` in `checks`. Config:
`settings: {num_batch: [512, 1024], answer_field: resolved_verb_iri, log_utc_offset_hours: -6}`.
A prompt may carry an optional `"expected": "<string>"`; without it the check judges agreement only.

Flash attention is a server-wide switch the operator flips between two invocations; `num_batch` is
set per request. Per block, for each prompt and each `num_batch`: unload, then one call.

1. Run the off block against a server with flash attention off: `--settings-block off`.
2. The operator restarts the server with flash attention on.
3. Run `--settings-block on`.
4. Score against the server log: `--settings-score LOG [LOG ...]` (no network).

Calls go to `settings-calls.jsonl` in `--out` (append mode). A block is refused (exit 2, no request) if
the ledger already holds it, if `on` is asked before every `off` call is HTTP 200, or if the ledger
plus the block would exceed `max_calls`. Budget: prompts x batches x 2 blocks = 36 for 9 prompts
(18 per block).

Parse rule: `json.loads(content)` only; no fallback, no repair. A parse error, a non-object, or a
missing or non-string `answer_field` gives answer null, and a null answer counts as wrong (malformed
counts as wrong).

Scoring parses the server log (syslog local time, offset `log_utc_offset_hours`, year from the ledger's
first `sent_utc`) and marks each call VALID or VOID (server loads in the call window, `-b`/`-ub`,
`n_batch`/`n_ubatch`, `-c` equal to `ollama.options.num_ctx` when set, flash attention state for the
block, one cold task, prompt tokens equal to the ledger's); a call with HTTP other than 200 is
INCOMPLETE. Per prompt: with `expected`, `right_all`, `wrong_all` or `split`; without, `agree` or
`disagree`; and whether all content hashes are equal (`same_bytes`). Status: fail if any prompt with a
VALID call is wrong_all / split / disagree; else void if any call VOID; else incomplete if any call is
missing or non-200; else pass (exit 0 / 1 / 2). Outputs: `settings-report.json` and `settings-report.md`
(answers, never content).

## Prompts and references

`prompts.json` is built by `build_prompts.py` from recorded synthetic requests, copied byte for byte.
References come from a certified run: `--write-references PATH` writes a references file from fresh
fingerprints of prompts whose check 1 passed; it is committed by review, never automatically.

## Limits

- **Load on Ollama.** The server runs concurrent requests in parallel only up to its parallel-slot
  setting, which the API does not report; declare it as `declared.parallel_slots`. The load check
  is labelled by that declaration: `load (queued)` when the slots are not declared or declared 1,
  `load (concurrent)` when declared above 1 (and for vLLM), and the label is only as good as the
  declaration. In the queued case the check tests queueing, not batching; `max_overlap_observed` counts requests in flight at the client either way. Within a
  round, every call after the first may reuse a slot's cached prefix, so check 4 is not a fresh
  check.
- **Shared hosts.** On Ollama every fresh call starts with an unload, which evicts the model for
  anyone else using that host. Run the bench only where unloading is agreed.
