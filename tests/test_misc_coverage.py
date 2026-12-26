"""Targeted tests to raise coverage on small utility modules."""

import pytest


class TestAudioEngineInit:
    """Test audio_engine/__init__.py add_generated_audio."""

    def test_add_generated_audio_null_bytes(self, tmp_path):
        from mcp_video.errors import InputFileError
        from mcp_video.audio_engine import add_generated_audio

        with pytest.raises(InputFileError):
            add_generated_audio("/tmp/bad\x00path", {"events": [{"type": "tone"}]}, str(tmp_path / "out.mp4"))

    def test_add_generated_audio_unreadable_video_is_a_processing_error(self, tmp_path):
        from kinocut.audio_engine import add_generated_audio
        from kinocut.errors import ProcessingError

        video = tmp_path / "not-a-video.mp4"
        video.write_bytes(b"\x00" * 4096)

        with pytest.raises(ProcessingError):
            add_generated_audio(
                str(video),
                {"events": [{"type": "tone", "at": 0, "duration": 1, "freq": 440}]},
                str(tmp_path / "out.mp4"),
            )
        assert not (tmp_path / "out.mp4").exists()
