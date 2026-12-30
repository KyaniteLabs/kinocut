"""Regression tests for the 2.6.1 zero-quality-loss performance optimizations."""

from __future__ import annotations

import threading
import time
from pathlib import Path
from typing import Any

import pytest

from kinocut import engine_probe, engine_release_checkpoint, ffmpeg_helpers, server_app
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
    # Reset signature so we verify batching from a fresh state when modules are already imported.
    monkeypatch.setattr(SURFACE, "_sync_signature", None)
    rows = discovery_catalog()
    assert len(rows) > 100
    assert calls == 1

    # Warm discovery and warm load_operation_tool perform zero extra _sync calls.
    calls = 0
    assert len(discovery_catalog()) == len(rows)
    assert load_operation_tool("video_resize") is not None
    assert calls == 0

    # Toggling schema/doc env flags still invalidates the sync signature and updates wire metadata.
    monkeypatch.setenv("KINOCUT_COMPACT_SCHEMAS", "1")
    compact_tool = load_operation_tool("video_resize")
    assert calls == 1
    assert compact_tool.parameters is not None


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


def test_contract_server_skips_numeric_validator_without_losing_extra_forbid() -> None:
    from pydantic import ValidationError

    configure_tool_surface("all")
    # video_doctor has no numeric parameters; must still reject undeclared extras.
    doc_tool = server_app.mcp._tool_manager.get_tool("video_doctor")
    assert doc_tool is not None
    with pytest.raises(ValidationError):
        doc_tool.fn_metadata.arg_model.model_validate({"bogus_extra": 1})

    # video_trim has numeric parameters; must still reject booleans for numeric args.
    import asyncio

    res = asyncio.run(server_app.mcp.call_tool("video_trim", {"input_path": "/tmp/x.mp4", "start": True}))
    assert res.is_error is True
    assert res.structured_content["error"]["code"] == "invalid_parameter"


def test_probe_many_deduplicates_orders_and_propagates_errors(sample_video: str, tmp_path: Path) -> None:
    clip2 = tmp_path / "clip2.mp4"
    clip2.write_bytes(Path(sample_video).read_bytes())

    engine_probe.invalidate_probe_cache()
    ffmpeg_helpers._clear_ffprobe_json_cache()
    ordered = [sample_video, str(clip2), sample_video]
    infos = engine_probe.probe_many(ordered)
    assert [i.path for i in infos] == ordered
    assert infos[0] is not infos[2]

    # Deterministic spy path deduplicates via sequential fallback when custom probe_fn is passed.
    seen: list[str] = []

    def _fail_probe(path: str) -> Any:
        seen.append(path)
        raise MCPVideoError("boom", code="invalid_input")

    with pytest.raises(MCPVideoError, match="boom"):
        engine_probe.probe_many([sample_video, str(clip2)], probe_fn=_fail_probe)
    assert seen == [sample_video]


def test_probe_many_real_parallel_timing_is_bounded(sample_video: str, tmp_path: Path) -> None:
    clips = []
    for idx in range(4):
        dst = tmp_path / f"p{idx}.mp4"
        dst.write_bytes(Path(sample_video).read_bytes())
        clips.append(str(dst))
    engine_probe.invalidate_probe_cache()
    ffmpeg_helpers._clear_ffprobe_json_cache()
    t0 = time.perf_counter()
    infos = engine_probe.probe_many(clips)
    assert len(infos) == 4
    assert (time.perf_counter() - t0) < 5.0


def test_probe_many_handles_monkeypatched_module_probe_with_simple_namespace(monkeypatch: pytest.MonkeyPatch) -> None:
    from types import SimpleNamespace

    monkeypatch.setattr(engine_probe, "probe", lambda p: SimpleNamespace(path=p, duration=1.0))
    res = engine_probe.probe_many(["/a.mp4", "/b.mp4", "/a.mp4"])
    assert [r.path for r in res] == ["/a.mp4", "/b.mp4", "/a.mp4"]
