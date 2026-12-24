"""Tests for the crash-recovery CLI help and error surfaces.

Covers the list of subcommands, the wording of each help page, and AC2.5: an
unknown subcommand exits non-zero and points at ``--help``.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys

import pytest

EXPECTED_SUBCOMMANDS: tuple[str, ...] = (
    "init",
    "scan",
    "render",
    "triage",
    "regenerate",
    "note",
    "history",
    "prune",
    "list-live",
)


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    """Run ``python -m crash_recovery ...`` so tests use the same interpreter."""
    return subprocess.run(
        [sys.executable, "-m", "crash_recovery", *args],
        capture_output=True,
        text=True,
        env={**os.environ},
    )


# Typer renders CLI errors through Rich. When colour is forced (``FORCE_COLOR``
# in the environment, as CI and the Claude Code harness set), Rich colourises
# the ``--help`` hint and emits the two hyphens as separate SGR spans, so the
# captured bytes read ``-\x1b[...m-help`` and a literal ``"--help"`` substring
# check fails even though the rendered text is correct. Strip SGR codes before
# substring assertions so they test the rendered text, not its ANSI styling.
_ANSI_SGR_RE = re.compile(r"\x1b\[[0-9;]*m")


# Acceptance-criterion and design numbers, plan phases, reST roles, and the CLI
# library's own names.
_INTERNAL_REFERENCE_RE = re.compile(
    r"\b(?:AC|DR)\d[\d.]*|\bphases?\b|:\w+:`|``|\btyper\b", re.IGNORECASE
)


def _strip_ansi(text: str) -> str:
    """Remove ANSI SGR (colour) escape sequences from ``text``."""
    return _ANSI_SGR_RE.sub("", text)


class TestHelp:
    def test_help_exits_zero(self) -> None:
        """``crash-recovery --help`` prints help and exits 0."""
        result = _run_cli("--help")
        assert result.returncode == 0, (result.stdout, result.stderr)

    def test_help_lists_expected_subcommands(self) -> None:
        """Each subcommand appears in the Commands section of --help."""
        result = _run_cli("--help")
        assert result.returncode == 0, (result.stdout, result.stderr)
        for cmd in EXPECTED_SUBCOMMANDS:
            assert cmd in result.stdout, (cmd, result.stdout)

    @pytest.mark.parametrize("args", [(), *((cmd,) for cmd in EXPECTED_SUBCOMMANDS)])
    def test_help_names_nothing_internal(self, args: tuple[str, ...]) -> None:
        """A help page uses no plan reference or source markup.

        A person at a terminal has neither the plan nor the source to look one up.
        """
        result = _run_cli(*args, "--help")
        assert result.returncode == 0, (result.stdout, result.stderr)
        page = " ".join(_strip_ansi(result.stdout).split())
        assert _INTERNAL_REFERENCE_RE.findall(page) == [], page


class TestUnknownSubcommand:
    def test_unknown_subcommand_exits_nonzero(self) -> None:
        """``crash-recovery wibble`` exits non-zero with a ``--help`` hint."""
        result = _run_cli("wibble")
        assert result.returncode != 0, (result.stdout, result.stderr)
        combined = _strip_ansi(result.stdout + result.stderr)
        assert "--help" in combined, combined
