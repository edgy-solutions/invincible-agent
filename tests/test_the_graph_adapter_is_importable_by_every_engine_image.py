"""The graph adapter lives in `agent_fleet/utils/` because `Dockerfile.agent` copies that directory
into every engine image (as `/app/utils`) and does not copy another engine's directory."""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

_REPO = Path(__file__).resolve().parents[1]


def test_it_imports_from_a_flattened_utils_copy(tmp_path: Path) -> None:
    shutil.copytree(_REPO / "agent_fleet" / "utils", tmp_path / "utils",
                    ignore=shutil.ignore_patterns("__pycache__"))
    # -I drops PYTHONPATH and the working directory; only the copy is added back.
    code = (
        "import sys; sys.path.insert(0, sys.argv[1]); "
        "import utils.mesh_graph as g; assert g.Neo4jGraph; print(g.__file__); "
        "assert 'agent_fleet' not in sys.modules"
    )
    done = subprocess.run([sys.executable, "-I", "-c", code, str(tmp_path)],
                          cwd=tmp_path, capture_output=True, text=True, timeout=120, check=False)
    assert done.returncode == 0, done.stderr
    assert Path(done.stdout.strip()).parent == tmp_path / "utils"


def test_nothing_is_left_at_the_old_path() -> None:
    assert not (_REPO / "agent_fleet" / "ontology_service" / "mesh_graph.py").exists()
