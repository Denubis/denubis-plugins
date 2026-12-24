"""Observe writes during daemon assembly, including writes through service setters."""

import pytest
from denubis_supervision import daemon
from denubis_supervision.adapters.agy import AgyAdapter
from denubis_supervision.adapters.claude import HeldPermissionCoordinator
from denubis_supervision.build import build_service
from denubis_supervision.service import InMemoryStore, SupervisionService


@pytest.mark.parametrize(
    "route", ["bare", "adapters", "permission_coordinator", "main"]
)
def test_daemon_finishes_wiring_in_constructor(route, tmp_path, monkeypatch):
    built = []
    writes = []
    init = SupervisionService.__init__
    assign = SupervisionService.__setattr__

    def record_construction(self, *args, **kwargs):
        init(self, *args, **kwargs)
        built.append(self)

    def record_write(self, name, value):
        if any(self is service for service in built):
            writes.append(name)
        assign(self, name, value)

    monkeypatch.setattr(SupervisionService, "__init__", record_construction)
    monkeypatch.setattr(SupervisionService, "__setattr__", record_write)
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
    assert writes == []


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
