"""Every link in a plugin's Markdown works from an installed copy of that plugin.

Installing a plugin copies its own folder and nothing beside it. A relative link from a
packaged file therefore has to stay inside the plugin. A page elsewhere in this
repository, such as a decision record, is linked by its address on GitHub, and the page
has to exist in this checkout.

Only links and `@path` inclusions are read. Fenced blocks and inline code are examples
of the reader's own files, so they are left out.
"""

import re
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
REPOSITORY_PAGE = re.compile(
    r"https://github\.com/denubis/denubis-plugins/blob/main/(.+)", re.IGNORECASE
)
# Its frontmatter declares the body byte-identical to the source, whose links are to
# pages of the documentation site it was copied from.
VERBATIM_IMPORT = (
    "plugins/denubis-extending-agents/skills/writing-skills/anthropic-best-practices.md"
)

EXAMPLE = re.compile(r"^ *(`{3,}|~{3,}).*?^ *\1[`~]*$|`[^`\n]+`", re.M | re.S)
TARGET = re.compile(
    r"\]\(\s*<?([^)\s>]+)"  # [text](target)
    r"|^ *\[[^\]\n]+\]: *<?([^\s>]+)"  # [label]: target
    r"|(?<![\w@/.])@((?:\.{1,2}|~)?/?[\w.-]+/[\w./-]+\.\w+)",  # @path/to/file.md
    re.M,
)


# Two outward links, left to the branches that are changing this plugin. Strict, so that
# repairing them fails this test until the entry goes.
AWAITING_REPAIR = {
    "plugins/denubis-external-agents/README.md": pytest.mark.xfail(strict=True)
}


def packaged_markdown() -> list[str]:
    tracked = subprocess.run(
        ["git", "ls-files", "-z", "plugins/*.md"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    return [name for name in tracked.split("\0") if name and name != VERBATIM_IMPORT]


def broken_links(name: str, text: str) -> list[str]:
    """The targets in `text`, a packaged file called `name`, that an install breaks."""
    plugin = ROOT.joinpath(*Path(name).parts[:2])
    broken = []
    for groups in TARGET.findall(EXAMPLE.sub("", text)):
        target = "".join(groups)
        path = target.partition("#")[0]
        if page := REPOSITORY_PAGE.fullmatch(path):
            works = (ROOT / page[1]).exists()
        elif not path or re.match(r"[a-z][a-z0-9+.-]*:", path, re.IGNORECASE):
            continue
        else:
            file = (ROOT / name).parent.joinpath(path).resolve()
            works = file.is_relative_to(plugin) and file.exists()
        if not works:
            broken.append(target)
    return broken


@pytest.mark.parametrize(
    "name",
    [
        pytest.param(name, marks=AWAITING_REPAIR.get(name, ()))
        for name in packaged_markdown()
    ],
)
def test_packaged_links_work_when_installed(name: str) -> None:
    broken = broken_links(name, (ROOT / name).read_text(encoding="utf-8"))
    assert not broken, (
        f"{name} has links an installed plugin cannot follow: {broken}. Link a page "
        "elsewhere in this repository as "
        "https://github.com/Denubis/denubis-plugins/blob/main/<path>."
    )


@pytest.mark.parametrize(
    "text",
    [
        "[ruling](../../docs/architecture/decisions/README.md)",
        "[ruling]: ../../docs/architecture/decisions/README.md",
        "Show @../../README.md to the user.",
        "[sibling](../denubis-git-commit/skills/commit/SKILL.md)",
        "[missing](no-such-page.md)",
        "[gone](https://github.com/Denubis/denubis-plugins/blob/main/docs/no-such.md)",
    ],
)
def test_a_link_an_install_breaks_is_reported(text: str) -> None:
    assert broken_links("plugins/denubis-plan-and-execute/README.md", text)


@pytest.mark.parametrize(
    "text",
    [
        "[package](scripts/workflow_statusline/README.md#install)",
        "[rules](https://github.com/Denubis/denubis-plugins/blob/main/AGENTS.md)",
        "[elsewhere](https://code.claude.com/docs/en/memory) and [here](#usage)",
        "`@./service.ts` in code",
        "```markdown\n[theirs](../docs/design.md)\n```",
        "install @swc/core@1.0",
    ],
)
def test_a_link_that_works_is_not_reported(text: str) -> None:
    assert not broken_links("plugins/denubis-plan-and-execute/README.md", text)
