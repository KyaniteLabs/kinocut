"""Focused regression tests for v2.5.2 fixes."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from kinocut import __main__ as main_mod
from kinocut import engine_body_swap, engine_convert, engine_edit, engine_media_timeline, engine_merge, frame_slots
from kinocut.ai_engine import silence
from kinocut.aivideo.inspection import temporal_checks
from kinocut.errors import FFprobeNotFoundError, MCPVideoError, OperationCancelledError
from kinocut.review_card import final_export_path
from kinocut.te import cutfile
from tests.conftest import has_ffmpeg


def test_frame_stamps_parses_json_with_side_data_and_missing_ts(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = {
        "frames": [
            {"best_effort_timestamp": 0, "duration": 1000, "side_data_list": [{"side_data_type": "Display Matrix"}]},
            {"duration": 1000},
        ]
    }

    def fake_run(cmd: list[str], timeout: float = 0) -> subprocess.CompletedProcess[str]:
        assert "-of" in cmd and cmd[cmd.index("-of") + 1] == "json"
        assert timeout == frame_slots.FFPROBE_EXACT_TIMEOUT
        return subprocess.CompletedProcess(cmd, 0, stdout=json.dumps(payload), stderr="")

    monkeypatch.setattr(frame_slots, "_run_command", fake_run)
    assert frame_slots._frame_stamps("rotated.mp4", "%+#2") == [(0, 1000), (None, 1000)]


@pytest.mark.parametrize(
    "exc",
    [
        OperationCancelledError(),
        FFprobeNotFoundError(),
        MCPVideoError("boom", error_type="processing_error", code="process_ownership_unavailable"),
        MCPVideoError("boom", error_type="processing_error", code="process_cleanup_failed"),
    ],
)
def test_frame_slots_never_swallows_fatal_errors(monkeypatch: pytest.MonkeyPatch, exc: Exception) -> None:
    tb = (1, 1000)
    win = frame_slots._window(0, 2, 0, 25, 1, tb)
    monkeypatch.setattr(frame_slots, "_run_command", lambda *_a, **_k: (_ for _ in ()).throw(exc))
    with pytest.raises(type(exc)):
        frame_slots._video_time_base("clip.mp4")
    with pytest.raises(type(exc)):
        frame_slots._head_listing("clip.mp4")
    with pytest.raises(type(exc)):
        frame_slots._decoded_origin("clip.mp4", 4)
    with pytest.raises(type(exc)):
        frame_slots._window_listing("clip.mp4", win, 0, 25, tb, False)
    with pytest.raises(type(exc)):
        frame_slots._decoded_window("clip.mp4", [(None, "K__")], win.begin, True, win, 0, 25, tb)


@pytest.mark.parametrize(
    "exc",
    [
        OperationCancelledError(),
        FFprobeNotFoundError(),
        MCPVideoError("boom", error_type="processing_error", code="process_ownership_unavailable"),
        MCPVideoError("boom", error_type="processing_error", code="process_cleanup_failed"),
    ],
)
def test_engine_edit_decoders_never_swallow_fatal_errors(monkeypatch: pytest.MonkeyPatch, exc: Exception) -> None:
    monkeypatch.setattr(engine_edit, "_run_command", lambda *_a, **_k: (_ for _ in ()).throw(exc))
    with pytest.raises(type(exc)):
        engine_edit._decoded_video_duration("clip.mp4", 0.04)
    with pytest.raises(type(exc)):
        engine_edit._decoded_audio_duration("clip.mp4", 48000.0)


def test_window_listing_scales_origin_and_caches_decoded_clock_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    tb = (1, 1000)
    origin = 100  # raw ticks -> 100_000_000 scaled micros (0.1 s)
    win = frame_slots._window(0, 2, origin, 25, 1, tb)
    intervals: list[str] = []
    origin_calls = 0

    def fake_packets(_path: str, read_intervals: str, decode_clock: bool = False):
        intervals.append(read_intervals)
        return [(None, "K__")] + [(origin + i * 40, "___") for i in range(40)]

    def fake_decoded(*_a, **_k):
        return [(origin + i * 40, "__") for i in range(40)], True

    cached_origin: list[int] = []

    def clock_origin() -> int:
        nonlocal origin_calls
        if not cached_origin:
            origin_calls += 1
            cached_origin.append(origin)
        return cached_origin[0]

    monkeypatch.setattr(frame_slots, "_packet_times", fake_packets)
    monkeypatch.setattr(frame_slots, "_decoded_window", fake_decoded)
    frame_slots._window_listing("clip.avi", win, origin, 25, tb, True, clock_origin_fn=clock_origin)
    frame_slots._window_listing("clip.avi", win, origin, 25, tb, True, clock_origin_fn=clock_origin)
    assert intervals[0].startswith("%+#"), f"seek <= origin_scaled must read from start, got {intervals[0]}"
    assert origin_calls == 1


def test_decoded_window_passes_scaled_origin_to_interval(monkeypatch: pytest.MonkeyPatch) -> None:
    tb = (1, 1000)
    origin = 500
    win = frame_slots._window(0, 2, origin, 25, 1, tb)
    seen: list[str] = []

    def fake_stamps(_path: str, read_intervals: str):
        seen.append(read_intervals)
        return [(origin, 40)]

    monkeypatch.setattr(frame_slots, "_frame_stamps", fake_stamps)
    frame_slots._decoded_window("clip.mpg", [(origin, "K__")], win.begin, True, win, origin, 25, tb)
    assert seen and seen[0].startswith("%+#"), f"expected from-start interval, got {seen}"


@pytest.mark.skipif(not has_ffmpeg(), reason="ffmpeg not available")
def test_frame_cut_coarse_timebase_avi_upsampling(tmp_path: Path) -> None:
    for fps_in, fps_out, keep in [(24, 60, [[0, 1]]), (10, 30, [[0, 4]])]:
        src = tmp_path / f"in_{fps_in}.avi"
        out = tmp_path / f"out_{fps_in}_{fps_out}.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                f"testsrc2=s=64x64:r={fps_in}:d=1",
                "-c:v",
                "ffv1",
                str(src),
            ],
            check=True,
        )
        res = engine_edit.frame_cut(str(src), keep, fps_out, 1, output_path=str(out))
        assert res.success and out.is_file()


def test_restamp_clock_reduces_fps_fraction_by_gcd() -> None:
    c1 = engine_edit._restamp_clock(10, 30000, 1000, (1, 30))
    c2 = engine_edit._restamp_clock(10, 30, 1, (1, 30))
    assert c1 == c2


@pytest.mark.parametrize("time_base", [(1, 1000), (1, 90000), (1001, 30000)])
@pytest.mark.parametrize(("fps_num", "fps_den", "keep"), [(24, 1, [(0, 1)]), (30, 1, [(0, 4)]), (25, 1, [(2, 7)])])
def test_frame_cut_video_filter_end_strictly_exceeds_last_kept_slot(
    time_base: tuple[int, int], fps_num: int, fps_den: int, keep: list[tuple[int, int]]
) -> None:
    import re

    graph = engine_edit._frame_cut_video_filter(keep, fps_num, fps_den, time_base)
    match = re.search(r"trim=end=(\d+\.\d+)", graph)
    assert match is not None, graph
    end_micros = int(match.group(1).replace(".", ""))
    tb_num, tb_den = time_base
    # Last kept frame slot k = keep[-1][1] - 1 sits at k * fps_den / fps_num seconds;
    # rounding down to the source time base must still be strictly below end_micros,
    # and the half-slot upper edge must be <= end_micros.
    half_slot_micros = ((2 * keep[-1][1] - 1) * fps_den * 1_000_000) / (2 * fps_num)
    end_tick = (end_micros * tb_den) // (tb_num * 1_000_000)
    assert end_tick * tb_num * 1_000_000 / tb_den >= half_slot_micros - 1e-6


def test_assert_frame_cut_output_handles_na_frames_and_rejects_extra_frame(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        engine_edit,
        "_run_ffprobe_json",
        lambda *_a, **_k: {"streams": [{"codec_type": "video", "nb_read_frames": "N/A", "duration": "0.1"}]},
    )
    with pytest.raises(MCPVideoError) as exc:
        engine_edit._assert_frame_cut_output(
            "out.mp4",
            "in.mp4",
            [(0, 4)],
            fps_num=25,
            fps_den=1,
            has_audio=False,
            measured=engine_edit._FrameSlots(4, None),
        )
    assert exc.value.code == "frame_cut_output_mismatch"

    monkeypatch.setattr(
        engine_edit,
        "_run_ffprobe_json",
        lambda *_a, **_k: {"streams": [{"codec_type": "video", "nb_read_frames": "4", "duration": "0.16"}]},
    )
    with pytest.raises(MCPVideoError) as exc2:
        engine_edit._assert_frame_cut_output(
            "out.mp4",
            "in.mp4",
            [(0, 4)],
            fps_num=25,
            fps_den=1,
            has_audio=False,
            measured=engine_edit._FrameSlots(3, None),
        )
    assert exc2.value.code == "frame_cut_output_mismatch"


def test_merge_stream_float_rejects_nonfinite_and_restamp_includes_gap_repair() -> None:
    assert engine_merge._stream_float("nan") is None
    assert engine_merge._stream_float("inf") is None
    assert engine_merge._stream_float(float("-inf")) is None
    assert engine_merge._stream_float("1.5") == 1.5
    assert engine_merge._GAP_REPAIR.startswith("aresample=async=1")


def test_picture_extent_falls_back_to_container_on_invalid_media_duration(monkeypatch: pytest.MonkeyPatch) -> None:
    meta = {
        "format": {"duration": "2.5", "format_name": "avi"},
        "streams": [{"codec_type": "video", "start_time": "0.25", "avg_frame_rate": "25/1", "r_frame_rate": "25/1"}],
    }
    monkeypatch.setattr(
        engine_media_timeline,
        "_packet_extent",
        lambda *_a, **_k: (_ for _ in ()).throw(
            MCPVideoError("bad", error_type="validation_error", code="invalid_media_duration")
        ),
    )
    assert engine_media_timeline._picture_extent("clip.avi", meta) == (0.25, 2.5)


def test_silence_parses_negative_timestamps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    vid = tmp_path / "in.mp4"
    vid.write_bytes(b"0")
    log = "[silencedetect @ 0x1] silence_start: -0.05\n[silencedetect @ 0x1] silence_end: 0.25 | silence_duration: 0.30"
    monkeypatch.setattr(
        silence, "_run_command", lambda cmd, timeout=0: subprocess.CompletedProcess(cmd, 0, stdout="", stderr=log)
    )
    assert silence._detect_silence_regions(str(vid), -30.0, 0.2) == [(-0.05, 0.25)]


def test_temporal_checks_corrupt_frame_not_shadowed_by_component_prefix() -> None:
    line = "[h264 @ 0x1234] [corrupt @ 0x5678] corrupt decoded frame"
    assert temporal_checks._decoder_diagnostic_message(line) == "corrupt decoded frame"


def test_pcm_ops_rejects_clamped_float_overlay() -> None:
    from array import array

    from kinocut_sound.mix.pcm_ops import _overlay

    canvas = array("h", [0, 0, 0, 0])
    clip = array("d", [1.0, 1.0, 1.0, 1.0])
    with pytest.raises(TypeError, match="integer samples"):
        _overlay(canvas, clip, 0)


def test_final_export_path_avoids_double_final() -> None:
    assert final_export_path("/tmp/clip.mp4") == "/tmp/clip-final.mp4"
    assert final_export_path("/tmp/clip-final.mp4") == "/tmp/clip-final-export.mp4"


def test_convert_result_populates_fps_and_codec(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    out = tmp_path / "out.mp4"
    out.write_bytes(b"data")
    monkeypatch.setattr(
        engine_convert,
        "probe",
        lambda _p: SimpleNamespace(duration=1.0, resolution="64x64", fps=24.0, codec="h264"),
    )
    monkeypatch.setattr(engine_convert, "_generate_thumbnail_base64", lambda _p: None)
    res = engine_convert._convert_result(str(out), "mp4")
    assert res.fps == 24.0 and res.codec == "h264"


def test_body_swap_probe_pass_fds_and_error_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert engine_body_swap._probe_pass_fds("/tmp/video.mp4", (5,)) == ()
    assert engine_body_swap._probe_pass_fds("/dev/fd/5", (5,)) == (5,)
    assert engine_body_swap._probe_pass_fds("/proc/self/fd/5", (5,)) == (5,)
    out = tmp_path / "out.mp4"
    real_tmpdir = engine_body_swap.tempfile.TemporaryDirectory

    class FailingCleanupDir:
        def __init__(self, *args, **kwargs):
            self._inner = real_tmpdir(*args, **kwargs)

        def __enter__(self):
            return self._inner.__enter__()

        def __exit__(self, *args):
            self._inner.__exit__(*args)
            raise OSError("cleanup boom")

    monkeypatch.setattr(
        engine_body_swap,
        "copy_verified_snapshot",
        lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("primary render failure")),
    )
    monkeypatch.setattr(engine_body_swap.tempfile, "TemporaryDirectory", FailingCleanupDir)
    with pytest.raises(RuntimeError, match="primary render failure"):
        engine_body_swap._guarded_render("a", "b", str(out), None, None, (), (object(), object()))  # type: ignore[arg-type]


def test_mcp_mode_distinguishes_installed_old_mcp(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    import importlib.metadata
    import importlib.util

    def fail_import():
        err = ModuleNotFoundError("No module named 'mcp.server.lowlevel'")
        err.name = "mcp.server.lowlevel"
        raise err

    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object() if name == "mcp" else None)
    monkeypatch.setattr(importlib.metadata, "version", lambda name: "1.9.0" if name == "mcp" else "0")
    with pytest.raises(SystemExit) as exc:
        main_mod._run_mcp_mode(fail_import)
    assert exc.value.code == 1
    out = capsys.readouterr().err
    assert "mcp>=2.3,<3" in out and "1.9.0" in out


def test_cutfile_to_yaml_missing_dependency(monkeypatch: pytest.MonkeyPatch) -> None:
    import builtins

    real_import = builtins.__import__

    def no_yaml(name, *args, **kwargs):
        if name == "yaml":
            raise ImportError("no yaml")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_yaml)
    with pytest.raises(MCPVideoError) as exc:
        cutfile.Cutfile(name="demo").to_yaml()
    assert exc.value.code == "missing_dependency"


def test_advanced_mask_missing_pillow_raises_typed_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import builtins

    from kinocut import engine_advanced_mask

    real_import = builtins.__import__

    def no_pil(name, *args, **kwargs):
        if name == "PIL" or name.startswith("PIL."):
            raise ImportError("no pillow")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", no_pil)
    with pytest.raises(MCPVideoError) as exc:
        engine_advanced_mask._generate_shape_mask(16, 16, "circle", str(tmp_path / "mask.png"), 0)
    assert exc.value.code == "missing_dependency"


def test_server_result_text_preserves_annotations_and_meta() -> None:
    import asyncio

    from kinocut import server_app

    ctx = SimpleNamespace(method="tools/call")
    raw = {
        "structuredContent": {"ok": True},
        "content": [
            {
                "type": "text",
                "text": '{"ok":true}',
                "annotations": {"audience": ["user"]},
                "_meta": {"trace": "abc"},
            }
        ],
    }

    async def call_next(_ctx):
        return raw

    out = asyncio.run(server_app._ResultText()(ctx, call_next))
    first = out["content"][0]
    assert first["annotations"] == {"audience": ["user"]}
    assert first["_meta"] == {"trace": "abc"}
    assert "\n" in first["text"]


def test_native_messaging_theme_calls_refresh_live_theme(monkeypatch: pytest.MonkeyPatch) -> None:
    from kinocut import native_messaging, omarchy_native

    called: list[str] = []
    monkeypatch.setattr(
        native_messaging,
        "save_theme_config",
        lambda **_k: {
            "system": "ecn2-bath",
            "polarity": "dark",
            "solid": False,
            "presence": 0.5,
            "halation": 0.5,
        },
    )
    monkeypatch.setattr(omarchy_native, "refresh_live_theme", lambda: called.append("refresh"))
    native_messaging._handle_theme({"op": "set", "system": "ecn2-bath"})
    assert called == ["refresh"]


def test_omarchy_ownership_handles_resolve_runtime_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from kinocut import omarchy_ownership as own

    monkeypatch.setattr(Path, "resolve", lambda _self, *_a, **_k: (_ for _ in ()).throw(RuntimeError("Symlink loop")))
    assert own.resolves_inside_home(tmp_path / "a", tmp_path) is False
    reason = own.escape_reason(tmp_path / "a", tmp_path)
    assert reason is not None and "cannot be resolved" in reason


def test_video_init_project_survives_mcp_video_submodule_alias_import(tmp_path: Path) -> None:
    import mcp_video.te.init_project  # noqa: F401
    from kinocut import server_tools_intent

    res = server_tools_intent.video_init_project(str(tmp_path / "proj"), name="demo", with_cutfile=True)
    assert res["success"] is True
