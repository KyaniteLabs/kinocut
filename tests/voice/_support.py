"""Shared helpers for the voice session tests: one 12 s clip, a fake synthesizer and event builders."""

from __future__ import annotations

import sys
from collections.abc import Iterable
from pathlib import Path

import pytest

from kinocut.voice.providers import AsrEvent, TtsUtterance
from kinocut.voice.session import VoiceSession

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT / "benchmarks" / "voice") not in sys.path:
    sys.path.insert(0, str(ROOT / "benchmarks" / "voice"))

from tests.conversation._support import controller as make_controller  # noqa: E402
from tests.conversation._support import small_fixture  # noqa: E402

#: 288 frames at 24 fps: every scenario range (up to 9 s) fits inside the clip.
CLIP_SECONDS = 12


def build_clip(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict]:
    """Build the shared clip once (plain function, so other test packages can wrap it as their own fixture)."""
    media, manifest = small_fixture(tmp_path_factory.mktemp("voice"), name="clip", seconds=CLIP_SECONDS)
    return media, manifest


@pytest.fixture(scope="module")
def clip(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict]:
    return build_clip(tmp_path_factory)


class FakeTts:
    """A synthesizer that records its lines and never touches a file or a device."""

    name = "fake"
    offline = True

    def __init__(self) -> None:
        self.lines: list[str] = []

    def synthesize(self, utterance_id: str, text: str) -> TtsUtterance:
        self.lines.append(text)
        return TtsUtterance(utterance_id=utterance_id, text=text, provider=self.name, audio_path=None, offline=True)


@pytest.fixture
def make_session(tmp_path: Path, clip: tuple[Path, dict]):
    """A fresh store per session; the clock is frozen so every timestamp comes from the events."""
    media, _ = clip
    counter = {"n": 0}

    def make(*, tts: FakeTts | None = None, echo: bool = True) -> VoiceSession:
        counter["n"] += 1
        ctl = make_controller(
            tmp_path / f"store-{counter['n']}", media, session_id=f"session:{counter['n']}", strict_profile=False
        )
        return VoiceSession(ctl, tts=tts, echo=echo, clock=lambda: 10_000.0)

    return make


def play(session: VoiceSession, events: Iterable[tuple[str, str, float]], *, until: float) -> list:
    """Feed (kind, text, at) events in order; sequence numbers keep rising across calls; tick; flush."""
    turns = []
    seq = getattr(session, "_test_seq", 0)
    for kind, text, at in events:
        seq += 1
        turns.extend(session.feed(AsrEvent(kind=kind, text=text, at=at, seq=seq)))
    session._test_seq = seq
    turns.extend(session.tick(until))
    turns.extend(session.flush())
    return turns


def cut_range(result) -> tuple[int, int] | None:
    cut = result.snapshot.active_cut
    return (cut.range.start_frame, cut.range.end_frame) if cut is not None else None


def committed_turns(turns) -> list:
    return [turn for turn in turns if turn.receipt is not None and turn.receipt.outcome == "committed"]
