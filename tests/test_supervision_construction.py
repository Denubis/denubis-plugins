"""Building a daemon changes nothing in the service that it receives."""

import copy

import pytest
from denubis_supervision import daemon
from denubis_supervision.adapters.agy import AgyAdapter
from denubis_supervision.adapters.claude import HeldPermissionCoordinator
from denubis_supervision.build import build_service
from denubis_supervision.service import InMemoryStore, SupervisionService


def _state(service):
    """The attributes of the service and of each part below it, by part."""
    states = {}
    waiting = [service]
    while waiting:
        part = waiting.pop()
        ours = type(part).__module__.startswith("denubis_supervision")
        if id(part) in states or not ours:
            continue
        states[id(part)] = {
            name: copy.copy(value) if isinstance(value, (dict, list, set)) else value
            for name, value in getattr(part, "__dict__", {}).items()
        }
        for value in states[id(part)].values():
            waiting.extend(value.values() if isinstance(value, dict) else [value])
    return states


@pytest.mark.parametrize(
    "route", ["bare", "adapters", "permission_coordinator", "main"]
)
def test_daemon_finishes_wiring_in_constructor(route, tmp_path, monkeypatch):
    built = []
    states = []
    init = SupervisionService.__init__
    init_daemon = daemon.SupervisionDaemon.__init__

    def record_construction(self, *args, **kwargs):
        init(self, *args, **kwargs)
        # Unlike the default, so that a write of the default shows.
        self.sessions.daemon_epoch = 7
        built.append(self)

    def record_change(self, path, service, **kwargs):
        before = _state(service)
        init_daemon(self, path, service, **kwargs)
        states.append((before, _state(service)))

    monkeypatch.setattr(SupervisionService, "__init__", record_construction)
    monkeypatch.setattr(daemon.SupervisionDaemon, "__init__", record_change)
    socket = tmp_path / "daemon.sock"
    if route == "main":
        served = []
        monkeypatch.setattr(daemon.signal, "signal", lambda *_: None)
        monkeypatch.setattr(
            daemon.SupervisionDaemon,
            "serve_forever",
            lambda self: served.append(self.service),
        )
        assert daemon.main(["--in-memory", "--socket", str(socket)]) == 0
        assert served == built
    else:
        coordinator = (
            HeldPermissionCoordinator() if route == "permission_coordinator" else None
        )
        service = SupervisionService(
            InMemoryStore(), permission_coordinator=coordinator
        )
        if route == "adapters":
            instance = daemon.SupervisionDaemon(socket, service, adapters={})
        elif route == "permission_coordinator":
            instance = daemon.SupervisionDaemon(
                socket,
                service,
                permission_coordinator=coordinator,
            )
        else:
            instance = daemon.SupervisionDaemon(socket, service)
        assert built == [instance.service]

    assert len(built) == 1
    [(before, after)] = states
    assert len(before) > 1
    assert before == after


@pytest.mark.parametrize(
    "keyword", ["adapters", "permission_coordinator", "secret_store"]
)
def test_daemon_refuses_conflicting_dependencies(tmp_path, keyword):
    secrets = daemon.EphemeralSecretStore()
    service = SupervisionService(
        InMemoryStore(),
        adapters={"agy": AgyAdapter(secret_store=secrets)},
        permission_coordinator=HeldPermissionCoordinator(),
    )
    path = tmp_path / "hub.sock"
    with pytest.raises(ValueError, match=keyword):
        if keyword == "adapters":
            daemon.SupervisionDaemon(
                path, service, adapters={"agy": AgyAdapter(secret_store=secrets)}
            )
        elif keyword == "permission_coordinator":
            daemon.SupervisionDaemon(
                path, service, permission_coordinator=HeldPermissionCoordinator()
            )
        else:
            daemon.SupervisionDaemon(
                path, service, secret_store=daemon.EphemeralSecretStore()
            )


def test_socket_resources_are_shared(tmp_path):
    path = tmp_path / "hub.sock"
    service = build_service(path, InMemoryStore())
    instance = daemon.SupervisionDaemon(path, service, adapters=dict(service.adapters))
    assert instance.secret_store is service.adapters["agy"].secret_store
    assert (
        instance.permission_coordinator
        is service.adapters["claude"].permission_coordinator
    )
    assert instance.process_owner is service.process_owner
    assert instance.process_owner.directory == tmp_path / "hub.sock.processes"
    with pytest.raises(ValueError, match="socket_path"):
        daemon.SupervisionDaemon(tmp_path / "other.sock", service)


def test_codex_receives_daemon_owner_at_construction(tmp_path, monkeypatch):
    from denubis_supervision.adapters.codex import CodexAdapter

    owners = []
    init = CodexAdapter.__init__

    def record_owner(self, **kwargs):
        owners.append(kwargs.get("process_owner"))
        init(self, **kwargs)

    monkeypatch.setattr(CodexAdapter, "__init__", record_owner)
    service = build_service(tmp_path / "hub.sock", InMemoryStore())
    assert owners == [service.process_owner]
