"""Behavioral contract for the always-on instruction budget alarm."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from script_loader import load_script

if TYPE_CHECKING:
    from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parents[1]
HOOK_PATH = (
    REPO_ROOT
    / "plugins"
    / "denubis-hook-instruction-budget"
    / "hooks"
    / "instruction-budget.py"
)
PLUGIN_ROOT = HOOK_PATH.parents[1]

# Codex accepts TOML 1.1, whose inline tables may span lines. Python 3.14's tomllib
# reads TOML 1.0 and rejects the whole file, so the hook reads the settings itself.
# The keys inside the table share names with the top-level settings.
TOML_1_1_TABLE = """
[profiles.fast]
features = {
  web_search = true,
}
developer_instructions = "Not a top-level setting."
project_doc_max_bytes = 10
project_doc_fallback_filenames = ["CLAUDE.md"]
"""
DEVELOPER_SOURCE = "codex/config.toml#developer_instructions"


@pytest.fixture
def hook_module() -> ModuleType:
    return load_script("instruction_budget", HOOK_PATH)


def _write_lines(path: Path, count: int, *, width: int = 1) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(("x" * width + "\n") * count, encoding="utf-8")


def test_claude_measures_global_and_project_as_one_budget(
    hook_module: ModuleType,
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    project = tmp_path / "project"
    _write_lines(home / ".claude" / "CLAUDE.md", 100)
    _write_lines(project / "CLAUDE.md", 101)

    report = hook_module.inspect_instruction_budget(
        provider="claude",
        cwd=project,
        home=home,
        project_root=project,
    )

    assert report.total_lines == 201
    assert report.total_bytes == 402
    assert [source.path for source in report.sources] == [
        home / ".claude" / "CLAUDE.md",
        project / "CLAUDE.md",
    ]
    assert report.over_line_limit is True
    assert report.over_byte_limit is False
    assert report.within_limits is False


def test_byte_limit_is_independent_of_line_limit(
    hook_module: ModuleType,
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    project = tmp_path / "project"
    source = home / ".claude" / "CLAUDE.md"
    source.parent.mkdir(parents=True)
    source.write_text("x" * 32_769, encoding="utf-8")

    report = hook_module.inspect_instruction_budget(
        provider="claude",
        cwd=project,
        home=home,
        project_root=project,
    )

    assert report.total_lines == 1
    assert report.total_bytes == 32_769
    assert report.over_line_limit is False
    assert report.over_byte_limit is True
    assert report.within_limits is False


def test_claude_counts_unscoped_rules_but_not_path_scoped_rules(
    hook_module: ModuleType,
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    project = tmp_path / "project"
    _write_lines(home / ".claude" / "CLAUDE.md", 190)
    _write_lines(home / ".claude" / "rules" / "always.md", 11)
    scoped_rule = project / ".claude" / "rules" / "python.md"
    scoped_rule.parent.mkdir(parents=True)
    scoped_rule.write_text(
        "---\npaths:\n  - '**/*.py'\n---\n" + ("ignored\n" * 100),
        encoding="utf-8",
    )

    report = hook_module.inspect_instruction_budget(
        provider="claude",
        cwd=project,
        home=home,
        project_root=project,
    )

    assert report.total_lines == 201
    assert [source.path.name for source in report.sources] == [
        "CLAUDE.md",
        "always.md",
    ]
    assert report.over_line_limit is True


def test_claude_counts_recursive_import_content(
    hook_module: ModuleType,
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    project = tmp_path / "project"
    global_instructions = home / ".claude" / "CLAUDE.md"
    global_instructions.parent.mkdir(parents=True)
    global_instructions.write_text("@shared.md\n", encoding="utf-8")
    _write_lines(global_instructions.with_name("shared.md"), 200)

    report = hook_module.inspect_instruction_budget(
        provider="claude",
        cwd=project,
        home=home,
        project_root=project,
    )

    assert report.total_lines == 201
    assert [source.path.name for source in report.sources] == [
        "CLAUDE.md",
        "shared.md",
    ]
    assert report.over_line_limit is True


@pytest.mark.parametrize(
    ("content", "imported"),
    [
        pytest.param(
            b"```\n@one.md\n```\n@two.md\n",
            ["home/.claude/two.md"],
            id="backtick-fence",
        ),
        pytest.param(
            b"  ~~~text\n@one.md\n  ~~~\n@two.md\n",
            ["home/.claude/two.md"],
            id="indented-tilde-fence",
        ),
        pytest.param(
            b"Not `@one.md` but @two.md\n",
            ["home/.claude/two.md"],
            id="inline-code",
        ),
        pytest.param(
            b"Read @one.md, then (see @two.md).\n",
            ["home/.claude/one.md", "home/.claude/two.md"],
            id="trailing-punctuation",
        ),
        pytest.param(b"@~/notes.md\n", ["home/notes.md"], id="home-relative"),
        pytest.param(b"@{root}/shared.md\n", ["shared.md"], id="absolute"),
        pytest.param(b"\xff\n@one.md\n", [], id="not-utf-8"),
    ],
)
def test_claude_import_reference_rules(
    hook_module: ModuleType,
    tmp_path: Path,
    content: bytes,
    imported: list[str],
) -> None:
    home = tmp_path / "home"
    project = tmp_path / "project"
    global_instructions = home / ".claude" / "CLAUDE.md"
    for path in (
        global_instructions.with_name("one.md"),
        global_instructions.with_name("two.md"),
        home / "notes.md",
        tmp_path / "shared.md",
    ):
        _write_lines(path, 1)
    global_instructions.write_bytes(content.replace(b"{root}", os.fsencode(tmp_path)))

    report = hook_module.inspect_instruction_budget(
        provider="claude",
        cwd=project,
        home=home,
        project_root=project,
    )

    assert [source.path for source in report.sources] == [
        global_instructions,
        *(tmp_path / name for name in imported),
    ]


def _claude_project_files(
    hook_module: ModuleType, home: Path, project_root: Path, cwd: Path
) -> list[str]:
    report = hook_module.inspect_instruction_budget(
        provider="claude", cwd=cwd, home=home, project_root=project_root
    )
    return [
        source.path.relative_to(project_root).as_posix()
        for source in report.sources
        if source.scope == "project"
    ]


def test_claude_reads_every_agents_file_when_no_claude_file_exists(
    hook_module: ModuleType, tmp_path: Path
) -> None:
    home = tmp_path / "home"
    package = tmp_path / "project" / "package"
    _write_lines(home / ".claude" / "CLAUDE.md", 1)
    _write_lines(home / ".claude" / "AGENTS.md", 1)
    _write_lines(tmp_path / "project" / "AGENTS.md", 1)
    _write_lines(tmp_path / "project" / ".claude" / "AGENTS.md", 1)
    _write_lines(package / "AGENTS.md", 1)
    _write_lines(package / "AGENTS.override.md", 1)
    _write_lines(package / "AGENTS.local.md", 1)

    assert _claude_project_files(hook_module, home, tmp_path / "project", package) == [
        "AGENTS.md",
        ".claude/AGENTS.md",
        "package/AGENTS.md",
    ]


@pytest.mark.parametrize(
    "claude_file", ["CLAUDE.md", ".claude/CLAUDE.md", "CLAUDE.local.md"]
)
def test_a_claude_file_above_hides_every_agents_file_from_claude(
    hook_module: ModuleType, tmp_path: Path, claude_file: str
) -> None:
    project = tmp_path / "project"
    _write_lines(project / claude_file, 1)
    _write_lines(project / "AGENTS.md", 1)
    _write_lines(project / "package" / "AGENTS.md", 1)

    assert _claude_project_files(
        hook_module, tmp_path / "home", project, project / "package"
    ) == [claude_file]


def test_the_users_own_claude_file_does_not_hide_a_projects_agents_file(
    hook_module: ModuleType, tmp_path: Path
) -> None:
    """The home directory is above the project, so its CLAUDE.md is on the path."""
    project = tmp_path / "project"
    _write_lines(tmp_path / ".claude" / "CLAUDE.md", 1)
    _write_lines(project / "AGENTS.md", 1)

    assert _claude_project_files(hook_module, tmp_path, tmp_path, project) == [
        "project/AGENTS.md"
    ]


def test_claude_expands_imports_in_an_agents_file(
    hook_module: ModuleType, tmp_path: Path
) -> None:
    project = tmp_path / "project"
    project.mkdir()
    (project / "AGENTS.md").write_text("@rules.md\n", encoding="utf-8")
    _write_lines(project / "rules.md", 3)

    assert _claude_project_files(hook_module, tmp_path / "home", project, project) == [
        "AGENTS.md",
        "rules.md",
    ]


def test_codex_global_load_does_not_consume_project_truncation_budget(
    hook_module: ModuleType,
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    project = tmp_path / "project"
    global_source = home / ".codex" / "AGENTS.md"
    project_source = project / "AGENTS.md"
    global_source.parent.mkdir(parents=True)
    project.mkdir()
    global_source.write_text("g" * 16_904, encoding="utf-8")
    project_source.write_text("p" * 26_302, encoding="utf-8")

    report = hook_module.inspect_instruction_budget(
        provider="codex",
        cwd=project,
        home=home,
        project_root=project,
    )

    assert report.total_bytes == 43_206
    assert report.project_bytes == 26_302
    assert report.over_byte_limit is True
    assert report.project_truncated is False


def test_codex_honors_configured_fallback_and_project_limit(
    hook_module: ModuleType,
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    config_root = home / ".codex"
    project = tmp_path / "project"
    config_root.mkdir(parents=True)
    config_root.joinpath("config.toml").write_text(
        "project_doc_max_bytes = 40000\n"
        'project_doc_fallback_filenames = ["CLAUDE.md"]\n',
        encoding="utf-8",
    )
    _write_lines(project / "CLAUDE.md", 20)

    report = hook_module.inspect_instruction_budget(
        provider="codex",
        cwd=project,
        home=home,
        project_root=project,
        config_root=config_root,
    )

    assert report.project_limit == 40_000
    assert [source.path for source in report.sources] == [project / "CLAUDE.md"]


def test_codex_reports_actual_project_chain_truncation_separately(
    hook_module: ModuleType,
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    project = tmp_path / "project"
    package = project / "package"
    _write_lines(project / "AGENTS.md", 100, width=199)
    _write_lines(package / "AGENTS.md", 100, width=129)

    report = hook_module.inspect_instruction_budget(
        provider="codex",
        cwd=package,
        home=home,
        project_root=project,
    )

    assert report.project_bytes == 33_000
    assert report.project_limit == 32_768
    assert report.project_truncated is True


def test_codex_truncation_warns_even_when_combined_policy_is_within_limits(
    hook_module: ModuleType,
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    project = tmp_path / "project"
    _write_lines(project / "AGENTS.md", 51)

    report = hook_module.inspect_instruction_budget(
        provider="codex",
        cwd=project,
        home=home,
        project_root=project,
        project_limit=100,
    )
    output = hook_module.warning_output(report)

    assert report.within_limits is True
    assert report.project_truncated is True
    assert output is not None
    assert set(output) == {"systemMessage"}
    assert "configured 100-byte loader limit" in output["systemMessage"]


def test_over_budget_hook_emits_user_warning_without_model_context(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    project = tmp_path / "project"
    _write_lines(home / ".claude" / "CLAUDE.md", 201)
    project.mkdir()
    environment = os.environ.copy()
    environment["HOME"] = str(home)

    result = subprocess.run(
        [sys.executable, str(HOOK_PATH), "--provider", "claude"],
        input=json.dumps({"hook_event_name": "SessionStart", "cwd": str(project)}),
        cwd=project,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    output = json.loads(result.stdout)
    assert set(output) == {"systemMessage"}
    assert "201 lines" in output["systemMessage"]
    assert "200 lines" in output["systemMessage"]
    assert "32,768 bytes" in output["systemMessage"]


def test_within_budget_report_is_positive_and_hook_stays_silent(
    hook_module: ModuleType,
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    project = tmp_path / "project"
    _write_lines(home / ".codex" / "AGENTS.md", 20)
    _write_lines(project / "AGENTS.md", 30)

    report = hook_module.inspect_instruction_budget(
        provider="codex",
        cwd=project,
        home=home,
        project_root=project,
    )

    assert report.total_lines == 50
    assert report.total_bytes == 100
    assert report.within_limits is True
    assert hook_module.warning_output(report) is None


@pytest.mark.parametrize(
    ("provider", "manifest_directory", "root_variable"),
    [
        ("claude", ".claude-plugin", "CLAUDE_PLUGIN_ROOT"),
        ("codex", ".codex-plugin", "PLUGIN_ROOT"),
    ],
)
def test_provider_manifests_run_the_shared_alarm_only_at_startup(
    provider: str,
    manifest_directory: str,
    root_variable: str,
    tmp_path: Path,
) -> None:
    manifest = json.loads(
        (PLUGIN_ROOT / manifest_directory / "plugin.json").read_text(encoding="utf-8")
    )
    hooks_path = PLUGIN_ROOT / manifest["hooks"]
    hooks = json.loads(hooks_path.read_text(encoding="utf-8"))["hooks"]

    assert set(hooks) == {"SessionStart"}
    assert len(hooks["SessionStart"]) == 1
    registration = hooks["SessionStart"][0]
    assert registration["matcher"] == "startup"
    assert len(registration["hooks"]) == 1
    command = registration["hooks"][0]["command"]
    project = tmp_path / "project"
    config_root = tmp_path / "config"
    config_root.mkdir()
    filename = "AGENTS.md" if provider == "codex" else "CLAUDE.md"
    _write_lines(project / filename, 201)
    environment = {
        **os.environ,
        root_variable: str(PLUGIN_ROOT),
        "CLAUDE_CONFIG_DIR": str(config_root),
        "CODEX_HOME": str(config_root),
    }
    result = subprocess.run(
        ["/bin/sh", "-c", command],
        cwd=project,
        env=environment,
        input=json.dumps({"hook_event_name": "SessionStart", "cwd": str(project)}),
        text=True,
        capture_output=True,
        check=False,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    output = json.loads(result.stdout)
    assert set(output) == {"systemMessage"}
    assert (
        f"Always-on {provider} instruction budget exceeded" in output["systemMessage"]
    )
    assert "201 lines" in output["systemMessage"]


def test_codex_developer_instructions_counted_in_total_budget(
    hook_module: ModuleType,
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    config_root = home / ".codex"
    project = tmp_path / "project"
    config_root.mkdir(parents=True)
    dev_text = "".join(f"rule {i}\n" for i in range(30))
    config_root.joinpath("config.toml").write_text(
        f'developer_instructions = """\n{dev_text}"""\n',
        encoding="utf-8",
    )
    _write_lines(config_root / "AGENTS.md", 20)
    _write_lines(project / "AGENTS.md", 40)

    report = hook_module.inspect_instruction_budget(
        provider="codex",
        cwd=project,
        home=home,
        project_root=project,
        config_root=config_root,
    )

    dev_bytes = len(dev_text.encode("utf-8"))
    assert report.total_lines == 90
    assert report.total_bytes == dev_bytes + 40 + 80
    assert report.within_limits is True
    dev_sources = [
        source
        for source in report.sources
        if source.path == config_root / "config.toml#developer_instructions"
    ]
    assert len(dev_sources) == 1
    assert dev_sources[0].scope == "global"
    assert dev_sources[0].lines == 30
    assert dev_sources[0].bytes == dev_bytes


def test_codex_developer_instructions_triggers_over_budget_line_warning(
    hook_module: ModuleType,
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    config_root = home / ".codex"
    project = tmp_path / "project"
    config_root.mkdir(parents=True)
    dev_text = "d\n" * 100
    config_root.joinpath("config.toml").write_text(
        f'developer_instructions = """\n{dev_text}"""\n',
        encoding="utf-8",
    )
    _write_lines(config_root / "AGENTS.md", 50)
    _write_lines(project / "AGENTS.md", 51)

    report = hook_module.inspect_instruction_budget(
        provider="codex",
        cwd=project,
        home=home,
        project_root=project,
        config_root=config_root,
    )
    output = hook_module.warning_output(report)

    assert report.total_lines == 201
    assert report.over_line_limit is True
    assert output is not None
    assert set(output) == {"systemMessage"}
    assert "201 lines" in output["systemMessage"]
    assert "config.toml#developer_instructions" in output["systemMessage"]


def test_codex_developer_instructions_triggers_over_budget_byte_warning(
    hook_module: ModuleType,
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    config_root = home / ".codex"
    project = tmp_path / "project"
    config_root.mkdir(parents=True)
    dev_text = "d" * 15_000
    config_root.joinpath("config.toml").write_text(
        f'developer_instructions = "{dev_text}"\n',
        encoding="utf-8",
    )
    (config_root / "AGENTS.md").write_text("g" * 10_000, encoding="utf-8")
    project.mkdir()
    (project / "AGENTS.md").write_text("p" * 10_000, encoding="utf-8")

    report = hook_module.inspect_instruction_budget(
        provider="codex",
        cwd=project,
        home=home,
        project_root=project,
        config_root=config_root,
    )
    output = hook_module.warning_output(report)

    assert report.total_bytes == 35_000
    assert report.over_byte_limit is True
    assert output is not None
    assert set(output) == {"systemMessage"}
    assert "35,000 bytes" in output["systemMessage"]
    assert "config.toml#developer_instructions" in output["systemMessage"]


def test_codex_developer_instructions_does_not_consume_project_truncation_budget(
    hook_module: ModuleType,
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    config_root = home / ".codex"
    project = tmp_path / "project"
    config_root.mkdir(parents=True)
    config_root.joinpath("config.toml").write_text(
        f'developer_instructions = "{"d" * 20_000}"\n',
        encoding="utf-8",
    )
    project.mkdir()
    (project / "AGENTS.md").write_text("p" * 20_000, encoding="utf-8")

    report = hook_module.inspect_instruction_budget(
        provider="codex",
        cwd=project,
        home=home,
        project_root=project,
        config_root=config_root,
    )

    assert report.total_bytes == 40_000
    assert report.project_bytes == 20_000
    assert report.over_byte_limit is True
    assert report.project_truncated is False


@pytest.mark.parametrize(
    "config_content",
    [
        None,
        "project_doc_max_bytes = 32768\n",
        'developer_instructions = ""\n',
        'developer_instructions = """\n   \n\t\n"""\n',
    ],
)
def test_codex_absent_empty_or_whitespace_developer_instructions_adds_no_source(
    hook_module: ModuleType,
    tmp_path: Path,
    config_content: str | None,
) -> None:
    home = tmp_path / "home"
    config_root = home / ".codex"
    project = tmp_path / "project"
    project.mkdir()
    if config_content is not None:
        config_root.mkdir(parents=True)
        config_root.joinpath("config.toml").write_text(config_content, encoding="utf-8")

    report = hook_module.inspect_instruction_budget(
        provider="codex",
        cwd=project,
        home=home,
        project_root=project,
        config_root=config_root,
    )

    assert report.sources == ()
    assert report.total_lines == 0
    assert report.total_bytes == 0
    assert report.within_limits is True
    assert hook_module.warning_output(report) is None


def test_codex_fallback_parser_reads_multiline_developer_instructions(
    hook_module: ModuleType,
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    config_root = home / ".codex"
    project = tmp_path / "project"
    config_root.mkdir(parents=True)
    project.mkdir()
    dev_text = "# Heading\nUse uv run --frozen.\n"
    config_text = (
        f'developer_instructions = """\n{dev_text}"""\n'
        "project_doc_max_bytes = 40000\n"
        f"{TOML_1_1_TABLE}"
    )
    with pytest.raises(tomllib.TOMLDecodeError):
        tomllib.loads(config_text)
    config_root.joinpath("config.toml").write_text(config_text, encoding="utf-8")

    report = hook_module.inspect_instruction_budget(
        provider="codex",
        cwd=project,
        home=home,
        project_root=project,
        config_root=config_root,
    )

    assert report.project_limit == 40_000
    assert report.total_lines == 2
    assert report.total_bytes == len(dev_text.encode("utf-8"))
    assert [source.path for source in report.sources] == [
        config_root / "config.toml#developer_instructions"
    ]


def test_codex_malformed_toml_falls_back_cleanly_for_basic_developer_instructions(
    hook_module: ModuleType,
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    config_root = home / ".codex"
    project = tmp_path / "project"
    config_root.mkdir(parents=True)
    project.mkdir()
    config_root.joinpath("config.toml").write_text(
        'developer_instructions = "Use # headings\\nSecond line"\nnot valid toml ===\n',
        encoding="utf-8",
    )

    report = hook_module.inspect_instruction_budget(
        provider="codex",
        cwd=project,
        home=home,
        project_root=project,
        config_root=config_root,
    )

    assert report.total_lines == 2
    assert report.total_bytes == len(b"Use # headings\nSecond line")
    assert [source.path for source in report.sources] == [
        config_root / "config.toml#developer_instructions"
    ]


@pytest.mark.parametrize(
    ("top_level", "project_limit", "measured"),
    [
        pytest.param(
            "project_doc_max_bytes = 40000\n",
            40_000,
            {},
            id="stops-at-first-table",
        ),
        pytest.param(
            "developer_instructions = 'Match \\d+ in C:\\new' # note\n",
            32_768,
            {DEVELOPER_SOURCE: (1, len(b"Match \\d+ in C:\\new"))},
            id="literal-string",
        ),
        pytest.param(
            "developer_instructions = '''\nMatch \\d+.\nIn C:\\new.\n'''\n",
            32_768,
            {DEVELOPER_SOURCE: (2, len(b"Match \\d+.\nIn C:\\new.\n"))},
            id="multi-line-literal-string",
        ),
        pytest.param(
            'project_doc_fallback_filenames = ["TEAM.md", "CLAUDE.md"] # note\n',
            32_768,
            {"project/CLAUDE.md": (20, 40)},
            id="fallback-filenames",
        ),
        pytest.param(
            'developer_instructions = """\n'
            "project_doc_max_bytes = 10\n"
            "[heading]\n"
            '"""\n'
            "project_doc_max_bytes = 40000\n",
            40_000,
            {DEVELOPER_SOURCE: (2, len(b"project_doc_max_bytes = 10\n[heading]\n"))},
            id="key-like-lines-inside-multi-line-string",
        ),
    ],
)
def test_codex_toml_1_1_config_is_measured(
    hook_module: ModuleType,
    tmp_path: Path,
    top_level: str,
    project_limit: int,
    measured: dict[str, tuple[int, int]],
) -> None:
    config_root = tmp_path / "codex"
    project = tmp_path / "project"
    config_root.mkdir()
    config_root.joinpath("config.toml").write_text(
        top_level + TOML_1_1_TABLE,
        encoding="utf-8",
    )
    _write_lines(project / "CLAUDE.md", 20)

    report = hook_module.inspect_instruction_budget(
        provider="codex",
        cwd=project,
        home=tmp_path / "home",
        project_root=project,
        config_root=config_root,
    )

    assert {
        str(source.path.relative_to(tmp_path)): (source.lines, source.bytes)
        for source in report.sources
    } == measured
    assert report.project_limit == project_limit


def test_codex_cli_exits_cleanly_when_developer_instructions_empty_or_absent(
    tmp_path: Path,
) -> None:
    home = tmp_path / "home"
    config_root = home / ".codex"
    project = tmp_path / "project"
    config_root.mkdir(parents=True)
    project.mkdir()
    config_root.joinpath("config.toml").write_text(
        'developer_instructions = "   \\n"\n',
        encoding="utf-8",
    )
    environment = {
        **os.environ,
        "HOME": str(home),
        "CODEX_HOME": str(config_root),
    }

    result = subprocess.run(
        [sys.executable, str(HOOK_PATH), "--provider", "codex"],
        input=json.dumps({"hook_event_name": "SessionStart", "cwd": str(project)}),
        cwd=project,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )

    assert result.returncode == 0, result.stderr
    assert result.stdout == ""
