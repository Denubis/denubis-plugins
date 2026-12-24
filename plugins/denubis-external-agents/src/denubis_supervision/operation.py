"""What one row of the operation table can say, and who counts as its caller."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum, auto
from typing import Any, Literal

from denubis_supervision.tmux import PANE_TIMEOUT

DEFAULT_IO_TIMEOUT = 5.0


class Caller(Enum):
    # Use when caller metadata may register or refresh the calling session.
    REGISTER_IF_KNOWN = auto()
    # Use when the request names another presence and must preserve the caller.
    EXISTING_TARGET = auto()
    # Use for listings that require a verified caller without changing session state.
    CONFIRMED = auto()
    # Use for diagnostics that must still run when tmux is unavailable.
    BEST_EFFORT = auto()
    # Use when the service must find the session itself. Nothing is registered.
    CALLING_PROCESS = auto()


type Option = tuple[tuple[str, ...], dict[str, Any]]


def option(*flags: str, **settings: Any) -> Option:
    return flags, settings


@dataclass(frozen=True)
class Command:
    # One word, or two with the first in `requests.COMMAND_GROUPS`. A word there may
    # also be a command alone.
    name: str
    help: str
    options: tuple[Option, ...] = ()
    builder: Literal["registration", "binding", "return"] | None = None
    local: tuple[str, ...] = ()
    inspection: bool = False
    rename: tuple[tuple[str, str], ...] = ()
    # Of the flags in each group, exactly one is given.
    one_of: tuple[tuple[str, ...], ...] = ()
    # Print what the tool gives its model, without the envelope of the socket.
    as_tool: bool = False


@dataclass(frozen=True)
class Operation:
    handler: str
    arguments: Literal["keywords", "mapping", "none", "caller"] = "keywords"
    pass_caller: bool = False
    caller: Caller = Caller.REGISTER_IF_KNOWN
    read_only: bool = False
    forward_identity: bool = False
    fallback_pane: bool = False
    reviewer_allowed: bool = False
    large_reply: bool = False
    pane_timeout: float = PANE_TIMEOUT
    health_check: bool = False
    approval: bool = False
    harness_field: str | None = None
    # A default wait leaves the transport's configured timeout in force.
    wait: float = DEFAULT_IO_TIMEOUT
    timeout_margin: float | None = None
    review_timeout: bool = False
    # The client names the message, and sends it again when no answer comes.
    names_message: bool = False
    # The request by which the client confirms that it holds the messages it asked for.
    confirm_with: str | None = None
    command: Command | None = None
    tool: dict[str, Any] | None = None
    defaults: tuple[tuple[str, str], ...] = ()

    def timeout(self, params: dict[str, Any]) -> float | None:
        if self.timeout_margin is not None and (
            not self.review_timeout or params.get("wait")
        ):
            return float(params["timeout"]) + self.timeout_margin
        return None if self.wait == DEFAULT_IO_TIMEOUT else self.wait
