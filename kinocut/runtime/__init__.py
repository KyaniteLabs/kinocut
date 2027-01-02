"""Language-neutral wire protocol for voice-session records (V01 contract D12, ADR-0010 section 3).

Every adapter (CLI, Python client, MCP, desktop web) carries the same typed records as canonical
JSON, so the same command stream yields byte-identical records on every surface.
"""

from kinocut.runtime.protocol import (
    CONTRACT_VERSION,
    RECORD_TYPES,
    canonical_bytes,
    canonical_json,
    parse_record,
    record_to_wire,
    wire_to_record,
)

__all__ = [
    "CONTRACT_VERSION",
    "RECORD_TYPES",
    "canonical_bytes",
    "canonical_json",
    "parse_record",
    "record_to_wire",
    "wire_to_record",
]
