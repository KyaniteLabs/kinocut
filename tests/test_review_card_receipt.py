"""The Video Receipt carries what the finished render was checked on: stills, loudness, and the next moves."""

from __future__ import annotations

import os
import re
import shutil
import subprocess
from types import SimpleNamespace

import pytest

import kinocut.ffmpeg_helpers as helpers
from kinocut import review_card
from kinocut.models import VideoInfo
from kinocut.review_card import MAX_SEND_TEXT, _build_review_card_payload, write_review_card
from kinocut import review_card_facts
from kinocut.review_card_facts import _audio_fact, _shot_bytes
from kinocut.server_tools_media import video_export

_LOUDNESS_FACT = re.compile(r"<dt>Audio</dt><dd>\u2212\d+\.\d LUFS · \u2212\d+\.\d dBTP</dd>")


def _read(path: str) -> str:
    with open(path, encoding="utf-8") as handle:
        return handle.read()


def _buttons(doc: str) -> dict[str, str]:
    import html

    return {
        html.unescape(label): html.unescape(prompt)
        for prompt, label in re.findall(r'<button type="button" data-hermes-send="([^"]*)">([^<]*)</button>', doc)
    }


def _clip(path: str, audio: str, duration: float = 1.0) -> str:
    """A clip of *duration* seconds with the requested track: a tone, digital silence, or none."""
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        pytest.skip("FFmpeg not installed")
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=size=160x120:rate=8:duration={duration:g}",
    ]
    if audio != "none":
        source = (
            f"sine=frequency=440:duration={duration:g}"
            if audio == "tone"
            else "anullsrc=channel_layout=stereo:sample_rate=48000"
        )
        cmd += ["-f", "lavfi", "-i", source, "-c:a", "aac", "-shortest"]
    subprocess.run(
        [*cmd, "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", path], check=True, timeout=60
    )
    return path


def test_card_plays_the_cut_beside_four_stills_and_names_both_review_actions(sample_video, tmp_path):
    out = str(tmp_path / "card.html")
    result = write_review_card(sample_video, output_path=out, frame_count=4)
    doc = _read(out)

    assert result["plays_inline"] is True
    assert result["shots"] == 4
    assert 'class="kc-card-right is-shots"' in doc
    assert re.findall(r'alt="(Shot \d of 4 at \d\d:\d\d)"', doc) == [
        "Shot 1 of 4 at 00:00",
        "Shot 2 of 4 at 00:01",
        "Shot 3 of 4 at 00:01",
        "Shot 4 of 4 at 00:02",
    ]
    assert "Contact sheet of" not in doc, "the stills replace the sheet once the cut plays"

    labels = _buttons(doc)
    assert list(labels) == ["Approve & export", "Recheck audio", "Adjust grade", "Dig in", "Try another range"]
    assert "integrated loudness in LUFS and true peak in dBTP" in labels["Recheck audio"]
    assert "normalize to -16 LUFS with true peak at or under -1.5 dBTP" in labels["Recheck audio"]
    assert "before/after A/B review" in labels["Adjust grade"]
    assert all(len(prompt) <= MAX_SEND_TEXT for prompt in labels.values())


def test_stills_label_their_place_in_the_cut(tmp_path):
    frames = [str(tmp_path / f"review_frame_{i:03d}.jpg") for i in range(1, 7)]
    for frame in frames:
        shutil.copyfile(_one_jpeg(tmp_path), frame)
    shots = _shot_bytes(frames, duration=7.0)
    assert [alt for alt, _, _ in shots] == [
        "Shot 1 of 4 at 00:01",
        "Shot 2 of 4 at 00:03",
        "Shot 3 of 4 at 00:04",
        "Shot 4 of 4 at 00:06",
    ]
    assert _shot_bytes([], duration=7.0) == []
    single = _shot_bytes(frames[:1], duration=10.0)
    assert [alt for alt, _, _ in single] == ["Shot 1 of 1 at 00:05"]


def test_stills_need_no_extra_process_and_degrade_when_pillow_is_missing(tmp_path, monkeypatch):
    import sys

    frame = _one_jpeg(tmp_path)
    with open(frame, "rb") as handle:
        raw = handle.read()
    shrunk = review_card_facts._shrunk_jpeg(raw)
    assert 0 < len(shrunk) <= len(raw)

    monkeypatch.setitem(sys.modules, "PIL", None)
    assert review_card_facts._shrunk_jpeg(raw) == raw, "without Pillow the frame goes in as it is"
    monkeypatch.setattr(review_card_facts, "_SHOT_MAX_BYTES", len(raw) - 1)
    assert review_card_facts._shot_bytes([frame], duration=2.0) == [], "a frame too large to carry is left out"


def _one_jpeg(tmp_path) -> str:
    """A flat JPEG the size of a still, so the shots encoder has real input."""
    from PIL import Image

    path = tmp_path / "flat.jpg"
    Image.new("RGB", (480, 270), (90, 40, 60)).save(path, "JPEG", quality=80)
    return str(path)


@pytest.mark.parametrize(
    ("track", "fact"),
    [("tone", "measured"), ("silence", "silent"), ("none", "none")],
)
def test_audio_fact_says_what_the_track_measures(tmp_path, track, fact):
    clip = _clip(str(tmp_path / f"clip-{track}.mp4"), track)
    out = str(tmp_path / "card.html")
    result = write_review_card(clip, output_path=out, frame_count=2)
    doc = _read(out)

    assert "<dt>Audio</dt>" in doc
    if fact == "measured":
        assert _LOUDNESS_FACT.search(doc), doc[doc.index("<dt>Audio</dt>") :][:80]
        assert result["audio"].startswith("\u2212") and "LUFS" in result["audio"] and "dBTP" in result["audio"]
    else:
        assert f"<dt>Audio</dt><dd>{fact}</dd>" in doc
        assert result["audio"] == fact


def test_audio_fact_is_left_out_when_it_cannot_be_measured(tmp_path, monkeypatch):
    clip = _clip(str(tmp_path / "clip.mp4"), "tone")

    # Longer than one pass over the track is worth: no fact, and no FFmpeg run.
    def unexpected(*_args, **_kwargs):
        raise AssertionError("FFmpeg must not run for a cut this long")

    monkeypatch.setattr(helpers, "_run_ffmpeg", unexpected)
    assert _audio_fact(clip, SimpleNamespace(duration=60 * 60.0)) is None
    # A track FFmpeg cannot read here is left out the same way, never turned into a wrong value.
    assert _audio_fact(clip, SimpleNamespace(duration=1.0)) is None


def test_audio_fact_judges_silence_from_peak_energy_never_from_the_missing_loudness(tmp_path):
    """A 200 ms tone gets no gated loudness reading (input_i=-inf) yet is plainly audible
    on its true peak; the card must say so, and never call an audible clip silent."""
    audible_short = _clip(str(tmp_path / "sine-200ms.mp4"), "tone", duration=0.2)
    really_silent = _clip(str(tmp_path / "silence-200ms.mp4"), "silence", duration=0.2)
    audible_long = _clip(str(tmp_path / "sine-3s.mp4"), "tone", duration=3)

    short_fact = _audio_fact(audible_short, SimpleNamespace(duration=0.2))
    assert short_fact is not None and "silent" not in short_fact.lower(), short_fact
    assert "dBTP" in short_fact, short_fact
    # A loudness reading may be impossible for a clip this short; the peak is not.
    assert "LUFS" in short_fact or "too short" in short_fact, short_fact

    assert _audio_fact(really_silent, SimpleNamespace(duration=0.2)) == "silent"

    long_fact = _audio_fact(audible_long, SimpleNamespace(duration=3.0))
    assert long_fact is not None and "silent" not in long_fact.lower(), long_fact
    assert "LUFS" in long_fact and "dBTP" in long_fact, long_fact


def test_long_cut_falls_back_to_the_sheet_without_stills(sample_video, tmp_path, monkeypatch):
    monkeypatch.setattr(review_card, "_preview_bytes", lambda *_args, **_kwargs: None)
    out = str(tmp_path / "card.html")
    result = write_review_card(sample_video, output_path=out, frame_count=4)
    doc = _read(out)

    assert result["plays_inline"] is False
    assert result["shots"] == 0
    assert 'class="kc-card-right">' in doc and 'class="kc-card-right is-shots">' not in doc
    assert 'alt="Shot ' not in doc
    assert "Contact sheet of" in doc
    assert "<dt>Preview</dt><dd>too long to play here; open the file to watch it</dd>" in doc


def test_review_actions_fit_the_send_cap_however_long_the_name_is(tmp_path):
    info = VideoInfo(path="x.mp4", duration=3.0, width=640, height=480, fps=30.0, codec="h264", size_bytes=1000)
    digest = "a" * 64
    for name_length in (12, 200, 330):
        path = str(tmp_path / ("v" * name_length))
        payload = _build_review_card_payload(path, info, digest, b"", "image/jpeg", audio="\u221212.3 LUFS")
        labels = [label for label, _ in payload["actions"]]
        prompts = [prompt for _, prompt in payload["actions"]]
        assert labels[0] == "Approve & export" or labels[0] == "Inspect export details"
        assert all(len(prompt) <= MAX_SEND_TEXT for prompt in prompts), name_length
        assert len(labels) == len(set(labels)), "labels stay distinct"
        if name_length <= 200:
            assert labels[1:3] == ["Recheck audio", "Adjust grade"]
    short = _build_review_card_payload(str(tmp_path / "cut.mp4"), info, digest, b"", "image/jpeg", audio="none")
    assert list(short["facts"]) == ["Duration", "Resolution", "FPS", "Codec", "Audio", "Size", "SHA-256"]
    assert short["facts"]["Audio"] == "none"
    without = _build_review_card_payload(str(tmp_path / "cut.mp4"), info, digest, b"", "image/jpeg")
    assert "Audio" not in without["facts"]


def test_final_export_returns_its_receipt_by_default(sample_video, tmp_path):
    out = str(tmp_path / "final.mp4")
    result = video_export(sample_video, output_path=out)

    assert result["success"] is True
    card = result["review_card"]
    assert card["created"] is True
    assert os.path.isfile(card["output_path"])
    assert os.path.basename(card["output_path"]) == "final_review_card.html"
    assert result["preview_directive"] == f'::preview{{file="{card["output_path"]}"}}'
    doc = _read(card["output_path"])
    assert "Recheck audio" in doc and "Adjust grade" in doc


def test_final_export_skips_the_receipt_when_asked(sample_video, tmp_path):
    out = str(tmp_path / "final.mp4")
    result = video_export(sample_video, output_path=out, review=False)

    assert result["success"] is True
    assert "review_card" not in result and "preview_directive" not in result
    assert not any(name.endswith(".html") for name in os.listdir(tmp_path))


def test_a_receipt_that_cannot_be_written_never_fails_the_export(sample_video, tmp_path, monkeypatch):
    def broken(*_args, **_kwargs):
        raise review_card.MCPVideoError("no frames", error_type="processing_error", code="no_frames")

    monkeypatch.setattr(review_card, "write_review_card", broken)
    result = video_export(sample_video, output_path=str(tmp_path / "final.mp4"))

    assert result["success"] is True
    assert os.path.isfile(result["output_path"])
    assert result["review_card"]["created"] is False
    assert result["review_card"]["code"] == "no_frames"
