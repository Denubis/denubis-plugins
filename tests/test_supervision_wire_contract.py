"""The generated RPC, MCP and CLI interfaces match the checked-in snapshot."""

from supervision_wire_contract import SNAPSHOT, render_contract


def test_supervision_wire_contract_matches_snapshot() -> None:
    assert render_contract() == SNAPSHOT.read_text(encoding="utf-8")
