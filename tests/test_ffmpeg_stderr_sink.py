"""Redirected diagnostics preserve runner behavior with bounded failure reads."""

import sys
import tempfile

import pytest

from kinocut.errors import ProcessingError
from kinocut.ffmpeg_helpers import _run_command
from kinocut.limits import FFMPEG_STDERR_DIAGNOSTIC_BYTES


def test_large_binary_failure_diagnostics_remain_on_disk_and_error_prefix_is_bounded():
    command = [
        sys.executable,
        "-c",
        "import sys; sys.stderr.buffer.write(b'\\xffdecode failure ' * 100000); sys.exit(9)",
    ]
    with tempfile.TemporaryFile() as diagnostics:
        with pytest.raises(ProcessingError) as failure:
            _run_command(command, timeout=10, stderr_sink=diagnostics)
        assert failure.value.returncode == 9
        # The child's words stay on the error object; the message names the exit code.
        assert "decode failure" not in str(failure.value)
        assert "\ufffd" in failure.value.full_stderr
        assert len(failure.value.full_stderr) <= FFMPEG_STDERR_DIAGNOSTIC_BYTES
        assert diagnostics.tell() == 0
        diagnostics.seek(0, 2)
        assert diagnostics.tell() > FFMPEG_STDERR_DIAGNOSTIC_BYTES


def test_redirected_success_retains_stdout_and_caller_can_check_diagnostics():
    command = [sys.executable, "-c", "import sys; print('result'); sys.stderr.write('diagnostic')"]
    with tempfile.TemporaryFile() as diagnostics:
        result = _run_command(command, timeout=10, stderr_sink=diagnostics)
        assert result.stdout == "result\n"
        assert result.stderr is None
        diagnostics.seek(0)
        assert diagnostics.read() == b"diagnostic"


def test_default_runner_still_captures_both_streams():
    result = _run_command(
        [
            sys.executable,
            "-c",
            "import sys; print('result'); sys.stderr.write('diagnostic')",
        ],
        timeout=10,
    )
    assert result.stdout == "result\n"
    assert result.stderr == "diagnostic"
