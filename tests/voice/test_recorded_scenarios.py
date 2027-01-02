"""Recorded-speech scenarios: fault families 4-5 of the V01 verifier protocol (12 cases).

Invariant under test (protocol §7): a recorded ASR trace yields the correct final turn or a focused
clarification, and *nothing provisional* ever mutates the project — no partial transcript, no
self-corrected text, no TTS/playback echo, no superseded late turn.

Family 4 — paused/self-corrected ASR, "two/to", TTS/playback echo (8 cases):

=====  ==============================================================================================
 Case  Trace (events at seconds)                                              Expected
=====  ==============================================================================================
 4.1   partials, a 1.0 s pause inside the sentence, final                    one turn; the pause did not split it
 4.2   final, 2.0 s of silence, final                                          two turns, both intentional
 4.3   one utterance with "no wait"                                            one turn; the text before the marker is gone
 4.4   a final, then "no, ..." as a new segment                                two turns; the second replaces the first cut
 4.5   "seconds two four" (ASR lost the connector)                             focused clarification (uncertain_numeral); 0 mutations
 4.6   the mic hears the TTS confirmation line while it is spoken              dropped as echo; 0 turns; state unchanged
 4.7   the mic hears the TTS line 1 s after it ended (speaker latency)         dropped as echo (tail window); 0 turns
 4.8   the user answers a question with the option it suggested                kept (an answer, not an echo); commits
=====  ==============================================================================================

Family 5 — barge-in racing with commit (4 cases):

=====  ================================================================  ====================================================
 Case  Trace                                                           Expected
=====  ================================================================  ====================================================
 5.1   a turn delivered late, after the epoch advanced                  superseded_epoch; the committed cut is intact
 5.2   a correction spoken while the confirmation is still playing     new interpretive turn; replaces the cut; undo restores it
 5.3   stop-talking and status spoken while a question is open        the open question survives; the answer still commits
 5.4   a turn carrying a stale base revision                           stale_revision; the committed cut is intact
=====  ================================================================  ====================================================
"""

from __future__ import annotations

from kinocut.contracts.conversation import TurnEnvelope
from kinocut.voice.session import VoiceSession

from tests.voice._support import FakeTts, cut_range, play

SIX_TO_EIGHT = (144, 192)  # 6 s .. 8 s at 24 fps
SEVEN_TO_NINE = (168, 216)
TWO_TO_THREE = (48, 72)


def _one(turns):
    assert len(turns) == 1, [t.outcome for t in turns]
    return turns[0]


# -- family 4: paused/self-corrected ASR, "two/to", TTS/playback echo ---------------------------------------


def test_4_1_a_short_pause_inside_a_sentence_does_not_split_the_utterance(make_session) -> None:
    session: VoiceSession = make_session()
    partials_before = session.finalizer.dropped_partials
    turns = play(
        session,
        [
            ("speech_started", "", 0.0),
            ("partial", "remove seconds", 0.5),
            ("partial", "remove seconds six through", 1.5),  # 1.0 s after the previous partial
            ("final", "remove seconds six through eight", 2.0),
            ("speech_stopped", "", 2.1),
        ],
        until=3.2,
    )
    assert session.finalizer.dropped_partials - partials_before == 2, "partials are counted, never interpreted"
    turn = _one(turns)
    assert turn.outcome == "proposal" and turn.receipt.outcome == "committed" and cut_range(turn) == SIX_TO_EIGHT
    assert turn.snapshot.revision_number == 2, "exactly one mutation"


def test_4_2_a_long_pause_ends_one_utterance_and_starts_another(make_session) -> None:
    session: VoiceSession = make_session()
    turns = play(
        session,
        [
            ("speech_started", "", 0.0),
            ("final", "remove seconds six through eight", 1.0),
            ("speech_stopped", "", 1.1),
            ("speech_started", "", 3.2),  # 2.2 s later: a new utterance
            ("final", "remove seconds 2 to 3", 4.0),
            ("speech_stopped", "", 4.1),
        ],
        until=5.2,
    )
    assert len(turns) == 2
    assert all(turn.outcome == "proposal" and turn.receipt.outcome == "committed" for turn in turns)
    assert cut_range(turns[0]) == SIX_TO_EIGHT and cut_range(turns[1]) == TWO_TO_THREE


def test_4_3_a_self_correction_inside_one_utterance_keeps_only_the_corrected_text(make_session) -> None:
    session: VoiceSession = make_session()
    turns = play(
        session,
        [("final", "remove seconds six through eight no wait seven through nine", 1.0), ("speech_stopped", "", 1.2)],
        until=2.2,
    )
    turn = _one(turns)
    assert cut_range(turn) == SEVEN_TO_NINE, "the text before the marker never reached the controller"
    assert turn.snapshot.revision_number == 2


def test_4_4_a_quick_correction_is_one_utterance_one_turn_and_one_mutation(make_session) -> None:
    """A correction spoken within the pause window continues the utterance: the first range never mutates."""
    session: VoiceSession = make_session()
    turns = play(
        session,
        [
            ("speech_started", "", 0.0),
            ("final", "remove seconds six through eight", 1.0),
            ("speech_stopped", "", 1.1),
            ("speech_started", "", 1.5),  # 0.4 s later: still the same utterance
            ("final", "no, remove seconds seven through nine", 2.5),
            ("speech_stopped", "", 2.6),
        ],
        until=4.0,
    )
    turn = _one(turns)
    assert cut_range(turn) == SEVEN_TO_NINE
    assert turn.snapshot.revision_number == 2, (
        "exactly one mutation: the pre-correction range never reached the journal"
    )


def test_4_5_an_uncertain_numeral_asks_before_any_mutation(make_session) -> None:
    session: VoiceSession = make_session()
    turns = play(session, [("final", "remove seconds two four", 1.0), ("speech_stopped", "", 1.1)], until=2.0)
    turn = _one(turns)
    assert turn.outcome == "clarification"
    assert turn.snapshot.active_clarification.reason_code == "uncertain_numeral"
    assert turn.snapshot.active_cut is None and turn.snapshot.revision_number == 1, "zero mutations"


def test_4_6_the_mic_hearing_the_confirmation_line_is_dropped_as_echo(make_session) -> None:
    tts = FakeTts()
    session: VoiceSession = make_session(tts=tts)
    first = _one(
        play(session, [("final", "remove seconds six through eight", 1.0), ("speech_stopped", "", 1.1)], until=2.0)
    )
    assert tts.lines == ["Removed seconds 6 to 8."]
    revision = first.snapshot.revision_number
    echo_at = 2.0 + 1.0  # the line is still being spoken (its estimate runs to ~4.5 s)
    turns = play(
        session,
        [("final", "removed seconds 6 to 8", echo_at), ("speech_stopped", "", echo_at + 0.1)],
        until=echo_at + 1.0,
    )
    assert turns == [] and session.dropped_echoes == 1
    assert session.state().revision_number == revision and cut_range(first) == SIX_TO_EIGHT


def test_4_7_a_late_playback_echo_inside_the_tail_window_is_dropped(make_session) -> None:
    tts = FakeTts()
    session: VoiceSession = make_session(tts=tts)
    first = _one(
        play(session, [("final", "remove seconds six through eight", 1.0), ("speech_stopped", "", 1.1)], until=2.0)
    )
    ends_at = 2.0 + session._active_speech[0][1] - 2.0  # the estimate the session recorded
    late = ends_at + 1.0  # speaker latency: inside the 2 s tail after the line ended
    turns = play(
        session, [("final", "Removed seconds 6 to 8.", late), ("speech_stopped", "", late + 0.1)], until=late + 1.0
    )
    assert turns == [] and session.dropped_echoes == 1
    assert session.state().revision_number == first.snapshot.revision_number


def test_4_8_answering_a_question_with_its_suggested_option_is_an_answer_not_an_echo(make_session) -> None:
    tts = FakeTts()
    session: VoiceSession = make_session(tts=tts)
    question = _one(play(session, [("final", "remove that bit", 1.0), ("speech_stopped", "", 1.1)], until=2.0))
    assert question.outcome == "clarification" and "seconds six through eight" in tts.lines[0]
    answer_at = 2.0 + 6.5  # after the question finished playing
    turns = play(
        session,
        [("final", "remove seconds six through eight", answer_at), ("speech_stopped", "", answer_at + 0.1)],
        until=answer_at + 1.0,
    )
    turn = _one(turns)
    assert session.dropped_echoes == 0
    assert turn.outcome == "proposal" and cut_range(turn) == SIX_TO_EIGHT, "the answer resolved the open question"


# -- family 5: barge-in racing with commit --------------------------------------------------------------------


def test_5_1_a_late_turn_after_the_epoch_advanced_is_superseded(make_session) -> None:
    session: VoiceSession = make_session()
    first = session.run_command(
        {
            "op": "turn",
            "command_id": "c1",
            "epoch": 1,
            "base_revision_id": None,
            "utterance": "remove seconds six through eight",
        }
    )
    session.run_command({"op": "interrupt", "command_id": "i2", "epoch": 2})
    late = session.run_command(
        {"op": "turn", "command_id": "c3", "epoch": 1, "base_revision_id": None, "utterance": "remove seconds 2 to 3"}
    )
    assert late.outcome == "error" and late.receipt.rejection_code == "superseded_epoch"
    assert late.snapshot.revision_number == first.snapshot.revision_number
    assert (late.snapshot.active_cut.range.start_frame, late.snapshot.active_cut.range.end_frame) == SIX_TO_EIGHT


def test_5_2_a_correction_during_the_confirmation_replaces_the_cut_and_undo_restores_it(make_session) -> None:
    tts = FakeTts()
    session: VoiceSession = make_session(tts=tts)
    first = _one(
        play(session, [("final", "remove seconds six through eight", 1.0), ("speech_stopped", "", 1.1)], until=2.0)
    )
    assert session._active_speech, "the confirmation is still playing"
    barge_in = 3.0  # 1 s into the spoken confirmation
    turns = play(
        session,
        [("final", "no, remove seconds seven through nine", barge_in), ("speech_stopped", "", barge_in + 0.1)],
        until=barge_in + 1.0,
    )
    second = _one(turns)
    assert cut_range(second) == SEVEN_TO_NINE and second.snapshot.epoch == first.snapshot.epoch + 1
    undone = session.turn("undo", at=barge_in + 5.0, speak=False)
    assert undone.outcome == "control_result" and cut_range(undone) == SIX_TO_EIGHT, "committed work stays correctable"


def test_5_3_stop_talking_and_status_do_not_cancel_an_open_question(make_session) -> None:
    tts = FakeTts()
    session: VoiceSession = make_session(tts=tts)
    question = _one(play(session, [("final", "remove that bit", 1.0), ("speech_stopped", "", 1.1)], until=2.0))
    open_question = question.snapshot.active_clarification.question_id
    epoch = question.snapshot.epoch
    quiet = session.turn("stop talking", at=10.0)
    assert quiet.outcome == "control_result" and session.muted
    status = session.turn("status", at=11.0)
    assert status.snapshot.active_clarification.question_id == open_question
    assert status.snapshot.epoch == epoch and status.snapshot.revision_number == question.snapshot.revision_number
    assert len(tts.lines) == 1, "muted: neither control verb was spoken"
    answer = session.turn("remove seconds six through eight", at=12.0, speak=False)
    assert answer.outcome == "proposal" and cut_range(answer) == SIX_TO_EIGHT
    assert answer.snapshot.epoch == epoch, "an answer keeps the question's epoch"


def test_5_4_a_turn_with_a_stale_base_revision_is_refused_and_the_cut_survives(make_session) -> None:
    session: VoiceSession = make_session()
    root = session.state().revision_id
    first = session.run_command(
        {
            "op": "turn",
            "command_id": "c1",
            "epoch": 1,
            "base_revision_id": None,
            "utterance": "remove seconds six through eight",
        }
    )
    stale = session.run_command(
        {"op": "turn", "command_id": "c2", "epoch": 1, "base_revision_id": root, "utterance": "remove seconds 2 to 3"}
    )
    assert stale.outcome == "error" and stale.receipt.rejection_code == "stale_revision"
    assert stale.snapshot.revision_number == first.snapshot.revision_number
    fresh = session.run_command(
        {"op": "turn", "command_id": "c3", "epoch": 1, "base_revision_id": None, "utterance": "remove seconds 2 to 3"}
    )
    assert cut_range(fresh) == TWO_TO_THREE


def test_every_scenario_leaves_the_journal_consistent_with_the_snapshot(make_session) -> None:
    """After a mixed trace, the snapshot and the journal agree on the head (single-writer commit)."""
    from kinocut.projectstore.conversation import latest_commands

    session: VoiceSession = make_session()
    play(
        session,
        [
            ("speech_started", "", 0.0),
            ("final", "remove seconds six through eight", 1.0),
            ("speech_stopped", "", 1.1),
        ],
        until=2.2,
    )
    play(
        session,
        [
            ("speech_started", "", 3.0),
            ("final", "no, remove seconds seven through nine", 4.0),
            ("speech_stopped", "", 4.1),
        ],
        until=5.2,
    )
    play(session, [("speech_started", "", 6.0), ("final", "undo", 6.5), ("speech_stopped", "", 6.6)], until=7.7)
    state = session.state()
    entries = latest_commands(session.controller.project, session.session_id)
    committed = [
        entry
        for entry in entries.values()
        if entry.status.value == "committed" and entry.kind in {"set_removal", "undo"}
    ]
    assert committed, "the journal holds the committed commands"
    assert (state.active_cut.range.start_frame, state.active_cut.range.end_frame) == SIX_TO_EIGHT, (
        "undo reverted only the replacement: the cut is back to 6-8"
    )
    assert state.can_undo and state.can_redo, "the original removal can still be undone; the replacement redone"


def test_turn_envelope_of_an_answer_carries_the_open_questions_epoch(make_session) -> None:
    """The envelope an answer runs under is the question's: same epoch, live head as base."""
    session: VoiceSession = make_session()
    question = _one(play(session, [("final", "remove that bit", 1.0), ("speech_stopped", "", 1.1)], until=2.0))
    envelopes: list[TurnEnvelope] = []
    original = session._dispatch

    def spy(envelope, read, state):
        envelopes.append(envelope)
        return original(envelope, read, state)

    session._dispatch = spy
    session.turn("remove seconds six through eight", at=12.0, speak=False)
    assert envelopes and envelopes[0].epoch == question.snapshot.epoch
    assert envelopes[0].base_revision_id == question.snapshot.revision_id
