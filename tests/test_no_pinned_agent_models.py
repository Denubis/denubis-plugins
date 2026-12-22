"""Nothing shipped here fixes an agent to one release of a model.

Brian, 2026-12-22, told that an agent was fixed to Opus 5.5: "yes, that's not
acceptable. no hardcoded agents" (docs/architecture/decisions/
2026-12-22-bbs-no-pinned-agent-models.md). An agent definition names a family, and a
program that starts an agent finds the family's latest release when it runs. Comments,
docstrings, documents and tests may name a release as evidence.
"""

import ast
import re
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
RELEASE = re.compile(
    r"gpt-\d[\w.-]*"
    r"|claude-(?:\d[\w.-]*-)?(?:opus|sonnet|haiku|fable)-\d[\w.-]*"
    r"|gemini-(?:\d[\w.]*-[a-z][\w.-]*|[a-z]+(?:-[a-z]+)*-\d[\w.-]*)",
    re.IGNORECASE,
)
# Used only when no Codex catalogue can be read, and reported when it is (ADR 0027).
FALLBACK = (
    "plugins/denubis-external-agents/src/denubis_supervision/codex_defaults.py",
    "FALLBACK_MODEL",
)

# What opens a whole-line comment in each kind of program read line by line. JSON has
# none. A program without a suffix is a script with a `#!` line.
LINE_COMMENT = {
    "": "#",
    ".sh": "#",
    ".toml": "#",
    ".js": "//",
    ".mjs": "//",
    ".ts": "//",
    ".tsx": "//",
    ".json": None,
}


def python_releases(source: str, *, exempt: str | None = None) -> list[str]:
    """Releases named in string literals, outside docstrings and one named constant."""
    tree = ast.parse(source)
    skipped = {
        id(node.value)
        for node in ast.walk(tree)
        if isinstance(node, ast.Expr)
        or (
            isinstance(node, ast.Assign)
            and [ast.unparse(target) for target in node.targets] == [exempt]
        )
    }
    return [
        name
        for node in ast.walk(tree)
        if isinstance(node, ast.Constant)
        and isinstance(node.value, str)
        and id(node) not in skipped
        for name in RELEASE.findall(node.value)
    ]


def _without_block_comments(source: str) -> str:
    """Drop each `/* */` comment that opens a line, keeping any code after it."""
    kept = []
    in_comment = False
    for line in source.splitlines():
        text = line
        if in_comment or line.lstrip().startswith("/*"):
            _, closed, text = line.partition("*/")
            in_comment = not closed
        kept.append(text)
    return "\n".join(kept)


def line_releases(source: str, suffix: str) -> list[str]:
    """Releases named outside comments that open a line, by the file's own syntax."""
    comment = LINE_COMMENT[suffix]
    if comment == "//":
        source = _without_block_comments(source)
    return [
        name
        for line in source.splitlines()
        if comment is None or not line.lstrip().startswith(comment)
        for name in RELEASE.findall(line)
    ]


def _shipped() -> list[str]:
    listed = subprocess.run(
        ["git", "ls-files", "--", "plugins", "scripts"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.splitlines()
    return [
        path
        for path in listed
        if not {"tests", "docs"} & set(Path(path).parts) and (ROOT / path).is_file()
    ]


def _is_program(path: str) -> bool:
    suffix = Path(path).suffix
    if suffix:
        return suffix == ".py" or suffix in LINE_COMMENT
    return (ROOT / path).read_bytes().startswith(b"#!")


SHIPPED = _shipped()
AGENTS = [
    path for path in SHIPPED if re.fullmatch(r"plugins/[^/]+/agents/.+\.md", path)
]
PROGRAMS = [path for path in SHIPPED if _is_program(path)]


@pytest.mark.parametrize("path", AGENTS)
def test_an_agent_definition_names_a_family(path: str) -> None:
    text = (ROOT / path).read_text(encoding="utf-8")
    model = str(yaml.safe_load(text.split("---\n")[1]).get("model", "inherit"))
    assert not re.search(r"\d", model), f"{path} is fixed to {model}"


@pytest.mark.parametrize("path", PROGRAMS)
def test_a_program_names_no_release(path: str) -> None:
    source = (ROOT / path).read_text(encoding="utf-8")
    exempt = FALLBACK[1] if path == FALLBACK[0] else None
    found = (
        python_releases(source, exempt=exempt)
        if path.endswith(".py")
        else line_releases(source, Path(path).suffix)
    )
    assert found == [], f"{path} is fixed to {', '.join(found)}"


@pytest.mark.parametrize(
    "name",
    [
        "gpt-6.1-terra",
        "gpt-7",
        "claude-opus-5-5",
        "claude-haiku-4-5-20251001",
        "gemini-4-hydrogen-xhigh",
        "gemini-live-1",
    ],
)
def test_a_release_is_recognised_wherever_a_program_names_it(name: str) -> None:
    assert python_releases(f'start({{"model": "{name}"}})')
    assert python_releases(f'run("codex --model {name}")')
    assert line_releases(f"codex --model {name}", ".sh")
    assert line_releases(f"  *) MODEL={name} ;;", ".sh")
    assert line_releases(f"  model: '{name}',", ".ts")
    assert line_releases(f'  "model": "{name}"', ".json")


@pytest.mark.parametrize("name", ["opus", "sonnet", "inherit", "-terra", "gemini-5h"])
def test_a_family_or_a_quota_name_is_not_a_release(name: str) -> None:
    assert python_releases(f'start({{"model": "{name}"}})') == []
    assert line_releases(f"  model: '{name}',", ".ts") == []


def test_evidence_in_comments_and_docstrings_is_not_a_pin() -> None:
    assert python_releases('"""Seen on gpt-6."""\nx = 1  # gpt-6.1-sol\n') == []
    assert line_releases("# seen on gpt-6\n  # and claude-opus-5\n", ".sh") == []
    assert line_releases("// gpt-6\n/**\n * gpt-6\n   gpt-6\n */\n", ".ts") == []


def test_code_beside_a_block_comment_is_still_read() -> None:
    assert line_releases("/* note */ run('gpt-7')\n", ".ts") == ["gpt-7"]
    assert line_releases("/*\n gpt-6 */ run('gpt-7')\n", ".ts") == ["gpt-7"]


def test_the_scan_reaches_shipped_agents_and_programs() -> None:
    """An empty file list would leave the two scans above with nothing to fail on."""
    assert "plugins/denubis-basic-agents/agents/deep-judgment.md" in AGENTS
    assert FALLBACK[0] in PROGRAMS
    assert (
        "plugins/denubis-external-agents/skills/codex-peer-review/codex-peer-review.sh"
        in PROGRAMS
    )
