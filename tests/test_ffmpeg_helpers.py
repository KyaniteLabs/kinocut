"""Tests for shared FFmpeg helper contracts."""

import os
import subprocess

import pytest


def test_validate_input_path_rejects_null_bytes():
    from mcp_video.errors import InputFileError
    from mcp_video.ffmpeg_helpers import _validate_input_path

    try:
        _validate_input_path("/tmp/video\x00.mp4")
        raise AssertionError("Expected InputFileError")
    except InputFileError as e:
        assert "null bytes" in str(e).lower()


def test_validate_input_path_rejects_nonexistent_file():
    from mcp_video.errors import InputFileError
    from mcp_video.ffmpeg_helpers import _validate_input_path

    try:
        _validate_input_path("/nonexistent/path/video.mp4")
        raise AssertionError("Expected InputFileError")
    except InputFileError:
        pass


def test_validate_output_path_rejects_null_bytes():
    from mcp_video.errors import MCPVideoError
    from mcp_video.ffmpeg_helpers import _validate_output_path

    try:
        _validate_output_path("/tmp/video\x00.mp4")
        raise AssertionError("Expected MCPVideoError")
    except MCPVideoError as e:
        assert "null bytes" in str(e).lower()


def test_validate_output_path_rejects_parent_relative_paths():
    from mcp_video.errors import MCPVideoError
    from mcp_video.ffmpeg_helpers import _validate_output_path

    try:
        _validate_output_path("../clips/output.mp4")
        raise AssertionError("Expected MCPVideoError")
    except MCPVideoError as e:
        assert "traversal" in str(e).lower()


def test_validate_output_path_accepts_safe_paths(tmp_path, monkeypatch):
    from mcp_video.ffmpeg_helpers import _validate_output_path

    monkeypatch.chdir(tmp_path)
    assert _validate_output_path("output.mp4") == "output.mp4"
    assert _validate_output_path("/tmp/output.mp4") == "/tmp/output.mp4"
    assert _validate_output_path("foo/bar/baz.mp4") == "foo/bar/baz.mp4"


def test_subprocess_helpers_never_let_ffmpeg_inherit_stdin(monkeypatch):
    """FFmpeg reads stdin for interactive keys; under an MCP stdio server stdin is the protocol channel."""
    from mcp_video import ffmpeg_helpers
    from mcp_video.errors import ProcessingError

    stdins = []

    class FakePopen:
        def __init__(self, cmd, **kwargs):
            stdins.append(kwargs.get("stdin"))
            raise OSError("stop after capturing the arguments")

    monkeypatch.setattr(ffmpeg_helpers.subprocess, "Popen", FakePopen)
    with pytest.raises(ProcessingError, match="Command backend could not start"):
        ffmpeg_helpers._run_command(["ffprobe", "-version"])
    with pytest.raises(ProcessingError, match="Command backend could not start"):
        ffmpeg_helpers._run_ffmpeg(["-version"])
    with pytest.raises(ProcessingError, match="Command backend could not start"):
        ffmpeg_helpers._run_ffmpeg_bytes(["-i", "in.mp4", "-f", "image2pipe", "pipe:1"])
    with pytest.raises(ProcessingError, match="Command backend could not start"):
        ffmpeg_helpers._run_ffmpeg_with_progress(["-i", "in.mp4", "out.mp4"], 1.0, lambda _: None)

    assert stdins == [subprocess.DEVNULL] * 4


def test_validate_output_path_rejects_system_prefixes():
    from mcp_video.errors import MCPVideoError
    from mcp_video.ffmpeg_helpers import _validate_output_path

    try:
        _validate_output_path("/etc/mcp-video-output.mp4")
        raise AssertionError("Expected MCPVideoError")
    except MCPVideoError as e:
        assert e.code == "unsafe_path"


def test_validate_output_path_rejects_sensitive_home_dotfiles(monkeypatch, tmp_path):
    from mcp_video.errors import MCPVideoError
    from mcp_video.ffmpeg_helpers import _validate_output_path

    monkeypatch.setenv("HOME", str(tmp_path))
    ssh_config = tmp_path / ".ssh" / "config"
    ssh_config.parent.mkdir()
    ssh_config.write_text("Host *\n")

    try:
        _validate_output_path(str(ssh_config))
        raise AssertionError("Expected MCPVideoError")
    except MCPVideoError as e:
        assert e.code == "unsafe_path"


def test_validate_output_path_rejects_symlink_targets(tmp_path):
    from mcp_video.errors import MCPVideoError
    from mcp_video.ffmpeg_helpers import _validate_output_path

    target = tmp_path / "target.mp4"
    target.write_text("not media")
    link = tmp_path / "link.mp4"
    link.symlink_to(target)

    try:
        _validate_output_path(str(link))
        raise AssertionError("Expected MCPVideoError")
    except MCPVideoError as e:
        assert e.code == "unsafe_path"


def test_validate_output_path_rejects_existing_non_media_file(tmp_path):
    from mcp_video.errors import MCPVideoError
    from mcp_video.ffmpeg_helpers import _validate_output_path

    existing = tmp_path / "notes.py"
    existing.write_text("print('do not overwrite')\n")

    try:
        _validate_output_path(str(existing))
        raise AssertionError("Expected MCPVideoError")
    except MCPVideoError as e:
        assert e.code == "unsafe_path"


def test_atomic_output_writes_temp_then_renames_atomically(tmp_path):
    from mcp_video.ffmpeg_helpers import _atomic_output

    final = tmp_path / "out.mp4"
    with _atomic_output(str(final)) as tmp:
        # The yielded path is a private temp file inside the same directory.
        assert tmp != str(final)
        assert os.path.dirname(tmp) == str(tmp_path)
        assert os.path.basename(tmp).startswith(".kinocut_tmp_")
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("payload")

    # After the block: temp is gone, final has the payload.
    assert final.read_text(encoding="utf-8") == "payload"
    assert not any(p.name.startswith(".kinocut_tmp_") for p in tmp_path.iterdir())


def test_atomic_output_cleans_up_temp_on_writer_failure(tmp_path):
    from mcp_video.ffmpeg_helpers import _atomic_output

    final = tmp_path / "out.mp4"
    with pytest.raises(RuntimeError), _atomic_output(str(final)) as tmp:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("partial")
        raise RuntimeError("simulated FFmpeg failure")

    # Neither the final file nor a leftover temp should remain.
    assert not final.exists()
    assert not any(p.name.startswith(".kinocut_tmp_") for p in tmp_path.iterdir())


def test_atomic_output_rejects_symlink_swapped_temp(tmp_path):
    """H4 TOCTOU: a temp-path symlink swap between write and rename is caught."""
    from mcp_video.errors import MCPVideoError
    from mcp_video.ffmpeg_helpers import _atomic_output

    final = tmp_path / "out.mp4"
    secret = tmp_path / "secret.mp4"
    secret.write_text("do not overwrite", encoding="utf-8")

    with pytest.raises(MCPVideoError, match="symlink"), _atomic_output(str(final)) as tmp:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("payload")
        # Attacker swaps the temp path for a symlink before the rename.
        os.remove(tmp)
        os.symlink(secret, tmp)

    # The symlink target was never written through; nothing was published.
    assert secret.read_text(encoding="utf-8") == "do not overwrite"
    assert not final.exists()
    # Cleanup must not remove a replacement inode installed by another actor.
    assert os.path.islink(tmp)
