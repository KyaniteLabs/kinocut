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
from kinocut.process_guardian_native import get_native_guardian_executable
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
        self.session = SimpleNamespace(check_client_capability=lambda _cap: supported)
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
    cancel_ctx = _ElicitCtx(SimpleNamespace(action="cancel"))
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

    out_err = tmp_path / "err.mp4"
    plan_err = server_tools_direct.video_direct(sample_video, "trim the first 1 second", output_path=str(out_err))
    err_ctx = _ElicitCtx(error=RuntimeError("transport dropped"))
    err_res = asyncio.run(
        server_app.mcp.call_tool(
            "video_direct_apply",
            {"plan": plan_err["plan"], "confirm": False},
            context=err_ctx,  # type: ignore[arg-type]
        )
    ).structured_content
    assert err_res["success"] is True and err_res["dry_run"] is True
    assert "elicitation_action" not in err_res
    assert not out_err.exists()

    from mcp.shared.exceptions import MCPError

    mcp_err_ctx = _ElicitCtx(error=MCPError(t.INTERNAL_ERROR, "no back channel"))
    mcp_err_res = asyncio.run(
        server_app.mcp.call_tool(
            "video_direct_apply",
            {"plan": plan_err["plan"], "confirm": False},
            context=mcp_err_ctx,  # type: ignore[arg-type]
        )
    ).structured_content
    assert mcp_err_res["success"] is True and mcp_err_res["dry_run"] is True
    assert "elicitation_action" not in mcp_err_res
    assert not out_err.exists()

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
                assert created_info.result["task"]["status"] == "working"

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


@pytest.mark.parametrize("surface", ["all", "core"])
def test_direct_apply_existing_target_elicits_overwrite_then_apply_on_core_and_all(
    surface: str, sample_video: str, tmp_path: Path
):
    """Existing target elicits overwrite then apply consistently on core and all."""
    configure_tool_surface(surface)
    target = tmp_path / f"existing_direct_{surface}.mp4"
    sentinel = b"pre-existing-file"
    target.write_bytes(sentinel)
    plan = server_tools_direct.video_direct(sample_video, "trim the first 1 second", output_path=str(target))
    assert plan["success"] is True

    def _call(ctx: _ElicitCtx) -> dict[str, Any]:
        if surface == "core":
            name = "video_plan_ops"
            args = {"operation": "video_direct_apply", "params": {"plan": plan["plan"], "confirm": False}}
        else:
            name = "video_direct_apply"
            args = {"plan": plan["plan"], "confirm": False}
        return asyncio.run(
            server_app.mcp.call_tool(name, args, context=ctx)  # type: ignore[arg-type]
        ).structured_content

    class _SeqElicitCtx(_ElicitCtx):
        def __init__(self, responses: list[Any]) -> None:
            super().__init__(supported=True)
            self._responses = list(responses)

        async def elicit(self, message: str, schema: Any) -> Any:
            self.messages.append(message)
            return self._responses.pop(0)

    # Decline overwrite: 1 prompt, sentinel preserved.
    ow_decl_ctx = _SeqElicitCtx([SimpleNamespace(action="decline")])
    ow_decl = _call(ow_decl_ctx)
    assert ow_decl["success"] is False
    assert ow_decl["error"]["code"] == "output_exists"
    assert len(ow_decl_ctx.messages) == 1
    assert "Overwrite" in ow_decl_ctx.messages[0]
    assert target.read_bytes() == sentinel

    # Accept overwrite, decline apply: 2 prompts, dry_run preserved, sentinel preserved.
    apply_decl_ctx = _SeqElicitCtx(
        [SimpleNamespace(action="accept", data=SimpleNamespace(approve=True)), SimpleNamespace(action="decline")]
    )
    apply_decl = _call(apply_decl_ctx)
    assert apply_decl["success"] is True
    assert apply_decl["dry_run"] is True
    assert apply_decl["elicitation_action"] == "declined"
    assert len(apply_decl_ctx.messages) == 2
    assert "Overwrite" in apply_decl_ctx.messages[0]
    assert "Apply reviewed Kinocut plan" in apply_decl_ctx.messages[1]
    assert target.read_bytes() == sentinel

    # Accept overwrite, accept apply: 2 prompts, renders and overwrites target.
    both_acc_ctx = _SeqElicitCtx(
        [
            SimpleNamespace(action="accept", data=SimpleNamespace(approve=True)),
            SimpleNamespace(action="accept", data=SimpleNamespace(approve=True)),
        ]
    )
    both_acc = _call(both_acc_ctx)
    assert both_acc["success"] is True
    assert both_acc["dry_run"] is False
    assert both_acc["elicited_confirmation"] is True
    assert len(both_acc_ctx.messages) == 2
    assert "Overwrite" in both_acc_ctx.messages[0]
    assert "Apply reviewed Kinocut plan" in both_acc_ctx.messages[1]
    assert target.read_bytes() != sentinel and target.stat().st_size > 1_000


def test_family_dispatch_emits_single_progress_envelope_and_none_for_read_only(sample_video: str, tmp_path: Path):
    """Family dispatch delegates progress to the member tool's own wrapper."""
    configure_tool_surface("core")

    edit_ctx = _StageCtx()
    edit_res = asyncio.run(
        server_app.mcp.call_tool(
            "video_edit_ops",
            {
                "operation": "video_resize",
                "params": {
                    "input_path": sample_video,
                    "output_path": str(tmp_path / "single_prog.mp4"),
                    "aspect_ratio": "9:16",
                },
            },
            context=edit_ctx,  # type: ignore[arg-type]
        )
    ).structured_content
    assert edit_res["success"] is True
    messages = [msg for (_p, _t, msg) in edit_ctx.calls if msg is not None]
    assert messages.count("starting") == 1
    assert messages.count("complete") == 1

    ro_ctx = _StageCtx()
    ro_res = asyncio.run(
        server_app.mcp.call_tool(
            "video_plan_ops",
            {
                "operation": "video_direct",
                "params": {
                    "input_path": sample_video,
                    "direction": "trim the first 1 second",
                    "output_path": str(tmp_path / "ro_plan.mp4"),
                },
            },
            context=ro_ctx,  # type: ignore[arg-type]
        )
    ).structured_content
    assert ro_res["success"] is True
    assert ro_ctx.calls == []


def test_task_store_isolates_concurrent_sessions(sample_video: str):
    """Concurrent MCP sessions cannot list, inspect, await, or cancel each other's tasks."""

    async def _exercise() -> None:
        lowlevel = server_app.mcp._lowlevel_server
        async with (
            create_client_server_memory_streams() as (ca, sa),
            create_client_server_memory_streams() as (cb, sb),
        ):
            srv_a = asyncio.create_task(lowlevel.run(sa[0], sa[1], lowlevel.create_initialization_options()))
            srv_b = asyncio.create_task(lowlevel.run(sb[0], sb[1], lowlevel.create_initialization_options()))
            try:

                async def _rpc(stream: Any, rid: int, method: str, params: dict[str, Any]) -> Any:
                    await stream[1].send(
                        SessionMessage(t.JSONRPCRequest(jsonrpc="2.0", id=rid, method=method, params=params))
                    )
                    return (await stream[0].receive()).message

                for stream in (ca, cb):
                    await _rpc(
                        stream,
                        1,
                        "initialize",
                        {
                            "protocolVersion": "2025-11-25",
                            "capabilities": {},
                            "clientInfo": {"name": "test", "version": "1"},
                        },
                    )
                    await stream[1].send(
                        SessionMessage(t.JSONRPCNotification(jsonrpc="2.0", method="notifications/initialized"))
                    )

                created = await _rpc(
                    ca,
                    2,
                    "tools/call",
                    {"name": "video_info", "arguments": {"input_path": sample_video}, "task": {"ttl": 60_000}},
                )
                tid = created.result["task"]["taskId"]

                list_b = await _rpc(cb, 3, "tasks/list", {})
                assert tid not in {row["taskId"] for row in list_b.result["tasks"]}
                for rid, method in ((4, "tasks/get"), (5, "tasks/cancel"), (6, "tasks/result")):
                    reply = await _rpc(cb, rid, method, {"taskId": tid})
                    assert reply.error.code == t.INVALID_PARAMS
                    assert reply.error.message == "Unknown task"

                got_a = await _rpc(ca, 7, "tasks/get", {"taskId": tid})
                assert got_a.result["taskId"] == tid
                res_a = await _rpc(ca, 8, "tasks/result", {"taskId": tid})
                assert res_a.result["structuredContent"]["success"] is True
            finally:
                for task in (srv_a, srv_b):
                    task.cancel()
                    with contextlib.suppress(BaseException):
                        await task

    asyncio.run(_exercise())


def test_async_task_preserves_elicitation_context(sample_video: str, tmp_path: Path):
    """Task-augmented video_direct_apply retains MCP Context for elicitation."""
    out = tmp_path / "task_elicit.mp4"
    plan = server_tools_direct.video_direct(sample_video, "trim the first 1 second", output_path=str(out))
    assert plan["success"] is True
    prompts: list[str] = []
    progress_messages: list[str] = []

    async def _exercise() -> dict[str, Any]:
        lowlevel = server_app.mcp._lowlevel_server
        async with create_client_server_memory_streams() as (c, s):
            serving = asyncio.create_task(lowlevel.run(s[0], s[1], lowlevel.create_initialization_options()))
            try:

                async def _send_and_wait(rid: int, method: str, params: dict[str, Any]) -> Any:
                    await c[1].send(
                        SessionMessage(t.JSONRPCRequest(jsonrpc="2.0", id=rid, method=method, params=params))
                    )
                    while True:
                        msg = (await c[0].receive()).message
                        if isinstance(msg, t.JSONRPCRequest) and msg.method == "elicitation/create":
                            prompts.append(str((msg.params or {}).get("message", "")))
                            await c[1].send(
                                SessionMessage(
                                    t.JSONRPCResponse(
                                        jsonrpc="2.0",
                                        id=msg.id,
                                        result={"action": "accept", "content": {"approve": True}},
                                    )
                                )
                            )
                            continue
                        if isinstance(msg, t.JSONRPCNotification) and msg.method == "notifications/progress":
                            pmsg = (msg.params or {}).get("message")
                            if isinstance(pmsg, str):
                                progress_messages.append(pmsg)
                            continue
                        if getattr(msg, "id", None) == rid:
                            return msg

                await _send_and_wait(
                    1,
                    "initialize",
                    {
                        "protocolVersion": "2025-11-25",
                        "capabilities": {"elicitation": {}},
                        "clientInfo": {"name": "test", "version": "1"},
                    },
                )
                await c[1].send(
                    SessionMessage(t.JSONRPCNotification(jsonrpc="2.0", method="notifications/initialized"))
                )
                created = await _send_and_wait(
                    2,
                    "tools/call",
                    {
                        "name": "video_direct_apply",
                        "arguments": {"plan": plan["plan"], "confirm": False},
                        "task": {"ttl": 60_000},
                        "_meta": {"progressToken": "bg-tok"},
                    },
                )
                tid = created.result["task"]["taskId"]
                return (await _send_and_wait(3, "tasks/result", {"taskId": tid})).result
            finally:
                serving.cancel()
                with contextlib.suppress(BaseException):
                    await serving

    result = asyncio.run(_exercise())
    assert prompts and "Apply reviewed Kinocut plan" in prompts[0]
    assert "starting" in progress_messages
    assert "complete" in progress_messages
    assert result["structuredContent"]["success"] is True
    assert result["structuredContent"]["elicited_confirmation"] is True
    assert out.is_file() and out.stat().st_size > 1_000


@pytest.mark.process_timing
def test_async_task_cancel_terminates_live_ffmpeg_and_leaves_no_output(tmp_path: Path):
    """tasks/cancel stops the active ffmpeg process tree and writes no output file."""
    import time

    get_native_guardian_executable()
    long_clip = tmp_path / "long_src.mp4"
    out = tmp_path / "cancelled_out.webm"
    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=640x360:rate=24:duration=45",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            str(long_clip),
        ],
        check=True,
        capture_output=True,
    )

    def _active_ffmpeg_pids(needle: str) -> list[str]:
        proc_dir = Path("/proc")
        if proc_dir.is_dir():
            pids: list[str] = []
            for entry in proc_dir.iterdir():
                if not entry.name.isdigit():
                    continue
                try:
                    cmdline = (entry / "cmdline").read_bytes().replace(b"\x00", b" ").decode("utf-8", errors="replace")
                except OSError:
                    continue
                if needle in cmdline and ("ffmpeg" in cmdline or "process_guardian" in cmdline):
                    pids.append(entry.name)
            return pids
        ps = subprocess.run(["ps", "-axww", "-o", "pid=,command="], check=True, capture_output=True, text=True)
        return [
            line.strip().split()[0]
            for line in ps.stdout.splitlines()
            if needle in line and ("ffmpeg" in line or "process_guardian" in line)
        ]

    async def _exercise() -> tuple[str, float, list[str]]:
        lowlevel = server_app.mcp._lowlevel_server
        async with create_client_server_memory_streams() as (c, s):
            serving = asyncio.create_task(lowlevel.run(s[0], s[1], lowlevel.create_initialization_options()))
            try:

                async def _rpc(rid: int, method: str, params: dict[str, Any]) -> Any:
                    await c[1].send(
                        SessionMessage(t.JSONRPCRequest(jsonrpc="2.0", id=rid, method=method, params=params))
                    )
                    return (await c[0].receive()).message

                await _rpc(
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
                created = await _rpc(
                    2,
                    "tools/call",
                    {
                        "name": "video_convert",
                        "arguments": {"input_path": str(long_clip), "format": "webm", "output_path": str(out)},
                        "task": {"ttl": 60_000},
                    },
                )
                tid = created.result["task"]["taskId"]
                rec = server_app._task_store._records[tid]

                deadline = time.monotonic() + 15.0
                while time.monotonic() < deadline and not _active_ffmpeg_pids(str(long_clip)):
                    if rec.status in ("completed", "failed", "cancelled"):
                        break
                    await asyncio.sleep(0.05)

                active_before = _active_ffmpeg_pids(str(long_clip))
                assert active_before, (
                    "expected live ffmpeg/process_guardian before cancel "
                    f"(status={rec.status!r}, error={rec.error_message!r}, result={rec.result_payload!r})"
                )

                t0 = time.monotonic()
                cancelled = await _rpc(3, "tasks/cancel", {"taskId": tid})
                assert not isinstance(cancelled, t.JSONRPCError), f"unexpected tasks/cancel error: {cancelled}"
                assert rec.asyncio_task is not None
                await asyncio.wait_for(asyncio.shield(rec.asyncio_task), timeout=3.0)
                elapsed = time.monotonic() - t0
                await asyncio.sleep(0.2)
                return cancelled.result["status"], elapsed, _active_ffmpeg_pids(str(long_clip))
            finally:
                serving.cancel()
                with contextlib.suppress(BaseException):
                    await serving

    status, elapsed, lingering = asyncio.run(_exercise())
    assert status == "cancelled"
    assert elapsed < 3.0
    assert lingering == []
    assert not out.exists()


def test_task_store_session_key_fails_closed_and_separates_header_and_conn():
    store = server_app._TaskStore()
    with pytest.raises(RuntimeError, match="missing session header and connection anchor"):
        store.session_key_for(SimpleNamespace())

    class _NonWeakrefConn:
        __slots__ = ()

    with pytest.raises(RuntimeError, match="not weak-referenceable"):
        store.session_key_for(SimpleNamespace(_connection=_NonWeakrefConn()))

    class _Conn:
        pass

    conn = _Conn()
    conn_session = SimpleNamespace(_connection=conn)
    header_req = SimpleNamespace(headers={"mcp-session-id": "hdr-1"})
    assert store.session_key_for(conn_session, header_req) != store.session_key_for(conn_session, None)


@pytest.mark.parametrize(
    ("raw_ttl", "expected"),
    [
        (float("inf"), 300_000),
        (float("nan"), 300_000),
        ("60000", 300_000),
        (True, 300_000),
        (-5, 1_000),
    ],
)
def test_clamp_ttl_ms_rejects_nonfinite_and_invalid_values(raw_ttl: Any, expected: int):
    from kinocut.server_tasks import _clamp_ttl_ms

    assert _clamp_ttl_ms(raw_ttl) == expected


def test_task_failure_is_logged_with_exception(caplog: pytest.LogCaptureFixture):
    class _ExplodingServer:
        async def call_tool(self, name: str, arguments: dict[str, Any], context: Any = None) -> Any:
            raise RuntimeError("boom-task-failure")

    async def _run() -> None:
        store = server_app._TaskStore()
        task = store.start_tool_task(_ExplodingServer(), "video_info", {}, 60_000, session_key="s1")
        with pytest.raises(Exception, match="Background tool execution failed"):
            await store.await_result(task.task_id, session_key="s1")

    with caplog.at_level("ERROR"):
        asyncio.run(_run())
    assert "boom-task-failure" in caplog.text


def test_operation_cancelled_retry_message_omits_parameter_retry():
    from kinocut.tool_routing import retry_message

    msg = retry_message("Cancelled.", "operation_cancelled")
    assert "cancelled" in msg.lower()
    assert "retry with" not in msg.lower()


@pytest.mark.parametrize("protocol_version", ["2025-11-25", "2026-07-28"])
def test_task_capabilities_and_task_call_by_protocol_version(sample_video: str, protocol_version: str):
    async def _run() -> tuple[dict[str, Any], str]:
        lowlevel = server_app.mcp._lowlevel_server
        async with create_client_server_memory_streams() as (c, s):
            serving = asyncio.create_task(lowlevel.run(s[0], s[1], lowlevel.create_initialization_options()))
            try:

                async def _rpc(rid: int, method: str, params: dict[str, Any]) -> Any:
                    await c[1].send(
                        SessionMessage(t.JSONRPCRequest(jsonrpc="2.0", id=rid, method=method, params=params))
                    )
                    return (await c[0].receive()).message

                if protocol_version == "2025-11-25":
                    init = await _rpc(
                        1,
                        "initialize",
                        {
                            "protocolVersion": protocol_version,
                            "capabilities": {},
                            "clientInfo": {"name": "test", "version": "1"},
                        },
                    )
                    await c[1].send(
                        SessionMessage(t.JSONRPCNotification(jsonrpc="2.0", method="notifications/initialized"))
                    )
                    caps = init.result["capabilities"]
                    call_params: dict[str, Any] = {
                        "name": "video_info",
                        "arguments": {"input_path": sample_video},
                        "task": {"ttl": 60_000},
                    }
                else:
                    caps = {}
                    call_params = {
                        "name": "video_info",
                        "arguments": {"input_path": sample_video},
                        "task": {"ttl": 60_000},
                        "_meta": {
                            t.PROTOCOL_VERSION_META_KEY: protocol_version,
                            t.CLIENT_CAPABILITIES_META_KEY: {},
                            t.CLIENT_INFO_META_KEY: {"name": "test", "version": "1"},
                        },
                    }
                created = await _rpc(2, "tools/call", call_params)
                return caps, created.result["task"]["status"]
            finally:
                serving.cancel()
                with contextlib.suppress(BaseException):
                    await serving

    caps, status = asyncio.run(_run())
    if protocol_version == "2025-11-25":
        assert "tasks" in caps
    assert status == "working"
