#!/usr/bin/env python3
"""I7 objective-check harness (voice contract §8 I7; verifier protocol §4) — the dev-stage instance.

Every verdict is measured by ``kinocut.conversation.exports.run_objective_checks``, the same code that
gates each production export: full error-free decode, format/dims/orientation, CFR = source, stream
policy (one video + one AAC audio at the source's rate/channels), retained frames within one output
frame. On a frame-ID fixture this harness adds the oracle-backed measurements through ``frame_ids.py``:
the decoded source-frame ids must equal the expected retained ids *exactly* (boundaries within one
source frame, ordering preserved) and every retained frame's click onset must sit within one output
frame of its video frame. It also reports the guard and cell-margin readings of the decode.

CLI (headless, CI): ``python benchmarks/voice/objective_checks.py --fixture F.mp4 --manifest M.json
--out DIR [--cuts 53:77,54:78] [--receipt R.json]`` exports each cut through the kernel path
(controller → bound export authorization → render job → D10 encode → publish) and judges the
published file; exit status 0 only when every export passes every check.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = Path(HERE).parents[1]

import frame_ids  # noqa: E402

from kinocut.conversation import exports  # noqa: E402
from kinocut.conversation.compiler import source_identity  # noqa: E402
from kinocut.conversation.controller import ConversationController  # noqa: E402
from kinocut.conversation.exports import run_objective_checks  # noqa: E402  (re-exported)
from kinocut.contracts.conversation import SourceIdentity  # noqa: E402
from kinocut.projectstore import ingest_blob, open_project  # noqa: E402
from kinocut.projectstore import render_jobs, render_runner  # noqa: E402

DEFAULT_CUTS = "53:77,54:78"


class FixtureOracle:
    """The frame-ID oracle as the objective checks consume it (``FrameIdOracle`` protocol)."""

    def __init__(self, geometry: dict | None, frame_count: int) -> None:
        self.geometry = {**frame_ids.DEFAULT_GEOMETRY, **(geometry or {})}
        self.frame_count = frame_count

    def expected_ids(self, retained: tuple[tuple[int, int], ...]) -> list[int]:
        return [i for start, end in retained for i in range(start, end)]

    def read_frame_ids(self, path: str | Path) -> list[int]:
        return frame_ids.read_frame_ids(str(path), self.geometry)["ids"]

    def audio_onset_offsets_frames(self, path: str | Path) -> list[float]:
        return frame_ids.audio_onset_offsets(str(path), self.frame_count_of(path), self.geometry)

    def frame_count_of(self, path: str | Path) -> int:
        return frame_ids.read_frame_ids(str(path), self.geometry)["count"]

    def guards(self, path: str | Path) -> dict:
        read = frame_ids.read_frame_ids(str(path), self.geometry)
        return {"bad_guard_frames": read["bad_guard_frames"], "min_cell_margin": read["min_cell_margin"]}


def load_manifest(manifest_path: str | Path | None, fixture: Path) -> dict:
    if manifest_path:
        return json.loads(Path(manifest_path).read_text())
    beside = fixture.with_name(fixture.stem + "_manifest.json")
    if not beside.exists():
        beside = fixture.with_name("fixture_manifest.json")
    return json.loads(beside.read_text()) if beside.exists() else {}


def judge_export(
    path: str | Path,
    *,
    source: SourceIdentity,
    retained: tuple[tuple[int, int], ...],
    geometry: dict | None,
    frame_count: int,
) -> dict:
    """Run the I7 checks on one exported file; ``pass`` is true only when all six are measured true."""
    expected = sum(e - s for s, e in retained)
    oracle = FixtureOracle(geometry, frame_count) if geometry else None
    checks = run_objective_checks(path, source=source, retained=retained, expected_frames=expected, geometry=oracle)
    report = {
        "pass": checks.all_ok,
        "measured": checks.measured,
        "checks": {
            "decode_ok": checks.decode_ok,
            "dims_ok": checks.dims_ok,
            "cfr_ok": checks.cfr_ok,
            "boundaries_within_1_frame": checks.boundaries_within_1_frame,
            "sync_within_1_frame": checks.sync_within_1_frame,
            "stream_policy_ok": checks.stream_policy_ok,
        },
        "decoded_frames": checks.decoded_frames,
        "expected_frames": expected,
        "details": list(checks.details),
    }
    if oracle is not None:
        report["oracle"] = {
            "expected_ids": oracle.expected_ids(retained),
            "decoded_ids": oracle.read_frame_ids(path),
            **oracle.guards(path),
            "first_video_pts": frame_ids.first_video_pts(str(path)),
        }
    return report


def export_fixture_cut(
    workdir: Path,
    fixture: Path,
    manifest: dict,
    cut: tuple[int, int],
    *,
    session_id: str = "session:objective-checks",
) -> dict:
    """Export one cut of ``fixture`` through the kernel path and judge the published file."""
    started = time.monotonic()
    project_dir = workdir / f"project_{cut[0]}_{cut[1]}"
    project_dir.mkdir(parents=True, exist_ok=True)
    destination_dir = workdir / "exports"
    destination_dir.mkdir(parents=True, exist_ok=True)
    project = open_project(project_dir)
    digest = ingest_blob(project, str(fixture), media_type="video/mp4").digest
    source = source_identity(digest, str(fixture))
    controller = ConversationController(project, session_id=session_id, source=source, strict_profile=False)
    head = controller.get_state().revision_id
    envelope_cut = {"operation": "set_removal", "range": {"start_frame": cut[0], "end_frame": cut[1]}}
    from kinocut.contracts.conversation import TurnEnvelope

    envelope = TurnEnvelope(
        session_id=session_id,
        command_id="cut-1",
        epoch=1,
        base_revision_id=head,
        turn_ref="turn:cut-1",
        utterance="remove",
    )
    cut_result = controller.submit_turn(envelope, {**envelope_cut, "turn_ref": "turn:cut-1"})
    assert cut_result.receipt is not None and cut_result.receipt.outcome == "committed", cut_result.message
    head = controller.get_state().revision_id
    ticket = exports.authorize(controller, command_id="export-1", epoch=1, base_revision_id=head)
    assert ticket.authorization is not None, ticket.receipt.message
    auth = ticket.authorization
    job = exports.ensure_job(project, auth, source=source)
    render_jobs.mark_running(project, job.job_id, os.getpid())
    assert render_runner.run_job(project, job.job_id) == "succeeded"
    destination = destination_dir / f"export_{cut[0]}_{cut[1]}.mp4"
    receipt = exports.finish(project, auth, destination=str(destination), source=source, source_path=str(fixture))
    report = judge_export(
        destination,
        source=source,
        retained=auth.retained_ranges_frames,
        geometry=manifest.get("frame_id_geometry"),
        frame_count=source.frame_count,
    )
    report.update(
        {
            "cut": list(cut),
            "destination": destination.name,
            "output_sha256": receipt.output_sha256,
            "publication_state": receipt.publication_state,
            "receipt_checks": receipt.objective_checks.model_dump(),
            "elapsed_s": round(time.monotonic() - started, 2),
            "source_digest_unchanged": digest == _digest(fixture),
        }
    )
    return report


def _digest(path: Path) -> str:
    import hashlib

    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def run_harness(fixture: Path, manifest_path: Path | dict | None, out: Path, cuts: list[tuple[int, int]]) -> dict:
    started = time.monotonic()
    manifest = manifest_path if isinstance(manifest_path, dict) else load_manifest(manifest_path, fixture)
    out.mkdir(parents=True, exist_ok=True)
    results = [export_fixture_cut(out, fixture, manifest, cut) for cut in cuts]
    receipt = {
        "harness": "benchmarks/voice/objective_checks.py",
        "fixture": fixture.name,
        "fixture_sha256": frame_ids.sha256(str(fixture)),
        "cuts": [list(c) for c in cuts],
        "results": results,
        "pass": all(r["pass"] for r in results),
        "elapsed_s": round(time.monotonic() - started, 2),
    }
    (out / "objective_checks_receipt.json").write_text(json.dumps(receipt, indent=2))
    return receipt


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--fixture", required=True, help="frame-ID fixture mp4")
    parser.add_argument("--manifest", default=None, help="fixture manifest json (default: beside the fixture)")
    parser.add_argument("--out", required=True, help="working directory; the receipt lands in it")
    parser.add_argument("--cuts", default=DEFAULT_CUTS, help="comma-separated half-open cuts, e.g. 53:77,54:78")
    args = parser.parse_args(argv)
    cuts = [tuple(int(x) for x in c.split(":")) for c in args.cuts.split(",") if c]  # type: ignore[misc]
    receipt = run_harness(Path(args.fixture), Path(args.manifest) if args.manifest else None, Path(args.out), cuts)
    for result in receipt["results"]:
        print(
            f"cut {result['cut']}: {'PASS' if result['pass'] else 'FAIL'} "
            f"frames={result['decoded_frames']}/{result['expected_frames']} checks={result['checks']} "
            f"({result['elapsed_s']}s)"
        )
    print(
        f"{'PASS' if receipt['pass'] else 'FAIL'} in {receipt['elapsed_s']}s -> {Path(args.out) / 'objective_checks_receipt.json'}"
    )
    return 0 if receipt["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
