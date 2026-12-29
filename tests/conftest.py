"""Shared test fixtures for Kinocut (formerly mcp-video) tests."""

import os
import shutil
import subprocess
import hashlib
from datetime import UTC, datetime

import pytest

from tests.rescue_fixtures import make_rescue_fixture
from kinocut.rescue.models import (
    RescueEstimate,
    RescuePlan,
    SourceIdentity,
    canonical_payload,
)


def has_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None


@pytest.fixture
def overwrite_consent():
    """Explicit consent for tests of replacement transactions after admission."""
    from kinocut.output_policy import output_operation

    with output_operation(overwrite=True):
        yield


@pytest.fixture(autouse=True, scope="session")
def _isolated_output_ledger(tmp_path_factory):
    """Keep the cleanup ownership ledger and user data dir out of the real home during tests."""
    previous_state = os.environ.get("KINOCUT_STATE_DIR")
    previous_data = os.environ.get("KINOCUT_DATA_DIR")
    os.environ["KINOCUT_STATE_DIR"] = str(tmp_path_factory.mktemp("kinocut-state"))
    os.environ["KINOCUT_DATA_DIR"] = str(tmp_path_factory.mktemp("kinocut-data"))
    yield
    if previous_state is None:
        os.environ.pop("KINOCUT_STATE_DIR", None)
    else:
        os.environ["KINOCUT_STATE_DIR"] = previous_state
    if previous_data is None:
        os.environ.pop("KINOCUT_DATA_DIR", None)
    else:
        os.environ["KINOCUT_DATA_DIR"] = previous_data


@pytest.fixture(autouse=True, scope="session")
def _full_mcp_surface():
    """Register the full MCP catalog for this worker's in-process tests.

    The default 20-tool diet is still exercised by subprocess spawn tests
    (``KINOCUT_TOOLS`` unset). In-process tests that call ``mcp.call_tool``
    or ``mcp.list_tools`` on the imported server need the full catalog so
    hidden tools (sound, mix, inspection, ...) remain callable. Hidden
    tools are stashed, not deleted, so this session-scoped configure is
    reversible if a later test reconfigures.
    """
    import kinocut.server  # noqa: F401 — import-time default configure first

    from kinocut.tool_registry import configure_tool_surface

    configure_tool_surface("all")
    yield


def has_ffprobe() -> bool:
    return shutil.which("ffprobe") is not None


def has_node() -> bool:
    """Check if Node.js is available on PATH."""
    return shutil.which("node") is not None


def has_npx() -> bool:
    """Check if npx is available on PATH."""
    return shutil.which("npx") is not None


@pytest.fixture
def rescue_fixture(tmp_path) -> str:
    """Create the canonical deterministic rescue E2E source."""
    if not has_ffmpeg():
        pytest.skip("FFmpeg not installed")
    return str(make_rescue_fixture(tmp_path))


@pytest.fixture
def rescue_plan() -> RescuePlan:
    """Return a minimal, hashed rescue v1 plan for additive contract tests."""
    plan = RescuePlan(
        workspace_root=".",
        output_root="rescue-output",
        source=SourceIdentity(
            path="source.mp4",
            sha256="sha256:" + "1" * 64,
            size_bytes=1,
            streams=[],
        ),
        estimate=RescueEstimate(seconds=0.0, hardware={}, confidence="high"),
        capabilities={"local_only": True},
        created_at=datetime.now(UTC),
        observed_planning_seconds=0.0,
    )
    digest = "sha256:" + hashlib.sha256(canonical_payload(plan)).hexdigest()
    return plan.model_copy(update={"plan_sha256": digest})


def _shared_media_dir(tmp_path_factory):
    """Share read-only session media across xdist workers instead of encoding per worker."""
    base = tmp_path_factory.getbasetemp()
    root = base.parent if os.environ.get("PYTEST_XDIST_WORKER") else base
    shared = root / "kinocut_shared_fixtures"
    shared.mkdir(parents=True, exist_ok=True)
    return shared


def _build_shared_media(tmp_path_factory, filename: str, cmd: list[str], timeout: int = 30) -> str:
    """Encode a shared session fixture atomically once per pytest run.

    FFmpeg being absent is a skip (each fixture checks first). FFmpeg being present and
    failing to encode is a failure: skipping there would blank the real-media suite the
    day a codec or flag disappears from a build.
    """
    target = _shared_media_dir(tmp_path_factory) / filename
    if target.is_file() and target.stat().st_size > 0:
        return str(target)
    from kinocut.projectstore._filelock import lock_exclusive, unlock

    lock_path = target.with_name(f".{filename}.lock")
    with lock_path.open("a+b") as lock_handle:
        lock_exclusive(lock_handle)
        try:
            if target.is_file() and target.stat().st_size > 0:
                return str(target)
            tmp_target = target.with_name(f".{filename}.{os.getpid()}.tmp{target.suffix}")
            try:
                built = subprocess.run([*cmd, str(tmp_target)], capture_output=True, timeout=timeout)
                if built.returncode != 0:
                    reason = built.stderr.decode(errors="replace").strip()[-400:]
                    pytest.fail(f"FFmpeg is installed but could not generate the shared fixture {filename}: {reason}")
                if tmp_target.is_file() and tmp_target.stat().st_size > 0:
                    os.replace(tmp_target, target)
            finally:
                if tmp_target.exists():
                    tmp_target.unlink(missing_ok=True)
        finally:
            unlock(lock_handle)
    if not target.is_file():
        pytest.fail(f"FFmpeg reported success but produced no shared fixture {filename}")
    return str(target)


@pytest.fixture(scope="session")
def _sample_video_source(tmp_path_factory) -> str:
    """Create a 3-second test video with a color bar pattern."""
    if not has_ffmpeg():
        pytest.skip("FFmpeg not installed")
    return _build_shared_media(
        tmp_path_factory,
        "test_video.mp4",
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "smptehdbars=size=640x480:duration=3:rate=30",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=3",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "23",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-shortest",
        ],
    )


@pytest.fixture
def sample_video(_sample_video_source, tmp_path) -> str:
    """Isolate edits and derived filenames while reusing the encoded fixture."""
    target = tmp_path / "test_video.mp4"
    shutil.copyfile(_sample_video_source, target)
    return str(target)


@pytest.fixture(scope="session")
def _sample_audio_source(tmp_path_factory) -> str:
    """Create a 5-second test audio file."""
    if not has_ffmpeg():
        pytest.skip("FFmpeg not installed")
    return _build_shared_media(
        tmp_path_factory,
        "test_audio.mp3",
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=880:duration=5",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "192k",
        ],
    )


@pytest.fixture(scope="session")
def _sample_audio_wav_source(tmp_path_factory) -> str:
    """Create a 5-second audio-only WAV file (no video stream).

    Regression fixture for issue #7: a valid audio-only input must not be
    probed as if it were a video, which previously raised a misleading
    "No video stream found" guardrail warning.
    """
    if not has_ffmpeg():
        pytest.skip("FFmpeg not installed")
    return _build_shared_media(
        tmp_path_factory,
        "test_audio.wav",
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=880:duration=5",
            "-c:a",
            "pcm_s16le",
        ],
    )


@pytest.fixture(scope="session")
def _sample_srt_source(tmp_path_factory) -> str:
    """Create a sample SRT subtitle file."""
    srt_dir = tmp_path_factory.mktemp("subs")
    srt_path = srt_dir / "test.srt"
    srt_path.write_text(
        "1\n00:00:00,000 --> 00:00:02,000\nHello World\n\n2\n00:00:02,000 --> 00:00:04,000\nThis is a test\n"
    )
    return str(srt_path)


@pytest.fixture(scope="session")
def _sample_vtt_source(tmp_path_factory) -> str:
    """Create a sample WebVTT subtitle file."""
    vtt_dir = tmp_path_factory.mktemp("subs")
    vtt_path = vtt_dir / "test.vtt"
    vtt_path.write_text(
        "WEBVTT\n\n00:00:00.000 --> 00:00:02.000\nHello World\n\n00:00:02.000 --> 00:00:04.000\nThis is a test\n"
    )
    return str(vtt_path)


@pytest.fixture(scope="session")
def _sample_watermark_png_source(tmp_path_factory) -> str:
    """Create a PNG image with transparency for watermark tests."""
    if not has_ffmpeg():
        pytest.skip("FFmpeg not installed")
    return _build_shared_media(
        tmp_path_factory,
        "watermark.png",
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=red@0.5:s=100x100:d=0.1",
            "-frames:v",
            "1",
        ],
        timeout=15,
    )


@pytest.fixture(scope="session")
def _sample_video_webm_source(tmp_path_factory) -> str:
    """Create a 2-second test video in WebM format."""
    if not has_ffmpeg():
        pytest.skip("FFmpeg not installed")
    return _build_shared_media(
        tmp_path_factory,
        "test_video.webm",
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "smptehdbars=size=640x480:duration=2:rate=30",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=2",
            "-c:v",
            "libvpx-vp9",
            "-crf",
            "35",
            "-c:a",
            "libopus",
            "-shortest",
        ],
    )


@pytest.fixture(scope="session")
def _sample_video_no_audio_source(tmp_path_factory) -> str:
    """Create a 2-second test video without audio track."""
    if not has_ffmpeg():
        pytest.skip("FFmpeg not installed")
    return _build_shared_media(
        tmp_path_factory,
        "test_video_no_audio.mp4",
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "smptehdbars=size=640x480:duration=2:rate=30",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "23",
            "-an",
        ],
    )


@pytest.fixture(scope="session")
def _sample_video_2_source(tmp_path_factory) -> str:
    """Create a 3-second test video with different resolution for compositing tests."""
    if not has_ffmpeg():
        pytest.skip("FFmpeg not installed")
    return _build_shared_media(
        tmp_path_factory,
        "test_video_2.mp4",
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=blue:size=320x240:duration=3:rate=30",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=880:duration=3",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-crf",
            "23",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            "-shortest",
        ],
    )


@pytest.fixture
def sample_audio(_sample_audio_source, tmp_path) -> str:
    target = tmp_path / os.path.basename(_sample_audio_source)
    shutil.copyfile(_sample_audio_source, target)
    return str(target)


@pytest.fixture
def sample_audio_wav(_sample_audio_wav_source, tmp_path) -> str:
    target = tmp_path / os.path.basename(_sample_audio_wav_source)
    shutil.copyfile(_sample_audio_wav_source, target)
    return str(target)


@pytest.fixture
def sample_srt(_sample_srt_source, tmp_path) -> str:
    target = tmp_path / os.path.basename(_sample_srt_source)
    shutil.copyfile(_sample_srt_source, target)
    return str(target)


@pytest.fixture
def sample_vtt(_sample_vtt_source, tmp_path) -> str:
    target = tmp_path / os.path.basename(_sample_vtt_source)
    shutil.copyfile(_sample_vtt_source, target)
    return str(target)


@pytest.fixture
def sample_watermark_png(_sample_watermark_png_source, tmp_path) -> str:
    target = tmp_path / os.path.basename(_sample_watermark_png_source)
    shutil.copyfile(_sample_watermark_png_source, target)
    return str(target)


@pytest.fixture
def sample_video_webm(_sample_video_webm_source, tmp_path) -> str:
    target = tmp_path / os.path.basename(_sample_video_webm_source)
    shutil.copyfile(_sample_video_webm_source, target)
    return str(target)


@pytest.fixture
def sample_video_no_audio(_sample_video_no_audio_source, tmp_path) -> str:
    target = tmp_path / os.path.basename(_sample_video_no_audio_source)
    shutil.copyfile(_sample_video_no_audio_source, target)
    return str(target)


@pytest.fixture
def sample_video_2(_sample_video_2_source, tmp_path) -> str:
    target = tmp_path / os.path.basename(_sample_video_2_source)
    shutil.copyfile(_sample_video_2_source, target)
    return str(target)


@pytest.fixture
def sample_hyperframes_project(tmp_path):
    """Create a minimal Hyperframes project directory with required files.

    This creates a temp directory containing:
      - index.html (entry point with data-composition-id)
      - package.json (optional, for validation)

    Returns the project directory as a string.
    """
    project_dir = tmp_path / "hyperframes-project"
    project_dir.mkdir()

    # index.html — Hyperframes entry point
    (project_dir / "index.html").write_text(
        "<!DOCTYPE html>\n"
        "<html>\n"
        "  <head><title>Test</title></head>\n"
        "  <body>\n"
        '    <div data-composition-id="test-comp"></div>\n'
        "  </body>\n"
        "</html>\n"
    )

    # package.json (optional but useful for validation)
    (project_dir / "package.json").write_text('{"name": "test-hyperframes-project", "version": "1.0.0"}')

    return str(project_dir)


# Files whose tests assert sub-second process deadlines, cancellation phases or
# wall-clock windows around child start-up (including spawned stdio MCP servers). They are correct on an idle host but flake when sharing
# CPU with parallel media work, so `scripts/run_full_suite.py` runs them serially
# after the parallel phase instead of loosening their deadlines.
PROCESS_TIMING_FILES = frozenset(
    {
        "test_bounded_process.py",
        "test_process_guardian.py",
        "test_process_windows.py",
        "test_projectstore_render_cancel.py",
        "test_projectstore_render_stop_identity.py",
        "test_sound_asr_cancellation.py",
        "test_sound_master_cancellation.py",
        "test_sound_meter_process.py",
        "test_sound_rate_conversion_cancellation.py",
        "test_sound_worker_cancel_phases.py",
        "test_sound_worker_cancellation.py",
        "test_subprocess_stdin_contract.py",
    }
)


def pytest_collection_modifyitems(config, items):
    for item in items:
        if item.path.name in PROCESS_TIMING_FILES:
            item.add_marker(pytest.mark.process_timing)
