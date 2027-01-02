"""Speech providers for the hands-free voice client (V03): ASR events, transcript finalizing, TTS, echo guard.

The provider contracts are what every surface feeds into the voice session: a local runtime
binding, the desktop browser bridge, or a recorded trace (the verifier protocol's scenarios).
Nothing here calls a paid API; a missing runtime is reported as such, never substituted.
"""

from kinocut.voice.providers import (
    AsrEvent,
    EchoGuard,
    EspeakTts,
    RecordedAsr,
    SpeechRuntime,
    SpeechUnavailable,
    Transcript,
    TranscriptFinalizer,
    TtsUtterance,
    UnavailableAsr,
    UnavailableTts,
    detect_speech_runtime,
    voice_session_report,
)

__all__ = [
    "AsrEvent",
    "EchoGuard",
    "EspeakTts",
    "RecordedAsr",
    "SpeechRuntime",
    "SpeechUnavailable",
    "Transcript",
    "TranscriptFinalizer",
    "TtsUtterance",
    "UnavailableAsr",
    "UnavailableTts",
    "detect_speech_runtime",
    "voice_session_report",
]
