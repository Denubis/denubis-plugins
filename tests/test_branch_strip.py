"""How `branch-strip.sh`, the pane-strip helper that tmux runs, launches its Python.

tmux starts the script in the folder of the session that draws the strip, so that
folder's `.venv` and the machine's `python3` are within reach. The launch must use
neither: "Hook launcher contract" in `docs/architecture/constraints.md`. Each test
copies the script beside a stub `branch-bg.py` whose strip is the version that ran it.
"""

import os
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "plugins" / "denubis-hook-branch-bg" / "hooks" / "branch-strip.sh"
FLOOR = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
    "requires-python"
].removeprefix(">=")
OLDER = "3.12"
STUB = """\
import sys

print("{}.{}".format(*sys.version_info[:2]))
print("#000000")
"""


@pytest.fixture
def strip_script(tmp_path: Path) -> Path:
    hooks = tmp_path / "plugin" / "hooks"
    hooks.mkdir(parents=True)
    (hooks / "branch-bg.py").write_text(STUB, encoding="utf-8")
    return Path(shutil.copy(SCRIPT, hooks))


@pytest.fixture
def project_with_older_python(tmp_path: Path) -> Path:
    if shutil.which("uv") is None:
        pytest.skip("uv is not on PATH")
    project = tmp_path / "project"
    project.mkdir()
    made = subprocess.run(
        ["uv", "venv", "--no-python-downloads", "--python", OLDER, project / ".venv"],
        capture_output=True,
        text=True,
        check=False,
    )
    if made.returncode != 0:
        pytest.skip(f"no Python {OLDER} is installed for uv to find")
    return project


def _strip(script: Path, cwd: Path, **environment: str) -> str:
    """What the script prints for a pane, with a cache of its own.

    `uv run pytest` names its own environment in `VIRTUAL_ENV`, which uv prefers to the
    folder's `.venv`. The tmux server has no such variable, so the script gets none.
    """
    bash = shutil.which("bash")
    assert bash is not None
    inherited = {k: v for k, v in os.environ.items() if k != "VIRTUAL_ENV"}
    done = subprocess.run(
        [bash, script, cwd, "title"],
        cwd=cwd,
        env={**inherited, "XDG_RUNTIME_DIR": str(cwd), **environment},
        capture_output=True,
        text=True,
        check=True,
        timeout=60,
    )
    return done.stdout.strip()


def test_the_strip_ignores_an_older_python_in_the_folder(
    strip_script: Path, project_with_older_python: Path
) -> None:
    ran = _strip(strip_script, project_with_older_python)

    assert tuple(map(int, ran.split("."))) >= tuple(map(int, FLOOR.split(".")))


def test_without_uv_the_strip_says_so_and_runs_no_other_python(
    strip_script: Path, tmp_path: Path
) -> None:
    tools = tmp_path / "bin"
    tools.mkdir()
    for name in (
        *("cat", "cut", "date", "dirname", "head", "id", "md5sum", "mkdir", "mv"),
        *("python3", "sed", "stat"),
    ):
        found = shutil.which(name)
        assert found is not None, f"{name} is not installed"
        (tools / name).symlink_to(found)

    assert (
        _strip(strip_script, tmp_path, PATH=str(tools))
        == "branch-bg: uv is not on tmux's PATH"
    )
