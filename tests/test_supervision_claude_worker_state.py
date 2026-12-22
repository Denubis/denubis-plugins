"""A supervisor sees what a Claude worker is doing at the moment of asking."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import pytest
from denubis_supervision.adapters.claude import ClaudeAdapter
from denubis_supervision.inspection import format_inspection
from test_supervision_record_keeping import hub, store

if TYPE_CHECKING:
    from test_supervision_record_keeping import Hub

__all__ = ["hub", "store"]


def _shown(hub: Hub, edge: str) -> tuple[dict[str, Any], str]:
    listed = hub.client.call("list_workers", {}, caller_presence_id=hub.supervisor)
    assert listed.ok and listed.result, listed.error
    [row] = listed.result["workers"]
    seen = hub.client.call("inspect_edge", {"edge_id": edge, "readable": True})
    assert seen.ok and seen.result, seen.error
    return row, format_inspection(seen.result).splitlines()[0].rpartition(" | ")[2]


def test_the_state_is_read_again_each_time_and_not_stored(hub: Hub) -> None:
    edge = hub.bind()
    for reported, shown in (
        ("running", "running"),
        ("idle", "idle"),
        ("blocked", "waiting"),
    ):
        hub.claude_states[:] = [reported]
        row, inspected = _shown(hub, edge)
        assert (row["state"], inspected) == (shown, shown)
    assert hub.rows() == []


@pytest.mark.parametrize("can_ask", [True, False])
def test_a_state_nobody_can_read_stays_unknown(hub: Hub, can_ask: bool) -> None:
    if not can_ask:
        hub.service.adapters["claude"] = ClaudeAdapter()
    row, inspected = _shown(hub, hub.bind())
    assert (row["state"], inspected) == ("unknown", "unknown")
    assert row["error"] == "adapter did not report running or idle"
