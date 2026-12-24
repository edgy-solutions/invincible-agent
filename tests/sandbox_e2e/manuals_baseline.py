"""Manuals baseline: capture how cortex-bff answers manual questions, and compare counts.

Stage 1 of the manuals plan captures answers today; stage 4 re-captures after the
change and compares COUNTS (steps, warnings, sources), never prose. The question set
(templates Q1-Q9, instances filled by Lane 1) is an input file passed by path and is
never committed.

Subcommands: plan, capture, compare, and --selftest. Everything except `capture` is
stdlib only and offline; `capture` loads the mesh client lazily, inside its function.

WARNING ATTACHMENT follows a declared order (proposed by 7f, 12-24; the architect may
overrule). parse_answer still records all three positions per warning: prev_step_index,
next_step_index and inside_step_index. It then adds `attachment` and `attached_step_index`:
the step the warning is INSIDE if any, else the NEXT step, else "unattached" (None). The
step BEFORE is never used for attachment: a model that puts a warning after its step must
read as `differs`, never `same`.

Compare rules (declared, and the only ones; copied verbatim into the report under `rules`):
  worse   : warnings count fell (7f: every warning shown, they must not fall); OR a Q9
            answer went from 0 sources to 1 or more; OR sources fell from 1 or more to 0
            for any non-Q9 question; OR the question kind is xml_procedural and steps fell
            from 1 or more to 0 (7f: losing every step of a procedure is as clear as
            losing every source).
  same    : every count is equal AND warnings_by_step (attachment) is equal.
  differs : anything else (unjudged; a step-count change has no direction without the
            manual's true count; steps falling to 0 for any other kind stays differs).
  parser mismatch: a pair whose two records carry different `parser` versions is not
            classified; it is listed under `parser_mismatch`.
  There is no `better`: the harness has no ground truth.
Every `worse` carries reason "UNREVIEWED" and its triggering rules; a human fills the reason.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

PARSER_VERSION = "2"

KINDS = ("xml_procedural", "xml_descriptive", "pdf", "none")
ID_RE = re.compile(r"^Q[1-9]-[A-Za-z0-9_-]+$")

RULES = [
    "worse: warnings count fell (7f: every warning shown, they must not fall); "
    "OR a Q9 answer went from 0 sources to 1 or more; "
    "OR sources fell from 1 or more to 0 for any non-Q9 question; "
    "OR the question kind is xml_procedural and steps fell from 1 or more to 0 "
    "(7f: losing every step of a procedure is as clear as losing every source).",
    "same: every count is equal AND warnings_by_step (attachment) is equal.",
    "differs: anything else (unjudged; a step-count change has no direction "
    "without the manual's true count; steps falling to 0 for any other kind stays differs).",
    "parser mismatch: a pair whose two records carry different parser versions is not "
    "classified; it is listed under parser_mismatch.",
    "There is no 'better': the harness has no ground truth.",
    "Every 'worse' carries reason 'UNREVIEWED'; a human fills the reason.",
]

# --------------------------------------------------------------------------- parser

_NUM_RE = re.compile(r"^(\s*)(\d+)[.)]\s+(.+)")
_STEPWORD_RE = re.compile(
    r"^(\s*)(?:\*\*)?Step\s+(\d+)(?:\*\*)?[:.)]?(?:\*\*)?\s*(.+)", re.IGNORECASE
)
_LETTER_RE = re.compile(r"^(\s*)([a-z])[.)]\s+(.+)")
_ADMON_RE = re.compile(
    r"^(?:>\s*)+\[!(WARNING|CAUTION|NOTE|IMPORTANT)\]\s*(.*)$", re.IGNORECASE
)
_WARN_RE = re.compile(r"^(WARNING|CAUTION|NOTE)(?=$|[\s:\-\u2014\u2013*_])", re.IGNORECASE)
_HEAD_RE = re.compile(r"^#{1,6}\s+(.*?)\s*#*\s*$")


def _indent(raw: str) -> int:
    t = raw.expandtabs(4)
    return len(t) - len(t.lstrip())


def _warn_kind(word: str) -> str:
    w = word.upper()
    return "NOTE" if w == "IMPORTANT" else w


def parse_answer(markdown: str):
    """Pure. Return (steps, warnings) per the module rules."""
    lines = (markdown or "").splitlines()
    steps: list = []
    warnings: list = []
    stack: list = []  # dicts: indent, lettered, index, depth
    in_code = False
    open_item = None
    pending_blank = False

    for i, raw in enumerate(lines):
        lineno = i + 1
        stripped = raw.strip()
        if stripped.startswith("```"):
            in_code = not in_code
            continue
        if in_code:
            continue
        if not stripped:
            pending_blank = True
            continue
        indent = _indent(raw)

        m = _NUM_RE.match(raw) or _STEPWORD_RE.match(raw)
        lettered = False
        if m is None:
            ml = _LETTER_RE.match(raw)
            if ml is not None and stack:
                m = ml
                lettered = True
        if m is not None:
            m_indent = _indent(raw)
            number = m.group(2)
            text = m.group(3).strip()[:200]
            if lettered:
                while stack and (
                    stack[-1]["indent"] > m_indent
                    or (stack[-1]["lettered"] and stack[-1]["indent"] >= m_indent)
                ):
                    stack.pop()
                if not stack:
                    m = None
            else:
                while stack and stack[-1]["indent"] >= m_indent:
                    stack.pop()
        if m is not None:
            index = len(steps) + 1
            parent = stack[-1]["index"] if stack else None
            depth = len(stack)
            steps.append(
                {
                    "index": index,
                    "number": number,
                    "depth": depth,
                    "parent_index": parent,
                    "text": text,
                    "line": lineno,
                }
            )
            stack.append(
                {"indent": m_indent, "lettered": lettered, "index": index, "depth": depth}
            )
            open_item = index
        else:
            if pending_blank and indent == 0:
                open_item = None
        pending_blank = False

        # warnings
        kind = None
        wtext = None
        am = _ADMON_RE.match(stripped)
        hm = _HEAD_RE.match(stripped)
        if am:
            kind = _warn_kind(am.group(1))
            wtext = am.group(2).strip()
            if not wtext:
                wtext = _next_text(lines, i)
        elif hm:
            word = hm.group(1).strip().strip("*_:").strip().upper()
            if word in ("WARNING", "CAUTION", "NOTE"):
                kind = word
                wtext = _next_text(lines, i)
        else:
            s = re.sub(r"^(?:>\s*)+", "", stripped)
            s = re.sub(r"^(?:[-*]\s+|\d+[.)]\s+)", "", s)
            s = s.lstrip("*_ ")
            wm = _WARN_RE.match(s)
            # A word ended only by whitespace counts only in capitals ("NOTE The unit"),
            # as manuals print it; "Note that ..." is prose. "Note:" and "**Note**" count.
            if wm and (s[wm.end():wm.end() + 1] not in ("", " ", "	") or wm.group(1).isupper()):
                kind = wm.group(1).upper()
                wtext = s
        if kind:
            warnings.append(
                {
                    "kind": kind,
                    "text": (wtext or "")[:200],
                    "line": lineno,
                    "prev_step_index": None,
                    "next_step_index": None,
                    "inside_step_index": open_item,
                }
            )

    for w in warnings:
        prev_i = None
        next_i = None
        for s in steps:
            if s["line"] < w["line"]:
                prev_i = s["index"]
            elif s["line"] > w["line"] and next_i is None:
                next_i = s["index"]
        w["prev_step_index"] = prev_i
        w["next_step_index"] = next_i
        # Declared order (7f, 12-24): inside, else next, else unattached. Never prev.
        if w["inside_step_index"] is not None:
            w["attachment"] = "inside"
            w["attached_step_index"] = w["inside_step_index"]
        elif next_i is not None:
            w["attachment"] = "next"
            w["attached_step_index"] = next_i
        else:
            w["attachment"] = "unattached"
            w["attached_step_index"] = None
    return steps, warnings


def _next_text(lines, i):
    for j in range(i + 1, len(lines)):
        if lines[j].strip():
            return lines[j].strip()
    return ""


# ------------------------------------------------------------------- sources/counts


def extract_sources(events, final):
    found = set()
    from_keys = set()

    def take(lst, label):
        if isinstance(lst, list):
            for x in lst:
                if isinstance(x, str):
                    found.add(x)
                    from_keys.add(label)

    for ev in events or []:
        data = ev.get("data") if isinstance(ev, dict) else None
        if not isinstance(data, dict):
            continue
        take(data.get("referenced_uris"), "referenced_uris")
        b = data.get("bindings")
        if isinstance(b, dict):
            take(b.get("referenced_uris"), "bindings.referenced_uris")
    if isinstance(final, dict):
        rd = final.get("referenced_documents")
        if isinstance(rd, list):
            for x in rd:
                if isinstance(x, str):
                    found.add(x)
                    from_keys.add("final.referenced_documents")
                elif isinstance(x, dict):
                    v = x.get("uri") or x.get("id")
                    if isinstance(v, str):
                        found.add(v)
                        from_keys.add("final.referenced_documents")
    return sorted(found), sorted(from_keys)


def make_counts(steps, warnings, sources):
    by = {"WARNING": 0, "CAUTION": 0, "NOTE": 0}
    for w in warnings:
        by[w["kind"]] += 1
    top = sum(1 for s in steps if s["depth"] == 0)
    by_step = {}
    unattached = 0
    for w in warnings:
        a = w.get("attached_step_index")
        if a is None:
            unattached += 1
        else:
            by_step[a] = by_step.get(a, 0) + 1
    return {
        "steps": len(steps),
        "top_level_steps": top,
        "sub_steps": len(steps) - top,
        "warnings": len(warnings),
        "warnings_by_kind": by,
        "warnings_unattached": unattached,
        "warnings_by_step": {str(k): by_step[k] for k in sorted(by_step)},
        "sources": len(sources),
    }


# ------------------------------------------------------------------------- questions


def load_questions(path):
    """Return (set_name, questions, file_sha256). Raise ValueError on invalid input."""
    try:
        raw = Path(path).read_bytes()
    except OSError as e:
        raise ValueError(f"cannot read questions file ({type(e).__name__})")
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise ValueError("questions file is not valid JSON")
    if not isinstance(doc, dict) or not isinstance(doc.get("questions"), list):
        raise ValueError("questions file must be an object with a 'questions' list")
    seen = set()
    for n, q in enumerate(doc["questions"], 1):
        if not isinstance(q, dict):
            raise ValueError(f"question #{n} is not an object")
        qid = q.get("id")
        if not isinstance(qid, str) or not ID_RE.match(qid):
            raise ValueError(f"question #{n}: id must match {ID_RE.pattern}")
        if qid in seen:
            raise ValueError(f"duplicate id {qid}")
        seen.add(qid)
        if q.get("template") != qid.split("-", 1)[0]:
            raise ValueError(f"{qid}: template must equal the id prefix")
        if q.get("kind") not in KINDS:
            raise ValueError(f"{qid}: kind must be one of {', '.join(KINDS)}")
        if not isinstance(q.get("question"), str) or not q["question"].strip():
            raise ValueError(f"{qid}: question is empty")
    return doc.get("set"), doc["questions"], hashlib.sha256(raw).hexdigest()


def cmd_plan(args):
    try:
        _set, qs, _h = load_questions(args.questions)
    except ValueError as e:
        print(f"invalid: {e}", file=sys.stderr)
        return 2
    for q in qs:
        print(f"{q['id']}\t{q['template']}\t{q['kind']}\t{len(q['question'])}")
    print(f"{len(qs)} questions")
    return 0


# ------------------------------------------------------------------------- capture


def _now():
    return datetime.now(timezone.utc)


def _iso(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


def _write_new(path: Path, text: str):
    with open(path, "x", encoding="utf-8", newline="") as f:
        f.write(text)


def cmd_capture(args, run_fn=None):
    try:
        set_name, qs, qhash = load_questions(args.questions)
    except ValueError as e:
        print(f"invalid: {e}", file=sys.stderr)
        return 2
    if getattr(args, "only", None):
        want = [x.strip() for x in args.only.split(",") if x.strip()]
        known = {q["id"] for q in qs}
        bad = [x for x in want if x not in known]
        if bad:
            print(f"invalid: unknown id in --only: {', '.join(bad)}", file=sys.stderr)
            return 2
        qs = [q for q in qs if q["id"] in want]
    out = Path(args.out)
    targets = [out / "run.json"]
    for q in qs:
        targets += [out / f"{q['id']}.answer.md", out / f"{q['id']}.json"]
    clash = [t.name for t in targets if t.exists()]
    if clash:
        print(f"refusing to overwrite: {', '.join(clash)}", file=sys.stderr)
        return 3
    if getattr(args, "dry_run", False):
        print(f"dry-run: {len(qs)} questions, no targets exist")
        return 0
    out.mkdir(parents=True, exist_ok=True)

    if run_fn is None:
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import mesh_client  # lazy: only capture needs the network client

        run_fn = mesh_client.run

    harness_sha = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    started = _now()
    n_error = 0
    for q in qs:
        sent = _now()
        result = None
        error = None
        try:
            result = run_fn(q["question"], session_prefix="mb", print_status=False)
        except Exception as e:  # noqa: BLE001 - recorded by type name only
            error = type(e).__name__
            m = re.match(r"orchestrate failed: (\d{3})", str(e))
            if m:
                error += f" {m.group(1)}"
            n_error += 1
        fin = _now()
        result = result or {}
        text = result.get("text") or ""
        events = result.get("events") or []
        final = result.get("final")
        steps, warns = parse_answer(text)
        sources, sources_from = extract_sources(events, final)
        elapsed = result.get("elapsed_s")
        if not isinstance(elapsed, (int, float)):
            elapsed = (fin - sent).total_seconds()
        rec = {
            "id": q["id"],
            "template": q["template"],
            "kind": q["kind"],
            "question": q["question"],
            "session_id": result.get("session_id"),
            "sent_utc": _iso(sent),
            "finish_utc": _iso(fin),
            "elapsed_s": round(float(elapsed), 3),
            "error": error,
            "answer_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
            "answer_chars": len(text),
            "sources": sources,
            "sources_from": sources_from,
            "steps": steps,
            "warnings": warns,
            "counts": make_counts(steps, warns, sources),
            "parser": PARSER_VERSION,
        }
        _write_new(out / f"{q['id']}.answer.md", text)
        _write_new(out / f"{q['id']}.json", json.dumps(rec, indent=2, ensure_ascii=False))
        c = rec["counts"]
        print(
            f"{q['id']}\t{'ERROR ' + error if error else 'ok'}\t"
            f"steps={c['steps']} warnings={c['warnings']} sources={c['sources']}"
        )
    run_rec = {
        "set": set_name,
        "questions_file_sha256": qhash,
        "started_utc": _iso(started),
        "finished_utc": _iso(_now()),
        "harness_sha256": harness_sha,
        "n": len(qs),
        "n_error": n_error,
    }
    _write_new(out / "run.json", json.dumps(run_rec, indent=2))
    print(f"captured {len(qs)} ({n_error} errors)")
    return 0


# ------------------------------------------------------------------------- compare

_TOP_MEASURES = ("steps", "top_level_steps", "sub_steps", "warnings", "sources")
_KINDS_W = ("WARNING", "CAUTION", "NOTE")


def _load_dir(d):
    d = Path(d)
    recs = {}
    for p in sorted(d.glob("*.json")):
        if p.name == "run.json":
            continue
        try:
            r = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(r, dict) and "id" in r:
            recs[r["id"]] = r
    run = None
    rp = d / "run.json"
    if rp.exists():
        try:
            run = json.loads(rp.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            run = None
    return recs, run


def _m(b, n):
    return {"base": b, "new": n, "delta": n - b}


def compare(base_dir, new_dir):
    base, base_run = _load_dir(base_dir)
    new, new_run = _load_dir(new_dir)
    unpaired = [{"id": i, "side": "base"} for i in sorted(set(base) - set(new))]
    unpaired += [{"id": i, "side": "new"} for i in sorted(set(new) - set(base))]
    errored = []
    pairs = []
    parser_mismatch = []
    totals = {
        "same": 0, "differs": 0, "worse": 0, "errored": 0,
        "unpaired": len(unpaired), "parser_mismatch": 0,
    }
    for i in sorted(set(base) & set(new)):
        b, n = base[i], new[i]
        sides = [s for s, r in (("base", b), ("new", n)) if r.get("error")]
        if sides:
            errored.append({"id": i, "sides": sides})
            totals["errored"] += 1
            continue
        if b.get("parser") != n.get("parser"):
            parser_mismatch.append(
                {"id": i, "base_parser": b.get("parser"), "new_parser": n.get("parser")}
            )
            totals["parser_mismatch"] += 1
            continue
        bc, nc = b["counts"], n["counts"]
        meas = {k: _m(bc[k], nc[k]) for k in _TOP_MEASURES}
        meas["warnings_unattached"] = _m(
            bc.get("warnings_unattached", 0), nc.get("warnings_unattached", 0)
        )
        meas["warnings_by_kind"] = {
            k: _m(bc["warnings_by_kind"].get(k, 0), nc["warnings_by_kind"].get(k, 0))
            for k in _KINDS_W
        }
        template = n.get("template")
        trig = []
        if nc["warnings"] < bc["warnings"]:
            trig.append("warnings_fell")
        if template == "Q9" and bc["sources"] == 0 and nc["sources"] >= 1:
            trig.append("q9_sources_appeared")
        if template != "Q9" and bc["sources"] >= 1 and nc["sources"] == 0:
            trig.append("sources_vanished_non_q9")
        if n.get("kind") == "xml_procedural" and bc["steps"] >= 1 and nc["steps"] == 0:
            trig.append("xml_procedural_steps_vanished")
        flat_equal = all(v["delta"] == 0 for k, v in meas.items() if k != "warnings_by_kind")
        flat_equal = flat_equal and (
            bc.get("warnings_by_step", {}) == nc.get("warnings_by_step", {})
        )
        flat_equal = flat_equal and all(v["delta"] == 0 for v in meas["warnings_by_kind"].values())
        if trig:
            cls = "worse"
        elif flat_equal:
            cls = "same"
        else:
            cls = "differs"
        totals[cls] += 1
        pr = {"id": i, "template": template, "class": cls, "measures": meas}
        if cls == "worse":
            pr["reason"] = "UNREVIEWED"
            pr["triggered_rules"] = trig
        pairs.append(pr)
    return {
        "base_run": base_run,
        "new_run": new_run,
        "rules": RULES,
        "pairs": pairs,
        "errored": errored,
        "unpaired": unpaired,
        "parser_mismatch": parser_mismatch,
        "totals": totals,
    }


def cmd_compare(args):
    for d in (args.base, args.new):
        if not Path(d).is_dir():
            print("invalid: not a directory", file=sys.stderr)
            return 2
    rep = compare(args.base, args.new)
    Path(args.out).write_text(json.dumps(rep, indent=2), encoding="utf-8")
    for p in rep["pairs"]:
        m = p["measures"]
        print(
            f"{p['id']}\t{p['class']}\tsteps {m['steps']['base']}->{m['steps']['new']}\t"
            f"warnings {m['warnings']['base']}->{m['warnings']['new']}\t"
            f"sources {m['sources']['base']}->{m['sources']['new']}"
        )
    for e in rep["errored"]:
        print(f"{e['id']}\terrored\t{','.join(e['sides'])}")
    for u in rep["unpaired"]:
        print(f"{u['id']}\tunpaired\t{u['side']} only")
    for pm in rep["parser_mismatch"]:
        print(f"{pm['id']}\tparser_mismatch\t{pm['base_parser']} vs {pm['new_parser']}")
    t = rep["totals"]
    print(
        f"totals: same={t['same']} differs={t['differs']} worse={t['worse']} "
        f"errored={t['errored']} unpaired={t['unpaired']} "
        f"parser_mismatch={t['parser_mismatch']} (no 'better': no ground truth)"
    )
    return 0


# ------------------------------------------------------------------------- selftest


def _selftest():
    fails = []

    def check(name, cond):
        print(f"{'ok  ' if cond else 'FAIL'} {name}")
        if not cond:
            fails.append(name)

    # 1
    s, w = parse_answer("1. a\n2. b\n3. c\n4. d")
    check("1 plain steps", len(s) == 4 and all(x["depth"] == 0 for x in s) and not w)
    # 2
    s, w = parse_answer(
        "1. one\n2. two\n   1. sub two\n3. three\n   a. alpha\n   b. beta\n4. four\n"
        "5. five\na. flush letter"
    )
    d = [(x["depth"], x["parent_index"]) for x in s]
    check(
        "2 sub-steps and lettered",
        d == [(0, None), (0, None), (1, 2), (0, None), (1, 4), (1, 4), (0, None),
              (0, None), (1, 8)],
    )
    # 3
    s, _ = parse_answer("**Step 1:** open the panel\n**Step 2:** remove bolts\nstep 3. refit")
    check("3 Step form", len(s) == 3 and s[0]["number"] == "1" and s[0]["text"].startswith("open"))
    # 4
    txt4 = (
        "**WARNING:** hot surface\n\n> CAUTION: sharp edge\n\nNOTE \u2014 torque to spec\n\n"
        "> [!WARNING]\n> disconnect power\n\n### Caution\nuse gloves\n\n- **Note:** record it\n"
    )
    _, w = parse_answer(txt4)
    check(
        "4 six warning forms",
        [x["kind"] for x in w] == ["WARNING", "CAUTION", "NOTE", "WARNING", "CAUTION", "NOTE"],
    )
    check("4b admonition and heading text", w[3]["text"] == "> disconnect power" and w[4]["text"] == "use gloves")
    _, w = parse_answer("> [!IMPORTANT] keep dry")
    check("4c IMPORTANT is NOTE", len(w) == 1 and w[0]["kind"] == "NOTE")
    # 5
    _, w = parse_answer("WARNING: first\n1. a\n2. b\n\nCAUTION: between\n\n3. c\n\nNOTE: after")
    check(
        "5 positions",
        (w[0]["prev_step_index"], w[0]["next_step_index"]) == (None, 1)
        and (w[1]["prev_step_index"], w[1]["next_step_index"]) == (2, 3)
        and (w[2]["prev_step_index"], w[2]["next_step_index"]) == (3, None),
    )
    _, w = parse_answer("1. a\n2. b\n   NOTE: inside\n3. c")
    check("5b inside step", w[0]["inside_step_index"] == 2)
    check("5c inside null when broken", parse_answer("1. a\n\nNOTE: x")[1][0]["inside_step_index"] is None)
    # 13 attachment
    _, w = parse_answer("1. a\n2. b\n   NOTE: inside\n3. c")
    check("13a inside step 2 attaches inside", w[0]["attachment"] == "inside" and w[0]["attached_step_index"] == 2)
    _, w = parse_answer("1. a\n2. b\n\nCAUTION: between\n\n3. c")
    check("13b between 2 and 3 attaches next 3", w[0]["attachment"] == "next" and w[0]["attached_step_index"] == 3)
    s13, w = parse_answer("1. a\n2. b\n\nNOTE: after")
    check("13c after last step is unattached",
          w[0]["attachment"] == "unattached" and w[0]["attached_step_index"] is None
          and make_counts(s13, w, [])["warnings_unattached"] == 1)
    s13, w = parse_answer("WARNING: a\n\nNOTE: b")
    c13 = make_counts(s13, w, [])
    check("13d warnings and no steps all unattached",
          all(x["attachment"] == "unattached" for x in w) and c13["warnings_unattached"] == 2
          and c13["warnings_by_step"] == {})
    s13, w = parse_answer("WARNING: first\n1. a\n2. b\n   NOTE: in\n\nCAUTION: pre3\n3. c\n\nNOTE: tail")
    c13 = make_counts(s13, w, [])
    check("13e warnings_by_step mixed", c13["warnings_by_step"] == {"1": 1, "2": 1, "3": 1}
          and c13["warnings_unattached"] == 1)
    # 6
    s, w = parse_answer("```\n1. foo\nWARNING: x\n```\ntext")
    check("6 fenced ignored", not s and not w)
    # 7
    s, _ = parse_answer("- one\n* two\n- three")
    check("7 bullets are not steps", not s)
    # 8
    _, w = parse_answer("Please note that the unit is hot.")
    check("8 mid-sentence note", not w)
    _, w = parse_answer("Note that the unit is hot.\nNOTE The unit is hot.\nNote: torque to spec.\n**Note** keep clear.")
    check("8b lowercase word plus space is prose; capitals, colon, bold count", [x["line"] for x in w] == [2, 3, 4])
    # 9
    ev = [
        {"event": "context_update", "data": {"bindings": {"referenced_uris": ["u1", "u2"]}}},
        {"event": "context_update", "data": {"referenced_uris": ["u2", "u3"]}},
        {"event": "status", "data": "plain"},
    ]
    src, frm = extract_sources(ev, {"referenced_documents": [{"uri": "u4"}]})
    check("9 sources", src == ["u1", "u2", "u3", "u4"] and len(frm) == 3)

    tmp = tempfile.mkdtemp(prefix="mb-selftest-")
    try:
        # 10
        def rec(d, rid, steps=4, warns=2, srcs=1, err=None, kind=None, by_step=None, parser="2"):
            tpl = rid.split("-")[0]
            c = {
                "steps": steps, "top_level_steps": steps, "sub_steps": 0,
                "warnings": warns,
                "warnings_by_kind": {"WARNING": warns, "CAUTION": 0, "NOTE": 0},
                "sources": srcs,
                "warnings_unattached": 0,
                "warnings_by_step": by_step if by_step is not None else {"1": warns},
            }
            Path(d).mkdir(parents=True, exist_ok=True)
            (Path(d) / f"{rid}.json").write_text(
                json.dumps({"id": rid, "template": tpl, "kind": kind, "error": err,
                            "parser": parser, "counts": c}),
                encoding="utf-8",
            )

        b, n = os.path.join(tmp, "b"), os.path.join(tmp, "n")
        rec(b, "Q1-same"); rec(n, "Q1-same")
        rec(b, "Q2-warn", warns=3); rec(n, "Q2-warn", warns=2)
        rec(b, "Q3-steps", steps=5); rec(n, "Q3-steps", steps=6)
        rec(b, "Q9-src", srcs=0); rec(n, "Q9-src", srcs=1)
        rec(b, "Q4-err"); rec(n, "Q4-err", err="RuntimeError 502")
        rec(n, "Q5-onlynew")
        rep = compare(b, n)
        cl = {p["id"]: p for p in rep["pairs"]}
        check("10a equal is same", cl["Q1-same"]["class"] == "same")
        check(
            "10b warnings fell is worse, UNREVIEWED",
            cl["Q2-warn"]["class"] == "worse" and cl["Q2-warn"]["reason"] == "UNREVIEWED",
        )
        check("10c steps change differs", cl["Q3-steps"]["class"] == "differs")
        check("10d Q9 sources appeared is worse", cl["Q9-src"]["class"] == "worse")
        check("10e errored", [e["id"] for e in rep["errored"]] == ["Q4-err"])
        check("10f unpaired", rep["unpaired"] == [{"id": "Q5-onlynew", "side": "new"}])
        check("10g totals", rep["totals"] == {"same": 1, "differs": 1, "worse": 2, "errored": 1,
                                              "unpaired": 1, "parser_mismatch": 0})
        rec(b, "Q6-van", srcs=2); rec(n, "Q6-van", srcs=0)
        check("10h non-Q9 sources vanished is worse",
              {p["id"]: p for p in compare(b, n)["pairs"]}["Q6-van"]["class"] == "worse")
        rec(b, "Q7-proc", steps=4, kind="xml_procedural"); rec(n, "Q7-proc", steps=0, kind="xml_procedural")
        rec(b, "Q7-desc", steps=4, kind="xml_descriptive"); rec(n, "Q7-desc", steps=0, kind="xml_descriptive")
        rec(b, "Q7-mov", by_step={"2": 2}); rec(n, "Q7-mov", by_step={"3": 2})
        rec(b, "Q7-par", parser="1"); rec(n, "Q7-par", parser="2")
        rep2 = compare(b, n)
        c2 = {p["id"]: p for p in rep2["pairs"]}
        check("14a xml_procedural steps to 0 is worse, rule named",
              c2["Q7-proc"]["class"] == "worse"
              and "xml_procedural_steps_vanished" in c2["Q7-proc"]["triggered_rules"])
        check("14b xml_descriptive steps to 0 differs", c2["Q7-desc"]["class"] == "differs")
        check("14c warning moved step 2 to 3 differs, not same", c2["Q7-mov"]["class"] == "differs")
        check("14d parser mismatch listed, not classified",
              "Q7-par" not in c2 and rep2["parser_mismatch"] == [
                  {"id": "Q7-par", "base_parser": "1", "new_parser": "2"}]
              and rep2["totals"]["parser_mismatch"] == 1)

        # 12 plan
        def qfile(name, qs):
            p = os.path.join(tmp, name)
            Path(p).write_text(json.dumps({"set": "t", "questions": qs}), encoding="utf-8")
            return p

        def q(i, t=None, kind="pdf", text="how do I fit the part?"):
            return {"id": i, "template": t or i.split("-")[0], "kind": kind, "question": text}

        three = qfile("three.json", [q("Q1-a"), q("Q2-b", kind="xml_procedural"), q("Q9-c", kind="none")])
        check("plan 3-question sample", cmd_plan(SimpleNamespace(questions=three, out=None)) == 0)
        dup = qfile("dup.json", [q("Q1-a"), q("Q1-a")])
        check("12a duplicate id exits 2", cmd_plan(SimpleNamespace(questions=dup, out=None)) == 2)
        mis = qfile("mis.json", [q("Q1-a", t="Q2")])
        check("12b template mismatch exits 2", cmd_plan(SimpleNamespace(questions=mis, out=None)) == 2)

        # 11 capture refuses on existing target; run never called
        called = []

        def boom(*a, **k):
            called.append(1)
            raise AssertionError("run must not be called")

        out = os.path.join(tmp, "out")
        Path(out).mkdir()
        Path(out, "Q2-b.json").write_text("{}", encoding="utf-8")
        rc = cmd_capture(
            SimpleNamespace(questions=three, out=out, only=None, dry_run=False), run_fn=boom
        )
        check("11 capture refuses existing target (exit 3, run not called)", rc == 3 and not called)

        # capture happy path with a fake run, one raising
        def fake(message, **k):
            assert k == {"session_prefix": "mb", "print_status": False}
            if "boom" in message:
                raise RuntimeError("orchestrate failed: 502 b'x'")
            return {
                "final": {"referenced_documents": ["d1"]},
                "text": "1. a\r\n2. b\nWARNING: hot",
                "elapsed_s": 1.5,
                "events": [{"event": "x", "data": {"referenced_uris": ["d2"]}}],
                "session_id": "mb-1",
            }

        out2 = os.path.join(tmp, "out2")
        qf = qfile("cap.json", [q("Q1-a"), q("Q2-b", text="boom")])
        rc = cmd_capture(SimpleNamespace(questions=qf, out=out2, only=None, dry_run=False), run_fn=fake)
        r1 = json.loads(Path(out2, "Q1-a.json").read_text(encoding="utf-8"))
        r2 = json.loads(Path(out2, "Q2-b.json").read_text(encoding="utf-8"))
        run = json.loads(Path(out2, "run.json").read_text(encoding="utf-8"))
        check(
            "capture records",
            rc == 0 and r1["counts"]["steps"] == 2 and r1["counts"]["warnings"] == 1
            and r1["sources"] == ["d1", "d2"] and r1["parser"] == "2"
            and r2["error"] == "RuntimeError 502" and run["n"] == 2 and run["n_error"] == 1,
        )
        check("answer written byte-exact", Path(out2, "Q1-a.answer.md").read_bytes() == b"1. a\r\n2. b\nWARNING: hot")
        rc = cmd_capture(SimpleNamespace(questions=qf, out=out2, only=None, dry_run=False), run_fn=boom)
        check("second capture refuses", rc == 3 and not called)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    if fails:
        print(f"selftest FAILED: {len(fails)}")
        return 1
    print("selftest OK")
    return 0


# ----------------------------------------------------------------------------- main


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--selftest", action="store_true")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("plan")
    p.add_argument("--questions", required=True)
    p.add_argument("--out")
    c = sub.add_parser("capture")
    c.add_argument("--questions", required=True)
    c.add_argument("--out", required=True)
    c.add_argument("--only")
    c.add_argument("--dry-run", action="store_true", dest="dry_run")
    k = sub.add_parser("compare")
    k.add_argument("--base", required=True)
    k.add_argument("--new", required=True)
    k.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    if a.selftest:
        return _selftest()
    if a.cmd == "plan":
        return cmd_plan(a)
    if a.cmd == "capture":
        return cmd_capture(a)
    if a.cmd == "compare":
        return cmd_compare(a)
    ap.print_usage(sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
