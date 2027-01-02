"""The voice_session capability report is truthful (contract D8): it never claims what the host lacks."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from kinocut.client.conversation import ConversationClient
from kinocut.contracts.capability import SpeechComponent, VoiceResourceLimits, VoiceSessionReport
from kinocut.runtime.protocol import envelope_bytes, parse_record
from kinocut.voice.providers import SpeechRuntime, detect_speech_runtime, voice_session_report
from kinocut.voice.session import VoiceSession

KINDS = ("microphone", "asr", "tts", "echo_cancellation", "reasoning_model", "preview")


def test_this_host_reports_no_asr_and_no_offline_readiness():
    """No ASR/AEC/inference runtime is installed on the reference host: the report must say so.

    TTS is reported as whatever the host has (eSpeak NG is present on this machine), never assumed.
    """
    report = voice_session_report()
    assert [item.component for item in report.components] == list(KINDS)
    by_kind = {item.component: item for item in report.components}
    assert by_kind["asr"].availability == "unavailable" and by_kind["asr"].provider is None
    assert by_kind["echo_cancellation"].availability == "unavailable"
    assert by_kind["reasoning_model"].availability == "unavailable"
    assert by_kind["tts"].availability in {"available", "unavailable"}
    assert (by_kind["tts"].availability == "available") == (by_kind["tts"].provider is not None)
    assert report.offline_ready is False
    assert report.reason_code and report.reason_code != "ready"


def test_the_report_is_bound_to_the_detected_runtime():
    runtime = detect_speech_runtime()
    assert isinstance(runtime, SpeechRuntime)
    report = voice_session_report(runtime)
    assert report.offline_ready is False
    assert all(item.availability in {"available", "unavailable", "unverified"} for item in report.components)


def test_offline_readiness_is_validator_bound_to_every_component_and_a_desktop_local_model():
    def report(**overrides):
        components = [
            SpeechComponent(component=kind, availability="available", provider="x", detail=None) for kind in KINDS
        ]
        fields = {
            "components": tuple(components),
            "model_execution_location": "desktop_local",
            "offline_ready": True,
            "reason_code": None,
            "resource_limits": VoiceResourceLimits(),
        }
        fields.update(overrides)
        return VoiceSessionReport(**fields)

    assert report().offline_ready is True
    assert (
        report().resource_limits.clarifications_per_request == 2
        and report().resource_limits.clarifications_per_episode == 3
    )
    with pytest.raises(ValidationError):
        report(model_execution_location="none")
    with pytest.raises(ValidationError):
        report(
            components=tuple(
                SpeechComponent(component=k, availability="unavailable", provider=None, detail=None) for k in KINDS
            )
        )
    with pytest.raises(ValidationError):
        report(
            components=tuple(
                SpeechComponent(component="asr", availability="available", provider="x", detail=None) for _ in KINDS
            )
        )


def test_adapters_surface_the_report_verbatim_as_one_canonical_envelope():
    """The CLI, the client and the MCP tool emit the same bytes for the capability record."""
    line = ConversationClient.capability_bytes()
    assert line == envelope_bytes(VoiceSession.capabilities())
    parsed = parse_record(line)
    assert isinstance(parsed, VoiceSessionReport) and parsed == voice_session_report()
    assert b"offline_ready" in line and b'"offline_ready":false' in line


def test_the_report_never_names_home_paths_or_secrets():
    import re
    from pathlib import Path

    text = envelope_bytes(voice_session_report()).decode("utf-8")
    assert str(Path.home()) not in text
    assert not re.search(r'"(api_key|secret|password|auth_token|bearer|authorization)"', text, re.IGNORECASE)
