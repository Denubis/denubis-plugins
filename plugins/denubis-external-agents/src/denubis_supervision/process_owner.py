"""Own process groups and recover the groups left by a previous owner."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import tempfile
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from denubis_supervision.processes import read_process

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence
    from concurrent.futures import Future

SHUTDOWN_BUDGET_SECONDS = 6.0
_TERM_SECONDS = 2.0
_KILL_SECONDS = 2.0
_POLL_SECONDS = 0.025
_SERVER_REGISTRATION_SECONDS = 60.0
_PROC = Path("/proc")
OWNER_SUFFIX = ".owner.json"


class ProcessCleanupError(RuntimeError):
    """The group or its files could not be safely cleaned up."""


class _LeaderGoneError(ProcessCleanupError):
    """Without its leader, a group cannot be shown to be the recorded one."""


@dataclass(frozen=True)
class ProcessStatus:
    pid: int
    pgid: int
    state: str
    start_time: int | None

    @property
    def exited(self) -> bool:
        return self.state.startswith(("Z", "X"))


def _proc_status(pid: int) -> ProcessStatus | None:
    process = read_process(pid)
    if process is None:
        return None
    return ProcessStatus(pid, process.group, process.state, process.start_time)


def _ps_statuses() -> list[ProcessStatus]:
    result = subprocess.run(
        ["ps", "-A", "-o", "pid=,pgid=,stat="],
        check=True,
        capture_output=True,
        text=True,
        timeout=1,
    )
    return [
        ProcessStatus(int(pid), int(pgid), state, None)
        for pid, pgid, state in (line.split() for line in result.stdout.splitlines())
    ]


def _status(pid: int) -> ProcessStatus | None:
    if _PROC.is_dir():
        return _proc_status(pid)
    return next((process for process in _ps_statuses() if process.pid == pid), None)


def group_members(pgid: int) -> tuple[ProcessStatus, ...]:
    """List the members of a process group, including exited, unreaped leaders."""
    if _PROC.is_dir():
        candidates = (
            _proc_status(int(path.name))
            for path in _PROC.iterdir()
            if path.name.isascii() and path.name.isdecimal()
        )
    else:
        candidates = iter(_ps_statuses())
    return tuple(
        sorted(
            (proc for proc in candidates if proc is not None and proc.pgid == pgid),
            key=lambda proc: proc.pid,
        )
    )


@dataclass(frozen=True)
class OwnerRecord:
    pgid: int
    start_time: int | None
    socket_paths: tuple[str, ...]
    presence_id: str | None
    kind: str


def socket_record_path(socket: Path) -> Path:
    return socket.with_name(socket.name + OWNER_SUFFIX)


def read_owner_record(path: Path) -> OwnerRecord:
    """Read a current owner record or the previous Codex socket sidecar."""
    try:
        data = json.loads(path.read_text())
        if "pgid" not in data:
            socket = Path(data["socket_path"])
            if socket_record_path(socket) != path:
                raise ValueError("legacy socket does not match its sidecar")
            data = {
                "pgid": data["pid"],
                "start_time": None,
                "socket_paths": [str(socket)],
                "presence_id": None,
                "kind": "codex_legacy",
            }
        pgid, start = _read_group_key(data["pgid"], data["start_time"])
        sockets, presence, kind = _read_record_metadata(data)
        return OwnerRecord(pgid, start, sockets, presence, kind)
    except (OSError, ValueError, TypeError, KeyError) as exc:
        raise ProcessCleanupError(f"{path}: {exc}") from exc


def _read_group_key(pgid: object, start: object) -> tuple[int, int | None]:
    if type(pgid) is not int or pgid <= 1 or pgid == os.getpgrp():
        raise ValueError("invalid process group id")
    if start is not None and (type(start) is not int or start < 0):
        raise ValueError("invalid process start time")
    return pgid, start


def _read_record_metadata(
    data: Mapping[str, object],
) -> tuple[tuple[str, ...], str | None, str]:
    sockets = data["socket_paths"]
    presence = data["presence_id"]
    kind = data["kind"]
    if not isinstance(sockets, list):
        raise ValueError("invalid socket paths")
    paths: list[str] = []
    for socket in sockets:
        if not isinstance(socket, str) or not Path(socket).is_absolute():
            raise ValueError("invalid socket path")
        paths.append(socket)
    if (presence is not None and not isinstance(presence, str)) or not isinstance(
        kind, str
    ):
        raise ValueError("invalid presence id or child kind")
    return tuple(paths), presence, kind


def _write_record(path: Path, record: OwnerRecord) -> None:
    fd, temporary = tempfile.mkstemp(prefix=".owner-", dir=path.parent)
    try:
        with os.fdopen(fd, "w") as stream:
            json.dump(asdict(record), stream)
        Path(temporary).replace(path)
    finally:
        Path(temporary).unlink(missing_ok=True)


def _gone(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return True
    return False


def _signal(pgid: int, signum: int) -> None:
    try:
        os.killpg(pgid, signum)
    except ProcessLookupError:
        # The subsequent group inspection establishes whether cleanup succeeded.
        return


def _wait_until(ready: Callable[[], bool], deadline: float) -> bool:
    while not ready():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return False
        time.sleep(min(remaining, _POLL_SECONDS))
    return True


def _members_description(pgid: int) -> str:
    pids = ", ".join(str(member.pid) for member in group_members(pgid))
    return f"group {pgid} members: {pids or 'unconfirmed'}"


def _stop_group(
    pgid: int, ready: Callable[[], bool], *, send: Callable[[int, int], None] = _signal
) -> None:
    for signum, seconds in (
        (signal.SIGTERM, _TERM_SECONDS),
        (signal.SIGKILL, _KILL_SECONDS),
    ):
        send(pgid, signum)
        if _wait_until(ready, time.monotonic() + seconds):
            return
    raise ProcessCleanupError(f"stop not confirmed for {_members_description(pgid)}")


def _remove_record(path: Path, record: OwnerRecord) -> None:
    for socket in record.socket_paths:
        Path(socket).unlink(missing_ok=True)
    path.unlink(missing_ok=True)


def stop_recorded_group(path: Path, *, exit_grace: float = 0) -> None:
    """Stop a group as an external reader, or preserve the record on uncertainty."""
    try:
        record = read_owner_record(path)
    except ProcessCleanupError as exc:
        if isinstance(exc.__cause__, FileNotFoundError):
            return
        raise
    try:
        if not _wait_until(lambda: _gone(record.pgid), time.monotonic() + exit_grace):
            _stop_as_reader(record)
        _remove_record(path, record)
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise ProcessCleanupError(f"{path}: {exc}") from exc


def _stop_as_reader(record: OwnerRecord) -> None:
    def send(pgid: int, signum: int) -> None:
        if _gone(pgid):
            return
        try:
            _confirm_reader_identity(record)
        except _LeaderGoneError:
            # Closing a pane hangs up its whole group, and members can outlive the
            # leader. Signal none of them, but let them exit before giving up.
            if signum == signal.SIGTERM:
                return
            raise
        _signal(pgid, signum)

    _stop_group(record.pgid, lambda: _gone(record.pgid), send=send)


def _confirm_reader_identity(record: OwnerRecord) -> None:
    leader = _status(record.pgid)
    if leader is None or leader.exited:
        raise _LeaderGoneError(f"leader gone for {_members_description(record.pgid)}")
    if record.start_time is None:
        raise ProcessCleanupError(
            f"no recorded start time for {_members_description(record.pgid)}"
        )
    if leader.start_time != record.start_time or leader.pgid != record.pgid:
        raise ProcessCleanupError(
            f"leader {record.pgid} start time or group has changed"
        )


def _inspect_group(
    record: OwnerRecord, path: Path, details: dict[str, Any], *, stop_failed: bool
) -> dict[str, Any] | None:
    if stop_failed:
        details["error"] = "previous stop failed"
        return None
    group = None
    try:
        members = group_members(record.pgid)
        if members:
            group = {
                "pgid": record.pgid,
                "members": [m.pid for m in members],
                "record": str(path),
            }
            _confirm_reader_identity(record)
    except (
        OSError,
        ValueError,
        subprocess.SubprocessError,
        ProcessCleanupError,
    ) as exc:
        details["error"] = str(exc)
    return group


class OwnedProcess:
    """A starter's handle. Its Popen must stay unreaped until the group is checked."""

    def __init__(self, proc: subprocess.Popen[bytes], path: Path, record: OwnerRecord):
        self._proc = proc
        self.path = path
        self.record = record
        self._stop_lock = threading.Lock()
        self._registration_deadline = time.monotonic() + _SERVER_REGISTRATION_SECONDS
        self.stop_failed = False

    @property
    def pid(self) -> int:
        return self.record.pgid

    def exited(self) -> bool:
        if self._proc.returncode is not None:
            return True
        status = _status(self.pid)
        return status is None or status.exited

    def set_presence(self, presence_id: str) -> None:
        with self._stop_lock:
            if self._proc.returncode is None and self.record.presence_id != presence_id:
                self._registration_deadline = 0.0
                record = replace(self.record, presence_id=presence_id)
                _write_record(self.path, record)
                self.record = record

    def checked_registration(self) -> tuple[OwnerRecord, bool]:
        with self._stop_lock:
            if read_owner_record(self.path) != self.record:
                raise ProcessCleanupError(f"owner record changed for group {self.pid}")
            starting = self.record.presence_id is None and (
                self.record.kind == "reviewer"
                or (
                    self.record.kind == "codex_app_server"
                    and time.monotonic() < self._registration_deadline
                )
            )
            return self.record, starting and not self.stop_failed

    def wait(self, timeout: float) -> int:
        """Wait for a normal exit without reaping, then clean up any descendants."""
        if not _wait_until(self.exited, time.monotonic() + timeout):
            raise subprocess.TimeoutExpired(self._proc.args, timeout)
        return self.stop()

    def _only_exited_leader(self) -> bool:
        members = group_members(self.pid)
        return len(members) == 1 and members[0].pid == self.pid and members[0].exited

    def stop(self) -> int:
        with self._stop_lock:
            return self._stop_checked()

    def stop_if_unchanged(self, observed: OwnerRecord) -> bool:
        with self._stop_lock:
            if self.record != observed:
                return False
            self._stop_checked()
            return True

    def _stop_checked(self) -> int:
        try:
            result = self._stop_unlocked()
        except ProcessCleanupError:
            self.stop_failed = True
            raise
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            self.stop_failed = True
            raise ProcessCleanupError(f"{self.path}: {exc}") from exc
        self.stop_failed = False
        return result

    def _stop_unlocked(self) -> int:
        if self._proc.returncode is None:
            if not self._only_exited_leader():
                _stop_group(self.pid, self._only_exited_leader)
            self._proc.wait()
        if not _gone(self.pid):
            raise ProcessCleanupError(
                f"group {self.pid} remains after reaping its leader"
            )
        _remove_record(self.path, self.record)
        return self._proc.returncode


def _active(record: OwnerRecord, presences: set[str] | Callable[[str], bool]) -> bool:
    key = record.presence_id
    return key is not None and (
        key in presences if isinstance(presences, set) else presences(key)
    )


class ProcessOwner:
    """Launch and close all the groups owned by one daemon or wrapper."""

    def __init__(
        self, directory: Path | None = None, *, legacy_directory: Path | None = None
    ) -> None:
        self.directory = directory
        self.legacy_directory = legacy_directory
        self._owned: set[OwnedProcess] = set()
        self._registering: dict[Path, OwnerRecord] = {}
        self._lock = threading.Lock()
        self._closing = False

    def start(
        self,
        argv: Sequence[str],
        *,
        kind: str,
        sockets: tuple[Path, ...] = (),
        presence_id: str | None = None,
        record_path: Path | None = None,
        cwd: str | Path | None = None,
        env: Mapping[str, str] | None = None,
        stdout=None,
        stderr=None,
    ) -> OwnedProcess:
        with self._lock:
            if self._closing:
                raise ProcessCleanupError("process owner is shutting down")
            path = self._record_path(record_path, sockets)
            if path.exists() or path.is_symlink():
                raise ProcessCleanupError(f"owner record already exists: {path}")
            proc = subprocess.Popen(
                argv,
                cwd=cwd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=stdout,
                stderr=stderr,
                start_new_session=True,
            )
            # Keep the handle even if a subsequent read or write fails.
            record = OwnerRecord(
                proc.pid,
                None,
                tuple(str(p.absolute()) for p in sockets),
                presence_id,
                kind,
            )
            child = OwnedProcess(proc, path, record)
            self._owned.add(child)
            try:
                status = _status(proc.pid)
                if status is not None:
                    child.record = replace(record, start_time=status.start_time)
                _write_record(path, child.record)
            except OSError, ValueError, subprocess.SubprocessError:
                child.stop()
                self._owned.discard(child)
                raise
            return child

    def record_external_group(self, pid: int, *, kind: str, record_path: Path) -> Path:
        """Record a group whose leader is parented and reaped outside the daemon."""
        with self._lock:
            if self._closing:
                raise ProcessCleanupError("process owner is shutting down")
            path = self.external_group_path(record_path)
            try:
                path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
                _read_group_key(pid, None)
                status = _status(pid)
                if status is None or status.exited or status.pgid != pid:
                    raise ProcessCleanupError(
                        f"process {pid} is not a live group leader"
                    )
                if path.exists() or path.is_symlink():
                    raise ProcessCleanupError(f"owner record already exists: {path}")
                record = OwnerRecord(pid, status.start_time, (), None, kind)
                _write_record(path, record)
                self._registering[path] = record
            except (OSError, ValueError, subprocess.SubprocessError) as exc:
                raise ProcessCleanupError(f"{path}: {exc}") from exc
            return path

    def external_group_path(self, record_path: Path) -> Path:
        if self.directory is None:
            return record_path
        return self.directory / record_path.name

    def set_external_presence(self, path: Path, presence_id: str, *, pid: int) -> None:
        with self._lock:
            if self._closing:
                raise ProcessCleanupError("process owner is shutting down")
            record = read_owner_record(path)
            if record.pgid != pid:
                raise ProcessCleanupError(f"pane process no longer matches {path}")
            try:
                _write_record(path, replace(record, presence_id=presence_id))
                self._registering.pop(path, None)
            except OSError as exc:
                raise ProcessCleanupError(f"{path}: {exc}") from exc

    def cancel_registration(self, path: Path) -> None:
        with self._lock:
            self._registering.pop(path, None)

    def _record_path(self, path: Path | None, sockets: tuple[Path, ...]) -> Path:
        if self.directory is not None:
            self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
            return self.directory / (str(uuid.uuid7()) + OWNER_SUFFIX)
        if path is not None:
            return path
        return socket_record_path(sockets[0].absolute())

    def stop(self, child: OwnedProcess) -> int:
        status = child.stop()
        with self._lock:
            self._owned.discard(child)
        return status

    def wait(self, child: OwnedProcess, timeout: float) -> int:
        status = child.wait(timeout)
        with self._lock:
            self._owned.discard(child)
        return status

    def presence_of(self, pid: int, start_time: int) -> str | None:
        """Name the session of the owned process with this number and start time."""
        with self._lock:
            records = [child.record for child in self._owned]
        # A service that was killed leaves its processes running and only their files.
        for path in self.records():
            try:
                records.append(read_owner_record(path))
            except ProcessCleanupError:
                continue  # It names no session. `diagnostics` reports the file.
        return next(
            (
                record.presence_id
                for record in records
                if (record.pgid, record.start_time) == (pid, start_time)
            ),
            None,
        )

    def stop_presence(self, presence_id: str) -> None:
        with self._lock:
            children = tuple(
                child
                for child in self._owned
                if child.record.presence_id == presence_id
            )
        for child in children:
            self.stop(child)

    def _child_on(self, socket: Path) -> OwnedProcess | None:
        with self._lock:
            return next(
                (
                    child
                    for child in self._owned
                    if str(socket) in child.record.socket_paths
                ),
                None,
            )

    def assign_socket(self, socket: Path, presence_id: str) -> None:
        """Record whose server listens here, also when an earlier service started it."""
        absolute = socket.absolute()
        if child := self._child_on(absolute):
            child.set_presence(presence_id)
            return
        for path in self.records():
            try:
                record = read_owner_record(path)
            except ProcessCleanupError:
                continue  # It names no server. `diagnostics` reports the file.
            if str(absolute) in record.socket_paths:
                _write_record(path, replace(record, presence_id=presence_id))

    def stop_socket(self, socket: Path) -> None:
        absolute = socket.absolute()
        child = self._child_on(absolute)
        if child is not None:
            self.stop(child)
            return
        for path in self.records((socket_record_path(absolute),)):
            if str(absolute) in read_owner_record(path).socket_paths:
                stop_recorded_group(path)
                return

    def records(self, legacy: Sequence[Path] = ()) -> list[Path]:
        paths = (
            set(self.directory.glob(f"*{OWNER_SUFFIX}")) if self.directory else set()
        )
        paths.update(path for path in legacy if path.is_file())
        return sorted(paths)

    def _sweep_paths(self, legacy: Sequence[Path] = ()) -> list[Path]:
        paths = set(self.records(legacy))
        if self.legacy_directory:
            paths.update(self.legacy_directory.glob(f"codex-*.sock{OWNER_SUFFIX}"))
        return sorted(paths)

    def _ownership(self, path: Path) -> tuple[OwnerRecord, bool, OwnedProcess | None]:
        """Read the record under the same lock as its registration handoff."""
        with self._lock:
            child = next((item for item in self._owned if item.path == path), None)
            if child is None:
                record = read_owner_record(path)
                pending = self._registering.get(path)
                if pending and pending != record:
                    raise ProcessCleanupError(
                        f"owner record changed for group {record.pgid}"
                    )
                return record, pending is not None, None
        record, starting = child.checked_registration()
        return record, starting, child

    def _socket_candidates(self) -> set[Path]:
        sockets = (
            set(self.legacy_directory.glob("codex-*.sock"))
            if self.legacy_directory
            else set()
        )
        if self.directory:
            sockets.update(self.directory.glob("*.sock"))
        return sockets

    @staticmethod
    def _existing_sockets(record: OwnerRecord) -> set[Path]:
        return {path for path in map(Path, record.socket_paths) if path.exists()}

    def diagnostics(
        self, active_presences: set[str] | Callable[[str], bool]
    ) -> dict[str, Any]:
        records: dict[str, Any] = {}
        groups = []
        in_progress = []
        sockets = self._socket_candidates()
        for path in self._sweep_paths():
            try:
                record, held, child = self._ownership(path)
            except ProcessCleanupError as exc:
                records[str(path)] = {"error": str(exc)}
                continue
            active = _active(record, active_presences)
            if held or (active and child is not None and not child.stop_failed):
                in_progress.append({"pgid": record.pgid, "kind": record.kind})
            if held or active:
                sockets.difference_update(Path(name) for name in record.socket_paths)
                continue
            records[str(path)] = asdict(record)
            sockets.update(self._existing_sockets(record))
            group = _inspect_group(
                record,
                path,
                records[str(path)],
                stop_failed=child is not None and child.stop_failed,
            )
            if group:
                groups.append(group)
        return {
            "owner_records": records,
            "orphaned_groups": groups,
            "in_progress": in_progress,
            "leftover_sockets": sorted(map(str, sockets)),
        }

    def _sweep_record(
        self, path: Path, active_presences: set[str] | Callable[[str], bool]
    ) -> None:
        record, held, child = self._ownership(path)
        if held or _active(record, active_presences):
            return
        if child:
            # The matching starter holds the leader unreaped until group cleanup.
            if child.stop_if_unchanged(record):
                with self._lock:
                    self._owned.discard(child)
        else:
            stop_recorded_group(path)

    def sweep(
        self,
        active_presences: set[str] | Callable[[str], bool],
        legacy: Sequence[Path] = (),
    ) -> list[str]:
        errors = []
        for path in self._sweep_paths(legacy):
            try:
                self._sweep_record(path, active_presences)
            except ProcessCleanupError as exc:
                errors.append(f"{path}: {exc}")
        return errors

    def shutdown(self) -> list[str]:
        with self._lock:
            self._closing = True
            children = tuple(self._owned)
        owned_paths = {child.path for child in children}
        inherited = [path for path in self.records() if path not in owned_paths]
        if not children and not inherited:
            return []
        errors = []
        with ThreadPoolExecutor(max_workers=len(children) + len(inherited)) as executor:
            futures: list[Future[int] | Future[None]] = [
                executor.submit(self.stop, child) for child in children
            ]
            futures.extend(
                executor.submit(stop_recorded_group, path) for path in inherited
            )
            for future in futures:
                try:
                    future.result()
                except ProcessCleanupError as exc:
                    errors.append(str(exc))
        return errors
