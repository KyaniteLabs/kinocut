"""Side-effect-free capability discovery for the rescue pipeline."""

from __future__ import annotations


from mcp_video.host_probes import HostProbes
from mcp_video.rescue.capabilities import snapshot_capabilities


def test_snapshot_requires_both_ffmpeg_binaries():
    result = snapshot_capabilities(
        which=lambda name: "/bin/ffmpeg" if name == "ffmpeg" else None,
        find_spec=lambda name: None,
        probes=HostProbes(version_runner=lambda cmd: "ffmpeg version 7.0" if cmd[0] == "/bin/ffmpeg" else None),
    )

    assert result["ffmpeg"]["available"] is False
    assert result["ffmpeg"]["ffmpeg"] is True
    assert result["ffmpeg"]["ffprobe"] is False


def test_snapshot_reads_whisper_version_without_importing_it():
    requested: list[str] = []

    result = snapshot_capabilities(
        which=lambda name: None,
        find_spec=lambda name: object(),
        package_version=lambda name: requested.append(name) or "20250625",
    )

    assert requested == ["openai-whisper"]
    assert result["whisper"]["available"] is True
    assert result["whisper"]["version"] == "20250625"
