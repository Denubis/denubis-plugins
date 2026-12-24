"""Who a message to a project, a list or all goes to, at the moment that it is sent.

Git and `/proc` are asked here, before the record is: no lock waits for them.
"""

from __future__ import annotations

import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from denubis_supervision import mail_text
from denubis_supervision.delivery import caller_gone
from denubis_supervision.mail_caller import calling_process
from denubis_supervision.processes import working_folder
from denubis_supervision.protocol import ErrorCode, ProtocolError

if TYPE_CHECKING:
    from collections.abc import Iterable, Mapping, Sequence

GIT_SECONDS = 2.0


@dataclass(frozen=True)
class Group:
    """A group as a message names it, and those of its sessions that run."""

    audience: str
    # The folder of a project or the name of a list. There is only one `all`.
    name: str | None
    sessions: tuple[str, ...]
    # Of a list, also those that do not run.
    members: tuple[str, ...] = ()


def asked_for(to: str) -> tuple[str, str] | None:
    """Split the name of a group into its kind and the rest, or return None.

    Raise ValueError when it begins as a group's and goes on as none.
    """
    match to.partition(":"):
        case ("project" | "all" as kind, "", _):
            return kind, ""
        case ("project", _, folder) if folder:
            return "project", folder
        case ("list", ":", name):
            mail_text.check_list_name(name)
            return "list", name
        case ("project" | "list" | "all", _, _):
            raise ValueError(mail_text.NO_GROUP)
    return None


def find(
    asked: tuple[str, str],
    me: Mapping[str, Any],
    running: Iterable[Mapping[str, Any]],
    lists: Mapping[str, Sequence[str]],
) -> Group:
    """Return the group with those of the `running` sessions in it, without `me`.

    It may be empty: only the record can say whether this is a second try of a
    message that is stored.
    """
    kind, name = asked
    folders = {
        row["address"]: row["project_realpath"]
        for row in running
        if row["address"] != me["address"]
    }
    if kind == "all":
        return Group(kind, None, tuple(folders))
    if kind == "list":
        members = tuple(lists.get(name, ()))
        return Group(
            kind, name, tuple(each for each in members if each in folders), members
        )
    wanted = _folder(name, me)
    found = projects([wanted, *folders.values()])
    project = found[wanted]
    same = [address for address, folder in folders.items() if found[folder] == project]
    return Group(kind, project, tuple(same))


def _folder(name: str, me: Mapping[str, Any]) -> str:
    """Return a folder that was named, from the writer's own, or that one itself.

    A `~` is still there: no shell replaces one that stands behind a colon.
    """
    folder = Path(name)
    with suppress(RuntimeError):  # There is no user of that name.
        folder = folder.expanduser()
    if not folder.is_absolute():
        folder = Path(_own_folder(me), folder)
    return str(folder.resolve())


def _own_folder(me: Mapping[str, Any]) -> str:
    """Return a session's folder, or the one in which the human runs the command."""
    if me["address"] != mail_text.HUMAN.address:
        return me["project_realpath"]
    pid = calling_process.get()
    folder = None if pid is None else working_folder(pid)
    # The number of a caller that has gone may by now be another process's.
    if folder is None or caller_gone.get()():
        raise ProtocolError(ErrorCode.REFUSED, mail_text.NO_FOLDER)
    return folder


def projects(folders: Iterable[str]) -> dict[str, str]:
    """Name the project of each folder: its repository, whichever worktree it is in.

    Git is asked about all folders at once, so that one on which it hangs costs the
    others nothing. A folder for which it gives no answer stands for itself.
    """
    distinct = sorted(set(folders))
    with ThreadPoolExecutor(max_workers=max(1, len(distinct))) as pool:
        return dict(zip(distinct, pool.map(_project, distinct), strict=True))


def _project(folder: str) -> str:
    # These name the repository of whoever started the service.
    clean = {key: value for key, value in os.environ.items() if key[:4] != "GIT_"}
    where = ["--path-format=absolute", "--git-common-dir"]
    try:
        answer = subprocess.run(
            ["git", "-C", folder, "rev-parse", *where],
            env=clean,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            encoding="utf-8",
            errors="backslashreplace",
            timeout=GIT_SECONDS,
            check=True,
        )
    except OSError, subprocess.SubprocessError:
        return folder
    common = Path(answer.stdout.removesuffix("\n"))
    return str(common.parent if common.name == ".git" else common)
