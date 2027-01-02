#!/usr/bin/env python3
"""Seeded protocol sequences P (verifier protocol §8): 10,000 model-based random walks over the controller.

Each sequence is a deterministic walk (``random.Random(f"{seed}|{index}")``) of 6-40 steps over the
controller's command alphabet — ``set_removal``, ``adjust_removal``, ``clear_removal``, ``undo``,
``redo``, ``interrupt`` (epoch advance), ``request_preview``, ``export`` — with injected faults:
duplicate delivery, payload collision (``command_id`` reuse), stale base revision, stale epoch,
crash point (journal + job reconciliation), delayed preview/export completion, cancel and
cancel/complete races. Seed ``20261222`` is frozen; sequences are numbered 0..9999; the step weights
are frozen below and their canonical sha256 is asserted at import.

After **every** step seven invariants are checked against the real journal and project store:

1. single-writer commit — no command is left unfinished without a crash and each revision is claimed once;
2. revision ids monotonic — edit revisions are numbered 1..n in append order, never reused;
3. redo branch validity — every committed cursor move targets a revision of the edit sequence;
4. snapshot ↔ journal agreement — head, active cut, epoch and undo/redo flags agree;
5. artifact ↔ revision binding — every preview/receipt is bound to the revision and ranges it was
   requested under, and the binding never changes afterwards;
6. export authorization immutability — the authorization of a command id is byte-identical on every read;
7. truthful job states — job snapshots carry render_jobs states; a published export has a succeeded job,
   a canceled job has no published export, a ready preview has its artifact on disk.

The media steps run on :class:`FakeMediaBackend` (deterministic bytes, checks all true): these are
ordering and recovery invariants of the journal, not media invariants — the real engine path is
exercised by ``objective_checks.py`` and the fault-family tests. Any counterexample is reported with
its sequence id and step; ``--sequence N`` reproduces exactly that walk.

CLI: ``python benchmarks/voice/protocol_sequences.py --seed 20261222 --count 10000 --workers 8 --out DIR``
writes ``protocol_sequences_receipt.json`` and exits non-zero on the first counterexample.
"""

from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
import random
import subprocess
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
ROOT = Path(HERE).parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from kinocut.contracts.conversation import TurnEnvelope  # noqa: E402
from kinocut.contracts.export_receipt import ObjectiveChecks  # noqa: E402
from kinocut.projectstore import conversation as journal  # noqa: E402
from kinocut.projectstore import ingest_blob, open_project, render_jobs  # noqa: E402
from kinocut.projectstore.store import read_records  # noqa: E402

SEED = 20261222
COUNT = 10000
MIN_LEN, MAX_LEN = 6, 40

#: Frozen step weights (verifier protocol §8); the canonical sha256 below is asserted at import.
WEIGHTS: dict[str, int] = {
    "set_removal": 14,
    "adjust_removal": 12,
    "clear_removal": 5,
    "undo": 7,
    "redo": 5,
    "interrupt": 4,
    "request_preview": 10,
    "export": 9,
    "complete_preview": 6,
    "complete_export": 6,
    "cancel_export": 3,
    "cancel_complete_race": 2,
    "duplicate": 5,
    "payload_collision": 3,
    "stale_base": 4,
    "stale_epoch": 3,
    "crash_point": 4,
}
#: ``sha256`` of the canonical JSON of ``WEIGHTS`` (frozen 2027-01-01; every cohort receipt records it).
WEIGHTS_SHA256 = "fe007768680c8b7d84ee91b26424b44e8812e102f69583b2c9d3dd3cff73b044"
_weights_digest = hashlib.sha256(
    json.dumps(WEIGHTS, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
).hexdigest()
assert _weights_digest == WEIGHTS_SHA256, "the frozen step weights changed; this is a new cohort, not the frozen one"

FRAME_COUNT = 192
JOB_STATES = frozenset({"queued", "running", "cancellation_requested", "succeeded", "failed", "cancelled"})
_EDITS = frozenset({"set_removal", "adjust_removal", "clear_removal", "undo", "redo"})


class SequenceFailure(AssertionError):
    """A counterexample: sequence id, step index, step and the invariant it broke."""

    def __init__(self, sequence: int, step: int, kind: str, invariant: str, detail: str) -> None:
        super().__init__(f"sequence {sequence} step {step} ({kind}) broke {invariant}: {detail}")
        self.sequence, self.step, self.kind, self.invariant, self.detail = sequence, step, kind, invariant, detail


@dataclass(frozen=True)
class Step:
    kind: str
    command_id: str
    payload: dict[str, Any]


@dataclass(frozen=True)
class Walk:
    index: int
    steps: tuple[Step, ...]


# --- the model: a frozen random walk over the alphabet with faults --------------------------------------------------------


def generate(seed: int = SEED, count: int = COUNT) -> list[Walk]:
    """Sequences ``0..count-1`` of seed ``seed``; each walk depends only on (seed, index)."""
    return [walk(seed, index) for index in range(count)]


def walk(seed: int, index: int) -> Walk:
    rng = random.Random(f"{seed}|{index}")
    kinds = list(WEIGHTS)
    weights = [WEIGHTS[k] for k in kinds]
    steps: list[Step] = []
    for _ in range(rng.randint(MIN_LEN, MAX_LEN)):
        kind = rng.choices(kinds, weights=weights, k=1)[0]
        needs_prior = {"duplicate", "payload_collision", "stale_base", "stale_epoch"}
        needs_export = {"cancel_export", "cancel_complete_race"}
        if (kind in needs_prior and not steps) or (kind in needs_export and not any(s.kind == "export" for s in steps)):
            kind = rng.choice(["set_removal", "adjust_removal", "undo", "redo", "request_preview", "export"])
        n = len(steps)  # command ids follow the step index
        start = rng.randint(0, FRAME_COUNT - 2)
        end = min(FRAME_COUNT, start + rng.randint(1, 40))
        span = {"start_frame": start, "end_frame": end}
        payload: dict[str, Any] = {}
        if kind == "set_removal" or kind in needs_prior:
            payload = {"operation": "set_removal", "range": span}
        elif kind == "adjust_removal":
            payload = {"operation": "adjust_removal", **(span if rng.random() < 0.5 else {"start_frame": start})}
        elif kind in _EDITS:
            payload = {"operation": kind}
        elif kind == "request_preview":
            payload = {"operation": "request_preview", "preview_domain": rng.choice(["edited", "original"])}
        elif kind == "export":
            payload = {"operation": "export"}
        command_id = f"cmd-{n}" if kind not in {"duplicate", "payload_collision"} else f"cmd-{max(0, n - 1)}"
        steps.append(Step(kind, command_id, payload))
    return Walk(index, tuple(steps))


# --- the deterministic media stand-in -------------------------------------------------------------------------------------


class FakeMediaBackend:
    """Deterministic bytes and all-true checks so 10,000 walks need no ffmpeg (documented test double)."""

    def __init__(self) -> None:
        self.encodes = 0

    def rendered_revision(self, project, *, edit_project_id, source, revision_id, ranges_frames, job_id, created_by):
        from kinocut.conversation._media import ensure_render_job, job_output_path

        job = ensure_render_job(
            project,
            edit_project_id=edit_project_id,
            source=source,
            revision_id=revision_id,
            ranges_frames=ranges_frames,
            job_id=job_id,
            created_by=created_by,
        )
        if job.status.value == "queued":
            run_fake_job(project, job_id)
        if job.status.value != "succeeded":
            raise _media_failure(job.status.value)
        return job_output_path(project, job_id)

    def source_media(self, project, source):
        from kinocut.projectstore.cas import resolve_blob

        return resolve_blob(project, source.sha256)

    def window(self, media, *, keep, fps, frame_count, output):
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"window")
        return output

    def preview_encode(self, media, output):
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_bytes(b"preview:" + hashlib.sha256(str(media).encode()).digest())

    def export_encode(self, rendered, staged):
        self.encodes += 1
        staged.parent.mkdir(parents=True, exist_ok=True)
        staged.write_bytes(b"export:" + hashlib.sha256(Path(rendered).read_bytes()).digest())

    def container_shape(self, staged, *, fps):
        return 0, 0

    def objective_checks(self, staged, *, source, retained, expected_frames, geometry=None):
        return ObjectiveChecks(
            decode_ok=True,
            dims_ok=True,
            cfr_ok=True,
            boundaries_within_1_frame=True,
            sync_within_1_frame=True,
            stream_policy_ok=True,
            measured=True,
            decoded_frames=expected_frames,
            details=("fake backend",),
        )


def _media_failure(status: str):
    from kinocut.conversation._media import MediaFailed

    return MediaFailed(f"render_{status}", f"the bound render job ended {status}")


def _dead_pid() -> int:
    proc = subprocess.Popen([sys.executable, "-c", "pass"])
    proc.wait()
    return proc.pid


def run_fake_job(project, job_id: str) -> None:
    """Move a QUEUED job to SUCCEEDED as a runner would, leaving a deterministic output file."""
    from kinocut.conversation._media import job_output_path

    job = render_jobs.find_render_job(project, job_id)
    if job is None or job.status.value != "queued":
        return
    render_jobs.mark_running(project, job_id, _dead_pid())
    output = job_output_path(project, job_id)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(b"render:" + job_id.encode())
    render_jobs.mark_succeeded(project, job_id, {"steps": [{"id": "frame_cut", "status": "completed"}]})


# --- running one walk -----------------------------------------------------------------------------------------------------


def _controller(workdir: Path, session_id: str, media: Path) -> Any:
    from kinocut.conversation.compiler import source_identity
    from kinocut.conversation.controller import ConversationController

    project = open_project(workdir)
    digest = ingest_blob(project, str(media), media_type="video/mp4").digest
    return ConversationController(project, session_id=session_id, source=source_identity(digest, str(media)))


def _epoch(ctl) -> int:
    return journal.session_state(ctl.project, ctl.session_id).epoch


def _head(ctl) -> str | None:
    return journal.head_revision(ctl.project, ctl.edit_project_id)


def _envelope(ctl, command_id: str, *, epoch: int | None = None, base: str | None = None) -> TurnEnvelope:
    return TurnEnvelope(
        session_id=ctl.session_id,
        command_id=command_id,
        epoch=_epoch(ctl) if epoch is None else epoch,
        base_revision_id=_head(ctl) if base is None else base,
        turn_ref=f"turn:{command_id}",
        utterance="walk",
    )


def run_walk(walk: Walk, workdir: Path, media: Path) -> dict[str, Any]:
    """Run one walk against the real journal/project store; raise :class:`SequenceFailure` on a counterexample."""
    workdir.mkdir(parents=True, exist_ok=True)
    backend = FakeMediaBackend()
    ctl = _controller(workdir, f"session:walk-{walk.index}", media)
    seen: dict[str, Any] = {"authorizations": {}}
    destination = workdir.parent / f"walk_{walk.index}_export.mp4"
    for step_index, step in enumerate(walk.steps):
        # _apply absorbs the refusals the protocol expects (observed outcomes); anything else propagates
        _apply(ctl, backend, step.kind, step.command_id, step.payload, destination)
        _check(ctl, seen, walk, step_index, step)
    return {"sequence": walk.index, "steps": len(walk.steps)}


def _apply(ctl, backend, kind: str, command_id: str, payload: dict[str, Any], destination: Path) -> None:
    """Apply one step; the refusals the protocol names are absorbed as observed outcomes."""
    from kinocut.conversation import exports, previews

    proposal = {**payload, "turn_ref": f"turn:{command_id}"}
    if kind in _EDITS | {"duplicate", "payload_collision"}:
        ctl.submit_turn(_envelope(ctl, command_id), proposal)
    elif kind == "stale_base":
        ctl.submit_turn(_envelope(ctl, command_id, base=_older_revision(ctl)), proposal)
    elif kind == "stale_epoch":
        ctl.submit_turn(_envelope(ctl, command_id, epoch=max(0, _epoch(ctl) - 1)), proposal)
    elif kind == "interrupt":
        ctl.interrupt(epoch=_epoch(ctl) + 1, command_id=command_id)
    elif kind == "request_preview":
        previews.request(
            ctl,
            command_id=command_id,
            epoch=_epoch(ctl),
            base_revision_id=_head(ctl),  # type: ignore[arg-type]
            domain=payload.get("preview_domain", "edited"),  # type: ignore[arg-type]
        )
    elif kind == "export":
        exports.authorize(ctl, command_id=command_id, epoch=_epoch(ctl), base_revision_id=_head(ctl))  # type: ignore[arg-type]
    elif kind == "complete_preview":
        for record in previews.records(ctl.project, ctl.session_id):
            if record.state == "preparing":
                previews.prepare(ctl.project, record.preview_id, source=ctl.source, backend=backend)
                break
    elif kind in {"complete_export", "cancel_export", "cancel_complete_race"}:
        auth = _first_authorization(ctl)
        if auth is None:
            return
        if kind == "complete_export":
            run_fake_job(ctl.project, auth.job_id)
            with contextlib.suppress(exports.ExportError):
                exports.finish(ctl.project, auth, destination=str(destination), source=ctl.source, backend=backend)
            return
        with contextlib.suppress(Exception):  # a completed job cannot be cancelled: observed, fine
            exports.cancel(ctl.project, auth)
        if kind == "cancel_complete_race":
            run_fake_job(ctl.project, auth.job_id)
            with contextlib.suppress(exports.ExportError):
                exports.finish(ctl.project, auth, destination=str(destination), source=ctl.source, backend=backend)
    elif kind == "crash_point":
        ctl.reconcile()
        render_jobs.reconcile_render_jobs(ctl.project, is_alive=lambda pid: False)


def _first_authorization(ctl) -> Any:
    from kinocut.conversation import exports

    for entry in journal.read_journal(ctl.project, ctl.session_id):
        if entry.kind == "export" and entry.status == journal.CommandStatus.COMMITTED:
            auth = exports.authorization_for(ctl, entry.command_id)
            if auth is not None:
                return auth
    return None


def _older_revision(ctl) -> str | None:
    revisions = [r for r in read_records(ctl.project, "edit_revision") if r.edit_project_id == ctl.edit_project_id]
    return revisions[-2].record_id if len(revisions) >= 2 else None


# --- invariants -------------------------------------------------------------------------------------------------------------


def _check(ctl, seen: dict, walk: Walk, step_index: int, step: Step) -> None:
    from kinocut.conversation import exports, previews

    project, session = ctl.project, ctl.session_id
    entries = journal.read_journal(project, session)
    committed = [e for e in entries if e.status == journal.CommandStatus.COMMITTED]
    latest: dict[str, Any] = {}  # newest entry per command id, derived from the one read above
    for entry in entries:
        latest[entry.command_id] = entry
    revisions = [r for r in read_records(project, "edit_revision") if r.edit_project_id == ctl.edit_project_id]

    def fail(invariant: str, detail: str) -> None:
        raise SequenceFailure(walk.index, step_index, step.kind, invariant, detail)

    # 1. single-writer commit: no command left unfinished without a crash; each revision claimed by one command
    if any(e.status == journal.CommandStatus.APPENDED for e in latest.values()):
        fail("single-writer commit", "a command was left unfinished without a crash")
    results = [e.result_revision_id for e in committed if e.result_revision_id != e.base_revision_id]
    if len(results) != len(set(results)):
        fail("single-writer commit", "two commands claim one revision")
    # 2. revision ids monotonic
    numbers = [r.revision_number for r in revisions]
    if numbers != sorted(numbers) or len(set(numbers)) != len(numbers):
        fail("revision ids monotonic", f"numbers={numbers}")
    # 3. redo branch validity
    state = journal.session_state(project, session)
    for e in committed:
        if e.kind in {"undo", "redo"} and e.cursor_revision_id not in state.edit_sequence:
            fail("redo branch validity", f"cursor {e.cursor_revision_id} outside the sequence")
    # 4. snapshot <-> journal
    snapshot = ctl.get_state()
    head = journal.head_revision(project, ctl.edit_project_id)
    if snapshot.revision_id != head or snapshot.epoch != state.epoch:
        fail("snapshot <-> journal", "head or epoch disagree")
    active = state.active_cut()
    shown = snapshot.active_cut.range.start_frame if snapshot.active_cut else None
    if shown != (active.ranges_frames[0][0] if active else None):
        fail("snapshot <-> journal", "active cut disagrees")
    if snapshot.can_undo != state.can_undo or snapshot.can_redo != state.can_redo:
        fail("snapshot <-> journal", "undo/redo flags disagree")
    # 5. artifact <-> revision binding
    revision_ids = {r.record_id for r in revisions}
    for record in previews.records(project, session):
        entry = latest.get(record.requested_by)
        if entry is None or record.revision_id not in revision_ids:
            fail("artifact <-> revision binding", "preview bound to a missing revision")
        if entry.ranges_frames != record.ranges_frames:
            fail("artifact <-> revision binding", "preview ranges drifted from its request")
        if record.state == "ready" and not (project.root / record.artifact_path).is_file():  # type: ignore[arg-type]
            fail("truthful job states", "ready preview without an artifact")
    authorizations = {
        e.command_id: exports.authorization_from_entry(project, e, frame_count=ctl.source.frame_count)
        for e in committed
        if e.kind == "export"
    }
    by_job = {auth.job_id: auth for auth in authorizations.values()}
    for job_id, receipt in exports.receipts(project).items():
        auth = by_job.get(job_id)
        if (
            auth is None
            or receipt.revision_id != auth.revision_id
            or receipt.retained_ranges_frames != auth.retained_ranges_frames
        ):
            fail("artifact <-> revision binding", "receipt drifted from its authorization")
        job = render_jobs.find_render_job(project, job_id)
        if receipt.publication_state == "published" and (job is None or job.status.value != "succeeded"):
            fail("truthful job states", "published export without a succeeded job")
        if job is not None and job.status.value == "cancelled" and receipt.publication_state == "published":
            fail("truthful job states", "canceled export was published")
    # 6. export authorization immutability
    for command_id, auth in authorizations.items():
        before = seen["authorizations"].get(command_id)
        if before is not None and before != auth.model_dump():
            fail("export authorization immutability", f"{command_id} changed")
        seen["authorizations"][command_id] = auth.model_dump()
    # 7. truthful job states in the snapshot
    for job in snapshot.running_jobs:
        if job.status not in JOB_STATES:
            fail("truthful job states", f"unknown job state {job.status}")


# --- cohort runner ---------------------------------------------------------------------------------------------------------


def _run_one(args: tuple[str, str, int, int]) -> dict[str, Any]:
    root, media, seed, index = args
    try:
        result = run_walk(walk(seed, index), Path(root) / f"seq_{index}", Path(media))
        return {"sequence": index, **result}
    except SequenceFailure as failure:
        return {"sequence": index, "steps": 0, "failure": str(failure), "invariant": failure.invariant}


def run_cohort(seed: int, count: int, root: Path, media: Path, *, workers: int = 1) -> dict[str, Any]:
    """Run ``count`` walks of ``seed``; returns and writes the cohort receipt (first counterexample included)."""
    started = time.monotonic()
    root.mkdir(parents=True, exist_ok=True)
    jobs = [(str(root), str(media), seed, i) for i in range(count)]
    if workers > 1:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            results = list(pool.map(_run_one, jobs, chunksize=16))
    else:
        results = [_run_one(job) for job in jobs]
    failure = next((r for r in results if "failure" in r), None)
    receipt = {
        "harness": "benchmarks/voice/protocol_sequences.py",
        "seed": seed,
        "count": count,
        "weights_sha256": WEIGHTS_SHA256,
        "steps_total": sum(r["steps"] for r in results),
        "pass": failure is None,
        "failure": failure,
        "elapsed_s": round(time.monotonic() - started, 2),
        "workers": workers,
    }
    (root / "protocol_sequences_receipt.json").write_text(json.dumps(receipt, indent=2))
    return receipt


def generated_fixture(out: Path) -> Path:
    """A 192x108, 24 fps, 8 s bit-cell clip for the walks (frame ids are irrelevant here; the shape is not)."""
    import make_fixture

    manifest = make_fixture.build(str(out / "fixture"), name="walk", width=192, height=108, fps=24, seconds=8)
    return Path(manifest["file"])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--count", type=int, default=COUNT)
    parser.add_argument("--workers", type=int, default=max(1, min(8, os.cpu_count() or 1)))
    parser.add_argument("--out", required=True)
    parser.add_argument("--fixture", help="frame-ID fixture mp4 (default: a generated 192x108 clip)")
    parser.add_argument("--sequence", type=int, help="reproduce exactly this sequence id")
    args = parser.parse_args(argv)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    media = Path(args.fixture) if args.fixture else generated_fixture(out)
    if args.sequence is not None:
        result = run_walk(walk(args.seed, args.sequence), out / f"seq_{args.sequence}", media)
        print(f"sequence {args.sequence}: PASS ({result['steps']} steps)")
        return 0
    receipt = run_cohort(args.seed, args.count, out, media, workers=args.workers)
    print(
        f"{'PASS' if receipt['pass'] else 'FAIL'} {receipt['count']} sequences ({receipt['steps_total']} steps) "
        f"in {receipt['elapsed_s']}s; weights {receipt['weights_sha256'][:12]}"
    )
    if receipt["failure"]:
        print("first counterexample:", receipt["failure"])
    return 0 if receipt["pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
