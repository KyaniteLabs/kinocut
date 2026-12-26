"""Concurrency and crash-then-interrupt cases for the command journal (review round 2, PR 931).

The journal's whole command sequence runs under the store's existing project lock, so two processes
delivering the same command id serialise instead of racing. These tests run real processes (spawned,
synchronised at a barrier) against one project directory and assert the named invariants: at most
one committed mutation per command id, no shadowed receipt, no duplicate revision — and that a
command left ``appended`` by a crash is never completed once its turn was superseded, even when the
head never moved.
"""

from __future__ import annotations

import multiprocessing

import pytest

from kinocut.projectstore import conversation as journal
from kinocut.projectstore import open_project, read_records
from tests.conversation.test_conversation_journal import SID, SOURCE, controller, submit


def _cut_args(start: int, end: int) -> dict:
    return {"kind": "set_removal", "args": {"range": {"start_frame": start, "end_frame": end}}}


def _worker(project_dir: str, barrier, queue, action: str, kwargs: dict) -> None:
    from kinocut.projectstore import conversation as journal_module

    project = open_project(project_dir)
    common = {"session_id": kwargs["session_id"], "edit_project_id": kwargs["edit_project_id"]}
    barrier.wait(timeout=30)
    try:
        if action == "submit":
            receipt = journal_module.submit_command(
                project,
                source=SOURCE,
                epoch=kwargs["epoch"],
                command_id=kwargs["command_id"],
                base_revision_id=kwargs["base"],
                kind=kwargs["kind"],
                args=kwargs["args"],
                **common,
            )
        else:
            receipts = journal_module.reconcile_session(project, kwargs["edit_project_id"], kwargs["session_id"])
            receipt = (
                receipts[0]
                if receipts
                else journal_module.receipt_for(
                    project, journal_module.latest_commands(project, kwargs["session_id"])[kwargs["command_id"]]
                )
            )
        queue.put(("ok", receipt.model_dump(mode="json") if receipt is not None else None))
    except Exception as exc:  # surfaced to the test, never swallowed
        queue.put(("error", f"{type(exc).__name__}: {exc}"))


def _race(tmp_path, ctl, actions: list[tuple[str, dict]]) -> list[tuple[str, dict | None]]:
    ctx = multiprocessing.get_context("spawn")
    barrier, queue = ctx.Barrier(len(actions)), ctx.Queue()
    procs = []
    for index, (action, kwargs) in enumerate(actions):
        full = {
            "session_id": ctl.session_id,
            "edit_project_id": ctl.edit_project_id,
            "epoch": 1,
            "base": ctl.get_state().revision_id,
            "command_id": f"r{index}",
            "kind": "set_removal",
            "args": {"range": {"start_frame": 53, "end_frame": 77}},
            **kwargs,
        }
        procs.append(ctx.Process(target=_worker, args=(str(tmp_path / "p"), barrier, queue, action, full)))
    for proc in procs:
        proc.start()
    results = [queue.get(timeout=60) for _ in procs]
    for proc in procs:
        proc.join(timeout=60)
        assert proc.exitcode == 0
    return results


def _cut_revisions(project) -> int:
    return sum(1 for r in read_records(project, "edit_revision") if r.operation_ids)


def test_two_processes_delivering_the_same_command_commit_once(tmp_path) -> None:
    ctl = controller(tmp_path)
    same = {"command_id": "same", "args": {"range": {"start_frame": 53, "end_frame": 77}}}
    results = _race(tmp_path, ctl, [("submit", same), ("submit", dict(same))])
    assert [status for status, _ in results] == ["ok", "ok"], results
    receipts = [payload for _, payload in results]
    assert {r["message"] for r in receipts} == {"committed", "recorded outcome"}
    assert len({r["revision_id"] for r in receipts}) == 1 and receipts[0]["outcome"] == "committed"
    assert _cut_revisions(ctl.project) == 1
    entries = [e.status.value for e in journal.read_journal(ctl.project, SID) if e.command_id == "same"]
    assert entries == ["appended", "committed"]


def test_racing_command_id_reuse_never_shadows_the_winning_outcome(tmp_path) -> None:
    ctl = controller(tmp_path)
    first = {"command_id": "duel", "args": {"range": {"start_frame": 53, "end_frame": 77}}}
    second = {"command_id": "duel", "args": {"range": {"start_frame": 54, "end_frame": 78}}}
    results = _race(tmp_path, ctl, [("submit", first), ("submit", second)])
    receipts = [payload for _, payload in results]
    assert sorted(r["outcome"] for r in receipts) == ["committed", "rejected"]
    reuse = next(r for r in receipts if r["outcome"] == "rejected")
    assert reuse["rejection_code"] == "command_id_reuse" and reuse["revision_id"] is None
    winner = next(r for r in receipts if r["outcome"] == "committed")
    assert _cut_revisions(ctl.project) == 1
    assert [e.status.value for e in journal.read_journal(ctl.project, SID) if e.command_id == "duel"] == [
        "appended",
        "committed",
    ]  # the losing payload was never journaled under the taken id
    # afterwards the winner's payload is still the recorded outcome and the other payload is still a reuse
    state = ctl.get_state()
    assert (state.active_cut.range.start_frame, state.active_cut.range.end_frame) == tuple(winner["ranges_frames"][0])
    again = submit(
        ctl,
        "duel",
        kind="set_removal",
        args={"start_frame": state.active_cut.range.start_frame, "end_frame": state.active_cut.range.end_frame},
        base=journal.root_revision(ctl.project, ctl.edit_project_id),
    )
    assert again.receipt.message == "recorded outcome" and again.receipt.revision_id == winner["revision_id"]


def test_racing_different_commands_against_one_base_commit_exactly_one(tmp_path) -> None:
    ctl = controller(tmp_path)
    results = _race(
        tmp_path,
        ctl,
        [
            ("submit", {"command_id": "a", "args": {"range": {"start_frame": 53, "end_frame": 77}}}),
            ("submit", {"command_id": "b", "args": {"range": {"start_frame": 10, "end_frame": 20}}}),
        ],
    )
    receipts = [payload for _, payload in results]
    assert sorted(r["outcome"] for r in receipts) == ["committed", "rejected"]
    assert next(r for r in receipts if r["outcome"] == "rejected")["rejection_code"] == "stale_revision"
    assert _cut_revisions(ctl.project) == 1


def test_crashed_command_then_epoch_advance_with_unchanged_head_never_commits(tmp_path, monkeypatch) -> None:
    ctl = controller(tmp_path)
    root = ctl.get_state().revision_id

    class _Crash(RuntimeError):
        pass

    def crash(*_args, **_kwargs):
        raise _Crash("power loss before the revision")

    monkeypatch.setattr(journal, "compile_repurpose_slice_locked", crash)
    with pytest.raises(_Crash):
        submit(ctl, "late", kind="set_removal", args={"start_frame": 53, "end_frame": 77}, epoch=1, base=root)
    monkeypatch.undo()
    assert [e.status.value for e in journal.read_journal(ctl.project, SID) if e.command_id == "late"] == ["appended"]
    # the user interrupts (a new interpretive turn) before recovery; the head did not move
    ctl.interrupt(epoch=2, command_id="turn2")
    assert ctl.get_state().revision_id == root
    receipts = ctl.reconcile()
    assert len(receipts) == 1 and receipts[0].rejection_code == "superseded_epoch" and receipts[0].revision_id is None
    assert _cut_revisions(ctl.project) == 0
    assert [e.status.value for e in journal.read_journal(ctl.project, SID) if e.command_id == "late"] == [
        "appended",
        "rejected",
    ]
    # a redelivery of the superseded command is answered from the record, never committed
    again = submit(ctl, "late", kind="set_removal", args={"start_frame": 53, "end_frame": 77}, epoch=1, base=root)
    assert again.receipt.rejection_code == "superseded_epoch" and _cut_revisions(ctl.project) == 0
    # a fresh command at the new epoch commits normally
    fresh = submit(ctl, "fresh", kind="set_removal", args={"start_frame": 53, "end_frame": 77}, epoch=2)
    assert fresh.receipt.outcome == "committed" and _cut_revisions(ctl.project) == 1


def test_reconcile_racing_a_redelivery_after_a_crash_finishes_the_command_once(tmp_path, monkeypatch) -> None:
    ctl = controller(tmp_path)
    root = ctl.get_state().revision_id

    class _Crash(RuntimeError):
        pass

    def crash(*_args, **_kwargs):
        raise _Crash("power loss")

    monkeypatch.setattr(journal, "compile_repurpose_slice_locked", crash)
    with pytest.raises(_Crash):
        submit(ctl, "recovered", kind="set_removal", args={"start_frame": 53, "end_frame": 77}, epoch=1, base=root)
    monkeypatch.undo()
    results = _race(
        tmp_path,
        ctl,
        [
            ("reconcile", {"command_id": "recovered", "args": {"range": {"start_frame": 53, "end_frame": 77}}}),
            ("submit", {"command_id": "recovered", "args": {"range": {"start_frame": 53, "end_frame": 77}}}),
        ],
    )
    receipts = [payload for _, payload in results]
    assert all(r is not None and r["outcome"] == "committed" for r in receipts), results
    assert len({r["revision_id"] for r in receipts}) == 1
    assert _cut_revisions(ctl.project) == 1
    assert [e.status.value for e in journal.read_journal(ctl.project, SID) if e.command_id == "recovered"] == [
        "appended",
        "committed",
    ]


def test_taken_ids_are_never_shadowed_by_refusals_or_epoch_records(tmp_path) -> None:
    ctl = controller(tmp_path)
    root = ctl.get_state().revision_id
    committed = submit(ctl, "c1", kind="set_removal", args={"start_frame": 53, "end_frame": 77}, base=root)
    # a controller-decided refusal under the taken id with another payload is a reuse, not a new record
    refused = journal.reject_command(
        ctl.project,
        session_id=SID,
        edit_project_id=ctl.edit_project_id,
        kind="set_removal",
        args={"range": {"start_frame": 10, "end_frame": 20}},
        epoch=1,
        command_id="c1",
        base_revision_id=root,
        code="unsupported_property",
        message="x",
    )
    assert refused.rejection_code == "command_id_reuse"
    # the same refusal payload as a fresh id is journaled once and then answered from the record
    first = journal.reject_command(
        ctl.project,
        session_id=SID,
        edit_project_id=ctl.edit_project_id,
        kind="set_removal",
        args={"range": {"start_frame": 10, "end_frame": 20}},
        epoch=1,
        command_id="c9",
        base_revision_id=root,
        code="unsupported_property",
        message="x",
    )
    again = journal.reject_command(
        ctl.project,
        session_id=SID,
        edit_project_id=ctl.edit_project_id,
        kind="set_removal",
        args={"range": {"start_frame": 10, "end_frame": 20}},
        epoch=1,
        command_id="c9",
        base_revision_id=root,
        code="unsupported_property",
        message="x",
    )
    assert first.rejection_code == "unsupported_property" and again.message == "recorded outcome"
    # an epoch advance re-sent with another epoch under the same id is a reuse, not a second record
    ctl.interrupt(epoch=2, command_id="turn2")
    other = journal.advance_epoch(ctl.project, SID, ctl.edit_project_id, epoch=3, command_id="turn2")
    assert other.rejection_code == "command_id_reuse" and ctl.get_state().epoch == 2
    assert [e.status.value for e in journal.read_journal(ctl.project, SID) if e.command_id == "c1"] == [
        "appended",
        "committed",
    ]
    assert (
        submit(ctl, "c1", kind="set_removal", args={"start_frame": 53, "end_frame": 77}, base=root).receipt.revision_id
        == committed.receipt.revision_id
    )


def test_control_verbs_refuse_a_foreign_session_envelope(tmp_path) -> None:
    from kinocut.contracts.conversation import TurnEnvelope

    from kinocut.projectstore.conversation import CommandRejected

    ctl = controller(tmp_path)
    foreign = TurnEnvelope(session_id="session:other", command_id="x", epoch=1, turn_ref="t", utterance="undo")
    with pytest.raises(CommandRejected) as info:
        ctl.control(foreign, "undo")
    assert info.value.rejection_code == "source_changed"
    assert ctl.get_state().revision_number == 1
    assert SOURCE.frame_count == 384  # the shared synthetic source; no media is rendered in this file
