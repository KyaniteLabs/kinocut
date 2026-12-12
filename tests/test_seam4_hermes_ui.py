"""Seam 4: Hermes Desktop UI, universal MCP progress, lightweight review envelope, and video_job_status."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _make_lavfi_clip(path: Path, *, duration: float = 1.5) -> Path:
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("ffmpeg is required")
    subprocess.run(
        [
            ffmpeg,
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"testsrc=size=320x240:rate=24:duration={duration}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=440:sample_rate=44100:duration={duration}",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            str(path),
        ],
        check=True,
    )
    return path


class _FakeContext:
    def __init__(self) -> None:
        self.progress_calls: list[tuple[float, float | None]] = []

    async def report_progress(self, progress: float, total: float | None = None) -> None:
        self.progress_calls.append((float(progress), total))


def test_review_card_long_path_does_not_truncate_export_target(sample_video: str, tmp_path: Path) -> None:
    from kinocut.review_card import MAX_SEND_TEXT, final_export_path, write_review_card

    deep = tmp_path / ("segment_" * 18)
    deep.mkdir(parents=True)
    long_video = deep / "cut_clip.mp4"
    shutil.copy(sample_video, long_video)
    assert len(str(long_video)) > 170

    card_path = tmp_path / "long_card.html"
    write_review_card(str(long_video), output_path=str(card_path), frame_count=2)
    doc = card_path.read_text(encoding="utf-8")

    import re

    m = re.search(r'data-hermes-send="([^"]*)"', doc)
    assert m is not None
    send_text = m.group(1)
    assert len(send_text) <= MAX_SEND_TEXT
    assert str(long_video) in send_text
    # Either full final_export_path or explicit family verbs without mid-path truncation.
    assert "video_release_checkpoint" in send_text
    assert "video_export" in send_text
    assert "-final.mp4" in send_text
    assert (
        not send_text.endswith(final_export_path(str(long_video))[:10])
        or final_export_path(str(long_video)) in send_text
    )


def test_fresh_card_path_rejects_directive_breaking_chars(sample_video: str, tmp_path: Path) -> None:
    from kinocut.errors import MCPVideoError
    from kinocut.review_card import write_review_card

    bad_dir = tmp_path / "bad}folder"
    bad_dir.mkdir()
    bad_video = bad_dir / "clip.mp4"
    shutil.copy(sample_video, bad_video)

    with pytest.raises(MCPVideoError) as exc:
        write_review_card(str(bad_video), frame_count=2)
    assert exc.value.code == "invalid_parameter"


def test_review_card_includes_intent_ack_feedback_script(sample_video: str, tmp_path: Path) -> None:
    from kinocut.review_card import write_review_card

    out = tmp_path / "ack_card.html"
    write_review_card(sample_video, output_path=str(out), frame_count=2)
    doc = out.read_text(encoding="utf-8")
    assert "window.hermes" in doc
    assert "send-status" in doc or "aria-live" in doc


def test_lightweight_review_metadata_envelope_without_proxy_encode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from kinocut import review_card
    from kinocut.server_tools_media import video_fade

    clip = _make_lavfi_clip(tmp_path / "src.mp4", duration=1.5)
    out = tmp_path / "faded.mp4"

    write_card = Mock(side_effect=AssertionError("write_review_card should not run by default on video_fade"))
    monkeypatch.setattr(review_card, "write_review_card", write_card)

    res = video_fade(str(clip), fade_in=0.25, output_path=str(out))
    assert res["success"] is True
    assert res["media_line"] == f"MEDIA:{out.resolve()}"
    expected_sha = hashlib.sha256(out.read_bytes()).hexdigest()
    assert res["artifact_sha256"] == expected_sha
    assert res["review"]["media_line"] == f"MEDIA:{out.resolve()}"
    assert res["review"]["sha256"] == expected_sha
    assert res["review"]["duration"] > 0
    assert res["review"]["resolution"] == "320x240"
    assert res["review"]["fps"] > 0
    assert res["review"]["codec"]
    assert res["review"]["size_bytes"] == out.stat().st_size
    assert "preview_directive" not in res

    monkeypatch.undo()
    from kinocut.server_tools_media import video_review_card

    card_res = video_review_card(str(out), output_path=str(tmp_path / "card.html"), frame_count=2)
    assert card_res["success"] is True
    assert "media_line" not in card_res


def test_slow_mcp_tools_emit_live_progress_notifications(tmp_path: Path) -> None:
    from kinocut.server import mcp
    from kinocut.tool_registry import configure_tool_surface

    configure_tool_surface("all")
    try:
        clip = _make_lavfi_clip(tmp_path / "src.mp4", duration=2.0)

        async def _run() -> list[tuple[str, list[tuple[float, float | None]]]]:
            observed: list[tuple[str, list[tuple[float, float | None]]]] = []
            for tool_name, args in (
                (
                    "video_resize",
                    {
                        "input_path": str(clip),
                        "width": 160,
                        "height": 120,
                        "output_path": str(tmp_path / "resized.mp4"),
                    },
                ),
                ("video_export", {"input_path": str(clip), "output_path": str(tmp_path / "exported.mp4")}),
                (
                    "video_filter",
                    {"input_path": str(clip), "filter_type": "blur", "output_path": str(tmp_path / "filtered.mp4")},
                ),
                ("video_normalize_audio", {"input_path": str(clip), "output_path": str(tmp_path / "norm.mp4")}),
                (
                    "video_crop",
                    {"input_path": str(clip), "crop_percent": 50, "output_path": str(tmp_path / "cropped.mp4")},
                ),
                ("video_rotate", {"input_path": str(clip), "angle": 90, "output_path": str(tmp_path / "rot.mp4")}),
                ("video_fade", {"input_path": str(clip), "fade_in": 0.2, "output_path": str(tmp_path / "fade.mp4")}),
            ):
                tool = mcp._tool_manager.get_tool(tool_name)
                assert tool is not None, tool_name
                ctx = _FakeContext()
                res = await tool.run(args, context=ctx, convert_result=False)
                assert res["success"] is True, (tool_name, res)
                observed.append((tool_name, ctx.progress_calls))
            return observed

        results = asyncio.run(_run())
        for tool_name, calls in results:
            assert len(calls) >= 1, f"{tool_name} emitted no MCP progress notifications"
            assert any(pct >= 100.0 for pct, _total in calls), (tool_name, calls)
    finally:
        configure_tool_surface("all")


def test_video_repurpose_and_video_job_status_track_durable_receipts(tmp_path: Path) -> None:
    from kinocut.projectstore.render_jobs import job_receipt_path
    from kinocut.projectstore.store import open_project
    from kinocut.server_tools_inspection import video_job_status
    from kinocut.server_tools_repurpose import video_repurpose

    clip = _make_lavfi_clip(tmp_path / "talk.mp4", duration=1.5)
    proj_dir = tmp_path / "repurpose_proj"

    submitted = video_repurpose(
        str(clip),
        output_dir=str(proj_dir),
        platforms=["tiktok", "instagram-reel"],
        start_job=False,
    )
    assert submitted["success"] is True
    assert submitted["project_dir"] == str(proj_dir.resolve())
    assert len(submitted["clips"]) == 2
    for c in submitted["clips"]:
        assert os.path.isabs(c["output_path"])
        assert os.path.isabs(c["receipt_path"])

    project = open_project(str(proj_dir))
    receipt_file = job_receipt_path(project, submitted["job_id"])
    receipt_file.parent.mkdir(parents=True, exist_ok=True)
    receipt_file.write_text(
        json.dumps(
            {
                "receipt_kind": "workflow",
                "steps": [
                    {"step_id": "s0", "status": "completed", "output_path": submitted["clips"][0]["output"]},
                    {"step_id": "s1", "status": "pending", "output_path": submitted["clips"][1]["output"]},
                ],
            }
        ),
        encoding="utf-8",
    )

    status = video_job_status(str(proj_dir), submitted["job_id"])
    assert status["success"] is True
    assert status["job_id"] == submitted["job_id"]
    assert status["project_dir"] == str(proj_dir.resolve())
    assert status["completed_steps"] == 1
    assert status["total_steps"] == 2
    assert status["percent"] == 50.0
    assert len(status["steps"]) == 2
    assert len(status["clips"]) == 2
    assert all(os.path.isabs(c["output_path"]) for c in status["clips"])

    missing = video_job_status(str(proj_dir), "job:" + "0" * 64)
    assert missing["success"] is False


def test_skills_use_media_line_without_tilde_rule_and_document_job_status() -> None:
    for path in (
        ROOT / "plugins" / "kinocut" / "skills" / "kinocut" / "SKILL.md",
        ROOT / "skills" / "kinocut" / "SKILL.md",
    ):
        text = path.read_text(encoding="utf-8")
        assert "MEDIA:" in text, path
        assert "never the absolute path" not in text, path
        assert "a `~/` path" not in text, path

    for path in (
        ROOT / "plugins" / "kinocut" / "skills" / "kinocut-repurpose" / "SKILL.md",
        ROOT / "skills" / "kinocut-repurpose" / "SKILL.md",
    ):
        text = path.read_text(encoding="utf-8")
        assert "video_job_status" in text, path
        assert "MEDIA:" in text, path
        assert "There is no MCP tool for job status" not in text, path
