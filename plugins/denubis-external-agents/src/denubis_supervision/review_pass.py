"""Ephemeral cross-model review-pass orchestrator (mandate='review', AC-08)."""

from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

from denubis_supervision.tmux import TmuxController, TmuxError, scrub_antigravity_env

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

CLAUDE_READONLY_DISALLOWED_TOOLS: tuple[str, ...] = (
    "Bash",
    "BashOutput",
    "KillShell",
    "Write",
    "Edit",
    "NotebookEdit",
    "Task",
    "Agent",
    "AskUserQuestion",
)
AGY_READONLY_SETTINGS: str = json.dumps(
    {
        "permissions": {
            "deny": ["write_file(*)", "edit_file(*)", "command(*)", "run_command(*)"]
        }
    },
    separators=(",", ":"),
)
SUPPORTED_REVIEWER_HARNESSES: frozenset[str] = frozenset({"codex", "claude", "agy"})
DEFAULT_REVIEW_TIMEOUT = 1800.0
_BOUND_REVIEW_SCHEMA = json.dumps(
    {
        "type": "object",
        "additionalProperties": False,
        "required": ["status", "summary", "findings"],
        "properties": {
            "status": {"type": "string", "enum": ["completed", "refused"]},
            "summary": {"type": "string"},
            "findings": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["path", "line", "quote"],
                    "properties": {
                        "path": {"type": "string"},
                        "line": {"type": "integer"},
                        "quote": {"type": "string"},
                    },
                },
            },
        },
    }
)


class ReviewPassError(ValueError):
    """Raised when a review-pass violates cross-model or staging invariants."""


def parse_review_timeout(value: object) -> float:
    """Return a positive, finite timeout in seconds."""
    message = "review-pass timeout must be a positive finite number of seconds"
    if isinstance(value, bool) or not isinstance(value, (str, int, float)):
        raise ValueError(message)
    try:
        seconds = float(value)
    except (OverflowError, ValueError) as exc:
        raise ValueError(message) from exc
    if not math.isfinite(seconds) or seconds <= 0:
        raise ValueError(message)
    return seconds


@dataclass(frozen=True)
class VerifiedQuote:
    """One quote proven to exist verbatim at exact path+line via grep -nF."""

    quote: str
    path: str
    line: int
    source_path: str | None = None


@dataclass(frozen=True)
class QuoteVerificationResult:
    """Outcome of deterministic grep -nF quote-provenance verification."""

    ok: bool
    verified: tuple[VerifiedQuote, ...]
    unverified: tuple[str, ...]
    status: str = "verified"


@dataclass(frozen=True)
class ReviewPassResult:
    """Structured result from run_review_pass."""

    ok: bool
    mandate: str
    supervisor_harness: str
    reviewer_harness: str
    pane_id: str | None
    staging_dir: Path
    edge_id: str | None = None
    review_output: dict[str, Any] = field(default_factory=dict)
    provenance: QuoteVerificationResult | None = None
    locator_map: dict[str, str] = field(default_factory=dict)


def _append_model_effort(
    argv: list[str],
    *,
    model_flag: str,
    model: str | None,
    effort_args: tuple[str, ...],
) -> tuple[str, ...]:
    if model:
        argv.extend([model_flag, model])
    argv.extend(effort_args)
    return tuple(argv)


def readonly_spawn_args(
    harness: str,
    *,
    model: str | None = None,
    effort: str | None = None,
    staging_dir: Path | str | None = None,
) -> tuple[str, ...]:
    """Return mechanical read-only spawn argv for codex, claude, or agy."""
    if harness == "codex":
        effort_args = ("-c", f"model_reasoning_effort={effort}") if effort else ()
        return _append_model_effort(
            ["codex", "-s", "read-only"],
            model_flag="-m",
            model=model,
            effort_args=effort_args,
        )
    if harness == "claude":
        effort_args = ("--effort", effort) if effort else ()
        return _append_model_effort(
            [
                "claude",
                "--disallowed-tools",
                ",".join(CLAUDE_READONLY_DISALLOWED_TOOLS),
            ],
            model_flag="--model",
            model=model,
            effort_args=effort_args,
        )
    if harness == "agy":
        base = ["agy", "--settings", AGY_READONLY_SETTINGS]
        if staging_dir is not None:
            base.extend(["--add-dir", str(staging_dir)])
        effort_args = ("--effort", effort) if effort else ()
        return _append_model_effort(
            base, model_flag="--model", model=model, effort_args=effort_args
        )
    raise ReviewPassError(f"unsupported reviewer harness: {harness!r}")


def _is_git_repo(root: Path) -> bool:
    proc = subprocess.run(
        ["git", "rev-parse", "--is-inside-work-tree"],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0 and proc.stdout.strip() == "true"


def _git_is_ignored(root: Path, rel_path: str) -> bool:
    proc = subprocess.run(
        ["git", "check-ignore", "-q", "--no-index", rel_path],
        cwd=root,
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0


def _list_non_ignored_files(root: Path) -> list[Path]:
    if _is_git_repo(root):
        proc = subprocess.run(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            cwd=root,
            capture_output=True,
            check=False,
        )
        if proc.returncode == 0:
            entries = [p.decode("utf-8") for p in proc.stdout.split(b"\0") if p]
            return [root / rel for rel in entries if (root / rel).is_file()]
    return [
        path
        for path in root.rglob("*")
        if path.is_file() and ".git" not in path.relative_to(root).parts
    ]


def _copy_relative_file(src_root: Path, dst_root: Path, rel_path: Path) -> None:
    src = src_root / rel_path
    if not src.resolve().is_relative_to(src_root):
        return
    dst = dst_root / rel_path
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)


def _expand_include_entry(candidate: Path, root: Path) -> list[Path]:
    if candidate.is_file():
        rel = candidate.relative_to(root)
        return [] if ".git" in rel.parts else [rel]
    if candidate.is_dir():
        return [
            rel
            for child in candidate.rglob("*")
            if child.is_file() and ".git" not in (rel := child.relative_to(root)).parts
        ]
    return []


def _check_not_gitignored(
    root: Path, rel: Path, *, git_repo: bool, include_confirmed: bool
) -> None:
    if git_repo and _git_is_ignored(root, rel.as_posix()) and not include_confirmed:
        raise ReviewPassError(
            f"gitignored include path {rel.as_posix()!r} refused without "
            "include_confirmed=True"
        )


def _collect_external_files(candidate: Path, idx: int) -> list[tuple[Path, Path]]:
    base_name = candidate.name or f"external_{idx}"
    prefix = Path("_external") / f"{idx:02d}_{base_name}"
    if candidate.is_file():
        return [(candidate, prefix)]
    if candidate.is_dir():
        return [
            (resolved, prefix / child.relative_to(candidate))
            for child in sorted(candidate.rglob("*"))
            if child.is_file()
            and ".git" not in child.relative_to(candidate).parts
            and (resolved := child.resolve()).is_relative_to(candidate)
        ]
    return []


def _collect_one_include(
    root: Path,
    raw: str,
    idx: int,
    *,
    include_confirmed: bool,
    git_repo: bool,
) -> tuple[list[Path], list[tuple[Path, Path]]]:
    raw_path = Path(raw).expanduser()
    candidate = (
        raw_path.resolve() if raw_path.is_absolute() else (root / raw_path).resolve()
    )
    try:
        rel = candidate.relative_to(root)
    except ValueError as exc:
        if not include_confirmed:
            raise ReviewPassError(f"include path escapes source_root: {raw!r}") from exc
        if not candidate.exists():
            raise ReviewPassError(f"include path does not exist: {raw!r}") from exc
        return [], _collect_external_files(candidate, idx)
    if ".git" in rel.parts:
        return [], []
    if not candidate.exists():
        raise ReviewPassError(f"include path does not exist: {raw!r}")
    _check_not_gitignored(
        root, rel, git_repo=git_repo, include_confirmed=include_confirmed
    )
    children = _expand_include_entry(candidate, root)
    for child_rel in children:
        _check_not_gitignored(
            root, child_rel, git_repo=git_repo, include_confirmed=include_confirmed
        )
    return children, []


def _validate_and_collect_includes(
    root: Path,
    include: Sequence[str],
    *,
    include_confirmed: bool,
    git_repo: bool,
) -> tuple[list[Path], list[tuple[Path, Path]]]:
    extra_rel_paths: list[Path] = []
    external_files: list[tuple[Path, Path]] = []
    for idx, raw in enumerate(include):
        rels, externals = _collect_one_include(
            root, raw, idx, include_confirmed=include_confirmed, git_repo=git_repo
        )
        extra_rel_paths.extend(rels)
        external_files.extend(externals)
    return extra_rel_paths, external_files


def _init_self_contained_git_staging(staging_dir: Path) -> None:
    subprocess.run(
        ["git", "init", "-q"],
        cwd=staging_dir,
        capture_output=True,
        check=False,
    )


def stage_review_tree_with_map(
    source_root: Path | str,
    *,
    include: Sequence[str] = (),
    include_confirmed: bool = False,
    staging_parent: Path | str | None = None,
) -> tuple[Path, dict[str, str]]:
    """Stage a self-contained git-rooted /tmp review tree + external locator map."""
    root = Path(source_root).expanduser().resolve()
    if not root.is_dir():
        raise ReviewPassError(f"source_root is not a directory: {root}")
    git_repo = _is_git_repo(root)
    extra_rel_paths, external_files = _validate_and_collect_includes(
        root,
        include,
        include_confirmed=include_confirmed,
        git_repo=git_repo,
    )
    parent = (
        Path(staging_parent)
        if staging_parent is not None
        else Path(tempfile.gettempdir())
    )
    staging_dir = Path(tempfile.mkdtemp(prefix="denubis-review-", dir=str(parent)))
    staging_dir.chmod(0o700)
    locator_map: dict[str, str] = {}
    try:
        for file_path in _list_non_ignored_files(root):
            _copy_relative_file(root, staging_dir, file_path.relative_to(root))
        for rel in extra_rel_paths:
            _copy_relative_file(root, staging_dir, rel)
        for src_abs, staged_rel in external_files:
            dst = staging_dir / staged_rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src_abs, dst)
            locator_map[staged_rel.as_posix()] = str(src_abs)
        _init_self_contained_git_staging(staging_dir)
    except Exception:
        shutil.rmtree(staging_dir, ignore_errors=True)
        raise
    return staging_dir, locator_map


def stage_review_tree(
    source_root: Path | str,
    *,
    include: Sequence[str] = (),
    include_confirmed: bool = False,
    staging_parent: Path | str | None = None,
) -> Path:
    """Create a gitignore-filtered staging copy under /tmp (or staging_parent)."""
    staging_dir, _locator_map = stage_review_tree_with_map(
        source_root,
        include=include,
        include_confirmed=include_confirmed,
        staging_parent=staging_parent,
    )
    return staging_dir


def _extract_quote_spec(
    item: str | Mapping[str, Any],
) -> tuple[str, str | None, int | None]:
    if isinstance(item, str):
        return item, None, None
    quote = str(item.get("quote", ""))
    rel_path = item.get("path")
    raw_line = item.get("line")
    claimed_line = raw_line if type(raw_line) is int and raw_line >= 1 else None
    path_str = str(rel_path) if isinstance(rel_path, str) and rel_path else None
    return quote, path_str, claimed_line


def _resolve_confined_target(root: Path, rel_path: str | None) -> Path | None:
    if not rel_path:
        return root
    target = (root / rel_path).resolve()
    try:
        target.relative_to(root)
    except ValueError:
        return None
    return target


def _grep_literal_quote(
    quote: str,
    root: Path,
    rel_path: str | None,
    *,
    claimed_line: int | None = None,
    locator_map: Mapping[str, str] | None = None,
) -> VerifiedQuote | None:
    if not quote or not quote.strip():
        return None
    target = _resolve_confined_target(root, rel_path)
    if target is None or not target.exists():
        return None
    first_line = quote.splitlines()[0]
    cmd = ["grep", "-rnF" if target.is_dir() else "-nF", "--", first_line, str(target)]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    if proc.returncode != 0 or not proc.stdout.strip():
        return None
    for raw_line in proc.stdout.splitlines():
        match = _parse_grep_match(
            raw_line,
            target=target,
            root=root,
            full_quote=quote,
            claimed_line=claimed_line,
            locator_map=locator_map,
        )
        if match is not None:
            return match
    return None


def _verify_multiline_at_line(file_path: Path, line_no: int, full_quote: str) -> bool:
    if "\n" not in full_quote:
        return True
    lines = file_path.read_text(encoding="utf-8", errors="replace").splitlines()
    quote_lines = full_quote.splitlines()
    start = line_no - 1
    return lines[start : start + len(quote_lines)] == quote_lines


def _parse_grep_match(
    raw_line: str,
    *,
    target: Path,
    root: Path,
    full_quote: str,
    claimed_line: int | None = None,
    locator_map: Mapping[str, str] | None = None,
) -> VerifiedQuote | None:
    if target.is_dir():
        parts = raw_line.split(":", 2)
        if len(parts) < 2 or not parts[1].isdigit():
            return None
        file_path = Path(parts[0])
        line_no = int(parts[1])
    else:
        parts = raw_line.split(":", 1)
        if not parts or not parts[0].isdigit():
            return None
        file_path = target
        line_no = int(parts[0])
    if claimed_line is not None and line_no != claimed_line:
        return None
    if not _verify_multiline_at_line(file_path, line_no, full_quote):
        return None
    try:
        display_path = file_path.resolve().relative_to(root).as_posix()
    except ValueError:
        display_path = str(file_path)
    source_path = locator_map.get(display_path) if locator_map is not None else None
    return VerifiedQuote(
        quote=full_quote,
        path=display_path,
        line=line_no,
        source_path=source_path,
    )


def verify_quote_provenance(
    quotes: Sequence[str | Mapping[str, Any]],
    root: Path | str,
    *,
    locator_map: Mapping[str, str] | None = None,
) -> QuoteVerificationResult:
    """Verify every quote verbatim against exact path + line via grep -nF."""
    if not quotes:
        return QuoteVerificationResult(
            ok=True, verified=(), unverified=(), status="no_findings"
        )
    resolved_root = Path(root).expanduser().resolve()
    verified: list[VerifiedQuote] = []
    unverified: list[str] = []
    for item in quotes:
        quote, rel_path, claimed_line = _extract_quote_spec(item)
        match = _grep_literal_quote(
            quote,
            resolved_root,
            rel_path,
            claimed_line=claimed_line,
            locator_map=locator_map,
        )
        if match is not None:
            verified.append(match)
        else:
            unverified.append(quote)
    is_ok = len(unverified) == 0
    return QuoteVerificationResult(
        ok=is_ok,
        verified=tuple(verified),
        unverified=tuple(unverified),
        status="verified" if is_ok else "unverified",
    )


def _build_review_exec_argv(
    reviewer_harness: str,
    staging_dir: Path,
    prompt: str,
    *,
    model: str | None = None,
    effort: str | None = None,
    out_file: Path | None = None,
) -> list[str]:
    if reviewer_harness == "codex":
        if out_file is None:
            raise ReviewPassError("codex review execution requires an output file path")
        return [
            "codex",
            "exec",
            "--skip-git-repo-check",
            "-s",
            "read-only",
            "-C",
            str(staging_dir),
            *(["-m", model] if model else []),
            *(["-c", f'model_reasoning_effort="{effort}"'] if effort else []),
            "-o",
            str(out_file),
            prompt,
        ]
    if reviewer_harness == "claude":
        return [
            "claude",
            "-p",
            "--disallowed-tools",
            ",".join(CLAUDE_READONLY_DISALLOWED_TOOLS),
            *(["--model", model] if model else []),
            *(["--effort", effort] if effort else []),
            prompt,
        ]
    if reviewer_harness == "agy":
        return [
            "agy",
            "--add-dir",
            str(staging_dir),
            "--settings",
            AGY_READONLY_SETTINGS,
            *(["--model", model] if model else []),
            *(["--effort", effort] if effort else []),
            f"-p={prompt}",
        ]
    raise ReviewPassError(f"unsupported reviewer harness: {reviewer_harness!r}")


def _default_execute_review(
    reviewer_harness: str,
    staging_dir: Path,
    prompt: str,
    *,
    model: str | None = None,
    effort: str | None = None,
    timeout: float = DEFAULT_REVIEW_TIMEOUT,
) -> dict[str, Any]:
    if not prompt.strip():
        raise ReviewPassError("review-pass requires a non-empty prompt")
    env = scrub_antigravity_env(os.environ)
    with tempfile.TemporaryDirectory(prefix="denubis-review-out-") as out_dir:
        out_file = Path(out_dir) / "output.txt"
        argv = _build_review_exec_argv(
            reviewer_harness,
            staging_dir,
            prompt,
            model=model,
            effort=effort,
            out_file=out_file,
        )
        cwd = str(staging_dir) if reviewer_harness in {"claude", "agy"} else None
        try:
            proc = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                check=False,
                env=env,
                timeout=timeout,
                cwd=cwd,
            )
        except subprocess.TimeoutExpired:
            return {
                "text": "",
                "returncode": 124,
                "stderr": f"reviewer timed out after {timeout}s",
            }
        text = (proc.stdout or "").strip()
        if reviewer_harness == "codex" and out_file.is_file():
            file_text = out_file.read_text(encoding="utf-8", errors="replace").strip()
            if file_text:
                text = file_text
        return {
            "text": text,
            "returncode": proc.returncode,
            "stderr": (proc.stderr or "")[:2000],
        }


@dataclass(frozen=True)
class BoundReviewer:
    pane_id: str
    output_dir: Path

    def release(self) -> None:
        (self.output_dir / "ready").touch()

    def wait(
        self, tmux: TmuxController, *, timeout: float = DEFAULT_REVIEW_TIMEOUT
    ) -> dict[str, Any]:
        status = self.output_dir / "status"
        deadline = time.monotonic() + timeout
        poll_interval = min(0.1, timeout / 2)
        while time.monotonic() < deadline:
            if status.is_file():
                break
            try:
                tmux.query_pane(self.pane_id)
            except TmuxError as exc:
                raise TmuxError("reviewer pane exited without a return") from exc
            time.sleep(max(0.0, min(poll_interval, deadline - time.monotonic())))
        else:
            raise ReviewPassError("reviewer timed out without a return")
        output = self.output_dir / "output.txt"
        stdout = output if output.is_file() else self.output_dir / "stdout"
        text = stdout.read_text(errors="replace").strip()
        stderr = (self.output_dir / "stderr").read_text(errors="replace")[:2000]
        code = int(status.read_text())
        result: dict[str, Any] = {"returncode": code, "text": text, "stderr": stderr}
        if code:
            result["failure"] = "refused" if code == 126 else "crash"
            return result
        return result | _parse_bound_review_return(text)


def _parse_bound_review_return(text: str) -> dict[str, Any]:
    structured = text.removeprefix("```json").removesuffix("```").strip()
    try:
        payload = json.loads(structured)
    except json.JSONDecodeError:
        payload = None
    if isinstance(payload, dict) and "structured_output" in payload:
        payload = payload["structured_output"]
    if isinstance(payload, dict) and payload.get("status") == "refused":
        return {
            "returncode": 1,
            "failure": "refused",
            "error": str(payload.get("summary") or "reviewer refused the request"),
        }
    if not isinstance(payload, dict) or not isinstance(payload.get("findings"), list):
        return {
            "returncode": 1,
            "failure": "missing_return",
            "error": "no structured findings returned",
        }
    return {
        "findings": payload["findings"],
        "summary": str(payload.get("summary") or ""),
    }


def spawn_bound_reviewer(
    tmux: TmuxController,
    window: str,
    harness: str,
    staging_dir: Path,
    prompt: str,
    *,
    model: str | None,
    effort: str | None,
) -> BoundReviewer:
    # Keep the control files outside the reviewer's staged workspace.
    output = Path(
        tempfile.mkdtemp(prefix="denubis-review-output-", dir=staging_dir.parent)
    )
    try:
        argv = _build_review_exec_argv(
            harness,
            staging_dir,
            prompt,
            model=model,
            effort=effort,
            out_file=output / "output.txt",
        )
        if harness == "claude":
            argv[1:1] = [
                "--settings",
                '{"disableAllHooks":true}',
                "--output-format",
                "json",
                "--json-schema",
                _BOUND_REVIEW_SCHEMA,
            ]
        # The result marker is atomic. Keep the pane alive until the daemon has
        # committed the return and can retire the exact worker it registered.
        script = (
            'output="$1"; shift\n'
            "for ((i=0; i<300; i++)); do\n"
            '  [ -f "$output/ready" ] && break; sleep 0.1\n'
            "done\n"
            '[ -f "$output/ready" ] || exit 124\n'
            '"$@" >"$output/stdout" 2>"$output/stderr"\n'
            'printf "%s\\n" "$?" >"$output/status.pending"\n'
            'mv "$output/status.pending" "$output/status"\n'
            "exec sleep 330\n"
        )
        pane = tmux.split_window(
            window,
            str(staging_dir),
            ("bash", "-c", script, "bound-review", str(output), *argv),
            harness=harness,
        )
    except BaseException:
        shutil.rmtree(output, ignore_errors=True)
        raise
    return BoundReviewer(pane, output)


def _is_non_empty_content(value: Any) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    return bool(value)


def _evaluate_review_output(
    output: Any,
    staging_dir: Path,
    *,
    locator_map: Mapping[str, str] | None = None,
) -> tuple[bool, dict[str, Any], QuoteVerificationResult]:
    review_output = dict(output) if isinstance(output, dict) else {}
    returncode = review_output.get("returncode", 0)
    has_content = any(
        _is_non_empty_content(review_output.get(key))
        for key in ("text", "summary", "findings", "quotes")
    )
    explicit_empty_findings = (
        isinstance(review_output.get("findings"), list)
        and len(review_output["findings"]) == 0
    )
    content_ok = True
    if returncode != 0:
        review_output.setdefault(
            "error",
            str(review_output.get("stderr") or "").strip()
            or f"reviewer exited with status {returncode}",
        )
        content_ok = False
    elif not review_output or (not has_content and not explicit_empty_findings):
        review_output.setdefault("error", "reviewer produced no review output")
        content_ok = False

    raw_findings = review_output.get("findings")
    raw_quotes = review_output.get("quotes")
    if isinstance(raw_findings, list):
        provenance = verify_quote_provenance(
            raw_findings, staging_dir, locator_map=locator_map
        )
    elif isinstance(raw_quotes, list):
        provenance = verify_quote_provenance(
            raw_quotes, staging_dir, locator_map=locator_map
        )
    elif content_ok:
        provenance = QuoteVerificationResult(
            ok=True, verified=(), unverified=(), status="no_findings"
        )
    else:
        provenance = QuoteVerificationResult(
            ok=False, verified=(), unverified=(), status="unverified"
        )
    ok = content_ok and provenance.ok
    return ok, review_output, provenance


def _teardown_review_pass(
    *,
    edge_id: str | None,
    pane_id: str | None,
    staging_dir: Path | None,
    tmux: TmuxController,
    retire_edge: Callable[[str, str], None] | None,
    keep_staging: bool,
) -> None:
    if edge_id is not None and retire_edge is not None:
        retire_edge(edge_id, "review_pass_complete")
    if pane_id is not None:
        tmux.kill_pane(pane_id)
    if staging_dir is not None and not keep_staging:
        shutil.rmtree(staging_dir, ignore_errors=True)


def run_review_pass(
    *,
    supervisor_harness: str,
    reviewer_harness: str,
    source_root: Path | str,
    target_window: str,
    prompt: str = "",
    tmux: TmuxController | None = None,
    model: str | None = None,
    effort: str | None = None,
    timeout: float = DEFAULT_REVIEW_TIMEOUT,
    include: Sequence[str] = (),
    include_confirmed: bool = False,
    staging_parent: Path | str | None = None,
    keep_staging: bool = False,
    bind_edge: Callable[[str, str], str] | None = None,
    retire_edge: Callable[[str, str], None] | None = None,
    execute_review: Callable[[str, Path, str | None], dict[str, Any]] | None = None,
) -> ReviewPassResult:
    """Run an ephemeral cross-model review pass with guaranteed teardown."""
    if supervisor_harness == reviewer_harness:
        raise ReviewPassError(
            "same-harness review-pass is refused "
            f"({supervisor_harness} -> {reviewer_harness})"
        )
    if reviewer_harness not in SUPPORTED_REVIEWER_HARNESSES:
        raise ReviewPassError(f"unsupported reviewer harness: {reviewer_harness!r}")
    if execute_review is None and not prompt.strip():
        raise ReviewPassError("review-pass requires a non-empty prompt")

    controller = tmux or TmuxController()
    needs_pane = execute_review is not None or bind_edge is not None
    staging_dir, locator_map = stage_review_tree_with_map(
        source_root,
        include=include,
        include_confirmed=include_confirmed,
        staging_parent=staging_parent,
    )
    pane_id: str | None = None
    edge_id: str | None = None
    try:
        if needs_pane:
            argv = readonly_spawn_args(
                reviewer_harness,
                model=model,
                effort=effort,
                staging_dir=staging_dir,
            )
            pane_id = controller.split_window(
                target_window,
                str(staging_dir),
                argv,
                harness=reviewer_harness,
            )
            if bind_edge is not None:
                edge_id = bind_edge(pane_id, "review")
        if execute_review is not None and pane_id is not None:
            output = execute_review(pane_id, staging_dir, edge_id)
        else:
            output = _default_execute_review(
                reviewer_harness,
                staging_dir,
                prompt,
                model=model,
                effort=effort,
                timeout=timeout,
            )
        ok, review_output, provenance = _evaluate_review_output(
            output, staging_dir, locator_map=locator_map
        )
        return ReviewPassResult(
            ok=ok,
            mandate="review",
            supervisor_harness=supervisor_harness,
            reviewer_harness=reviewer_harness,
            pane_id=pane_id,
            staging_dir=staging_dir,
            edge_id=edge_id,
            review_output=review_output,
            provenance=provenance,
            locator_map=locator_map,
        )
    finally:
        _teardown_review_pass(
            edge_id=edge_id,
            pane_id=pane_id,
            staging_dir=staging_dir,
            tmux=controller,
            retire_edge=retire_edge,
            keep_staging=keep_staging,
        )
