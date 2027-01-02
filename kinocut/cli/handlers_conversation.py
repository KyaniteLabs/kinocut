"""CLI parity for the voice conversation adapter (V03, contract D12).

``kino conversation`` is a thin adapter over the same ``ConversationClient`` the Python client and
the MCP tool use: one canonical wire envelope per command on stdout, nothing else. Input errors
(bad JSON, an op outside the closed vocabulary) are reported on stderr as JSON with exit code 2, so a
consumer can never mistake an error line for a record.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from typing import Any

_INPUT_ERRORS: dict[str, str] = {
    "invalid_json": "The commands must be a JSON array of objects or one JSON object per line.",
    "invalid_command": "Every command needs an op of turn, control, interrupt or state and only its own keys.",
    "missing_session": "A session id is required to open a clip.",
}


def default_conversation_project_dir() -> Path:
    """The project store for conversations: ``KINOCUT_STATE_DIR`` -> ``XDG_STATE_HOME`` -> ~/.local/state."""
    state_dir = os.environ.get("KINOCUT_STATE_DIR")
    if not state_dir:
        base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
        state_dir = str(Path(base) / "kinocut")
    return Path(state_dir) / "conversation"


def _read_commands(source: str) -> list[dict[str, Any]]:
    text = sys.stdin.read() if source == "-" else Path(source).read_text(encoding="utf-8")
    text = text.strip()
    if not text:
        return []
    if text.startswith("["):
        loaded = json.loads(text)
        if not isinstance(loaded, list):
            raise ValueError("a JSON array")
        commands = loaded
    else:
        commands = [json.loads(line) for line in text.splitlines() if line.strip()]
    if not all(isinstance(command, dict) for command in commands):
        raise ValueError("objects")
    return commands  # type: ignore[return-value]


def _stderr_json(payload: dict[str, Any]) -> None:
    sys.stderr.write(json.dumps(payload, indent=2) + "\n")


def _fail(code: str, exit_code: int) -> None:
    _stderr_json({"error": code, "message": _INPUT_ERRORS.get(code, "The conversation command was refused.")})
    raise SystemExit(exit_code)


def handle_conversation_command(args, *, use_json: bool) -> bool:
    if args.command != "conversation":
        return False
    from ..client.conversation import ConversationClient
    from ..errors import MCPVideoError
    from ..operation_results import _error_result

    if args.capabilities:
        sys.stdout.write(ConversationClient.capability_bytes().decode("utf-8") + "\n")
        return True
    if not args.input or not args.session_id:
        _fail("missing_session", 2)
    try:
        commands = _read_commands(args.commands)
        ConversationClient.validate_stream(commands)
    except json.JSONDecodeError:
        _fail("invalid_json", 2)
    except ValueError:
        _fail("invalid_command", 2)
    client = ConversationClient(
        project_dir=args.project_dir or default_conversation_project_dir(),
        session_id=args.session_id,
        edit_project_id=args.edit_project_id,
        strict_profile=not args.no_strict_profile,
    )
    try:
        client.open_clip(args.input)
        lines = client.run_stream(commands)
    except MCPVideoError as exc:
        _stderr_json(_error_result(exc))
        raise SystemExit(1) from None
    for line in lines:
        sys.stdout.write(line.decode("utf-8") + "\n")
    return True
