"""Executable packaging contracts for the repository Codex marketplace."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parents[1]
MARKETPLACE_PATH = REPO_ROOT / ".agents" / "plugins" / "marketplace.json"
CLAUDE_MARKETPLACE_PATH = REPO_ROOT / ".claude-plugin" / "marketplace.json"


def _json(path: Path) -> dict[str, object]:
    value = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(value, dict)
    return value


def _marketplace_plugins() -> list[tuple[dict[str, object], Path, dict[str, object]]]:
    marketplace = _json(MARKETPLACE_PATH)
    plugins = marketplace.get("plugins")
    assert isinstance(plugins, list) and plugins

    resolved: list[tuple[dict[str, object], Path, dict[str, object]]] = []
    for entry in plugins:
        assert isinstance(entry, dict)
        source = entry.get("source")
        assert isinstance(source, dict) and source.get("source") == "local"
        relative_path = source.get("path")
        assert isinstance(relative_path, str)
        plugin_root = (REPO_ROOT / relative_path).resolve()
        manifest = _json(plugin_root / ".codex-plugin" / "plugin.json")
        resolved.append((entry, plugin_root, manifest))
    return resolved


def _claude_skill_plugins() -> dict[str, Path]:
    marketplace = _json(CLAUDE_MARKETPLACE_PATH)
    entries = marketplace.get("plugins")
    assert isinstance(entries, list) and entries

    plugins: dict[str, Path] = {}
    for entry in entries:
        assert isinstance(entry, dict)
        name = entry.get("name")
        source = entry.get("source")
        assert isinstance(name, str)
        assert isinstance(source, str)
        plugin_root = (REPO_ROOT / source).resolve()
        if list((plugin_root / "skills").glob("*/SKILL.md")):
            plugins[name] = plugin_root
    return plugins


def _codex_servers() -> list[tuple[Path, dict[str, object]]]:
    """Each MCP server a Codex plugin ships, with its plugin's folder."""
    servers: list[tuple[Path, dict[str, object]]] = []
    for _entry, plugin_root, manifest in _marketplace_plugins():
        path = manifest.get("mcpServers")
        if isinstance(path, str):
            declared = _json(plugin_root / path)["mcpServers"]
            assert isinstance(declared, dict)
            servers += [(plugin_root, server) for server in declared.values()]
    assert servers
    return servers


def _frontmatter(path: Path) -> dict[str, object]:
    text = path.read_text(encoding="utf-8")
    frontmatter, _body = text.removeprefix("---\n").split("\n---\n", 1)
    value = yaml.safe_load(frontmatter)
    assert isinstance(value, dict)
    return value


def _metadata(path: Path) -> dict[str, object]:
    value = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(value, dict)
    return value


def test_marketplace_entries_resolve_to_matching_manifests() -> None:
    for entry, plugin_root, manifest in _marketplace_plugins():
        assert plugin_root.is_dir()
        assert entry["name"] == manifest["name"] == plugin_root.name
        assert entry["policy"] == {
            "installation": "AVAILABLE",
            "authentication": "ON_INSTALL",
        }
        interface = manifest.get("interface")
        assert isinstance(interface, dict)
        assert interface.get("displayName")
        assert interface.get("shortDescription")


def test_codex_and_claude_manifests_share_plugin_versions() -> None:
    for _entry, plugin_root, codex_manifest in _marketplace_plugins():
        claude_manifest_path = plugin_root / ".claude-plugin" / "plugin.json"
        if not claude_manifest_path.is_file():
            continue
        claude_manifest = _json(claude_manifest_path)

        assert codex_manifest["version"] == claude_manifest["version"]


def test_every_claude_skill_plugin_is_available_from_codex_marketplace() -> None:
    codex_plugins = {
        str(entry["name"]): plugin_root
        for entry, plugin_root, _manifest in _marketplace_plugins()
    }

    assert _claude_skill_plugins().keys() <= codex_plugins.keys()


def test_codex_discovers_every_claude_marketplace_skill() -> None:
    expected = {
        (plugin_name, skill_file.parent.name)
        for plugin_name, plugin_root in _claude_skill_plugins().items()
        for skill_file in (plugin_root / "skills").glob("*/SKILL.md")
    }
    discovered = {
        (str(entry["name"]), skill_file.parent.name)
        for entry, plugin_root, manifest in _marketplace_plugins()
        if isinstance(manifest.get("skills"), str)
        for skill_file in (plugin_root / str(manifest["skills"])).glob("*/SKILL.md")
    }

    assert expected <= discovered


def test_every_exposed_skill_has_valid_codex_metadata() -> None:
    discovered = 0
    for _entry, plugin_root, manifest in _marketplace_plugins():
        skills_path = manifest.get("skills")
        if skills_path is None:
            continue
        assert isinstance(skills_path, str)
        skill_root = plugin_root / skills_path
        for skill_file in sorted(skill_root.glob("*/SKILL.md")):
            discovered += 1
            frontmatter = _frontmatter(skill_file)
            skill_name = frontmatter.get("name")
            assert isinstance(skill_name, str)

            metadata = _metadata(skill_file.parent / "agents" / "openai.yaml")
            interface = metadata.get("interface")
            policy = metadata.get("policy")
            assert isinstance(interface, dict)
            assert isinstance(policy, dict)

            display_name = interface.get("display_name")
            short_description = interface.get("short_description")
            default_prompt = interface.get("default_prompt")
            assert isinstance(display_name, str) and display_name.strip()
            assert isinstance(short_description, str)
            assert 25 <= len(short_description) <= 64
            assert (
                isinstance(default_prompt, str) and f"${skill_name}" in default_prompt
            )
            assert isinstance(policy.get("allow_implicit_invocation"), bool)

    assert discovered > 0


def test_consequential_side_effect_skills_require_explicit_invocation() -> None:
    explicit_only = (
        "plugins/denubis-plan-and-execute/skills/exec-session-naming",
        "plugins/denubis-plan-and-execute/skills/make-pr",
        "plugins/denubis-plan-and-execute/skills/merge-to-main",
    )
    observed = {
        relative: _metadata(REPO_ROOT / relative / "agents" / "openai.yaml")["policy"]
        for relative in explicit_only
    }

    assert all(
        policy == {"allow_implicit_invocation": False} for policy in observed.values()
    )


def test_project_note_inventory_allows_implicit_invocation() -> None:
    metadata = _metadata(
        REPO_ROOT
        / "plugins"
        / "denubis-project-notes"
        / "skills"
        / "scanning-project-notes"
        / "agents"
        / "openai.yaml"
    )

    assert metadata["policy"] == {"allow_implicit_invocation": True}


def test_dual_provider_hooks_resolve_without_ambiguous_default_discovery() -> None:
    for plugin_name in ("denubis-plan-and-execute", "denubis-hook-branch-bg"):
        plugin_root = REPO_ROOT / "plugins" / plugin_name
        claude_manifest = _json(plugin_root / ".claude-plugin" / "plugin.json")
        codex_manifest = _json(plugin_root / ".codex-plugin" / "plugin.json")

        claude_path = plugin_root / str(claude_manifest["hooks"])
        codex_path = plugin_root / str(codex_manifest["hooks"])
        claude_hooks = _json(claude_path)
        codex_hooks = _json(codex_path)

        assert claude_path.is_file() and codex_path.is_file()
        assert claude_path != codex_path
        assert not (plugin_root / "hooks" / "hooks.json").exists()

        claude_commands = json.dumps(claude_hooks)
        codex_commands = json.dumps(codex_hooks)
        assert "${PLUGIN_ROOT}" not in claude_commands
        assert "${CLAUDE_PLUGIN_ROOT}" not in codex_commands


def test_plan_plugin_does_not_register_the_claude_live_marker_in_codex() -> None:
    plugin_root = REPO_ROOT / "plugins" / "denubis-plan-and-execute"
    codex_manifest = _json(plugin_root / ".codex-plugin" / "plugin.json")
    codex_hooks = _json(plugin_root / str(codex_manifest["hooks"]))

    assert codex_hooks == {"hooks": {}}


def test_codex_servers_rely_only_on_what_codex_gives_them() -> None:
    """Codex 0.179.0 starts a plugin's server without `PLUGIN_ROOT`, and in the
    session's folder unless the server names another."""
    for _plugin_root, server in _codex_servers():
        assert server["cwd"] == "."
        assert "$" not in json.dumps([server["command"], server["args"]])


@pytest.mark.live
@pytest.mark.skipif(
    os.environ.get("DENUBIS_LIVE_TESTS") != "1",
    reason="set DENUBIS_LIVE_TESTS=1 to start the shipped servers",
)
def test_codex_servers_answer_and_leave_the_plugin_as_it_was(tmp_path: Path) -> None:
    """A file left in the plugin would make Codex withdraw its approval of the
    plugin's hooks."""
    hello = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "1"},
        },
    }
    for number, (plugin_root, server) in enumerate(_codex_servers()):
        installed = tmp_path / str(number)
        generated = shutil.ignore_patterns(".venv", "__pycache__", "uv.lock")
        shutil.copytree(plugin_root, installed, ignore=generated)
        before = sorted(installed.rglob("*"))
        command, arguments = server["command"], server["args"]
        assert isinstance(command, str) and isinstance(arguments, list)

        run = subprocess.run(
            [command, *arguments],
            cwd=installed,
            env={name: os.environ[name] for name in ("HOME", "PATH")},
            input=json.dumps(hello) + "\n",
            capture_output=True,
            text=True,
            timeout=120,
            check=False,
        )

        assert run.stdout, run.stderr
        assert "serverInfo" in json.loads(run.stdout.splitlines()[0])["result"]
        assert sorted(installed.rglob("*")) == before
