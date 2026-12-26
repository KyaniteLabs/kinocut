"""Byte-level regression baseline for the MCP tool surface.

Pins the committed fixture ``tests/fixtures/mcp_tool_surface_baseline.json``
(captured at 2cf76e98 / 1.16.5 by ``scripts/mcp_surface_baseline.py``) against
three independent re-derivations:

1. in-process registration (FastMCP internal surface),
2. a real stdio client handshake (the wire bytes registries and clients see),
3. the declarative registry tables in ``kinocut.tool_registry``.

Serialization contract shared with the capture script: per tool,
``len(json.dumps(input_schema, ensure_ascii=False, separators=(',', ':')).encode('utf-8'))``
summed per mode. Verified byte-identical for mcp SDK 1.28.1 and 1.30.0 (the
pinned range is ``mcp>=1.28.1,<2``) and identical between FastMCP's internal
``parameters`` and the wire ``inputSchema``.

If these tests fail after an *intentional* schema change, regenerate the
fixture with ``python scripts/mcp_surface_baseline.py --regenerate-baseline``
and review the diff — the failure is the point: every schema byte change on
the 1.16.5 surface must be a conscious, reviewed edit.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest

from kinocut.server import mcp
from kinocut.tool_registry import (
    CORE_TOOLS,
    configure_tool_surface,
)

ROOT = Path(__file__).resolve().parents[1]
BASELINE_PATH = ROOT / "tests" / "fixtures" / "mcp_tool_surface_baseline.json"
BASELINE = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
MODES = ("default", "all", "profile:editor")


def canonical_schema_bytes(schema: dict) -> bytes:
    return json.dumps(schema, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


@pytest.fixture(autouse=True)
def _restore_full_surface():
    """Keep the session-wide full catalog intact regardless of test outcome."""
    yield
    configure_tool_surface("all")


def _in_process_surface(mode: str) -> dict[str, tuple[int, str]]:
    # The default mode is selected by an empty (or "core") selector — the
    # literal string "default" is not a valid KINOCUT_TOOLS value.
    configure_tool_surface("" if mode == "default" else mode)
    tools = asyncio.run(mcp.list_tools())
    return {
        tool.name: (
            len(canonical_schema_bytes(tool.inputSchema)),
            hashlib.sha256(canonical_schema_bytes(tool.inputSchema)).hexdigest(),
        )
        for tool in tools
    }


def _baseline_surface(mode: str) -> dict[str, tuple[int, str]]:
    return {
        row["name"]: (row["input_schema_bytes"], row["input_schema_sha256"]) for row in BASELINE["modes"][mode]["tools"]
    }


def _fixture_strings(node: object):
    if isinstance(node, str):
        yield node
    elif isinstance(node, dict):
        for value in node.values():
            yield from _fixture_strings(value)
    elif isinstance(node, list):
        for value in node:
            yield from _fixture_strings(value)


def _mismatches(actual: dict[str, tuple[int, str]], expected: dict[str, tuple[int, str]]) -> list[str]:
    problems = []
    for name in sorted(set(actual) | set(expected)):
        if name not in actual:
            problems.append(f"{name}: missing from live surface")
        elif name not in expected:
            problems.append(f"{name}: not in baseline")
        elif actual[name] != expected[name]:
            problems.append(f"{name}: baseline {expected[name]} != live {actual[name]}")
    return problems


# --- fixture integrity -----------------------------------------------------------


def test_baseline_fixture_provenance_is_portable():
    """Committed provenance must never embed operator home/worktree paths.

    The fixture is a published artifact (Kinocut receipt hygiene: no home
    paths, no usernames), so ``launch.cwd`` is recorded repo-relative — "." is
    the repository root the server launches from — and regeneration on any
    machine must produce identical bytes. Exact host paths belong only in
    private, uncommitted capture evidence. The generator's
    ``assert_portable_provenance`` guard enforces the same rule at write time.
    """
    raw = BASELINE_PATH.read_text(encoding="utf-8")
    for marker in ("/home/", "/Users/", "C:\\Users\\"):
        assert marker not in raw, marker
    home = str(Path.home()).rstrip("/")
    if home:
        for value in _fixture_strings(BASELINE):
            assert not value.startswith(home), value
    for mode in MODES:
        launch = BASELINE["modes"][mode]["launch"]
        assert launch["cwd"] == ".", (mode, launch["cwd"])
        assert not os.path.isabs(launch["cwd"]), (mode, launch["cwd"])


# --- re-derivation 1: in-process registration ------------------------------------


@pytest.mark.parametrize("mode", MODES)
def test_in_process_surface_matches_baseline_byte_for_byte(mode):
    assert _mismatches(_in_process_surface(mode), _baseline_surface(mode)) == [], (
        f"{mode}: live input schemas drifted from the committed baseline — if the change is "
        "intentional, regenerate with `python scripts/mcp_surface_baseline.py --regenerate-baseline` "
        "and review the diff"
    )


# --- re-derivation 2: real stdio client (the bytes clients see) -------------------


@asynccontextmanager
async def _stdio_session(mode: str, state: Path):
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import get_default_environment, stdio_client

    env = get_default_environment() | {"KINOCUT_STATE_DIR": str(state)}
    if mode != "default":
        env["KINOCUT_TOOLS"] = mode
    params = StdioServerParameters(command=sys.executable, args=["-m", "kinocut", "--mcp"], env=env, cwd=ROOT)
    async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
        await session.initialize()
        yield session


def _stdio_surface(mode: str, state: Path) -> tuple[int, int, list[str]]:
    async def capture() -> tuple[int, int, list[str]]:
        async with _stdio_session(mode, state) as session:
            tools = await session.list_tools()
        names = sorted(tool.name for tool in tools.tools)
        total = sum(len(canonical_schema_bytes(tool.inputSchema)) for tool in tools.tools)
        return len(names), total, names

    return asyncio.run(capture())


@pytest.mark.asyncio
async def test_stdio_wire_default_surface_is_the_core_diet_plus_family_tools(tmp_path, sample_video):
    from kinocut.tool_families import FAMILY_SURFACE_TOOLS

    operation = "video_audio_waveform"
    async with _stdio_session("default", tmp_path) as session:
        names = {tool.name for tool in (await session.list_tools()).tools}
        assert names == set(CORE_TOOLS) | set(FAMILY_SURFACE_TOOLS)
        assert len(names) == 18 and operation not in names
        listing = await session.call_tool("list_operations", {"query": operation})
        (row,) = listing.structuredContent["operations"]
        assert row["name"] == operation
        description = await session.call_tool("describe_operation", {"operation": operation})
        assert "bins" in description.structuredContent["inputSchema"]["properties"]
        result = await session.call_tool(row["family"], {"operation": operation, "input_path": sample_video, "bins": 2})
        assert (
            not result.isError and result.structuredContent["success"] and len(result.structuredContent["peaks"]) == 2
        )
        hidden = await session.call_tool(operation, {"input_path": sample_video, "bins": 2})
        assert hidden.isError and operation in hidden.content[0].text


# --- re-derivation 3: declarative registry inventory ------------------------------
