"""References between skills, and links in the repository's own documentation.

Expectations come from the filesystem, never from the text under test. A skill or a
document cannot make these pass by asserting something about itself, which is what keeps
them gates rather than tautologies.

Scope is deliberately narrow: `plugin:name` in the skills, and Markdown links in `docs/`
and the root documents. Both are unambiguous. Two other checks were attempted and
dropped, and the reasons are worth keeping:

- **Paths mentioned in prose.** Asserting that every backticked repo-ish path resolves
  fired on eight skills, almost all of them worked examples describing the *reader's*
  project (`docs/design-plans/2025-01-18-oauth2-svc-authn.md`) rather than pointers into
  this repo. Nothing separates the two mechanically, so it reported change rather than
  defect.

- **Undefined shell variables in snippets.** A real defect class: `impl-plan-write`
  expands `$PLAN_DIR`, which the skill only ever introduces as a value the planner
  "notes". But detecting it by regex means parsing shell, and the attempt produced more
  bugs in the checker than it found in the corpus, mis-binding a variable named
  `local_main` and discarding assignments from any block containing `awk`. The right
  tool is `shellcheck` (SC2154 is exactly this), run over extracted fenced blocks. Until
  it is wired up, the defect is tracked as ordinary work rather than approximated here.

Also not tested: whether the instructions are any good. No structural assertion catches
a workflow that reads coherently and cannot be used. That is a field test.

Run ad hoc with `uv run pytest tests/test_skill_reference_integrity.py -v`.
"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import NamedTuple

import pytest
from markdown_links import broken_links

REPO_ROOT = Path(__file__).resolve().parent.parent
SKILL_GLOB = "plugins/denubis-*/skills/*/SKILL.md"
AGENT_GLOB = "plugins/denubis-*/agents/*.md"

PLACEHOLDER_MARKERS = ("[", "<", "{")

PAGE = "https://github.com/Denubis/denubis-plugins/blob/main/"

SKILL_REFERENCE = re.compile(r"\b(denubis-[a-z0-9-]+):([a-z0-9-]+)\b")
SUBAGENT_TYPE = re.compile(r'<parameter name="subagent_type">([^<]+)</parameter>')


class Skill(NamedTuple):
    path: Path
    plugin: str
    name: str
    text: str

    @property
    def rel(self) -> str:
        return str(self.path.relative_to(REPO_ROOT))


def _load_skills() -> list[Skill]:
    return [
        Skill(
            path=p,
            plugin=p.parent.parent.parent.name,
            name=p.parent.name,
            text=p.read_text(encoding="utf-8"),
        )
        for p in sorted(REPO_ROOT.glob(SKILL_GLOB))
    ]


def _referenceable() -> set[tuple[str, str]]:
    """Skills and agents share the `plugin:name` namespace at the call site."""
    names = {(s.plugin, s.name) for s in _load_skills()}
    for p in REPO_ROOT.glob(AGENT_GLOB):
        names.add((p.parent.parent.name, p.stem))
    return names


SKILLS = _load_skills()
SKILL_IDS = [f"{s.plugin}:{s.name}" for s in SKILLS]
REFERENCEABLE = _referenceable()


def test_corpus_was_discovered() -> None:
    """Guard the globs. A silently-empty corpus makes every test below vacuous."""
    assert len(SKILLS) > 20, f"expected the full skill corpus, found {len(SKILLS)}"
    assert len(REFERENCEABLE) > len(SKILLS), "no agents discovered alongside the skills"


@pytest.mark.parametrize("skill", SKILLS, ids=SKILL_IDS)
def test_plugin_qualified_references_resolve(skill: Skill) -> None:
    """`denubis-plugin:name` must name a skill or agent that ships in this repo.

    Catches a rename that updates the definition and leaves callers pointing at the old
    name, which proof-reading does not reliably catch across fifty-odd skills.
    """
    broken = [
        f"{plugin}:{name}"
        for plugin, name in SKILL_REFERENCE.findall(skill.text)
        if (plugin, name) not in REFERENCEABLE
    ]
    assert not broken, (
        f"{skill.rel} references unknown skills/agents: {sorted(set(broken))}"
    )


@pytest.mark.parametrize("skill", SKILLS, ids=SKILL_IDS)
def test_dispatched_agents_exist(skill: Skill) -> None:
    """Every subagent_type in a dispatch block must name an agent definition on disk."""
    broken = []
    for raw in SUBAGENT_TYPE.findall(skill.text):
        agent = raw.strip()
        if not agent or any(marker in agent for marker in PLACEHOLDER_MARKERS):
            continue
        plugin, _, bare = agent.rpartition(":")
        candidates = (
            [REPO_ROOT / "plugins" / plugin / "agents" / f"{bare}.md"]
            if plugin
            else list(REPO_ROOT.glob(f"plugins/denubis-*/agents/{bare}.md"))
        )
        if not any(c.exists() for c in candidates):
            broken.append(agent)
    assert not broken, (
        f"{skill.rel} dispatches agents that do not exist: {sorted(set(broken))}"
    )


def test_documentation_links_reach_a_tracked_file_and_heading() -> None:
    broken = broken_links(REPO_ROOT, "docs/*.md", ":(glob)*.md")
    assert not broken, "broken documentation links:\n" + "\n".join(broken)


@pytest.fixture
def documentation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A repository whose `docs/guide.md` can link to a page, a folder and a script."""
    # A commit hook exports GIT_DIR and GIT_INDEX_FILE, which name the real repository.
    for name in [name for name in os.environ if name.startswith("GIT_")]:
        monkeypatch.delenv(name)
    for name, text in {
        "docs/deep/page.md": "# Page\n\n## The `run` step: *twice*\n\n## Notes\n\n"
        '## Notes\n\n```text\n## Example\n```\n\n<a id="fixed"></a>\n',
        "docs/a page (old).md": "# Old\n",
        "tool.py": "",
    }.items():
        file = tmp_path / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    (tmp_path / "docs/draft.md").write_text("# Draft\n", encoding="utf-8")
    return tmp_path


def guide_faults(documentation: Path, text: str) -> list[str]:
    (documentation / "docs/guide.md").write_text(text, encoding="utf-8")
    subprocess.run(["git", "add", "docs/guide.md"], cwd=documentation, check=True)
    return broken_links(documentation, "docs/*.md")


@pytest.mark.parametrize(
    ("text", "fault"),
    [
        ("[gone](deep/gone.md)", "docs/guide.md:1 deep/gone.md: no such tracked file"),
        ("[mine](draft.md)", "docs/guide.md:1 draft.md: no such tracked file"),
        ("[out](../../x.md)", "docs/guide.md:1 ../../x.md: no such tracked file"),
        ("[line](../tool.py:3)", "docs/guide.md:1 ../tool.py:3: no such tracked file"),
        ("[a]\n\n[a]: gone.md", "docs/guide.md:3 gone.md: no such tracked file"),
        ("one\n[two\nlines](gone.md)", "docs/guide.md:3 gone.md: no such tracked file"),
        ("> [quoted](gone.md)", "docs/guide.md:1 gone.md: no such tracked file"),
        (
            "[part](deep/page.md#gone)",
            "docs/guide.md:1 deep/page.md#gone: no such heading",
        ),
        ("[here](#gone)", "docs/guide.md:1 #gone: no such heading"),
        (
            "[example](deep/page.md#example)",
            "docs/guide.md:1 deep/page.md#example: no such heading",
        ),
        (f"<{PAGE}gone.md>", f"docs/guide.md:1 {PAGE}gone.md: no such tracked file"),
        (
            f"[site]({PAGE}docs/deep/page.md#gone)",
            f"docs/guide.md:1 {PAGE}docs/deep/page.md#gone: no such heading",
        ),
    ],
)
def test_a_broken_link_names_its_file_line_and_target(
    documentation: Path, text: str, fault: str
) -> None:
    assert guide_faults(documentation, text) == [fault]


@pytest.mark.parametrize(
    "text",
    [
        "[page](deep/page.md), [folder](deep/) and [script](../tool.py#L3)",
        "[old](<a page (old).md>) and [encoded](a%20page%20(old).md)",
        "[step](deep/page.md#the-run-step-twice)",
        "[second](deep/page.md#notes-1) and [fixed](deep/page.md#fixed)",
        "# Usage\n[here](#usage)",
        "[site](https://example.org/x.md#y), [mail](mailto:a@b.org), [log](/var/log)",
        f"<{PAGE}docs/deep/page.md#notes> and <https://example.org/x.md#y>",
        "`[code](gone.md)`",
        "- step\n\n      ```markdown\n      [theirs](gone.md)\n      ```",
    ],
)
def test_a_working_link_or_an_example_is_not_reported(
    documentation: Path, text: str
) -> None:
    assert guide_faults(documentation, text) == []


def test_a_selection_without_files_is_an_error(documentation: Path) -> None:
    with pytest.raises(subprocess.CalledProcessError):
        broken_links(documentation, "docs/*.md", "guides/*.md")
