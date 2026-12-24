"""Tests for denubis-hook-gh-fork-guard/hooks/gh-fork-guard.py."""

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

# Load the module from its file path (no package structure)
_HOOK_PATH = (
    Path(__file__).resolve().parent.parent
    / "plugins"
    / "denubis-hook-gh-fork-guard"
    / "hooks"
    / "gh-fork-guard.py"
)
_PLUGIN_ROOT = _HOOK_PATH.parents[1]
_DISPATCHER_ROOT = _PLUGIN_ROOT.with_name("denubis-hook-pretooluse-dispatcher")
_CODEX_MANIFEST_PATH = _PLUGIN_ROOT / ".codex-plugin" / "plugin.json"
_CODEX_HOOKS_PATH = _PLUGIN_ROOT / "hooks" / "codex-hooks.json"
_CODEX_MARKETPLACE_PATH = _PLUGIN_ROOT.parents[1] / ".agents/plugins/marketplace.json"
_spec = importlib.util.spec_from_file_location("gh_fork_guard", _HOOK_PATH)
assert _spec is not None
assert _spec.loader is not None
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)

repo_is_allowed = _mod.repo_is_allowed


def extract_gh_commands(command: str) -> list[str]:
    """Return the gh commands that the guard reads in a command, as text."""
    return [" ".join(["gh", *words]) for words in _mod.extract_gh_commands(command)]


def check_repo_flag(command: str) -> str | None:
    """Check the options of a single gh command."""
    [words] = _mod.extract_gh_commands(command)
    return _mod.check_repo_flag(words)


def check_api_path(command: str) -> str | None:
    """Check the API path of a single gh command."""
    [words] = _mod.extract_gh_commands(command)
    return _mod.check_api_path(words)


def check_explicit_repo_arg(command: str) -> str | None:
    """Check the repository argument of a single gh command."""
    [words] = _mod.extract_gh_commands(command)
    return _mod.check_explicit_repo_arg(words)


# ---------------------------------------------------------------------------
# repo_is_allowed
# ---------------------------------------------------------------------------
class TestRepoIsAllowed:
    @pytest.fixture(autouse=True)
    def _set_allowed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(_mod, "ALLOWED_REPO", "denubis/denubis-plugins")

    def test_exact_match(self):
        assert repo_is_allowed("denubis/denubis-plugins")

    def test_case_insensitive(self):
        assert repo_is_allowed("Denubis/Denubis-Plugins")

    def test_strips_git_suffix(self):
        assert repo_is_allowed("denubis/denubis-plugins.git")

    def test_strips_https_prefix(self):
        assert repo_is_allowed("https://github.com/denubis/denubis-plugins")

    def test_strips_ssh_prefix(self):
        assert repo_is_allowed("git@github.com:denubis/denubis-plugins")

    def test_strips_quotes(self):
        assert repo_is_allowed("'denubis/denubis-plugins'")
        assert repo_is_allowed('"denubis/denubis-plugins"')

    def test_different_repo_denied(self):
        assert not repo_is_allowed("upstream/other-repo")

    def test_full_url_different_repo(self):
        assert not repo_is_allowed("https://github.com/upstream/other-repo.git")


# ---------------------------------------------------------------------------
# extract_gh_commands
# ---------------------------------------------------------------------------
class TestExtractGhCommands:
    def test_single_gh_command(self):
        assert extract_gh_commands("gh pr list") == ["gh pr list"]

    def test_no_gh_command(self):
        assert extract_gh_commands("git status") == []

    def test_compound_and(self):
        cmds = extract_gh_commands("gh pr list && gh issue view 1")
        assert len(cmds) == 2

    def test_compound_pipe(self):
        cmds = extract_gh_commands("gh pr list | grep foo")
        assert cmds == ["gh pr list"]

    def test_compound_semicolon(self):
        cmds = extract_gh_commands("gh pr list ; gh issue list")
        assert len(cmds) == 2

    def test_mixed_commands(self):
        cmds = extract_gh_commands("git status && gh pr view 1")
        assert cmds == ["gh pr view 1"]


# ---------------------------------------------------------------------------
# check_repo_flag
# ---------------------------------------------------------------------------
class TestCheckRepoFlag:
    @pytest.fixture(autouse=True)
    def _set_allowed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(_mod, "ALLOWED_REPO", "denubis/denubis-plugins")

    def test_repo_flag_with_equals(self):
        assert check_repo_flag("gh pr list --repo=upstream/other") == "upstream/other"

    def test_repo_flag_with_space(self):
        assert check_repo_flag("gh pr list --repo upstream/other") == "upstream/other"

    def test_short_flag(self):
        assert check_repo_flag("gh pr list -R upstream/other") == "upstream/other"

    def test_allowed_repo_passes(self):
        assert check_repo_flag("gh pr list --repo denubis/denubis-plugins") is None

    def test_no_flag(self):
        assert check_repo_flag("gh pr list") is None


# ---------------------------------------------------------------------------
# check_api_path
# ---------------------------------------------------------------------------
class TestCheckApiPath:
    @pytest.fixture(autouse=True)
    def _set_allowed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(_mod, "ALLOWED_REPO", "denubis/denubis-plugins")

    def test_api_path_different_repo(self):
        assert check_api_path("gh api repos/upstream/other/pulls") == "upstream/other"

    def test_api_path_allowed_repo(self):
        assert check_api_path("gh api repos/denubis/denubis-plugins/pulls") is None

    def test_api_path_quoted(self):
        assert (
            check_api_path('gh api "repos/upstream/other/issues"') == "upstream/other"
        )

    def test_no_api_path(self):
        assert check_api_path("gh pr list") is None


# ---------------------------------------------------------------------------
# check_explicit_repo_arg
# ---------------------------------------------------------------------------
class TestCheckExplicitRepoArg:
    @pytest.fixture(autouse=True)
    def _set_allowed(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(_mod, "ALLOWED_REPO", "denubis/denubis-plugins")

    def test_repo_clone_different(self):
        assert (
            check_explicit_repo_arg("gh repo clone upstream/other") == "upstream/other"
        )

    def test_repo_clone_allowed(self):
        assert check_explicit_repo_arg("gh repo clone denubis/denubis-plugins") is None

    def test_repo_view(self):
        assert (
            check_explicit_repo_arg("gh repo view upstream/other") == "upstream/other"
        )

    def test_not_a_repo_subcommand(self):
        assert check_explicit_repo_arg("gh pr list") is None


# ---------------------------------------------------------------------------
# Integration: main() via subprocess
# ---------------------------------------------------------------------------
class TestMainIntegration:
    def _run(
        self,
        input_data: dict,
        *,
        provider: str = "claude",
    ) -> tuple[int, dict | None]:
        environment = os.environ.copy()
        environment.update(
            {
                "PATH": "/usr/bin:/bin",
                "ALLOWED_GH_REPO": "denubis/denubis-plugins",
                "DENUBIS_HOOK_PROVIDER": provider,
            }
        )
        result = subprocess.run(
            [sys.executable, str(_HOOK_PATH)],
            input=json.dumps(input_data).encode(),
            capture_output=True,
            timeout=10,
            env=environment,
        )
        stdout = result.stdout.decode().strip()
        parsed = json.loads(stdout) if stdout else None
        return result.returncode, parsed

    def test_non_bash_tool_passes(self):
        rc, output = self._run({"tool_name": "Read", "tool_input": {}})
        assert rc == 0
        assert output is None

    def test_non_gh_command_passes(self):
        rc, output = self._run(
            {
                "tool_name": "Bash",
                "tool_input": {"command": "git status"},
            }
        )
        assert rc == 0
        assert output is None

    def test_allowed_repo_not_denied(self):
        """Allowed repo should not be denied — may still get advisory context."""
        rc, output = self._run(
            {
                "tool_name": "Bash",
                "tool_input": {"command": "gh pr list --repo denubis/denubis-plugins"},
            }
        )
        assert rc == 0
        if output is not None:
            # Should not be a deny, at most advisory
            assert output["hookSpecificOutput"].get("permissionDecision") != "deny"

    def test_different_repo_denied(self):
        rc, output = self._run(
            {
                "tool_name": "Bash",
                "tool_input": {"command": "gh pr create --repo upstream/other"},
            }
        )
        assert rc == 0
        assert output is not None
        hook_output = output["hookSpecificOutput"]
        assert hook_output["permissionDecision"] == "deny"
        reason = hook_output["permissionDecisionReason"]
        assert isinstance(reason, str) and "upstream/other" in reason
        assert output["systemMessage"] == reason

    def test_api_path_denied(self):
        rc, output = self._run(
            {
                "tool_name": "Bash",
                "tool_input": {"command": "gh api repos/upstream/other/pulls"},
            }
        )
        assert rc == 0
        assert output is not None
        hook_output = output["hookSpecificOutput"]
        assert hook_output["permissionDecision"] == "deny"
        reason = hook_output["permissionDecisionReason"]
        assert isinstance(reason, str) and "upstream/other" in reason
        assert output["systemMessage"] == reason

    def test_codex_deny_omits_unsupported_system_message(self):
        rc, output = self._run(
            {
                "tool_name": "Bash",
                "tool_input": {"command": "gh pr create --repo upstream/other"},
            },
            provider="codex",
        )

        assert rc == 0
        assert output is not None
        assert output["hookSpecificOutput"]["permissionDecision"] == "deny"
        assert "systemMessage" not in output

    def test_repo_subcommand_advisory(self):
        """gh pr list without --repo gets advisory context."""
        rc, output = self._run(
            {
                "tool_name": "Bash",
                "tool_input": {"command": "gh pr list"},
            }
        )
        assert rc == 0
        assert output is not None
        assert "additionalContext" in output["hookSpecificOutput"]

    def test_bad_json_exits_cleanly(self):
        result = subprocess.run(
            [sys.executable, str(_HOOK_PATH)],
            input=b"not json",
            capture_output=True,
            timeout=10,
            env={
                "PATH": "/usr/bin:/bin",
                "ALLOWED_GH_REPO": "denubis/denubis-plugins",
            },
        )
        assert result.returncode == 0
        assert result.stdout.decode().strip() == ""


def _refused(command: str) -> str | None:
    """Return the hook's reason for refusing a command, or None if it may run."""
    result = subprocess.run(
        [sys.executable, str(_HOOK_PATH)],
        input=json.dumps({"tool_name": "Bash", "tool_input": {"command": command}}),
        capture_output=True,
        text=True,
        timeout=10,
        env={"PATH": "/usr/bin:/bin", "ALLOWED_GH_REPO": "mine/plugins"},
        check=True,
    )
    if not result.stdout:
        return None
    return json.loads(result.stdout)["hookSpecificOutput"].get(
        "permissionDecisionReason"
    )


class TestRepositoryAmongOptions:
    """The guard finds the repository wherever gh itself would read it."""

    COMMANDS = (
        # gh api: the path may follow any option, attached or separate.
        "gh api -X POST repos/OWNER/NAME/issues",
        "gh api -XPOST repos/OWNER/NAME/issues",
        "gh api --method=POST repos/OWNER/NAME/issues",
        "gh api -f body=hello -F draft=false repos/OWNER/NAME/issues",
        "gh api -ffox=1 repos/OWNER/NAME/issues",
        "gh api -ffoX repos/OWNER/NAME/issues",
        "gh api --silent -iX DELETE repos/OWNER/NAME/issues/1/lock",
        "gh api -H 'Accept: application/json' -X PATCH 'repos/OWNER/NAME/issues/1'",
        "gh api --jq '.[] | .title' repos/OWNER/NAME/issues",
        "gh api \\\n  -X POST \\\n  repos/OWNER/NAME/issues",
        "gh api -X POST /repos/OWNER/NAME/issues",
        "gh api -X POST https://api.github.com/repos/OWNER/NAME/issues",
        "gh api repos/OWNER/NAME?per_page=1",
        # GH_REPO, alone or among other variables.
        "GH_REPO=OWNER/NAME gh pr list",
        "GH_REPO='OWNER/NAME' GH_PAGER=cat gh issue create --title x",
        "GH_REPO=github.com/OWNER/NAME gh pr merge 1",
        "GH_PAGER=cat gh api -X POST repos/OWNER/NAME/issues",
        # --repo, in each spelling gh accepts.
        "gh pr merge 1 -ROWNER/NAME",
        "gh pr merge 1 -R=OWNER/NAME",
        "gh pr merge 1 --repo 'https://github.com/OWNER/NAME'",
        # A pull request or issue URL chooses the repository, whatever --repo says.
        "gh pr view https://github.com/OWNER/NAME/pull/1",
        "gh pr merge --squash https://github.com/OWNER/NAME/pull/1",
        "gh pr review --comment https://github.com/OWNER/NAME/pull/1 --body hi",
        "gh issue comment https://github.com/OWNER/NAME/issues/1 --body hi",
        # gh repo, with a hyphenated verb or with options first.
        "gh repo set-default OWNER/NAME",
        "gh repo delete --yes OWNER/NAME",
        "gh repo edit --description 'one/two' OWNER/NAME",
        # A gh on a later line, or in a substitution.
        "cd /tmp\ngh api -X POST repos/OWNER/NAME/issues",
        "url=$(gh pr create --repo OWNER/NAME)",
        "true && gh pr list 2>&1 --repo OWNER/NAME",
        # An option after a body that a here-document supplies.
        'gh pr create --body "$(cat <<\'EOF\'\n"It\'s"; so\nEOF\n)" -R OWNER/NAME',
        "gh api --input - repos/OWNER/NAME/issues <<EOF\n{}\nEOF",
        # A redirection before the repository, below a comment with an apostrophe.
        "true # it's a comment\ngh repo view 2>&1 OWNER/NAME",
        # Joined short options, in a substitution inside quotes that holds more quotes.
        'drafts="$(gh pr list -dR OWNER/NAME --json url -q \'.[] | .url + " open"\')"',
        # An option before the subcommand.
        "gh -R mine/plugins pr view https://github.com/OWNER/NAME/pull/1",
        # A template's value, on the line before a quote that never closes.
        "gh repo view --template '{{.name}}' OWNER/NAME\necho \"unclosed",
    )

    @pytest.mark.parametrize("command", COMMANDS)
    def test_another_repository_is_refused(self, command: str) -> None:
        reason = _refused(command.replace("OWNER/NAME", "other/x"))
        assert reason is not None
        assert "other/x" in reason

    @pytest.mark.parametrize("command", COMMANDS)
    def test_the_allowed_repository_is_not_refused(self, command: str) -> None:
        assert _refused(command.replace("OWNER/NAME", "mine/plugins")) is None

    @pytest.mark.parametrize(
        "command",
        [
            "gh issue create --title 'use --repo other/x'",
            "gh pr comment 1 --body https://github.com/other/x/pull/1",
            "gh pr comment 1 --body 'see https://github.com/other/x/pull/1'",
            "gh api --input repos/other/x.json repos/mine/plugins/issues",
            "gh api -f body='repos/other/x' repos/mine/plugins/issues",
            "gh secret set NAME --repos other/x",
            "gh repo clone plugins ../other/x",
            "GH_REPO= gh pr list",
            "cat > notes.md <<'EOF'\ngh pr list --repo other/x\nEOF\ngh pr list",
            "git commit -m 'example; gh pr list --repo other/x'",
            "bash -c 'true; gh pr create --repo other/x'",
            # The shell runs nothing on a line whose quote never closes.
            "gh pr create --title \"it's --repo other/x",
        ],
    )
    def test_text_that_chooses_no_repository_is_not_refused(self, command: str) -> None:
        assert _refused(command) is None

    def test_a_long_hostile_command_is_read_quickly(self) -> None:
        before = os.times()
        assert _refused("echo '; A=" + ">&>" * 20_000 + "'") is None
        assert os.times().children_user - before.children_user < 1


class TestOutputContract:
    """Every emitted hookSpecificOutput must carry hookEventName."""

    def test_deny_carries_hook_event_name(self):
        result = _mod.deny("nope")
        assert result["hookSpecificOutput"]["hookEventName"] == "PreToolUse"

    def test_advisory_context_carries_hook_event_name(self):
        payload = json.dumps(
            {"tool_name": "Bash", "tool_input": {"command": "gh issue list"}}
        ).encode()
        result = subprocess.run(
            [sys.executable, str(_HOOK_PATH)],
            input=payload,
            capture_output=True,
            timeout=10,
            env={
                "PATH": "/usr/bin:/bin",
                "ALLOWED_GH_REPO": "denubis/denubis-plugins",
            },
        )
        assert result.returncode == 0
        out = json.loads(result.stdout.decode())
        assert out["hookSpecificOutput"]["hookEventName"] == "PreToolUse"


def test_codex_plugin_routes_bash_to_shared_guard() -> None:
    manifest = json.loads(_CODEX_MANIFEST_PATH.read_text(encoding="utf-8"))
    hooks = json.loads(_CODEX_HOOKS_PATH.read_text(encoding="utf-8"))

    assert manifest["name"] == "denubis-hook-gh-fork-guard"
    assert _PLUGIN_ROOT / manifest["hooks"] == _CODEX_HOOKS_PATH
    command = hooks["hooks"]["PreToolUse"][0]["hooks"][0]["command"]
    assert hooks["hooks"]["PreToolUse"][0]["matcher"] == "Bash"
    result = subprocess.run(
        ["/bin/sh", "-c", command],
        env={
            **os.environ,
            "PLUGIN_ROOT": str(_PLUGIN_ROOT),
            "ALLOWED_GH_REPO": "denubis/denubis-plugins",
        },
        input=json.dumps(
            {
                "tool_name": "Bash",
                "tool_input": {"command": "gh issue list --repo upstream/project"},
            }
        ),
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    output = json.loads(result.stdout)
    assert "systemMessage" not in output
    assert output["hookSpecificOutput"]["permissionDecision"] == "deny"
    assert (
        "upstream/project" in output["hookSpecificOutput"]["permissionDecisionReason"]
    )


def test_claude_guard_denies_in_a_project_limited_to_an_older_python(
    tmp_path: Path,
) -> None:
    """The dispatcher's own launcher runs the guard, and the project stays as it was."""
    marketplaces = tmp_path / "marketplaces"
    shutil.copytree(_PLUGIN_ROOT, marketplaces / "market/plugins" / _PLUGIN_ROOT.name)
    settings = tmp_path / "settings.json"
    settings.write_text(
        json.dumps({"enabledPlugins": {f"{_PLUGIN_ROOT.name}@market": True}}),
        encoding="utf-8",
    )
    project = tmp_path / "project"
    project.mkdir()
    (project / "pyproject.toml").write_text(
        '[project]\nname = "older"\nversion = "0"\nrequires-python = "==3.12.*"\n',
        encoding="utf-8",
    )
    hooks = json.loads((_DISPATCHER_ROOT / "hooks/hooks.json").read_text("utf-8"))
    result = subprocess.run(
        ["/bin/sh", "-c", hooks["hooks"]["PreToolUse"][0]["hooks"][0]["command"]],
        cwd=project,
        env={
            **os.environ,
            "ALLOWED_GH_REPO": "denubis/denubis-plugins",
            "CLAUDE_PLUGIN_ROOT": str(_DISPATCHER_ROOT),
            "DISPATCHER_CACHE_FILE": str(tmp_path / "cache"),
            "DISPATCHER_DROP_DIR": str(tmp_path / "drop"),
            "DISPATCHER_MARKETPLACE_DIR": str(marketplaces),
            "DISPATCHER_SETTINGS_FILE": str(settings),
        },
        input=json.dumps(
            {
                "tool_name": "Bash",
                "tool_input": {"command": "gh issue list --repo upstream/project"},
            }
        ),
        text=True,
        capture_output=True,
        check=False,
        timeout=180,
    )
    assert result.returncode == 0, result.stderr
    assert '"permissionDecision": "deny"' in result.stdout, result
    assert [path.name for path in project.iterdir()] == ["pyproject.toml"]


def test_codex_marketplace_exposes_gh_fork_guard() -> None:
    marketplace = json.loads(_CODEX_MARKETPLACE_PATH.read_text(encoding="utf-8"))
    entries = {entry["name"]: entry for entry in marketplace["plugins"]}

    assert entries["denubis-hook-gh-fork-guard"]["source"] == {
        "source": "local",
        "path": "./plugins/denubis-hook-gh-fork-guard",
    }
