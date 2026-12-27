"""The text beside a tool result's structured content is written the same way on every mcp 2.x minor.

The SDK writes that text indented on 2.3.0 and on one line from 2.4.1 on. Kinocut writes it itself.
"""

import asyncio
import contextlib
import json
from types import SimpleNamespace

import pydantic_core

from kinocut.server_app import _ResultText


def _indented(value) -> str:
    return pydantic_core.to_json(value, fallback=str, indent=2).decode()


def _result(text: str, structured=None, is_error: bool = False) -> dict:
    result = {"content": [{"type": "text", "text": text}], "isError": is_error}
    if structured is not None:
        result["structuredContent"] = structured
    return result


async def _through_the_middleware(method: str, result: dict):
    async def call_next(_context):
        return result

    return await _ResultText()(SimpleNamespace(method=method), call_next)


def test_a_result_written_on_one_line_is_returned_indented():
    structured = {"success": True, "info": {"a": 1}}
    compact = _result('{"success":true,"info":{"a":1}}', structured)

    result = asyncio.run(_through_the_middleware("tools/call", compact))

    assert result["content"] == [{"type": "text", "text": _indented(structured)}]
    assert result["isError"] is False
    assert result["structuredContent"] == structured
    assert compact["content"] == [{"type": "text", "text": '{"success":true,"info":{"a":1}}'}]


def test_an_indented_result_is_returned_as_it_came():
    result = _result(_indented({"success": True}), {"success": True})

    assert asyncio.run(_through_the_middleware("tools/call", result)) is result


def test_a_crashed_handlers_plain_text_is_left_alone():
    result = _result("Error executing tool video_info", is_error=True)

    assert asyncio.run(_through_the_middleware("tools/call", result)) is result


def test_text_that_is_not_json_is_left_alone_even_beside_a_structured_result():
    result = _result("not json", {"success": True})

    assert asyncio.run(_through_the_middleware("tools/call", result)) is result


def test_a_listing_is_left_alone():
    listing = {"tools": [{"name": "video_info", "inputSchema": {}}], "nextCursor": None}

    assert asyncio.run(_through_the_middleware("tools/list", listing)) is listing


def test_a_real_result_carries_its_structured_content_as_indented_text(sample_video):
    """Through the real server, over the SDK's in-memory transport, on the installed SDK."""
    from mcp import ClientSession
    from mcp.shared.memory import create_client_server_memory_streams

    from kinocut.server import mcp

    async def exchange(name, arguments):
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

    probed = asyncio.run(exchange("video_info", {"input_path": sample_video}))
    refused = asyncio.run(exchange("video_info", {}))

    for result in (probed, refused):
        assert result.structured_content is not None
        assert result.content[0].text == _indented(result.structured_content)
        assert json.loads(result.content[0].text) == result.structured_content
        assert result.content[0].text.startswith("{\n  ")
    assert probed.is_error is False
    assert refused.is_error is True
