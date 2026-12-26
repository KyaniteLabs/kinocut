"""Fail-closed dispatcher + Kinocut-owned --info for hyperframes-remove-background."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from unittest.mock import patch

import pytest

from mcp_video.errors import MCPVideoError
from mcp_video.hyperframes_engine import remove_background
from mcp_video.hyperframes_models import HyperframesJsonResult


def _make_completed_process(
    returncode: int = 0,
    stdout: str = "",
    stderr: str = "",
) -> subprocess.CompletedProcess[str]:
    return subprocess.CompletedProcess(
        args=["hyperframes"],
        returncode=returncode,
        stdout=stdout,
        stderr=stderr,
    )


def _hyperframes_subcommand(cmd: list[str]) -> str:
    for index, value in enumerate(cmd):
        if Path(value).name in {"hyperframes", "hyperframes.cmd"}:
            return cmd[index + 1]
    raise AssertionError(f"hyperframes command not found in {cmd!r}")


def _mock_deps_ok():
    def _which(name: str):
        if name in ("node", "npm", "npx", "hyperframes"):
            return f"/usr/bin/{name}"
        return None

    return patch("mcp_video.hyperframes_engine.shutil.which", side_effect=_which)


def _hf_cutout_response() -> subprocess.CompletedProcess[str]:
    return _make_completed_process(stdout=json.dumps({"output": "/tmp/cutout.webm"}))


def _run_remove_background(**kwargs):
    with (
        _mock_deps_ok(),
        patch(
            "mcp_video.hyperframes_engine.subprocess.run",
            return_value=_hf_cutout_response(),
        ) as mock_run,
    ):
        result = remove_background("/tmp/input.mp4", output_path="/tmp/cutout.webm", **kwargs)
    return result, mock_run


def test_default_path_hf_argv_has_no_model_and_invokes_remove_background():
    result, mock_run = _run_remove_background()
    cmd = mock_run.call_args[0][0]
    assert mock_run.call_count == 1
    assert _hyperframes_subcommand(cmd) == "remove-background"
    assert "--model" not in cmd
    assert result.data["output"] == "/tmp/cutout.webm"
    assert result.data["model"] == "u2net_human_seg"
    assert result.data["backend"] == "hyperframes"


def test_mask_interval_1_is_not_object_only_on_hf_path():
    _result, mock_run = _run_remove_background(mask_interval=1)
    assert mock_run.call_count == 1
    assert "--model" not in mock_run.call_args[0][0]


def test_unknown_model_is_validation_error_with_no_inference():
    with (
        patch("mcp_video.hyperframes.ops._hyperframes_op") as mock_op,
        patch("mcp_video.hyperframes_engine.subprocess.run") as mock_run,
        pytest.raises(MCPVideoError) as excinfo,
    ):
        remove_background("/tmp/input.mp4", model="nope")

    mock_op.assert_not_called()
    mock_run.assert_not_called()
    err = excinfo.value
    assert err.error_type == "validation_error"
    # The rejected model name is caller data and must not be echoed; the
    # refusal names the type and the allowlist that was expected.
    assert "nope" not in str(err)
    assert "str" in str(err)
    assert "u2net_human_seg" in str(err)
    assert "birefnet-general" in str(err)
    assert "products-and-objects" in str(err)


def test_info_is_kinocut_owned_and_never_calls_hyperframes():
    with (
        patch("mcp_video.hyperframes.ops._hyperframes_op") as mock_op,
        patch("mcp_video.hyperframes.ops._require_node") as mock_node,
        patch("mcp_video.hyperframes_engine.subprocess.run") as mock_run,
    ):
        result = remove_background(info=True)

    mock_op.assert_not_called()
    mock_node.assert_not_called()
    mock_run.assert_not_called()
    assert isinstance(result, HyperframesJsonResult)
    data = result.data
    assert isinstance(data, dict)
    assert data["defaultModel"] == "u2net_human_seg"
    assert "u2net_human_seg" in data["allowlistedModels"]
    assert "birefnet-general" in data["allowlistedModels"]
    models = data["models"]
    assert models["u2net_human_seg"]["subject"] == "people"
    assert models["birefnet-general"]["subject"] == "products-and-objects"
    from kinocut._install_hints import pip_install_hint

    assert models["birefnet-general"]["install"] == pip_install_hint("object-matte")
    assert "maxFrames" in models["birefnet-general"]["limits"]
    assert "limits" not in data
    assert data["docs"] == "docs/PRODUCT_MATTE.md"
    cache = data["cache"]
    assert isinstance(cache, dict)
    assert "weightsCached" in cache
    assert cache["weightsCached"] in {True, False}
    assert "path" in cache


def test_missing_input_path_without_info_is_validation_error():
    with (
        patch("mcp_video.hyperframes.ops._hyperframes_op") as mock_op,
        pytest.raises(MCPVideoError) as excinfo,
    ):
        remove_background(info=False)

    mock_op.assert_not_called()
    assert excinfo.value.error_type == "validation_error"


def test_object_only_mask_interval_on_hf_path_errors():
    with (
        patch("mcp_video.hyperframes.ops._hyperframes_op") as mock_op,
        pytest.raises(MCPVideoError) as excinfo,
    ):
        remove_background("/tmp/input.mp4", mask_interval=3)

    mock_op.assert_not_called()
    assert excinfo.value.error_type == "validation_error"
    assert "mask_interval" in str(excinfo.value)


def test_equipment_flags_on_hf_path_error():
    with (
        patch("mcp_video.hyperframes.ops._hyperframes_op") as mock_op,
        pytest.raises(MCPVideoError) as excinfo,
    ):
        remove_background("/tmp/input.mp4", equipment_overlay="/tmp/overlay.png")

    mock_op.assert_not_called()
    assert excinfo.value.error_type == "validation_error"

    with (
        patch("mcp_video.hyperframes.ops._hyperframes_op") as mock_op,
        pytest.raises(MCPVideoError) as excinfo,
    ):
        remove_background("/tmp/input.mp4", fail_if_equipment_on_subject=True)

    mock_op.assert_not_called()
    assert excinfo.value.error_type == "validation_error"


def test_mcp_schema_info_does_not_require_input_path():
    """Schema contract (restored, t_e3775201 F11): assert the real advertised
    input schema of an explicit full-surface server, not registry membership."""
    import asyncio
    import os
    import sys

    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client

    from kinocut.tool_registry import TOOL_REGISTRY

    # The tool is intentionally hidden from the default list but remains part
    # of the discoverable full catalog.
    assert "hyperframes_remove_background" in TOOL_REGISTRY

    async def fetch_schema() -> dict:
        params = StdioServerParameters(
            command=sys.executable,
            args=["-m", "mcp_video"],
            env={**os.environ, "KINOCUT_TOOLS": "all"},
        )
        async with stdio_client(params) as (read, write), ClientSession(read, write) as session:
            await session.initialize()
            tools_result = await session.list_tools()
        schemas = {tool.name: (getattr(tool, "inputSchema", None) or tool.input_schema) for tool in tools_result.tools}
        return schemas["hyperframes_remove_background"]

    schema = asyncio.run(fetch_schema())
    assert "model" in schema["properties"]
    assert "info" in schema["properties"]
    assert "input_path" in schema["properties"]
    assert "input_path" not in schema.get("required", [])
