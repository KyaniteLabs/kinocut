"""Controller (contract sections 3-5): proposals, references, edited-time mapping, clarifications, profile gate, wire records."""

from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from kinocut.contracts.adapter import parse_record_json
from kinocut.contracts.conversation import (
    CONTRACT_VERSION,
    Clarification,
    CommandReceipt,
    ConversationCommandRecord,
    EditProposal,
    SessionSnapshot,
    SourceIdentity,
    TurnEnvelope,
    TurnResult,
)
from kinocut.conversation import context
from kinocut.projectstore.conversation import CommandRejected
from tests.conversation._support import controller as make_controller
from tests.conversation._support import cut, small_fixture, turn


def test_snapshot_is_authoritative_and_reconstructible_from_descriptors(tmp_path) -> None:
    media, _manifest = small_fixture(tmp_path / "fx")
    ctl = make_controller(tmp_path / "p", media, session_id="session:snap")
    empty = ctl.get_state()
    assert empty.active_cut is None and empty.revision_number == 1 and not empty.can_undo and not empty.can_redo
    assert empty.source.frame_count == 192 and empty.epoch == 0
    assert set(empty.allowed_operations) == {
        "set_removal",
        "adjust_removal",
        "clear_removal",
        "request_preview",
        "export",
    }
    result = cut(ctl, "c1", 53, 77)
    snap = result.snapshot
    assert snap.active_cut.label == "Cut One" and (
        snap.active_cut.range.start_frame,
        snap.active_cut.range.end_frame,
    ) == (53, 77)
    assert snap.revision_id == result.receipt.revision_id and snap.revision_number == 2 and snap.can_undo
    # rebuild from the durable records only (a new controller over the same project): same cut, same ids
    from kinocut.conversation.controller import ConversationController
    from kinocut.projectstore import ingest_blob, open_project
    from kinocut.conversation.compiler import source_identity

    project = open_project(tmp_path / "p")
    digest = ingest_blob(project, str(media), media_type="video/mp4").digest
    rebuilt = ConversationController(
        project,
        session_id="session:snap",
        source=source_identity(digest, str(media)),
        edit_project_id=ctl.edit_project_id,
        strict_profile=False,
    )
    state = rebuilt.get_state()
    assert (
        state.active_cut == snap.active_cut
        and state.revision_id == snap.revision_id
        and state.can_undo
        and not state.can_redo
    )


def test_that_cut_resolves_to_the_single_active_cut_and_unknown_refs_clarify(tmp_path) -> None:
    media, _ = small_fixture(tmp_path / "fx")
    ctl = make_controller(tmp_path / "p", media, session_id="session:refs")
    assert context.resolve_cut_ref(None, "that cut") == "none"
    assert context.resolve_cut_ref(None, None) == "none"
    cut(ctl, "c1", 53, 77)
    active = ctl.get_state().active_cut
    for ref in (None, "", "that cut", "This Cut", active.cut_id, "cut one", "Cut One"):
        assert context.resolve_cut_ref(active, ref) == "match", ref
    assert context.resolve_cut_ref(active, "cut two") == "ambiguous_reference"
    # a clear aimed at a label that is not active asks instead of clearing the active cut
    question = turn(ctl, "c2", {"operation": "clear_removal", "cut_ref": "cut two"})
    assert question.outcome == "clarification" and question.clarification.reason_code == "ambiguous_reference"
    assert question.receipt is None and ctl.get_state().active_cut is not None  # nothing mutated


def test_adjust_without_a_cut_asks_for_a_range(tmp_path) -> None:
    media, _ = small_fixture(tmp_path / "fx")
    ctl = make_controller(tmp_path / "p", media, session_id="session:noadj")
    result = turn(ctl, "c1", {"operation": "adjust_removal", "end_frame": 60})
    assert result.outcome == "clarification" and result.clarification.reason_code == "ambiguous_reference"
    assert ctl.get_state().revision_number == 1


def test_edited_times_map_against_the_active_cut_and_the_junction_asks(tmp_path) -> None:
    media, _ = small_fixture(tmp_path / "fx")
    ctl = make_controller(tmp_path / "p", media, session_id="session:edited")
    # without a cut, edited time is original time
    assert context.map_edited_to_original(
        context.FrameRange(start_frame=10, end_frame=20), None, 192
    ) == context.FrameRange(start_frame=10, end_frame=20)
    cut(ctl, "c1", 53, 77)  # 24 frames removed; edited frames >= 53 shift by +24
    active = ctl.get_state().active_cut
    assert context.map_edited_to_original(
        context.FrameRange(start_frame=10, end_frame=20), active, 192
    ) == context.FrameRange(start_frame=10, end_frame=20)
    after = context.map_edited_to_original(context.FrameRange(start_frame=60, end_frame=70), active, 192)
    assert (after.start_frame, after.end_frame) == (84, 94)
    spanning = context.map_edited_to_original(context.FrameRange(start_frame=40, end_frame=60), active, 192)
    assert (spanning.start_frame, spanning.end_frame) == (40, 84)  # one contiguous removal containing the old one
    assert (
        context.map_edited_to_original(context.FrameRange(start_frame=53, end_frame=60), active, 192)
        == "ambiguous_junction"
    )
    assert (
        context.map_edited_to_original(context.FrameRange(start_frame=40, end_frame=53), active, 192)
        == "ambiguous_junction"
    )
    assert (
        context.map_edited_to_original(context.FrameRange(start_frame=180, end_frame=193), active, 192)
        == "range_beyond_source"
    )
    # through the controller: an edited-time proposal lands on original frames in the kernel
    result = turn(
        ctl, "c2", {"operation": "set_removal", "range": {"start_frame": 60, "end_frame": 70}}, time_domain="edited"
    )
    assert result.receipt.outcome == "committed" and (
        result.snapshot.active_cut.range.start_frame,
        result.snapshot.active_cut.range.end_frame,
    ) == (84, 94)
    junction = turn(
        ctl, "c3", {"operation": "set_removal", "range": {"start_frame": 84, "end_frame": 90}}, time_domain="edited"
    )
    assert junction.outcome == "clarification" and junction.clarification.reason_code == "ambiguous_junction"
    assert junction.clarification.options == ("before the cut", "after the cut")


def test_clarification_caps_hold_the_last_committed_state(tmp_path) -> None:
    media, _ = small_fixture(tmp_path / "fx")
    ctl = make_controller(tmp_path / "p", media, session_id="session:cap")
    cut(ctl, "c1", 53, 77)
    head = ctl.get_state().revision_id
    # edited frame 53 is the junction of the active cut: every attempt asks, none mutates
    results = [
        turn(
            ctl,
            f"c{i}",
            {"operation": "set_removal", "range": {"start_frame": 53, "end_frame": 60}},
            time_domain="edited",
        )
        for i in range(2, 7)
    ]
    assert all(r.outcome == "clarification" for r in results)
    assert [r.clarification.retry_allowance_remaining for r in results] == [2, 1, 0, 0, 0]
    assert (
        results[2].clarification.reason_code == "stale_context"
        and results[-1].clarification.reason_code == "stale_context"
    )
    assert ctl.get_state().revision_id == head and ctl.get_state().active_cut.range.start_frame == 53
    assert ctl.get_state().active_clarification.reason_code == "stale_context"
    # a committed turn resets the per-request counter but the episode cap stays exhausted for this build
    from kinocut.conversation.controller import MAX_CLARIFICATIONS_PER_EPISODE

    assert MAX_CLARIFICATIONS_PER_EPISODE == 3


def test_preview_and_export_proposals_are_refused_as_not_in_this_build_without_mutation(tmp_path) -> None:
    media, _ = small_fixture(tmp_path / "fx")
    ctl = make_controller(tmp_path / "p", media, session_id="session:v04")
    for op in ("request_preview", "export"):
        result = turn(ctl, f"c-{op}", {"operation": op})
        assert result.outcome == "unsupported" and "V04" in result.message and result.receipt is None
    assert ctl.get_state().revision_number == 1


def test_malformed_and_foreign_proposals_are_unsupported_not_mutations(tmp_path) -> None:
    media, _ = small_fixture(tmp_path / "fx")
    ctl = make_controller(tmp_path / "p", media, session_id="session:bad")
    bad = turn(
        ctl, "c1", {"operation": "set_removal", "range": {"start_frame": 10, "end_frame": 20}, "start": 0}
    )  # unknown field
    assert bad.outcome == "unsupported" and "typed operation" in bad.message
    with pytest.raises(ValidationError):
        EditProposal(operation="remove_when_dog_enters")
    with pytest.raises(ValidationError):
        EditProposal(operation="set_removal", range={"start_frame": 10, "end_frame": 20}, turn_ref="t", cut_ref="x")
    with pytest.raises(ValidationError):
        EditProposal(operation="adjust_removal", turn_ref="t")  # neither start nor end
    with pytest.raises(ValidationError):
        EditProposal(operation="export", range={"start_frame": 1, "end_frame": 2}, turn_ref="t")
    foreign = TurnEnvelope(session_id="session:other", command_id="x", epoch=1, turn_ref="t", utterance="u")
    with pytest.raises(CommandRejected) as info:
        ctl.submit_turn(foreign, {"operation": "clear_removal", "turn_ref": "t"})
    assert info.value.rejection_code == "source_changed"
    assert ctl.get_state().revision_number == 1


def test_strict_profile_names_the_unsupported_property_before_any_mutation(tmp_path) -> None:
    media, _ = small_fixture(tmp_path / "fx")
    ctl = make_controller(tmp_path / "p", media, session_id="session:strict", strict_profile=True)
    assert ctl.unsupported_properties  # a 192x108 8 s clip is outside the qualified profile
    result = cut(ctl, "c1", 53, 77)
    assert result.outcome == "unsupported" and result.receipt.rejection_code == "unsupported_property"
    assert "duration" in result.message and "1920x1080" in result.message
    assert ctl.get_state().revision_number == 1
    # the refusal is journaled, so a redelivery is answered from the record and never mutates
    again = cut(ctl, "c1", 53, 77)
    assert again.receipt.message == "recorded outcome" and ctl.get_state().revision_number == 1


def test_stop_and_help_verbs_never_touch_state(tmp_path) -> None:
    media, _ = small_fixture(tmp_path / "fx")
    ctl = make_controller(tmp_path / "p", media, session_id="session:verbs")
    for verb in ("stop_talking", "stop_playback", "help", "use_original_times"):
        state = ctl.get_state()
        env = TurnEnvelope(
            session_id=ctl.session_id,
            command_id=f"v-{verb}",
            epoch=1,
            base_revision_id=state.revision_id,
            turn_ref=f"t-{verb}",
            utterance=verb,
        )
        result = ctl.control(env, verb)
        assert result.outcome == "control_result" and result.receipt is None and result.snapshot == state


def test_contract_records_round_trip_the_wire_and_reject_unknown_fields() -> None:
    source = SourceIdentity(
        sha256="sha256:" + "c" * 64,
        width=1080,
        height=1920,
        fps_num=30,
        fps_den=1,
        frame_count=900,
        vcodec="h264",
        pix_fmt="yuv420p",
        acodec="aac",
        sample_rate=48000,
        channels=1,
        rotation=90,
    )
    envelope = TurnEnvelope(
        session_id="session:wire",
        command_id="c1",
        epoch=1,
        base_revision_id="sha256:" + "d" * 64,
        turn_ref="t1",
        utterance="cut two to three",
    )
    proposal = EditProposal(operation="set_removal", range={"start_frame": 60, "end_frame": 90}, turn_ref="t1")
    receipt = CommandReceipt(
        session_id="session:wire",
        command_id="c1",
        payload_digest="sha256:" + "e" * 64,
        kind="set_removal",
        epoch=1,
        outcome="rejected",
        rejection_code="stale_revision",
    )
    snapshot = SessionSnapshot(
        session_id="session:wire", epoch=1, source=source, revision_id="sha256:" + "d" * 64, revision_number=4
    )
    result = TurnResult(turn_ref="t1", outcome="error", snapshot=snapshot, receipt=receipt, message="stale")
    for model, record in (
        (TurnEnvelope, envelope),
        (EditProposal, proposal),
        (CommandReceipt, receipt),
        (SessionSnapshot, snapshot),
        (TurnResult, result),
    ):
        decoded = parse_record_json(model, json.dumps(record.model_dump(mode="json")))
        assert decoded == record and decoded.contract_version == CONTRACT_VERSION == 1
    with pytest.raises(ValidationError):
        TurnEnvelope(**{**envelope.model_dump(), "revision_id": "sha256:" + "a" * 64})  # the model never supplies ids
    with pytest.raises(ValidationError):
        CommandReceipt(**{**receipt.model_dump(), "outcome": "committed"})  # committed with a rejection code
    with pytest.raises(ValidationError):
        CommandReceipt(**{**receipt.model_dump(), "rejection_code": "made_up"})
    with pytest.raises(ValidationError):
        Clarification(question_id="q", reason_code="vibe", question="?", retry_allowance_remaining=1)
    with pytest.raises(ValidationError):
        ConversationCommandRecord(
            record_kind="conversation_command",
            project_id="project:" + "a" * 64,
            created_by="tool:conversation",
            session_id="session:wire",
            edit_project_id="edit_project:" + "b" * 64,
            command_id="c",
            payload_digest="sha256:" + "e" * 64,
            kind="set_removal",
            epoch=1,
            status="committed",
        )
    with pytest.raises(ValidationError):  # a removal entry stores its full descriptor, not only its hash
        ConversationCommandRecord(
            record_kind="conversation_command",
            project_id="project:" + "a" * 64,
            created_by="tool:conversation",
            session_id="session:wire",
            edit_project_id="edit_project:" + "b" * 64,
            command_id="c",
            payload_digest="sha256:" + "e" * 64,
            kind="set_removal",
            epoch=1,
            status="appended",
            base_revision_id="sha256:" + "d" * 64,
        )
