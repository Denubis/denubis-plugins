"""The examples that the plugin-writing skills tell a model to copy are right."""

import json
import re
import shlex
import shutil
import subprocess
from pathlib import Path

import pytest

SKILLS = Path(__file__).resolve().parents[1] / "plugins/denubis-extending-agents/skills"
EXAMPLE = SKILLS / "creating-a-plugin/references/example-plugin.md"
AGENT_SKILL = SKILLS / "creating-an-agent/SKILL.md"
# Under a heading that is a path, the first fenced block is the file.
SECTION = re.compile(r"^## `([^`\n]+)`$", re.M)
BLOCK = re.compile(r"^(`{3,})\w*\n(.*?)^\1$", re.M | re.S)
AGENT = re.compile(r"^```markdown\n(---\nname: ([\w-]+)\n.*?)^```$", re.M | re.S)


@pytest.fixture
def plugin(tmp_path: Path) -> Path:
    """The example plugin, written out as a reader would write it."""
    _, *sections = SECTION.split(EXAMPLE.read_text(encoding="utf-8"))
    for name, section in zip(sections[::2], sections[1::2], strict=True):
        file = tmp_path / "json-check" / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(BLOCK.findall(section)[0][1], encoding="utf-8")
    return tmp_path / "json-check"


@pytest.mark.skipif(shutil.which("claude") is None, reason="needs Claude Code")
def test_claude_code_accepts_the_example_plugin_and_agent(plugin: Path) -> None:
    (agent,) = AGENT.finditer(AGENT_SKILL.read_text(encoding="utf-8"))
    (plugin / "agents" / f"{agent[2]}.md").write_text(agent[1], encoding="utf-8")

    checked = subprocess.run(
        ["claude", "plugin", "validate", str(plugin), "--strict"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert checked.returncode == 0, checked.stdout + checked.stderr
    found = set(re.findall(r"json-check:[\w-]+", checked.stdout))
    assert found >= {
        "json-check:check-json",
        "json-check:config-reviewer",
        f"json-check:{agent[2]}",
    }


@pytest.mark.parametrize(("content", "status"), [('{"a": 1}', 0), ('{"a": }', 2)])
def test_the_example_hook_reports_a_broken_file(
    plugin: Path, content: str, status: int
) -> None:
    edited = plugin.parent / "a folder" / "settings.json"
    edited.parent.mkdir()
    edited.write_text(content, encoding="utf-8")
    declared = json.loads((plugin / "hooks/hooks.json").read_text(encoding="utf-8"))
    (group,) = declared["hooks"]["PostToolUse"]
    (hook,) = group["hooks"]
    arguments = [
        argument.replace("${CLAUDE_PLUGIN_ROOT}", str(plugin))
        for argument in hook["args"]
    ]

    ran = subprocess.run(
        [hook["command"], *arguments],
        input=json.dumps({"tool_input": {"file_path": str(edited)}}),
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert ran.returncode == status, ran.stderr
    assert (str(edited) in ran.stderr) == bool(status)


def test_the_example_skills_command_names_only_the_broken_file(plugin: Path) -> None:
    skill = (plugin / "skills/check-json/SKILL.md").read_text(encoding="utf-8")
    (command,) = re.findall(r"^ *```bash\n(.*?)^ *```$", skill, re.M | re.S)
    good, broken = plugin.parent / "good one.json", plugin.parent / "broken one.json"
    good.write_text('{"a": 1}', encoding="utf-8")
    broken.write_text('{"a": }', encoding="utf-8")
    filled_in = command.replace("${CLAUDE_PLUGIN_ROOT}", str(plugin)).replace(
        "<file> ...", shlex.join([str(good), str(broken)])
    )

    ran = subprocess.run(
        ["bash", "-c", filled_in],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )

    assert ran.returncode == 2, ran.stderr
    assert str(broken) in ran.stderr
    assert str(good) not in ran.stderr
