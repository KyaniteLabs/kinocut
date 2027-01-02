"""Voice conversation adapters (V03, contract D12): the same session, receipts and records as the CLI."""

from __future__ import annotations

from typing import Annotated, Any

from mcp.types import ToolAnnotations
from pydantic import Field

from .client.conversation import COMMAND_OPS, ConversationClient
from .errors import MCPVideoError
from .output_policy import read_only
from .runtime.protocol import envelope_bytes
from .server_app import _safe_tool, mcp
from .voice.providers import voice_session_report


def _refused(message: str) -> MCPVideoError:
    return MCPVideoError(message, error_type="validation_error", code="invalid_parameter")


def _checked(commands: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Refuse a stream before anything opens: every entry is an object with a closed op."""
    for index, command in enumerate(commands):
        if not isinstance(command, dict) or command.get("op") not in COMMAND_OPS:
            raise _refused(f"command {index}: op must be one of {', '.join(sorted(COMMAND_OPS))}")
    return commands


@mcp.tool(annotations=ToolAnnotations(read_only_hint=True, destructive_hint=False, open_world_hint=False))
@_safe_tool
@read_only
def video_conversation_capabilities() -> dict[str, Any]:
    """Report what voice editing can do on this host right now (contract D8), never more.

    Returns the voice_session capability record verbatim as a canonical JSON string
    (``record``) plus its three headline facts. ``offline_ready`` is true only when a
    microphone, local ASR, local TTS and a desktop-local reasoning runtime are all present;
    it is false on a host without a speech runtime.
    """
    report = voice_session_report()
    components = {item.component: item.availability for item in report.components}
    return {
        "success": True,
        "record": envelope_bytes(report).decode("utf-8"),
        "offline_ready": report.offline_ready,
        "asr": components.get("asr"),
        "tts": components.get("tts"),
    }


@mcp.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, open_world_hint=False))
@_safe_tool
@read_only
def video_conversation(
    commands: Annotated[list[dict[str, Any]], Field(description="Ordered command stream; one record per entry")],
    input_path: Annotated[str, Field(description="Clip the session opens on")],
    session_id: Annotated[str, Field(description="Conversation session id; the same id resumes the journal")],
    project_dir: Annotated[str | None, Field(description="Project store directory")] = None,
    edit_project_id: Annotated[str | None, Field(description="Pin the kernel edit project id")] = None,
    strict_profile: Annotated[bool, Field(strict=True, description="Refuse sources outside the strict profile")] = True,
) -> dict[str, Any]:
    """Run a voice conversation command stream: turn (a finalized utterance), control (undo, redo,
    stop_talking, status, help, ...), interrupt (barge-in: advances the epoch), state.

    Each entry yields exactly one record — TurnResult, CommandReceipt or SessionSnapshot — as a
    canonical JSON string in ``records`` (bytes identical to the CLI and Python client for the same
    identities). Mutations only reach the journal through the conversation controller; nothing renders.
    ``base_revision_id`` null means the live head. Every entry is validated before anything opens.
    """
    _checked(commands)
    if project_dir is None:
        raise _refused("project_dir is required: conversations keep a durable project store")
    client = ConversationClient(
        project_dir=project_dir,
        session_id=session_id,
        edit_project_id=edit_project_id,
        strict_profile=strict_profile,
    )
    opened = client.open_clip(input_path)
    return {
        "success": True,
        "records": [line.decode("utf-8") for line in client.run_stream(commands)],
        "session": {
            "session_id": opened.session_id,
            "edit_project_id": opened.edit_project_id,
            "source_sha256": opened.source_sha256,
            "frame_count": opened.frame_count,
            "fps_num": opened.fps_num,
            "fps_den": opened.fps_den,
        },
    }
