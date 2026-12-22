#!/usr/bin/env python3
"""Compile, budget-check, diff, and install global instructions across harnesses."""

import argparse
import difflib
import json
import re
import sys
import tempfile
import tomllib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

import tomlkit

MAX_CORE_LINES = 80
MAX_COMPILED_LINES = 120
MAX_COMPILED_BYTES = 12_288
CODEX_AGENTS_DELIMITER = "<!-- AGENTS.md -->"
CODEX_REQUIRED_DOC_FALLBACK = "CLAUDE.md"

_NEGATION_PREFIX = re.compile(
    r"\b(?:do not|don't|never|avoid|not)\s+$",
    re.IGNORECASE,
)

_CODEX_BANNED_PATTERNS: tuple[tuple[str, tuple[re.Pattern[str], ...]], ...] = (
    (
        "withdrawn_terra_pre_ask",
        (
            re.compile(r"\bquestion_history\b", re.IGNORECASE),
            re.compile(
                r"\bterra\b.{0,80}\b(?:pre-?ask|before asking)\b"
                r"|\b(?:pre-?ask|before asking)\b.{0,80}\bterra\b",
                re.IGNORECASE | re.DOTALL,
            ),
            re.compile(
                r"\bcc-search-chats\b.{0,80}\bbefore asking\b"
                r"|\bbefore asking\b.{0,80}\bcc-search-chats\b",
                re.IGNORECASE | re.DOTALL,
            ),
            re.compile(r"\bsynchronous\s+pre-?ask\b", re.IGNORECASE),
        ),
    ),
    (
        "legacy_brevity_pressure",
        (
            re.compile(
                r"(?:(?:^|[.;:!?\n]\s*|[-*]\s+)(?:always\s+|please\s+)?"
                r"be concise\b"
                r"|\bbe concise\b.{0,30}\b(?:responses?|answers?|replies|output)\b)",
                re.IGNORECASE,
            ),
            re.compile(
                r"\bkeep (?:your )?(?:responses?|answers?|replies|output) "
                r"(?:brief|short|concise)\b",
                re.IGNORECASE,
            ),
            re.compile(r"\bdefault to (?:brief|short|concise)\b", re.IGNORECASE),
            re.compile(
                r"\bprefer (?:brief|short|concise) (?:responses?|answers?|replies)\b",
                re.IGNORECASE,
            ),
        ),
    ),
)

_GEMINI_BANNED_PATTERNS: tuple[tuple[str, tuple[re.Pattern[str], ...]], ...] = (
    (
        "inline_context7_block",
        (re.compile(r"<!--\s*context7\s*-->", re.IGNORECASE),),
    ),
)


@dataclass(frozen=True)
class CompiledInstructions:
    """Compiled instruction artifacts for all target harnesses."""

    shared_core: str
    claude: str
    codex_developer_instructions: str
    codex_agents: str
    gemini: str


@dataclass(frozen=True)
class BudgetViolation:
    """A single budget or banned-pattern breach."""

    target: str
    reason: str

    def format(self) -> str:
        return f"{self.target}: {self.reason}"


def _normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _join_sections(core: str, overlay: str) -> str:
    core_clean = _normalize_newlines(core).strip("\n")
    overlay_norm = _normalize_newlines(overlay).strip("\n")
    overlay_clean = overlay_norm if overlay_norm.strip() else ""

    if core_clean and overlay_clean:
        return f"{core_clean}\n\n{overlay_clean}\n"
    if core_clean:
        return f"{core_clean}\n"
    if overlay_clean:
        return f"{overlay_clean}\n"
    return ""


def _split_codex_overlay(codex_overlay: str) -> tuple[str, str]:
    normalized = _normalize_newlines(codex_overlay)
    lines = normalized.splitlines()
    for idx, line in enumerate(lines):
        if line.strip() == CODEX_AGENTS_DELIMITER:
            dev_part = "\n".join(lines[:idx])
            agents_raw = "\n".join(lines[idx + 1 :]).strip("\n")
            agents_part = f"{agents_raw}\n" if agents_raw.strip() else ""
            return dev_part, agents_part
    return normalized, ""


def compile_sources(
    shared_core: str,
    claude_overlay: str,
    codex_overlay: str,
    gemini_overlay: str,
) -> CompiledInstructions:
    """Compile Shared Core and overlays into per-harness artifacts."""
    core_norm = _normalize_newlines(shared_core)
    codex_dev_overlay, codex_agents = _split_codex_overlay(codex_overlay)
    return CompiledInstructions(
        shared_core=core_norm,
        claude=_join_sections(core_norm, claude_overlay),
        codex_developer_instructions=_join_sections(core_norm, codex_dev_overlay),
        codex_agents=codex_agents,
        gemini=_join_sections(core_norm, gemini_overlay),
    )


def load_and_compile(source_dir: Path) -> CompiledInstructions:
    """Read required source files from source_dir and compile them."""
    required = {
        "shared_core": source_dir / "shared-core.md",
        "claude": source_dir / "overlays" / "claude.md",
        "codex": source_dir / "overlays" / "codex.md",
        "gemini": source_dir / "overlays" / "gemini.md",
    }
    missing = [str(path) for path in required.values() if not path.is_file()]
    if missing:
        raise FileNotFoundError(
            "Missing required instruction source file(s): " + ", ".join(missing)
        )
    return compile_sources(
        shared_core=required["shared_core"].read_text(encoding="utf-8"),
        claude_overlay=required["claude"].read_text(encoding="utf-8"),
        codex_overlay=required["codex"].read_text(encoding="utf-8"),
        gemini_overlay=required["gemini"].read_text(encoding="utf-8"),
    )


def _line_count(text: str) -> int:
    return len(text.splitlines())


def _byte_count(text: str) -> int:
    return len(text.encode("utf-8"))


def _check_target_budget(
    target: str,
    lines: int,
    byte_size: int,
) -> list[BudgetViolation]:
    violations: list[BudgetViolation] = []
    if lines > MAX_COMPILED_LINES:
        violations.append(
            BudgetViolation(
                target=target,
                reason=(
                    f"{lines} lines ({byte_size} bytes) exceeds limit of "
                    f"{MAX_COMPILED_LINES} lines"
                ),
            )
        )
    if byte_size > MAX_COMPILED_BYTES:
        violations.append(
            BudgetViolation(
                target=target,
                reason=(
                    f"{byte_size} bytes ({lines} lines) exceeds limit of "
                    f"{MAX_COMPILED_BYTES} bytes"
                ),
            )
        )
    return violations


def _is_negated_match(text: str, match_start: int) -> bool:
    line_start = text.rfind("\n", 0, match_start) + 1
    prefix = text[line_start:match_start]
    return bool(_NEGATION_PREFIX.search(prefix))


def _matches_unnegated(text: str, pattern: re.Pattern[str]) -> bool:
    return any(
        not _is_negated_match(text, match.start()) for match in pattern.finditer(text)
    )


def _check_banned_patterns(
    target: str,
    text: str,
    rules: tuple[tuple[str, tuple[re.Pattern[str], ...]], ...],
) -> list[BudgetViolation]:
    violations: list[BudgetViolation] = []
    for name, patterns in rules:
        if any(_matches_unnegated(text, pattern) for pattern in patterns):
            violations.append(
                BudgetViolation(
                    target=target,
                    reason=f"matches banned pattern '{name}'",
                )
            )
    return violations


def validate_compiled(compiled: CompiledInstructions) -> list[BudgetViolation]:
    """Validate all aggressive line/byte budgets and banned stale patterns."""
    violations: list[BudgetViolation] = []

    core_lines = _line_count(compiled.shared_core)
    core_bytes = _byte_count(compiled.shared_core)
    if core_lines > MAX_CORE_LINES:
        violations.append(
            BudgetViolation(
                target="shared-core.md",
                reason=(
                    f"{core_lines} lines ({core_bytes} bytes) exceeds limit of "
                    f"{MAX_CORE_LINES} lines"
                ),
            )
        )

    violations.extend(
        _check_target_budget(
            "CLAUDE.md",
            _line_count(compiled.claude),
            _byte_count(compiled.claude),
        )
    )

    codex_lines = _line_count(compiled.codex_developer_instructions) + _line_count(
        compiled.codex_agents
    )
    codex_bytes = _byte_count(compiled.codex_developer_instructions) + _byte_count(
        compiled.codex_agents
    )
    violations.extend(
        _check_target_budget(
            "codex (codex-developer-instructions.md + AGENTS.md)",
            codex_lines,
            codex_bytes,
        )
    )

    violations.extend(
        _check_target_budget(
            "GEMINI.md",
            _line_count(compiled.gemini),
            _byte_count(compiled.gemini),
        )
    )

    codex_combined = f"{compiled.codex_developer_instructions}\n{compiled.codex_agents}"
    violations.extend(
        _check_banned_patterns("codex", codex_combined, _CODEX_BANNED_PATTERNS)
    )
    violations.extend(
        _check_banned_patterns("GEMINI.md", compiled.gemini, _GEMINI_BANNED_PATTERNS)
    )

    return violations


def format_metrics(compiled: CompiledInstructions) -> str:
    """Format human-readable line and byte metrics for all targets."""
    core_lines = _line_count(compiled.shared_core)
    core_bytes = _byte_count(compiled.shared_core)
    claude_lines = _line_count(compiled.claude)
    claude_bytes = _byte_count(compiled.claude)
    codex_dev_lines = _line_count(compiled.codex_developer_instructions)
    codex_dev_bytes = _byte_count(compiled.codex_developer_instructions)
    codex_agents_lines = _line_count(compiled.codex_agents)
    codex_agents_bytes = _byte_count(compiled.codex_agents)
    codex_total_lines = codex_dev_lines + codex_agents_lines
    codex_total_bytes = codex_dev_bytes + codex_agents_bytes
    gemini_lines = _line_count(compiled.gemini)
    gemini_bytes = _byte_count(compiled.gemini)

    return "\n".join(
        [
            f"shared-core.md: {core_lines}/{MAX_CORE_LINES} lines, {core_bytes} bytes",
            (
                f"CLAUDE.md: {claude_lines}/{MAX_COMPILED_LINES} lines, "
                f"{claude_bytes}/{MAX_COMPILED_BYTES} bytes"
            ),
            (
                f"codex (combined): {codex_total_lines}/{MAX_COMPILED_LINES} lines, "
                f"{codex_total_bytes}/{MAX_COMPILED_BYTES} bytes "
                f"(developer_instructions: {codex_dev_lines}L/{codex_dev_bytes}B, "
                f"AGENTS.md: {codex_agents_lines}L/{codex_agents_bytes}B)"
            ),
            (
                f"GEMINI.md: {gemini_lines}/{MAX_COMPILED_LINES} lines, "
                f"{gemini_bytes}/{MAX_COMPILED_BYTES} bytes"
            ),
        ]
    )


def _normalize_codex_fallbacks(raw: object) -> list[str]:
    if raw is None:
        return []
    if isinstance(raw, list) and all(isinstance(item, str) for item in raw):
        return list(raw)
    raise ValueError(
        "Existing config.toml project_doc_fallback_filenames must be a list of strings"
    )


def _expected_codex_fallbacks(existing: list[str]) -> list[str]:
    if CODEX_REQUIRED_DOC_FALLBACK in existing:
        return list(existing)
    return [*existing, CODEX_REQUIRED_DOC_FALLBACK]


def _managed_codex_settings(
    current: dict[str, object],
    developer_instructions: str,
) -> dict[str, object]:
    """Map every config.toml key the installer owns to the value it must hold."""
    existing_fallbacks = _normalize_codex_fallbacks(
        current.get("project_doc_fallback_filenames")
    )
    return {
        "developer_instructions": developer_instructions,
        "project_doc_fallback_filenames": _expected_codex_fallbacks(existing_fallbacks),
    }


def _apply_codex_settings(
    doc: tomlkit.TOMLDocument,
    settings: dict[str, object],
) -> None:
    """Set each value in doc, extending live arrays in place to keep their comments."""
    for key, value in settings.items():
        live = doc.get(key)
        if isinstance(value, str):
            doc[key] = tomlkit.string(value, multiline=True)
        elif isinstance(value, list) and isinstance(live, list):
            # value begins with live's own entries. Skip them by position, because
            # tomllib and tomlkit can read one entry as different text (CRLF as LF).
            live.extend(value[len(live) :])
        else:
            doc[key] = value


def _verify_codex_config(
    rendered: str,
    current: dict[str, object],
    settings: dict[str, object],
) -> None:
    """Raise ValueError unless rendered is current with exactly settings applied."""
    try:
        result = tomllib.loads(rendered)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"Rendered config.toml failed TOML round-trip: {exc}") from exc

    old_unrelated = {k: v for k, v in current.items() if k not in settings}
    new_unrelated = {k: v for k, v in result.items() if k not in settings}
    if old_unrelated != new_unrelated:
        raise ValueError("Rendered config.toml failed unrelated-key preservation check")

    for key, value in settings.items():
        if result.get(key) != value:
            raise ValueError(
                f"Rendered config.toml {key} mismatch after TOML round-trip"
            )


def update_codex_config_toml(
    original_text: str | None,
    developer_instructions: str,
) -> str:
    """Update managed Codex config.toml keys and verify round-trip fidelity."""
    text = original_text or ""
    try:
        current = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ValueError(f"Existing config.toml is invalid TOML: {exc}") from exc
    doc = tomlkit.parse(text)

    settings = _managed_codex_settings(current, developer_instructions)
    _apply_codex_settings(doc, settings)
    rendered = tomlkit.dumps(doc)
    _verify_codex_config(rendered, current, settings)
    return rendered


def write_atomic(target: Path, content: str) -> None:
    """Atomically write UTF-8 text to target via a temp file in the same directory."""
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=target.parent,
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(content)
            handle.flush()
        tmp_path.replace(target)
    except BaseException:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)
        raise


def write_out(compiled: CompiledInstructions, out_dir: Path) -> None:
    """Write all four compiled instruction files to out_dir."""
    out_dir.mkdir(parents=True, exist_ok=True)
    write_atomic(out_dir / "CLAUDE.md", compiled.claude)
    write_atomic(
        out_dir / "codex-developer-instructions.md",
        compiled.codex_developer_instructions,
    )
    write_atomic(out_dir / "AGENTS.md", compiled.codex_agents)
    write_atomic(out_dir / "GEMINI.md", compiled.gemini)


def _read_optional_text(path: Path) -> str:
    if not path.is_file():
        return ""
    return path.read_text(encoding="utf-8")


def _read_live_codex_developer_instructions(config_path: Path) -> str:
    if not config_path.is_file():
        return ""
    parsed = tomllib.loads(config_path.read_text(encoding="utf-8"))
    value = parsed.get("developer_instructions", "")
    return value if isinstance(value, str) else ""


def _read_codex_fallback_diff_pair(config_path: Path) -> tuple[str, str]:
    default_expected = f"{json.dumps([CODEX_REQUIRED_DOC_FALLBACK])}\n"
    if not config_path.is_file():
        return "", default_expected
    parsed = tomllib.loads(config_path.read_text(encoding="utf-8"))
    if "project_doc_fallback_filenames" not in parsed:
        return "", default_expected
    raw = parsed["project_doc_fallback_filenames"]
    if isinstance(raw, list) and all(isinstance(item, str) for item in raw):
        expected = _expected_codex_fallbacks(raw)
        return f"{json.dumps(raw)}\n", f"{json.dumps(expected)}\n"
    return f"{raw!r}\n", default_expected


def _unified_diff(label: str, live: str, compiled: str) -> str:
    if live == compiled:
        return ""
    lines = difflib.unified_diff(
        live.splitlines(keepends=True),
        compiled.splitlines(keepends=True),
        fromfile=f"live:{label}",
        tofile=f"compiled:{label}",
    )
    return "".join(lines)


def compute_diffs(compiled: CompiledInstructions, home_dir: Path) -> list[str]:
    """Return unified diffs for every live target that differs from compiled output."""
    claude_path = home_dir / ".claude" / "CLAUDE.md"
    codex_config_path = home_dir / ".codex" / "config.toml"
    codex_agents_path = home_dir / ".codex" / "AGENTS.md"
    gemini_path = home_dir / ".gemini" / "GEMINI.md"

    live_fallbacks, expected_fallbacks = _read_codex_fallback_diff_pair(
        codex_config_path
    )
    comparisons = [
        (str(claude_path), _read_optional_text(claude_path), compiled.claude),
        (
            f"{codex_config_path}[developer_instructions]",
            _read_live_codex_developer_instructions(codex_config_path),
            compiled.codex_developer_instructions,
        ),
        (
            f"{codex_config_path}[project_doc_fallback_filenames]",
            live_fallbacks,
            expected_fallbacks,
        ),
        (
            str(codex_agents_path),
            _read_optional_text(codex_agents_path),
            compiled.codex_agents,
        ),
        (str(gemini_path), _read_optional_text(gemini_path), compiled.gemini),
    ]
    return [
        diff
        for label, live, expected in comparisons
        if (diff := _unified_diff(label, live, expected))
    ]


def _backup_if_changed(target: Path, new_content: str, timestamp: str) -> Path | None:
    if not target.is_file():
        return None
    existing = target.read_text(encoding="utf-8")
    if existing == new_content:
        return None
    backup_path = target.with_name(f"{target.name}.bak.{timestamp}")
    write_atomic(backup_path, existing)
    return backup_path


def install_targets(compiled: CompiledInstructions, home_dir: Path) -> Path | None:
    """Atomically install compiled targets into home_dir, backing up modified files."""
    codex_config_path = home_dir / ".codex" / "config.toml"
    original_toml = (
        codex_config_path.read_text(encoding="utf-8")
        if codex_config_path.is_file()
        else None
    )

    # Validate TOML update and round-trip preservation BEFORE any file writes.
    rendered_toml = update_codex_config_toml(
        original_toml,
        compiled.codex_developer_instructions,
    )

    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    backup_path: Path | None = None
    if original_toml is not None:
        backup_path = codex_config_path.with_name(f"config.toml.bak.{timestamp}")
        write_atomic(backup_path, original_toml)

    claude_path = home_dir / ".claude" / "CLAUDE.md"
    codex_agents_path = home_dir / ".codex" / "AGENTS.md"
    gemini_path = home_dir / ".gemini" / "GEMINI.md"

    _backup_if_changed(claude_path, compiled.claude, timestamp)
    _backup_if_changed(codex_agents_path, compiled.codex_agents, timestamp)
    _backup_if_changed(gemini_path, compiled.gemini, timestamp)

    write_atomic(codex_config_path, rendered_toml)
    write_atomic(claude_path, compiled.claude)
    write_atomic(codex_agents_path, compiled.codex_agents)
    write_atomic(gemini_path, compiled.gemini)
    return backup_path


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Compile, budget-check, diff, and install global instructions "
            "for Claude Code, Codex, and Antigravity CLI."
        )
    )
    parser.add_argument(
        "--source-dir",
        type=Path,
        default=Path(__file__).resolve().parent,
        help="Directory containing shared-core.md and overlays/ (default: script dir).",
    )
    parser.add_argument(
        "--home",
        type=Path,
        default=Path.home(),
        help="Target home directory for --diff and --install (default: $HOME).",
    )
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument(
        "--check",
        action="store_true",
        help="Compile in memory, validate budgets and banned patterns, print metrics.",
    )
    mode.add_argument(
        "--out",
        type=Path,
        metavar="DIR",
        help="Validate and write compiled instruction artifacts to DIR.",
    )
    mode.add_argument(
        "--diff",
        action="store_true",
        help="Print unified diffs against live files under --home.",
    )
    mode.add_argument(
        "--install",
        action="store_true",
        help="Validate and atomically install compiled targets under --home.",
    )
    return parser


def _print_violations(violations: list[BudgetViolation]) -> None:
    for violation in violations:
        print(f"ERROR: {violation.format()}", file=sys.stderr)


def _run_diff(compiled: CompiledInstructions, home_dir: Path) -> int:
    try:
        diffs = compute_diffs(compiled, home_dir)
    except (OSError, tomllib.TOMLDecodeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if diffs:
        print("".join(diffs), end="")
        return 1
    return 0


def _run_install(compiled: CompiledInstructions, home_dir: Path) -> int:
    try:
        backup_path = install_targets(compiled, home_dir)
    except (OSError, ValueError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    if backup_path is not None:
        print(f"Backed up config.toml to {backup_path}")
    print(format_metrics(compiled))
    return 0


def main(argv: list[str] | None = None) -> int:
    """CLI entrypoint."""
    args = _build_parser().parse_args(argv)
    try:
        compiled = load_and_compile(args.source_dir)
    except (FileNotFoundError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if args.diff:
        return _run_diff(compiled, args.home)

    violations = validate_compiled(compiled)
    if args.check:
        print(format_metrics(compiled))
        if violations:
            _print_violations(violations)
        return 1 if violations else 0

    if violations:
        _print_violations(violations)
        return 1

    if args.out is not None:
        write_out(compiled, args.out)
        return 0

    return _run_install(compiled, args.home)


if __name__ == "__main__":
    raise SystemExit(main())
