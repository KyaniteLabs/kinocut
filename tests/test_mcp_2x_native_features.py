"""End-to-end verification of MCP 2.x native protocol features (#1050)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
import mcp.types as t
from mcp.shared.memory import create_client_server_memory_streams
from mcp.shared.message import SessionMessage

from kinocut import server_app, server_tools_basic, server_tools_direct
from kinocut.tool_registry import configure_tool_surface


@pytest.fixture(autouse=True)
def _reset_task_store_and_surface():
    configure_tool_surface("all")
    server_app._task_store.reset()
    yield
    server_app._task_store.reset()
    configure_tool_surface("all")


class _ElicitCtx:
    """Minimal context stub advertising MCP form elicitation."""

    def __init__(self, response: Any = None, *, error: Exception | None = None, supported: bool = True) -> None:
        self.client_capabilities = SimpleNamespace(elicitation=object() if supported else None)
        self._response = response
        self._error = error
        self.messages: list[str] = []

    async def elicit(self, message: str, schema: Any) -> Any:
        self.messages.append(message)
        if self._error is not None:
            raise self._error
        return self._response


class _StageCtx:
    """Context stub capturing (progress, total, message) tuples."""

    def __init__(self) -> None:
        self.calls: list[tuple[float, float | None, str | None]] = []

    async def report_progress(self, progress: float, total: float | None = None, message: str | None = None) -> None:
        self.calls.append((float(progress), total, message))


async def _send_wire(messages: list[t.JSONRPCRequest | t.JSONRPCNotification]) -> list[Any]:
    lowlevel = server_app.mcp._lowlevel_server
    async with create_client_server_memory_streams() as (client_streams, server_streams):
        serving = asyncio.create_task(
            lowlevel.run(server_streams[0], server_streams[1], lowlevel.create_initialization_options())
        )
        replies: list[Any] = []
        try:
            for msg in messages:
                await client_streams[1].send(SessionMessage(msg))
                if isinstance(msg, t.JSONRPCRequest):
                    replies.append((await client_streams[0].receive()).message)
            return replies
        finally:
            serving.cancel()
            with contextlib.suppress(BaseException):
                await serving


def test_cache_hints_emitted_on_2026_07_28_and_sieved_on_2025_11_25():
    modern_req = t.JSONRPCRequest(
        jsonrpc="2.0",
        id=1,
        method="tools/list",
        params={
            "_meta": {
                t.PROTOCOL_VERSION_META_KEY: "2026-07-28",
                t.CLIENT_CAPABILITIES_META_KEY: {},
                t.CLIENT_INFO_META_KEY: {"name": "test", "version": "1"},
            }
        },
    )
    modern_reply = asyncio.run(_send_wire([modern_req]))[0]
    assert modern_reply.result["ttlMs"] == 300_000
    assert modern_reply.result["cacheScope"] == "public"

    legacy_replies = asyncio.run(
        _send_wire(
            [
                t.JSONRPCRequest(
                    jsonrpc="2.0",
                    id=1,
                    method="initialize",
                    params={
                        "protocolVersion": "2025-11-25",
                        "capabilities": {},
                        "clientInfo": {"name": "test", "version": "1"},
                    },
                ),
                t.JSONRPCNotification(jsonrpc="2.0", method="notifications/initialized"),
                t.JSONRPCRequest(jsonrpc="2.0", id=2, method="tools/list", params={}),
            ]
        )
    )
    assert "ttlMs" not in legacy_replies[1].result
    assert "cacheScope" not in legacy_replies[1].result


def test_video_direct_apply_elicitation_accept_decline_cancel_and_unsupported(sample_video: str, tmp_path: Path):
    out_accept = tmp_path / "accept.mp4"
    plan_accept = server_tools_direct.video_direct(sample_video, "trim the first 1 second", output_path=str(out_accept))
    assert plan_accept["success"] is True

    accept_ctx = _ElicitCtx(SimpleNamespace(action="accept", data=SimpleNamespace(approve=True)))
    accepted = asyncio.run(
        server_app.mcp.call_tool(
            "video_direct_apply",
            {"plan": plan_accept["plan"], "confirm": False},
            context=accept_ctx,  # type: ignore[arg-type]
        )
    ).structured_content
    assert accepted["success"] is True
    assert accepted["elicited_confirmation"] is True
    assert out_accept.is_file() and out_accept.stat().st_size > 0
    assert accept_ctx.messages

    out_decline = tmp_path / "decline.mp4"
    plan_decline = server_tools_direct.video_direct(
        sample_video, "trim the first 1 second", output_path=str(out_decline)
    )
    decline_ctx = _ElicitCtx(SimpleNamespace(action="decline"))
    declined = asyncio.run(
        server_app.mcp.call_tool(
            "video_direct_apply",
            {"plan": plan_decline["plan"], "confirm": False},
            context=decline_ctx,  # type: ignore[arg-type]
        )
    ).structured_content
    assert declined["success"] is True and declined["dry_run"] is True
    assert declined["elicitation_action"] == "declined"
    assert not out_decline.exists()

    out_cancel = tmp_path / "cancel.mp4"
    plan_cancel = server_tools_direct.video_direct(sample_video, "trim the first 1 second", output_path=str(out_cancel))
    cancel_ctx = _ElicitCtx(error=RuntimeError("transport dropped"))
    cancelled = asyncio.run(
        server_app.mcp.call_tool(
            "video_direct_apply",
            {"plan": plan_cancel["plan"], "confirm": False},
            context=cancel_ctx,  # type: ignore[arg-type]
        )
    ).structured_content
    assert cancelled["success"] is True and cancelled["dry_run"] is True
    assert cancelled["elicitation_action"] == "cancelled"
    assert not out_cancel.exists()

    out_unsup = tmp_path / "unsup.mp4"
    plan_unsup = server_tools_direct.video_direct(sample_video, "trim the first 1 second", output_path=str(out_unsup))
    unsup_ctx = _ElicitCtx(supported=False)
    unsup = asyncio.run(
        server_app.mcp.call_tool(
            "video_direct_apply",
            {"plan": plan_unsup["plan"], "confirm": False},
            context=unsup_ctx,  # type: ignore[arg-type]
        )
    ).structured_content
    assert unsup["success"] is True and unsup["dry_run"] is True
    assert "elicitation_action" not in unsup
    assert not out_unsup.exists()


def test_overwrite_gate_elicits_only_when_supported(sample_video: str, tmp_path: Path):
    target = tmp_path / "existing.mp4"
    sentinel = b"preserve-original-media-bytes"
    target.write_bytes(sentinel)

    unsup_res = asyncio.run(
        server_app.mcp.call_tool(
            "video_trim",
            {"input_path": sample_video, "start": "0", "duration": "0.5", "output_path": str(target)},
            context=_ElicitCtx(supported=False),  # type: ignore[arg-type]
        )
    )
    assert unsup_res.structured_content["error"]["code"] == "output_exists"
    assert target.read_bytes() == sentinel

    decline_ctx = _ElicitCtx(SimpleNamespace(action="decline"))
    decline_res = asyncio.run(
        server_app.mcp.call_tool(
            "video_trim",
            {"input_path": sample_video, "start": "0", "duration": "0.5", "output_path": str(target)},
            context=decline_ctx,  # type: ignore[arg-type]
        )
    )
    assert decline_res.structured_content["error"]["code"] == "output_exists"
    assert decline_ctx.messages
    assert target.read_bytes() == sentinel

    accept_ctx = _ElicitCtx(SimpleNamespace(action="accept", data=SimpleNamespace(approve=True)))
    accept_res = asyncio.run(
        server_app.mcp.call_tool(
            "video_trim",
            {"input_path": sample_video, "start": "0", "duration": "0.5", "output_path": str(target)},
            context=accept_ctx,  # type: ignore[arg-type]
        )
    )
    assert accept_res.structured_content["success"] is True
    assert target.read_bytes() != sentinel and target.stat().st_size > 0


def test_stage_named_progress_on_trim_gif_merge_and_legacy_stub(sample_video: str, tmp_path: Path):
    trim_ctx = _StageCtx()
    trim_res = asyncio.run(
        server_tools_basic.video_trim(
            sample_video,
            start="0",
            duration="0.6",
            output_path=str(tmp_path / "t.mp4"),
            ctx=trim_ctx,  # type: ignore[arg-type]
        )
    )
    assert trim_res["success"] is True
    trim_stages = {m for (_p, _t, m) in trim_ctx.calls if m is not None}
    assert {"starting", "complete"} <= trim_stages

    gif_ctx = _StageCtx()
    gif_res = asyncio.run(
        server_tools_basic.video_convert(
            sample_video,
            format="gif",
            output_path=str(tmp_path / "out.gif"),
            ctx=gif_ctx,  # type: ignore[arg-type]
        )
    )
    assert gif_res["success"] is True
    gif_stages = {m for (_p, _t, m) in gif_ctx.calls if m is not None}
    assert {"starting", "palettegen", "encode", "complete"} <= gif_stages

    alt_clip = tmp_path / "alt.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=160x120:rate=24:duration=1",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(alt_clip),
        ],
        check=True,
        capture_output=True,
    )
    merge_ctx = _StageCtx()
    merge_res = asyncio.run(
        server_tools_basic.video_merge(
            [sample_video, str(alt_clip)],
            output_path=str(tmp_path / "merged.mp4"),
            transition="fade",
            transition_duration=0.25,
            ctx=merge_ctx,  # type: ignore[arg-type]
        )
    )
    assert merge_res["success"] is True
    merge_stages = {m for (_p, _t, m) in merge_ctx.calls if m is not None}
    assert {"starting", "normalize", "filtergraph", "complete"} <= merge_stages

    legacy_calls: list[tuple[float, float | None]] = []

    class _TwoArgCtx:
        async def report_progress(self, progress: float, total: float | None = None) -> None:
            legacy_calls.append((progress, total))

    legacy_res = asyncio.run(
        server_tools_basic.video_trim(
            sample_video,
            start="0",
            duration="0.5",
            output_path=str(tmp_path / "leg.mp4"),
            ctx=_TwoArgCtx(),  # type: ignore[arg-type]
        )
    )
    assert legacy_res["success"] is True
    assert legacy_calls and legacy_calls[-1][0] == pytest.approx(100.0)


def test_async_task_lifecycle_and_cancellation(sample_video: str, tmp_path: Path):
    out_trim = tmp_path / "task_trim.mp4"

    async def _exercise() -> dict[str, Any]:
        lowlevel = server_app.mcp._lowlevel_server
        async with create_client_server_memory_streams() as (c, s):
            serving = asyncio.create_task(lowlevel.run(s[0], s[1], lowlevel.create_initialization_options()))
            try:

                async def _rpc(rid: int, method: str, params: dict[str, Any]) -> Any:
                    await c[1].send(
                        SessionMessage(t.JSONRPCRequest(jsonrpc="2.0", id=rid, method=method, params=params))
                    )
                    return (await c[0].receive()).message

                init = await _rpc(
                    1,
                    "initialize",
                    {
                        "protocolVersion": "2025-11-25",
                        "capabilities": {},
                        "clientInfo": {"name": "test", "version": "1"},
                    },
                )
                await c[1].send(
                    SessionMessage(t.JSONRPCNotification(jsonrpc="2.0", method="notifications/initialized"))
                )
                caps = init.result["capabilities"]

                # Normal synchronous tools/call remains unchanged.
                sync_call = await _rpc(
                    2, "tools/call", {"name": "video_info", "arguments": {"input_path": sample_video}}
                )
                assert "task" not in sync_call.result
                assert sync_call.result["structuredContent"]["success"] is True

                # Task-augmented video_info + video_trim.
                created_info = await _rpc(
                    3,
                    "tools/call",
                    {"name": "video_info", "arguments": {"input_path": sample_video}, "task": {"ttl": 60_000}},
                )
                info_tid = created_info.result["task"]["taskId"]
                assert created_info.result["task"]["status"] in {"working", "completed"}

                created_trim = await _rpc(
                    4,
                    "tools/call",
                    {
                        "name": "video_trim",
                        "arguments": {
                            "input_path": sample_video,
                            "start": "0",
                            "duration": "0.5",
                            "output_path": str(out_trim),
                        },
                        "task": {"ttl": 60_000},
                    },
                )
                trim_tid = created_trim.result["task"]["taskId"]

                listed = await _rpc(5, "tasks/list", {})
                listed_ids = {row["taskId"] for row in listed.result["tasks"]}
                assert {info_tid, trim_tid} <= listed_ids

                got_info = await _rpc(6, "tasks/get", {"taskId": info_tid})
                assert got_info.result["taskId"] == info_tid

                info_res = await _rpc(7, "tasks/result", {"taskId": info_tid})
                assert info_res.result["structuredContent"]["success"] is True
                assert info_res.result["_meta"]["io.modelcontextprotocol/related-task"]["taskId"] == info_tid

                trim_res = await _rpc(8, "tasks/result", {"taskId": trim_tid})
                assert trim_res.result["structuredContent"]["success"] is True
                assert trim_res.result["_meta"]["io.modelcontextprotocol/related-task"]["taskId"] == trim_tid
                assert json.loads(trim_res.result["content"][0]["text"])["success"] is True

                # Cancelling a terminal task fails with INVALID_PARAMS.
                cancel_done = await _rpc(9, "tasks/cancel", {"taskId": info_tid})
                assert cancel_done.error.code == t.INVALID_PARAMS

                # Unknown taskId fails without echoing caller input.
                caller_tid = "opaque-caller-task-id"
                missing_get = await _rpc(10, "tasks/get", {"taskId": caller_tid})
                missing_res = await _rpc(11, "tasks/result", {"taskId": caller_tid})
                missing_can = await _rpc(12, "tasks/cancel", {"taskId": caller_tid})
                for err_reply in (missing_get, missing_res, missing_can):
                    assert err_reply.error.code == t.INVALID_PARAMS
                    assert caller_tid not in err_reply.error.message

                # Cancel an in-flight background task cleanly.
                started = asyncio.Event()
                orig_call_tool = server_app.mcp.call_tool

                async def _slow_call(name: str, arguments: dict[str, Any], context: Any = None) -> Any:
                    if name == "video_doctor":
                        started.set()
                        await asyncio.sleep(30)
                    return await orig_call_tool(name, arguments, context)

                server_app.mcp.call_tool = _slow_call  # type: ignore[method-assign]
                try:
                    slow = await _rpc(
                        13, "tools/call", {"name": "video_doctor", "arguments": {}, "task": {"ttl": 60_000}}
                    )
                    slow_tid = slow.result["task"]["taskId"]
                    await asyncio.wait_for(started.wait(), timeout=2.0)
                    cancelled = await _rpc(14, "tasks/cancel", {"taskId": slow_tid})
                    assert cancelled.result["status"] == "cancelled"
                    after_cancel = await _rpc(15, "tasks/result", {"taskId": slow_tid})
                    assert after_cancel.error.code == t.INVALID_PARAMS
                finally:
                    server_app.mcp.call_tool = orig_call_tool  # type: ignore[method-assign]

                return caps
            finally:
                serving.cancel()
                with contextlib.suppress(BaseException):
                    await serving

    caps = asyncio.run(_exercise())
    assert caps["tasks"] == {"list": {}, "cancel": {}, "requests": {"tools": {"call": {}}}}
    assert out_trim.is_file() and out_trim.stat().st_size > 0


def test_default_surface_family_elicitation_direct_apply_and_overwrite(sample_video: str, tmp_path: Path):
    """Default 18-tool family dispatch elicits video_direct_apply and overwrite consent (#1057)."""
    configure_tool_surface("core")

    out_accept = tmp_path / "family_accept.mp4"
    plan_accept = server_tools_direct.video_direct(sample_video, "trim the first 1 second", output_path=str(out_accept))
    assert plan_accept["success"] is True

    accept_ctx = _ElicitCtx(SimpleNamespace(action="accept", data=SimpleNamespace(approve=True)))
    accepted = asyncio.run(
        server_app.mcp.call_tool(
            "video_plan_ops",
            {"operation": "video_direct_apply", "params": {"plan": plan_accept["plan"], "confirm": False}},
            context=accept_ctx,  # type: ignore[arg-type]
        )
    ).structured_content
    assert accepted["success"] is True
    assert accepted["elicited_confirmation"] is True
    assert out_accept.is_file() and out_accept.stat().st_size > 0
    assert accept_ctx.messages

    out_decline = tmp_path / "family_decline.mp4"
    plan_decline = server_tools_direct.video_direct(
        sample_video, "trim the first 1 second", output_path=str(out_decline)
    )
    decline_ctx = _ElicitCtx(SimpleNamespace(action="decline"))
    declined = asyncio.run(
        server_app.mcp.call_tool(
            "video_plan_ops",
            {"operation": "video_direct_apply", "params": {"plan": plan_decline["plan"], "confirm": False}},
            context=decline_ctx,  # type: ignore[arg-type]
        )
    ).structured_content
    assert declined["dry_run"] is True
    assert declined["elicitation_action"] == "declined"
    assert not out_decline.exists()

    out_cancel = tmp_path / "family_cancel.mp4"
    plan_cancel = server_tools_direct.video_direct(sample_video, "trim the first 1 second", output_path=str(out_cancel))
    cancel_ctx = _ElicitCtx(SimpleNamespace(action="cancel"))
    cancelled = asyncio.run(
        server_app.mcp.call_tool(
            "video_plan_ops",
            {"operation": "video_direct_apply", "params": {"plan": plan_cancel["plan"], "confirm": False}},
            context=cancel_ctx,  # type: ignore[arg-type]
        )
    ).structured_content
    assert cancelled["dry_run"] is True
    assert cancelled["elicitation_action"] == "cancelled"
    assert not out_cancel.exists()

    out_unsup = tmp_path / "family_unsup.mp4"
    plan_unsup = server_tools_direct.video_direct(sample_video, "trim the first 1 second", output_path=str(out_unsup))
    unsup_ctx = _ElicitCtx(supported=False)
    unsupported = asyncio.run(
        server_app.mcp.call_tool(
            "video_plan_ops",
            {"operation": "video_direct_apply", "params": {"plan": plan_unsup["plan"], "confirm": False}},
            context=unsup_ctx,  # type: ignore[arg-type]
        )
    ).structured_content
    assert unsupported["dry_run"] is True
    assert "elicitation_action" not in unsupported
    assert not out_unsup.exists()

    existing = tmp_path / "family_overwrite.mp4"
    existing.write_bytes(b"original-bytes")
    ow_decline_ctx = _ElicitCtx(SimpleNamespace(action="decline"))
    ow_decl = asyncio.run(
        server_app.mcp.call_tool(
            "video_edit_ops",
            {
                "operation": "video_resize",
                "params": {
                    "input_path": sample_video,
                    "output_path": str(existing),
                    "aspect_ratio": "9:16",
                    "overwrite": False,
                },
            },
            context=ow_decline_ctx,  # type: ignore[arg-type]
        )
    ).structured_content
    assert ow_decl["success"] is False
    assert ow_decl["error"]["code"] == "output_exists"
    assert existing.read_bytes() == b"original-bytes"

    ow_accept_ctx = _ElicitCtx(SimpleNamespace(action="accept", data=SimpleNamespace(approve=True)))
    ow_acc = asyncio.run(
        server_app.mcp.call_tool(
            "video_edit_ops",
            {
                "operation": "video_resize",
                "params": {
                    "input_path": sample_video,
                    "output_path": str(existing),
                    "aspect_ratio": "9:16",
                    "overwrite": False,
                },
            },
            context=ow_accept_ctx,  # type: ignore[arg-type]
        )
    ).structured_content
    assert ow_acc["success"] is True
    assert ow_accept_ctx.messages
    assert existing.read_bytes() != b"original-bytes"

    existing.write_bytes(b"original-bytes-2")
    ow_implicit_ctx = _ElicitCtx(SimpleNamespace(action="accept", data=SimpleNamespace(approve=True)))
    ow_imp = asyncio.run(
        server_app.mcp.call_tool(
            "video_edit_ops",
            {
                "operation": "video_resize",
                "params": {
                    "input_path": sample_video,
                    "output_path": str(existing),
                    "aspect_ratio": "9:16",
                },
            },
            context=ow_implicit_ctx,  # type: ignore[arg-type]
        )
    ).structured_content
    assert ow_imp["success"] is True
    assert ow_implicit_ctx.messages
    assert existing.read_bytes() != b"original-bytes-2"
