"""Import contracts for permission-queue and the installed console scripts."""

from importlib.metadata import distribution
from inspect import signature
from types import ModuleType

from denubis_supervision import legacy_classifier
from denubis_supervision.adapters import agy_input_guard
from denubis_supervision.adapters.agy import AgyAdapter, AgyApprovalCoordinator
from denubis_supervision.client import (
    SupervisionClient,
    call_fail_open,
    default_socket_path,
)
from denubis_supervision.daemon import EphemeralSecretStore, SupervisionDaemon, main
from denubis_supervision.process_owner import SHUTDOWN_BUDGET_SECONDS
from denubis_supervision.service import InMemoryStore, SupervisionService
from denubis_supervision.tmux import TmuxController, TmuxError


def test_permission_queue_imports():
    for target in (
        SupervisionClient,
        call_fail_open,
        default_socket_path,
        AgyAdapter,
        AgyApprovalCoordinator,
        TmuxController,
        InMemoryStore,
        EphemeralSecretStore,
    ):
        assert callable(target)
    assert issubclass(TmuxError, Exception)
    assert SHUTDOWN_BUDGET_SECONDS > 0
    assert isinstance(agy_input_guard, ModuleType)
    assert isinstance(legacy_classifier, ModuleType)


def test_permission_queue_call_forms():
    signature(main).bind([], claude_state_checker=None)
    signature(SupervisionService).bind(InMemoryStore(), adapters={})
    signature(SupervisionDaemon).bind(
        "daemon.sock", object(), secret_store=EphemeralSecretStore(), adapters={}
    )


def test_console_scripts():
    scripts = {
        entry.name: entry
        for entry in distribution("denubis-supervision").entry_points
        if entry.group == "console_scripts"
    }
    for name, module in {
        "supervision-ctl": "cli",
        "supervision-daemon": "daemon",
        "supervision-migrate": "migrate",
        "supervision-mcp": "mcp_server",
        "codexw": "codexw",
    }.items():
        assert scripts[name].value == f"denubis_supervision.{module}:main"
        signature(scripts[name].load()).bind()
