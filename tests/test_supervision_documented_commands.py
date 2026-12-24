"""The plugin's documents show the commands and options that `supervision-ctl` has."""

import re
from pathlib import Path

import pytest
from denubis_supervision.requests import OPERATIONS
from markdown_links import CODE_SPAN, FENCED, tracked_files

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = "plugins/denubis-external-agents"
COMMANDS = {row.command.name: row.command for row in OPERATIONS.values() if row.command}
OPTION = re.compile(r"(?<!\S)--[a-z][a-z-]*")
TABLE = re.compile(r"^\| `supervision-ctl ([^`]+)` \|", re.M)


def shown(text: str) -> list[str]:
    """What follows `supervision-ctl` wherever the text shows it as code."""
    code = [match[0] for match in FENCED.finditer(text)] + CODE_SPAN.findall(
        FENCED.sub("", text)
    )
    return re.findall(r"supervision-ctl ([a-z][^`\n]*)", "\n".join(code))


def faults(text: str) -> list[str]:
    """Each command or option that the text shows and `supervision-ctl` lacks."""
    found = []
    for line in shown(text):
        words = line.split()
        name = next((n for n in (" ".join(words[:2]), words[0]) if n in COMMANDS), None)
        if name is None:
            found.append(line)
            continue
        known = {flag for flags, _ in COMMANDS[name].options for flag in flags}
        found += [
            f"{name} {option}"
            for option in OPTION.findall(line)
            if option not in known | {"--help"}
        ]
    return found


def test_the_readme_lists_every_command_once() -> None:
    text = (ROOT / PLUGIN / "README.md").read_text(encoding="utf-8")
    section = text.partition("## All commands of supervision-ctl")[2]
    listed = TABLE.findall(section.partition("\n## ")[0])
    assert sorted(listed) == sorted(COMMANDS)


@pytest.mark.parametrize(
    "document",
    [str(path.relative_to(ROOT)) for path in tracked_files(ROOT, f"{PLUGIN}/*.md")],
)
def test_a_document_shows_only_what_exists(document: str) -> None:
    assert faults((ROOT / document).read_text(encoding="utf-8")) == []


@pytest.mark.parametrize(
    "text", ["`supervision-ctl mend`", "```sh\nsupervision-ctl mail read --loud\n```"]
)
def test_a_command_or_option_that_does_not_exist_is_reported(text: str) -> None:
    assert faults(text)
