"""Engine F's start checks for an overlay that carries code (proposal #666, sections 1.4, 7.2, 8.2).

OPT-IN. Three environment variables, read once at start. Unset `FIN_OVERLAY_CODE_DIR` means no
overlay code is configured: nothing here runs, and the engine starts exactly as it did.

- `FIN_OVERLAY_CODE_DIR`: the delivered copy of the overlay's code (a read-only mount in the pod).
- `FIN_OVERLAY_PACKAGE`: the one importable package the overlay provides.
- `FIN_OVERLAY_COMMIT`: the pinned full commit sha, 40 lowercase hex (the chart passes
  `policyOverlay.ref`).

If the directory is set and either of the others is not, the start is refused (`overlay_not_delivered`).
Lane 1 wires the three into the chart.

THE DELIVERY MARKER. The copy holds a top-level `overlay-delivery.txt` of exactly two LF lines:
`commit <40-hex>` then `digest <64-hex>`. The digest is over every regular file in the copy except
the marker: for each, the line `<sha256 of the file><two spaces><path>\\n` (`sha256sum`'s own format),
the paths relative to the copy root with `/` separators and no leading `./`, sorted by bytes (the C
locale); the digest is the sha256 of those lines joined. Every path segment must match
`[A-Za-z0-9._-]+`, so `sha256sum` never escapes a name. The shell recipe, which the init container
runs:

    cd "$COPY" && find . -type f ! -path ./overlay-delivery.txt | sed 's|^\\./||' | LC_ALL=C sort | while IFS= read -r f; do sha256sum "$f"; done | sha256sum | cut -c1-64

TRUST, as approved in #666. An overlay's code is TRUSTED. It is pinned to one full commit sha, loaded
once at start and never again, and imported into the engine's own process with the engine's own
permissions. The checks below establish that the delivered copy is that commit and has the shape the
engine expects. The import check (a measure module imports only `measure_verbs.PURE_IMPORTS`) is a
LINT on the source, so that an honest mistake fails at start. It is NOT A SANDBOX: nothing here
confines code written to do harm. The trust rests on the pin and on the review of the pinned commit.

THE CHECKS, in the order of 8.2's table. Each raises `OverlayRefused(step, file, check)`:
1 `overlay_not_delivered` / `overlay_commit_mismatch` / `overlay_digest_mismatch`;
2 `overlay_kit_report_mismatch`; 3 `overlay_package_shadows` (after it passes the copy is appended to
`sys.path`, last, once); 4 `overlay_module_outside_package` (for a code row: one whose module the
image does not hold, or whose top-level name is the pinned package; a row naming an image module is
not one); 5 `overlay_interface_unsupported`;
6 `overlay_row_invalid`. Whatever else a check raises on the overlay's input (a row that is not YAML, a file
it cannot read, a module that calls `exit`) is that check's refusal too (`_refuses_as`). `start()` catches the refusal, writes ONE `overlay_refused` line and exits
with `OVERLAY_REFUSED_EXIT`. The line holds names and hashes: never a file's contents, a row's
values, or an exception's message.
"""
from __future__ import annotations

import functools
import hashlib
import importlib.machinery
import importlib.util
import json
import keyword
import logging
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

try:  # same three-shape idiom as main.py: a sibling module in the flattened image
    import measure_verbs
except ImportError:
    from agent_fleet.finance_agent import measure_verbs

log = logging.getLogger(__name__)

ENV_CODE_DIR = "FIN_OVERLAY_CODE_DIR"
ENV_PACKAGE = "FIN_OVERLAY_PACKAGE"
ENV_COMMIT = "FIN_OVERLAY_COMMIT"

#: EX_CONFIG: reserved for a refused overlay, so it is never mistaken for a crash.
OVERLAY_REFUSED_EXIT = 78
#: The overlay interface versions this engine supports (1.4).
SUPPORTED_INTERFACES = frozenset({1})

MARKER = "overlay-delivery.txt"
REPORT = "measure-kit-report.json"
CASES_SUFFIX = ".cases.json"

_SEGMENT_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")
_DIGEST_RE = re.compile(r"^[0-9a-f]{64}$")

STEPS = ("overlay_not_delivered", "overlay_commit_mismatch", "overlay_digest_mismatch",
         "overlay_kit_report_mismatch", "overlay_package_shadows",
         "overlay_module_outside_package", "overlay_interface_unsupported", "overlay_row_invalid")


class OverlayRefused(Exception):
    """A start check refused the overlay. `file` is relative to the copy or the rows directory;
    `check` holds names and hashes only. `commit` and `digest` are filled by `check_overlay`."""

    def __init__(self, step: str, file: str, check: str, digest: str = "-"):
        super().__init__(step)
        self.step, self.file, self.check = step, file, check
        self.commit, self.digest = "-", digest


def _refuses_as(step: str, file: str = "-") -> Callable[[Callable[..., Any]], Callable[..., Any]]:
    """A check that raises anything but `OverlayRefused` refuses as `step`, naming the exception's type
    and never its message. Without this, input no check foresaw would leave the start as a crash with no
    refusal line. `SystemExit` is included: a module that calls `exit(0)` would otherwise stop the engine
    as a success. `KeyboardInterrupt` is not: a person stopping the process is not a refused overlay."""
    def wrap(check: Callable[..., Any]) -> Callable[..., Any]:
        @functools.wraps(check)
        def run(*args: Any, **kwargs: Any) -> Any:
            try:
                return check(*args, **kwargs)
            except OverlayRefused:
                raise
            except (Exception, SystemExit) as exc:  # noqa: BLE001
                raise OverlayRefused(step, file, type(exc).__name__) from None
        return run
    return wrap


@dataclass(frozen=True)
class OverlayConfig:
    copy_dir: Path
    package: str
    commit: str


@dataclass(frozen=True)
class CodeRow:
    """A declared row that names code from the copy: where it is declared and what it says."""
    measure_id: str
    file: str
    module: str
    interface: Any


def config_from_env(env: Mapping[str, str] | None = None) -> OverlayConfig | None:
    """None when no overlay code is configured. An incomplete config is returned as one with
    empty fields, which step 1 refuses as `overlay_not_delivered`."""
    env = os.environ if env is None else env
    code_dir = (env.get(ENV_CODE_DIR) or "").strip()
    if not code_dir:
        return None
    return OverlayConfig(Path(code_dir), (env.get(ENV_PACKAGE) or "").strip(),
                         (env.get(ENV_COMMIT) or "").strip())


# ── the digest ───────────────────────────────────────────────────────────────────────────────

def _files(copy_dir: Path) -> list[str]:
    """The paths of every regular file in the copy but the marker, `/`-separated, sorted by bytes.
    A symbolic link or a name outside the allowed characters is an `OverlayRefused`."""
    out: list[str] = []
    for root, dirs, names in os.walk(copy_dir, followlinks=False):
        for entry in [*dirs, *names]:
            if os.path.islink(os.path.join(root, entry)):
                rel = (Path(root) / entry).relative_to(copy_dir).as_posix()
                raise OverlayRefused("overlay_digest_mismatch", rel, "symbolic link in the copy")
        for name in names:
            rel = (Path(root) / name).relative_to(copy_dir).as_posix()
            if rel == MARKER:
                continue
            if not all(_SEGMENT_RE.match(seg) for seg in rel.split("/")):
                raise OverlayRefused("overlay_digest_mismatch", "-", "path outside the allowed characters")
            out.append(rel)
    return sorted(out, key=lambda p: p.encode("utf-8"))


def overlay_digest(copy_dir: Path | str) -> str:
    """The overlay digest of the copy (module docstring): sha256 over `sha256sum`'s lines."""
    copy_dir = Path(copy_dir)
    lines = "".join(f"{hashlib.sha256((copy_dir / rel).read_bytes()).hexdigest()}  {rel}\n"
                    for rel in _files(copy_dir))
    return hashlib.sha256(lines.encode("utf-8")).hexdigest()


# ── step 1: delivered ────────────────────────────────────────────────────────────────────────

@_refuses_as("overlay_not_delivered", MARKER)
def check_delivery(cfg: OverlayConfig) -> str:
    """Step 1. Returns the recomputed digest."""
    if not cfg.package or not cfg.commit:
        raise OverlayRefused("overlay_not_delivered", "-", "overlay configuration incomplete")
    marker = cfg.copy_dir / MARKER
    if not cfg.copy_dir.is_dir() or not marker.is_file():
        raise OverlayRefused("overlay_not_delivered", MARKER, "delivery marker missing")
    if not _COMMIT_RE.match(cfg.commit):
        raise OverlayRefused("overlay_commit_mismatch", MARKER, "pin is not 40 lowercase hex")
    lines = marker.read_bytes().decode("utf-8", "replace").split("\n")
    if (len(lines) != 3 or lines[2] != "" or not lines[0].startswith("commit ")
            or not lines[1].startswith("digest ")):
        raise OverlayRefused("overlay_not_delivered", MARKER, "delivery marker malformed")
    m_commit, m_digest = lines[0][len("commit "):], lines[1][len("digest "):]
    if not _COMMIT_RE.match(m_commit) or not _DIGEST_RE.match(m_digest):
        raise OverlayRefused("overlay_not_delivered", MARKER, "delivery marker malformed")
    if m_commit != cfg.commit:
        raise OverlayRefused("overlay_commit_mismatch", MARKER,
                             f"marker commit {m_commit[:12]} is not the pin {cfg.commit[:12]}")
    digest = overlay_digest(cfg.copy_dir)
    if digest != m_digest:
        raise OverlayRefused("overlay_digest_mismatch", MARKER,
                             f"marker digest {m_digest[:12]} is not recomputed {digest[:12]}",
                             digest=digest[:12])
    return digest


# ── step 2: the kit report ───────────────────────────────────────────────────────────────────

def delivered_hashes(cfg: OverlayConfig) -> tuple[dict[str, str], dict[str, str]]:
    """`(modules, cases)`: sha256 by relative path of each `.py` under the package and each
    `*.cases.json` at the top level. What the kit report must say, and what the kit writes."""
    modules: dict[str, str] = {}
    root = cfg.copy_dir / cfg.package
    if root.is_dir():
        for p in sorted(root.rglob("*.py")):
            if p.is_file():
                modules[p.relative_to(cfg.copy_dir).as_posix()] = hashlib.sha256(p.read_bytes()).hexdigest()
    cases = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
             for p in sorted(cfg.copy_dir.glob("*" + CASES_SUFFIX)) if p.is_file()}
    return modules, cases


def _hash_map_diff(kind: str, report: Any, delivered: dict[str, str]) -> str | None:
    if not isinstance(report, dict):
        return f"report {kind} is not a mapping"
    for path in sorted(set(delivered) | set(report)):
        if path not in report:
            return f"{kind} file {path} is not in the report"
        if path not in delivered:
            return f"report {kind} holds an entry with no delivered file"
        if report[path] != delivered[path]:
            return f"{kind} file {path} hash differs from the report"
    return None


# The kit's steps a start cannot do without: each must be in the report and be pass or warn.
REQUIRED_STEPS = ("load", "module_checks", "cases")


@_refuses_as("overlay_kit_report_mismatch", REPORT)
def check_report(cfg: OverlayConfig) -> None:
    """Step 2: the kit report is present, names the pin, has the three REQUIRED_STEPS as pass or warn,
    holds no other step but pass, warn or not_run, and its hash maps match the delivered files.
    No refusal text quotes the report: a check names only the required steps and delivered files."""
    def refuse(check: str):
        return OverlayRefused("overlay_kit_report_mismatch", REPORT, check)

    path = cfg.copy_dir / REPORT
    if not path.is_file():
        raise refuse("kit report missing")
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        raise refuse("kit report is not JSON") from None
    if not isinstance(report, dict):
        raise refuse("kit report is not a mapping")
    if report.get("commit") != cfg.commit:
        raise refuse("report commit is not the pin")
    steps = report.get("steps")
    if not isinstance(steps, dict):
        raise refuse("report holds no steps")
    def result_of(name: str):
        step = steps[name]
        return step.get("result") if isinstance(step, dict) else step

    for name in REQUIRED_STEPS:
        if name not in steps:
            raise refuse(f"report step {name} is missing")
        result = result_of(name)
        if result not in ("pass", "warn"):
            raise refuse(f"report step {name} is not pass or warn")
    for name in sorted(steps):
        if name in REQUIRED_STEPS:
            continue
        result = result_of(name)
        if result == "fail":
            raise refuse("a report step outside the required three failed")
        if result not in ("pass", "warn", "not_run"):
            raise refuse("a report step outside the required three is not pass, warn or not_run")
    modules, cases = delivered_hashes(cfg)
    for kind, delivered in (("modules", modules), ("cases", cases)):
        diff = _hash_map_diff(kind, report.get(kind), delivered)
        if diff:
            raise refuse(diff)


# ── step 3: the package, and the path ────────────────────────────────────────────────────────

def _same_path(a: str, b: Path) -> bool:
    try:
        return os.path.normcase(os.path.realpath(a or ".")) == os.path.normcase(os.path.realpath(b))
    except OSError:
        return False


def _image_finds(name: str, copy_dir: Path) -> bool:
    """Whether `name` is importable from the image: every finder is asked, with the copy left out
    of the path, so the answer is the same before and after the copy is appended."""
    mod = sys.modules.get(name)
    origin = getattr(getattr(mod, "__spec__", None), "origin", None)
    if mod is not None and not (origin and _under(Path(origin), copy_dir)):
        return True
    stripped = [p for p in sys.path if not _same_path(p, copy_dir)]
    for finder in sys.meta_path:
        find = getattr(finder, "find_spec", None)
        if find is None:
            continue
        try:
            spec = find(name, stripped if finder is importlib.machinery.PathFinder else None)
        except (ImportError, ValueError):
            continue
        if spec is not None:
            return True
    return False


def _under(path: Path, root: Path) -> bool:
    try:
        Path(os.path.realpath(path)).relative_to(os.path.realpath(root))
        return True
    except ValueError:
        return False


@_refuses_as("overlay_package_shadows")
def check_package(cfg: OverlayConfig) -> None:
    """Step 3, then the copy is appended to `sys.path`, last, once."""
    def refuse(file: str, check: str):
        return OverlayRefused("overlay_package_shadows", file, check)

    pkg = cfg.package
    if not pkg.isidentifier() or keyword.iskeyword(pkg):
        raise refuse("-", "package name is not a plain identifier")
    if _image_finds(pkg, cfg.copy_dir):
        raise refuse("-", f"package {pkg} is already importable from the image")
    for entry in sorted(os.listdir(cfg.copy_dir)):
        full = cfg.copy_dir / entry
        if entry == pkg and full.is_dir() and not full.is_symlink():
            continue
        if full.is_file() and not full.is_symlink() and (entry in (REPORT, MARKER)
                                                          or entry.endswith(CASES_SUFFIX)):
            continue
        raise refuse(entry, "top-level entry is not the package, a cases file, the kit report or the marker")
    if not (cfg.copy_dir / pkg).is_dir():
        raise refuse(pkg, "package directory missing")
    # The digest covers every file in the copy, so an import must not add a `__pycache__` to it: a
    # restart on the same volume would recompute a different digest and refuse.
    # Process-wide, deliberately. sys.pycache_prefix is not used: it moves reads as well as writes, so the
    # image's own __pycache__ would be skipped and every image module recompiled at start; this flag still
    # reads existing .pyc. A .pyc the engine wrote into the container's writable layer does not survive a
    # restart, so not writing one costs nothing beyond this process.
    sys.dont_write_bytecode = True
    if not any(_same_path(p, cfg.copy_dir) for p in sys.path):
        sys.path.append(str(cfg.copy_dir))


# ── steps 4 and 5: the rows, before anything imports ─────────────────────────────────────────

def _image_has_module(module: str, copy_dir: Path) -> bool:
    """Whether the image holds `module` without the copy: the packaged spelling, or an importable
    top-level name. A row for which this is False is a CODE row (the rule step 4 and 5 apply)."""
    if module.startswith(measure_verbs._PACKAGED):
        return True
    return _image_finds(module.split(".")[0], copy_dir)


def _origin_without_import(module: str, copy_dir: Path) -> Path | None:
    """The source file of `module` under the copy, found without importing any parent package."""
    path: list[str] | None = [str(copy_dir)]
    spec = None
    for part in module.split("."):
        spec = importlib.machinery.PathFinder.find_spec(part, path)
        if spec is None:
            return None
        path = list(spec.submodule_search_locations) if spec.submodule_search_locations is not None else None
    origin = getattr(spec, "origin", None)
    return Path(origin) if origin else None


def check_row_files(rows_dirs: Iterable[Path]) -> None:
    """Each row file holds a mapping with a `measure_id`. `read_rows` reads a whole directory, and what it
    raises on a file it cannot parse does not say which: here the refusal names the file an operator must fix."""
    import yaml

    for d in rows_dirs:
        for f in sorted(Path(d).glob("*.yaml")):
            try:
                raw = yaml.safe_load(f.read_text(encoding="utf-8"))
            except Exception as exc:  # noqa: BLE001 -- the type only: a parser's message quotes the file
                raise OverlayRefused("overlay_row_invalid", f.name, type(exc).__name__) from None
            mid = raw.get("measure_id") if isinstance(raw, dict) else None
            if not isinstance(mid, str) or not mid:
                raise OverlayRefused("overlay_row_invalid", f.name, "row is not a mapping with a measure_id")


def overlay_rows(rows_dirs: Iterable[Path]) -> dict[str, tuple[Path, dict]]:
    """The raw overlay rows (what the composer reads), by measure id, deleted ones left out."""
    out: dict[str, tuple[Path, dict]] = {}
    for d in rows_dirs:
        for key, (f, raw) in measure_verbs.read_rows(
                d, key_field="measure_id", error=measure_verbs.MeasureVerbError).items():
            if raw.get("deleted"):
                out.pop(key, None)
            else:
                out[key] = (f, raw)
    return out


@_refuses_as("overlay_row_invalid")
def check_rows(cfg: OverlayConfig, rows_dirs: Iterable[Path]) -> list[CodeRow]:
    """Steps 4 and 5 (the row half), on the RAW rows, before `load_measure_verbs` imports anything.

    A CODE ROW is an overlay row whose module the image does not hold, or whose top-level name is the
    pinned package. An overlay row that names an image module (e.g. agent_fleet.finance_agent.measure_modules.vac)
    brings no new code: it is not a code row, step 4 does not apply, and step 6 checks it as today (an import
    failure there is overlay_row_invalid). #666 §7.2 item 5: built-in rows are unchanged."""
    check_row_files(rows_dirs)
    raw_rows = overlay_rows(rows_dirs)
    code: list[CodeRow] = []
    for mid, (f, raw) in sorted(raw_rows.items()):
        comp = raw.get("computation")
        module = comp.get("module") if isinstance(comp, dict) else None
        if not isinstance(module, str) or _image_has_module(module, cfg.copy_dir) and not (
                module.split(".")[0] == cfg.package):
            continue
        row = CodeRow(mid, f.name, module, comp.get("interface"))
        if not module.startswith(cfg.package + "."):
            raise OverlayRefused("overlay_module_outside_package", f.name,
                                 f"module {module} is outside package {cfg.package}")
        origin = _origin_without_import(module, cfg.copy_dir)
        if origin is None or not _under(origin, cfg.copy_dir):
            raise OverlayRefused("overlay_module_outside_package", f.name,
                                 f"module {module} does not resolve to a file inside the copy")
        iface = row.interface
        if not isinstance(iface, int) or isinstance(iface, bool) or iface not in SUPPORTED_INTERFACES:
            raise OverlayRefused("overlay_interface_unsupported", f.name,
                                 "computation.interface missing or outside the supported set "
                                 f"{sorted(SUPPORTED_INTERFACES)}")
        code.append(row)
    return code


def module_agrees(module: Any, row_interface: Any) -> bool:
    """Whether `module` declares the INTERFACE its row does. One that declares none, or declares `True` or `1.0`
    (both equal 1 in Python), does not."""
    declared = getattr(module, "INTERFACE", None)
    return type(declared) is int and declared == row_interface


@_refuses_as("overlay_interface_unsupported")
def check_loaded(code: list[CodeRow], loaded_rows: Iterable[Any]) -> None:
    """Step 5, the module half: each code row's module declares the INTERFACE its row does."""
    by_id = {r.measure_id: r for r in loaded_rows}
    for c in code:
        row = by_id.get(c.measure_id)
        if row is None:
            continue
        if not module_agrees(measure_verbs._LOADED[row.resolved_module], c.interface):
            raise OverlayRefused("overlay_interface_unsupported", c.file,
                                 "module INTERFACE is missing or differs from the row's")


def load_rows(code: list[CodeRow], rows_dirs: Iterable[Path], *, builtins=None) -> list[Any]:
    """Step 6: today's loader. ANY exception, or a module's `SystemExit`, is a refusal that names its type and the row's file,
    never its message: a module's own import error can hold anything."""
    try:
        rows = measure_verbs.load_measure_verbs(overlay_dirs=list(rows_dirs), builtins=builtins)
    except (Exception, SystemExit) as exc:  # noqa: BLE001
        # The message is never logged or returned; it is only searched for a code row's file name.
        text = str(exc)
        names = [c.file for c in code]
        raise OverlayRefused("overlay_row_invalid", next((n for n in names if n in text), "-"),
                             type(exc).__name__) from None
    return rows


# ── the whole start ──────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class Loaded:
    rows: list[Any]
    code: list[CodeRow]
    commit: str
    digest: str
    package: str


def check_overlay(cfg: OverlayConfig, *, rows_dirs: Iterable[Path] | None = None, builtins=None) -> Loaded:
    """Checks 1 to 6 in order. Raises `OverlayRefused`; returns the loaded rows."""
    digest = "-"
    try:
        digest = check_delivery(cfg)
        check_report(cfg)
        check_package(cfg)
        dirs = list(measure_verbs.MEASURE_VERB_OVERLAY_DIRS() if rows_dirs is None else rows_dirs)
        code = check_rows(cfg, dirs)
        rows = load_rows(code, dirs, builtins=builtins)
        check_loaded(code, rows)
    except OverlayRefused as refused:
        refused.commit = cfg.commit if _COMMIT_RE.match(cfg.commit or "") else "-"
        if refused.digest == "-" and digest != "-":
            refused.digest = digest[:12]
        raise
    return Loaded(rows, code, cfg.commit, digest, cfg.package)


def refusal_line(r: OverlayRefused) -> str:
    return (f'overlay_refused step={r.step} file={r.file} check="{r.check}" '
            f"commit={r.commit} digest={r.digest}")


def start(cfg: OverlayConfig | None = None, *, rows_dirs: Iterable[Path] | None = None,
          builtins=None) -> list[Any] | None:
    """The engine's start. None when no overlay code is configured (nothing runs, nothing is
    logged). A refusal logs one line and exits `OVERLAY_REFUSED_EXIT`. Else the loaded rows."""
    cfg = config_from_env() if cfg is None else cfg
    if cfg is None:
        return None
    try:
        loaded = check_overlay(cfg, rows_dirs=rows_dirs, builtins=builtins)
    except OverlayRefused as refused:
        log.error(refusal_line(refused))
        sys.exit(OVERLAY_REFUSED_EXIT)
    interfaces = sorted({str(c.interface) for c in loaded.code})
    log.info("overlay loaded commit=%s digest=%s package=%s rows=%d interface=%s",
             loaded.commit, loaded.digest[:12], loaded.package, len(loaded.code),
             ",".join(interfaces) or "-")
    return loaded.rows
