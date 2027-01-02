"""The Python conversation client (V03, contract D12): a thin in-process adapter over the voice session.

The client opens one project store, imports one clip and runs a command stream through the same
``VoiceSession`` the CLI and MCP adapters use, returning one canonical wire envelope per command
(``kinocut.runtime.protocol.envelope_bytes``). Given the same identities (project id, edit project id,
session id) and the same source bytes, the bytes are identical across all three adapters.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from kinocut.conversation.compiler import source_identity
from kinocut.conversation.controller import ConversationController
from kinocut.contracts._errors import INVALID_RECORD
from kinocut.contracts.capability import VoiceSessionReport
from kinocut.contracts.conversation import CommandReceipt, SessionSnapshot, TurnResult
from kinocut.errors import MCPVideoError
from kinocut.projectstore import conversation as journal
from kinocut.projectstore import ingest_blob, open_project
from kinocut.projectstore.edit_projects import create_edit_project, get_edit_project
from kinocut.runtime.protocol import envelope_bytes, parse_record
from kinocut.voice.providers import voice_session_report
from kinocut.voice.session import COMMAND_OPS, VoiceSession

__all__ = ["COMMAND_OPS", "ConversationClient", "ConversationOpen", "ConversationRecord"]

ConversationRecord = TurnResult | CommandReceipt | SessionSnapshot


@dataclass(frozen=True)
class ConversationOpen:
    """What a client session is bound to: the imported clip's identity and the kernel edit project."""

    session_id: str
    edit_project_id: str
    source_sha256: str
    frame_count: int
    fps_num: int
    fps_den: int


class ConversationClient:
    """One conversation session over one imported clip, addressed in process."""

    def __init__(
        self,
        *,
        project_dir: Path | str,
        session_id: str,
        edit_project_id: str | None = None,
        strict_profile: bool = True,
    ) -> None:
        self.project_dir = Path(project_dir)
        self.session_id = session_id
        self.edit_project_id = edit_project_id
        self.strict_profile = strict_profile
        self.controller: ConversationController | None = None
        self.session: VoiceSession | None = None

    # -- lifecycle ---------------------------------------------------------------------------------------------

    def open_clip(self, media: Path | str) -> ConversationOpen:
        """Import the clip (content-addressed, idempotent) and bind the session to it."""
        if self.controller is not None:
            raise ValueError("the client is already open on a clip")
        media = Path(media)
        project = open_project(self.project_dir)
        digest = ingest_blob(project, str(media), media_type="video/mp4").digest
        edit_project_id = self._ensure_edit_project(project)
        self.controller = ConversationController(
            project,
            session_id=self.session_id,
            source=source_identity(digest, str(media)),
            edit_project_id=edit_project_id,
            strict_profile=self.strict_profile,
        )
        self.session = VoiceSession(self.controller, echo=False)
        source = self.controller.source
        return ConversationOpen(
            session_id=self.session_id,
            edit_project_id=self.controller.edit_project_id,
            source_sha256=source.sha256,
            frame_count=source.frame_count,
            fps_num=source.fps_num,
            fps_den=source.fps_den,
        )

    def _ensure_edit_project(self, project: Any) -> str | None:
        if self.edit_project_id is None:
            return None
        try:
            get_edit_project(project, self.edit_project_id)
        except MCPVideoError as exc:
            if exc.code != INVALID_RECORD:
                raise
            create_edit_project(project, created_by=journal.CREATED_BY, edit_project_id=self.edit_project_id)
        return self.edit_project_id

    def _bound(self) -> VoiceSession:
        if self.session is None or self.controller is None:
            raise ValueError("open a clip before running commands")
        return self.session

    # -- the adapter surface -----------------------------------------------------------------------------------

    def run_stream(self, commands: Iterable[Mapping[str, Any]]) -> list[bytes]:
        """One canonical wire envelope (UTF-8 bytes) per command, in order."""
        return [envelope_bytes(record) for record in self.run_records(commands)]

    def run_records(self, commands: Iterable[Mapping[str, Any]]) -> list[ConversationRecord]:
        """The typed records a command stream produces (what the bytes encode)."""
        return list(self._bound().run_stream(commands))

    def turn(self, text: str, *, at: float | None = None, speak: bool = False) -> TurnResult | None:
        """One finalized utterance through the live loop (None = dropped as TTS echo)."""
        return self._bound().turn(text, at=at, speak=speak)

    def state(self, *, time_domain: str | None = None) -> SessionSnapshot:
        return self._bound().state(time_domain=time_domain)

    def capabilities(self) -> VoiceSessionReport:
        """The truthful voice_session report for this host (contract D8), as a typed record."""
        return voice_session_report()

    # -- the wire format ---------------------------------------------------------------------------------------

    @staticmethod
    def capability_bytes() -> bytes:
        """The capability report as one canonical wire envelope (the adapters surface it verbatim)."""
        return envelope_bytes(voice_session_report())

    @staticmethod
    def parse(line: bytes | str) -> ConversationRecord | VoiceSessionReport:
        """Decode one adapter line back into its typed record (unknown types and fields are refused)."""
        return parse_record(line)  # type: ignore[return-value]

    @staticmethod
    def validate_stream(commands: Sequence[Mapping[str, Any]]) -> None:
        """Refuse a stream before anything runs: every op is one of the closed operations."""
        for index, command in enumerate(commands):
            if not isinstance(command, Mapping) or command.get("op") not in COMMAND_OPS:
                raise ValueError(f"command {index}: op must be one of {sorted(COMMAND_OPS)}")
