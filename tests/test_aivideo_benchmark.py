"""Versioned AI-video acceptance benchmark (#61)."""

from __future__ import annotations

from kinocut.aivideo.benchmark import (
    AIVIDEO_CORPUS,
    run_aivideo_benchmark,
)


def _diagnostics(ffmpeg_ok: bool, whisper_ok: bool = False, c2patool_ok: bool = False, ffmpeg_version: str = "n8.1"):
    return {
        "success": True,
        "checks": [
            {"name": "ffmpeg", "category": "core", "required": True, "ok": ffmpeg_ok, "version": ffmpeg_version},
            {"name": "ffprobe", "category": "core", "required": True, "ok": ffmpeg_ok},
            {"name": "openai-whisper", "category": "optional", "required": False, "ok": whisper_ok},
            {"name": "c2patool", "category": "optional", "required": False, "ok": c2patool_ok},
        ],
    }


def test_benchmark_all_pass_when_deps_present():
    receipt = run_aivideo_benchmark(diagnostics=_diagnostics(ffmpeg_ok=True, whisper_ok=True, c2patool_ok=True))
    assert receipt.passed_count == len(AIVIDEO_CORPUS.items)
    assert receipt.failed_count == 0
    assert all(r.availability == "available" for r in receipt.results)


def test_benchmark_flags_failed_items_when_required_dep_missing():
    receipt = run_aivideo_benchmark(diagnostics=_diagnostics(ffmpeg_ok=False))
    assert receipt.failed_count >= 1
    assert receipt.passed_count < len(AIVIDEO_CORPUS.items)
    edit = next(r for r in receipt.results if r.item_id == "edit_mp4")
    assert edit.availability == "unavailable"
