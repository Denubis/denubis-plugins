"""Observe writes during daemon assembly, including writes through service setters."""

import pytest
from denubis_supervision import daemon
from denubis_supervision.service import InMemoryStore, SupervisionService


class PostConstructionWrites(AssertionError):
    """Only the known wiring debt is expected to fail."""


@pytest.mark.parametrize(
    "route", ["bare", "adapters", "permission_coordinator", "main"]
)
@pytest.mark.xfail(
    strict=True,
    raises=PostConstructionWrites,
    reason="Daemon still wires the constructed service",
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
        service = SupervisionService(InMemoryStore())
        if route == "adapters":
            instance = daemon.SupervisionDaemon(socket, service, adapters={})
        elif route == "permission_coordinator":
            instance = daemon.SupervisionDaemon(
                socket,
                service,
                permission_coordinator=daemon.HeldPermissionCoordinator(),
            )
        else:
            instance = daemon.SupervisionDaemon(socket, service)
        assert built == [instance.service]

    assert len(built) == 1
    if writes:
        assert sorted(writes) == [
            "_process_owner",
            "adapters",
            "permission_coordinator",
        ]
        raise PostConstructionWrites(f"{route} wrote {writes}")
