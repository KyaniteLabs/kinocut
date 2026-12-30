"""Regression tests for the 2.6.1 zero-quality-loss performance optimizations."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import pytest

from kinocut import engine_probe, engine_release_checkpoint, ffmpeg_helpers, ffprobe_json_cache, server_app
from kinocut.doctor import COMMAND_CHECKS, PACKAGE_CHECKS, run_diagnostics
from kinocut.errors import MCPVideoError
from kinocut.host_probes import HostProbes
from kinocut.output_policy import output_operation
from kinocut.tool_registry import SURFACE, configure_tool_surface, discovery_catalog, load_operation_tool


def test_discovery_catalog_syncs_once_and_respects_env_toggles(monkeypatch: pytest.MonkeyPatch) -> None:
    configure_tool_surface("core")
    calls = 0
    orig_sync = SURFACE._sync

    def _counting_sync() -> None:
        nonlocal calls
        calls += 1
        orig_sync()

    monkeypatch.setattr(SURFACE, "_sync", _counting_sync)
    monkeypatch.setattr(SURFACE, "_sync_signature", None)
    rows = discovery_catalog()
    assert len(rows) > 100
    assert calls == 1

    calls = 0
    assert len(discovery_catalog()) == len(rows)
    assert load_operation_tool("video_resize") is not None
    assert calls == 0

    monkeypatch.setenv("KINOCUT_COMPACT_SCHEMAS", "1")
    compact_tool = load_operation_tool("video_resize")
    assert calls == 1
    assert compact_tool.parameters is not None


def test_load_many_hides_partial_registrations_when_import_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    import kinocut.tool_registry as registry

    configure_tool_surface("core")
    fake_mod = "server_tools_partial_fail_test"
    fake_tool_name = "partial_fail_temp_tool"
    monkeypatch.setitem(registry.TOOL_NAMES_BY_MODULE, fake_mod, (fake_tool_name,))

    def _failing_import(module: str) -> Any:
        if module == fake_mod:
            server_app.mcp.add_tool(lambda: {"success": True}, name=fake_tool_name)
            raise RuntimeError("boom during module import")
        return registry.importlib.import_module(f"kinocut.{module}")

    monkeypatch.setattr(registry, "_import_tool_module", _failing_import)
    try:
        with pytest.raises(RuntimeError, match="boom during module import"):
            SURFACE.load_many((fake_mod,))
        assert fake_tool_name not in server_app.mcp._tool_manager._tools
        assert fake_tool_name in SURFACE.hidden
    finally:
        SURFACE.hidden.pop(fake_tool_name, None)
        server_app.mcp._tool_manager._tools.pop(fake_tool_name, None)
        SURFACE.catalog.pop(fake_tool_name, None)


def test_run_diagnostics_preserves_check_order_and_rescue_summary() -> None:
    probes = HostProbes(
        which=lambda name: f"/usr/bin/{name}" if name in {"ffmpeg", "ffprobe", "python3"} else None,
        version_runner=lambda cmd: (
            "ffmpeg version 7.1"
            if cmd[0].endswith("ffmpeg")
            else ("ffprobe version 7.1" if cmd[0].endswith("ffprobe") else "Python 3.12.0")
        ),
        find_spec=lambda name: object() if name in {"mcp", "pydantic", "rich", "kinocut"} else None,
        package_version=lambda name: "1.0.0",
    )
    report = run_diagnostics(probes=probes)
    names = [row["name"] for row in report["checks"]]
    expected_prefix = [
        "mcp-video",
        "mcp-server-import",
        *(row["name"] for row in COMMAND_CHECKS),
        "hyperframes",
        "@hyperframes/core",
        *(row[0] for row in PACKAGE_CHECKS),
    ]
    assert names[: len(expected_prefix)] == expected_prefix
    assert report["rescue"]["core_ready"] is True
    assert report["summary"]["required_ok"] is True


def test_get_video_duration_reuses_ffprobe_json_cache(sample_video: str, monkeypatch: pytest.MonkeyPatch) -> None:
    engine_probe.invalidate_probe_cache()
    ffmpeg_helpers._clear_ffprobe_json_cache()

    info = engine_probe.probe(sample_video)
    assert info.duration > 0

    from kinocut import process_tree

    def _forbid_spawn(self: Any, *args: Any, **kwargs: Any) -> Any:
        raise AssertionError("expected cache hit without spawning ffprobe")

    monkeypatch.setattr(process_tree.ProcessTree, "__init__", _forbid_spawn)
    dur = ffmpeg_helpers._get_video_duration(sample_video)
    assert dur == pytest.approx(info.duration, abs=0.01)


def test_ffprobe_json_cache_invalidates_same_size_and_skips_pass_fds_and_missing_duration(
    sample_video: str, tmp_path: Path
) -> None:
    import os

    ffmpeg_helpers._clear_ffprobe_json_cache()
    clip = tmp_path / "same_size.mp4"
    clip.write_bytes(Path(sample_video).read_bytes())

    first_key = ffmpeg_helpers._ffprobe_json_cache_key(str(clip), False)
    assert first_key is not None
    ffprobe_json_cache.cache_put(first_key, {"streams": []})
    # Missing format.duration falls through cleanly instead of returning None or crashing.
    assert ffmpeg_helpers._get_video_duration(str(clip)) > 0

    # pass_fds never reads or writes the cache.
    fd = os.open(clip, os.O_RDONLY)
    try:
        ffprobe_json_cache.cache_put(first_key, {"format": {"duration": "999.0"}, "streams": []})
        assert ffmpeg_helpers._get_video_duration(f"/dev/fd/{fd}", pass_fds=(fd,)) < 100.0
    finally:
        os.close(fd)

    # Replacing a file with same byte size changes inode/timestamps and invalidates the key.
    raw = clip.read_bytes()
    replacement = tmp_path / "same_size_new.mp4"
    replacement.write_bytes(raw)
    os.replace(replacement, clip)
    second_key = ffmpeg_helpers._ffprobe_json_cache_key(str(clip), False)
    assert second_key != first_key
    assert ffprobe_json_cache.cache_get(second_key) is None  # type: ignore[arg-type]


def test_release_checkpoint_runs_review_artifacts_with_contextvars(tmp_path: Path) -> None:
    barrier = threading.Barrier(2, timeout=2.0)
    seen_policy: dict[str, bool] = {}

    def _thumb(path: str, output_path: str) -> dict[str, str]:
        from kinocut.output_policy import _OVERWRITE

        seen_policy["thumb"] = bool(_OVERWRITE.get())
        barrier.wait()
        return {"frame_path": output_path}

    def _board(path: str, output_dir: str, frame_count: int) -> dict[str, Any]:
        from kinocut.output_policy import _OVERWRITE

        seen_policy["board"] = bool(_OVERWRITE.get())
        barrier.wait()
        return {"frames": [], "output_dir": output_dir, "frame_count": frame_count}

    with output_operation(True):
        result = engine_release_checkpoint.release_checkpoint(
            str(tmp_path / "in.mp4"),
            output_dir=str(tmp_path / "out"),
            assert_quality_fn=lambda *a, **kw: {"passed": True, "overall_score": 90.0},
            thumbnail_fn=_thumb,
            storyboard_fn=_board,
        )
    assert seen_policy == {"thumb": True, "board": True}
    assert result["review_required"] is True


def test_release_checkpoint_cleans_orphan_artifacts_on_partial_failure(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    review_dir = tmp_path / "out_partial"

    def _thumb(path: str, output_path: str) -> dict[str, str]:
        Path(output_path).write_bytes(b"thumb")
        return {"frame_path": output_path}

    def _board(path: str, output_dir: str, frame_count: int) -> dict[str, Any]:
        Path(output_dir).mkdir(parents=True, exist_ok=True)
        (Path(output_dir) / "frame.jpg").write_bytes(b"frame")
        raise RuntimeError("storyboard failed")

    with pytest.raises(RuntimeError, match="storyboard failed"):
        engine_release_checkpoint.release_checkpoint(
            str(tmp_path / "in.mp4"),
            output_dir=str(review_dir),
            assert_quality_fn=lambda *a, **kw: {"passed": True, "overall_score": 90.0},
            thumbnail_fn=_thumb,
            storyboard_fn=_board,
        )
    assert not review_dir.exists()

    def _thumb_fail(path: str, output_path: str) -> dict[str, str]:
        raise RuntimeError("thumb failed")

    with caplog.at_level("WARNING"), pytest.raises(RuntimeError, match="thumb failed"):
        engine_release_checkpoint.release_checkpoint(
            str(tmp_path / "in.mp4"),
            output_dir=str(review_dir),
            assert_quality_fn=lambda *a, **kw: {"passed": True, "overall_score": 90.0},
            thumbnail_fn=_thumb_fail,
            storyboard_fn=_board,
        )
    assert "storyboard also failed" in caplog.text


def test_contract_server_skips_numeric_validator_without_losing_extra_forbid() -> None:
    from pydantic import ValidationError

    configure_tool_surface("all")
    doc_tool = server_app.mcp._tool_manager.get_tool("video_doctor")
    assert doc_tool is not None
    with pytest.raises(ValidationError):
        doc_tool.fn_metadata.arg_model.model_validate({"bogus_extra": 1})

    import asyncio

    res = asyncio.run(server_app.mcp.call_tool("video_trim", {"input_path": "/tmp/x.mp4", "start": True}))
    assert res.is_error is True
    assert res.structured_content["error"]["code"] == "invalid_parameter"


def test_probe_many_deduplicates_orders_and_runs_concurrently(sample_video: str, tmp_path: Path) -> None:
    clip2 = tmp_path / "clip2.mp4"
    clip2.write_bytes(Path(sample_video).read_bytes())

    engine_probe.invalidate_probe_cache()
    ffmpeg_helpers._clear_ffprobe_json_cache()

    barrier = threading.Barrier(2, timeout=5.0)
    seen: list[str] = []
    seen_lock = threading.Lock()

    def _barrier_probe(path: str) -> Any:
        with seen_lock:
            seen.append(path)
        barrier.wait()
        return engine_probe.probe(path)

    ordered = [sample_video, str(clip2), sample_video]
    infos = engine_probe.probe_many(ordered, probe_fn=_barrier_probe)
    assert [i.path for i in infos] == ordered
    assert infos[0] is not infos[2]
    assert len(seen) == 2

    # First-by-order error wins even when the second clip fails first.
    first_ready = threading.Event()

    def _ordered_fail(path: str) -> Any:
        if path == sample_video:
            assert first_ready.wait(timeout=5.0)
            raise MCPVideoError("first-error", code="invalid_input")
        first_ready.set()
        raise MCPVideoError("second-error", code="invalid_input")

    with pytest.raises(MCPVideoError, match="first-error"):
        engine_probe.probe_many([sample_video, str(clip2)], probe_fn=_ordered_fail)
