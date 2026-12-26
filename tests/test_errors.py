"""Tests for error classes and parse_ffmpeg_error — no FFmpeg needed."""

import pytest

from mcp_video.errors import (
    MCPVideoError,
    CodecError,
    FFmpegNotFoundError,
    InputFileError,
    ProcessingError,
    ResourceError,
    _strip_ffmpeg_banner,
    parse_ffmpeg_error,
)


class TestMCPVideoError:
    def test_to_dict_structure(self):
        err = MCPVideoError("something went wrong")
        d = err.to_dict()
        assert d["type"] == "unknown_error"
        assert d["code"] == "unknown"
        assert d["message"].startswith("something went wrong; retry with ")
        assert "(MCP)" in d["message"]
        assert "(CLI)" in d["message"]
        assert "suggested_action" not in d
        assert "documentation_url" not in d

    def test_with_suggested_action(self):
        err = MCPVideoError(
            "test error",
            suggested_action={"auto_fix": True, "description": "try again"},
        )
        d = err.to_dict()
        assert "suggested_action" in d
        assert d["suggested_action"]["auto_fix"] is True

    def test_with_docs_url(self):
        err = MCPVideoError(
            "test error",
            docs_url="https://example.com/docs",
        )
        d = err.to_dict()
        assert "documentation_url" in d
        assert d["documentation_url"] == "https://example.com/docs"


class TestFFmpegNotFoundError:
    def test_error_type(self):
        err = FFmpegNotFoundError()
        assert err.error_type == "dependency_error"
        assert err.code == "ffmpeg_not_found"


class TestInputFileError:
    def test_message_does_not_include_the_path(self):
        # An error names the argument and the failure; it never repeats what
        # the caller submitted.
        err = InputFileError("/tmp/video.mp4")
        assert "/tmp/video.mp4" not in str(err)
        assert "Input file error" in str(err)

    def test_message_includes_reason(self):
        err = InputFileError("/tmp/video.mp4", "Permission denied")
        assert "Permission denied" in str(err)

    def test_a_huge_path_is_never_echoed(self):
        # F4 regression: a 100 KB invalid path must not amplify into a
        # ~200 KB error reply echoing the caller's own garbage back. The path
        # is not echoed at all, so there is nothing left to truncate.
        huge = "/tmp/" + "x" * 100_000 + ".mp4"
        err = InputFileError(huge)
        message = str(err)
        assert len(message) < 400
        assert huge not in message
        assert message.endswith("File not found (archivo no encontrado)")

    def test_to_dict_caps_oversized_messages(self):
        from mcp_video.errors import MCPVideoError

        err = MCPVideoError("boom: " + "y" * 10_000)
        d = err.to_dict()
        assert len(d["message"]) <= 2000
        assert "chars truncated" in d["message"]

    @pytest.mark.parametrize(
        "code,token",
        [
            ("output_exists", "overwrite=true (MCP) / --overwrite (CLI)"),
            ("unsafe_path", "a new output_path (MCP) / --output <new-media-path> (CLI)"),
        ],
    )
    def test_guardrail_errors_end_with_exact_retry_tokens(self, code, token):
        message = MCPVideoError("blocked", code=code).to_dict()["message"]
        assert message.endswith(token)


class TestCodecError:
    def test_message_does_not_include_the_codec(self):
        err = CodecError("vp9")
        assert "vp9" not in str(err)
        assert "Codec error" in str(err)

    def test_message_with_detail(self):
        err = CodecError("vp9", "not supported by encoder")
        # The detail is the diagnosis and stays; the submitted codec does not.
        assert "vp9" not in str(err)
        assert "not supported by encoder" in str(err)

    def test_auto_fix_true(self):
        err = CodecError("h265")
        d = err.to_dict()
        assert d["suggested_action"]["auto_fix"] is True
        # The guidance says what to do without repeating the submitted codec.
        assert "h265" not in d["suggested_action"]["description"]
        assert "H.264" in d["suggested_action"]["description"]


class TestProcessingError:
    def test_message_includes_returncode(self):
        err = ProcessingError("ffmpeg -i in.mp4 out.mp4", 1, "some error output")
        assert "exit code 1" in str(err)

    def test_the_child_diagnostic_is_not_published(self):
        # FFmpeg echoes the path the caller submitted, so the diagnostic
        # stays on the error object and out of the payload.
        stderr = "short error"
        err = ProcessingError("cmd", 1, stderr)
        assert stderr not in str(err)
        assert err.full_stderr == stderr


class TestParseFFmpegError:
    def test_no_such_file(self):
        err = parse_ffmpeg_error("Error: No such file or directory: /tmp/bad.mp4")
        assert isinstance(err, InputFileError)
        assert "File not found" in str(err)

    def test_invalid_data_found(self):
        err = parse_ffmpeg_error("Invalid data found when processing input")
        assert isinstance(err, InputFileError)
        assert "Not a valid video file" in str(err)

    def test_unsupported_codec(self):
        err = parse_ffmpeg_error("Decoder vp9 not found: unsupported codec")
        assert isinstance(err, CodecError)

    def test_error_while_decoding(self):
        err = parse_ffmpeg_error("Error while decoding video frame")
        assert isinstance(err, ProcessingError)

    def test_permission_denied(self):
        err = parse_ffmpeg_error("Permission denied: /tmp/output.mp4")
        assert isinstance(err, InputFileError)
        assert "Permission denied" in str(err)

    def test_no_space_left(self):
        err = parse_ffmpeg_error("No space left on device")
        assert isinstance(err, ResourceError)
        assert "disk_space" in err.code or "disk" in str(err).lower()

    def test_unknown_error(self):
        err = parse_ffmpeg_error("Some random ffmpeg error we don't recognize")
        assert isinstance(err, ProcessingError)


class TestStripFFmpegBanner:
    def test_strips_version_banner(self):
        stderr = (
            "ffmpeg version 6.0\n"
            "built with gcc 12\n"
            "libavutil 58.2.100 / 58.2.100\n"
            "Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'in.mp4':\n"
            "  Stream #0:0: Video: h264\n"
            "Error: something broke\n"
        )
        cleaned = _strip_ffmpeg_banner(stderr)
        assert "ffmpeg version" not in cleaned
        assert "libavutil" not in cleaned
        assert "Input #0" in cleaned
        assert "Error: something broke" in cleaned

    def test_preserves_permission_denied_in_banner(self):
        stderr = (
            "ffmpeg version 6.0\n"
            "built with gcc 12\n"
            "in.mp4: Permission denied\n"
            "Input #0, mov,mp4,m4a,3gp,3g2,mj2, from 'in.mp4':\n"
        )
        cleaned = _strip_ffmpeg_banner(stderr)
        assert "Permission denied" in cleaned
        assert "ffmpeg version" not in cleaned

    def test_falls_back_to_original_when_everything_stripped(self):
        stderr = "ffmpeg version 6.0\nbuilt with gcc 12\n"
        cleaned = _strip_ffmpeg_banner(stderr)
        assert cleaned == stderr


class TestSanitizeFFmpegNumber:
    def test_rejects_nan(self):
        from mcp_video.ffmpeg_helpers import _sanitize_ffmpeg_number

        with pytest.raises(MCPVideoError) as exc_info:
            _sanitize_ffmpeg_number(float("nan"), "factor")
        assert "finite" in str(exc_info.value).lower()

    def test_accepts_valid_number(self):
        from mcp_video.ffmpeg_helpers import _sanitize_ffmpeg_number

        result = _sanitize_ffmpeg_number(2.5, "factor")
        assert result == 2.5
