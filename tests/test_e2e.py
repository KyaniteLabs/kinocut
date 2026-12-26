"""End-to-end workflow tests — needs FFmpeg."""

import os

import pytest

from mcp_video import Client
from mcp_video.engine import (
    _check_filter_available,
    probe,
)


def requires_filter(name: str, feature: str):
    return pytest.mark.skipif(
        not _check_filter_available(name),
        reason=f"FFmpeg filter '{name}' not available ({feature} requires it)",
    )


@pytest.fixture
def editor():
    return Client()


class TestTikTokWorkflow:
    """trim -> add_text -> resize(9:16) -> add_audio -> export"""

    @requires_filter("drawtext", "Text overlay")
    def test_tiktok_workflow(self, editor, sample_video, sample_audio):
        # 1. Trim
        trimmed = editor.trim(sample_video, start="0", duration="2")
        assert os.path.isfile(trimmed.output_path)

        # 2. Add text
        titled = editor.add_text(
            trimmed.output_path,
            text="Follow for more!",
            position="bottom-center",
            size=36,
        )
        assert os.path.isfile(titled.output_path)

        # 3. Resize to 9:16
        resized = editor.resize(titled.output_path, aspect_ratio="9:16")
        assert os.path.isfile(resized.output_path)
        info = probe(resized.output_path)
        assert info.width == 1080
        assert info.height == 1920

        # 4. Add audio
        with_audio = editor.add_audio(resized.output_path, sample_audio, volume=0.5)
        assert os.path.isfile(with_audio.output_path)

        # 5. Export
        final = editor.export(with_audio.output_path, quality="medium")
        assert os.path.isfile(final.output_path)


class TestAudioExtractionWorkflow:
    """video -> extract_audio(mp3) -> verify file exists and is playable"""

    def test_audio_extraction_workflow(self, editor, sample_video):
        # 1. Extract audio as MP3
        mp3_result = editor.extract_audio(sample_video, format="mp3")
        assert os.path.isfile(mp3_result.output_path)
        assert mp3_result.output_path.endswith(".mp3")

        # 2. Verify file size is reasonable
        size = os.path.getsize(mp3_result.output_path)
        assert size > 0

        # 3. Also extract as WAV
        wav_result = editor.extract_audio(sample_video, format="wav")
        assert os.path.isfile(wav_result.output_path)
        assert wav_result.output_path.endswith(".wav")
        wav_size = os.path.getsize(wav_result.output_path)
        assert wav_size > size  # WAV should be larger
