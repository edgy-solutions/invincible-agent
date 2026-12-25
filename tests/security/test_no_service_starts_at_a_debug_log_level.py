"""Every service starts at log level `info` or above.

A service starts at the log level its launch files give it: the chart (values, templates and files),
the Procfiles, the Dockerfiles, the compose files, and the places in our own code that start uvicorn or
set a log level. This seal reads each of them, and the rendered chart.

It holds a short list of accepted ways to give a level, and refuses everything else:
- a literal: `info`, `warning`, `error` or `critical` in any case, the `logging` name of one, or a number
  from 20 up;
- an environment setting or chart value whose own name says it is a log level, because the seal reads that
  name wherever a launch file sets it; a default given with it is one of those literals.

It also keeps hypercorn's own access log off, which no service of ours turns on today.

What it cannot see: a level given at install time, with `--set` or a values file kept elsewhere.
"""
from __future__ import annotations

import ast
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

_REPO = Path(__file__).resolve().parents[2]
_CHART = _REPO / "helm" / "invincible-agent"
_LEVEL = r"(?:(?:info|warning|error|critical|[2-9]\d|[1-9]\d{2,})(?![\w.-]))"
_REFUSED = "a log level this seal cannot read, or one below info"

# Any name that says it is a log level (`--log-level`, `LOG_LEVEL`, `UVICORN_LOG_LEVEL`, `logLevel`).
_MENTION = re.compile(r"\w*log[-_]?level\w*", re.IGNORECASE)
# What may follow it: the marks between a name and its value, and then an accepted value. That is a
# literal, or a shell setting or chart value whose own name says it is a log level.
_DEFAULT = rf":?-[\"']?{_LEVEL}[\"']?\}}"
_PIPES = rf"(?:\s*\|\s*(?:quote|lower|upper|default\s+[\"']?{_LEVEL}[\"']?))*\s*-?\}}\}}"
_ACCEPTED = re.compile(
    r"(?:[\s\"'=:,\[\\]|-\s|\bvalue:)*"
    rf"(?:{_LEVEL}"
    rf"|\$\{{\w*log_?level\w*{_DEFAULT}"
    r"|\$(?:\w*log_?level\w*|\{\w*log_?level\w*\}|\(\w*log_?level\w*\))(?!\w)"
    rf"|\{{\{{-?\s*\.Values\.[\w.]*log_?level{_PIPES})", re.IGNORECASE)
# A logging config file can set any level, so no launch file may name one. Hypercorn's own config file
# can set it too.
_CONFIG = re.compile(r"--log-config\b|\bUVICORN_LOG_CONFIG\b"
                     r"|\bhypercorn\b(?:\\\n|[^\n])*?[\s\"'](?:--config|-c)\b")
# Hypercorn's access log is off unless a launch file asks for it. Its older option `--access-log` is also
# uvicorn's name for its own, which the process rewrites, so that spelling counts on a hypercorn line only.
_ACCESS_LOG = re.compile(r"(?:--)?access[-_]?logfi\w*|\w*accesslog\b"
                         r"|\bhypercorn\b(?:\\\n|[^\n])*?[\s\"']--access-log\b", re.IGNORECASE)
_ACCESS_LOG_REMEDY = (" (hypercorn's access log can be turned on only once `ProcessLog` rewrites the "
                      "`hypercorn.access` logger; that is a change of its own, and it lifts this rule)")


def _uncommented(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


def _levels_refused(text: str) -> list[str]:
    """Each log level the text sets in a way that is not on the accepted list."""
    out, at = [], 0
    while name := _MENTION.search(text, at):
        at = name.end()
        before = text[:name.start()]
        if before.endswith(("$", "${", "$(")):                                   # a shell setting is read
            rest = {"$": "", "{": rf"(?:\}}|{_DEFAULT})", "(": r"\)"}[before[-1]]
        elif re.search(r"\{\{[^{}\n]*\.Values\.[\w.]*$", before):                # a chart value is read
            rest = _PIPES
        else:
            rest = _ACCEPTED.pattern
        if value := re.compile(rest, re.IGNORECASE).match(text, at):
            at = value.end()
        else:
            out.append(re.match(r"\s*[^\n]*(?:\n[^\n]*)?", text[name.start():name.end() + 60]).group(0))
    return out


def refused(text: str) -> list[str]:
    """Each place in a launch file that sets a level this seal does not accept, that names a logging
    config file, or that turns on hypercorn's access log."""
    text = _uncommented(text)
    return [f"{hit}: {_REFUSED}" for hit in _levels_refused(text)] + [
        m.group(0) + remedy for rule, remedy in ((_CONFIG, ""), (_ACCESS_LOG, _ACCESS_LOG_REMEDY))
        for m in rule.finditer(text)]


def launch_files(repo: Path = _REPO) -> list[Path]:
    fleet = repo / "agent_fleet"
    helm = [p for p in (repo / "helm").rglob("*")
            if p.is_file() and p.suffix in {".yaml", ".yml", ".tpl", ".py", ".sh", ".json"}]
    return sorted({*helm, *repo.glob("Procfile*"), *fleet.glob("*/Procfile*"),
                   *repo.glob("Dockerfile*"), *fleet.glob("*/Dockerfile*"),
                   *(repo / ".github" / "docker").glob("*"),
                   *repo.glob("docker-compose*.yml"), *(repo / "examples").glob("docker-compose*.yml"),
                   *(repo / "examples").glob(".env*")})


def _accepted_in_code(value: ast.expr) -> bool:
    """The accepted list for an expression. A name is not followed to where it is set."""
    if isinstance(value, ast.Call) and isinstance(value.func, ast.Attribute) and not value.args \
            and value.func.attr in {"lower", "upper"}:
        value = value.func.value
    if isinstance(value, ast.Call) and ast.unparse(value.func) in {"os.getenv", "os.environ.get"}:
        name, *default = value.args
        if value.keywords or not (isinstance(name, ast.Constant) and _MENTION.fullmatch(str(name.value))):
            return False
        value = default[0] if default else ast.Constant(None)
    if isinstance(value, ast.Attribute) and ast.unparse(value.value) == "logging":
        return value.attr in {"INFO", "WARNING", "ERROR", "CRITICAL"}
    # None leaves the level to the server or to `logging`, and both start at info or above.
    return isinstance(value, ast.Constant) and (
        value.value is None or re.fullmatch(_LEVEL, str(value.value), re.IGNORECASE) is not None)


# The text that picks a file of ours to be read with `low_starts`.
_A_START = re.compile(r"\b(?:uvicorn\.(?:run|Config)|logging\.basicConfig)\(|\.setLevel\(")
# The loggers whose level is the process's or the server's own, as code reaches them.
_ROOT_OR_SERVER = re.compile(
    r"logging\.root|logging\.getLogger\((?:None|'(?:root|(?:uvicorn|hypercorn)[\w.]*)?')?\)")


def low_starts(source: str) -> list[str]:
    """What is wrong with each place our code starts uvicorn or sets a log level: a level this seal does
    not accept, or a logging config of its own. A logger that is neither the process's nor the server's
    own may take its level from a name, but not a low one written out."""
    out = []
    for call in (n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Call)):
        option = {"uvicorn.run": "log_level", "uvicorn.Config": "log_level",
                  "logging.basicConfig": "level"}.get(ast.unparse(call.func))
        levels = [kw.value if kw.arg else kw for kw in call.keywords if kw.arg in {option, None}] if option else []
        if isinstance(call.func, ast.Attribute) and call.func.attr == "setLevel" and (
                _ROOT_OR_SERVER.fullmatch(ast.unparse(call.func.value))
                or any(isinstance(a, ast.Constant) or ast.unparse(a).startswith("logging.") for a in call.args)):
            levels = [*call.args, *call.keywords]
        out += [f"line {call.lineno}: {_REFUSED}" for level in levels if not _accepted_in_code(level)]
        out += [f"line {call.lineno}: a logging config of its own" for kw in call.keywords
                if option and kw.arg == "log_config" and ast.unparse(kw.value) != "None"]
    return out


def our_code() -> list[Path]:
    ours = [p for root in ("agent_fleet", "src") for p in (_REPO / root).rglob("*.py")
            if not {".venv", "__pycache__", "tests"} & set(p.parts)]
    return sorted([*ours, *(_CHART / "files").rglob("*.py")])


def rendered_low_levels(docs: list[dict]) -> list[tuple[str, str]]:
    """(workload, what sets it) for each container of the rendered chart that starts at a low level."""
    out = []
    for doc in docs:
        spec = doc.get("spec") or {}
        if doc.get("kind") == "CronJob":
            spec = (spec.get("jobTemplate") or {}).get("spec") or {}
        pod = spec if doc.get("kind") == "Pod" else (spec.get("template") or {}).get("spec") or {}
        for c in [*(pod.get("containers") or []), *(pod.get("initContainers") or [])]:
            said = " ".join(str(w) for w in [*(c.get("command") or []), *(c.get("args") or [])])
            settings = [f"{e.get('name')}={e.get('value')}" for e in c.get("env") or []]
            out += [(doc["metadata"]["name"], hit) for text in (said, *settings) for hit in refused(text)]
        if doc.get("kind") == "ConfigMap":
            out += [(doc["metadata"]["name"], hit) for k, v in (doc.get("data") or {}).items()
                    for hit in refused(f"{k}: {v}")]
    return out


def _render(*extra: str) -> list[dict]:
    r = subprocess.run(["helm", "template", "r", str(_CHART), *extra], capture_output=True,
                       text=True, check=False, cwd=str(_REPO), timeout=300)
    assert r.returncode == 0, f"helm template failed:\n{r.stderr[-700:]}"
    return [d for d in yaml.safe_load_all(r.stdout) if d]


# -- the seal ---------------------------------------------------------------------------------------


def test_no_launch_file_sets_a_low_level():
    files = launch_files()
    names = {str(p.relative_to(_REPO)) for p in files}
    # Control: each kind of launch file is really among those read.
    assert {"Procfile", "agent_fleet/ontology_service/Procfile", ".github/docker/Dockerfile.agent",
            "helm/invincible-agent/values.yaml", "helm/invincible-agent/values-sandbox.yaml",
            "helm/invincible-agent/templates/projector.yaml", "docker-compose.e2e.yml"} <= names
    found = {str(p.relative_to(_REPO)): hits for p in files
             if (hits := refused(p.read_text(encoding="utf-8")))}
    assert found == {}


def test_no_service_of_ours_starts_its_server_at_a_low_level():
    starts = [p for p in our_code() if _A_START.search(p.read_text(encoding="utf-8"))]
    # Control: the starts are found, the chart's own program among them.
    assert len(starts) >= 5 and _CHART / "files" / "domain-broker.py" in starts
    assert {str(p.relative_to(_REPO)): wrong for p in starts
            if (wrong := low_starts(p.read_text(encoding="utf-8")))} == {}


@pytest.mark.skipif(shutil.which("helm") is None, reason="helm not installed")
@pytest.mark.parametrize("values", [(), ("values-sandbox.yaml",)])
def test_the_rendered_chart_starts_nothing_at_a_low_level(values):
    extra = [a for v in values for a in ("-f", str(_CHART / v))]
    docs = _render(*extra)
    assert sum(d.get("kind") in {"Deployment", "StatefulSet"} for d in docs) > 10      # control
    assert rendered_low_levels(docs) == []
    # Control: the same render with one level lowered is seen.
    lowered = rendered_low_levels(_render(*extra, "--set", "electric.logLevel=debug"))
    assert [w for w, _ in lowered] and {hit for _, hit in lowered} == {f"ELECTRIC_LOG_LEVEL=debug: {_REFUSED}"}


# -- the rules find what they are for ---------------------------------------------------------------


@pytest.mark.parametrize("text", [
    "web: python -m uvicorn app:app --log-level debug",
    "web: python -m uvicorn app:app --log-level=trace",
    'CMD ["uvicorn", "app:app", "--log-level", "debug"]',
    "args:\n  - --log-level\n  - debug",
    'args:\n  - "--log-level"\n  - "trace"',
    "web: uvicorn app:app \\\n  --log-level \\\n  debug",
    "ENV LOG_LEVEL=debug",
    "ENV UVICORN_LOG_LEVEL trace",
    "env:\n  - name: LOG_LEVEL\n    value: debug",
    'env:\n  - name: UVICORN_LOG_LEVEL\n    value: "TRACE"',
    "env:\n  LOG_LEVEL: Debug",
    "someService:\n  logLevel: debug",
    'value: {{ .Values.x.logLevel | default "debug" }}',
    "web: uvicorn app:app --log-level ${LOG_LEVEL:-debug}",
    "web: uvicorn app:app --log-level ${LEVEL:-debug}",
    "web: uvicorn app:app --log-level=${LOG_LEVEL-trace}",
    'web: uvicorn app:app --log-level "${LOG_LEVEL:="debug"}"',
    "environment:\n  - LOG_LEVEL=${E2E_LEVEL:-debug}",
    "environment:\n  - LEVEL=debug\n  - LOG_LEVEL=${LEVEL:-info}",
    "web: uvicorn app:app --log-level ${LEVEL:-info}",
    "web: uvicorn app:app --log-level ${LEVEL-warning}",
    "web: uvicorn app:app --log-level $LEVEL",
    "ARG LEVEL=debug\nENV LOG_LEVEL=${LEVEL}",
    "args: [--log-level, $(LEVEL)]",
    "web: uvicorn app:app --log-level ${LEVEL:-$OTHER}",
    "web: uvicorn app:app --log-level ${LOG_LEVEL:-${OTHER}}",
    "web: uvicorn app:app --log-level ${LEVEL}",
    "web: uvicorn app:app --log-level ${LOG_LEVEL:-$OTHER}",
    "web: uvicorn app:app --log-level ${LOG_LEVEL:+info}",
    "web: uvicorn app:app --log-level `cat level`",
    "web: uvicorn app:app --log-level $(cat level)",
    "echo ${LOG_LEVEL:-debug}",
    "ENV LOG_LEVEL=NOTSET",
    "ENV LOG_LEVEL=0",
    "ENV LOG_LEVEL=10",
    "ENV LOG_LEVEL=",
    "ENV LOG_LEVEL=info-ish",
    "ENV LOG_LEVEL_DEFAULT=debug",
    "env:\n  - name: LOG_LEVEL\n    valueFrom: {configMapKeyRef: {name: x, key: y}}",
    "value: {{ .Values.x.logLevel | default .Values.x.other }}",
    "logLevel: {{ .Values.x.noise }}",
    "environment:\n  - LOG_LEVEL=debug",
    "web: uvicorn app:app --log-config logging.yaml",
    "ENV UVICORN_LOG_CONFIG=/etc/logging.yaml",
    "web: python -m hypercorn main:app --config hypercorn.toml",
    'CMD ["hypercorn", "main:app", "-c", "hypercorn.toml"]',
    "web: hypercorn main:app \\\n  --config hypercorn.toml",
])
def test_each_way_to_set_a_level_that_is_not_accepted_is_refused(text):
    assert refused(text)


@pytest.mark.parametrize("text", [
    "web: python -m uvicorn app:app --log-level info",
    "env:\n  - name: LOG_LEVEL\n    value: info\n  - name: MODE\n    value: debug",
    "logLevel: warning\ndebug: false",
    "# LOG_LEVEL: debug",
    "LOG_LEVEL: info\ntrace: on",
    "logLevel: {{ .Values.x.logLevel | quote }}",
    "web: uvicorn app:app --log-level ${LOG_LEVEL:-info}",
    "web: uvicorn app:app --log-level ${LOG_LEVEL}",
    "web: uvicorn app:app --log-level $LOG_LEVEL --port 8000",
    "args: [--log-level, $(LOG_LEVEL)]",
    "environment:\n  - LOG_LEVEL=info\n  - BAML_LOG_LEVEL=${LOG_LEVEL-warning}",
    "ENV LOG_LEVEL=${UVICORN_LOG_LEVEL:-error}\nENV OTHER=1",
    'value: {{ .Values.x.logLevel | default "info" | quote }}',
    "env:\n  - name: LOG_LEVEL\n    value: {{ .Values.x.logLevel }}",
    "args:\n  - --log-level\n  - Critical",
    "ENV LOG_LEVEL=30",
    "web: uvicorn app:app --log-level info --port ${PORT:-8000}\ndebug: false",
    "web: python -m hypercorn main:app --bind 0.0.0.0:8081\ncheck: python -c pass",
    "web: python -m uvicorn app:app --access-log",
    "web: python -m uvicorn app:app --no-access-log\nworker: python -m hypercorn main:app",
])
def test_an_accepted_level_is_left_alone(text):
    assert refused(text) == []


@pytest.mark.parametrize("text", [
    "web: python -m hypercorn main:app --access-logfile -",
    "web: python -m hypercorn main:app --access-logfile=/dev/stdout",
    "web: hypercorn main:app \\\n  --access-log -",
    'CMD ["hypercorn", "main:app", "--access-logfile", "-"]',
    "args:\n  - --access-logfile\n  - \"-\"",
    "ENV ACCESS_LOGFILE=-",
    "env:\n  - name: HYPERCORN_ACCESSLOG\n    value: \"-\"",
    'accesslog = "-"',
])
def test_hypercorns_access_log_is_refused_with_its_remedy(text):
    (hit,) = refused(text)
    assert hit.endswith(_ACCESS_LOG_REMEDY) and "`hypercorn.access`" in hit


_OWN_CONFIG = "a logging config of its own"


@pytest.mark.parametrize("call, wrong", [
    ("uvicorn.run(app, log_level='debug')", _REFUSED),
    ("uvicorn.run(app, log_level='TRACE')", _REFUSED),
    ("uvicorn.run(app, log_level=logging.DEBUG)", _REFUSED),
    ("uvicorn.Config(app, log_level='debug')", _REFUSED),
    ("uvicorn.run(app, log_level=5)", _REFUSED),
    ("uvicorn.Config(app, log_level=os.getenv('LOG_LEVEL', 'debug'))", _REFUSED),
    ("uvicorn.run(app, log_level=os.environ.get('LOG_LEVEL', 'DEBUG').lower())", _REFUSED),
    ("logging.basicConfig(level=logging.DEBUG)", _REFUSED),
    ("logging.basicConfig(level='DEBUG')", _REFUSED),
    ("logging.basicConfig(level='TRACE')", _REFUSED),
    ("logging.basicConfig(level=5)", _REFUSED),
    ("logging.basicConfig(level=0)", _REFUSED),
    ("logging.basicConfig(level=logging.NOTSET)", _REFUSED),
    ("logging.getLogger().setLevel(logging.DEBUG)", _REFUSED),
    ("logging.getLogger('uvicorn.error').setLevel('DEBUG')", _REFUSED),
    ("log.setLevel(logging.DEBUG)", _REFUSED),
    ("log.setLevel('DEBUG')", _REFUSED),
    ("logging.getLogger().setLevel(LEVEL)", _REFUSED),
    ("logging.getLogger().setLevel(level=LEVEL)", _REFUSED),
    ("logging.getLogger('').setLevel(LEVEL)", _REFUSED),
    ("logging.root.setLevel(LEVEL)", _REFUSED),
    ("logging.getLogger('hypercorn.error').setLevel(LEVEL)", _REFUSED),
    ("logging.basicConfig(level=os.getenv('LOG_LEVEL', 'DEBUG'))", _REFUSED),
    ("uvicorn.run(app, log_config='logging.yaml')", _OWN_CONFIG),
    ("LEVEL = 'debug'; uvicorn.run(app, log_level=LEVEL)", _REFUSED),
    ("LEVEL = 'info'; uvicorn.run(app, log_level=LEVEL)", _REFUSED),
    ("uvicorn.run(app, log_level=os.getenv('LOG_LEVEL', LEVEL))", _REFUSED),
    ("uvicorn.run(app, log_level=os.getenv('NOISE', 'info'))", _REFUSED),
    ("uvicorn.run(app, log_level=os.getenv('LOG_LEVEL', default='debug'))", _REFUSED),
    ("uvicorn.run(app, log_level='de' + 'bug')", _REFUSED),
    ("uvicorn.run(app, **settings)", _REFUSED),
])
def test_a_start_in_code_at_a_level_that_is_not_accepted_is_refused(call, wrong):
    assert _A_START.search(call) and low_starts(call) == [f"line 1: {wrong}"]


@pytest.mark.parametrize("call", [
    "uvicorn.run(app, port=8081)",
    "uvicorn.run(app, log_config=None)",
    "uvicorn.run(app, log_level=None)",
    "uvicorn.run(app, log_level=20)",
    "uvicorn.run(app, log_level=os.getenv('LOG_LEVEL'))",
    "uvicorn.run(app, log_level=os.getenv('LOG_LEVEL', 'info').lower())",
    "logging.basicConfig(level=logging.INFO)",
    "logging.basicConfig(level='Warning')",
    "logging.getLogger().setLevel(logging.WARNING)",
    "logging.getLogger('iagent.audit').setLevel(level)",
    "something.run(app, log_level='debug')",
])
def test_a_start_in_code_at_an_accepted_level_is_left_alone(call):
    assert low_starts(call) == []


def _workload(kind: str, container: dict) -> dict:
    spec = {"template": {"spec": {"containers": [{"name": "c", **container}]}}}
    return {"kind": kind, "metadata": {"name": "w"},
            "spec": {"jobTemplate": {"spec": spec}} if kind == "CronJob" else spec}


@pytest.mark.parametrize("doc", [
    _workload("Deployment", {"command": ["uvicorn", "app:app", "--log-level", "debug"]}),
    _workload("Deployment", {"command": ["uvicorn"], "args": ["app:app", "--log-level", "debug"]}),
    _workload("Deployment", {"env": [{"name": "LOG_LEVEL", "value": "debug"}]}),
    _workload("CronJob", {"env": [{"name": "LOG_LEVEL", "value": "debug"}]}),
    {"kind": "Pod", "metadata": {"name": "w"},
     "spec": {"initContainers": [{"name": "c", "env": [{"name": "LOG_LEVEL", "value": "debug"}]}]}},
    {"kind": "ConfigMap", "metadata": {"name": "w"}, "data": {"LOG_LEVEL": "debug"}},
], ids=["command", "args", "env", "cronjob", "pod-init", "configmap"])
def test_each_place_a_rendered_workload_takes_its_level_from_is_read(doc):
    assert [w for w, _ in rendered_low_levels([doc])] == ["w"]
