"""The global hook installer must merge, not overwrite, and must repair itself.

The Codex relay belongs in `~/.codex/hooks.json` rather than in each project, because
a project-local hook only wakes the monitor in directories somebody set up in advance,
which leaves a Codex started in a fresh directory unsupervised exactly when nobody was
thinking about supervision.

That makes the installer's failure modes machine-wide rather than project-wide. It
edits a file it does not own, holding hooks it did not write, and the relay it installs
names an absolute path. So these properties are checked here: a foreign hook survives,
a second run adds nothing, a relay left pointing at a path that no longer exists is
corrected rather than skipped, a command line that does not ask for an installation
changes nothing, and a copy that will be deleted is not installed from.

Every run is a separate process whose HOME is a throwaway folder.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

_PLUGIN = Path("plugins/denubis-external-agents")
_INSTALLER = _PLUGIN / "skills/supervising-codex/hooks/install-codex-hooks.py"
_SUPERVISOR = _PLUGIN / "scripts/codex_supervisor.py"
_ROOT = Path(__file__).resolve().parents[1]

_FOREIGN = "/opt/somebody-elses/notify.sh Codex"
_EVENTS = (
    "SessionStart",
    "UserPromptSubmit",
    "PermissionRequest",
    "PostToolUse",
    "Stop",
)


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """A throwaway HOME already carrying somebody else's Stop hook."""
    home = tmp_path / "home"
    _hooks_file(home).parent.mkdir(parents=True)
    _hooks_file(home).write_text(
        json.dumps(
            {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": _FOREIGN}]}]}}
        )
    )
    return home


@pytest.fixture
def clone(tmp_path: Path) -> Path:
    """A clone of the repository, as far as the installer looks at one."""
    clone = tmp_path / "clone"
    for name in (_INSTALLER, _SUPERVISOR):
        (clone / name).parent.mkdir(parents=True)
        shutil.copy2(_ROOT / name, clone / name)
    (clone / ".git").mkdir()
    return clone


def _install(
    clone: Path, home: Path, *arguments: str
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(clone / _INSTALLER), *arguments],
        env={"HOME": str(home)},
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )


def _hooks_file(home: Path) -> Path:
    return home / ".codex" / "hooks.json"


def _files(home: Path) -> dict[str, str]:
    return {
        str(path.relative_to(home)): path.read_text()
        for path in home.rglob("*")
        if path.is_file()
    }


def _commands(home: Path) -> list[str]:
    document = json.loads(_hooks_file(home).read_text())
    return [
        hook["command"]
        for entries in document["hooks"].values()
        for group in entries
        for hook in group["hooks"]
    ]


def test_a_hook_it_did_not_write_survives(clone: Path, home: Path) -> None:
    """It edits a file it does not own, so destroying a stranger's hook is the risk."""
    run = _install(clone, home)

    assert run.returncode == 0, run.stderr
    assert _FOREIGN in _commands(home), (
        "the installer dropped a pre-existing hook it did not write; it merges into "
        "a machine-level file that other tools also configure"
    )


def test_every_relayed_event_is_wired(clone: Path, home: Path) -> None:
    run = _install(clone, home)

    assert run.returncode == 0, run.stderr
    document = json.loads(_hooks_file(home).read_text())
    for event in _EVENTS:
        wired = [
            hook
            for group in document["hooks"][event]
            for hook in group["hooks"]
            if str(clone / _SUPERVISOR) in hook["command"]
        ]
        assert len(wired) == 1, (
            f"{event} carries {len(wired)} relays, expected exactly 1"
        )


def test_running_it_twice_changes_nothing(clone: Path, home: Path) -> None:
    """Re-running after an upgrade must not stack duplicate relays."""
    _install(clone, home)
    once = sorted(_commands(home))
    run = _install(clone, home)

    assert run.returncode == 0, run.stderr
    assert sorted(_commands(home)) == once, "a second run altered the hook set"


def test_a_relay_left_pointing_at_a_moved_script_is_repaired(
    clone: Path, home: Path
) -> None:
    """Presence is not correctness, and this is the difference between them."""
    _install(clone, home)
    path = _hooks_file(home)
    path.write_text(path.read_text().replace(str(clone), "/gone"))
    assert [c for c in _commands(home) if "/gone/" in c], "no relay was moved"

    run = _install(clone, home)

    assert run.returncode == 0, run.stderr
    assert not [c for c in _commands(home) if "/gone/" in c], (
        "a relay pointing at a script that no longer exists was left in place; "
        "the installer checked whether a relay was present rather than correct"
    )


@pytest.mark.parametrize(
    ("argument", "status", "says"),
    [
        ("--help", 0, "backup"),
        ("--dry-run", 2, "--dry-run"),
        ("now", 2, "now"),
    ],
)
def test_a_command_line_that_asks_for_no_installation_changes_nothing(
    clone: Path, home: Path, argument: str, status: int, says: str
) -> None:
    before = _files(home)
    run = _install(clone, home, argument)

    assert _files(home) == before, f"{argument} changed the home folder"
    assert run.returncode == status, run.stderr
    assert says in run.stdout + run.stderr


@pytest.mark.parametrize("copy", ["linked worktree", "plugin cache"])
def test_a_copy_that_will_be_deleted_is_not_installed_from(
    clone: Path, home: Path, copy: str
) -> None:
    """The hooks name the copy's folder, so they break when it goes."""
    (clone / ".git").rmdir()
    if copy == "linked worktree":
        (clone / ".git").write_text("gitdir: /repository/.git/worktrees/topic\n")
    before = _files(home)

    run = _install(clone, home)

    assert _files(home) == before, f"hooks now name a {copy}"
    assert run.returncode == 1, run.stderr
    assert str(clone) in run.stderr
    assert "marketplaces/denubis-plugins" in run.stderr, "it does not say what to run"
