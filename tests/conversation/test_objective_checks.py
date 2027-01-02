"""I7 objective checks on real exports (AC1): the harness passes on the V01 fixture cuts [53,77) and [54,78).

With ``KINOCUT_VOICE_FIXTURE=<dir>/fixture_landscape_1080p24.mp4`` (plus its manifest) the test runs
on the sealed V01 fixture (sha256 134f0376...) and is marked slow; otherwise it generates a 192x108
bit-cell clip and runs the same two cuts through the same kernel path (controller → bound export →
render job → D10 encode → publish → judge). Every export must pass all six checks, with the frame-ID
oracle judging boundaries and A/V sync exactly, and the whole harness must finish in under 10 minutes.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "benchmarks" / "voice"))

import objective_checks as harness  # noqa: E402

REAL = os.environ.get("KINOCUT_VOICE_FIXTURE")
REAL_SHA256 = "134f03764c9090fe498fb2034ba4b1bfa5ac858cacec75192fa63ae668da5e80"
CUTS = [(53, 77), (54, 78)]
HARNESS_BUDGET_S = 600


@pytest.fixture(scope="module")
def fixture_and_manifest(tmp_path_factory) -> tuple[Path, dict]:
    if REAL:
        fixture = Path(REAL)
        beside = fixture.with_name(fixture.stem + "_manifest.json")
        if not beside.exists():
            beside = fixture.with_name("fixture_manifest.json")
        return fixture, json.loads(beside.read_text())
    from tests.conversation._support import small_fixture

    return small_fixture(tmp_path_factory.mktemp("i7"), "small")


def _slow_when_sealed(func):
    return pytest.mark.slow(func) if REAL else func


@_slow_when_sealed
def test_i7_objective_checks_pass_on_v01_fixture_exports(fixture_and_manifest, tmp_path) -> None:
    fixture, manifest = fixture_and_manifest
    started = time.monotonic()
    receipt = harness.run_harness(fixture, manifest, tmp_path / "harness", CUTS)
    elapsed = time.monotonic() - started
    if REAL:
        assert receipt["fixture_sha256"] == REAL_SHA256
    assert receipt["pass"], json.dumps(receipt, indent=1)
    assert [r["cut"] for r in receipt["results"]] == [list(c) for c in CUTS]
    for result in receipt["results"]:
        assert result["publication_state"] == "published"
        assert result["decoded_frames"] == result["expected_frames"] == manifest["decoded_frames"] - 24
        assert all(result["checks"].values()), result["checks"]
        assert result["receipt_checks"]["measured"] and all(
            result["receipt_checks"][k]
            for k in (
                "decode_ok",
                "dims_ok",
                "cfr_ok",
                "boundaries_within_1_frame",
                "sync_within_1_frame",
                "stream_policy_ok",
            )
        )
        oracle = result["oracle"]
        assert oracle["decoded_ids"] == oracle["expected_ids"]  # exact retained ids, in order
        assert oracle["bad_guard_frames"] == 0 and oracle["min_cell_margin"] >= 50
        assert abs(oracle["first_video_pts"]) < 1e-6  # the join starts on time (F-V01-1 stays fixed)
        assert result["source_digest_unchanged"] is True
    assert elapsed < HARNESS_BUDGET_S, f"harness took {elapsed:.0f}s"
    if REAL:  # the sealed fixture was never written by the harness
        assert hashlib.sha256(fixture.read_bytes()).hexdigest() == REAL_SHA256


def test_i7_checks_are_measured_not_assumed_and_fail_on_a_wrong_artifact(fixture_and_manifest, tmp_path) -> None:
    """Judging the uncut source as if it were the export of a cut fails boundaries and frames — never passes."""
    fixture, manifest = fixture_and_manifest
    from kinocut.conversation.compiler import source_identity
    from kinocut.projectstore import ingest_blob, open_project

    project = open_project(tmp_path / "p")
    source = source_identity(ingest_blob(project, str(fixture)).digest, str(fixture))
    report = harness.judge_export(
        fixture,
        source=source,
        retained=((0, 53), (77, source.frame_count)),
        geometry=manifest.get("frame_id_geometry"),
        frame_count=source.frame_count,
    )
    assert report["measured"] and not report["pass"]
    assert report["checks"]["boundaries_within_1_frame"] is False
    assert report["checks"]["decode_ok"] and report["checks"]["stream_policy_ok"]  # the source itself is a clean file
    # a staged-but-unmeasured placeholder never counts as passing
    from kinocut.contracts.export_receipt import ObjectiveChecks

    placeholder = ObjectiveChecks(
        decode_ok=True,
        dims_ok=True,
        cfr_ok=True,
        boundaries_within_1_frame=True,
        sync_within_1_frame=True,
        stream_policy_ok=True,
    )
    assert placeholder.all_ok is False
