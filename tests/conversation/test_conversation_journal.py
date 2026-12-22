"""Command journal (V01 contract section 3): fault families 1-3 of VERIFIER_PROTOCOL v1.0 section 7 (17 cases).

Family 1: duplicate command / payload collision / command_id reuse (6) -> at most one committed mutation,
          reuse with a different payload rejected, recorded outcome returned.
Family 2: stale expected revision / late interpretation after epoch advance (6) -> no stale mutation;
          observable stale_revision / superseded_epoch.
Family 3: crash between journal append and revision update (5) -> committed state reconstructed;
          unfinished command reconciled; no duplicate.
No media is rendered here: the journal and revision kernel are exercised on a synthetic source identity.
"""

from __future__ import annotations

import pytest

from kinocut.contracts.conversation import SourceIdentity, TurnEnvelope
from kinocut.conversation.controller import ConversationController
from kinocut.projectstore import conversation as journal
from kinocut.projectstore import open_project, read_records
from kinocut.projectstore.conversation import CREATED_BY

SID = "session:f"
SOURCE = SourceIdentity(
    sha256="sha256:" + "b" * 64,
    width=1920,
    height=1080,
    fps_num=24,
    fps_den=1,
    frame_count=384,
    vcodec="h264",
    pix_fmt="yuv420p",
    acodec="aac",
    sample_rate=48000,
    channels=2,
    rotation=0,
)


def controller(tmp_path, session_id: str = SID, **kwargs) -> ConversationController:
    return ConversationController(
        open_project(tmp_path / "p"), session_id=session_id, source=SOURCE, strict_profile=False, **kwargs
    )


def submit(
    ctl: ConversationController, command_id: str, *, kind: str, args: dict | None = None, epoch: int = 1, base=None
):
    state = ctl.get_state()
    envelope = TurnEnvelope(
        session_id=ctl.session_id,
        command_id=command_id,
        epoch=epoch,
        base_revision_id=state.revision_id if base is None else base,
        turn_ref=f"t:{command_id}",
        utterance=kind,
    )
    if kind in {"undo", "redo"}:
        return ctl.control(envelope, kind)
    proposal = {
        "set_removal": {"operation": "set_removal", "range": args or {"start_frame": 53, "end_frame": 77}},
        "adjust_removal": {"operation": "adjust_removal", **(args or {"end_frame": 78})},
        "clear_removal": {"operation": "clear_removal"},
    }[kind]
    return ctl.submit_turn(envelope, {**proposal, "turn_ref": envelope.turn_ref})


def cut_revision_count(project, cut_id_suffix: str | None = None) -> int:
    return sum(
        1
        for r in read_records(project, "edit_revision")
        if r.operation_ids and (cut_id_suffix is None or r.created_by == CREATED_BY)
    )


def revisions(project) -> list:
    return read_records(project, "edit_revision")


def journal_entries(project, command_id: str) -> list:
    return [e for e in journal.read_journal(project, SID) if e.command_id == command_id]


# --- family 1: duplicate / collision / reuse (6) ----------------------------------------------------


def test_f1_1_duplicate_delivery_returns_the_recorded_outcome_without_a_second_mutation(tmp_path) -> None:
    ctl = controller(tmp_path)
    root = ctl.get_state().revision_id
    first = submit(ctl, "c1", kind="set_removal", base=root)
    again = submit(ctl, "c1", kind="set_removal", base=root)  # the same envelope, delivered twice
    assert again.receipt.message == "recorded outcome"
    assert again.receipt.revision_id == first.receipt.revision_id
    assert cut_revision_count(ctl.project) == 1  # at most one committed mutation


def test_f1_2_three_deliveries_of_one_command_commit_once(tmp_path) -> None:
    ctl = controller(tmp_path)
    root = ctl.get_state().revision_id
    results = [submit(ctl, "c1", kind="set_removal", base=root) for _ in range(3)]
    assert [r.receipt.message for r in results] == ["committed", "recorded outcome", "recorded outcome"]
    assert len({r.snapshot.revision_id for r in results}) == 1
    assert sum(1 for r in revisions(ctl.project) if r.operation_ids) == 1
    assert [e.status for e in journal_entries(ctl.project, "c1")] == ["appended", "committed"]


def test_f1_3_command_id_reuse_with_a_different_payload_is_rejected_and_never_shadows_the_outcome(tmp_path) -> None:
    ctl = controller(tmp_path)
    root = ctl.get_state().revision_id
    first = submit(ctl, "c1", kind="set_removal", base=root)
    reuse = submit(ctl, "c1", kind="set_removal", args={"start_frame": 10, "end_frame": 20}, base=root)
    assert reuse.receipt.outcome == "rejected" and reuse.receipt.rejection_code == "command_id_reuse"
    assert sum(1 for r in revisions(ctl.project) if r.operation_ids) == 1
    # the reuse attempt is not journaled under the taken id, so the original outcome is still the recorded one
    assert [e.status for e in journal_entries(ctl.project, "c1")] == ["appended", "committed"]
    original = submit(ctl, "c1", kind="set_removal", base=root)
    assert original.receipt.revision_id == first.receipt.revision_id


def test_f1_4_payload_collision_on_args_but_different_base_is_a_reuse(tmp_path) -> None:
    ctl = controller(tmp_path)
    submit(ctl, "c1", kind="set_removal")
    head = ctl.get_state().revision_id
    colliding = submit(
        ctl, "c1", kind="set_removal", base=head
    )  # same args, same id, new base => different payload digest
    assert colliding.receipt.rejection_code == "command_id_reuse"
    assert sum(1 for r in revisions(ctl.project) if r.operation_ids) == 1


def test_f1_5_duplicate_after_restart_is_answered_from_the_journal(tmp_path) -> None:
    ctl = controller(tmp_path)
    root = ctl.get_state().revision_id
    first = submit(ctl, "c1", kind="set_removal", base=root)
    restarted = controller(
        tmp_path, edit_project_id=ctl.edit_project_id
    )  # a new process: state rebuilt from records only
    state = restarted.get_state()
    assert state.revision_id == first.snapshot.revision_id and state.active_cut.label == "Cut One"
    replay = submit(restarted, "c1", kind="set_removal", base=root)
    assert replay.receipt.message == "recorded outcome" and replay.receipt.revision_id == first.receipt.revision_id
    assert cut_revision_count(ctl.project) == 1


def test_f1_6_duplicate_of_a_rejected_command_returns_the_same_rejection(tmp_path) -> None:
    ctl = controller(tmp_path)
    first = submit(ctl, "c1", kind="set_removal", args={"start_frame": 0, "end_frame": 384})
    assert first.receipt.rejection_code == "empty_output"
    again = submit(ctl, "c1", kind="set_removal", args={"start_frame": 0, "end_frame": 384})
    assert again.receipt.rejection_code == "empty_output" and again.receipt.message == "recorded outcome"
    assert [e.status for e in journal_entries(ctl.project, "c1")] == ["rejected"]
    assert sum(1 for r in revisions(ctl.project) if r.operation_ids) == 0


def test_interrupt_redelivered_after_a_new_commit_returns_the_recorded_outcome(tmp_path) -> None:
    # review round 1 (R1), beyond the 17 protocol cases: an interrupt carries no base revision, so its
    # digest must not follow the live head; a legitimate retry after another commit is a redelivery
    ctl = controller(tmp_path)
    submit(ctl, "c1", kind="set_removal")
    first = ctl.interrupt(epoch=2, command_id="turn2")
    assert first.outcome == "committed" and first.message == "epoch 2"
    commit = submit(ctl, "c2", kind="adjust_removal", args={"end_frame": 78}, epoch=2)
    assert commit.receipt.outcome == "committed"
    head = ctl.get_state().revision_id
    again = ctl.interrupt(epoch=2, command_id="turn2")
    assert again.outcome == "committed" and again.message == "recorded outcome"
    assert again.rejection_code is None and again.epoch == 2
    state = ctl.get_state()
    assert state.epoch == 2 and state.revision_id == head and state.active_cut.range.end_frame == 78
    assert len(journal_entries(ctl.project, "turn2")) == 1  # one record, no second epoch entry
    assert sum(1 for r in revisions(ctl.project) if r.operation_ids) == 2  # at most one commit per command
    # the control: the same interrupt with another epoch under the taken id is still a payload collision
    other = journal.advance_epoch(ctl.project, SID, ctl.edit_project_id, epoch=3, command_id="turn2")
    assert other.rejection_code == "command_id_reuse" and ctl.get_state().epoch == 2


# --- family 2: stale revision / superseded epoch (6) ------------------------------------------------


def test_f2_1_stale_base_revision_is_refused_with_no_mutation(tmp_path) -> None:
    ctl = controller(tmp_path)
    first = submit(ctl, "c1", kind="set_removal")
    root = journal.root_revision(ctl.project, ctl.edit_project_id)
    late = submit(ctl, "c2", kind="set_removal", args={"start_frame": 10, "end_frame": 20}, base=root)
    assert late.receipt.outcome == "rejected" and late.receipt.rejection_code == "stale_revision"
    assert late.snapshot.revision_id == first.snapshot.revision_id
    assert sum(1 for r in revisions(ctl.project) if r.operation_ids) == 1
    assert [e.status for e in journal_entries(ctl.project, "c2")] == ["rejected"]


def test_f2_2_missing_base_is_stale_when_a_head_exists(tmp_path) -> None:
    ctl = controller(tmp_path)
    result = submit(ctl, "c1", kind="set_removal", base=None)
    # base None is replaced by the helper with the current head; submit a truly base-less envelope instead
    envelope = TurnEnvelope(
        session_id=SID, command_id="c2", epoch=1, base_revision_id=None, turn_ref="t:c2", utterance="set_removal"
    )
    refused = ctl.submit_turn(
        envelope, {"operation": "set_removal", "range": {"start_frame": 5, "end_frame": 9}, "turn_ref": "t:c2"}
    )
    assert refused.receipt.rejection_code == "stale_revision"
    assert refused.snapshot.revision_id == result.snapshot.revision_id


def test_f2_3_unknown_base_revision_is_stale(tmp_path) -> None:
    ctl = controller(tmp_path)
    late = submit(ctl, "c1", kind="set_removal", base="sha256:" + "e" * 64)
    assert late.receipt.rejection_code == "stale_revision"
    assert sum(1 for r in revisions(ctl.project) if r.operation_ids) == 0


def test_f2_4_late_interpretation_after_an_epoch_advance_is_superseded(tmp_path) -> None:
    ctl = controller(tmp_path)
    submit(ctl, "c1", kind="set_removal")
    ctl.interrupt(epoch=2, command_id="turn2")
    late = submit(ctl, "c2", kind="set_removal", args={"start_frame": 10, "end_frame": 20}, epoch=1)
    assert late.receipt.rejection_code == "superseded_epoch"
    assert late.snapshot.epoch == 2
    fresh = submit(ctl, "c3", kind="adjust_removal", args={"end_frame": 80}, epoch=2)
    assert fresh.receipt.outcome == "committed" and fresh.snapshot.active_cut.range.end_frame == 80


def test_f2_5_undo_against_a_stale_base_mutates_nothing(tmp_path) -> None:
    ctl = controller(tmp_path)
    submit(ctl, "c1", kind="set_removal")
    submit(ctl, "c2", kind="adjust_removal", args={"end_frame": 78})
    head_before = ctl.get_state().revision_id
    stale_undo = submit(ctl, "c3", kind="undo", base=journal.root_revision(ctl.project, ctl.edit_project_id))
    assert stale_undo.receipt.rejection_code == "stale_revision"
    assert ctl.get_state().revision_id == head_before and ctl.get_state().active_cut.range.end_frame == 78


def test_f2_6_redo_after_an_epoch_advance_is_refused_as_superseded(tmp_path) -> None:
    ctl = controller(tmp_path)
    submit(ctl, "c1", kind="set_removal")
    submit(ctl, "c2", kind="undo")
    assert ctl.get_state().can_redo
    ctl.interrupt(epoch=3, command_id="turn3")
    late = submit(ctl, "c3", kind="redo", epoch=2)
    assert late.receipt.rejection_code == "superseded_epoch" and late.snapshot.can_redo
    ok = submit(ctl, "c4", kind="redo", epoch=3)
    assert ok.receipt.outcome == "committed" and ok.snapshot.active_cut.label == "Cut One"


# --- family 3: crash between journal append and revision update (5) --------------------------------


class _Crash(RuntimeError):
    pass


def test_f3_1_crash_before_the_revision_is_reconciled_into_exactly_one_commit(tmp_path, monkeypatch) -> None:
    ctl = controller(tmp_path)
    base = ctl.get_state().revision_id

    def crash(*_args, **_kwargs):
        raise _Crash("power loss before append_revision_locked")

    monkeypatch.setattr(journal, "compile_repurpose_slice_locked", crash)
    with pytest.raises(_Crash):
        submit(ctl, "c1", kind="set_removal")
    entries = journal_entries(ctl.project, "c1")
    assert [e.status for e in entries] == ["appended"]  # the durable intent survived
    assert sum(1 for r in revisions(ctl.project) if r.operation_ids) == 0
    monkeypatch.undo()
    receipts = ctl.reconcile()
    assert len(receipts) == 1 and receipts[0].outcome == "committed"
    assert sum(1 for r in revisions(ctl.project) if r.operation_ids) == 1
    assert ctl.get_state().active_cut.label == "Cut One"
    # a redelivery now is answered from the journal, not committed again
    replay = ctl.project and submit(ctl, "c1", kind="set_removal", base=base)
    assert replay.receipt.message == "recorded outcome" and replay.receipt.revision_id == receipts[0].revision_id
    assert sum(1 for r in revisions(ctl.project) if r.operation_ids) == 1
    assert [e.status for e in journal_entries(ctl.project, "c1")] == ["appended", "committed"]


def test_f3_2_crash_after_the_revision_but_before_the_committed_entry(tmp_path, monkeypatch) -> None:
    ctl = controller(tmp_path)
    real_append = journal._append

    def crash_on_commit(project, fields, supersedes=None):
        if fields.get("status") == "committed" and fields.get("command_id") == "c1":
            raise _Crash("power loss after append_revision")
        return real_append(project, fields, supersedes)

    monkeypatch.setattr(journal, "_append", crash_on_commit)
    with pytest.raises(_Crash):
        submit(ctl, "c1", kind="set_removal")
    assert sum(1 for r in revisions(ctl.project) if r.operation_ids) == 1  # the revision did land
    assert [e.status for e in journal_entries(ctl.project, "c1")] == ["appended"]
    monkeypatch.setattr(journal, "_append", real_append)
    receipts = ctl.reconcile()
    assert receipts[0].outcome == "committed"
    assert sum(1 for r in revisions(ctl.project) if r.operation_ids) == 1  # found, not re-committed
    assert [e.status for e in journal_entries(ctl.project, "c1")] == ["appended", "committed"]


def test_f3_3_crash_during_an_undo_is_completed_by_reconciliation(tmp_path, monkeypatch) -> None:
    ctl = controller(tmp_path)
    submit(ctl, "c1", kind="set_removal")
    submit(ctl, "c2", kind="adjust_removal", args={"end_frame": 78})
    head_before = ctl.get_state().revision_id

    def crash(*_args, **_kwargs):
        raise _Crash("power loss before the undo revision")

    monkeypatch.setattr(journal, "redo_locked", crash)
    with pytest.raises(_Crash):
        submit(ctl, "c3", kind="undo")
    monkeypatch.undo()
    receipts = ctl.reconcile()
    assert receipts[0].outcome == "committed" and receipts[0].kind == "undo"
    state = ctl.get_state()
    assert state.active_cut.range.end_frame == 77 and state.can_redo and state.revision_id != head_before
    assert len(revisions(ctl.project)) == 4  # root, cut, adjust, undo replay: no duplicate from the retry


def test_f3_4_crash_after_an_undo_revision_marks_it_committed_without_a_second_undo(tmp_path, monkeypatch) -> None:
    ctl = controller(tmp_path)
    submit(ctl, "c1", kind="set_removal")
    real_append = journal._append

    def crash_on_commit(project, fields, supersedes=None):
        if fields.get("status") == "committed" and fields.get("kind") == "undo":
            raise _Crash("power loss after the undo revision")
        return real_append(project, fields, supersedes)

    monkeypatch.setattr(journal, "_append", crash_on_commit)
    with pytest.raises(_Crash):
        submit(ctl, "c2", kind="undo")
    before = len(revisions(ctl.project))
    monkeypatch.setattr(journal, "_append", real_append)
    receipts = ctl.reconcile()
    assert receipts[0].outcome == "committed" and receipts[0].kind == "undo"
    assert len(revisions(ctl.project)) == before  # found, not replayed
    assert ctl.get_state().active_cut is None and ctl.get_state().can_redo


def test_f3_5_crash_then_the_head_moved_on_closes_the_command_as_stale_without_a_duplicate(
    tmp_path, monkeypatch
) -> None:
    ctl = controller(tmp_path)
    other = ConversationController(
        ctl.project, session_id=SID, source=SOURCE, edit_project_id=ctl.edit_project_id, strict_profile=False
    )

    def crash(*_args, **_kwargs):
        raise _Crash("power loss")

    monkeypatch.setattr(journal, "compile_repurpose_slice_locked", crash)
    with pytest.raises(_Crash):
        submit(ctl, "c1", kind="set_removal")
    monkeypatch.undo()  # the kernel works again; the crashed command is still only "appended"
    # another writer commits against the same head meanwhile
    moved = submit(other, "c9", kind="set_removal", args={"start_frame": 10, "end_frame": 20})
    assert moved.receipt.outcome == "committed"
    receipts = ctl.reconcile()
    assert receipts[0].outcome == "rejected" and receipts[0].rejection_code == "stale_revision"
    assert sum(1 for r in revisions(ctl.project) if r.operation_ids) == 1  # only the other writer's cut
    retry = submit(ctl, "c1b", kind="set_removal", args={"start_frame": 53, "end_frame": 77})
    assert retry.receipt.outcome == "committed" and retry.snapshot.active_cut.label == "Cut Two"
    assert sum(1 for r in revisions(ctl.project) if r.operation_ids) == 2
