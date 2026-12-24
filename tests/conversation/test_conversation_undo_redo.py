"""Undo/redo create new revisions with stable cut ids and labels; a new edit clears the redo branch (AC5)."""

from __future__ import annotations

import pytest

from kinocut.contracts.conversation import TurnEnvelope
from kinocut.conversation.controller import ConversationController
from kinocut.errors import MCPVideoError
from kinocut.projectstore import conversation as journal
from kinocut.projectstore import read_records
from kinocut.projectstore.edit_projects import redo
from tests.conversation._support import controller as make_controller
from tests.conversation._support import cut, small_fixture, turn


def revisions(project) -> list:
    return read_records(project, "edit_revision")


def control(ctl: ConversationController, command_id: str, verb: str):
    state = ctl.get_state()
    envelope = TurnEnvelope(
        session_id=ctl.session_id,
        command_id=command_id,
        epoch=1,
        base_revision_id=state.revision_id,
        turn_ref=f"turn:{command_id}",
        utterance=verb,
    )
    return ctl.control(envelope, verb)


def test_undo_redo_are_forward_revisions_with_stable_cut_identity(tmp_path) -> None:
    media, _ = small_fixture(tmp_path / "fx")
    ctl = make_controller(tmp_path / "p", media, session_id="session:undo")
    first = cut(ctl, "c1", 53, 77)
    cut_one = first.snapshot.active_cut
    assert cut_one.label == "Cut One"
    adjusted = turn(ctl, "c2", {"operation": "adjust_removal", "end_frame": 78})
    assert adjusted.snapshot.active_cut.cut_id == cut_one.cut_id and adjusted.snapshot.active_cut.label == "Cut One"
    assert adjusted.snapshot.active_cut.range.end_frame == 78

    undone = control(ctl, "c3", "undo")
    assert undone.receipt.outcome == "committed" and undone.receipt.kind == "undo"
    active = undone.snapshot.active_cut
    assert (
        active.cut_id == cut_one.cut_id and active.label == "Cut One" and active.range.end_frame == 77
    )  # the state before the adjust
    assert undone.snapshot.can_redo and undone.snapshot.can_undo

    redone = control(ctl, "c4", "redo")
    assert redone.receipt.outcome == "committed"
    assert redone.snapshot.active_cut.cut_id == cut_one.cut_id and redone.snapshot.active_cut.range.end_frame == 78
    assert not redone.snapshot.can_redo and redone.snapshot.can_undo

    # every move is a new immutable revision; ids never move backward; a replay carries the same operation id
    ops = [r.operation_ids for r in revisions(ctl.project)]
    assert len(ops) == 5  # root, cut, adjust, undo, redo
    assert ops[1] == ops[3] == (first.receipt.operation_id,)
    assert ops[2] == ops[4] == (adjusted.receipt.operation_id,)
    assert [r.revision_number for r in revisions(ctl.project)] == [1, 2, 3, 4, 5]


def test_undo_to_the_root_leaves_no_cut_and_redo_restores_it(tmp_path) -> None:
    media, _ = small_fixture(tmp_path / "fx")
    ctl = make_controller(tmp_path / "p", media, session_id="session:root")
    cut(ctl, "c1", 53, 77)
    undone = control(ctl, "c2", "undo")
    assert undone.snapshot.active_cut is None and undone.snapshot.can_redo and not undone.snapshot.can_undo
    assert revisions(ctl.project)[-1].operation_ids == ()  # the root state, re-pinned as a new revision
    redone = control(ctl, "c3", "redo")
    assert redone.snapshot.active_cut.label == "Cut One" and redone.snapshot.active_cut.range.start_frame == 53


def test_a_different_removal_after_undo_gets_a_new_id_and_the_next_label_and_clears_redo(tmp_path) -> None:
    media, _ = small_fixture(tmp_path / "fx")
    ctl = make_controller(tmp_path / "p", media, session_id="session:labels")
    first = cut(ctl, "c1", 53, 77)
    control(ctl, "c2", "undo")
    assert ctl.get_state().can_redo
    second = cut(ctl, "c3", 54, 78)
    two = second.snapshot.active_cut
    assert two.label == "Cut Two" and two.cut_id != first.snapshot.active_cut.cut_id
    assert not second.snapshot.can_redo  # the redo branch was cleared by the new edit
    assert control(ctl, "c4", "redo").receipt.rejection_code == "not_redoable"
    # labels are never recycled: a third distinct removal after two undos is Cut Three
    control(ctl, "c5", "undo")
    control(ctl, "c6", "undo")
    third = cut(ctl, "c7", 10, 20)
    assert third.snapshot.active_cut.label == "Cut Three"
    labels = [
        e.label for e in journal.read_journal(ctl.project, "session:labels") if e.status == "committed" and e.label
    ]
    assert labels == ["Cut One", "Cut Two", "Cut Three"]


def test_clear_removal_retires_the_cut_and_the_next_removal_is_a_new_cut(tmp_path) -> None:
    media, _ = small_fixture(tmp_path / "fx")
    ctl = make_controller(tmp_path / "p", media, session_id="session:clear")
    cut(ctl, "c1", 53, 77)
    cleared = turn(ctl, "c2", {"operation": "clear_removal"})
    assert cleared.receipt.outcome == "committed" and cleared.snapshot.active_cut is None
    assert cleared.snapshot.can_undo and not cleared.snapshot.can_redo
    asked = turn(ctl, "c3", {"operation": "adjust_removal", "end_frame": 60})
    assert asked.outcome == "clarification" and asked.clarification.reason_code == "ambiguous_reference"
    assert ctl.get_state().active_cut is None
    assert cut(ctl, "c4", 53, 77).snapshot.active_cut.label == "Cut Two"


def test_kernel_redo_replays_recorded_operations_and_refuses_stale_or_foreign_revisions(tmp_path) -> None:
    media, _ = small_fixture(tmp_path / "fx")
    ctl = make_controller(tmp_path / "p", media, session_id="session:kernel")
    first = cut(ctl, "c1", 53, 77)
    head = ctl.get_state().revision_id
    with pytest.raises(MCPVideoError):
        redo(ctl.project, ctl.edit_project_id, replayed_revision_id="sha256:" + "0" * 64, base_revision_id=head)
    with pytest.raises(MCPVideoError):
        redo(
            ctl.project,
            ctl.edit_project_id,
            replayed_revision_id=first.receipt.revision_id,
            base_revision_id=journal.root_revision(ctl.project, ctl.edit_project_id),
        )
    replayed = redo(
        ctl.project, ctl.edit_project_id, replayed_revision_id=first.receipt.revision_id, base_revision_id=head
    )
    assert replayed.operation_ids == (first.receipt.operation_id,) and replayed.revision_number == 3
