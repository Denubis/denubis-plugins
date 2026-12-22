"""What Codex runs on when nobody names a model or an effort.

Brian, 2026-12-22: "honestly, right now, codex should default 6.3 astra medium." The
model is still read from the catalogue rather than pinned to a release (Brian,
2026-10-10: "how do we generalise this without needing to revise this each release but
also without having multi-discovery steps?"): the listed `-astra` slug with the lowest
`priority`, else the fallback constant. An explicit `--model` still wins. Naming Astra
or Fable without an effort stays refused (Brian, 2026-10-10: "it's a useful
doublecheck"). So is an effort other than `medium` with no model, because it would start
Astra at a level nobody chose for it (ADR 0006).

Observed on 2026-12-22: `codex debug models` lists `gpt-6.3-astra` at priority 1,
`gpt-6.2-astra` at 2 and `gpt-6.2-sol` at 3. Hidden models share priorities with listed
ones, and `visibility` is `list` or `hide`. The `priority` ordering is observed, not
documented.
"""

from __future__ import annotations

import importlib.util
import json
import shlex
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from denubis_supervision.codex_defaults import (
    FALLBACK_MODEL,
    LaunchSettingsError,
    default_model,
    resolve_default_model,
    resolve_effort,
)

if TYPE_CHECKING:
    from types import ModuleType

_MODULE_PATH = (
    Path(__file__).resolve().parents[1]
    / "plugins"
    / "denubis-external-agents"
    / "scripts"
    / "codex_supervisor.py"
)
LIVE_CATALOGUE = ("codex", "debug", "models")

# The fields the rule reads, with slugs and priorities `codex debug models` listed on
# 2026-12-22. The hidden Astra is newer and first, so hiding must be honoured.
CATALOGUE: dict[str, object] = {
    "models": [
        {"slug": "gpt-6.2-astra", "priority": 2, "visibility": "list"},
        {"slug": "gpt-6.2-sol", "priority": 3, "visibility": "list"},
        {"slug": "gpt-6.3-astra", "priority": 1, "visibility": "list"},
        {"slug": "gpt-7-astra", "priority": 0, "visibility": "hide"},
        {"slug": "gpt-6-astra", "priority": 7, "visibility": "list"},
    ]
}
NO_ASTRA: dict[str, object] = {
    "models": [{"slug": "gpt-6.2-sol", "priority": 0, "visibility": "list"}]
}


@pytest.fixture(scope="module")
def watch() -> ModuleType:
    spec = importlib.util.spec_from_file_location("codex_supervisor", _MODULE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules["codex_supervisor"] = module
    spec.loader.exec_module(module)
    return module


def test_the_lowest_priority_listed_astra_slug_is_the_default() -> None:
    assert default_model(CATALOGUE) == "gpt-6.3-astra"


def test_a_newer_astra_becomes_the_default_without_an_edit() -> None:
    newer = {"slug": "gpt-6.4-astra", "priority": 0, "visibility": "list"}
    models = CATALOGUE["models"]
    assert isinstance(models, list)
    assert default_model({"models": [*models, newer]}) == "gpt-6.4-astra"


@pytest.mark.parametrize(
    "catalogue",
    [
        pytest.param(None, id="unreadable catalogue"),
        pytest.param({}, id="no models list"),
        pytest.param({"models": []}, id="empty catalogue"),
        pytest.param(NO_ASTRA, id="no astra family"),
        pytest.param(
            {"models": [{"slug": "gpt-7-astra", "priority": 0, "visibility": "hide"}]},
            id="astra is hidden",
        ),
        pytest.param(
            {"models": [{"slug": "gpt-6-astra"}]}, id="no priority or visibility"
        ),
        pytest.param(
            {
                "models": [
                    {"slug": "gpt-6-astra", "priority": "1", "visibility": "list"}
                ]
            },
            id="priority is not a number",
        ),
    ],
)
def test_no_candidate_means_the_reported_fallback(
    catalogue: dict[str, object] | None,
) -> None:
    model, reason = resolve_default_model(catalogue)
    assert model == "gpt-6.3-astra"
    assert "fallback" in reason


@pytest.mark.parametrize(
    ("model", "requested", "effort"),
    [
        pytest.param(None, None, "medium", id="nothing named"),
        pytest.param("", None, "medium", id="an empty model names nothing"),
        pytest.param(None, "medium", "medium", id="only the default effort named"),
        pytest.param("gpt-6.2-sol", None, "xhigh", id="sol named alone"),
        pytest.param("gpt-6.2-sol", "low", "low", id="sol with an effort"),
        pytest.param("gpt-6.3-astra", "xhigh", "xhigh", id="astra with an effort"),
        pytest.param("claude-fable-5", "medium", "medium", id="fable with an effort"),
    ],
)
def test_effort_follows_what_was_named(
    model: str | None, requested: str | None, effort: str
) -> None:
    assert resolve_effort(model, requested) == effort


@pytest.mark.parametrize("model", ["gpt-6.3-astra", "ASTRA", "claude-fable-5"])
def test_astra_or_fable_named_alone_is_refused(model: str) -> None:
    with pytest.raises(LaunchSettingsError, match="explicit effort"):
        resolve_effort(model, None)


@pytest.mark.parametrize("model", [None, ""])
@pytest.mark.parametrize("requested", ["none", "low", "high", "xhigh", "max"])
def test_another_effort_without_a_model_is_refused(
    model: str | None, requested: str
) -> None:
    with pytest.raises(LaunchSettingsError, match="name the model"):
        resolve_effort(model, requested)


def _spawn_calls(
    watch: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    catalogue: dict[str, object],
    *named: str,
) -> list[tuple[str, ...]]:
    calls: list[tuple[str, ...]] = []

    def fake_run(argv: tuple[str, ...]) -> str:
        calls.append(argv)
        if argv[:3] == LIVE_CATALOGUE:
            return json.dumps(catalogue)
        if argv[:2] == ("tmux", "split-window"):
            return "%10\n"
        return ""

    def no_joined_pane() -> str:
        raise watch.NoCodexPaneError("no Codex pane")

    workdir = tmp_path / "work"
    workdir.mkdir()
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "runtime"))
    monkeypatch.setenv("TMUX_PANE", "%4")
    monkeypatch.setattr(watch, "joined_pane", no_joined_pane)
    monkeypatch.setattr(watch, "run_command", fake_run)
    status = watch.main(["--spawn", "--cwd", str(workdir), *named])
    assert status == 0
    return calls


def _spawned_settings(calls: list[tuple[str, ...]]) -> tuple[str, str]:
    command = next(argv[-1] for argv in calls if argv[:2] == ("tmux", "split-window"))
    words = shlex.split(command)
    effort = next(w for w in words if w.startswith("model_reasoning_effort="))
    return words[words.index("--model") + 1], json.loads(effort.partition("=")[2])


@pytest.mark.parametrize(
    "named",
    [
        pytest.param([], id="nothing named"),
        pytest.param(["--reasoning-effort", "medium"], id="medium named"),
    ],
)
def test_spawn_without_a_model_uses_the_catalogue_default(
    watch: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    named: list[str],
) -> None:
    calls = _spawn_calls(watch, monkeypatch, tmp_path, CATALOGUE, *named)
    out = capsys.readouterr().out
    assert _spawned_settings(calls) == ("gpt-6.3-astra", "medium")
    assert "gpt-6.3-astra" in out, f"--spawn did not say which model it chose: {out!r}"
    assert calls.count(LIVE_CATALOGUE) == 1, "the catalogue was read more than once"


def test_spawn_refuses_another_effort_without_a_model(
    watch: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def unexpected_command(argv: tuple[str, ...]) -> str:
        pytest.fail(f"a refused spawn ran {argv!r}")

    monkeypatch.setenv("TMUX_PANE", "%4")
    monkeypatch.setattr(watch, "run_command", unexpected_command)
    with pytest.raises(SystemExit) as error:
        watch.main(["--spawn", "--reasoning-effort", "xhigh"])
    assert error.value.code == 2
    assert "name the model" in capsys.readouterr().err


def test_spawn_falls_back_and_says_so_when_no_astra_slug_is_listed(
    watch: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls = _spawn_calls(watch, monkeypatch, tmp_path, NO_ASTRA)
    out = capsys.readouterr().out
    assert _spawned_settings(calls) == (FALLBACK_MODEL, "medium")
    assert "fallback" in out, f"--spawn did not say the default was a fallback: {out!r}"


def test_default_model_verb_prints_the_slug_alone(
    watch: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`--default-model` is what the peer-review runner substitutes, so stdout is
    exactly the slug; the reason goes to stderr."""
    calls: list[tuple[str, ...]] = []

    def fake_run(argv: tuple[str, ...]) -> str:
        calls.append(argv)
        if argv[:3] == LIVE_CATALOGUE:
            return json.dumps(CATALOGUE)
        raise AssertionError(f"unexpected command {argv!r}")

    monkeypatch.delenv("TMUX_PANE", raising=False)
    monkeypatch.setattr(watch, "run_command", fake_run)
    status = watch.main(["--default-model"])
    captured = capsys.readouterr()
    assert status == 0
    assert captured.out == "gpt-6.3-astra\n"
    assert "priority" in captured.err


def test_default_model_verb_falls_back_when_no_catalogue_can_be_read(
    watch: ModuleType,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Unlike `--spawn`, nothing here needs the catalogue to be safe, so the runner
    still gets a model when codex cannot list any."""

    def fake_run(argv: tuple[str, ...]) -> str:
        raise watch.MonitorError(f"{' '.join(argv)} broke for this test")

    monkeypatch.delenv("TMUX_PANE", raising=False)
    monkeypatch.setattr(watch, "run_command", fake_run)
    status = watch.main(["--default-model"])
    captured = capsys.readouterr()
    assert status == 0
    assert captured.out == f"{FALLBACK_MODEL}\n"
    assert "fallback" in captured.err


@pytest.mark.parametrize(
    ("named", "effort"),
    [
        pytest.param([], "medium", id="nothing named"),
        pytest.param(["--reasoning-effort", "medium"], "medium", id="medium named"),
        pytest.param(["--model", "gpt-6.2-sol"], "xhigh", id="sol named"),
        pytest.param(
            ["--model", "gpt-6.3-astra", "--reasoning-effort", "low"],
            "low",
            id="both named",
        ),
    ],
)
def test_resolve_effort_verb_prints_the_effort_alone(
    watch: ModuleType,
    capsys: pytest.CaptureFixture[str],
    named: list[str],
    effort: str,
) -> None:
    """The peer-review runner substitutes this, so stdout is exactly the effort."""
    assert watch.main(["--resolve-effort", *named]) == 0
    assert capsys.readouterr().out == f"{effort}\n"


@pytest.mark.parametrize(
    ("named", "reason"),
    [
        pytest.param(["--model", "gpt-6.3-astra"], "explicit effort", id="astra alone"),
        pytest.param(["--reasoning-effort", "high"], "name the model", id="high alone"),
    ],
)
def test_resolve_effort_verb_prints_nothing_when_it_refuses(
    watch: ModuleType,
    capsys: pytest.CaptureFixture[str],
    named: list[str],
    reason: str,
) -> None:
    with pytest.raises(SystemExit) as error:
        watch.main(["--resolve-effort", *named])
    assert error.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert reason in captured.err
