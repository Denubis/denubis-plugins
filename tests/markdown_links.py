"""Find the links in Markdown, and the ones that lead nowhere in a repository.

Fenced blocks and inline code are examples, so nothing in them is a link.
"""

import os
import re
import subprocess
from collections import Counter
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import unquote

if TYPE_CHECKING:
    from collections.abc import Iterator

FENCED = re.compile(r"^ *(`{3,}|~{3,}).*?^ *\1[`~]*$", re.M | re.S)
CODE_SPAN = re.compile(r"`[^`\n]+`")
DESTINATION = r"(?:<([^>\n]+)>|((?:[^\s()<>]|\([^\s()]*\))+))"
LINK = re.compile(
    rf"\]\(\s*{DESTINATION}"  # [text](target)
    rf"|^ *\[[^\]\n]+\]: *{DESTINATION}"  # [label]: target
    r"|<([a-z][a-z0-9+.-]*:[^\s<>]+)>",  # <https://target>
    re.M | re.IGNORECASE,
)
REPOSITORY_PAGE = re.compile(
    r"https://github\.com/denubis/denubis-plugins/(?:blob|tree)/main/(.+)",
    re.IGNORECASE,
)
# An address or an absolute path. No dot in the scheme, so `tool.py:3` is relative.
NOT_RELATIVE = re.compile(r"[a-z][a-z0-9+-]*:|/", re.IGNORECASE)
HEADING = re.compile(r"^ {0,3}#{1,6}[ \t]+(.+?)(?:[ \t]+#+)?[ \t]*$", re.M)
HTML_ANCHOR = re.compile(r"""<[^>]*\b(?:id|name)=["']([^"']+)["']""")


def blank(pattern: re.Pattern[str], text: str) -> str:
    """Remove each match, keeping its line breaks so that line numbers hold."""
    return pattern.sub(lambda match: "\n" * match[0].count("\n"), text)


def without_examples(text: str) -> str:
    return blank(CODE_SPAN, blank(FENCED, text))


def links(text: str) -> Iterator[tuple[int, str]]:
    """Give the line and the target of every link, link definition and autolink."""
    prose = without_examples(text)
    for match in LINK.finditer(prose):
        group = match.lastindex or 0
        yield prose.count("\n", 0, match.start(group)) + 1, match[group]


@cache
def anchors(document: Path) -> frozenset[str]:
    """The fragments GitHub gives a document's headings, and its own HTML anchors."""
    text = document.read_text(encoding="utf-8")
    found = set(HTML_ANCHOR.findall(without_examples(text)))
    seen = Counter[str]()
    for heading in HEADING.findall(blank(FENCED, text)):
        title = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading)
        slug = re.sub(r"[^\w\- ]", "", title.lower()).replace(" ", "-")
        found.add(f"{slug}-{seen[slug]}" if seen[slug] else slug)
        seen[slug] += 1
    return frozenset(found)


def tracked_files(root: Path, *pathspecs: str) -> list[Path]:
    """The files Git tracks under `root`, without any deleted since.

    A pathspec that matches nothing is an error, so no check passes for want of files.
    """
    listing = subprocess.run(
        ["git", "ls-files", "-z", "--error-unmatch", "--", *pathspecs],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    ).stdout
    paths = [root / name for name in listing.split("\0") if name]
    return [path for path in paths if path.is_file()]


@cache
def cloned_paths(root: Path) -> frozenset[Path]:
    """Every file and folder that a clone of the repository has."""
    files = tracked_files(root)
    folders = {folder for file in files for folder in file.parents}
    return frozenset(folders.difference(root.parents).union(files))


def destination(root: Path, document: Path, target: str) -> Path | None:
    """Where in the repository a target leads, or None if it is an address elsewhere."""
    path = unquote(target.partition("#")[0])
    if page := REPOSITORY_PAGE.fullmatch(path):
        place = root / page[1]
    elif NOT_RELATIVE.match(path):
        return None
    else:
        place = document.parent / path if path else document
    return Path(os.path.normpath(place))


def link_fault(root: Path, document: Path, target: str) -> str | None:
    """Why a target leads nowhere, or None if it works or is an address elsewhere."""
    place = destination(root, document, target)
    if place is None:
        return None
    if place not in cloned_paths(root):
        return "no such tracked file"
    fragment = unquote(target.partition("#")[2])
    if fragment and place.suffix == ".md" and fragment not in anchors(place):
        return "no such heading"
    return None


def broken_links(root: Path, *pathspecs: str) -> list[str]:
    """Report each link into the repository that reaches no tracked file or heading."""
    return [
        f"{document.relative_to(root)}:{line} {target}: {fault}"
        for document in tracked_files(root, *pathspecs)
        for line, target in links(document.read_text(encoding="utf-8"))
        if (fault := link_fault(root, document, target))
    ]
