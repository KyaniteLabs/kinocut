"""Frame-ID gate (V01 contract section 8, binds V02): cuts [53,77) and [54,78) through the kernel path.

Default: a generated 192x108/24 fps/8 s fixture (192 frames) judged with the oracle readers, the cut
compiled by the controller, committed through the projectstore journal, rendered by the kernel job
and then exported once more through the D10 export wrapper (the job output starts at pts 0, so the
export cannot reintroduce a head duplicate).

With ``KINOCUT_VOICE_FIXTURE=<dir>/fixture_landscape_1080p24.mp4`` (plus its ``fixture_manifest.json``)
the same test runs on the sealed V01 fixture (sha256 134f0376..., 384 frames) and is marked slow.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import pytest

from tests.conversation._support import controller, cut, gate, render_and_run, small_fixture, source_ids

REAL = os.environ.get("KINOCUT_VOICE_FIXTURE")
REAL_SHA256 = "134f03764c9090fe498fb2034ba4b1bfa5ac858cacec75192fa63ae668da5e80"


def _fixture(tmp_path: Path):
    if REAL:
        fixture = Path(REAL)
        import json

        beside = fixture.with_name(fixture.stem + "_manifest.json")
        if not beside.exists():  # the sealed V01 fixture ships one shared fixture_manifest.json
            beside = fixture.with_name("fixture_manifest.json")
        return fixture, json.loads(beside.read_text())
    return small_fixture(tmp_path / "fx")


def _slow_when_sealed(func):
    return pytest.mark.slow(func) if REAL else func


@_slow_when_sealed
def test_frame_id_gate_cuts_53_77_and_54_78_are_exact_through_the_kernel_path(tmp_path) -> None:
    media, manifest = _fixture(tmp_path)
    digest = hashlib.sha256(media.read_bytes()).hexdigest()
    if REAL:
        assert digest == REAL_SHA256  # the sealed V01 fixture, byte for byte
    frame_count = manifest["decoded_frames"]
    assert source_ids(media, manifest) == list(range(frame_count))  # the oracle reads the untouched source

    from kinocut.engine_export import export_video

    ctl = controller(tmp_path / "p", media, session_id="session:gate")
    for index, (start, end) in enumerate(((53, 77), (54, 78))):
        result = cut(ctl, f"c{index}", start, end)
        assert result.receipt.outcome == "committed"
        assert (result.snapshot.active_cut.range.start_frame, result.snapshot.active_cut.range.end_frame) == (
            start,
            end,
        )
        receipt, output = render_and_run(ctl, f"render{index}")
        assert receipt.revision_id == result.snapshot.revision_id
        verdict = gate(output, [start, end], manifest)
        assert verdict["decoded_frames"] == frame_count - 24 == verdict["expect_frames"], verdict
        assert verdict["ids_exact"] and verdict["seam"] == [start - 2, start - 1, end, end + 1], verdict
        assert verdict["bad_guard_frames"] == 0, verdict
        assert (
            verdict["audio_max_offset_frames"] <= 1.0
            and verdict["audio_within_one_frame"] == f"{verdict['decoded_frames']}/{verdict['decoded_frames']}"
        ), verdict
        assert verdict["first_video_pts"] == 0.0, verdict
        # exported once more through the delivery wrapper: still exact, still from pts 0
        exported = tmp_path / f"exported_{start}.mp4"
        export_video(str(output), output_path=str(exported), quality="high")
        exported_verdict = gate(exported, [start, end], manifest)
        assert (
            exported_verdict["ids_exact"]
            and exported_verdict["decoded_frames"] == frame_count - 24
            and exported_verdict["first_video_pts"] == 0.0
        ), exported_verdict
        assert exported_verdict["audio_max_offset_frames"] <= 1.0, exported_verdict
    assert hashlib.sha256(media.read_bytes()).hexdigest() == digest  # the source was never written
    assert ctl.get_state().active_cut.label == "Cut Two"  # a different removal is a new cut; Cut One is not recycled
