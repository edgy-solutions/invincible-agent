"""No launch file starts a service at `debug` or `trace`.

A service starts at the log level its launch files give it: the chart (values, templates and files),
the Procfiles, the Dockerfiles, the compose files, and the `uvicorn.run` calls in our own code. This
seal reads each of them, and the rendered chart, and holds the level above `debug` for every service.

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
_LOW = r"(?:debug|trace)"

# A log level's name in any spelling (`--log-level`, `LOG_LEVEL`, `UVICORN_LOG_LEVEL`, `logLevel`), then
# only the marks and words that can stand between a name and its value, then a low level.
_NAMED = re.compile(
    r"log[-_]?level"
    r"(?:[\s\"'=:,\[\]{}()|\\-]|\bvalue\b|\bdefault\b)*"
    rf"\b{_LOW}\b", re.IGNORECASE)
# A logging config file can set any level, so no launch file may name one.
_CONFIG = re.compile(r"--log-config\b|\bUVICORN_LOG_CONFIG\b")


def _uncommented(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if not line.lstrip().startswith("#"))


def low_levels(text: str) -> list[str]:
    """Each place in a launch file that sets a low level, or names a logging config file."""
    text = _uncommented(text)
    return [m.group(0) for rule in (_NAMED, _CONFIG) for m in rule.finditer(text)]


def launch_files(repo: Path = _REPO) -> list[Path]:
    fleet = repo / "agent_fleet"
    helm = [p for p in (repo / "helm").rglob("*")
            if p.is_file() and p.suffix in {".yaml", ".yml", ".tpl", ".py", ".sh", ".json"}]
    return sorted({*helm, *repo.glob("Procfile*"), *fleet.glob("*/Procfile*"),
                   *repo.glob("Dockerfile*"), *fleet.glob("*/Dockerfile*"),
                   *(repo / ".github" / "docker").glob("*"),
                   *repo.glob("docker-compose*.yml"), *(repo / "examples").glob("docker-compose*.yml"),
                   *(repo / "examples").glob(".env*")})


def low_starts(source: str) -> list[int]:
    """The lines of our code that start uvicorn at a low level, or with a logging config of their own."""
    out = []
    for call in (n for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Call)):
        if not (isinstance(call.func, ast.Attribute) and call.func.attr in {"run", "Config"}
                and isinstance(call.func.value, ast.Name) and call.func.value.id == "uvicorn"):
            continue
        for kw in call.keywords:
            said = ast.unparse(kw.value)
            low = re.search(rf"\b{_LOW}\b", said, re.IGNORECASE) or (said.isdigit() and int(said) <= 10)
            if (kw.arg == "log_config" and said != "None") or (kw.arg == "log_level" and low):
                out.append(call.lineno)
    return out


def our_code() -> list[Path]:
    return sorted(p for root in ("agent_fleet", "src") for p in (_REPO / root).rglob("*.py")
                  if not {".venv", "__pycache__", "tests"} & set(p.parts))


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
            out += [(doc["metadata"]["name"], hit) for text in (said, *settings) for hit in low_levels(text)]
        if doc.get("kind") == "ConfigMap":
            out += [(doc["metadata"]["name"], hit) for k, v in (doc.get("data") or {}).items()
                    for hit in low_levels(f"{k}: {v}")]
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
            "helm/invincible-agent/templates/projector.yaml"} <= names
    found = {str(p.relative_to(_REPO)): hits for p in files
             if (hits := low_levels(p.read_text(encoding="utf-8")))}
    assert found == {}


def test_no_service_of_ours_starts_its_server_at_a_low_level():
    starts = [p for p in our_code() if "uvicorn.run(" in p.read_text(encoding="utf-8")]
    assert len(starts) >= 5                                         # control: the starts are found
    assert {str(p.relative_to(_REPO)): lines for p in starts
            if (lines := low_starts(p.read_text(encoding="utf-8")))} == {}


@pytest.mark.skipif(shutil.which("helm") is None, reason="helm not installed")
@pytest.mark.parametrize("values", [(), ("values-sandbox.yaml",)])
def test_the_rendered_chart_starts_nothing_at_a_low_level(values):
    extra = [a for v in values for a in ("-f", str(_CHART / v))]
    docs = _render(*extra)
    assert sum(d.get("kind") in {"Deployment", "StatefulSet"} for d in docs) > 10      # control
    assert rendered_low_levels(docs) == []
    # Control: the same render with one level lowered is seen.
    lowered = rendered_low_levels(_render(*extra, "--set", "electric.logLevel=debug"))
    assert [w for w, _ in lowered] and {hit for _, hit in lowered} == {"LOG_LEVEL=debug"}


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
    "environment:\n  - LOG_LEVEL=debug",
    "web: uvicorn app:app --log-config logging.yaml",
    "ENV UVICORN_LOG_CONFIG=/etc/logging.yaml",
])
def test_each_way_to_set_a_low_level_is_found(text):
    assert low_levels(text)


@pytest.mark.parametrize("text", [
    "web: python -m uvicorn app:app --log-level info",
    "env:\n  - name: LOG_LEVEL\n    value: info\n  - name: MODE\n    value: debug",
    "logLevel: warning\ndebug: false",
    "# LOG_LEVEL: debug",
    "LOG_LEVEL: info\ntrace: on",
    "logLevel: {{ .Values.x.logLevel | quote }}",
])
def test_a_level_that_is_not_low_is_left_alone(text):
    assert low_levels(text) == []


@pytest.mark.parametrize("source, found", [
    ("uvicorn.run(app, log_level='debug')", True),
    ("uvicorn.run(app, log_level='TRACE')", True),
    ("uvicorn.run(app, log_level=logging.DEBUG)", True),
    ("uvicorn.run(app, log_level=5)", True),
    ("uvicorn.Config(app, log_level=os.getenv('LOG_LEVEL', 'debug'))", True),
    ("uvicorn.run(app, log_config='logging.yaml')", True),
    ("uvicorn.run(app, log_config=None)", False),
    ("uvicorn.run(app, log_level=20)", False),
    ("uvicorn.run(app, log_level=os.getenv('LOG_LEVEL', 'info').lower())", False),
    ("uvicorn.run(app, port=8081)", False),
])
def test_a_start_in_code_is_judged_by_its_level(source, found):
    assert bool(low_starts(source)) is found
