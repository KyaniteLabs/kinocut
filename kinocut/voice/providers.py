"""Speech providers for the hands-free voice client: ASR events, transcript finalizing, TTS, echo guard.

Fault families 4-5 of the verifier protocol (provisional and echo mutations) are handled here and
in the session, before anything reaches the controller:

* A partial hypothesis never becomes a turn; only a finalized transcript does.
* Paused speech is one utterance while the pause stays under ``pause_continues_s``.
* A self-correction ("no wait", "sorry", "actually") drops everything before the last marker.
* A transcript that repeats what TTS just said (or is saying) is echo and is dropped, not edited.
* ``two``/``to`` confusions and bare numerals become focused clarifications, never guesses.

The runtime report is measured on the host it runs on (contract D8): no ASR runtime is bound in
this build, TTS is available only when a local synthesizer binary exists, and offline readiness is
never claimed without every component (validator-enforced on ``VoiceSessionReport``).
"""

from __future__ import annotations

import importlib.util
import re
import shutil
import subprocess
import tempfile
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol

from kinocut.contracts.capability import (
    SPEECH_COMPONENT_ORDER,
    SpeechComponent,
    VoiceResourceLimits,
    VoiceSessionReport,
)
from kinocut.direct.parser import _normalize
from kinocut.errors import MCPVideoError

AsrEventKind = Literal["speech_started", "partial", "final", "speech_stopped"]

_CORRECTION_RE = re.compile(
    r"\b(?:no wait|no,? wait|wait,? no|sorry|actually|i mean|scratch that|no,? forget that|correction|rather)\b"
    r"|\bno,?(?=\s+\S)"
)
_TOKEN_RE = re.compile(r"[a-z0-9']+")


class SpeechUnavailable(MCPVideoError):
    """A speech runtime the host does not have; ``code`` names the missing piece."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message, error_type="environment_error", code=code)
        self.unavailable_code = code


# -- ASR events and transcripts --------------------------------------------------------------------


@dataclass(frozen=True)
class AsrEvent:
    """One streaming-ASR event; ``at`` is seconds on the session clock, ``seq`` the provider sequence."""

    kind: AsrEventKind
    text: str = ""
    at: float = 0.0
    seq: int = 0

    def to_dict(self) -> dict:
        return {"kind": self.kind, "text": self.text, "at": self.at, "seq": self.seq}

    @classmethod
    def from_dict(cls, payload: dict) -> AsrEvent:
        allowed = {"kind", "text", "at", "seq"}
        if set(payload) - allowed:
            raise ValueError(f"an ASR event carries only {sorted(allowed)}")
        return cls(
            kind=payload.get("kind", "partial"),  # type: ignore[arg-type]
            text=str(payload.get("text", ""))[:4096],
            at=float(payload.get("at", 0.0)),
            seq=int(payload.get("seq", 0)),
        )


@dataclass(frozen=True)
class Transcript:
    """A finalized utterance: the only text the session ever interprets."""

    text: str
    segments: int = 1  # finalized segments joined across tolerated pauses
    corrected: bool = False  # a self-correction dropped text before the last marker


def after_last_correction(text: str) -> tuple[str, bool]:
    """The text after the last correction marker, and whether anything was dropped."""
    matches = list(_CORRECTION_RE.finditer(text))
    if not matches:
        return text, False
    tail = text[matches[-1].end() :].strip(" ,.!;")
    return (tail, True) if tail else (text, False)


class TranscriptFinalizer:
    """Turn streaming ASR events into finalized transcripts; partials and echo never become turns.

    Deterministic on the event sequence and the session clock: the same recorded trace yields the
    same transcripts every time (the verifier protocol's recorded-speech scenarios).
    """

    def __init__(self, *, end_of_utterance_s: float = 0.8, pause_continues_s: float = 1.5) -> None:
        self.end_of_utterance_s = end_of_utterance_s
        self.pause_continues_s = pause_continues_s
        self._final_parts: list[str] = []
        self._final_at: float | None = None
        self._last_activity_at: float | None = None
        self._speaking = False
        self.dropped_partials = 0
        self._last_seq = -1

    @property
    def pending_text(self) -> str:
        return " ".join(self._final_parts)

    def push(self, event: AsrEvent) -> Transcript | None:
        """Feed one event; returns a transcript when an earlier utterance is closed by this event."""
        if event.seq <= self._last_seq and event.seq != 0:
            return None  # a redelivered or out-of-order event is ignored
        self._last_seq = event.seq
        out: Transcript | None = None
        if event.kind == "speech_started":
            if self._final_at is not None and event.at - self._final_at > self.pause_continues_s:
                out = self._close()
            self._speaking = True
        elif event.kind == "partial":
            self.dropped_partials += 1  # provisional text is counted, never interpreted
            self._speaking = True
        elif event.kind == "final":
            text = event.text.strip()
            if text:
                self._final_parts.append(text)
            self._final_at = event.at
        elif event.kind == "speech_stopped":
            self._speaking = False
        else:
            return None
        self._last_activity_at = event.at
        if out is None:
            out = self.tick(event.at)
        return out

    def tick(self, now: float) -> Transcript | None:
        """Close the utterance once speech has been quiet for ``end_of_utterance_s``."""
        if self._speaking or not self._final_parts or self._final_at is None:
            return None
        if now - max(self._final_at, self._last_activity_at or 0.0) < self.end_of_utterance_s:
            return None
        return self._close()

    def flush(self) -> Transcript | None:
        """End of stream: whatever was finalized becomes a transcript."""
        return self._close()

    def _close(self) -> Transcript | None:
        if not self._final_parts:
            return None
        raw = " ".join(self._final_parts)
        # The grammar resolves the correction (it re-attaches the verb that preceded the marker);
        # the finalizer only reports that one occurred, so the pre-correction text never mutates.
        _, corrected = after_last_correction(raw)
        segments = len(self._final_parts)
        self._final_parts = []
        self._final_at = None
        return Transcript(text=raw.strip(), segments=segments, corrected=corrected)


# -- Echo guard --------------------------------------------------------------------------------------


def _tokens(text: str) -> frozenset[str]:
    normalized, _ = _normalize(text)
    return frozenset(_TOKEN_RE.findall(normalized))


class EchoGuard:
    """Drop a transcript that repeats what TTS is saying or just said (microphone hears the speaker)."""

    def __init__(self, *, threshold: float = 0.6, tail_s: float = 2.0) -> None:
        self.threshold = threshold
        self.tail_s = tail_s
        self._active: dict[str, frozenset[str]] = {}
        self._recent: list[tuple[float, frozenset[str]]] = []
        self.dropped = 0

    def begin_utterance(self, utterance_id: str, text: str, at: float) -> None:
        self._active[utterance_id] = _tokens(text)

    def end_utterance(self, utterance_id: str, at: float) -> None:
        tokens = self._active.pop(utterance_id, None)
        if tokens:
            self._recent.append((at, tokens))
            self._recent = [item for item in self._recent if at - item[0] <= self.tail_s]

    def is_echo(self, text: str, at: float) -> bool:
        """True when the transcript repeats a spoken line.

        The overlap is measured against the longer of the two token sets, so a transcript that
        merely *contains* part of a line (an answer that repeats the option a question suggested)
        is kept, while a verbatim or near-verbatim echo of the speaker is dropped.
        """
        heard = _tokens(text)
        if not heard:
            return False
        self._recent = [item for item in self._recent if at - item[0] <= self.tail_s]
        candidates = [*self._active.values(), *(tokens for _, tokens in self._recent)]
        for spoken in candidates:
            overlap = len(heard & spoken)
            if overlap and overlap / max(len(heard), len(spoken)) >= self.threshold:
                self.dropped += 1
                return True
        return False


# -- Providers ---------------------------------------------------------------------------------------


class AsrProvider(Protocol):
    """A source of ASR events: a local runtime binding, the browser bridge, or a recorded trace."""

    name: str
    offline: bool

    def events(self) -> Iterator[AsrEvent]: ...


class TtsProvider(Protocol):
    """A local synthesizer: text to an audio file the client plays."""

    name: str
    offline: bool

    def synthesize(self, utterance_id: str, text: str) -> TtsUtterance: ...


@dataclass(frozen=True)
class TtsUtterance:
    utterance_id: str
    text: str
    provider: str
    audio_path: str | None = None
    offline: bool = True


@dataclass(frozen=True)
class UnavailableAsr:
    name: str = "none"
    offline: bool = False

    def events(self) -> Iterator[AsrEvent]:
        raise SpeechUnavailable("asr_runtime_missing", "no speech-to-text runtime is bound on this host")
        yield  # pragma: no cover - makes this a generator


@dataclass(frozen=True)
class UnavailableTts:
    name: str = "none"
    offline: bool = False

    def synthesize(self, utterance_id: str, text: str) -> TtsUtterance:
        raise SpeechUnavailable("tts_runtime_missing", "no text-to-speech runtime is installed on this host")


@dataclass(frozen=True)
class RecordedAsr:
    """Replays a recorded event trace (verifier protocol scenarios); offline and deterministic."""

    events_: tuple[AsrEvent, ...]
    name: str = "recorded"
    offline: bool = True

    def events(self) -> Iterator[AsrEvent]:
        yield from self.events_

    @classmethod
    def from_dicts(cls, payloads: Iterable[dict]) -> RecordedAsr:
        return cls(tuple(AsrEvent.from_dict(item) for item in payloads))


class EspeakTts:
    """``espeak``/``espeak-ng`` to a WAV file: a local, offline synthesizer present on most Linux desktops."""

    name: str = "espeak"
    offline: bool = True

    def __init__(self, binary: str | None = None, *, voice: str = "en-us", wpm: int = 170) -> None:
        self.binary = binary or shutil.which("espeak-ng") or shutil.which("espeak") or ""
        self.voice = voice
        self.wpm = wpm
        self._counter = 0

    @property
    def available(self) -> bool:
        return bool(self.binary)

    def synthesize(self, utterance_id: str, text: str) -> TtsUtterance:
        if not self.available:
            raise SpeechUnavailable("tts_runtime_missing", "no text-to-speech runtime is installed on this host")
        self._counter += 1
        # The synthesizer is a separate process that follows a symlink already sitting at its target, so
        # the target never gets a predictable name under the shared temp directory (CWE-59): each utterance
        # lands in a fresh private directory (mkdtemp, 0700) that only this uid can write, the house pattern
        # server_tools_audio._secure_temp_audio answers with mkstemp. The file name carries the counter only,
        # never the caller's utterance id, so no caller text can reach the path.
        out_dir = Path(tempfile.mkdtemp(prefix="kinocut-voice-"))
        target = out_dir / f"{self._counter}.wav"
        subprocess.run(  # noqa: S603 - a resolved local synthesizer, text as one argv element, never a shell
            [self.binary, "-v", self.voice, "-s", str(self.wpm), "-w", str(target), text[:512]],
            stdin=subprocess.DEVNULL,
            check=True,
            capture_output=True,
            timeout=30,
        )
        if not target.exists() or target.stat().st_size < 44:
            raise SpeechUnavailable("tts_runtime_missing", "the synthesizer produced no audio")
        return TtsUtterance(utterance_id=utterance_id, text=text, provider=self.name, audio_path=str(target))


# -- Runtime detection and the truthful capability report -------------------------------------------


@dataclass(frozen=True)
class SpeechRuntime:
    """What the host has, measured: each field is a probe result, never an assumption."""

    microphone: Literal["available", "unavailable", "unverified"] = "unverified"
    microphone_provider: str | None = None
    asr_available: bool = False
    asr_provider: str | None = None
    tts_available: bool = False
    tts_provider: str | None = None
    aec_available: bool = False
    reasoning_available: bool = False
    reasoning_provider: str | None = None
    preview_available: bool = False
    model_execution_location: Literal["desktop_local", "none"] = "none"


def _has_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def _microphone() -> tuple[str, str | None]:
    pactl = shutil.which("pactl")
    if pactl:
        try:
            listing = subprocess.run(  # noqa: S603 - a resolved local mixer binary, fixed arguments
                [pactl, "list", "short", "sources"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=5,
            )
        except (OSError, subprocess.SubprocessError):
            listing = None
        if listing is not None and listing.returncode == 0:
            sources = [
                line for line in listing.stdout.splitlines() if line.strip() and not line.strip().endswith(".monitor")
            ]
            return ("available", "pipewire") if sources else ("unavailable", None)
    arecord = shutil.which("arecord")
    if arecord:
        try:
            listing = subprocess.run(  # noqa: S603 - a resolved local recorder binary, fixed arguments
                [arecord, "-l"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=5,
            )
            if listing.returncode == 0 and re.search(r"^\s*card \d+", listing.stdout, re.MULTILINE):
                return ("available", "alsa")
            return ("unavailable", None)
        except (OSError, subprocess.SubprocessError):
            return ("unverified", None)
    return ("unverified", None)


def detect_speech_runtime() -> SpeechRuntime:
    """Probe the host (pipewire/alsa, synthesizer binaries, AEC and inference modules); no installs, no network."""
    microphone, microphone_provider = _microphone()
    espeak = shutil.which("espeak-ng") or shutil.which("espeak")
    # Acoustic echo cancellation is a DSP library the client drives; a pulseaudio binary alone is not one.
    aec = _has_module("webrtc_audio_processing") or _has_module("speexdsp")
    llama_cpp = _has_module("llama_cpp") or bool(shutil.which("llama-server"))
    return SpeechRuntime(
        microphone=microphone,  # type: ignore[arg-type]
        microphone_provider=microphone_provider,
        asr_available=False,  # no ASR runtime binding ships in V03; the browser bridge is not offline ASR
        tts_available=bool(espeak),
        tts_provider="espeak" if espeak else None,
        aec_available=aec,
        reasoning_available=llama_cpp,
        reasoning_provider="llama_cpp" if llama_cpp else None,
        model_execution_location="desktop_local" if llama_cpp else "none",
    )


def voice_session_report(runtime: SpeechRuntime | None = None) -> VoiceSessionReport:
    """The ``voice_session`` capability report, truthful on the host it was measured on (contract D8)."""
    runtime = runtime or detect_speech_runtime()

    def component(
        kind: str, ok: bool, reason: str, provider: str | None = None, detail: str | None = None
    ) -> SpeechComponent:
        return SpeechComponent(
            component=kind,  # type: ignore[arg-type]
            availability="available" if ok else ("unverified" if reason == "device_unverified" else "unavailable"),
            reason_code=None if ok else reason,
            provider=provider if ok else None,
            detail=detail,
        )

    components = (
        component(
            "microphone",
            runtime.microphone == "available",
            "device_unverified" if runtime.microphone == "unverified" else "device_missing",
            runtime.microphone_provider,
        ),
        component("asr", runtime.asr_available, "runtime_missing", runtime.asr_provider),
        component("tts", runtime.tts_available, "runtime_missing", runtime.tts_provider),
        component("echo_cancellation", runtime.aec_available, "runtime_missing"),
        component(
            "reasoning_model",
            runtime.reasoning_available,
            "runtime_missing",
            runtime.reasoning_provider,
            None
            if runtime.reasoning_available
            else "No local inference runtime is installed. The model never runs in the cloud.",
        ),
        component("preview", runtime.preview_available, "not_in_build", None, "Preview and export arrive with V04."),
    )
    if tuple(item.component for item in components) != SPEECH_COMPONENT_ORDER:
        raise ValueError("the report must list one component per kind in the canonical order")
    offline_ready = (
        all(item.availability == "available" for item in components)
        and runtime.model_execution_location == "desktop_local"
    )
    if offline_ready:
        reason, remediation = None, None
    elif not (runtime.asr_available and runtime.tts_available):
        reason = "speech_runtime_missing"
        remediation = (
            "Install the local speech runtimes named in the runtime manifest. This build never calls a cloud API."
        )
    elif not runtime.reasoning_available:
        reason = "reasoning_runtime_missing"
        remediation = "Install the local inference runtime. This build never calls a cloud API."
    else:
        reason = "preview_not_in_build"
        remediation = "Preview and export arrive with V04."
    return VoiceSessionReport(
        components=components,
        model_execution_location=runtime.model_execution_location,
        offline_ready=offline_ready,
        resource_limits=VoiceResourceLimits(),
        reason_code=reason,
        remediation=remediation,
    )


__all__ = [
    "AsrEvent",
    "AsrProvider",
    "EchoGuard",
    "EspeakTts",
    "RecordedAsr",
    "SpeechRuntime",
    "SpeechUnavailable",
    "Transcript",
    "TranscriptFinalizer",
    "TtsProvider",
    "TtsUtterance",
    "UnavailableAsr",
    "UnavailableTts",
    "after_last_correction",
    "detect_speech_runtime",
    "voice_session_report",
]
