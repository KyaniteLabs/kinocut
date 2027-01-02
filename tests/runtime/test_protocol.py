"""The one canonical record encoding (contract D12): sorted keys, compact, no floats, typed round trip."""

from __future__ import annotations

import json

import pytest

from kinocut.contracts.capability import VoiceSessionReport
from kinocut.contracts.conversation import CommandReceipt, TurnResult
from kinocut.runtime.protocol import (
    RECORD_TYPES,
    RecordDecodeError,
    canonical_bytes,
    canonical_json,
    envelope_bytes,
    parse_record,
    record_to_wire,
    wire_to_record,
)
from kinocut.voice.providers import voice_session_report


def test_record_types_are_the_contract_records():
    assert set(RECORD_TYPES) == {
        "TurnEnvelope",
        "TurnResult",
        "CommandReceipt",
        "SessionSnapshot",
        "VoiceSessionReport",
    }
    assert RECORD_TYPES["TurnResult"] is TurnResult and RECORD_TYPES["VoiceSessionReport"] is VoiceSessionReport


def test_canonical_json_sorts_keys_compacts_and_keeps_unicode():
    assert canonical_json({"b": 1, "a": {"é": [1, 2]}}) == '{"a":{"é":[1,2]},"b":1}'
    with pytest.raises(RecordDecodeError):
        canonical_json({"x": 1.5})
    with pytest.raises(RecordDecodeError):
        canonical_json({"x": float("nan")})


def test_envelope_bytes_round_trip_through_parse_record(make_session) -> None:
    session = make_session()
    records = session.run_stream(
        [
            {"op": "state"},
            {
                "op": "turn",
                "command_id": "c1",
                "epoch": 1,
                "base_revision_id": None,
                "utterance": "remove seconds six through eight",
            },
            {"op": "interrupt", "command_id": "i2", "epoch": 2},
        ]
    )
    for record in records:
        line = envelope_bytes(record)
        again = parse_record(line)
        assert again == record and envelope_bytes(again) == line
        assert b", " not in line and b": " not in line, "no spaces in the canonical encoding"
        assert json.loads(line)["record_type"] == type(record).__name__


def test_wire_envelopes_refuse_unknown_types_fields_and_floats(make_session) -> None:
    session = make_session()
    snapshot = session.state()
    envelope = record_to_wire(snapshot)
    assert wire_to_record(envelope) == snapshot
    with pytest.raises(RecordDecodeError):
        wire_to_record({**envelope, "record_type": "Evil"})
    with pytest.raises(RecordDecodeError):
        wire_to_record({**envelope, "record": {**envelope["record"], "surprise": 1}})
    with pytest.raises(RecordDecodeError):
        wire_to_record({**envelope, "record": {**envelope["record"], "epoch": 1.0}})
    with pytest.raises(RecordDecodeError):
        parse_record("{not json")


def test_canonical_bytes_of_a_report_has_no_floats_and_stable_ordering():
    report = voice_session_report()
    first = canonical_bytes(report)
    second = canonical_bytes(VoiceSessionReport.model_validate(report.model_dump()))
    assert first == second
    assert b".0" not in first and b"e-" not in first


def test_receipt_redelivery_answers_the_recorded_outcome_without_a_second_mutation(make_session) -> None:
    session = make_session()
    command = {"op": "interrupt", "command_id": "i1", "epoch": 1}
    first = parse_record(envelope_bytes(session.run_command(command)))
    again = parse_record(envelope_bytes(session.run_command(command)))  # redelivery answers from the journal
    assert isinstance(first, CommandReceipt) and isinstance(again, CommandReceipt)
    assert again.payload_digest == first.payload_digest and again.revision_id == first.revision_id
    assert again.outcome == "committed" and again.message != first.message, (
        "the replay is marked as the recorded outcome"
    )
    assert session.state().epoch == 1, "the epoch advanced once; the replay added nothing"
