"""Session semantics beyond the recorded scenarios: clarification caps, epoch rules, speech, adapter validation."""

from __future__ import annotations

import pytest

from kinocut.conversation.controller import MAX_CLARIFICATIONS_PER_EPISODE, MAX_CLARIFICATIONS_PER_REQUEST
from kinocut.contracts.conversation import EditProposal, TurnEnvelope, TurnResult
from kinocut.voice.providers import AsrEvent, EchoGuard, SpeechUnavailable, TranscriptFinalizer
from kinocut.voice.session import COMMAND_OPS, ConversationCommandError, VoiceSession

from tests.voice._support import FakeTts, cut_range

SIX_TO_EIGHT = (144, 192)


# -- clarification caps (contract §3: <= 2 per request, <= 3 per episode) --------------------------------------


def test_two_clarifications_in_one_request_then_a_stale_context_reformulation(make_session) -> None:
    """Within one request (the same open question), a second ambiguous answer is judged; the third is a stale stop."""
    session: VoiceSession = make_session()
    session.turn("remove that bit", at=1.0, speak=False)  # clarification 1 (ambiguous_reference)
    second = session.turn("remove 5 seconds", at=2.0, speak=False)  # answer that cannot be placed: clarification 2
    assert (
        second.outcome == "clarification" and second.snapshot.active_clarification.reason_code == "ambiguous_reference"
    )
    third = session.turn("remove 6 seconds", at=3.0, speak=False)
    assert third.outcome == "clarification"
    assert third.snapshot.active_clarification.reason_code == "stale_context", "the cap turns into a reformulation ask"
    assert third.snapshot.active_cut is None and third.snapshot.revision_number == 1, "state preserved throughout"


def test_clarification_caps_request_then_episode(make_session) -> None:
    """Answers keep the question's epoch, so the request cap (2) fires first; a new request then hits the episode cap (3)."""
    session: VoiceSession = make_session()
    reasons = []
    for at, text in enumerate(["remove that bit", "remove 5 seconds", "remove 6 seconds", "remove that bit"], start=1):
        turn = session.turn(text, at=float(at), speak=False)
        reasons.append(turn.snapshot.active_clarification.reason_code)
    assert reasons == ["ambiguous_reference", "ambiguous_reference", "stale_context", "stale_context"]
    assert MAX_CLARIFICATIONS_PER_REQUEST == 2 and MAX_CLARIFICATIONS_PER_EPISODE == 3


def test_the_controller_and_the_session_share_one_cap_implementation(make_session) -> None:
    session: VoiceSession = make_session()
    envelope = TurnEnvelope(
        session_id=session.session_id,
        command_id="x",
        epoch=1,
        base_revision_id=None,
        turn_ref="t",
        utterance="remove that bit",
    )
    results = []
    for _ in range(MAX_CLARIFICATIONS_PER_EPISODE + 1):
        session.controller.interrupt(epoch=2, command_id=f"i{len(results)}")  # a fresh request each time
        results.append(session.controller.clarify(envelope, "ambiguous_reference", "Which seconds?"))
    assert [turn.snapshot.active_clarification.reason_code for turn in results][-1] == "stale_context"


# -- epoch rules: what advances, what never cancels ------------------------------------------------------------


def test_control_verbs_never_advance_the_epoch_or_touch_the_journal(make_session) -> None:
    session: VoiceSession = make_session()
    first = session.turn("remove seconds six through eight", at=1.0, speak=False)
    epoch, revision = first.snapshot.epoch, first.snapshot.revision_number
    verbs = ["status", "help", "stop talking", "use edited times", "use original times", "stop playback"]
    for at, text in enumerate(verbs, start=2):
        result = session.turn(text, at=float(at), speak=False)
        assert result.outcome == "control_result" and result.receipt is None, text
        assert result.snapshot.epoch == epoch and result.snapshot.revision_number == revision, text
        assert cut_range(result) == SIX_TO_EIGHT


def test_undo_and_redo_keep_the_epoch_and_report_committed_receipts(make_session) -> None:
    session: VoiceSession = make_session()
    first = session.turn("remove seconds six through eight", at=1.0, speak=False)
    undone = session.turn("undo", at=2.0, speak=False)
    redone = session.turn("redo", at=3.0, speak=False)
    assert undone.snapshot.epoch == redone.snapshot.epoch == first.snapshot.epoch
    assert undone.outcome == redone.outcome == "control_result"
    assert undone.receipt.kind == "undo" and redone.receipt.kind == "redo"
    assert cut_range(redone) == SIX_TO_EIGHT


def test_a_new_request_advances_the_epoch_but_an_answer_does_not(make_session) -> None:
    session: VoiceSession = make_session()
    question = session.turn("remove that bit", at=1.0, speak=False)
    answer = session.turn("remove seconds six through eight", at=2.0, speak=False)
    assert answer.outcome == "proposal" and answer.snapshot.active_clarification is None, "answered questions close"
    assert answer.snapshot.epoch == question.snapshot.epoch, "an answer stays in the question's epoch"
    fresh = session.turn("remove seconds 2 to 3", at=3.0, speak=False)
    assert fresh.snapshot.epoch == question.snapshot.epoch + 1, "a new request supersedes earlier turns"


def test_a_second_cut_while_one_is_active_is_refused_with_the_state_preserved(make_session) -> None:
    session: VoiceSession = make_session()
    first = session.turn("remove seconds six through eight", at=1.0, speak=False)
    refused = session.turn("also remove 4 to 5 seconds", at=2.0, speak=False)
    assert (
        refused.outcome == "clarification" and refused.snapshot.active_clarification.reason_code == "unsupported_scope"
    )
    assert refused.snapshot.revision_number == first.snapshot.revision_number and cut_range(refused) == SIX_TO_EIGHT


def test_adjust_and_clear_run_through_the_controller_with_cut_refs(make_session) -> None:
    session: VoiceSession = make_session()
    session.turn("remove seconds six through eight", at=1.0, speak=False)
    moved = session.turn("shorten the start to two seconds", at=2.0, speak=False)
    assert moved.outcome == "proposal" and cut_range(moved) == (48, 192)
    cleared = session.turn("clear the cut", at=3.0, speak=False)
    assert cleared.outcome == "proposal" and cleared.snapshot.active_cut is None
    nothing = session.turn("clear the cut", at=4.0, speak=False)
    assert nothing.outcome == "unsupported" and nothing.message == "There is no cut to clear."


def test_an_adjustment_that_inverts_the_cut_asks_instead_of_crashing(make_session) -> None:
    session: VoiceSession = make_session()
    first = session.turn("remove seconds 2 to 3", at=1.0, speak=False)
    assert cut_range(first) == (48, 72)
    inverted = session.turn("move the start to 5 seconds", at=2.0, speak=False)
    assert inverted.outcome == "clarification"
    assert inverted.snapshot.active_clarification.reason_code == "conflicting_instructions"
    assert cut_range(inverted) == (48, 72), "state preserved"


def test_an_out_of_range_amount_is_refused_by_the_journal_with_a_code(make_session) -> None:
    session: VoiceSession = make_session()
    result = session.turn("remove twelve no twenty minutes", at=1.0, speak=False)
    assert result.outcome == "error" and result.receipt.rejection_code == "range_beyond_source"
    assert result.snapshot.active_cut is None and result.snapshot.revision_number == 1


# -- speech ----------------------------------------------------------------------------------------------------


def test_spoken_lines_are_short_and_never_contain_frames_or_ids(make_session) -> None:
    tts = FakeTts()
    session: VoiceSession = make_session(tts=tts)
    session.turn("remove seconds six through eight", at=1.0)
    session.turn("status", at=20.0)
    session.turn("undo", at=30.0)
    session.turn("remove that bit", at=40.0)
    assert tts.lines == [
        "Removed seconds 6 to 8.",
        "Cut One removes seconds 6 to 8. You can undo.",
        "Undone.",
        "Which seconds do you mean? Say the range, like seconds six through eight.",
    ]
    for line in tts.lines:
        assert "cut:" not in line and "sha256" not in line and "frame" not in line and len(line) < 200


def test_stop_talking_mutes_until_a_direct_question_and_ends_the_echo_window(make_session) -> None:
    tts = FakeTts()
    session: VoiceSession = make_session(tts=tts)
    session.turn("remove seconds six through eight", at=1.0)
    assert session._active_speech
    quiet = session.turn("stop talking", at=3.0)
    assert session.muted and quiet.message == "" and session._active_speech == []
    assert len(tts.lines) == 1, "the mute took effect at once"
    session.turn("remove seconds 2 to 3", at=4.0)
    assert len(tts.lines) == 1, "muted: a committed edit is not announced"
    status = session.turn("status", at=5.0)
    assert status.message.startswith("Cut ") and session.muted, "a direct question is answered; the mute stays"


def test_a_synthesizer_failure_never_fails_the_turn(make_session) -> None:
    class Broken:
        name = "broken"
        offline = False

        def synthesize(self, utterance_id: str, text: str):
            raise SpeechUnavailable("tts_unavailable", "no synthesizer")

    session: VoiceSession = make_session()
    session.tts = Broken()
    result = session.turn("remove seconds six through eight", at=1.0)
    assert result.outcome == "proposal" and session.speech_failures == 1 and session.spoken == []


def test_echo_guard_uses_the_longer_token_set():
    guard = EchoGuard(threshold=0.6, tail_s=2.0)
    guard.begin_utterance("u", "Removed seconds 6 to 8.", 0.0)
    guard.end_utterance("u", 2.0)
    assert guard.is_echo("removed seconds 6 to 8", 2.5)
    assert not guard.is_echo("removed seconds 6 to 8", 4.5), "outside the tail the same words are a new request"
    assert not guard.is_echo("remove seconds 7 to 9", 2.5), "different numbers are not an echo"
    guard.begin_utterance("q", "Which seconds do you mean? Say the range, like seconds six through eight.", 10.0)
    kept = guard.is_echo("remove seconds six through eight", 12.0)
    assert not kept, "an answer that repeats a suggested option is kept"
    assert guard.is_echo("which seconds do you mean say the range like seconds six through eight", 12.0)


def test_finalizer_ignores_redelivered_and_out_of_order_events():
    finalizer = TranscriptFinalizer()
    assert finalizer.push(AsrEvent(kind="final", text="a", at=1.0, seq=5)) is None, "a lone final is not closed yet"
    assert finalizer.push(AsrEvent(kind="final", text="b", at=2.0, seq=3)) is None, "out of order: ignored"
    assert finalizer.pending_text == "a"
    closed = finalizer.tick(3.0)
    assert closed is not None and closed.text == "a" and closed.segments == 1
    assert finalizer.push(AsrEvent(kind="final", text="c", at=3.5, seq=5)) is None, "a redelivered sequence is ignored"
    assert finalizer.pending_text == ""


# -- adapter path validation -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "command",
    [
        {"op": "nope"},
        {"op": "turn", "command_id": "c", "epoch": 1},
        {"op": "turn", "command_id": "c", "epoch": 1, "utterance": "undo", "extra": 1},
        {"op": "interrupt", "command_id": "c", "epoch": -1},
        {"op": "state", "time_domain": "sideways"},
        {"op": "turn", "command_id": "bad id with spaces", "epoch": 1, "utterance": "undo"},
        {"op": "turn", "command_id": "c", "epoch": True, "utterance": "undo"},
        {"op": "turn", "command_id": "c", "epoch": 1, "utterance": "   "},
    ],
)
def test_run_command_refuses_malformed_entries_before_anything_runs(make_session, command) -> None:
    session: VoiceSession = make_session()
    with pytest.raises(ConversationCommandError):
        session.run_command(command)
    assert session.state().revision_number == 1


def test_command_ops_are_closed_and_documented():
    assert frozenset({"turn", "control", "interrupt", "state"}) == COMMAND_OPS


def test_a_proposal_that_cannot_be_framed_is_unsupported_not_an_error(make_session) -> None:
    session: VoiceSession = make_session()
    session.turn("remove seconds six through eight", at=1.0, speak=False)
    result = session.run_command(
        {
            "op": "turn",
            "command_id": "c",
            "epoch": 1,
            "base_revision_id": None,
            "utterance": "shift the cut 20 seconds later",
        }
    )
    assert result.outcome == "unsupported" and result.receipt is None
    assert cut_range(result) == SIX_TO_EIGHT


def test_edit_proposal_frames_follow_the_d1_rule_through_the_grammar():
    from kinocut.conversation import grammar

    read = grammar.interpret("remove seconds six through eight", clip_seconds=12)
    frames = grammar.frames_for(read.args, fps_num=24, fps_den=1, frame_count=288, active_range=None)
    proposal = EditProposal(operation="set_removal", turn_ref="t", time_domain="original", **frames)
    assert (proposal.range.start_frame, proposal.range.end_frame) == SIX_TO_EIGHT


def test_turn_result_outcomes_are_the_closed_contract_set():
    fields = TurnResult.model_fields["outcome"]
    assert set(fields.annotation.__args__) >= {"proposal", "clarification", "control_result", "unsupported", "error"}
