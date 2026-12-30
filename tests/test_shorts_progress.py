"""A shorts run reports one moving percentage across all of its renders.

Shorts trims each segment, merges the trims, burns captions and renders the
vertical cut. The Hermes status bar shows a percentage only when the tool
sends MCP progress notifications, so the flow maps every render's own
0-100 onto one job-wide number.
"""

import pytest

from mcp_video.engine_runtime_utils import StagedProgress
from mcp_video.product import shorts_flow


def _assert_whole_job(progress):
    assert progress, "shorts sent no progress"
    assert progress == sorted(progress), "the percentage went backwards between renders"
    assert progress[-1] == pytest.approx(100.0)
    assert all(0.0 <= p <= 100.0 for p in progress)


def test_staged_progress_maps_each_stage_onto_its_slice():
    seen: list[float] = []
    progress = StagedProgress(seen.append, 1.0, 0.0, 3.0, allow_zero=True)
    progress.stage(0)(50.0)
    progress.finish(0)
    assert progress.stage(1) is None, "a skipped stage has no slice"
    progress.finish(1)
    progress.stage(2)(200.0)
    progress.finish(2)
    assert seen == [12.5, 25.0, 25.0, 100.0, 100.0]


def test_nested_staged_progress_forwards_stage_names():
    seen: list[tuple[float, str | None]] = []

    def record(pct: float, stage: str | None = None) -> None:
        seen.append((pct, stage))

    outer = StagedProgress(record, 1.0, 1.0, names=("outer_a", "outer_b"))
    inner = StagedProgress(outer.stage(0), 1.0, 1.0, names=("inner_1", "inner_2"))
    inner.stage(0)(50.0)
    inner.stage(1)(50.0)
    assert seen == [(12.5, "inner_1"), (37.5, "inner_2")]


def test_two_segment_short_reports_one_rising_percentage(sample_video, tmp_path):
    progress: list[float] = []

    result = shorts_flow.video_shorts(
        sample_video,
        [{"start": 0, "end": 1}, {"start": 1, "end": 2}],
        output_path=str(tmp_path / "short.mp4"),
        on_progress=progress.append,
    )

    assert result["success"]
    _assert_whole_job(progress)
    assert min(progress) < 25.0, "the first trim reports before the later renders"
