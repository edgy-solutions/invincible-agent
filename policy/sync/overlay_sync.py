#!/usr/bin/env python3
"""Sync the policy to Topaz WITH one private overlay of `users` rows.

One person's row is kept outside this repository, because it carries an id that is not published.
What that row may grant is declared in `policy/users.yaml` under `private_overlay` and reviewed
there; only the id is private. A plain `topaz_sync.py` run does not know the row, so it would remove
that person's memberships. This tool composes the repository's policy with the overlay in a
temporary directory, validates the result, reports the task-audience cell check, and then runs the
existing `topaz_sync.py` UNCHANGED on the composed tree.

    python policy/sync/overlay_sync.py --overlay FILE [--policy-dir policy] [--topaz-url URL]
                                       [--check-only | --apply]

The default is a DRY RUN (`topaz_sync.py --dry-run`); only `--apply` writes. `--check-only` stops
after the validation and the report and never opens a connection. The steps stop at the first
failure with exit 2; a sync's own exit code is returned as it is.

THE ID IS NEVER PRINTED. Every line this tool prints, and every line its subprocess prints, goes
through `emit`, which replaces each overlay id with `<overlay user N>`. A refusal names the row
number and the field, never a value, and never the YAML parser's own text (it quotes the input).
The id is never on a command line or in an environment variable: the subprocess reads it from the
composed file. The committed ids are not masked.

Sync is the ONLY thing here that touches a network, and only in the last step.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import traceback
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
#: The sync this tool runs, unchanged. A name, so a test can point it at a stub.
TOPAZ_SYNC = HERE / "topaz_sync.py"

PLACEHOLDER = "<PUT-THE-ID-HERE>"
ROW_FIELDS = frozenset({"id", "display_name", "groups", "default"})
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_UUID_ANYWHERE = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")

#: Every overlay id seen so far, in row order, so the masker can name each by its row number.
_IDS: list[str] = []


def _register(oid: str) -> None:
    """Add an id to the masker once (case-insensitively), in the order first seen."""
    if oid and oid.lower() not in {i.lower() for i in _IDS}:
        _IDS.append(oid)


class Refusal(Exception):
    """A refusal with a message that names a row and a field and never a value."""


def emit(text: str = "", *, err: bool = False) -> None:
    """The ONE place anything is printed. Each overlay id becomes `<overlay user N>`."""
    for n, oid in enumerate(_IDS, 1):
        if oid:
            text = re.sub(re.escape(oid), f"<overlay user {n}>", text, flags=re.IGNORECASE)
    print(text, file=sys.stderr if err else sys.stdout, flush=True)


# ---- C1: read and refuse the overlay ---------------------------------------------------------

def _in_git_checkout(path: Path) -> bool:
    return any((p / ".git").exists() for p in [path, *path.parents])


def _git(args: list[str], cwd: Path) -> str | None:
    try:
        r = subprocess.run(["git", "-C", str(cwd), *args], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    return r.stdout.strip() if r.returncode == 0 else None


def _declared(policy_dir: Path) -> dict:
    users_yaml = policy_dir / "users.yaml"
    try:
        doc = yaml.safe_load(users_yaml.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        raise Refusal("the policy's users.yaml is missing or not YAML") from None
    block = doc.get("private_overlay") if isinstance(doc, dict) else None
    if not isinstance(block, dict):
        raise Refusal("the policy declares no private_overlay")
    if block.get("kind") != "users":
        raise Refusal("private_overlay: kind is not `users`, the only kind a row may be")
    if not isinstance(block.get("rows"), int) or isinstance(block.get("rows"), bool):
        raise Refusal("private_overlay: `rows` is not a number")
    if not isinstance(block.get("groups"), list) or not isinstance(block.get("default"), dict):
        raise Refusal("private_overlay: `groups` or `default` is not declared")
    return block


def _policy_text(policy_dir: Path) -> str:
    return "\n".join(p.read_text(encoding="utf-8", errors="replace").lower()
                     for p in sorted(policy_dir.rglob("*.yaml")))


def read_overlay(path: Path, policy_dir: Path) -> list[dict]:
    """The overlay's rows, or a Refusal. The ids are registered for masking BEFORE any check."""
    block = _declared(policy_dir)
    try:
        resolved = path.resolve(strict=True)
        raw = resolved.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise Refusal("the overlay file is missing or unreadable") from None
    # Register for masking BEFORE any check: each row's string `id` first (so row 1 is `<overlay
    # user 1>`), then every uuid-shaped string anywhere in the raw text, because a mistyped file can
    # put the id in a key or a wrongly spelled field.
    try:
        doc = yaml.safe_load(raw)
        parse_failed = False
    except yaml.YAMLError:
        doc, parse_failed = None, True
    if isinstance(doc, dict) and isinstance(doc.get("users"), list):
        for r in doc["users"]:
            if isinstance(r, dict) and isinstance(r.get("id"), str):
                _register(r["id"])
    for found in _UUID_ANYWHERE.findall(raw):
        _register(found)
    if parse_failed:
        raise Refusal("the overlay file is not YAML")   # the parser's own text quotes the input
    if not isinstance(doc, dict):
        raise Refusal("the overlay file is not a mapping with a `users` key")
    rows = doc.get("users")
    if set(doc) != {"users"}:
        raise Refusal("the overlay has a top-level key other than `users`")
    if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
        raise Refusal("the overlay's `users` is not a list of rows")
    if _in_git_checkout(resolved.parent):
        raise Refusal("the overlay file is inside a git checkout")
    if len(rows) != block["rows"]:
        raise Refusal(f"the overlay holds {len(rows)} row(s); private_overlay declares {block['rows']}")

    tree = _policy_text(policy_dir)
    seen: set[str] = set()
    for n, row in enumerate(rows, 1):
        if set(row) - ROW_FIELDS:      # a key is text from the file: name the row, never the key
            raise Refusal(f"row {n}: carries a field other than id, display_name, groups, default")
        oid = row.get("id")
        if not isinstance(oid, str) or oid == PLACEHOLDER:
            raise Refusal(f"row {n}: field `id` is still the placeholder or is not set")
        if not _UUID.match(oid):
            raise Refusal(f"row {n}: field `id` is not a lowercase uuid")
        if oid in tree:
            raise Refusal(f"row {n}: field `id` already appears in the policy tree")
        if oid in seen:
            raise Refusal(f"row {n}: field `id` repeats another row's")
        seen.add(oid)
        if "display_name" in row and not isinstance(row["display_name"], str):
            raise Refusal(f"row {n}: field `display_name` is not text")
        groups = row.get("groups")
        if not isinstance(groups, list) or {str(g) for g in groups} != {str(g) for g in block["groups"]}:
            raise Refusal(f"row {n}: field `groups` differs from private_overlay's")
        default, want = row.get("default"), block["default"]
        if not (isinstance(default, dict) and set(default) == set(want)
                and default.get("persona") == want.get("persona")
                and sorted(map(str, default.get("domains") or [])) == sorted(map(str, want.get("domains") or []))):
            raise Refusal(f"row {n}: field `default` differs from private_overlay's")
    return rows


# ---- C2: compose -----------------------------------------------------------------------------

def compose(policy_dir: Path, rows: list[dict], tmp: Path) -> Path:
    """`<tmp>/policy`: the tree copied, its users.yaml carrying the rows and no `private_overlay`."""
    dest = tmp / "policy"
    shutil.copytree(policy_dir, dest, ignore=shutil.ignore_patterns("__pycache__", ".git", "*.pyc"))
    doc = yaml.safe_load((policy_dir / "users.yaml").read_text(encoding="utf-8")) or {}
    doc.pop("private_overlay", None)
    doc["users"] = list(doc.get("users") or []) + [dict(r) for r in rows]
    with (dest / "users.yaml").open("w", encoding="utf-8", newline="") as f:
        yaml.safe_dump(doc, f, sort_keys=False, allow_unicode=True)
    return dest


# ---- C3/C4: validate and report --------------------------------------------------------------

def validate_and_report(composed: Path) -> bool:
    """False if the composed tree does not validate. The report is report-only."""
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    import validate_policy
    errors = validate_policy.validate(composed, composed)
    if errors:
        emit("===== composed policy is INVALID =====", err=True)
        for e in errors:
            emit(f"  {e}", err=True)
        return False
    emit("===== composed policy validates =====")
    try:
        import audience_label_check as alc
        report = alc.audience_label_report(composed, composed, compare_baseline=True)
        for line in report.lines(members=False):
            emit(line)
    except Exception as exc:    # report-only: nothing here changes the exit code
        emit(f"REPORT the task-audience check did not run: {type(exc).__name__}")
    return True


# ---- C6: the sync ----------------------------------------------------------------------------

def run_sync(composed: Path, topaz_url: str | None, apply: bool) -> int:
    cmd = [sys.executable, "-X", "utf8", "-u", str(TOPAZ_SYNC), "--policy-dir", str(composed)]
    if topaz_url:
        cmd += ["--topaz-url", topaz_url]
    if not apply:
        cmd.append("--dry-run")
    # PYTHONIOENCODING outranks -X utf8 for the child's streams, so a value set in the caller's shell
    # could stop the sync part way through its writes.
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)

    def pump(stream, err: bool) -> None:
        for line in iter(stream.readline, b""):
            emit(line.decode("utf-8", errors="replace").rstrip("\r\n"), err=err)

    threads = [threading.Thread(target=pump, args=(proc.stdout, False)),
               threading.Thread(target=pump, args=(proc.stderr, True))]
    for t in threads:
        t.start()
    code = proc.wait()
    for t in threads:
        t.join()
    return code


def _describe_tree(policy_dir: Path) -> None:
    line = f"policy tree: {policy_dir}"
    if _git(["rev-parse", "--show-toplevel"], policy_dir):
        commit = _git(["rev-parse", "--short", "HEAD"], policy_dir) or "unknown"
        dirty = _git(["status", "--porcelain", "--", "."], policy_dir)
        line += f"  commit {commit}  policy/ {'clean' if dirty == '' else 'NOT clean'}"
    else:
        line += "  (not a git checkout)"
    emit(line)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Sync the policy plus one private overlay of users rows.")
    ap.add_argument("--overlay", required=True, metavar="FILE")
    ap.add_argument("--policy-dir", default="policy")
    ap.add_argument("--topaz-url", default=None)
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--check-only", action="store_true",
                      help="compose, validate and report; open no connection")
    mode.add_argument("--apply", action="store_true", help="write (the default is a dry run)")
    args = ap.parse_args(argv)

    # A redirected stdout on Windows is cp1252: one character it cannot encode must not raise.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")

    _IDS.clear()
    policy_dir = Path(args.policy_dir).resolve()
    try:
        _describe_tree(policy_dir)
        emit("mode: " + ("check-only" if args.check_only else "APPLY" if args.apply else "dry-run"))
        rows = read_overlay(Path(args.overlay), policy_dir)
        emit(f"overlay rows={len(rows)}")
        # Beside the overlay file, so the id never leaves its private folder.
        with tempfile.TemporaryDirectory(prefix="overlay-sync-", dir=Path(args.overlay).resolve().parent) as td:
            composed = compose(policy_dir, rows, Path(td))
            if not validate_and_report(composed):
                return 2
            if args.check_only:
                emit("===== check-only: no connection opened =====")
                return 0
            return run_sync(composed, args.topaz_url, args.apply)
    except Refusal as r:
        emit(f"REFUSED: {r}", err=True)
        return 2
    except Exception:
        emit("ERROR: the overlay sync crashed", err=True)
        for line in traceback.format_exc().splitlines():
            emit(line, err=True)
        return 2


if __name__ == "__main__":
    sys.exit(main())
