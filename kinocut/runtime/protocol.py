"""Canonical record encoding shared by every voice-session adapter (contract D12).

One encoding for every surface: sorted keys, compact separators, UTF-8, no float formatting
ambiguity (records carry no floats). A record travels as ``{"record_type", "contract_version",
"record"}`` and re-parses into the same typed value object, so a CLI, a Python client and an MCP
adapter can be compared byte for byte for the same command stream.
"""

from __future__ import annotations

import json
from typing import Any, TypeVar

from pydantic import BaseModel, ValidationError

from kinocut.contracts.capability import VoiceSessionReport
from kinocut.contracts.conversation import (
    CommandReceipt,
    SessionSnapshot,
    TurnEnvelope,
    TurnResult,
)

CONTRACT_VERSION = 1

RECORD_TYPES: dict[str, type[BaseModel]] = {
    "TurnEnvelope": TurnEnvelope,
    "TurnResult": TurnResult,
    "CommandReceipt": CommandReceipt,
    "SessionSnapshot": SessionSnapshot,
    "VoiceSessionReport": VoiceSessionReport,
}

T = TypeVar("T", bound=BaseModel)


class RecordDecodeError(ValueError):
    """A wire payload is not a record of this protocol."""


def canonical_json(value: Any) -> str:
    """The one JSON encoding: sorted keys, compact separators, non-ASCII kept, floats forbidden."""
    _reject_floats(value)
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        allow_nan=False,
        check_circular=False,
    )


def _reject_floats(value: Any) -> None:
    if isinstance(value, float):
        raise RecordDecodeError("a wire record carries no floats (exact integers, ratios or decimals only)")
    if isinstance(value, dict):
        for item in value.values():
            _reject_floats(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            _reject_floats(item)


def canonical_bytes(record: BaseModel) -> bytes:
    """Canonical UTF-8 bytes of one typed record (``model_dump(mode="json")`` then canonical JSON)."""
    payload = record.model_dump(mode="json")
    _reject_floats(payload)
    return canonical_json(payload).encode("utf-8")


def record_to_wire(record: BaseModel) -> dict[str, Any]:
    """Wrap one typed record for transport: its type name, the contract version and the record itself."""
    name = type(record).__name__
    if name not in RECORD_TYPES or RECORD_TYPES[name] is not type(record):
        raise RecordDecodeError(f"{name} is not a record of this protocol")
    return {
        "record_type": name,
        "contract_version": CONTRACT_VERSION,
        "record": record.model_dump(mode="json"),
    }


def wire_to_record(payload: Any) -> BaseModel:
    """Parse a wire envelope into its typed record; an unknown type or field is refused, never ignored."""
    if not isinstance(payload, dict) or set(payload) != {"record_type", "contract_version", "record"}:
        raise RecordDecodeError("a wire record is exactly {record_type, contract_version, record}")
    if payload["contract_version"] != CONTRACT_VERSION:
        raise RecordDecodeError(f"unsupported contract version {payload['contract_version']!r}")
    model = RECORD_TYPES.get(payload["record_type"])
    if model is None:
        raise RecordDecodeError(f"unknown record type {payload['record_type']!r}")
    _reject_floats(payload["record"])  # before validation: a lax `int` field would otherwise accept 1.0
    try:
        return model.model_validate(payload["record"])
    except ValidationError as exc:
        raise RecordDecodeError(
            f"the {payload['record_type']} record is not valid: {exc.error_count()} error(s)"
        ) from None


def envelope_bytes(record: BaseModel) -> bytes:
    """Canonical UTF-8 bytes of one wire envelope (the exact inverse of :func:`parse_record`).

    Every adapter emits this line for a record; two adapters that ran the same command stream
    must produce the same bytes (contract D12).
    """
    payload = record_to_wire(record)
    _reject_floats(payload["record"])
    return canonical_json(payload).encode("utf-8")


def parse_record(text: str | bytes) -> BaseModel:
    """Parse canonical JSON text into a typed record (the inverse of ``canonical_bytes`` on the envelope)."""
    try:
        return wire_to_record(json.loads(text))
    except json.JSONDecodeError as exc:
        raise RecordDecodeError(f"a wire record is JSON: {exc.msg}") from None


__all__ = [
    "CONTRACT_VERSION",
    "RECORD_TYPES",
    "RecordDecodeError",
    "canonical_bytes",
    "canonical_json",
    "envelope_bytes",
    "parse_record",
    "record_to_wire",
    "wire_to_record",
]
