"""A tool that fails reports isError, so hosts do not show a failed call as done."""

import asyncio


def _call(name, arguments):
    from kinocut.server import mcp

    return asyncio.run(mcp.call_tool(name, arguments))


def test_operational_failure_is_an_mcp_error(tmp_path):
    result = _call("video_info", {"input_path": str(tmp_path / "missing.mp4")})

    assert getattr(result, "is_error", False) is True
    assert result.structured_content["success"] is False
    assert result.structured_content["error"]["code"]


def test_success_is_not_flagged(sample_video):
    result = _call("video_info", {"input_path": sample_video})

    payload = result[1] if isinstance(result, tuple) else result.structured_content
    assert payload["success"] is True
    assert getattr(result, "is_error", False) is False


def test_aggregate_cleanup_failure_is_an_mcp_error(tmp_path):
    unmanaged = tmp_path / "user_trimmed.mp4"
    unmanaged.write_bytes(b"user data")

    result = _call("video_cleanup", {"files": [str(unmanaged)]})
    payload = result[1] if isinstance(result, tuple) else result.structured_content

    assert payload["success"] is False
    assert payload["failed"] == 1
    assert getattr(result, "is_error", False) is True
    assert unmanaged.exists()
