"""The synthesized-audio path is private (Security finding SE07-F142, CWE-59).

``EspeakTts.synthesize`` hands its target to a separate synthesizer process (``espeak -w <target>``), which
follows a symlink already sitting at that name. A predictable name under the shared temp directory
(``gettempdir()/kinocut-voice/tts:1-1.wav``) therefore let another local account pre-create that directory
world-writable and plant a symlink at the name, so the victim's own synthesizer overwrote a victim-owned file.
The path is now a fresh ``tempfile.mkdtemp`` directory (0700) per utterance, the house pattern
``server_tools_audio._secure_temp_audio`` answers with ``mkstemp``.
"""

from __future__ import annotations

import hashlib
import os
import stat
import tempfile
from pathlib import Path

import pytest

from kinocut.voice.providers import EspeakTts

#: What another account could create before the fix: the product's own directory, writable by everyone.
ATTACKER_DIRECTORY = "kinocut-voice"
#: The name the product would have used for the first line of the first session (utterance ``tts:1``, counter 1).
PREDICTABLE_NAME = "tts:1-1.wav"

_FAKE_ESPEAK = """\
#!/bin/sh
# espeak -w <target>: write a minimal WAV to the target, following a symlink there as espeak does.
while [ "$#" -gt 0 ]; do
  if [ "$1" = "-w" ]; then
    shift
    dd if=/dev/zero of="$1" bs=1 count=48 2>/dev/null
    exit 0
  fi
  shift
done
exit 2
"""


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def fake_espeak(tmp_path: Path) -> str:
    script = tmp_path / "espeak"
    script.write_text(_FAKE_ESPEAK, encoding="utf-8")
    script.chmod(0o755)
    return str(script)


@pytest.fixture
def shared_temp_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """One temp root for this test: both the attacker's pre-created tree and the product land under it."""
    root = tmp_path / "tmp"
    root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(root))
    return root


def test_planted_symlink_at_the_predictable_name_leaves_the_victim_file_intact(
    shared_temp_dir: Path, tmp_path: Path, fake_espeak: str
) -> None:
    victim_file = tmp_path / "victim" / "project.wav"
    victim_file.parent.mkdir()
    victim_file.write_bytes(b"victim-owned bytes " * 3)
    before = _sha256(victim_file)

    attacker_directory = shared_temp_dir / ATTACKER_DIRECTORY
    attacker_directory.mkdir()
    attacker_directory.chmod(0o777)  # world-writable: the condition another local account creates
    planted = attacker_directory / PREDICTABLE_NAME
    planted.symlink_to(victim_file)
    assert planted.is_symlink()

    utterance = EspeakTts(binary=fake_espeak).synthesize("tts:1", "cut the first two seconds")

    assert _sha256(victim_file) == before, "the synthesizer wrote through the planted symlink"
    assert planted.is_symlink() and os.readlink(planted) == str(victim_file), "the planted link was replaced"

    audio = Path(utterance.audio_path or "")
    assert audio.is_file() and audio.stat().st_size >= 44, "no audio was produced"
    assert not audio.is_symlink()
    assert attacker_directory not in audio.parents, "the audio landed in the attacker-writable directory"

    owner_only = audio.parent
    assert owner_only.stat().st_uid == os.getuid()
    assert stat.S_IMODE(owner_only.stat().st_mode) == 0o700, "the audio directory must be writable by this uid only"


def test_every_utterance_gets_its_own_private_directory(shared_temp_dir: Path, fake_espeak: str) -> None:
    tts = EspeakTts(binary=fake_espeak)
    first = Path(tts.synthesize("tts:1", "first").audio_path or "")
    second = Path(tts.synthesize("tts:2", "second").audio_path or "")

    assert first.parent != second.parent
    for audio in (first, second):
        assert audio.is_file() and not audio.is_symlink()
        assert audio.parent.stat().st_uid == os.getuid()
        assert stat.S_IMODE(audio.parent.stat().st_mode) == 0o700
        assert audio.parent.parent == shared_temp_dir
