"""`kino conversation` (the CLI adapter) and the two MCP conversation tools (V03, contract D12)."""

from __future__ import annotations

import asyncio
import io
import json
import os
import subprocess
import sys
from contextlib import redirect_stdout
from pathlib import Path

import pytest

from kinocut.client.conversation import ConversationClient
from kinocut.contracts.capability import VoiceSessionReport
from kinocut.runtime.protocol import parse_record
from kinocut.server import mcp

from tests.voice._support import build_clip

clip = pytest.fixture(scope="module")(build_clip)

ROOT = Path(__file__).resolve().parents[2]
SESSION_ID = "session:adapter"
EDIT_PROJECT_ID = "edit_project:" + "ef" * 32
STREAM = [
    {
        "op": "turn",
        "command_id": "c1",
        "epoch": 1,
        "base_revision_id": None,
        "utterance": "remove seconds six through eight",
    },
    {"op": "state"},
]


def _env(tmp_path: Path) -> dict[str, str]:
    env = {**os.environ, "KINOCUT_STATE_DIR": str(tmp_path / "state")}
    env.pop("PYTHONPATH", None)
    return env


def _kino(tmp_path: Path, *arguments: str, stdin: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "kinocut", "--format", "json", "conversation", *arguments],
        capture_output=True,
        text=True,
        env=_env(tmp_path),
        cwd=str(ROOT),
        input=stdin,
        check=False,
        timeout=180,
    )


# -- CLI -------------------------------------------------------------------------------------------------------


def test_cli_capabilities_prints_one_truthful_envelope(tmp_path: Path) -> None:
    completed = _kino(tmp_path, "--capabilities")
    assert completed.returncode == 0, completed.stderr
    lines = completed.stdout.splitlines()
    assert len(lines) == 1
    report = parse_record(lines[0])
    assert isinstance(report, VoiceSessionReport) and report.offline_ready is False
    assert {item.component: item.availability for item in report.components}["asr"] == "unavailable"


def test_cli_runs_a_stream_from_stdin_and_prints_one_envelope_per_command(
    tmp_path: Path, clip: tuple[Path, dict]
) -> None:
    media, _ = clip
    store = tmp_path / "store"
    completed = _kino(
        tmp_path,
        "-i",
        str(media),
        "--session-id",
        SESSION_ID,
        "--project-dir",
        str(store),
        "--edit-project-id",
        EDIT_PROJECT_ID,
        "--no-strict-profile",
        stdin="\n".join(json.dumps(command) for command in STREAM),
    )
    assert completed.returncode == 0, completed.stderr
    lines = completed.stdout.splitlines()
    assert len(lines) == 2
    turn, state = (parse_record(line) for line in lines)
    assert turn.receipt.outcome == "committed" and (
        turn.snapshot.active_cut.range.start_frame,
        turn.snapshot.active_cut.range.end_frame,
    ) == (144, 192)
    assert type(state).__name__ == "SessionSnapshot" and state.epoch == 1


def test_cli_replay_of_the_same_stream_is_idempotent_in_its_refusal(tmp_path: Path, clip: tuple[Path, dict]) -> None:
    """A taken command id is never committed twice: the replay answers from the journal, byte for byte."""
    media, _ = clip
    store = tmp_path / "store"
    arguments = [
        "-i",
        str(media),
        "--session-id",
        SESSION_ID,
        "--project-dir",
        str(store),
        "--edit-project-id",
        EDIT_PROJECT_ID,
        "--no-strict-profile",
    ]
    first = _kino(tmp_path, *arguments, stdin=json.dumps(STREAM))
    second = _kino(tmp_path, *arguments, stdin=json.dumps(STREAM))
    third = _kino(tmp_path, *arguments, stdin=json.dumps(STREAM))
    assert first.returncode == second.returncode == 0
    assert second.stdout == third.stdout, "the refusal of a replayed command is deterministic"
    replayed = parse_record(second.stdout.splitlines()[0])
    assert replayed.receipt.outcome == "rejected" and replayed.receipt.rejection_code == "command_id_reuse"
    assert replayed.snapshot.revision_number == 2, "no second mutation"


def test_cli_refuses_an_invalid_op_with_stderr_json_and_no_records(tmp_path: Path, clip: tuple[Path, dict]) -> None:
    media, _ = clip
    completed = _kino(
        tmp_path,
        "-i",
        str(media),
        "--session-id",
        SESSION_ID,
        "--project-dir",
        str(tmp_path / "store"),
        "--no-strict-profile",
        stdin='[{"op": "nope"}]',
    )
    assert completed.returncode == 2 and completed.stdout == ""
    error = json.loads(completed.stderr)
    assert error == {
        "error": "invalid_command",
        "message": "Every command needs an op of turn, control, interrupt or state and only its own keys.",
    }


def test_cli_refuses_bad_json_and_a_missing_session(tmp_path: Path, clip: tuple[Path, dict]) -> None:
    media, _ = clip
    store = tmp_path / "store"
    bad = _kino(
        tmp_path,
        "-i",
        str(media),
        "--session-id",
        SESSION_ID,
        "--project-dir",
        str(store),
        "--no-strict-profile",
        stdin="{not json",
    )
    assert bad.returncode == 2 and json.loads(bad.stderr)["error"] == "invalid_json"
    missing = _kino(tmp_path, "-i", str(media), "--project-dir", str(store), stdin="[]")
    assert missing.returncode == 2 and json.loads(missing.stderr)["error"] == "missing_session"


def test_cli_handler_in_process_matches_the_subprocess_bytes(
    tmp_path: Path, clip: tuple[Path, dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    from kinocut.cli.handlers_conversation import handle_conversation_command
    from kinocut.cli.parser import build_parser

    media, _ = clip
    from tests.voice.test_adapter_parity import seeded_store

    in_process_store = seeded_store(tmp_path / "a", "store")
    process_store = seeded_store(tmp_path / "b", "store")
    monkeypatch.setattr("sys.stdin", io.StringIO(json.dumps(STREAM)))
    arguments = [
        "conversation",
        "-i",
        str(media),
        "--session-id",
        SESSION_ID,
        "--edit-project-id",
        EDIT_PROJECT_ID,
        "--project-dir",
        str(in_process_store),
        "--no-strict-profile",
    ]
    buffer = io.StringIO()
    with redirect_stdout(buffer):
        handle_conversation_command(build_parser().parse_args(arguments), use_json=True)
    process_arguments = [a if a != str(in_process_store) else str(process_store) for a in arguments[1:]]
    process = _kino(tmp_path, *process_arguments, stdin=json.dumps(STREAM))
    assert buffer.getvalue().splitlines() == process.stdout.splitlines()


# -- MCP -------------------------------------------------------------------------------------------------------


def test_mcp_capabilities_report_the_host_truthfully() -> None:
    from kinocut import server_tools_conversation as tools

    result = tools.video_conversation_capabilities()
    report = parse_record(result["record"])
    assert isinstance(report, VoiceSessionReport)
    by_kind = {item.component: item.availability for item in report.components}
    assert result == {
        "success": True,
        "record": result["record"],
        "offline_ready": False,
        "asr": "unavailable",
        "tts": by_kind["tts"],  # whatever the host has (eSpeak NG is present here), never assumed
    }
    assert result["record"] == ConversationClient.capability_bytes().decode("utf-8")


def test_mcp_conversation_runs_a_stream_and_returns_canonical_records(tmp_path: Path, clip: tuple[Path, dict]) -> None:
    from kinocut import server_tools_conversation as tools

    media, manifest = clip
    result = tools.video_conversation(
        commands=STREAM,
        input_path=str(media),
        session_id=SESSION_ID,
        project_dir=str(tmp_path / "store"),
        edit_project_id=EDIT_PROJECT_ID,
        strict_profile=False,
    )
    assert [type(parse_record(record)).__name__ for record in result["records"]] == ["TurnResult", "SessionSnapshot"]
    assert result["session"]["frame_count"] == manifest["decoded_frames"] == 288
    assert result["session"]["edit_project_id"] == EDIT_PROJECT_ID and result["session"]["source_sha256"].startswith(
        "sha256:"
    )


def test_mcp_conversation_refuses_an_unknown_op_before_opening_anything(
    tmp_path: Path, clip: tuple[Path, dict]
) -> None:
    """The tool's safety wrapper turns a refused stream into the structured error result, not a raised exception."""
    from kinocut import server_tools_conversation as tools

    media, _ = clip
    refused = tools.video_conversation(
        commands=[{"op": "nope"}], input_path=str(media), session_id=SESSION_ID, project_dir=str(tmp_path / "store")
    )
    assert refused["success"] is False and refused["error"]["code"] == "invalid_parameter"
    assert "nope" not in json.dumps(refused), "the caller's op is named by type, never echoed"
    assert not (tmp_path / "store").exists(), "nothing was created for a refused stream"
    missing = tools.video_conversation(commands=[], input_path=str(media), session_id=SESSION_ID, project_dir=None)
    assert missing["success"] is False and missing["error"]["code"] == "invalid_parameter"


def test_mcp_tools_are_registered_and_dispatch_through_the_server(tmp_path: Path, clip: tuple[Path, dict]) -> None:
    from kinocut.tool_registry import TOOL_REGISTRY

    media, _ = clip
    assert {"video_conversation", "video_conversation_capabilities"} <= set(TOOL_REGISTRY)

    def payload(result):
        if isinstance(result, dict):
            return result
        structured = getattr(result, "structured_content", None)
        assert structured is not None, f"unexpected result shape: {type(result).__name__}"
        return structured

    capabilities = payload(asyncio.run(mcp.call_tool("video_conversation_capabilities", {})))
    assert parse_record(capabilities["record"]).offline_ready is False
    stream = payload(
        asyncio.run(
            mcp.call_tool(
                "video_conversation",
                {
                    "commands": STREAM,
                    "input_path": str(media),
                    "session_id": SESSION_ID,
                    "project_dir": str(tmp_path / "store"),
                    "strict_profile": False,
                },
            )
        )
    )
    assert len(stream["records"]) == 2 and parse_record(stream["records"][0]).receipt.outcome == "committed"
