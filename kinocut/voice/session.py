"""The hands-free voice session (V03, contract F02/F04/F09): microphone events become turns.

Pipeline per finalized utterance: ASR event -> ``TranscriptFinalizer`` -> ``EchoGuard`` (a transcript
that repeats what TTS just said is dropped) -> ``kinocut.conversation.grammar`` -> the WP-V02
``ConversationController`` -> a spoken line. The session owns no engine or journal state of its own:
every mutation goes through the controller, so the same session code serves the live mic loop
(:meth:`VoiceSession.turn`, automatic ids) and the text adapters (:meth:`VoiceSession.run_command`,
explicit envelopes).

Epoch rule (contract §3): every interpretive turn (a proposal, a clarification, or an unsupported
request) advances the epoch through ``controller.interrupt`` before it runs, so a late turn from an
earlier epoch can never commit. Undo, redo and the reporting verbs (stop-talking, status, help,
playback and time-domain controls) keep the epoch and write nothing: they never cancel a pending edit.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any, Literal

from kinocut.conversation import grammar
from kinocut.conversation.controller import ConversationController
from kinocut.conversation.time_ranges import frame_to_seconds
from kinocut.contracts.conversation import (
    CommandReceipt,
    EditProposal,
    SessionSnapshot,
    TurnEnvelope,
    TurnResult,
)
from kinocut.voice.providers import (
    AsrEvent,
    EchoGuard,
    SpeechUnavailable,
    Transcript,
    TranscriptFinalizer,
    TtsProvider,
    TtsUtterance,
    voice_session_report,
)

__all__ = [
    "COMMAND_OPS",
    "ConversationCommandError",
    "VoiceSession",
    "VoiceSessionConfig",
    "spoken_line",
]

#: The closed command-stream vocabulary every adapter accepts (contract D12).
COMMAND_OPS: frozenset[str] = frozenset({"turn", "control", "interrupt", "state"})
_OP_KEYS: dict[str, frozenset[str]] = {
    "turn": frozenset({"op", "command_id", "epoch", "base_revision_id", "utterance", "time_domain"}),
    "control": frozenset({"op", "command_id", "epoch", "base_revision_id", "verb", "time_domain"}),
    "interrupt": frozenset({"op", "command_id", "epoch"}),
    "state": frozenset({"op", "time_domain"}),
}
_REQUIRED: dict[str, frozenset[str]] = {
    "turn": frozenset({"command_id", "epoch", "utterance"}),
    "control": frozenset({"command_id", "epoch", "verb"}),
    "interrupt": frozenset({"command_id", "epoch"}),
    "state": frozenset(),
}
_RECORD_TYPES: dict[str, str] = {
    "turn": "TurnResult",
    "control": "TurnResult",
    "interrupt": "CommandReceipt",
    "state": "SessionSnapshot",
}
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_NO_RANGE_LINE = "That does not name a range of at least one frame in this clip."
_UNDO_LINES = {"undo": "Undone.", "redo": "Redone."}


class ConversationCommandError(ValueError):
    """A command-stream entry is not one of the closed operations (adapter input error)."""


@dataclass(frozen=True)
class VoiceSessionConfig:
    """Timing of the finalizer and the echo guard, in seconds on the session clock."""

    end_of_utterance_s: float = 0.8
    pause_continues_s: float = 1.5
    echo_threshold: float = 0.6
    echo_tail_s: float = 2.0


def _say(value: Fraction | int) -> str:
    """A frame-exact quantity as plain spoken seconds (display only; records carry frames)."""
    centiseconds = round(Fraction(value) * 100)
    text = f"{centiseconds // 100}.{int(centiseconds % 100):02d}".rstrip("0").rstrip(".")
    return text or "0"


def _range_of(state: SessionSnapshot) -> tuple[int, int] | None:
    cut = state.active_cut
    return (cut.range.start_frame, cut.range.end_frame) if cut is not None else None


def _clip_seconds(state: SessionSnapshot) -> float:
    source = state.source
    return source.frame_count * source.fps_den / source.fps_num


def _control_result(envelope: TurnEnvelope, state: SessionSnapshot, message: str) -> TurnResult:
    return TurnResult(turn_ref=envelope.turn_ref, outcome="control_result", snapshot=state, message=message)


def spoken_line(result: TurnResult) -> str:
    """What TTS says for one turn outcome; empty means the surface stays silent."""
    question = result.snapshot.active_clarification
    if result.outcome == "clarification" and question is not None:
        return question.question
    if result.outcome in {"unsupported", "error"}:
        return f"I could not do that. {result.message}" if result.message else "I could not do that."
    receipt = result.receipt
    if receipt is not None and receipt.outcome != "committed":
        return f"I did not change anything. {receipt.message}"
    if receipt is not None and receipt.kind in _UNDO_LINES:
        return _UNDO_LINES[receipt.kind]
    if result.outcome == "control_result":
        return result.message
    cut = result.snapshot.active_cut
    if receipt is not None and cut is not None and receipt.kind in {"set_removal", "adjust_removal", "clear_removal"}:
        fps = (result.snapshot.source.fps_num, result.snapshot.source.fps_den)
        if receipt.kind == "set_removal":
            return (
                f"Removed seconds {_say(frame_to_seconds(cut.range.start_frame, fps))} "
                f"to {_say(frame_to_seconds(cut.range.end_frame, fps))}."
            )
        if receipt.kind == "adjust_removal":
            return "Adjusted the cut."
        return "Removed the cut."
    return result.message


def status_line(state: SessionSnapshot) -> str:
    """The spoken status: what the active cut removes, or how to start."""
    cut = state.active_cut
    if cut is None:
        return "No cut yet. " + grammar.HELP_LINE
    fps = (state.source.fps_num, state.source.fps_den)
    return (
        f"{cut.label} removes seconds {_say(frame_to_seconds(cut.range.start_frame, fps))} "
        f"to {_say(frame_to_seconds(cut.range.end_frame, fps))}. You can undo."
    )


def _speech_seconds(text: str) -> float:
    """How long a line is spoken, roughly (the echo guard needs only an end time)."""
    return max(1.5, 0.8 + 0.35 * len(text.split()))


def _identifier(command: Mapping[str, Any], key: str) -> str:
    value = command[key]
    if not isinstance(value, str) or not _ID_RE.match(value):
        raise ConversationCommandError(f"{key} must be a short identifier")
    return value


def _epoch(command: Mapping[str, Any]) -> int:
    value = command["epoch"]
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ConversationCommandError("epoch must be a non-negative integer")
    return value


def _time_domain(command: Mapping[str, Any], fallback: str) -> str:
    value = command.get("time_domain", fallback)
    if value not in {"original", "edited"}:
        raise ConversationCommandError("time_domain must be 'original' or 'edited'")
    return value


@dataclass
class VoiceSession:
    """One hands-free voice session over one imported clip (the live loop and the adapter path)."""

    controller: ConversationController
    config: VoiceSessionConfig = field(default_factory=VoiceSessionConfig)
    tts: TtsProvider | None = None
    clock: Callable[[], float] = time.monotonic
    time_domain: Literal["original", "edited"] = "original"
    echo: bool = True  # the live loop drops transcripts that repeat what TTS said; adapters turn it off

    def __post_init__(self) -> None:
        self.finalizer = TranscriptFinalizer(
            end_of_utterance_s=self.config.end_of_utterance_s, pause_continues_s=self.config.pause_continues_s
        )
        self.echo_guard = EchoGuard(threshold=self.config.echo_threshold, tail_s=self.config.echo_tail_s)
        self.muted = False  # set by stop-talking; a spoken status or help answer does not clear it
        self.spoken: list[TtsUtterance] = []
        self.dropped_echoes = 0
        self.speech_failures = 0  # TTS could not synthesize (the capability report said why)
        self.turns = 0  # interpretive turns and control turns that reached the controller
        self._active_speech: list[tuple[str, float]] = []

    # -- reads -------------------------------------------------------------------------------------------------

    @property
    def session_id(self) -> str:
        return self.controller.session_id

    def state(self, *, time_domain: str | None = None) -> SessionSnapshot:
        return self.controller.get_state(time_domain=time_domain or self.time_domain)

    @property
    def epoch(self) -> int:
        """The epoch the journal is at (the next interpretive turn runs one higher)."""
        return self.state().epoch

    @staticmethod
    def capabilities() -> Any:
        """The truthful voice_session report for this host (contract D8)."""
        return voice_session_report()

    # -- clock-driven intake (the live loop) -------------------------------------------------------------------

    def feed(self, event: AsrEvent) -> list[TurnResult]:
        """One ASR event; a transcript it closes becomes one turn immediately."""
        closed = self.finalizer.push(event)
        return self._closed(closed, event.at)

    def tick(self, now: float) -> list[TurnResult]:
        """Quiet for long enough: the pending transcript becomes one turn."""
        closed = self.finalizer.tick(now)
        return self._closed(closed, now)

    def flush(self) -> list[TurnResult]:
        """End of input: whatever is pending is closed as one last utterance."""
        closed = self.finalizer.flush()
        return self._closed(closed, self._now(None))

    def _closed(self, closed: Transcript | None, at: float) -> list[TurnResult]:
        result = self.turn(closed.text, at=at) if closed is not None else None
        return [result] if result is not None else []

    def turn(self, text: str, *, at: float | None = None, speak: bool = True) -> TurnResult | None:
        """One finalized utterance becomes at most one turn. None = dropped as TTS echo (nothing ran)."""
        now = self._now(at)
        utterance = " ".join(text.split())
        self._settle_speech(now)
        if not utterance:
            return None
        if self.echo and self.echo_guard.is_echo(utterance, now):
            self.dropped_echoes += 1
            return None
        state = self.state()
        read = grammar.interpret(
            utterance,
            has_active_cut=state.active_cut is not None,
            clip_seconds=_clip_seconds(state),
            time_domain=self.time_domain,
        )
        self.turns += 1
        number = self.turns
        if read.kind == "control":
            envelope = self._envelope(state, number, utterance, epoch=state.epoch)
            result = self._control(envelope, state, read.operation or "help")
        elif state.active_clarification is not None:
            # An answer to the open question stays in its epoch and is judged by the same caps.
            envelope = self._envelope(state, number, utterance, epoch=state.epoch)
            result = self._dispatch(envelope, read, state)
        else:
            # A new request supersedes earlier ones: advance the epoch first, then run at it.
            epoch = state.epoch + 1
            self.controller.interrupt(epoch=epoch, command_id=f"epoch:{number}")
            fresh = self.state()
            envelope = self._envelope(fresh, number, utterance, epoch=epoch)
            result = self._dispatch(envelope, read, fresh)
        if speak:
            self._speak(result, now)
        return result

    def _envelope(self, state: SessionSnapshot, number: int, utterance: str, *, epoch: int) -> TurnEnvelope:
        return TurnEnvelope(
            session_id=self.session_id,
            command_id=f"cmd:{number}",
            epoch=epoch,
            base_revision_id=state.revision_id,
            turn_ref=f"turn:{number}",
            utterance=utterance,
            time_domain=self.time_domain,
        )

    # -- the one turn -----------------------------------------------------------------------------------------

    def _dispatch(self, envelope: TurnEnvelope, read: grammar.Interpretation, state: SessionSnapshot) -> TurnResult:
        if read.kind == "proposal":
            proposal = self._proposal(read, state, envelope)
            if isinstance(proposal, str):
                return TurnResult(
                    turn_ref=envelope.turn_ref, outcome="unsupported", snapshot=self.state(), message=proposal
                )
            if state.active_clarification is not None:
                return self.controller.resolve_clarification(envelope, proposal)
            return self.controller.submit_turn(envelope, proposal)
        return self.controller.clarify(
            envelope,
            read.reason_code or "unsupported_scope",
            read.question or grammar.HELP_LINE,
            list(read.options) or None,
        )

    def _proposal(
        self, read: grammar.Interpretation, state: SessionSnapshot, envelope: TurnEnvelope
    ) -> EditProposal | str:
        if read.operation == "clear_removal" and state.active_cut is None:
            return "There is no cut to clear."
        source = state.source
        frames = grammar.frames_for(
            read.args,
            fps_num=source.fps_num,
            fps_den=source.fps_den,
            frame_count=source.frame_count,
            active_range=_range_of(state),
        )
        if not frames:
            return _NO_RANGE_LINE
        fields: dict[str, Any] = {
            "operation": read.operation,
            "turn_ref": envelope.turn_ref,
            "time_domain": envelope.time_domain,
        }
        for key in ("range", "start_frame", "end_frame", "cut_ref"):
            if key in frames:
                fields[key] = frames[key]
        if read.operation == "clear_removal" and state.active_cut is not None:
            fields["cut_ref"] = fields.get("cut_ref") or state.active_cut.cut_id
        try:
            return EditProposal(**fields)
        except ValueError:
            return "That edit cannot be expressed on this clip."

    def _control(self, envelope: TurnEnvelope, state: SessionSnapshot, verb: str) -> TurnResult:
        if verb in {"undo", "redo"}:
            return self.controller.control(envelope, verb)
        if verb == "stop_talking":
            self.muted = True
            for utterance_id, _ in self._active_speech:
                self.echo_guard.end_utterance(utterance_id, self._now(None))
            self._active_speech = []
            return _control_result(envelope, state, "")
        if verb == "stop_playback":
            return _control_result(envelope, state, "")
        if verb in {"use_original_times", "use_edited_times"}:
            self.time_domain = "original" if verb == "use_original_times" else "edited"
            return _control_result(envelope, self.state(), f"Times are now spoken against the {self.time_domain} clip.")
        if verb == "status":
            return _control_result(envelope, self.state(), status_line(self.state()))
        if verb in grammar.REPORTING_VERBS:
            return _control_result(envelope, state, grammar.HELP_LINE)
        return self.controller.control(envelope, verb)

    # -- speech ------------------------------------------------------------------------------------------------

    def _now(self, at: float | None) -> float:
        return self.clock() if at is None else at

    def _speak(self, result: TurnResult, now: float) -> None:
        line = spoken_line(result)
        if not line or self.muted or self.tts is None:
            return
        utterance_id = f"tts:{len(self.spoken) + 1}"
        try:
            utterance = self.tts.synthesize(utterance_id, line)
        except SpeechUnavailable:
            self.speech_failures += 1
            return
        self.spoken.append(utterance)
        self.echo_guard.begin_utterance(utterance_id, line, now)
        self._active_speech.append((utterance_id, now + _speech_seconds(line)))

    def _settle_speech(self, now: float) -> None:
        """Lines whose estimated end has passed leave the active set; their echo tail runs from that end."""
        settled = [item for item in self._active_speech if item[1] <= now]
        self._active_speech = [item for item in self._active_speech if item[1] > now]
        for utterance_id, ends_at in settled:
            self.echo_guard.end_utterance(utterance_id, ends_at)

    # -- the adapter path (contract D12): explicit envelopes, identical records -----------------------------------

    def run_stream(self, commands: Iterable[Mapping[str, Any]]) -> list[TurnResult | CommandReceipt | SessionSnapshot]:
        """Run a command stream in order; one record per entry, deterministic in the ids the stream carries."""
        return [self.run_command(command) for command in commands]

    def run_command(self, command: Mapping[str, Any]) -> TurnResult | CommandReceipt | SessionSnapshot:
        """One command-stream entry -> exactly one typed record.

        ``turn`` carries an explicit epoch and command id (the caller owns barge-in through ``interrupt``);
        ``base_revision_id`` null means the live head. No echo guard and no speech run on this path.
        """
        if not isinstance(command, Mapping):
            raise ConversationCommandError("a command is an object")
        op = command.get("op")
        if op not in COMMAND_OPS:
            raise ConversationCommandError(f"unknown op; one of {sorted(COMMAND_OPS)}")
        unknown = set(command) - _OP_KEYS[op]
        missing = _REQUIRED[op] - set(command)
        if unknown:
            raise ConversationCommandError(f"{op}: unknown keys {sorted(unknown)}")
        if missing:
            raise ConversationCommandError(f"{op}: missing keys {sorted(missing)}")
        if op == "state":
            return self.controller.get_state(time_domain=_time_domain(command, self.time_domain))
        if op == "interrupt":
            return self.controller.interrupt(epoch=_epoch(command), command_id=_identifier(command, "command_id"))
        state = self.state()
        command_id = _identifier(command, "command_id")
        epoch = _epoch(command)
        base = command.get("base_revision_id")
        if base is not None and not isinstance(base, str):
            raise ConversationCommandError("base_revision_id must be a revision id or null")
        time_domain = _time_domain(command, self.time_domain)
        utterance = command.get("utterance") if op == "turn" else command.get("verb")
        if not isinstance(utterance, str) or not utterance.strip():
            raise ConversationCommandError(f"{op}: {'utterance' if op == 'turn' else 'verb'} must be text")
        envelope = TurnEnvelope(
            session_id=self.session_id,
            command_id=command_id,
            epoch=epoch,
            base_revision_id=base or state.revision_id,
            turn_ref=f"turn:{command_id}",
            utterance=utterance.strip(),
            time_domain=time_domain,
        )
        if op == "control":
            return self._control(envelope, state, utterance.strip())
        read = grammar.interpret(
            utterance,
            has_active_cut=state.active_cut is not None,
            clip_seconds=_clip_seconds(state),
            time_domain=time_domain,
        )
        if read.kind == "control":
            return self._control(envelope, state, read.operation or "help")
        return self._dispatch(envelope, read, state)

    # -- recorded traces (tests and the verifier) ----------------------------------------------------------------

    def play(self, events: Iterable[AsrEvent | Mapping[str, Any]], *, until: float) -> list[TurnResult]:
        """Feed recorded ASR events in time order and collect every turn they produce."""
        results: list[TurnResult] = []
        now = 0.0
        for item in events:
            event = AsrEvent.from_dict(item) if isinstance(item, Mapping) else item
            now = max(now, event.at)
            results.extend(self.feed(event))
            results.extend(self.tick(now))
        results.extend(self.tick(until))
        results.extend(self.flush())
        return results
