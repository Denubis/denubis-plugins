#!/usr/bin/env python3
# /// script
# requires-python = ">=3.14"
# dependencies = []
# [tool.ty.environment]
# python-version = "3.14"
# ///

"""Alarm when always-on agent instructions exceed their agreed budget."""

import argparse
import ast
import json
import os
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Any

LINE_LIMIT = 200
BYTE_LIMIT = 32_768
DEFAULT_CODEX_PROJECT_LIMIT = 32_768
CLAUDE_FILES = ("CLAUDE.md", ".claude/CLAUDE.md", "CLAUDE.local.md")
CLAUDE_FALLBACK_FILES = ("AGENTS.md", ".claude/AGENTS.md")
CLAUDE_IMPORT_DEPTH = 4
CLAUDE_IMPORT_PATTERN = re.compile(r"(?<![\w`])@([~/\.\w-][^\s`]*)")


@dataclass(frozen=True)
class InstructionSource:
    """One non-empty instruction file expected in startup context."""

    path: Path
    scope: str
    lines: int
    bytes: int


@dataclass(frozen=True)
class BudgetReport:
    """Measured provider instruction load and its two policy decisions."""

    provider: str
    sources: tuple[InstructionSource, ...]
    project_bytes: int
    project_limit: int

    @property
    def total_lines(self) -> int:
        return sum(source.lines for source in self.sources)

    @property
    def total_bytes(self) -> int:
        return sum(source.bytes for source in self.sources)

    @property
    def over_line_limit(self) -> bool:
        return self.total_lines > LINE_LIMIT

    @property
    def over_byte_limit(self) -> bool:
        return self.total_bytes > BYTE_LIMIT

    @property
    def within_limits(self) -> bool:
        return not self.over_line_limit and not self.over_byte_limit

    @property
    def project_truncated(self) -> bool:
        return self.provider == "codex" and self.project_bytes > self.project_limit


def _read_source(path: Path, scope: str) -> InstructionSource | None:
    try:
        data = path.read_bytes()
    except FileNotFoundError, IsADirectoryError, PermissionError:
        return None
    if not data.strip():
        return None
    return InstructionSource(
        path=path,
        scope=scope,
        lines=len(data.splitlines()),
        bytes=len(data),
    )


def _directories(project_root: Path, cwd: Path) -> tuple[Path, ...]:
    project_root = project_root.resolve()
    cwd = cwd.resolve()
    try:
        relative = cwd.relative_to(project_root)
    except ValueError:
        return (cwd,)
    directories = [project_root]
    cursor = project_root
    for part in relative.parts:
        cursor /= part
        directories.append(cursor)
    return tuple(directories)


def _first_non_empty(paths: tuple[Path, ...], scope: str) -> InstructionSource | None:
    for path in paths:
        source = _read_source(path, scope)
        if source is not None:
            return source
    return None


def _is_path_scoped_rule(path: Path) -> bool:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError, IsADirectoryError, PermissionError, UnicodeDecodeError:
        return False
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return False
    for line in lines[1:]:
        if line.strip() == "---":
            return False
        if line.startswith("paths:"):
            return True
    return False


def _rule_candidates(root: Path, scope: str) -> list[tuple[Path, str]]:
    rules_root = root / "rules"
    if not rules_root.is_dir():
        return []
    return [
        (path, scope)
        for path in sorted(rules_root.rglob("*.md"))
        if not _is_path_scoped_rule(path)
    ]


def _import_references(text: str) -> list[str]:
    """List the @path references outside fenced blocks and inline code."""
    references: list[str] = []
    in_fence = False
    for line in text.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            in_fence = not in_fence
        elif not in_fence:
            visible = re.sub(r"`[^`]*`", "", line)
            references.extend(CLAUDE_IMPORT_PATTERN.findall(visible))
    return [reference.rstrip(",.;:)") for reference in references]


def _import_path(reference: str, base: Path, home: Path) -> Path:
    """Resolve ~/ against home and the rest against base, which absolute paths skip."""
    if reference.startswith("~/"):
        return home / reference[2:]
    return base / reference


def _claude_imports(source: InstructionSource, home: Path) -> tuple[Path, ...]:
    try:
        text = source.path.read_text(encoding="utf-8")
    except FileNotFoundError, IsADirectoryError, PermissionError, UnicodeDecodeError:
        return ()
    return tuple(
        _import_path(reference, source.path.parent, home)
        for reference in _import_references(text)
    )


def _expand_claude_imports(
    initial: tuple[InstructionSource, ...],
    home: Path,
) -> tuple[InstructionSource, ...]:
    expanded: list[InstructionSource] = []
    seen: set[Path] = set()

    def visit(source: InstructionSource, depth: int) -> None:
        resolved = source.path.resolve()
        if resolved in seen:
            return
        seen.add(resolved)
        expanded.append(source)
        if depth >= CLAUDE_IMPORT_DEPTH:
            return
        for path in _claude_imports(source, home):
            imported = _read_source(path, source.scope)
            if imported is not None:
                visit(imported, depth + 1)

    for source in initial:
        visit(source, 0)
    return tuple(expanded)


def _claude_project_names(
    directories: tuple[Path, ...], user_file: Path
) -> tuple[str, ...]:
    """The names Claude Code reads: AGENTS.md only where no CLAUDE.md is on the path.

    `user_file`, the user's own CLAUDE.md, does not count, though a project below the
    home directory has it on its path.
    """
    own = user_file.resolve()
    for directory in directories:
        for name in CLAUDE_FILES:
            path = directory / name
            if path.is_file() and path.resolve() != own:
                return CLAUDE_FILES
    return CLAUDE_FALLBACK_FILES


def _claude_sources(
    cwd: Path,
    home: Path,
    project_root: Path,
    config_root: Path | None,
) -> tuple[InstructionSource, ...]:
    config_root = config_root or home / ".claude"
    user_file = config_root / "CLAUDE.md"
    candidates: list[tuple[Path, str]] = [(user_file, "global")]
    candidates.extend(_rule_candidates(config_root, "global"))
    directories = _directories(project_root, cwd)
    names = _claude_project_names(directories, user_file)
    for directory in directories:
        candidates.extend((directory / name, "project") for name in names)
        candidates.extend(_rule_candidates(directory / ".claude", "project"))

    sources: list[InstructionSource] = []
    seen: set[Path] = set()
    for path, scope in candidates:
        resolved = path.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        source = _read_source(path, scope)
        if source is not None:
            sources.append(source)
    return _expand_claude_imports(tuple(sources), home)


@dataclass(frozen=True)
class _CodexConfig:
    """Relevant top-level settings read from Codex's config.toml."""

    project_limit: int = DEFAULT_CODEX_PROJECT_LIMIT
    fallback_filenames: tuple[str, ...] = ()
    developer_instructions: str | None = None


def _codex_sources(
    cwd: Path,
    home: Path,
    project_root: Path,
    config_root: Path | None,
    codex_config: _CodexConfig,
) -> tuple[InstructionSource, ...]:
    config_root = config_root or home / ".codex"
    sources: list[InstructionSource] = []
    if (
        codex_config.developer_instructions is not None
        and codex_config.developer_instructions.strip()
    ):
        data = codex_config.developer_instructions.encode("utf-8")
        sources.append(
            InstructionSource(
                path=config_root / "config.toml#developer_instructions",
                scope="global",
                lines=len(data.splitlines()),
                bytes=len(data),
            )
        )
    global_source = _first_non_empty(
        (
            config_root / "AGENTS.override.md",
            config_root / "AGENTS.md",
        ),
        "global",
    )
    if global_source is not None:
        sources.append(global_source)

    for directory in _directories(project_root, cwd):
        source = _first_non_empty(
            tuple(
                [
                    directory / "AGENTS.override.md",
                    directory / "AGENTS.md",
                ]
                + [directory / name for name in codex_config.fallback_filenames]
            ),
            "project",
        )
        if source is not None:
            sources.append(source)
    return tuple(sources)


def _decode_basic_string(raw_literal: str, fallback: str) -> str | None:
    try:
        value = ast.literal_eval(raw_literal)
    except SyntaxError, ValueError:
        return fallback
    return value if isinstance(value, str) else None


def _parse_multiline_string(
    text: str,
    pos: int,
    delimiter: str,
    *,
    is_literal: bool,
) -> tuple[str | None, int]:
    if text.startswith("\r\n", pos):
        pos += 2
    elif text.startswith("\n", pos):
        pos += 1
    if is_literal:
        end = text.find(delimiter, pos)
        return (None, len(text)) if end == -1 else (text[pos:end], end + 3)
    cursor = pos
    while cursor < len(text):
        if text[cursor] == "\\":
            cursor += 2
            continue
        if text.startswith('"""', cursor):
            body = text[pos:cursor]
            return _decode_basic_string('"""' + body + '"""', body), cursor + 3
        cursor += 1
    return None, len(text)


def _parse_singleline_string(
    text: str,
    start: int,
    *,
    is_literal: bool,
) -> tuple[str | None, int]:
    pos = start + 1
    line_end = text.find("\n", pos)
    if line_end == -1:
        line_end = len(text)
    if is_literal:
        end = text.find("'", pos, line_end)
        return (None, line_end) if end == -1 else (text[pos:end], end + 1)
    cursor = pos
    while cursor < line_end:
        if text[cursor] == "\\":
            cursor += 2
            continue
        if text[cursor] == '"':
            return (
                _decode_basic_string(text[start : cursor + 1], text[pos:cursor]),
                cursor + 1,
            )
        cursor += 1
    return None, line_end


def _parse_fallback_string(text: str, start: int) -> tuple[str | None, int]:
    """Parse a TOML basic or literal string (single- or multi-line) at `start`."""
    for delimiter, is_literal in (
        ('"""', False),
        ("'''", True),
        ('"', False),
        ("'", True),
    ):
        if text.startswith(delimiter, start):
            if len(delimiter) == 3:
                return _parse_multiline_string(
                    text, start + 3, delimiter, is_literal=is_literal
                )
            return _parse_singleline_string(text, start, is_literal=is_literal)
    return None, start


def _line_end(text: str, pos: int) -> int:
    newline = text.find("\n", pos)
    return len(text) if newline == -1 else newline


# Marks a setting with no usable value. None is a literal that a line can hold.
_UNREADABLE = object()


def _read_string(text: str, start: int) -> tuple[Any, int]:
    """Read a quoted string, which may span lines; return it and where it ends."""
    while text.startswith((" ", "\t"), start):
        start += 1
    value, end = _parse_fallback_string(text, start)
    return _UNREADABLE if value is None else value, end


def _read_line_literal(text: str, start: int) -> tuple[Any, int]:
    """Read the rest of the line as a literal; return it and where the line ends."""
    end = _line_end(text, start)
    try:
        return ast.literal_eval(text[start:end].split("#", 1)[0].strip()), end
    except SyntaxError, ValueError:
        return _UNREADABLE, end


_FALLBACK_READERS = {
    "developer_instructions": _read_string,
    "project_doc_max_bytes": _read_line_literal,
    "project_doc_fallback_filenames": _read_line_literal,
}


def _fallback_codex_config(text: str) -> dict[str, Any]:
    """Read the measured top-level settings from a config that tomllib rejects."""
    values: dict[str, Any] = {}
    pos = 0
    while pos < len(text):
        line = text[pos : _line_end(text, pos)]
        if line.lstrip().startswith("["):
            break
        raw_key, equals, _ = line.partition("=")
        key = raw_key.strip()
        end = pos
        if equals and key in _FALLBACK_READERS:
            value, end = _FALLBACK_READERS[key](text, pos + len(raw_key) + len(equals))
            if value is not _UNREADABLE:
                values[key] = value
        pos = _line_end(text, end) + 1
    return values


def _codex_config(config_root: Path) -> _CodexConfig:
    path = config_root / "config.toml"
    try:
        text = path.read_bytes().decode("utf-8")
    except FileNotFoundError, IsADirectoryError, PermissionError, UnicodeDecodeError:
        return _CodexConfig()
    try:
        values = tomllib.loads(text)
    except ValueError:
        values = _fallback_codex_config(text)
    configured_limit = values.get(
        "project_doc_max_bytes",
        DEFAULT_CODEX_PROJECT_LIMIT,
    )
    configured_fallbacks = values.get("project_doc_fallback_filenames", [])
    configured_developer_instructions = values.get("developer_instructions")
    project_limit = (
        configured_limit
        if isinstance(configured_limit, int)
        and not isinstance(configured_limit, bool)
        and configured_limit >= 0
        else DEFAULT_CODEX_PROJECT_LIMIT
    )
    fallbacks = (
        tuple(name for name in configured_fallbacks if isinstance(name, str) and name)
        if isinstance(configured_fallbacks, list)
        else ()
    )
    developer_instructions = (
        configured_developer_instructions
        if isinstance(configured_developer_instructions, str)
        and configured_developer_instructions.strip()
        else None
    )
    return _CodexConfig(
        project_limit=project_limit,
        fallback_filenames=fallbacks,
        developer_instructions=developer_instructions,
    )


def inspect_instruction_budget(
    *,
    provider: str,
    cwd: Path,
    home: Path,
    project_root: Path,
    config_root: Path | None = None,
    project_limit: int | None = None,
) -> BudgetReport:
    """Measure applicable global and project files as one policy budget."""

    if provider == "claude":
        sources = _claude_sources(cwd, home, project_root, config_root)
        resolved_project_limit = project_limit or DEFAULT_CODEX_PROJECT_LIMIT
    elif provider == "codex":
        resolved_config_root = config_root or home / ".codex"
        codex_config = _codex_config(resolved_config_root)
        resolved_project_limit = (
            codex_config.project_limit if project_limit is None else project_limit
        )
        sources = _codex_sources(
            cwd,
            home,
            project_root,
            resolved_config_root,
            codex_config,
        )
    else:
        raise ValueError(f"unsupported provider: {provider}")
    return BudgetReport(
        provider=provider,
        sources=sources,
        project_bytes=sum(
            source.bytes for source in sources if source.scope == "project"
        ),
        project_limit=resolved_project_limit,
    )


def warning_output(report: BudgetReport) -> dict[str, str] | None:
    """Return a visible advisory without adding more model instructions."""

    if report.within_limits and not report.project_truncated:
        return None
    source_summary = ", ".join(
        f"{source.path} ({source.lines:,} lines, {source.bytes:,} bytes)"
        for source in report.sources
    )
    if report.within_limits:
        message = f"Always-on {report.provider} instructions risk truncation."
    else:
        message = (
            f"Always-on {report.provider} instruction budget exceeded: "
            f"{report.total_lines:,} lines and {report.total_bytes:,} bytes across "
            f"{len(report.sources)} file(s); limits are {LINE_LIMIT:,} lines and "
            f"{BYTE_LIMIT:,} bytes for the combined global + local chain."
        )
    if report.project_truncated:
        message += (
            f" Codex's project chain is {report.project_bytes:,} bytes, above its "
            f"configured {report.project_limit:,}-byte loader limit; "
            "later project instructions can be truncated."
        )
    message += f" Sources: {source_summary}."
    return {"systemMessage": message}


def _git_root(cwd: Path) -> Path:
    result = subprocess.run(
        ["git", "-C", str(cwd), "rev-parse", "--show-toplevel"],
        capture_output=True,
        text=True,
        timeout=5,
        check=False,
    )
    if result.returncode == 0 and result.stdout.strip():
        return Path(result.stdout.strip())
    return cwd


def _runtime_report(provider: str, cwd: Path) -> BudgetReport:
    home = Path.home()
    if provider == "claude":
        config_root = Path(os.environ.get("CLAUDE_CONFIG_DIR", home / ".claude"))
        project_root = Path(cwd.anchor)
    else:
        config_root = Path(os.environ.get("CODEX_HOME", home / ".codex"))
        project_root = _git_root(cwd)
    return inspect_instruction_budget(
        provider=provider,
        cwd=cwd,
        home=home,
        project_root=project_root,
        config_root=config_root,
    )


def _arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    parser.add_argument("--provider", choices=("claude", "codex"), required=True)
    return parser.parse_args()


def main() -> None:
    arguments = _arguments()
    try:
        payload = json.load(sys.stdin)
        payload_cwd = payload.get("cwd") if isinstance(payload, dict) else None
        cwd = Path(payload_cwd) if isinstance(payload_cwd, str) else Path.cwd()
        output = warning_output(_runtime_report(arguments.provider, cwd))
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        output = {
            "systemMessage": (
                f"Instruction budget guard could not inspect the startup chain: {error}"
            )
        }
    if output is not None:
        json.dump(output, sys.stdout)


if __name__ == "__main__":
    main()
