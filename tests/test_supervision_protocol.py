from __future__ import annotations

import json

import pytest
from denubis_supervision.adapters.base import (
    UNIVERSAL_CAPABILITIES,
    Capability,
    refused_unsupported,
)
from denubis_supervision.protocol import (
    PROTOCOL_VERSION,
    ErrorCode,
    ProtocolError,
    Request,
    Response,
    decode_request,
    decode_response,
    encode_message,
)


def test_request_round_trip() -> None:
    req = Request(
        method="ping",
        params={"hello": "world"},
        caller_presence_id="0193a2b0-0000-7000-8000-000000000001",
    )
    raw = encode_message(req)
    assert raw.endswith("\n")
    parsed = decode_request(raw)
    assert parsed.version == PROTOCOL_VERSION
    assert parsed.method == "ping"
    assert parsed.params == {"hello": "world"}
    assert parsed.request_id == req.request_id
    assert parsed.caller_presence_id == req.caller_presence_id


def test_response_success_and_failure_round_trip() -> None:
    ok_resp = Response.success("req-1", {"daemon_epoch": 3})
    parsed_ok = decode_response(encode_message(ok_resp))
    assert parsed_ok.ok is True
    assert parsed_ok.request_id == "req-1"
    assert parsed_ok.result == {"daemon_epoch": 3}
    assert parsed_ok.error is None

    err_resp = Response.failure(
        "req-2",
        ErrorCode.EDGE_EXPIRED,
        "edge has expired",
        details={"edge_id": "e1"},
    )
    parsed_err = decode_response(encode_message(err_resp))
    assert parsed_err.ok is False
    assert parsed_err.error is not None
    assert parsed_err.error.code == ErrorCode.EDGE_EXPIRED.value
    assert parsed_err.error.message == "edge has expired"
    assert parsed_err.error.details == {"edge_id": "e1"}


def test_a_lone_surrogate_crosses_the_wire_both_ways() -> None:
    text = "caf\u00e9 \U0001f600 \ud83d"
    request = Request(method="ping", params={"text": text})
    assert decode_request(encode_message(request).encode()).params == {"text": text}
    response = Response.success("req-1", {"text": text})
    assert decode_response(encode_message(response).encode()).result == {"text": text}


def test_required_error_codes_present() -> None:
    expected = {
        "service_unavailable",
        "edge_expired",
        "unsupported_capability",
        "refused",
        "mandate_violation",
    }
    actual = {code.value for code in ErrorCode}
    assert expected <= actual


def test_decode_request_rejects_bad_version_and_malformed_json() -> None:
    for bad_text in ("{not-json\n", b"\xff\n"):
        with pytest.raises(ProtocolError) as exc_bad_text:
            decode_request(bad_text)
        assert exc_bad_text.value.code is ErrorCode.INVALID_REQUEST

    bad_ver = json.dumps({"version": 999, "request_id": "r1", "method": "ping"})
    with pytest.raises(ProtocolError) as exc_bad_ver:
        decode_request(bad_ver)
    assert exc_bad_ver.value.code is ErrorCode.INVALID_REQUEST


def test_adapter_refused_unsupported_capability() -> None:
    result = refused_unsupported(Capability.APPROVE, UNIVERSAL_CAPABILITIES)
    assert result.ok is False
    assert result.status == "refused"
    assert result.error_code == ErrorCode.UNSUPPORTED_CAPABILITY.value
    assert Capability.SEND.value in result.declared_capabilities
    assert Capability.APPROVE.value not in result.declared_capabilities


def test_legacy_classifier_exports_and_basic_classification() -> None:
    from denubis_supervision.legacy_classifier import (
        BUSY_SPINNERS,
        HeldSessions,
        Observation,
        ObservationKind,
        _main_rollout,
        classify_snapshot,
        held_sessions,
    )

    assert len(BUSY_SPINNERS) > 0
    obs_busy = classify_snapshot("⠋ Working", "some output")
    assert isinstance(obs_busy, Observation)
    assert obs_busy.kind is ObservationKind.BUSY

    obs_done = classify_snapshot("Ready", "• Completed the task cleanly.")
    assert obs_done.kind is ObservationKind.DONE

    obs_q = classify_snapshot("Ready", "• Should I proceed with step 2?")
    assert obs_q.kind is ObservationKind.QUESTION

    empty = HeldSessions(ids=frozenset(), rollouts={}, lock_paths={})
    assert _main_rollout(empty) is None
    assert callable(held_sessions)
