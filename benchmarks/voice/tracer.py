#!/usr/bin/env python3
"""Frame-ID gate tracer: compile a removal through the kernel (projectstore journal path), run the render job,
and judge the output with the oracle readers. Writes <out>/tracer_receipt.json.

Usage: tracer.py --fixture DIR/NAME.mp4 [--manifest DIR/NAME_manifest.json] --out DIR [--project DIR]
                 [--cuts 53:77,54:78] [--legacy]
  --legacy runs the v2.4.0 engine path (trim + merge) beside the kernel path for comparison (F-V01-1).
A standalone script: it sets KINOCUT_STATE_DIR before importing kinocut.
"""

import argparse
import json
import os
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from frame_ids import judge, load_geometry, sha256  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--fixture", required=True)
    parser.add_argument("--manifest", default=None)
    parser.add_argument("--out", required=True)
    parser.add_argument("--cuts", default="53:77,54:78")
    parser.add_argument("--legacy", action="store_true")
    args = parser.parse_args()
    os.makedirs(args.out, exist_ok=True)
    os.environ.setdefault("KINOCUT_STATE_DIR", os.path.join(args.out, "state"))
    from kinocut.conversation.compiler import source_identity
    from kinocut.contracts.conversation import TurnEnvelope
    from kinocut.conversation.controller import ConversationController
    from kinocut.projectstore import ingest_blob, open_project
    from kinocut.projectstore import render_jobs, render_runner

    geo = load_geometry(args.manifest)
    before = sha256(args.fixture)
    project_dir = os.path.join(args.out, "project")
    shutil.rmtree(project_dir, ignore_errors=True)
    project = open_project(project_dir)
    digest = ingest_blob(project, args.fixture, media_type="video/mp4").digest
    source = source_identity(digest, args.fixture)
    results = []
    for index, spec in enumerate(args.cuts.split(",")):
        start, end = (int(v) for v in spec.split(":"))
        controller = ConversationController(
            project, session_id=f"session:tracer{index}", source=source, strict_profile=False
        )
        envelope = TurnEnvelope(
            session_id=controller.session_id,
            command_id=f"cut{index}",
            epoch=1,
            base_revision_id=controller.get_state().revision_id,
            turn_ref=f"t{index}",
            utterance=f"cut {start} to {end}",
        )
        result = controller.submit_turn(
            envelope,
            {"operation": "set_removal", "range": {"start_frame": start, "end_frame": end}, "turn_ref": f"t{index}"},
        )
        assert result.receipt is not None and result.receipt.outcome == "committed", result
        render = controller.render(command_id=f"render{index}")
        render_jobs.mark_running(project, render.job_id, os.getpid())
        t0 = time.time()
        status = render_runner.run_job(project, render.job_id)
        elapsed = time.time() - t0
        output = str(render_jobs.job_spec_path(project, render.job_id).parent / ".kinocut/repurpose/out_0.mp4")
        verdict = judge(output, [start, end], source.frame_count, geo, fps=source.fps_num / source.fps_den)
        verdict.update(
            {
                "path": "kernel frame_cut",
                "job_status": status,
                "elapsed_s": round(elapsed, 1),
                "output": output,
                "revision_id": result.snapshot.revision_id,
                "operation_id": result.receipt.operation_id,
                "cut_id": str(result.receipt.cut_id),
            }
        )
        results.append(verdict)
        print(json.dumps(verdict))
        if args.legacy:
            from kinocut.engine_edit import trim
            from kinocut.engine_merge import merge

            legacy_dir = os.path.join(args.out, "legacy")
            shutil.rmtree(legacy_dir, ignore_errors=True) if index == 0 else None
            os.makedirs(legacy_dir, exist_ok=True)
            seg1 = os.path.join(legacy_dir, f"legacy_{index}_a.mp4")
            seg2 = os.path.join(legacy_dir, f"legacy_{index}_b.mp4")
            merged = os.path.join(legacy_dir, f"legacy_{index}.mp4")
            fps = source.fps_num / source.fps_den
            trim(args.fixture, 0, end=start / fps, output_path=seg1)
            trim(args.fixture, end / fps, output_path=seg2)
            merge([seg1, seg2], output_path=merged)
            legacy = judge(merged, [start, end], source.frame_count, geo, fps=fps)
            legacy.update({"path": "v2.4.0 trim+merge (stream-copy concat)", "output": merged})
            results.append(legacy)
            print(json.dumps(legacy))
    receipt = {
        "fixture": args.fixture,
        "fixture_sha256": before,
        "source_sha256_unchanged": before == sha256(args.fixture),
        "frame_count": source.frame_count,
        "fps": [source.fps_num, source.fps_den],
        "geometry": geo,
        "cuts": results,
        "gate_pass": all(r["pass"] for r in results if r["path"].startswith("kernel")),
        "seconds": round(sum(r.get("elapsed_s", 0) for r in results), 1),
    }
    with open(os.path.join(args.out, "tracer_receipt.json"), "w") as handle:
        json.dump(receipt, handle, indent=1)
    print(json.dumps({k: receipt[k] for k in ("gate_pass", "source_sha256_unchanged", "seconds")}))
    return 0 if receipt["gate_pass"] else 1


if __name__ == "__main__":
    sys.exit(main())
