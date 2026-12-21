"""Tests for instructions/build_instructions.py compiler and budget gate."""

from __future__ import annotations

import dataclasses
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from types import ModuleType

ROOT = Path(__file__).resolve().parents[1]
SCRIPT_PATH = ROOT / "instructions" / "build_instructions.py"


def _load_module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("build_instructions", SCRIPT_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _write_sources(
    source_dir: Path,
    *,
    shared_core: str = "# Shared Core\n\nCore rule 1.\n",
    claude: str = "## Claude Overlay\n\nClaude rule.\n",
    codex: str = "## Codex Overlay\n\nCodex rule.\n",
    gemini: str = "## Gemini Overlay\n\nGemini rule.\n",
) -> Path:
    overlays = source_dir / "overlays"
    overlays.mkdir(parents=True, exist_ok=True)
    (source_dir / "shared-core.md").write_text(shared_core, encoding="utf-8")
    (overlays / "claude.md").write_text(claude, encoding="utf-8")
    (overlays / "codex.md").write_text(codex, encoding="utf-8")
    (overlays / "gemini.md").write_text(gemini, encoding="utf-8")
    return source_dir


def _make_lines(count: int, prefix: str = "line") -> str:
    return "\n".join(f"{prefix} {i}" for i in range(1, count + 1)) + "\n"


def _make_exact_byte_overlay(core_text: str, target_bytes: int) -> str:
    """Build a single-line overlay so joined core + overlay == target_bytes."""
    core_clean = core_text.replace("\r\n", "\n").strip("\n")
    # Joined format: f"{core_clean}\n\n{overlay}\n"
    overhead = len(f"{core_clean}\n\n\n".encode())
    payload_bytes = target_bytes - overhead
    assert payload_bytes > 0
    return ("x" * payload_bytes) + "\n"


def _run_cli(args: list[str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT_PATH), *args],
        capture_output=True,
        text=True,
    )


def test_compile_joins_targets_and_splits_codex_delimiter(tmp_path: Path) -> None:
    mod = _load_module()
    src = _write_sources(
        tmp_path / "src",
        shared_core="# Core\n\nRule A.\n",
        claude="## Claude\n\nClaude detail.\n",
        codex=(
            "## Codex Dev\n\nDev detail.\n"
            "<!-- AGENTS.md -->\n"
            "## Codex Agents\n\nAgents detail.\n"
        ),
        gemini="## Gemini\n\nGemini detail.\n",
    )

    compiled = mod.load_and_compile(src)

    assert compiled.claude == "# Core\n\nRule A.\n\n## Claude\n\nClaude detail.\n"
    assert (
        compiled.codex_developer_instructions
        == "# Core\n\nRule A.\n\n## Codex Dev\n\nDev detail.\n"
    )
    assert compiled.codex_agents == "## Codex Agents\n\nAgents detail.\n"
    assert compiled.gemini == "# Core\n\nRule A.\n\n## Gemini\n\nGemini detail.\n"


def test_compile_codex_without_delimiter_leaves_agents_empty(tmp_path: Path) -> None:
    mod = _load_module()
    src = _write_sources(
        tmp_path / "src",
        shared_core="# Core\n",
        codex="## Codex Only Dev\n",
    )

    compiled = mod.load_and_compile(src)

    assert compiled.codex_developer_instructions == "# Core\n\n## Codex Only Dev\n"
    assert compiled.codex_agents == ""


def test_check_passes_at_exact_line_and_byte_boundaries(tmp_path: Path) -> None:
    # 80 core lines; Claude & Gemini: 80 + 1 blank + 39 = 120 lines.
    # Codex: 80 + 1 blank + 29 dev = 110 lines, + 10 in AGENTS.md = 120 combined.
    core_80 = _make_lines(80, "core")
    src_lines = _write_sources(
        tmp_path / "src-lines",
        shared_core=core_80,
        claude=_make_lines(39, "claude"),
        codex=_make_lines(29, "cdev") + "<!-- AGENTS.md -->\n" + _make_lines(10, "cag"),
        gemini=_make_lines(39, "gemini"),
    )

    res_lines = _run_cli(["--source-dir", str(src_lines), "--check"])
    assert res_lines.returncode == 0, res_lines.stderr
    assert "shared-core.md" in res_lines.stdout
    assert "80" in res_lines.stdout
    assert "120" in res_lines.stdout

    # Exact 12,288-byte boundary for Claude, Codex combined, and Gemini.
    short_core = "# Core\n"
    exact_12k_overlay = _make_exact_byte_overlay(short_core, 12_288)
    # Codex split: dev = 10,000 bytes, AGENTS.md = 2,288 bytes -> 12,288 combined.
    codex_dev_overlay = _make_exact_byte_overlay(short_core, 10_000)
    codex_agents_part = ("a" * 2_287) + "\n"
    src_bytes = _write_sources(
        tmp_path / "src-bytes",
        shared_core=short_core,
        claude=exact_12k_overlay,
        codex=f"{codex_dev_overlay}<!-- AGENTS.md -->\n{codex_agents_part}",
        gemini=exact_12k_overlay,
    )

    res_bytes = _run_cli(["--source-dir", str(src_bytes), "--check"])
    assert res_bytes.returncode == 0, res_bytes.stderr
    assert "12288" in res_bytes.stdout


def test_check_fails_when_core_exceeds_80_lines(tmp_path: Path) -> None:
    core_81 = _make_lines(81, "core")
    src = _write_sources(tmp_path / "src", shared_core=core_81)
    res = _run_cli(["--source-dir", str(src), "--check"])

    assert res.returncode != 0
    assert "shared-core.md" in res.stderr
    assert "81 lines" in res.stderr
    assert f"{len(core_81.encode('utf-8'))} bytes" in res.stderr


@pytest.mark.parametrize(
    ("target_key", "expected_name"),
    [
        ("claude", "CLAUDE.md"),
        ("gemini", "GEMINI.md"),
    ],
)
def test_check_fails_on_121_lines_for_claude_and_gemini(
    tmp_path: Path,
    target_key: str,
    expected_name: str,
) -> None:
    kwargs: dict[str, Any] = {"shared_core": _make_lines(80, "core")}
    # 80 + 1 blank + 40 = 121 lines
    kwargs[target_key] = _make_lines(40, target_key)
    src = _write_sources(tmp_path / "src", **kwargs)

    res = _run_cli(["--source-dir", str(src), "--check"])

    assert res.returncode != 0
    assert expected_name in res.stderr
    assert "121 lines" in res.stderr
    assert "bytes)" in res.stderr


def test_check_fails_on_121_combined_lines_for_codex(tmp_path: Path) -> None:
    # 80 + 1 blank + 29 dev = 110 lines, plus 11 in AGENTS.md = 121 combined
    src = _write_sources(
        tmp_path / "src",
        shared_core=_make_lines(80, "core"),
        codex=_make_lines(29, "cdev") + "<!-- AGENTS.md -->\n" + _make_lines(11, "cag"),
    )

    res = _run_cli(["--source-dir", str(src), "--check"])

    assert res.returncode != 0
    assert "codex" in res.stderr.lower()
    assert "121 lines" in res.stderr
    assert "bytes)" in res.stderr


@pytest.mark.parametrize(
    ("target_key", "expected_name"),
    [
        ("claude", "CLAUDE.md"),
        ("gemini", "GEMINI.md"),
    ],
)
def test_check_fails_on_12289_bytes_for_claude_and_gemini(
    tmp_path: Path,
    target_key: str,
    expected_name: str,
) -> None:
    short_core = "# Core\n"
    kwargs: dict[str, Any] = {
        "shared_core": short_core,
        target_key: _make_exact_byte_overlay(short_core, 12_289),
    }
    src = _write_sources(tmp_path / "src", **kwargs)

    res = _run_cli(["--source-dir", str(src), "--check"])

    assert res.returncode != 0
    assert expected_name in res.stderr
    assert "12289 bytes" in res.stderr
    assert "lines)" in res.stderr


def test_check_fails_on_12289_combined_bytes_for_codex(tmp_path: Path) -> None:
    short_core = "# Core\n"
    codex_dev_overlay = _make_exact_byte_overlay(short_core, 10_000)
    codex_agents_part = ("a" * 2_288) + "\n"  # 2,289 bytes -> 12,289 combined
    src = _write_sources(
        tmp_path / "src",
        shared_core=short_core,
        codex=f"{codex_dev_overlay}<!-- AGENTS.md -->\n{codex_agents_part}",
    )

    res = _run_cli(["--source-dir", str(src), "--check"])

    assert res.returncode != 0
    assert "codex" in res.stderr.lower()
    assert "12289 bytes" in res.stderr
    assert "lines)" in res.stderr


@pytest.mark.parametrize(
    "bad_codex_text",
    [
        "Query question_history before asking the user.\n",
        "Run cc-search-chats before asking any question.\n",
        "Perform the Terra pre-ask check first.\n",
    ],
)
def test_check_rejects_withdrawn_terra_pre_ask_in_codex(
    tmp_path: Path,
    bad_codex_text: str,
) -> None:
    src = _write_sources(tmp_path / "src", codex=bad_codex_text)
    res = _run_cli(["--source-dir", str(src), "--check"])

    assert res.returncode != 0
    combined_out = res.stdout + res.stderr
    assert "codex" in combined_out.lower()
    assert "withdrawn_terra_pre_ask" in combined_out


@pytest.mark.parametrize(
    "bad_codex_text",
    [
        "Always be concise in your answers.\n",
        "Keep responses brief and to the point.\n",
        "Default to brief replies.\n",
    ],
)
def test_check_rejects_legacy_brevity_pressure_in_codex(
    tmp_path: Path,
    bad_codex_text: str,
) -> None:
    src = _write_sources(tmp_path / "src", codex=bad_codex_text)
    res = _run_cli(["--source-dir", str(src), "--check"])

    assert res.returncode != 0
    combined_out = res.stdout + res.stderr
    assert "codex" in combined_out.lower()
    assert "legacy_brevity_pressure" in combined_out


@pytest.mark.parametrize(
    "allowed_codex_text",
    [
        "Zero brevity pressure: report complete verification evidence.\n",
        "Do not be concise when reporting verification evidence.\n",
        "Never keep responses brief.\n",
        "Commit subjects should be concise.\n",
    ],
)
def test_check_allows_anti_brevity_and_non_reply_prose_in_codex(
    tmp_path: Path,
    allowed_codex_text: str,
) -> None:
    src = _write_sources(tmp_path / "src", codex=allowed_codex_text)
    res = _run_cli(["--source-dir", str(src), "--check"])
    assert res.returncode == 0, res.stderr


def test_check_rejects_inline_context7_block_in_gemini(tmp_path: Path) -> None:
    src = _write_sources(
        tmp_path / "src",
        gemini="<!-- context7 -->\nUse Context7 MCP.\n<!-- context7 -->\n",
    )
    res = _run_cli(["--source-dir", str(src), "--check"])

    assert res.returncode != 0
    combined_out = res.stdout + res.stderr
    assert "GEMINI.md" in combined_out
    assert "inline_context7_block" in combined_out


def test_out_writes_all_four_compiled_files(tmp_path: Path) -> None:
    src = _write_sources(
        tmp_path / "src",
        shared_core="# Core\n",
        claude="## Claude\n",
        codex="## Dev\n<!-- AGENTS.md -->\n## Agents\n",
        gemini="## Gemini\n",
    )
    out_dir = tmp_path / "out"

    res = _run_cli(["--source-dir", str(src), "--out", str(out_dir)])

    assert res.returncode == 0, res.stderr
    assert (out_dir / "CLAUDE.md").read_text(encoding="utf-8") == (
        "# Core\n\n## Claude\n"
    )
    assert (out_dir / "codex-developer-instructions.md").read_text(
        encoding="utf-8"
    ) == "# Core\n\n## Dev\n"
    assert (out_dir / "AGENTS.md").read_text(encoding="utf-8") == "## Agents\n"
    assert (out_dir / "GEMINI.md").read_text(encoding="utf-8") == (
        "# Core\n\n## Gemini\n"
    )


def test_out_refuses_to_write_when_validation_fails(tmp_path: Path) -> None:
    src = _write_sources(tmp_path / "src", shared_core=_make_lines(81, "core"))
    out_dir = tmp_path / "out"

    res = _run_cli(["--source-dir", str(src), "--out", str(out_dir)])

    assert res.returncode != 0
    assert "shared-core.md" in res.stderr
    assert "81 lines" in res.stderr
    assert "bytes)" in res.stderr
    assert not out_dir.exists()


def test_install_refuses_to_write_when_validation_fails(tmp_path: Path) -> None:
    src = _write_sources(tmp_path / "src", shared_core=_make_lines(81, "core"))
    home_dir = tmp_path / "home"
    home_dir.mkdir()

    res = _run_cli(["--source-dir", str(src), "--home", str(home_dir), "--install"])

    assert res.returncode != 0
    assert "shared-core.md" in (res.stdout + res.stderr)
    assert not (home_dir / ".claude").exists()
    assert not (home_dir / ".codex").exists()
    assert not (home_dir / ".gemini").exists()


def test_diff_detects_drift_and_returns_zero_when_synced(tmp_path: Path) -> None:
    src = _write_sources(
        tmp_path / "src",
        shared_core="# Core\n",
        claude="## Claude\n",
        codex="## Dev\n<!-- AGENTS.md -->\n## Agents\n",
        gemini="## Gemini\n",
    )
    home_dir = tmp_path / "home"
    home_dir.mkdir()

    # Initially drifted (missing live files)
    diff_before = _run_cli(
        ["--source-dir", str(src), "--home", str(home_dir), "--diff"]
    )
    assert diff_before.returncode != 0
    assert "@@" in diff_before.stdout
    assert "CLAUDE.md" in diff_before.stdout
    assert "GEMINI.md" in diff_before.stdout

    # After install, diff must exit 0
    install_res = _run_cli(
        ["--source-dir", str(src), "--home", str(home_dir), "--install"]
    )
    assert install_res.returncode == 0, install_res.stderr

    diff_after = _run_cli(["--source-dir", str(src), "--home", str(home_dir), "--diff"])
    assert diff_after.returncode == 0, diff_after.stdout + diff_after.stderr
    assert diff_after.stdout.strip() == ""


def test_install_preserves_config_toml_comments_tables_and_creates_backup(
    tmp_path: Path,
) -> None:
    src = _write_sources(
        tmp_path / "src",
        shared_core="# Shared Core\n\nStay contained.\n",
        claude="## Claude\n",
        codex="## Codex Dev\n<!-- AGENTS.md -->\n## Codex Agents\n",
        gemini="## Gemini\n",
    )
    home_dir = tmp_path / "home"
    codex_dir = home_dir / ".codex"
    codex_dir.mkdir(parents=True)

    original_toml = (
        "# Top-level user comment\n"
        'model = "gpt-6.2-astra"\n'
        'approval_policy = "on-request"\n'
        "\n"
        "[mcp_servers.context7]\n"
        'command = "npx" # keep inline comment\n'
        'args = ["-y", "@upstash/context7-mcp"]\n'
        "\n"
        "[profiles.fast]\n"
        'model = "gpt-6.2-sol"\n'
    )
    config_path = codex_dir / "config.toml"
    config_path.write_text(original_toml, encoding="utf-8")

    res = _run_cli(["--source-dir", str(src), "--home", str(home_dir), "--install"])
    assert res.returncode == 0, res.stderr

    # Backup created with exact original content
    backups = list(codex_dir.glob("config.toml.bak.*"))
    assert len(backups) == 1
    assert backups[0].read_text(encoding="utf-8") == original_toml

    # Updated config.toml preserves comments, tables, arrays, and unrelated keys
    updated_text = config_path.read_text(encoding="utf-8")
    assert "# Top-level user comment" in updated_text
    assert "# keep inline comment" in updated_text
    assert 'developer_instructions = """' in updated_text

    parsed = tomllib.loads(updated_text)
    assert parsed["model"] == "gpt-6.2-astra"
    assert parsed["approval_policy"] == "on-request"
    assert parsed["mcp_servers"] == {
        "context7": {"command": "npx", "args": ["-y", "@upstash/context7-mcp"]}
    }
    assert parsed["profiles"] == {"fast": {"model": "gpt-6.2-sol"}}
    assert parsed["developer_instructions"] == (
        "# Shared Core\n\nStay contained.\n\n## Codex Dev\n"
    )

    # Other targets installed cleanly
    assert (home_dir / ".claude" / "CLAUDE.md").read_text(encoding="utf-8") == (
        "# Shared Core\n\nStay contained.\n\n## Claude\n"
    )
    assert (home_dir / ".codex" / "AGENTS.md").read_text(encoding="utf-8") == (
        "## Codex Agents\n"
    )
    assert (home_dir / ".gemini" / "GEMINI.md").read_text(encoding="utf-8") == (
        "# Shared Core\n\nStay contained.\n\n## Gemini\n"
    )


def test_install_and_diff_round_trip_with_triple_quotes_and_backslashes(
    tmp_path: Path,
) -> None:
    tricky_core = (
        "# Shared Core\n\n"
        'Literal triple quotes: """quoted block"""\n'
        r"Windows path C:\Users\brian\repo and escape \n sequence."
        "\n"
    )
    tricky_codex = '## Codex\n\nPreserve """ and \\\\ verbatim.\n'
    src = _write_sources(
        tmp_path / "src",
        shared_core=tricky_core,
        codex=tricky_codex,
    )
    home_dir = tmp_path / "home"
    home_dir.mkdir()

    install_res = _run_cli(
        ["--source-dir", str(src), "--home", str(home_dir), "--install"]
    )
    assert install_res.returncode == 0, install_res.stderr

    parsed = tomllib.loads(
        (home_dir / ".codex" / "config.toml").read_text(encoding="utf-8")
    )
    assert parsed["developer_instructions"] == (f"{tricky_core}\n{tricky_codex}")

    diff_res = _run_cli(["--source-dir", str(src), "--home", str(home_dir), "--diff"])
    assert diff_res.returncode == 0, diff_res.stdout + diff_res.stderr
    assert diff_res.stdout.strip() == ""


def test_install_aborts_without_replacing_config_on_round_trip_failure(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mod = _load_module()
    src = _write_sources(tmp_path / "src")
    home_dir = tmp_path / "home"
    codex_dir = home_dir / ".codex"
    codex_dir.mkdir(parents=True)

    original_toml = 'model = "gpt-6.2-astra"\n[profiles.keep]\nmodel = "gpt-6.2-sol"\n'
    config_path = codex_dir / "config.toml"
    config_path.write_text(original_toml, encoding="utf-8")

    compiled = mod.load_and_compile(src)

    # Simulate tomlkit.dumps preserving developer_instructions but dropping other keys
    only_dev = mod.tomlkit.document()
    only_dev["developer_instructions"] = mod.tomlkit.string(
        compiled.codex_developer_instructions,
        multiline=True,
    )
    dropped_toml = mod.tomlkit.dumps(only_dev)
    monkeypatch.setattr(mod.tomlkit, "dumps", lambda _doc: dropped_toml)

    with pytest.raises(ValueError, match="unrelated"):
        mod.install_targets(compiled, home_dir)

    assert config_path.read_text(encoding="utf-8") == original_toml


def test_install_aborts_on_invalid_toml_round_trip(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mod = _load_module()
    src = _write_sources(tmp_path / "src")
    home_dir = tmp_path / "home"
    codex_dir = home_dir / ".codex"
    codex_dir.mkdir(parents=True)

    original_toml = 'model = "gpt-6.2-astra"\n'
    config_path = codex_dir / "config.toml"
    config_path.write_text(original_toml, encoding="utf-8")

    monkeypatch.setattr(
        mod.tomlkit,
        "dumps",
        lambda _doc: "not valid = = toml [[[",
    )

    compiled = mod.load_and_compile(src)
    with pytest.raises(ValueError, match="TOML"):
        mod.install_targets(compiled, home_dir)

    assert config_path.read_text(encoding="utf-8") == original_toml


def test_install_emits_exact_config_text(tmp_path: Path) -> None:
    src = _write_sources(
        tmp_path / "src",
        shared_core="# Core\n",
        codex='Keep """ and \\n verbatim.\n',
    )
    home_dir = tmp_path / "home"
    config_path = home_dir / ".codex" / "config.toml"
    config_path.parent.mkdir(parents=True)
    config_path.write_text(
        "# user comment\n"
        'model = "gpt-6.2-astra"\n'
        'developer_instructions = "old" # same line\n'
        "project_doc_fallback_filenames = [\n"
        "  # read first\n"
        '  "GEMINI.md", # second choice\n'
        "]\n"
        "\n"
        "[profiles.fast]\n"
        'model = "gpt-6.2-sol"\n',
        encoding="utf-8",
    )

    res = _run_cli(["--source-dir", str(src), "--home", str(home_dir), "--install"])

    assert res.returncode == 0, res.stderr
    assert config_path.read_bytes() == (
        b"# user comment\n"
        b'model = "gpt-6.2-astra"\n'
        b'developer_instructions = """# Core\n'
        b"\n"
        b'Keep ""\\" and \\\\n verbatim.\n'
        b'""" # same line\n'
        b"project_doc_fallback_filenames = [\n"
        b"  # read first\n"
        b'  "GEMINI.md", # second choice\n'
        b'  "CLAUDE.md",\n'
        b"]\n"
        b"\n"
        b"[profiles.fast]\n"
        b'model = "gpt-6.2-sol"\n'
    )


@pytest.mark.parametrize(
    ("fallbacks", "updated_fallbacks"),
    [
        pytest.param(
            '["""a\r\nb"""]',
            '["""a\r\nb""", "CLAUDE.md"]',
            id="required-name-missing",
        ),
        pytest.param(
            '["""a\r\nb""", "CLAUDE.md"]',
            '["""a\r\nb""", "CLAUDE.md"]',
            id="required-name-present",
        ),
    ],
)
def test_config_update_accepts_crlf_inside_fallback_entry(
    fallbacks: str,
    updated_fallbacks: str,
) -> None:
    mod = _load_module()

    updated = mod.update_codex_config_toml(
        f"project_doc_fallback_filenames = {fallbacks}\n",
        "test",
    )

    assert updated == (
        f"project_doc_fallback_filenames = {updated_fallbacks}\n"
        'developer_instructions = """test"""\n'
    )


@pytest.mark.parametrize(
    ("original_toml", "message"),
    [
        pytest.param(
            'project_doc_fallback_filenames = "CLAUDE.md"\n',
            "ERROR: Existing config.toml project_doc_fallback_filenames "
            "must be a list of strings\n",
            id="fallbacks-not-a-list",
        ),
        pytest.param(
            'project_doc_fallback_filenames = ["CLAUDE.md", 1]\n',
            "ERROR: Existing config.toml project_doc_fallback_filenames "
            "must be a list of strings\n",
            id="fallback-entry-not-a-string",
        ),
        pytest.param(
            "model = = 1\n",
            "ERROR: Existing config.toml is invalid TOML: ",
            id="invalid-toml",
        ),
    ],
)
def test_install_rejects_unusable_existing_config(
    tmp_path: Path,
    original_toml: str,
    message: str,
) -> None:
    src = _write_sources(tmp_path / "src")
    home_dir = tmp_path / "home"
    config_path = home_dir / ".codex" / "config.toml"
    config_path.parent.mkdir(parents=True)
    config_path.write_text(original_toml, encoding="utf-8")

    res = _run_cli(["--source-dir", str(src), "--home", str(home_dir), "--install"])

    assert res.returncode == 1
    assert res.stderr.startswith(message)
    assert config_path.read_text(encoding="utf-8") == original_toml
    assert [path for path in home_dir.rglob("*") if path.is_file()] == [config_path]


@pytest.mark.parametrize(
    ("key", "original_toml", "developer_instructions"),
    [
        # tomllib returns a CRLF inside a multi-line string as LF.
        pytest.param(
            "developer_instructions",
            'model = "gpt-6.2-astra"\n',
            "First line.\r\nSecond line.\n",
            id="developer-instructions",
        ),
        # tomlkit puts the entry it appends to this array inside the comment.
        pytest.param(
            "project_doc_fallback_filenames",
            'project_doc_fallback_filenames = [ "GEMINI.md" # note\n]\n',
            "First line.\n",
            id="fallback-filenames",
        ),
    ],
)
def test_install_aborts_when_managed_value_changes(
    tmp_path: Path,
    key: str,
    original_toml: str,
    developer_instructions: str,
) -> None:
    mod = _load_module()
    compiled = dataclasses.replace(
        mod.load_and_compile(_write_sources(tmp_path / "src")),
        codex_developer_instructions=developer_instructions,
    )
    home_dir = tmp_path / "home"
    config_path = home_dir / ".codex" / "config.toml"
    config_path.parent.mkdir(parents=True)
    config_path.write_text(original_toml, encoding="utf-8")

    with pytest.raises(
        ValueError,
        match=f"^Rendered config.toml {key} mismatch after TOML round-trip$",
    ):
        mod.install_targets(compiled, home_dir)

    assert config_path.read_text(encoding="utf-8") == original_toml


@pytest.mark.skipif(shutil.which("codex") is None, reason="codex binary not installed")
def test_codex_debug_prompt_input_receives_developer_instructions_in_developer_role(
    tmp_path: Path,
) -> None:
    marker = "SHARED_CORE_INTEGRATION_MARKER_98765"
    src = _write_sources(
        tmp_path / "src",
        shared_core=f"# Shared Core\n\n{marker}\n",
        codex="## Codex Overlay\n\nVerify evidence.\n",
    )
    home_dir = tmp_path / "home"
    codex_dir = home_dir / ".codex"
    codex_dir.mkdir(parents=True)
    config_path = codex_dir / "config.toml"
    config_path.write_text(
        (
            "# preserve me\n"
            'model = "gpt-6.2-astra"\n\n'
            "[profiles.custom]\n"
            'model = "gpt-6.2-sol"\n'
        ),
        encoding="utf-8",
    )

    install_res = _run_cli(
        ["--source-dir", str(src), "--home", str(home_dir), "--install"]
    )
    assert install_res.returncode == 0, install_res.stderr

    env = dict(os.environ, CODEX_HOME=str(codex_dir))
    probe = subprocess.run(
        ["codex", "debug", "prompt-input", "ping"],
        env=env,
        capture_output=True,
        text=True,
    )
    assert probe.returncode == 0, probe.stderr

    payload = json.loads(probe.stdout)
    items = payload if isinstance(payload, list) else payload.get("input", [])
    developer_items = [
        item
        for item in items
        if isinstance(item, dict) and item.get("role") == "developer"
    ]
    assert any(marker in json.dumps(item) for item in developer_items), (
        f"Marker {marker!r} not found in any role='developer' item"
    )

    # Unrelated config.toml keys remain intact
    parsed = tomllib.loads(config_path.read_text(encoding="utf-8"))
    assert parsed["model"] == "gpt-6.2-astra"
    assert parsed["profiles"] == {"custom": {"model": "gpt-6.2-sol"}}


def test_tracked_repository_sources_pass_compiler_check_and_out(tmp_path: Path) -> None:
    check_res = _run_cli(["--check"])
    assert check_res.returncode == 0, check_res.stderr

    out_dir = tmp_path / "compiled"
    out_res = _run_cli(["--out", str(out_dir)])
    assert out_res.returncode == 0, out_res.stderr
    for filename in (
        "CLAUDE.md",
        "codex-developer-instructions.md",
        "AGENTS.md",
        "GEMINI.md",
    ):
        assert (out_dir / filename).is_file()


def test_install_backs_up_existing_markdown_targets_when_modified(
    tmp_path: Path,
) -> None:
    src = _write_sources(tmp_path / "src")
    home_dir = tmp_path / "home"
    (home_dir / ".claude").mkdir(parents=True)
    (home_dir / ".codex").mkdir(parents=True)
    (home_dir / ".gemini").mkdir(parents=True)

    (home_dir / ".claude" / "CLAUDE.md").write_text("old claude\n", encoding="utf-8")
    (home_dir / ".codex" / "AGENTS.md").write_text("old agents\n", encoding="utf-8")
    (home_dir / ".gemini" / "GEMINI.md").write_text("old gemini\n", encoding="utf-8")

    res = _run_cli(["--source-dir", str(src), "--home", str(home_dir), "--install"])
    assert res.returncode == 0, res.stderr

    claude_baks = list((home_dir / ".claude").glob("CLAUDE.md.bak.*"))
    agents_baks = list((home_dir / ".codex").glob("AGENTS.md.bak.*"))
    gemini_baks = list((home_dir / ".gemini").glob("GEMINI.md.bak.*"))
    assert len(claude_baks) == 1
    assert claude_baks[0].read_text(encoding="utf-8") == "old claude\n"
    assert len(agents_baks) == 1
    assert agents_baks[0].read_text(encoding="utf-8") == "old agents\n"
    assert len(gemini_baks) == 1
    assert gemini_baks[0].read_text(encoding="utf-8") == "old gemini\n"


def test_install_sets_and_preserves_project_doc_fallback_filenames(
    tmp_path: Path,
) -> None:
    src = _write_sources(
        tmp_path / "src",
        shared_core="# Core\n",
        claude="## Claude\n",
        codex="<!-- AGENTS.md -->\n## Codex Agents\n",
        gemini="## Gemini\n",
    )

    # Case 1: absent key -> pre-install diff flags drift, install sets ["CLAUDE.md"],
    # post-install diff exits 0.
    home_absent = tmp_path / "home-absent"
    (home_absent / ".codex").mkdir(parents=True)
    (home_absent / ".codex" / "config.toml").write_text(
        'model = "gpt-6.2-astra"\n',
        encoding="utf-8",
    )
    pre_diff_1 = _run_cli(
        ["--source-dir", str(src), "--home", str(home_absent), "--diff"]
    )
    assert pre_diff_1.returncode != 0
    assert "project_doc_fallback_filenames" in pre_diff_1.stdout

    res_install_1 = _run_cli(
        ["--source-dir", str(src), "--home", str(home_absent), "--install"]
    )
    assert res_install_1.returncode == 0, res_install_1.stderr
    parsed_1 = tomllib.loads(
        (home_absent / ".codex" / "config.toml").read_text(encoding="utf-8")
    )
    assert parsed_1["project_doc_fallback_filenames"] == ["CLAUDE.md"]
    post_diff_1 = _run_cli(
        ["--source-dir", str(src), "--home", str(home_absent), "--diff"]
    )
    assert post_diff_1.returncode == 0, post_diff_1.stdout + post_diff_1.stderr

    # Removing project_doc_fallback_filenames while keeping developer_instructions
    # must still be caught by --diff.
    drifted_toml = (
        f'model = "gpt-6.2-astra"\n'
        f'developer_instructions = """{parsed_1["developer_instructions"]}"""\n'
    )
    (home_absent / ".codex" / "config.toml").write_text(
        drifted_toml,
        encoding="utf-8",
    )
    diff_drift = _run_cli(
        ["--source-dir", str(src), "--home", str(home_absent), "--diff"]
    )
    assert diff_drift.returncode != 0
    assert "project_doc_fallback_filenames" in diff_drift.stdout

    # Case 2: existing list without CLAUDE.md -> preserves existing entries and appends
    home_existing = tmp_path / "home-existing"
    (home_existing / ".codex").mkdir(parents=True)
    (home_existing / ".codex" / "config.toml").write_text(
        'project_doc_fallback_filenames = ["GEMINI.md"]\n',
        encoding="utf-8",
    )
    res_install_2 = _run_cli(
        ["--source-dir", str(src), "--home", str(home_existing), "--install"]
    )
    assert res_install_2.returncode == 0, res_install_2.stderr
    parsed_2 = tomllib.loads(
        (home_existing / ".codex" / "config.toml").read_text(encoding="utf-8")
    )
    assert parsed_2["project_doc_fallback_filenames"] == ["GEMINI.md", "CLAUDE.md"]
    diff_2 = _run_cli(
        ["--source-dir", str(src), "--home", str(home_existing), "--diff"]
    )
    assert diff_2.returncode == 0, diff_2.stdout + diff_2.stderr

    # Case 3: existing list already has CLAUDE.md first -> order preserved, diff exits 0
    home_ordered = tmp_path / "home-ordered"
    (home_ordered / ".codex").mkdir(parents=True)
    (home_ordered / ".codex" / "config.toml").write_text(
        'project_doc_fallback_filenames = ["CLAUDE.md", "GEMINI.md"]\n',
        encoding="utf-8",
    )
    res_install_3 = _run_cli(
        ["--source-dir", str(src), "--home", str(home_ordered), "--install"]
    )
    assert res_install_3.returncode == 0, res_install_3.stderr
    parsed_3 = tomllib.loads(
        (home_ordered / ".codex" / "config.toml").read_text(encoding="utf-8")
    )
    assert parsed_3["project_doc_fallback_filenames"] == ["CLAUDE.md", "GEMINI.md"]
    diff_3 = _run_cli(["--source-dir", str(src), "--home", str(home_ordered), "--diff"])
    assert diff_3.returncode == 0, diff_3.stdout + diff_3.stderr


@pytest.mark.skipif(shutil.which("codex") is None, reason="codex binary not installed")
def test_codex_prompt_input_orders_agents_after_multi_agent_and_loads_claude_fallback(
    tmp_path: Path,
) -> None:
    core_marker = "CORE_DEV_MARKER_111"
    agents_marker = "OVERLAY_AGENTS_MARKER_222"
    project_marker = "PROJECT_CLAUDE_FALLBACK_MARKER_333"

    src = _write_sources(
        tmp_path / "src",
        shared_core=f"# Shared Core\n\n{core_marker}\n",
        codex=f"<!-- AGENTS.md -->\n### Codex Overlay\n\n{agents_marker}\n",
    )
    home_dir = tmp_path / "home"
    codex_dir = home_dir / ".codex"
    codex_dir.mkdir(parents=True)
    (codex_dir / "config.toml").write_text(
        'model = "gpt-6.2-astra"\n\n[features]\nmulti_agent = true\n',
        encoding="utf-8",
    )

    install_res = _run_cli(
        ["--source-dir", str(src), "--home", str(home_dir), "--install"]
    )
    assert install_res.returncode == 0, install_res.stderr

    project_dir = tmp_path / "project"
    (project_dir / ".git").mkdir(parents=True)
    (project_dir / "CLAUDE.md").write_text(
        f"# Project Rules\n\n{project_marker}\n",
        encoding="utf-8",
    )

    env = dict(os.environ, CODEX_HOME=str(codex_dir))
    probe = subprocess.run(
        ["codex", "debug", "prompt-input", "ping"],
        cwd=project_dir,
        env=env,
        capture_output=True,
        text=True,
    )
    assert probe.returncode == 0, probe.stderr

    payload = json.loads(probe.stdout)
    items = payload if isinstance(payload, list) else payload.get("input", [])
    serialized_items = [json.dumps(item) for item in items]

    dev_indices = [
        idx
        for idx, item in enumerate(items)
        if isinstance(item, dict)
        and item.get("role") == "developer"
        and core_marker in serialized_items[idx]
    ]
    assert dev_indices, "Shared Core marker missing from role='developer' items"

    multi_agent_indices = [
        idx for idx, text in enumerate(serialized_items) if "<multi_agent_mode>" in text
    ]
    agents_indices = [
        idx for idx, text in enumerate(serialized_items) if agents_marker in text
    ]
    assert multi_agent_indices, "<multi_agent_mode> missing from Codex prompt input"
    assert agents_indices, "Codex AGENTS.md marker missing from prompt input"
    assert max(multi_agent_indices) < min(agents_indices), (
        "AGENTS.md overlay must appear after <multi_agent_mode>"
    )

    assert any(project_marker in text for text in serialized_items), (
        "Project CLAUDE.md fallback was not loaded by Codex"
    )
