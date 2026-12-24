"""A skill, a reference or a slash command leads its reader to its own plugin's files.

Neither Claude Code nor Codex sets a variable for the plugin's folder in the shell where
a model runs a command. Claude Code writes the folder into a skill, a slash command or
an agent in place of the exact text `${CLAUDE_PLUGIN_ROOT}`. Codex gives a model a
skill's text unchanged, and a reference file reaches a model unchanged in both. So a
skill writes `<skill-dir>`, says what it stands for, and the model fills it in.

Three things are checked. Each path that a skill starts with `<skill-dir>`, or a slash
command or an agent with `${CLAUDE_PLUGIN_ROOT}`, exists, wherever it stands in the
document. No loaded text explains the variable, because the model would read one
computer's folder instead. No `bash` or `sh` block stops at an upper-case variable that
nothing has set.
"""

import re
import subprocess
from pathlib import Path
from textwrap import dedent

import pytest
from markdown_links import tracked_files

ROOT = Path(__file__).resolve().parents[1]
FENCE = re.compile(r"^ *(`{3,}|~{3,})(\w*)[^\n]*\n(.*?)^ *\1[`~]*$", re.M | re.S)
PLACEHOLDER = re.compile(r"(?<!<)<[A-Za-z][^<>\n]*>")
# Upper case names the environment's variables; lower case is a value that the text
# tells the reader to set.
READERS_VARIABLE = re.compile(r"\$\{?([a-z]\w*)")
IN_A_SKILL = re.compile(r"\$\{CLAUDE_(?:PLUGIN_ROOT|SKILL_DIR)\}")
WITHOUT_A_PATH = re.compile(r"\$\{CLAUDE_PLUGIN_ROOT\}(?!/)")
FINISHED = "reached the end"


def stop(block: str) -> str | None:
    """What the shell says if a variable stops the block. It can start no program."""
    shell = subprocess.run(
        ["/bin/bash", "--restricted", "-u", "-c", f"{block}\necho '{FINISHED}'"],
        env={
            "HOME": "/nonexistent",
            "LC_ALL": "C",
            "PATH": "/nonexistent",
            "TMUX_PANE": "%0",
            **dict.fromkeys(READERS_VARIABLE.findall(block), "value"),
        },
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=20,
        check=False,
    )
    if "unbound variable" in shell.stderr or FINISHED not in shell.stdout:
        return shell.stderr
    return None


def faults(name: str, text: str) -> list[str]:
    """What a reader of `text`, the document called `name`, cannot find or run."""
    plugin = ROOT.joinpath(*Path(name).parts[:2])
    kind, item = Path(name).parts[2:4]
    replaced = []
    if kind == "skills":
        if Path(name).name == "SKILL.md":
            replaced = IN_A_SKILL.findall(text)
        text = text.replace("<skill-dir>", str(plugin / kind / item))
    else:
        replaced = WITHOUT_A_PATH.findall(text)
        text = text.replace("${CLAUDE_PLUGIN_ROOT}", str(plugin))
        text = text.replace("$ARGUMENTS", "")
    paths = re.findall(re.escape(str(plugin)) + r"[^\s\"'`]*", text)
    blocks = [
        dedent(PLACEHOLDER.sub("value", block))
        for _, language, block in FENCE.findall(text)
        if language in {"bash", "sh"}
    ]
    return [
        *(f"the model reads a folder in place of {use}" for use in replaced),
        *(f"no such file: {path}" for path in paths if not Path(path).exists()),
        *(stopped for block in blocks if (stopped := stop(block))),
    ]


def documents() -> list[str]:
    paths = tracked_files(
        ROOT,
        "plugins/*/skills/*.md",
        "plugins/*/commands/*.md",
        "plugins/*/agents/*.md",
    )
    return [str(path.relative_to(ROOT)) for path in paths]


@pytest.mark.parametrize("name", documents())
def test_a_document_leads_to_its_plugins_files(name: str) -> None:
    found = faults(name, (ROOT / name).read_text(encoding="utf-8"))
    assert not found, (
        f"{name}: {found}. Write `<skill-dir>` for the skill's own folder. Set any "
        "other variable in the block that uses it. To explain CLAUDE_PLUGIN_ROOT, "
        "write the bare name or use a file under references/."
    )


SKILL = "plugins/denubis-academic/skills/using-bibliography/SKILL.md"
SLASH_COMMAND = "plugins/denubis-token-estimator/commands/estimate.md"


@pytest.mark.parametrize(
    ("name", "text", "fault"),
    [
        (
            SKILL,
            '```bash\nuv run "<skill-dir>/no.py" - < dois.txt\n```',
            "no such file",
        ),
        (SKILL, '```fish\nbash "<skill-dir>/no.sh" <cwd>\n```', "no such file"),
        (SKILL, 'Use `type a.txt | uv run "<skill-dir>/no.py" -`.', "no such file"),
        (SLASH_COMMAND, "Read `${CLAUDE_PLUGIN_ROOT}/no.md`.", "no such file"),
        (SLASH_COMMAND, "`${CLAUDE_PLUGIN_ROOT}` is the folder.", "in place of"),
        (SKILL, "`${CLAUDE_PLUGIN_ROOT}` is the folder.", "in place of"),
        (SKILL, "Run `${CLAUDE_SKILL_DIR}/scripts/x.sh`.", "in place of"),
        (SKILL, '1. Run:\n\n   ```sh\n   uv run "$BIB/a.py"\n   ```', "BIB: unbound"),
        (SKILL, '```bash\nBIB="${CLAUDE_PLUGIN_ROOT:?not set}"\n```', "ROOT: not set"),
    ],
)
def test_a_document_that_misleads_is_reported(name: str, text: str, fault: str) -> None:
    (found,) = faults(name, text)
    assert fault in found
