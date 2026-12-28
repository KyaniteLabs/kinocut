"""The text beside a tool result's structured content reads as it did on the SDK 2.5.0 shipped with.

That SDK, mcp 1.x, indented the text it wrote beside a tool's result. mcp 2.3.0 still does and 2.4.1
writes it on one line, so Kinocut indents it itself. A refusal Kinocut writes itself stays on one line,
as it did on 1.x.
"""

import asyncio
import contextlib
import json
from types import SimpleNamespace

import pydantic_core

from kinocut.server_app import _ResultText

# What the published 2.5.0 wheel sent for ``video_info`` called with no arguments, read over a real stdio session.
REFUSAL_2_5_0_SENT = (
    '{"success": false, "error": {"type": "validation_error", "code": "invalid_parameter", "message": '
    '"Invalid MCP tool parameters. Use tools/list to inspect the accepted parameters. Required: input_path. '
    "Accepted: input_path, exact. Call: video_info(input_path=...).; retry with corrected parameters (MCP) "
    '/ corrected flags (CLI)"}}'
)


def _indented(value) -> str:
    """The text mcp 1.x and 2.3.0 write beside a tool's result."""
    return pydantic_core.to_json(value, fallback=str, indent=2).decode()


def _compact(value) -> str:
    """The text mcp 2.4.1 writes beside a tool's result."""
    return pydantic_core.to_json(value, fallback=str).decode()


def _one_line(value) -> str:
    """The line Kinocut writes for a refusal, in server_tool_contracts.py."""
    return json.dumps(value)


def _result(text: str, structured=None, is_error: bool = False) -> dict:
    result = {"content": [{"type": "text", "text": text}], "isError": is_error}
    if structured is not None:
        result["structuredContent"] = structured
    return result


async def _through_the_middleware(method: str, result: dict):
    async def call_next(_context):
        return result

    return await _ResultText()(SimpleNamespace(method=method), call_next)


def test_the_line_the_2_4_sdk_writes_is_returned_indented():
    structured = {"success": True, "info": {"a": 1}}
    compact = _result(_compact(structured), structured)

    result = asyncio.run(_through_the_middleware("tools/call", compact))

    assert result["content"] == [{"type": "text", "text": _indented(structured)}]
    assert result["isError"] is False
    assert result["structuredContent"] == structured
    assert compact["content"] == [{"type": "text", "text": _compact(structured)}]


def test_the_indented_line_the_2_3_sdk_writes_is_returned_as_it_came():
    result = _result(_indented({"success": True}), {"success": True})

    assert asyncio.run(_through_the_middleware("tools/call", result)) is result


def test_a_refusal_kinocut_writes_stays_on_one_line():
    refusal = {
        "success": False,
        "error": {"type": "validation_error", "code": "invalid_parameter", "message": "Required: input_path."},
    }
    result = _result(_one_line(refusal), refusal, is_error=True)

    assert asyncio.run(_through_the_middleware("tools/call", result)) is result


def test_a_result_keeps_its_own_characters_as_the_1x_sdk_wrote_them():
    structured = {"success": True, "detail": "npm global install · /opt/bin"}
    compact = _result(_compact(structured), structured)

    result = asyncio.run(_through_the_middleware("tools/call", compact))

    assert result["content"] == [{"type": "text", "text": _indented(structured)}]
    assert "·" in result["content"][0]["text"]


def test_a_crashed_handlers_plain_text_is_left_alone():
    result = _result("Error executing tool video_info", is_error=True)

    assert asyncio.run(_through_the_middleware("tools/call", result)) is result


def test_text_that_is_not_json_is_left_alone_even_beside_a_structured_result():
    result = _result("not json", {"success": True})

    assert asyncio.run(_through_the_middleware("tools/call", result)) is result


def test_a_listing_is_left_alone():
    listing = {"tools": [{"name": "video_info", "inputSchema": {}}], "nextCursor": None}

    assert asyncio.run(_through_the_middleware("tools/list", listing)) is listing


async def _exchange(name, arguments):
    """Call one tool through the real server, over the SDK's in-memory transport, on the installed SDK."""
    from mcp import ClientSession
    from mcp.shared.memory import create_client_server_memory_streams

    from kinocut.server import mcp

    async with create_client_server_memory_streams() as (client_streams, server_streams):
        serving = asyncio.create_task(
            mcp._lowlevel_server.run(
                server_streams[0], server_streams[1], mcp._lowlevel_server.create_initialization_options()
            )
        )
        try:
            async with ClientSession(client_streams[0], client_streams[1]) as session:
                await session.initialize()
                return await session.call_tool(name, arguments)
        finally:
            serving.cancel()
            with contextlib.suppress(BaseException):
                await serving


def test_a_real_result_is_indented_and_a_real_refusal_is_the_line_2_5_0_sent(sample_video):
    probed = asyncio.run(_exchange("video_info", {"input_path": sample_video}))
    refused = asyncio.run(_exchange("video_info", {}))

    assert probed.is_error is False
    assert probed.structured_content is not None
    assert probed.content[0].text == _indented(probed.structured_content)
    assert probed.content[0].text.startswith("{\n  ")

    assert refused.is_error is True
    assert refused.structured_content is not None
    assert refused.content[0].text == _one_line(refused.structured_content)
    assert "\n" not in refused.content[0].text
    assert refused.content[0].text == REFUSAL_2_5_0_SENT
