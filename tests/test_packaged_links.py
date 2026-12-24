"""Every link in a plugin's Markdown works from an installed copy of that plugin.

Installing a plugin copies its own folder and nothing beside it. A relative link from a
packaged file therefore has to stay inside the plugin. A page elsewhere in this
repository, such as a decision record, is linked by its address on GitHub, and the page
has to exist in this checkout.

Only links and `@path` inclusions are read. Fenced blocks and inline code are examples
of the reader's own files, so they are left out.
"""

import re
from pathlib import Path

import pytest
from markdown_links import (
    REPOSITORY_PAGE,
    destination,
    link_fault,
    links,
    tracked_files,
    without_examples,
)

ROOT = Path(__file__).resolve().parents[1]

# Its frontmatter declares the body byte-identical to the source, whose links are to
# pages of the documentation site it was copied from.
VERBATIM_IMPORT = (
    "plugins/denubis-extending-agents/skills/writing-skills/anthropic-best-practices.md"
)

# @path/to/file.md
INCLUSION = re.compile(
    r"(?<![\w@/.])@((?:\.{1,2}|~)?/?[\w.-]+/[\w./-]+\.\w+)", re.MULTILINE
)


def packaged_markdown() -> list[str]:
    paths = tracked_files(ROOT, "plugins/*.md")
    names = [str(path.relative_to(ROOT)) for path in paths]
    names.remove(VERBATIM_IMPORT)
    return names


def broken_links(name: str, text: str) -> list[str]:
    """The targets in `text`, a packaged file called `name`, that an install breaks."""
    document = ROOT / name
    plugin = ROOT.joinpath(*Path(name).parts[:2])
    broken = []
    targets = [target for _, target in links(text)]
    for target in targets + INCLUSION.findall(without_examples(text)):
        place = destination(ROOT, document, target)
        leaves = target.startswith("/") or (
            place is not None
            and not REPOSITORY_PAGE.match(target)
            and not place.is_relative_to(plugin)
        )
        if leaves or link_fault(ROOT, document, target):
            broken.append(target)
    return broken


@pytest.mark.parametrize("name", packaged_markdown())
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
        "<https://github.com/Denubis/denubis-plugins/blob/main/docs/no-such.md>",
        "[heading](#no-such-heading)",
        "[heading](https://github.com/Denubis/denubis-plugins/blob/main/AGENTS.md#no)",
        "[site](/en/docs/overview)",
    ],
)
def test_a_link_an_install_breaks_is_reported(text: str) -> None:
    assert broken_links("plugins/denubis-plan-and-execute/README.md", text)


@pytest.mark.parametrize(
    "text",
    [
        "[package](scripts/workflow_statusline/README.md#install)",
        "[rules](https://github.com/Denubis/denubis-plugins/blob/main/AGENTS.md)",
        "[there](https://code.claude.com/docs/en/memory) and [here](#main-workflow)",
        "`@./service.ts` in code",
        "```markdown\n[theirs](../docs/design.md)\n```",
        "install @swc/core@1.0",
    ],
)
def test_a_link_that_works_is_not_reported(text: str) -> None:
    assert not broken_links("plugins/denubis-plan-and-execute/README.md", text)
