"""Tests for CLI common helpers."""

import json

import pytest

from mcp_video.cli.common import _auto_output, _parse_json_arg, output_json


class TestAutoOutput:
    def test_generates_suffixed_path(self):
        assert _auto_output("/tmp/video.mp4", "trimmed") == "/tmp/video_trimmed.mp4"
        assert _auto_output("video", "out") == "video_out"


class TestOutputJson:
    def test_prints_dict(self, capsys):
        output_json({"key": "value"})
        captured = capsys.readouterr()
        assert json.loads(captured.out) == {"key": "value"}


class TestParseJsonArg:
    def test_invalid_json_exits_text(self, capsys):
        with pytest.raises(SystemExit):
            _parse_json_arg("not json", arg_name="timeline")
        captured = capsys.readouterr()
        assert "Invalid JSON" in captured.err or "Invalid JSON" in captured.out

    @pytest.mark.parametrize(
        "raw", ["[" * 2000 + "]" * 2000, '"\ud800"', " " * 1_048_577], ids=["deep", "invalid-unicode", "oversize"]
    )
    def test_admission_errors_are_bounded_and_redacted(self, raw, capsys):
        with pytest.raises(SystemExit) as error:
            _parse_json_arg(raw, arg_name="timeline", json_mode=True)
        assert error.value.code == 1
        captured = capsys.readouterr()
        payload = json.loads(captured.out)
        assert payload["error"]["code"] == "invalid_json"
        assert len(captured.out) < 500
